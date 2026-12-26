"""Let an administrator ask the developer from the sidebar.

A message, a report on the panel the sidebar shows, or both. Automatic sends
them; Manual only answers with the text to copy, so removing it means deleting
``ws_sidebar_report_copy`` and ``_copy``.
"""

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
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN
from .panel_names import panel_display_name
from .panel_report import async_panel_report, panel_report_copy
from .runtime import async_get_log_router
from .support_links import report_issue_url
from .support_report import (
    async_upload_support_report,
    compact_support_report,
    render_support_report,
)

_REQUEST: dict[str | vol.Marker, Any] = {
    # Without a panel only the message and the versions go.
    vol.Optional("entry_id"): str,
    # The report the dialog named: what Home Assistant knows about a panel that
    # does not open, or the panel's own. Shown and sent can then not differ.
    vol.Optional("connection", default=False): bool,
    vol.Optional("message", default=""): vol.All(
        str, vol.Length(max=4000), str.strip
    ),
}


def _panel(hass: HomeAssistant, msg: dict[str, Any]) -> ConfigEntry | None:
    """The panel the request names, or None when there is none to report on."""
    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    if entry is None or entry.domain != DOMAIN:
        return None
    if msg["connection"] and entry.state is not ConfigEntryState.LOADED:
        return None
    return entry


def _refusal(hass: HomeAssistant, msg: dict[str, Any]) -> str | None:
    if "entry_id" in msg:
        return None if _panel(hass, msg) else "This panel is no longer available."
    return None if msg["message"] else "Write a message or choose a panel."


def _connection_events(hass: HomeAssistant, entry: ConfigEntry) -> list[dict[str, Any]]:
    """What Home Assistant knows about a panel whose page does not open."""
    coordinator = entry.runtime_data.coordinator
    evidence = coordinator.connection_evidence
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    return [
        {
            "kind": "panel_unreachable",
            "reason": "sidebar_session_unavailable"
            if coordinator.available
            else "address_unreachable",
            "panel": {
                "name": panel_display_name(hass, entry),
                "address": str(coordinator.client.address.base_url),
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
    ]


async def _async_upload_body(hass: HomeAssistant, msg: dict[str, Any]) -> str:
    message = msg["message"]
    entry = _panel(hass, msg) if "entry_id" in msg else None
    if entry is None:
        return render_support_report({}, for_upload=True, message=message)
    if msg["connection"]:
        return render_support_report(
            {"events": _connection_events(hass, entry)},
            for_upload=True,
            message=message,
        )
    return await async_panel_report(hass, entry, message)


def _copy(hass: HomeAssistant, msg: dict[str, Any]) -> str:
    entry = _panel(hass, msg) if "entry_id" in msg else None
    if entry is None:
        report = render_support_report({})
    elif msg["connection"]:
        report = compact_support_report({}, _connection_events(hass, entry))
    else:
        report = panel_report_copy(hass, entry)
    return "\n\n".join(part for part in (msg["message"], report) if part)


@require_admin
@websocket_command(
    {vol.Required("type"): "panel_assistant/sidebar_report/copy", **_REQUEST}
)
@callback
def ws_sidebar_report_copy(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Answer the message and the report as one text to copy; send nothing."""
    if refusal := _refusal(hass, msg):
        connection.send_error(msg["id"], "not_available", refusal)
        return
    connection.send_result(msg["id"], {"report": _copy(hass, msg)})


@require_admin
@websocket_command(
    {vol.Required("type"): "panel_assistant/sidebar_report/send", **_REQUEST}
)
@async_response
async def ws_sidebar_report_send(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Send the message with the report and answer its reference."""
    if refusal := _refusal(hass, msg):
        connection.send_error(msg["id"], "not_available", refusal)
        return
    reference = await async_upload_support_report(
        hass, await _async_upload_body(hass, msg)
    )
    if reference is None:
        connection.send_error(msg["id"], "send_failed", "The report could not be sent.")
        return
    connection.send_result(
        msg["id"],
        {
            "reference": reference,
            # The message stays private: the public issue names only the reference.
            "issue_url": report_issue_url(
                reference,
                title="Message to the developer",
                questions="What would you like to discuss?\n",
            ),
        },
    )


@callback
def async_setup_sidebar_report(hass: HomeAssistant) -> None:
    """Register the sidebar report commands."""
    websocket_api.async_register_command(hass, ws_sidebar_report_copy)
    websocket_api.async_register_command(hass, ws_sidebar_report_send)
