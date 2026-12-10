"""Property tests for ``panel_assistant.webview_supply``.

Covers the rules the module promises for the WebView files it holds: the one
fixed download address per hash, the hashed partial-file writer, the on-disk
check that a kept file still has its size and hash, the one-time clean-up of a
previous run's leftovers, the size limits, and the fetch path that keeps only a
fully verified file and leaves no partial file behind. Home Assistant is
replaced by a plain fake whose executor jobs run inline, and the network read
is replaced by a function that writes chosen bytes.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import tempfile
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant.webview import WEBVIEW_HOST
from custom_components.panel_assistant.webview_supply import (
    MAX_WEBVIEW_BYTES,
    SupplyError,
    WebViewSupply,
    _File,
    _Writer,
    webview_url,
)

HEX = st.text(alphabet="0123456789abcdef", min_size=64, max_size=64)
DATA = st.binary(min_size=1, max_size=300)
CHUNKS = st.lists(st.binary(max_size=64), max_size=8)


class _Hass:
    """A fake with the one executor method the supply uses, run inline."""

    async def async_add_executor_job(self, func: Any, *args: Any) -> Any:
        return func(*args)


def _supply(directory: str) -> WebViewSupply:
    return WebViewSupply(_Hass(), directory)  # type: ignore[arg-type]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@given(HEX)
def test_url_is_fixed_host_with_pinned_hash(sha256: str) -> None:
    """The address is https on the fixed host and names exactly the pinned hash.

    Promised by ``webview_url``: "fixed host, pinned hash".
    """
    url = webview_url(sha256)
    assert url == f"https://{WEBVIEW_HOST}/downloads/webview/{sha256}.apk"


@given(CHUNKS)
def test_writer_hashes_and_counts_what_it_writes(chunks: list[bytes]) -> None:
    """The partial file holds the written bytes, with matching digest and size.

    Promised by ``_Writer``: "the partial file, hashed as it is written".
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "x.part")
        writer = _Writer(path)
        writer.open()
        for chunk in chunks:
            writer.write(chunk)
        writer.close()
        writer.close()
        whole = b"".join(chunks)
        assert writer.size == len(whole)
        assert writer.digest.hexdigest() == _sha(whole)
        with open(path, "rb") as file:
            assert file.read() == whole
        writer.discard()
        writer.discard()
        assert not os.path.exists(path)


@given(DATA, st.integers(1, 5), st.integers(0, 255))
def test_matches_only_the_exact_size_and_hash(
    data: bytes, delta: int, flip: int
) -> None:
    """A kept file is accepted only with its real size and its real hash.

    Promised by ``WebViewSupply._matches`` and the lease docstring: the file
    on disk is checked again before use.
    """
    with tempfile.TemporaryDirectory() as tmp:
        supply = _supply(tmp)
        path = os.path.join(tmp, "f.apk")
        with open(path, "wb") as file:
            file.write(data)
        sha = _sha(data)
        assert supply._matches(path, sha, len(data))
        assert not supply._matches(path, sha, len(data) + delta)
        other = bytearray(data)
        other[0] ^= (flip % 255) + 1
        assert not supply._matches(path, _sha(bytes(other)), len(data))
        assert not supply._matches(os.path.join(tmp, "none.apk"), sha, len(data))


@given(
    st.lists(HEX, unique=True, min_size=1, max_size=4),
    st.lists(HEX, unique=True, min_size=0, max_size=4),
)
def test_prepare_clears_only_unheld_files_once(
    held: list[str], stale: list[str]
) -> None:
    """The first run clears a previous run's files but keeps ones in use.

    Promised by ``WebViewSupply._prepare``: "clear a previous run's files",

    """
    stale = [s for s in stale if s not in held]
    with tempfile.TemporaryDirectory() as tmp:
        directory = os.path.join(tmp, "d")
        supply = _supply(directory)
        supply.files = {h: _File() for h in held}
        os.makedirs(directory)
        for name in held:
            for suffix in (".apk", ".apk.part"):
                open(os.path.join(directory, name + suffix), "wb").close()
        for name in stale:
            for suffix in (".apk", ".apk.part"):
                open(os.path.join(directory, name + suffix), "wb").close()
        supply._prepare()
        left = set(os.listdir(directory))
        assert left == {h + s for h in held for s in (".apk", ".apk.part")}
        # The sweep happens once: a file added later survives a second call.
        late = os.path.join(directory, stale[0] + ".apk" if stale else "z.apk")
        open(late, "wb").close()
        supply._prepare()
        assert os.path.exists(late)


@given(
    st.one_of(st.integers(max_value=0), st.integers(min_value=MAX_WEBVIEW_BYTES + 1))
)
def test_fetch_refuses_sizes_outside_the_limit(size: int) -> None:
    """A size of zero or below, or above the maximum, is refused as too large.

    Promised by ``MAX_WEBVIEW_BYTES`` ("the largest WebView file a panel may
    name") and ``_async_fetch``.
    """
    with tempfile.TemporaryDirectory() as tmp:
        supply = _supply(os.path.join(tmp, "d"))
        try:
            asyncio.run(supply._async_fetch("a" * 64, size))
        except SupplyError as err:
            assert err.cause == "too_large"
        else:
            raise AssertionError("size outside the limit was accepted")
        assert not os.path.exists(os.path.join(tmp, "d"))


@settings(max_examples=30)
@given(DATA, st.sampled_from(["honest", "corrupt", "longer", "shorter"]))
def test_fetch_keeps_only_verified_files_and_no_partial(data: bytes, mode: str) -> None:
    """A download is kept only if size and hash both match; no partial remains.

    Promised by ``_async_fetch``: "Download, check and keep the file", with
    the lease's "verified file".
    """
    honest = mode == "honest"
    served = {
        "honest": data,
        "corrupt": bytes([data[0] ^ 1]) + data[1:],
        "longer": data + b"\0",
        "shorter": data[:-1],
    }[mode]

    async def fake_download(
        self: WebViewSupply, sha256: str, size: int, writer: _Writer
    ) -> None:
        await self.hass.async_add_executor_job(writer.write, served)

    original = WebViewSupply._async_download
    WebViewSupply._async_download = fake_download  # type: ignore[method-assign]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            supply = _supply(os.path.join(tmp, "d"))
            sha = _sha(data)
            try:
                path = asyncio.run(supply._async_fetch(sha, len(data)))
            except SupplyError as err:
                assert not honest
                assert err.cause == "mismatch"
                assert os.listdir(supply.directory) == []
            else:
                assert honest
                assert path == supply._path(sha)
                with open(path, "rb") as file:
                    assert file.read() == data
                assert os.listdir(supply.directory) == [f"{sha}.apk"]
    finally:
        WebViewSupply._async_download = original  # type: ignore[method-assign]


@given(DATA)
def test_fetch_reuses_a_matching_file_without_downloading(data: bytes) -> None:
    """A file already on disk with the right hash is returned, not fetched again.

    Promised by the lease comment: "the next finds the file on disk and checks
    its hash again before using it".
    """

    async def boom(*args: Any) -> None:
        raise AssertionError("downloaded again")

    original = WebViewSupply._async_download
    WebViewSupply._async_download = boom  # type: ignore[method-assign,assignment]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            supply = _supply(os.path.join(tmp, "d"))
            supply.swept = True
            os.makedirs(supply.directory)
            sha = _sha(data)
            with open(supply._path(sha), "wb") as file:
                file.write(data)
            assert asyncio.run(supply._async_fetch(sha, len(data))) == supply._path(sha)
    finally:
        WebViewSupply._async_download = original  # type: ignore[method-assign]
