"""Property tests for the sensor platform's pure entity logic.

Covers custom_components/panel_assistant/sensor.py: the native sensor's device
class, options, unit and value rules, the available-storage sensor's value,
attributes and unrecorded-attribute list, the status sensor's availability and
attributes, and the version sensor's value. Entities are built without Home
Assistant, with plain fakes for the coordinator and the storage history.
"""

from datetime import UTC, datetime
from types import SimpleNamespace

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from hypothesis import example, given
from hypothesis import strategies as st

from custom_components.panel_assistant.build import INTEGRATION_BUILD
from custom_components.panel_assistant.const import INTEGRATION_VERSION
from custom_components.panel_assistant.device import version_with_build
from custom_components.panel_assistant.history import FREE_SPACE_STEP
from custom_components.panel_assistant.panel_storage import (
    STORAGE_CATEGORIES,
    CounterBaseline,
    StorageHistory,
    StorageUsage,
    storage_timestamp,
)
from custom_components.panel_assistant.sensor import (
    HaPaneldStatusSensor,
    NativeSensor,
    PanelAssistantVersionSensor,
    PanelAvailableStorageSensor,
)
from tests.device_info_helpers import device_info_fields

_BYTES = st.one_of(st.none(), st.integers(0, 2**40))
_MS = st.integers(1, 4_000_000_000_000)


class _Native(NativeSensor):
    """A native sensor whose descriptor and reading are set directly."""

    descriptor = property(lambda self: self._d)
    reported_value = property(lambda self: self._v)


def _native(descriptor, value=None):
    sensor = object.__new__(_Native)
    sensor._d = descriptor
    sensor._v = value
    return sensor


_CLASS_CODES = st.one_of(
    st.none(),
    st.sampled_from([c.value for c in SensorDeviceClass]),
    st.text(max_size=8),
)
_STATE_CODES = st.one_of(
    st.none(),
    st.sampled_from([c.value for c in SensorStateClass]),
    st.text(max_size=8),
)


@given(
    options=st.one_of(st.none(), st.lists(st.text(min_size=1, max_size=6), max_size=5)),
    code=_CLASS_CODES,
)
def test_declared_options_make_an_enum_and_are_copied(options, code):
    """Declared options make an enum sensor and are returned as a fresh list.

    Promised by NativeSensor.device_class and NativeSensor.options docstrings.
    """
    sensor = _native({"options": options, "device_class": code})
    if options is not None:
        assert sensor.device_class is SensorDeviceClass.ENUM
        assert sensor.options == list(options)
        assert sensor.options is not options
    else:
        assert sensor.options is None
        known = {c.value for c in SensorDeviceClass}
        assert (sensor.device_class is None) == (code is None or code not in known)
        if code in known:
            assert sensor.device_class == code


@given(
    code=_STATE_CODES,
    unit=st.one_of(st.none(), st.text(max_size=5)),
)
def test_state_class_and_unit_follow_the_descriptor(code, unit):
    """State class and unit come straight from the descriptor.

    Promised by the NativeSensor.state_class and native_unit_of_measurement
    docstrings; an unknown state class code is None.
    """
    sensor = _native({"state_class": code, "unit": unit})
    known = {c.value for c in SensorStateClass}
    assert (sensor.state_class is None) == (code is None or code not in known)
    assert sensor.native_unit_of_measurement == unit


@given(
    moment=st.datetimes(
        min_value=datetime(1971, 1, 1),
        max_value=datetime(2100, 1, 1),
        timezones=st.just(UTC),
    )
)
def test_timestamp_sensor_parses_declared_timestamps(moment):
    """A declared timestamp sensor reports the parsed datetime.

    Promised by the NativeSensor.native_value docstring.
    """
    sensor = _native({"options": None, "device_class": "timestamp"}, moment.isoformat())
    assert sensor.native_value == moment


@given(
    value=st.one_of(st.none(), st.integers(), st.floats(allow_nan=False), st.text()),
    code=st.sampled_from([None, "temperature", "battery", "enum"]),
)
def test_other_sensors_report_the_value_unchanged(value, code):
    """A sensor that is not a timestamp reports the reading as it is.

    Promised by the NativeSensor.native_value docstring.
    """
    sensor = _native({"options": None, "device_class": code}, value)
    assert sensor.native_value == value


def test_missing_timestamp_reading_stays_none():
    """No reading is None even for a timestamp sensor, never a parse error.

    Promised by the NativeSensor.native_value guard on None values.
    """
    sensor = _native({"options": None, "device_class": "timestamp"}, None)
    assert sensor.native_value is None


class _Storage(PanelAvailableStorageSensor):
    """The storage sensor with its history supplied directly."""

    history = property(lambda self: self._history)


@st.composite
def _usage(draw):
    return StorageUsage(
        measured_at_ms=draw(_MS),
        available_bytes=draw(_BYTES),
        total_bytes=draw(_BYTES),
        categories={key: draw(_BYTES) for key in STORAGE_CATEGORIES},
    )


_HEALTH = st.one_of(
    st.none(),
    st.fixed_dictionaries(
        {},
        optional={
            "state": st.sampled_from(["ok", "database_failure", "warning", "x"]),
            "pressure_state": st.sampled_from(["ok", "warning", "critical", "x"]),
            "checked_at": st.one_of(_MS, st.none(), st.text(max_size=3)),
        },
    ),
)


def _storage_sensor(history, reported, data=None):
    sensor = object.__new__(_Storage)
    sensor._history = history
    sensor.coordinator = SimpleNamespace(reported_storage_usage=reported, data=data)
    return sensor


def _history(latest, baseline=None):
    baseline = baseline or latest
    starts = {
        key: CounterBaseline(0, baseline.measured_at_ms, baseline.total_bytes)
        for key in ("available", *STORAGE_CATEGORIES)
    }
    return StorageHistory(baseline, latest, starts)


@given(latest=_usage(), other=_usage(), use_latest=st.booleans())
def test_storage_value_only_while_latest_is_reported(latest, other, use_latest):
    """Free space, to the nearest step, is the state only while it is reported.

    Promised by PanelAvailableStorageSensor.native_value; current_report and the
    last-reported attribute agree with it in extra_state_attributes.
    """
    reported = latest if use_latest else other
    sensor = _storage_sensor(_history(latest), reported)
    live = latest == reported
    if live and latest.available_bytes is not None:
        assert sensor.native_value % FREE_SPACE_STEP == 0
        assert abs(sensor.native_value - latest.available_bytes) <= FREE_SPACE_STEP / 2
    else:
        assert sensor.native_value is None
    attributes = sensor.extra_state_attributes
    assert attributes["current_report"] is live
    assert ("last_reported_available_bytes" in attributes) is (not live)
    assert attributes["total_bytes"] == latest.total_bytes
    assert attributes["measured_at"] == storage_timestamp(latest.measured_at_ms)


def test_storage_without_history_is_empty():
    """No history means no value and no attributes.

    Promised by PanelAvailableStorageSensor.native_value and
    extra_state_attributes.
    """
    sensor = _storage_sensor(None, None)
    assert sensor.native_value is None
    assert sensor.extra_state_attributes == {}


@given(latest=_usage(), baseline=_usage(), health=_HEALTH, live=st.booleans())
def test_storage_attributes_that_move_with_time_are_unrecorded(
    latest, baseline, health, live
):
    """Every attribute that moves with a sample's time is left out of the recorder.

    Promised by the _unrecorded_attributes comment in PanelAvailableStorageSensor:
    the breakdown and its times move per sample, the recorder keeps only free space.
    """
    status = SimpleNamespace(storage_health=health)
    data = SimpleNamespace(status=status)
    sensor = _storage_sensor(_history(latest, baseline), latest if live else None, data)
    unrecorded = PanelAvailableStorageSensor._unrecorded_attributes
    attributes = sensor.extra_state_attributes
    for key in attributes:
        moving = (
            key in {"measured_at", "baseline_at", "health_checked_at"}
            or key.endswith(("_change_bytes", "_baseline_at"))
            or key in {f"{c}_bytes" for c in STORAGE_CATEGORIES}
        )
        if moving:
            assert key in unrecorded, key
    for key in ("current_report", "total_bytes", "owner_action"):
        assert key not in unrecorded


@example(
    latest=StorageUsage(1, 1, 2, {}),
    health={"state": "ok", "pressure_state": "warning"},
    live=True,
)
@example(
    latest=StorageUsage(1, 1, 2, {}),
    health={"state": "warning"},
    live=True,
)
@given(latest=_usage(), health=_HEALTH, live=st.booleans())
def test_owner_action_follows_health_only_for_the_live_report(latest, health, live):
    """An owner action is offered from the live health report and never a stale one.

    Promised by PanelAvailableStorageSensor.extra_state_attributes: a database
    failure wins, warning or critical pressure asks for review, otherwise none.
    """
    data = SimpleNamespace(status=SimpleNamespace(storage_health=health))
    sensor = _storage_sensor(_history(latest), latest if live else None, data)
    action = sensor.extra_state_attributes.get("owner_action")
    if not live or health is None:
        assert action is None
        return
    state = health.get("state")
    pressure = health.get("pressure_state", state)
    if state == "database_failure":
        assert action == "database_failure"
    elif pressure in ("warning", "critical"):
        assert action == "review_pressure"
    else:
        assert action is None


@given(latest=_usage())
def test_storage_available_with_any_history(latest):
    """The storage sensor is available whenever a history exists.

    Promised by PanelAvailableStorageSensor.available.
    """
    assert _storage_sensor(_history(latest), None).available
    assert not _storage_sensor(None, None).available


def _status_sensor(**fields):
    sensor = object.__new__(HaPaneldStatusSensor)
    sensor._entry_id = "entry"
    sensor.coordinator = SimpleNamespace(**fields)
    return sensor


_NOTICE = st.one_of(
    st.none(),
    st.builds(
        SimpleNamespace,
        scope=st.text(max_size=4),
        reason=st.text(max_size=4),
        expected_back_ms=st.one_of(st.none(), st.integers(0, 10**9)),
    ),
)


@given(
    available=st.booleans(),
    reachable=st.booleans(),
    connected=st.booleans(),
    notice=_NOTICE,
    build=st.text(max_size=4),
    has_data=st.booleans(),
)
def test_status_availability_and_attributes(
    available, reachable, connected, notice, build, has_data
):
    """Status stays available for a restart notice and reports both halves.

    Promised by HaPaneldStatusSensor.available and extra_state_attributes:
    reachable and connected always appear, notice fields only with a notice,
    and health fields only when a snapshot exists.
    """
    data = (
        SimpleNamespace(
            health=SimpleNamespace(build=build, config_hash="h", ha_state="s"),
            status=None,
        )
        if has_data
        else None
    )
    sensor = _status_sensor(
        available=available,
        restart_notice=notice,
        reachable=reachable,
        connected=connected,
        data=data,
        hass=SimpleNamespace(data={}),
    )
    assert sensor.available is (available or notice is not None)
    attributes = sensor.extra_state_attributes
    assert attributes["reachable"] is reachable
    assert attributes["connected"] is connected
    assert ("reason" in attributes) is (notice is not None)
    assert ("scope" in attributes) is (notice is not None)
    assert ("expected_back_ms" in attributes) is (notice is not None)
    assert ("build" in attributes) is has_data
    if has_data:
        # No status and no frontend floor read: the renderer is never "below".
        assert attributes["renderer_floor"] == "unknown"
    if notice is not None:
        assert attributes["scope"] == notice.scope


@given(entry_id=st.text(min_size=1, max_size=12))
def test_version_sensor_identity(entry_id):
    """The version sensor's id is derived from the entry and its value is the build.

    Promised by PanelAssistantVersionSensor.__init__ and its class value.
    """
    sensor = PanelAssistantVersionSensor(entry_id)
    assert sensor.unique_id == f"{entry_id}_panel_assistant_version"
    assert sensor.native_value == version_with_build(
        INTEGRATION_VERSION, INTEGRATION_BUILD
    )
    assert device_info_fields(sensor.device_info)["identifiers"] == {
        ("panel_assistant", entry_id)
    }
