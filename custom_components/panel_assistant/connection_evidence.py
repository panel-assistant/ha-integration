"""Health poll observations for the admin sidebar and support report."""

from __future__ import annotations

import socket
import ssl
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from aiohttp import ClientSSLError
from homeassistant.util import dt as dt_util

from .client_errors import HaPaneldError, InvalidResponseError, RequestRefusedError
from .const import HEALTH_PATH

if TYPE_CHECKING:
    from .client import PanelAddress, PanelHealth


def _health_failure(error: HaPaneldError) -> str:
    """Classify an actual health response or connection failure for the sidebar."""
    if isinstance(error, InvalidResponseError | RequestRefusedError):
        return "invalid"
    cause = error.__cause__
    if isinstance(cause, TimeoutError):
        return "timeout"
    if isinstance(cause, ClientSSLError | ssl.SSLError):
        return "tls"
    os_error = getattr(cause, "os_error", cause)
    if isinstance(os_error, socket.gaierror):
        return "dns"
    if isinstance(os_error, ConnectionRefusedError):
        return "refused"
    return "failed"


@dataclass(slots=True)
class ConnectionEvidence:
    """Keep the last attempt and success, scoped to their route and panel."""

    _attempt: tuple[int, str | None, str, str] | None = None
    _success: tuple[str | None, datetime] | None = None
    _recovery: tuple[int, str | None, list[dict[str, str]]] | None = None

    def record_poll(
        self, revision: int, did: str | None, address: str, outcome: str
    ) -> None:
        self._attempt = revision, did, address, outcome
        self._recovery = None
        if outcome == "answered":
            self._success = did, dt_util.utcnow()

    def record_recovery(
        self,
        revision: int,
        did: str | None,
        candidates: tuple[PanelAddress, ...],
        answers: list[PanelHealth | None],
        failures: dict[PanelAddress, HaPaneldError],
    ) -> None:
        self._recovery = (
            revision,
            did,
            [
                {
                    "address": str(candidate.base_url.with_path(HEALTH_PATH)),
                    "outcome": (
                        _health_failure(failures[candidate])
                        if candidate in failures
                        else "identity"
                        if health is not None
                        else "failed"
                    ),
                }
                for candidate, health in zip(candidates[:8], answers[:8], strict=True)
            ],
        )

    def describe(
        self, revision: int, did: str | None, *, connected: bool
    ) -> dict[str, Any]:
        attempt = self._attempt
        success = self._success
        recovery = self._recovery
        scope = revision, did
        return {
            "live_session": connected,
            "last_success": (
                success[1].isoformat()
                if success is not None and success[0] == did
                else None
            ),
            "attempt": (
                {"address": attempt[2], "outcome": attempt[3]}
                if attempt is not None and attempt[:2] == scope
                else None
            ),
            **(
                {"recovery": recovery[2]}
                if recovery is not None and recovery[:2] == scope and recovery[2]
                else {}
            ),
        }
