"""The panels whose entry was removed, remembered across restarts.

A removed entry cannot tell its panel anything, because Home Assistant unloads
an entry, ending its session, before it removes it. So the panel's identity is
remembered, and its next hello is refused as removed rather than as unknown.
Managed removals stay available until the saved replacement opens a session.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Final

from homeassistant.config_entries import STORAGE_KEY, STORAGE_VERSION, ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import STORAGE_DIR, Store
from homeassistant.util import dt as dt_util
from homeassistant.util.json import load_json_object

from .const import DOMAIN
from .identity_records import _panel_did
from .runtime import DATA_REMOVED_PANELS
from .store_save import async_save_or_log
from .wire_values import is_valid_discovery_id

_LOGGER = logging.getLogger(__name__)

# The panels whose entry was removed, newest last.
REMOVED_PANELS_STORAGE_KEY: Final = f"{DOMAIN}.removed_panels"
REMOVED_PANELS_STORAGE_VERSION: Final = 1
MAX_REMOVED_PANELS: Final = 64


def _replacement_is_saved(path: str, entry_id: str, did: str) -> bool:
    """Read Core's file without consulting its pending Store writes."""
    try:
        document = load_json_object(path)
    except HomeAssistantError:
        return False
    if (
        document.get("key") != STORAGE_KEY
        or document.get("version") != STORAGE_VERSION
        or not isinstance(data := document.get("data"), dict)
        or not isinstance(entries := data.get("entries"), list)
    ):
        return False
    return any(
        isinstance(entry, dict)
        and entry.get("domain") == DOMAIN
        and entry.get("entry_id") == entry_id
        and entry.get("unique_id") == did
        for entry in entries
    )


def _managed_removal_is_saved(path: str, did: str, removed_at: str) -> bool:
    """Witness the managed removal in the file, as a failed write is only logged."""
    try:
        document = load_json_object(path)
    except HomeAssistantError:
        return False
    if (
        document.get("key") != REMOVED_PANELS_STORAGE_KEY
        or document.get("version") != REMOVED_PANELS_STORAGE_VERSION
        or not isinstance(data := document.get("data"), dict)
        or not isinstance(panels := data.get("panels"), list)
    ):
        return False
    for item in reversed(panels):
        if (
            isinstance(item, dict)
            and item.get("did") == did
            and isinstance(saved_at := item.get("removed_at"), str)
        ):
            return saved_at == removed_at and item.get("managed") is True
    return False


class RemovedPanels:
    """The identities of panels whose entry was removed, kept across restarts."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize an empty list backed by Home Assistant's storage."""
        self._store: Store[dict[str, Any]] = Store(
            hass,
            REMOVED_PANELS_STORAGE_VERSION,
            REMOVED_PANELS_STORAGE_KEY,
            atomic_writes=True,
        )
        self._hass = hass
        self._lock = asyncio.Lock()
        # Identity to removal time and managed-grant flag, oldest first.
        self._removed: dict[str, tuple[str, bool]] = {}

    def __contains__(self, did: object) -> bool:
        """Return whether a panel's entry was removed."""
        return did in self._removed

    def managed(self, did: str) -> bool:
        """Whether removal revoked an issued panel grant."""
        record = self._removed.get(did)
        return record is not None and record[1]

    async def async_load(self) -> None:
        """Read the stored list, ignoring anything malformed."""
        data = await self._store.async_load()
        panels = data.get("panels") if isinstance(data, dict) else None
        self._removed = {}
        for item in panels if isinstance(panels, list) else ():
            if (
                isinstance(item, dict)
                and isinstance(did := item.get("did"), str)
                and is_valid_discovery_id(did)
                and isinstance(removed_at := item.get("removed_at"), str)
            ):
                self._removed[did] = (removed_at, item.get("managed") is True)
        self._trim()

    async def async_add(self, did: str, *, managed: bool = False) -> bool:
        """Remember a removal, verifying managed recovery is on disk."""
        async with self._lock:
            previous = self._removed.pop(did, None)
            if previous is not None and previous[1]:
                # A replacement removed before hello still needs managed recovery.
                record = (previous[0], True)
            else:
                record = (dt_util.utcnow().isoformat(), managed)
            self._removed[did] = record
            self._trim()
            await self._async_save()
            if record[1]:
                return await self._hass.async_add_executor_job(
                    _managed_removal_is_saved, self._store.path, did, record[0]
                )
            return True

    async def async_discard(self, did: str) -> None:
        """Forget an ordinary removal once the panel's entry loads."""
        async with self._lock:
            if not self.managed(did) and self._removed.pop(did, None) is not None:
                await self._async_save()

    async def async_confirm_replacement(
        self, entry_id: str, did: str
    ) -> tuple[str, bool] | None:
        """Identify a managed removal whose exact replacement is on disk."""
        async with self._lock:
            record = self._removed.get(did)
            if record is None or not record[1]:
                return None
            if not await self._hass.async_add_executor_job(
                _replacement_is_saved,
                self._hass.config.path(STORAGE_DIR, STORAGE_KEY),
                entry_id,
                did,
            ):
                return None
            return record

    async def async_retire_replacement(
        self, did: str, record: tuple[str, bool]
    ) -> None:
        """Forget the witnessed removal after accepting the replacement's hello."""
        async with self._lock:
            if self._removed.get(did) is not record:
                # A later Remove owns its own record.
                return
            del self._removed[did]
            try:
                await self._async_save()
            except Exception:
                _LOGGER.warning("The removed panels could not be saved", exc_info=True)

    def _trim(self) -> None:
        # Managed removals remain needed for explicit re-add until the panel returns.
        ordinary = [did for did, (_, managed) in self._removed.items() if not managed]
        for did in ordinary[:-MAX_REMOVED_PANELS]:
            del self._removed[did]

    async def _async_save(self) -> None:
        data = {
            "panels": [
                {"did": did, "removed_at": removed_at, "managed": managed}
                for did, (removed_at, managed) in self._removed.items()
            ]
        }
        # Hold the lock until disk I/O settles even if the caller is cancelled.
        task = self._hass.async_create_task(async_save_or_log(self._store, data))
        cancelled = None
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError as err:
                cancelled = err
        task.result()
        if cancelled is not None:
            raise cancelled


async def async_load_removed_panels(hass: HomeAssistant) -> RemovedPanels:
    """Load removal records, including for Add before the first entry starts."""
    data = hass.data.setdefault(DOMAIN, {})
    removed: RemovedPanels | None = data.get(DATA_REMOVED_PANELS)
    if removed is None:
        loaded = RemovedPanels(hass)
        await loaded.async_load()
        # Another flow can finish its read or record a removal while ours waits.
        result: RemovedPanels = data.setdefault(DATA_REMOVED_PANELS, loaded)
        return result
    return removed


async def async_forget_removed_panel(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Forget an ordinary removal once an entry reporting its identity loads."""
    did = _panel_did(entry)
    if did is None:
        return
    try:
        removed = await async_load_removed_panels(hass)
        await removed.async_discard(did)
    except Exception:
        _LOGGER.warning("The removed panels could not be saved", exc_info=True)


async def async_remember_removed_panel(
    hass: HomeAssistant, entry: ConfigEntry, *, managed: bool = False
) -> bool:
    """Remember a removal and verify that managed recovery is durable."""
    did = _panel_did(entry)
    if did is None or not is_valid_discovery_id(did):
        return False
    try:
        removed = await async_load_removed_panels(hass)
        if await removed.async_add(did, managed=managed):
            return True
    except Exception:
        _LOGGER.warning(
            "The removal of %s could not be saved for its panel",
            entry.title,
            exc_info=True,
        )
    else:
        _LOGGER.warning("Could not verify the saved removal of %s", entry.title)
    return False
