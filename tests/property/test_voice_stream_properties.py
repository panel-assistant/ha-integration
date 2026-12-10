"""Property tests for the pure surface of ``voice_stream``.

Covers the pairing store (``_PairingStore``: provision, revoke, persisted data),
the session-carried socket (``SessionSocket``: framing, ordered feed/receive,
close behaviour) and ``decode_clips`` (rate choice and PCM output).
"""

from __future__ import annotations

import asyncio
import base64
import io
import wave

from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import voice_stream as vs

ids = st.text(alphabet="abcdef0123456789-", min_size=1, max_size=8)
owners = st.sampled_from(["entry-a", "entry-b", "entry-c"])


class FakeStore:
    """The slice of a Home Assistant Store the pairing store uses."""

    def __init__(self) -> None:
        self.saved: list[object] = []

    def async_delay_save(self, data_func, delay) -> None:
        self.saved.append(data_func)


def make_store(records=None, key=b"k" * 32):
    return vs._PairingStore(FakeStore(), key, records or {})


@given(st.lists(st.tuples(ids, owners), max_size=12))
def test_provision_is_stable_per_client_and_owner(calls) -> None:
    """A panel gets the same key on every call while its owner is unchanged; a new
    owner gets a new key.

    Promised by the module docstring ("A panel gets the same key on every
    hello") and ``_PairingStore.provision`` ("minting it only the first time").
    """
    store = make_store()
    model: dict[str, tuple[str, bytes]] = {}
    for cid, owner in calls:
        key = store.provision(cid, owner)
        assert len(key) > 0
        if cid in model and model[cid][0] == owner:
            assert key == model[cid][1]
        elif cid in model:
            # A different owner takes the panel over with a fresh key.
            assert key != model[cid][1]
        model[cid] = (owner, key)


@given(st.lists(st.tuples(ids, owners), max_size=12))
def test_persisted_data_round_trips(calls) -> None:
    """What ``data()`` persists rebuilds an equivalent store.

    Promised by ``_PairingStore.data`` ("what is persisted") and its use as the
    constructor's ``records`` mapping and ``server_key`` after a restart.
    """
    store = make_store(key=b"s" * 32)
    keys = {cid: store.provision(cid, owner) for cid, owner in calls}
    data = store.data()
    assert vs.b64url_decode(data["server_key"]) == b"s" * 32
    rebuilt = vs._PairingStore(FakeStore(), b"s" * 32, data["records"])
    assert rebuilt.data() == data
    for cid, owner in calls:
        # Re-provisioning with the recorded owner returns the persisted key.
        if store._records[cid].owner == owner:
            assert rebuilt.provision(cid, owner) == keys[cid]


@given(st.lists(st.tuples(ids, owners), max_size=12), owners)
def test_revoke_removes_exactly_the_owners_records(calls, owner) -> None:
    """Revoking an entry forgets its records only and returns their ids.

    Promised by ``_PairingStore.revoke`` ("Forget every record an entry owned;
    return their client ids") and the module docstring.
    """
    store = make_store()
    for cid, o in calls:
        store.provision(cid, o)
    before = dict(store._records)
    expected = {cid for cid, r in before.items() if r.owner == owner}
    gone = store.revoke(owner)
    assert set(gone) == expected
    assert len(gone) == len(expected)
    assert set(store._records) == set(before) - expected
    assert all(store._records[c] == before[c] for c in store._records)
    assert store.revoke(owner) == []


@given(
    st.binary(max_size=200),
    st.booleans(),
    st.one_of(st.none(), ids),
)
def test_sent_frames_are_base64_events(data, text, stream_id) -> None:
    """A frame the server writes becomes a ``sendspin`` event carrying the bytes.

    Promised by the module docstring (base64 ``sendspin`` events) and
    ``SessionSocket._frame``; the stream id is attached to every frame.
    """
    events: list[dict] = []

    async def run() -> None:
        sock = vs.SessionSocket("c", events.append)
        sock.stream_id = stream_id
        if text:
            await sock.send_str(data.decode("latin-1"))
        else:
            await sock.send_bytes(data)

    asyncio.run(run())
    (event,) = events
    assert event["kind"] == vs.EVENT_SENDSPIN
    assert event["text"] is text
    assert event["stream_id"] == stream_id
    raw = base64.b64decode(event["frame"])
    assert raw == (data.decode("latin-1").encode() if text else data)


@given(st.binary(max_size=50))
def test_closed_socket_refuses_to_send(data) -> None:
    """After close, sending raises and emits nothing further.

    Promised by ``SessionSocket._frame`` (raises ``ConnectionResetError``).
    """
    events: list[dict] = []

    async def run() -> None:
        sock = vs.SessionSocket("c", events.append)
        assert await sock.close() is True
        assert await sock.close() is False
        n = len(events)
        for send in (sock.send_bytes(data), sock.send_str("x")):
            try:
                await send
            except ConnectionResetError:
                pass
            else:
                raise AssertionError("send on closed socket succeeded")
        assert len(events) == n

    asyncio.run(run())


@given(st.lists(st.tuples(st.binary(max_size=20), st.booleans()), max_size=40))
def test_feed_delivers_in_order_then_close(messages) -> None:
    """Messages fed are received in order; a closed socket then reports CLOSED.

    Promised by ``SessionSocket.feed`` ("in session order") and ``receive``.
    """
    msgs = [(d.decode("latin-1").encode() if t else d, t) for d, t in messages]

    async def run() -> None:
        sock = vs.SessionSocket("c", lambda e: None)
        for d, t in msgs:
            sock.feed(d, text=t)
        for d, t in msgs:
            m = await sock.receive()
            if t:
                assert m.type == vs.WSMsgType.TEXT and m.data.encode() == d
            else:
                assert m.type == vs.WSMsgType.BINARY and m.data == d
        await sock.close()
        assert (await sock.receive()).type == vs.WSMsgType.CLOSED
        sock.feed(b"late", text=False)
        assert (await sock.receive()).type == vs.WSMsgType.CLOSED

    asyncio.run(run())


@given(st.integers(min_value=vs.MAX_INBOX + 1, max_value=vs.MAX_INBOX + 20))
def test_unread_overflow_closes_the_socket(count) -> None:
    """An inbox that is never read closes the connection and notifies once.

    Promised by ``SessionSocket.feed`` (queue full: warn and ``close_now``).
    """
    events: list[dict] = []

    async def run() -> None:
        sock = vs.SessionSocket("c", events.append)
        for _ in range(count):
            sock.feed(b"x", text=False)
        assert sock.closed
        assert sock.close_code == 1000
        assert events == [{"kind": "sendspin_closed"}]

    asyncio.run(run())


def wav(rate: int, samples: list[int]) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(s.to_bytes(2, "little", signed=True) for s in samples))
    return buf.getvalue()


@settings(max_examples=15)
@given(
    st.sampled_from([8000, 16000, 22050, 24000]),
    st.lists(
        st.lists(st.integers(-3000, 3000), min_size=1, max_size=200),
        min_size=1,
        max_size=3,
    ),
)
def test_decode_same_rate_clips_concatenate(rate, clips) -> None:
    """Clips at one rate decode to that rate and their PCM back to back.

    Promised by ``decode_clips`` ("back to back to mono PCM", "each clip keeps
    its own rate").
    """
    pcm, got = vs.decode_clips([wav(rate, c) for c in clips])
    assert got == rate
    expected = b"".join(s.to_bytes(2, "little", signed=True) for c in clips for s in c)
    assert pcm == expected


@settings(max_examples=15)
@given(
    st.lists(st.sampled_from([8000, 16000, 24000]), min_size=1, max_size=3),
)
def test_decode_uses_lowest_rate(rates) -> None:
    """Differing clip rates decode to the lowest of them; PCM is whole samples.

    Promised by ``decode_clips`` ("the lowest of them all when they differ").
    """
    pcm, got = vs.decode_clips([wav(r, [100] * 240) for r in rates])
    assert got == min(rates)
    assert len(pcm) % 2 == 0


def test_decode_nothing_is_empty_at_fallback_rate() -> None:
    """No clips decode to no audio at the fallback rate.

    Promised by ``decode_clips`` (``min(rates, default=FALLBACK_RATE)``).
    """
    assert vs.decode_clips([]) == (b"", vs.FALLBACK_RATE)
