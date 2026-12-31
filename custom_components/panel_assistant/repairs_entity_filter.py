"""Volatile, owner-bound Repair for a repeatedly rejected served set.

Only a real failed apply starts the clock. Native storage acceptance (including
deferred rebuilds) clears it. The deadline reauthorizes current intent without
dispatching apply/release or treating diagnostic status as authority. Existing
bounded authenticated native reads remain part of fresh handover preparation.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from time import monotonic

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from .const import CONF_TRANSPORT_USER_ID, DOMAIN, help_url
from .entity_filter_delivery import FilterApplyAttempt, FilterApplyOutcome
from .entity_filter_handover import PanelHandoverPreparation
from .panel_names import panel_display_name
from .transport_sessions import DATA_TRANSPORT, session_manages

ISSUE_ENTITY_FILTER_NOT_CONVERGED = "entity_filter_not_converged"
NOT_CONVERGED_REPAIR_AFTER = 1800.0


def entity_filter_not_converged_issue_id(entry_id: str) -> str:
    """Keep one non-convergence issue per configured panel."""
    return f"{ISSUE_ENTITY_FILTER_NOT_CONVERGED}_{entry_id}"


class EntityFilterConvergenceRepair:
    """Own one same-user/hash failure episode and one bounded deadline check."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        *,
        prepare: Callable[[], Awaitable[PanelHandoverPreparation]],
        current: Callable[[], bool],
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._prepare = prepare
        self._current = current
        self._wanted: str | None = None
        self._user_id: str | None = None
        self._since: float | None = None
        self._failed: FilterApplyAttempt | None = None
        self._timer: asyncio.TimerHandle | None = None
        self._task: asyncio.Task[None] | None = None
        self._check_again = False
        self._generation = 0
        self._closed = False

    def _owned(self) -> bool:
        return (
            not self._closed
            and self._current()
            and self._hass.config_entries.async_get_entry(self._entry.entry_id)
            is self._entry
        )

    def _attempt_current(self, attempt: FilterApplyAttempt) -> bool:
        sessions = self._hass.data.get(DOMAIN, {}).get(DATA_TRANSPORT)
        session = attempt.session
        return (
            self._owned()
            and sessions is not None
            and sessions.get(self._entry.entry_id) is session
            and sessions.for_request(attempt.token, attempt.connection) is session
            and session.closed_at is None
            and session.token == attempt.token
            and session.connection is attempt.connection
            and session.user_id == attempt.user_id == self._user_id
            and self._entry.data.get(CONF_TRANSPORT_USER_ID) == attempt.user_id
            and session_manages(session)
            and "entity_filter" in session.capabilities
        )

    def _delete_issue(self) -> None:
        ir.async_delete_issue(
            self._hass,
            DOMAIN,
            entity_filter_not_converged_issue_id(self._entry.entry_id),
        )

    @callback
    def suspend(self) -> None:
        """Unavailable/offline input is neither a failure nor current authority."""
        self._generation += 1
        self._check_again = False
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self._task is not None and self._task is not asyncio.current_task():
            self._task.cancel()
        self._delete_issue()

    @callback
    def clear(self) -> None:
        """Forget a failed set after acceptance or an explicit owner transition."""
        self.suspend()
        self._wanted = None
        self._user_id = None
        self._since = None
        self._failed = None

    @callback
    def unavailable(self, reason: str | None) -> None:
        """Manual/off and changed principals end an episode; other gaps suspend."""
        if (
            reason == "target_not_commandable"
            or not self._owned()
            or self._entry.data.get(CONF_TRANSPORT_USER_ID) != self._user_id
        ):
            self.clear()
        else:
            self.suspend()

    @callback
    def prepared(self, preparation: PanelHandoverPreparation) -> None:
        """Observe an already-authorized preparation before any apply decision."""
        plan, applied = preparation.plan, preparation.applied
        if plan is None or plan.filter_hash is None or applied is None:
            return
        user_id = self._entry.data.get(CONF_TRANSPORT_USER_ID)
        if self._wanted != plan.filter_hash or self._user_id != user_id:
            self.clear()
            self._wanted = plan.filter_hash
            self._user_id = user_id
        if applied["authority"] == "server" and self._wanted in (
            applied["hash"],
            applied["pending"],
        ):
            self.clear()
        elif self._failed is not None and self._attempt_current(self._failed):
            self._schedule()
        else:
            # A new session needs its own failed apply before an issue can rise.
            self.suspend()

    @callback
    def outcome(self, event: FilterApplyOutcome) -> None:
        """Consume facts only; a later fresh preparation authorizes any Repair."""
        attempt, result = event.attempt, event.result
        if attempt.filter_hash != self._wanted or not self._attempt_current(attempt):
            return
        # A late answer cannot settle a newer attempt's failure episode.
        if (
            self._failed is not None
            and self._failed is not attempt
            and self._failed.session is attempt.session
        ):
            return
        if result.status == "applied" or result.reason == "unknown_command":
            self.clear()
        elif result.status == "unavailable":
            if self._since is None:
                self._since = monotonic()
            self._failed = attempt
            self._schedule()

    def _schedule(self) -> None:
        if self._closed or self._since is None:
            return
        if self._timer is not None:
            self._timer.cancel()
        self._timer = self._hass.loop.call_later(
            max(0.0, self._since + NOT_CONVERGED_REPAIR_AFTER - monotonic()),
            self._wake,
        )

    @callback
    def _wake(self) -> None:
        self._timer = None
        if self._closed:
            return
        if self._task is not None:
            self._check_again = True
        else:
            self._task = self._hass.async_create_task(
                self._async_check(),
                f"filter convergence repair {self._entry.entry_id}",
                eager_start=False,
            )
            # Cancellation before the coroutine's first step skips its finally.
            self._task.add_done_callback(self._check_finished)

    @callback
    def _check_finished(self, task: asyncio.Task[None] | None) -> None:
        if task is None or self._task is not task:
            return
        self._task = None
        if self._check_again:
            self._check_again = False
            self._schedule()

    async def _async_check(self) -> None:
        generation = self._generation
        try:
            failed = self._failed
            if failed is None or not self._attempt_current(failed):
                self._delete_issue()
                return
            preparation = await self._prepare()
            plan, applied = preparation.plan, preparation.applied
            if (
                preparation.entry_id != self._entry.entry_id
                or preparation.status != "prepared"
                or plan is None
                or plan.filter_hash != self._wanted
                or applied is None
            ):
                self.unavailable(preparation.reason)
                if plan is not None and plan.filter_hash != self._wanted:
                    self.clear()
                return
            if not await preparation.async_current():
                self.suspend()
                return
            if (
                generation != self._generation
                or self._failed is not failed
                or not self._attempt_current(failed)
            ):
                return
            if applied["authority"] == "server" and self._wanted in (
                applied["hash"],
                applied["pending"],
            ):
                self.clear()
                return
            if (
                self._since is None
                or monotonic() - self._since < NOT_CONVERGED_REPAIR_AFTER
            ):
                self._schedule()
                return

            ir.async_create_issue(
                self._hass,
                DOMAIN,
                entity_filter_not_converged_issue_id(self._entry.entry_id),
                is_fixable=False,
                is_persistent=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_ENTITY_FILTER_NOT_CONVERGED,
                learn_more_url=help_url(
                    "repair", issue=ISSUE_ENTITY_FILTER_NOT_CONVERGED
                ),
                translation_placeholders={
                    "learn_more_url": help_url(
                        "repair", issue=ISSUE_ENTITY_FILTER_NOT_CONVERGED
                    ),
                    "panel": panel_display_name(self._hass, self._entry),
                },
                data={"entry_id": self._entry.entry_id},
            )
        finally:
            self._check_finished(asyncio.current_task())

    @callback
    def close(self) -> None:
        """Clear and cancel all work before the exact entry owner is discarded."""
        self._closed = True
        self.clear()

    async def async_close(self) -> None:
        task = self._task
        self.close()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
