"""An ordinary filtered reconnect retains the existing owner of a legacy pin."""

import asyncio
from copy import deepcopy
from typing import Any

import pytest
from homeassistant.helpers import instance_id

from custom_components.panel_assistant.entity_filter_handover import (
    async_apply_prepared_handover,
)
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests import test_entity_filter_first_set as first_set
from tests.test_entity_filter_documents import _settle
from tests.test_entity_filter_first_set_empty_owner import _load_legacy
from tests.test_entity_filter_first_set_mixed_owner import _fresh_manual
from tests.test_entity_filter_first_set_rescan_owner import _reconnect
from tests.test_entity_filter_first_set_rework import _prepare_first_intent
from tests.test_entity_filter_handover import HandoverPeer, _document_and_store
from tests.test_entity_filter_handover import entry as entry
from tests.test_entity_filter_handover import handover_peer as handover_peer
from tests.test_entity_filter_handover import hass_storage as hass_storage
from tests.test_entity_filter_handover import peer as peer
from tests.test_entity_filter_seed import _edit, _other_peer, _replacement
from tests.test_transport import WsClientFactory

_PIN = "sensor.manual_orphan"
_EXPECTED = ("light.first", "light.second", _PIN)


def _row(document: dict[str, Any], peer: HandoverPeer) -> dict[str, Any]:
    return next(r for r in document["seeded"] if r["entry_id"] == peer.entry.entry_id)


@pytest.mark.parametrize("owner", ["other-panel", "central"])
async def test_filtered_legacy_retry_keeps_the_existing_pin_owner(
    handover_peer: HandoverPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    owner: str,
) -> None:
    first = handover_peer
    hass = first.hass
    other = await _other_peer(
        hass,
        first.native,
        hass_read_only_user,
        hass_ws_client,
        hass_read_only_access_token,
    )
    second = HandoverPeer(other, await instance_id.async_get(hass))
    retry = None
    try:
        await first.service.async_set_panel_scope(
            second.entry.entry_id, second.home, hass_read_only_user.id
        )
        hass.states.async_set(_PIN, "on")
        await _settle(hass)
        if owner == "other-panel":
            first_plan = await first.finish(first.start())
            assert first_plan.status == "prepared", first_plan
        else:
            await _edit(first.service, _PIN, "pinned")

        session = async_get_sessions(hass).get(second.entry.entry_id)
        assert session is not None
        session.capabilities |= {"entity_filter"}  # Fixture-only native grant.
        await second.report_applied()
        second_plan = await second.finish(second.start())
        assert second_plan.status == "prepared", second_plan
        document, disk = await _document_and_store(second)
        assert document == disk and document["pins"] == [_PIN]
        assert not document.get("renames")
        if owner == "other-panel":
            assert _row(document, first)["imported_pins"] == [_PIN]
        else:
            assert _PIN in document["manual_entries"]
        assert _row(document, second)["manual"] == [
            {"entity_id": _PIN, "pinned": True, "excluded": False}
        ]

        # Old Stores only recorded the first import of a shared pin.
        for row in document["seeded"]:
            row.pop("pin_ownership_version", None)
        _row(document, second)["imported_pins"] = []
        await _load_legacy(first, second, document, hass_read_only_user)
        before, disk = await _document_and_store(second)
        assert before == disk and _row(before, second)["imported_pins"] == []
        raw = deepcopy(second.evidence)
        retry = await _reconnect(second, hass_ws_client, hass_read_only_access_token)
        assert retry.evidence == raw and retry.applied == second.applied
        retried = await retry.finish(retry.start())

        current, disk = await _document_and_store(retry)
        assert current == disk
        for field in ("effective", "pins", "observed", "manual_entries"):
            assert current[field] == before[field]
        assert _row(current, retry)["manual"] == _row(before, retry)["manual"]
        assert _row(current, retry)["imported_pins"] == []
        assert "pin_ownership_version" not in _row(current, retry)
        if owner == "other-panel":
            assert _row(current, first) == _row(before, first)
        assert retried.status == "prepared" and retried.plan is not None, retried
        assert retried.plan.entity_ids == _EXPECTED
        repeated = await retry.finish(retry.start())
        assert repeated.status == "prepared" and repeated.plan == retried.plan
        assert await _document_and_store(retry) == (current, current)

        applying = asyncio.create_task(async_apply_prepared_handover(retried))
        retry.native.calls.append(applying)
        async with asyncio.timeout(5):
            event = await retry.panel.manage()
            assert event["op"] == "entity_filter.apply"
            assert event["args"] == {
                "hash": filter_hash(_EXPECTED),
                "entity_ids": list(_EXPECTED),
            }
            await retry.answer(event, {"pending": True})
            assert (await applying).status == "applied"

        await retry.panel.client.close()
        replacement = await _replacement(hass, retry.service)
        assert await replacement.async_get_document("lovelace") == {
            **current,
            "analysis_available": False,
        }
        if owner == "other-panel":
            # A later held withdrawal still needs the other panel's current
            # custody. The earlier filtered retry did not resolve that claim.
            first.service = first.native.service = replacement
            await replacement.async_start()
            await replacement.async_set_panel_scope(
                first.entry.entry_id, first.home, hass_read_only_user.id
            )
            await replacement.async_refresh()
            assert async_get_sessions(hass).get(second.entry.entry_id) is None
            before_withdrawal, disk = await _document_and_store(first)
            assert before_withdrawal == disk
            await first_set._first_native_status(first, "held")
            _fresh_manual(first, [])
            refused = await _prepare_first_intent(first)
            assert refused.status == "unavailable" and refused.plan is None
            assert await _document_and_store(first) == (
                before_withdrawal,
                before_withdrawal,
            )
    finally:
        if retry is not None:
            await retry.panel.client.close()
        await second.panel.client.close()
