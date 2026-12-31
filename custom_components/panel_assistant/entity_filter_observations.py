"""Diagnostic observations and lease-bound native device-card consumption."""

from __future__ import annotations

import copy
import json
import logging
import re
import secrets
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from homeassistant.auth import EVENT_USER_REMOVED, EVENT_USER_UPDATED
from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util

from . import entity_filter_evidence as evidence
from .const import CONF_TRANSPORT_USER_ID, DOMAIN
from .entity_filter_analyzer import is_entity_id
from .entity_filter_consumption import (
    CARD_LIBRARY,
    CARD_SLOT,
    MAX_COHORT,
    READ_POLICY,
    ConsumptionReceipt,
    DeviceCard,
    DeviceMembership,
    current_members,
    saved_device_card,
)
from .entity_filter_document_schema import SCOPE_LIMIT, _new
from .entity_filter_reported_misses import (
    async_add_reported_misses,
    async_record_filtered_reads,
)
from .lovelace_adapter import AnalysisUnavailable, async_load_dashboard
from .runtime import async_get_filter_runtime
from .transport_sessions import async_get_sessions, session_manages

LEASE_SECONDS = 30 * 60
MAX_LEASES_PER_CONNECTION = 16
MAX_LEASES = 256
# Bound observer bookkeeping even for connections that never request a lease.
MAX_CONNECTIONS = 256
MAX_REPORT_BYTES = 66_560
_LOGGER = logging.getLogger(__name__)
_MAX_INTEGER = (1 << 53) - 1
_SOURCE_VERSION = "pa-lovelace-source-v1"


class ObservationError(ValueError):
    """A request that cannot be admitted through the common operation."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class _ConnectionState:
    closed: bool = False
    native_context: str | None = None


@dataclass(frozen=True)
class ObservationPrincipal:
    """Identity derived from the authenticated connection and current session."""

    user: Any = field(repr=False)
    connection: Any = field(repr=False)
    observer: str
    session: Any = field(default=None, repr=False)
    _state: _ConnectionState = field(default_factory=_ConnectionState, repr=False)


@dataclass(frozen=True)
class ObservationResult:
    """Independent admitted-evidence count and incomplete audit outcome."""

    accepted: int
    audit: Mapping[str, str]
    consumption: tuple[str, bool] | None = None

    def as_dict(self) -> dict[str, Any]:
        response = {"accepted": self.accepted, "audit": dict(self.audit)}
        if self.consumption is not None:
            cohort_id, accepted = self.consumption
            response["consumption"] = {"id": cohort_id, "accepted": accepted}
        return response


@dataclass
class _Lease:
    principal: ObservationPrincipal
    snapshot: dict[str, Any]
    view: str
    nonce: str
    expires: float
    activity_at: float
    sequence: int | None = None
    taint: str | None = None
    audit_eligible: bool = False
    consumption_scope: tuple[str, ...] | None = None
    consumption_membership: DeviceMembership | None = None
    consumption: ConsumptionReceipt | None = None


def _integer(value: Any) -> bool:
    return type(value) is int and 0 <= value <= _MAX_INTEGER


def _location(dashboard: Any, view: Any) -> None:
    if (
        not isinstance(dashboard, str)
        or re.fullmatch(r"[a-z0-9_-]{1,64}", dashboard) is None
        or not isinstance(view, str)
        or len(view) > 255
    ):
        raise ObservationError("invalid_format")
    try:
        view.encode("utf-8")
    except UnicodeError as err:
        raise ObservationError("invalid_format") from err


def _nonce(value: Any) -> bool:
    return (
        isinstance(value, str)
        and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) is not None
    )


def _source(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and value.keys() == {"version", "hash"}
        and value.get("version") == _SOURCE_VERSION
        and isinstance(value.get("hash"), str)
        and re.fullmatch(r"[a-f0-9]{64}", value["hash"]) is not None
    )


def validate_applied(value: Any) -> dict[str, Any]:
    """Validate the native embodied-stream status shared by both entry points."""
    if (
        not isinstance(value, dict)
        or value.keys() != {"hash", "count", "authority", "stream", "pending"}
        or not isinstance(value.get("hash"), str)
        or re.fullmatch(r"[a-f0-9]{16}|", value["hash"]) is None
        or not _integer(value.get("count"))
        or value["count"] > 50_000
        or value.get("authority") not in ("panel", "server", "manual")
        or value.get("stream") not in ("filtered", "held", "unfiltered")
        or (
            value.get("pending") is not None
            and (
                not isinstance(value["pending"], str)
                or re.fullmatch(r"[a-f0-9]{16}", value["pending"]) is None
            )
        )
        or (
            value["stream"] == "unfiltered"
            and (value["hash"] != "" or value["count"] != 0)
        )
    ):
        raise ObservationError("invalid_format")
    return value


def _unfiltered_panel(applied: dict[str, Any]) -> bool:
    return (
        applied.get("authority") == "panel"
        and applied.get("stream") == "unfiltered"
        and applied.get("pending") is None
    )


def _result(
    accepted: int, reason: str, consumption: tuple[str, bool] | None = None
) -> ObservationResult:
    return ObservationResult(
        accepted,
        MappingProxyType({"status": "incomplete", "reason": reason}),
        consumption,
    )


class EntityFilterObservations:
    """Keep raw observations independent of explicitly qualified native reports."""

    def __init__(self, documents: Any) -> None:
        self.documents = documents
        self.hass: HomeAssistant = documents.hass
        self._connections: dict[Any, _ConnectionState] = {}
        self._leases: OrderedDict[str, _Lease] = OrderedDict()
        self._subscription_key = ("panel_assistant_filter_context", id(self))
        self._stopped = False

        @callback
        def user_removed(event: Any) -> None:
            for connection, state in list(self._connections.items()):
                if connection.user.id == event.data.get("user_id"):
                    state.closed = True
            for token, lease in list(self._leases.items()):
                if lease.principal._state.closed:
                    del self._leases[token]

        self._unsubscribe_user_removed = self.hass.bus.async_listen(
            EVENT_USER_REMOVED, user_removed
        )
        self._unsubscribe_user_updated = self.hass.bus.async_listen(
            EVENT_USER_UPDATED,
            self._async_user_updated,
        )

    @callback
    def _async_user_updated(self, event: Any) -> None:
        user_id = event.data.get("user_id")
        for lease in self._leases.values():
            if lease.principal.user.id == user_id:
                lease.principal._state.native_context = None

    @callback
    def async_invalidate_consumption(self) -> None:
        """Retire registry-dependent contexts even if membership reverts."""
        for state in self._connections.values():
            state.native_context = None

    def _now(self) -> float:
        return self.hass.loop.time()

    def _active(self, principal: ObservationPrincipal) -> bool:
        try:
            self._check(principal)
        except ObservationError:
            return False
        return True

    def _check(self, principal: ObservationPrincipal) -> None:
        if (
            self._stopped
            or principal._state.closed
            or self._connections.get(principal.connection) is not principal._state
            or principal.connection.user is not principal.user
            or not principal.user.is_active
        ):
            raise ObservationError("session_unknown")
        if principal.session is not None:
            current = async_get_sessions(self.hass).for_request(
                principal.session.token, principal.connection
            )
            if current is not principal.session:
                raise ObservationError("session_unknown")
            if "entity_filter" not in current.capabilities:
                raise ObservationError("capability_not_granted")

    def principal(
        self, connection: Any, session: str | None = None
    ) -> ObservationPrincipal:
        """Resolve identity; callers cannot supply an observer or user id."""
        if self._stopped:
            raise ObservationError("session_unknown")
        native = None
        if session is not None:
            if not isinstance(session, str):
                raise ObservationError("invalid_format")
            native = async_get_sessions(self.hass).for_request(session, connection)
            if native is None:
                raise ObservationError("session_unknown")
            if "entity_filter" not in native.capabilities:
                raise ObservationError("capability_not_granted")
        if connection not in self._connections:
            if len(self._connections) >= MAX_CONNECTIONS:
                raise ObservationError("analysis_unavailable")
            state = self._connections[connection] = _ConnectionState()

            @callback
            def closed() -> None:
                state.closed = True
                self._connections.pop(connection, None)
                for token, lease in list(self._leases.items()):
                    if lease.principal.connection is connection:
                        del self._leases[token]
                # Core iterates subscriptions during close: never remove this
                # callback from that dictionary from inside the callback.

            connection.subscriptions[self._subscription_key] = closed
        principal = ObservationPrincipal(
            connection.user,
            connection,
            "panel" if native is not None else "browser",
            native,
            self._connections[connection],
        )
        self._check(principal)
        return principal

    def _expire(self) -> None:
        now = self._now()
        for token, lease in list(self._leases.items()):
            if lease.expires <= now:
                del self._leases[token]

    def _native_selected(self, principal: ObservationPrincipal) -> bool:
        session = principal.session
        if (
            session is None
            or session.user_id != principal.user.id
            or principal.user.system_generated
            or not session_manages(session)
            or not self._active(principal)
            or not native_filter_transport_selected(self.hass, session.entry_id)
        ):
            return False
        entry = self.hass.config_entries.async_get_entry(session.entry_id)
        runtime = async_get_filter_runtime(self.hass)
        return (
            entry is not None
            and entry.data.get(CONF_TRANSPORT_USER_ID) == principal.user.id
            and runtime is not None
            and runtime.consumption_selected(session.entry_id)
        )

    def _consumption_scope(self, lease: _Lease) -> tuple[str, ...] | None:
        snapshot, principal = lease.snapshot, lease.principal
        card = snapshot.get("consumption_card")
        if (
            not isinstance(card, DeviceCard)
            or not card.matches_view(lease.view)
            or not self._native_selected(principal)
        ):
            return None
        service, dashboard = self.documents, snapshot["dashboard"]
        panel = service.panels.get(principal.session.entry_id, {})
        if (
            panel.get("user_id") != principal.user.id
            or panel.get("home") != snapshot["consumption_home"]
            or service.context_fence(dashboard) != snapshot["fence"]
        ):
            return None
        scope = service.scopes.get(principal.session.entry_id, ())
        if not scope or scope[0] != dashboard or len(scope) > SCOPE_LIMIT:
            return None
        keys = tuple(sorted(set(scope)))
        publication = service.capture_published_read_fence(keys)
        if publication is None:
            return None
        home = next(row for row in publication.documents if row.dashboard == dashboard)
        if (home.source_version, home.source_hash) != (
            snapshot["source"]["version"],
            snapshot["source"]["hash"],
        ) or any(
            evidence.dashboard_metadata(service, principal.user, key) is None
            for key in keys
        ):
            return None
        matched = False
        for key in keys:
            for row in service.documents[key]["findings"]:
                if row.get("present", True):
                    if matched or key != dashboard or not card.matches_finding(row):
                        return None
                    matched = True
        return keys if matched else None

    def _current_consumption_lease(self, lease: _Lease, context: str) -> bool:
        membership = lease.consumption_membership
        return (
            lease.principal._state.native_context == context
            and self._leases.get(context) is lease
            and lease.expires > self._now()
            and lease.taint is None
            and lease.consumption_scope is not None
            and membership is not None
            and self._consumption_scope(lease) == lease.consumption_scope
            and current_members(
                self.hass, lease.principal.user, lease.snapshot["consumption_card"]
            )
            == membership
        )

    def current_consumption(
        self, session: Any, dashboard: str, user: Any
    ) -> ConsumptionReceipt | None:
        """Return the user/session's one current receipt with live membership."""
        state = self._connections.get(session.connection)
        context = state.native_context if state is not None else None
        lease = self._leases.get(context) if context is not None else None
        status = session.filter_status or {}
        if (
            context is None
            or lease is None
            or lease.principal.session is not session
            or lease.principal.user is not user
            or (receipt := lease.consumption) is None
            or receipt.dashboard != dashboard
            or status.get("dashboard") != dashboard
            or status.get("view") != lease.view
            or not _unfiltered_panel(status.get("applied", {}))
            or not self._current_consumption_lease(lease, context)
        ):
            return None
        return receipt

    async def _async_source_snapshot(
        self, principal: ObservationPrincipal, dashboard: str
    ) -> dict[str, Any]:
        """Bind the protocol identity of one immutable Core-served snapshot."""
        user = principal.user
        async with self.documents.lock:
            metadata = evidence.dashboard_metadata(self.documents, user, dashboard)
            if metadata is None or not self._active(principal):
                raise KeyError(dashboard)
            if (
                dashboard in self.documents.invalid
                or "index" in self.documents.unavailable
            ):
                raise AnalysisUnavailable("Stored dashboard unavailable")
            await evidence.async_expire_evidence(self.documents, dt_util.utcnow())
            if (
                any(dashboard in scope for scope in self.documents.scopes.values())
                and self.documents.unavailable.get(dashboard) == "analysis_unavailable"
            ):
                raise AnalysisUnavailable("Required analysis unavailable")
            fence = self.documents.context_fence(dashboard)
            # The lease binds the Core source, independent of external analysis
            # definitions. Resolve those only in the normal analysis path.
            loaded = await async_load_dashboard(
                self.documents.hass, dashboard, include_streamline=False
            )
            selected = metadata["mode"] == "storage" and self._native_selected(
                principal
            )
            card = saved_device_card(loaded.config) if selected else None
            home_config = None
            if card is not None:
                panel = self.documents.panels.get(principal.session.entry_id, {})
                home_config = panel.get("home")
                if (
                    not isinstance(home_config, str)
                    or not card.matches_view(home_config.strip("/").partition("/")[2])
                    or await self.documents._home(panel) != dashboard
                ):
                    card = None
            if (
                loaded.source is None
                or fence != self.documents.context_fence(dashboard)
                or metadata
                != evidence.dashboard_metadata(self.documents, user, dashboard)
                or not self._active(principal)
            ):
                raise AnalysisUnavailable("Snapshot unavailable or superseded")
            doc = self.documents.documents.get(dashboard)
            if doc is not None and (
                dashboard in self.documents.retirement._retired_contexts
                or doc["identity"] != metadata["identity"]
            ):
                await self.documents.retirement._retire_document(
                    dashboard, doc, dt_util.utcnow()
                )
                if (
                    metadata
                    != evidence.dashboard_metadata(self.documents, user, dashboard)
                    or fence[:2] != self.documents.context_fence(dashboard)[:2]
                    or not self._active(principal)
                ):
                    raise AnalysisUnavailable("Retired snapshot superseded")
                doc = None
            if doc is None:
                doc = _new(dashboard, metadata)
                doc["diagnostic_only"] = True
            if (
                "diagnostic_activity" not in doc
                and "raw_observations" not in doc
                and sum(
                    "diagnostic_activity" in item or "raw_observations" in item
                    for item in self.documents.documents.values()
                )
                >= evidence.RAW_DASHBOARD_LIMIT
            ):
                raise AnalysisUnavailable("Diagnostic dashboard capacity reached")
            prior = doc.get("source_binding")
            if (
                doc["audit_generation"] >= _MAX_INTEGER
                or (prior or {}).get("revision", 0) >= _MAX_INTEGER
            ):
                raise AnalysisUnavailable("Source counters exhausted")
            self.documents.documents[dashboard] = doc
            source: dict[str, Any] = {
                "version": loaded.source.version,
                "hash": loaded.source.hash,
            }
            changed = prior is None or any(prior.get(k) != v for k, v in source.items())
            if changed:
                source["revision"] = (prior or {}).get("revision", 0) + 1
                doc["source_binding"] = source
                doc["audit_generation"] += 1
                # The retained static set belongs to the previous analysis.
                # Only the normal analyzer may make this new source current.
                doc["analysis_available"] = False
            changed |= "diagnostic_activity" not in doc
            doc["diagnostic_activity"] = dt_util.utcnow().isoformat()
            evidence.mark_activity(self.documents, dashboard, changed=changed)
            self.documents.schedule("source_context")
            return {
                "dashboard": dashboard,
                "incarnation": doc["incarnation"],
                "source": copy.deepcopy(doc["source_binding"]),
                "generation": doc["audit_generation"],
                "fence": self.documents.context_fence(dashboard),
                "consumption_card": card,
                "consumption_home": home_config,
            }

    async def async_begin_render(
        self,
        principal: ObservationPrincipal,
        dashboard: str,
        view: str,
        render_nonce: str,
    ) -> dict[str, Any]:
        _location(dashboard, view)
        if not _nonce(render_nonce):
            raise ObservationError("invalid_format")
        self._check(principal)
        token = secrets.token_urlsafe(32)
        if principal.session is not None:
            principal._state.native_context = token
        try:
            snapshot = await self._async_source_snapshot(principal, dashboard)
        except KeyError as err:
            self._check(principal)
            raise ObservationError("not_found") from err
        except AnalysisUnavailable as err:
            self._check(principal)
            raise ObservationError("analysis_unavailable") from err
        self._check(principal)
        if snapshot["fence"] != self.documents.context_fence(dashboard):
            raise ObservationError("analysis_unavailable")
        self._expire()
        own = [
            token
            for token, lease in self._leases.items()
            if lease.principal.connection is principal.connection
            and lease.principal.user.id == principal.user.id
        ]
        while len(own) >= MAX_LEASES_PER_CONNECTION:
            del self._leases[own.pop(0)]
        while len(self._leases) >= MAX_LEASES:
            self._leases.popitem(last=False)
        now = self._now()
        lease = self._leases[token] = _Lease(
            principal,
            copy.deepcopy(snapshot),
            view,
            render_nonce,
            now + LEASE_SECONDS,
            now,
        )
        response = {
            "context": token,
            "dashboard": dashboard,
            "incarnation": snapshot["incarnation"],
            "source": copy.deepcopy(snapshot["source"]),
            "generation": snapshot["generation"],
            "view": view,
            "audit_eligible": False,
        }
        if principal._state.native_context == token:
            lease.consumption_scope = self._consumption_scope(lease)
            if lease.consumption_scope is not None:
                lease.consumption_membership = current_members(
                    self.hass, principal.user, snapshot["consumption_card"]
                )
                if lease.consumption_membership is not None:
                    response["read_policy"] = READ_POLICY
        return response

    def _validate(
        self,
        principal: ObservationPrincipal,
        dashboard: Any,
        view: Any,
        read: Any,
        missing: Any,
        dropped: Any,
        complete: Any,
        context: Any,
        loaded_source: Any,
        stream: Any,
        lifecycle: Any,
        applied: Any,
        consumption: Any,
    ) -> None:
        _location(dashboard, view)
        if (
            not _integer(dropped)
            or type(complete) is not bool
            or stream not in ("filtered", "held", "unfiltered")
            or any(
                not isinstance(ids, list)
                or len(ids) > 1024
                or any(
                    not isinstance(item, str) or not is_entity_id(item) for item in ids
                )
                for ids in (read, missing)
            )
        ):
            raise ObservationError("invalid_format")
        if applied is not None:
            validate_applied(applied)
            if principal.session is None or applied["stream"] != stream:
                raise ObservationError("invalid_format")
        if consumption is not None and (
            principal.session is None
            or not isinstance(consumption, dict)
            or consumption.keys() != {"id", "policy", "slot", "generation", "library"}
            or not _nonce(consumption["id"])
            or consumption["policy"] != READ_POLICY
            or consumption["slot"] != CARD_SLOT
            or not _integer(consumption["generation"])
            or consumption["generation"] == 0
            or consumption["library"] != CARD_LIBRARY
        ):
            raise ObservationError("invalid_format")
        bound = any(item is not None for item in (context, loaded_source, lifecycle))
        if bound and (
            not isinstance(context, str)
            or not 1 <= len(context) <= 128
            or not context.isascii()
            or not _source(loaded_source)
            or not isinstance(lifecycle, dict)
            or lifecycle.keys()
            != {
                "render_nonce",
                "qualified_start",
                "activity_seq",
                "quiet_ms",
                "clean",
            }
            or not _nonce(lifecycle.get("render_nonce"))
            or type(lifecycle.get("qualified_start")) is not bool
            or type(lifecycle.get("clean")) is not bool
            or not _integer(lifecycle.get("activity_seq"))
            or not _integer(lifecycle.get("quiet_ms"))
        ):
            raise ObservationError("invalid_format")
        # The transport adapter caps the actual complete wire envelope. This
        # internal API has no message id; defensively cap its corresponding
        # payload without inventing extra fields or reserving synthetic bytes.
        native = principal.session is not None
        envelope: dict[str, Any] = {
            "type": "panel_assistant/filter_report"
            if native
            else "panel_assistant/browser_filter_report",
            "dashboard": dashboard,
            "view": view,
            "read": read,
            "missing": missing,
            "dropped": dropped,
            "complete": complete,
        }
        if bound:
            envelope.update(
                context=context, loaded_source=loaded_source, lifecycle=lifecycle
            )
        if native:
            envelope["session"] = principal.session.token
        if applied is not None:
            envelope["applied"] = applied
        if consumption is not None:
            envelope["consumption"] = consumption
        try:
            size = len(
                json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode(
                    "utf-8"
                )
            )
        except (ValueError, TypeError, UnicodeError) as err:
            raise ObservationError("invalid_format") from err
        if size > MAX_REPORT_BYTES:
            raise ObservationError("invalid_format")

    async def async_ingest_observation(
        self,
        principal: ObservationPrincipal,
        dashboard: str,
        view: str,
        read: list[str],
        missing: list[str],
        dropped: int,
        complete: bool,
        *,
        context: str | None = None,
        loaded_source: dict[str, Any] | None = None,
        stream: str,
        lifecycle: dict[str, Any] | None = None,
        applied: dict[str, Any] | None = None,
        consumption: dict[str, Any] | None = None,
    ) -> ObservationResult:
        self._validate(
            principal,
            dashboard,
            view,
            read,
            missing,
            dropped,
            complete,
            context,
            loaded_source,
            stream,
            lifecycle,
            applied,
            consumption,
        )
        # Only primitive fields survive validation; copy before awaited work.
        applied = dict(applied) if applied is not None else None
        self._check(principal)
        reason = "promotion_unqualified" if complete else "evidence_only"
        acknowledgement = (
            (consumption["id"], False) if consumption is not None else None
        )
        receipt = None
        if (
            consumption is not None
            and applied is not None
            and _unfiltered_panel(applied)
            and not complete
            and not missing
            and 1 <= len(read) <= MAX_COHORT
            and len(set(read)) == len(read)
        ):
            receipt = ConsumptionReceipt(
                consumption["id"],
                consumption["generation"],
                dashboard,
                tuple(sorted(read)),
            )
        if applied is not None and principal.session is not None:
            state = principal._state
            token = state.native_context
            active = self._leases.get(token) if token is not None else None
            if (
                active is not None
                and active.principal.session is principal.session
                and (
                    active.snapshot["dashboard"] != dashboard
                    or active.view != view
                    or not _unfiltered_panel(applied)
                    or dropped
                )
            ):
                state.native_context = None
        if (
            evidence.dashboard_metadata(self.documents, principal.user, dashboard)
            is None
        ):
            return _result(0, reason, acknowledgement)
        # A filtered report changes only the document it was admitted against.
        incarnation = self.documents.documents.get(dashboard, {}).get("incarnation")
        self._expire()
        lease = self._leases.get(context) if context is not None else None
        provenance: dict[str, Any] = {
            "observer": principal.observer,
            "context_status": "absent" if context is None else "unknown",
            "stream": stream,
        }
        if context is not None and lease is None:
            reason = "unknown_context"
        elif lease is not None:
            belongs = (
                lease.principal.connection is principal.connection
                and lease.principal.user.id == principal.user.id
                and lease.principal.session is principal.session
            )
            if not belongs:
                reason = "unknown_context"
            else:
                snapshot = lease.snapshot
                provenance.update(
                    source=copy.deepcopy(snapshot["source"]),
                    incarnation=snapshot["incarnation"],
                    generation=snapshot["generation"],
                    context_status="current",
                )
                if snapshot["fence"] != self.documents.context_fence(dashboard):
                    lease.taint = lease.taint or "stale_context"
                if snapshot["dashboard"] != dashboard or lease.view != view:
                    lease.taint = lease.taint or "invalid_lifecycle"
                assert lifecycle is not None and loaded_source is not None
                if lifecycle["render_nonce"] != lease.nonce:
                    lease.taint = lease.taint or "invalid_lifecycle"
                if loaded_source != {
                    key: snapshot["source"][key] for key in ("version", "hash")
                }:
                    lease.taint = lease.taint or "source_mismatch"
                if (
                    not lifecycle["qualified_start"]
                    or not lifecycle["clean"]
                    or dropped
                    or stream != "unfiltered"
                ):
                    lease.taint = lease.taint or "unclean_render"
                sequence = lifecycle["activity_seq"]
                if lease.sequence is not None and sequence < lease.sequence:
                    lease.taint = lease.taint or "invalid_lifecycle"
                if lease.sequence is None or sequence > lease.sequence:
                    lease.activity_at = self._now()
                lease.sequence = sequence
                if lease.taint:
                    reason = lease.taint
                    provenance["context_status"] = lease.taint
                elif complete and (
                    lifecycle["quiet_ms"] < 60_000
                    or self._now() - lease.activity_at < 60
                ):
                    reason = "not_quiet"
        admitted: list[str] = []
        accepted = await evidence.async_record_observation(
            self.documents,
            principal.user,
            dashboard,
            view,
            read,
            missing,
            provenance,
            dropped,
            active=lambda: self._active(principal),
            expected_fence=(
                lease.snapshot["fence"]
                if lease is not None and provenance["context_status"] == "current"
                else None
            ),
            admitted=admitted,
        )
        _LOGGER.debug(
            "Entity filter: %s report for dashboard %s view %s: %d read, "
            "%d missing, %d recorded",
            principal.observer,
            dashboard,
            view,
            len(read),
            len(missing),
            accepted,
        )
        if (
            principal.observer == "panel"
            and applied is not None
            and applied["stream"] == "filtered"
            and admitted
        ):
            # Only ids the evidence owner recorded from this report count. Reads
            # and misses are both use: they count the day first, so a miss added
            # below takes that day. A panel on its own filter reports ids the
            # served set holds as missing and never reads them.
            await async_record_filtered_reads(
                self.documents,
                principal.user,
                dashboard,
                incarnation,
                admitted,
                lambda: self._active(principal),
            )
            # An id read present in the same report is in the panel's stream
            # already; only ids that were never present are misses.
            if missing:
                await async_add_reported_misses(
                    self.documents,
                    principal.user,
                    dashboard,
                    incarnation,
                    [
                        entity_id
                        for entity_id in missing
                        if entity_id in admitted and entity_id not in set(read)
                    ],
                    lambda: self._active(principal),
                )
        self._check(principal)
        if (
            lease is not None
            and provenance["context_status"]
            not in (
                "unknown",
                "absent",
            )
            and lease.snapshot["fence"] != self.documents.context_fence(dashboard)
        ):
            lease.taint = lease.taint or "stale_context"
            reason = lease.taint
        if (
            applied is not None
            and principal.session is not None
            and evidence.dashboard_metadata(self.documents, principal.user, dashboard)
            is not None
        ):
            principal.session.filter_status = {
                "dashboard": dashboard,
                "view": view,
                "applied": applied,
                "received_at": dt_util.utcnow().isoformat(),
            }

            if (
                receipt is not None
                and lease is not None
                and context is not None
                and provenance["context_status"] == "current"
            ):
                acknowledgement = (
                    receipt.apply_identity,
                    await self._async_confirm_consumption(lease, context, receipt),
                )
                self._check(principal)
            if (runtime := async_get_filter_runtime(self.hass)) is not None:
                runtime.changed(principal.session.entry_id)
        return _result(accepted, reason, acknowledgement)

    async def _async_confirm_consumption(
        self,
        lease: _Lease,
        context: str,
        receipt: ConsumptionReceipt,
    ) -> bool:
        principal = lease.principal
        membership = lease.consumption_membership
        if membership is None or membership.entity_ids != receipt.entity_ids:
            return False

        def authorized() -> bool:
            return self._current_consumption_lease(lease, context)

        async with self.documents.lock:
            if not authorized():
                return False
            panel = self.documents.panels[principal.session.entry_id]
            if (
                await self.documents._home(panel) != receipt.dashboard
                or not authorized()
            ):
                return False
            if lease.consumption is not None:
                return lease.consumption == receipt
            if not await self.documents.async_confirm_consumption(
                receipt.dashboard, receipt.entity_ids, authorized
            ):
                return False
            if not authorized():
                return False
            lease.consumption = receipt
            return True

    @callback
    def async_stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._unsubscribe_user_removed()
        self._unsubscribe_user_updated()
        self._leases.clear()
        for connection, state in self._connections.items():
            state.closed = True
            connection.subscriptions.pop(self._subscription_key, None)
        self._connections.clear()


_DATA_NATIVE_ENTRIES = "entity_filter_native_entries"


@callback
def _enrollment_active(hass: HomeAssistant, entry_id: str) -> bool:
    runtime = async_get_filter_runtime(hass)
    return runtime is not None and runtime.enrollment_active(entry_id)


@callback
def native_filter_transport_selected(hass: HomeAssistant, entry_id: str) -> bool:
    """Return whether this current panel entry was selected in this process."""
    entry = hass.config_entries.async_get_entry(entry_id)
    return (
        entry is not None
        and entry.domain == DOMAIN
        and (
            entry_id in hass.data.get(DOMAIN, {}).get(_DATA_NATIVE_ENTRIES, frozenset())
            or _enrollment_active(hass, entry_id)
        )
    )
