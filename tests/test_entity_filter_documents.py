"""Filter lifecycle through installed Core stores and production callers."""

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from homeassistant.components.frontend.storage import (
    async_system_store,
    async_user_store,
)
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.entity_filter_analyzer import (
    async_analyze_dashboard,
)
from tests.test_transport import _open, _send
from tests.test_transport import entry as entry

from .patch_bindings import set_everywhere

WsFactory = Callable[..., Awaitable[Any]]


@pytest.fixture
def hass_storage() -> dict[str, Any]:
    """Use actual Store files in the disposable Core config directory."""
    return {}


def _config(*entities: str, navigation: str | None = None) -> dict[str, Any]:
    cards: list[dict[str, Any]] = [{"type": "entities", "entities": list(entities)}]
    if navigation:
        cards.append(
            {
                "type": "button",
                "tap_action": {"action": "navigate", "navigation_path": navigation},
            }
        )
    return {"views": [{"path": "room", "cards": cards}]}


async def _save(
    hass: HomeAssistant, config: dict[str, Any], dashboard: str | None = None
) -> None:
    await hass.data[LOVELACE_DATA].dashboards[dashboard].async_save(config)


async def _settle(hass: HomeAssistant) -> None:
    # Wait for the actual production debounce rather than calling its reducer.
    await hass.async_block_till_done()
    await asyncio.sleep(0.08)
    await hass.async_block_till_done()


async def _wait_static(
    hass: HomeAssistant, service: Any, dashboard: str, entities: list[str]
) -> Any:
    """Wait for the observable result of an asynchronous Core dashboard change."""
    current = None
    try:
        async with asyncio.timeout(5):
            while True:
                current = await service.async_get_document(dashboard)
                if current is not None and current["static"] == entities:
                    return current
                await asyncio.sleep(0.01)
    except TimeoutError:
        # Diagnose a durable Core cache/load failure only after the observable
        # contract fails; the normal wait never invokes a refresh or loader.
        loader = hass.data[LOVELACE_DATA].dashboards[dashboard]
        cached = getattr(loader, "_data", None)
        try:
            loaded = await loader.async_load(False)
        except Exception as exc:
            loaded = repr(exc)
        pytest.fail(
            f"Expected {dashboard} static={entities}; last document={current}; "
            f"diagnostics={service.diagnostics()}; Core cache={cached}; load={loaded}"
        )


@pytest.fixture
async def service(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> Any:
    assert await async_setup_component(hass, "lovelace", {})
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 0.01)
    hass.states.async_set("light.first", "off")
    hass.states.async_set("light.second", "off")
    await _save(hass, _config("light.first"))
    result = await documents.async_setup_filter_documents(hass)
    await result.async_set_panel_scope("test-panel", "lovelace", None)
    await _settle(hass)
    return result


async def test_storage_save_refreshes_within_seconds_at_production_cadence(
    hass: HomeAssistant,
) -> None:
    """An actual UI save reaches the filter using the normal background schedule."""
    assert await async_setup_component(hass, "lovelace", {})
    hass.states.async_set("light.first", "off")
    hass.states.async_set("light.second", "off")
    await _save(hass, _config("light.first"))
    service = await documents.async_setup_filter_documents(hass)
    await service.async_set_panel_scope("test-panel", "lovelace", None)
    await _wait_static(hass, service, "lovelace", ["light.first"])
    await _save(hass, _config("light.second"))
    await _wait_static(hass, service, "lovelace", ["light.second"])


async def test_storage_save_refreshes_last_good_and_coalesces_burst(
    hass: HomeAssistant, service: Any
) -> None:
    """A UI save changes the persisted static set once; title-only saves do not."""
    original = await service.async_get_document("lovelace")
    assert original["static"] == ["light.first"]
    for title in ("one", "two", "three"):
        await _save(hass, {**_config("light.second"), "title": title})
    await _settle(hass)
    current = await service.async_get_document("lovelace")
    assert current["static"] == ["light.second"]
    assert current["revision"] == original["revision"] + 1
    stored = await Store[dict[str, Any]](
        hass, 1, "panel_assistant.entity_filter.lovelace"
    ).async_load()
    assert stored is not None
    assert stored["static"] == ["light.second"]
    await _save(hass, {**_config("light.second"), "title": "metadata only"})
    await _settle(hass)
    assert (await service.async_get_document("lovelace"))["revision"] == current[
        "revision"
    ]


async def test_invalid_layout_preserves_last_good(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unsupported Core shape is unavailable, never a successful empty set."""
    original = await service.async_get_document("lovelace")
    dashboards = hass.data[LOVELACE_DATA].dashboards
    monkeypatch.setattr(hass.data[LOVELACE_DATA], "dashboards", [])
    try:
        await service.async_refresh()
        current = await service.async_get_document("lovelace")
        assert current["static"] == original["static"]
        assert current["revision"] == original["revision"]
        assert service.diagnostics()["unavailable"]["adapter"] == "analysis_unavailable"
    finally:
        hass.data[LOVELACE_DATA].dashboards = dashboards


async def test_candidate_becomes_static_on_first_real_state(
    hass: HomeAssistant, service: Any
) -> None:
    """A literal candidate needs no manual Analyze action after it starts existing."""
    await _save(hass, _config("sensor.future"))
    await _settle(hass)
    original = await service.async_get_document("lovelace")
    assert original["candidates"] == ["sensor.future"]
    assert original["static"] == []
    hass.states.async_set("sensor.future", "1")
    await _settle(hass)
    current = await service.async_get_document("lovelace")
    assert current["static"] == ["sensor.future"]
    assert current["candidates"] == []
    assert current["revision"] == original["revision"] + 1


async def test_registry_burst_expands_selector_once(
    hass: HomeAssistant, service: Any
) -> None:
    """Registry-created stateless entities join a structural target in one pass."""
    registry = er.async_get(hass)
    await _save(
        hass,
        {
            "views": [
                {
                    "cards": [
                        {
                            "type": "custom:auto-entities",
                            "filter": {"include": [{"domain": "sensor"}]},
                        }
                    ]
                }
            ]
        },
    )
    await _settle(hass)
    original = await service.async_get_document("lovelace")
    first = registry.async_get_or_create(
        "sensor", "test", "new-first", suggested_object_id="new_first"
    )
    second = registry.async_get_or_create(
        "sensor", "test", "new-second", suggested_object_id="new_second"
    )
    # The analyzer's domain selector is based on states; registry event triggers
    # reanalysis, with state changes applied before the debounced pass.
    hass.states.async_set(first.entity_id, "1")
    hass.states.async_set(second.entity_id, "2")
    await _settle(hass)
    current = await service.async_get_document("lovelace")
    assert {first.entity_id, second.entity_id} <= set(current["static"])
    assert current["revision"] == original["revision"] + 1


def _selector(rule: dict[str, str]) -> dict[str, Any]:
    return {
        "views": [
            {"cards": [{"type": "custom:auto-entities", "filter": {"include": [rule]}}]}
        ]
    }


@pytest.mark.parametrize("change", ["create", "remove"])
async def test_registryless_state_lifecycle_refreshes_structural_membership(
    hass: HomeAssistant, service: Any, change: str
) -> None:
    """Domain selectors follow state creation and removal without registry events."""
    entity_id = "sensor.runtime_member"
    assert er.async_get(hass).async_get(entity_id) is None
    if change == "remove":
        hass.states.async_set(entity_id, "1")
    await _save(hass, _selector({"domain": "sensor"}))
    original = await _wait_static(
        hass, service, "lovelace", [entity_id] if change == "remove" else []
    )
    assert original["structural"] is True
    if change == "create":
        hass.states.async_set(entity_id, "1")
    else:
        assert hass.states.async_remove(entity_id)
    expected = [entity_id] if change == "create" else []
    analyzed = await async_analyze_dashboard(hass, "lovelace")
    assert sorted(analyzed.static) == expected
    current = await _wait_static(hass, service, "lovelace", expected)
    assert current["revision"] == original["revision"] + 1
    assert current["source_revision"] == original["source_revision"]
    stored = await Store[dict[str, Any]](
        hass, 1, "panel_assistant.entity_filter.lovelace"
    ).async_load()
    assert stored is not None and stored["static"] == expected


async def test_name_selector_follows_friendly_name_but_ignores_other_state_churn(
    hass: HomeAssistant, service: Any
) -> None:
    """Only state metadata used by structural matching invalidates its document."""
    entity_id = "sensor.runtime_member"
    hass.states.async_set(entity_id, "1", {"friendly_name": "Room sensor"})
    await _save(hass, _selector({"domain": "sensor", "name": "Room *"}))
    original = await _wait_static(hass, service, "lovelace", [entity_id])
    for value in ("2", "3", "4"):
        hass.states.async_set(entity_id, value, {"friendly_name": "Room sensor"})
    await _settle(hass)
    assert await service.async_get_document("lovelace") == original
    for attribute in ("one", "two", "three"):
        hass.states.async_set(
            entity_id,
            "4",
            {"friendly_name": "Room sensor", "unrelated_attribute": attribute},
        )
    await _settle(hass)
    assert await service.async_get_document("lovelace") == original
    hass.states.async_set(entity_id, "4", {"friendly_name": "Other sensor"})
    removed = await _wait_static(hass, service, "lovelace", [])
    assert removed["revision"] == original["revision"] + 1
    assert removed["source_revision"] == original["source_revision"]
    hass.states.async_set(entity_id, "4", {"friendly_name": "Room sensor"})
    restored = await _wait_static(hass, service, "lovelace", [entity_id])
    assert restored["revision"] == removed["revision"] + 1


async def test_structural_state_change_does_not_rewrite_literal_document(
    hass: HomeAssistant, service: Any, hass_ws_client: WsFactory
) -> None:
    """A sibling's membership update leaves a literal dashboard document alone."""
    client = await hass_ws_client(hass)
    await _create_dashboard(hass, client, "dashboard-runtime", "light.first")
    await _save(hass, _selector({"domain": "sensor"}), "dashboard-runtime")
    await service.async_set_panel_scope("runtime-panel", "dashboard-runtime", None)
    await _settle(hass)
    original = await service.async_get_document("lovelace")
    path = Path(hass.config.path(".storage/panel_assistant.entity_filter.lovelace"))
    before = await hass.async_add_executor_job(path.read_bytes)
    before_mtime = (await hass.async_add_executor_job(path.stat)).st_mtime_ns
    hass.states.async_set("sensor.runtime_member", "1")
    await _wait_static(hass, service, "dashboard-runtime", ["sensor.runtime_member"])
    await _settle(hass)
    assert await service.async_get_document("lovelace") == original
    assert await hass.async_add_executor_job(path.read_bytes) == before
    assert (await hass.async_add_executor_job(path.stat)).st_mtime_ns == before_mtime


async def _dashboard(client: Any, command: str, **payload: Any) -> Any:
    await client.send_json_auto_id(
        {"type": f"lovelace/dashboards/{command}", **payload}
    )
    response = await client.receive_json()
    assert response["success"], response
    return response["result"]


async def _create_dashboard(
    hass: HomeAssistant, client: Any, path: str, entity: str
) -> dict[str, Any]:
    result = await _dashboard(
        client,
        "create",
        url_path=path,
        title=path,
        mode="storage",
        require_admin=False,
        show_in_sidebar=True,
    )
    await _save(hass, _config(entity), path)
    assert isinstance(result, dict)
    return result


async def test_navigation_scope_and_default_changes_follow_core_stores(
    hass: HomeAssistant, service: Any, hass_ws_client: WsFactory, hass_owner_user: Any
) -> None:
    """Transitive links and user/system defaults resolve to registered dashboards."""
    client = await hass_ws_client(hass)
    await _create_dashboard(hass, client, "dashboard-next", "light.second")
    await _create_dashboard(hass, client, "dashboard-last", "light.first")
    await _save(
        hass,
        _config("light.second", navigation="/dashboard-last/room"),
        "dashboard-next",
    )
    await _save(hass, _config("light.first", navigation="/dashboard-next/room"))
    await _settle(hass)
    assert (await service.async_get_document("dashboard-last"))["static"] == [
        "light.first"
    ]
    system = await async_system_store(hass)
    await system.async_set_item("core", {"default_panel": "dashboard-next"})
    await service.async_set_panel_scope("default-panel", "", hass_owner_user.id)
    await _settle(hass)
    assert service.diagnostics()["scopes"]["default-panel"][0] == "dashboard-next"
    user = await async_user_store(hass, hass_owner_user.id)
    await user.async_set_item("core", {"default_panel": "dashboard-last"})
    await _settle(hass)
    assert service.diagnostics()["scopes"]["default-panel"][0] == "dashboard-last"


async def test_deleted_dashboard_recreated_under_same_path_is_clean(
    hass: HomeAssistant, service: Any, hass_ws_client: WsFactory
) -> None:
    """Core deletion retires the old identity before a fresh document reuses its URL."""
    client = await hass_ws_client(hass)
    first = await _create_dashboard(hass, client, "dashboard-test", "light.first")
    await service.async_set_panel_scope("other-panel", "dashboard-test", None)
    await _settle(hass)
    original = await service.async_get_document("dashboard-test")
    await _dashboard(client, "delete", dashboard_id=first["id"])
    await _settle(hass)
    second = await _create_dashboard(hass, client, "dashboard-test", "light.second")
    await _settle(hass)
    current = await _wait_static(hass, service, "dashboard-test", ["light.second"])
    assert (
        current["identity"] != original["identity"]
        or current["incarnation"] != original["incarnation"]
    )
    assert current["pins"] == []
    index = await Store[dict[str, Any]](
        hass, 1, "panel_assistant.entity_filter_index"
    ).async_load()
    assert index is not None and index["retired"]
    assert second["url_path"] == first["url_path"]


async def test_yaml_edit_is_visible_after_one_reread(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The periodic YAML caller reloads the actual file through Core's loader."""
    path = Path(hass.config.path("test-dashboard.yaml"))
    await hass.async_add_executor_job(
        path.write_text,
        "views:\n- cards:\n  - type: entities\n    entities: [light.first]\n",
    )
    assert await async_setup_component(
        hass,
        "lovelace",
        {
            "lovelace": {
                "dashboards": {
                    "dashboard-yaml": {
                        "mode": "yaml",
                        "title": "YAML",
                        "filename": "test-dashboard.yaml",
                    }
                }
            }
        },
    )
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 0.01)
    hass.states.async_set("light.first", "off")
    hass.states.async_set("light.second", "off")
    service = await documents.async_setup_filter_documents(hass)
    await service.async_set_panel_scope("yaml-panel", "dashboard-yaml", None)
    await _settle(hass)
    original = await service.async_get_document("dashboard-yaml")
    assert original is not None
    assert original["static"] == ["light.first"]
    await hass.async_add_executor_job(
        path.write_text,
        "views:\n- cards:\n  - type: entities\n    entities: [light.second]\n",
    )
    await service.async_reread_yaml()
    await _settle(hass)
    current = await service.async_get_document("dashboard-yaml")
    assert current is not None
    assert current["static"] == ["light.second"]
    assert current["revision"] == original["revision"] + 1
    include = Path(hass.config.path("included-views.yaml"))
    await hass.async_add_executor_job(
        include.write_text,
        "- cards:\n  - type: entities\n    entities: [light.second]\n",
    )
    await hass.async_add_executor_job(
        path.write_text, "views: !include included-views.yaml\n"
    )
    await service.async_reread_yaml()
    before = (await hass.async_add_executor_job(path.stat)).st_mtime_ns
    await hass.async_add_executor_job(
        include.write_text,
        "- cards:\n  - type: entities\n    entities: [light.first]\n",
    )
    await service.async_reread_yaml()
    await _settle(hass)
    current = await service.async_get_document("dashboard-yaml")
    assert current is not None and current["static"] == ["light.first"]
    assert (await hass.async_add_executor_job(path.stat)).st_mtime_ns == before


async def test_rename_rewrites_persisted_references(
    hass: HomeAssistant, service: Any
) -> None:
    """An actual entity registry rename preserves the entity's document membership."""
    entry = er.async_get(hass).async_get_or_create(
        "sensor", "test", "renamed", suggested_object_id="before"
    )
    await _save(hass, _config(entry.entity_id))
    await _settle(hass)
    er.async_get(hass).async_update_entity(
        entry.entity_id, new_entity_id="sensor.after"
    )
    await _settle(hass)
    current = await service.async_get_document("lovelace")
    assert "sensor.after" in current["static"]
    assert "sensor.before" not in current["static"]
    await _save(hass, {**_config("sensor.before"), "title": "unrelated edit"})
    await _settle(hass)
    assert (await service.async_get_document("lovelace"))["static"] == ["sensor.after"]


async def test_invalid_persisted_document_is_never_replaced(
    hass: HomeAssistant,
) -> None:
    """Invalid stored manual data remains byte-for-byte intact after refresh."""
    assert await async_setup_component(hass, "lovelace", {})
    await _save(hass, _config("light.first"))
    invalid = {"dashboard": "lovelace", "pins": ["invalid"], "revision": 17}
    await Store[dict[str, Any]](
        hass, 1, "panel_assistant.entity_filter.lovelace"
    ).async_save(invalid)
    await Store[dict[str, Any]](
        hass, 1, "panel_assistant.entity_filter_index"
    ).async_save(
        {"dashboards": ["lovelace"], "panels": {}, "browsers": {}, "retired": []}
    )
    path = Path(hass.config.path(".storage/panel_assistant.entity_filter.lovelace"))
    before = await hass.async_add_executor_job(path.read_bytes)
    service = await documents.async_setup_filter_documents(hass)
    await service.async_set_panel_scope("test-panel", "lovelace", None)
    await service.async_refresh()
    assert service.diagnostics()["unavailable"]["lovelace"] == "invalid_document"
    assert await service.async_get_document("lovelace") is None
    assert await hass.async_add_executor_job(path.read_bytes) == before


async def test_browser_only_document_does_not_run_static_and_unknown_cannot_create(
    hass: HomeAssistant, service: Any, hass_ws_client: WsFactory
) -> None:
    """Browser registration reserves a document without expanding any panel's scope."""
    client = await hass_ws_client(hass)
    await _create_dashboard(hass, client, "dashboard-browser", "light.second")
    await service.async_report_browser("dashboard-browser")
    await service.async_report_browser("not-a-registered-dashboard")
    await _settle(hass)
    browser = await service.async_get_document("dashboard-browser")
    assert browser["static"] == []
    assert not browser["analysis_available"]
    assert await service.async_get_document("not-a-registered-dashboard") is None
    assert "dashboard-browser" not in service.diagnostics()["scopes"]["test-panel"]
    await service.async_set_panel_scope("browser-panel", "dashboard-browser", None)
    await _settle(hass)
    assert (await service.async_get_document("dashboard-browser"))["static"] == [
        "light.second"
    ]


@pytest.mark.parametrize(
    "field,value",
    [
        ("structural", "yes"),
        ("observed", {"sensor.valid": {"last_day": "wrong"}}),
        ("renames", {"sensor.before": 42}),
    ],
)
async def test_invalid_nested_document_is_left_intact(
    hass: HomeAssistant, service: Any, field: str, value: Any
) -> None:
    """Nested malformed data cannot replace a stored document with empty defaults."""
    stored = await service.async_get_document("lovelace")
    service.async_stop()
    stored[field] = value
    key = "panel_assistant.entity_filter.lovelace"
    await Store[dict[str, Any]](hass, 1, key).async_save(stored)
    path = Path(hass.config.path(f".storage/{key}"))
    before = await hass.async_add_executor_job(path.read_bytes)
    restarted = documents.EntityFilterDocuments(hass)
    await restarted.async_load()
    await restarted.async_set_panel_scope("test-panel", "lovelace", None)
    await restarted.async_refresh()
    restarted.async_stop()
    assert restarted.diagnostics()["unavailable"]["lovelace"] == "invalid_document"
    assert await hass.async_add_executor_job(path.read_bytes) == before


@pytest.mark.parametrize(
    "bad",
    [
        {
            "panels": {
                "test-panel": {
                    "home": "lovelace",
                    "user_id": None,
                    "reported": {"lovelace": "invalid-date"},
                }
            }
        },
        {"browsers": {"lovelace": None}},
    ],
)
async def test_invalid_index_nested_data_is_left_intact(
    hass: HomeAssistant, service: Any, bad: dict[str, Any]
) -> None:
    """Invalid persisted timestamps fail closed without crashing a refresh."""
    service.async_stop()
    key = "panel_assistant.entity_filter_index"
    stored = await Store[dict[str, Any]](hass, 1, key).async_load()
    assert stored is not None
    stored.update(bad)
    await Store[dict[str, Any]](hass, 1, key).async_save(stored)
    path = Path(hass.config.path(f".storage/{key}"))
    before = await hass.async_add_executor_job(path.read_bytes)
    restarted = documents.EntityFilterDocuments(hass)
    await restarted.async_load()
    await restarted.async_refresh()
    restarted.async_stop()
    assert restarted.diagnostics()["unavailable"]["index"] == "invalid_document"
    assert await hass.async_add_executor_job(path.read_bytes) == before


async def test_registered_non_dashboard_pages_do_not_create_documents(
    hass: HomeAssistant, service: Any
) -> None:
    """A frontend settings page is not a dashboard; Home remains a valid builtin."""
    from homeassistant.components import frontend

    for key in ("config", "history", "developer-tools", "home"):
        if not frontend.async_panel_exists(hass, key):
            frontend.async_register_built_in_panel(hass, key)
        await service.async_report_browser(key)
    await service.async_set_panel_scope("settings-panel", "config", None)
    await _settle(hass)
    for key in ("config", "history", "developer-tools"):
        assert await service.async_get_document(key) is None
    home = await service.async_get_document("home")
    assert home is not None and home["static"] == []
    assert service.diagnostics()["scopes"]["settings-panel"] == []


async def test_native_report_sets_scope_and_entry_removal_releases_it(
    hass: HomeAssistant,
    entry: Any,
    hass_ws_client: WsFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Native reports set scope; offline keeps it, entry removal ends it."""
    assert await async_setup_component(hass, "lovelace", {})
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 0.01)
    hass.states.async_set("light.first", "off")
    await _save(hass, _config("light.first"))
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    client = await hass_ws_client(hass, hass_read_only_access_token)
    token = await _open(
        client,
        channels=[
            {
                "channel": "home_dashboard",
                "platform": "text",
                "translation_key": "home_dashboard",
                "unique_suffix": "home_dashboard",
                "commandable": True,
            }
        ],
    )
    response = await _send(
        client,
        {
            "type": "panel_assistant/report_state",
            "session": token,
            "sync": "delta",
            "observations": [
                {"channel": "home_dashboard", "state": "known", "value": "lovelace"}
            ],
        },
    )
    assert response["success"], response
    await _settle(hass)
    assert service.diagnostics()["scopes"][entry.entry_id] == ["lovelace"]
    assert (await service.async_get_document("lovelace"))["static"] == ["light.first"]
    await client.close()
    await _settle(hass)
    assert service.diagnostics()["scopes"][entry.entry_id] == ["lovelace"]
    await hass.config_entries.async_remove(entry.entry_id)
    await _settle(hass)
    assert entry.entry_id not in service.diagnostics()["scopes"]


async def test_rename_during_awaited_analysis_survives_next_pass(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rename queued during analysis is not cleared by that older pass."""
    registry = er.async_get(hass)
    entity = registry.async_get_or_create(
        "sensor", "test", "concurrent", suggested_object_id="before"
    )
    await _save(hass, _config(entity.entity_id))
    await _settle(hass)
    analyze = async_analyze_dashboard
    entered, release = asyncio.Event(), asyncio.Event()
    block = True

    async def wait_for_rename(*args: Any, **kwargs: Any) -> Any:
        nonlocal block
        if block:
            block = False
            entered.set()
            await release.wait()
        return await analyze(*args, **kwargs)

    monkeypatch.setattr(documents, "async_analyze_dashboard", wait_for_rename)
    await _save(hass, {**_config(entity.entity_id), "title": "new source"})
    async with asyncio.timeout(5):
        await entered.wait()
    registry.async_update_entity(entity.entity_id, new_entity_id="sensor.after")
    await asyncio.sleep(0)
    release.set()
    await _settle(hass)
    current = await service.async_get_document("lovelace")
    assert current["static"] == ["sensor.after"]
    assert "sensor.before" not in current["candidates"]


@pytest.mark.parametrize("via_middle", [False, True])
async def test_recreated_old_entity_id_is_no_longer_an_alias(
    hass: HomeAssistant, service: Any, via_middle: bool
) -> None:
    """A reused source id resolves to its new entity while renamed pins stay put."""
    registry = er.async_get(hass)
    original = registry.async_get_or_create(
        "sensor", "test", "original-identity", suggested_object_id="before"
    )
    await _save(hass, _config(original.entity_id))
    await _settle(hass)
    # Existing persisted manual entries use the same load path as a restart.
    saved = await service.async_get_document("lovelace")
    saved["pins"] = [original.entity_id]
    service.async_stop()
    await Store[dict[str, Any]](
        hass, 1, "panel_assistant.entity_filter.lovelace"
    ).async_save(saved)
    restarted = documents.EntityFilterDocuments(hass)
    await restarted.async_load()
    await restarted.async_start()
    try:
        if via_middle:
            registry.async_update_entity(
                original.entity_id, new_entity_id="sensor.middle"
            )
            registry.async_update_entity("sensor.middle", new_entity_id="sensor.after")
        else:
            registry.async_update_entity(
                original.entity_id, new_entity_id="sensor.after"
            )
        await _settle(hass)
        renamed = await restarted.async_get_document("lovelace")
        assert renamed is not None
        assert renamed["static"] == renamed["pins"] == ["sensor.after"]
        await _save(
            hass, {**_config("sensor.before"), "title": "unrelated source edit"}
        )
        await _settle(hass)
        renamed = await restarted.async_get_document("lovelace")
        assert renamed is not None
        assert renamed["static"] == renamed["pins"] == ["sensor.after"]
        replacement = registry.async_get_or_create(
            "sensor", "test", "different-identity", suggested_object_id="before"
        )
        assert replacement.entity_id == "sensor.before"
        await _settle(hass)
        recreated = await restarted.async_get_document("lovelace")
        assert recreated is not None
        assert recreated["static"] == ["sensor.before"]
        assert recreated["pins"] == ["sensor.after"]
        await _save(hass, {**_config("sensor.before"), "title": "later source save"})
        await _settle(hass)
        current = await restarted.async_get_document("lovelace")
        assert current is not None
        assert current["static"] == ["sensor.before"]
        assert current["pins"] == ["sensor.after"]
        assert current["effective"] == ["sensor.after", "sensor.before"]
    finally:
        restarted.async_stop()


async def test_unrelated_rename_cannot_alias_a_future_source_reference(
    hass: HomeAssistant, service: Any
) -> None:
    """A document does not inherit aliases for entities it never referenced."""
    registry = er.async_get(hass)
    entry = registry.async_get_or_create(
        "sensor", "test", "unrelated-identity", suggested_object_id="before"
    )
    registry.async_update_entity(entry.entity_id, new_entity_id="sensor.after")
    await _settle(hass)
    await _save(hass, _config("sensor.before"))
    await _settle(hass)
    current = await service.async_get_document("lovelace")
    assert current["static"] == []
    assert current["candidates"] == ["sensor.before"]


async def _audit_generation(service: Any) -> int:
    current = await service.async_get_document("lovelace")
    assert current is not None
    return int(current["audit_generation"])


@pytest.mark.skipif(
    not hasattr(dr.DeviceRegistry, "async_get_or_create_child"),
    reason="child devices arrived in Core 2026.11",
)
@pytest.mark.parametrize("parent_area", [True, False])
async def test_new_entity_on_child_of_area_device_renews_the_audit(
    hass: HomeAssistant, service: Any, parent_area: bool
) -> None:
    """A new entity in an area through its parent device reopens the audit."""
    config_entry = MockConfigEntry(domain="test")
    config_entry.add_to_hass(hass)
    devices = dr.async_get(hass)
    parent = devices.async_get_or_create(
        config_entry_id=config_entry.entry_id, identifiers={("test", "relay")}
    )
    if parent_area:
        area = ar.async_get(hass).async_create("Kitchen")
        devices.async_update_device(parent.id, area_id=area.id)
    child = devices.async_get_or_create_child(
        config_entry_id=config_entry.entry_id,
        identifiers={("test", "relay-output-1")},
        parent_device_id=parent.id,
    )
    await _settle(hass)
    await service.async_refresh()
    before = await _audit_generation(service)
    er.async_get(hass).async_get_or_create(
        "switch", "test", "output", suggested_object_id="output", device_id=child.id
    )
    await _settle(hass)
    await service.async_refresh()
    after = await _audit_generation(service)
    assert after == before + int(parent_area)


@pytest.mark.skipif(
    not hasattr(dr.DeviceRegistry, "async_get_or_create_child"),
    reason="child devices arrived in Core 2026.11",
)
async def test_device_made_a_child_of_an_area_device_renews_the_audit(
    hass: HomeAssistant, service: Any
) -> None:
    """Core converting a device into a child moves its entities into an area."""
    config_entry = MockConfigEntry(domain="test")
    config_entry.add_to_hass(hass)
    devices = dr.async_get(hass)
    area = ar.async_get(hass).async_create("Kitchen")
    parent = devices.async_get_or_create(
        config_entry_id=config_entry.entry_id, identifiers={("test", "relay")}
    )
    devices.async_update_device(parent.id, area_id=area.id)
    output = devices.async_get_or_create(
        config_entry_id=config_entry.entry_id, identifiers={("test", "output-1")}
    )
    er.async_get(hass).async_get_or_create(
        "switch", "test", "output", suggested_object_id="output", device_id=output.id
    )
    await _settle(hass)
    await service.async_refresh()
    before = await _audit_generation(service)
    # Core converts only a device the previous run registered (on upgrade);
    # forgetting this run's registrations stands in for that restart.
    devices._live_device_ids.clear()
    child = devices.async_get_or_create_child(
        config_entry_id=config_entry.entry_id,
        identifiers={("test", "output-1")},
        parent_device_id=parent.id,
    )
    assert child.id == output.id
    await _settle(hass)
    await service.async_refresh()
    assert await _audit_generation(service) == before + 1


@pytest.fixture
def filter_writes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Count completed Core file writes, including byte-identical rewrites."""
    from homeassistant.helpers import storage

    writes: list[str] = []

    def counted(operation: Callable[..., Any]) -> Callable[..., None]:
        def write(filename: Any, *args: Any, **kwargs: Any) -> None:
            operation(filename, *args, **kwargs)
            if (key := Path(filename).name).startswith("panel_assistant.entity_filter"):
                writes.append(key)

        return write

    for name in ("write_utf8_file", "write_utf8_file_atomic"):
        monkeypatch.setattr(storage, name, counted(getattr(storage, name)))
    return writes


async def test_unchanged_filter_writes(
    hass: HomeAssistant, service: Any, filter_writes: list[str]
) -> None:
    service.async_stop()
    hass.data[DOMAIN].pop(documents.DATA_DOCUMENTS)
    restarted = await documents.async_setup_filter_documents(hass)
    await restarted.async_refresh()
    assert (await restarted.async_get_document("lovelace"))["analysis_available"]
    await restarted.async_refresh()
    assert filter_writes == []
    await _save(hass, _config("light.second"))
    await _wait_static(hass, restarted, "lovelace", ["light.second"])
    assert filter_writes == [documents.storage_key("lovelace")]


@pytest.mark.parametrize("trigger", ["resources", "registry"])
async def test_renewed_audit_of_unchanged_analysis_is_not_written(
    hass: HomeAssistant, service: Any, filter_writes: list[str], trigger: str
) -> None:
    """A card update or a new area voids old reads without rewriting the file."""
    key = documents.storage_key("lovelace")
    before = await service.async_get_document("lovelace")
    async with service.lock:
        read = service.capture_published_read_fence(["lovelace"])
    assert read is not None
    for index in range(3):
        if trigger == "resources":
            await hass.data[LOVELACE_DATA].resources.async_create_item(
                {"res_type": "module", "url": f"/local/card.js?v={index}"}
            )
        else:
            ar.async_get(hass).async_create(f"Room {index}")
        await _settle(hass)
        await service.async_refresh()
    assert filter_writes == []
    current = await service.async_get_document("lovelace")
    assert current["audit_generation"] == before["audit_generation"] + 3
    assert current == before | {"audit_generation": current["audit_generation"]}
    async with service.lock:
        assert not service.published_read_fence_current(read)
        assert service.capture_published_read_fence(["lovelace"]) is not None

    # The next real change saves the renewed audit with it.
    await _save(hass, _config("light.second"))
    changed = await _wait_static(hass, service, "lovelace", ["light.second"])
    assert filter_writes == [key]
    assert await Store[dict[str, Any]](hass, 1, key).async_load() == changed
    assert changed["audit_generation"] > current["audit_generation"]


async def test_running_filter_writes(
    hass: HomeAssistant,
    service: Any,
    filter_writes: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import timedelta
    from types import SimpleNamespace

    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    from custom_components.panel_assistant import transport_sessions

    sessions = {"test-panel": SimpleNamespace(token="connected")}
    set_everywhere(
        monkeypatch, transport_sessions, "async_get_sessions", lambda _: sessions
    )
    for _ in range(3):
        await service.async_refresh(reason="scope")
    assert filter_writes == []
    async_fire_time_changed(hass, documents.dt_util.utcnow() + timedelta(minutes=16))
    await hass.async_block_till_done()
    assert filter_writes == [documents.INDEX_KEY]
    index = await Store[dict[str, Any]](hass, 1, documents.INDEX_KEY).async_load()
    assert index and index["panels"]["test-panel"]["running_seconds"] > 0


async def test_missing_filter_recovered(
    hass: HomeAssistant, service: Any, filter_writes: list[str]
) -> None:
    service.async_stop()
    hass.data[DOMAIN].pop(documents.DATA_DOCUMENTS)
    key = documents.storage_key("lovelace")
    store = Store[dict[str, Any]](hass, 1, key)
    await store.async_remove()
    restarted = await documents.async_setup_filter_documents(hass)
    await restarted.async_refresh()
    restored = await store.async_load()
    assert restored and restored["static"] == ["light.first"]
    assert "lovelace" not in restarted.diagnostics()["unavailable"]
    assert filter_writes == [key]


async def test_filter_removal_durable(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    await service.async_report_dashboard("test-panel", "lovelace")
    await service.async_refresh()
    store = Store[dict[str, Any]](hass, 1, documents.INDEX_KEY)
    before = await store.async_load()
    assert before and "lovelace" in before["panels"]["test-panel"]["reported"]
    await service.async_remove_panel("test-panel")
    after = await store.async_load()
    assert after and "test-panel" not in after["panels"]
