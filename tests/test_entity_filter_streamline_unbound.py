"""Direct analysis requires complete captured Streamline input custody."""

from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant.entity_filter_analyzer import (
    async_analyze_dashboard,
)
from custom_components.panel_assistant.entity_filter_source import source_identity
from custom_components.panel_assistant.entity_filter_streamline import StreamlineInputs
from custom_components.panel_assistant.lovelace_adapter import LoadedDashboard


def _config(card: dict[str, Any]) -> dict[str, Any]:
    return {
        "views": [
            {
                "path": "room",
                "cards": [{"type": "tile", "entity": "light.literal"}, card],
            }
        ]
    }


async def test_direct_streamline_without_snapshot_is_unavailable(
    hass: HomeAssistant,
) -> None:
    """Inline resolution cannot certify unobserved external inputs as complete."""
    hass.states.async_set("light.literal", "off")
    hass.states.async_set("light.inline", "off")
    config = _config({"type": "custom:streamline-card", "template": "room"})
    config["streamline_templates"] = {
        "room": {"card": {"type": "tile", "entity": "light.inline"}}
    }
    loaded = LoadedDashboard("room-dashboard", config, source_identity(config))

    result = await async_analyze_dashboard(hass, "room-dashboard", loaded=loaded)

    assert not result.available
    assert not result.static
    assert not result.expansions
    assert not result.broad_expansions
    assert any(finding.type == "analysis_unavailable" for finding in result.findings)
    assert result.source is loaded.source
    assert result.streamline is None


async def test_direct_ordinary_config_keeps_legacy_snapshot_compatibility(
    hass: HomeAssistant,
) -> None:
    """Existing callers may construct ordinary dashboards without external inputs."""
    hass.states.async_set("light.literal", "off")
    config = _config({"type": "markdown", "content": "An ordinary dashboard"})
    loaded = LoadedDashboard("room-dashboard", config, source_identity(config))

    result = await async_analyze_dashboard(hass, "room-dashboard", loaded=loaded)

    assert result.available
    assert result.static == {"light.literal"}
    assert result.source is loaded.source
    assert result.streamline is None
    assert not any(
        finding.type == "analysis_unavailable" for finding in result.findings
    )


@pytest.mark.parametrize("definition", ["inline", "builtin"])
async def test_direct_complete_absent_inputs_allow_local_streamline_definitions(
    hass: HomeAssistant, definition: str
) -> None:
    """Confirmed external absence remains valid for inline and built-in templates."""
    hass.states.async_set("light.literal", "off")
    hass.states.async_set("light.resolved", "off")
    card: dict[str, Any] = {
        "type": "custom:streamline-card",
        "template": "room" if definition == "inline" else "example_tile",
        "variables": [{"entity": "light.resolved"}],
    }
    config = _config(card)
    if definition == "inline":
        config["streamline_templates"] = {
            "room": {"card": {"type": "tile", "entity": "[[entity]]"}}
        }
    inputs = StreamlineInputs({}, "a" * 64, "absent")
    loaded = LoadedDashboard("room-dashboard", config, source_identity(config), inputs)

    result = await async_analyze_dashboard(hass, "room-dashboard", loaded=loaded)

    assert result.available
    assert result.static == {"light.literal", "light.resolved"}
    assert result.source is loaded.source
    assert result.streamline is inputs
    assert not any(
        finding.type == "analysis_unavailable" for finding in result.findings
    )


async def test_direct_loaded_inputs_preserve_captured_snapshot(
    hass: HomeAssistant,
) -> None:
    """External resolution returns the exact captured input object and raw source."""
    hass.states.async_set("light.literal", "off")
    hass.states.async_set("light.external", "off")
    config = _config({"type": "custom:streamline-card", "template": "room"})
    definitions = {"room": {"card": {"type": "tile", "entity": "light.external"}}}
    inputs = StreamlineInputs(definitions, "b" * 64, "loaded")
    loaded = LoadedDashboard("room-dashboard", config, source_identity(config), inputs)

    result = await async_analyze_dashboard(hass, "room-dashboard", loaded=loaded)

    assert result.available
    assert result.static == {"light.literal", "light.external"}
    assert result.source is loaded.source
    assert result.streamline is inputs


@pytest.mark.parametrize("kind", ["streamline", "ordinary", "generated"])
async def test_direct_unavailable_inputs_withhold_publishable_memberships(
    hass: HomeAssistant, kind: str
) -> None:
    """An unavailable captured input retains its identity without a current set."""
    hass.states.async_set("light.literal", "off")
    config = (
        None
        if kind == "generated"
        else _config(
            {"type": "custom:streamline-card", "template": "room"}
            if kind == "streamline"
            else {"type": "markdown", "content": "An ordinary dashboard"}
        )
    )
    inputs = StreamlineInputs({}, "c" * 64, "unavailable", reason="http_unavailable")
    loaded = LoadedDashboard(
        "room-dashboard",
        config,
        source_identity(config) if config is not None else None,
        inputs,
    )

    result = await async_analyze_dashboard(hass, "room-dashboard", loaded=loaded)

    assert not result.available
    assert not result.static
    assert not result.expansions
    assert not result.broad_expansions
    assert any(finding.type == "analysis_unavailable" for finding in result.findings)
    assert result.source is loaded.source
    assert result.streamline is inputs
