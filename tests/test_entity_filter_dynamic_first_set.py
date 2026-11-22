"""Current boolean-attribute card membership through the selected first-set caller.

Core source, states, registry, sessions and Stores are real. The remote native
management endpoint is the existing simulated peer; browser rendering is a
separate acceptance caller.
"""

import asyncio
from copy import deepcopy
from typing import Any

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from tests import test_entity_filter_first_set as first
from tests import test_entity_filter_first_set_rework as rework
from tests.test_entity_filter_documents import _save, _settle, _wait_static
from tests.test_entity_filter_handover import HandoverPeer, _document_and_store
from tests.test_entity_filter_handover_delivery import _apply, _pause_payload, _quiet
from tests.test_entity_filter_observations import _PROMOTED_FIELDS, _wait_saved
from tests.test_entity_filter_seed import _edit, _replacement
from tests.test_entity_filter_transport import _report
from tests.test_transport import _send

entry = first.entry
forced_socket_cleanup = first.forced_socket_cleanup
hass_storage = first.hass_storage
peer = first.peer
runtime_owner = first.runtime_owner
transport_entry = first.transport_entry
first_set_peer = first.first_set_peer

pytestmark = pytest.mark.parametrize("runtime_owner", [False], indirect=True)

_FIRST = "media_player.dynamic"
_SECOND = "media_player.dynamic_two"
_PIN = "sensor.manual_orphan"
_CENTRAL = "sensor.central_off"


def _dynamic_config() -> dict[str, Any]:
    """The exact saved family contains no literal entity or structural selector."""
    return {
        "views": [
            {
                "path": "room",
                "cards": [
                    {
                        "type": "custom:auto-entities",
                        "card": {"type": "entities", "title": "Muted media"},
                        "filter": {
                            "include": [{"attributes": {"is_volume_muted": True}}]
                        },
                    }
                ],
            }
        ]
    }


def _expected_offer(peer: HandoverPeer, ids: list[str]) -> dict[str, Any]:
    receipt = first._first_set_receipt(peer)
    assert ids == sorted(set(ids))
    return {
        "hash": filter_hash(ids),
        "entity_ids": ids,
        "first_set_target": {
            "instance": peer.evidence["instance"],
            "path": peer.evidence["path"],
            "custody_hash": receipt["custody_cohort"]["sha256"],
        },
    }


@pytest.mark.parametrize("stream", ["held", "unfiltered"])
async def test_dynamic_first_set_preserves_manual_intent_and_panel_permissions(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    stream: str,
) -> None:
    peer = first_set_peer
    hass_read_only_user.mock_policy({"entities": True})
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
    peer.hass.states.async_set(_SECOND, "idle", {"is_volume_muted": True})
    peer.hass.states.async_set(_CENTRAL, "off")
    await _save(peer.hass, _dynamic_config())
    await _settle(peer.hass)
    before, stored = await _document_and_store(peer)
    assert before == stored and before["static"] == [_FIRST, _SECOND]
    assert before["findings"] == [] and before["audits"] == {}
    await _edit(peer.service, _CENTRAL, "pinned")
    central = deepcopy(
        (await peer.service.async_get_document("lovelace"))["manual_entries"]
    )
    hass_read_only_user.mock_policy(
        {"entities": {"entity_ids": {_FIRST: True, _CENTRAL: True, _PIN: True}}}
    )
    await first._first_native_status(peer, stream)
    raw = deepcopy(peer.evidence)

    ids = sorted([_FIRST, _CENTRAL, _PIN])
    assert await rework._selected_offers(peer) == [_expected_offer(peer, ids)]
    after, stored = await _document_and_store(peer)
    assert after == stored
    assert after["static"] == [_FIRST, _SECOND]
    assert after["pins"] == sorted([_CENTRAL, _PIN])
    assert after["manual_entries"] == central and peer.evidence == raw
    assert after["observed"] == {} and after["audits"] == {}
    await peer.panel.client.close()
    await peer.hass.async_block_till_done()
    replacement = await _replacement(peer.hass, peer.service)
    assert await replacement.async_get_document("lovelace") == {
        **after,
        "analysis_available": False,
    }


async def test_registry_read_evidence_cannot_expand_dynamic_first_membership(
    first_set_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = first_set_peer
    hass = peer.hass
    hass_read_only_user.mock_policy({"entities": True})
    noise = [f"sensor.registry_noise_{index}" for index in range(12)]
    for index, entity_id in enumerate(noise):
        row = er.async_get(hass).async_get_or_create(
            "sensor", "test", entity_id, suggested_object_id=entity_id[7:]
        )
        assert row.entity_id == entity_id
        hass.states.async_set(
            entity_id, "idle", {"is_volume_muted": False} if index % 2 else {}
        )
    unrelated_on = "sensor.unrelated_muted"
    hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
    hass.states.async_set(_SECOND, "idle", {"is_volume_muted": False})
    hass.states.async_set(unrelated_on, "idle", {"is_volume_muted": True})
    await _save(hass, _dynamic_config())
    await _settle(hass)
    await first._first_native_status(peer, "held")
    before, stored = await _document_and_store(peer)
    assert before == stored
    assert before["static"] == [_FIRST, unrelated_on]
    response = await _send(
        peer.panel.client,
        _report(
            peer.panel.token,
            read=[_FIRST, *noise, unrelated_on],
            complete=True,
            applied=peer.applied,
        ),
    )
    assert response["success"] and response["result"]["accepted"] == 14
    assert response["result"]["audit"]["status"] == "incomplete"
    saved = await _wait_saved(hass, "lovelace", {_FIRST, *noise, unrelated_on})
    assert set(saved["raw_observations"]["ids"]) == {_FIRST, *noise, unrelated_on}
    assert {key: saved[key] for key in _PROMOTED_FIELDS} == {
        key: before[key] for key in _PROMOTED_FIELDS
    }
    assert saved["observed"] == {} and saved["audits"] == {}
    ids = sorted([_FIRST, _PIN, unrelated_on])
    assert await rework._selected_offers(peer) == [_expected_offer(peer, ids)]
    after, stored = await _document_and_store(peer)
    assert after == stored
    assert set(after["raw_observations"]["ids"]) == {_FIRST, *noise, unrelated_on}
    assert after["observed"] == {} and after["report_day"] == before["report_day"]
    assert not set(noise) & set(after["static"])


async def test_attribute_only_transitions_refresh_current_first_set_without_new_source(
    first_set_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = first_set_peer
    hass_read_only_user.mock_policy({"entities": True})
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
    peer.hass.states.async_set(_SECOND, "idle", {"is_volume_muted": False})
    await _save(peer.hass, _dynamic_config())
    before = await _wait_static(peer.hass, peer.service, "lovelace", [_FIRST])
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": False})
    peer.hass.states.async_set(_SECOND, "idle", {"is_volume_muted": True})
    replaced = await _wait_static(peer.hass, peer.service, "lovelace", [_SECOND])
    assert replaced["revision"] > before["revision"]
    assert replaced["source_hash"] == before["source_hash"]
    assert replaced["source_binding"] == before["source_binding"]
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
    current = await _wait_static(peer.hass, peer.service, "lovelace", [_FIRST, _SECOND])
    assert current["revision"] > replaced["revision"]
    await first._first_native_status(peer, "held")
    ids = sorted([_FIRST, _SECOND, _PIN])
    assert await rework._selected_offers(peer) == [_expected_offer(peer, ids)]
    assert (await _document_and_store(peer))[0]["observed"] == {}


@pytest.mark.parametrize(
    "limitation", ["ceiling", "unsupported_state_filter", "numeric_criterion"]
)
async def test_unbounded_or_unsupported_dynamic_card_cannot_receive_first_set(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    limitation: str,
) -> None:
    peer = first_set_peer
    hass_read_only_user.mock_policy({"entities": True})
    config = _dynamic_config()
    if limitation == "ceiling":
        peer.hass.states.async_set(_SECOND, "idle", {"is_volume_muted": False})
        for index in range(251):
            peer.hass.states.async_set(
                f"sensor.dynamic_match_{index}", "idle", {"is_volume_muted": True}
            )
    else:
        peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
        config["views"][0]["cards"][0]["filter"]["include"] = (
            [{"state": "on"}]
            if limitation == "unsupported_state_filter"
            else [{"attributes": {"is_volume_muted": 1}}]
        )
    await _save(peer.hass, config)
    await _settle(peer.hass)
    await first._first_native_status(peer, "held")
    before = await _document_and_store(peer)
    assert before[0]["findings"] and before[0]["audits"] == {}
    assert await rework._selected_offers(peer) == []
    assert await _document_and_store(peer) == before


async def test_state_change_during_analysis_cannot_publish_the_old_membership(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    peer = first_set_peer
    hass_read_only_user.mock_policy({"entities": True})
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
    peer.hass.states.async_set(_SECOND, "idle", {"is_volume_muted": False})
    await _save(peer.hass, _dynamic_config())
    await _wait_static(peer.hass, peer.service, "lovelace", [_FIRST])
    original = documents.async_analyze_dashboard
    ready, resume = asyncio.Event(), asyncio.Event()
    paused = False

    async def hold_result(*args: Any, **kwargs: Any) -> Any:
        nonlocal paused
        result = await original(*args, **kwargs)
        if not paused:
            paused = True
            ready.set()
            await resume.wait()
        return result

    monkeypatch.setattr(documents, "async_analyze_dashboard", hold_result)
    refreshing = asyncio.create_task(peer.service.async_refresh())
    try:
        async with asyncio.timeout(5):
            await ready.wait()
        peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": False})
        peer.hass.states.async_set(_SECOND, "idle", {"is_volume_muted": True})
        await asyncio.sleep(0)
        resume.set()
        await refreshing
        await _wait_static(peer.hass, peer.service, "lovelace", [_SECOND])
    finally:
        resume.set()
        await asyncio.gather(refreshing, return_exceptions=True)
    await first._first_native_status(peer, "held")
    ids = sorted([_SECOND, _PIN])
    assert await rework._selected_offers(peer) == [_expected_offer(peer, ids)]


async def test_state_change_after_payload_preparation_refuses_original_offer(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    peer = first_set_peer
    hass_read_only_user.mock_policy({"entities": True})
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
    peer.hass.states.async_set(_SECOND, "idle", {"is_volume_muted": False})
    await _save(peer.hass, _dynamic_config())
    await _wait_static(peer.hass, peer.service, "lovelace", [_FIRST])
    await first._first_native_status(peer, "held")
    prepared = await rework._prepare_first_intent(peer)
    assert prepared.status == "prepared" and prepared.plan is not None
    assert prepared.plan.entity_ids == tuple(sorted([_FIRST, _PIN]))
    ready, resume = _pause_payload(peer, monkeypatch)
    applying = _apply(peer, prepared)
    try:
        async with asyncio.timeout(5):
            await ready.wait()
        peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": False})
        peer.hass.states.async_set(_SECOND, "idle", {"is_volume_muted": True})
        await _wait_static(peer.hass, peer.service, "lovelace", [_SECOND])
        resume.set()
        result = await applying
        assert result.status == "unavailable", result
        await _quiet(peer.panel.client)
    finally:
        resume.set()
        await asyncio.gather(applying, return_exceptions=True)
    ids = sorted([_SECOND, _PIN])
    assert await rework._selected_offers(peer) == [_expected_offer(peer, ids)]


async def test_boolean_predicate_excludes_numeric_and_string_lookalikes(
    first_set_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = first_set_peer
    hass_read_only_user.mock_policy({"entities": True})
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
    for entity_id, value in (
        ("sensor.numeric_one", 1),
        ("sensor.string_true", "true"),
        ("sensor.string_true_capitalized", "True"),
    ):
        peer.hass.states.async_set(entity_id, "idle", {"is_volume_muted": value})
    await _save(peer.hass, _dynamic_config())
    current = await _wait_static(peer.hass, peer.service, "lovelace", [_FIRST])
    assert current["findings"] == [] and current["observed"] == {}
    await first._first_native_status(peer, "held")
    ids = sorted([_FIRST, _PIN])
    assert await rework._selected_offers(peer) == [_expected_offer(peer, ids)]


async def test_empty_selector_recovers_from_attribute_change_without_source_edit(
    first_set_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = first_set_peer
    hass_read_only_user.mock_policy({"entities": True})
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": False})
    await _save(peer.hass, _dynamic_config())
    empty = await _wait_static(peer.hass, peer.service, "lovelace", [])
    assert empty["analysis_available"] and empty["findings"] == []
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
    current = await _wait_static(peer.hass, peer.service, "lovelace", [_FIRST])
    assert current["revision"] > empty["revision"]
    assert current["source_hash"] == empty["source_hash"]
    assert current["source_binding"] == empty["source_binding"]
    assert current["observed"] == {}
    await first._first_native_status(peer, "held")
    ids = sorted([_FIRST, _PIN])
    assert await rework._selected_offers(peer) == [_expected_offer(peer, ids)]


async def test_irrelevant_attribute_and_raw_state_preserve_dynamic_membership_revision(
    first_set_peer: HandoverPeer,
) -> None:
    peer = first_set_peer
    peer.hass.states.async_set(
        _FIRST, "idle", {"is_volume_muted": True, "friendly_name": "Before"}
    )
    await _save(peer.hass, _dynamic_config())
    await _wait_static(peer.hass, peer.service, "lovelace", [_FIRST])
    before = await _document_and_store(peer)
    peer.hass.states.async_set(
        _FIRST, "paused", {"is_volume_muted": True, "friendly_name": "After"}
    )
    await _settle(peer.hass)
    assert peer.hass.states.get(_FIRST).state == "paused"
    after, stored = await _document_and_store(peer)
    assert after == stored
    # The fixture settles through a real refresh; its analysis receipt may renew.
    assert after == {**before[0], "analyzed_at": after["analyzed_at"]}


async def test_return_to_original_attribute_membership_cannot_revalidate_old_payload(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    peer = first_set_peer
    hass_read_only_user.mock_policy({"entities": True})
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
    peer.hass.states.async_set(_SECOND, "idle", {"is_volume_muted": False})
    await _save(peer.hass, _dynamic_config())
    initial = await _wait_static(peer.hass, peer.service, "lovelace", [_FIRST])
    await first._first_native_status(peer, "held")
    prepared = await rework._prepare_first_intent(peer)
    assert prepared.status == "prepared" and prepared.plan is not None
    ready, resume = _pause_payload(peer, monkeypatch)
    applying = _apply(peer, prepared)
    try:
        async with asyncio.timeout(5):
            await ready.wait()
        peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": False})
        peer.hass.states.async_set(_SECOND, "idle", {"is_volume_muted": True})
        await _wait_static(peer.hass, peer.service, "lovelace", [_SECOND])
        peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
        peer.hass.states.async_set(_SECOND, "idle", {"is_volume_muted": False})
        restored = await _wait_static(peer.hass, peer.service, "lovelace", [_FIRST])
        assert restored["revision"] > initial["revision"]
        assert restored["source_hash"] == initial["source_hash"]
        resume.set()
        assert (await applying).status == "unavailable"
        await _quiet(peer.panel.client)
    finally:
        resume.set()
        await asyncio.gather(applying, return_exceptions=True)
    ids = sorted([_FIRST, _PIN])
    assert await rework._selected_offers(peer) == [_expected_offer(peer, ids)]
