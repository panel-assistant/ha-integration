"""Home Assistant's backups carry every panel's backups, and never wait on a panel.

Panel Assistant's store lives under ``/config``, so a Home Assistant backup
includes it with nothing to arrange. These hooks run around every Home
Assistant backup (automatic, manual, before a Core update). The recorder holds
its database locked while any pre-backup hook runs, there is no timeout on
either side, and a hook that raises fails the whole backup. So the hook only
lets a store write already in progress finish, within ``HOOK_WAIT_SECONDS``,
and never raises. Fresh panel backups come from the daily sweep, which runs
before Home Assistant's scheduled backup (``panel_backup_sweep``).
"""

from __future__ import annotations

import asyncio
import logging

from homeassistant.core import HomeAssistant

from .panel_backup import async_get_panel_backups

_LOGGER = logging.getLogger(__name__)

# A store write is local and at most a few hundred kilobytes: milliseconds.
# Five seconds is far above that and small beside a backup that took 19
# minutes on production (2026-11-18), so the recorder lock it extends is short.
HOOK_WAIT_SECONDS = 5.0


async def async_pre_backup(hass: HomeAssistant) -> None:
    """Let a panel backup being written finish, so the copy is whole."""
    if (store := async_get_panel_backups(hass)) is None:
        return
    try:
        async with asyncio.timeout(HOOK_WAIT_SECONDS):
            await store.async_idle()
    except TimeoutError:
        _LOGGER.warning(
            "A panel backup was still being written after %s s; Home Assistant's"
            " backup goes ahead and holds the store as it was",
            HOOK_WAIT_SECONDS,
        )
    except Exception:
        _LOGGER.warning("The panel backups could not be readied", exc_info=True)


async def async_post_backup(hass: HomeAssistant) -> None:
    """Record on each panel's log that Home Assistant has backed up its store."""
    if (store := async_get_panel_backups(hass)) is None:
        return
    try:
        await store.async_note_all("home_assistant_backup")
    except Exception:
        _LOGGER.warning("The panel backup log could not be updated", exc_info=True)
