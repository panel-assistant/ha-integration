"""Diagnostics support for ha-paneld."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from . import HaPaneldConfigEntry
from .address import MANAGED_DIRECT_ENDPOINT
from .build import INTEGRATION_BUILD
from .const import (
    CONF_CUTOVER,
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    CONF_REST_API_FALLBACK,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
)
from .coordinator import PanelSnapshot
from .entity_filter_documents import DATA_DOCUMENTS
from .entity_filter_shadow import async_collect_shadow
from .entity_filter_transport import native_filter_transport_selected
from .panel_storage import async_get_panel_storage
from .repairs_restart import restart_pending
from .transport_protocol import CAPABILITY_ENTITY_FILTER
from .transport_sessions import async_get_sessions, session_diagnostics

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
    shadow = await async_collect_shadow(hass, entry.entry_id)
    transport = session_diagnostics(hass, entry.entry_id)
    session = async_get_sessions(hass).get(entry.entry_id)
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
    documents = hass.data.get(DOMAIN, {}).get(DATA_DOCUMENTS)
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
    from .presence_sources import DATA_PRESENCE, PresenceSources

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


def _diagnostics(entry: HaPaneldConfigEntry) -> dict[str, Any]:
    """Build diagnostics only from cached data."""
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
            "health": None,
            "status": None,
            "status_error": None,
        }
    coordinator = runtime.coordinator
    snapshot: PanelSnapshot | None = coordinator.data
    status = None
    if snapshot is not None and snapshot.status is not None:
        values = snapshot.status.as_dict()
        if snapshot.health.discovery_id != entry.unique_id:
            values.pop("storage_usage", None)
            values.pop("storage_health", None)
        status = async_redact_data(values, _STATUS_KEYS_TO_REDACT)
    return {
        "integration_build": INTEGRATION_BUILD,
        "entry": async_redact_data(dict(entry.data), _ENTRY_KEYS_TO_REDACT),
        "last_update_success": coordinator.last_update_success,
        "reachable": coordinator.reachable,
        "connected": coordinator.connected,
        "health": (
            None
            if snapshot is None
            else async_redact_data(snapshot.health.as_dict(), _HEALTH_KEYS_TO_REDACT)
        ),
        "status": status,
        "status_error": None if snapshot is None else snapshot.status_error,
    }
