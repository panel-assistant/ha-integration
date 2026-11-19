"""Stable handover facts through actual Core reports, management and Stores.

The existing authenticated fixture simulates the remote native peer.
"""

import asyncio
from copy import deepcopy
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.util import dt as dt_util

from custom_components.panel_assistant import entity_filter_handover as handover
from custom_components.panel_assistant.transport_sessions import async_get_sessions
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
from tests.test_entity_filter_transport import _report
from tests.test_management import MANAGED
from tests.test_transport import WsClientFactory, _open, _send
from tests.test_transport import entry as entry

_COUNTERS = (
    "batches",
    "sampleMs",
    "frames",
    "frameChars",
    "payloadBytes",
    "entityUpdates",
    "processingMicros",
    "observerMicros",
)


def _traffic(peer: HandoverPeer) -> None:
    peer.status["runtime"].update(
        failures=0,
        traffic={**dict.fromkeys(_COUNTERS, 0), "installed": True, "droppedFrames": 0},
    )


async def _fresh_report(peer: HandoverPeer, **changes: Any) -> None:
    session = async_get_sessions(peer.hass).get(peer.entry.entry_id)
    assert session is not None
    before = deepcopy(session.filter_status)
    message = _report(peer.panel.token, applied=deepcopy(peer.applied))
    message.update(changes)
    # Advance the actual handler's receipt time, preserving its admission path.
    at = dt_util.utcnow() + timedelta(seconds=1)
    with patch(
        "custom_components.panel_assistant.entity_filter_observations.dt_util.utcnow",
        return_value=at,
    ):
        response = await _send(peer.panel.client, message)
    assert response["success"], response
    assert response["result"]["accepted"] == 0
    assert session.filter_status["received_at"] != before["received_at"]
    if not changes:
        assert {
            key: value
            for key, value in session.filter_status.items()
            if key != "received_at"
        } == {key: value for key, value in before.items() if key != "received_at"}


@pytest.mark.parametrize(
    ("activity", "stage"),
    [
        ("receipt", "collection"),
        ("traffic", "collection"),
        ("traffic", "final_authorization"),
    ],
)
async def test_receipt_and_traffic_activity_preserve_native_handover(
    handover_peer: HandoverPeer, activity: str, stage: str
) -> None:
    peer = handover_peer
    _traffic(peer)
    changed = False
    status_reads = 0

    async def advance(event: dict[str, Any], result: dict[str, Any]) -> None:
        nonlocal changed, status_reads
        if event["op"] == "dashboard.entity_filter":
            status_reads += 1
        target = (
            event["op"] == "dashboard.entities.evidence"
            if stage == "collection"
            else event["op"] == "dashboard.entity_filter" and status_reads == 3
        )
        if changed or not target:
            return
        changed = True
        if activity == "receipt":
            await _fresh_report(peer)
        elif stage == "collection":
            for key in _COUNTERS:
                peer.status["runtime"]["traffic"][key] += 1
        else:
            for key in _COUNTERS:
                result["runtime"]["traffic"][key] += 1

    preparation = await peer.finish(peer.start(), advance)
    assert changed
    assert preparation.status == "prepared", preparation
    assert preparation.reason is None
    assert preparation.plan is not None
    assert preparation.plan.entity_ids == (
        "light.first",
        "light.second",
        "sensor.manual_orphan",
    )
    document, stored = await _document_and_store(peer)
    assert document == stored
    assert document["seeded"]
    assert document["pins"] == ["sensor.manual_orphan"]
    assert set(document["observed"]) == {"light.first", "light.second"}


@pytest.mark.parametrize(
    "change", ["hash", "view", "authority", "count", "stream", "pending"]
)
async def test_changed_report_facts_refuse_seed_without_losing_native_intent(
    handover_peer: HandoverPeer, change: str
) -> None:
    peer = handover_peer
    before = await _document_and_store(peer)
    changed = False

    async def change_report(event: dict[str, Any], result: dict[str, Any]) -> None:
        nonlocal changed
        if changed or event["op"] != "dashboard.entities.evidence":
            return
        changed = True
        if change == "view":
            await _fresh_report(peer, view="different-room")
            return
        applied = deepcopy(peer.applied)
        applied.update(
            {
                "hash": {"hash": "f" * 16},
                "authority": {"authority": "manual"},
                "count": {"count": 3},
                "stream": {"stream": "held"},
                "pending": {"pending": "f" * 16},
            }[change]
        )
        await _fresh_report(peer, applied=applied)

    preparation = await peer.finish(peer.start(), change_report)
    assert changed
    assert preparation.status == "unavailable"
    assert preparation.reason
    assert preparation.plan is None
    assert await _document_and_store(peer) == before


@pytest.mark.parametrize("change", ["active", "failures", "droppedFrames", "installed"])
async def test_meaningful_runtime_change_during_final_read_refuses_seed(
    handover_peer: HandoverPeer, change: str
) -> None:
    peer = handover_peer
    _traffic(peer)
    before = await _document_and_store(peer)
    status_reads = 0

    async def change_runtime(event: dict[str, Any], result: dict[str, Any]) -> None:
        nonlocal status_reads
        if event["op"] != "dashboard.entity_filter":
            return
        status_reads += 1
        if status_reads != 3:
            return
        if change in {"active", "failures"}:
            result["runtime"][change] = False if change == "active" else 1
        else:
            result["runtime"]["traffic"][change] = False if change == "installed" else 1

    preparation = await peer.finish(peer.start(), change_runtime)
    assert status_reads == 3
    assert preparation.status == "unavailable"
    assert preparation.reason
    assert preparation.plan is None
    assert await _document_and_store(peer) == before


async def test_prepared_receipt_refresh_remains_current_and_can_apply_exact_union(
    handover_peer: HandoverPeer, monkeypatch: pytest.MonkeyPatch
) -> None:
    peer = handover_peer
    preparation = await _prepared(peer)
    assert preparation.plan is not None
    await _fresh_report(peer)
    assert await preparation.async_current()
    ready, resume = _pause_payload(peer, monkeypatch)
    applying = _apply(peer, preparation)
    try:
        async with asyncio.timeout(5):
            await ready.wait()
        await _fresh_report(peer)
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
        assert result.status == "applied" and result.pending is True
        assert result.filter_hash == preparation.plan.filter_hash
        assert (await handover.async_apply_prepared_handover(preparation)).status == (
            "already_sent"
        )
        await _quiet(peer.panel.client)
    finally:
        resume.set()


async def test_replacement_session_cannot_reuse_prepared_plan(
    handover_peer: HandoverPeer,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    peer = handover_peer
    preparation = await _prepared(peer)
    before = await _document_and_store(peer)
    original = async_get_sessions(peer.hass).get(peer.entry.entry_id)
    replacement = await hass_ws_client(peer.hass, hass_read_only_access_token)
    try:
        token = await _open(replacement, capabilities=MANAGED)
        current = async_get_sessions(peer.hass).get(peer.entry.entry_id)
        assert (
            current is not None and current is not original and current.token == token
        )
        assert not await preparation.async_current()
        result = await handover.async_apply_prepared_handover(preparation)
        assert (result.status, result.reason) == (
            "unavailable",
            "identity_or_permission_changed",
        )
        assert await _document_and_store(peer) == before
    finally:
        await replacement.close()
