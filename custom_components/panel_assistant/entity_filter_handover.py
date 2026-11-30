"""Dormant, bounded preparation of one panel's confirmed filter baseline."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any, Literal, cast
from urllib.parse import urlsplit

from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import instance_id

from .const import CONF_TRANSPORT_USER_ID, DOMAIN
from .entity_filter_analyzer import MAX_ENTITY_IDS, is_entity_id
from .entity_filter_consumption import ConsumptionReceipt
from .entity_filter_delivery import EntityFilterDelivery, FilterDeliveryResult
from .entity_filter_delivery_plan import PanelFilterPlan, async_plan_panel_filter
from .entity_filter_documents import DATA_DOCUMENTS, SCOPE_LIMIT
from .entity_filter_evidence import dashboard_metadata
from .entity_filter_observations import ObservationError, validate_applied
from .entity_filter_seed_schema import (
    LegacyPinOwnershipError,
    ManualEditError,
    SeedInventory,
    SeedManualIntent,
    SeedPanelSnapshot,
)
from .entity_filter_shadow import filter_hash
from .entity_filter_source import source_identity
from .transport_sessions import (
    DATA_TRANSPORT,
    async_get_sessions,
    async_manage,
    session_manages,
)

COLLECTION_TIMEOUT = 20.0
_PAGE_SIZE = 500
_MAX_RESPONSE_BYTES = 192 * 1024
_HEX64 = re.compile(r"[0-9a-f]{64}")
_HEX16 = re.compile(r"[0-9a-f]{16}")
_NATIVE_HASH = (
    "DashboardConfigurationLint.revision/"
    "EntityLearningProtocol.canonical+SHA-256-first-8-bytes"
)
_NATIVE_WHITESPACE = (
    "\t\n\v\f\r\x1c\x1d\x1e\x1f\x20\xa0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
)
_SETTING_TYPES = {
    "dashboard_entity_instance": "string",
    "dashboard_entity_instance_origin": "string",
    "dashboard_entity_instance_uuid": "string",
    "dashboard_entity_dashboard_path": "string",
    "dashboard_entity_filter_ids": "string",
    "dashboard_entity_filter_enabled": "boolean",
    "dashboard_entity_filter_instance": "string",
    "dashboard_entity_learning_applied": "boolean",
    "dashboard_entity_applied_instance": "string",
    "dashboard_entity_overrides": "string",
    "dashboard_entity_override_instance": "string",
    "dashboard_entity_initial_activation_pending": "boolean",
}


@dataclass(frozen=True)
class PanelHandoverPreparation:
    """Confirmed preparation only; this result grants no dispatch authority."""

    entry_id: str
    status: Literal["prepared", "unavailable"]
    reason: str | None
    plan: PanelFilterPlan | None = None
    _delivery: _PreparedDelivery | None = field(default=None, repr=False, compare=False)

    @property
    def applied(self) -> MappingProxyType[str, Any] | None:
        """Copy the captured flat native status for dormant scheduling decisions."""
        if (
            self.status != "prepared"
            or self._delivery is None
            or self.plan is not self._delivery.plan
            or self.entry_id != self._delivery.plan.entry_id
        ):
            return None
        return MappingProxyType(dict(self._delivery.capture.status["applied"]))

    async def async_current(self) -> bool:
        """Authorize this original preparation before reporting convergence."""
        if self.applied is None or self._delivery is None:
            return False
        return await self._delivery.authorize()


class _Unavailable(Exception):
    """The original read cannot establish a complete, stable baseline."""


@dataclass(frozen=True)
class _Capture:
    service: Any
    sessions: Any
    session: Any
    token: str
    connection: Any
    user_id: str
    entry_data: dict[str, Any]
    panel: dict[str, Any]
    scope: tuple[str, ...]
    home: str
    published: Any
    document: dict[str, Any]
    status: dict[str, Any]
    instance: str
    instance_uuid: str
    reported_status: dict[str, Any] | None
    consumption: ConsumptionReceipt | None = None
    unreadable_baseline: frozenset[str] = frozenset()


@dataclass(frozen=True)
class _PreparedDelivery:
    """Keep the original confirmed preparation until explicit delivery."""

    hass: HomeAssistant
    capture: _Capture
    plan: PanelFilterPlan
    transport: EntityFilterDelivery
    first_set_target: tuple[str, str, str] | None = None
    legacy_add_policy: tuple[bool, bool] | None = None

    def current(self) -> bool:
        """Check published identity cheaply; final authorization owns the lock."""
        capture = self.capture
        service = capture.service
        return (
            self.hass.data.get(DOMAIN, {}).get(DATA_DOCUMENTS) is service
            and _panel_binding(service.panels.get(self.plan.entry_id))
            == _panel_binding(capture.panel)
            and tuple(sorted(set(service.scopes.get(self.plan.entry_id, ()))))
            == capture.scope
            and _capture_status_current(capture)
            and _first_set_current(capture, capture.connection.user)
            and all(
                service.context_fence(row.dashboard) == row.context
                and service.documents.get(row.dashboard, {}).get("revision")
                == row.revision
                and service.documents.get(row.dashboard, {}).get("edit_revision")
                == row.edit_revision
                for row in capture.published.documents
            )
        )

    async def authorize(self) -> bool:
        """Recheck the original capture after preparation, before enqueue."""
        async with self.capture.service.lock:
            return await _current(
                self.hass, self.plan.entry_id, self.capture, set(self.plan.entity_ids)
            )


def _integer(value: Any, low: int, high: int = (1 << 63) - 1) -> bool:
    return type(value) is int and low <= value <= high


def _panel_binding(panel: dict[str, Any] | None) -> dict[str, Any] | None:
    """Keep scope inputs stable while routine reports advance their accounting."""
    if panel is None:
        return None
    return {
        key: value
        for key, value in panel.items()
        if key not in {"reported", "running_seconds"}
    }


def _text(value: Any, maximum: int) -> str:
    if not isinstance(value, str) or len(value.encode("utf-8")) > maximum:
        raise _Unavailable("invalid_native_evidence")
    return value


def _path(value: Any) -> str:
    text = _text(value, 4096)
    if not text.strip() or any(ord(char) < 32 or ord(char) == 127 for char in text):
        raise _Unavailable("invalid_native_custody")
    return text


def _ids(value: Any, maximum: int = MAX_ENTITY_IDS) -> tuple[str, ...]:
    if (
        not isinstance(value, list)
        or len(value) > maximum
        or any(type(item) is not str or not is_entity_id(item) for item in value)
        or value != sorted(set(value))
    ):
        raise _Unavailable("invalid_native_evidence")
    return tuple(value)


def _stored_ids(value: str) -> tuple[str, ...]:
    # Kotlin lineSequence recognizes CR/LF only; trim uses Char.isWhitespace.
    # Keep that grammar separate from the already normalized receipt arrays.
    lines = re.split(r"\r\n|\r|\n", value)
    trimmed = [line.strip(_NATIVE_WHITESPACE) for line in lines]
    return _ids(sorted({line for line in trimmed if line}))


def _native_json(value: Any) -> str:
    """Match Android JSONObject quoting used by the existing custody producer.

    Evidence envelopes contain only strings, booleans, null and bounded integers.
    The source is an exact string in this envelope, not reserialized parsed JSON.
    Android quotes forward slashes, including those inside that source string.
    """
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).replace("/", "\\/")


def _verify_hash(value: Any, algorithm: str, body: dict[str, Any]) -> None:
    if (
        not isinstance(value, dict)
        or set(value) != {"algorithm", "sha256"}
        or value["algorithm"] != algorithm
        or not isinstance(value["sha256"], str)
        or _HEX64.fullmatch(value["sha256"]) is None
        or hashlib.sha256((algorithm + "\n" + _native_json(body)).encode()).hexdigest()
        != value["sha256"]
    ):
        raise _Unavailable("native_evidence_hash_mismatch")


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _Unavailable("invalid_native_source")
        result[key] = value
    return result


def _source(raw: str) -> Any:
    def invalid(_value: str) -> Any:
        raise _Unavailable("invalid_native_source")

    parsed = json.loads(raw, object_pairs_hook=_unique_pairs, parse_constant=invalid)
    if not isinstance(parsed, dict):
        raise _Unavailable("invalid_native_source")
    return parsed


def _status(session: Any, dashboards: tuple[str, ...]) -> dict[str, Any]:
    status = session.filter_status
    if (
        not isinstance(status, dict)
        or set(status) != {"dashboard", "view", "applied", "received_at"}
        or status["dashboard"] not in dashboards
        or type(status["view"]) is not str
        or len(status["view"]) > 255
        or type(status["received_at"]) is not str
        or not status["received_at"]
    ):
        raise _Unavailable("native_status_unavailable")
    try:
        validate_applied(status["applied"])
    except ObservationError as err:
        raise _Unavailable("native_status_unavailable") from err
    return copy.deepcopy(status)


def _reported_status_matches(current: Any, captured: dict[str, Any]) -> bool:
    """Allow a fresh receipt of the same dashboard, view and applied facts."""
    return (
        isinstance(current, dict)
        and current.keys() == captured.keys()
        and isinstance(current.get("received_at"), str)
        and bool(current["received_at"])
        and all(
            current[key] == value
            for key, value in captured.items()
            if key != "received_at"
        )
    )


def _capture_status_current(capture: _Capture) -> bool:
    """A managed first-intent read is not a fabricated WebView report."""
    if capture.reported_status is None:
        return capture.session.filter_status is None
    return _reported_status_matches(
        capture.session.filter_status, capture.reported_status
    )


def _native_status_snapshot(value: dict[str, Any]) -> dict[str, Any]:
    """Exclude cumulative traffic measurements from the native inventory fence."""
    snapshot = copy.deepcopy(value)
    runtime = snapshot.get("runtime")
    traffic = runtime.get("traffic") if isinstance(runtime, dict) else None
    if isinstance(traffic, dict):
        for key in (
            "batches",
            "sampleMs",
            "frames",
            "frameChars",
            "payloadBytes",
            "entityUpdates",
            "processingMicros",
            "observerMicros",
        ):
            traffic.pop(key, None)
    return snapshot


def _home_setting(values: dict[str, Any], expected: str) -> None:
    settings = values.get("settings")
    if not isinstance(settings, dict) or settings.get("home_dashboard") != expected:
        raise _Unavailable("native_home_changed")


def _add_policy(
    values: dict[str, Any], status: dict[str, Any]
) -> tuple[bool, bool] | None:
    """Read current settings; filtered status independently reports the same choices."""
    policy = None
    for source, prefix in (
        (values["settings"], "dashboard_entity_"),
        (status.get("learning", {}), ""),
    ):
        static, runtime = prefix + "auto_static", prefix + "auto_runtime"
        if static not in source and runtime not in source:
            continue  # Older callers may expose neither setting.
        pair = (source.get(static), source.get(runtime))
        if type(pair[0]) is not bool or type(pair[1]) is not bool:
            raise _Unavailable("native_add_policy_unavailable")
        if policy is not None and pair != policy:
            raise _Unavailable("native_inventory_changed")
        policy = pair
    return policy


def _filter_status(value: dict[str, Any], capture: _Capture) -> None:
    learning, runtime = value.get("learning"), value.get("runtime")
    if (
        not isinstance(learning, dict)
        or not isinstance(runtime, dict)
        or type(value.get("enabled")) is not bool
        or learning.get("mode") not in {"automatic", "manual"}
        or type(learning.get("requested_enabled")) is not bool
        or learning.get("stream_mode") not in {"filtered", "unfiltered", "held"}
    ):
        raise _Unavailable("native_status_unavailable")
    applied = capture.status["applied"]
    if (
        applied["authority"] not in {"panel", "server"}
        or value["enabled"] is not True
        or learning["mode"] != "automatic"
        or learning["requested_enabled"] is not True
        or learning["stream_mode"] != "filtered"
        or applied["stream"] != "filtered"
        or applied["pending"] is not None
        or runtime.get("active") is not True
        or learning.get("renderer_hold_released") is not False
    ):
        raise _Unavailable("target_not_commandable")


def _first_set_ready(capture: _Capture) -> None:
    """Require a static scope or the current receipt for its one supported finding."""
    if capture.consumption is None and _has_present_findings(capture):
        raise _Unavailable("first_set_audit_required")


def _has_present_findings(capture: _Capture) -> bool:
    return any(
        row.get("present", True)
        for key in capture.scope
        for row in capture.service.documents.get(key, {}).get("findings", ())
    )


def _first_set_current(capture: _Capture, user: Any) -> bool:
    if not capture.status or capture.status["applied"]["stream"] == "filtered":
        return True
    if capture.consumption is None:
        return not _has_present_findings(capture)
    return (
        capture.service.observations.current_consumption(
            capture.session, capture.home, user
        )
        is capture.consumption
    )


def _raw_settings(custody: dict[str, Any]) -> dict[str, str | None]:
    raw = custody.get("raw_settings")
    if not isinstance(raw, dict) or set(raw) != set(_SETTING_TYPES):
        raise _Unavailable("invalid_native_custody")
    values: dict[str, str | None] = {}
    byte_count = 0
    for key, kind in _SETTING_TYPES.items():
        row = raw[key]
        if row is None:
            values[key] = None
            continue
        if (
            not isinstance(row, dict)
            or set(row) != {"value_type", "value_text", "updated_at"}
            or row["value_type"] != kind
            or not _integer(row["updated_at"], 0)
        ):
            raise _Unavailable("invalid_native_custody")
        text = _text(row["value_text"], 65536)
        if kind == "boolean" and text not in {"0", "1"}:
            raise _Unavailable("invalid_native_custody")
        byte_count += len(key.encode()) + len(kind.encode()) + len(text.encode())
        values[key] = text
    if byte_count > 65536:
        raise _Unavailable("invalid_native_custody")
    return values


def _owner_instance(value: str | None) -> str:
    if value is None:
        return ""
    length, separator, rest = value.partition(":")
    if not separator or not length.isdecimal() or not 0 < int(length) <= len(rest):
        return ""
    return rest[: int(length)]


def _manual(
    custody: dict[str, Any], raw: dict[str, str | None]
) -> tuple[SeedManualIntent, ...]:
    rows, ignored = custody.get("manual"), custody.get("ignored")
    if not isinstance(rows, list) or len(rows) > 10000:
        raise _Unavailable("invalid_native_custody")
    flags: dict[str, tuple[bool, bool]] = {}
    previous = None
    byte_count = 0
    for row in rows:
        if (
            not isinstance(row, dict)
            or set(row) != {"path", "entity_id", "pinned", "excluded"}
            or type(row["entity_id"]) is not str
            or not is_entity_id(row["entity_id"])
            or type(row["pinned"]) is not bool
            or type(row["excluded"]) is not bool
            or not (row["pinned"] or row["excluded"])
        ):
            raise _Unavailable("invalid_native_custody")
        key = (_path(row["path"]), _text(row["entity_id"], 255))
        if previous is not None and key <= previous:
            raise _Unavailable("invalid_native_custody")
        previous = key
        byte_count += len(key[0].encode()) + len(key[1].encode())
        pinned, excluded = flags.get(row["entity_id"], (False, False))
        flags[row["entity_id"]] = pinned or row["pinned"], excluded or row["excluded"]
    if byte_count > 65536 or not isinstance(ignored, list) or len(ignored) > 128:
        raise _Unavailable("invalid_native_custody")
    previous = None
    byte_count = 0
    for row in ignored:
        if (
            not isinstance(row, dict)
            or set(row) != {"path", "fingerprint", "ignored_at"}
            or type(row["fingerprint"]) is not str
            or _HEX16.fullmatch(row["fingerprint"]) is None
            or not _integer(row["ignored_at"], 0)
        ):
            raise _Unavailable("invalid_native_custody")
        key = (_path(row["path"]), row["fingerprint"])
        if previous is not None and key <= previous:
            raise _Unavailable("invalid_native_custody")
        previous = key
        byte_count += len(key[0].encode()) + len(key[1].encode())
    if byte_count > 65536:
        raise _Unavailable("invalid_native_custody")
    # The backup-safe intent map is also complete instance-owned intent. Preserve
    # an orphan there even when catalogue rows have not yet been reconciled.
    overrides = raw["dashboard_entity_overrides"] or ""
    effective: dict[str, str] = {}
    for line in re.split(r"\r\n|\r|\n", overrides):
        if not line or line[0] not in {"+", "-"}:
            continue
        entity_id = line[1:].strip(_NATIVE_WHITESPACE)
        if entity_id:
            effective[entity_id] = line[0]
    for entity_id, marker in effective.items():
        if not is_entity_id(entity_id):
            raise _Unavailable("invalid_native_custody")
        pinned, excluded = flags.get(entity_id, (False, False))
        flags[entity_id] = pinned or marker == "+", excluded or marker == "-"
    return tuple(
        SeedManualIntent(entity_id, *flags[entity_id]) for entity_id in sorted(flags)
    )


def _evidence(
    value: dict[str, Any],
    capture: _Capture,
    status: dict[str, Any],
    *,
    first_set: bool = False,
) -> tuple[tuple[str, ...], tuple[SeedManualIntent, ...]]:
    if value.get("available") is not True:
        raise _Unavailable("native_evidence_unavailable")
    fields = {
        "available",
        "instance",
        "path",
        "source_json",
        "source_utf8_sha256",
        "native_config_hash",
        "analyzer_policy_version",
        "sync_generation",
        "last_sync_at",
        "static_ids",
        "cohort",
        "custody",
        "custody_cohort",
    }
    if first_set:
        fields = {
            "available",
            "instance",
            "path",
            "authority",
            "pending",
            "stream",
            "cohort",
            "custody",
            "custody_cohort",
        }
    if set(value) != fields or len(_native_json(value).encode()) > _MAX_RESPONSE_BYTES:
        raise _Unavailable("invalid_native_evidence")
    if not first_set:
        source = _text(value["source_json"], 128 * 1024)
        if hashlib.sha256(source.encode()).hexdigest() != value["source_utf8_sha256"]:
            raise _Unavailable("native_evidence_hash_mismatch")
        identity = source_identity(_source(source))
        binding = capture.document["source_binding"]
        if identity is None or {"version": identity.version, "hash": identity.hash} != {
            "version": binding["version"],
            "hash": binding["hash"],
        }:
            raise _Unavailable("native_source_mismatch")
        native_hash = value["native_config_hash"]
        if (
            not isinstance(native_hash, dict)
            or set(native_hash) != {"algorithm", "value"}
            or native_hash["algorithm"] != _NATIVE_HASH
            or type(native_hash["value"]) is not str
            or _HEX16.fullmatch(native_hash["value"]) is None
            or not _integer(value["analyzer_policy_version"], 1, (1 << 31) - 1)
            or not _integer(value["sync_generation"], 1)
            or not _integer(value["last_sync_at"], 1)
        ):
            raise _Unavailable("invalid_native_evidence")
        static = _ids(value["static_ids"], 10000)
        if sum(len(entity_id.encode()) for entity_id in static) > 65536:
            raise _Unavailable("invalid_native_evidence")
    _verify_hash(
        value["cohort"],
        "native-dashboard-first-set-v1"
        if first_set
        else "native-dashboard-evidence-v1",
        {
            key: val
            for key, val in value.items()
            if key not in {"cohort", "custody", "custody_cohort"}
        },
    )
    custody = value["custody"]
    if (
        not isinstance(custody, dict)
        or set(custody)
        != {"intent_scope", "raw_settings", "encoded_owner_match", "manual", "ignored"}
        or custody["intent_scope"] != "ha_instance"
    ):
        raise _Unavailable("invalid_native_custody")
    _verify_hash(
        value["custody_cohort"],
        "native-dashboard-custody-v1",
        {
            "cohort": value["cohort"],
            "custody": custody,
        },
    )
    raw = _raw_settings(custody)
    path = "/" + capture.home
    origin = urlsplit(raw["dashboard_entity_instance_origin"] or "")
    if (
        value["instance"] != capture.instance
        or value["path"] != path
        or raw["dashboard_entity_instance"] != capture.instance
        or (raw["dashboard_entity_instance_uuid"] or "").lower()
        != capture.instance_uuid.lower()
        or raw["dashboard_entity_dashboard_path"] != path
        or origin.scheme not in {"http", "https"}
        or not origin.hostname
        or origin.username is not None
        or origin.password is not None
        or origin.path not in {"", "/"}
        or origin.query
        or origin.fragment
    ):
        raise _Unavailable("native_binding_mismatch")
    # Accessing port also rejects malformed ports in an otherwise parsed origin.
    _ = origin.port
    target = f"{len(capture.instance)}:{capture.instance}{path}"
    matches = {
        "override_instance": _owner_instance(raw["dashboard_entity_override_instance"])
        == capture.instance,
        "filter_target": raw["dashboard_entity_filter_instance"] == target,
        "applied_target": raw["dashboard_entity_applied_instance"] == target,
    }
    if custody["encoded_owner_match"] != matches or any(
        type(flag) is not bool for flag in custody["encoded_owner_match"].values()
    ):
        raise _Unavailable("native_binding_mismatch")
    if first_set:
        if (
            value["authority"] != "panel"
            or value["pending"] is not None
            or value["stream"] not in {"held", "unfiltered"}
            or capture.status["applied"]
            != {
                "hash": "",
                "count": 0,
                "authority": "panel",
                "stream": value["stream"],
                "pending": None,
            }
        ):
            raise _Unavailable("target_not_commandable")
    else:
        _filter_status(status, capture)
    if first_set:
        # Old or staged configuration is not an embodied stream. In particular,
        # an unfiltered catalogue contains the whole instance and is never seed.
        if (
            raw["dashboard_entity_learning_applied"] == "1"
            and matches["applied_target"]
        ) or (
            raw["dashboard_entity_filter_enabled"] == "1" and matches["filter_target"]
        ):
            raise _Unavailable("native_binding_mismatch")
        if not matches["override_instance"]:
            raw = {**raw, "dashboard_entity_overrides": None}
        return (), _manual(custody, raw)
    if (
        not all(matches.values())
        or raw["dashboard_entity_filter_enabled"] != "1"
        # A saved local filter can still be active after learning was unapplied.
        # Require both accounts of that flag and the live membership checks below.
        or not (
            raw["dashboard_entity_learning_applied"] == "1"
            or (
                raw["dashboard_entity_learning_applied"] == "0"
                and status["learning"].get("applied") is False
            )
        )
        or raw["dashboard_entity_initial_activation_pending"] not in {None, "0"}
        or raw["dashboard_entity_filter_ids"] is None
    ):
        raise _Unavailable("native_binding_mismatch")
    ids = _stored_ids(raw["dashboard_entity_filter_ids"] or "")
    computed = filter_hash(ids)
    applied = capture.status["applied"]
    runtime, learning = status["runtime"], status["learning"]
    if (
        applied["hash"] != computed
        or applied["count"] != len(ids)
        or status.get("filter_hash") != computed
        or not _integer(status.get("entity_count"), 0, MAX_ENTITY_IDS)
        or status.get("entity_count") != len(ids)
        or runtime.get("filterHash") != computed
        or not _integer(runtime.get("entityCount"), 0, MAX_ENTITY_IDS)
        or runtime.get("entityCount") != len(ids)
        or learning.get("stream_filter_hash") != computed
        or not _integer(learning.get("stream_entity_count"), 0, MAX_ENTITY_IDS)
        or learning.get("stream_entity_count") != len(ids)
    ):
        raise _Unavailable("native_filter_mismatch")
    return ids, _manual(custody, raw)


async def _capture(
    hass: HomeAssistant,
    entry_id: str,
    *,
    allow_scoped_status: bool = False,
    allow_first_status: bool = False,
) -> _Capture:
    state = hass.data.get(DOMAIN, {})
    service = state.get(DATA_DOCUMENTS)
    if service is None:
        raise _Unavailable("documents_unavailable")
    if state.get(DATA_TRANSPORT) is None:
        raise _Unavailable("panel_unavailable")
    sessions = async_get_sessions(hass)
    session = sessions.get(entry_id)
    if (
        session is None
        or session.closed_at is not None
        or not session_manages(session)
        or "entity_filter" not in session.capabilities
    ):
        raise _Unavailable("panel_unavailable")
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.data.get(CONF_TRANSPORT_USER_ID) != session.user_id:
        raise _Unavailable("binding_unavailable")
    user = await hass.auth.async_get_user(session.user_id)
    if user is None or not user.is_active or user.system_generated:
        raise _Unavailable("user_unavailable")
    uuid = await instance_id.async_get(hass)
    instance = hashlib.sha256(("ha-instance:" + uuid.lower()).encode()).hexdigest()[:16]
    async with service.lock:
        panel = copy.deepcopy(service.panels.get(entry_id))
        scope = service.scopes.get(entry_id)
        if (
            not isinstance(panel, dict)
            or panel.get("user_id") != session.user_id
            or not isinstance(scope, list)
            or not scope
            or len(scope) > SCOPE_LIMIT
            or any(type(key) is not str for key in scope)
        ):
            raise _Unavailable("scope_unavailable")
        home = await service._home(panel)
        keys = tuple(sorted(set(scope)))
        if home not in keys or dashboard_metadata(service, user, home) is None:
            raise _Unavailable("scope_unavailable")
        published = service.capture_published_read_fence(keys)
        if published is None:
            raise _Unavailable("published_analysis_unavailable")
        document = await service.async_get_document(home)
        if document is None:
            raise _Unavailable("document_unavailable")
        reported = (
            None
            if allow_first_status and session.filter_status is None
            else _status(session, keys if allow_scoped_status else (home,))
        )
        capture = _Capture(
            service,
            sessions,
            session,
            session.token,
            session.connection,
            session.user_id,
            copy.deepcopy(dict(entry.data)),
            panel,
            keys,
            home,
            published,
            document,
            reported or {},
            instance,
            uuid,
            reported,
        )
        if (
            allow_first_status
            and capture.status.get("applied", {}).get("stream") != "filtered"
        ):
            if reported and reported["applied"]["stream"] == "unfiltered":
                capture = replace(
                    capture,
                    consumption=service.observations.current_consumption(
                        session, home, user
                    ),
                )
            _first_set_ready(capture)
        if not await _current(hass, entry_id, capture):
            raise _Unavailable("identity_or_permission_changed")
        return capture


async def _current(
    hass: HomeAssistant,
    entry_id: str,
    capture: _Capture,
    permitted: set[str] | None = None,
) -> bool:
    """Revalidate the original capture; callers already hold the document lock."""
    home = await capture.service._home(capture.panel)
    user = await hass.auth.async_get_user(capture.user_id)
    return (
        user is not None
        and home == capture.home
        and _current_now(hass, entry_id, capture, user)
        and all(
            user.permissions.check_entity(entity_id, POLICY_READ)
            for entity_id in permitted or ()
        )
    )


def _current_now(
    hass: HomeAssistant, entry_id: str, capture: _Capture, user: Any
) -> bool:
    """Check local ownership without opening another awaited freshness window."""
    service, sessions, session = capture.service, capture.sessions, capture.session
    entry = hass.config_entries.async_get_entry(entry_id)
    return (
        user is not None
        and user.is_active
        and not user.system_generated
        and user.id == capture.user_id
        and hass.data.get(DOMAIN, {}).get(DATA_DOCUMENTS) is service
        and hass.data.get(DOMAIN, {}).get(DATA_TRANSPORT) is sessions
        and sessions.get(entry_id) is session
        and sessions.for_request(capture.token, capture.connection) is session
        and session.closed_at is None
        and session.token == capture.token
        and session.connection is capture.connection
        and session.user_id == capture.user_id
        and session_manages(session)
        and "entity_filter" in session.capabilities
        and entry is not None
        and dict(entry.data) == capture.entry_data
        and entry.data.get(CONF_TRANSPORT_USER_ID) == capture.user_id
        and _panel_binding(service.panels.get(entry_id))
        == _panel_binding(capture.panel)
        and tuple(sorted(set(service.scopes.get(entry_id, ())))) == capture.scope
        and _capture_status_current(capture)
        and _first_set_current(capture, user)
        and not any(
            user.permissions.check_entity(entity_id, POLICY_READ)
            for entity_id in capture.unreadable_baseline
        )
        and all(
            dashboard_metadata(service, user, key) is not None for key in capture.scope
        )
        and service.published_read_fence_current(capture.published)
    )


async def _subscribed(hass: HomeAssistant, capture: _Capture) -> tuple[str, ...]:
    ids: list[str] = []
    total = None
    while True:
        page = await async_manage(
            hass,
            capture.session,
            "dashboard.entities",
            args={
                "filter": "subscribed",
                "offset": len(ids),
                "limit": _PAGE_SIZE,
                "sort": "entity_id",
                "dir": "asc",
            },
        )
        items, count = page.get("items"), page.get("total")
        if (
            not isinstance(items, list)
            or len(items) > _PAGE_SIZE
            or not _integer(count, 0, MAX_ENTITY_IDS)
            or not _integer(page.get("offset"), 0, MAX_ENTITY_IDS)
            or page.get("offset") != len(ids)
            or page.get("stream_mode") != "filtered"
            or (total is not None and count != total)
            or any(
                not isinstance(row, dict) or type(row.get("entity_id")) is not str
                for row in items
            )
        ):
            raise _Unavailable("invalid_subscribed_page")
        total = cast(int, count)
        ids.extend(row["entity_id"] for row in items)
        _ids(ids)
        if len(ids) > total or (not items and len(ids) != total):
            raise _Unavailable("incomplete_subscribed_pages")
        if len(ids) == total:
            return tuple(ids)


async def _prepare(
    hass: HomeAssistant, entry_id: str, *, custody_only: bool = False
) -> PanelHandoverPreparation:
    capture = await _capture(hass, entry_id, allow_first_status=True)
    session = capture.session
    first_set = not capture.status or capture.status["applied"]["stream"] != "filtered"
    settings_before = await async_manage(hass, session, "config.values")
    _home_setting(settings_before, capture.panel["home"])
    before = (
        {}
        if first_set
        else await async_manage(hass, session, "dashboard.entity_filter")
    )
    evidence_args = {"first_set": True} if first_set else {"custody": True}
    evidence = await async_manage(
        hass, session, "dashboard.entities.evidence", args=evidence_args
    )
    if first_set and not capture.status:
        # Native intent was read on this authenticated management session. Keep
        # it local to this preparation; it is neither a render nor an audit ACK.
        capture = replace(
            capture,
            status={
                "applied": {
                    "hash": "",
                    "count": 0,
                    "authority": "panel",
                    "stream": evidence.get("stream"),
                    "pending": None,
                }
            },
        )
    subscribed, manual = _evidence(evidence, capture, before, first_set=first_set)
    stream = capture.status["applied"]["stream"]
    if not first_set:
        catalogue = await _subscribed(hass, capture)
        if not set(catalogue).issubset(subscribed):
            raise _Unavailable("native_filter_mismatch")
    after_evidence = await async_manage(
        hass, session, "dashboard.entities.evidence", args=evidence_args
    )
    after = (
        {}
        if first_set
        else await async_manage(hass, session, "dashboard.entity_filter")
    )
    settings_after = await async_manage(hass, session, "config.values")
    _home_setting(settings_after, capture.panel["home"])
    _evidence(after_evidence, capture, after, first_set=first_set)
    policy = _add_policy(settings_before, before)
    if (
        evidence != after_evidence
        or _native_status_snapshot(before) != _native_status_snapshot(after)
        or policy != _add_policy(settings_after, after)
    ):
        raise _Unavailable("native_inventory_changed")
    if not custody_only and capture.status["applied"]["authority"] == "panel":
        from .entity_filter_runtime import async_get_filter_runtime

        runtime = async_get_filter_runtime(hass)
        enrolled = runtime is not None and runtime.enrollment_configured(entry_id)
        # New dependencies can currently qualify only on an unfiltered panel, so
        # a panel that adds entities at render time keeps its own analyzer.
        # Enrolled panels are handed over anyway: their owner chose the central
        # filter alone, accepting that render-time additions are not yet served.
        if not enrolled and policy is not None and policy[1]:
            raise _Unavailable("runtime_discovery_required")
    # Compare the complete native receipts above. Only the session user's
    # readable baseline can become shared observations or a retained subscription.
    # Keep every manual decision in the admission check, including orphan pins.
    baseline = subscribed
    if subscribed:
        user = await hass.auth.async_get_user(capture.user_id)
        if user is None:
            raise _Unavailable("identity_or_permission_changed")
        baseline = tuple(
            entity_id
            for entity_id in subscribed
            if user.permissions.check_entity(entity_id, POLICY_READ)
        )
        capture = replace(
            capture, unreadable_baseline=frozenset(subscribed) - set(baseline)
        )
    snapshot = SeedPanelSnapshot(
        entry_id=entry_id,
        session=session,
        token=capture.token,
        connection=capture.connection,
        user_id=capture.user_id,
        home_dashboard=capture.home,
        custody_hash=evidence["custody_cohort"]["sha256"],
        authority=capture.status["applied"]["authority"],
        stream=stream,
        filtering_enabled=True,
        automatic=True,
        auto_static=policy[0] if policy is not None else None,
        auto_runtime=policy[1] if policy is not None else None,
        add_policy_unavailable=policy is None,
        subscribed=baseline,
        manual=manual,
        acknowledgements=(),
        history="unknown",
    )
    prepared_capture = capture

    async def authorize() -> bool:
        if not await _current(hass, entry_id, prepared_capture):
            return False
        # Index assurance and owner admission may have yielded since collection.
        # Compare against the original receipts, never replace them with new ones.
        final_settings = await async_manage(hass, session, "config.values")
        _home_setting(final_settings, capture.panel["home"])
        final_status = (
            {}
            if first_set
            else await async_manage(hass, session, "dashboard.entity_filter")
        )
        final_evidence = await async_manage(
            hass, session, "dashboard.entities.evidence", args=evidence_args
        )
        _evidence(final_evidence, capture, final_status, first_set=first_set)
        if (
            _native_status_snapshot(final_status) != _native_status_snapshot(before)
            or final_evidence != evidence
            or policy != _add_policy(final_settings, final_status)
        ):
            return False
        user = await hass.auth.async_get_user(capture.user_id)
        if user is None:
            return False
        permitted = set(baseline) | {intent.entity_id for intent in manual}
        return _current_now(hass, entry_id, prepared_capture, user) and all(
            user.permissions.check_entity(entity_id, POLICY_READ)
            for entity_id in permitted
        )

    # Settle linked ownership before the home seed, using the actual home receipt
    # without importing it into another dashboard. Earlier confirmed settlements
    # remain durable if a later dashboard or the final authorization is refused.
    dashboards = (
        (*(key for key in capture.scope if key != capture.home), capture.home)
        if first_set
        else (capture.home,)
    )
    for dashboard in dashboards:
        async with capture.service.lock:
            if not await _current(hass, entry_id, prepared_capture):
                raise _Unavailable("identity_or_permission_changed")
            document = await capture.service.async_get_document(dashboard)
            if document is None:
                raise _Unavailable("document_unavailable")
        seeded = await capture.service.async_seed_panel(
            dashboard,
            entry_id,
            SeedInventory((snapshot,)),
            incarnation=document["incarnation"],
            edit_revision=document["edit_revision"],
            published_fence=prepared_capture.published,
            authorize=authorize,
            settle_only=dashboard != capture.home,
        )
        # Only this confirmed transaction's counters may advance; every source,
        # lifecycle and scope fence is still the original pre-collection capture.
        prepared_capture = replace(
            prepared_capture,
            published=replace(
                prepared_capture.published,
                documents=tuple(
                    replace(
                        row,
                        revision=seeded["revision"],
                        edit_revision=seeded["edit_revision"],
                    )
                    if row.dashboard == dashboard
                    else row
                    for row in prepared_capture.published.documents
                ),
            ),
        )
    if custody_only:
        # The confirmed inventory resolves ownership for the waiting target.
        # This peer keeps its current filter and gets no delivery preparation.
        return PanelHandoverPreparation(entry_id, "prepared", None)
    plan = await async_plan_panel_filter(
        hass,
        entry_id,
        require_published_readiness=True,
        static_only=first_set,
        consumption=capture.consumption,
    )
    async with capture.service.lock:
        if not await _current(
            hass,
            entry_id,
            prepared_capture,
            set(baseline)
            | {intent.entity_id for intent in manual}
            | set(plan.entity_ids),
        ):
            return PanelHandoverPreparation(
                entry_id, "unavailable", "identity_or_permission_changed"
            )
        if plan.status == "diagnostic" and capture.consumption is not None:
            # A confirmed render may use children outside the saved membership.
            document = capture.service.documents[capture.consumption.dashboard]
            required = set(capture.consumption.entity_ids) - set(document["exclusions"])
            if not required.issubset(plan.entity_ids):
                return PanelHandoverPreparation(
                    entry_id, "unavailable", "first_set_selection_incomplete", plan
                )
    if plan.status != "diagnostic":
        return PanelHandoverPreparation(entry_id, "unavailable", plan.reason, plan)
    if not set(baseline).issubset(plan.entity_ids):
        return PanelHandoverPreparation(
            entry_id, "unavailable", "baseline_not_preserved", plan
        )
    return PanelHandoverPreparation(
        entry_id,
        "prepared",
        None,
        plan,
        _PreparedDelivery(
            hass,
            prepared_capture,
            plan,
            EntityFilterDelivery(hass, session),
            (capture.instance, "/" + capture.home, evidence["custody_cohort"]["sha256"])
            if first_set
            else None,
            legacy_add_policy=policy if snapshot.authority == "panel" else None,
        ),
    )


async def _prepare_server_reconciliation(
    hass: HomeAssistant, entry_id: str
) -> PanelHandoverPreparation:
    capture = await _capture(hass, entry_id, allow_scoped_status=True)
    applied = capture.status["applied"]
    if applied["authority"] != "server" or applied["stream"] != "filtered":
        raise _Unavailable("target_not_commandable")
    if not any(
        isinstance(row, dict)
        and row.get("entry_id") == entry_id
        and (
            "add_policy" in row
            or row.get("add_policy_unavailable_build")
            == capture.session.app_version_code
        )
        for row in capture.document.get("seeded", [])
    ):
        raise _Unavailable("seed_required")
    plan = await async_plan_panel_filter(
        hass, entry_id, require_published_readiness=True
    )
    async with capture.service.lock:
        if not await _current(hass, entry_id, capture, set(plan.entity_ids)):
            return PanelHandoverPreparation(
                entry_id, "unavailable", "identity_or_permission_changed"
            )
    if plan.status != "diagnostic":
        return PanelHandoverPreparation(entry_id, "unavailable", plan.reason, plan)
    return PanelHandoverPreparation(
        entry_id,
        "prepared",
        None,
        plan,
        _PreparedDelivery(
            hass, capture, plan, EntityFilterDelivery(hass, capture.session)
        ),
    )


async def async_apply_prepared_handover(
    preparation: PanelHandoverPreparation,
    *,
    transport: EntityFilterDelivery | None = None,
) -> FilterDeliveryResult:
    """Explicitly send the exact plan bound to a successful preparation."""
    delivery = preparation._delivery
    if (
        preparation.status != "prepared"
        or delivery is None
        or preparation.plan is not delivery.plan
        or preparation.entry_id != delivery.plan.entry_id
    ):
        return FilterDeliveryResult("unavailable", "handover_unavailable")
    chosen_transport = delivery.transport if transport is None else transport
    if not chosen_transport.is_bound_to(delivery.capture.session):
        return FilterDeliveryResult("unavailable", "identity_or_permission_changed")
    consumption = delivery.capture.consumption
    return await chosen_transport.async_apply(
        delivery.plan.entity_ids,
        current=delivery.current,
        authorize=delivery.authorize,
        first_set_target=delivery.first_set_target,
        legacy_add_policy=delivery.legacy_add_policy,
        consumption=consumption.apply_identity if consumption is not None else None,
    )


async def async_prepare_panel_handover(
    hass: HomeAssistant, entry_id: str
) -> PanelHandoverPreparation:
    """Confirm a bounded native baseline and return its fresh projected plan.

    This dormant operation has no registration, dispatch or authority transition.
    Current native custody cannot prove never-served history. Missing peer data
    therefore supplies no active-exclusion evidence. Cancellation propagates, and
    an owner-confirmed seed can remain stored if a later plan becomes unavailable.
    """
    return await _bounded_preparation(hass, entry_id)


async def async_prepare_server_reconciliation(
    hass: HomeAssistant, entry_id: str
) -> PanelHandoverPreparation:
    """Prepare current server intent for an already seeded, filtered session."""
    return await _bounded_preparation(hass, entry_id, server_reconciliation=True)


async def _prepare_with_owner_refresh(
    hass: HomeAssistant, entry_id: str
) -> PanelHandoverPreparation:
    """Refresh ambiguous peer custody once before recapturing the first offer."""
    try:
        return await _prepare(hass, entry_id)
    except LegacyPinOwnershipError as err:
        owners = err.owner_entry_ids
        if not owners or entry_id in owners:
            raise _Unavailable(err.code) from err
        for owner in owners:
            refreshed = await _prepare(hass, owner, custody_only=True)
            if refreshed.status != "prepared":
                raise _Unavailable(err.code) from err
    # Every peer prepare repeats the existing native inventory and authorization
    # fences. Recapture the target after those confirmed writes changed its basis.
    return await _prepare(hass, entry_id)


async def _bounded_preparation(
    hass: HomeAssistant, entry_id: str, *, server_reconciliation: bool = False
) -> PanelHandoverPreparation:
    try:
        async with asyncio.timeout(COLLECTION_TIMEOUT):
            if server_reconciliation:
                return await _prepare_server_reconciliation(hass, entry_id)
            return await _prepare_with_owner_refresh(hass, entry_id)
    except _Unavailable as err:
        reason = str(err)
    except ManualEditError as err:
        reason = err.code
    except TimeoutError:
        reason = "preparation_timeout"
    except HomeAssistantError:
        reason = "native_read_failed"
    except (
        KeyError,
        TypeError,
        ValueError,
        AttributeError,
        RecursionError,
        OverflowError,
    ):
        reason = "invalid_snapshot"
    return PanelHandoverPreparation(entry_id, "unavailable", reason)
