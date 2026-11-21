"""Old forensic spellings cannot claim a different entity after registry reuse."""

from copy import deepcopy
from typing import Any

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import instance_id
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.entity_filter_documents import SeedManualIntent
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests import test_entity_filter_first_set as first
from tests import test_entity_filter_first_set_alias_retry as alias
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


@pytest.mark.parametrize("central_reused_pin", [False, True])
@pytest.mark.parametrize("legacy_first_owner", [False, True])
async def test_withdrawal_of_reused_spelling_preserves_only_actual_pin_owners(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    central_reused_pin: bool,
    legacy_first_owner: bool,
) -> None:
    second = first_set_peer
    hass = second.hass
    other = await _other_peer(
        hass,
        second.native,
        hass_read_only_user,
        hass_ws_client,
        hass_read_only_access_token,
    )
    first_peer = HandoverPeer(other, await instance_id.async_get(hass))
    session = async_get_sessions(hass).get(other.entry.entry_id)
    assert session is not None
    session.capabilities |= {"entity_filter"}  # Fixture-only native grant.
    try:
        old, new, raw_first_manual, _ = await alias._renamed_after_prior_native_seed(
            first_peer, hass_read_only_user
        )
        reused = er.async_get(hass).async_get_or_create(
            "sensor",
            "seed",
            "other-real-entity-at-old-spelling",
            suggested_object_id=old.split(".", 1)[1],
        )
        assert reused.entity_id == old
        hass.states.async_set(old, "different entity")
        await _settle(hass)
        before, disk = await _document_and_store(first_peer)
        assert before == disk and before["pins"] == [new]
        assert old not in before["renames"]
        assert before["seeded"][0]["manual"] == raw_first_manual
        assert before["seeded"][0]["imported_pins"] == [new]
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
        current, disk = await _document_and_store(second)
        assert current == disk and current["pins"] == sorted([old, new])
        first_row = next(
            row
            for row in current["seeded"]
            if row["entry_id"] == first_peer.entry.entry_id
        )
        second_row = next(
            row for row in current["seeded"] if row["entry_id"] == second.entry.entry_id
        )
        assert first_row["imported_pins"] == [new]
        assert second_row["imported_pins"] == [old]
        if legacy_first_owner:
            # The held build already persisted this raw/canonical split before
            # an ownership marker existed. Only that optional marker is absent.
            first_peer.service.async_stop()
            await hass.async_block_till_done()
            first_row = next(
                row
                for row in current["seeded"]
                if row["entry_id"] == first_peer.entry.entry_id
            )
            first_row.pop("pin_ownership_version", None)
            await Store(hass, 1, documents.storage_key("lovelace")).async_save(current)
            replacement = await _replacement(hass, first_peer.service)
            first_peer.service = first_peer.native.service = replacement
            second.service = second.native.service = replacement
            await replacement.async_start()
            for current_peer in (first_peer, second):
                await replacement.async_set_panel_scope(
                    current_peer.entry.entry_id,
                    current_peer.home,
                    hass_read_only_user.id,
                )
            await replacement.async_refresh()
            restored, disk = await _document_and_store(second)
            assert restored == disk
            restored_first = next(
                row
                for row in restored["seeded"]
                if row["entry_id"] == first_peer.entry.entry_id
            )
            assert restored_first == first_row
            assert restored_first["manual"] == raw_first_manual
            assert restored_first["imported_pins"] == [new]

        raw_first_row = deepcopy(first_row)
        if central_reused_pin:
            await _edit(second.service, old, "automatic")
            await _edit(second.service, old, "pinned")
        central_entries = deepcopy(
            (await _document_and_store(second))[0]["manual_entries"]
        )

        # B's actual new native receipt withdraws only B's reused entity. A's
        # forensic old spelling remains untouched; its known import is NEW.
        second.evidence["custody"]["manual"] = []
        raw_override = second.evidence["custody"]["raw_settings"][
            "dashboard_entity_overrides"
        ]
        raw_override["value_text"] = ""
        raw_override["updated_at"] += 1
        _seal_evidence(second.evidence)
        refreshed_manual = None
        if legacy_first_owner and not central_reused_pin:
            from tests import test_entity_filter_first_set_mixed_owner as mixed

            # This old record cannot pair its raw spelling with NEW. Supply
            # genuinely current native intent rather than guess its history.
            await first._first_native_status(first_peer, "held")
            mixed._fresh_manual(first_peer, [new])
            before_refresh, disk = await _document_and_store(second)
            assert before_refresh == disk
            (offer,) = await mixed._select_with_owner(
                second, first_peer, before_refresh
            )
            refreshed_manual = [{"entity_id": new, "pinned": True, "excluded": False}]
        else:
            (offer,) = await rework._selected_offers(second)
        expected = sorted(["light.first", new, *([old] if central_reused_pin else [])])
        assert offer["entity_ids"] == expected
        assert offer["hash"] == filter_hash(expected)
        after, disk = await _document_and_store(second)
        assert after == disk
        assert after["pins"] == sorted([new, *([old] if central_reused_pin else [])])
        final_first = next(
            row
            for row in after["seeded"]
            if row["entry_id"] == first_peer.entry.entry_id
        )
        final_second = next(
            row for row in after["seeded"] if row["entry_id"] == second.entry.entry_id
        )
        if refreshed_manual is None:
            assert final_first["manual"] == raw_first_manual == raw_first_row["manual"]
        else:
            assert before_refresh["seeded"] == current["seeded"]
            assert raw_first_row["manual"] == raw_first_manual
            assert final_first["manual"] == refreshed_manual
            assert final_first["pin_ownership_version"] == 1
        assert final_first["imported_pins"] == [new]
        assert final_second["manual"] == [] and final_second["imported_pins"] == []
        assert after["manual_entries"] == central_entries

        await second.panel.client.close()
        await hass.async_block_till_done()
        replacement = await _replacement(hass, second.service)
        reloaded = await replacement.async_get_document("lovelace")
        assert reloaded == {**after, "analysis_available": False}
    finally:
        await other.panel.client.close()


async def test_same_custody_retry_upgrades_legacy_pin_ownership_once_and_reloads(
    first_set_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = first_set_peer
    hass = peer.hass
    hass_read_only_user.mock_policy({"entities": True})
    snapshot = _panel(
        hass,
        peer.native,
        stream="held",
        subscribed=(),
        manual=(SeedManualIntent("sensor.manual_orphan", True, False),),
    )
    await _seed(hass, peer.native, snapshot)
    legacy, disk = await _document_and_store(peer)
    assert legacy == disk
    # Supported pre-marker files remain readable. Removing only this optional
    # field models a genuine old owner record without changing its claims.
    peer.service.async_stop()
    await hass.async_block_till_done()
    legacy["seeded"][0].pop("pin_ownership_version", None)
    await Store(hass, 1, documents.storage_key("lovelace")).async_save(legacy)
    replacement = await _replacement(hass, peer.service)
    peer.service = peer.native.service = replacement
    await replacement.async_start()
    await replacement.async_set_panel_scope(
        peer.entry.entry_id, "lovelace", hass_read_only_user.id
    )
    await replacement.async_refresh()
    before, disk = await _document_and_store(peer)
    assert before == disk and before["seeded"][0] == legacy["seeded"][0]

    result = await _seed(hass, peer.native, snapshot)
    assert result["changed"] is True
    upgraded, disk = await _document_and_store(peer)
    assert upgraded == disk and upgraded["pins"] == before["pins"]
    assert upgraded["seeded"][0]["pin_ownership_version"] == 1
    assert upgraded["seeded"][0]["manual"] == before["seeded"][0]["manual"]
    assert upgraded["seeded"][0]["imported_pins"] == ["sensor.manual_orphan"]
    assert upgraded["revision"] == before["revision"]
    assert upgraded["edit_revision"] == before["edit_revision"] + 1
    repeated = await _seed(hass, peer.native, snapshot)
    assert repeated["changed"] is False
    assert await _document_and_store(peer) == (upgraded, upgraded)
    replacement = await _replacement(hass, peer.service)
    assert await replacement.async_get_document("lovelace") == {
        **upgraded,
        "analysis_available": False,
    }


async def test_boolean_pin_ownership_version_cannot_load_as_integer_one(
    first_set_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = first_set_peer
    hass_read_only_user.mock_policy({"entities": True})
    await _seed(
        peer.hass,
        peer.native,
        _panel(
            peer.hass,
            peer.native,
            stream="held",
            subscribed=(),
            manual=(SeedManualIntent("sensor.manual_orphan", True, False),),
        ),
    )
    current, disk = await _document_and_store(peer)
    assert current == disk
    peer.service.async_stop()
    await peer.hass.async_block_till_done()
    current["seeded"][0]["pin_ownership_version"] = True
    await Store(peer.hass, 1, documents.storage_key("lovelace")).async_save(current)
    replacement = await _replacement(peer.hass, peer.service)
    assert await replacement.async_get_document("lovelace") is None
