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
    failure_store,
    local_adb,
    local_adb_bootstrap,
    provisioning,
)
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP,
    CONF_DEVICE_SETUP_OWED,
    DOMAIN,
)
from custom_components.panel_assistant.repairs import async_create_fix_flow
from custom_components.panel_assistant.transport_sessions import async_get_sessions

from .patch_bindings import set_everywhere
from .repair_flow_helpers import bind_issue
from .test_deferred_admin import PACKAGE, panel  # noqa: F401
from .test_device_setup_trigger import (  # noqa: F401
    RECORDED,
    SESSION_HEALTH,
    _issue,
    _owed,
    _prepare,
    _set_up,
    _shell_answer,
    sent,
)
from .test_management import HELLO, MANAGED, STATUS_BODY, Panel, _connect
from .test_transport import WsClientFactory, _receive

LOCAL_ROUTE_FAILED = "the local setup route failed"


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
            message = await _receive(connected.client)
        except Exception:
            # The panel closed its session.
            return
        if message.get("type") != "event":
            continue
        event = message["event"]
        if event.get("kind") != "manage":
            continue
        ops.append(event["op"])
        if event["op"] == "snapshot":
            health = SESSION_HEALTH.format(vc=1, pending=0)
            await connected.reply(
                event, "applied", result={"health": health, "status": STATUS_BODY}
            )
            continue
        await answer(event)


async def _open_setup_repair(hass: HomeAssistant, entry: Any) -> Any:
    device_setup.async_raise_issue(hass, entry)
    issue_id = device_setup.device_setup_issue_id(entry.entry_id)
    flow = await async_create_fix_flow(hass, issue_id, {"entry_id": entry.entry_id})
    flow.hass = hass
    bind_issue(flow, issue_id)
    flow.handler = DOMAIN
    flow.flow_id = "fix"
    await flow.async_step_init()
    return flow


async def _confirm_with_session(
    flow: Any, connected: Any, answer: Any, ops: list[str]
) -> Any:
    responder = asyncio.create_task(_answer_session(connected, answer, ops))
    try:
        async with asyncio.timeout(20):
            return await flow.async_step_confirm_setup({})
    finally:
        responder.cancel()


def _setup_messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == device_setup.__name__
    ]


def _ready_answer() -> dict[str, Any]:
    return {"ready": True, "managed": True, "recovery_hold": False}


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
    the pass over it.
    """
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)
    ops: list[str] = []

    async def local_route_not_ready(event: dict[str, Any]) -> None:
        await connected.reply(event, "refused", code="unknown_command")

    with caplog.at_level(logging.INFO, logger=device_setup.__name__):
        result = await _confirm_with_session(
            flow, connected, local_route_not_ready, ops
        )
    assert result["type"] == "create_entry"
    # The local route was asked first, and only its readiness was asked.
    assert [op for op in ops if op != "snapshot"] == ["adb.ready"]
    assert panel.state.connections == 1
    assert (panel.directory / "calls").read_text().splitlines() == [
        f"set-active-admin {PACKAGE}/{PACKAGE}.platform.PanelDeviceAdminReceiver"
    ]
    assert panel.entry.data[CONF_DEVICE_SETUP] == RECORDED
    assert _owed(panel.entry) is None
    assert _issue(hass, panel.entry) is None
    assert any(
        LOCAL_ROUTE_FAILED in message and "trying network ADB" in message
        for message in _setup_messages(caplog)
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
    """The fallback failed too: the owner gets the connection text, no prompt."""
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)
    monkeypatch.setattr(
        adb_protocol.AdbDeviceAsync, "connect", AsyncMock(return_value=False)
    )

    async def local_route_not_ready(event: dict[str, Any]) -> None:
        await connected.reply(event, "refused", code="unknown_command")

    with caplog.at_level(logging.INFO, logger=device_setup.__name__):
        result = await _confirm_with_session(flow, connected, local_route_not_ready, [])
    assert result["type"] == "form"
    assert result["errors"] == {"base": "panel_connection_unavailable"}
    messages = _setup_messages(caplog)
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
    ops: list[str] = []

    async def ask_for_approval(event: dict[str, Any]) -> None:
        if event["op"] == "adb.ready":
            await connected.reply(event, "applied", result=_ready_answer())
            return
        assert event["op"] == "adb.shell"
        await connected.reply(event, "pending_approval")
        if ended == "session_closed":
            await connected.client.close()
        elif ended == "failed":
            await connected.reply(event, "failed", code="failed")
        elif ended == "approved_nonzero":
            await connected.reply(
                event,
                "applied",
                result={
                    "stdout_b64": "",
                    "exit_code": 1,
                    "timed_out": False,
                    "truncated": False,
                },
            )
        else:
            await connected.reply(event, "refused", code=ended)

    with caplog.at_level(logging.INFO, logger=device_setup.__name__):
        result = await _confirm_with_session(flow, connected, ask_for_approval, ops)
    assert result["type"] == "form"
    assert result["errors"] == {"base": "panel_approval"}
    # One prompt, then nothing on any other route.
    assert [op for op in ops if op != "snapshot"] == ["adb.ready", "adb.shell"]
    assert panel.state.connections == 0
    assert sent == []
    messages = _setup_messages(caplog)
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
    import base64

    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)
    shells: list[str] = []

    async def fail_after_identity(event: dict[str, Any]) -> None:
        if event["op"] == "adb.ready":
            await connected.reply(event, "applied", result=_ready_answer())
            return
        assert event["op"] == "adb.shell"
        command = event["args"]["command"]
        shells.append(command)
        # The route's own identity proof is two shells; the pass's first
        # step after it fails on the panel.
        answer = _shell_answer(command) if len(shells) <= 2 else None
        if answer is None:
            await connected.reply(event, "failed", code="failed")
            return
        await connected.reply(
            event,
            "applied",
            result={
                "stdout_b64": base64.b64encode(answer.encode()).decode(),
                "exit_code": 0,
                "timed_out": False,
                "truncated": False,
            },
        )

    result = await _confirm_with_session(flow, connected, fail_after_identity, [])
    assert len(shells) == 3
    assert result["type"] == "form"
    assert result["errors"] == {"base": "panel_connection_unavailable"}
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
            await connected.reply(event, "applied", result=_ready_answer())
            return
        assert event["op"] == "adb.shell"
        await connected.reply(event, "pending_approval")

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


async def test_a_failed_network_bootstrap_is_not_tried_again(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The local route's own network bootstrap failed: no second connection."""
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)

    async def refuse_tcp_connection(_device: Any, **_kwargs: Any) -> bool:
        panel.state.connections += 1
        raise ConnectionRefusedError

    monkeypatch.setattr(adb_protocol.AdbDeviceAsync, "connect", refuse_tcp_connection)

    async def needs_bootstrap(event: dict[str, Any]) -> None:
        if event["op"] == "adb.ready":
            await connected.reply(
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
        if event["args"]:
            # An app without leases: the plain prepare follows.
            await connected.reply(event, "refused", code="invalid_value")
            return
        sha = "a" * 64
        await connected.reply(
            event,
            "applied",
            result={
                "path": f"/data/user/0/{PACKAGE_ID}/cache/adb-recovery/helper-{sha}",
                "sha256": sha,
                "build_id": "b" * 64,
            },
        )

    with caplog.at_level(logging.INFO, logger=device_setup.__name__):
        result = await _confirm_with_session(flow, connected, needs_bootstrap, [])
    assert result["type"] == "form"
    assert result["errors"] == {"base": "panel_connection_unavailable"}
    assert panel.state.connections == 1
    messages = _setup_messages(caplog)
    assert not any(LOCAL_ROUTE_FAILED in message for message in messages)
    assert any("network ADB: InstallAdbError" in message for message in messages)
    assert sent == []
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
    bootstrap = AsyncMock(return_value=True)
    monkeypatch.setattr(local_adb_bootstrap, "async_bootstrap", bootstrap)

    readies: list[str] = []

    async def never_ready(event: dict[str, Any]) -> None:
        if event["op"] == "adb.shell":
            await connected.reply(event, "failed", code="failed")
            return
        if event["op"] == "adb.ready" and readies and after == "identity_fails":
            await connected.reply(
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
            await connected.reply(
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
        if event["args"]:
            await connected.reply(event, "refused", code="invalid_value")
            return
        sha = "a" * 64
        await connected.reply(
            event,
            "applied",
            result={
                "path": f"/data/user/0/{PACKAGE_ID}/cache/adb-recovery/helper-{sha}",
                "sha256": sha,
                "build_id": "b" * 64,
            },
        )

    with caplog.at_level(logging.INFO, logger=device_setup.__name__):
        result = await _confirm_with_session(flow, connected, never_ready, [])
    assert bootstrap.await_count == 1
    assert result["type"] == "form"
    assert result["errors"] == {"base": "panel_connection_unavailable"}
    assert panel.state.connections == 0
    assert not (panel.directory / "calls").exists()
    assert not any(LOCAL_ROUTE_FAILED in m for m in _setup_messages(caplog))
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

    async def local_route_not_ready(event: dict[str, Any]) -> None:
        await connected.reply(event, "refused", code="unknown_command")

    result = await _confirm_with_session(flow, connected, local_route_not_ready, [])
    assert result["type"] == "form"
    assert result["errors"] == {"base": "panel_identity_changed"}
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
        set_everywhere(
            monkeypatch,
            provisioning,
            "async_probe_install_target",
            probe_after_a_reconnect,
        )

    async def reconnect(event: dict[str, Any]) -> None:
        await connected.reply(event, "refused", code="unknown_command")

    result = await _confirm_with_session(flow, connected, reconnect, [])
    assert reconnected
    latest = async_get_sessions(hass).get(panel.entry.entry_id)
    assert latest is not session and latest.local_adb_identity is None
    assert result["type"] == "form"
    assert result["errors"] == {"base": "panel_identity_changed"}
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
    pending = failure_store.async_setup_update_pending
    responders: list[asyncio.Task[None]] = []
    ops: list[str] = []

    client = await hass_ws_client(hass, hass_read_only_access_token)

    async def reconnect_then_check(*args: Any, **kwargs: Any) -> Any:
        if responders or sys._getframe(1).f_code.co_name != "async_attempt":
            return await pending(*args, **kwargs)
        # The attempt has taken its session; the panel reconnects now.
        await client.send_json_auto_id(
            {**HELLO, "capabilities": [*MANAGED, "local_adb"]}
        )
        hello = await _receive(client)
        assert hello["success"], hello
        fresh = Panel(client, hello)

        async def deny(event: dict[str, Any]) -> None:
            if event["op"] == "adb.ready":
                await fresh.reply(event, "applied", result=_ready_answer())
                return
            assert event["op"] == "adb.shell"
            await fresh.reply(event, "pending_approval")
            await fresh.reply(event, "refused", code="approval_denied")

        responders.append(asyncio.create_task(_answer_session(fresh, deny, ops)))
        return await pending(*args, **kwargs)

    set_everywhere(
        monkeypatch, failure_store, "async_setup_update_pending", reconnect_then_check
    )

    old_ops: list[str] = []

    async def unused(event: dict[str, Any]) -> None:
        await connected.reply(event, "refused", code="unknown_command")

    try:
        result = await _confirm_with_session(flow, connected, unused, old_ops)
    finally:
        for task in responders:
            task.cancel()
    assert responders
    assert [op for op in old_ops if op != "snapshot"] == []
    assert [op for op in ops if op != "snapshot"] == ["adb.ready", "adb.shell"]
    assert result["type"] == "form"
    assert result["errors"] == {"base": "panel_approval"}
    assert panel.state.connections == 0
    assert not (panel.directory / "calls").exists()
    assert sent == []
    await hass.config_entries.async_unload(panel.entry.entry_id)


def _needs_bootstrap(connected: Any) -> Any:
    """A panel whose recovery owner is not running: Repair must bootstrap it."""

    async def answer(event: dict[str, Any]) -> None:
        if event["op"] == "adb.ready":
            await connected.reply(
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
        if event["args"]:
            await connected.reply(event, "refused", code="invalid_value")
            return
        sha = "a" * 64
        await connected.reply(
            event,
            "applied",
            result={
                "path": f"/data/user/0/{PACKAGE_ID}/cache/adb-recovery/helper-{sha}",
                "sha256": sha,
                "build_id": "b" * 64,
            },
        )

    return answer


async def test_a_rootless_panel_finishes_on_the_bootstrap_connection(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
) -> None:
    """The bootstrap's network ADB found a rootless panel: the pass uses it.

    The connection the local route's bootstrap opened is the one route the
    pass was authorized to open; setup finishes on it without a second one.
    """
    panel.state.probe_dials = True
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)
    ops: list[str] = []

    result = await _confirm_with_session(
        flow, connected, _needs_bootstrap(connected), ops
    )
    assert result["type"] == "create_entry"
    assert [op for op in ops if op != "snapshot"] == [
        "adb.ready",
        "adb.prepare",
        "adb.prepare",
    ]
    assert panel.state.connections == panel.state.closes == 1
    assert (panel.directory / "calls").read_text().splitlines() == [
        f"set-active-admin {PACKAGE}/{PACKAGE}.platform.PanelDeviceAdminReceiver"
    ]
    assert panel.entry.data[CONF_DEVICE_SETUP] == RECORDED
    assert _owed(panel.entry) is None
    await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_the_rootless_bootstrap_route_keeps_the_proved_panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
) -> None:
    """A reconnect forgot the panel a local route proved: the route stops."""
    panel.state.probe_dials = True
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    session = async_get_sessions(hass).get(panel.entry.entry_id)
    assert session is not None
    local_adb.record_identity(
        hass, panel.entry, session, ("OTHER-SERIAL", "Other", "arm64-v8a", 27)
    )
    connected = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, [*MANAGED, "local_adb"]
    )
    flow = await _open_setup_repair(hass, panel.entry)

    result = await _confirm_with_session(
        flow, connected, _needs_bootstrap(connected), []
    )
    assert result["type"] == "form"
    assert result["errors"] == {"base": "panel_identity_changed"}
    assert panel.state.connections == panel.state.closes
    assert panel.state.connections <= 1
    assert not (panel.directory / "calls").exists()
    assert _owed(panel.entry) == device_setup.OWED_INSTALL
    await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_the_rootless_bootstrap_route_waits_for_a_running_install(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
) -> None:
    """An install holds the panel: the kept connection closes unused."""
    panel.state.probe_dials = True
    panel.state.active_install = True
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)

    result = await _confirm_with_session(
        flow, connected, _needs_bootstrap(connected), []
    )
    assert result["type"] == "form"
    assert result["errors"] == {"base": "panel_installing"}
    assert panel.state.connections == panel.state.closes == 1
    assert not (panel.directory / "calls").exists()
    await hass.config_entries.async_unload(panel.entry.entry_id)


_REAL_PROBE = provisioning.async_probe_install_target


def _probe_through_real_provisioning(
    monkeypatch: pytest.MonkeyPatch,
    panel: Any,  # noqa: F811
    *,
    drop: str | None = None,
) -> None:
    """Run the production probe over the fake panel's in-memory ADB device.

    The probe dials through ``provisioning.AdbDeviceAsync`` and reads package
    presence and identity; ``drop`` names a command prefix whose shell loses
    the connection.
    """
    import re

    from .test_provisioning import (
        _FIRST_NONCE,
        _presence_output,
        _target_facts_output,
    )

    stand_in = adb_protocol.AdbDeviceAsync

    class Device(stand_in):  # type: ignore[misc, valid-type]
        async def streaming_shell(self, command: str, **kwargs: Any) -> Any:
            match = re.search(r"HAPANELD_(\w+?)_BEGIN:([a-f0-9]{32})", command)
            assert match is not None
            kind, nonce = match[1], match[2]
            if drop is not None and kind == drop:
                raise ConnectionResetError
            if kind == "PKG":
                yield _presence_output(successor_present=True).replace(
                    _FIRST_NONCE.encode(), nonce.encode()
                )
                return
            if kind == "ID":
                yield _target_facts_output(
                    model="Test Panel",
                    serial=panel.state.serial,
                    primary_abi="arm64-v8a",
                    android_sdk="34",
                    nonce=nonce,
                )
                return
            async for chunk in super().streaming_shell(command, **kwargs):
                yield chunk

    monkeypatch.setattr(adb_protocol, "AdbDeviceAsync", Device)
    monkeypatch.setattr(provisioning, "AdbDeviceAsync", Device)
    set_everywhere(monkeypatch, provisioning, "async_probe_install_target", _REAL_PROBE)


async def test_the_real_probe_hands_its_one_connection_to_the_rootless_pass(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Production probe, bootstrap and pass share one dial, closed once."""
    _probe_through_real_provisioning(monkeypatch, panel)
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)

    result = await _confirm_with_session(
        flow, connected, _needs_bootstrap(connected), []
    )
    assert result["type"] == "create_entry"
    assert panel.state.connections == panel.state.closes == 1
    assert (panel.directory / "calls").read_text().splitlines() == [
        f"set-active-admin {PACKAGE}/{PACKAGE}.platform.PanelDeviceAdminReceiver"
    ]
    await hass.config_entries.async_unload(panel.entry.entry_id)


@pytest.mark.parametrize("drop", ["ID", "POSTURE"])
async def test_a_disconnect_on_the_kept_connection_closes_it(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    drop: str,
) -> None:
    """The panel drops ADB in the probe or the bootstrap: closed, nothing written."""
    _probe_through_real_provisioning(monkeypatch, panel, drop=drop)
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)

    result = await _confirm_with_session(
        flow, connected, _needs_bootstrap(connected), []
    )
    assert result["type"] == "form"
    # Every dial is closed. A probe that fails before the bootstrap learns
    # the posture leaves the pass to the network route, which dials again.
    assert (
        panel.state.connections == panel.state.closes == (1 if drop == "POSTURE" else 2)
    )
    assert not (panel.directory / "calls").exists()
    await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_cancelling_while_the_probe_connection_is_held_closes_it(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repair is cancelled while the panel prepares recovery: the probe's
    connection, held for the bootstrap, is closed."""
    _probe_through_real_provisioning(monkeypatch, panel)
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)
    preparing = asyncio.Event()
    answer = _needs_bootstrap(connected)

    async def hold_prepare(event: dict[str, Any]) -> None:
        if event["op"] == "adb.prepare":
            preparing.set()
            return
        await answer(event)

    responder = asyncio.create_task(_answer_session(connected, hold_prepare, []))
    confirm = asyncio.create_task(flow.async_step_confirm_setup({}))
    try:
        async with asyncio.timeout(20):
            await preparing.wait()
        assert panel.state.connections == 1
        assert panel.state.closes == 0
        confirm.cancel()
        with pytest.raises(asyncio.CancelledError):
            await confirm
    finally:
        responder.cancel()
    assert panel.state.connections == panel.state.closes == 1
    assert not (panel.directory / "calls").exists()
    await hass.config_entries.async_unload(panel.entry.entry_id)
