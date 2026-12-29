"""Home Assistant's backups carry every panel's backups, and never wait on a panel.

Panel Assistant's store lives under ``/config``, so a Home Assistant backup
includes it with nothing to arrange. These hooks run around every Home
Assistant backup (automatic, manual, before a Core update). Home Assistant
copies the index (``.storage``) and the objects at different moments, so the
store holds still from the pre-backup call to the post-backup call: no
snapshot is added or removed while the copy is made. The recorder holds its
database locked while any pre-backup hook runs, there is no timeout on either
side, and a hook that raises fails the whole backup. So the hook only waits
for a store write already in progress, within ``HOOK_WAIT_SECONDS``, never
raises. A backup that fails before its copy may never make the post-backup
call: the hold then ends when Home Assistant's backup manager reports the
failure, the next backup's hold takes its place, and after ``HOLD_LIMIT`` it
ends on its own. Fresh panel backups come from the daily sweep, which runs
before Home Assistant's scheduled backup (``panel_backup_sweep``).
"""

from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.components.backup.const import DATA_MANAGER
from homeassistant.components.backup.manager import (
    BackupManager,
    CreateBackupEvent,
    CreateBackupStage,
    CreateBackupState,
    ManagerStateEvent,
)
from homeassistant.core import HomeAssistant, callback

from .panel_backup import PanelBackupStore
from .runtime import async_get_panel_backups

_LOGGER = logging.getLogger(__name__)

# A store write is local and at most a few hundred kilobytes: milliseconds.
# Five seconds is far above that and small beside a backup that took 19
# minutes on production (2026-11-18), so the recorder lock it extends is short.
HOOK_WAIT_SECONDS = 5.0
# Production copied /config in about ten minutes of a 19-minute backup
# (2026-11-18); six times that bounds a hold whose post-backup call is lost.
HOLD_LIMIT = timedelta(hours=1)


def _copied_by_manager(manager: BackupManager) -> bool:
    """Whether the pre-backup call now made is for a backup the manager runs.

    The Supervisor can also run a backup of its own, which the manager does not
    report. Its hold must outlast a failure of some other backup, such as one
    whose copy is made and whose upload then fails.
    """
    event = manager.last_event
    return isinstance(event, CreateBackupEvent) and event.stage not in (
        CreateBackupStage.UPLOAD_TO_AGENTS,
        CreateBackupStage.CLEANING_UP,
    )


@callback
def _async_follow_manager(store: PanelBackupStore, manager: BackupManager) -> None:
    """End a hold when the manager reports that the backup it was for failed."""
    if store.follows_manager:
        return

    @callback
    def _reported(event: ManagerStateEvent) -> None:
        if (
            store.hold_by_manager
            and isinstance(event, CreateBackupEvent)
            and event.state is CreateBackupState.FAILED
        ):
            store.release()

    # Never unsubscribed: the store and the manager both last as long as Home
    # Assistant runs.
    manager.async_subscribe_events(_reported)
    store.follows_manager = True


async def async_pre_backup(hass: HomeAssistant) -> None:
    """Hold the store still while Home Assistant copies it."""
    if (store := async_get_panel_backups(hass)) is None:
        return
    try:
        manager = hass.data.get(DATA_MANAGER)
        # Read before the wait, in which the manager can start another backup.
        by_manager = manager is not None and _copied_by_manager(manager)
        if not await store.async_hold(HOOK_WAIT_SECONDS, HOLD_LIMIT.total_seconds()):
            _LOGGER.warning(
                "A panel backup was still being written after %s s; Home"
                " Assistant's backup goes ahead without holding the store",
                HOOK_WAIT_SECONDS,
            )
        elif manager is not None:
            store.hold_by_manager = by_manager
            _async_follow_manager(store, manager)
    except Exception:
        _LOGGER.warning("The panel backups could not be readied", exc_info=True)


async def async_post_backup(hass: HomeAssistant) -> None:
    """Record on each panel's log that Home Assistant has backed up its store."""
    if (store := async_get_panel_backups(hass)) is None:
        return
    store.release()
    try:
        await store.async_note_all("home_assistant_backup")
    except Exception:
        _LOGGER.warning("The panel backup log could not be updated", exc_info=True)
