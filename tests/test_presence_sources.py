"""Panel Assistant works out a panel's presence sources and light history once.

A panel states its Auto sleep inputs as ``presence`` in its hello. Panel
Assistant reads a week of recorder history for the Area's sensors once, keeps
each sensor's evidence, and sends the result in the hello reply when it has it,
else as ``presence.update``; a registry change re-works it in memory and reads
the recorder only for a sensor it has no evidence for. Each panel sees only
what its own account may read, and never its own device's sensors.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.panel_assistant import presence_evidence as pe
from custom_components.panel_assistant import presence_sources as ps
from custom_components.panel_assistant.presence_protocol import presence_offer
from custom_components.panel_assistant.presence_sources import (
    async_get_presence_sources,
)

from .test_availability import _load
from .test_device_name import _device
from .test_management import MANAGED, Panel, _connect
from .test_transport import WsClientFactory, _assert_closed_by_core, _receive, _send
from .test_transport import forced_socket_cleanup as forced_socket_cleanup

MOTION = "binary_sensor.kitchen_motion"
DOOR_MOTION = "binary_sensor.kitchen_door_motion"
HELPER = "binary_sensor.kitchen_occupied"
OWN = "binary_sensor.wall_display_proximity"
LUX = "sensor.kitchen_light"
MINUTE = timedelta(minutes=1)


@pytest.fixture
def _recorder_annotations_resolve(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let the test recorder autospec its functions on Python 3.14."""
    from homeassistant.components import recorder
    from homeassistant.components.recorder import migration
    from homeassistant.helpers import recorder as recorder_helper
    from sqlalchemy.orm.session import Session

    monkeypatch.setattr(migration, "Recorder", recorder.Recorder, raising=False)
    monkeypatch.setattr(recorder_helper, "Session", Session, raising=False)


@pytest.fixture
def mock_recorder_before_hass(
    _recorder_annotations_resolve: None, async_test_recorder: Any
) -> None:
    """Prepare the recorder database before `hass`, which conftest starts early."""


def _queued(panel: Panel) -> deque[dict[str, Any]]:
    queued: deque[dict[str, Any]] = vars(panel).setdefault("queued", deque())
    return queued


async def _push(hass: HomeAssistant, panel: Panel) -> dict[str, Any]:
    """The next presence push, taken; any other management is declined."""
    while True:
        queued = _queued(panel)
        message = queued.popleft() if queued else await _receive(panel.client)
        if message.get("type") != "event":
            continue  # The answer to an earlier reply.
        event: dict[str, Any] = message["event"]
        assert event["kind"] == "manage", event
        outcome = "applied" if event["op"] == "presence.update" else "refused"
        await panel.client.send_json_auto_id(
            {
                "type": "panel_assistant/command_result",
                "session": panel.token,
                "command_id": event["command_id"],
                "outcome": outcome,
                **({} if outcome == "applied" else {"code": "unknown_command"}),
            }
        )
        while (reply := await _receive(panel.client))["type"] != "result":
            _queued(panel).append(reply)
        await hass.async_block_till_done()
        if outcome == "applied":
            presence: dict[str, Any] = event["args"]["presence"]
            return presence


async def _settled(hass: HomeAssistant, done: Callable[[], bool] | None = None) -> None:
    """Let background work, including a recorder read, finish.

    At most 2 s for ``done``; without it, 30 rounds, for work that must not come.
    """
    for _ in range(200 if done else 30):
        await hass.async_block_till_done()
        if done and done():
            return
        # A thread's sleep: the frozen clock stops the loop's own.
        await hass.async_add_executor_job(time.sleep, 0.01)


async def _read(panel: Panel, **fields: Any) -> dict[str, Any]:
    await panel.client.send_json_auto_id(
        {"type": "panel_assistant/ha_read", "session": panel.token, **fields}
    )
    while (reply := await _receive(panel.client))["type"] != "result":
        _queued(panel).append(reply)
    return reply


def _sensor(
    hass: HomeAssistant,
    entity_id: str,
    platform: str,
    device: dr.DeviceEntry | None,
) -> None:
    domain, object_id = entity_id.split(".")
    er.async_get(hass).async_get_or_create(
        domain,
        platform,
        object_id,
        suggested_object_id=object_id,
        device_id=device.id if device is not None else None,
    )


def _motion_device(hass: HomeAssistant, area_id: str, name: str) -> dr.DeviceEntry:
    vendor = MockConfigEntry(domain="zha")
    vendor.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=vendor.entry_id, identifiers={("zha", name)}, name=name
    )
    return dr.async_get(hass).async_update_device(device.id, area_id=area_id) or device


def _hall(hass: HomeAssistant) -> str:
    """Another Area, which Core 2026.12 requires to exist before a device joins it."""
    return ar.async_get(hass).async_get_or_create("Hall").id


async def _set(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    when: datetime,
    entity_id: str,
    state: str,
    attributes: dict[str, Any],
) -> None:
    freezer.move_to(when)
    hass.states.async_set(entity_id, state, attributes)
    await async_wait_recording_done(hass)


async def _pulses(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    start: datetime,
    entity_id: str,
    name: str,
) -> None:
    """Eleven one-minute pulses over two days: pulse-like.

    The gaps between them are 6-13, 21 and 31 minutes (one overnight gap is
    past the hour and not counted), so the lease is the 80th percentile, 21
    minutes, plus two.
    """
    attributes = {"device_class": "motion", "friendly_name": name}
    await _set(hass, freezer, start, entity_id, "off", attributes)
    cursor = start
    for gap in (5, 6, 7, 8, 9, 10, 11, 12, 20, 30, 0):
        cursor += MINUTE
        await _set(hass, freezer, cursor, entity_id, "on", attributes)
        cursor += MINUTE
        await _set(hass, freezer, cursor, entity_id, "off", attributes)
        cursor += gap * MINUTE + (timedelta(days=1) if gap == 9 else timedelta())


async def _kitchen(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, user_id: str
) -> tuple[MockConfigEntry, ar.AreaEntry]:
    """A panel in the Kitchen with a week of history and a fresh clock."""
    now = dt_util.utcnow().replace(microsecond=0)
    entry = await _load(hass, user_id)
    kitchen = ar.async_get(hass).async_create("Kitchen")
    panel_device = _device(hass, entry)
    dr.async_get(hass).async_update_device(panel_device.id, area_id=kitchen.id)
    _sensor(hass, MOTION, "zha", _motion_device(hass, kitchen.id, "pir"))
    _sensor(hass, HELPER, "template", _motion_device(hass, kitchen.id, "helper"))
    _sensor(hass, OWN, "panel_assistant", panel_device)
    await _pulses(hass, freezer, now - timedelta(days=3), MOTION, "Kitchen motion")
    for entity_id in (HELPER, OWN):
        await _set(
            hass,
            freezer,
            now - timedelta(hours=1),
            entity_id,
            "off",
            {"device_class": "occupancy"},
        )
    freezer.move_to(now)
    return entry, kitchen


async def test_an_area_result_is_worked_out_once_and_sent(
    recorder_mock: Any,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    _, kitchen = await _kitchen(hass, freezer, hass_admin_user.id)
    presence = async_get_presence_sources(hass)

    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, presence={"version": 1}
    )

    # Nothing worked out yet, so the reply says only that it is served.
    assert panel.result["presence"] == {"version": 1}
    result = await _push(hass, panel)
    digest = result.pop("digest")
    # The helper is supporting evidence only and the panel's own sensor is
    # excluded: one source, with the evidence the panel used to work out.
    assert result == {
        "area": {"id": kitchen.id, "name": "Kitchen"},
        "mode": "area",
        "sources": [
            {
                "entity_id": MOTION,
                "name": "Kitchen motion",
                "area_name": "Kitchen",
                "device_class": "motion",
                "platform": "zha",
                "available": True,
                "behaviour": pe.BEHAVIOUR_PULSE,
                "suggested_lease_ms": 23 * 60_000,
            }
        ],
        "missing": [],
        "failure": None,
    }
    # One read, of every source in the Area: the panel's own proximity is a
    # source for any other panel there, so the shared result keeps it.
    assert presence.stats.recorder_reads == 1
    assert presence.stats.last_read["entities"] == 2

    # A reconnect holding that result is told so, and nothing is read again.
    again = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        MANAGED,
        presence={"version": 1, "held": digest},
    )
    assert again.result["presence"] == {"version": 1, "digest": digest}
    # One without it gets the whole result in its reply, still with no read.
    fresh = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, presence={"version": 1}
    )
    assert fresh.result["presence"]["digest"] == digest
    assert fresh.result["presence"]["sources"][0]["entity_id"] == MOTION
    await hass.async_block_till_done()
    assert presence.stats.recorder_reads == 1


async def test_a_registry_change_reads_only_the_new_sensor(
    recorder_mock: Any,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    _, kitchen = await _kitchen(hass, freezer, hass_admin_user.id)
    presence = async_get_presence_sources(hass)
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, presence={"version": 1}
    )
    await _push(hass, panel)
    reads = presence.stats.recorder_reads

    # A rename is worked out in memory: pushed, with no recorder read.
    er.async_get(hass).async_update_entity(MOTION, name="Pantry motion")
    hass.states.async_set(
        MOTION, "off", {"device_class": "motion", "friendly_name": "Pantry motion"}
    )
    freezer.tick(timedelta(seconds=3))
    renamed = await _push(hass, panel)
    assert [source["name"] for source in renamed["sources"]] == ["Pantry motion"]
    assert presence.stats.recorder_reads == reads

    # A new sensor moved into the Area is read, alone.
    _sensor(hass, DOOR_MOTION, "zha", _motion_device(hass, _hall(hass), "door"))
    hass.states.async_set(DOOR_MOTION, "off", {"device_class": "motion"})
    er.async_get(hass).async_update_entity(
        DOOR_MOTION, name="Door motion", area_id=kitchen.id
    )
    freezer.tick(timedelta(seconds=3))
    added = await _push(hass, panel)
    assert [source["entity_id"] for source in added["sources"]] == [
        DOOR_MOTION,
        MOTION,
    ]
    assert added["sources"][0]["behaviour"] == pe.BEHAVIOUR_INSUFFICIENT
    assert presence.stats.recorder_reads == reads + 1
    assert presence.stats.last_read["entities"] == 1


async def test_moving_the_panel_sends_the_new_areas_sources_on_the_same_session(
    recorder_mock: Any,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    """Auto sleep follows the panel's device: its request names no Area."""
    await _kitchen(hass, freezer, hass_admin_user.id)
    hall = _hall(hass)
    _sensor(hass, DOOR_MOTION, "zha", _motion_device(hass, hall, "door"))
    hass.states.async_set(DOOR_MOTION, "off", {"device_class": "motion"})
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, presence={"version": 1}
    )
    assert (await _push(hass, panel))["area"]["name"] == "Kitchen"

    await panel.client.send_json_auto_id(
        {"type": "panel_assistant/area", "session": panel.token, "area_id": hall}
    )
    while (answer := await _receive(panel.client))["type"] != "result":
        _queued(panel).append(answer)
    assert answer["success"], answer

    freezer.tick(timedelta(seconds=3))
    moved = await _push(hass, panel)
    assert moved["area"] == {"id": hall, "name": "Hall"}
    assert [source["entity_id"] for source in moved["sources"]] == [DOOR_MOTION]


def _child_device(
    hass: HomeAssistant, parent: dr.DeviceEntry, name: str
) -> dr.DeviceEntry:
    """A device under another, with no Area of its own (Core 2026.11 on)."""
    child: dr.DeviceEntry = dr.async_get(hass).async_get_or_create_child(
        config_entry_id=parent.config_entry_id,
        identifiers={("zha", name)},
        parent_device_id=parent.id,
    )
    assert child.area_id is None
    return child


@pytest.mark.skipif(
    not hasattr(dr.DeviceRegistry, "async_get_or_create_child"),
    reason="child devices arrived in Core 2026.11",
)
async def test_a_sensor_on_a_child_device_is_in_its_parents_area(
    recorder_mock: Any,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await _kitchen(hass, freezer, hass_admin_user.id)
    hub = _motion_device(
        hass, ar.async_get(hass).async_get_area_by_name("Kitchen").id, "hub"
    )
    _sensor(hass, DOOR_MOTION, "zha", _child_device(hass, hub, "door"))
    hass.states.async_set(
        DOOR_MOTION, "off", {"device_class": "motion", "friendly_name": "Door motion"}
    )
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, presence={"version": 1}
    )

    result = await _push(hass, panel)

    assert [source["entity_id"] for source in result["sources"]] == [
        DOOR_MOTION,
        MOTION,
    ]
    assert result["sources"][0]["area_name"] == "Kitchen"
    picker = await _read(panel, kind="presence_sources")
    door = [
        row for row in picker["result"]["sources"] if row["entity_id"] == DOOR_MOTION
    ]
    assert [row["area_name"] for row in door] == ["Kitchen"]


async def test_a_panel_sees_only_what_its_account_may_read(
    recorder_mock: Any,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    await _kitchen(hass, freezer, hass_read_only_user.id)
    hass_read_only_user.mock_policy({"entities": {"entity_ids": {HELPER: True}}})
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        MANAGED,
        presence={"version": 1, "sources": [MOTION, HELPER]},
    )

    result = await _push(hass, panel)

    assert result["mode"] == "chosen"
    assert [source["entity_id"] for source in result["sources"]] == [HELPER]
    assert result["missing"] == []
    picker = await _read(panel, kind="presence_sources")
    assert [row["entity_id"] for row in picker["result"]["sources"]] == [HELPER]
    history = await _read(
        panel,
        kind="presence_history",
        entity_ids=[MOTION, HELPER],
        start=int((dt_util.utcnow() - timedelta(hours=2)).timestamp() * 1000),
        end=int(dt_util.utcnow().timestamp() * 1000),
    )
    assert list(history["result"]["transitions"]) == [HELPER]


async def test_history_larger_than_a_panel_frame_is_refused_not_sent(
    recorder_mock: Any,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    """A reply over 2 MiB would end the panel's session instead of answering it."""
    await _kitchen(hass, freezer, hass_admin_user.id)
    panel = await _connect(hass, hass_ws_client, hass_access_token, MANAGED)
    end = int(dt_util.utcnow().timestamp() * 1000)
    start = end - 48 * 3_600_000

    async def read(count: int) -> dict[str, Any]:
        changes = [
            (start + at * 1000, "on" if at % 2 else "unavailable")
            for at in range(count)
        ]
        with patch.object(ps, "_changes", return_value={MOTION: changes}):
            return await _read(
                panel,
                kind="presence_history",
                entity_ids=[MOTION],
                start=start,
                end=end,
            )

    fits = await read(80_000)
    refused = await read(90_000)

    assert len(fits["result"]["transitions"][MOTION]) == 80_000
    assert refused["error"]["code"] == "history_limit"


async def test_chosen_sources_name_the_missing_and_restate_mid_session(
    recorder_mock: Any,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await _kitchen(hass, freezer, hass_admin_user.id)
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        MANAGED,
        presence={"version": 1, "sources": [MOTION, "binary_sensor.gone"]},
    )
    chosen = await _push(hass, panel)
    assert chosen["mode"] == "chosen"
    assert [source["entity_id"] for source in chosen["sources"]] == [MOTION]
    assert chosen["missing"] == ["binary_sensor.gone"]

    # Back to the Area: restated on the session, answered by a push.
    reply = await _read_command(panel, {"version": 1})
    assert reply["success"], reply
    area = await _push(hass, panel)
    assert area["mode"] == "area"


async def _read_command(panel: Panel, presence: Any) -> dict[str, Any]:
    command = {
        "type": "panel_assistant/presence",
        "session": panel.token,
        "presence": presence,
    }
    await panel.client.send_json_auto_id(command)
    while (reply := await _receive(panel.client)).get("id") != command["id"]:
        _queued(panel).append(reply)
    return reply


async def test_a_panel_with_no_area_is_told_at_once(
    recorder_mock: Any,
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await _load(hass, hass_admin_user.id)

    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, presence={"version": 1}
    )

    stated = panel.result["presence"]
    assert stated["area"] is None
    assert stated["sources"] == []


async def test_light_history_is_read_once_an_hour_per_sensor(
    recorder_mock: Any,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    now = dt_util.utcnow().replace(second=0, microsecond=0) + MINUTE
    await _load(hass, hass_admin_user.id)
    lux = {"device_class": "illuminance", "unit_of_measurement": "lx"}
    await _set(hass, freezer, now - timedelta(minutes=3), LUX, "10", lux)
    await _set(hass, freezer, now - timedelta(minutes=1, seconds=30), LUX, "30", lux)
    freezer.move_to(now)
    presence = async_get_presence_sources(hass)
    panel = await _connect(hass, hass_ws_client, hass_access_token, MANAGED)

    sources = await _read(panel, kind="lux_sources")
    first = await _read(panel, kind="lux_history", entity_id=LUX)
    second = await _read(panel, kind="lux_history", entity_id=LUX)

    assert [row["entity_id"] for row in sources["result"]["sources"]] == [LUX]
    assert sources["result"]["sources"][0]["lux"] == 30.0
    minutes = first["result"]["minutes"]
    assert [row[5] for row in minutes] == [10.0, 30.0, 30.0]
    assert minutes[1][1] / minutes[1][2] == pytest.approx(20.0)
    assert second["result"] == first["result"]
    assert presence.stats.lux_reads == 1


async def test_time_read_samples_the_current_ha_clock_and_time_zone(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await _load(hass, hass_admin_user.id)
    await hass.config.async_set_time_zone("Asia/Kathmandu")
    panel = await _connect(hass, hass_ws_client, hass_access_token, MANAGED)
    first_ms = int(dt_util.utcnow().timestamp() * 1000)

    first = await _read(panel, kind="time")

    freezer.tick(timedelta(seconds=3, milliseconds=125))
    await hass.config.async_set_time_zone("Pacific/Chatham")
    # A clock near the Unix epoch does not constrain this read.
    second = await _read(panel, kind="time", start=0, end=1)

    assert first["success"], first
    assert first["result"] == {"epoch_ms": first_ms, "time_zone": "Asia/Kathmandu"}
    assert second["success"], second
    assert second["result"] == {
        "epoch_ms": first_ms + 3125,
        "time_zone": "Pacific/Chatham",
    }


@pytest.mark.usefixtures("forced_socket_cleanup")
async def test_time_read_requires_authentication_and_a_current_panel_session(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await _load(hass, hass_admin_user.id)
    panel = await _connect(hass, hass_ws_client, hass_access_token, MANAGED)
    read = {
        "type": "panel_assistant/ha_read",
        "session": panel.token,
        "kind": "time",
    }

    http = await hass_client_no_auth()
    async with http.ws_connect("/api/websocket") as unauthenticated:
        assert (await _receive(unauthenticated))["type"] == "auth_required"
        await unauthenticated.send_json({**read, "id": 1})
        assert (await _receive(unauthenticated))["type"] == "auth_invalid"
        await _assert_closed_by_core(unauthenticated)

    other = await hass_ws_client(hass, hass_access_token)
    foreign = await _send(other, read)
    assert foreign["error"]["code"] == "session_unknown", foreign

    # A new hello ends the first session while its socket is still connected.
    replacement = await _connect(hass, hass_ws_client, hass_access_token, MANAGED)
    ended = await _read(panel, kind="time")
    assert ended["error"]["code"] == "session_unknown", ended
    current = await _read(replacement, kind="time")
    assert current["success"], current


async def test_reads_refuse_another_connection_and_a_long_window(
    recorder_mock: Any,
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await _load(hass, hass_admin_user.id)
    panel = await _connect(hass, hass_ws_client, hass_access_token, MANAGED)
    other = await hass_ws_client(hass, hass_access_token)

    await other.send_json_auto_id(
        {
            "type": "panel_assistant/ha_read",
            "session": panel.token,
            "kind": "lux_sources",
        }
    )
    refused = await _receive(other)
    end = int(dt_util.utcnow().timestamp() * 1000)
    too_long = await _read(
        panel,
        kind="presence_history",
        entity_ids=[MOTION],
        start=end - 50 * 3_600_000,
        end=end,
    )

    # A panel clock five minutes ahead reads up to Home Assistant's now.
    ahead = await _read(
        panel,
        kind="presence_history",
        entity_ids=[MOTION],
        start=end - 3_600_000,
        end=end + 300_000,
    )

    assert refused["error"]["code"] == "session_unknown"
    assert too_long["error"]["code"] == "invalid_value"
    assert ahead["success"], ahead
    assert ahead["result"]["end"] < end + 300_000


async def test_evidence_is_read_again_daily_however_busy_the_registry(
    recorder_mock: Any,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A day shortened to 25 s, inside one 30 s poll of a test panel that
    # answers none, so its session outlives the "day".
    monkeypatch.setattr(ps, "EVIDENCE_MAX_AGE", timedelta(seconds=25))
    await _kitchen(hass, freezer, hass_admin_user.id)
    presence = async_get_presence_sources(hass)
    await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        [c for c in MANAGED if c != "management"],
        presence={"version": 1},
    )
    await _settled(hass, lambda: presence.stats.recorder_reads == 1)
    assert presence.stats.recorder_reads == 1

    # Registry changes through the "day" re-work the result in memory only,
    # and never push the next read back.
    for step in range(1, 4):
        ar.async_get(hass).async_create(f"Room {step}")
        freezer.tick(timedelta(seconds=5))
        async_fire_time_changed(hass)
        await _settled(hass, lambda n=step: presence.stats.evaluations == 1 + n)
    assert presence.stats.evaluations == 4
    assert presence.stats.recorder_reads == 1

    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    await _settled(hass, lambda: presence.stats.recorder_reads == 2)
    assert presence.stats.recorder_reads == 2


async def test_a_failed_read_is_retried_and_never_replaces_a_good_result(
    recorder_mock: Any,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A retry after 10 s and a "day" of 25 s, inside one 30 s poll of a test
    # panel that answers none.
    monkeypatch.setattr(ps, "RETRY_BASE", 10.0)
    monkeypatch.setattr(ps, "EVIDENCE_MAX_AGE", timedelta(seconds=25))
    await _kitchen(hass, freezer, hass_admin_user.id)
    presence = async_get_presence_sources(hass)
    unmanaged = [c for c in MANAGED if c != "management"]
    broken = patch(
        "homeassistant.components.recorder.history.get_significant_states",
        side_effect=OSError("database is locked"),
    )

    async def hello(held: str | None = None) -> dict[str, Any]:
        panel = await _connect(
            hass,
            hass_ws_client,
            hass_access_token,
            unmanaged,
            presence={"version": 1, "held": held},
        )
        stated: dict[str, Any] = panel.result["presence"]
        return stated

    # The first read fails: a panel is told, with no sources.
    with broken:
        await hello()
        await _settled(hass, lambda: presence.stats.failures == 1)
        failed = await hello()
        # The second hello's own registry changes are worked out (and fail)
        # here, so nothing but the retry is left to read later.
        freezer.tick(timedelta(seconds=3))
        async_fire_time_changed(hass)
        await _settled(hass, lambda: presence.stats.failures == 2)
    assert failed["failure"] == "history_transport"
    assert failed["sources"] == []

    # The retry, backed off to 20 s, reads by itself, and nothing reads
    # before it; a panel then gets its sources.
    freezer.tick(timedelta(seconds=17))
    async_fire_time_changed(hass)
    await _settled(hass)
    assert presence.stats.recorder_reads == 0
    freezer.tick(timedelta(seconds=4))
    async_fire_time_changed(hass)
    await _settled(hass, lambda: presence.stats.recorder_reads == 1)
    good = await hello()
    assert good["failure"] is None
    assert [source["entity_id"] for source in good["sources"]] == [MOTION]

    # A failed daily read keeps that result: a panel holding it is told it
    # is current.
    with broken:
        freezer.tick(timedelta(seconds=26))
        async_fire_time_changed(hass)
        await _settled(hass, lambda: presence.stats.failures == 3)
        again = await hello(good["digest"])
    assert presence.stats.failures == 3
    assert again == {"version": 1, "digest": good["digest"]}


async def test_history_keeps_the_millisecond_home_assistant_recorded(
    recorder_mock: Any,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    now = dt_util.utcnow().replace(microsecond=0)
    await _load(hass, hass_admin_user.id)
    at = now - timedelta(minutes=10) + timedelta(milliseconds=201)
    await _set(hass, freezer, at, MOTION, "on", {"device_class": "motion"})
    freezer.move_to(now)
    panel = await _connect(hass, hass_ws_client, hass_access_token, MANAGED)
    start = int((now - timedelta(minutes=20)).timestamp() * 1000)

    read = await _read(
        panel,
        kind="presence_history",
        entity_ids=[MOTION],
        start=start,
        end=int(now.timestamp() * 1000),
    )

    assert read["result"]["transitions"][MOTION] == [
        [int(at.timestamp()) * 1000 + 201, "on"]
    ]


async def test_a_database_still_starting_is_waited_for_not_reported(
    recorder_mock: Any,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _kitchen(hass, freezer, hass_admin_user.id)
    presence = async_get_presence_sources(hass)
    starting: asyncio.Future[bool] = hass.loop.create_future()
    monkeypatch.setattr(recorder_mock, "async_db_ready", starting)
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, presence={"version": 1}
    )
    await _settled(hass)
    assert presence.stats.failures == 0
    assert presence.stats.recorder_reads == 0

    starting.set_result(True)
    result = await _push(hass, panel)

    assert result["failure"] is None
    assert [source["entity_id"] for source in result["sources"]] == [MOTION]


def test_an_unreadable_offer_field_never_costs_the_hello() -> None:
    sources = [f"binary_sensor.room_{n:02d}" for n in range(20)]

    assert presence_offer({"version": 2}) is None
    assert presence_offer("presence") is None
    assert presence_offer(
        {
            "version": 1,
            "area": "Kitchen\x00",
            "sources": [*sources, "sensor.light", 7, "binary_sensor.room_00"],
            "held": "not-a-digest",
        }
    ) == {"area": None, "sources": tuple(sources[:16]), "held": None}
    assert presence_offer({"version": 1, "area": "  Hall ", "held": "a" * 32}) == {
        "area": "Hall",
        "sources": (),
        "held": "a" * 32,
    }


async def test_a_request_restated_while_its_old_result_is_refused_is_sent(
    recorder_mock: Any,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await _kitchen(hass, freezer, hass_admin_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, presence={"version": 1}
    )
    # The Area result is on its way when the owner chooses a source instead.
    while True:
        message = await _receive(panel.client)
        if message.get("type") != "event":
            continue
        event = message["event"]
        if event["op"] == "presence.update":
            break
        await panel.reply(event, "refused", code="unknown_command")
    assert event["args"]["presence"]["mode"] == "area"
    reply = await _read_command(panel, {"version": 1, "sources": [MOTION]})
    assert reply["success"], reply
    # The panel refuses the old request's result; the new one follows.
    await panel.reply(event, "refused", code="invalid_value")

    chosen = await _push(hass, panel)

    assert chosen["mode"] == "chosen"
    assert [source["entity_id"] for source in chosen["sources"]] == [MOTION]


async def test_a_key_reusing_older_evidence_refreshes_when_that_evidence_is_due(
    recorder_mock: Any,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A "day" of 25 s, inside one 30 s poll of a test panel that answers none.
    monkeypatch.setattr(ps, "EVIDENCE_MAX_AGE", timedelta(seconds=25))
    await _kitchen(hass, freezer, hass_admin_user.id)
    presence = async_get_presence_sources(hass)
    unmanaged = [c for c in MANAGED if c != "management"]
    await _connect(
        hass, hass_ws_client, hass_access_token, unmanaged, presence={"version": 1}
    )
    await _settled(hass, lambda: presence.stats.recorder_reads == 1)

    # 15 s later the panel chooses the same sensor: a new key, whose evidence
    # is the Area key's, already 15 s old.
    freezer.tick(timedelta(seconds=15))
    async_fire_time_changed(hass)
    await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        unmanaged,
        presence={"version": 1, "sources": [MOTION]},
    )
    await _settled(hass, lambda: presence.stats.evaluations >= 2)
    assert presence.stats.recorder_reads == 1

    # It is read again when that evidence is a "day" old, not a day after
    # the new key first used it.
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    await _settled(hass, lambda: presence.stats.recorder_reads == 2)
    assert presence.stats.recorder_reads == 2


async def test_a_source_back_from_a_restart_is_selected_at_once(
    recorder_mock: Any,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await _kitchen(hass, freezer, hass_admin_user.id)
    presence = async_get_presence_sources(hass)
    attributes = {"device_class": "motion", "friendly_name": "Kitchen motion"}
    # Still starting up when the panel connects: known, but not yet on or off.
    hass.states.async_set(MOTION, "unknown", attributes)
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, presence={"version": 1}
    )
    first = await _push(hass, panel)
    assert [s["available"] for s in first["sources"]] == [False]
    # Let the registry changes of the panel's own hello be worked out first,
    # so only the sensor's return is left to start another evaluation.
    freezer.tick(timedelta(seconds=3))
    async_fire_time_changed(hass)
    await _settled(hass)

    hass.states.async_set(MOTION, "off", attributes)
    freezer.tick(timedelta(seconds=3))
    async_fire_time_changed(hass)
    back = await _push(hass, panel)

    assert [s["available"] for s in back["sources"]] == [True]
    assert presence.stats.recorder_reads == 1

    # A sensor that joins the Area while still starting is followed too.
    door = {"device_class": "motion", "friendly_name": "Door"}
    _sensor(hass, DOOR_MOTION, "zha", _motion_device(hass, _hall(hass), "door"))
    hass.states.async_set(DOOR_MOTION, "unavailable", door)
    er.async_get(hass).async_update_entity(
        DOOR_MOTION, name=door["friendly_name"], area_id=back["area"]["id"]
    )
    freezer.tick(timedelta(seconds=3))
    async_fire_time_changed(hass)
    joined = await _push(hass, panel)
    assert [(s["entity_id"], s["available"]) for s in joined["sources"]] == [
        (DOOR_MOTION, False),
        (MOTION, True),
    ]
    freezer.tick(timedelta(seconds=3))
    async_fire_time_changed(hass)
    await _settled(hass)
    hass.states.async_set(DOOR_MOTION, "off", door)
    freezer.tick(timedelta(seconds=3))
    async_fire_time_changed(hass)
    ready = await _push(hass, panel)
    assert [s["available"] for s in ready["sources"]] == [True, True]


async def test_an_enabled_sensor_whose_first_state_comes_late_is_sent(
    recorder_mock: Any,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    _, kitchen = await _kitchen(hass, freezer, hass_admin_user.id)
    _sensor(hass, DOOR_MOTION, "zha", _motion_device(hass, kitchen.id, "door"))
    entities = er.async_get(hass)
    entities.async_update_entity(
        DOOR_MOTION,
        disabled_by=er.RegistryEntryDisabler.USER,
        original_device_class="motion",
    )
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, presence={"version": 1}
    )
    first = await _push(hass, panel)
    assert [source["entity_id"] for source in first["sources"]] == [MOTION]

    # Enabled: Home Assistant reloads its integration only 30 s later, so the
    # registry's quiet period passes before the sensor has any state. A newer
    # Core writes it as unavailable at once, which is sent first.
    entities.async_update_entity(DOOR_MOTION, disabled_by=None)
    freezer.tick(timedelta(seconds=3))
    async_fire_time_changed(hass)
    await _settled(hass)

    hass.states.async_set(
        DOOR_MOTION, "off", {"device_class": "motion", "friendly_name": "Door"}
    )
    freezer.tick(timedelta(seconds=3))
    async_fire_time_changed(hass)
    await _settled(hass)
    sent: list[list[tuple[str, bool]]] = []
    # This read is always answered, so a push that never came cannot hang here.
    while (await _read(panel, kind="time")) and _queued(panel):
        update = await _push(hass, panel)
        sent.append([(s["entity_id"], s["available"]) for s in update["sources"]])

    assert sent[-1:] == [[(DOOR_MOTION, True), (MOTION, True)]]
