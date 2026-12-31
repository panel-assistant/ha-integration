"""Finish setting up, replayed against the ways real panels have failed it.

Each case scripts one panel's answers and goes through a real caller: the
Repair's Submit, or the pass an install or update starts. What matters is what
the owner is left with: what is still owed, one Repair or none, a try that
names the step, and a later try that finishes once the panel can.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from adb_shell.exceptions import (
    AdbConnectionError,
    AdbTimeoutError,
    TcpTimeoutException,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant import (
    adb_protocol,
    device_setup,
    local_adb,
    provisioning,
    transport_sessions,
)
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.client import (
    HaPaneldClient,
    NoAnswerError,
    parse_health_response,
)
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP_LAST_TRY,
    CONF_DEVICE_SETUP_OWED,
    DOMAIN,
)
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.panel_operations import (
    claim_panel_operation,
    release_panel_operation,
)
from custom_components.panel_assistant.repairs_failure import (
    async_record_update_failure,
)
from custom_components.panel_assistant.transport_sessions import async_get_sessions

from .install_adb_fakes import _single_output
from .patch_bindings import set_everywhere
from .test_deferred_admin import DID, PACKAGE, panel  # noqa: F401
from .test_device_setup_network_fallback import (
    _answer_session,
    _local_session_panel,
    _open_setup_repair,
)
from .test_device_setup_repair import _open_repair, _prepare_repair
from .test_device_setup_trigger import (
    SESSION_HEALTH,
    _issue,
    _owed,
    _prepare,
    _set_up,
    _shell_answer,
    sent,  # noqa: F401
)
from .test_management import MANAGED, STATUS_BODY, _connect
from .test_transport import WsClientFactory, _receive

SHA = "a" * 64
BUILD = "b" * 64
TRIES = device_setup.SETUP_ATTEMPTS


@pytest.fixture(autouse=True)
def no_wait_between_tries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(device_setup, "SETUP_RETRY_SECONDS", 0)


@pytest.fixture
def helper(panel: Any, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    """A rooted panel whose recovery helper answers as the test says.

    ``bootstrap`` is what the script that starts the helper over network ADB
    prints, or ``silent``: it prints ``launched`` and the app then answers no
    readiness question. ``ready`` is whether the app finds a helper serving, and
    ``serves`` whether it does once the script ran; ``su_uid`` is the uid su runs
    as, when it does not refuse; ``network`` is whether network debugging is on.
    """
    state = SimpleNamespace(
        bootstrap="refused 1",
        ready=False,
        serves=False,
        su_uid=None,
        network=True,
        bootstraps=0,
        probes=0,
    )
    panel.state.probe_dials = True
    panel.state.posture = {"uid": "0"}
    device = adb_protocol.AdbDeviceAsync
    android = device.streaming_shell
    probe = provisioning.async_probe_install_target

    async def shell(self: Any, command: str, **kwargs: Any) -> Any:
        started = re.search(r"HAPANELD_BOOTSTRAP_BEGIN:([a-f0-9]{32})", command)
        asked = re.match(r"echo HAPANELD_DELEGATE_BEGIN:([a-f0-9]{32})", command)
        if asked is not None and state.su_uid is not None:
            nonce = asked[1]
            lines = [
                f"HAPANELD_SU_BEGIN:{nonce}",
                f"HAPANELD_SU_UID_BEGIN:{nonce}",
                state.su_uid,
                f"HAPANELD_SU_UID_END:{nonce}:0",
                f"HAPANELD_SU_END:{nonce}",
            ]
            yield _single_output("DELEGATE", nonce, lines, 0)
            return
        if started is None:
            async for chunk in android(self, command, **kwargs):
                yield chunk
            return
        state.bootstraps += 1
        said = "launched" if state.bootstrap == "silent" else state.bootstrap
        yield _single_output("BOOTSTRAP", started[1], [said], 0)

    async def probed(*args: Any, **kwargs: Any) -> Any:
        state.probes += 1
        if state.network:
            return await probe(*args, **kwargs)
        return provisioning.InstallTargetProbe(
            provisioning.InstallTargetState.ADB_UNREACHABLE
        )

    monkeypatch.setattr(device, "streaming_shell", shell)
    set_everywhere(monkeypatch, provisioning, "async_probe_install_target", probed)
    manage = local_adb.async_manage_outcome

    def silent(op: str) -> bool:
        return (
            op == "adb.ready" and state.bootstrap == "silent" and state.bootstraps > 0
        )

    async def ask(
        hass: Any, session: Any, op: str, wait_seconds: float, **kwargs: Any
    ) -> Any:
        # Only the wait nobody will end is cut short.
        wait = 0.05 if silent(op) else wait_seconds
        return await manage(hass, session, op, wait, **kwargs)

    monkeypatch.setattr(local_adb, "async_manage_outcome", ask)

    async def answer(connected: Any, event: dict[str, Any]) -> None:
        """The app's side: its session answers for the helper and its shell."""
        if silent(event["op"]):
            return
        if event["op"] == "adb.ready":
            ready = state.ready or (state.serves and state.bootstraps > 0)
            result: dict[str, Any] = {
                "ready": ready,
                "managed": True,
                "recovery_hold": False,
                "build_id": BUILD if ready else None,
            }
        elif event["op"] == "adb.prepare":
            if event["args"]:
                # An app without leases: the plain prepare follows.
                await connected.reply(event, "refused", code="invalid_value")
                return
            path = f"/data/user/0/{PACKAGE_ID}/cache/adb-recovery/helper-{SHA}"
            result = {"path": path, "sha256": SHA, "build_id": BUILD}
        else:
            assert event["op"] == "adb.shell"
            command = event["args"]["command"]
            if "HAPANELD_ID_BEGIN" in command:
                text = (_shell_answer(command) or "").encode()
            else:
                text = b"".join([chunk async for chunk in android(None, command)])
            result = {
                "stdout_b64": base64.b64encode(text).decode(),
                "exit_code": 0,
                "timed_out": False,
                "truncated": False,
            }
        await connected.reply(event, "applied", result=result)

    state.answer = answer
    return state


@asynccontextmanager
async def _answering(connected: Any, answer: Any) -> AsyncIterator[None]:
    responder = asyncio.create_task(_answer_session(connected, answer, []))
    try:
        async with asyncio.timeout(30):
            yield
    finally:
        responder.cancel()


async def _operation(hass: HomeAssistant, entry: Any) -> None:
    """The pass an update starts, to its end."""
    device_setup.async_request(hass, entry, device_setup.OWED_UPDATE)
    await _pass_ended(hass, entry)


async def _pass_ended(hass: HomeAssistant, entry: Any) -> None:
    run = device_setup._running(hass, entry.entry_id)
    if run is not None:
        async with asyncio.timeout(30):
            await asyncio.wait({run.task})


async def _submit(flow: Any) -> Any:
    async with asyncio.timeout(20):
        return await flow.async_step_confirm_setup({})


def _assert_left_to_owner(hass: HomeAssistant, entry: Any) -> None:
    assert CONF_DEVICE_SETUP_OWED in entry.data
    issue = _issue(hass, entry)
    assert issue is not None and issue.is_fixable


def _assert_finished(hass: HomeAssistant, entry: Any) -> None:
    assert _owed(entry) is None
    assert _issue(hass, entry) is None


HELPER_FAILURES = {
    "refused 1": "network bootstrap: the recovery helper exited at once (status 1)",
    "launched": "recovery readiness: not ready after the network bootstrap",
    "serving": "recovery readiness: not ready after the network bootstrap",
    "silent": "recovery readiness: no answer after the network bootstrap",
}


@pytest.mark.parametrize("caller", ["submit", "operation"])
@pytest.mark.parametrize("bootstrap", HELPER_FAILURES)
async def test_a_helper_that_cannot_serve_does_not_stop_setup(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    helper: Any,
    caplog: pytest.LogCaptureFixture,
    bootstrap: str,
    caller: str,
) -> None:
    """A helper refuses this kernel, or one an earlier build left is in its way.

    Or the app, asked whether the one that started is ready, never answers.

    Root over network debugging works, so the first try finishes on the one
    connection that tried to start the helper, and the log says why.
    """
    helper.bootstrap = bootstrap
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    entry = panel.entry
    async with _answering(connected, lambda event: helper.answer(connected, event)):
        if caller == "submit":
            flow = await _open_setup_repair(hass, entry)
            assert (await _submit(flow))["type"] == "create_entry"
        else:
            # A poll has read the updated app over the session by then.
            await entry.runtime_data.coordinator.async_refresh()
            await _operation(hass, entry)
    _assert_finished(hass, entry)
    assert (panel.directory / "calls").read_text().count("set-active-admin") == 1
    assert entry.data[device_setup.CONF_DEVICE_SETUP]["root"] is True
    assert helper.bootstraps == 1
    assert panel.state.connections == panel.state.closes == 1
    assert HELPER_FAILURES[bootstrap] in caplog.text
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("bootstrap", HELPER_FAILURES)
async def test_a_later_failure_still_reports_what_the_helper_did(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    helper: Any,
    bootstrap: str,
) -> None:
    """Android then refuses the admin: the owner is told that, the report both."""
    helper.bootstrap = bootstrap
    panel.state.refused = True
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    entry = panel.entry
    flow = await _open_setup_repair(hass, entry)
    async with _answering(connected, lambda event: helper.answer(connected, event)):
        assert (await _submit(flow))["errors"] == {"base": "panel_admin_unconfirmed"}
        _assert_left_to_owner(hass, entry)
        attempt = device_setup.recent_tries(entry.entry_id)[-1]
        assert attempt["route"] == "network"
        assert HELPER_FAILURES[bootstrap] in attempt["local_route"]
        assert panel.state.connections == panel.state.closes == 1
        panel.state.refused = False
        assert (await _submit(flow))["type"] == "create_entry"
    _assert_finished(hass, entry)
    await hass.config_entries.async_unload(entry.entry_id)


async def test_root_that_su_gives_on_a_later_try_is_recorded(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    helper: Any,
) -> None:
    """su refused the first Submit; root then worked and the helper refused."""
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    entry = panel.entry
    flow = await _open_setup_repair(hass, entry)
    async with _answering(connected, lambda event: helper.answer(connected, event)):
        panel.state.posture = {"su_lines": ["present"], "debuggable": "1"}
        panel.state.refused = True
        assert (await _submit(flow))["errors"] == {"base": "panel_admin_unconfirmed"}
        assert helper.bootstraps == 0
        helper.su_uid = "0"
        panel.state.refused = False
        assert (await _submit(flow))["type"] == "create_entry"
    assert helper.bootstraps == 1
    assert entry.data[device_setup.CONF_DEVICE_SETUP]["root"] is True
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_helper_that_starts_serving_is_used_and_its_connection_closed(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    helper: Any,
) -> None:
    helper.bootstrap, helper.serves = "launched", True
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    entry = panel.entry
    closed: list[int] = []

    async def answer(event: dict[str, Any]) -> None:
        if event["op"] == "adb.shell":
            closed.append(panel.state.closes)
        await helper.answer(connected, event)

    flow = await _open_setup_repair(hass, entry)
    async with _answering(connected, answer):
        assert (await _submit(flow))["type"] == "create_entry"
    _assert_finished(hass, entry)
    # Closed before the first local command, not at the end.
    assert set(closed) == {1}
    assert panel.state.connections == panel.state.closes == 1
    await hass.config_entries.async_unload(entry.entry_id)


async def test_cancelling_while_the_helper_is_awaited_closes_the_connection(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    helper: Any,
) -> None:
    """The entry unloads, or Home Assistant stops, between the two steps."""
    helper.bootstrap = "launched"
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    entry = panel.entry
    awaited = asyncio.Event()

    async def answer(event: dict[str, Any]) -> None:
        if helper.bootstraps:
            assert panel.state.closes == 0
            awaited.set()
            return
        await helper.answer(connected, event)

    flow = await _open_setup_repair(hass, entry)
    async with _answering(connected, answer):
        submitting = asyncio.create_task(_submit(flow))
        await awaited.wait()
        submitting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await submitting
    assert panel.state.connections == panel.state.closes == 1
    assert not (panel.directory / "calls").exists()
    _assert_left_to_owner(hass, entry)
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("change", ["other_panel", "session_lost", "approval_asked"])
async def test_setup_stops_when_the_panel_is_no_longer_the_one_it_checked(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    helper: Any,
    change: str,
) -> None:
    """The kept connection is no way round the checks: it is closed unused.

    Nor round an approval the panel asks for instead of answering.
    """
    helper.bootstrap = "launched"
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    entry = panel.entry
    if change == "other_panel":
        # What a local route proved before the panel reconnected.
        session = async_get_sessions(hass).get(entry.entry_id)
        assert session is not None
        local_adb.record_identity(
            hass, entry, session, ("OTHER-SERIAL", "Other", "arm64-v8a", 27)
        )
        connected = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, [*MANAGED, "local_adb"]
        )

    async def answer(event: dict[str, Any]) -> None:
        if change == "session_lost" and helper.bootstraps:
            await connected.client.close()
            return
        if change == "approval_asked" and helper.bootstraps:
            await connected.reply(event, "pending_approval")
            return
        await helper.answer(connected, event)

    flow = await _open_setup_repair(hass, entry)
    async with _answering(connected, answer):
        result = await _submit(flow)
    assert result.get("errors") == {
        "base": {
            "other_panel": "panel_identity_changed",
            "session_lost": "panel_connection_unavailable",
            "approval_asked": "panel_approval",
        }[change]
    }
    _assert_left_to_owner(hass, entry)
    assert not (panel.directory / "calls").exists()
    assert panel.state.connections == panel.state.closes == 1
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("web_answers", [True, False], ids=["web", "nothing"])
async def test_an_app_that_goes_silent_on_its_whole_session(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    helper: Any,
    monkeypatch: pytest.MonkeyPatch,
    web_answers: bool,
) -> None:
    """Not even a snapshot is answered once the helper was started.

    The admin is claimed over the root connection. Whether setup is finished is
    still the panel's to say: over its web port, or on a later try.
    """
    helper.bootstrap = "silent"
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    entry = panel.entry
    flow = await _open_setup_repair(hass, entry)
    silent = asyncio.Event()
    health = SESSION_HEALTH.format(vc=1, pending=0)

    async def session() -> None:
        while True:
            event = (await _receive(connected.client)).get("event", {})
            if event.get("kind") != "manage" or silent.is_set():
                continue
            if event["op"] == "snapshot":
                await connected.reply(
                    event, "applied", result={"health": health, "status": STATUS_BODY}
                )
            elif helper.bootstraps:
                silent.set()
                # Only the waits nobody will end are cut short.
                monkeypatch.setattr(transport_sessions, "MANAGE_TIMEOUT", 0.05)
                if not web_answers:
                    monkeypatch.setattr(HaPaneldClient, "async_get_health", _silent)
                # The web port reports the same running app as the session did.
                panel.state.health = parse_health_response(health)
            else:
                await helper.answer(connected, event)

    responder = asyncio.create_task(session())
    try:
        result = await _submit(flow)
    finally:
        responder.cancel()
    assert silent.is_set()
    assert (panel.directory / "calls").read_text().count("set-active-admin") == 1
    assert panel.state.connections == panel.state.closes == 1
    if web_answers:
        assert result["type"] == "create_entry"
        _assert_finished(hass, entry)
    else:
        assert result["errors"] == {"base": "panel_unreachable"}
        _assert_left_to_owner(hass, entry)
    await hass.config_entries.async_unload(entry.entry_id)


async def test_no_helper_and_no_network_debugging_waits_for_a_fixed_app(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    helper: Any,
) -> None:
    """The app cannot offer recovery on this kernel and port 5555 is closed.

    The updated app can, so the next pass needs no network debugging.
    """
    helper.network = False
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    entry = panel.entry
    async with _answering(connected, lambda event: helper.answer(connected, event)):
        await _operation(hass, entry)
        _assert_left_to_owner(hass, entry)
        assert helper.bootstraps == 0
        assert len(device_setup.recent_tries(entry.entry_id)) == TRIES

        probes = helper.probes
        helper.ready = True
        await _operation(hass, entry)
        _assert_finished(hass, entry)
        assert helper.probes == probes
        assert panel.state.connections == 0
    await hass.config_entries.async_unload(entry.entry_id)


#: A Portal turns its screen off through device admin, so it reports that too.
PORTAL = {"admin_active": True, "admin_required": True}


@pytest.mark.parametrize(
    ("complete", "reinstalled", "finishes"),
    [
        ({"admin_active": False, "admin_required": False}, False, True),
        ({"admin_active": False, "admin_required": False}, True, False),
        ({"admin_active": False, "admin_required": True}, False, False),
        (None, False, False),
        (PORTAL, False, True),
        ({**PORTAL, "vendor_setup_required": True}, False, False),
    ],
    ids=[
        "needs-nothing",
        "reinstalled-meanwhile",
        "needs-admin",
        "older-app",
        "portal-unchanged",
        "portal-values-reset",
    ],
)
async def test_a_rootless_panel_without_debugging_after_an_update(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    complete: dict[str, bool] | None,
    reinstalled: bool,
    finishes: bool,
) -> None:
    """A stock tablet or a Meta Portal: no root, network debugging off, setup owed.

    One that reports its setup complete never shows the Repair, although no
    try could reach it. A reinstall recorded while the pass asks for that
    report keeps the setup it owes.
    """
    raised: list[str] = []
    raise_issue = device_setup.async_raise_issue

    def raising(hass: HomeAssistant, entry: Any) -> None:
        raised.append(entry.entry_id)
        raise_issue(hass, entry)

    monkeypatch.setattr(device_setup, "async_raise_issue", raising)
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
    assert await async_setup_component(hass, "repairs", {})
    _prepare(panel, "no_record")
    panel.state.health = replace(panel.state.health, panel_id="alpha")
    entry = panel.entry
    await _set_up(hass, entry)
    connected = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, MANAGED
    )
    status = json.loads(STATUS_BODY)
    if complete is not None:
        status["device_setup"] = {"vendor_setup_required": False, **complete}
    health = SESSION_HEALTH.format(vc=1, pending=0)

    async def respond() -> None:
        while True:
            event = (await _receive(connected.client)).get("event", {})
            if event.get("kind") != "manage":
                continue
            if event["op"] != "snapshot":
                await connected.reply(event, "refused", code="unknown_command")
                continue
            result = {"health": health, "status": json.dumps(status)}
            await connected.reply(event, "applied", result=result)

    responder = asyncio.create_task(respond())
    try:
        coordinator = entry.runtime_data.coordinator
        refresh = coordinator.async_refresh
        await refresh()

        async def final_read() -> None:
            await refresh()
            if reinstalled:
                # The add flow records it without holding the panel.
                device_setup.async_mark_owed(hass, entry, device_setup.OWED_INSTALL)

        monkeypatch.setattr(coordinator, "async_refresh", final_read)
        await _operation(hass, entry)
        assert panel.state.connections == 0
        owner = await hass_ws_client(hass)
        await owner.send_json_auto_id({"type": "repairs/list_issues"})
        issues = (await owner.receive_json())["result"]["issues"]
        listed = device_setup.device_setup_issue_id(entry.entry_id) in {
            issue["issue_id"] for issue in issues
        }
        assert listed is not finishes
        if finishes:
            _assert_finished(hass, entry)
            assert raised == []
        else:
            _assert_left_to_owner(hass, entry)
    finally:
        responder.cancel()
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("debugging", "evidence"),
    [(True, "same"), (False, "same"), (False, "missing"), (False, "other")],
)
async def test_a_panel_told_it_keeps_its_launcher_is_not_asked_again_by_an_update(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    debugging: bool,
    evidence: str,
) -> None:
    """A stock tablet whose Android refused the panel app as its home screen.

    The install's setup finished with that answer and the owner was told that
    nothing is left to do. The app keeps reporting the refused request, and
    nothing else is open. The next update must not ask the owner to finish
    setting up, whether or not network debugging outlived a restart.
    """
    probe = provisioning.async_probe_install_target
    network = SimpleNamespace(on=True)

    async def probed(*args: Any, **kwargs: Any) -> Any:
        if network.on:
            return await probe(*args, **kwargs)
        return provisioning.InstallTargetProbe(
            provisioning.InstallTargetState.ADB_UNREACHABLE
        )

    set_everywhere(monkeypatch, provisioning, "async_probe_install_target", probed)
    assert await async_setup_component(hass, "repairs", {})
    _prepare(panel, "no_record")
    panel.state.health = replace(
        panel.state.health, panel_id="alpha", home_pending=True
    )
    # Android keeps its own launcher whatever the setup asks.
    (panel.directory / "refuse.home").touch()
    entry = panel.entry
    await _set_up(hass, entry)
    connected = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, MANAGED
    )
    status = json.loads(STATUS_BODY)
    status["device_setup"] = {
        "admin_active": False,
        "admin_required": False,
        "vendor_setup_required": False,
    }
    snapshot = {
        "health": SESSION_HEALTH.format(vc=1, pending=1),
        "status": json.dumps(status),
    }

    async def respond() -> None:
        while True:
            event = (await _receive(connected.client)).get("event", {})
            if event.get("kind") != "manage":
                continue
            if event["op"] == "snapshot":
                await connected.reply(event, "applied", result=snapshot)
            else:
                await connected.reply(event, "refused", code="unknown_command")

    responder = asyncio.create_task(respond())
    owner = await hass_ws_client(hass)

    async def repairs() -> dict[str, Any]:
        """The Repairs the owner has not ignored."""
        await owner.send_json_auto_id({"type": "repairs/list_issues"})
        issues = (await owner.receive_json())["result"]["issues"]
        return {issue["issue_id"]: issue for issue in issues if not issue["ignored"]}

    unfinished = device_setup.device_setup_issue_id(entry.entry_id)
    notice = device_setup.home_screen_kept_issue_id(entry.entry_id)
    try:
        await entry.runtime_data.coordinator.async_refresh()
        # The install's own pass, over the debugging its installer turned on.
        device_setup.async_request(hass, entry, device_setup.OWED_INSTALL)
        await _pass_ended(hass, entry)
        _assert_finished(hass, entry)
        shown = await repairs()
        assert unfinished not in shown
        assert shown[notice]["translation_key"] == "home_screen_kept"
        await owner.send_json_auto_id(
            {
                "type": "repairs/ignore_issue",
                "domain": DOMAIN,
                "issue_id": notice,
                "ignore": True,
            }
        )
        assert (await owner.receive_json())["success"]
        record = entry.data[device_setup.CONF_DEVICE_SETUP]
        assert record["home_screen"] == "kept_by_android"

        if evidence != "same":
            data = dict(entry.data)
            if evidence == "missing":
                del data[device_setup.CONF_DEVICE_SETUP]
            else:
                data[device_setup.CONF_DEVICE_SETUP] = {**record, "did": "e" * 64}
            hass.config_entries.async_update_entry(entry, data=data)

        network.on = debugging
        await _operation(hass, entry)
        if evidence != "same":
            assert unfinished in await repairs()
            _assert_left_to_owner(hass, entry)
            return

        # What the owner is asked, and what doing it answers.
        asked = None
        if unfinished in await repairs():
            client = await hass_client()
            url = await _open_repair(client, unfinished)
            async with asyncio.timeout(20):
                asked = await (await client.post(url, json={})).json()
            asked = {"Finish setting up": asked["errors"]}
        assert entry.data[device_setup.CONF_DEVICE_SETUP] == record
        assert asked is None
        assert _owed(entry) is None
        assert notice not in await repairs()
    finally:
        responder.cancel()
        await hass.config_entries.async_unload(entry.entry_id)


class _Asyncio:
    """The asyncio module with some names replaced, for one module only."""

    def __init__(self, module: Any, **replaced: Any) -> None:
        self.__dict__.update(replaced)
        self._module = module

    def __getattr__(self, name: str) -> Any:
        return getattr(self._module, name)


async def _silent(_client: HaPaneldClient) -> Any:
    raise NoAnswerError


@pytest.mark.parametrize("fault", ["silent", "own_setup_unfinished", "other_panel"])
async def test_a_panel_that_is_not_ready_is_left_alone_until_it_is(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> None:
    """Off or restarting, its own first run open, or another app at its address.

    No try opens a connection. One Repair is left; Submit names the cause as
    often as it is pressed, and finishes once the panel is itself again.
    """
    await _prepare_repair(panel)
    entry, ready = panel.entry, panel.state.health
    error, reason = {
        "silent": ("panel_unreachable", "the panel did not answer"),
        "own_setup_unfinished": (
            "panel_setup_incomplete",
            "the panel's own setup is not finished",
        ),
        "other_panel": (
            "panel_identity_changed",
            "the panel reports a different identity",
        ),
    }[fault]
    answers = HaPaneldClient.async_get_health
    if fault == "silent":
        monkeypatch.setattr(HaPaneldClient, "async_get_health", _silent)
    elif fault == "own_setup_unfinished":
        panel.state.health = replace(ready, setup_complete=False)
    else:
        panel.state.health = replace(ready, discovery_id="e" * 64)
    await panel.coordinator.async_refresh()

    await _operation(hass, entry)
    _assert_left_to_owner(hass, entry)
    flow = await _open_setup_repair(hass, entry)
    for _ in range(2):
        assert (await _submit(flow))["errors"] == {"base": error}
        _assert_left_to_owner(hass, entry)
    assert panel.state.connections == 0
    assert {t["reason"] for t in device_setup.recent_tries(entry.entry_id)} == {reason}

    monkeypatch.setattr(HaPaneldClient, "async_get_health", answers)
    panel.state.health = ready
    assert (await _submit(flow))["type"] == "create_entry"
    _assert_finished(hass, entry)


async def test_submit_while_the_updates_own_pass_runs_then_names_the_real_cause(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
) -> None:
    """Submit sends nothing beside a running pass, and is not stuck after it."""
    await _prepare_repair(panel)
    entry = panel.entry
    flow = await _open_setup_repair(hass, entry)
    panel.state.refused = True
    panel.state.pause_at = "connect"
    device_setup.async_request(hass, entry, device_setup.OWED_UPDATE)
    async with asyncio.timeout(5):
        await panel.state.paused.wait()
    assert (await _submit(flow))["errors"] == {"base": "panel_busy"}
    assert panel.state.connections == 1
    _assert_left_to_owner(hass, entry)

    panel.state.pause_at = None
    panel.state.resume.set()
    await _pass_ended(hass, entry)
    assert (await _submit(flow))["errors"] == {"base": "panel_admin_unconfirmed"}
    panel.state.refused = False
    assert (await _submit(flow))["type"] == "create_entry"
    _assert_finished(hass, entry)


async def test_a_pass_that_meets_another_operation_finishes_on_a_later_try(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A poll's helper check holds the panel for a moment: no Repair."""
    await _prepare_repair(panel)
    entry = panel.entry
    turned_away = asyncio.Event()
    let_go = asyncio.Event()
    sleep = asyncio.sleep

    async def between_tries(delay: float) -> None:
        turned_away.set()
        await let_go.wait()
        await sleep(delay)

    monkeypatch.setattr(device_setup, "asyncio", _Asyncio(asyncio, sleep=between_tries))
    assert claim_panel_operation(hass, entry.entry_id)
    device_setup.async_request(hass, entry, device_setup.OWED_UPDATE)
    async with asyncio.timeout(5):
        await turned_away.wait()
    assert [t["reason"] for t in device_setup.recent_tries(entry.entry_id)] == [
        "another operation is changing the panel"
    ]
    assert panel.state.connections == 0
    release_panel_operation(hass, entry.entry_id)
    let_go.set()
    await _pass_ended(hass, entry)
    _assert_finished(hass, entry)
    assert panel.state.connections == 1


@pytest.mark.parametrize("ends", ["last_try", "final_read"])
async def test_an_update_that_ends_as_a_pass_gives_up_gets_its_own_pass(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    ends: str,
) -> None:
    """The update held the panel through every try of the earlier pass.

    It owes its pass from before it was sent, and only starts it at its end.
    """
    await _prepare_repair(panel)
    entry = panel.entry
    refresh = panel.coordinator.async_refresh
    attempt = device_setup.async_attempt
    tries = 0

    def update_ends() -> None:
        release_panel_operation(hass, entry.entry_id)
        device_setup.async_start(hass, entry)

    async def tried(*args: Any, **kwargs: Any) -> Any:
        nonlocal tries
        result = await attempt(*args, **kwargs)
        tries += 1
        if ends == "last_try" and tries == TRIES:
            update_ends()
        return result

    async def final_read() -> None:
        monkeypatch.setattr(panel.coordinator, "async_refresh", refresh)
        if ends == "final_read":
            update_ends()
        await refresh()

    monkeypatch.setattr(device_setup, "async_attempt", tried)
    monkeypatch.setattr(panel.coordinator, "async_refresh", final_read)
    assert claim_panel_operation(hass, entry.entry_id)
    device_setup.async_start(hass, entry)
    device_setup.async_mark_owed(hass, entry, device_setup.OWED_UPDATE)
    await _pass_ended(hass, entry)
    await _pass_ended(hass, entry)
    _assert_finished(hass, entry)
    assert tries == TRIES + 1
    assert panel.state.connections == 1


@pytest.mark.parametrize("reinstalled", [False, True], ids=["alone", "reinstalled"])
async def test_an_update_that_ends_early_in_a_pass_gets_all_its_tries(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    reinstalled: bool,
) -> None:
    """The older pass stops, and the update's own waits for its grant repair.

    An add flow the owner finishes meanwhile asks too, with nothing to wait for.
    """
    await _prepare_repair(panel)
    entry = panel.entry
    attempt = device_setup.async_attempt
    granted = asyncio.Event()
    grants = hass.async_create_task(granted.wait())
    tries = 0

    async def tried(*args: Any, **kwargs: Any) -> Any:
        nonlocal tries
        tries += 1
        if tries == 2:
            device_setup.async_start(hass, entry, after=grants)
            if reinstalled:
                device_setup.async_request(hass, entry, device_setup.OWED_INSTALL)
        return await attempt(*args, **kwargs)

    monkeypatch.setattr(device_setup, "async_attempt", tried)
    # Something else holds the panel through every try.
    assert claim_panel_operation(hass, entry.entry_id)
    device_setup.async_start(hass, entry)
    await _pass_ended(hass, entry)
    assert tries == 2
    granted.set()
    await _pass_ended(hass, entry)
    release_panel_operation(hass, entry.entry_id)
    assert tries == 2 + TRIES
    _assert_left_to_owner(hass, entry)


async def test_a_pass_waits_for_all_the_work_requests_held_for_it(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two requests bring their own wait, and the later one's work ends first."""
    await _prepare_repair(panel)
    entry = panel.entry
    attempt = device_setup.async_attempt
    granted = asyncio.Event()
    grants = hass.async_create_task(granted.wait())
    confirmed = hass.async_create_task(asyncio.sleep(0))
    tries = 0

    async def tried(*args: Any, **kwargs: Any) -> Any:
        nonlocal tries
        tries += 1
        if tries == 1:
            device_setup.async_start(hass, entry, after=grants)
            device_setup.async_start(hass, entry, after=confirmed, retry=True)
            return None
        return await attempt(*args, **kwargs)

    monkeypatch.setattr(device_setup, "async_attempt", tried)
    device_setup.async_start(hass, entry)
    await _pass_ended(hass, entry)
    for _ in range(20):
        await asyncio.sleep(0)
    assert confirmed.done()
    assert tries == 1
    granted.set()
    await _pass_ended(hass, entry)
    assert tries == 2
    _assert_finished(hass, entry)


async def test_an_install_as_a_pass_hands_over_still_waits_for_the_grants(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The install asks right after the final read, before the next pass runs."""
    await _prepare_repair(panel)
    entry = panel.entry
    attempt = device_setup.async_attempt
    refresh = panel.coordinator.async_refresh
    granted = asyncio.Event()
    grants = hass.async_create_task(granted.wait())
    tries = 0

    async def tried(*args: Any, **kwargs: Any) -> Any:
        nonlocal tries
        tries += 1
        return await attempt(*args, **kwargs) if tries > TRIES else None

    async def final_read() -> None:
        monkeypatch.setattr(panel.coordinator, "async_refresh", refresh)
        await refresh()
        device_setup.async_start(hass, entry, after=grants)
        hass.loop.call_soon(
            device_setup.async_request, hass, entry, device_setup.OWED_INSTALL
        )

    monkeypatch.setattr(device_setup, "async_attempt", tried)
    monkeypatch.setattr(panel.coordinator, "async_refresh", final_read)
    device_setup.async_start(hass, entry)
    await _pass_ended(hass, entry)
    for _ in range(20):
        await asyncio.sleep(0)
    before_the_grants = tries
    granted.set()
    await _pass_ended(hass, entry)
    await _pass_ended(hass, entry)
    assert before_the_grants == TRIES
    assert tries == TRIES + 1
    _assert_finished(hass, entry)


async def test_an_update_that_fails_after_try_again_keeps_the_setup(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Try again asks as a pass gives up; then a newer update fails.

    Its Repair owns the setup from there: no try runs under it.
    """
    await _prepare_repair(panel)
    entry = panel.entry
    refresh = panel.coordinator.async_refresh
    tries = 0

    async def turned_away(*_args: Any, **_kwargs: Any) -> None:
        nonlocal tries
        tries += 1

    async def final_read() -> None:
        monkeypatch.setattr(panel.coordinator, "async_refresh", refresh)
        device_setup.async_start(hass, entry, retry=True)
        await async_record_update_failure(
            hass, entry.entry_id, "Alpha", "9.0.0", HomeAssistantError("failed")
        )
        await refresh()

    monkeypatch.setattr(device_setup, "async_attempt", turned_away)
    monkeypatch.setattr(panel.coordinator, "async_refresh", final_read)
    device_setup.async_start(hass, entry)
    await _pass_ended(hass, entry)
    await _pass_ended(hass, entry)
    assert device_setup.update_unconfirmed(hass, entry.entry_id)
    assert tries == TRIES
    assert CONF_DEVICE_SETUP_OWED in entry.data


@pytest.mark.parametrize("pressed", ["during_a_try", "twice"])
async def test_try_again_finishes_the_setup_once_it_confirms_the_update(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    pressed: str,
) -> None:
    """Its request outlives the pass that leaves the setup to the update.

    An update found running after a reload reports its failure without holding
    the panel, so it can fail during a try. Pressed twice, the first Try again
    may find the update unconfirmed before the second one confirms it.
    """
    await _prepare_repair(panel)
    entry = panel.entry
    attempt = device_setup.async_attempt
    tries = 0
    reached = asyncio.Event()

    async def update_fails() -> None:
        await async_record_update_failure(
            hass, entry.entry_id, "Alpha", "9.0.0", HomeAssistantError("failed")
        )

    async def confirm() -> bool:
        await reached.wait()
        device_setup.ir.async_delete_issue(
            hass, "panel_assistant", panel_failure_issue_id(f"update:{entry.entry_id}")
        )
        return True

    def try_again() -> None:
        confirmed = hass.async_create_task(confirm(), eager_start=False)
        device_setup.async_start(hass, entry, after=confirmed, retry=True)

    async def tried(*args: Any, **kwargs: Any) -> Any:
        nonlocal tries
        tries += 1
        record = await attempt(*args, **kwargs)
        if pressed == "during_a_try" and tries == 1:
            await update_fails()
            try_again()
        return record

    monkeypatch.setattr(device_setup, "async_attempt", tried)
    if pressed == "twice":
        await update_fails()
        refused = hass.async_create_task(asyncio.sleep(0, False), eager_start=False)
        device_setup.async_start(hass, entry, after=refused, retry=True)
        try_again()
    else:
        device_setup.async_start(hass, entry)
    await _pass_ended(hass, entry)
    before = tries
    assert _owed(entry) is not None
    assert device_setup.update_unconfirmed(hass, entry.entry_id)
    reached.set()
    await _pass_ended(hass, entry)
    _assert_finished(hass, entry)
    assert tries == before + 1


@pytest.mark.parametrize("held", ["nothing", "grants", "older_check"])
async def test_an_install_does_not_inherit_a_check_that_already_failed(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    held: str,
) -> None:
    """Try again found the update unconfirmed; the update then went, and an
    add flow finished, all before the running pass looked again.

    Work asked for before that check may still run: a grant repair, or an
    older check, whose own answer no longer counts.
    """
    await _prepare_repair(panel)
    entry = panel.entry
    attempt = device_setup.async_attempt
    ended = asyncio.Event()
    tries = 0

    async def earlier() -> bool:
        await ended.wait()
        return held == "grants"

    async def tried(*args: Any, **kwargs: Any) -> Any:
        nonlocal tries
        tries += 1
        if tries > 1:
            return await attempt(*args, **kwargs)
        if held != "nothing":
            device_setup.async_start(
                hass, entry, after=hass.async_create_task(earlier())
            )
        refused = hass.async_create_task(asyncio.sleep(0, False))
        device_setup.async_start(hass, entry, after=refused, retry=True)
        await refused
        device_setup.async_request(hass, entry, device_setup.OWED_INSTALL)
        return None

    monkeypatch.setattr(device_setup, "async_attempt", tried)
    device_setup.async_start(hass, entry)
    await _pass_ended(hass, entry)
    for _ in range(20):
        await asyncio.sleep(0)
    before_it_ended = tries
    ended.set()
    await _pass_ended(hass, entry)
    if held != "nothing":
        assert before_it_ended == 1
    assert tries == 2
    _assert_finished(hass, entry)


async def test_stop_asking_during_the_first_try_leaves_the_panel_alone(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
) -> None:
    """An older Repair still stands as an update's pass connects."""
    await _prepare_repair(panel)
    entry = panel.entry
    panel.state.pause_at = "connect"
    device_setup.async_start(hass, entry)
    async with asyncio.timeout(20):
        await panel.state.paused.wait()
    device_setup.async_stop_asking(hass, entry)
    panel.state.pause_at = None
    panel.state.resume.set()
    await _pass_ended(hass, entry)
    calls = panel.directory / "calls"
    assert not calls.exists() or "set-active-admin" not in calls.read_text()
    _assert_finished(hass, entry)


async def _copied_report(flow: Any) -> str:
    """The Repair's report as the owner copies it."""
    page = await flow.async_step_support_report()
    return str(next(iter(page["data_schema"].schema)).default())


async def test_a_restart_brings_the_repair_back_and_submit_still_works(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
) -> None:
    """The pass failed, Home Assistant restarted: nothing runs by itself.

    The report still says why, from the one try saved as the pass ended.
    """
    _prepare(panel, "no_record")
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    entry = panel.entry
    await _set_up(hass, entry)
    saves: list[int] = []

    async def updated(_: HomeAssistant, changed: Any) -> None:
        if CONF_DEVICE_SETUP_LAST_TRY in changed.data:
            saves.append(len(device_setup.recent_tries(changed.entry_id)))

    entry.add_update_listener(updated)
    panel.state.refused = True
    await _operation(hass, entry)
    _assert_left_to_owner(hass, entry)
    # Saved once, after the last try.
    assert saves == [TRIES]

    await hass.config_entries.async_unload(entry.entry_id)
    # A restart keeps neither the Repair nor what was held in memory.
    device_setup.ir.async_delete_issue(
        hass, "panel_assistant", device_setup.device_setup_issue_id(entry.entry_id)
    )
    device_setup._RECENT_TRIES.clear()
    device_setup._LAST_ATTEMPT.clear()
    sent.clear()
    await _set_up(hass, entry)
    await entry.runtime_data.coordinator.async_refresh()
    assert sent == []
    _assert_left_to_owner(hass, entry)

    flow = await _open_setup_repair(hass, entry)
    report = await _copied_report(flow)
    assert "newest_attempt.trigger: operation" in report
    assert "newest_attempt.step: device admin" in report
    assert "newest_attempt.route: network" in report
    assert "newest_attempt.reason: Android did not confirm device admin" in report
    assert "newest_attempt.admin.readback: " in report

    assert (await _submit(flow))["errors"] == {"base": "panel_admin_unconfirmed"}
    assert entry.data[CONF_DEVICE_SETUP_LAST_TRY]["trigger"] == "repair"
    panel.state.refused = False
    assert (await _submit(flow))["type"] == "create_entry"
    _assert_finished(hass, entry)
    assert CONF_DEVICE_SETUP_LAST_TRY not in entry.data
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_pass_a_restart_interrupts_still_says_why_it_had_not_finished(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Home Assistant stopped while the pass waited for its second try."""
    _prepare(panel, "no_record")
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    entry = panel.entry
    await _set_up(hass, entry)
    panel.state.refused = True
    monkeypatch.setattr(device_setup, "SETUP_RETRY_SECONDS", 60)
    device_setup.async_request(hass, entry, device_setup.OWED_INSTALL)
    async with asyncio.timeout(10):
        while not device_setup.recent_tries(entry.entry_id):  # noqa: ASYNC110
            await asyncio.sleep(0.01)

    await hass.config_entries.async_unload(entry.entry_id)
    device_setup._RECENT_TRIES.clear()
    device_setup._LAST_ATTEMPT.clear()
    await _set_up(hass, entry)
    flow = await _open_setup_repair(hass, entry)
    report = await _copied_report(flow)
    assert "newest_attempt.reason: Android did not confirm device admin" in report
    await hass.config_entries.async_unload(entry.entry_id)


async def test_an_entry_saved_under_a_temporary_id_is_never_sent_a_command(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
) -> None:
    """1.0.5 could save a first install under a ``migration:`` id.

    The panel answers with its own id, so every try stops at the identity and
    says so; it is not told as a panel that did not answer.
    """
    entry = panel.entry
    hass.config_entries.async_update_entry(entry, unique_id="migration:0123456789")
    await _prepare_repair(panel)
    await _operation(hass, entry)
    _assert_left_to_owner(hass, entry)
    assert {t["reason"] for t in device_setup.recent_tries(entry.entry_id)} == {
        "the panel reports a different identity"
    }
    flow = await _open_setup_repair(hass, entry)
    assert (await _submit(flow))["errors"] == {"base": "panel_identity_changed"}
    assert panel.state.connections == 0
    assert panel.state.health.discovery_id == DID


@pytest.mark.parametrize("offered", [True, False], ids=["local-adb", "network-only"])
async def test_a_panel_home_assistant_cannot_reach_back_is_told_as_unreachable(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    helper: Any,
    monkeypatch: pytest.MonkeyPatch,
    offered: bool,
) -> None:
    """The panel reaches Home Assistant from another network, not the reverse.

    Its session keeps it available, but setup has to prove its address first:
    nothing is waiting on the panel's screen.
    """
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    if not offered:
        connected = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, MANAGED
        )
    entry = panel.entry
    flow = await _open_setup_repair(hass, entry)
    monkeypatch.setattr(HaPaneldClient, "async_get_health", _silent)
    async with _answering(connected, lambda event: helper.answer(connected, event)):
        assert (await _submit(flow))["errors"] == {"base": "panel_unreachable"}
    _assert_left_to_owner(hass, entry)
    assert helper.probes == panel.state.connections == 0
    assert "NoAnswerError" in device_setup.recent_tries(entry.entry_id)[-1]["reason"]
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("lost", "error"),
    [
        (TcpTimeoutException("silent"), "panel_setup_timeout"),
        (AdbTimeoutError("silent"), "panel_setup_timeout"),
        (AdbConnectionError("closed"), "panel_connection_unavailable"),
    ],
    ids=["silent-socket", "silent-stream", "closed"],
)
async def test_a_connection_lost_during_the_admin_claim_is_told_as_one(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    lost: Exception,
    error: str,
) -> None:
    """Android stopped answering mid-command; the next Submit finishes."""
    await _prepare_repair(panel)
    entry = panel.entry
    flow = await _open_setup_repair(hass, entry)
    device = adb_protocol.AdbDeviceAsync
    android = device.streaming_shell

    async def shell(self: Any, command: str, **kwargs: Any) -> Any:
        if "HAPANELD_ADMIN_BEGIN" in command:
            raise lost
        async for chunk in android(self, command, **kwargs):
            yield chunk

    monkeypatch.setattr(device, "streaming_shell", shell)
    assert (await _submit(flow))["errors"] == {"base": error}
    _assert_left_to_owner(hass, entry)
    assert panel.state.connections == panel.state.closes == 1

    monkeypatch.setattr(device, "streaming_shell", android)
    assert (await _submit(flow))["type"] == "create_entry"
    _assert_finished(hass, entry)


@pytest.mark.parametrize("caller", ["submit", "operation"])
@pytest.mark.parametrize("su", ["debuggable", "keeps-shell-uid", "refuses"])
async def test_a_panel_whose_adb_shell_gets_no_root_finishes_on_the_shell(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    helper: Any,
    su: str,
    caller: str,
) -> None:
    """An NSPanel Pro whose app is root while the ADB shell is not."""
    panel.state.posture = {
        "su_lines": ["absent" if su == "debuggable" else "present"],
        "debuggable": "1",
    }
    if su == "keeps-shell-uid":
        helper.su_uid = "2000"
    connected = await _local_session_panel(
        hass, hass_ws_client, hass_read_only_access_token, panel
    )
    entry = panel.entry
    async with _answering(connected, lambda event: helper.answer(connected, event)):
        if caller == "submit":
            flow = await _open_setup_repair(hass, entry)
            assert (await _submit(flow))["type"] == "create_entry"
        else:
            await _operation(hass, entry)
        _assert_finished(hass, entry)
        assert helper.bootstraps == 0
        assert entry.data[device_setup.CONF_DEVICE_SETUP]["root"] is False
    await hass.config_entries.async_unload(entry.entry_id)
