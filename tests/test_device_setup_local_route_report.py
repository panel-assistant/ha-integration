"""The setup Repair's report says why the local setup route was not used.

PA #38 follow-up: the reports of a rooted panel whose session offers local
ADB said only ``local route: InstallAdbError: target_unreachable`` or named
network ADB alone. Each try now carries ``local_route``: the step that failed,
the panel's readiness answer, the error's class and code and the class of the
error that caused it. Every case confirms the Repair and sends its report, as
the Repairs dialog does, against the stand-in panel and session the fallback
tests use.
"""

from __future__ import annotations

import asyncio
import base64
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.panel_assistant import (
    adb_protocol,
    local_adb_bootstrap,
    provisioning,
)
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.support_report import SUPPORT_REPORT_SEND_URL

from .patch_bindings import set_everywhere
from .test_deferred_admin import panel  # noqa: F401
from .test_device_setup_network_fallback import (
    _answer_session,
    _confirm_with_session,
    _local_session_panel,
    _open_setup_repair,
)
from .test_device_setup_trigger import _shell_answer, sent  # noqa: F401
from .test_transport import WsClientFactory

NOT_READY = {
    "ready": False,
    "managed": True,
    "recovery_hold": False,
    "build_id": None,
}
SHA = "a" * 64
BUILD = "b" * 64


@pytest.fixture
def network_adb_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """The pinned network route answers as a panel with network debugging off."""
    set_everywhere(
        monkeypatch,
        provisioning,
        "async_probe_install_target",
        AsyncMock(
            return_value=provisioning.InstallTargetProbe(
                provisioning.InstallTargetState.ADB_UNREACHABLE
            )
        ),
    )


async def _sent_report(
    hass: HomeAssistant, flow: Any, aioclient_mock: AiohttpClientMocker
) -> str:
    """Send the Repair's report as the owner would; the body that went."""
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": "PA-482913"})
    await flow.async_step_send_report()
    result = await flow.async_step_send_report({})
    assert result["step_id"] == "report_sent"
    return aioclient_mock.mock_calls[-1][2].decode("utf-8")


@pytest.mark.parametrize(
    ("outcome", "step"),
    [
        ("launched", "network bootstrap: launched"),
        ("serving", "network bootstrap: the recovery helper was already serving"),
    ],
)
async def test_recovery_that_never_answers_after_the_bootstrap_is_named(
    outcome: str,
    step: str,
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PA-631738: the bootstrap reported a launch; no build ever answered ready."""
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)
    monkeypatch.setattr(
        local_adb_bootstrap, "async_bootstrap", AsyncMock(return_value=outcome)
    )

    async def recovery_never_ready(event: dict[str, Any]) -> None:
        if event["op"] == "adb.ready":
            await connected.reply(event, "applied", result=NOT_READY)
            return
        assert event["op"] == "adb.prepare"
        if event["args"]:
            # An app without leases: the plain prepare follows.
            await connected.reply(event, "refused", code="invalid_value")
            return
        await connected.reply(
            event,
            "applied",
            result={
                "path": f"/data/user/0/{PACKAGE_ID}/cache/adb-recovery/helper-{SHA}",
                "sha256": SHA,
                "build_id": BUILD,
            },
        )

    result = await _confirm_with_session(flow, connected, recovery_never_ready, [])
    assert result["type"] == "form"
    body = await _sent_report(hass, flow, aioclient_mock)
    note = (
        f"adb.ready: ready false, build none; {step}; "
        "recovery readiness: not ready after "
        "the network bootstrap (ready false, build none); "
        "InstallAdbError target_unreachable"
    )
    assert f"events[0].local_route: {note}" in body
    assert f"device_setup.newest_attempt.local_route: {note}" in body
    await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_a_recovery_helper_that_exits_at_once_is_not_reported_launched(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PA-689533: ``--adb-recovery`` refused and exited, yet the report said launched.

    The real bootstrap runs against a stand-in network ADB device whose shell
    answers the bootstrap script as a panel does when the helper exits 1.
    """
    import re

    from .install_adb_fakes import _identity_root_output, _single_output

    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    readiness_polls = 0
    bootstraps: list[str] = []

    class Device:
        async def streaming_shell(self, command: str, **_kwargs: object) -> object:
            nonce = re.search(r"HAPANELD_\w+_BEGIN:([a-f0-9]{32})", command)[1]
            if "HAPANELD_POSTURE_BEGIN" in command:
                yield _identity_root_output(nonce, uid="0", su_lines=["absent"])
            else:
                assert "HAPANELD_BOOTSTRAP_BEGIN" in command
                bootstraps.append(command)
                yield _single_output("BOOTSTRAP", nonce, ["refused 1"], 0)

        async def close(self) -> None:
            pass

    monkeypatch.setattr(
        adb_protocol, "_async_connect", AsyncMock(return_value=Device())
    )

    async def recovery_never_ready(event: dict[str, Any]) -> None:
        nonlocal readiness_polls
        if event["op"] == "adb.ready":
            readiness_polls += 1
            await connected.reply(event, "applied", result=NOT_READY)
            return
        assert event["op"] == "adb.prepare"
        if event["args"]:
            # An app without leases: the plain prepare follows.
            await connected.reply(event, "refused", code="invalid_value")
            return
        await connected.reply(
            event,
            "applied",
            result={
                "path": f"/data/user/0/{PACKAGE_ID}/cache/adb-recovery/helper-{SHA}",
                "sha256": SHA,
                "build_id": BUILD,
            },
        )

    result = await _confirm_with_session(flow, connected, recovery_never_ready, [])
    assert result["type"] == "form"
    body = await _sent_report(hass, flow, aioclient_mock)
    note = (
        "adb.ready: ready false, build none; "
        "network bootstrap: the recovery helper exited at once (status 1); "
        "InstallAdbError target_response_invalid"
    )
    assert f"device_setup.newest_attempt.local_route: {note}" in body
    assert "network bootstrap: launched" not in body
    # Network ADB worked: the owner is not sent to check the connection, and
    # is told the helper stopped at once.
    assert result["errors"] == {"base": "panel_recovery_refused"}
    # Nothing was launched, so nothing is polled for or run again.
    assert readiness_polls == 1
    assert len(bootstraps) == 1
    await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_a_bootstrap_network_adb_cannot_reach_is_named(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    aioclient_mock: AiohttpClientMocker,
    network_adb_closed: None,
) -> None:
    """PA-212542: recovery not ready and network ADB closed, so no bootstrap ran.

    The local route returned no target and raised nothing, so before this the
    report named only the network route.
    """
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)
    ops: list[str] = []

    async def recovery_not_ready(event: dict[str, Any]) -> None:
        await connected.reply(event, "applied", result=NOT_READY)

    result = await _confirm_with_session(flow, connected, recovery_not_ready, ops)
    assert result["type"] == "form"
    assert [op for op in ops if op != "snapshot"] == ["adb.ready"]
    body = await _sent_report(hass, flow, aioclient_mock)
    assert "events[0].route: network" in body
    assert (
        "events[0].local_route: adb.ready: ready false, build none; network "
        "bootstrap: not run (network ADB answered adb_unreachable)"
    ) in body
    await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_a_refused_readiness_request_names_its_code(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The app refused ``adb.ready``; the fallback found network ADB closed too."""
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)
    monkeypatch.setattr(
        adb_protocol.AdbDeviceAsync, "connect", AsyncMock(return_value=False)
    )

    async def refuse(event: dict[str, Any]) -> None:
        await connected.reply(event, "refused", code="unknown_command")

    await _confirm_with_session(flow, connected, refuse, [])
    body = await _sent_report(hass, flow, aioclient_mock)
    assert (
        "events[0].local_route: adb.ready: refused unknown_command; "
        "InstallAdbError target_unreachable"
    ) in body
    await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_a_request_the_session_never_answered_names_its_cause(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    aioclient_mock: AiohttpClientMocker,
    network_adb_closed: None,
) -> None:
    """The session closed under the identity shell: the cause's class is kept.

    Nobody was asked to approve it, so the try fell back to network ADB, which
    is closed: the report names both.
    """
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)

    async def close_under_the_shell(event: dict[str, Any]) -> None:
        if event["op"] == "adb.ready":
            await connected.reply(
                event,
                "applied",
                result={"ready": True, "managed": True, "recovery_hold": False},
            )
            return
        assert event["op"] == "adb.shell"
        await connected.client.close()

    await _confirm_with_session(flow, connected, close_under_the_shell, [])
    body = await _sent_report(hass, flow, aioclient_mock)
    assert "events[0].route: network" in body
    assert (
        "events[0].local_route: adb.ready: ready true, build not reported; "
        "adb.shell: no answer (panel_unavailable); "
        "InstallAdbError target_unreachable; caused by HomeAssistantError"
    ) in body
    await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_a_step_that_fails_after_the_route_opened_is_named(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """The route proved the panel; the pass's next shell failed on it."""
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)
    shells: list[str] = []

    async def fail_after_identity(event: dict[str, Any]) -> None:
        if event["op"] == "adb.ready":
            await connected.reply(
                event,
                "applied",
                result={"ready": True, "managed": True, "recovery_hold": False},
            )
            return
        assert event["op"] == "adb.shell"
        command = event["args"]["command"]
        shells.append(command)
        # The route's identity proof is two shells; the pass's own fails.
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

    await _confirm_with_session(flow, connected, fail_after_identity, [])
    assert len(shells) == 3
    body = await _sent_report(hass, flow, aioclient_mock)
    assert "events[0].route: local" in body
    assert (
        "events[0].local_route: after the route opened: adb.shell: failed failed; "
        "InstallAdbError target_unreachable"
    ) in body
    await hass.config_entries.async_unload(panel.entry.entry_id)


def test_a_helper_refusal_reaches_the_note_only_as_a_code() -> None:
    """The transport checks the app's codes; a helper's refusal is its own text.

    Only a value shaped like a code is kept; anything else is ``other``.
    """
    from custom_components.panel_assistant.local_adb import failure_note
    from custom_components.panel_assistant.local_commands import LocalCommandRefused

    for refusal, shown in (("busy", "busy"), ("Not a code: /data/x", "other")):
        err = LocalCommandRefused(refusal)
        err.local_step = "adb.cmd PA_ADMIN: refused"  # type: ignore[attr-defined]
        assert failure_note(err) == (
            f"adb.cmd PA_ADMIN: refused; LocalCommandRefused {shown}"
        )


def _shell_reply(answer: str) -> dict[str, Any]:
    return {
        "stdout_b64": base64.b64encode(answer.encode()).decode(),
        "exit_code": 0,
        "timed_out": False,
        "truncated": False,
    }


async def test_a_pin_the_bootstrap_could_not_use_keeps_its_code(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A network failure before the bootstrap keeps its stable code."""
    from custom_components.panel_assistant import install_network

    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    flow = await _open_setup_repair(hass, panel.entry)
    set_everywhere(
        monkeypatch,
        install_network,
        "async_pin_entry_target",
        AsyncMock(
            side_effect=install_network.InstallNetworkError(
                install_network.InstallNetworkErrorCode.PINNED_TARGET_REMOVED
            )
        ),
    )

    async def recovery_not_ready(event: dict[str, Any]) -> None:
        await connected.reply(event, "applied", result=NOT_READY)

    await _confirm_with_session(flow, connected, recovery_not_ready, [])
    body = await _sent_report(hass, flow, aioclient_mock)
    assert (
        "events[0].local_route: adb.ready: ready false, build none; network "
        "bootstrap: not run (InstallNetworkError pinned_target_removed)"
    ) in body
    await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_an_operation_stopped_by_an_approval_after_the_route_opened_says_so(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
) -> None:
    """The pass's own shell asks for approval and nobody waits for it.

    The try kept for the Repair's report still names the step on the route.
    """
    from custom_components.panel_assistant import device_setup

    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    shells: list[str] = []

    async def approve_identity_then_ask(event: dict[str, Any]) -> None:
        if event["op"] == "adb.ready":
            await connected.reply(
                event,
                "applied",
                result={"ready": True, "managed": True, "recovery_hold": False},
            )
            return
        assert event["op"] == "adb.shell"
        command = event["args"]["command"]
        shells.append(command)
        answer = _shell_answer(command) if len(shells) <= 2 else None
        if answer is None:
            await connected.reply(event, "pending_approval")
            return
        await connected.reply(event, "applied", result=_shell_reply(answer))

    responder = asyncio.create_task(
        _answer_session(connected, approve_identity_then_ask, [])
    )
    try:
        async with asyncio.timeout(20):
            device_setup.async_start(hass, panel.entry)
            await hass.async_block_till_done(wait_background_tasks=True)
    finally:
        responder.cancel()
    assert len(shells) == 3
    tries = device_setup.recent_tries(panel.entry.entry_id)
    assert tries[-1]["reason"].startswith("approval pending on the panel")
    assert tries[-1]["route"] == "local"
    assert tries[-1]["local_route"] == (
        "after the route opened: adb.shell: no answer (approval_pending); "
        "InstallAdbError target_unreachable; caused by HomeAssistantError"
    )
    await hass.config_entries.async_unload(panel.entry.entry_id)


def _prepared_helper(connected: Any) -> Any:
    """Recovery not ready; ``adb.prepare`` offers the bundled helper."""

    async def answer(event: dict[str, Any]) -> None:
        if event["op"] == "adb.ready":
            await connected.reply(event, "applied", result=NOT_READY)
            return
        assert event["op"] == "adb.prepare"
        if event["args"]:
            # An app without leases: the plain prepare follows.
            await connected.reply(event, "refused", code="invalid_value")
            return
        await connected.reply(
            event,
            "applied",
            result={
                "path": f"/data/user/0/{PACKAGE_ID}/cache/adb-recovery/helper-{SHA}",
                "sha256": SHA,
                "build_id": BUILD,
            },
        )

    return answer


async def test_a_rooted_panel_whose_su_refuses_the_adb_shell_finishes_setup(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
) -> None:
    """PA-835314: the panel's app holds root, but su gives the ADB shell none.

    The bootstrap copies nothing without root, so setup goes on over network
    ADB as it does on a rootless panel, and the try says why it ran no
    bootstrap.
    """
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    panel.state.posture = {"su_lines": ["present"], "debuggable": "1"}
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()

    result = await _confirm_with_session(
        flow, connected, _prepared_helper(connected), []
    )
    assert result["type"] == "create_entry"
    # Every su form was asked, then the pass claimed the admin over network ADB.
    assert panel.state.su_asked == 5
    assert (panel.directory / "calls").read_text().splitlines() == [
        f"set-active-admin {PACKAGE_ID}/{PACKAGE_ID}.platform.PanelDeviceAdminReceiver"
    ]
    await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_a_try_after_su_refused_the_adb_shell_says_why_no_bootstrap_ran(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
) -> None:
    """The same panel, where Android then refuses the admin: the try names both."""
    from custom_components.panel_assistant import device_setup

    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    panel.state.posture = {"su_lines": ["present"]}
    panel.state.refused = True
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()

    result = await _confirm_with_session(
        flow, connected, _prepared_helper(connected), []
    )
    assert result["type"] == "form"
    tries = device_setup.recent_tries(panel.entry.entry_id)
    assert tries[-1]["route"] == "network"
    assert tries[-1]["local_route"] == (
        "adb.ready: ready false, build none; network bootstrap: not run (su "
        "proof: no form gave root (su 0: exit 1, su 0 sh -c: exit 1, su root: "
        "exit 1, su root sh -c: exit 1, su -c: exit 1))"
    )
    await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_a_root_posture_nobody_can_classify_is_still_refused_and_named(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """PA-835314: an unexpected uid with no su is not classified.

    Setup still stops, and the report says which reading was unclear.
    """
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    panel.state.posture = {"uid": "1000"}
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()

    result = await _confirm_with_session(
        flow, connected, _prepared_helper(connected), []
    )
    assert result["type"] == "form"
    assert not (panel.directory / "calls").exists()
    body = await _sent_report(hass, flow, aioclient_mock)
    probe = "posture uid 1000, ro.secure 1, ro.debuggable 0, su absent"
    assert (
        "events[0].reason: network ADB: InstallAdbError: root_state_ambiguous "
        f"({probe})"
    ) in body
    assert (
        "events[0].local_route: adb.ready: ready false, build none; network "
        f"bootstrap: failed; InstallAdbError root_state_ambiguous ({probe})"
    ) in body
    await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_su_that_refused_the_adb_shell_is_not_recorded_as_root(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
) -> None:
    """The refusal is not usable root: later polls never relaunch recovery.

    A panel recorded as rooted gets its recovery restarted on a poll, which
    would ask su again every few minutes and be refused every time.
    """
    from custom_components.panel_assistant.const import CONF_DEVICE_SETUP

    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    panel.state.posture = {"su_lines": ["present"], "debuggable": "1"}
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    responder = asyncio.create_task(
        _answer_session(connected, _prepared_helper(connected), [])
    )
    try:
        async with asyncio.timeout(20):
            result = await flow.async_step_confirm_setup({})
            assert result["type"] == "create_entry"
            assert panel.entry.data[CONF_DEVICE_SETUP]["root"] is False
            assert panel.state.su_asked == 5
            coordinator = panel.entry.runtime_data.coordinator
            for _ in range(2):
                panel.state.now += 301
                await coordinator.async_refresh()
            assert panel.state.su_asked == 5
    finally:
        responder.cancel()
        await hass.config_entries.async_unload(panel.entry.entry_id)


async def test_polls_ask_a_refused_su_once_on_a_panel_recorded_as_rooted(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
) -> None:
    """A record from an earlier setup still says root: one refusal is enough.

    The first poll restarts recovery and su refuses the shell; later polls in
    the same panel session leave it alone instead of asking every few minutes.
    """
    from custom_components.panel_assistant.const import (
        CONF_DEVICE_SETUP,
        CONF_DEVICE_SETUP_OWED,
    )

    from .test_device_setup_trigger import RECORDED

    panel.state.posture = {"su_lines": ["present"], "debuggable": "1"}
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    data = {**panel.entry.data, CONF_DEVICE_SETUP: {**RECORDED, "root": True}}
    data.pop(CONF_DEVICE_SETUP_OWED, None)
    hass.config_entries.async_update_entry(panel.entry, data=data)
    prepared = _prepared_helper(connected)

    async def answer(event: dict[str, Any]) -> None:
        if event["op"] != "recovery.observe":
            await prepared(event)
            return
        await connected.reply(
            event,
            "applied",
            result={
                "boot_id": "11111111-1111-4111-8111-111111111111",
                "uptime": panel.state.now,
                "home": f"{PACKAGE_ID}/.DashboardActivity",
            },
        )

    responder = asyncio.create_task(_answer_session(connected, answer, []))
    try:
        async with asyncio.timeout(20):
            coordinator = panel.entry.runtime_data.coordinator
            asked = []
            for _ in range(3):
                panel.state.now += 301
                await coordinator.async_refresh()
                asked.append(panel.state.su_asked)
            assert asked == [5, 5, 5]
    finally:
        responder.cancel()
        await hass.config_entries.async_unload(panel.entry.entry_id)


@pytest.mark.parametrize("su_present", [False, True], ids=["rootless", "su-refused"])
async def test_setup_after_a_su_refusal_finishes_on_the_bootstraps_connection(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    su_present: bool,
) -> None:
    """One admitted network connection, as on a rootless panel."""
    from .test_device_setup_network_fallback import (
        _needs_bootstrap,
        _probe_through_real_provisioning,
    )

    _probe_through_real_provisioning(monkeypatch, panel)
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    if su_present:
        panel.state.posture = {"su_lines": ["present"], "debuggable": "1"}
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()

    result = await _confirm_with_session(
        flow, connected, _needs_bootstrap(connected), []
    )
    await hass.config_entries.async_unload(panel.entry.entry_id)

    assert result["type"] == "create_entry"
    assert panel.state.su_asked == (5 if su_present else 0)
    assert (panel.state.connections, panel.state.closes) == (1, 1)
