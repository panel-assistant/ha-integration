"""Properties of the pure parts of ``panel_backup.py``.

Covers ``verify_panel_backup`` (what counts as a usable panel archive),
``_split``, ``retained_snapshot_ids`` (the retention tiers),
``PanelBackupSnapshot`` record round trips, the reclaim dispatch helpers and
the object file writer and reader.
"""

from __future__ import annotations

import json
import stat
import tempfile
import zlib
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant.panel_backup import (
    TRIGGER_BEFORE_UPDATE,
    PanelBackupSnapshot,
    _clear_reclaim_dispatch,
    _mark_removed,
    _read_object,
    _reclaim_dispatches,
    _split,
    _write_object,
    retained_snapshot_ids,
)
from custom_components.panel_assistant.panel_backup_archive import (
    PanelBackupInvalidError,
    verify_panel_backup,
)

_NOW = datetime(2026, 6, 15, 12, 0, 0, tzinfo=UTC)
_NAMES = st.text("abcdefgh", min_size=1, max_size=6).map(lambda s: f"{s}.bin")
_BLOBS = st.binary(max_size=40)


def _zip(entries: list[tuple[str, bytes]]) -> bytes:
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        for name, data in entries:
            archive.writestr(name, data)
    return buffer.getvalue()


@st.composite
def _valid_archives(draw):
    manifest = {"schema": draw(st.integers(1, 9))}
    if draw(st.booleans()):
        manifest["state"] = draw(
            st.dictionaries(
                st.text("abc", min_size=1).filter(lambda k: k != "error"),
                st.integers(),
                max_size=3,
            )
        )
    names = draw(st.lists(_NAMES, max_size=8, unique=True))
    entries = [("manifest.json", json.dumps(manifest).encode())]
    entries += [(n, draw(_BLOBS)) for n in names]
    return entries


@given(_valid_archives())
def test_verify_accepts_wellformed_archive_and_reports_count_and_digest(entries):
    """A manifest plus at most eight payloads verifies; it reports the entry
    count and the SHA-256 of the bytes (verify_panel_backup)."""
    data = _zip(entries)
    assert verify_panel_backup(data) == (len(entries), sha256(data).hexdigest())


@given(_valid_archives(), st.sampled_from(["extra", "no_manifest", "error", "list"]))
def test_verify_refuses_archives_outside_the_contract(entries, flaw):
    """Over nine entries, no manifest, a failed app-state read or a non-object
    manifest are all refused (verify_panel_backup, _MAX_ARCHIVE_ENTRIES)."""
    payloads = entries[1:]
    if flaw == "extra":
        entries = [*entries, *((f"x{i}.bin", b"1") for i in range(9))]
    elif flaw == "no_manifest":
        entries = [*payloads, ("zz.bin", b"1")]
    elif flaw == "error":
        bad = b'{"state": {"error": "read failed"}}'
        entries = [("manifest.json", bad), *payloads]
    else:
        entries = [("manifest.json", b"[1, 2]"), *payloads]
    with pytest.raises(PanelBackupInvalidError):
        verify_panel_backup(_zip(entries))


@given(_valid_archives())
def test_verify_refuses_duplicate_entry_names(entries):
    """An archive repeating an entry name is refused (verify_panel_backup)."""
    entries = [*entries, entries[-1]]
    with pytest.warns(UserWarning, match="Duplicate name"):
        data = _zip(entries)
    with pytest.raises(PanelBackupInvalidError):
        verify_panel_backup(data)


@given(st.binary(min_size=8, max_size=40), st.integers(0, 7))
def test_verify_refuses_corrupted_payload(blob, offset):
    """A payload whose bytes no longer match the archive checksum is refused
    (verify_panel_backup: 'Every check here is on the bytes about to be kept')."""
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("manifest.json", b'{"schema": 1}')
        archive.writestr("a.bin", blob)
    data = bytearray(buffer.getvalue())
    start = bytes(data).index(blob)
    data[start + offset] ^= 0xFF
    with pytest.raises(PanelBackupInvalidError):
        verify_panel_backup(bytes(data))


@given(_valid_archives(), st.integers(1, 30))
def test_verify_refuses_truncated_archives(entries, cut):
    """Truncated bytes never verify (verify_panel_backup: 'a copy can ...
    truncate')."""
    data = _zip(entries)
    with pytest.raises(PanelBackupInvalidError):
        verify_panel_backup(data[: max(0, len(data) - cut)])


@given(_valid_archives())
def test_split_returns_entries_in_archive_order(entries):
    """_split returns every entry in archive order with its bytes."""
    split, schema, _profile = _split(_zip(entries))
    assert split == entries
    assert schema == json.loads(entries[0][1])["schema"]


@given(st.binary(max_size=60))
def test_split_refuses_what_verify_refuses(data):
    """_split verifies first: bytes that fail verification raise the same
    error (_split docstring: 'verified')."""
    try:
        verify_panel_backup(data)
    except PanelBackupInvalidError:
        with pytest.raises(PanelBackupInvalidError):
            _split(data)


_TRIGGERS = st.sampled_from(
    [TRIGGER_BEFORE_UPDATE, TRIGGER_BEFORE_UPDATE, "scheduled", "manual", "change"]
)


_DAY = 86400
_AGES = st.one_of(
    st.integers(0, 800 * _DAY),
    st.integers(0, 40 * _DAY),
    st.sampled_from([7 * _DAY, 30 * _DAY, 182 * _DAY, 365 * _DAY]).flatmap(
        lambda edge: st.integers(-3 * 3600, 3 * 3600).map(lambda d: max(0, edge + d))
    ),
)


@st.composite
def _snapshot_sets(draw):
    seconds = draw(st.lists(_AGES, max_size=30, unique=True))
    return [
        {
            "id": f"s{i}",
            "taken_at": (_NOW - timedelta(seconds=s))
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z"),
            "trigger": draw(_TRIGGERS),
        }
        for i, s in enumerate(seconds)
    ]


@given(_snapshot_sets())
def test_retention_keeps_newest_recent_and_five_update_points(snaps):
    """The newest snapshot, everything under a week old and the newest five
    before-update snapshots are always kept; only known ids are returned
    (retained_snapshot_ids, retention tier comment)."""
    kept = retained_snapshot_ids(snaps, _NOW)
    if not snaps:
        assert kept == set()
        return
    by_time = sorted(snaps, key=lambda r: r["taken_at"], reverse=True)
    assert kept <= {r["id"] for r in snaps}
    assert by_time[0]["id"] in kept
    for r in snaps:
        if _NOW - datetime.fromisoformat(
            r["taken_at"].replace("Z", "+00:00")
        ) < timedelta(days=7):
            assert r["id"] in kept
    updates = [r for r in by_time if r["trigger"] == TRIGGER_BEFORE_UPDATE]
    assert {r["id"] for r in updates[:5]} <= kept


@given(_snapshot_sets(), st.randoms(use_true_random=False))
def test_retention_ignores_input_order_and_drops_old_duplicates(snaps, rnd):
    """Age decides, not list order; and each calendar day inside the 30-day
    tier keeps its newest snapshot (retained_snapshot_ids)."""
    shuffled = list(snaps)
    rnd.shuffle(shuffled)
    kept = retained_snapshot_ids(snaps, _NOW)
    assert retained_snapshot_ids(shuffled, _NOW) == kept
    days: dict = {}
    for r in snaps:
        at = datetime.fromisoformat(r["taken_at"].replace("Z", "+00:00"))
        if _NOW - at < timedelta(days=30):
            days.setdefault(at.date(), []).append((at, r["id"]))
    for group in days.values():
        assert max(group)[1] in kept


@given(_snapshot_sets())
def test_retention_keeps_nothing_unexplained(snaps):
    """Every kept snapshot is the newest, under a week old, the newest older
    than a week in a day, week or month bucket, or one of the newest five
    before-update snapshots; anything else is dropped (retained_snapshot_ids,
    retention tier comment)."""
    kept = retained_snapshot_ids(snaps, _NOW)
    at = {
        r["id"]: datetime.fromisoformat(r["taken_at"].replace("Z", "+00:00"))
        for r in snaps
    }
    order = sorted(snaps, key=lambda r: at[r["id"]], reverse=True)
    explained = {r["id"] for r in order[:1]}
    explained |= {r["id"] for r in snaps if _NOW - at[r["id"]] < timedelta(days=7)}
    base = set(explained)
    old_updates = [r["id"] for r in order if r["trigger"] == TRIGGER_BEFORE_UPDATE]
    explained |= set(old_updates[:5])
    newest_of: dict = {}
    for r in order:
        age = _NOW - at[r["id"]]
        d = at[r["id"]]
        if age < timedelta(days=7):
            continue  # already kept whole; the tiers start after the first week
        for limit, key in (
            (timedelta(days=30), ("d", d.date())),
            (timedelta(weeks=26), ("w", tuple(d.isocalendar())[:2])),
            (timedelta(days=365), ("m", d.year, d.month)),
        ):
            if age < limit:
                newest_of.setdefault(key, r["id"])
    base |= set(newest_of.values())
    explained |= set(newest_of.values())
    assert kept <= explained
    # Only the five newest before-update points are protected, not all of them.
    for rid in old_updates[5:]:
        assert (rid in kept) == (rid in base)


@given(
    st.text(min_size=1, max_size=5),
    st.one_of(st.none(), st.integers(0, 2**20)),
    st.integers(0, 2**30),
    st.lists(
        st.dictionaries(st.text("ab", min_size=1), st.integers(), max_size=2),
        max_size=3,
    ),
    st.one_of(st.none(), st.integers(1, 5)),
    st.one_of(st.none(), st.text(max_size=4)),
)
def test_snapshot_record_round_trip(sid, version, size, entries, schema, profile):
    """from_record(as_record(s)) == s: the stored record keeps every field
    (PanelBackupSnapshot.from_record / as_record)."""
    snap = PanelBackupSnapshot(
        id=sid,
        taken_at="2026-01-01T00:00:00Z",
        trigger="manual",
        version_code=version,
        archive_size=size,
        archive_sha256="ab" * 32,
        entries=tuple(entries),
        new_bytes=size // 2,
        new_entries=["a", "b"],
        schema=schema,
        fingerprint=profile,
        profile=profile,
    )
    assert PanelBackupSnapshot.from_record(snap.as_record()) == snap


_GENERATIONS = st.text("abc", min_size=1, max_size=3)
_DISPATCHED = st.dictionaries(
    _GENERATIONS,
    st.tuples(st.one_of(st.none(), st.sampled_from(["g1", "g2"])), st.integers(1, 4)),
    max_size=4,
)


@given(_DISPATCHED, _GENERATIONS, st.one_of(st.none(), st.sampled_from(["g1", "g2"])))
def test_clear_dispatch_refusal_leaves_panel_unchanged(dispatched, generation, group):
    """A clear that returns False changes nothing; one that returns True
    lowers the count or removes the generation (_clear_reclaim_dispatch)."""
    panel = {"reclaim_dispatched": dict(dispatched)}
    before = _reclaim_dispatches(panel)
    result = _clear_reclaim_dispatch(panel, generation, group)
    after = _reclaim_dispatches(panel)
    owner = before.get(generation)
    assert result == (owner is not None and (group is None or group == owner[0]))
    if not result:
        assert after == before
        assert panel["reclaim_dispatched"] == dispatched
    else:
        assert generation in before
        if generation in after:
            assert after[generation][1] == before[generation][1] - 1
        else:
            assert group is None or before[generation][1] == 1


@given(
    st.lists(_GENERATIONS, unique=True, max_size=4),
    st.sets(_GENERATIONS, max_size=4),
    st.text("12", min_size=1),
)
def test_mark_removed_keeps_only_dispatched_reclaims_and_first_mark(ids, sent, stamp):
    """Removing a panel keeps only reclaims that might already have been sent,
    drops holds and discovery, and a second mark keeps the first time
    (_mark_removed comments)."""
    panel = {
        "reclaim": [{"artifact": {"id": i}} for i in ids],
        "reclaim_dispatched": {g: (None, 1) for g in sent},
        "reclaim_holds": {"x": 1},
        "reclaim_attention": True,
        "reclaim_discovery": 1,
    }
    _mark_removed(panel, "first" + stamp)
    assert {p["artifact"]["id"] for p in panel.get("reclaim", [])} == set(ids) & sent
    for key in ("reclaim_holds", "reclaim_attention", "reclaim_discovery"):
        assert key not in panel
    _mark_removed(panel, "later")
    assert panel["removed_at"] == "first" + stamp


@settings(max_examples=25)
@given(st.binary(max_size=200))
def test_object_write_read_round_trip_owner_only(payload):
    """_write_object stores the bytes owner-only and _read_object returns the
    decompressed payload; garbage is reported as invalid."""
    compressed = zlib.compress(payload)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "backups" / "objects" / "ab" / "obj"
        assert _write_object(path, compressed) == len(compressed)
        assert _read_object(path) == payload
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert not path.with_name(".obj.partial").exists()
        path.write_bytes(b"\x00not zlib" + payload)
        with pytest.raises(PanelBackupInvalidError):
            _read_object(path)


@given(st.integers(366 * _DAY, 3000 * _DAY), st.integers(0, 5))
def test_retention_always_keeps_the_newest_even_when_ancient(age, extra):
    """The newest snapshot is kept however old it is, and an empty set keeps
    nothing (retained_snapshot_ids: 'always the newest')."""
    snaps = [
        {
            "id": f"s{i}",
            "taken_at": (_NOW - timedelta(seconds=age + i * _DAY)).isoformat(),
            "trigger": "manual",
        }
        for i in range(extra + 1)
    ]
    assert "s0" in retained_snapshot_ids(snaps, _NOW)
    assert retained_snapshot_ids([], _NOW) == set()
