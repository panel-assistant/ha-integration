"""Publication policy through real Core documents and authenticated sessions.

The clock controls only publication timers and the shared monotonic clock.
Core sockets, executor jobs and asyncio timeout enforcement use the real loop.
"""

import asyncio
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass
from typing import Any

import pytest

from custom_components.panel_assistant import entity_filter_delivery as delivery
from custom_components.panel_assistant import entity_filter_handover as handover
from custom_components.panel_assistant import entity_filter_publication as publication
from custom_components.panel_assistant.entity_filter_publication import (
    PanelFilterPublisher,
)
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests.test_entity_filter_delivery_plan import _second_dashboard
from tests.test_entity_filter_documents import _config, _save, _settle
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_handover import HandoverPeer
from tests.test_entity_filter_handover import handover_peer as handover_peer
from tests.test_entity_filter_handover_delivery import _quiet
from tests.test_entity_filter_reconciliation import _BASELINE, _manual, _seed
from tests.test_entity_filter_shadow_transport import peer as peer
from tests.test_management import MANAGED, _connect
from tests.test_transport import WsClientFactory
from tests.test_transport import entry as entry


@dataclass
class PublicationTimer:
    due: float
    callback: Callable[..., Any]
    args: tuple[Any, ...]
    cancelled: bool = False

    def cancel(self) -> None:
        self.cancelled = True


class PublicationClock:
    """Keep Core timing real while controlling publication scheduling."""

    def __init__(self, loop: Any) -> None:
        self.real_call_later = loop.call_later
        # Start on a whole second so crossing a power of two cannot round
        # an exact deadline down to a fraction short of its interval.
        self.now = float(int(loop.time()))
        self.timers: list[PublicationTimer] = []

    def time(self) -> float:
        return self.now

    def call_later(
        self, delay: float, callback: Callable[..., Any], *args: Any, **kwargs: Any
    ) -> Any:
        if isinstance(getattr(callback, "__self__", None), PanelFilterPublisher):
            timer = PublicationTimer(self.now + delay, callback, args)
            self.timers.append(timer)
            return timer
        return self.real_call_later(delay, callback, *args, **kwargs)

    @property
    def pending(self) -> list[PublicationTimer]:
        return sorted(
            (timer for timer in self.timers if not timer.cancelled),
            key=lambda timer: timer.due,
        )

    def advance(self, seconds: float) -> None:
        self.now += seconds
        for timer in self.pending:
            if timer.due <= self.now:
                timer.cancel()
                timer.callback(*timer.args)


@pytest.fixture
async def publication_peer(
    handover_peer: HandoverPeer,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[tuple[HandoverPeer, PanelFilterPublisher, PublicationClock]]:
    peer = handover_peer
    await _seed(peer)
    hass_read_only_user.mock_policy({"entities": True})
    await peer.report_applied(
        authority="server", hash=filter_hash(_BASELINE), count=len(_BASELINE)
    )
    clock = PublicationClock(peer.hass.loop)
    monkeypatch.setattr(publication, "monotonic", clock.time)
    monkeypatch.setattr(delivery, "monotonic", clock.time)
    monkeypatch.setattr(peer.hass.loop, "call_later", clock.call_later)
    publisher = PanelFilterPublisher(peer.hass, peer.entry.entry_id)
    try:
        yield peer, publisher, clock
    finally:
        await publisher.async_close()


@pytest.fixture
async def first_handover_publication_peer(
    handover_peer: HandoverPeer,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[
    tuple[
        HandoverPeer,
        PanelFilterPublisher,
        PublicationClock,
        handover.PanelHandoverPreparation,
    ]
]:
    peer = handover_peer
    preparation = await _seed(peer)
    assert preparation.applied is not None
    assert preparation.applied["authority"] == "panel"
    assert preparation.applied["count"] == 2
    clock = PublicationClock(peer.hass.loop)
    monkeypatch.setattr(publication, "monotonic", clock.time)
    monkeypatch.setattr(delivery, "monotonic", clock.time)
    monkeypatch.setattr(peer.hass.loop, "call_later", clock.call_later)
    publisher = PanelFilterPublisher(peer.hass, peer.entry.entry_id)
    try:
        yield peer, publisher, clock, preparation
    finally:
        await publisher.async_close()


async def _pin(peer: HandoverPeer, entity_id: str) -> None:
    peer.hass.states.async_set(entity_id, "off")
    await _manual(peer, entity_id, "pinned")


def _start(
    peer: HandoverPeer,
    publisher: PanelFilterPublisher,
    preparation: handover.PanelHandoverPreparation | None = None,
) -> asyncio.Task[Any]:
    task: asyncio.Task[Any] = asyncio.create_task(publisher.async_update(preparation))
    peer.native.calls.append(task)
    return task


async def _answer(
    peer: HandoverPeer,
    wanted: tuple[str, ...],
    *,
    task: asyncio.Task[Any] | None = None,
    outcome: str = "applied",
    pending: bool = False,
) -> Any:
    event = await peer.panel.manage()
    assert event["op"] == "entity_filter.apply", event
    assert event["args"] == {
        "hash": filter_hash(wanted),
        "entity_ids": list(wanted),
    }
    fields = (
        {"result": {"pending": pending}} if outcome == "applied" else {"code": "failed"}
    )
    assert (await peer.panel.answer(event, outcome, **fields))["success"]
    if task is not None:
        result = await task
        assert result.status == ("applied" if outcome == "applied" else "unavailable")
        return result
    await peer.hass.async_block_till_done()
    return None


async def _deferred(publisher: PanelFilterPublisher) -> None:
    result = await publisher.async_update()
    assert (result.status, result.reason) == ("unavailable", "publication_deferred")


async def _answer_deferred_handover(
    peer: HandoverPeer,
    wanted: tuple[str, ...] | None,
    *,
    outcome: str = "applied",
) -> None:
    """Answer fresh native reads until the timer-owned transaction finishes."""
    finished = asyncio.create_task(peer.hass.async_block_till_done())
    applied = False
    reads: list[str] = []
    try:
        async with asyncio.timeout(8):
            while True:
                receiving = asyncio.create_task(peer.panel.manage())
                try:
                    ready, _ = await asyncio.wait(
                        (finished, receiving), return_when=asyncio.FIRST_COMPLETED
                    )
                    if finished in ready:
                        await finished
                        break
                    event = receiving.result()
                    if event["op"] == "entity_filter.apply":
                        assert wanted is not None, event
                        assert not applied
                        assert event["args"] == {
                            "hash": filter_hash(wanted),
                            "entity_ids": list(wanted),
                        }
                        fields = (
                            {"result": {"pending": False}}
                            if outcome == "applied"
                            else {"code": "failed"}
                        )
                        assert (await peer.panel.answer(event, outcome, **fields))[
                            "success"
                        ]
                        applied = True
                    else:
                        reads.append(event["op"])
                        await peer.answer(event, peer.result(event))
                finally:
                    if not receiving.done():
                        receiving.cancel()
                    await asyncio.gather(receiving, return_exceptions=True)
    finally:
        if not finished.done():
            finished.cancel()
        await asyncio.gather(finished, return_exceptions=True)
    assert "config.values" in reads
    assert "dashboard.entities.evidence" in reads
    assert applied == (wanted is not None)
    await _quiet(peer.panel.client)


async def test_first_panel_authority_handover_survives_twenty_second_deferral(
    first_handover_publication_peer: Any,
) -> None:
    peer, publisher, clock, preparation = first_handover_publication_peer
    start = clock.time()
    result = await publisher.async_update(preparation)
    assert (result.status, result.reason) == ("unavailable", "publication_deferred")
    assert len(clock.pending) == 1 and clock.pending[0].due == start + 20
    clock.advance(19)
    await _quiet(peer.panel.client)
    clock.advance(1)
    await _answer_deferred_handover(peer, _BASELINE)
    assert clock.pending == []


@pytest.mark.parametrize("change", ["source", "permission"])
async def test_deferred_first_handover_freshly_reads_then_refuses_changed_custody(
    first_handover_publication_peer: Any,
    hass_read_only_user: Any,
    change: str,
) -> None:
    peer, publisher, clock, preparation = first_handover_publication_peer
    assert (await publisher.async_update(preparation)).reason == "publication_deferred"
    if change == "source":
        await _save(peer.hass, _config("light.second"))
        await _settle(peer.hass)
    else:
        hass_read_only_user.mock_policy(
            {"entities": {"entity_ids": {"light.first": True, "light.second": True}}}
        )
    clock.advance(20)
    await _answer_deferred_handover(peer, None)
    assert clock.pending == []


async def test_first_handover_fresh_retry_survives_six_hundred_second_budget(
    first_handover_publication_peer: Any,
    hass_read_only_user: Any,
) -> None:
    peer, publisher, clock, preparation = first_handover_publication_peer
    hass_read_only_user.mock_policy({"entities": True})
    first_offer = clock.time() + 20
    wanted = _BASELINE
    for entity_id in (None, "sensor.added_a"):
        if entity_id is not None:
            await _pin(peer, entity_id)
            wanted = tuple(sorted((*wanted, entity_id)))
            preparation = await peer.finish(peer.start())
            assert preparation.status == "prepared"
        assert (await publisher.async_update(preparation)).reason == (
            "publication_deferred"
        )
        clock.advance(20)
        await _answer_deferred_handover(peer, wanted, outcome="failed")
    await _pin(peer, "sensor.added_b")
    wanted = tuple(sorted((*wanted, "sensor.added_b")))
    preparation = await peer.finish(peer.start())
    assert preparation.status == "prepared"
    assert (await publisher.async_update(preparation)).reason == "publication_deferred"
    assert len(clock.pending) == 1
    assert clock.pending[0].due == first_offer + 600
    clock.advance(first_offer + 600 - clock.time() - 1)
    await _quiet(peer.panel.client)
    clock.advance(1)
    await _answer_deferred_handover(peer, wanted)
    assert clock.pending == []


async def test_stale_supplied_additions_are_refused_before_scheduling(
    publication_peer: Any,
    hass_read_only_user: Any,
) -> None:
    peer, publisher, clock = publication_peer
    await _pin(peer, "sensor.added_a")
    preparation = await handover.async_prepare_server_reconciliation(
        peer.hass, peer.entry.entry_id
    )
    assert preparation.status == "prepared"
    hass_read_only_user.mock_policy(
        {"entities": {"entity_ids": dict.fromkeys(_BASELINE, True)}}
    )
    result = await publisher.async_update(preparation)
    assert (result.status, result.reason) == (
        "unavailable",
        "identity_or_permission_changed",
    )
    assert clock.pending == []
    await _quiet(peer.panel.client)


async def test_stale_supplied_scope_preserves_deadline_and_cannot_create_urgency(
    publication_peer: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
) -> None:
    peer, publisher, clock = publication_peer
    assert (await publisher.async_update()).status == "already_sent"
    await _second_dashboard(peer.hass, peer.native, hass_ws_client)
    stale = await handover.async_prepare_server_reconciliation(
        peer.hass, peer.entry.entry_id
    )
    assert stale.status == "prepared" and stale.plan is not None
    assert stale.plan.scope == ("lovelace", "second-dashboard")
    await peer.service.async_remove_panel(peer.entry.entry_id)
    await peer.service.async_set_panel_scope(
        peer.entry.entry_id, "/lovelace", hass_read_only_user.id
    )
    await _settle(peer.hass)
    await _pin(peer, "sensor.added_a")
    await _deferred(publisher)
    due = clock.pending[0].due
    clock.advance(5)
    result = await publisher.async_update(stale)
    assert (result.status, result.reason) == (
        "unavailable",
        "identity_or_permission_changed",
    )
    assert len(clock.pending) == 1 and clock.pending[0].due == due
    await _deferred(publisher)
    assert len(clock.pending) == 1 and clock.pending[0].due == due
    await _quiet(peer.panel.client)
    clock.advance(15)
    await _answer(peer, tuple(sorted((*_BASELINE, "sensor.added_a"))))


@pytest.mark.parametrize("matching", ["applied", "pending"])
async def test_matching_server_report_suppresses_publication(
    publication_peer: Any, matching: str
) -> None:
    peer, publisher, clock = publication_peer
    if matching == "pending":
        await peer.report_applied(
            hash="a" * 16, count=2, pending=filter_hash(_BASELINE)
        )
    for _ in range(3):
        result = await publisher.async_update()
        assert result.status == "already_sent"
    assert (result.status, result.filter_hash) == (
        "already_sent",
        filter_hash(_BASELINE),
    )
    assert clock.pending == []
    await _quiet(peer.panel.client)


@pytest.mark.parametrize("change", ["authority", "permission"])
async def test_matching_supplied_preparation_requires_current_authority_and_permission(
    publication_peer: Any, hass_read_only_user: Any, change: str
) -> None:
    peer, publisher, clock = publication_peer
    preparation = await handover.async_prepare_server_reconciliation(
        peer.hass, peer.entry.entry_id
    )
    assert preparation.status == "prepared"
    if change == "authority":
        await peer.report_applied(authority="panel")
    else:
        hass_read_only_user.mock_policy(
            {"entities": {"entity_ids": {"light.first": True}}}
        )
    result = await publisher.async_update(preparation)
    assert (result.status, result.reason) == (
        "unavailable",
        "identity_or_permission_changed",
    )
    assert clock.pending == []
    await _quiet(peer.panel.client)


async def test_changed_wanted_resets_twenty_seconds_and_repeated_wakes_coalesce(
    publication_peer: Any,
) -> None:
    peer, publisher, clock = publication_peer
    assert (await publisher.async_update()).status == "already_sent"
    await _pin(peer, "sensor.added_a")
    changed_at = clock.time()
    await _deferred(publisher)
    assert len(clock.pending) == 1
    assert clock.pending[0].due == changed_at + 20
    clock.advance(10)
    for _ in range(5):
        publisher.notify()
    await peer.hass.async_block_till_done()
    assert len(clock.pending) == 1
    assert clock.pending[0].due == changed_at + 20
    await _pin(peer, "sensor.added_b")
    await _deferred(publisher)
    assert len(clock.pending) == 1
    assert clock.pending[0].due == changed_at + 30
    clock.advance(19)
    await _quiet(peer.panel.client)
    clock.advance(1)
    wanted = tuple(sorted((*_BASELINE, "sensor.added_a", "sensor.added_b")))
    await _answer(peer, wanted)
    assert clock.pending == []


async def test_known_embodied_removal_skips_additions_delay(
    publication_peer: Any,
) -> None:
    peer, publisher, clock = publication_peer
    assert (await publisher.async_update()).status == "already_sent"
    await _manual(peer, "sensor.manual_orphan", "automatic")
    task = _start(peer, publisher)
    await _answer(peer, ("light.first", "light.second"), task=task, pending=True)
    assert clock.pending == []


async def test_unknown_failed_membership_cannot_establish_removal_only(
    publication_peer: Any,
) -> None:
    peer, publisher, clock = publication_peer
    await peer.report_applied(hash="a" * 16, count=50)
    await _deferred(publisher)
    clock.advance(20)
    await _answer(peer, _BASELINE, outcome="failed")
    await peer.report_applied(hash="b" * 16, count=2)
    await _manual(peer, "sensor.manual_orphan", "automatic")
    changed_at = clock.time()
    await _deferred(publisher)
    assert clock.pending[0].due == changed_at + 20
    await _quiet(peer.panel.client)


async def test_no_set_skips_delay_for_current_confirmed_plan(
    publication_peer: Any,
) -> None:
    peer, publisher, clock = publication_peer
    await peer.report_applied(hash="", count=0)
    await _answer(peer, _BASELINE, task=_start(peer, publisher))
    assert clock.pending == []


async def test_actual_changed_scope_skips_delay_but_first_scope_does_not(
    publication_peer: Any, hass_ws_client: WsClientFactory
) -> None:
    peer, publisher, clock = publication_peer
    await peer.report_applied(hash="a" * 16, count=2)
    await _deferred(publisher)
    assert len(clock.pending) == 1
    await _second_dashboard(peer.hass, peer.native, hass_ws_client)
    wanted = tuple(sorted((*_BASELINE, "light.alpha", "sensor.temperature")))
    await _answer(peer, wanted, task=_start(peer, publisher))
    assert clock.pending == []


async def test_two_additions_per_six_hundred_seconds_survive_session_and_no_set(
    publication_peer: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    peer, publisher, clock = publication_peer
    assert (await publisher.async_update()).status == "already_sent"
    wanted = _BASELINE
    first_offer = clock.time() + 20
    for entity_id in ("sensor.added_a", "sensor.added_b"):
        await _pin(peer, entity_id)
        wanted = tuple(sorted((*wanted, entity_id)))
        await _deferred(publisher)
        clock.advance(20)
        await _answer(peer, wanted)
        await peer.report_applied(hash=filter_hash(wanted), count=len(wanted))

    original = peer.panel
    replacement = await _connect(
        peer.hass, hass_ws_client, hass_read_only_access_token, MANAGED
    )
    try:
        current = async_get_sessions(peer.hass).get(peer.entry.entry_id)
        assert current is not None
        current.capabilities |= {"entity_filter"}  # Fixture-only dormant grant.
        peer.panel = replacement
        await peer.report_applied(hash="", count=0)
        await _pin(peer, "sensor.added_c")
        wanted = tuple(sorted((*wanted, "sensor.added_c")))
        await _deferred(publisher)
        assert len(clock.pending) == 1
        assert clock.pending[0].due == first_offer + 600
        clock.advance(579)
        await _quiet(peer.panel.client)
        clock.advance(1)
        await _answer(peer, wanted)
    finally:
        peer.panel = original
        await replacement.client.close()


async def test_failed_offers_consume_additions_budget(
    publication_peer: Any,
) -> None:
    peer, publisher, clock = publication_peer
    await peer.report_applied(hash="", count=0)
    first_offer = clock.time()
    await _answer(peer, _BASELINE, task=_start(peer, publisher), outcome="failed")
    await _pin(peer, "sensor.added_a")
    wanted = tuple(sorted((*_BASELINE, "sensor.added_a")))
    await _answer(peer, wanted, task=_start(peer, publisher), outcome="failed")
    await _pin(peer, "sensor.added_b")
    await _deferred(publisher)
    assert len(clock.pending) == 1
    assert clock.pending[0].due == first_offer + 600
    await _quiet(peer.panel.client)


async def test_timer_reprepares_latest_source_without_reusing_waiting_plan(
    publication_peer: Any,
) -> None:
    peer, publisher, clock = publication_peer
    assert (await publisher.async_update()).status == "already_sent"
    peer.hass.states.async_set("light.added_a", "off")
    peer.hass.states.async_set("light.added_b", "off")
    await _save(peer.hass, _config("light.added_a"))
    await _settle(peer.hass)
    await _deferred(publisher)
    clock.advance(10)
    await _save(peer.hass, _config("light.added_b"))
    await _settle(peer.hass)
    clock.advance(10)
    await peer.hass.async_block_till_done()
    assert len(clock.pending) == 1
    assert clock.pending[0].due == clock.time() + 20
    await _quiet(peer.panel.client)
    clock.advance(20)
    wanted = tuple(sorted((*_BASELINE, "light.added_b")))
    await _answer(peer, wanted)


@pytest.mark.parametrize("change", ["source", "permission", "close"])
async def test_final_guard_refuses_change_after_payload_preparation(
    publication_peer: Any,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    peer, publisher, clock = publication_peer
    await peer.report_applied(hash="", count=0)
    ready, resume = asyncio.Event(), asyncio.Event()
    executor = peer.hass.async_add_executor_job

    async def paused_payload(target: Any, *args: Any) -> Any:
        result = await executor(target, *args)
        if target.__module__ == delivery.__name__:
            ready.set()
            await resume.wait()
        return result

    monkeypatch.setattr(peer.hass, "async_add_executor_job", paused_payload)
    updating = _start(peer, publisher)
    try:
        async with asyncio.timeout(5):
            await ready.wait()
        if change == "source":
            await _save(peer.hass, _config("light.second"))
            await peer.service.async_refresh()
        elif change == "permission":
            hass_read_only_user.mock_policy(
                {"entities": {"entity_ids": {"light.first": True}}}
            )
        else:
            await publisher.async_close()
        resume.set()
        if change == "close":
            with pytest.raises(asyncio.CancelledError):
                await updating
        else:
            result = await updating
            assert (result.status, result.reason) == (
                "unavailable",
                "identity_or_permission_changed",
            )
        assert clock.pending == []
        await _quiet(peer.panel.client)
    finally:
        resume.set()


async def test_confirmed_write_subscription_and_document_stop_own_lifecycle(
    publication_peer: Any,
) -> None:
    peer, publisher, clock = publication_peer
    assert (await publisher.async_update()).status == "already_sent"
    publisher.start()
    publisher.start()
    await _pin(peer, "sensor.added_a")
    await peer.hass.async_block_till_done()
    assert len(clock.pending) == 1
    clock.advance(20)
    wanted = tuple(sorted((*_BASELINE, "sensor.added_a")))
    await _answer(peer, wanted)
    await peer.report_applied(hash=filter_hash(wanted), count=len(wanted))
    await _pin(peer, "sensor.added_b")
    await peer.hass.async_block_till_done()
    assert len(clock.pending) == 1
    peer.service.async_stop()
    assert clock.pending == []
    publisher.notify()
    clock.advance(600)
    assert (await publisher.async_update()).reason == "closed"
    await _quiet(peer.panel.client)


async def test_caller_cancellation_keeps_owned_offer_until_reply(
    publication_peer: Any,
) -> None:
    peer, publisher, _clock = publication_peer
    await peer.report_applied(hash="", count=0)
    updating = _start(peer, publisher)
    event = await peer.panel.manage()
    assert event["op"] == "entity_filter.apply"
    updating.cancel()
    with pytest.raises(asyncio.CancelledError):
        await updating
    wanted_hash = event["args"]["hash"]
    await peer.panel.answer(event, "applied", result={"pending": True})
    await peer.hass.async_block_till_done()
    await peer.report_applied(pending=wanted_hash)
    assert (await publisher.async_update()).status == "already_sent"
    await _quiet(peer.panel.client)
