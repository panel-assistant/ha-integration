"""Replay the Android analyzer corpus through stored dashboards and Core registries.

The fixture records outputs from the pinned Kotlin production caller, including its
older 64-per-source/128-total budgets. Server expansion uses 250 per source instead;
recorded pre-budget selector matches make that deliberate difference observable.
"""

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers import label_registry as lr
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import entity_filter_streamline
from custom_components.panel_assistant.entity_filter_analyzer import (
    async_analyze_dashboard,
)

_CORPUS = json.loads(
    (Path(__file__).parent / "fixtures" / "entity_filter_corpus.json").read_text()
)


def _remap_devices(value: Any, devices: dict[str, str]) -> Any:
    """Core assigns opaque device ids; preserve the fixture's target relationships."""
    if isinstance(value, list):
        return [_remap_devices(item, devices) for item in value]
    if not isinstance(value, dict):
        return value
    return {
        key: (
            [devices.get(item, item) for item in item_value]
            if key == "device_id" and isinstance(item_value, list)
            else devices.get(item_value, item_value)
            if key == "device_id" and isinstance(item_value, str)
            else _remap_devices(item_value, devices)
        )
        for key, item_value in value.items()
    }


def _populate_registries(hass: HomeAssistant, case: dict[str, Any]) -> dict[str, str]:
    """Build real registries, retaining Kotlin metadata ids and display names."""
    for row in case["floors"]:
        registry = fr.async_get(hass)
        floor = registry.async_create(row["id"])
        assert floor.floor_id == row["id"]
        registry.async_update(floor.floor_id, name=row["name"])
    for row in case["areas"]:
        area_registry = ar.async_get(hass)
        area = area_registry.async_create(row["id"], floor_id=row.get("floor_id"))
        assert area.id == row["id"]
        area_registry.async_update(area.id, name=row["name"])
    for row in case["labels"]:
        label_registry = lr.async_get(hass)
        label = label_registry.async_create(row["id"])
        assert label.label_id == row["id"]
        label_registry.async_update(label.label_id, name=row["name"])
    devices: dict[str, str] = {}
    if case["devices"]:
        entry = MockConfigEntry(domain="test")
        entry.add_to_hass(hass)
        for row in case["devices"]:
            device_registry = dr.async_get(hass)
            device = device_registry.async_get_or_create(
                config_entry_id=entry.entry_id,
                identifiers={("corpus", row["id"])},
            )
            device_registry.async_update_device(
                device.id, area_id=row.get("area_id"), labels=set(row["labels"])
            )
            devices[row["id"]] = device.id
    entity_registry = er.async_get(hass)
    for row in case["entities"]:
        domain, object_id = row["entity_id"].split(".", 1)
        entity = entity_registry.async_get_or_create(
            domain,
            "corpus",
            row["entity_id"],
            suggested_object_id=object_id,
            original_name=row.get("original_name"),
            device_id=devices.get(row.get("device_id", "")),
        )
        assert entity.entity_id == row["entity_id"]
        entity_registry.async_update_entity(
            entity.entity_id,
            area_id=row.get("area_id"),
            labels=set(row["labels"]),
        )
    for row in case["states"]:
        hass.states.async_set(row["entity_id"], row["state"], row["attributes"])
    return devices


@pytest.mark.parametrize("case", _CORPUS["cases"], ids=lambda case: case["id"])
async def test_kotlin_corpus_through_core(
    hass: HomeAssistant,
    case: dict[str, Any],
    aioclient_mock: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every Kotlin dependency survives, with additions tied to actual expansion."""
    # The retained corpus has no external Streamline files. Make that input
    # explicit at the HTTP boundary while preserving the production loader.
    origin = "http://homeassistant.local:8123"
    monkeypatch.setattr(entity_filter_streamline, "get_url", lambda *a, **k: origin)
    for path in (
        "/hacsfiles/streamline-card/streamline_templates.yaml",
        "/local/streamline-card/streamline_templates.yaml",
        "/local/community/streamline-card/streamline_templates.yaml",
    ):
        aioclient_mock.get(origin + path, status=404)
    devices = _populate_registries(hass, case)
    assert await async_setup_component(hass, "lovelace", {})
    dashboard = _remap_devices(copy.deepcopy(case["dashboard"]), devices)
    await hass.data[LOVELACE_DATA].dashboards[None].async_save(dashboard)
    result = await async_analyze_dashboard(hass, None)
    assert result.available
    expected = case["expected_kotlin"]
    baseline = set(expected["static_ids"])
    assert baseline <= result.static, f"missing Kotlin ids: {baseline - result.static}"
    known_literals = set(expected["known_literal_ids"])
    targets = set(case.get("expected_target_ids", []))
    assert known_literals | targets <= result.static
    # IDs beyond Android's old source/global budgets must still expand below 251.
    for match in expected["selector_matches"]:
        if len(match["ids"]) <= 250:
            assert set(match["ids"]) <= result.static
        else:
            assert any(
                finding.type == "broad_selector"
                and finding.view == match["view_path"]
                and finding.size == len(match["ids"])
                for finding in result.findings
            )
    expanded = set().union(*result.expansions.values()) if result.expansions else set()
    assert result.static - baseline <= expanded
    # Kotlin has UI-specific compatibility types; the server exposes generic
    # runtime coverage and opaque-expression notices at the owning view instead.
    type_map = {
        "selector-unbounded-or-dynamic": {"unbounded_selector"},
        "selector-missing-include": {"unbounded_selector"},
        "area-missing-id": {"unbounded_selector"},
        "dashboard-strategy": {"runtime_coverage"},
        "map-dynamic-enumeration": {"runtime_coverage"},
        "decluttering-template-expansion": {"runtime_coverage"},
        "button-card-limited-support": {"runtime_coverage"},
        "button-card-dynamic-features": {"runtime_coverage", "opaque_expression"},
        "kiosk_mode-dynamic-javascript": {"opaque_expression"},
        "auto-entities-seed-row-dynamic": {"runtime_coverage", "opaque_expression"},
        "auto-entities-typed-row-dynamic": {"runtime_coverage", "opaque_expression"},
        "auto-entities-options-dynamic": {"runtime_coverage", "opaque_expression"},
        "auto-entities-options-javascript": {"runtime_coverage"},
    }
    for finding in expected["findings"]:
        kinds = type_map.get(finding["presentation_code"])
        if finding["type"] == "broad_selector" and finding["candidate_count"] > 250:
            kinds = {"broad_selector"}
        if kinds:
            assert any(
                actual.type in kinds and actual.view == finding["view_path"]
                for actual in result.findings
            ), finding
    # Registry-incomplete notices concern the panel's stale snapshot; Core owns
    # the registries here. Template selectors now execute in Core, so their old
    # unconditional warning and Android payload/budget notices have no mapping.
    # Bubble/Streamline's old dashboard-wide warning becomes a card-view notice.
    for code in ("bubble-card-runtime-coverage", "streamline-runtime-coverage"):
        if any(f["presentation_code"] == code for f in expected["findings"]):
            assert any(f.type == "runtime_coverage" for f in result.findings)
