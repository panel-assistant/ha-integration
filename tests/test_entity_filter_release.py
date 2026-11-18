"""Explicit release through the dormant runtime and actual Core transport.

The existing fixture simulates the native peer and grants the dormant filter
capability. No public release command or enabled default is introduced here.
"""

import asyncio
from typing import Any

import pytest
from homeassistant.const import EVENT_HOMEASSISTANT_STOP

from custom_components.panel_assistant import entity_filter_delivery as delivery
from custom_components.panel_assistant.entity_filter_runtime import (
    async_get_filter_runtime,
)
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_handover import HandoverPeer
from tests.test_entity_filter_handover import handover_peer as handover_peer
from tests.test_entity_filter_handover_delivery import _quiet
from tests.test_entity_filter_runtime import _edit, _replacement, _report
from tests.test_entity_filter_runtime import entry as entry
from tests.test_entity_filter_runtime import runtime_owner as runtime_owner
from tests.test_entity_filter_runtime import runtime_peer as runtime_peer
from tests.test_entity_filter_runtime import transport_entry as transport_entry
from tests.test_entity_filter_shadow_transport import peer as peer
from tests.test_management import HEALTH_LINE, STATUS_BODY
from tests.test_transport import WsClientFactory
from tests.test_transport import forced_socket_cleanup as forced_socket_cleanup


async def _allowed() -> bool:
    return True


async def _release_request(peer: HandoverPeer) -> dict[str, Any]:
    async with asyncio.timeout(5):
        event = await peer.panel.manage()
    assert event["op"] == "entity_filter.release", event
    assert event["args"] == {}
    return event


async def test_release_settles_prior_apply_and_status_and_writes_stay_paused(
    runtime_peer: Any,
) -> None:
    peer, owner, clock = runtime_peer
    await _edit(peer, "sensor.manual_orphan", "automatic")
    applying = await peer.panel.manage()
    assert applying["op"] == "entity_filter.apply"
    releasing = asyncio.create_task(
        owner.async_release(peer.entry.entry_id, authorize=_allowed)
    )
    try:
        await _quiet(peer.panel.client)
        assert not releasing.done()
        await peer.panel.answer(applying, "applied", result={"pending": False})
        event = await _release_request(peer)
        await peer.panel.answer(event, "applied", result={"pending": True})
        result = await releasing
        assert (result.status, result.reason, result.filter_hash, result.pending) == (
            "applied",
            None,
            None,
            True,
        )
        # A real panel-authority status and confirmed document wake must not
        # trigger another handover, including the former additions timer.
        await _report(peer, authority="panel", hash="", count=0, pending=None)
        peer.hass.states.async_set("sensor.manual_orphan", "off")
        await _edit(peer, "sensor.manual_orphan", "pinned")
        await peer.hass.async_block_till_done()
        clock.advance(1200)
        await peer.hass.async_block_till_done()
        assert clock.pending == []
        await _quiet(peer.panel.client)
    finally:
        if not releasing.done():
            releasing.cancel()
        await asyncio.gather(releasing, return_exceptions=True)


@pytest.mark.parametrize("revocation", ["caller", "inactive_user", "capability"])
async def test_release_rechecks_caller_user_and_grant_before_enqueue(
    runtime_peer: Any, hass_read_only_user: Any, revocation: str
) -> None:
    peer, owner, _clock = runtime_peer
    entered, resume = asyncio.Event(), asyncio.Event()
    authorizations = 0
    session = async_get_sessions(peer.hass).get(peer.entry.entry_id)
    assert session is not None

    async def authorize() -> bool:
        nonlocal authorizations
        authorizations += 1
        if authorizations == 1:
            return True
        entered.set()
        await resume.wait()
        return revocation != "caller"

    releasing = asyncio.create_task(
        owner.async_release(peer.entry.entry_id, authorize=authorize)
    )
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        if revocation == "inactive_user":
            hass_read_only_user.is_active = False
        elif revocation == "capability":
            session.capabilities -= {"entity_filter"}
        resume.set()
        result = await releasing
        assert (result.status, result.reason) == (
            "unavailable",
            "identity_or_permission_changed",
        )
        await _quiet(peer.panel.client)
    finally:
        hass_read_only_user.is_active = True
        resume.set()
        await asyncio.gather(releasing, return_exceptions=True)


@pytest.mark.parametrize("waiting_for", ["authorization", "prior_apply"])
async def test_release_refuses_replacement_of_its_original_session(
    runtime_peer: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    waiting_for: str,
) -> None:
    peer, owner, _clock = runtime_peer
    entered, resume = asyncio.Event(), asyncio.Event()
    authorizations = 0
    if waiting_for == "prior_apply":
        await _edit(peer, "sensor.manual_orphan", "automatic")
        applying = await peer.panel.manage()
        assert applying["op"] == "entity_filter.apply"

    async def authorize() -> bool:
        nonlocal authorizations
        authorizations += 1
        if waiting_for == "prior_apply" or authorizations == 1:
            return True
        entered.set()
        await resume.wait()
        return True

    releasing = asyncio.create_task(
        owner.async_release(peer.entry.entry_id, authorize=authorize)
    )
    panel = None
    try:
        if waiting_for == "authorization":
            async with asyncio.timeout(5):
                await entered.wait()
        else:
            await _quiet(peer.panel.client)
            assert authorizations == 1
            assert not releasing.done()
        panel = await _replacement(peer, hass_ws_client, hass_read_only_access_token)
        resume.set()
        result = await releasing
        assert (result.status, result.reason) == (
            "unavailable",
            "identity_or_permission_changed",
        )
        await _quiet(panel.client)
    finally:
        resume.set()
        await asyncio.gather(releasing, return_exceptions=True)
        if panel is not None:
            await panel.client.close()


async def test_cancelled_caller_leaves_one_owned_release_until_native_result(
    runtime_peer: Any,
) -> None:
    peer, owner, _clock = runtime_peer
    releasing = asyncio.create_task(
        owner.async_release(peer.entry.entry_id, authorize=_allowed)
    )
    event = await _release_request(peer)
    session = async_get_sessions(peer.hass).get(peer.entry.entry_id)
    assert session is not None
    releasing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await releasing
    # The runtime retains the actual transport waiter rather than moving the
    # command to its uncertain late table or emitting another release.
    assert event["command_id"] in session.pending
    assert event["command_id"] not in session.late
    joining = asyncio.create_task(
        owner.async_release(peer.entry.entry_id, authorize=_allowed)
    )
    try:
        await _quiet(peer.panel.client)
        assert not joining.done()
        await peer.panel.answer(event, "applied", result={"pending": False})
        assert (await joining).status == "applied"
        assert event["command_id"] not in session.pending
        assert event["command_id"] not in session.late
        repeated = await owner.async_release(peer.entry.entry_id, authorize=_allowed)
        assert repeated.status == "already_sent"
        await _quiet(peer.panel.client)
    finally:
        if not joining.done():
            joining.cancel()
        await asyncio.gather(joining, return_exceptions=True)


async def test_prior_apply_unknown_command_is_retained_by_release(
    runtime_peer: Any,
) -> None:
    peer, owner, _clock = runtime_peer
    await _edit(peer, "sensor.manual_orphan", "automatic")
    applying = await peer.panel.manage()
    assert applying["op"] == "entity_filter.apply"
    await peer.panel.answer(applying, "failed", code="unknown_command")
    await peer.hass.async_block_till_done()
    for _ in range(2):
        result = await owner.async_release(peer.entry.entry_id, authorize=_allowed)
        assert (result.status, result.reason) == ("unavailable", "unknown_command")
    await _quiet(peer.panel.client)


async def test_release_waits_for_uncertain_apply_actual_late_settlement(
    runtime_peer: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    peer, owner, _clock = runtime_peer
    monkeypatch.setattr(delivery, "COMMAND_TIMEOUT", 0.05)
    await _edit(peer, "sensor.manual_orphan", "automatic")
    applying = await peer.panel.manage()
    assert applying["op"] == "entity_filter.apply"
    await peer.hass.async_block_till_done()
    session = async_get_sessions(peer.hass).get(peer.entry.entry_id)
    assert session is not None
    assert applying["command_id"] in session.late
    result = await owner.async_release(peer.entry.entry_id, authorize=_allowed)
    assert (result.status, result.reason) == ("unavailable", "busy")
    await _quiet(peer.panel.client)
    await peer.panel.answer(applying, "applied", result={"pending": False})
    assert applying["command_id"] not in session.late
    releasing = asyncio.create_task(
        owner.async_release(peer.entry.entry_id, authorize=_allowed)
    )
    event = await _release_request(peer)
    await peer.panel.answer(event, "applied", result={"pending": False})
    assert (await releasing).status == "applied"


@pytest.mark.parametrize("ending", ["unload", "stop"])
async def test_lifecycle_closes_pending_release_and_joins_owned_work(
    runtime_peer: Any, ending: str
) -> None:
    peer, owner, clock = runtime_peer
    releasing = asyncio.create_task(
        owner.async_release(peer.entry.entry_id, authorize=_allowed)
    )
    event = await _release_request(peer)
    session = async_get_sessions(peer.hass).get(peer.entry.entry_id)
    assert session is not None
    assert event["command_id"] in session.pending
    if ending == "unload":
        assert await peer.hass.config_entries.async_unload(peer.entry.entry_id)
    else:
        peer.hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await peer.hass.async_block_till_done()
    assert releasing.done()
    await asyncio.gather(releasing, return_exceptions=True)
    assert async_get_sessions(peer.hass).get(peer.entry.entry_id) is None
    assert not session.pending
    assert not session.late
    assert clock.pending == []
    if ending == "stop":
        assert async_get_filter_runtime(peer.hass) is None


@pytest.mark.parametrize("runtime_owner", [False], indirect=True)
async def test_default_runtime_refuses_release_without_calling_authorizer(
    handover_peer: HandoverPeer, runtime_owner: Any
) -> None:
    peer = handover_peer
    owner = async_get_filter_runtime(peer.hass)
    assert owner is not None

    async def forbidden() -> bool:
        pytest.fail("The default-disabled runtime must not authorize release")

    result = await owner.async_release(peer.entry.entry_id, authorize=forbidden)
    assert (result.status, result.reason) == ("unavailable", "entry_unavailable")
    # Entry setup can independently request its existing diagnostic snapshot.
    await peer.panel.client.send_json_auto_id({"type": "ping"})
    async with asyncio.timeout(5):
        while True:
            message = await peer.panel.client.receive_json()
            if message["type"] == "pong":
                break
            event = message["event"]
            assert event["op"] == "snapshot", event
            await peer.panel.reply(
                event, "applied", result={"health": HEALTH_LINE, "status": STATUS_BODY}
            )
