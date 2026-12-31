"""Bounded diagnostic operations on the existing document owner's data and lock.

This module creates no Store, receiver or publication path. Persistence remains
with EntityFilterDocuments; admitted raw evidence never enters promoted fields.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .entity_filter_analyzer import is_entity_id
from .entity_filter_document_schema import _new
from .entity_filter_seed_schema import _valid_date
from .entity_filter_source import SOURCE_IDENTITY_VERSION
from .lovelace_adapter import AnalysisUnavailable, dashboard_registry

if TYPE_CHECKING:
    from .entity_filter_documents import EntityFilterDocuments

RAW_ID_LIMIT = 4096
RAW_BYTE_LIMIT = 4_194_304
RAW_DASHBOARD_LIMIT = 128
RAW_GLOBAL_ID_LIMIT = 65_536
RAW_GLOBAL_BYTE_LIMIT = 67_108_864
RAW_RETENTION_DAYS = 30
ACTIVITY_SAVE_INTERVAL = timedelta(hours=6)
_MAX_COUNTER = 2**53 - 1


def _json_bytes(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def _raw_bytes(raw: dict[str, Any]) -> int:
    # The size field counts itself. Its decimal width converges in two steps.
    raw["bytes"] = 0
    while (size := _json_bytes(raw)) != raw["bytes"]:
        raw["bytes"] = size
    return size


def _raw_update(
    previous: dict[str, Any] | None,
    entries: list[tuple[str, bool]],
    provenance: dict[str, Any],
    drops: dict[str, int],
    now: str,
    id_limit: int,
    byte_limit: int,
) -> tuple[dict[str, Any], list[str]]:
    """Apply bounded diagnostic changes off the event loop, without promotion.

    Return the new record and the ids it accepted from ``entries``.
    """
    raw = copy.deepcopy(previous) if previous else {"ids": {}, "dropped": {}}
    parsed_now = dt_util.parse_datetime(now)
    assert parsed_now is not None
    cutoff = parsed_now - timedelta(days=RAW_RETENTION_DAYS)
    raw["ids"] = {
        entity_id: row
        for entity_id, row in raw["ids"].items()
        if (seen := dt_util.parse_datetime(row["last_seen"])) is not None
        and seen > cutoff
    }
    for reason, count in drops.items():
        raw["dropped"][reason] = min(
            _MAX_COUNTER, raw["dropped"].get(reason, 0) + count
        )
    raw["last_activity"] = now
    # Reserve space for the fixed drop counter and any growth of the byte count.
    raw["dropped"].setdefault("capacity", 0)
    size = _raw_bytes(raw)
    accepted: list[str] = []
    for entity_id, missing in entries:
        row = {**provenance, "last_seen": now, "missing": missing}
        previous_row = raw["ids"].get(entity_id)
        if previous_row is None and len(raw["ids"]) >= id_limit:
            raw["dropped"]["capacity"] = min(
                _MAX_COUNTER, raw["dropped"]["capacity"] + 1
            )
            continue
        delta = _json_bytes({entity_id: row}) - 2
        if previous_row is not None:
            delta -= _json_bytes({entity_id: previous_row}) - 2
        elif raw["ids"]:
            delta += 1
        if size + delta + 64 > byte_limit:
            raw["dropped"]["capacity"] = min(
                _MAX_COUNTER, raw["dropped"]["capacity"] + 1
            )
            continue
        raw["ids"][entity_id] = row
        size += delta
        accepted.append(entity_id)
    _raw_bytes(raw)
    return raw, accepted


def _valid_raw(raw: Any) -> bool:
    if (
        not isinstance(raw, dict)
        or set(raw) != {"ids", "dropped", "last_activity", "bytes"}
        or not isinstance(raw["ids"], dict)
        or len(raw["ids"]) > RAW_ID_LIMIT
        or not isinstance(raw["dropped"], dict)
        or set(raw["dropped"]) - {"unknown", "denied", "client", "capacity"}
        or not _valid_date(raw["last_activity"])
        or type(raw["bytes"]) is not int
        or not 0 <= raw["bytes"] <= RAW_BYTE_LIMIT
        or any(
            type(n) is not int or not 0 <= n <= _MAX_COUNTER
            for n in raw["dropped"].values()
        )
    ):
        return False

    for entity_id, row in raw["ids"].items():
        if (
            not isinstance(entity_id, str)
            or not is_entity_id(entity_id)
            or not isinstance(row, dict)
            or not _valid_date(row.get("last_seen"))
            or type(row.get("missing")) is not bool
        ):
            return False
    try:
        return _json_bytes(raw) == raw["bytes"]
    except TypeError, ValueError, UnicodeError, RecursionError:
        return False


def _expire_raw(raw: dict[str, Any], now: Any) -> dict[str, Any] | None:
    """Expire raw evidence without ageing any promoted observation."""
    cutoff = now - timedelta(days=RAW_RETENTION_DAYS)
    activity = dt_util.parse_datetime(raw["last_activity"])
    if activity is None or activity <= cutoff:
        return None
    updated = copy.deepcopy(raw)
    updated["ids"] = {
        entity_id: row
        for entity_id, row in raw["ids"].items()
        if (seen := dt_util.parse_datetime(row["last_seen"])) is not None
        and seen > cutoff
    }
    _raw_bytes(updated)
    return updated


async def async_restore_evidence(documents: EntityFilterDocuments) -> None:
    """Validate/expire diagnostic additions without invalidating manual fields."""
    diagnostic_count = raw_ids = raw_size = 0
    now = dt_util.utcnow()
    for key, value in documents.documents.items():
        assert value is not None
        if "diagnostic_activity" in value and not _valid_date(
            value["diagnostic_activity"]
        ):
            value.pop("diagnostic_activity")
            documents._raw_dirty.add(key)
        if "diagnostic_only" in value and type(value["diagnostic_only"]) is not bool:
            value.pop("diagnostic_only")
            documents._raw_dirty.add(key)
        binding = value.get("source_binding")
        if binding is not None and (
            not isinstance(binding, dict)
            or set(binding) != {"version", "hash", "revision"}
            or binding.get("version") != SOURCE_IDENTITY_VERSION
            or not isinstance(binding.get("hash"), str)
            or re.fullmatch(r"[a-f0-9]{64}", binding["hash"]) is None
            or type(binding.get("revision")) is not int
            or not 1 <= binding["revision"] <= _MAX_COUNTER
        ):
            value.pop("source_binding")
            documents._raw_dirty.add(key)
        if "raw_observations" in value:
            raw = value["raw_observations"]
            valid = await documents.hass.async_add_executor_job(_valid_raw, raw)
            expired = (
                await documents.hass.async_add_executor_job(_expire_raw, raw, now)
                if valid
                else None
            )
            if not valid or (
                expired is not None
                and (
                    diagnostic_count >= RAW_DASHBOARD_LIMIT
                    or raw_ids + len(expired["ids"]) > RAW_GLOBAL_ID_LIMIT
                    or raw_size + expired["bytes"] > RAW_GLOBAL_BYTE_LIMIT
                )
            ):
                documents.observation_drops["invalid_stored"] = min(
                    _MAX_COUNTER, documents.observation_drops["invalid_stored"] + 1
                )
                expired = None
            if expired != raw:
                documents._raw_dirty.add(key)
            if expired is None:
                value.pop("raw_observations")
            else:
                value["raw_observations"] = expired
                raw_ids += len(expired["ids"])
                raw_size += expired["bytes"]
        if "diagnostic_activity" in value or "raw_observations" in value:
            if diagnostic_count >= RAW_DASHBOARD_LIMIT:
                value.pop("diagnostic_activity", None)
                value.pop("raw_observations", None)
                documents._raw_dirty.add(key)
                documents.observation_drops["invalid_stored"] = min(
                    _MAX_COUNTER, documents.observation_drops["invalid_stored"] + 1
                )
            else:
                diagnostic_count += 1


def _findings(raw: dict[str, Any] | None) -> dict[str, bool]:
    """Return which ids were reported, and whether each was missing.

    The rest of a row describes its latest report: the view, stream, context and
    time. One page load can send several shapes of report for the same ids.
    """
    return {
        entity_id: row["missing"]
        for entity_id, row in (raw or {}).get("ids", {}).items()
    }


def _activity(doc: dict[str, Any]) -> dict[str, str]:
    """Return each time that decides when evidence expires, by id.

    The empty id stands for the dashboard. Its renders count only while it holds
    no reports, because retained reports keep it whatever its last render was.
    """
    raw = doc.get("raw_observations")
    if raw is None:
        return {"": doc["diagnostic_activity"]}
    rows = {entity_id: row["last_seen"] for entity_id, row in raw["ids"].items()}
    return {"": raw["last_activity"], **rows}


def mark_activity(
    documents: EntityFilterDocuments, dashboard: str, *, changed: bool
) -> None:
    """Save new evidence at once, and a repeated time once its saved one is old.

    A panel that keeps reloading reports the same ids every few minutes. How and
    when they were last reported stays current in memory and joins any other save.
    No saved time falls a whole interval behind, so a restart moves the 30-day
    expiry of any id forward by less than that, however long it was idle before.
    """
    live = _activity(documents.documents[dashboard])
    saved = documents.activity_saved.get(dashboard)
    if changed or saved is None or _behind(saved, live):
        documents.activity_saved[dashboard] = live
        documents._raw_dirty.add(dashboard)


def _behind(saved: dict[str, str], live: dict[str, str]) -> bool:
    """Return whether a saved time is an interval old, or ahead of a clock set back."""
    # One report gives all its ids the same time, so few pairs differ.
    moved = {(saved.get(key), time) for key, time in live.items()}
    return any(
        before is None
        or not timedelta(0)
        <= datetime.fromisoformat(time) - datetime.fromisoformat(before)
        < ACTIVITY_SAVE_INTERVAL
        for before, time in moved
        if before != time
    )


async def async_record_observation(
    documents: EntityFilterDocuments,
    user: Any,
    dashboard: str,
    view: str,
    read: list[str],
    missing: list[str],
    provenance: dict[str, Any],
    dropped: int,
    *,
    active: Callable[[], bool] | None = None,
    expected_fence: tuple[Any, ...] | None = None,
    admitted: list[str] | None = None,
) -> int:
    """Admit raw diagnostics through the sole document owner, never promote.

    When given, ``admitted`` receives the ids this report recorded, the only
    ids a caller may treat as admitted from it.
    """
    async with documents.lock:
        metadata = dashboard_metadata(documents, user, dashboard)
        if metadata is None or (active is not None and not active()):
            return 0
        if dashboard in documents.invalid or "index" in documents.unavailable:
            return 0
        if not read and not missing and not dropped:
            return 0
        doc = documents.documents.get(dashboard)
        if doc is None:
            doc = _new(dashboard, metadata)
            doc["diagnostic_only"] = True
        elif doc["identity"] != metadata["identity"]:
            # Keep manual state until the normal retirement path archives it.
            # Raw evidence cannot affect either incarnation's effective set.
            documents.retirement._retired_contexts.add(dashboard)
        await async_expire_evidence(documents, dt_util.utcnow())
        previous = doc.get("raw_observations")
        all_raw = [
            d["raw_observations"]
            for d in documents.documents.values()
            if "raw_observations" in d
        ]
        ids = sum(len(raw["ids"]) for raw in all_raw)
        size = sum(raw["bytes"] for raw in all_raw)
        diagnostic_count = sum(
            "diagnostic_activity" in item or "raw_observations" in item
            for item in documents.documents.values()
        )
        if (
            previous is None
            and "diagnostic_activity" not in doc
            and diagnostic_count >= RAW_DASHBOARD_LIMIT
        ):
            documents.observation_drops["capacity"] = min(
                _MAX_COUNTER,
                documents.observation_drops["capacity"]
                + len(set(read + missing))
                + dropped,
            )
            return 0
        drops = {"client": dropped, "unknown": 0, "denied": 0}
        entries = []
        registry = er.async_get(documents.hass)
        for entity_id in dict.fromkeys(read + missing):
            if (
                documents.hass.states.get(entity_id) is None
                and entity_id not in registry.entities
            ):
                drops["unknown"] += 1
            elif not user.permissions.check_entity(entity_id, POLICY_READ):
                drops["denied"] += 1
            else:
                entries.append((entity_id, entity_id not in read))
        raw, accepted_ids = await documents.hass.async_add_executor_job(
            _raw_update,
            previous,
            entries,
            {**provenance, "view": view},
            drops,
            dt_util.utcnow().isoformat(),
            min(
                RAW_ID_LIMIT,
                RAW_GLOBAL_ID_LIMIT - ids + len((previous or {}).get("ids", {})),
            ),
            min(
                RAW_BYTE_LIMIT,
                RAW_GLOBAL_BYTE_LIMIT - size + (previous or {}).get("bytes", 0),
            ),
        )
        accepted = len(accepted_ids)
        if (
            metadata != dashboard_metadata(documents, user, dashboard)
            or (active is not None and not active())
            or any(
                not user.permissions.check_entity(entity_id, POLICY_READ)
                or (
                    documents.hass.states.get(entity_id) is None
                    and entity_id not in registry.entities
                )
                for entity_id, _ in entries
            )
        ):
            return 0
        if (
            raw["bytes"] > RAW_BYTE_LIMIT
            or size - (previous or {}).get("bytes", 0) + raw["bytes"]
            > RAW_GLOBAL_BYTE_LIMIT
        ):
            documents.observation_drops["capacity"] = min(
                _MAX_COUNTER,
                documents.observation_drops["capacity"] + len(entries) + dropped,
            )
            return 0
        if expected_fence is not None and expected_fence != documents.context_fence(
            dashboard
        ):
            for entity_id, _ in entries:
                row = raw["ids"].get(entity_id)
                if (
                    row is not None
                    and row["context_status"] == "current"
                    and row["last_seen"] == raw["last_activity"]
                ):
                    row["context_status"] = "stale_context"
            await documents.hass.async_add_executor_job(_raw_bytes, raw)
            if (
                metadata != dashboard_metadata(documents, user, dashboard)
                or (active is not None and not active())
                or any(
                    not user.permissions.check_entity(entity_id, POLICY_READ)
                    or (
                        documents.hass.states.get(entity_id) is None
                        and entity_id not in registry.entities
                    )
                    for entity_id, _ in entries
                )
            ):
                return 0
            if (
                raw["bytes"] > RAW_BYTE_LIMIT
                or size - (previous or {}).get("bytes", 0) + raw["bytes"]
                > RAW_GLOBAL_BYTE_LIMIT
            ):
                documents.observation_drops["capacity"] = min(
                    _MAX_COUNTER,
                    documents.observation_drops["capacity"] + accepted + dropped,
                )
                return 0
        doc["raw_observations"] = raw
        documents.documents[dashboard] = doc
        doc["diagnostic_activity"] = dt_util.utcnow().isoformat()
        mark_activity(
            documents,
            dashboard,
            changed=previous is None or _findings(raw) != _findings(previous),
        )
        documents.schedule("raw_observation")
        if admitted is not None:
            admitted.extend(accepted_ids)
        return accepted


async def async_expire_evidence(documents: EntityFilterDocuments, now: Any) -> None:
    """Coalesce expiry to hourly work, including admission after idle time."""
    if documents._raw_expiry_at is not None and now < documents._raw_expiry_at:
        return
    for key, current in documents.documents.items():
        activity = current.get("diagnostic_activity")
        if activity is not None and (
            now - cast(Any, dt_util.parse_datetime(activity))
        ) >= timedelta(days=RAW_RETENTION_DAYS):
            current.pop("diagnostic_activity")
            documents._raw_dirty.add(key)
        if "raw_observations" not in current:
            continue
        raw = await documents.hass.async_add_executor_job(
            _expire_raw, current["raw_observations"], now
        )
        if raw != current["raw_observations"]:
            if raw is None:
                current.pop("raw_observations")
            else:
                current["raw_observations"] = raw
            documents._raw_dirty.add(key)
    documents._raw_expiry_at = now + timedelta(hours=1)


def dashboard_metadata(
    documents: EntityFilterDocuments, user: Any, dashboard: str
) -> dict[str, Any] | None:
    """Admit the same registered dashboards Core exposes to this user."""
    from homeassistant.components.frontend import DATA_PANELS, DATA_PANELS_CONFIG

    try:
        metadata = dashboard_registry(documents.hass).get(dashboard)
        panel = documents.hass.data.get(DATA_PANELS, {}).get(dashboard)
        if metadata is None or panel is None or not user.is_active:
            return None
        override = documents.hass.data.get(DATA_PANELS_CONFIG, {}).get(dashboard) or {}
        if override.get("require_admin", panel.require_admin) and not user.is_admin:
            return None
        return metadata
    except AnalysisUnavailable, AttributeError, TypeError:
        return None
