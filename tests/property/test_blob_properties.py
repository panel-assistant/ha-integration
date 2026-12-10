"""Property tests for the one-use transfer registry in ``panel_assistant.blob``.

Covers the rules the module promises for minted transfers: a token works once,
only in the direction it was minted for, only for its own panel entry or
browser user, and not after its lifetime; discarding is idempotent and cancels
the pending expiry sweep; ``take`` hands a browser upload back once; and
``receive`` returns the joined bytes with their digest or refuses an oversized
body. Home Assistant is replaced by a plain fake with a loop, an entry lookup
and a recording timer.
"""

from __future__ import annotations

import asyncio
import hashlib
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import blob
from custom_components.panel_assistant.blob import (
    BLOB_LIFETIME_SECONDS,
    BLOB_PATH,
    BlobRegistry,
    BlobTransferError,
    receive,
    sha256_hex,
)

ids = st.text("abcdef0123456789", min_size=1, max_size=8)
payloads = st.binary(max_size=300)
ctypes = st.sampled_from(["application/octet-stream", "application/gzip", "text/plain"])


class _Env:
    """A registry over a fake hass, a movable clock and recorded cancellations."""

    def __init__(self, entries: dict[str, str]) -> None:
        self.loop = asyncio.new_event_loop()
        self.now = 1000.0
        self.cancelled = 0
        self.entries = entries
        hass = SimpleNamespace(
            loop=self.loop,
            config_entries=SimpleNamespace(
                async_get_entry=lambda eid: (
                    SimpleNamespace(entry_id=eid, user=self.entries[eid])
                    if eid in self.entries
                    else None
                )
            ),
        )
        self.registry = BlobRegistry(hass)  # type: ignore[arg-type]

    def _timer(self, _hass: Any, _delay: float, _job: Any) -> Any:
        def cancel() -> None:
            self.cancelled += 1

        return cancel

    def __enter__(self) -> _Env:
        self._patches = [
            patch.object(blob, "async_call_later", self._timer),
            patch.object(blob, "_now", lambda: self.now),
            patch.object(
                blob,
                "panel_auth_matches",
                lambda _h, entry, user_id, _r: entry.user == user_id,
            ),
        ]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *_: object) -> None:
        for p in self._patches:
            p.stop()
        self.loop.close()


def _env(entry_id: str, user: str = "panel") -> _Env:
    return _Env({entry_id: user})


@given(entry_id=ids, data=payloads, ctype=ctypes, digest=st.text(max_size=64))
def test_download_ref_describes_the_registered_bytes(
    entry_id: str, data: bytes, ctype: str, digest: str
) -> None:
    """The reference names the token's URL, the byte count, digest and type.

    Promised by ``BlobRegistry.download``: the panel fetches from the returned
    reference.
    """
    with _env(entry_id) as env:
        token, ref = env.registry.download(entry_id, data, ctype, sha256=digest)
        assert ref == {
            "url": f"{BLOB_PATH}{token}",
            "size": len(data),
            "sha256": digest,
            "type": ctype,
        }


@given(entry_id=ids, data=payloads, ctype=ctypes)
def test_download_works_once_and_leaves_nothing_behind(
    entry_id: str, data: bytes, ctype: str
) -> None:
    """A download token yields its bytes to the bound panel once, then is gone.

    Promised by the module docstring ("works once") and ``claim``.
    """
    with _env(entry_id) as env:
        token, _ = env.registry.download(entry_id, data, ctype, sha256="x")
        first = env.registry.claim(token, "panel", upload=False)
        assert first is not None
        assert first.data == data
        assert first.content_type == ctype
        assert env.registry.claim(token, "panel", upload=False) is None
        assert env.registry._transfers == {}
        assert env.cancelled == 1


@given(entry_id=ids, size=st.integers(0, 10**6))
def test_upload_slot_works_once(entry_id: str, size: int) -> None:
    """An upload slot can be claimed by its panel once; the second claim fails.

    Promised by the module docstring ("works once") and ``claim``.
    """
    with _env(entry_id) as env:
        token, _ = env.registry.upload(entry_id, size)
        slot = env.registry.claim(token, "panel", upload=True)
        assert slot is not None
        assert slot.max_bytes == size
        assert env.registry.claim(token, "panel", upload=True) is None


@given(entry_id=ids, data=payloads, mint_download=st.booleans())
def test_direction_mismatch_is_refused_without_consuming(
    entry_id: str, data: bytes, mint_download: bool
) -> None:
    """A token used in the wrong direction is refused and still works rightly.

    Promised by ``claim`` ("a live transfer of the right direction").
    """
    with _env(entry_id) as env:
        if mint_download:
            token, _ = env.registry.download(entry_id, data, "x/y", sha256="x")
        else:
            token, _ = env.registry.upload(entry_id)
        assert env.registry.claim(token, "panel", upload=mint_download) is None
        assert env.registry.claim(token, "panel", upload=not mint_download)


@given(entry_id=ids, other=ids, data=payloads, mint_download=st.booleans())
def test_other_users_are_refused_without_consuming(
    entry_id: str, other: str, data: bytes, mint_download: bool
) -> None:
    """Only the entry's bound panel user can claim; a stranger changes nothing.

    Promised by the module docstring ("accepted only from that entry's bound
    panel user") and ``claim``.
    """
    stranger = "x" + other
    with _env(entry_id) as env:
        if mint_download:
            token, _ = env.registry.download(entry_id, data, "x/y", sha256="x")
        else:
            token, _ = env.registry.upload(entry_id)
        right = not mint_download
        assert env.registry.claim(token, stranger, upload=right) is None
        assert env.registry.claim(token, "panel", upload=right) is not None


@given(entry_id=ids, token=st.text(max_size=20))
def test_unknown_token_is_refused(entry_id: str, token: str) -> None:
    """A token never minted claims nothing, in either direction.

    Promised by the module docstring ("as if the token did not exist").
    """
    with _env(entry_id) as env:
        assert env.registry.claim(token, "panel", upload=False) is None
        assert env.registry.claim(token, "panel", upload=True) is None


@given(
    entry_id=ids, elapsed=st.floats(0, 2 * BLOB_LIFETIME_SECONDS), upload=st.booleans()
)
def test_transfers_expire_after_their_lifetime(
    entry_id: str, elapsed: float, upload: bool
) -> None:
    """A transfer is claimable strictly before its lifetime ends, never after.

    Promised by the module docstring ("expires after ten minutes").
    """
    with _env(entry_id) as env:
        if upload:
            token, _ = env.registry.upload(entry_id)
        else:
            token, _ = env.registry.download(entry_id, b"d", "x/y", sha256="x")
        env.now += elapsed
        claimed = env.registry.claim(token, "panel", upload=upload)
        assert (claimed is not None) == (elapsed < BLOB_LIFETIME_SECONDS)


@given(entry_id=ids, user=ids, data=payloads, upload=st.booleans())
def test_browser_transfers_are_not_claimable_by_the_panel_route(
    entry_id: str, user: str, data: bytes, upload: bool
) -> None:
    """A transfer bound to a browser user cannot be used by the panel route.

    Promised by the module docstring and ``claim``: the embed route alone
    serves a transfer minted for an administrator.
    """
    with _env(entry_id, user) as env:
        if upload:
            token, _ = env.registry.upload(entry_id, user_id=user)
        else:
            token, _ = env.registry.download(entry_id, data, "x/y", user, sha256="x")
        assert env.registry.claim(token, user, upload=upload) is None
        assert (
            env.registry.claim(token, user, upload=upload, entry_id=entry_id + "z")
            is None
        )
        assert (
            env.registry.claim(token, "n" + user, upload=upload, entry_id=entry_id)
            is None
        )
        assert (
            env.registry.claim(token, user, upload=upload, entry_id=entry_id)
            is not None
        )


@given(entry_id=ids, resolve=st.booleans(), times=st.integers(1, 3))
def test_discard_is_idempotent_and_cancels_pending_work(
    entry_id: str, resolve: bool, times: int
) -> None:
    """Discarding forgets the transfer, stops its sweep once and cancels a waiter.

    Promised by ``BlobRegistry.discard`` ("forget a transfer whose caller
    finished or failed").
    """
    with _env(entry_id) as env:
        token, received = env.registry.upload(entry_id)
        if resolve:
            received.set_result(b"done")
        for _ in range(times):
            env.registry.discard(token)
        assert env.cancelled == 1
        assert received.cancelled() == (not resolve)
        assert env.registry.claim(token, "panel", upload=True) is None


@given(entry_id=ids, user=ids, data=payloads, wrong=ids)
def test_take_returns_a_browser_upload_once_to_its_owner(
    entry_id: str, user: str, data: bytes, wrong: str
) -> None:
    """``take`` gives a finished upload to its entry and user once only.

    Promised by ``BlobRegistry.take`` ("return, once, the bytes a browser
    uploaded for one entry").
    """
    with _env(entry_id, user) as env:
        token, received = env.registry.upload(entry_id, user_id=user)
        assert env.registry.take(token, entry_id, user) is None
        received.set_result(data)
        assert env.registry.take(token, entry_id + "z", user) is None
        assert env.registry.take(token, entry_id, "w" + wrong + user) is None
        assert env.registry.take(token, entry_id, user) == data
        assert env.registry.take(token, entry_id, user) is None
        assert env.cancelled == 1


class _Request:
    def __init__(self, chunks: list[bytes]) -> None:
        self.content = self
        self._chunks = chunks

    async def iter_chunked(self, _size: int) -> Any:
        for chunk in self._chunks:
            yield chunk


def _receive(chunks: list[bytes], max_bytes: int) -> tuple[Any, asyncio.Future[bytes]]:
    async def run() -> tuple[Any, asyncio.Future[bytes]]:
        received: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()
        transfer = SimpleNamespace(
            file_upload=None, received=received, max_bytes=max_bytes
        )
        response = await receive(_Request(chunks), transfer)  # type: ignore[arg-type]
        return response, received

    return asyncio.run(run())


@settings(max_examples=40)
@given(
    chunks=st.lists(st.binary(max_size=50), max_size=8),
    slack=st.integers(0, 20),
)
def test_receive_accepts_a_body_within_its_limit(
    chunks: list[bytes], slack: int
) -> None:
    """A body within ``max_bytes`` resolves to its bytes and reports their digest.

    Promised by ``receive`` ("receive one bounded upload"): the reply carries
    the size and SHA-256 of the whole body.
    """
    body = b"".join(chunks)
    response, received = _receive(chunks, len(body) + slack)
    assert response.status == 200
    assert received.result() == body
    assert response.text == (
        f'{{"size": {len(body)}, "sha256": "{hashlib.sha256(body).hexdigest()}"}}'
    )


@settings(max_examples=40)
@given(
    chunks=st.lists(st.binary(min_size=1, max_size=50), min_size=1, max_size=8),
    data=st.data(),
)
def test_receive_refuses_a_body_over_its_limit(
    chunks: list[bytes], data: st.DataObject
) -> None:
    """A body over ``max_bytes`` is refused with 413 and fails its waiter.

    Promised by ``receive`` and ``MAX_UPLOAD_BYTES`` (the largest body taken).
    """
    total = sum(map(len, chunks))
    limit = data.draw(st.integers(0, total - 1))
    response, received = _receive(chunks, limit)
    assert response.status == 413
    assert isinstance(received.exception(), BlobTransferError)


@given(data=st.binary(max_size=500))
def test_sha256_hex_is_the_lowercase_hex_digest(data: bytes) -> None:
    """``sha256_hex`` is the 64-character lowercase hex SHA-256 of its input.

    Promised by ``sha256_hex`` ("Return the SHA-256 of data"); the panel
    compares it with its own digest.
    """
    digest = sha256_hex(data)
    assert digest == hashlib.sha256(data).hexdigest()
    assert len(digest) == 64
    assert digest == digest.lower()


@given(entry_id=ids, count=st.integers(2, 6))
def test_minted_tokens_are_distinct(entry_id: str, count: int) -> None:
    """Every minted transfer gets its own token.

    Promised by ``_mint`` ("minted per request"): a shared token would let one
    transfer be used for another.
    """
    with _env(entry_id) as env:
        tokens = [env.registry.upload(entry_id)[0] for _ in range(count)]
        assert len(set(tokens)) == count
