"""Legacy raw manual IDs cannot acquire claims on a distinct reused entity."""

from copy import deepcopy
from typing import Any

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import instance_id
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.entity_filter_documents import SeedManualIntent
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from tests import test_entity_filter_first_set as first
from tests import test_entity_filter_first_set_rework as rework
from tests.test_entity_filter_documents import _settle
from tests.test_entity_filter_handover import (
    HandoverPeer,
    _document_and_store,
    _seal_evidence,
)
from tests.test_entity_filter_seed import (
    _edit,
    _other_peer,
    _panel,
    _replacement,
    _seed,
)
from tests.test_transport import WsClientFactory

entry = first.entry
forced_socket_cleanup = first.forced_socket_cleanup
hass_storage = first.hass_storage
peer = first.peer
runtime_owner = first.runtime_owner
transport_entry = first.transport_entry
first_set_peer = first.first_set_peer

pytestmark = pytest.mark.parametrize("runtime_owner", [False], indirect=True)


async def _load_legacy(
    first_peer: HandoverPeer,
    second: HandoverPeer,
    document: dict[str, Any],
    user: Any,
) -> None:
    hass = second.hass
    first_peer.service.async_stop()
    await hass.async_block_till_done()
    await Store(hass, 1, documents.storage_key("lovelace")).async_save(document)
    replacement = await _replacement(hass, first_peer.service)
    first_peer.service = first_peer.native.service = replacement
    second.service = second.native.service = replacement
    await replacement.async_start()
    for current in (first_peer, second):
        await replacement.async_set_panel_scope(
            current.entry.entry_id, current.home, user.id
        )
    await replacement.async_refresh()
    restored, disk = await _document_and_store(first_peer)
    assert restored == disk
    assert [row["manual"] for row in restored["seeded"]] == [
        row["manual"] for row in document["seeded"]
    ]


async def _rename(peer: HandoverPeer, old: str, new: str) -> None:
    registry = er.async_get(peer.hass)
    registry.async_update_entity(old, new_entity_id=new)
    peer.hass.states.async_remove(old)
    peer.hass.states.async_set(new, "on")
    await _settle(peer.hass)
    renamed, disk = await _document_and_store(peer)
    assert renamed == disk and renamed["pins"] == [new]
    assert renamed["renames"][old] == new


async def _reuse(peer: HandoverPeer, old: str, new: str) -> None:
    registry = er.async_get(peer.hass)
    reused = registry.async_get_or_create(
        "sensor",
        "seed",
        "distinct-reused-registry-entity",
        suggested_object_id=old.split(".", 1)[1],
    )
    assert reused.entity_id == old
    peer.hass.states.async_set(old, "different entity")
    await _settle(peer.hass)
    released, disk = await _document_and_store(peer)
    assert released == disk and released["pins"] == [new]
    assert old not in released["renames"]


def _withdraw(peer: HandoverPeer) -> None:
    peer.evidence["custody"]["manual"] = []
    raw = peer.evidence["custody"]["raw_settings"]["dashboard_entity_overrides"]
    raw["value_text"] = ""
    raw["updated_at"] += 1
    _seal_evidence(peer.evidence)


@pytest.mark.parametrize("legacy_stage", ["marked", "before_rename", "retained_alias"])
async def test_centrally_covered_legacy_pin_cannot_claim_distinct_reused_entity(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    legacy_stage: str,
) -> None:
    second = first_set_peer
    hass = second.hass
    hass_read_only_user.mock_policy({"entities": True})
    other = await _other_peer(
        hass,
        second.native,
        hass_read_only_user,
        hass_ws_client,
        hass_read_only_access_token,
    )
    first_peer = HandoverPeer(other, await instance_id.async_get(hass))
    try:
        old = (
            er.async_get(hass)
            .async_get_or_create(
                "sensor",
                "seed",
                "original-central-entity",
                suggested_object_id="manual_orphan",
            )
            .entity_id
        )
        new = "sensor.central_renamed"
        hass.states.async_set(old, "on")
        await _settle(hass)
        await _edit(first_peer.service, old, "pinned")
        await _seed(
            hass,
            other,
            _panel(
                hass,
                other,
                stream="filtered",
                subscribed=(),
                manual=(SeedManualIntent(old, True, False),),
            ),
        )
        before, disk = await _document_and_store(first_peer)
        assert before == disk and before["pins"] == [old]
        assert before["seeded"][0]["imported_pins"] == []
        raw_manual = deepcopy(before["seeded"][0]["manual"])
        central = deepcopy(before["manual_entries"][old])
        if legacy_stage == "before_rename":
            before["seeded"][0].pop("pin_ownership_version")
            await _load_legacy(first_peer, second, before, hass_read_only_user)
        await _rename(first_peer, old, new)
        if legacy_stage == "retained_alias":
            retained, disk = await _document_and_store(first_peer)
            assert retained == disk and retained["renames"][old] == new
            retained["seeded"][0].pop("pin_ownership_version")
            await _load_legacy(first_peer, second, retained, hass_read_only_user)
        await _reuse(first_peer, old, new)
        before, disk = await _document_and_store(first_peer)
        assert before == disk and before["manual_entries"][new] == central
        assert before["seeded"][0]["manual"] == raw_manual

        await first._first_native_status(second, "held")
        await _seed(
            hass,
            second.native,
            _panel(
                hass,
                second.native,
                stream="held",
                subscribed=(),
                custody_hash=first._first_set_receipt(second)["custody_cohort"][
                    "sha256"
                ],
                manual=(SeedManualIntent(old, True, False),),
            ),
        )
        mixed, disk = await _document_and_store(second)
        assert mixed == disk and mixed["pins"] == sorted([old, new])
        assert mixed["seeded"][1]["imported_pins"] == [old]
        _withdraw(second)
        if legacy_stage == "marked":
            (offer,) = await rework._selected_offers(second)
        else:
            from custom_components.panel_assistant.transport_sessions import (
                async_get_sessions,
            )
            from tests import test_entity_filter_first_set_mixed_owner as mixed_owner

            # A's stored raw pin cannot identify the distinct entity now at OLD.
            # Only A's current authenticated receipt can settle that ambiguity.
            session = async_get_sessions(hass).get(other.entry.entry_id)
            assert session is not None
            session.capabilities |= {"entity_filter"}  # Fixture-only native grant.
            await first._first_native_status(first_peer, "held")
            mixed_owner._fresh_manual(first_peer, [])
            before_refresh, disk = await _document_and_store(second)
            assert before_refresh == disk == mixed
            assert before_refresh["seeded"][0]["manual"] == raw_manual
            (offer,) = await mixed_owner._select_with_owner(
                second, first_peer, before_refresh
            )
        assert offer["entity_ids"] == ["light.first", new]
        assert offer["hash"] == filter_hash(["light.first", new])
        after, disk = await _document_and_store(second)
        assert after == disk and after["pins"] == [new]
        assert after["manual_entries"][new] == central
        owners = {row["entry_id"]: row for row in after["seeded"]}
        former_owner = owners[other.entry.entry_id]
        assert former_owner["manual"] == (
            raw_manual if legacy_stage == "marked" else []
        )
        assert old not in former_owner["imported_pins"]
        assert owners[second.entry.entry_id]["manual"] == []
        assert owners[second.entry.entry_id]["imported_pins"] == []
        await second.panel.client.close()
        await hass.async_block_till_done()
        replacement = await _replacement(hass, second.service)
        assert await replacement.async_get_document("lovelace") == {
            **after,
            "analysis_available": False,
        }
    finally:
        await other.panel.client.close()


async def test_genuine_legacy_shared_pin_keeps_canonical_owner_until_last_withdrawal(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
) -> None:
    second = first_set_peer
    hass = second.hass
    hass_read_only_user.mock_policy({"entities": True})
    other = await _other_peer(
        hass,
        second.native,
        hass_read_only_user,
        hass_ws_client,
        hass_read_only_access_token,
    )
    first_peer = HandoverPeer(other, await instance_id.async_get(hass))
    try:
        old = (
            er.async_get(hass)
            .async_get_or_create(
                "sensor",
                "seed",
                "genuine-shared-old-entity",
                suggested_object_id="manual_orphan",
            )
            .entity_id
        )
        new = "sensor.shared_renamed"
        hass.states.async_set(old, "on")
        await _settle(hass)
        for native in (other, second.native):
            await _seed(
                hass,
                native,
                _panel(
                    hass,
                    native,
                    stream="filtered",
                    subscribed=(),
                    manual=(SeedManualIntent(old, True, False),),
                ),
            )
        legacy, disk = await _document_and_store(second)
        assert legacy == disk and legacy["pins"] == [old]
        raw_manual = deepcopy(legacy["seeded"][0]["manual"])
        for row in legacy["seeded"]:
            row.pop("pin_ownership_version")
        legacy["seeded"][1]["imported_pins"] = []
        await _load_legacy(first_peer, second, legacy, hass_read_only_user)
        await _rename(first_peer, old, new)
        await _reuse(first_peer, old, new)
        await first._first_native_status(second, "held")
        _withdraw(second)
        (offer,) = await rework._selected_offers(second)
        assert offer["entity_ids"] == ["light.first", new]
        after, disk = await _document_and_store(second)
        assert after == disk and after["pins"] == [new]
        first_row = next(
            row for row in after["seeded"] if row["entry_id"] == other.entry.entry_id
        )
        assert first_row["manual"] == raw_manual
        assert first_row["imported_pins"] == [new]
        await second.panel.client.close()
        await hass.async_block_till_done()
        await _seed(
            hass,
            other,
            _panel(hass, other, stream="held", subscribed=(), custody_hash="b" * 64),
        )
        final, disk = await _document_and_store(first_peer)
        assert final == disk and final["pins"] == []
        assert all(row["imported_pins"] == [] for row in final["seeded"])
        replacement = await _replacement(hass, first_peer.service)
        assert await replacement.async_get_document("lovelace") == {
            **final,
            "analysis_available": False,
        }
    finally:
        await other.panel.client.close()


async def test_legacy_collision_cannot_erase_old_identity_before_registry_reuse(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
) -> None:
    second = first_set_peer
    hass = second.hass
    hass_read_only_user.mock_policy({"entities": True})
    other = await _other_peer(
        hass,
        second.native,
        hass_read_only_user,
        hass_ws_client,
        hass_read_only_access_token,
    )
    first_peer = HandoverPeer(other, await instance_id.async_get(hass))
    try:
        old = (
            er.async_get(hass)
            .async_get_or_create(
                "sensor",
                "seed",
                "legacy-before-two-renames",
                suggested_object_id="manual_orphan",
            )
            .entity_id
        )
        new, target = "sensor.intermediate_renamed", "sensor.empty_owner_central_target"
        hass.states.async_set(old, "on")
        await _settle(hass)
        await _seed(
            hass,
            other,
            _panel(
                hass,
                other,
                stream="filtered",
                subscribed=(),
                manual=(SeedManualIntent(old, True, False),),
            ),
        )
        await _rename(first_peer, old, new)
        await _reuse(first_peer, old, new)
        legacy, disk = await _document_and_store(first_peer)
        assert legacy == disk and legacy["pins"] == [new]
        assert legacy["seeded"][0]["imported_pins"] == [new]
        raw_manual = deepcopy(legacy["seeded"][0]["manual"])
        legacy["seeded"][0].pop("pin_ownership_version")
        await _load_legacy(first_peer, second, legacy, hass_read_only_user)
        loaded, disk = await _document_and_store(first_peer)
        assert loaded == disk and old not in loaded["renames"]
        assert loaded["seeded"][0]["manual"] == raw_manual
        assert loaded["seeded"][0]["imported_pins"] == [new]

        assert er.async_get(hass).async_get(target) is None
        hass.states.async_set(target, "central entity")
        await _settle(hass)
        assert er.async_get(hass).async_get(target) is None
        await _edit(first_peer.service, target, "pinned")
        assert er.async_get(hass).async_get(target) is None
        central = deepcopy(
            (await _document_and_store(first_peer))[0]["manual_entries"][target]
        )
        # Registry rename requires a state-free destination. The confirmed
        # central intent survives removing this state-only setup value.
        hass.states.async_remove(target)
        await _settle(hass)
        assert (await _document_and_store(first_peer))[0]["manual_entries"][
            target
        ] == central
        await _rename(first_peer, new, target)
        collided, disk = await _document_and_store(first_peer)
        assert collided == disk and collided["pins"] == [target]
        assert collided["seeded"][0]["manual"] == raw_manual
        assert collided["seeded"][0]["imported_pins"] == []
        assert collided["manual_entries"][target] == central

        await first._first_native_status(second, "held")
        await _seed(
            hass,
            second.native,
            _panel(
                hass,
                second.native,
                stream="held",
                subscribed=(),
                custody_hash=first._first_set_receipt(second)["custody_cohort"][
                    "sha256"
                ],
                manual=(SeedManualIntent(old, True, False),),
            ),
        )
        mixed, disk = await _document_and_store(second)
        assert mixed == disk and mixed["pins"] == sorted([old, target])
        assert mixed["seeded"][1]["imported_pins"] == [old]
        _withdraw(second)
        from custom_components.panel_assistant.transport_sessions import (
            async_get_sessions,
        )
        from tests import test_entity_filter_first_set_mixed_owner as mixed_owner

        # The persisted negative evidence cannot be resolved by another peer's
        # withdrawal. Admit A's fresh current Automatic intent explicitly.
        session = async_get_sessions(hass).get(other.entry.entry_id)
        assert session is not None
        session.capabilities |= {"entity_filter"}  # Fixture-only native grant.
        await first._first_native_status(first_peer, "held")
        mixed_owner._fresh_manual(first_peer, [])
        before_refresh, disk = await _document_and_store(second)
        assert before_refresh == disk == mixed
        (offer,) = await mixed_owner._select_with_owner(
            second, first_peer, before_refresh
        )
        assert offer["entity_ids"] == ["light.first", target]
        assert offer["hash"] == filter_hash(["light.first", target])
        after, disk = await _document_and_store(second)
        assert after == disk and after["pins"] == [target]
        assert before_refresh["seeded"][0]["manual"] == raw_manual
        assert after["seeded"][0]["manual"] == []
        assert after["seeded"][0]["pin_ownership_version"] == 1
        assert old not in after["seeded"][0]["imported_pins"]
        assert after["seeded"][1]["manual"] == []
        assert after["seeded"][1]["imported_pins"] == []
        assert after["manual_entries"][target] == central
        await second.panel.client.close()
        await hass.async_block_till_done()
        replacement = await _replacement(hass, second.service)
        assert await replacement.async_get_document("lovelace") == {
            **after,
            "analysis_available": False,
        }
    finally:
        await other.panel.client.close()
