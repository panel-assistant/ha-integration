"""One device-card projection shared by every platform this integration exposes.

Two byte-identical copies of this used to live in `sensor.py` and `update.py`, which is
how a newly added field goes missing from one card. Every platform calls this instead.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Any, cast

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo

from .client import PanelHealth
from .const import CONF_INSTALL_AREA_PENDING, DOMAIN
from .identity_records import CONF_REPLACED
from .panel_names import sidebar_url
from .runtime import PanelSnapshot
from .transport_protocol import MANAGE_SETTINGS, OUTCOME_APPLIED
from .transport_sessions import async_get_sessions, async_manage, session_manages

if TYPE_CHECKING:
    from .coordinator import HaPaneldDataUpdateCoordinator
    from .transport_sessions import CommandOutcome


_LOGGER = logging.getLogger(__name__)


# The card's identifier is this config entry's own. Its MAC connections are the panel's
# hardware addresses: since Home Assistant 2026.8 a device belongs to one config entry,
# so a device another integration registers with the same MAC (the Shelly integration's
# for a Shelly Wall Display, Fully Kiosk's, ESPHome's) stays its own device and each
# card lists the other as a linked device.


def panel_device_info(
    entry_id: str,
    snapshot: PanelSnapshot | None,
    app_build: tuple[str, int] | None = None,
    panel_url: str | None = None,
) -> DeviceInfo:
    """Return the fullest device card the panel's own reported facts support.

    The card's link opens the panel in the sidebar, or, given `panel_url`
    because the sidebar cannot show the panel now, the panel's own page, so
    its owner can still reach the settings that would reconnect it.

    A fact nobody has stated is left out rather than cleared, so the registry
    keeps the last one the panel reported; the session's own version and build
    fill the firmware line whether or not the address answers. The name is left
    out until the panel's status answers, and Home Assistant then names a new
    card after its entry. A status without a name gives the panel id.
    """
    health = snapshot.health if snapshot is not None else None
    status = snapshot.status if snapshot is not None else None
    device = status.panel_assistant_device if status is not None else None

    # Build only stated fields, then construct either Core's dataclass or its
    # older TypedDict without using the dataclass's mapping compatibility layer.
    info: dict[str, Any] = {
        "identifiers": {(DOMAIN, entry_id)},
        # Home Assistant turns this scheme into a same-window, same-origin link.
        "configuration_url": panel_url or f"homeassistant:/{sidebar_url(entry_id)}",
    }
    software = _software_version(health, app_build)
    if software is not None:
        info["sw_version"] = software
    hardware = status.panel_assistant_hardware if status is not None else None
    if hardware:
        # The vendor firmware leads: most panels never change their Android release.
        parts = [
            hardware.get("firmware"),
            f"Android {hardware['android_release']}"
            if hardware.get("android_release")
            else None,
        ]
        if any(parts):
            info["hw_version"] = " · ".join(str(part) for part in parts if part)
        if hardware.get("serial_number"):
            info["serial_number"] = str(hardware["serial_number"])
        if hardware.get("model_variant"):
            # The exact model, where the panel's profile covers several, so
            # the Overview still knows it while the panel is away.
            info["model_id"] = str(hardware["model_variant"])
        macs = hardware.get("network_macs")
        if isinstance(macs, list):
            info["connections"] = {(dr.CONNECTION_NETWORK_MAC, mac) for mac in macs}
    if device is not None and device.name:
        info["name"] = device.name
    elif health is not None and status is not None:
        info["name"] = health.panel_id
    if device is not None:
        if device.manufacturer:
            info["manufacturer"] = device.manufacturer
        if device.model:
            info["model"] = device.model
        # Home Assistant applies suggested_area only at initial registration and
        # never overrides a later manual move.
        if device.area:
            info["suggested_area"] = device.area
    # The older TypedDict constructor's type requires statically named keys;
    # both Core representations accept these dynamically collected keywords.
    return cast(Callable[..., DeviceInfo], DeviceInfo)(**info)


def version_with_build(version: str, build: int) -> str:
    """Display the exact version and build number without language-specific prose."""
    return f"{version} ({build})"


def _software_version(
    health: PanelHealth | None, app_build: tuple[str, int] | None
) -> str | None:
    """Name the running app's version with its build number."""
    if app_build is not None:
        return version_with_build(*app_build)
    if health is None:
        return None
    if health.version_code is not None:
        return version_with_build(health.version, health.version_code)
    return health.version


def panel_reported_name(snapshot: PanelSnapshot | None) -> str | None:
    """The name the panel itself reports (its friendly name), or None."""
    status = snapshot.status if snapshot is not None else None
    device = status.panel_assistant_device if status is not None else None
    return device.name if device is not None and device.name else None


@callback
def async_refresh_panel_device(
    hass: HomeAssistant,
    entry_id: str,
    info: DeviceInfo,
    reported_name: str | None = None,
) -> None:
    """Bring an already registered card up to date with what is now known.

    Entities write their card only when they are added, which is before the
    panel's session arrives and before any later upgrade, so without this the
    card would keep whatever the first answer said. That includes the name: a
    panel renamed on its own page (its friendly name) renames its card, while
    a rename made in Home Assistant, kept as ``name_by_user``, still wins. Only
    a name the panel reported replaces it, never the panel id.
    """
    registry = dr.async_get(hass)
    device = registry.async_get_device_by_identifier((DOMAIN, entry_id), entry_id)
    if device is None:
        return
    # Core 2026.11's as_dict excludes unset fields, preserving the sparse
    # mapping used by older Core. Explicit None and empty sets remain values.
    as_dict = getattr(info, "as_dict", None)
    fields = as_dict() if as_dict is not None else info
    updates: dict[str, Any] = {
        key: value
        for key, value in fields.items()
        if key
        in (
            "manufacturer",
            "model",
            "model_id",
            "sw_version",
            "hw_version",
            "serial_number",
            "configuration_url",
        )
    }
    connections = fields.get("connections", device.connections)
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is not None and entry.data.get(CONF_INSTALL_AREA_PENDING):
        # Once, after an install: the Area the panel reports, else the one its
        # other devices agree on (found by MAC). A card that already has an Area,
        # or a valid report, settles it, so a later blank Area is the owner's.
        reported = fields.get("suggested_area")
        if not isinstance(reported, str):
            reported = ""
        if device.area_id is None and reported:
            updates["area_id"] = ar.async_get(hass).async_get_or_create(reported).id
        elif (
            device.area_id is None
            and connections
            and (sibling := _sibling_area(hass, registry, device.id, connections))
        ):
            updates["area_id"] = sibling
        if device.area_id is not None or reported or connections:
            async_settle_install_area(hass, entry)
    if reported_name:
        updates["name"] = reported_name
    if entry is not None and (pending := entry.data.get(CONF_REPLACED, {}).get("name")):
        if reported_name == pending or device.name_by_user is not None:
            _settle_replacement_name(hass, entry)
        else:
            # The replacement may not yet have a session to receive its name.
            updates["name"] = pending
    # Replace, rather than merge, only a stated and changed connection set.
    # Core announces even an unchanged replacement to every dashboard.
    if "connections" in fields and fields["connections"] != device.connections:
        updates["new_connections"] = fields["connections"]
    registry.async_update_device(device.id, **updates)


@callback
def _settle_replacement_name(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """The panel adopted the name or the owner edited it in Home Assistant."""
    replaced = entry.data.get(CONF_REPLACED, {})
    if "name" in replaced:
        kept = {key: value for key, value in replaced.items() if key != "name"}
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_REPLACED: kept}
        )


@callback
def async_settle_install_area(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """End the one-time install Area default for this entry."""
    if entry.data.get(CONF_INSTALL_AREA_PENDING):
        hass.config_entries.async_update_entry(
            entry,
            data={
                k: v for k, v in entry.data.items() if k != CONF_INSTALL_AREA_PENDING
            },
        )


def _sibling_area(
    hass: HomeAssistant,
    registry: dr.DeviceRegistry,
    device_id: str,
    connections: set[tuple[str, str]],
) -> str | None:
    """The one Area other integrations' devices for the same hardware agree on.

    A migrated panel's card starts without an Area while, say, its Android TV
    device already sits in one; two disagreeing devices leave the choice open.
    """
    macs = {
        (kind, dr.format_mac(value))
        for kind, value in connections
        if kind == dr.CONNECTION_NETWORK_MAC
    }
    areas: set[str] = set()
    for other in registry.async_get_devices(connections=macs):
        if other.id == device_id or not other.area_id:
            continue
        owner = hass.config_entries.async_get_entry(other.config_entry_id)
        if owner is not None and owner.domain == DOMAIN:
            continue
        areas.add(other.area_id)
    if len(areas) == 1:
        return areas.pop()
    if areas:
        _LOGGER.debug("Devices sharing the panel's MAC disagree on its Area: %s", areas)
    return None


@callback
def async_settle_install_area_on_edit(
    hass: HomeAssistant, entry: ConfigEntry
) -> Callable[[], None]:
    """End the one-time install Area default when the owner edits the Area."""
    registry = dr.async_get(hass)

    @callback
    def registry_changed(event: Event[dr.EventDeviceRegistryUpdatedData]) -> None:
        if event.data["action"] != "update" or "area_id" not in event.data["changes"]:
            return
        device = registry.async_get(event.data["device_id"])
        if device is not None and (DOMAIN, entry.entry_id) in device.identifiers:
            # Any Area edit settles the one-time install default: an owner who
            # sets and then clears it before the panel's MAC is known keeps it blank.
            async_settle_install_area(hass, entry)

    return hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, registry_changed)


@callback
def async_follow_panel_name(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: HaPaneldDataUpdateCoordinator
) -> Callable[[], None]:
    """Deliver an owner rename or the name a replacement still needs to adopt.

    An owner edit ends the inherited name. Clearing the alias then withdraws
    delivery. A setting response does not confirm a vendor UI rename.
    """
    registry = dr.async_get(hass)
    task: asyncio.Task[None] | None = None
    attempted: tuple[str, str] | None = None
    closed = False

    def desired_name() -> str | None:
        device = registry.async_get_device_by_identifier(
            (DOMAIN, entry.entry_id), entry.entry_id
        )
        if device is None:
            return None
        name = device.name_by_user or entry.data.get(CONF_REPLACED, {}).get("name")
        return name if name and name.strip() else None

    @callback
    def answered(did: str, name: str, reply: CommandOutcome) -> None:
        # The owner can rename the panel before the next poll. A late reply
        # on the same session still confirms that the panel took this name.
        if (
            not closed
            and reply.outcome == OUTCOME_APPLIED
            and isinstance(reply.result, dict | None)
            and entry.unique_id == did
            and entry.data.get(CONF_REPLACED, {}).get("name") == name
        ):
            _settle_replacement_name(hass, entry)

    async def deliver() -> None:
        nonlocal attempted, task
        try:
            while not closed and not hass.is_stopping:
                name = desired_name()
                session = async_get_sessions(hass).get(entry.entry_id)
                if (
                    name is None
                    or not session_manages(session)
                    or coordinator.identity_mismatch
                ):
                    return
                assert session is not None
                key = (session.token, name)
                if key == attempted:
                    return
                # Refusals are retried on reconnect or a new owner rename,
                # never on each poll of a panel that cannot accept the setting.
                attempted = key
                try:
                    await async_manage(
                        hass,
                        session,
                        MANAGE_SETTINGS,
                        on_outcome=partial(answered, session.did, name),
                        settings={"friendly_name": name},
                    )
                except HomeAssistantError as err:
                    _LOGGER.warning(
                        "%s: the panel did not accept the Home Assistant name: %s",
                        entry.title,
                        err,
                    )
                # Read the registry again: changes made during delivery coalesce
                # to the latest alias, without concurrent writes arriving late.
        finally:
            task = None

    @callback
    def changed() -> None:
        nonlocal task, attempted
        if closed:
            return
        if desired_name() is None:
            attempted = None
            return
        if task is None or task.done():
            task = hass.async_create_background_task(
                deliver(),
                f"{DOMAIN} deliver device name {entry.entry_id}",
                # Session-open listeners run before the hello grant is sent.
                eager_start=False,
            )

    @callback
    def registry_changed(event: Event[dr.EventDeviceRegistryUpdatedData]) -> None:
        if event.data["action"] != "update":
            return
        if "name_by_user" not in event.data["changes"]:
            return
        device = registry.async_get(event.data["device_id"])
        if (
            device is not None
            and device.config_entry_id == entry.entry_id
            and (DOMAIN, entry.entry_id) in device.identifiers
        ):
            _settle_replacement_name(hass, entry)
            changed()

    unsubscribe_registry = hass.bus.async_listen(
        dr.EVENT_DEVICE_REGISTRY_UPDATED, registry_changed
    )
    unsubscribe_coordinator = coordinator.async_add_listener(changed)

    @callback
    def close() -> None:
        nonlocal closed
        closed = True
        unsubscribe_registry()
        unsubscribe_coordinator()
        if task is not None:
            task.cancel()

    changed()
    return close
