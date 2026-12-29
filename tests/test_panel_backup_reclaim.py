"""A scheduled backup only reclaims after both recovery copies can be reopened."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import tarfile
from contextlib import closing
from datetime import timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any
from zipfile import ZipFile

import pytest
from homeassistant.components.backup.manager import CoreBackupReaderWriter
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import (
    async_remove_entry,
    panel_backup_durability,
    panel_backup_reclaim,
    panel_backup_recovery,
    panel_backup_ws,
    transport,
    transport_sessions,
)
from custom_components.panel_assistant import (
    backup as backup_platform,
)
from custom_components.panel_assistant.blob import BLOB_PATH, async_get_blobs
from custom_components.panel_assistant.const import CONF_TRANSPORT_USER_ID, DOMAIN
from custom_components.panel_assistant.panel_backup import (
    REMOVED_PANEL_DAYS,
    STORE_KEY,
    TRIGGER_MANUAL,
    async_setup_panel_backups,
)
from custom_components.panel_assistant.panel_backup_archive import (
    PanelBackupPinnedError,
)
from custom_components.panel_assistant.panel_backup_sweep import (
    async_sweep_panel_backups,
)
from custom_components.panel_assistant.runtime import DATA_PANEL_BACKUPS
from tests.test_repair_links import assert_repair_links
from tests.test_transport import entry as entry

from .patch_bindings import set_everywhere

DID = "d" * 64
FINGERPRINT = "a" * 64


# Refusals emitted by Android's managed restore after checking the fetched blob.
_ARCHIVE_REFUSALS = {
    "restore-not-panel-backup": "not a Panel Assistant backup",
    "restore-passphrase-required": "this bundle is encrypted — enter its passphrase",
    "restore-passphrase-or-bundle-invalid": "wrong passphrase or corrupt bundle",
    "restore-legacy-too-large": (
        "legacy backup is too large; create a new backup before restoring"
    ),
    "restore-config-missing": "backup contains no config object",
    "restore-schema-missing": "backup contains no valid schema",
    "restore-config-invalid": "invalid backup config",
    "restore-entity-object-invalid": "invalid entity_state object",
    "restore-profiles-object-invalid": "invalid profiles object",
    "restore-companion-section-invalid": "Invalid Companion restore section",
    "restore-state-object-invalid": "invalid state object",
    "restore-archive-metadata-invalid": "invalid backup archive metadata",
    "restore-archive-entries-invalid": (
        "backup archive contains missing or unexpected files"
    ),
    "restore-entity-state-invalid": "invalid owner-scoped entity state",
    "restore-entity-owner-missing": "entity state is missing its owner namespace",
    "restore-app-state-invalid": "invalid app_state payload",
    "restore-profile-archive-invalid": "invalid profile archive entry",
    "restore-profile-catalog-invalid": "invalid profile catalog",
    "companion-payload-invalid": "invalid Companion restore section",
}
_ARCHIVE_REFUSALS_WITHOUT_PRESENTATION = {
    "bundle-too-large": "bundle-too-large",
    "invalid-dashboard-ignored-findings": "invalid dashboard ignored findings",
    "invalid-owner-choices": "invalid owner choices",
}


def _archive_refusal(code: str) -> transport_sessions.CommandOutcome:
    if code in _ARCHIVE_REFUSALS_WITHOUT_PRESENTATION:
        return transport_sessions.CommandOutcome(
            "refused",
            "invalid_value",
            {"ok": False, "error": _ARCHIVE_REFUSALS_WITHOUT_PRESENTATION[code]},
        )
    return transport_sessions.CommandOutcome(
        "refused",
        "invalid_value",
        {
            "ok": False,
            "error": _ARCHIVE_REFUSALS[code],
            "presentation": {"code": code, "params": {}},
        },
    )


@pytest.fixture
def hass_storage() -> dict[str, Any]:
    """Use files for the central durability check."""
    return {}


def _archive(
    did: str, *, created: str = "1760000000000", app_state: bool = False
) -> bytes:
    buffer = BytesIO()
    # Android's ConfigVault format for one app-state row.
    row = b"S\tsettings\tlayout\ts\tportrait\t1760000000000"
    state = (
        b"hapaneld-config-vault/1\nsha256:"
        + sha256(row).hexdigest().encode()
        + b"\n"
        + row
    )
    state_entry = "state/app-state.txt"
    state_manifest = {"state": {"entry": state_entry, "size": len(state), "rows": 1}}
    with ZipFile(buffer, "w") as archive:
        archive.writestr(
            "manifest.json",
            json.dumps(
                {
                    "kind": "ha-paneld-backup",
                    "discovery_id": did,
                    "package": "io.panelassistant.android",
                    "panel_id": "example",
                    "created": created,
                    "schema": 19,
                    "config": {"panel_id": "example"},
                    **(state_manifest if app_state else {}),
                    "entity_state": {
                        "instance_key": "",
                        "instance_origin": "",
                        "instance_uuid": "",
                        "dashboard_path": "",
                        "filter_ids_entry": "entity/filter-ids.txt",
                        "filter_ids_size": 0,
                        "filter_enabled": False,
                        "filter_owner": "",
                        "learning_applied": False,
                        "applied_owner": "",
                        "overrides_entry": "entity/overrides.txt",
                        "overrides_size": 0,
                        "override_owner": "",
                    },
                }
            ),
        )
        archive.writestr("entity/filter-ids.txt", "")
        archive.writestr("entity/overrides.txt", "")
        if app_state:
            archive.writestr(state_entry, state)
    return buffer.getvalue()


def _ha_archive_files(hass: HomeAssistant, path: Path) -> dict[str, bytes]:
    CoreBackupReaderWriter(hass)._mkdir_and_generate_backup_contents(
        {}, True, None, path
    )
    with tarfile.open(path) as outer:
        core = outer.extractfile("homeassistant.tar.gz")
        assert core is not None
        with core, tarfile.open(fileobj=core) as archive:
            contents = {}
            for member in archive:
                if member.isfile():
                    file = archive.extractfile(member)
                    assert file is not None
                    with file:
                        contents[member.name] = file.read()
            return contents


@pytest.mark.parametrize(
    "interruption",
    [
        "lost-result",
        "late-commit-applied",
        "late-commit-wrong-size",
        "late-commit-retained",
        "late-commit-retained-with-retry",
        "late-commit-ambiguous",
        "read-only",
        "wrong-owner",
        "denied-preview",
        "partial",
        "fsync-failed",
        "save-failed",
        "unsupported",
        "concurrent",
        "capture-during-ha-backup",
        "slow-inventory",
        "slow-raw-read",
        "slow-raw-read-wrong-token",
        "slow-raw-read-wrong-digest",
        "removed",
        "removed-save-failed",
        "removed-legacy-pending",
        "removed-before-dispatch",
        "removed-after-reservation",
        "removed-at-transport-preflight",
        "removed-after-retry-reservation",
        "removed-after-reservation-canceled",
        "removed-after-send-error",
        "removed-pending-reply",
        "removed-lost-reply",
        "removed-lost-reply-after-save-failure",
        "removed-recovery-inaccessible",
        "newer-settings",
        "newer-settings-missing-raw",
        *(f"newer-settings-{code}" for code in _ARCHIVE_REFUSALS),
        *(f"newer-settings-{code}" for code in _ARCHIVE_REFUSALS_WITHOUT_PRESENTATION),
        "newer-settings-blob-unavailable",
        "newer-settings-restore-unavailable",
        "newer-settings-busy",
        "newer-settings-profile-not-restorable",
        "newer-settings-unknown-archive-diagnostic",
        "newer-settings-ambiguous",
        "newer-settings-blob-mismatch",
        "newer-settings-unrecognized-refusal",
        "newer-settings-unsupported-preview",
        "newer-settings-unknown-preview",
        "newer-settings-preview-io-error",
        "newer-settings-sync-error",
        "newer-settings-staging-entity",
        "newer-settings-staging-app",
        "newer-settings-replacement-busy",
        "newer-settings-replacement-wrong-owner",
        "newer-settings-replacement-sync-error",
        "newer-settings-replacement-changed-bytes",
        "newer-settings-replacement-ha-backup-freeze",
        "newer-settings-replacement-preview-ha-backup-freeze",
        "newer-settings-replacement-sync-ha-backup-freeze",
        "newer-settings-retry-sync-ha-backup-freeze",
        "newer-settings-discovery-advanced-during-sync",
        "missing-raw",
        "corrupt-raw",
        "pending-raw-fsync",
    ],
)
async def test_scheduled_reclaim_reopens_persisted_custody_and_retries_on_unchanged(
    hass: HomeAssistant,
    hass_client: Any,
    hass_admin_user: Any,
    hass_ws_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    request: pytest.FixtureRequest,
    interruption: str,
) -> None:
    database = tmp_path / "previous.sqlite"
    with closing(sqlite3.connect(database)) as sqlite, sqlite:
        sqlite.execute("PRAGMA user_version=7")
        sqlite.execute("CREATE TABLE app_state(key TEXT, value TEXT)")
        sqlite.execute("INSERT INTO app_state VALUES ('layout', 'previous')")
    raw = database.read_bytes()
    digest = sha256(raw).hexdigest()
    artifact = {
        "id": f"superseded-v7-{'b' * 64}",
        "size": len(raw),
        "sha256": digest,
    }
    second = {**artifact, "id": f"superseded-v7-{'c' * 64}"}
    app_state = interruption == "newer-settings-staging-app"
    settings = _archive(
        "e" * 64 if interruption == "wrong-owner" else DID, app_state=app_state
    )
    newer_settings = interruption.startswith("newer-settings")
    previous_snapshot = None
    assert await async_setup_component(hass, "http", {})
    store = await async_setup_panel_backups(hass)
    async_get_blobs(hass)
    client = await hass_client()
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DID,
        state=ConfigEntryState.LOADED,
        data={CONF_TRANSPORT_USER_ID: hass_admin_user.id},
    )
    entry.add_to_hass(hass)
    request.addfinalizer(
        lambda: entry._async_set_state(hass, ConfigEntryState.NOT_LOADED, None)
    )
    entry.runtime_data = SimpleNamespace(coordinator=SimpleNamespace(data=None))
    late_commit = interruption.startswith("late-commit-")
    sent: list[dict[str, Any]] = []
    results: list[int] = []
    manage_outcome = transport_sessions.async_manage_outcome
    removed_after_reservation = interruption in {
        "removed-after-reservation",
        "removed-at-transport-preflight",
        "removed-after-retry-reservation",
        "removed-after-reservation-canceled",
        "removed-after-send-error",
    }
    prior_send = interruption == "removed-after-retry-reservation"
    at_transport = interruption == "removed-at-transport-preflight"
    canceled_reservation = interruption == "removed-after-reservation-canceled"
    send_error = interruption == "removed-after-send-error"

    def send(message: dict[str, Any]) -> None:
        sent.append(message)
        if send_error and message.get("event", {}).get("op") == "backup_reclaim_commit":
            raise OSError("The connection failed after accepting the synthetic frame")

    if late_commit or removed_after_reservation:
        session = transport_sessions.PanelSession(
            entry_id=entry.entry_id,
            did=DID,
            token="synthetic-session",
            connection=SimpleNamespace(
                subscriptions={}, send_message=send, send_result=results.append
            ),
            subscription_id=1,
            user_id=hass_admin_user.id,
            app_version="1.1.0",
            app_version_code=1,
            contract_digest="c" * 64,
            capabilities=frozenset({"management"}),
            descriptors={},
            opened_at=dt_util.utcnow(),
            backup_approval_free=True,
        )
        transport_sessions.async_get_sessions(hass).open(session)
    else:
        session = SimpleNamespace(
            did=DID,
            backup_approval_free=True,
            capabilities=frozenset({"management"}),
        )
        sessions = SimpleNamespace(get=lambda entry_id: session)
        monkeypatch.setattr(
            transport_sessions, "async_get_sessions", lambda _: sessions
        )
        monkeypatch.setattr(
            panel_backup_reclaim, "async_get_sessions", lambda _: sessions
        )
    release_custody = Event()
    custody_started = asyncio.Event()
    replacement_previewed = Event()
    replacement_verified = asyncio.Event()
    hold_outcomes: list[bool] = []
    during_ha_backup = interruption.endswith("-ha-backup-freeze")
    advance_discovery = interruption == "newer-settings-discovery-advanced-during-sync"
    latest_snapshot: str | None = None
    replacement_manifest_digest: str | None = None
    if during_ha_backup or advance_discovery:
        loop = asyncio.get_running_loop()
        verify_raw = store.recovery_custody.verify
        rebuild = store._rebuild
        sync = panel_backup_durability.sync_recovery_point
        hold = store.async_hold

        def pause_verification() -> None:
            loop.call_soon_threadsafe(custody_started.set)
            assert release_custody.wait(15)

        def slow_replacement_verify(*args: Any) -> None:
            replacement = replacement_previewed.is_set()
            if replacement:
                pause_verification()
            verify_raw(*args)
            if replacement:
                loop.call_soon_threadsafe(replacement_verified.set)

        def slow_preview_rebuild(entries: list[dict[str, Any]]) -> bytes:
            replacement = not release_custody.is_set() and any(
                item["sha256"] == replacement_manifest_digest for item in entries
            )
            if replacement:
                pause_verification()
            archive = rebuild(entries)
            if replacement:
                loop.call_soon_threadsafe(replacement_verified.set)
            return archive

        def slow_settings_sync(index: Path, objects: Path, digests: list[str]) -> None:
            replacement = replacement_manifest_digest in digests
            pause_replacement = advance_discovery or interruption.startswith(
                "newer-settings-replacement-"
            )
            should_pause = (
                previous_snapshot is not None
                and not release_custody.is_set()
                and (replacement == pause_replacement)
            )
            if should_pause:
                pause_verification()
            sync(index, objects, digests)
            if should_pause:
                loop.call_soon_threadsafe(replacement_verified.set)

        async def observe_hold(wait: float, limit: float) -> bool:
            acquired = await hold(wait, limit)
            hold_outcomes.append(acquired)
            return acquired

        if interruption == "newer-settings-replacement-ha-backup-freeze":
            monkeypatch.setattr(
                store.recovery_custody, "verify", slow_replacement_verify
            )
        elif interruption == "newer-settings-replacement-preview-ha-backup-freeze":
            monkeypatch.setattr(store, "_rebuild", slow_preview_rebuild)
        else:
            set_everywhere(
                monkeypatch,
                panel_backup_durability,
                "sync_recovery_point",
                slow_settings_sync,
            )
        monkeypatch.setattr(store, "async_hold", observe_hold)
        # The hold should be available immediately while the worker is paused.
        monkeypatch.setattr(backup_platform, "HOOK_WAIT_SECONDS", 0.0)
    capture_during_ha_backup = interruption == "capture-during-ha-backup"
    staged_raw: Path | None = None
    if interruption == "concurrent" or capture_during_ha_backup:
        loop = asyncio.get_running_loop()
        verify_file = panel_backup_recovery._verify_file

        def pause_capture(path: Path, *args: Any, **kwargs: Any) -> None:
            nonlocal staged_raw
            if staged_raw is None:
                staged_raw = path
                loop.call_soon_threadsafe(custody_started.set)
                assert release_custody.wait(10)
            verify_file(path, *args, **kwargs)

        monkeypatch.setattr(panel_backup_recovery, "_verify_file", pause_capture)
    if capture_during_ha_backup:
        hold = store.async_hold

        async def observe_capture_hold(wait: float, limit: float) -> bool:
            acquired = await hold(wait, limit)
            hold_outcomes.append(acquired)
            return acquired

        monkeypatch.setattr(store, "async_hold", observe_capture_hold)
        monkeypatch.setattr(backup_platform, "HOOK_WAIT_SECONDS", 0.0)
    if interruption == "fsync-failed":

        def fail_sync(*_args: Any) -> None:
            raise OSError("backup directory cannot be synchronized")

        set_everywhere(
            monkeypatch, panel_backup_durability, "sync_recovery_point", fail_sync
        )
    if interruption == "save-failed":
        write_data = store._store._async_write_data

        async def refuse_pending_write(data: dict[str, Any]) -> None:
            if data["data"]["panels"][entry.entry_id].get("reclaim"):
                raise OSError("backup index could not write the intent")
            await write_data(data)

        monkeypatch.setattr(store._store, "_async_write_data", refuse_pending_write)

    removed_legacy_pending = interruption == "removed-legacy-pending"
    removed_before_dispatch = interruption == "removed-before-dispatch"
    removal_save_failed = interruption == "removed-lost-reply-after-save-failure"
    lost_reply = interruption.startswith("removed-lost-reply")
    removed_during_commit = interruption == "removed-pending-reply" or lost_reply
    panel_waiting = asyncio.Event()
    finish_command = asyncio.Event()
    reserve_task: asyncio.Task[Any] | None = None
    if canceled_reservation:
        begin_commit = store.async_begin_reclaim_commit
        write_index = store._store._async_write_data

        async def capture_reservation(*args: Any, **kwargs: Any) -> str | None:
            nonlocal reserve_task
            reserve_task = asyncio.current_task()
            return await begin_commit(*args, **kwargs)

        async def pause_reserved_write(data: dict[str, Any]) -> None:
            panel = data["data"]["panels"][entry.entry_id]
            if panel.get("reclaim_dispatched") and not panel_waiting.is_set():
                panel_waiting.set()
                await finish_command.wait()
            await write_index(data)

        monkeypatch.setattr(store, "async_begin_reclaim_commit", capture_reservation)
        monkeypatch.setattr(store._store, "_async_write_data", pause_reserved_write)
    elif removed_after_reservation and not (at_transport or send_error):
        begin_commit = store.async_begin_reclaim_commit
        reservations = 0

        async def pause_after_reservation(*args: Any, **kwargs: Any) -> str | None:
            nonlocal reservations
            group = await begin_commit(*args, **kwargs)
            assert group is not None
            reservations += 1
            if reservations > int(prior_send):
                panel_waiting.set()
                await finish_command.wait()
            return group

        monkeypatch.setattr(
            store, "async_begin_reclaim_commit", pause_after_reservation
        )
    requests: list[str] = []
    previews: list[str] = []
    commits: dict[str, int] = {}
    slow_raw_read = interruption.startswith("slow-raw-read")
    slow_raw_uploads: list[str] = []
    older_refusal = _archive_refusal("restore-config-invalid")
    refusal_code = interruption.removeprefix("newer-settings-")
    if (
        refusal_code in _ARCHIVE_REFUSALS
        or refusal_code in _ARCHIVE_REFUSALS_WITHOUT_PRESENTATION
    ):
        older_refusal = _archive_refusal(refusal_code)
    unresolved_replies = {
        "newer-settings-ambiguous": transport_sessions.CommandOutcome(
            "failed", "invalid_value", older_refusal.result
        ),
        "newer-settings-blob-mismatch": transport_sessions.CommandOutcome(
            "refused", "invalid_value", {"ok": False, "error": "blob-mismatch"}
        ),
        "newer-settings-blob-unavailable": transport_sessions.CommandOutcome(
            "refused", "failed", {"ok": False, "error": "blob-unavailable"}
        ),
        "newer-settings-restore-unavailable": transport_sessions.CommandOutcome(
            "refused",
            "hardware_unavailable",
            {
                "ok": False,
                "error": "profile catalog restore is unavailable",
                "presentation": {
                    "code": "restore-profile-restore-unavailable",
                    "params": {},
                },
            },
        ),
        "newer-settings-busy": transport_sessions.CommandOutcome(
            "refused", "failed", {"status": "busy"}
        ),
        "newer-settings-profile-not-restorable": transport_sessions.CommandOutcome(
            "refused",
            "invalid_value",
            {
                "ok": False,
                "error": "profile catalog is not restorable",
                "presentation": {
                    "code": "restore-profile-catalog-not-restorable",
                    "params": {},
                },
            },
        ),
        "newer-settings-unknown-archive-diagnostic": transport_sessions.CommandOutcome(
            "refused",
            "invalid_value",
            {
                "ok": False,
                "error": "unknown restore diagnostic",
                "presentation": {
                    "code": "restore-future-section-invalid",
                    "params": {},
                },
            },
        ),
        "newer-settings-unrecognized-refusal": transport_sessions.CommandOutcome(
            "refused", "invalid_value", {"ok": False, "error": "invalid-request"}
        ),
        "newer-settings-unsupported-preview": transport_sessions.CommandOutcome(
            "refused", "unsupported"
        ),
        # A panel app without the preview request answers it as unknown.
        "newer-settings-unknown-preview": transport_sessions.CommandOutcome(
            "refused", "unknown_command"
        ),
    }
    staging_codes = {
        "newer-settings-staging-entity": "restore-entity-state-invalid",
        "newer-settings-staging-app": "restore-app-state-invalid",
    }
    staging_code = staging_codes.get(interruption)
    replacement_refusal = None
    if staging_code is not None:
        # Android uses the same planning diagnostic when local staging fails.
        older_refusal = replacement_refusal = _archive_refusal(staging_code)
    elif interruption == "newer-settings-replacement-busy":
        replacement_refusal = unresolved_replies["newer-settings-busy"]
    replacement_fault = interruption.removeprefix("newer-settings-replacement-")
    post_preview_fault = replacement_fault in {
        "wrong-owner",
        "sync-error",
        "changed-bytes",
    }
    older_during_replacement: list[str] = []
    replace_rebuild_once = False

    if replacement_fault == "changed-bytes":
        rebuild = store._rebuild
        different = _archive(DID, created="1760000002000", app_state=app_state)

        def changed_rebuild(entries: list[dict[str, Any]]) -> bytes:
            nonlocal replace_rebuild_once
            if replace_rebuild_once:
                replace_rebuild_once = False
                return different
            return rebuild(entries)

        monkeypatch.setattr(store, "_rebuild", changed_rebuild)
    unresolved_preview = interruption in unresolved_replies or interruption in {
        "newer-settings-preview-io-error",
        "newer-settings-sync-error",
    }

    sync_failures = 0
    if interruption == "newer-settings-sync-error" or replacement_fault == "sync-error":
        sync_recovery_point = panel_backup_durability.sync_recovery_point

        def fail_retry_sync(index: Path, objects: Path, digests: list[str]) -> None:
            nonlocal sync_failures
            if previous_snapshot is not None and (
                unresolved_preview
                or (post_preview_fault and replacement_manifest_digest in digests)
            ):
                sync_failures += 1
                raise OSError("index could not be synchronized")
            sync_recovery_point(index, objects, digests)

        set_everywhere(
            monkeypatch, panel_backup_durability, "sync_recovery_point", fail_retry_sync
        )

    async def ask(
        _hass: HomeAssistant,
        owner: Any,
        op: str,
        _wait: float,
        **fields: Any,
    ) -> transport_sessions.CommandOutcome:
        nonlocal replace_rebuild_once
        assert owner is session
        assert fields["wait_for_approval"] is False
        requests.append(op)
        args = fields["args"]
        if op in {"backup", "backup_reclaim_read"}:
            data = settings if op == "backup" else raw
            slow_read = op == "backup_reclaim_read" and slow_raw_read
            if op == "backup_reclaim_read":
                assert {key: args[key] for key in artifact} in (artifact, second)
            if slow_read:
                # Android checks expiry after hashing and before opening the upload.
                elapsed_ms = 11_000
                assert fields["deadline_ms"] <= 60_000
                assert _wait > elapsed_ms / 1_000
                if fields["deadline_ms"] < elapsed_ms:
                    return transport_sessions.CommandOutcome("refused", "expired")
            url = f"{BLOB_PATH}{args['blob_token']}"
            kind = "application/zip" if op == "backup" else "application/octet-stream"
            response = await client.put(url, data=data, headers={"Content-Type": kind})
            assert response.status == 200
            receipt_url = url
            receipt_digest = sha256(data).hexdigest()
            if slow_read:
                slow_raw_uploads.append(url)
                if interruption == "slow-raw-read-wrong-token":
                    receipt_url = f"{url}x"
                elif interruption == "slow-raw-read-wrong-digest":
                    receipt_digest = "f" * 64
            return transport_sessions.CommandOutcome(
                "applied",
                None,
                {
                    "blob": {
                        "url": receipt_url,
                        "size": len(data),
                        "sha256": receipt_digest,
                        "type": kind,
                    },
                    "fingerprint": FINGERPRINT,
                },
            )
        if op == "backup_reclaim_inventory":
            if interruption == "slow-inventory":
                # The panel hashes candidate SQLite before returning inventory.
                assert 0 < fields["deadline_ms"] <= 60_000
                if _wait < 31:
                    raise HomeAssistantError(
                        "Inventory reply arrived after HA timed out"
                    )
            if interruption == "unsupported":
                return transport_sessions.CommandOutcome("refused", "unknown_command")
            if interruption == "partial" and not commits:
                return transport_sessions.CommandOutcome(
                    "applied",
                    None,
                    {"artifacts": [artifact, second], "reason": "ambiguous"},
                )
            return transport_sessions.CommandOutcome(
                "applied",
                None,
                {"artifacts": [artifact] if newer_settings or not commits else []},
            )
        if op == "backup_reclaim_preview":
            blob = args["blob"]
            if unresolved_preview and previous_snapshot is not None:
                previous_archive = await store.async_archive(
                    entry.entry_id, previous_snapshot
                )
                if blob["sha256"] == sha256(previous_archive).hexdigest():
                    previews.append(previous_snapshot)
                    if interruption == "newer-settings-preview-io-error":
                        raise OSError("connection closed during preview")
                    return unresolved_replies[interruption]
            response = await client.get(blob["url"])
            assert response.status == 200
            archive = await response.read()
            assert sha256(archive).hexdigest() == blob["sha256"]
            if previous_snapshot is not None and archive == await store.async_archive(
                entry.entry_id, previous_snapshot
            ):
                previews.append(previous_snapshot)
                if latest_snapshot is not None:
                    return unresolved_replies["newer-settings-blob-mismatch"]
                return older_refusal
            snapshot_id = store.snapshots(entry.entry_id)[0].id
            assert archive == await store.async_archive(entry.entry_id, snapshot_id)
            previews.append(snapshot_id)
            if previous_snapshot is not None and (
                replacement_refusal is not None or post_preview_fault
            ):
                reloaded = type(store)(hass)
                await reloaded.async_load()
                older_during_replacement.extend(
                    pending.snapshot_id
                    for pending in reloaded.reclaim_intents(entry.entry_id)
                )
                if replacement_refusal is not None:
                    return replacement_refusal
                replace_rebuild_once = replacement_fault == "changed-bytes"
            if interruption == "denied-preview":
                return older_refusal
            if during_ha_backup and previous_snapshot is not None:
                replacement_previewed.set()
            if removed_before_dispatch:
                panel_waiting.set()
                await finish_command.wait()
            return transport_sessions.CommandOutcome(
                "applied", None, {"ok": True, "dry_run": True}
            )
        assert op == "backup_reclaim_commit"
        assert args in (artifact, second)
        assert interruption != "wrong-owner"
        generation = args["id"]
        commits[generation] = commits.get(generation, 0) + 1
        # The commit caller can reopen both copies from a fresh store and cannot
        # delete the settings point while the durable intent still relies on it.
        reloaded = type(store)(hass)
        await reloaded.async_load()
        snapshot_id = reloaded.snapshots(entry.entry_id)[0].id
        with pytest.raises(PanelBackupPinnedError):
            await reloaded.async_delete(entry.entry_id, snapshot_id)
        path = await hass.async_add_executor_job(
            reloaded.recovery_custody.verified_path, entry.entry_id, digest
        )
        assert await hass.async_add_executor_job(path.read_bytes) == raw
        if at_transport:
            panel_waiting.set()
            await finish_command.wait()
        if late_commit or removed_after_reservation:
            return await manage_outcome(hass, session, op, 0, **fields)
        if removed_during_commit:
            panel_waiting.set()
            await finish_command.wait()
            if lost_reply:
                raise HomeAssistantError(
                    "Connection closed before confirming the result"
                )
            return transport_sessions.CommandOutcome(
                "applied", None, {"status": "reclaimed", "bytes": len(raw)}
            )
        if commits[generation] == 1:
            if interruption == "lost-result":
                raise HomeAssistantError("Connection closed after the delete")
            return transport_sessions.CommandOutcome(
                "applied",
                None,
                {
                    "status": "retained",
                    "bytes": 0,
                    "reason": "read-only-storage",
                },
            )
        return transport_sessions.CommandOutcome(
            "applied",
            None,
            (
                {"status": "absent", "bytes": 0}
                if interruption == "lost-result"
                else {"status": "reclaimed", "bytes": len(raw)}
            ),
        )

    monkeypatch.setattr(transport_sessions, "async_manage_outcome", ask)
    monkeypatch.setattr(panel_backup_reclaim, "async_manage_outcome", ask)
    await async_sweep_panel_backups(hass)
    if (
        late_commit
        or removed_legacy_pending
        or removed_before_dispatch
        or removed_after_reservation
        or removed_during_commit
    ):
        assert await async_setup_component(hass, "websocket_api", {})
        panel_backup_ws.async_setup_panel_backup_ws(hass)
        admin = await hass_ws_client(hass)
        raw_file = Path(
            hass.config.path(
                DOMAIN, "backups", "recovery", entry.entry_id, f"{digest}.sqlite"
            )
        )

        async def delete_raw() -> dict[str, Any]:
            await admin.send_json_auto_id(
                {
                    "type": "panel_assistant/panel_backups/delete",
                    "entry_id": entry.entry_id,
                    "recovery_digest": digest,
                }
            )
            return await admin.receive_json()

        if removed_after_reservation:
            try:
                if prior_send:
                    await hass.async_block_till_done(wait_background_tasks=True)
                    panel_backup_reclaim.async_wake_reclaim(hass, entry.entry_id)
                if send_error:
                    await hass.async_block_till_done(wait_background_tasks=True)
                else:
                    await asyncio.wait_for(panel_waiting.wait(), timeout=5)
                if canceled_reservation:
                    assert reserve_task is not None
                    reserve_task.cancel()
                    finish_command.set()
                    await hass.async_block_till_done(wait_background_tasks=True)
                if at_transport:
                    session.connection.subscriptions.pop(session.subscription_id)()
                entry._async_set_state(hass, ConfigEntryState.NOT_LOADED, None)
                await hass.config_entries.async_remove(entry.entry_id)
                assert hass.config_entries.async_get_entry(entry.entry_id) is None
            finally:
                finish_command.set()
                await hass.async_block_till_done(wait_background_tasks=True)
            assert [event["event"]["op"] for event in sent if "event" in event] == [
                "backup_reclaim_commit"
            ] * int(prior_send or send_error)
            reloaded = type(store)(hass)
            await reloaded.async_load()
            hass.data[DOMAIN][DATA_PANEL_BACKUPS] = reloaded
            reply = await delete_raw()
            if prior_send or send_error:
                assert not reply["success"], reply
                assert reply["error"]["code"] == "panel_backup_pinned"
                assert await hass.async_add_executor_job(raw_file.read_bytes) == raw
            else:
                assert reply["success"], reply
                assert not await hass.async_add_executor_job(raw_file.exists)
            return

        if late_commit:
            await hass.async_block_till_done(wait_background_tasks=True)
            reply = await delete_raw()
            assert not reply["success"], reply
            assert reply["error"]["code"] == "panel_backup_pinned"
            retained = interruption.startswith("late-commit-retained")
            ambiguous = interruption == "late-commit-ambiguous"
            retry = interruption == "late-commit-retained-with-retry"
            if retry:
                panel_backup_reclaim.async_wake_reclaim(hass, entry.entry_id)
                await hass.async_block_till_done(wait_background_tasks=True)
            commands = [
                message["event"]
                for message in sent
                if message.get("event", {}).get("op") == "backup_reclaim_commit"
            ]
            assert len(commands) == 1 + retry
            command = commands[0]
            expected_size = interruption == "late-commit-applied"
            transport.ws_command_result(
                hass,
                session.connection,
                {
                    "type": "panel_assistant/command_result",
                    "id": 2,
                    "session": session.token,
                    "command_id": command["command_id"],
                    "outcome": "applied",
                    "result": (
                        {
                            "status": "retained",
                            "bytes": 0,
                            "reason": "ambiguous" if ambiguous else "read-only-storage",
                        }
                        if retained or ambiguous
                        else {
                            "status": "reclaimed",
                            "bytes": len(raw) if expected_size else len(raw) + 1,
                        }
                    ),
                },
            )
            assert results == [2]
            assert session.recent_outcomes[-1]["late"] is True
            await hass.async_block_till_done(wait_background_tasks=True)
            if retained or ambiguous:
                entry._async_set_state(hass, ConfigEntryState.NOT_LOADED, None)
                await hass.config_entries.async_remove(entry.entry_id)
                assert hass.config_entries.async_get_entry(entry.entry_id) is None
            reply = await delete_raw()
            if expected_size or (retained and not retry):
                assert reply["success"], reply
                assert not await hass.async_add_executor_job(raw_file.exists)
            else:
                assert not reply["success"], reply
                assert reply["error"]["code"] == "panel_backup_pinned"
                assert await hass.async_add_executor_job(raw_file.read_bytes) == raw
            return

        try:
            if removed_legacy_pending:
                await hass.async_block_till_done(wait_background_tasks=True)
                index = Path(hass.config.path(".storage", STORE_KEY))

                def restore_legacy_index() -> None:
                    data = json.loads(index.read_text())
                    panel = data["data"]["panels"][entry.entry_id]
                    assert panel["reclaim"][0]["artifact"] == artifact
                    panel.pop("reclaim_dispatched", None)
                    index.write_text(json.dumps(data))

                await hass.async_add_executor_job(restore_legacy_index)
                store = type(store)(hass)
                await store.async_load()
                hass.data[DOMAIN][DATA_PANEL_BACKUPS] = store
            else:
                await asyncio.wait_for(panel_waiting.wait(), timeout=5)
            entry._async_set_state(hass, ConfigEntryState.NOT_LOADED, None)
            write_data = store._store._async_write_data

            async def fail_removal_marker(data: dict[str, Any]) -> None:
                if data["data"]["panels"][entry.entry_id].get("removed_at"):
                    raise OSError("backup index cannot save the removal marker")
                await write_data(data)

            with monkeypatch.context() as outage:
                if removal_save_failed:
                    outage.setattr(
                        store._store, "_async_write_data", fail_removal_marker
                    )
                await hass.config_entries.async_remove(entry.entry_id)
            assert hass.config_entries.async_get_entry(entry.entry_id) is None
            reply = await delete_raw()
            if removed_before_dispatch:
                assert reply["success"], reply
            else:
                assert not reply["success"], reply
                assert reply["error"]["code"] == "panel_backup_pinned"
                assert await hass.async_add_executor_job(raw_file.read_bytes) == raw
        finally:
            finish_command.set()
            await hass.async_block_till_done(wait_background_tasks=True)
        if removed_before_dispatch:
            assert "backup_reclaim_commit" not in requests
            assert not await hass.async_add_executor_job(raw_file.exists)
            return

        reloaded = type(store)(hass)
        await reloaded.async_load()
        assert reloaded.delete_after(entry.entry_id) is not None
        hass.data[DOMAIN][DATA_PANEL_BACKUPS] = reloaded
        reply = await delete_raw()
        if interruption == "removed-pending-reply":
            assert reply["success"], reply
            assert not await hass.async_add_executor_job(raw_file.exists)
        else:
            assert not reply["success"], reply
            assert reply["error"]["code"] == "panel_backup_pinned"
            assert await hass.async_add_executor_job(raw_file.read_bytes) == raw
            now = dt_util.utcnow()
            with monkeypatch.context() as clock:
                clock.setattr(
                    dt_util, "utcnow", lambda: now + timedelta(days=REMOVED_PANEL_DAYS)
                )
                await reloaded.async_prune()
            assert not await hass.async_add_executor_job(raw_file.exists)
        return
    if interruption == "concurrent":
        try:
            await asyncio.wait_for(custody_started.wait(), timeout=3)
            later_backup = await asyncio.wait_for(
                store.async_add(
                    "other-entry", _archive("f" * 64), trigger=TRIGGER_MANUAL
                ),
                timeout=3,
            )
            assert later_backup.id
        finally:
            release_custody.set()
    if capture_during_ha_backup:
        raw_member = f"data/{DOMAIN}/backups/recovery/{entry.entry_id}/{digest}.sqlite"
        index_member = f"data/.storage/{STORE_KEY}"
        try:
            await asyncio.wait_for(custody_started.wait(), timeout=5)
            await backup_platform.async_pre_backup(hass)
            assert hold_outcomes == [True]

            add = tarfile.TarFile.add
            replace_file = panel_backup_recovery.os.replace
            published = Event()

            def observe_replace(
                source: str | Path, target: str | Path, **kwargs: Any
            ) -> None:
                replace_file(source, target, **kwargs)
                if Path(source) == staged_raw:
                    published.set()

            def add_after_enumerating(
                archive: tarfile.TarFile, name: str, **kwargs: Any
            ) -> None:
                if Path(name) == staged_raw:
                    # If Core sees the staged file, publish it before Core opens it.
                    release_custody.set()
                    assert published.wait(5)
                add(archive, name, **kwargs)

            with monkeypatch.context() as overlap:
                overlap.setattr(tarfile.TarFile, "add", add_after_enumerating)
                overlap.setattr(panel_backup_recovery.os, "replace", observe_replace)
                captured = await hass.async_add_executor_job(
                    _ha_archive_files, hass, tmp_path / "during-capture.tar"
                )
            panel = json.loads(captured[index_member])["data"]["panels"][entry.entry_id]
            assert panel["snapshots"][0]["id"] == store.snapshots(entry.entry_id)[0].id
            assert any(
                name.startswith(f"data/{DOMAIN}/backups/objects/") for name in captured
            )
            assert not any(name.endswith(".partial") for name in captured)
            assert raw_member not in captured
            assert not panel.get("reclaim")
            assert "backup_reclaim_commit" not in requests

            publication_waiting = asyncio.Event()
            acquire = store._lock.acquire

            async def observe_publication_wait() -> bool:
                publication_waiting.set()
                return await acquire()

            with monkeypatch.context() as overlap:
                overlap.setattr(store._lock, "acquire", observe_publication_wait)
                release_custody.set()
                await asyncio.wait_for(publication_waiting.wait(), timeout=5)
                destination = Path(hass.config.path(*raw_member.split("/")[1:]))
                assert not await hass.async_add_executor_job(destination.is_file)
                assert not store.reclaim_intents(entry.entry_id)
                assert "backup_reclaim_commit" not in requests
        finally:
            release_custody.set()
            await backup_platform.async_post_backup(hass)
            await hass.async_block_till_done(wait_background_tasks=True)
        await backup_platform.async_pre_backup(hass)
        try:
            captured = await hass.async_add_executor_job(
                _ha_archive_files, hass, tmp_path / "after-capture.tar"
            )
            assert captured[raw_member] == raw
            panel = json.loads(captured[index_member])["data"]["panels"][entry.entry_id]
            (intent,) = panel["reclaim"]
            assert intent["snapshot_id"] == store.snapshots(entry.entry_id)[0].id
            assert intent["artifact"] == artifact
        finally:
            await backup_platform.async_post_backup(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    if interruption == "unsupported":
        assert requests == ["backup", "backup_reclaim_inventory"]
        assert store.reclaim_activity(entry.entry_id)["reason"] == "unsupported"
        assert store.reclaim_discovery(entry.entry_id) is None
        await store.async_delete(entry.entry_id, store.snapshots(entry.entry_id)[0].id)
        return
    assert requests[:3] == ["backup", "backup_reclaim_inventory", "backup_reclaim_read"]
    if slow_raw_read:
        assert len(slow_raw_uploads) == 1
        if interruption != "slow-raw-read":
            assert "backup_reclaim_preview" not in requests
            assert "backup_reclaim_commit" not in requests
            reloaded = type(store)(hass)
            await reloaded.async_load()
            snapshot_id = reloaded.snapshots(entry.entry_id)[0].id
            assert reloaded.reclaim_intents(entry.entry_id) == []
            assert reloaded.reclaim_discovery(entry.entry_id) == (DID, snapshot_id)
            assert reloaded.reclaim_activity(entry.entry_id)["reason"] == (
                "transfer-failed"
            )
            return
    if interruption in {"wrong-owner", "denied-preview", "fsync-failed", "save-failed"}:
        assert "backup_reclaim_commit" not in requests
        if interruption == "denied-preview":
            snapshot_id = store.snapshots(entry.entry_id)[0].id
            assert store.reclaim_discovery(entry.entry_id) == (DID, snapshot_id)
            assert store.reclaim_activity(entry.entry_id)["reason"] == (
                "central-recovery-unavailable"
            )
            entry.runtime_data.coordinator.data = SimpleNamespace(
                health=SimpleNamespace(version_code=1),
                status=SimpleNamespace(backup_fingerprint=FINGERPRINT),
            )
            await async_sweep_panel_backups(hass)
            await hass.async_block_till_done(wait_background_tasks=True)
            reloaded = type(store)(hass)
            await reloaded.async_load()
            assert reloaded.reclaim_discovery(entry.entry_id) == (DID, snapshot_id)
            assert previews == [snapshot_id, snapshot_id]
            assert "backup_reclaim_commit" not in requests
            with pytest.raises(PanelBackupPinnedError):
                await reloaded.async_delete(entry.entry_id, snapshot_id)
        if interruption == "save-failed":
            reloaded = type(store)(hass)
            await reloaded.async_load()
            assert reloaded.reclaim_intents(entry.entry_id) == []
            assert reloaded.reclaim_discovery(entry.entry_id) is not None
        if interruption in {"wrong-owner", "fsync-failed"}:
            assert (
                store.reclaim_activity(entry.entry_id)["reason"]
                == "central-recovery-unavailable"
            )
        return
    candidates = 2 if interruption == "partial" else 1
    assert requests.count("backup_reclaim_commit") == candidates
    issue_id = f"panel_backup_reclaim_attention_{entry.entry_id}"
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert (issue is not None) == (interruption != "lost-result")
    if issue is not None:
        assert_repair_links(issue)
        assert (
            issue.translation_placeholders["backups_url"]
            == "/panel-assistant/all/backups"
        )
    if interruption.startswith("removed"):
        recovery_dir = Path(
            hass.config.path("panel_assistant", "backups", "recovery", entry.entry_id)
        )
        recovery_file = recovery_dir / f"{digest}.sqlite"
        assert await hass.async_add_executor_job(recovery_file.read_bytes) == raw
        if interruption == "removed-save-failed":
            actual_write = store._store._async_write_data

            async def fail_removal_marker(data: dict[str, Any]) -> None:
                if data["data"]["panels"][entry.entry_id].get("removed_at"):
                    raise OSError("backup index cannot save the removal marker")
                await actual_write(data)

            entry._async_set_state(hass, ConfigEntryState.NOT_LOADED, None)
            with monkeypatch.context() as outage:
                outage.setattr(store._store, "_async_write_data", fail_removal_marker)
                await hass.config_entries.async_remove(entry.entry_id)
            assert hass.config_entries.async_get_entry(entry.entry_id) is None
            assert store.delete_after(entry.entry_id) is None
            store = type(store)(hass)
            await store.async_load()
            assert store.delete_after(entry.entry_id) is not None
        else:
            await async_remove_entry(hass, entry)
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
        assert store.reclaim_intents(entry.entry_id) == []
        now = dt_util.utcnow()
        with monkeypatch.context() as clock:
            clock.setattr(
                dt_util, "utcnow", lambda: now + timedelta(days=REMOVED_PANEL_DAYS - 1)
            )
            await store.async_prune()
            assert store.snapshots(entry.entry_id)
            assert await hass.async_add_executor_job(recovery_file.read_bytes) == raw
            clock.setattr(
                dt_util, "utcnow", lambda: now + timedelta(days=REMOVED_PANEL_DAYS)
            )
            if interruption == "removed-recovery-inaccessible":

                def during_outage(probe):
                    def inaccessible(path, *args, **kwargs):
                        if isinstance(path, (str, Path)) and Path(path) in {
                            recovery_dir.parent,
                            recovery_dir,
                        }:
                            raise PermissionError(
                                13, "recovery root inaccessible", path
                            )
                        return probe(path, *args, **kwargs)

                    return inaccessible

                deadline = store.delete_after(entry.entry_id)
                with monkeypatch.context() as outage:
                    outage.setattr(os, "stat", during_outage(os.stat))
                    outage.setattr(os, "lstat", during_outage(os.lstat))
                    await store.async_prune()
                    assert store.delete_after(entry.entry_id) == deadline
                    store = type(store)(hass)
                    await store.async_load()
                    assert store.delete_after(entry.entry_id) == deadline
                assert (
                    await hass.async_add_executor_job(recovery_file.read_bytes) == raw
                )
                await store.async_prune()
            else:
                await store.async_prune()
        assert not store.snapshots(entry.entry_id)
        assert not await hass.async_add_executor_job(recovery_dir.exists)
        return
    if interruption == "partial":
        assert store.reclaim_discovery(entry.entry_id) is not None
        assert store.reclaim_attention(entry.entry_id) == {artifact["id"], second["id"]}

    entry.runtime_data.coordinator.data = SimpleNamespace(
        health=SimpleNamespace(version_code=1),
        status=SimpleNamespace(backup_fingerprint=FINGERPRINT),
    )
    recapture = interruption in {
        "newer-settings-missing-raw",
        "missing-raw",
        "corrupt-raw",
        "pending-raw-fsync",
    }
    if recapture:
        path = await hass.async_add_executor_job(
            store.recovery_custody.verified_path, entry.entry_id, digest
        )
        if interruption in {"corrupt-raw", "pending-raw-fsync"}:
            corrupt = raw[:-1] + bytes([raw[-1] ^ 1])
            await hass.async_add_executor_job(path.write_bytes, corrupt)
        else:
            await hass.async_add_executor_job(path.unlink)
    if interruption == "pending-raw-fsync":
        sync_directory = panel_backup_recovery._sync_directory

        def fail_raw_directory(directory: Path) -> None:
            if directory == path.parent:
                raise OSError("cannot synchronize the published raw directory")
            sync_directory(directory)

        with monkeypatch.context() as fault:
            fault.setattr(panel_backup_recovery, "_sync_directory", fail_raw_directory)
            for _ in range(2):
                await async_sweep_panel_backups(hass)
                await hass.async_block_till_done(wait_background_tasks=True)
                assert await hass.async_add_executor_job(path.read_bytes) == raw
                assert requests.count("backup_reclaim_read") == 2
                assert requests.count("backup_reclaim_preview") == 1
                assert requests.count("backup_reclaim_commit") == 1
                assert store.reclaim_intents(entry.entry_id)

    if newer_settings:
        previous_snapshot = store.snapshots(entry.entry_id)[0].id
        settings = _archive(
            "e" * 64 if replacement_fault == "wrong-owner" else DID,
            created="1760000001000",
            app_state=app_state,
        )
        with ZipFile(BytesIO(settings)) as archive:
            replacement_manifest_digest = sha256(
                archive.read("manifest.json")
            ).hexdigest()
        entry.runtime_data.coordinator.data.status.backup_fingerprint = "f" * 64
    if interruption == "lost-result":
        store = type(store)(hass)
        await store.async_load()
        hass.data[DOMAIN][DATA_PANEL_BACKUPS] = store
        panel_backup_reclaim.async_follow_reclaim(hass, entry.entry_id)
    else:
        await async_sweep_panel_backups(hass)
    if advance_discovery:
        try:
            await asyncio.wait_for(custody_started.wait(), timeout=10)
            latest = await asyncio.wait_for(
                store.async_add(
                    entry.entry_id,
                    _archive(DID, created="1760000002000"),
                    trigger=TRIGGER_MANUAL,
                    reclaim_did=DID,
                ),
                timeout=5,
            )
            latest_snapshot = latest.id
        finally:
            release_custody.set()
            await hass.async_block_till_done(wait_background_tasks=True)
        assert requests.count("backup_reclaim_commit") == 1
        reloaded = type(store)(hass)
        await reloaded.async_load()
        (pending,) = reloaded.reclaim_intents(entry.entry_id)
        assert pending.snapshot_id == previous_snapshot
        assert reloaded.reclaim_discovery(entry.entry_id) == (DID, latest_snapshot)
        return
    if during_ha_backup:
        try:
            await asyncio.wait_for(custody_started.wait(), timeout=10)
            await backup_platform.async_pre_backup(hass)
            assert hold_outcomes == [True]
            release_custody.set()
            await asyncio.wait_for(replacement_verified.wait(), timeout=10)
            reloaded = type(store)(hass)
            await reloaded.async_load()
            (pending,) = reloaded.reclaim_intents(entry.entry_id)
            assert pending.snapshot_id == previous_snapshot
            replacement = reloaded.snapshots(entry.entry_id)[0].id
            assert reloaded.reclaim_discovery(entry.entry_id) == (DID, replacement)
            assert requests.count("backup_reclaim_commit") == 1
        finally:
            release_custody.set()
            await backup_platform.async_post_backup(hass)
            await hass.async_block_till_done(wait_background_tasks=True)
    else:
        await hass.async_block_till_done(wait_background_tasks=True)
    assert requests.count("backup") == (2 if newer_settings else 1)
    assert requests.count("backup_reclaim_read") == candidates + recapture
    if unresolved_preview:
        assert set(previews) == {previous_snapshot}
        if interruption == "newer-settings-sync-error":
            assert sync_failures > 0
            assert previews == [previous_snapshot]
        else:
            assert len(previews) >= 2
        previews_before_retry = previews.copy()
        assert requests.count("backup_reclaim_commit") == 1
        (pending,) = store.reclaim_intents(entry.entry_id)
        assert pending.snapshot_id == previous_snapshot
        assert store.reclaim_activity(entry.entry_id)["reason"] == (
            "central-recovery-unavailable" if sync_failures else "ambiguous"
        )
        snapshot_id = store.snapshots(entry.entry_id)[0].id
        assert store.reclaim_discovery(entry.entry_id) == (DID, snapshot_id)
        reloaded = type(store)(hass)
        await reloaded.async_load()
        for pinned in (previous_snapshot, snapshot_id):
            assert pinned is not None
            with pytest.raises(PanelBackupPinnedError):
                await reloaded.async_delete(entry.entry_id, pinned)
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
        unresolved_preview = False
        entry.runtime_data.coordinator.data.status.backup_fingerprint = FINGERPRINT
        await async_sweep_panel_backups(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert requests.count("backup") == 2
        assert requests.count("backup_reclaim_read") == candidates
        assert previews == [*previews_before_retry, previous_snapshot, snapshot_id]
    elif replacement_refusal is not None or post_preview_fault:
        assert previous_snapshot is not None
        snapshot_id = store.snapshots(entry.entry_id)[0].id
        assert requests.count("backup_reclaim_commit") == 1
        assert older_during_replacement
        assert set(older_during_replacement) == {previous_snapshot}
        previews_before_retry = previews.copy()
        # Every pass retries the old point before anything else. A pass that runs
        # before the newer settings land refuses only the old point; each later
        # pass also previews the replacement. Scheduling decides how many of the
        # first kind run, so their count is a floor.
        replacements = len(older_during_replacement)
        leading = len(previews) - 2 * replacements
        assert leading >= 1
        refused = [previous_snapshot] * leading
        assert previews == refused + [previous_snapshot, snapshot_id] * replacements
        reloaded = type(store)(hass)
        await reloaded.async_load()
        (pending,) = reloaded.reclaim_intents(entry.entry_id)
        assert pending.snapshot_id == previous_snapshot
        assert reloaded.reclaim_discovery(entry.entry_id) == (DID, snapshot_id)
        path = await hass.async_add_executor_job(
            reloaded.recovery_custody.verified_path, entry.entry_id, digest
        )
        assert await hass.async_add_executor_job(path.read_bytes) == raw
        for pinned in (previous_snapshot, snapshot_id):
            with pytest.raises(PanelBackupPinnedError):
                await reloaded.async_delete(entry.entry_id, pinned)
        if post_preview_fault:
            assert store.reclaim_activity(entry.entry_id)["reason"] == (
                "central-recovery-unavailable"
            )
            if replacement_fault == "wrong-owner":
                # Retrying these same bytes cannot repair their identity.
                return
            if replacement_fault == "sync-error":
                assert sync_failures > 0
        replacement_refusal = None
        post_preview_fault = False
        entry.runtime_data.coordinator.data.status.backup_fingerprint = FINGERPRINT
        await async_sweep_panel_backups(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert requests.count("backup") == 2
        assert requests.count("backup_reclaim_read") == 1
        assert previews == [*previews_before_retry, previous_snapshot, snapshot_id]
    elif newer_settings:
        # The old point is refused at least twice (first pass, then its retry), and
        # the replacement is previewed once, last. A pass that ends after discovery
        # advanced wakes another pass, which retries the old point once more; whether
        # that happens depends on scheduling, so the count of old previews is a floor.
        *refused, replacement = previews
        assert replacement == store.snapshots(entry.entry_id)[0].id
        assert len(refused) >= 2
        assert set(refused) == {previous_snapshot}
    assert requests.count("backup_reclaim_commit") == 2 * candidates
    if during_ha_backup:
        assert "home_assistant_backup" in [
            record["event"] for record in store.log(entry.entry_id)
        ]
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert store.reclaim_activity(entry.entry_id)["reclaimed_bytes"] == (
        0 if interruption == "lost-result" else candidates * len(raw)
    )
    await store.async_delete(entry.entry_id, store.snapshots(entry.entry_id)[0].id)
    if previous_snapshot is not None:
        assert store.reclaim_intents(entry.entry_id) == []
        await store.async_delete(entry.entry_id, previous_snapshot)


async def _panel_answering_inventory(
    hass: HomeAssistant,
    hass_ws_client: Any,
    token: str,
    reply: dict[str, Any],
) -> tuple[Any, asyncio.Task[None]]:
    """Hold a managing session whose panel answers the inventory with `reply`."""
    from tests.test_transport import _hello, _send

    client = await hass_ws_client(hass, token)
    hello = await _send(client, _hello(capabilities=["state", "management"]))
    assert hello["success"], hello
    session_token = hello["result"]["session"]

    async def answer() -> None:
        while True:
            message = await client.receive_json()
            event = message.get("event", {})
            if event.get("op") != "backup_reclaim_inventory":
                continue
            await client.send_json_auto_id(
                {
                    "type": "panel_assistant/command_result",
                    "session": session_token,
                    "command_id": event["command_id"],
                    **reply,
                }
            )

    return client, asyncio.get_running_loop().create_task(answer())


@pytest.mark.parametrize(
    "reply",
    [
        {
            "outcome": "refused",
            "code": "unknown_command",
            "result": {"code": "unsupported"},
        }
    ],
)
async def test_panel_without_backup_store_is_skipped_at_once(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: Any,
    hass_read_only_access_token: str,
    reply: dict[str, Any],
) -> None:
    """The reply crosses the real command_result schema, not a built outcome."""
    from custom_components.panel_assistant.transport_sessions import (
        async_get_sessions,
    )

    store = await async_setup_panel_backups(hass)
    _, task = await _panel_answering_inventory(
        hass, hass_ws_client, hass_read_only_access_token, reply
    )
    try:
        session = async_get_sessions(hass).get(entry.entry_id)
        assert session is not None
        reclaim = panel_backup_reclaim._Pass(hass, store, entry, session)
        asked = hass.async_create_task(reclaim._ask("backup_reclaim_inventory", {}))
        # Well under the 120 s backup wait a dropped reply would cost.
        done, _ = await asyncio.wait({asked}, timeout=5)
        assert asked in done, "the panel's reply was dropped"
        assert asked.result() is None
    finally:
        task.cancel()
        if "asked" in locals() and not asked.done():
            asked.cancel()


@pytest.mark.parametrize(
    ("outcome", "result", "noted", "ends"),
    [
        ("refused", {"code": "busy"}, "busy", "retained"),
        (
            "refused",
            {"code": "local-recovery-required"},
            "local-recovery-required",
            "retained",
        ),
        ("refused", {"code": "changed"}, "changed", "retained"),
        ("refused", {"code": "blob-unavailable"}, "ambiguous", "retained"),
        ("refused", None, "ambiguous", "retained"),
        # A later rollback replaced the copy: this one is over, and the next
        # backup asks the panel for the new one.
        (
            "applied",
            {"status": "retained", "bytes": 0, "reason": "changed"},
            "changed",
            "settled",
        ),
    ],
)
async def test_a_commit_that_reclaims_nothing_keeps_the_panels_reason(
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
    result: dict[str, Any] | None,
    noted: str,
    ends: str,
) -> None:
    notes: list[tuple[str, str]] = []

    async def note(entry_id: str, status: str, reason: str, **_: Any) -> None:
        notes.append((status, reason))

    async def finish(entry_id: str, _: Any, status: str, *, reason: str) -> None:
        notes.append((status, reason))

    async def ask(*_: Any, **__: Any) -> transport_sessions.CommandOutcome:
        return transport_sessions.CommandOutcome(outcome, "failed", result)

    async def nothing(*_: Any) -> None:
        return None

    async def begin_commit(*_: Any) -> str:
        return "dispatch-group"

    artifact = panel_backup_reclaim.ReclaimArtifact(
        f"superseded-v7-{'b' * 64}", "a" * 64, 10
    )
    intent = panel_backup_reclaim.ReclaimIntent(DID, "snap", artifact)
    store = SimpleNamespace(
        async_begin_reclaim_commit=begin_commit,
        async_note_reclaim=note,
        async_finish_reclaim=finish,
        async_verify_reclaim=nothing,
        reclaim_intents=lambda _: [intent],
    )
    entry = SimpleNamespace(entry_id="e", runtime_data=None)
    session = SimpleNamespace(did=DID)
    reclaim = panel_backup_reclaim._Pass(
        None,  # type: ignore[arg-type]
        store,  # type: ignore[arg-type]
        entry,  # type: ignore[arg-type]
        session,  # type: ignore[arg-type]
    )
    monkeypatch.setattr(reclaim, "_current", lambda: True)
    monkeypatch.setattr(reclaim, "_preview", nothing)
    monkeypatch.setattr(panel_backup_reclaim, "async_manage_outcome", ask)

    assert await reclaim._try_commit(intent) == ends
    assert notes == [("retained", noted)]


@pytest.mark.parametrize(
    ("reason", "noted"),
    [
        ("busy", "busy"),
        ("ambiguous", "ambiguous"),
        ("local-recovery-required", "local-recovery-required"),
        ("changed", "changed"),
        ("blob-unavailable", "transfer-failed"),
    ],
)
async def test_discovery_keeps_the_reason_a_refused_read_names(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    reason: str,
    noted: str,
) -> None:
    """A Guard read refusal during discovery is recorded with the panel's reason."""
    artifact = {"id": f"superseded-v7-{'b' * 64}", "sha256": "a" * 64, "size": 10}
    notes: list[tuple[str, str]] = []
    finished: list[Any] = []

    async def note(entry_id: str, status: str, why: str, **_: Any) -> None:
        notes.append((status, why))

    async def finish(*args: Any, **kwargs: Any) -> None:
        finished.append(args)

    async def ask(
        _hass: Any, _session: Any, op: str, *_: Any, **__: Any
    ) -> transport_sessions.CommandOutcome:
        if op == "backup_reclaim_inventory":
            return transport_sessions.CommandOutcome(
                "applied", None, {"artifacts": [artifact]}
            )
        assert op == "backup_reclaim_read"
        # The shape the app sends for a refused read (shared vectors).
        return transport_sessions.CommandOutcome("refused", "failed", {"code": reason})

    blobs = SimpleNamespace(
        upload_file=lambda *_: (
            "raw-token",
            asyncio.get_running_loop().create_future(),
        ),
        discard=lambda _: None,
    )
    store = SimpleNamespace(
        async_note_reclaim=note,
        async_finish_reclaim_discovery=finish,
        reclaim_intents=lambda _: [],
        reclaim_discovery=lambda _: (DID, "snap"),
    )
    reclaim = panel_backup_reclaim._Pass(
        hass,
        store,  # type: ignore[arg-type]
        SimpleNamespace(entry_id="e", runtime_data=None),  # type: ignore[arg-type]
        SimpleNamespace(did=DID),  # type: ignore[arg-type]
    )
    monkeypatch.setattr(reclaim, "_current", lambda: True)
    monkeypatch.setattr(panel_backup_reclaim, "async_manage_outcome", ask)
    monkeypatch.setattr(panel_backup_reclaim, "async_get_blobs", lambda _: blobs)

    await reclaim.run()
    assert notes == [(("retained" if noted != "transfer-failed" else "failed"), noted)]
    assert finished == []
