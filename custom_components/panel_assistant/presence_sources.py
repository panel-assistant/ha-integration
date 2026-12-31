"""Presence sources and light history, worked out once for every panel.

A panel used Home Assistant presence for Auto sleep by reading the three
registries and every state itself, then a week of recorder history for the
sensors in its Area, and did it again after almost any registry change; one
whose adaptive brightness follows a Home Assistant light sensor read a week of
that sensor's history at every start. Panel Assistant now does this once.

* A panel states its Auto sleep inputs in its hello as ``presence`` (a named
  Area override, or its chosen sources) and restates them mid-session with
  ``panel_assistant/presence``. Its exclusions stay on the panel.
* One result per Area, or per chosen source set, is shared by every panel
  with that key: each source's 7-day evidence (``presence_evidence.py``) and
  whether it is available now. Evidence is kept per entity, so Areas and
  source sets that share a sensor share its read.
* The accepted hello carries the result when it is already worked out;
  otherwise, and on every later change, it is sent as ``presence.update``.
  Each panel is sent only the entities its own account may read, and never
  its own device's sensors, which it already uses directly.
* A registry change re-projects every live key in memory after a short quiet
  period; the recorder is read only for a source with no fresh evidence.
  Evidence is refreshed daily. Recorder reads run on the recorder's executor.
* ``panel_assistant/ha_read`` answers on demand: the presence and light
  pickers, a light sensor's minute rows (kept an hour per sensor) and the
  presence history the Auto sleep activity chart replays. It also returns
  the current Home Assistant time and configured time zone.
* Room lights that count as presence are their own channel beside presence
  (``lights`` offer, ``lights.update``, ``panel_assistant/lights``): the same
  key rule picks the lights, worked out per panel from the registries and
  states alone. They never become presence sources and are never read from
  the recorder; the panel follows their on/off itself.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final

import voluptuous as vol
from homeassistant.auth.models import User
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    websocket_command,
)
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import (
    CALLBACK_TYPE,
    CoreState,
    Event,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import (
    EventStateChangedData,
    async_call_later,
    async_track_state_added_domain,
    async_track_state_change_event,
)
from homeassistant.helpers.json import json_bytes
from homeassistant.helpers.recorder import DATA_INSTANCE, get_instance
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from . import presence_evidence as pe
from .const import DOMAIN
from .device_areas import entity_area_id
from .presence_protocol import (
    HA_READ_SCHEMA,
    LIGHTS_SCHEMA,
    MANAGE_LIGHTS_UPDATE,
    MANAGE_PRESENCE_UPDATE,
    MAX_AREA_LIGHTS,
    MAX_PRESENCE_HISTORY_MS,
    PRESENCE_SCHEMA,
    lights_offer,
    presence_offer,
)
from .transport_protocol import (
    ERR_INVALID_VALUE,
    ERR_PANEL_UNAVAILABLE,
    ERR_SESSION_UNKNOWN,
    MAX_PANEL_FRAME_BYTES,
    OUTCOME_APPLIED,
)
from .transport_sessions import (
    CommandOutcome,
    PanelSession,
    async_get_sessions,
    async_manage,
    session_manages,
    signal_session_changed,
)

_LOGGER = logging.getLogger(__name__)

DATA_PRESENCE: Final = "presence_sources"
PRESENCE_CLASSES: Final = frozenset({"motion", "occupancy", "presence"})
# Integrations that derive presence from other sensors: supporting evidence,
# never a source of its own (the panel's ``supportingOnlyPlatforms``).
SUPPORTING_PLATFORMS: Final = frozenset(
    {
        "area_occupancy",
        "bayesian",
        "group",
        "magic_areas",
        "template",
        "threshold",
        "tod",
        "trend",
    }
)
# A registry burst is re-projected once it has been quiet this long: the
# panel's own ``REGISTRY_REFRESH_COALESCE_MS``.
REGISTRY_COOLDOWN: Final = 2.0
# Evidence is a week's behaviour; the panel rediscovered once a day
# (``REDISCOVERY_INTERVAL_MS``).
EVIDENCE_MAX_AGE: Final = timedelta(days=1)
# A failed read is retried after a minute, doubling to half an hour: the
# panel's ``REGISTRY_BACKOFF_BASE_MS`` and ``REGISTRY_BACKOFF_MAX_MS``.
RETRY_BASE: Final = 60.0
RETRY_MAX: Final = 1800.0
# A seed is a prior that live readings replace, so one an hour old misses at
# most the hour before a panel started.
LUX_TTL: Final = timedelta(hours=1)
# The panel's own bound on rows in one history read (``MAX_HISTORY_ROWS``).
MAX_HISTORY_ROWS: Final = 100_000
MAX_NAME_LENGTH: Final = 256
MAX_UNIT_LENGTH: Final = 32
FAILURE_TRANSPORT: Final = "history_transport"
FAILURE_LIMIT: Final = "history_limit"
_UNKNOWN_COMMAND: Final = "unknown_command"
_REGISTRY_ID = re.compile(r"^[a-z0-9_-]+\Z")
_SENSOR_ID = re.compile(r"^sensor\.[a-z0-9_]+\Z")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_LUX_UNITS: Final = frozenset({"lx", "lux"})

Key = tuple[str, ...]


class _HistoryLimitError(Exception):
    """More recorder rows than one read may carry."""


@dataclass(slots=True)
class _Result:
    """One key's result, shared by every panel with that key."""

    area: dict[str, str] | None
    mode: str
    # Each with the device it belongs to, under ``device``, for the per-panel
    # exclusion; that field is never sent.
    sources: list[dict[str, Any]]
    missing: tuple[str, ...] = ()
    failure: str | None = None


@dataclass(slots=True)
class _Stats:
    """Panel Assistant's own cost of this work, for its diagnostics."""

    evaluations: int = 0
    recorder_reads: int = 0
    rows: int = 0
    executor_seconds: float = 0.0
    lux_reads: int = 0
    history_reads: int = 0
    failures: int = 0
    last_read: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "evaluations": self.evaluations,
            "recorder_reads": self.recorder_reads,
            "rows": self.rows,
            "executor_seconds": round(self.executor_seconds, 3),
            "lux_reads": self.lux_reads,
            "history_reads": self.history_reads,
            "failures": self.failures,
            "last_read": dict(self.last_read),
        }


def _readable(user: User, entity_id: str) -> bool:
    """What ``subscribe_entities`` lets this account see."""
    permissions = user.permissions
    return permissions.access_all_entities(POLICY_READ) or permissions.check_entity(
        entity_id, POLICY_READ
    )


def _name(state: State) -> str:
    raw = state.attributes.get("friendly_name")
    name = (
        _CONTROL.sub("", raw.strip())[:MAX_NAME_LENGTH] if isinstance(raw, str) else ""
    )
    return name or state.entity_id


def _device_class(state: State) -> str:
    raw = state.attributes.get("device_class")
    return raw.strip().lower() if isinstance(raw, str) else ""


def _digest(body: dict[str, Any]) -> str:
    material = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(material.encode()).hexdigest()[:32]


def _recorder_ready(hass: HomeAssistant) -> bool:
    if DATA_INSTANCE not in hass.data:
        return False
    ready = get_instance(hass).async_db_ready
    return ready.done() and not ready.cancelled() and ready.result() is True


async def _async_recorder_ready(hass: HomeAssistant) -> bool:
    """Whether the recorder can be read, waiting while its database starts.

    A long migration at startup is waited out rather than reported to panels
    as a failed read.
    """
    if DATA_INSTANCE not in hass.data:
        return False
    ready = get_instance(hass).async_db_ready
    if not ready.done():
        await asyncio.shield(ready)
    return _recorder_ready(hass)


def _window(now: datetime) -> tuple[int, int]:
    """The 7 days ending at the current minute, in epoch milliseconds."""
    end = int(now.timestamp() * 1000) // pe.MINUTE_MS * pe.MINUTE_MS
    return end - pe.HISTORY_WINDOW_MS, end


def _changes(
    hass: HomeAssistant, entity_ids: list[str], start_ms: int, end_ms: int
) -> dict[str, list[tuple[int, str]]]:
    """Each entity's state changes in the window, as ``(at_ms, state)``.

    Runs in the recorder's executor. One query for every entity over the
    whole window, every change rather than only significant ones, and no
    attributes, which is what the panel asked the history API for.
    """
    from homeassistant.components.recorder import history

    raw = history.get_significant_states(
        hass,
        dt_util.utc_from_timestamp(start_ms / 1000),
        dt_util.utc_from_timestamp(end_ms / 1000),
        entity_ids,
        None,
        include_start_time_state=True,
        significant_changes_only=False,
        minimal_response=True,
        no_attributes=True,
        compressed_state_format=True,
    )
    out: dict[str, list[tuple[int, str]]] = {}
    total = 0
    for entity_id in entity_ids:
        rows = raw.get(entity_id) or []
        total += len(rows)
        if total > MAX_HISTORY_ROWS:
            raise _HistoryLimitError
        out[entity_id] = [
            (int(float(row.get("lc") or row["lu"]) * 1000), str(row["s"]))
            for row in rows
            if isinstance(row, dict)
        ]
    return out


class PresenceSources:
    """The installation's presence results and their delivery to panels."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Start with nothing worked out and no listeners."""
        self._hass = hass
        self._entries: set[str] = set()
        self._unsubscribe: list[CALLBACK_TYPE] = []
        self._evidence: dict[str, tuple[pe.Evidence, datetime]] = {}
        self._results: dict[Key, _Result] = {}
        self._running: dict[Key, asyncio.Task[None]] = {}
        self._again: set[Key] = set()
        self._timers: dict[Key, CALLBACK_TYPE] = {}
        # The sources whose availability a result states, followed so a
        # sensor that comes back (or goes) after a restart is worked out
        # again at once rather than at the next daily refresh.
        self._followed: frozenset[str] = frozenset()
        self._unfollow: CALLBACK_TYPE | None = None
        self._backoff: dict[Key, float] = {}
        self._lux: dict[str, tuple[datetime, dict[str, Any]]] = {}
        self._lux_running: dict[str, asyncio.Task[dict[str, Any]]] = {}
        self._debouncer: Debouncer[None] | None = None
        self.stats = _Stats()
        self.lights = LightSources(hass, self)

    # -- sessions ------------------------------------------------------------

    @callback
    def hello(
        self, session: PanelSession, offer: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        """Take a hello's offer; return what its reply carries, or None."""
        self._take(session, offer)
        if offer is None:
            return None
        reply: dict[str, Any] = {"version": 1}
        payload = self._payload(session)
        if payload is not None and payload["digest"] != session.presence_sent:
            reply.update(payload)
            session.presence_sent = payload["digest"]
        elif payload is not None:
            reply["digest"] = payload["digest"]
        return reply

    @callback
    def converge(self, session: PanelSession) -> None:
        """After a hello or a restated request: work out or send its result."""
        key = session.presence_key
        if session.presence_request is None:
            return
        if key is not None and key not in self._results:
            self._evaluate(key)
            return
        self._send(session)

    @callback
    def _take(self, session: PanelSession, offer: dict[str, Any] | None) -> None:
        session.presence_request = offer
        session.presence_key = self._key(session) if offer is not None else None
        session.presence_sent = offer["held"] if offer is not None else None

    def _key(self, session: PanelSession) -> Key | None:
        request = session.presence_request
        if request is None:
            return None
        if request["sources"]:
            return ("chosen", *request["sources"])
        area_id = self._area(session.entry_id, request["area"])
        return ("area", area_id) if area_id is not None else None

    def _area(self, entry_id: str, override: str | None) -> str | None:
        """The panel device's Area, or the one an app before 1.1.0-rc2 names.

        Later apps name none. The name goes when 1.0 apps are no longer served.
        """
        if override and override.casefold() != "null":
            wanted = override.casefold()
            for area in ar.async_get(self._hass).async_list_areas():
                if area.name.strip().casefold() == wanted:
                    return area.id
        device = self._device(entry_id)
        return device.area_id if device is not None and device.area_id else None

    def _device(self, entry_id: str) -> dr.DeviceEntry | None:
        return dr.async_get(self._hass).async_get_device_by_identifier(
            (DOMAIN, entry_id), entry_id
        )

    def _sessions(self) -> list[PanelSession]:
        sessions = async_get_sessions(self._hass)
        return [
            session
            for entry_id in self._entries
            if (session := sessions.get(entry_id)) is not None
            and session.presence_request is not None
        ]

    def _payload(self, session: PanelSession) -> dict[str, Any] | None:
        """This panel's view of its result, or None while it is worked out."""
        key = session.presence_key
        body: dict[str, Any]
        if key is None:
            body = {
                "area": None,
                "mode": "area",
                "sources": [],
                "missing": [],
                "failure": None,
            }
        else:
            result = self._results.get(key)
            if result is None:
                return None
            user = session.connection.user
            own = self._device(session.entry_id)
            own_id = own.id if own is not None and result.mode == "area" else None
            body = {
                "area": result.area,
                "mode": result.mode,
                "sources": [
                    {name: value for name, value in row.items() if name != "device"}
                    for row in result.sources
                    if (own_id is None or row["device"] != own_id)
                    and _readable(user, row["entity_id"])
                ],
                "missing": [m for m in result.missing if _readable(user, m)],
                "failure": result.failure,
            }
        body["digest"] = _digest(body)
        return body

    @callback
    def _send(self, session: PanelSession) -> None:
        if (
            not session_manages(session)
            or session.presence_in_flight
            or session.presence_update_disabled
        ):
            return
        payload = self._payload(session)
        if payload is None or payload["digest"] == session.presence_sent:
            return
        session.presence_in_flight = True
        self._hass.async_create_background_task(
            self._async_send(session),
            f"{DOMAIN} {MANAGE_PRESENCE_UPDATE} {session.entry_id}",
            eager_start=False,
        )

    async def _async_send(self, session: PanelSession) -> None:
        """Send what changed until the panel holds the current result."""
        request = session.presence_request
        try:
            while not session.presence_update_disabled:
                if async_get_sessions(self._hass).get(session.entry_id) is not session:
                    return
                payload = self._payload(session)
                if payload is None or payload["digest"] == session.presence_sent:
                    return
                previous = session.presence_sent
                session.presence_sent = payload["digest"]
                try:
                    await async_manage(
                        self._hass,
                        session,
                        MANAGE_PRESENCE_UPDATE,
                        args={"presence": payload},
                    )
                except HomeAssistantError as err:
                    if err.translation_key == _UNKNOWN_COMMAND:
                        session.presence_update_disabled = True
                    elif session.presence_sent == payload["digest"]:
                        # Sent again at the next change, never within this one.
                        session.presence_sent = previous
                    _LOGGER.debug(
                        "%s: the panel did not take %s: %s",
                        session.entry_id,
                        MANAGE_PRESENCE_UPDATE,
                        err,
                    )
                    if session.presence_request is request:
                        return
                    # Restated while this was sent: the refusal was of the old
                    # request's result, so the new one goes now.
                    request = session.presence_request
        finally:
            session.presence_in_flight = False

    @callback
    def restate(self, session: PanelSession, offer: dict[str, Any] | None) -> None:
        """A request restated mid-session replaces the one its hello made."""
        self._take(session, offer)
        self.converge(session)

    # -- working out ---------------------------------------------------------

    def _project(self, key: Key) -> tuple[_Result, list[str]]:
        """A key's sources from the registries and states, with no evidence.

        Returns the result to fill and the sources that need evidence.
        """
        hass = self._hass
        entities = er.async_get(hass)
        devices = dr.async_get(hass)
        areas = ar.async_get(hass)

        def area_of(entry: er.RegistryEntry | None) -> str | None:
            return entity_area_id(hass, entry)

        def area_name(area_id: str | None) -> str:
            area = areas.async_get_area(area_id) if area_id else None
            return area.name if area is not None else area_id or ""

        def row(state: State, entry: er.RegistryEntry | None) -> dict[str, Any]:
            return {
                "entity_id": state.entity_id,
                "name": _name(state),
                "area_name": area_name(area_of(entry)),
                "device_class": _device_class(state),
                "platform": entry.platform.lower() if entry is not None else "",
                "available": state.state in (pe.ON, pe.OFF),
                "device": entry.device_id if entry is not None else None,
            }

        sources: list[dict[str, Any]] = []
        if key[0] == "chosen":
            missing: list[str] = []
            for entity_id in key[1:]:
                state = hass.states.get(entity_id)
                if state is None or _device_class(state) not in PRESENCE_CLASSES:
                    missing.append(entity_id)
                    continue
                sources.append(row(state, entities.async_get(entity_id)))
            result = _Result(None, "chosen", sources, tuple(missing))
            return result, [source["entity_id"] for source in sources]
        area_id = key[1]
        for state in hass.states.async_all("binary_sensor"):
            if _device_class(state) not in PRESENCE_CLASSES:
                continue
            entry = entities.async_get(state.entity_id)
            if entry is None or area_of(entry) != area_id:
                continue
            platform = entry.platform.lower()
            if (
                not entry.device_id
                or devices.async_get(entry.device_id) is None
                or not _REGISTRY_ID.fullmatch(platform)
                or platform in SUPPORTING_PLATFORMS
            ):
                continue
            sources.append(row(state, entry))
        sources.sort(
            key=lambda source: (source["name"].casefold(), source["entity_id"])
        )
        area = areas.async_get_area(area_id)
        result = _Result(
            {"id": area_id, "name": area.name if area is not None else area_id},
            "area",
            sources,
        )
        return result, [source["entity_id"] for source in sources]

    @callback
    def _evaluate(self, key: Key) -> None:
        """Work out one key, once at a time; a request while running reruns it."""
        if self._hass.state is not CoreState.running:
            return  # Started re-projects every live key, with every state set.
        if key in self._running:
            self._again.add(key)
            return
        # Not eager: an evaluation with nothing to read finishes without
        # suspending, and must find itself registered when it does.
        self._running[key] = self._hass.async_create_background_task(
            self._async_evaluate(key), f"{DOMAIN} presence {key[0]}", eager_start=False
        )

    async def _async_evaluate(self, key: Key) -> None:
        try:
            while True:
                self._again.discard(key)
                await self._async_evaluate_once(key)
                if key not in self._again:
                    return
        finally:
            if self._running.get(key) is asyncio.current_task():
                del self._running[key]

    async def _async_evaluate_once(self, key: Key) -> None:
        if not any(session.presence_key == key for session in self._sessions()):
            self._drop(key)
            return
        self.stats.evaluations += 1
        result, ids = self._project(key)
        now = dt_util.utcnow()
        stale = [
            entity_id
            for entity_id in ids
            if (held := self._evidence.get(entity_id)) is None
            or now - held[1] >= EVIDENCE_MAX_AGE
        ]
        if stale:
            result.failure = await self._async_read_evidence(stale, now)
            if not self._entries:
                return  # Unloaded during the read.
        if result.failure is None:
            for source in result.sources:
                evidence = self._evidence[source["entity_id"]][0]
                source["behaviour"] = evidence.behaviour
                source["suggested_lease_ms"] = evidence.suggested_lease_ms
            # Due when the oldest evidence this key uses turns a day old,
            # which may be sooner for a key reusing another key's read. Set
            # from the evidence, not from now, so registry changes, however
            # frequent, never push the refresh back.
            due = (
                min(
                    (self._evidence[entity_id][1] for entity_id in ids),
                    default=now,
                )
                + EVIDENCE_MAX_AGE
            )
            self._backoff.pop(key, None)
            self._schedule(key, max((due - now).total_seconds(), 0.0))
            self._results[key] = result
        else:
            delay = self._backoff.get(key, RETRY_BASE / 2) * 2
            self._backoff[key] = min(delay, RETRY_MAX)
            self._schedule(key, self._backoff[key])
            previous = self._results.get(key)
            if previous is not None and previous.failure is None:
                # A panel keeps its last good result until the retry reads.
                return
            result.sources = []
            self._results[key] = result
        self._follow()
        for session in self._sessions():
            if session.presence_key == key:
                self._send(session)

    @callback
    def _follow(self) -> None:
        """Follow the state of every source and missing choice a result names."""
        ids = frozenset(
            entity_id
            for result in self._results.values()
            for entity_id in (
                *(source["entity_id"] for source in result.sources),
                *result.missing,
            )
        )
        if ids == self._followed:
            return
        if self._unfollow is not None:
            self._unfollow()
            self._unfollow = None
        self._followed = ids
        if ids:
            self._unfollow = async_track_state_change_event(
                self._hass, sorted(ids), self._availability_changed
            )

    @callback
    def _availability_changed(self, event: Event[EventStateChangedData]) -> None:
        def available(state: State | None) -> bool:
            return state is not None and state.state in (pe.ON, pe.OFF)

        old, new = event.data["old_state"], event.data["new_state"]
        if available(old) != available(new) and self._debouncer is not None:
            self._debouncer.async_schedule_call()

    async def _async_read_evidence(
        self, entity_ids: list[str], now: datetime
    ) -> str | None:
        """Read and keep the evidence of ``entity_ids``; a failure code or None."""
        if not await _async_recorder_ready(self._hass):
            self.stats.failures += 1
            return FAILURE_TRANSPORT
        start, end = _window(now)

        def job() -> tuple[dict[str, pe.Evidence], int, float]:
            began = time.monotonic()
            changes = _changes(self._hass, entity_ids, start, end)
            found = {
                entity_id: pe.evidence(pe.transitions(rows, start))
                for entity_id, rows in changes.items()
            }
            rows = sum(len(rows) for rows in changes.values())
            return found, rows, time.monotonic() - began

        try:
            found, rows, seconds = await get_instance(
                self._hass
            ).async_add_executor_job(job)
        except _HistoryLimitError:
            self.stats.failures += 1
            return FAILURE_LIMIT
        except Exception:
            _LOGGER.debug("Reading presence history failed", exc_info=True)
            self.stats.failures += 1
            return FAILURE_TRANSPORT
        self._account(len(entity_ids), rows, seconds)
        for entity_id, evidence in found.items():
            self._evidence[entity_id] = (evidence, now)
        return None

    def _account(self, entities: int, rows: int, seconds: float) -> None:
        self.stats.recorder_reads += 1
        self.stats.rows += rows
        self.stats.executor_seconds += seconds
        self.stats.last_read = {
            "at": dt_util.utcnow().isoformat(),
            "entities": entities,
            "rows": rows,
            "seconds": round(seconds, 3),
        }

    @callback
    def _schedule(self, key: Key, delay: float) -> None:
        if (cancel := self._timers.pop(key, None)) is not None:
            cancel()

        @callback
        def fire(_now: datetime) -> None:
            self._timers.pop(key, None)
            self._evaluate(key)

        self._timers[key] = async_call_later(self._hass, delay, fire)

    @callback
    def _drop(self, key: Key) -> None:
        self._results.pop(key, None)
        self._backoff.pop(key, None)
        if (cancel := self._timers.pop(key, None)) is not None:
            cancel()
        self._follow()

    @callback
    def reproject(self) -> None:
        """Re-resolve each panel's key and re-work every live key in memory."""
        self.lights.reproject()
        live: set[Key] = set()
        for session in self._sessions():
            key = self._key(session)
            if key != session.presence_key:
                session.presence_key = key
                if key is None:
                    self._send(session)
            if key is not None:
                live.add(key)
        for key in tuple(self._results):
            if key not in live:
                self._drop(key)
        for key in live:
            self._evaluate(key)

    # -- on demand -----------------------------------------------------------

    @callback
    def presence_sources(self, user: User) -> list[dict[str, Any]]:
        """Every presence sensor the account may read, for the picker."""
        entities = er.async_get(self._hass)
        areas = ar.async_get(self._hass)
        rows: list[dict[str, Any]] = []
        for state in self._hass.states.async_all("binary_sensor"):
            if _device_class(state) not in PRESENCE_CLASSES or not _readable(
                user, state.entity_id
            ):
                continue
            entry = entities.async_get(state.entity_id)
            area_id = entity_area_id(self._hass, entry)
            area = areas.async_get_area(area_id) if area_id else None
            rows.append(
                {
                    "entity_id": state.entity_id,
                    "name": _name(state),
                    "area_name": area.name if area is not None else area_id or "",
                    "device_class": _device_class(state),
                    "platform": entry.platform.lower() if entry is not None else "",
                }
            )
        rows.sort(
            key=lambda row: (
                not row["area_name"],
                row["area_name"].casefold(),
                row["name"].casefold(),
                row["entity_id"],
            )
        )
        return rows

    @callback
    def lux_sources(self, user: User) -> list[dict[str, Any]]:
        """Every light sensor the account may read, with its current value."""
        rows: list[dict[str, Any]] = []
        for state in self._hass.states.async_all("sensor"):
            if not _SENSOR_ID.fullmatch(state.entity_id) or not _readable(
                user, state.entity_id
            ):
                continue
            raw_unit = state.attributes.get("unit_of_measurement")
            unit = raw_unit.strip() if isinstance(raw_unit, str) else ""
            if _device_class(state) != "illuminance" and unit.lower() not in _LUX_UNITS:
                continue
            lux = pe.lux_value(state.state)
            rows.append(
                {
                    "entity_id": state.entity_id,
                    "name": _name(state),
                    "unit": (unit or "lx")[:MAX_UNIT_LENGTH],
                    "lux": lux,
                    "available": lux is not None,
                    "last_updated": int(state.last_updated_timestamp * 1000),
                }
            )
        rows.sort(key=lambda row: (str(row["name"]).casefold(), row["entity_id"]))
        return rows

    async def async_lux_history(self, entity_id: str) -> dict[str, Any]:
        """A light sensor's 7-day minute rows, read once an hour per sensor."""
        now = dt_util.utcnow()
        held = self._lux.get(entity_id)
        if held is not None and now - held[0] < LUX_TTL:
            return held[1]
        task = self._lux_running.get(entity_id)
        if task is None:
            task = self._lux_running[entity_id] = self._hass.async_create_task(
                self._async_read_lux(entity_id, now), eager_start=False
            )
            task.add_done_callback(lambda _: self._lux_running.pop(entity_id, None))
        return await asyncio.shield(task)

    async def _async_read_lux(self, entity_id: str, now: datetime) -> dict[str, Any]:
        if not await _async_recorder_ready(self._hass):
            raise HomeAssistantError("history_unavailable")
        start, end = _window(now)

        def job() -> tuple[list[list[float | int]], int, float]:
            began = time.monotonic()
            rows = _changes(self._hass, [entity_id], start, end)[entity_id]
            minutes = pe.lux_minutes(rows, start, end)
            return minutes, len(rows), time.monotonic() - began

        try:
            minutes, rows, seconds = await get_instance(
                self._hass
            ).async_add_executor_job(job)
        except _HistoryLimitError:
            raise
        except Exception as err:
            raise HomeAssistantError("history_unavailable") from err
        self._account(1, rows, seconds)
        self.stats.lux_reads += 1
        payload = {
            "entity_id": entity_id,
            "start": start,
            "end": end,
            "minutes": minutes,
        }
        self._lux[entity_id] = (now, payload)
        for stale in [eid for eid, (at, _) in self._lux.items() if now - at >= LUX_TTL]:
            del self._lux[stale]
        return payload

    async def async_presence_history(
        self, entity_ids: list[str], start: int, end: int
    ) -> dict[str, Any]:
        """The state changes the activity chart replays, read on demand."""
        if not entity_ids:
            return {"start": start, "end": end, "transitions": {}}
        if not await _async_recorder_ready(self._hass):
            raise HomeAssistantError("history_unavailable")

        def job() -> tuple[dict[str, Any], int, float]:
            began = time.monotonic()
            changes = _changes(self._hass, entity_ids, start, end)
            rows = sum(len(rows) for rows in changes.values())
            out = {
                "start": start,
                "end": end,
                "transitions": {
                    entity_id: pe.transitions(rows, start)
                    for entity_id, rows in changes.items()
                },
            }
            # 1 KiB is ample for the message around the result.
            if len(json_bytes(out)) > MAX_PANEL_FRAME_BYTES - 1024:
                raise _HistoryLimitError
            return out, rows, time.monotonic() - began

        try:
            found, rows, seconds = await get_instance(
                self._hass
            ).async_add_executor_job(job)
        except _HistoryLimitError:
            raise
        except Exception as err:
            raise HomeAssistantError("history_unavailable") from err
        self._account(len(entity_ids), rows, seconds)
        self.stats.history_reads += 1
        return found

    # -- lifetime ------------------------------------------------------------

    def diagnostics(self) -> dict[str, Any]:
        """What this work cost Panel Assistant since Core started."""
        return {
            "keys": len(self._results),
            "evidence": len(self._evidence),
            "lux_cached": len(self._lux),
            **self.stats.as_dict(),
        }

    @callback
    def attach(self, entry_id: str) -> Callable[[], None]:
        """Serve one entry; the first starts the listeners, the last stops all."""
        if not self._entries:
            hass = self._hass
            self._debouncer = Debouncer(
                hass,
                _LOGGER,
                cooldown=REGISTRY_COOLDOWN,
                immediate=False,
                function=self.reproject,
                background=True,
            )

            @callback
            def registry_changed(_event: Event[Any]) -> None:
                if self._debouncer is not None:
                    self._debouncer.async_schedule_call()

            @callback
            def sensor_added(event: Event[EventStateChangedData]) -> None:
                # On older Cores (2026.9 and before) an enabled sensor's first
                # state comes when its integration reloads, long after the
                # registry's quiet period.
                state = event.data["new_state"]
                if state is not None and _device_class(state) in PRESENCE_CLASSES:
                    self.schedule_reproject()

            bus = hass.bus
            self._unsubscribe = [
                bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, registry_changed),
                bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, registry_changed),
                bus.async_listen(ar.EVENT_AREA_REGISTRY_UPDATED, registry_changed),
                async_track_state_added_domain(hass, "binary_sensor", sensor_added),
            ]

            @callback
            def started(_hass: HomeAssistant) -> None:
                self.reproject()

            self._unsubscribe.append(async_at_started(hass, started))
        self._entries.add(entry_id)
        unwatch = async_dispatcher_connect(
            self._hass, signal_session_changed(entry_id), self.lights.sessions_changed
        )

        @callback
        def detach() -> None:
            unwatch()
            self._entries.discard(entry_id)
            if self._entries:
                # Its session no longer counts: stop following lights if it
                # was the last to ask.
                self.lights.sessions_changed()
                return
            for unsubscribe in self._unsubscribe:
                unsubscribe()
            self._unsubscribe = []
            if self._debouncer is not None:
                self._debouncer.async_shutdown()
                self._debouncer = None
            for task in self._running.values():
                task.cancel()
            self._running.clear()
            self._again.clear()
            for key in tuple(self._timers):
                self._drop(key)
            self._results.clear()
            self._evidence.clear()
            self._lux.clear()
            self._follow()
            self.lights.detach()

        return detach

    @callback
    def schedule_reproject(self) -> None:
        """Re-work everything after the registries' quiet period."""
        if self._debouncer is not None:
            self._debouncer.async_schedule_call()


def _area_name(areas: ar.AreaRegistry, area_id: str | None) -> str:
    area = areas.async_get_area(area_id) if area_id else None
    return area.name if area is not None else area_id or ""


def _light_available(state: State | None) -> bool:
    return state is not None and state.state in (pe.ON, pe.OFF)


@callback
def _light_membership_changed(data: EventStateChangedData) -> bool:
    """A light appeared, went away, or became available or unavailable."""
    if not data["entity_id"].startswith("light."):
        return False
    old, new = data["old_state"], data["new_state"]
    return old is None or new is None or _light_available(old) != _light_available(new)


def light_body(
    area: dict[str, str] | None,
    mode: str,
    lights: list[dict[str, Any]],
    missing: list[str],
    failure: str | None = None,
) -> dict[str, Any]:
    """One panel's lights result as sent, with its digest."""
    body: dict[str, Any] = {
        "area": area,
        "mode": mode,
        "lights": lights,
        "missing": missing,
        "failure": failure,
    }
    body["digest"] = _digest(body)
    return body


def _same_send(
    sent: tuple[dict[str, Any] | None, str] | None,
    request: dict[str, Any] | None,
    digest: str,
) -> bool:
    """Whether ``sent`` was this digest, sent for this very request."""
    return sent is not None and sent[0] is request and sent[1] == digest


class LightSources:
    """The room lights that count as presence on each panel that asks.

    Worked out per panel from the registries and states, which reads nothing
    slow, so there is no shared result to keep: the hello carries it at once
    and every registry change or availability flip re-sends what changed.
    """

    def __init__(self, hass: HomeAssistant, owner: PresenceSources) -> None:
        """Serve under ``owner``, whose entries and quiet period are shared."""
        self._hass = hass
        self._owner = owner
        self._unfollow: CALLBACK_TYPE | None = None

    @callback
    def hello(
        self, session: PanelSession, offer: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        """Take a hello's offer; return what its reply carries, or None."""
        self._take(session, offer)
        if offer is None:
            return None
        reply: dict[str, Any] = {"version": 1}
        payload = self._payload(session)
        if payload is not None and payload["digest"] != session.lights_sent:
            reply.update(payload)
            session.lights_sent = payload["digest"]
        elif payload is not None:
            reply["digest"] = payload["digest"]
        return reply

    @callback
    def converge(self, session: PanelSession) -> None:
        """After a hello or a restated request: follow and send its result."""
        self._follow()
        if session.lights_request is not None:
            self._send(session)

    @callback
    def restate(self, session: PanelSession, offer: dict[str, Any] | None) -> None:
        """A request restated mid-session replaces the one its hello made.

        Its ``held`` is what the panel held when it sent the restatement; an
        applied answer that crossed it on the way is newer. Only a ``held``
        that agrees with what this session recorded is believed; otherwise
        what the panel holds is unknown and the current result is sent.
        """
        recorded = session.lights_sent
        self._take(session, offer)
        if session.lights_sent != recorded:
            session.lights_sent = None
        self.converge(session)

    @callback
    def sessions_changed(self) -> None:
        """A session began or ended: stop following when none asks."""
        self._follow()

    @callback
    def reproject(self) -> None:
        """Send every panel whatever a registry or availability change moved."""
        for session in self._sessions():
            self._send(session)
        self._follow()

    @callback
    def detach(self) -> None:
        """Stop following lights."""
        if self._unfollow is not None:
            self._unfollow()
            self._unfollow = None

    @callback
    def _take(self, session: PanelSession, offer: dict[str, Any] | None) -> None:
        session.lights_request = offer
        session.lights_sent = offer["held"] if offer is not None else None

    def _sessions(self) -> list[PanelSession]:
        sessions = async_get_sessions(self._hass)
        return [
            session
            for entry_id in self._owner._entries
            if (session := sessions.get(entry_id)) is not None
            and session.lights_request is not None
        ]

    def _counted(self) -> list[tuple[State, er.RegistryEntry | None]]:
        """Every light that may count: never a panel's own, an indicator, or
        a hidden or disabled entity."""
        hass = self._hass
        entities = er.async_get(hass)
        panels = self._panels()
        out: list[tuple[State, er.RegistryEntry | None]] = []
        for state in hass.states.async_all("light"):
            entry = entities.async_get(state.entity_id)
            if entry is not None:
                if entry.entity_category is not None or entry.hidden or entry.disabled:
                    continue
                # Each panel's screen is a light: two panels in one room
                # would otherwise hold each other awake.
                if self._is_panel_light(entry, panels):
                    continue
            out.append((state, entry))
        return out

    def _panels(self) -> set[str]:
        """Every Panel Assistant config entry, loaded or not."""
        return {
            entry.entry_id for entry in self._hass.config_entries.async_entries(DOMAIN)
        }

    def _is_panel_light(self, entry: er.RegistryEntry | None, panels: set[str]) -> bool:
        """Whether a light belongs to a panel's device (its screen)."""
        if entry is None or not entry.device_id:
            return False
        device = dr.async_get(self._hass).async_get(entry.device_id)
        return device is not None and device.config_entry_id in panels

    def _resolve(
        self, session: PanelSession
    ) -> tuple[dict[str, str] | None, str, list[dict[str, Any]], list[str]] | None:
        """The panel's lights by the presence key rule, or None before start."""
        request = session.lights_request
        hass = self._hass
        if request is None or hass.state is not CoreState.running:
            return None
        areas = ar.async_get(hass)

        def row(state: State, entry: er.RegistryEntry | None) -> dict[str, Any]:
            return {
                "entity_id": state.entity_id,
                "name": _name(state),
                "area_name": _area_name(areas, entity_area_id(hass, entry)),
                "available": _light_available(state),
            }

        if request["sources"]:
            entities = er.async_get(hass)
            panels = self._panels()
            rows: list[dict[str, Any]] = []
            missing: list[str] = []
            for entity_id in request["sources"]:
                state = hass.states.get(entity_id)
                # A panel's own screen never counts, even when chosen: it
                # would hold itself, or another panel, awake.
                if state is None or self._is_panel_light(
                    entities.async_get(entity_id), panels
                ):
                    missing.append(entity_id)
                else:
                    rows.append(row(state, entities.async_get(entity_id)))
            return None, "chosen", rows, missing
        area_id = self._owner._area(session.entry_id, request["area"])
        if area_id is None:
            return None, "area", [], []
        rows = [
            row(state, entry)
            for state, entry in self._counted()
            if entity_area_id(hass, entry) == area_id
        ]
        rows.sort(key=lambda light: (light["name"].casefold(), light["entity_id"]))
        area = areas.async_get_area(area_id)
        named = {"id": area_id, "name": area.name if area is not None else area_id}
        return named, "area", rows, []

    def _payload(self, session: PanelSession) -> dict[str, Any] | None:
        """This panel's lights result, filtered to what its account may read."""
        resolved = self._resolve(session)
        if resolved is None:
            return None
        area, mode, rows, missing = resolved
        user = session.connection.user
        return light_body(
            area,
            mode,
            [light for light in rows if _readable(user, light["entity_id"])][
                :MAX_AREA_LIGHTS
            ],
            [entity_id for entity_id in missing if _readable(user, entity_id)],
        )

    @callback
    def _follow(self) -> None:
        """Follow light states while any panel asks for lights.

        Every light, not only those in a result: Area membership is worked
        out from the states, so a light whose first state comes after the
        registry's quiet period, or one that goes away, changes a result.
        """
        if not self._sessions():
            self.detach()
            return
        if self._unfollow is None:
            self._unfollow = self._hass.bus.async_listen(
                EVENT_STATE_CHANGED,
                self._membership_changed,
                event_filter=_light_membership_changed,
            )

    @callback
    def _membership_changed(self, _event: Event[EventStateChangedData]) -> None:
        self._owner.schedule_reproject()

    @callback
    def _send(self, session: PanelSession) -> None:
        if (
            not session_manages(session)
            or session.lights_in_flight
            or session.lights_update_disabled
        ):
            return
        payload = self._payload(session)
        if payload is None or payload["digest"] == session.lights_sent:
            return
        session.lights_in_flight = True
        self._hass.async_create_background_task(
            self._async_send(session),
            f"{DOMAIN} {MANAGE_LIGHTS_UPDATE} {session.entry_id}",
            eager_start=False,
        )

    async def _async_send(self, session: PanelSession) -> None:
        """Send what changed until the panel holds the current result.

        ``lights_sent`` is what the panel holds: set only once it takes a
        send, so a restatement's ``held`` during a send never hides the
        correction, and a refused send leaves it as it was. A refused result
        is not sent again until the result changes. A send with no answer
        may still be taken late, so what the panel holds is then unknown and
        the current result is sent again, once. A refusal or a missing answer
        belongs to the request its send was made for, as an applied answer
        does: a restated request is sent its result even when it is the same.
        """
        refused: tuple[dict[str, Any] | None, str] | None = None
        unanswered: tuple[dict[str, Any] | None, str] | None = None
        try:
            while not session.lights_update_disabled:
                if async_get_sessions(self._hass).get(session.entry_id) is not session:
                    return
                payload = self._payload(session)
                if payload is None:
                    return
                request = session.lights_request
                if payload["digest"] == session.lights_sent or _same_send(
                    refused, request, payload["digest"]
                ):
                    return
                try:
                    await async_manage(
                        self._hass,
                        session,
                        MANAGE_LIGHTS_UPDATE,
                        args={"lights": payload},
                        on_outcome=self._taken(session, request, payload["digest"]),
                    )
                except HomeAssistantError as err:
                    if err.translation_key == _UNKNOWN_COMMAND:
                        session.lights_update_disabled = True
                    elif err.translation_key == ERR_PANEL_UNAVAILABLE and not (
                        _same_send(unanswered, request, payload["digest"])
                    ):
                        session.lights_sent = None
                        unanswered = (request, payload["digest"])
                        continue
                    refused = (request, payload["digest"])
                    _LOGGER.debug(
                        "%s: the panel did not take %s: %s",
                        session.entry_id,
                        MANAGE_LIGHTS_UPDATE,
                        err,
                    )
                else:
                    # What the panel holds is recorded by the outcome callback,
                    # in reply order; a later stale reply must not be
                    # overwritten here.
                    refused = None
        finally:
            session.lights_in_flight = False

    def _taken(
        self, session: PanelSession, request: dict[str, Any] | None, digest: str
    ) -> Callable[[CommandOutcome], None]:
        """Record what the panel applied, whenever its answer comes.

        A late answer can restore an older list after a newer one was taken
        (the panel applies pushes independently), so it is what the panel
        holds, and the current result goes again if it differs. The panel
        keeps a result under the request it was sent for: an answer to a send
        made for a request since restated says nothing about what the current
        one holds, even when both resolve to the same result, so it is not
        recorded and the current result is sent.
        """

        @callback
        def taken(outcome: CommandOutcome) -> None:
            if outcome.outcome != OUTCOME_APPLIED:
                return
            if session.lights_request is request:
                session.lights_sent = digest
            self._send(session)

        return taken

    @callback
    def light_sources(self, user: User) -> list[dict[str, Any]]:
        """Every light the account may read that could count, for the picker."""
        areas = ar.async_get(self._hass)
        rows = [
            {
                "entity_id": state.entity_id,
                "name": _name(state),
                "area_name": _area_name(areas, entity_area_id(self._hass, entry)),
            }
            for state, entry in self._counted()
            if _readable(user, state.entity_id)
        ]
        rows.sort(
            key=lambda row: (
                not row["area_name"],
                row["area_name"].casefold(),
                row["name"].casefold(),
                row["entity_id"],
            )
        )
        return rows


@callback
def async_get_presence_sources(hass: HomeAssistant) -> PresenceSources:
    """Return the installation's presence work, creating it on first use."""
    domain_data: dict[str, Any] = hass.data.setdefault(DOMAIN, {})
    sources: PresenceSources | None = domain_data.get(DATA_PRESENCE)
    if sources is None:
        sources = domain_data[DATA_PRESENCE] = PresenceSources(hass)
    return sources


@callback
@websocket_command(vol.All(PRESENCE_SCHEMA))
def ws_presence(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """A panel restates its Auto sleep inputs on its own session."""
    session = async_get_sessions(hass).for_request(msg["session"], connection)
    if session is None:
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return
    offer = None
    if msg["presence"] is not None:
        offer = presence_offer(msg["presence"])
        if offer is None:
            connection.send_error(msg["id"], ERR_INVALID_VALUE, "Unknown presence.")
            return
    connection.send_result(msg["id"])
    async_get_presence_sources(hass).restate(session, offer)


@callback
@websocket_command(vol.All(LIGHTS_SCHEMA))
def ws_lights(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """A panel restates which room lights count as presence on its session."""
    session = async_get_sessions(hass).for_request(msg["session"], connection)
    if session is None:
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return
    offer = None
    if msg["lights"] is not None:
        offer = lights_offer(msg["lights"])
        if offer is None:
            connection.send_error(msg["id"], ERR_INVALID_VALUE, "Unknown lights.")
            return
    connection.send_result(msg["id"])
    async_get_presence_sources(hass).lights.restate(session, offer)


def _valid_entity(value: Any, pattern: re.Pattern[str]) -> str:
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise vol.Invalid("invalid entity id")
    return value


@websocket_command(vol.All(HA_READ_SCHEMA))
@async_response
async def ws_ha_read(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Answer a panel's on-demand read, filtered to what its account may read."""
    session = async_get_sessions(hass).for_request(msg["session"], connection)
    if session is None:
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return
    kind = msg["kind"]
    if kind == "time":
        connection.send_result(
            msg["id"],
            {
                "epoch_ms": int(dt_util.utcnow().timestamp() * 1000),
                "time_zone": hass.config.time_zone,
            },
        )
        return
    sources = async_get_presence_sources(hass)
    user = connection.user
    try:
        if kind == "presence_sources":
            connection.send_result(
                msg["id"], {"sources": sources.presence_sources(user)}
            )
            return
        if kind == "light_sources":
            connection.send_result(
                msg["id"], {"sources": sources.lights.light_sources(user)}
            )
            return
        if kind == "lux_sources":
            connection.send_result(msg["id"], {"sources": sources.lux_sources(user)})
            return
        if kind == "lux_history":
            entity_id = _valid_entity(msg.get("entity_id"), _SENSOR_ID)
            if not _readable(user, entity_id):
                raise vol.Invalid("not readable")
            connection.send_result(
                msg["id"], await sources.async_lux_history(entity_id)
            )
            return
        start, end = msg.get("start"), msg.get("end")
        now_ms = int(dt_util.utcnow().timestamp() * 1000)
        if (
            start is None
            or end is None
            or not start < end
            or end - start > MAX_PRESENCE_HISTORY_MS
        ):
            raise vol.Invalid("invalid window")
        # A panel clock ahead of Home Assistant's asks for a future it cannot
        # have; read up to now rather than refuse.
        end = min(end, now_ms)
        if start >= end:
            raise vol.Invalid("invalid window")
        ids = sorted({eid for eid in msg.get("entity_ids", []) if _readable(user, eid)})
        connection.send_result(
            msg["id"], await sources.async_presence_history(ids, start, end)
        )
    except vol.Invalid as err:
        connection.send_error(msg["id"], ERR_INVALID_VALUE, str(err))
    except _HistoryLimitError:
        connection.send_error(msg["id"], FAILURE_LIMIT, "History is too large.")
    except HomeAssistantError:
        connection.send_error(msg["id"], FAILURE_TRANSPORT, "History is unavailable.")


@callback
def async_setup_presence_commands(hass: HomeAssistant) -> None:
    """Register the panel's presence commands once for the domain."""
    websocket_api.async_register_command(hass, ws_presence)
    websocket_api.async_register_command(hass, ws_lights)
    websocket_api.async_register_command(hass, ws_ha_read)
