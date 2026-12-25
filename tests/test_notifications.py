"""Notify callers create native pending records; panel arrival is best effort."""

from dataclasses import replace
from datetime import date
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components import persistent_notification
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
)

from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.notifications import CONF_NOTIFY_SLUG

from .test_native import _setup, panel_patches
from .test_transport import HEALTH, WsClientFactory, _receive, _send
from .test_transport_commands import _call, _connect, _raised


def _service(entry: MockConfigEntry) -> str:
    return f"panel_assistant_{entry.data[CONF_NOTIFY_SLUG]}"


async def test_native_queue_subscription_and_panel_arrival_share_identity(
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
        capabilities=["state", "notifications_v2"],
    )
    assert "notifications_v2" in panel.result["capabilities"]
    viewer = await hass_ws_client(hass)
    assert (await _send(viewer, {"type": "persistent_notification/subscribe"}))[
        "success"
    ]
    assert (await _receive(viewer))["event"]["notifications"] == {}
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
        "prominence": "passive",
    }
    native = (await _receive(viewer))["event"]
    assert native["type"] == "added"
    record = native["notifications"][event["command_id"]]
    assert record["notification_id"] == event["command_id"]
    assert record["message"] == "<b>Laundry ready</b> 🧺"
    assert record["title"] == "Utility room"
    assert not call.done()
    await panel.answer(event["command_id"], "applied")
    await call
    await hass.services.async_call(
        "persistent_notification",
        "dismiss",
        {"notification_id": event["command_id"]},
        blocking=True,
    )
    removed = (await _receive(viewer))["event"]
    assert removed["type"] == "removed"
    assert set(removed["notifications"]) == {event["command_id"]}
    assert (await _send(viewer, {"type": "persistent_notification/get"}))[
        "result"
    ] == []


@pytest.mark.parametrize(
    ("payload", "error"),
    [
        ({"message": "x", "data": {"actions": []}}, "invalid"),
        ({"message": "x", "data": {"actions": [{"action": "A"}] * 4}}, "invalid"),
        ({"message": "x", "data": {"actions": [{"action": "A"}]}}, "invalid"),
        ({"message": "x", "data": {"actions": ["A"]}}, "invalid"),
        (
            {"message": "x", "data": {"actions": [{"action": "", "title": "A"}]}},
            "invalid",
        ),
        (
            {
                "message": "x",
                "data": {"actions": [{"action": "A", "title": "🙂" * 25}]},
            },
            "invalid",
        ),
        (
            {"message": "x", "data": {"actions": [{"action": "A\n", "title": "A"}]}},
            "invalid",
        ),
        (
            {
                "message": "x",
                "data": {"actions": [{"action": "A", "title": "A"}] * 2},
            },
            "invalid",
        ),
        (
            {"message": "x", "data": {"actions": [{"action": "REPLY", "title": "R"}]}},
            "unsupported",
        ),
        (
            {
                "message": "x",
                "data": {
                    "actions": [{"action": "A", "title": "A", "behavior": "textInput"}]
                },
            },
            "unsupported",
        ),
        (
            {
                "message": "x",
                "data": {
                    "actions": [
                        {"action": "A", "title": "A", "authenticationRequired": True}
                    ]
                },
            },
            "unsupported",
        ),
        (
            {
                "message": "x",
                "data": {
                    "actions": [
                        {"action": "URI", "title": "U", "uri": "https://example.com"}
                    ]
                },
            },
            "invalid",
        ),
        (
            {
                "message": "x",
                "data": {"actions": [{"action": "URI", "title": "U", "uri": "//e/x"}]},
            },
            "invalid",
        ),
        (
            {"message": "x", "data": {"actions": [{"action": "URI", "title": "U"}]}},
            "invalid",
        ),
        (
            {
                "message": "x",
                "data": {"actions": [{"action": "A", "title": "A", "uri": "/x"}]},
            },
            "invalid",
        ),
        ({"message": "x", "data": {"tag": ""}}, "invalid"),
        ({"message": "x", "data": {"tag": "t" * 129}}, "invalid"),
        ({"message": "x", "data": {"tag": 1}}, "invalid"),
        ({"message": "x", "data": {"timeout": 0}}, "invalid"),
        ({"message": "x", "data": {"timeout": True}}, "invalid"),
        ({"message": "x", "data": {"timeout": 86401}}, "invalid"),
        ({"message": "x", "data": {"sticky": "yes"}}, "invalid"),
        ({"message": "clear_notification"}, "invalid"),
        ({"message": "clear_notification", "data": {"tag": ""}}, "invalid"),
        ({"message": "x", "data": {"image": "https://example.com/a.png"}}, "invalid"),
        ({"message": "x", "data": {"image": "//example.com/a.png"}}, "invalid"),
        ({"message": "x", "data": {"image": "@example.com/a.png"}}, "invalid"),
        ({"message": "x", "data": {"image": "/a\\b.png"}}, "invalid"),
        ({"message": "x", "data": {"image": "/a b.png"}}, "invalid"),
        ({"message": "x", "data": {"image": "/"}}, "invalid"),
        ({"message": "x", "data": {"image": "/" + "a" * 2048}}, "invalid"),
        ({"message": "x", "data": {"image": ["/a.png"]}}, "invalid"),
        ({"message": "x", "data": {"video": "/a.mp4"}}, "unsupported"),
        ({"message": "command_screen_on"}, "unsupported"),
        ({"message": "x", "data": {"ttl": True}}, "invalid"),
        ({"message": "x", "data": {"ttl": -1}}, "invalid"),
        ({"message": "x", "data": {"ttl": 3601}}, "invalid"),
        ({"message": "x", "data": {"priority": "urgent"}}, "invalid"),
        ({"message": "x", "data": {"push": []}}, "invalid"),
        ({"message": "x", "data": {"push": {"interruption-level": []}}}, "invalid"),
        ({"message": "🙂" * 1025}, "invalid"),
        ({"message": "x", "title": "🙂" * 65}, "invalid"),
        ({"message": "x", "data": {"unknown": "x" * 16384}}, "invalid"),
        ({"message": "x", "data": {"entity_id": "camera."}}, "invalid"),
        ({"message": "x", "data": {"entity_id": "camera.Front Door"}}, "invalid"),
        ({"message": "x", "data": {"entity_id": "camera." + "a" * 249}}, "invalid"),
        ({"message": "x", "data": {"entity_id": "camera.porch\n"}}, "invalid"),
        ({"message": "x", "data": {"entity_id": "camera.porch\u0661"}}, "invalid"),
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
    await _assert_rejected_payload(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        payload,
        error,
    )


async def test_a_value_that_cannot_be_sent_is_named(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    payload = {"message": "x", "data": {"when": date(2026, 9, 14)}}
    raised = await _raised(_call(hass, "notify", _service(entry), payload))
    assert raised.translation_key == "notification_invalid"
    assert raised.translation_placeholders == {
        "reason": "message, title or data contains a value that cannot be sent, "
        "such as a date"
    }


async def _assert_rejected_payload(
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
        capabilities=["state", "notifications_v2"],
    )
    raised = await _raised(_call(hass, "notify", _service(entry), payload))
    assert raised.translation_key == f"notification_{error}"
    await panel.nothing_sent()
    viewer = await hass_ws_client(hass)
    assert (await _send(viewer, {"type": "persistent_notification/get"}))[
        "result"
    ] == []


async def test_offline_old_client_and_refused_arrival_keep_native_messages(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    service = _service(entry)

    def said(reason: str) -> bool:
        # Every send that shows no card says why, at a level the default log keeps.
        return any(
            r.levelname == "WARNING"
            and entry.title in r.getMessage()
            and reason in r.getMessage()
            for r in caplog.records
        )

    await _call(hass, "notify", service, {"message": "Offline"})
    assert said("the panel is not connected")
    old = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        capabilities=["state", "notifications_v1"],
    )
    assert "notifications_v1" not in old.result["capabilities"]
    await _call(hass, "notify", service, {"message": "Old app"})
    await old.nothing_sent()
    assert said("the panel app cannot show notifications")
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        capabilities=["state", "notifications_v2"],
    )
    call = _call(hass, "notify", service, {"message": "No mounted HA dashboard"})
    event = (await _receive(panel.client))["event"]
    await panel.answer(event["command_id"], "refused", code="hardware_unavailable")
    await call
    assert said("Panel notifications is off on the panel")
    assert not any(
        "No mounted HA dashboard" in r.getMessage()
        for r in caplog.records
        if r.name.startswith("custom_components.panel_assistant")
    ), "our log never carries the text"
    viewer = await hass_ws_client(hass)
    records = (await _send(viewer, {"type": "persistent_notification/get"}))["result"]
    assert {item["message"] for item in records} == {
        "Offline",
        "Old app",
        "No mounted HA dashboard",
    }
    assert len({item["notification_id"] for item in records}) == 3
    await hass.services.async_call(
        "persistent_notification", "dismiss_all", {}, blocking=True
    )
    assert (await _send(viewer, {"type": "persistent_notification/get"}))[
        "result"
    ] == []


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
        capabilities=["state", "notifications_v2"],
    )
    call = _call(
        hass, "notify", service, {"message": "One attempt", "data": {"ttl": 0}}
    )
    event = (await _receive(panel.client))["event"]
    assert event["deadline_ms"] == 10000
    await panel.client.close()
    await call
    viewer = await hass_ws_client(hass)
    records = (await _send(viewer, {"type": "persistent_notification/get"}))["result"]
    assert len(records) == 1
    assert records[0]["notification_id"] == event["command_id"]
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
        capabilities=["state", "notifications_v2"],
    )
    await connected.nothing_sent()


@pytest.mark.parametrize(
    ("options", "prominence"),
    [
        ({}, "passive"),
        ({"priority": "high"}, "passive"),
        ({"push": {"interruption-level": "passive"}}, "passive"),
        ({"push": {"interruption-level": "active"}}, "active"),
        ({"push": {"interruption-level": "time-sensitive"}}, "time-sensitive"),
        ({"push": {"interruption-level": "critical"}}, "critical"),
    ],
)
async def test_selector_reaches_panel_without_overwriting_other_native_items(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    options: dict[str, Any],
    prominence: str,
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        capabilities=["state", "notifications_v2"],
    )
    ids = []
    for message in ("First", "Second"):
        call = _call(
            hass, "notify", _service(entry), {"message": message, "data": options}
        )
        event = (await _receive(panel.client))["event"]
        assert event["notification"] == {
            "id": event["command_id"],
            "message": message,
            "prominence": prominence,
        }
        assert 1 <= len(event["command_id"]) <= 128
        ids.append(event["command_id"])
        await panel.answer(event["command_id"], "applied")
        await call
    assert len(set(ids)) == 2
    viewer = await hass_ws_client(hass)
    records = (await _send(viewer, {"type": "persistent_notification/get"}))["result"]
    assert {item["notification_id"]: item["message"] for item in records} == dict(
        zip(ids, ("First", "Second"), strict=True)
    )
    await hass.services.async_call(
        "persistent_notification",
        "dismiss",
        {"notification_id": ids[0]},
        blocking=True,
    )
    remaining = (await _send(viewer, {"type": "persistent_notification/get"}))["result"]
    assert [item["notification_id"] for item in remaining] == [ids[1]]


@pytest.mark.parametrize("failure", ["timeout", "transport_exception", "failed"])
async def test_arrival_failure_does_not_turn_queue_acceptance_into_retry_error(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    failure: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        capabilities=["state", "notifications_v2"],
    )
    if failure == "transport_exception":
        with patch(
            "custom_components.panel_assistant.notifications.async_deliver",
            side_effect=RuntimeError("transport unavailable"),
        ):
            await _call(hass, "notify", _service(entry), {"message": "Still pending"})
    else:
        with patch(
            "custom_components.panel_assistant.notifications.COMMAND_TIMEOUT", 0.1
        ):
            call = _call(hass, "notify", _service(entry), {"message": "Still pending"})
            event = (await _receive(panel.client))["event"]
            if failure == "failed":
                await panel.answer(event["command_id"], "failed", code="failed")
            await call
    viewer = await hass_ws_client(hass)
    records = (await _send(viewer, {"type": "persistent_notification/get"}))["result"]
    assert len(records) == 1
    assert records[0]["message"] == "Still pending"
    if failure == "timeout":
        assert "the panel did not confirm it was shown" in caplog.text
        assert "not shown" not in caplog.text
    else:
        assert "was not shown on the panel" in caplog.text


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
        capabilities=["state", "notifications_v2"],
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
    await _call(hass, "notify", second_service, {"message": "Still registered"})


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
        capabilities=["state", "notifications_v2"],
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


@pytest.mark.parametrize(
    ("capabilities", "carried"),
    [
        (["state", "notifications_v2", "notification_rich_v1"], True),
        (["state", "notifications_v2"], False),
    ],
)
async def test_same_ha_image_reaches_capable_panel_and_text_reaches_older_one(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    capabilities: list[str],
    carried: bool,
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, capabilities=capabilities
    )
    assert set(capabilities) <= set(panel.result["capabilities"])
    call = _call(
        hass,
        "notify",
        _service(entry),
        {
            "message": "Someone is at the door",
            "title": "Doorbell",
            "data": {
                "image": "/api/camera_proxy/camera.porch?x=1",
                "push": {"interruption-level": "active"},
            },
        },
    )
    event = (await _receive(panel.client))["event"]
    expected = {
        "id": event["command_id"],
        "message": "Someone is at the door",
        "title": "Doorbell",
        "prominence": "active",
    }
    if carried:
        expected["image"] = "/api/camera_proxy/camera.porch?x=1"
    assert event["notification"] == expected
    await panel.answer(event["command_id"], "applied")
    await call
    viewer = await hass_ws_client(hass)
    records = (await _send(viewer, {"type": "persistent_notification/get"}))["result"]
    # The canonical record keeps the text alone; the image is arrival metadata.
    assert [(r["message"], r["title"]) for r in records] == [
        ("Someone is at the door", "Doorbell")
    ]


@pytest.mark.parametrize(
    ("capabilities", "features", "entity_id", "carried"),
    [
        # An app that plays the camera, one that cannot, and one older still.
        (["notification_rich_v1"], ["notification_camera_v1"], "camera.porch", True),
        (["notification_rich_v1"], [], "camera.porch", False),
        ([], [], "camera.porch", False),
        # The Companion field names other entities too; the card has no use for them.
        (["notification_rich_v1"], ["notification_camera_v1"], "light.porch", False),
        (["notification_rich_v1"], ["notification_camera_v1"], ["camera.a"], False),
    ],
)
async def test_a_camera_reaches_only_an_app_that_plays_it(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    capabilities: list[str],
    features: list[str],
    entity_id: Any,
    carried: bool,
) -> None:
    """Every other panel still gets the same card, without the camera."""
    entry = await _setup(hass, hass_read_only_user.id)
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        capabilities=["state", "notifications_v2", *capabilities],
        features=features,
    )
    call = _call(
        hass,
        "notify",
        _service(entry),
        {"message": "Someone is at the door", "data": {"entity_id": entity_id}},
    )
    event = (await _receive(panel.client))["event"]
    expected = {
        "id": event["command_id"],
        "message": "Someone is at the door",
        "prominence": "passive",
    }
    if carried:
        expected["camera"] = "camera.porch"
    assert event["notification"] == expected
    await panel.answer(event["command_id"], "applied")
    await call


ACTIONS_PANEL = ["state", "notifications_v2", "notification_rich_v1"]
GARAGE: dict[str, Any] = {
    "message": "Garage door open",
    "title": "Garage",
    "data": {
        "tag": "garage",
        "push": {"interruption-level": "time-sensitive"},
        "actions": [
            {"action": "CLOSE_GARAGE", "title": "Close it"},
            {"action": "URI", "title": "Cameras", "uri": "/lovelace/cameras"},
        ],
    },
}


async def _deliver(
    hass: HomeAssistant, entry: MockConfigEntry, panel: Any, payload: dict[str, Any]
) -> dict[str, Any]:
    call = _call(hass, "notify", _service(entry), payload)
    event: dict[str, Any] = (await _receive(panel.client))["event"]
    assert event["kind"] == "notification"
    await panel.answer(event["command_id"], "applied")
    await call
    return event


async def _tap(
    panel: Any, notification_id: str, tap: str, event: str = "action", **extra: Any
) -> dict[str, Any]:
    return await _send(
        panel.client,
        {
            "type": "panel_assistant/notification_callback",
            "session": panel.token,
            "notification_id": notification_id,
            "tap": tap,
            "event": event,
            **extra,
        },
    )


async def _pending(hass: HomeAssistant, hass_ws_client: WsClientFactory) -> set[str]:
    viewer = await hass_ws_client(hass)
    result = (await _send(viewer, {"type": "persistent_notification/get"}))["result"]
    return {item["notification_id"] for item in result}


async def test_card_tap_fires_one_companion_action_event_and_clears_the_item(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, capabilities=ACTIONS_PANEL
    )
    assert "notification_rich_v1" in panel.result["capabilities"]
    actions = async_capture_events(hass, "mobile_app_notification_action")
    cleared = async_capture_events(hass, "mobile_app_notification_cleared")
    event = await _deliver(hass, entry, panel, GARAGE)
    item = event["notification"]
    assert item["actions"] == GARAGE["data"]["actions"]
    assert "tag" not in item and "sticky" not in item
    nid = item["id"]

    assert not (await _tap(panel, nid, "t0", action="OPEN_DOOR"))["success"]
    assert not (await _tap(panel, nid, "t0"))["success"]
    assert (await _tap(panel, nid, "t1", action="CLOSE_GARAGE"))["success"]
    await hass.async_block_till_done()
    assert len(actions) == 1
    data = actions[0].data
    assert data["action"] == "CLOSE_GARAGE"
    assert data["message"] == "Garage door open"
    assert data["title"] == "Garage"
    assert data["tag"] == "garage"
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    assert device is not None and data["device_id"] == device.id
    assert actions[0].context.user_id == hass_read_only_user.id
    # Dealt with, as on a phone: it leaves the shared list.
    assert nid not in await _pending(hass, hass_ws_client)
    # A resent frame of the same tap, a second tap and a late cleared fire nothing.
    assert not (await _tap(panel, nid, "t1", action="CLOSE_GARAGE"))["success"]
    assert not (await _tap(panel, nid, "t2", action="URI"))["success"]
    assert not (await _tap(panel, nid, "t3", "cleared"))["success"]
    await hass.async_block_till_done()
    assert len(actions) == 1 and cleared == []


async def test_card_dismissal_fires_cleared_once_and_sticky_cards_stay(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, capabilities=ACTIONS_PANEL
    )
    actions = async_capture_events(hass, "mobile_app_notification_action")
    cleared = async_capture_events(hass, "mobile_app_notification_cleared")
    sticky = {**GARAGE, "data": {**GARAGE["data"], "sticky": "true", "tag": "s"}}
    nid = (await _deliver(hass, entry, panel, sticky))["notification"]["id"]
    assert (await _tap(panel, nid, "a", action="CLOSE_GARAGE"))["success"]
    assert (await _tap(panel, nid, "a", action="CLOSE_GARAGE"))["success"]
    assert (await _tap(panel, nid, "b", action="URI"))["success"]
    await hass.async_block_till_done()
    assert [event.data["action"] for event in actions] == ["CLOSE_GARAGE", "URI"]
    assert nid in await _pending(hass, hass_ws_client)
    assert (await _tap(panel, nid, "c", "cleared"))["success"]
    await hass.async_block_till_done()
    assert len(cleared) == 1 and cleared[0].data["tag"] == "s"
    assert "action" not in cleared[0].data
    assert nid not in await _pending(hass, hass_ws_client)
    assert not (await _tap(panel, nid, "d", action="URI"))["success"]
    await hass.async_block_till_done()
    assert len(actions) == 2 and len(cleared) == 1


async def test_removed_replaced_and_foreign_items_never_emit(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, capabilities=ACTIONS_PANEL
    )
    fired = async_capture_events(hass, "mobile_app_notification_action")
    tap = {"action": "CLOSE_GARAGE"}

    # Dismissed from another client's Notifications list.
    removed = (await _deliver(hass, entry, panel, GARAGE))["notification"]["id"]
    await hass.services.async_call(
        "persistent_notification", "dismiss", {"notification_id": removed}, True
    )
    assert not (await _tap(panel, removed, "1", **tap))["success"]

    # The same tag replaces the item: the old card's tap is stale.
    old = (await _deliver(hass, entry, panel, GARAGE))["notification"]["id"]
    new = (await _deliver(hass, entry, panel, GARAGE))["notification"]["id"]
    assert old != new
    assert old not in (pending := await _pending(hass, hass_ws_client))
    assert new in pending
    assert not (await _tap(panel, old, "2", **tap))["success"]

    # Someone recreates the HA record under the same id: a new revision.
    persistent_notification.async_create(hass, "changed", notification_id=new)
    assert not (await _tap(panel, new, "3", **tap))["success"]

    # A record delivered to another panel is not this panel's to answer.
    other = (await _deliver(hass, entry, panel, GARAGE))["notification"]["id"]
    notifier = hass.data[DOMAIN]["notifications"]
    notifier.callbacks[other].entry_id = "another-panel"
    assert not (await _tap(panel, other, "4", **tap))["success"]

    # Dismiss all clears everything.
    last = {**GARAGE, "data": {**GARAGE["data"], "tag": "other"}}
    gone = (await _deliver(hass, entry, panel, last))["notification"]["id"]
    await hass.services.async_call("persistent_notification", "dismiss_all", {}, True)
    assert not (await _tap(panel, gone, "5", **tap))["success"]
    await hass.async_block_till_done()
    assert fired == []


async def test_clear_notification_removes_the_tagged_item_on_that_panel_only(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, capabilities=ACTIONS_PANEL
    )
    tagged = (await _deliver(hass, entry, panel, GARAGE))["notification"]["id"]
    plain = (await _deliver(hass, entry, panel, {"message": "Plain"}))["notification"][
        "id"
    ]
    await _call(
        hass,
        "notify",
        _service(entry),
        {"message": "clear_notification", "data": {"tag": "unknown"}},
    )
    assert {tagged, plain} <= await _pending(hass, hass_ws_client)
    await _call(
        hass,
        "notify",
        _service(entry),
        {"message": "clear_notification", "data": {"tag": "garage"}},
    )
    pending = await _pending(hass, hass_ws_client)
    assert tagged not in pending and plain in pending
    assert not (await _tap(panel, tagged, "x", action="CLOSE_GARAGE"))["success"]
    await panel.nothing_sent()


async def test_older_panel_gets_text_and_its_session_cannot_emit(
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
        capabilities=["state", "notifications_v2"],
    )
    timed = {**GARAGE, "data": {**GARAGE["data"], "timeout": 30}}
    item = (await _deliver(hass, entry, panel, timed))["notification"]
    assert "actions" not in item and "timeout" not in item
    assert not (await _tap(panel, item["id"], "1", action="CLOSE_GARAGE"))["success"]
    # A card delivered to a capable session cannot be answered once the panel
    # reconnects without the grant, as after a downgrade.
    capable = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, capabilities=ACTIONS_PANEL
    )
    held = (await _deliver(hass, entry, capable, GARAGE))["notification"]["id"]
    older = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        capabilities=["state", "notifications_v2"],
    )
    fired = async_capture_events(hass, "mobile_app_notification_action")
    assert not (await _tap(older, held, "2", action="CLOSE_GARAGE"))["success"]
    await hass.async_block_till_done()
    assert fired == []


async def test_timeout_reaches_a_capable_panel_and_a_new_session_keeps_the_card(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, capabilities=ACTIONS_PANEL
    )
    timed = {**GARAGE, "data": {**GARAGE["data"], "timeout": 30}}
    item = (await _deliver(hass, entry, panel, timed))["notification"]
    assert item["timeout"] == 30
    # A transport reconnect supersedes the session, not the HA record: the
    # card the page still shows answers through the new session.
    again = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, capabilities=ACTIONS_PANEL
    )
    closed = (await _receive(panel.client))["event"]
    assert closed["kind"] == "session_closed"
    stale = await _tap(panel, item["id"], "1", action="CLOSE_GARAGE")
    assert not stale["success"] and stale["error"]["code"] == "session_unknown"
    fired = async_capture_events(hass, "mobile_app_notification_action")
    assert (await _tap(again, item["id"], "1", action="CLOSE_GARAGE"))["success"]
    await hass.async_block_till_done()
    assert len(fired) == 1


async def test_one_panels_traffic_never_evicts_another_panels_live_card(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, capabilities=ACTIONS_PANEL
    )
    notifier = hass.data[DOMAIN]["notifications"]
    alarm = (
        await _deliver(
            hass, entry, panel, {**GARAGE, "data": {**GARAGE["data"], "tag": "alarm"}}
        )
    )["notification"]["id"]
    notifier.callbacks[alarm].entry_id = "another-panel"
    ids = [
        (
            await _deliver(
                hass,
                entry,
                panel,
                {
                    "message": f"m{i}",
                    "data": {"actions": [{"action": "OK", "title": "OK"}]},
                },
            )
        )["notification"]["id"]
        for i in range(17)
    ]
    assert alarm in notifier.callbacks, (
        "another panel's card survives this one's traffic"
    )
    assert ids[0] not in notifier.callbacks and ids[1] in notifier.callbacks
    assert sum(r.entry_id == entry.entry_id for r in notifier.callbacks.values()) == 16
    assert not (await _tap(panel, ids[0], "t", action="OK"))["success"]
    assert (await _tap(panel, ids[-1], "t", action="OK"))["success"]


async def test_a_timed_out_card_cannot_emit_and_its_record_stays_listed(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, capabilities=ACTIONS_PANEL
    )
    notifier = hass.data[DOMAIN]["notifications"]
    timed = {**GARAGE, "data": {**GARAGE["data"], "timeout": 30}}
    nid = (await _deliver(hass, entry, panel, timed))["notification"]["id"]
    expires = notifier.callbacks[nid].expires_at
    assert expires is not None and 29 < expires - hass.loop.time() <= 30
    fired = async_capture_events(hass, "mobile_app_notification_action")
    with patch.object(hass.loop, "time", return_value=expires):
        assert not (await _tap(panel, nid, "late", action="CLOSE_GARAGE"))["success"]
    await hass.async_block_till_done()
    assert fired == [] and nid not in notifier.callbacks
    assert nid in await _pending(hass, hass_ws_client)


async def test_several_uri_buttons_are_admitted_like_the_companion_app(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, capabilities=ACTIONS_PANEL
    )
    links = [
        {"action": "URI", "title": "Cameras", "uri": "/lovelace/cameras"},
        {"action": "URI", "title": "Map", "uri": "/map"},
    ]
    item = (
        await _deliver(
            hass, entry, panel, {"message": "Links", "data": {"actions": links}}
        )
    )["notification"]
    assert item["actions"] == links
    fired = async_capture_events(hass, "mobile_app_notification_action")
    assert (await _tap(panel, item["id"], "t", action="URI"))["success"]
    await hass.async_block_till_done()
    assert [event.data["action"] for event in fired] == ["URI"]
