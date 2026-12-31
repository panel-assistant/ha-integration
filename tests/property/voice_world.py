"""A house of played panels on a real Panel Assistant, for the voice sequences.

Everything Panel Assistant does is real: its satellite entities, the speech it
streams, the timer that rings, the players it turns down and the commands each
panel sends on its own WebSocket connection. Home Assistant is real too, on the
simulated time of ``virtual_home.py``. Played here are the panels (as the app
behaves, see ``SatelliteTurnRunner`` there), the Assist pipeline (which emits
Core's events in Core's order), the Sendspin library, the web server the speech
comes from and the speakers in the room.

Sound carries a number instead of a voice: every clip has its own, so what a
panel plays says which clip it was, and when.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import threading
import time
import wave
from array import array
from collections import deque
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import ExitStack
from dataclasses import dataclass, field
from functools import partial
from io import BytesIO
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

from homeassistant.components import ffmpeg
from homeassistant.components.assist_pipeline import PipelineEvent, PipelineEventType
from homeassistant.components.assist_pipeline.const import (
    DATA_LAST_WAKE_UP,
    WAKE_WORD_COOLDOWN,
)
from homeassistant.components.assist_satellite import entity as satellite_entity
from homeassistant.components.intent.const import TIMER_DATA
from homeassistant.components.media_player import (
    DATA_COMPONENT,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
)
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry, MockUser

from custom_components.panel_assistant import (
    assist_satellite,
    device_setup,
    feed_coordinator,
    voice_stream,
)
from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP,
    CONF_SESSION_WRITES,
    CONF_TRANSPORT_USER_ID,
    DEVICE_SETUP_ADOPT,
    DOMAIN,
)
from custom_components.panel_assistant.identity_records import CONF_INSTALL_IDENTITY
from custom_components.panel_assistant.voice import satellites
from custom_components.panel_assistant.voice_stream import async_get_voice_stream

from .virtual_home import VirtualHome

USER_ID = "panel-user"
RATE = 8_000
CLIPS = "http://clips.test/"
TIMER_TAG = 1
CHIME_TAG = 2
FIRST_TAG = 10
# How long an agent is silent in the middle of a reply that "pauses".
TOOL_TAKES = 14
PIPELINE = SimpleNamespace(id="pipeline_a", conversation_engine="conversation.agent")
WORDS = (("okay_nabu", "Okay Nabu"), ("hey_jarvis", "Hey Jarvis"), ("alexa", "Alexa"))
# The app gives up a stream it has not heard about for this long (STREAM_IDLE_MS).
STREAM_IDLE = 10
# The app's own limits on a turn (SatelliteTurnRunner).
MAX_START = 4.0
MAX_LISTEN = 15.0
MAX_TURN = 120.0
FRAME = 0.1


@dataclass(frozen=True)
class Script:
    """What the person says in one turn, and what Home Assistant makes of it."""

    speech: float = 1.0  # seconds; 0 when nobody says anything
    hears: str = "ok"  # ok, nothing or error
    thinks: float = 0.5
    reply: float = 2.0  # seconds of speech; 0 for an answer without any
    # Whether the spoken reply begins while the agent is still writing it.
    early: bool = False
    clip: str = "ok"  # ok, slow, pauses, fails, stalls or empty
    question: bool = False
    # What the person does once a question was asked: the next turn, or silence.
    then: Script | None = None


@dataclass
class Clip:
    """One piece of speech on the web server."""

    tag: int
    seconds: float
    fate: str = "ok"

    @property
    def url(self) -> str:
        return f"{CLIPS}{self.tag}"


@dataclass
class Sound:
    """One clip as a panel's speaker played it."""

    tag: int
    start: float
    end: float
    stream: str | None = None


class Web:
    """The web server the speech is fetched from."""

    def __init__(self, world: VoiceWorld) -> None:
        self._world = world

    def get(self, url: str) -> Any:
        return self._get(self._world.clips[int(url.removeprefix(CLIPS))])

    @contextlib.asynccontextmanager
    async def _get(self, clip: Clip) -> AsyncIterator[Any]:
        await wait_for_clip(clip)

        async def chunks(_size: int) -> AsyncIterator[bytes]:
            yield _wav(clip)

        yield SimpleNamespace(
            raise_for_status=lambda: None,
            content=SimpleNamespace(iter_chunked=chunks),
        )


async def wait_for_clip(clip: Clip) -> None:
    """Take as long as the clip's server does, or fail as it does."""
    if clip.fate == "stalls":
        await asyncio.sleep(3600)
    await asyncio.sleep(4 if clip.fate == "slow" else 0.05)
    if clip.fate == "fails":
        raise OSError("the speech could not be fetched")


def _pcm(clip: Clip, seconds: float) -> bytes:
    return (array("h", [clip.tag]) * round(seconds * RATE)).tobytes()


def _wav(clip: Clip) -> bytes:
    out = BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(b"" if clip.fate == "empty" else _pcm(clip, clip.seconds))
    return out.getvalue()


class PlayedReplyAudio(voice_stream._ReplyAudio):
    """A reply decoded as it downloads, without the thread that blocks on it."""

    world: VoiceWorld

    def __init__(self, hass: HomeAssistant, url: str) -> None:
        self._hass = hass
        self._room = asyncio.Event()
        self._pipe = voice_stream._Pipe(voice_stream.MAX_ENCODED_BYTES, self._read)
        self._stopped = threading.Event()
        self._space = threading.Condition()
        self._queued = 0
        self._pcm = asyncio.Queue()
        self.taken = False
        self._tell_at = hass.loop.time() + voice_stream.REPLY_WAITING_INTERVAL
        self.rate = RATE
        self._first = None
        self._decoder = hass.loop.create_future()
        self._decoder.add_done_callback(self._decoded)
        clip = self.world.clips[int(url.removeprefix(CLIPS))]
        self._download = hass.async_create_background_task(
            self._async_speak(clip), "played reply"
        )

    async def _async_speak(self, clip: Clip) -> None:
        try:
            await wait_for_clip(clip)
            if clip.fate == "empty":
                return
            for part in range(round(clip.seconds / 0.5)):
                if part == 2 and clip.fate == "pauses":
                    await asyncio.sleep(TOOL_TAKES)
                # Speech is made twice as fast as it is spoken.
                self._emit(RATE, _pcm(clip, 0.5))
                await asyncio.sleep(0.25)
        finally:
            if not self._decoder.done():
                self._decoder.set_result(None)


# The Sendspin library, as Panel Assistant uses it.


class PlayedClient:
    """A panel's player as the Sendspin server knows it, across its connections."""

    available = True
    drains_in = 0.01  # for how long the end of a stream is on its way

    def __init__(self, server: PlayedServer) -> None:
        self.server = server
        self.connection: PlayedConnection | None = None
        self.group = PlayedGroup(self)

    @property
    def is_connected(self) -> bool:
        return self.connection is not None

    def roles_by_family(self, _family: str) -> list[str]:
        return ["player"]

    async def wait_role_drained(self, _family: str) -> None:
        await asyncio.sleep(self.drains_in)

    async def send(self, message: dict[str, Any]) -> None:
        if self.connection is not None:
            # The server only logs a player that left meanwhile.
            with contextlib.suppress(ConnectionResetError):
                await self.connection.socket.send_bytes(json.dumps(message).encode())


class PlayedGroup:
    """The players that play one stream; a player is always in one."""

    def __init__(self, client: PlayedClient) -> None:
        self.clients = [client]
        self.playing = False

    async def add_client(self, client: PlayedClient) -> None:
        if client.group is not self:
            await client.group.remove_client(client)
            self.clients.append(client)
            client.group = self

    async def remove_client(self, client: PlayedClient) -> None:
        if client in self.clients:
            self.clients.remove(client)
            client.group = PlayedGroup(client)
            if self.playing:
                await client.send({"end": True})

    def start_stream(self) -> PlayedPush:
        self.playing = True
        return PlayedPush(self)

    async def stop(self) -> None:
        if self.playing:
            self.playing = False
            for client in list(self.clients):
                await client.send({"end": True})


class PlayedPush:
    """One stream's timeline."""

    def __init__(self, group: PlayedGroup) -> None:
        self._group = group
        self._next = 0
        self._part = b""
        self._rate = RATE

    def now_us(self) -> int:
        return int(time.monotonic() * 1e6)

    def prepare_audio(self, part: bytes, fmt: Any) -> None:
        self._part, self._rate = part, fmt.sample_rate

    async def commit_audio(self, *, play_start_us: int | None = None) -> int:
        now = self.now_us()
        start = play_start_us or (self._next if self._next > now else now + 250_000)
        samples = array("h", self._part)
        length = len(samples) * 1_000_000 // self._rate
        self._next = start + length
        for client in list(self._group.clients):
            await client.send(
                {"tag": samples[len(samples) // 2], "at": start, "us": length}
            )
        return start

    async def sleep_to_limit_buffer(self, ahead_us: int) -> None:
        await asyncio.sleep(max(0, self._next - self.now_us() - ahead_us) / 1e6)

    async def flush_audio(self) -> None:
        return None


class PlayedServer:
    """The one Sendspin server."""

    id = "server"

    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        self.clients: dict[str, PlayedClient] = {}

    def get_client(self, client_id: str) -> PlayedClient | None:
        return self.clients.get(client_id)

    async def remove_client(self, client_id: str) -> None:
        self.clients.pop(client_id, None)

    async def close(self) -> None:
        return None


class PlayedConnection:
    """One player's connection: admitted by its first frame, until it closes."""

    _priority_messages = ()

    def __init__(self, server: PlayedServer, *, wsock_client: Any) -> None:
        self._server = server
        self.socket = wsock_client

    async def disconnect(self, *, retry_connection: bool) -> None:
        assert not retry_connection
        await self.socket.close()

    async def handle_client(self) -> None:
        socket = self.socket
        if (await socket.receive()).data is None:
            return
        client = self._server.clients.setdefault(
            socket.client_id, PlayedClient(self._server)
        )
        client.connection = self
        while (await socket.receive()).data is not None:
            pass
        if client.connection is self:
            client.connection = None
            await client.group.remove_client(client)


# The Assist pipeline.


class PlayedPipeline:
    """Core's audio pipeline: its events, in its order, as each turn's script says."""

    def __init__(self, world: VoiceWorld) -> None:
        self._world = world

    async def __call__(self, hass: HomeAssistant, **run: Any) -> None:
        emit: Callable[[PipelineEvent], None] = run["event_callback"]
        kinds = PipelineEventType
        world = self._world

        def error(code: str) -> None:
            emit(PipelineEvent(kinds.ERROR, {"code": code, "message": code}))

        reply = world.new_clip(0)
        emit(
            PipelineEvent(
                kinds.RUN_START,
                {"tts_output": {"url": reply.url, "stream_response": True}},
            )
        )
        try:
            if (phrase := run["wake_word_phrase"]) is not None:
                last = hass.data[DATA_LAST_WAKE_UP].get(phrase)
                if last is not None and time.monotonic() - last < WAKE_WORD_COOLDOWN:
                    error("duplicate_wake_up_detected")
                    return
                hass.data[DATA_LAST_WAKE_UP][phrase] = time.monotonic()
            emit(PipelineEvent(kinds.STT_START, {}))
            script: Script | None = None
            left = 0.0
            stream = run["stt_stream"]
            async for chunk in stream:
                if script is None:
                    turn = world.turns[array("h", chunk)[0]]
                    script, left = turn.script, turn.script.speech
                    turn.reply = reply
                    if not left:
                        left = MAX_LISTEN  # its detection waits for a voice
                left -= FRAME
                if left <= 0:
                    break
            if script is None:
                error("stt-stream-failed")
                return
            emit(PipelineEvent(kinds.STT_VAD_END, {}))
            await asyncio.sleep(0.3)
            if not script.speech or script.hears != "ok":
                error(
                    "stt-stream-failed"
                    if script.hears == "error"
                    else "stt-no-text-recognized"
                )
                return
            emit(PipelineEvent(kinds.STT_END, {"stt_output": {"text": "do it"}}))
            emit(PipelineEvent(kinds.INTENT_START, {}))
            reply.seconds, reply.fate = script.reply, script.clip
            await asyncio.sleep(script.thinks)
            words = "words" if script.reply else ""
            if words:
                delta: dict[str, Any] = {"role": "assistant", "content": words}
                emit(PipelineEvent(kinds.INTENT_PROGRESS, {"chat_log_delta": delta}))
            if words and script.early:
                emit(
                    PipelineEvent(kinds.INTENT_PROGRESS, {"tts_start_streaming": True})
                )
                await asyncio.sleep(script.thinks)
            response = {
                "response_type": "action_done",
                "data": {},
                "speech": {"plain": {"speech": words}} if words else {},
            }
            output = {
                "response": response,
                "continue_conversation": script.question,
            }
            emit(PipelineEvent(kinds.INTENT_END, {"intent_output": output}))
            if words:
                emit(PipelineEvent(kinds.TTS_START, {"tts_input": words}))
                await asyncio.sleep(0)
                emit(PipelineEvent(kinds.TTS_END, {"tts_output": {"url": reply.url}}))
        finally:
            emit(PipelineEvent(kinds.RUN_END, None))


# The speakers in the room.


class Radio:
    """Another integration's speaker, which outlives every restart."""

    def __init__(self, name: str, *, mute_only: bool = False) -> None:
        self.name = name
        self.mute_only = mute_only
        self.level = 0.6
        self.muted = False
        self.playing = True
        self.reachable = True
        # How long it takes to do as it is told.
        self.answers_in = 0.05
        self.changing = 0
        # The level its owner last chose; no conversation may leave another one.
        self.chosen = self.level
        self.touched_at = 0.0  # when somebody last did something to it
        self.entity: RadioEntity | None = None

    @property
    def quieter(self) -> bool:
        return self.muted or abs(self.level - self.chosen) > 0.04

    def tell(self) -> None:
        if self.entity is not None and self.entity.hass is not None:
            self.entity.async_write_ha_state()


class RadioEntity(MediaPlayerEntity):
    """A radio in Home Assistant."""

    _attr_should_poll = False

    def __init__(self, radio: Radio) -> None:
        self.radio = radio
        radio.entity, radio.changing = self, 0
        self._attr_name = radio.name
        self._attr_unique_id = radio.name
        self._attr_supported_features = MediaPlayerEntityFeature.VOLUME_MUTE
        if not radio.mute_only:
            self._attr_supported_features |= MediaPlayerEntityFeature.VOLUME_SET

    @property
    def available(self) -> bool:
        return self.radio.reachable

    @property
    def state(self) -> MediaPlayerState:
        return MediaPlayerState.PLAYING if self.radio.playing else MediaPlayerState.OFF

    @property
    def volume_level(self) -> float | None:
        return self.radio.level

    @property
    def is_volume_muted(self) -> bool:
        return self.radio.muted

    async def async_set_volume_level(self, volume: float) -> None:
        self.radio.changing += 1
        await asyncio.sleep(self.radio.answers_in)
        self.radio.changing -= 1
        if self.radio.reachable:
            self.radio.level = round(volume * 15) / 15
            self.async_write_ha_state()

    async def async_mute_volume(self, mute: bool) -> None:
        self.radio.changing += 1
        await asyncio.sleep(self.radio.answers_in)
        self.radio.changing -= 1
        if self.radio.reachable:
            self.radio.muted = mute
            self.async_write_ha_state()


# A panel.


class Pipe:
    """One direction of a connection: in order, and a moment late."""

    def __init__(self, latency: float, deliver: Callable[[Any], None]) -> None:
        self._latency = latency
        self._deliver = deliver
        self._items: deque[Any] = deque()
        self.open = True

    def put(self, item: Any) -> None:
        self._items.append(item)
        asyncio.get_running_loop().call_later(self._latency, self._next)

    def _next(self) -> None:
        item = self._items.popleft()
        if self.open:
            self._deliver(item)


class Refused(Exception):
    """Panel Assistant answered a request with an error."""


class Link:
    """A panel's WebSocket connection, on Home Assistant's real connection."""

    def __init__(self, panel: Panel, latency: float) -> None:
        self.panel = panel
        hass = panel.world.hass
        self._down = Pipe(latency, self._receive)
        self._up = Pipe(latency, self._arrive)
        self.connection = ActiveConnection(
            logging.LoggerAdapter(logging.getLogger("played"), {}),  # type: ignore[arg-type]
            hass,
            self._down.put,
            hass.auth._store._users[USER_ID],
            None,
            "192.0.2.20",
        )
        self._ids = 0
        self._answers: dict[int, asyncio.Future[Any]] = {}
        self.runs: dict[int, asyncio.Queue[dict[str, Any]]] = {}
        # Every event each run was sent, for the rules about them.
        self.events: dict[int, list[dict[str, Any]]] = {}
        self.token = ""
        self.open = True
        self.gone_at = 0.0  # when Home Assistant notices that it is not

    def _arrive(self, item: Any) -> None:
        if isinstance(item, tuple):
            handler, data = item
            handlers = self.connection.binary_handlers
            # A turn that is over has no handler for the audio still on its way.
            if handlers[handler - 1] is not None:
                self.connection.async_handle_binary(handler, data)
        else:
            self.connection.async_handle(item)

    def _receive(self, message: Any) -> None:
        if isinstance(message, bytes | str):
            message = json.loads(message)
        if message["type"] == "result":
            answer = self._answers.pop(message["id"], None)
            if answer is not None and not answer.done():
                if message["success"]:
                    answer.set_result(message["result"])
                else:
                    answer.set_exception(Refused(message["error"]["code"]))
                    answer.exception()
        elif message["type"] == "event":
            if message["id"] in self.events:
                self.events[message["id"]].append(message["event"])
                self.runs[message["id"]].put_nowait(message["event"])
            else:
                self.panel.told(self, message["event"])

    def send(self, kind: str, **fields: Any) -> tuple[int, asyncio.Future[Any]]:
        self._ids += 1
        answer = asyncio.get_running_loop().create_future()
        self._answers[self._ids] = answer
        if self.token and kind != "unsubscribe_events":
            fields["session"] = self.token
        prefix = "" if kind == "unsubscribe_events" else f"{DOMAIN}/"
        if self.open:
            self._up.put({"id": self._ids, "type": prefix + kind, **fields})
        return self._ids, answer

    def send_later(self, kind: str, **fields: Any) -> None:
        """After what the panel has to say meanwhile.

        The app has a queue for its turns and one for its speech, and its session
        empties the first before it looks at the second.
        """
        asyncio.get_running_loop().call_soon(partial(self.send, kind, **fields))

    def audio(self, handler: int, data: bytes) -> None:
        if self.open:
            self._up.put((handler, data))

    def lose(self, noticed_in: float) -> None:
        """The panel's end is gone; Home Assistant's notices when it does."""
        self.open = self._up.open = self._down.open = False
        self.gone_at = self.panel.world.now + noticed_in
        for answer in self._answers.values():
            if not answer.done():
                answer.set_exception(Refused("connection lost"))
                answer.exception()
        for run in self.runs.values():
            run.put_nowait({"kind": "lost"})
        asyncio.get_running_loop().call_later(
            noticed_in, self.connection.async_handle_close
        )


@dataclass
class Turn:
    """One turn a person had with a panel."""

    number: int
    panel: Panel = field(repr=False)
    script: Script
    at: float
    link: Link = field(repr=False)
    run_id: int = 0
    reply: Clip | None = None
    ended: bool = False  # Home Assistant said so
    error: str | None = None
    left_at: float | None = None  # the person stopped it
    # Home Assistant takes one wake word said twice within 2 s for one.
    ignored: bool = False
    tapped: bool = False  # begun by a touch, with no wake word
    word: str | None = None  # the wake word of the conversation it belongs to
    continued: bool = False  # it answers a reply that asked something
    touched: int = 0  # the panel's count as it began
    # As it began, its speaker worked, and no announcement was to cut it short.
    can_answer: bool = True
    clean: bool = False  # nothing else happened to the panel meanwhile
    over_at: float | None = None
    went_on: bool = False  # the panel listened again after it
    lowered: bool = False  # the room was quieter as its reply began
    loud: list[str] = field(default_factory=list)  # what should have been, and was not


@dataclass
class Playing:
    """What a panel's speaker is busy with."""

    stream: str | None
    ends: asyncio.Future[dict[str, Any]]
    stopped: bool = False
    ring: bool = False  # a finished timer's sound
    heard_from: float = 0  # when Home Assistant last said that the stream goes on


class Panel:
    """A wall panel with the voice assistant, behaving as the app does."""

    def __init__(self, world: VoiceWorld, index: int, name: str) -> None:
        self.world = world
        self.name = name
        self.word = WORDS[index]
        self.did = f"{index + 1:x}" * 64
        self.entry_id = f"entry{index}"
        self.client_id = f"{'ABC'[index] * 43}"
        self.address = f"192.0.2.{20 + index}"
        self.present = True
        self.voice_on = True
        self.streams = True  # its app plays streamed speech
        self.speaker_works = True  # and reserves its speaker for it
        self.muted = False
        self.features = ["voice_timers_v1"]
        self.capabilities: tuple[str, ...] = ()
        self.channels: list[dict[str, Any]] = []
        self.observations: list[dict[str, Any]] = []
        self.latency = 0.02
        self.link: Link | None = None
        self.tasks: set[asyncio.Task[Any]] = set()
        self.lost: list[asyncio.Task[Any]] = []  # what a restart broke off
        # The one thing it is busy with: a conversation, or something to play.
        self.run: asyncio.Task[Any] | None = None
        self.stopped = False  # its owner ended that
        self.turn: Turn | None = None
        self.playing: Playing | None = None
        self._buffer: list[Sound] = []
        self.sounds: list[Sound] = []
        self.player_ready = False
        # Streams that Home Assistant ended, and how.
        self.ends: dict[str, list[str]] = {}
        self.newest: str | None = None  # the last thing it was given to play
        self.timers: list[Any] = []
        # When its timers were set, and when they finish.
        self.timers_set: list[tuple[float, float]] = []
        # When something last happened that may cost it a ring, or answered one.
        self.upset_at = 0.0
        # Somebody is in the room, and stops whatever rings.
        self.attended = False
        self.woken_at = self.configured_at = -60.0
        # Counts what happened to it, so a rule can ask that nothing else did.
        self.touched = 0

    def timer_finishes(self) -> None:
        """Its ring takes the place of a turn that runs, and of nothing else."""
        if self.turn is not None and self.turn.at + self.latency <= self.world.now:
            self.turn.can_answer = False

    def claim(self) -> dict[str, Any]:
        """What it says of the wake word it heard, if another panel may have too."""
        return {}

    @property
    def radios(self) -> list[Radio]:
        """The other speakers in its room."""
        return self.world.radios

    @property
    def free(self) -> bool:
        """Whether it can do what it is asked now, and no timer rings or waits to."""
        satellite = satellites(self.world.hass).get(self.entry_id)
        return (
            self.quiet
            and not (satellite is not None and satellite._rings)
            and not any(
                sound.tag == TIMER_TAG and self.world.now - sound.end < 6
                for sound in self.sounds
            )
        )

    @property
    def quiet(self) -> bool:
        """Whether nothing plays or listens now, if only between a timer's rings."""
        return (
            self.link is not None
            and bool(self.link.token)
            and self.voice_on
            and self.speaker_works
            and (self.player_ready or not self.streams)
            and self.run is None
            and self.world.state(self) == "idle"
            and not self.announcing
        )

    @property
    def announcing(self) -> bool:
        """Whether an announcement to it is on its way, or played."""
        return any(
            call.done_at is None and self in call.panels for call in self.world.calls
        )

    # Its connection.

    def connect(self) -> None:
        # A Home Assistant that is stopping takes no connections any more.
        if self.link is None and self.present and not self.world.hass.is_stopping:
            self.link = Link(self, self.latency)
            self.spawn(self._hello(self.link))

    async def _come_back(self) -> None:
        await asyncio.sleep(1)
        self.connect()

    async def _hello(self, link: Link) -> None:
        capabilities = ["state", "events", "commands", "voice", *self.capabilities]
        offer: dict[str, Any] = {}
        if self.streams:
            capabilities.append("voice_stream_session")
            offer["voice_stream_session"] = {
                "client_id": self.client_id,
                "speaker_ready": True,
                "playback_receipt": True,
            }
        try:
            _, answer = link.send(
                "hello",
                protocol={"min": 5, "max": 5},
                did=self.did,
                app={"version": "1.1.0", "version_code": 990},
                contract_digest="c" * 64,
                capabilities=capabilities,
                features=self.features,
                channels=self.channels,
                **offer,
            )
            granted = await answer
            link.token = granted["session"]
            if self.channels:
                link.send("report_state", sync="full_begin", observations=[])
                link.send(
                    "report_state", sync="full_end", observations=self.observations
                )
            self.configure()
            if self.streams:
                await self._start_player(link)
        except Refused:
            if link is self.link:
                self.lose_link()
                await self._come_back()

    async def _start_player(self, link: Link) -> None:
        await asyncio.sleep(0.2)
        await link.send("voice_stream_frame", frame="aGk=", text=True)[1]
        self.player_ready = True

    def configure(self) -> None:
        self.configured_at = self.upset_at = self.world.now
        if self.link is not None and self.link.token:
            word, phrase = self.word
            self.link.send(
                "voice_configuration",
                enabled=self.voice_on,
                wake_words=[{"id": word, "wake_word": phrase}],
                active=[word],
                pipelines={},
            )

    def lose_link(self, noticed_in: float = 0) -> None:
        self.player_ready = False
        self.upset_at = self.world.now
        link, self.link = self.link, None
        self._lose_stream("lost")
        if link is not None:
            link.lose(noticed_in)

    async def reset_player(self) -> None:
        """Only its speech connection breaks: it starts a new one."""
        link = self.link
        if link is None or not link.token or not self.player_ready:
            return
        self.player_ready = False
        self.upset_at = self.world.now
        self._lose_stream("failed")
        with contextlib.suppress(Refused):
            await link.send("voice_stream_reset")[1]
            await self._start_player(link)

    def forget(self) -> None:
        """Home Assistant went away with the event loop its tasks were on."""
        self.link = None
        self.run = self.turn = self.playing = None
        self.player_ready = False
        self.upset_at = self.world.now
        # Kept: a task that is thrown away still runs its cleanup, at any moment.
        self.lost.extend(self.tasks)
        self.tasks.clear()
        now = self.world.now
        self.sounds.extend(
            Sound(s.tag, s.start, min(s.end, now), s.stream)
            for s in self._buffer
            if s.start < now
        )
        self._buffer.clear()

    def start(self, work: Coroutine[Any, Any, Any]) -> None:
        """Do the one thing it is busy with, until it is over or cancelled."""
        self.stopped = False
        # At once: what is cancelled before it began still reports that it is over.
        run = self.run = self.spawn(work, eager=True)

        def done(_run: asyncio.Task[Any]) -> None:
            if self.run is run:
                self.run = None

        run.add_done_callback(done)

    async def _take_over(self, newest: str) -> bool:
        """End what it is busy with, for something to play that just came.

        The app does so whatever that was, and only the newest one waits.
        """
        self.newest = newest
        while self.newest == newest and (run := self.run) is not None:
            run.cancel()
            await asyncio.wait({run})
        return self.newest == newest

    def spawn(
        self, work: Coroutine[Any, Any, Any], *, eager: bool = False
    ) -> asyncio.Task[Any]:
        loop = asyncio.get_running_loop()
        task = asyncio.Task(work, loop=loop, eager_start=eager)
        self.tasks.add(task)

        def done(task: asyncio.Task[None]) -> None:
            self.tasks.discard(task)
            if not task.cancelled() and (error := task.exception()) is not None:
                self.world.broken.append(f"{self.name}: {error!r}")

        task.add_done_callback(done)
        return task

    # What Home Assistant tells it.

    def told(self, link: Link, event: dict[str, Any]) -> None:
        kind = event["kind"]
        if link is not self.link:
            return
        if kind == "sendspin":
            self._hear(event)
        elif kind == "voice_stream_progress":
            if (playing := self.playing) and playing.stream == event["stream_id"]:
                playing.heard_from = self.world.now
        elif kind == "voice_stream_end":
            stream = event["stream_id"]
            self.ends.setdefault(stream, []).append(event["outcome"])
            playing = self.playing
            if playing and playing.stream == stream and not playing.ends.done():
                playing.ends.set_result(event)
        elif kind == "voice_announce":
            self.spawn(self._announced(link, event))
        elif kind == "voice_timers":
            self.timers = event["timers"]
        elif kind == "session_closed":
            # Home Assistant loads the panel's entry again, as it does 30 s after
            # voice was switched back on (from 2026.11): the app is back at once.
            self.touched += 1
            for call in self.world.calls:
                # The one it cut short, whose failure was known a moment before.
                if self in call.panels and self.world.now - (call.done_at or 0) < 1:
                    call.clean = False
            self.lose_link()
            self.spawn(self._come_back())

    def _hear(self, event: dict[str, Any]) -> None:
        if not self.player_ready:
            return  # meant for the player that broke
        frame = json.loads(base64.b64decode(event["frame"]))
        now = time.monotonic() - self.world.offset
        if "end" in frame:
            self._cut(now)
            return
        start = frame["at"] / 1e6 - self.world.offset
        end = start + frame["us"] / 1e6
        last = self._buffer[-1] if self._buffer else None
        if (
            last
            and (last.tag, last.stream) == (frame["tag"], event["stream_id"])
            and (start - last.end < 0.6)
        ):
            last.end = end
        else:
            self._buffer.append(Sound(frame["tag"], start, end, event["stream_id"]))

    def _cut(self, now: float) -> None:
        """Its player forgets what it had not played yet."""
        for sound in self._buffer:
            if sound.start < now:
                sound.end = min(sound.end, now)
                self.sounds.append(sound)
        self._buffer.clear()

    # Playing.

    def _silence(self, outcome: str) -> None:
        self._cut(self.world.now)
        if (playing := self.playing) is not None and not playing.ends.done():
            playing.ends.set_result({"outcome": outcome, "listen_after": False})

    def _lose_stream(self, outcome: str) -> None:
        """A clip it fetched itself plays on without the connection."""
        # What came for a stream it had stopped goes with its player too.
        self._cut(self.world.now)
        if self.playing is not None and self.playing.stream is not None:
            self._silence(outcome)

    def _played(self, **fields: Any) -> None:
        """Report it on the connection there is by then, if any."""
        if self.link is not None and self.link.token:
            self.link.send("voice_played", **fields)

    def _attend(self, playing: Playing) -> None:
        def stop() -> None:
            if self.playing is playing:
                self.stop()

        if self.attended and playing.ring:
            asyncio.get_running_loop().call_later(1, stop)

    async def _play_stream(
        self, link: Link, stream: str, *, ring: bool = False
    ) -> dict[str, Any]:
        playing = self.playing = Playing(
            stream, asyncio.get_running_loop().create_future(), ring=ring
        )
        self._attend(playing)
        try:
            if stream in self.ends:  # it ended before the speaker was reserved
                playing.ends.set_result(
                    {"outcome": self.ends[stream][0], "listen_after": False}
                )
            elif self.speaker_works:
                await asyncio.sleep(0.05)
                link.send("voice_stream_ready", stream_id=stream)
            muted = self.muted
            playing.heard_from = self.world.now
            while not playing.ends.done():
                quiet = self.world.now - playing.heard_from
                if quiet >= STREAM_IDLE:
                    link.send("voice_stream_stop", stream_id=stream)
                    self._silence("failed")
                    break
                await asyncio.wait({playing.ends}, timeout=STREAM_IDLE - quiet)
            end = playing.ends.result()
            if end["outcome"] == "played":
                # Its speaker is done a moment later, and then it says what came out.
                await asyncio.sleep(0.4)
                link.send_later(
                    "voice_stream_result",
                    stream_id=stream,
                    outcome="silent" if muted else "played",
                )
            return end | {"stopped": playing.stopped}
        except asyncio.CancelledError:
            if not playing.ends.done():
                link.send_later("voice_stream_stop", stream_id=stream)
                self._cut(self.world.now)
            raise
        finally:
            self.playing = None

    async def _play_url(self, *urls: str | None, ring: bool = False) -> dict[str, Any]:
        playing = self.playing = Playing(
            None, asyncio.get_running_loop().create_future(), ring=ring
        )
        self._attend(playing)
        fetch: asyncio.Future[None] | None = None
        try:
            for url in filter(None, urls):
                clip = self.world.clips[int(url.removeprefix(CLIPS))]
                fetch = asyncio.ensure_future(wait_for_clip(clip))
                waits: set[asyncio.Future[Any]] = {fetch, playing.ends}
                await asyncio.wait(
                    waits,
                    timeout=15,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if playing.ends.done():
                    return playing.ends.result() | {"stopped": playing.stopped}
                if not fetch.done():
                    raise TimeoutError
                fetch.result()
                if clip.fate == "empty":
                    raise OSError("nothing to play")
                sound = Sound(clip.tag, self.world.now, self.world.now)
                self.sounds.append(sound)
                try:
                    await asyncio.wait({playing.ends}, timeout=clip.seconds)
                finally:
                    sound.end = self.world.now
                if playing.ends.done():
                    return playing.ends.result() | {"stopped": playing.stopped}
        except OSError, TimeoutError:
            return {"outcome": "failed", "listen_after": False, "stopped": False}
        finally:
            if fetch is not None:
                fetch.cancel()
            self.playing = None
        return {"outcome": "played", "stopped": False}

    def _rings(self, event: dict[str, Any]) -> bool:
        ring = self.world.clips[TIMER_TAG].url
        return ring in (event["url"], event["preannounce_url"])

    async def _announced(self, link: Link, event: dict[str, Any]) -> None:
        """Play an announcement, in place of whatever the panel was doing."""
        announce_id = event["announce_id"]
        turn = self.turn
        if (
            turn is not None
            and self._rings(event)
            and self.world.now - turn.at < 2 * self.latency
        ):
            # Home Assistant sent the ring before it could know of the turn.
            turn.can_answer = False
        if await self._take_over(announce_id):
            self.start(self._announce(link, event))
        else:
            self._withdraw(link, event.get("stream_id"))
            self._played(announce_id=announce_id)

    def _withdraw(self, link: Link, stream: str | None) -> None:
        """Something newer came before this could play."""
        if stream is not None and stream not in self.ends:
            link.send_later("voice_stream_stop", stream_id=stream)

    async def _announce(self, link: Link, event: dict[str, Any]) -> None:
        ring = self._rings(event)
        try:
            if event.get("stream"):
                result = await self._play_stream(link, event["stream_id"], ring=ring)
            else:
                result = await self._play_url(
                    event["preannounce_url"], event["url"], ring=ring
                )
        finally:
            fields = {"outcome": "stopped"} if self.stopped else {}
            self._played(announce_id=event["announce_id"], **fields)
        if event["listen_after"] and result["outcome"] == "played":
            await self._converse(self.world.answer)

    # Turns.

    @property
    def listens(self) -> bool:
        """Whether it may open its microphone for a turn."""
        return self.voice_on and self.link is not None and bool(self.link.token)

    def begin(self, script: Script) -> Turn | None:
        """A wake word or a tap; a panel that is busy takes neither."""
        if self.run is not None or not self.listens:
            return None
        turn = self._new_turn(script, continued=False)
        turn.word = None if turn.tapped else self.word[0]
        self.start(self._turns(turn))
        return turn

    def _new_turn(self, script: Script, *, continued: bool) -> Turn:
        assert self.link is not None
        turn = self.world.new_turn(self, script, self.link, continued=continued)
        self.turn = turn
        return turn

    async def _converse(self, script: Script) -> None:
        """Listen for the answer to what Home Assistant asked."""
        if self.listens:
            await self._turns(self._new_turn(script, continued=True))

    async def _turns(self, turn: Turn) -> None:
        """One turn, and those that its replies ask for."""
        while await self._turn(turn) and self.listens:
            turn.went_on = True
            word, script = turn.word, turn.script.then or Script(speech=0)
            turn = self._new_turn(script, continued=True)
            turn.word, turn.continued = word, True

    async def _turn(self, turn: Turn) -> bool:
        """One turn; whether another follows."""
        link = turn.link
        events: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        claims = turn.word is not None and not turn.continued
        turn.run_id, answer = link.send(
            "voice_run",
            wake_word_id=turn.word,
            continued=turn.continued,
            **(self.claim() if claims else {}),
        )
        link.runs[turn.run_id] = events
        link.events[turn.run_id] = []
        talking: asyncio.Task[None] | None = None
        listening = True
        reported = False
        again = False
        over = False  # Home Assistant said so, or refused it, or is gone

        def stop_listening() -> None:
            nonlocal listening
            if listening and talking is not None:
                talking.cancel()
                link.audio(handler, b"")
            listening = False

        try:
            async with asyncio.timeout(MAX_TURN):
                async with asyncio.timeout(MAX_START):
                    handler = (await answer)["handler_id"]
                talking = self.spawn(self._talk(turn, handler))
                deadline = time.monotonic() + MAX_LISTEN
                while True:
                    try:
                        async with asyncio.timeout_at(deadline if listening else None):
                            event = await events.get()
                    except TimeoutError:
                        stop_listening()
                        continue
                    kind = event["kind"]
                    if kind == "listen_end":
                        stop_listening()
                    elif kind == "play":
                        stop_listening()
                        turn.lowered = all(radio.quieter for radio in self.radios)
                        turn.loud = self.world.loud(turn)
                        again = event["continue_conversation"]
                        fields = {}
                        try:
                            if event.get("stream"):
                                result = await self._play_stream(
                                    link, event["stream_id"]
                                )
                                again = result["listen_after"]
                            else:
                                result = await self._play_url(event["url"])
                            if result["outcome"] != "played":
                                turn.error = result["outcome"]
                            if result["stopped"]:
                                fields = {"outcome": "stopped"}
                        finally:
                            self._played(**fields)
                            reported = True
                    elif kind == "error":
                        turn.error = turn.error or event["code"]
                    elif kind == "lost":
                        turn.error, over = "lost", True
                        break
                    elif kind == "end":
                        turn.ended = over = True
                        again = event.get("continue_conversation", again)
                        break
        except Refused as err:
            turn.error, over = str(err), True
        except TimeoutError:
            turn.error = "timeout"
        except asyncio.CancelledError:
            # The reply may be on its way: Home Assistant hears that it is over.
            if not listening and not reported:
                self._played()
            raise
        finally:
            if talking is not None:
                talking.cancel()
            # An end may still wait to be read: a ring takes over once the reply was
            # heard, a moment before the speaker is done.
            if any(e["kind"] == "end" for e in link.events[turn.run_id]):
                turn.ended = True
            elif not over:
                link.send("unsubscribe_events", subscription=turn.run_id)
            self.turn = None
            turn.over_at = self.world.now
            turn.clean = turn.can_answer and turn.touched == self.touched
        return again and turn.error is None

    async def _talk(self, turn: Turn, handler: int) -> None:
        """Send the microphone, 0.1 s at a time, until it is closed."""
        frame = (array("h", [turn.number]) * 1600).tobytes()
        while True:
            turn.link.audio(handler, frame)
            await asyncio.sleep(FRAME)

    def stop(self, *, player: bool = False) -> None:
        """The owner ends what the panel is doing, by a word, a tap or a gesture.

        The Stop of its media ``player`` is another: it ends a reply, and the turn
        then waits for Home Assistant to end it.
        """
        playing = self.playing
        if playing is not None and playing.ring:
            self.upset_at = self.world.now
        if player and self.turn is not None:
            if playing is not None and not playing.ends.done():
                if playing.stream is not None and self.link is not None:
                    self.link.send_later("voice_stream_stop", stream_id=playing.stream)
                playing.stopped = True
                self._silence("stopped")
        elif self.run is not None:
            if self.turn is not None:
                self.turn.left_at = self.world.now
            self.stopped = True
            self.run.cancel()


@dataclass
class Call:
    """One announcement an automation or a person asked for."""

    clip: Clip
    panels: list[Panel]
    at: float
    task: asyncio.Task[Any]
    question: bool
    touched: dict[str, int]
    clean: bool  # every panel was free to play it, and nothing else happened there
    done_at: float | None = None
    stopped_at: float | None = None  # the automation behind it was stopped
    error: BaseException | None = None


@dataclass
class VoiceWorld:
    """The installation, its panels and its radios, and what people do there."""

    config_dir: Path
    names: tuple[str, ...] = ("Attic", "Porch")
    home: VirtualHome = field(init=False)
    panels: list[Panel] = field(init=False)
    radios: list[Radio] = field(init=False)
    clips: dict[int, Clip] = field(default_factory=dict)
    turns: dict[int, Turn] = field(default_factory=dict)
    calls: list[Call] = field(default_factory=list)
    # What a person answers when an automation asks them something.
    answer: Script = field(default_factory=Script)
    broken: list[str] = field(default_factory=list)
    offset: float = 1_000_000.0
    _stack: ExitStack[Any] = field(default_factory=ExitStack)

    def __post_init__(self) -> None:
        self.home = VirtualHome(self.config_dir, self._setup)
        self.panels = [Panel(self, i, name) for i, name in enumerate(self.names)]
        self.radios = [Radio("Radio"), Radio("Old amplifier", mute_only=True)]
        self.clips[TIMER_TAG] = Clip(TIMER_TAG, 2.0)
        self.clips[CHIME_TAG] = Clip(CHIME_TAG, 0.5)

    @property
    def hass(self) -> HomeAssistant:
        return self.home.hass

    @property
    def now(self) -> float:
        return self.home.clock.now

    def new_clip(self, seconds: float, fate: str = "ok") -> Clip:
        clip = Clip(FIRST_TAG + len(self.clips), seconds, fate)
        self.clips[clip.tag] = clip
        return clip

    def new_turn(
        self, panel: Panel, script: Script, link: Link, *, continued: bool
    ) -> Turn:
        turn = Turn(len(self.turns) + 1, panel, script, self.now, link)
        turn.touched = panel.touched
        turn.can_answer = (
            panel.speaker_works
            and not panel.announcing
            # Its voice may have been switched on a moment ago.
            and self.now > panel.configured_at + 1
        )
        if not continued:
            turn.ignored = self.now - panel.woken_at < WAKE_WORD_COOLDOWN + 0.7
            panel.woken_at = self.now
        self.turns[turn.number] = turn
        return turn

    def __enter__(self) -> VoiceWorld:
        unreachable = AsyncMock(side_effect=CannotConnectError)
        clock = self.home.clock
        played_reply = type("_Played", (PlayedReplyAudio,), {"world": self})

        async def nothing(*_args: Any, **_kwargs: Any) -> None:
            return None

        world = self

        async def resolve(
            _satellite: Any,
            message: str,
            media_id: str | None,
            preannounce_media_id: str | None = None,
        ) -> Any:
            # Core has the speech made, or finds the media; it takes a moment.
            await asyncio.sleep(0.05)
            if media_id == assist_satellite.TIMER_FINISHED_URL:
                media_id = world.clips[TIMER_TAG].url
            if preannounce_media_id is not None:
                ring = preannounce_media_id == assist_satellite.TIMER_FINISHED_URL
                preannounce_media_id = world.clips[TIMER_TAG if ring else CHIME_TAG].url
            media_id = media_id or world.new_clip(1.0).url
            return satellite_entity.AssistSatelliteAnnouncement(
                message=message,
                media_id=media_id,
                original_media_id=media_id,
                tts_token=None,
                media_id_source="url",
                preannounce_media_id=preannounce_media_id,
            )

        web = Web(self)
        for target, name, value in (
            (time, "monotonic_ns", lambda: int(clock.monotonic() * 1e9)),
            (HaPaneldClient, "async_get_health", unreachable),
            (HaPaneldClient, "async_get_status", unreachable),
            (HaPaneldClient, "async_get_panel_install_status", unreachable),
            (feed_coordinator.StableReleaseCoordinator, "_async_update_data", nothing),
            (device_setup, "async_attempt", nothing),
            # A real program, whose answer simulated time does not wait for.
            (vars(ffmpeg)["FFVersion"], "get_version", AsyncMock(return_value="7.1")),
            (voice_stream, "SendspinServer", PlayedServer),
            (voice_stream, "SendspinConnection", PlayedConnection),
            (voice_stream, "_ReplyAudio", played_reply),
            (voice_stream, "async_get_clientsession", lambda _hass: web),
            (
                satellite_entity,
                "async_pipeline_from_audio_stream",
                PlayedPipeline(self),
            ),
            (satellite_entity, "async_get_pipeline", lambda *_args: PIPELINE),
            (
                satellite_entity.AssistSatelliteEntity,
                "_resolve_announcement_media_id",
                resolve,
            ),
            (assist_satellite, "async_get_pipelines", lambda _hass: [PIPELINE]),
            (assist_satellite, "async_get_pipeline", lambda *_args: PIPELINE),
        ):
            self._stack.enter_context(patch.object(target, name, value))
        self._stack.enter_context(self.home)
        self.home.run(self._add_house())
        self.connect_all()
        self.home.pass_time(20)  # long enough for all of it to be saved
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stack.close()

    async def _setup(self, hass: HomeAssistant) -> None:
        MockUser(id=USER_ID, name="Panel").add_to_hass(hass)
        for component in ("homeassistant", "media_player", DOMAIN):
            assert await async_setup_component(hass, component, {})
        await hass.data[DATA_COMPONENT].async_add_entities(
            [RadioEntity(radio) for radio in self.radios]
        )

    async def _add_house(self) -> None:
        hass = self.hass
        for panel in self.panels:
            entry = MockConfigEntry(
                domain=DOMAIN,
                entry_id=panel.entry_id,
                title=panel.name,
                unique_id=panel.did,
                source=SOURCE_USER,
                version=1,
                minor_version=4,
                data={
                    CONF_ADDRESS: panel.address,
                    CONF_TRANSPORT_USER_ID: USER_ID,
                    CONF_INSTALL_IDENTITY: True,
                    CONF_SESSION_WRITES: True,
                    CONF_DEVICE_SETUP: DEVICE_SETUP_ADOPT,
                },
            )
            await hass.config_entries.async_add(entry)
        self.area = ar.async_get(hass).async_create("Office").id
        entities = er.async_get(hass)
        for radio in self.radios:
            assert radio.entity is not None
            entities.async_update_entity(radio.entity.entity_id, area_id=self.area)

    def area_of(self, _panel: Panel) -> str:
        return self.area

    def connect_all(self) -> None:
        for panel in self.panels:
            self.call(panel.connect)
        self.home.pass_time(2)
        devices = dr.async_get(self.hass)
        for panel in self.panels:
            device = devices.async_get_device_by_identifier(
                (DOMAIN, panel.entry_id), panel.entry_id
            )
            area = self.area_of(panel)
            if device is not None and device.area_id != area:
                self.call(partial(devices.async_update_device, device.id, area_id=area))

    def call(self, action: Callable[[], Any]) -> Any:
        """Run a synchronous step on the event loop."""

        async def step() -> Any:
            return action()

        return self.home.run(step())

    # What people and automations do.

    def entity_id(self, panel: Panel) -> str:
        entity_id = er.async_get(self.hass).async_get_entity_id(
            "assist_satellite", DOMAIN, f"{panel.entry_id}_assist_satellite"
        )
        assert entity_id is not None
        return entity_id

    def state(self, panel: Panel) -> str:
        state = self.hass.states.get(self.entity_id(panel))
        return "missing" if state is None else state.state

    def announce(
        self,
        panels: list[Panel],
        seconds: float,
        *,
        fate: str = "ok",
        chime: bool = True,
        question: bool = False,
    ) -> Call:
        clip = self.new_clip(seconds, fate)
        clean = all(panel.free for panel in panels) and fate in ("ok", "slow")
        for panel in panels:
            panel.touched += 1
        kind = "start_conversation" if question else "announce"
        media = "start_media_id" if question else "media_id"

        async def ask() -> None:
            await self.hass.services.async_call(
                "assist_satellite",
                kind,
                {
                    "entity_id": [self.entity_id(panel) for panel in panels],
                    media: clip.url,
                    "preannounce": chime,
                },
                blocking=True,
            )

        def start() -> Call:
            task = asyncio.get_running_loop().create_task(ask())
            call = Call(
                clip,
                panels,
                self.now,
                task,
                question,
                {panel.name: panel.touched for panel in panels},
                clean=clean,
            )

            def done(task: asyncio.Task[None]) -> None:
                call.done_at = self.now
                call.clean = call.clean and all(
                    panel.touched == call.touched[panel.name] for panel in panels
                )
                if not task.cancelled():
                    call.error = task.exception()

            task.add_done_callback(done)
            self.calls.append(call)
            return call

        result: Call = self.call(start)
        return result

    def start_timer(self, panel: Panel, seconds: int, name: str | None) -> str:
        device_id = er.async_get(self.hass).async_get(self.entity_id(panel)).device_id  # type: ignore[union-attr]

        def start() -> str:
            asyncio.get_running_loop().call_later(seconds, panel.timer_finishes)
            panel.timers_set.append((self.now, self.now + seconds))
            timer_id: str = self.hass.data[TIMER_DATA].start_timer(
                device_id, None, None, seconds, "en", name
            )
            return timer_id

        result: str = self.call(start)
        return result

    def holds_for_an_answer(self, panel: Panel) -> bool:
        """Whether the room is still low for the answer to a panel's question."""
        satellite = satellites(self.hass).get(panel.entry_id)
        return (
            satellite is not None
            and bool(satellite._duck._held)
            and satellite._run is None
            and satellite.state != "responding"
        )

    def restart(self, *, clean: bool, away: float) -> None:
        if clean:
            self.home.stop()
        else:
            self.home.cut_power()
        for panel in self.panels:
            panel.forget()
        for call in self.calls:
            if call.done_at is None:
                call.done_at, call.clean = self.now, False
        self.home.clock.now += away
        self.home.start()
        self.connect_all()

    def reload(self, panel: Panel) -> None:
        """Its owner reloads the panel's entry; the panel connects again."""
        assert self.home.run(self.hass.config_entries.async_reload(panel.entry_id))
        self.home.pass_time(3)

    # What people hear.

    def changed(self, radio: Radio) -> None:
        """Somebody did something to a radio."""
        radio.touched_at = self.now
        self.call(radio.tell)

    def loud(self, turn: Turn) -> list[str]:
        """The radios that play aloud over a reply, though nobody touched them."""
        # Turns can hold the room one after another without a gap, also one whose
        # lost connection is noticed late. A level chosen meanwhile stays.
        since = turn.at
        for other in reversed(self.turns.values()):
            if other.over_at is None or other.over_at > since - 25:
                since = min(since, other.at)
        return [
            radio.name
            for radio in turn.panel.radios
            if radio.playing
            and radio.reachable
            and radio.answers_in < 1
            and radio.touched_at < since - 3
            and self.now > turn.at + 1
            and not radio.quieter
        ]

    def heard(self, panel: Panel, tag: int) -> float:
        """How many seconds of one clip a panel played."""
        return sum(s.end - s.start for s in panel.sounds if s.tag == tag)

    def wrongs(self, grace: float) -> list[str]:
        """What was heard, or sent, that must never be."""
        found = list(self.broken)
        replies = {t.reply.tag: t for t in self.turns.values() if t.reply is not None}
        for panel in self.panels:
            turns = [t for t in self.turns.values() if t.panel is panel]
            streams: dict[int, set[str | None]] = {}
            for sound in panel.sounds:
                if sound.tag < FIRST_TAG:
                    continue
                streams.setdefault(sound.tag, set()).add(sound.stream)
                turn = replies.get(sound.tag)
                if turn is None:
                    continue
                if turn.panel is not panel:
                    found.append(f"{panel.name} spoke {turn.panel.name}'s reply")
                    continue
                newer = [t.at for t in turns if t.number > turn.number]
                limit = min([*newer, turn.left_at or 1e12])
                if sound.end > limit + grace:
                    found.append(
                        f"{panel.name} spoke the reply of {turn.at:.1f} s until"
                        f" {sound.end:.1f} s, over since {limit:.1f} s"
                    )
            found.extend(
                f"{panel.name} was given clip {tag} {len(which)} times"
                for tag, which in streams.items()
                if len(which) > 1
            )
            for before, after in pairwise(sorted(panel.sounds, key=lambda s: s.start)):
                if after.start < before.end - 0.05:
                    found.append(
                        f"{panel.name} played clips {before.tag} and {after.tag}"
                        f" at once at {after.start:.1f} s"
                    )
            rings = [s.start for s in panel.sounds if s.tag == TIMER_TAG]
            dues = [due for _, due in panel.timers_set]
            for turn in turns:
                due = max([d for d in dues if d < turn.at], default=1e12)
                if not any(due <= at < turn.at for at in rings):
                    continue  # nobody had heard the timer yet, so it goes on
                # A round that starts as the turn does is still to come.
                until = min([d for d in dues if d > turn.at - 0.5], default=1e12)
                late = [at for at in rings if turn.at + grace < at < until][1:]
                if late and turn.ended and not turn.ignored:
                    found.append(
                        f"{panel.name} still rang at {late[0]:.1f} s, though somebody"
                        f" spoke to it at {turn.at:.1f} s"
                    )
            for stream, ends in panel.ends.items():
                if len(ends) > 1:
                    found.append(f"{panel.name}'s stream {stream} ended twice: {ends}")
            found.extend(
                f"{panel.name} played the announcement of {call.at:.1f} s until"
                f" {sound.end:.1f} s, stopped at {call.stopped_at:.1f} s"
                for call in self.calls
                for sound in panel.sounds
                if call.stopped_at is not None
                and sound.tag == call.clip.tag
                and sound.stream is not None
                and sound.end > call.stopped_at + grace
            )
        for turn in self.turns.values():
            kinds = [event["kind"] for event in turn.link.events.get(turn.run_id, [])]
            if "end" in kinds[:-1]:
                found.append(f"the turn of {turn.at:.1f} s went on after its end")
        return found

    def missing(self) -> list[str]:
        """What nothing else touched and was still not heard whole."""
        found: list[str] = []
        for turn in self.turns.values():
            script = turn.script
            if not turn.clean or turn.left_at is not None or turn.ignored:
                continue
            what = f"the turn of {turn.at:.1f} s at {turn.panel.name}"
            found.extend(f"{radio} played on during {what}" for radio in turn.loud)
            if not turn.ended:
                found.append(f"{what} was never ended")
            if not script.speech or script.hears != "ok" or script.speech > MAX_LISTEN:
                continue
            if script.reply and script.clip in ("ok", "slow", "pauses"):
                heard = (
                    0.0
                    if turn.reply is None
                    else self.heard(turn.panel, turn.reply.tag)
                )
                if abs(heard - script.reply) > 0.15:
                    found.append(f"{what} was answered for {heard:.1f} s")
                if turn.went_on != script.question:
                    found.append(
                        f"{what} asked a question, and nobody listened"
                        if script.question
                        else f"{what} was over, and the panel went on listening"
                    )
        for call in self.calls:
            if not call.clean:
                continue
            what = f"the announcement of {call.at:.1f} s"
            if call.error is not None:
                found.append(f"{what} failed: {call.error!r}")
            for panel in call.panels:
                heard = self.heard(panel, call.clip.tag)
                if abs(heard - call.clip.seconds) > 0.15:
                    found.append(f"{what} was heard for {heard:.1f} s at {panel.name}")
        for panel in self.panels:
            rings = [s.start for s in panel.sounds if s.tag == TIMER_TAG]
            found.extend(
                f"{panel.name} never rang for the timer due at {due:.1f} s"
                for set_at, due in panel.timers_set
                if due < self.now - 5
                and set_at > panel.upset_at
                # One that finishes meanwhile rings for both.
                and not any(at >= due for at in rings)
            )
        return found

    # What is left over once nothing is going on.

    def left_over(self) -> list[str]:
        """Everything a conversation, an announcement or a timer left behind."""
        found = []
        known = satellites(self.hass)
        stream = async_get_voice_stream(self.hass)
        assert stream is not None
        for panel in self.panels:
            if not panel.present:
                continue
            satellite = known.get(panel.entry_id)
            if satellite is None:
                found.append(f"{panel.name} has no satellite")
                continue
            if self.state(panel) != "idle":
                found.append(f"{panel.name} is still {self.state(panel)}")
            for what, value in (
                ("a run", satellite._run),
                ("a reply", satellite._reply),
                ("announcements", satellite._announcements),
                ("lowered players", satellite._duck._held),
                ("a ring", satellite._rings),
            ):
                if value:
                    found.append(f"{panel.name} still has {what}")
            assert panel.link is not None
            if any(panel.link.connection.binary_handlers):
                found.append(f"{panel.name} still has an open audio channel")
            if panel.streams and not stream.ready(panel.client_id):
                found.append(f"{panel.name}'s player is gone")
        if stream._playing or stream._batches:
            found.append("a stream is still playing")
        found.extend(
            f"{radio.name} is left at {radio.level:.2f}"
            f"{' muted' if radio.muted else ''}, not {radio.chosen:.2f}"
            for radio in self.radios
            if radio.quieter
        )
        found.extend(
            f"the announcement of {call.at:.1f} s never finished"
            for call in self.calls
            if call.done_at is None
        )
        return found
