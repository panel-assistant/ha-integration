"""Approval candidates remain distinct from automatic static analysis."""

from dataclasses import asdict, replace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant import entity_filter_analyzer as analyzer
from tests.test_entity_filter_analyzer import _analyze, _auto


async def test_broad_candidates_have_stable_source_ids_without_automatic_membership(
    hass: HomeAssistant,
) -> None:
    """Two broad selectors in one view stay separately reviewable across sizes."""
    sensors = {f"sensor.value_{index}" for index in range(251)}
    lights = {f"light.value_{index}" for index in range(251)}
    for entity_id in sensors | lights | {"binary_sensor.literal"}:
        hass.states.async_set(entity_id, "on")
    cards = [
        {"type": "markdown", "content": "binary_sensor.literal"},
        _auto([{"domain": "sensor"}, {"domain": "light"}]),
    ]
    result = await _analyze(hass, cards)
    assert result.available
    assert result.static == {"binary_sensor.literal"}
    assert len(result.findings) == 2
    first = result.findings[0]
    first_id, second_id = map(analyzer.finding_id, result.findings)
    assert len(first_id) == 64 and len(second_id) == 64 and first_id != second_id
    assert result.broad_expansions == {
        first_id: sensors,
        second_id: lights,
    }
    assert result.source is not None
    assert analyzer.finding_id(asdict(first)) == first_id
    assert analyzer.finding_id(replace(first, size=999, limit=10)) == first_id
    for field in ("type", "view", "source", "reason"):
        assert analyzer.finding_id(replace(first, **{field: "different"})) != first_id

    hass.states.async_set("sensor.new_member", "on")
    larger = await _analyze(hass, cards)
    assert analyzer.finding_id(larger.findings[0]) == first_id
    assert larger.broad_expansions[first_id] == sensors | {"sensor.new_member"}
    assert larger.source == result.source
    assert larger.static == result.static


async def test_aggregate_broad_budget_never_partially_admits_or_evicts_earlier_sources(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Separate sources count duplicate members and reject whole later maps."""
    monkeypatch.setattr(analyzer, "MAX_ENTITY_IDS", 502)
    sensors = {f"sensor.value_{index}" for index in range(251)}
    for entity_id in sensors:
        hass.states.async_set(entity_id, "on")
    result = await _analyze(
        hass,
        [_auto([{"domain": "sensor"}, {"domain": "sensor"}, {"domain": "sensor"}])],
    )
    assert result.available
    assert result.static == set()
    assert len(result.findings) == 3
    keys = list(map(analyzer.finding_id, result.findings))
    assert len(set(keys)) == 3
    assert result.broad_expansions == {keys[0]: sensors, keys[1]: sensors}
    assert keys[2] not in result.broad_expansions
    assert all(finding.size == 251 for finding in result.findings)


async def test_individual_broad_map_over_budget_stays_unacceptable(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(analyzer, "MAX_ENTITY_IDS", 251)
    for index in range(252):
        hass.states.async_set(f"sensor.value_{index}", "on")
    result = await _analyze(hass, [_auto([{"domain": "sensor"}])])
    assert result.available
    assert result.static == set()
    assert len(result.findings) == 1
    assert result.findings[0].type == "broad_selector"
    assert result.findings[0].size == 252
    assert result.broad_expansions == {}


@pytest.mark.parametrize(
    ("filters", "kind"),
    [
        ({"include": [{"state": "on"}]}, "unbounded_selector"),
        (
            {"template": "{{ states.sensor | map(attribute='entity_id') | list }}"},
            "broad_template",
        ),
        ({"template": "{{ states | list }}"}, "template_all_states"),
        ({"template": "{{ 1 / 0 }}"}, "template_error"),
    ],
)
async def test_nonfinite_or_nonselector_findings_are_not_approval_candidates(
    hass: HomeAssistant, filters: dict, kind: str
) -> None:
    for index in range(251):
        hass.states.async_set(f"sensor.value_{index}", "on")
    result = await _analyze(hass, [{"type": "custom:auto-entities", "filter": filters}])
    assert result.available
    assert result.static == set()
    assert {finding.type for finding in result.findings} == {kind}
    assert result.broad_expansions == {}
