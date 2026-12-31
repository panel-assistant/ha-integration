"""The Backups tab's commands: list, back up now, delete, preview and restore.

Administrators only. A restore travels over the target panel's own session, so
it only ever reaches a panel that is signed in. A real restore first keeps a
"before restore" snapshot of the target, and is refused if that fails or if the
session changes meanwhile, so a restore can always be undone from the same list.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.core import HomeAssistant, callback

from .client import INSUFFICIENT_STORAGE
from .client_errors import (
    CannotConnectError,
    HaPaneldError,
    PanelSessionRequiredError,
    UpdateBusyError,
)
from .const import BACKUP_TIMEOUT_SECONDS
from .panel_backup import TRIGGER_BEFORE_RESTORE, TRIGGER_MANUAL, PanelBackupStore
from .panel_backup_archive import (
    PanelBackupInvalidError,
    PanelBackupNotFoundError,
    PanelBackupPinnedError,
)
from .panel_names import attached_panels, panel_display_name
from .panel_operations import claim_panel_operation, release_panel_operation
from .runtime import async_get_panel_backups
from .session_carrier import (
    PanelRestoreRefusedError,
    SessionCarrier,
    SessionFirst,
    SessionNotServedError,
    SessionUnknownCommandError,
)
from .transport_sessions import async_get_sessions, session_manages

_LOGGER = logging.getLogger(__name__)
_ID = vol.All(str, vol.Length(min=1, max=128))
# The log rows the tab shows for each panel; the store keeps more.
_LOG_ROWS = 20
_RESTORE_POLL_SECONDS = 2
_RESTORE_EVENTS = {
    "succeeded": "restored",
    "partial": "restore_partial",
    "failed": "restore_failed",
}

_Restore = Callable[..., Awaitable[dict[str, Any]]]


def _panel_names(hass: HomeAssistant) -> dict[str, str]:
    return {
        entry.entry_id: panel_display_name(hass, entry)
        for entry in attached_panels(hass)
    }


def _version_code(hass: HomeAssistant, entry_id: str) -> int | None:
    entry = hass.config_entries.async_get_entry(entry_id)
    runtime = getattr(entry, "runtime_data", None) if entry is not None else None
    data = runtime.coordinator.data if runtime is not None else None
    return data.health.version_code if data is not None else None


def _backup_of(hass: HomeAssistant, entry_id: str) -> SessionFirst:
    """Use the managing session, with HTTP fallback for legacy panels."""
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or getattr(entry, "runtime_data", None) is None:
        raise PanelBackupNotFoundError
    return SessionFirst(hass, entry_id, lambda: entry.runtime_data.client)


def _restore_of(hass: HomeAssistant, entry_id: str) -> _Restore:
    """The target panel's restore, over the session it has now and no later one."""
    session = async_get_sessions(hass).get(entry_id)
    if not session_manages(session):
        raise SessionNotServedError
    return partial(SessionCarrier(hass, entry_id).async_restore_panel, session=session)


async def _restore_result(hass: HomeAssistant, entry_id: str, did: str) -> str | None:
    """Follow the accepted restore across reconnects to the same panel only."""
    panel = SessionCarrier(hass, entry_id, did=did)
    try:
        async with asyncio.timeout(BACKUP_TIMEOUT_SECONDS):
            while True:
                entry = hass.config_entries.async_get_entry(entry_id)
                if entry is None or entry.unique_id != did:
                    return None
                try:
                    status = await panel.async_get_panel_install_status()
                except SessionUnknownCommandError:
                    return None
                except CannotConnectError:
                    pass  # The restore can restart the session. Only retry the read.
                else:
                    if status.component != "Restore" or not status.running:
                        return status.restore_result
                await asyncio.sleep(_RESTORE_POLL_SECONDS)
    except TimeoutError, HaPaneldError:
        return None


def _send_busy(connection: ActiveConnection, msg_id: int) -> None:
    """Another operation holds the panel; nothing was changed."""
    connection.send_error(
        msg_id,
        "panel_busy",
        "The panel is busy with another operation; nothing was changed.",
    )


def _send_not_connected(connection: ActiveConnection, msg_id: int) -> None:
    """The owner can retry after the panel reconnects."""
    connection.send_error(
        msg_id,
        "panel_not_connected",
        "Wait for the panel to reconnect to Home Assistant, then try again.",
    )


def _store(hass: HomeAssistant) -> PanelBackupStore:
    store = async_get_panel_backups(hass)
    if store is None:
        raise PanelBackupNotFoundError
    return store


@require_admin
@websocket_command({vol.Required("type"): "panel_assistant/panel_backups"})
@async_response
async def ws_panel_backups(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Every panel's snapshots, newest first, with its log and stored size."""
    store = async_get_panel_backups(hass)
    recovery = (
        await hass.async_add_executor_job(store.recovery_custody.list_all)
        if store
        else {}
    )
    names = _panel_names(hass)
    panels = []
    for entry_id in sorted({*names, *(store.panels() if store else []), *recovery}):
        removed_at, removed_name = store.removed(entry_id) if store else (None, None)
        recovery_files = recovery.get(entry_id, [])
        panels.append(
            {
                "entry_id": entry_id,
                "name": names.get(entry_id) or removed_name or entry_id,
                "registered": entry_id in names,
                "removed_at": removed_at,
                "delete_after": store.delete_after(entry_id) if store else None,
                "profile": next(
                    (s.profile for s in store.snapshots(entry_id) if s.profile),
                    None,
                )
                if store
                else None,
                "stored_bytes": (store.stored_bytes(entry_id) if store else 0)
                + sum(file["size"] for file in recovery_files),
                "reclaim": store.reclaim_activity(entry_id) if store else None,
                "recovery_files": [
                    {
                        **file,
                        "pinned": store.recovery_pinned(entry_id, file["digest"]),
                    }
                    for file in recovery_files
                ]
                if store
                else [],
                "automatic_backups_available": SessionCarrier(
                    hass, entry_id
                ).supports_unattended_backup,
                "snapshots": [
                    {
                        "id": s.id,
                        "taken_at": s.taken_at,
                        "trigger": s.trigger,
                        "version_code": s.version_code,
                        "archive_size": s.archive_size,
                        "new_bytes": s.new_bytes,
                    }
                    for s in (store.snapshots(entry_id) if store else [])
                ],
                "log": (store.log(entry_id) if store else [])[:_LOG_ROWS],
            }
        )
    connection.send_result(msg["id"], {"panels": panels})


@require_admin
@websocket_command(
    {
        vol.Required("type"): "panel_assistant/panel_backups/back_up",
        vol.Required("entry_id"): _ID,
    }
)
@async_response
async def ws_back_up_now(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Back one panel up now."""
    entry_id = msg["entry_id"]
    try:
        store = _store(hass)
        carrier = _backup_of(hass, entry_id)
        data, fingerprint = await carrier.async_backup_with_fingerprint()
        snapshot = await store.async_add(
            entry_id,
            data,
            trigger=TRIGGER_MANUAL,
            version_code=_version_code(hass, entry_id),
            fingerprint=fingerprint,
            reclaim_did=carrier.backup_did,
        )
    except UpdateBusyError:
        _send_busy(connection, msg["id"])
        return
    except PanelSessionRequiredError:
        _send_not_connected(connection, msg["id"])
        return
    except Exception as err:  # the owner is told; nothing was kept
        _LOGGER.info("Backing up %s failed: %r", entry_id, err)
        connection.send_error(
            msg["id"], "panel_backup_failed", "The panel could not be backed up."
        )
        return
    connection.send_result(msg["id"], {"snapshot_id": snapshot.id})


@require_admin
@websocket_command(
    {
        vol.Required("type"): "panel_assistant/panel_backups/delete",
        vol.Required("entry_id"): _ID,
        vol.Exclusive("snapshot_id", "backup"): _ID,
        vol.Exclusive("recovery_digest", "backup"): vol.Match(r"^[a-f0-9]{64}\Z"),
    }
)
@async_response
async def ws_delete(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Delete one snapshot or one recovery file."""
    try:
        store = _store(hass)
        if "recovery_digest" in msg:
            await store.async_delete_recovery(msg["entry_id"], msg["recovery_digest"])
        elif "snapshot_id" in msg:
            await store.async_delete(msg["entry_id"], msg["snapshot_id"])
        else:
            connection.send_error(
                msg["id"], "invalid_format", "Choose a snapshot or a recovery file."
            )
            return
    except PanelBackupNotFoundError:
        connection.send_error(
            msg["id"], "panel_backup_not_found", "That backup is no longer kept."
        )
        return
    except PanelBackupPinnedError:
        connection.send_error(
            msg["id"],
            "panel_backup_pinned",
            "This backup is still needed for panel backup cleanup.",
        )
        return
    except OSError:
        _LOGGER.exception("Could not delete a panel backup")
        connection.send_error(msg["id"], "panel_backup_delete_failed", "Delete failed.")
        return
    connection.send_result(msg["id"], {})


@require_admin
@websocket_command(
    {
        vol.Required("type"): "panel_assistant/panel_backups/restore",
        vol.Required("entry_id"): _ID,
        vol.Required("source_entry_id"): _ID,
        vol.Required("snapshot_id"): _ID,
        vol.Required("dry_run"): bool,
    }
)
@async_response
async def ws_restore(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Preview, or apply, one kept snapshot on a panel (its own or a replacement)."""
    entry_id, dry_run = msg["entry_id"], msg["dry_run"]
    try:
        store = _store(hass)
        archive = await store.async_archive(msg["source_entry_id"], msg["snapshot_id"])
    except PanelBackupNotFoundError, PanelBackupInvalidError:
        connection.send_error(
            msg["id"], "panel_backup_not_found", "That backup is no longer kept."
        )
        return
    try:
        # Chosen before the snapshot, so no later session is sent the restore.
        restore = _restore_of(hass, entry_id)
    except SessionNotServedError:
        _send_not_connected(connection, msg["id"])
        return
    if not dry_run:
        # The point to come back to if this restore is not what was wanted.
        try:
            carrier = _backup_of(hass, entry_id)
            data, fingerprint = await carrier.async_backup_with_fingerprint()
            await store.async_add(
                entry_id,
                data,
                trigger=TRIGGER_BEFORE_RESTORE,
                version_code=_version_code(hass, entry_id),
                fingerprint=fingerprint,
                reclaim_did=carrier.backup_did,
            )
        except UpdateBusyError:
            _send_busy(connection, msg["id"])
            return
        except PanelSessionRequiredError:
            _send_not_connected(connection, msg["id"])
            return
        except Exception as err:  # refused: nothing has changed on the panel
            _LOGGER.info("Backing up %s before a restore failed: %r", entry_id, err)
            connection.send_error(
                msg["id"],
                "panel_backup_failed",
                "The panel could not be backed up first, so nothing was restored.",
            )
            return
    # The panel has one result slot and no restore ID. A second apply
    # must not replace this one's result before the owner sees it.
    if not dry_run and not claim_panel_operation(hass, entry_id):
        _send_busy(connection, msg["id"])
        return
    try:
        result = await restore(archive, dry_run=dry_run)
    except UpdateBusyError:
        _send_busy(connection, msg["id"])
        return
    except SessionNotServedError:
        _send_not_connected(connection, msg["id"])
        return
    except PanelRestoreRefusedError as err:
        _LOGGER.info("Restoring %s was refused: %r", entry_id, err)
        reason = str(err) or "The panel refused it."
        full = reason == INSUFFICIENT_STORAGE
        code = "panel_storage_full" if full else "panel_restore_failed"
        connection.send_error(msg["id"], code, reason)
        return
    except Exception as err:  # no answer: the panel may still be restoring
        _LOGGER.info("Restoring %s was not confirmed: %r", entry_id, err)
        connection.send_error(
            msg["id"],
            "panel_restore_unconfirmed",
            "The panel did not confirm the restore.",
        )
        return
    else:
        if not dry_run:
            # Only a fresh status read can supply the outcome.
            result.pop("ended", None)
            ended = None
            if result.get("status") == "started" and carrier.backup_did:
                ended = await _restore_result(hass, entry_id, carrier.backup_did)
            if ended is not None:
                result["ended"] = ended
            source = f"{msg['source_entry_id']}/{msg['snapshot_id']}"
            await store.async_note(
                entry_id, _RESTORE_EVENTS.get(ended or "", "restore_started"), source
            )
    finally:
        if not dry_run:
            release_panel_operation(hass, entry_id)
    connection.send_result(msg["id"], result)


@callback
def async_setup_panel_backup_ws(hass: HomeAssistant) -> None:
    for command in (ws_panel_backups, ws_back_up_now, ws_delete, ws_restore):
        websocket_api.async_register_command(hass, command)
