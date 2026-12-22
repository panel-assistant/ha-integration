"""The panel as an Assist satellite, over its own session.

The panel owns the microphone, the wake word and its wake words' pipelines; it
streams 16 kHz mono PCM16 after a wake word and plays what it is handed. Home
Assistant runs the pipeline through the satellite entity
(``assist_satellite.py``), exactly as it does for every other satellite.

These requests and events carry it, all on the panel's session:

- ``voice_configuration``: the panel reports its wake words, which are active,
  and the pipeline each one runs. Sent after hello and whenever they change.
- ``voice_run``: a subscription for one conversation turn. Its result names a
  binary handler. An optional ``pipeline_id`` selects a saved Assist pipeline
  or ``preferred`` for Home Assistant's preferred pipeline; a continued turn
  repeats its selection. Each binary frame is that handler's byte then PCM, and a
  frame of only that byte ends the audio. Its events tell the panel to stop
  listening (``listen_end``), what speech-to-text heard (``transcript``, its
  ``text``), the reply as the agent writes it (``reply``, its ``text`` so far
  and ``final`` once the reply is complete), what to play (``play``) and that
  the turn is over (``end``). ``end`` may carry ``outcome``, how the
  conversation agent's response ended (``action_done``, ``query_answer`` or
  ``error``), and ``code``, the agent's error code or the pipeline's error
  code; both are absent when the turn produced neither.
- ``voice_played``: the panel finished playing a reply or an announcement, with
  ``outcome: "stopped"`` when the owner stopped it.
- ``voice_announce`` events on the hello subscription ask the panel to play an
  announcement, and optionally to listen afterwards.
- ``voice_verification`` on the hello subscription maps listening wake word
  IDs to phrases in ``wake_words``. While requested, a wake turn starts with
  the wake audio and reports its duration as ``wake_word_audio_ms``. A false
  detection ends quietly with outcome ``wake_word_rejected``. An empty map
  withdraws the request.
- ``voice_colors`` events on the hello subscription give the colour of each
  wake word's pipeline, which the panel's listening overlay takes. Home
  Assistant hands every pipeline one colour, kept for all panels, so a
  pipeline looks the same wherever it answers.
- ``voice_stream_frame`` carries one Sendspin message from a panel granted
  ``voice_stream_session``. ``voice_stream_ready`` admits audio after the
  panel has reserved its speaker, and ``voice_stream_stop`` takes it off the
  stream it names (see ``voice_stream.py``).

A binary handler lives for one turn, never a session, because a connection has
only 255 of them.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

import voluptuous as vol
import yarl
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    websocket_command,
)
from homeassistant.components.websocket_api.messages import event_message
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_platform
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.network import is_hass_url
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .repairs_microphone import async_reconcile_microphone_issue
from .repairs_permission import async_reconcile_permission_issue_for_voice
from .shared_settings import async_shared_settings
from .transport_protocol import (
    _CONTROL_CHARACTERS,
    CAPABILITY_VOICE,
    CAPABILITY_VOICE_STREAM_SESSION,
    ERR_SESSION_UNKNOWN,
    MANAGE_SETTINGS,
    _bounded_list,
    _code,
    _plain_string,
    _session_token,
    _strict_int,
)
from .transport_sessions import (
    async_get_sessions,
    async_manage,
    signal_session_changed,
)
from .voice_stream import VoiceStream, async_get_voice_stream
from .wake_words import async_get_shared_wake_words

if TYPE_CHECKING:
    from .assist_satellite import PanelAssistSatellite

_LOGGER = logging.getLogger(__name__)

COMMAND_VOICE_CONFIGURATION: Final = f"{DOMAIN}/voice_configuration"
COMMAND_VOICE_RUN: Final = f"{DOMAIN}/voice_run"
COMMAND_VOICE_PLAYED: Final = f"{DOMAIN}/voice_played"
OUTCOME_STOPPED: Final = "stopped"
COMMAND_VOICE_STREAM_FRAME: Final = f"{DOMAIN}/voice_stream_frame"
COMMAND_VOICE_STREAM_RESET: Final = f"{DOMAIN}/voice_stream_reset"
COMMAND_VOICE_STREAM_READY: Final = f"{DOMAIN}/voice_stream_ready"
COMMAND_VOICE_STREAM_STOP: Final = f"{DOMAIN}/voice_stream_stop"
EVENT_VOICE_ANNOUNCE: Final = "voice_announce"
EVENT_VOICE_VERIFICATION: Final = "voice_verification"
EVENT_VOICE_COLORS: Final = "voice_colors"

ERR_VOICE_UNAVAILABLE: Final = "voice_unavailable"
ERR_VOICE_STREAM_UNAVAILABLE: Final = "voice_stream_unavailable"
ERR_PIPELINE_NOT_FOUND: Final = "pipeline_not_found"
PREFERRED_PIPELINE: Final = "preferred"

MAX_WAKE_WORDS: Final = 32
# A turn whose audio stops arriving without its end frame ends here, so a
# panel that vanished mid-sentence cannot hold the pipeline open.
AUDIO_IDLE_TIMEOUT: Final = 5.0
# At most this much unsent audio is held for a turn, about 20 seconds.
MAX_QUEUED_FRAMES: Final = 2_000

_DATA_SATELLITES: Final = f"{DOMAIN}_voice_satellites"
_DATA_COLORS: Final = f"{DOMAIN}_voice_colors"
_COLORS_STORAGE_KEY: Final = f"{DOMAIN}.voice_colors"
_COLORS_STORAGE_VERSION: Final = 1

# Distinct, saturated hues that read as a tint over a light or a dark
# dashboard. The first is the overlay's colour before any is assigned.
PIPELINE_COLORS: Final = (
    "#00FF88",
    "#3D8BFF",
    "#FFB020",
    "#FF4FD8",
    "#22D3EE",
    "#9B6BFF",
    "#FF6B5B",
    "#B6F03C",
)
_ANNOUNCE_ID_PATTERN: Final = r"^[A-Za-z0-9_-]{1,64}\Z"
STREAM_ID_PATTERN: Final = _ANNOUNCE_ID_PATTERN
# One Sendspin WebSocket message is at most one 64 KiB Noise frame.
MAX_SENDSPIN_FRAME: Final = 65_535

MICROPHONE_PRESENCES: Final = frozenset({"proven", "unproven", "absent"})
MICROPHONE_CHECKS: Final = frozenset(
    {"not_run", "running", "passed", "silent", "no_audio"}
)
MAX_MICROPHONE_DETAIL: Final = 200


@dataclass(frozen=True, slots=True)
class MicrophoneCheck:
    """What the panel knows of its microphone, and what checking it found.

    A value this integration does not know, from a newer panel, is None:
    nothing to report.
    """

    presence: str | None
    check: str | None
    # The capture's own error, only when it delivered no audio.
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class WakeWord:
    """One wake word the panel can listen for."""

    id: str
    phrase: str
    languages: tuple[str, ...]
    # The SHA-256 of an imported model, from panels that report it (see
    # ``wake_words.py``); None for a bundled wake word.
    sha256: str | None = None


@dataclass(frozen=True, slots=True)
class VoiceConfiguration:
    """The panel's wake words, as it reported them."""

    enabled: bool
    wake_words: tuple[WakeWord, ...]
    active: tuple[str, ...]
    # Wake word ID to pipeline ID. Absent or blank means the preferred one.
    pipelines: Mapping[str, str]
    # Absent from panels that predate the microphone check.
    microphone: MicrophoneCheck | None = None
    # Whether the values are Panel Assistant's central voice settings rather
    # than the panel's own; False from panels that cannot follow them.
    central: bool = False
    # Central wake words the panel does not hold yet (a model still installing).
    missing: tuple[str, ...] = ()

    @property
    def listening(self) -> tuple[str, ...]:
        """The active wake words the panel holds, so can listen for."""
        held = {word.id for word in self.wake_words}
        return tuple(
            wake_word_id for wake_word_id in self.active if wake_word_id in held
        )

    def phrase(self, wake_word_id: str | None) -> str | None:
        """Return the phrase of one wake word."""
        return next((w.phrase for w in self.wake_words if w.id == wake_word_id), None)


_WAKE_WORD_SCHEMA: Final = vol.Schema(
    {
        vol.Required("id"): _code,
        vol.Required("wake_word"): _plain_string(64),
        vol.Optional("trained_languages", default=list): _bounded_list(
            16, _plain_string(16)
        ),
        vol.Optional("sha256", default=None): vol.Any(
            None, vol.Match(r"^[0-9a-f]{64}\Z")
        ),
    },
    extra=vol.REMOVE_EXTRA,
)


def _pipelines(value: Any) -> dict[str, str]:
    if type(value) is not dict or len(value) > MAX_WAKE_WORDS:
        raise vol.Invalid("expected a bounded map of wake word to pipeline")
    return {_code(key): _plain_string(64)(item) for key, item in value.items()}


def _known(value: Any, allowed: frozenset[str]) -> str | None:
    # A string first: a list or object from the wire is unhashable in a set lookup.
    return value if type(value) is str and value in allowed else None


def _microphone(value: Any) -> MicrophoneCheck | None:
    """Read the microphone report leniently: it never refuses a configuration."""
    if type(value) is not dict:
        return None
    presence = value.get("presence")
    check = value.get("check")
    detail = value.get("detail")
    if type(detail) is str:
        detail = _CONTROL_CHARACTERS.sub(" ", detail).strip()[:MAX_MICROPHONE_DETAIL]
    return MicrophoneCheck(
        presence=_known(presence, MICROPHONE_PRESENCES),
        check=_known(check, MICROPHONE_CHECKS),
        detail=detail if type(detail) is str and detail else None,
    )


def _configuration_consistent(msg: dict[str, Any]) -> dict[str, Any]:
    ids = [item["id"] for item in msg["wake_words"]]
    # A central wake word still installing is active but not held yet.
    if len(set(ids)) != len(ids) or not set(msg["active"]) <= {*ids, *msg["missing"]}:
        raise vol.Invalid("active wake words must be among the available ones")
    return msg


VOICE_CONFIGURATION_SCHEMA: Final = vol.All(
    vol.Schema(
        {
            vol.Required("type"): COMMAND_VOICE_CONFIGURATION,
            vol.Required("session"): _session_token,
            vol.Required("enabled"): bool,
            vol.Required("wake_words"): _bounded_list(
                MAX_WAKE_WORDS, _WAKE_WORD_SCHEMA
            ),
            vol.Required("active"): _bounded_list(MAX_WAKE_WORDS, _code),
            vol.Optional("pipelines", default=dict): _pipelines,
            vol.Optional("microphone", default=None): _microphone,
            vol.Optional("central", default=False): bool,
            vol.Optional("missing", default=list): _bounded_list(MAX_WAKE_WORDS, _code),
        },
        extra=vol.REMOVE_EXTRA,
    ),
    _configuration_consistent,
)

VOICE_RUN_SCHEMA: Final = vol.Schema(
    {
        vol.Required("type"): COMMAND_VOICE_RUN,
        vol.Required("session"): _session_token,
        # The wake word that started this turn; null when it continues a
        # conversation or follows an announcement.
        vol.Optional("wake_word_id", default=None): vol.Any(None, _code),
        vol.Optional("wake_word_audio_ms"): _strict_int(1, 3000),
        # A later turn of the same conversation repeats its pipeline selection
        # or wake word ID without speaking the wake phrase again.
        vol.Optional("continued", default=False): bool,
        vol.Optional("pipeline_id"): vol.All(_plain_string(64), vol.Match(r"\s*\S")),
    },
    extra=vol.REMOVE_EXTRA,
)


def _sendspin_frame(value: Any) -> bytes:
    """Return one base64 Sendspin message as bytes."""
    if not isinstance(value, str) or len(value) > (MAX_SENDSPIN_FRAME + 2) // 3 * 4:
        raise vol.Invalid("invalid frame")
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as err:
        raise vol.Invalid("invalid frame") from err


VOICE_STREAM_FRAME_SCHEMA: Final = vol.Schema(
    {
        vol.Required("type"): COMMAND_VOICE_STREAM_FRAME,
        vol.Required("session"): _session_token,
        vol.Required("frame"): _sendspin_frame,
        # Whether the Sendspin message was a text message.
        vol.Required("text"): bool,
    },
    extra=vol.REMOVE_EXTRA,
)

VOICE_STREAM_RESET_SCHEMA: Final = vol.Schema(
    {
        vol.Required("type"): COMMAND_VOICE_STREAM_RESET,
        vol.Required("session"): _session_token,
    },
    extra=vol.REMOVE_EXTRA,
)

VOICE_STREAM_STOP_SCHEMA: Final = vol.Schema(
    {
        vol.Required("type"): COMMAND_VOICE_STREAM_STOP,
        vol.Required("session"): _session_token,
        vol.Required("stream_id"): vol.Match(STREAM_ID_PATTERN),
    },
    extra=vol.REMOVE_EXTRA,
)

VOICE_STREAM_READY_SCHEMA: Final = VOICE_STREAM_STOP_SCHEMA.extend(
    {vol.Required("type"): COMMAND_VOICE_STREAM_READY}
)

VOICE_PLAYED_SCHEMA: Final = vol.Schema(
    {
        vol.Required("type"): COMMAND_VOICE_PLAYED,
        vol.Required("session"): _session_token,
        # Names an announcement; absent for a turn's reply.
        vol.Optional("announce_id"): vol.Match(_ANNOUNCE_ID_PATTERN),
        # Absent when it played to the end; "stopped" when the owner stopped it.
        vol.Optional("outcome"): str,
    },
    extra=vol.REMOVE_EXTRA,
)


def satellites(hass: HomeAssistant) -> dict[str, PanelAssistSatellite]:
    """Return the satellite entity of each entry that has one."""
    known: dict[str, PanelAssistSatellite] = hass.data.setdefault(_DATA_SATELLITES, {})
    return known


class PipelineColors:
    """Hands each pipeline one colour and keeps it, for every panel.

    A pipeline seen for the first time takes the least used colour, so the
    first few are all different; the assignment is stored and never moves.
    """

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the assignments, loaded on first use."""
        self._store: Store[dict[str, Any]] = Store(
            hass, _COLORS_STORAGE_VERSION, _COLORS_STORAGE_KEY
        )
        self._assigned: dict[str, int] | None = None
        self._lock = asyncio.Lock()

    async def async_colors(self, pipeline_ids: Iterable[str]) -> dict[str, str]:
        """Return the colour of each pipeline, assigning any new one."""
        async with self._lock:
            if self._assigned is None:
                stored = await self._store.async_load() or {}
                self._assigned = {
                    str(pipeline_id): index
                    for pipeline_id, index in dict(stored.get("pipelines", {})).items()
                    if type(index) is int and 0 <= index < len(PIPELINE_COLORS)
                }
            assigned = self._assigned
            wanted = list(dict.fromkeys(pipeline_ids))
            fresh = [
                pipeline_id for pipeline_id in wanted if pipeline_id not in assigned
            ]
            for pipeline_id in fresh:
                used = Counter(assigned.values())
                assigned[pipeline_id] = min(
                    range(len(PIPELINE_COLORS)), key=lambda index: (used[index], index)
                )
            if fresh:
                self._store.async_delay_save(lambda: {"pipelines": dict(assigned)}, 1.0)
            return {
                pipeline_id: PIPELINE_COLORS[assigned[pipeline_id]]
                for pipeline_id in wanted
            }


def pipeline_colors(hass: HomeAssistant) -> PipelineColors:
    """Return the one colour assignment Home Assistant keeps for all panels."""
    colors: PipelineColors | None = hass.data.get(_DATA_COLORS)
    if colors is None:
        colors = hass.data[_DATA_COLORS] = PipelineColors(hass)
    return colors


def panel_url(hass: HomeAssistant, url: str) -> str:
    """Return a Home Assistant URL relative to Home Assistant.

    The panel resolves it against the address its own session reached, which
    it has just proved; Home Assistant's idea of its own address may be one
    the panel cannot reach.
    """
    parsed = yarl.URL(url)
    if parsed.is_absolute() and is_hass_url(hass, url):
        return str(parsed.relative())
    return url


@dataclass(slots=True)
class VoiceRun:
    """One conversation turn the panel is streaming."""

    connection: ActiveConnection
    msg_id: int
    wake_word_id: str | None
    wake_word_phrase: str | None
    audio: asyncio.Queue[bytes | None]
    pipeline_id: str | None = None
    wake_word_audio_ms: int | None = None

    @callback
    def send(self, event: dict[str, Any]) -> None:
        """Send one event on the turn's subscription."""
        self.connection.send_message(event_message(self.msg_id, event))

    async def stream(self) -> AsyncIterator[bytes]:
        """Yield the turn's audio until its end frame, or until it stops."""
        while True:
            try:
                chunk = await asyncio.wait_for(self.audio.get(), AUDIO_IDLE_TIMEOUT)
            except TimeoutError:
                _LOGGER.debug("Voice audio stopped arriving; ending the turn")
                return
            if not chunk:
                return
            yield chunk


def _session_for(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> PanelAssistSatellite | None:
    session = async_get_sessions(hass).for_request(msg["session"], connection)
    if session is None:
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return None
    satellite = satellites(hass).get(session.entry_id)
    if CAPABILITY_VOICE not in session.capabilities or satellite is None:
        connection.send_error(
            msg["id"], ERR_VOICE_UNAVAILABLE, "Voice was not granted to this session."
        )
        return None
    return satellite


@callback
@websocket_command(VOICE_CONFIGURATION_SCHEMA)
def ws_voice_configuration(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Record the wake words the panel reports."""
    session = async_get_sessions(hass).for_request(msg["session"], connection)
    if session is None:
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return
    if CAPABILITY_VOICE not in session.capabilities:
        connection.send_error(
            msg["id"], ERR_VOICE_UNAVAILABLE, "Voice was not granted to this session."
        )
        return
    # Only turning voice on or off changes which grants the panel needs.
    switched = session.voice is None or session.voice.enabled != msg["enabled"]
    session.voice = VoiceConfiguration(
        enabled=msg["enabled"],
        wake_words=tuple(
            WakeWord(
                item["id"],
                item["wake_word"],
                tuple(item["trained_languages"]),
                item["sha256"],
            )
            for item in msg["wake_words"]
        ),
        active=tuple(msg["active"]),
        pipelines=msg["pipelines"],
        microphone=msg["microphone"],
        central=msg["central"],
        missing=tuple(msg["missing"]),
    )
    async_get_sessions(hass).mark_changed(session)
    if (entry := hass.config_entries.async_get_entry(session.entry_id)) is not None:
        async_reconcile_microphone_issue(hass, entry, session.voice)
        if switched:
            async_reconcile_permission_issue_for_voice(hass, entry)
        async_get_shared_wake_words(hass).converge(entry.entry_id)
        if (shared := async_shared_settings(hass)) is not None:
            shared.voice_reported(session)
    connection.send_result(msg["id"], {})


@callback
@websocket_command(vol.All(VOICE_RUN_SCHEMA))
def ws_voice_run(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Run one conversation turn from the panel's audio."""
    if (satellite := _session_for(hass, connection, msg)) is None:
        return
    if (entry := satellite.platform.config_entry) is None:
        connection.send_error(
            msg["id"], ERR_VOICE_UNAVAILABLE, "The satellite has no entry."
        )
        return
    pipeline_id = msg.get("pipeline_id")
    if (
        pipeline_id is not None
        and pipeline_id != PREFERRED_PIPELINE
        and not satellite.has_pipeline(pipeline_id)
    ):
        connection.send_error(
            msg["id"], ERR_PIPELINE_NOT_FOUND, "No such Assist pipeline."
        )
        return
    phrase = None
    session = async_get_sessions(hass).get(entry.entry_id)
    if not msg["continued"] and session is not None and session.voice is not None:
        phrase = session.voice.phrase(msg["wake_word_id"])
    duration = msg.get("wake_word_audio_ms")
    if duration is not None and not phrase:
        connection.send_error(
            msg["id"], "invalid_format", "Wake audio requires a wake phrase."
        )
        return
    audio: asyncio.Queue[bytes | None] = asyncio.Queue(MAX_QUEUED_FRAMES)

    @callback
    def _on_audio(_hass: HomeAssistant, _conn: ActiveConnection, data: bytes) -> None:
        if not data:
            # The end of the audio is never dropped: without it the turn waits
            # out the idle timeout. Make room by dropping the oldest frame.
            while True:
                try:
                    audio.put_nowait(None)
                except asyncio.QueueFull:
                    audio.get_nowait()
                else:
                    return
        try:
            audio.put_nowait(data)
        except asyncio.QueueFull:
            _LOGGER.debug("Voice audio queue full; dropping a frame")

    handler_id, unregister_handler = connection.async_register_binary_handler(_on_audio)
    registered = True

    @callback
    def unregister() -> None:
        # Core frees the slot by index, and a later turn may already hold it.
        nonlocal registered
        if registered:
            registered = False
            unregister_handler()

    run = VoiceRun(
        connection,
        msg["id"],
        msg["wake_word_id"],
        phrase,
        audio,
        pipeline_id=pipeline_id,
        wake_word_audio_ms=duration,
    )
    task = entry.async_create_background_task(
        hass, satellite.async_run(run), f"{satellite.entity_id}_voice_run"
    )

    @callback
    def _unsubscribe() -> None:
        # The panel ended the turn, or its connection closed.
        unregister()
        task.cancel()

    @callback
    def _done(_task: asyncio.Task[None]) -> None:
        unregister()
        connection.subscriptions.pop(msg["id"], None)

    task.add_done_callback(_done)
    connection.subscriptions[msg["id"]] = _unsubscribe
    connection.send_result(msg["id"], {"handler_id": handler_id})


@callback
@websocket_command(vol.All(VOICE_PLAYED_SCHEMA))
def ws_voice_played(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Note that the panel finished playing a reply or an announcement."""
    if (satellite := _session_for(hass, connection, msg)) is None:
        return
    satellite.async_played(msg.get("announce_id"), msg.get("outcome"))
    connection.send_result(msg["id"], {})


def _stream_session(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> tuple[VoiceStream, str] | None:
    session = async_get_sessions(hass).for_request(msg["session"], connection)
    if session is None:
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return None
    voice_stream = async_get_voice_stream(hass)
    if (
        CAPABILITY_VOICE_STREAM_SESSION not in session.capabilities
        or voice_stream is None
    ):
        connection.send_error(
            msg["id"],
            ERR_VOICE_STREAM_UNAVAILABLE,
            "The voice stream was not granted to this session.",
        )
        return None
    return voice_stream, session.token


@callback
@websocket_command(vol.All(VOICE_STREAM_FRAME_SCHEMA))
def ws_voice_stream_frame(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Hand the voice server one Sendspin message from the panel, in order."""
    if (found := _stream_session(hass, connection, msg)) is None:
        return
    voice_stream, token = found
    voice_stream.feed(token, msg["frame"], text=msg["text"])
    connection.send_result(msg["id"], {})


@websocket_command(vol.All(VOICE_STREAM_RESET_SCHEMA))
@async_response
async def ws_voice_stream_reset(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Acknowledge the boundary between an old player and its next handshake."""
    if (found := _stream_session(hass, connection, msg)) is None:
        return
    voice_stream, token = found
    await voice_stream.async_reset(token)
    # No await after attach: this result precedes frames from the fresh link.
    connection.send_result(msg["id"], {})


@callback
@websocket_command(vol.All(VOICE_STREAM_READY_SCHEMA))
def ws_voice_stream_ready(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Mark the named stream ready on the panel's current audio connection."""
    if (found := _stream_session(hass, connection, msg)) is None:
        return
    voice_stream, token = found
    voice_stream.mark_speaker_ready(token, msg["stream_id"])
    connection.send_result(msg["id"], {})


@websocket_command(vol.All(VOICE_STREAM_STOP_SCHEMA))
@async_response
async def ws_voice_stream_stop(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Take the panel off the stream it names: it has to stop speech itself."""
    if (found := _stream_session(hass, connection, msg)) is None:
        return
    voice_stream, token = found
    await voice_stream.async_stop_stream(token, msg["stream_id"])
    connection.send_result(msg["id"], {})


@callback
def async_setup_voice(hass: HomeAssistant) -> None:
    """Register the voice requests once for the domain, never per entry."""
    websocket_api.async_register_command(hass, ws_voice_configuration)
    websocket_api.async_register_command(hass, ws_voice_run)
    websocket_api.async_register_command(hass, ws_voice_played)
    websocket_api.async_register_command(hass, ws_voice_stream_frame)
    websocket_api.async_register_command(hass, ws_voice_stream_ready)
    websocket_api.async_register_command(hass, ws_voice_stream_stop)
    websocket_api.async_register_command(hass, ws_voice_stream_reset)


def satellite_unique_id(entry_id: str) -> str:
    """The unique ID of an entry's satellite entity."""
    return f"{entry_id}_assist_satellite"


def satellite_known(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Whether this panel has been a satellite before, so its entity is restored."""
    return (
        er.async_get(hass).async_get_entity_id(
            Platform.ASSIST_SATELLITE, DOMAIN, satellite_unique_id(entry.entry_id)
        )
        is not None
    )


async def async_load_voice(
    hass: HomeAssistant, entry: ConfigEntry, platforms: list[Platform]
) -> None:
    """Finish optional voice setup before recording it for unload."""
    previous = set(entity_platform.async_get_platforms(hass, DOMAIN))
    try:
        await hass.config_entries.async_forward_entry_setups(
            entry, [Platform.ASSIST_SATELLITE]
        )
    except Exception:
        _LOGGER.exception("Unable to load the panel's voice platform")
    # Forwarding does not return the platform's setup result. Core records it
    # only after setup and all entity-add tasks finish, including disabled
    # entities that never enter our satellite registry.
    loaded = [
        platform
        for platform in entity_platform.async_get_platforms(hass, DOMAIN)
        if platform not in previous
        and platform.domain == Platform.ASSIST_SATELLITE
        and platform.config_entry is entry
    ]
    if loaded and all(platform._setup_complete for platform in loaded):
        platforms.append(Platform.ASSIST_SATELLITE)
    elif loaded:
        # Core keeps the entity platform even when its setup fails. Remove
        # this attempt so a later hello can retry without half-registration.
        await hass.config_entries.async_forward_entry_unload(
            entry, Platform.ASSIST_SATELLITE
        )


@callback
def async_follow_voice(
    hass: HomeAssistant, entry: ConfigEntry, platforms: list[Platform]
) -> Callable[[], Awaitable[None]]:
    """Load voice when offered, and let unload await its pending setup."""
    task: asyncio.Task[None] | None = None

    @callback
    def _changed() -> None:
        nonlocal task
        if (
            entry.state is not ConfigEntryState.LOADED
            or Platform.ASSIST_SATELLITE in platforms
            or (task is not None and not task.done())
        ):
            return
        session = async_get_sessions(hass).get(entry.entry_id)
        if session is None or CAPABILITY_VOICE not in session.capabilities:
            return
        task = entry.async_create_task(
            hass,
            async_load_voice(hass, entry, platforms),
            f"{DOMAIN}_voice_platform",
            eager_start=False,
        )

    entry.async_on_unload(
        async_dispatcher_connect(hass, signal_session_changed(entry.entry_id), _changed)
    )
    _follow_voice_switch(hass, entry)

    async def _wait() -> None:
        if task is not None:
            await task

    return _wait


@callback
def _follow_voice_switch(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Keep the satellite entity enabled exactly while the panel's voice is on.

    The panel's ``voice_enabled`` setting is the one switch. While it is off,
    the entity is disabled by the integration rather than left unavailable;
    when it comes on, an entity the integration disabled is enabled again. An
    entity disabled by anyone else is never touched. Enabling the entity in
    Home Assistant turns voice on at the panel (maintainer, 2026-10-15).
    """
    registry = er.async_get(hass)
    unique_id = satellite_unique_id(entry.entry_id)

    def _voice() -> VoiceConfiguration | None:
        session = async_get_sessions(hass).get(entry.entry_id)
        if session is None or CAPABILITY_VOICE not in session.capabilities:
            return None
        voice: VoiceConfiguration | None = session.voice
        return voice

    def _entity() -> er.RegistryEntry | None:
        entity_id = registry.async_get_entity_id(
            Platform.ASSIST_SATELLITE, DOMAIN, unique_id
        )
        return None if entity_id is None else registry.async_get(entity_id)

    @callback
    def _sync() -> None:
        voice = _voice()
        entity = _entity()
        if voice is None or entity is None:
            return
        if not voice.enabled and entity.disabled_by is None:
            registry.async_update_entity(
                entity.entity_id, disabled_by=er.RegistryEntryDisabler.INTEGRATION
            )
        elif (
            voice.enabled and entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        ):
            # Core reloads the entry 30 s after an entity is enabled, ending the
            # panel's session; it skips the reload for an entity enabled from
            # CONFIG_ENTRY. Pass through it and add the satellite here instead.
            registry.async_update_entity(
                entity.entity_id, disabled_by=er.RegistryEntryDisabler.CONFIG_ENTRY
            )
            registry.async_update_entity(entity.entity_id, disabled_by=None)
            entry.async_create_task(hass, _add_satellite(), f"{DOMAIN}_voice_satellite")

    async def _add_satellite() -> None:
        from .assist_satellite import PanelAssistSatellite

        # A satellite still registered was disabled moments ago and is leaving.
        if (leaving := satellites(hass).get(entry.entry_id)) is not None:
            await leaving.async_remove()
        if entry.state is not ConfigEntryState.LOADED:
            return  # Unloading meanwhile; setup adds the satellite again.
        for platform in entity_platform.async_get_platforms(hass, DOMAIN):
            if (
                platform.domain == Platform.ASSIST_SATELLITE
                and platform.config_entry is entry
                and entry.entry_id not in satellites(hass)
            ):
                await platform.async_add_entities(
                    [PanelAssistSatellite(entry.entry_id)]
                )

    async def _turn_voice_on() -> None:
        session = async_get_sessions(hass).get(entry.entry_id)
        try:
            if session is None:
                raise HomeAssistantError("the panel is not connected")
            await async_manage(
                hass, session, MANAGE_SETTINGS, settings={"voice_enabled": "true"}
            )
        except HomeAssistantError as err:
            # An older panel refuses the setting; its satellite is disabled again.
            # On success the panel's next voice configuration settles it.
            _LOGGER.warning(
                "%s: the Assist entity was enabled, but the panel did not turn "
                "voice on: %s",
                entry.title,
                err,
            )
            _sync()

    @callback
    def _session_changed() -> None:
        # After the dispatch, so a satellite removed by being disabled is not
        # handed the same session change on its way out.
        hass.loop.call_soon(_sync)

    @callback
    def _registry_updated(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        data = event.data
        entity = _entity()
        if entity is None or data["entity_id"] != entity.entity_id:
            return
        if data["action"] == "create":
            # A new satellite starts enabled; disable it at once if voice is off.
            _sync()
            return
        if (
            data["action"] != "update"
            or data["changes"].get("disabled_by")
            is not er.RegistryEntryDisabler.INTEGRATION
            or entity.disabled_by is not None
        ):
            return
        voice = _voice()
        if voice is None:
            _LOGGER.warning(
                "%s: the Assist entity was enabled while the panel is not "
                "connected; turn voice on at the panel",
                entry.title,
            )
        elif not voice.enabled:
            entry.async_create_task(hass, _turn_voice_on(), f"{DOMAIN}_voice_on")

    entry.async_on_unload(
        async_dispatcher_connect(
            hass, signal_session_changed(entry.entry_id), _session_changed
        )
    )
    entry.async_on_unload(
        hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _registry_updated)
    )
