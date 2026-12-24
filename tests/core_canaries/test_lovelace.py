"""The private parts of Home Assistant's dashboards, and of analysing them."""

from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import async_capture_events
from pytest_homeassistant_custom_component.typing import (
    MockHAClientWebSocket,
    WebSocketGenerator,
)

from custom_components.panel_assistant import entity_filter_analyzer
from custom_components.panel_assistant.entity_filter_analyzer import (
    async_analyze_dashboard,
)
from custom_components.panel_assistant.lovelace_adapter import (
    LoadedDashboard,
    async_list_dashboards,
    async_load_dashboard,
    dashboard_registry,
)

from . import core_part

CONFIG = {"views": [{"title": "Attic", "cards": []}]}


async def _command(client: MockHAClientWebSocket, command: str, **data: Any) -> None:
    await client.send_json_auto_id({"type": f"lovelace/{command}", **data})
    response = await client.receive_json()
    assert response["success"], response


@pytest.fixture
async def client(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator
) -> MockHAClientWebSocket:
    """An owner's browser, with one dashboard of its own at wall-panel."""
    assert await async_setup_component(hass, "lovelace", {})
    client = await hass_ws_client(hass)
    await _command(
        client, "dashboards/create", url_path="wall-panel", title="Wall", mode="storage"
    )
    return client


async def test_dashboards_are_listed_with_their_details(
    hass: HomeAssistant, client: MockHAClientWebSocket
) -> None:
    with core_part(
        "lovelace.const.LOVELACE_DATA dashboards",
        used_in="lovelace_adapter.py, voice_commands.py",
        owners_lose="all of Panel Assistant, which does not start; if only what it"
        " holds changes, Entity filters, and choosing or speaking a dashboard to open",
    ):
        from homeassistant.components.lovelace.const import LOVELACE_DATA

        listed = await async_list_dashboards(hass)
        assert {"dashboard": "wall-panel", "title": "Wall"} in listed
        dashboard = hass.data[LOVELACE_DATA].dashboards["wall-panel"]
        assert dashboard.mode == "storage"
        # The id is the identity an Entity filter is kept under.
        assert dashboard.config is not None
        assert dashboard.config["id"]


async def test_saved_dashboard_is_loaded(
    hass: HomeAssistant, client: MockHAClientWebSocket
) -> None:
    await _command(client, "config/save", url_path="wall-panel", config=CONFIG)
    with core_part(
        "lovelace.dashboard.LovelaceConfig.async_load",
        used_in="lovelace_adapter.py, voice_commands.py",
        owners_lose="Entity filters, and spoken commands that open a page by name",
    ):
        assert (await async_load_dashboard(hass, "wall-panel")).config == CONFIG


async def test_yaml_dashboard_is_read_and_known_as_yaml(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    file = tmp_path / "wall.yaml"
    file.write_text("views:\n  - title: Attic\n    cards: []\n", encoding="utf-8")
    dashboard = {"mode": "yaml", "title": "Wall", "filename": str(file)}
    config = {"lovelace": {"dashboards": {"wall-panel": dashboard}}}
    assert await async_setup_component(hass, "lovelace", config)
    with core_part(
        "the annotatedyaml.objects classes and the yaml mode of a YAML dashboard",
        used_in="entity_filter_source.py, lovelace_adapter.py",
        owners_lose="Entity filters that learn from and follow a dashboard kept in"
        " YAML; if one of the classes is gone, all of Panel Assistant, which does not"
        " start",
    ):
        # A value of an unknown class leaves the dashboard without an identity.
        assert (await async_load_dashboard(hass, "wall-panel")).source is not None
        # Only a dashboard in this mode is read again every hour.
        assert dashboard_registry(hass)["wall-panel"]["mode"] == "yaml"


async def test_default_dashboard_is_found_after_home_assistant_moves_it(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage["lovelace"] = {"version": 1, "data": {"config": CONFIG}}
    assert await async_setup_component(hass, "lovelace", {})
    with core_part(
        "the lovelace key of lovelace.const.LOVELACE_DATA dashboards",
        used_in="lovelace_adapter.py",
        owners_lose="Entity filters for the default Overview dashboard",
    ):
        loaded = await async_load_dashboard(hass, None)
        assert (loaded.dashboard, loaded.config) == ("lovelace", CONFIG)


async def test_unsaved_default_dashboard_has_no_config(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "lovelace", {})
    with core_part(
        "lovelace.const.ConfigNotFound",
        used_in="lovelace_adapter.py",
        owners_lose="Entity filters where Home Assistant still generates a dashboard",
    ):
        assert (await async_load_dashboard(hass, None)).config is None


async def test_saving_a_dashboard_announces_it(
    hass: HomeAssistant, client: MockHAClientWebSocket
) -> None:
    events = async_capture_events(hass, "lovelace_updated")
    await _command(client, "config/save", url_path="wall-panel", config=CONFIG)
    with core_part(
        "the lovelace_updated event",
        used_in="entity_filter_documents.py",
        owners_lose="Entity filters that follow a dashboard edit straight away",
    ):
        assert [event.data["url_path"] for event in events] == ["wall-panel"]


async def test_adding_a_resource_is_noticed(
    hass: HomeAssistant, client: MockHAClientWebSocket
) -> None:
    with core_part(
        "lovelace.const.LOVELACE_DATA resources.async_add_listener",
        used_in="entity_filter_documents.py",
        owners_lose="Entity filters that follow a change of dashboard resources",
    ):
        from homeassistant.components.lovelace.const import LOVELACE_DATA

        changes: list[Any] = []

        async def changed(*items: Any) -> None:
            changes.append(items)

        resources: Any = hass.data[LOVELACE_DATA].resources
        resources.async_add_listener(changed)
        await _command(
            client, "resources/create", res_type="module", url="/local/card.js"
        )
        assert changes


async def test_reloading_yaml_resources_is_a_lovelace_action(
    hass: HomeAssistant,
) -> None:
    config = {"lovelace": {"resource_mode": "yaml"}}
    assert await async_setup_component(hass, "lovelace", config)
    with core_part(
        "the lovelace.reload_resources action",
        used_in="entity_filter_documents.py",
        owners_lose="Entity filters that follow a reload of YAML dashboard resources",
    ):
        assert hass.services.has_service("lovelace", "reload_resources")


async def test_a_target_is_expanded_to_its_entities(hass: HomeAssistant) -> None:
    area = ar.async_get(hass).async_create("Kitchen")
    registry = er.async_get(hass)
    entity = registry.async_get_or_create("light", "test", "lamp").entity_id
    registry.async_update_entity(entity, area_id=area.id)
    card = {"type": "button", "tap_action": {"target": {"area_id": area.id}}}
    loaded = LoadedDashboard(None, {"views": [{"cards": [card]}]})
    with core_part(
        "helpers.target.async_extract_referenced_entity_ids and TargetSelection",
        used_in="entity_filter_analyzer.py",
        owners_lose="Entity filters for cards that act on an area, device, floor or"
        " label; if either name is gone, all of Panel Assistant, which does not start",
    ):
        result = await async_analyze_dashboard(hass, None, loaded=loaded)
        assert result.static == {entity}


@pytest.mark.parametrize(
    ("template", "entities", "findings"),
    [
        # Neither entity is named in the text or the result of the template.
        (
            "{{ states('light.' ~ 'kitchen') }} {{ states.sensor | count }}",
            {"light.kitchen", "sensor.power"},
            [],
        ),
        ("{{ states | count }}", set(), ["template_all_states"]),
    ],
)
async def test_a_template_reports_what_it_reads(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    template: str,
    entities: set[str],
    findings: list[str],
) -> None:
    # A slow machine must not look like a change in Home Assistant.
    monkeypatch.setattr(entity_filter_analyzer, "_TEMPLATE_TIMEOUT", 10)
    hass.states.async_set("light.kitchen", "off")
    hass.states.async_set("sensor.power", "1")
    card = {"type": "custom:auto-entities", "filter": {"template": template}}
    loaded = LoadedDashboard(None, {"views": [{"cards": [card]}]})
    with core_part(
        "helpers.template.render_info.RenderInfo",
        used_in="entity_filter_analyzer.py",
        owners_lose="Entity filters for cards that choose entities with a template",
    ):
        result = await async_analyze_dashboard(hass, None, loaded=loaded)
        assert result.static == entities
        assert [finding.type for finding in result.findings] == findings
