"""A live broadcast from a dashboard to chosen panels.

Someone holds the Broadcast card's button and speaks. The card asks to start,
then sends 16-bit mono PCM as binary frames on its own Home Assistant
connection; a frame with no sound means the sender let go. Each chosen panel
plays a short chime and then the speech, in step with the others, as a
streamed announcement on its media channel. Nothing is recorded or kept.
"""

from __future__ import annotations

import asyncio
import logging
import math
from array import array
from typing import Any, Final

import voluptuous as vol
from homeassistant.components import frontend, websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import websocket_command
from homeassistant.components.websocket_api.messages import event_message
from homeassistant.core import HomeAssistant, callback

from .browser_panel import STATIC_URL
from .build import INTEGRATION_BUILD
from .const import DOMAIN
from .panel_names import panel_display_name
from .transport_sessions import PanelSession, async_get_sessions, async_send_command
from .voice_stream import (
    OUTCOME_PLAYED,
    OUTCOME_PREEMPTED,
    Listener,
    LiveAudio,
    VoiceStream,
    async_get_voice_stream,
)

_LOGGER = logging.getLogger(__name__)

RATE: Final = 16_000
MAX_SECONDS: Final = 60
# After the sender's last sound: what is already queued plays out, then each
# panel reports. A panel that has said nothing by then did not play.
END_TIMEOUT: Final = 10.0
MEDIA_CHANNEL: Final = "media"
# The panel wants an address beside a stream. It never plays this one.
STREAM_ADDRESS: Final = f"/{DOMAIN}/broadcast"

RESULT_PLAYED: Final = "played"
RESULT_OFFLINE: Final = "offline"
RESULT_INTERRUPTED: Final = "interrupted"
RESULT_FAILED: Final = "failed"
_RESULTS: Final = {OUTCOME_PLAYED: RESULT_PLAYED, OUTCOME_PREEMPTED: RESULT_INTERRUPTED}


def _chime() -> bytes:
    """Two short falling notes, so a room knows a voice is coming."""
    samples = array("h")
    for pitch, seconds in ((880.0, 0.14), (659.25, 0.26)):
        count = int(RATE * seconds)
        for index in range(count):
            # A quick rise so it does not click, then a fade to nothing.
            shape = min(1.0, index / (RATE * 0.005)) * (1 - index / count) ** 2
            samples.append(
                int(9000 * shape * math.sin(2 * math.pi * pitch * index / RATE))
            )
    samples.extend([0] * (RATE // 20))
    return samples.tobytes()


CHIME: Final = _chime()


def _speaker(
    hass: HomeAssistant, voice_stream: VoiceStream | None, entry_id: str
) -> PanelSession | None:
    """Return the panel's session if it can play a broadcast now."""
    session = async_get_sessions(hass).get(entry_id)
    if (
        session is None
        or voice_stream is None
        or MEDIA_CHANNEL not in session.descriptors
        or not voice_stream.ready(session.voice_stream_client_id)
    ):
        return None
    return session


@websocket_command({vol.Required("type"): f"{DOMAIN}/broadcast/rooms"})
@callback
def ws_rooms(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """List the panels a broadcast can go to, by name."""
    voice_stream = async_get_voice_stream(hass)
    sessions = async_get_sessions(hass)
    # A panel the owner has disabled is not a room to choose.
    entries = sorted(
        hass.config_entries.async_entries(DOMAIN, include_disabled=False),
        key=lambda entry: (panel_display_name(hass, entry).casefold(), entry.entry_id),
    )
    connection.send_result(
        msg["id"],
        [
            {
                "id": entry.entry_id,
                "name": panel_display_name(hass, entry),
                "available": _speaker(hass, voice_stream, entry.entry_id) is not None,
            }
            for entry in entries
            # A connected panel that describes no speaker is not a room.
            if (session := sessions.get(entry.entry_id)) is None
            or MEDIA_CHANNEL in session.descriptors
        ],
    )


@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/broadcast/start",
        vol.Required("rooms"): vol.All([str], vol.Length(min=1, max=64), vol.Unique()),
    }
)
@callback
def ws_start(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Relay one held-button broadcast and report how it ended in each room."""
    msg_id: int = msg["id"]
    voice_stream = async_get_voice_stream(hass)
    listeners: dict[str, Listener] = {}  # by room, for each panel that can play
    refused: set[str] = set()  # rooms whose panel would not take the command
    outcomes: dict[str, str] = {}  # how the stream ended in each room it reached
    playing: set[str] | None = None  # the rooms it reached, once that is known
    ended = asyncio.Event()

    def _listener(room: str, session: PanelSession) -> Listener:
        def _play(stream_id: str) -> bool:
            # Started eagerly, so the command is on the session before the
            # stream's first frame.
            sent = hass.async_create_task(
                async_send_command(
                    hass,
                    session,
                    MEDIA_CHANNEL,
                    {
                        "action": "play",
                        "url": STREAM_ADDRESS,
                        "announce": True,
                        "stream": True,
                        "stream_id": stream_id,
                    },
                ),
                eager_start=True,
            )

            def _sent(task: asyncio.Task[None]) -> None:
                if task.cancelled() or task.exception() is not None:
                    refused.add(room)

            if sent.done():
                _sent(sent)
            else:
                sent.add_done_callback(_sent)
            return room not in refused

        def _ended(outcome: str) -> None:
            outcomes[room] = _RESULTS.get(outcome, RESULT_FAILED)
            if playing is not None and outcomes.keys() >= playing:
                ended.set()

        return Listener(session.voice_stream_client_id, _play, ended=_ended)

    for room in msg["rooms"]:
        if (session := _speaker(hass, voice_stream, room)) is not None:
            listeners[room] = _listener(room, session)

    audio = LiveAudio(RATE)
    audio.feed(CHIME)
    received = 0

    @callback
    def _frame(_hass: HomeAssistant, _connection: ActiveConnection, pcm: bytes) -> None:
        nonlocal received
        received += len(pcm)
        # An odd or oversized frame is not this card's; it ends the broadcast.
        if len(pcm) % 2 or len(pcm) > RATE * 2 or received > MAX_SECONDS * RATE * 2:
            pcm = b""
        audio.feed(pcm or None)

    handler, unregister = connection.async_register_binary_handler(_frame)
    limit = hass.loop.call_later(MAX_SECONDS, audio.feed, None)

    @callback
    def _stop() -> None:
        """The sender let go, left or was cut off: end the speech and tidy up."""
        limit.cancel()
        unregister()
        audio.feed(None)

    async def _run() -> None:
        nonlocal playing
        try:
            if voice_stream is not None and listeners:
                reached = await voice_stream.async_play_live(
                    list(listeners.values()), audio
                )
                playing = {
                    room
                    for room, listener in listeners.items()
                    if listener.client_id in reached
                }
                if not outcomes.keys() >= playing:
                    async with asyncio.timeout(MAX_SECONDS + END_TIMEOUT):
                        await ended.wait()
        except TimeoutError:
            _LOGGER.debug("A broadcast ended without every room reporting")
        finally:
            # One result for every room asked for. A panel that left between
            # the list and the start is offline, like one that was never there.
            results = {
                room: RESULT_FAILED
                if room in refused
                else RESULT_OFFLINE
                if room not in (playing or ())
                else outcomes.get(room, RESULT_FAILED)
                for room in msg["rooms"]
            }
            if connection.subscriptions.pop(msg_id, None) is not None:
                _stop()
                connection.send_message(
                    event_message(msg_id, {"kind": "end", "rooms": results})
                )

    connection.subscriptions[msg_id] = _stop
    connection.send_result(msg_id)
    connection.send_message(
        event_message(
            msg_id,
            {
                "kind": "ready",
                "handler": handler,
                "rate": RATE,
                "max_seconds": MAX_SECONDS,
            },
        )
    )
    hass.async_create_background_task(_run(), f"{DOMAIN} broadcast")


@callback
def async_setup_broadcast(hass: HomeAssistant) -> None:
    """Register the broadcast commands and load the Broadcast card on dashboards."""
    websocket_api.async_register_command(hass, ws_rooms)
    websocket_api.async_register_command(hass, ws_start)
    frontend.add_extra_js_url(
        hass, f"{STATIC_URL}/broadcast-card.js?v={INTEGRATION_BUILD}"
    )
