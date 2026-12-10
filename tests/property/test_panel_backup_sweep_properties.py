"""Properties of the daily panel backup sweep in ``panel_backup_sweep.py``.

Covers ``next_sweep_time`` (when the sweep runs), ``async_sweep_panel_backups``
(one panel's failure never stops the others, an unchanged panel is not backed
up again) and ``PanelBackupChangeWatch.observe`` (a new fingerprint must be seen
twice, change backups are spaced) against plain fake stores.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from hypothesis import example, given
from hypothesis import strategies as st

from custom_components.panel_assistant import panel_backup_sweep as sweep
from custom_components.panel_assistant.panel_backup import (
    TRIGGER_CHANGE,
    TRIGGER_SCHEDULED,
)

_ZONES = st.sampled_from(
    [
        "UTC",
        "Europe/London",
        "America/New_York",
        "Asia/Kolkata",
        "Australia/Sydney",
        "Pacific/Auckland",
    ]
)
_NOW = st.datetimes(
    min_value=datetime(2024, 1, 1),
    max_value=datetime(2030, 1, 1),
    timezones=st.just(UTC),
)
_OFFSET = st.timedeltas(min_value=timedelta(days=-3), max_value=timedelta(days=30))
_FP = st.sampled_from(["a", "b", "c", "d"])


@given(now=_NOW, offset=_OFFSET, zone=_ZONES)
def test_sweep_always_lies_in_the_future(now, offset, zone):
    """The next sweep is strictly after now (module docstring, next_sweep_time)."""
    assert sweep.next_sweep_time(now, now + offset, zone) > now
    assert sweep.next_sweep_time(now, None, zone) > now


@given(
    now=_NOW,
    ahead=st.timedeltas(min_value=timedelta(seconds=1), max_value=timedelta(days=30)),
    zone=_ZONES,
)
def test_sweep_runs_lead_before_the_scheduled_backup(now, ahead, zone):
    """A future backup is swept SWEEP_LEAD earlier, never in the past.

    Promised by the module docstring: the sweep runs SWEEP_LEAD before the
    next scheduled automatic backup.
    """
    backup = now + ahead
    got = sweep.next_sweep_time(now, backup, zone)
    assert got == max(backup - sweep.SWEEP_LEAD, now + timedelta(seconds=1))
    if ahead >= sweep.SWEEP_LEAD + timedelta(seconds=1):
        assert backup - got == sweep.SWEEP_LEAD


@example(now=datetime(2026, 6, 1, 4, 0, tzinfo=UTC), zone="UTC")
@example(now=datetime(2026, 6, 1, 3, 0, tzinfo=UTC), zone="Europe/London")
@given(now=_NOW, zone=_ZONES)
def test_fallback_is_next_local_fallback_hour(now, zone):
    """With no backup scheduled the sweep runs at FALLBACK_HOUR local time.

    Promised by the module docstring; it is the next such moment, within a day
    (and DST shift), and keeps the caller's timezone.
    """
    got = sweep.next_sweep_time(now, None, zone)
    local = got.astimezone(ZoneInfo(zone))
    assert (local.hour, local.minute, local.second) == (sweep.FALLBACK_HOUR, 0, 0)
    assert got.tzinfo == now.tzinfo
    assert now < got <= now + timedelta(hours=25)


@given(
    now=_NOW,
    behind=st.timedeltas(min_value=timedelta(0), max_value=timedelta(days=5)),
    zone=_ZONES,
)
def test_past_backup_is_treated_as_unscheduled(now, behind, zone):
    """A backup time that is not in the future falls back to the daily hour.

    Promised by next_sweep_time: only a next_backup later than now is used.
    """
    assert sweep.next_sweep_time(now, now - behind, zone) == sweep.next_sweep_time(
        now, None, zone
    )


# --- async_sweep_panel_backups -------------------------------------------------


class _Store:
    def __init__(self, newest):
        self.newest = newest  # entry_id -> fingerprint of the newest snapshot
        self.added = []
        self.notes = []
        self.pruned = 0

    def snapshots(self, entry_id):
        fp = self.newest.get(entry_id)
        return [] if fp is None else [SimpleNamespace(id="s", fingerprint=fp)]

    async def async_add(self, entry_id, data, **kwargs):
        self.added.append((entry_id, data, kwargs))

    async def async_note(self, entry_id, kind, detail):
        self.notes.append((entry_id, kind))

    async def async_prune(self):
        self.pruned += 1


def _target(entry_id, fingerprint, fail, calls):
    async def backup():
        calls.append(entry_id)
        if fail:
            raise RuntimeError("boom")
        return b"data", "new"

    return sweep._Target(entry_id, backup, 7, fingerprint, None)


def _run_sweep(store, targets):
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_loaded_entries=lambda _d: [])
    )
    with (
        patch.object(sweep, "async_get_panel_backups", return_value=store),
        patch.object(sweep, "_sweep_targets", return_value=targets),
    ):
        asyncio.run(sweep.async_sweep_panel_backups(hass))


_PANEL = st.tuples(
    st.one_of(st.none(), _FP),  # panel-reported fingerprint
    st.one_of(st.none(), _FP),  # newest stored fingerprint
    st.booleans(),  # backup fails
)


@given(panels=st.lists(_PANEL, max_size=6))
def test_sweep_isolates_failures_and_skips_unchanged(panels):
    """Every panel is handled on its own; unchanged ones are not backed up.

    Promised by async_sweep_panel_backups ("one panel's failure never stops the
    sweep") and the module docstring (an identical archive adds nothing).
    """
    calls = []
    targets = []
    newest = {}
    for i, (fp, stored, fail) in enumerate(panels):
        eid = f"e{i}"
        targets.append(_target(eid, fp, fail, calls))
        if stored is not None:
            newest[eid] = stored
    store = _Store(newest)
    _run_sweep(store, targets)

    for i, (fp, stored, fail) in enumerate(panels):
        eid = f"e{i}"
        unchanged = fp is not None and fp == stored
        assert (eid in calls) == (not unchanged)
        added = [a for a in store.added if a[0] == eid]
        notes = [n[1] for n in store.notes if n[0] == eid]
        if unchanged:
            assert not added and notes == ["unchanged"]
        elif fail:
            assert not added and notes == ["failed"]
        else:
            assert len(added) == 1 and not notes
            assert added[0][2]["trigger"] == TRIGGER_SCHEDULED
    assert store.pruned == 1


# --- PanelBackupChangeWatch ----------------------------------------------------

_NOW_FIXED = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


class _Hass:
    def __init__(self):
        self.tasks = 0

    def async_create_background_task(self, coro, name):
        self.tasks += 1
        coro.close()


class _WatchStore:
    def __init__(self, snapshots):
        self._snapshots = snapshots

    def snapshots(self, _entry_id):
        return self._snapshots


def _snap(fingerprint, trigger, age):
    return SimpleNamespace(
        fingerprint=fingerprint,
        trigger=trigger,
        taken_at=(_NOW_FIXED - age).isoformat(),
    )


def _watch(snapshots):
    hass = _Hass()
    watch = sweep.PanelBackupChangeWatch(hass, "e", None, lambda: None)
    patches = (
        patch.object(
            sweep, "async_get_panel_backups", return_value=_WatchStore(snapshots)
        ),
        patch.object(sweep.dt_util, "utcnow", return_value=_NOW_FIXED),
    )
    return hass, watch, patches


@given(
    fps=st.lists(st.one_of(st.none(), _FP), max_size=8),
    stored=st.one_of(st.none(), _FP),
)
def test_change_backup_needs_two_consecutive_reads(fps, stored):
    """A backup starts only when one new fingerprint was read twice in a row.

    Promised by the PanelBackupChangeWatch docstring: a new fingerprint must be
    seen on two reads in a row; a None read or the stored fingerprint never starts one.
    """
    snapshots = (
        [] if stored is None else [_snap(stored, TRIGGER_SCHEDULED, timedelta(days=2))]
    )
    hass, watch, (p1, p2) = _watch(snapshots)
    with p1, p2:
        for i, fp in enumerate(fps):
            before = hass.tasks
            watch._running = False
            watch.observe(fp)
            if hass.tasks > before:
                assert fp is not None and fp != stored
                assert i > 0 and fps[i - 1] == fp
                # The read before it was also not the stored one.
            if fp is None or fp == stored:
                assert hass.tasks == before


@given(age=st.timedeltas(min_value=timedelta(0), max_value=timedelta(hours=3)))
def test_change_backups_are_spaced(age):
    """No second change backup starts within CHANGE_SPACING of the last one.

    Promised by the PanelBackupChangeWatch docstring and CHANGE_SPACING comment.
    """
    snapshots = [
        _snap("old", TRIGGER_SCHEDULED, timedelta(days=1)),
    ]
    snapshots.insert(0, _snap("prev", TRIGGER_CHANGE, age))
    hass, watch, (p1, p2) = _watch(snapshots)
    with p1, p2:
        watch.observe("new")
        watch.observe("new")
    assert (hass.tasks == 1) == (age >= sweep.CHANGE_SPACING)


@given(fp=_FP)
def test_running_backup_is_not_started_twice(fp):
    """While a change backup is running, further reads start none.

    Promised by PanelBackupChangeWatch: one backup at a time (the running flag).
    """
    hass, watch, (p1, p2) = _watch([])
    with p1, p2:
        watch.observe(fp)
        watch.observe(fp)
        watch.observe(fp)
    assert hass.tasks == 1
