"""Read authoritative documents through Core's administrator WebSocket commands."""

import asyncio
import copy
import json
from collections.abc import Awaitable, Callable
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.auth.const import GROUP_ID_READ_ONLY
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from homeassistant.util.file import WriteError

from custom_components.panel_assistant import (
    entity_filter_admin as admin_api,
)
from custom_components.panel_assistant import (
    entity_filter_documents as documents,
)
from custom_components.panel_assistant import (
    entity_filter_review as review,
)
from custom_components.panel_assistant.const import DOMAIN

WsFactory = Callable[..., Awaitable[Any]]
_PREFIX = "panel_assistant/entity_filter/document/"


def _config(custom_type: str = "custom:unknown") -> dict[str, Any]:
    return {
        "views": [
            {
                "path": "room",
                "cards": [
                    {
                        "type": "entities",
                        "entities": ["light.first", "sensor.second", "sensor.future"],
                    },
                    {"type": custom_type},
                ],
            }
        ]
    }


async def _wait_document(
    service: documents.EntityFilterDocuments,
    source_revision: int = 1,
    *,
    dashboard: str = "lovelace",
    contains_static: str | None = None,
) -> dict[str, Any]:
    async with asyncio.timeout(5):
        while True:
            current = await service.async_get_document(dashboard)
            if (
                current is not None
                and current["analysis_available"]
                and current["source_revision"] >= source_revision
                and (contains_static is None or contains_static in current["static"])
            ):
                return current
            await asyncio.sleep(0.01)


async def _request(client: Any, command: str, **payload: Any) -> dict[str, Any]:
    await client.send_json_auto_id({"type": _PREFIX + command, **payload})
    return await client.receive_json()


async def _success(client: Any, command: str, **payload: Any) -> dict[str, Any]:
    response = await _request(client, command, **payload)
    assert response["success"], response
    return response["result"]


@pytest.fixture
async def admin(
    hass: HomeAssistant, hass_ws_client: WsFactory, monkeypatch: pytest.MonkeyPatch
) -> Any:
    assert await async_setup_component(hass, "lovelace", {})
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 0.01)
    hass.states.async_set("light.first", "off")
    hass.states.async_set("sensor.second", "0")
    await hass.data[LOVELACE_DATA].dashboards[None].async_save(_config())
    await review.async_setup_entity_filter(hass)
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    await service.async_set_panel_scope("test-panel", "lovelace", None)
    await _wait_document(service)
    return await hass_ws_client(hass)


async def test_authoritative_reads_leave_proposals_documents_and_storage_unchanged(
    hass: HomeAssistant, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Inspection reads actual C5 data without analyzing, saving or editing it."""
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    monkeypatch.setattr(
        Store,
        "async_save",
        AsyncMock(side_effect=AssertionError("read attempted save")),
    )
    monkeypatch.setattr(
        documents,
        "async_analyze_dashboard",
        AsyncMock(side_effect=AssertionError("read attempted analysis")),
    )
    listing = await _success(admin, "list")
    assert listing["read_only"] is True and listing["serving"] is False
    assert [row["dashboard"] for row in listing["documents"]["items"]] == ["lovelace"]
    current = await _success(admin, "get", dashboard="lovelace")
    assert current["document"]["incarnation"] == before["incarnation"]
    assert current["document"]["source_binding"] == before["source_binding"]
    assert {row["entity_id"] for row in current["entities"]["items"]} == {
        "light.first",
        "sensor.second",
        "sensor.future",
    }
    assert current["findings"]["total"] > 0
    await admin.send_json_auto_id(
        {"type": "panel_assistant/entity_filter/get", "dashboard": "lovelace"}
    )
    proposal = (await admin.receive_json())["result"]
    assert proposal["prototype"] is True and proposal["static"] == []
    assert await service.async_get_document("lovelace") == before


async def test_effective_membership_and_raw_diagnostics_remain_separate(
    hass: HomeAssistant, admin: Any
) -> None:
    """Raw diagnostic principals/tokens and retired storage paths are not a read API."""
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    async with service.lock:
        document = service.documents["lovelace"]
        document["pins"] = ["light.first"]
        document["exclusions"] = ["sensor.second"]
        document["observed"] = {"sensor.observed": {"last_day": 0}}
        document["raw_observations"] = {
            "ids": {"sensor.raw": {"principal": "private-principal"}},
            "bytes": 99,
            "dropped": {"capacity": 3},
        }
        document["audits"] = {"room": {"lease": "private-lease"}}
        document["source_binding"]["lease"] = "private-binding-lease"
        service.retired.append({"storage_key": "private-retired-key"})
    before = copy.deepcopy(document)
    result = await _success(admin, "get", dashboard="lovelace")
    rows = {row["entity_id"]: row for row in result["entities"]["items"]}
    assert rows["light.first"]["static"] and rows["light.first"]["pinned"]
    assert rows["sensor.second"]["excluded"]
    assert rows["sensor.observed"]["observed"]
    assert rows["sensor.future"]["candidate"]
    assert "sensor.raw" not in rows
    assert result["document"]["raw_diagnostics"] == {
        "ids": 1,
        "bytes": 99,
        "dropped": {"capacity": 3},
    }
    listing = await _success(admin, "list")
    encoded = json.dumps([result, listing])
    assert "private-" not in encoded
    assert "source_hash" not in result["document"]
    assert await service.async_get_document("lovelace") == before


async def test_changed_core_layout_reports_unavailable_with_last_good_ids(
    hass: HomeAssistant, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Global adapter failure cannot turn a retained result into current analysis."""
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    with monkeypatch.context() as patch:
        patch.setattr(hass.data[LOVELACE_DATA], "dashboards", [])
        await service.async_refresh()
        listing = await _success(admin, "list")
        current = await _success(admin, "get", dashboard="lovelace")
        assert listing["unavailable"] == "analysis_unavailable"
        for metadata in (
            listing["documents"]["items"][0],
            current["document"],
        ):
            assert metadata["unavailable"] == "analysis_unavailable"
            assert metadata["analysis_available"] is False
            assert metadata["last_good"] is True
        assert {
            row["entity_id"] for row in current["entities"]["items"] if row["static"]
        } == set(before["static"])
        assert await service.async_get_document("lovelace") == before


async def test_document_unavailability_precedes_global_adapter_and_index_status(
    hass: HomeAssistant, admin: Any
) -> None:
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    async with service.lock:
        service.unavailable.update(
            adapter="analysis_unavailable", index="invalid_document"
        )
        service.unavailable["lovelace"] = "invalid_document"
    current = await _success(admin, "get", dashboard="lovelace")
    listing = await _success(admin, "list")
    assert current["document"]["unavailable"] == "invalid_document"
    assert listing["documents"]["items"][0]["unavailable"] == "invalid_document"
    async with service.lock:
        service.unavailable.pop("lovelace")
        service.unavailable.pop("adapter")
    current = await _success(admin, "get", dashboard="lovelace")
    listing = await _success(admin, "list")
    assert current["document"]["unavailable"] == "invalid_document"
    assert listing["unavailable"] == "invalid_document"


async def test_entity_and_finding_pages_have_independent_bounds_and_a_snapshot(
    admin: Any,
) -> None:
    first = await _success(
        admin, "get", dashboard="lovelace", limit=1, findings_limit=1
    )
    assert len(first["entities"]["items"]) == 1
    assert first["entities"]["total"] == 3
    assert first["entities"]["next_offset"] == 1
    assert len(first["findings"]["items"]) == 1
    next_page = await _success(
        admin,
        "get",
        dashboard="lovelace",
        offset=1,
        limit=2,
        snapshot=first["snapshot"],
        incarnation=first["document"]["incarnation"],
        findings_offset=first["findings"]["total"],
    )
    assert next_page["snapshot"] == first["snapshot"]
    ids = [row["entity_id"] for row in first["entities"]["items"]]
    ids.extend(row["entity_id"] for row in next_page["entities"]["items"])
    assert ids == ["light.first", "sensor.future", "sensor.second"]
    assert next_page["entities"]["next_offset"] is None
    assert next_page["findings"]["items"] == []


async def test_snapshot_fences_finding_changes_without_effective_revision_change(
    hass: HomeAssistant, admin: Any
) -> None:
    first = await _success(admin, "get", dashboard="lovelace", limit=1)
    await hass.data[LOVELACE_DATA].dashboards[None].async_save(_config("custom:other"))
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    await _wait_document(service, first["document"]["source_revision"] + 1)
    changed = await _request(
        admin, "get", dashboard="lovelace", offset=1, snapshot=first["snapshot"]
    )
    assert changed["error"]["code"] == "snapshot_changed"
    current = await _success(admin, "get", dashboard="lovelace")
    assert current["document"]["revision"] == first["document"]["revision"]
    assert current["snapshot"] != first["snapshot"]


@pytest.mark.parametrize("command", ["list", "get"])
async def test_non_administrators_cannot_read_authoritative_documents(
    hass: HomeAssistant,
    admin: Any,
    hass_ws_client: WsFactory,
    hass_read_only_access_token: str,
    command: str,
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    payload = {"dashboard": "lovelace"} if command == "get" else {}
    response = await _request(client, command, **payload)
    assert response["error"]["code"] == "unauthorized"


@pytest.mark.parametrize("command", ["list", "get"])
async def test_admin_revocation_while_waiting_for_document_lock_prevents_reply_data(
    hass: HomeAssistant, admin: Any, hass_admin_user: Any, command: str
) -> None:
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    await service.lock.acquire()
    try:
        payload = {"dashboard": "lovelace"} if command == "get" else {}
        await admin.send_json_auto_id({"type": _PREFIX + command, **payload})
        # Core continues dispatching while the earlier asynchronous request is
        # blocked. A real ping proves that request crossed command admission.
        await admin.send_json_auto_id({"type": "ping"})
        assert (await admin.receive_json())["type"] == "pong"
        await hass.auth.async_update_user(
            hass_admin_user, group_ids=[GROUP_ID_READ_ONLY]
        )
    finally:
        service.lock.release()
    response = await admin.receive_json()
    assert not response["success"]
    assert response["error"]["code"] == "unauthorized"
    assert "result" not in response


async def test_unknown_or_old_incarnation_never_creates_or_substitutes_a_document(
    hass: HomeAssistant, admin: Any
) -> None:
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = copy.deepcopy(service.documents)
    unknown = await _request(admin, "get", dashboard="not-a-dashboard")
    assert unknown["error"]["code"] == "not_found"
    old = await _request(
        admin, "get", dashboard="lovelace", incarnation="old-incarnation"
    )
    assert old["error"]["code"] == "stale_incarnation"
    assert service.documents == before


@pytest.mark.parametrize("length", [65, 256])
async def test_registered_long_dashboard_keys_remain_readable(
    hass: HomeAssistant, admin: Any, length: int
) -> None:
    """Read the same dashboard keys that Core and the document service accept."""
    dashboard = "dashboard-" + "a" * (length - len("dashboard-"))
    await admin.send_json_auto_id(
        {
            "type": "lovelace/dashboards/create",
            "url_path": dashboard,
            "title": "Long dashboard",
            "mode": "storage",
            "require_admin": False,
            "show_in_sidebar": True,
        }
    )
    assert (await admin.receive_json())["success"]
    await hass.data[LOVELACE_DATA].dashboards[dashboard].async_save(_config())
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    await service.async_set_panel_scope("long-panel", dashboard, None)
    document = await _wait_document(service, dashboard=dashboard)
    listing = await _success(admin, "list")
    assert dashboard in {item["dashboard"] for item in listing["documents"]["items"]}
    result = await _success(
        admin, "get", dashboard=dashboard, incarnation=document["incarnation"]
    )
    assert result["document"]["dashboard"] == dashboard
    assert {row["entity_id"] for row in result["entities"]["items"]} == {
        "light.first",
        "sensor.second",
        "sensor.future",
    }


async def test_disconnecting_during_lock_wait_leaves_later_reads_usable(
    hass: HomeAssistant, admin: Any, hass_ws_client: WsFactory
) -> None:
    """Closing the real socket releases its pending read's connection lifetime."""
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    await service.lock.acquire()
    try:
        await admin.send_json_auto_id(
            {"type": _PREFIX + "get", "dashboard": "lovelace"}
        )
        await admin.send_json_auto_id({"type": "ping"})
        assert (await admin.receive_json())["type"] == "pong"
        await admin.close()
    finally:
        service.lock.release()
    await hass.async_block_till_done()
    other = await hass_ws_client(hass)
    current = await _success(other, "get", dashboard="lovelace")
    assert current["document"]["incarnation"] == before["incarnation"]
    assert await service.async_get_document("lovelace") == before


@pytest.mark.parametrize(
    "payload",
    [
        {"dashboard": "bad/path"},
        {"dashboard": "x" * 257},
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"offset": True},
        {"snapshot": "not-a-fingerprint"},
        {"pins": ["light.first"]},
    ],
)
async def test_read_schema_rejects_invalid_paging_keys_and_edit_payloads(
    admin: Any, payload: dict[str, Any]
) -> None:
    response = await _request(admin, "get", **({"dashboard": "lovelace"} | payload))
    assert response["error"]["code"] == "invalid_format"


@pytest.mark.parametrize("character,success", [("a", True), ("é", False)])
async def test_response_limit_counts_utf8_wire_bytes_not_characters(
    hass: HomeAssistant, admin: Any, character: str, success: bool
) -> None:
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    async with service.lock:
        service.documents["lovelace"]["findings"][0]["reason"] = character * (
            admin_api.MAX_RESPONSE_BYTES // 2
        )
    response = await _request(admin, "get", dashboard="lovelace")
    assert response["success"] is success
    if not success:
        assert response["error"]["code"] == "snapshot_too_large"


async def test_setup_and_unavailable_read_do_not_create_a_document_service(
    hass: HomeAssistant, hass_ws_client: WsFactory
) -> None:
    await admin_api.async_setup_filter_admin(hass)
    client = await hass_ws_client(hass)
    response = await _request(client, "list")
    assert response["error"]["code"] == "analysis_unavailable"
    assert documents.DATA_DOCUMENTS not in hass.data[DOMAIN]


async def _edit(
    client: Any,
    target_id: str,
    desired_mode: str,
    *,
    current: dict[str, Any] | None = None,
    **payload: Any,
) -> dict[str, Any]:
    current = current or await _success(client, "get", dashboard="lovelace")
    return await _request(
        client,
        "set_mode",
        **(
            {
                "dashboard": "lovelace",
                "entity_id": target_id,
                "mode": desired_mode,
                "incarnation": current["document"]["incarnation"],
                "edit_revision": current["document"]["edit_revision"],
            }
            | payload
        ),
    )


async def test_redundant_manual_pin_is_durable_without_claiming_panel_application(
    hass: HomeAssistant, admin: Any, hass_admin_user: Any
) -> None:
    before = await _success(admin, "get", dashboard="lovelace")
    response = await _edit(admin, "light.first", "pinned", current=before)
    assert response["success"], response
    result = response["result"]
    assert result["stored"] is True and result["serving"] is False
    assert result["mode"] == "pinned" and result["changed"] is True
    assert result["revision"] == before["document"]["revision"]
    assert result["edit_revision"] == before["document"]["edit_revision"] + 1
    current = await _success(admin, "get", dashboard="lovelace")
    assert current["read_only"] is True and current["serving"] is False
    assert current["document"]["edit_revision"] == result["edit_revision"]
    row = next(
        row for row in current["entities"]["items"] if row["entity_id"] == "light.first"
    )
    assert row["pinned"]
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    saved = await service.async_get_document("lovelace")
    entry = saved["manual_entries"]["light.first"]
    assert entry["actor"] == hass_admin_user.id and entry["at"]
    assert row["manual"] == entry
    repeated = await _edit(admin, "light.first", "pinned", current=current)
    assert repeated["success"] and repeated["result"]["changed"] is False
    assert repeated["result"]["edit_revision"] == result["edit_revision"]
    assert (await service.async_get_document("lovelace"))["manual_entries"] == saved[
        "manual_entries"
    ]
    stale_retry = await _edit(admin, "light.first", "pinned", current=before)
    assert stale_retry["error"]["code"] == "conflict"
    await admin.send_json_auto_id(
        {"type": "panel_assistant/entity_filter/get", "dashboard": "lovelace"}
    )
    assert (await admin.receive_json())["result"]["pins"] == []


async def test_same_edit_revision_cannot_commit_two_administrators_choices(
    hass: HomeAssistant, admin: Any, hass_ws_client: WsFactory
) -> None:
    other = await hass_ws_client(hass)
    before = await _success(admin, "get", dashboard="lovelace")
    results = await asyncio.gather(
        _edit(admin, "light.first", "pinned", current=before),
        _edit(other, "sensor.second", "pinned", current=before),
    )
    assert sum(result["success"] for result in results) == 1
    assert (
        next(result for result in results if not result["success"])["error"]["code"]
        == "conflict"
    )
    winner = next(result["result"] for result in results if result["success"])
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    saved = await service.async_get_document("lovelace")
    assert saved["pins"] == [winner["entity_id"]]
    assert saved["edit_revision"] == before["document"]["edit_revision"] + 1
    loser_id = (
        "sensor.second" if winner["entity_id"] == "light.first" else "light.first"
    )
    retry = await _edit(other, loser_id, "pinned")
    assert retry["success"]
    assert (await service.async_get_document("lovelace"))["pins"] == [
        "light.first",
        "sensor.second",
    ]


async def test_exclusion_requires_current_id_and_saved_source_confirmation(
    hass: HomeAssistant, admin: Any
) -> None:
    before = await _success(admin, "get", dashboard="lovelace")
    proofs = {
        row["entity_id"]: row.get("exclusion_confirmation")
        for row in before["entities"]["items"]
    }
    assert isinstance(proofs["light.first"], str)
    assert proofs["sensor.future"] is None
    absent = await _edit(admin, "light.first", "excluded", current=before)
    assert absent["error"]["code"] == "exclusion_confirmation_required"
    wrong_id = await _edit(
        admin,
        "light.first",
        "excluded",
        current=before,
        exclusion_confirmation=proofs["sensor.second"],
    )
    assert wrong_id["error"]["code"] == "exclusion_confirmation_required"
    await (
        hass.data[LOVELACE_DATA].dashboards[None].async_save(_config("custom:changed"))
    )
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    await _wait_document(service, before["document"]["source_revision"] + 1)
    old_source = await _edit(
        admin,
        "light.first",
        "excluded",
        current=before,
        exclusion_confirmation=proofs["light.first"],
    )
    assert old_source["error"]["code"] == "exclusion_confirmation_required"
    current = await _success(admin, "get", dashboard="lovelace")
    proof = next(
        row["exclusion_confirmation"]
        for row in current["entities"]["items"]
        if row["entity_id"] == "light.first"
    )
    response = await _edit(
        admin,
        "light.first",
        "excluded",
        current=current,
        exclusion_confirmation=proof,
    )
    assert response["success"] and response["result"]["mode"] == "excluded"


async def test_registry_only_pin_and_removal_of_missing_manual_intent(
    hass: HomeAssistant, admin: Any
) -> None:
    registry = er.async_get(hass)
    entry = registry.async_get_or_create(
        "sensor", "test", "manual-registry", suggested_object_id="registry_only"
    )
    assert hass.states.get(entry.entity_id) is None
    pinned = await _edit(admin, entry.entity_id, "pinned")
    assert pinned["success"], pinned
    unknown = await _edit(admin, "sensor.not_known", "pinned")
    assert unknown["error"]["code"] == "unknown_entity"
    registry.async_remove(entry.entity_id)
    automatic = await _edit(admin, entry.entity_id, "automatic")
    assert automatic["success"] and automatic["result"]["mode"] == "automatic"


async def test_structural_membership_change_invalidates_same_source_confirmation(
    hass: HomeAssistant, admin: Any
) -> None:
    previous = await _success(admin, "get", dashboard="lovelace")
    await (
        hass.data[LOVELACE_DATA]
        .dashboards[None]
        .async_save(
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
            }
        )
    )
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    await _wait_document(service, previous["document"]["source_revision"] + 1)
    before = await _success(admin, "get", dashboard="lovelace")
    proof = next(
        row["exclusion_confirmation"]
        for row in before["entities"]["items"]
        if row["entity_id"] == "sensor.second"
    )
    assert proof
    hass.states.async_set("sensor.new_member", "1")
    await _wait_document(service, contains_static="sensor.new_member")
    after = await _success(admin, "get", dashboard="lovelace")
    assert after["document"]["source_binding"] == before["document"]["source_binding"]
    refused = await _edit(
        admin,
        "sensor.second",
        "excluded",
        current=after,
        exclusion_confirmation=proof,
    )
    assert refused["error"]["code"] == "exclusion_confirmation_required"


async def test_non_administrator_cannot_change_manual_intent(
    hass: HomeAssistant,
    admin: Any,
    hass_ws_client: WsFactory,
    hass_read_only_access_token: str,
) -> None:
    current = await _success(admin, "get", dashboard="lovelace")
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    readonly = await hass_ws_client(hass, hass_read_only_access_token)
    response = await _edit(readonly, "light.first", "pinned", current=current)
    assert response["error"]["code"] == "unauthorized"
    assert await service.async_get_document("lovelace") == before


@pytest.mark.parametrize(
    "payload,code",
    [
        ({"dashboard": "not-a-dashboard"}, "not_found"),
        ({"incarnation": "old-incarnation"}, "stale_incarnation"),
    ],
)
async def test_manual_writer_never_creates_or_substitutes_an_unknown_identity(
    hass: HomeAssistant, admin: Any, payload: dict[str, str], code: str
) -> None:
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = copy.deepcopy(service.documents)
    response = await _edit(admin, "light.first", "pinned", **payload)
    assert response["error"]["code"] == code
    assert service.documents == before


async def test_manual_writer_accepts_exact_panel_id_length_boundary(
    hass: HomeAssistant, admin: Any
) -> None:
    entity_id = "sensor." + "x" * 248
    assert len(entity_id) == 255
    hass.states.async_set(entity_id, "1")
    response = await _edit(admin, entity_id, "pinned")
    assert response["success"], response
    assert response["result"]["entity_id"] == entity_id


async def test_manual_edit_rechecks_administrator_after_waiting_for_owner_lock(
    hass: HomeAssistant, admin: Any, hass_admin_user: Any
) -> None:
    current = await _success(admin, "get", dashboard="lovelace")
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    await service.lock.acquire()
    try:
        await admin.send_json_auto_id(
            {
                "type": _PREFIX + "set_mode",
                "dashboard": "lovelace",
                "entity_id": "light.first",
                "mode": "pinned",
                "incarnation": current["document"]["incarnation"],
                "edit_revision": current["document"]["edit_revision"],
            }
        )
        await admin.send_json_auto_id({"type": "ping"})
        assert (await admin.receive_json())["type"] == "pong"
        await hass.auth.async_update_user(
            hass_admin_user, group_ids=[GROUP_ID_READ_ONLY]
        )
    finally:
        service.lock.release()
    response = await admin.receive_json()
    assert response["error"]["code"] == "unauthorized"
    assert await service.async_get_document("lovelace") == before


async def test_manual_edit_disconnect_before_commit_keeps_document_unchanged(
    hass: HomeAssistant, admin: Any
) -> None:
    current = await _success(admin, "get", dashboard="lovelace")
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    await service.lock.acquire()
    try:
        await admin.send_json_auto_id(
            {
                "type": _PREFIX + "set_mode",
                "dashboard": "lovelace",
                "entity_id": "light.first",
                "mode": "pinned",
                "incarnation": current["document"]["incarnation"],
                "edit_revision": current["document"]["edit_revision"],
            }
        )
        await admin.send_json_auto_id({"type": "ping"})
        assert (await admin.receive_json())["type"] == "pong"
        await admin.close()
    finally:
        service.lock.release()
    await hass.async_block_till_done()
    assert await service.async_get_document("lovelace") == before


async def test_authorized_store_write_can_finish_but_revoked_user_receives_no_success(
    hass: HomeAssistant,
    admin: Any,
    hass_admin_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current = await _success(admin, "get", dashboard="lovelace")
    entered, release = asyncio.Event(), asyncio.Event()
    original = Store._async_write_data

    async def hold_store(self: Any, data: Any) -> None:
        if self.key == documents.storage_key("lovelace"):
            entered.set()
            await release.wait()
        await original(self, data)

    with monkeypatch.context() as patch:
        patch.setattr(Store, "_async_write_data", hold_store)
        request = asyncio.create_task(
            _edit(admin, "light.first", "pinned", current=current)
        )
        try:
            async with asyncio.timeout(5):
                await entered.wait()
            await hass.auth.async_update_user(
                hass_admin_user, group_ids=[GROUP_ID_READ_ONLY]
            )
        finally:
            release.set()
        response = await request
        assert response["error"]["code"] == "unauthorized" and "result" not in response
        service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
        saved = await service.async_get_document("lovelace")
        assert saved["pins"] == ["light.first"]
        assert saved["edit_revision"] == current["document"]["edit_revision"] + 1


async def test_core_swallowed_store_error_cannot_publish_manual_success(
    hass: HomeAssistant, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    current = await _success(admin, "get", dashboard="lovelace")
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    original = Store._async_write_data
    attempts = 0

    async def fail_store(self: Any, data: Any) -> None:
        nonlocal attempts
        if self.key == documents.storage_key("lovelace"):
            attempts += 1
            raise WriteError("controlled document write failure")
        await original(self, data)

    with monkeypatch.context() as patch:
        patch.setattr(Store, "_async_write_data", fail_store)
        response = await _edit(admin, "light.first", "pinned", current=current)
        assert attempts == 1
        assert response["error"]["code"] == "storage_error"
        assert await service.async_get_document("lovelace") == before


@pytest.mark.parametrize(
    "payload",
    [
        {"edit_revision": True},
        {"edit_revision": -1},
        {"edit_revision": 2**53},
        {"entity_id": " light.first"},
        {"entity_id": "Light.first"},
        {"entity_id": "sensor." + "x" * 249},
        {"mode": "manual"},
        {"actor_id": "client-selected-actor"},
    ],
)
async def test_manual_edit_schema_refuses_reinterpreted_ids_and_client_identity(
    admin: Any, payload: dict[str, Any]
) -> None:
    response = await _edit(admin, "light.first", "pinned", **payload)
    assert response["error"]["code"] == "invalid_format"
