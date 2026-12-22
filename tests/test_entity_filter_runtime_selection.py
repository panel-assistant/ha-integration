"""Entry selection through real Core setup, confirmed Stores and native sessions.

Native management responses and the filter capability grant remain fixture-only.
The production runtime, document notifications and lifecycle callers are real.
"""

import asyncio
from collections.abc import AsyncGenerator
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.helpers import instance_id
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import (
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
)
from custom_components.panel_assistant.entity_filter_runtime import (
    async_select_filter_runtime,
    async_setup_filter_runtime,
)
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.runtime import async_get_filter_runtime
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests import test_entity_filter_runtime as callers
from tests.test_entity_filter_handover import HandoverPeer
from tests.test_entity_filter_reconciliation import _BASELINE
from tests.test_management import HEALTH_LINE, MANAGED, STATUS_BODY, _connect
from tests.test_transport import DID, HEALTH, OTHER_DID, WsClientFactory

runtime_owner = callers.runtime_owner
entry = callers.entry
transport_entry = callers.transport_entry
forced_socket_cleanup = callers.forced_socket_cleanup
hass_storage = callers.hass_storage
handover_peer = callers.handover_peer
peer = callers.peer
pytestmark = pytest.mark.parametrize("runtime_owner", [False], indirect=True)


@pytest.fixture
async def selected_peer(
    handover_peer: HandoverPeer, runtime_owner: Any, hass_read_only_user: Any
) -> AsyncGenerator[tuple[HandoverPeer, Any, Any]]:
    peer = handover_peer
    _, clock = runtime_owner
    before = async_get_filter_runtime(peer.hass)
    owner = async_select_filter_runtime(
        peer.hass, entry_ids=frozenset({peer.entry.entry_id})
    )
    assert owner is before
    hass_read_only_user.mock_policy({"entities": True})
    await callers._prepare_first(peer, clock)
    clock.advance(20)
    await callers._offer(peer, _BASELINE)
    await peer.report_applied(
        authority="server", hash=filter_hash(_BASELINE), count=len(_BASELINE)
    )
    await peer.hass.async_block_till_done()
    peer.requests.clear()
    yield peer, owner, clock


async def _inert_wire(panel: Any, *, health: str = HEALTH_LINE) -> None:
    await panel.client.send_json_auto_id({"type": "ping"})
    async with asyncio.timeout(5):
        while True:
            message = await panel.client.receive_json()
            if message["type"] == "pong":
                return
            event = message["event"]
            assert event["op"] == "snapshot", event
            response = await panel.reply(
                event, "applied", result={"health": health, "status": STATUS_BODY}
            )
            assert response["success"], response


async def _closed(peer: HandoverPeer) -> None:
    message = await peer.panel.client.receive_json()
    assert message["event"]["kind"] == "session_closed", message
    await callers._quiet(peer.panel.client)


async def test_select_loaded_default_owner_seeds_and_serves_in_place(
    selected_peer: Any,
) -> None:
    peer, owner, clock = selected_peer
    assert async_get_filter_runtime(peer.hass) is owner
    assert clock.pending == []
    await callers._edit(peer, "sensor.manual_orphan", "automatic")
    await callers._offer(peer, ("light.first", "light.second"))
    assert peer.requests == []


async def test_restricted_handover_seeds_and_offers_only_readable_baseline(
    handover_peer: HandoverPeer,
    runtime_owner: Any,
    hass_read_only_user: Any,
) -> None:
    peer = handover_peer
    _, clock = runtime_owner
    allowed = ("light.first", "sensor.manual_orphan")
    hass_read_only_user.mock_policy(
        {"entities": {"entity_ids": dict.fromkeys(allowed, True)}}
    )
    async_select_filter_runtime(peer.hass, entry_ids=frozenset({peer.entry.entry_id}))
    await callers._prepare_first(peer, clock)
    clock.advance(20)
    await callers._offer(peer, allowed)
    document = await peer.service.async_get_document("lovelace")
    assert set(document["observed"]) == {"light.first"}
    assert document["pins"] == ["sensor.manual_orphan"]


@pytest.mark.parametrize("invalid", ["missing", "wrong_domain", "non_string"])
async def test_invalid_selection_is_atomic_for_current_service(
    selected_peer: Any, invalid: str
) -> None:
    peer, owner, _clock = selected_peer
    bad_id: Any = "missing-entry"
    if invalid == "wrong_domain":
        foreign = MockConfigEntry(domain="other_integration", title="foreign")
        foreign.add_to_hass(peer.hass)
        bad_id = foreign.entry_id
    elif invalid == "non_string":
        bad_id = 7
    with pytest.raises(ValueError):
        async_select_filter_runtime(peer.hass, entry_ids=frozenset({bad_id}))
    assert async_get_filter_runtime(peer.hass) is owner
    await callers._edit(peer, "sensor.manual_orphan", "automatic")
    await callers._offer(peer, ("light.first", "light.second"))


async def test_reselect_same_entries_preserves_session_and_trailing_deadline(
    selected_peer: Any,
) -> None:
    peer, owner, clock = selected_peer
    peer.hass.states.async_set("sensor.added", "off")
    await callers._edit(peer, "sensor.added", "pinned")
    await peer.hass.async_block_till_done()
    assert len(clock.pending) == 1
    deadline = clock.pending[0].due
    clock.advance(7)
    assert (
        async_select_filter_runtime(
            peer.hass, entry_ids=frozenset({peer.entry.entry_id})
        )
        is owner
    )
    assert clock.pending[0].due == deadline
    clock.advance(13)
    await callers._offer(peer, tuple(sorted((*_BASELINE, "sensor.added"))))
    assert peer.requests == []


async def test_empty_selection_quiesces_native_prepare_and_future_reports(
    handover_peer: HandoverPeer,
    runtime_owner: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    peer = handover_peer
    _, clock = runtime_owner
    owner = async_select_filter_runtime(
        peer.hass, entry_ids=frozenset({peer.entry.entry_id})
    )
    request = await peer.next()
    assert request["op"] == "config.values"
    assert async_select_filter_runtime(peer.hass) is owner
    await peer.hass.async_block_till_done()
    await _closed(peer)
    assert async_get_sessions(peer.hass).get(peer.entry.entry_id) is None
    assert clock.pending == []
    document = await peer.service.async_get_document("lovelace")
    assert document["seeded"] == []
    panel = await callers._replacement(
        peer, hass_ws_client, hass_read_only_access_token
    )
    try:
        await peer.report_applied()
        await callers._edit(peer, "light.first", "pinned")
        await peer.hass.async_block_till_done()
        clock.advance(600)
        assert clock.pending == []
        await _inert_wire(panel)
    finally:
        await panel.client.close()


@pytest.mark.parametrize("transition", ["reselect", "reload", "replacement"])
async def test_selection_retains_budget_and_stale_entry_cannot_forget_successor(
    selected_peer: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    transition: str,
) -> None:
    peer, owner, clock = selected_peer
    first_offer = clock.time()
    old_entry = peer.entry
    stale_cleanup = owner.attach(old_entry)
    peer.hass.states.async_set("sensor.added_a", "off")
    await callers._edit(peer, "sensor.added_a", "pinned")
    await peer.hass.async_block_till_done()
    clock.advance(20)
    wanted = tuple(sorted((*_BASELINE, "sensor.added_a")))
    await callers._offer(peer, wanted)
    await peer.report_applied(hash=filter_hash(wanted), count=len(wanted))
    await peer.hass.async_block_till_done()
    if transition == "reselect":
        async_select_filter_runtime(peer.hass)
        await peer.hass.async_block_till_done()
        async_select_filter_runtime(
            peer.hass, entry_ids=frozenset({peer.entry.entry_id})
        )
    else:
        assert await peer.hass.config_entries.async_unload(peer.entry.entry_id)
        if transition == "replacement":
            successor = MockConfigEntry(
                domain=old_entry.domain,
                title=old_entry.title,
                entry_id=old_entry.entry_id,
                unique_id=old_entry.unique_id,
                data=dict(old_entry.data),
            )
            successor.add_to_hass(peer.hass)
            peer.entry = successor
        assert await peer.hass.config_entries.async_setup(peer.entry.entry_id)
    panel = await callers._replacement(
        peer, hass_ws_client, hass_read_only_access_token
    )
    try:
        await peer.report_applied(hash="", count=0)
        await peer.hass.async_block_till_done()
        if transition == "replacement":
            session = async_get_sessions(peer.hass).get(peer.entry.entry_id)
            assert session is not None
            stale_cleanup()
            await owner.async_detach(old_entry.entry_id, forget=True, entry=old_entry)
            assert async_get_sessions(peer.hass).get(peer.entry.entry_id) is session
            # A later real reload must still find the successor's retained budget.
            assert await peer.hass.config_entries.async_unload(peer.entry.entry_id)
            assert await peer.hass.config_entries.async_setup(peer.entry.entry_id)
            await panel.client.close()
            panel = await callers._replacement(
                peer, hass_ws_client, hass_read_only_access_token
            )
            await peer.report_applied(hash="", count=0)
            await peer.hass.async_block_till_done()
        peer.hass.states.async_set("sensor.added_b", "off")
        await callers._edit(peer, "sensor.added_b", "pinned")
        await peer.hass.async_block_till_done()
        assert len(clock.pending) == 1
        assert clock.pending[0].due == first_offer + 600
        clock.advance(579)
        await callers._quiet(panel.client)
        clock.advance(1)
        await callers._offer(peer, tuple(sorted((*wanted, "sensor.added_b"))))
    finally:
        await panel.client.close()


async def test_unselected_entry_reload_stays_inert_beside_selected_entry(
    selected_peer: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    peer, _owner, _clock = selected_peer
    other = MockConfigEntry(
        domain=DOMAIN,
        title="beta",
        data={
            CONF_ADDRESS: "beta.local",
            "installation_identity": True,
            CONF_TRANSPORT_USER_ID: peer.entry.data[CONF_TRANSPORT_USER_ID],
        },
    )
    other.add_to_hass(peer.hass)
    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
        AsyncMock(
            return_value=replace(HEALTH, discovery_id=OTHER_DID, panel_id="beta")
        ),
    ):
        assert await peer.hass.config_entries.async_setup(other.entry_id)
        assert await peer.hass.config_entries.async_unload(other.entry_id)
        assert await peer.hass.config_entries.async_setup(other.entry_id)
    await peer.service.async_set_panel_scope(
        other.entry_id, "/lovelace", peer.entry.data[CONF_TRANSPORT_USER_ID]
    )
    await peer.service.async_refresh()
    panel = await _connect(
        peer.hass, hass_ws_client, hass_read_only_access_token, MANAGED, did=OTHER_DID
    )
    session = async_get_sessions(peer.hass).get(other.entry_id)
    assert session is not None
    session.capabilities |= {"entity_filter"}  # Fixture-only native grant.
    other_peer = HandoverPeer(peer.native, await instance_id.async_get(peer.hass))
    other_peer.entry, other_peer.panel = other, panel
    try:
        await other_peer.report_applied(authority="server", hash="", count=0)
        await peer.hass.async_block_till_done()
        await _inert_wire(panel, health=HEALTH_LINE.replace(DID, OTHER_DID))
        await callers._edit(peer, "sensor.manual_orphan", "automatic")
        await callers._offer(peer, ("light.first", "light.second"))
    finally:
        await panel.client.close()


async def test_absent_owner_is_not_created_by_selection(
    handover_peer: HandoverPeer, runtime_owner: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    peer = handover_peer
    owner = async_get_filter_runtime(peer.hass)
    with monkeypatch.context() as temporary:
        temporary.delitem(peer.hass.data[DOMAIN], "entity_filter_runtime")
        with pytest.raises(RuntimeError, match="Filter runtime unavailable"):
            async_select_filter_runtime(
                peer.hass, entry_ids=frozenset({peer.entry.entry_id})
            )
        assert async_get_filter_runtime(peer.hass) is None
    assert async_get_filter_runtime(peer.hass) is owner


async def test_stopped_owner_is_not_replaced_while_cleanup_is_joining(
    selected_peer: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    peer, owner, _clock = selected_peer
    ready, cancelling, release = await callers._hold_cancelled_payload(
        peer, monkeypatch
    )
    stopping: asyncio.Task[None] | None = None
    try:
        await peer.report_applied(hash="", count=0)
        async with asyncio.timeout(5):
            await ready.wait()
            stopping = asyncio.create_task(owner.async_stop())
            await cancelling.wait()
            with pytest.raises(RuntimeError, match="Filter runtime unavailable"):
                async_select_filter_runtime(
                    peer.hass, entry_ids=frozenset({peer.entry.entry_id})
                )
            assert async_get_filter_runtime(peer.hass) is owner
            assert not stopping.done()
            release.set()
            await stopping
        assert async_get_filter_runtime(peer.hass) is None
    finally:
        release.set()
        if stopping is not None:
            await stopping


async def test_legacy_enabled_owner_serves_until_explicit_selection_narrows_it(
    handover_peer: HandoverPeer, runtime_owner: Any
) -> None:
    peer = handover_peer
    _, clock = runtime_owner
    original = async_get_filter_runtime(peer.hass)
    assert original is not None
    await original.async_stop()
    owner = async_setup_filter_runtime(peer.hass, enabled=True)
    owner.attach(peer.entry)
    await callers._prepare_first(peer, clock)
    clock.advance(20)
    await callers._offer(peer, _BASELINE)
    assert async_select_filter_runtime(peer.hass) is owner
    await peer.hass.async_block_till_done()
    await _closed(peer)
    assert clock.pending == []
