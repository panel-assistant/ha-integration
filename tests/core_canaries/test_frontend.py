"""The private parts of Home Assistant's frontend component."""

from types import SimpleNamespace
from typing import Any, cast

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockUser
from pytest_homeassistant_custom_component.typing import WebSocketGenerator

from custom_components.panel_assistant.entity_filter_evidence import dashboard_metadata
from custom_components.panel_assistant.frontend_floor import _read_served_floor
from custom_components.panel_assistant.lovelace_adapter import dashboard_registry

from . import core_part

MODERN_CHECK = (
    "the check that each panel's WebView gets the modern dashboard, and the repair"
    " that offers a WebView update when it does not"
)
ADMIN_ONLY = (
    "Entity filters on every dashboard; if only what it holds changes, Entity filters"
    " that match which dashboards a panel's account may open"
)
DEFAULT_DASHBOARD = (
    "Entity filters and spoken page commands on panels that show the account's"
    " default dashboard"
)


def _yaml_dashboard(*, require_admin: bool) -> dict[str, Any]:
    dashboard = {
        "mode": "yaml",
        "title": "Wall",
        "filename": "wall.yaml",
        "require_admin": require_admin,
    }
    return {"lovelace": {"dashboards": {"wall-panel": dashboard}}}


def test_served_page_has_a_readable_modern_browser_test() -> None:
    with core_part(
        "frontend._frontend_root, or the isModern test in the index.html it holds",
        used_in="frontend_floor.py",
        owners_lose=MODERN_CHECK,
    ):
        assert _read_served_floor() is not None


async def test_registered_panels_name_the_dashboards(hass: HomeAssistant) -> None:
    config = _yaml_dashboard(require_admin=False)
    assert await async_setup_component(hass, "frontend", config)
    with core_part(
        "frontend.DATA_PANELS",
        used_in="lovelace_adapter.py",
        owners_lose="Entity filters on every dashboard, the Home dashboard included",
    ):
        # Home is a page of the frontend, with no Lovelace dashboard behind it.
        registry = dashboard_registry(hass)
        assert registry["home"]["mode"] == "builtin"
        assert registry["wall-panel"]["title"] == "Wall"


async def test_registered_panel_says_it_is_admin_only(hass: HomeAssistant) -> None:
    config = _yaml_dashboard(require_admin=True)
    assert await async_setup_component(hass, "frontend", config)
    documents = cast(Any, SimpleNamespace(hass=hass))
    with core_part(
        "frontend.Panel.require_admin",
        used_in="entity_filter_evidence.py",
        owners_lose=ADMIN_ONLY,
    ):
        admin = MockUser(is_owner=True)
        assert dashboard_metadata(documents, admin, "wall-panel") is not None
        assert dashboard_metadata(documents, MockUser(), "wall-panel") is None


async def test_owner_edit_of_a_panel_overrides_it(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator
) -> None:
    config = _yaml_dashboard(require_admin=True)
    assert await async_setup_component(hass, "frontend", config)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {
            "type": "frontend/update_panel",
            "url_path": "wall-panel",
            "require_admin": False,
        }
    )
    assert (await client.receive_json())["success"]
    documents = cast(Any, SimpleNamespace(hass=hass))
    with core_part(
        "frontend.DATA_PANELS_CONFIG",
        used_in="entity_filter_evidence.py",
        owners_lose=ADMIN_ONLY,
    ):
        assert dashboard_metadata(documents, MockUser(), "wall-panel") is not None


async def test_system_store_holds_the_default_dashboard(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    # Home Assistant records the default itself when it moves an old dashboard.
    hass_storage["lovelace"] = {"version": 1, "data": {"config": {"views": []}}}
    assert await async_setup_component(hass, "lovelace", {})
    with core_part(
        "frontend.storage.async_system_store",
        used_in="entity_filter_documents.py, entity_filter_seeds.py, voice_commands.py",
        owners_lose="all of Panel Assistant, which does not start; if only what the"
        f" store holds changes, {DEFAULT_DASHBOARD}",
    ):
        from homeassistant.components.frontend import storage

        store = await storage.async_system_store(hass)
        assert store.data["core"]["default_panel"] == "lovelace"
        changes: list[None] = []
        store.async_subscribe("core", lambda: changes.append(None))
        await store.async_set_item("core", {"default_panel": "wall-panel"})
        assert changes


async def test_user_store_holds_what_the_frontend_saves(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, hass_admin_user: MockUser
) -> None:
    assert await async_setup_component(hass, "frontend", {})
    client = await hass_ws_client(hass)
    with core_part(
        "frontend.storage.async_user_store",
        used_in="entity_filter_documents.py, entity_filter_seeds.py, voice_commands.py",
        owners_lose="all of Panel Assistant, which does not start once a saved panel"
        f" has an account; if only what the store holds changes, {DEFAULT_DASHBOARD}",
    ):
        from homeassistant.components.frontend import storage

        store = await storage.async_user_store(hass, hass_admin_user.id)
        changes: list[None] = []
        store.async_subscribe("core", lambda: changes.append(None))
        await client.send_json_auto_id(
            {
                "type": "frontend/set_user_data",
                "key": "core",
                "value": {"default_panel": "wall-panel"},
            }
        )
        assert (await client.receive_json())["success"]
        assert store.data["core"]["default_panel"] == "wall-panel"
        assert changes
