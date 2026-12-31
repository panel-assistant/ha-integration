"""All panels' Overview tab: cards from a panel's session, controls sent over it."""
# ruff: noqa: F811 -- imported pytest fixtures are also test arguments.

import asyncio
import base64
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    HaPaneldError,
)
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.hero_images import (
    CHECK_S,
    HERO_INDEX_URL,
    RETRY_S,
    hero_images,
)
from custom_components.panel_assistant.overview import overview_cards
from custom_components.panel_assistant.panel_names import panel_display_name
from custom_components.panel_assistant.renderer_order import RendererChoice
from custom_components.panel_assistant.renderer_preference import (
    set_renderer_preference,
)
from custom_components.panel_assistant.repairs_failure import (
    async_record_update_failure,
)
from custom_components.panel_assistant.status import PanelDevice
from custom_components.panel_assistant.transport_sessions import async_get_sessions

from .test_embed import (  # noqa: F401 (shared native session fixtures)
    HELLO,
    RELAY,
    SessionPanel,
    WsClientFactory,
    _connect_panel,
    entry,
    panel,
    session_panels,
)
from .test_migration_targets import _adb_advertised, _cards
from .test_migration_targets import adb_open as adb_open
from .test_native import DESCRIPTORS, _report


@pytest.fixture(autouse=True)
def hero_index(aioclient_mock: Any) -> Any:
    """The image CMS's published snapshot, with no models unless a test adds some."""
    aioclient_mock.get(HERO_INDEX_URL, json={"revision": "r", "models": []})
    return aioclient_mock


CHANNELS = [
    descriptor
    for descriptor in DESCRIPTORS
    if descriptor["channel"]
    in {"reload", "reboot", "screen", "diag_cpu", "diag_boot", "back"}
]
OBSERVATIONS = [
    {"channel": "screen", "state": "known", "value": {"on": True, "brightness": 128}},
    {"channel": "diag_cpu", "state": "known", "value": 22.5},
    {"channel": "diag_boot", "state": "known", "value": "2026-11-20T10:00:00+00:00"},
]


@pytest.fixture
async def live(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
) -> SessionPanel:
    """The entry's panel, describing a few controls and readings, fully synced."""
    started = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
        {**HELLO, "capabilities": [*RELAY, "commands"], "channels": CHANNELS},
    )
    for sync, observations in (("full_begin", []), ("full_end", OBSERVATIONS)):
        await report(started, sync, observations)
    await hass.async_block_till_done()
    return started


async def report(live: SessionPanel, sync: str, observations: list[Any]) -> None:
    live.acknowledged.clear()
    await live.ws.send_json_auto_id(_report(live.token, sync, observations))
    async with asyncio.timeout(5):
        await live.acknowledged.wait()


async def _event(admin: Any) -> dict[str, Any]:
    async with asyncio.timeout(5):
        message = await admin.receive_json()
    assert message["type"] == "event", message
    event: dict[str, Any] = message["event"]
    return event


async def _subscribe(admin: Any) -> list[dict[str, Any]]:
    await admin.send_json_auto_id({"type": f"{DOMAIN}/overview"})
    result = await admin.receive_json()
    assert result["success"], result
    panels: list[dict[str, Any]] = (await _event(admin))["panels"]
    return panels


async def test_an_overview_ended_by_its_number_says_so_before_the_answer(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, entry: MockConfigEntry
) -> None:
    admin = await hass_ws_client(hass)
    await _subscribe(admin)
    await admin.send_json_auto_id({"type": "unsubscribe_events", "subscription": 1})
    last = await admin.receive_json()
    assert (last["id"], last["event"]) == (1, {"kind": "ended"})
    assert (await admin.receive_json())["success"]


async def test_card_reads_the_session_and_follows_its_observations(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    admin = await hass_ws_client(hass)
    [card] = await _subscribe(admin)
    assert card["entry_id"] == entry.entry_id
    assert card["title"] == panel_display_name(hass, entry)
    assert card["state"] == "online"
    assert card["status"] == "online"
    assert card["controls"] == ["screen", "reload", "back", "reboot"]
    assert card["preview"] is True
    assert card["last_seen"] is not None, "the poll that loaded the entry answered"
    # The update entity it names opens Home Assistant's update dialog.
    assert card["update"]["entity_id"].startswith("update.")
    assert card["screen"] == {"on": True, "brightness": 128}
    assert card["readings"]["diag_cpu"] == {"value": 22.5, "unit": "%"}
    assert card["readings"]["diag_boot"]["value"] == "2026-11-20T10:00:00+00:00"
    # Channels this panel does not describe are absent, not shown as empty values.
    assert card["readings"]["diag_memory"] is None
    # This app predates 0.9.0, so its own Repair is already open; it is this panel's.
    assert [issue["translation_key"] for issue in card["issues"]] == [
        "old_app_needs_090"
    ]

    await report(
        live, "delta", [{"channel": "diag_cpu", "state": "known", "value": 61.0}]
    )
    [card] = (await _event(admin))["panels"]
    assert card["readings"]["diag_cpu"]["value"] == 61.0


async def test_card_keeps_its_readings_while_the_panel_reconnects(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    """The held session's readings stay on the card; its controls go with it."""
    sessions = async_get_sessions(hass)
    ended = sessions.get(entry.entry_id)
    assert ended is not None
    sessions.close(ended, "test socket ended")
    await hass.async_block_till_done()
    [card] = overview_cards(hass)
    assert card["readings"]["diag_cpu"] == {"value": 22.5, "unit": "%"}
    assert card["screen"] == {"on": True, "brightness": 128}
    assert card["controls"] == []
    assert card["preview"] is False


async def test_card_lists_only_its_own_open_repairs(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    admin = await hass_ws_client(hass)
    [before] = await _subscribe(admin)
    already = [issue["issue_id"] for issue in before["issues"]]
    for issue_id, severity in (
        (f"not_signed_in_{entry.entry_id}", ir.IssueSeverity.ERROR),
        ("not_signed_in_another_entry", ir.IssueSeverity.ERROR),
        (f"{entry.entry_id}_update", ir.IssueSeverity.WARNING),
    ):
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=severity,
            translation_key="panel_not_signed_in",
            translation_placeholders={"panel": "Kitchen"},
        )
    await hass.async_block_till_done()
    [card] = (await _event(admin))["panels"]
    ids = [
        issue["issue_id"]
        for issue in card["issues"]
        if issue["issue_id"] not in already
    ]
    assert ids == [f"not_signed_in_{entry.entry_id}", f"{entry.entry_id}_update"], (
        "errors before warnings, and never another panel's"
    )
    assert "not_signed_in_another_entry" not in [i["issue_id"] for i in card["issues"]]
    signed = next(i for i in card["issues"] if i["issue_id"] == ids[0])
    assert signed["placeholders"] == {"panel": "Kitchen"}


async def test_card_shows_its_own_failed_update_repair(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """A failed update's Repair is named on that panel's card and on no other."""
    other = MockConfigEntry(
        domain=DOMAIN, title="Hallway", data={CONF_ADDRESS: "hallway.local"}
    )
    other.add_to_hass(hass)
    await async_record_update_failure(
        hass, entry.entry_id, entry.title, "9.9.9", RuntimeError("update failed")
    )
    await hass.async_block_till_done()

    shown = {
        card["entry_id"]: [
            issue["translation_key"]
            for issue in card["issues"]
            if issue["translation_key"].startswith("installer_failure")
        ]
        for card in overview_cards(hass)
    }
    assert shown == {
        entry.entry_id: ["installer_failure_update"],
        other.entry_id: [],
    }


async def test_a_control_is_sent_once_over_the_session(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    async def applied(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied"}

    live.answers.update({"reload": applied, "screen": applied})
    admin = await hass_ws_client(hass)
    await admin.send_json_auto_id(
        {
            "type": f"{DOMAIN}/overview/command",
            "entry_id": entry.entry_id,
            "channel": "reload",
        }
    )
    reply = await admin.receive_json()
    assert reply["success"], reply
    await admin.send_json_auto_id(
        {
            "type": f"{DOMAIN}/overview/command",
            "entry_id": entry.entry_id,
            "channel": "screen",
            "value": {"on": True, "brightness": 204},
        }
    )
    reply = await admin.receive_json()
    assert reply["success"], reply
    commands = [event for event in live.events if event.get("kind") == "command"]
    assert [(event["channel"], event["value"]) for event in commands] == [
        ("reload", None),
        ("screen", {"on": True, "brightness": 204}),
    ]


@pytest.mark.parametrize(
    ("message", "code"),
    [
        ({"channel": "dashboard"}, "not_supported"),
        ({"channel": "relay1"}, "invalid_format"),
        (
            {"channel": "screen", "value": {"on": True, "brightness": 900}},
            "invalid_format",
        ),
        ({"channel": "screen", "value": {"brightness": 9}}, "invalid_format"),
        ({"channel": "reload", "entry_id": "missing"}, "not_found"),
    ],
)
async def test_a_control_the_panel_cannot_take_sends_nothing(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    live: SessionPanel,
    message: dict[str, Any],
    code: str,
) -> None:
    admin = await hass_ws_client(hass)
    await admin.send_json_auto_id(
        {"type": f"{DOMAIN}/overview/command", "entry_id": entry.entry_id, **message}
    )
    reply = await admin.receive_json()
    assert not reply["success"]
    assert reply["error"]["code"] == code
    assert not [event for event in live.events if event.get("kind") == "command"]


async def test_overview_is_for_administrators_only(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    user = await hass_ws_client(hass, hass_read_only_access_token)
    for message in (
        {"type": f"{DOMAIN}/overview"},
        {
            "type": f"{DOMAIN}/overview/command",
            "entry_id": entry.entry_id,
            "channel": "reload",
        },
        {"type": f"{DOMAIN}/overview/screen", "entry_id": entry.entry_id},
    ):
        await user.send_json_auto_id(message)
        reply = await user.receive_json()
        assert not reply["success"], message
        assert reply["error"]["code"] == "unauthorized"
    assert not live.events


async def test_screen_preview_returns_the_panels_screenshot_and_taps_once(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    png = b"\x89PNG\r\n\x1a\nscreen"

    async def shot(event: dict[str, Any]) -> dict[str, Any]:
        blob = await live.upload(event, png)
        return {"outcome": "applied", "result": {"blob": {**blob, "type": "image/png"}}}

    live.answers.update({"screenshot": shot, "input": shot})
    admin = await hass_ws_client(hass)
    await admin.send_json_auto_id(
        {"type": f"{DOMAIN}/overview/screen", "entry_id": entry.entry_id}
    )
    reply = await admin.receive_json()
    assert reply["success"], reply
    assert base64.b64decode(reply["result"]["data"]) == png
    assert reply["result"]["tapped"] is False
    await admin.send_json_auto_id(
        {
            "type": f"{DOMAIN}/overview/screen",
            "entry_id": entry.entry_id,
            "tap": {"x": 120, "y": 240},
        }
    )
    reply = await admin.receive_json()
    assert reply["success"], reply
    assert reply["result"]["tapped"] is True
    taps = [event for event in live.events if event.get("op") == "input"]
    assert len(taps) == 1
    assert {key: taps[0]["args"][key] for key in ("x", "y", "capture")} == {
        "x": 120,
        "y": 240,
        "capture": 1,
    }
    assert taps[0]["deadline_ms"] == 60_000


async def test_a_session_without_the_commands_grant_offers_no_controls(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
) -> None:
    started = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
        {**HELLO, "capabilities": ["state"], "channels": CHANNELS},
    )
    for sync, observations in (("full_begin", []), ("full_end", OBSERVATIONS)):
        await report(started, sync, observations)
    await hass.async_block_till_done()
    admin = await hass_ws_client(hass)
    [card] = await _subscribe(admin)
    assert card["controls"] == [], "described, but the session cannot take commands"
    assert card["preview"] is False, "no sidebar relay, no screen preview"
    assert "last_seen" in card
    await admin.send_json_auto_id(
        {
            "type": f"{DOMAIN}/overview/command",
            "entry_id": entry.entry_id,
            "channel": "reload",
        }
    )
    reply = await admin.receive_json()
    assert reply["error"]["code"] == "not_supported"
    assert not [event for event in started.events if event.get("kind") == "command"]


ACCESS_CHANNELS = [
    descriptor
    for descriptor in DESCRIPTORS
    if descriptor["channel"]
    in {"dashboard", "launcher", "android_settings", "kiosk_lock", "back"}
]


async def _connect_stating(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    user: Any,
    token: str,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
    screen_access: dict[str, bool],
) -> SessionPanel:
    started = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        user.id,
        token,
        {
            **HELLO,
            "capabilities": [*RELAY, "commands"],
            "channels": ACCESS_CHANNELS,
            "screen_access": screen_access,
        },
    )
    kiosk = {"channel": "kiosk_lock", "state": "known", "value": False}
    for sync, observations in (("full_begin", []), ("full_end", [kiosk])):
        await report(started, sync, observations)
    await hass.async_block_till_done()
    return started


async def test_the_panel_states_what_its_screen_view_can_do(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
) -> None:
    started = await _connect_stating(
        hass,
        hass_ws_client,
        hass_client,
        hass_read_only_user,
        hass_read_only_access_token,
        session_panels,
        entry,
        {"view": True, "control": False},
    )
    admin = await hass_ws_client(hass)
    [card] = await _subscribe(admin)
    assert (card["preview"], card["preview_control"]) == (True, False)
    assert card["controls"] == ["dashboard", "back", "launcher", "android_settings"]
    # Kiosk lock keeps the panel on its dashboard, so it refuses Launcher and
    # Android settings.
    await report(
        started, "delta", [{"channel": "kiosk_lock", "state": "known", "value": True}]
    )
    [card] = (await _event(admin))["panels"]
    assert card["controls"] == ["dashboard", "back"]


async def test_a_panel_without_screen_capture_offers_no_screen_view(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
) -> None:
    await _connect_stating(
        hass,
        hass_ws_client,
        hass_client,
        hass_read_only_user,
        hass_read_only_access_token,
        session_panels,
        entry,
        {"view": False, "control": True},
    )
    admin = await hass_ws_client(hass)
    [card] = await _subscribe(admin)
    assert (card["preview"], card["preview_control"]) == (False, False)


async def test_one_dashboard_button_leaves_show_or_reload_to_the_panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
) -> None:
    started = await _connect_stating(
        hass,
        hass_ws_client,
        hass_client,
        hass_read_only_user,
        hass_read_only_access_token,
        session_panels,
        entry,
        {"view": True, "control": True},
    )

    async def queued(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": "queued\n"}

    started.answers.update({"action": queued})
    admin = await hass_ws_client(hass)
    await admin.send_json_auto_id(
        {
            "type": f"{DOMAIN}/overview/command",
            "entry_id": entry.entry_id,
            "channel": "dashboard_or_reload",
        }
    )
    reply = await admin.receive_json()
    assert reply["success"], reply
    actions = [event for event in started.events if event.get("op") == "action"]
    assert [event["args"]["a"] for event in actions] == ["dashboard_or_reload"]
    assert not [event for event in started.events if event.get("kind") == "command"]


async def test_an_older_app_gets_its_dashboard_shown(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
) -> None:
    started = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
        {**HELLO, "capabilities": [*RELAY, "commands"], "channels": ACCESS_CHANNELS},
    )
    for sync in ("full_begin", "full_end"):
        await report(started, sync, [])

    async def applied(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied"}

    started.answers.update({"dashboard": applied})
    admin = await hass_ws_client(hass)
    [card] = await _subscribe(admin)
    assert (card["preview"], card["preview_control"]) == (True, True), (
        "an app that states nothing keeps both"
    )
    await admin.send_json_auto_id(
        {
            "type": f"{DOMAIN}/overview/command",
            "entry_id": entry.entry_id,
            "channel": "dashboard_or_reload",
        }
    )
    reply = await admin.receive_json()
    assert reply["success"], reply
    commands = [event for event in started.events if event.get("kind") == "command"]
    assert [event["channel"] for event in commands] == ["dashboard"]
    assert not [event for event in started.events if event.get("op") == "action"]


async def test_a_tap_is_refused_once_the_panel_says_it_cannot_take_taps(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
) -> None:
    # A dialog opened earlier still offers taps; the panel's current hello says no.
    started = await _connect_stating(
        hass,
        hass_ws_client,
        hass_client,
        hass_read_only_user,
        hass_read_only_access_token,
        session_panels,
        entry,
        {"view": True, "control": False},
    )
    admin = await hass_ws_client(hass)
    await admin.send_json_auto_id(
        {
            "type": f"{DOMAIN}/overview/screen",
            "entry_id": entry.entry_id,
            "tap": {"x": 10, "y": 10},
        }
    )
    reply = await admin.receive_json()
    assert not reply["success"]
    assert reply["error"]["code"] == "not_supported"
    assert not [event for event in started.events if event.get("op") == "input"]


async def test_a_card_shows_its_models_hero_from_the_image_cms(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    live: SessionPanel,
    hero_index: Any,
) -> None:
    picture = "https://assets.panel-assistant.io/published-images/" + "b" * 64 + ".png"
    hero_index.clear_requests()
    snapshot = {
        "revision": "r",
        "models": [
            {
                "id": "tuya/tpa10",
                "title": "Tuya TPA10",
                "heroImageId": "h",
                "images": [
                    {
                        "id": "h",
                        "alt": "Tuya TPA10",
                        "credit": "",
                        "thumb": picture,
                        "large": picture,
                        "width": 800,
                        "height": 600,
                    }
                ],
            }
        ],
    }
    # The CMS answers only once both Overviews are open.
    answer = asyncio.Event()

    async def held(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        await answer.wait()
        return AiohttpClientMockResponse(method, url, json=snapshot)

    hero_index.get(HERO_INDEX_URL, side_effect=held)
    registry = dr.async_get(hass)
    [device] = dr.async_entries_for_config_entry(registry, entry.entry_id)
    registry.async_update_device(device.id, manufacturer="Tuya", model="TPA10")
    # Two Overviews open before the snapshot arrives share one read, and both follow it.
    first, second = await hass_ws_client(hass), await hass_ws_client(hass)
    cards = [(await _subscribe(admin))[0] for admin in (first, second)]
    assert [card["hero"] for card in cards] == [None, None]
    answer.set()
    for index, admin in enumerate((first, second)):
        while cards[index]["hero"] is None:
            # The snapshot is read in the background; the card follows when it arrives.
            [cards[index]] = (await _event(admin))["panels"]
    assert [card["hero"] for card in cards] == [picture, picture]
    assert hero_index.call_count == 1


async def test_a_failed_picture_read_is_retried_only_while_an_overview_is_open(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    hero_index: Any,
) -> None:
    """No panel is connected, so nothing but the Overview itself asks again."""
    now = [1000.0]
    hero_images(hass)._clock = lambda: now[0]
    passed = 0

    async def wait(seconds: int) -> None:
        nonlocal passed
        passed += seconds
        now[0] += seconds
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=passed + 1))
        await hass.async_block_till_done(wait_background_tasks=True)

    hero_index.clear_requests()
    hero_index.get(HERO_INDEX_URL, status=503)
    admin = await hass_ws_client(hass)
    [card] = await _subscribe(admin)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hero_index.call_count == 1
    await wait(CHECK_S)
    assert hero_index.call_count == 1, "not asked again at once"

    picture = "https://assets.panel-assistant.io/published-images/" + "b" * 64 + ".png"
    image = {
        "id": "h",
        "alt": "Tuya TPA10",
        "credit": "",
        "thumb": picture,
        "large": picture,
        "width": 800,
        "height": 600,
    }
    published = {
        "id": "tuya/tpa10",
        "title": "Tuya TPA10",
        "heroImageId": "h",
        "images": [image],
    }
    registry = dr.async_get(hass)
    [device] = dr.async_entries_for_config_entry(registry, entry.entry_id)
    registry.async_update_device(device.id, manufacturer="Tuya", model="TPA10")
    hero_index.clear_requests()
    hero_index.get(HERO_INDEX_URL, json={"revision": "r", "models": [published]})
    await wait(RETRY_S)
    assert hero_index.call_count == 1
    while card["hero"] is None:
        [card] = (await _event(admin))["panels"]
    assert card["hero"] == picture

    # With the Overview closed, even an overdue read is left alone.
    await admin.send_json_auto_id({"type": "unsubscribe_events", "subscription": 1})
    await hass.async_block_till_done()
    assert (await admin.receive_json())["event"] == {"kind": "ended"}
    assert (await admin.receive_json())["success"]
    hero_images(hass)._next_read = 0.0
    await wait(RETRY_S)
    assert hero_index.call_count == 1


async def test_a_panel_whose_profile_covers_several_models_shows_its_own(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    live: SessionPanel,
    hero_index: Any,
) -> None:
    """The device card names the family; the stated variant picks the picture,
    and its dark-background picture."""

    def picture(n: str) -> str:
        return f"https://assets.panel-assistant.io/published-images/{n * 64}.png"

    def model(
        model_id: str, title: str, n: str, dark: str | None = None
    ) -> dict[str, Any]:
        image = {
            "id": "h",
            "alt": title,
            "credit": "",
            "thumb": picture(n),
            "large": picture(n),
            "width": 800,
            "height": 600,
        }
        published = {
            "id": model_id,
            "title": title,
            "heroImageId": "h",
            "images": [image],
        }
        if dark:
            published["images"].append(image | {"id": "d", "thumb": picture(dark)})
            published["heroDarkImageId"] = "d"
        return published

    hero_index.clear_requests()
    hero_index.get(
        HERO_INDEX_URL,
        json={
            "revision": "r",
            "models": [
                model("sonoff/nspanel-pro-86p", "Sonoff NSPanel Pro 86P", "8"),
                model("sonoff/nspanel-pro-120p", "Sonoff NSPanel Pro 120P", "1", "2"),
            ],
        },
    )
    registry = dr.async_get(hass)
    [device] = dr.async_entries_for_config_entry(registry, entry.entry_id)
    registry.async_update_device(device.id, manufacturer="Sonoff", model="NSPanel Pro")
    coordinator = entry.runtime_data.coordinator
    snapshot = coordinator.data
    assert snapshot.status is not None
    hero_images(hass).refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    # Without a stated variant the family name fits two models: no guess.
    [card] = overview_cards(hass)
    assert card["hero"] is None
    assert card["hero_dark"] is None
    coordinator.data = replace(
        snapshot,
        status=replace(
            snapshot.status,
            panel_assistant_hardware={"model_variant": "NSPanel 120P"},
        ),
    )
    [card] = overview_cards(hass)
    assert card["hero"] == picture("1")
    assert card["hero_dark"] == picture("2")
    # The stated variant is published without a hero: the icon, not the family's.
    hero_index.clear_requests()
    hero_index.get(
        HERO_INDEX_URL,
        json={
            "revision": "r2",
            "models": [
                model("sonoff/nspanel-pro", "Sonoff NSPanel Pro", "8"),
                model("sonoff/nspanel-pro-120p", "Sonoff NSPanel Pro 120P", "1")
                | {"heroImageId": None},
            ],
        },
    )
    holder = hero_images(hass)
    holder._next_read = 0.0
    holder.refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    [card] = overview_cards(hass)
    assert card["hero"] is None


async def test_an_offline_panel_keeps_the_picture_of_the_model_it_stated(
    hass: HomeAssistant, entry: MockConfigEntry, hero_index: Any
) -> None:
    """A Sonoff NSPanel Pro's card names only the family, which three published
    models share. The exact model it stated while it answered still picks its
    picture and square icon after Home Assistant restarts with the panel away."""

    def picture(n: str) -> str:
        return f"https://assets.panel-assistant.io/published-images/{n * 64}.png"

    def model(model_id: str, title: str, n: str, icon: str) -> dict[str, Any]:
        return {
            "id": model_id,
            "title": title,
            "heroImageId": "h",
            "iconImageId": "h",
            "images": [
                {
                    "id": "h",
                    "alt": title,
                    "credit": "",
                    "thumb": picture(n),
                    "large": picture(n),
                    "icon": picture(icon),
                    "width": 800,
                    "height": 600,
                }
            ],
        }

    hero_index.clear_requests()
    hero_index.get(
        HERO_INDEX_URL,
        json={
            "revision": "r",
            "models": [
                model("sonoff/nspanel-pro-86p", "Sonoff NSPanel Pro 86P", "8", "a"),
                model("sonoff/nspanel-pro-120p", "Sonoff NSPanel Pro 120P", "1", "b"),
                model(
                    "sonoff/nspanel-pro-gen2-86", "Sonoff NSPanel Pro Gen2 86", "2", "c"
                ),
            ],
        },
    )
    hero_images(hass).refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    coordinator = entry.runtime_data.coordinator
    snapshot = coordinator.data
    assert snapshot.status is not None
    # The panel answers, naming the family on its card and its exact model.
    coordinator.async_set_updated_data(
        replace(
            snapshot,
            status=replace(
                snapshot.status,
                panel_assistant_device=PanelDevice(
                    name="Hall", manufacturer="Sonoff", model="NSPanel Pro"
                ),
                panel_assistant_hardware={"model_variant": "NSPanel 120P"},
            ),
        )
    )
    await hass.async_block_till_done()
    [card] = overview_cards(hass)
    assert (card["hero"], card["icon"]) == (picture("1"), picture("b"))
    # Home Assistant restarts while the panel is away: nothing it said survives
    # but its device card.
    with (
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
            AsyncMock(side_effect=HaPaneldError("unreachable")),
        ),
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_status",
            AsyncMock(side_effect=HaPaneldError("unreachable")),
        ),
    ):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    [card] = overview_cards(hass)
    assert card["state"] == "offline"
    assert (card["manufacturer"], card["model"]) == ("Sonoff", "NSPanel Pro")
    assert (card["hero"], card["icon"]) == (picture("1"), picture("b"))


async def test_renderer_is_bound_to_the_current_profile(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    admin = await hass_ws_client(hass)

    async def choose(value: str) -> dict[str, Any]:
        await admin.send_json_auto_id(
            {
                "type": f"{DOMAIN}/overview/command",
                "entry_id": entry.entry_id,
                "channel": "renderer",
                "value": value,
            }
        )
        response: dict[str, Any] = await admin.receive_json()
        return response

    with patch(
        "custom_components.panel_assistant.overview._renderer_order",
        return_value=("webview", "gecko"),
    ):
        assert (await choose("gecko"))["result"]["preference"] == "gecko"
    with patch(
        "custom_components.panel_assistant.overview._renderer_order",
        return_value=("webview",),
    ):
        assert (await choose("gecko"))["error"]["code"] == "invalid_renderer"
        assert overview_cards(hass)[0]["renderer"]["preference"] == "gecko"
        assert (await choose("automatic"))["result"] is None
        assert overview_cards(hass)[0]["renderer"] is None


@pytest.mark.parametrize(
    ("preference", "reason", "shown"),
    [
        ("automatic", "insufficient_storage", "insufficient_storage"),
        ("automatic", "unknown_storage", None),
        ("gecko", "unknown_storage", "unknown_storage"),
    ],
)
async def test_the_renderer_menu_never_advises_automatic_when_it_is_chosen(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    live: SessionPanel,
    preference: str,
    reason: str,
    shown: str | None,
) -> None:
    order = ("webview", "gecko")
    set_renderer_preference(hass, entry, preference, order)
    choice = RendererChoice(order, "gecko", (("gecko", reason),), reason)
    overview = "custom_components.panel_assistant.overview"
    with (
        patch(f"{overview}._renderer_order", return_value=order),
        patch(
            f"{overview}.async_get_panel_updates",
            return_value=SimpleNamespace(offered_choice=lambda _entry_id: choice),
        ),
    ):
        menu = overview_cards(hass)[0]["renderer"]
    assert (menu["chosen"], menu["blocked"]) == ("gecko", shown)


async def test_an_offline_card_is_sent_again_at_each_failed_poll(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, entry: MockConfigEntry
) -> None:
    """The page works out "Last seen ... ago" when a list arrives."""
    admin = await hass_ws_client(hass)
    panels = await _subscribe(admin)
    coordinator = entry.runtime_data.coordinator
    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
        AsyncMock(side_effect=CannotConnectError()),
    ):
        await coordinator.async_refresh()
        # Everything going offline changes, until the subscription is quiet.
        with pytest.raises(TimeoutError):
            while True:
                async with asyncio.timeout(2):
                    panels = (await admin.receive_json())["event"]["panels"]
        assert panels[0]["state"] == "offline"
        assert panels[0]["last_seen"] is not None
        await coordinator.async_refresh()
        assert (await _event(admin))["panels"] == panels


async def _listed_panels(client: Any, page: str) -> list[dict[str, Any]]:
    """The panels Panel Assistant sends one of its pages, as the page asks for them."""
    if page == "overview":
        return await _subscribe(client)
    extra = {"action": "list"} if page == "profiles" else {}
    await client.send_json_auto_id({"type": f"{DOMAIN}/{page}", **extra})
    reply = await client.receive_json()
    assert reply["success"], reply
    result = reply["result"]
    panels: list[dict[str, Any]] = (
        result if page == "broadcast/rooms" else result["panels"]
    )
    return panels


@pytest.mark.parametrize("ignored", [False, True], ids=["left-alone", "ignored"])
@pytest.mark.parametrize(
    "page",
    [
        "overview",
        "embed_panels",
        "broadcast/rooms",
        "profiles",
        "fleet_log_policy",
        "panel_backups",
    ],
)
async def test_a_device_ignored_under_discovered_is_not_listed_as_a_panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    adb_open: Any,
    page: str,
    ignored: bool,
) -> None:
    """Ignore says a device is not one of the owner's panels, so no page lists it."""
    assert await async_setup_component(hass, "config", {})
    adb_open.open.add("192.168.1.50")
    await _adb_advertised(hass, "192.168.1.50")
    [(name, card)] = _cards(hass).items()
    admin = await hass_ws_client(hass)
    if ignored:
        # What the Ignore button on the Discovered card sends.
        await admin.send_json_auto_id(
            {
                "type": "config_entries/ignore_flow",
                "flow_id": card["flow_id"],
                "title": name,
            }
        )
        reply = await admin.receive_json()
        assert reply["success"], reply
        await hass.async_block_till_done()
        assert _cards(hass) == {}

    listed = {
        panel.get("entry_id", panel.get("id")): (
            panel.get("title", panel.get("name")),
            panel.get("state"),
        )
        for panel in await _listed_panels(admin, page)
    }
    assert entry.entry_id in listed, "the real panel is still listed"
    del listed[entry.entry_id]
    assert list(listed.values()) == []
