"""Bounded, privacy-safe projection of the additive panel status contract."""

from __future__ import annotations

import json
import math
import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from .client_errors import InvalidResponseError
from .const import (
    MAX_ANDROID_INTEGER,
    MAX_STATUS_CAPABILITIES,
    MAX_STATUS_FAULT_DETAIL_LENGTH,
    MAX_STATUS_INTEGER,
    MAX_STATUS_REASON_CODES,
    MAX_STATUS_TOKEN_LENGTH,
    MAX_STATUS_WARNING_LENGTH,
    MAX_STATUS_WARNINGS,
    MAX_ZIGBEE_CPU_PERCENT,
    MIN_ANDROID_INTEGER,
)
from .panel_storage import StorageUsage, parse_storage_usage
from .release import strict_json_hooks
from .transport_protocol import _CODE_PATTERN, MAX_FEATURES
from .vendor_provisioning import META_PORTAL_DEVICES
from .webview import WebViewStatus, parse_webview

type StatusValue = str | bool | int | float | list[str] | None
type ComponentStatus = Mapping[str, StatusValue]
type FieldValidator = Callable[[object], StatusValue]

_TOKEN_PATTERN = re.compile(
    rf"^[A-Za-z0-9][A-Za-z0-9_.-]{{0,{MAX_STATUS_TOKEN_LENGTH - 1}}}\Z"
)
_FAULT_DETAIL_PATTERN = re.compile(
    rf"^[A-Za-z0-9_]{{1,{MAX_STATUS_FAULT_DETAIL_LENGTH}}}\Z"
)
_CERTIFICATE_UNTRUSTED_REFUSAL = "certificate_untrusted"


@dataclass(frozen=True, slots=True)
class PanelStatus:
    """Sanitized fields retained from one status response."""

    warning_count: int
    capability_count: int
    install_capability: str | None = None
    #: What the panel supports without a grant, as its hello's ``features``.
    features: frozenset[str] = frozenset()
    zigbee_gateway: ComponentStatus | None = None
    storage_health: ComponentStatus | None = None
    storage_usage: StorageUsage | None = None
    renderer: ComponentStatus | None = None
    home_ui: ComponentStatus | None = None
    camera: ComponentStatus | None = None
    power_safety: ComponentStatus | None = None
    panel_assistant_device: PanelDevice | None = None
    panel_assistant_hardware: ComponentStatus | None = None
    permissions: ComponentStatus | None = None
    proximity: ComponentStatus | None = None
    webview: WebViewStatus | None = None
    root_lost_since_boot: bool | None = None
    screen_lock_secure: bool | None = None
    # Why the panel's own session with Home Assistant is not up, as it reports it.
    transport_refusal: str | None = None
    #: Whether the app holds this Home Assistant's lease and keeps ADB off;
    #: None when the app does not say (released apps up to 1.0.2).
    network_adb_managed: bool | None = None
    #: Seconds until the owner's own Network ADB switch works despite the lease.
    network_adb_switch_wait_s: int | None = None
    #: Digest of what a restore of this panel would put back; None when the
    #: app does not report one (apps before Panel Assistant kept its backups).
    backup_fingerprint: str | None = None
    device_admin_active: bool | None = None
    device_admin_required: bool | None = None
    device_setup_complete: bool = False
    vendor_setup_required: bool | None = None
    #: Android's device codename (``Build.DEVICE``) and package verifier setting
    #: ("unset" when the panel has none); None when the app does not report them.
    device_codename: str | None = None
    package_verifier_enable: str | None = None
    #: Why the panel's ADB recovery is unavailable: the helper's fixed code (app
    #: 1.0.9 on); None when it is ready or the app does not say.
    adb_recovery_unavailable: str | None = None

    @property
    def meta_portal(self) -> bool:
        """Whether this is a Meta Portal, for older apps by its maker's name."""
        return self.device_codename in META_PORTAL_DEVICES or (
            self.panel_assistant_device is not None
            and self.panel_assistant_device.manufacturer == "Meta"
        )

    @property
    def certificate_untrusted(self) -> bool:
        """Report certificate rejection by the native connection or the renderer."""
        return self.transport_refusal == _CERTIFICATE_UNTRUSTED_REFUSAL or (
            self.renderer is not None and self.renderer.get("fault") == "tls_trust"
        )

    def as_dict(self) -> dict[str, object]:
        """Return a serializable copy suitable for diagnostics."""
        return {
            "warning_count": self.warning_count,
            "capability_count": self.capability_count,
            "install_capability": self.install_capability,
            "features": sorted(self.features),
            "root_lost_since_boot": self.root_lost_since_boot,
            "screen_lock_secure": self.screen_lock_secure,
            "transport_refusal": self.transport_refusal,
            "backup_fingerprint": self.backup_fingerprint,
            "device_admin": {
                "active": self.device_admin_active,
                "required": self.device_admin_required,
            },
            "vendor_setup_required": self.vendor_setup_required,
            "device_codename": self.device_codename,
            "package_verifier_enable": self.package_verifier_enable,
            "adb_recovery_unavailable": self.adb_recovery_unavailable,
            "zigbee_gateway": _copy_component(self.zigbee_gateway),
            "storage_health": _copy_component(self.storage_health),
            "storage_usage": (
                self.storage_usage.as_dict() if self.storage_usage is not None else None
            ),
            "renderer": _copy_component(self.renderer),
            "home_ui": _copy_component(self.home_ui),
            "camera": _copy_component(self.camera),
            "power_safety": _copy_component(self.power_safety),
            "permissions": _copy_component(self.permissions),
            "proximity": _copy_component(self.proximity),
            "webview": self.webview.as_dict() if self.webview is not None else None,
            "panel_assistant_device": (
                self.panel_assistant_device.as_dict()
                if self.panel_assistant_device is not None
                else None
            ),
            "panel_assistant_hardware": _copy_component(self.panel_assistant_hardware),
        }


@dataclass(frozen=True, slots=True)
class PanelCachedUpdate:
    """One stable update target offered to a panel, without release metadata."""

    current_version: str
    target_version: str
    tag: str


@dataclass(frozen=True, slots=True)
class PanelDevice:
    """Presentation-only device facts for one Home Assistant device card.

    Every field is optional because the panel omits anything it cannot state safely, and
    older panels omit the whole object. None of these values is an identity.
    """

    name: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    hw_version: str | None = None
    area: str | None = None

    def as_dict(self) -> dict[str, str | None]:
        """Return the small projection used by diagnostics."""
        return {
            "name": self.name,
            "manufacturer": self.manufacturer,
            "model": self.model,
            "hw_version": self.hw_version,
            "area": self.area,
        }


def _copy_component(component: ComponentStatus | None) -> dict[str, StatusValue] | None:
    if component is None:
        return None
    return {
        key: list(value) if isinstance(value, list) else value
        for key, value in component.items()
    }


def _token(value: object) -> str:
    if not isinstance(value, str) or _TOKEN_PATTERN.fullmatch(value) is None:
        raise InvalidResponseError
    return value


def _nullable_token(value: object) -> str | None:
    return None if value is None else _token(value)


def _fault_detail(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or _FAULT_DETAIL_PATTERN.fullmatch(value) is None:
        raise InvalidResponseError
    return value


def _short_text(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > MAX_STATUS_TOKEN_LENGTH
        or any(ord(character) < 32 or ord(character) == 127 for character in value)
    ):
        raise InvalidResponseError
    return value


def _nullable_short_text(value: object) -> str | None:
    return None if value is None else _short_text(value)


def _nullable_zigbee_role(value: object) -> str | None:
    if value is None:
        return None
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 64
        or any(ord(character) < 32 or ord(character) == 127 for character in value)
    ):
        raise InvalidResponseError
    return value


def _boolean(value: object) -> bool:
    if not isinstance(value, bool):
        raise InvalidResponseError
    return value


def _nullable_boolean(value: object) -> bool | None:
    return None if value is None else _boolean(value)


def _nonnegative_integer(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidResponseError
    if not 0 <= value <= MAX_STATUS_INTEGER:
        raise InvalidResponseError
    return value


def _nullable_nonnegative_integer(value: object) -> int | None:
    return None if value is None else _nonnegative_integer(value)


def _nullable_android_integer(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidResponseError
    if not MIN_ANDROID_INTEGER <= value <= MAX_ANDROID_INTEGER:
        raise InvalidResponseError
    return value


def _nonnegative_number(value: object) -> int | float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise InvalidResponseError
    if not 0 <= value <= MAX_STATUS_INTEGER or not math.isfinite(value):
        raise InvalidResponseError
    return value


def _nullable_nonnegative_number(value: object) -> int | float | None:
    return None if value is None else _nonnegative_number(value)


def _nullable_percent(value: object) -> int | float | None:
    result = _nullable_nonnegative_number(value)
    if result is not None and result > 100:
        raise InvalidResponseError
    return result


def _nullable_zigbee_cpu_percent(value: object) -> int | None:
    result = _nullable_nonnegative_integer(value)
    if result is not None and result > MAX_ZIGBEE_CPU_PERCENT:
        raise InvalidResponseError
    return result


def _nullable_port(value: object) -> int | None:
    if value is None:
        return None
    result = _nonnegative_integer(value)
    if not 1 <= result <= 65535:
        raise InvalidResponseError
    return result


_DEVICE_FIELD_NAMES = ("name", "manufacturer", "model", "hw_version", "area")
MAX_STATUS_DEVICE_FIELD_LENGTH = 128


def _reason_codes(value: object) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_STATUS_REASON_CODES:
        raise InvalidResponseError
    return [_token(item) for item in value]


_MAC_PATTERN = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}\Z")
_MAX_NETWORK_MACS = 4


def _network_macs(value: object) -> list[str]:
    """Keep the addresses in the app's grammar and drop the rest.

    A link is a nicety, so an address a later app writes differently costs only
    that link, never the panel's whole status.
    """
    if not isinstance(value, list):
        return []
    macs = [
        item for item in value if isinstance(item, str) and _MAC_PATTERN.match(item)
    ]
    return macs[:_MAX_NETWORK_MACS]


def _panel_device(root: Mapping[str, object]) -> PanelDevice | None:
    """Parse the additive device projection: presentation text, never identity."""
    if "panel_assistant_device" not in root:
        return None
    value = root["panel_assistant_device"]
    if not isinstance(value, dict) or set(value) - set(_DEVICE_FIELD_NAMES):
        raise InvalidResponseError
    fields: dict[str, str] = {}
    for name in _DEVICE_FIELD_NAMES:
        if name not in value:
            continue
        raw = value[name]
        if name == "area" and isinstance(raw, str) and raw.strip().casefold() == "null":
            continue
        # The panel drops a field it cannot state safely, so a present but unusable
        # value is a contract breach, not something to quietly clean up here.
        if (
            not isinstance(raw, str)
            or not raw
            or len(raw) > MAX_STATUS_DEVICE_FIELD_LENGTH
            or raw != raw.strip()
            or any(unicodedata.category(character).startswith("C") for character in raw)
        ):
            raise InvalidResponseError
        fields[name] = raw
    if not fields:
        return None
    return PanelDevice(**fields)


# A sibling of `panel_assistant_device` rather than new keys inside it, because that
# object refuses unknown keys and every released integration would fail the whole
# status. Unknown top-level objects and unknown keys here are discarded, so a panel
# may send this, or add to it, whatever integration it talks to.
_HARDWARE_FIELDS: dict[str, FieldValidator] = {
    # The vendor's own firmware number (Android `Build.DISPLAY`).
    "firmware": _short_text,
    "android_release": _short_text,
    # The exact model where one profile covers several (NSPanel Pro 86P or 120P).
    "model_variant": _short_text,
    # The hardware serial when the panel can read it, else its Android ID.
    "serial_number": _short_text,
    # Its Wi-Fi and Ethernet hardware addresses, which another integration's device
    # for the same panel carries too.
    "network_macs": _network_macs,
}

_ZIGBEE_FIELDS: dict[str, FieldValidator] = {
    "state": _token,
    "firmware": _nullable_short_text,
    "product_version": _nullable_short_text,
    "gateway_layout": _token,
    "gateway_package_version": _nullable_short_text,
    "joined": _nullable_boolean,
    "role": _nullable_zigbee_role,
    "gateway_cpu_percent": _nullable_zigbee_cpu_percent,
    "guard_cpu_percent": _nullable_zigbee_cpu_percent,
    "restart_count_10m": _nonnegative_integer,
    "containment_result": _token,
    "recursive_watchdog_assignment": _boolean,
}

_STORAGE_FIELDS: dict[str, FieldValidator] = {
    "state": _token,
    "pressure_state": _token,
    "usable_bytes": _nullable_nonnegative_integer,
    "total_bytes": _nullable_nonnegative_integer,
    "used_percent": _nullable_percent,
    "database_bytes": _nullable_nonnegative_integer,
    "wal_bytes": _nullable_nonnegative_integer,
    "page_size_bytes": _nullable_nonnegative_integer,
    "page_count": _nullable_nonnegative_integer,
    "freelist_count": _nullable_nonnegative_integer,
    "schema_version": _nullable_nonnegative_integer,
    "quick_check": _token,
    "auto_vacuum": _token,
    "checked_at": _nullable_nonnegative_integer,
    "failure": _nullable_token,
    "failure_operation": _nullable_token,
}

_RENDERER_FIELDS: dict[str, FieldValidator] = {
    "mode": _token,
    "state": _token,
    "outcome": _token,
    "fault": _token,
    "fault_detail": _fault_detail,
    "recovery": _token,
    "transport": _token,
    "address_family_policy": _token,
    "observed_age_ms": _nullable_nonnegative_integer,
    "process_age_ms": _nonnegative_integer,
    "package_updated_age_ms": _nullable_nonnegative_integer,
    "rendered": _boolean,
    "theme_policy": _token,
    "theme_effective": _nullable_token,
    "theme_overridden": _boolean,
    # The entity hold keeping the built-in dashboard off screen, or the one it was
    # released from past its time limit; absent from apps that predate it.
    "entity_hold": _nullable_token,
    "entity_hold_state": _nullable_token,
    "entity_hold_age_ms": _nullable_nonnegative_integer,
}


def _home_ui_state(value: object) -> str:
    if value not in ("ready", "setup", "blocked", "unknown"):
        raise InvalidResponseError
    return str(value)


_HOME_UI_FIELDS: dict[str, FieldValidator] = {
    "state": _home_ui_state,
    "reason": _token,
    "evidence": _token,
}


PERMISSION_NAMES = frozenset(
    {
        "notifications",
        "write_settings",
        "overlay",
        "accessibility",
        "microphone",
        "camera",
    }
)


def _permission_state(value: object) -> str:
    if value not in ("held", "missing", "not_required", "unreadable"):
        raise InvalidResponseError
    return str(value)


PROXIMITY_STATES = frozenset(
    {"calibration_required", "calibrating", "learning", "ready", "source_unavailable"}
)


def _proximity_state(value: object) -> str:
    if value not in PROXIMITY_STATES:
        raise InvalidResponseError
    return str(value)


_PROXIMITY_FIELDS: dict[str, FieldValidator] = {
    "state": _proximity_state,
    "wake_ready": _boolean,
}


def running_renderer(status: PanelStatus) -> str:
    """Panels predating renderer reporting run the system WebView."""
    return (status.webview.renderer_engine if status.webview else None) or "webview"


def can_ring(status: PanelStatus | None) -> bool:
    """Only the built-in WebView shows the call card. Try if not yet known."""
    return status is None or (
        running_renderer(status) == "webview"
        and (status.renderer is None or status.renderer.get("mode") == "builtin")
    )


def web_viewer_too_old(status: PanelStatus | None) -> bool:
    """Whether the panel says its WebView cannot open the dashboard at all.

    The app checks this before it loads the page, and only another engine
    changes the answer.
    """
    renderer = status.renderer if status is not None else None
    return renderer is not None and renderer.get("outcome") == "bridge_unavailable"


def home_ui_allows(status: PanelStatus, *, setup: bool = False) -> bool:
    """Accept only a fresh, complete HOME proof for this completion path.

    Outside setup, a built-in dashboard must also be rendered: its activity
    is in front, and so reads ready, while it still shows a status screen
    before the Home Assistant frontend connects.
    """
    if setup:
        return status.home_ui is not None and status.home_ui.get("state") in (
            "ready",
            "setup",
        )
    renderer = status.renderer
    return (
        status.home_ui is not None
        and status.home_ui.get("state") == "ready"
        and (
            renderer is None
            or renderer.get("mode") != "builtin"
            or renderer.get("state") == "rendered"
        )
    )


_CAMERA_FIELDS: dict[str, FieldValidator] = {
    "state": _token,
    "outcome": _token,
    "fault": _token,
    "fault_detail": _fault_detail,
    "recovery": _token,
    "clients": _nonnegative_integer,
    "last_frame_age_ms": _nullable_nonnegative_integer,
    "consecutive_failures": _nonnegative_integer,
    "indication": _token,
    "live": _boolean,
    "stream_clients": _nonnegative_integer,
    "stream_port": _nullable_port,
    "encoder": _nullable_short_text,
    "encode_width": _nullable_nonnegative_integer,
    "encode_height": _nullable_nonnegative_integer,
    "encode_fps": _nullable_nonnegative_integer,
    "encode_kbps": _nullable_nonnegative_integer,
    "delivered_fps": _nullable_nonnegative_number,
    "delivered_kbps": _nullable_nonnegative_integer,
}

_POWER_FIELDS: dict[str, FieldValidator] = {
    "state": _token,
    "warning": _boolean,
    "repair_capability": _token,
    "repair_available": _boolean,
    "manual_only": _boolean,
    "acknowledge_available": _boolean,
    "acknowledged": _boolean,
    "reason_codes": _reason_codes,
    "keep_awake_configured": _boolean,
    "wake_lock_held": _boolean,
    "wifi_lock_required": _boolean,
    "wifi_lock_held": _boolean,
    "prevent_idle_dim_configured": _boolean,
    "screen_off_timeout_ms": _nullable_android_integer,
    "interactive": _nullable_boolean,
    "power_source": _token,
    "plugged_mask": _nullable_nonnegative_integer,
    "stay_on_while_plugged_in": _nullable_android_integer,
    "stay_on_effective": _nullable_boolean,
    "device_idle": _nullable_boolean,
    "doze_exempt": _nullable_boolean,
    "screen_off_mechanism": _token,
}


def _sanitize_component(
    root: Mapping[str, object],
    name: str,
    fields: Mapping[str, FieldValidator],
    required: frozenset[str],
    *,
    nullable: bool = False,
) -> dict[str, StatusValue] | None:
    if name not in root:
        return None
    value = root[name]
    if value is None and nullable:
        return None
    if not isinstance(value, dict) or not required.issubset(value):
        raise InvalidResponseError
    return {
        field: validator(value[field])
        for field, validator in fields.items()
        if field in value
    }


def _validate_original_arrays(root: Mapping[str, object]) -> tuple[int, int]:
    warnings = root.get("warnings")
    capabilities = root.get("capabilities")
    if not isinstance(warnings, list) or len(warnings) > MAX_STATUS_WARNINGS:
        raise InvalidResponseError
    if (
        not isinstance(capabilities, list)
        or len(capabilities) > MAX_STATUS_CAPABILITIES
    ):
        raise InvalidResponseError
    for warning in warnings:
        if not isinstance(warning, str) or len(warning) > MAX_STATUS_WARNING_LENGTH:
            raise InvalidResponseError
    for capability in capabilities:
        if not isinstance(capability, dict):
            raise InvalidResponseError
        for field, limit in (("name", 128), ("note", 512), ("color", 32)):
            value = capability.get(field)
            if value is not None and (
                not isinstance(value, str) or not value or len(value) > limit
            ):
                raise InvalidResponseError
    return len(warnings), len(capabilities)


def _features(value: object) -> frozenset[str]:
    """Keep the stated feature codes; anything malformed states none."""
    if not isinstance(value, list) or len(value) > MAX_FEATURES:
        return frozenset()
    if not all(
        isinstance(code, str) and _CODE_PATTERN.fullmatch(code) for code in value
    ):
        return frozenset()
    return frozenset(value)


def _transport_refusal(value: object) -> str | None:
    if not isinstance(value, dict):
        return None
    refusal = value.get("refusal")
    if refusal == _CERTIFICATE_UNTRUSTED_REFUSAL and value.get("phase") != "waiting":
        return None
    if isinstance(refusal, str) and re.fullmatch(r"[a-z_]{1,64}", refusal):
        return refusal
    return None


def _recovery_unavailable(value: object) -> str | None:
    """A fixed lowercase code only; anything else counts as absent."""
    if isinstance(value, str) and re.fullmatch(r"[a-z][a-z_]{0,31}", value):
        return value
    return None


def _network_adb(value: object) -> dict[str, Any]:
    """Keep the app's ADB lease report; anything malformed counts as absent."""
    if not isinstance(value, dict):
        return {}
    managed = value.get("managed")
    wait = value.get("owner_switch_wait_s")
    return {
        "network_adb_managed": managed if isinstance(managed, bool) else None,
        "network_adb_switch_wait_s": (
            wait
            if isinstance(wait, int)
            and not isinstance(wait, bool)
            and 0 <= wait <= MAX_STATUS_INTEGER
            else None
        ),
    }


_FINGERPRINT = re.compile(r"[0-9a-f]{64}")


def parse_backup_fingerprint(value: object) -> str | None:
    """The reported backup fingerprint; anything that is not a digest is none."""
    if not isinstance(value, dict):
        return None
    fingerprint = value.get("fingerprint")
    if isinstance(fingerprint, str) and _FINGERPRINT.fullmatch(fingerprint):
        return fingerprint
    return None


def _parse_device_setup(value: object) -> tuple[bool | None, bool | None, bool]:
    """Parse ``device_setup`` commissioning facts into (active, required, complete).

    Completion needs explicit JSON booleans from the app: vendor setup not
    required, and device admin matching whether the profile's screen-off route
    can use it (older apps omit ``admin_required`` and require active).
    """
    if not isinstance(value, dict):
        return None, None, False
    raw_active = value.get("admin_active")
    raw_required = value.get("admin_required")
    raw_vendor = value.get("vendor_setup_required")
    admin_active = raw_active if isinstance(raw_active, bool) else None
    admin_required = raw_required if isinstance(raw_required, bool) else None
    if "admin_required" in value and admin_required is None:
        return admin_active, None, False
    if admin_active is None or not isinstance(raw_vendor, bool):
        return admin_active, admin_required, False
    expected_admin = True if admin_required is None else admin_required
    return (
        admin_active,
        admin_required,
        raw_vendor is False and admin_active is expected_admin,
    )


def _setup_facts(value: object) -> dict[str, Any]:
    """The other ``device_setup`` facts; one that is not usable is unknown."""
    if not isinstance(value, dict):
        return {}

    def text(key: str) -> str | None:
        try:
            return _short_text(value.get(key))
        except InvalidResponseError:
            return None

    required = value.get("vendor_setup_required")
    return {
        "vendor_setup_required": required if isinstance(required, bool) else None,
        "device_codename": text("device"),
        "package_verifier_enable": text("package_verifier_enable"),
    }


def parse_status_response(body: str) -> PanelStatus:
    """Parse status JSON and retain only bounded, privacy-safe known fields."""
    try:
        parsed = json.loads(
            body,
            **strict_json_hooks(InvalidResponseError),
        )
    except InvalidResponseError:
        raise
    except (json.JSONDecodeError, RecursionError, TypeError, ValueError) as err:
        raise InvalidResponseError from err

    if not isinstance(parsed, dict):
        raise InvalidResponseError
    warning_count, capability_count = _validate_original_arrays(parsed)
    install_capability = parsed.get("install_capability")
    if install_capability not in (None, "api", "none"):
        raise InvalidResponseError

    admin_active, admin_required, setup_complete = _parse_device_setup(
        parsed.get("device_setup")
    )

    renderer = _sanitize_component(
        parsed, "renderer", _RENDERER_FIELDS, frozenset({"mode", "state"})
    )
    return PanelStatus(
        warning_count=warning_count,
        capability_count=capability_count,
        install_capability=install_capability,
        features=_features(parsed.get("features")),
        root_lost_since_boot=_nullable_boolean(parsed.get("root_lost_since_boot")),
        screen_lock_secure=_nullable_boolean(parsed.get("screen_lock_secure")),
        transport_refusal=_transport_refusal(parsed.get("panel_assistant_transport")),
        adb_recovery_unavailable=_recovery_unavailable(
            parsed.get("adb_recovery_unavailable")
        ),
        **_network_adb(parsed.get("network_adb")),
        backup_fingerprint=parse_backup_fingerprint(parsed.get("backup")),
        device_admin_active=admin_active,
        device_admin_required=admin_required,
        device_setup_complete=setup_complete,
        **_setup_facts(parsed.get("device_setup")),
        zigbee_gateway=_sanitize_component(
            parsed,
            "zigbee_gateway",
            _ZIGBEE_FIELDS,
            frozenset({"state"}),
            nullable=True,
        ),
        storage_health=_sanitize_component(
            parsed, "storage_health", _STORAGE_FIELDS, frozenset({"state"})
        ),
        storage_usage=parse_storage_usage(parsed.get("storage_usage")),
        renderer=renderer,
        home_ui=_sanitize_component(
            parsed,
            "home_ui",
            _HOME_UI_FIELDS,
            frozenset({"state", "reason", "evidence"}),
        ),
        camera=_sanitize_component(
            parsed, "camera", _CAMERA_FIELDS, frozenset({"state"})
        ),
        power_safety=_sanitize_component(
            parsed, "power_safety", _POWER_FIELDS, frozenset({"state"})
        ),
        panel_assistant_device=_panel_device(parsed),
        panel_assistant_hardware=_sanitize_component(
            parsed, "panel_assistant_hardware", _HARDWARE_FIELDS, frozenset()
        ),
        permissions=_sanitize_component(
            parsed,
            "permissions",
            dict.fromkeys(PERMISSION_NAMES, _permission_state),
            frozenset(),
        ),
        proximity=_sanitize_component(
            parsed, "proximity", _PROXIMITY_FIELDS, frozenset({"state"})
        ),
        webview=replace(
            parse_webview(parsed["webview"]),
            bridge_unavailable=renderer is not None
            and renderer.get("outcome") == "bridge_unavailable",
        )
        if parsed.get("webview") is not None
        else None,
    )
