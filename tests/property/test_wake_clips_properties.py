"""Property tests for the on-disk clip store and sidebar op schemas in ``wake_clips``.

Covers the rules the module promises: a clip exists once its JSON does and is
listed oldest first by ``received_at``; storing without audio never writes and
a repeat store reports a duplicate without changing the clip; the per-panel cap
removes the oldest clips and never the clip being stored; deleting by name or
all at once returns how many clips existed and leaves no audio behind; expiry
removes clips past the cutoff (or with an unreadable time) and old leftovers
but not fresh ones; the ZIP holds each clip's audio and a metadata CSV in
order; and the sidebar op schemas accept only well-formed arguments. Everything
runs on plain directories under a temporary folder.
"""

from __future__ import annotations

import csv
import io
import json
import os
import tempfile
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import voluptuous as vol
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import wake_clips as wc

clip_ids = st.text("0123456789abcdef", min_size=32, max_size=32)
wavs = st.binary(min_size=1, max_size=40)
stamps = st.integers(min_value=0, max_value=10**6).map(
    lambda s: (datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=s)).isoformat()
)
clip_maps = st.dictionaries(clip_ids, st.tuples(stamps, wavs), min_size=1, max_size=8)


def _record(clip: str, received_at: str) -> dict[str, object]:
    return {
        "clip": clip,
        "recorded_at": "2026-01-01T00:00:00+00:00",
        "received_at": received_at,
        "wake_word": "hey",
        "phrase": "hey there",
        "score": 0.5,
        "cutoff": 0.4,
        "command_followed": True,
        "version_code": 1,
        "sha256": "0" * 64,
    }


def _fill(folder: Path, clips: dict[str, tuple[str, bytes]]) -> None:
    for clip, (stamp, wav) in clips.items():
        wc._store(folder.parent, folder, _record(clip, stamp), wav)


def _order(clips: dict[str, tuple[str, bytes]]) -> list[str]:
    return sorted(clips, key=lambda c: (clips[c][0], c))


@given(clip_maps)
@settings(max_examples=15)
def test_records_oldest_first_and_size_is_bytes_on_disk(clips):
    """Stored clips list oldest first by (received_at, clip) with their on-disk size.

    Promised by ``_records`` ("oldest first, and their size on disk").
    """
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "panel"
        _fill(folder, clips)
        records, size = wc._records(folder)
        assert [r["clip"] for r in records] == _order(clips)
        on_disk = sum(p.stat().st_size for p in folder.iterdir())
        assert size == on_disk


@given(clip_ids, stamps, wavs, wavs)
@settings(max_examples=15)
def test_store_without_audio_writes_nothing_and_repeat_is_duplicate(
    clip, stamp, wav, other
):
    """Without audio nothing is written; a repeat store is a duplicate, unchanged.

    Promised by ``WakeClipStore.async_store`` and ``_store``.
    """
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "root"
        folder = root / "panel"
        assert wc._store(root, folder, _record(clip, stamp), None) is False
        assert not root.exists()
        assert wc._store(root, folder, _record(clip, stamp), wav) is False
        later = _record(clip, "2999-01-01T00:00:00+00:00")
        assert wc._store(root, folder, later, other) is True
        assert wc._store(root, folder, later, None) is True
        assert wc._read_clip(folder, clip) == wav
        assert wc._records(folder)[0][0]["received_at"] == stamp


@given(clip_maps, st.integers(min_value=1, max_value=8), st.data())
@settings(max_examples=20)
def test_rotate_drops_only_the_oldest_and_never_the_kept_clip(clips, limit, data):
    """Rotation trims to the limit by removing the oldest, sparing the kept clip.

    Promised by ``_rotate`` ("Delete the oldest clips down to limit", "Never the
    clip this store acknowledges").
    """
    keep = data.draw(st.sampled_from([None, *clips]))
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "panel"
        _fill(folder, clips)
        before = _order(clips)
        with patch.object(wc, "MAX_CLIPS_PER_PANEL", 10_000):
            wc._rotate(folder, limit, keep=keep)
        after = [r["clip"] for r in wc._records(folder)[0]]
        assert len(after) == min(len(before), limit)
        if keep is not None:
            assert keep in after
        assert after == [c for c in before if c in after]
        gone = [c for c in before if c not in after]
        pool = [c for c in before if c != keep]
        assert gone == pool[: len(gone)]
        for clip in gone:
            assert not (folder / f"{clip}.wav").exists()


@given(st.lists(st.tuples(clip_ids, stamps, wavs), min_size=1, max_size=10))
@settings(max_examples=15)
def test_store_keeps_panel_within_cap_and_latest_clip(entries):
    """Storing clips never leaves more than the cap and always keeps the latest clip.

    Promised by ``_store`` ("a failed store leaves the panel within the cap").
    """
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "root"
        folder = root / "panel"
        with patch.object(wc, "MAX_CLIPS_PER_PANEL", 3):
            for clip, stamp, wav in entries:
                wc._store(root, folder, _record(clip, stamp), wav)
                assert len(wc._records(folder)[0]) <= 3
                assert wc._has_clip(folder, clip)


@given(clip_maps, st.lists(clip_ids, max_size=6), st.booleans())
@settings(max_examples=20)
def test_delete_counts_held_clips_and_leaves_no_audio(clips, extra, everything):
    """Delete returns how many held clips went and leaves none of their files.

    Promised by ``WakeClipStore.async_delete`` ("return how many") and ``_delete``
    ("Everything: the clips, and any audio an interrupted store left behind").
    """
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "panel"
        _fill(folder, clips)
        (folder / ("e" * 32 + ".wav")).write_bytes(b"orphan")
        asked = list(clips)[::2] + extra
        removed = wc._delete(folder, None if everything else asked)
        if everything:
            assert removed == len(clips)
            assert list(folder.iterdir()) == []
            return
        gone = set(asked) & set(clips)
        assert removed == len(gone)
        for clip in clips:
            assert wc._has_clip(folder, clip) is (clip not in gone)
            if clip in gone:
                assert not (folder / f"{clip}.wav").exists()


@given(clip_ids, wavs)
@settings(max_examples=15)
def test_read_and_has_agree_on_what_a_clip_is(clip, wav):
    """A clip is held once its JSON exists; audio alone is not a clip.

    Promised by the module docstring ("a clip exists once its JSON does") and
    ``_read_clip`` / ``_has_clip``.
    """
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / f"{clip}.wav").write_bytes(wav)
        assert wc._read_clip(folder, clip) is None
        assert not wc._has_clip(folder, clip)
        (folder / f"{clip}.json").write_text(json.dumps(_record(clip, "x")))
        assert wc._read_clip(folder, clip) == wav
        assert wc._has_clip(folder, clip)


@given(
    st.dictionaries(
        clip_ids, st.integers(min_value=-40, max_value=40), min_size=1, max_size=8
    ),
    st.lists(clip_ids, max_size=3),
)
@settings(max_examples=15)
def test_expire_removes_old_and_unreadable_clips_and_stale_leftovers(days, junk):
    """Expiry removes clips older than the cutoff or without a readable time.

    Also removes old files with no JSON and keeps fresh ones. Promised by
    ``_expire`` and ``LEFTOVER_AGE``.
    """
    now = datetime(2026, 6, 1, tzinfo=UTC)
    cutoff = now - timedelta(days=30)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "panel"
        folder.mkdir()
        for clip, offset in days.items():
            stamp = (cutoff + timedelta(days=offset, seconds=1)).isoformat()
            record = _record(clip, stamp if offset != 0 else "not a time")
            (folder / f"{clip}.json").write_text(json.dumps(record))
            (folder / f"{clip}.wav").write_bytes(b"w")
        stale_names = [f".{c}.wav.partial" for c in junk]
        fresh = folder / "fresh.partial"
        fresh.write_bytes(b"x")
        for name in stale_names:
            path = folder / name
            path.write_bytes(b"x")
            old = (now - timedelta(hours=3)).timestamp()
            os.utime(path, (old, old))
        with patch.object(wc.dt_util, "utcnow", return_value=now):
            wc._expire(folder, cutoff)
        for clip, offset in days.items():
            assert wc._has_clip(folder, clip) is (offset > 0)
            assert (folder / f"{clip}.wav").exists() is (offset > 0)
        for name in stale_names:
            assert not (folder / name).exists()
        assert fresh.exists()


@given(clip_maps)
@settings(max_examples=15)
def test_zip_holds_each_clip_and_metadata_rows_in_order(clips):
    """The ZIP has each clip's audio and a CSV with one row per clip, oldest first.

    Promised by ``_zip`` and ``WakeClipDownloadView`` ("a ZIP with a metadata CSV").
    """
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        folder = root / "panel"
        _fill(folder, clips)
        lost = _order(clips)[0]
        (folder / f"{lost}.wav").unlink()
        clips = {c: v for c, v in clips.items() if c != lost}
        handle = wc._zip(root, folder)
        with handle, zipfile.ZipFile(handle) as archive:
            assert set(archive.namelist()) == {
                *(f"{c}.wav" for c in clips),
                "metadata.csv",
            }
            for clip, (_, wav) in clips.items():
                assert archive.read(f"{clip}.wav") == wav
            rows = list(csv.reader(io.StringIO(archive.read("metadata.csv").decode())))
        assert tuple(rows[0]) == wc._CSV_COLUMNS
        assert [row[0] for row in rows[1:]] == _order(clips)
        assert [p.name for p in root.iterdir()] == ["panel"]


@given(st.one_of(st.none(), st.integers(), st.text(max_size=5), st.floats()), st.data())
@settings(max_examples=60)
def test_list_schema_accepts_exactly_in_range_integers(value, data):
    """List offset and limit accept only in-range integers and default when absent.

    Promised by the ``voice.wake_clips.list`` schema in ``WAKE_CLIP_OPS``.
    """
    schema = wc.WAKE_CLIP_OPS["voice.wake_clips.list"]
    assert schema({}) == {"offset": 0, "limit": wc.MAX_LIST_PAGE}
    number = data.draw(
        st.sampled_from([-1, 0, wc.MAX_CLIPS_PER_PANEL, wc.MAX_CLIPS_PER_PANEL + 1])
        | st.integers(-5, wc.MAX_CLIPS_PER_PANEL + 5)
    )
    ok = 0 <= number <= wc.MAX_CLIPS_PER_PANEL
    if ok:
        assert schema({"offset": number})["offset"] == number
    else:
        try:
            schema({"offset": number})
        except vol.Invalid:
            pass
        else:
            raise AssertionError("out of range offset accepted")
    good = type(value) is int and 1 <= value <= wc.MAX_LIST_PAGE
    try:
        result = schema({"limit": value})
    except vol.Invalid:
        assert not good
    else:
        assert good
        assert result["limit"] == value


@given(st.text("0123456789abcdefABCDEF-g ", max_size=34))
@settings(max_examples=60)
def test_clip_id_schemas_accept_only_32_lowercase_hex(text):
    """Get and delete accept a clip name only when it is 32 lowercase hex digits.

    Promised by ``WAKE_CLIP_ID`` as used in the ``voice.wake_clips.get`` and
    ``voice.wake_clips.delete`` schemas.
    """
    valid = len(text) == 32 and all(c in "0123456789abcdef" for c in text)
    for op, args in (
        ("voice.wake_clips.get", {"clip": text}),
        ("voice.wake_clips.delete", {"clips": [text]}),
    ):
        try:
            wc.WAKE_CLIP_OPS[op](args)
        except vol.Invalid:
            assert not valid
        else:
            assert valid


def test_delete_schema_all_requires_true():
    """Delete-all is accepted only as ``all: true``; other values are refused.

    Promised by the ``voice.wake_clips.delete`` schema.
    """
    schema = wc.WAKE_CLIP_OPS["voice.wake_clips.delete"]
    assert schema({"all": True}) == {"all": True}
    for bad in (False, 0, "yes", None):
        try:
            schema({"all": bad})
        except vol.Invalid:
            continue
        raise AssertionError(bad)
