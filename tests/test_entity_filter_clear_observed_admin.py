"""Clear selected promoted evidence through actual administrator WS callers."""

import asyncio
import copy
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.auth.const import GROUP_ID_READ_ONLY
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.const import DOMAIN

from .test_entity_filter_admin import WsFactory, _request, _success
from .test_entity_filter_admin import admin as admin
from .test_entity_filter_read_status import PATH, _dashboard
from .test_entity_filter_read_status import named as named

_PREFIX = "panel_assistant/entity_filter/document/"
_SAFE = 2**53 - 1


@pytest.fixture
async def prepared(
    hass: HomeAssistant, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> tuple[Any, documents.EntityFilterDocuments]:
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    async with service.lock:
        doc = service.documents["lovelace"]
        doc["observed"] = {
            "sensor.learned": {"last_day": 13, "unfiltered": True},
            "light.first": {"last_day": 0},
        }
        doc["effective"] = sorted(set(doc["static"]) | set(doc["observed"]))
        doc["report_day"] = 16
        doc["audits"] = {"room": {"complete": True, "unfiltered": True}}
        doc["raw_observations"] = {
            "ids": {"sensor.raw": {"principal": "raw-private-principal"}},
            "bytes": 90,
            "dropped": {"client": 2, "capacity": 3},
        }
        doc["diagnostic_activity"] = "2026-11-14T03:00:00+00:00"
    return admin, service


def _payload(current: dict[str, Any], **changes: Any) -> dict[str, Any]:
    result = {
        "dashboard": current["document"]["dashboard"],
        "incarnation": current["document"]["incarnation"],
        "edit_revision": current["document"]["edit_revision"],
        "observed_snapshot": current["clear_observed_confirmation"]["snapshot"],
    }
    result.update(changes)
    return result


async def _get(client: Any, **changes: Any) -> dict[str, Any]:
    return await _success(client, "get", dashboard="lovelace", **changes)


async def test_clear_refuses_an_unconfirmed_selection_without_mutation(
    prepared: tuple[Any, documents.EntityFilterDocuments],
) -> None:
    client, service = prepared
    before = await service.async_get_document("lovelace")
    response = await _request(
        client,
        "clear_observed",
        dashboard="lovelace",
        incarnation=before["incarnation"],
        edit_revision=before["edit_revision"],
        observed_snapshot="0" * 64,
    )
    assert response["success"] is False
    assert response["error"]["code"] == "snapshot_changed"
    assert await service.async_get_document("lovelace") == before


async def test_clear_ack_removes_promoted_rows_and_invalidates_audit_only(
    prepared: tuple[Any, documents.EntityFilterDocuments],
) -> None:
    client, service = prepared
    before = await service.async_get_document("lovelace")
    current = await _get(client)
    assert current["clear_observed_confirmation"]["count"] == 2
    result = await _success(client, "clear_observed", **_payload(current))
    assert result == {
        "dashboard": "lovelace",
        "incarnation": before["incarnation"],
        "edit_revision": before["edit_revision"] + 1,
        "revision": before["revision"] + 1,
        "audit_generation": before["audit_generation"] + 1,
        "changed": True,
        "cleared_observed": 2,
        "stored": True,
        "serving": False,
    }
    after = await service.async_get_document("lovelace")
    assert after["observed"] == {} and after["audits"] == {}
    mutable = {
        "observed",
        "audits",
        "audit_generation",
        "edit_revision",
        "revision",
        "effective",
        "last_change",
    }
    assert {k: v for k, v in before.items() if k not in mutable} == {
        k: v for k, v in after.items() if k not in mutable
    }
    assert after["last_change"]["reasons"] == ["clear_observed"]
    assert after["last_change"]["removed"] == ["sensor.learned"]
    assert set(after["effective"]) == set(before["static"])
    assert (await _get(client))["clear_observed_confirmation"]["count"] == 0


async def test_overlap_clear_fences_edit_without_claiming_effective_change(
    prepared: tuple[Any, documents.EntityFilterDocuments],
) -> None:
    client, service = prepared
    async with service.lock:
        doc = service.documents["lovelace"]
        doc["observed"] = {"light.first": {"last_day": 0}}
        doc["effective"] = sorted(doc["static"])
    before = await service.async_get_document("lovelace")
    current = await _get(client)
    result = await _success(client, "clear_observed", **_payload(current))
    assert result["changed"] is True and result["cleared_observed"] == 1
    assert result["revision"] == before["revision"]
    assert result["edit_revision"] == before["edit_revision"] + 1
    after = await service.async_get_document("lovelace")
    assert after["last_change"] == before["last_change"]
    assert after["effective"] == before["effective"]


@pytest.mark.parametrize("change", ["new_row", "last_day", "manual", "source"])
async def test_selected_evidence_cannot_expand_or_refresh_after_preview(
    prepared: tuple[Any, documents.EntityFilterDocuments], change: str
) -> None:
    client, service = prepared
    current = await _get(client)
    async with service.lock:
        doc = service.documents["lovelace"]
        if change == "new_row":
            doc["observed"]["sensor.new"] = {"last_day": 16}
        elif change == "last_day":
            doc["observed"]["sensor.learned"]["last_day"] += 1
        elif change == "manual":
            doc["edit_revision"] += 1
        else:
            doc["source_revision"] += 1
        before = copy.deepcopy(doc)
    response = await _request(client, "clear_observed", **_payload(current))
    assert response["success"] is False
    assert response["error"]["code"] == (
        "conflict" if change == "manual" else "snapshot_changed"
    )
    assert await service.async_get_document("lovelace") == before


async def test_raw_activity_does_not_invalidate_promoted_selection(
    prepared: tuple[Any, documents.EntityFilterDocuments],
) -> None:
    client, service = prepared
    current = await _get(client)
    async with service.lock:
        doc = service.documents["lovelace"]
        doc["raw_observations"]["dropped"]["client"] += 4
        doc["diagnostic_activity"] = "2026-11-14T03:01:00+00:00"
        raw = copy.deepcopy(doc["raw_observations"])
    fresh = await _get(client)
    assert (
        fresh["clear_observed_confirmation"] == current["clear_observed_confirmation"]
    )
    assert fresh["snapshot"] != current["snapshot"]
    result = await _success(client, "clear_observed", **_payload(current))
    assert result["changed"] is True
    assert (await service.async_get_document("lovelace"))["raw_observations"] == raw


async def test_observed_runtime_invalidation_expires_confirmation_and_page(
    hass: HomeAssistant, prepared: tuple[Any, documents.EntityFilterDocuments]
) -> None:
    client, service = prepared
    current = await _get(client)
    before = await service.async_get_document("lovelace")
    hass.bus.async_fire("lovelace_updated", {"url_path": "lovelace"})
    await asyncio.sleep(0)
    fresh = await _get(client)
    assert (
        fresh["clear_observed_confirmation"] != current["clear_observed_confirmation"]
    )
    assert fresh["snapshot"] != current["snapshot"]
    assert (
        fresh["document"]["source_revision"] == current["document"]["source_revision"]
    )
    response = await _request(client, "clear_observed", **_payload(current))
    assert response["error"]["code"] == "snapshot_changed"
    assert await service.async_get_document("lovelace") == before


async def test_empty_unindexed_clear_is_authenticated_no_write_no_publication(
    prepared: tuple[Any, documents.EntityFilterDocuments],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, service = prepared
    async with service.lock:
        service.documents["lovelace"]["observed"] = {}
        service._indexed.discard("lovelace")
    before = await service.async_get_document("lovelace")
    current = await _get(client)
    publish = []
    unsubscribe = service.async_subscribe_documents(
        lambda: publish.append(True), lambda: None
    )
    try:
        monkeypatch.setattr(
            service,
            "_save_index",
            AsyncMock(side_effect=AssertionError("empty assured index")),
        )
        monkeypatch.setattr(
            Store, "async_save", AsyncMock(side_effect=AssertionError("empty saved"))
        )
        for _ in range(2):
            result = await _success(client, "clear_observed", **_payload(current))
            assert result["changed"] is False and result["cleared_observed"] == 0
            assert result["stored"] is True and result["serving"] is False
        assert await service.async_get_document("lovelace") == before
        assert publish == []
    finally:
        unsubscribe()


@pytest.mark.parametrize(
    "field,value,empty",
    [
        ("revision", _SAFE + 1, True),
        ("audit_generation", _SAFE + 1, True),
        ("revision", _SAFE, False),
        ("audit_generation", _SAFE, False),
        ("edit_revision", _SAFE, False),
    ],
)
async def test_unrepresentable_ack_or_needed_increment_refuses_before_any_write(
    prepared: tuple[Any, documents.EntityFilterDocuments],
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    value: int,
    empty: bool,
) -> None:
    client, service = prepared
    async with service.lock:
        doc = service.documents["lovelace"]
        doc[field] = value
        if empty:
            doc["observed"] = {}
        service._indexed.discard("lovelace")
    before = await service.async_get_document("lovelace")
    current = await _get(client)
    monkeypatch.setattr(
        service,
        "_save_index",
        AsyncMock(side_effect=AssertionError("unsafe index write")),
    )
    monkeypatch.setattr(
        Store,
        "async_save",
        AsyncMock(side_effect=AssertionError("unsafe document write")),
    )
    response = await _request(client, "clear_observed", **_payload(current))
    assert response["success"] is False
    assert response["error"]["code"] == "result_limit"
    assert await service.async_get_document("lovelace") == before


@pytest.mark.parametrize(
    "changes",
    [
        {"actor_id": "client-forged"},
        {"at": "2026-11-14T03:00:00+00:00"},
        {"entity_ids": ["sensor.learned"]},
        {"edit_revision": True},
        {"edit_revision": _SAFE + 1},
        {"incarnation": ""},
        {"observed_snapshot": "bad"},
        {"observed_snapshot": "A" * 64},
    ],
)
async def test_wire_schema_refuses_client_identity_and_reinterpreted_selection(
    prepared: tuple[Any, documents.EntityFilterDocuments], changes: dict[str, Any]
) -> None:
    client, service = prepared
    before = await service.async_get_document("lovelace")
    current = await _get(client)
    response = await _request(client, "clear_observed", **_payload(current, **changes))
    assert response["success"] is False
    assert response["error"]["code"] == "invalid_format"
    assert await service.async_get_document("lovelace") == before


async def test_readonly_user_cannot_clear_selected_observations(
    hass: HomeAssistant,
    prepared: tuple[Any, documents.EntityFilterDocuments],
    hass_ws_client: WsFactory,
    hass_read_only_access_token: str,
) -> None:
    client, service = prepared
    current = await _get(client)
    before = await service.async_get_document("lovelace")
    readonly = await hass_ws_client(hass, hass_read_only_access_token)
    response = await _request(readonly, "clear_observed", **_payload(current))
    assert response["error"]["code"] == "unauthorized"
    assert await service.async_get_document("lovelace") == before


async def test_revocation_while_waiting_for_owner_lock_does_not_clear(
    hass: HomeAssistant,
    prepared: tuple[Any, documents.EntityFilterDocuments],
    hass_admin_user: Any,
) -> None:
    client, service = prepared
    current = await _get(client)
    before = await service.async_get_document("lovelace")
    await service.lock.acquire()
    try:
        await client.send_json_auto_id(
            {"type": _PREFIX + "clear_observed", **_payload(current)}
        )
        await client.send_json_auto_id({"type": "ping"})
        assert (await client.receive_json())["type"] == "pong"
        await hass.auth.async_update_user(
            hass_admin_user, group_ids=[GROUP_ID_READ_ONLY]
        )
    finally:
        service.lock.release()
    response = await client.receive_json()
    assert response["error"]["code"] == "unauthorized"
    assert await service.async_get_document("lovelace") == before


async def test_disconnect_before_commit_does_not_clear_later(
    hass: HomeAssistant,
    prepared: tuple[Any, documents.EntityFilterDocuments],
) -> None:
    client, service = prepared
    current = await _get(client)
    before = await service.async_get_document("lovelace")
    await service.lock.acquire()
    try:
        await client.send_json_auto_id(
            {"type": _PREFIX + "clear_observed", **_payload(current)}
        )
        await client.send_json_auto_id({"type": "ping"})
        assert (await client.receive_json())["type"] == "pong"
        await client.close()
    finally:
        service.lock.release()
    await hass.async_block_till_done()
    assert await service.async_get_document("lovelace") == before


async def test_context_invalidated_during_final_authorization_does_not_clear(
    hass: HomeAssistant,
    prepared: tuple[Any, documents.EntityFilterDocuments],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, service = prepared
    current = await _get(client)
    before = await service.async_get_document("lovelace")
    entered, release = asyncio.Event(), asyncio.Event()
    original = service.manual.async_clear_observed

    async def held(dashboard: str, **kwargs: Any) -> dict[str, Any]:
        authorize = kwargs["authorize"]

        async def final_authorize() -> bool:
            entered.set()
            await release.wait()
            return await authorize()

        kwargs["authorize"] = final_authorize
        return await original(dashboard, **kwargs)

    monkeypatch.setattr(service.manual, "async_clear_observed", held)
    request = asyncio.create_task(
        _request(client, "clear_observed", **_payload(current))
    )
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        hass.bus.async_fire("lovelace_updated", {"url_path": "lovelace"})
        await asyncio.sleep(0)
    finally:
        release.set()
    response = await request
    assert response["error"]["code"] == "snapshot_changed"
    assert await service.async_get_document("lovelace") == before


async def test_real_delete_recreate_during_final_authorization_keeps_old_evidence(
    hass: HomeAssistant,
    named: tuple[Any, documents.EntityFilterDocuments, dict[str, Any]],
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, service, created = named
    async with service.lock:
        service.documents[PATH]["observed"] = {"sensor.learned": {"last_day": 0}}
    current = await _success(client, "get", dashboard=PATH)
    before = await service.async_get_document(PATH)
    other_admin = await hass_ws_client(hass)
    entered, release = asyncio.Event(), asyncio.Event()
    original = service.manual.async_clear_observed

    async def held(dashboard: str, **kwargs: Any) -> dict[str, Any]:
        authorize = kwargs["authorize"]

        async def final_authorize() -> bool:
            entered.set()
            await release.wait()
            return await authorize()

        kwargs["authorize"] = final_authorize
        return await original(dashboard, **kwargs)

    monkeypatch.setattr(service.manual, "async_clear_observed", held)
    request = asyncio.create_task(
        _request(client, "clear_observed", **_payload(current))
    )
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        await _dashboard(other_admin, "delete", dashboard_id=created["id"])
        replacement = await _dashboard(
            other_admin,
            "create",
            url_path=PATH,
            title="Replacement",
            mode="storage",
            require_admin=False,
            show_in_sidebar=True,
        )
        assert replacement["id"] == created["id"]
    finally:
        release.set()
    response = await request
    assert response["error"]["code"] == "stale_incarnation"
    assert await service.async_get_document(PATH) == before
    assert hass.data[LOVELACE_DATA].dashboards[PATH].config["title"] == "Replacement"


async def test_replacement_owner_expires_unchanged_document_confirmation(
    hass: HomeAssistant,
    prepared: tuple[Any, documents.EntityFilterDocuments],
) -> None:
    client, service = prepared
    current = await _get(client)
    before = await service.async_get_document("lovelace")
    replacement = documents.EntityFilterDocuments(hass)
    replacement.documents = copy.deepcopy(service.documents)
    replacement._indexed = set(service._indexed)
    service.async_stop()
    hass.data[DOMAIN][documents.DATA_DOCUMENTS] = replacement
    try:
        fresh = await _get(client)
        assert (
            fresh["clear_observed_confirmation"]
            != current["clear_observed_confirmation"]
        )
        assert fresh["snapshot"] != current["snapshot"]
        response = await _request(client, "clear_observed", **_payload(current))
        assert response["error"]["code"] == "snapshot_changed"
        assert await replacement.async_get_document("lovelace") == before
    finally:
        replacement.async_stop()


async def test_subscription_invalidation_follows_confirmed_clear_once(
    hass: HomeAssistant,
    prepared: tuple[Any, documents.EntityFilterDocuments],
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _ = prepared
    listener = await hass_ws_client(hass)
    assert await _success(listener, "subscribe") == {
        "read_only": True,
        "serving": False,
    }
    assert (await listener.receive_json())["event"] == {"type": "invalidate"}
    current = await _get(client)
    entered, release = asyncio.Event(), asyncio.Event()
    original = Store._async_write_data

    async def held(store: Any, data: Any) -> None:
        if store.key == documents.storage_key("lovelace"):
            entered.set()
            await release.wait()
        await original(store, data)

    # Restore this gate before Core's mock-storage fixture exits. Restoring it
    # later would reinstate that fixture's autospec mock after its own cleanup.
    with monkeypatch.context() as patch:
        patch.setattr(Store, "_async_write_data", held)
        request = asyncio.create_task(
            _request(client, "clear_observed", **_payload(current))
        )
        try:
            async with asyncio.timeout(5):
                await entered.wait()
            await listener.send_json_auto_id({"type": "ping"})
            assert (await listener.receive_json())["type"] == "pong"
        finally:
            release.set()
        assert (await request)["result"]["stored"] is True
    assert (await listener.receive_json())["event"] == {"type": "invalidate"}
    await listener.send_json_auto_id({"type": "ping"})
    assert (await listener.receive_json())["type"] == "pong"
