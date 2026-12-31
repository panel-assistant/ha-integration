"""A live broadcast from a dashboard to chosen panels.

Someone holds the Broadcast card's button and speaks. The card asks to start,
then sends 16-bit mono PCM as binary frames on its own Home Assistant
connection; an empty frame means the sender let go. Each chosen panel
plays a short chime and then the speech, in step with the others, as a
streamed announcement on its media channel. Nothing is recorded or kept, and
nothing plays, not even the chime, before someone is heard.

On a panel's own dashboard the page never holds the microphone. The card's start
names that panel as its ``source`` and waits. Only then does the card ask the
panel app to talk. The app opens the microphone, only for a press on that
panel, and sends the sound on the panel's session with
``broadcast_audio``. That sound goes to the start that is waiting and to no
other, so what is said at a panel plays only in the rooms chosen for that press.
Nothing here can ask a panel to open its microphone.
"""

from __future__ import annotations

import asyncio
import logging
import math
from array import array
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

import voluptuous as vol
from homeassistant.components import frontend, websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.const import ERR_NOT_FOUND
from homeassistant.components.websocket_api.decorators import websocket_command
from homeassistant.components.websocket_api.messages import event_message
from homeassistant.config_entries import SIGNAL_CONFIG_ENTRY_CHANGED, ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .browser_panel import STATIC_URL
from .build import INTEGRATION_BUILD
from .const import DOMAIN
from .device_areas import device_area_id
from .panel_names import panel_display_name
from .subscription_end import send_ended
from .transport_protocol import CAPABILITY_VOICE, ERR_SESSION_UNKNOWN, _session_token
from .transport_sessions import (
    SIDEBAR_SESSION,
    SIGNAL_SIDEBAR,
    PanelSession,
    async_get_sessions,
    async_send_command,
)
from .voice import ERR_VOICE_UNAVAILABLE
from .voice_stream import (
    LAST_FRAME_US,
    OUTCOME_FAILED,
    OUTCOME_PLAYED,
    OUTCOME_PREEMPTED,
    OUTCOME_SILENT,
    SIGNAL_PLAYER_READY_CHANGED,
    SLICE_MS,
    Listener,
    LiveAudio,
    VoiceStream,
    async_get_voice_stream,
)

_LOGGER = logging.getLogger(__name__)

# Someone is already speaking at that panel, or about to.
ERR_BUSY: Final = "busy"
COMMAND_BROADCAST_AUDIO: Final = f"{DOMAIN}/broadcast_audio"
BROADCAST_AUDIO_SCHEMA: Final = vol.Schema(
    {
        vol.Required("type"): COMMAND_BROADCAST_AUDIO,
        vol.Required("session"): _session_token,
    },
    extra=vol.REMOVE_EXTRA,
)

RATE: Final = 16_000
MAX_SECONDS: Final = 60
# A press in which nobody is heard for this long ends: no microphone was opened,
# or the one that was gives nothing.
CLAIM_TIMEOUT: Final = 5.0
# Less sound than this holds no word: the button was let go too soon.
MIN_SPEECH: Final = 0.2
# A panel's own touch sound, a microphone that is just starting, and a finger
# lifting beside it all click. This much goes from the start and the end of what
# was said, and the new ends are faded over FADE. The touch sound is the latest:
# it is over about 80 ms after a panel starts to listen.
TRIM_START: Final = 0.12
TRIM_END: Final = 0.06
FADE: Final = 0.01
# The card fills its last frame, at most this long, with silence.
MAX_FILL: Final = 0.04
# A sender sends without a pause. Quiet for this long, it has stalled: the rooms
# have about 1 s of sound left to play.
STALL: Final = 0.5
# From the sender's last sound the rooms have this long in all: what is already
# queued plays out, then each panel reports. It is one deadline for every room
# and shorter than the card's own wait (15 s), so however many rooms stall the
# card hears the end with what is known. A room not done by then did not play.
END_TIMEOUT: Final = 13.0
# A panel that said it reports what came of a stream does so once its speaker is
# done, usually within 1.5 s of the stream's end. The speech usually ends about
# 1.5 s after the let-go, and 6.5 s after it when a panel in the broadcast used
# up SPEAKER_READY_TIMEOUT.
RECEIPT_WAIT: Final = 2.5
MEDIA_CHANNEL: Final = "media"
# The panel wants an address beside a stream. It never plays this one.
STREAM_ADDRESS: Final = f"/{DOMAIN}/broadcast"

RESULT_PLAYED: Final = "played"
RESULT_OFFLINE: Final = "offline"
RESULT_INTERRUPTED: Final = "interrupted"
RESULT_FAILED: Final = "failed"
RESULT_MUTED: Final = "muted"
# Nobody was heard, so the room was sent nothing.
RESULT_UNHEARD: Final = "unheard"
_RESULTS: Final = {
    OUTCOME_PLAYED: RESULT_PLAYED,
    OUTCOME_PREEMPTED: RESULT_INTERRUPTED,
    OUTCOME_SILENT: RESULT_MUTED,
    OUTCOME_FAILED: RESULT_FAILED,
}
# The longest name a panel shows as the sender.
MAX_SENDER: Final = 64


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


def _sound_in(pcm: bytes) -> tuple[int, int]:
    """Where the samples that are not digital silence start and end, in bytes."""
    start = len(pcm) - len(pcm.lstrip(b"\0"))
    end = len(pcm.rstrip(b"\0"))
    return start - start % 2, end + end % 2


class _TrimmedSpeech(LiveAudio):
    """The chime, then what is said without the clicks at its two ends.

    The end is not known until it comes, so the latest sound is held back, less
    than ``MIN_SPEECH`` of it. A sender that stalls may never let go: what is
    held then plays while the rooms still have sound to play before it.
    """

    def __init__(self) -> None:
        super().__init__(RATE)
        self._held = array("h")
        self._started = False
        self._trim = round(TRIM_START * RATE)
        self._stall: asyncio.TimerHandle | None = None
        super().feed(CHIME)

    def feed(self, pcm: bytes | None) -> None:
        """Add speech, or end it."""
        if self.ended_at is not None:
            return
        if self._stall is not None:
            self._stall.cancel()
        if not pcm:
            self._finish()
            super().feed(None)
            return
        self._stall = asyncio.get_running_loop().call_later(STALL, self._stalled)
        held = self._held
        held.frombytes(pcm)
        if not self._started:
            fade = round(FADE * RATE)
            if len(held) < self._trim + fade:
                return
            self._started = True
            del held[: self._trim]
            for index in range(fade):
                held[index] = held[index] * index // fade
        ready = len(held) - round((TRIM_END + FADE + MAX_FILL) * RATE)
        if ready > 0:
            super().feed(held[:ready].tobytes())
            del held[:ready]

    def _finish(self) -> None:
        """Play what is held but for ``TRIM_END``, faded out."""
        if not self._started:
            return
        held = self._held
        while held and not held[-1]:
            held.pop()
        del held[max(0, len(held) - round(TRIM_END * RATE)) :]
        fade = min(len(held), round(FADE * RATE))
        for index in range(fade):
            held[-1 - index] = held[-1 - index] * index // fade
        if held:
            super().feed(held.tobytes())
        self._held = array("h")
        # What follows a stall is faded in, with nothing left out.
        self._started = False
        self._trim = 0

    def _stalled(self) -> None:
        if self._started:
            self._finish()
            # Only whole slices and frames play before more sound comes.
            super().feed(bytes((SLICE_MS * 1000 + LAST_FRAME_US) * RATE // 10**6 * 2))


def _listen(
    hass: HomeAssistant,
    connection: ActiveConnection,
    speech: asyncio.Future[LiveAudio | None],
    cut: Callable[[], None] | None = None,
) -> tuple[int, Callable[[], None]]:
    """Take the speech a connection sends as binary frames, after the chime.

    Return the frames' handler, and what stops it, to be called once.
    ``speech`` gets it once someone is heard, or None when it ends before that.
    ``cut`` is told that the speech was ended here, not by its sender.

    Digital silence is no sound: a microphone that has not started yet, or that
    gives nothing, sends it, and the card fills its last frame with it. What
    comes of it before the first sound is dropped.
    """
    audio = _TrimmedSpeech()
    received = 0
    sound = 0

    @callback
    def _end() -> None:
        audio.feed(None)
        if not speech.done():
            speech.set_result(None)

    @callback
    def _cut() -> None:
        _end()
        if cut is not None:
            cut()

    @callback
    def _frame(_hass: HomeAssistant, _connection: ActiveConnection, pcm: bytes) -> None:
        nonlocal received, sound
        received += len(pcm)
        # An odd or oversized frame is not our sender's; it ends the broadcast.
        if len(pcm) % 2 or len(pcm) > RATE * 2 or received > MAX_SECONDS * RATE * 2:
            _cut()
        elif not pcm:
            _end()
        else:
            start, end = _sound_in(pcm)
            if sound:
                start = 0
            if pcm := pcm[start:]:
                audio.feed(pcm)
                # Silence after a sound counts only once more sound follows it.
                heard = sound + end - start if end else 0
                sound += len(pcm)
                if heard >= MIN_SPEECH * RATE * 2 and not speech.done():
                    speech.set_result(audio)

    handler, unregister = connection.async_register_binary_handler(_frame)
    limit = hass.loop.call_later(MAX_SECONDS, _cut)

    @callback
    def _stop() -> None:
        limit.cancel()
        unregister()
        audio.feed(None)

    return handler, _stop


@dataclass(slots=True)
class PanelStart:
    """The one broadcast a panel's own microphone may speak into."""

    # What is said, once it is heard; cancelled once none is wanted.
    speech: asyncio.Future[LiveAudio | None]
    # Has the panel close the microphone it has open for this broadcast.
    close: Callable[[], None] | None = None


@callback
@websocket_command(vol.All(BROADCAST_AUDIO_SCHEMA))
def ws_broadcast_audio(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Take what a person says at this panel for the start that waits for it."""
    msg_id: int = msg["id"]
    session = async_get_sessions(hass).for_request(msg["session"], connection)
    if session is None:
        connection.send_error(msg_id, ERR_SESSION_UNKNOWN, "No such session.")
        return
    if CAPABILITY_VOICE not in session.capabilities:
        connection.send_error(
            msg_id, ERR_VOICE_UNAVAILABLE, "Voice was not granted to this session."
        )
        return

    start = session.broadcast_start
    if start is None or start.close is not None or start.speech.done():
        connection.send_error(
            msg_id, ERR_NOT_FOUND, "No broadcast is waiting for this panel."
        )
        return

    @callback
    def _withdrawn() -> None:
        """The panel took it back or left: this start hears nothing more."""
        stop()

    @callback
    def _end() -> None:
        if connection.subscriptions.pop(msg_id, None) is not None:
            _withdrawn()
            connection.send_message(event_message(msg_id, {"kind": "end"}))

    handler, stop = _listen(hass, connection, start.speech, _end)
    start.close = _end
    connection.subscriptions[msg_id] = _withdrawn
    connection.send_result(msg_id, {"handler_id": handler})


def _rooms(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Read areas here, since the dashboard's entity filter may omit devices."""
    voice_stream = async_get_voice_stream(hass)
    sessions = async_get_sessions(hass)
    devices = dr.async_get(hass)
    areas = ar.async_get(hass)

    def _area(entry_id: str) -> dict[str, str] | None:
        device = devices.async_get_device_by_identifier((DOMAIN, entry_id), entry_id)
        area_id = device_area_id(hass, device) if device else None
        area = areas.async_get_area(area_id) if area_id else None
        return {"id": area.id, "name": area.name} if area else None

    # A panel the owner has disabled or ignored is not a room to choose.
    entries = sorted(
        hass.config_entries.async_entries(
            DOMAIN, include_ignore=False, include_disabled=False
        ),
        key=lambda entry: (panel_display_name(hass, entry).casefold(), entry.entry_id),
    )
    return [
        {
            "id": entry.entry_id,
            "name": panel_display_name(hass, entry),
            "area": _area(entry.entry_id),
            "available": _speaker(hass, voice_stream, entry.entry_id) is not None,
        }
        for entry in entries
        # A connected panel that describes no speaker is not a room.
        if (session := sessions.get(entry.entry_id)) is None
        or MEDIA_CHANNEL in session.descriptors
    ]


@websocket_command(
    {vol.Required("type"): f"{DOMAIN}/broadcast/rooms", vol.Optional("subscribe"): bool}
)
@callback
def ws_rooms(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Follow the rooms a dashboard can broadcast to, including on a panel account."""
    msg_id = msg["id"]
    sent = _rooms(hass)
    # A dashboard still running the previous card expects a single reply.
    if not msg.get("subscribe"):
        connection.send_result(msg_id, sent)
        return

    handle: asyncio.Handle | None = None

    @callback
    def flush() -> None:
        nonlocal handle, sent
        handle = None
        rooms = _rooms(hass)
        if rooms != sent:
            sent = rooms
            connection.send_message(event_message(msg_id, rooms))

    @callback
    def schedule(*_: Any) -> None:
        nonlocal handle
        if handle is None:
            handle = hass.loop.call_soon(flush)

    @callback
    def entry_changed(_change: Any, entry: ConfigEntry) -> None:
        if entry.domain == DOMAIN:
            schedule()

    @callback
    def session_changed(_entry_id: str | None, topic: str) -> None:
        if topic == SIDEBAR_SESSION:
            schedule()

    remove = [
        hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, schedule),
        hass.bus.async_listen(ar.EVENT_AREA_REGISTRY_UPDATED, schedule),
        async_dispatcher_connect(hass, SIGNAL_CONFIG_ENTRY_CHANGED, entry_changed),
        async_dispatcher_connect(hass, SIGNAL_SIDEBAR, session_changed),
        async_dispatcher_connect(hass, SIGNAL_PLAYER_READY_CHANGED, schedule),
    ]

    @callback
    def ended() -> None:
        for unsubscribe in remove:
            unsubscribe()
        if handle is not None:
            handle.cancel()
        send_ended(connection, msg_id)

    connection.subscriptions[msg_id] = ended
    connection.send_result(msg_id)
    connection.send_message(event_message(msg_id, sent))


@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/broadcast/start",
        vol.Required("rooms"): vol.All([str], vol.Length(min=1, max=64), vol.Unique()),
        # The panel whose own microphone is speaking, by config entry.
        vol.Optional("source"): str,
    }
)
@callback
def ws_start(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Relay one held-button broadcast and report how it ended in each room."""
    msg_id: int = msg["id"]
    ready: dict[str, Any] = {"kind": "ready", "rate": RATE, "max_seconds": MAX_SECONDS}
    speech: asyncio.Future[LiveAudio | None] = hass.loop.create_future()
    if (source := msg.get("source")) is None:
        ready["handler"], stop_listening = _listen(hass, connection, speech)

        @callback
        def _stop() -> None:
            speech.cancel()
            stop_listening()

    else:
        speaking = async_get_sessions(hass).get(source)
        # A panel's dashboard is signed in with the panel's own account.
        if speaking is None or speaking.user_id != connection.user.id:
            connection.send_error(msg_id, ERR_NOT_FOUND, "No such panel to speak at.")
            return
        if speaking.broadcast_start is not None:
            connection.send_error(
                msg_id, ERR_BUSY, "Someone is already speaking at that panel."
            )
            return
        start = speaking.broadcast_start = PanelStart(speech)

        @callback
        def _stop() -> None:
            speaking.broadcast_start = None
            speech.cancel()
            if start.close is not None:
                start.close()

    # A panel never plays what was said at it.
    rooms = [room for room in msg["rooms"] if room != source]
    voice_stream = async_get_voice_stream(hass)
    listeners: dict[str, Listener] = {}  # by room, for each panel that can play
    refused: set[str] = set()  # rooms whose panel would not take the command
    outcomes: dict[str, str] = {}  # how the stream ended in each room it reached
    playing: set[str] | None = None  # the rooms it reached, once that is known
    ended = asyncio.Event()
    command: dict[str, Any] = {
        "action": "play",
        "url": STREAM_ADDRESS,
        "announce": True,
        "stream": True,
    }
    if source is None:
        name = connection.user.name or ""
    else:
        # Panels' dashboards may all be signed in as one account: the room says who.
        entry = hass.config_entries.async_get_entry(source)
        name = panel_display_name(hass, entry) if entry is not None else ""
    if name := name.strip()[:MAX_SENDER]:
        command["sender"] = name

    def _listener(room: str, session: PanelSession) -> Listener:
        def _play(stream_id: str) -> bool:
            # Started eagerly, so the command is on the session before the
            # stream's first frame.
            sent = hass.async_create_task(
                async_send_command(
                    hass,
                    session,
                    MEDIA_CHANNEL,
                    command | {"stream_id": stream_id},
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

    for room in rooms:
        if (session := _speaker(hass, voice_stream, room)) is not None:
            listeners[room] = _listener(room, session)

    def _receipts() -> dict[asyncio.Future[str], str]:
        """The panels' own reports that are awaited or in, and their rooms."""
        return {
            listener.receipt: room
            for room, listener in listeners.items()
            if listener.receipt is not None and room not in refused
        }

    async def _run() -> None:
        nonlocal playing
        audio: LiveAudio | None = None
        heard: set[str] = set()  # rooms whose panel says the sound came out
        try:
            if not listeners:
                return
            async with asyncio.timeout(CLAIM_TIMEOUT):
                audio = await speech
            if audio is None:
                return
            async with asyncio.timeout(MAX_SECONDS + END_TIMEOUT) as wait:

                @callback
                def _last_sound() -> None:
                    """Give the rooms END_TIMEOUT from the speech's end, in all.

                    Counted from the let-go itself, not from when the rooms
                    were admitted: however slowly they start or however many
                    stall, the card hears the end inside its own wait, with
                    what is known by then.
                    """
                    assert audio is not None and audio.ended_at is not None
                    end = audio.ended_at + END_TIMEOUT
                    wait.reschedule(min(wait.when() or end, end))

                if audio.ended_at is None:
                    audio.on_end = _last_sound
                else:
                    _last_sound()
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
                        await ended.wait()
                    if receipts := _receipts():
                        # One wait for them all: a silent panel delays the
                        # others' results by no more than its own.
                        await asyncio.wait(receipts, timeout=RECEIPT_WAIT)
        except TimeoutError:
            _LOGGER.debug("A broadcast ended without every room reporting")
        finally:
            if audio is not None:
                audio.on_end = None
            # However the wait ended, a panel's own word that has come counts.
            for receipt, room in _receipts().items():
                if receipt.done() and not receipt.cancelled():
                    outcomes[room] = _RESULTS[receipt.result()]
                    if outcomes[room] == RESULT_PLAYED:
                        heard.add(room)
            # One result for every room asked for. A panel that left between
            # the list and the start is offline, like one that was never there.
            results = {
                room: RESULT_UNHEARD
                if audio is None and room in listeners
                else RESULT_FAILED
                if room in refused
                else RESULT_OFFLINE
                if room not in (playing or ())
                else outcomes.get(room, RESULT_FAILED)
                for room in rooms
            }
            if connection.subscriptions.pop(msg_id, None) is not None:
                _stop()
                connection.send_message(
                    event_message(
                        msg_id,
                        {
                            "kind": "end",
                            "rooms": results,
                            "heard": [room for room in rooms if room in heard],
                        },
                    )
                )

    # The sender let go, left or was cut off: end the speech and tidy up.
    connection.subscriptions[msg_id] = _stop
    connection.send_result(msg_id)
    connection.send_message(event_message(msg_id, ready))
    hass.async_create_background_task(_run(), f"{DOMAIN} broadcast")


@callback
def async_setup_broadcast(hass: HomeAssistant) -> None:
    """Register the broadcast commands and load the Broadcast card on dashboards."""
    websocket_api.async_register_command(hass, ws_rooms)
    websocket_api.async_register_command(hass, ws_start)
    websocket_api.async_register_command(hass, ws_broadcast_audio)
    frontend.add_extra_js_url(
        hass, f"{STATIC_URL}/broadcast-card.js?v={INTEGRATION_BUILD}"
    )
