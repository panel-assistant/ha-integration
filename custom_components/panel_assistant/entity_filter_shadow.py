"""Read-only, on-demand comparison of proposed documents and panel filters."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .const import CONF_TRANSPORT_USER_ID, DOMAIN
from .entity_filter_analyzer import MAX_ENTITY_IDS, is_entity_id
from .entity_filter_documents import DATA_DOCUMENTS
from .transport_sessions import async_get_sessions, async_manage, session_manages

COLLECTION_TIMEOUT = 20.0
PAGE_SIZE = 500


class _Unavailable(Exception):
    """The available reads cannot establish a consistent comparison."""


@dataclass
class _Progress:
    """Bounded context for this collection, without transport IDs or read values."""

    started: float
    budget: float
    stage: str = "prerequisites"
    phase: str = "validating"
    operation: str | None = None
    selector: str | None = None
    offset: int | None = None
    # A local ordinal only; async_manage owns its unrelated transport command ID.
    request_index: int = 0
    completed_requests: int = 0
    completed_pages: dict[str, int] = field(
        default_factory=lambda: {"subscribed": 0, "all": 0}
    )
    stage_started: float = field(init=False)

    def __post_init__(self) -> None:
        self.stage_started = self.started

    def enter(self, now: float, stage: str, phase: str = "validating") -> None:
        self.stage_started = now
        self.stage = stage
        self.phase = phase
        self.operation = self.selector = self.offset = None

    async def read(
        self,
        hass: HomeAssistant,
        session: Any,
        stage: str,
        operation: str,
        *,
        selector: str | None = None,
        offset: int | None = None,
        **fields: Any,
    ) -> dict[str, Any]:
        self.enter(hass.loop.time(), stage, "awaiting_reply")
        self.operation = operation
        self.selector = selector
        self.offset = offset
        self.request_index += 1
        try:
            result = await async_manage(hass, session, operation, **fields)
        except HomeAssistantError:
            self.phase = "request_failed"
            raise
        self.completed_requests += 1
        self.phase = "validating"
        return result

    def snapshot(self, now: float) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "phase": self.phase,
            "operation": self.operation,
            "selector": self.selector,
            "offset": self.offset,
            "request_index": self.request_index,
            "completed_requests": self.completed_requests,
            "completed_pages": dict(self.completed_pages),
            "elapsed_ms": round(max(0, now - self.started) * 1000, 3),
            "stage_elapsed_ms": round(max(0, now - self.stage_started) * 1000, 3),
            "remaining_ms": round(max(0, self.started + self.budget - now) * 1000, 3),
        }


def filter_hash(ids: Iterable[str], *, filtered: bool = True) -> str:
    """Match EntityFilterProtocol.hash; an unfiltered stream has no set hash."""
    if not filtered:
        return ""
    normalized = sorted({entity_id.strip() for entity_id in ids if entity_id.strip()})
    if len(normalized) > MAX_ENTITY_IDS or any(
        not is_entity_id(entity_id) for entity_id in normalized
    ):
        raise ValueError("invalid_entity_ids")
    return hashlib.sha256("\n".join(normalized).encode()).hexdigest()[:16]


async def _documents(service: Any, entry_id: str) -> dict[str, Any]:
    diagnostics = service.diagnostics()
    scope = diagnostics["scopes"].get(entry_id)
    if not scope:
        raise _Unavailable("scope_unavailable")
    docs = {}
    for key in scope:
        doc = await service.async_get_document(key)
        if (
            doc is None
            or not doc["analysis_available"]
            or key in diagnostics["unavailable"]
            or "adapter" in diagnostics["unavailable"]
            or "index" in diagnostics["unavailable"]
        ):
            raise _Unavailable("document_unavailable")
        # A seeded document cannot establish the required unseeded baseline.
        if doc["seeded"]:
            raise _Unavailable("unseeded_baseline_unavailable")
        docs[key] = doc
    return {
        "scope": scope,
        "documents": docs,
        "unavailable": diagnostics["unavailable"],
    }


async def _rows(
    hass: HomeAssistant, session: Any, selection: str, progress: _Progress
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    total = None
    stream = None
    while True:
        page = await progress.read(
            hass,
            session,
            "subscribed" if selection == "subscribed" else "catalogue",
            "dashboard.entities",
            selector=selection,
            offset=len(rows),
            args={
                "filter": selection,
                "offset": len(rows),
                "limit": PAGE_SIZE,
                "sort": "entity_id",
                "dir": "asc",
            },
        )
        items = page.get("items")
        count = page.get("total")
        if (
            not isinstance(items, list)
            or type(count) is not int
            or not 0 <= count <= MAX_ENTITY_IDS
            or page.get("offset") != len(rows)
            or len(items) > PAGE_SIZE
            or any(
                not isinstance(row, dict)
                or not isinstance(row.get("entity_id"), str)
                or not is_entity_id(row["entity_id"])
                for row in items
            )
        ):
            raise _Unavailable(f"invalid_{selection}_page")
        if total is not None and count != total:
            raise _Unavailable(f"changed_{selection}_pages")
        if selection == "subscribed":
            mode = page.get("stream_mode")
            if mode not in {"filtered", "unfiltered", "held"} or (
                stream is not None and mode != stream
            ):
                raise _Unavailable("changed_stream_mode")
            stream = mode
        total = count
        rows.extend(items)
        ids = [row["entity_id"] for row in rows]
        if ids != sorted(set(ids)) or len(rows) > total:
            raise _Unavailable(f"inconsistent_{selection}_pages")
        if not items and len(rows) != total:
            raise _Unavailable(f"incomplete_{selection}_pages")
        progress.completed_pages[selection] += 1
        if len(rows) == total:
            return {"items": rows, "stream_mode": stream}


def _size(hass: HomeAssistant, ids: set[str]) -> dict[str, Any]:
    states = [hass.states.get(entity_id) for entity_id in sorted(ids)]
    return {
        "entities": len(ids),
        "ids_json_bytes": len(json.dumps(sorted(ids), separators=(",", ":")).encode()),
        "state_json_estimate_bytes": sum(
            len(
                json.dumps(state.as_dict(), default=str, separators=(",", ":")).encode()
            )
            for state in states
            if state is not None
        ),
        "states_unavailable": sorted(
            entity_id
            for entity_id, state in zip(sorted(ids), states, strict=True)
            if state is None
        ),
        "observed_first_snapshot_bytes": None,
    }


async def async_collect_shadow(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    """Collect diagnostics through existing reads, without seeding or serving.

    Cancellation from the caller propagates; timeouts and failed/partial reads
    return unavailable instead of a misleading empty set or a passing result.
    """
    progress = _Progress(hass.loop.time(), COLLECTION_TIMEOUT)
    try:
        async with asyncio.timeout(COLLECTION_TIMEOUT):
            result = await _collect(hass, entry_id, progress)
        progress.enter(hass.loop.time(), "complete", "complete")
    except _Unavailable as err:
        reason = str(err)
    except TimeoutError:
        reason = "collection_timeout"
    except HomeAssistantError:
        reason = "panel_read_failed"
    except KeyError, TypeError, ValueError, AttributeError:
        reason = "invalid_read_evidence"
    else:
        return {**result, "collection": progress.snapshot(hass.loop.time())}
    return {
        "status": "unavailable",
        "reason": reason,
        "comparison": None,
        "collection": progress.snapshot(hass.loop.time()),
    }


async def _collect(
    hass: HomeAssistant, entry_id: str, progress: _Progress
) -> dict[str, Any]:
    service = hass.data.get(DOMAIN, {}).get(DATA_DOCUMENTS)
    if service is None:
        raise _Unavailable("documents_unavailable")
    session = async_get_sessions(hass).get(entry_id)
    if not session_manages(session):
        raise _Unavailable("panel_unavailable")
    assert session is not None
    entry = hass.config_entries.async_get_entry(entry_id)
    user_id = session.user_id
    if entry is None or entry.data.get(CONF_TRANSPORT_USER_ID) != user_id:
        raise _Unavailable("binding_unavailable")
    progress.enter(hass.loop.time(), "identity_before")
    user = await hass.auth.async_get_user(user_id)
    if user is None or not user.is_active or user.system_generated:
        raise _Unavailable("user_unavailable")
    progress.enter(hass.loop.time(), "documents_before")
    before = await _documents(service, entry_id)
    docs = before["documents"]
    effective = set().union(*(set(doc["effective"]) for doc in docs.values()))
    permissions = user.permissions
    projected = {i for i in effective if permissions.check_entity(i, POLICY_READ)}
    status = await progress.read(
        hass, session, "filter_before", "dashboard.entity_filter"
    )
    subscribed = await _rows(hass, session, "subscribed", progress)
    # The panel implements no pinned filter; all rows supply static and manual
    # evidence, including pins hidden from the active/subscribed selections.
    catalogue = (await _rows(hass, session, "all", progress))["items"]
    issues = await progress.read(hass, session, "issues", "dashboard.entities.issues")
    after_status = await progress.read(
        hass, session, "filter_after", "dashboard.entity_filter"
    )
    progress.enter(hass.loop.time(), "identity_after")
    after_user = await hass.auth.async_get_user(user_id)
    if (
        async_get_sessions(hass).get(entry_id) is not session
        or hass.config_entries.async_get_entry(entry_id) is not entry
        or session.user_id != user_id
        or entry.data.get(CONF_TRANSPORT_USER_ID) != user_id
        or after_user is None
        or not after_user.is_active
        or after_user.system_generated
        or after_user.permissions != permissions
        or projected
        != {i for i in effective if after_user.permissions.check_entity(i, POLICY_READ)}
    ):
        raise _Unavailable("identity_or_permission_changed")
    progress.enter(hass.loop.time(), "documents_after")
    if before != await _documents(service, entry_id):
        raise _Unavailable("documents_changed")

    progress.enter(hass.loop.time(), "comparison")

    # Exclude traffic counters and progress timestamps from the filter fence.
    def identity(value: dict[str, Any]) -> tuple[Any, ...]:
        runtime = value.get("runtime") or {}
        learning = value.get("learning") or {}
        if not isinstance(runtime, dict) or not isinstance(learning, dict):
            raise _Unavailable("invalid_runtime_evidence")
        return (
            value.get("enabled"),
            value.get("entity_count"),
            value.get("filter_hash"),
            runtime.get("active"),
            runtime.get("filterHash"),
            runtime.get("entityCount"),
            learning.get("stream_mode"),
            learning.get("stream_filter_hash"),
            learning.get("renderer_hold_released"),
        )

    if identity(status) != identity(after_status):
        raise _Unavailable("panel_filter_changed")
    if not isinstance(issues.get("items"), list) or any(
        not isinstance(row, dict)
        or not isinstance(row.get("type"), str)
        or not isinstance(row.get("view_path"), str)
        or type(row.get("ignored")) is not bool
        for row in issues["items"]
    ):
        raise _Unavailable("invalid_issues")
    for row in catalogue:
        if any(
            type(row.get(field)) is not bool
            for field in ("static", "pinned", "excluded")
        ):
            raise _Unavailable("invalid_catalogue_evidence")
    mode = subscribed["stream_mode"]
    learning = status.get("learning") or {}
    if learning.get("stream_mode") != mode:
        raise _Unavailable("inconsistent_stream_mode")
    applied = {row["entity_id"] for row in subscribed["items"]}
    runtime = status.get("runtime") or {}
    reported_hash = runtime.get("filterHash") if runtime.get("active") else None
    if mode == "filtered" and (
        status.get("enabled") is not True
        or runtime.get("active") is not True
        or not isinstance(reported_hash, str)
        or type(runtime.get("entityCount")) is not int
        or runtime.get("entityCount") != len(applied)
    ):
        raise _Unavailable("runtime_filter_unavailable")
    computed_hash = filter_hash(applied, filtered=mode == "filtered")
    static = {row["entity_id"] for row in catalogue if row["static"]}
    wanted_static = set().union(*(set(doc["static"]) for doc in docs.values()))
    registry = er.async_get(hass).entities
    missing = applied - projected if mode == "filtered" else set()
    shortfalls: dict[str, list[str]] = {
        "no_longer_exists": [],
        "permission_denied": [],
        "active_exclusion": [],
        "unexplained": [],
    }
    excluded = set().union(*(set(doc["exclusions"]) for doc in docs.values()))
    for entity_id in sorted(missing):
        cause = (
            "no_longer_exists"
            if hass.states.get(entity_id) is None and entity_id not in registry
            else "permission_denied"
            if not permissions.check_entity(entity_id, POLICY_READ)
            else "active_exclusion"
            if entity_id in excluded
            else "unexplained"
        )
        shortfalls[cause].append(entity_id)
    return {
        "status": "complete",
        "collected_at": dt_util.utcnow().isoformat(),
        "comparison": {
            "scope": before["scope"],
            "stream_mode": mode,
            "would_send": sorted(projected),
            "applied": sorted(applied),
            "shortfalls": shortfalls,
            "static_shortfall": sorted(static - wanted_static),
            "static_extras_requiring_explanation": sorted(wanted_static - static),
            "catalogue_consistency": "sequential_reads_not_snapshot",
            "hash": {
                "status": "not_applicable"
                if mode != "filtered"
                else ("pass" if computed_hash == reported_hash else "fail"),
                "computed": computed_hash,
                "reported": reported_hash,
                "configured": status.get("filter_hash"),
            },
            "manual_import": {
                # These reads omit durable overrides without catalogue rows
                # and acknowledgements whose finding is no longer visible.
                "status": "incomplete",
                "reason": "catalogue_and_current_issues_only",
                "action": "proposed_only",
                "pins": sorted(row["entity_id"] for row in catalogue if row["pinned"]),
                "exclusions": sorted(
                    row["entity_id"] for row in catalogue if row["excluded"]
                ),
                "acknowledged_findings": sorted(
                    {
                        (row["type"], row["view_path"])
                        for row in issues["items"]
                        if row["ignored"]
                    }
                ),
            },
            "permission_projection": "pass",
            "size": {
                "would_send": _size(hass, projected),
                "applied": _size(hass, applied),
            },
            "unfiltered_reason": None
            if mode == "filtered"
            else {
                "enabled": status.get("enabled"),
                "learning": {
                    key: learning[key]
                    for key in (
                        "state",
                        "hold_reason",
                        "renderer_hold",
                        "renderer_hold_released",
                        "stream_mode",
                        "activation_required",
                        "automatic_activation_blocked",
                        "resync_suspended",
                    )
                    if key in learning
                },
                "runtime": {
                    key: runtime[key]
                    for key in ("active", "mode", "entityCount", "filterHash")
                    if key in runtime
                },
            },
            "window_acceptance": "not_measured",
            "edit_latency_and_calm": "not_measured",
        },
    }
