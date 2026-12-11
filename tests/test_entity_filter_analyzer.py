"""Caller-visible coverage of the read-only dashboard entity analyzer."""

import asyncio
import threading
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers import label_registry as lr
from homeassistant.helpers.template import Template
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.entity_filter_analyzer import (
    AnalysisResult,
    async_analyze_dashboard,
)
from custom_components.panel_assistant.entity_filter_source import source_identity
from custom_components.panel_assistant.lovelace_adapter import (
    LoadedDashboard,
    async_load_dashboard,
)


async def _analyze(hass: HomeAssistant, cards: list[dict[str, Any]]) -> AnalysisResult:
    """Store a dashboard through the same Core API used by the UI."""
    if LOVELACE_DATA not in hass.data:
        assert await async_setup_component(hass, "lovelace", {})
    await (
        hass.data[LOVELACE_DATA]
        .dashboards[None]
        .async_save({"views": [{"path": "room", "cards": cards}]})
    )
    return await async_analyze_dashboard(hass, None)


def _auto(include: Any, exclude: Any = None) -> dict[str, Any]:
    filters = {"include": include}
    if exclude is not None:
        filters["exclude"] = exclude
    return {"type": "custom:auto-entities", "filter": filters}


async def test_literals_existing_states_stateless_registry_and_candidates(
    hass: HomeAssistant,
) -> None:
    """Explicit ids cover states and stateless entries, retaining unknown candidates."""
    hass.states.async_set("light.kitchen", "off")
    entry = er.async_get(hass).async_get_or_create(
        "sensor", "test", "offline", suggested_object_id="offline"
    )
    result = await _analyze(
        hass,
        [
            {
                "type": "markdown",
                "content": f"LIGHT.KITCHEN {entry.entity_id} sensor.future",
            }
        ],
    )
    assert result.available
    assert result.static == {"light.kitchen", entry.entity_id}
    assert result.candidates == {"sensor.future"}
    assert not result.findings


async def test_only_whole_valid_bounded_ids_escape(hass: HomeAssistant) -> None:
    """Pseudo objects, dotless strings and overlong ids never reach either set."""
    longest = "sensor." + "x" * 248
    too_long = longest + "x"
    result = await _analyze(
        hass,
        [
            {
                "type": "markdown",
                "content": f"{longest} {too_long} variables.card hass.states dotless",
            }
        ],
    )
    assert result.static == set()
    assert result.candidates == {longest}


@pytest.mark.parametrize("value", ["sensor.future", ["sensor.future", "sensor.later"]])
async def test_exact_auto_entities_includes_retain_unknown_candidates(
    hass: HomeAssistant, value: Any
) -> None:
    """Exact include references remain reviewable before those entities exist."""
    result = await _analyze(hass, [_auto([{"entity_id": value}])])
    expected = {value} if isinstance(value, str) else set(value)
    assert result.available
    assert result.static == set()
    assert result.candidates == expected


@pytest.mark.parametrize("value", ["sensor.offline", ["sensor.offline", "sensor.*"]])
async def test_exact_auto_entities_includes_cover_registered_stateless_ids(
    hass: HomeAssistant, value: Any
) -> None:
    """Exact registry references survive; patterns do not invent offline members."""
    for name in ("offline", "other"):
        er.async_get(hass).async_get_or_create(
            "sensor", "test", name, suggested_object_id=name
        )
    hass.states.async_set("sensor.online", "0")
    result = await _analyze(hass, [_auto([{"entity_id": value, "state": "on"}])])
    expected = {"sensor.offline"}
    if isinstance(value, list):
        expected.add("sensor.online")
    assert result.static == expected
    assert not result.candidates
    assert set().union(*result.expansions.values()) == expected


async def test_auto_entities_patterns_do_not_invent_literal_candidates(
    hass: HomeAssistant,
) -> None:
    """Wildcard and regex selectors remain patterns even with literal-looking text."""
    result = await _analyze(
        hass,
        [_auto([{"entity_id": "sensor.future*"}, {"entity_id": "/sensor.later/"}])],
    )
    assert not result.static
    assert not result.candidates


async def test_exact_auto_entities_excludes_registered_stateless_ids(
    hass: HomeAssistant,
) -> None:
    """Known exact include IDs still pass through selector exclusions."""
    entity = er.async_get(hass).async_get_or_create(
        "sensor", "test", "offline", suggested_object_id="offline"
    )
    result = await _analyze(
        hass,
        [_auto([{"entity_id": entity.entity_id}], [{"entity_id": entity.entity_id}])],
    )
    assert not result.static
    assert not result.candidates


@pytest.mark.parametrize("length", [160, 161, 255, 256])
@pytest.mark.parametrize("source", ["state", "registry"])
@pytest.mark.parametrize("as_list", [False, True])
async def test_exact_auto_entities_known_id_length_boundaries(
    hass: HomeAssistant, length: int, source: str, as_list: bool
) -> None:
    """Exact known IDs use the panel ID bound rather than the pattern budget."""
    entity_id = "sensor." + "x" * (length - len("sensor."))
    if source == "state":
        hass.states.async_set(entity_id, "0")
        assert hass.states.get(entity_id) is not None
    else:
        entry = er.async_get(hass).async_get_or_create(
            "sensor", "test", entity_id, suggested_object_id=entity_id.split(".", 1)[1]
        )
        # Core truncates registry suggestions to255; the overlong reference
        # must not accidentally select that registered prefix.
        assert entry.entity_id == entity_id[:255]
    value = [entity_id] if as_list else entity_id
    result = await _analyze(hass, [_auto([{"entity_id": value}])])
    expected = {entity_id} if length <= 255 else set()
    assert result.available
    assert result.static == expected
    assert not result.candidates
    assert set().union(*result.expansions.values()) == expected
    if expected:
        assert not result.findings


@pytest.mark.parametrize("length", [160, 161, 255, 256])
@pytest.mark.parametrize("as_list", [False, True])
async def test_exact_auto_entities_candidate_length_boundaries(
    hass: HomeAssistant, length: int, as_list: bool
) -> None:
    """Unknown exact IDs remain candidates only through the panel ID limit."""
    entity_id = "sensor." + "x" * (length - len("sensor."))
    value = [entity_id] if as_list else entity_id
    result = await _analyze(hass, [_auto([{"entity_id": value}])])
    assert not result.static
    assert result.candidates == ({entity_id} if length <= 255 else set())
    if length <= 255:
        assert not result.findings


@pytest.mark.parametrize("length", [160, 161])
@pytest.mark.parametrize("kind", ["wildcard", "regex"])
async def test_auto_entities_pattern_length_boundaries(
    hass: HomeAssistant, length: int, kind: str
) -> None:
    """Regex and wildcard inputs keep their separate160-character budget."""
    overhead = 2 if kind == "regex" else 1
    entity_id = "sensor." + "x" * (length - len("sensor.") - overhead)
    hass.states.async_set(entity_id, "0")
    pattern = f"/{entity_id}/" if kind == "regex" else entity_id + "*"
    result = await _analyze(hass, [_auto([{"entity_id": pattern}])])
    assert len(pattern) == length
    assert result.static == ({entity_id} if length == 160 else set())
    assert not result.candidates
    assert bool(result.findings) == (length == 161)


@pytest.mark.parametrize(
    "target_kind", ["device_id", "area_id", "floor_id", "label_id"]
)
async def test_real_core_targets_include_stateless_registry_entities(
    hass: HomeAssistant, target_kind: str
) -> None:
    """Core device, area, floor and label targeting includes registered offline ids."""
    config_entry = MockConfigEntry(domain="test")
    config_entry.add_to_hass(hass)
    label = lr.async_get(hass).async_create("Evening")
    floor = fr.async_get(hass).async_create("Downstairs")
    area = ar.async_get(hass).async_create("Kitchen", floor_id=floor.floor_id)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=config_entry.entry_id, identifiers={("test", "kitchen")}
    )
    dr.async_get(hass).async_update_device(device.id, area_id=area.id)
    entity = er.async_get(hass).async_get_or_create(
        "light", "test", "offline", suggested_object_id="offline", device_id=device.id
    )
    er.async_get(hass).async_update_entity(entity.entity_id, labels={label.label_id})
    target_id = {
        "device_id": device.id,
        "area_id": area.id,
        "floor_id": floor.floor_id,
        "label_id": label.label_id,
    }[target_kind]
    result = await _analyze(
        hass, [{"type": "button", "tap_action": {"target": {target_kind: target_id}}}]
    )
    assert result.available
    assert result.static == {entity.entity_id}
    assert any(entity.entity_id in ids for ids in result.expansions.values())


async def test_registry_snapshot_avoids_deprecated_mapping_lookups(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Metadata selectors do not trigger Core's costly deprecated lookup reporter."""
    config_entry = MockConfigEntry(domain="test")
    config_entry.add_to_hass(hass)
    label = lr.async_get(hass).async_create("Evening")
    floor = fr.async_get(hass).async_create("Downstairs")
    area = ar.async_get(hass).async_create("Kitchen", floor_id=floor.floor_id)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=config_entry.entry_id, identifiers={("test", "kitchen")}
    )
    dr.async_get(hass).async_update_device(
        device.id, area_id=area.id, labels={label.label_id}
    )
    entity = er.async_get(hass).async_get_or_create(
        "light", "test", "offline", suggested_object_id="offline", device_id=device.id
    )

    def reject_deprecated_lookup(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("analyzer invoked deprecated device registry lookup")

    monkeypatch.setattr(dr, "report_usage", reject_deprecated_lookup)
    result = await _analyze(
        hass,
        [_auto([{"area": "Kitchen"}, {"floor": "Downstairs"}, {"label": "Evening"}])],
    )
    assert result.available
    assert result.static == {entity.entity_id}
    assert len(result.expansions) == 3
    assert all(ids == {entity.entity_id} for ids in result.expansions.values())
    assert not result.candidates
    assert not result.findings


@pytest.mark.skipif(
    not hasattr(dr.DeviceRegistry, "async_get_or_create_child"),
    reason="child devices arrived in Core 2026.11",
)
@pytest.mark.parametrize("selector", ["area", "floor"])
async def test_child_device_entities_take_their_parent_area(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, selector: str
) -> None:
    """A child device with no area of its own sits in its parent's area.

    Shelly outputs are child devices from Core 2026.12 (#189783).
    """
    config_entry = MockConfigEntry(domain="test")
    config_entry.add_to_hass(hass)
    floor = fr.async_get(hass).async_create("Downstairs")
    area = ar.async_get(hass).async_create("Kitchen", floor_id=floor.floor_id)
    devices = dr.async_get(hass)
    parent = devices.async_get_or_create(
        config_entry_id=config_entry.entry_id, identifiers={("test", "relay")}
    )
    devices.async_update_device(parent.id, area_id=area.id)
    child = devices.async_get_or_create_child(
        config_entry_id=config_entry.entry_id,
        identifiers={("test", "relay-output-1")},
        parent_device_id=parent.id,
    )
    assert child.area_id is None
    entity = er.async_get(hass).async_get_or_create(
        "switch", "test", "output", suggested_object_id="output", device_id=child.id
    )

    def reject_deprecated_lookup(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("analyzer read a device-only attribute of a child")

    monkeypatch.setattr(dr, "report_usage", reject_deprecated_lookup)
    name = {"area": "Kitchen", "floor": "Downstairs"}[selector]
    result = await _analyze(hass, [_auto([{selector: name}])])
    assert result.static == {entity.entity_id}


@pytest.mark.parametrize("selector", ["area", "floor", "label"])
async def test_registry_selectors_use_real_names_and_stateless_entries(
    hass: HomeAssistant, selector: str
) -> None:
    """Structural selector names resolve Core registry metadata without a state."""
    label = lr.async_get(hass).async_create("Evening")
    floor = fr.async_get(hass).async_create("Downstairs")
    area = ar.async_get(hass).async_create("Kitchen", floor_id=floor.floor_id)
    entity = er.async_get(hass).async_get_or_create(
        "light", "test", "offline", suggested_object_id="offline"
    )
    er.async_get(hass).async_update_entity(
        entity.entity_id, area_id=area.id, labels={label.label_id}
    )
    name = {"area": "Kitchen", "floor": "Downstairs", "label": "Evening"}[selector]
    result = await _analyze(hass, [_auto([{selector: name}])])
    assert result.static == {entity.entity_id}


async def test_runtime_include_and_exclude_do_not_shrink_structural_coverage(
    hass: HomeAssistant,
) -> None:
    """Current state and state-dependent excludes cannot hide a future member."""
    hass.states.async_set("light.kitchen", "off")
    hass.states.async_set("light.hall", "on")
    result = await _analyze(
        hass,
        [
            _auto(
                [{"domain": "light", "state": "on"}],
                [{"domain": "light", "state": "off"}],
            )
        ],
    )
    assert result.static == {"light.kitchen", "light.hall"}


async def test_exact_exclude_does_not_remove_other_literal_references(
    hass: HomeAssistant,
) -> None:
    """A bounded selector exclusion does not erase a separately referenced entity."""
    for name in ("kitchen", "hall", "bedroom"):
        hass.states.async_set(f"light.{name}", "on")
    result = await _analyze(
        hass,
        [
            _auto([{"domain": "light"}], [{"entity_id": "light.hall"}]),
            {"type": "entity", "entity": "light.hall"},
        ],
    )
    assert result.static == {"light.kitchen", "light.hall", "light.bedroom"}
    assert set().union(*result.expansions.values()) == {
        "light.kitchen",
        "light.bedroom",
    }


@pytest.mark.parametrize("count", [250, 251])
@pytest.mark.parametrize("selector", ["domain", "entity_id"])
async def test_selector_expansion_boundary(
    hass: HomeAssistant, count: int, selector: str
) -> None:
    """Each selector expands at 250 and becomes a finding at 251."""
    ids = {f"sensor.value_{i}" for i in range(count)}
    for entity_id in ids:
        hass.states.async_set(entity_id, "0")
    rule = {selector: "sensor" if selector == "domain" else sorted(ids)}
    result = await _analyze(hass, [_auto([rule])])
    assert result.available
    if count == 250:
        assert result.static == ids
        assert not result.findings
    else:
        assert not result.static
        (finding,) = result.findings
        assert (finding.type, finding.view, finding.size, finding.limit) == (
            "broad_selector",
            "room",
            251,
            250,
        )


async def test_expansion_limit_is_per_source_not_whole_dashboard(
    hass: HomeAssistant,
) -> None:
    ids = {f"{domain}.value_{i}" for domain in ("sensor", "light") for i in range(250)}
    for entity_id in ids:
        hass.states.async_set(entity_id, "0")
    result = await _analyze(hass, [_auto([{"domain": "sensor"}, {"domain": "light"}])])
    assert result.static == ids
    assert not result.findings


@pytest.mark.parametrize("count", [250, 251])
async def test_template_expansion_boundary(hass: HomeAssistant, count: int) -> None:
    ids = {f"sensor.value_{i}" for i in range(count)}
    for entity_id in ids:
        hass.states.async_set(entity_id, "0")
    result = await _analyze(
        hass,
        [
            {
                "type": "custom:auto-entities",
                "filter": {
                    "template": (
                        "{{ states.sensor | map(attribute='entity_id') | list }}"
                    )
                },
            }
        ],
    )
    assert result.available
    if count == 250:
        assert result.static == ids
        assert not result.findings
    else:
        assert not result.static
        (finding,) = result.findings
        assert (finding.type, finding.view, finding.size, finding.limit) == (
            "broad_template",
            "room",
            251,
            250,
        )


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("{{ states.sensor | map(attribute='entity_id') | list }}", {"sensor.reading"}),
        ("{{ ['light.constructed'] }}", {"light.constructed"}),
    ],
)
async def test_real_templates_cover_domain_reads_and_returned_ids(
    hass: HomeAssistant, template: str, expected: set[str]
) -> None:
    """Core dependency tracking and rendered ids both contribute to coverage."""
    hass.states.async_set("sensor.reading", "10")
    hass.states.async_set("light.constructed", "off")
    result = await _analyze(
        hass, [{"type": "custom:auto-entities", "filter": {"template": template}}]
    )
    assert result.static == expected
    assert not result.findings


@pytest.mark.parametrize(
    ("template", "finding_type"),
    [("{{ states | list }}", "template_all_states"), ("{{ 1 / 0 }}", "template_error")],
)
async def test_real_template_broad_reads_and_errors_are_findings(
    hass: HomeAssistant, template: str, finding_type: str
) -> None:
    hass.states.async_set("sensor.reading", "10")
    result = await _analyze(
        hass, [{"type": "custom:auto-entities", "filter": {"template": template}}]
    )
    assert result.available
    assert not result.static
    (finding,) = result.findings
    assert (finding.type, finding.view) == (finding_type, "room")


async def test_template_timeout_is_attributed_to_its_view(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        Template, "async_render_will_timeout", AsyncMock(return_value=True)
    )
    result = await _analyze(
        hass,
        [
            {
                "type": "custom:auto-entities",
                "filter": {"template": "{{ ['sensor.reading'] }}"},
            }
        ],
    )
    assert result.available
    assert not result.static
    (finding,) = result.findings
    assert (finding.type, finding.view) == ("template_timeout", "room")


async def test_result_above_panel_limit_is_unavailable(hass: HomeAssistant) -> None:
    """An oversized replacement never silently drops ids to fit the wire limit."""
    ids = [f"sensor.value_{i}" for i in range(50_001)]
    for entity_id in ids:
        hass.states.async_set(entity_id, "0")
    result = await _analyze(hass, [{"type": "entities", "entities": ids}])
    assert not result.available
    assert not result.static
    (finding,) = result.findings
    assert (finding.type, finding.size, finding.limit) == (
        "result_limit",
        50_001,
        50_000,
    )


async def test_missing_lovelace_layout_is_unavailable(hass: HomeAssistant) -> None:
    result = await async_analyze_dashboard(hass, None)
    assert not result.available
    assert not result.static
    (finding,) = result.findings
    assert finding.type == "analysis_unavailable"


async def test_dashboard_scan_runs_outside_event_loop(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Observe the executor boundary without depending on private walker names."""
    event_loop_thread = threading.get_ident()
    scan_threads: list[int] = []
    executor = hass.async_add_executor_job

    async def observe(target: Callable[..., Any], *args: Any) -> Any:
        if args and isinstance(args[0], dict) and "views" in args[0]:

            def run() -> Any:
                scan_threads.append(threading.get_ident())
                return target(*args)

            return await executor(run)
        return await executor(target, *args)

    monkeypatch.setattr(hass, "async_add_executor_job", observe)
    hass.states.async_set("light.kitchen", "off")
    result = await _analyze(hass, [{"type": "entity", "entity": "light.kitchen"}])
    assert result.static == {"light.kitchen"}
    assert scan_threads and all(thread != event_loop_thread for thread in scan_threads)


@pytest.mark.parametrize("preloaded", [False, True])
@pytest.mark.parametrize("strategy", [False, True])
async def test_saved_source_and_ids_survive_concurrent_save(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    preloaded: bool,
    strategy: bool,
) -> None:
    """A paused C analysis stays bound to C; only the next pass can use saved D."""
    assert await async_setup_component(hass, "lovelace", {})
    loader = hass.data[LOVELACE_DATA].dashboards[None]
    for entity_id in ("light.kitchen", "light.bedroom", "light.mutated"):
        hass.states.async_set(entity_id, "off")
    config_c = {"views": [{"cards": [{"type": "entity", "entity": "light.kitchen"}]}]}
    if strategy:
        config_c["strategy"] = {"type": "areas", "include": ["kitchen"]}
    config_d = {"views": [{"cards": [{"type": "entity", "entity": "light.bedroom"}]}]}
    if strategy:
        config_d["strategy"] = {"type": "areas", "include": ["bedroom"]}
    identity_c, identity_d = source_identity(config_c), source_identity(config_d)
    assert identity_c is not None and identity_d is not None
    assert identity_c != identity_d
    await loader.async_save(config_c)
    loaded = await async_load_dashboard(hass, None) if preloaded else None
    if loaded is not None:
        # A caller can edit a returned nested copy even before analysis starts.
        exposed = loaded.config
        assert exposed is not None
        exposed["views"][0]["cards"][0]["entity"] = "light.mutated"
    load = AsyncMock(wraps=loader.async_load)
    monkeypatch.setattr(loader, "async_load", load)
    captured, resume = asyncio.Event(), asyncio.Event()
    executor = hass.async_add_executor_job

    async def pause(target: Callable[..., Any], *args: Any) -> Any:
        if args and isinstance(args[0], dict) and "views" in args[0]:
            captured.set()
            await resume.wait()
        return await executor(target, *args)

    monkeypatch.setattr(hass, "async_add_executor_job", pause)
    task = asyncio.create_task(async_analyze_dashboard(hass, None, loaded=loaded))
    try:
        await asyncio.wait_for(captured.wait(), 5)
        config_c["views"][0]["cards"][0]["entity"] = "light.mutated"
        await loader.async_save(config_d)
        if loaded is not None:
            exposed = loaded.config
            assert exposed is not None
            exposed["views"][0]["cards"].clear()
    finally:
        resume.set()
    result_c = await task
    assert result_c.available
    assert result_c.static == {"light.kitchen"}
    assert result_c.source == identity_c
    if loaded is not None:
        assert result_c.source is loaded.source
    assert load.await_count == (0 if preloaded else 1)
    if strategy:
        assert any(f.reason == "dashboard strategy" for f in result_c.findings)
    result_d = await async_analyze_dashboard(hass, None)
    assert result_d.static == {"light.bedroom"}
    assert result_d.source == identity_d
    assert load.await_count == (1 if preloaded else 2)


async def test_source_binding_is_optional_for_existing_callers(
    hass: HomeAssistant,
) -> None:
    """An unbound constructed source remains unbound, even if its IDs are usable."""
    hass.states.async_set("light.kitchen", "off")
    loaded = LoadedDashboard(
        "room-dashboard", {"views": [{"cards": [{"entity": "light.kitchen"}]}]}
    )
    result = await async_analyze_dashboard(hass, "room-dashboard", loaded=loaded)
    assert result.static == {"light.kitchen"}
    assert result.source is None
    automatic = await async_analyze_dashboard(
        hass, None, loaded=LoadedDashboard(None, None)
    )
    assert automatic.available
    assert automatic.source is None
