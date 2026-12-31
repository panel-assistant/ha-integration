"""A report about one panel, sent from its Configure menu or the sidebar.

For a problem no Repair names (a sensor reading unknown, voice, the display),
the owner sends what Panel Assistant holds about the panel, the panel's own
diagnostics dump and its recent log lines. Nothing is read until the owner
confirms. A part the panel does not answer becomes a line in the report, so
the report still goes.
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .client import HaPaneldClient, normalize_address
from .client_errors import HaPaneldError, InvalidAddressError
from .diagnostics import hide_panel_identifiers, panel_report_section
from .failure_evidence import _async_panel_logs
from .support_report import compact_support_report, render_support_report

# The panel's whole log backlog the session hands over (its last 400 lines), at
# most this much of it; with the diagnostics dump's own 256 KiB bound the report
# stays well under the intake's 1 MiB.
_MAX_REPORT_LOG_BYTES = 64 * 1024


def _report(entry: ConfigEntry) -> dict[str, Any]:
    return {"report": {"kind": "panel", "entry_id": entry.entry_id}}


async def _async_diag(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    """The panel's diagnostics dump, read over HTTP at its stored address.

    The panel's session has no request for it (no manage verb carries the
    dump), so it is read over HTTP only.
    """
    coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
    client = getattr(coordinator, "client", None)
    try:
        if not isinstance(client, HaPaneldClient):
            client = HaPaneldClient(
                async_get_clientsession(hass),
                normalize_address(entry.data[CONF_ADDRESS]),
            )
        text = await client.async_get_diag()
    except (HaPaneldError, InvalidAddressError) as err:
        return {
            "status": "unavailable",
            "reason": f"The diagnostics could not be read: {type(err).__name__}",
        }
    return {"status": "captured", "text": text}


async def async_panel_report(
    hass: HomeAssistant, entry: ConfigEntry, message: str = ""
) -> str:
    """The full report sent to the developer; read now, never redacted."""
    diag = await _async_diag(hass, entry)
    logs = await _async_panel_logs(
        hass, entry.entry_id, warnings_only=False, max_bytes=_MAX_REPORT_LOG_BYTES
    )
    return render_support_report(
        {
            **_report(entry),
            "panel": panel_report_section(hass, entry.entry_id, redact=False),
            "panel_diagnostics": diag,
            "panel_logs": logs,
        },
        for_upload=True,
        message=message,
    )


def panel_report_copy(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """The copy for pasting in public: the panel section, identifiers hidden."""
    return compact_support_report(
        hide_panel_identifiers(
            hass,
            entry.entry_id,
            {
                **_report(entry),
                "panel": panel_report_section(hass, entry.entry_id, redact=True),
            },
        ),
        [],
    )
