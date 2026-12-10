"""Properties of the recovery file custody in ``panel_backup_recovery.py``.

Covers ``RecoveryCustody``: identity validation (entry id and digest), the
publish then verify then download round trip keeping exact bytes, refusal of
files whose digest, size, version or header do not match, listing of stored
files, and deletion that touches only recognised recovery files. Everything runs
on small real SQLite files under a temporary directory.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
from hashlib import sha256
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant.panel_backup_recovery import (
    RecoveryCustody,
    RecoveryInvalidError,
)

_SMALL = settings(max_examples=25)

_ENTRY_IDS = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-",
    min_size=1,
    max_size=24,
)
_VERSIONS = st.integers(min_value=0, max_value=2**31 - 1)
_ROWS = st.lists(st.text(max_size=40), max_size=8)
_BAD_IDS = st.one_of(
    st.just(""),
    st.text(alphabet="./ \\:!", min_size=1, max_size=6),
    st.builds(
        lambda a, b: a + "/" + b, st.text("ab", max_size=3), st.text("ab", max_size=3)
    ),
    st.just("a\n"),
    st.just("é"),
)
_BAD_DIGESTS = st.one_of(
    st.just(""),
    st.text(alphabet="0123456789abcdef", max_size=63),
    st.text(alphabet="0123456789abcdef", min_size=65, max_size=70),
    st.text(alphabet="ABCDEF", min_size=64, max_size=64),
    st.just("../" + "a" * 61),
    st.just("a" * 64 + "\n"),
)


def _make_db(path: Path, version: int, rows: list[str]) -> tuple[str, int]:
    connection = sqlite3.connect(path)
    try:
        connection.execute("CREATE TABLE t (v TEXT)")
        connection.executemany("INSERT INTO t VALUES (?)", [(r,) for r in rows])
        connection.execute(f"PRAGMA user_version={version}")
        connection.commit()
    finally:
        connection.close()
    data = path.read_bytes()
    return sha256(data).hexdigest(), len(data)


def _publish(custody: RecoveryCustody, base: Path, entry_id, version, rows):
    source = base / "upload.bin"
    digest, size = _make_db(source, version, rows)
    stored = custody.publish_file(entry_id, source, digest)
    return stored, digest, size, source


@_SMALL
@given(_ENTRY_IDS, _VERSIONS, _ROWS)
def test_published_file_verifies_and_downloads_exact_bytes(entry_id, version, rows):
    """A published file verifies with its own digest, size and version, and the
    download path returns the same bytes (``publish_file``, ``verify``,
    ``verified_path``)."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        custody = RecoveryCustody(base / "backups")
        (base / "backups").mkdir()
        source = base / "upload.bin"
        digest, size = _make_db(source, version, rows)
        original = source.read_bytes()
        stored = custody.publish_file(entry_id, source, digest)
        assert stored.read_bytes() == original
        assert not source.exists()
        custody.verify(entry_id, digest, size, version)
        assert custody.verified_path(entry_id, digest) == stored
        assert stored.read_bytes() == original


@_SMALL
@given(_BAD_IDS, st.text("0123456789abcdef", min_size=64, max_size=64), _ENTRY_IDS)
def test_unsafe_identity_is_refused_without_touching_disk(bad_id, digest, good_id):
    """An entry id or digest outside the allowed shape raises
    ``RecoveryInvalidError`` on every path-taking operation and leaves the
    store empty (``RecoveryCustody._path``)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "backups"
        root.mkdir()
        custody = RecoveryCustody(root)
        with pytest.raises(RecoveryInvalidError):
            custody.verified_path(bad_id, digest)
        with pytest.raises(RecoveryInvalidError):
            custody.delete_file(bad_id, digest)
        with pytest.raises(RecoveryInvalidError):
            custody.publish_file(bad_id, Path(tmp) / "missing", digest)
        assert list(root.iterdir()) == []
        # delete_panel_files forgets an unrecognised id silently.
        assert custody.delete_panel_files(bad_id) is None


@_SMALL
@given(_BAD_DIGESTS, _ENTRY_IDS)
def test_malformed_digest_is_refused(bad_digest, entry_id):
    """A digest that is not 64 lowercase hex characters is refused for every
    entry id (``RecoveryCustody._path``)."""
    with tempfile.TemporaryDirectory() as tmp:
        custody = RecoveryCustody(Path(tmp))
        for call in (
            lambda: custody.verified_path(entry_id, bad_digest),
            lambda: custody.delete_file(entry_id, bad_digest),
            lambda: custody.verify(entry_id, bad_digest, 1, 0),
        ):
            with pytest.raises(RecoveryInvalidError):
                call()


@_SMALL
@given(
    _ENTRY_IDS,
    _VERSIONS,
    _ROWS,
    st.sampled_from(["size", "version", "digest", "header"]),
    st.integers(min_value=1, max_value=1000),
)
def test_verify_rejects_any_mismatch(entry_id, version, rows, kind, delta):
    """``verify`` refuses a stored file whose size, user_version or digest
    differs from the expected values, or whose header is not SQLite
    (``_verify_file``, via ``RecoveryCustody.verify``)."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "backups").mkdir()
        custody = RecoveryCustody(base / "backups")
        stored, digest, size, _ = _publish(custody, base, entry_id, version, rows)
        if kind == "size":
            size += delta
        elif kind == "version":
            version = (
                (version + delta) % 2**31 if delta % 2 else (version - delta) % 2**31
            )
        elif kind == "digest":
            digest = sha256(digest.encode()).hexdigest()
            stored.with_name(f"{digest}.sqlite").write_bytes(stored.read_bytes())
        else:
            data = bytearray(stored.read_bytes())
            data[0] ^= 0xFF
            stored.write_bytes(bytes(data))
            # A damaged header must be refused even with its own new digest.
            digest = sha256(bytes(data)).hexdigest()
            renamed = stored.with_name(f"{digest}.sqlite")
            stored.rename(renamed)
            size = len(data)
        with pytest.raises(RecoveryInvalidError):
            custody.verify(entry_id, digest, size, version)


@_SMALL
@given(_ENTRY_IDS, st.binary(max_size=200))
def test_non_sqlite_bytes_are_refused_even_with_matching_digest(entry_id, data):
    """Bytes that do not begin with the SQLite header never verify, even when
    the digest and size match them (``_verify_file`` header check)."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "backups").mkdir()
        custody = RecoveryCustody(base / "backups")
        digest = sha256(data).hexdigest()
        source = base / "upload.bin"
        source.write_bytes(data)
        stored = custody.publish_file(entry_id, source, digest)
        before = stored.read_bytes()
        with pytest.raises(RecoveryInvalidError):
            custody.verified_path(entry_id, digest)
        with pytest.raises(RecoveryInvalidError):
            RecoveryCustody.verify_staged(stored, digest, len(data), 0)
        assert stored.read_bytes() == before


@_SMALL
@given(
    st.dictionaries(_ENTRY_IDS, st.lists(_ROWS, min_size=1, max_size=3), max_size=3),
)
def test_list_all_reports_exactly_the_stored_files(panels):
    """``list_all`` returns every published file under its panel with the right
    digest and size, newest first, and omits panels without files
    (``RecoveryCustody.list_all``)."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        root = base / "backups"
        root.mkdir()
        custody = RecoveryCustody(root)
        expected: dict[str, dict[str, int]] = {}
        for entry_id, variants in panels.items():
            for index, rows in enumerate(variants):
                _, digest, size, _ = _publish(custody, base, entry_id, index, rows)
                expected.setdefault(entry_id, {})[digest] = size
        listing = custody.list_all()
        assert set(listing) == set(expected)
        for entry_id, files in listing.items():
            assert {f["digest"]: f["size"] for f in files} == expected[entry_id]
            stamps = [f["stored_at"] for f in files]
            assert stamps == sorted(stamps, reverse=True)


@_SMALL
@given(
    _ENTRY_IDS,
    st.lists(
        st.text("abcdefghij._-", min_size=1, max_size=12), max_size=4, unique=True
    ),
)
def test_list_all_ignores_unrecognised_files_and_symlinks(entry_id, junk_names):
    """Files whose names are not ``<digest>.sqlite`` and symlinked panel
    directories are not listed (``RecoveryCustody.list_all``)."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        root = base / "backups"
        directory = root / "recovery" / entry_id
        directory.mkdir(parents=True)
        for name in junk_names:
            (directory / f"{name}.sqlite").write_bytes(b"x")
        outside = base / "outside"
        outside.mkdir()
        (outside / f"{'a' * 64}.sqlite").write_bytes(b"x")
        link = root / "recovery" / "linked"
        os.symlink(outside, link)
        assert RecoveryCustody(root).list_all() == {}


@_SMALL
@given(_ENTRY_IDS, _ROWS, _ROWS)
def test_delete_file_removes_only_that_file_and_empty_directory(
    entry_id, rows_a, rows_b
):
    """``delete_file`` removes exactly the named file, keeps siblings, and
    removes the panel directory only once it is empty
    (``RecoveryCustody.delete_file``)."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        root = base / "backups"
        root.mkdir()
        custody = RecoveryCustody(root)
        path_a, digest_a, _, _ = _publish(custody, base, entry_id, 1, rows_a)
        path_b, digest_b, _, _ = _publish(custody, base, entry_id, 2, [*rows_b, "b"])
        assert digest_a != digest_b
        custody.delete_file(entry_id, digest_a)
        assert not path_a.exists()
        assert path_b.exists()
        custody.delete_file(entry_id, digest_b)
        assert not path_b.parent.exists()


@_SMALL
@given(
    _ENTRY_IDS,
    st.lists(st.text("abcdefghij", min_size=1, max_size=8), max_size=3, unique=True),
    st.integers(min_value=0, max_value=2),
)
def test_delete_panel_files_removes_only_recognised_files(entry_id, other_names, count):
    """``delete_panel_files`` removes every ``<digest>.sqlite`` for the panel
    and nothing else, removing the directory only when it is left empty
    (``RecoveryCustody.delete_panel_files``)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "backups"
        directory = root / "recovery" / entry_id
        directory.mkdir(parents=True)
        recognised = [
            directory / f"{sha256(bytes([i])).hexdigest()}.sqlite" for i in range(count)
        ]
        for path in recognised:
            path.write_bytes(b"x")
        others = [directory / f"{name}.txt" for name in other_names]
        for path in others:
            path.write_bytes(b"y")
        RecoveryCustody(root).delete_panel_files(entry_id)
        assert not any(path.exists() for path in recognised)
        assert all(path.exists() for path in others)
        assert directory.exists() == bool(others)
