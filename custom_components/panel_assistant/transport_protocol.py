"""The native transport's wire vocabulary and the checks every message passes.

Commands, capabilities, outcomes, error codes, bounds and the schema of each
message a panel sends, with the validators that check an observation's value
against its channel's descriptor. Everything a panel sends is untrusted, so
these check types strictly and bound every size before anything is stored.
Pure: nothing here reads or writes Home Assistant state.
"""

from __future__ import annotations

import binascii
import hashlib
import math
import re
import struct
from base64 import b64decode
from collections.abc import Callable, Mapping
from typing import Any, Final

import voluptuous as vol
from homeassistant.util import dt as dt_util
from yarl import URL

from .const import DOMAIN, MAX_ANDROID_INTEGER
from .contract import CONTRACT
from .presence_protocol import lights_offer, presence_offer
from .support_report import SUPPORT_REPORT_MARKER
from .wire_values import (
    is_valid_discovery_id,
    is_valid_panel_version,
    normalize_interface_address,
)

COMMAND_HELLO: Final = f"{DOMAIN}/hello"
COMMAND_REPORT_STATE: Final = f"{DOMAIN}/report_state"
COMMAND_REPORT_EVENT: Final = f"{DOMAIN}/report_event"
COMMAND_COMMAND_RESULT: Final = f"{DOMAIN}/command_result"
COMMAND_RESTART_NOTICE: Final = f"{DOMAIN}/restart_notice"
COMMAND_UI_UPDATE: Final = f"{DOMAIN}/ui_update"
COMMAND_SEND_SUPPORT_REPORT: Final = f"{DOMAIN}/send_support_report"
COMMAND_NOTIFICATION_CALLBACK: Final = f"{DOMAIN}/notification_callback"
COMMAND_REPORT_WAKE_CLIP: Final = f"{DOMAIN}/report_wake_clip"

CAPABILITY_STATE: Final = "state"
CAPABILITY_EVENTS: Final = "events"
CAPABILITY_COMMANDS: Final = "commands"
CAPABILITY_APPROVAL: Final = "approval"
# A panel that offers this is an Assist satellite (see ``voice.py``).
CAPABILITY_VOICE: Final = "voice"
# A panel that offers this describes its media channel once granted: an older
# integration would refuse a whole hello naming the media_player platform. The
# channel's commands still need ``commands``.
CAPABILITY_MEDIA: Final = "media"
# A panel that offers this, with its Sendspin key, receives speech in step with
# other panels over Sendspin inside its session (see ``voice_stream.py``).
# Granted only when offered with a key and the Sendspin server runs.
CAPABILITY_VOICE_STREAM_SESSION: Final = "voice_stream_session"
# A panel that offers this answers ``manage`` requests on its session: its
# health and status snapshot, and the settings Panel Assistant writes. A panel
# without it is read and written over HTTP.
CAPABILITY_MANAGEMENT: Final = "management"
CAPABILITY_LOCAL_ADB: Final = "local_adb"
# A panel that offers this, with ``local_adb``, answers ``adb.cmd``: fixed,
# typed helper commands in place of the shell programs ``adb.shell`` carries.
# Granted only together with ``local_adb``.
CAPABILITY_LOCAL_ADB_COMMANDS: Final = "local_adb_commands_v1"
# A panel that offers this answers ``subscribe`` with ``ui_update`` requests,
# which Panel Assistant forwards to the sidebar that subscribed (see
# ``ui_relay.py``).
CAPABILITY_UI_SUBSCRIBE: Final = "ui_subscribe"
# A panel that offers this uploads its page bundle on request, so the sidebar
# shows it with no route to the panel's address (see ``ui_relay.py``).
CAPABILITY_UI_BUNDLE: Final = "ui_bundle"
# A panel that offers this may send a sensor with no reading as state
# ``unknown`` with a ``reason`` code; without the grant it sends ``unavailable``.
CAPABILITY_UNKNOWN_STATE: Final = "unknown_state"
# Arrival metadata for HA-native persistent notifications, never a private inbox.
CAPABILITY_NOTIFICATIONS: Final = "notifications_v2"
# A panel that offers this may receive a same-HA ``image``, Companion-style
# ``actions`` and ``timeout`` on an arrival, and answers taps with
# ``notification_callback``; without it the arrival carries the text alone.
# One capability within the released app's sixteen ordinary offers.
CAPABILITY_NOTIFICATION_RICH: Final = "notification_rich_v1"
# Granted separately to explicitly selected native diagnostic panels.
CAPABILITY_ENTITY_FILTER: Final = "entity_filter"
# A panel that offers this may switch its REST API off for every caller but
# itself and its bound Home Assistant, unless its owner turns the API on.
# This grant travels independently of the optional updater signing key.
CAPABILITY_REST_API_OPTIONAL: Final = "rest_api_optional"
# Panel features: codes a panel states in its hello's ``features`` list, and in
# its status beside ``install_capability``. Unlike capabilities they need no
# grant. Older Panel Assistant versions ignore the unknown field.
# A panel stating this takes this Home Assistant's own certificate as the
# ``ha_trusted_certificates`` setting (see ``ha_certificate.py``).
FEATURE_HA_TRUSTED_CERTIFICATES: Final = "ha_trusted_certificates_v1"
# A panel stating this stores the panel roster sent as ``ha.panels`` in its
# hello result and in ``ha_facts.update`` (see ``ha_facts.py``).
FEATURE_HA_FACTS_PANELS: Final = "ha_facts_panels_v1"
# A panel stating this plays the camera a notification names as ``camera`` on its
# card. An older app refuses the unknown field, so it is sent the rest without it.
FEATURE_NOTIFICATION_CAMERA: Final = "notification_camera_v1"
# A panel stating this counts down its running Assist timers over the dashboard,
# from the ``voice_timers`` events on its hello subscription (see ``voice.py``).
FEATURE_VOICE_TIMERS: Final = "voice_timers_v1"
# A panel stating this waits, silent, for Panel Assistant to pick which panel of
# its area answers a wake word they share (see ``best_heard.py``).
FEATURE_WAKE_CLAIM: Final = "wake_claim_v1"
# A panel stating this plays what a caller says on its camera's own stream, when
# it has a speaker: the talk-back track an ONVIF client asks for (see ``camera.py``).
FEATURE_TALK_BACK: Final = "talk_back_v1"
# A panel stating this can be called: its card for a notification with a ``call``
# rings, offers to answer, and holds ``call/answer`` for as long as it talks (see
# ``calls.py``). An older app refuses the unknown field, so it is never rung.
FEATURE_CALLS: Final = "calls_v1"
# The one managed-profiles version this integration implements. A panel that
# offers it is granted it in the hello result as ``managed_profiles``.
MANAGED_PROFILES_VERSION: Final = 1
# The support report version a hello may offer in its ``support_report`` field.
# Granted, the panel hands its rendered report to Panel Assistant, which uploads
# it, so a panel without internet access can still send one. A field, not a
# capability: released integrations accept at most 16 capabilities.
SUPPORT_REPORT_VERSION: Final = 1
# Never granted here: ``rest_retired`` lets a panel close its REST routes, and
# Panel Assistant still calls some of them.
KNOWN_CAPABILITIES: Final = frozenset(
    {
        CAPABILITY_STATE,
        "logs",
        CAPABILITY_EVENTS,
        CAPABILITY_COMMANDS,
        CAPABILITY_APPROVAL,
        CAPABILITY_VOICE,
        CAPABILITY_MEDIA,
        CAPABILITY_VOICE_STREAM_SESSION,
        CAPABILITY_MANAGEMENT,
        CAPABILITY_LOCAL_ADB,
        CAPABILITY_LOCAL_ADB_COMMANDS,
        CAPABILITY_UI_SUBSCRIBE,
        CAPABILITY_UI_BUNDLE,
        CAPABILITY_UNKNOWN_STATE,
        CAPABILITY_NOTIFICATIONS,
        CAPABILITY_NOTIFICATION_RICH,
        CAPABILITY_REST_API_OPTIONAL,
    }
)
# Session end reasons sent in a ``session_closed`` event.
REASON_SUPERSEDED: Final = "superseded"
REASON_ENTRY_UNLOADED: Final = "entry_unloaded"
REASON_USER_REMOVED: Final = "user_removed"
REASON_BINDING_CHANGED: Final = "binding_changed"

# Command outcomes a panel reports. Interim ``pending_approval`` is followed by
# exactly one final outcome.
OUTCOME_APPLIED: Final = "applied"
OUTCOME_SUPERSEDED: Final = "superseded"
OUTCOME_PENDING_APPROVAL: Final = "pending_approval"
OUTCOME_REFUSED: Final = "refused"
OUTCOME_FAILED: Final = "failed"
OUTCOMES: Final = (
    OUTCOME_APPLIED,
    OUTCOME_SUPERSEDED,
    OUTCOME_PENDING_APPROVAL,
    OUTCOME_REFUSED,
    OUTCOME_FAILED,
)
# The outcomes that must name a code from the contract's closed list.
OUTCOMES_WITH_CODE: Final = frozenset({OUTCOME_REFUSED, OUTCOME_FAILED})
OUTCOME_CODES: Final = frozenset(CONTRACT["outcome_codes"])

# Translated errors a native command raises in Home Assistant, besides the
# outcome codes a panel reports.
ERR_PANEL_UNAVAILABLE: Final = "panel_unavailable"
ERR_NOT_COMMANDABLE: Final = "not_commandable"
ERR_APPROVAL_PENDING: Final = "approval_pending"
COMMAND_ERRORS: Final = OUTCOME_CODES | {ERR_PANEL_UNAVAILABLE, ERR_APPROVAL_PENDING}

# How long a service call waits for a command's outcome, from sending it.
COMMAND_TIMEOUT: Final = 30.0
# How long the panel may hold a command before it answers that it expired.
COMMAND_DEADLINE_MS: Final = 10_000
# The longest deadline a command or manage event may carry (section 5); a panel
# refuses a longer one. A caller may still wait longer for the answer.
MAX_COMMAND_DEADLINE_MS: Final = 60_000
# How long a management read waits for its answer. Shorter than a command's
# wait, so a coordinator poll every 30 s never stacks on a slow panel.
MANAGE_TIMEOUT: Final = 10.0
MANAGE_SNAPSHOT: Final = "snapshot"
MANAGE_SETTINGS: Final = "settings"
# Tells the panel its Area facts changed, as ``args: {"ha": {"area": ...}}``.
# An older panel ignores the args and reads its Area from Home Assistant again.
MANAGE_HA_AREA_REFRESH: Final = "ha_area.refresh"
# The Area a person chose on the panel, for the panel's own device.
COMMAND_AREA: Final = f"{DOMAIN}/area"
# Tells the panel its other changed Home Assistant facts, as ``args: {"ha": ...}``.
MANAGE_HA_FACTS_UPDATE: Final = "ha_facts.update"
# The panel app's own boot id, uptime and HOME, read over its session so the
# poll and the Shelly watch need no ADB while the panel is connected. An older
# panel refuses the name.
MANAGE_RECOVERY_OBSERVE: Final = "recovery.observe"
# Commands whose wait ended without a final outcome, remembered so a late one
# is still recorded; and outcomes kept for diagnostics.
MAX_LATE_COMMANDS: Final = 16
MAX_RECENT_OUTCOMES: Final = 16
MAX_PLACEHOLDERS: Final = 8
MAX_HEADERS: Final = 16
MAX_HEADER_LENGTH: Final = 1024

# Error codes returned to the panel. The panel renders its own text from them.
ERR_PROTOCOL_UNSUPPORTED: Final = "protocol_unsupported"
ERR_UNKNOWN_PANEL: Final = "unknown_panel"
ERR_PANEL_USER_MISMATCH: Final = "panel_user_mismatch"
ERR_PANEL_IDENTITY_UNAVAILABLE: Final = "panel_identity_unavailable"
# No loaded entry has the panel's identity, and an entry that had it was
# removed: the panel waits to be added again.
ERR_ENTRY_REMOVED: Final = "entry_removed"
ERR_SESSION_UNKNOWN: Final = "session_unknown"
ERR_UNKNOWN_CHANNEL: Final = "unknown_channel"
ERR_INVALID_VALUE: Final = "invalid_value"
ERR_BLUETOOTH_NOT_GRANTED: Final = "bluetooth_not_granted"
# A support report sent on a session not granted ``support_report``.
ERR_SUPPORT_REPORT_NOT_GRANTED: Final = "support_report_not_granted"
# The intake refused or did not answer a support report with a reference.
ERR_SEND_FAILED: Final = "send_failed"
# The largest support report a panel may hand over, in UTF-8 bytes.
MAX_SUPPORT_REPORT_BYTES: Final = 1024 * 1024
# Wake clips (protocol section 29). A clip on a session not granted
# ``wake_clips``; one whose body can never be stored (the panel drops it); and
# one that could not be written now (the panel keeps it and sends it again).
ERR_WAKE_CLIPS_NOT_GRANTED: Final = "wake_clips_not_granted"
ERR_WAKE_CLIP_INVALID: Final = "wake_clip_invalid"
ERR_WAKE_CLIP_STORE_FAILED: Final = "wake_clip_store_failed"
# A wake clip's audio: at most 3.0 s of 16 kHz mono 16-bit PCM after the
# canonical 44-byte RIFF/WAVE header (protocol section 29).
WAKE_CLIP_RATE: Final = 16_000
MAX_WAKE_CLIP_DATA_BYTES: Final = 96_000
WAKE_CLIP_HEADER_BYTES: Final = 44
MAX_WAKE_CLIP_BYTES: Final = WAKE_CLIP_HEADER_BYTES + MAX_WAKE_CLIP_DATA_BYTES
# Bounds on a wake clip's names (protocol section 29).
MAX_WAKE_WORD_LENGTH: Final = 64
MAX_WAKE_PHRASE_LENGTH: Final = 128

# Bounds. Dynamic relays and button LEDs are capped at 64 each on the panel,
# which with every other channel stays well under this.
MAX_CHANNELS: Final = 256
MAX_OBSERVATIONS: Final = MAX_CHANNELS
MAX_CAPABILITIES: Final = 17
MAX_FEATURES: Final = 64
MAX_UNSUPPORTED: Final = 128
MAX_OPTIONS: Final = 64
MAX_ATTRIBUTES: Final = 32
MAX_FAMILY_INDEX: Final[int] = CONTRACT["max_family_index"]
MAX_STRING_LENGTH: Final = 255
MAX_UNIT_LENGTH: Final = 16
MAX_URL_LENGTH: Final = 2048
MAX_EVENT_ID: Final = 2**63 - 1
MAX_JSON_INTEGER: Final = 2**63
# The largest message a panel reads: a longer one ends its session.
MAX_PANEL_FRAME_BYTES: Final = 2 * 1024 * 1024

# Older panels may still describe the removed image entity. Admit its hello
# shape as unknown so it cannot prevent the panel's remaining channels working.
PLATFORMS: Final = frozenset(entry["platform"] for entry in CONTRACT["channels"]) | {
    "image"
}
SYNC_FULL_BEGIN: Final = "full_begin"
SYNC_DELTA: Final = "delta"
SYNC_FULL_END: Final = "full_end"
STATE_KNOWN: Final = "known"
STATE_UNAVAILABLE: Final = "unavailable"
# A sensor the panel serves but has no reading for, with a ``reason`` code.
STATE_UNKNOWN: Final = "unknown"

_CHANNEL_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,47}\Z")
_CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}\Z")
_UNIQUE_SUFFIX_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_]{0,47}\Z")
_DIGEST_PATTERN = re.compile(r"^[0-9a-f]{64}\Z")
_SESSION_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}\Z")
# An X25519 public key, base64url without padding.
_SENDSPIN_KEY = re.compile(r"^[A-Za-z0-9_-]{43}\Z")
_HEADER_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}\Z")
_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")


class ValueRejected(Exception):
    """An observation or event failed validation against its descriptor."""


# ---------------------------------------------------------------------------
# Scalar validators. JSON gives Python types directly, so these check types
# strictly rather than coercing: ``True`` is not a number and "1" is not 1.


def _pattern(pattern: re.Pattern[str]) -> Callable[[Any], str]:
    def validate(value: Any) -> str:
        if type(value) is not str or pattern.fullmatch(value) is None:
            raise vol.Invalid("invalid format")
        return value

    return validate


_channel = _pattern(_CHANNEL_PATTERN)
_code = _pattern(_CODE_PATTERN)
_unique_suffix = _pattern(_UNIQUE_SUFFIX_PATTERN)
_digest = _pattern(_DIGEST_PATTERN)
_session_token = _pattern(_SESSION_TOKEN_PATTERN)


def _strict_bool(value: Any) -> bool:
    if type(value) is not bool:
        raise vol.Invalid("expected a boolean")
    return value


def _strict_int(minimum: int, maximum: int) -> Callable[[Any], int]:
    def validate(value: Any) -> int:
        if type(value) is not int or not minimum <= value <= maximum:
            raise vol.Invalid("expected a bounded integer")
        return value

    return validate


def _is_finite_number(value: Any) -> bool:
    if type(value) is int:
        return -MAX_JSON_INTEGER <= value <= MAX_JSON_INTEGER
    return type(value) is float and math.isfinite(value)


def _finite_number(value: Any) -> float | int:
    if not _is_finite_number(value):
        raise vol.Invalid("expected a finite number")
    return value  # type: ignore[no-any-return]


def _optional(validator: Callable[[Any], Any]) -> Callable[[Any], Any]:
    def validate(value: Any) -> Any:
        return None if value is None else validator(value)

    return validate


def _plain_string(max_length: int) -> Callable[[Any], str]:
    def validate(value: Any) -> str:
        if (
            type(value) is not str
            or len(value) > max_length
            or _CONTROL_CHARACTERS.search(value) is not None
        ):
            raise vol.Invalid("expected a bounded string")
        return value

    return validate


def _unit(value: Any) -> str:
    text = _plain_string(MAX_UNIT_LENGTH)(value)
    if not text:
        raise vol.Invalid("empty unit")
    return text


def _bounded_list(max_length: int, item: Any) -> Callable[[Any], list[Any]]:
    """Check a list's type and length before validating any element."""
    item_schema = vol.Schema(item)

    def validate(value: Any) -> list[Any]:
        if type(value) is not list or len(value) > max_length:
            raise vol.Invalid("expected a bounded list")
        return [item_schema(element) for element in value]

    return validate


def _interface_address(value: Any) -> str:
    """Bound panel address hints to usable, unscoped IP literals."""
    if not isinstance(value, str):
        raise vol.Invalid("expected an IP address")
    try:
        return normalize_interface_address(value)
    except ValueError as err:
        raise vol.Invalid(str(err)) from err


def _options(value: Any) -> list[str]:
    options = _bounded_list(MAX_OPTIONS, _code)(value)
    if not options or len(set(options)) != len(options):
        raise vol.Invalid("options must be unique and non-empty")
    return options


# ---------------------------------------------------------------------------
# Message schemas. Unknown fields are dropped, never stored or rejected, so a
# newer panel can add fields without breaking an older integration.


def _descriptor_consistent(descriptor: dict[str, Any]) -> dict[str, Any]:
    if (descriptor["family"] is None) != (descriptor["index"] is None):
        raise vol.Invalid("family and index go together")
    low, high, step = descriptor["min"], descriptor["max"], descriptor["step"]
    if low is not None and high is not None and low > high:
        raise vol.Invalid("min exceeds max")
    if step is not None and step <= 0:
        raise vol.Invalid("step must be positive")
    if descriptor["platform"] == "select" and descriptor["options"] is None:
        raise vol.Invalid("a select needs options")
    return descriptor


DESCRIPTOR_SCHEMA: Final = vol.All(
    vol.Schema(
        {
            vol.Required("channel"): _channel,
            vol.Required("platform"): vol.In(PLATFORMS),
            vol.Required("translation_key"): _code,
            vol.Required("unique_suffix"): _unique_suffix,
            vol.Optional("family", default=None): _optional(_code),
            vol.Optional("index", default=None): _optional(
                _strict_int(0, MAX_FAMILY_INDEX)
            ),
            vol.Optional("entity_category", default=None): vol.In(
                (None, "config", "diagnostic")
            ),
            vol.Optional("enabled_default", default=True): _strict_bool,
            vol.Optional("device_class", default=None): _optional(_code),
            vol.Optional("unit", default=None): _optional(_unit),
            vol.Optional("state_class", default=None): _optional(_code),
            vol.Optional("force_update", default=False): _strict_bool,
            vol.Optional("options", default=None): _optional(_options),
            vol.Optional("min", default=None): _optional(_finite_number),
            vol.Optional("max", default=None): _optional(_finite_number),
            vol.Optional("step", default=None): _optional(_finite_number),
            vol.Optional("commandable", default=False): _strict_bool,
            vol.Optional("sensitive", default=False): _strict_bool,
            vol.Optional("retain_last", default=False): _strict_bool,
        },
        extra=vol.REMOVE_EXTRA,
    ),
    _descriptor_consistent,
)


def _channels(value: Any) -> list[dict[str, Any]]:
    descriptors = _bounded_list(MAX_CHANNELS, DESCRIPTOR_SCHEMA)(value)
    names = [descriptor["channel"] for descriptor in descriptors]
    if len(set(names)) != len(names):
        raise vol.Invalid("duplicate channel")
    return descriptors


def _protocol_range(value: dict[str, int]) -> dict[str, int]:
    if value["min"] > value["max"]:
        raise vol.Invalid("protocol min exceeds max")
    return value


def _panel_version(value: Any) -> str:
    if type(value) is not str or not is_valid_panel_version(value):
        raise vol.Invalid("invalid app version")
    return value


def _did(value: Any) -> str:
    if type(value) is not str or not is_valid_discovery_id(value):
        raise vol.Invalid("invalid panel identity")
    return value


# Bluetooth proxy (protocol section 27): an upper-case MAC, one advert's raw
# AD structures, and the bounds the wire contract sets.
_BLUETOOTH_MAC = re.compile(r"[0-9A-F]{2}(?::[0-9A-F]{2}){5}")
MAX_BLE_ADVERTS: Final = 256
MAX_BLE_RAW_BYTES: Final = 255
# Connections through the proxy: what one report holds, the longest value
# Bluetooth allows, and how long the panel may take to connect or operate.
MAX_GATT_EVENTS: Final = 64
MAX_GATT_VALUE_BYTES: Final = 512
MAX_GATT_CONNECT_MS: Final = 30_000
MAX_GATT_OPERATION_MS: Final = 30_000
_MAX_GATT_CONNECTIONS: Final = 16


def _bluetooth_mac(value: Any) -> str:
    if not isinstance(value, str) or _BLUETOOTH_MAC.fullmatch(value) is None:
        raise vol.Invalid("expected an upper-case MAC address")
    return value


def _ble_raw(value: Any) -> bytes:
    """Decode standard base64 of 1 to 255 bytes, refusing anything else."""
    # 255 bytes encode to 340 characters; a longer string is refused unread.
    if not isinstance(value, str) or not 0 < len(value) <= 340:
        raise vol.Invalid("expected base64 advertisement data")
    try:
        raw = b64decode(value, validate=True)
    except binascii.Error as err:
        raise vol.Invalid("expected base64 advertisement data") from err
    if not 0 < len(raw) <= MAX_BLE_RAW_BYTES:
        raise vol.Invalid("expected 1 to 255 advertisement bytes")
    return raw


def _bluetooth_offer(value: Any) -> dict[str, Any] | None:
    """Keep a v1 offer and its source when it is a usable MAC.

    Anything else is no offer, and a bad source is dropped so the derived one
    is granted: neither costs the panel its hello.
    """
    if not (
        isinstance(value, dict)
        and type(value.get("version")) is int
        and value["version"] == 1
    ):
        return None
    offer: dict[str, Any] = {"version": 1}
    source = value.get("source")
    if isinstance(source, str) and _BLUETOOTH_MAC.fullmatch(source) is not None:
        offer["source"] = source
    if type(value.get("gatt")) is int and value["gatt"] == 1:
        offer["gatt"] = 1
    return offer


def _shared_settings_offer(value: Any) -> dict[str, Any] | None:
    """An offer whose revision is unreadable is still an offer, of none.

    The panel then receives the current revision. A field that is not an
    object is no offer. Neither costs the panel its hello.
    """
    if not isinstance(value, dict):
        return None
    try:
        return {
            "id": _pattern(_SESSION_TOKEN_PATTERN)(value["id"]),
            "revision": _strict_int(1, 2**53 - 1)(value["revision"]),
        }
    except KeyError, vol.Invalid:
        return {}


def _managed_profiles_offer(value: Any) -> dict[str, int] | None:
    """Keep only the managed-profile protocol version this build serves."""
    if (
        isinstance(value, dict)
        and type(value.get("version")) is int
        and value["version"] == MANAGED_PROFILES_VERSION
    ):
        return {"version": MANAGED_PROFILES_VERSION}
    return None


def _support_report_offer(value: Any) -> dict[str, int] | None:
    """Keep only the support report version this build serves."""
    if (
        isinstance(value, dict)
        and type(value.get("version")) is int
        and value["version"] == SUPPORT_REPORT_VERSION
    ):
        return {"version": SUPPORT_REPORT_VERSION}
    return None


HELLO_SCHEMA: Final = vol.Schema(
    {
        vol.Required("type"): COMMAND_HELLO,
        vol.Required("protocol"): vol.All(
            vol.Schema(
                {
                    vol.Required("min"): _strict_int(1, 1_000),
                    vol.Required("max"): _strict_int(1, 1_000),
                },
                extra=vol.REMOVE_EXTRA,
            ),
            _protocol_range,
        ),
        # Absent or null when the panel has no Android ID to derive it from.
        vol.Optional("did", default=None): _optional(_did),
        vol.Optional("readd_setup_proof"): vol.All(
            str,
            vol.Match(
                r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\Z"
            ),
        ),
        vol.Required("app"): vol.Schema(
            {
                vol.Optional("package"): _plain_string(256),
                vol.Required("version"): _panel_version,
                vol.Required("version_code"): _strict_int(0, MAX_ANDROID_INTEGER),
            },
            extra=vol.REMOVE_EXTRA,
        ),
        vol.Optional("logs"): vol.Schema(
            {
                vol.Optional("reliable"): _strict_int(1, 1),
                vol.Optional("stream"): vol.All(str, vol.Match(r"^[0-9a-f]{32}\Z")),
                vol.Optional("saved_sink"): vol.Schema(
                    {
                        vol.Required("enabled"): _strict_bool,
                        vol.Required("system_enabled"): _strict_bool,
                        vol.Required("host"): _plain_string(2048),
                        vol.Required("port"): _strict_int(1, 65535),
                        vol.Required("protocol"): vol.In(("udp", "tcp", "http")),
                    }
                ),
            }
        ),
        vol.Optional("http_port"): _strict_int(1024, 65535),
        # An optional offer keeps the ordinary capability list within its bound.
        vol.Optional("rest_api_fallback"): _strict_int(1, 1),
        # The shared-settings revision the panel last applied, or {} for none;
        # its presence offers ``shared_settings.apply`` (protocol section 25).
        vol.Optional("shared_settings"): _shared_settings_offer,
        vol.Optional("managed_profiles"): _managed_profiles_offer,
        # The support report version the panel can hand to Panel Assistant.
        vol.Optional("support_report"): _support_report_offer,
        # Granted only for exactly 1 (protocol section 29); kept as sent, so
        # another value is no grant rather than a refused hello.
        vol.Optional("wake_clips"): object,
        # The panel's own usual [stopping, starting, reloading] milliseconds by
        # restart reason; an unusable value is dropped (see ``lifecycle.py``).
        vol.Optional("restart_times"): object,
        # ``1`` from a management session that follows the central voice
        # settings in ``shared_settings.apply`` (see ``shared_settings.py``). A
        # field rather than a capability: released integrations refuse a hello
        # offering more than sixteen capabilities.
        vol.Optional("voice_central"): object,
        # ``1`` from a management session that follows the central built-in
        # renderer settings in ``shared_settings.apply``. A field rather than a
        # capability: released integrations refuse a hello offering more than
        # sixteen capabilities. Kept as sent; another value is no grant.
        vol.Optional("renderer_central"): object,
        # The same for the central System settings.
        vol.Optional("system_central"): object,
        # The same for the household Bluetooth proxy switch.
        vol.Optional("bluetooth_central"): object,
        # The same for the central Assist sounds.
        vol.Optional("assist_central"): object,
        # The same for the central behaviour settings.
        vol.Optional("behaviour_central"): object,
        # Opt in to the audio extension when rich notifications are granted.
        vol.Optional("notification_audio"): _strict_bool,
        # The panel's Auto sleep inputs; its presence asks for a presence
        # result (see ``presence_sources.py``).
        vol.Optional("presence"): presence_offer,
        # The room lights that count as presence; its presence asks for a
        # lights result (see ``presence_sources.py``).
        vol.Optional("lights"): lights_offer,
        vol.Optional("bluetooth"): _bluetooth_offer,
        # What the sidebar's screen view can do on the panel now: show its
        # screen, and send taps to it. Absent from older apps.
        vol.Optional("screen_access"): vol.Schema(
            {vol.Required("view"): _strict_bool, vol.Required("control"): _strict_bool},
            extra=vol.REMOVE_EXTRA,
        ),
        vol.Optional("addresses", default=list): _bounded_list(16, _interface_address),
        vol.Required("contract_digest"): _digest,
        vol.Required("capabilities"): _bounded_list(MAX_CAPABILITIES, _code),
        # What the panel supports that needs no grant; absent from older apps.
        vol.Optional("features", default=list): _bounded_list(MAX_FEATURES, _code),
        vol.Required("channels"): _channels,
        # The channels the panel states it cannot serve. Absent from an older
        # panel, which states nothing.
        vol.Optional("unsupported", default=list): _bounded_list(
            MAX_UNSUPPORTED, _channel
        ),
        # The panel's Sendspin public key, offered with ``voice_stream_session``.
        vol.Optional("voice_stream_session"): vol.Schema(
            {
                vol.Required("client_id"): _pattern(_SENDSPIN_KEY),
                vol.Optional("speaker_ready"): vol.All(_strict_bool, True),
                vol.Optional("playback_receipt"): vol.All(_strict_bool, True),
            },
            extra=vol.REMOVE_EXTRA,
        ),
    },
    extra=vol.REMOVE_EXTRA,
)


def _observation_consistent(observation: dict[str, Any]) -> dict[str, Any]:
    if observation["state"] == STATE_KNOWN and "value" not in observation:
        raise vol.Invalid("a known observation needs a value")
    if (observation["state"] == STATE_UNKNOWN) != ("reason" in observation):
        raise vol.Invalid("an unknown observation, and only one, carries a reason")
    return observation


OBSERVATION_SCHEMA: Final = vol.All(
    vol.Schema(
        {
            vol.Required("channel"): _channel,
            vol.Required("state"): vol.In(
                (STATE_KNOWN, STATE_UNAVAILABLE, STATE_UNKNOWN)
            ),
            vol.Optional("reason"): _code,
            vol.Optional("value"): object,
            vol.Optional("attributes"): object,
            vol.Optional("refresh", default=False): _strict_bool,
        },
        extra=vol.REMOVE_EXTRA,
    ),
    _observation_consistent,
)

REPORT_STATE_SCHEMA: Final = vol.Schema(
    {
        vol.Required("type"): COMMAND_REPORT_STATE,
        vol.Required("session"): _session_token,
        vol.Required("sync"): vol.In((SYNC_FULL_BEGIN, SYNC_DELTA, SYNC_FULL_END)),
        vol.Required("observations"): _bounded_list(
            MAX_OBSERVATIONS, OBSERVATION_SCHEMA
        ),
    },
    extra=vol.REMOVE_EXTRA,
)

REPORT_EVENT_SCHEMA: Final = vol.Schema(
    {
        vol.Required("type"): COMMAND_REPORT_EVENT,
        vol.Required("session"): _session_token,
        vol.Required("channel"): _channel,
        vol.Required("event_id"): _strict_int(0, MAX_EVENT_ID),
        vol.Required("event_type"): _code,
        # A gesture's report names the action the panel resolved it to, so
        # Panel Assistant runs that and never resolves it again.
        vol.Optional("action"): vol.All(str, vol.Length(min=1, max=300)),
    },
    extra=vol.REMOVE_EXTRA,
)

# A tap on a panel's notification card. Panel Assistant builds the event from
# its own record of what it delivered; the panel names only the item, the
# action and a per-tap token that makes a resent frame count once.
NOTIFICATION_CALLBACK_SCHEMA: Final = vol.Schema(
    {
        vol.Required("type"): COMMAND_NOTIFICATION_CALLBACK,
        vol.Required("session"): _session_token,
        vol.Required("notification_id"): vol.All(_plain_string(128), vol.Length(min=1)),
        vol.Required("tap"): vol.All(_plain_string(64), vol.Length(min=1)),
        vol.Required("event"): vol.In(("action", "cleared")),
        vol.Optional("action"): vol.All(_plain_string(128), vol.Length(min=1)),
    },
    extra=vol.REMOVE_EXTRA,
)

AREA_SCHEMA: Final = vol.Schema(
    {
        vol.Required("type"): COMMAND_AREA,
        vol.Required("session"): _session_token,
        # Null is no Area.
        vol.Required("area_id"): vol.Any(None, _plain_string(MAX_STRING_LENGTH)),
    },
    extra=vol.REMOVE_EXTRA,
)

RESTART_NOTICE_SCHEMA: Final = vol.Schema(
    {
        vol.Required("type"): COMMAND_RESTART_NOTICE,
        vol.Required("session"): _session_token,
        vol.Required("scope"): vol.In(("app", "panel")),
        vol.Required("reason"): vol.In(("update", "settings", "recovery", "reboot")),
        vol.Required("expected_back_ms"): _strict_int(1, 300_000),
    },
    extra=vol.REMOVE_EXTRA,
)


UI_UPDATE_SCHEMA: Final = vol.Schema(
    {
        vol.Required("type"): COMMAND_UI_UPDATE,
        vol.Required("session"): _session_token,
        vol.Required("subscription"): _session_token,
        vol.Required("observations"): _bounded_list(
            MAX_OBSERVATIONS,
            vol.All(
                vol.Schema(
                    {
                        vol.Required("channel"): _channel,
                        vol.Required("state"): vol.In((STATE_KNOWN, STATE_UNAVAILABLE)),
                        vol.Optional("value"): object,
                    },
                    extra=vol.REMOVE_EXTRA,
                ),
                _observation_consistent,
            ),
        ),
    },
    extra=vol.REMOVE_EXTRA,
)


def _placeholders(value: Any) -> dict[str, str]:
    if type(value) is not dict or len(value) > MAX_PLACEHOLDERS:
        raise vol.Invalid("expected bounded placeholders")
    return {
        _code(key): _plain_string(MAX_STRING_LENGTH)(item)
        for key, item in value.items()
    }


def _headers(value: Any) -> dict[str, str]:
    if type(value) is not dict or len(value) > MAX_HEADERS:
        raise vol.Invalid("expected bounded headers")
    return {
        _pattern(_HEADER_NAME_PATTERN)(key): _plain_string(MAX_HEADER_LENGTH)(item)
        for key, item in value.items()
    }


def _outcome_consistent(result: dict[str, Any]) -> dict[str, Any]:
    if (result["outcome"] in OUTCOMES_WITH_CODE) != ("code" in result):
        raise vol.Invalid("refused and failed carry a code, other outcomes none")
    return result


COMMAND_RESULT_SCHEMA: Final = vol.All(
    vol.Schema(
        {
            vol.Required("type"): COMMAND_COMMAND_RESULT,
            vol.Required("session"): _session_token,
            vol.Required("command_id"): _session_token,
            # An unknown outcome would change meaning, so it fails.
            vol.Required("outcome"): vol.In(OUTCOMES),
            vol.Optional("code"): vol.In(OUTCOME_CODES),
            vol.Optional("placeholders"): _placeholders,
            # What a ``manage`` request answered with: the JSON body its route
            # returns, or a page's text.
            vol.Optional("result"): object,
            # The answering route's own status and response headers, and an
            # interim answer that a final one for the same command follows.
            vol.Optional("status"): _strict_int(100, 599),
            vol.Optional("headers"): _headers,
            vol.Optional("interim"): _strict_bool,
        },
        extra=vol.REMOVE_EXTRA,
    ),
    _outcome_consistent,
)


# ---------------------------------------------------------------------------
# Values, typed by the platform the channel's descriptor declared.


def _reject() -> ValueRejected:
    return ValueRejected(ERR_INVALID_VALUE)


def _byte(value: Any) -> int:
    if type(value) is not int or not 0 <= value <= 255:
        raise _reject()
    return value


def _url(value: Any, *, schemes: frozenset[str]) -> str:
    if (
        type(value) is not str
        or len(value) > MAX_URL_LENGTH
        or any(character.isspace() for character in value)
    ):
        raise _reject()
    try:
        url = URL(value)
    except ValueError as err:
        raise _reject() from err
    if url.scheme not in schemes or not url.host:
        raise _reject()
    return value


def _mapping(value: Any) -> Mapping[str, Any]:
    if type(value) is not dict:
        raise _reject()
    return value


def _validate_light(value: Any, descriptor: Mapping[str, Any]) -> dict[str, Any]:
    light = _mapping(value)
    if type(light.get("on")) is not bool:
        raise _reject()
    result: dict[str, Any] = {"on": light["on"]}
    if light.get("brightness") is not None:
        result["brightness"] = _byte(light["brightness"])
    if light.get("color") is not None:
        color = _mapping(light["color"])
        result["color"] = {channel: _byte(color.get(channel)) for channel in "rgb"}
    if light.get("effect") is not None:
        effect = light["effect"]
        options = descriptor["options"]
        if (
            type(effect) is not str
            or _CODE_PATTERN.fullmatch(effect) is None
            or (options is not None and effect not in options)
        ):
            raise _reject()
        result["effect"] = effect
    return result


def _validate_number(value: Any, descriptor: Mapping[str, Any]) -> float | int:
    if not _is_finite_number(value):
        raise _reject()
    low, high = descriptor["min"], descriptor["max"]
    if (low is not None and value < low) or (high is not None and value > high):
        raise _reject()
    return value  # type: ignore[no-any-return]


def _validate_option(value: Any, descriptor: Mapping[str, Any]) -> str:
    if type(value) is not str or value not in (descriptor["options"] or ()):
        raise _reject()
    return value


def _validate_text(value: Any, _descriptor: Mapping[str, Any]) -> str:
    try:
        return _plain_string(MAX_STRING_LENGTH)(value)
    except vol.Invalid as err:
        raise _reject() from err


def _validate_timestamp(value: Any) -> str:
    text = _validate_text(value, {})
    moment = dt_util.parse_datetime(text)
    if moment is None or moment.tzinfo is None:
        raise _reject()
    return text


def _validate_sensor(value: Any, descriptor: Mapping[str, Any]) -> float | int | str:
    """Type a sensor value by what its descriptor declares.

    Options make an enum, a timestamp class a zone-aware ISO time, and a unit,
    state class or other device class a measurement. A sensor declaring none of
    these, such as an IP address or a Wi-Fi network name, carries text.
    """
    if descriptor["options"] is not None:
        return _validate_option(value, descriptor)
    if descriptor["device_class"] == "timestamp":
        return _validate_timestamp(value)
    measured = (
        descriptor["unit"] is not None
        or descriptor["state_class"] is not None
        or descriptor["device_class"] is not None
    )
    if _is_finite_number(value):
        return value  # type: ignore[no-any-return]
    if measured:
        raise _reject()
    return _validate_text(value, descriptor)


def _validate_boolean(value: Any, _descriptor: Mapping[str, Any]) -> bool:
    if type(value) is not bool:
        raise _reject()
    return value


def _optional_version(value: Any) -> str | None:
    if value is None:
        return None
    try:
        return _plain_string(MAX_STRING_LENGTH)(value)
    except vol.Invalid as err:
        raise _reject() from err


def _validate_update(value: Any, _descriptor: Mapping[str, Any]) -> dict[str, Any]:
    update = _mapping(value)
    release_url = update.get("release_url")
    in_progress = update.get("in_progress", False)
    if type(in_progress) is not bool:
        raise _reject()
    return {
        "installed_version": _optional_version(update.get("installed_version")),
        "latest_version": _optional_version(update.get("latest_version")),
        "release_url": (
            None
            if release_url is None
            else _url(release_url, schemes=frozenset({"https"}))
        ),
        "in_progress": in_progress,
    }


MEDIA_STATES: Final = ("idle", "playing", "paused", "buffering")


def _validate_media(value: Any, _descriptor: Mapping[str, Any]) -> dict[str, Any]:
    media = _mapping(value)
    state, muted = media.get("state"), media.get("muted")
    if type(state) is not str or state not in MEDIA_STATES or type(muted) is not bool:
        raise _reject()
    return {"state": state, "muted": muted}


def _not_reported(_value: Any, _descriptor: Mapping[str, Any]) -> Any:
    raise _reject()


_VALUE_VALIDATORS: Final[dict[str, Callable[[Any, Mapping[str, Any]], Any]]] = {
    "binary_sensor": _validate_boolean,
    "button": _not_reported,
    "camera": _validate_boolean,
    "event": _not_reported,
    "light": _validate_light,
    "media_player": _validate_media,
    "number": _validate_number,
    "select": _validate_option,
    "sensor": _validate_sensor,
    "switch": _validate_boolean,
    "text": _validate_text,
    "update": _validate_update,
}


def _validate_attributes(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    attributes = _mapping(value)
    if len(attributes) > MAX_ATTRIBUTES:
        raise _reject()
    result: dict[str, Any] = {}
    for key, item in attributes.items():
        if _CODE_PATTERN.fullmatch(key) is None:
            raise _reject()
        if (
            item is None
            or type(item) is bool
            or _is_finite_number(item)
            or (
                type(item) is str
                and len(item) <= MAX_STRING_LENGTH
                and _CONTROL_CHARACTERS.search(item) is None
            )
        ):
            result[key] = item
        else:
            raise _reject()
    return result


def _log_timestamp(value: Any) -> str:
    value = _plain_string(40)(value)
    parsed = dt_util.parse_datetime(value)
    offset = parsed.utcoffset() if parsed is not None else None
    if offset is None or offset.total_seconds() != 0:
        raise vol.Invalid("expected UTC event timestamp")
    return str(value)


def _log_message(value: Any) -> str:
    if not isinstance(value, str) or len(value.encode("utf-8")) > 8192:
        raise vol.Invalid("expected bounded log message")
    return value


def _log_tag(value: Any) -> str:
    """Any tag Android accepted: a refused one would refuse its whole batch."""
    if type(value) is not str or len(value) > 128:
        raise vol.Invalid("expected bounded log tag")
    return value


def _log_batch(value: dict[str, Any]) -> dict[str, Any]:
    envelope = {"stream", "sequence", "drops"} & value.keys()
    if envelope and len(envelope) != 3:
        raise vol.Invalid("incomplete reliable batch")
    if (
        sum(
            len(item[key].encode("utf-8"))
            for item in value["records"]
            for key in ("timestamp", "source", "tag", "message")
        )
        > 256 * 1024
    ):
        raise vol.Invalid("log batch too large")
    if value.get("drops", {}).get("spool_overflow", 0) > value["dropped"]:
        raise vol.Invalid("named drops exceed total")
    return value


REPORT_LOG_SCHEMA: Final = vol.All(
    vol.Schema(
        {
            vol.Required("type"): f"{DOMAIN}/report_log",
            vol.Required("session"): _session_token,
            vol.Required("records"): _bounded_list(
                200,
                vol.Schema(
                    {
                        vol.Required("timestamp"): _log_timestamp,
                        vol.Required("source"): vol.In(("app", "system")),
                        vol.Required("priority"): _strict_int(2, 7),
                        vol.Required("tag"): _log_tag,
                        vol.Required("pid"): _strict_int(0, MAX_ANDROID_INTEGER),
                        vol.Required("message"): _log_message,
                    }
                ),
            ),
            vol.Required("dropped"): _strict_int(0, MAX_ANDROID_INTEGER),
            vol.Optional("stream"): vol.All(str, vol.Match(r"^[0-9a-f]{32}\Z")),
            vol.Optional("sequence"): _strict_int(1, 9007199254740991),
            vol.Optional("drops"): vol.Schema(
                {vol.Optional("spool_overflow"): _strict_int(0, MAX_ANDROID_INTEGER)}
            ),
        },
        extra=vol.REMOVE_EXTRA,
    ),
    _log_batch,
)


def _ble_adverts(value: Any) -> list[dict[str, Any]]:
    adverts = _bounded_list(
        MAX_BLE_ADVERTS,
        vol.Schema(
            {
                vol.Required("address"): _bluetooth_mac,
                vol.Required("rssi"): _strict_int(-127, 20),
                vol.Required("raw"): _ble_raw,
                vol.Required("age_ms"): _strict_int(0, 60_000),
            },
            extra=vol.REMOVE_EXTRA,
        ),
    )(value)
    if not adverts:
        raise vol.Invalid("expected at least one advert")
    return adverts


REPORT_BLE_SCHEMA: Final = vol.Schema(
    {
        vol.Required("type"): f"{DOMAIN}/report_ble",
        vol.Required("session"): _session_token,
        vol.Required("adverts"): _ble_adverts,
        vol.Required("dropped"): _strict_int(0, 2**31 - 1),
    },
    extra=vol.REMOVE_EXTRA,
)


def _gatt_value(value: Any) -> bytes:
    """Decode standard base64 of up to 512 bytes; a device may send none."""
    if not isinstance(value, str) or len(value) > 684:
        raise vol.Invalid("expected a base64 value")
    try:
        data = b64decode(value, validate=True)
    except binascii.Error as err:
        raise vol.Invalid("expected a base64 value") from err
    if len(data) > MAX_GATT_VALUE_BYTES:
        raise vol.Invalid("expected at most 512 bytes")
    return data


REPORT_GATT_SCHEMA: Final = vol.Schema(
    {
        vol.Required("type"): f"{DOMAIN}/report_gatt",
        vol.Required("session"): _session_token,
        vol.Required("limit"): _strict_int(0, _MAX_GATT_CONNECTIONS),
        vol.Required("allocated"): _bounded_list(_MAX_GATT_CONNECTIONS, _bluetooth_mac),
        vol.Required("events"): _bounded_list(
            MAX_GATT_EVENTS,
            vol.Any(
                vol.Schema(
                    {
                        vol.Required("conn"): _session_token,
                        vol.Required("closed"): _strict_int(0, 2**31 - 1),
                    },
                    extra=vol.REMOVE_EXTRA,
                ),
                vol.Schema(
                    {
                        vol.Required("conn"): _session_token,
                        vol.Required("handle"): _strict_int(1, 2**31 - 1),
                        vol.Required("value"): _gatt_value,
                    },
                    extra=vol.REMOVE_EXTRA,
                ),
            ),
        ),
    },
    extra=vol.REMOVE_EXTRA,
)


def _support_report(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not value.startswith(SUPPORT_REPORT_MARKER)
        or len(value.encode("utf-8")) > MAX_SUPPORT_REPORT_BYTES
    ):
        raise vol.Invalid("expected a bounded support report")
    return value


SEND_SUPPORT_REPORT_SCHEMA: Final = vol.All(
    vol.Schema(
        {
            vol.Required("type"): COMMAND_SEND_SUPPORT_REPORT,
            vol.Required("session"): _session_token,
            vol.Required("report"): _support_report,
        },
        extra=vol.REMOVE_EXTRA,
    )
)


# ``wake_clip_invalid`` answers a malformed body, so the schema reads only the
# envelope; ``validate_wake_clip`` checks the rest.
REPORT_WAKE_CLIP_SCHEMA: Final = vol.All(
    vol.Schema(
        {
            vol.Required("type"): COMMAND_REPORT_WAKE_CLIP,
            vol.Required("session"): _session_token,
        },
        extra=vol.ALLOW_EXTRA,
    )
)

WAKE_CLIP_ID: Final = re.compile(r"[0-9a-f]{32}")


def _unit_interval(value: Any) -> float | int:
    if not _is_finite_number(value) or not 0 <= value <= 1:
        raise vol.Invalid("expected a number from 0 to 1")
    return value  # type: ignore[no-any-return]


_WAKE_CLIP_BODY: Final = vol.Schema(
    {
        vol.Required("clip"): _pattern(WAKE_CLIP_ID),
        vol.Required("recorded_at"): _log_timestamp,
        vol.Required("wake_word"): _plain_string(MAX_WAKE_WORD_LENGTH),
        vol.Required("phrase"): _plain_string(MAX_WAKE_PHRASE_LENGTH),
        vol.Required("score"): _unit_interval,
        vol.Required("cutoff"): _unit_interval,
        vol.Required("command_followed"): _strict_bool,
        vol.Required("version_code"): _strict_int(0, MAX_ANDROID_INTEGER),
        vol.Required("sha256"): _digest,
        vol.Required("bytes"): _strict_int(
            WAKE_CLIP_HEADER_BYTES + 1, MAX_WAKE_CLIP_BYTES
        ),
        # Present on the second report, after the panel uploaded the audio.
        vol.Optional("upload"): _plain_string(256),
    },
    extra=vol.REMOVE_EXTRA,
)


def _wake_clip_wav(data: bytes) -> bytes:
    """Return ``data`` if it is the one WAV layout a panel records."""
    if len(data) < WAKE_CLIP_HEADER_BYTES:
        raise vol.Invalid("short WAV")
    (riff, riff_size, wave, fmt, fmt_size, audio_format, channels, rate,
     byte_rate, block_align, bits, data_id, data_size) = struct.unpack(
        "<4sI4s4sIHHIIHH4sI", data[:WAKE_CLIP_HEADER_BYTES]
    )  # fmt: skip
    if (
        (riff, wave, fmt, data_id) != (b"RIFF", b"WAVE", b"fmt ", b"data")
        or (fmt_size, audio_format, channels, bits) != (16, 1, 1, 16)
        or (rate, byte_rate, block_align) != (WAKE_CLIP_RATE, WAKE_CLIP_RATE * 2, 2)
        or data_size > MAX_WAKE_CLIP_DATA_BYTES
        or data_size % 2
        or data_size != len(data) - WAKE_CLIP_HEADER_BYTES
        or riff_size != len(data) - 8
    ):
        raise vol.Invalid("unexpected WAV layout")
    return data


def validate_wake_clip(msg: dict[str, Any]) -> tuple[dict[str, Any], int, str | None]:
    """Return a reported clip's metadata, its WAV size and upload path.

    The audio itself never rides the frame, which Home Assistant may log: a
    frame that carries it is invalid.
    """
    if "wav" in msg:
        raise vol.Invalid("WAV bytes are uploaded, not sent in the frame")
    body: dict[str, Any] = _WAKE_CLIP_BODY(msg)
    size: int = body.pop("bytes")
    upload: str | None = body.pop("upload", None)
    return body, size, upload


def verify_wake_clip(data: bytes, digest: str, size: int) -> bytes:
    """Return uploaded clip bytes that match their report, or raise ``vol.Invalid``."""
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise vol.Invalid("upload does not match its size or sha256")
    return _wake_clip_wav(data)
