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
    vendor_recovery,
)
from custom_components.panel_assistant.adb_credentials import AdbCredentialError
from custom_components.panel_assistant.adb_protocol import AdbInstallTarget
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
            message = await _receive(connected.client)
            if message.get("type") != "event":
                # The acknowledgement of an answer; replies read none.
                continue
            event = message["event"]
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
                await connected.reply(event, "refused", code="unknown_command")
                continue
            await connected.reply(event, "applied", result=result)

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


# The real ADB routes, captured before any fixture replaces them.
REAL_PROBE = provisioning.async_probe_install_target
REAL_DEVICE = adb_protocol.AdbDeviceAsync
BOOTS = ("fb44645c-76bf-4550-a94e-b510ef9e8c67", "0a6c1e47-3c0d-4b8e-9d55-2f1e6b9c4a10")


@pytest.mark.parametrize("helper_running", [True, False], ids=["helper", "no-helper"])
async def test_a_connected_rooted_panel_sees_adb_only_to_start_a_missing_helper(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    helper_running: bool,
) -> None:
    """A day of polls over four sessions in one panel boot.

    While the helper answers, the poll opens no ADB connection at all. When it
    does not, a start and one retry over network ADB per panel boot, the
    recovery exception. Trapped at the TCP transport every ADB route uses.
    """
    from adb_shell.transport.tcp_transport_async import TcpTransportAsync

    from custom_components.panel_assistant.transport_protocol import OUTCOME_APPLIED
    from custom_components.panel_assistant.transport_sessions import CommandOutcome

    _prepare(panel, "no_record")
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP: {**RECORDED, "root": True}},
    )
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    attempts: list[tuple[str, int]] = []

    async def connect(self: Any, *_args: Any, **_kwargs: Any) -> None:
        attempts.append((self._host, self._port))
        raise OSError("trapped")

    monkeypatch.setattr(TcpTransportAsync, "connect", connect)
    monkeypatch.setattr(provisioning, "async_probe_install_target", REAL_PROBE)
    monkeypatch.setattr(adb_protocol, "AdbDeviceAsync", REAL_DEVICE)
    current = [object()]
    monkeypatch.setattr(local_adb, "session_for", lambda *_args: current[0])
    reads: list[str] = []

    async def manage(_hass: Any, _session: Any, op: str, *_a: Any, **_k: Any) -> Any:
        reads.append(op)
        return CommandOutcome(
            OUTCOME_APPLIED,
            None,
            {
                "ready": helper_running,
                "managed": False,
                "recovery_hold": False,
                "build_id": "b" * 64 if helper_running else None,
            },
        )

    monkeypatch.setattr(local_adb, "async_manage_outcome", manage)
    boot = [BOOTS[0]]

    async def observe(*_args: Any) -> Any:
        return SimpleNamespace(boot=boot[0])

    monkeypatch.setattr(
        vendor_recovery, "async_session_observation", observe, raising=False
    )
    for _ in range(4):
        current[0] = object()
        for _ in range(72):
            panel.state.now += 300
            await panel.coordinator.async_refresh()
    # A missing helper: the start and its one retry, never again in that boot.
    assert attempts == ([] if helper_running else [("192.168.1.23", 5555)] * 2)
    # Readiness is read over each session, never by ADB: once while the helper
    # answers; with it missing, before each start and once more to stop.
    assert reads == ["adb.ready"] * (4 if helper_running else 6)
    # A new panel boot whose helper is still missing gets its own start.
    boot[0] = BOOTS[1]
    current[0] = object()
    panel.state.now += 300
    await panel.coordinator.async_refresh()
    assert len(attempts) == (0 if helper_running else 3)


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


@pytest.mark.parametrize("ready", [True, False], ids=["ready", "not_ready"])
async def test_the_repair_runs_the_pass_on_confirm_and_says_when_not_ready(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    sent: list[str],
    ready: bool,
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
    device_setup.async_raise_issue(hass, panel.entry)
    issue_id = device_setup.device_setup_issue_id(panel.entry.entry_id)
    flow = await async_create_fix_flow(
        hass, issue_id, {"entry_id": panel.entry.entry_id}
    )
    flow.hass = hass
    flow.issue_id = issue_id
    flow.handler = DOMAIN
    flow.flow_id = "fix"
    menu = await flow.async_step_init()
    # Opening the Repair sends nothing and offers both choices.
    assert menu["type"] == "menu"
    assert menu["menu_options"] == ["confirm_setup", "stop_asking"]
    form = await flow.async_step_confirm_setup()
    assert form["step_id"] == "confirm_setup"
    assert sent == []
    if not ready:
        panel.state.health = replace(panel.state.health, setup_complete=False)
    result = await flow.async_step_confirm_setup({})
    if ready:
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
        assert result["errors"] == {"base": "panel_setup_incomplete"}
        assert sent == []
        assert _owed(panel.entry) == device_setup.OWED_INSTALL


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
    flow.issue_id = issue_id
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


async def _open_setup_repair(hass: HomeAssistant, entry: Any) -> Any:
    device_setup.async_raise_issue(hass, entry)
    issue_id = device_setup.device_setup_issue_id(entry.entry_id)
    flow = await async_create_fix_flow(hass, issue_id, {"entry_id": entry.entry_id})
    flow.hass = hass
    flow.issue_id = issue_id
    flow.handler = DOMAIN
    flow.flow_id = "fix"
    return flow


_REFUSAL = "Error: java.lang.SecurityException: Admin not allowed\\n\\tat dpm\\n"


def _route(panel: Any, route: str, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    """Send the pass over one route; return the helper's command log if typed."""
    from .test_typed_pa_commands import FakeCommands, _target

    if route == "network":
        return None
    if route == "local_shell":
        target = AdbInstallTarget(
            panel.coordinator.client.address,
            "SERIAL-1",
            "Test Panel",
            "arm64-v8a",
            34,
            local_shell=adb_protocol.AdbDeviceAsync(None),
        )
        commands = None
    else:
        commands = FakeCommands(
            {
                "PA_IDENTITY": {"uid": "2000", "su": "absent"},
                "PA_ADMIN": {"admin": "unknown", "home": f"{PACKAGE}/.Home"},
            }
        )
        target = _target(commands)
    monkeypatch.setattr(local_adb, "async_target", AsyncMock(return_value=target))
    return commands


@pytest.mark.parametrize("route", ["network", "local_shell"])
@pytest.mark.parametrize(
    ("answer", "dpm", "readback"),
    [
        pytest.param(
            "refusing",
            "exit 255: Error: java.lang.SecurityException: Admin not allowed  at dpm",
            "admin not listed (dumpsys exit 0)",
            id="refusing",
        ),
        pytest.param(
            "silent",
            "exit 0, no output",
            "admin not listed (dumpsys exit 0)",
            id="silent",
        ),
        pytest.param(
            "readback_fails",
            "exit 0, no output",
            "admin not listed (dumpsys exit 3)",
            id="readback_fails",
        ),
    ],
)
async def test_the_repair_keeps_androids_answer_when_the_admin_is_not_confirmed(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    route: str,
    answer: str,
    dpm: str,
    readback: str,
) -> None:
    """Through the Repair's Submit, as the owner reaches it."""
    _prepare(panel, "no_record")
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    await panel.coordinator.async_refresh()
    _route(panel, route, monkeypatch)
    if answer == "readback_fails":
        panel.state.dumpsys_status = 3
    else:
        panel.state.refused = True
        if answer == "refusing":
            panel.state.dpm_out, panel.state.dpm_status = _REFUSAL, 255
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    with caplog.at_level(logging.INFO, logger=device_setup.__name__):
        result = await flow.async_step_confirm_setup({})

    assert result["errors"] == {"base": "panel_admin_unconfirmed"}
    route_name = "network ADB" if route == "network" else "panel's local ADB shell"
    expected = {"route": route_name, "dpm_set_active_admin": dpm, "readback": readback}
    details = device_setup.attempt_details(panel.entry.entry_id)
    assert details is not None
    assert details["reason"] == "Android did not confirm device admin"
    assert details["admin"] == expected
    assert any(
        record.levelno == logging.INFO
        and f"dpm set-active-admin: {dpm}" in record.getMessage()
        and f"readback: {readback}" in record.getMessage()
        and f"route: {route_name}" in record.getMessage()
        for record in caplog.records
        if record.name == device_setup.__name__
    )
    assert _issue(hass, panel.entry) is not None


async def test_a_long_or_binary_dpm_answer_stays_one_bounded_ascii_line(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
) -> None:
    _prepare(panel, "no_record")
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    await panel.coordinator.async_refresh()
    panel.state.refused = True
    panel.state.dpm_out = "\\033[31mE\\377\\r\\nHAPANELD_ADMIN_END:x:0\\n" + "y" * 900
    panel.state.dpm_status = 1
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    result = await flow.async_step_confirm_setup({})

    assert result["errors"] == {"base": "panel_admin_unconfirmed"}
    details = device_setup.attempt_details(panel.entry.entry_id)
    assert details is not None
    dpm = details["admin"]["dpm_set_active_admin"]
    assert dpm.startswith("exit 1: ")
    assert dpm.isascii() and dpm.isprintable()
    assert len(dpm) <= len("exit 1: ") + 400
    assert "HAPANELD_ADMIN_END:x:0" in dpm


@pytest.mark.parametrize("refusal", [False, True], ids=["unknown", "refused"])
async def test_the_helper_route_reports_what_its_reply_carries(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    refusal: bool,
) -> None:
    """The helper runs dpm itself and replies with the readback only."""
    _prepare(panel, "no_record")
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    await panel.coordinator.async_refresh()
    commands = _route(panel, "helper", monkeypatch)
    if refusal:
        commands.replies["PA_ADMIN"] = adb_protocol.InstallAdbError(
            adb_protocol.InstallAdbErrorCode.TARGET_UNREACHABLE
        )
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    with caplog.at_level(logging.INFO, logger=device_setup.__name__):
        result = await flow.async_step_confirm_setup({})

    assert result["type"] == "form"
    assert ("PA_ADMIN", ()) in commands.calls
    details = device_setup.attempt_details(panel.entry.entry_id)
    assert details is not None
    messages = [
        record.getMessage()
        for record in caplog.records
        if record.name == device_setup.__name__ and record.levelno == logging.INFO
    ]
    if refusal:
        # The refusal is the logged reason; no claim answer was received.
        assert details["reason"] == "InstallAdbError: target_unreachable"
        assert "admin" not in details
        assert any("InstallAdbError: target_unreachable" in m for m in messages)
    else:
        assert details["admin"] == {
            "route": "panel helper (PA_ADMIN)",
            "readback": "admin unknown",
            "dpm_set_active_admin": "not reported by the panel app's helper",
        }
        assert any("route: panel helper (PA_ADMIN)" in m for m in messages)


async def test_a_finished_pass_and_stop_asking_drop_the_kept_answer(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
) -> None:
    _prepare(panel, "no_record")
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    await panel.coordinator.async_refresh()
    panel.state.refused = True
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    await flow.async_step_confirm_setup({})
    assert device_setup.attempt_details(panel.entry.entry_id) is not None
    panel.state.refused = False
    result = await flow.async_step_confirm_setup({})
    assert result["type"] == "create_entry"
    assert device_setup.attempt_details(panel.entry.entry_id) is None

    panel.state.refused = True
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    (panel.directory / "admin").unlink()
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    await flow.async_step_confirm_setup({})
    assert device_setup.attempt_details(panel.entry.entry_id) is not None
    await flow.async_step_stop_asking()
    assert device_setup.attempt_details(panel.entry.entry_id) is None
