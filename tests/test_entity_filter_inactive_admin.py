"""Activate persisted historical intent through registered Core WebSocket commands.

There is no production producer of these rows yet. Fixtures seed the existing Store
under its owner lock, then exercise the public fresh-service load and actual WS API.
"""

import asyncio
import copy
import json
from typing import Any

import pytest
from homeassistant.auth.const import GROUP_ID_READ_ONLY
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.websocket_api.messages import message_to_json_bytes
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_admin as admin_api
from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.const import DOMAIN
from tests.test_entity_filter_admin import WsFactory, _config, _request, _success
from tests.test_entity_filter_admin import admin as admin
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_manual_conflict import _settle

_PREFIX = "panel_assistant/entity_filter/document/"
_HISTORICAL = "sensor.historical"
_ORIGIN = "internal-origin-must-not-leak"
_AT = "2026-10-02T12:00:00+00:00"


async def _reload_rows(
    hass: HomeAssistant, rows: dict[str, dict[str, str]]
) -> documents.EntityFilterDocuments:
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    service.async_stop()
    async with service.lock:
        stored = copy.deepcopy(await service.async_get_document("lovelace"))
        stored["inactive_exclusions"] = rows
        await Store(hass, 1, documents.storage_key("lovelace")).async_save(stored)
    del hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    fresh = await documents.async_setup_filter_documents(hass)
    await _settle(hass)
    assert (await fresh.async_get_document("lovelace"))["inactive_exclusions"] == rows
    return fresh


@pytest.fixture
async def inactive(hass: HomeAssistant, admin: Any) -> Any:
    rows = {
        entity_id: {"reason": reason, "source": _ORIGIN, "at": _AT}
        for entity_id, reason in (
            (_HISTORICAL, "previously_served"),
            ("light.first", "panel_conflict"),
        )
    }
    await _reload_rows(hass, rows)
    return admin


async def _activation(client: Any, entity_id: str = _HISTORICAL) -> dict[str, Any]:
    current = await _success(client, "get", dashboard="lovelace")
    row = next(
        item for item in current["entities"]["items"] if item["entity_id"] == entity_id
    )
    return {
        "dashboard": "lovelace",
        "entity_id": entity_id,
        "incarnation": current["document"]["incarnation"],
        "edit_revision": current["document"]["edit_revision"],
        "inactive_snapshot": row["inactive_exclusion"]["snapshot"],
    }


async def test_inactive_reads_page_historical_ids_without_origin_or_active_claim(
    hass: HomeAssistant, inactive: Any
) -> None:
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    listing = await _success(inactive, "list")
    assert listing["documents"]["items"][0]["counts"]["inactive_exclusions"] == 2
    current = await _success(inactive, "get", dashboard="lovelace", limit=1)
    assert current["document"]["counts"]["inactive_exclusions"] == 2
    snapshot = current["snapshot"]
    rows = current["entities"]["items"]
    while current["entities"]["next_offset"] is not None:
        current = await _success(
            inactive,
            "get",
            dashboard="lovelace",
            limit=1,
            offset=current["entities"]["next_offset"],
            snapshot=snapshot,
        )
        rows.extend(current["entities"]["items"])
    row = next(item for item in rows if item["entity_id"] == _HISTORICAL)
    assert row["excluded"] is False and row["manual"] is None
    assert set(row["inactive_exclusion"]) == {"reason", "at", "snapshot"}
    assert row["inactive_exclusion"]["reason"] == "previously_served"
    assert row["inactive_exclusion"]["at"] == _AT
    assert len(row["inactive_exclusion"]["snapshot"]) == 64
    assert all(item.get("exclusion_confirmation") for item in rows if item["static"])
    assert _ORIGIN not in json.dumps([listing, current, rows])
    assert await service.async_get_document("lovelace") == before


async def test_inactive_origin_change_invalidates_page_and_activation_tokens(
    hass: HomeAssistant, inactive: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Compare two persisted loads before scheduled analysis changes read metadata
    # or static confirmations; the only changed input is the dormant origin.
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    initial = await service.async_get_document("lovelace")
    await _reload_rows(hass, initial["inactive_exclusions"])
    first = await _success(inactive, "get", dashboard="lovelace", limit=1)
    old = await _activation(inactive)
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    stored = await service.async_get_document("lovelace")
    rows = stored["inactive_exclusions"]
    rows[_HISTORICAL]["source"] = "another-internal-origin"
    await _reload_rows(hass, rows)
    changed = await _request(
        inactive, "get", dashboard="lovelace", snapshot=first["snapshot"], offset=1
    )
    assert changed["error"]["code"] == "snapshot_changed"
    refused = await _request(inactive, "activate_exclusion", **old)
    assert refused["error"]["code"] == "inactive_confirmation_required"


async def test_historical_activation_stores_current_actor_and_invalidates(
    hass: HomeAssistant, inactive: Any, hass_ws_client: WsFactory, hass_admin_user: Any
) -> None:
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    assert hass.states.get(_HISTORICAL) is None
    listener = await hass_ws_client(hass)
    await listener.send_json_auto_id({"type": _PREFIX + "subscribe"})
    assert (await listener.receive_json())["success"]
    assert (await listener.receive_json())["event"] == {"type": "invalidate"}
    payload = await _activation(inactive)
    response = await _request(inactive, "activate_exclusion", **payload)
    assert response["success"], response
    assert response["result"] == {
        "dashboard": "lovelace",
        "incarnation": before["incarnation"],
        "edit_revision": before["edit_revision"] + 1,
        "revision": before["revision"],
        "entity_id": _HISTORICAL,
        "mode": "excluded",
        "changed": True,
        "stored": True,
        "serving": False,
    }
    assert (await listener.receive_json())["event"] == {"type": "invalidate"}
    after = await service.async_get_document("lovelace")
    assert after["exclusions"] == [_HISTORICAL]
    assert _HISTORICAL not in after["inactive_exclusions"]
    assert after["manual_entries"][_HISTORICAL]["actor"] == hass_admin_user.id
    assert after["manual_entries"][_HISTORICAL]["at"] != _AT
    assert await Store(hass, 1, documents.storage_key("lovelace")).async_load() == after
    repeat = await _request(inactive, "activate_exclusion", **payload)
    assert repeat["error"]["code"] == "conflict"


async def test_static_activation_requires_current_source_confirmation(
    hass: HomeAssistant, inactive: Any
) -> None:
    payload = await _activation(inactive, "light.first")
    missing = await _request(inactive, "activate_exclusion", **payload)
    assert missing["error"]["code"] == "exclusion_confirmation_required"
    current = await _success(inactive, "get", dashboard="lovelace")
    proof = next(
        row["exclusion_confirmation"]
        for row in current["entities"]["items"]
        if row["entity_id"] == "light.first"
    )
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    await (
        hass.data[LOVELACE_DATA].dashboards[None].async_save(_config("custom:changed"))
    )
    await _settle(hass)
    stale = await _request(
        inactive, "activate_exclusion", **payload, exclusion_confirmation=proof
    )
    assert stale["error"]["code"] == "exclusion_confirmation_required"
    current = await _success(inactive, "get", dashboard="lovelace")
    proof = next(
        row["exclusion_confirmation"]
        for row in current["entities"]["items"]
        if row["entity_id"] == "light.first"
    )
    response = await _request(
        inactive, "activate_exclusion", **payload, exclusion_confirmation=proof
    )
    assert response["success"], response
    assert (await service.async_get_document("lovelace"))["exclusions"] == [
        "light.first"
    ]


@pytest.mark.parametrize(
    "change,code",
    [
        ({"inactive_snapshot": "0" * 64}, "inactive_confirmation_required"),
        ({"entity_id": "sensor.not_known"}, "inactive_exclusion_not_found"),
        ({"entity_id": "light.first"}, "inactive_confirmation_required"),
        ({"dashboard": "unknown"}, "not_found"),
        ({"incarnation": "retired"}, "stale_incarnation"),
        ({"edit_revision": 12345}, "conflict"),
    ],
)
async def test_activation_refusals_leave_persisted_intent_unchanged(
    hass: HomeAssistant, inactive: Any, change: dict[str, Any], code: str
) -> None:
    payload = await _activation(inactive)
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    response = await _request(inactive, "activate_exclusion", **(payload | change))
    assert response["error"]["code"] == code
    assert await service.async_get_document("lovelace") == before
    assert (
        await Store(hass, 1, documents.storage_key("lovelace")).async_load() == before
    )


@pytest.mark.parametrize(
    "change",
    [
        {"mode": "excluded"},
        {"actor_id": "client-actor"},
        {"source": "client-origin"},
        {"reason": "panel_conflict"},
        {"entities": [_HISTORICAL]},
        {"inactive_snapshot": "A" * 64},
        {"inactive_snapshot": None},
        {"inactive_snapshot": "0" * 63},
        {"inactive_snapshot": "0" * 64 + "\n"},
        {"exclusion_confirmation": "0" * 64 + "\n"},
        {"edit_revision": True},
    ],
)
async def test_activation_schema_rejects_client_provenance_and_invalid_tokens(
    inactive: Any, change: dict[str, Any]
) -> None:
    payload = await _activation(inactive)
    response = await _request(inactive, "activate_exclusion", **(payload | change))
    assert response["error"]["code"] == "invalid_format"


async def test_activation_requires_token_and_set_mode_cannot_supply_one(
    inactive: Any,
) -> None:
    payload = await _activation(inactive)
    token = payload.pop("inactive_snapshot")
    missing = await _request(inactive, "activate_exclusion", **payload)
    assert missing["error"]["code"] == "invalid_format"
    ordinary = await _request(inactive, "set_mode", **payload, mode="excluded")
    assert ordinary["error"]["code"] == "inactive_confirmation_required"
    smuggled = await _request(
        inactive, "set_mode", **payload, mode="excluded", inactive_snapshot=token
    )
    assert smuggled["error"]["code"] == "invalid_format"


async def test_non_admin_cannot_activate(
    hass: HomeAssistant,
    inactive: Any,
    hass_ws_client: WsFactory,
    hass_read_only_access_token: str,
) -> None:
    readonly = await hass_ws_client(hass, hass_read_only_access_token)
    payload = await _activation(inactive)
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    response = await _request(readonly, "activate_exclusion", **payload)
    assert response["error"]["code"] == "unauthorized"
    assert await service.async_get_document("lovelace") == before


@pytest.mark.parametrize("disconnect", [False, True])
async def test_activation_revocation_or_disconnect_while_waiting_prevents_write(
    hass: HomeAssistant, inactive: Any, hass_admin_user: Any, disconnect: bool
) -> None:
    payload = await _activation(inactive)
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    await service.lock.acquire()
    try:
        await inactive.send_json_auto_id(
            {"type": _PREFIX + "activate_exclusion", **payload}
        )
        await inactive.send_json_auto_id({"type": "ping"})
        assert (await inactive.receive_json())["type"] == "pong"
        if disconnect:
            await inactive.close()
        else:
            await hass.auth.async_update_user(
                hass_admin_user, group_ids=[GROUP_ID_READ_ONLY]
            )
    finally:
        service.lock.release()
    if not disconnect:
        response = await inactive.receive_json()
        assert response["error"]["code"] == "unauthorized"
    await hass.async_block_till_done()
    assert await service.async_get_document("lovelace") == before


@pytest.mark.parametrize("disconnect", [False, True])
async def test_activation_rechecks_connection_after_confirmed_write(
    hass: HomeAssistant,
    inactive: Any,
    hass_admin_user: Any,
    monkeypatch: pytest.MonkeyPatch,
    disconnect: bool,
) -> None:
    payload = await _activation(inactive)
    entered, release = asyncio.Event(), asyncio.Event()
    original = Store._async_write_data

    async def hold_store(self: Any, data: Any) -> None:
        if self.key == documents.storage_key("lovelace"):
            entered.set()
            await release.wait()
        await original(self, data)

    monkeypatch.setattr(Store, "_async_write_data", hold_store)
    await inactive.send_json_auto_id(
        {"type": _PREFIX + "activate_exclusion", **payload}
    )
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        if disconnect:
            await inactive.close()
        else:
            await hass.auth.async_update_user(
                hass_admin_user, group_ids=[GROUP_ID_READ_ONLY]
            )
    finally:
        release.set()
    if not disconnect:
        response = await inactive.receive_json()
        assert response["error"]["code"] == "unauthorized" and "result" not in response
    await hass.async_block_till_done()
    after = await hass.data[DOMAIN][documents.DATA_DOCUMENTS].async_get_document(
        "lovelace"
    )
    assert _HISTORICAL in after["exclusions"]
    assert _HISTORICAL not in after["inactive_exclusions"]


async def test_activation_caps_actual_core_envelope(
    hass: HomeAssistant, inactive: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = await _activation(inactive)
    before = await hass.data[DOMAIN][documents.DATA_DOCUMENTS].async_get_document(
        "lovelace"
    )
    expected = {
        "dashboard": "lovelace",
        "incarnation": before["incarnation"],
        "edit_revision": before["edit_revision"] + 1,
        "revision": before["revision"],
        "entity_id": _HISTORICAL,
        "mode": "excluded",
        "changed": True,
        "stored": True,
        "serving": False,
    }
    # The result fits exactly; adding Core's id/type/success/result envelope must fail.
    monkeypatch.setattr(
        admin_api, "MAX_RESPONSE_BYTES", len(message_to_json_bytes(expected))
    )
    response = await _request(inactive, "activate_exclusion", **payload)
    assert response["error"]["code"] == "result_limit"
    after = await hass.data[DOMAIN][documents.DATA_DOCUMENTS].async_get_document(
        "lovelace"
    )
    assert _HISTORICAL in after["exclusions"]
