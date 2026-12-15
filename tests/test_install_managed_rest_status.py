"""An install over a set-up panel whose REST API is managed reads its HOME proof.

A panel Panel Assistant manages keeps its LAN REST API off: reads are served to
the Home Assistant addresses its session recorded and to loopback, and refused
to any other caller with 403 ``rest_api_off``. A Home Assistant that is not one
of those addresses (a panel managed by another instance, or one whose recorded
addresses were reset) can still install over it, because the app is installed
and not answering at Add. Its health answers; its status is refused. The proof
is then read where the app always serves it, on the panel's own loopback over
the ADB connection the install already holds.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant import adb_protocol, install_executor
from custom_components.panel_assistant.client import RequestRefusedError
from custom_components.panel_assistant.install_executor import (
    FinalizationOutcome,
    InstallExecutor,
)
from custom_components.panel_assistant.install_jobs import (
    InstallJobManager,
    InstallPhase,
    InstallResultCode,
)
from custom_components.panel_assistant.status import PanelStatus

from .install_executor_harness import (  # noqa: F401 - shared autouse Store fixture
    create_job,
    emulate_home_assistant_store_file,
)
from .test_install_setup_foreground import _OWNED_HOME, _app_panel

# What the app answers a LAN read while its managed REST API is off.
_REST_OFF = json.dumps(
    {
        "error": "rest_api_off",
        "message": "The REST API is off. Turn it on in the panel's settings: "
        "System, REST API.",
    }
)


def _http(status: str, body: dict[str, Any]) -> bytes:
    data = json.dumps(body).encode()
    return (
        f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\n"
        f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n"
    ).encode() + data


def _managed_panel(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, refusal: RequestRefusedError
) -> list[tuple[int, bytes]]:
    """A set-up panel that refuses LAN status, and serves loopback as the app does."""
    (tmp_path / "home").write_text(f"{_OWNED_HOME}\n")
    _app_panel(monkeypatch, tmp_path, setup_complete=True)
    loopback: list[tuple[int, bytes]] = []

    class ManagedLan(install_executor.HaPaneldClient):  # type: ignore[misc,name-defined]
        async def async_get_status(
            self, *, home_proof: bool = False, setup_foreground: bool = False
        ) -> PanelStatus:
            raise refusal

    async def exchange(_device: Any, port: int, request: bytes) -> bytes:
        loopback.append((port, request))
        assert request.startswith(b"GET /api/v1/status?home_proof=1 HTTP/1.1\r\n")
        assert f"Host: 127.0.0.1:{port}\r\n".encode() in request
        return _http(
            "200 OK",
            {
                "warnings": [],
                "capabilities": [],
                "home_ui": {
                    "state": "ready",
                    "reason": "activity",
                    "evidence": "foreground",
                },
            },
        )

    monkeypatch.setattr(install_executor, "HaPaneldClient", ManagedLan)
    monkeypatch.setattr(adb_protocol, "async_loopback_exchange", exchange)
    return loopback


async def test_a_managed_panel_proves_home_over_its_own_loopback(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The install and its final verification both read the refused proof."""
    loopback = _managed_panel(
        monkeypatch, tmp_path, RequestRefusedError(403, _REST_OFF)
    )
    manager = InstallJobManager(hass)
    receipt = await create_job(manager)

    completed = await InstallExecutor(hass, manager).async_wait(receipt.job_id)

    assert completed.phase is InstallPhase.HEALTHY_UNCLAIMED, completed.result_subcode
    assert [port for port, _ in loopback] == [8888]

    outcome = await InstallExecutor(hass, manager).async_verify_finalization(
        receipt.job_id, "flow_one"
    )
    assert outcome.outcome is FinalizationOutcome.VERIFIED
    assert len(loopback) == 2


async def test_another_refusal_still_ends_unavailable_without_loopback(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Only the managed REST refusal is taken to loopback."""
    loopback = _managed_panel(
        monkeypatch, tmp_path, RequestRefusedError(404, "not found")
    )
    manager = InstallJobManager(hass)
    receipt = await create_job(manager)

    completed = await InstallExecutor(hass, manager).async_wait(receipt.job_id)

    assert completed.result_code is InstallResultCode.VERIFICATION_REQUIRED
    assert completed.result_subcode == "home_ui:unavailable"
    assert loopback == []
