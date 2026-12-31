"""The panels whose entry was removed, remembered across restarts.

A removed entry cannot tell its panel anything, because Home Assistant unloads
an entry, ending its session, before it removes it. So the panel's identity is
remembered, and its next hello is refused as removed rather than as unknown.
Managed removals stay available until the saved replacement opens a session.

What its entry held is remembered beside it for as long as Core remembers the
deleted device and entities, so that another panel can still take its place.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict, dataclass
from datetime import timedelta
from typing import Any, Final, NamedTuple

from homeassistant.config_entries import (
    SOURCE_IGNORE,
    STORAGE_KEY,
    STORAGE_VERSION,
    ConfigEntry,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import STORAGE_DIR, Store
from homeassistant.util import dt as dt_util
from homeassistant.util.json import load_json_object

from .const import (
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    CONF_REST_API_FALLBACK,
    CONF_TRANSPORT_USER_ID,
    CONF_WEBVIEW_OWNERSHIP,
    DOMAIN,
)
from .identity_records import CONF_REPLACED, _panel_did, is_installation
from .panel_names import panel_display_name
from .runtime import DATA_REMOVED_PANELS
from .store_save import async_save_or_log
from .wire_values import is_valid_discovery_id

_LOGGER = logging.getLogger(__name__)

# The panels whose entry was removed, newest last.
REMOVED_PANELS_STORAGE_KEY: Final = f"{DOMAIN}.removed_panels"
REMOVED_PANELS_STORAGE_VERSION: Final = 1
MAX_REMOVED_PANELS: Final = 64
# Core forgets a deleted device and its entities after this long.
PLACE_KEPT: Final = timedelta(days=30)
# A panel signs in again wherever it goes.
_SIGN_IN_KEYS: Final = frozenset(
    {
        CONF_LOCAL_ACCOUNT_REFRESH_ID,
        CONF_LOCAL_ACCOUNT_SETUP_DID,
        CONF_REST_API_FALLBACK,
        CONF_TRANSPORT_USER_ID,
        CONF_WEBVIEW_OWNERSHIP,
    }
)


@dataclass(frozen=True, slots=True)
class PanelPlace:
    """What a panel's entry held in Home Assistant, without its sign-in."""

    entry_id: str
    unique_id: str
    title: str
    # As the owner saw them, to recognise the panel by.
    name: str
    area: str | None
    data: dict[str, Any]
    options: dict[str, Any]
    version: int
    minor_version: int
    # The registry ids of the entities it had; Core remembers earlier ones too.
    entities: list[str]
    given_up_at: str

    @property
    def is_kept(self) -> bool:
        """Whether Core still remembers what the place consists of."""
        at = dt_util.parse_datetime(self.given_up_at)
        return at is not None and dt_util.utcnow() - at < PLACE_KEPT


def panel_place(hass: HomeAssistant, entry: ConfigEntry) -> PanelPlace:
    """Describe the place a listed panel has now."""
    assert entry.unique_id is not None
    data = {key: entry.data[key] for key in entry.data if key not in _SIGN_IN_KEYS}
    if CONF_REPLACED in data:
        # One step back is all an undo offers.
        data[CONF_REPLACED] = {**data[CONF_REPLACED], "undo": None}
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    area = (
        ar.async_get(hass).async_get_area(device.area_id)
        if device is not None and device.area_id is not None
        else None
    )
    return PanelPlace(
        entry_id=entry.entry_id,
        unique_id=entry.unique_id,
        title=entry.title,
        name=panel_display_name(hass, entry),
        area=area.name if area is not None else None,
        data=data,
        options=dict(entry.options),
        version=entry.version,
        minor_version=entry.minor_version,
        entities=[
            row.id
            for row in er.async_entries_for_config_entry(
                er.async_get(hass), entry.entry_id
            )
        ],
        given_up_at=dt_util.utcnow().isoformat(),
    )


class _Removal(NamedTuple):
    """One remembered removal."""

    at: str
    managed: bool
    place: PanelPlace | None = None


def _read_place(value: object) -> PanelPlace | None:
    try:
        place = PanelPlace(**value) if isinstance(value, dict) else None
        return place if place is not None and place.is_kept else None
    except TypeError:
        return None


def _replacement_is_saved(
    path: str, entry_id: str, did: str, user_id: str | None = None
) -> bool:
    """Read Core's file without consulting its pending Store writes.

    With `user_id`, the saved entry must also be bound to that account.
    """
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
        and (
            user_id is None
            or (
                isinstance(saved := entry.get("data"), dict)
                and saved.get(CONF_TRANSPORT_USER_ID) == user_id
            )
        )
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
        # By identity, oldest first.
        self._removed: dict[str, _Removal] = {}

    def __contains__(self, did: object) -> bool:
        """Return whether a panel's entry was removed."""
        return did in self._removed

    def managed(self, did: str) -> bool:
        """Whether removal revoked an issued panel grant."""
        record = self._removed.get(did)
        return record is not None and record.managed

    def places(self, joining: str | None = None) -> list[PanelPlace]:
        """The places of removed panels that `joining` could take.

        Newest first, and none that is listed again: that panel is back, or
        another has already taken over.
        """
        listed = {joining}
        for entry in self._hass.config_entries.async_entries(DOMAIN):
            if entry.source != SOURCE_IGNORE:
                listed |= {entry.entry_id, entry.unique_id}
        return [
            place
            for did, record in reversed(self._removed.items())
            if (place := record.place) is not None
            and place.is_kept
            and not listed & {did, place.entry_id}
        ]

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
                self._removed[did] = _Removal(
                    removed_at,
                    item.get("managed") is True,
                    _read_place(item.get("place")),
                )
        self._trim()

    async def async_add(
        self, did: str, *, managed: bool = False, place: PanelPlace | None = None
    ) -> bool:
        """Remember a removal, verifying managed recovery is on disk."""
        async with self._lock:
            previous = self._removed.pop(did, None)
            if previous is not None and place is None:
                place = previous.place
            if previous is not None and previous.managed:
                # A replacement removed before hello still needs managed recovery.
                record = _Removal(previous.at, True, place)
            else:
                record = _Removal(dt_util.utcnow().isoformat(), managed, place)
            if place is not None:
                # What an earlier panel left there has moved on with the entry.
                for other, item in self._removed.items():
                    if item.place and item.place.entry_id == place.entry_id:
                        self._removed[other] = item._replace(place=None)
            self._removed[did] = record
            self._trim()
            await self._async_save()
            if record.managed:
                return await self._hass.async_add_executor_job(
                    _managed_removal_is_saved, self._store.path, did, record.at
                )
            return True

    async def async_discard(self, did: str) -> None:
        """Forget an ordinary removal once the panel's entry loads."""
        async with self._lock:
            if not self.managed(did) and self._removed.pop(did, None) is not None:
                await self._async_save()

    async def async_confirm_replacement(
        self, entry_id: str, did: str
    ) -> _Removal | None:
        """Identify a managed removal whose exact replacement is on disk."""
        async with self._lock:
            record = self._removed.get(did)
            if record is None or not record.managed:
                return None
            if not await self._hass.async_add_executor_job(
                _replacement_is_saved,
                self._hass.config.path(STORAGE_DIR, STORAGE_KEY),
                entry_id,
                did,
            ):
                return None
            return record

    async def async_retire_replacement(self, did: str, record: _Removal) -> None:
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
        ordinary = [did for did, item in self._removed.items() if not item.managed]
        for did in ordinary[:-MAX_REMOVED_PANELS]:
            del self._removed[did]
        for did, item in self._removed.items():
            if item.place is not None and not item.place.is_kept:
                self._removed[did] = item._replace(place=None)

    async def _async_save(self) -> None:
        data = {
            "panels": [
                {
                    "did": did,
                    "removed_at": item.at,
                    "managed": item.managed,
                    **({"place": asdict(item.place)} if item.place else {}),
                }
                for did, item in self._removed.items()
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
        place = (
            panel_place(hass, entry)
            if entry.unique_id is not None and is_installation(entry)
            else None
        )
        if await removed.async_add(did, managed=managed, place=place):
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
