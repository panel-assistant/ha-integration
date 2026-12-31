"""A panel's camera, its screen, and its voice for a call."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from functools import partial
from typing import Any

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.components.stream import Stream
from homeassistant.const import Platform
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.entity import EntityPlatformState
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later
from yarl import URL

from .const import DOMAIN, help_url
from .native import NativeEntity, async_setup_native_platform
from .panel_names import panel_display_name
from .runtime import HaPaneldConfigEntry
from .transport_protocol import FEATURE_TALK_BACK, OUTCOME_APPLIED
from .transport_sessions import PanelSession, session_manages
from .ui_relay import async_manage

# Remove this fallback when the minimum Core version reaches 2026.11. Older ones
# never ask for the capabilities that need it.
try:
    from homeassistant.components.camera import (  # type: ignore[attr-defined]
        CameraEntityCapabilities,
    )
except ImportError:
    CameraEntityCapabilities = None

_LOGGER = logging.getLogger(__name__)
SCREENSHOT_INTERVAL = 10.0
# Longer than the 10 seconds between the pictures a dashboard asks for.
PICTURE_LINGER = 15.0


def _rtsp_url(entry: HaPaneldConfigEntry, path: str) -> str:
    """Return a stream of the panel at its current address."""
    return str(
        URL.build(
            scheme="rtsp",
            host=entry.runtime_data.client.address.host,
            port=8554,
            path=path,
        )
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HaPaneldConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add each camera the panel describes."""

    def factory(
        entry_id: str, session: PanelSession, descriptor: Mapping[str, Any]
    ) -> NativeCamera | ScreenshotCamera | IntercomCamera:
        if descriptor["channel"] == "screenshot":
            return ScreenshotCamera(entry_id, session, descriptor)
        if descriptor["channel"] == "intercom":
            return IntercomCamera(entry, session, descriptor)
        return NativeCamera(entry, session, descriptor)

    async_setup_native_platform(
        hass, entry, Platform.CAMERA, async_add_entities, factory
    )


class ScreenshotCamera(NativeEntity, Camera):
    """What is on the panel's screen, captured afresh for every request.

    A camera rather than an image: a dashboard asks a camera for its picture
    again and again, but goes on showing the one an image entity gave it.
    Nothing is kept here, so a panel that does not answer gives no picture.
    """

    # A viewed camera is polled at this interval, and each picture is a capture.
    _attr_frame_interval = SCREENSHOT_INTERVAL

    def __init__(
        self, entry_id: str, session: PanelSession, descriptor: Mapping[str, Any]
    ) -> None:
        NativeEntity.__init__(self, entry_id, session, descriptor)
        Camera.__init__(self)
        self.content_type = "image/png"

    @property
    def available(self) -> bool:
        """Offer a picture only while the panel can be asked for one now.

        Never once Core removes it: a stream somebody left open still asks.
        """
        session = self.session
        return (
            self._platform_state is not EntityPlatformState.REMOVED
            and session is not None
            and session.full_sync_complete
            and session_manages(session)
            and super().available
        )

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """Ask the panel for its screen; a panel that has gone gives nothing."""
        session = self.session
        if session is None or not self.available:
            return None
        try:
            outcome, image = await async_manage(
                self.hass, session, "screenshot", {}, None
            )
        except HomeAssistantError:
            return None
        if (
            outcome.outcome != OUTCOME_APPLIED
            or self.session is not session
            or not self.available
        ):
            return None
        return image

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Opt this class's lifecycle override in to in-place renames too."""
        super().async_entity_id_changed(old_entity_id)


class IntercomCamera(NativeEntity, Camera):
    """A panel's voice, which a call names whatever the panel's camera does.

    Home Assistant can only talk through a camera entity, so this is one. It has
    no picture, so it is hidden and offers none.
    """

    _attr_entity_registry_visible_default = False

    def __init__(
        self,
        entry: HaPaneldConfigEntry,
        session: PanelSession,
        descriptor: Mapping[str, Any],
    ) -> None:
        NativeEntity.__init__(self, entry.entry_id, session, descriptor)
        Camera.__init__(self)
        self._entry = entry

    @property
    def camera_entity_capabilities(self) -> Any:
        """Offer to talk: a panel describes this only when it can play a caller."""
        return CameraEntityCapabilities(two_way_audio=True)

    @property
    def supported_features(self) -> CameraEntityFeature:
        """Withdraw the stream's providers while the panel is away."""
        return CameraEntityFeature.STREAM if self.available else CameraEntityFeature(0)

    async def stream_source(self) -> str | None:
        """Resolve the panel's current address."""
        return _rtsp_url(self._entry, "/intercom") if self.available else None

    async def async_create_stream(self) -> Stream | None:
        """Open no video stream: it would wait for a picture and then give up."""
        return None

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """Give no picture."""
        return None

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Opt this class's lifecycle override in to in-place renames too."""
        super().async_entity_id_changed(old_entity_id)


class NativeCamera(NativeEntity, Camera):
    """Snapshots and RTSP media from the currently verified panel address."""

    def __init__(
        self,
        entry: HaPaneldConfigEntry,
        session: PanelSession,
        descriptor: Mapping[str, Any],
    ) -> None:
        NativeEntity.__init__(self, entry.entry_id, session, descriptor)
        Camera.__init__(self)
        self._entry = entry
        self._media_generation = 0
        self._stream_issue = f"camera_stream_{entry.entry_id}"
        self._recovery: asyncio.Task[None] | None = None
        self._cancel_linger: CALLBACK_TYPE | None = None
        self._provider_refresh_lock = asyncio.Lock()
        self._media_owner: tuple[PanelSession | None, str] | None = None

    @property
    def available(self) -> bool:
        """Admit media only from a live, synced session, never while Core removes it.

        Unlike the other native entities, the camera does not stay available
        on the last session while the panel reconnects: a connection loss
        revokes its media, and a new session admits it only after its full sync.
        """
        session = self.session
        return (
            self._platform_state is not EntityPlatformState.REMOVED
            and session is not None
            and session.full_sync_complete
            and super().available
        )

    async def async_refresh_providers(self, *, write_state: bool = True) -> None:
        """Serialize Core provider lifecycle and recheck after awaited registration."""
        async with self._provider_refresh_lock:
            await super().async_refresh_providers(
                write_state=write_state and self.available
            )
            if not self.available or not self.is_on:
                await super().async_refresh_providers(
                    write_state=write_state and self.available
                )

    @property
    def is_on(self) -> bool:
        """Deliberate off remains available and can still receive commands."""
        return self.reported_value is True

    @property
    def supported_features(self) -> CameraEntityFeature:
        """Withdraw streaming providers while media is unavailable or disabled."""
        features = CameraEntityFeature.ON_OFF
        if self.available and self.is_on:
            features |= CameraEntityFeature.STREAM
        return features

    @property
    def camera_entity_capabilities(self) -> Any:
        """Offer to talk while the panel's app plays a caller and it has a speaker."""
        session = self.session
        return CameraEntityCapabilities(
            two_way_audio=session is not None
            and FEATURE_TALK_BACK in session.features
            and "media" in session.descriptors
        )

    def _media_identity(self) -> tuple[int, PanelSession | None, str]:
        return (
            self._media_generation,
            self.session,
            str(self._entry.runtime_data.client.address.base_url),
        )

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """Wait for a stream keyframe and discard an image whose owner changed."""
        if not self.available or not self.is_on:
            return None
        stream = await self.async_create_stream()
        if stream is None:
            return None
        self._stop_linger()
        identity = self._media_identity()
        image = await stream.async_get_image(width, height, wait_for_next_keyframe=True)
        if not self.available or not self.is_on or self._media_identity() != identity:
            return None
        if image:
            self._stop_linger()  # another picture may have arrived meanwhile
            self._cancel_linger = async_call_later(
                self.hass, PICTURE_LINGER, partial(self._close_unwatched, stream)
            )
        return image

    @callback
    def _close_unwatched(self, stream: Stream, _now: datetime) -> None:
        """Stop a stream that only gave pictures, and with it the panel's camera.

        Core does the same itself, but after a minute. The stream stays for the
        next picture, because Core never forgets one that it created. It has an
        access token once somebody asks to watch it.
        """
        self._cancel_linger = None
        output = stream.outputs().get("hls")
        if (
            output is not None
            and stream is self.stream
            and stream.access_token is None
            and not stream.dynamic_stream_settings.preload_stream
        ):
            self.hass.async_create_task(stream.remove_provider(output))

    @callback
    def _stop_linger(self) -> None:
        if self._cancel_linger is not None:
            self._cancel_linger()
            self._cancel_linger = None

    async def stream_source(self) -> str | None:
        """Resolve only the integration's current panel, never a reported URL."""
        if not self.available or not self.is_on:
            return None
        return _rtsp_url(self._entry, "/live")

    async def async_create_stream(self) -> Stream | None:
        """Do not reuse an old stream or complete creation across a privacy stop."""
        if not self.available or not self.is_on:
            return None
        if self.stream is not None and self.stream.source != await self.stream_source():
            self._invalidate_media()
        identity = self._media_identity()
        stream = await super().async_create_stream()
        if not self.available or not self.is_on or self._media_identity() != identity:
            if stream is not None:
                if self.stream is stream:
                    self.stream = None
                await self._async_stop_stream(stream)
            return None
        if stream is not None:
            stream.set_update_callback(partial(self._stream_updated, stream, identity))
        return stream

    @callback
    def _stream_updated(
        self, stream: Stream, identity: tuple[int, PanelSession | None, str]
    ) -> None:
        """Keep Core's state update and report failures only for the live camera."""
        if stream is not self.stream or identity != self._media_identity():
            return
        self.async_write_ha_state()
        if not self.available or not self.is_on:
            return
        self._cancel_recovery()
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self._stream_issue)
        if stream.available:
            # Core also reports available on retry and stop. Wait for new video.
            if issue is None or not (outputs := stream.outputs()):
                return
            previous = {output: output.last_segment for output in outputs.values()}

            async def recovered() -> None:
                # Removing a viewer wakes recv() even if recording continues.
                # Recheck all live outputs before waiting on a surviving one.
                while stream is self.stream and identity == self._media_identity():
                    current = stream.outputs()
                    if not current:
                        return
                    if any(
                        output.last_segment is not None
                        and output.last_segment is not previous.get(output)
                        for output in current.values()
                    ):
                        ir.async_delete_issue(self.hass, DOMAIN, self._stream_issue)
                        return
                    await next(iter(current.values())).recv()

            self._recovery = self.hass.async_create_background_task(
                recovered(), "Wait for panel camera video"
            )
            return
        if issue is not None and issue.active:
            return
        panel = panel_display_name(self.hass, self._entry)
        _LOGGER.warning(
            "Home Assistant could not open the camera stream to %s on TCP 8554", panel
        )
        url = help_url("repair", issue="camera_stream")
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._stream_issue,
            is_fixable=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key="camera_stream",
            translation_placeholders={"panel": panel, "learn_more_url": url},
            learn_more_url=url,
            data={"entry_id": self._entry_id},
        )

    @staticmethod
    async def _async_stop_stream(stream: Stream) -> None:
        # stop() intentionally preserves a preloaded worker; privacy stops must
        # stop that worker too without changing the user's stored preference.
        stream.dynamic_stream_settings = replace(
            stream.dynamic_stream_settings, preload_stream=False
        )
        await stream.stop()

    @callback
    def _cancel_recovery(self) -> None:
        if self._recovery is not None:
            self._recovery.cancel()
            self._recovery = None

    @callback
    def _detach_stream(self) -> Stream | None:
        self._media_generation += 1
        if (stream := self.stream) is not None:
            self._stop_linger()
            self._cancel_recovery()
            ir.async_delete_issue(self.hass, DOMAIN, self._stream_issue)
            self.stream = None
        return stream

    @callback
    def _invalidate_media(self) -> None:
        if (stream := self._detach_stream()) is not None:
            self.hass.async_create_task(self._async_stop_stream(stream))

    @callback
    def handle_observation(self) -> None:
        if not self.available or not self.is_on:
            self._invalidate_media()

    @callback
    def _refresh(self) -> None:
        if self._platform_state is EntityPlatformState.REMOVED:
            return
        owner = (self.session, str(self._entry.runtime_data.client.address.base_url))
        if owner != self._media_owner or not self.available or not self.is_on:
            self._invalidate_media()
        self._media_owner = owner
        super()._refresh()

    async def async_turn_on(self) -> None:
        """Enable the panel's existing camera setting through native approval."""
        await self.async_command(True)

    async def async_turn_off(self) -> None:
        """Disable capture using the same native setting as the panel UI."""
        await self.async_command(False)

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Opt this class's lifecycle override in to in-place renames too."""
        super().async_entity_id_changed(old_entity_id)

    async def async_will_remove_from_hass(self) -> None:
        """Release media when the entry or entity is unloaded."""
        if (stream := self._detach_stream()) is not None:
            await self._async_stop_stream(stream)
        await super().async_will_remove_from_hass()
