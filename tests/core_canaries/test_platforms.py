"""The entity, camera, notification, discovery and address parts of the platforms."""

import asyncio
import logging
import threading
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.const import MAJOR_VERSION, MINOR_VERSION
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_component import EntityComponent
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN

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
        used_in="native.py, update.py, camera.py, event.py and light.py",
        owners_lose="renaming a panel's entity without interrupting its camera,"
        " a running update or a pending command",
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


async def test_a_colour_light_records_its_colour_mode(hass: HomeAssistant) -> None:
    with core_part(
        "the supported_color_modes attribute of a light state",
        used_in="light.py",
        owners_lose="colour control of a panel's lights after a restart, until the"
        " panel next reports a colour",
    ):
        from homeassistant.components.light import ColorMode, LightEntity

        class Colour(LightEntity):
            _attr_color_mode = ColorMode.RGB
            _attr_supported_color_modes = {ColorMode.RGB}  # noqa: RUF012

        light = Colour()
        await _add(hass, "light", light)
        state = hass.states.get(light.entity_id)
        assert state is not None
        assert ColorMode.RGB in state.attributes["supported_color_modes"]


async def test_an_update_shows_its_progress_and_versions(hass: HomeAssistant) -> None:
    with core_part(
        "the in_progress, update_percentage and version attributes of an update state",
        used_in="repairs.py and repairs_floor.py",
        owners_lose="progress, and the guard against a second install, when a failed"
        " panel update is retried from its Repair",
    ):
        from homeassistant.components.update import UpdateEntity, UpdateEntityFeature

        class Update(UpdateEntity):
            _attr_installed_version = "1.0"
            _attr_latest_version = "1.1"
            _attr_in_progress = True
            _attr_update_percentage = 40
            _attr_supported_features = (
                UpdateEntityFeature.PROGRESS | UpdateEntityFeature.SPECIFIC_VERSION
            )

        update = Update()
        await _add(hass, "update", update)
        state = hass.states.get(update.entity_id)
        assert state is not None
        shown = state.attributes
        assert (shown["in_progress"], shown["update_percentage"]) == (True, 40)
        assert (shown["installed_version"], shown["latest_version"]) == ("1.0", "1.1")
        assert shown["supported_features"] & UpdateEntityFeature.SPECIFIC_VERSION


async def test_each_panel_has_its_own_notify_action(hass: HomeAssistant) -> None:
    with core_part(
        "homeassistant.components.notify.legacy.BaseNotificationService"
        ".registered_targets",
        used_in="notifications.py",
        owners_lose="sending a notification to a panel from an automation",
    ):
        from custom_components.panel_assistant.notifications import (
            CONF_NOTIFY_SLUG,
            async_add_notify_target,
            async_remove_notify_target,
        )

        assert await async_setup_component(hass, "notify", {})
        assert await async_setup_component(hass, "persistent_notification", {})
        panels = [
            MockConfigEntry(domain=DOMAIN, data={CONF_NOTIFY_SLUG: slug})
            for slug in ("one", "two")
        ]
        for panel in panels:
            panel.add_to_hass(hass)
            await async_add_notify_target(hass, panel)
        # An offline panel's notification still waits in Home Assistant's list.
        await hass.services.async_call(
            "notify", f"{DOMAIN}_one", {"message": "Hello"}, blocking=True
        )
        pending = hass.data["persistent_notification"].values()
        assert [item["message"] for item in pending] == ["Hello"]

        async_remove_notify_target(hass, panels[0].entry_id)
        assert not hass.services.has_service("notify", f"{DOMAIN}_one")
        assert hass.services.has_service("notify", f"{DOMAIN}_two")


async def test_a_dismissed_notification_is_named_by_its_id(hass: HomeAssistant) -> None:
    with core_part(
        "the notifications passed to persistent_notification.async_register_callback",
        used_in="notifications.py",
        owners_lose="a dismissed notification's buttons going dead on the panel",
    ):
        from homeassistant.components import persistent_notification

        from custom_components.panel_assistant.notifications import (
            PanelNotificationService,
        )

        notifier = PanelNotificationService()
        persistent_notification.async_register_callback(
            hass, notifier.async_notifications_changed
        )
        persistent_notification.async_create(hass, "Hello", notification_id="one")
        record: Any = object()
        notifier.callbacks["one"] = notifier.callbacks["two"] = record
        notifier.tags["panel", "tag"] = "one"
        persistent_notification.async_dismiss(hass, "one")
        assert (list(notifier.callbacks), notifier.tags) == (["two"], {})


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


async def test_network_adapters_list_their_addresses(hass: HomeAssistant) -> None:
    with core_part(
        "the adapters returned by homeassistant.components.network.async_get_adapters",
        used_in="ha_url.py",
        owners_lose="a new panel finding Home Assistant by itself when the first"
        " address offered does not answer",
    ):
        from custom_components.panel_assistant.ha_url import async_panel_alternate_urls

        api: Any = SimpleNamespace(use_ssl=False, port=8123)
        hass.config.api = api
        assert await async_panel_alternate_urls(hass, None) == [
            "http://10.10.10.10:8123"
        ]
