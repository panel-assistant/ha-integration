"""Read back what Panel Assistant kept of a panel's backups, by entry."""

from __future__ import annotations

from io import BytesIO
from zipfile import ZipFile

from homeassistant.core import HomeAssistant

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
