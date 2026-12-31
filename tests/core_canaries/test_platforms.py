"""The entity, camera and discovery parts of the platforms."""

import asyncio
import logging
import threading
from unittest.mock import patch

import pytest
from homeassistant.const import MAJOR_VERSION, MINOR_VERSION
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_component import EntityComponent
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from . import core_part

_LOGGER = logging.getLogger(__name__)


async def _add(hass: HomeAssistant, domain: str, entity: Entity) -> None:
    entity._attr_should_poll = False
    await EntityComponent[Entity](_LOGGER, domain, hass).async_add_entities([entity])


async def test_a_removed_entity_says_so(hass: HomeAssistant) -> None:
    with core_part(
        "homeassistant.helpers.entity.Entity._platform_state",
        used_in="camera.py",
        owners_lose="the camera entity of every panel",
    ):
        from homeassistant.helpers.entity import EntityPlatformState

        entity = Entity()
        await _add(hass, "camera", entity)
        assert entity._platform_state is not EntityPlatformState.REMOVED
        await entity.async_remove()
        assert entity._platform_state is EntityPlatformState.REMOVED


@pytest.mark.skipif(
    (MAJOR_VERSION, MINOR_VERSION) < (2026, 11),
    reason="Home Assistant removes and re-adds a renamed entity before 2026.11",
)
async def test_a_renamed_entity_stays_in_place(hass: HomeAssistant) -> None:
    calls: list[str] = []

    class Renamed(Entity):
        _attr_unique_id = "renamed"

        async def async_will_remove_from_hass(self) -> None:
            calls.append("removed")

        @callback
        def async_entity_id_changed(self, old_entity_id: str) -> None:
            super().async_entity_id_changed(old_entity_id)
            calls.append(old_entity_id)

    with core_part(
        "homeassistant.helpers.entity.Entity.async_entity_id_changed",
        used_in="native.py, update.py, camera.py, event.py, light.py and"
        " assist_satellite.py",
        owners_lose="renaming a panel's entity without interrupting its camera,"
        " a running update, an announcement or a pending command",
    ):
        entity = Renamed()
        await _add(hass, "light", entity)
        old = entity.entity_id
        er.async_get(hass).async_update_entity(old, new_entity_id="light.new")
        await hass.async_block_till_done()
        assert (calls, entity.entity_id) == ([old], "light.new")


async def test_dropping_a_cameras_stream_makes_a_new_one(hass: HomeAssistant) -> None:
    with core_part(
        "homeassistant.components.camera.Camera.stream",
        used_in="camera.py",
        owners_lose="a panel camera that recovers after it is turned off and on or"
        " its panel moves to another address",
    ):
        from homeassistant.components.camera import Camera

        class Source(Camera):
            async def stream_source(self) -> str:
                return "rtsp://192.0.2.1:8554/"

        assert await async_setup_component(hass, "camera", {})
        assert await async_setup_component(hass, "stream", {})
        camera = Source()
        await _add(hass, "camera", camera)
        first = await camera.async_create_stream()
        assert first is not None and camera.stream is first
        camera.stream = None
        assert await camera.async_create_stream() is not first


async def test_a_preloaded_stream_stops_when_the_camera_is_turned_off(
    hass: HomeAssistant,
) -> None:
    with core_part(
        "homeassistant.components.stream.Stream.dynamic_stream_settings",
        used_in="camera.py",
        owners_lose="camera privacy: a preloaded panel camera keeps streaming after"
        " it is turned off",
    ):
        from homeassistant.components.camera import DynamicStreamSettings
        from homeassistant.components.stream import create_stream

        from custom_components.panel_assistant.camera import NativeCamera

        def workers() -> list[str]:
            return [t.name for t in threading.enumerate() if t.name == "stream_worker"]

        assert await async_setup_component(hass, "stream", {})
        settings = DynamicStreamSettings(preload_stream=True)
        stream = create_stream(hass, "/nonexistent.mp4", {}, settings)
        await stream.start()
        assert workers()
        await NativeCamera._async_stop_stream(stream)
        assert not workers()


async def test_a_camera_drops_live_view_when_it_can_no_longer_stream(
    hass: HomeAssistant,
) -> None:
    with core_part(
        "homeassistant.components.camera.Camera.async_refresh_providers(write_state=)",
        used_in="camera.py",
        owners_lose="live view from a panel camera, and ending it when the camera is"
        " turned off",
    ):
        from homeassistant.components.camera import Camera, CameraEntityFeature

        refreshed: list[bool] = []

        class Switched(Camera):
            _attr_supported_features = CameraEntityFeature.STREAM

            async def async_refresh_providers(
                self, *, write_state: bool = True
            ) -> None:
                await super().async_refresh_providers(write_state=write_state)
                refreshed.append(write_state)

        assert await async_setup_component(hass, "camera", {})
        camera = Switched()
        await _add(hass, "camera", camera)
        assert refreshed == [False]
        camera._attr_supported_features = CameraEntityFeature.ON_OFF
        camera.async_write_ha_state()
        await hass.async_block_till_done()
        assert refreshed == [False, True]


async def test_a_stream_reports_failure_and_waits_for_a_new_picture(
    hass: HomeAssistant,
) -> None:
    with core_part(
        "homeassistant.components.stream.Stream.set_update_callback, source and"
        " async_get_image(wait_for_next_keyframe=)",
        used_in="camera.py",
        owners_lose="up-to-date snapshots from a panel camera, and the Repair that says"
        " its stream cannot be opened",
    ):
        from homeassistant.components.camera import DynamicStreamSettings
        from homeassistant.components.stream import create_stream

        assert await async_setup_component(hass, "stream", {})
        stream = create_stream(hass, "/nonexistent.mp4", {}, DynamicStreamSettings())
        assert stream.source == "/nonexistent.mp4"
        available: asyncio.Queue[bool] = asyncio.Queue()
        stream.set_update_callback(lambda: available.put_nowait(stream.available))
        try:
            assert await stream.async_get_image(None, None) is None
            with pytest.raises(TimeoutError):
                async with asyncio.timeout(0.1):
                    await stream.async_get_image(
                        None, None, wait_for_next_keyframe=True
                    )
            async with asyncio.timeout(30):
                while await available.get():
                    pass
        finally:
            for output in stream.outputs().values():
                await stream.remove_provider(output)


async def test_a_stream_has_an_access_token_only_once_somebody_asks_to_watch_it(
    hass: HomeAssistant,
) -> None:
    with core_part(
        "homeassistant.components.stream.Stream.access_token, outputs and"
        " remove_provider",
        used_in="camera.py",
        owners_lose="a panel camera and its light going off soon after a still picture",
    ):
        from homeassistant.components.camera import DynamicStreamSettings
        from homeassistant.components.stream import Stream, create_stream

        assert await async_setup_component(hass, "stream", {})
        stream = create_stream(hass, "/nonexistent.mp4", {}, DynamicStreamSettings())
        provider = stream.add_provider("hls")
        assert (stream.access_token, set(stream.outputs())) == (None, {"hls"})
        assert stream.endpoint_url("hls")
        assert stream.access_token
        with patch.object(Stream, "stop", autospec=True) as stop:
            await stream.remove_provider(provider)
        assert (dict(stream.outputs()), stop.await_count) == ({}, 1)


async def test_new_video_shows_on_a_streams_outputs(hass: HomeAssistant) -> None:
    with core_part(
        "homeassistant.components.stream.core.StreamOutput.last_segment",
        used_in="camera.py",
        owners_lose="the camera stream Repair clearing itself once video returns",
    ):
        from homeassistant.components.camera import DynamicStreamSettings
        from homeassistant.components.stream import create_stream
        from homeassistant.components.stream.core import Segment

        assert await async_setup_component(hass, "stream", {})
        stream = create_stream(hass, "/nonexistent.mp4", {}, DynamicStreamSettings())
        stream.add_provider("hls")
        [output] = stream.outputs().values()
        try:
            assert output.last_segment is None
            segment = Segment(1, b"", 1, dt_util.utcnow(), [output])
            async with asyncio.timeout(5):
                await output.recv()
            assert output.last_segment is segment
        finally:
            await stream.remove_provider(output)


async def test_a_vendor_announcement_becomes_discovery_info() -> None:
    with core_part(
        "homeassistant.components.zeroconf.discovery.info_from_service",
        used_in="profile_discovery_runtime.py",
        owners_lose="automatic discovery of panels that only announce their vendor's"
        " own service",
    ):
        from homeassistant.components.zeroconf.discovery import info_from_service
        from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
        from zeroconf.asyncio import AsyncServiceInfo

        kind, name = "_shelly._tcp.local.", "panel._shelly._tcp.local."
        info = info_from_service(
            AsyncServiceInfo(
                kind, name, port=80, parsed_addresses=["192.0.2.1"], server="p.local."
            )
        )
        assert isinstance(info, ZeroconfServiceInfo)
        assert (info.type, info.name, info.host) == (kind, name, "192.0.2.1")
