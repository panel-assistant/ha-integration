"""Unrecorded legacy raw pins need current owner custody before first delivery."""

from copy import deepcopy
from typing import Any

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import instance_id

from custom_components.panel_assistant.entity_filter_documents import SeedManualIntent
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests import test_entity_filter_first_set as first
from tests import test_entity_filter_first_set_mixed_owner as mixed
from tests import test_entity_filter_first_set_rework as rework
from tests.test_entity_filter_documents import _save, _settle
from tests.test_entity_filter_first_set_empty_owner import _load_legacy, _withdraw
from tests.test_entity_filter_handover import (
    HandoverPeer,
    _document_and_store,
    _unicode_config,
)
from tests.test_entity_filter_seed import _other_peer, _panel, _replacement, _seed
from tests.test_transport import WsClientFactory

entry = first.entry
forced_socket_cleanup = first.forced_socket_cleanup
hass_storage = first.hass_storage
peer = first.peer
runtime_owner = first.runtime_owner
transport_entry = first.transport_entry
first_set_peer = first.first_set_peer

pytestmark = pytest.mark.parametrize("runtime_owner", [False], indirect=True)


@pytest.mark.parametrize(
    "owner_state",
    [
        "expired-shared",
        "reused-spelling",
        "partial-anchor",
        "fresh",
        "empty-raw",
        "authoritative-empty",
    ],
)
async def test_unrecorded_legacy_pin_requires_current_native_owner(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    owner_state: str,
) -> None:
    target = first_set_peer
    hass = target.hass
    hass_read_only_user.mock_policy({"entities": True})
    other = await _other_peer(
        hass,
        target.native,
        hass_read_only_user,
        hass_ws_client,
        hass_read_only_access_token,
    )
    owner = HandoverPeer(other, await instance_id.async_get(hass))
    try:
        registry = er.async_get(hass)
        old = registry.async_get_or_create(
            "sensor",
            "seed",
            "empty-import-original",
            suggested_object_id="empty_import_old",
        ).entity_id
        new = "sensor.empty_import_renamed"
        anchor = "sensor.empty_import_independent"
        hass.states.async_set(old, "on")
        if owner_state == "partial-anchor":
            registry.async_get_or_create(
                "sensor", "seed", "empty-import-anchor", suggested_object_id=anchor[7:]
            )
            hass.states.async_set(anchor, "on")
        await _settle(hass)

        owner_pins = [] if owner_state == "empty-raw" else [old]
        if owner_state == "partial-anchor":
            owner_pins.append(anchor)
        for native, ids in ((target.native, [old]), (other, owner_pins)):
            await _seed(
                hass,
                native,
                _panel(
                    hass,
                    native,
                    stream="filtered",
                    subscribed=(),
                    manual=tuple(SeedManualIntent(i, True, False) for i in ids),
                ),
            )

        registry.async_update_entity(old, new_entity_id=new)
        hass.states.async_remove(old)
        hass.states.async_set(new, "on")
        await _settle(hass)
        reused = registry.async_get_or_create(
            "sensor", "seed", "empty-import-distinct-reuse", suggested_object_id=old[7:]
        )
        assert reused.entity_id == old
        hass.states.async_set(old, "different entity")
        await _settle(hass)
        if owner_state == "reused-spelling":
            # Record the canonical spelling before adding the different entity
            # now registered under OLD. An unchanged raw OLD is the original pin.
            await _save(hass, _unicode_config())
            await _settle(hass)
            await target.report_applied()
            for pins in ([new], sorted([old, new])):
                mixed._fresh_manual(target, pins)
                prepared = await target.finish(target.start())
                assert prepared.status == "prepared", prepared
                document, disk = await _document_and_store(target)
                assert document == disk and document["pins"] == pins

        legacy, disk = await _document_and_store(target)
        assert legacy == disk and old not in legacy["renames"]
        target_row = next(
            row for row in legacy["seeded"] if row["entry_id"] == target.entry.entry_id
        )
        owner_row = next(
            row for row in legacy["seeded"] if row["entry_id"] == owner.entry.entry_id
        )
        target_pins = sorted([old, new]) if owner_state == "reused-spelling" else [new]
        assert target_row["imported_pins"] == target_pins
        # Reload a genuine pre-marker row, retaining its exact raw and imports.
        target_row.pop("pin_ownership_version", None)
        target_row.pop("pin_ownership_unresolved", None)
        if owner_state != "authoritative-empty":
            owner_row.pop("pin_ownership_version")
        # Supported old-format Stores recorded only the first importer. An
        # unrelated explicit claim cannot identify the remaining raw spelling.
        owner_row["imported_pins"] = [anchor] if owner_state == "partial-anchor" else []
        original_manual = deepcopy(owner_row["manual"])
        assert {row["entity_id"] for row in original_manual} == set(owner_pins)
        await _load_legacy(owner, target, legacy, hass_read_only_user)

        await first._first_native_status(target, "held")
        _withdraw(target)
        if owner_state == "reused-spelling":
            mixed._fresh_manual(target, [new])
        before, disk = await _document_and_store(target)
        assert before == disk
        ambiguous = owner_state in {
            "expired-shared",
            "reused-spelling",
            "partial-anchor",
        }
        if owner_state == "fresh":
            session = async_get_sessions(hass).get(owner.entry.entry_id)
            assert session is not None
            session.capabilities |= {"entity_filter"}  # Fixture-only native grant.
            await first._first_native_status(owner, "held")
            mixed._fresh_manual(owner, [new])
            offers = await mixed._select_with_owner(target, owner, before)
        else:
            await other.panel.client.close()
            await hass.async_block_till_done()
            offers = await rework._selected_offers(target)
        after, disk = await _document_and_store(target)
        assert after == disk
        if ambiguous:
            assert offers == [] and after == before, (
                f"Unrecorded legacy ownership must hold without changing Store: "
                f"offers={offers!r}, before={before['pins']!r}, after={after['pins']!r}"
            )
        else:
            expected_pins = [new] if owner_state == "fresh" else []
            expected = ["light.first", *expected_pins]
            (offer,) = offers
            assert (offer["entity_ids"], offer["hash"], after["pins"]) == (
                expected,
                filter_hash(expected),
                expected_pins,
            )
            assert old not in after["pins"]
        settled_owner = next(
            row for row in after["seeded"] if row["entry_id"] == owner.entry.entry_id
        )
        assert settled_owner["manual"] == (
            [{"entity_id": new, "pinned": True, "excluded": False}]
            if owner_state == "fresh"
            else original_manual
        )
        if owner_state == "fresh":
            assert settled_owner["imported_pins"] == [new]
        await target.panel.client.close()
        await hass.async_block_till_done()
        replacement = await _replacement(hass, target.service)
        assert await replacement.async_get_document("lovelace") == {
            **after,
            "analysis_available": False,
        }
    finally:
        await other.panel.client.close()
