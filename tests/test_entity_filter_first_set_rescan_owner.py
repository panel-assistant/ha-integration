"""Scan metadata changes cannot reassign unchanged native pin ownership."""

import asyncio
from copy import deepcopy
from typing import Any

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import instance_id

from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests import test_entity_filter_first_set as first
from tests import test_entity_filter_first_set_live_alias as live
from tests import test_entity_filter_first_set_mixed_owner as mixed
from tests import test_entity_filter_first_set_rework as rework
from tests.test_entity_filter_documents import _save, _settle
from tests.test_entity_filter_first_set_empty_owner import _load_legacy, _withdraw
from tests.test_entity_filter_handover import (
    HandoverPeer,
    _document_and_store,
    _seal_evidence,
    _unicode_config,
)
from tests.test_entity_filter_seed import _edit, _other_peer, _replacement
from tests.test_entity_filter_shadow_transport import ShadowPeer
from tests.test_management import MANAGED, Panel
from tests.test_transport import HELLO, OTHER_DID, WsClientFactory, _send

entry = first.entry
forced_socket_cleanup = first.forced_socket_cleanup
hass_storage = first.hass_storage
peer = first.peer
runtime_owner = first.runtime_owner
transport_entry = first.transport_entry
first_set_peer = first.first_set_peer

pytestmark = pytest.mark.parametrize("runtime_owner", [False], indirect=True)


def _rescan(owner: HandoverPeer) -> None:
    """Model commitSync's generation/time update without editing intent."""
    custody = deepcopy(owner.evidence["custody"])
    original_hash = owner.evidence["custody_cohort"]["sha256"]
    owner.evidence["sync_generation"] += 1
    owner.evidence["last_sync_at"] += 1
    owner.status["learning"]["last_sync_at"] += 1
    _seal_evidence(owner.evidence)
    assert owner.evidence["custody"] == custody
    assert owner.evidence["custody_cohort"]["sha256"] != original_hash


def _stored_manual(owner: HandoverPeer) -> list[dict[str, Any]]:
    return [
        {key: value for key, value in row.items() if key != "path"}
        for row in owner.evidence["custody"]["manual"]
    ]


async def _reconnect(
    owner: HandoverPeer, clients: WsClientFactory, token: str
) -> HandoverPeer:
    previous = async_get_sessions(owner.hass).get(owner.entry.entry_id)
    client = await clients(owner.hass, token)
    hello = await _send(client, {**HELLO, "did": OTHER_DID, "capabilities": MANAGED})
    assert hello["success"], hello
    current = HandoverPeer(
        ShadowPeer(Panel(client, hello), owner.entry, owner.service),
        await instance_id.async_get(owner.hass),
    )
    for name in ("evidence", "status", "applied", "subscribed", "home", "page_size"):
        setattr(current, name, deepcopy(getattr(owner, name)))
    session = async_get_sessions(owner.hass).get(owner.entry.entry_id)
    assert session is not None and session is not previous
    session.capabilities |= {"entity_filter"}  # Fixture-only native grant.
    await current.report_applied()
    return current


@pytest.mark.parametrize(
    "change",
    [
        "scan",
        "denied-canonical",
        "legacy-scan",
        "add-pin",
        "unrelated-exclusion",
        "withdraw-all",
        "partial-removal",
        "central-automatic",
        "central-pinned",
        "central-excluded",
        "aggregate-shadow",
    ],
)
async def test_rescan_keeps_canonical_intent_and_current_permission(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    change: str,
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
        await _save(hass, _unicode_config())
        await _settle(hass)
        registry = er.async_get(hass)
        old = registry.async_get_or_create(
            "sensor", "seed", "rescan-original", suggested_object_id="rescan_old"
        ).entity_id
        new, extra = "sensor.rescan_renamed", "sensor.rescan_extra"
        hass.states.async_set(old, "on")
        hass.states.async_set(extra, "on")
        await _settle(hass)
        for current in (target, owner):
            await current.service.async_set_panel_scope(
                current.entry.entry_id, current.home, hass_read_only_user.id
            )
            await _settle(hass)
            session = async_get_sessions(hass).get(current.entry.entry_id)
            assert session is not None
            session.capabilities |= {"entity_filter"}  # Fixture-only native grant.
            ids = [old]
            if current is owner and change == "partial-removal":
                ids.append(extra)
            mixed._fresh_manual(current, sorted(ids))
            await current.report_applied()
            prepared = await current.finish(current.start())
            assert prepared.status == "prepared", prepared
            document, disk = await _document_and_store(current)
            assert document == disk
            row = next(
                r for r in document["seeded"] if r["entry_id"] == current.entry.entry_id
            )
            assert row["custody_hash"] == current.evidence["custody_cohort"]["sha256"]

        original_manual = _stored_manual(owner)
        original_custody = deepcopy(owner.evidence["custody"])
        registry.async_update_entity(old, new_entity_id=new)
        hass.states.async_remove(old)
        hass.states.async_set(new, "on")
        await _settle(hass)
        reused = registry.async_get_or_create(
            "sensor", "seed", "rescan-distinct-reuse", suggested_object_id=old[7:]
        )
        assert reused.entity_id == old
        hass.states.async_set(old, "unrelated replacement")
        await _settle(hass)
        before, disk = await _document_and_store(owner)
        assert before == disk and old not in before["renames"]
        row = next(r for r in before["seeded"] if r["entry_id"] == owner.entry.entry_id)
        assert new in row["imported_pins"] and row["manual"] == original_manual

        if change == "legacy-scan":
            row.pop("pin_ownership_version")
            row["imported_pins"] = []
            await _load_legacy(owner, target, before, hass_read_only_user)
        elif change.startswith("central-"):
            mode = change.removeprefix("central-")
            if mode == "pinned":
                await _edit(owner.service, new, "automatic")
            await _edit(owner.service, new, mode)

        before, disk = await _document_and_store(owner)
        assert before == disk
        _rescan(owner)
        if change == "aggregate-shadow":
            # A genuine edit adds the canonical spelling while the native
            # historical spelling remains. Both raw pins share one aggregate
            # recorded canonical import, so a later removal has no pairing.
            mixed._fresh_manual(owner, sorted([old, new]))
            preparation = await owner.finish(owner.start())
            assert preparation.status == "prepared", preparation
            expanded, disk = await _document_and_store(owner)
            assert expanded == disk and expanded["pins"] == [new]
            expanded_row = next(
                r for r in expanded["seeded"] if r["entry_id"] == owner.entry.entry_id
            )
            assert expanded_row["manual"] == _stored_manual(owner)
            assert expanded_row["imported_pins"] == [new]
            before = expanded
            mixed._fresh_manual(owner, [old])
            await first._first_native_status(owner, "held")
        elif change == "add-pin":
            mixed._fresh_manual(owner, sorted([old, extra]))
        elif change == "unrelated-exclusion":
            owner.evidence["custody"]["manual"].append(
                {
                    "path": owner.home,
                    "entity_id": extra,
                    "pinned": False,
                    "excluded": True,
                }
            )
            owner.evidence["custody"]["manual"].sort(key=lambda row: row["entity_id"])
            raw = owner.evidence["custody"]["raw_settings"][
                "dashboard_entity_overrides"
            ]
            raw["value_text"] += "\n-" + extra
            raw["updated_at"] += 1
            _seal_evidence(owner.evidence)
        elif change in {"withdraw-all", "partial-removal"}:
            mixed._fresh_manual(owner, [] if change == "withdraw-all" else [extra])
            if change == "withdraw-all":
                await first._first_native_status(owner, "held")
        else:
            assert owner.evidence["custody"] == original_custody

        scanned_evidence = deepcopy(owner.evidence)
        owner = await _reconnect(owner, hass_ws_client, hass_read_only_access_token)
        if change == "denied-canonical":
            hass_read_only_user.mock_policy(
                {
                    "entities": {
                        "entity_ids": {
                            "light.first": True,
                            "light.second": True,
                            old: True,
                            extra: True,
                            new: False,
                        }
                    }
                }
            )
        offers = await live._select_filtered_owner(
            owner, target, before, refresh_owner=False
        )
        current, disk = await _document_and_store(owner)
        assert current == disk and owner.evidence == scanned_evidence
        if change in {"denied-canonical", "aggregate-shadow"}:
            assert offers == [] and current == before
            await target.panel.client.close()
            await owner.panel.client.close()
            await hass.async_block_till_done()
            replacement = await _replacement(hass, owner.service)
            assert await replacement.async_get_document("lovelace") == {
                **before,
                "analysis_available": False,
            }
            return

        assert all(old not in offer["entity_ids"] for offer in offers)
        assert old not in current["pins"]
        manual_entries = deepcopy(current["manual_entries"])
        owner_row = deepcopy(
            next(r for r in current["seeded"] if r["entry_id"] == owner.entry.entry_id)
        )
        assert owner_row["manual"] == _stored_manual(owner)
        if change == "partial-removal":
            assert owner_row["manual"] == [
                {"entity_id": extra, "pinned": True, "excluded": False}
            ]
            assert owner_row["imported_pins"] == sorted([new, extra])
            assert owner_row["pin_ownership_unresolved"] is True
            assert "pin_ownership_version" not in owner_row
        if change == "legacy-scan":
            # An ordinary filtered retry conserves the recorded baseline, but
            # metadata alone cannot resolve this owner's missing pin lineage.
            filtered = ["light.first", "light.second", new]
            # Existing additions debounce may defer runtime publication. The
            # genuine preparation must still return the exact usable plan.
            assert offers in (
                [],
                [{"entity_ids": filtered, "hash": filter_hash(filtered)}],
            )
            preparation = await owner.finish(owner.start())
            assert preparation.status == "prepared", preparation
            assert preparation.plan is not None
            assert preparation.plan.entity_ids == tuple(filtered)
            assert preparation.plan.filter_hash == filter_hash(filtered)
            assert await _document_and_store(owner) == (current, current)
            assert owner.evidence == scanned_evidence
            assert current["pins"] == [new]
            assert current["effective"] == filtered
            assert owner_row["imported_pins"] == []
            assert "pin_ownership_version" not in owner_row
            assert owner_row["pin_ownership_unresolved"] is True
            assert owner_row["manual"] == original_manual
        await first._first_native_status(target, "held")
        _withdraw(target)
        offers = await rework._selected_offers(target)
        async with asyncio.timeout(5):
            closed = await owner.panel.client.receive_json()
        assert closed["event"] == {"kind": "session_closed", "reason": "entry_unloaded"}
        after, disk = await _document_and_store(target)
        assert after == disk and after["manual_entries"] == manual_entries
        assert (
            next(r for r in after["seeded"] if r["entry_id"] == owner.entry.entry_id)
            == owner_row
        )
        if change in {"legacy-scan", "partial-removal"}:
            # The owner is now detached. Its earlier filtered retry did not
            # establish which retained baseline pins remain current intent.
            # First delivery must hold without changing its confirmed Store.
            assert offers == [] and after == current
            await target.panel.client.close()
            await hass.async_block_till_done()
            replacement = await _replacement(hass, target.service)
            assert await replacement.async_get_document("lovelace") == {
                **after,
                "analysis_available": False,
            }
            return
        expected = ["light.first"]
        if change not in {"withdraw-all", "central-automatic", "central-excluded"}:
            expected.append(new)
        if change in {"add-pin", "partial-removal"}:
            expected.append(extra)
        expected.sort()
        assert len(offers) == 1
        assert (offers[0]["entity_ids"], offers[0]["hash"], after["pins"]) == (
            expected,
            filter_hash(expected),
            [entity_id for entity_id in expected if entity_id != "light.first"],
        )
        assert old not in after["pins"]
        await target.panel.client.close()
        await hass.async_block_till_done()
        replacement = await _replacement(hass, target.service)
        assert await replacement.async_get_document("lovelace") == {
            **after,
            "analysis_available": False,
        }
    finally:
        await owner.panel.client.close()
        await other.panel.client.close()
