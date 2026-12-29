"""Read back what Panel Assistant kept of a panel's backups, by entry."""

from __future__ import annotations

from io import BytesIO
from zipfile import ZipFile

from homeassistant.components.backup import (
    CreateBackupEvent,
    CreateBackupStage,
    CreateBackupState,
    IdleEvent,
    async_get_manager,
)
from homeassistant.components.backup.manager import BackupManager
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant.panel_backup import PanelBackupSnapshot
from custom_components.panel_assistant.runtime import async_get_panel_backups


def archive_entries(data: bytes) -> dict[str, bytes]:
    """An archive's entries by name, in order."""
    with ZipFile(BytesIO(data)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


async def kept_backups(
    hass: HomeAssistant, entry_id: str
) -> list[tuple[PanelBackupSnapshot, dict[str, bytes]]]:
    """Each kept snapshot, newest first, with the entries it rebuilds to."""
    store = async_get_panel_backups(hass)
    if store is None:
        return []
    return [
        (snapshot, archive_entries(await store.async_archive(entry_id, snapshot.id)))
        for snapshot in store.snapshots(entry_id)
    ]


async def backup_manager(hass: HomeAssistant) -> BackupManager:
    """Home Assistant's own backup manager, idle."""
    assert await async_setup_component(hass, "backup", {})
    await hass.async_block_till_done()
    return async_get_manager(hass)


def report_backup(manager: BackupManager, stage: CreateBackupStage) -> None:
    """The manager says that the backup it runs has come to this stage."""
    manager.async_on_backup_event(
        CreateBackupEvent(reason=None, stage=stage, state=CreateBackupState.IN_PROGRESS)
    )


def report_backup_failed(manager: BackupManager) -> None:
    """The manager says that its backup failed, as it does for every cause."""
    manager.async_on_backup_event(
        CreateBackupEvent(
            reason="unknown_error", stage=None, state=CreateBackupState.FAILED
        )
    )
    manager.async_on_backup_event(IdleEvent())
