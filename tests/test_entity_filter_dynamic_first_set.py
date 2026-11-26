"""Current boolean-attribute card membership through the selected first-set caller.

Core source, states, registry, sessions and Stores are real. The remote native
management endpoint is the existing simulated peer; browser rendering is a
separate acceptance caller.
"""

import asyncio
import hashlib
import json
import logging
from copy import deepcopy
from datetime import timedelta
from typing import Any

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.media_player import MediaPlayerEntity, MediaPlayerState
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import EntityPlatform

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import lovelace_adapter as adapter
from custom_components.panel_assistant.entity_filter_analyzer import (
    async_analyze_dashboard,
)
from custom_components.panel_assistant.entity_filter_runtime import (
    async_select_filter_runtime,
)
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.entity_filter_streamline import StreamlineInputs
from tests import test_entity_filter_first_set as first
from tests import test_entity_filter_first_set_rework as rework
from tests.test_entity_filter_documents import _save, _settle
from tests.test_entity_filter_handover import HandoverPeer, _document_and_store
from tests.test_entity_filter_handover_delivery import _apply, _pause_payload, _quiet
from tests.test_entity_filter_observations import _PROMOTED_FIELDS, _wait_saved
from tests.test_entity_filter_seed import _edit, _replacement
from tests.test_entity_filter_transport import _report
from tests.test_management import HEALTH_LINE, STATUS_BODY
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


async def _wait_static(
    hass: Any, service: Any, dashboard: str, entities: list[str]
) -> Any:
    """Observe document membership without loading or refreshing Core on failure."""
    current = None
    try:
        async with asyncio.timeout(5):
            while True:
                current = await service.async_get_document(dashboard)
                if current is not None and current["static"] == entities:
                    return current
                await asyncio.sleep(0.01)
    except TimeoutError:
        pytest.fail(
            f"Expected {dashboard} static={entities}; last document={current!r}"
        )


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


async def test_sidebar_first_set_preserves_manual_permissions_and_raw_only_noise(
    first_set_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = first_set_peer
    hass = peer.hass
    hass_read_only_user.mock_policy({"entities": True})
    noise = "sensor.sidebar_registry_noise"
    registered = er.async_get(hass).async_get_or_create(
        "sensor", "test", noise, suggested_object_id=noise[7:]
    )
    assert registered.entity_id == noise
    hass.states.async_set(noise, "idle", {"is_volume_muted": False})
    hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
    hass.states.async_set(_SECOND, "idle", {"is_volume_muted": True})
    hass.states.async_set(_CENTRAL, "off")
    config = _dynamic_config()
    config["views"][0]["type"] = "sidebar"
    await _save(hass, config)
    await _settle(hass)
    await _edit(peer.service, _CENTRAL, "pinned")
    hass_read_only_user.mock_policy(
        {
            "entities": {
                "entity_ids": {
                    _FIRST: True,
                    _CENTRAL: True,
                    _PIN: True,
                    noise: True,
                }
            }
        }
    )
    await first._first_native_status(peer, "held")
    before, stored = await _document_and_store(peer)
    assert before == stored
    response = await _send(
        peer.panel.client,
        _report(
            peer.panel.token,
            read=[_FIRST, noise],
            complete=True,
            applied=peer.applied,
        ),
    )
    assert response["success"] and response["result"]["accepted"] == 2
    saved = await _wait_saved(hass, "lovelace", {_FIRST, noise})
    assert set(saved["raw_observations"]["ids"]) == {_FIRST, noise}
    assert {key: saved[key] for key in _PROMOTED_FIELDS} == {
        key: before[key] for key in _PROMOTED_FIELDS
    }
    ids = sorted([_FIRST, _CENTRAL, _PIN])
    assert await rework._selected_offers(peer) == [_expected_offer(peer, ids)]
    after, stored = await _document_and_store(peer)
    assert after == stored
    assert after["static"] == [_FIRST, _SECOND]
    assert after["state_selectors"] is True and after["findings"] == []
    assert after["pins"] == sorted([_CENTRAL, _PIN])
    assert after["manual_entries"] == before["manual_entries"]
    assert after["observed"] == {} and after["audits"] == {}
    assert after["report_day"] == before["report_day"]
    assert set(after["raw_observations"]["ids"]) == {_FIRST, noise}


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


def _literal_render_config() -> dict[str, Any]:
    return {
        "views": [
            {"path": "room", "cards": [{"type": "entity", "entity": "light.first"}]}
        ]
    }


def _captured_templates(templates: dict[str, Any]) -> StreamlineInputs:
    """An explicit completed external input, distinct from Core saved source."""
    identity = hashlib.sha256(
        json.dumps(["dynamic-caller-input-v1", templates], sort_keys=True).encode()
    ).hexdigest()
    return StreamlineInputs(templates, identity, "loaded")


@pytest.mark.parametrize("location", ["unused_inline", "arbitrary_metadata"])
async def test_unused_card_shaped_values_cannot_authorize_dynamic_first_membership(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    location: str,
) -> None:
    peer = first_set_peer
    hass_read_only_user.mock_policy({"entities": True})
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
    config = _literal_render_config()
    selector = _dynamic_config()["views"][0]["cards"][0]
    if location == "unused_inline":
        config["streamline_templates"] = {"unused": {"card": selector}}
    else:
        # None of these arbitrary objects occupies a card rendering position.
        config["metadata"] = {"catalogue": deepcopy(selector)}
        config["views"][0]["metadata"] = deepcopy(selector)
        config["views"][0]["cards"][0]["metadata"] = deepcopy(selector)
    await _save(peer.hass, config)
    await _settle(peer.hass)
    current, stored = await _document_and_store(peer)
    assert current == stored
    assert current["static"] == ["light.first"]
    assert current["state_selectors"] is False
    # Preserve the existing conservative finding/first-set refusal policy.
    assert any(row["type"] == "unbounded_selector" for row in current["findings"])
    await first._first_native_status(peer, "held")
    assert await rework._selected_offers(peer) == []
    assert (await _document_and_store(peer))[0]["observed"] == {}


async def test_unused_external_selector_cannot_authorize_membership_or_audit_churn(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    peer = first_set_peer
    hass_read_only_user.mock_policy({"entities": True})
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": False})
    inputs = _captured_templates(
        {"unused": {"card": _dynamic_config()["views"][0]["cards"][0]}}
    )
    captures = 0

    async def external(hass: Any) -> StreamlineInputs:
        nonlocal captures
        captures += 1
        return inputs

    monkeypatch.setattr(adapter, "async_load_streamline_inputs", external)
    config = _literal_render_config()
    # The existing loader discovers this string and captures external inputs;
    # it is metadata, not a rendered Streamline invocation.
    config["dependency_note"] = "custom:streamline-card"
    await _save(peer.hass, config)
    await _settle(peer.hass)
    before, stored = await _document_and_store(peer)
    assert captures and before == stored
    assert before["static"] == ["light.first"]
    assert before["state_selectors"] is False
    assert before["findings"] == []
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
    await _settle(peer.hass)
    after, stored = await _document_and_store(peer)
    assert after == stored
    for key in (
        "static",
        "revision",
        "source_revision",
        "audit_generation",
        "source_hash",
    ):
        assert after[key] == before[key], key
    assert after["state_selectors"] is False
    await first._first_native_status(peer, "held")
    ids = ["light.first", _PIN]
    assert await rework._selected_offers(peer) == [_expected_offer(peer, ids)]


@pytest.mark.parametrize("origin", ["inline", "external"])
async def test_invoked_streamline_selector_keeps_membership_and_listener_dependency(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
    origin: str,
) -> None:
    peer = first_set_peer
    hass_read_only_user.mock_policy({"entities": True})
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": False})
    definitions = {"muted": {"card": _dynamic_config()["views"][0]["cards"][0]}}
    inputs = _captured_templates(definitions if origin == "external" else {})

    async def external(hass: Any) -> StreamlineInputs:
        return inputs

    monkeypatch.setattr(adapter, "async_load_streamline_inputs", external)
    config = _literal_render_config()
    config["views"][0]["cards"].append(
        {"type": "custom:streamline-card", "template": "muted"}
    )
    if origin == "inline":
        config["streamline_templates"] = definitions
    await _save(peer.hass, config)
    await _settle(peer.hass)
    before, stored = await _document_and_store(peer)
    assert before == stored and before["static"] == ["light.first"]
    assert before["state_selectors"] is True
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
    current = await _wait_static(
        peer.hass, peer.service, "lovelace", ["light.first", _FIRST]
    )
    assert current["state_selectors"] is True
    assert current["source_hash"] == before["source_hash"]
    assert current["source_binding"] == before["source_binding"]
    assert any(
        row["type"] == "runtime_coverage" and row["reason"] == "custom:streamline-card"
        for row in current["findings"]
    )
    await first._first_native_status(peer, "held")
    assert await rework._selected_offers(peer) == []


async def test_invoked_external_dependency_change_retires_old_selector_authority(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    peer = first_set_peer
    hass_read_only_user.mock_policy({"entities": True})
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
    peer.hass.states.async_set(_SECOND, "idle", {"is_volume_muted": False})
    inputs = _captured_templates(
        {"muted": {"card": _dynamic_config()["views"][0]["cards"][0]}}
    )

    async def external(hass: Any) -> StreamlineInputs:
        return inputs

    monkeypatch.setattr(adapter, "async_load_streamline_inputs", external)
    config = _literal_render_config()
    config["views"][0]["cards"].append(
        {"type": "custom:streamline-card", "template": "muted"}
    )
    await _save(peer.hass, config)
    await _settle(peer.hass)
    before, stored = await _document_and_store(peer)
    assert before == stored and before["static"] == ["light.first", _FIRST]
    assert before["state_selectors"] is True
    inputs = _captured_templates(
        {"muted": {"card": {"type": "entity", "entity": _SECOND}}}
    )
    resources = peer.hass.data[LOVELACE_DATA].resources
    await resources.async_create_item(
        {"res_type": "module", "url": "/local/dynamic-caller-dependency.js"}
    )
    current = await _wait_static(
        peer.hass, peer.service, "lovelace", ["light.first", _SECOND]
    )
    assert current["state_selectors"] is False
    assert current["source_revision"] > before["source_revision"]
    assert current["audit_generation"] > before["audit_generation"]
    assert current["source_hash"] != before["source_hash"]
    assert current["source_binding"] == before["source_binding"]
    assert current["observed"] == {}
    await first._first_native_status(peer, "held")
    assert await rework._selected_offers(peer) == []


@pytest.mark.parametrize(
    ("container", "rendered"),
    [
        ("default", True),
        ("masonry", True),
        ("sections", True),
        ("panel_first", True),
        ("panel_second", False),
        ("sections_top_level_cards", False),
        ("unknown_view", False),
        ("strategy_view", False),
        ("arbitrary_metadata", False),
        ("inferred_sections", True),
        ("empty_sections_shadow_cards", False),
        ("legacy_panel_second", False),
        ("explicit_masonry_over_legacy_panel", True),
        ("dashboard_null_strategy", False),
        ("section_null_strategy", False),
    ],
)
async def test_state_selector_authority_matches_saved_view_render_positions(
    first_set_peer: HandoverPeer,
    container: str,
    rendered: bool,
) -> None:
    peer = first_set_peer
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
    selector = _dynamic_config()["views"][0]["cards"][0]
    literal = {"type": "entity", "entity": "light.first"}
    view: dict[str, Any] = {"path": "room", "cards": [selector]}
    config: dict[str, Any] = {"views": [view]}
    if container == "masonry":
        view["type"] = "masonry"
    elif container == "sections":
        view.clear()
        view.update(
            path="room",
            type="sections",
            sections=[{"type": "grid", "cards": [selector]}],
        )
    elif container == "panel_first":
        view.update(type="panel", cards=[selector, literal])
    elif container == "panel_second":
        view.update(type="panel", cards=[literal, selector])
    elif container == "sections_top_level_cards":
        view.update(type="sections", sections=[])
    elif container == "unknown_view":
        view["type"] = "custom:unqualified-view"
    elif container == "strategy_view":
        view["strategy"] = None
    elif container == "arbitrary_metadata":
        view["cards"] = [literal]
        config["metadata"] = {"views": [{"cards": [selector]}]}
    elif container == "inferred_sections":
        view.update(cards=[literal], sections=[{"type": "grid", "cards": [selector]}])
    elif container == "empty_sections_shadow_cards":
        view["sections"] = []
    elif container == "legacy_panel_second":
        view.update(panel=True, cards=[literal, selector])
    elif container == "explicit_masonry_over_legacy_panel":
        view.update(type="masonry", panel=True, cards=[literal, selector])
    elif container == "dashboard_null_strategy":
        config["strategy"] = None
    elif container == "section_null_strategy":
        view.clear()
        view.update(
            path="room",
            type="sections",
            sections=[{"type": "grid", "strategy": None, "cards": [selector]}],
        )
    await _save(peer.hass, config)
    await _settle(peer.hass)
    result = await async_analyze_dashboard(peer.hass, "lovelace")
    assert result.available
    assert (_FIRST in result.static) is rendered
    assert result.state_selectors is rendered


@pytest.mark.parametrize("outer_option", ["first", "count", "show_empty"])
async def test_outer_auto_entities_options_cannot_authorize_an_overbroad_first_set(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    outer_option: str,
) -> None:
    peer = first_set_peer
    hass_read_only_user.mock_policy({"entities": True})
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
    peer.hass.states.async_set(_SECOND, "idle", {"is_volume_muted": True})
    config = _dynamic_config()
    card = config["views"][0]["cards"][0]
    if outer_option == "first":
        card["sort"] = {"first": 2}
    elif outer_option == "count":
        card["sort"] = {"count": 1}
    elif outer_option == "show_empty":
        card["show_empty"] = False
    await _save(peer.hass, config)
    await _settle(peer.hass)
    await first._first_native_status(peer, "held")
    before, stored = await _document_and_store(peer)
    assert before == stored
    offers = await rework._selected_offers(peer)
    # Unsupported options retain the existing unbounded-finding hold;
    # they do not inherit the qualified family's membership authority.
    assert offers == []
    assert before["static"] == []
    assert before["state_selectors"] is False
    assert any(row["type"] == "unbounded_selector" for row in before["findings"])
    assert await _document_and_store(peer) == (before, stored)


@pytest.mark.parametrize("slot", ["header", "footer", "sidebar"])
async def test_sections_render_slots_offer_the_selected_dynamic_membership(
    first_set_peer: HandoverPeer, hass_read_only_user: Any, slot: str
) -> None:
    peer = first_set_peer
    hass_read_only_user.mock_policy({"entities": True})
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
    peer.hass.states.async_set(_SECOND, "idle", {"is_volume_muted": False})
    selector = _dynamic_config()["views"][0]["cards"][0]
    view: dict[str, Any] = {"path": "room", "type": "sections", "sections": []}
    if slot == "sidebar":
        view["sidebar"] = {"sections": [{"type": "grid", "cards": [selector]}]}
    else:
        view[slot] = {"card": selector}
    await _save(peer.hass, {"views": [view]})
    await _settle(peer.hass)
    await first._first_native_status(peer, "held")
    before, stored = await _document_and_store(peer)
    assert before == stored
    ids = sorted([_FIRST, _PIN])
    assert await rework._selected_offers(peer) == [_expected_offer(peer, ids)]
    after, stored = await _document_and_store(peer)
    assert after == stored
    assert after["static"] == [_FIRST]
    assert after["state_selectors"] is True and after["findings"] == []
    assert after["pins"] == [_PIN]
    assert after["observed"] == {} and after["audits"] == {}
    assert after["manual_entries"] == before["manual_entries"]


@pytest.mark.parametrize("wrapper", ["auto_entities", "conditional", "entity_filter"])
async def test_conditional_wrappers_cannot_authorize_their_dynamic_child(
    first_set_peer: HandoverPeer, hass_read_only_user: Any, wrapper: str
) -> None:
    peer = first_set_peer
    hass_read_only_user.mock_policy({"entities": True})
    peer.hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
    selector = _dynamic_config()["views"][0]["cards"][0]
    config = _dynamic_config()
    peer.hass.states.async_set("sensor.wrapper_gate", "off")
    peer.hass.states.async_set(_CENTRAL, "off")
    if wrapper == "auto_entities":
        outer = {
            "type": "custom:auto-entities",
            "show_empty": False,
            "filter": {"include": [{"domain": "zero_matching_domain"}]},
            "card": selector,
        }
    elif wrapper == "conditional":
        outer = {
            "type": "conditional",
            "conditions": [
                {
                    "condition": "state",
                    "entity": "sensor.wrapper_gate",
                    "state": "on",
                }
            ],
            "card": selector,
        }
    else:
        outer = {
            "type": "entity-filter",
            "entities": ["sensor.wrapper_gate"],
            "state_filter": ["on"],
            "show_empty": False,
            "card": selector,
        }
    config["views"][0]["cards"] = [outer]
    await _save(peer.hass, config)
    await _settle(peer.hass)
    await _edit(peer.service, _CENTRAL, "pinned")
    await first._first_native_status(peer, "held")
    before, stored = await _document_and_store(peer)
    assert before == stored
    raw = deepcopy(peer.evidence)
    assert await rework._selected_offers(peer) == []
    assert _FIRST not in before["static"]
    assert before["state_selectors"] is False
    assert before["findings"]
    assert before["pins"] == [_CENTRAL]
    assert before["observed"] == {} and before["audits"] == {}
    assert await _document_and_store(peer) == (before, stored)
    assert peer.evidence == raw


class _RenameWindowPlayer(MediaPlayerEntity):
    """Real Core entity whose teardown exposes the registry/state move window."""

    _attr_name = "Dynamic"
    _attr_unique_id = "dynamic-first-set-live-rename"
    _attr_should_poll = False
    _attr_state = MediaPlayerState.IDLE
    _attr_is_volume_muted = True

    def __init__(self) -> None:
        self.removing = asyncio.Event()
        self.resume = asyncio.Event()
        self.added = asyncio.Event()
        self.pause_removal = False

    async def async_added_to_hass(self) -> None:
        self.added.set()

    async def async_will_remove_from_hass(self) -> None:
        if self.pause_removal:
            self.removing.set()
            await self.resume.wait()


async def _rename_window_offers(peer: HandoverPeer) -> list[dict[str, Any]]:
    """Join the real publisher, without waiting for deliberately held teardown."""
    owner = async_select_filter_runtime(
        peer.hass, entry_ids=frozenset({peer.entry.entry_id})
    )
    task = asyncio.create_task(
        owner._entries[peer.entry.entry_id].publisher.async_update()
    )
    peer.native.calls.append(task)
    offers = []
    async with asyncio.timeout(8):
        while not task.done():
            request = asyncio.create_task(peer.panel.manage())
            try:
                ready, _ = await asyncio.wait(
                    (task, request), return_when=asyncio.FIRST_COMPLETED
                )
                if request not in ready:
                    break
                event = request.result()
                if event["op"] == "snapshot":
                    result = {"health": HEALTH_LINE, "status": STATUS_BODY}
                elif event["op"] == "entity_filter.apply":
                    offers.append(event["args"])
                    result = {"pending": False}
                else:
                    peer.requests.append(event)
                    result = (
                        first._first_set_receipt(peer)
                        if event["op"] == "dashboard.entities.evidence"
                        and event["args"] == {"first_set": True}
                        else peer.result(event)
                    )
                await peer.answer(event, result)
            finally:
                if not request.done():
                    request.cancel()
                await asyncio.gather(request, return_exceptions=True)
        await task
    await _quiet(peer.panel.client)
    return offers


@pytest.mark.parametrize("selector", [True, False], ids=["dynamic", "literal-manual"])
async def test_first_offer_respects_real_core_state_move_during_registry_rename(
    first_set_peer: HandoverPeer, hass_read_only_user: Any, selector: bool
) -> None:
    """An alias cannot stand in for a selected state before Core moves it."""
    peer = first_set_peer
    hass = peer.hass
    hass_read_only_user.mock_policy({"entities": True})
    player = _RenameWindowPlayer()
    platform = EntityPlatform(
        hass=hass,
        logger=logging.getLogger(__name__),
        domain="media_player",
        platform_name="media_player",
        platform=None,
        scan_interval=timedelta(seconds=30),
        entity_namespace=None,
    )
    try:
        await platform.async_add_entities([player])
        assert player.entity_id == _FIRST
        config = _dynamic_config()
        if not selector:
            config["views"][0]["cards"] = [{"type": "entities", "entities": [_FIRST]}]
        hass.states.async_set(_CENTRAL, "off")
        await _save(hass, config)
        await _settle(hass)
        await _edit(peer.service, _CENTRAL, "pinned")
        if not selector:
            await _edit(peer.service, _FIRST, "pinned")
        before, stored = await _document_and_store(peer)
        assert before == stored and before["static"] == [_FIRST]
        actor = deepcopy(before["manual_entries"])
        await first._first_native_status(peer, "held")
        raw = deepcopy(peer.evidence)
        player.pause_removal = True
        player.added.clear()
        er.async_get(hass).async_update_entity(_FIRST, new_entity_id=_SECOND)
        async with asyncio.timeout(5):
            await player.removing.wait()
        assert er.async_get(hass).async_get(_FIRST) is None
        assert er.async_get(hass).async_get(_SECOND) is not None
        assert hass.states.get(_FIRST).attributes["is_volume_muted"] is True
        assert hass.states.get(_SECOND) is None
        # Both ordinary passes run while Core's actual old-state removal is held.
        for attempt in range(2):
            await peer.service.async_refresh()
            offered = await _rename_window_offers(peer)
            current, stored = await _document_and_store(peer)
            assert current == stored and _CENTRAL in current["pins"]
            assert current["manual_entries"][_CENTRAL] == actor[_CENTRAL]
            assert current["observed"] == {} and current["audits"] == {}
            if selector:
                assert offered == [], (
                    "The absent alias destination cannot be first-served"
                )
                assert current["analysis_available"] is False
                assert current["static"] == [_FIRST]
                assert current["manual_entries"] == actor
                assert peer.evidence == raw
            else:
                if attempt == 0:
                    assert offered == [
                        _expected_offer(peer, sorted([_SECOND, _CENTRAL, _PIN]))
                    ]
                assert current["analysis_available"] is True
                assert current["static"] == [_SECOND]
                assert current["manual_entries"][_SECOND] == actor[_FIRST]
        player.pause_removal = False
        player.resume.set()
        async with asyncio.timeout(5):
            await player.added.wait()
        assert hass.states.get(_FIRST) is None
        assert hass.states.get(_SECOND).attributes["is_volume_muted"] is True
        await peer.service.async_refresh()
        current, stored = await _document_and_store(peer)
        assert current == stored and current["analysis_available"] is True
        assert current["static"] == [_SECOND]
        if selector:
            ids = sorted([_SECOND, _CENTRAL, _PIN])
            assert await _rename_window_offers(peer) == [_expected_offer(peer, ids)]
        else:
            assert current["manual_entries"][_SECOND] == actor[_FIRST]
            # Serve the republication; leaving it unanswered cost 20 s.
            assert await _rename_window_offers(peer) == []
    finally:
        player.pause_removal = False
        player.resume.set()
        await platform.async_reset()
        await hass.async_block_till_done()
