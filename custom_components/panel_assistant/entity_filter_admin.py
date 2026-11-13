"""Administrator reads of authoritative filter documents, without editing them."""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.components.websocket_api.messages import (
    message_to_json_bytes,
    result_message,
)
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .entity_filter_documents import DATA_DOCUMENTS, EntityFilterDocuments

MAX_RESPONSE_BYTES = 262_144
_DATA_REGISTERED = "entity_filter_admin_registered"
_PREFIX = "panel_assistant/entity_filter/document/"
_FIELDS = ("static", "candidates", "pins", "exclusions", "observed")
_METADATA = (
    "dashboard",
    "identity",
    "incarnation",
    "revision",
    "source_revision",
    "analyzer_version",
    "audit_generation",
    "analysis_available",
    "analyzed_at",
    "structural",
)
_FINDING_FIELDS = ("type", "view", "source", "reason", "size", "limit")


def _integer(value: Any) -> int:
    if type(value) is not int:
        raise vol.Invalid("Expected an integer")
    return value


_OFFSET = vol.All(_integer, vol.Range(min=0))
_LIMIT = vol.All(_integer, vol.Range(min=1, max=100))


def _metadata(document: dict[str, Any], unavailable: str | None) -> dict[str, Any]:
    result = {key: copy.deepcopy(document.get(key)) for key in _METADATA}
    result["analysis_available"] = bool(
        document["analysis_available"] and unavailable is None
    )
    result["last_good"] = (
        not result["analysis_available"] and document.get("analyzed_at") is not None
    )
    binding = document.get("source_binding")
    result["source_binding"] = (
        {key: binding.get(key) for key in ("version", "hash", "revision")}
        if binding is not None
        else None
    )
    result["counts"] = {key: len(document.get(key, ())) for key in _FIELDS}
    result["unavailable"] = unavailable
    change = document.get("last_change")
    result["last_change"] = (
        {
            "reasons": copy.deepcopy(change.get("reasons", [])),
            "at": change.get("at"),
            "added": len(change.get("added", ())),
            "removed": len(change.get("removed", ())),
        }
        if change is not None
        else None
    )
    raw = document.get("raw_observations", {})
    result["raw_diagnostics"] = {
        "ids": len(raw.get("ids", {})),
        "bytes": raw.get("bytes", 0),
        "dropped": copy.deepcopy(raw.get("dropped", {})),
    }
    return result


def _unavailable(service: EntityFilterDocuments, dashboard: str) -> str | None:
    return (
        service.unavailable.get(dashboard)
        or service.unavailable.get("adapter")
        or service.unavailable.get("index")
    )


def _page(items: list[Any], offset: int, limit: int) -> dict[str, Any]:
    end = offset + limit
    return {
        "items": items[offset:end],
        "total": len(items),
        "next_offset": end if end < len(items) else None,
    }


def _project(
    document: dict[str, Any], unavailable: str | None, msg: dict[str, Any]
) -> dict[str, Any]:
    """Project only public read fields; fingerprint is never source identity."""
    metadata = _metadata(document, unavailable)
    fields = {key: sorted(document[key]) for key in _FIELDS}
    findings = [
        {key: finding.get(key) for key in _FINDING_FIELDS}
        for finding in document["findings"]
    ]
    # This fingerprint fences pagination of this read projection only. It is
    # neither the saved-source binding nor an edit-concurrency token.
    fingerprint = hashlib.sha256(
        b"pa-entity-filter-document-read-v1\0"
        + json.dumps(
            [metadata, fields, findings],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    ids = sorted(set().union(*(document[key] for key in _FIELDS)))
    page = _page(ids, msg["offset"], msg["limit"])
    members = {key: set(document[key]) for key in _FIELDS}
    page["items"] = [
        {
            "entity_id": entity_id,
            **{
                label: entity_id in members[key]
                for key, label in (
                    ("static", "static"),
                    ("candidates", "candidate"),
                    ("pins", "pinned"),
                    ("exclusions", "excluded"),
                    ("observed", "observed"),
                )
            },
        }
        for entity_id in page["items"]
    ]
    return {
        "read_only": True,
        "serving": False,
        "snapshot": fingerprint,
        "document": metadata,
        "entities": page,
        "findings": _page(findings, msg["findings_offset"], msg["findings_limit"]),
    }


async def _read(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
    *,
    listing: bool,
) -> None:
    closed = False
    subscription_key = object()

    def disconnected() -> None:
        nonlocal closed
        closed = True

    connection.subscriptions[subscription_key] = disconnected
    error: str | None = None
    result: dict[str, Any] = {}
    try:
        service: EntityFilterDocuments | None = hass.data.get(DOMAIN, {}).get(
            DATA_DOCUMENTS
        )
        if service is None:
            error = "analysis_unavailable"
        else:
            async with service.lock:
                if listing:
                    rows = [
                        _metadata(document, _unavailable(service, key))
                        for key, document in sorted(service.documents.items())
                    ]
                    result = {
                        "read_only": True,
                        "serving": False,
                        "unavailable": service.unavailable.get("adapter")
                        or service.unavailable.get("index"),
                        "documents": _page(rows, msg["offset"], msg["limit"]),
                    }
                    document = None
                    unavailable = None
                else:
                    document = await service.async_get_document(msg["dashboard"])
                    unavailable = _unavailable(service, msg["dashboard"])
            if not listing:
                if document is None:
                    error = unavailable or "not_found"
                elif (
                    "incarnation" in msg
                    and document["incarnation"] != msg["incarnation"]
                ):
                    error = "stale_incarnation"
                else:
                    result = await hass.async_add_executor_job(
                        _project, document, unavailable, msg
                    )
                    if "snapshot" in msg and result["snapshot"] != msg["snapshot"]:
                        error = "snapshot_changed"

        # The lock and projection can await while an administrator is revoked
        # or their socket closes. Authenticate again before publishing anything.
        current_user = await hass.auth.async_get_user(connection.user.id)
        if closed:
            return
        if (
            current_user is None
            or not current_user.is_active
            or not current_user.is_admin
        ):
            connection.send_error(msg["id"], "unauthorized", "Administrator required")
        elif error is not None:
            connection.send_error(msg["id"], error, error)
        elif (
            len(message_to_json_bytes(result_message(msg["id"], result)))
            > MAX_RESPONSE_BYTES
        ):
            connection.send_error(
                msg["id"], "snapshot_too_large", "Requested document page is too large"
            )
        else:
            connection.send_result(msg["id"], result)
    finally:
        connection.subscriptions.pop(subscription_key, None)


@require_admin
@websocket_command(
    {
        vol.Required("type"): _PREFIX + "list",
        vol.Optional("offset", default=0): _OFFSET,
        vol.Optional("limit", default=50): _LIMIT,
    }
)
@async_response
async def ws_list(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """List bounded metadata pages from existing active documents."""
    await _read(hass, connection, msg, listing=True)


@require_admin
@websocket_command(
    {
        vol.Required("type"): _PREFIX + "get",
        vol.Required("dashboard"): vol.All(str, vol.Match(r"^[a-z0-9_-]{1,256}$")),
        vol.Optional("incarnation"): vol.All(str, vol.Length(min=1, max=128)),
        vol.Optional("snapshot"): vol.All(str, vol.Match(r"^[a-f0-9]{64}$")),
        vol.Optional("offset", default=0): _OFFSET,
        vol.Optional("limit", default=50): _LIMIT,
        vol.Optional("findings_offset", default=0): _OFFSET,
        vol.Optional("findings_limit", default=50): _LIMIT,
    }
)
@async_response
async def ws_get(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Read independent entity/finding pages without analysis or edits."""
    await _read(hass, connection, msg, listing=False)


async def async_setup_filter_admin(hass: HomeAssistant) -> None:
    """Register the separate read-only commands once after documents exist."""
    data = hass.data.setdefault(DOMAIN, {})
    if data.get(_DATA_REGISTERED):
        return
    websocket_api.async_register_command(hass, ws_list)
    websocket_api.async_register_command(hass, ws_get)
    data[_DATA_REGISTERED] = True
