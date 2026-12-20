"""A room grid built from nested external Streamline templates keeps every room."""

from collections.abc import AsyncIterator
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant.entity_filter_analyzer import (
    async_analyze_dashboard,
)
from custom_components.panel_assistant.lovelace_adapter import async_load_dashboard

_TEMPLATE_PATH = "/local/community/streamline-card/streamline_templates.yaml"
_ROOMS = ("alpha", "beta", "gamma", "delta", "epsilon")

# Shape of a common thermostat tab: an outer template lays out one inner card per
# room in grids whose column count is itself a variable; each inner card derives
# every entity from the room name, in plain fields, sub-buttons, template
# conditions and card styles.
_TEMPLATES = """
room_climate:
  default:
    - room: alpha
  card:
    type: custom:bubble-card
    card_type: climate
    entity: 'climate.[[room]]_thermostat'
    name: '[[room]]'
    sub_button:
      - name: Openings
        entity: binary_sensor.[[room]]_window_group
        visibility:
          - condition: template
            value_template: >-
              {{ is_state('binary_sensor.[[room]]_window_group', 'on') }}
      - name: Occupancy
        icon: mdi:account-off
        entity: binary_sensor.[[room]]_occupancy_group
    styles: |-
      ${occupancy = hass.states['binary_sensor.[[room]]_occupancy_group']?.state}
room_climate_grid:
  default:
    - columns: 1
  card:
    type: vertical-stack
    cards:
      - type: custom:streamline-card
        template: room_climate
        variables:
          - room: alpha
          - climate_entity: climate.alpha_thermostat
      - type: grid
        columns: [[columns]]
        square: false
        cards:
          - type: custom:streamline-card
            template: room_climate
            variables:
              - room: beta
          - type: custom:streamline-card
            template: room_climate
            variables:
              - room: gamma
      - type: grid
        columns: [[columns]]
        square: false
        cards:
          - type: custom:streamline-card
            template: room_climate
            variables:
              - room: delta
          - type: custom:streamline-card
            template: room_climate
            variables:
              - room: epsilon
"""


def _room_ids(room: str) -> set[str]:
    return {
        f"climate.{room}_thermostat",
        f"binary_sensor.{room}_window_group",
        f"binary_sensor.{room}_occupancy_group",
    }


@pytest.fixture
async def templates_served(
    hass: HomeAssistant, socket_enabled: None
) -> AsyncIterator[None]:
    """Serve the templates on the HACS community path through the real client."""

    async def serve(request: web.Request) -> web.Response:
        if request.path != _TEMPLATE_PATH:
            return web.Response(status=404)
        return web.Response(text=_TEMPLATES)

    app = web.Application()
    app.router.add_get("/{path:.*}", serve)
    async with TestServer(app, host="127.0.0.1") as server:
        await hass.config.async_update(internal_url=str(server.make_url("/")))
        yield


async def _save(hass: HomeAssistant, config: dict[str, Any]) -> None:
    assert await async_setup_component(hass, "lovelace", {})
    await hass.data[LOVELACE_DATA].dashboards[None].async_save(config)


async def test_every_room_of_a_nested_room_grid_is_static(
    hass: HomeAssistant, templates_served: None
) -> None:
    expected = set().union(*(_room_ids(room) for room in _ROOMS))
    for entity_id in expected:
        hass.states.async_set(entity_id, "on")
    await _save(
        hass,
        {
            "views": [
                {
                    "path": "home",
                    "cards": [{"type": "tile", "entity": "climate.alpha_thermostat"}],
                },
                {
                    "path": "climate",
                    "cards": [
                        {
                            "type": "custom:streamline-card",
                            "template": "room_climate_grid",
                            "variables": {"columns": 2},
                        }
                    ],
                },
            ]
        },
    )

    loaded = await async_load_dashboard(hass, None)
    result = await async_analyze_dashboard(hass, None, loaded=loaded)

    assert result.available
    assert expected <= result.static, sorted(expected - result.static)
