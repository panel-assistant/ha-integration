"""The Backups tab: what each panel has kept, and the owner's actions on it.

An administrator lists every panel's snapshots (removed panels included while
they are held), backs a panel up now, deletes one snapshot, and restores a
snapshot onto its own panel or onto a replacement. A restore first previews,
and a real restore first takes a "before restore" snapshot of the target.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import panel_backup_ws
from custom_components.panel_assistant.blob import async_get_blobs
from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import CONF_SESSION_WRITES, DOMAIN
from custom_components.panel_assistant.identity import adopt_moved_identity
from custom_components.panel_assistant.panel_backup import (
    REMOVED_PANEL_DAYS,
    TRIGGER_BEFORE_RESTORE,
    TRIGGER_MANUAL,
    TRIGGER_SCHEDULED,
    async_setup_panel_backups,
)
from custom_components.panel_assistant.panel_backup_archive import (
    ReclaimArtifact,
    ReclaimIntent,
)
from custom_components.panel_assistant.panel_operations import panel_operation_active
from custom_components.panel_assistant.runtime import (
    DATA_PANEL_BACKUPS,
    async_get_panel_backups,
)
from custom_components.panel_assistant.session_carrier import PanelRestoreRefusedError
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests.backup_helpers import archive_entries

from .test_panel_backup_store import _archive, _legacy


async def _client(hass: HomeAssistant, hass_ws_client: Any, token: str | None = None):
    assert await async_setup_component(hass, "websocket_api", {})
    store = await async_setup_panel_backups(hass)
    panel_backup_ws.async_setup_panel_backup_ws(hass)
    client = await (hass_ws_client(hass, token) if token else hass_ws_client(hass))
    return store, client


async def _call(client: Any, **message: Any) -> dict[str, Any]:
    await client.send_json_auto_id(message)
    return await client.receive_json()


def _carrier(backup: AsyncMock, did: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(async_backup_with_fingerprint=backup, backup_did=did)


async def test_the_list_shows_each_panels_snapshots_and_size(
    hass: HomeAssistant, hass_ws_client: Any
) -> None:
    store, client = await _client(hass, hass_ws_client)
    first = await store.async_add(
        "one", _archive("1", profile="sonoff-86"), trigger=TRIGGER_SCHEDULED
    )
    await store.async_add("gone", _archive("2"), trigger=TRIGGER_SCHEDULED)
    await store.async_mark_removed("gone", "Retired panel")

    with patch.object(panel_backup_ws, "_panel_names", return_value={"one": "Panel A"}):
        reply = await _call(client, type="panel_assistant/panel_backups")

    assert reply["success"], reply
    panels = {p["entry_id"]: p for p in reply["result"]["panels"]}
    assert panels["one"]["name"] == "Panel A"
    assert panels["one"]["removed_at"] is None
    assert [s["id"] for s in panels["one"]["snapshots"]] == [first.id]
    assert panels["one"]["snapshots"][0]["trigger"] == TRIGGER_SCHEDULED
    assert panels["one"]["stored_bytes"] > 0
    assert panels["gone"]["name"] == "Retired panel"
    assert panels["gone"]["removed_at"] is not None
    # One definition of the hold: the tab shows the date the store will use.
    removed = datetime.fromisoformat(
        panels["gone"]["removed_at"].replace("Z", "+00:00")
    )
    due = datetime.fromisoformat(panels["gone"]["delete_after"].replace("Z", "+00:00"))
    assert due - removed == timedelta(days=REMOVED_PANEL_DAYS)
    assert panels["one"]["delete_after"] is None
    # The hardware profile the newest snapshot was taken under, for a replacement.
    assert panels["one"]["profile"] == "sonoff-86"


async def test_list_reports_cleanup_activity_and_keeps_a_needed_backup(
    hass: HomeAssistant, hass_ws_client: Any
) -> None:
    store, client = await _client(hass, hass_ws_client)
    snapshot = await store.async_add(
        "one", _archive("1"), trigger=TRIGGER_MANUAL, reclaim_did="did:one"
    )
    await store.async_note_reclaim("one", "retained", "changed")
    deletion = await _call(
        client,
        type="panel_assistant/panel_backups/delete",
        entry_id="one",
        snapshot_id=snapshot.id,
    )
    assert deletion["error"]["code"] == "panel_backup_pinned"

    reply = await _call(client, type="panel_assistant/panel_backups")
    assert reply["success"], reply
    (panel,) = reply["result"]["panels"]
    assert [item["id"] for item in panel["snapshots"]] == [snapshot.id]
    assert panel["reclaim"]["status"] == "retained"
    assert panel["reclaim"]["reason"] == "changed"
    assert panel["reclaim"]["reclaimed_bytes"] == 0


@pytest.mark.parametrize("inaccessible_neighbor", [False, True])
async def test_list_keeps_manual_recovery_discoverable_after_panel_removal(
    hass: HomeAssistant,
    hass_ws_client: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    inaccessible_neighbor: bool,
) -> None:
    store, client = await _client(hass, hass_ws_client)
    source = tmp_path / "panel.sqlite"

    def keep_recovery(entry_id: str) -> tuple[str, int]:
        with closing(sqlite3.connect(source)) as db, db:
            db.execute("PRAGMA user_version=7")
            db.execute("CREATE TABLE settings (name TEXT)")
        contents = source.read_bytes()
        digest = sha256(contents).hexdigest()
        custody = store.recovery_custody
        custody.verify_staged(source, digest, len(contents), 7)
        custody.sync_publication(custody.publish_file(entry_id, source, digest))
        return digest, len(contents)

    digest, size = await hass.async_add_executor_job(keep_recovery, "retired")
    if inaccessible_neighbor:
        blocked_digest, _ = await hass.async_add_executor_job(keep_recovery, "blocked")
        blocked_file = Path(
            hass.config.path(
                DOMAIN, "backups", "recovery", "blocked", f"{blocked_digest}.sqlite"
            )
        )
        read_stat = Path.stat

        def inaccessible(path: Path, *, follow_symlinks: bool = True):
            if path == blocked_file:
                raise PermissionError(13, "recovery metadata is inaccessible", path)
            return read_stat(path, follow_symlinks=follow_symlinks)

        monkeypatch.setattr(Path, "stat", inaccessible)
    reply = await _call(client, type="panel_assistant/panel_backups")
    assert reply["success"], reply
    (panel,) = reply["result"]["panels"]
    assert panel["entry_id"] == "retired"
    assert panel["registered"] is False
    assert panel["snapshots"] == []
    (recovery,) = panel["recovery_files"]
    assert (recovery["digest"], recovery["size"]) == (digest, size)
    assert panel["stored_bytes"] == size

    # A previous version could leave the SQLite file behind after the index
    # was pruned. The first startup assigns the surviving file a removal hold.
    reloaded = type(store)(hass)
    await reloaded.async_load()
    hass.data[DOMAIN][DATA_PANEL_BACKUPS] = reloaded
    reply = await _call(client, type="panel_assistant/panel_backups")
    (panel,) = reply["result"]["panels"]
    assert panel["delete_after"] is not None
    assert [file["digest"] for file in panel["recovery_files"]] == [digest]


@pytest.mark.parametrize(
    "orphan",
    [
        "raw-only",
        "old-zip-only",
        "old-zip-and-raw",
        "recent-zip-and-raw",
        "raw-before-zip-import",
        "zip-due-after-raw",
        "removed",
    ],
)
async def test_startup_preserves_raw_orphans_independently_of_legacy_zip_age(
    hass: HomeAssistant,
    hass_ws_client: Any,
    freezer: FrozenDateTimeFactory,
    orphan: str,
) -> None:
    assert await async_setup_component(hass, "websocket_api", {})
    panel_backup_ws.async_setup_panel_backup_ws(hass)
    admin = await hass_ws_client(hass)
    freezer.move_to("2026-11-18T00:00:00Z")
    entry_id = "retired"
    directory = Path(hass.config.path(DOMAIN, "backups"))
    has_raw = orphan != "old-zip-only"
    if orphan not in {"raw-only", "raw-before-zip-import"}:
        stamp = {
            "recent-zip-and-raw": "20261113T000000Z",
            "zip-due-after-raw": "20261119T000000Z",
        }.get(orphan, "20261014T000000Z")
        await hass.async_add_executor_job(
            _legacy, directory, entry_id, stamp, _archive("synthetic")
        )

    def seed_sqlite() -> Path:
        recovery = directory / "recovery" / entry_id
        recovery.mkdir(parents=True, exist_ok=True)
        source = recovery / "raw.sqlite"
        with closing(sqlite3.connect(source)) as db, db:
            db.execute("PRAGMA user_version=7")
            db.execute("CREATE TABLE settings (name TEXT)")
        destination = source.with_name(
            sha256(source.read_bytes()).hexdigest() + ".sqlite"
        )
        source.rename(destination)
        return destination

    path = await hass.async_add_executor_job(seed_sqlite) if has_raw else None
    size = (await hass.async_add_executor_job(path.stat)).st_size if path else None
    if orphan == "removed":
        entry = MockConfigEntry(domain=DOMAIN, entry_id=entry_id, unique_id="a" * 64)
        entry.add_to_hass(hass)

    store = await async_setup_panel_backups(hass)

    async def listed() -> list[dict[str, Any]]:
        reply = await _call(admin, type="panel_assistant/panel_backups")
        assert reply["success"], reply
        return reply["result"]["panels"]

    async def reopen():
        hass.data[DOMAIN].pop(DATA_PANEL_BACKUPS)
        return await async_setup_panel_backups(hass)

    if orphan == "removed":
        await hass.config_entries.async_remove(entry_id)
        assert hass.config_entries.async_get_entry(entry_id) is None
        freezer.move_to("2026-11-21T00:00:00Z")
        store = await reopen()

    if orphan == "raw-before-zip-import":
        freezer.move_to("2026-11-21T00:00:00Z")
        await hass.async_add_executor_job(
            _legacy, directory, entry_id, "20261014T000000Z", _archive("synthetic")
        )
        store = await reopen()

    if path is None:
        assert await listed() == []
        return

    (panel,) = await listed()
    assert [(f["digest"], f["size"]) for f in panel["recovery_files"]] == [
        (path.stem, size)
    ]
    assert size is not None and size > 0
    expects_zip = orphan in {"recent-zip-and-raw", "removed", "zip-due-after-raw"}
    assert bool(panel["snapshots"]) is expects_zip
    if orphan == "recent-zip-and-raw":
        assert (panel["removed_at"], panel["delete_after"]) == (
            "2026-11-13T00:00:00Z",
            "2026-12-13T00:00:00Z",
        )
        freezer.move_to("2026-12-12T00:00:00Z")
        store = await reopen()
        (panel,) = await listed()
        assert panel["snapshots"] and panel["recovery_files"]
        freezer.move_to("2026-12-13T00:00:00Z")
        await store.async_prune()
        (panel,) = await listed()
        assert not panel["snapshots"]
        assert [f["digest"] for f in panel["recovery_files"]] == [path.stem]
        assert (panel["removed_at"], panel["delete_after"]) == (
            "2026-11-18T00:00:00Z",
            "2026-12-18T00:00:00Z",
        )
    elif orphan == "zip-due-after-raw":
        assert (panel["removed_at"], panel["delete_after"]) == (
            "2026-11-19T00:00:00Z",
            "2026-12-19T00:00:00Z",
        )
        freezer.move_to("2026-12-18T00:00:00Z")
        store = await reopen()
        (panel,) = await listed()
        assert panel["snapshots"] and not panel["recovery_files"]
        assert panel["delete_after"] == "2026-12-19T00:00:00Z"
        assert not await hass.async_add_executor_job(path.exists)
        freezer.move_to("2026-12-19T00:00:00Z")
        await store.async_prune()
        assert await listed() == []
        return
    else:
        assert (panel["removed_at"], panel["delete_after"]) == (
            "2026-11-18T00:00:00Z",
            "2026-12-18T00:00:00Z",
        )

    freezer.move_to("2026-12-17T00:00:00Z")
    store = await reopen()
    (panel,) = await listed()
    assert panel["delete_after"] == "2026-12-18T00:00:00Z"
    assert [f["digest"] for f in panel["recovery_files"]] == [path.stem]
    assert bool(panel["snapshots"]) is (orphan == "removed")

    freezer.move_to("2026-12-18T00:00:00Z")
    await store.async_prune()
    assert await listed() == []
    assert not await hass.async_add_executor_job(path.exists)


@pytest.mark.parametrize("failure", [None, "iterdir", "rmdir", "unlink"])
async def test_delete_recovery_requires_admin_and_an_unpinned_file(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_read_only_access_token: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: str | None,
) -> None:
    store, admin = await _client(hass, hass_ws_client)
    reader = await hass_ws_client(hass, hass_read_only_access_token)
    entry_id = "one"
    did = "a" * 64
    snapshot = await store.async_add(
        entry_id, _archive("1"), trigger=TRIGGER_MANUAL, reclaim_did=did
    )
    source = tmp_path / "reclaim.sqlite"

    def prepare_sqlite() -> tuple[str, int]:
        with closing(sqlite3.connect(source)) as db, db:
            db.execute("PRAGMA user_version=7")
            db.execute("CREATE TABLE settings (name TEXT)")
        contents = source.read_bytes()
        return sha256(contents).hexdigest(), len(contents)

    digest, size = await hass.async_add_executor_job(prepare_sqlite)
    intent = ReclaimIntent(
        did, snapshot.id, ReclaimArtifact(f"superseded-v7-{'b' * 64}", digest, size)
    )
    command = {
        "type": "panel_assistant/panel_backups/delete",
        "entry_id": entry_id,
        "recovery_digest": digest,
    }

    reply = await _call(reader, **command)
    assert reply["error"]["code"] == "unauthorized"

    sync_started = asyncio.Event()
    release_sync = Event()
    sync_publication = store.recovery_custody.sync_publication

    def pause_sync(path: Path) -> None:
        hass.loop.call_soon_threadsafe(sync_started.set)
        assert release_sync.wait(5), "Test did not release recovery sync"
        sync_publication(path)

    monkeypatch.setattr(store.recovery_custody, "sync_publication", pause_sync)
    publishing = asyncio.create_task(store.async_keep_reclaim(entry_id, intent, source))
    try:
        await asyncio.wait_for(sync_started.wait(), timeout=5)
        reply = await _call(admin, **command)
        assert reply["error"]["code"] == "panel_backup_pinned"
    finally:
        release_sync.set()
        await publishing

    reply = await _call(admin, **command)
    assert not reply["success"], reply
    assert reply["error"]["code"] == "panel_backup_pinned"

    await store.async_finish_reclaim(
        entry_id, intent, "reclaimed", reclaimed_bytes=size
    )
    if failure is None:
        reply = await _call(admin, **command)
    else:
        dest = Path(
            hass.config.path(
                DOMAIN, "backups", "recovery", entry_id, f"{digest}.sqlite"
            )
        )
        denied_path = dest if failure == "unlink" else dest.parent
        original = getattr(Path, failure)

        def denied(path: Path, *args: Any, **kwargs: Any):
            if path == denied_path:
                raise PermissionError(
                    13, "test denied recovery filesystem operation", path
                )
            return original(path, *args, **kwargs)

        with monkeypatch.context() as faults:
            faults.setattr(Path, failure, denied)
            reply = await _call(admin, **command)
        if failure == "unlink":
            assert not reply["success"], reply
            assert await hass.async_add_executor_job(dest.is_file)
            reply = await _call(admin, **command)
    assert reply["success"], reply
    state = await _call(admin, type="panel_assistant/panel_backups")
    (panel,) = state["result"]["panels"]
    assert not panel["recovery_files"]
    assert [record["id"] for record in panel["snapshots"]] == [snapshot.id]
    reply = await _call(admin, **command)
    assert reply["error"]["code"] == "panel_backup_not_found"


async def test_only_an_administrator_sees_or_changes_backups(
    hass: HomeAssistant, hass_ws_client: Any, hass_read_only_access_token: str
) -> None:
    _, client = await _client(hass, hass_ws_client, hass_read_only_access_token)
    for message in (
        {"type": "panel_assistant/panel_backups"},
        {
            "type": "panel_assistant/panel_backups/delete",
            "entry_id": "x",
            "snapshot_id": "y",
        },
    ):
        reply = await _call(client, **message)
        assert reply["success"] is False
        assert reply["error"]["code"] == "unauthorized"


async def test_back_up_now_keeps_a_manual_snapshot(
    hass: HomeAssistant, hass_ws_client: Any
) -> None:
    store, client = await _client(hass, hass_ws_client)
    taken = AsyncMock(return_value=(_archive("m"), None))

    with patch.object(
        panel_backup_ws, "_backup_of", return_value=_carrier(taken, "did:one")
    ):
        reply = await _call(
            client, type="panel_assistant/panel_backups/back_up", entry_id="one"
        )

    assert reply["success"], reply
    snapshot = store.snapshots("one")[0]
    assert snapshot.trigger == TRIGGER_MANUAL
    assert store.reclaim_discovery("one") == ("did:one", snapshot.id)


async def test_a_failed_back_up_now_says_why_and_keeps_nothing(
    hass: HomeAssistant, hass_ws_client: Any
) -> None:
    store, client = await _client(hass, hass_ws_client)
    taken = AsyncMock(side_effect=OSError("panel gone"))

    with patch.object(panel_backup_ws, "_backup_of", return_value=_carrier(taken)):
        reply = await _call(
            client, type="panel_assistant/panel_backups/back_up", entry_id="one"
        )

    assert reply["success"] is False
    assert reply["error"]["code"] == "panel_backup_failed"
    assert store.snapshots("one") == []


async def test_delete_removes_one_snapshot(
    hass: HomeAssistant, hass_ws_client: Any
) -> None:
    store, client = await _client(hass, hass_ws_client)
    snapshot = await store.async_add("one", _archive("1"), trigger=TRIGGER_SCHEDULED)

    reply = await _call(
        client,
        type="panel_assistant/panel_backups/delete",
        entry_id="one",
        snapshot_id=snapshot.id,
    )
    assert reply["success"], reply
    assert store.snapshots("one") == []
    missing = await _call(
        client,
        type="panel_assistant/panel_backups/delete",
        entry_id="one",
        snapshot_id=snapshot.id,
    )
    assert missing["error"]["code"] == "panel_backup_not_found"


async def test_a_preview_changes_nothing_and_takes_no_snapshot(
    hass: HomeAssistant, hass_ws_client: Any
) -> None:
    store, client = await _client(hass, hass_ws_client)
    snapshot = await store.async_add("one", _archive("1"), trigger=TRIGGER_SCHEDULED)
    restore = AsyncMock(return_value={"ok": True, "dry_run": True})
    backup = AsyncMock()

    with (
        patch.object(panel_backup_ws, "_restore_of", return_value=restore),
        patch.object(panel_backup_ws, "_backup_of", return_value=_carrier(backup)),
    ):
        reply = await _call(
            client,
            type="panel_assistant/panel_backups/restore",
            entry_id="one",
            source_entry_id="one",
            snapshot_id=snapshot.id,
            dry_run=True,
        )

    assert reply["success"], reply
    assert reply["result"] == {"ok": True, "dry_run": True}
    backup.assert_not_awaited()
    sent, kwargs = restore.await_args
    assert archive_entries(sent[0]) == archive_entries(_archive("1"))
    assert kwargs == {"dry_run": True}
    assert len(store.snapshots("one")) == 1


async def test_a_restore_onto_a_replacement_waits_then_uses_the_native_session(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    from .test_management import _http_blocked
    from .test_session_update import NEW, FakePanel
    from .test_upgrade_repairs import CURRENT, _entry, _set_up

    entry = _entry(hass, hass_read_only_user.id, data={CONF_SESSION_WRITES: True})
    await _set_up(hass, entry, CURRENT)
    store = async_get_panel_backups(hass)
    assert store is not None
    source_archive = _archive("1")
    source = await store.async_add("old", source_archive, trigger=TRIGGER_SCHEDULED)
    await store.async_mark_removed("old", "Retired panel")
    client = await hass_ws_client(hass)
    command = {
        "type": "panel_assistant/panel_backups/restore",
        "entry_id": entry.entry_id,
        "source_entry_id": "old",
        "snapshot_id": source.id,
        "dry_run": False,
    }
    panel = FakePanel(hass, hass_ws_client, hass_client, hass_read_only_access_token)
    fetched: list[bytes] = []
    saved_before_restore: list[bytes] = []

    async def restore(args: dict[str, Any]) -> list[tuple[str, None, dict[str, str]]]:
        assert args["dry_run"] == "0"
        response = await panel.http.get(args["blob"]["url"])
        assert response.status == 200
        fetched.append(await response.read())
        for snapshot in store.snapshots(entry.entry_id):
            if snapshot.trigger == TRIGGER_BEFORE_RESTORE:
                saved_before_restore.append(
                    await store.async_archive(entry.entry_id, snapshot.id)
                )
        return [("applied", None, {"status": "started"})]

    panel.answers["restore"] = restore
    with (
        _http_blocked(),
        patch.object(
            HaPaneldClient,
            "_async_post_bounded",
            AsyncMock(side_effect=CannotConnectError),
        ) as direct_post,
    ):
        waiting = await _call(client, **command)
        assert waiting["error"]["code"] == "panel_not_connected"
        assert store.snapshots(entry.entry_id) == []

        await panel.connect(NEW)
        try:
            reply = await _call(client, **command)
        finally:
            await panel.close()

    direct_post.assert_not_awaited()
    assert reply["success"], reply
    assert reply["result"] == {"status": "started"}
    assert [archive_entries(archive) for archive in fetched] == [
        archive_entries(source_archive)
    ]
    assert [archive_entries(archive) for archive in saved_before_restore] == [
        archive_entries(panel.backup)
    ]
    assert store.log(entry.entry_id)[0]["event"] == "restore_started"


@pytest.fixture
async def restorable(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> AsyncIterator[SimpleNamespace]:
    """A connected panel, a kept snapshot, and the owner's command to restore it."""
    from .test_management import _http_blocked
    from .test_session_update import NEW, FakePanel
    from .test_upgrade_repairs import CURRENT, _entry, _set_up

    entry = _entry(hass, hass_read_only_user.id, data={CONF_SESSION_WRITES: True})
    await _set_up(hass, entry, CURRENT)
    store = async_get_panel_backups(hass)
    assert store is not None
    source = await store.async_add("old", _archive("1"), trigger=TRIGGER_SCHEDULED)
    client = await hass_ws_client(hass)
    panels: list[Any] = []

    async def connect() -> Any:
        panel = FakePanel(
            hass, hass_ws_client, hass_client, hass_read_only_access_token
        )
        await panel.connect(NEW)
        panels.append(panel)
        return panel

    async def restore(*, dry_run: bool = False) -> dict[str, Any]:
        return await _call(
            client,
            type="panel_assistant/panel_backups/restore",
            entry_id=entry.entry_id,
            source_entry_id="old",
            snapshot_id=source.id,
            dry_run=dry_run,
        )

    with _http_blocked():
        yield SimpleNamespace(
            entry=entry,
            store=store,
            panel=await connect(),
            connect=connect,
            restore=restore,
        )
        for panel in panels:
            await panel.close()


def _finished_restore(status: str) -> dict[str, Any]:
    """The panel's install status once a restore has run to its end."""
    message, code, config, rollback = {
        "succeeded": ("Restore completed", "restore-completed", "succeeded", None),
        # One live setting was refused, so every setting was put back.
        "failed": ("Restore failed", "restore-failed", "rolled_back", "rolled_back"),
        # The same refusal, after the backup's own wake word was already imported.
        "partial": (
            "Restore partially completed",
            "restore-partial",
            "rolled_back",
            "rolled_back",
        ),
    }[status]
    result: dict[str, Any] = {
        "status": status,
        "config": {"status": config, "items": 3},
    }
    if status == "partial":
        result["wake_words"] = {"status": "succeeded", "items": 1}
    if rollback is not None:
        result["rollback"] = {"status": rollback}
    return {
        "running": False,
        "component": "Restore",
        "message": message,
        "restore_interrupted": False,
        "presentation": {"code": code, "params": {}},
        "result": result,
    }


@pytest.mark.parametrize(
    ("ended", "event"),
    [
        ("succeeded", "restored"),
        ("failed", "restore_failed"),
        ("partial", "restore_partial"),
    ],
)
async def test_a_restore_that_did_not_finish_well_is_told_apart_from_a_good_one(
    hass: HomeAssistant, restorable: Any, ended: str, event: str
) -> None:
    """The owner sees the actual result, including rollback and partial import."""
    panel = restorable.panel
    panel.restore_answer = ("applied", None, {"status": "started"})
    results = [{"running": True, "component": "Restore"}]

    async def install_status(_args: Any) -> list[Any]:
        return [
            ("applied", None, results.pop() if results else _finished_restore(ended))
        ]

    panel.answers["install.status"] = install_status
    with patch.object(panel_backup_ws, "_RESTORE_POLL_SECONDS", 0):
        reply = await restorable.restore()
    assert reply["result"] == {"status": "started", "ended": ended}
    assert restorable.store.log(restorable.entry.entry_id)[0]["event"] == event
    assert not panel_operation_active(hass, restorable.entry.entry_id)


@pytest.mark.parametrize(
    "mode", ["timeout", "unrelated", "unknown", "reconnect", "restart", "replacement"]
)
async def test_only_the_same_panel_can_report_the_restore_result(
    hass: HomeAssistant, restorable: Any, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    from .test_transport import HELLO, OTHER_DID

    panel, entry = restorable.panel, restorable.entry
    panel.restore_answer = ("applied", None, {"status": "started"})
    panel.install = {"running": True, "component": "Restore"}
    if mode == "unrelated":
        panel.restore_answer = (
            "applied",
            None,
            {"status": "started", "ended": "succeeded"},
        )
        panel.install = {
            **_finished_restore("succeeded"),
            "component": "Restore preview",
        }
    if mode == "unknown":
        panel.install = {
            **_finished_restore("succeeded"),
            "result": {"status": "future"},
        }

    monkeypatch.setattr(panel_backup_ws, "_RESTORE_POLL_SECONDS", 0.01)
    disconnect = mode in ("reconnect", "restart", "replacement")
    if mode == "timeout":
        monkeypatch.setattr(panel_backup_ws, "BACKUP_TIMEOUT_SECONDS", 0.1)
    async with asyncio.timeout(10):
        if disconnect:
            reading, _ = panel.pause("install.status")
        pending = asyncio.create_task(restorable.restore())
        if disconnect:
            await reading.wait()
            assert panel_operation_active(hass, entry.entry_id)
            await panel.close()
            if mode == "replacement":
                assert adopt_moved_identity(hass, entry, OTHER_DID, reload=False)
                monkeypatch.setitem(HELLO, "did", OTHER_DID)
            again = await restorable.connect()
            if mode != "restart":  # An app restart clears the in-memory result.
                again.install = _finished_restore("partial")
        reply = await pending
        if disconnect:
            assert "restore" not in again.ops
    assert panel.ops.count("restore") == 1
    assert not panel_operation_active(hass, entry.entry_id)
    if mode == "reconnect":
        assert reply["result"] == {"status": "started", "ended": "partial"}
    else:
        assert reply["result"] == {"status": "started"}
        assert restorable.store.log(entry.entry_id)[0]["event"] == "restore_started"


def _then(
    call: Callable[..., Awaitable[Any]], act: Callable[[], Awaitable[Any]]
) -> Callable[..., Awaitable[Any]]:
    """Do the real call, then ``act`` before its caller goes on."""

    async def wrapped(*args: Any, **kwargs: Any) -> Any:
        result = await call(*args, **kwargs)
        await act()
        return result

    return wrapped


async def test_a_restore_never_lands_on_a_panel_that_took_over_after_the_snapshot(
    hass: HomeAssistant, restorable: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kept snapshot is the old panel's, so the new one must not be changed."""
    from .test_transport import HELLO, OTHER_DID

    entry, store = restorable.entry, restorable.store
    replacements: list[Any] = []

    async def take_over() -> None:
        assert adopt_moved_identity(hass, entry, OTHER_DID, reload=False)
        monkeypatch.setitem(HELLO, "did", OTHER_DID)
        replacements.append(await restorable.connect())
        session = async_get_sessions(hass).get(entry.entry_id)
        assert session is not None and session.did == OTHER_DID

    with patch.object(store, "async_add", _then(store.async_add, take_over)):
        reply = await restorable.restore()

    (replacement,) = replacements
    assert "restore" not in restorable.panel.ops + replacement.ops
    assert reply["error"]["code"] == "panel_not_connected"
    assert [s.trigger for s in store.snapshots(entry.entry_id)] == [
        TRIGGER_BEFORE_RESTORE
    ]
    assert "restored" not in [row["event"] for row in store.log(entry.entry_id)]


async def test_a_reconnect_after_the_snapshot_needs_the_restore_asked_for_again(
    restorable: Any,
) -> None:
    store = restorable.store
    reconnected: list[Any] = []

    async def reconnect() -> None:
        reconnected.append(await restorable.connect())

    with patch.object(store, "async_add", _then(store.async_add, reconnect)):
        refused = await restorable.restore()

    (panel,) = reconnected
    assert "restore" not in restorable.panel.ops + panel.ops
    assert refused["error"]["code"] == "panel_not_connected"

    again = await restorable.restore()
    assert again["success"], again
    assert panel.ops.count("restore") == 1


@pytest.mark.parametrize("dry_run", [False, True])
async def test_a_reconnect_while_the_archive_is_prepared_sends_nothing(
    hass: HomeAssistant, restorable: Any, dry_run: bool
) -> None:
    blobs = async_get_blobs(hass)
    reconnected: list[Any] = []

    async def reconnect() -> None:
        reconnected.append(await restorable.connect())

    with patch.object(blobs, "async_download", _then(blobs.async_download, reconnect)):
        reply = await restorable.restore(dry_run=dry_run)

    (panel,) = reconnected
    assert "restore" not in restorable.panel.ops + panel.ops
    assert reply["error"]["code"] == "panel_not_connected"


async def test_a_restore_with_no_session_keeps_no_snapshot(
    hass: HomeAssistant, hass_ws_client: Any, hass_read_only_user: Any
) -> None:
    """An older panel still backs up over HTTP, but nothing could be restored."""
    from .test_upgrade_repairs import CURRENT, _entry, _set_up

    entry = _entry(hass, hass_read_only_user.id)
    await _set_up(hass, entry, CURRENT)
    store = async_get_panel_backups(hass)
    assert store is not None
    source = await store.async_add("old", _archive("1"), trigger=TRIGGER_SCHEDULED)
    client = await hass_ws_client(hass)

    with patch.object(
        HaPaneldClient, "async_backup_panel", AsyncMock(return_value=_archive("2"))
    ):
        reply = await _call(
            client,
            type="panel_assistant/panel_backups/restore",
            entry_id=entry.entry_id,
            source_entry_id="old",
            snapshot_id=source.id,
            dry_run=False,
        )

    assert reply["error"]["code"] == "panel_not_connected"
    assert store.snapshots(entry.entry_id) == []


async def test_a_restore_is_refused_when_the_target_cannot_be_backed_up_first(
    hass: HomeAssistant, hass_ws_client: Any
) -> None:
    store, client = await _client(hass, hass_ws_client)
    source = await store.async_add("one", _archive("1"), trigger=TRIGGER_SCHEDULED)
    restore = AsyncMock()

    with (
        patch.object(panel_backup_ws, "_restore_of", return_value=restore),
        patch.object(
            panel_backup_ws,
            "_backup_of",
            return_value=_carrier(AsyncMock(side_effect=OSError())),
        ),
    ):
        reply = await _call(
            client,
            type="panel_assistant/panel_backups/restore",
            entry_id="one",
            source_entry_id="one",
            snapshot_id=source.id,
            dry_run=False,
        )

    assert reply["error"]["code"] == "panel_backup_failed"
    restore.assert_not_awaited()


@pytest.mark.parametrize(
    "refusal,code",
    [
        ("insufficient-storage", "panel_storage_full"),
        ("restore failed", "panel_restore_failed"),
    ],
)
async def test_a_panel_without_room_for_a_restore_is_told_apart(
    hass: HomeAssistant, hass_ws_client: Any, refusal: str, code: str
) -> None:
    store, client = await _client(hass, hass_ws_client)
    source = await store.async_add("one", _archive("1"), trigger=TRIGGER_SCHEDULED)
    restore = AsyncMock(side_effect=PanelRestoreRefusedError(refusal))

    with patch.object(panel_backup_ws, "_restore_of", return_value=restore):
        reply = await _call(
            client,
            type="panel_assistant/panel_backups/restore",
            entry_id="one",
            source_entry_id="one",
            snapshot_id=source.id,
            dry_run=True,
        )

    assert reply["error"]["code"] == code


async def test_a_restore_onto_a_panel_with_no_session_says_so(
    hass: HomeAssistant, hass_ws_client: Any
) -> None:
    store, client = await _client(hass, hass_ws_client)
    source = await store.async_add("one", _archive("1"), trigger=TRIGGER_SCHEDULED)

    reply = await _call(
        client,
        type="panel_assistant/panel_backups/restore",
        entry_id="one",
        source_entry_id="one",
        snapshot_id=source.id,
        dry_run=True,
    )

    assert reply["error"]["code"] == "panel_not_connected"


async def test_a_change_to_the_store_tells_open_sidebars(hass: HomeAssistant) -> None:
    from homeassistant.helpers.dispatcher import async_dispatcher_connect

    from custom_components.panel_assistant.transport_sessions import SIGNAL_SIDEBAR

    topics: list[str | None] = []
    async_dispatcher_connect(hass, SIGNAL_SIDEBAR, lambda _e, t: topics.append(t))
    store = await async_setup_panel_backups(hass)
    await store.async_add("one", _archive("1"), trigger=TRIGGER_SCHEDULED)
    await hass.async_block_till_done()
    assert "backups" in topics


async def test_back_up_now_for_a_panel_that_is_not_set_up_keeps_nothing(
    hass: HomeAssistant, hass_ws_client: Any
) -> None:
    """A removed panel listed for its kept backups cannot be backed up again."""
    store, client = await _client(hass, hass_ws_client)
    await store.async_add("gone", _archive("1"), trigger=TRIGGER_SCHEDULED)
    await store.async_mark_removed("gone", "Retired panel")

    reply = await _call(
        client, type="panel_assistant/panel_backups/back_up", entry_id="gone"
    )

    assert reply["error"]["code"] == "panel_backup_failed"
    assert len(store.snapshots("gone")) == 1


async def test_a_restore_refused_because_the_panel_is_busy_says_so(
    hass: HomeAssistant, hass_ws_client: Any
) -> None:
    from custom_components.panel_assistant.client_errors import UpdateBusyError

    store, client = await _client(hass, hass_ws_client)
    source = await store.async_add("one", _archive("1"), trigger=TRIGGER_SCHEDULED)

    with patch.object(
        panel_backup_ws,
        "_restore_of",
        return_value=AsyncMock(side_effect=UpdateBusyError),
    ):
        reply = await _call(
            client,
            type="panel_assistant/panel_backups/restore",
            entry_id="one",
            source_entry_id="one",
            snapshot_id=source.id,
            dry_run=True,
        )

    assert reply["error"]["code"] == "panel_busy"


async def test_a_panel_busy_before_a_restore_or_back_up_now_says_so(
    hass: HomeAssistant, hass_ws_client: Any
) -> None:
    """The before-restore backup and Back up now meet a busy panel too."""
    from custom_components.panel_assistant.client_errors import UpdateBusyError

    store, client = await _client(hass, hass_ws_client)
    source = await store.async_add("one", _archive("1"), trigger=TRIGGER_SCHEDULED)
    restore = AsyncMock()
    busy = AsyncMock(side_effect=UpdateBusyError)

    with (
        patch.object(panel_backup_ws, "_restore_of", return_value=restore),
        patch.object(panel_backup_ws, "_backup_of", return_value=_carrier(busy)),
    ):
        applied = await _call(
            client,
            type="panel_assistant/panel_backups/restore",
            entry_id="one",
            source_entry_id="one",
            snapshot_id=source.id,
            dry_run=False,
        )
        now = await _call(
            client, type="panel_assistant/panel_backups/back_up", entry_id="one"
        )

    assert applied["error"]["code"] == "panel_busy"
    assert now["error"]["code"] == "panel_busy"
    restore.assert_not_awaited()
    assert [s.id for s in store.snapshots("one")] == [source.id]
