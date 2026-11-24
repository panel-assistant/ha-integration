"""The panels whose entry was removed, remembered across restarts.

A removed entry cannot tell its panel anything, because Home Assistant unloads
an entry, ending its session, before it removes it. So the panel's identity is
remembered, and its next hello is refused as removed rather than as unknown.
Managed removals stay available for recovery until Core saves the replacement.
"""

from __future__ import annotations

import logging
from typing import Any, Final

from homeassistant.config_entries import STORAGE_KEY, STORAGE_VERSION, ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import STORAGE_DIR, Store
from homeassistant.util import dt as dt_util
from homeassistant.util.json import load_json_object

from .client import is_valid_discovery_id
from .const import DOMAIN
from .transport import DATA_REMOVED_PANELS, _panel_did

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

    async def async_add(self, did: str, *, managed: bool = False) -> None:
        """Remember a removed panel as the newest, and save."""
        self._removed.pop(did, None)
        self._removed[did] = (dt_util.utcnow().isoformat(), managed)
        self._trim()
        await self._async_save()

    async def async_discard(self, did: str) -> None:
        """Forget a panel whose entry is loaded again, and save."""
        if self._removed.pop(did, None) is not None:
            await self._async_save()

    async def async_confirm_replacement(self, entry_id: str, did: str) -> bool:
        """Retire a managed removal once the replacement is present on disk."""
        record = self._removed.get(did)
        if record is None or not record[1]:
            return True
        if not await self._hass.async_add_executor_job(
            _replacement_is_saved,
            self._hass.config.path(STORAGE_DIR, STORAGE_KEY),
            entry_id,
            did,
        ):
            return False
        # A later Remove owns its own record, even if it ran during this read.
        if self._removed.get(did) is record:
            try:
                await self.async_discard(did)
            except Exception:
                _LOGGER.warning("The removed panels could not be saved", exc_info=True)
        return True

    def _trim(self) -> None:
        # Managed removals remain needed for explicit re-add until the panel returns.
        ordinary = [did for did, (_, managed) in self._removed.items() if not managed]
        for did in ordinary[:-MAX_REMOVED_PANELS]:
            del self._removed[did]

    async def _async_save(self) -> None:
        await self._store.async_save(
            {
                "panels": [
                    {"did": did, "removed_at": removed_at, "managed": managed}
                    for did, (removed_at, managed) in self._removed.items()
                ]
            }
        )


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
        if not removed.managed(did):
            await removed.async_discard(did)
    except Exception:
        _LOGGER.warning("The removed panels could not be saved", exc_info=True)


async def async_remember_removed_panel(
    hass: HomeAssistant, entry: ConfigEntry, *, managed: bool = False
) -> None:
    """Remember a removed entry's panel, so its next hello is told. Never raises."""
    did = _panel_did(entry)
    if did is None or not is_valid_discovery_id(did):
        return
    try:
        removed = await async_load_removed_panels(hass)
        await removed.async_add(did, managed=managed)
    except Exception:
        _LOGGER.warning(
            "The removal of %s could not be saved for its panel",
            entry.title,
            exc_info=True,
        )
