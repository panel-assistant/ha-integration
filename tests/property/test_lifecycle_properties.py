"""Property tests for the Core lifecycle tracker (``lifecycle.py``).

Covers the restore filter in ``CoreLifecycle.async_load``, the projected
``snapshot``, the measurement rule in ``started``, the shutdown reason
chosen by ``_stop_reason`` and the count kept by ``entity_count``. Home
Assistant is replaced by small plain fakes; nothing touches disk or network.
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from statistics import median
from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.core import CoreState
from hypothesis import example, given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import lifecycle as lc

NOW = 1_800_000_000.0


class FakeStore:
    """Store stand-in that returns a preset payload and records saves."""

    raw: object = None

    def __init__(self, *_args, **_kwargs) -> None:
        self.saves = 0

    async def async_load(self):
        return FakeStore.raw

    def async_delay_save(self, *_args, **_kwargs) -> None:
        self.saves += 1


class FakeLoop:
    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def time(self) -> float:
        return self.t


def make(state=CoreState.running, count=0, data=None, raw=None, loop_t=1000.0):
    FakeStore.raw = raw
    hass = SimpleNamespace(
        state=state,
        loop=FakeLoop(loop_t),
        states=SimpleNamespace(async_entity_ids_count=lambda: count),
        data=data if data is not None else {},
    )
    with (
        patch.object(lc, "Store", FakeStore),
        patch.object(lc, "_async_subscribe_setup_waits"),
    ):
        return lc.CoreLifecycle(hass), hass


@contextmanager
def clock(now: float = NOW):
    with patch.object(
        lc.dt_util, "utcnow", lambda: SimpleNamespace(timestamp=lambda: now)
    ):
        yield


reasons = st.sampled_from(lc._REASONS)
anything = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-(10**12), 10**12),
    st.floats(allow_nan=True, allow_infinity=True),
    st.text(max_size=5),
    st.lists(st.integers(), max_size=3),
)
sample = st.fixed_dictionaries(
    {
        "duration_ms": st.integers(-10, 4_000_000),
        "at": st.floats(NOW - 40 * 86400, NOW + 1000),
    }
)
junk_sample = st.one_of(
    anything, st.dictionaries(st.sampled_from(["duration_ms", "at"]), anything)
)
sample_lists = st.lists(st.one_of(sample, junk_sample), max_size=14)


def is_valid_sample(item) -> bool:
    return (
        isinstance(item, dict)
        and type(item.get("duration_ms")) is int
        and 0 < item["duration_ms"] <= lc._MAX_DURATION_MS
        and type(item.get("at")) in (int, float)
        and 0 <= NOW - item["at"] <= lc._MAX_AGE
    )


@settings(max_examples=50)
@given(
    history=st.dictionaries(st.one_of(reasons, st.text(max_size=4)), sample_lists),
    pending=st.one_of(
        anything,
        st.fixed_dictionaries(
            {
                "reason": st.one_of(reasons, anything),
                "at": st.one_of(
                    st.floats(NOW - 4000, NOW + 50),
                    st.sampled_from([NOW - 3601, NOW - 3600, NOW - 10, NOW + 1]),
                ),
            }
        ),
    ),
    count=st.one_of(anything, st.sampled_from([0, 1, -1, 7])),
)
def test_load_keeps_only_plausible_state(history, pending, count) -> None:
    """Restore keeps only recent, bounded samples, a valid stamp, a positive count.

    Promised by ``CoreLifecycle.async_load`` ("Restore only plausible, recent
    measured samples and a shutdown stamp") and its ``_MAX_*`` limits.
    """
    raw = {"history": history, "pending": pending, "expected_entity_count": count}
    obj, _ = make(raw=raw)
    with clock():
        asyncio.run(obj.async_load())
    assert set(obj.history) <= set(lc._REASONS)
    for reason, kept in obj.history.items():
        assert len(kept) <= 8
        assert all(is_valid_sample(s) for s in kept)
        # Only the newest eight raw entries were eligible.
        assert kept == [s for s in history[reason][-8:] if is_valid_sample(s)]
    if obj.pending is not None:
        assert obj.pending["reason"] in lc._REASONS
        assert 0 <= NOW - obj.pending["at"] <= lc._MAX_DURATION_MS / 1000
        assert obj.reason == obj.pending["reason"]
        assert obj.started_at is not None
    else:
        assert obj.reason == "unknown"
        assert obj.started_at is None
    if obj.expected_entity_count is not None:
        assert type(obj.expected_entity_count) is int
        assert obj.expected_entity_count > 0
        assert obj.expected_entity_count == count
    assert obj.store.saves == 1 or not isinstance(raw, dict)


@settings(max_examples=50)
@given(
    valid=st.lists(
        st.fixed_dictionaries(
            {
                "duration_ms": st.integers(1, lc._MAX_DURATION_MS),
                "at": st.floats(NOW - lc._MAX_AGE, NOW),
            }
        ),
        min_size=9,
        max_size=14,
    ),
    reason=reasons,
)
def test_load_keeps_newest_eight_samples(valid, reason) -> None:
    """An over-long saved history is cut to its newest eight samples.

    Promised by ``CoreLifecycle.async_load`` (bounded history per reason).
    """
    obj, _ = make(raw={"history": {reason: valid}})
    with clock():
        asyncio.run(obj.async_load())
    assert obj.history[reason] == valid[-8:]


@settings(max_examples=50)
@given(
    kept=st.lists(
        st.fixed_dictionaries(
            {
                "duration_ms": st.integers(1, lc._MAX_DURATION_MS),
                "at": st.floats(NOW - lc._MAX_AGE, NOW),
            }
        ),
        max_size=8,
    ),
    reason=reasons,
)
def test_load_is_stable_on_its_own_output(kept, reason) -> None:
    """Valid saved history survives a restore unchanged (nothing plausible is lost).

    Promised by ``CoreLifecycle.async_load`` and the payload built by ``_save``.
    """
    obj, _ = make(raw={"history": {reason: kept}})
    with clock():
        asyncio.run(obj.async_load())
    assert obj.history[reason] == kept


@settings(max_examples=50)
@given(
    samples=st.lists(
        st.fixed_dictionaries(
            {
                "duration_ms": st.integers(1, lc._MAX_DURATION_MS),
                "at": st.floats(NOW - 40 * 86400, NOW),
            }
        ),
        max_size=8,
    ),
    reason=reasons,
    started=st.one_of(st.none(), st.floats(0, 5000)),
    loop_t=st.floats(1000, 9000),
)
def test_snapshot_projects_median_of_recent_samples(
    samples, reason, started, loop_t
) -> None:
    """Snapshot expected time is the median of in-age samples; elapsed is >= 0.

    Promised by ``CoreLifecycle.snapshot`` ("Project time at emission").
    """
    obj, _ = make(loop_t=loop_t)
    obj.reason = reason
    obj.history[reason] = samples
    obj.started_at = started
    with clock():
        snap = obj.snapshot()
    recent = [s["duration_ms"] for s in samples if 0 <= NOW - s["at"] <= lc._MAX_AGE]
    assert snap["reason"] == reason
    if recent:
        assert snap["expected_ms"] == int(median(recent))
        assert min(recent) <= snap["expected_ms"] <= max(recent)
    else:
        assert snap["expected_ms"] is None
    if started is None:
        assert snap["elapsed_ms"] is None
    else:
        assert snap["elapsed_ms"] >= 0
        assert snap["elapsed_ms"] == max(0, int((loop_t - started) * 1000))


@settings(max_examples=50)
@given(
    prior=st.lists(
        st.fixed_dictionaries(
            {"duration_ms": st.integers(1, 1000), "at": st.floats(NOW - 1000, NOW)}
        ),
        max_size=8,
    ),
    wall_s=st.integers(-5, 4000),
    drift_s=st.integers(-10, 10),
    reason=reasons,
)
def test_started_records_only_consistent_bounded_measurements(
    prior, wall_s, drift_s, reason
) -> None:
    """STARTED adds a sample only when wall and monotonic clocks agree within 5 s.

    Promised by ``CoreLifecycle.started`` ("Measure shutdown-to-STARTED once");
    history stays capped at eight and the pending stamp is always cleared.
    """
    wall_ms, drift_ms = wall_s * 1000, drift_s * 1000
    obj, _ = make(loop_t=100.0)
    obj.reason = reason
    obj.history[reason] = list(prior)
    obj.pending = {"reason": reason, "at": NOW - wall_ms / 1000}
    obj.started_at = 100.0 - (wall_ms + drift_ms) / 1000
    obj.phase = "shutting_down"
    broadcasts = []
    obj._broadcast = lambda: broadcasts.append(1)
    with clock():
        obj.started(None)
    monotonic = wall_ms + drift_ms
    assert obj.pending is None
    assert obj.phase == "ready"
    assert broadcasts == [1]
    kept = obj.history[reason]
    assert len(kept) <= 8
    if 0 < wall_ms <= lc._MAX_DURATION_MS and abs(wall_ms - monotonic) <= 5000:
        assert kept[-1] == {"duration_ms": wall_ms, "at": NOW}
        assert kept[:-1] == prior[-7:]
    else:
        assert kept == prior


@settings(max_examples=50)
@given(
    count=st.integers(0, 5000),
    expected=st.one_of(st.none(), st.integers(1, 5000)),
    running=st.booleans(),
)
def test_entity_count_keeps_last_running_count(count, expected, running) -> None:
    """The count changes only for a running Core with entities; else it stays.

    Promised by ``CoreLifecycle.entity_count`` ("Keep the last running count
    while Core's states are still filling").
    """
    state = CoreState.running if running else CoreState.starting
    obj, _ = make(state=state, count=count)
    obj.expected_entity_count = expected
    result = obj.entity_count()
    assert result == obj.expected_entity_count
    if running and count > 0:
        assert result == count
    else:
        assert result == expected


job = st.builds(
    lambda name, done: SimpleNamespace(name=name, done=done),
    st.sampled_from(
        ["home_assistant_core_update", "home_assistant_core_restart", "other"]
    ),
    st.one_of(st.booleans(), st.none()),
)


@settings(max_examples=50)
@example(
    jobs=[
        SimpleNamespace(name="home_assistant_core_restart", done=False),
        SimpleNamespace(name="home_assistant_core_update", done=False),
    ],
    ok=True,
)
@given(jobs=st.lists(job, max_size=6), ok=st.one_of(st.booleans(), st.none()))
def test_stop_reason_is_known_and_prefers_core_update(jobs, ok) -> None:
    """The stop reason is always a known one; an unconfirmed cache means unknown.

    Promised by ``CoreLifecycle._stop_reason`` (reads only the cached Supervisor
    jobs) and the module's reason list.
    """
    coordinator = SimpleNamespace(last_update_success=ok, current_jobs=jobs)
    obj, _ = make(data={"hassio_jobs_coordinator": coordinator})
    reason = obj._stop_reason()
    assert reason in lc._REASONS
    active = {j.name for j in jobs if j.done is False}
    if ok is not True:
        assert reason == "unknown"
    elif "home_assistant_core_update" in active:
        assert reason == "core_update"
    elif "home_assistant_core_restart" in active:
        assert reason == "restart"
    else:
        assert reason == "unknown"


@settings(max_examples=50)
@given(count=st.integers(-3, 3), reason=reasons, age=st.integers(-100, 7200))
def test_load_restores_count_and_stamp_only_within_bounds(count, reason, age) -> None:
    """A count is restored only when positive; a stamp only when 0 to 1 hour old.

    Promised by ``CoreLifecycle.async_load`` (plausible, recent state only).
    """
    pending = {"reason": reason, "at": NOW - age}
    obj, _ = make(raw={"expected_entity_count": count, "pending": pending})
    with clock():
        asyncio.run(obj.async_load())
    assert obj.expected_entity_count == (count if count > 0 else None)
    if 0 <= age <= lc._MAX_DURATION_MS / 1000:
        assert obj.pending == pending
        assert obj.reason == reason
    else:
        assert obj.pending is None
