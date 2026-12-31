"""Exercise retired intent through registered, authenticated Core websocket calls."""

import asyncio
import copy
import threading
from typing import Any

import pytest
from homeassistant.auth.const import GROUP_ID_READ_ONLY
from homeassistant.components.websocket_api.messages import message_to_json_bytes
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_retired_admin as admin
from tests.test_entity_filter_documents import _dashboard
from tests.test_entity_filter_manual_conflict import WsFactory, _setup
from tests.test_entity_filter_manual_conflict import hass_storage as hass_storage
from tests.test_entity_filter_manual_rework import (
    _fail_file_write,
    _named_dashboard,
    _named_edit,
    _pause_replacement,
)

_PREFIX = "panel_assistant/entity_filter/document/retired/"
_DASHBOARD = "dashboard-retired-admin"
_DORMANT = "sensor.retired_dormant"


async def _call(client: Any, command: str, **payload: Any) -> dict[str, Any]:
    await client.send_json_auto_id({"type": _PREFIX + command, **payload})
    async with asyncio.timeout(5):
        return await client.receive_json()


async def _success(client: Any, command: str, **payload: Any) -> dict[str, Any]:
    response = await _call(client, command, **payload)
    assert response["success"], response
    return response["result"]


async def _retired(
    hass: HomeAssistant, hass_ws_client: WsFactory, monkeypatch: pytest.MonkeyPatch
) -> tuple[Any, Any, dict[str, Any]]:
    client, service, original = await _setup(hass, hass_ws_client, monkeypatch)
    hass.states.async_set(_DORMANT, "1")
    hass.states.async_set("light.source_excluded", "1")
    created = await _named_dashboard(hass, client, service, _DASHBOARD, original)
    for entity_id in (original, "sensor.destination", _DORMANT):
        await _named_edit(client, _DASHBOARD, entity_id, "pinned")
    await _named_edit(client, _DASHBOARD, "light.source_excluded", "excluded")
    archive = await service.async_get_document(_DASHBOARD)
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    await _dashboard(client, "delete", dashboard_id=created["id"])
    await hass.async_block_till_done()
    await service.async_refresh()
    await _named_dashboard(hass, client, service, _DASHBOARD, original)
    await service.async_refresh()
    return client, service, archive


def _source(archive: dict[str, Any]) -> dict[str, str]:
    return {"dashboard": _DASHBOARD, "retired_incarnation": archive["incarnation"]}


async def _adoption(
    client: Any, service: Any, archive: dict[str, Any]
) -> dict[str, Any]:
    source = await _success(client, "get", **_source(archive))
    current = await service.async_get_document(_DASHBOARD)
    return {
        **_source(archive),
        "retired_snapshot": source["snapshot"],
        "incarnation": current["incarnation"],
        "edit_revision": current.get("edit_revision", 0),
    }


async def test_retired_pages_are_safe_stable_and_do_not_create_scope(
    hass: HomeAssistant, hass_ws_client: WsFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, service, archive = await _retired(hass, hass_ws_client, monkeypatch)
    before = copy.deepcopy(service.diagnostics())
    listing = await _success(client, "list", limit=1)
    assert listing["read_only"] is True and listing["serving"] is False
    row = listing["retired"]["items"][0]
    assert set(row) == {"dashboard", "identity", "incarnation", "retired_at"}
    assert row["incarnation"] == archive["incarnation"]
    first = await _success(client, "get", **_source(archive), limit=1)
    second = await _success(
        client, "get", **_source(archive), limit=1, offset=1, snapshot=first["snapshot"]
    )
    assert first["snapshot"] == second["snapshot"]
    assert first["pins"]["total"] == 3 and first["pins"]["next_offset"] == 1
    assert set(first["document"]) == {
        "dashboard",
        "identity",
        "incarnation",
        "retired_at",
        "edit_revision",
        "counts",
    }
    assert first["document"]["counts"] == {"pins": 3, "exclusions": 1}
    assert set(first["pins"]["items"][0]) == {"entity_id", "manual"}
    assert set(first["pins"]["items"][0]["manual"]) == {"mode", "actor", "at"}
    assert "storage_key" not in str(listing) + str(first)
    assert "observ" not in str(first) and "finding" not in str(first)
    assert service.diagnostics() == before
    for command, payload in (("list", {}), ("get", _source(archive))):
        response = await _call(client, command, **payload, snapshot="0" * 64)
        assert response["error"]["code"] == "snapshot_changed"
    response = await _call(client, "remove", **_source(archive))
    assert response["error"]["code"] == "invalid_format"


async def test_get_snapshot_binds_unseen_archive_fields_and_pins(
    hass: HomeAssistant, hass_ws_client: WsFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, service, archive = await _retired(hass, hass_ws_client, monkeypatch)
    first = await _success(client, "get", **_source(archive), limit=1)
    row = service.retirement.retired[0]
    store = Store[dict[str, Any]](hass, 1, row["storage_key"])
    changed = await store.async_load()
    changed["pins"].append("switch.unseen_historical")
    # Keep the independently valid effective set consistent with the old source.
    changed["effective"] = sorted(
        set(changed["effective"]) | {"switch.unseen_historical"}
    )
    await store.async_save(changed)
    response = await _call(
        client, "get", **_source(archive), limit=1, snapshot=first["snapshot"]
    )
    assert response["error"]["code"] == "snapshot_changed"
    reread = await _success(client, "get", **_source(archive), limit=1)
    assert reread["pins"]["items"] == first["pins"]["items"]
    assert reread["snapshot"] != first["snapshot"]
    changed["analyzed_at"] = "2026-11-14T01:02:03+00:00"
    await store.async_save(changed)
    response = await _call(
        client, "get", **_source(archive), snapshot=reread["snapshot"]
    )
    assert response["error"]["code"] == "snapshot_changed"


async def test_adopt_preserves_current_modes_and_explicitly_imports_dormant_pins(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    hass_admin_user: Any,
) -> None:
    client, service, archive = await _retired(hass, hass_ws_client, monkeypatch)
    original = archive["static"][0]
    await _named_edit(client, _DASHBOARD, original, "pinned")
    await _named_edit(client, _DASHBOARD, "sensor.destination", "excluded")
    await _named_edit(client, _DASHBOARD, _DORMANT, "pinned")
    await _named_edit(client, _DASHBOARD, _DORMANT, "automatic")
    hass.states.async_remove(_DORMANT)
    assert er.async_get(hass).async_get(_DORMANT) is None
    before = await service.async_get_document(_DASHBOARD)
    source = await _success(client, "get", **_source(archive))
    listener = await hass_ws_client(hass)
    await listener.send_json_auto_id(
        {"type": "panel_assistant/entity_filter/document/subscribe"}
    )
    assert (await listener.receive_json())["success"]
    assert (await listener.receive_json())["type"] == "event"
    result = await _success(
        client, "adopt_pins", **await _adoption(client, service, archive)
    )
    assert result["stored"] is True and result["serving"] is False
    assert (result["added"], result["already_pinned"], result["skipped_excluded"]) == (
        1,
        1,
        1,
    )
    assert result["edit_revision"] == before["edit_revision"] + 1
    async with asyncio.timeout(5):
        event = await listener.receive_json()
    assert event["event"] == {"type": "invalidate"}
    after = await service.async_get_document(_DASHBOARD)
    assert after["manual_entries"][original] == before["manual_entries"][original]
    assert (
        after["manual_entries"]["sensor.destination"]
        == before["manual_entries"]["sensor.destination"]
    )
    assert after["manual_entries"][_DORMANT]["actor"] == hass_admin_user.id
    assert (
        after["manual_entries"][_DORMANT]["at"]
        != archive["manual_entries"][_DORMANT]["at"]
    )
    assert "light.source_excluded" not in after["exclusions"]
    for key in ("static", "source_binding", "findings", "raw_observations", "observed"):
        assert after.get(key) == before.get(key)
    assert await _success(client, "get", **_source(archive)) == source
    no_op = await _success(
        client, "adopt_pins", **await _adoption(client, service, archive)
    )
    assert no_op["changed"] is False and no_op["added"] == 0
    assert await service.async_get_document(_DASHBOARD) == after
    # A ping proves the listener drained earlier invalidation before this no-op.
    await listener.send_json_auto_id({"type": "ping"})
    assert (await listener.receive_json())["type"] == "pong"
    durable = await Store[dict[str, Any]](
        hass, 1, documents.storage_key(_DASHBOARD), read_only=True
    ).async_load()
    assert durable == after


@pytest.mark.parametrize("command", ["list", "get", "adopt_pins"])
async def test_retired_commands_require_current_admin(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    hass_read_only_access_token: str,
    command: str,
) -> None:
    client, service, archive = await _retired(hass, hass_ws_client, monkeypatch)
    payload = {} if command == "list" else _source(archive)
    if command == "adopt_pins":
        payload = await _adoption(client, service, archive)
    readonly = await hass_ws_client(hass, hass_read_only_access_token)
    response = await _call(readonly, command, **payload)
    assert response["error"]["code"] == "unauthorized"


@pytest.mark.parametrize("command", ["get", "adopt_pins"])
@pytest.mark.parametrize("revoke", [True, False])
async def test_auth_and_disconnect_during_archive_read_prevent_adoption(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    hass_admin_user: Any,
    command: str,
    revoke: bool,
) -> None:
    client, service, archive = await _retired(hass, hass_ws_client, monkeypatch)
    payload = (
        _source(archive)
        if command == "get"
        else await _adoption(client, service, archive)
    )
    before = await service.async_get_document(_DASHBOARD)
    entered, release = asyncio.Event(), asyncio.Event()
    load = Store.async_load
    archive_key = service.retirement.retired[0]["storage_key"]

    async def paused(store: Any) -> Any:
        if store.key == archive_key:
            entered.set()
            await release.wait()
        return await load(store)

    monkeypatch.setattr(Store, "async_load", paused)
    await client.send_json_auto_id({"type": _PREFIX + command, **payload})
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
        async with asyncio.timeout(5):
            response = await client.receive_json()
        assert response["error"]["code"] == "unauthorized"
    await hass.async_block_till_done()
    assert await service.async_get_document(_DASHBOARD) == before
    assert (
        await Store[dict[str, Any]](
            hass, 1, documents.storage_key(_DASHBOARD), read_only=True
        ).async_load()
        == before
    )


async def test_list_auth_is_rechecked_after_owner_lock_wait(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    hass_admin_user: Any,
) -> None:
    client, service, _ = await _retired(hass, hass_ws_client, monkeypatch)
    await service.lock.acquire()
    try:
        await client.send_json_auto_id({"type": _PREFIX + "list"})
        await client.send_json_auto_id({"type": "ping"})
        assert (await client.receive_json())["type"] == "pong"
        await hass.auth.async_update_user(
            hass_admin_user, group_ids=[GROUP_ID_READ_ONLY]
        )
    finally:
        service.lock.release()
    assert (await client.receive_json())["error"]["code"] == "unauthorized"


async def test_actual_response_envelope_including_id_obeys_byte_cap(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, archive = await _retired(hass, hass_ws_client, monkeypatch)
    request = {"id": 987654321, "type": _PREFIX + "get", **_source(archive)}
    await client.send_json(request)
    response = await client.receive_json()
    assert response["success"]
    whole = len(message_to_json_bytes(response))
    assert len(message_to_json_bytes(response["result"])) < whole - 1
    monkeypatch.setattr(admin, "MAX_RESPONSE_BYTES", whole)
    request["id"] += 1
    await client.send_json(request)
    assert (await client.receive_json())["success"]
    monkeypatch.setattr(admin, "MAX_RESPONSE_BYTES", whole - 1)
    request["id"] += 1
    await client.send_json(request)
    assert (await client.receive_json())["error"]["code"] == "result_limit"


async def test_failed_real_store_write_never_claims_stored(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, service, archive = await _retired(hass, hass_ws_client, monkeypatch)
    payload = await _adoption(client, service, archive)
    before = await service.async_get_document(_DASHBOARD)
    store = Store[dict[str, Any]](hass, 1, documents.storage_key(_DASHBOARD))
    _fail_file_write(monkeypatch, store.path)
    response = await _call(client, "adopt_pins", **payload)
    assert response["error"]["code"] == "storage_error" and "result" not in response
    assert await service.async_get_document(_DASHBOARD) == before
    assert (
        await Store[dict[str, Any]](hass, 1, store.key, read_only=True).async_load()
        == before
    )


@pytest.mark.parametrize(
    ("command", "payload"),
    [
        ("list", {"offset": True}),
        ("list", {"limit": 101}),
        ("list", {"snapshot": "A" * 64}),
        ("list", {"snapshot": "a" * 64 + "\n"}),
        ("get", {"retired_incarnation": "a" * 32 + "\n"}),
        ("get", {"dashboard": "lovelace\n"}),
        ("list", {"storage_key": "foreign"}),
        ("get", {"retired_incarnation": "../foreign"}),
        ("get", {"dashboard": "../foreign"}),
        ("adopt_pins", {"edit_revision": True}),
        ("adopt_pins", {"edit_revision": 2**53}),
        ("adopt_pins", {"actor_id": "foreign"}),
        ("adopt_pins", {"pins": ["sensor.injected"]}),
    ],
)
async def test_strict_schemas_refuse_client_authority_and_invalid_bounds(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    payload: dict[str, Any],
) -> None:
    client, service, archive = await _retired(hass, hass_ws_client, monkeypatch)
    fields = {} if command == "list" else _source(archive)
    if command == "adopt_pins":
        fields = await _adoption(client, service, archive)
    before = await service.async_get_document(_DASHBOARD)
    response = await _call(client, command, **(fields | payload))
    assert response["error"]["code"] == "invalid_format"
    assert await service.async_get_document(_DASHBOARD) == before


async def test_commands_use_existing_service_without_initializing_scopes(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
) -> None:
    await admin.async_setup_entity_filter_retired_admin(hass)
    client = await hass_ws_client(hass)
    for command, payload in (
        ("list", {}),
        ("get", {"dashboard": "lovelace", "retired_incarnation": "a" * 32}),
        (
            "adopt_pins",
            {
                "dashboard": "lovelace",
                "retired_incarnation": "a" * 32,
                "retired_snapshot": "b" * 64,
                "incarnation": "current",
                "edit_revision": 0,
            },
        ),
    ):
        response = await _call(client, command, **payload)
        assert response["error"]["code"] == "analysis_unavailable"
    assert documents.DATA_DOCUMENTS not in hass.data[documents.DOMAIN]


async def test_unavailable_index_refuses_reads_while_adapter_unavailability_does_not(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, service, archive = await _retired(hass, hass_ws_client, monkeypatch)
    # Active analysis availability does not grant or revoke immutable archive custody.
    service.unavailable["adapter"] = "analysis_unavailable"
    assert (await _success(client, "list"))["retired"]["total"] == 1
    assert (await _success(client, "get", **_source(archive)))["pins"]["total"] == 3
    # An unreadable index must never be presented as a successful empty catalogue.
    service.unavailable["index"] = "invalid_index"
    for command, payload in (("list", {}), ("get", _source(archive))):
        response = await _call(client, command, **payload)
        assert response["error"]["code"] == "storage_error"
        assert "result" not in response


async def test_service_refusals_reach_actual_adoption_caller_without_writes(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, service, archive = await _retired(hass, hass_ws_client, monkeypatch)
    payload = await _adoption(client, service, archive)
    before = await service.async_get_document(_DASHBOARD)
    for override, code in (
        ({"retired_snapshot": "0" * 64}, "snapshot_changed"),
        ({"incarnation": "stale"}, "stale_incarnation"),
        ({"edit_revision": before.get("edit_revision", 0) + 1}, "conflict"),
        ({"dashboard": "lovelace"}, "retired_not_found"),
    ):
        response = await _call(client, "adopt_pins", **(payload | override))
        assert response["error"]["code"] == code
        assert "result" not in response
        assert await service.async_get_document(_DASHBOARD) == before
    assert (
        await Store[dict[str, Any]](
            hass, 1, documents.storage_key(_DASHBOARD), read_only=True
        ).async_load()
        == before
    )


async def test_forged_persisted_locator_is_never_followed_by_retired_commands(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, service, archive = await _retired(hass, hass_ws_client, monkeypatch)
    before = await service.async_get_document(_DASHBOARD)
    index = Store[dict[str, Any]](hass, 1, documents.INDEX_KEY)
    data = await index.async_load()
    data["retired"][0]["storage_key"] = documents.storage_key("lovelace")
    await index.async_save(data)
    service.async_stop()
    hass.data[documents.DOMAIN].pop(documents.DATA_DOCUMENTS)
    restored = await documents.async_setup_filter_documents(hass)
    for command, payload in (("list", {}), ("get", _source(archive))):
        response = await _call(client, command, **payload)
        assert response["error"]["code"] == "invalid_document"
    # Loading invalidates analysis authority without rewriting the saved evidence.
    assert await restored.async_get_document(_DASHBOARD) == {
        **before,
        "analysis_available": False,
    }
    assert (
        await Store[dict[str, Any]](
            hass, 1, documents.storage_key(_DASHBOARD), read_only=True
        ).async_load()
        == before
    )


async def test_get_auth_is_rechecked_after_archive_hash_projection(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    hass_admin_user: Any,
) -> None:
    client, _, archive = await _retired(hass, hass_ws_client, monkeypatch)
    entered, release = asyncio.Event(), threading.Event()
    project = admin._archive_page

    def paused(document: dict[str, Any], msg: dict[str, Any]) -> dict[str, Any]:
        result = project(document, msg)
        hass.loop.call_soon_threadsafe(entered.set)
        assert release.wait(5)
        return result

    monkeypatch.setattr(admin, "_archive_page", paused)
    await client.send_json_auto_id({"type": _PREFIX + "get", **_source(archive)})
    async with asyncio.timeout(5):
        await entered.wait()
    try:
        await hass.auth.async_update_user(
            hass_admin_user, group_ids=[GROUP_ID_READ_ONLY]
        )
    finally:
        release.set()
    assert (await client.receive_json())["error"]["code"] == "unauthorized"


async def test_revocation_during_real_write_suppresses_success_without_rollback_claim(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    hass_admin_user: Any,
) -> None:
    client, service, archive = await _retired(hass, hass_ws_client, monkeypatch)
    payload = await _adoption(client, service, archive)
    store = Store[dict[str, Any]](hass, 1, documents.storage_key(_DASHBOARD))
    entered, release = asyncio.Event(), threading.Event()
    _pause_replacement(
        monkeypatch,
        hass,
        store.path,
        lambda data: bool(data.get("pins")),
        entered,
        release,
    )
    await client.send_json_auto_id({"type": _PREFIX + "adopt_pins", **payload})
    async with asyncio.timeout(5):
        await entered.wait()
    try:
        await hass.auth.async_update_user(
            hass_admin_user, group_ids=[GROUP_ID_READ_ONLY]
        )
    finally:
        release.set()
    response = await client.receive_json()
    assert response["error"]["code"] == "unauthorized" and "result" not in response
    # Confirmed storage survives loss of response authority.
    after = await service.async_get_document(_DASHBOARD)
    assert set(after["pins"]) == set(archive["pins"])
    assert (
        await Store[dict[str, Any]](hass, 1, store.key, read_only=True).async_load()
        == after
    )
