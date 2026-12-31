"""Give a broken or deleted panel's place in Home Assistant to another panel.

A place is a config entry. Its id keys the device, the notify action and some
entities, and all an owner chose hangs from those. A panel that takes the entry
over under its own identity therefore keeps the lot.

Core saves entries, entities and sign-ins in separate files, seconds apart, and
can stop between any two. So the entry is written first and says what is still
to be done (CONF_MOVE). Loading it does the rest, once the entry is on disk, and
every load repeats that until the entity file holds the result.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from types import MappingProxyType
from typing import Any, Final

from homeassistant.config_entries import (
    SOURCE_IGNORE,
    SOURCE_USER,
    STORAGE_KEY,
    ConfigEntry,
)
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import STORAGE_DIR
from homeassistant.util import dt as dt_util
from homeassistant.util.json import load_json_object

from .bluetooth_proxy import async_get_bluetooth_proxies
from .const import CONF_LOCAL_ACCOUNT_REFRESH_ID, DOMAIN
from .discovery_cards import close_offers
from .entry_issues import async_delete_entry_issues
from .identity import reconcile_identity
from .identity_records import (
    CONF_INSTALL_IDENTITY,
    CONF_LEGACY_DID,
    CONF_MOVE,
    CONF_PREVIOUS_IDENTITY,
    CONF_REPLACED,
    identity_available,
)
from .local_account import async_local_accounts
from .notifications import CONF_NOTIFY_SLUG
from .panel_operations import claim_panel_operation, release_panel_operation
from .removed_panels import (
    PLACE_KEPT,
    PanelPlace,
    _replacement_is_saved,
    async_load_removed_panels,
    panel_place,
)
from .runtime import async_get_panel_backups, async_get_profile_library
from .transport_sessions import async_get_sessions

_LOGGER = logging.getLogger(__name__)

# Loading waits this long for Core to save the entry, which takes about a second,
# then retries as Core does. The device and entity files follow within ten.
_ENTRY_SAVE_POLL: Final = 0.25
_ENTRY_SAVE_POLLS: Final = 40
_SAVE_POLL: Final = 2.0
# A refused write is logged. Backups are deleted 30 days after their panel.
_DISK_RETRY: Final = 60.0
_IDENTITY_PREFIX = re.compile(r"^[0-9a-f]{64}_")

# The old panel is connected.
REASON_ALIVE: Final = "alive"
# Something else is changing the panel, or its last replacement is not saved yet.
REASON_BUSY: Final = "busy"
# The place, or the panel that wants it, is no longer what the owner was shown.
REASON_CHANGED: Final = "changed"

type _Then = Callable[[ConfigEntry], Awaitable[None]]


class ReplaceRefusedError(HomeAssistantError):
    """Nothing was changed, for `reason`."""

    def __init__(self, reason: str) -> None:
        """Keep the reason for the window that asked."""
        super().__init__(reason)
        self.reason = reason


async def async_replace(
    hass: HomeAssistant,
    place: PanelPlace,
    did: str,
    data: dict[str, Any],
    then: _Then | None = None,
) -> None:
    """Give a listed or deleted panel's place to the panel known by `did`.

    `place` is what the owner was shown. `data` is what adding that panel would
    have stored. `then` runs after the first try to load the place, even when
    that has to be tried again or the window that asked has been closed.
    """
    entry = hass.config_entries.async_get_entry(place.entry_id)
    if entry is not None and entry.unique_id == did:
        # Pressed again: the entry already says all there is to say.
        await _async_shielded(hass, _async_reload(hass, entry, then))
        return
    move: dict[str, Any] = {}
    if entry is None:
        place = await _async_kept_place(hass, place, did)
        move["put_back"] = [place.entry_id, place.unique_id]
        if CONF_MOVE in place.data:
            # Deleted before its own last replacements had reached every row.
            move["put_back"] += [
                place.data[CONF_PREVIOUS_IDENTITY],
                *place.data[CONF_MOVE].get("put_back", ()),
            ]
    elif entry.unique_id != place.unique_id:
        # Another window has given it away since.
        raise ReplaceRefusedError(REASON_CHANGED)
    else:
        place = panel_place(hass, entry)
        if async_get_sessions(hass).get(entry.entry_id) is not None:
            raise ReplaceRefusedError(REASON_ALIVE)
    move["name"] = place.name
    undo = {
        "did": place.unique_id,
        "data": place.data,
        "version": place.version,
        "minor_version": place.minor_version,
        "entities": place.entities,
        "at": dt_util.utcnow().timestamp(),
    }
    version = (place.version, place.minor_version)
    await _async_move(hass, entry or place, did, data, move, undo, then, version)


async def _async_kept_place(
    hass: HomeAssistant, shown: PanelPlace, did: str
) -> PanelPlace:
    """The deleted panel's place as it is kept now, not as the owner was shown it."""
    for place in (await async_load_removed_panels(hass)).places(did):
        if (place.entry_id, place.unique_id) == (shown.entry_id, shown.unique_id):
            break
    else:
        raise ReplaceRefusedError(REASON_CHANGED)
    if dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, place.entry_id), place.entry_id
    ):
        # Core is still deleting the entry: it clears the device and its entities
        # last. Entities alone are what a stop before their file was saved left.
        raise ReplaceRefusedError(REASON_BUSY)
    return place


def undoable(entry: ConfigEntry) -> dict[str, Any] | None:
    """The newest replacement of the entry's panel, while it can be undone."""
    undo: dict[str, Any] | None = entry.data.get(CONF_REPLACED, {}).get("undo")
    if (
        undo is None
        or dt_util.utcnow().timestamp() - undo["at"] > PLACE_KEPT.total_seconds()
    ):
        return None
    return undo


async def async_undo(hass: HomeAssistant, entry: ConfigEntry, did: str) -> None:
    """Give the place back. `did` is the replacement the owner is looking at."""
    if (
        "undone" in entry.data.get(CONF_MOVE, {})
        and entry.data[CONF_PREVIOUS_IDENTITY] == did
    ):
        await _async_shielded(hass, _async_reload(hass, entry))  # pressed again
        return
    undo = undoable(entry)
    if undo is None or entry.unique_id != did:
        raise ReplaceRefusedError(REASON_CHANGED)
    # Do not carry the old public legacy_did across an undo: while the restored
    # panel is offline (with sign-in/custody keys stripped), nothing should
    # auto-match it via legacy_did until the panel itself answers again.
    old, data = (
        undo["did"],
        {key: value for key, value in undo["data"].items() if key != CONF_LEGACY_DID},
    )

    async def close_its_cards(_entry: ConfigEntry) -> None:
        close_offers(hass, data[CONF_ADDRESS], "", pressed=True, discovery_id=old)

    move = {"undone": undo["entities"]}
    # Core brings what was kept up to date if Panel Assistant was updated since.
    version = (undo["version"], undo["minor_version"])
    await _async_move(hass, entry, old, data, move, None, close_its_cards, version)


async def _async_move(
    hass: HomeAssistant,
    place: ConfigEntry | PanelPlace,
    did: str,
    data: dict[str, Any],
    move: dict[str, Any],
    undo: dict[str, Any] | None,
    then: _Then | None,
    version: tuple[int, int],
) -> None:
    """Check everything, then write the entry once. Loading it does the rest."""
    entries = hass.config_entries
    listed = place if isinstance(place, ConfigEntry) else None
    former = place.unique_id
    holders = [
        other
        for other in entries.async_entries(DOMAIN)
        if other.unique_id == did and other.entry_id != place.entry_id
    ]
    if (
        former is None
        or not (
            place.data.get(CONF_INSTALL_IDENTITY) and data.get(CONF_INSTALL_IDENTITY)
        )
        or (listed is not None and listed.disabled_by is not None)
        or any(other.source != SOURCE_IGNORE for other in holders)
        or any(
            row.platform == DOMAIN and row.unique_id.startswith(f"{did}_")
            for row in er.async_get(hass).entities.values()
        )
    ):
        raise ReplaceRefusedError(REASON_CHANGED)
    if (listed is not None and CONF_MOVE in listed.data) or not claim_panel_operation(
        hass, place.entry_id
    ):
        raise ReplaceRefusedError(REASON_BUSY)
    refuse = {*place.data.get(CONF_REPLACED, {}).get("refuse", ()), former} - {did}
    replaced: dict[str, Any] = {"refuse": sorted(refuse), "undo": undo}
    # The inherited name belongs to the entry until the panel accepts it.
    # Never write an owner alias into a separately saved device registry.
    if pending := move.pop("name", data.get(CONF_REPLACED, {}).get("name")):
        replaced["name"] = pending
    moved = {
        **{key: place.data[key] for key in (CONF_NOTIFY_SLUG,) if key in place.data},
        **data,
        CONF_PREVIOUS_IDENTITY: former,
        CONF_REPLACED: replaced,
        CONF_MOVE: {**move, "sign_in": place.data.get(CONF_LOCAL_ACCOUNT_REFRESH_ID)},
    }

    async def run() -> None:
        try:
            for ignored in holders:
                await entries.async_remove(ignored.entry_id)
            if listed is None:
                entry = _entry_at(place, did, moved)
                await entries.async_add(entry)
            else:
                entry = listed
                entries.async_update_entry(
                    entry,
                    unique_id=did,
                    data=moved,
                    version=version[0],
                    minor_version=version[1],
                )
                await entries.async_reload(entry.entry_id)
        finally:
            release_panel_operation(hass, place.entry_id)
        if then is not None:
            await then(entry)

    await _async_shielded(hass, run())


def _entry_at(
    place: ConfigEntry | PanelPlace, did: str, data: dict[str, Any]
) -> ConfigEntry:
    """A deleted entry under its own id, which its device and entities still name.

    The choice to add new entities disabled is not put back: Core 2026.8 would
    also disable every entity that returns.
    """
    return ConfigEntry(
        data=data,
        discovery_keys=MappingProxyType({}),
        domain=DOMAIN,
        entry_id=place.entry_id,
        minor_version=place.minor_version,
        options=dict(place.options),
        source=SOURCE_USER,
        subentries_data=(),
        title=place.title,
        unique_id=did,
        version=place.version,
    )


async def _async_shielded(hass: HomeAssistant, work: Coroutine[Any, Any, None]) -> None:
    """Closing the window that asked cancels only its wait."""
    await asyncio.shield(hass.async_create_task(work, f"{DOMAIN} replace a panel"))


async def _async_reload(
    hass: HomeAssistant, entry: ConfigEntry, then: _Then | None = None
) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
    if then is not None:
        await then(entry)


async def async_finish_identity(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Bring sign-in, device and entities in line with the entry at every load."""
    move = entry.data.get(CONF_MOVE)
    did = entry.unique_id
    if move is None or did is None:
        return reconcile_identity(hass, entry)
    if not identity_available(hass, entry, did):
        return False
    await _async_wait_entry_saved(hass, entry, did)
    accounts = await async_local_accounts(hass)
    if not await accounts.async_discard_former(entry.entry_id, did):
        raise _not_finished()
    # Its list of sign-ins may be unreadable; then only the move still knows it.
    if (grant := move["sign_in"]) is not None and (
        token := hass.auth.async_get_refresh_token(grant)
    ) is not None:
        hass.auth.async_remove_refresh_token(token)
    await async_delete_entry_issues(hass, entry.entry_id)
    # The former panel's radio and hand-chosen hardware profile are its own.
    async_get_bluetooth_proxies(hass).remove(entry.entry_id)
    await _async_leave_profile(hass, entry, did)
    if "undone" not in move:
        # Restore the device before bringing back any deleted entities.
        dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, entry.entry_id)}
        )
    _move_deleted_rows(hass, entry, did, move)
    if not reconcile_identity(hass, entry):
        return False
    registry = er.async_get(hass)
    live = er.async_entries_for_config_entry(registry, entry.entry_id)
    if "undone" in move:
        # What only the replacement had goes with it.
        for row in live:
            if row.id not in move["undone"]:
                registry.async_remove(row.entity_id)
    entry.async_create_background_task(
        hass, _async_settle(hass, entry, did, move), f"{DOMAIN} {entry.title} replaced"
    )
    return True


async def _async_leave_profile(
    hass: HomeAssistant, entry: ConfigEntry, did: str
) -> bool:
    """Forget the hardware profile chosen for the former panel, once for each move."""
    library = async_get_profile_library(hass)
    if library is None or "profile_left" in entry.data[CONF_MOVE]:
        return True
    try:
        await library.async_remove_panel(entry.entry_id, did)
    except Exception:
        _LOGGER.exception("Could not prune the replaced panel's profile data")
        return False
    # A later load would remove what the owner chose for the new panel.
    _note(hass, entry, profile_left=True)
    return True


async def _async_wait_entry_saved(
    hass: HomeAssistant, entry: ConfigEntry, did: str
) -> None:
    """Touch nothing else before the entry that explains it is on disk."""
    path = hass.config.path(STORAGE_DIR, STORAGE_KEY)
    for attempt in range(_ENTRY_SAVE_POLLS):
        if await hass.async_add_executor_job(
            _replacement_is_saved, path, entry.entry_id, did
        ):
            return
        if attempt == 0:
            # Core saves an entry it is adding only after this load. Any change
            # to the entry makes it save now.
            _note(hass, entry, asked=dt_util.utcnow().timestamp())
        await asyncio.sleep(_ENTRY_SAVE_POLL)
    raise _not_finished()


def _not_finished() -> ConfigEntryNotReady:
    return ConfigEntryNotReady(
        translation_domain=DOMAIN, translation_key="replacement_not_finished"
    )


@callback
def _note(hass: HomeAssistant, entry: ConfigEntry, **done: Any) -> None:
    """Add to what the entry says of its unfinished move."""
    move = {**entry.data[CONF_MOVE], **done}
    hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_MOVE: move})


@callback
def _move_deleted_rows(
    hass: HomeAssistant, entry: ConfigEntry, did: str, move: dict[str, Any]
) -> None:
    """Give the entities Core remembers as deleted the panel's new identity.

    They stay deleted: Core brings back the ones this panel offers, with what
    the owner chose for them. An undo brings back those lost in between.
    """
    registry = er.async_get(hass)
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    put_back = tuple(f"{key}_" for key in move.get("put_back", ()))
    for (domain, platform, unique_id), row in list(registry.deleted_entities.items()):
        ours = row.config_entry_id == entry.entry_id
        if platform != DOMAIN or not (
            ours or (row.config_entry_id is None and unique_id.startswith(put_back))
        ):
            continue
        target = _IDENTITY_PREFIX.sub(f"{did}_", unique_id)
        lost = row.id in move.get("undone", ())
        if (ours and not lost and target == unique_id) or (
            target != unique_id
            and registry.async_get_entity_id(domain, DOMAIN, target) is not None
        ):
            continue
        # Only public calls write here: bring the row back, rename it, delete it.
        live = registry.async_get_or_create(
            domain,
            DOMAIN,
            unique_id,
            config_entry=entry,
            device_id=device.id if device is not None and lost else None,
            suggested_object_id=row.entity_id.partition(".")[2],
        )
        if target != unique_id:
            registry.async_update_entity(live.entity_id, new_unique_id=target)
        if row.disabled_by is None and live.disabled_by is not None:
            registry.async_update_entity(live.entity_id, disabled_by=None)
        if not lost:
            registry.async_remove(live.entity_id)


async def _async_settle(
    hass: HomeAssistant, entry: ConfigEntry, did: str, move: dict[str, Any]
) -> None:
    """End the move once Core's files hold it; until then each load repeats it."""
    while not await _async_is_saved(hass, entry):  # noqa: ASYNC110 - Core only writes files
        await asyncio.sleep(_SAVE_POLL)
    backups = async_get_panel_backups(hass) if "put_back" in move else None
    while backups is not None:
        # This waits for a running Home Assistant backup, which the panel need not.
        try:
            await backups.async_mark_returned(entry.entry_id)
            break
        except Exception:
            _LOGGER.exception("The returned panel's backups are not marked as kept")
            await asyncio.sleep(_DISK_RETRY)
    while not await _async_leave_profile(hass, entry, did):  # noqa: ASYNC110 - the disk may recover
        await asyncio.sleep(_DISK_RETRY)
    data = {key: value for key, value in entry.data.items() if key != CONF_MOVE}
    hass.config_entries.async_update_entry(entry, data=data)


async def _async_is_saved(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Whether Core's files have the device's name and every entity's identity."""
    entities = er.async_get(hass)
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    rows: list[er.RegistryEntry | er.DeletedRegistryEntry] = [
        *er.async_entries_for_config_entry(entities, entry.entry_id),
        *entities.deleted_entities.values(),
    ]
    identities = {
        row.id: row.unique_id
        for row in rows
        if row.config_entry_id == entry.entry_id and row.platform == DOMAIN
    }
    names = {device.id: device.name_by_user} if device is not None else {}
    kinds = "entities", "deleted_entities"
    path = hass.config.path(STORAGE_DIR, er.STORAGE_KEY)
    if not await hass.async_add_executor_job(
        _file_has, path, kinds, "unique_id", identities
    ):
        return False
    path = hass.config.path(STORAGE_DIR, dr.STORAGE_KEY)
    return await hass.async_add_executor_job(
        _file_has, path, ("devices",), "name_by_user", names
    )


def _file_has(
    path: str, kinds: tuple[str, ...], field: str, wanted: Mapping[str, str | None]
) -> bool:
    """Read one of Core's registry files without consulting its pending writes."""
    try:
        data: Any = load_json_object(path)["data"]
        saved = {row["id"]: row[field] for kind in kinds for row in data[kind]}
    except HomeAssistantError, KeyError, TypeError:
        return False
    return wanted.items() <= saved.items()
