"""Core WebSocket custody for content-free authoritative invalidation hints."""

import asyncio
import copy
from collections.abc import Callable
from typing import Any

import pytest
from homeassistant.auth.const import GROUP_ID_READ_ONLY
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError

from custom_components.panel_assistant import entity_filter_admin as admin_api
from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.const import DOMAIN

from .test_entity_filter_admin import (
    _PREFIX,
    WsFactory,
)
from .test_entity_filter_admin import (
    admin as admin,
)


async def _subscribe(client: Any) -> int:
    await client.send_json_auto_id({"type": _PREFIX + "subscribe"})
    result = await client.receive_json()
    assert result["success"], result
    assert result["result"] == {"read_only": True, "serving": False}
    event = await client.receive_json()
    assert event == {
        "id": result["id"],
        "type": "event",
        "event": {"type": "invalidate"},
    }
    return int(result["id"])


def _watch_listener(
    service: documents.EntityFilterDocuments, monkeypatch: pytest.MonkeyPatch
) -> tuple[list[Callable[[], None]], list[bool]]:
    original = service.async_subscribe_documents
    changes: list[Callable[[], None]] = []
    removed: list[bool] = []

    def subscribe(
        changed: Callable[[], None], stopped: Callable[[], None]
    ) -> Callable[[], None]:
        changes.append(changed)
        unsubscribe = original(changed, stopped)

        def remove() -> None:
            removed.append(True)
            unsubscribe()

        return remove

    monkeypatch.setattr(service, "async_subscribe_documents", subscribe)
    return changes, removed


async def _ping_only(client: Any) -> None:
    await client.send_json_auto_id({"type": "ping"})
    assert (await client.receive_json())["type"] == "pong"


async def test_initial_hint_and_committed_manual_edit_use_existing_authoritative_read(
    hass: HomeAssistant, admin: Any
) -> None:
    await hass.async_block_till_done()
    subscription = await _subscribe(admin)
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    await admin.send_json_auto_id(
        {
            "type": _PREFIX + "set_mode",
            "dashboard": "lovelace",
            "entity_id": "light.first",
            "mode": "pinned",
            "incarnation": before["incarnation"],
            "edit_revision": before["edit_revision"],
        }
    )
    messages = [await admin.receive_json(), await admin.receive_json()]
    result = next(item for item in messages if item["type"] == "result")
    hint = next(item for item in messages if item["type"] == "event")
    assert result["success"] and result["result"]["stored"]
    assert hint == {
        "id": subscription,
        "type": "event",
        "event": {"type": "invalidate"},
    }
    await admin.send_json_auto_id({"type": _PREFIX + "get", "dashboard": "lovelace"})
    current = (await admin.receive_json())["result"]
    assert current["document"]["edit_revision"] == before["edit_revision"] + 1
    assert next(
        row for row in current["entities"]["items"] if row["entity_id"] == "light.first"
    )["pinned"]
    assert current["serving"] is False


@pytest.mark.parametrize("extra", [{"dashboard": "lovelace"}, {"revision": 1}])
async def test_subscription_schema_has_no_client_document_identity(
    admin: Any, extra: dict[str, Any]
) -> None:
    await admin.send_json_auto_id({"type": _PREFIX + "subscribe", **extra})
    assert (await admin.receive_json())["error"]["code"] == "invalid_format"


async def test_nonadministrator_cannot_subscribe(
    hass: HomeAssistant,
    admin: Any,
    hass_ws_client: WsFactory,
    hass_read_only_access_token: str,
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json_auto_id({"type": _PREFIX + "subscribe"})
    assert (await client.receive_json())["error"]["code"] == "unauthorized"


async def test_unsubscribe_and_late_callback_do_not_deliver_again(
    hass: HomeAssistant, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hass.async_block_till_done()
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    changes, removed = _watch_listener(service, monkeypatch)
    subscription = await _subscribe(admin)
    await admin.send_json_auto_id(
        {"type": "unsubscribe_events", "subscription": subscription}
    )
    assert await admin.receive_json() == {
        "id": subscription,
        "type": "event",
        "event": {"kind": "ended"},
    }
    assert (await admin.receive_json())["success"]
    assert removed == [True]
    changes[0]()
    await hass.async_block_till_done()
    await _ping_only(admin)


async def test_real_socket_close_releases_listener_without_mapping_mutation(
    hass: HomeAssistant, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hass.async_block_till_done()
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    changes, removed = _watch_listener(service, monkeypatch)
    await _subscribe(admin)
    await admin.close()
    await hass.async_block_till_done()
    assert removed == [True]
    changes[0]()
    await hass.async_block_till_done()


async def test_new_command_replaces_feed_and_stale_callback_cannot_send(
    hass: HomeAssistant, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hass.async_block_till_done()
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    changes, removed = _watch_listener(service, monkeypatch)
    first = await _subscribe(admin)
    second = await _subscribe(admin)
    assert first != second and removed == [True]
    changes[0]()
    changes[1]()
    await hass.async_block_till_done()
    assert await admin.receive_json() == {
        "id": second,
        "type": "event",
        "event": {"type": "invalidate"},
    }
    await _ping_only(admin)
    await admin.send_json_auto_id({"type": "unsubscribe_events", "subscription": first})
    assert (await admin.receive_json())["error"]["code"] == "not_found"


async def test_idle_authorization_loss_detaches_without_waiting_for_publication(
    hass: HomeAssistant,
    admin: Any,
    hass_admin_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await hass.async_block_till_done()
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    changes, removed = _watch_listener(service, monkeypatch)
    await _subscribe(admin)
    await hass.auth.async_update_user(hass_admin_user, group_ids=[GROUP_ID_READ_ONLY])
    await hass.async_block_till_done()
    assert removed == [True]
    changes[0]()
    await hass.async_block_till_done()
    await _ping_only(admin)


async def test_revocation_during_initial_auth_never_admits_feed(
    hass: HomeAssistant,
    admin: Any,
    hass_admin_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await hass.async_block_till_done()
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    _, removed = _watch_listener(service, monkeypatch)
    original = hass.auth.async_get_user
    entered, release = asyncio.Event(), asyncio.Event()

    async def held(user_id: str) -> Any:
        entered.set()
        await release.wait()
        return await original(user_id)

    monkeypatch.setattr(hass.auth, "async_get_user", held)
    await admin.send_json_auto_id({"type": _PREFIX + "subscribe"})
    await entered.wait()
    await hass.auth.async_update_user(hass_admin_user, group_ids=[GROUP_ID_READ_ONLY])
    release.set()
    response = await admin.receive_json()
    assert response["error"]["code"] == "unauthorized"
    assert removed == [True]
    await _ping_only(admin)


async def test_burst_during_auth_uses_bounded_coalesced_hints(
    hass: HomeAssistant,
    admin: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await hass.async_block_till_done()
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    changes, _ = _watch_listener(service, monkeypatch)
    subscription = await _subscribe(admin)
    original = hass.auth.async_get_user
    entered, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def held(user_id: str) -> Any:
        nonlocal calls
        calls += 1
        entered.set()
        await release.wait()
        return await original(user_id)

    monkeypatch.setattr(hass.auth, "async_get_user", held)
    changes[0]()
    await entered.wait()
    for _ in range(10_000):
        changes[0]()
    release.set()
    await hass.async_block_till_done()
    assert calls == 2
    for _ in range(2):
        assert await admin.receive_json() == {
            "id": subscription,
            "type": "event",
            "event": {"type": "invalidate"},
        }
    await _ping_only(admin)


async def test_stop_synchronously_releases_feed_and_late_callback_is_harmless(
    hass: HomeAssistant, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hass.async_block_till_done()
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    changes, removed = _watch_listener(service, monkeypatch)
    await _subscribe(admin)
    service.async_stop()
    assert removed == [True]
    changes[0]()
    await hass.async_block_till_done()
    await _ping_only(admin)


async def test_stuck_auth_times_out_and_releases_listener(
    hass: HomeAssistant, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hass.async_block_till_done()
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    _, removed = _watch_listener(service, monkeypatch)
    monkeypatch.setattr(admin_api, "_AUTH_TIMEOUT", 0.01)

    async def stuck(user_id: str) -> Any:
        await asyncio.Event().wait()

    monkeypatch.setattr(hass.auth, "async_get_user", stuck)
    await admin.send_json_auto_id({"type": _PREFIX + "subscribe"})
    assert (await admin.receive_json())["error"]["code"] == "unauthorized"
    assert removed == [True]
    await _ping_only(admin)


@pytest.mark.parametrize("initial", [True, False])
async def test_user_event_rejects_a_delayed_captured_admin_result(
    hass: HomeAssistant,
    admin: Any,
    hass_admin_user: Any,
    monkeypatch: pytest.MonkeyPatch,
    initial: bool,
) -> None:
    """An update occurring during auth invalidates its old successful result."""
    await hass.async_block_till_done()
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    changes, removed = _watch_listener(service, monkeypatch)
    if not initial:
        await _subscribe(admin)
    original = hass.auth.async_get_user
    captured = copy.copy(hass_admin_user)
    captured.groups = list(hass_admin_user.groups)
    assert captured.is_admin
    entered, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def held(user_id: str) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            entered.set()
            await release.wait()
            return captured
        return await original(user_id)

    monkeypatch.setattr(hass.auth, "async_get_user", held)
    if initial:
        await admin.send_json_auto_id({"type": _PREFIX + "subscribe"})
    else:
        changes[0]()
    await entered.wait()
    await hass.auth.async_update_user(hass_admin_user, group_ids=[GROUP_ID_READ_ONLY])
    await hass.async_block_till_done(wait_background_tasks=False)
    release.set()
    if initial:
        assert (await admin.receive_json())["error"]["code"] == "unauthorized"
    await hass.async_block_till_done()
    assert calls == 2 and removed == [True]
    await _ping_only(admin)


async def test_replaced_feed_cannot_publish_a_late_old_authorization(
    hass: HomeAssistant, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hass.async_block_till_done()
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    changes, removed = _watch_listener(service, monkeypatch)
    await _subscribe(admin)
    original = hass.auth.async_get_user
    entered, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def delayed(user_id: str) -> Any:
        nonlocal calls
        calls += 1
        user = await original(user_id)
        if calls == 1:
            entered.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                await release.wait()
        return user

    monkeypatch.setattr(hass.auth, "async_get_user", delayed)
    changes[0]()
    await entered.wait()
    replacement = await _subscribe(admin)
    assert removed == [True]
    release.set()
    await hass.async_block_till_done()
    changes[1]()
    await hass.async_block_till_done()
    assert await admin.receive_json() == {
        "id": replacement,
        "type": "event",
        "event": {"type": "invalidate"},
    }
    await _ping_only(admin)


async def test_auth_exception_releases_listener_before_core_error_reply(
    hass: HomeAssistant, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hass.async_block_till_done()
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    _, removed = _watch_listener(service, monkeypatch)

    async def broken(user_id: str) -> Any:
        raise RuntimeError("Authorization dependency failed")

    monkeypatch.setattr(hass.auth, "async_get_user", broken)
    await admin.send_json_auto_id({"type": _PREFIX + "subscribe"})
    assert (await admin.receive_json())["error"]["code"] == "unknown_error"
    assert removed == [True]
    await _ping_only(admin)


async def test_global_listener_capacity_refuses_new_connection_without_replacing_old(
    hass: HomeAssistant,
    admin: Any,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await hass.async_block_till_done()
    monkeypatch.setattr(documents, "MAX_DOCUMENT_SUBSCRIPTIONS", 1)
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    changes, removed = _watch_listener(service, monkeypatch)
    subscription = await _subscribe(admin)
    second = await hass_ws_client(hass)
    await second.send_json_auto_id({"type": _PREFIX + "subscribe"})
    assert (await second.receive_json())["error"]["code"] == "subscription_unavailable"
    changes[0]()
    await hass.async_block_till_done()
    assert (await admin.receive_json())["id"] == subscription
    assert removed == []
    await _ping_only(second)


async def test_failed_document_write_never_sends_a_success_invalidation(
    hass: HomeAssistant, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hass.async_block_till_done()
    await _subscribe(admin)
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    original = Store._async_write_data
    attempts = 0

    async def refuse(self: Any, data: Any) -> None:
        nonlocal attempts
        if self.key == documents.storage_key("lovelace"):
            attempts += 1
            raise WriteError("Controlled document write refusal")
        await original(self, data)

    with monkeypatch.context() as patch:
        patch.setattr(Store, "_async_write_data", refuse)
        await admin.send_json_auto_id(
            {
                "type": _PREFIX + "set_mode",
                "dashboard": "lovelace",
                "entity_id": "light.first",
                "mode": "pinned",
                "incarnation": before["incarnation"],
                "edit_revision": before["edit_revision"],
            }
        )
        assert (await admin.receive_json())["error"]["code"] == "storage_error"
        assert attempts == 1 and await service.async_get_document("lovelace") == before
    await hass.async_block_till_done()
    await _ping_only(admin)


async def test_service_replacement_during_auth_cannot_send_old_feed_hint(
    hass: HomeAssistant, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hass.async_block_till_done()
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    changes, removed = _watch_listener(service, monkeypatch)
    await _subscribe(admin)
    original = hass.auth.async_get_user
    entered, release = asyncio.Event(), asyncio.Event()

    async def held(user_id: str) -> Any:
        entered.set()
        await release.wait()
        return await original(user_id)

    monkeypatch.setattr(hass.auth, "async_get_user", held)
    changes[0]()
    await entered.wait()
    hass.data[DOMAIN][documents.DATA_DOCUMENTS] = object()
    release.set()
    await hass.async_block_till_done()
    assert removed == [True]
    await _ping_only(admin)
    hass.data[DOMAIN][documents.DATA_DOCUMENTS] = service


@pytest.mark.parametrize("replace", [False, True])
async def test_service_loss_during_initial_auth_finishes_request_without_admission(
    hass: HomeAssistant,
    admin: Any,
    monkeypatch: pytest.MonkeyPatch,
    replace: bool,
) -> None:
    await hass.async_block_till_done()
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    _, removed = _watch_listener(service, monkeypatch)
    original = hass.auth.async_get_user
    entered, release = asyncio.Event(), asyncio.Event()

    async def held(user_id: str) -> Any:
        entered.set()
        await release.wait()
        return await original(user_id)

    monkeypatch.setattr(hass.auth, "async_get_user", held)
    await admin.send_json_auto_id({"type": _PREFIX + "subscribe"})
    await entered.wait()
    if replace:
        hass.data[DOMAIN][documents.DATA_DOCUMENTS] = object()
        release.set()
    else:
        service.async_stop()
    response = await admin.receive_json()
    assert response["error"]["code"] == "analysis_unavailable"
    assert "result" not in response and removed == [True]
    release.set()
    await hass.async_block_till_done()
    await _ping_only(admin)
    hass.data[DOMAIN][documents.DATA_DOCUMENTS] = service
