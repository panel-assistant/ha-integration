"""What a panel can still say about its own failure."""

from __future__ import annotations

import asyncio
import re
import secrets
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .client_errors import InvalidResponseError
from .const import CONF_TRANSPORT_USER_ID
from .transport_protocol import CAPABILITY_UI_SUBSCRIBE, OUTCOME_APPLIED
from .transport_sessions import async_get_sessions, session_manages
from .transport_sessions import async_manage as async_observe_management
from .ui_relay import async_manage
from .webview import parse_webview

_PANEL_LOG_TIMEOUT = 3.0
_MAX_PANEL_LOG_BYTES = 16 * 1024
_LOG_WARNING = re.compile(r"^\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}\s+\d+\s+\d+\s+[WEF]\s")


class _PanelLogSnapshot:
    """One initial logs update, delivered by the existing session relay."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.backlog: asyncio.Future[list[Any] | None] = hass.loop.create_future()

    def update(self, observations: list[dict[str, Any]]) -> None:
        for observation in observations:
            if observation.get("channel") != "logs" or self.backlog.done():
                continue
            value = observation.get("value")
            self.backlog.set_result(
                value
                if observation.get("state") == "known" and isinstance(value, list)
                else None
            )

    def session_ended(self) -> None:
        if not self.backlog.done():
            self.backlog.set_result(None)


async def _async_panel_logs(
    hass: HomeAssistant,
    entry_id: str,
    *,
    warnings_only: bool = True,
    max_bytes: int = _MAX_PANEL_LOG_BYTES,
) -> dict[str, Any]:
    unavailable = {
        "status": "unavailable",
        "reason": "No panel log lines could be taken.",
    }
    session = async_get_sessions(hass).get(entry_id)
    if session is None:
        return {
            **unavailable,
            "reason": "No panel log lines could be taken: panel not connected.",
        }
    if (
        not session_manages(session)
        or CAPABILITY_UI_SUBSCRIBE not in session.capabilities
    ):
        return unavailable
    command_id = secrets.token_urlsafe(24)
    # A separate origin keeps this source and lifetime independent of any Logs page.
    origin = {"user": session.user_id, "connection": command_id}
    snapshot = _PanelLogSnapshot(hass)
    session.ui_relays[command_id] = [snapshot]
    try:
        async with asyncio.timeout(_PANEL_LOG_TIMEOUT):
            outcome, _ = await async_manage(
                hass,
                session,
                "subscribe",
                {"family": "logs", "source": "app"},
                origin,
                command_id=command_id,
            )
            if outcome.outcome != OUTCOME_APPLIED:
                return unavailable
            backlog = await snapshot.backlog
        if backlog is None:
            return unavailable
        # Keep the newest warnings, bounded even if a panel sends oversized lines.
        lines: list[str] = []
        size = 0
        truncated = len(backlog) > 400
        for line in reversed(backlog[-400:]):
            if not isinstance(line, str) or (
                warnings_only and not _LOG_WARNING.match(line)
            ):
                continue
            encoded = line.encode("utf-8")
            remaining = max_bytes - size - bool(lines)
            if len(encoded) > remaining:
                truncated = True
                if not lines:
                    lines.append(encoded[:remaining].decode("utf-8", errors="ignore"))
                break
            lines.append(line)
            size += len(encoded) + (len(lines) > 1)
        return {
            "status": "captured",
            "lines": list(reversed(lines)),
            "truncated": truncated,
        }
    except HomeAssistantError, TimeoutError:
        return unavailable
    finally:
        session.ui_relays.pop(command_id, None)
        # The command ID remains the handle even when the subscribe answer was lost.
        if async_get_sessions(hass).get(entry_id) is session:
            try:
                async with asyncio.timeout(_PANEL_LOG_TIMEOUT):
                    await async_manage(
                        hass,
                        session,
                        "unsubscribe",
                        {"subscription": command_id},
                        origin,
                    )
            except HomeAssistantError, TimeoutError:
                pass  # Optional diagnostics must not prevent saving the failure.


async def _async_failure_webview(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    """Read bounded failure-time facts without submitting any provider work."""
    unavailable = {"status": "unavailable"}
    entry = hass.config_entries.async_get_entry(entry_id)
    session = async_get_sessions(hass).get(entry_id)
    if (
        entry is None
        or not session_manages(session)
        or session is None
        or session.did != entry.unique_id
        or session.user_id != entry.data.get(CONF_TRANSPORT_USER_ID)
    ):
        return unavailable
    try:
        async with asyncio.timeout(_PANEL_LOG_TIMEOUT):
            status = parse_webview(
                await async_observe_management(hass, session, "webview.observe")
            )
        if (
            hass.config_entries.async_get_entry(entry_id) is not entry
            or async_get_sessions(hass).get(entry_id) is not session
            or session.did != entry.unique_id
            or session.user_id != entry.data.get(CONF_TRANSPORT_USER_ID)
        ):
            return unavailable
        observed = {
            "reason": status.reason,
            "transaction_state": status.transaction_state,
            "transaction_reason": status.transaction_reason,
        }
        if status.transaction_cause is not None:
            observed["transaction_cause"] = status.transaction_cause
        return observed
    except HomeAssistantError, TimeoutError, InvalidResponseError:
        return unavailable
