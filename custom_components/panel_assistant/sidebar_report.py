"""Let an administrator review and send a connection report or feedback."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from secrets import token_urlsafe
from time import monotonic
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN
from .panel_names import panel_display_name
from .runtime import async_get_log_router
from .support_links import report_issue_url
from .support_report import (
    async_send_support_report,
    async_upload_support_report,
    compact_support_report,
    render_support_report,
    support_report_header,
)
from .transport_sessions import live_ui_session

if TYPE_CHECKING:
    from .coordinator import HaPaneldDataUpdateCoordinator

_REPORT_TTL = 600
_MAX_PREVIEWS = 64
Scope = tuple[str, str, str]


@dataclass(slots=True)
class _Preview:
    token: str
    expires: float
    identity: str | None
    route: str
    body: str
    compact: str
    reference: str | None = None


def _previews(hass: HomeAssistant) -> OrderedDict[Scope, _Preview]:
    previews: OrderedDict[Scope, _Preview] = hass.data.setdefault(
        f"{DOMAIN}.sidebar_report_previews", OrderedDict()
    )
    return previews


def _scope(connection: ActiveConnection, entry_id: str) -> Scope:
    if connection.user is None or connection.refresh_token_id is None:
        raise Unauthorized
    return connection.user.id, connection.refresh_token_id, entry_id


def _connection_failure(
    hass: HomeAssistant, entry_id: str
) -> tuple[ConfigEntry, HaPaneldDataUpdateCoordinator] | None:
    entry = hass.config_entries.async_get_entry(entry_id)
    if (
        entry is None
        or entry.domain != DOMAIN
        or entry.state is not ConfigEntryState.LOADED
        or live_ui_session(hass, entry_id) is not None
    ):
        return None
    coordinator = entry.runtime_data.coordinator
    return (entry, coordinator) if coordinator.restart_notice is None else None


@require_admin
@websocket_command(
    {
        vol.Required("type"): "panel_assistant/sidebar_report",
        vol.Required("entry_id"): str,
    }
)
@callback
def ws_sidebar_report(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Build a reviewable snapshot from the selected panel only."""
    entry_id = msg["entry_id"]
    scope = _scope(connection, entry_id)
    failure = _connection_failure(hass, entry_id)
    if failure is None:
        connection.send_error(
            msg["id"], "not_available", "No sidebar connection report is available."
        )
        return
    entry, coordinator = failure
    evidence = coordinator.connection_evidence
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry_id), entry_id
    )
    route = str(coordinator.client.address.base_url)
    event = {
        "kind": "panel_unreachable",
        "reason": "sidebar_session_unavailable"
        if coordinator.available
        else "address_unreachable",
        "panel": {
            "name": panel_display_name(hass, entry),
            "address": route,
            "model": device.model if device else None,
        },
        "health": {
            "last_success": evidence["last_success"],
            "last_attempt": evidence["attempt"],
            "live_session": evidence["live_session"],
        },
        "routes": evidence.get("recovery", []),
        "panel_logs": async_get_log_router(hass).recent_app_warnings(entry),
    }
    events = [event]
    body = render_support_report({"events": events}, for_upload=True)
    previews = _previews(hass)
    now = monotonic()
    for key, previous in list(previews.items()):
        if previous.expires <= now:
            del previews[key]
    preview = previews.get(scope)
    if preview is None or preview.body != body or preview.identity != entry.unique_id:
        preview = _Preview(
            token=token_urlsafe(24),
            expires=now + _REPORT_TTL,
            identity=entry.unique_id,
            route=route,
            body=body,
            compact=compact_support_report({}, events),
        )
        previews[scope] = preview
    previews.move_to_end(scope)
    if len(previews) > _MAX_PREVIEWS:
        previews.popitem(last=False)
    connection.send_result(
        msg["id"], {"token": preview.token, "report": preview.compact}
    )


@callback
def _send_receipt(connection: ActiveConnection, msg_id: int, reference: str) -> None:
    """Answer the reference and the GitHub issue that already names it."""
    connection.send_result(
        msg_id,
        {
            "reference": reference,
            "issue_url": report_issue_url(reference, title="Panel problem"),
        },
    )


@require_admin
@websocket_command(
    {
        vol.Required("type"): "panel_assistant/sidebar_report/send",
        vol.Required("entry_id"): str,
        vol.Required("token"): vol.All(str, vol.Length(max=64)),
    }
)
@async_response
async def ws_sidebar_report_send(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Send only the reviewed snapshot and return its receipt."""
    scope = _scope(connection, msg["entry_id"])
    preview = _previews(hass).get(scope)
    if (
        preview is None
        or preview.expires <= monotonic()
        or preview.token != msg["token"]
    ):
        connection.send_error(msg["id"], "stale_report", "Open a new report preview.")
        return
    if preview.reference is not None:
        _send_receipt(connection, msg["id"], preview.reference)
        return
    failure = _connection_failure(hass, msg["entry_id"])
    if failure is None:
        connection.send_error(
            msg["id"], "not_available", "No sidebar connection report is available."
        )
        return
    entry, coordinator = failure
    if (
        entry.unique_id != preview.identity
        or str(coordinator.client.address.base_url) != preview.route
    ):
        connection.send_error(msg["id"], "stale_report", "Open a new report preview.")
        return

    async def remember(reference: str) -> None:
        preview.reference = reference

    reference = await async_send_support_report(
        hass, ("sidebar", scope, preview.token), preview.body, remember
    )
    if reference is None:
        connection.send_error(msg["id"], "send_failed", "The report could not be sent.")
        return
    _send_receipt(connection, msg["id"], reference)


@require_admin
@websocket_command(
    {
        vol.Required("type"): "panel_assistant/feedback",
        vol.Required("message"): vol.All(
            str, vol.Length(max=4000), str.strip, vol.Length(min=1)
        ),
        vol.Optional("model"): vol.All(str, vol.Length(min=1, max=256)),
        vol.Optional("app_version"): vol.All(str, vol.Length(min=1, max=256)),
        vol.Required("include_integration"): bool,
    }
)
@async_response
async def ws_feedback(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Send the owner's message and only the fields selected in the form."""
    event: dict[str, Any] = {"kind": "feedback", "reason": msg["message"]}
    if "model" in msg:
        event["panel"] = {"model": msg["model"]}
    if "app_version" in msg:
        event["app_version"] = msg["app_version"]
    details: dict[str, Any] = {"events": [event]}
    if msg["include_integration"]:
        details["panel_assistant"] = support_report_header()["panel_assistant"]
    body = render_support_report(details, for_upload=True, include_versions=False)
    reference = await async_upload_support_report(hass, body, include_versions=False)
    if reference is None:
        connection.send_error(msg["id"], "send_failed", "Feedback could not be sent.")
        return
    connection.send_result(msg["id"], {"reference": reference})


@callback
def async_setup_sidebar_report(hass: HomeAssistant) -> None:
    """Register the sidebar report commands."""
    websocket_api.async_register_command(hass, ws_sidebar_report)
    websocket_api.async_register_command(hass, ws_sidebar_report_send)
    websocket_api.async_register_command(hass, ws_feedback)
