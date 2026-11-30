"""The Entity filter tab says when each discovery place last found entities."""

import asyncio
from pathlib import Path
from typing import Any

import pytest
from homeassistant.components import websocket_api
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.entity_filter_admin import (
    async_setup_filter_admin,
)
from custom_components.panel_assistant.entity_filter_transport import (
    ws_browser_filter_report,
)
from tests.test_entity_filter_observations import Core, _wait_saved
from tests.test_entity_filter_observations import core as core
from tests.test_entity_filter_observations import hass_storage as hass_storage
from tests.test_entity_filter_transport import _send

_GET = "panel_assistant/entity_filter/document/get"


async def _settle(hass: HomeAssistant) -> None:
    # Let the production debounce run every follow-up pass on its own.
    for _ in range(3):
        await hass.async_block_till_done()
        await asyncio.sleep(0.08)
    await hass.async_block_till_done()


@pytest.fixture
async def status(core: Core) -> Core:
    await async_setup_filter_admin(core.hass)
    websocket_api.async_register_command(core.hass, ws_browser_filter_report)
    await core.hass.async_block_till_done()
    return core


async def _discovery(core: Core) -> dict[str, Any]:
    response = await _send(core.admin, {"type": _GET, "dashboard": "lovelace"})
    assert response["success"], response
    return response["result"]["document"]["discovery"]


async def test_configuration_read_is_shown_with_its_reason_and_count(
    status: Core,
) -> None:
    before = await _discovery(status)
    # The hourly pass reads the saved configuration even when nothing changed.
    await status.service.async_refresh(reason="yaml_reread")
    discovery = await _discovery(status)
    document = await status.service.async_get_document("lovelace")
    assert discovery["server"]["read_at"] > before["server"]["read_at"]
    assert discovery["server"]["analyzed_at"] == document["analyzed_at"]
    assert discovery["server"]["static"] == len(document["static"]) > 0
    # Nothing has reported a render yet: both report lines are empty.
    for observer in ("panel", "browser"):
        assert {
            key: discovery[observer][key]
            for key in ("ids", "missing", "outside", "last")
        } == {"ids": 0, "missing": 0, "outside": 0, "last": None}
    assert discovery["panel"]["added"] == 0


async def test_a_render_report_is_counted_by_observer_and_against_the_filter(
    status: Core,
) -> None:
    status.hass.states.async_set("sensor.only_at_render", "1")
    response = await _send(
        status.admin,
        {
            "type": "panel_assistant/browser_filter_report",
            "dashboard": "lovelace",
            "view": "room",
            "read": ["light.static", "sensor.only_at_render"],
            "missing": [],
            "dropped": 0,
            "complete": False,
        },
    )
    assert response["success"] and response["result"]["accepted"] == 2, response
    await _wait_saved(
        status.hass, "lovelace", {"light.static", "sensor.only_at_render"}
    )
    discovery = await _discovery(status)
    browser = discovery["browser"]
    assert browser["ids"] == 2 and browser["missing"] == 0
    # light.static is in the saved configuration; the other is render-only.
    assert browser["outside"] == 1
    assert isinstance(browser["last"], str)
    assert discovery["panel"]["ids"] == 0


async def test_hourly_and_save_reads_move_each_dashboards_read_time(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hourly check reads every served dashboard, YAML and storage alike,
    and a save reads again; the tab shows the time of each read.
    """
    path = Path(hass.config.path("hourly.yaml"))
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
                    "dashboard-hourly": {
                        "mode": "yaml",
                        "title": "Hourly",
                        "filename": "hourly.yaml",
                    }
                }
            }
        },
    )
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 0.01)
    hass.states.async_set("light.first", "off")
    storage = hass.data[LOVELACE_DATA].dashboards[None]
    config = {"views": [{"cards": [{"type": "entities", "entities": ["light.first"]}]}]}
    await storage.async_save(config)
    service = await documents.async_setup_filter_documents(hass)
    await service.async_set_panel_scope("yaml-panel", "dashboard-hourly", None)
    await service.async_set_panel_scope("storage-panel", "lovelace", None)
    await _settle(hass)
    keys = ("dashboard-hourly", "lovelace")
    before = {key: service.config_reads[key]["at"] for key in keys}
    # The callback the hourly timer runs, through the real debounce.
    await service.async_reread_yaml()
    await _settle(hass)
    hourly = {key: service.config_reads[key]["at"] for key in keys}
    assert all(hourly[key] > before[key] for key in keys)
    await storage.async_save(config)
    await _settle(hass)
    assert service.config_reads["lovelace"]["at"] > hourly["lovelace"]
