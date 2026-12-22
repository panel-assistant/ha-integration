"""Retained aliases prove legacy shared pins, but reused spellings do not."""

import asyncio
from copy import deepcopy
from typing import Any

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import instance_id
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.entity_filter_runtime import (
    async_select_filter_runtime,
)
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.runtime import async_get_filter_runtime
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
from tests.test_entity_filter_handover_delivery import _quiet
from tests.test_entity_filter_seed import _other_peer, _replacement
from tests.test_entity_filter_shadow_transport import ShadowPeer
from tests.test_management import HEALTH_LINE, MANAGED, STATUS_BODY, Panel
from tests.test_transport import DID, HELLO, OTHER_DID, WsClientFactory, _send

entry = first.entry
forced_socket_cleanup = first.forced_socket_cleanup
hass_storage = first.hass_storage
peer = first.peer
runtime_owner = first.runtime_owner
transport_entry = first.transport_entry
first_set_peer = first.first_set_peer

pytestmark = pytest.mark.parametrize("runtime_owner", [False], indirect=True)


async def _select_filtered_owner(
    target: HandoverPeer,
    owner: HandoverPeer,
    before: dict[str, Any],
    *,
    refresh_owner: bool = True,
    owner_runtime: bool | None = None,
) -> list[dict[str, Any]]:
    """Refresh A through its actual filtered receipt while selecting only B."""
    first_read = len(owner.requests)
    async_select_filter_runtime(
        target.hass, entry_ids=frozenset({target.entry.entry_id})
    )
    settling = asyncio.create_task(target.hass.async_block_till_done())
    target.native.calls.append(settling)
    waiting = {asyncio.create_task(p.panel.manage()): p for p in (target, owner)}
    offers: list[dict[str, Any]] = []
    owner_read = False
    try:
        async with asyncio.timeout(8):
            while not settling.done():
                ready, _ = await asyncio.wait(
                    (settling, *waiting), return_when=asyncio.FIRST_COMPLETED
                )
                for request in ready - {settling}:
                    current = waiting.pop(request)
                    event = request.result()
                    if event["op"] == "snapshot":
                        result = {
                            "health": HEALTH_LINE.replace(
                                DID, str(current.entry.unique_id)
                            ),
                            "status": STATUS_BODY,
                        }
                    elif event["op"] == "entity_filter.apply":
                        assert current is target, (
                            "Owner refresh must never apply A's plan"
                        )
                        offers.append(event["args"])
                        result = {"pending": False}
                    else:
                        current.requests.append(event)
                        if current is owner and not owner_read:
                            assert refresh_owner, "Recorded peer needs no owner refresh"
                            document, disk = await _document_and_store(owner)
                            assert document == disk == before
                            owner_read = True
                        result = (
                            first._first_set_receipt(current)
                            if current is target
                            and event["op"] == "dashboard.entities.evidence"
                            and event["args"] == {"first_set": True}
                            else current.result(event)
                        )
                    if owner_runtime is not None and event["op"] == "config.values":
                        result["settings"].update(
                            dashboard_entity_auto_static=True,
                            dashboard_entity_auto_runtime=current is owner
                            and owner_runtime,
                        )
                    await current.answer(event, result)
                    waiting[asyncio.create_task(current.panel.manage())] = current
            await settling
    finally:
        for request in waiting:
            request.cancel()
        await asyncio.gather(*waiting, return_exceptions=True)
    assert owner_read == refresh_owner
    evidence_reads = [
        row
        for row in owner.requests[first_read:]
        if row["op"] == "dashboard.entities.evidence"
    ]
    assert len(evidence_reads) >= 2 if refresh_owner else not evidence_reads
    assert all(row["args"] == {"custody": True} for row in evidence_reads)
    return offers


@pytest.mark.parametrize(
    "history",
    [
        "live",
        "expired",
        "mixed",
        "pruned-after-load",
        "same-filtered-custody",
        "runtime-off-peer-withdrawal",
        "runtime-on-peer-withdrawal",
        "recorded-filtered-custody",
        "recorded-owner-reconnect",
        "recorded-owner-denied-canonical",
    ],
)
async def test_live_legacy_alias_and_expired_native_custody(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    history: str,
) -> None:
    owner_runtime = {
        "runtime-off-peer-withdrawal": False,
        "runtime-on-peer-withdrawal": True,
    }.get(history)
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
            "sensor",
            "seed",
            "live-alias-original",
            suggested_object_id="live_alias_old",
        ).entity_id
        new = "sensor.live_alias_renamed"
        extra = "sensor.live_alias_unbound"
        hass.states.async_set(old, "on")
        if history == "mixed":
            hass.states.async_set(extra, "on")
        await _settle(hass)
        # Both historical custody hashes come from full authenticated filtered
        # management, not a substituted first-set digest or a supplied hash.
        for current in (target, owner):
            await current.service.async_set_panel_scope(
                current.entry.entry_id, current.home, hass_read_only_user.id
            )
            await _settle(hass)
            session = async_get_sessions(hass).get(current.entry.entry_id)
            assert session is not None
            session.capabilities |= {"entity_filter"}  # Fixture-only native grant.
            mixed._fresh_manual(
                current,
                [old, extra] if current is owner and history == "mixed" else [old],
            )
            await current.report_applied()
            preparation = await current.finish(current.start())
            assert preparation.status == "prepared", preparation
            document, disk = await _document_and_store(current)
            assert document == disk
            row = next(
                r for r in document["seeded"] if r["entry_id"] == current.entry.entry_id
            )
            assert row["custody_hash"] == current.evidence["custody_cohort"]["sha256"]
        original_custody = deepcopy(owner.evidence)
        registry.async_update_entity(old, new_entity_id=new)
        hass.states.async_remove(old)
        hass.states.async_set(new, "on")
        await _settle(hass)

        async def reuse() -> None:
            reused = registry.async_get_or_create(
                "sensor",
                "seed",
                "live-alias-distinct-reuse",
                suggested_object_id=old[7:],
            )
            assert reused.entity_id == old
            hass.states.async_set(old, "different entity")
            await _settle(hass)

        expired = history in {
            "expired",
            "same-filtered-custody",
            "runtime-off-peer-withdrawal",
            "runtime-on-peer-withdrawal",
            "recorded-filtered-custody",
            "recorded-owner-reconnect",
            "recorded-owner-denied-canonical",
        }
        if expired:
            await reuse()
        legacy, disk = await _document_and_store(target)
        assert legacy == disk
        owner_row = next(
            r for r in legacy["seeded"] if r["entry_id"] == owner.entry.entry_id
        )
        recorded = history in {
            "recorded-filtered-custody",
            "recorded-owner-reconnect",
            "recorded-owner-denied-canonical",
        }
        if recorded:
            assert owner_row["pin_ownership_version"] == 1
            assert owner_row["imported_pins"] == [new]
        else:
            owner_row.pop("pin_ownership_version")
            owner_row["imported_pins"] = []
        original_manual = deepcopy(owner_row["manual"])
        assert owner_row["custody_hash"] == original_custody["custody_cohort"]["sha256"]
        assert legacy["renames"].get(old) == (None if expired else new)
        if history == "pruned-after-load":
            # Load the retained proof while stopped, then reuse OLD before the
            # first refresh can validate it. The prior alias must be pruned.
            target.service.async_stop()
            await hass.async_block_till_done()
            await Store(hass, 1, documents.storage_key("lovelace")).async_save(legacy)
            replacement = await _replacement(hass, target.service)
            for current in (owner, target):
                current.service = current.native.service = replacement
            await reuse()
            await replacement.async_start()
            for current in (owner, target):
                await replacement.async_set_panel_scope(
                    current.entry.entry_id, current.home, hass_read_only_user.id
                )
            await replacement.async_refresh()
        else:
            await _load_legacy(owner, target, legacy, hass_read_only_user)
        before, disk = await _document_and_store(target)
        assert before == disk
        assert owner.evidence == original_custody
        reconnect = history in {
            "recorded-owner-reconnect",
            "recorded-owner-denied-canonical",
        }
        if reconnect:
            original_session = async_get_sessions(hass).get(owner.entry.entry_id)
            client = await hass_ws_client(hass, hass_read_only_access_token)
            hello = await _send(
                client, {**HELLO, "did": OTHER_DID, "capabilities": MANAGED}
            )
            assert hello["success"], hello
            replacement_owner = HandoverPeer(
                ShadowPeer(Panel(client, hello), owner.entry, owner.service),
                await instance_id.async_get(hass),
            )
            for name in (
                "evidence",
                "status",
                "applied",
                "subscribed",
                "home",
                "page_size",
            ):
                setattr(replacement_owner, name, deepcopy(getattr(owner, name)))
            owner = replacement_owner
            session = async_get_sessions(hass).get(owner.entry.entry_id)
            assert session is not None and session is not original_session
            session.capabilities |= {"entity_filter"}  # Fixture-only native grant.
            await owner.report_applied()
            if history == "recorded-owner-denied-canonical":
                hass_read_only_user.mock_policy(
                    {
                        "entities": {
                            "entity_ids": {
                                "light.first": True,
                                "light.second": True,
                                old: True,
                                new: False,
                            }
                        }
                    }
                )
            offers = await _select_filtered_owner(
                owner, target, before, refresh_owner=False
            )
            current, disk = await _document_and_store(owner)
            assert current == disk
            if history == "recorded-owner-denied-canonical":
                assert offers == [] and current == before
                assert owner.evidence == original_custody
                await target.panel.client.close()
                await owner.panel.client.close()
                await hass.async_block_till_done()
                replacement = await _replacement(hass, target.service)
                assert await replacement.async_get_document("lovelace") == {
                    **current,
                    "analysis_available": False,
                }
                return
            assert all(old not in offer["entity_ids"] for offer in offers)
            assert current["pins"] == [new]
            assert next(
                row
                for row in current["seeded"]
                if row["entry_id"] == owner.entry.entry_id
            )["imported_pins"] == [new]
            assert owner.evidence == original_custody
            before = current
        await first._first_native_status(target, "held")
        _withdraw(target)
        if owner_runtime is not None:
            _withdraw(owner)
            target.status["learning"].update(auto_static=True, auto_runtime=False)
            owner.status["learning"].update(
                auto_static=True, auto_runtime=owner_runtime
            )
            offers = await _select_filtered_owner(
                target, owner, before, owner_runtime=owner_runtime
            )
        elif history == "same-filtered-custody":
            offers = await _select_filtered_owner(target, owner, before)
        elif recorded:
            offers = await rework._selected_offers(target)
            if reconnect:
                # Switching the selected runtime from A to B explicitly
                # detaches A and closes its accepted management session.
                async with asyncio.timeout(5):
                    closed = await owner.panel.client.receive_json()
                assert closed["event"] == {
                    "kind": "session_closed",
                    "reason": "entry_unloaded",
                }, closed
                assert async_get_sessions(hass).get(owner.entry.entry_id) is None
            else:
                await _quiet(owner.panel.client)
        else:
            await other.panel.client.close()
            await hass.async_block_till_done()
            offers = await rework._selected_offers(target)
        after, disk = await _document_and_store(target)
        assert after == disk
        if owner_runtime is not None:
            (offer,) = offers
            assert offer["entity_ids"] == ["light.first"]
            assert offer["hash"] == filter_hash(["light.first"])
            assert offer["legacy_add_policy"] == {
                "auto_static": True,
                "auto_runtime": False,
            }
            refreshed = next(
                row
                for row in after["seeded"]
                if row["entry_id"] == owner.entry.entry_id
            )
            assert refreshed["manual"] == []
            assert refreshed["pin_ownership_version"] == 1
            assert refreshed["add_policy"]["auto_runtime"] is owner_runtime
            assert owner.applied["authority"] == "panel"
            return
        assert owner.evidence == original_custody
        if history == "live" or recorded:
            assert len(offers) == 1, (
                "A retained genuine shared pin needs its first static offer"
            )
            (offer,) = offers
            assert (offer["entity_ids"], offer["hash"], after["pins"]) == (
                ["light.first", new],
                filter_hash(["light.first", new]),
                [new],
            ), {
                "historical_custody": original_custody["custody_cohort"],
                "before_owner": next(
                    r for r in before["seeded"] if r["entry_id"] == owner.entry.entry_id
                ),
                "after_owner": next(
                    r for r in after["seeded"] if r["entry_id"] == owner.entry.entry_id
                ),
                "applied": owner.applied,
            }
            assert old not in after["pins"]
            if recorded:
                assert next(
                    r for r in after["seeded"] if r["entry_id"] == owner.entry.entry_id
                ) == next(
                    r for r in before["seeded"] if r["entry_id"] == owner.entry.entry_id
                )
        elif history == "same-filtered-custody":
            assert offers == []
            previous_owner = next(
                row
                for row in before["seeded"]
                if row["entry_id"] == owner.entry.entry_id
            )
            refreshed_owner = next(
                row
                for row in after["seeded"]
                if row["entry_id"] == owner.entry.entry_id
            )
            assert previous_owner["imported_pins"] == []
            assert "pin_ownership_version" not in previous_owner
            assert "pin_ownership_unresolved" not in previous_owner
            assert refreshed_owner == {
                **previous_owner,
                "at": refreshed_owner["at"],
                "pin_ownership_unresolved": True,
            }
            assert refreshed_owner["at"] >= previous_owner["at"]
            assert after == {
                **before,
                "edit_revision": before["edit_revision"] + 1,
                "seeded": [
                    refreshed_owner if row["entry_id"] == owner.entry.entry_id else row
                    for row in before["seeded"]
                ],
            }
            # A confirmed peer migration may survive the target's refusal.
            # A genuine repeat reads both peers but must not repeat that write.
            runtime = async_get_filter_runtime(hass)
            assert runtime is not None
            runtime.changed(target.entry.entry_id)
            repeated_offers = await _select_filtered_owner(target, owner, after)
            assert repeated_offers == []
            assert await _document_and_store(target) == (after, after)
            assert owner.evidence == original_custody
        else:
            assert offers == [] and after == before
        assert (
            next(r for r in after["seeded"] if r["entry_id"] == owner.entry.entry_id)[
                "manual"
            ]
            == original_manual
        )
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
