"""Panel Assistant keeps each panel's backups incrementally, inside /config.

Each archive the panel sends is split into its entries; an entry already held,
from any panel or snapshot, is not stored again. Retention thins by age, never
by size, and a removed panel's snapshots stay long enough to restore onto a
replacement. Today's whole-archive files move into the store once.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.panel_backup import (
    TRIGGER_BEFORE_UPDATE,
    TRIGGER_SCHEDULED,
    PanelBackupStore,
    retained_snapshot_ids,
)
from custom_components.panel_assistant.panel_backup_archive import (
    PanelBackupInvalidError,
    verify_panel_backup,
)

STATE = "hapaneld-config-vault/1\nsha256:abc\nS config ha_token value\n" * 40
WAKE = json.dumps({"models": ["x" * 4000]})


def _archive(
    created: str,
    *,
    state: str = STATE,
    wake: str | None = WAKE,
    profile: str | None = None,
) -> bytes:
    manifest: dict[str, object] = {
        "kind": "ha-paneld-backup",
        "schema": 19,
        "created": created,
    }
    if profile is not None:
        manifest["owner_profile"] = {"id": profile, "revision": "1"}
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("entity/filter-ids.txt", "light.kitchen\n")
        archive.writestr("entity/overrides.txt", "")
        archive.writestr("state/app-state.txt", state)
        if wake is not None:
            archive.writestr("voice/wake-words.json", wake)
    return buffer.getvalue()


def _entries(data: bytes) -> dict[str, bytes]:
    with ZipFile(BytesIO(data)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def _objects(hass: HomeAssistant) -> list[Path]:
    root = Path(hass.config.path(DOMAIN, "backups", "objects"))
    return sorted(path for path in root.rglob("*") if path.is_file())


async def _store(hass: HomeAssistant) -> PanelBackupStore:
    store = PanelBackupStore(hass)
    await store.async_load()
    return store


async def test_an_unchanged_entry_is_stored_once(hass: HomeAssistant) -> None:
    store = await _store(hass)
    first = await store.async_add("entry", _archive("1"), trigger=TRIGGER_SCHEDULED)
    held = _objects(hass)
    second = await store.async_add("entry", _archive("2"), trigger=TRIGGER_SCHEDULED)

    # Only the manifest differs, so only the manifest is new.
    assert len(_objects(hass)) == len(held) + 1
    assert second.new_entries == ["manifest.json"]
    assert 0 < second.new_bytes < first.new_bytes
    assert [s.id for s in store.snapshots("entry")] == [second.id, first.id]


async def test_an_identical_archive_adds_no_snapshot_and_no_object(
    hass: HomeAssistant,
) -> None:
    store = await _store(hass)
    data = _archive("1")
    first = await store.async_add("entry", data, trigger=TRIGGER_SCHEDULED)
    held = _objects(hass)

    again = await store.async_add("entry", data, trigger=TRIGGER_SCHEDULED)

    assert again.id == first.id
    assert again.new_bytes == 0
    assert _objects(hass) == held
    assert len(store.snapshots("entry")) == 1
    assert store.log("entry")[0]["event"] == "unchanged"


async def test_a_snapshot_reassembles_to_the_entries_the_panel_sent(
    hass: HomeAssistant,
) -> None:
    store = await _store(hass)
    data = _archive("1")
    snapshot = await store.async_add("entry", data, trigger=TRIGGER_BEFORE_UPDATE)

    rebuilt = await store.async_archive("entry", snapshot.id)

    assert _entries(rebuilt) == _entries(data)
    assert list(_entries(rebuilt)) == list(_entries(data))
    verify_panel_backup(rebuilt)
    assert snapshot.archive_sha256 == hashlib.sha256(data).hexdigest()


async def test_the_store_survives_a_restart(hass: HomeAssistant) -> None:
    store = await _store(hass)
    snapshot = await store.async_add("entry", _archive("1"), trigger=TRIGGER_SCHEDULED)
    await hass.async_block_till_done()

    reloaded = await _store(hass)

    assert [s.id for s in reloaded.snapshots("entry")] == [snapshot.id]
    assert _entries(await reloaded.async_archive("entry", snapshot.id)) == _entries(
        _archive("1")
    )


async def test_an_unreadable_archive_is_refused_and_nothing_is_kept(
    hass: HomeAssistant,
) -> None:
    store = await _store(hass)
    with pytest.raises(PanelBackupInvalidError):
        await store.async_add("entry", b"not a zip", trigger=TRIGGER_SCHEDULED)
    assert store.snapshots("entry") == []
    assert _objects(hass) == []
    assert store.log("entry")[0]["event"] == "failed"


async def test_an_object_left_by_an_interrupted_write_is_swept_on_load(
    hass: HomeAssistant,
) -> None:
    store = await _store(hass)
    await store.async_add("entry", _archive("1"), trigger=TRIGGER_SCHEDULED)
    held = _objects(hass)
    stray = held[0].parent.parent / "ff" / ("f" * 64)
    stray.parent.mkdir(parents=True, exist_ok=True)
    stray.write_bytes(b"left by a crash before the index was saved")

    await _store(hass)

    assert _objects(hass) == held


async def test_deleting_a_snapshot_frees_only_entries_nothing_else_holds(
    hass: HomeAssistant,
) -> None:
    store = await _store(hass)
    first = await store.async_add("entry", _archive("1"), trigger=TRIGGER_SCHEDULED)
    second = await store.async_add("entry", _archive("2"), trigger=TRIGGER_SCHEDULED)
    before = len(_objects(hass))

    await store.async_delete("entry", first.id)

    assert [s.id for s in store.snapshots("entry")] == [second.id]
    assert len(_objects(hass)) == before - 1
    assert _entries(await store.async_archive("entry", second.id)) == _entries(
        _archive("2")
    )


# --- retention -------------------------------------------------------------


def _snapshot(at: datetime, trigger: str = TRIGGER_SCHEDULED) -> dict[str, str]:
    return {"id": at.isoformat(), "taken_at": at.isoformat(), "trigger": trigger}


def test_retention_thins_by_age_into_days_weeks_and_months() -> None:
    now = datetime(2026, 11, 18, 12, tzinfo=UTC)
    # One snapshot every six hours for two years.
    snapshots = [_snapshot(now - timedelta(hours=6 * n)) for n in range(4 * 730)]

    kept = retained_snapshot_ids(snapshots, now)

    ages = sorted(
        (now - datetime.fromisoformat(s["taken_at"]))
        for s in snapshots
        if s["id"] in kept
    )
    recent = [age for age in ages if age < timedelta(days=7)]
    assert len(recent) == 28  # every snapshot of the last 7 days
    daily_days = [
        (now - age).date()
        for age in ages
        if timedelta(days=7) <= age < timedelta(days=30)
    ]
    assert len(daily_days) == len(set(daily_days)) >= 23  # one per calendar day
    assert max(ages) < timedelta(days=366)  # nothing past twelve months
    weeks = {
        tuple((now - a).isocalendar())[:2]
        for a in ages
        if timedelta(days=30) <= a < timedelta(weeks=26)
    }
    assert len(weeks) >= 21  # every week from 30 days to 26 weeks has one
    monthly = [(now - a).month for a in ages if timedelta(weeks=26) <= a]
    assert len(monthly) == len(set(monthly)) >= 5  # one a month, out to a year
    assert len(kept) < 28 + 23 + 26 + 12 + 1


def test_retention_keeps_the_newest_and_the_last_five_update_points() -> None:
    now = datetime(2026, 11, 18, 12, tzinfo=UTC)
    updates = [
        _snapshot(now - timedelta(days=400 + n), TRIGGER_BEFORE_UPDATE)
        for n in range(7)
    ]
    newest = _snapshot(now - timedelta(days=500))

    kept = retained_snapshot_ids([*updates, newest], now)

    assert {s["id"] for s in updates[:5]} <= kept
    assert not {s["id"] for s in updates[5:]} & kept


async def test_retention_never_counts_size(hass: HomeAssistant) -> None:
    store = await _store(hass)
    big = "y" * 3_000_000
    for n in range(4):
        await store.async_add(
            "entry", _archive(str(n), state=big + str(n)), trigger=TRIGGER_SCHEDULED
        )
    assert len(store.snapshots("entry")) == 4


# --- removed panels --------------------------------------------------------


async def test_a_removed_panels_snapshots_stay_thirty_days(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to("2026-11-01T00:00:00Z")
    store = await _store(hass)
    snapshot = await store.async_add("gone", _archive("1"), trigger=TRIGGER_SCHEDULED)
    await store.async_add("kept", _archive("1", wake=None), trigger=TRIGGER_SCHEDULED)
    await store.async_mark_removed("gone")

    freezer.move_to("2026-11-30T00:00:00Z")
    await store.async_prune()
    assert [s.id for s in store.snapshots("gone")] == [snapshot.id]

    freezer.move_to("2026-12-02T00:00:00Z")
    await store.async_prune()
    assert store.snapshots("gone") == []
    assert len(store.snapshots("kept")) == 1
    # The wake-word entry only the removed panel held is gone with it.
    assert len(_objects(hass)) == 4


# --- the one-way move from whole-archive files -------------------------------


def _legacy(directory: Path, entry: str, stamp: str, data: bytes, **receipt) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{entry}-{stamp}-vc2650.zip"
    path.write_bytes(data)
    body = {
        "archive": path.name,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "entries": 5,
        "taken_at": datetime.strptime(stamp, "%Y%m%dT%H%M%SZ")
        .replace(tzinfo=UTC)
        .isoformat()
        .replace("+00:00", "Z"),
    }
    body.update(receipt)
    (directory / f"{path.name}.json").write_text(json.dumps(body))
    return path


async def test_whole_archive_files_move_into_the_store_once(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to("2026-11-18T12:00:00Z")
    directory = Path(hass.config.path(DOMAIN, "backups"))
    live = [
        _legacy(directory, "live", f"2026111{n}T030000Z", _archive(str(n)))
        for n in range(3)
    ]
    orphan = _legacy(directory, "gone", "20261006T212631Z", _archive("o"))
    mismatched = _legacy(
        directory, "live", "20261117T120000Z", _archive("m"), sha256="0" * 64
    )
    unrelated = directory / "notes.txt"
    unrelated.write_text("keep")

    store = PanelBackupStore(hass, configured={"live"})
    await store.async_load()

    snapshots = store.snapshots("live")
    assert [s.taken_at for s in snapshots] == [
        "2026-11-12T03:00:00Z",
        "2026-11-11T03:00:00Z",
        "2026-11-10T03:00:00Z",
    ]
    assert {s.trigger for s in snapshots} == {TRIGGER_BEFORE_UPDATE}
    assert {s.version_code for s in snapshots} == {2650}
    assert not any(path.exists() for path in live)
    assert not live[0].with_name(f"{live[0].name}.json").exists()
    # Older than thirty days and its panel is gone.
    assert store.snapshots("gone") == []
    assert not orphan.exists()
    # A file whose receipt does not match is never taken in, nor deleted.
    assert mismatched.exists()
    assert unrelated.read_text() == "keep"
    assert _entries(await store.async_archive("live", snapshots[0].id)) == _entries(
        _archive("2")
    )

    again = PanelBackupStore(hass, configured={"live"})
    await again.async_load()
    assert [s.id for s in again.snapshots("live")] == [s.id for s in snapshots]


# --- an administrator can always take a kept backup away as a file -----------


async def test_an_administrator_downloads_a_kept_backup(
    hass: HomeAssistant,
    hass_client: Any,
    hass_read_only_access_token: str,
    hass_client_no_auth: Any,
) -> None:
    from homeassistant.setup import async_setup_component

    from custom_components.panel_assistant.panel_backup import (
        async_setup_panel_backups,
    )

    assert await async_setup_component(hass, "http", {})
    store = await async_setup_panel_backups(hass)
    data = _archive("1")
    snapshot = await store.async_add("entry", data, trigger=TRIGGER_SCHEDULED)
    url = f"/api/panel_assistant/panel_backups/entry/{snapshot.id}"

    client = await hass_client()
    response = await client.get(url)
    assert response.status == 200
    assert _entries(await response.read()) == _entries(data)
    assert snapshot.id in response.headers["Content-Disposition"]

    assert (await client.get(url.replace(snapshot.id, "nope"))).status == 404
    assert (
        await client.get("/api/panel_assistant/panel_backups/other/x")
    ).status == 404
    assert (await (await hass_client_no_auth()).get(url)).status == 401
    reader = await hass_client(hass_read_only_access_token)
    assert (await reader.get(url)).status == 401


async def test_a_backup_being_read_is_never_pruned_from_under_it(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Retention waits for a rebuild in progress, so a download never breaks."""
    import asyncio
    import threading
    import time

    from custom_components.panel_assistant import panel_backup

    freezer.move_to("2026-11-01T01:00:00Z")
    store = await _store(hass)
    older = await store.async_add("entry", _archive("1"), trigger=TRIGGER_SCHEDULED)
    freezer.move_to("2026-11-01T02:00:00Z")
    await store.async_add("entry", _archive("2"), trigger=TRIGGER_SCHEDULED)
    freezer.move_to("2026-11-09T02:00:00Z")  # both now in the daily tier

    entered, release = threading.Event(), threading.Event()
    read = panel_backup._read_object

    def paused(path: Path) -> bytes:
        if not entered.is_set():
            entered.set()
            release.wait(5)
        return read(path)

    with patch.object(panel_backup, "_read_object", paused):
        archive = hass.async_create_task(store.async_archive("entry", older.id))
        await hass.async_add_executor_job(entered.wait, 5)
        prune = hass.async_create_task(store.async_prune())
        # Give retention a real second to finish while the read is paused (the
        # loop clock is frozen here, so wait in a thread): it must still be
        # waiting when the read resumes.
        await hass.async_add_executor_job(time.sleep, 1)
        pruned_during_read = prune.done()
        release.set()
        data, _ = await asyncio.gather(archive, prune, return_exceptions=True)

    assert not pruned_during_read
    assert isinstance(data, bytes)
    assert _entries(data) == _entries(_archive("1"))
    assert [s.id for s in store.snapshots("entry")] != [older.id]
