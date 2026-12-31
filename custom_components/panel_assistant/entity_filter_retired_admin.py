"""Bounded administrator reads, adoption and removal of retired intent."""

from __future__ import annotations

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
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .entity_filter_admin_pages import (
    _LIMIT,
    _OFFSET,
    MAX_RESPONSE_BYTES,
    _integer,
    _page,
)
from .entity_filter_documents import EntityFilterDocuments
from .entity_filter_retirement import retired_catalogue_snapshot, retired_snapshot
from .entity_filter_seed_schema import ManualEditError
from .entity_filter_store import DATA_DOCUMENTS

_PREFIX = "panel_assistant/entity_filter/document/retired/"
_DATA_REGISTERED = "entity_filter_retired_admin_registered"
_DASHBOARD = vol.All(str, vol.Match(r"^[a-z0-9_-]{1,256}\Z"))
_RETIRED_INCARNATION = vol.All(str, vol.Match(r"^[a-f0-9]{32}\Z"))
_SNAPSHOT = vol.All(str, vol.Match(r"^[a-f0-9]{64}\Z"))


def _list_page(rows: list[dict[str, Any]], msg: dict[str, Any]) -> dict[str, Any]:
    return {
        "read_only": True,
        "serving": False,
        "snapshot": retired_catalogue_snapshot(rows),
        "retired": _page(rows, msg["offset"], msg["limit"]),
    }


def _archive_page(document: dict[str, Any], msg: dict[str, Any]) -> dict[str, Any]:
    metadata = {
        key: document[key]
        for key in ("dashboard", "identity", "incarnation", "retired_at")
    }
    metadata["edit_revision"] = document.get("edit_revision", 0)
    metadata["counts"] = {
        "pins": len(document["pins"]),
        "exclusions": len(document["exclusions"]),
    }
    pins = _page(sorted(document["pins"]), msg["offset"], msg["limit"])
    manual = document.get("manual_entries", {})
    pins["items"] = [
        {
            "entity_id": entity_id,
            **(
                {
                    "manual": {
                        key: manual[entity_id][key] for key in ("mode", "actor", "at")
                    }
                }
                if entity_id in manual
                else {}
            ),
        }
        for entity_id in pins["items"]
    ]
    return {
        "read_only": True,
        "serving": False,
        "snapshot": retired_snapshot(document),
        "document": metadata,
        "pins": pins,
    }


async def _handle(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
    action: str,
) -> None:
    closed = False
    subscription_key = object()

    def disconnected() -> None:
        nonlocal closed
        closed = True

    async def authorized() -> bool:
        user = await hass.auth.async_get_user(connection.user.id)
        return bool(
            not closed and user is not None and user.is_active and user.is_admin
        )

    connection.subscriptions[subscription_key] = disconnected
    result: dict[str, Any] = {}
    error: str | None = None
    snapshot: Any
    try:
        service: EntityFilterDocuments | None = hass.data.get(DOMAIN, {}).get(
            DATA_DOCUMENTS
        )
        if service is None:
            error = "analysis_unavailable"
        else:
            try:
                if action == "remove":
                    result = await service.retirement.async_remove_retired(
                        msg["dashboard"],
                        msg["retired_incarnation"],
                        retired_snapshot=msg["retired_snapshot"],
                        actor_id=connection.user.id,
                        authorize=authorized,
                    )
                    result |= {"stored": True, "serving": False}
                elif action == "adopt_pins":
                    result = await service.retirement.async_adopt_retired_pins(
                        msg["dashboard"],
                        msg["retired_incarnation"],
                        retired_snapshot=msg["retired_snapshot"],
                        incarnation=msg["incarnation"],
                        edit_revision=msg["edit_revision"],
                        actor_id=connection.user.id,
                        authorize=authorized,
                    )
                    result |= {"stored": True, "serving": False}
                else:
                    async with service.lock:
                        if action == "list":
                            snapshot = await service.retirement.async_list_retired()
                        else:
                            snapshot = await service.retirement.async_get_retired(
                                msg["dashboard"], msg["retired_incarnation"]
                            )
                    project = _list_page if action == "list" else _archive_page
                    result = await hass.async_add_executor_job(project, snapshot, msg)
                    if "snapshot" in msg and msg["snapshot"] != result["snapshot"]:
                        error = "snapshot_changed"
            except ManualEditError as err:
                error = err.code
            except HomeAssistantError, OSError:
                error = "storage_error"
        current_admin = await authorized()
        if closed:
            return
        if not current_admin:
            connection.send_error(msg["id"], "unauthorized", "Administrator required")
        elif error is not None:
            connection.send_error(msg["id"], error, error)
        elif (
            len(message_to_json_bytes(result_message(msg["id"], result)))
            > MAX_RESPONSE_BYTES
        ):
            connection.send_error(
                msg["id"], "result_limit", "Requested page is too large"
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
        vol.Optional("snapshot"): _SNAPSHOT,
    }
)
@async_response
async def ws_list(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Read one page of safe retired catalogue metadata."""
    await _handle(hass, connection, msg, "list")


@require_admin
@websocket_command(
    {
        vol.Required("type"): _PREFIX + "get",
        vol.Required("dashboard"): _DASHBOARD,
        vol.Required("retired_incarnation"): _RETIRED_INCARNATION,
        vol.Optional("offset", default=0): _OFFSET,
        vol.Optional("limit", default=50): _LIMIT,
        vol.Optional("snapshot"): _SNAPSHOT,
    }
)
@async_response
async def ws_get(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Read one page of historical pins without creating an active scope."""
    await _handle(hass, connection, msg, "get")


@require_admin
@websocket_command(
    {
        vol.Required("type"): _PREFIX + "adopt_pins",
        vol.Required("dashboard"): _DASHBOARD,
        vol.Required("retired_incarnation"): _RETIRED_INCARNATION,
        vol.Required("retired_snapshot"): _SNAPSHOT,
        vol.Required("incarnation"): vol.All(str, vol.Length(min=1, max=128)),
        vol.Required("edit_revision"): vol.All(
            _integer, vol.Range(min=0, max=2**53 - 1)
        ),
    }
)
@async_response
async def ws_adopt_pins(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Explicitly import this route's historical pins using current edit custody."""
    await _handle(hass, connection, msg, "adopt_pins")


@require_admin
@websocket_command(
    {
        vol.Required("type"): _PREFIX + "remove",
        vol.Required("dashboard"): _DASHBOARD,
        vol.Required("retired_incarnation"): _RETIRED_INCARNATION,
        vol.Required("retired_snapshot"): _SNAPSHOT,
    }
)
@async_response
async def ws_remove(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Remove only the explicitly selected archived document."""
    await _handle(hass, connection, msg, "remove")


async def async_setup_entity_filter_retired_admin(hass: HomeAssistant) -> None:
    """Register retired commands without initializing documents or scopes."""
    data = hass.data.setdefault(DOMAIN, {})
    if data.get(_DATA_REGISTERED):
        return
    websocket_api.async_register_command(hass, ws_list)
    websocket_api.async_register_command(hass, ws_get)
    websocket_api.async_register_command(hass, ws_adopt_pins)
    websocket_api.async_register_command(hass, ws_remove)
    data[_DATA_REGISTERED] = True
