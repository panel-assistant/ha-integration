"""Removal asks the panel's session for the home-screen hand-back first.

The panel's address, at the target the removal proved over ADB, is the
fallback only when the session cannot carry the request.
"""

# ruff: noqa: F811  (pytest fixtures shared from test_removal)
from __future__ import annotations

import asyncio
from typing import Any

import pytest
from aiohttp.test_utils import TestServer
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant import removal
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.const import (
    CONF_REST_API_FALLBACK,
    CONF_SESSION_WRITES,
    DOMAIN,
)

from .test_removal import APP_HOME, VENDOR_HOME, FakePanel, _entry, panel  # noqa: F401


async def _session_removal(
    hass: HomeAssistant,
    hass_ws_client: Any,
    user: Any,
    token: str,
    fake: FakePanel,
) -> tuple[Any, Any, asyncio.Task[None]]:
    """A panel removed over its network ADB while its session manages it."""
    from .test_native import _setup
    from .test_transport_commands import _connect

    entry = await _setup(hass, user.id)
    session = await _connect(
        hass, hass_ws_client, token, capabilities=["management"], sync=False
    )
    # The network target is this entry's panel.
    fake.did = entry.unique_id
    removing = asyncio.create_task(removal.async_remove_app(hass, entry))
    return entry, session, removing


async def _hand_back_event(session: Any) -> dict[str, Any]:
    """The session's hand-back request; other session traffic is not this test's."""
    from .test_transport import _receive

    while True:
        try:
            message = await _receive(session.client)
        except TimeoutError:
            pytest.fail("the panel was never asked over its session to hand home back")
        if message.get("type") != "event":
            continue
        event: dict[str, Any] = message["event"]
        if event.get("op") == "hand_back_home":
            return event


async def test_removal_hands_home_back_over_the_panel_session(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    panel: tuple[FakePanel, TestServer],
) -> None:
    """A panel whose session is up is asked over it, never at its address."""
    fake, _server = panel
    _, session, removing = await _session_removal(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        fake,
    )

    event = await _hand_back_event(session)
    assert (event["kind"], event["args"]) == ("manage", {})
    fake.set(home=VENDOR_HOME)
    await session.answer(
        event["command_id"],
        "applied",
        result={
            "ok": True,
            "restored": [],
            "adopted": [],
            "outstanding": [],
            "home_handed_to": VENDOR_HOME.split("/")[0],
        },
    )
    await removing

    assert fake.hand_back_requests == 0
    assert fake.installed == []
    assert fake.read()["home"] == VENDOR_HOME


async def test_removal_hands_home_back_over_http_when_the_session_cannot(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    panel: tuple[FakePanel, TestServer],
) -> None:
    """App 1.0.0 to 1.0.2 refuse the hand-back on the session; HTTP still works."""
    fake, _server = panel
    _, session, removing = await _session_removal(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        fake,
    )

    event = await _hand_back_event(session)
    # Their dispatcher admits the command only from the panel's own pages, and
    # says so with no body.
    await session.answer(event["command_id"], "refused", code="not_commandable")
    await removing

    assert fake.hand_back_requests == 1
    assert fake.installed == []
    assert fake.read()["home"] == VENDOR_HOME


async def test_an_unanswered_session_hand_back_is_not_sent_again(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    panel: tuple[FakePanel, TestServer],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The app may already have handed HOME back; a repeat could not confirm it."""
    from custom_components.panel_assistant import session_carrier

    monkeypatch.setattr(session_carrier, "HAND_BACK_WAIT_SECONDS", 0.2)
    fake, _server = panel
    _, session, removing = await _session_removal(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        fake,
    )

    await _hand_back_event(session)
    with pytest.raises(removal.RemovalError):
        await removing

    assert fake.hand_back_requests == 0
    assert fake.installed == [PACKAGE_ID]
    assert fake.read()["home"] == APP_HOME


async def test_a_session_from_another_panel_is_not_asked_to_hand_home_back(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    panel: tuple[FakePanel, TestServer],
) -> None:
    """Only the panel the removal proved over ADB is asked, at its address."""
    import dataclasses

    from custom_components.panel_assistant.transport_sessions import (
        async_get_sessions,
    )

    from .test_native import _setup
    from .test_transport_commands import _connect

    fake, _server = panel
    entry = await _setup(hass, hass_read_only_user.id)
    await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        capabilities=["management"],
        sync=False,
    )
    sessions = async_get_sessions(hass)
    live = sessions.get(entry.entry_id)
    assert live is not None
    sessions.open(dataclasses.replace(live, did="b" * 64))
    fake.did = entry.unique_id

    await removal.async_remove_app(hass, entry)

    assert fake.hand_back_requests == 1
    assert fake.installed == []


@pytest.mark.parametrize(
    "interruption",
    ["offline", "disconnected", "unanswered", "incomplete", "unsupported"],
)
async def test_paired_removal_waits_in_the_options_flow_and_retries_on_the_session(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    panel: tuple[FakePanel, TestServer],
    monkeypatch: pytest.MonkeyPatch,
    interruption: str,
) -> None:
    from homeassistant.data_entry_flow import FlowResultType

    from custom_components.panel_assistant import session_carrier

    from .test_native import _setup
    from .test_removal import _open_form
    from .test_transport_commands import _connect

    fake, _server = panel
    entry = await _setup(hass, hass_read_only_user.id)
    fake.did = entry.unique_id

    async def connect() -> Any:
        return await _connect(
            hass,
            hass_ws_client,
            hass_read_only_access_token,
            capabilities=["management", "rest_api_optional"],
            sync=False,
            rest_api_fallback=1,
        )

    live = await connect()
    if interruption == "offline":
        await live.client.close()
        await hass.async_block_till_done()
    if interruption == "unanswered":
        monkeypatch.setattr(session_carrier, "HAND_BACK_WAIT_SECONDS", 0.2)

    form = await _open_form(hass, entry)
    flow_id = form["flow_id"]
    removing = asyncio.create_task(
        hass.config_entries.options.async_configure(flow_id, {})
    )
    if interruption != "offline":
        event = await _hand_back_event(live)
        # HOME may already have moved even though the brightness hand-back
        # acknowledgement was never received.
        fake.set(home=VENDOR_HOME)
        if interruption == "disconnected":
            await live.client.close()
        elif interruption == "unsupported":
            await live.answer(event["command_id"], "refused", code="not_commandable")
        elif interruption == "incomplete":
            await live.answer(
                event["command_id"],
                "applied",
                result={"ok": True, "home_handed_to": VENDOR_HOME.split("/")[0]},
            )

    result = await removing
    assert result["errors"] == {"base": "removal_session_required"}
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "remove_app"
    assert hass.config_entries.async_get_entry(entry.entry_id) is entry
    assert fake.hand_back_requests == 0
    assert fake.installed == [PACKAGE_ID]
    assert fake.read()["events"] == []
    assert fake.read()["home"] == (
        APP_HOME if interruption == "offline" else VENDOR_HOME
    )

    if interruption in ("offline", "disconnected"):
        live = await connect()
    else:
        await live.nothing_sent()
    retry = asyncio.create_task(
        hass.config_entries.options.async_configure(flow_id, {})
    )
    event = await _hand_back_event(live)
    fake.set(home=VENDOR_HOME)
    await live.answer(
        event["command_id"],
        "applied",
        result={
            "ok": True,
            "restored": [],
            "adopted": [],
            "outstanding": [],
            "vendor_brightness": "restored",
            "home_handed_to": VENDOR_HOME.split("/")[0],
        },
    )
    result = await retry
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "removed_entry_deleted"
    assert hass.config_entries.async_get_entry(entry.entry_id) is None
    assert fake.hand_back_requests == 0
    assert fake.installed == []
    assert fake.read()["home"] == VENDOR_HOME


@pytest.mark.parametrize("marker", [CONF_REST_API_FALLBACK, CONF_SESSION_WRITES])
async def test_offline_paired_removal_in_repairs_preserves_the_request(
    hass: HomeAssistant,
    hass_client: Any,
    panel: tuple[FakePanel, TestServer],
    marker: str,
) -> None:
    from homeassistant.helpers import issue_registry as ir
    from homeassistant.setup import async_setup_component

    from custom_components.panel_assistant.issue_ids import removal_issue_id
    from custom_components.panel_assistant.repairs_removal import async_request_removal

    from .test_removal import _choose_removal, _shown

    assert await async_setup_component(hass, DOMAIN, {})
    fake, server = panel
    entry = _entry(hass, server)
    marker_value = True if marker == CONF_SESSION_WRITES else {"did": entry.unique_id}
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, marker: marker_value}
    )
    await async_request_removal(hass, entry)
    admin = await hass_client()
    issue_id = removal_issue_id(entry.entry_id)
    response = await admin.post(
        "/api/repairs/issues/fix",
        json={"handler": DOMAIN, "issue_id": issue_id},
    )
    form = await _choose_removal(admin, await response.json())
    response = await admin.post(f"/api/repairs/issues/fix/{form['flow_id']}", json={})
    assert response.status == 200
    result = await response.json()

    assert result["step_id"] == "confirm"
    assert result["errors"] == {"base": "removal_session_required"}
    shown = await _shown(hass, "issues.remove_from_panel.fix_flow.error", result)
    assert "reconnect" in shown.lower()
    assert "try again" in shown.lower()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    assert hass.config_entries.async_get_entry(entry.entry_id) is entry
    assert fake.hand_back_requests == 0
    assert fake.installed == [PACKAGE_ID]
    assert fake.read()["home"] == APP_HOME
    assert fake.read()["events"] == []


@pytest.mark.parametrize("same_panel", [True, False], ids=["original", "replacement"])
async def test_offline_paired_removal_checks_the_saved_target_after_uninstall(
    hass: HomeAssistant, panel: tuple[FakePanel, TestServer], same_panel: bool
) -> None:
    """An interrupted cleanup can finish only after proving the same panel's absence."""
    from .test_removal import _remove

    fake, server = panel
    fake.set(installed=[], home=VENDOR_HOME)
    entry = _entry(hass, server)
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            CONF_SESSION_WRITES: True,
            removal.CONF_REMOVAL_TARGET: {
                "did": entry.unique_id,
                "serial": fake.serial if same_panel else "ORIGINAL-PANEL",
                "model": "px30_evb",
                "primary_abi": "arm64-v8a",
                "android_sdk": 27,
            },
        },
    )

    result = await _remove(hass, entry)
    await hass.async_block_till_done()

    if same_panel:
        assert result["reason"] == "removed_entry_deleted"
        assert hass.config_entries.async_get_entry(entry.entry_id) is None
    else:
        assert result["errors"] == {"base": "removal_panel_changed"}
        assert hass.config_entries.async_get_entry(entry.entry_id) is entry
    assert fake.hand_back_requests == 0
    assert fake.read()["events"] == []


@pytest.mark.parametrize("outcome", ["applied", "failed"])
async def test_removal_first_gives_back_the_timeout_and_volumes_the_app_replaced(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    panel: tuple[FakePanel, TestServer],
    outcome: str,
) -> None:
    """Only settings that are on are turned off, and a failure keeps nothing."""
    from .test_native import _report, _setup
    from .test_transport import _send
    from .test_transport_commands import _connect

    fake, _server = panel
    entry = await _setup(hass, hass_read_only_user.id)
    session = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        capabilities=["state", "events", "commands", "management"],
    )
    fake.did = entry.unique_id
    reported = {"prevent_idle_dim": True, "silence_boot_chime": outcome == "applied"}
    observations = [
        {"channel": channel, "state": "known", "value": value}
        for channel, value in reported.items()
    ]
    answer = await _send(session.client, _report(session.token, "delta", observations))
    assert answer["success"], answer

    removing = asyncio.create_task(removal.async_remove_app(hass, entry))
    event = await _hand_back_event(session)
    fake.set(home=VENDOR_HOME)
    await session.answer(
        event["command_id"],
        "applied",
        result={
            "ok": True,
            "restored": [],
            "adopted": [],
            "outstanding": [],
            "home_handed_to": VENDOR_HOME.split("/")[0],
        },
    )
    asked = []

    async def _answer_commands() -> None:
        code = {} if outcome == "applied" else {"code": "hardware_unavailable"}
        while True:
            command = await session.command()
            asked.append((command["channel"], command["value"], fake.installed))
            await session.answer(command["command_id"], outcome, **code)

    answering = asyncio.create_task(_answer_commands())
    try:
        async with asyncio.timeout(10):
            await removing
    finally:
        answering.cancel()

    # Asked while the app was still installed, or nothing could do it.
    assert asked == [
        (channel, False, [PACKAGE_ID]) for channel, value in reported.items() if value
    ] + [("screen", {"on": True}, [PACKAGE_ID])]
    assert fake.installed == []


@pytest.mark.parametrize(
    "chosen",
    [["always_on", "swipe_reveal"], ["always_on"]],
    ids=["changed_back_before_removal", "left_always_on"],
)
async def test_removal_gives_back_the_screen_edge_the_navigation_bar_reserved(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    panel: tuple[FakePanel, TestServer],
    chosen: list[str],
) -> None:
    """No black strip is left along the bottom once the app is gone.

    Always on reserves the strip in Android's own display settings, which only
    the app's next bar mode, or a shell, gives back.
    """
    from homeassistant.data_entry_flow import FlowResultType

    from .test_native import _native_entries, _report, _setup
    from .test_removal import _remove
    from .test_transport import DID
    from .test_transport_commands import _connect, _result

    fake, _server = panel
    entry = await _setup(hass, hass_read_only_user.id)
    session = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        capabilities=["state", "events", "commands", "management"],
    )
    fake.did = entry.unique_id

    async def _app() -> None:
        """The app on a rooted Android 8.1 panel: applies, reports, answers."""
        while True:
            message = await session.client.receive_json()
            event = message.get("event", {})
            kind, fields = event.get("kind"), {}
            if kind == "manage" and event["op"] == "hand_back_home":
                fake.set(home=VENDOR_HOME)
                fields["result"] = {
                    "ok": True,
                    "restored": [],
                    "adopted": [],
                    "outstanding": [],
                    "home_handed_to": VENDOR_HOME.split("/")[0],
                }
            elif kind == "command":
                if event["channel"] == "navbar":
                    mode = event["value"]
                    height = 56 if mode == "always_on" else 0
                    await fake.shell(None, f"wm overscan 0,0,0,{height}")
                    known = {"channel": "navbar", "state": "known", "value": mode}
                    await session.client.send_json_auto_id(
                        _report(session.token, "delta", [known])
                    )
            else:
                continue
            await session.client.send_json_auto_id(
                _result(session.token, event["command_id"], "applied", **fields)
            )

    def reserved() -> str:
        return (fake.state_path / "overscan").read_text().strip()

    navbar = _native_entries(hass, entry.entry_id)[f"{DID}_navbar"].entity_id
    app = asyncio.create_task(_app())
    try:
        async with asyncio.timeout(20):
            for option in chosen:
                await hass.services.async_call(
                    "select",
                    "select_option",
                    {"entity_id": navbar, "option": option},
                    blocking=True,
                )
                await hass.async_block_till_done()
                state = hass.states.get(navbar)
                assert state is not None
                assert state.state == option
                if option == "always_on":
                    assert reserved() == "0,0,0,56"
            result = await _remove(hass, entry)
            await hass.async_block_till_done()
    finally:
        app.cancel()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "removed_entry_deleted"
    assert fake.installed == []
    assert fake.read()["home"] == VENDOR_HOME
    left = fake.state_path / "overscan"
    assert not left.exists() or reserved() == "0,0,0,0", (
        "removal reported success, but the panel's bottom edge is still reserved"
    )
