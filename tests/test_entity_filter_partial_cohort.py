"""Partial receipts never aggregate into authority for a complete mounted cohort."""

from copy import deepcopy
from typing import Any

import pytest

from custom_components.panel_assistant.entity_filter_publication import (
    ADDITIONS_DEBOUNCE,
    ADDITIONS_WINDOW,
)
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests import test_entity_filter_consumption as consumption
from tests import test_entity_filter_first_set as first
from tests.test_entity_filter_handover import _document_and_store
from tests.test_entity_filter_publication import PublicationClock

entry = consumption.entry
forced_socket_cleanup = consumption.forced_socket_cleanup
hass_storage = consumption.hass_storage
peer = consumption.peer
runtime_owner = consumption.runtime_owner
transport_entry = consumption.transport_entry
mixed_load = consumption.mixed_load

pytestmark = [
    pytest.mark.parametrize("runtime_owner", [False], indirect=True),
    pytest.mark.parametrize("mixed_load", ["defer_selection"], indirect=True),
]


def _without_times(document: dict[str, Any]) -> dict[str, Any]:
    """Drop the activity times a repeated report saves only at intervals."""
    plain = deepcopy(document)
    del plain["diagnostic_activity"], plain["raw_observations"]["last_activity"]
    for row in plain["raw_observations"]["ids"].values():
        del row["last_seen"]
    return plain


async def test_partial_and_duplicate_receipts_cannot_serve_the_complete_cohort(
    mixed_load: consumption.MixedLoad,
    runtime_owner: tuple[Any, PublicationClock],
    monkeypatch: pytest.MonkeyPatch,
    record_property: Any,
) -> None:
    panel = mixed_load.panel
    _, clock = runtime_owner
    before, disk = await _document_and_store(panel)
    assert before == disk
    assert before["pins"] == [] and before["observed"] == before["audits"] == {}
    assert not set(consumption._COHORT) & set(before["static"])
    native_custody = deepcopy(panel.evidence)
    native_target = first._first_set_receipt(panel)

    session = async_get_sessions(panel.hass).get(panel.entry.entry_id)
    assert session is not None and session.token == panel.panel.token
    sender_attribute = (
        "_send_message"
        if hasattr(session.connection, "_send_message")
        else "send_message"
    )
    send_message = getattr(session.connection, sender_attribute)
    commands: list[dict[str, Any]] = []
    windows: list[dict[str, Any]] = []

    def capture(message: Any) -> None:
        if isinstance(message, dict):
            event = message.get("event", {})
            if event.get("kind") == "manage":
                commands.append(
                    {"op": event["op"], "args": deepcopy(event.get("args", {}))}
                )
        send_message(message)

    monkeypatch.setattr(session.connection, sender_attribute, capture)

    def offers() -> list[dict[str, Any]]:
        return [row["args"] for row in commands if row["op"] == "entity_filter.apply"]

    async def still_held(phase: str) -> None:
        assert await first._select_and_settle(panel) == [], phase
        assert offers() == [], phase
        for seconds in (ADDITIONS_DEBOUNCE, ADDITIONS_WINDOW - ADDITIONS_DEBOUNCE):
            windows.append(
                {
                    "phase": phase,
                    "advance": seconds,
                    "pending": [timer.due for timer in clock.pending],
                }
            )
            clock.advance(seconds)
            assert await first._select_and_settle(panel) == [], phase
            assert offers() == [], phase
        assert panel.status["learning"]["stream_mode"] == "unfiltered"
        assert panel.evidence == native_custody

    await still_held("before any receipt")
    assert (await consumption._observe(panel))["accepted"] == 0
    context = await consumption._begin(panel)
    assert context["read_policy"] == consumption._POLICY
    binding = consumption._binding_for(context, 1)
    partial_ids: list[str] = []
    target = consumption._MOUNTED
    for ordinal, read in enumerate(([target], [target], [target, target]), 1):
        receipt = consumption._consumption(1)
        partial_ids.append(receipt["id"])
        result = await consumption._observe(
            panel,
            read=read,
            consumption=receipt,
            **binding,
        )
        # Duplicate arrays pass the native schema, but cannot become a cohort.
        assert result["accepted"] == 1
        assert result["consumption"] == {"id": receipt["id"], "accepted": False}
        assert result["audit"] == {
            "status": "incomplete",
            "reason": "evidence_only",
        }
        await still_held(f"partial receipt {ordinal}")
        await panel.service.async_refresh()
        saved, disk = await _document_and_store(panel)
        assert _without_times(saved) == _without_times(disk)
        assert set(saved["raw_observations"]["ids"]) == {target}
        assert saved["raw_observations"]["dropped"] == {
            "client": 0,
            "unknown": 0,
            "denied": 0,
            "capacity": 0,
        }
        for field in (
            "static",
            "effective",
            "observed",
            "audits",
            "audit_generation",
            "report_day",
            "findings",
            "pins",
            "exclusions",
            "manual_entries",
            "seeded",
            "revision",
            "edit_revision",
        ):
            assert saved[field] == before[field], (ordinal, field)
    assert len(set(partial_ids)) == 3

    # This is a new native begin followed by an actual fresh Core config read,
    # not relabeling the partial load or aggregating its diagnostic membership.
    fresh = await consumption._begin(panel, "render_2")
    assert fresh["source"] == context["source"]
    assert fresh["context"] != context["context"]
    complete = consumption._consumption(2)
    result = await consumption._observe(
        panel,
        read=consumption._COHORT,
        consumption=complete,
        **consumption._binding_for(fresh, 2),
    )
    assert result["consumption"] == {"id": complete["id"], "accepted": True}
    expected_ids = sorted(
        [
            "light.first",
            consumption._MOUNTED,
            consumption._SECOND,
            consumption._PIN,
        ]
    )
    expected = {
        "hash": filter_hash(expected_ids),
        "entity_ids": expected_ids,
        "first_set_target": {
            "instance": native_target["instance"],
            "path": native_target["path"],
            "custody_hash": native_target["custody_cohort"]["sha256"],
        },
        "consumption": complete["id"],
    }
    assert await first._select_and_settle(panel) == [expected]
    assert offers() == [expected]
    after, disk = await _document_and_store(panel)
    assert after == disk and panel.evidence == native_custody
    assert set(after["observed"]) == set(consumption._COHORT)
    assert not set(consumption._COHORT) & set(after["static"])
    assert after["pins"] == [consumption._PIN]
    for field in ("static", "manual_entries", "exclusions", "audits", "report_day"):
        assert after[field] == before[field], field
    record_property("partial_receipt_ids", partial_ids)
    record_property("publication_windows", windows)
