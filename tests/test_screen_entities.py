# ruff: noqa: F811 -- imported pytest fixtures are also test arguments.
"""The panel's screenshot and current page, through a real panel session."""

import asyncio
from collections.abc import Iterator
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.components.camera import async_get_image
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.event import async_track_state_change_event
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.camera import ScreenshotCamera
from custom_components.panel_assistant.const import DOMAIN

from .test_embed import (  # noqa: F401 (shared native session fixtures)
    HELLO,
    RELAY,
    SessionPanel,
    WsClientFactory,
    _connect_panel,
    entry,
    panel,
    session_panels,
)
from .test_native import DESCRIPTORS
from .test_overview import report

ROUTE, SCREENSHOT = (
    next(item for item in DESCRIPTORS if item["channel"] == "diag_wifi_ssid")
    | {
        "channel": channel,
        "platform": platform,
        "translation_key": channel,
        "unique_suffix": channel,
        "entity_category": "diagnostic",
        "enabled_default": False,
    }
    for channel, platform in (("current_route", "sensor"), ("screenshot", "camera"))
)


@pytest.fixture
async def live(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
) -> SessionPanel:
    """A synced panel that describes both channels."""
    started = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
        {**HELLO, "capabilities": RELAY, "channels": [ROUTE, SCREENSHOT]},
    )
    await report(started, "full_begin", [])
    await report(
        started,
        "full_end",
        [
            {"channel": "current_route", "state": "known", "value": "/lovelace/0"},
            {"channel": "screenshot", "state": "known", "value": True},
        ],
    )
    await hass.async_block_till_done()
    return started


def _entity_id(hass: HomeAssistant, platform: str, channel: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{HELLO['did']}_{channel}"
    )
    assert entity_id is not None
    return entity_id


async def test_both_stay_off_until_the_owner_turns_them_on(
    hass: HomeAssistant, live: SessionPanel
) -> None:
    for platform, channel in (("sensor", "current_route"), ("camera", "screenshot")):
        entity_id = _entity_id(hass, platform, channel)
        registered = er.async_get(hass).async_get(entity_id)
        assert registered is not None
        assert registered.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert hass.states.get(entity_id) is None
    assert not live.events, "nothing is captured for an entity nobody turned on"


@pytest.fixture
def enabled() -> Iterator[None]:
    """The owner's choice to use both entities, made before they are added."""
    with patch.object(Entity, "entity_registry_enabled_default", True):
        yield


async def test_the_page_follows_the_panel(
    hass: HomeAssistant, enabled: None, live: SessionPanel
) -> None:
    entity_id = _entity_id(hass, "sensor", "current_route")
    assert hass.states.get(entity_id).state == "/lovelace/0"
    moved = {"channel": "current_route", "state": "known", "value": "/energy"}
    await report(live, "delta", [moved])
    assert hass.states.get(entity_id).state == "/energy"
    gone = {"channel": "current_route", "state": "unknown", "reason": "not_readable"}
    await report(live, "delta", [gone])
    assert hass.states.get(entity_id).state == STATE_UNKNOWN


async def test_each_request_is_one_new_capture_and_a_failure_shows_no_old_picture(
    hass: HomeAssistant, hass_client: Any, enabled: None, live: SessionPanel
) -> None:
    pictures = [b"\x89PNG first", b"\x89PNG second"]

    async def shot(event: dict[str, Any]) -> dict[str, Any]:
        if not pictures:
            return {"outcome": "failed", "code": "hardware_unavailable"}
        blob = await live.upload(event, pictures.pop(0))
        return {"outcome": "applied", "result": {"blob": {**blob, "type": "image/png"}}}

    live.answers["screenshot"] = shot
    entity_id = _entity_id(hass, "camera", "screenshot")
    browser = await hass_client()
    for asked, picture in enumerate([b"\x89PNG first", b"\x89PNG second"], 1):
        response = await browser.get(f"/api/camera_proxy/{entity_id}")
        assert response.status == 200
        assert response.content_type == "image/png"
        assert await response.read() == picture
        requests = [event for event in live.events if event.get("op") == "screenshot"]
        assert len(requests) == asked
        assert "origin" not in requests[-1], "no person asked, so none is named"
    assert (await browser.get(f"/api/camera_proxy/{entity_id}")).status == 500


@pytest.mark.parametrize("while_capturing", [False, True])
async def test_turning_it_off_ends_a_stream_left_open(
    hass: HomeAssistant,
    hass_client: Any,
    enabled: None,
    live: SessionPanel,
    monkeypatch: pytest.MonkeyPatch,
    while_capturing: bool,
) -> None:
    monkeypatch.setattr(ScreenshotCamera, "_attr_frame_interval", 0.01)
    entity_id = _entity_id(hass, "camera", "screenshot")
    asked = 0
    removed = asyncio.Event()

    @callback
    def gone(event: Event[EventStateChangedData]) -> None:
        if event.data["new_state"] is None:
            removed.set()

    async_track_state_change_event(hass, entity_id, gone)

    async def turn_off() -> None:
        er.async_get(hass).async_update_entity(
            entity_id, disabled_by=er.RegistryEntryDisabler.USER
        )
        await removed.wait()

    async def shot(event: dict[str, Any]) -> dict[str, Any]:
        nonlocal asked
        asked += 1
        if asked == 2 and while_capturing:
            await turn_off()
        blob = await live.upload(event, b"picture %d;" % asked)
        if asked == 2 and not while_capturing:
            hass.async_create_task(turn_off())
        return {"outcome": "applied", "result": {"blob": {**blob, "type": "image/png"}}}

    live.answers["screenshot"] = shot
    browser = await hass_client()
    response = await browser.get(f"/api/camera_proxy_stream/{entity_id}")
    async with asyncio.timeout(10):
        shown = await response.content.read()
    assert b"picture 1;" in shown
    if while_capturing:
        assert b"picture 2;" not in shown
    settled = asked
    await asyncio.sleep(0.1)
    assert asked == settled, "a camera that is off takes no picture"
    assert asked <= 3


async def test_no_picture_without_a_panel_that_can_take_one(
    hass: HomeAssistant, enabled: None, live: SessionPanel
) -> None:
    entity_id = _entity_id(hass, "camera", "screenshot")
    assert hass.states.get(entity_id).state != STATE_UNAVAILABLE
    await report(live, "delta", [{"channel": "screenshot", "state": "unavailable"}])
    assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
    with pytest.raises(HomeAssistantError):
        await async_get_image(hass, entity_id)

    await report(
        live, "delta", [{"channel": "screenshot", "state": "known", "value": True}]
    )
    assert hass.states.get(entity_id).state != STATE_UNAVAILABLE
    await live.ws.close()
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
    with pytest.raises(HomeAssistantError):
        await async_get_image(hass, entity_id)
    assert not live.events
