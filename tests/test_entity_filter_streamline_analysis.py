"""Saved Core dashboards retain the external inputs used by their analysis."""

import asyncio
import copy
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant.entity_filter_analyzer import (
    AnalysisResult,
    async_analyze_dashboard,
)
from custom_components.panel_assistant.entity_filter_source import source_identity
from custom_components.panel_assistant.lovelace_adapter import (
    LoadedDashboard,
    async_load_dashboard,
)

_TEMPLATE_PATH = "/hacsfiles/streamline-card/streamline_templates.yaml"


@dataclass
class _RemoteTemplates:
    body: str | None = None
    extra_bodies: dict[str, str] = field(default_factory=dict)
    status: int = 200
    pause: bool = False
    entered: asyncio.Event = field(default_factory=asyncio.Event)
    resume: asyncio.Event = field(default_factory=asyncio.Event)


@pytest.fixture
async def remote_templates(
    hass: HomeAssistant, socket_enabled: None
) -> AsyncIterator[_RemoteTemplates]:
    """Serve the normal file route through the integration's real HTTP client."""
    remote = _RemoteTemplates()

    async def serve(request: web.Request) -> web.Response:
        body = (
            remote.body
            if request.path == _TEMPLATE_PATH
            else remote.extra_bodies.get(request.path)
        )
        if body is None:
            return web.Response(status=404)
        status = remote.status
        if remote.pause:
            remote.entered.set()
            await remote.resume.wait()
        return web.Response(text=body, status=status)

    app = web.Application()
    app.router.add_get("/{path:.*}", serve)
    async with TestServer(app, host="127.0.0.1") as server:
        await hass.config.async_update(internal_url=str(server.make_url("/")))
        try:
            yield remote
        finally:
            remote.resume.set()


async def _save(hass: HomeAssistant, config: dict[str, Any]) -> None:
    if LOVELACE_DATA not in hass.data:
        assert await async_setup_component(hass, "lovelace", {})
    await hass.data[LOVELACE_DATA].dashboards[None].async_save(config)


def _dashboard(template: str, **extra: Any) -> dict[str, Any]:
    return {
        "views": [
            {
                "path": "room",
                "cards": [{"type": "custom:streamline-card", "template": template}],
            }
        ],
        **extra,
    }


async def _load_and_analyze(
    hass: HomeAssistant,
) -> tuple[LoadedDashboard, AnalysisResult]:
    loaded = await async_load_dashboard(hass, None)
    return loaded, await async_analyze_dashboard(hass, None, loaded=loaded)


async def test_external_references_use_saved_core_source_and_existing_id_rule(
    hass: HomeAssistant, remote_templates: _RemoteTemplates
) -> None:
    hass.states.async_set("sensor.external", "1")
    remote_templates.body = """
external:
  card:
    type: entities
    entities:
      - sensor.external
      - sensor.future
"""
    config = _dashboard("external")
    await _save(hass, config)

    loaded, result = await _load_and_analyze(hass)

    assert result.available
    assert result.static == {"sensor.external"}
    assert result.candidates == {"sensor.future"}
    assert result.source == loaded.source == source_identity(config)
    assert result.streamline is loaded.streamline
    assert loaded.streamline is not None
    assert loaded.streamline.status == "loaded"
    assert loaded.streamline.dependencies[0][0] == _TEMPLATE_PATH
    assert any(
        ".expanded" in path and ids == {"sensor.external"}
        for path, ids in result.expansions.items()
    )
    assert loaded.config == config
    assert await hass.data[LOVELACE_DATA].dashboards[None].async_load(False) == config


@pytest.mark.parametrize(
    ("remote_body", "inline", "selected"),
    [
        ("unused: {card: {type: tile}}", None, "sensor.builtin"),
        (
            "example_tile: {card: {type: tile, entity: sensor.remote}}",
            None,
            "sensor.remote",
        ),
        (
            "example_tile: {card: {type: tile, entity: sensor.remote}}",
            {"example_tile": {"card": {"type": "tile", "entity": "sensor.inline"}}},
            "sensor.inline",
        ),
    ],
)
async def test_template_precedence_is_builtin_then_external_then_inline(
    hass: HomeAssistant,
    remote_templates: _RemoteTemplates,
    remote_body: str,
    inline: dict[str, Any] | None,
    selected: str,
) -> None:
    for entity_id in ("sensor.builtin", "sensor.remote", "sensor.inline"):
        hass.states.async_set(entity_id, "1")
    remote_templates.body = remote_body
    config = _dashboard("example_tile")
    config["views"][0]["cards"][0]["variables"] = [{"entity": "sensor.builtin"}]
    if inline is not None:
        config["streamline_templates"] = inline
    await _save(hass, config)

    _, result = await _load_and_analyze(hass)

    assert result.available
    assert set().union(*result.expansions.values()) == {selected}


async def test_only_invoked_external_definitions_expand_including_nested_calls(
    hass: HomeAssistant, remote_templates: _RemoteTemplates
) -> None:
    hass.states.async_set("sensor.nested", "1")
    hass.states.async_set("sensor.unused", "1")
    remote_templates.body = """
outer: !include pieces/outer.yaml
inner:
  card:
    type: tile
    entity: sensor.nested
unused:
  card:
    type: entities
    entities: [sensor.unused, sensor.unused_future]
"""
    remote_templates.extra_bodies["/hacsfiles/streamline-card/pieces/outer.yaml"] = (
        "card: {type: 'custom:streamline-card', template: inner}"
    )
    await _save(hass, _dashboard("outer"))

    loaded, result = await _load_and_analyze(hass)

    assert result.available
    assert result.static == {"sensor.nested"}
    assert not result.candidates
    assert any(".expanded.expanded" in path for path in result.expansions)
    assert loaded.streamline is not None
    assert {path for path, _digest in loaded.streamline.dependencies} == {
        _TEMPLATE_PATH,
        "/hacsfiles/streamline-card/pieces/outer.yaml",
    }


async def test_external_snapshot_resists_caller_mutation(
    hass: HomeAssistant, remote_templates: _RemoteTemplates
) -> None:
    hass.states.async_set("sensor.original", "1")
    hass.states.async_set("sensor.changed", "1")
    remote_templates.body = "external: {card: {type: tile, entity: sensor.original}}"
    config = _dashboard("external")
    await _save(hass, config)
    loaded = await async_load_dashboard(hass, None)
    assert loaded.streamline is not None
    inputs = loaded.streamline
    inputs.templates["external"]["card"]["entity"] = "sensor.changed"
    returned_config = loaded.config
    assert returned_config is not None
    returned_config["views"].clear()

    result = await async_analyze_dashboard(hass, None, loaded=loaded)

    assert result.static == {"sensor.original"}
    assert result.streamline is inputs
    assert inputs.templates["external"]["card"]["entity"] == "sensor.original"
    assert loaded.config == config
    assert result.source == source_identity(config)


async def test_paused_external_load_retains_core_c_and_then_next_pass_loads_d(
    hass: HomeAssistant, remote_templates: _RemoteTemplates
) -> None:
    hass.states.async_set("sensor.external_c", "1")
    hass.states.async_set("sensor.external_d", "1")
    config_c = _dashboard(
        "external",
        strategy={"type": "areas", "include": ["kitchen"]},
        metadata={"nested": {"value": "C"}},
    )
    expected_c = copy.deepcopy(config_c)
    config_d = _dashboard("external", metadata={"nested": {"value": "D"}})
    remote_templates.body = "external: {card: {type: tile, entity: sensor.external_c}}"
    remote_templates.pause = True
    await _save(hass, config_c)
    task = asyncio.create_task(_load_and_analyze(hass))
    try:
        await asyncio.wait_for(remote_templates.entered.wait(), 5)
        config_c["strategy"]["include"][0] = "changed"
        config_c["metadata"]["nested"]["value"] = "mutated"
        await _save(hass, config_d)
        remote_templates.body = (
            "external: {card: {type: tile, entity: sensor.external_d}}"
        )
    finally:
        remote_templates.pause = False
        remote_templates.resume.set()
        loaded_c, result_c = await task
    loaded_d, result_d = await _load_and_analyze(hass)

    assert loaded_c.config == expected_c
    assert result_c.static == {"sensor.external_c"}
    assert loaded_c.source == result_c.source == source_identity(expected_c)
    assert result_c.streamline is loaded_c.streamline
    assert loaded_d.config == config_d
    assert result_d.static == {"sensor.external_d"}
    assert loaded_d.source == result_d.source == source_identity(config_d)
    assert result_d.streamline is loaded_d.streamline
    assert loaded_c.streamline is not None and loaded_d.streamline is not None
    assert loaded_c.streamline.identity != loaded_d.streamline.identity
    assert await hass.data[LOVELACE_DATA].dashboards[None].async_load(False) == config_d


async def test_unavailable_external_inputs_make_analysis_unavailable(
    hass: HomeAssistant, remote_templates: _RemoteTemplates
) -> None:
    hass.states.async_set("sensor.inline", "1")
    remote_templates.body = "upstream failure"
    remote_templates.status = 500
    config = _dashboard(
        "inline",
        streamline_templates={
            "inline": {"card": {"type": "tile", "entity": "sensor.inline"}}
        },
    )
    await _save(hass, config)

    loaded, result = await _load_and_analyze(hass)

    assert not result.available
    assert not result.static
    assert loaded.streamline is not None
    assert loaded.streamline.status == "unavailable"
    assert result.streamline is loaded.streamline
    assert result.source == source_identity(config)
    assert any(
        finding.type == "analysis_unavailable"
        and finding.source == "dashboard.streamline_templates"
        for finding in result.findings
    )


async def test_absent_external_files_allow_inline_templates(
    hass: HomeAssistant, remote_templates: _RemoteTemplates
) -> None:
    hass.states.async_set("sensor.inline", "1")
    config = _dashboard(
        "inline",
        streamline_templates={
            "inline": {"card": {"type": "tile", "entity": "sensor.inline"}}
        },
    )
    await _save(hass, config)

    loaded, result = await _load_and_analyze(hass)

    assert result.available
    assert result.static == {"sensor.inline"}
    assert loaded.streamline is not None
    assert loaded.streamline.status == "absent"
    assert result.streamline is loaded.streamline
    assert not any(
        finding.type == "analysis_unavailable" for finding in result.findings
    )


async def test_remote_change_has_independent_identity_without_rewriting_core_source(
    hass: HomeAssistant, remote_templates: _RemoteTemplates
) -> None:
    hass.states.async_set("sensor.first", "1")
    hass.states.async_set("sensor.second", "1")
    config = _dashboard("external")
    await _save(hass, config)
    remote_templates.body = "external: {card: {type: tile, entity: sensor.first}}"
    first_loaded, first = await _load_and_analyze(hass)
    remote_templates.body = "external: {card: {type: tile, entity: sensor.second}}"

    second_loaded, second = await _load_and_analyze(hass)

    assert first.static == {"sensor.first"}
    assert second.static == {"sensor.second"}
    assert first.source == second.source == source_identity(config)
    assert first_loaded.config == second_loaded.config == config
    assert first.streamline is not None and second.streamline is not None
    assert first.streamline.identity != second.streamline.identity
    assert first.streamline.dependencies != second.streamline.dependencies
