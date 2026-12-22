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

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant import adb_protocol, install_executor
from custom_components.panel_assistant.client_errors import RequestRefusedError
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
    OTHER_CREDENTIAL_ID,
    Harness,
    artifact,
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


_READY_HOME = {"state": "ready", "reason": "activity", "evidence": "foreground"}
_READY = PanelStatus(warning_count=0, capability_count=0, home_ui=_READY_HOME)


def _http(status: str, body: Any) -> bytes:
    data = json.dumps(body).encode()
    return (
        f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\n"
        f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n"
    ).encode() + data


def _managed_panel(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    refusal: RequestRefusedError,
    *,
    stalled: bool = False,
    invalid: list[bool] | None = None,
    lan_ready: list[bool] | None = None,
) -> tuple[Harness, list[tuple[int, bytes]], list[None]]:
    """A set-up panel that refuses LAN status, and serves loopback as the app does.

    ``stalled`` leaves every loopback read unanswered, as a hung adbd does.
    While ``invalid`` holds True, loopback answers 200 with a body that is
    not a status. Each LAN read takes the next ``lan_ready`` entry; True
    answers with a ready HOME, as a read from a recorded address would.
    ``harness.loopback_devices`` holds the ADB connection each read used, and
    ``harness.loopback_reached`` is set once a read reaches the panel.
    """
    (tmp_path / "home").write_text(f"{_OWNED_HOME}\n")
    harness = _app_panel(monkeypatch, tmp_path, setup_complete=True)
    loopback: list[tuple[int, bytes]] = []
    lan_reads: list[None] = []
    harness.loopback_devices = []
    harness.loopback_reached = asyncio.Event()

    class ManagedLan(install_executor.HaPaneldClient):  # type: ignore[misc,name-defined]
        async def async_get_status(
            self, *, home_proof: bool = False, setup_foreground: bool = False
        ) -> PanelStatus:
            lan_reads.append(None)
            if lan_ready and lan_ready.pop(0):
                return _READY
            raise refusal

    async def exchange(device: Any, port: int, request: bytes) -> bytes:
        loopback.append((port, request))
        harness.loopback_devices.append(device)
        harness.loopback_reached.set()
        if stalled:
            await asyncio.Event().wait()
        assert request.startswith(b"GET /api/v1/status?home_proof=1 HTTP/1.1\r\n")
        assert f"Host: 127.0.0.1:{port}\r\n".encode() in request
        if invalid and invalid[0]:
            return _http("200 OK", [])
        return _http(
            "200 OK", {"warnings": [], "capabilities": [], "home_ui": _READY_HOME}
        )

    monkeypatch.setattr(install_executor, "HaPaneldClient", ManagedLan)
    monkeypatch.setattr(adb_protocol, "async_loopback_exchange", exchange)
    return harness, loopback, lan_reads


async def test_a_managed_panel_proves_home_over_its_own_loopback(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The install and its final verification both read the refused proof."""
    harness, loopback, _lan = _managed_panel(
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
    assert [device.closed for device in harness.loopback_devices] == [True, True]


async def test_another_refusal_still_ends_unavailable_without_loopback(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Only the managed REST refusal is taken to loopback."""
    _harness, loopback, _lan = _managed_panel(
        monkeypatch, tmp_path, RequestRefusedError(404, "not found")
    )
    manager = InstallJobManager(hass)
    receipt = await create_job(manager)

    completed = await InstallExecutor(hass, manager).async_wait(receipt.job_id)

    assert completed.result_code is InstallResultCode.VERIFICATION_REQUIRED
    assert completed.result_subcode == "home_ui:unavailable"
    assert loopback == []


async def test_a_stalled_loopback_costs_its_timeout_once_per_health_phase(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A hung ADB read ends the fallback; the remaining attempts stay quick."""
    harness, loopback, lan_reads = _managed_panel(
        monkeypatch, tmp_path, RequestRefusedError(403, _REST_OFF), stalled=True
    )
    monkeypatch.setattr(adb_protocol, "_CONNECT_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(adb_protocol, "_READ_TIMEOUT_SECONDS", 0.05)
    manager = InstallJobManager(hass)
    receipt = await create_job(manager)

    completed = await InstallExecutor(hass, manager).async_wait(receipt.job_id)

    assert completed.result_code is InstallResultCode.VERIFICATION_REQUIRED
    assert completed.result_subcode == "home_ui:unavailable"
    assert len(loopback) == 1
    assert len(lan_reads) == install_executor._HEALTH_ATTEMPTS
    assert harness.loopback_devices[0].closed, "the timed-out read closed its ADB"


async def test_loopback_never_uses_a_key_generation_the_receipt_did_not_approve(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A credential replaced after launch is not used to read the panel."""
    harness, loopback, _lan = _managed_panel(
        monkeypatch, tmp_path, RequestRefusedError(403, _REST_OFF)
    )
    approved = harness.async_credential

    async def replaced_after_launch(hass: HomeAssistant) -> Any:
        credential = await approved(hass)
        if harness.app_launches:
            credential = type(credential)(
                signer=credential.signer, generation_id=OTHER_CREDENTIAL_ID
            )
        return credential

    monkeypatch.setattr(
        install_executor, "async_get_durable_adb_credential", replaced_after_launch
    )
    manager = InstallJobManager(hass)
    receipt = await create_job(manager)

    completed = await InstallExecutor(hass, manager).async_wait(receipt.job_id)

    assert completed.result_subcode == "home_ui:unavailable"
    assert loopback == []


async def test_an_unusable_loopback_answer_ends_the_fallback_for_the_phase(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A 200 that is not a status counts as the phase's one failed read."""
    harness, loopback, lan_reads = _managed_panel(
        monkeypatch, tmp_path, RequestRefusedError(403, _REST_OFF), invalid=[True]
    )
    manager = InstallJobManager(hass)
    receipt = await create_job(manager)

    completed = await InstallExecutor(hass, manager).async_wait(receipt.job_id)

    assert completed.result_subcode == "home_ui:unavailable"
    assert len(loopback) == 1
    assert len(lan_reads) == install_executor._HEALTH_ATTEMPTS
    assert harness.loopback_devices[0].closed, "the refused answer closed its ADB"


async def test_final_verification_refuses_an_unusable_loopback_answer(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Final verification keeps its invalid-response outcome over loopback."""
    invalid = [False]
    _managed_panel(
        monkeypatch, tmp_path, RequestRefusedError(403, _REST_OFF), invalid=invalid
    )
    manager = InstallJobManager(hass)
    receipt = await create_job(manager)
    completed = await InstallExecutor(hass, manager).async_wait(receipt.job_id)
    assert completed.phase is InstallPhase.HEALTHY_UNCLAIMED

    invalid[0] = True
    outcome = await InstallExecutor(hass, manager).async_verify_finalization(
        receipt.job_id, "flow_one"
    )

    assert outcome.outcome is FinalizationOutcome.RECOVERY_REQUIRED
    assert (await manager.async_get(receipt.job_id)).result_subcode == (
        "home_ui:invalid_response"
    )


def _settles_display(
    monkeypatch: pytest.MonkeyPatch, harness: Harness, invalid: list[bool]
) -> None:
    """The vendor display settles, so the app is relaunched in HEALTH_CHECK.

    From the relaunch on, loopback answers as ``invalid[1]`` says.
    """
    harness.installed_bytes = artifact().apk_size

    async def settle(*_args: Any, **_kwargs: Any) -> str:
        invalid[0] = invalid[1]
        return "settled"

    monkeypatch.setattr(install_executor, "async_settle_vendor_display", settle)


@pytest.mark.parametrize(
    ("after", "subcode"),
    [
        # Both polls prove HOME over loopback: a read that works costs nothing.
        (False, None),
        # The first poll proves HOME; the relaunch's poll fails once, then not again.
        (True, "home_ui:unavailable"),
    ],
)
async def test_a_settlement_relaunch_reads_loopback_until_one_read_fails(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    after: bool,
    subcode: str | None,
) -> None:
    """Each HOME poll may read loopback; only a failed read ends the fallback."""
    invalid = [False, after]
    harness, loopback, _lan = _managed_panel(
        monkeypatch, tmp_path, RequestRefusedError(403, _REST_OFF), invalid=invalid
    )
    _settles_display(monkeypatch, harness, invalid)
    manager = InstallJobManager(hass)
    receipt = await create_job(manager)

    completed = await InstallExecutor(hass, manager).async_wait(receipt.job_id)

    assert completed.result_subcode == subcode
    assert (completed.phase is InstallPhase.HEALTHY_UNCLAIMED) is (subcode is None)
    assert len(harness.app_launches) == 2, "the settlement relaunched the app"
    assert len(loopback) == 2


async def test_a_settlement_relaunch_does_not_restore_a_spent_loopback_read(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """One failed loopback read in HEALTH_CHECK covers the relaunch's poll too.

    The first poll's loopback read fails and a LAN read then proves HOME; the
    vendor display settles and relaunches the app, and the poll that follows
    goes on without loopback.
    """
    invalid = [True, True]
    harness, loopback, lan_reads = _managed_panel(
        monkeypatch,
        tmp_path,
        RequestRefusedError(403, _REST_OFF),
        invalid=invalid,
        lan_ready=[False, True],
    )
    _settles_display(monkeypatch, harness, invalid)
    manager = InstallJobManager(hass)
    receipt = await create_job(manager)

    completed = await InstallExecutor(hass, manager).async_wait(receipt.job_id)

    assert completed.result_code is InstallResultCode.VERIFICATION_REQUIRED
    assert completed.result_subcode == "home_ui:unavailable"
    assert len(harness.app_launches) == 2, "the settlement relaunched the app"
    assert len(lan_reads) == 2 + install_executor._HEALTH_ATTEMPTS
    assert len(loopback) == 1


async def test_a_cancelled_loopback_read_closes_its_adb_connection(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Cancelling the install mid-read still closes the read's connection."""
    harness, _loopback, _lan = _managed_panel(
        monkeypatch, tmp_path, RequestRefusedError(403, _REST_OFF), stalled=True
    )
    manager = InstallJobManager(hass)
    receipt = await create_job(manager)
    worker = await InstallExecutor(hass, manager).async_ensure_job(receipt.job_id)
    assert worker is not None
    async with asyncio.timeout(5):
        await harness.loopback_reached.wait()

    worker.cancel()
    with pytest.raises(asyncio.CancelledError):
        await worker

    assert len(harness.loopback_devices) == 1
    assert harness.loopback_devices[0].closed
