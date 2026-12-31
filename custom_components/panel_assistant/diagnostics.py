"""Diagnostics support for ha-paneld."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .address import MANAGED_DIRECT_ENDPOINT
from .build import INTEGRATION_BUILD
from .const import (
    CONF_CUTOVER,
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    CONF_REST_API_FALLBACK,
    CONF_TRANSPORT_USER_ID,
    CONF_WEBVIEW_OWNERSHIP,
    DOMAIN,
)
from .device_areas import entity_area_id
from .entity_filter_delivery_plan import PanelFilterPlan, async_plan_panel_filter
from .entity_filter_observations import native_filter_transport_selected
from .entity_filter_shadow import async_collect_shadow
from .entity_filter_store import DATA_DOCUMENTS
from .identity_records import CONF_MOVE, CONF_REPLACED
from .panel_storage import async_get_panel_storage
from .presence_sources import DATA_PRESENCE, PresenceSources
from .repairs_restart import restart_pending
from .runtime import HaPaneldConfigEntry, PanelSnapshot
from .transport_protocol import CAPABILITY_ENTITY_FILTER
from .transport_sessions import PanelSession, async_get_sessions, session_diagnostics

# The record of an earlier move off MQTT names identities and MQTT IDs, and is
# not shown. The supported channels are shown, but not the identity that
# described them.
_ENTRY_KEYS_TO_REDACT = {
    CONF_ADDRESS,
    CONF_TRANSPORT_USER_ID,
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    CONF_CUTOVER,
    CONF_REST_API_FALLBACK,
    MANAGED_DIRECT_ENDPOINT,
    CONF_MOVE,
    CONF_REPLACED,
    CONF_WEBVIEW_OWNERSHIP,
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
_STATUS_KEYS_TO_REDACT = {"serial_number", "network_macs", "ownership"}


def _areas_coverage(
    hass: HomeAssistant,
    plan: PanelFilterPlan,
    session: PanelSession,
    status: dict[str, Any],
) -> dict[str, Any]:
    """Compare possible Areas inputs with the plan, never certify rendered cards."""
    if (
        plan.status != "diagnostic"
        or plan.user_id != session.user_id
        or status["dashboard"] not in plan.scope
    ):
        return {"status": "unavailable"}

    # Areas can use explicit environmental sensors outside their own area.
    # Include all readable members, even ones a particular view might omit.
    areas = list(ar.async_get(hass).async_list_areas())
    area_ids = {area.id for area in areas}
    members = {
        entity_id
        for area in areas
        for entity_id in (area.temperature_entity_id, area.humidity_entity_id)
        if entity_id
    }
    members.update(
        entity.entity_id
        for entity in er.async_get(hass).entities.values()
        if entity_area_id(hass, entity) in area_ids
    )
    permissions = session.connection.user.permissions
    candidates = {
        entity_id
        for entity_id in members
        if hass.states.get(entity_id) is not None
        and permissions.check_entity(entity_id, POLICY_READ)
    }
    missing = candidates.difference(plan.entity_ids)
    applied = status["applied"]
    matches = (
        applied["authority"] == "server"
        and applied["stream"] == "filtered"
        and applied["pending"] is None
        and applied["hash"] == plan.filter_hash
        and applied["count"] == len(plan.entity_ids)
    )
    result = "render_check_required" if matches else "not_applied"
    return {
        "status": "missing_candidates" if missing else result,
        "candidates": len(candidates),
        "missing": len(missing),
        "applied_matches": matches,
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: HaPaneldConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for a config entry."""
    shadow = await async_collect_shadow(hass, entry.entry_id)
    documents = hass.data.get(DOMAIN, {}).get(DATA_DOCUMENTS)
    sessions = async_get_sessions(hass)
    current = sessions.get(entry.entry_id)
    plan = None
    if (
        current is not None
        and current.filter_status is not None
        and documents is not None
        and documents.areas_dashboards.intersection(
            documents.scopes.get(entry.entry_id, ())
        )
    ):
        plan = await async_plan_panel_filter(
            hass, entry.entry_id, require_published_readiness=True
        )
    transport = session_diagnostics(hass, entry.entry_id)
    session = sessions.get(entry.entry_id)
    if (
        session is not None
        and session.filter_status is not None
        and CAPABILITY_ENTITY_FILTER in session.capabilities
        and native_filter_transport_selected(hass, entry.entry_id)
        and session.connection.user.is_active
        and session.user_id == session.connection.user.id
        and session.user_id == entry.data.get(CONF_TRANSPORT_USER_ID)
    ):
        # Report only the scalars accepted on this connection.
        status = session.filter_status
        transport["filter_status"] = {
            "received_at": status["received_at"],
            "applied": {
                key: status["applied"][key]
                for key in ("authority", "hash", "count", "stream", "pending")
            },
        }
        if plan is not None and current is session:
            transport["filter_status"]["areas_coverage"] = _areas_coverage(
                hass, plan, session, status
            )
    storage = async_get_panel_storage(hass)
    history = storage.get(entry.entry_id, entry.unique_id) if storage else None
    runtime = getattr(entry, "runtime_data", None)
    return {
        **_diagnostics(entry),
        "entity_filter": documents.diagnostics() if documents is not None else None,
        "entity_filter_shadow": shadow,
        "device": _device(hass, entry),
        "restart_pending": restart_pending(hass),
        "presence_sources": _presence(hass),
        "transport": transport,
        "storage_usage_history": (
            {
                **history.as_dict(),
                "current_report": (
                    runtime is not None
                    and runtime.coordinator.reported_storage_usage == history.latest
                ),
            }
            if history is not None
            else None
        ),
    }


def _presence(hass: HomeAssistant) -> dict[str, Any] | None:
    """What working out presence and light history once has cost, fleet-wide."""
    sources = hass.data.get(DOMAIN, {}).get(DATA_PRESENCE)
    return sources.diagnostics() if isinstance(sources, PresenceSources) else None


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
    status = None
    if snapshot is not None and snapshot.status is not None:
        values = snapshot.status.as_dict()
        if snapshot.health.discovery_id != entry.unique_id:
            values.pop("storage_usage", None)
            values.pop("storage_health", None)
        status = async_redact_data(values, status_keys)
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
        "status": status,
        "status_error": None if snapshot is None else snapshot.status_error,
    }
