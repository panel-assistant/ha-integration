"""Conservative selector behavior at rejected-constraint boundaries."""

from typing import Any

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers import label_registry as lr
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant.entity_filter_analyzer import (
    AnalysisResult,
    async_analyze_dashboard,
)


async def _analyze(
    hass: HomeAssistant, include: dict[str, Any], exclude: dict[str, Any] | None = None
) -> AnalysisResult:
    assert await async_setup_component(hass, "lovelace", {})
    filters = {"include": [include]}
    if exclude is not None:
        filters["exclude"] = [exclude]
    await (
        hass.data[LOVELACE_DATA]
        .dashboards[None]
        .async_save(
            {
                "views": [
                    {
                        "path": "room",
                        "cards": [{"type": "custom:auto-entities", "filter": filters}],
                    }
                ]
            }
        )
    )
    return await async_analyze_dashboard(hass, None)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("entity_id", "sensor." + "x" * 249),
        ("entity_id", "sensor." + "x" * 153 + "*"),
        ("name", "x" * 161),
        ("name", ["Kitchen"]),
        ("area", "x" * 161),
        ("area", " "),
        ("area", "Kitchen\n"),
        ("area_id", "Kitchen Area"),
        ("floor_id", "Floor Name"),
        ("label_id", "Label Name"),
    ],
)
async def test_rejected_constraint_keeps_independent_domain_superset(
    hass: HomeAssistant, key: str, value: Any
) -> None:
    """Unsupported syntax must broaden coverage rather than silently narrow it."""
    hass.states.async_set("sensor.one", "0", {"friendly_name": "Kitchen"})
    hass.states.async_set("sensor.two", "0", {"friendly_name": "Bedroom"})
    result = await _analyze(hass, {"domain": "sensor", key: value})
    assert result.static == {"sensor.one", "sensor.two"}


async def test_rejected_registry_constraint_still_includes_stateless_entries(
    hass: HomeAssistant,
) -> None:
    """Registry selectors retain their universe when an invalid bound is dropped."""
    entity = er.async_get(hass).async_get_or_create(
        "sensor", "test", "offline", suggested_object_id="offline"
    )
    hass.states.async_set("sensor.one", "0")
    result = await _analyze(hass, {"domain": "sensor", "area": "*"})
    assert result.static == {"sensor.one", entity.entity_id}


async def test_wildcard_exclusion_matches_the_whole_id(hass: HomeAssistant) -> None:
    """A suffix match cannot remove an entity outside a wildcard exclusion."""
    hass.states.async_set("xsensorxfoo.two", "0")
    result = await _analyze(
        hass, {"domain": "xsensorxfoo"}, {"entity_id": "sensor.foo*"}
    )
    assert result.static == {"xsensorxfoo.two"}


@pytest.mark.parametrize("invalid", ["*", "{{ dynamic_domain }}"])
async def test_domain_alternatives_retain_each_valid_bound(
    hass: HomeAssistant, invalid: str
) -> None:
    """Rejected alternatives cannot erase the other supported domain bound."""
    hass.states.async_set("sensor.one", "0")
    hass.states.async_set("light.one", "off")
    result = await _analyze(hass, {"domain": ["sensor", invalid]})
    assert result.static == {"sensor.one"}


async def test_registry_alternatives_retain_each_valid_bound(
    hass: HomeAssistant,
) -> None:
    area = ar.async_get(hass).async_create("Kitchen")
    entity = er.async_get(hass).async_get_or_create(
        "sensor", "test", "offline", suggested_object_id="offline"
    )
    er.async_get(hass).async_update_entity(entity.entity_id, area_id=area.id)
    result = await _analyze(hass, {"area": ["Kitchen", "*"]})
    assert result.static == {entity.entity_id}


async def test_template_generated_map_people_include_zone_dependencies(
    hass: HomeAssistant,
) -> None:
    """Server-generated map rows have the same zone dependency as structural rows."""
    hass.states.async_set("person.alex", "home")
    hass.states.async_set("zone.home", "1")
    assert await async_setup_component(hass, "lovelace", {})
    await (
        hass.data[LOVELACE_DATA]
        .dashboards[None]
        .async_save(
            {
                "views": [
                    {
                        "path": "room",
                        "cards": [
                            {
                                "type": "custom:auto-entities",
                                "filter": {"template": "{{ ['person.alex'] }}"},
                                "card": {"type": "map"},
                            }
                        ],
                    }
                ]
            }
        )
    )
    result = await async_analyze_dashboard(hass, None)
    assert result.static == {"person.alex", "zone.home"}


async def test_area_only_label_exclusion_retains_required_entity(
    hass: HomeAssistant,
) -> None:
    """Area label inheritance can broaden includes but cannot prove an exclusion."""
    label = lr.async_get(hass).async_create("Evening")
    area = ar.async_get(hass).async_create("Kitchen", labels={label.label_id})
    entity = er.async_get(hass).async_get_or_create(
        "light", "test", "kitchen", suggested_object_id="kitchen"
    )
    er.async_get(hass).async_update_entity(entity.entity_id, area_id=area.id)
    hass.states.async_set(entity.entity_id, "off")
    result = await _analyze(hass, {"domain": "light"}, {"label": "Evening"})
    assert result.available
    assert result.static == {entity.entity_id}
    assert any(
        finding.type == "unbounded_selector"
        and finding.view == "room"
        and finding.source.endswith(".filter.exclude[0]")
        for finding in result.findings
    )


@pytest.mark.parametrize("selector", ["area", "floor", "label"])
async def test_folded_registry_name_is_not_an_exact_exclusion(
    hass: HomeAssistant, selector: str
) -> None:
    """Case-insensitive include aliases must not silently remove dependencies."""
    label = lr.async_get(hass).async_create("Evening")
    floor = fr.async_get(hass).async_create("Downstairs")
    area = ar.async_get(hass).async_create("Kitchen", floor_id=floor.floor_id)
    entity = er.async_get(hass).async_get_or_create(
        "light", "test", "kitchen", suggested_object_id="kitchen"
    )
    er.async_get(hass).async_update_entity(
        entity.entity_id, area_id=area.id, labels={label.label_id}
    )
    hass.states.async_set(entity.entity_id, "off")
    name = {"area": "KITCHEN", "floor": "DOWNSTAIRS", "label": "EVENING"}[selector]
    result = await _analyze(hass, {"domain": "light"}, {selector: name})
    assert result.static == {entity.entity_id}
    assert any(
        finding.type == "unbounded_selector"
        and finding.view == "room"
        and finding.source.endswith(".filter.exclude[0]")
        for finding in result.findings
    )


@pytest.mark.parametrize(
    "exclude",
    [
        {"domain": "LIGHT"},
        {"entity_id": "LIGHT.KITCHEN"},
        {"domain": ["light"]},
        {"entity_id": ["light.kitchen"]},
        {"name": "Kitchen"},
    ],
)
async def test_normalized_selector_superset_is_not_an_exact_exclusion(
    hass: HomeAssistant, exclude: dict[str, Any]
) -> None:
    """Include normalization and registry name fallbacks cannot prove subtraction."""
    entity = er.async_get(hass).async_get_or_create(
        "light",
        "test",
        "kitchen",
        suggested_object_id="kitchen",
        original_name="Kitchen",
    )
    hass.states.async_set(entity.entity_id, "off")
    result = await _analyze(hass, {"domain": "light"}, exclude)
    assert result.static == {entity.entity_id}
    assert any(
        finding.type == "unbounded_selector"
        and finding.view == "room"
        and finding.source.endswith(".filter.exclude[0]")
        for finding in result.findings
    )


@pytest.mark.parametrize("exclude", [["light.kitchen"], {"entity_id": "light.kitchen"}])
async def test_unsupported_exclude_row_shape_retains_dependencies(
    hass: HomeAssistant, exclude: Any
) -> None:
    """Only upstream-shaped rule dictionaries in an exclude list can subtract."""
    hass.states.async_set("light.kitchen", "off")
    assert await async_setup_component(hass, "lovelace", {})
    await (
        hass.data[LOVELACE_DATA]
        .dashboards[None]
        .async_save(
            {
                "views": [
                    {
                        "path": "room",
                        "cards": [
                            {
                                "type": "custom:auto-entities",
                                "filter": {
                                    "include": [{"domain": "light"}],
                                    "exclude": exclude,
                                },
                            }
                        ],
                    }
                ]
            }
        )
    )
    result = await async_analyze_dashboard(hass, None)
    assert result.static == {"light.kitchen"}
    assert any(
        finding.type == "unbounded_selector"
        and finding.view == "room"
        and finding.source.endswith(".filter.exclude[0]")
        for finding in result.findings
    )
