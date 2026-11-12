"""Exercise saved entity-filter review documents through the admin WebSocket API."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant import entity_filter_review as review
from custom_components.panel_assistant.entity_filter_analyzer import (
    AnalysisResult,
    Finding,
)

WsFactory = Callable[..., Awaitable[Any]]
_COMMAND = "panel_assistant/entity_filter/"
_FINDING = Finding(
    "runtime_coverage", "room", "dashboard.views[0].cards[0]", "custom:example"
)


async def _request(client: Any, command: str, **payload: Any) -> dict[str, Any]:
    await client.send_json_auto_id({"type": _COMMAND + command, **payload})
    return await client.receive_json()


async def _success(client: Any, command: str, **payload: Any) -> Any:
    response = await _request(client, command, **payload)
    assert response["success"], response
    return response["result"]


@pytest.fixture
async def admin(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> Any:
    """Use installed Core dashboards, authentication, storage and WS dispatch."""
    assert await async_setup_component(hass, "lovelace", {})
    await (
        hass.data[LOVELACE_DATA]
        .dashboards[None]
        .async_save(
            {"title": "Room controls", "views": [{"path": "room", "cards": []}]}
        )
    )
    hass.states.async_set("light.room", "off")
    hass.states.async_set("sensor.extra", "0")
    er.async_get(hass).async_get_or_create(
        "sensor", "test", "offline", suggested_object_id="offline"
    )
    monkeypatch.setattr(
        review,
        "async_analyze_dashboard",
        AsyncMock(
            return_value=AnalysisResult(
                None,
                static=frozenset({"light.room"}),
                candidates=frozenset({"sensor.future"}),
                findings=(_FINDING,),
            )
        ),
    )
    await review.async_setup_entity_filter(hass)
    return await hass_ws_client(hass)


async def _update(client: Any, document: dict[str, Any], **changes: Any) -> Any:
    return await _success(
        client,
        "update",
        dashboard="lovelace",
        revision=document["revision"],
        **(
            {
                "pins": document["pins"],
                "exclusions": document["exclusions"],
                "acknowledged": [
                    finding["id"]
                    for finding in document["findings"]
                    if finding["acknowledged"]
                ],
            }
            | changes
        ),
    )


async def test_dashboard_list_and_initial_review_document(admin: Any) -> None:
    """The editor can discover a dashboard before an administrator analyzes it."""
    dashboards = await _success(admin, "list")
    assert dashboards["available"] is True
    listed = next(
        row for row in dashboards["dashboards"] if row["dashboard"] == "lovelace"
    )
    document = await _success(admin, "get", dashboard="lovelace")
    assert document["dashboard"] == "lovelace"
    assert document["title"] == listed["title"]
    assert document["static"] == document["pins"] == document["exclusions"] == []
    assert document["preview"] == []
    assert document["prototype"] is True
    assert document["serving"] is False


@pytest.mark.parametrize("command", ["list", "get", "analyze", "update"])
async def test_only_admins_can_access_review_commands(
    hass: HomeAssistant,
    admin: Any,
    hass_ws_client: WsFactory,
    hass_read_only_access_token: str,
    command: str,
) -> None:
    """A panel token cannot inspect or edit the administrator's saved review."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    payload: dict[str, Any] = {} if command == "list" else {"dashboard": "lovelace"}
    if command == "update":
        payload.update(revision=0, pins=[], exclusions=[], acknowledged=[])
    response = await _request(client, command, **payload)
    assert not response["success"]
    assert response["error"]["code"] == "unauthorized"
    document = await _success(admin, "get", dashboard="lovelace")
    assert not document["pins"] and not document["static"]


async def test_analyze_exposes_snapshot_and_stable_reviewable_findings(
    admin: Any,
) -> None:
    """The caller receives a saved snapshot, and repeated notices retain identity."""
    document = await _success(admin, "analyze", dashboard="lovelace")
    assert document["analysis_available"] is True
    assert document["analyzed_at"]
    assert document["static"] == document["preview"] == ["light.room"]
    assert document["candidates"] == ["sensor.future"]
    finding = document["findings"][0]
    assert finding["id"]
    assert (finding["type"], finding["view"], finding["source"], finding["reason"]) == (
        _FINDING.type,
        _FINDING.view,
        _FINDING.source,
        _FINDING.reason,
    )
    assert finding["acknowledged"] is False
    repeated = await _success(admin, "analyze", dashboard="lovelace")
    assert repeated["findings"][0]["id"] == finding["id"]
    assert repeated["revision"] != document["revision"]


async def test_manual_edits_and_acknowledgment_survive_analysis_and_storage(
    hass: HomeAssistant, admin: Any
) -> None:
    """Reanalysis preserves an owner's pins, confirmed exclusions and review choice."""
    document = await _success(admin, "analyze", dashboard="lovelace")
    updated = await _update(
        admin,
        document,
        pins=["sensor.extra", "sensor.offline"],
        exclusions=["light.room"],
        acknowledged=[document["findings"][0]["id"]],
        confirm_exclusions=True,
    )
    assert updated["preview"] == ["sensor.extra", "sensor.offline"]
    assert updated["findings"][0]["acknowledged"] is True
    reanalyzed = await _success(admin, "analyze", dashboard="lovelace")
    assert reanalyzed["pins"] == ["sensor.extra", "sensor.offline"]
    assert reanalyzed["exclusions"] == ["light.room"]
    assert reanalyzed["preview"] == updated["preview"]
    assert reanalyzed["findings"][0]["acknowledged"] is True
    assert reanalyzed["serving"] is False
    stored = await Store(hass, 1, "panel_assistant.entity_filter_review").async_load()
    assert stored is not None
    # Read a fresh Core Store rather than inspecting the backend's in-memory cache.
    saved = stored["documents"]["lovelace"]
    assert saved["pins"] == updated["pins"]
    assert saved["exclusions"] == ["light.room"]
    assert saved["findings"][0]["id"] == document["findings"][0]["id"]
    assert saved["findings"][0]["acknowledged"] is True


async def test_stale_revision_cannot_overwrite_another_edit(admin: Any) -> None:
    """A tab with an older revision must refetch rather than silently discard edits."""
    original = await _success(admin, "get", dashboard="lovelace")
    saved = await _update(admin, original, pins=["sensor.extra"])
    response = await _request(
        admin,
        "update",
        dashboard="lovelace",
        revision=original["revision"],
        pins=["sensor.offline"],
        exclusions=[],
        acknowledged=[],
    )
    assert not response["success"]
    assert response["error"]["code"] == "stale_revision"
    current = await _success(admin, "get", dashboard="lovelace")
    assert current["revision"] == saved["revision"]
    assert current["pins"] == ["sensor.extra"]


async def test_simultaneous_edits_cannot_both_commit_the_same_revision(
    hass: HomeAssistant, admin: Any, hass_ws_client: WsFactory
) -> None:
    """Revision comparison and persistence form one atomic owner edit."""
    other = await hass_ws_client(hass)
    original = await _success(admin, "get", dashboard="lovelace")
    results = await asyncio.gather(
        *(
            _request(
                client,
                "update",
                dashboard="lovelace",
                revision=original["revision"],
                pins=[entity_id],
                exclusions=[],
                acknowledged=[],
            )
            for client, entity_id in (
                (admin, "sensor.extra"),
                (other, "sensor.offline"),
            )
        )
    )
    assert sorted(response["success"] for response in results) == [False, True]
    loser = next(response for response in results if not response["success"])
    assert loser["error"]["code"] == "stale_revision"
    winner = next(response["result"] for response in results if response["success"])
    current = await _success(admin, "get", dashboard="lovelace")
    assert current["pins"] == winner["pins"]
    assert current["revision"] == winner["revision"]


@pytest.mark.parametrize("field", ["pins", "exclusions"])
@pytest.mark.parametrize(
    "entity_id", ["dotless", "sensor.BAD", "sensor.bad*", "s." + "x" * 254]
)
async def test_invalid_panel_entity_ids_reject_the_entire_edit(
    admin: Any, field: str, entity_id: str
) -> None:
    """Invalid input cannot be silently dropped while the rest of an edit saves."""
    document = await _success(admin, "get", dashboard="lovelace")
    response = await _request(
        admin,
        "update",
        dashboard="lovelace",
        revision=document["revision"],
        **(
            {"pins": ["sensor.extra"], "exclusions": [], "acknowledged": []}
            | {field: ["sensor.offline", entity_id]}
        ),
    )
    assert not response["success"]
    assert response["error"]["code"] == "invalid_entity_id"
    current = await _success(admin, "get", dashboard="lovelace")
    assert current["revision"] == document["revision"]
    assert current["pins"] == current["exclusions"] == []


async def test_static_exclusion_requires_confirmation_before_saving(admin: Any) -> None:
    """The backend independently requires confirmation when removing a static id."""
    document = await _success(admin, "analyze", dashboard="lovelace")
    response = await _request(
        admin,
        "update",
        dashboard="lovelace",
        revision=document["revision"],
        pins=[],
        exclusions=["light.room"],
        acknowledged=[],
    )
    assert not response["success"]
    assert response["error"]["code"] == "exclusion_confirmation_required"
    unchanged = await _success(admin, "get", dashboard="lovelace")
    assert unchanged["revision"] == document["revision"]
    assert unchanged["preview"] == ["light.room"]
    saved = await _update(
        admin, unchanged, exclusions=["light.room"], confirm_exclusions=True
    )
    assert saved["exclusions"] == ["light.room"]
    assert saved["preview"] == []


@pytest.mark.parametrize("raises", [False, True])
async def test_unavailable_analysis_retains_previous_static_and_manual_edits(
    admin: Any, monkeypatch: pytest.MonkeyPatch, raises: bool
) -> None:
    """A failed read cannot replace the last usable dependency snapshot with empty."""
    document = await _success(admin, "analyze", dashboard="lovelace")
    edited = await _update(admin, document, pins=["sensor.extra"])
    monkeypatch.setattr(
        review,
        "async_analyze_dashboard",
        AsyncMock(side_effect=RuntimeError("Unavailable Core adapter"))
        if raises
        else AsyncMock(return_value=AnalysisResult(None, available=False)),
    )
    unavailable = await _success(admin, "analyze", dashboard="lovelace")
    assert unavailable["analysis_available"] is False
    assert unavailable["static"] == edited["static"] == ["light.room"]
    assert unavailable["pins"] == ["sensor.extra"]
    assert unavailable["preview"] == ["light.room", "sensor.extra"]
    fetched = await _success(admin, "get", dashboard="lovelace")
    assert fetched["static"] == unavailable["static"]
    assert fetched["pins"] == unavailable["pins"]


async def test_unsupported_core_dashboard_registry_reports_unavailable_without_edits(
    hass: HomeAssistant, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An incompatible Core layout cannot reset an already saved proposal."""
    document = await _success(admin, "analyze", dashboard="lovelace")
    saved = await _update(admin, document, pins=["sensor.extra"])
    with monkeypatch.context() as patch:
        patch.setattr(hass.data[LOVELACE_DATA], "dashboards", [])
        listing = await _success(admin, "list")
        assert listing["available"] is False
        assert listing["dashboards"] == []
        assert listing["error"] == "analysis_unavailable"
        for command in ("get", "analyze"):
            response = await _request(admin, command, dashboard="lovelace")
            assert not response["success"]
            assert response["error"]["code"] == "analysis_unavailable"
    unchanged = await _success(admin, "get", dashboard="lovelace")
    assert unchanged == saved


async def test_unavailable_result_preserves_prior_review_and_exposes_limit_finding(
    admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed oversized proposal still tells the owner how far it exceeded the cap."""
    document = await _success(admin, "analyze", dashboard="lovelace")
    original_finding_id = document["findings"][0]["id"]
    saved = await _update(admin, document, acknowledged=[original_finding_id])
    monkeypatch.setattr(
        review,
        "async_analyze_dashboard",
        AsyncMock(
            return_value=AnalysisResult(
                None,
                available=False,
                findings=(
                    Finding(
                        "result_limit",
                        "dashboard",
                        "dashboard",
                        "combined static result exceeds panel limit",
                        size=50001,
                        limit=50000,
                    ),
                ),
            )
        ),
    )
    unavailable = await _success(admin, "analyze", dashboard="lovelace")
    assert unavailable["analysis_available"] is False
    assert unavailable["static"] == saved["static"] == ["light.room"]
    previous = next(
        finding
        for finding in unavailable["findings"]
        if finding["id"] == original_finding_id
    )
    assert previous["acknowledged"] is True
    failure = next(
        (
            finding
            for finding in unavailable["findings"]
            if finding["type"] == "result_limit"
        ),
        None,
    )
    assert failure is not None, unavailable["findings"]
    assert (failure["size"], failure["limit"]) == (50001, 50000)
    assert failure["acknowledged"] is False
    fetched = await _success(admin, "get", dashboard="lovelace")
    assert fetched["findings"] == unavailable["findings"]
    assert fetched["static"] == unavailable["static"]


@pytest.mark.parametrize("command", ["get", "analyze"])
async def test_unknown_dashboard_never_creates_or_changes_a_review(
    admin: Any, command: str
) -> None:
    """A stale dashboard URL is rejected while existing owner edits survive."""
    original = await _success(admin, "get", dashboard="lovelace")
    saved = await _update(admin, original, pins=["sensor.extra"])
    response = await _request(admin, command, dashboard="no-such-dashboard")
    assert not response["success"]
    assert response["error"]["code"] == "unknown_dashboard"
    unchanged = await _success(admin, "get", dashboard="lovelace")
    assert unchanged == saved
