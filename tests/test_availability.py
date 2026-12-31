"""Availability is the union of the outbound poll and the inbound session.

A panel that is talking to Home Assistant is connected, whatever a poll of
the address stored for it says. These tests pin that invariant, the address
repair that follows from it, and the one thing that must not follow: a panel
with neither a session nor an answering address is still unavailable.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable
from dataclasses import replace
from datetime import timedelta
from ipaddress import ip_address
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS, EVENT_STATE_CHANGED, STATE_UNAVAILABLE
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.helpers.translation import (
    async_get_translations,
    async_translate_state,
)
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant import core_http_bindings, transport_protocol
from custom_components.panel_assistant.address import (
    ISSUE_PANEL_ADDRESS_UNREACHABLE,
    ISSUE_PANEL_ADDRESS_UNVERIFIED,
    address_issue_id,
    session_candidate,
    session_candidates,
)
from custom_components.panel_assistant.client import (
    HaPaneldClient,
    PanelAddress,
    normalize_address,
)
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import CONF_TRANSPORT_USER_ID, DOMAIN
from custom_components.panel_assistant.transport_sessions import async_get_sessions

from .test_transport import (
    DID,
    HEALTH,
    OTHER_DID,
    STATUS,
    WsClientFactory,
    _hello,
    _open,
    _send,
)

STATUS_ENTITY = "sensor.alpha_status"
UPDATE_ENTITY = "update.alpha_panel_assistant_update"
STORED = "panel.local"
MOVED = "192.0.2.9"
# The add flow pins install targets to the installer's LAN ranges, so the
# address a person types for a moved panel is a private one.
LAN = "192.168.1.29"


def _health_by_host(
    answers: dict[str, Any],
) -> Callable[[HaPaneldClient], Any]:
    """Answer a health read by the address the client polls, like a network."""

    async def _get_health(self: HaPaneldClient) -> Any:
        answer = answers[self.address.host]
        if isinstance(answer, Exception):
            raise answer
        return answer

    return _get_health


async def _load(
    hass: HomeAssistant,
    user_id: str,
    unique_id: str | None = None,
    address: str = STORED,
    health: Any = None,
) -> MockConfigEntry:
    """Load one bound panel entry whose stored address answers."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        title="alpha",
        data={CONF_ADDRESS: address, CONF_TRANSPORT_USER_ID: user_id},
        unique_id=unique_id,
    )
    config_entry.add_to_hass(hass)
    executor = SimpleNamespace(
        async_reconcile_entry=AsyncMock(),
    )
    with (
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
            # Read at call time: a test may patch this module's HEALTH.
            AsyncMock(return_value=HEALTH if health is None else health),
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
    return config_entry


@pytest.fixture
async def entry(
    hass: HomeAssistant, hass_read_only_user: Any
) -> AsyncGenerator[MockConfigEntry]:
    """One loaded, bound panel entry."""
    yield await _load(hass, hass_read_only_user.id)


async def _connect(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    token: str,
    entry: MockConfigEntry,
    remote: str | None = MOVED,
    protocol: dict[str, int] | None = None,
    *,
    http_port: int | None = None,
) -> Any:
    """Open the panel's session, connecting from the given address."""
    # The test socket connects from loopback; the panel connects from wherever
    # it is, which is what the address repair reads from the first hello on.
    original_init = ActiveConnection.__init__

    def _init(self: ActiveConnection, *args: Any, **kwargs: Any) -> None:
        original_init(self, *args, **kwargs)
        self.remote = remote

    with patch.object(ActiveConnection, "__init__", _init):
        client = await hass_ws_client(hass, token)
    hello: dict[str, Any] = {"protocol": protocol} if protocol else {}
    if http_port is not None:
        hello["http_port"] = http_port
    await _open(client, **hello)
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    assert session.remote == remote
    return client


@pytest.mark.parametrize("reason", ["update", "settings", "recovery", "reboot"])
async def test_restart_notice_tracks_session_return_and_keeps_entities_available(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    reason: str,
) -> None:
    client = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        entry,
        protocol={"min": 5, "max": 5},
    )
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    await client.send_json_auto_id(
        {
            "type": "panel_assistant/restart_notice",
            "session": session.token,
            "scope": "app",
            "reason": reason,
            "expected_back_ms": 45000,
        }
    )
    reply = await client.receive_json()
    assert reply["success"], reply
    await hass.async_block_till_done()
    state = hass.states.get(STATUS_ENTITY)
    assert state is not None and state.state == f"restarting_{reason}"
    assert state.attributes["scope"] == "app"
    assert state.attributes["reason"] == reason
    assert state.attributes["expected_back_ms"] == 45000
    assert _state(hass, UPDATE_ENTITY) != STATE_UNAVAILABLE
    admin = await hass_ws_client(hass)
    await admin.send_json_auto_id({"type": "panel_assistant/embed_panels"})
    listed = await admin.receive_json()
    assert listed["success"], listed
    assert listed["result"]["panels"][0]["state"] == "restarting"
    assert listed["result"]["panels"][0]["reason"] == reason

    # The old socket goes away before the replacement appears.
    await client.close()
    await hass.async_block_till_done()
    assert _state(hass, STATUS_ENTITY) == f"restarting_{reason}"
    await _connect(hass, hass_ws_client, hass_read_only_access_token, entry)
    await hass.async_block_till_done()
    assert _state(hass, STATUS_ENTITY) == "online"


@pytest.mark.parametrize("reason", ["update", "settings", "recovery", "reboot"])
async def test_restart_status_uses_home_assistants_registered_state_translation(
    hass: HomeAssistant, entry: MockConfigEntry, reason: str
) -> None:
    """HA resolves the displayed label from the unchanged raw reason."""
    async_get_sessions(hass).set_restart_notice(entry.entry_id, "app", reason, 45000)
    await hass.async_block_till_done()
    state = hass.states.get(STATUS_ENTITY)
    assert state is not None
    registered = er.async_get(hass).async_get(STATUS_ENTITY)
    assert registered is not None
    assert registered.translation_key == "status"
    original_language = hass.config.language
    try:
        for language in ("en", "de", "es", "fr", "it", "zh-Hans"):
            await async_get_translations(hass, language, "entity", {DOMAIN})
            hass.config.language = language
            translated = async_translate_state(
                hass,
                state.state,
                "sensor",
                registered.platform,
                registered.translation_key,
                state.attributes.get("device_class"),
            )
            if language == "en":
                assert translated == f"Restarting ({reason})"
            else:
                assert translated not in {state.state, f"Restarting ({reason})"}
            assert state.attributes["reason"] == reason
            assert state.attributes["expected_back_ms"] == 45000
    finally:
        hass.config.language = original_language
        async_get_sessions(hass).clear_restart_notice(entry.entry_id)


async def test_http_restart_fallback_clears_when_health_returns(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    restarting = replace(HEALTH, restart=("panel", "reboot", 45000))
    with (
        patch.object(
            HaPaneldClient, "async_get_health", AsyncMock(return_value=restarting)
        ),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
        ),
    ):
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
    state = hass.states.get(STATUS_ENTITY)
    assert state is not None and state.state == "restarting_reboot"
    assert state.attributes["scope"] == "panel"
    assert state.attributes["reason"] == "reboot"
    await _poll(hass, entry, {STORED: HEALTH})
    assert _state(hass, STATUS_ENTITY) == "online"


async def test_restart_notice_requires_bounded_schema(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    client = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        entry,
        protocol={"min": 5, "max": 5},
    )
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    request = {
        "type": "panel_assistant/restart_notice",
        "session": session.token,
        "scope": "app",
        "reason": "recovery",
        "expected_back_ms": 1,
    }
    for change in (
        {"scope": "other"},
        {"reason": "arbitrary"},
        {"expected_back_ms": True},
        {"expected_back_ms": 300_001},
        {"session": "wrong"},
    ):
        await client.send_json_auto_id({**request, **change})
        refused = await client.receive_json()
        assert not refused["success"]
        assert _state(hass, STATUS_ENTITY) in {"online", "connected"}
    await client.send_json_auto_id(request)
    assert (await client.receive_json())["success"]


async def test_restart_notice_expires_to_unavailable_without_a_return(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A vanished panel remains Restarting only for its announced window."""
    client = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        entry,
        remote=None,
        protocol={"min": 5, "max": 5},
    )
    await _poll(hass, entry, {STORED: CannotConnectError()})
    assert _state(hass, STATUS_ENTITY) == "connected"
    assert _state(hass, UPDATE_ENTITY) != STATE_UNAVAILABLE

    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    await client.send_json_auto_id(
        {
            "type": "panel_assistant/restart_notice",
            "session": session.token,
            "scope": "panel",
            "reason": "reboot",
            # Long enough that no loaded host reaches it before the fake clock does.
            "expected_back_ms": 60_000,
        }
    )
    assert (await client.receive_json())["success"]
    await client.close()
    await hass.async_block_till_done()
    assert _state(hass, STATUS_ENTITY) == "restarting_reboot"
    assert hass.states.get(STATUS_ENTITY).attributes["reason"] == "reboot"
    assert _state(hass, UPDATE_ENTITY) == STATE_UNAVAILABLE

    admin = await hass_ws_client(hass)
    await admin.send_json_auto_id({"type": "panel_assistant/embed_panels"})
    listed = await admin.receive_json()
    assert listed["success"]
    assert listed["result"]["panels"][0]["state"] == "restarting"
    assert listed["result"]["panels"][0]["reason"] == "reboot"

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    await hass.async_block_till_done()
    assert _state(hass, STATUS_ENTITY) == STATE_UNAVAILABLE
    await admin.send_json_auto_id({"type": "panel_assistant/embed_panels"})
    listed = await admin.receive_json()
    assert listed["success"]
    assert listed["result"]["panels"][0]["state"] == "unreachable"


async def test_a_panel_back_from_a_long_reboot_is_never_unavailable(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """The status goes from Restarting to Connected with nothing in between."""
    client = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        entry,
        remote=None,
        protocol={"min": 5, "max": 5},
    )
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    for sync in ("full_begin", "full_end"):
        reply = await _send(
            client,
            {
                "type": "panel_assistant/report_state",
                "session": session.token,
                "sync": sync,
                "observations": [],
            },
        )
        assert reply["success"], reply
    reply = await _send(
        client,
        {
            "type": "panel_assistant/restart_notice",
            "session": session.token,
            "scope": "panel",
            "reason": "reboot",
            "expected_back_ms": 120_000,
        },
    )
    assert reply["success"], reply
    await client.close()
    await hass.async_block_till_done()

    written: list[str] = []

    @callback
    def _record(event: Event[EventStateChangedData]) -> None:
        new_state = event.data["new_state"]
        if new_state is not None and event.data["entity_id"] == STATUS_ENTITY:
            written.append(new_state.state)

    with patch.object(
        HaPaneldClient,
        "async_get_health",
        _health_by_host({STORED: CannotConnectError()}),
    ):
        await entry.runtime_data.coordinator.async_refresh()
        # Past the reconnect grace, but inside the announced restart.
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
        await hass.async_block_till_done()
        assert _state(hass, UPDATE_ENTITY) == STATE_UNAVAILABLE
        assert _state(hass, STATUS_ENTITY) == "restarting_reboot"

        hass.bus.async_listen(EVENT_STATE_CHANGED, _record)
        await _connect(
            hass, hass_ws_client, hass_read_only_access_token, entry, remote=None
        )
        await hass.async_block_till_done()

    assert STATE_UNAVAILABLE not in written, written
    assert _state(hass, STATUS_ENTITY) == "connected"


async def _poll(
    hass: HomeAssistant, entry: MockConfigEntry, answers: dict[str, Any]
) -> None:
    """Run one poll against a network that answers per address."""
    with (
        patch.object(HaPaneldClient, "async_get_health", _health_by_host(answers)),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
        ),
    ):
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()


def _state(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    assert state is not None
    return state.state


def _issue(hass: HomeAssistant, entry: MockConfigEntry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, address_issue_id(entry.entry_id))


# ---------------------------------------------------------------------------
# The union.


async def test_failed_poll_with_a_live_session_stays_available(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A panel holding an open session is connected, whatever the poll says."""
    await _connect(hass, hass_ws_client, hass_read_only_access_token, entry, None)
    assert _state(hass, STATUS_ENTITY) == "online"

    await _poll(hass, entry, {STORED: CannotConnectError()})

    coordinator = entry.runtime_data.coordinator
    assert not coordinator.last_update_success
    assert coordinator.connected
    assert coordinator.available
    assert _state(hass, STATUS_ENTITY) == "connected"
    assert _state(hass, UPDATE_ENTITY) != STATE_UNAVAILABLE
    attributes = hass.states.get(STATUS_ENTITY).attributes
    assert attributes["reachable"] is False
    assert attributes["connected"] is True
    admin = await hass_ws_client(hass)
    await admin.send_json_auto_id({"type": "panel_assistant/embed_panels"})
    reply = await admin.receive_json()
    assert reply["success"]
    assert reply["result"]["panels"][0]["state"] == "reachable"


async def test_successful_poll_without_a_session_is_available(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """The outbound poll alone still answers, as it always has."""
    coordinator = entry.runtime_data.coordinator
    assert coordinator.last_update_success
    assert not coordinator.connected
    assert coordinator.available
    assert _state(hass, STATUS_ENTITY) == "online"
    assert _state(hass, UPDATE_ENTITY) != STATE_UNAVAILABLE
    attributes = hass.states.get(STATUS_ENTITY).attributes
    assert attributes["reachable"] is True
    assert attributes["connected"] is False


async def test_neither_poll_nor_session_is_unavailable(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """A panel nothing can reach is unavailable; nothing became permanent."""
    await _poll(hass, entry, {STORED: CannotConnectError()})

    coordinator = entry.runtime_data.coordinator
    assert not coordinator.last_update_success
    assert not coordinator.connected
    assert not coordinator.available
    assert _state(hass, STATUS_ENTITY) == STATE_UNAVAILABLE
    assert _state(hass, UPDATE_ENTITY) == STATE_UNAVAILABLE
    # No session means nothing to report beyond the failed poll itself.
    assert _issue(hass, entry) is None


async def test_session_ending_while_the_poll_fails_takes_the_panel_unavailable(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Availability follows the session at once, not at the next poll."""
    client = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, entry, None
    )
    await _poll(hass, entry, {STORED: CannotConnectError()})
    assert _state(hass, STATUS_ENTITY) == "connected"

    await client.close()
    await hass.async_block_till_done()

    assert _state(hass, STATUS_ENTITY) == STATE_UNAVAILABLE


async def test_session_opening_while_the_poll_fails_polls_at_once(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A panel connecting is the moment its address can be repaired."""
    await _poll(hass, entry, {STORED: CannotConnectError()})
    assert _state(hass, STATUS_ENTITY) == STATE_UNAVAILABLE

    with (
        patch.object(
            HaPaneldClient,
            "async_get_health",
            _health_by_host({STORED: CannotConnectError(), "192.0.2.80": HEALTH}),
        ),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
        ),
    ):
        await _connect(
            hass, hass_ws_client, hass_read_only_access_token, entry, "192.0.2.80"
        )
        await hass.async_block_till_done()

    # The session alone made the panel available; the poll it triggered then
    # adopted the address the panel connected from.
    assert entry.runtime_data.coordinator.last_update_success
    assert entry.data[CONF_ADDRESS] == "192.0.2.80"
    assert _state(hass, STATUS_ENTITY) == "online"


# ---------------------------------------------------------------------------
# Address repair from the session.


async def test_session_address_is_adopted_after_identity_verification(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """The address a connected panel talks from replaces a dead stored one."""
    await _connect(hass, hass_ws_client, hass_read_only_access_token, entry)

    await _poll(hass, entry, {STORED: CannotConnectError(), MOVED: HEALTH})

    assert entry.data[CONF_ADDRESS] == MOVED
    assert entry.runtime_data.client.address == normalize_address(MOVED)
    assert entry.runtime_data.coordinator.last_update_success
    assert _state(hass, STATUS_ENTITY) == "online"
    assert _issue(hass, entry) is None
    # The entry was written, not reloaded: the session survived its repair.
    assert async_get_sessions(hass).get(entry.entry_id) is not None
    assert entry.state is ConfigEntryState.LOADED


async def test_the_device_card_links_to_its_sidebar_before_and_after_an_address_move(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """The registry link selects the same panel regardless of its LAN address."""
    card = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    assert card is not None
    assert card.configuration_url == f"homeassistant://panel-assistant/{entry.entry_id}"

    await _connect(hass, hass_ws_client, hass_read_only_access_token, entry)
    await _poll(hass, entry, {STORED: CannotConnectError(), MOVED: HEALTH})

    card = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    assert card is not None
    assert card.configuration_url == f"homeassistant://panel-assistant/{entry.entry_id}"
    assert entry.state is ConfigEntryState.LOADED


async def test_the_poll_that_adopts_an_address_reads_status_there_too(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """The entry write moves the running client before the same poll goes on."""
    await _connect(hass, hass_ws_client, hass_read_only_access_token, entry)
    polled: list[str] = []

    async def _get_status(self: HaPaneldClient, **_kwargs: Any) -> Any:
        polled.append(self.address.host)
        return STATUS

    with (
        patch.object(
            HaPaneldClient,
            "async_get_health",
            _health_by_host({STORED: CannotConnectError(), MOVED: HEALTH}),
        ),
        patch.object(HaPaneldClient, "async_get_status", _get_status),
    ):
        await entry.runtime_data.coordinator.async_refresh()

    assert polled == [MOVED]


@pytest.mark.parametrize(
    "answer",
    [
        replace(HEALTH, discovery_id=OTHER_DID),
        replace(HEALTH, discovery_id=None),
        CannotConnectError(),
    ],
    ids=["another_panel", "no_identity", "no_answer"],
)
async def test_unverified_session_address_is_refused_and_reported(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    answer: Any,
) -> None:
    """An address that does not answer as this panel is never written."""
    await _connect(hass, hass_ws_client, hass_read_only_access_token, entry)

    await _poll(hass, entry, {STORED: CannotConnectError(), MOVED: answer})

    assert entry.data[CONF_ADDRESS] == STORED
    assert entry.runtime_data.client.address == normalize_address(STORED)
    issue = _issue(hass, entry)
    assert issue is not None
    assert issue.translation_key == ISSUE_PANEL_ADDRESS_UNVERIFIED
    assert issue.translation_placeholders == {
        "panel": "alpha",
        "address": STORED,
        "session_address": MOVED,
        "integration_url": "/config/integrations/integration/panel_assistant",
        # Its flow, which offers Ask the developer, links its help too.
        "learn_more_url": issue.learn_more_url,
    }
    # Refused is not unavailable: the panel is still connected.
    assert _state(hass, STATUS_ENTITY) == "connected"
    assert _state(hass, UPDATE_ENTITY) != STATE_UNAVAILABLE


@pytest.mark.parametrize(
    ("http_port", "checked_address"),
    [(None, MOVED), (8890, STORED)],
    ids=["other-host", "same-host-reported-port"],
)
async def test_a_blocked_panel_is_not_told_it_moved(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    http_port: int | None,
    checked_address: str,
) -> None:
    """Tell the owner what was checked, even when only the port differs."""
    with patch.object(
        HaPaneldClient, "async_get_health", AsyncMock(side_effect=CannotConnectError())
    ):
        await _connect(
            hass,
            hass_ws_client,
            hass_read_only_access_token,
            entry,
            http_port=http_port,
        )
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()

    assert _state(hass, STATUS_ENTITY) == "connected"
    issue = _issue(hass, entry)
    assert issue is not None
    assert issue.translation_key == ISSUE_PANEL_ADDRESS_UNVERIFIED
    texts = await async_get_translations(hass, "en", "issues", {DOMAIN})
    prefix = f"component.{DOMAIN}.issues.{issue.translation_key}"
    placeholders = issue.translation_placeholders or {}
    title = texts[f"{prefix}.title"].format(**placeholders)
    opening, steps = (
        texts[f"{prefix}.fix_flow.step.init.description"]
        .format(**placeholders)
        .split("\n1. ", 1)
    )
    assert "moved" not in title
    assert STORED in title and f"also checked {checked_address}" in title
    assert STORED in opening and f"also checked {checked_address}" in opening
    assert "same address with a different port" in opening
    first, remaining = steps.split("\n2. ", 1)
    firewall, readd = remaining.split("\n3. ", 1)
    assert "powered on" in first and "current network address" in first
    assert "Home Assistant to connect to the panel on TCP port 8888" in firewall
    assert "If the address has changed" in readd and "add the panel again" in readd


@pytest.mark.parametrize(
    "remote", [None, "8.8.8.8", "proxy.example"], ids=["unknown", "public", "name"]
)
async def test_session_without_a_usable_address_is_reported_as_unreachable(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    remote: str | None,
) -> None:
    """Connected but unreachable is said as exactly that, never as unavailable."""
    await _connect(hass, hass_ws_client, hass_read_only_access_token, entry, remote)

    await _poll(hass, entry, {STORED: CannotConnectError()})

    assert entry.data[CONF_ADDRESS] == STORED
    issue = _issue(hass, entry)
    assert issue is not None
    assert issue.translation_key == ISSUE_PANEL_ADDRESS_UNREACHABLE
    assert issue.translation_placeholders == {
        "panel": "alpha",
        "address": STORED,
        "session_address": remote or STORED,
        "integration_url": "/config/integrations/integration/panel_assistant",
        # Its flow, which offers Ask the developer, links its help too.
        "learn_more_url": issue.learn_more_url,
    }
    assert _state(hass, STATUS_ENTITY) == "connected"


async def test_address_report_clears_when_the_stored_address_answers(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A transient outbound fault leaves nothing behind once it passes."""
    await _connect(hass, hass_ws_client, hass_read_only_access_token, entry, None)
    await _poll(hass, entry, {STORED: CannotConnectError()})
    assert _issue(hass, entry) is not None

    await _poll(hass, entry, {STORED: HEALTH})

    assert _issue(hass, entry) is None
    assert _state(hass, STATUS_ENTITY) == "online"


@pytest.mark.parametrize(
    ("remote", "stored", "expected"),
    [
        ("192.0.2.9", "panel.local", "192.0.2.9"),
        ("192.0.2.9", "panel.local:8889", "192.0.2.9:8889"),
        ("::ffff:192.0.2.9", "panel.local", "192.0.2.9"),
        ("fd00::9", "panel.local", "[fd00::9]"),
        ("100.64.1.9", "panel.local", "100.64.1.9"),
        ("192.0.2.9", "192.0.2.9", None),
        ("192.0.2.9", "192.0.2.9:8888", None),
        ("8.8.8.8", "panel.local", None),
        ("fe80::1%eth0", "panel.local", None),
        ("fe80::1", "panel.local", None),
        ("127.0.0.1", "panel.local", None),
        ("::1", "panel.local", None),
        ("169.254.10.9", "panel.local", None),
        ("::ffff:169.254.10.9", "panel.local", None),
        ("proxy.example", "panel.local", None),
        ("", "panel.local", None),
        (None, "panel.local", None),
    ],
)
def test_session_candidate(
    remote: str | None, stored: str, expected: str | None
) -> None:
    """Only a literal, non-public peer at the stored port is a candidate."""
    candidate = session_candidate(remote, normalize_address(stored))
    if expected is None:
        assert candidate is None
    else:
        assert isinstance(candidate, PanelAddress)
        assert candidate.stored_value == expected


@pytest.mark.parametrize(
    "host", ["127.0.0.1", "::1", "169.254.10.9", "fe80::1", "0.0.0.0", "224.0.0.1"]
)
def test_unusable_address_rejected_by_every_caller(host: str) -> None:
    """One rule: the session, the hello and Core's binds refuse the same addresses."""
    stored = normalize_address("panel.local")
    candidates = session_candidates(host, stored, (host, "192.0.2.9"))
    assert [c.stored_value for c in candidates] == ["192.0.2.9"]
    with pytest.raises(vol.Invalid):
        transport_protocol._interface_address(host)
    assert not core_http_bindings.is_private_panel_address(ip_address(host))
    assert core_http_bindings.is_private_panel_address(ip_address("192.0.2.9"))


async def _load_offline(
    hass: HomeAssistant, user_id: str, unique_id: str | None
) -> MockConfigEntry:
    """Load one bound panel entry whose stored address does not answer."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        title="alpha",
        data={
            CONF_ADDRESS: STORED,
            CONF_TRANSPORT_USER_ID: user_id,
            "installation_identity": True,
        },
        unique_id=unique_id,
    )
    config_entry.add_to_hass(hass)
    with (
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
            AsyncMock(side_effect=CannotConnectError),
        ),
        patch(
            "custom_components.panel_assistant.async_resume_loaded_install_jobs",
            AsyncMock(return_value=()),
        ),
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED
    return config_entry


async def test_panel_connecting_after_a_restart_with_a_dead_address_recovers(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """The case a restart makes: nothing has answered since the entry loaded.

    The entry loads with no snapshot and unavailable entities, accepts the
    panel's hello on its recorded identity, becomes available on the session
    alone, and adopts the address the panel connected from once health there
    proves the same identity.
    """
    entry = await _load_offline(hass, hass_read_only_user.id, DID)
    assert _state(hass, STATUS_ENTITY) == STATE_UNAVAILABLE
    assert _state(hass, UPDATE_ENTITY) == STATE_UNAVAILABLE

    with (
        patch.object(
            HaPaneldClient,
            "async_get_health",
            _health_by_host({STORED: CannotConnectError(), "192.0.2.80": HEALTH}),
        ),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
        ),
    ):
        await _connect(
            hass, hass_ws_client, hass_read_only_access_token, entry, "192.0.2.80"
        )
        await hass.async_block_till_done()

    assert entry.data[CONF_ADDRESS] == "192.0.2.80"
    assert entry.runtime_data.coordinator.data is not None
    assert _state(hass, STATUS_ENTITY) == "online"
    assert _state(hass, UPDATE_ENTITY) != STATE_UNAVAILABLE
    assert _issue(hass, entry) is None


async def _hello_on_an_older_protocol(
    hass: HomeAssistant,
    client: Any,
    entry: MockConfigEntry,
    channels: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Send the hello of an app too old for a session, from wherever it now is."""
    old_health = replace(HEALTH, protocol=(4, 4))
    with (
        patch.object(
            HaPaneldClient,
            "async_get_health",
            _health_by_host(
                {
                    STORED: CannotConnectError(),
                    MOVED: old_health,
                    "192.0.2.80": CannotConnectError(),
                }
            ),
        ),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
        ),
    ):
        response = await _send(
            client,
            _hello(protocol={"min": 4, "max": 4}, addresses=[MOVED])
            | ({} if channels is None else {"channels": channels}),
        )
        await hass.async_block_till_done()
    return response


# Released 0.9.x apps on camera panels still describe the snapshot as an image.
CAMERA_SNAPSHOT_IMAGE = {
    "channel": "camera_snapshot",
    "platform": "image",
    "translation_key": "camera_snapshot",
    "unique_suffix": "camera_snapshot",
    "entity_category": None,
    "enabled_default": True,
}


@pytest.mark.parametrize(
    "channels", [None, [CAMERA_SNAPSHOT_IMAGE]], ids=["default", "image_snapshot"]
)
async def test_panel_too_old_for_a_session_is_followed_to_its_new_address(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    channels: list[dict[str, Any]] | None,
) -> None:
    """A refused hello still says where the panel is, so the poll can reach it.

    Its app speaks an older protocol, so it gets no session and is served over
    HTTP: status, the Repair naming the app it needs, and the update that
    installs it. When its address changed, only its hello knows the new one.
    """
    entry = await _load_offline(hass, hass_read_only_user.id, DID)
    client = await hass_ws_client(hass, hass_read_only_access_token)

    response = await _hello_on_an_older_protocol(hass, client, entry, channels)

    assert response["error"]["code"] == "protocol_unsupported"
    assert async_get_sessions(hass).get(entry.entry_id) is None
    assert entry.data[CONF_ADDRESS] == MOVED
    assert _state(hass, STATUS_ENTITY) == "online"
    assert _state(hass, UPDATE_ENTITY) != STATE_UNAVAILABLE


async def test_refused_hello_from_another_account_moves_nothing(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """Only the account bound to the panel may point its entry somewhere new."""
    entry = await _load_offline(hass, hass_read_only_user.id, DID)
    client = await hass_ws_client(hass, hass_access_token)

    response = await _hello_on_an_older_protocol(hass, client, entry)

    assert response["error"]["code"] == "protocol_unsupported"
    assert entry.data[CONF_ADDRESS] == STORED
    assert _state(hass, STATUS_ENTITY) == STATE_UNAVAILABLE


@pytest.mark.parametrize("hold_read", [False, True], ids=["before_poll", "held_read"])
async def test_unrelated_refused_hello_does_not_divert_reinstalled_panel_recovery(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    hold_read: bool,
) -> None:
    """An unrelated panel's hello cannot erase the moved reinstall's address."""
    legacy_did = "f" * 64
    old_health = replace(HEALTH, legacy_discovery_id=legacy_did)
    with patch(f"{__name__}.HEALTH", old_health):
        entry = await _load(hass, hass_read_only_user.id)
    original_entry_id = entry.entry_id
    entity_ids = {
        item.entity_id
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }
    moved_health = replace(old_health, discovery_id=OTHER_DID)
    unrelated_did = "a" * 64
    unrelated_address = "192.0.2.77"
    unrelated_health = replace(
        HEALTH, discovery_id=unrelated_did, legacy_discovery_id="0" * 64
    )
    entered, release = asyncio.Event(), asyncio.Event()

    async def _get_health(client: HaPaneldClient) -> Any:
        if client.address.host == STORED:
            entered.set()
            if hold_read:
                await release.wait()
            raise CannotConnectError()
        if client.address.host == MOVED:
            return moved_health
        if client.address.host == unrelated_address:
            return unrelated_health
        raise CannotConnectError()

    coordinator = entry.runtime_data.coordinator
    client = await hass_ws_client(hass, hass_read_only_access_token)
    other_client = await hass_ws_client(hass, hass_read_only_access_token)
    with (
        patch.object(HaPaneldClient, "async_get_health", _get_health),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
        ),
        # Inspect this poll's result; queued retries must not conceal its failure.
        patch.object(coordinator, "async_request_refresh", AsyncMock()),
    ):
        poll = asyncio.create_task(coordinator.async_refresh()) if hold_read else None
        if hold_read:
            async with asyncio.timeout(5):
                await entered.wait()
        for socket, did, address in (
            (client, OTHER_DID, MOVED),
            (other_client, unrelated_did, unrelated_address),
        ):
            response = await _send(socket, _hello(did=did, addresses=[address]))
            assert response["error"]["code"] == "unknown_panel"
        release.set()
        async with asyncio.timeout(5):
            if poll is not None:
                await poll
            else:
                await coordinator.async_refresh()
        await hass.async_block_till_done()

    assert entry.data[CONF_ADDRESS] == MOVED
    assert entry.unique_id == OTHER_DID
    assert entry.entry_id == original_entry_id
    assert entry.data["legacy_did"] == legacy_did
    assert {
        item.entity_id
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    } == entity_ids
    assert async_get_sessions(hass).get(entry.entry_id) is None
    assert _state(hass, STATUS_ENTITY) == "online"


async def test_panel_connecting_to_an_unread_entry_is_available_before_any_poll(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """With no snapshot at all, the session is still enough to be available."""
    entry = await _load_offline(hass, hass_read_only_user.id, DID)

    with patch.object(
        HaPaneldClient,
        "async_get_health",
        _health_by_host(
            {STORED: CannotConnectError(), "192.0.2.80": CannotConnectError()}
        ),
    ):
        await _connect(
            hass, hass_ws_client, hass_read_only_access_token, entry, "192.0.2.80"
        )
        await hass.async_block_till_done()

    assert entry.runtime_data.coordinator.data is None
    assert _state(hass, STATUS_ENTITY) == "connected"
    assert _state(hass, UPDATE_ENTITY) != STATE_UNAVAILABLE
    state = hass.states.get(UPDATE_ENTITY)
    assert state is not None
    assert state.attributes["installed_version"] is None
    # The address it connected from answered nothing, so it was not adopted.
    issue = _issue(hass, entry)
    assert issue is not None
    assert issue.translation_key == ISSUE_PANEL_ADDRESS_UNVERIFIED


async def test_entry_added_by_address_learns_its_identity_from_health(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    """A manual entry records the identity its panel reports, once."""
    entry = await _load(hass, hass_read_only_user.id)

    assert entry.unique_id == DID

    # Another panel's identity is never taken over an entry that has one.
    await _poll(hass, entry, {STORED: replace(HEALTH, discovery_id=OTHER_DID)})
    assert entry.unique_id == DID


async def test_identity_another_entry_holds_is_not_learned(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    """Two entries reporting one identity leave the second without it."""
    first = await _load(hass, hass_read_only_user.id)
    assert first.unique_id == DID
    second = MockConfigEntry(
        domain=DOMAIN,
        title="beta",
        data={CONF_ADDRESS: MOVED, CONF_TRANSPORT_USER_ID: hass_read_only_user.id},
    )
    second.add_to_hass(hass)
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
            "custom_components.panel_assistant._async_reconcile_install_receipt",
            AsyncMock(),
        ),
    ):
        assert await hass.config_entries.async_setup(second.entry_id)
        await hass.async_block_till_done()

    assert second.unique_id is None
    assert first.unique_id == DID


async def test_entry_without_reported_identity_learns_nothing(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    """A panel whose health carries no identity leaves the entry as it was."""
    entry = await _load(hass, hass_read_only_user.id)
    await _poll(hass, entry, {STORED: replace(HEALTH, discovery_id=None)})
    assert entry.unique_id == DID


# ---------------------------------------------------------------------------
# Address repair from mDNS.


def _advertisement(host: str) -> ZeroconfServiceInfo:
    address = ip_address(host)
    return ZeroconfServiceInfo(
        ip_address=address,
        ip_addresses=[address],
        port=8888,
        hostname="alpha.local.",
        type="_ha-paneld._tcp.local.",
        name="alpha._ha-paneld._tcp.local.",
        properties={"did": DID},
    )


async def test_known_panel_advertising_a_new_address_updates_the_stored_one(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    """A re-advertised panel repairs its dead address once its identity is proved."""
    entry = await _load(hass, hass_read_only_user.id, unique_id=DID)
    await _poll(hass, entry, {STORED: CannotConnectError()})
    polled: list[str] = []

    async def _get_health(self: HaPaneldClient) -> Any:
        polled.append(self.address.host)
        return HEALTH

    with (
        patch.object(HaPaneldClient, "async_get_health", _get_health),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_ZEROCONF},
            data=_advertisement(MOVED),
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    # Verified at the advertised address before it was written, then polled
    # there by the running entry.
    assert polled == [MOVED, MOVED]
    assert entry.data[CONF_ADDRESS] == MOVED
    assert entry.runtime_data.client.address.host == MOVED
    assert entry.state is ConfigEntryState.LOADED


async def test_known_panel_found_by_its_vendor_announcement_updates_the_stored_one(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    """A moved panel whose app does not announce itself is found by Shelly's name."""
    entry = await _load(hass, hass_read_only_user.id, unique_id=DID)
    await _poll(hass, entry, {STORED: CannotConnectError()})
    address = ip_address(MOVED)
    announcement = ZeroconfServiceInfo(
        ip_address=address,
        ip_addresses=[address],
        port=80,
        hostname="ShellyWallDisplay-00A90B9D900A.local.",
        type="_shelly._tcp.local.",
        name="ShellyWallDisplay-00A90B9D900A._shelly._tcp.local.",
        properties={"app": "WallDisplay", "gen": "2", "ver": "2.5.4"},
    )
    with (
        patch.object(
            HaPaneldClient, "async_get_health", AsyncMock(return_value=HEALTH)
        ),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_ZEROCONF},
            data=announcement,
        )
        await hass.async_block_till_done()

    assert result["reason"] == "already_configured"
    assert entry.data[CONF_ADDRESS] == MOVED
    assert entry.runtime_data.client.address.host == MOVED


@pytest.mark.parametrize(
    "answer",
    [replace(HEALTH, discovery_id=OTHER_DID), CannotConnectError()],
    ids=["another_panel", "no_answer"],
)
async def test_advertised_address_that_fails_verification_is_not_written(
    hass: HomeAssistant, hass_read_only_user: Any, answer: Any
) -> None:
    """The mDNS token alone never moves a configured panel."""
    entry = await _load(hass, hass_read_only_user.id, unique_id=DID)
    health_mock = AsyncMock(
        side_effect=answer if isinstance(answer, Exception) else None,
        return_value=answer,
    )
    with patch(
        "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
        health_mock,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_ZEROCONF},
            data=_advertisement(MOVED),
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "invalid_discovery"
    assert entry.data[CONF_ADDRESS] == STORED


async def test_advertisement_never_moves_a_panel_whose_address_still_answers(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    """The identity and the health line are public; neither redirects a live panel."""
    entry = await _load(hass, hass_read_only_user.id, unique_id=DID)
    health_mock = AsyncMock(return_value=HEALTH)
    with patch(
        "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
        health_mock,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_ZEROCONF},
            data=_advertisement(MOVED),
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_ADDRESS] == STORED
    assert entry.runtime_data.client.address.host == STORED


# A LAN host replaying the panel's public identity and health line.
REPLAY = "192.0.2.66"


async def _advertise(hass: HomeAssistant, host: str) -> Any:
    """Deliver one advertisement for the panel from a host that answers as it."""
    with (
        patch.object(
            HaPaneldClient, "async_get_health", AsyncMock(return_value=HEALTH)
        ),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_ZEROCONF},
            data=_advertisement(host),
        )
        await hass.async_block_till_done()
    return result


async def test_one_failed_poll_does_not_let_an_advertisement_move_a_connected_panel(
    hass: HomeAssistant,
    hass_read_only_user: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A replayed advertisement never takes the address of a panel talking to Core."""
    entry = await _load(hass, hass_read_only_user.id, unique_id=DID)
    await _connect(hass, hass_ws_client, hass_read_only_access_token, entry, None)
    await _poll(hass, entry, {STORED: CannotConnectError()})
    assert not entry.runtime_data.coordinator.last_update_success

    result = await _advertise(hass, REPLAY)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_ADDRESS] == STORED
    assert entry.runtime_data.client.address.host == STORED
    # Refused, not silent: the stored address is reported, and the panel
    # stays available on its session.
    issue = _issue(hass, entry)
    assert issue is not None
    assert issue.translation_key == ISSUE_PANEL_ADDRESS_UNREACHABLE
    assert _state(hass, STATUS_ENTITY) != STATE_UNAVAILABLE


async def test_a_connected_panel_is_moved_by_its_session_not_by_an_advertisement(
    hass: HomeAssistant,
    hass_read_only_user: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """The credentialed session repairs the address; an advertisement cannot."""
    entry = await _load(hass, hass_read_only_user.id, unique_id=DID)
    await _connect(hass, hass_ws_client, hass_read_only_access_token, entry, MOVED)
    # The panel's web server has not answered at its new address yet.
    await _poll(
        hass, entry, {STORED: CannotConnectError(), MOVED: CannotConnectError()}
    )
    issue = _issue(hass, entry)
    assert issue is not None
    assert issue.translation_key == ISSUE_PANEL_ADDRESS_UNVERIFIED

    await _advertise(hass, REPLAY)
    assert entry.data[CONF_ADDRESS] == STORED

    await _poll(
        hass,
        entry,
        {STORED: CannotConnectError(), MOVED: HEALTH, REPLAY: HEALTH},
    )
    assert entry.data[CONF_ADDRESS] == MOVED
    assert entry.runtime_data.client.address.host == MOVED
    assert _issue(hass, entry) is None


async def test_an_advertisement_moves_a_panel_again_once_its_session_has_closed(
    hass: HomeAssistant,
    hass_read_only_user: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Only a live session holds the address; a closed one leaves mDNS to repair it."""
    entry = await _load(hass, hass_read_only_user.id, unique_id=DID)
    client = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, entry, None
    )
    await _poll(hass, entry, {STORED: CannotConnectError()})
    await client.close()
    await hass.async_block_till_done()
    assert not entry.runtime_data.coordinator.connected

    await _advertise(hass, MOVED)

    assert entry.data[CONF_ADDRESS] == MOVED


async def test_adding_a_known_panel_at_a_new_address_repairs_its_entry(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    """Adding the panel again where it now is updates the entry, never duplicates it."""
    entry = await _load(hass, hass_read_only_user.id)
    assert entry.unique_id == DID
    await _poll(hass, entry, {STORED: CannotConnectError()})
    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            AsyncMock(return_value=HEALTH),
        ),
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_status",
            AsyncMock(return_value=STATUS),
        ),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
        ),
    ):
        flow = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        flow = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"next_step_id": "add_panel"}
        )
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {CONF_ADDRESS: LAN}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert [e.entry_id for e in hass.config_entries.async_entries(DOMAIN)] == [
        entry.entry_id
    ]
    assert entry.data[CONF_ADDRESS] == LAN
    assert entry.runtime_data.client.address.host == LAN
    assert entry.unique_id == DID
    assert entry.state is ConfigEntryState.LOADED


async def test_adding_a_panel_by_hand_completes_while_its_discovery_card_is_pending(
    hass: HomeAssistant,
) -> None:
    """A pending discovery of the same panel never refuses the manual add."""
    with patch(
        "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
        AsyncMock(return_value=HEALTH),
    ):
        discovery = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_ZEROCONF},
            data=_advertisement(LAN),
        )
        assert discovery["type"] is FlowResultType.FORM
        assert discovery["step_id"] == "confirm_discovery"

    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            AsyncMock(return_value=HEALTH),
        ),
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
            "custom_components.panel_assistant._async_reconcile_install_receipt",
            AsyncMock(),
        ),
    ):
        flow = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        flow = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"next_step_id": "add_panel"}
        )
        flow = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {CONF_ADDRESS: LAN}
        )
        assert flow["type"] is FlowResultType.MENU, flow
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"next_step_id": "connect_found"}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    assert result["result"].unique_id == DID
    # Core closed the discovery card when the entry was created.
    assert not [
        flow
        for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        if flow["flow_id"] == discovery["flow_id"]
    ]


async def test_a_superseding_hello_never_writes_an_unavailable_state(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A panel that reconnects held a session throughout, and its states say so."""
    await _connect(hass, hass_ws_client, hass_read_only_access_token, entry, None)
    await _poll(hass, entry, {STORED: CannotConnectError()})
    assert _state(hass, STATUS_ENTITY) == "connected"
    written: list[tuple[str, str]] = []

    @callback
    def _record(event: Event[EventStateChangedData]) -> None:
        new_state = event.data["new_state"]
        if new_state is not None and event.data["entity_id"] in (
            STATUS_ENTITY,
            UPDATE_ENTITY,
        ):
            written.append((event.data["entity_id"], new_state.state))

    hass.bus.async_listen(EVENT_STATE_CHANGED, _record)
    with patch.object(
        HaPaneldClient,
        "async_get_health",
        _health_by_host({STORED: CannotConnectError()}),
    ):
        await _connect(hass, hass_ws_client, hass_read_only_access_token, entry, None)
        await hass.async_block_till_done()

    assert STATE_UNAVAILABLE not in [state for _entity_id, state in written], written
    assert _state(hass, STATUS_ENTITY) == "connected"


async def test_known_panel_advertising_its_stored_address_changes_nothing(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    """A panel where it already is is not contacted for its advertisement."""
    entry = await _load(hass, hass_read_only_user.id, unique_id=DID, address=MOVED)
    health_mock = AsyncMock(return_value=HEALTH)
    with patch(
        "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
        health_mock,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_ZEROCONF},
            data=_advertisement(MOVED),
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    health_mock.assert_not_awaited()
    assert entry.data[CONF_ADDRESS] == MOVED


async def test_reported_secondary_address_recovers_panel_behind_router(
    hass, entry, hass_ws_client, hass_read_only_access_token
):
    """A failed primary address falls back to the panel's verified secondary."""
    primary, secondary, router = "192.168.4.20", "192.168.5.20", "192.168.4.1"
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await _open(client, addresses=[primary, secondary])
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    session.remote = router
    card = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    assert card is not None
    card_id, entry_id = card.id, entry.entry_id

    await _poll(
        hass,
        entry,
        {
            STORED: CannotConnectError(),
            primary: CannotConnectError(),
            secondary: HEALTH,
            router: replace(HEALTH, discovery_id=OTHER_DID),
        },
    )

    assert entry.data[CONF_ADDRESS] == secondary
    assert entry.runtime_data.client.address == normalize_address(secondary)
    assert entry.runtime_data.coordinator.last_update_success
    assert entry.entry_id == entry_id
    assert (
        dr.async_get(hass)
        .async_get_device_by_identifier((DOMAIN, entry.entry_id), entry.entry_id)
        .id
        == card_id
    )
    assert async_get_sessions(hass).get(entry.entry_id) is session
    assert _issue(hass, entry) is None


async def test_closed_session_cannot_adopt_a_late_health_answer(
    hass, entry, hass_ws_client, hass_read_only_access_token
):
    """An HTTP result from a retired connection cannot move the saved endpoint."""
    client = await _connect(hass, hass_ws_client, hass_read_only_access_token, entry)
    started, release = asyncio.Event(), asyncio.Event()

    async def delayed_health(panel_client):
        if panel_client.address.host == STORED:
            raise CannotConnectError()
        started.set()
        await release.wait()
        return HEALTH

    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
        delayed_health,
    ):
        poll = asyncio.create_task(entry.runtime_data.coordinator.async_refresh())
        await asyncio.wait_for(started.wait(), 1)
        await client.close()
        # Closing the session is observable before its delayed HTTP read completes.
        async_get_sessions(hass).close_entry(entry.entry_id, "entry_unloaded")
        release.set()
        await asyncio.wait_for(poll, 1)

    assert entry.data[CONF_ADDRESS] == STORED
    assert async_get_sessions(hass).get(entry.entry_id) is None
    assert not entry.runtime_data.coordinator.last_update_success


async def test_address_edit_during_health_proof_is_not_overwritten(
    hass, entry, hass_ws_client, hass_read_only_access_token
):
    """An entry update wins before its asynchronous client listener has run."""
    await _connect(hass, hass_ws_client, hass_read_only_access_token, entry)
    chosen = "192.168.8.11"

    async def health(panel_client):
        if panel_client.address.host == STORED:
            raise CannotConnectError()
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_ADDRESS: chosen}
        )
        return HEALTH

    with (
        patch.object(HaPaneldClient, "async_get_health", health),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
        ),
    ):
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
    assert entry.data[CONF_ADDRESS] == chosen
    assert entry.runtime_data.client.address == normalize_address(chosen)


async def test_a_panel_that_connects_while_its_first_read_hangs_is_never_unavailable(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setup stops waiting for a hung first read; the session still counts.

    A panel whose address accepts and never answers holds its entry only for
    the bounded first-read wait. The session it opens then makes it available,
    and nothing is written unavailable while that session is open.
    """
    import custom_components.panel_assistant as panel_assistant

    monkeypatch.setattr(panel_assistant, "FIRST_ANSWER_WAIT_SECONDS", 0.05)
    release = asyncio.Event()

    async def hung(self: HaPaneldClient, *args: object, **kwargs: object) -> Any:
        await release.wait()
        raise CannotConnectError

    config_entry = MockConfigEntry(
        domain=DOMAIN,
        title="alpha",
        data={
            CONF_ADDRESS: STORED,
            CONF_TRANSPORT_USER_ID: hass_read_only_user.id,
            "installation_identity": True,
        },
        unique_id=DID,
    )
    config_entry.add_to_hass(hass)
    written: list[str] = []

    @callback
    def record(event: Event[EventStateChangedData]) -> None:
        if (state := event.data["new_state"]) is not None and state.entity_id in (
            STATUS_ENTITY,
            UPDATE_ENTITY,
        ):
            written.append(state.state)

    with patch.object(HaPaneldClient, "_async_get_bounded", hung):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        assert config_entry.state is ConfigEntryState.LOADED
        await _connect(
            hass,
            hass_ws_client,
            hass_read_only_access_token,
            config_entry,
            "192.0.2.80",
        )
        unsubscribe = hass.bus.async_listen(EVENT_STATE_CHANGED, record)
        await hass.async_block_till_done()
        assert _state(hass, STATUS_ENTITY) == "connected"
        assert _state(hass, UPDATE_ENTITY) != STATE_UNAVAILABLE

        release.set()
        await hass.async_block_till_done(wait_background_tasks=True)
        unsubscribe()

    assert _state(hass, STATUS_ENTITY) == "connected"
    assert STATE_UNAVAILABLE not in written
