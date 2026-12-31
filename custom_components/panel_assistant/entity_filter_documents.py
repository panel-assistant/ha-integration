"""Dashboard filter documents and coalesced change detection.

This foundation records proposed sets only; no panel consumes these documents.
The review editor retains its independent Store and revision semantics.
"""

from __future__ import annotations

import asyncio
import copy
import logging
import uuid
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

from homeassistant.const import EVENT_HOMEASSISTANT_STOP, EVENT_PANELS_UPDATED
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import entity_filter_evidence as evidence
from .const import DOMAIN
from .device_areas import entity_area_id
from .entity_filter_analyzer import (
    MAX_ENTITY_IDS,
    AnalysisResult,
    async_analyze_dashboard,
    finding_id,
    is_entity_id,
)
from .entity_filter_document_schema import (
    _LEGACY_SOURCE_HASH_VERSION,
    _MAX_EDIT_REVISION,
    _SOURCE_HASH_VERSION,
    SCOPE_LIMIT,
    _active_acceptance,
    _conflict_intent,
    _effective,
    _finding_static,
    _manual_intent,
    _new,
    _seconds,
    _source,
    _valid,
)
from .entity_filter_document_schema import (
    MAX_INACTIVE_EXCLUSION_BYTES as MAX_INACTIVE_EXCLUSION_BYTES,
)
from .entity_filter_document_schema import (
    MAX_MANUAL_CONFLICT_BYTES as MAX_MANUAL_CONFLICT_BYTES,
)
from .entity_filter_manual import (
    EntityFilterManual,
    _manual_basis,
)
from .entity_filter_observations import EntityFilterObservations
from .entity_filter_pins import (
    _finalize_renamed_pin_ownership,
    _has_manual_intent,
    _legacy_pin_claims_consistent,
    _move_manual,
)
from .entity_filter_retirement import (
    EntityFilterRetirement,
    _valid_retired_removal,
)
from .entity_filter_seed_schema import (
    _PIN_OWNERSHIP_VERSION,
    _dashboard_key,
    _selected_seed_baselines,
    _valid_date,
)
from .entity_filter_seed_schema import (
    SeedFindingGroup as SeedFindingGroup,
)
from .entity_filter_seed_schema import (
    SeedManualIntent as SeedManualIntent,
)
from .entity_filter_seeds import EntityFilterSeeds
from .entity_filter_store import (
    _DATA_UNCONFIRMED_WRITE,
    DATA_DOCUMENTS,
    PublishedDocumentFence,
    PublishedReadFence,
    _ManualStore,
    _missing_document,
    _UnconfirmedWrite,
    storage_key,
)
from .lovelace_adapter import (
    AnalysisUnavailable,
    LoadedDashboard,
    async_load_dashboard,
    dashboard_registry,
)
from .transport_sessions import async_get_sessions

_DATA_DOCUMENT_LOCK = "entity_filter_document_lock"
INDEX_KEY = f"{DOMAIN}.entity_filter_index"
DEBOUNCE_SECONDS = 1.0
# An observed entity leaves after this many report-days without a read
# (control-plane design, sections 1 and 7; carried over from the panel's rule).
RETENTION_REPORT_DAYS = 30
MAX_DOCUMENT_SUBSCRIPTIONS = 128
_LOGGER = logging.getLogger(__name__)
_MANUAL_REFRESH_REASONS = {
    "resources",
    "lovelace_updated",
    "state_structure",
    "state_selector",
    "state_changed",
    "entity_registry_updated",
    "device_registry_updated",
    "area_registry_updated",
    "floor_registry_updated",
    "label_registry_updated",
}


@dataclass(frozen=True)
class _Rename:
    old: str
    new: str
    intent: tuple[dict[str, Any] | None, bool, bool, dict[str, Any] | None]


def _keep_dropped(doc: dict[str, Any], referenced_before: set[str]) -> None:
    """Keep references the dashboard dropped as learned rows, which Clear empties.

    A document with no room for them all follows the dashboard instead, since one
    over the limit could not be saved at all.
    """
    dropped = referenced_before - set(doc["static"])
    listed = dropped.union(doc["static"], doc["observed"], doc["pins"])
    if len(listed) > MAX_ENTITY_IDS:
        return
    for entity_id in dropped:
        doc["observed"][entity_id] = {
            "last_day": doc["report_day"],
            **doc["observed"].get(entity_id, {}),
            "kept": True,
        }


class EntityFilterDocuments:
    """Own persistent documents; event callbacks only queue bounded background work."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.documents: dict[str, dict[str, Any]] = {}
        self.scopes: dict[str, list[str]] = {}
        self.panels: dict[str, dict[str, Any]] = {}
        self.browsers: dict[str, str] = {}
        self.unavailable: dict[str, str] = {}
        self.invalid: set[str] = set()
        self._awaiting_reanalysis: set[str] = set()
        self.index = _ManualStore(hass, 1, INDEX_KEY, atomic_writes=True)
        self._indexed: set[str] = set()
        self.lock = hass.data.setdefault(DOMAIN, {}).setdefault(
            _DATA_DOCUMENT_LOCK, asyncio.Lock()
        )
        self._refresh_lock = asyncio.Lock()
        self._stopped = False
        self._timer: asyncio.TimerHandle | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._reasons: set[str] = set()
        # When each dashboard's saved configuration was last read, for the
        # Entity filter tab only. A read that finds no change is still a read.
        # No cause is kept: one pass reads every dashboard for whatever woke it,
        # so a per-dashboard cause would be a guess.
        self.config_reads: dict[str, dict[str, Any]] = {}
        self._unsub: list[Any] = []
        self._users: dict[str, Any] = {}
        self._resources: Any = None
        self._renames: dict[tuple[str, str], list[_Rename]] = {}
        self._candidate_changes: set[str] = set()
        self._revived_aliases: set[str] = set()
        self._audit_invalidated = False
        self._running_ticks: dict[str, tuple[str, float]] = {}
        self._context_epoch = uuid.uuid4().hex
        self._context_fences: dict[str, int] = {}
        self.areas_dashboards: set[str] = set()
        self._published_analyses: dict[str, tuple[Any, ...]] = {}
        self._pending_analyses: set[str] = set()
        self._raw_dirty: set[str] = set()
        # The evidence times last queued for saving, by dashboard and entity id.
        self.activity_saved: dict[str, dict[str, str]] = {}
        self._consumption_write_done: asyncio.Event | None = None
        self._raw_expiry_at: Any = None
        self.observation_drops = {"capacity": 0, "invalid_stored": 0}
        self.manual = EntityFilterManual(self)
        self.retirement = EntityFilterRetirement(self)
        self.seeds = EntityFilterSeeds(self)
        self.observations = EntityFilterObservations(self)
        self._document_listeners: dict[
            object, tuple[Callable[[], None], Callable[[], None]]
        ] = {}

    @callback
    def async_subscribe_documents(
        self, on_change: Callable[[], None], on_stop: Callable[[], None]
    ) -> Callable[[], None]:
        """Listen for completed publications, without retaining document copies."""
        if self._stopped or len(self._document_listeners) >= MAX_DOCUMENT_SUBSCRIPTIONS:
            raise ValueError("Filter document subscription unavailable")
        key = object()
        self._document_listeners[key] = (on_change, on_stop)

        @callback
        def unsubscribe() -> None:
            self._document_listeners.pop(key, None)

        return unsubscribe

    @callback
    def _notify_documents(self) -> None:
        """Invalidate reads only after the owning transaction confirms storage."""
        if self._stopped:
            return
        for key, (listener, _) in tuple(self._document_listeners.items()):
            if key not in self._document_listeners:
                continue
            try:
                listener()
            except Exception:
                # A subscriber cannot change the outcome of a confirmed write.
                _LOGGER.exception("Filter document invalidation listener failed")

    async def async_load(self) -> None:
        # A replaced service may still own an executor write and its index commit.
        async with self.lock:
            state = self.hass.data.setdefault(DOMAIN, {})
            pending = state.get(_DATA_UNCONFIRMED_WRITE)
            recovered = None
            if pending is not None:
                # Recovery belongs to a replacement, never the stale writer.
                if pending.owner is self:
                    raise OSError("Filter document storage requires a replacement")
                if pending.rollback_required:
                    store = _ManualStore(
                        self.hass,
                        pending.version,
                        pending.key,
                        minor_version=pending.minor_version,
                        atomic_writes=True,
                    )
                    await store.async_save(pending.snapshot, rollback=pending)
                    recovered = pending.snapshot
                else:
                    try:
                        recovered = await Store[dict[str, Any]](
                            self.hass,
                            pending.version,
                            pending.key,
                            minor_version=pending.minor_version,
                            read_only=True,
                        ).async_load()
                    except HomeAssistantError as err:
                        raise OSError(
                            "Filter document storage is still unreadable"
                        ) from err
                dashboard = pending.snapshot.get("dashboard")
                if pending.key == storage_key(dashboard) and _dashboard_key(dashboard):
                    if not _valid(recovered, dashboard):
                        raise OSError("Unconfirmed filter document is invalid")
                elif recovered is None or (
                    pending.key != INDEX_KEY and recovered != pending.snapshot
                ):
                    raise OSError("Unconfirmed filter storage is unavailable")
            valid = await self._async_load()
            if pending is not None:
                if (
                    self.invalid
                    or "index" in self.unavailable
                    or (not valid and (pending.owner is None or pending.owner._indexed))
                ):
                    raise OSError("Filter document reload is invalid")
                dashboard = pending.snapshot.get("dashboard")
                if pending.key == storage_key(dashboard) and _dashboard_key(dashboard):
                    # A new document can precede its index commit. Preserve it
                    # for the normal index writer instead of losing discovery.
                    assert recovered is not None
                    self.documents[dashboard] = recovered
                    await evidence.async_restore_evidence(self)
                if pending.owner is not None:
                    pending.owner.async_stop()
                del state[_DATA_UNCONFIRMED_WRITE]
            for key, document in self.documents.items():
                # Older stored documents cannot prove that the binding and
                # static set came from one analysis. Keep them as last-good
                # until the normal owner refresh analyzes the source again.
                if document.get("source_binding") is not None:
                    if document["analysis_available"]:
                        self._awaiting_reanalysis.add(key)
                    document["analysis_available"] = False
                if "manual_conflict" in document:
                    self.unavailable[key] = "manual_conflict"

    async def _async_load(self) -> bool:
        data = await self.index.async_load()
        if data is None:
            return False
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("dashboards"), list)
            or any(not _dashboard_key(key) for key in data["dashboards"])
        ):
            self.unavailable["index"] = "invalid_document"
            return False
        panels, browsers, retired = (
            data.get("panels", {}),
            data.get("browsers", {}),
            data.get("retired", []),
        )
        if (
            not isinstance(panels, dict)
            or not isinstance(browsers, dict)
            or not isinstance(retired, list)
            or any(
                isinstance(row, dict)
                and "removal" in row
                and not _valid_retired_removal(row["removal"])
                for row in retired
            )
        ):
            self.unavailable["index"] = "invalid_document"
            return False
        if any(
            not isinstance(k, str)
            or not isinstance(v, dict)
            or not isinstance(v.get("home"), str)
            or not isinstance(v.get("reported"), dict)
            or not _seconds(v.get("running_seconds", 0.0))
            or (v.get("user_id") is not None and not isinstance(v["user_id"], str))
            or any(
                not _dashboard_key(path) or not _seconds(date)
                for path, date in v["reported"].items()
            )
            for k, v in panels.items()
        ):
            self.unavailable["index"] = "invalid_document"
            return False
        if any(
            not isinstance(k, str) or not _valid_date(v) for k, v in browsers.items()
        ):
            self.unavailable["index"] = "invalid_document"
            return False
        self.index.confirmed = copy.deepcopy(data)
        self.panels, self.browsers, self.retirement.retired = panels, browsers, retired
        self._indexed = set(data["dashboards"])
        for key in data["dashboards"]:
            if not isinstance(key, str):
                continue
            store = Store[dict[str, Any]](self.hass, 1, storage_key(key))
            value = await store.async_load()
            # Removal can precede the index commit. Core can also return None
            # after quarantining malformed JSON, which must stay unavailable.
            if value is None and await self.hass.async_add_executor_job(
                _missing_document, Path(store.path)
            ):
                continue
            if not _valid(value, key):
                self.invalid.add(key)
                self.unavailable[key] = "invalid_document"
            else:
                assert value is not None
                value.setdefault("edit_revision", 0)
                value.setdefault("manual_entries", {})
                value.setdefault("finding_acknowledgements", {})
                value.setdefault("finding_acceptances", {})
                value.setdefault("static_base", list(value["static"]))
                self.documents[key] = value
        await evidence.async_restore_evidence(self)
        return True

    def context_fence(self, dashboard: str) -> tuple[Any, ...]:
        """Return a lifetime fence; C->D->C never restores the old value."""
        doc = self.documents.get(dashboard, {})
        return (
            self._context_fences.get(dashboard, 0),
            self._context_epoch,
            doc.get("incarnation"),
            doc.get("audit_generation", 0),
            doc.get("source_binding", {}).get("revision", 0),
        )

    @staticmethod
    def _published_basis(
        document: dict[str, Any], context: tuple[Any, ...]
    ) -> tuple[Any, ...]:
        binding = document.get("source_binding", {})
        return (
            context,
            document["identity"],
            document["source_hash"],
            tuple(document["static"]),
            binding.get("version"),
            binding.get("hash"),
        )

    def capture_published_read_fence(
        self, dashboards: Iterable[str]
    ) -> PublishedReadFence | None:
        """Capture confirmed analysis; the caller holds the owner lock.

        This does not validate a plan made before capture, authenticate a caller,
        or establish freshness for source changes the owner has not observed.
        """
        state = self.hass.data.get(DOMAIN, {})
        if (
            self._stopped
            or state.get(DATA_DOCUMENTS) is not self
            or self.hass.state in {CoreState.stopping, CoreState.final_write}
            or _DATA_UNCONFIRMED_WRITE in state
            or any(key in self.unavailable for key in ("adapter", "index"))
        ):
            return None
        try:
            registry = dashboard_registry(self.hass)
        except AnalysisUnavailable:
            return None
        keys: set[str] = set()
        for key in dashboards:
            if not _dashboard_key(key):
                return None
            keys.add(key)
            if len(keys) > SCOPE_LIMIT:
                return None
        if not keys:
            return None
        rows = []
        for key in sorted(keys):
            document = self.documents.get(key)
            if (
                document is None
                or registry.get(key, {}).get("identity") != document["identity"]
                or key not in self._indexed
                or key in self.invalid
                or key in self.unavailable
                or key in self.retirement._retired_contexts
                or document.get("analysis_available") is not True
                or self._published_analyses.get(key)
                != self._published_basis(document, self.context_fence(key))
            ):
                return None
            binding = document.get("source_binding", {})
            rows.append(
                PublishedDocumentFence(
                    key,
                    self.context_fence(key),
                    document["identity"],
                    document["revision"],
                    document.get("edit_revision", 0),
                    document["source_revision"],
                    binding.get("version"),
                    binding.get("hash"),
                    tuple(document["static"]),
                )
            )
        return PublishedReadFence(tuple(rows))

    def published_read_fence_current(self, fence: PublishedReadFence) -> bool:
        """Recheck the same read after awaits; the caller holds the owner lock."""
        return (
            isinstance(fence, PublishedReadFence)
            and self.capture_published_read_fence(
                row.dashboard for row in fence.documents
            )
            == fence
        )

    async def async_confirm_consumption(
        self,
        dashboard: str,
        entity_ids: tuple[str, ...],
        authorized: Callable[[], bool],
        reason: str = "native_consumption",
    ) -> bool:
        """Persist observed ids while the caller holds the owner lock.

        A qualified native cohort comes from an unfiltered render; a panel
        report adds what a filtered render read and did not have.
        """
        current = self.documents[dashboard]
        candidate = copy.deepcopy(current)
        mark = {"unfiltered": True} if reason == "native_consumption" else {}
        for entity_id in entity_ids:
            previous = candidate["observed"].get(entity_id, {})
            candidate["observed"][entity_id] = {
                **previous,
                "last_day": max(current["report_day"], previous.get("last_day", 0)),
                **mark,
                **({"reported": True} if reason == "panel_report" else {}),
            }
        return await self._async_commit_observed(
            dashboard, current, candidate, reason, authorized
        )

    async def async_record_report_day(
        self,
        dashboard: str,
        used: Iterable[str],
        authorized: Callable[[], bool],
    ) -> bool:
        """Count a report-day, refresh what was used and age the unused.

        The caller holds the owner lock and has admitted a panel report from a
        filtered render naming at least one id read or missing. The first such
        report on a UTC day (the day on which the app resends what it still
        reads) advances the dashboard's report-day; every id it names refreshes
        its observed row; a row unused for more than RETENTION_REPORT_DAYS
        report-days leaves.
        Static entities and pins are separate lists and never age, and nothing
        ages while the dashboard is add-only.
        """
        current = self.documents[dashboard]
        candidate = copy.deepcopy(current)
        today = dt_util.utcnow().date().isoformat()
        # Dates only move forward, so a clock stepped back cannot count a
        # day twice and age observations early.
        if today > current.get("report_date", ""):
            candidate["report_day"] += 1
            candidate["report_date"] = today
        day = candidate["report_day"]
        observed = candidate["observed"]
        for entity_id in set(used) & set(observed):
            observed[entity_id] = {**observed[entity_id], "last_day": day}
        for entity_id in [
            entity_id
            for entity_id, row in observed.items()
            if day - row["last_day"] > RETENTION_REPORT_DAYS
            and "add_only" not in candidate
        ]:
            del observed[entity_id]
        return await self._async_commit_observed(
            dashboard, current, candidate, "retention", authorized
        )

    async def _async_commit_observed(
        self,
        dashboard: str,
        current: dict[str, Any],
        candidate: dict[str, Any],
        reason: str,
        authorized: Callable[[], bool],
    ) -> bool:
        if candidate == current:
            return authorized()
        if (
            self._stopped
            or "index" in self.unavailable
            or _DATA_UNCONFIRMED_WRITE in self.hass.data.get(DOMAIN, {})
        ):
            # Another write's recovery is pending; never take it over.
            return False
        candidate["edit_revision"] = current.get("edit_revision", 0) + 1
        before, after = _effective(current), _effective(candidate)
        candidate["effective"] = after
        if before != after:
            candidate["revision"] += 1
            candidate["last_change"] = {
                "reasons": [reason],
                "added": sorted(set(after) - set(before)),
                "removed": sorted(set(before) - set(after)),
                "at": dt_util.utcnow().isoformat(),
            }
        if (
            candidate["edit_revision"] > _MAX_EDIT_REVISION
            or candidate["revision"] > _MAX_EDIT_REVISION
            or len(candidate["observed"]) > MAX_ENTITY_IDS
            or not _valid(candidate, dashboard)
        ):
            return False
        key = storage_key(dashboard)
        try:
            previous = await Store[dict[str, Any]](
                self.hass, 1, key, read_only=True
            ).async_load()
        except HomeAssistantError:
            return False
        if previous is None or not _valid(previous, dashboard) or not authorized():
            return False
        store = _ManualStore(self.hass, 1, key, atomic_writes=True)
        finished = self._consumption_write_done = asyncio.Event()
        committed = False
        try:
            await store.async_save(candidate)
            if authorized():
                self.documents[dashboard] = candidate
                self._raw_dirty.discard(dashboard)
                committed = True
                self._notify_documents()
        except OSError:
            return False
        finally:
            try:
                if not committed:
                    await self._async_restore_consumption(store, previous)
            finally:
                self._consumption_write_done = None
                finished.set()
        return committed

    async def _async_restore_consumption(
        self, store: _ManualStore, previous: dict[str, Any]
    ) -> None:
        # Keep the owner lock and make reload restore the exact prior disk
        # state if the immediate rollback cannot be confirmed.
        state = self.hass.data[DOMAIN]
        rollback = state[_DATA_UNCONFIRMED_WRITE] = _UnconfirmedWrite(
            store.key,
            store.version,
            store.minor_version,
            previous,
            self,
            rollback_required=True,
        )
        self.unavailable["index"] = "storage_error"
        try:
            await store.async_save(previous, rollback=rollback)
        except OSError:
            pass
        finally:
            if store.confirmed is previous:
                state.pop(_DATA_UNCONFIRMED_WRITE)
                self.unavailable.pop("index")

    def _fence_context(self, dashboard: str | None = None) -> None:
        keys = (
            self.documents.keys() | self._pending_analyses
            if dashboard is None
            else (dashboard,)
        )
        for key in keys:
            self._context_fences[key] = self._context_fences.get(key, 0) + 1

    async def _checkpoint_running(self, _now: Any) -> None:
        async with self.lock:
            if not self._stopped and self.panels:
                self._update_running()
                await self._save_index(checkpoint=True)

    async def _save_index(
        self, *, retired: list[dict[str, Any]] | None = None, checkpoint: bool = False
    ) -> None:
        if "index" in self.unavailable:
            return
        for key in self.documents.keys() - self._indexed:
            await _ManualStore(
                self.hass, 1, storage_key(key), atomic_writes=True
            ).async_save(self.documents[key])
        data: dict[str, Any] = {
            "dashboards": sorted(self.documents.keys() | self.invalid),
            "panels": copy.deepcopy(self.panels),
            "browsers": copy.deepcopy(self.browsers),
            "retired": copy.deepcopy(
                self.retirement.retired if retired is None else retired
            ),
        }

        def contents(index: dict[str, Any]) -> dict[str, Any]:
            # Only elapsed session time can wait for the periodic checkpoint.
            if checkpoint:
                return index
            panels = {
                key: panel | {"running_seconds": 0}
                for key, panel in index.get("panels", {}).items()
            }
            return index | {"panels": panels}

        previous = self.index.confirmed
        if (
            previous is not None
            and self._indexed == set(data["dashboards"])
            and contents(previous) == contents(data)
        ):
            return
        try:
            await self.index.async_save(data)
        finally:
            if self.index.confirmed is data:
                self._indexed = set(data["dashboards"])
                if retired is not None:
                    self.retirement.retired = retired
                    self._notify_documents()

    async def async_get_document(self, dashboard: str) -> dict[str, Any] | None:
        """Read an independent diagnostic snapshot, never a mutable live document."""
        doc = self.documents.get(dashboard)
        return copy.deepcopy(doc) if doc is not None else None

    def diagnostics(self) -> dict[str, Any]:
        """Expose scope, unavailable documents and retained retired incarnations."""
        return copy.deepcopy(
            {
                "scopes": self.scopes,
                "retired": self.retirement.retired,
                "unavailable": self.unavailable,
                "documents": {
                    key: {
                        field: copy.deepcopy(doc.get(field))
                        for field in (
                            "revision",
                            "source_revision",
                            "audit_generation",
                            "analysis_available",
                            "last_change",
                        )
                    }
                    for key, doc in self.documents.items()
                },
                "observation_drops": self.observation_drops,
                "raw_observations": {
                    key: {
                        "ids": len(doc["raw_observations"]["ids"]),
                        "bytes": doc["raw_observations"]["bytes"],
                        "dropped": dict(doc["raw_observations"]["dropped"]),
                    }
                    for key, doc in self.documents.items()
                    if "raw_observations" in doc
                },
                "serving": False,
            }
        )

    @callback
    def schedule(self, reason: str = "change") -> None:
        """Coalesce a burst without analyzing in a dispatcher callback."""
        if self._stopped:
            return
        if reason in _MANUAL_REFRESH_REASONS:
            for key, document in self.documents.items():
                relevant = (
                    (
                        document["structural"]
                        and reason not in {"lovelace_updated", "resources"}
                    )
                    or bool(
                        self._candidate_changes.intersection(
                            set(document["candidates"]) | set(document["static"])
                        )
                    )
                    or bool(
                        self._candidate_changes.intersection(
                            document.get("renames", {})
                        )
                    )
                )
                if reason == "state_selector":
                    relevant = bool(document.get("state_selectors"))
                relevant |= bool(self._renames.get((key, document["incarnation"])))
                if relevant:
                    if reason not in {
                        "lovelace_updated",
                        "resources",
                        "state_changed",
                        "state_selector",
                    }:
                        self._fence_context(key)
                    self.manual._manual_mutation_epochs[key] = (
                        self.manual._manual_mutation_epochs.get(key, 0) + 1
                    )
        if reason == "resources":
            self._fence_context()
        self._reasons.add(reason)
        if self._timer is not None:
            self._timer.cancel()
        self._timer = self.hass.loop.call_later(DEBOUNCE_SECONDS, self._start)

    @callback
    def _start(self) -> None:
        self._timer = None
        task = self.hass.async_create_task(self.async_refresh())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def async_set_panel_scope(
        self, panel_id: str, home_dashboard: str, user_id: str | None = None
    ) -> None:
        self.panels[panel_id] = {
            "home": home_dashboard,
            "user_id": user_id,
            "reported": self.panels.get(panel_id, {}).get("reported", {}),
            "running_seconds": self.panels.get(panel_id, {}).get(
                "running_seconds", 0.0
            ),
        }
        await self._subscribe_user(user_id)
        self.schedule("scope")

    async def async_remove_panel(self, panel_id: str) -> None:
        """Release scope only on entry deletion, never on a transient disconnect."""
        self.panels.pop(panel_id, None)
        self.scopes.pop(panel_id, None)
        self._running_ticks.pop(panel_id, None)
        self.schedule("panel_removed")
        async with self.lock:
            if not self._stopped:
                try:
                    await self._save_index()
                except OSError:
                    _LOGGER.exception("Could not save removed panel's filter scope")

    def _update_running(self) -> None:
        # Age navigated scope only while an authenticated panel session is
        # connected. Offline gaps and integration restarts never age it.
        sessions = async_get_sessions(self.hass)
        now = self.hass.loop.time()
        for panel_id, panel in self.panels.items():
            session = sessions.get(panel_id)
            previous = self._running_ticks.pop(panel_id, None)
            if session is None:
                continue
            if previous is not None and previous[0] == session.token:
                panel["running_seconds"] = panel.get("running_seconds", 0.0) + max(
                    0.0, now - previous[1]
                )
            self._running_ticks[panel_id] = (session.token, now)

    async def async_report_dashboard(self, panel_id: str, dashboard: str) -> None:
        registry = dashboard_registry(self.hass)
        if dashboard not in registry or panel_id not in self.panels:
            return
        self._update_running()
        self.panels[panel_id]["reported"][dashboard] = self.panels[panel_id][
            "running_seconds"
        ]
        # Re-reporting an already covered storage dashboard changes accounting,
        # not its source or scope. YAML reports still force the actual reread.
        accounting_only = (
            dashboard in self.scopes.get(panel_id, ())
            and registry[dashboard]["mode"] != "yaml"
            and not any(
                key in self.scopes.get(entry_id, ())
                and panel.get("running_seconds", 0.0) - date >= 30 * 86400
                for entry_id, panel in self.panels.items()
                for key, date in panel.get("reported", {}).items()
            )
        )
        self.schedule(
            "reported_accounting" if accounting_only else "reported_dashboard"
        )

    async def async_report_browser(self, dashboard: str) -> None:
        """Reserve a browser-only document without static analysis."""
        if dashboard not in dashboard_registry(self.hass):
            return
        self.browsers[dashboard] = dt_util.utcnow().isoformat()
        self.schedule("browser")

    async def _subscribe_user(self, user_id: str | None) -> None:
        if not user_id or user_id in self._users:
            return
        from homeassistant.components.frontend import storage

        user = await storage.async_user_store(self.hass, user_id)
        self._users[user_id] = user
        self._unsub.append(
            user.async_subscribe("core", lambda: self.schedule("default_dashboard"))
        )

    async def _home(self, panel: dict[str, Any]) -> str:
        from homeassistant.components.frontend import storage

        home = panel["home"].strip("/")
        if not home:
            await self._subscribe_user(panel.get("user_id"))
            user = self._users.get(panel.get("user_id") or "")
            home = (
                (user.data.get("core") or {}).get("default_panel") if user else None
            ) or ""
            if not home:
                system = await storage.async_system_store(self.hass)
                home = (system.data.get("core") or {}).get(
                    "default_panel"
                ) or "lovelace"
        return str(home).strip("/").split("/")[0]

    async def async_reread_yaml(self, _now: Any = None) -> None:
        """Re-read YAML on the same seam used by the hourly timer and reports."""
        await self.async_refresh(reason="yaml_reread")

    async def async_refresh(self, *, reason: str | None = None) -> None:
        """Refresh scopes and documents from immutable Core source snapshots."""

        async def refresh() -> None:
            try:
                await self._async_refresh(reason=reason)
            except BaseException as err:
                # A failed attempt cannot resurrect old read tokens on retry.
                self._fence_context()
                self._published_analyses.clear()
                # Shutdown refuses new writes; manual edits still report that refusal.
                if not (
                    isinstance(err, OSError)
                    and self.hass.state in {CoreState.stopping, CoreState.final_write}
                ):
                    raise

        task = self.hass.async_create_task(
            refresh(),
            f"{DOMAIN} filter document refresh",
            eager_start=False,
        )
        cancellation = None
        while not task.done():
            try:
                # Cancellation of this wait never cancels the owned transaction.
                await asyncio.wait((task,))
            except asyncio.CancelledError as err:
                cancellation = err
        task.result()
        if cancellation is not None:
            raise cancellation

    def _consume_renames(self, scope: tuple[str, str], captured: list[_Rename]) -> None:
        consumed = {id(item) for item in captured}
        remaining = [
            item for item in self._renames.get(scope, ()) if id(item) not in consumed
        ]
        if remaining:
            self._renames[scope] = remaining
        else:
            self._renames.pop(scope, None)

    def _refresh_panel_inputs(self) -> dict[str, tuple[Any, ...]]:
        """Scope inputs, excluding receipt times and cumulative traffic noise."""
        return {
            panel_id: (
                panel["home"],
                panel.get("user_id"),
                tuple(
                    sorted(
                        key
                        for key, date in panel.get("reported", {}).items()
                        if panel.get("running_seconds", 0.0) - date < 30 * 86400
                    )
                ),
            )
            for panel_id, panel in self.panels.items()
        }

    async def _async_refresh(self, *, reason: str | None = None) -> None:
        # This serializer belongs to the owned task that async_refresh joins
        # despite caller cancellation, including its confirmed-write commit.
        async with self._refresh_lock:
            await self._async_refresh_serialized(reason=reason)

    async def _async_refresh_serialized(self, *, reason: str | None = None) -> None:
        async with self.lock:
            if self._stopped:
                return
            if _DATA_UNCONFIRMED_WRITE in self.hass.data.get(DOMAIN, {}):
                raise OSError("Filter document storage requires a validated reload")
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            reasons = sorted(self._reasons | ({reason} if reason else set())) or [
                "refresh"
            ]
            self._reasons.clear()
            if reasons == ["reported_accounting"]:
                await self._save_index()
                return
            previous_analyses, self._published_analyses = self._published_analyses, {}
            self._pending_analyses.clear()
            try:
                registry = dashboard_registry(self.hass)
            except AnalysisUnavailable:
                self._fence_context()
                self.unavailable["adapter"] = "analysis_unavailable"
                return
            self.unavailable.pop("adapter", None)
            if "index" in self.unavailable:
                self._fence_context()
                return
            renames = {scope: list(items) for scope, items in self._renames.items()}
            candidate_changes, self._candidate_changes = self._candidate_changes, set()
            audit_invalidated, self._audit_invalidated = self._audit_invalidated, False
            revived_aliases, self._revived_aliases = self._revived_aliases, set()
            registered_ids = set(er.async_get(self.hass).entities)
            now = dt_util.utcnow()
            await evidence.async_expire_evidence(self, now)
            # Retire before creating a replacement, including identical config
            # with a new Core storage-dashboard id.
            for key, doc in list(self.documents.items()):
                metadata = registry.get(key)
                if (
                    metadata is None
                    or metadata["identity"] != doc["identity"]
                    or key in self.retirement._retired_contexts
                ):
                    await self.retirement._retire_document(key, doc, now)
            for scope in tuple(self._renames):
                if self.documents.get(scope[0], {}).get("incarnation") != scope[1]:
                    self._renames.pop(scope)
            self._update_running()
            panels = copy.deepcopy(self.panels)
            panel_inputs = self._refresh_panel_inputs()
            browser_inputs = dict(self.browsers)
            owner = self.hass.data.get(DOMAIN, {}).get(DATA_DOCUMENTS)
            owner_epoch = self._context_epoch

        loaded: dict[str, LoadedDashboard] = {}
        details: dict[str, tuple[str, bool, set[str], bool]] = {}
        state_sources: dict[str, bool] = {}
        manual_captures: dict[str, tuple[str, int, int]] = {}
        source_fences: dict[str, tuple[Any, ...]] = {}
        edit_captures: dict[str, tuple[Any, ...]] = {}
        analysis_documents: dict[str, dict[str, Any]] = {}
        manual_static_fences: dict[str, Any] = {}
        failed: set[str] = set()
        results: dict[str, AnalysisResult | None] = {}

        async def load(key: str) -> bool:
            if key in loaded:
                return True
            if key in failed:
                return False
            async with self.lock:
                # Register first-publication and newly discovered navigation
                # keys before any source/registry-dependent await.
                self._pending_analyses.add(key)
                manual_captures[key] = self.manual._manual_fence(key)
                source_fences[key] = self.context_fence(key)
                current = self.documents.get(key, {})
                edit_captures[key] = (
                    current.get("incarnation"),
                    current.get("edit_revision", 0),
                )
                analysis_documents[key] = copy.deepcopy(
                    {k: v for k, v in current.items() if k != "raw_observations"}
                )
                manual_static_fences[key] = self.manual._manual_static_fences.get(
                    key, {}
                ).get("fence")
            try:
                source = (
                    LoadedDashboard(key, None)
                    if registry[key]["mode"] == "builtin"
                    else await async_load_dashboard(
                        self.hass,
                        key,
                        force=registry[key]["mode"] == "yaml"
                        and any(
                            r in reasons for r in ("yaml_reread", "reported_dashboard")
                        ),
                    )
                )
                detail = await self.hass.async_add_executor_job(_source, source)
                state_sources[key] = detail[3]
            except Exception:
                failed.add(key)
                return False
            loaded[key], details[key] = source, detail
            return True

        scopes = {}
        for panel_id, panel in panels.items():
            queue = [await self._home(panel)] + [
                key
                for key, date in panel.get("reported", {}).items()
                if panel.get("running_seconds", 0.0) - date < 30 * 86400
            ]
            found: list[str] = []
            while queue and len(found) < SCOPE_LIMIT:
                key = queue.pop(0)
                if key in found or key not in registry:
                    continue
                found.append(key)
                if await load(key):
                    queue.extend(sorted(details[key][2] - set(found)))
            scopes[panel_id] = found
        wanted = (
            set().union(*(set(scope) for scope in scopes.values())) if scopes else set()
        )
        for key in sorted(wanted & loaded.keys()):
            doc = analysis_documents[key]
            should_analyze = (
                not doc
                or key not in previous_analyses
                or not doc["analysis_available"]
                or details[key][0] != doc["source_hash"]
                or bool(
                    set(doc.get("renames", {})) & (registered_ids | revived_aliases)
                )
                or bool(renames.get((key, doc["incarnation"])))
                or bool(set(doc.get("candidates", ())) & candidate_changes)
                or (
                    doc.get("structural")
                    and (
                        "state_structure" in reasons
                        or any("registry" in r for r in reasons)
                    )
                )
                or ("state_selector" in reasons and state_sources.get(key, False))
                or "resources" in reasons
                or (
                    registry[key]["mode"] == "yaml"
                    and any(r in reasons for r in ("yaml_reread", "reported_dashboard"))
                )
                or "refresh" in reasons
                or manual_static_fences[key] != manual_captures[key]
            )
            if should_analyze:
                try:
                    results[key] = await async_analyze_dashboard(
                        self.hass, key, loaded=loaded[key]
                    )
                except Exception:
                    results[key] = None

        async with self.lock:
            state = self.hass.data.get(DOMAIN, {})
            if self._stopped or state.get(DATA_DOCUMENTS) is not owner:
                self._pending_analyses.difference_update(source_fences)
                return
            if _DATA_UNCONFIRMED_WRITE in state:
                raise OSError("Filter document storage requires a validated reload")
            try:
                current_registry = dashboard_registry(self.hass)
            except AnalysisUnavailable:
                # An observed metadata outage must permanently stale old read
                # tokens, even when the next retry obtains identical inputs.
                self._fence_context()
                current_registry = None
            diagnostic_keys: set[str] | None = None
            if (
                self._context_epoch != owner_epoch
                or current_registry != registry
                or registered_ids != set(er.async_get(self.hass).entities)
                or self._refresh_panel_inputs() != panel_inputs
                or self.browsers != browser_inputs
                or "default_dashboard" in self._reasons
                or "index" in self.unavailable
                or any(
                    self.context_fence(key) != captured
                    or self.manual._manual_fence(key) != manual_captures[key]
                    or (
                        self.documents.get(key, {}).get("incarnation"),
                        self.documents.get(key, {}).get("edit_revision", 0),
                    )
                    != edit_captures[key]
                    for key, captured in source_fences.items()
                )
            ):
                # Preserve existing first-load/YAML diagnostic visibility, but
                # never associate these results with a fresh publication token.
                # A forced Core YAML load emits its own lovelace_updated event;
                # replaying that force on every stale retry would never settle.
                diagnostic_keys = {
                    key
                    for key in loaded
                    if current_registry is not None
                    and self._context_epoch == owner_epoch
                    and self._refresh_panel_inputs() == panel_inputs
                    and self.browsers == browser_inputs
                    and "default_dashboard" not in self._reasons
                    and "index" not in self.unavailable
                    and current_registry.get(key, {}).get("identity")
                    == registry[key]["identity"]
                    and current_registry.get(key, {}).get("mode")
                    == registry[key]["mode"]
                    and self.manual._manual_mutation_epochs.get(key, 0)
                    == manual_captures[key][2]
                    and self.context_fence(key)[2:] == source_fences[key][2:]
                    and (
                        self.documents.get(key, {}).get("incarnation"),
                        self.documents.get(key, {}).get("edit_revision", 0),
                    )
                    == edit_captures[key]
                    and (
                        not analysis_documents[key]
                        or (
                            registry[key]["mode"] == "yaml"
                            and any(
                                r in reasons
                                for r in ("yaml_reread", "reported_dashboard")
                            )
                        )
                    )
                }
                self._reasons.update(
                    set(reasons) - {"yaml_reread", "reported_dashboard"}
                    if diagnostic_keys
                    else reasons
                )
                self._candidate_changes.update(candidate_changes)
                self._revived_aliases.update(revived_aliases)
                self._audit_invalidated |= audit_invalidated
                self.schedule("refresh")
                if not diagnostic_keys:
                    self._pending_analyses.difference_update(source_fences)
                    return
            publications: dict[str, tuple[Any, ...]] = {}
            for key in failed:
                self._fence_context(key)
                self.unavailable[key] = "analysis_unavailable"
            if diagnostic_keys is None:
                self.scopes = scopes
            for key, date in (
                list(self.browsers.items()) if diagnostic_keys is None else ()
            ):
                if (
                    key not in registry
                    or (now - cast(Any, dt_util.parse_datetime(date))).days >= 30
                ):
                    del self.browsers[key]
                    if (
                        key not in wanted
                        and key in self.documents
                        and not _has_manual_intent(self.documents[key])
                    ):
                        current = self.documents[key]
                        activity = current.get("diagnostic_activity")
                        if activity is not None and (
                            now - cast(Any, dt_util.parse_datetime(activity))
                        ) < timedelta(days=evidence.RAW_RETENTION_DAYS):
                            replacement = _new(key, registry[key])
                            replacement["diagnostic_only"] = True
                            replacement["diagnostic_activity"] = activity
                            if "raw_observations" in current:
                                replacement["raw_observations"] = current[
                                    "raw_observations"
                                ]
                            self.documents[key] = replacement
                            self._raw_dirty.add(key)
                        else:
                            del self.documents[key]
                            await Store[dict[str, Any]](
                                self.hass, 1, storage_key(key)
                            ).async_remove()
            for key, current in (
                tuple(self.documents.items()) if diagnostic_keys is None else ()
            ):
                if (
                    key not in wanted
                    and key not in self.browsers
                    and current.get("diagnostic_only") is True
                    and not _has_manual_intent(current)
                    and "diagnostic_activity" not in current
                ):
                    self.documents.pop(key)
                    self._raw_dirty.discard(key)
                    await Store[dict[str, Any]](
                        self.hass, 1, storage_key(key)
                    ).async_remove()
            for key in sorted(
                wanted
                | self.browsers.keys()
                | {
                    key
                    for key, incarnation in renames
                    if self.documents.get(key, {}).get("incarnation") == incarnation
                }
            ):
                if key in self.invalid or (
                    diagnostic_keys is not None and key not in diagnostic_keys
                ):
                    continue
                current = self.documents.get(key) or _new(key, registry[key])
                rename_scope = (key, current["incarnation"])
                if "manual_conflict" in current:
                    # One sticky first-conflict record is not a replayable
                    # lineage. Neither analysis nor later edits resolve it.
                    self.unavailable[key] = "manual_conflict"
                    self._renames.pop(rename_scope, None)
                    continue
                captured_renames = renames.get(rename_scope, [])
                projection = {
                    "pins": current["pins"],
                    "exclusions": current["exclusions"],
                    "manual_entries": dict(current.get("manual_entries", {})),
                    "inactive_exclusions": dict(current.get("inactive_exclusions", {})),
                }
                transitions = []
                stale_renames = []
                for item in captured_renames:
                    if item.intent != _manual_intent(projection, item.old):
                        stale_renames.append(item)
                        continue
                    transitions.append((item.old, item.new))
                    if not _move_manual(projection, item.old, item.new):
                        break
                self._consume_renames(rename_scope, stale_renames)
                doc = copy.deepcopy(
                    {
                        field: value
                        for field, value in current.items()
                        if field != "raw_observations"
                    }
                )
                if "raw_observations" in current:
                    # Raw rows are replaced atomically and never changed by analysis.
                    doc["raw_observations"] = current["raw_observations"]
                if key in wanted or key in self.browsers:
                    doc.pop("diagnostic_only", None)
                doc.setdefault("static_base", list(doc["static"]))
                doc.setdefault("finding_acknowledgements", {})
                doc.setdefault("finding_acceptances", {})
                before = _effective(doc)
                analyzed_manual = None
                manual_before = (
                    list(doc["pins"]),
                    list(doc["exclusions"]),
                    copy.deepcopy(doc.get("manual_entries", {})),
                    copy.deepcopy(doc.get("inactive_exclusions", {})),
                )
                aliases = dict(doc.get("renames", {}))
                referenced = (
                    set(doc["static"])
                    | set(doc["candidates"])
                    | set(doc["pins"])
                    | set(doc["exclusions"])
                    | set(doc.get("inactive_exclusions", {}))
                    | _selected_seed_baselines(doc)
                    | set(doc["observed"])
                )
                for old, new in transitions:
                    if old in referenced or old in aliases.values():
                        aliases[old] = new
                        referenced.discard(old)
                        referenced.add(new)
                # Collapse a burst A -> B -> C to A -> C before considering
                # reuse of intermediate spellings. Bound traversal and drop
                # self/cyclic aliases rather than manufacture another id.
                for old in list(aliases):
                    target = aliases[old]
                    visited = {old}
                    while target in aliases and target not in visited:
                        visited.add(target)
                        target = aliases[target]
                    if target in visited:
                        aliases.pop(old, None)
                    else:
                        aliases[old] = target
                # The old spelling may later identify a different real entity.
                # Registry reuse is authoritative; state-only reuse requires a
                # new state after absence, not a lingering state from the rename.
                retained_aliases = dict(aliases)
                released_aliases = set(aliases) & (registered_ids | revived_aliases)
                live_aliases = set(aliases) - released_aliases
                # A central merge may clear the last imported pin. Capture its
                # legacy attribution before that evidence can disappear.
                legacy_pin_rows = {
                    row["entry_id"]: _legacy_pin_claims_consistent(
                        row, aliases, live_aliases=live_aliases
                    )
                    for row in doc["seeded"]
                    if isinstance(row, dict)
                    and "pin_ownership_version" not in row
                    and (
                        {
                            intent["entity_id"]
                            for intent in row["manual"]
                            if intent["pinned"]
                        }
                        | set(row["imported_pins"])
                    )
                    & aliases.keys()
                }
                # Freeze raw recovery across the whole copied rename burst;
                # finalization below still uses the captured legacy evidence.
                for row in doc["seeded"]:
                    if isinstance(row, dict) and row["entry_id"] in legacy_pin_rows:
                        row["pin_ownership_version"] = _PIN_OWNERSHIP_VERSION
                aliases = {
                    old: new
                    for old, new in aliases.items()
                    if old not in released_aliases
                }
                doc["renames"] = aliases
                analyzed = results.get(key)
                if analyzed is not None and analyzed.available:
                    selector_ids = analyzed.static
                    uses_selector = analyzed.state_selectors
                else:
                    selector_ids = frozenset(doc["static"])
                    uses_selector = bool(doc.get("state_selectors", False))
                selector_rename_pending = uses_selector and any(
                    old in selector_ids and self.hass.states.get(old) is not None
                    for old in aliases
                )
                # Registry rename precedes the entity platform's state move.
                # Current-state selector membership cannot be aliased to a
                # destination until the old live state has gone. Retain its
                # last-good static set while normal manual migration proceeds;
                # the unavailable analysis below withholds offer authority.
                manual_conflict = None
                for old, new in transitions:
                    conflict = {
                        "old": old,
                        "new": new,
                        "source": _conflict_intent(doc, old),
                        "destination": _conflict_intent(doc, new),
                    }
                    if not _move_manual(doc, old, new):
                        manual_conflict = conflict
                        break
                    for row in doc["seeded"]:
                        policy = (
                            row.get("add_policy") if isinstance(row, dict) else None
                        )
                        if policy is not None and old in policy["baseline"]:
                            policy["baseline"] = sorted(
                                (set(policy["baseline"]) - {old}) | {new}
                            )
                    for field in (
                        ("candidates",)
                        if selector_rename_pending
                        else ("static", "candidates", "static_base")
                    ):
                        doc[field] = sorted(
                            {
                                new if item == old else item
                                for item in doc.get(field, [])
                            }
                        )
                    if not selector_rename_pending:
                        for approval in doc["finding_acceptances"].values():
                            approval["entities"] = sorted(
                                {new if i == old else i for i in approval["entities"]}
                            )
                    if old in doc["observed"]:
                        doc["observed"][new] = doc["observed"].pop(old)
                if manual_conflict is None:
                    _finalize_renamed_pin_ownership(
                        doc, retained_aliases, legacy_pin_rows
                    )
                if manual_before != (
                    doc["pins"],
                    doc["exclusions"],
                    doc.get("manual_entries", {}),
                    doc.get("inactive_exclusions", {}),
                ):
                    doc["edit_revision"] = doc.get("edit_revision", 0) + 1
                if manual_conflict is not None:
                    self.unavailable[key] = "manual_conflict"
                    # Discard the entire projected transaction, including any
                    # successful prefix; retain both original attributions.
                    conflicted = dict(current, manual_conflict=manual_conflict)
                    if not _valid(conflicted, key):
                        self.unavailable[key] = "invalid_document"
                        continue
                    store = _ManualStore(
                        self.hass, 1, storage_key(key), atomic_writes=True
                    )
                    try:
                        await store.async_save(conflicted)
                    finally:
                        if store.confirmed is conflicted:
                            self.documents[key] = conflicted
                            self._renames.pop(rename_scope, None)
                    continue
                should_analyze = (
                    key not in self.documents
                    or key not in previous_analyses
                    or not doc["analysis_available"]
                    or (key in details and details[key][0] != doc["source_hash"])
                    or bool(released_aliases)
                    or bool(set(doc["candidates"]) & candidate_changes)
                    or (
                        doc["structural"]
                        and (
                            "state_structure" in reasons
                            or any("registry" in r for r in reasons)
                        )
                    )
                    or ("state_selector" in reasons and state_sources.get(key, False))
                    or "resources" in reasons
                    or (
                        registry[key]["mode"] == "yaml"
                        and any(
                            r in reasons for r in ("yaml_reread", "reported_dashboard")
                        )
                    )
                    or "refresh" in reasons
                    or self.manual._manual_static_fences.get(key, {}).get("fence")
                    != self.manual._manual_fence(key)
                )
                if key in wanted and key in loaded:
                    self.config_reads[key] = {
                        "at": now.isoformat(),
                        "analysed": bool(should_analyze),
                    }
                    _LOGGER.debug(
                        "Entity filter: read dashboard %s configuration (%s), %s",
                        key,
                        ", ".join(reasons),
                        "analysing it" if should_analyze else "unchanged",
                    )
                if selector_rename_pending:
                    self._fence_context(key)
                    doc["analysis_available"] = False
                    self.unavailable[key] = "analysis_unavailable"
                elif key in wanted and should_analyze and key in loaded:
                    result = results.get(key)
                    if result is not None and (
                        result.source != loaded[key].source
                        or result.streamline is not loaded[key].streamline
                    ):
                        result = None
                    if result is not None and result.available:
                        broad_ids = {
                            finding_id(asdict(f))
                            for f in result.findings
                            if f.type == "broad_selector"
                        }
                        active_ids = {
                            fid
                            for fid, approval in doc["finding_acceptances"].items()
                            if _active_acceptance(doc, approval)
                        }
                        if (
                            details[key][0] == doc["source_hash"]
                            and (broad_ids & active_ids)
                            - result.broad_expansions.keys()
                        ):
                            result = None
                    if result is not None and result.available:
                        source_hash, structural, _paths, _state_selector = details[key]
                        source_changed = source_hash != doc["source_hash"]
                        static, candidates = set(result.static), set(result.candidates)
                        for old, new in aliases.items():
                            if old in static or old in candidates:
                                static.discard(old)
                                candidates.discard(old)
                                static.add(new)
                        doc["renames"] = aliases
                        doc["source_revision"] += int(source_changed)
                        doc["source_hash_version"] = (
                            _SOURCE_HASH_VERSION
                            if loaded[key].streamline is not None
                            else _LEGACY_SOURCE_HASH_VERSION
                        )
                        binding_changed = False
                        identity = loaded[key].source
                        if identity is not None:
                            previous_binding = doc.get("source_binding", {})
                            binding_changed = (
                                previous_binding.get("hash") != identity.hash
                                or previous_binding.get("version") != identity.version
                            )
                            if binding_changed:
                                doc["source_binding"] = {
                                    "version": identity.version,
                                    "hash": identity.hash,
                                    "revision": previous_binding.get("revision", 0) + 1,
                                }
                        else:
                            # Internal analysis can succeed without a supported
                            # protocol identity; an older identity cannot name it.
                            binding_changed |= "source_binding" in doc
                            doc.pop("source_binding", None)
                        doc["audit_generation"] += int(
                            source_changed
                            or binding_changed
                            or audit_invalidated
                            or "resources" in reasons
                            or ("state_selector" in reasons and result.state_selectors)
                        )
                        doc["static_base"] = sorted(static)
                        broad_expansions = {
                            fid: sorted({aliases.get(i, i) for i in ids})
                            for fid, ids in result.broad_expansions.items()
                        }
                        for fid, approval in doc["finding_acceptances"].items():
                            if _active_acceptance(doc, approval):
                                approval["entities"] = broad_expansions.get(fid, [])
                        referenced_before = set(doc["static"]) - aliases.keys()
                        doc["static"] = _finding_static(doc)
                        if "add_only" in doc:
                            _keep_dropped(doc, referenced_before)
                        doc.update(
                            static=doc["static"],
                            candidates=sorted(candidates),
                            findings=[asdict(f) for f in result.findings],
                            source_hash=source_hash,
                            structural=structural,
                            state_selectors=result.state_selectors,
                            analysis_available=True,
                        )
                        analyzed_manual = {
                            "fence": manual_captures[key],
                            "incarnation": doc["incarnation"],
                            "source_hash": doc["source_hash"],
                            "static": list(doc["static"]),
                            "ids": frozenset(doc["static"]),
                            "broad_expansions": broad_expansions,
                            "basis": await self.hass.async_add_executor_job(
                                _manual_basis, doc, manual_captures[key]
                            ),
                        }
                        self.unavailable.pop(key, None)
                    else:
                        self._fence_context(key)
                        doc["analysis_available"] = False
                        self.unavailable[key] = "analysis_unavailable"
                elif key in wanted and key not in loaded:
                    doc["analysis_available"] = False
                after = _effective(doc)
                if after != before:
                    doc["revision"] += 1
                    doc["last_change"] = {
                        "reasons": reasons,
                        "added": sorted(set(after) - set(before)),
                        "removed": sorted(set(before) - set(after)),
                        "at": now.isoformat(),
                    }
                doc["effective"] = after
                if not _valid(doc, key):
                    self._fence_context(key)
                    self.unavailable[key] = "invalid_document"
                    continue
                captured = source_fences.get(key)
                if (
                    diagnostic_keys is None
                    and captured is not None
                    and captured == self.context_fence(key)
                    and doc["analysis_available"]
                    and key not in self.unavailable
                    and (
                        "source_binding" in doc
                        # A page with no saved configuration has nothing to identify.
                        or (key in loaded and loaded[key].config is None)
                    )
                    and (
                        analyzed_manual is not None
                        or previous_analyses.get(key)
                        == self._published_basis(doc, captured)
                    )
                ):
                    # Candidate lineage may legitimately advance, but its event
                    # counter and owner epoch must still be the PRE-load ones.
                    published_context = (
                        *captured[:2],
                        doc["incarnation"],
                        doc["audit_generation"],
                        doc.get("source_binding", {}).get("revision", 0),
                    )
                    publications[key] = self._published_basis(doc, published_context)
                previous = self.documents.get(key)
                if previous and key in self._awaiting_reanalysis:
                    previous = previous | {"analysis_available": True}
                # A renewed audit of an unchanged analysis only voids reads made in
                # this run. A restart voids those anyway (new context epoch), so
                # its count is kept live and saved with the next real change.
                if (
                    previous is None
                    or doc | {"audit_generation": previous["audit_generation"]}
                    != previous
                    or key in self._raw_dirty
                ):
                    # The live config_reads clock tracks unchanged checks.
                    if analyzed_manual is not None:
                        doc["analyzed_at"] = now.isoformat()
                    await _ManualStore(
                        self.hass, 1, storage_key(key), atomic_writes=True
                    ).async_save(doc)
                self._awaiting_reanalysis.discard(key)
                self.documents[key] = doc
                if analyzed_manual is not None:
                    self.manual._manual_static_fences[key] = analyzed_manual
                self._raw_dirty.discard(key)
                self._consume_renames(rename_scope, captured_renames)
            for key in tuple(self._raw_dirty):
                if key in self.documents:
                    await _ManualStore(
                        self.hass, 1, storage_key(key), atomic_writes=True
                    ).async_save(self.documents[key])
                self._raw_dirty.discard(key)
            await self._save_index()
            try:
                published_registry = dashboard_registry(self.hass)
            except AnalysisUnavailable:
                self._fence_context()
                published_registry = {}
            for key, basis in publications.items():
                document = self.documents.get(key)
                if (
                    document is not None
                    and published_registry.get(key) == registry.get(key)
                    and published_registry.get(key, {}).get("identity")
                    == document["identity"]
                    and key in self._indexed
                    and key not in self.retirement._retired_contexts
                    and not self._stopped
                    and not any(
                        k in self.unavailable for k in (key, "adapter", "index")
                    )
                    and _DATA_UNCONFIRMED_WRITE not in self.hass.data.get(DOMAIN, {})
                    and basis
                    == self._published_basis(document, self.context_fence(key))
                ):
                    self._published_analyses[key] = basis
                    self._pending_analyses.discard(key)
                else:
                    # Something changed while this was saved, and may have
                    # asked for nothing itself. The repeat has less to save.
                    self._fence_context(key)
                    self.schedule("refresh")
            self.areas_dashboards = {
                key for key, source in loaded.items() if source.uses_areas_strategy
            }
            self._notify_documents()

    async def async_start(self) -> None:
        from homeassistant.components.frontend import storage
        from homeassistant.components.lovelace.const import LOVELACE_DATA

        system = await storage.async_system_store(self.hass)
        self._unsub.append(
            system.async_subscribe("core", lambda: self.schedule("default_dashboard"))
        )
        for panel in list(self.panels.values()):
            await self._subscribe_user(panel.get("user_id"))

        @callback
        def changed(event: Any) -> None:
            if event.event_type == "lovelace_updated":
                updated = event.data.get("url_path") or "lovelace"
                self._fence_context(updated)
            elif event.event_type == EVENT_PANELS_UPDATED:
                self._fence_context()
            invalidates = False
            if event.event_type.endswith("registry_updated"):
                # The captured new source may use selectors absent from the old
                # publication, including before a dashboard's first publication.
                for key in self._pending_analyses:
                    self._fence_context(key)
                changes = event.data.get("changes", {})
                relevant = {
                    "device_id",
                    "area_id",
                    "parent_device_id",  # a device made a child takes its area
                    "hidden_by",
                    "disabled_by",
                    "entity_category",
                    "labels",
                    "name",
                    "original_name",
                }
                invalidates = bool(relevant & changes.keys())
                if (
                    event.event_type == "device_registry_updated"
                    and (
                        event.data.get("action") in {"create", "remove"}
                        or {"name", "name_by_user"} & changes.keys()
                    )
                ) or (
                    event.event_type == "entity_registry_updated"
                    and (
                        event.data.get("action") in {"create", "remove"}
                        or "old_entity_id" in event.data
                        or "device_id" in changes
                    )
                ):
                    self.observations.async_invalidate_consumption()
                if event.event_type == "entity_registry_updated":
                    if event.data.get("action") == "create":
                        entity = er.async_get(self.hass).async_get(
                            event.data.get("entity_id", "")
                        )
                        if entity is not None:
                            invalidates |= bool(entity_area_id(self.hass, entity))
                elif event.event_type != "device_registry_updated":
                    invalidates = True
                if invalidates:
                    self._audit_invalidated = True
                    self._fence_context()
            if event.event_type in (EVENT_PANELS_UPDATED, "lovelace_updated"):
                try:
                    registered = dashboard_registry(self.hass)
                    self.retirement._retired_contexts.update(
                        key
                        for key, doc in self.documents.items()
                        if key not in registered
                        or registered[key]["identity"] != doc["identity"]
                    )
                except AnalysisUnavailable:
                    pass
            state_structure = False
            state_selector = False
            if event.event_type == "call_service":
                if (
                    event.data.get("domain") != "lovelace"
                    or event.data.get("service") != "reload_resources"
                ):
                    return
                self.schedule("resources")
                return
            if event.event_type == "entity_registry_updated":
                old = event.data.get("old_entity_id")
                new = event.data.get("entity_id")
                if isinstance(old, str) and isinstance(new, str) and is_entity_id(new):
                    for key, doc in self.documents.items():
                        if "manual_conflict" in doc:
                            # Further registry events are not permission to move
                            # either attribution or resolve the first conflict.
                            continue
                        scope = (key, doc["incarnation"])
                        pending = self._renames.get(scope, [])
                        referenced = (
                            set(doc["static"])
                            | set(doc["candidates"])
                            | set(doc["pins"])
                            | set(doc["exclusions"])
                            | set(doc["observed"])
                            | _selected_seed_baselines(doc)
                            | doc.get("manual_entries", {}).keys()
                            | doc.get("inactive_exclusions", {}).keys()
                            | set(doc.get("renames", {}).values())
                            | {item.new for item in pending}
                        )
                        if old not in referenced:
                            continue
                        projection = {
                            "pins": doc["pins"],
                            "exclusions": doc["exclusions"],
                            "manual_entries": dict(doc.get("manual_entries", {})),
                            "inactive_exclusions": dict(
                                doc.get("inactive_exclusions", {})
                            ),
                        }
                        for item in pending:
                            if item.intent == _manual_intent(
                                projection, item.old
                            ) and not _move_manual(projection, item.old, item.new):
                                break
                        else:
                            self._renames.setdefault(scope, []).append(
                                _Rename(old, new, _manual_intent(projection, old))
                            )
                elif not invalidates and not any(
                    doc["structural"]
                    or new in doc["candidates"]
                    or new in doc["static"]
                    or new in doc.get("renames", {})
                    for doc in self.documents.values()
                ):
                    return
            elif event.event_type == "state_changed":
                old_state = event.data.get("old_state")
                new_state = event.data.get("new_state")
                existence_changed = old_state is None or new_state is None
                selector_changed = bool(
                    old_state and old_state.attributes.get("is_volume_muted") is True
                ) != bool(
                    new_state and new_state.attributes.get("is_volume_muted") is True
                )
                if selector_changed:
                    for key in self._pending_analyses | self.documents.keys():
                        if key in self._pending_analyses or self.documents[key].get(
                            "state_selectors"
                        ):
                            # Pending source may introduce its first attribute
                            # selector. Retire the PRE-load capture before any
                            # analyzer, permission or confirmed-write await ends.
                            self._fence_context(key)
                            state_selector = True
                # Structural supersets use existence and friendly_name. The
                # qualified family separately tracks boolean-muted membership;
                # raw states and unrelated attributes cannot change that rule.
                metadata_changed = existence_changed or (
                    old_state.attributes.get("friendly_name")
                    != new_state.attributes.get("friendly_name")
                )
                if metadata_changed:
                    entity_id = event.data.get("entity_id")
                    for key in self._pending_analyses | self.documents.keys():
                        document = self.documents.get(key, {})
                        if (
                            key in self._pending_analyses
                            or document.get("structural")
                            or entity_id in document.get("candidates", ())
                            or (
                                existence_changed
                                and entity_id in document.get("static", ())
                            )
                            or entity_id in document.get("renames", {})
                        ):
                            self._fence_context(key)
                state_structure = metadata_changed and any(
                    doc["structural"]
                    and any(key in scope for scope in self.scopes.values())
                    for key, doc in self.documents.items()
                )
                tracked = any(
                    event.data.get("entity_id") in doc["candidates"]
                    or (
                        existence_changed
                        and event.data.get("entity_id") in doc["static"]
                    )
                    or event.data.get("entity_id") in doc.get("renames", {})
                    for doc in self.documents.values()
                )
                if not state_structure and not state_selector and not tracked:
                    return
            elif (
                event.event_type.endswith("registry_updated")
                # A raised fence withholds every dashboard until a refresh.
                and not invalidates
                and not any(doc["structural"] for doc in self.documents.values())
            ):
                return
            if (
                event.event_type == "state_changed"
                and event.data.get("old_state") is None
                and event.data.get("new_state") is not None
            ):
                self._revived_aliases.add(event.data["entity_id"])
            if event.event_type in ("state_changed", "entity_registry_updated"):
                entity_id = event.data.get("entity_id")
                if isinstance(entity_id, str):
                    self._candidate_changes.add(entity_id)
            if state_selector and state_structure:
                self._reasons.add("state_selector")
            self.schedule(
                "state_structure"
                if state_structure
                else "state_selector"
                if state_selector
                else event.event_type
            )

        for event in (
            "lovelace_updated",
            "call_service",
            EVENT_PANELS_UPDATED,
            "entity_registry_updated",
            "device_registry_updated",
            "area_registry_updated",
            "floor_registry_updated",
            "label_registry_updated",
            "state_changed",
        ):
            self._unsub.append(self.hass.bus.async_listen(event, changed))
        resources: Any = getattr(self.hass.data.get(LOVELACE_DATA), "resources", None)
        if hasattr(resources, "async_add_listener"):
            self._resources = resources

            async def resources_changed(*_items: Any) -> None:
                self.schedule("resources")

            self._unsub.append(resources.async_add_listener(resources_changed))
        self._unsub.append(
            async_track_time_interval(
                self.hass, self._checkpoint_running, timedelta(minutes=15)
            )
        )
        self._unsub.append(
            async_track_time_interval(
                self.hass, self.async_reread_yaml, timedelta(hours=1)
            )
        )
        self._unsub.append(
            self.hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, self.async_stop)
        )
        self.schedule("startup")

    @callback
    def async_stop(self, _event: Any = None) -> None:
        self._stopped = True
        if _event is not None and self._consumption_write_done is not None:
            # Core waits tasks registered during STOP, separately from requests
            # that were already waiting on Store I/O before shutdown started.
            self.hass.async_create_task(
                self._consumption_write_done.wait(),
                f"{DOMAIN} finish filter document write",
                eager_start=False,
            )
        listeners, self._document_listeners = self._document_listeners, {}
        for _, stopped in listeners.values():
            try:
                stopped()
            except Exception:
                _LOGGER.exception("Filter document subscription cleanup failed")
        self._context_epoch = uuid.uuid4().hex
        self.observations.async_stop()
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()
        for unsubscribe in self._unsub:
            unsubscribe()
        self._unsub.clear()


async def async_setup_filter_documents(hass: HomeAssistant) -> EntityFilterDocuments:
    """Set up once independently from the prototype's proposal Store."""
    data = hass.data.setdefault(DOMAIN, {})
    if DATA_DOCUMENTS in data:
        return cast(EntityFilterDocuments, data[DATA_DOCUMENTS])
    service = EntityFilterDocuments(hass)
    await service.async_load()
    data[DATA_DOCUMENTS] = service
    await service.async_start()
    return service


@callback
def async_panel_scope_changed(hass: HomeAssistant, session: Any) -> None:
    """Queue scope reconciliation after an authenticated native observation."""
    service = hass.data.get(DOMAIN, {}).get(DATA_DOCUMENTS)
    if service is None:
        return
    observation = session.observations.get("home_dashboard")
    if observation is None or observation.state != "known":
        return
    home = observation.value
    if not isinstance(home, str):
        return
    hass.async_create_task(
        service.async_set_panel_scope(session.entry_id, home, session.user_id)
    )
