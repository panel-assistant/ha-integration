"""The fleet gesture map: its Store, its delivery, the sidebar commands and the
Home Assistant actions a panel's gesture runs.

Driven through the real callers: the administrator's WebSocket commands, panel
hellos and ``report_event`` on the Home Assistant WebSocket, and the Store.
"""

import asyncio
import json
from datetime import timedelta
from typing import Any

import pytest
from homeassistant.auth.const import GROUP_ID_USER
from homeassistant.config_entries import SOURCE_IGNORE, ConfigEntryDisabler
from homeassistant.const import EVENT_CALL_SERVICE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockUser,
    async_capture_events,
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.gestures import DEFAULTS, TRIGGERS
from custom_components.panel_assistant.panel_names import panel_display_name
from custom_components.panel_assistant.runtime import async_get_shared_settings
from custom_components.panel_assistant.shared_settings import STORAGE_KEY
from custom_components.panel_assistant.transport_sessions import (
    SIGNAL_SIDEBAR,
)
from tests.test_shared_settings import POLICY, seed_log_policy
from tests.test_transport import (
    BUTTON_EVENT,
    DID,
    OTHER_DID,
    WsClientFactory,
    _hello,
    _send,
)
from tests.test_transport import entry as entry
from tests.test_voice_stream import _second_entry

GET = f"{DOMAIN}/gestures"
SET = f"{DOMAIN}/gestures/set"
RESET = f"{DOMAIN}/gestures/reset"
APPLY = "shared_settings.apply"
GESTURE_EVENT = {
    "channel": "gesture",
    "platform": "event",
    "translation_key": "gesture",
    "unique_suffix": "gesture",
    "options": list(TRIGGERS),
}
SEEN = "gesture_seen"
EVIL = "<b>Goodnight</b> & bye"


def _fired(name: str) -> dict[str, Any]:
    return {
        "event": SEEN,
        "event_data": {
            "ran": name,
            "panel": "{{ panel }}",
            "device_id": "{{ device_id }}",
            "area_id": "{{ area_id }}",
            "gesture": "{{ gesture }}",
        },
    }


class Panel:
    """A panel holding its session: it answers applies, settings reads and writes.

    ``overrides`` is its ``gesture_overrides`` value, or None for an app that
    predates the key.
    """

    def __init__(self, ws: Any, token: str, overrides: dict[str, str] | None) -> None:
        self.actions: list[str] | None = None
        self.values_outcome = "applied"
        self.apply_outcome = "applied"
        # Gestures sent straight after the next apply's answer, unawaited.
        self.after_apply: list[tuple[str, str]] = []
        self.ws = ws
        self.token = token
        self.overrides = overrides
        self.events: list[dict[str, Any]] = []
        self.results: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.event_id = 0
        self.task = asyncio.get_running_loop().create_task(self._run())

    def ops(self, op: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e.get("op") == op]

    @property
    def closed(self) -> list[str]:
        return [e["reason"] for e in self.events if e.get("kind") == "session_closed"]

    async def _run(self) -> None:
        while True:
            message = await self.ws.receive_json()
            if message.get("type") == "result":
                self.results.put_nowait(message)
                continue
            if message.get("type") != "event":
                continue
            event = message["event"]
            self.events.append(event)
            op = event.get("op")
            if op == APPLY and self.apply_outcome != "applied":
                await self.ws.send_json_auto_id(
                    {
                        "type": "panel_assistant/command_result",
                        "session": self.token,
                        "command_id": event["command_id"],
                        "outcome": self.apply_outcome,
                        "code": "failed",
                    }
                )
                continue
            if op == APPLY:
                result: Any = {k: event["args"][k] for k in ("id", "revision")}
            elif op == "config.values" and self.values_outcome != "applied":
                await self.ws.send_json_auto_id(
                    {
                        "type": "panel_assistant/command_result",
                        "session": self.token,
                        "command_id": event["command_id"],
                        "outcome": self.values_outcome,
                        "code": "failed",
                    }
                )
                continue
            elif op == "config.values":
                settings: dict[str, Any] = {"home_dashboard": "lovelace"}
                if self.overrides is not None:
                    settings["gesture_overrides"] = json.dumps(self.overrides)
                result = {"settings": settings}
                if self.actions is not None:
                    result["gesture_actions"] = self.actions
            elif op == "settings" and self.overrides is not None:
                written = event["settings"]
                if "gesture_override_clear" in written:
                    # As the app does: the named trigger leaves the current choices.
                    self.overrides.pop(written["gesture_override_clear"], None)
                else:
                    self.overrides = json.loads(written["gesture_overrides"])
                result = {"ok": True, "status": "saved"}
            else:
                continue
            await self.ws.send_json_auto_id(
                {
                    "type": "panel_assistant/command_result",
                    "session": self.token,
                    "command_id": event["command_id"],
                    "outcome": "applied",
                    "result": result,
                }
            )
            if op == APPLY:
                for trigger, action in self.after_apply:
                    self.event_id += 1
                    await self.ws.send_json_auto_id(
                        {
                            "type": "panel_assistant/report_event",
                            "session": self.token,
                            "channel": "gesture",
                            "event_id": self.event_id,
                            "event_type": trigger,
                            "action": action,
                        }
                    )
                self.after_apply = []

    async def request(self, message: dict[str, Any]) -> dict[str, Any]:
        await self.ws.send_json_auto_id(message)
        async with asyncio.timeout(5):
            return await self.results.get()

    async def gesture(self, trigger: str, action: str | None = None) -> None:
        self.event_id += 1
        message: dict[str, Any] = {
            "type": "panel_assistant/report_event",
            "session": self.token,
            "channel": "gesture",
            "event_id": self.event_id,
            "event_type": trigger,
        }
        if action is not None:
            message["action"] = action
        reply = await self.request(message)
        assert reply["success"], reply

    def stop(self) -> None:
        self.task.cancel()


async def _settle(hass: HomeAssistant) -> None:
    for _ in range(5):
        await hass.async_block_till_done(wait_background_tasks=True)
        await asyncio.sleep(0.05)


async def _connect(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    token: str,
    *,
    did: str = DID,
    gesture_channel: bool = True,
    overrides: dict[str, str] | None = None,
    offer: dict[str, Any] | None = None,
    capabilities: tuple[str, ...] = ("state", "events", "management"),
) -> Panel:
    client = await hass_ws_client(hass, token)
    changes: dict[str, Any] = {
        "did": did,
        "capabilities": list(capabilities),
        "channels": [BUTTON_EVENT, GESTURE_EVENT]
        if gesture_channel
        else [BUTTON_EVENT],
    }
    if offer is not None:
        changes["shared_settings"] = offer
    reply = await _send(client, _hello(**changes))
    assert reply["success"], reply
    panel = Panel(client, reply["result"]["session"], overrides)
    for sync in ("full_begin", "full_end"):
        synced = await panel.request(
            {
                "type": "panel_assistant/report_state",
                "session": panel.token,
                "sync": sync,
                "observations": [],
            }
        )
        assert synced["success"], synced
    await _settle(hass)
    return panel


async def _admin(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, message: dict[str, Any]
) -> dict[str, Any]:
    admin = await hass_ws_client(hass)
    reply = await _send(admin, message)
    await _settle(hass)
    return reply


async def _bind(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, trigger: str, action: str
) -> dict[str, Any]:
    reply = await _admin(
        hass, hass_ws_client, {"type": SET, "trigger": trigger, "action": action}
    )
    assert reply["success"], reply
    result: dict[str, Any] = reply["result"]
    return result


async def _scripts(hass: HomeAssistant) -> None:
    assert await async_setup_component(
        hass,
        "script",
        {
            "script": {
                "goodnight": {"alias": EVIL, "sequence": [_fired("goodnight")]},
                "bedtime": {"alias": "Bedtime", "sequence": [_fired("bedtime")]},
            }
        },
    )
    await hass.async_block_till_done()


def _place(hass: HomeAssistant, entry: MockConfigEntry, area: str | None) -> str | None:
    """Put the panel's device in an area, or in none; return the area id."""
    devices = dr.async_get(hass)
    device = devices.async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    assert device is not None
    area_id = ar.async_get(hass).async_get_or_create(area).id if area else None
    devices.async_update_device(device.id, area_id=area_id)
    return area_id


def test_the_defaults_are_todays_behaviour() -> None:
    """Pull from the top reloads; nothing else acts, a wave included."""
    assert TRIGGERS[0] == "edge_top" and TRIGGERS[-1] == "wave" and len(TRIGGERS) == 13
    assert {t: a for t, a in DEFAULTS.items() if a != "none"} == {
        "edge_top": "reload",
    }


@pytest.mark.parametrize(
    ("trigger", "action"),
    [
        ("edge_bottom", "reload"),
        ("two_down", "fly"),
        ("two_down", "now_playing"),
        ("two_down", "script:light.kitchen"),
        ("two_down", "script:"),
        ("two_down", "camera:script.goodnight"),
        ("two_down", "automation:automation"),
        ("two_down", "dashboard:"),
        ("two_down", "dashboard:Has Spaces"),
        ("two_down", "area:lights_dim"),
        ("two_down", 7),
    ],
)
async def test_an_unknown_trigger_or_action_is_refused(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    trigger: str,
    action: Any,
) -> None:
    shared = async_get_shared_settings(hass)
    revision, before = shared.revision, shared.gestures
    reply = await _admin(
        hass, hass_ws_client, {"type": SET, "trigger": trigger, "action": action}
    )
    assert reply["error"]["code"] == "invalid_format", reply
    assert (shared.revision, shared.gestures) == (revision, before)


async def test_a_binding_is_saved_and_delivered_without_a_reconnect(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    hass_storage: dict[str, Any],
) -> None:
    await _second_entry(hass, hass_read_only_user.id)
    # One panel takes shared settings; the other is an older app that holds
    # logs and makes no offer, which a log policy change would reconnect.
    taking = await _connect(hass, hass_ws_client, hass_read_only_access_token, offer={})
    older = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        did=OTHER_DID,
        capabilities=("state", "events", "management", "logs"),
    )
    topics: list[str | None] = []
    async_dispatcher_connect(
        hass, SIGNAL_SIDEBAR, lambda _e, topic: topics.append(topic)
    )
    shared = async_get_shared_settings(hass)
    revision = shared.revision

    view = await _bind(hass, hass_ws_client, "two_down", "script:script.goodnight")

    assert view["bindings"] == {**DEFAULTS, "two_down": "script:script.goodnight"}
    assert shared.revision == revision + 1
    saved = hass_storage[STORAGE_KEY]["data"]
    assert saved["revision"] == revision + 1
    assert saved["settings"]["gestures"] == {"bindings": view["bindings"]}
    sent = taking.ops(APPLY)[-1]["args"]
    assert sent["revision"] == revision + 1
    assert sent["settings"]["gestures"] == {"bindings": view["bindings"]}
    assert "gestures" in topics
    # Neither panel is sent away: a gesture change needs no new hello.
    assert taking.closed == [] and older.closed == []
    assert older.ops(APPLY) == []

    # The same binding again is no change: no revision, nothing sent.
    applies = len(taking.ops(APPLY))
    await _bind(hass, hass_ws_client, "two_down", "script:script.goodnight")
    assert shared.revision == revision + 1
    assert len(taking.ops(APPLY)) == applies
    taking.stop()
    older.stop()


async def test_nothing_is_saved_apart_from_leaving_the_gesture_to_the_dashboard(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_storage: dict[str, Any],
) -> None:
    # Nothing (ignore) is caught and ignored on the panel; none leaves the touch to
    # the dashboard. Both are actions of their own, kept apart in the saved map.
    view = await _bind(hass, hass_ws_client, "two_down", "ignore")
    view = await _bind(hass, hass_ws_client, "edge_top", "none")
    assert view["bindings"] == {**DEFAULTS, "two_down": "ignore", "edge_top": "none"}
    saved = hass_storage[STORAGE_KEY]["data"]["settings"]["gestures"]["bindings"]
    assert (saved["two_down"], saved["edge_top"]) == ("ignore", "none")


@pytest.fixture
def saved_before_gestures(hass_storage: dict[str, Any]) -> None:
    """A Store saved before the gesture map existed."""
    seed_log_policy(hass_storage, POLICY)


async def test_a_store_without_gestures_holds_the_defaults(
    hass: HomeAssistant,
    saved_before_gestures: None,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
) -> None:
    shared = async_get_shared_settings(hass)
    assert shared.logs == POLICY
    assert shared.revision == 1
    view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]
    assert view["bindings"] == dict(DEFAULTS)
    assert view["triggers"] == list(TRIGGERS)


@pytest.fixture
def saved_with_a_bad_binding(hass_storage: dict[str, Any]) -> None:
    """A Store whose map has one unusable entry and one a later version added."""
    seed_log_policy(hass_storage, POLICY)
    hass_storage[STORAGE_KEY]["data"]["settings"]["gestures"] = {
        "bindings": {"two_up": "fly", "two_down": "event", "three_up": "reload"}
    }


async def test_a_bad_saved_binding_costs_only_that_trigger(
    hass: HomeAssistant, saved_with_a_bad_binding: None, entry: MockConfigEntry
) -> None:
    shared = async_get_shared_settings(hass)
    assert shared.logs == POLICY
    assert shared.gestures == {"bindings": {**DEFAULTS, "two_down": "event"}}


@pytest.fixture
async def gesture_panel_credentials(
    hass: HomeAssistant, hass_read_only_user: MockUser, hass_read_only_access_token: str
) -> tuple[str, str]:
    """Give the entry's panel account standard non-admin entity control."""
    await hass.auth.async_update_user(hass_read_only_user, group_ids=[GROUP_ID_USER])
    return hass_read_only_access_token, hass_read_only_user.id


async def test_a_gesture_runs_the_bound_script_with_the_panels_variables(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    gesture_panel_credentials: tuple[str, str],
) -> None:
    panel_token, user_id = gesture_panel_credentials
    await _scripts(hass)
    area_id = _place(hass, entry, "Office")
    seen = async_capture_events(hass, SEEN)
    service_calls = async_capture_events(hass, EVENT_CALL_SERVICE)
    panel = await _connect(hass, hass_ws_client, panel_token, offer={}, overrides={})
    await _bind(hass, hass_ws_client, "two_down", "script:script.goodnight")

    await panel.gesture("two_down", "script:script.goodnight")
    await _settle(hass)

    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    assert device is not None
    assert [e.data for e in seen] == [
        {
            "ran": "goodnight",
            "panel": panel_display_name(hass, entry),
            "device_id": device.id,
            "area_id": area_id,
            "gesture": "two_down",
        }
    ]
    assert [
        event.context.user_id
        for event in service_calls
        if event.data["domain"] == "script" and event.data["service"] == "turn_on"
    ] == [user_id]
    # The event entity fires too, with the trigger id as its event type.
    gesture = er.async_get(hass).async_get_entity_id("event", DOMAIN, f"{DID}_gesture")
    assert gesture is not None
    state = hass.states.get(gesture)
    assert state is not None
    assert state.attributes["event_type"] == "two_down"
    assert state.attributes["event_types"] == list(TRIGGERS)

    # A trigger bound to a panel-side action runs nothing here, not even in
    # the panel's area.
    lights = [
        async_mock_service(hass, "light", name) for name in ("turn_on", "turn_off")
    ]
    await panel.gesture("edge_top", "reload")
    await _settle(hass)
    assert len(seen) == 1
    assert lights == [[], []]
    panel.stop()


async def test_the_action_the_panel_reports_runs_when_set_for_it(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    gesture_panel_credentials: tuple[str, str],
) -> None:
    panel_token, user_id = gesture_panel_credentials
    await _scripts(hass)
    fired = async_capture_events(hass, f"{DOMAIN}_gesture")
    seen = async_capture_events(hass, SEEN)
    panel = await _connect(
        hass,
        hass_ws_client,
        panel_token,
        offer={},
        overrides={"hold_top_left": "script:script.bedtime"},
    )
    await _bind(hass, hass_ws_client, "two_down", "script:script.bedtime")
    await _bind(hass, hass_ws_client, "two_down", "script:script.goodnight")
    await _bind(hass, hass_ws_client, "two_up", "event")

    # The panel names the action it resolved; Panel Assistant runs it when
    # Home Assistant set it for that trigger on that panel: the fleet map now,
    # the map it replaced (a gesture taken just before the change), or the
    # panel's own choice.
    await panel.gesture("two_down", "script:script.bedtime")
    await panel.gesture("two_down", "script:script.goodnight")
    await panel.gesture("two_up", "event")
    await panel.gesture("hold_top_left", "script:script.bedtime")
    # An action never set for that trigger on this panel runs nothing, nor
    # does a report naming no action, a panel-side action or a malformed one:
    # Panel Assistant never resolves a gesture itself.
    await panel.gesture("hold_top_right", "script:script.goodnight")
    await panel.gesture("two_up", "script:script.bedtime")
    await panel.gesture("two_down")
    await panel.gesture("two_down", "launcher")
    await panel.gesture("two_down", "script:light.kitchen")
    await _settle(hass)

    assert sorted((e.data["ran"], e.data["gesture"]) for e in seen) == [
        ("bedtime", "hold_top_left"),
        ("bedtime", "two_down"),
        ("goodnight", "two_down"),
    ]
    assert [e.data for e in fired] == [
        {
            "panel": panel_display_name(hass, entry),
            "device_id": seen[0].data["device_id"],
            "area_id": None,
            "gesture": "two_up",
        }
    ]
    assert [event.context.user_id for event in fired] == [user_id]
    panel.stop()


async def test_a_panel_holding_an_older_map_still_runs_its_gestures(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    gesture_panel_credentials: tuple[str, str],
    hass_storage: dict[str, Any],
) -> None:
    panel_token, _ = gesture_panel_credentials
    await _scripts(hass)
    fired = async_capture_events(hass, f"{DOMAIN}_gesture")
    seen = async_capture_events(hass, SEEN)
    panel = await _connect(hass, hass_ws_client, panel_token, offer={})
    await _bind(hass, hass_ws_client, "two_down", "event")
    # The panel took that map, then refuses the next two; it still holds it.
    panel.apply_outcome = "failed"
    await _bind(hass, hass_ws_client, "two_down", "script:script.goodnight")
    await _bind(hass, hass_ws_client, "two_down", "script:script.bedtime")

    for _ in range(3):
        await panel.gesture("two_down", "event")
    # The maps it refused never ran here, whatever it reports.
    await panel.gesture("two_down", "script:script.goodnight")
    await panel.gesture("two_down", "script:script.bedtime")
    await _settle(hass)

    assert [e.data["gesture"] for e in fired] == ["two_down"] * 3
    assert seen == []
    # Panel Assistant keeps, per panel, what that panel took, so a restart
    # does not refuse it; this is never sent to panels.
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=5))
    await hass.async_block_till_done()
    saved = hass_storage[STORAGE_KEY]["data"]
    assert saved["gesture_grants"] == {entry.entry_id: {"two_down": ["event"]}}
    assert "gesture_grants" not in saved["settings"]
    panel.stop()


async def test_the_first_gesture_after_a_map_is_taken_runs(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    fired = async_capture_events(hass, f"{DOMAIN}_gesture")
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, offer={})
    # The panel reports a gesture under the new map right after answering it.
    panel.after_apply = [("two_down", "event")]
    await _bind(hass, hass_ws_client, "two_down", "event")
    await _settle(hass)

    assert [e.data["gesture"] for e in fired] == ["two_down"]
    panel.stop()


@pytest.fixture
def saved_with_grants(hass_storage: dict[str, Any]) -> None:
    """A Store whose map binds the event, and that once bound a script and junk."""
    seed_log_policy(hass_storage, POLICY)
    data = hass_storage[STORAGE_KEY]["data"]
    data["settings"]["gestures"] = {"bindings": {"two_down": "event"}}
    data["gesture_grants"] = {
        "saved-panel": {
            "two_down": ["script:script.goodnight", "fly", "reload"],
            "three_up": ["event"],
            "two_up": "event",
        },
        "broken": ["event"],
    }


async def test_saved_grants_are_read_back(
    hass: HomeAssistant, saved_with_grants: None, entry: MockConfigEntry
) -> None:
    shared = async_get_shared_settings(hass)
    assert shared.granted("saved-panel", "two_down", "script:script.goodnight")
    assert not shared.granted("saved-panel", "two_down", "fly")
    assert not shared.granted("saved-panel", "two_down", "reload")
    assert not shared.granted("saved-panel", "two_up", "event")
    # The fleet map binds the event, but no panel acknowledged it.
    assert not shared.granted("saved-panel", "two_down", "event")
    assert not shared.granted("other-panel", "two_down", "script:script.goodnight")


async def test_an_automation_is_triggered_with_the_panels_variables(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    gesture_panel_credentials: tuple[str, str],
) -> None:
    panel_token, user_id = gesture_panel_credentials
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "id": "morning",
                "alias": "Morning routine",
                "triggers": [{"trigger": "event", "event_type": "never_fired"}],
                "actions": [_fired("morning")],
            }
        },
    )
    seen = async_capture_events(hass, SEEN)
    service_calls = async_capture_events(hass, EVENT_CALL_SERVICE)
    panel = await _connect(hass, hass_ws_client, panel_token, offer={})
    view = await _bind(
        hass, hass_ws_client, "hold_top_right", "automation:automation.morning_routine"
    )
    automations = next(g for g in view["menu"] if g["group"] == "automations")
    assert automations["options"] == [
        {
            "action": "automation:automation.morning_routine",
            "name": "Morning routine",
            "ha": True,
        }
    ]

    await panel.gesture("hold_top_right", "automation:automation.morning_routine")
    await _settle(hass)

    assert [(e.data["ran"], e.data["gesture"]) for e in seen] == [
        ("morning", "hold_top_right")
    ]
    assert [
        event.context.user_id
        for event in service_calls
        if event.data["domain"] == "automation" and event.data["service"] == "trigger"
    ] == [user_id]
    panel.stop()


@pytest.mark.parametrize(("area", "service"), [("Kitchen", "turn_off"), (None, None)])
async def test_area_lights_act_on_the_panels_own_area(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    gesture_panel_credentials: tuple[str, str],
    area: str | None,
    service: str | None,
) -> None:
    panel_token, user_id = gesture_panel_credentials
    calls = {
        name: async_mock_service(hass, "light", name)
        for name in ("turn_off", "turn_on")
    }
    area_id = _place(hass, entry, area)
    panel = await _connect(hass, hass_ws_client, panel_token, offer={})
    await _bind(hass, hass_ws_client, "hold_bottom_left", "area:lights_off")
    await _bind(hass, hass_ws_client, "hold_bottom_right", "area:lights_on")

    await panel.gesture("hold_bottom_left", "area:lights_off")
    await _settle(hass)

    made = {name: [c.data for c in found] for name, found in calls.items()}
    if service is None:
        # A panel with no area turns no lights on or off anywhere.
        assert made == {"turn_off": [], "turn_on": []}
    else:
        assert made == {"turn_off": [{"area_id": area_id}], "turn_on": []}
        assert [call.context.user_id for call in calls[service]] == [user_id]
    panel.stop()


@pytest.mark.parametrize(
    ("software", "offered"),
    [
        ("1.0.10 (3196)", False),
        ("0.9.8-rc1", False),
        ("1.1.0-rc1 (3000)", True),
        ("development", True),
        (None, True),
    ],
)
async def test_before_the_first_hello_after_restart(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    software: str | None,
    offered: bool,
) -> None:
    await _scripts(hass)
    devices = dr.async_get(hass)
    device = devices.async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    assert device is not None
    devices.async_update_device(device.id, sw_version=software)
    chosen = "script:script.goodnight"
    view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]
    choices = {o["action"] for group in view["menu"] for o in group["options"]}
    assert view["older"] == ([] if offered else [panel_display_name(hass, entry)])
    assert (chosen in choices) is offered
    reply = await _admin(
        hass, hass_ws_client, {"type": SET, "trigger": "two_up", "action": chosen}
    )
    assert reply["success"] is offered
    if not offered:
        assert async_get_shared_settings(hass).gestures["bindings"] == view["bindings"]
        # The hello's gesture channel supersedes the old registry version.
        panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
        try:
            saved = await _bind(hass, hass_ws_client, "two_up", chosen)
            assert saved["bindings"]["two_up"] == chosen
        finally:
            panel.stop()


@pytest.mark.parametrize("management", [True, False])
async def test_card_with_a_pre_gesture_panel(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    management: bool,
) -> None:
    await _scripts(hass)
    stable = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        gesture_channel=False,
        capabilities=("state", "events", "management")
        if management
        else ("state", "events"),
    )

    async def check_card() -> None:
        view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]
        assert view["older"] == [panel_display_name(hass, entry)]
        assert not any(group["options"] for group in view["menu"])
        # A card opened before this panel connected can still submit a choice.
        reply = await _admin(
            hass,
            hass_ws_client,
            {"type": SET, "trigger": "two_up", "action": "script:script.goodnight"},
        )
        assert not reply["success"] and reply["error"]["code"] == "gesture_unavailable"
        assert async_get_shared_settings(hass).gestures["bindings"] == view["bindings"]

    try:
        await check_card()
        await _second_entry(hass, hass_read_only_user.id)
        recent = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, did=OTHER_DID
        )
        try:
            recent.actions = ["reload", "script:"]
            await check_card()
            ignored = await _bind(hass, hass_ws_client, "edge_top", "ignore")
            assert ignored["bindings"]["edge_top"] == "ignore"
            cleared = await _bind(hass, hass_ws_client, "edge_top", "none")
            assert cleared["bindings"]["edge_top"] == "none"
            stable.stop()
            await stable.ws.close()
            await _settle(hass)
            await check_card()
        finally:
            recent.stop()
    finally:
        stable.stop()


@pytest.mark.parametrize("ignored", [False, True], ids=["disabled", "ignored"])
async def test_only_enabled_panels_limit_shared_gestures(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    ignored: bool,
) -> None:
    def old_panel(disabled_by: ConfigEntryDisabler | None) -> None:
        old = MockConfigEntry(domain=DOMAIN, disabled_by=disabled_by)
        old.add_to_hass(hass)
        dr.async_get(hass).async_get_or_create(
            config_entry_id=old.entry_id,
            identifiers={(DOMAIN, old.entry_id)},
            sw_version="1.0.10 (3196)",
        )

    if ignored:
        MockConfigEntry(
            domain=DOMAIN, source=SOURCE_IGNORE, unique_id=OTHER_DID, data={}
        ).add_to_hass(hass)
    else:
        old_panel(ConfigEntryDisabler.USER)

    def choices(view: dict[str, Any]) -> set[str]:
        return {o["action"] for group in view["menu"] for o in group["options"]}

    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    panel.actions = ["reload", "screensaver"]
    try:
        view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]
        change = {"type": SET, "trigger": "two_up", "action": "screensaver"}
        saved = await _admin(hass, hass_ws_client, change)
        assert choices(view) == set(panel.actions)
        assert saved["success"] and choices(saved["result"]) == set(panel.actions)

        if ignored:
            return

        # An enabled offline panel still limits new choices, keeping the saved one.
        old_panel(None)
        denied = await _admin(hass, hass_ws_client, {**change, "action": "reload"})
        after = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]
        assert (
            denied["error"]["code"],
            choices(after),
            after["bindings"]["two_up"],
        ) == ("gesture_unavailable", set(), "screensaver")
    finally:
        panel.stop()


async def test_card_offers_only_actions_shared_by_the_fleet(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    await _second_entry(hass, hass_read_only_user.id)
    hass.states.async_set("camera.door", "idle")
    await _scripts(hass)
    alpha = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    beta = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, did=OTHER_DID
    )

    async def choices() -> set[str]:
        view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]
        return {o["action"] for group in view["menu"] for o in group["options"]}

    legacy = await choices()
    assert {"reload", "assist", "script:script.goodnight", "event"} <= legacy
    assert legacy.isdisjoint(
        {
            "search",
            "guide",
            "screensaver",
            "assist_stop",
            "play_pause",
            "camera:camera.door",
        }
    )
    alpha.actions = ["wake", "camera:", "screensaver", "script:", "future"]
    assert await choices() == {
        "wake",
        "script:script.goodnight",
        "script:script.bedtime",
    }
    beta.actions = ["camera:", "screensaver", "reload", "future"]
    assert await choices() == {"screensaver", "camera:camera.door"}
    beta.actions = []
    assert await choices() == set()
    alpha.stop()
    beta.stop()


async def test_panels_that_differ_are_listed_and_reset(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    await _scripts(hass)
    other = await _second_entry(hass, hass_read_only_user.id)
    # Its own wave wakes the panel; its two_down equals the
    # fleet's, which is no difference; an unknown key is ignored.
    alpha = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        overrides={"wave": "wake", "two_down": "launcher", "three_up": "reload"},
    )
    # An app that predates overrides reports no such setting.
    beta = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, did=OTHER_DID
    )
    await _bind(hass, hass_ws_client, "two_down", "launcher")

    view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]
    assert view["differs"] == {
        "wave": [
            {
                "entry_id": entry.entry_id,
                "panel": panel_display_name(hass, entry),
                "action": "wake",
            }
        ]
    }
    scripts = next(g for g in view["menu"] if g["group"] == "scripts")
    # By name, as the menu shows them.
    assert scripts["options"] == [
        {"action": "script:script.goodnight", "name": EVIL, "ha": True},
        {"action": "script:script.bedtime", "name": "Bedtime", "ha": True},
    ]
    # A bound target Home Assistant no longer has keeps its place, by its ID.
    await _bind(hass, hass_ws_client, "hold_top_left", "script:script.gone")
    view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]
    scripts = next(g for g in view["menu"] if g["group"] == "scripts")
    assert scripts["options"][-1] == {
        "action": "script:script.gone",
        "name": "script.gone",
        "ha": True,
    }
    navigation = next(g for g in view["menu"] if g["group"] == "navigation")
    assert navigation["options"][0] == {"action": "back"}
    assert [g["group"] for g in view["menu"]] == [
        "navigation",
        "dashboards",
        "screen",
        "panel",
        "cameras",
        "assist",
        "scripts",
        "automations",
        "area",
        "home_assistant",
        "media",
    ]

    reset = await _admin(
        hass,
        hass_ws_client,
        {"type": RESET, "entry_id": entry.entry_id, "trigger": "wave"},
    )
    assert reset["success"], reset
    assert [e["settings"] for e in alpha.ops("settings")] == [
        {"gesture_override_clear": "wave"}
    ]
    # Only the named trigger leaves; the panel keeps the rest as it holds them.
    assert alpha.overrides == {"two_down": "launcher", "three_up": "reload"}
    assert reset["result"]["differs"] == {}

    # A panel that cannot hold overrides has nothing to reset.
    refused = await _admin(
        hass,
        hass_ws_client,
        {"type": RESET, "entry_id": other.entry_id, "trigger": "wave"},
    )
    assert refused["success"], refused
    assert beta.ops("settings") == []
    alpha.stop()
    beta.stop()


async def test_overlapping_resets_both_take_effect(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Two Resets on one panel at once: neither writes back the other's choice."""
    alpha = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        overrides={"wave": "wake", "edge_left": "back", "two_up": "settings"},
    )
    first, second = await hass_ws_client(hass), await hass_ws_client(hass)
    replies = await asyncio.gather(
        _send(first, {"type": RESET, "entry_id": entry.entry_id, "trigger": "wave"}),
        _send(
            second,
            {"type": RESET, "entry_id": entry.entry_id, "trigger": "edge_left"},
        ),
    )
    await _settle(hass)
    assert all(reply["success"] for reply in replies), replies
    assert alpha.overrides == {"two_up": "settings"}
    alpha.stop()


async def test_reset_needs_a_connected_panel(
    hass: HomeAssistant, entry: MockConfigEntry, hass_ws_client: WsClientFactory
) -> None:
    reply = await _admin(
        hass,
        hass_ws_client,
        {"type": RESET, "entry_id": entry.entry_id, "trigger": "wave"},
    )
    assert reply["error"]["code"] == "panel_unavailable"


async def test_gesture_commands_need_an_administrator(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    for message in (
        {"type": GET},
        {"type": SET, "trigger": "two_down", "action": "launcher"},
        {"type": RESET, "entry_id": entry.entry_id, "trigger": "wave"},
    ):
        reply = await _send(client, message)
        assert reply["error"]["code"] == "unauthorized", reply
