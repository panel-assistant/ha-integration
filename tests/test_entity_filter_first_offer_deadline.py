"""Cumulative first-offer refusal through actual native sends and timer horizons."""

from copy import deepcopy
from typing import Any

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.panel_assistant.entity_filter_publication import (
    ADDITIONS_DEBOUNCE,
    ADDITIONS_WINDOW,
)
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests import test_entity_filter_consumption as consumption
from tests import test_entity_filter_first_set as first
from tests.test_entity_filter_handover import _document_and_store
from tests.test_entity_filter_observations import _wait_saved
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


async def test_no_first_offer_before_qualified_consumption_across_publication_deadlines(
    mixed_load: consumption.MixedLoad,
    runtime_owner: tuple[Any, PublicationClock],
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
    record_property: Any,
) -> None:
    panel = mixed_load.panel
    hass = panel.hass
    _, clock = runtime_owner
    registry = er.async_get(hass)
    noise = [f"sensor.mixed_registry_{index}" for index in range(3997)]
    for entity_id in noise[len(consumption._NOISE) :]:
        row = registry.async_get_or_create(
            "sensor",
            "test",
            entity_id,
            suggested_object_id=entity_id[7:],
            device_id=mixed_load.device_id,
        )
        assert row.entity_id == entity_id
    # These named Area-like controls have no device association or card in this
    # finite saved device/grid fixture. They are readable raw evidence only.
    outside = ["light.named", "fan.room"]
    for entity_id in outside:
        domain, name = entity_id.split(".", 1)
        row = registry.async_get_or_create(
            domain,
            "test",
            entity_id,
            suggested_object_id=name,
        )
        assert row.entity_id == entity_id and row.device_id is None
        hass.states.async_set(entity_id, "on")
    readable = [
        *consumption._COHORT,
        *noise,
        *outside,
        *consumption._STATIC[:2],
        consumption._PIN,
    ]
    hass_read_only_user.mock_policy(
        {"entities": {"entity_ids": dict.fromkeys(readable, True)}}
    )
    await hass.async_block_till_done()
    await panel.service.async_refresh()
    before, disk = await _document_and_store(panel)
    assert before == disk and before["observed"] == before["audits"] == {}
    assert not set(consumption._COHORT) & set(before["static"] + before["pins"])
    native_custody = deepcopy(panel.evidence)

    session = async_get_sessions(hass).get(panel.entry.entry_id)
    assert session is not None and session.token == panel.panel.token
    sender_attribute = (
        "_send_message"
        if hasattr(session.connection, "_send_message")
        else "send_message"
    )
    send_message = getattr(session.connection, sender_attribute)
    managed: list[dict[str, Any]] = []
    timer_windows: list[dict[str, Any]] = []

    def record(message: Any) -> None:
        if isinstance(message, dict):
            event = message.get("event", {})
            if event.get("kind") == "manage":
                managed.append(
                    {"op": event["op"], "args": deepcopy(event.get("args", {}))}
                )
        send_message(message)

    # Record actual outbound commands before the first selected owner exists.
    # The one Core socket reader remains the existing responder/report helpers.
    monkeypatch.setattr(session.connection, sender_attribute, record)

    def offers() -> list[dict[str, Any]]:
        return [row["args"] for row in managed if row["op"] == "entity_filter.apply"]

    async def held(phase: str) -> None:
        assert await first._select_and_settle(panel) == [], phase
        assert offers() == [], phase
        # Execute production publication timers, not wall-clock sleeps. The
        # correct unavailable preparation creates none; these horizons expose
        # an erroneous delayed static/pin offer instead of missing it at idle.
        for seconds in (ADDITIONS_DEBOUNCE, ADDITIONS_WINDOW - ADDITIONS_DEBOUNCE):
            timer_windows.append(
                {
                    "phase": phase,
                    "now": clock.time(),
                    "advance": seconds,
                    "pending": [timer.due for timer in clock.pending],
                }
            )
            clock.advance(seconds)
            assert await first._select_and_settle(panel) == [], phase
            assert offers() == [], phase
        assert panel.status["learning"]["stream_mode"] == "unfiltered"
        if session.filter_status is not None:
            assert session.filter_status["applied"]["authority"] == "panel"
            assert session.filter_status["applied"]["stream"] == "unfiltered"

    await held("initial selection")
    assert (await consumption._observe(panel))["accepted"] == 0
    await held("status only")
    context = await consumption._begin(panel)
    assert context.get("read_policy") == consumption._POLICY
    binding = consumption._binding_for(context, 1)
    assert (await consumption._observe(panel, **binding))["accepted"] == 0
    await held("empty bound evidence")

    raw = await consumption._observe(
        panel,
        read=[*consumption._COHORT, *outside, consumption._DENIED_PRESENT],
        missing=[consumption._DENIED_MISSING],
        **binding,
    )
    accepted = raw["accepted"]
    assert accepted == len(consumption._COHORT) + len(outside)
    for offset in range(0, len(noise), 1024):
        report = await consumption._observe(
            panel,
            missing=noise[offset : offset + 1024],
            **binding,
        )
        accepted += report["accepted"]
        assert "consumption" not in report
    assert accepted == len(noise) + len(outside) + len(consumption._COHORT)
    await held("unqualified same-load raw evidence")
    submitted = {*consumption._COHORT, *noise, *outside}
    await _wait_saved(hass, "lovelace", submitted)
    saved, disk = await _document_and_store(panel)
    assert saved == disk
    raw_ids = set(saved["raw_observations"]["ids"])
    assert raw_ids == submitted
    assert len(raw_ids) == accepted
    dropped = saved["raw_observations"]["dropped"]
    assert dropped == {
        "client": 0,
        "unknown": 0,
        "denied": 2,
        "capacity": len(submitted) - accepted,
    }
    for field in (
        "observed",
        "audits",
        "audit_generation",
        "report_day",
        "effective",
        "findings",
        "pins",
        "exclusions",
        "manual_entries",
    ):
        assert saved[field] == before[field], field

    witness = consumption._consumption(1)
    result = await consumption._observe(
        panel,
        read=consumption._COHORT,
        consumption=witness,
        **binding,
    )
    assert result["consumption"] == {"id": witness["id"], "accepted": True}, result
    expected = consumption._offer(panel, witness["id"])
    assert await first._select_and_settle(panel) == [expected]
    assert offers() == [expected], "first-ever offer was not the qualified set"
    assert not set(noise + outside) & set(expected["entity_ids"])
    after, disk = await _document_and_store(panel)
    assert after == disk and panel.evidence == native_custody
    assert after["pins"] == [consumption._PIN]
    assert after["exclusions"] == before["exclusions"]
    assert after["audits"] == {} and after["report_day"] == before["report_day"]
    assert set(after["observed"]) == set(consumption._COHORT)
    assert clock.pending == []
    record_property("publication_windows", timer_windows)
