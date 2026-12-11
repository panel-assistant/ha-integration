"""When the device setup pass runs: only inside an operation the owner started.

The device admin claim, the vendor setup and the pending home-screen claim
change panel settings. The poll, a panel's session connecting and entry setup
after a Home Assistant restart must send none of them, whatever the entry
records; an install, an update and a confirmed Repair run the pass once and
record it. The shell stand-in is the one test_deferred_admin.py uses, and the
same recorder sees the commands in both directions.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.panel_assistant import (
    adb_credentials,
    adb_protocol,
    device_setup,
    local_adb,
    provisioning,
)
from custom_components.panel_assistant.adb_credentials import AdbCredentialError
from custom_components.panel_assistant.adb_protocol import AdbInstallTarget
from custom_components.panel_assistant.client import HaPaneldError
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP,
    CONF_DEVICE_SETUP_OWED,
    DEVICE_SETUP_ADOPT,
    DOMAIN,
)
from custom_components.panel_assistant.repairs import async_create_fix_flow

from .install_adb_fakes import (
    _identity_root_output,
    _identity_sections,
    _single_output,
)
from .repair_flow_helpers import bind_issue
from .test_deferred_admin import DID, PACKAGE, panel  # noqa: F401
from .test_management import MANAGED, STATUS_BODY, _connect
from .test_transport import WsClientFactory, _receive

# What changes a panel setting, as the pass's programs spell it.
STATE_CHANGING = re.compile(
    r"dpm |settings put|pm grant|appops set|set-home-activity|input (tap|keyevent)"
    r"|HAPANELD_(VENDOR|PERMISSIONS|NOTIFICATIONS)_BEGIN"
)
RECORDED = {"did": DID, "package": PACKAGE, "version_code": 1, "root": False}
# The entry and panel each trigger meets: no record (a panel added without an
# install), an entry adopted from before the record existed, a recorded build
# whose home-screen request is pending again, and a build updated outside
# Home Assistant since its record.
STATES = ["no_record", "adopted", "home_pending", "updated_elsewhere"]


def _changing(commands: list[str]) -> list[str]:
    return [command for command in commands if STATE_CHANGING.search(command)]


@pytest.fixture
def sent(panel: Any, monkeypatch: pytest.MonkeyPatch) -> list[str]:  # noqa: F811
    """Every shell command the stand-in panel receives, on any route."""
    commands: list[str] = []
    device = adb_protocol.AdbDeviceAsync
    original = device.streaming_shell

    async def recording(self: Any, command: str, **kwargs: Any) -> Any:
        commands.append(command)
        async for chunk in original(self, command, **kwargs):
            yield chunk

    monkeypatch.setattr(device, "streaming_shell", recording)
    return commands


def _prepare(panel: Any, state: str, *, migrate: bool = False) -> None:  # noqa: F811
    """Put the entry and the panel into one of STATES, setup finished.

    With ``migrate``, an adopted entry is one Panel Assistant 1.0.2 stored,
    which entry setup migrates.
    """
    data: dict[str, Any] = {
        CONF_ADDRESS: panel.entry.data[CONF_ADDRESS],
        "installation_identity": True,
    }
    health = replace(
        panel.state.health,
        setup_complete=True,
        installation_identity=True,
        protocol=(5, 5),
    )
    minor_version = 3
    if state == "adopted":
        if migrate:
            minor_version = 2
        else:
            data[CONF_DEVICE_SETUP] = DEVICE_SETUP_ADOPT
        health = replace(health, home_pending=True)
    elif state == "home_pending":
        data[CONF_DEVICE_SETUP] = RECORDED
        health = replace(health, home_pending=True)
    elif state == "updated_elsewhere":
        data[CONF_DEVICE_SETUP] = RECORDED
        health = replace(health, version="1.0.1", version_code=2)
    panel.hass.config_entries.async_update_entry(
        panel.entry, data=data, minor_version=minor_version
    )
    panel.state.health = health
    # A vendor launcher holds HOME, so a HOME claim would have work to do.
    (panel.directory / "home").write_text("com.vendor.launcher/.Home\n")


@pytest.mark.parametrize("state", STATES)
async def test_polls_send_no_setup_command(
    panel: Any,  # noqa: F811
    sent: list[str],
    state: str,
) -> None:
    _prepare(panel, state)
    for _ in range(3):
        # Past any retry spacing the poll ever kept.
        panel.state.now += 3601
        await panel.coordinator.async_refresh()
        assert panel.coordinator.last_update_success
    assert _changing(sent) == []
    assert panel.state.connections == 0
    assert not (panel.directory / "calls").exists()
    assert CONF_DEVICE_SETUP_OWED not in panel.entry.data


async def _set_up(hass: HomeAssistant, entry: Any, *, consumed: bool = False) -> None:
    """Entry setup as after a Home Assistant restart, from the stored entry.

    ``consumed``: the restart left the install's receipt for this setup to
    settle, so its add flow never started the pass.
    """
    executor = SimpleNamespace(async_reconcile_entry=AsyncMock(return_value=consumed))
    with (
        patch(
            "custom_components.panel_assistant.async_resume_loaded_install_jobs",
            AsyncMock(return_value=()),
        ),
        patch(
            "custom_components.panel_assistant.async_get_install_executor",
            AsyncMock(return_value=executor),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED


@pytest.mark.parametrize("state", STATES)
async def test_entry_setup_after_a_restart_sends_no_setup_command(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    sent: list[str],
    state: str,
) -> None:
    _prepare(panel, state, migrate=True)
    await _set_up(hass, panel.entry)
    if state == "adopted":
        assert panel.entry.data[CONF_DEVICE_SETUP] == DEVICE_SETUP_ADOPT
    coordinator = panel.entry.runtime_data.coordinator
    for _ in range(2):
        panel.state.now += 3601
        await coordinator.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _changing(sent) == []
    assert panel.state.connections == 0
    assert not (panel.directory / "calls").exists()
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, device_setup.device_setup_issue_id(panel.entry.entry_id)
        )
        is None
    )
    await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_a_pass_a_restart_interrupted_becomes_a_repair_not_a_command(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    sent: list[str],
) -> None:
    """An install owed the pass when Home Assistant stopped: the owner confirms."""
    _prepare(panel, "no_record")
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    await _set_up(hass, panel.entry)
    panel.state.now += 3601
    await panel.entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert sent == []
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, device_setup.device_setup_issue_id(panel.entry.entry_id)
    )
    assert issue is not None and issue.is_fixable
    assert issue.translation_key == "device_setup_unfinished"
    await hass.config_entries.async_unload(panel.entry.entry_id)


SESSION_HEALTH = (
    f"ha-paneld 1.0.0 panel=alpha build=2000 cfg=1a2b3c4d did={DID}"
    f" identity=install vc={{vc}} proto=5-5 pkg={PACKAGE} setup_complete=1"
    " home_pending={pending}\n"
)


def _shell_answer(command: str) -> str | None:
    """Answer the read-only steps a local route makes; refuse everything else."""
    match = re.search(r"HAPANELD_(\w+?)_BEGIN:([a-f0-9]{32})", command)
    if match is None:
        return None
    prefix, nonce = match[1], match[2]
    if prefix == "ID":
        return (
            "\n".join(
                [
                    f"HAPANELD_ID_BEGIN:{nonce}",
                    *_identity_sections("ID", nonce),
                    f"HAPANELD_ID_END:{nonce}",
                ]
            )
            + "\n"
        )
    if prefix == "POSTURE":
        return _identity_root_output(nonce, uid="0").decode()
    if prefix == "PACKAGE":
        # Read-only: the app is installed, so a pass would go on to its grants.
        return _single_output(
            "PACKAGE", nonce, ["package:/data/app/panel/base.apk"], 0
        ).decode()
    return None


async def test_an_install_a_restart_finished_becomes_a_repair_not_a_command(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    sent: list[str],
) -> None:
    """The restart came between the entry and the add flow's last step."""
    _prepare(panel, "no_record")
    await _set_up(hass, panel.entry, consumed=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert sent == []
    assert _owed(panel.entry) == device_setup.OWED_INSTALL
    issue = _issue(hass, panel.entry)
    assert issue is not None and issue.is_fixable
    await hass.config_entries.async_unload(panel.entry.entry_id)


@pytest.mark.parametrize("state", STATES)
async def test_a_new_local_session_sends_no_setup_command(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],
    monkeypatch: pytest.MonkeyPatch,
    state: str,
) -> None:
    """The panel connects with its local ADB channel; polls then run over it."""
    import base64

    _prepare(panel, state)
    # No network route at all, so only the session's own channel could be used.
    monkeypatch.setattr(
        adb_credentials,
        "async_get_durable_adb_credential",
        AsyncMock(side_effect=AdbCredentialError),
    )
    await _set_up(hass, panel.entry)
    session_shells: list[str] = []
    snapshots: list[str] = []
    connected = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, [*MANAGED, "local_adb"]
    )
    health = panel.state.health

    async def respond() -> None:
        while True:
            event = (await _receive(connected.client))["event"]
            if event.get("kind") != "manage":
                continue
            op = event["op"]
            if op == "snapshot":
                snapshots.append(op)
                line = SESSION_HEALTH.format(
                    vc=health.version_code, pending=int(health.home_pending)
                )
                result: dict[str, Any] = {"health": line, "status": STATUS_BODY}
            elif op == "adb.ready":
                result = {"ready": True, "managed": True, "recovery_hold": False}
            elif op == "adb.shell" and (
                answer := _shell_answer(event["args"]["command"])
            ):
                session_shells.append(event["args"]["command"])
                result = {
                    "stdout_b64": base64.b64encode(answer.encode()).decode(),
                    "exit_code": 0,
                    "timed_out": False,
                    "truncated": False,
                }
            else:
                if op == "adb.shell":
                    session_shells.append(event["args"]["command"])
                await connected.answer(event, "refused", code="unknown_command")
                continue
            await connected.answer(event, "applied", result=result)

    responder = asyncio.create_task(respond())
    coordinator = panel.entry.runtime_data.coordinator
    try:
        await hass.async_block_till_done()
        for _ in range(3):
            panel.state.now += 3601
            await asyncio.wait_for(coordinator.async_refresh(), 10)
        await hass.async_block_till_done(wait_background_tasks=True)
    finally:
        responder.cancel()
    # The polls did run over the panel's session.
    assert len(snapshots) >= 3
    assert coordinator.connected
    assert _changing(session_shells) == []
    assert _changing(sent) == []
    assert panel.state.connections == 0
    await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_the_poll_keeps_only_a_rooted_panels_recovery_restart(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    sent: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A recorded rooted pass gets its ADB recovery started once per session."""
    _prepare(panel, "no_record")
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP: {**RECORDED, "root": True}},
    )
    sessions = [object(), object()]
    current = [sessions[0]]
    monkeypatch.setattr(local_adb, "session_for", lambda *_args: current[0])
    recovery = AsyncMock(return_value=True)
    monkeypatch.setattr(local_adb, "async_ensure_recovery", recovery)
    for _ in range(3):
        panel.state.now += 3601
        await panel.coordinator.async_refresh()
    assert recovery.await_count == 1
    current[0] = sessions[1]
    panel.state.now += 3601
    await panel.coordinator.async_refresh()
    assert recovery.await_count == 2
    assert sent == []


def _owed(entry: Any) -> str | None:
    return entry.data.get(CONF_DEVICE_SETUP_OWED)


def _issue(hass: HomeAssistant, entry: Any) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(
        DOMAIN, device_setup.device_setup_issue_id(entry.entry_id)
    )


async def test_an_operations_pass_runs_once_and_records_the_build(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    sent: list[str],
) -> None:
    """What an install or update starts: one admin claim, one vendor pass."""
    _prepare(panel, "no_record")
    panel.state.health = replace(panel.state.health, home_pending=False)
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    # Entry setup has read the panel once, as it does before any operation.
    await panel.coordinator.async_refresh()
    device_setup.async_request(hass, panel.entry, device_setup.OWED_INSTALL)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert (panel.directory / "calls").read_text().splitlines() == [
        f"set-active-admin {PACKAGE}/{PACKAGE}.platform.PanelDeviceAdminReceiver"
    ]
    assert panel.state.vendor_passes == 1
    assert panel.entry.data[CONF_DEVICE_SETUP] == RECORDED
    assert _owed(panel.entry) is None
    assert _issue(hass, panel.entry) is None
    # Later polls never run it again, even with the admin taken away.
    (panel.directory / "admin").unlink()
    count = len(sent)
    for _ in range(2):
        panel.state.now += 3601
        await panel.coordinator.async_refresh()
    assert len(sent) == count


async def test_a_panel_never_ready_gets_one_repair_after_the_bounded_wait(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Home never taken: the pass stops at its wait and asks the owner."""
    monkeypatch.setattr(device_setup, "SETUP_RETRY_SECONDS", 0)
    _prepare(panel, "no_record")
    panel.state.refused = True
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    # Entry setup has read the panel once, as it does before any operation.
    await panel.coordinator.async_refresh()
    device_setup.async_request(hass, panel.entry, device_setup.OWED_INSTALL)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert panel.state.connections == device_setup.SETUP_ATTEMPTS
    assert _owed(panel.entry) == device_setup.OWED_INSTALL
    issue = _issue(hass, panel.entry)
    assert issue is not None and issue.is_fixable
    # Nothing runs in the background after that.
    panel.state.now += 3601
    await panel.coordinator.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert panel.state.connections == device_setup.SETUP_ATTEMPTS


async def test_an_update_asking_while_a_pass_runs_gets_a_pass_of_its_own(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
) -> None:
    _prepare(panel, "no_record")
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    # Entry setup has read the panel once, as it does before any operation.
    await panel.coordinator.async_refresh()
    panel.state.pause_at = "connect"
    device_setup.async_request(hass, panel.entry, device_setup.OWED_INSTALL)
    async with asyncio.timeout(5):
        await panel.state.paused.wait()
    # The update finished and asks while the install's pass is mid-way.
    device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    device_setup.async_start(hass, panel.entry)
    panel.state.pause_at = None
    panel.state.resume.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert panel.state.connections == 2
    assert _owed(panel.entry) is None
    assert panel.entry.data[CONF_DEVICE_SETUP] == RECORDED


async def _open_setup_repair(hass: HomeAssistant, entry: Any) -> Any:
    device_setup.async_raise_issue(hass, entry)
    issue_id = device_setup.device_setup_issue_id(entry.entry_id)
    flow = await async_create_fix_flow(hass, issue_id, {"entry_id": entry.entry_id})
    flow.hass = hass
    bind_issue(flow, issue_id)
    flow.handler = DOMAIN
    flow.flow_id = "fix"
    return flow


ADB_GUIDANCE = (
    "Home Assistant could not open an ADB connection to the panel. "
    "Check that network debugging is on, then select Submit."
)
LOCAL_GUIDANCE = (
    "The panel's local setup connection was not ready. "
    "Check for an approval prompt on the panel, then select Submit."
)


async def test_the_repair_explains_failure_to_open_a_setup_connection(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The network bootstrap the local route needs fails: no second try."""
    _prepare(panel, "no_record")
    panel.state.health = replace(panel.state.health, panel_id="alpha")
    await _set_up(hass, panel.entry)
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    connected = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, [*MANAGED, "local_adb"]
    )
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()

    # The panel fixture reports an installed target during the pinned probe.
    # The subsequent real bootstrap fails when it opens that target.
    async def refuse_tcp_connection(_device: Any, **_kwargs: Any) -> bool:
        panel.state.connections += 1
        raise ConnectionRefusedError

    monkeypatch.setattr(adb_protocol.AdbDeviceAsync, "connect", refuse_tcp_connection)

    async def answer_local_setup() -> None:
        while True:
            event = (await _receive(connected.client))["event"]
            if event.get("kind") != "manage":
                continue
            if event["op"] == "snapshot":
                health = SESSION_HEALTH.format(vc=1, pending=0)
                await connected.answer(
                    event, "applied", result={"health": health, "status": STATUS_BODY}
                )
                continue
            if event["op"] == "adb.ready":
                await connected.answer(
                    event,
                    "applied",
                    result={
                        "ready": False,
                        "managed": True,
                        "recovery_hold": False,
                        "build_id": None,
                    },
                )
                continue
            assert event["op"] == "adb.prepare"
            sha = "a" * 64
            await connected.answer(
                event,
                "applied",
                result={
                    "path": f"/data/user/0/{PACKAGE}/cache/adb-recovery/helper-{sha}",
                    "sha256": sha,
                    "build_id": "b" * 64,
                },
            )
            return

    async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
        tasks.create_task(answer_local_setup())
        with caplog.at_level(logging.INFO, logger=device_setup.__name__):
            result = await flow.async_step_confirm_setup({})
    assert result["type"] == "form"
    assert result["errors"] == {"base": "panel_not_ready"}
    # The bootstrap's one connection: no fallback opens another.
    assert panel.state.connections == 1
    assert panel.state.closes == 1
    assert result["description_placeholders"]["reason"] == ADB_GUIDANCE
    assert any(
        record.name == device_setup.__name__
        and record.levelno == logging.INFO
        and "InstallAdbError: target_unreachable" in record.getMessage()
        for record in caplog.records
    )
    assert sent == []
    assert _owed(panel.entry) == device_setup.OWED_INSTALL
    assert _issue(hass, panel.entry) is not None
    await hass.config_entries.async_unload(panel.entry.entry_id)


VENDOR_TIMEOUT_GUIDANCE = (
    "Setup could not finish. Check the panel for a setup or approval prompt, "
    "then select Submit."
)


@pytest.mark.parametrize(
    ("failure", "guidance", "log_reason"),
    [
        pytest.param(None, None, None, id="ready"),
        pytest.param(
            "setup_incomplete",
            "the panel's own setup is not finished",
            "the panel's own setup is not finished",
            id="setup_incomplete",
        ),
        pytest.param(
            "adb_connect",
            ADB_GUIDANCE,
            "InstallAdbError: target_unreachable",
            id="adb_connect",
        ),
        pytest.param(
            "adb_probe",
            ADB_GUIDANCE,
            "network ADB: the panel answered adb_unreachable",
            id="adb_probe",
        ),
        pytest.param(
            "admin",
            "Android did not confirm the device administrator. "
            "Allow the request on the panel if it appears, then select Submit.",
            "Android did not read the device admin back",
            id="admin",
        ),
        pytest.param(
            "health",
            "The panel did not answer. Check that it is on and connected, "
            "then select Submit.",
            "the panel did not answer",
            id="health",
        ),
        pytest.param(
            "home_pending",
            "The home-screen request is still pending. "
            "Finish the request on the panel, then select Submit.",
            "the panel still reports its home-screen request pending",
            id="home_pending",
        ),
        pytest.param(
            "vendor_timeout",
            VENDOR_TIMEOUT_GUIDANCE,
            "TimeoutError:",
            id="vendor_timeout",
        ),
        pytest.param(
            "vendor_timeout",
            VENDOR_TIMEOUT_GUIDANCE,
            None,
            id="vendor_timeout_warning_logging",
        ),
    ],
)
async def test_the_repair_runs_the_pass_on_confirm_and_explains_failures(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    sent: list[str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failure: str | None,
    guidance: str | None,
    log_reason: str | None,
) -> None:
    _prepare(panel, "no_record")
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    # Entry setup has read the panel once, as it does before any operation.
    await panel.coordinator.async_refresh()
    flow = await _open_setup_repair(hass, panel.entry)
    menu = await flow.async_step_init()
    # Opening the Repair sends nothing and offers both choices.
    assert menu["type"] == "menu"
    assert menu["menu_options"] == [
        "confirm_setup",
        "send_report",
        "support_report",
        "stop_asking",
    ]
    form = await flow.async_step_confirm_setup()
    assert form["step_id"] == "confirm_setup"
    assert sent == []
    if failure == "setup_incomplete":
        panel.state.health = replace(panel.state.health, setup_complete=False)
    elif failure == "adb_connect":
        monkeypatch.setattr(
            adb_protocol.AdbDeviceAsync, "connect", AsyncMock(return_value=False)
        )
    elif failure == "adb_probe":
        monkeypatch.setattr(
            provisioning,
            "async_probe_install_target",
            AsyncMock(
                return_value=provisioning.InstallTargetProbe(
                    provisioning.InstallTargetState.ADB_UNREACHABLE
                )
            ),
        )
    elif failure == "admin":
        panel.state.refused = True
    elif failure == "health":
        monkeypatch.setattr(
            panel.coordinator.client,
            "async_get_health",
            AsyncMock(side_effect=HaPaneldError("panel offline")),
        )
    elif failure == "home_pending":
        panel.state.health = replace(panel.state.health, home_pending=True)
        (panel.directory / "home").write_text("com.vendor.launcher/.Home\n")
        (panel.directory / "incomplete.setup").touch()
    elif failure == "vendor_timeout":
        panel.state.vendor_drop = True
    log_level = logging.INFO if log_reason is not None else logging.WARNING
    with caplog.at_level(log_level, logger=device_setup.__name__):
        result = await flow.async_step_confirm_setup({})
    if failure is None:
        assert result["type"] == "create_entry"
        assert _changing(sent) != []
        assert (panel.directory / "calls").read_text().splitlines() == [
            f"set-active-admin {PACKAGE}/{PACKAGE}.platform.PanelDeviceAdminReceiver"
        ]
        assert panel.state.vendor_passes == 1
        assert panel.entry.data[CONF_DEVICE_SETUP] == RECORDED
        assert _owed(panel.entry) is None
        assert _issue(hass, panel.entry) is None
    else:
        assert result["type"] == "form"
        assert result["errors"] == {"base": "panel_not_ready"}
        assert result["description_placeholders"]["reason"] == guidance
        diagnostics = [
            record.getMessage()
            for record in caplog.records
            if record.name == device_setup.__name__ and record.levelno == logging.INFO
        ]
        if log_reason is not None:
            assert any(log_reason in message for message in diagnostics)
        else:
            assert diagnostics == []
        if failure in {"setup_incomplete", "health", "adb_connect", "adb_probe"}:
            assert sent == []
        assert _owed(panel.entry) == device_setup.OWED_INSTALL
        assert _issue(hass, panel.entry) is not None


async def test_stop_asking_clears_the_repair_and_changes_nothing_on_the_panel(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    sent: list[str],
) -> None:
    """A Repair whose Submit cannot succeed can be dismissed without a retry."""
    _prepare(panel, "no_record")
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_UPDATE},
    )
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    await panel.coordinator.async_refresh()
    device_setup.async_raise_issue(hass, panel.entry)
    issue_id = device_setup.device_setup_issue_id(panel.entry.entry_id)
    flow = await async_create_fix_flow(
        hass, issue_id, {"entry_id": panel.entry.entry_id}
    )
    flow.hass = hass
    bind_issue(flow, issue_id)
    flow.handler = DOMAIN
    flow.flow_id = "fix"
    await flow.async_step_init()
    before = {k: v for k, v in panel.entry.data.items() if k != CONF_DEVICE_SETUP_OWED}
    result = await flow.async_step_stop_asking()
    assert result["type"] == "create_entry"
    assert sent == []
    assert _owed(panel.entry) is None
    assert _issue(hass, panel.entry) is None
    assert dict(panel.entry.data) == before
    # Nothing owed is left, so the entry's next setup raises no Repair again.
    device_setup.async_reconcile(hass, panel.entry)
    assert _issue(hass, panel.entry) is None
    assert sent == []


async def test_an_update_pass_includes_the_vendor_setup(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
) -> None:
    """An update stopped before its grant repair still owes the vendor setup."""
    _prepare(panel, "no_record")
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    # Entry setup has read the panel once, as it does before any operation.
    await panel.coordinator.async_refresh()
    device_setup.async_request(hass, panel.entry, device_setup.OWED_UPDATE)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert (panel.directory / "admin").exists()
    assert panel.state.vendor_passes == 1
    assert _owed(panel.entry) is None


async def test_local_route_targets_are_never_requested_by_the_poll(
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Even with a live local channel, the poll does not open it for setup."""
    _prepare(panel, "no_record")
    target = AdbInstallTarget(
        panel.coordinator.client.address,
        "SERIAL-1",
        "Test Panel",
        "arm64-v8a",
        34,
        local_shell=adb_protocol.AdbDeviceAsync(None),
    )
    request = AsyncMock(return_value=target)
    monkeypatch.setattr(local_adb, "async_target", request)
    monkeypatch.setattr(local_adb, "session_for", MagicMock(return_value=object()))
    for _ in range(2):
        panel.state.now += 3601
        await panel.coordinator.async_refresh()
    request.assert_not_awaited()
    assert not (panel.directory / "admin").exists()


@pytest.mark.parametrize("took_home", [False, True], ids=["handback", "app_home"])
async def test_a_panel_that_keeps_its_launcher_finishes_and_tells_the_owner_once(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    took_home: bool,
) -> None:
    """The Repair finishes; one notice says the app will not be the home screen."""
    _prepare(panel, "home_pending")
    # Android keeps its own launcher whatever set-home-activity asks.
    (panel.directory / "home").write_text(
        "com.amazon.tv.launcher/.ui.HomeActivity_vNext\n"
    )
    (panel.directory / "refuse.home").touch()
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    registry = ir.async_get(hass)
    notice = device_setup.home_screen_kept_issue_id(panel.entry.entry_id)

    async def confirm() -> Any:
        hass.config_entries.async_update_entry(
            panel.entry,
            data={
                **panel.entry.data,
                CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL,
            },
        )
        await panel.coordinator.async_refresh()
        flow = await _open_setup_repair(hass, panel.entry)
        return await flow.async_step_confirm_setup({})

    assert (await confirm())["type"] == "create_entry"
    assert _owed(panel.entry) is None
    assert _issue(hass, panel.entry) is None
    assert panel.entry.data[CONF_DEVICE_SETUP]["home_screen"] == "kept_by_android"
    told = registry.async_get_issue(DOMAIN, notice)
    assert told is not None
    assert told.translation_key == "home_screen_kept"
    assert not told.is_fixable
    registry.async_ignore(DOMAIN, notice, True)

    # A later operation's pass finishes the same way and says nothing again.
    assert (await confirm())["type"] == "create_entry"
    again = registry.async_get_issue(DOMAIN, notice)
    assert again is not None
    assert again.dismissed_version is not None
    assert again.created == told.created

    # The notice lasts only while the request does. The owner handing HOME
    # back (the launcher stays) or the panel app taking it both end it.
    if took_home:
        (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    panel.state.health = replace(panel.state.health, home_pending=False)
    assert (await confirm())["type"] == "create_entry"
    assert registry.async_get_issue(DOMAIN, notice) is None
    assert "home_screen" not in panel.entry.data[CONF_DEVICE_SETUP]
