"""Sustained-rejection warnings through actual Core management and Repairs.

Only publication/Repair deadline clocks are controlled. Native results, session
replacement, authorization, Stores and the issue registry use their real callers.
"""

import asyncio
from collections.abc import AsyncGenerator, Callable
from typing import Any

import pytest
from homeassistant.helpers import issue_registry as ir

from custom_components.panel_assistant import entity_filter_delivery as delivery
from custom_components.panel_assistant import repairs_entity_filter as repair
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.entity_filter_handover import (
    async_prepare_server_reconciliation,
)
from custom_components.panel_assistant.entity_filter_publication import (
    PanelFilterPublisher,
)
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_handover import HandoverPeer
from tests.test_entity_filter_handover import handover_peer as handover_peer
from tests.test_entity_filter_handover_delivery import _quiet
from tests.test_entity_filter_publication import (
    PublicationClock,
    PublicationTimer,
    _answer,
    _deferred,
    _pin,
    _start,
)
from tests.test_entity_filter_publication import publication_peer as publication_peer
from tests.test_entity_filter_reconciliation import _BASELINE
from tests.test_entity_filter_shadow_transport import peer as peer
from tests.test_management import MANAGED, _connect
from tests.test_transport import WsClientFactory
from tests.test_transport import entry as entry


@pytest.fixture
async def convergence_peer(
    publication_peer: Any, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[tuple[HandoverPeer, PanelFilterPublisher, PublicationClock]]:
    native, previous, clock = publication_peer
    await previous.async_close()
    monkeypatch.setattr(repair, "monotonic", clock.time)

    def call_later(
        delay: float, callback: Callable[..., Any], *args: Any, **kwargs: Any
    ) -> Any:
        if isinstance(
            getattr(callback, "__self__", None), repair.EntityFilterConvergenceRepair
        ):
            timer = PublicationTimer(clock.time() + delay, callback, args)
            clock.timers.append(timer)
            return timer
        return clock.call_later(delay, callback, *args, **kwargs)

    monkeypatch.setattr(native.hass.loop, "call_later", call_later)
    publisher = PanelFilterPublisher(
        native.hass, native.entry.entry_id, entry=native.entry
    )
    try:
        yield native, publisher, clock
    finally:
        await publisher.async_close()


def _issue(peer: HandoverPeer) -> Any:
    return ir.async_get(peer.hass).async_get_issue(
        DOMAIN, repair.entity_filter_not_converged_issue_id(peer.entry.entry_id)
    )


def _deadlines(clock: PublicationClock) -> list[PublicationTimer]:
    return [
        timer
        for timer in clock.pending
        if isinstance(
            getattr(timer.callback, "__self__", None),
            repair.EntityFilterConvergenceRepair,
        )
    ]


async def _reject(peer: HandoverPeer, publisher: PanelFilterPublisher) -> None:
    await peer.report_applied(hash="", count=0)
    await _answer(peer, _BASELINE, task=_start(peer, publisher), outcome="failed")


async def _warning(
    peer: HandoverPeer, publisher: PanelFilterPublisher, clock: PublicationClock
) -> None:
    await _reject(peer, publisher)
    clock.advance(repair.NOT_CONVERGED_REPAIR_AFTER)
    await peer.hass.async_block_till_done()
    assert _issue(peer) is not None


async def test_warning_is_exactly_due_and_same_hash_already_sent_does_not_clear_age(
    convergence_peer: Any,
) -> None:
    peer, publisher, clock = convergence_peer
    await _reject(peer, publisher)
    assert _issue(peer) is None
    clock.advance(1799)
    await peer.hass.async_block_till_done()
    assert _issue(peer) is None
    result = await publisher.async_update()
    assert (result.status, result.filter_hash) == (
        "already_sent",
        filter_hash(_BASELINE),
    )
    assert _issue(peer) is None
    clock.advance(1)
    await peer.hass.async_block_till_done()
    issue = _issue(peer)
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.translation_key == repair.ISSUE_ENTITY_FILTER_NOT_CONVERGED
    await _quiet(peer.panel.client)


@pytest.mark.parametrize("matching", ["applied", "pending"])
async def test_current_matching_native_status_clears_warning(
    convergence_peer: Any, matching: str
) -> None:
    peer, publisher, clock = convergence_peer
    await _warning(peer, publisher, clock)
    if matching == "applied":
        await peer.report_applied(hash=filter_hash(_BASELINE), count=len(_BASELINE))
    else:
        await peer.report_applied(
            hash="a" * 16, count=2, pending=filter_hash(_BASELINE)
        )
    assert (await publisher.async_update()).status == "already_sent"
    assert _issue(peer) is None
    clock.advance(3600)
    await peer.hass.async_block_till_done()
    assert _issue(peer) is None
    await _quiet(peer.panel.client)


@pytest.mark.parametrize("terminal", ["accepted", "unknown_command"])
async def test_real_late_native_terminal_result_clears_timeout_warning(
    convergence_peer: Any, monkeypatch: pytest.MonkeyPatch, terminal: str
) -> None:
    peer, publisher, clock = convergence_peer
    await peer.report_applied(hash="", count=0)
    monkeypatch.setattr(delivery, "COMMAND_TIMEOUT", 0.01)
    updating = _start(peer, publisher)
    event = await peer.panel.manage()
    assert event["op"] == "entity_filter.apply"
    result = await updating
    assert result.status == "unavailable"
    session = async_get_sessions(peer.hass).get(peer.entry.entry_id)
    assert session is not None and event["command_id"] in session.late
    clock.advance(1800)
    await peer.hass.async_block_till_done()
    assert _issue(peer) is not None
    if terminal == "accepted":
        response = await peer.panel.answer(event, "applied", result={"pending": False})
    else:
        response = await peer.panel.answer(event, "failed", code="unknown_command")
    assert response["success"]
    await peer.hass.async_block_till_done()
    assert _issue(peer) is None
    assert event["command_id"] not in session.late
    clock.advance(3600)
    await peer.hass.async_block_till_done()
    assert _issue(peer) is None
    await _quiet(peer.panel.client)


async def test_changed_wanted_hash_starts_a_new_failure_age(
    convergence_peer: Any,
) -> None:
    peer, publisher, clock = convergence_peer
    await _warning(peer, publisher, clock)
    await _pin(peer, "sensor.changed_wanted")
    wanted = tuple(sorted((*_BASELINE, "sensor.changed_wanted")))
    await _answer(peer, wanted, task=_start(peer, publisher), outcome="failed")
    assert _issue(peer) is None
    clock.advance(1799)
    await peer.hass.async_block_till_done()
    assert _issue(peer) is None
    clock.advance(1)
    await peer.hass.async_block_till_done()
    assert _issue(peer) is not None


@pytest.mark.parametrize("reason", ["debounce", "budget"])
async def test_publication_deferral_without_failed_offer_has_no_repair_deadline(
    convergence_peer: Any, reason: str
) -> None:
    peer, publisher, clock = convergence_peer
    if reason == "budget":
        await publisher.async_close()
        publisher = PanelFilterPublisher(
            peer.hass,
            peer.entry.entry_id,
            entry=peer.entry,
            additions=[clock.time(), clock.time()],
        )
    try:
        await _pin(peer, "sensor.deferred")
        await _deferred(publisher)
        assert _deadlines(clock) == []
        assert _issue(peer) is None
        assert clock.pending[0].due == clock.time() + (
            20 if reason == "debounce" else 600
        )
        await _quiet(peer.panel.client)
    finally:
        await publisher.async_close()


async def test_offline_preparation_never_starts_a_failure_episode(
    convergence_peer: Any,
) -> None:
    peer, publisher, clock = convergence_peer
    session = async_get_sessions(peer.hass).get(peer.entry.entry_id)
    assert session is not None
    await peer.panel.client.send_json_auto_id(
        {"type": "unsubscribe_events", "subscription": session.subscription_id}
    )
    assert (await peer.panel.client.receive_json())["success"]
    assert async_get_sessions(peer.hass).get(peer.entry.entry_id) is None
    await peer.hass.async_block_till_done()
    assert (await publisher.async_update()).status == "unavailable"
    clock.advance(3600)
    await peer.hass.async_block_till_done()
    assert _issue(peer) is None
    assert _deadlines(clock) == []


async def test_replacement_requires_its_own_failure_and_old_result_cannot_clear_it(
    convergence_peer: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    peer, publisher, clock = convergence_peer
    await peer.report_applied(hash="", count=0)
    monkeypatch.setattr(delivery, "COMMAND_TIMEOUT", 0.01)
    updating = _start(peer, publisher)
    old_event = await peer.panel.manage()
    assert (await updating).status == "unavailable"
    monkeypatch.setattr(delivery, "COMMAND_TIMEOUT", 30)
    clock.advance(1799)
    original = peer.panel
    replacement = await _connect(
        peer.hass, hass_ws_client, hass_read_only_access_token, MANAGED
    )
    try:
        session = async_get_sessions(peer.hass).get(peer.entry.entry_id)
        assert session is not None and session.token != original.token
        session.capabilities |= {"entity_filter"}  # Fixture-only dormant grant.
        peer.panel = replacement
        await peer.report_applied(hash="", count=0)
        clock.advance(1)
        await peer.hass.async_block_till_done()
        assert _issue(peer) is None
        await _answer(peer, _BASELINE, task=_start(peer, publisher), outcome="failed")
        clock.advance(0)
        await peer.hass.async_block_till_done()
        assert _issue(peer) is not None
        closed = await original.client.receive_json()
        assert closed["event"] == {
            "kind": "session_closed",
            "reason": "superseded",
        }
        rejected = await original.answer(
            old_event, "applied", result={"pending": False}
        )
        assert rejected["success"] is False
        assert _issue(peer) is not None
        await peer.report_applied(hash=filter_hash(_BASELINE), count=len(_BASELINE))
        assert (await publisher.async_update()).status == "already_sent"
        assert _issue(peer) is None
    finally:
        peer.panel = original
        await replacement.client.close()


@pytest.mark.parametrize("change", ["release", "close", "remove", "permission_revoked"])
async def test_warning_cleanup_follows_actual_owner_lifecycle(
    convergence_peer: Any, hass_read_only_user: Any, change: str
) -> None:
    peer, publisher, clock = convergence_peer
    if change == "permission_revoked":
        await _reject(peer, publisher)
        clock.advance(1799)
    else:
        await _warning(peer, publisher, clock)
    if change == "release":

        async def authorized() -> bool:
            return True

        releasing = asyncio.create_task(
            publisher.async_release(current=lambda: True, authorize=authorized)
        )
        event = await peer.panel.manage()
        assert (event["op"], event["args"]) == ("entity_filter.release", {})
        assert (await peer.panel.answer(event, "applied", result={"pending": False}))[
            "success"
        ]
        assert (await releasing).status == "applied"
    elif change == "close":
        await publisher.async_close()
    elif change == "remove":
        assert await peer.hass.config_entries.async_remove(peer.entry.entry_id)
    else:
        hass_read_only_user.mock_policy({"entities": False})
        clock.advance(1)
    await peer.hass.async_block_till_done()
    assert _issue(peer) is None
    clock.advance(3600)
    await peer.hass.async_block_till_done()
    assert _issue(peer) is None


async def test_cancelled_before_first_step_does_not_stall_next_failure(
    convergence_peer: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    peer, publisher, clock = convergence_peer
    await _reject(peer, publisher)
    await peer.report_applied(hash=filter_hash(_BASELINE), count=len(_BASELINE))
    matching = await async_prepare_server_reconciliation(peer.hass, peer.entry.entry_id)
    assert matching.status == "prepared"
    create_task = peer.hass.async_create_task
    scheduled = False

    def observe_scheduling(target: Any, name: str, **kwargs: Any) -> Any:
        nonlocal scheduled
        task = create_task(target, name, **kwargs)
        if name.startswith("filter convergence repair "):
            scheduled = True
        return task

    monkeypatch.setattr(peer.hass, "async_create_task", observe_scheduling)
    clock.advance(1800)
    assert scheduled
    assert publisher._repair is not None
    publisher._repair.prepared(matching)
    await peer.hass.async_block_till_done()
    assert _issue(peer) is None
    await peer.report_applied(hash="", count=0)
    await _pin(peer, "sensor.next_failure")
    wanted = tuple(sorted((*_BASELINE, "sensor.next_failure")))
    await _answer(peer, wanted, task=_start(peer, publisher), outcome="failed")
    clock.advance(1800)
    await peer.hass.async_block_till_done()
    assert _issue(peer) is not None
