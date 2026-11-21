"""Withdrawn filtered peer baselines are not live first-set pin ownership."""

from copy import deepcopy
from typing import Any

import pytest
from homeassistant.helpers import instance_id

from custom_components.panel_assistant.entity_filter_runtime import (
    async_get_filter_runtime,
)
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests import test_entity_filter_first_set as first
from tests import test_entity_filter_first_set_mixed_owner as mixed
from tests import test_entity_filter_first_set_rework as rework
from tests import test_entity_filter_first_set_stream_transition as stream
from tests.test_entity_filter_documents import _save, _settle
from tests.test_entity_filter_first_set_empty_owner import _load_legacy
from tests.test_entity_filter_handover import (
    HandoverPeer,
    _document_and_store,
    _unicode_config,
)
from tests.test_entity_filter_seed import _edit, _other_peer, _replacement
from tests.test_transport import WsClientFactory

entry = first.entry
forced_socket_cleanup = first.forced_socket_cleanup
hass_storage = first.hass_storage
peer = first.peer
runtime_owner = first.runtime_owner
transport_entry = first.transport_entry
first_set_peer = first.first_set_peer

pytestmark = pytest.mark.parametrize("runtime_owner", [False], indirect=True)

_OLD = "sensor.peer_withdrawn"
_KEEP = "sensor.peer_unresolved_survivor"
_NEW = "sensor.peer_held_new"


@pytest.mark.parametrize(
    "peer_intent",
    [
        "withdrawn",
        "peer-only-withdrawn",
        "live",
        "central",
        "unresolved-partial",
        "peer-only-unresolved",
    ],
)
async def test_first_set_does_not_count_withdrawn_peer_baseline(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    peer_intent: str,
) -> None:
    target = first_set_peer
    hass = target.hass
    unresolved = peer_intent in {"unresolved-partial", "peer-only-unresolved"}
    hass_read_only_user.mock_policy({"entities": True})
    connected = await _other_peer(
        hass,
        target.native,
        hass_read_only_user,
        hass_ws_client,
        hass_read_only_access_token,
    )
    other = HandoverPeer(connected, await instance_id.async_get(hass))
    try:
        await _save(hass, _unicode_config())
        for entity_id in (_OLD, _KEEP, _NEW):
            hass.states.async_set(entity_id, "on")
        await other.service.async_set_panel_scope(
            other.entry.entry_id, other.home, hass_read_only_user.id
        )
        await _settle(hass)
        session = async_get_sessions(hass).get(other.entry.entry_id)
        assert session is not None
        session.capabilities |= {"entity_filter"}  # Fixture-only native grant.
        await other.report_applied()
        await target.report_applied()
        if peer_intent == "central":
            await _edit(target.service, _OLD, "pinned")

        baseline = {_OLD, _KEEP} if unresolved else {_OLD}
        mixed._fresh_manual(other, sorted(baseline))
        await stream._filtered(other, baseline)
        mixed._fresh_manual(
            target, [] if peer_intent.startswith("peer-only") else [_OLD]
        )
        document = await stream._filtered(target, baseline)
        central = deepcopy(document["manual_entries"])

        if peer_intent != "live":
            mixed._fresh_manual(other, [_KEEP] if unresolved else [])
            document = await stream._filtered(other, baseline)
        mixed._fresh_manual(target, [])
        document = await stream._filtered(target, baseline)
        assert await stream._filtered(target, baseline) == document
        assert await stream._filtered(other, baseline) == document
        other_row = deepcopy(stream._row(document, other))
        other_raw = deepcopy(other.evidence)

        # Reload the exact confirmed public result, not fabricated ownership.
        await _load_legacy(other, target, document, hass_read_only_user)
        restored, disk = await _document_and_store(target)
        assert restored == disk and restored["pins"] == sorted(baseline)
        assert stream._row(restored, other) == other_row
        assert restored["manual_entries"] == central
        assert await stream._filtered(target, baseline) == restored

        if unresolved:
            await other.panel.client.close()
            await hass.async_block_till_done()
        mixed._fresh_manual(target, [_NEW])
        await first._first_native_status(target, "held")
        target_raw = deepcopy(target.evidence)
        before, disk = await _document_and_store(target)
        assert before == disk
        offers = await rework._selected_offers(target)
        after, disk = await _document_and_store(target)
        assert after == disk and target.evidence == target_raw
        assert other.evidence == other_raw
        assert after["manual_entries"] == central

        if unresolved:
            assert offers == [] and after == before
        else:
            retained = {_OLD} if peer_intent in {"live", "central"} else set()
            expected = sorted({"light.first", _NEW} | retained)
            receipt = first._first_set_receipt(target)
            assert after["pins"] == sorted({_NEW} | retained), offers
            assert offers == [
                {
                    "hash": filter_hash(expected),
                    "entity_ids": expected,
                    "first_set_target": {
                        "instance": target.evidence["instance"],
                        "path": target.evidence["path"],
                        "custody_hash": receipt["custody_cohort"]["sha256"],
                    },
                }
            ]
            assert stream._row(after, target)["imported_pins"] == [_NEW]
            settled_other = stream._row(after, other)
            if peer_intent == "live":
                assert settled_other == other_row
            else:
                assert settled_other == {**other_row, "imported_pins": []}

            # The peer's unchanged raw-empty filtered retry must not resurrect
            # its former baseline as native intent after first-set withdrawal.
            after = await stream._filtered(other, {_NEW} | retained)
            assert other.evidence == other_raw
            assert after["manual_entries"] == central
            assert stream._row(after, target)["imported_pins"] == [_NEW]

        runtime = async_get_filter_runtime(hass)
        assert runtime is not None
        runtime.changed(target.entry.entry_id)
        assert await rework._selected_offers(target) == []
        assert await _document_and_store(target) == (after, after)
        await target.panel.client.close()
        await hass.async_block_till_done()
        replacement = await _replacement(hass, target.service)
        assert await replacement.async_get_document("lovelace") == {
            **after,
            "analysis_available": False,
        }
    finally:
        await other.panel.client.close()
