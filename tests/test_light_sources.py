"""Room lights count as presence: Panel Assistant says which lights count.

A panel states ``lights`` in its hello when its owner lets room lights count
as presence. Panel Assistant picks the lights by the presence key rule (chosen
lights, else the named Area, else the panel's own Area), leaving out every
panel's screen, indicator lights and hidden lights, and sends each panel only
the lights its account may read: in the hello reply, then as ``lights.update``
whenever that changes. The panel follows the lights' on/off itself.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import EVENT_STATE_CHANGED, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.presence_protocol import (
    MAX_AREA_LIGHTS,
    lights_offer,
)
from custom_components.panel_assistant.presence_sources import (
    async_get_presence_sources,
    light_body,
)
from custom_components.panel_assistant.transport_sessions import async_get_sessions

from .test_availability import _load
from .test_device_name import _device
from .test_management import MANAGED, Panel, _connect
from .test_presence_sources import _child_device, _motion_device, _settled
from .test_transport import WsClientFactory, _receive

FIXTURE = Path(__file__).parent / "fixtures" / "lights_result_v1.json"
CEILING = "light.kitchen_ceiling"
LAMP = "light.kitchen_lamp"
LED = "light.kitchen_switch_led"
STRIP = "light.kitchen_strip"
OWN_SCREEN = "light.alpha_screen"
OTHER_SCREEN = "light.beta_screen"
HALL = "light.hall_ceiling"
PORCH = "light.porch"
# The rows the pinned fixture carries, as Area mode works them out.
ROWS = [
    {
        "entity_id": CEILING,
        "name": "Kitchen ceiling",
        "area_name": "Kitchen",
        "available": True,
    },
    {
        "entity_id": LAMP,
        "name": "Kitchen lamp",
        "area_name": "Kitchen",
        "available": False,
    },
]


def _queued(panel: Panel) -> deque[dict[str, Any]]:
    queued: deque[dict[str, Any]] = vars(panel).setdefault("queued", deque())
    return queued


async def _push(
    hass: HomeAssistant, panel: Panel, outcome: str = "applied"
) -> dict[str, Any]:
    """The next lights push within 5 s of real time, answered ``outcome``.

    Bounded by a thread's sleep: the frozen clock stops the loop's own
    timeouts, so a push that never comes would otherwise hang the test.
    """
    task = asyncio.ensure_future(_next_push(hass, panel, outcome))
    for _ in range(500):
        if task.done():
            return task.result()
        await hass.async_add_executor_job(time.sleep, 0.01)
    task.cancel()
    pytest.fail("no lights.update was sent")


async def _next_push(hass: HomeAssistant, panel: Panel, outcome: str) -> dict[str, Any]:
    """The next lights push, answered ``outcome``; any other is declined."""
    while True:
        queued = _queued(panel)
        message = queued.popleft() if queued else await _receive(panel.client)
        if message.get("type") != "event":
            continue
        event: dict[str, Any] = message["event"]
        assert event["kind"] == "manage", event
        ours = event["op"] == "lights.update"
        answer = outcome if ours else "refused"
        await panel.client.send_json_auto_id(
            {
                "type": "panel_assistant/command_result",
                "session": panel.token,
                "command_id": event["command_id"],
                "outcome": answer,
                **({} if answer == "applied" else {"code": "unknown_command"}),
            }
        )
        while (reply := await _receive(panel.client))["type"] != "result":
            _queued(panel).append(reply)
        await hass.async_block_till_done()
        if ours:
            lights: dict[str, Any] = event["args"]["lights"]
            return lights


async def _command(panel: Panel, **fields: Any) -> dict[str, Any]:
    await panel.client.send_json_auto_id({"session": panel.token, **fields})
    while (reply := await _receive(panel.client))["type"] != "result":
        _queued(panel).append(reply)
    return reply


def _light(
    hass: HomeAssistant,
    entity_id: str,
    name: str,
    state: str,
    *,
    platform: str = "zha",
    device: dr.DeviceEntry | None = None,
    area_id: str | None = None,
    **registry: Any,
) -> None:
    object_id = entity_id.split(".")[1]
    entities = er.async_get(hass)
    entities.async_get_or_create(
        "light",
        platform,
        object_id,
        suggested_object_id=object_id,
        device_id=device.id if device is not None else None,
        **registry,
    )
    if area_id is not None:
        entities.async_update_entity(entity_id, area_id=area_id)
    hass.states.async_set(entity_id, state, {"friendly_name": name})


async def _kitchen(hass: HomeAssistant, user_id: str) -> ar.AreaEntry:
    """A panel in the Kitchen with every kind of light there and nearby."""
    entry = await _load(hass, user_id)
    areas = ar.async_get(hass)
    kitchen = areas.async_create("Kitchen")
    hall = areas.async_create("Hall")
    devices = dr.async_get(hass)
    own = _device(hass, entry)
    devices.async_update_device(own.id, area_id=kitchen.id)
    # A second panel in the same room, not connected.
    beta = MockConfigEntry(domain=DOMAIN, title="beta")
    beta.add_to_hass(hass)
    other = devices.async_get_or_create(
        config_entry_id=beta.entry_id,
        identifiers={(DOMAIN, beta.entry_id)},
        name="beta",
    )
    devices.async_update_device(other.id, area_id=kitchen.id)
    bulb = _motion_device(hass, kitchen.id, "bulb")
    # Counted: a bulb in the Area through its device, and a light group in
    # the Area through its own entity, which has no device.
    _light(hass, CEILING, "Kitchen ceiling", "on", device=bulb)
    _light(
        hass, LAMP, "Kitchen lamp", "unavailable", platform="group", area_id=kitchen.id
    )
    # Never counted: an indicator, a hidden light, both panels' screens.
    _light(
        hass,
        LED,
        "Switch LED",
        "on",
        device=bulb,
        entity_category=EntityCategory.CONFIG,
    )
    _light(
        hass,
        STRIP,
        "Strip",
        "on",
        device=bulb,
        hidden_by=er.RegistryEntryHider.USER,
    )
    _light(hass, OWN_SCREEN, "Alpha screen", "on", platform=DOMAIN, device=own)
    _light(hass, OTHER_SCREEN, "Beta screen", "on", platform=DOMAIN, device=other)
    # Elsewhere: another Area, and no Area at all.
    _light(hass, HALL, "Hall ceiling", "off", area_id=hall.id)
    _light(hass, PORCH, "Porch", "off")
    await hass.async_block_till_done()
    return kitchen


async def test_area_lights_leave_out_screens_indicators_and_hidden_lights(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    kitchen = await _kitchen(hass, hass_admin_user.id)

    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, lights={"version": 1}
    )

    # Worked out from the registries alone, so the reply carries it at once.
    expected = light_body({"id": kitchen.id, "name": "Kitchen"}, "area", ROWS, [])
    assert panel.result["lights"] == {"version": 1, **expected}
    # Core 2026.12 asks users to report any read of a device's config entries.
    assert "DeviceEntry.config_entries" not in caplog.text
    # Lights are never presence work: no key, no evidence, no recorder read.
    presence = async_get_presence_sources(hass).diagnostics()
    assert (presence["keys"], presence["evidence"], presence["recorder_reads"]) == (
        0,
        0,
        0,
    )

    # A reconnect holding that result is told only that it is current.
    again = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        MANAGED,
        lights={"version": 1, "held": expected["digest"]},
    )
    assert again.result["lights"] == {"version": 1, "digest": expected["digest"]}


async def test_a_change_is_pushed_and_an_unknown_command_stops_pushes(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    kitchen = await _kitchen(hass, hass_admin_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, lights={"version": 1}
    )
    # Let the registry changes of the panel's own hello settle first.
    freezer.tick(timedelta(seconds=3))
    async_fire_time_changed(hass)
    await _settled(hass, lambda: False)

    # The lamp comes back: available now, re-sent after the quiet period.
    hass.states.async_set(LAMP, "off", {"friendly_name": "Kitchen lamp"})
    freezer.tick(timedelta(seconds=3))
    async_fire_time_changed(hass)
    back = await _push(hass, panel)
    assert [(row["entity_id"], row["available"]) for row in back["lights"]] == [
        (CEILING, True),
        (LAMP, True),
    ]

    # A light moved into the Area is sent too; this panel refuses the op.
    hall_light = er.async_get(hass).async_update_entity(HALL, area_id=kitchen.id)
    assert hall_light.area_id == kitchen.id
    freezer.tick(timedelta(seconds=3))
    async_fire_time_changed(hass)
    moved = await _push(hass, panel, outcome="refused")
    assert [row["entity_id"] for row in moved["lights"]] == [HALL, CEILING, LAMP]
    session = async_get_sessions(hass).get(panel.result["entry_id"])
    assert session is not None
    assert session.lights_update_disabled


async def test_chosen_lights_name_the_missing_and_null_stops(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await _kitchen(hass, hass_admin_user.id)
    lights = async_get_presence_sources(hass).lights
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        MANAGED,
        lights={"version": 1, "sources": [OTHER_SCREEN, PORCH, "light.gone"]},
    )
    chosen = panel.result["lights"]
    # A panel's screen never counts, even when chosen.
    assert (chosen["area"], chosen["mode"], chosen["missing"]) == (
        None,
        "chosen",
        [OTHER_SCREEN, "light.gone"],
    )
    assert [row["entity_id"] for row in chosen["lights"]] == [PORCH]

    # Back to the Area, restated on the session and answered by a push.
    reply = await _command(panel, type="panel_assistant/lights", lights={"version": 1})
    assert reply["success"], reply
    area = await _push(hass, panel)
    assert area["mode"] == "area"
    assert [row["entity_id"] for row in area["lights"]] == [CEILING, LAMP]

    # Null stops: a later change is never sent and no light is followed.
    stop = await _command(panel, type="panel_assistant/lights", lights=None)
    assert stop["success"], stop
    hass.states.async_set(LAMP, "off", {"friendly_name": "Kitchen lamp"})
    freezer.tick(timedelta(seconds=3))
    async_fire_time_changed(hass)
    await _settled(hass, lambda: False)
    await _command(panel, type="panel_assistant/ha_read", kind="light_sources")
    assert not [
        message
        for message in _queued(panel)
        if message.get("type") == "event"
        and message["event"].get("op") == "lights.update"
    ]
    assert lights._unfollow is None
    unknown = await _command(
        panel, type="panel_assistant/lights", lights={"version": 2}
    )
    assert unknown["error"]["code"] == "invalid_value"


async def test_a_panel_sees_only_the_lights_its_account_may_read(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    await _kitchen(hass, hass_read_only_user.id)
    hass_read_only_user.mock_policy({"entities": {"entity_ids": {LAMP: True}}})

    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        MANAGED,
        lights={"version": 1, "sources": [CEILING, LAMP, "light.gone"]},
    )
    picker = await _command(panel, type="panel_assistant/ha_read", kind="light_sources")

    assert [row["entity_id"] for row in panel.result["lights"]["lights"]] == [LAMP]
    assert panel.result["lights"]["missing"] == []
    assert [row["entity_id"] for row in picker["result"]["sources"]] == [LAMP]


async def test_the_picker_lists_every_light_that_could_count(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await _kitchen(hass, hass_admin_user.id)
    panel = await _connect(hass, hass_ws_client, hass_access_token, MANAGED)

    picker = await _command(panel, type="panel_assistant/ha_read", kind="light_sources")

    # Sorted by Area, Area-less last; no screen, indicator or hidden light.
    assert picker["result"]["sources"] == [
        {"entity_id": HALL, "name": "Hall ceiling", "area_name": "Hall"},
        {"entity_id": CEILING, "name": "Kitchen ceiling", "area_name": "Kitchen"},
        {"entity_id": LAMP, "name": "Kitchen lamp", "area_name": "Kitchen"},
        {"entity_id": PORCH, "name": "Porch", "area_name": ""},
    ]


@pytest.mark.skipif(
    not hasattr(dr.DeviceRegistry, "async_get_or_create_child"),
    reason="child devices arrived in Core 2026.11",
)
async def test_a_light_on_a_child_device_counts_in_its_parents_area(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    kitchen = await _kitchen(hass, hass_admin_user.id)
    relay = _child_device(hass, _motion_device(hass, kitchen.id, "relay"), "output")
    _light(hass, "light.kitchen_pendant", "Kitchen pendant", "on", device=relay)
    await hass.async_block_till_done()

    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, lights={"version": 1}
    )

    pendant = [
        row
        for row in panel.result["lights"]["lights"]
        if row["entity_id"] == "light.kitchen_pendant"
    ]
    assert [row["area_name"] for row in pendant] == ["Kitchen"]
    picker = await _command(panel, type="panel_assistant/ha_read", kind="light_sources")
    assert {
        "entity_id": "light.kitchen_pendant",
        "name": "Kitchen pendant",
        "area_name": "Kitchen",
    } in picker["result"]["sources"]


async def test_an_older_app_hello_gets_no_lights_and_lights_never_join_presence(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await _kitchen(hass, hass_admin_user.id)

    older = await _connect(hass, hass_ws_client, hass_access_token, MANAGED)
    both = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        MANAGED,
        presence={"version": 1, "sources": [CEILING]},
        lights={"version": 1, "sources": [CEILING]},
    )

    assert "lights" not in older.result
    assert [row["entity_id"] for row in both.result["lights"]["lights"]] == [CEILING]
    # A light is never a presence source, so presence has nothing to read.
    session = async_get_sessions(hass).get(both.result["entry_id"])
    assert session is not None
    assert session.presence_request == {"area": None, "sources": (), "held": None}


async def test_a_panel_with_no_area_is_told_at_once(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await _load(hass, hass_admin_user.id)

    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, lights={"version": 1}
    )

    assert panel.result["lights"] == {
        "version": 1,
        **light_body(None, "area", [], []),
    }


async def _quiet(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Past the registry's quiet period, with its work done."""
    freezer.tick(timedelta(seconds=3))
    async_fire_time_changed(hass)
    await _settled(hass, lambda: False)


async def test_an_area_light_whose_first_state_comes_late_is_sent(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    kitchen = await _kitchen(hass, hass_admin_user.id)
    # Registered in the Area, but its integration has published no state yet.
    for entity_id in ("light.kitchen_pendant", "light.kitchen_spot"):
        er.async_get(hass).async_get_or_create(
            "light",
            "zha",
            entity_id.split(".")[1],
            suggested_object_id=entity_id.split(".")[1],
        )
        er.async_get(hass).async_update_entity(entity_id, area_id=kitchen.id)
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, lights={"version": 1}
    )
    assert [row["entity_id"] for row in panel.result["lights"]["lights"]] == [
        CEILING,
        LAMP,
    ]
    await _quiet(hass, freezer)

    # Its first state, well after the quiet period, is off.
    hass.states.async_set("light.kitchen_pendant", "off", {"friendly_name": "Pendant"})
    await _quiet(hass, freezer)
    first = await _push(hass, panel)
    assert ("light.kitchen_pendant", True) in [
        (row["entity_id"], row["available"]) for row in first["lights"]
    ]

    # Another's first state is already on.
    hass.states.async_set("light.kitchen_spot", "on", {"friendly_name": "Spot"})
    await _quiet(hass, freezer)
    lit = await _push(hass, panel)
    assert ("light.kitchen_spot", True) in [
        (row["entity_id"], row["available"]) for row in lit["lights"]
    ]


async def test_a_chosen_light_that_appears_unavailable_or_goes_is_restated(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await _kitchen(hass, hass_admin_user.id)
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        MANAGED,
        lights={"version": 1, "sources": [PORCH, "light.shed"]},
    )
    assert panel.result["lights"]["missing"] == ["light.shed"]
    await _quiet(hass, freezer)

    # It appears, still unavailable: listed, not missing.
    hass.states.async_set("light.shed", "unavailable", {"friendly_name": "Shed"})
    await _quiet(hass, freezer)
    appeared = await _push(hass, panel)
    assert [(row["entity_id"], row["available"]) for row in appeared["lights"]] == [
        (PORCH, True),
        ("light.shed", False),
    ]
    assert appeared["missing"] == []

    # The porch light is removed: missing again.
    hass.states.async_remove(PORCH)
    await _quiet(hass, freezer)
    removed = await _push(hass, panel)
    assert [row["entity_id"] for row in removed["lights"]] == ["light.shed"]
    assert removed["missing"] == [PORCH]


async def _held_push(hass: HomeAssistant, panel: Panel) -> dict[str, Any]:
    """The next lights push, left unanswered (within 5 s of real time)."""

    async def receive() -> dict[str, Any]:
        while True:
            queued = _queued(panel)
            message = queued.popleft() if queued else await _receive(panel.client)
            if message.get("type") != "event":
                continue
            event: dict[str, Any] = message["event"]
            if event["op"] == "lights.update":
                return event
            await panel.reply(event, "refused", code="unknown_command")

    task = asyncio.ensure_future(receive())
    for _ in range(500):
        if task.done():
            return task.result()
        await hass.async_add_executor_job(time.sleep, 0.01)
    task.cancel()
    pytest.fail("no lights.update was sent")


async def test_a_restatement_holding_a_digest_during_a_send_is_corrected(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await _kitchen(hass, hass_admin_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, lights={"version": 1}
    )
    await _quiet(hass, freezer)
    hass.states.async_set(LAMP, "off", {"friendly_name": "Kitchen lamp"})
    await _quiet(hass, freezer)
    area = await _held_push(hass, panel)

    # While the Area result is on its way, the panel restates a choice whose
    # result it says it holds; then it takes the Area result after all.
    porch = {"entity_id": PORCH, "name": "Porch", "area_name": "", "available": True}
    chosen = light_body(None, "chosen", [porch], [])
    reply = await _command(
        panel,
        type="panel_assistant/lights",
        lights={"version": 1, "sources": [PORCH], "held": chosen["digest"]},
    )
    assert reply["success"], reply
    await panel.reply(area, "applied")

    # It now holds the Area result, so the chosen one is sent.
    assert await _push(hass, panel) == chosen


async def test_a_change_during_a_refused_send_is_still_sent(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await _kitchen(hass, hass_admin_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, lights={"version": 1}
    )
    await _quiet(hass, freezer)
    hass.states.async_set(LAMP, "off", {"friendly_name": "Kitchen lamp"})
    await _quiet(hass, freezer)
    first = await _held_push(hass, panel)
    hass.states.async_set(CEILING, "unavailable", {"friendly_name": "Kitchen ceiling"})
    await _quiet(hass, freezer)

    await panel.reply(first, "refused", code="invalid_value")

    newer = await _push(hass, panel)
    assert [(row["entity_id"], row["available"]) for row in newer["lights"]] == [
        (CEILING, False),
        (LAMP, True),
    ]


async def test_lights_are_unfollowed_when_no_session_asks_for_them(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await _kitchen(hass, hass_admin_user.id)
    lights = async_get_presence_sources(hass).lights

    # The last session asking for lights closes.
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, lights={"version": 1}
    )
    assert lights._unfollow is not None
    await panel.client.close()
    await hass.async_block_till_done()
    assert lights._unfollow is None

    # A replacement hello without the offer stops it too.
    await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, lights={"version": 1}
    )
    assert lights._unfollow is not None
    plain = await _connect(hass, hass_ws_client, hass_access_token, MANAGED)
    session = async_get_sessions(hass).get(plain.result["entry_id"])
    assert session is not None
    assert session.lights_request is None
    assert lights._unfollow is None


async def test_a_send_taken_late_after_a_timeout_is_corrected(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    kitchen = await _kitchen(hass, hass_admin_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, lights={"version": 1}
    )
    await _quiet(hass, freezer)
    # The hall light, on, moves into the Area; its result goes unanswered.
    hass.states.async_set(HALL, "on", {"friendly_name": "Hall ceiling"})
    er.async_get(hass).async_update_entity(HALL, area_id=kitchen.id)
    await _quiet(hass, freezer)
    first = await _held_push(hass, panel)
    assert HALL in [row["entity_id"] for row in first["args"]["lights"]["lights"]]
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    # What the panel holds is unknown now, so the result goes again.
    again = await _held_push(hass, panel)

    # It moves back out, still on; then the panel takes both sends late.
    hall = ar.async_get(hass).async_get_area_by_name("Hall")
    assert hall is not None
    er.async_get(hass).async_update_entity(HALL, area_id=hall.id)
    await _quiet(hass, freezer)
    await panel.reply(first, "applied")
    await panel.reply(again, "applied")

    current = await _push(hass, panel)
    assert [row["entity_id"] for row in current["lights"]] == [CEILING, LAMP]


async def test_lights_are_unfollowed_when_the_last_asking_entry_unloads(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await _kitchen(hass, hass_admin_user.id)
    await _load(hass, hass_admin_user.id, unique_id="second")
    lights = async_get_presence_sources(hass).lights
    baseline = hass.bus.async_listeners().get(EVENT_STATE_CHANGED, 0)
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, lights={"version": 1}
    )
    assert lights._unfollow is not None

    assert await hass.config_entries.async_unload(panel.result["entry_id"])
    await hass.async_block_till_done()

    # The other entry is still served, but nothing asks for lights.
    assert async_get_presence_sources(hass)._entries
    assert lights._unfollow is None
    assert hass.bus.async_listeners().get(EVENT_STATE_CHANGED, 0) == baseline


async def test_a_late_reply_restoring_an_older_list_is_repaired(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    kitchen = await _kitchen(hass, hass_admin_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, lights={"version": 1}
    )
    await _quiet(hass, freezer)
    hass.states.async_set(HALL, "on", {"friendly_name": "Hall ceiling"})
    er.async_get(hass).async_update_entity(HALL, area_id=kitchen.id)
    await _quiet(hass, freezer)
    # The list with the hall light times out and goes again.
    stale = await _held_push(hass, panel)
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    again = await _held_push(hass, panel)
    hall = ar.async_get(hass).async_get_area_by_name("Hall")
    assert hall is not None
    er.async_get(hass).async_update_entity(HALL, area_id=hall.id)
    await _quiet(hass, freezer)
    await panel.reply(again, "applied")
    correction = await _push(hass, panel)
    assert HALL not in [row["entity_id"] for row in correction["lights"]]

    # The first send's late answer arrives last: the panel applied the
    # older list over the correction, so the correction goes again.
    await panel.reply(stale, "applied")

    assert await _push(hass, panel) == correction
    session = async_get_sessions(hass).get(panel.result["entry_id"])
    assert session is not None
    assert session.lights_sent == correction["digest"]


def test_an_unreadable_lights_offer_field_never_costs_the_hello() -> None:
    lights = [f"light.room_{n:02d}" for n in range(20)]

    assert lights_offer({"version": 2}) is None
    assert lights_offer({"version": "1"}) is None
    assert lights_offer(None) is None
    assert lights_offer(
        {
            "version": 1,
            "area": ["Kitchen"],
            "sources": [*reversed(lights), "binary_sensor.motion", "light.Bad", 7],
            "held": "A" * 32,
        }
    ) == {"area": None, "sources": tuple(sorted(lights[4:])), "held": None}
    assert lights_offer({"version": 1, "area": " Hall ", "held": "b" * 32}) == {
        "area": "Hall",
        "sources": (),
        "held": "b" * 32,
    }


def test_the_pinned_fixture_is_the_body_panel_assistant_sends() -> None:
    raw = FIXTURE.read_bytes()
    body = light_body(
        {"id": "kitchen", "name": "Kitchen"},
        "area",
        ROWS,
        ["light.kitchen_pendant"],
    )

    # Byte for byte: the app pins the same file.
    assert raw == (json.dumps(body, indent=2) + "\n").encode()
    parsed = json.loads(raw)
    digest = parsed.pop("digest")
    assert light_body(**parsed)["digest"] == digest


async def test_an_area_with_more_lights_than_a_panel_keeps_sends_the_first_by_name(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    entry = await _load(hass, hass_admin_user.id)
    hall = ar.async_get(hass).async_create("Hall")
    dr.async_get(hass).async_update_device(_device(hass, entry).id, area_id=hall.id)
    for index in range(MAX_AREA_LIGHTS + 1):
        _light(
            hass,
            f"light.hall_{index:04d}",
            f"Hall {index:04d}",
            "off",
            area_id=hall.id,
        )
    await hass.async_block_till_done()

    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, lights={"version": 1}
    )

    rows = panel.result["lights"]["lights"]
    assert len(rows) == MAX_AREA_LIGHTS
    assert rows[0]["entity_id"] == "light.hall_0000"
    assert rows[-1]["entity_id"] == f"light.hall_{MAX_AREA_LIGHTS - 1:04d}"


async def test_a_stale_reply_right_behind_the_correction_is_repaired(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    kitchen = await _kitchen(hass, hass_admin_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, lights={"version": 1}
    )
    await _quiet(hass, freezer)
    hass.states.async_set(HALL, "on", {"friendly_name": "Hall ceiling"})
    er.async_get(hass).async_update_entity(HALL, area_id=kitchen.id)
    await _quiet(hass, freezer)
    stale = await _held_push(hass, panel)
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    again = await _held_push(hass, panel)
    hall = ar.async_get(hass).async_get_area_by_name("Hall")
    assert hall is not None
    er.async_get(hass).async_update_entity(HALL, area_id=hall.id)
    await _quiet(hass, freezer)
    await panel.reply(again, "applied")
    correction = await _held_push(hass, panel)
    assert HALL not in [
        row["entity_id"] for row in correction["args"]["lights"]["lights"]
    ]

    # The correction and the first send's late answer arrive back to back,
    # the stale one last, while the correction's send is still settling.
    await panel.reply(correction, "applied")
    await panel.reply(stale, "applied")

    assert await _push(hass, panel) == correction["args"]["lights"]


@pytest.mark.parametrize(
    "applied_first",
    [False, True],
    ids=["restatement-then-applied", "applied-then-restatement"],
)
async def test_a_restatement_crossing_an_applied_answer_is_corrected(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    applied_first: bool,
) -> None:
    await _kitchen(hass, hass_admin_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, lights={"version": 1}
    )
    kitchen = panel.result["lights"]
    reply = await _command(
        panel, type="panel_assistant/lights", lights={"version": 1, "area": "Hall"}
    )
    assert reply["success"], reply
    hall = await _held_push(hass, panel)
    assert [row["entity_id"] for row in hall["args"]["lights"]["lights"]] == [HALL]

    # The panel goes back to its own Area, saying it holds the Kitchen result
    # it held when it asked, while it takes the Hall result: the two cross,
    # in either order.
    back = {
        "type": "panel_assistant/lights",
        "session": panel.token,
        "lights": {"version": 1, "held": kitchen["digest"]},
    }
    applied = {
        "type": "panel_assistant/command_result",
        "session": panel.token,
        "command_id": hall["command_id"],
        "outcome": "applied",
    }
    messages = (applied, back) if applied_first else (back, applied)
    for message in messages:
        await panel.client.send_json_auto_id(message)
    ids = {message["id"] for message in messages}
    while ids:
        response = await _receive(panel.client)
        if response["type"] != "result":
            _queued(panel).append(response)
            continue
        assert response["success"], response
        ids.remove(response["id"])

    # It holds the Hall result, so the Kitchen one is sent again.
    again = await _push(hass, panel)
    assert again["digest"] == kitchen["digest"]
    assert CEILING in [row["entity_id"] for row in again["lights"]]


async def test_an_answer_for_a_restated_request_with_the_same_result_is_not_its_holding(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await _kitchen(hass, hass_admin_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, lights={"version": 1}
    )
    await _quiet(hass, freezer)
    hass.states.async_set(LAMP, "off", {"friendly_name": "Kitchen lamp"})
    await _quiet(hass, freezer)
    older = await _held_push(hass, panel)

    # While that push is on its way, the panel names its own Area outright:
    # the same result, but the panel keeps results per request, so it holds
    # nothing for the new one. The older push's answer comes after.
    reply = await _command(
        panel,
        type="panel_assistant/lights",
        lights={"version": 1, "area": "Kitchen", "held": None},
    )
    assert reply["success"], reply
    await panel.reply(older, "applied")

    again = await _push(hass, panel)
    assert again["digest"] == older["args"]["lights"]["digest"]


@pytest.mark.parametrize(
    ("outcome", "restated_area"),
    [("failed", "Kitchen"), ("applied", "Kitchen"), ("failed", "Hall")],
)
async def test_an_older_requests_outcome_never_settles_a_restated_one(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    outcome: str,
    restated_area: str,
) -> None:
    kitchen = await _kitchen(hass, hass_admin_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, lights={"version": 1}
    )
    await _quiet(hass, freezer)
    hass.states.async_set(HALL, "on", {"friendly_name": "Hall ceiling"})
    er.async_get(hass).async_update_entity(HALL, area_id=kitchen.id)
    await _quiet(hass, freezer)
    older = await _held_push(hass, panel)
    assert HALL in [row["entity_id"] for row in older["args"]["lights"]["lights"]]

    # The panel restates its request while that push is on its way, then
    # answers the push for the request it was sent for: the panel can refuse
    # it because its request moved on before the push was stored.
    reply = await _command(
        panel,
        type="panel_assistant/lights",
        lights={"version": 1, "area": restated_area, "held": None},
    )
    assert reply["success"], reply
    await panel.reply(
        older, outcome, **({"code": "failed"} if outcome == "failed" else {})
    )

    current = await _push(hass, panel)
    assert current["area"]["name"] == restated_area
    counted = [row["entity_id"] for row in current["lights"]]
    assert (HALL in counted) is (restated_area == "Kitchen")
