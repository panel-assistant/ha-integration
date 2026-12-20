"""A filtered baseline must not become stale manual ownership when held."""

from copy import deepcopy
from typing import Any

import pytest
from homeassistant.helpers import instance_id

from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests import test_entity_filter_first_set as first
from tests import test_entity_filter_first_set_mixed_owner as mixed
from tests import test_entity_filter_first_set_rework as rework
from tests.test_entity_filter_documents import _save, _settle
from tests.test_entity_filter_first_set_empty_owner import _load_legacy
from tests.test_entity_filter_first_set_rescan_owner import _rescan, _stored_manual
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

_OLD = "sensor.stream_old"
_KEEP = "sensor.stream_keep"
_MIDDLE = "sensor.stream_filtered_new"
_ADDED = "sensor.stream_added"
_NEW = "sensor.stream_held_new"


def _row(document: dict[str, Any], peer: HandoverPeer) -> dict[str, Any]:
    return next(r for r in document["seeded"] if r["entry_id"] == peer.entry.entry_id)


async def _filtered(peer: HandoverPeer, pins: set[str]) -> dict[str, Any]:
    raw = deepcopy(peer.evidence)
    prepared = await peer.finish(peer.start())
    assert prepared.status == "prepared" and prepared.plan is not None, prepared
    expected = tuple(sorted({"light.first", "light.second"} | pins))
    assert prepared.plan.entity_ids == expected
    assert prepared.plan.filter_hash == filter_hash(expected)
    document, disk = await _document_and_store(peer)
    assert document == disk and document["pins"] == sorted(pins)
    assert document["effective"] == list(expected)
    assert _row(document, peer)["manual"] == _stored_manual(peer)
    assert peer.evidence == raw
    return document


@pytest.mark.parametrize(
    "transition",
    [
        "empty",
        "disjoint",
        "partial-rescan",
        "partial-addition",
        "central",
        "other-peer",
        "persisted-empty",
    ],
)
async def test_filtered_baseline_then_held_preserves_current_intent(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    transition: str,
) -> None:
    peer = first_set_peer
    hass = peer.hass
    hass_read_only_user.mock_policy({"entities": True})
    other = None
    try:
        await _save(hass, _unicode_config())
        for entity_id in (_OLD, _KEEP, _MIDDLE, _ADDED, _NEW):
            hass.states.async_set(entity_id, "on")
        await _settle(hass)
        await peer.report_applied()
        if transition == "central":
            await _edit(peer.service, _OLD, "pinned")
        elif transition == "other-peer":
            connected = await _other_peer(
                hass,
                peer.native,
                hass_read_only_user,
                hass_ws_client,
                hass_read_only_access_token,
            )
            other = HandoverPeer(connected, await instance_id.async_get(hass))
            await other.service.async_set_panel_scope(
                other.entry.entry_id, other.home, hass_read_only_user.id
            )
            await _settle(hass)
            session = async_get_sessions(hass).get(other.entry.entry_id)
            assert session is not None
            session.capabilities |= {"entity_filter"}  # Fixture-only native grant.
            mixed._fresh_manual(other, [_OLD])
            await other.report_applied()
            await _filtered(other, {_OLD})

        initial = {_OLD, _KEEP} if transition.startswith("partial-") else {_OLD}
        mixed._fresh_manual(peer, sorted(initial))
        document = await _filtered(peer, initial)
        central = deepcopy(document["manual_entries"])
        other_row = deepcopy(_row(document, other)) if other is not None else None

        current = (
            {_KEEP}
            if transition.startswith("partial-")
            else {_MIDDLE}
            if transition == "disjoint"
            else set()
        )
        mixed._fresh_manual(peer, sorted(current))
        baseline = initial | current
        document = await _filtered(peer, baseline)
        assert document["manual_entries"] == central
        if other is not None:
            assert _row(document, other) == other_row

        if transition == "persisted-empty":
            # The pre-fix public sequence stored raw-empty/v1 with its former
            # baseline imports. Reload that supported old Store shape before
            # collecting a genuinely new current filtered receipt.
            row = _row(document, peer)
            assert row["manual"] == [] and row["imported_pins"] == [_OLD]
            row["pin_ownership_version"] = 1
            row.pop("pin_ownership_unresolved", None)
            await _load_legacy(peer, peer, document, hass_read_only_user)
            loaded, disk = await _document_and_store(peer)
            assert loaded == disk and _row(loaded, peer) == row
            current = {_NEW}
            mixed._fresh_manual(peer, [_NEW])
            baseline |= current
            document = await _filtered(peer, baseline)
        elif transition == "partial-rescan":
            _rescan(peer)
            document = await _filtered(peer, baseline)
        elif transition == "partial-addition":
            current.add(_ADDED)
            mixed._fresh_manual(peer, sorted(current))
            baseline |= current
            document = await _filtered(peer, baseline)

        # No further custody change is a genuine filtered no-op, including
        # any retained unresolved ownership decision on the fixed source.
        assert await _filtered(peer, baseline) == document
        before = document
        held = current | {_NEW} if transition.startswith("partial-") else {_NEW}
        if transition == "persisted-empty":
            held = current
        mixed._fresh_manual(peer, sorted(held))
        await first._first_native_status(peer, "held")
        raw = deepcopy(peer.evidence)
        offers = await rework._selected_offers(peer)
        after, disk = await _document_and_store(peer)
        assert after == disk and peer.evidence == raw
        assert after["manual_entries"] == central
        if other is not None:
            assert _row(after, other) == other_row

        if transition.startswith("partial-") or transition == "persisted-empty":
            assert offers == [] and after == before
            assert _row(after, peer)["pin_ownership_unresolved"] is True
            assert "pin_ownership_version" not in _row(after, peer)
        else:
            retained = {_OLD} if transition in {"central", "other-peer"} else set()
            pins = retained | held
            expected = sorted({"light.first"} | pins)
            receipt = first._first_set_receipt(peer)
            assert offers == [
                {
                    "hash": filter_hash(expected),
                    "entity_ids": expected,
                    "first_set_target": {
                        "instance": peer.evidence["instance"],
                        "path": peer.evidence["path"],
                        "custody_hash": receipt["custody_cohort"]["sha256"],
                    },
                }
            ]
            assert after["pins"] == sorted(pins)
            assert _row(after, peer)["manual"] == _stored_manual(peer)
            assert _row(after, peer)["imported_pins"] == [_NEW]

        await peer.panel.client.close()
        if other is not None:
            await other.panel.client.close()
        await hass.async_block_till_done()
        replacement = await _replacement(hass, peer.service)
        assert await replacement.async_get_document("lovelace") == {
            **after,
            "analysis_available": False,
        }
    finally:
        if other is not None:
            await other.panel.client.close()
