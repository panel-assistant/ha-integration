"""Replay a surviving legacy shared pin through the first-set caller."""

import asyncio
from copy import deepcopy
from typing import Any

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import instance_id

from custom_components.panel_assistant.entity_filter_documents import SeedManualIntent
from custom_components.panel_assistant.entity_filter_runtime import (
    async_select_filter_runtime,
)
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests import test_entity_filter_first_set as first
from tests import test_entity_filter_first_set_rework as rework
from tests.test_entity_filter_documents import _settle
from tests.test_entity_filter_first_set_empty_owner import _load_legacy, _withdraw
from tests.test_entity_filter_handover import (
    HandoverPeer,
    _document_and_store,
    _seal_evidence,
)
from tests.test_entity_filter_handover_delivery import _quiet
from tests.test_entity_filter_seed import _other_peer, _panel, _replacement, _seed
from tests.test_management import HEALTH_LINE, STATUS_BODY
from tests.test_transport import WsClientFactory

entry = first.entry
forced_socket_cleanup = first.forced_socket_cleanup
hass_storage = first.hass_storage
peer = first.peer
runtime_owner = first.runtime_owner
transport_entry = first.transport_entry
first_set_peer = first.first_set_peer

pytestmark = pytest.mark.parametrize("runtime_owner", [False], indirect=True)


def _fresh_manual(peer: HandoverPeer, ids: list[str]) -> None:
    custody = peer.evidence["custody"]
    custody["manual"] = [
        {"path": peer.home, "entity_id": entity_id, "pinned": True, "excluded": False}
        for entity_id in ids
    ]
    raw = custody["raw_settings"]["dashboard_entity_overrides"]
    raw["value_text"] = "\n".join("+" + entity_id for entity_id in ids)
    raw["updated_at"] += 1
    _seal_evidence(peer.evidence)


async def _select_with_owner(
    target: HandoverPeer, owner: HandoverPeer, before: dict[str, Any]
) -> list[dict[str, Any]]:
    """Serve two actual authenticated native sockets while only B is selected."""
    async_select_filter_runtime(
        target.hass, entry_ids=frozenset({target.entry.entry_id})
    )
    settling = asyncio.create_task(target.hass.async_block_till_done())
    target.native.calls.append(settling)
    peers = (target, owner)
    waiting = {asyncio.create_task(peer.panel.manage()): peer for peer in peers}
    offers = []
    owner_read = False
    try:
        async with asyncio.timeout(8):
            while not settling.done():
                ready, _ = await asyncio.wait(
                    (settling, *waiting), return_when=asyncio.FIRST_COMPLETED
                )
                for request in ready - {settling}:
                    peer = waiting.pop(request)
                    event = request.result()
                    if event["op"] == "snapshot":
                        result = {"health": HEALTH_LINE, "status": STATUS_BODY}
                    elif event["op"] == "entity_filter.apply":
                        assert peer is target, "Refreshing A must not dispatch A's plan"
                        offers.append(event["args"])
                        result = {"pending": False}
                    else:
                        peer.requests.append(event)
                        if peer is owner and not owner_read:
                            current, disk = await _document_and_store(owner)
                            assert current == disk == before
                            owner_read = True
                        result = (
                            first._first_set_receipt(peer)
                            if event["op"] == "dashboard.entities.evidence"
                            and event["args"] == {"first_set": True}
                            else peer.result(event)
                        )
                    await peer.answer(event, result)
                    waiting[asyncio.create_task(peer.panel.manage())] = peer
            await settling
    finally:
        for request in waiting:
            request.cancel()
        await asyncio.gather(*waiting, return_exceptions=True)
    assert owner_read
    assert [row["op"] for row in owner.requests].count("config.values") == 3
    assert [row["op"] for row in owner.requests].count(
        "dashboard.entities.evidence"
    ) == 3
    assert all(
        row.get("args") == {"first_set": True}
        for row in owner.requests
        if row["op"] == "dashboard.entities.evidence"
    )
    for peer in peers:
        await _quiet(peer.panel.client)
    return offers


@pytest.mark.parametrize("owner_state", ["consistent", "unavailable", "fresh"])
async def test_mixed_legacy_claims_require_fresh_owner_custody(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    owner_state: str,
) -> None:
    legacy_old_spelling = owner_state != "consistent"
    additional_shared_rename = owner_state == "fresh"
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
        registry = er.async_get(hass)
        old_first = registry.async_get_or_create(
            "sensor",
            "seed",
            "original-first",
            suggested_object_id="mixed_old_first",
        ).entity_id
        old_second = registry.async_get_or_create(
            "sensor",
            "seed",
            "original-second",
            suggested_object_id="mixed_old_second",
        ).entity_id
        new_first = "sensor.mixed_first_renamed"
        new_second = "sensor.mixed_second_renamed"
        old_extra: tuple[str, ...] = ()
        new_extra: tuple[str, ...] = ()
        if additional_shared_rename:
            old_extra = (
                registry.async_get_or_create(
                    "sensor",
                    "seed",
                    "original-third",
                    suggested_object_id="mixed_old_third",
                ).entity_id,
            )
            new_extra = ("sensor.mixed_third_renamed",)
        for entity_id in (old_first, old_second, *old_extra):
            hass.states.async_set(entity_id, "on")
        await _settle(hass)

        await _seed(
            hass,
            second.native,
            _panel(
                hass,
                second.native,
                stream="filtered",
                subscribed=(),
                manual=tuple(
                    SeedManualIntent(entity_id, True, False)
                    for entity_id in (old_second, *old_extra)
                ),
            ),
        )
        await _seed(
            hass,
            other,
            _panel(
                hass,
                other,
                stream="filtered",
                subscribed=(),
                manual=tuple(
                    SeedManualIntent(entity_id, True, False)
                    for entity_id in (old_first, old_second, *old_extra)
                ),
            ),
        )

        registry.async_update_entity(old_first, new_entity_id=new_first)
        hass.states.async_remove(old_first)
        hass.states.async_set(new_first, "on")
        await _settle(hass)
        reused = registry.async_get_or_create(
            "sensor",
            "seed",
            "distinct-reuse-first",
            suggested_object_id="mixed_old_first",
        )
        assert reused.entity_id == old_first
        hass.states.async_set(old_first, "different entity")
        await _settle(hass)

        legacy, disk = await _document_and_store(first_peer)
        assert legacy == disk and legacy["pins"] == sorted(
            [new_first, old_second, *old_extra]
        )
        assert old_first not in legacy["renames"]
        first_row = next(
            row for row in legacy["seeded"] if row["entry_id"] == other.entry.entry_id
        )
        second_row = next(
            row for row in legacy["seeded"] if row["entry_id"] == second.entry.entry_id
        )
        assert second_row["imported_pins"] == sorted([old_second, *old_extra])
        first_row.pop("pin_ownership_version")
        second_row.pop("pin_ownership_version")
        first_row["imported_pins"] = (
            sorted([new_first, old_second])
            if owner_state == "consistent"
            else [new_first]
        )
        if not legacy_old_spelling:
            first_manual = next(
                row for row in first_row["manual"] if row["entity_id"] == old_first
            )
            first_manual["entity_id"] = new_first
        original_manual = deepcopy(first_row["manual"])
        await _load_legacy(first_peer, second, legacy, hass_read_only_user)

        current_shared = {old_second, *old_extra}
        for old, new in (
            (old_second, new_second),
            *zip(old_extra, new_extra, strict=True),
        ):
            registry.async_update_entity(old, new_entity_id=new)
            hass.states.async_remove(old)
            hass.states.async_set(new, "on")
            await _settle(hass)
            current_shared.remove(old)
            current_shared.add(new)
            renamed, disk = await _document_and_store(first_peer)
            assert renamed == disk and renamed["pins"] == sorted(
                [new_first, *current_shared]
            )
            assert renamed["renames"][old] == new

        await first._first_native_status(second, "held")
        _withdraw(second)
        surviving_pins = [new_first, new_second, *new_extra]
        if owner_state == "unavailable":
            await other.panel.client.close()
            await hass.async_block_till_done()
            before, disk = await _document_and_store(second)
            assert before == disk
            assert await rework._selected_offers(second) == []
            after, disk = await _document_and_store(second)
            assert after == disk == before
            assert (
                next(
                    row
                    for row in after["seeded"]
                    if row["entry_id"] == other.entry.entry_id
                )["manual"]
                == original_manual
            )
            await second.panel.client.close()
            await hass.async_block_till_done()
            replacement = await _replacement(hass, second.service)
            assert await replacement.async_get_document("lovelace") == {
                **after,
                "analysis_available": False,
            }
            return
        if owner_state == "fresh":
            session = async_get_sessions(hass).get(first_peer.entry.entry_id)
            assert session is not None
            session.capabilities |= {"entity_filter"}  # Fixture-only native grant.
            await first._first_native_status(first_peer, "held")
            _fresh_manual(first_peer, surviving_pins)
            before, disk = await _document_and_store(second)
            assert before == disk
            offers = await _select_with_owner(second, first_peer, before)
        else:
            offers = await rework._selected_offers(second)
        (offer,) = offers
        expected = ["light.first", *surviving_pins]
        after, disk = await _document_and_store(second)
        assert after == disk
        assert (offer["entity_ids"], offer["hash"], after["pins"]) == (
            expected,
            filter_hash(expected),
            surviving_pins,
        )
        settled_first = next(
            row for row in after["seeded"] if row["entry_id"] == other.entry.entry_id
        )
        assert settled_first["manual"] == (
            [
                {name: item[name] for name in ("entity_id", "pinned", "excluded")}
                for item in first_peer.evidence["custody"]["manual"]
            ]
            if owner_state == "fresh"
            else original_manual
        )
        assert settled_first["imported_pins"] == surviving_pins
        assert old_first not in after["pins"]
        assert old_first not in settled_first["imported_pins"]
        settled_second = next(
            row for row in after["seeded"] if row["entry_id"] == second.entry.entry_id
        )
        assert settled_second["manual"] == []
        assert settled_second["imported_pins"] == []
        await second.panel.client.close()
        await hass.async_block_till_done()
        replacement = await _replacement(hass, second.service)
        assert await replacement.async_get_document("lovelace") == {
            **after,
            "analysis_available": False,
        }
    finally:
        await other.panel.client.close()
