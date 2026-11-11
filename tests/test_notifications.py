"""Notify callers receive the current dashboard's admission, never a queued win."""

from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.notifications import CONF_NOTIFY_SLUG

from .test_native import _setup, panel_patches
from .test_transport import HEALTH, WsClientFactory, _receive
from .test_transport_commands import _call, _connect, _raised


def _service(entry: MockConfigEntry) -> str:
    return f"panel_assistant_{entry.data[CONF_NOTIFY_SLUG]}"


async def test_real_notify_call_waits_for_current_panel_admission(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        capabilities=["state", "notifications_v1"],
    )
    assert "notifications_v1" in panel.result["capabilities"]
    call = _call(
        hass,
        "notify",
        _service(entry),
        {
            "message": "<b>Laundry ready</b> 🧺",
            "title": "Utility room",
            "data": {
                "ttl": 1,
                "priority": "high",
                "push": {"interruption-level": "passive"},
                "importance": "max",
                "channel": "Doorbell",
            },
        },
    )
    event = (await _receive(panel.client))["event"]
    assert event["kind"] == "notification"
    assert event["session"] == panel.token
    assert 0 < event["deadline_ms"] <= 1000
    assert event["notification"] == {
        "id": event["command_id"],
        "message": "<b>Laundry ready</b> 🧺",
        "title": "Utility room",
    }
    assert not call.done()
    await panel.answer(event["command_id"], "applied")
    await call


@pytest.mark.parametrize(
    ("payload", "error"),
    [
        ({"message": "x", "data": {"actions": []}}, "unsupported"),
        ({"message": "x", "data": {"image": "/api/image"}}, "unsupported"),
        (
            {"message": "x", "data": {"push": {"interruption-level": "critical"}}},
            "unsupported",
        ),
        (
            {
                "message": "x",
                "data": {"push": {"interruption-level": "time-sensitive"}},
            },
            "unsupported",
        ),
        ({"message": "command_screen_on"}, "unsupported"),
        ({"message": "x", "data": {"push": {"sound": "default"}}}, "unsupported"),
        ({"message": "x", "data": {"ttl": True}}, "invalid"),
        ({"message": "x", "data": {"ttl": -1}}, "invalid"),
        ({"message": "x", "data": {"ttl": 3601}}, "invalid"),
        ({"message": "x", "data": {"priority": "urgent"}}, "invalid"),
        ({"message": "x", "data": {"push": []}}, "invalid"),
        ({"message": "x", "data": {"push": {"interruption-level": []}}}, "invalid"),
        ({"message": "🙂" * 1025}, "invalid"),
        ({"message": "x", "title": "🙂" * 65}, "invalid"),
        ({"message": "x", "data": {"unknown": "x" * 16384}}, "invalid"),
    ],
)
async def test_unsupported_content_and_invalid_payloads_never_leave_ha(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    payload: dict[str, Any],
    error: str,
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        capabilities=["state", "notifications_v1"],
    )
    raised = await _raised(_call(hass, "notify", _service(entry), payload))
    assert raised.translation_key == f"notification_{error}"
    await panel.nothing_sent()


async def test_offline_old_client_and_unmounted_renderer_are_truthful_errors(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    service = _service(entry)
    assert hass.services.has_service("notify", service)
    raised = await _raised(_call(hass, "notify", service, {"message": "Offline"}))
    assert raised.translation_key == "notification_unavailable"
    old = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    raised = await _raised(_call(hass, "notify", service, {"message": "Old app"}))
    assert raised.translation_key == "notification_unsupported"
    await old.nothing_sent()
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        capabilities=["state", "notifications_v1"],
    )
    call = _call(hass, "notify", service, {"message": "No mounted HA dashboard"})
    event = (await _receive(panel.client))["event"]
    await panel.answer(event["command_id"], "refused", code="hardware_unavailable")
    raised = await _raised(call)
    assert raised.translation_key == "notification_failed"
    assert raised.translation_placeholders == {"reason": "hardware_unavailable"}


async def test_zero_ttl_disconnect_and_reload_never_replay_or_rename_target(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    service = _service(entry)
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        capabilities=["state", "notifications_v1"],
    )
    call = _call(
        hass, "notify", service, {"message": "One attempt", "data": {"ttl": 0}}
    )
    event = (await _receive(panel.client))["event"]
    assert event["deadline_ms"] == 10000
    await panel.client.close()
    raised = await _raised(call)
    assert raised.translation_key == "notification_unavailable"
    assert hass.services.has_service("notify", service)
    hass.config_entries.async_update_entry(entry, title="Renamed panel")
    with panel_patches():
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert not hass.services.has_service("notify", service)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert _service(entry) == service
    assert hass.services.has_service("notify", service)
    connected = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        capabilities=["state", "notifications_v1"],
    )
    await connected.nothing_sent()


async def test_target_cannot_be_redirected_by_callers_target_field(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        capabilities=["state", "notifications_v1"],
    )
    call = _call(
        hass,
        "notify",
        _service(entry),
        {"message": "Bound target", "target": ["another-entry"]},
    )
    event = (await _receive(panel.client))["event"]
    assert event["session"] == panel.token
    await panel.answer(event["command_id"], "applied")
    await call


async def test_unloading_one_of_two_panels_keeps_the_other_target(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    first = await _setup(hass, hass_read_only_user.id)
    second = MockConfigEntry(
        domain=DOMAIN, title=first.title, data={CONF_ADDRESS: "second.local"}
    )
    second.add_to_hass(hass)
    with (
        panel_patches(),
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
            AsyncMock(return_value=replace(HEALTH, discovery_id="b" * 64)),
        ),
    ):
        assert await hass.config_entries.async_setup(second.entry_id)
        await hass.async_block_till_done()
    first_service, second_service = _service(first), _service(second)
    assert first_service != second_service
    assert hass.services.has_service("notify", first_service)
    assert hass.services.has_service("notify", second_service)
    with panel_patches():
        assert await hass.config_entries.async_unload(first.entry_id)
    assert not hass.services.has_service("notify", first_service)
    assert hass.services.has_service("notify", second_service)
    raised = await _raised(
        _call(hass, "notify", second_service, {"message": "Still registered"})
    )
    assert raised.translation_key == "notification_unavailable"


async def test_existing_foreign_notify_service_is_never_overwritten(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    await _setup(hass, hass_read_only_user.id)
    delivered: list[str] = []

    async def foreign(call: Any) -> None:
        delivered.append(call.data["message"])

    hass.services.async_register("notify", "panel_assistant_foreign", foreign)
    second = MockConfigEntry(
        domain=DOMAIN,
        title="Second",
        data={CONF_ADDRESS: "second.local", CONF_NOTIFY_SLUG: "foreign"},
    )
    second.add_to_hass(hass)
    with (
        panel_patches(),
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
            AsyncMock(return_value=replace(HEALTH, discovery_id="b" * 64)),
        ),
    ):
        assert not await hass.config_entries.async_setup(second.entry_id)
    await hass.services.async_call(
        "notify", "panel_assistant_foreign", {"message": "Unchanged"}, blocking=True
    )
    assert delivered == ["Unchanged"]


@pytest.mark.parametrize("normalized_collision", [False, True])
async def test_persisted_slug_cannot_take_another_panels_service(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    normalized_collision: bool,
) -> None:
    first = await _setup(hass, hass_read_only_user.id)
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        capabilities=["state", "notifications_v1"],
    )
    slug = first.data[CONF_NOTIFY_SLUG]
    second = MockConfigEntry(
        domain=DOMAIN,
        title="Second",
        data={
            CONF_ADDRESS: "second.local",
            CONF_NOTIFY_SLUG: slug.upper() if normalized_collision else slug,
        },
    )
    second.add_to_hass(hass)
    with (
        panel_patches(),
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
            AsyncMock(return_value=replace(HEALTH, discovery_id="b" * 64)),
        ),
    ):
        assert not await hass.config_entries.async_setup(second.entry_id)
    call = _call(hass, "notify", _service(first), {"message": "Original owner"})
    event = (await _receive(panel.client))["event"]
    assert event["session"] == panel.token
    await panel.answer(event["command_id"], "applied")
    await call


async def test_concurrently_loaded_entries_share_target_lifecycle(
    hass: HomeAssistant,
) -> None:
    first, second = (
        MockConfigEntry(domain=DOMAIN, title="Same name", data={CONF_ADDRESS: address})
        for address in ("first.local", "second.local")
    )
    first.add_to_hass(hass)
    second.add_to_hass(hass)

    async def health(client: HaPaneldClient) -> Any:
        return replace(
            HEALTH,
            discovery_id=(
                HEALTH.discovery_id
                if client.address.stored_value == "first.local"
                else "b" * 64
            ),
        )

    with (
        panel_patches(),
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
            health,
        ),
    ):
        assert await async_setup_component(hass, DOMAIN, {})
        await hass.async_block_till_done()
        assert hass.services.has_service("notify", _service(first))
        assert hass.services.has_service("notify", _service(second))
        assert await hass.config_entries.async_unload(first.entry_id)
    assert not hass.services.has_service("notify", _service(first))
    assert hass.services.has_service("notify", _service(second))
