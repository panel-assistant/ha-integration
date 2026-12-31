"""Speech played in step on several panels, over Sendspin inside each session.

One Sendspin server serves every panel of this Home Assistant. It has no
listener of its own and advertises nothing: each panel granted
``voice_stream_session`` gets a Sendspin connection carried inside its Panel
Assistant session. What the server writes reaches the panel as ``sendspin``
events on its hello subscription, base64 because Home Assistant writes every
message to a client as text; what the panel writes arrives as
``voice_stream_frame`` commands, in order. Sendspin's own Noise handshake runs
inside that connection with the key the hello reply carried, so the panel is
admitted as paired without any pairing step. A panel gets the same key on every
hello; the key belongs to the panel's config entry and is forgotten when the
entry is removed.

Panel Assistant decides what each panel plays. Every stream it starts has a
``stream_id``. The message that tells a panel to play names that id and is sent
before the stream's first frame on that session, every frame sent while the
stream is the panel's carries the id, and ``voice_stream_end`` closes it:
``played`` at drain, ``preempted`` when something newer replaces it or the
panel asks to stop, ``failed`` otherwise. Panel Assistant finishes the
announcement or reply itself at that point. A session that negotiated
``speaker_ready`` sends ``voice_stream_ready`` for the stream before it receives
PCM. Its ``voice_stream_progress`` events say that the stream goes on: they mark
committed audio, and a reply whose agent pauses in the middle of it.
A session that negotiated ``playback_receipt`` answers each stream that ended
``played`` with ``voice_stream_result`` once its speaker is done: ``played``,
``silent`` when it was muted or at zero, or ``failed``. Only a broadcast waits
for it.

Announcements that Home Assistant hands to several panels as separate entity
calls are gathered for ``COALESCE_WINDOW``, fetched and decoded once at their
own rate, and played to every panel whose Sendspin player is ready as one
stream. A panel that is not ready gets the announcement by URL as before.
"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import secrets
import threading
from collections.abc import AsyncIterator, Callable, Hashable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from io import BytesIO
from time import monotonic
from typing import Any, Final, cast

import av
from aiohttp import ClientWebSocketResponse, WSMessage, WSMsgType
from aiosendspin.noise import (
    Identity,
    InMemoryServerPairingStore,
    ServerPairingRecord,
    b64url_decode,
    b64url_encode,
    generate_psk,
    psk_id_for,
)
from aiosendspin.server import AudioFormat, SendspinServer
from aiosendspin.server.connection import SendspinConnection
from aiosendspin.server.group import SendspinGroup
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .store_save import async_save_or_log

_LOGGER = logging.getLogger(__name__)

SIGNAL_PLAYER_READY_CHANGED: Final = f"{DOMAIN}_player_ready_changed"
DATA_VOICE_STREAM: Final = "voice_stream"
STORAGE_KEY: Final = f"{DOMAIN}.voice_stream"
STORAGE_VERSION: Final = 1
SAVE_DELAY: Final = 1.0

SERVER_NAME: Final = "Panel Assistant"
EVENT_SENDSPIN: Final = "sendspin"
EVENT_VOICE_STREAM_END: Final = "voice_stream_end"
EVENT_VOICE_STREAM_PROGRESS: Final = "voice_stream_progress"
SPEAKER_READY_TIMEOUT: Final = 5.0
OUTCOME_PLAYED: Final = "played"
OUTCOME_PREEMPTED: Final = "preempted"
OUTCOME_FAILED: Final = "failed"
# Only a panel says this of a stream: it played, but could not be heard.
OUTCOME_SILENT: Final = "silent"
# Audio fed per commit; Sendspin caps a chunk at 150 ms.
SLICE_MS: Final = 100
# At most this much audio is queued ahead of the clock; players hold the rest.
MAX_AHEAD_US: Final = 2_000_000
# A reply plays from its first audio while Home Assistant is still speaking it.
# Its first audio is scheduled this far ahead, not at Sendspin's usual 0.25 s:
# a producer that falls behind the timeline moves it forward, and the panel
# fills the gap with silence. On 2026-12-18 a reply needed 0.45 s (the 0.25 s
# lead plus 0.2 s it fell behind in its first 0.3 s; panel log "Lost sync"
# 164 ms, then 35 ms). This allows about twice that, so a reply starts about
# 0.75 s later than its first audio could.
REPLY_START_LEAD_US: Final = 1_000_000
# The longest a stream's last frame runs past its last sample.
LAST_FRAME_US: Final = 25_000
# Home Assistant starts every entity of one service call together, so the calls
# of one announcement arrive within a few ms of the first. The clip is fetched
# and decoded while the window is open.
COALESCE_WINDOW: Final = 0.15
# Frames from a panel waiting for the server. A frame is never dropped, since
# Noise counts them: a panel that outruns this loses its Sendspin connection.
MAX_INBOX: Final = 256
# How long the end of a stream may take to reach the session before the panel
# is told it ended anyway.
DRAIN_TIMEOUT: Final = 2.0
# Used when a clip does not state its rate.
FALLBACK_RATE: Final = 48_000
# Bound each shared chime/speech preparation. 16 MiB PCM holds about 175 s of
# 48 kHz mono audio; longer clips use the existing independent URL playback.
# These are retained-buffer limits, not a bound on codec internals or all groups.
# A streamed reply holds at most these at once, however long it runs.
MAX_ENCODED_BYTES: Final = 16 * 1024 * 1024
MAX_PCM_BYTES: Final = 16 * 1024 * 1024
PREPARATION_TIMEOUT: Final = 15.0
# A reply plays as Home Assistant speaks it, so nothing is retained whole: its
# first audio, and each later piece of its download, must come within this.
REPLY_IDLE_TIMEOUT: Final = PREPARATION_TIMEOUT
# A panel gives up a stream it has heard nothing of for 10 s (STREAM_IDLE_MS in
# the app), so a reply that pauses for longer, while its agent uses a tool, says
# this often that it goes on.
REPLY_WAITING_INTERVAL: Final = 5.0
# How long live speech may go quiet before it has ended.
LIVE_IDLE_TIMEOUT: Final = 3.0
# A small probe lets the decoder start on the first frames of a reply.
_REPLY_PROBE: Final = 4096


def _join_and_decode(
    clips: Iterable[list[bytes]], deadline: float | None = None
) -> tuple[bytes, int]:
    """Assemble each downloaded clip from its chunks, then decode them. Blocking."""
    return decode_clips([b"".join(chunks) for chunks in clips], deadline)


class _Pipe(io.RawIOBase):
    """Bytes handed from the event loop to a decoder thread, read as they come.

    ``room`` says whether it holds less than its limit, so the download can
    wait for the decoder instead of buffering the whole reply.
    """

    def __init__(self, limit: int, on_read: Callable[[], None]) -> None:
        super().__init__()
        self._ready = threading.Condition()
        self._buffer = bytearray()
        self._ended = False
        self._limit = limit
        self._on_read = on_read

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return False

    def room(self) -> bool:
        with self._ready:
            return len(self._buffer) < self._limit

    def feed(self, data: bytes | None) -> None:
        """Add downloaded bytes; None ends the input, also to unblock a read."""
        with self._ready:
            if data is None:
                self._ended = True
            else:
                self._buffer.extend(data)
            self._ready.notify_all()

    def readinto(self, buffer: Any) -> int:
        with self._ready:
            while not self._buffer and not self._ended:
                self._ready.wait()
            size = min(len(buffer), len(self._buffer))
            buffer[:size] = self._buffer[:size]
            del self._buffer[:size]
        self._on_read()
        return size


def _decode_progressively(
    pipe: _Pipe, emit: Callable[[int, bytes], None], stopped: threading.Event
) -> None:
    """Decode a clip to mono PCM as its bytes arrive. Blocking."""
    with av.open(
        pipe,
        "r",
        buffer_size=_REPLY_PROBE,
        options={"probesize": str(_REPLY_PROBE), "analyzeduration": "0"},
    ) as container:
        audio = container.streams.audio[0]
        rate = audio.rate or FALLBACK_RATE
        resampler = av.AudioResampler(format="s16", layout="mono", rate=rate)
        for frame in container.decode(audio):
            for res in resampler.resample(frame):
                if stopped.is_set():
                    return
                emit(rate, bytes(memoryview(res.planes[0])[: res.samples * 2]))
        for res in resampler.resample(None):
            emit(rate, bytes(memoryview(res.planes[0])[: res.samples * 2]))


class _ReplyAudio:
    """A reply's PCM, decoded while its download is still running.

    It holds at most ``MAX_ENCODED_BYTES`` downloaded and ``MAX_PCM_BYTES``
    decoded at once: the download waits for the decoder, and the decoder for
    playback. The download and the decoder thread end with it: ``aclose``
    stops both, and wakes either one waiting. Whoever plays it sets ``taken``
    and closes it; until then the caller that made it does.
    """

    # Told every REPLY_WAITING_INTERVAL while audio is awaited, also when a
    # little of it comes in between.
    on_waiting: Callable[[], None] | None = None

    def __init__(self, hass: HomeAssistant, url: str) -> None:
        self._hass = hass
        self._room = asyncio.Event()
        self._pipe = _Pipe(MAX_ENCODED_BYTES, self._read)
        self._stopped = threading.Event()
        self._space = threading.Condition()
        self._queued = 0
        self._pcm: asyncio.Queue[tuple[int, bytes] | BaseException | None] = (
            asyncio.Queue()
        )
        self.taken = False
        self._tell_at = hass.loop.time() + REPLY_WAITING_INTERVAL
        self._download = hass.async_create_background_task(
            self._async_download(url), f"{DOMAIN} voice reply download"
        )
        self._decoder = hass.async_add_executor_job(
            _decode_progressively, self._pipe, self._emit, self._stopped
        )
        self._decoder.add_done_callback(self._decoded)
        self.rate = FALLBACK_RATE
        self._first: bytes | None = None

    def _read(self) -> None:
        with suppress(RuntimeError):  # the loop is closing
            self._hass.loop.call_soon_threadsafe(self._room.set)

    def _emit(self, rate: int, pcm: bytes) -> None:
        with self._space:
            # A piece larger than the whole limit still passes, alone.
            while (
                self._queued
                and self._queued + len(pcm) > MAX_PCM_BYTES
                and not self._stopped.is_set()
            ):
                self._space.wait(0.1)
            if self._stopped.is_set():
                return
            self._queued += len(pcm)
        with suppress(RuntimeError):
            self._hass.loop.call_soon_threadsafe(self._pcm.put_nowait, (rate, pcm))

    def _decoded(self, future: asyncio.Future[None]) -> None:
        error = None if future.cancelled() else future.exception()
        self._pcm.put_nowait(error)

    async def _async_download(self, url: str) -> None:
        try:
            async with async_get_clientsession(self._hass).get(url) as response:
                response.raise_for_status()
                # A stalled download is bounded where its audio is awaited.
                # Small reads keep it within the pipe's limit plus one read.
                async for chunk in response.content.iter_chunked(_REPLY_PROBE):
                    while not self._pipe.room():
                        self._room.clear()
                        if not self._pipe.room():
                            await self._room.wait()
                    self._pipe.feed(chunk)
        finally:
            self._pipe.feed(None)

    async def _async_next(self) -> bytes | None:
        async with asyncio.timeout(REPLY_IDLE_TIMEOUT):
            while True:
                with suppress(TimeoutError):
                    async with asyncio.timeout_at(self._tell_at):
                        item = await self._pcm.get()
                        break
                self._tell_at = self._hass.loop.time() + REPLY_WAITING_INTERVAL
                if self.on_waiting is not None:
                    self.on_waiting()
        if item is None:
            # A download that failed is the reply's failure, not its end.
            if (
                self._download.done()
                and not self._download.cancelled()
                and (error := self._download.exception()) is not None
            ):
                raise error
            return None
        if isinstance(item, BaseException):
            raise item
        self.rate, pcm = item
        with self._space:
            self._queued -= len(pcm)
            self._space.notify_all()
        return pcm

    async def async_start(self) -> bool:
        """Wait for the first audio; False when the reply has none."""
        self._first = await self._async_next()
        return bool(self._first)

    async def __aiter__(self) -> AsyncIterator[bytes]:
        if self._first:
            first, self._first = self._first, None
            yield first
        while (pcm := await self._async_next()) is not None:
            yield pcm

    async def aclose(self) -> None:
        self._stopped.set()
        with self._space:
            self._space.notify_all()
        self._download.cancel()
        self._pipe.feed(None)
        with suppress(Exception, asyncio.CancelledError):
            await self._download
        with suppress(Exception):
            await self._decoder


class LiveAudio:
    """PCM that arrives while it is spoken; ``feed(None)`` is where it ends.

    Whoever plays it sets ``taken`` and closes it, as with ``_ReplyAudio``. A
    sender that goes quiet for ``LIVE_IDLE_TIMEOUT`` has ended it too.
    """

    def __init__(self, rate: int) -> None:
        self.rate = rate
        self.taken = False
        self._pcm: asyncio.Queue[bytes | None] = asyncio.Queue()
        # When the speech ended, on the loop's clock; None while it goes on.
        self.ended_at: float | None = None
        # Told once, when the speech ends, however it ends.
        self.on_end: Callable[[], None] | None = None

    def feed(self, pcm: bytes | None) -> None:
        """Add speech, or end it; nothing is added after the end."""
        if self.ended_at is not None:
            return
        self._pcm.put_nowait(pcm or None)
        if not pcm:
            self.ended_at = asyncio.get_running_loop().time()
            if self.on_end is not None:
                self.on_end()

    async def __aiter__(self) -> AsyncIterator[bytes]:
        try:
            while True:
                async with asyncio.timeout(LIVE_IDLE_TIMEOUT):
                    pcm = await self._pcm.get()
                if pcm is None:
                    return
                yield pcm
        except TimeoutError:
            self.feed(None)

    async def aclose(self) -> None:
        self.feed(None)


type _Audio = bytes | _ReplyAudio | LiveAudio


async def _async_slices(pcm: _Audio, step: int) -> AsyncIterator[bytes]:
    """Cut PCM into slices of ``step`` bytes, the last one partial."""
    if isinstance(pcm, bytes):
        for offset in range(0, len(pcm), step):
            yield pcm[offset : offset + step]
        return
    pending = bytearray()
    async for part in pcm:
        pending.extend(part)
        while len(pending) >= step:
            yield bytes(pending[:step])
            del pending[:step]
    if pending:
        yield bytes(pending)


def decode_clips(
    clips: Iterable[bytes], deadline: float | None = None
) -> tuple[bytes, int]:
    """Decode clips back to back to mono PCM; return it and its rate.

    Each clip keeps its own rate, or the lowest of them all when they differ,
    so nothing is upsampled: the server converts for each player. Blocking:
    run in an executor.
    """
    if deadline is None:
        deadline = monotonic() + PREPARATION_TIMEOUT

    def check_deadline() -> None:
        # Canceling the async wait cannot terminate its executor thread. Check
        # between native operations too; a blocked codec call is not interruptible.
        if monotonic() >= deadline:
            raise TimeoutError("speech preparation deadline exceeded")

    clips = list(clips)
    rates = []
    for data in clips:
        check_deadline()
        with av.open(BytesIO(data), "r") as container:
            check_deadline()
            rates.append(container.streams.audio[0].rate or FALLBACK_RATE)
    rate = min(rates, default=FALLBACK_RATE)
    out = bytearray()

    def append(frame: av.AudioFrame) -> None:
        check_deadline()
        size = frame.samples * 2
        if size > MAX_PCM_BYTES - len(out):
            raise ValueError("speech PCM exceeds preparation limit")
        out.extend(memoryview(frame.planes[0])[:size])

    for data in clips:
        check_deadline()
        with av.open(BytesIO(data), "r") as container:
            check_deadline()
            resampler = av.AudioResampler(format="s16", layout="mono", rate=rate)
            for frame in container.decode(container.streams.audio[0]):
                check_deadline()
                for res in resampler.resample(frame):
                    append(res)
            for res in resampler.resample(None):
                append(res)
    check_deadline()
    return bytes(out), rate


class _PairingStore(InMemoryServerPairingStore):
    """The server's pairing records, kept in a Home Assistant ``Store``.

    Provisioning is synchronous because the hello reply that carries the key is
    sent synchronously; the base class keeps its records in a plain dict that
    the server's handshake reads.
    """

    def __init__(
        self,
        store: Store[dict[str, Any]],
        server_key: bytes,
        records: Mapping[str, Any],
    ) -> None:
        super().__init__()
        self._ha_store = store
        self._server_key = server_key
        self._records = {
            client_id: ServerPairingRecord.from_dict(record)
            for client_id, record in records.items()
        }

    def data(self) -> dict[str, Any]:
        """Return what is persisted: the server's key and every record."""
        return {
            "server_key": b64url_encode(self._server_key),
            "records": {cid: r.to_dict() for cid, r in self._records.items()},
        }

    async def _save(self) -> None:
        self._schedule_save()

    @callback
    def _schedule_save(self) -> None:
        self._ha_store.async_delay_save(self.data, SAVE_DELAY)

    @callback
    def provision(self, client_id: str, owner: str) -> bytes:
        """Return the panel's long-term key, minting it only the first time."""
        # A fresh hello identifies the current player even for a restored
        # store containing several old identities for the same entry.
        self.revoke(owner, keep=client_id)
        record = self._records.get(client_id)
        if record is None or record.owner != owner:
            psk = generate_psk()
            record = ServerPairingRecord(
                psk_id=psk_id_for(psk),
                psk=psk,
                client_id=client_id,
                pair_methods=[],
                owner=owner,
            )
            self._records[client_id] = record
            self._schedule_save()
        return record.psk

    @callback
    def revoke(self, owner: str, *, keep: str | None = None) -> list[str]:
        """Forget superseded players, or all players on entry removal."""
        gone = [
            cid for cid, r in self._records.items() if r.owner == owner and cid != keep
        ]
        for cid in gone:
            del self._records[cid]
        if gone:
            self._schedule_save()
        return gone


class SessionSocket:
    """A panel's Sendspin connection, carried by its Panel Assistant session.

    The Sendspin server takes it for a WebSocket: what it sends becomes a
    ``sendspin`` event, and what the panel sends is fed in by the session.
    """

    def __init__(
        self,
        client_id: str,
        send: Callable[[dict[str, Any]], None],
        *,
        check_ready: Callable[[], None] = lambda: None,
        speaker_ready: bool = False,
        playback_receipt: bool = False,
    ) -> None:
        """Carry ``client_id``'s connection; ``send`` sends one session event."""
        self.client_id = client_id
        self.speaker_ready = speaker_ready
        self.playback_receipt = playback_receipt
        self._send = send
        self._check_ready = check_ready
        self.connection: SendspinConnection | None = None
        self._inbox: asyncio.Queue[WSMessage] = asyncio.Queue(MAX_INBOX)
        self._closed = False
        # The stream this panel was told to play, while it is its own.
        self.stream_id: str | None = None
        # The last stream that played out here, until the panel reports on it.
        self.receipt: tuple[str, asyncio.Future[str]] | None = None

    @property
    def closed(self) -> bool:
        """Return whether the connection has ended."""
        return self._closed

    @property
    def close_code(self) -> int | None:
        """Return the close code: normal once closed."""
        return 1000 if self._closed else None

    def exception(self) -> BaseException | None:
        """Return no exception: the session ends a connection cleanly."""
        return None

    @callback
    def send_event(self, event: dict[str, Any]) -> None:
        """Send one event on the panel's session."""
        self._send(event)

    async def send_str(self, data: str) -> None:
        """Send a Sendspin text message."""
        self._frame(data.encode(), text=True)

    async def send_bytes(self, data: bytes) -> None:
        """Send a Sendspin binary message."""
        self._frame(data, text=False)

    def _frame(self, data: bytes, *, text: bool) -> None:
        if self._closed:
            raise ConnectionResetError("The panel's session has ended")
        self._send(
            {
                "kind": EVENT_SENDSPIN,
                "frame": base64.b64encode(data).decode(),
                "text": text,
                "stream_id": self.stream_id,
            }
        )

    @callback
    def feed(self, data: bytes, *, text: bool) -> None:
        """Hand the server one message from the panel, in session order."""
        if self._closed:
            return
        message = (
            WSMessage(WSMsgType.TEXT, data.decode(), "")
            if text
            else WSMessage(WSMsgType.BINARY, data, "")
        )
        try:
            self._inbox.put_nowait(message)
        except asyncio.QueueFull:
            _LOGGER.warning("A panel's Sendspin frames are not being read; closing")
            self.close_now()

    async def receive(self) -> WSMessage:
        """Return the panel's next message, or a close once the session ends."""
        # Sendspin has now handled the previous message, including the initial
        # player state that marks it connected. There is no server event for it.
        self._check_ready()
        if self._closed and self._inbox.empty():
            return WSMessage(WSMsgType.CLOSED, None, "")
        return await self._inbox.get()

    async def close(self) -> bool:
        """End the connection; the session itself stays."""
        was_open = not self._closed
        self.close_now()
        return was_open

    @callback
    def close_now(self, *, notify: bool = True) -> None:
        """End the connection now, waking a pending receive."""
        if self._closed:
            return
        self._closed = True
        self._check_ready()
        if notify:
            self._send({"kind": "sendspin_closed"})
        while True:
            try:
                self._inbox.put_nowait(WSMessage(WSMsgType.CLOSED, None, ""))
            except asyncio.QueueFull:
                self._inbox.get_nowait()
            else:
                return


@dataclass(slots=True)
class Listener:
    """One panel's part in an announcement or a reply.

    ``play`` sends the message that tells the panel to play the stream it
    names, and returns whether it was sent. ``wanted`` is asked before that, and
    before anything the panel plays is ended for it. ``ended`` hears the stream's
    outcome once it has ended for this panel. ``receipt`` is set just before
    that when the stream played and the panel will report on it: it resolves to
    the panel's own outcome, or never, so a wait for it needs a limit.
    """

    client_id: str | None
    play: Callable[[str], bool]
    listen_after: bool = False
    ended: Callable[[str], None] | None = None
    receipt: asyncio.Future[str] | None = None
    wanted: Callable[[], bool] = lambda: True


@dataclass(slots=True)
class _Member:
    listener: Listener
    socket: SessionSocket
    admission: asyncio.Future[None] | None


@dataclass(slots=True, eq=False)
class _Stream:
    stream_id: str
    members: dict[str, _Member] = field(default_factory=dict)
    task: asyncio.Task[None] | None = None
    group: SendspinGroup | None = None
    # What the panels still in it are told if it is cut off.
    outcome: str = OUTCOME_PREEMPTED


@dataclass(slots=True)
class _Batch:
    urls: tuple[str, ...]
    done: asyncio.Future[set[str]]
    members: list[Listener] = field(default_factory=list)


class VoiceStream:
    """The Sendspin voice server, its session connections and its streams."""

    def __init__(
        self, hass: HomeAssistant, server: SendspinServer, pairing: _PairingStore
    ) -> None:
        """Wrap a server whose pairing records live in ``pairing``."""
        self._hass = hass
        self._server = server
        self._pairing = pairing
        self._batches: dict[Hashable, _Batch] = {}
        # Each session's connection, and each panel's latest one.
        self._by_token: dict[str, SessionSocket] = {}
        self._by_client: dict[str, SessionSocket] = {}
        self._links: set[asyncio.Task[None]] = set()
        # One stream at a time per panel: a newer one replaces the older.
        self._playing: dict[str, _Stream] = {}
        # Held while panels change streams, so overlapping starts take turns
        # and the last to take it is what plays.
        self._start_lock = asyncio.Lock()

    @property
    def server(self) -> SendspinServer:
        """Return the Sendspin server."""
        return self._server

    @callback
    def grant(
        self,
        client_id: str,
        owner: str,
        *,
        speaker_ready: bool = False,
        playback_receipt: bool = False,
    ) -> dict[str, str | bool]:
        """Return what a panel's hello reply needs to connect inside its session."""
        grant: dict[str, str | bool] = {
            "server_id": self._server.id,
            "psk": b64url_encode(self._pairing.provision(client_id, owner)),
        }
        if speaker_ready:
            grant["speaker_ready"] = True
        if playback_receipt:
            grant["playback_receipt"] = True
        return grant

    @callback
    def attach(
        self,
        token: str,
        client_id: str,
        send: Callable[[dict[str, Any]], None],
        *,
        speaker_ready: bool = False,
        playback_receipt: bool = False,
    ) -> None:
        """Open the Sendspin connection a granted session carries."""
        self.detach(token)
        was_ready = False

        def check_ready() -> None:
            nonlocal was_ready
            ready = self.ready(client_id)
            if ready != was_ready:
                was_ready = ready
                async_dispatcher_send(self._hass, SIGNAL_PLAYER_READY_CHANGED)

        socket = SessionSocket(
            client_id,
            send,
            check_ready=check_ready,
            speaker_ready=speaker_ready,
            playback_receipt=playback_receipt,
        )
        self._by_token[token] = socket
        self._by_client[client_id] = socket
        self._link(socket)

    def _link(self, socket: SessionSocket) -> None:
        # The server-dialled form takes any socket; nothing is dialled here.
        connection = SendspinConnection(
            self._server, wsock_client=cast(ClientWebSocketResponse, socket)
        )
        socket.connection = connection
        task = self._hass.async_create_background_task(
            self._async_serve(connection), f"{DOMAIN} voice stream connection"
        )
        self._links.add(task)
        task.add_done_callback(self._links.discard)

    @staticmethod
    async def _async_serve(connection: SendspinConnection) -> None:
        # A session that ends while the server is still answering the player's
        # handshake leaves nothing to report: the panel dials again.
        with suppress(ConnectionResetError):
            await connection.handle_client()

    @callback
    def detach(self, token: str) -> None:
        """Close the connection a session carried, as the session ends."""
        socket = self._by_token.pop(token, None)
        if socket is None:
            return
        socket.close_now(notify=False)
        stream = self._playing.get(socket.client_id)
        member = None if stream is None else stream.members.get(socket.client_id)
        if stream is not None and member is not None and member.socket is socket:
            if member.admission is not None:
                member.admission.cancel()
            # Playback already admitted ends with the session that carried it,
            # though its audio may still be arriving.
            self._hass.async_create_background_task(
                self._async_leave_detached(stream, socket),
                f"{DOMAIN} voice stream detach",
            )
        if self._by_client.get(socket.client_id) is socket:
            del self._by_client[socket.client_id]

    async def _async_leave_detached(
        self, stream: _Stream, socket: SessionSocket
    ) -> None:
        async with self._start_lock:
            member = stream.members.get(socket.client_id)
            if member is not None and member.socket is socket:
                await self._async_leave(stream, socket.client_id, OUTCOME_FAILED)

    @callback
    def feed(self, token: str, data: bytes, *, text: bool) -> None:
        """Hand the server a frame a session carried from its panel."""
        socket = self._by_token.get(token)
        if socket is None:
            return
        # Only an explicit ordered reset may replace a closed connection. A frame
        # already in flight from its old player is not a fresh Noise handshake.
        socket.feed(data, text=text)

    async def async_reset(self, token: str) -> None:
        """End this player's interrupted speech before accepting its next handshake."""
        socket = self._by_token.get(token)
        if socket is None:
            return
        async with self._start_lock:
            socket.close_now(notify=False)
            stream = self._playing.get(socket.client_id)
            member = None if stream is None else stream.members.get(socket.client_id)
            if stream is not None and member is not None and member.socket is socket:
                await self._async_leave(stream, socket.client_id, OUTCOME_FAILED)
            # A session ending during cleanup must never acquire another link.
            if self._by_token.get(token) is socket:
                self.attach(
                    token,
                    socket.client_id,
                    socket._send,
                    speaker_ready=socket.speaker_ready,
                    playback_receipt=socket.playback_receipt,
                )

    def _current_stream(self, token: str, stream_id: str) -> _Stream | None:
        socket = self._by_token.get(token)
        if socket is None or self._by_client.get(socket.client_id) is not socket:
            return None
        stream = self._playing.get(socket.client_id)
        if (
            stream is None
            or stream.stream_id != stream_id
            or socket.stream_id != stream_id
        ):
            return None
        member = stream.members.get(socket.client_id)
        if member is not None and member.socket is socket:
            return stream
        return None

    @callback
    def mark_speaker_ready(self, token: str, stream_id: str) -> None:
        """Accept admission only for this socket's exact pending stream."""
        stream = self._current_stream(token, stream_id)
        if stream is None:
            return
        socket = self._by_token[token]
        admission = stream.members[socket.client_id].admission
        if not socket.closed and admission is not None and not admission.done():
            admission.set_result(None)

    @callback
    def take_receipt(self, token: str, stream_id: str, outcome: str) -> None:
        """Accept one report on the stream that last played out in this session."""
        socket = self._by_token.get(token)
        if (
            socket is not None
            and socket.receipt is not None
            and socket.receipt[0] == stream_id
        ):
            socket.receipt[1].set_result(outcome)
            socket.receipt = None

    async def async_stop_stream(self, token: str, stream_id: str) -> None:
        """Take a session's panel off the stream it names, at its own request."""
        async with self._start_lock:
            if (stream := self._current_stream(token, stream_id)) is not None:
                cid = self._by_token[token].client_id
                await self._async_leave(stream, cid, OUTCOME_PREEMPTED)

    async def async_revoke(self, owner: str) -> None:
        """Forget a removed entry's panels and drop their connections."""
        for client_id in self._pairing.revoke(owner):
            client = self._server.get_client(client_id)
            if client is not None and client.connection is not None:
                await client.connection.disconnect(retry_connection=False)
            await self._server.remove_client(client_id)

    def ready(self, client_id: str | None) -> bool:
        """Return whether a panel's Sendspin player can play a stream now."""
        if (
            client_id is None
            or (socket := self._by_client.get(client_id)) is None
            or socket.closed
        ):
            return False
        client = self._server.get_client(client_id)
        # The server gives a player role only to a client admitted for
        # playback, which here means one holding the key its hello carried.
        return (
            client is not None
            and client.is_connected
            # On reset, the previous connection may still be closing.
            and client.connection is socket.connection
            and client.available
            and bool(client.roles_by_family("player"))
        )

    def playing(self, client_id: str | None) -> bool:
        """Return whether a panel is on a stream, playing or about to."""
        return client_id in self._playing

    async def async_announce(
        self, key: Hashable, listener: Listener, urls: tuple[str, ...]
    ) -> bool:
        """Join the announcement ``key``; return whether play was dispatched.

        False lets the caller use URL playback. Once dispatched, the panel's
        stream outcome comes through its end event.
        """
        if not self.ready(listener.client_id):
            return False
        batch = self._batches.get(key)
        if batch is None:
            batch = _Batch(urls, self._hass.loop.create_future())
            self._batches[key] = batch
            self._hass.async_create_background_task(
                self._async_run_batch(key, batch), f"{DOMAIN} voice announcement"
            )
        batch.members.append(listener)
        try:
            return listener.client_id in await asyncio.shield(batch.done)
        except asyncio.CancelledError:
            batch.members[:] = [
                member for member in batch.members if member is not listener
            ]
            raise

    async def async_withdraw(self, listener: Listener) -> None:
        """Withdraw this listener while preserving other members and newer speech."""
        async with self._start_lock:
            cid = listener.client_id
            stream = self._playing.get(cid) if cid is not None else None
            member = (
                stream.members.get(cid)
                if stream is not None and cid is not None
                else None
            )
            if member is not None and member.listener is listener:
                assert stream is not None and cid is not None
                await self._async_leave(stream, cid, OUTCOME_PREEMPTED)

    async def _async_run_batch(self, key: Hashable, batch: _Batch) -> None:
        streamed: set[str] = set()
        try:
            prepared = self._hass.async_create_task(self._async_prepare(batch.urls))
            await asyncio.sleep(COALESCE_WINDOW)
            # A same-key call after this opens a new batch, out of step but heard.
            self._forget(key, batch)
            streamed = await self._async_start(batch.members, *await prepared)
        except Exception:
            _LOGGER.warning("Could not stream an announcement", exc_info=True)
        finally:
            self._forget(key, batch)
            if not batch.done.done():
                batch.done.set_result(streamed)

    def _forget(self, key: Hashable, batch: _Batch) -> None:
        """Unregister ``batch``, leaving a newer batch of the same key open."""
        if self._batches.get(key) is batch:
            del self._batches[key]

    async def async_play_reply(self, listener: Listener, url: str) -> bool:
        """Dispatch a streamed reply to the answering panel; False means by URL."""
        if not self.ready(listener.client_id):
            return False
        # The reply streams from its first decoded audio, while Home Assistant
        # may still be speaking it.
        audio = _ReplyAudio(self._hass, url)
        streamed: set[str] = set()
        try:
            if await audio.async_start():
                streamed = await self._async_start([listener], audio, audio.rate)
        except Exception:
            _LOGGER.warning("Could not stream a voice reply", exc_info=True)
        finally:
            # Until a stream task takes it (a speaker that never became ready,
            # a cancelled start), the reply's download and decoder are ours.
            if not audio.taken:
                await audio.aclose()
        return listener.client_id in streamed

    async def async_play_live(
        self, listeners: list[Listener], audio: LiveAudio
    ) -> set[str]:
        """Play speech to panels in step while it is spoken; return who got it."""
        try:
            return await self._async_start(listeners, audio, audio.rate)
        finally:
            # Until a stream task takes it, ending it is ours.
            if not audio.taken:
                await audio.aclose()

    async def _async_prepare(self, urls: Iterable[str]) -> tuple[bytes, int]:
        """Fetch and decode, chime and speech back to back in one run."""
        session = async_get_clientsession(self._hass)
        deadline = monotonic() + PREPARATION_TIMEOUT
        clips: list[list[bytes]] = []
        total = 0
        async with asyncio.timeout(PREPARATION_TIMEOUT):
            for url in urls:
                async with session.get(url) as response:
                    response.raise_for_status()
                    chunks: list[bytes] = []
                    async for chunk in response.content.iter_chunked(64 * 1024):
                        total += len(chunk)
                        if total > MAX_ENCODED_BYTES:
                            raise ValueError(
                                "speech download exceeds preparation limit"
                            )
                        chunks.append(chunk)
                    clips.append(chunks)
            return await self._hass.async_add_executor_job(
                _join_and_decode, clips, deadline
            )

    async def _async_start(
        self, listeners: list[Listener], pcm: _Audio, rate: int
    ) -> set[str]:
        """Dispatch one stream and wait for its first PCM commit.

        Return every dispatched panel so it is never asked to play twice.
        """
        if not listeners or not pcm:
            return set()
        async with self._start_lock:
            eligible = [
                listener
                for listener in listeners
                if listener.client_id is not None and self.ready(listener.client_id)
            ]
            # Take these panels off what they were playing first, so its end
            # reaches each of them before the new stream does.
            for listener in list(eligible):
                if not any(member is listener for member in listeners):
                    continue
                if not listener.wanted():
                    eligible.remove(listener)
                    continue
                assert listener.client_id is not None
                if (old := self._playing.get(listener.client_id)) is not None:
                    await self._async_leave(old, listener.client_id, OUTCOME_PREEMPTED)
            stream = _Stream(secrets.token_urlsafe(12))
            for listener in eligible:
                cid = listener.client_id
                assert cid is not None
                socket = self._by_client.get(cid)
                if (
                    not any(member is listener for member in listeners)
                    or cid in stream.members
                    or socket is None
                    or not self.ready(cid)
                    or not listener.play(stream.stream_id)
                ):
                    continue
                socket.stream_id = stream.stream_id
                admission = (
                    self._hass.loop.create_future() if socket.speaker_ready else None
                )
                stream.members[cid] = _Member(listener, socket, admission)
                self._playing[cid] = stream
            dispatched = set(stream.members)
            admissions = {
                member.admission
                for member in stream.members.values()
                if member.admission is not None
            }

        try:
            ready: set[asyncio.Future[None]] = set()
            if admissions:
                # Stop, reset and replacement can retire members while
                # they are still waiting for their speakers.
                ready, _ = await asyncio.wait(admissions, timeout=SPEAKER_READY_TIMEOUT)

            async with self._start_lock:
                for cid, member in list(stream.members.items()):
                    if (
                        self._playing.get(cid) is not stream
                        or self._by_client.get(cid) is not member.socket
                        or not self.ready(cid)
                        or (
                            (admission := member.admission) is not None
                            and (admission not in ready or admission.cancelled())
                        )
                    ):
                        await self._async_end(stream, cid, OUTCOME_FAILED)
                if not stream.members:
                    return dispatched
                started: asyncio.Future[None] = self._hass.loop.create_future()
                stream.task = self._hass.async_create_background_task(
                    self._async_stream(stream, pcm, rate, started),
                    f"{DOMAIN} voice stream",
                )
                # Keep the membership stable while the Sendspin group forms.
                await asyncio.wait(
                    {started, stream.task}, return_when=asyncio.FIRST_COMPLETED
                )
        except asyncio.CancelledError:
            async with self._start_lock:
                for cid in list(stream.members):
                    await self._async_leave(stream, cid, OUTCOME_PREEMPTED)
            raise
        return dispatched

    async def _async_stream(
        self,
        stream: _Stream,
        pcm: _Audio,
        rate: int,
        started: asyncio.Future[None],
    ) -> None:
        """Play ``pcm`` to the stream's panels, then tell each how it ended."""
        if not isinstance(pcm, bytes):
            pcm.taken = True
        if isinstance(pcm, _ReplyAudio):
            pcm.on_waiting = lambda: self._send_progress(stream)
        outcome = OUTCOME_PLAYED
        group: SendspinGroup | None = None
        try:
            clients = [
                client
                for cid in stream.members
                if (client := self._server.get_client(cid)) is not None
            ]
            if not clients:
                raise RuntimeError("no panel of the stream is connected")
            group = stream.group = clients[0].group
            for client in clients[1:]:
                await group.add_client(client)
            # A member left in this group by an earlier stream is not ours now.
            for client in list(group.clients):
                if client not in clients:
                    await group.remove_client(client)
            push = group.start_stream()
            fmt = AudioFormat(sample_rate=rate, bit_depth=16, channels=1)
            step = rate * SLICE_MS // 1000 * 2
            end_us = 0
            next_progress_offset = 0
            offset = 0
            async for part in _async_slices(pcm, step):
                push.prepare_audio(part, fmt)
                at = await push.commit_audio(
                    play_start_us=push.now_us() + REPLY_START_LEAD_US
                    if offset == 0 and not isinstance(pcm, bytes)
                    else None
                )
                if offset >= next_progress_offset:
                    self._send_progress(stream)
                    next_progress_offset = offset + rate * 2
                if offset == 0:
                    started.set_result(None)
                # A late producer can move this slice's start forward. End on
                # the assigned timeline, including a partial final slice.
                end_us = at + len(part) // 2 * 1_000_000 // rate
                offset += len(part)
                await push.sleep_to_limit_buffer(MAX_AHEAD_US)
            # The server keeps the last few ms until told that no more comes, and
            # fills their frame with silence.
            await push.flush_audio()
            # stream/end makes players clear their buffers, so wait on the
            # server's clock until that frame has played.
            await asyncio.sleep(max(0, end_us + LAST_FRAME_US - push.now_us()) / 1e6)
        except asyncio.CancelledError:
            outcome = stream.outcome
        except Exception:
            _LOGGER.warning("A voice stream stopped early", exc_info=True)
            outcome = OUTCOME_FAILED
        finally:
            if group is not None:
                await group.stop()  # stream/end, at once when cut off
            if not isinstance(pcm, bytes):
                await pcm.aclose()
            for cid in list(stream.members):
                await self._async_end(stream, cid, outcome)

    @callback
    def _send_progress(self, stream: _Stream) -> None:
        """Tell each panel of a stream that it goes on."""
        for cid, member in stream.members.items():
            socket = member.socket
            if (
                socket.speaker_ready
                and not socket.closed
                and self._by_client.get(cid) is socket
                and socket.stream_id == stream.stream_id
            ):
                socket.send_event(
                    {
                        "kind": EVENT_VOICE_STREAM_PROGRESS,
                        "stream_id": stream.stream_id,
                    }
                )

    async def _async_leave(self, stream: _Stream, cid: str, outcome: str) -> None:
        """Take one panel off a stream, ending it for that panel alone."""
        if cid not in stream.members:
            return
        task = stream.task
        if len(stream.members) == 1 and task is not None and not task.done():
            stream.outcome = outcome
            task.cancel()
            await asyncio.wait({task})
        else:
            client = self._server.get_client(cid)
            if stream.group is not None and client is not None:
                await stream.group.remove_client(client)  # stream/end to it alone
        # Cancellation may have interrupted the task's final drain. Complete its
        # terminal delivery here too; _async_end claims each member only once.
        await self._async_end(stream, cid, outcome)

    async def _async_end(self, stream: _Stream, cid: str, outcome: str) -> None:
        """Tell one panel its stream ended, once the stream's end has reached it."""
        member = stream.members.get(cid)
        if member is None:
            return
        if (
            stream.group is not None
            and not member.socket.closed
            and self._by_client.get(cid) is member.socket
            and (client := self._server.get_client(cid)) is not None
        ):
            with suppress(TimeoutError):
                async with asyncio.timeout(DRAIN_TIMEOUT):
                    await client.wait_role_drained("player")
                    # The stream's end leaves the player's queue unsent when it
                    # must go out ahead of the message that ends playback.
                    while (  # noqa: ASYNC110 - aiosendspin has no event for it
                        link := client.connection
                    ) is not None and link._priority_messages:
                        await asyncio.sleep(0.005)
        # Keep the member discoverable during drain, then claim completion
        # without yielding so reset/preemption cannot lose or duplicate its end.
        member = stream.members.pop(cid, None)
        if member is None:
            return
        if member.admission is not None:
            member.admission.cancel()
        if self._playing.get(cid) is stream:
            del self._playing[cid]
        socket = member.socket
        if socket.closed:
            outcome = OUTCOME_FAILED
        if socket.stream_id == stream.stream_id and self._by_client.get(cid) is socket:
            # The audio link may be closed while its parent session still holds
            # a delayed play. Cache its failure there before reset is acknowledged.
            socket.send_event(
                {
                    "kind": EVENT_VOICE_STREAM_END,
                    "stream_id": stream.stream_id,
                    "outcome": outcome,
                    "listen_after": member.listener.listen_after,
                }
            )
            socket.stream_id = None
            if outcome == OUTCOME_PLAYED and socket.playback_receipt:
                member.listener.receipt = self._hass.loop.create_future()
                socket.receipt = stream.stream_id, member.listener.receipt
        if member.listener.ended is not None:
            member.listener.ended(outcome)

    async def async_stop(self, _event: Event | None = None) -> None:
        """Stop every stream and close every connection."""
        for stream in set(self._playing.values()):
            if stream.task is not None:
                stream.task.cancel()
        for token in list(self._by_token):
            self.detach(token)
        await self._server.close()


async def async_setup_voice_stream(hass: HomeAssistant) -> None:
    """Start the one Sendspin server; sessions carry its connections."""
    store: Store[dict[str, Any]] = Store(
        hass, STORAGE_VERSION, STORAGE_KEY, private=True
    )
    data = await store.async_load() or {}
    if "server_key" in data:
        identity = Identity.from_private_bytes(b64url_decode(data["server_key"]))
        pairing = _PairingStore(store, identity.private_bytes, data.get("records", {}))
    else:
        identity = Identity.generate()
        pairing = _PairingStore(store, identity.private_bytes, {})
        # Now, not later: the server's id is what every panel verifies.
        await async_save_or_log(store, pairing.data())
    server = SendspinServer(
        hass.loop,
        identity,
        SERVER_NAME,
        async_get_clientsession(hass),
        pairing_store=pairing,
        allow_unencrypted=False,
        # Strict: a late first client/state is awaited (aiosendspin 10.0.1+).
        allow_noncompliant_clients=False,
    )
    voice = VoiceStream(hass, server, pairing)
    hass.data.setdefault(DOMAIN, {})[DATA_VOICE_STREAM] = voice
    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, voice.async_stop)


def async_get_voice_stream(hass: HomeAssistant) -> VoiceStream | None:
    """Return the voice server, once it has started."""
    voice: VoiceStream | None = hass.data.get(DOMAIN, {}).get(DATA_VOICE_STREAM)
    return voice
