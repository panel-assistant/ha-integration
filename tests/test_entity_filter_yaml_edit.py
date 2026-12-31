"""An owner's Entity filter edits save on YAML dashboards as on edited ones."""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import label_registry as lr
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.entity_filter_admin import (
    async_setup_filter_admin,
)
from custom_components.panel_assistant.entity_filter_store import DATA_DOCUMENTS
from tests.test_entity_filter_admin import WsFactory, _request, _success
from tests.test_entity_filter_documents import _save
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_findings import _broad_config

_STORAGE = "lovelace"
_YAML = "dashboard-yaml"


@pytest.fixture
async def page(
    hass: HomeAssistant, hass_ws_client: WsFactory, monkeypatch: pytest.MonkeyPatch
) -> Any:
    """Give one panel each dashboard mode, with the same content in both."""
    path = Path(hass.config.path("test-dashboard.yaml"))
    # JSON is valid YAML, so both dashboards hold the same configuration.
    await hass.async_add_executor_job(path.write_text, json.dumps(_broad_config()))
    dashboard = {"mode": "yaml", "title": "YAML", "filename": path.name}
    assert await async_setup_component(
        hass, "lovelace", {"lovelace": {"dashboards": {_YAML: dashboard}}}
    )
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 0.01)
    for entity_id in ("light.first", "light.second"):
        hass.states.async_set(entity_id, "off")
    for index in range(251):
        hass.states.async_set(f"sensor.broad_{index:03}", "0")
    await _save(hass, _broad_config())
    service = await documents.async_setup_filter_documents(hass)
    await async_setup_filter_admin(hass)
    await service.async_set_panel_scope("storage-panel", _STORAGE, None)
    await service.async_set_panel_scope("yaml-panel", _YAML, None)
    return await hass_ws_client(hass)


def _parts(current: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the named entity's row and the broad-selector finding."""
    row = next(
        row for row in current["entities"]["items"] if row["entity_id"] == "light.first"
    )
    finding = next(
        row for row in current["findings"]["items"] if row["type"] == "broad_selector"
    )
    return row, finding


async def _reload(client: Any, dashboard: str) -> dict[str, Any]:
    """Reload the page until it offers both confirmations, as an analysed one does."""
    async with asyncio.timeout(10):
        while True:
            response = await _request(client, "get", dashboard=dashboard)
            if response["success"]:
                current = response["result"]
                if current["document"]["analysis_available"]:
                    row, finding = _parts(current)
                    if row["exclusion_confirmation"] and finding.get(
                        "acceptance_confirmation"
                    ):
                        return current
            await asyncio.sleep(0.01)


async def _edit(
    client: Any, dashboard: str, action: str, current: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Send the request the page's button sends, from a page just reloaded."""
    current = current or await _reload(client, dashboard)
    row, finding = _parts(current)
    common = {
        "dashboard": dashboard,
        "incarnation": current["document"]["incarnation"],
        "edit_revision": current["document"]["edit_revision"],
    }
    if action == "accept":
        return await _request(
            client,
            "set_finding",
            finding_id=finding["id"],
            action="accept",
            acceptance_confirmation=finding["acceptance_confirmation"],
            **common,
        )
    token = row["exclusion_confirmation"]
    if action == "exclude_many":
        return await _request(
            client,
            "set_modes",
            entity_ids=["light.first", "light.second"],
            mode="excluded",
            exclusion_confirmations={"light.first": token},
            **common,
        )
    if action == "exclude_unnamed":
        return await _request(
            client, "set_mode", entity_id="light.second", mode="excluded", **common
        )
    return await _request(
        client,
        "set_mode",
        entity_id="light.first",
        mode="pinned" if action == "pin" else "excluded",
        **({} if action == "pin" else {"exclusion_confirmation": token}),
        **common,
    )


@pytest.mark.parametrize("dashboard", [_STORAGE, _YAML])
@pytest.mark.parametrize(
    "action", ["pin", "exclude", "exclude_unnamed", "exclude_many", "accept"]
)
async def test_edit_saves_on_an_unchanged_analysed_dashboard(
    hass: HomeAssistant, page: Any, dashboard: str, action: str
) -> None:
    """The first attempt is stored; an owner never has to reload and try again."""
    refusals: list[str] = []
    for _attempt in range(3):
        response = await _edit(page, dashboard, action)
        if response["success"]:
            break
        refusals.append(response["error"]["code"])

    current = await _success(page, "get", dashboard=dashboard)
    row, finding = _parts(current)
    saved = await Store[dict[str, Any]](
        hass, 1, documents.storage_key(dashboard), read_only=True
    ).async_load()
    assert saved is not None
    outcome = {
        "refusals": refusals,
        "pinned": row["pinned"],
        "accepted": finding["accepted"],
        "stored exclusions": saved["exclusions"],
    }
    excluded = {
        "exclude": ["light.first"],
        "exclude_unnamed": ["light.second"],
        "exclude_many": ["light.first", "light.second"],
    }
    assert outcome == {
        "refusals": [],
        "pinned": action == "pin",
        "accepted": action == "accept",
        "stored exclusions": excluded.get(action, []),
    }


async def test_an_exclusion_on_a_yaml_dashboard_is_published_to_panels(
    hass: HomeAssistant, page: Any
) -> None:
    """The edit's own read renews the analysis, which panels are served from."""
    response = await _edit(page, _YAML, "exclude")
    assert response["success"], response
    service = hass.data[DOMAIN][DATA_DOCUMENTS]
    async with asyncio.timeout(10):
        while True:
            fence = service.capture_published_read_fence([_YAML])
            if fence is not None:
                break
            await asyncio.sleep(0.01)
    assert fence.documents[0].edit_revision == response["result"]["edit_revision"]


@pytest.mark.parametrize("action", ["exclude", "accept"])
async def test_an_edit_is_refused_when_the_yaml_file_has_changed(
    hass: HomeAssistant, page: Any, action: str
) -> None:
    """The owner reviewed the old dashboard, so the choice is not stored."""
    current = await _reload(page, _YAML)
    changed = _broad_config()
    changed["views"].append({"title": "New", "cards": []})
    path = Path(hass.config.path("test-dashboard.yaml"))
    await hass.async_add_executor_job(path.write_text, json.dumps(changed))
    response = await _edit(page, _YAML, action, current)
    assert response["error"]["code"] == "analysis_unavailable"


@pytest.mark.parametrize("action", ["exclude", "accept"])
async def test_an_edit_is_refused_when_something_else_changes_during_its_read(
    hass: HomeAssistant, page: Any, action: str
) -> None:
    """Only the edit's own read is expected; a rename beside it is not."""
    current = await _reload(page, _YAML)

    @callback
    def rename(event: Event) -> None:
        if event.data.get("url_path") == _YAML:
            unsubscribe()
            lr.async_get(hass).async_create("Conservatory")

    unsubscribe = hass.bus.async_listen("lovelace_updated", rename)
    response = await _edit(page, _YAML, action, current)
    assert response["error"]["code"] == "analysis_unavailable"
