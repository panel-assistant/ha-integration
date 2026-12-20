"""Read-only status and promoted read-day facts through actual Core WS callers."""

import copy
import json
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.frontend import DATA_PANELS
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_admin as admin_api
from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.const import DOMAIN

from .test_entity_filter_admin import _config, _request, _success, _wait_document
from .test_entity_filter_admin import admin as admin

PATH = "dashboard-status"
TITLE = "Current registered room"


async def _dashboard(client: Any, action: str, **payload: Any) -> dict[str, Any]:
    await client.send_json_auto_id({"type": "lovelace/dashboards/" + action, **payload})
    response = await client.receive_json()
    assert response["success"], response
    return response["result"]


@pytest.fixture
async def named(
    hass: HomeAssistant, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> tuple[Any, documents.EntityFilterDocuments, dict[str, Any]]:
    created = await _dashboard(
        admin,
        "create",
        url_path=PATH,
        title=TITLE,
        mode="storage",
        require_admin=False,
        show_in_sidebar=True,
    )
    await hass.data[LOVELACE_DATA].dashboards[PATH].async_save(_config())
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    await service.async_set_panel_scope("status-panel", PATH, None)
    await _wait_document(service, dashboard=PATH)
    # Hold background reconciliation outside these transient registry/read
    # witnesses; explicit refresh remains available and no timer is observed.
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    return admin, service, created


async def _metadata_pair(client: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    listing = await _success(client, "list")
    detail = await _success(client, "get", dashboard=PATH)
    row = next(
        item for item in listing["documents"]["items"] if item["dashboard"] == PATH
    )
    return row, detail["document"]


@pytest.mark.parametrize("status", ["registered", "missing", "replaced", "unavailable"])
async def test_registration_metadata_does_not_borrow_a_replacement_title(
    hass: HomeAssistant,
    named: tuple[Any, documents.EntityFilterDocuments, dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    status: str,
) -> None:
    client, service, _ = named
    before = await service.async_get_document(PATH)
    if status == "missing":
        monkeypatch.delitem(hass.data[DATA_PANELS], PATH)
    elif status == "replaced":
        metadata = hass.data[LOVELACE_DATA].dashboards[PATH].config
        monkeypatch.setitem(metadata, "id", "another-incarnation")
        monkeypatch.setitem(metadata, "title", "Replacement private title")
    elif status == "unavailable":
        monkeypatch.setattr(hass.data[LOVELACE_DATA], "dashboards", [])
    for result in await _metadata_pair(client):
        assert result["registration_status"] == status
        assert result["title"] == (TITLE if status == "registered" else None)
        assert result["coverage"] == {"status": "unqualified"}
        assert result["panel_status"] == {"status": "unavailable"}
    assert await service.async_get_document(PATH) == before


async def test_pending_real_delete_recreate_does_not_reuse_old_title_identity(
    hass: HomeAssistant,
    named: tuple[Any, documents.EntityFilterDocuments, dict[str, Any]],
) -> None:
    client, service, created = named
    before = await service.async_get_document(PATH)
    await _dashboard(client, "delete", dashboard_id=created["id"])
    recreated = await _dashboard(
        client,
        "create",
        url_path=PATH,
        title="Recreated title",
        mode="storage",
        require_admin=False,
        show_in_sidebar=True,
    )
    # Core reuses the path-derived metadata ID. The delivered delete event,
    # rather than string identity alone, fences the retained old document.
    assert recreated["id"] == created["id"]
    assert (
        hass.data[LOVELACE_DATA].dashboards[PATH].config["title"] == "Recreated title"
    )
    for result in await _metadata_pair(client):
        assert result["registration_status"] == "replaced"
        assert result["title"] is None
        assert result["incarnation"] == before["incarnation"]
    assert await service.async_get_document(PATH) == before


async def test_default_dashboard_has_registration_safe_title(
    hass: HomeAssistant, admin: Any
) -> None:
    result = await _success(admin, "get", dashboard="lovelace")
    assert result["document"]["registration_status"] == "registered"
    assert result["document"]["title"] == "lovelace"


async def test_projected_days_are_promoted_facts_and_reads_are_conservative(
    hass: HomeAssistant,
    named: tuple[Any, documents.EntityFilterDocuments, dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, service, _ = named
    async with service.lock:
        document = service.documents[PATH]
        document["report_day"] = 23
        document["observed"] = {
            "sensor.second": {"last_day": 17},
            "sensor.promoted": {"last_day": 0},
        }
        document["raw_observations"] = {
            "ids": {
                "light.first": {"last_day": 99, "principal": "private-principal"},
                "sensor.raw_only": {"last_day": 99, "lease": "private-lease"},
            },
            "bytes": 111,
            "dropped": {},
        }
        document["audits"] = {"room": {"lease": "private-audit", "complete": True}}
        document["last_change"] = {
            "at": "2026-11-13T22:10:00+00:00",
            "reasons": ["manual"],
            "added": ["light.first"],
            "removed": ["sensor.old", "sensor.older"],
        }
        before = copy.deepcopy(document)
    monkeypatch.setattr(
        Store, "async_save", AsyncMock(side_effect=AssertionError("read saved"))
    )
    monkeypatch.setattr(
        documents,
        "async_analyze_dashboard",
        AsyncMock(side_effect=AssertionError("read analyzed")),
    )
    result = await _success(client, "get", dashboard=PATH)
    listing = await _success(client, "list")
    row = next(
        item for item in listing["documents"]["items"] if item["dashboard"] == PATH
    )
    for metadata in (row, result["document"]):
        assert metadata["report_day"] == 23
        assert metadata["last_change"] == {
            "at": "2026-11-13T22:10:00+00:00",
            "reasons": ["manual"],
            "added": 1,
            "removed": 2,
        }
        assert metadata["coverage"] == {"status": "unqualified"}
        assert metadata["panel_status"] == {"status": "unavailable"}
    rows = {item["entity_id"]: item for item in result["entities"]["items"]}
    assert rows["sensor.second"]["last_read_report_day"] == 17
    assert rows["sensor.promoted"]["last_read_report_day"] == 0
    assert rows["light.first"]["last_read_report_day"] is None
    assert rows["sensor.future"]["last_read_report_day"] is None
    assert "sensor.raw_only" not in rows
    assert "private-" not in json.dumps([result, listing])
    assert await service.async_get_document(PATH) == before


@pytest.mark.parametrize(
    "change", ["title", "registration", "report_day", "offpage_day"]
)
async def test_snapshot_fences_projection_only_changes_without_membership_revision(
    hass: HomeAssistant,
    named: tuple[Any, documents.EntityFilterDocuments, dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    client, service, _ = named
    async with service.lock:
        service.documents[PATH]["observed"] = {"sensor.second": {"last_day": 3}}
    first = await _success(client, "get", dashboard=PATH, limit=1)
    assert first["entities"]["items"][0]["entity_id"] == "light.first"
    if change == "title":
        monkeypatch.setitem(
            hass.data[LOVELACE_DATA].dashboards[PATH].config, "title", "New title"
        )
    elif change == "registration":
        monkeypatch.delitem(hass.data[DATA_PANELS], PATH)
    else:
        async with service.lock:
            document = service.documents[PATH]
            if change == "report_day":
                document["report_day"] += 1
            else:
                document["observed"]["sensor.second"]["last_day"] += 1
    changed = await _request(
        client,
        "get",
        dashboard=PATH,
        offset=1,
        limit=1,
        snapshot=first["snapshot"],
    )
    assert changed["success"] is False, changed
    assert changed["error"]["code"] == "snapshot_changed"
    current = await _success(client, "get", dashboard=PATH)
    assert current["snapshot"] != first["snapshot"]
    assert current["document"]["revision"] == first["document"]["revision"]
    assert current["document"]["counts"] == first["document"]["counts"]


@pytest.mark.parametrize("character,success", [("a", True), ("é", False)])
async def test_projected_title_obeys_complete_utf8_response_cap(
    hass: HomeAssistant,
    named: tuple[Any, documents.EntityFilterDocuments, dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    character: str,
    success: bool,
) -> None:
    client, _, _ = named
    monkeypatch.setitem(
        hass.data[LOVELACE_DATA].dashboards[PATH].config,
        "title",
        character * (admin_api.MAX_RESPONSE_BYTES // 2),
    )
    response = await _request(client, "get", dashboard=PATH)
    assert response["success"] is success, response
    if not success:
        assert response["error"]["code"] == "snapshot_too_large"
    else:
        assert response["result"]["document"]["title"] == character * (
            admin_api.MAX_RESPONSE_BYTES // 2
        )
