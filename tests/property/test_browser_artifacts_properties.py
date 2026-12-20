"""Properties of the browser release custody in ``browser_artifacts.py``.

Covers the storage directory choice (``_directory``) and the bounded,
hash-checked read of a stored release file (``_read_artifact``) against real
files in a temporary private directory: a good file reads back byte for byte,
any mismatch between the expectation and the file or its description is
refused with the stable invalid code, and a substituted symlink is never read.
"""

from __future__ import annotations

import hashlib
import os
import posixpath
import tempfile
from pathlib import Path
from types import SimpleNamespace

from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import browser_artifacts as browser
from custom_components.panel_assistant.install_artifacts import (
    ArtifactCustodyError,
    ArtifactErrorCode,
    InstallArtifact,
)

_IDS = st.binary(min_size=16, max_size=16).map(bytes.hex)
_BODIES = st.binary(min_size=1, max_size=3000)
_ROOTS = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyz0123456789_-", min_size=1, max_size=12
).map(lambda text: "/" + text)


def _fake_hass(root: str) -> SimpleNamespace:
    config = SimpleNamespace(path=lambda *parts: posixpath.join(root, *parts))
    return SimpleNamespace(config=config)


def _make_dir(base: str) -> str:
    directory = os.path.join(base, "custody")
    os.mkdir(directory, 0o700)
    os.chmod(directory, 0o700)
    return directory


def _write(directory: str, bundle_id: str, body: bytes) -> InstallArtifact:
    path = os.path.join(directory, f"{bundle_id}.apk")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, body)
    finally:
        os.close(fd)
    os.chmod(path, 0o600)
    return InstallArtifact(bundle_id, path, len(body), hashlib.sha256(body).hexdigest())


def _code(
    directory: str, bundle_id: str, expected: InstallArtifact
) -> ArtifactErrorCode:
    try:
        browser._read_artifact(directory, bundle_id, expected)
    except ArtifactCustodyError as err:
        return err.code
    raise AssertionError("read was accepted")


@given(root=_ROOTS)
def test_directory_is_fixed_under_storage(root: str) -> None:
    """The custody directory is always the integration's own folder in .storage.

    Promised by the ``_directory`` docstring: never accept storage paths or
    namespaces from a browser request.
    """
    assert browser._directory(_fake_hass(root)) == (  # type: ignore[arg-type]
        f"{root}/.storage/panel_assistant.browser_artifacts"
    )


@settings(max_examples=25)
@given(bundle_id=_IDS, body=_BODIES)
def test_read_returns_stored_bytes(bundle_id: str, body: bytes) -> None:
    """A file matching its size and sha256 reads back byte for byte.

    Promised by ``_read_artifact``: read bounded immutable bytes.
    """
    with tempfile.TemporaryDirectory() as base:
        directory = _make_dir(base)
        expected = _write(directory, bundle_id, body)
        assert browser._read_artifact(directory, bundle_id, expected) == body


@settings(max_examples=25)
@given(bundle_id=_IDS, body=_BODIES, other=_BODIES, data=st.data())
def test_read_refuses_any_mismatch(
    bundle_id: str, body: bytes, other: bytes, data: st.DataObject
) -> None:
    """A wrong hash, size, id or path is refused and leaves the file intact.

    Promised by ``_read_artifact``: every disagreement between the expected
    record and the file raises the READY_INVALID custody code.
    """
    with tempfile.TemporaryDirectory() as base:
        directory = _make_dir(base)
        good = _write(directory, bundle_id, body)
        kind = data.draw(st.sampled_from(["hash", "size", "id", "path", "bool"]))
        if kind == "hash":
            flipped = bytes([body[0] ^ 1]) + body[1:]
            bad = InstallArtifact(
                bundle_id, good.path, good.size, hashlib.sha256(flipped).hexdigest()
            )
        elif kind == "size":
            size = data.draw(
                st.integers(min_value=1, max_value=len(body) + len(other)).filter(
                    lambda n: n != len(body)
                )
            )
            bad = InstallArtifact(bundle_id, good.path, size, good.sha256)
        elif kind == "id":
            bad = InstallArtifact(
                bundle_id[::-1] + "0", good.path, good.size, good.sha256
            )
        elif kind == "path":
            bad = InstallArtifact(bundle_id, good.path + "x", good.size, good.sha256)
        else:
            bad = InstallArtifact(bundle_id, good.path, True, good.sha256)  # type: ignore[arg-type]
        assert _code(directory, bundle_id, bad) is ArtifactErrorCode.READY_INVALID
        assert Path(good.path).read_bytes() == body


@given(
    bundle_id=_IDS,
    size=st.integers(min_value=-5, max_value=0)
    | st.integers(min_value=256 * 1024 * 1024 + 1, max_value=2**40),
)
def test_read_refuses_out_of_range_sizes(bundle_id: str, size: int) -> None:
    """A declared size outside 1 byte to 256 MiB is refused before any read.

    Promised by ``_read_artifact`` bound check.
    """
    with tempfile.TemporaryDirectory() as base:
        directory = _make_dir(base)
        path = os.path.join(directory, f"{bundle_id}.apk")
        expected = InstallArtifact(bundle_id, path, size, "0" * 64)
        assert _code(directory, bundle_id, expected) is ArtifactErrorCode.READY_INVALID


@settings(max_examples=25)
@given(bundle_id=_IDS, body=_BODIES)
def test_read_never_follows_a_symlink(bundle_id: str, body: bytes) -> None:
    """A symlink standing in for the release file is never read through.

    Promised by the ``_read_artifact`` docstring: never following a
    substituted file link.
    """
    with tempfile.TemporaryDirectory() as base:
        directory = _make_dir(base)
        target = os.path.join(base, "elsewhere.apk")
        Path(target).write_bytes(body)
        os.chmod(target, 0o600)
        link = os.path.join(directory, f"{bundle_id}.apk")
        os.symlink(target, link)
        expected = InstallArtifact(
            bundle_id, link, len(body), hashlib.sha256(body).hexdigest()
        )
        try:
            result = browser._read_artifact(directory, bundle_id, expected)
        except ArtifactCustodyError:
            return
        raise AssertionError(f"symlink was read: {result!r}")


@settings(max_examples=25)
@given(bundle_id=_IDS, body=_BODIES)
def test_missing_directory_is_invalid_not_created(bundle_id: str, body: bytes) -> None:
    """Reading never creates the custody directory; absence means invalid.

    Promised by ``_read_artifact`` (``create=False`` on the directory check).
    """
    with tempfile.TemporaryDirectory() as base:
        directory = os.path.join(base, "custody")
        path = os.path.join(directory, f"{bundle_id}.apk")
        expected = InstallArtifact(bundle_id, path, len(body), "0" * 64)
        assert _code(directory, bundle_id, expected) is ArtifactErrorCode.READY_INVALID
        assert not os.path.exists(directory)


@settings(max_examples=25)
@given(bundle_id=_IDS, byte=st.binary(min_size=1, max_size=1))
def test_read_refuses_a_boolean_size(bundle_id: str, byte: bytes) -> None:
    """True is not a size, even for a one-byte file where True == 1.

    Promised by ``_read_artifact``: a boolean size is rejected as invalid.
    """
    with tempfile.TemporaryDirectory() as base:
        directory = _make_dir(base)
        good = _write(directory, bundle_id, byte)
        bad = InstallArtifact(bundle_id, good.path, True, good.sha256)  # type: ignore[arg-type]
        assert _code(directory, bundle_id, bad) is ArtifactErrorCode.READY_INVALID
