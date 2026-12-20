"""A filtered panel's reported misses join its dashboard's served set."""

from typing import Any

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.panel_assistant import entity_filter_delivery_plan as planner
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


async def _report_missing(
    native: Native, missing: list[str], applied: dict[str, Any] = FILTERED
) -> None:
    response = await _send(
        native.client, _report(native.token, missing=missing, applied=applied)
    )
    assert response["success"], response
    await native.core.hass.async_block_till_done()


async def _document(native: Native) -> dict[str, Any]:
    return await native.core.service.async_get_document("lovelace")


async def _until(native: Native, entity_id: str) -> dict[str, Any]:
    # The report handler commits the addition before it answers.
    doc = await _document(native)
    assert entity_id in doc["effective"]
    return doc


async def test_a_filtered_panel_miss_joins_the_set_once(
    native: Native, hass_read_only_user: Any
) -> None:
    hass = native.core.hass
    entry_id = native.session.entry_id
    await native.core.service.async_set_panel_scope(
        entry_id, "lovelace", hass_read_only_user.id
    )
    await native.core.service.async_refresh()
    await async_setup_filter_admin(hass)
    hass.states.async_set("sensor.computed_at_render", "1")
    before = await _document(native)
    assert "sensor.computed_at_render" not in before["effective"]
    await _report_missing(native, ["sensor.computed_at_render"])
    after = await _until(native, "sensor.computed_at_render")
    assert after["observed"]["sensor.computed_at_render"]["reported"] is True
    assert after["last_change"]["reasons"] == ["panel_report"]
    assert after["last_change"]["added"] == ["sensor.computed_at_render"]
    assert after["revision"] == before["revision"] + 1
    # The panel's served set now carries it, and the tab counts it as added.
    plan = await planner.async_plan_panel_filter(hass, entry_id)
    assert plan.status == "diagnostic", plan
    assert "sensor.computed_at_render" in plan.entity_ids
    response = await _send(
        native.core.admin,
        {"type": "panel_assistant/entity_filter/document/get", "dashboard": "lovelace"},
    )
    panel = response["result"]["document"]["discovery"]["panel"]
    assert panel["added"] == 1 and panel["outside"] == 0 and panel["ids"] >= 1
    # The same miss again (the panel has not reloaded yet) changes nothing.
    await _report_missing(native, ["sensor.computed_at_render"])
    assert (await _document(native))["revision"] == after["revision"]


@pytest.mark.parametrize(
    "applied",
    [
        _applied(stream="unfiltered"),
        _applied(stream="held", hash="a" * 16, count=1),
    ],
)
async def test_misses_from_an_unfiltered_or_held_render_stay_evidence(
    native: Native, applied: dict[str, Any]
) -> None:
    native.core.hass.states.async_set("sensor.startup_read", "1")
    before = await _document(native)
    await _report_missing(native, ["sensor.startup_read"], applied)
    after = await _document(native)
    assert after["effective"] == before["effective"]
    assert after["raw_observations"]["ids"]["sensor.startup_read"]["missing"]


async def test_only_existing_readable_entities_join(
    native: Native, hass_read_only_user: Any
) -> None:
    hass_read_only_user.mock_policy(
        {"entities": {"entity_ids": {"sensor.allowed": {"read": True}}}}
    )
    native.core.hass.states.async_set("sensor.allowed", "1")
    native.core.hass.states.async_set("sensor.denied", "1")
    er.async_get(native.core.hass).async_get_or_create(
        "sensor", "test", "no_state", suggested_object_id="no_state"
    )
    await _report_missing(
        native, ["sensor.denied", "sensor.no_state", "sensor.absent", "sensor.allowed"]
    )
    after = await _until(native, "sensor.allowed")
    assert after["last_change"]["added"] == ["sensor.allowed"]
    for entity_id in ("sensor.denied", "sensor.no_state", "sensor.absent"):
        assert entity_id not in after["effective"]


async def test_a_report_over_the_ceiling_adds_nothing(
    native: Native, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(misses, "MAX_REPORTED_ADDITIONS", 2)
    ids = [f"sensor.walked_{n}" for n in range(3)]
    for entity_id in ids:
        native.core.hass.states.async_set(entity_id, "1")
    before = await _document(native)
    await _report_missing(native, ids)
    after = await _document(native)
    assert after["effective"] == before["effective"]
    await _report_missing(native, ids[:2])
    assert set(ids[:2]) <= set((await _until(native, ids[0]))["effective"])


async def test_an_excluded_entity_stays_out_and_is_not_counted(native: Native) -> None:
    native.core.hass.states.async_set("sensor.owner_excluded", "1")
    service = native.core.service
    async with service.lock:
        service.documents["lovelace"]["exclusions"] = ["sensor.owner_excluded"]
    before = await _document(native)
    await _report_missing(native, ["sensor.owner_excluded"])
    after = await _document(native)
    assert "sensor.owner_excluded" not in after["effective"]
    assert "sensor.owner_excluded" not in after["observed"]
    assert after["revision"] == before["revision"]


async def test_an_id_also_read_present_is_not_a_miss(native: Native) -> None:
    native.core.hass.states.async_set("sensor.arrived_mid_window", "1")
    before = await _document(native)
    response = await _send(
        native.client,
        _report(
            native.token,
            read=["sensor.arrived_mid_window"],
            missing=["sensor.arrived_mid_window"],
            applied=FILTERED,
        ),
    )
    assert response["success"], response
    await native.core.hass.async_block_till_done()
    after = await _document(native)
    assert after["effective"] == before["effective"]
    assert after["revision"] == before["revision"]


async def test_a_static_only_miss_reaches_a_panel_without_static_additions(
    native: Native,
) -> None:
    """A card's entity found only by static analysis is already effective, but a
    panel that takes runtime additions and not static ones never gets it until
    its miss marks the row as reported."""
    runtime_only = {"auto_static": False, "auto_runtime": True}
    before = await _document(native)
    assert "light.static" in before["static"] and "light.static" in before["effective"]
    assert "light.static" not in before["observed"]
    assert "light.static" not in planner._panel_members(
        before, runtime_only, first=False, consumed=()
    )
    await _report_missing(native, ["light.static"])
    after = await _document(native)
    assert after["observed"]["light.static"]["reported"] is True
    assert after["effective"] == before["effective"]
    assert "light.static" in planner._panel_members(
        after, runtime_only, first=False, consumed=()
    )
