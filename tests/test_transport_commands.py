"""Native commands: what a session is granted, and the command path."""

import asyncio
import logging
import re
from collections.abc import Awaitable
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.const import CONF_ADDRESS, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.icon import async_get_icons
from homeassistant.helpers.translation import async_get_translations
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import transport_sessions
from custom_components.panel_assistant.client import PanelInstallStatus
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.panel_assistant.panel_operations import (
    claim_panel_operation,
    release_panel_operation,
)
from custom_components.panel_assistant.update_coordinator import PanelUpdateSnapshot
from custom_components.panel_assistant.update_progress import UpdateProgress

from . import test_native
from .test_native import (
    DESCRIPTORS,
    _native_entries,
    _observations,
    _report,
    _setup,
    panel_patches,
)
from .test_transport import DID, WsClientFactory, _receive, _send
from .test_transport_contract import CHANNEL_DESCRIPTORS

ALL_CAPABILITIES = ["state", "events", "commands", "approval"]
_COMMAND_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _hello(
    capabilities: list[str] | None = None,
    channels: list[dict[str, Any]] = DESCRIPTORS,
) -> dict[str, Any]:
    return {
        "type": "panel_assistant/hello",
        "protocol": {"min": 5, "max": 5},
        "did": DID,
        # The version health reports, which a test may change.
        "app": {"version": test_native.HEALTH.version, "version_code": 790},
        "contract_digest": "c" * 64,
        "capabilities": ALL_CAPABILITIES if capabilities is None else capabilities,
        "channels": channels,
    }


def _result(token: str, command_id: str, outcome: str, **fields: Any) -> dict[str, Any]:
    return {
        "type": "panel_assistant/command_result",
        "session": token,
        "command_id": command_id,
        "outcome": outcome,
        **fields,
    }


class Panel:
    """One signed-in panel connection with an open session."""

    def __init__(
        self, client: Any, hello: dict[str, Any], receive_timeout: float | None = 5
    ) -> None:
        self.client = client
        self.subscription = hello["id"]
        self.result = hello["result"]
        self.token: str = hello["result"]["session"]
        self.receive_timeout = receive_timeout

    async def sync(self, hass: HomeAssistant) -> None:
        for sync, observations in (
            ("full_begin", []),
            ("full_end", _observations()),
        ):
            response = await _send(
                self.client,
                _report(self.token, sync, observations),
                self.receive_timeout,
            )
            assert response["success"], response
        await hass.async_block_till_done()

    async def command(self) -> dict[str, Any]:
        """Receive the next message, which must be a command event."""
        message = await _receive(self.client, self.receive_timeout)
        assert message["type"] == "event", message
        assert message["id"] == self.subscription
        event: dict[str, Any] = message["event"]
        assert event["kind"] == "command", event
        return event

    async def answer(self, command_id: str, outcome: str, **fields: Any) -> Any:
        return await _send(
            self.client,
            _result(self.token, command_id, outcome, **fields),
            self.receive_timeout,
        )

    async def next_after_request(self) -> dict[str, Any]:
        """Send a request and return the first message that follows.

        Anything already queued, such as a session end, arrives before the
        request's own result, so a missing message fails as an assertion.
        """
        await self.client.send_json_auto_id(_report(self.token, "delta", []))
        message: dict[str, Any] = await _receive(self.client, self.receive_timeout)
        return message

    async def nothing_sent(self) -> None:
        """Prove no command is queued: the next message answers a request."""
        response = await _send(
            self.client, _report(self.token, "delta", []), self.receive_timeout
        )
        assert response["type"] == "result", response
        assert response["success"], response


async def _connect(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    token: str,
    capabilities: list[str] | None = None,
    sync: bool = True,
    channels: list[dict[str, Any]] = DESCRIPTORS,
    receive_timeout: float | None = 5,
    **hello_fields: Any,
) -> Panel:
    client = await hass_ws_client(hass, token)
    await client.send_json_auto_id(_hello(capabilities, channels) | hello_fields)
    hello = await _receive(client, receive_timeout)
    assert hello["success"], hello
    panel = Panel(client, hello, receive_timeout)
    if sync:
        await panel.sync(hass)
    return panel


def _entity_id(hass: HomeAssistant, entry: MockConfigEntry, suffix: str) -> str:
    return _native_entries(hass, entry.entry_id)[f"{DID}_{suffix}"].entity_id


def _call(
    hass: HomeAssistant, domain: str, service: str, data: dict[str, Any]
) -> asyncio.Task[Any]:
    # Not tracked by Home Assistant, so waiting for the loop to settle never
    # waits for a service call that is itself waiting for the panel.
    coroutine: Awaitable[Any] = hass.services.async_call(
        domain, service, data, blocking=True
    )
    return asyncio.ensure_future(coroutine)


async def _raised(task: asyncio.Task[Any]) -> HomeAssistantError:
    with pytest.raises(HomeAssistantError) as raised:
        async with asyncio.timeout(5):
            await task
    assert raised.value.translation_domain == DOMAIN
    return raised.value


async def _commands(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, Any]:
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    commands: dict[str, Any] = diagnostics["transport"]["commands"]
    return commands


@pytest.fixture
async def native(hass: HomeAssistant, hass_read_only_user: Any) -> MockConfigEntry:
    """A bound entry."""
    return await _setup(hass, hass_read_only_user.id)


# ---------------------------------------------------------------------------
# What a session is granted.


@pytest.mark.parametrize(
    ("offered", "granted"),
    [
        (None, ["approval", "commands", "events", "state"]),
        (["state", "events"], ["events", "state"]),
        (["state", "commands", "unknown_capability"], ["commands", "state"]),
    ],
)
async def test_hello_grants_what_the_panel_offered(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    offered: list[str] | None,
    granted: list[str],
) -> None:
    """Every implemented capability offered is granted; nothing else is."""
    entry = await _setup(hass, hass_read_only_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, offered, sync=False
    )

    assert panel.result["capabilities"] == granted
    transport_diagnostics = (await async_get_config_entry_diagnostics(hass, entry))[
        "transport"
    ]
    assert transport_diagnostics["capabilities"] == granted


async def test_hello_grants_the_sidebar_relay_but_never_rest_retirement(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    """The relay and an optional REST API are granted; REST closure is not."""
    await _setup(hass, hass_read_only_user.id)

    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        [
            "state",
            "ui_subscribe",
            "ui_bundle",
            "rest_retired",
            "rest_api_optional",
            "embed_proof",
        ],
        sync=False,
    )

    assert panel.result["capabilities"] == [
        "rest_api_optional",
        "state",
        "ui_bundle",
        "ui_subscribe",
    ]
    assert "embed" not in panel.result


# ---------------------------------------------------------------------------
# Entry writes.


async def test_entry_writes_keep_the_session(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A data write, as binding makes, or an address change leaves it open."""
    entry = await _setup(hass, hass_read_only_user.id)
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)

    # A data write, as binding and user removal make, notifies the entry. A
    # changed address is polled from now on by the running client, and that
    # is all it does: the session is not ended for it.
    with panel_patches():
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_ADDRESS: "panel-2.local"}
        )
        await hass.async_block_till_done()
    await panel.nothing_sent()
    assert entry.runtime_data.client.address.host == "panel-2.local"
    assert transport_sessions.async_get_sessions(hass).get(entry.entry_id) is not None
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


# ---------------------------------------------------------------------------
# Round trips.


@pytest.mark.parametrize(
    ("domain", "suffix", "service", "data", "value"),
    [
        ("switch", "relay1", "turn_on", {}, True),
        ("camera", "camera", "turn_on", {}, True),
        ("camera", "camera", "turn_off", {}, False),
        ("switch", "relay1", "turn_off", {}, False),
        ("light", "screen", "turn_on", {}, {"on": True}),
        (
            "light",
            "screen",
            "turn_on",
            {"brightness": 128},
            {"on": True, "brightness": 128},
        ),
        ("light", "screen", "turn_off", {}, {"on": False}),
        (
            "light",
            "led",
            "turn_on",
            {"rgb_color": [1, 2, 3], "effect": "pulse"},
            {"on": True, "color": {"r": 1, "g": 2, "b": 3}, "effect": "pulse"},
        ),
        ("number", "volume", "set_value", {"value": 10}, 10),
        ("number", "volume", "set_value", {"value": 2.5}, 2.5),
        ("select", "cpu_governor", "select_option", {"option": "auto"}, "auto"),
        ("select", "dashboard_theme", "select_option", {"option": "dark"}, "dark"),
        ("number", "dashboard_idle_return", "set_value", {"value": 15}, 15),
        ("number", "screen_off_timeout", "set_value", {"value": 300}, 300),
        ("number", "auto_sleep_touch_delay", "set_value", {"value": 120}, 120),
        ("switch", "dashboard_fullscreen", "turn_off", {}, False),
        ("text", "navigate", "set_value", {"value": "/x"}, "/x"),
        ("button", "reboot", "press", {}, None),
        ("button", "dashboard", "press", {}, None),
        ("button", "back", "press", {}, None),
    ],
)
async def test_each_platform_sends_its_typed_value(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    caplog: pytest.LogCaptureFixture,
    domain: str,
    suffix: str,
    service: str,
    data: dict[str, Any],
    value: Any,
) -> None:
    """The command carries the session, channel and value, and applied returns."""
    # Only a panel without a speaker has a volume number.
    channels = [item for item in DESCRIPTORS if item["channel"] != "media"]
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        channels=channels if domain == "number" else DESCRIPTORS,
    )
    entity_id = _entity_id(hass, native, suffix)

    call = _call(hass, domain, service, {"entity_id": entity_id, **data})
    command = await panel.command()

    assert set(command) == {
        "kind",
        "command_id",
        "session",
        "channel",
        "value",
        "deadline_ms",
    }
    assert command["session"] == panel.token
    assert command["channel"] == ("camera_enabled" if suffix == "camera" else suffix)
    assert command["value"] == value
    assert type(command["value"]) is type(value)
    assert command["deadline_ms"] == 10000
    assert _COMMAND_ID.fullmatch(command["command_id"])
    assert not call.done()
    ack = await panel.answer(command["command_id"], "applied")
    assert ack["success"], ack
    async with asyncio.timeout(5):
        assert await call is None
    commands = await _commands(hass, native)
    assert commands["counts"] == {"applied": 1, "sent": 1}
    assert commands["pending"] == 0
    assert [
        (r["channel"], r["outcome"], r["code"], r["late"]) for r in commands["recent"]
    ] == [("camera_enabled" if suffix == "camera" else suffix, "applied", None, False)]
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


# The microphone mute switch as a panel with a microphone describes it: a
# control shown with the panel's controls, not a configuration setting.
MICROPHONE_MUTE: dict[str, Any] = {
    "channel": "microphone_mute",
    "platform": "switch",
    "translation_key": "microphone_mute",
    "unique_suffix": "microphone_mute",
    "entity_category": None,
    "enabled_default": True,
}


async def test_microphone_mute_is_a_switch_that_mutes_and_follows_the_panel(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """On mutes the panel's microphone; the state is what the panel reports."""
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        channels=[
            *(item for item in DESCRIPTORS if item["channel"] != "microphone_mute"),
            MICROPHONE_MUTE,
        ],
    )
    assert panel.result["channels"]["unknown"] == []
    registered = _native_entries(hass, native.entry_id)[f"{DID}_microphone_mute"]
    assert (registered.domain, registered.entity_category) == ("switch", None)
    entity_id = registered.entity_id

    async def report(muted: bool) -> None:
        observation = {"channel": "microphone_mute", "state": "known", "value": muted}
        response = await _send(
            panel.client, _report(panel.token, "delta", [observation])
        )
        assert response["success"], response
        assert response["result"]["rejected"] == []
        await hass.async_block_till_done()

    await report(False)
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.state == "off"
    assert state.attributes["friendly_name"] == "alpha Microphone mute"
    # The frontend shows a microphone, crossed out while muted.
    icons = await async_get_icons(hass, "entity", {DOMAIN})
    assert icons[DOMAIN]["switch"][registered.translation_key] == {
        "default": "mdi:microphone",
        "state": {"on": "mdi:microphone-off"},
    }

    for service, muted in (("turn_on", True), ("turn_off", False)):
        call = _call(hass, "switch", service, {"entity_id": entity_id})
        command = await panel.command()
        assert command["channel"] == "microphone_mute"
        assert command["value"] is muted
        ack = await panel.answer(command["command_id"], "applied")
        assert ack["success"], ack
        async with asyncio.timeout(5):
            assert await call is None
        await hass.async_block_till_done()
        # Applied is not reported: the switch keeps the prior state until telemetry.
        assert hass.states.get(entity_id).state == ("off" if muted else "on")
        await report(muted)
        assert hass.states.get(entity_id).state == ("on" if muted else "off")


async def test_superseded_returns_and_values_stay_out_of_diagnostics(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A conflated command succeeds; what it carried is never recorded."""
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    call = _call(
        hass,
        "text",
        "set_value",
        {"entity_id": _entity_id(hass, native, "navigate"), "value": "/private-route"},
    )
    command = await panel.command()
    assert (await panel.answer(command["command_id"], "superseded"))["success"]
    async with asyncio.timeout(5):
        await call

    diagnostics = await async_get_config_entry_diagnostics(hass, native)
    assert diagnostics["transport"]["commands"]["counts"] == {
        "sent": 1,
        "superseded": 1,
    }
    rendered = repr(diagnostics)
    assert "/private-route" not in rendered
    assert command["command_id"] not in rendered


@pytest.mark.parametrize(
    ("outcome", "code"),
    [
        ("refused", "approval_denied"),
        ("refused", "refused_hardened"),
        ("refused", "unknown_channel"),
        ("failed", "hardware_unavailable"),
        ("failed", "failed"),
    ],
)
async def test_refused_and_failed_raise_their_code(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    outcome: str,
    code: str,
) -> None:
    """The panel's code is the translation key of the raised error."""
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    call = _call(
        hass, "switch", "turn_on", {"entity_id": _entity_id(hass, native, "relay1")}
    )
    command = await panel.command()
    ack = await panel.answer(
        command["command_id"], outcome, code=code, placeholders={"seconds": "30"}
    )
    assert ack["success"], ack

    error = await _raised(call)
    assert error.translation_key == code
    if code == "refused_hardened":
        strings = await async_get_translations(hass, "en", "exceptions", {DOMAIN})
        assert strings[f"component.{DOMAIN}.exceptions.{code}.message"] == (
            "The panel's Hardened mode does not allow this command. Update the "
            "panel's app to version 1.1 or later, which no longer has this mode"
        )
    commands = await _commands(hass, native)
    assert commands["recent"][-1]["code"] == code
    assert commands["counts"][outcome] == 1


@pytest.mark.parametrize(
    ("channel", "locked", "code", "key"),
    [
        ("reboot", True, "not_commandable", "reboot_screen_locked"),
        ("reload", True, "not_commandable", "not_commandable"),
        ("android_settings", True, "hardware_unavailable", "dashboard_locked"),
        ("launcher", "ON", "hardware_unavailable", "dashboard_locked"),
        ("recents", True, "hardware_unavailable", "dashboard_locked"),
        ("launcher", False, "hardware_unavailable", "hardware_unavailable"),
        ("back", True, "hardware_unavailable", "hardware_unavailable"),
        ("launcher", True, "failed", "failed"),
    ],
)
async def test_a_lock_that_refuses_a_command_is_named(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    channel: str,
    locked: bool | str,
    code: str,
    key: str,
) -> None:
    """A screen lock or dashboard lock is named only where it is the cause."""
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    lock = {"channel": "kiosk_lock", "state": "known", "value": locked}
    assert (await _send(panel.client, _report(panel.token, "delta", [lock])))["success"]
    session = transport_sessions.async_get_sessions(hass).get(native.entry_id)
    call = asyncio.ensure_future(
        transport_sessions.async_send_command(hass, session, channel, None)
    )
    command = await panel.command()
    await panel.answer(command["command_id"], "refused", code=code)

    assert (await _raised(call)).translation_key == key


async def test_approval_then_final_outcome_within_the_wait_returns(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """An interim approval keeps the call waiting for the final outcome."""
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    call = _call(
        hass, "button", "press", {"entity_id": _entity_id(hass, native, "reboot")}
    )
    command = await panel.command()

    assert (await panel.answer(command["command_id"], "pending_approval"))["success"]
    # A repeated interim outcome changes nothing.
    assert (await panel.answer(command["command_id"], "pending_approval"))["success"]
    await asyncio.sleep(0.05)
    assert not call.done()
    assert (await panel.answer(command["command_id"], "applied"))["success"]
    async with asyncio.timeout(5):
        assert await call is None

    commands = await _commands(hass, native)
    assert [r["outcome"] for r in commands["recent"]] == ["pending_approval", "applied"]
    assert commands["counts"] == {
        "applied": 1,
        "ignored": 1,
        "pending_approval": 1,
        "sent": 1,
    }


async def test_approval_that_outlasts_the_wait_raises_and_records_the_late_outcome(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Past the wait the call raises approval_pending; the final is kept as late."""
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    with patch.object(transport_sessions, "COMMAND_TIMEOUT", 0.3):
        call = _call(
            hass, "button", "press", {"entity_id": _entity_id(hass, native, "reboot")}
        )
        command = await panel.command()
        assert (await panel.answer(command["command_id"], "pending_approval"))[
            "success"
        ]
        error = await _raised(call)
    assert error.translation_key == "approval_pending"

    assert (
        await panel.answer(command["command_id"], "refused", code="approval_denied")
    )["success"]
    # Only one final outcome counts, however late.
    assert (await panel.answer(command["command_id"], "applied"))["success"]
    commands = await _commands(hass, native)
    assert [(r["outcome"], r["code"], r["late"]) for r in commands["recent"]] == [
        ("pending_approval", None, False),
        ("refused", "approval_denied", True),
    ]
    assert commands["counts"] == {
        "ignored": 1,
        "late": 1,
        "pending_approval": 1,
        "refused": 1,
        "sent": 1,
        "timed_out": 1,
    }
    assert commands["pending"] == 0


async def test_no_outcome_raises_panel_unavailable(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A panel that never answers leaves the call failing, not hanging."""
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    with patch.object(transport_sessions, "COMMAND_TIMEOUT", 0.2):
        call = _call(
            hass,
            "switch",
            "turn_off",
            {"entity_id": _entity_id(hass, native, "relay1")},
        )
        command = await panel.command()
        error = await _raised(call)
    assert error.translation_key == "panel_unavailable"

    assert (await panel.answer(command["command_id"], "applied"))["success"]
    commands = await _commands(hass, native)
    assert [(r["outcome"], r["late"]) for r in commands["recent"]] == [
        ("applied", True)
    ]


RESTART_APP = next(d for d in CHANNEL_DESCRIPTORS if d["channel"] == "restart_app")


@pytest.mark.parametrize(
    ("domain", "service", "suffix"),
    [("switch", "turn_on", "relay1"), ("button", "press", "restart_app")],
)
async def test_session_end_fails_the_waiting_call_at_once(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    domain: str,
    service: str,
    suffix: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A closed socket fails the command now; it is never sent again."""
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        channels=DESCRIPTORS,
    )
    call = _call(hass, domain, service, {"entity_id": _entity_id(hass, native, suffix)})
    await panel.command()

    await panel.client.close()
    await asyncio.wait({call}, timeout=2)

    assert call.done()
    error = await _raised(call)
    assert error.translation_key == "panel_unavailable"
    commands = await _commands(hass, native)
    assert commands["counts"] == {"sent": 1, "session_ended": 1}
    assert commands["pending"] == 0

    again = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    await again.nothing_sent()
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


# ---------------------------------------------------------------------------
# Nothing is sent unless the session may carry it.


async def test_a_reboot_that_ends_the_session_is_done(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """The panel going down before it answers a reboot is the reboot working."""
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    call = _call(
        hass, "button", "press", {"entity_id": _entity_id(hass, native, "reboot")}
    )
    command = await panel.command()
    assert command["channel"] == "reboot"

    await panel.client.close()
    async with asyncio.timeout(5):
        await call
    commands = await _commands(hass, native)
    assert commands["counts"] == {"sent": 1, "session_ended": 1}


async def test_a_reboot_the_panel_never_answers_still_fails(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A panel that stays connected without answering did not reboot."""
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    with patch.object(transport_sessions, "COMMAND_TIMEOUT", 0.2):
        call = _call(
            hass, "button", "press", {"entity_id": _entity_id(hass, native, "reboot")}
        )
        await panel.command()
        error = await _raised(call)
    assert error.translation_key == "panel_unavailable"


async def test_no_command_before_the_full_sync(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """An unsynced session is not available for commands."""
    panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, sync=False
    )
    entity = hass.data["switch"].get_entity(_entity_id(hass, native, "relay1"))

    with pytest.raises(HomeAssistantError) as raised:
        await entity.async_turn_on()

    assert raised.value.translation_key == "panel_unavailable"
    await panel.nothing_sent()


async def test_no_command_without_a_session(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """With the panel gone the call raises at once."""
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    entity = hass.data["switch"].get_entity(_entity_id(hass, native, "relay1"))
    await panel.client.close()
    await hass.async_block_till_done()

    with pytest.raises(HomeAssistantError) as raised:
        async with asyncio.timeout(2):
            await entity.async_turn_on()

    assert raised.value.translation_key == "panel_unavailable"


async def test_a_session_that_has_ended_carries_no_command(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A session held from before its end is refused, never written to."""
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    ended = transport_sessions.async_get_sessions(hass).get(native.entry_id)
    assert ended is not None
    replacement = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    closed = await _receive(panel.client)
    assert closed["event"] == {"kind": "session_closed", "reason": "superseded"}

    sent = asyncio.ensure_future(
        transport_sessions.async_send_command(hass, ended, "relay1", True)
    )
    await asyncio.wait({sent}, timeout=1)

    # Refused at once, not left waiting for an answer that cannot come.
    assert sent.done()
    error = await _raised(sent)
    assert error.translation_key == "panel_unavailable"
    assert ended.command_counts == {}
    await replacement.nothing_sent()


async def test_no_command_when_commands_are_not_granted(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A native panel that did not offer commands is not commandable."""
    panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, ["state", "events"]
    )

    with pytest.raises(HomeAssistantError) as raised:
        await hass.services.async_call(
            "switch",
            "turn_on",
            {"entity_id": _entity_id(hass, native, "relay1")},
            blocking=True,
        )

    assert raised.value.translation_key == "not_commandable"
    await panel.nothing_sent()
    assert (await _commands(hass, native))["counts"] == {}


# ---------------------------------------------------------------------------
# command_result handling.


async def test_command_result_needs_the_current_session_on_its_connection(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Another connection, or a made-up token, is refused session_unknown."""
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    call = _call(
        hass, "switch", "turn_on", {"entity_id": _entity_id(hass, native, "relay1")}
    )
    command = await panel.command()
    other = await hass_ws_client(hass, hass_read_only_access_token)

    stolen = await _send(other, _result(panel.token, command["command_id"], "applied"))
    invented = await _send(
        panel.client, _result("x" * 32, command["command_id"], "applied")
    )

    assert stolen.get("error", {}).get("code") == "session_unknown", stolen
    assert invented.get("error", {}).get("code") == "session_unknown", invented
    assert not call.done()
    assert (await panel.answer(command["command_id"], "applied"))["success"]
    async with asyncio.timeout(5):
        await call


async def test_unknown_and_repeated_results_are_acknowledged_and_ignored(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Only the first final outcome of a sent command counts."""
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)

    unknown = await panel.answer("never-sent", "refused", code="expired")
    assert unknown["success"], unknown
    call = _call(
        hass, "switch", "turn_on", {"entity_id": _entity_id(hass, native, "relay1")}
    )
    command = await panel.command()
    assert (await panel.answer(command["command_id"], "applied"))["success"]
    async with asyncio.timeout(5):
        await call
    for repeat in (
        {"outcome": "failed", "code": "failed"},
        {"outcome": "applied"},
        {"outcome": "pending_approval"},
    ):
        response = await panel.answer(command["command_id"], **repeat)
        assert response["success"], response

    commands = await _commands(hass, native)
    assert [r["outcome"] for r in commands["recent"]] == ["applied"]
    assert commands["counts"] == {"applied": 1, "ignored": 4, "sent": 1}


@pytest.mark.parametrize(
    "fields",
    [
        {"outcome": "refused"},
        {"outcome": "failed"},
        {"outcome": "applied", "code": "failed"},
        {"outcome": "refused", "code": "busy"},
        {"outcome": "done"},
    ],
)
async def test_malformed_results_are_invalid_format_and_resolve_nothing(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    fields: dict[str, Any],
) -> None:
    """A result without its code, or with the wrong one, is refused."""
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    call = _call(
        hass, "switch", "turn_on", {"entity_id": _entity_id(hass, native, "relay1")}
    )
    command = await panel.command()

    response = await _send(
        panel.client,
        {
            "type": "panel_assistant/command_result",
            "session": panel.token,
            "command_id": command["command_id"],
            **fields,
        },
    )

    assert response.get("error", {}).get("code") == "invalid_format", response
    assert not call.done()
    assert (await panel.answer(command["command_id"], "applied"))["success"]
    async with asyncio.timeout(5):
        await call


async def test_restart_app_requires_opt_in(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """The app restart is registered disabled next to the existing controls."""
    await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        channels=[
            RESTART_APP if d["channel"] == "restart_app" else d for d in DESCRIPTORS
        ],
    )
    entries = _native_entries(hass, native.entry_id)
    button = entries[f"{DID}_restart_app"]
    assert button.disabled_by == "integration"
    assert hass.states.get(button.entity_id) is None
    assert button.device_id == entries[f"{DID}_reload"].device_id


async def test_restart_app_unavailable_during_update(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Both a local install and a recovered Android prompt block restart only."""
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        channels=DESCRIPTORS,
    )
    button = _entity_id(hass, native, "restart_app")
    reload_button = _entity_id(hass, native, "reload")
    session = transport_sessions.async_get_sessions(hass).get(native.entry_id)

    async def blocked() -> None:
        await hass.async_block_till_done()
        assert hass.states.get(button).state == STATE_UNAVAILABLE
        assert hass.states.get(reload_button).state != STATE_UNAVAILABLE
        with pytest.raises(HomeAssistantError) as error:
            async with asyncio.timeout(2):
                await transport_sessions.async_send_command(
                    hass, session, "restart_app", None
                )
        assert error.value.translation_key == "update_busy"
        await panel.nothing_sent()

    assert claim_panel_operation(hass, native.entry_id)
    try:
        await blocked()
    finally:
        release_panel_operation(hass, native.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(button).state != STATE_UNAVAILABLE
    coordinator = native.runtime_data.update_coordinator
    coordinator.async_set_updated_data(
        PanelUpdateSnapshot(
            PanelInstallStatus(True, "APK", awaiting_confirmation=True), None
        )
    )
    await blocked()
    # After a Core restart, a missed status read must not interrupt the
    # observer waiting for the new build to come back.
    ready = asyncio.Event()

    async def wait_for_panel(_hass: HomeAssistant) -> bool:
        await ready.wait()
        return False

    with patch.object(
        UpdateProgress, "async_wait_for_installed_version", side_effect=wait_for_panel
    ):
        coordinator.async_set_updated_data(
            PanelUpdateSnapshot(PanelInstallStatus(True, "ha-paneld"), None)
        )
        coordinator.async_set_updated_data(PanelUpdateSnapshot(None, "unavailable"))
        try:
            await asyncio.sleep(0)
            assert hass.states.get(button).state == STATE_UNAVAILABLE
        finally:
            ready.set()
    await hass.async_block_till_done()
    assert hass.states.get(button).state != STATE_UNAVAILABLE
    call = _call(hass, "button", "press", {"entity_id": button})
    command = await panel.command()
    assert command["channel"] == "restart_app"
    assert command["value"] is None
    await panel.answer(command["command_id"], "applied")
    await call
