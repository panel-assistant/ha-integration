"""How long a still picture keeps a panel's camera, and its light, on."""

from typing import Any
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.camera import async_get_image
from homeassistant.components.stream import Stream
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant.const import DOMAIN

from .test_management import _http_blocked
from .test_native import native as native
from .test_native_camera import _camera, _on, _viewers_idle_out
from .test_transport import WsClientFactory


@pytest.mark.parametrize(
    ("use", "closes"),
    [
        ("pictures", True),
        ("failed", True),
        ("watched", False),
        ("recorded", False),
        ("preloaded", False),
    ],
)
async def test_the_camera_closes_soon_after_the_last_picture_unless_it_is_in_use(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    freezer: FrozenDateTimeFactory,
    use: str,
    closes: bool,
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    camera, token = await _camera(hass, native, client)
    await _on(hass, client, token, True)

    async def wait(seconds: float) -> None:
        freezer.tick(seconds)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

    async def picture(stream: Stream, *args: Any, **kwargs: Any) -> bytes | None:
        output = stream.add_provider("hls")
        await wait(6)  # so the next one is still on its way after 15 seconds
        return b"\xff\xd8now\xff\xd9" if output in stream.outputs().values() else None

    with _http_blocked(), patch.object(Stream, "async_get_image", new=picture):
        for _ in range(2):
            await async_get_image(hass, camera.entity_id)
            await wait(10)
            assert camera.stream.outputs(), "a dashboard asks every ten seconds"
        stream = camera.stream
        if use == "failed":
            stream._async_update_state(False)
        elif use == "watched":
            stream.endpoint_url("hls")
        elif use == "recorded":
            stream.add_provider("recorder")
        elif use == "preloaded":
            stream.dynamic_stream_settings.preload_stream = True

        with patch.object(
            Stream, "stop", autospec=True, side_effect=Stream.stop
        ) as stop:
            await wait(6)
        assert (bool(stop.await_args_list), not stream.outputs()) == (closes, closes)

        if use == "failed":
            stream._async_update_state(True)  # Core does this once it has stopped
        issue = ir.async_get(hass).async_get_issue(
            DOMAIN, f"camera_stream_{native.entry_id}"
        )
        assert (issue is not None) is (use == "failed")

        assert await async_get_image(hass, camera.entity_id), "and opens again"
        assert camera.stream is stream, "Core keeps every stream it ever created"
        assert await hass.config_entries.async_unload(native.entry_id)
    for output in list(stream.outputs().values()):
        await stream.remove_provider(output)
    await _viewers_idle_out(hass)
