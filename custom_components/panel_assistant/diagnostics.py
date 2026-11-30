"""Diagnostics support for ha-paneld."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from . import HaPaneldConfigEntry
from .build import INTEGRATION_BUILD
from .const import CONF_CUTOVER, CONF_TRANSPORT_USER_ID, DOMAIN
from .coordinator import PanelSnapshot
from .repairs_restart import restart_pending
from .transport_sessions import session_diagnostics

# The record of an earlier move off MQTT names identities and MQTT IDs, and is
# not shown. The supported channels are shown, but not the identity that
# described them.
_ENTRY_KEYS_TO_REDACT = {
    CONF_ADDRESS,
    CONF_TRANSPORT_USER_ID,
    CONF_CUTOVER,
    "did",
    "identity_pending",
    "previous_installation_identity",
}
_HEALTH_KEYS_TO_REDACT = {
    "panel_id",
    "discovery_id",
    "legacy_discovery_id",
    "adb_serial",
}
_STATUS_KEYS_TO_REDACT = {"serial_number", "network_macs"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: HaPaneldConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for a config entry."""
    transport = session_diagnostics(hass, entry.entry_id)
    return {
        **_diagnostics(entry),
        "device": _device(hass, entry),
        "restart_pending": restart_pending(hass),
        "transport": transport,
    }


def _device(hass: HomeAssistant, entry: HaPaneldConfigEntry) -> dict[str, Any] | None:
    """Name the panel model even when its status read is failing; the card keeps it."""
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    if device is None:
        return None
    return {
        "manufacturer": device.manufacturer,
        "model": device.model,
        "hw_version": device.hw_version,
        "sw_version": device.sw_version,
    }


def panel_report_section(
    hass: HomeAssistant, entry_id: str | None, *, redact: bool
) -> dict[str, Any]:
    """Open a support report with what Panel Assistant holds about the panel.

    The same cached facts as Download diagnostics, read without contacting the
    panel. A report sent to the developer keeps the panel's identifiers, which
    reconcile reports about one device; a copy for pasting in public hides them.
    """
    entry = hass.config_entries.async_get_entry(entry_id) if entry_id else None
    if entry is None or entry.domain != DOMAIN:
        return {
            "note": (
                "No panel in Home Assistant matches this report, so it has no "
                "panel status (for example an install before the panel was added)."
            )
        }
    section = {
        **_diagnostics(entry, redact=redact),
        "device": _device(hass, entry),
        "transport": session_diagnostics(hass, entry.entry_id),
    }
    if not redact:
        # Where Home Assistant reaches the panel; the entry record above keeps
        # hiding it, with the account it is bound to.
        address = getattr(getattr(_coordinator(entry), "client", None), "address", None)
        section["address"] = {
            "stored": entry.data.get(CONF_ADDRESS),
            "polled": getattr(address, "stored_value", None),
        }
    return section


# A panel ID is often a word ("kitchen"), hidden only where it is a whole value
# such as a name; longer ones (discovery IDs, serials, MACs) are hidden inside
# any text, where no reason wording can contain them.
_MIN_IDENTIFIER_IN_TEXT = 12


def hide_panel_identifiers(hass: HomeAssistant, entry_id: str | None, data: Any) -> Any:
    """Hide the panel's identifiers in every value a copy for pasting repeats.

    The panel section already leaves them out, but a Repair's own text or a
    failure's details can carry one: a panel whose name fell back to its ID is
    named by that ID. Keys are never changed, so the report keeps its shape.
    """
    entry = hass.config_entries.async_get_entry(entry_id) if entry_id else None
    if entry is None or entry.domain != DOMAIN:
        return data
    snapshot = getattr(_coordinator(entry), "data", None)
    values: set[str] = {entry.unique_id} if entry.unique_id else set()
    if isinstance(snapshot, PanelSnapshot):
        health = snapshot.health.as_dict()
        values.update(
            str(health[key]) for key in _HEALTH_KEYS_TO_REDACT if health.get(key)
        )
        if snapshot.status is not None:
            hardware = snapshot.status.panel_assistant_hardware or {}
            serial = hardware.get("serial_number")
            if serial:
                values.add(str(serial))
            macs = hardware.get("network_macs")
            if isinstance(macs, list | tuple):
                values.update(str(mac) for mac in macs)
    in_text = sorted(
        (value for value in values if len(value) >= _MIN_IDENTIFIER_IN_TEXT),
        key=len,
        reverse=True,
    )

    def hide(value: Any) -> Any:
        if isinstance(value, str):
            if value in values:
                return "**REDACTED**"
            for identifier in in_text:
                value = value.replace(identifier, "**REDACTED**")
            return value
        if isinstance(value, dict):
            return {key: hide(item) for key, item in value.items()}
        if isinstance(value, list | tuple):
            return [hide(item) for item in value]
        return value

    return hide(data)


def _coordinator(entry: HaPaneldConfigEntry) -> Any:
    return getattr(getattr(entry, "runtime_data", None), "coordinator", None)


def _diagnostics(entry: HaPaneldConfigEntry, *, redact: bool = True) -> dict[str, Any]:
    """Build diagnostics only from cached data."""
    health_keys = _HEALTH_KEYS_TO_REDACT if redact else set()
    status_keys = _STATUS_KEYS_TO_REDACT if redact else set()
    runtime = getattr(entry, "runtime_data", None)
    if runtime is None:
        # Reloading, retrying or failed setup: nothing is cached to report.
        return {
            "integration_build": INTEGRATION_BUILD,
            "entry": async_redact_data(dict(entry.data), _ENTRY_KEYS_TO_REDACT),
            "state": entry.state.value,
            "last_update_success": None,
            "reachable": None,
            "connected": None,
            "snapshot_taken": None,
            "snapshot_age_seconds": None,
            "health": None,
            "status": None,
            "status_error": None,
        }
    coordinator = runtime.coordinator
    snapshot: PanelSnapshot | None = coordinator.data
    taken = getattr(coordinator, "last_update_success_time", None)
    taken = taken if isinstance(taken, datetime) else None
    return {
        "integration_build": INTEGRATION_BUILD,
        "entry": async_redact_data(dict(entry.data), _ENTRY_KEYS_TO_REDACT),
        "last_update_success": coordinator.last_update_success,
        "reachable": coordinator.reachable,
        "connected": coordinator.connected,
        # When the cached health and status below were read: a panel that has
        # stopped answering keeps its last-known values, and this says how old.
        "snapshot_taken": None if taken is None else taken.isoformat(),
        "snapshot_age_seconds": (
            None if taken is None else round((dt_util.utcnow() - taken).total_seconds())
        ),
        "health": (
            None
            if snapshot is None
            else async_redact_data(snapshot.health.as_dict(), health_keys)
        ),
        "status": (
            async_redact_data(snapshot.status.as_dict(), status_keys)
            if snapshot is not None and snapshot.status is not None
            else None
        ),
        "status_error": None if snapshot is None else snapshot.status_error,
    }
