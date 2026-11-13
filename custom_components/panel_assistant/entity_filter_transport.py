"""Unregistered adapters for diagnostic dashboard observations.

Command registration and the entity_filter capability grant remain deferred.
These handlers delegate status and evidence admission to the common service.
"""

from __future__ import annotations

import json
import re
from typing import Any

import voluptuous as vol
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    websocket_command,
)
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .entity_filter_analyzer import is_entity_id
from .entity_filter_documents import DATA_DOCUMENTS, EntityFilterDocuments
from .entity_filter_observations import (
    MAX_REPORT_BYTES,
    ObservationError,
    validate_applied,
)
from .transport_protocol import (
    _bounded_list,
    _pattern,
    _session_token,
    _strict_bool,
    _strict_int,
)

_MAX_INTEGER = (1 << 53) - 1
_DASHBOARD = _pattern(re.compile(r"[a-z0-9_-]{1,64}"))
_NONCE = _pattern(re.compile(r"[A-Za-z0-9_-]{1,128}"))


def _view(value: Any) -> str:
    if type(value) is not str or len(value) > 255:
        raise vol.Invalid("expected a bounded view")
    return value


def _entity_id(value: Any) -> str:
    if type(value) is not str or not is_entity_id(value):
        raise vol.Invalid("expected an entity id")
    return value


def _applied(value: Any) -> dict[str, Any]:
    try:
        return validate_applied(value)
    except ObservationError as err:
        raise vol.Invalid("invalid applied status") from err


def _envelope(value: dict[str, Any]) -> dict[str, Any]:
    """Check the entire decoded wire envelope, including Core's message id."""
    _strict_int(0, _MAX_INTEGER)(value["id"])
    fields = {"context", "loaded_source", "lifecycle"}
    if fields.intersection(value) and not fields.issubset(value):
        raise vol.Invalid("incomplete source binding")
    try:
        size = len(
            json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        )
    except (TypeError, ValueError, UnicodeError) as err:
        raise vol.Invalid("invalid UTF-8 envelope") from err
    if size > MAX_REPORT_BYTES:
        raise vol.Invalid("envelope too large")
    return value


_REPORT_FIELDS = {
    vol.Required("dashboard"): _DASHBOARD,
    vol.Required("view"): _view,
    vol.Required("read"): _bounded_list(1024, _entity_id),
    vol.Required("missing"): _bounded_list(1024, _entity_id),
    vol.Required("dropped"): _strict_int(0, _MAX_INTEGER),
    vol.Required("complete"): _strict_bool,
    vol.Optional("context"): _pattern(re.compile(r"[\x00-\x7f]{1,128}")),
    vol.Optional("loaded_source"): {
        vol.Required("version"): "pa-lovelace-source-v1",
        vol.Required("hash"): _pattern(re.compile(r"[a-f0-9]{64}")),
    },
    vol.Optional("lifecycle"): {
        vol.Required("render_nonce"): _NONCE,
        vol.Required("qualified_start"): _strict_bool,
        vol.Required("activity_seq"): _strict_int(0, _MAX_INTEGER),
        vol.Required("quiet_ms"): _strict_int(0, _MAX_INTEGER),
        vol.Required("clean"): _strict_bool,
    },
}

REPORT_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Required("type"): f"{DOMAIN}/filter_report",
            vol.Required("session"): _session_token,
            vol.Required("applied"): _applied,
            **_REPORT_FIELDS,
        },
        extra=vol.PREVENT_EXTRA,
    ),
    _envelope,
)

BROWSER_REPORT_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Required("type"): f"{DOMAIN}/browser_filter_report",
            **_REPORT_FIELDS,
        },
        extra=vol.PREVENT_EXTRA,
    ),
    _envelope,
)

CONTEXT_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Required("type"): f"{DOMAIN}/filter_context",
            vol.Optional("session"): _session_token,
            vol.Required("dashboard"): _DASHBOARD,
            vol.Required("view"): _view,
            vol.Required("render_nonce"): _NONCE,
        },
        extra=vol.PREVENT_EXTRA,
    ),
    _envelope,
)


@websocket_command(REPORT_SCHEMA)
@async_response
async def ws_filter_report(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Admit one native report through the authenticated common operation."""
    documents: EntityFilterDocuments = hass.data[DOMAIN][DATA_DOCUMENTS]
    observations = documents.observations
    try:
        principal = observations.principal(connection, msg["session"])
        result = await observations.async_ingest_observation(
            principal,
            msg["dashboard"],
            msg["view"],
            msg["read"],
            msg["missing"],
            msg["dropped"],
            msg["complete"],
            context=msg.get("context"),
            loaded_source=msg.get("loaded_source"),
            stream=msg["applied"]["stream"],
            lifecycle=msg.get("lifecycle"),
            applied=msg["applied"],
        )
    except ObservationError as err:
        if err.code in ("invalid_format", "session_unknown"):
            connection.send_error(msg["id"], err.code, str(err))
            return
        reason = "analysis_unavailable"
        if err.code == "capability_not_granted":
            documents.observation_drops[err.code] = min(
                _MAX_INTEGER, documents.observation_drops.get(err.code, 0) + 1
            )
            reason = "evidence_only"
        connection.send_result(
            msg["id"],
            {"accepted": 0, "audit": {"status": "incomplete", "reason": reason}},
        )
        return
    connection.send_result(msg["id"], result.as_dict())


@websocket_command(BROWSER_REPORT_SCHEMA)
@async_response
async def ws_browser_filter_report(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Admit browser diagnostics; production registration remains deferred."""
    documents: EntityFilterDocuments = hass.data[DOMAIN][DATA_DOCUMENTS]
    observations = documents.observations
    try:
        principal = observations.principal(connection)
        result = await observations.async_ingest_observation(
            principal,
            msg["dashboard"],
            msg["view"],
            msg["read"],
            msg["missing"],
            msg["dropped"],
            msg["complete"],
            context=msg.get("context"),
            loaded_source=msg.get("loaded_source"),
            stream="unfiltered",
            lifecycle=msg.get("lifecycle"),
        )
    except ObservationError as err:
        if err.code in ("invalid_format", "session_unknown"):
            connection.send_error(msg["id"], err.code, str(err))
            return
        connection.send_result(
            msg["id"],
            {
                "accepted": 0,
                "audit": {"status": "incomplete", "reason": "analysis_unavailable"},
            },
        )
        return
    connection.send_result(msg["id"], result.as_dict())


@websocket_command(CONTEXT_SCHEMA)
@async_response
async def ws_filter_context(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Begin a browser or native lease; registration remains deferred."""
    documents: EntityFilterDocuments = hass.data[DOMAIN][DATA_DOCUMENTS]
    try:
        principal = documents.observations.principal(connection, msg.get("session"))
        result = await documents.observations.async_begin_render(
            principal, msg["dashboard"], msg["view"], msg["render_nonce"]
        )
    except ObservationError as err:
        code = (
            "analysis_unavailable" if err.code == "capability_not_granted" else err.code
        )
        connection.send_error(msg["id"], code, str(err))
        return
    connection.send_result(msg["id"], result)
