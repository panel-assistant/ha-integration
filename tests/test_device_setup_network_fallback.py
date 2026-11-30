"""The setup Repair finishes over network ADB when the local route fails.

PA #38: a panel whose session offers local ADB but whose local route never
opens, with nobody asked to approve it, while network ADB to its pinned
address works. Every case goes through a real caller: the Repair's fix flow,
or the pass an install or update starts.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant import (
    adb_protocol,
    device_setup,
    install_jobs,
    local_adb,
    local_adb_bootstrap,
    provisioning,
)
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP,
    CONF_DEVICE_SETUP_OWED,
)
from custom_components.panel_assistant.transport_sessions import async_get_sessions

from .test_deferred_admin import PACKAGE, panel  # noqa: F401
from .test_device_setup_trigger import (  # noqa: F401
    ADB_GUIDANCE,
    LOCAL_GUIDANCE,
    RECORDED,
    SESSION_HEALTH,
    _issue,
    _open_setup_repair,
    _owed,
    _prepare,
    _set_up,
    _shell_answer,
    sent,
)
from .test_management import HELLO, MANAGED, STATUS_BODY, Panel, _connect
from .test_transport import WsClientFactory, _receive

LOCAL_FAILED_GUIDANCE = (
    "The panel's local setup connection stopped before setup finished. "
    "Check that the panel is on and connected, then select Submit."
)
LOCAL_ROUTE_FAILED = "the local setup route failed"


def _shell_reply(answer: str) -> dict[str, Any]:
    import base64

    return {
        "stdout_b64": base64.b64encode(answer.encode()).decode(),
        "exit_code": 0,
        "timed_out": False,
        "truncated": False,
    }


async def _local_session_panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    token: str,
    panel: Any,  # noqa: F811
) -> Any:
    """A loaded entry owing an install's pass, with a live local ADB session."""
    _prepare(panel, "no_record")
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    panel.state.health = replace(panel.state.health, panel_id="alpha")
    await _set_up(hass, panel.entry)
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    return await _connect(hass, hass_ws_client, token, [*MANAGED, "local_adb"])


async def _answer_session(connected: Any, answer: Any, ops: list[str]) -> None:
    """Answer snapshots as the panel; hand every other manage event to ``answer``."""
    while True:
        try:
            event = (await _receive(connected.client))["event"]
        except Exception:
            # The panel closed its session.
            return
        if event.get("kind") != "manage":
            continue
        ops.append(event["op"])
        if event["op"] == "snapshot":
            health = SESSION_HEALTH.format(vc=1, pending=0)
            await connected.answer(
                event, "applied", result={"health": health, "status": STATUS_BODY}
            )
            continue
        await answer(event)


async def _confirm_with_session(
    hass: HomeAssistant, flow: Any, connected: Any, answer: Any, ops: list[str]
) -> Any:
    responder = asyncio.create_task(_answer_session(connected, answer, ops))
    try:
        async with asyncio.timeout(20):
            return await flow.async_step_confirm_setup({})
    finally:
        responder.cancel()


async def test_the_repair_finishes_over_network_adb_when_the_local_route_fails(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    """PA #38: the local route never opens and nobody was asked to approve it.

    Network ADB to the pinned address works, so the confirmed Repair finishes
    the pass over it instead of telling the owner to look for a prompt.
    """
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    ops: list[str] = []

    async def local_route_not_ready(event: dict[str, Any]) -> None:
        await connected.answer(event, "refused", code="unknown_command")

    with caplog.at_level(logging.INFO, logger=device_setup.__name__):
        result = await _confirm_with_session(
            hass, flow, connected, local_route_not_ready, ops
        )
    assert result["type"] == "create_entry"
    # The local route was asked first, and only its readiness was asked.
    assert [op for op in ops if op != "snapshot"] == ["adb.ready"]
    assert panel.state.connections == 1
    assert (panel.directory / "calls").read_text().splitlines() == [
        f"set-active-admin {PACKAGE}/{PACKAGE}.platform.PanelDeviceAdminReceiver"
    ]
    assert panel.state.vendor_passes == 1
    assert panel.entry.data[CONF_DEVICE_SETUP] == RECORDED
    assert _owed(panel.entry) is None
    assert _issue(hass, panel.entry) is None
    assert any(
        LOCAL_ROUTE_FAILED in record.getMessage()
        and "trying network ADB" in record.getMessage()
        for record in caplog.records
        if record.name == device_setup.__name__
    )
    await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_the_repair_names_network_adb_when_both_routes_fail(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The fallback failed too: the owner is told about network debugging."""
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    monkeypatch.setattr(
        adb_protocol.AdbDeviceAsync, "connect", AsyncMock(return_value=False)
    )

    async def local_route_not_ready(event: dict[str, Any]) -> None:
        await connected.answer(event, "refused", code="unknown_command")

    with caplog.at_level(logging.INFO, logger=device_setup.__name__):
        result = await _confirm_with_session(
            hass, flow, connected, local_route_not_ready, []
        )
    assert result["type"] == "form"
    assert result["errors"] == {"base": "panel_not_ready"}
    assert result["description_placeholders"]["reason"] == ADB_GUIDANCE
    messages = [
        record.getMessage()
        for record in caplog.records
        if record.name == device_setup.__name__
    ]
    assert any(LOCAL_ROUTE_FAILED in message for message in messages)
    assert any(
        "network ADB: InstallAdbError: target_unreachable" in message
        for message in messages
    )
    assert sent == []
    assert _owed(panel.entry) == device_setup.OWED_INSTALL
    await hass.config_entries.async_unload(panel.entry.entry_id)


@pytest.mark.parametrize(
    "ended",
    [
        "approval_denied",
        "approval_timeout",
        "expired",
        "failed",
        "approved_nonzero",
        "session_closed",
    ],
)
async def test_an_approval_the_repair_asked_for_never_falls_back(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    ended: str,
) -> None:
    """Someone at the panel was asked: no network ADB, and the text says so."""
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    ops: list[str] = []

    async def ask_for_approval(event: dict[str, Any]) -> None:
        if event["op"] == "adb.ready":
            await connected.answer(
                event,
                "applied",
                result={"ready": True, "managed": True, "recovery_hold": False},
            )
            return
        assert event["op"] == "adb.shell"
        await connected.answer(event, "pending_approval")
        if ended == "session_closed":
            await connected.client.close()
        elif ended == "failed":
            await connected.answer(event, "failed", code="failed")
        elif ended == "approved_nonzero":
            await connected.answer(
                event, "applied", result={**_shell_reply(""), "exit_code": 1}
            )
        else:
            await connected.answer(event, "refused", code=ended)

    with caplog.at_level(logging.INFO, logger=device_setup.__name__):
        result = await _confirm_with_session(
            hass, flow, connected, ask_for_approval, ops
        )
    assert result["type"] == "form"
    assert result["description_placeholders"]["reason"] == LOCAL_GUIDANCE
    # One prompt, then nothing on any other route.
    assert [op for op in ops if op != "snapshot"] == ["adb.ready", "adb.shell"]
    assert panel.state.connections == 0
    assert sent == []
    messages = [
        record.getMessage()
        for record in caplog.records
        if record.name == device_setup.__name__
    ]
    assert not any(LOCAL_ROUTE_FAILED in message for message in messages)
    assert any(
        "local route: InstallAdbError: target_unreachable" in message
        for message in messages
    )
    assert _owed(panel.entry) == device_setup.OWED_INSTALL
    await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_a_local_failure_after_the_route_opened_names_no_prompt(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
) -> None:
    """The route opened and a later step failed: no approval was asked for."""
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    shells: list[str] = []

    async def fail_after_identity(event: dict[str, Any]) -> None:
        if event["op"] == "adb.ready":
            await connected.answer(
                event,
                "applied",
                result={"ready": True, "managed": True, "recovery_hold": False},
            )
            return
        assert event["op"] == "adb.shell"
        command = event["args"]["command"]
        shells.append(command)
        # The route's own identity proof is two shells; the pass's first
        # step after it fails on the panel.
        answer = _shell_answer(command) if len(shells) <= 2 else None
        if answer is None:
            await connected.answer(event, "failed", code="failed")
            return
        await connected.answer(event, "applied", result=_shell_reply(answer))

    result = await _confirm_with_session(hass, flow, connected, fail_after_identity, [])
    assert len(shells) == 3
    assert result["type"] == "form"
    assert result["description_placeholders"]["reason"] == LOCAL_FAILED_GUIDANCE
    assert panel.state.connections == 0
    assert sent == []
    await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_an_operations_pass_stops_at_a_pending_local_approval(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without the owner's Repair, a prompt raises SetupApprovalPending.

    The pass never answers it over network ADB: one prompt, then the Repair.
    """
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    raised: list[BaseException] = []
    attempt = device_setup.async_attempt

    async def observed(*args: Any, **kwargs: Any) -> Any:
        try:
            return await attempt(*args, **kwargs)
        except BaseException as err:
            raised.append(err)
            raise

    monkeypatch.setattr(device_setup, "async_attempt", observed)
    ops: list[str] = []

    async def ask_for_approval(event: dict[str, Any]) -> None:
        if event["op"] == "adb.ready":
            await connected.answer(
                event,
                "applied",
                result={"ready": True, "managed": True, "recovery_hold": False},
            )
            return
        assert event["op"] == "adb.shell"
        await connected.answer(event, "pending_approval")

    responder = asyncio.create_task(_answer_session(connected, ask_for_approval, ops))
    try:
        async with asyncio.timeout(20):
            device_setup.async_start(hass, panel.entry)
            await hass.async_block_till_done(wait_background_tasks=True)
    finally:
        responder.cancel()
    assert [type(err) for err in raised] == [device_setup.SetupApprovalPending]
    assert [op for op in ops if op != "snapshot"] == ["adb.ready", "adb.shell"]
    assert panel.state.connections == 0
    assert sent == []
    assert _owed(panel.entry) == device_setup.OWED_INSTALL
    assert _issue(hass, panel.entry) is not None
    await hass.config_entries.async_unload(panel.entry.entry_id)


@pytest.mark.parametrize("after", ["never_ready", "identity_fails"])
async def test_network_adb_the_local_route_opened_is_not_opened_again(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    after: str,
) -> None:
    """Its bootstrap launched recovery; a later local step failed.

    Recovery never answered ready, or answered and the identity read failed.
    """
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    bootstrap = AsyncMock(return_value=True)
    monkeypatch.setattr(local_adb_bootstrap, "async_bootstrap", bootstrap)

    readies: list[str] = []

    async def never_ready(event: dict[str, Any]) -> None:
        if event["op"] == "adb.shell":
            await connected.answer(event, "failed", code="failed")
            return
        if event["op"] == "adb.ready" and readies and after == "identity_fails":
            await connected.answer(
                event,
                "applied",
                result={
                    "ready": True,
                    "managed": True,
                    "recovery_hold": False,
                    "build_id": "b" * 64,
                },
            )
            return
        if event["op"] == "adb.ready":
            readies.append(event["op"])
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
            return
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

    with caplog.at_level(logging.INFO, logger=device_setup.__name__):
        result = await _confirm_with_session(hass, flow, connected, never_ready, [])
    assert bootstrap.await_count == 1
    assert result["type"] == "form"
    assert result["description_placeholders"]["reason"] == LOCAL_FAILED_GUIDANCE
    assert panel.state.connections == 0
    assert not (panel.directory / "calls").exists()
    assert not any(
        LOCAL_ROUTE_FAILED in record.getMessage()
        for record in caplog.records
        if record.name == device_setup.__name__
    )
    await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_the_fallback_keeps_the_panel_the_local_route_proved(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
) -> None:
    """The pinned address answers as another device: nothing is changed."""
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    session = async_get_sessions(hass).get(panel.entry.entry_id)
    assert session is not None
    local_adb.record_identity(
        hass, panel.entry, session, ("OTHER-SERIAL", "Other", "arm64-v8a", 27)
    )
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()

    async def local_route_not_ready(event: dict[str, Any]) -> None:
        await connected.answer(event, "refused", code="unknown_command")

    result = await _confirm_with_session(
        hass, flow, connected, local_route_not_ready, []
    )
    assert result["type"] == "form"
    assert result["errors"] == {"base": "panel_not_ready"}
    assert panel.state.connections == 0
    assert not (panel.directory / "calls").exists()
    assert sent == []
    assert _owed(panel.entry) == device_setup.OWED_INSTALL
    await hass.config_entries.async_unload(panel.entry.entry_id)


@pytest.mark.parametrize("when", ["before_the_attempt", "during_the_probe"])
async def test_a_reconnect_does_not_forget_the_panel_the_route_proved(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    when: str,
) -> None:
    """The panel reconnects before the fallback: the proved device still counts."""
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    session = async_get_sessions(hass).get(panel.entry.entry_id)
    assert session is not None
    local_adb.record_identity(
        hass, panel.entry, session, ("OTHER-SERIAL", "Other", "arm64-v8a", 27)
    )
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    reconnected: list[Any] = []
    probe = provisioning.async_probe_install_target

    async def probe_after_a_reconnect(*args: Any, **kwargs: Any) -> Any:
        # A fresh session, which has proved nothing yet, replaces it.
        reconnected.append(
            await _connect(
                hass,
                hass_ws_client,
                hass_read_only_access_token,
                [*MANAGED, "local_adb"],
            )
        )
        return await probe(*args, **kwargs)

    if when == "before_the_attempt":
        reconnected.append(
            await _connect(
                hass,
                hass_ws_client,
                hass_read_only_access_token,
                [*MANAGED, "local_adb"],
            )
        )
        connected = reconnected[0]
    else:
        monkeypatch.setattr(
            provisioning, "async_probe_install_target", probe_after_a_reconnect
        )

    async def reconnect(event: dict[str, Any]) -> None:
        await connected.answer(event, "refused", code="unknown_command")

    result = await _confirm_with_session(hass, flow, connected, reconnect, [])
    assert reconnected
    latest = async_get_sessions(hass).get(panel.entry.entry_id)
    assert latest is not session and latest.local_adb_identity is None
    assert result["type"] == "form"
    assert result["errors"] == {"base": "panel_not_ready"}
    assert panel.state.connections == 0
    assert not (panel.directory / "calls").exists()
    assert sent == []
    await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_a_prompt_on_a_session_that_reconnected_mid_attempt_still_counts(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The panel reconnects after the attempt began, then shows and denies a prompt."""
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    manager = install_jobs.async_get_install_job_manager
    responders: list[asyncio.Task[None]] = []
    ops: list[str] = []
    client = await hass_ws_client(hass, hass_read_only_access_token)

    async def reconnect_then_manager(*args: Any, **kwargs: Any) -> Any:
        if responders or sys._getframe(1).f_code.co_name != "async_attempt":
            return await manager(*args, **kwargs)
        # The attempt has taken its session; the panel reconnects now.
        await client.send_json_auto_id(
            {**HELLO, "capabilities": [*MANAGED, "local_adb"]}
        )
        hello = await _receive(client)
        assert hello["success"], hello
        fresh = Panel(client, hello)

        async def deny(event: dict[str, Any]) -> None:
            if event["op"] == "adb.ready":
                await fresh.answer(
                    event,
                    "applied",
                    result={"ready": True, "managed": True, "recovery_hold": False},
                )
                return
            assert event["op"] == "adb.shell"
            await fresh.answer(event, "pending_approval")
            await fresh.answer(event, "refused", code="approval_denied")

        responders.append(asyncio.create_task(_answer_session(fresh, deny, ops)))
        return await manager(*args, **kwargs)

    monkeypatch.setattr(
        install_jobs, "async_get_install_job_manager", reconnect_then_manager
    )
    old_ops: list[str] = []

    async def unused(event: dict[str, Any]) -> None:
        await connected.answer(event, "refused", code="unknown_command")

    try:
        result = await _confirm_with_session(hass, flow, connected, unused, old_ops)
    finally:
        for task in responders:
            task.cancel()
    assert responders
    assert [op for op in old_ops if op != "snapshot"] == []
    assert [op for op in ops if op != "snapshot"] == ["adb.ready", "adb.shell"]
    assert result["type"] == "form"
    assert result["description_placeholders"]["reason"] == LOCAL_GUIDANCE
    assert panel.state.connections == 0
    assert not (panel.directory / "calls").exists()
    assert sent == []
    await hass.config_entries.async_unload(panel.entry.entry_id)
