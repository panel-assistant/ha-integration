"""The panel's speaker as a media player, dormant unless native entities are on."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Final

from homeassistant.components import media_source
from homeassistant.components.media_player import MediaPlayerEntity
from homeassistant.components.media_player.browse_media import (
    BrowseMedia,
    async_process_play_media_url,
)
from homeassistant.components.media_player.const import (
    MediaPlayerEntityFeature,
    MediaPlayerState,
)
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .native import NativeEntity, async_setup_native_platform
from .runtime import HaPaneldConfigEntry
from .transport_protocol import STATE_KNOWN
from .transport_sessions import Observation, PanelSession, async_send_command
from .voice import panel_url
from .voice_stream import Listener, async_get_voice_stream

# The volume has one path, the volume channel; with this player beside it the
# panel has no separate volume number (see ``native.SHOWN_BY``).
VOLUME_CHANNEL: Final = "volume"

_STATES: Final = {
    "idle": MediaPlayerState.IDLE,
    "playing": MediaPlayerState.PLAYING,
    "paused": MediaPlayerState.PAUSED,
    "buffering": MediaPlayerState.BUFFERING,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HaPaneldConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the media player a panel with a speaker describes."""
    async_setup_native_platform(
        hass, entry, Platform.MEDIA_PLAYER, async_add_entities, NativeMediaPlayer
    )


@dataclass(slots=True)
class _AskedVolume:
    """A level sent to the panel, and the panel's report at that moment."""

    level: float
    reported: Observation | None
    # The percentages sent before it that the panel may still report.
    earlier: tuple[int, ...] = ()
    answered: bool = False

    def leads(self, report: Observation | None) -> bool:
        """Whether the panel's report is still older than this level."""
        return not self.answered or self.reported is report

    def heard(self, report: Observation | None) -> None:
        """Take in a new report: an earlier level's late one says nothing new."""
        if report is not None and report.value in self.earlier:
            self.earlier = self.earlier[self.earlier.index(report.value) + 1 :]
            self.reported = report
        else:
            self.earlier = ()


def _volume_report(session: PanelSession | None) -> Observation | None:
    return None if session is None else session.observations.get(VOLUME_CHANNEL)


class NativeMediaPlayer(NativeEntity, MediaPlayerEntity):
    """What the panel plays: media, announcements and voice replies."""

    _asked: _AskedVolume | None = None
    _attr_supported_features = (
        MediaPlayerEntityFeature.PLAY_MEDIA
        | MediaPlayerEntityFeature.PAUSE
        | MediaPlayerEntityFeature.PLAY
        | MediaPlayerEntityFeature.STOP
        | MediaPlayerEntityFeature.VOLUME_SET
        | MediaPlayerEntityFeature.VOLUME_STEP
        | MediaPlayerEntityFeature.VOLUME_MUTE
        | MediaPlayerEntityFeature.MEDIA_ANNOUNCE
        | MediaPlayerEntityFeature.BROWSE_MEDIA
    )

    @property
    def state(self) -> MediaPlayerState | None:
        """Return what the panel reports it is doing."""
        value = self.reported_value
        return None if value is None else _STATES[value["state"]]

    @property
    def is_volume_muted(self) -> bool | None:
        """Return whether the panel's media stream is muted."""
        value = self.reported_value
        return None if value is None else bool(value["muted"])

    @property
    def volume_level(self) -> float | None:
        """Return the volume channel's reported value as a fraction."""
        observation = _volume_report(self.shown)
        if observation is None or observation.state != STATE_KNOWN:
            return None
        return float(observation.value) / 100

    @callback
    def _observed(self, channels: frozenset[str]) -> None:
        if VOLUME_CHANNEL in channels:
            if self._asked is not None:
                self._asked.heard(_volume_report(self.shown))
            if self._channel not in channels:
                self.async_write_ha_state()
        super()._observed(channels)

    async def async_set_volume_level(self, volume: float) -> None:
        """Set the volume through the volume channel."""
        last, report = self._asked, _volume_report(self.shown)
        earlier: tuple[int, ...] = ()
        if last is not None and last.leads(report):
            earlier = (*last.earlier, round(last.level * 100))
        asked = self._asked = _AskedVolume(volume, report, earlier)
        try:
            await async_send_command(
                self.hass, self.session, VOLUME_CHANNEL, round(volume * 100)
            )
        except HomeAssistantError:
            if self._asked is asked:
                self._asked = None
            raise
        finally:
            asked.answered = True

    async def async_volume_up(self) -> None:
        """Raise the volume one step."""
        await self._async_step_volume(self.volume_step)

    async def async_volume_down(self) -> None:
        """Lower the volume one step."""
        await self._async_step_volume(-self.volume_step)

    async def _async_step_volume(self, step: float) -> None:
        """Step from the level last asked for until the panel's report follows it."""
        level = self.volume_level
        if level is None:
            return
        asked = self._asked
        if asked is not None and asked.leads(_volume_report(self.shown)):
            level = asked.level
        target = max(0.0, min(1.0, level + step))
        if target != level:
            await self.async_set_volume_level(target)

    async def async_mute_volume(self, mute: bool) -> None:
        """Mute or unmute the panel's media stream."""
        await self.async_command({"action": "mute", "muted": mute})

    async def async_media_play(self) -> None:
        """Resume paused media."""
        await self.async_command({"action": "resume"})

    async def async_media_pause(self) -> None:
        """Pause the media."""
        await self.async_command({"action": "pause"})

    async def async_media_stop(self) -> None:
        """End the media and the current announcement."""
        await self.async_command({"action": "stop"})

    async def async_play_media(
        self, media_type: str, media_id: str, **kwargs: Any
    ) -> None:
        """Play a URL or a media source, as media or as an announcement."""
        # The service's field name: Home Assistant 2027.1 deprecates its constant,
        # and 2026.8 does not have the replacement yet.
        announce = bool(kwargs.get("announce"))
        # One announcement to several panels in one call: one stream, in step.
        key = (None if self._context is None else self._context.id, media_id)
        if media_source.is_media_source_id(media_id):
            item = await media_source.async_resolve_media(
                self.hass, media_id, self.entity_id
            )
            media_id = item.url
        url = async_process_play_media_url(self.hass, media_id, allow_relative_url=True)
        command = {
            "action": "play",
            "url": panel_url(self.hass, url),
            "announce": announce,
        }
        voice_stream = async_get_voice_stream(self.hass)
        session = self.session
        if announce and voice_stream is not None and session is not None:
            try:
                source = async_process_play_media_url(self.hass, media_id)
            except HomeAssistantError:
                source = None
            sent: asyncio.Task[None] | None = None

            def _play(stream_id: str) -> bool:
                # Started eagerly, so the command is on the session before
                # the stream's first frame.
                nonlocal sent
                sent = self.hass.async_create_task(
                    self.async_command(
                        command | {"stream": True, "stream_id": stream_id}
                    ),
                    eager_start=True,
                )
                return not (sent.done() and sent.exception() is not None)

            if source is not None and await voice_stream.async_announce(
                key, Listener(session.voice_stream_client_id, _play), (source,)
            ):
                assert sent is not None
                await sent
                return
        await self.async_command(command)

    async def async_browse_media(
        self, media_content_type: str | None = None, media_content_id: str | None = None
    ) -> BrowseMedia:
        """Browse the media sources, audio only."""
        return await media_source.async_browse_media(
            self.hass,
            media_content_id,
            content_filter=lambda item: item.media_content_type.startswith("audio/"),
        )
