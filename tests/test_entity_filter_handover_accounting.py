"""Handover keeps ownership while ordinary dashboard accounting advances.

Actual Core document/report and management callers run against a simulated peer.
"""

import asyncio
from copy import deepcopy
from typing import Any

import pytest

from custom_components.panel_assistant import entity_filter_handover as handover
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests.test_entity_filter_documents import (
    _config,
    _create_dashboard,
    _save,
    _settle,
)
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_handover import HandoverPeer, _document_and_store
from tests.test_entity_filter_handover import handover_peer as handover_peer
from tests.test_entity_filter_handover_delivery import (
    _apply,
    _pause_payload,
    _prepared,
    _quiet,
)
from tests.test_entity_filter_shadow_transport import peer as peer
from tests.test_management import MANAGED
from tests.test_transport import WsClientFactory, _open
from tests.test_transport import entry as entry


async def _account(peer: HandoverPeer) -> None:
    before = deepcopy(peer.service.panels[peer.entry.entry_id])
    await peer.service.async_report_dashboard(peer.entry.entry_id, "lovelace")
    after = peer.service.panels[peer.entry.entry_id]
    assert after["home"] == before["home"]
    assert after["user_id"] == before["user_id"]
    assert after["running_seconds"] >= before["running_seconds"]
    assert after["reported"]["lovelace"] == after["running_seconds"]
    assert after != before


@pytest.mark.parametrize("stage", ["collection", "final_authorization"])
async def test_unchanged_dashboard_report_preserves_native_handover(
    handover_peer: HandoverPeer, stage: str
) -> None:
    peer = handover_peer
    changed = False
    status_reads = 0

    async def account(event: dict[str, Any], result: dict[str, Any]) -> None:
        nonlocal changed, status_reads
        if event["op"] == "dashboard.entity_filter":
            status_reads += 1
        target = (
            event["op"] == "dashboard.entities.evidence"
            if stage == "collection"
            else event["op"] == "dashboard.entity_filter" and status_reads == 3
        )
        if not changed and target:
            changed = True
            await _account(peer)

    preparation = await peer.finish(peer.start(), account)
    assert changed
    assert preparation.status == "prepared", preparation
    assert preparation.reason is None
    assert preparation.plan is not None
    assert preparation.plan.entity_ids == (
        "light.first",
        "light.second",
        "sensor.manual_orphan",
    )
    current, stored = await _document_and_store(peer)
    assert current == stored
    assert current["seeded"]
    assert current["pins"] == ["sensor.manual_orphan"]
    assert set(current["observed"]) == {"light.first", "light.second"}


async def test_prepared_accounting_remains_current_and_applies_exact_union(
    handover_peer: HandoverPeer, monkeypatch: pytest.MonkeyPatch
) -> None:
    peer = handover_peer
    preparation = await _prepared(peer)
    assert preparation.plan is not None
    original = await _document_and_store(peer)
    await _account(peer)
    assert await preparation.async_current()
    ready, resume = _pause_payload(peer, monkeypatch)
    applying = _apply(peer, preparation)
    try:
        async with asyncio.timeout(5):
            await ready.wait()
        await _account(peer)
        resume.set()
        async with asyncio.timeout(5):
            event = await peer.panel.manage()
        assert event["op"] == "entity_filter.apply"
        assert event["args"] == {
            "hash": preparation.plan.filter_hash,
            "entity_ids": list(preparation.plan.entity_ids),
        }
        await peer.panel.answer(event, "applied", result={"pending": True})
        result = await applying
        assert (result.status, result.reason, result.filter_hash, result.pending) == (
            "applied",
            None,
            preparation.plan.filter_hash,
            True,
        )
        assert (await handover.async_apply_prepared_handover(preparation)).status == (
            "already_sent"
        )
        assert await _document_and_store(peer) == original
        await _quiet(peer.panel.client)
    finally:
        resume.set()


@pytest.mark.parametrize("change", ["home", "user", "scope", "session", "source"])
async def test_accounting_tolerance_preserves_actual_ownership_fences(
    handover_peer: HandoverPeer,
    hass_owner_user: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    change: str,
) -> None:
    peer = handover_peer
    owner = replacement = None
    if change == "scope":
        owner = await hass_ws_client(peer.hass)
        await _create_dashboard(peer.hass, owner, "dashboard-next", "light.first")
        await _settle(peer.hass)
        assert peer.service.scopes[peer.entry.entry_id] == ["lovelace"]
    preparation = await _prepared(peer)
    original, _ = await _document_and_store(peer)
    try:
        await _account(peer)
        if change == "home":
            await peer.service.async_set_panel_scope(
                peer.entry.entry_id,
                "/different-home",
                peer.service.panels[peer.entry.entry_id]["user_id"],
            )
        elif change == "user":
            await peer.service.async_set_panel_scope(
                peer.entry.entry_id, "/lovelace", hass_owner_user.id
            )
        elif change == "scope":
            await peer.service.async_report_dashboard(
                peer.entry.entry_id, "dashboard-next"
            )
            await _settle(peer.hass)
            assert set(peer.service.scopes[peer.entry.entry_id]) == {
                "lovelace",
                "dashboard-next",
            }
            current, _ = await _document_and_store(peer)
            assert current["source_hash"] == original["source_hash"]
        elif change == "session":
            previous = async_get_sessions(peer.hass).get(peer.entry.entry_id)
            replacement = await hass_ws_client(peer.hass, hass_read_only_access_token)
            token = await _open(replacement, capabilities=MANAGED)
            current_session = async_get_sessions(peer.hass).get(peer.entry.entry_id)
            assert current_session is not previous and current_session.token == token
        else:
            await _save(peer.hass, _config("light.second"))
            await _settle(peer.hass)
        assert not await preparation.async_current()
        result = await handover.async_apply_prepared_handover(preparation)
        assert (result.status, result.reason) == (
            "unavailable",
            "identity_or_permission_changed",
        )
        current, stored = await _document_and_store(peer)
        for after in (current, stored):
            for key in (
                "observed",
                "pins",
                "seeded",
                "manual_entries",
                "edit_revision",
            ):
                assert after[key] == original[key]
    finally:
        if replacement is not None:
            await replacement.close()
        if owner is not None:
            await owner.close()
