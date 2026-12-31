"""Remove selected archives through authenticated, registered Core websocket calls."""

import asyncio
import copy
import threading
from typing import Any

import pytest
from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_READ_ONLY
from homeassistant.core import HomeAssistant
from homeassistant.helpers import storage
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_retired_admin as admin
from tests.test_entity_filter_documents import _dashboard
from tests.test_entity_filter_manual_conflict import WsFactory
from tests.test_entity_filter_manual_conflict import hass_storage as hass_storage
from tests.test_entity_filter_manual_rework import (
    _named_dashboard,
    _named_edit,
    _pause_replacement,
)
from tests.test_entity_filter_retired_admin import (
    _DASHBOARD,
    _PREFIX,
    _adoption,
    _call,
    _retired,
    _source,
    _success,
)


async def _selection(client: Any, archive: dict[str, Any]) -> dict[str, Any]:
    source = await _success(client, "get", **_source(archive))
    return {**_source(archive), "retired_snapshot": source["snapshot"]}


async def _disk(hass: HomeAssistant, key: str) -> Any:
    return await Store[dict[str, Any]](hass, 1, key, read_only=True).async_load()


async def test_remove_conserves_recreated_current_other_archive_and_index_metadata(
    hass: HomeAssistant, hass_ws_client: WsFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, service, archive = await _retired(hass, hass_ws_client, monkeypatch)
    other_route = "dashboard-retired-other"
    created = await _named_dashboard(
        hass, client, service, other_route, archive["static"][0]
    )
    await service.async_refresh()
    await _named_edit(client, other_route, "sensor.destination", "pinned")
    await _dashboard(client, "delete", dashboard_id=created["id"])
    await hass.async_block_till_done()
    await service.async_refresh()
    await _named_edit(client, _DASHBOARD, "sensor.destination", "excluded")
    selected = await _selection(client, archive)
    catalogue = await _success(client, "list")
    before = await service.async_get_document(_DASHBOARD)
    index_before = await _disk(hass, documents.INDEX_KEY)
    locator = next(
        row for row in index_before["retired"] if row["dashboard"] == _DASHBOARD
    )
    other = next(
        row for row in index_before["retired"] if row["dashboard"] == other_route
    )
    other_before = await _disk(hass, other["storage_key"])
    result = await _success(client, "remove", **selected)
    assert result == {
        **_source(archive),
        "removed": True,
        "stored": True,
        "serving": False,
    }
    assert await _disk(hass, locator["storage_key"]) is None
    assert await _disk(hass, other["storage_key"]) == other_before
    assert await service.async_get_document(_DASHBOARD) == before
    assert await _disk(hass, documents.storage_key(_DASHBOARD)) == before
    index_after = await _disk(hass, documents.INDEX_KEY)
    assert index_after == index_before | {
        "retired": [row for row in index_before["retired"] if row != locator]
    }
    after = await _success(client, "list")
    assert after["snapshot"] != catalogue["snapshot"]
    assert after["retired"]["items"] == [
        {
            key: other[key]
            for key in ("dashboard", "identity", "incarnation", "retired_at")
        }
    ]
    for command in ("get", "remove"):
        payload = _source(archive) if command == "get" else selected
        response = await _call(client, command, **payload)
        assert response["error"]["code"] == "retired_not_found"


@pytest.mark.parametrize(
    "override",
    [
        {"dashboard": "../foreign"},
        {"dashboard": "dashboard\n"},
        {"dashboard": "a" * 257},
        {"retired_incarnation": "A" * 32},
        {"retired_incarnation": "a" * 32 + "\n"},
        {"retired_snapshot": "A" * 64},
        {"retired_snapshot": "a" * 63},
        {"retired_snapshot": "a" * 64 + "\n"},
        {"incarnation": "current"},
        {"edit_revision": 0},
        {"pins": ["sensor.injected"]},
        {"entity_ids": ["sensor.injected"]},
        {"storage_key": "foreign"},
        {"actor_id": "foreign"},
        {"at": "2026-11-14T00:00:00+00:00"},
        {"snapshot": "a" * 64},
    ],
)
async def test_remove_strict_schema_rejects_client_authority_and_bad_selectors(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    override: dict[str, Any],
) -> None:
    client, service, archive = await _retired(hass, hass_ws_client, monkeypatch)
    selected = await _selection(client, archive)
    before = await _disk(hass, documents.INDEX_KEY)
    response = await _call(client, "remove", **(selected | override))
    assert response["error"]["code"] == "invalid_format" and "result" not in response
    assert await _disk(hass, documents.INDEX_KEY) == before
    assert await _disk(hass, service.retirement.retired[0]["storage_key"]) is not None


@pytest.mark.parametrize(
    "missing", ["dashboard", "retired_incarnation", "retired_snapshot"]
)
async def test_remove_requires_all_selection_fields(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    missing: str,
) -> None:
    client, _, archive = await _retired(hass, hass_ws_client, monkeypatch)
    selected = await _selection(client, archive)
    selected.pop(missing)
    response = await _call(client, "remove", **selected)
    assert response["error"]["code"] == "invalid_format"


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("stale", "snapshot_changed"),
        ("absent_locator", "retired_not_found"),
        ("missing_archive", "retired_not_found"),
        ("malformed", "invalid_document"),
        ("identity", "invalid_document"),
        ("unseen_field", "snapshot_changed"),
    ],
)
async def test_remove_refuses_unselected_or_invalid_source_without_writes(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    code: str,
) -> None:
    client, service, archive = await _retired(hass, hass_ws_client, monkeypatch)
    selected = await _selection(client, archive)
    key = service.retirement.retired[0]["storage_key"]
    store = Store[dict[str, Any]](hass, 1, key)
    if change == "stale":
        selected["retired_snapshot"] = "0" * 64
    elif change == "absent_locator":
        selected["retired_incarnation"] = "0" * 32
    elif change == "missing_archive":
        await store.async_remove()
    else:
        data = await store.async_load()
        if change == "malformed":
            data["pins"] = "not-a-list"
        elif change == "identity":
            data["identity"] = "foreign-identity"
        else:
            data["analyzed_at"] = "2026-11-14T01:02:03+00:00"
        await store.async_save(data)
    index_before, archive_before = (
        await _disk(hass, documents.INDEX_KEY),
        await _disk(hass, key),
    )
    current = await service.async_get_document(_DASHBOARD)
    response = await _call(client, "remove", **selected)
    assert response["error"]["code"] == code and "result" not in response
    assert await _disk(hass, documents.INDEX_KEY) == index_before
    assert await _disk(hass, key) == archive_before
    assert await service.async_get_document(_DASHBOARD) == current


async def test_remove_requires_admin_and_does_not_initialize_documents(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    hass_read_only_access_token: str,
) -> None:
    await admin.async_setup_entity_filter_retired_admin(hass)
    selected = {
        "dashboard": "lovelace",
        "retired_incarnation": "a" * 32,
        "retired_snapshot": "b" * 64,
    }
    reader = await hass_ws_client(hass, hass_read_only_access_token)
    assert (await _call(reader, "remove", **selected))["error"][
        "code"
    ] == "unauthorized"
    client = await hass_ws_client(hass)
    assert (await _call(client, "remove", **selected))["error"][
        "code"
    ] == "analysis_unavailable"
    assert documents.DATA_DOCUMENTS not in hass.data[documents.DOMAIN]


@pytest.mark.parametrize("revoke", [True, False])
async def test_auth_or_disconnect_during_archive_read_prevents_removal(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    hass_admin_user: Any,
    revoke: bool,
) -> None:
    client, service, archive = await _retired(hass, hass_ws_client, monkeypatch)
    selected = await _selection(client, archive)
    index_before = await _disk(hass, documents.INDEX_KEY)
    key = service.retirement.retired[0]["storage_key"]
    archive_before = await _disk(hass, key)
    entered, release = asyncio.Event(), asyncio.Event()
    load = Store.async_load

    async def paused(store: Any) -> Any:
        if store.key == key:
            entered.set()
            await release.wait()
        return await load(store)

    monkeypatch.setattr(Store, "async_load", paused)
    await client.send_json_auto_id({"type": _PREFIX + "remove", **selected})
    async with asyncio.timeout(5):
        await entered.wait()
    try:
        if revoke:
            await hass.auth.async_update_user(
                hass_admin_user, group_ids=[GROUP_ID_READ_ONLY]
            )
        else:
            await client.close()
    finally:
        release.set()
    if revoke:
        assert (await client.receive_json())["error"]["code"] == "unauthorized"
    await hass.async_block_till_done()
    assert await _disk(hass, documents.INDEX_KEY) == index_before
    assert await _disk(hass, key) == archive_before


async def test_revocation_during_final_index_write_suppresses_success_after_removal(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    hass_admin_user: Any,
) -> None:
    client, service, archive = await _retired(hass, hass_ws_client, monkeypatch)
    selected = await _selection(client, archive)
    key = service.retirement.retired[0]["storage_key"]
    entered, release = asyncio.Event(), threading.Event()
    index = Store[dict[str, Any]](hass, 1, documents.INDEX_KEY)
    _pause_replacement(
        monkeypatch,
        hass,
        index.path,
        lambda data: not data["retired"],
        entered,
        release,
    )
    await client.send_json_auto_id({"type": _PREFIX + "remove", **selected})
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        await hass.auth.async_update_user(
            hass_admin_user, group_ids=[GROUP_ID_READ_ONLY]
        )
    finally:
        release.set()
    response = await client.receive_json()
    assert response["error"]["code"] == "unauthorized" and "result" not in response
    assert await _disk(hass, key) is None
    assert (await _disk(hass, documents.INDEX_KEY))["retired"] == []


async def test_pending_removal_is_safe_visible_and_retryable_by_another_admin(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    hass_admin_user: Any,
) -> None:
    client, service, archive = await _retired(hass, hass_ws_client, monkeypatch)
    selected = await _selection(client, archive)
    adoption = await _adoption(client, service, archive)
    catalogue = await _success(client, "list")
    current = await service.async_get_document(_DASHBOARD)
    key = service.retirement.retired[0]["storage_key"]
    path = Store[dict[str, Any]](hass, 1, key).path
    unlink = storage.os.unlink

    def failed(filename: Any, *args: Any, **kwargs: Any) -> None:
        if str(filename) == path:
            raise OSError("controlled archive unlink failure")
        unlink(filename, *args, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(storage.os, "unlink", failed)
        response = await _call(client, "remove", **selected)
    assert response["error"]["code"] == "storage_error" and "result" not in response
    listing = await _success(client, "list")
    assert listing["snapshot"] != catalogue["snapshot"]
    row = listing["retired"]["items"][0]
    assert set(row) == {"dashboard", "identity", "incarnation", "retired_at", "removal"}
    assert set(row["removal"]) == {"snapshot", "actor", "at"}
    assert row["removal"]["snapshot"] == selected["retired_snapshot"]
    assert row["removal"]["actor"] == hass_admin_user.id
    assert "storage_key" not in str(listing)
    for command, payload in (("get", _source(archive)), ("adopt_pins", adoption)):
        assert (await _call(client, command, **payload))["error"][
            "code"
        ] == "removal_pending"
    pending_index = copy.deepcopy(await _disk(hass, documents.INDEX_KEY))
    assert await _disk(hass, key) is not None
    service.async_stop()
    hass.data[documents.DOMAIN].pop(documents.DATA_DOCUMENTS)
    restored = await documents.async_setup_filter_documents(hass)
    assert (await _success(client, "list")) == listing
    assert await _disk(hass, documents.INDEX_KEY) == pending_index
    assert await _disk(hass, key) is not None
    second_admin = await hass.auth.async_create_user(
        "Second archive administrator", group_ids=[GROUP_ID_ADMIN]
    )
    token = await hass.auth.async_create_refresh_token(
        second_admin, client_id="https://archive-admin.example"
    )
    second = await hass_ws_client(hass, hass.auth.async_create_access_token(token))
    assert (await _success(second, "remove", **selected))["removed"] is True
    assert await _disk(hass, key) is None
    assert (await _success(second, "list"))["retired"]["total"] == 0
    assert await restored.async_get_document(_DASHBOARD) == {
        **current,
        "analysis_available": False,
    }
