"""Handover of a working local stream with its historical learning latch off."""

import pytest

from tests.test_entity_filter_handover import (
    HandoverPeer,
    _document_and_store,
    _seal_evidence,
)
from tests.test_entity_filter_handover import (
    entry as entry,
)
from tests.test_entity_filter_handover import (
    handover_peer as handover_peer,
)
from tests.test_entity_filter_handover import (
    peer as peer,
)


@pytest.mark.parametrize("fault", [None, "learning", "owner", "renderer", "inactive"])
async def test_handover_preserves_verified_filtered_baseline_when_learning_unapplied(
    handover_peer: HandoverPeer, fault: str | None
) -> None:
    panel = handover_peer
    raw = panel.evidence["custody"]["raw_settings"]
    raw["dashboard_entity_learning_applied"]["value_text"] = "0"
    panel.status["learning"]["applied"] = False
    if fault == "learning":
        panel.status["learning"]["applied"] = True
    if fault == "owner":
        raw["dashboard_entity_applied_instance"]["value_text"] = "old-owner"
        panel.evidence["custody"]["encoded_owner_match"]["applied_target"] = False
    if fault == "renderer":
        panel.status["runtime"]["filterHash"] = "0123456789abcdef"
    if fault == "inactive":
        panel.status["runtime"]["active"] = False
    _seal_evidence(panel.evidence)
    before = await _document_and_store(panel)
    result = await panel.finish(panel.start())
    after, stored = await _document_and_store(panel)
    if fault:
        assert result.status == "unavailable"
        assert (after, stored) == before
        return

    assert result.status == "prepared", result
    assert set(after["observed"]) == set(panel.subscribed)
    assert after == stored
    assert set(result.plan.entity_ids) == set(panel.subscribed) | set(stored["pins"])
