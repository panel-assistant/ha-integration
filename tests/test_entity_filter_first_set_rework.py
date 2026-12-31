"""First offers and changed native custody through the selected entry runtime."""

import asyncio
from typing import Any

import pytest
from homeassistant.helpers import instance_id
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_seed_schema
from custom_components.panel_assistant.entity_filter_handover import (
    PanelHandoverPreparation,
)
from custom_components.panel_assistant.entity_filter_runtime import (
    async_select_filter_runtime,
)
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests import test_entity_filter_first_set as first
from tests.test_entity_filter_documents import _save, _settle
from tests.test_entity_filter_handover import (
    HandoverPeer,
    _document_and_store,
    _seal_evidence,
    _unicode_config,
)
from tests.test_entity_filter_handover_delivery import _quiet
from tests.test_entity_filter_seed import (
    _edit,
    _other_peer,
    _panel,
    _replacement,
    _seed,
)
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


async def _prepare_first_intent(peer: HandoverPeer) -> PanelHandoverPreparation:
    """Observe a native first-set intent without consuming a publication slot."""

    async def respond(event: dict[str, Any], result: dict[str, Any]) -> None:
        if event["op"] == "dashboard.entities.evidence":
            assert event["args"] == {"first_set": True}
            result.clear()
            result.update(first._first_set_receipt(peer))

    return await peer.finish(peer.start(), respond)


async def _selected_offers(
    peer: HandoverPeer, *, refuse_apply: bool = False
) -> list[dict[str, Any]]:
    """Answer the genuine management envelope at the simulated native endpoint."""
    async_select_filter_runtime(peer.hass, entry_ids=frozenset({peer.entry.entry_id}))
    settling = asyncio.create_task(peer.hass.async_block_till_done())
    peer.native.calls.append(settling)
    offers = []
    async with asyncio.timeout(8):
        while not settling.done():
            request = asyncio.create_task(peer.panel.manage())
            try:
                ready, _ = await asyncio.wait(
                    (settling, request), return_when=asyncio.FIRST_COMPLETED
                )
                if request not in ready:
                    break
                event = request.result()
                if event["op"] == "snapshot":
                    result = {"health": HEALTH_LINE, "status": STATUS_BODY}
                elif event["op"] == "entity_filter.apply":
                    offers.append(event["args"])
                    if refuse_apply:
                        response = await peer.panel.answer(
                            event, "refused", code="not_commandable"
                        )
                        assert response["success"], response
                        continue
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
        await settling
    await _quiet(peer.panel.client)
    return offers


async def test_departed_peer_observation_is_retained_but_not_a_static_first_offer(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
) -> None:
    peer = first_set_peer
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
            subscribed=("light.first", "light.second", "sensor.manual_orphan"),
        ),
    )
    await other.panel.client.close()
    await peer.hass.async_block_till_done()
    assert async_get_sessions(peer.hass).get(other.entry.entry_id) is None
    before, stored = await _document_and_store(peer)
    assert before == stored
    assert set(before["observed"]) == {
        "light.first",
        "light.second",
        "sensor.manual_orphan",
    }
    await first._first_native_status(peer, "held")

    assert await _selected_offers(peer) == [first._expected_offer(peer)]

    after, stored = await _document_and_store(peer)
    assert after == stored
    assert after["observed"] == before["observed"]
    assert after["pins"] == ["sensor.manual_orphan"]


@pytest.mark.parametrize(
    "retained_owner",
    ["none", "central_pin", "central_automatic", "central_excluded", "other_pin"],
)
async def test_first_offer_retry_reconciles_current_import_owner(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    retained_owner: str,
) -> None:
    peer = first_set_peer
    other = None
    if retained_owner.startswith("central_"):
        # A new central decision must refer to an existing HA entity.
        peer.hass.states.async_set("sensor.manual_orphan", "on")
        await _settle(peer.hass)
    if retained_owner == "other_pin":
        other = await _other_peer(
            peer.hass,
            peer.native,
            hass_read_only_user,
            hass_ws_client,
            hass_read_only_access_token,
        )
    try:
        await first._first_native_status(peer, "held")
        original = first._expected_offer(peer)
        assert await _selected_offers(peer, refuse_apply=True) == [original]
        seeded, stored = await _document_and_store(peer)
        assert seeded == stored
        assert seeded["pins"] == ["sensor.manual_orphan"]

        # The native owner removes its pin after rejecting the first CAS. This
        # new receipt must not inherit that pin solely from its earlier seed.
        peer.evidence["custody"]["manual"] = []
        peer.evidence["custody"]["raw_settings"]["dashboard_entity_overrides"][
            "value_text"
        ] = ""
        _seal_evidence(peer.evidence)
        if retained_owner.startswith("central_"):
            mode = {
                "central_pin": "pinned",
                "central_automatic": "automatic",
                "central_excluded": "excluded",
            }[retained_owner]
            if retained_owner == "central_pin":
                # Repeating the existing imported mode is a no-op. Make an
                # actual central decision rather than assuming a click owns it.
                await _edit(peer.service, "sensor.manual_orphan", "automatic")
            await _edit(peer.service, "sensor.manual_orphan", mode)
        elif other is not None:
            await _seed(
                peer.hass,
                other,
                _panel(
                    peer.hass,
                    other,
                    subscribed=(),
                    manual=(
                        documents.SeedManualIntent("sensor.manual_orphan", True, False),
                    ),
                ),
            )
        before, _ = await _document_and_store(peer)
        if retained_owner == "none":
            # Native-only custody changes wake the selected owner by a report;
            # a confirmed central/other seed write already publishes its wake.
            await peer.report_applied()
        offers = await _selected_offers(peer)
        expected = ["light.first"]
        if retained_owner in {"central_pin", "other_pin"}:
            expected.append("sensor.manual_orphan")
        assert len(offers) == 1
        assert offers[0]["entity_ids"] == expected
        assert offers[0]["hash"] == filter_hash(expected)
        assert (
            offers[0]["first_set_target"]["custody_hash"]
            != original["first_set_target"]["custody_hash"]
        )
        after, stored = await _document_and_store(peer)
        assert after == stored
        record = next(
            row for row in after["seeded"] if row["entry_id"] == peer.entry.entry_id
        )
        assert record["manual"] == [] and record["imported_pins"] == []
        if retained_owner.startswith("central_"):
            assert after["manual_entries"] == before["manual_entries"]
        if other is not None:
            assert any(
                row["entry_id"] == other.entry.entry_id and row["manual"][0]["pinned"]
                for row in after["seeded"]
            )
            # The old format recorded imported_pins only for the first peer
            # adding this ID; the second owner's manual claim was still real.
            # After the first owner withdraws, the second must own its eventual
            # withdrawal too, without leaving the old shared import orphaned.
            await peer.panel.client.close()
            await peer.hass.async_block_till_done()
            await _seed(
                peer.hass,
                other,
                _panel(
                    peer.hass,
                    other,
                    subscribed=(),
                    stream="held",
                    custody_hash="b" * 64,
                    manual=(),
                ),
            )
            final, stored = await _document_and_store(peer)
            assert final == stored
            assert "sensor.manual_orphan" not in final["pins"]
            assert all(
                "sensor.manual_orphan" not in row["imported_pins"]
                for row in final["seeded"]
            )
    finally:
        if other is not None:
            await other.panel.client.close()


async def test_filtered_handover_keeps_historical_observations(
    first_set_peer: HandoverPeer,
    runtime_owner: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
) -> None:
    peer = first_set_peer
    hass_read_only_user.mock_policy({"entities": True})
    await _save(peer.hass, _unicode_config())
    await _settle(peer.hass)
    peer.hass.states.async_set("sensor.history_only", "on")
    other = await _other_peer(
        peer.hass,
        peer.native,
        hass_read_only_user,
        hass_ws_client,
        hass_read_only_access_token,
    )
    await _seed(
        peer.hass, other, _panel(peer.hass, other, subscribed=("sensor.history_only",))
    )
    await other.panel.client.close()
    await peer.hass.async_block_till_done()
    await peer.report_applied()
    assert await _selected_offers(peer) == []
    _, clock = runtime_owner
    clock.advance(20)
    offers = await _selected_offers(peer)
    expected = [
        "light.first",
        "light.second",
        "sensor.history_only",
        "sensor.manual_orphan",
    ]
    assert len(offers) == 1 and offers[0]["entity_ids"] == expected
    assert offers[0]["hash"] == filter_hash(expected)
    assert "first_set_target" not in offers[0]
    after, stored = await _document_and_store(peer)
    assert after == stored
    assert "sensor.history_only" in after["observed"]


async def test_current_import_withdrawal_preserves_unattributed_legacy_pin(
    first_set_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = first_set_peer
    hass_read_only_user.mock_policy({"entities": True})
    peer.hass.states.async_set("sensor.legacy_pin", "on")
    current, _ = await _document_and_store(peer)
    peer.service.async_stop()
    await peer.hass.async_block_till_done()
    # A supported persisted document can contain old pins whose source predates
    # per-entry attribution. A current import must never claim those as its own.
    current["pins"] = ["sensor.legacy_pin"]
    current["effective"] = sorted([*current["static"], "sensor.legacy_pin"])
    assert current["manual_entries"] == {} and current["seeded"] == []
    await Store(peer.hass, 1, documents.storage_key("lovelace")).async_save(current)
    peer.service = await _replacement(peer.hass, peer.service)
    peer.native.service = peer.service
    await peer.service.async_set_panel_scope(
        peer.entry.entry_id, peer.home, hass_read_only_user.id
    )
    await peer.service.async_refresh()
    await first._first_native_status(peer, "held")
    expected = first._expected_offer(peer)
    initial_ids = ["light.first", "sensor.legacy_pin", "sensor.manual_orphan"]
    expected.update(entity_ids=initial_ids, hash=filter_hash(initial_ids))
    assert await _selected_offers(peer, refuse_apply=True) == [expected]

    peer.evidence["custody"]["manual"] = []
    peer.evidence["custody"]["raw_settings"]["dashboard_entity_overrides"][
        "value_text"
    ] = ""
    _seal_evidence(peer.evidence)
    await peer.report_applied()
    offers = await _selected_offers(peer)
    assert len(offers) == 1
    assert offers[0]["entity_ids"] == ["light.first", "sensor.legacy_pin"]
    after, stored = await _document_and_store(peer)
    assert after == stored
    assert after["pins"] == ["sensor.legacy_pin"]


async def test_legacy_shared_pin_requires_observed_owner_edit_before_both_withdraw(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
) -> None:
    from tests import test_entity_filter_first_set_mixed_owner as mixed

    peer = first_set_peer
    hass_read_only_user.mock_policy({"entities": True})
    other = await _other_peer(
        peer.hass,
        peer.native,
        hass_read_only_user,
        hass_ws_client,
        hass_read_only_access_token,
    )
    try:
        manual = (documents.SeedManualIntent("sensor.manual_orphan", True, False),)
        for native in (peer.native, other):
            await _seed(
                peer.hass,
                native,
                _panel(peer.hass, native, subscribed=(), stream="held", manual=manual),
            )
        legacy, stored = await _document_and_store(peer)
        assert legacy == stored
        first_owner = next(
            row for row in legacy["seeded"] if row["entry_id"] == peer.entry.entry_id
        )
        second_owner = next(
            row for row in legacy["seeded"] if row["entry_id"] == other.entry.entry_id
        )
        assert first_owner["imported_pins"] == ["sensor.manual_orphan"]
        assert second_owner["manual"][0]["pinned"] is True
        # Older documents recorded import ownership only for the first peer to
        # add an ID. This is a supported persisted legacy shape, not a change to
        # the running service or a forged native report.
        for row in legacy["seeded"]:
            row.pop("pin_ownership_version", None)
        second_owner["imported_pins"] = []
        legacy["pins"].append("sensor.unattributed")
        legacy["pins"].sort()
        legacy["effective"] = sorted([*legacy["static"], *legacy["pins"]])
        peer.service.async_stop()
        await peer.hass.async_block_till_done()
        await Store(peer.hass, 1, documents.storage_key("lovelace")).async_save(legacy)
        peer.service = await _replacement(peer.hass, peer.service)
        peer.native.service = other.service = peer.service
        for native in (peer.native, other):
            await peer.service.async_set_panel_scope(
                native.entry.entry_id, peer.home, hass_read_only_user.id
            )
        await peer.service.async_refresh()

        before_withdrawal, stored = await _document_and_store(peer)
        assert before_withdrawal == stored
        withdrawal = _panel(
            peer.hass,
            peer.native,
            subscribed=(),
            stream="held",
            custody_hash="c" * 64,
        )
        with pytest.raises(entity_filter_seed_schema.LegacyPinOwnershipError) as held:
            await _seed(peer.hass, peer.native, withdrawal)
        assert held.value.owner_entry_ids == (other.entry.entry_id,)
        after_hold, stored = await _document_and_store(peer)
        assert after_hold == stored == before_withdrawal
        session = async_get_sessions(peer.hass).get(other.entry.entry_id)
        assert session is not None
        session.capabilities |= {"entity_filter"}  # Fixture-only native grant.
        owner = HandoverPeer(other, await instance_id.async_get(peer.hass))
        await first._first_native_status(owner, "held")
        mixed._fresh_manual(owner, ["sensor.manual_orphan"])
        refused = await _prepare_first_intent(owner)
        assert (refused.status, refused.reason) == (
            "unavailable",
            "legacy_pin_ownership",
        )
        assert await _document_and_store(peer) == (before_withdrawal, before_withdrawal)

        # A new receipt for the same raw pin cannot settle legacy attribution.
        # Observe an actual withdrawal and a new pin on the authenticated peer.
        expected = ["light.first", "sensor.manual_orphan", "sensor.unattributed"]
        for pins in ([], ["sensor.manual_orphan"]):
            mixed._fresh_manual(owner, pins)
            prepared = await _prepare_first_intent(owner)
            assert prepared.status == "prepared" and prepared.plan is not None, prepared
            assert (prepared.plan.entity_ids, prepared.plan.filter_hash) == (
                tuple(expected),
                filter_hash(expected),
            )
            settled, stored = await _document_and_store(peer)
            assert settled == stored and settled["pins"] == expected[1:]
            updated_owner = next(
                row
                for row in settled["seeded"]
                if row["entry_id"] == other.entry.entry_id
            )
            assert updated_owner["imported_pins"] == pins
            assert [row["entity_id"] for row in updated_owner["manual"]] == pins

        await _seed(peer.hass, peer.native, withdrawal)
        after_first, stored = await _document_and_store(peer)
        assert after_first == stored
        second_owner = next(
            row
            for row in after_first["seeded"]
            if row["entry_id"] == other.entry.entry_id
        )
        assert second_owner["imported_pins"] == ["sensor.manual_orphan"]
        assert after_first["pins"] == ["sensor.manual_orphan", "sensor.unattributed"]

        await _seed(
            peer.hass,
            other,
            _panel(
                peer.hass, other, subscribed=(), stream="held", custody_hash="d" * 64
            ),
        )
        after_both, stored = await _document_and_store(peer)
        assert after_both == stored
        assert after_both["pins"] == ["sensor.unattributed"]
        assert all(row["imported_pins"] == [] for row in after_both["seeded"])
    finally:
        await other.panel.client.close()
