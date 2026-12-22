"""Report-days count filtered panel use, and unread observed entities age out."""

from datetime import datetime, timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_delivery_plan as planner
from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_evidence as evidence
from custom_components.panel_assistant import entity_filter_reported_misses as misses
from custom_components.panel_assistant.entity_filter_admin import (
    async_setup_filter_admin,
)
from tests.test_entity_filter_observations import core as core
from tests.test_entity_filter_observations import hass_storage as hass_storage
from tests.test_entity_filter_transport import Native, _applied, _report, _send
from tests.test_entity_filter_transport import native as native
from tests.test_transport import entry as entry

FILTERED = _applied(stream="filtered", hash="a" * 16, count=1, authority="server")
START = datetime(2026, 12, 1, 9, 0, tzinfo=documents.dt_util.UTC)
_STALE = "sensor.unread_for_a_month"
_FRESH = "sensor.read_today"


async def _send_report(
    native: Native,
    read: list[str],
    missing: list[str] | None = None,
    applied: dict[str, Any] = FILTERED,
) -> dict[str, Any]:
    response = await _send(
        native.client,
        _report(native.token, read=read, missing=missing or [], applied=applied),
    )
    assert response["success"], response
    await native.core.hass.async_block_till_done()
    return await native.core.service.async_get_document("lovelace")


async def _seed(native: Native, **changes: Any) -> dict[str, Any]:
    """Give the live document a learning history, as a running install has."""
    for entity_id in (_STALE, _FRESH, "sensor.pinned"):
        native.core.hass.states.async_set(entity_id, "1")
    service = native.core.service
    async with service.lock:
        doc = service.documents["lovelace"]
        doc.update(changes)
        doc["effective"] = documents._effective(doc)
    return await service.async_get_document("lovelace")


async def test_the_first_filtered_read_of_a_utc_day_counts_one_report_day(
    native: Native, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(START)
    before = await native.core.service.async_get_document("lovelace")
    assert before["report_day"] == 0 and "report_date" not in before
    first = await _send_report(native, ["light.static"])
    assert first["report_day"] == 1 and first["report_date"] == "2026-12-01"
    # Later reports that day count nothing and write nothing.
    freezer.tick(timedelta(hours=14))
    again = await _send_report(native, ["light.static"])
    assert again["report_day"] == 1
    assert again["edit_revision"] == first["edit_revision"]
    # The app resends its reads after midnight UTC; that is the next day.
    freezer.tick(timedelta(hours=1))
    second = await _send_report(native, ["light.static"])
    assert second["report_day"] == 2 and second["report_date"] == "2026-12-02"
    # The day survives a restart: the saved document is valid and reloads.
    await native.core.reload()
    reloaded = await native.core.service.async_get_document("lovelace")
    assert (reloaded["report_day"], reloaded["report_date"]) == (2, "2026-12-02")


@pytest.mark.parametrize(
    ("days_before", "stays"),
    [(29, True), (30, False)],
    ids=["thirty-report-days-unread-stays", "thirty-one-leaves"],
)
async def test_an_observed_entity_unread_past_thirty_report_days_leaves(
    native: Native,
    hass_read_only_user: Any,
    days_before: int,
    stays: bool,
) -> None:
    hass = native.core.hass
    entry_id = native.session.entry_id
    await native.core.service.async_set_panel_scope(
        entry_id, "lovelace", hass_read_only_user.id
    )
    await native.core.service.async_refresh()
    await async_setup_filter_admin(hass)
    yesterday = documents.dt_util.utcnow().date() - timedelta(days=1)
    before = await _seed(
        native,
        report_day=days_before,
        report_date=yesterday.isoformat(),
        observed={
            _STALE: {"last_day": 0, "reported": True},
            _FRESH: {"last_day": 0},
            "light.static": {"last_day": 0, "unfiltered": True},
            "sensor.pinned": {"last_day": 0},
        },
        pins=["sensor.pinned"],
    )
    assert {_STALE, _FRESH, "light.static", "sensor.pinned"} <= set(before["effective"])
    after = await _send_report(native, [_FRESH])
    day = days_before + 1
    assert after["report_day"] == day
    assert after["observed"][_FRESH] == {"last_day": day}
    # A static entity and a pin stay in the set whatever their observed age.
    assert {_FRESH, "light.static", "sensor.pinned"} <= set(after["effective"])
    if stays:
        assert after["observed"][_STALE] == {"last_day": 0, "reported": True}
        assert after["effective"] == before["effective"]
        assert after["revision"] == before["revision"]
    else:
        assert _STALE not in after["observed"] and _STALE not in after["effective"]
        assert "light.static" not in after["observed"]
        assert after["revision"] == before["revision"] + 1
        assert after["last_change"]["reasons"] == ["retention"]
        assert after["last_change"]["removed"] == [_STALE]
        assert after["last_change"]["added"] == []
    # The panel's served set follows the document.
    plan = await planner.async_plan_panel_filter(hass, entry_id)
    assert (_STALE in plan.entity_ids) is stays
    # The Entity filter tab reads the same report-days.
    response = await _send(
        native.core.admin,
        {"type": "panel_assistant/entity_filter/document/get", "dashboard": "lovelace"},
    )
    assert response["result"]["document"]["report_day"] == day
    items = {
        item["entity_id"]: item["last_read_report_day"]
        for item in response["result"]["entities"]["items"]
    }
    assert items[_FRESH] == day
    assert (items.get(_STALE) == 0) is stays


async def test_weeks_without_reports_age_nothing(
    native: Native, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(START)
    await _seed(
        native,
        report_day=30,
        report_date="2026-11-30",
        observed={_STALE: {"last_day": 1}},
    )
    # The house was shut for five weeks: one report-day passes, not 35.
    freezer.tick(timedelta(days=35))
    after = await _send_report(native, ["light.static"])
    assert after["report_day"] == 31
    assert after["observed"][_STALE] == {"last_day": 1}


@pytest.mark.parametrize(
    "applied",
    [
        _applied(stream="unfiltered"),
        _applied(stream="held", hash="a" * 16, count=1),
    ],
    ids=["unfiltered", "held"],
)
async def test_unfiltered_held_and_status_reports_count_no_day(
    native: Native, freezer: FrozenDateTimeFactory, applied: dict[str, Any]
) -> None:
    freezer.move_to(START)
    before = await _seed(
        native,
        report_day=40,
        report_date="2026-11-30",
        observed={_STALE: {"last_day": 1}, _FRESH: {"last_day": 1}},
    )
    after = await _send_report(native, [_FRESH], applied=applied)
    status = await _send_report(native, [])
    for doc in (after, status):
        assert doc["report_day"] == 40 and doc["report_date"] == "2026-11-30"
        assert doc["observed"] == before["observed"]
        assert doc["edit_revision"] == before["edit_revision"]


async def test_a_miss_in_the_same_report_takes_the_new_day(
    native: Native, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(START)
    await _seed(native, report_day=4, report_date="2026-11-30")
    native.core.hass.states.async_set("sensor.computed_at_render", "1")
    after = await _send_report(
        native, ["light.static"], missing=["sensor.computed_at_render"]
    )
    assert after["report_day"] == 5
    assert after["observed"]["sensor.computed_at_render"]["last_day"] == 5
    assert "sensor.computed_at_render" in after["effective"]


@pytest.mark.parametrize(
    "value", ["", "2026-12-01T00:00:00+00:00", 20261201, "9999-99-99", "2026-02-30"]
)
async def test_a_malformed_report_date_is_an_invalid_document(value: Any) -> None:
    doc = documents._new("lovelace", {"identity": "x", "title": None})
    doc["effective"] = []
    assert documents._valid({**doc, "report_date": "2026-12-01"}, "lovelace")
    assert not documents._valid({**doc, "report_date": value}, "lovelace")


async def test_a_miss_on_an_observed_entity_keeps_it(
    native: Native, freezer: FrozenDateTimeFactory
) -> None:
    # A panel on its own local filter reports ids that are in the served set as
    # missing and never reads them; that is still use of the dashboard.
    freezer.move_to(START)
    before = await _seed(
        native,
        report_day=30,
        report_date="2026-11-30",
        observed={_STALE: {"last_day": 0, "reported": True}},
    )
    after = await _send_report(native, [], missing=[_STALE])
    assert after["report_day"] == 31
    assert after["observed"][_STALE] == {"last_day": 31, "reported": True}
    assert after["effective"] == before["effective"]
    assert after["revision"] == before["revision"]


async def test_a_clock_stepped_back_counts_no_day_twice(
    native: Native, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(START)
    await _seed(native, report_day=5, report_date="2026-11-30")
    first = await _send_report(native, ["light.static"])
    assert (first["report_day"], first["report_date"]) == (6, "2026-12-01")
    freezer.move_to(START - timedelta(days=1))
    back = await _send_report(native, ["light.static"])
    freezer.move_to(START + timedelta(hours=1))
    again = await _send_report(native, ["light.static"])
    for doc in (back, again):
        assert (doc["report_day"], doc["report_date"]) == (6, "2026-12-01")
        assert doc["edit_revision"] == first["edit_revision"]


async def test_ids_the_user_may_not_read_or_unknown_ids_refresh_nothing(
    native: Native, freezer: FrozenDateTimeFactory, hass_read_only_user: Any
) -> None:
    freezer.move_to(START)
    hass_read_only_user.mock_policy(
        {"entities": {"entity_ids": {"light.static": {"read": True}}}}
    )
    await _seed(
        native,
        report_day=30,
        report_date="2026-11-30",
        observed={_STALE: {"last_day": 0}, "sensor.gone": {"last_day": 0}},
    )
    after = await _send_report(native, ["light.static", _STALE, "sensor.gone"])
    assert after["report_day"] == 31
    # Neither the denied id nor the id with no state or registry entry kept
    # its row alive; both aged out.
    assert _STALE not in after["observed"] and "sensor.gone" not in after["observed"]


async def test_a_retiring_dashboard_is_left_alone(
    native: Native, freezer: FrozenDateTimeFactory, hass_read_only_user: Any
) -> None:
    freezer.move_to(START)
    before = await _seed(
        native,
        report_day=30,
        report_date="2026-11-30",
        observed={_STALE: {"last_day": 0}},
    )
    service = native.core.service
    service.retirement._retired_contexts.add("lovelace")
    try:
        assert not await misses.async_record_filtered_reads(
            service,
            hass_read_only_user,
            "lovelace",
            before["incarnation"],
            ["light.static"],
            lambda: True,
        )
    finally:
        service.retirement._retired_contexts.discard("lovelace")
    assert await service.async_get_document("lovelace") == before


async def test_a_pending_recovery_of_another_write_is_never_taken_over(
    native: Native, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(START)
    before = await _seed(
        native,
        report_day=30,
        report_date="2026-11-30",
        observed={_STALE: {"last_day": 0}},
    )
    service = native.core.service
    state = native.core.hass.data[documents.DOMAIN]
    pending = object()
    async with service.lock:
        # Another writer's rollback is unconfirmed: the owner refuses to write
        # and leaves that recovery exactly as it was.
        state[documents._DATA_UNCONFIRMED_WRITE] = pending
        service.unavailable["index"] = "storage_error"
        try:
            assert not await service.async_record_report_day(
                "lovelace", ["light.static"], lambda: True
            )
            assert state[documents._DATA_UNCONFIRMED_WRITE] is pending
            assert service.unavailable["index"] == "storage_error"
        finally:
            state.pop(documents._DATA_UNCONFIRMED_WRITE)
            service.unavailable.pop("index")
    assert await service.async_get_document("lovelace") == before
    # Once recovery is confirmed, the same report counts.
    after = await _send_report(native, ["light.static"])
    assert after["report_day"] == 31 and _STALE not in after["observed"]


async def test_an_id_home_assistant_does_not_know_refreshes_nothing(
    native: Native, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(START)
    await _seed(
        native,
        report_day=30,
        report_date="2026-11-30",
        observed={"sensor.gone": {"last_day": 0}, _FRESH: {"last_day": 0}},
    )
    # No state and no registry entry: the evidence owner would not admit it.
    after = await _send_report(native, ["sensor.gone", _FRESH])
    assert after["report_day"] == 31
    assert "sensor.gone" not in after["observed"]
    assert after["observed"][_FRESH] == {"last_day": 31}


async def test_a_report_admitted_for_a_replaced_dashboard_changes_nothing(
    native: Native, freezer: FrozenDateTimeFactory, hass_read_only_user: Any
) -> None:
    freezer.move_to(START)
    before = await _seed(
        native,
        report_day=30,
        report_date="2026-11-30",
        observed={_STALE: {"last_day": 0}},
    )
    service = native.core.service
    # Admitted against an earlier incarnation, written after the replacement.
    for incarnation in ("an-earlier-incarnation", None):
        assert not await misses.async_record_filtered_reads(
            service,
            hass_read_only_user,
            "lovelace",
            incarnation,
            ["light.static"],
            lambda: True,
        )
        assert not await misses.async_add_reported_misses(
            service,
            hass_read_only_user,
            "lovelace",
            incarnation,
            [_FRESH],
            lambda: True,
        )
    assert await service.async_get_document("lovelace") == before


@pytest.mark.parametrize("change", ["state_removed", "access_revoked"])
async def test_access_lost_while_the_write_is_queued_writes_nothing(
    native: Native,
    freezer: FrozenDateTimeFactory,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    freezer.move_to(START)
    before = await _seed(
        native,
        report_day=30,
        report_date="2026-11-30",
        observed={_FRESH: {"last_day": 0}},
    )
    hass = native.core.hass
    hass.states.async_set("sensor.new_miss", "1")
    original = Store.async_load

    async def load_after_change(self: Any) -> Any:
        # The writer re-reads the stored document after admission; change
        # access in that window.
        if change == "state_removed":
            hass.states.async_remove(_FRESH)
            hass.states.async_remove("sensor.new_miss")
        else:
            hass_read_only_user.mock_policy({"entities": {"entity_ids": {}}})
        return await original(self)

    monkeypatch.setattr(Store, "async_load", load_after_change)
    after = await _send_report(native, [_FRESH], missing=["sensor.new_miss"])
    monkeypatch.setattr(Store, "async_load", original)
    assert after["report_day"] == 30 and after["observed"] == before["observed"]
    assert "sensor.new_miss" not in after["effective"]


async def test_only_ids_the_evidence_owner_recorded_count(
    native: Native,
    freezer: FrozenDateTimeFactory,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    freezer.move_to(START)
    hass_read_only_user.mock_policy({"entities": {"entity_ids": {}}})
    before = await _seed(
        native,
        report_day=30,
        report_date="2026-11-30",
        observed={_STALE: {"last_day": 0}, _FRESH: {"last_day": 0}},
    )
    original = evidence._raw_update

    def granted_after_admission(*args: Any) -> Any:
        # The evidence owner has already refused the id; access then arrives
        # while its record is being built.
        result = original(*args)
        hass_read_only_user.mock_policy({"entities": {"all": True}})
        return result

    monkeypatch.setattr(evidence, "_raw_update", granted_after_admission)
    response = await _send(
        native.client, _report(native.token, read=[_FRESH], applied=FILTERED)
    )
    assert response["success"] and response["result"]["accepted"] == 0
    await native.core.hass.async_block_till_done()
    after = await native.core.service.async_get_document("lovelace")
    assert after["report_day"] == 30 and after["observed"] == before["observed"]


async def test_ids_the_evidence_owner_had_no_room_for_do_not_count(
    native: Native, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    freezer.move_to(START)
    await _seed(
        native,
        report_day=30,
        report_date="2026-11-30",
        observed={_STALE: {"last_day": 0}, _FRESH: {"last_day": 0}},
    )
    monkeypatch.setattr(evidence, "RAW_ID_LIMIT", 1)
    after = await _send_report(native, [_STALE, _FRESH])
    recorded = set(after["raw_observations"]["ids"])
    assert len(recorded) == 1 and after["report_day"] == 31
    # Only the id the evidence owner kept refreshed; the other aged out.
    assert set(after["observed"]) == recorded


async def test_an_id_refused_for_space_does_not_count_at_the_same_instant(
    native: Native, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    freezer.move_to(START)
    await _seed(
        native,
        report_day=30,
        report_date="2026-12-01",
        observed={_STALE: {"last_day": 0}, _FRESH: {"last_day": 30}},
    )
    # A first report records the id at this instant (the day is already counted).
    first = await _send_report(native, [_FRESH])
    assert first["report_day"] == 30
    assert _FRESH in first["raw_observations"]["ids"]
    service = native.core.service
    async with service.lock:
        service.documents["lovelace"]["report_date"] = "2026-11-30"
    # Same instant, no room left: the evidence owner refuses the id and its
    # existing row keeps the same timestamp; nothing may count from it.
    monkeypatch.setattr(evidence, "RAW_BYTE_LIMIT", first["raw_observations"]["bytes"])
    response = await _send(
        native.client, _report(native.token, read=[_FRESH], applied=FILTERED)
    )
    assert response["success"] and response["result"]["accepted"] == 0
    await native.core.hass.async_block_till_done()
    after = await service.async_get_document("lovelace")
    assert after["report_day"] == 30 and _STALE in after["observed"]
