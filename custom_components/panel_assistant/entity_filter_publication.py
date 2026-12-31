"""Dormant per-panel publication timing around confirmed reconciliation.

Setup does not construct this owner. A future admitted caller supplies hello,
report and scope wakes. Confirmed document changes can use ``start``. Native
storage/pending acceptance does not establish renderer hydration.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from time import monotonic

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN
from .entity_filter_delivery import FilterApplyOutcome, FilterDeliveryResult
from .entity_filter_handover import (
    PanelHandoverPreparation,
    async_prepare_panel_handover,
    async_prepare_server_reconciliation,
)
from .entity_filter_reconciliation import PanelFilterReconciler
from .entity_filter_store import DATA_DOCUMENTS
from .repairs_entity_filter import EntityFilterConvergenceRepair
from .transport_sessions import DATA_TRANSPORT, PanelSession

ADDITIONS_DEBOUNCE = 20.0
ADDITIONS_WINDOW = 600.0
ADDITIONS_LIMIT = 2


class PanelFilterPublisher:
    """Coalesce current intent while retaining session and per-panel budgets."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        *,
        prepare: Callable[[], Awaitable[PanelHandoverPreparation]] | None = None,
        additions: list[float] | None = None,
        entry: ConfigEntry | None = None,
        current: Callable[[], bool] | None = None,
    ) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._reconciler = PanelFilterReconciler(
            hass,
            entry_id,
            on_apply_outcome=self._observe_apply,
            on_answer=self._resume_if_settled,
        )
        self._prepare = prepare
        self._closed = False
        self._paused = False
        self._paused_on: PanelSession | None = None
        self._resume_on: PanelSession | None = None
        self._dirty = False
        self._task: asyncio.Task[FilterDeliveryResult] | None = None
        self._release_task: asyncio.Task[FilterDeliveryResult] | None = None
        self._timer: asyncio.TimerHandle | None = None
        self._unsubscribe: Callable[[], None] | None = None
        self._preparation: PanelHandoverPreparation | None = None
        self._handover_pending = False
        self._scope: tuple[str, ...] | None = None
        self._scope_changed = False
        self._wanted: str | None = None
        self._changed_at = 0.0
        self._additions = [] if additions is None else additions
        # Only current applied/pending and latest desired hashes are retained.
        self._known_ids: dict[str, frozenset[str]] = {}
        self._repair = (
            EntityFilterConvergenceRepair(
                hass,
                entry,
                prepare=self._async_prepare,
                current=current if current is not None else lambda: not self._closed,
            )
            if entry is not None and entry.entry_id == entry_id
            else None
        )

    @callback
    def _observe_apply(self, event: FilterApplyOutcome) -> None:
        if self._repair is not None and not self._closed and not self._paused:
            self._repair.outcome(event)

    @callback
    def start(self) -> None:
        """Listen only to confirmed writes; explicit callers supply other wakes."""
        if self._closed or self._unsubscribe is not None:
            return
        service = self._hass.data.get(DOMAIN, {}).get(DATA_DOCUMENTS)
        if service is None:
            raise ValueError("Filter documents unavailable")
        self._unsubscribe = service.async_subscribe_documents(self.notify, self.close)

    @callback
    def notify(self) -> None:
        """Coalesce a current change without doing analysis on its callback."""
        if self._closed:
            return
        if self._paused:
            # A pause ends with the session it was asked on. A panel that
            # reconnects says for itself whether it is still filtering.
            session = self._session()
            if (
                session is None
                or session is self._paused_on
                or not self.can_resume(session)
            ):
                return
            self._paused = False
        self._dirty = True
        if self._task is None:
            self._task = self._hass.async_create_task(
                self._async_run(),
                f"filter publication {self._entry_id}",
                eager_start=False,
            )

    async def async_update(
        self, preparation: PanelHandoverPreparation | None = None
    ) -> FilterDeliveryResult:
        """Prepare current intent and offer it or schedule a fresh bounded retry."""
        if self._closed:
            return FilterDeliveryResult("unavailable", "closed")
        if self._paused:
            return FilterDeliveryResult("unavailable", "publication_paused")
        if preparation is not None:
            self._preparation = preparation
        self.notify()
        assert self._task is not None
        # Caller loss does not cancel this lifecycle owner's transaction.
        return await asyncio.shield(self._task)

    async def async_release(
        self,
        *,
        current: Callable[[], bool],
        authorize: Callable[[], Awaitable[bool]],
    ) -> FilterDeliveryResult:
        """Pause publication and settle prior apply before releasing authority."""
        if self._closed:
            return FilterDeliveryResult("unavailable", "closed")
        self._paused = True
        self._paused_on = self._session()
        self._resume_on = None
        if self._repair is not None:
            self._repair.clear()
        self._dirty = False
        self._preparation = None
        self._cancel_timer()
        if self._release_task is None or self._release_task.done():
            self._release_task = self._hass.async_create_task(
                self._async_release_after_apply(self._task, current, authorize),
                f"filter release {self._entry_id}",
                eager_start=False,
            )
        return await asyncio.shield(self._release_task)

    async def _async_release_after_apply(
        self,
        applying: asyncio.Task[FilterDeliveryResult] | None,
        current: Callable[[], bool],
        authorize: Callable[[], Awaitable[bool]],
    ) -> FilterDeliveryResult:
        if applying is not None:
            await asyncio.shield(applying)
        if self._closed:
            return FilterDeliveryResult("unavailable", "closed")
        return await self._reconciler.async_release(
            current=current, authorize=authorize
        )

    @callback
    def can_resume(self, session: PanelSession) -> bool:
        """Check retained release custody before a later filtering enable."""
        return (
            not self._closed
            and (self._release_task is None or self._release_task.done())
            and self._reconciler.can_resume(session)
        )

    def release_confirmed(self, session: PanelSession) -> bool:
        """Require an actual accepted release for a suppressed repeated OFF."""
        return self.can_resume(session) and self._reconciler.release_confirmed(session)

    @callback
    def resume(self, session: PanelSession) -> None:
        """End a pause, once the panel has answered every command sent to it."""
        self._resume_on = session
        self._resume_if_settled()

    @callback
    def _resume_if_settled(self) -> None:
        session = self._resume_on
        if session is not None and self.can_resume(session):
            self._resume_on = None
            self._paused = False
            self._preparation = None
            self.notify()

    @callback
    def close(self) -> None:
        """Stop wakes and retire delivery while preserving emitted custody."""
        if self._closed:
            return
        self._closed = True
        if self._repair is not None:
            self._repair.close()
        self._dirty = False
        self._preparation = None
        self._cancel_timer()
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        self._reconciler.close()
        if self._task is not None:
            self._task.cancel()
        if self._release_task is not None:
            self._release_task.cancel()

    async def async_close(self) -> None:
        """Stop and join the owned runner before its lifecycle is discarded."""
        tasks = [task for task in (self._task, self._release_task) if task is not None]
        self.close()
        if self._repair is not None:
            await self._repair.async_close()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _session(self) -> PanelSession | None:
        sessions = self._hass.data.get(DOMAIN, {}).get(DATA_TRANSPORT)
        return sessions.get(self._entry_id) if sessions is not None else None

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _schedule(self, when: float) -> None:
        self._timer = self._hass.loop.call_later(
            max(0.0, when - monotonic()), self.notify
        )

    async def _async_prepare(self) -> PanelHandoverPreparation:
        if self._prepare is not None:
            return await self._prepare()
        preparation = await async_prepare_server_reconciliation(
            self._hass, self._entry_id
        )
        if preparation.reason == "target_not_commandable" and self._handover_pending:
            # Keep only handover intent, never an old preparation's authority.
            return await async_prepare_panel_handover(self._hass, self._entry_id)
        return preparation

    async def _async_run(self) -> FilterDeliveryResult:
        result = FilterDeliveryResult("unavailable", "closed")
        try:
            while self._dirty and not self._closed:
                self._dirty = False
                preparation = self._preparation
                self._preparation = None
                supplied = preparation is not None
                if preparation is None:
                    preparation = await self._async_prepare()
                result = await self._async_publish(preparation)
                if (
                    not supplied
                    and result.status == "unavailable"
                    and result.reason != "publication_deferred"
                ):
                    self._cancel_timer()
            return result
        finally:
            self._task = None

    async def _async_publish(
        self, preparation: PanelHandoverPreparation
    ) -> FilterDeliveryResult:
        if self._closed:
            return FilterDeliveryResult("unavailable", "closed")
        plan = preparation.plan
        applied = preparation.applied
        if (
            preparation.entry_id != self._entry_id
            or preparation.status != "prepared"
            or plan is None
            or plan.filter_hash is None
            or applied is None
        ):
            if self._repair is not None:
                self._repair.unavailable(preparation.reason)
            return FilterDeliveryResult("unavailable", preparation.reason)

        if not await preparation.async_current():
            if self._repair is not None:
                self._repair.unavailable("identity_or_permission_changed")
            return FilterDeliveryResult(
                "unavailable", "identity_or_permission_changed", plan.filter_hash
            )
        if self._repair is not None:
            self._repair.prepared(preparation)
        self._cancel_timer()
        self._handover_pending = applied["authority"] == "panel"
        digest = plan.filter_hash
        now = monotonic()
        if self._scope is not None and self._scope != plan.scope:
            self._scope_changed = True
        self._scope = plan.scope
        if self._wanted != digest:
            self._wanted = digest
            self._changed_at = now

        retained = {applied["hash"], applied["pending"], digest}
        self._known_ids = {
            key: ids for key, ids in self._known_ids.items() if key in retained
        }
        wanted = frozenset(plan.entity_ids)
        self._known_ids[digest] = wanted
        if applied["authority"] == "server" and digest in (
            applied["hash"],
            applied["pending"],
        ):
            self._scope_changed = False
            return FilterDeliveryResult("already_sent", filter_hash=digest)

        embodied = self._known_ids.get(applied["hash"])
        additions = bool(wanted) and (embodied is None or not wanted.issubset(embodied))
        # Equal sets under panel authority still require the existing apply.
        authority_only = digest == applied["hash"]
        no_set = applied["hash"] == "" and applied["count"] == 0
        due = now
        if additions and not (self._scope_changed or no_set or authority_only):
            due = max(due, self._changed_at + ADDITIONS_DEBOUNCE)
        self._additions[:] = [
            stamp for stamp in self._additions if stamp > now - ADDITIONS_WINDOW
        ]
        if additions and len(self._additions) >= ADDITIONS_LIMIT:
            due = max(due, self._additions[0] + ADDITIONS_WINDOW)
        if due > now:
            self._schedule(due)
            return FilterDeliveryResult("unavailable", "publication_deferred", digest)

        before = self._reconciler.offer_count
        try:
            return await self._reconciler.async_reconcile(preparation)
        finally:
            if self._reconciler.offer_count != before:
                offered_at = self._reconciler.last_offered_at
                assert offered_at is not None
                if additions:
                    self._additions.append(offered_at)
                self._scope_changed = False
