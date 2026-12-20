"""While the destination is Off, an open Logs tab streams each managed panel's lines.

Invariant: while the fleet log destination is Off and at least one administrator
has the Logs tab open, each connected panel that Panel Assistant manages and that
offers ui_subscribe streams its app lines (and system lines where the panel has
them) into the tab; no panel is asked for lines while nobody views, or while a
destination is set.

Panels are fake socket peers answering the real management and ui_update
callers; the tab is the real `panel_assistant/fleet_logs` subscription.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any
from unittest.mock import Mock

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import ui_relay
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.panel_logs import parse_log_line
from custom_components.panel_assistant.shared_settings import SharedSettings
from custom_components.panel_assistant.transport import ws_command_result
from custom_components.panel_assistant.transport_sessions import (
    PanelSession,
    async_get_sessions,
)
from tests.test_transport import WsClientFactory, _hello, _receive, _send
from tests.test_transport import entry as entry


def app_line(message: str, level: str = "I", tag: str = "Transport") -> str:
    return f"11-26 10:00:00.123  1234  5678 {level} {tag}: {message}"


class FakePanel:
    """A panel session whose management requests are answered like the app does."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        *,
        token: str = "session",
        capabilities: frozenset[str] = frozenset({"management", "ui_subscribe"}),
        system: str = "applied",
        backlog: dict[str, list[str]] | None = None,
    ) -> None:
        self.hass = hass
        self.system = system
        self.backlog = backlog or {"app": [app_line("backlog")], "system": []}
        self.requests: list[dict[str, Any]] = []
        self.subscriptions: dict[Any, Any] = {}
        self.send_result = Mock()
        self.send_error = Mock()
        entry = hass.config_entries.async_get_entry(entry_id)
        assert entry is not None and entry.unique_id is not None
        self.session = PanelSession(
            entry_id,
            # An admitted session carries its entry's saved identity; lines from
            # any other installation are not kept.
            entry.unique_id,
            token,
            self,
            1,
            "owner",
            "1.0.0",
            1234,
            "c" * 64,
            capabilities,
            {},
            datetime.now(UTC),
        )
        async_get_sessions(hass).open(self.session)

    def send_message(self, message: dict[str, Any]) -> None:
        event = message["event"]
        if event.get("kind") == "manage":
            self.requests.append(event)
            self.hass.loop.call_soon(self.answer, event)

    def ops(self) -> list[tuple[str, str]]:
        """Each request as (op, source or subscription's source)."""
        sources = {
            r["command_id"]: r["args"]["source"]
            for r in self.requests
            if r["op"] == "subscribe"
        }
        return [
            (r["op"], r["args"].get("source") or sources[r["args"]["subscription"]])
            for r in self.requests
        ]

    def open(self) -> dict[str, str]:
        """Subscribed sources not yet unsubscribed, by source."""
        live = {
            r["command_id"]: r["args"]["source"]
            for r in self.requests
            if r["op"] == "subscribe"
        }
        for r in self.requests:
            if r["op"] == "unsubscribe":
                live.pop(r["args"]["subscription"], None)
        return {source: command for command, source in live.items()}

    def push(self, source: str, value: list[str] | None) -> None:
        ui_relay.ws_ui_update(
            self.hass,
            self,
            {
                "id": 201,
                "session": self.session.token,
                "subscription": self.open()[source],
                "observations": [
                    {"channel": "logs", "state": "known", "value": value}
                    if value is not None
                    else {"channel": "logs", "state": "unavailable", "value": None}
                ],
            },
        )

    def answer(self, event: dict[str, Any]) -> None:
        subscribe = event["op"] == "subscribe"
        source = event["args"].get("source")
        refused = subscribe and source == "system" and self.system == "refused"
        ws_command_result(
            self.hass,
            self,
            {
                "id": 202,
                "session": self.session.token,
                "command_id": event["command_id"],
                "outcome": "refused" if refused else "applied",
                "code": "not_commandable" if refused else None,
                "result": {"subscription": event["command_id"]} if subscribe else {},
            },
        )
        if subscribe and not refused:
            # The app's first update is the source's backlog, or unavailable.
            unavailable = source == "system" and self.system == "unavailable"
            self.hass.loop.call_soon(
                self.push, source, None if unavailable else self.backlog[source]
            )


@pytest.fixture
async def entries(hass: HomeAssistant) -> list[MockConfigEntry]:
    assert await async_setup_component(hass, DOMAIN, {})
    result = []
    for title, did in (("Kitchen", "a" * 64), ("Office", "b" * 64)):
        entry = MockConfigEntry(
            domain=DOMAIN,
            title=title,
            data={CONF_ADDRESS: f"{title}.local"},
            unique_id=did,
        )
        entry.add_to_hass(hass)
        result.append(entry)
    return result


async def _view(admin: Any) -> tuple[int, list[dict[str, Any]]]:
    await admin.send_json_auto_id({"type": "panel_assistant/fleet_logs"})
    result = await _receive(admin)
    assert result["success"], result
    backlog = await _receive(admin)
    return result["id"], backlog["event"]["records"]


async def _close(admin: Any, sub_id: int) -> None:
    await admin.send_json_auto_id(
        {"type": "unsubscribe_events", "subscription": sub_id}
    )
    while (result := await _receive(admin)).get("type") != "result":
        pass  # Records already on their way to this tab.
    assert result["success"], result


async def _set_destination(admin: Any, destination: str) -> None:
    result = await _send(
        admin,
        {
            "type": "panel_assistant/fleet_log_policy/set",
            "destination": destination,
            "app_level": 5,
            "system_level": 0,
        },
    )
    assert result["success"], result


async def test_first_viewer_streams_app_and_system_lines_at_every_level(
    hass: HomeAssistant,
    entries: list[MockConfigEntry],
    hass_ws_client: WsClientFactory,
) -> None:
    panel = FakePanel(
        hass,
        entries[0].entry_id,
        backlog={
            "app": [app_line("verbose", "V"), "--------- beginning of main"],
            "system": [
                "[ 1764151200.250  99:  100 W/ActivityManager ]\nslow start\nsecond"
            ],
        },
    )
    await hass.async_block_till_done()
    assert panel.requests == [], "nobody views: nothing is asked"

    admin = await hass_ws_client(hass)
    sub_id, first = await _view(admin)
    assert first == []
    await hass.async_block_till_done()
    assert sorted(panel.open()) == ["app", "system"]
    subscribes = [r for r in panel.requests if r["op"] == "subscribe"]
    assert {r["args"]["family"] for r in subscribes} == {"logs"}
    # One owner per source: the app keeps one logs subscription per owner.
    assert len({r["origin"]["connection"] for r in subscribes}) == 2
    received = [await _receive(admin) for _ in range(2)]
    records = [r for message in received for r in message["event"]["records"]]
    assert {(r["source"], r["priority"], r["tag"], r["message"]) for r in records} == {
        ("app", 2, "Transport", "verbose"),
        ("system", 5, "ActivityManager", "slow start\nsecond"),
    }
    system = next(r for r in records if r["source"] == "system")
    assert system["timestamp"] == "2025-11-26T10:00:00.250+00:00"
    assert system["pid"] == 99 and system["panel"] == "Kitchen"

    panel.push("app", [app_line("live", "E")])
    live = await _receive(admin)
    assert live["id"] == sub_id
    assert [r["message"] for r in live["event"]["records"]] == ["live"]


async def test_second_viewer_shares_and_last_viewer_closes(
    hass: HomeAssistant,
    entries: list[MockConfigEntry],
    hass_ws_client: WsClientFactory,
) -> None:
    panel = FakePanel(hass, entries[0].entry_id)
    first, second = await hass_ws_client(hass), await hass_ws_client(hass)
    one, _ = await _view(first)
    await hass.async_block_till_done()
    two, again = await _view(second)
    await hass.async_block_till_done()
    assert [m for _, m in panel.ops()].count("app") == 1, "a second viewer reuses"
    assert [r["message"] for r in again] == ["backlog"]

    await _close(first, one)
    await hass.async_block_till_done()
    assert sorted(panel.open()) == ["app", "system"], "one viewer remains"
    await _close(second, two)
    await hass.async_block_till_done()
    assert panel.open() == {}, "the last viewer leaving closes every subscription"
    assert ("unsubscribe", "app") in panel.ops()

    # A later viewing gets the backlog again, but no line twice.
    panel.backlog["app"] = [app_line("backlog"), app_line("after", "W", "Later")]
    third = await hass_ws_client(hass)
    _, kept = await _view(third)
    await hass.async_block_till_done()
    assert sorted(panel.open()) == ["app", "system"]
    message = await _receive(third)
    assert [r["message"] for r in kept] == ["backlog"]
    assert [r["message"] for r in message["event"]["records"]] == ["after"]


async def test_a_view_closed_before_its_follow_starts_asks_the_panel_nothing(
    hass: HomeAssistant,
    entries: list[MockConfigEntry],
    hass_ws_client: WsClientFactory,
) -> None:
    panel = FakePanel(hass, entries[0].entry_id)
    admin = await hass_ws_client(hass)
    # One WebSocket array: Core opens and closes the view before the loop runs
    # the deferred follow.
    await admin.send_json(
        [
            {"id": 1, "type": "panel_assistant/fleet_logs"},
            {"id": 2, "type": "unsubscribe_events", "subscription": 1},
        ]
    )
    while (message := await _receive(admin)).get("id") != 2:
        pass
    assert message["success"], message
    await hass.async_block_till_done()
    assert panel.ops() == [], "a stopped follow never subscribes"
    assert panel.open() == {}


async def test_a_destination_set_before_the_follow_starts_asks_the_panel_nothing(
    hass: HomeAssistant,
    entries: list[MockConfigEntry],
    hass_ws_client: WsClientFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    panel = FakePanel(hass, entries[0].entry_id)
    admin = await hass_ws_client(hass)
    # The new policy is live while its save is still being written.
    written = asyncio.Event()
    save = SharedSettings._async_save

    async def slow_save(self: SharedSettings) -> None:
        await written.wait()
        await save(self)

    monkeypatch.setattr(SharedSettings, "_async_save", slow_save)
    await admin.send_json(
        [
            {"id": 1, "type": "panel_assistant/fleet_logs"},
            {
                "id": 2,
                "type": "panel_assistant/fleet_log_policy/set",
                "destination": "home_assistant",
                "app_level": 5,
                "system_level": 0,
            },
        ]
    )
    for _ in range(20):
        await asyncio.sleep(0)
    assert panel.ops() == [], "a destination already set means nothing is asked"
    written.set()
    while (message := await _receive(admin)).get("id") != 2 or message.get(
        "type"
    ) != "result":
        pass
    assert message["success"], message
    await hass.async_block_till_done()
    assert panel.ops() == []
    assert panel.open() == {}


async def test_panel_connecting_while_viewed_is_followed_and_session_end_releases(
    hass: HomeAssistant,
    entries: list[MockConfigEntry],
    hass_ws_client: WsClientFactory,
) -> None:
    admin = await hass_ws_client(hass)
    await _view(admin)
    unmanaged = FakePanel(
        hass, entries[1].entry_id, capabilities=frozenset({"management"})
    )
    panel = FakePanel(hass, entries[0].entry_id)
    await hass.async_block_till_done()
    assert sorted(panel.open()) == ["app", "system"]
    assert unmanaged.requests == [], "no ui_subscribe: never asked"

    async_get_sessions(hass).close(panel.session, "test disconnect")
    await hass.async_block_till_done()
    assert not panel.session.ui_relays
    assert all(op == "subscribe" for op, _ in panel.ops()), (
        "a dead session is not sent to"
    )

    again = FakePanel(hass, entries[0].entry_id, token="reconnected")
    await hass.async_block_till_done()
    assert sorted(again.open()) == ["app", "system"], "the reconnect is followed"


async def test_destination_set_while_viewed_closes_and_clearing_reopens(
    hass: HomeAssistant,
    entries: list[MockConfigEntry],
    hass_ws_client: WsClientFactory,
) -> None:
    panel = FakePanel(hass, entries[0].entry_id)
    admin = await hass_ws_client(hass)
    await _view(admin)
    await hass.async_block_till_done()
    assert sorted(panel.open()) == ["app", "system"]

    settings = await hass_ws_client(hass)
    await _set_destination(settings, "home_assistant")
    await hass.async_block_till_done()
    assert panel.open() == {}, "a destination sends through report_log instead"

    # Session connecting while a destination is set and viewed: not asked.
    other = FakePanel(hass, entries[1].entry_id, token="other")
    await hass.async_block_till_done()
    assert other.requests == []

    await _set_destination(settings, "none")
    await hass.async_block_till_done()
    assert sorted(panel.open()) == ["app", "system"]
    assert sorted(other.open()) == ["app", "system"]


@pytest.mark.parametrize("system", ["refused", "unavailable"])
async def test_panel_without_a_system_log_still_streams_app_lines(
    hass: HomeAssistant,
    entries: list[MockConfigEntry],
    hass_ws_client: WsClientFactory,
    system: str,
) -> None:
    panel = FakePanel(hass, entries[0].entry_id, system=system)
    admin = await hass_ws_client(hass)
    await _view(admin)
    await hass.async_block_till_done()
    assert list(panel.open()) == ["app"]
    assert [s for op, s in panel.ops() if op == "subscribe"].count("system") == 1
    backlog = await _receive(admin)
    assert [r["message"] for r in backlog["event"]["records"]] == ["backlog"]

    # A panel joining later does not ask the refusing one again.
    FakePanel(hass, entries[1].entry_id, token="other")
    await hass.async_block_till_done()
    assert [s for op, s in panel.ops() if op == "subscribe"].count("system") == 1


def test_parser_reads_threadtime_and_long_and_skips_fragments() -> None:
    zone = dt_util.get_time_zone("Europe/London")
    assert zone is not None
    new_year = datetime(2027, 1, 1, 0, 0, 5, tzinfo=zone)
    late = parse_log_line(
        "12-31 23:59:59.900  10  11 D webview/console: hi: there", "app", new_year, zone
    )
    assert late == {
        "timestamp": "2026-12-31T23:59:59.900+00:00",
        "source": "app",
        "priority": 3,
        "tag": "webview/console",
        "pid": 10,
        "message": "hi: there",
    }
    long = parse_log_line(
        "[ 1764151200.000123456  7:  8 F/Init ]\nboom", "system", new_year, zone
    )
    assert long is not None and long["priority"] == 7 and long["message"] == "boom"
    for fragment in ("--------- beginning of crash", "\tat Foo.bar", 5, None):
        assert parse_log_line(fragment, "app", new_year, zone) is None


async def test_real_hello_is_answered_before_the_logs_subscribe(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A session opens before its hello result is sent; the ask comes after it."""
    admin = await hass_ws_client(hass)
    await _view(admin)
    panel = await hass_ws_client(hass, hass_read_only_access_token)
    hello = await _send(
        panel, _hello(capabilities=["state", "management", "ui_subscribe"])
    )
    assert hello["type"] == "result" and hello["success"], hello
    asked = await _receive(panel)
    assert asked["id"] == hello["id"]
    assert asked["event"]["kind"] == "manage"
    assert asked["event"]["op"] == "subscribe"
    assert asked["event"]["args"]["family"] == "logs"
