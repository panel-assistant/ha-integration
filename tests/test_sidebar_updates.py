"""The sidebar's panel list and tab notices arrive pushed, never asked for on a timer.

An open sidebar subscribes once. It is sent the whole list, then the list again
only when something it shows changed: a session opening, closing or announcing
a restart, a poll that changes a panel's reachability, a rename, an entry
loading or unloading, or a request that may change a panel's profile
catalogue. Settings the All panels tabs show send a notice naming the tab. An
idle Home Assistant sends nothing.
"""

from __future__ import annotations

import errno
import socket
import ssl
from collections.abc import AsyncGenerator
from dataclasses import replace
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import (
    ClientConnectorDNSError,
    ClientConnectorError,
    ClientConnectorSSLError,
    ConnectionTimeoutError,
)
from aiohttp.client_reqrep import ConnectionKey
from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    NoAnswerError,
)
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.device_profiles import async_get_profile_library
from custom_components.panel_assistant.repairs_restart import (
    async_check_restart_needed,
)
from custom_components.panel_assistant.transport_protocol import CAPABILITY_MANAGEMENT
from custom_components.panel_assistant.transport_sessions import (
    async_get_sessions,
    async_manage_outcome,
    writes_catalog,
)

from .test_availability import STORED, _connect, _load, _poll
from .test_transport import HEALTH, OTHER_DID, STATUS, WsClientFactory

SUBSCRIBE = {"type": "panel_assistant/sidebar_updates"}


@pytest.fixture
async def entry(
    hass: HomeAssistant, hass_read_only_user: Any
) -> AsyncGenerator[MockConfigEntry]:
    """One loaded, bound panel entry whose stored address answers."""
    yield await _load(hass, hass_read_only_user.id)


async def _subscribe(hass: HomeAssistant, hass_ws_client: WsClientFactory) -> Any:
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(SUBSCRIBE)
    result = await client.receive_json()
    assert result["success"], result
    client.subscription = result["id"]
    return client


async def _events(hass: HomeAssistant, client: Any) -> list[dict[str, Any]]:
    """Everything the subscription sent so far, read up to a ping's answer."""
    await hass.async_block_till_done()
    await client.send_json_auto_id({"type": "ping"})
    events = []
    while (message := await client.receive_json())["type"] != "pong":
        assert message["type"] == "event", message
        assert message["id"] == client.subscription
        events.append(message["event"])
    return events


def _only_panels(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    assert len(events) == 1, events
    assert events[0]["kind"] == "panels"
    panels: list[dict[str, Any]] = events[0]["panels"]
    return panels


# Noon in Core's test time zone keeps the idle hour clear of the 04:00 backup sweep.
@pytest.mark.freeze_time("2026-01-15 20:00:00", real_asyncio=True)
async def test_first_event_is_the_whole_list_and_an_idle_hour_sends_nothing(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, entry: MockConfigEntry
) -> None:
    """The first event is what the command answers; unchanged polls stay quiet."""
    client = await _subscribe(hass, hass_ws_client)
    panels = _only_panels(await _events(hass, client))
    await client.send_json_auto_id({"type": "panel_assistant/embed_panels"})
    listed = await client.receive_json()
    assert listed["result"]["panels"] == panels
    assert [(p["entry_id"], p["state"]) for p in panels] == [
        (entry.entry_id, "reachable")
    ]
    assert set(panels[0]) == {
        "entry_id",
        "title",
        "state",
        "device_id",
        "catalog",
        "connection",
    }

    # Every poll of the hour answers the same, so the list is never sent again.
    with (
        patch.object(
            HaPaneldClient, "async_get_health", AsyncMock(return_value=HEALTH)
        ),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
        ),
    ):
        for minutes in range(1, 61):
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=minutes))
            await hass.async_block_till_done()
        polls = HaPaneldClient.async_get_health.await_count
    assert polls >= 10
    assert await _events(hass, client) == []


async def test_a_poll_that_changes_reachability_pushes_the_list(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, entry: MockConfigEntry
) -> None:
    client = await _subscribe(hass, hass_ws_client)
    await _events(hass, client)
    await _poll(hass, entry, {STORED: CannotConnectError()})
    assert _only_panels(await _events(hass, client))[0]["state"] == "unreachable"
    await _poll(hass, entry, {STORED: HEALTH})
    assert _only_panels(await _events(hass, client))[0]["state"] == "reachable"


_HTTP_KEY = ConnectionKey(STORED, 8888, False, False, None, None, None)


@pytest.mark.parametrize(
    ("error", "outcome"),
    [
        (ConnectionTimeoutError(), "timeout"),
        (
            ClientConnectorError(_HTTP_KEY, ConnectionRefusedError(errno.ECONNREFUSED)),
            "refused",
        ),
        (ClientConnectorSSLError(_HTTP_KEY, ssl.SSLError()), "tls"),
        (ClientConnectorDNSError(_HTTP_KEY, socket.gaierror(socket.EAI_NONAME)), "dns"),
    ],
    ids=["timeout", "refused", "tls", "dns"],
)
async def test_admin_sidebar_reports_real_http_poll_failure_and_retains_last_success(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    aioclient_mock: Any,
    entry: MockConfigEntry,
    error: Exception,
    outcome: str,
) -> None:
    client = await _subscribe(hass, hass_ws_client)
    before = _only_panels(await _events(hass, client))[0]["connection"]
    address = "http://panel.local:8888/api/v1/health"
    assert before["attempt"] == {"address": address, "outcome": "answered"}
    assert dt_util.parse_datetime(before["last_success"]) is not None

    aioclient_mock.get(address, exc=error)
    await entry.runtime_data.coordinator.async_refresh()
    failure = _only_panels(await _events(hass, client))[0]
    assert failure["state"] == "unreachable"
    assert failure["connection"] == {
        "live_session": False,
        "last_success": before["last_success"],
        "attempt": {"address": address, "outcome": outcome},
    }

    await entry.runtime_data.coordinator.async_refresh()
    assert await _events(hass, client) == []


async def test_consecutive_failed_polls_push_current_route_outcomes(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, entry: MockConfigEntry
) -> None:
    coordinator = entry.runtime_data.coordinator
    alternate = "192.168.1.29"
    coordinator._last_hello = (alternate, (), None)
    client = await _subscribe(hass, hass_ws_client)
    before = _only_panels(await _events(hass, client))[0]
    calls: list[str] = []
    different_panel = False

    async def get_health(panel_client: HaPaneldClient) -> Any:
        calls.append(panel_client.address.host)
        if different_panel and panel_client.address.host == STORED:
            return replace(HEALTH, discovery_id=OTHER_DID)
        raise NoAnswerError() from ConnectionTimeoutError()

    with patch.object(HaPaneldClient, "async_get_health", new=get_health):
        await coordinator.async_refresh()
        failure = _only_panels(await _events(hass, client))[0]
        assert failure["state"] == "unreachable"
        assert failure["connection"]["attempt"]["outcome"] == "timeout"
        assert failure["connection"]["recovery"] == [
            {"address": f"http://{alternate}:8888/api/v1/health", "outcome": "timeout"}
        ]
        assert calls == [STORED, alternate]

        calls.clear()
        different_panel = True
        await coordinator.async_refresh()
        events = await _events(hass, client)
        assert calls == [STORED]
        await client.send_json_auto_id({"type": "panel_assistant/embed_panels"})
        listed = (await client.receive_json())["result"]["panels"][0]
        assert listed["state"] == "unreachable"
        assert listed["connection"]["attempt"]["outcome"] == "identity"
        assert (
            listed["connection"]["last_success"] == before["connection"]["last_success"]
        )
        assert (events, listed["connection"].get("recovery")) == (
            [{"kind": "panels", "panels": [listed]}],
            None,
        )

        await coordinator.async_refresh()
        assert await _events(hass, client) == []


async def test_each_coordinator_update_is_checked_and_only_a_change_is_sent(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, entry: MockConfigEntry
) -> None:
    """The coordinator's update alone, with nothing else announcing it, is heard.

    A reachability change also rewrites the device card today, so the device
    registry event is kept out of this subscription to see the coordinator's
    own announcement.
    """
    with patch.object(dr, "EVENT_DEVICE_REGISTRY_UPDATED", "unheard"):
        client = await _subscribe(hass, hass_ws_client)
    await _events(hass, client)
    coordinator = entry.runtime_data.coordinator
    coordinator.async_update_listeners()
    assert await _events(hass, client) == []
    coordinator.reachable = False
    coordinator.async_update_listeners()
    assert _only_panels(await _events(hass, client))[0]["state"] == "unreachable"


async def test_session_open_and_close_push_while_the_panel_stays_reachable(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> None:
    """A panel still answering polls stays reachable as its session comes and goes."""
    client = await _subscribe(hass, hass_ws_client)
    before = _only_panels(await _events(hass, client))[0]

    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, entry)
    opened = _only_panels(await _events(hass, client))[0]
    assert opened["state"] == "reachable"
    assert opened["connection"]["live_session"] is True
    # An app start can change the panel's profile catalogue.
    assert opened["catalog"] > before["catalog"]

    await panel.close()
    closed = _only_panels(await _events(hass, client))[0]
    assert closed["state"] == "reachable"
    assert closed["connection"]["live_session"] is False


async def test_restart_notice_and_its_expiry_push_the_list(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> None:
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        entry,
        protocol={"min": 5, "max": 5},
    )
    await _poll(hass, entry, {STORED: CannotConnectError()})
    client = await _subscribe(hass, hass_ws_client)
    await _events(hass, client)
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    await panel.send_json_auto_id(
        {
            "type": "panel_assistant/restart_notice",
            "session": session.token,
            "scope": "panel",
            "reason": "reboot",
            "expected_back_ms": 60_000,
        }
    )
    assert (await panel.receive_json())["success"]
    events = await _events(hass, client)
    assert events[-1]["kind"] == "panels"
    assert events[-1]["panels"][0]["state"] == "restarting"
    assert events[-1]["panels"][0]["reason"] == "reboot"

    await panel.close()
    await hass.async_block_till_done()
    await _events(hass, client)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    events = await _events(hass, client)
    assert events[-1]["panels"][0]["state"] == "unreachable"
    assert "reason" not in events[-1]["panels"][0]


async def test_rename_and_unload_push_the_list(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, entry: MockConfigEntry
) -> None:
    client = await _subscribe(hass, hass_ws_client)
    await _events(hass, client)
    registry = dr.async_get(hass)
    device = registry.async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    assert device is not None
    registry.async_update_device(device.id, name_by_user="Hall")
    assert _only_panels(await _events(hass, client))[0]["title"] == "Hall"

    assert await hass.config_entries.async_unload(entry.entry_id)
    events = await _events(hass, client)
    assert events[-1]["panels"][0]["state"] == "not_loaded"


@pytest.mark.parametrize(
    ("op", "changes"),
    [
        ("profiles.select", True),
        ("profiles.managed_apply", True),
        ("profiles.import", True),
        ("restore", True),
        ("profiles", False),
        ("profiles.managed_status", False),
        ("profiles.schema", False),
        ("config.values", False),
    ],
)
async def test_a_request_that_may_change_the_catalogue_moves_its_revision(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    op: str,
    changes: bool,
) -> None:
    """Sent is enough: the panel may have acted on it even when no answer came back."""
    await _connect(hass, hass_ws_client, hass_read_only_access_token, entry)
    client = await _subscribe(hass, hass_ws_client)
    before = _only_panels(await _events(hass, client))[0]["catalog"]
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    # A session that carries management, so the request is sent.
    session.capabilities = session.capabilities | {CAPABILITY_MANAGEMENT}
    assert writes_catalog(op) is changes
    with pytest.raises(HomeAssistantError):
        await async_manage_outcome(hass, session, op, 0.01)
    events = await _events(hass, client)
    if changes:
        assert _only_panels(events)[0]["catalog"] == before + 1
    else:
        assert events == []


async def test_tab_settings_send_a_notice_naming_the_tab(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, entry: MockConfigEntry
) -> None:
    client = await _subscribe(hass, hass_ws_client)
    await _events(hass, client)

    other = await hass_ws_client(hass)
    await other.send_json_auto_id(
        {
            "type": "panel_assistant/fleet_log_policy/set",
            "destination": "home_assistant",
            "app_level": 5,
            "system_level": 0,
            "also_home_assistant": False,
        }
    )
    assert (await other.receive_json())["success"]
    assert {"kind": "changed", "topic": "logs"} in await _events(hass, client)

    await other.send_json_auto_id(
        {"type": "panel_assistant/known_panel_search/set", "enabled": False}
    )
    assert (await other.receive_json())["success"]
    assert await _events(hass, client) == [{"kind": "changed", "topic": "search"}]


async def test_a_notification_raised_or_dismissed_sends_its_notice(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, entry: MockConfigEntry
) -> None:
    client = await _subscribe(hass, hass_ws_client)
    await _events(hass, client)
    notice = [{"kind": "changed", "topic": "notifications"}]

    persistent_notification.async_create(hass, "Hello", notification_id="one")
    persistent_notification.async_create(hass, "Hello again", notification_id="one")
    assert await _events(hass, client) == notice, "a burst is one event"
    persistent_notification.async_dismiss(hass, "one")
    assert await _events(hass, client) == notice


async def test_a_profile_library_change_sends_the_profiles_notice(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, entry: MockConfigEntry
) -> None:
    client = await _subscribe(hass, hass_ws_client)
    await _events(hass, client)
    other = await hass_ws_client(hass)
    await other.send_json_auto_id(
        {"type": "panel_assistant/profiles", "action": "list"}
    )
    listed = await other.receive_json()
    assert listed["success"], listed
    stock = next(p for p in listed["result"]["profiles"] if p["source"] == "stock")
    await other.send_json_auto_id(
        {
            "type": "panel_assistant/profiles",
            "action": "assign",
            "scope": "panel",
            "target": entry.entry_id,
            "key": stock["key"],
            "expected_generation": listed["result"]["generation"],
        }
    )
    assigned = await other.receive_json()
    assert assigned["success"], assigned
    assert {"kind": "changed", "topic": "profiles"} in await _events(hass, client)


LOADED = ("1.1.0", 2600)
ON_DISK = ("1.1.0", 2650)
PENDING = {
    "loaded_version": "1.1.0",
    "loaded_build": 2600,
    "installed_version": "1.1.0",
    "installed_build": 2650,
}


async def test_a_build_waiting_for_a_restart_is_pushed_once_and_cleared(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, entry: MockConfigEntry
) -> None:
    """The title shows a copied-in build at once, and stops when it runs."""
    client = await _subscribe(hass, hass_ws_client)
    await _events(hass, client)

    await async_check_restart_needed(hass, lambda: ON_DISK, loaded=LOADED)
    assert await _events(hass, client) == [
        {"kind": "integration", "pending": PENDING, "store_prerelease": None}
    ]
    # The minute check reads the same files again: nothing new to say.
    await async_check_restart_needed(hass, lambda: ON_DISK, loaded=LOADED)
    assert await _events(hass, client) == []

    await async_check_restart_needed(hass, lambda: LOADED, loaded=LOADED)
    assert await _events(hass, client) == [
        {"kind": "integration", "pending": None, "store_prerelease": None}
    ]


async def test_a_sidebar_opened_while_a_restart_waits_is_told_after_the_list(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, entry: MockConfigEntry
) -> None:
    await async_check_restart_needed(hass, lambda: ON_DISK, loaded=LOADED)
    client = await _subscribe(hass, hass_ws_client)
    events = await _events(hass, client)
    assert [event["kind"] for event in events] == ["panels", "integration"]
    assert events[1]["pending"] == PENDING


@pytest.mark.parametrize("store", ["marketplace", "hacs"])
async def test_sidebar_follows_the_repository_switch_when_it_is_enabled_or_removed(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    store: str,
) -> None:
    registry = er.async_get(hass)
    store_entry = MockConfigEntry(domain=store)
    store_entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=store_entry.entry_id, identifiers={(store, "1354504334")}
    )
    other = registry.async_get_or_create(
        "switch", store, "another-repository", suggested_object_id="panel_assistant"
    )
    switch = registry.async_get_or_create(
        "switch",
        store,
        "1354504334",
        suggested_object_id="renamed_store_preference",
        device_id=device.id,
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    )
    hass.states.async_set(other.entity_id, "on")
    client = await _subscribe(hass, hass_ws_client)

    repository = (
        f"/{store}/repository?owner=panel-assistant&repository=ha-integration"
        "&category=integration"
    )

    def snapshot(state: str, url: str | None = None) -> dict[str, Any]:
        return {
            "kind": "integration",
            "pending": None,
            "store_prerelease": {
                "store": store,
                "state": state,
                "url": url or f"/config/devices/device/{device.id}",
            },
        }

    events = await _events(hass, client)
    assert events[0]["kind"] == "panels"
    initial = (
        snapshot("disabled") if store == "hacs" else snapshot("unknown", repository)
    )
    assert events[1:] == [initial]
    assert (
        registry.async_get(switch.entity_id).disabled_by
        is er.RegistryEntryDisabler.INTEGRATION
    )
    assert hass.states.get(switch.entity_id) is None
    hass.states.async_set(other.entity_id, "off")
    assert await _events(hass, client) == []

    registry.async_update_entity(switch.entity_id, disabled_by=None)
    hass.states.async_set(switch.entity_id, "off")
    assert await _events(hass, client) == [snapshot("off")]
    hass.states.async_set(switch.entity_id, "on")
    assert await _events(hass, client) == [snapshot("on")]

    registry.async_remove(switch.entity_id)
    assert await _events(hass, client) == [snapshot("unknown", repository)]


async def test_unsubscribing_ends_the_pushes_and_says_so_first(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, entry: MockConfigEntry
) -> None:
    """After a reconnect another part of the page can end the list by its number.

    The frontend's connection forgets a subscription on the answer to its end, so
    the sidebar hears only what comes before that answer.
    """
    client = await _subscribe(hass, hass_ws_client)
    await _events(hass, client)
    await client.send_json_auto_id(
        {"type": "unsubscribe_events", "subscription": client.subscription}
    )
    last = await client.receive_json()
    assert (last["id"], last["event"]) == (client.subscription, {"kind": "ended"})
    assert (await client.receive_json())["success"]
    await _poll(hass, entry, {STORED: CannotConnectError()})
    assert await _events(hass, client) == []


async def test_a_non_administrator_is_refused(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json_auto_id(SUBSCRIBE)
    reply = await client.receive_json()
    assert not reply["success"]
    assert reply["error"]["code"] == "unauthorized"


async def test_an_administrator_demoted_while_subscribed_is_cut_off(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    entry: MockConfigEntry,
) -> None:
    client = await _subscribe(hass, hass_ws_client)
    await _events(hass, client)
    await hass.auth.async_update_user(hass_admin_user, group_ids=["system-users"])
    await _poll(hass, entry, {STORED: CannotConnectError()})
    await hass.async_block_till_done()
    reply = await client.receive_json()
    assert reply["id"] == client.subscription
    assert not reply["success"]
    assert reply["error"]["code"] == "unauthorized"
    await _poll(hass, entry, {STORED: HEALTH})
    assert await _events(hass, client) == []


async def _assign_stock(
    hass_ws_client: WsClientFactory, hass: HomeAssistant, entry_id: str
) -> None:
    other = await hass_ws_client(hass)
    await other.send_json_auto_id(
        {"type": "panel_assistant/profiles", "action": "list"}
    )
    listed = (await other.receive_json())["result"]
    stock = next(p for p in listed["profiles"] if p["source"] == "stock")
    await other.send_json_auto_id(
        {
            "type": "panel_assistant/profiles",
            "action": "assign",
            "scope": "panel",
            "target": entry_id,
            "key": stock["key"],
            "expected_generation": listed["generation"],
        }
    )
    assert (await other.receive_json())["success"]


@pytest.mark.freeze_time("2026-01-15 20:00:00", real_asyncio=True)
async def test_an_assigned_panel_left_waiting_sends_nothing_for_an_hour(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, entry: MockConfigEntry
) -> None:
    """The convergence worker's own retries change nothing shown, so no notice."""
    await _assign_stock(hass_ws_client, hass, entry.entry_id)
    await hass.async_block_till_done()
    client = await _subscribe(hass, hass_ws_client)
    await _events(hass, client)
    with (
        patch.object(
            HaPaneldClient, "async_get_health", AsyncMock(return_value=HEALTH)
        ),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
        ),
    ):
        for minutes in range(1, 61):
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=minutes))
            await hass.async_block_till_done()
    assert await _events(hass, client) == []


async def test_a_catalogue_change_the_worker_reads_moves_that_panels_revision(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, entry: MockConfigEntry
) -> None:
    """A managed apply that settles after its answer is seen at the next read."""
    library = await async_get_profile_library(hass)
    catalog = {
        "catalog_revision": 3,
        "profiles": [],
        "active": None,
        "activation": {"state": "active", "message": "said once"},
        "selection": {"mode": "auto"},
    }
    await library.async_follow_intent(entry.entry_id, catalog)
    client = await _subscribe(hass, hass_ws_client)
    before = _only_panels(await _events(hass, client))[0]["catalog"]
    # Only its wording changed: nothing the tab shows.
    reworded = {**catalog, "activation": {"state": "active", "message": "said twice"}}
    await library.async_follow_intent(entry.entry_id, reworded)
    assert await _events(hass, client) == [], (
        "nothing shown changed: no list, no notice"
    )
    await library.async_follow_intent(
        entry.entry_id, {**reworded, "catalog_revision": 4}
    )
    events = await _events(hass, client)
    assert [e["panels"][0]["catalog"] for e in events if e["kind"] == "panels"] == [
        before + 1
    ]


async def test_sidebar_setup_drafts(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, entry: MockConfigEntry
) -> None:
    """Only a completed panel offers a discussion and the existing owner draft."""
    from urllib.parse import parse_qs, urlsplit

    from custom_components.panel_assistant.const import INTEGRATION_VERSION
    from custom_components.panel_assistant.owner_report import owner_report_issue_url
    from custom_components.panel_assistant.status import PanelDevice

    ws = await _subscribe(hass, hass_ws_client)
    assert "setup_feedback" not in _only_panels(await _events(hass, ws))[0]
    coordinator = entry.runtime_data.coordinator
    coordinator.data = replace(
        coordinator.data,
        status=replace(
            STATUS,
            device_setup_complete=True,
            panel_assistant_device=PanelDevice(name="Kitchen", model="Pro & XL"),
        ),
    )
    with patch.object(type(coordinator), "reports_device_setup_complete", True):
        coordinator.async_update_listeners()
        links = _only_panels(await _events(hass, ws))[0]["setup_feedback"]
    assert links["report"] == owner_report_issue_url(coordinator.data)
    url = urlsplit(links["discussion"])
    assert url._replace(query="").geturl() == (
        "https://github.com/panel-assistant/ha-integration/discussions/new"
    )
    assert parse_qs(url.query) == {
        "category": ["general"],
        "title": ["My Pro & XL setup"],
        "body": [
            f"Panel model: Pro & XL\nPanel Assistant: {INTEGRATION_VERSION}"
            f"\nApp: {HEALTH.version}"
        ],
    }
