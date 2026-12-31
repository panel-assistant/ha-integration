"""Prepared handover delivery through authenticated Core management sessions."""

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from homeassistant.helpers import entity_registry

from custom_components.panel_assistant import entity_filter_delivery as delivery
from custom_components.panel_assistant import entity_filter_handover as handover
from custom_components.panel_assistant.blob import async_get_blobs
from custom_components.panel_assistant.entity_filter_delivery_plan import (
    async_plan_panel_filter,
)
from tests.test_entity_filter_documents import _config, _save, _settle
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_handover import HandoverPeer, _seal_evidence
from tests.test_entity_filter_handover import handover_peer as handover_peer
from tests.test_entity_filter_shadow_transport import peer as peer
from tests.test_management import MANAGED
from tests.test_transport import WsClientFactory, _open
from tests.test_transport import entry as entry


async def _quiet(client: Any) -> None:
    """A later Core response must arrive without an intervening apply."""
    await client.send_json_auto_id({"type": "ping"})
    async with asyncio.timeout(5):
        response = await client.receive_json()
    assert response["type"] == "pong", response


async def _prepared(peer: HandoverPeer) -> handover.PanelHandoverPreparation:
    preparation = await peer.finish(peer.start())
    assert preparation.status == "prepared", preparation
    assert preparation.plan is not None
    assert preparation.plan.entity_ids == (
        "light.first",
        "light.second",
        "sensor.manual_orphan",
    )
    return preparation


def _apply(
    peer: HandoverPeer, preparation: handover.PanelHandoverPreparation
) -> asyncio.Task[Any]:
    task = asyncio.create_task(handover.async_apply_prepared_handover(preparation))
    peer.native.calls.append(task)
    return task


def _pause_payload(
    peer: HandoverPeer, monkeypatch: pytest.MonkeyPatch
) -> tuple[asyncio.Event, asyncio.Event]:
    ready, resume = asyncio.Event(), asyncio.Event()
    executor = peer.hass.async_add_executor_job

    async def prepare_then_pause(target: Any, *args: Any) -> Any:
        result = await executor(target, *args)
        if target.__module__ == delivery.__name__:
            ready.set()
            await resume.wait()
        return result

    monkeypatch.setattr(peer.hass, "async_add_executor_job", prepare_then_pause)
    return ready, resume


def _pause_fresh_user(
    peer: HandoverPeer, monkeypatch: pytest.MonkeyPatch
) -> tuple[asyncio.Event, asyncio.Event]:
    ready, resume = asyncio.Event(), asyncio.Event()
    get_user = peer.hass.auth.async_get_user

    async def fresh_user(user_id: str) -> Any:
        user = await get_user(user_id)
        ready.set()
        await resume.wait()
        return user

    monkeypatch.setattr(peer.hass.auth, "async_get_user", fresh_user)
    return ready, resume


async def test_prepared_seed_applies_exact_union_and_waits_outside_document_lock(
    handover_peer: HandoverPeer,
) -> None:
    peer = handover_peer
    preparation = await _prepared(peer)
    assert preparation.plan is not None
    document = await peer.service.async_get_document("lovelace")
    assert document["seeded"] and document["pins"] == ["sensor.manual_orphan"]
    assert {event["op"] for event in peer.requests} == {
        "config.values",
        "dashboard.entity_filter",
        "dashboard.entities.evidence",
        "dashboard.entities",
    }

    applying = _apply(peer, preparation)
    event = await peer.panel.manage()
    assert event["op"] == "entity_filter.apply"
    assert event["args"] == {
        "hash": preparation.plan.filter_hash,
        "entity_ids": list(preparation.plan.entity_ids),
    }
    assert event["command_id"] and event["deadline_ms"] > 0
    async with asyncio.timeout(2):
        async with peer.service.lock:
            assert not applying.done()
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
    await _quiet(peer.panel.client)


@pytest.mark.parametrize(
    "change", ["manual", "source", "registry", "native", "session", "permission"]
)
async def test_original_preparation_rejects_change_during_payload_preparation(
    handover_peer: HandoverPeer,
    hass_read_only_user: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    peer = handover_peer
    preparation = await _prepared(peer)
    ready, resume = _pause_payload(peer, monkeypatch)
    applying = _apply(peer, preparation)
    replacement = None
    try:
        await ready.wait()
        if change == "manual":
            document = await peer.service.async_get_document("lovelace")

            async def authorized() -> bool:
                return True

            await peer.service.manual.async_set_manual_mode(
                "lovelace",
                "light.second",
                "pinned",
                incarnation=document["incarnation"],
                edit_revision=document["edit_revision"],
                actor_id=hass_read_only_user.id,
                authorize=authorized,
            )
        elif change == "source":
            await _save(peer.hass, _config("light.second"))
        elif change == "registry":
            entity_registry.async_get(peer.hass).async_update_entity(
                "sensor.alpha_status", name="Delivery status"
            )
        elif change == "native":
            await peer.report_applied(pending="0" * 16)
        elif change == "session":
            replacement = await hass_ws_client(peer.hass, hass_read_only_access_token)
            await _open(replacement, capabilities=MANAGED)
        else:
            # The absent-state manual pin remains part of the authorized plan.
            assert peer.hass.states.get("sensor.manual_orphan") is None
            hass_read_only_user.mock_policy(
                {
                    "entities": {
                        "entity_ids": {"light.first": True, "light.second": True}
                    }
                }
            )
        if change in {"manual", "source", "registry"}:
            await _settle(peer.hass)
        if change in {"manual", "source"}:
            fresh = await async_plan_panel_filter(
                peer.hass, peer.entry.entry_id, require_published_readiness=True
            )
            assert fresh.status == "diagnostic", fresh
        resume.set()
        result = await applying
        assert (result.status, result.reason) == (
            "unavailable",
            "identity_or_permission_changed",
        )
        if replacement is None:
            await _quiet(peer.panel.client)
        else:
            await _quiet(replacement)
    finally:
        resume.set()
        if replacement is not None:
            await replacement.close()


async def test_entirely_unreadable_automatic_baseline_sends_empty_filter(
    handover_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = handover_peer
    custody = peer.evidence["custody"]
    custody["manual"] = []
    custody["raw_settings"]["dashboard_entity_overrides"]["value_text"] = ""
    _seal_evidence(peer.evidence)
    hass_read_only_user.mock_policy({"entities": {"entity_ids": {}}})
    preparation = await peer.finish(peer.start())
    assert preparation.status == "prepared" and preparation.plan is not None
    assert preparation.plan.entity_ids == ()
    document = await peer.service.async_get_document("lovelace")
    assert document["seeded"] and document["observed"] == {}
    applying = _apply(peer, preparation)
    event = await peer.panel.manage()
    assert event["op"] == "entity_filter.apply"
    assert event["args"] == {"entity_ids": [], "hash": preparation.plan.filter_hash}
    await peer.panel.answer(event, "applied", result={"pending": False})
    assert (await applying).status == "applied"


async def test_restored_baseline_permission_requires_a_fresh_handover(
    handover_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = handover_peer
    hass_read_only_user.mock_policy(
        {
            "entities": {
                "entity_ids": {"light.first": True, "sensor.manual_orphan": True}
            }
        }
    )
    preparation = await peer.finish(peer.start())
    assert preparation.status == "prepared"
    assert preparation.plan.entity_ids == ("light.first", "sensor.manual_orphan")

    # A restored permission makes the old baseline incomplete at dispatch.
    hass_read_only_user.mock_policy({"entities": True})
    result = await handover.async_apply_prepared_handover(preparation)
    assert (result.status, result.reason) == (
        "unavailable",
        "identity_or_permission_changed",
    )
    await _quiet(peer.panel.client)
    restored = await peer.finish(peer.start())
    assert restored.status == "prepared"
    assert restored.plan.entity_ids == (
        "light.first",
        "light.second",
        "sensor.manual_orphan",
    )


async def test_unavailable_missing_or_foreign_plan_cannot_reuse_preparation_guard(
    handover_peer: HandoverPeer,
) -> None:
    peer = handover_peer
    preparation = await _prepared(peer)
    assert preparation.plan is not None
    candidates = (
        replace(preparation, status="unavailable", reason="refused"),
        handover.PanelHandoverPreparation(
            preparation.entry_id, "prepared", None, preparation.plan
        ),
        replace(preparation, plan=replace(preparation.plan)),
        replace(
            preparation,
            plan=replace(preparation.plan, entity_ids=("sensor.foreign",)),
        ),
        replace(preparation, entry_id="foreign-panel"),
    )
    for candidate in candidates:
        result = await handover.async_apply_prepared_handover(candidate)
        assert (result.status, result.reason) == ("unavailable", "handover_unavailable")
        await _quiet(peer.panel.client)


async def test_fresh_authorization_after_blob_preparation_refuses_revoked_orphan(
    handover_peer: HandoverPeer,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    peer = handover_peer
    preparation = await _prepared(peer)
    monkeypatch.setattr(delivery, "INLINE_BYTES", 1)
    ready, resume = _pause_fresh_user(peer, monkeypatch)
    applying = _apply(peer, preparation)
    blobs = async_get_blobs(peer.hass)
    try:
        await ready.wait()
        assert blobs._transfers
        hass_read_only_user.mock_policy(
            {"entities": {"entity_ids": {"light.first": True, "light.second": True}}}
        )
        resume.set()
        result = await applying
        assert (result.status, result.reason) == (
            "unavailable",
            "identity_or_permission_changed",
        )
        assert not blobs._transfers
        await _quiet(peer.panel.client)
    finally:
        resume.set()


async def test_cancellation_during_final_authorization_cleans_blob_before_enqueue(
    handover_peer: HandoverPeer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    peer = handover_peer
    preparation = await _prepared(peer)
    monkeypatch.setattr(delivery, "INLINE_BYTES", 1)
    ready, resume = _pause_fresh_user(peer, monkeypatch)
    applying = _apply(peer, preparation)
    blobs = async_get_blobs(peer.hass)
    try:
        await ready.wait()
        assert blobs._transfers
        applying.cancel()
        with pytest.raises(asyncio.CancelledError):
            await applying
        assert not blobs._transfers
        async with asyncio.timeout(2):
            async with peer.service.lock:
                pass
        await _quiet(peer.panel.client)
    finally:
        resume.set()
