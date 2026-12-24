"""How many rows the recorder stores for the measurements a panel repeats."""

from collections.abc import AsyncGenerator, Iterable
from datetime import timedelta
from itertools import pairwise
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder.db_schema import States, StatesMeta
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers.recorder import session_scope
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.panel_assistant.contract import CONTRACT

from .test_entity_filter_volume import (  # noqa: F401
    _recorder_annotations_resolve,
    mock_recorder_before_hass,
)
from .test_native import (
    _native_entries,
    _past_reconnect_grace,
    _report,
    _session,
)
from .test_native import native as native
from .test_transport import DID, WsClientFactory, _send
from .test_transport_contract import CHANNEL_DESCRIPTORS

MINUTE = timedelta(minutes=1)
# Every measurement the app asks Home Assistant to keep recording while it does
# not move, a plausible reading, and the smallest move that is worth a new row.
MEASUREMENTS: dict[str, tuple[float, float]] = {
    "diag_cpu": (40, 5),
    "diag_memory": (60, 3),
    "diag_soc_temp": (48.5, 0.5),
    "diag_wifi_rssi": (-60, 3),
    "diag_wifi_outages_24h": (2, 1),
    "illuminance": (120, 1),
    "proximity_level": (30, 4),
    "room_temp": (21.4, 0.2),
    "room_humidity": (45, 1),
    "temperature": (21.1, 0.1),
    "humidity": (45, 1),
}
# Measurements where every change is recorded: they have no small change.
ANY_CHANGE = ("diag_wifi_outages_24h", "illuminance")

# Every sensor attribute the panel reports, and whether its change alone stores
# a row at once. The others are stored with the next row, or within the hour.
ROW = True
HOURLY = False
SENSOR_ATTRIBUTES: dict[str, dict[str, bool]] = {
    "diag_wifi_outages_24h": {"is_lower_bound": ROW},
    "storage_health": {
        "auto_vacuum": ROW,
        "checked_at_epoch_seconds": HOURLY,
        "database_files_bytes": HOURLY,
        "database_sidecar_bytes": HOURLY,
        "failure_category": ROW,
        "failure_operation": ROW,
        "freelist_count": HOURLY,
        "main_database_bytes": HOURLY,
        "page_count": HOURLY,
        "page_size_bytes": ROW,
        "quick_check": ROW,
        "schema_version": ROW,
        "storage_pressure": ROW,
        "total_bytes": ROW,
        "usable_bytes": HOURLY,
        "used_percent": HOURLY,
        "wal_bytes": HOURLY,
    },
    "zigbee_gateway_health": {
        "containment_result": ROW,
        "firmware": ROW,
        "gateway_cpu_percent": HOURLY,
        "gateway_layout": ROW,
        "gateway_package_version": ROW,
        "guard_cpu_percent": HOURLY,
        "joined": ROW,
        "product_version": ROW,
        "recursive_watchdog_assignment": ROW,
        "restart_count_10m": ROW,
        "role": ROW,
    },
}
# One day of rows for a panel that shares every measurement: a refresh each five
# minutes for eleven of them, the hourly details, and room for real moves.
DAILY_ROW_LIMIT = 3_500


class Panel:
    """One connected panel, its clock, and what the recorder stored for it."""

    def __init__(
        self,
        hass: HomeAssistant,
        recorder: Any,
        entry: MockConfigEntry,
        clock: FrozenDateTimeFactory,
        connect: Any,
    ) -> None:
        self.hass = hass
        self.recorder = recorder
        self.entry = entry
        self.clock = clock
        # The panel's login is only valid from the present, so the clock starts there.
        self.start = dt_util.utcnow()
        self.connect = connect
        self.client: Any = None
        self.token = ""

    async def open(self, channels: Iterable[str] = MEASUREMENTS) -> None:
        """Connect as the app does, describing these channels."""
        self.client = await self.connect()
        self.token = await _session(
            self.client,
            [
                descriptor | {"enabled_default": True}
                for descriptor in CHANNEL_DESCRIPTORS
                if descriptor["channel"] in channels
            ],
        )

    async def sync(self, observations: list[dict[str, Any]]) -> None:
        for sync, items in (("full_begin", observations), ("full_end", [])):
            await self.report(items, sync)
        await self.hass.async_block_till_done()

    async def report(
        self, observations: list[dict[str, Any]], sync: str = "delta"
    ) -> None:
        response = await _send(self.client, _report(self.token, sync, observations))
        assert response["success"], response
        assert response["result"]["rejected"] == []

    async def rows(self, channel: str) -> list[tuple[str, float]]:
        """Return the states stored since a measurement's first sync, and when."""
        await async_wait_recording_done(self.hass)
        entity_id = _native_entries(self.hass, self.entry.entry_id)[
            f"{DID}_{channel}"
        ].entity_id
        with session_scope(session=self.recorder.get_session()) as session:
            rows = [
                (state, (stored - self.start.timestamp()) / 60)
                for state, stored in session.query(States.state, States.last_updated_ts)
                .join(StatesMeta, States.metadata_id == StatesMeta.metadata_id)
                .filter(StatesMeta.entity_id == entity_id)
                .order_by(States.state_id)
            ]
        # The entity is added while the panel's first sync is still open.
        assert rows[0][0] == STATE_UNAVAILABLE
        return rows[1:]


def _known(channel: str, value: float) -> dict[str, Any]:
    return {"channel": channel, "state": "known", "value": value}


def _options(channel: str) -> list[str]:
    options: list[str] = next(
        item["options"] for item in CHANNEL_DESCRIPTORS if item["channel"] == channel
    )
    return options


@pytest.fixture
async def panel(
    recorder_mock: Any,
    hass: HomeAssistant,
    native: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> AsyncGenerator[Panel]:
    """Connect a panel whose measurements all have their first reading."""
    freezer.move_to(dt_util.utcnow())
    connected = Panel(
        hass,
        recorder_mock,
        native,
        freezer,
        lambda: hass_ws_client(hass, hass_read_only_access_token),
    )
    await connected.open()
    await connected.sync(
        [_known(channel, value) for channel, (value, _) in MEASUREMENTS.items()]
    )
    yield connected
    await connected.client.close()


def test_the_app_repeats_exactly_these_measurements() -> None:
    """The app's own hello names the measurements this history rule is for."""
    assert {
        descriptor["channel"]
        for descriptor in CHANNEL_DESCRIPTORS
        if descriptor["force_update"]
    } == set(MEASUREMENTS)


async def test_a_measurement_that_does_not_move_stores_a_row_every_five_minutes(
    panel: Panel,
) -> None:
    """An app that sends every reading twice a minute costs no extra rows."""
    readings = [_known(channel, value) for channel, (value, _) in MEASUREMENTS.items()]
    for minute in range(1, 61):
        panel.clock.move_to(panel.start + minute * MINUTE)
        await panel.report(readings)
        panel.clock.tick(0.05)
        await panel.report(readings)
    for channel in MEASUREMENTS:
        stored = [round(when) for _, when in await panel.rows(channel)]
        assert stored == list(range(0, 61, 5)), channel


async def test_a_small_move_waits_and_a_real_one_is_stored_at_once(
    panel: Panel,
) -> None:
    """A slow drift is stored once it adds up to a real move, and not before."""
    moving = {
        channel: reading
        for channel, reading in MEASUREMENTS.items()
        if channel not in ANY_CHANGE
    }
    for minute, share in ((1, 0.4), (2, 0.8), (3, 1.0), (4, 0.4), (5, 0)):
        panel.clock.move_to(panel.start + minute * MINUTE)
        await panel.report(
            [
                _known(channel, round(value + limit * share, 2))
                for channel, (value, limit) in moving.items()
            ]
        )
    for channel, (value, limit) in moving.items():
        rows = await panel.rows(channel)
        assert [(float(state), round(when)) for state, when in rows] == [
            (value, 0),
            (round(value + limit, 2), 3),
            (value, 5),
        ], channel


async def test_light_and_outage_counts_are_stored_whenever_they_change(
    panel: Panel,
) -> None:
    for minute in (1, 2, 3):
        panel.clock.move_to(panel.start + minute * MINUTE)
        await panel.report(
            [
                _known(channel, MEASUREMENTS[channel][0] + minute)
                for channel in ANY_CHANGE
            ]
        )
    for channel in ANY_CHANGE:
        assert len(await panel.rows(channel)) == 4, channel


async def test_history_is_never_silent_while_small_moves_are_ignored(
    panel: Panel,
) -> None:
    """Issue #135: six minutes never pass without a row, whatever the readings do."""
    for minute in range(1, 61):
        panel.clock.move_to(
            panel.start + minute * MINUTE + timedelta(seconds=minute % 3)
        )
        await panel.report(
            [
                _known(channel, round(value + (minute % 2) * limit * 0.4, 2))
                # Not in the catalogue, so not shown, and so not news either.
                | {"attributes": {"from_a_later_app": minute}}
                for channel, (value, limit) in MEASUREMENTS.items()
                if channel not in ANY_CHANGE
            ]
        )
    for channel, (value, _) in MEASUREMENTS.items():
        if channel in ANY_CHANGE:
            continue
        rows = await panel.rows(channel)
        times = [when for _, when in rows] + [60]
        gaps = [later - earlier for earlier, later in pairwise(times)]
        assert max(gaps) < 5.5, channel
        assert len(rows) <= 13, channel
        # The value stays put too: a refresh never walks the baseline along.
        assert {float(state) for state, _ in rows} == {value}, channel


async def test_a_measurement_without_a_reading_is_stored_once(panel: Panel) -> None:
    """Nothing is learnt from storing "unknown" again, so it is never repeated."""
    for minute in range(1, 21):
        panel.clock.move_to(panel.start + minute * MINUTE)
        await panel.report(
            [
                {"channel": channel, "state": "unknown", "reason": "not_shared"}
                for channel in MEASUREMENTS
            ]
        )
    for channel, (value, _) in MEASUREMENTS.items():
        assert [
            state if state == STATE_UNKNOWN else float(state)
            for state, _ in await panel.rows(channel)
        ] == [value, STATE_UNKNOWN], channel


async def test_a_reconnect_stores_nothing_new(panel: Panel) -> None:
    """A panel whose connection drops and returns repeats no history."""
    for minute in (1, 2, 3):
        panel.clock.move_to(panel.start + minute * MINUTE)
        await panel.client.close()
        await panel.hass.async_block_till_done()
        await panel.open()
        await panel.sync(
            [
                _known(channel, round(value + limit * 0.4, 2))
                for channel, (value, limit) in MEASUREMENTS.items()
                if channel not in ANY_CHANGE
            ]
        )
    for channel in MEASUREMENTS:
        if channel not in ANY_CHANGE:
            assert len(await panel.rows(channel)) == 1, channel


async def test_the_first_reading_after_a_gap_is_shown_as_it_is(panel: Panel) -> None:
    """A value held from before a panel went away never stands in for a new one."""
    await panel.client.close()
    await _past_reconnect_grace(panel.hass)
    panel.clock.move_to(panel.start + 10 * MINUTE)
    await panel.open()
    await panel.sync([_known("diag_cpu", 41)])
    assert [state for state, _ in await panel.rows("diag_cpu")] == [
        "40",
        STATE_UNAVAILABLE,
        "41",
    ]


async def test_a_server_clock_set_back_does_not_silence_history(panel: Panel) -> None:
    panel.clock.move_to(panel.start - timedelta(hours=3))
    await panel.report([_known("diag_cpu", 40)])
    assert len(await panel.rows("diag_cpu")) == 2


def test_every_reported_sensor_attribute_has_a_history_decision() -> None:
    """A new attribute that moves by itself could store a row a minute."""
    assert {
        entry["channel"]: set(entry["attributes"])
        for entry in CONTRACT["channels"]
        if entry["platform"] == "sensor" and entry["attributes"]
    } == {channel: set(names) for channel, names in SENSOR_ATTRIBUTES.items()}


async def test_only_attributes_that_say_something_new_store_a_row(
    panel: Panel,
) -> None:
    """Counters that creep are stored with the next row, or within the hour."""
    values = {
        channel: _options(channel)[0]
        for channel in ("storage_health", "zigbee_gateway_health")
    }
    await panel.client.close()
    await panel.open(values)
    shown = {
        channel: dict.fromkeys(SENSOR_ATTRIBUTES[channel], 1) for channel in values
    }

    def report() -> list[dict[str, Any]]:
        return [
            _known(channel, value) | {"attributes": dict(shown[channel])}
            for channel, value in values.items()
        ]

    await panel.sync(report())
    now = panel.start
    for channel in values:
        for name, worth_a_row in SENSOR_ATTRIBUTES[channel].items():
            before = len(await panel.rows(channel))
            shown[channel][name] += 1
            now += timedelta(seconds=10)
            panel.clock.move_to(now)
            await panel.report(report())
            stored = len(await panel.rows(channel)) - before
            assert stored == worth_a_row, (channel, name)

    # Nothing is withheld for longer than an hour.
    for channel in values:
        name = next(n for n, row in SENSOR_ATTRIBUTES[channel].items() if not row)
        shown[channel][name] += 1
    before = {channel: len(await panel.rows(channel)) for channel in values}
    now += timedelta(hours=1, seconds=1)
    panel.clock.move_to(now)
    await panel.report(report())
    for channel in values:
        assert len(await panel.rows(channel)) == before[channel] + 1, channel


async def test_a_panel_stays_within_its_daily_row_limit(panel: Panel) -> None:
    """Four hours of an app that sends every reading twice, scaled to a day."""
    hours = 4
    details = ("storage_health", "zigbee_gateway_health")
    await panel.client.close()
    await panel.open([*MEASUREMENTS, *details])

    def readings(minute: int) -> list[dict[str, Any]]:
        noise = (minute * 7 % 5 - 2) / 5
        return [
            *(
                _known(channel, value)
                if channel in ANY_CHANGE
                else _known(channel, round(value + limit * noise, 2))
                for channel, (value, limit) in MEASUREMENTS.items()
            ),
            *(
                _known(channel, _options(channel)[0])
                | {
                    "attributes": {
                        name: 1 if worth_a_row else minute
                        for name, worth_a_row in SENSOR_ATTRIBUTES[channel].items()
                    }
                }
                for channel in details
            ),
        ]

    await panel.sync(readings(0))
    for minute in range(1, hours * 60 + 1):
        panel.clock.move_to(panel.start + minute * MINUTE)
        await panel.report(readings(minute))
        panel.clock.tick(0.05)
        await panel.report(readings(minute))
    stored = {c: len(await panel.rows(c)) for c in (*MEASUREMENTS, *details)}
    assert sum(stored.values()) * 24 / hours <= DAILY_ROW_LIMIT, stored
