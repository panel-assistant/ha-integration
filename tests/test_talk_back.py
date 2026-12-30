"""Talking to a panel through a camera entity, as Home Assistant's frontend asks."""

from collections.abc import AsyncGenerator
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.components import camera
from homeassistant.components.camera.webrtc import async_register_webrtc_provider
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN

from .test_native import (
    DESCRIPTORS,
    _hello,
    _native_entries,
    _past_reconnect_grace,
    _report,
    _sync,
)
from .test_native import native as native
from .test_transport import DID, WsClientFactory, _send

BY_CHANNEL = {item["channel"]: item for item in DESCRIPTORS}
CAMERA, INTERCOM, MEDIA = (
    BY_CHANNEL[channel] for channel in ("camera_enabled", "intercom", "media")
)
TALKS = ["talk_back_v1"]
core_talks = pytest.mark.skipif(
    not hasattr(camera, "CameraEntityCapabilities"),
    reason="Home Assistant can talk through a camera from 2026.11",
)


@pytest.fixture
async def webrtc(hass: HomeAssistant, native: MockConfigEntry) -> AsyncGenerator[None]:
    """A stand-in for go2rtc, with Home Assistant's own Labs switch on."""
    if hasattr(camera, "CameraEntityCapabilities"):
        assert await async_setup_component(hass, "labs", {})
        from homeassistant.components.labs import async_update_preview_feature

        await async_update_preview_feature(hass, "camera", "two_way_audio", True)
    remove = async_register_webrtc_provider(
        hass,
        Mock(
            domain="go2rtc",
            async_is_supported=lambda source: source.startswith("rtsp"),
            async_register_camera=AsyncMock(),
            async_unregister_camera=AsyncMock(),
        ),
    )
    yield
    remove()
    await hass.async_block_till_done()


async def _panel(
    hass: HomeAssistant,
    client: Any,
    entry: MockConfigEntry,
    channels: list[dict[str, Any]],
    features: list[str],
    camera_on: bool = True,
) -> str:
    """Connect a panel; return the entity ID of its first channel."""
    response = await _send(client, _hello(channels) | {"features": features})
    assert response["success"], response
    token = response["result"]["session"]
    await _sync(hass, client, token, channels)
    if CAMERA in channels:
        switch = {"channel": "camera_enabled", "state": "known", "value": camera_on}
        assert (await _send(client, _report(token, "delta", [switch])))["success"]
        await hass.async_block_till_done()
    suffix = channels[0]["unique_suffix"]
    return _native_entries(hass, entry.entry_id)[f"{DID}_{suffix}"].entity_id


async def _can_talk(client: Any, entity_id: str) -> bool:
    response = await _send(
        client, {"type": "camera/capabilities", "entity_id": entity_id}
    )
    assert response["success"], response
    return response["result"]["two_way_audio"]


@core_talks
@pytest.mark.parametrize(
    ("channels", "features", "expected"),
    [
        ([CAMERA, MEDIA], TALKS, True),
        ([CAMERA, MEDIA], [], False),
        ([CAMERA], TALKS, False),
        ([INTERCOM], TALKS, True),
    ],
    ids=["camera", "older-app", "no-speaker", "no-camera"],
)
async def test_the_frontend_offers_to_talk_only_where_somebody_would_be_heard(
    hass: HomeAssistant,
    webrtc: None,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    channels: list[dict[str, Any]],
    features: list[str],
    expected: bool,
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    entity_id = await _panel(hass, client, native, channels, features)
    assert await _can_talk(client, entity_id) is expected


@pytest.mark.parametrize("others", [[], [CAMERA, MEDIA]], ids=["alone", "camera-off"])
async def test_a_call_names_a_hidden_camera_without_a_picture(
    hass: HomeAssistant,
    webrtc: None,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    others: list[dict[str, Any]],
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    entity_id = await _panel(
        hass, client, native, [INTERCOM, *others], TALKS, camera_on=False
    )
    entry = er.async_get(hass).async_get(entity_id)
    assert entry is not None
    assert entry.hidden_by is er.RegistryEntryHider.INTEGRATION
    assert entry.disabled_by is None

    source = await camera.async_get_stream_source(hass, entity_id)
    assert source is not None
    assert source.startswith("rtsp://")
    assert source.endswith(":8554/intercom")
    # No picture: refused at once, and no Repair about video that will never come.
    with pytest.raises(HomeAssistantError):
        await camera.async_get_image(hass, entity_id)
    with pytest.raises(HomeAssistantError):
        await camera.async_request_stream(hass, entity_id, "hls")
    assert not [key for key in ir.async_get(hass).issues if key[0] == DOMAIN]

    await client.close()
    await _past_reconnect_grace(hass)
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.state == STATE_UNAVAILABLE
    assert await camera.async_get_stream_source(hass, entity_id) is None
