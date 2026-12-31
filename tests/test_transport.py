"""Native transport WebSocket command tests."""

import asyncio
import json
from collections.abc import AsyncGenerator, Awaitable, Callable
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import WSMsgType, web
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import load_der_public_key
from freezegun.api import FrozenDateTimeFactory
from homeassistant.auth import EVENT_USER_REMOVED
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import instance_id
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.translation import async_get_translations
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.client import PanelHealth
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import (
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    CONF_REST_API_FALLBACK,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
)
from custom_components.panel_assistant.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.panel_assistant.install_jobs import InstallJobManager
from custom_components.panel_assistant.rest_api_fallback import paired_session_required
from custom_components.panel_assistant.session_loss import SESSION_LOST_GRACE
from custom_components.panel_assistant.status import PanelStatus
from custom_components.panel_assistant.transport_binding import (
    BINDING_REQUEST_TTL,
    DATA_BINDING_REQUESTS,
    MAX_BINDING_REQUESTS,
    async_bind_user,
    async_binding_request,
    async_raise_binding_issue,
    async_record_binding_request,
)
from custom_components.panel_assistant.transport_protocol import (
    _VALUE_VALIDATORS,
    DESCRIPTOR_SCHEMA,
    MAX_CHANNELS,
    ValueRejected,
    _validate_attributes,
)
from custom_components.panel_assistant.transport_sessions import (
    async_get_sessions,
    session_available,
    signal_session_changed,
)
from tests.test_repair_links import assert_repair_links

DID = "d" * 64
OTHER_DID = "e" * 64
DIGEST = "c" * 64
HEALTH = PanelHealth(
    version="0.9.8-rc1",
    panel_id="alpha",
    build="1000",
    config_hash="1a2b3c4d",
    discovery_id=DID,
    installation_identity=True,
    protocol=(5, 5),
    package=PACKAGE_ID,
)
STATUS = PanelStatus(warning_count=0, capability_count=0)

SWITCH = {
    "channel": "relay3",
    "platform": "switch",
    "translation_key": "relay",
    "family": "relay",
    "index": 3,
    "unique_suffix": "relay3",
    "commandable": True,
}
NUMBER = {
    "channel": "volume",
    "platform": "number",
    "translation_key": "volume",
    "unique_suffix": "volume",
    "min": 0,
    "max": 100,
    "step": 1,
}
BUTTON_EVENT = {
    "channel": "button",
    "platform": "event",
    "translation_key": "button",
    "unique_suffix": "button",
    "options": ["keycode_home", "keycode_back"],
}
HELLO: dict[str, Any] = {
    "type": "panel_assistant/hello",
    "protocol": {"min": 5, "max": 5},
    "did": DID,
    "app": {"version": "0.9.8-rc1", "version_code": 790},
    "contract_digest": DIGEST,
    "capabilities": ["state", "events", "commands", "approval"],
    "channels": [SWITCH, NUMBER, BUTTON_EVENT],
}

type WsClientFactory = Callable[..., Awaitable[Any]]


def _hello(**changes: Any) -> dict[str, Any]:
    message = deepcopy(HELLO)
    message.update(changes)
    return message


async def _receive(client: Any, receive_timeout: float | None = 5) -> dict[str, Any]:
    """Wait for a reply; callers may own the deadlock bound for a whole journey."""
    async with asyncio.timeout(receive_timeout):
        message: dict[str, Any] = await client.receive_json()
    return message


# Core 2026.11 revokes a removed user's tokens, which closes its sockets before
# Panel Assistant can answer them; older Core left them open for it to refuse.
CORE_CLOSES_REMOVED_USERS_SOCKETS = hasattr(ActiveConnection, "async_auth_revoked")


async def _assert_closed_by_core(client: Any) -> None:
    message = await client.receive()
    assert message.type is WSMsgType.CLOSE, message
    await client.close()


async def _send(
    client: Any, message: dict[str, Any], receive_timeout: float | None = 5
) -> dict[str, Any]:
    await client.send_json_auto_id(message)
    response: dict[str, Any] = await _receive(client, receive_timeout)
    return response


async def _open(client: Any, **changes: Any) -> str:
    response = await _send(client, _hello(**changes))
    assert response["success"], response
    token: str = response["result"]["session"]
    return token


@pytest.mark.parametrize(
    "pa_version,expected",
    [("1.0.0", False), ("1.0.0-rc1", True), ("unknown", False)],
)
async def test_hello_policy_follows_loaded_version_and_ignores_legacy_entry_option(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    pa_version: str,
    expected: bool,
) -> None:
    """Legacy options cannot widen the hello grant or close an active session."""
    hass.config_entries.async_update_entry(
        entry, options={"prerelease_panel_builds": True}
    )
    await hass.async_block_till_done()
    with patch(
        "custom_components.panel_assistant.update_policy.INTEGRATION_VERSION",
        pa_version,
    ):
        client = await hass_ws_client(hass, hass_read_only_access_token)
        response = await _send(client, _hello())
        assert response["success"]
        assert response["result"]["update_policy"] == {
            "protocolMin": 5,
            "protocolMax": 5,
            "prerelease": expected,
        }
        hass.config_entries.async_update_entry(
            entry, options={"prerelease_panel_builds": False}
        )
        await hass.async_block_till_done()
        reported = await _send(
            client,
            {
                "type": "panel_assistant/report_state",
                "session": response["result"]["session"],
                "sync": "delta",
                "observations": [],
            },
        )
        assert reported["success"], reported


def _registry_digest(hass: HomeAssistant, entry_id: str) -> tuple[list[Any], list[Any]]:
    # Per-entry helpers, not the registries' mappings: newer Core refuses those.
    return (
        sorted(
            (item.platform, item.unique_id, item.entity_id, item.disabled_by)
            for item in er.async_entries_for_config_entry(er.async_get(hass), entry_id)
        ),
        sorted(
            (sorted(item.identifiers), item.config_entry_id)
            for item in dr.async_entries_for_config_entry(dr.async_get(hass), entry_id)
        ),
    )


def _issue(hass: HomeAssistant, entry_id: str) -> ir.IssueEntry | None:
    """Return the binding issue an entry holds."""
    return ir.async_get(hass).async_get_issue(DOMAIN, "panel_user_mismatch_" + entry_id)


def _issue_id(hass: HomeAssistant, entry_id: str) -> str:
    """Return the ID of the binding issue an entry currently holds."""
    issue = _issue(hass, entry_id)
    assert issue is not None
    return issue.issue_id


@pytest.fixture
async def forced_socket_cleanup() -> AsyncGenerator[None]:
    """Core's forced socket cancellation leaves aiohttp heartbeat timers behind."""
    sockets: list[web.WebSocketResponse] = []
    prepare = web.WebSocketResponse.prepare

    async def capture(self: web.WebSocketResponse, request: Any) -> Any:
        sockets.append(self)
        return await prepare(self, request)

    with patch.object(web.WebSocketResponse, "prepare", capture):
        yield
    for socket in sockets:
        socket._cancel_heartbeat()


@pytest.fixture
async def entry(
    hass: HomeAssistant, hass_read_only_user: Any
) -> AsyncGenerator[MockConfigEntry]:
    """Load one panel entry that an administrator bound to the panel account."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        title="alpha",
        data={
            CONF_ADDRESS: "panel.local",
            "installation_identity": True,
            CONF_TRANSPORT_USER_ID: hass_read_only_user.id,
        },
    )
    config_entry.add_to_hass(hass)
    executor = SimpleNamespace(
        async_reconcile_entry=AsyncMock(),
    )
    with (
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
            AsyncMock(return_value=HEALTH),
        ),
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_status",
            AsyncMock(return_value=STATUS),
        ),
        patch(
            "custom_components.panel_assistant.async_resume_loaded_install_jobs",
            AsyncMock(return_value=()),
        ),
        patch(
            "custom_components.panel_assistant.async_get_install_executor",
            AsyncMock(return_value=executor),
        ),
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
        assert config_entry.state is ConfigEntryState.LOADED
        yield config_entry


async def test_non_admin_panel_account_opens_a_session(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """A dedicated non-admin panel account is accepted without admin rights."""
    assert not hass_read_only_user.is_admin
    registry_before = _registry_digest(hass, entry.entry_id)
    # The status sensor, the Panel Assistant version sensor, the update entity,
    # the Remove from this panel button and their device: never an empty digest.
    assert (len(registry_before[0]), len(registry_before[1])) == (4, 1)
    client = await hass_ws_client(hass, hass_read_only_access_token)

    response = await _send(client, _hello(future_field={"ignored": True}))

    assert response["success"], response
    result = response["result"]
    assert result["connection"]["instance_id"] == await instance_id.async_get(hass)
    assert result["connection"]["user_id"] == hass_read_only_user.id
    assert isinstance(result["connection"]["urls"], list)
    # The panel finds its own device from this, without probing the entity registry.
    assert dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, result["entry_id"]), result["entry_id"]
    )
    assert result["protocol"] == 5
    assert result["capabilities"] == ["approval", "commands", "events", "state"]
    assert result["channels"] == {"accepted": 3, "unknown": []}
    assert isinstance(result["session"], str) and result["session"]
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    assert session.user_id == hass_read_only_user.id
    assert entry.data[CONF_TRANSPORT_USER_ID] == hass_read_only_user.id
    # Learned from the panel's health at setup, so it outlives the address.
    assert entry.unique_id == DID
    assert not session_available(hass, entry.entry_id)
    # Native platforms add the panel's channels; nothing set up earlier is lost.
    registry_after = _registry_digest(hass, entry.entry_id)
    assert set(registry_before[0]) < set(registry_after[0])
    assert registry_after[1] == registry_before[1]


@pytest.mark.parametrize("local_only", [False, True])
@pytest.mark.parametrize("local_routes", [False, True])
async def test_session_connection_routes_respect_authenticated_user(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    local_only: bool,
    local_routes: bool,
) -> None:
    """Local-only accounts never receive remote fallback routes in their hello."""
    await hass.auth.async_update_user(hass_read_only_user, local_only=local_only)
    await hass.config.async_update(
        internal_url="http://ha.internal:8123" if local_routes else None,
        external_url="https://ha.example.com",
    )
    hass.config.api = (
        SimpleNamespace(local_ip="192.0.2.50", port=8123, use_ssl=False)
        if local_routes
        else None
    )
    client = await hass_ws_client(hass, hass_read_only_access_token)
    adapter = {
        "name": "eth0",
        "default": True,
        "ipv4": [
            {"address": "192.0.2.50", "network_prefix": 24},
            {"address": "8.8.4.4", "network_prefix": 24},
        ],
        "ipv6": [{"address": "fd00::50", "network_prefix": 64}],
    }
    with (
        patch(
            "custom_components.panel_assistant.ha_url.get_url",
            return_value="https://ha.ui.nabu.casa",
        ),
        patch(
            "custom_components.panel_assistant.ha_url.network.async_get_loaded_adapters",
            return_value=[adapter],
        ),
    ):
        response = await _send(client, _hello())

    assert response["success"], response
    result = response["result"]
    expected = (
        ["http://ha.internal:8123", "http://192.0.2.50:8123"] if local_routes else []
    )
    if not local_only:
        expected.extend(["https://ha.example.com", "https://ha.ui.nabu.casa"])
    assert result["connection"] == {
        "instance_id": await instance_id.async_get(hass),
        "user_id": hass_read_only_user.id,
        "urls": expected,
        "local_urls": [
            "http://ha.internal:8123",
            "http://192.0.2.50:8123",
            "http://[fd00::50]:8123",
        ]
        if local_routes
        else [],
    }
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None and session.user_id == hass_read_only_user.id


async def test_highest_family_index_opens_a_session(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A panel serving the 64th relay, the panel's cap, is described and accepted."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    relay64 = {**SWITCH, "channel": "relay64", "unique_suffix": "relay64", "index": 64}

    response = await _send(client, _hello(channels=[relay64]))

    assert response["success"], response
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    assert session.descriptors["relay64"]["index"] == 64


async def test_connection_close_marks_the_panel_gone(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Home Assistant's subscription teardown on close ends the session."""
    changes: list[bool] = []

    @callback
    def _record() -> None:
        # A callback runs on the event loop at once, so it sees each change.
        changes.append(session_available(hass, entry.entry_id))

    async_dispatcher_connect(hass, signal_session_changed(entry.entry_id), _record)
    client = await hass_ws_client(hass, hass_read_only_access_token)
    token = await _open(client)
    response = await _send(
        client,
        {
            "type": "panel_assistant/report_state",
            "session": token,
            "sync": "full_begin",
            "observations": [],
        },
    )
    assert response["success"]
    response = await _send(
        client,
        {
            "type": "panel_assistant/report_state",
            "session": token,
            "sync": "full_end",
            "observations": [
                {"channel": "relay3", "state": "known", "value": True},
            ],
        },
    )
    assert response["success"]
    assert session_available(hass, entry.entry_id)

    await client.close()
    await hass.async_block_till_done()

    assert async_get_sessions(hass).get(entry.entry_id) is None
    # The panel may be reconnecting: its last synced session is still shown.
    assert session_available(hass, entry.entry_id)
    assert changes == [False, True, True]
    async_fire_time_changed(
        hass, dt_util.utcnow() + SESSION_LOST_GRACE + timedelta(seconds=1)
    )
    await hass.async_block_till_done()
    assert not session_available(hass, entry.entry_id)
    assert changes == [False, True, True, False]
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    transport = diagnostics["transport"]
    assert transport["connected"] is False
    assert transport["closed_at"] is not None
    assert transport["full_sync_complete"] is True
    assert transport["observations"] == 1


async def test_panel_unsubscribe_also_ends_the_session(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Unsubscribing the hello subscription is the same teardown as a close."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json_auto_id(_hello())
    hello = await _receive(client)
    assert hello["success"]

    response = await _send(
        client, {"type": "unsubscribe_events", "subscription": hello["id"]}
    )

    assert response["success"]
    assert async_get_sessions(hass).get(entry.entry_id) is None


async def test_unknown_command_is_refused_by_core(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A command this integration does not register is Core's unknown_command."""
    client = await hass_ws_client(hass, hass_read_only_access_token)

    response = await _send(client, {"type": "panel_assistant/subscribe_commands"})

    assert not response["success"]
    assert response["error"]["code"] == "unknown_command"


def _too_many_channels() -> list[dict[str, Any]]:
    return [
        {
            "channel": f"relay{index}",
            "platform": "switch",
            "translation_key": "relay",
            "unique_suffix": f"relay{index}",
        }
        for index in range(MAX_CHANNELS + 1)
    ]


@pytest.mark.parametrize(
    "message",
    [
        pytest.param({"type": "panel_assistant/hello"}, id="empty_hello"),
        pytest.param(_hello(did="D" * 64), id="uppercase_did"),
        pytest.param(_hello(did="d" * 63), id="short_did"),
        pytest.param(_hello(protocol={"min": 2, "max": 1}), id="inverted_range"),
        pytest.param(_hello(protocol={"min": True, "max": 1}), id="boolean_version"),
        pytest.param(
            _hello(app={"version": "0.9.8-rc1", "version_code": "790"}),
            id="string_version_code",
        ),
        pytest.param(
            _hello(app={"version": "not a version", "version_code": 790}),
            id="bad_app_version",
        ),
        pytest.param(_hello(contract_digest="x"), id="bad_digest"),
        pytest.param(_hello(capabilities="state"), id="capabilities_not_list"),
        pytest.param(
            _hello(channels=[{**SWITCH, "channel": "Relay3"}]), id="bad_channel"
        ),
        pytest.param(_hello(channels=[SWITCH, SWITCH]), id="duplicate_channel"),
        pytest.param(_hello(channels=_too_many_channels()), id="too_many_channels"),
        pytest.param(_hello(unsupported="humidity"), id="unsupported_not_list"),
        pytest.param(_hello(unsupported=["Humidity"]), id="unsupported_bad_channel"),
        pytest.param(_hello(unsupported=[3]), id="unsupported_not_string"),
        pytest.param(
            _hello(unsupported=[f"relay{index}" for index in range(1, 130)]),
            id="unsupported_too_many",
        ),
        pytest.param(
            _hello(channels=[{**SWITCH, "platform": "vacuum"}]), id="bad_platform"
        ),
        pytest.param(
            _hello(channels=[{**SWITCH, "index": None}]), id="family_without_index"
        ),
        pytest.param(
            _hello(
                channels=[
                    {
                        **SWITCH,
                        "channel": "relay65",
                        "unique_suffix": "relay65",
                        "index": 65,
                    }
                ]
            ),
            id="family_index_above_cap",
        ),
        pytest.param(
            _hello(channels=[{**NUMBER, "min": 10, "max": 1}]), id="inverted_bounds"
        ),
        pytest.param(
            _hello(
                channels=[
                    {
                        "channel": "navbar",
                        "platform": "select",
                        "translation_key": "navbar",
                        "unique_suffix": "navbar",
                    }
                ]
            ),
            id="select_without_options",
        ),
        pytest.param(
            _hello(channels=[{**SWITCH, "unit": "\x00"}]), id="control_in_unit"
        ),
        pytest.param(_hello(channels=[{**SWITCH, "unit": ""}]), id="empty_unit"),
        pytest.param(
            _hello(channels=[{**SWITCH, "enabled_default": "yes"}]),
            id="string_boolean",
        ),
        pytest.param(_hello(channels=[{**NUMBER, "max": "100"}]), id="string_bound"),
        pytest.param(_hello(channels=[{**NUMBER, "step": 0}]), id="zero_step"),
        pytest.param(
            _hello(channels=[{**BUTTON_EVENT, "options": ["a", "a"]}]),
            id="duplicate_options",
        ),
        pytest.param(
            {
                "type": "panel_assistant/report_state",
                "session": "token",
                "sync": "delta",
                "observations": [{"channel": "relay3", "state": "unknown"}],
            },
            id="unknown_state",
        ),
        pytest.param(
            {
                "type": "panel_assistant/report_state",
                "session": "token",
                "sync": "later",
                "observations": [],
            },
            id="unknown_sync",
        ),
        pytest.param(
            {
                "type": "panel_assistant/report_state",
                "session": "token",
                "sync": "delta",
                "observations": [{"channel": "relay3", "state": "known"}],
            },
            id="known_without_value",
        ),
        pytest.param(
            {
                "type": "panel_assistant/report_state",
                "session": "token",
                "sync": "delta",
                "observations": {"channel": "relay3"},
            },
            id="observations_not_list",
        ),
        pytest.param(
            {
                "type": "panel_assistant/report_state",
                "session": "a b",
                "sync": "delta",
                "observations": [],
            },
            id="bad_session_token",
        ),
        pytest.param(
            {
                "type": "panel_assistant/report_event",
                "session": "token",
                "channel": "button",
                "event_id": -1,
                "event_type": "keycode_home",
            },
            id="negative_event_id",
        ),
    ],
)
async def test_malformed_envelope_is_invalid_format(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    message: dict[str, Any],
) -> None:
    """Every schema failure is refused as invalid_format and stores nothing."""
    client = await hass_ws_client(hass, hass_read_only_access_token)

    response = await _send(client, deepcopy(message))

    assert not response["success"]
    assert response["error"]["code"] == "invalid_format"
    assert async_get_sessions(hass).get(entry.entry_id) is None
    assert _issue(hass, entry.entry_id) is None


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"did": OTHER_DID}, "unknown_panel"),
        ({"did": None}, "panel_identity_unavailable"),
        ({"did": "absent"}, "panel_identity_unavailable"),
        ({"protocol": {"min": 6, "max": 6}}, "protocol_unsupported"),
    ],
)
async def test_hello_refusals(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    changes: dict[str, Any],
    code: str,
) -> None:
    """Refusals carry a closed code and open no session."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    message = _hello(**changes)
    if changes.get("did") == "absent":
        del message["did"]

    response = await _send(client, message)

    assert not response["success"]
    assert response["error"]["code"] == code
    assert async_get_sessions(hass).get(entry.entry_id) is None
    if code == "protocol_unsupported":
        assert response["error"]["translation_placeholders"] == {
            "panel_min": "6",
            "panel_max": "6",
            "integration_min": "5",
            "integration_max": "5",
        }


async def test_integration_loads_and_answers_with_no_panel_entry(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """With no entry the domain loads and hello says unknown_panel, not unknown."""
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()
    client = await hass_ws_client(hass, hass_read_only_access_token)

    response = await _send(client, _hello())

    assert response["error"]["code"] == "unknown_panel"


async def test_entry_with_a_dead_address_still_accepts_its_panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """A panel whose stored address is dead can still open its session.

    The entry used to sit in setup retry until the address answered, and a
    retrying entry is not a session target, so the panel was refused as
    unknown and could never be the thing that repaired the address.
    """
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        title="alpha",
        data={
            CONF_ADDRESS: "panel.local",
            "installation_identity": True,
            CONF_TRANSPORT_USER_ID: hass_read_only_user.id,
        },
        unique_id=DID,
    )
    config_entry.add_to_hass(hass)
    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
        AsyncMock(side_effect=CannotConnectError),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED
    client = await hass_ws_client(hass, hass_read_only_access_token)

    response = await _send(client, _hello())

    assert response["success"], response
    assert async_get_sessions(hass).get(config_entry.entry_id) is not None


async def test_session_token_is_bound_to_its_connection(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A token on another connection, or an invented one, is session_unknown."""
    first = await hass_ws_client(hass, hass_read_only_access_token)
    token = await _open(first)
    second = await hass_ws_client(hass, hass_read_only_access_token)
    report = {
        "type": "panel_assistant/report_state",
        "sync": "delta",
        "observations": [{"channel": "relay3", "state": "known", "value": True}],
    }

    stolen = await _send(second, {**report, "session": token})
    invented = await _send(first, {**report, "session": "invented"})

    assert stolen["error"]["code"] == "session_unknown"
    assert invented["error"]["code"] == "session_unknown"
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None and session.observations == {}


async def test_newer_hello_supersedes_the_old_session(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A half-open old socket is told it was superseded and loses its token."""
    old = await hass_ws_client(hass, hass_read_only_access_token)
    await old.send_json_auto_id(_hello())
    old_hello = await _receive(old)
    old_token = old_hello["result"]["session"]
    new = await hass_ws_client(hass, hass_read_only_access_token)

    new_token = await _open(new)
    closed = await _receive(old)
    refused = await _send(
        old,
        {
            "type": "panel_assistant/report_state",
            "session": old_token,
            "sync": "delta",
            "observations": [],
        },
    )

    assert closed == {
        "id": old_hello["id"],
        "type": "event",
        "event": {"kind": "session_closed", "reason": "superseded"},
    }
    assert refused["error"]["code"] == "session_unknown"
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None and session.token == new_token
    # Closing the superseded socket must not end the new session.
    await old.close()
    await hass.async_block_till_done()
    assert async_get_sessions(hass).get(entry.entry_id) is session


async def test_report_state_validates_each_observation(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Values are typed by the descriptor; failures are listed, not stored."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    token = await _open(client)

    response = await _send(
        client,
        {
            "type": "panel_assistant/report_state",
            "session": token,
            "sync": "delta",
            "observations": [
                {"channel": "relay3", "state": "known", "value": "ON"},
                {"channel": "volume", "state": "known", "value": 101},
                {"channel": "volume", "state": "known", "value": True},
                {"channel": "button", "state": "known", "value": "keycode_home"},
                {"channel": "screen", "state": "known", "value": True},
                {
                    "channel": "relay3",
                    "state": "known",
                    "value": False,
                    "attributes": {"Bad Key": 1},
                },
                {
                    "channel": "volume",
                    "state": "known",
                    "value": 40,
                    "refresh": True,
                    "attributes": {"source": "panel", "extra": None},
                    "unknown_field": "dropped",
                },
            ],
        },
    )

    assert response["success"]
    assert response["result"]["rejected"] == [
        {"channel": "relay3", "code": "invalid_value"},
        {"channel": "volume", "code": "invalid_value"},
        {"channel": "volume", "code": "invalid_value"},
        {"channel": "button", "code": "invalid_value"},
        {"channel": "screen", "code": "unknown_channel"},
        {"channel": "relay3", "code": "invalid_value"},
    ]
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    assert set(session.observations) == {"volume"}
    volume = session.observations["volume"]
    assert (volume.state, volume.value, volume.refresh) == ("known", 40, True)
    assert volume.attributes == {"source": "panel", "extra": None}
    assert session.rejected_observations == 6


async def test_battery_entities_follow_native_full_sync_and_power_changes(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Q8 Pro gets all five entities; batteryless and excluded channels create none."""
    values = {
        "battery_level": 94,
        "battery_status": "full",
        "external_power": True,
        "battery_temperature": 24.6,
        "battery_health": "good",
    }
    excluded_channels = (
        "battery_voltage",
        "battery_current",
        "battery_power",
        "power_source",
    )
    fixture = Path(__file__).parent / "fixtures" / "android_producer_v1.json"
    all_descriptors = json.loads(fixture.read_text(encoding="utf-8"))[
        "channelDescriptors"
    ]
    descriptors = [item for item in all_descriptors if item["channel"] in values]
    assert {item["channel"] for item in descriptors} == set(values)
    assert not any(item["channel"] in excluded_channels for item in all_descriptors)
    registry = er.async_get(hass)

    def entity_id(platform: str, channel: str) -> str:
        result = registry.async_get_entity_id(platform, DOMAIN, f"{DID}_{channel}")
        assert result is not None
        return result

    async def report(
        ws_client: Any,
        token: str,
        sync: str,
        observations: list[dict[str, Any]],
    ) -> None:
        response = await _send(
            ws_client,
            {
                "type": "panel_assistant/report_state",
                "session": token,
                "sync": sync,
                "observations": observations,
            },
        )
        assert response["success"], response
        assert response["result"]["rejected"] == []
        await hass.async_block_till_done()

    # Batteryless panels (Sonoff NSPanel 86, Android 14 desk panel, LineageOS
    # test_battery) state the five channels unsupported and create no entities.
    batteryless_client = await hass_ws_client(hass, hass_read_only_access_token)
    await _open(batteryless_client, unsupported=sorted(values))
    for descriptor in descriptors:
        assert (
            registry.async_get_entity_id(
                descriptor["platform"], DOMAIN, f"{DID}_{descriptor['channel']}"
            )
            is None
        )
    await batteryless_client.close()
    await hass.async_block_till_done()

    # Q8 Pro-like panel describes the five battery channels; excluded channels
    # are refused even if sent.
    excluded_descriptors = [
        {
            "channel": ch,
            "platform": "sensor",
            "translation_key": ch,
            "unique_suffix": ch,
            "entity_category": "diagnostic",
            "enabled_default": True,
        }
        for ch in excluded_channels
    ]
    client = await hass_ws_client(hass, hass_read_only_access_token)
    token = await _open(
        client,
        channels=[*HELLO["channels"], *descriptors, *excluded_descriptors],
        capabilities=[*HELLO["capabilities"], "unknown_state"],
    )
    await report(
        client,
        token,
        "full_begin",
        [
            {"channel": channel, "state": "known", "value": value}
            for channel, value in values.items()
        ],
    )
    await report(client, token, "full_end", [])

    for descriptor in descriptors:
        assert hass.states.get(entity_id(descriptor["platform"], descriptor["channel"]))
    for ch in excluded_channels:
        assert registry.async_get_entity_id("sensor", DOMAIN, f"{DID}_{ch}") is None
    assert hass.states.is_state(entity_id("sensor", "battery_level"), "94")
    assert hass.states.is_state(entity_id("sensor", "battery_status"), "full")
    assert hass.states.is_state(entity_id("binary_sensor", "external_power"), "on")
    assert hass.states.is_state(entity_id("sensor", "battery_temperature"), "24.6")
    assert hass.states.is_state(entity_id("sensor", "battery_health"), "good")

    await report(
        client,
        token,
        "delta",
        [
            {"channel": "external_power", "state": "known", "value": False},
            {
                "channel": "battery_temperature",
                "state": "unknown",
                "reason": "not_readable",
            },
        ],
    )
    assert hass.states.is_state(entity_id("binary_sensor", "external_power"), "off")
    temp = hass.states.get(entity_id("sensor", "battery_temperature"))
    assert temp is not None
    assert temp.state == "unknown"
    assert temp.attributes["unknown_reason"] == "not_readable"


async def test_full_sync_must_begin_before_it_ends(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Availability needs a full sync, and a stray full_end is refused."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    token = await _open(client)

    response = await _send(
        client,
        {
            "type": "panel_assistant/report_state",
            "session": token,
            "sync": "full_end",
            "observations": [],
        },
    )

    assert response["error"]["code"] == "invalid_format"
    assert not session_available(hass, entry.entry_id)


async def test_retried_full_end_is_accepted_with_its_observations(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A panel retrying a full_end whose result it missed does not loop."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    token = await _open(client)
    full_end = {
        "type": "panel_assistant/report_state",
        "session": token,
        "sync": "full_end",
        "observations": [{"channel": "relay3", "state": "known", "value": True}],
    }
    begin = await _send(client, {**full_end, "sync": "full_begin"})
    first = await _send(client, dict(full_end))

    retry = await _send(client, dict(full_end))

    assert begin["success"] and first["success"]
    assert retry["result"] == {"rejected": []}
    assert session_available(hass, entry.entry_id)


async def _synced(client: Any, token: str) -> None:
    for sync in ("full_begin", "full_end"):
        response = await _send(
            client,
            {
                "type": "panel_assistant/report_state",
                "session": token,
                "sync": sync,
                "observations": [],
            },
        )
        assert response["success"], response


async def test_an_event_before_the_full_sync_is_refused_and_not_counted(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A refused early event leaves its ID free for the retry after the sync."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    token = await _open(client)
    event = {
        "type": "panel_assistant/report_event",
        "session": token,
        "channel": "button",
        "event_id": 5,
        "event_type": "keycode_home",
    }

    early = await _send(client, dict(event))
    await _synced(client, token)
    retry = await _send(client, dict(event))

    assert early["error"]["code"] == "invalid_format"
    assert retry["success"]
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    assert (session.events_received, session.last_event_id) == (1, 5)


async def test_report_event_is_deduplicated_per_session(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A retried event is acknowledged again but counted once."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    token = await _open(client)
    await _synced(client, token)
    event = {
        "type": "panel_assistant/report_event",
        "session": token,
        "channel": "button",
        "event_id": 1042,
        "event_type": "keycode_home",
    }

    first = await _send(client, dict(event))
    retry = await _send(client, dict(event))
    older = await _send(client, {**event, "event_id": 1041})
    wrong_channel = await _send(client, {**event, "channel": "relay3"})
    wrong_type = await _send(client, {**event, "event_type": "keycode_menu"})

    assert first["success"] and retry["success"] and older["success"]
    assert wrong_channel["error"]["code"] == "unknown_channel"
    assert wrong_type["error"]["code"] == "invalid_value"
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None and session.events_received == 1


async def test_event_deduplication_holds_for_the_whole_session(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """However many events a session carries, an early event is never recounted."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    token = await _open(client)
    await _synced(client, token)
    event = {
        "type": "panel_assistant/report_event",
        "session": token,
        "channel": "button",
        "event_type": "keycode_home",
    }
    count = 1000
    for event_id in range(count):
        await client.send_json_auto_id({**event, "event_id": event_id})
    for _ in range(count):
        assert (await _receive(client))["success"]

    retry = await _send(client, {**event, "event_id": 0})
    newer = await _send(client, {**event, "event_id": count})

    assert retry["success"] and newer["success"]
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None and session.events_received == count + 1


async def test_entry_unload_closes_the_session(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Unloading an entry tells its panel and removes the subscription."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json_auto_id(_hello())
    hello = await _receive(client)

    assert await hass.config_entries.async_unload(entry.entry_id)
    closed = await _receive(client)

    assert closed["id"] == hello["id"]
    assert closed["event"] == {"kind": "session_closed", "reason": "entry_unloaded"}
    assert async_get_sessions(hass).get(entry.entry_id) is None


async def test_removed_user_loses_its_session(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """Removing a user does not close its socket, so the session ends here."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await _open(client)

    hass.bus.async_fire(EVENT_USER_REMOVED, {"user_id": hass_read_only_user.id})
    await hass.async_block_till_done()
    closed = await _receive(client)

    assert closed["event"] == {"kind": "session_closed", "reason": "user_removed"}
    assert async_get_sessions(hass).get(entry.entry_id) is None


async def test_removed_user_releases_its_panel_and_its_requests(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_read_only_user: Any,
) -> None:
    """Removal clears the user's bindings and requests, and nobody else's."""
    other_entry = MockConfigEntry(
        domain=DOMAIN,
        title="beta",
        data={CONF_ADDRESS: "beta.local", CONF_TRANSPORT_USER_ID: "someone-else"},
    )
    other_entry.add_to_hass(hass)
    async_raise_binding_issue(hass, other_entry, hass_read_only_user.id)
    third_entry = MockConfigEntry(
        domain=DOMAIN, title="gamma", data={CONF_ADDRESS: "gamma.local"}
    )
    third_entry.add_to_hass(hass)
    async_raise_binding_issue(hass, third_entry, "someone-else")

    hass.bus.async_fire(EVENT_USER_REMOVED, {"user_id": hass_read_only_user.id})
    await hass.async_block_till_done()

    assert CONF_TRANSPORT_USER_ID not in entry.data
    assert other_entry.data[CONF_TRANSPORT_USER_ID] == "someone-else"
    assert _issue(hass, other_entry.entry_id) is None
    assert _issue(hass, third_entry.entry_id) is not None


@pytest.mark.parametrize(
    "offer,capabilities",
    [
        ({}, ["management", "rest_api_optional"]),
        ({"rest_api_fallback": 1}, ["management"]),
        ({"rest_api_fallback": 1}, ["rest_api_optional"]),
    ],
)
async def test_rest_fallback_key_requires_explicit_supported_hello(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    offer: dict[str, int],
    capabilities: list[str],
) -> None:
    panel = await hass_ws_client(hass, hass_read_only_access_token)
    hello = await _send(panel, _hello(capabilities=capabilities, **offer))

    assert hello["success"]
    assert "rest_api_fallback_key" not in hello["result"]
    assert CONF_REST_API_FALLBACK not in entry.data
    assert not paired_session_required(entry)


@pytest.mark.parametrize(
    ("fallback", "local_adb", "certificate_feature", "deferred", "recovery"),
    [
        pytest.param(True, True, True, False, True, id="signed-recovery"),
        pytest.param(True, True, False, False, False, id="older-panel"),
        pytest.param(False, True, True, False, False, id="no-pairing-proof-key"),
        pytest.param(True, False, True, False, False, id="no-adb-offer"),
        pytest.param(True, True, True, True, False, id="adb-grant-deferred"),
    ],
)
async def test_hello_advertises_signed_certificate_recovery_only_when_available(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    fallback: bool,
    local_adb: bool,
    certificate_feature: bool,
    deferred: bool,
    recovery: bool,
) -> None:
    """A panel should release its lease only when its pairing can recover TLS."""
    if deferred:
        monkeypatch.setattr(
            InstallJobManager, "async_list", AsyncMock(side_effect=OSError)
        )
    panel = await hass_ws_client(hass, hass_read_only_access_token)
    hello = await _send(
        panel,
        _hello(
            capabilities=["management", "rest_api_optional"]
            + (["local_adb"] if local_adb else []),
            features=["ha_trusted_certificates_v1"] if certificate_feature else [],
            **({"rest_api_fallback": 1} if fallback else {}),
        ),
    )
    assert hello["success"], hello
    result = hello["result"]
    assert ("rest_api_fallback_key" in result) is fallback
    assert ("local_adb" in result["capabilities"]) is (local_adb and not deferred)
    if recovery:
        assert result["ha_certificate_recovery"] is True
    else:
        assert "ha_certificate_recovery" not in result


async def test_diagnostics_show_the_session_without_identity(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """The hello publishes a stable verifier and diagnostics redact the signer."""
    offer = _hello(
        capabilities=["management", "rest_api_optional"], rest_api_fallback=1
    )
    panel = await hass_ws_client(hass, hass_read_only_access_token)
    first = await _send(panel, offer)
    assert first["success"], first
    verifier = first["result"]["rest_api_fallback_key"]
    assert len(verifier) == 182
    public_key = load_der_public_key(bytes.fromhex(verifier))
    assert isinstance(public_key, ec.EllipticCurvePublicKey)
    assert isinstance(public_key.curve, ec.SECP256R1)
    await panel.close()
    assert paired_session_required(entry)

    panel = await hass_ws_client(hass, hass_read_only_access_token)
    hello = await _send(panel, offer)
    assert hello["success"], hello
    assert hello["result"]["rest_api_fallback_key"] == verifier
    token = hello["result"]["session"]
    private = entry.data[CONF_REST_API_FALLBACK]["private_key"]
    assert private not in repr(hello)

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)

    transport = diagnostics["transport"]
    assert transport["connected"] is True
    assert transport["channels"] == 3
    assert diagnostics["entry"][CONF_TRANSPORT_USER_ID] == "**REDACTED**"
    assert diagnostics["entry"][CONF_REST_API_FALLBACK] == "**REDACTED**"
    rendered = repr(diagnostics)
    for secret in (token, DID, hass_read_only_user.id, private):
        assert secret not in rendered


async def test_unavailable_observation_replaces_the_value(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A channel that left the runtime shape keeps no stale value."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    token = await _open(client)
    for observation in (
        {"channel": "relay3", "state": "known", "value": True},
        {"channel": "relay3", "state": "unavailable", "value": True},
    ):
        response = await _send(
            client,
            {
                "type": "panel_assistant/report_state",
                "session": token,
                "sync": "delta",
                "observations": [observation],
            },
        )
        assert response["result"] == {"rejected": []}

    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    relay = session.observations["relay3"]
    assert (relay.state, relay.value, relay.attributes) == ("unavailable", None, {})


async def test_two_entries_with_one_identity_refuse_hello(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """An ambiguous identity is never resolved by guessing an entry."""
    twin = MockConfigEntry(
        domain=DOMAIN, title="twin", data={CONF_ADDRESS: "twin.local"}, unique_id=DID
    )
    twin.add_to_hass(hass)
    twin.mock_state(hass, ConfigEntryState.LOADED)
    # A clone: the twin's own panel answers health with the same identity.
    twin.runtime_data = SimpleNamespace(
        coordinator=SimpleNamespace(
            data=SimpleNamespace(health=HEALTH), last_update_success=True
        )
    )
    client = await hass_ws_client(hass, hass_read_only_access_token)

    response = await _send(client, _hello())

    assert response["error"]["code"] == "unknown_panel"
    assert async_get_sessions(hass).get(entry.entry_id) is None
    assert async_get_sessions(hass).get(twin.entry_id) is None
    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"merged_panel_identity_{DID}")
    assert issue is not None
    # A failure Repair offers Ask the developer through its flow.
    assert issue.is_fixable is True
    assert issue.severity is ir.IssueSeverity.ERROR
    assert issue.translation_key == "merged_panel_identity"
    assert_repair_links(issue)
    assert {"panels": "alpha, twin"}.items() <= issue.translation_placeholders.items()

    twin.runtime_data.coordinator.data = SimpleNamespace(
        health=replace(HEALTH, discovery_id=OTHER_DID)
    )
    response = await _send(client, _hello())

    assert response["success"], response
    assert (
        ir.async_get(hass).async_get_issue(DOMAIN, f"merged_panel_identity_{DID}")
        is None
    )


async def test_a_clone_whose_address_is_down_is_still_refused(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Two answering entries refuse whatever their polls say; clones look alike."""
    twin = MockConfigEntry(
        domain=DOMAIN, title="twin", data={CONF_ADDRESS: "twin.local"}, unique_id=DID
    )
    twin.add_to_hass(hass)
    twin.mock_state(hass, ConfigEntryState.LOADED)
    twin.runtime_data = SimpleNamespace(
        coordinator=SimpleNamespace(
            data=SimpleNamespace(health=HEALTH), last_update_success=False
        )
    )
    client = await hass_ws_client(hass, hass_read_only_access_token)

    response = await _send(client, _hello())

    assert response["error"]["code"] == "unknown_panel"
    assert async_get_sessions(hass).get(entry.entry_id) is None
    assert async_get_sessions(hass).get(twin.entry_id) is None


async def test_a_stale_duplicate_does_not_make_the_live_entry_ambiguous(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """An entry that only remembers the identity yields to the one its panel answers.

    Re-adding a moved panel used to leave its old entry behind in setup retry,
    invisible to hello. That entry now loads with its dead address, so it must
    not turn the panel's live entry into a refused ambiguity.
    """
    stale = MockConfigEntry(
        domain=DOMAIN, title="stale", data={CONF_ADDRESS: "old.local"}, unique_id=DID
    )
    stale.add_to_hass(hass)
    stale.mock_state(hass, ConfigEntryState.LOADED)
    client = await hass_ws_client(hass, hass_read_only_access_token)

    response = await _send(client, _hello())

    assert response["success"], response
    assert async_get_sessions(hass).get(entry.entry_id) is not None
    assert async_get_sessions(hass).get(stale.entry_id) is None


async def test_report_event_needs_a_session(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """An event without a live session on this connection is session_unknown."""
    client = await hass_ws_client(hass, hass_read_only_access_token)

    response = await _send(
        client,
        {
            "type": "panel_assistant/report_event",
            "session": "invented",
            "channel": "button",
            "event_id": 1,
            "event_type": "keycode_home",
        },
    )

    assert response["error"]["code"] == "session_unknown"


def _descriptor(platform: str, **fields: Any) -> dict[str, Any]:
    descriptor: dict[str, Any] = DESCRIPTOR_SCHEMA(
        {
            "channel": "leaf",
            "platform": platform,
            "translation_key": "leaf",
            "unique_suffix": "leaf",
            **fields,
        }
    )
    return descriptor


@pytest.mark.parametrize(
    ("descriptor", "value", "stored"),
    [
        (_descriptor("binary_sensor"), False, False),
        (
            _descriptor("light", options=["rainbow"]),
            {
                "on": True,
                "brightness": 180,
                "color": {"r": 1, "g": 2, "b": 3},
                "effect": "rainbow",
                "extra": 1,
            },
            {
                "on": True,
                "brightness": 180,
                "color": {"r": 1, "g": 2, "b": 3},
                "effect": "rainbow",
            },
        ),
        (_descriptor("select", options=["stable", "prerelease"]), "stable", "stable"),
        (_descriptor("sensor"), 12.5, 12.5),
        (_descriptor("sensor", options=["auto"]), "auto", "auto"),
        (_descriptor("text"), "lovelace/home", "lovelace/home"),
        (
            _descriptor("update"),
            {
                "installed_version": "0.9.7",
                "latest_version": "0.9.8",
                "release_url": "https://example.com/r",
                "in_progress": False,
                "title": "dropped",
            },
            {
                "installed_version": "0.9.7",
                "latest_version": "0.9.8",
                "release_url": "https://example.com/r",
                "in_progress": False,
            },
        ),
    ],
)
def test_values_are_stored_as_validated_copies(
    descriptor: dict[str, Any], value: Any, stored: Any
) -> None:
    """Accepted values keep only the fields the platform defines."""
    assert _VALUE_VALIDATORS[descriptor["platform"]](value, descriptor) == stored


@pytest.mark.parametrize(
    ("descriptor", "value"),
    [
        (_descriptor("switch"), 1),
        (_descriptor("light"), {"brightness": 10}),
        (_descriptor("light"), {"on": True, "brightness": 256}),
        (_descriptor("light"), {"on": True, "color": {"r": 1, "g": 2}}),
        (_descriptor("light", options=["rainbow"]), {"on": True, "effect": "strobe"}),
        (_descriptor("number"), float("inf")),
        (_descriptor("number"), 2**64),
        (_descriptor("select", options=["stable"]), "Pre-release"),
        (_descriptor("sensor", unit="%"), "12.5"),
        (_descriptor("sensor", state_class="measurement"), "12.5"),
        (_descriptor("sensor", device_class="temperature"), "12.5"),
        (_descriptor("sensor", device_class="timestamp"), "yesterday"),
        (_descriptor("sensor", device_class="timestamp"), "2026-09-14T10:00:00"),
        (_descriptor("sensor", device_class="timestamp"), 1700000000),
        (_descriptor("sensor"), "line\nbreak"),
        (_descriptor("text"), "x" * 256),
        (_descriptor("text"), "line\nbreak"),
        (_descriptor("update"), {"release_url": "http://example.com/r"}),
        (_descriptor("update"), {"in_progress": "no"}),
        (_descriptor("update"), {"installed_version": 7}),
        (_descriptor("button"), None),
        (_descriptor("event", options=["keycode_home"]), "keycode_home"),
    ],
)
def test_values_that_do_not_fit_the_platform_are_rejected(
    descriptor: dict[str, Any], value: Any
) -> None:
    """A mistyped, unbounded or unsafe value never reaches the session store."""
    with pytest.raises(ValueRejected):
        _VALUE_VALIDATORS[descriptor["platform"]](value, descriptor)


@pytest.mark.parametrize(
    "attributes",
    [
        {f"key{index}": index for index in range(33)},
        {"key": [1]},
        {"key": {"nested": 1}},
        {"key": "x" * 256},
        [],
    ],
)
def test_attributes_are_bounded(attributes: Any) -> None:
    """Attributes are a small flat map of facts."""
    with pytest.raises(ValueRejected):
        _validate_attributes(attributes)


async def test_missing_health_identity_refuses_saved_installation_session(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """A responding endpoint without identity cannot confirm the saved panel."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        title="alpha",
        data={
            CONF_ADDRESS: "panel.local",
            "installation_identity": True,
            CONF_TRANSPORT_USER_ID: hass_read_only_user.id,
        },
        unique_id=DID,
    )
    config_entry.add_to_hass(hass)
    health = PanelHealth(
        version="0.9.8-rc1",
        panel_id="alpha",
        build="1000",
        config_hash="1a2b3c4d",
        protocol=(5, 5),
    )
    with (
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
            AsyncMock(return_value=health),
        ),
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_status",
            AsyncMock(return_value=STATUS),
        ),
        patch(
            "custom_components.panel_assistant._async_reconcile_install_receipt",
            AsyncMock(),
        ),
        patch(
            "custom_components.panel_assistant.async_resume_loaded_install_jobs",
            AsyncMock(return_value=()),
        ),
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
    client = await hass_ws_client(hass, hass_read_only_access_token)

    response = await _send(client, _hello())
    assert response["error"]["code"] == "unknown_panel"
    assert async_get_sessions(hass).get(config_entry.entry_id) is None
    assert config_entry.unique_id == DID


# ---------------------------------------------------------------------------
# Binding: a new panel binds the account it signs in as; another account asks.


async def _unbind(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    data = dict(entry.data)
    del data[CONF_TRANSPORT_USER_ID]
    hass.config_entries.async_update_entry(entry, data=data)
    await hass.async_block_till_done()


async def _start_fix_flow(client: Any, issue_id: str) -> tuple[int, dict[str, Any]]:
    response = await client.post(
        "/api/repairs/issues/fix",
        json={"handler": DOMAIN, "issue_id": issue_id},
    )
    body: dict[str, Any] = await response.json() if response.status == 200 else {}
    if body.get("type") == "menu":
        # A failure Repair opens on a menu: its own action first, then Send
        # to the developer and the copy. Choose its own action.
        assert body["menu_options"][1:] == ["support"]
        response = await client.post(
            f"/api/repairs/issues/fix/{body['flow_id']}",
            json={"next_step_id": body["menu_options"][0]},
        )
        body = await response.json()
    return response.status, body


async def _submit_fix_flow(client: Any, flow_id: str) -> dict[str, Any]:
    response = await client.post(f"/api/repairs/issues/fix/{flow_id}", json={})
    assert response.status == 200, await response.text()
    body: dict[str, Any] = await response.json()
    return body


@pytest.fixture
async def repairs(hass: HomeAssistant) -> None:
    """Load Repairs, whose fix flow views are an administrator's only way in."""
    assert await async_setup_component(hass, "repairs", {})
    await hass.async_block_till_done()


async def test_an_unbound_panel_binds_the_account_it_signs_in_as(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """An install never stops to ask: the first account a new panel uses is its own."""
    await _unbind(hass, entry)
    panel = await hass_ws_client(hass, hass_read_only_access_token)

    response = await _send(panel, _hello())

    assert response["success"], response
    assert entry.data.get(CONF_TRANSPORT_USER_ID) == hass_read_only_user.id
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None and session.user_id == hass_read_only_user.id
    assert _issue(hass, entry.entry_id) is None


async def test_home_assistants_own_account_is_never_bound(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
) -> None:
    """A system account, such as an add-on's, is not a panel's account."""
    await _unbind(hass, entry)
    system = await hass.auth.async_create_system_user("Add-on")
    refresh = await hass.auth.async_create_refresh_token(system)
    panel = await hass_ws_client(hass, hass.auth.async_create_access_token(refresh))

    response = await _send(panel, _hello())

    assert response.get("error", {}).get("code") == "panel_user_mismatch"
    assert CONF_TRANSPORT_USER_ID not in entry.data
    assert _issue(hass, entry.entry_id) is None


@pytest.mark.parametrize("setup_as_admin", [False, True], ids=["readonly", "admin"])
async def test_a_usb_installed_panel_connects_with_nothing_to_confirm(
    hass: HomeAssistant,
    hass_client: Any,
    hass_ws_client: WsClientFactory,
    hass_owner_user: Any,
    hass_read_only_user: Any,
    setup_as_admin: bool,
) -> None:
    """The USB handover adds the panel; its own sign-in then connects it.

    The address-only handover preserves the setup grant even when the panel
    connects with a normal administrator grant and supports account handoff.
    """
    from custom_components.panel_assistant.browser_delivery import (
        async_register_browser_delivery,
    )
    from custom_components.panel_assistant.client import PanelSetupState

    assert await async_setup_component(hass, "http", {})
    await hass.config.async_update(internal_url="http://192.168.1.5:8123")
    async_register_browser_delivery(hass)
    executor = SimpleNamespace(async_reconcile_entry=AsyncMock())
    client = "custom_components.panel_assistant.client.HaPaneldClient"
    with (
        patch(f"{client}.async_get_health", AsyncMock(return_value=HEALTH)),
        patch(f"{client}.async_get_status", AsyncMock(return_value=STATUS)),
        patch(
            f"{client}.async_get_setup_state",
            # A new panel is added only once its own setup has completed.
            AsyncMock(
                return_value=PanelSetupState(complete=True, accepts_handover=True)
            ),
        ),
        patch(f"{client}.async_hand_over_ha_url", AsyncMock()),
        patch(
            "custom_components.panel_assistant.async_resume_loaded_install_jobs",
            AsyncMock(return_value=()),
        ),
        patch(
            "custom_components.panel_assistant.async_get_install_executor",
            AsyncMock(return_value=executor),
        ),
    ):
        admin = await hass_client()
        handover = await admin.post(
            "/api/panel_assistant/usb/handover", json={"address": "192.168.1.20"}
        )
        assert handover.status == 200
        assert (await handover.json())["registration"] == "added"
        await hass.async_block_till_done()
        (added,) = hass.config_entries.async_entries(DOMAIN)
        assert added.state is ConfigEntryState.LOADED

        assert added.unique_id == DID
        assert CONF_LOCAL_ACCOUNT_SETUP_DID not in added.data

        setup_user = hass_owner_user if setup_as_admin else hass_read_only_user
        setup_grant = await hass.auth.async_create_refresh_token(
            setup_user, "http://panel.local:8888/"
        )
        panel = await hass_ws_client(
            hass, hass.auth.async_create_access_token(setup_grant)
        )
        response = await _send(panel, _hello(capabilities=["management"]))
        await hass.async_block_till_done()

    assert response["success"], response
    assert response["result"]["connection"]["user_id"] == setup_user.id
    assert added.data[CONF_TRANSPORT_USER_ID] == setup_user.id
    assert hass.auth.async_get_refresh_token(setup_grant.id) is setup_grant
    assert _issue(hass, added.entry_id) is None


async def test_other_user_cannot_take_over_a_bound_panel(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_access_token: str,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    hass_admin_user: Any,
) -> None:
    """Abuse case 2: even an administrator's own socket cannot rebind by hello."""
    panel = await hass_ws_client(hass, hass_read_only_access_token)
    await _open(panel)
    session = async_get_sessions(hass).get(entry.entry_id)
    intruder = await hass_ws_client(hass, hass_access_token)

    refused = await _send(intruder, _hello())
    reconnect = await hass_ws_client(hass, hass_read_only_access_token)
    await _open(reconnect)

    assert refused.get("error", {}).get("code") == "panel_user_mismatch"
    assert entry.data[CONF_TRANSPORT_USER_ID] == hass_read_only_user.id
    current = async_get_sessions(hass).get(entry.entry_id)
    assert current is not None and current is not session
    assert current.user_id == hass_read_only_user.id
    # The bound panel reconnecting does not hide someone else's request.
    issue = _issue(hass, entry.entry_id)
    assert issue is not None and issue.data is not None
    assert issue.data["user_id"] == hass_admin_user.id


@pytest.mark.usefixtures("forced_socket_cleanup")
async def test_removed_users_surviving_socket_cannot_reclaim_the_panel(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """Abuse case 3: a real removal leaves a socket that can neither bind nor ask."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await _open(client)

    await hass.auth.async_remove_user(hass_read_only_user)
    await hass.async_block_till_done()
    if CORE_CLOSES_REMOVED_USERS_SOCKETS:
        await _assert_closed_by_core(client)
    else:
        closed = await _receive(client)
        refused = await _send(client, _hello())
        assert closed["event"] == {"kind": "session_closed", "reason": "user_removed"}
        assert refused["error"]["code"] == "panel_user_mismatch"

    assert CONF_TRANSPORT_USER_ID not in entry.data
    assert async_get_sessions(hass).get(entry.entry_id) is None
    assert _issue(hass, entry.entry_id) is None


async def test_bound_user_hello_withdraws_its_own_request(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """A request that the binding already satisfies is not left behind."""
    async_raise_binding_issue(hass, entry, hass_read_only_user.id)
    client = await hass_ws_client(hass, hass_read_only_access_token)

    await _open(client)

    assert _issue(hass, entry.entry_id) is None


async def test_administrator_confirms_the_binding(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    repairs: None,
    hass_client: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """An issue left standing after its panel lost its account binds on confirm."""
    await _unbind(hass, entry)
    async_raise_binding_issue(hass, entry, hass_read_only_user.id)
    panel = await hass_ws_client(hass, hass_read_only_access_token)
    admin = await hass_client()

    status, form = await _start_fix_flow(admin, _issue_id(hass, entry.entry_id))

    assert status == 200
    assert form["type"] == "form"
    assert form["step_id"] == "confirm_bind"
    assert form["description_placeholders"] == {
        "panel": "alpha",
        "user": hass_read_only_user.name,
    }
    assert CONF_TRANSPORT_USER_ID not in entry.data

    result = await _submit_fix_flow(admin, form["flow_id"])
    await hass.async_block_till_done()

    assert result["type"] == "create_entry"
    assert entry.data[CONF_TRANSPORT_USER_ID] == hass_read_only_user.id
    assert _issue(hass, entry.entry_id) is None
    await _open(panel)


async def test_non_administrator_cannot_confirm_a_binding(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    repairs: None,
    hass_client: Any,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """Core's Repairs views refuse the fix flow to a non-administrator."""
    await _unbind(hass, entry)
    async_raise_binding_issue(hass, entry, hass_read_only_user.id)
    user = await hass_client(hass_read_only_access_token)

    status, _ = await _start_fix_flow(user, _issue_id(hass, entry.entry_id))

    assert status == 401
    assert CONF_TRANSPORT_USER_ID not in entry.data


async def test_administrator_rebinds_and_the_old_session_ends(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    repairs: None,
    hass_client: Any,
    hass_ws_client: WsClientFactory,
    hass_access_token: str,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    hass_admin_user: Any,
) -> None:
    """A rebind names both users, then ends the old user's session."""
    old = await hass_ws_client(hass, hass_read_only_access_token)
    offer = _hello(
        capabilities=["management", "rest_api_optional"], rest_api_fallback=1
    )
    old_hello = await _send(old, offer)
    verifier = old_hello["result"]["rest_api_fallback_key"]
    new = await hass_ws_client(hass, hass_access_token)
    assert (await _send(new, _hello()))["error"]["code"] == "panel_user_mismatch"
    admin = await hass_client()

    _, form = await _start_fix_flow(admin, _issue_id(hass, entry.entry_id))
    assert form["step_id"] == "confirm_rebind"
    assert form["description_placeholders"] == {
        "panel": "alpha",
        "user": hass_admin_user.name,
        "bound_user": hass_read_only_user.name,
    }
    result = await _submit_fix_flow(admin, form["flow_id"])
    closed = await _receive(old)

    assert result["type"] == "create_entry"
    assert closed == {
        "id": old_hello["id"],
        "type": "event",
        "event": {"kind": "session_closed", "reason": "binding_changed"},
    }
    assert entry.data[CONF_TRANSPORT_USER_ID] == hass_admin_user.id
    assert CONF_REST_API_FALLBACK not in entry.data
    assert paired_session_required(entry)
    new_hello = await _send(new, offer)
    assert new_hello["result"]["rest_api_fallback_key"] != verifier
    refused = await _send(old, offer)
    assert refused["error"]["code"] == "panel_user_mismatch"


async def test_confirmation_binds_the_user_it_showed(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    repairs: None,
    hass_client: Any,
    hass_ws_client: WsClientFactory,
    hass_access_token: str,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    hass_admin_user: Any,
) -> None:
    """An account bound while the form is open is not replaced unseen."""
    await _unbind(hass, entry)
    async_raise_binding_issue(hass, entry, hass_read_only_user.id)
    admin = await hass_client()
    _, form = await _start_fix_flow(admin, _issue_id(hass, entry.entry_id))
    racer = await hass_ws_client(hass, hass_access_token)
    await _open(racer)

    result = await _submit_fix_flow(admin, form["flow_id"])

    # The administrator is shown the change of account instead.
    assert result["type"] == "form"
    assert result["step_id"] == "confirm_rebind"
    assert entry.data[CONF_TRANSPORT_USER_ID] == hass_admin_user.id


async def test_confirmation_refuses_a_user_removed_while_the_form_is_open(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    repairs: None,
    hass_client: Any,
    hass_read_only_user: Any,
) -> None:
    """Confirming a user who no longer exists binds nothing."""
    await _unbind(hass, entry)
    async_raise_binding_issue(hass, entry, hass_read_only_user.id)
    admin = await hass_client()
    _, form = await _start_fix_flow(admin, _issue_id(hass, entry.entry_id))

    await hass.auth.async_remove_user(hass_read_only_user)
    await hass.async_block_till_done()
    result = await _submit_fix_flow(admin, form["flow_id"])

    assert result["type"] == "abort"
    assert result["reason"] == "user_unavailable"
    assert CONF_TRANSPORT_USER_ID not in entry.data


@pytest.mark.parametrize("user_id", ["no-such-user", "inactive", "system"])
async def test_request_for_an_unusable_user_is_withdrawn(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    repairs: None,
    hass_client: Any,
    user_id: str,
) -> None:
    """A missing, deactivated or system user is never offered for binding."""
    await _unbind(hass, entry)
    if user_id == "inactive":
        user = await hass.auth.async_create_user("Inactive")
        await hass.auth.async_deactivate_user(user)
        user_id = user.id
    elif user_id == "system":
        user_id = (await hass.auth.async_create_system_user("System")).id
    async_raise_binding_issue(hass, entry, user_id)
    admin = await hass_client()

    _, result = await _start_fix_flow(admin, _issue_id(hass, entry.entry_id))

    assert result["type"] == "abort"
    assert result["reason"] == "user_unavailable"
    assert CONF_TRANSPORT_USER_ID not in entry.data
    assert _issue(hass, entry.entry_id) is None


async def test_removed_entry_withdraws_its_request(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    repairs: None,
    hass_client: Any,
    hass_read_only_user: Any,
) -> None:
    """Removing a panel removes its issue, and an open form cannot bind it."""
    async_raise_binding_issue(hass, entry, hass_read_only_user.id)
    admin = await hass_client()
    _, form = await _start_fix_flow(admin, _issue_id(hass, entry.entry_id))

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert _issue(hass, entry.entry_id) is None
    result = await _submit_fix_flow(admin, form["flow_id"])

    assert result["type"] == "abort"
    assert result["reason"] == "entry_removed"


async def test_binding_repair_is_translated_in_english(hass: HomeAssistant) -> None:
    """The issue's title and both confirmations load with their placeholders."""
    assert await async_setup_component(hass, DOMAIN, {})
    strings = await async_get_translations(hass, "en", "issues", {DOMAIN})
    prefix = f"component.{DOMAIN}.issues.panel_user_mismatch"

    assert strings[f"{prefix}.title"] == "Confirm the Home Assistant user for {panel}"
    bind = strings[f"{prefix}.fix_flow.step.confirm_bind.description"]
    rebind = strings[f"{prefix}.fix_flow.step.confirm_rebind.description"]
    assert "{panel}" in bind and "{user}" in bind
    assert all(name in rebind for name in ("{panel}", "{user}", "{bound_user}"))
    for reason in ("entry_removed", "user_unavailable"):
        assert strings[f"{prefix}.fix_flow.abort.{reason}"]


async def test_confirming_the_bound_user_keeps_its_session(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """Only a change of user ends a session; confirming the same user does not."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await _open(client)
    session = async_get_sessions(hass).get(entry.entry_id)

    async_bind_user(hass, entry, hass_read_only_user.id)

    assert async_get_sessions(hass).get(entry.entry_id) is session


async def test_request_from_someone_new_is_not_hidden_by_an_ignore(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_admin_user: Any,
    hass_read_only_user: Any,
) -> None:
    """Anyone may ignore an issue, so an ignore covers only the user it named."""
    await _unbind(hass, entry)
    async_raise_binding_issue(hass, entry, "squatter")
    ir.async_ignore_issue(hass, DOMAIN, _issue_id(hass, entry.entry_id), True)

    async_raise_binding_issue(hass, entry, "squatter")
    repeated = _issue(hass, entry.entry_id)
    async_raise_binding_issue(hass, entry, hass_read_only_user.id)
    fresh = _issue(hass, entry.entry_id)

    assert repeated is not None and repeated.dismissed_version is not None
    assert fresh is not None and fresh.dismissed_version is None
    assert fresh.data == {"entry_id": entry.entry_id, "user_id": hass_read_only_user.id}


async def test_stale_confirmation_does_not_undo_a_newer_binding(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    repairs: None,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_admin_user: Any,
) -> None:
    """A form describing a binding that has since changed is shown again."""
    await _unbind(hass, entry)
    async_raise_binding_issue(hass, entry, hass_read_only_user.id)
    admin = await hass_client()
    _, form = await _start_fix_flow(admin, _issue_id(hass, entry.entry_id))
    assert form["step_id"] == "confirm_bind"
    async_bind_user(hass, entry, hass_admin_user.id)

    again = await _submit_fix_flow(admin, form["flow_id"])

    assert again["type"] == "form"
    assert again["step_id"] == "confirm_rebind"
    assert again["description_placeholders"]["bound_user"] == hass_admin_user.name
    assert entry.data[CONF_TRANSPORT_USER_ID] == hass_admin_user.id
    result = await _submit_fix_flow(admin, form["flow_id"])
    assert result["type"] == "create_entry"
    assert entry.data[CONF_TRANSPORT_USER_ID] == hass_read_only_user.id


async def test_a_panel_with_no_entry_records_who_asked(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """A hello that no entry can answer is remembered for the add-panel flow.

    Nothing can be raised against an entry that does not exist, so this is the
    only moment the account a new panel signs in as is visible to Home Assistant
    before someone adds it.
    """
    client = await hass_ws_client(hass, hass_read_only_access_token)

    refused = await _send(client, _hello(did=OTHER_DID))

    assert refused["error"]["code"] == "unknown_panel"
    assert async_binding_request(hass, OTHER_DID) == hass_read_only_user.id
    # The panel that does have an entry is unaffected: its request is an issue.
    assert async_binding_request(hass, DID) is None


async def test_a_recorded_request_goes_stale(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    freezer: FrozenDateTimeFactory,
) -> None:
    """An account that asked long ago is not offered as though it were asking now."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await _send(client, _hello(did=OTHER_DID))
    assert async_binding_request(hass, OTHER_DID) is not None

    freezer.tick(BINDING_REQUEST_TTL + timedelta(seconds=1))

    assert async_binding_request(hass, OTHER_DID) is None


@pytest.mark.usefixtures("forced_socket_cleanup")
async def test_a_removed_users_socket_records_nothing(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """A connection that may not ask to be bound may not be offered either."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await hass.auth.async_remove_user(hass_read_only_user)
    await hass.async_block_till_done()

    if CORE_CLOSES_REMOVED_USERS_SOCKETS:
        await _assert_closed_by_core(client)
    else:
        refused = await _send(client, _hello(did=OTHER_DID))
        assert refused["error"]["code"] == "unknown_panel"
    assert async_binding_request(hass, OTHER_DID) is None


async def test_recorded_requests_are_bounded(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_read_only_user: Any,
) -> None:
    """Anyone may ask, so the record cannot grow with the asking."""
    for index in range(MAX_BINDING_REQUESTS + 4):
        async_record_binding_request(hass, f"{index:064d}", hass_read_only_user.id)

    held = hass.data[DOMAIN][DATA_BINDING_REQUESTS]

    assert len(held) == MAX_BINDING_REQUESTS
    # The oldest go first: the panel that asked most recently is the one an
    # administrator is most likely to be adding.
    assert async_binding_request(hass, f"{MAX_BINDING_REQUESTS + 3:064d}") is not None
    assert async_binding_request(hass, f"{0:064d}") is None


async def test_instance_probe_without_credentials_returns_own_identity(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_client_no_auth: Any,
) -> None:
    """An alternate can be checked before WS, refresh or browser credentials move."""
    browser = await hass_client_no_auth()
    own = await instance_id.async_get(hass)
    for suffix in ("", "?instance_id=" + "0" * 32):
        response = await browser.get("/api/panel_assistant/instance" + suffix)
        assert response.status == 200
        assert await response.json() == {"instance_id": own}
        assert response.headers["Cache-Control"] == "no-store"
        assert "Set-Cookie" not in response.headers
    # An entry reload must not rotate the server identity or remove the probe.
    assert await hass.config_entries.async_reload(entry.entry_id)
    response = await browser.get("/api/panel_assistant/instance")
    assert await response.json() == {"instance_id": own}


@pytest.mark.parametrize(
    ("internal", "external", "tls", "expected"),
    [
        (
            "http://HA.local:80/",
            "https://ha.example.com/",
            False,
            ["http://ha.local", "http://192.0.2.50:8123", "https://ha.example.com"],
        ),
        (
            None,
            "https://ha.example.com",
            False,
            ["http://192.0.2.50:8123", "https://ha.example.com"],
        ),
        (
            "https://ha.example.com",
            "https://ha.example.com/",
            True,
            ["https://ha.example.com"],
        ),
        (None, None, True, []),
        ("http://user:secret@ha.local", "https://ha.example.com/path", True, []),
        ("http://ha.local?token=secret", "https://ha.example.com/#fragment", True, []),
        ("ftp://ha.local", "http://127.0.0.1:8123", True, []),
        ("http://ha.local/path/..", "https://ha.example.com?", True, []),
        ("http://ha.local/\t", "http://ha.local:" + "9" * 9, True, []),
        ("http://" + "a" * 2049, "http://169.254.1.1:8123", True, []),
        ("http://0.0.0.0:8123", "http://224.0.0.1:8123", True, []),
        ("http://[fe80::1%25eth0]:8123", "http://localhost:8123", True, []),
        ("http://[2001:db8::1]:8123/", None, True, ["http://[2001:db8::1]:8123"]),
    ],
)
async def test_hello_connection_routes_are_local_first_bounded_origins(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    internal: str | None,
    external: str | None,
    tls: bool,
    expected: list[str],
) -> None:
    """Core URLs become alternatives; raw endpoints cannot smuggle credentials."""
    # Assign directly to cover even corrupt/stale config the settings UI refuses.
    hass.config.internal_url = internal
    hass.config.external_url = external
    hass.config.api = SimpleNamespace(local_ip="192.0.2.50", port=8123, use_ssl=tls)
    client = await hass_ws_client(hass, hass_read_only_access_token)
    reply = await _send(client, _hello())
    assert reply["success"], reply
    assert reply["result"]["connection"]["urls"] == expected


async def test_hello_advertises_cloud_after_local_and_external(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cloud can recover an unreachable LAN, without replacing local routes."""
    from custom_components.panel_assistant import ha_url

    core_get_url = ha_url.get_url

    def get_url(hass: HomeAssistant, **options: Any) -> str:
        if options.get("require_cloud"):
            return "https://cloud.example.com/"
        return core_get_url(hass, **options)

    monkeypatch.setattr(ha_url, "get_url", get_url)
    hass.config.internal_url = "http://ha.local:8123"
    hass.config.external_url = "https://external.example.com"
    hass.config.api = SimpleNamespace(local_ip="192.0.2.50", port=8123, use_ssl=False)
    client = await hass_ws_client(hass, hass_read_only_access_token)
    reply = await _send(client, _hello())
    assert reply["success"], reply
    assert reply["result"]["connection"]["urls"] == [
        "http://ha.local:8123",
        "http://192.0.2.50:8123",
        "https://external.example.com",
        "https://cloud.example.com",
    ]


async def test_hello_keeps_the_cloud_instance_domain_beside_a_custom_domain(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Core 2026.12 prefers a custom domain; the instance domain still works.

    A panel offered only the custom domain loses the cloud route whenever that
    domain's DNS or certificate fails (Core #189471).
    """
    from homeassistant.components import cloud

    from custom_components.panel_assistant import ha_url

    core_get_url = ha_url.get_url

    def get_url(hass: HomeAssistant, **options: Any) -> str:
        if options.get("require_cloud"):
            return "https://panel-home.example.com/"
        return core_get_url(hass, **options)

    monkeypatch.setattr(ha_url, "get_url", get_url)
    monkeypatch.setattr(
        cloud, "async_remote_ui_url", lambda hass: "https://abc123.ui.nabu.casa"
    )
    hass.config.components.add("cloud")
    hass.config.internal_url = "http://ha.local:8123"
    hass.config.external_url = None
    hass.config.api = SimpleNamespace(local_ip="192.0.2.50", port=8123, use_ssl=False)
    client = await hass_ws_client(hass, hass_read_only_access_token)
    reply = await _send(client, _hello())
    assert reply["success"], reply
    assert reply["result"]["connection"]["urls"] == [
        "http://ha.local:8123",
        "http://192.0.2.50:8123",
        "https://panel-home.example.com",
        "https://abc123.ui.nabu.casa",
    ]


async def test_a_panel_that_never_signs_in_says_so_until_its_hello(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Answering polls without a session is not online: the owner is told.

    A fresh panel whose Home Assistant sign-in never finished answers its
    health but sends no hello, so its device card stays at the static
    entities and its sidebar page never loads.
    """
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    status = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_status"
    )
    assert status is not None
    issue_id = f"not_signed_in_{entry.entry_id}"
    registry = ir.async_get(hass)
    assert hass.states.get(status).state == "online"

    freezer.tick(timedelta(minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    # Inside the grace a panel that is still signing in is left alone.
    assert hass.states.get(status).state == "online"
    assert registry.async_get_issue(DOMAIN, issue_id) is None

    freezer.tick(timedelta(minutes=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert hass.states.get(status).state == "not_signed_in"
    issue = registry.async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    # A failure Repair offers Ask the developer through its flow.
    assert issue.is_fixable and not issue.is_persistent
    assert issue.translation_key == "not_signed_in"
    assert_repair_links(issue)

    client = await hass_ws_client(hass, hass_read_only_access_token)
    await _open(client)
    await hass.async_block_till_done()

    assert registry.async_get_issue(DOMAIN, issue_id) is None
    assert hass.states.get(status).state == "online"


async def test_a_panel_whose_session_stays_lost_is_reported_again(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A panel that connected once and then stays away is reported, as at setup.

    A short drop is a recovered fault and raises nothing; a panel that answers
    its polls and has not reconnected for the whole not-connected grace (a
    firewall change, say) is in the same state as one that never connected.
    """
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    status = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_status"
    )
    assert status is not None
    issue_id = f"not_signed_in_{entry.entry_id}"
    registry = ir.async_get(hass)

    # Connected for longer than the grace, so only the drop can start it.
    freezer.tick(timedelta(minutes=5))
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await _open(client)
    await hass.async_block_till_done()
    await client.close()
    await hass.async_block_till_done()

    freezer.tick(timedelta(minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert registry.async_get_issue(DOMAIN, issue_id) is None

    freezer.tick(timedelta(minutes=1, seconds=30))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert registry.async_get_issue(DOMAIN, issue_id) is not None
    assert hass.states.get(status).state == "not_signed_in"

    client = await hass_ws_client(hass, hass_read_only_access_token)
    await _open(client)
    await hass.async_block_till_done()
    assert registry.async_get_issue(DOMAIN, issue_id) is None
    assert hass.states.get(status).state == "online"
