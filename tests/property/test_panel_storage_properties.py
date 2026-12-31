"""Properties of the panel storage samples and history in ``panel_storage.py``.

Covers ``parse_storage_usage`` (only our bounded counters survive), the
``StorageUsage.as_dict`` round trip, ``storage_timestamp``, the ordering and
comparison rules of ``PanelStorage.async_observe`` and ``StorageHistory.changes``,
and the save and reload round trip of ``PanelStorage`` against a plain fake
store and fake entries.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from types import SimpleNamespace

from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant.const import MAX_STATUS_INTEGER
from custom_components.panel_assistant.panel_storage import (
    _MAX_MEASURED_AT_MS,
    STORAGE_CATEGORIES,
    PanelStorage,
    StorageUsage,
    parse_storage_usage,
    storage_timestamp,
)

_COUNTER = st.one_of(
    st.integers(0, 10**12),
    st.sampled_from([0, 1, MAX_STATUS_INTEGER]),
)
_MAYBE_COUNTER = st.one_of(st.none(), _COUNTER)
_TIMESTAMP = st.one_of(
    st.integers(1, _MAX_MEASURED_AT_MS),
    st.sampled_from([1, 999, 1000, _MAX_MEASURED_AT_MS]),
)
# Values a panel could send in place of a counter, valid or not.
_JUNK = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-5, MAX_STATUS_INTEGER + 5),
    st.floats(allow_nan=True, allow_infinity=True),
    st.text(max_size=4),
    st.lists(st.integers(), max_size=2),
)
_CATEGORY_MAP = st.dictionaries(
    st.sampled_from([*STORAGE_CATEGORIES, "unknown"]),
    st.one_of(_COUNTER, _JUNK),
    max_size=12,
)
_DOCUMENTS = st.one_of(
    _JUNK,
    st.fixed_dictionaries(
        {
            "measured_at_ms": st.one_of(_TIMESTAMP, _TIMESTAMP, _JUNK),
            "available_bytes": st.one_of(_COUNTER, _JUNK),
            "total_bytes": st.one_of(_COUNTER, _JUNK),
            "categories": st.one_of(_CATEGORY_MAP, _CATEGORY_MAP, _JUNK),
        }
    ),
)


@st.composite
def _usages(draw, measured=None):
    """A valid usage: free space never above capacity, categories complete."""
    total = draw(_MAYBE_COUNTER)
    available = draw(_MAYBE_COUNTER)
    if total is not None and available is not None and available > total:
        available = total
    return StorageUsage(
        measured_at_ms=draw(_TIMESTAMP) if measured is None else measured,
        available_bytes=available,
        total_bytes=total,
        categories={key: draw(_MAYBE_COUNTER) for key in STORAGE_CATEGORIES},
        written_kbytes=draw(_MAYBE_COUNTER),
    )


def _all_counters(sample: StorageUsage):
    return [
        sample.available_bytes,
        sample.total_bytes,
        sample.written_kbytes,
        *sample.categories.values(),
    ]


@given(_DOCUMENTS)
def test_parse_keeps_only_bounded_counters(document):
    """Parsing yields None or a usage whose every field is inside its bounds.

    Promised by ``parse_storage_usage`` ("accept only our timestamp and byte
    counters") and ``_byte_count``: counters are integers in 0..MAX, booleans are
    not numbers, the time is a valid UTC calendar time, free space never exceeds
    capacity, and the categories are exactly the known ones.
    """
    result = parse_storage_usage(document)
    if result is None:
        return
    assert 0 < result.measured_at_ms <= _MAX_MEASURED_AT_MS
    assert tuple(result.categories) == STORAGE_CATEGORIES
    for value in _all_counters(result):
        assert value is None or (
            type(value) is int and 0 <= value <= MAX_STATUS_INTEGER
        )
    if result.available_bytes is not None and result.total_bytes is not None:
        assert result.available_bytes <= result.total_bytes


@given(_usages())
def test_usage_as_dict_round_trips_through_json(sample):
    """A valid usage survives as_dict, JSON and parse unchanged.

    Promised by ``StorageUsage.as_dict`` ("projection shared by storage") which
    ``PanelStorage._serialize`` writes and ``parse_storage_usage`` reads back.
    """
    stored = json.loads(json.dumps(sample.as_dict()))
    assert parse_storage_usage(stored) == sample


@given(_usages(), st.sampled_from(STORAGE_CATEGORIES), st.one_of(_JUNK, _COUNTER))
def test_unusable_category_becomes_unknown_without_hiding_others(
    sample, key, replacement
):
    """One bad category value becomes None and leaves the other counters alone.

    Promised by ``parse_storage_usage``: each category is read independently
    through ``_byte_count``.
    """
    document = sample.as_dict()
    document["categories"][key] = replacement
    parsed = parse_storage_usage(document)
    assert parsed is not None
    for other in STORAGE_CATEGORIES:
        if other != key:
            assert parsed.categories[other] == sample.categories[other]


@given(_JUNK)
def test_timestamp_renders_only_valid_epochs(value):
    """A rendered time is UTC ISO text of exactly the given milliseconds.

    Promised by ``storage_timestamp`` ("render an available epoch-millisecond
    observation time in UTC"): invalid input renders nothing.
    """
    rendered = storage_timestamp(value)
    valid = type(value) is int and 0 < value <= min(
        _MAX_MEASURED_AT_MS, MAX_STATUS_INTEGER
    )
    assert (rendered is not None) == valid


@given(_TIMESTAMP)
def test_timestamp_round_trips_to_epoch_milliseconds(epoch_ms):
    """Rendering an epoch time and reading it back gives the same milliseconds.

    Promised by ``storage_timestamp``: UTC, millisecond precision.
    """
    rendered = storage_timestamp(epoch_ms)
    assert rendered is not None
    parsed = datetime.fromisoformat(rendered)
    assert parsed.utcoffset().total_seconds() == 0
    seconds, millis = divmod(epoch_ms, 1000)
    assert int(parsed.timestamp()) == seconds
    assert parsed.microsecond == millis * 1000


class _FakeStore:
    def __init__(self, data=None):
        self.data = data
        self.saved = []

    async def async_load(self):
        return self.data

    def async_delay_save(self, producer, delay=0):
        self.saved.append(producer())

    async def async_save(self, data):
        self.saved.append(data)


def _storage(data=None) -> PanelStorage:
    storage = object.__new__(PanelStorage)
    storage._store = _FakeStore(data)
    storage._panels = {}
    storage._save_pending = False
    return storage


def _hass(*entries):
    return SimpleNamespace(
        config_entries=SimpleNamespace(async_entries=lambda domain: list(entries))
    )


def _ordered_samples(min_size=1, max_size=8):
    return st.lists(_usages(), min_size=min_size, max_size=max_size)


@given(_ordered_samples(), st.sampled_from([None, "id-a"]))
def test_observe_keeps_the_newest_measured_sample(samples, identity):
    """Whatever the arrival order, the latest is the newest measured sample.

    Promised by ``async_observe`` ("keep measured samples in timestamp order"):
    unmeasured samples and ones not newer than the latest are ignored, the first
    measured sample stays the baseline, and elapsed time is never negative.
    """
    storage = _storage()
    accepted = []
    for sample in samples:
        storage.async_observe("e", identity, sample)
        if sample.has_measurement and (
            not accepted or sample.measured_at_ms > accepted[-1].measured_at_ms
        ):
            accepted.append(sample)
    history = storage.get("e", identity)
    if not accepted:
        assert history is None
        return
    assert history.baseline == accepted[0]
    assert history.latest == accepted[-1]
    assert history.as_dict()["elapsed_ms"] >= 0


@given(_ordered_samples(2), st.text(min_size=1, max_size=3))
def test_history_is_private_to_one_installation(samples, other):
    """A history is returned only for the identity it was observed under.

    Promised by ``PanelStorage.get`` ("only for the same installation").
    """
    storage = _storage()
    for sample in samples:
        storage.async_observe("e", "mine", sample)
    if storage.get("e", "mine") is None:
        return
    assert (storage.get("e", other) is not None) == (other == "mine")


@given(
    st.lists(_usages(), min_size=1, max_size=6, unique_by=lambda s: s.measured_at_ms)
)
def test_category_changes_compare_against_own_earlier_start(samples):
    """A category change is latest minus that category's first measured value.

    Promised by ``StorageHistory.changes`` ("each latest value against its own
    earlier starting point"): None when the latest value is unknown or the start
    is the latest report itself, and no changes when baseline and latest share a
    time.
    """
    samples = sorted(samples, key=lambda s: s.measured_at_ms)
    storage = _storage()
    for sample in samples:
        storage.async_observe("e", "id", sample)
    history = storage.get("e", "id")
    if history is None:
        return
    changes = history.changes()
    if history.baseline.measured_at_ms == history.latest.measured_at_ms:
        assert changes == {}
        return
    measured = [s for s in samples if s.has_measurement]
    for key in STORAGE_CATEGORIES:
        starts = [s for s in measured if s.categories[key] is not None]
        latest_value = history.latest.categories[key]
        if latest_value is None or starts[0] is history.latest:
            assert changes[key] is None
        else:
            assert changes[key] == latest_value - starts[0].categories[key]


@settings(max_examples=30)
@given(_ordered_samples(1, 6), st.sampled_from([None, "id-a"]))
def test_saved_history_reloads_unchanged_for_the_same_installation(samples, identity):
    """What is saved, through JSON, reloads as the same history and comparison.

    Promised by ``PanelStorage._serialize`` and ``async_load`` ("keep bounded
    comparison history across Home Assistant restarts"): the same entry and
    identity gets the same observations and changes back; a changed identity
    gets nothing.
    """
    first = _storage()
    for sample in samples:
        first.async_observe("e", identity, sample)
    original = first.get("e", identity)
    if original is None:
        return
    data = json.loads(json.dumps(first._serialize()))
    entry = SimpleNamespace(entry_id="e", unique_id=identity)
    second = _storage(data)
    asyncio.run(second.async_load(_hass(entry)))
    restored = second.get("e", identity)
    assert restored is not None
    assert restored.baseline == original.baseline
    assert restored.latest == original.latest
    assert restored.changes() == original.changes()
    moved = _storage(data)
    moved_entry = SimpleNamespace(entry_id="e", unique_id="other-installation")
    asyncio.run(moved.async_load(_hass(moved_entry)))
    assert moved.get("e", "other-installation") is None
    removed = _storage(data)
    asyncio.run(removed.async_load(_hass()))
    assert removed.get("e", identity) is None


@given(_usages(), _usages(), st.sampled_from([None, "id-a"]))
def test_reload_drops_a_record_whose_baseline_is_newer_than_latest(
    first, second, identity
):
    """A saved record with baseline after latest is not trusted on reload.

    Promised by ``PanelStorage.async_load`` ("keep valid data for current
    entries"): history runs forward in time.
    """
    older, newer = sorted((first, second), key=lambda s: s.measured_at_ms)
    if newer.measured_at_ms == older.measured_at_ms:
        return
    record = {
        "identity": identity,
        "baseline": newer.as_dict(),
        "latest": older.as_dict(),
    }
    storage = _storage({"e": record})
    entry = SimpleNamespace(entry_id="e", unique_id=identity)
    asyncio.run(storage.async_load(_hass(entry)))
    assert storage.get("e", identity) is None


@given(_usages(), _COUNTER, _COUNTER)
def test_free_space_above_capacity_is_dropped_and_capacity_kept(sample, free, size):
    """Free space larger than capacity is unknown; capacity itself survives.

    Promised by ``parse_storage_usage``: a report whose available bytes exceed
    its total bytes cannot be trusted for the free count only.
    """
    document = sample.as_dict()
    document["available_bytes"] = free
    document["total_bytes"] = size
    parsed = parse_storage_usage(document)
    assert parsed is not None
    assert parsed.total_bytes == size
    assert parsed.available_bytes == (free if free <= size else None)
