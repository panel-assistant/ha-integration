"""Property tests for the pure helpers in ``panel_assistant.entity_filter_evidence``.

Covers the raw-evidence record: the self-counting byte field, bounded updates,
validation of stored records and retention-based expiry. Everything here runs
without Home Assistant state.
"""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant.entity_filter_evidence import (
    _MAX_COUNTER,
    RAW_RETENTION_DAYS,
    _expire_raw,
    _json_bytes,
    _raw_bytes,
    _raw_update,
    _valid_raw,
)

NOW = datetime(2026, 6, 15, 12, 0, 0, tzinfo=UTC)
REASONS = ["unknown", "denied", "client", "capacity"]

names = st.text(
    "abcdefghijklmnopqrstuvwxyz0123456789_", min_size=1, max_size=12
).filter(lambda s: not s.startswith("_") and not s.endswith("_") and "__" not in s)
entity_ids = st.builds(
    lambda d, n: f"{d}.{n}",
    st.sampled_from(["light", "sensor", "switch", "binary_sensor"]),
    names,
)
provenance = st.fixed_dictionaries(
    {"context_status": st.sampled_from(["current", "stale_context"])},
    optional={"source": st.text(max_size=20)},
)
# The caller de-duplicates ids before building entries.
entries = st.lists(
    st.tuples(entity_ids, st.booleans()), max_size=30, unique_by=lambda e: e[0]
)
drops = st.fixed_dictionaries(
    {r: st.integers(0, 10**6) for r in ["client", "unknown", "denied"]}
)
offsets = st.integers(0, 3 * 24 * 3600)


def stamp(seconds_ago: int) -> str:
    return (NOW - timedelta(seconds=seconds_ago)).isoformat()


@st.composite
def raw_records(draw):
    """A well-formed stored record, built through the module's own writer."""
    rows = draw(entries)
    raw, _ = _raw_update(
        None,
        rows,
        draw(provenance),
        draw(drops),
        stamp(draw(offsets)),
        4096,
        4_194_304,
    )
    return raw


@given(
    st.dictionaries(
        st.text(max_size=8), st.one_of(st.text(max_size=30), st.integers())
    ),
    st.integers(0, 10**7),
)
def test_raw_bytes_counts_its_own_serialisation(body, start):
    """The ``bytes`` field equals the compact JSON size of the record containing it.

    Promised by ``_raw_bytes`` (the size field counts itself) and checked by
    ``_valid_raw``.
    """
    raw = {**body, "bytes": start}
    size = _raw_bytes(raw)
    assert raw["bytes"] == size == _json_bytes(raw)
    again = copy.deepcopy(raw)
    assert _raw_bytes(again) == size
    assert again == raw


@given(
    entries,
    provenance,
    drops,
    offsets,
    st.integers(0, 40),
    st.integers(200, 6000),
)
def test_update_from_empty_is_bounded_and_valid(
    rows, prov, dr, ago, id_limit, byte_limit
):
    """A fresh update never exceeds its limits and stays acceptable to the validator.

    Promised by ``_raw_update`` (bounded diagnostic changes; accepted ids are
    returned) and the ``_valid_raw`` restore check that reads what it wrote.
    """
    raw, accepted = _raw_update(None, rows, prov, dr, stamp(ago), id_limit, byte_limit)
    assert len(raw["ids"]) <= id_limit
    assert set(accepted) <= {entity_id for entity_id, _ in rows}
    assert set(accepted) == set(raw["ids"])
    assert len(accepted) == len(set(accepted))
    if accepted:
        assert raw["bytes"] <= byte_limit
    assert raw["bytes"] == _json_bytes(raw)
    assert _valid_raw(raw)
    flags = dict(rows)
    for entity_id in accepted:
        assert raw["ids"][entity_id]["missing"] is flags[entity_id]


@given(raw_records(), entries, provenance, drops, st.integers(0, 3600))
def test_update_leaves_previous_untouched_and_counters_grow(prev, rows, prov, dr, ago):
    """Updating copies the previous record and only ever adds to the drop counters.

    Promised by ``_raw_update`` (deep copies ``previous``; counters accumulate
    and are capped at the counter maximum).
    """
    before = copy.deepcopy(prev)
    raw, _ = _raw_update(prev, rows, prov, dr, NOW.isoformat(), 4096, 4_194_304)
    assert prev == before
    for reason in REASONS:
        assert 0 <= raw["dropped"].get(reason, 0) <= _MAX_COUNTER
        assert raw["dropped"].get(reason, 0) >= min(
            _MAX_COUNTER, before["dropped"].get(reason, 0) + dr.get(reason, 0)
        )
    assert raw["last_activity"] == NOW.isoformat()
    assert _valid_raw(raw)


@given(raw_records(), st.sampled_from(REASONS), st.integers(0, 10**6))
def test_drop_counters_saturate(prev, reason, extra):
    """A drop counter saturates at the counter maximum rather than overflowing.

    Promised by ``_raw_update`` (``min(_MAX_COUNTER, ...)`` on every counter).
    """
    prev["dropped"][reason] = _MAX_COUNTER - 1
    _raw_bytes(prev)
    raw, _ = _raw_update(prev, [], {}, {reason: extra + 5}, NOW.isoformat(), 10, 10**6)
    assert raw["dropped"][reason] == _MAX_COUNTER
    assert _valid_raw(raw)


_DAY = 24 * 3600
# Mostly near the retention boundary, where an off-by-one would show.
idle_times = st.one_of(
    st.integers(0, 40 * _DAY),
    st.integers(RAW_RETENTION_DAYS * _DAY - 4 * _DAY, RAW_RETENTION_DAYS * _DAY + _DAY),
)


@given(raw_records(), idle_times)
def test_expire_drops_only_stale_rows_and_stays_valid(raw, idle):
    """Expiry keeps exactly the rows seen inside the retention window.

    Promised by ``_expire_raw`` (raw evidence older than the retention period
    expires, a stale record disappears whole) and by the retention constant.
    """
    now = NOW + timedelta(seconds=idle)
    cutoff = now - timedelta(days=RAW_RETENTION_DAYS)
    out = _expire_raw(raw, now)
    if datetime.fromisoformat(raw["last_activity"]) <= cutoff:
        assert out is None
        return
    assert out is not None
    expected = {
        k
        for k, row in raw["ids"].items()
        if datetime.fromisoformat(row["last_seen"]) > cutoff
    }
    assert set(out["ids"]) == expected
    assert out["dropped"] == raw["dropped"]
    assert out["last_activity"] == raw["last_activity"]
    assert _valid_raw(out)
    assert _expire_raw(out, now) == out


@settings(max_examples=60)
@given(raw_records(), st.data())
def test_valid_raw_rejects_a_stale_byte_count(raw, data):
    """A record whose byte count does not match its serialisation is refused.

    Promised by ``_valid_raw`` (the stored ``bytes`` must equal the JSON size).
    """
    wrong = data.draw(st.integers(0, 4_194_304).filter(lambda n: n != raw["bytes"]))
    raw["bytes"] = wrong
    assert not _valid_raw(raw)


@given(raw_records(), idle_times)
def test_update_prunes_rows_outside_retention(prev, idle):
    """An update discards rows last seen outside the retention window.

    Promised by ``_raw_update`` (retention of ``RAW_RETENTION_DAYS`` applied to
    the previous record's rows before new ones are admitted).
    """
    now = NOW + timedelta(seconds=idle)
    cutoff = now - timedelta(days=RAW_RETENTION_DAYS)
    raw, accepted = _raw_update(prev, [], {}, {}, now.isoformat(), 4096, 4_194_304)
    assert accepted == []
    assert set(raw["ids"]) == {
        k
        for k, row in prev["ids"].items()
        if datetime.fromisoformat(row["last_seen"]) > cutoff
    }
    assert _valid_raw(raw)
