"""Panel Assistant speaks the messages the app and it share, and no others."""

import base64
import hashlib
from collections.abc import Callable
from copy import deepcopy
from typing import Any

import pytest
import voluptuous as vol

from custom_components.panel_assistant import (
    broadcast,
    calls,
    presence_protocol,
    ui_relay,
    voice,
)
from custom_components.panel_assistant import (
    transport_protocol as protocol,
)
from custom_components.panel_assistant.const import (
    MAX_BACKUP_BYTES,
    PROTOCOL_MAX,
    PROTOCOL_MIN,
)
from custom_components.panel_assistant.contract import CONTRACT
from custom_components.panel_assistant.entity_filter_observations import (
    MAX_REPORT_BYTES,
)
from custom_components.panel_assistant.entity_filter_transport import (
    ws_filter_context,
    ws_filter_report,
)

from .connection_messages import CONTRACT_FILE, MESSAGES, PREFIX, differences

SHA256 = "4b35426453dc5fdba25b26a665836db3d5d87311aca33facff77e581f8001009"

SCHEMAS: dict[str, Any] = {
    protocol.COMMAND_HELLO: protocol.HELLO_SCHEMA,
    protocol.COMMAND_REPORT_STATE: protocol.REPORT_STATE_SCHEMA,
    protocol.COMMAND_REPORT_EVENT: protocol.REPORT_EVENT_SCHEMA,
    protocol.COMMAND_COMMAND_RESULT: protocol.COMMAND_RESULT_SCHEMA,
    protocol.COMMAND_RESTART_NOTICE: protocol.RESTART_NOTICE_SCHEMA,
    protocol.COMMAND_UI_UPDATE: protocol.UI_UPDATE_SCHEMA,
    protocol.COMMAND_SEND_SUPPORT_REPORT: protocol.SEND_SUPPORT_REPORT_SCHEMA,
    protocol.COMMAND_NOTIFICATION_CALLBACK: protocol.NOTIFICATION_CALLBACK_SCHEMA,
    protocol.COMMAND_REPORT_WAKE_CLIP: protocol.REPORT_WAKE_CLIP_SCHEMA,
    "panel_assistant/report_log": protocol.REPORT_LOG_SCHEMA,
    "panel_assistant/report_ble": protocol.REPORT_BLE_SCHEMA,
    "panel_assistant/report_gatt": protocol.REPORT_GATT_SCHEMA,
    "panel_assistant/filter_report": ws_filter_report._ws_schema,
    "panel_assistant/filter_context": ws_filter_context._ws_schema,
    presence_protocol.COMMAND_PRESENCE: presence_protocol.PRESENCE_SCHEMA,
    presence_protocol.COMMAND_LIGHTS: presence_protocol.LIGHTS_SCHEMA,
    presence_protocol.COMMAND_HA_READ: presence_protocol.HA_READ_SCHEMA,
    voice.COMMAND_VOICE_CONFIGURATION: voice.VOICE_CONFIGURATION_SCHEMA,
    voice.COMMAND_VOICE_RUN: voice.VOICE_RUN_SCHEMA,
    voice.COMMAND_VOICE_PLAYED: voice.VOICE_PLAYED_SCHEMA,
    voice.COMMAND_VOICE_STREAM_FRAME: voice.VOICE_STREAM_FRAME_SCHEMA,
    voice.COMMAND_VOICE_STREAM_RESET: voice.VOICE_STREAM_RESET_SCHEMA,
    voice.COMMAND_VOICE_STREAM_READY: voice.VOICE_STREAM_READY_SCHEMA,
    voice.COMMAND_VOICE_STREAM_RESULT: voice.VOICE_STREAM_RESULT_SCHEMA,
    voice.COMMAND_VOICE_STREAM_STOP: voice.VOICE_STREAM_STOP_SCHEMA,
    broadcast.COMMAND_BROADCAST_AUDIO: broadcast.BROADCAST_AUDIO_SCHEMA,
    calls.COMMAND_CALL_ANSWER: calls.CALL_ANSWER_SCHEMA,
}


def test_the_pinned_copy_is_the_one_both_repositories_hold() -> None:
    """An edit here alone fails: the app pins the same digest of the same file."""
    assert hashlib.sha256(CONTRACT_FILE.read_bytes()).hexdigest() == SHA256, (
        "change the file and this digest in both repositories"
    )


def test_the_version_vocabulary_and_limits_are_the_shared_ones() -> None:
    """Everything the two sides must agree on besides the messages themselves."""
    limits = MESSAGES["limits"]
    assert MESSAGES["protocol"] == {
        "min": PROTOCOL_MIN,
        "max": PROTOCOL_MAX,
    }
    assert set(MESSAGES["capabilities"]) <= (
        protocol.KNOWN_CAPABILITIES | {protocol.CAPABILITY_ENTITY_FILTER}
    )
    assert set(MESSAGES["features"]) == {
        protocol.FEATURE_HA_FACTS_PANELS,
        protocol.FEATURE_HA_TRUSTED_CERTIFICATES,
        protocol.FEATURE_NOTIFICATION_CAMERA,
        protocol.FEATURE_VOICE_TIMERS,
        protocol.FEATURE_WAKE_CLAIM,
        protocol.FEATURE_TALK_BACK,
        protocol.FEATURE_CALLS,
    }
    assert MESSAGES["outcomes"] == list(protocol.OUTCOMES)
    assert MESSAGES["outcome_codes"] == sorted(CONTRACT["outcome_codes"])
    assert limits["capabilities"] == protocol.MAX_CAPABILITIES
    assert limits["default_deadline_ms"] == protocol.COMMAND_DEADLINE_MS
    assert limits["default_deadline_ms"] == ui_relay.DEFAULT_DEADLINE_MS
    assert limits["deadline_ms"] == protocol.MAX_COMMAND_DEADLINE_MS
    assert limits["frame_to_panel_bytes"] == protocol.MAX_PANEL_FRAME_BYTES
    assert limits["attributes"] == protocol.MAX_ATTRIBUTES
    assert limits["attribute_characters"] == protocol.MAX_STRING_LENGTH
    assert limits["voice_stream_frame_bytes"] == voice.MAX_SENDSPIN_FRAME
    assert limits["upload_bytes"] == ui_relay.MAX_BROWSER_UPLOAD
    assert limits["backup_bytes"] == MAX_BACKUP_BYTES
    assert limits["filter_report_bytes"] == MAX_REPORT_BYTES
    assert limits["light_ids"] == presence_protocol.MAX_AREA_LIGHTS
    assert limits["bluetooth_connect_ms"] == protocol.MAX_GATT_CONNECT_MS
    assert limits["bluetooth_operation_ms"] == protocol.MAX_GATT_OPERATION_MS


@pytest.mark.parametrize("name", MESSAGES["panel_sends"])
def test_every_message_the_panel_sends_is_accepted(name: str) -> None:
    """The real schema takes the message, and drops only what the file says."""
    message = deepcopy(MESSAGES["panel_sends"][name])
    validated = SCHEMAS[message["type"]](message)
    command = message["type"].removeprefix(PREFIX)
    ignored = {f"{command}: {key}" for key in set(message) - set(validated) - {"id"}}
    assert ignored <= set(MESSAGES["ignored_by_home_assistant"])


def test_every_panel_command_has_an_example() -> None:
    """A command added on one side is missing here until the file has it."""
    assert {body["type"] for body in MESSAGES["panel_sends"].values()} == set(SCHEMAS)


def test_a_changed_message_to_the_panel_is_noticed() -> None:
    """The check in ``conftest`` sees a new, a lost and an unlisted name."""
    end = MESSAGES["home_assistant_sends"]["voice_stream_end"][0]
    assert differences("voice_stream_end", end) == []
    assert differences("voice_stream_end", end | {"later": 1}) == [
        "voice_stream_end: unlisted field later"
    ]
    assert differences("voice_stream_end", {"kind": "voice_stream_end"}) == [
        "voice_stream_end: missing field listen_after",
        "voice_stream_end: missing field outcome",
        "voice_stream_end: missing field stream_id",
    ]
    snapshot = MESSAGES["home_assistant_sends"]["manage"][0]
    assert differences("manage", snapshot | {"op": "later"}) == [
        "manage: unlisted operation later"
    ]
    assert differences("reply to voice_played", {}) == []
    assert differences("reply to voice_played", {"later": 1}) == [
        "reply to voice_played: unlisted field later"
    ]


def test_a_value_of_another_type_to_the_panel_is_noticed() -> None:
    """Exact types: a flag is no number, and a whole number stays whole."""
    kind = "reply to ha_read lux_sources"
    row = MESSAGES["home_assistant_sends"][kind][0]["sources"][0]

    def sent(*rows: dict[str, Any]) -> list[str]:
        return differences(kind, {"sources": list(rows)})

    assert sent() == sent(row) == sent(row | {"lux": 30}) == []
    assert sent(row | {"lux": "30.0"}) == [f"{kind}: sources[].lux is str"]
    assert sent(row | {"lux": None}) == [f"{kind}: sources[].lux is NoneType"]
    assert sent(row | {"last_updated": 1.5}) == [
        f"{kind}: sources[].last_updated is float"
    ]
    assert sent(row | {"last_updated": True}) == [
        f"{kind}: sources[].last_updated is bool"
    ]
    # Every row is checked, not only the rows taken together.
    assert sent(row, {key: row[key] for key in row if key != "name"}) == [
        f"{kind}: missing field sources[].name"
    ]
    assert sent(row, row["entity_id"]) == [f"{kind}: sources[] is str"]


def _log(**changes: Any) -> dict[str, Any]:
    record = {
        "timestamp": "2026-12-01T12:00:00.000Z",
        "source": "app",
        "priority": 4,
        "tag": "Example",
        "pid": 1,
        "message": "",
    }
    return {
        "type": "panel_assistant/report_log",
        "session": "s" * 32,
        "records": [record | changes],
        "dropped": 0,
    }


def _logs(count: int) -> dict[str, Any]:
    return _log() | {"records": _log()["records"] * count}


def _log_bytes(size: int) -> dict[str, Any]:
    fixed = sum(len(_log()["records"][0][k]) for k in ("timestamp", "source", "tag"))
    count = 64
    each, rest = divmod(size - fixed * count, count)
    records = [
        _log(message="m" * (each + (index < rest)))["records"][0]
        for index in range(count)
    ]
    return _log() | {"records": records}


def _adverts(count: int = 1, raw: int = 1, age_ms: int = 0) -> dict[str, Any]:
    advert = {
        "address": "02:00:00:00:00:01",
        "rssi": -40,
        "raw": base64.b64encode(bytes(raw)).decode(),
        "age_ms": age_ms,
    }
    return {
        "type": "panel_assistant/report_ble",
        "session": "s" * 32,
        "adverts": [advert] * count,
        "dropped": 0,
    }


def _gatt(events: int = 1, value: int = 1) -> dict[str, Any]:
    event = {
        "conn": "0123456789abcdef",
        "handle": 2,
        "value": base64.b64encode(bytes(value)).decode(),
    }
    return MESSAGES["panel_sends"]["report_gatt"] | {"events": [event] * events}


def _filter_report(ids: int) -> dict[str, Any]:
    report = MESSAGES["panel_sends"]["filter_report"]
    return report | {"read": [f"light.l{index}" for index in range(ids)]}


def _history(ids: int) -> dict[str, Any]:
    read = MESSAGES["panel_sends"]["ha_read, presence_history"]
    return read | {"entity_ids": [f"binary_sensor.s{index}" for index in range(ids)]}


def _reset(token: int) -> dict[str, Any]:
    return {"type": voice.COMMAND_VOICE_STREAM_RESET, "session": "s" * token}


@pytest.mark.parametrize(
    ("limit", "message"),
    [
        ("log_batch_records", _logs),
        ("log_batch_bytes", _log_bytes),
        ("log_message_bytes", lambda size: _log(message="m" * size)),
        ("log_tag_characters", lambda size: _log(tag="t" * size)),
        ("bluetooth_adverts", lambda size: _adverts(count=size)),
        ("bluetooth_advert_bytes", lambda size: _adverts(raw=size)),
        ("bluetooth_advert_age_ms", lambda size: _adverts(age_ms=size)),
        ("bluetooth_connection_events", lambda size: _gatt(events=size)),
        ("bluetooth_value_bytes", lambda size: _gatt(value=size)),
        ("session_token_characters", _reset),
        ("filter_report_ids", _filter_report),
        ("presence_history_ids", _history),
    ],
)
def test_a_message_at_the_shared_limit_is_accepted_and_one_over_it_refused(
    limit: str, message: Callable[[int], dict[str, Any]]
) -> None:
    """The panel fills a message up to the limit, so both must count alike."""
    size = MESSAGES["limits"][limit]
    schema = SCHEMAS[message(1)["type"]]
    schema(message(size))
    with pytest.raises(vol.Invalid):
        schema(message(size + 1))
