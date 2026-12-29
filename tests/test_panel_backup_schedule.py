"""Panel backups are fresh when Home Assistant backs up, and never stop it.

The daily sweep runs before Home Assistant's next automatic backup; the
pre-backup hook only lets a write in progress finish, within a bound, and
never raises, because a raised hook fails Home Assistant's whole backup.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.backup import (
    CreateBackupEvent,
    CreateBackupStage,
    CreateBackupState,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant import backup as backup_platform
from custom_components.panel_assistant import (
    panel_backup_durability,
    panel_backup_reclaim,
    panel_backup_sweep,
    transport_sessions,
)
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.panel_backup import (
    TRIGGER_SCHEDULED,
    PanelBackupStore,
    async_setup_panel_backups,
)
from custom_components.panel_assistant.panel_backup_archive import (
    PanelBackupPinnedError,
    ReclaimArtifact,
    ReclaimIntent,
)
from custom_components.panel_assistant.panel_backup_sweep import (
    async_sweep_panel_backups,
    next_sweep_time,
)
from tests.backup_helpers import (
    archive_entries,
    backup_manager,
    report_backup,
    report_backup_failed,
)

from .patch_bindings import set_everywhere
from .test_panel_backup_reclaim import _archive as _reclaim_archive
from .test_panel_backup_recovery import recovery_db as recovery_db
from .test_panel_backup_store import _archive

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)


def test_the_sweep_runs_half_an_hour_before_home_assistants_backup() -> None:
    backup_at = NOW + timedelta(hours=17)
    assert next_sweep_time(NOW, backup_at, "UTC") == backup_at - timedelta(minutes=30)


def test_without_a_scheduled_backup_the_sweep_runs_at_four() -> None:
    assert next_sweep_time(NOW, None, "Europe/London") == datetime(
        2026, 11, 19, 4, 0, tzinfo=UTC
    )


def test_a_backup_too_close_to_sweep_first_is_swept_for_now() -> None:
    backup_at = NOW + timedelta(minutes=10)
    assert next_sweep_time(NOW, backup_at, "UTC") == NOW + timedelta(seconds=1)


def test_a_backup_in_the_past_falls_back_to_four() -> None:
    assert next_sweep_time(NOW, NOW - timedelta(hours=1), "UTC") == datetime(
        2026, 11, 19, 4, 0, tzinfo=UTC
    )


async def test_the_sweep_reads_home_assistants_next_backup(hass: HomeAssistant) -> None:
    registry = er.async_get(hass)
    entity = registry.async_get_or_create(
        "sensor", "backup", "next_scheduled_automatic_backup"
    )
    hass.states.async_set(entity.entity_id, "2026-11-19T04:52:00+00:00")
    assert panel_backup_sweep.next_home_assistant_backup(hass) == datetime(
        2026, 11, 19, 4, 52, tzinfo=UTC
    )
    hass.states.async_set(entity.entity_id, "unknown")
    assert panel_backup_sweep.next_home_assistant_backup(hass) is None


async def test_the_sweep_keeps_each_panels_backup_and_logs_a_failure(
    hass: HomeAssistant,
) -> None:
    store = await async_setup_panel_backups(hass)
    data = _archive("1")
    good = SimpleNamespace(
        entry_id="good",
        backup=AsyncMock(return_value=(data, None)),
        code=2650,
        fingerprint=None,
        carrier=None,
    )
    bad = SimpleNamespace(
        entry_id="bad",
        backup=AsyncMock(side_effect=OSError("gone")),
        code=None,
        fingerprint=None,
        carrier=None,
    )

    with patch.object(panel_backup_sweep, "_sweep_targets", return_value=[bad, good]):
        await async_sweep_panel_backups(hass)

    kept = store.snapshots("good")
    assert [s.trigger for s in kept] == [TRIGGER_SCHEDULED]
    assert kept[0].version_code == 2650
    assert archive_entries(
        await store.async_archive("good", kept[0].id)
    ) == archive_entries(data)
    assert store.snapshots("bad") == []
    assert store.log("bad")[0]["event"] == "failed"


@pytest.mark.parametrize("history", ["empty", "reclaimed", "retained"])
async def test_authoritative_empty_inventory_settles_busy_cleanup(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    recovery_db: Path,
    history: str,
) -> None:
    assert await async_setup_component(hass, "http", {})
    did = "d" * 64
    fingerprint = "a" * 64
    entry = MockConfigEntry(domain=DOMAIN, unique_id=did, state=ConfigEntryState.LOADED)
    store = await async_setup_panel_backups(hass)
    snapshot = await store.async_add(
        entry.entry_id,
        _reclaim_archive(did),
        trigger=TRIGGER_SCHEDULED,
        fingerprint=fingerprint,
        reclaim_did=did,
    )
    raw = await hass.async_add_executor_job(recovery_db.read_bytes)
    digest = sha256(raw).hexdigest()
    staged = recovery_db.with_suffix(".partial")
    reclaimed_bytes = 0
    if history != "empty":
        reclaimed = ReclaimIntent(
            did,
            snapshot.id,
            ReclaimArtifact(f"superseded-v7-{'b' * 64}", digest, len(raw)),
        )
        await hass.async_add_executor_job(staged.write_bytes, raw)
        await store.async_keep_reclaim(entry.entry_id, reclaimed, staged)
        reclaimed_bytes = len(raw)
        await store.async_finish_reclaim(
            entry.entry_id, reclaimed, "reclaimed", reclaimed_bytes=reclaimed_bytes
        )
    held = ReclaimIntent(
        did, snapshot.id, ReclaimArtifact(f"superseded-v7-{'c' * 64}", digest, len(raw))
    )
    if history == "retained":
        await hass.async_add_executor_job(staged.write_bytes, raw)
        await store.async_keep_reclaim(entry.entry_id, held, staged)
        # The HA fixture persists its index in memory. Raw custody still uses SQLite.
        set_everywhere(
            monkeypatch, panel_backup_durability, "sync_recovery_point", lambda *_: None
        )

    entry.add_to_hass(hass)
    request.addfinalizer(
        lambda: entry._async_set_state(hass, ConfigEntryState.NOT_LOADED, None)
    )
    entry.runtime_data = SimpleNamespace(
        coordinator=SimpleNamespace(
            data=SimpleNamespace(
                health=SimpleNamespace(version_code=1),
                status=SimpleNamespace(backup_fingerprint=fingerprint),
            )
        )
    )
    session = SimpleNamespace(
        did=did, backup_approval_free=True, capabilities=frozenset({"management"})
    )
    sessions = SimpleNamespace(get=lambda _entry_id: session)
    set_everywhere(
        monkeypatch, transport_sessions, "async_get_sessions", lambda _: sessions
    )
    monkeypatch.setattr(panel_backup_reclaim, "async_get_sessions", lambda _: sessions)

    operations: list[str] = []

    async def ask(
        _hass: HomeAssistant, owner: Any, op: str, _wait: float, **fields: Any
    ) -> transport_sessions.CommandOutcome:
        assert owner is session
        operations.append(op)
        if op == "backup_reclaim_inventory":
            result: dict[str, Any] = {"artifacts": []}
            if operations.count(op) == 1:
                result["reason"] = "busy"
            return transport_sessions.CommandOutcome("applied", None, result)
        assert history == "retained"
        if op == "backup_reclaim_preview":
            return transport_sessions.CommandOutcome(
                "applied", None, {"ok": True, "dry_run": True}
            )
        assert op == "backup_reclaim_commit"
        assert fields["args"] == asdict(held.artifact)
        return transport_sessions.CommandOutcome(
            "applied",
            None,
            {"status": "retained", "bytes": 0, "reason": "read-only-storage"},
        )

    monkeypatch.setattr(panel_backup_reclaim, "async_manage_outcome", ask)
    monkeypatch.setattr(transport_sessions, "async_manage_outcome", ask)

    await async_sweep_panel_backups(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert store.reclaim_discovery(entry.entry_id) == (did, snapshot.id)
    before = store.reclaim_activity(entry.entry_id)
    assert before["status"] == "retained"
    assert before["reason"] == (
        "read-only-storage" if history == "retained" else "busy"
    )
    assert before["reclaimed_bytes"] == reclaimed_bytes

    await async_sweep_panel_backups(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    reloaded = PanelBackupStore(hass)
    await reloaded.async_load()
    assert reloaded.reclaim_discovery(entry.entry_id) is None
    activity = reloaded.reclaim_activity(entry.entry_id)
    assert activity["reclaimed_bytes"] == reclaimed_bytes
    issue_id = f"panel_backup_reclaim_attention_{entry.entry_id}"
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    if history == "retained":
        assert (
            operations
            == [
                "backup_reclaim_preview",
                "backup_reclaim_commit",
                "backup_reclaim_inventory",
            ]
            * 2
        )
        assert activity["status"] == "retained"
        assert activity["reason"] == "read-only-storage"
        assert reloaded.reclaim_intents(entry.entry_id) == [held]
        assert issue is not None
        with pytest.raises(PanelBackupPinnedError):
            await reloaded.async_delete(entry.entry_id, snapshot.id)
    else:
        assert operations == ["backup_reclaim_inventory"] * 2
        assert activity["status"] == ("reclaimed" if reclaimed_bytes else "clear")
        assert activity["reason"] is None
        assert reloaded.reclaim_intents(entry.entry_id) == []
        assert issue is None
        await reloaded.async_delete(entry.entry_id, snapshot.id)


async def test_the_pre_backup_hook_never_raises(hass: HomeAssistant) -> None:
    await async_setup_panel_backups(hass)
    with patch.object(PanelBackupStore, "async_hold", side_effect=OSError("disk")):
        await backup_platform.async_pre_backup(hass)


async def test_the_pre_backup_hook_waits_a_bounded_time(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write that will not finish costs Home Assistant's backup a bounded wait."""
    store = await async_setup_panel_backups(hass)
    monkeypatch.setattr(backup_platform, "HOOK_WAIT_SECONDS", 0.05)
    await store._lock.acquire()  # a write in progress that never ends
    try:
        async with asyncio.timeout(2):
            await backup_platform.async_pre_backup(hass)
    finally:
        store._lock.release()
    # Nothing was held, so the post-backup call releases nothing.
    await backup_platform.async_post_backup(hass)
    assert not store._lock.locked()


async def test_the_post_backup_hook_logs_the_inclusion(hass: HomeAssistant) -> None:
    store = await async_setup_panel_backups(hass)
    await store.async_add("panel", _archive("1"), trigger=TRIGGER_SCHEDULED)

    await backup_platform.async_post_backup(hass)

    assert store.log("panel")[0]["event"] == "home_assistant_backup"


async def test_the_hooks_do_nothing_before_the_store_loads(hass: HomeAssistant) -> None:
    await backup_platform.async_pre_backup(hass)
    await backup_platform.async_post_backup(hass)


async def test_the_sweep_is_scheduled_and_moves_with_home_assistants_schedule(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(NOW)
    await hass.config.async_set_time_zone("UTC")
    entity = er.async_get(hass).async_get_or_create(
        "sensor", "backup", "next_scheduled_automatic_backup"
    )
    hass.states.async_set(entity.entity_id, (NOW + timedelta(hours=5)).isoformat())
    await async_setup_panel_backups(hass)
    swept = AsyncMock()
    with patch.object(panel_backup_sweep, "async_sweep_panel_backups", swept):
        stop = panel_backup_sweep.async_follow_backup_schedule(hass)
        # Home Assistant moves its backup earlier; the sweep follows it.
        hass.states.async_set(entity.entity_id, (NOW + timedelta(hours=2)).isoformat())
        freezer.tick(timedelta(hours=1, minutes=31))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert swept.await_count == 1
        stop()


async def test_a_sweep_running_when_home_assistant_stops_schedules_nothing(
    hass: HomeAssistant,
) -> None:
    await async_setup_panel_backups(hass)
    sweep = panel_backup_sweep._Sweep(hass)
    release = asyncio.Event()

    async def slow(_hass: HomeAssistant) -> None:
        await release.wait()

    with patch.object(panel_backup_sweep, "async_sweep_panel_backups", slow):
        running = hass.async_create_task(sweep._run(NOW))
        await asyncio.sleep(0)
        sweep.stop()
        release.set()
        await running
    rescheduled = sweep._cancel
    if rescheduled is not None:
        rescheduled()  # leave no timer behind, whatever the outcome
    assert rescheduled is None


@pytest.mark.parametrize("stopping", [True, False])
async def test_a_sweeps_failed_save_is_reported_unless_home_assistant_is_stopping(
    hass: HomeAssistant, stopping: bool
) -> None:
    """The store refuses a save once Home Assistant stops; the next sweep prunes."""
    sweep = panel_backup_sweep._Sweep(hass)

    async def _refused(_hass: HomeAssistant) -> None:
        if stopping:
            sweep.stop()
        raise OSError("Panel backup storage is stopping")

    with patch.object(panel_backup_sweep, "async_sweep_panel_backups", _refused):
        if stopping:
            await sweep._run(NOW)
        else:
            with pytest.raises(OSError, match="storage is stopping"):
                await sweep._run(NOW)
    sweep.stop()


async def test_one_sweep_per_home_assistant_backup(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """A finished sweep never runs again for the backup it was for."""
    freezer.move_to(NOW)
    await hass.config.async_set_time_zone("UTC")
    entity = er.async_get(hass).async_get_or_create(
        "sensor", "backup", "next_scheduled_automatic_backup"
    )
    backup_at = NOW + timedelta(minutes=20)  # already inside the lead time
    hass.states.async_set(entity.entity_id, backup_at.isoformat())
    await async_setup_panel_backups(hass)
    swept = AsyncMock()
    with patch.object(panel_backup_sweep, "async_sweep_panel_backups", swept):
        stop = panel_backup_sweep.async_follow_backup_schedule(hass)
        for _ in range(5):
            freezer.tick(timedelta(seconds=2))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()
        assert swept.await_count == 1
        # Home Assistant backs up and names its next backup: one more sweep, before it.
        freezer.move_to(backup_at + timedelta(minutes=5))
        tomorrow = backup_at + timedelta(days=1)
        hass.states.async_set(entity.entity_id, tomorrow.isoformat())
        await hass.async_block_till_done()
        freezer.move_to(tomorrow - timedelta(minutes=29))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert swept.await_count == 2
        stop()


async def test_the_store_holds_still_from_pre_backup_to_post_backup(
    hass: HomeAssistant,
) -> None:
    """Home Assistant copies the index and the objects at different moments, so
    nothing is added or removed between its pre-backup and post-backup calls."""
    store = await async_setup_panel_backups(hass)
    kept = await store.async_add("panel", _archive("1"), trigger=TRIGGER_SCHEDULED)

    await backup_platform.async_pre_backup(hass)
    removal = hass.async_create_task(store.async_delete("panel", kept.id))
    addition = hass.async_create_task(
        store.async_add("other", _archive("2"), trigger=TRIGGER_SCHEDULED)
    )
    for _ in range(20):
        await asyncio.sleep(0)
    assert not removal.done() and not addition.done()
    assert [s.id for s in store.snapshots("panel")] == [kept.id]

    posted = hass.async_create_task(backup_platform.async_post_backup(hass))
    done, _ = await asyncio.wait({posted, removal, addition}, timeout=5)
    store.release()  # whatever the outcome, leave nothing waiting behind
    await posted
    await removal
    await addition
    assert done == {posted, removal, addition}
    assert store.snapshots("panel") == []
    assert len(store.snapshots("other")) == 1


async def test_a_hold_with_no_post_backup_ends_on_its_own(hass: HomeAssistant) -> None:
    """A Home Assistant backup that never reports its end cannot stop backups."""
    store = await async_setup_panel_backups(hass)
    await backup_platform.async_pre_backup(hass)
    addition = hass.async_create_task(
        store.async_add("panel", _archive("1"), trigger=TRIGGER_SCHEDULED)
    )
    await asyncio.sleep(0)
    assert not addition.done()

    async_fire_time_changed(
        hass, dt_util.utcnow() + backup_platform.HOLD_LIMIT + timedelta(seconds=1)
    )
    # Not async_block_till_done: it would wait on the addition for ever.
    done, _ = await asyncio.wait({addition}, timeout=5)
    ended = addition in done
    store.release()  # whatever the outcome, leave nothing waiting behind
    await addition
    assert ended
    assert len(store.snapshots("panel")) == 1


async def _goes_ahead(hass: HomeAssistant, store: PanelBackupStore) -> bool:
    """Whether a panel backup is stored without anything more being released."""
    addition = hass.async_create_task(
        store.async_add("panel", _archive("1"), trigger=TRIGGER_SCHEDULED)
    )
    done, _ = await asyncio.wait({addition}, timeout=5)
    store.release()  # whatever the outcome, leave nothing waiting behind
    await addition
    return bool(done)


async def test_a_failed_home_assistant_backup_lets_panel_backups_go_on(
    hass: HomeAssistant,
) -> None:
    """Home Assistant makes no post-backup call when its pre-backup step fails."""
    manager = await backup_manager(hass)
    store = await async_setup_panel_backups(hass)

    for _ in range(2):  # the first failure and the next both end their hold
        report_backup(manager, CreateBackupStage.HOME_ASSISTANT)
        await backup_platform.async_pre_backup(hass)
        assert store._lock.locked()
        report_backup_failed(manager)
        assert await _goes_ahead(hass, store)


async def test_a_running_backup_keeps_its_hold_through_its_own_progress(
    hass: HomeAssistant,
) -> None:
    manager = await backup_manager(hass)
    store = await async_setup_panel_backups(hass)
    report_backup(manager, CreateBackupStage.HOME_ASSISTANT)
    await backup_platform.async_pre_backup(hass)

    report_backup(manager, CreateBackupStage.FOLDERS)
    report_backup(manager, CreateBackupStage.FINISHING_FILE)
    assert store._lock.locked()

    await backup_platform.async_post_backup(hass)
    assert await _goes_ahead(hass, store)


@pytest.mark.parametrize("other", [None, CreateBackupStage.UPLOAD_TO_AGENTS])
async def test_another_backups_failure_does_not_end_a_running_ones_hold(
    hass: HomeAssistant, other: CreateBackupStage | None
) -> None:
    """The Supervisor runs a backup of its own, which the manager does not report.

    One the manager was still uploading, or is asked for meanwhile, then fails.
    """
    manager = await backup_manager(hass)
    store = await async_setup_panel_backups(hass)
    if other is not None:
        # The manager's own copy was made, and its hold ended.
        report_backup(manager, CreateBackupStage.HOME_ASSISTANT)
        await backup_platform.async_pre_backup(hass)
        await backup_platform.async_post_backup(hass)
        report_backup(manager, other)

    await backup_platform.async_pre_backup(hass)
    if other is None:
        report_backup(manager, CreateBackupStage.HOME_ASSISTANT)
    report_backup_failed(manager)
    assert store._lock.locked()

    await backup_platform.async_post_backup(hass)
    assert await _goes_ahead(hass, store)


async def test_a_backup_asked_for_during_the_wait_does_not_own_the_hold(
    hass: HomeAssistant,
) -> None:
    """The Supervisor's backup waits for a store write; the manager starts another."""
    manager = await backup_manager(hass)
    store = await async_setup_panel_backups(hass)
    await store._lock.acquire()  # a write in progress
    supervisor = hass.async_create_task(backup_platform.async_pre_backup(hass))
    await asyncio.sleep(0)
    manager.async_on_backup_event(
        CreateBackupEvent(reason=None, stage=None, state=CreateBackupState.IN_PROGRESS)
    )
    store._lock.release()
    await supervisor

    report_backup_failed(manager)
    held = store._lock.locked()

    await backup_platform.async_post_backup(hass)
    assert await _goes_ahead(hass, store)
    assert held


async def test_the_next_backup_takes_over_a_hold_left_behind(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """It neither waits for our own hold nor ends at the old one's limit."""
    monkeypatch.setattr(backup_platform, "HOOK_WAIT_SECONDS", 0.05)
    store = await async_setup_panel_backups(hass)
    with monkeypatch.context() as first:
        first.setattr(backup_platform, "HOLD_LIMIT", timedelta(minutes=1))
        await backup_platform.async_pre_backup(hass)

    await backup_platform.async_pre_backup(hass)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=2))
    held = store._lock.locked()

    await backup_platform.async_post_backup(hass)
    assert await _goes_ahead(hass, store)
    assert held
    assert "still being written" not in caplog.text
