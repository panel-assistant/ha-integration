"""Dormant repeated filter delivery through real Core sessions and Stores.

The native peer and capability grant are fixture-only. Reconciliation receives
actual accepted-session reports and confirmed document-owner edits.
"""

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_handover as handover
from custom_components.panel_assistant.entity_filter_delivery import (
    EntityFilterDelivery,
)
from custom_components.panel_assistant.entity_filter_reconciliation import (
    PanelFilterReconciler,
)
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests.test_entity_filter_documents import _config, _save, _settle
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_handover import HandoverPeer
from tests.test_entity_filter_handover import handover_peer as handover_peer
from tests.test_entity_filter_handover_delivery import _quiet
from tests.test_entity_filter_shadow_transport import peer as peer
from tests.test_management import MANAGED, _connect
from tests.test_transport import WsClientFactory
from tests.test_transport import entry as entry

_BASELINE = ("light.first", "light.second", "sensor.manual_orphan")


async def _seed(peer: HandoverPeer) -> handover.PanelHandoverPreparation:
    preparation = await peer.finish(peer.start())
    assert isinstance(preparation, handover.PanelHandoverPreparation)
    assert preparation.status == "prepared", preparation
    assert preparation.plan is not None
    assert preparation.plan.entity_ids == _BASELINE
    peer.requests.clear()
    return preparation


async def _server(peer: HandoverPeer) -> None:
    await _seed(peer)
    await peer.report_applied(authority="server")


def _start(
    peer: HandoverPeer,
    reconciler: PanelFilterReconciler,
    preparation: handover.PanelHandoverPreparation | None = None,
) -> asyncio.Task[Any]:
    task: asyncio.Task[Any] = asyncio.create_task(
        reconciler.async_reconcile(preparation)
    )
    peer.native.calls.append(task)
    return task


async def _apply(
    peer: HandoverPeer,
    reconciler: PanelFilterReconciler,
    expected: tuple[str, ...],
    *,
    preparation: handover.PanelHandoverPreparation | None = None,
    pending: bool = False,
) -> Any:
    applying = _start(peer, reconciler, preparation)
    event = await peer.panel.manage()
    # The first command must carry the fresh intent, with no native read/import.
    assert event["op"] == "entity_filter.apply", event
    assert event["args"] == {
        "hash": filter_hash(expected),
        "entity_ids": list(expected),
    }
    assert (await peer.panel.answer(event, "applied", result={"pending": pending}))[
        "success"
    ]
    result = await applying
    assert (result.status, result.reason, result.filter_hash, result.pending) == (
        "applied",
        None,
        filter_hash(expected),
        pending,
    )
    return result


async def _manual(peer: HandoverPeer, entity_id: str, mode: str) -> None:
    current = await peer.service.async_get_document("lovelace")

    async def authorized() -> bool:
        return True

    await peer.service.manual.async_set_manual_mode(
        "lovelace",
        entity_id,
        mode,
        incarnation=current["incarnation"],
        edit_revision=current["edit_revision"],
        actor_id=peer.entry.data["transport_user_id"],
        authorize=authorized,
    )
    await _settle(peer.hass)


async def test_reconciliation_uses_current_edits_and_source_without_native_reimport(
    handover_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = handover_peer
    await _server(peer)
    hass_read_only_user.mock_policy({"entities": True})
    peer.hass.states.async_set("light.third", "off")
    await _manual(peer, "sensor.manual_orphan", "automatic")
    await _manual(peer, "light.second", "excluded")
    await _save(peer.hass, _config("light.third"))
    await _settle(peer.hass)
    reconciler = PanelFilterReconciler(peer.hass, peer.entry.entry_id)
    before = await peer.service.async_get_document("lovelace")
    await _apply(peer, reconciler, ("light.first", "light.third"))
    assert await peer.service.async_get_document("lovelace") == before
    assert (
        await Store[dict[str, Any]](
            peer.hass, 1, documents.storage_key("lovelace")
        ).async_load()
        == before
    )

    await _save(peer.hass, _config("light.first"))
    await _settle(peer.hass)
    await _apply(peer, reconciler, ("light.first",))
    assert not peer.requests


async def test_first_handover_and_new_preparations_share_session_deduplication(
    handover_peer: HandoverPeer,
) -> None:
    peer = handover_peer
    first = await _seed(peer)
    reconciler = PanelFilterReconciler(peer.hass, peer.entry.entry_id)
    await _apply(peer, reconciler, _BASELINE, preparation=first)
    await peer.report_applied(authority="server")
    for _ in range(2):
        fresh = await handover.async_prepare_server_reconciliation(
            peer.hass, peer.entry.entry_id
        )
        assert fresh.status == "prepared", fresh
        result = await reconciler.async_reconcile(fresh)
        assert (result.status, result.filter_hash) == (
            "already_sent",
            filter_hash(_BASELINE),
        )
    await _quiet(peer.panel.client)


async def test_changed_intent_can_return_to_a_previously_emitted_hash(
    handover_peer: HandoverPeer,
) -> None:
    peer = handover_peer
    await _server(peer)
    reconciler = PanelFilterReconciler(peer.hass, peer.entry.entry_id)
    await _apply(peer, reconciler, _BASELINE)
    await _manual(peer, "sensor.manual_orphan", "automatic")
    await _apply(peer, reconciler, ("light.first", "light.second"))
    peer.hass.states.async_set("sensor.manual_orphan", "off")
    await _manual(peer, "sensor.manual_orphan", "pinned")
    await _apply(peer, reconciler, _BASELINE)


async def test_pending_server_report_allows_fresh_desired_delivery(
    handover_peer: HandoverPeer,
) -> None:
    peer = handover_peer
    await _server(peer)
    await peer.report_applied(pending="a" * 16)
    reconciler = PanelFilterReconciler(peer.hass, peer.entry.entry_id)
    await _apply(peer, reconciler, _BASELINE, pending=True)
    await _quiet(peer.panel.client)


@pytest.mark.parametrize("fault", ["missing_seed", "panel", "manual", "held"])
async def test_fresh_reconciliation_requires_seeded_server_filtered_authority(
    handover_peer: HandoverPeer, fault: str
) -> None:
    peer = handover_peer
    if fault != "missing_seed":
        await _seed(peer)
    changes: dict[str, Any] = {"authority": "server"}
    if fault in {"panel", "manual"}:
        changes["authority"] = fault
    elif fault == "held":
        changes["stream"] = "held"
    await peer.report_applied(**changes)
    before = await peer.service.async_get_document("lovelace")
    reconciler = PanelFilterReconciler(peer.hass, peer.entry.entry_id)
    result = await reconciler.async_reconcile()
    assert result.status == "unavailable" and result.reason, result
    assert await peer.service.async_get_document("lovelace") == before
    await _quiet(peer.panel.client)


async def test_unknown_command_remains_closed_across_fresh_changed_preparations(
    handover_peer: HandoverPeer,
) -> None:
    peer = handover_peer
    await _server(peer)
    reconciler = PanelFilterReconciler(peer.hass, peer.entry.entry_id)
    applying = _start(peer, reconciler)
    event = await peer.panel.manage()
    assert event["op"] == "entity_filter.apply"
    await peer.panel.answer(event, "failed", code="unknown_command")
    assert (await applying).reason == "unknown_command"
    await _manual(peer, "sensor.manual_orphan", "automatic")
    for _ in range(2):
        fresh = await handover.async_prepare_server_reconciliation(
            peer.hass, peer.entry.entry_id
        )
        assert fresh.status == "prepared", fresh
        result = await reconciler.async_reconcile(fresh)
        assert (result.status, result.reason) == ("unavailable", "unknown_command")
    await _quiet(peer.panel.client)


async def test_outstanding_apply_blocks_new_preparation_and_preserves_changed_intent(
    handover_peer: HandoverPeer,
) -> None:
    peer = handover_peer
    await _server(peer)
    reconciler = PanelFilterReconciler(peer.hass, peer.entry.entry_id)
    applying = _start(peer, reconciler)
    event = await peer.panel.manage()
    assert event["op"] == "entity_filter.apply"
    busy = await reconciler.async_reconcile()
    assert (busy.status, busy.reason) == ("unavailable", "busy")
    await _quiet(peer.panel.client)
    await peer.panel.answer(event, "applied", result={"pending": False})
    assert (await applying).status == "applied"
    await _manual(peer, "sensor.manual_orphan", "automatic")
    await _apply(peer, reconciler, ("light.first", "light.second"))


async def test_preparation_itself_holds_reconciliation_slot(
    handover_peer: HandoverPeer, monkeypatch: pytest.MonkeyPatch
) -> None:
    peer = handover_peer
    await _server(peer)
    reconciler = PanelFilterReconciler(peer.hass, peer.entry.entry_id)
    ready, resume = asyncio.Event(), asyncio.Event()
    get_user = peer.hass.auth.async_get_user

    async def paused_user(user_id: str) -> Any:
        user = await get_user(user_id)
        ready.set()
        await resume.wait()
        return user

    monkeypatch.setattr(peer.hass.auth, "async_get_user", paused_user)
    applying = _start(peer, reconciler)
    try:
        async with asyncio.timeout(5):
            await ready.wait()
        busy = await reconciler.async_reconcile()
        assert (busy.status, busy.reason) == ("unavailable", "busy")
    finally:
        resume.set()
    event = await peer.panel.manage()
    assert event["op"] == "entity_filter.apply"
    await peer.panel.answer(event, "applied", result={"pending": False})
    assert (await applying).status == "applied"


@pytest.mark.parametrize("change", ["source", "permission", "foreign_entry"])
async def test_supplied_preparation_keeps_original_source_permission_and_entry_guard(
    handover_peer: HandoverPeer, hass_read_only_user: Any, change: str
) -> None:
    peer = handover_peer
    await _server(peer)
    preparation = await handover.async_prepare_server_reconciliation(
        peer.hass, peer.entry.entry_id
    )
    assert preparation.status == "prepared", preparation
    if change == "source":
        await _save(peer.hass, _config("light.second"))
        await _settle(peer.hass)
    elif change == "permission":
        hass_read_only_user.mock_policy(
            {"entities": {"entity_ids": {"light.first": True}}}
        )
    else:
        preparation = replace(preparation, entry_id="another-entry")
    reconciler = PanelFilterReconciler(peer.hass, peer.entry.entry_id)
    result = await reconciler.async_reconcile(preparation)
    assert result.status == "unavailable" and result.reason, result
    await _quiet(peer.panel.client)


async def test_close_permanently_refuses_fresh_reconciliation(
    handover_peer: HandoverPeer,
) -> None:
    peer = handover_peer
    await _server(peer)
    reconciler = PanelFilterReconciler(peer.hass, peer.entry.entry_id)
    reconciler.close()
    for _ in range(2):
        result = await reconciler.async_reconcile()
        assert (result.status, result.reason) == ("unavailable", "closed")
    await _quiet(peer.panel.client)


async def test_accepted_session_replacement_can_deliver_after_old_unknown_command(
    handover_peer: HandoverPeer,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    peer = handover_peer
    await _server(peer)
    reconciler = PanelFilterReconciler(peer.hass, peer.entry.entry_id)
    applying = _start(peer, reconciler)
    event = await peer.panel.manage()
    assert event["op"] == "entity_filter.apply"
    await peer.panel.answer(event, "failed", code="unknown_command")
    assert (await applying).reason == "unknown_command"
    original = peer.panel
    replacement = await _connect(
        peer.hass, hass_ws_client, hass_read_only_access_token, MANAGED
    )
    try:
        assert replacement.token != original.token
        current = async_get_sessions(peer.hass).get(peer.entry.entry_id)
        assert current is not None
        current.capabilities |= {"entity_filter"}  # Fixture-only dormant grant.
        peer.panel = replacement
        await peer.report_applied(authority="server")
        await _apply(peer, reconciler, _BASELINE)
    finally:
        peer.panel = original
        await replacement.client.close()


async def test_direct_foreign_transport_refuses_current_preparation(
    handover_peer: HandoverPeer,
) -> None:
    peer = handover_peer
    await _server(peer)
    preparation = await handover.async_prepare_server_reconciliation(
        peer.hass, peer.entry.entry_id
    )
    assert preparation.status == "prepared", preparation
    session = async_get_sessions(peer.hass).get(peer.entry.entry_id)
    assert session is not None
    foreign = EntityFilterDelivery(peer.hass, replace(session))
    result = await handover.async_apply_prepared_handover(
        preparation, transport=foreign
    )
    assert (result.status, result.reason) == (
        "unavailable",
        "identity_or_permission_changed",
    )
    await _quiet(peer.panel.client)
