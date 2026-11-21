"""A retained native spelling follows only confirmed, permitted registry aliases."""

from copy import deepcopy
from typing import Any

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.panel_assistant.entity_filter_documents import SeedManualIntent
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from tests import test_entity_filter_first_set as first
from tests import test_entity_filter_first_set_mixed_owner as mixed
from tests import test_entity_filter_first_set_rework as rework
from tests.test_entity_filter_documents import _config, _save, _settle
from tests.test_entity_filter_handover import (
    HandoverPeer,
    _document_and_store,
    _seal_evidence,
)
from tests.test_entity_filter_seed import _edit, _other_peer, _panel, _seed
from tests.test_transport import WsClientFactory

entry = first.entry
forced_socket_cleanup = first.forced_socket_cleanup
hass_storage = first.hass_storage
peer = first.peer
runtime_owner = first.runtime_owner
transport_entry = first.transport_entry
first_set_peer = first.first_set_peer

pytestmark = pytest.mark.parametrize("runtime_owner", [False], indirect=True)


async def _renamed_after_prior_native_seed(
    peer: HandoverPeer, user: Any
) -> tuple[str, str, list[dict[str, Any]], str]:
    user.mock_policy({"entities": True})
    registry = er.async_get(peer.hass)
    old = registry.async_get_or_create(
        "sensor",
        "seed",
        "same-retained-native-pin",
        suggested_object_id="manual_orphan",
    ).entity_id
    assert old == "sensor.manual_orphan"
    new = "sensor.manual_renamed"
    peer.hass.states.async_set(old, "on")
    await _settle(peer.hass)
    await first._first_native_status(peer, "held")
    initial = first._expected_offer(peer)
    await _seed(
        peer.hass,
        peer.native,
        _panel(
            peer.hass,
            peer.native,
            stream="held",
            subscribed=(),
            custody_hash=initial["first_set_target"]["custody_hash"],
            manual=(SeedManualIntent(old, True, False),),
        ),
    )
    before, stored = await _document_and_store(peer)
    assert before == stored and before["pins"] == [old]
    raw_manual = deepcopy(before["seeded"][0]["manual"])

    registry.async_update_entity(old, new_entity_id=new)
    peer.hass.states.async_remove(old)
    peer.hass.states.async_set(new, "on")
    await _settle(peer.hass)
    renamed, stored = await _document_and_store(peer)
    assert renamed == stored and renamed["pins"] == [new]
    assert renamed["renames"][old] == new
    assert renamed["seeded"][0]["manual"] == raw_manual
    # A new native custody snapshot can keep exactly the same raw local intent.
    peer.evidence["custody"]["raw_settings"]["dashboard_entity_overrides"][
        "updated_at"
    ] += 1
    _seal_evidence(peer.evidence)
    return old, new, raw_manual, initial["first_set_target"]["custody_hash"]


@pytest.mark.parametrize(
    "destination_owner", ["native", "automatic", "pinned", "excluded", "other_peer"]
)
async def test_changed_custody_retry_resolves_pin_before_central_and_peer_policy(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    destination_owner: str,
) -> None:
    peer = first_set_peer
    old, new, raw_manual, prior_custody = await _renamed_after_prior_native_seed(
        peer, hass_read_only_user
    )
    other = None
    try:
        if destination_owner in {"automatic", "pinned", "excluded"}:
            if destination_owner == "pinned":
                await _edit(peer.service, new, "automatic")
            await _edit(peer.service, new, destination_owner)
        elif destination_owner == "other_peer":
            other = await _other_peer(
                peer.hass,
                peer.native,
                hass_read_only_user,
                hass_ws_client,
                hass_read_only_access_token,
            )
            await _seed(
                peer.hass,
                other,
                _panel(
                    peer.hass,
                    other,
                    stream="held",
                    subscribed=(),
                    manual=(SeedManualIntent(new, True, False),),
                ),
            )
        before, _ = await _document_and_store(peer)
        (offer,) = await rework._selected_offers(peer)
        expected = ["light.first"]
        if destination_owner in {"native", "pinned", "other_peer"}:
            expected.append(new)
        assert offer["entity_ids"] == expected
        assert offer["hash"] == filter_hash(expected)
        assert offer["first_set_target"]["custody_hash"] != prior_custody
        after, stored = await _document_and_store(peer)
        assert after == stored
        record = next(
            row for row in after["seeded"] if row["entry_id"] == peer.entry.entry_id
        )
        assert record["manual"] == raw_manual
        assert old not in after["pins"]
        assert record["imported_pins"] == (
            [new] if destination_owner in {"native", "other_peer"} else []
        )
        if destination_owner in {"automatic", "pinned", "excluded"}:
            assert after["manual_entries"] == before["manual_entries"]
        if other is not None:
            other_before = next(
                row
                for row in before["seeded"]
                if row["entry_id"] == other.entry.entry_id
            )
            other_after = next(
                row
                for row in after["seeded"]
                if row["entry_id"] == other.entry.entry_id
            )
            assert other_after == other_before
    finally:
        if other is not None:
            await other.panel.client.close()


async def test_retry_refuses_denied_alias_destination_without_rewriting_custody(
    first_set_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = first_set_peer
    old, new, raw_manual, _ = await _renamed_after_prior_native_seed(
        peer, hass_read_only_user
    )
    hass_read_only_user.mock_policy(
        {"entities": {"entity_ids": {"light.first": True, old: True, new: False}}}
    )
    before = await _document_and_store(peer)
    assert await rework._selected_offers(peer) == []
    assert await _document_and_store(peer) == before
    assert before[0]["seeded"][0]["manual"] == raw_manual
    assert before[0]["seeded"][0]["imported_pins"] == [new]


async def test_retry_rechecks_alias_permission_after_final_native_custody_await(
    first_set_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = first_set_peer
    old, new, _, _ = await _renamed_after_prior_native_seed(peer, hass_read_only_user)
    before = await _document_and_store(peer)
    evidence_replies = 0

    async def revoke_during_final_custody(event: dict[str, Any]) -> None:
        nonlocal evidence_replies
        if event["op"] == "dashboard.entities.evidence":
            evidence_replies += 1
            if evidence_replies == 2:
                hass_read_only_user.mock_policy(
                    {
                        "entities": {
                            "entity_ids": {"light.first": True, old: True, new: False}
                        }
                    }
                )

    assert (
        await first._select_and_settle(peer, before_reply=revoke_during_final_custody)
        == []
    )
    assert evidence_replies == 2
    assert await _document_and_store(peer) == before


async def test_reused_registry_spelling_requires_a_new_native_pin(
    first_set_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = first_set_peer
    old, new, raw_manual, prior_custody = await _renamed_after_prior_native_seed(
        peer, hass_read_only_user
    )
    replacement = er.async_get(peer.hass).async_get_or_create(
        "sensor",
        "seed",
        "different-entity-reusing-native-spelling",
        suggested_object_id=old.split(".", 1)[1],
    )
    assert replacement.entity_id == old
    peer.hass.states.async_set(old, "new entity")
    await _settle(peer.hass)
    before, stored = await _document_and_store(peer)
    assert before == stored and old not in before["renames"]
    retry = await rework._prepare_first_intent(peer)
    assert retry.status == "prepared" and retry.plan is not None, retry
    canonical = ("light.first", new)
    assert (retry.plan.entity_ids, retry.plan.filter_hash) == (
        canonical,
        filter_hash(canonical),
    )
    retained, stored = await _document_and_store(peer)
    assert retained == stored and retained["pins"] == [new]
    assert retained["seeded"][0]["manual"] == raw_manual
    assert retained["seeded"][0]["imported_pins"] == [new]
    assert retained["seeded"][0]["custody_hash"] != prior_custody

    mixed._fresh_manual(peer, [])
    withdrawal = await rework._prepare_first_intent(peer)
    assert withdrawal.status == "prepared" and withdrawal.plan is not None, withdrawal
    assert (withdrawal.plan.entity_ids, withdrawal.plan.filter_hash) == (
        ("light.first",),
        filter_hash(["light.first"]),
    )
    withdrawn, stored = await _document_and_store(peer)
    assert withdrawn == stored and withdrawn["pins"] == []
    assert withdrawn["seeded"][0]["manual"] == []

    mixed._fresh_manual(peer, [old])
    (offer,) = await rework._selected_offers(peer)
    repinned = ["light.first", old]
    assert (offer["entity_ids"], offer["hash"]) == (repinned, filter_hash(repinned))
    after, stored = await _document_and_store(peer)
    assert after == stored and after["pins"] == [old]
    assert after["seeded"][0]["manual"] == raw_manual
    assert after["seeded"][0]["imported_pins"] == [old]
    assert new not in after["pins"]


async def _structural_alias_without_seed(
    peer: HandoverPeer, user: Any
) -> tuple[str, str]:
    user.mock_policy({"entities": True})
    registry = er.async_get(peer.hass)
    old = registry.async_get_or_create(
        "sensor", "seed", "unseeded-structural-pin", suggested_object_id="manual_orphan"
    ).entity_id
    new = "sensor.manual_renamed"
    peer.hass.states.async_set(old, "on")
    await _save(peer.hass, _config("light.first", old))
    await _settle(peer.hass)
    registry.async_update_entity(old, new_entity_id=new)
    peer.hass.states.async_remove(old)
    peer.hass.states.async_set(new, "on")
    await _settle(peer.hass)
    current, stored = await _document_and_store(peer)
    assert current == stored and current["renames"][old] == new
    assert current["seeded"] == []
    return old, new


@pytest.mark.parametrize("exclude_first", [False, True])
async def test_alias_pin_dominates_incoming_exclusion_in_either_raw_order(
    first_set_peer: HandoverPeer, hass_read_only_user: Any, exclude_first: bool
) -> None:
    peer = first_set_peer
    old, new = await _structural_alias_without_seed(peer, hass_read_only_user)
    manual = [SeedManualIntent(old, True, False), SeedManualIntent(new, False, True)]
    if exclude_first:
        manual.reverse()
    await _seed(
        peer.hass,
        peer.native,
        _panel(
            peer.hass,
            peer.native,
            subscribed=(),
            history="never_served",
            manual=tuple(manual),
        ),
    )
    after, stored = await _document_and_store(peer)
    assert after == stored
    assert after["pins"] == [new]
    assert after["exclusions"] == []
    assert after["inactive_exclusions"][new]["reason"] == "panel_conflict"
    assert after["seeded"][0]["manual"] == [
        {"entity_id": item.entity_id, "pinned": item.pinned, "excluded": item.excluded}
        for item in manual
    ]


async def test_retained_alias_pin_demotes_only_an_imported_destination_exclusion(
    first_set_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = first_set_peer
    old, new = await _structural_alias_without_seed(peer, hass_read_only_user)
    await _seed(
        peer.hass,
        peer.native,
        _panel(
            peer.hass,
            peer.native,
            subscribed=(),
            history="never_served",
            manual=(SeedManualIntent(new, False, True),),
        ),
    )
    before, stored = await _document_and_store(peer)
    assert before == stored and before["exclusions"] == [new]
    assert before["seeded"][0]["imported_exclusions"] == [new]
    await _seed(
        peer.hass,
        peer.native,
        _panel(
            peer.hass,
            peer.native,
            stream="held",
            subscribed=(),
            custody_hash="b" * 64,
            manual=(SeedManualIntent(old, True, False),),
        ),
    )
    after, stored = await _document_and_store(peer)
    assert after == stored and after["pins"] == [new]
    assert after["exclusions"] == []
    assert new in after["effective"]
    assert after["inactive_exclusions"][new]["reason"] == "panel_conflict"
    assert after["seeded"][0]["manual"][0]["entity_id"] == old
