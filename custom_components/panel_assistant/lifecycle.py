"""Installation-wide Core lifecycle and measured return times."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from statistics import median
from typing import Any

from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import (
    CALLBACK_TYPE,
    CoreState,
    Event,
    HassJob,
    HomeAssistant,
    callback,
)
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.storage import Store
from homeassistant.loader import IntegrationNotLoaded, async_get_loaded_integration
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .transport_sessions import async_get_sessions

DATA_LIFECYCLE = "lifecycle"
_REASONS = ("restart", "host_reboot", "core_update", "unknown")
_MAX_DURATION_MS = 3_600_000


def valid_restart_times(stated: object) -> dict[str, list[int]]:
    """Keep each reason's plausible stopping, starting and reloading time."""
    if not isinstance(stated, dict):
        return {}
    return {
        reason: times
        for reason in _REASONS
        if isinstance(times := stated.get(reason), list)
        and len(times) == 3
        and all(type(phase) is int and phase >= 0 for phase in times)
        and 0 < sum(times) <= _MAX_DURATION_MS
    }


def _async_subscribe_setup_waits(
    hass: HomeAssistant, listener: Callable[[dict[str, float]], None]
) -> CALLBACK_TYPE:
    """Hear how long each integration still starting has taken so far."""
    # Remove this fallback when the minimum Core version reaches 2027.1.
    try:
        from homeassistant.helpers.bootstrap_progress import (  # type: ignore[import-not-found]
            async_subscribe_bootstrap_progress,
        )
    except ImportError:
        from homeassistant.const import SIGNAL_BOOTSTRAP_INTEGRATIONS

        return async_dispatcher_connect(hass, SIGNAL_BOOTSTRAP_INTEGRATIONS, listener)
    unsubscribe: CALLBACK_TYPE = async_subscribe_bootstrap_progress(
        hass, lambda progress: listener(progress["active"])
    )
    return unsubscribe


class CoreLifecycle:
    """One bounded Store; shutdown never waits for a panel or network I/O."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.lifecycle")
        self.history: dict[str, list[dict[str, int | float]]] = {}
        self.pending: dict[str, Any] | None = None
        self.expected_entity_count: int | None = None
        self.reason = "unknown"
        self.phase = "ready" if hass.state is CoreState.running else "starting"
        self.started_at: float | None = None
        self._starting_integrations: list[str] = []
        self._unsubscribe = (
            _async_subscribe_setup_waits(hass, self._setup_progress)
            if self.phase == "starting"
            else None
        )

    @callback
    def _setup_progress(self, waits: dict[str, float]) -> None:
        """Core reports setup seconds per domain on each tick."""
        names = []
        for domain in sorted(waits, key=waits.__getitem__, reverse=True)[:3]:
            try:
                name = async_get_loaded_integration(self.hass, domain).name
            except IntegrationNotLoaded:
                name = domain.replace("_", " ").title()
            names.append(" ".join(name.split())[:48])
        if names != self._starting_integrations:
            self._starting_integrations = names
            self._broadcast()

    @callback
    def _stop_tracking(self) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
            self._starting_integrations = []

    async def async_load(self) -> None:
        """Restore only plausible measured samples and a recent shutdown stamp."""
        raw = await self.store.async_load()
        now = dt_util.utcnow().timestamp()
        if not isinstance(raw, dict):
            return
        count = raw.get("expected_entity_count")
        if type(count) is int and count > 0:
            self.expected_entity_count = count
        history = raw.get("history")
        if isinstance(history, dict):
            for reason in _REASONS:
                samples = history.get(reason)
                if not isinstance(samples, list):
                    continue
                self.history[reason] = [
                    item
                    for item in samples[-8:]
                    if isinstance(item, dict)
                    and type(item.get("duration_ms")) is int
                    and 0 < item["duration_ms"] <= _MAX_DURATION_MS
                ]
        pending = raw.get("pending")
        if (
            isinstance(pending, dict)
            and pending.get("reason") in _REASONS
            and type(pending.get("at")) in (int, float)
            and 0 <= now - pending["at"] <= _MAX_DURATION_MS / 1000
        ):
            self.pending = pending
            self.reason = pending["reason"]
            self.started_at = self.hass.loop.time() - (now - pending["at"])
        # A discarded stamp must not become a future measurement.
        self._save()

    @callback
    def _save(self) -> None:
        self.store.async_delay_save(
            lambda: {
                "history": self.history,
                "pending": self.pending,
                "expected_entity_count": self.expected_entity_count,
            },
            30,
        )

    @callback
    def entity_count(self) -> int | None:
        """Keep the last running count while Core's states are still filling."""
        if self.hass.state is CoreState.running:
            count = self.hass.states.async_entity_ids_count()
            if count > 0 and count != self.expected_entity_count:
                self.expected_entity_count = count
                self._save()
        return self.expected_entity_count

    @callback
    def snapshot(self) -> dict[str, Any]:
        """Project time at emission; receivers advance it on their own clock."""
        # Another reason's times are a better guess than none.
        reasons = (self.reason, *_REASONS)
        samples = next(filter(None, map(self.history.get, reasons)), None)
        snapshot: dict[str, Any] = {
            "phase": self.phase,
            "reason": self.reason,
            "elapsed_ms": (
                max(0, int((self.hass.loop.time() - self.started_at) * 1000))
                if self.started_at is not None
                else None
            ),
            "expected_ms": (
                int(median(sample["duration_ms"] for sample in samples))
                if samples
                else None
            ),
        }

        stated = async_get_sessions(self.hass).restart_times()
        for reason in reasons:
            if times := [panel[reason] for panel in stated if reason in panel]:
                # A median, so one slow panel does not move the estimate.
                snapshot["usual_phases_ms"] = [
                    int(median(phase)) for phase in zip(*times, strict=True)
                ]
                break
        if self.phase == "starting":
            snapshot["starting_integrations"] = self._starting_integrations
        return snapshot

    @callback
    def _broadcast(self) -> None:
        async_get_sessions(self.hass).broadcast_lifecycle(self.snapshot())

    @callback
    def _stop_reason(self) -> str:
        # Supervisor's existing coordinator owns refreshing this cache. Never
        # call Supervisor while shutdown is in progress.
        coordinator = self.hass.data.get("hassio_jobs_coordinator")
        if getattr(coordinator, "last_update_success", False) is not True:
            return "unknown"
        jobs = getattr(coordinator, "current_jobs", ())
        for name, reason in (
            ("home_assistant_core_update", "core_update"),
            ("home_assistant_core_restart", "restart"),
        ):
            if any(job.name == name and job.done is False for job in jobs):
                return reason
        return "unknown"

    async def async_shutdown(self) -> None:
        """Enqueue every notice, then give Core's writers one scheduler turn."""
        self._stop_tracking()
        self.reason = self._stop_reason()
        self.phase = "shutting_down"
        self.started_at = self.hass.loop.time()
        self.pending = {"reason": self.reason, "at": dt_util.utcnow().timestamp()}
        self._broadcast()
        self._save()
        # This is a scheduler yield, not a delivery, flush or acknowledgement wait.
        await asyncio.sleep(0)

    @callback
    def started(self, _event: Event[Any]) -> None:
        """Measure shutdown-to-STARTED once and announce actual Core readiness."""
        self._stop_tracking()
        now = dt_util.utcnow().timestamp()
        if self.pending is not None:
            duration = int((now - self.pending["at"]) * 1000)
            monotonic_ms = (
                (self.hass.loop.time() - self.started_at) * 1000
                if self.started_at is not None
                else -1
            )
            if (
                0 < duration <= _MAX_DURATION_MS
                and abs(duration - monotonic_ms) <= 5000
            ):
                samples = self.history.setdefault(self.reason, [])
                samples.append({"duration_ms": duration, "at": now})
                del samples[:-8]
        self.pending = None
        self.phase = "ready"
        self.entity_count()
        self._save()
        self._broadcast()


async def async_setup_lifecycle(hass: HomeAssistant) -> None:
    """Load before hello registration; the owner is independent of entries."""
    lifecycle = CoreLifecycle(hass)
    await lifecycle.async_load()
    hass.data[DOMAIN][DATA_LIFECYCLE] = lifecycle
    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, lifecycle.started)
    hass.async_add_shutdown_job(HassJob(lifecycle.async_shutdown))
