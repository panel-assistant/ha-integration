"""Dormant reconciliation custody for one panel's accepted sessions.

The eventual publication owner supplies debounce and additions budgets before
calling this operation. Setup does not construct it or schedule delivery.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .entity_filter_delivery import (
    EntityFilterDelivery,
    FilterApplyOutcome,
    FilterDeliveryResult,
)
from .entity_filter_handover import (
    PanelHandoverPreparation,
    async_apply_prepared_handover,
    async_prepare_server_reconciliation,
)
from .transport_sessions import DATA_TRANSPORT, PanelSession


class PanelFilterReconciler:
    """Retain delivery custody across fresh plans for one accepted lifetime.

    A caller may supply the confirmed first handover. Later calls prepare the
    server-owned set afresh without importing the panel's old membership.
    A changed session gets a new adapter. An unanswered command remains owned
    by its old adapter and the existing management transport.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        *,
        on_apply_outcome: Callable[[FilterApplyOutcome], None] | None = None,
        on_answer: Callable[[], None] | None = None,
    ) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._transport: EntityFilterDelivery | None = None
        self._active = False
        self._closed = False
        self._offer_count = 0
        self._last_offered_at: float | None = None
        self._on_apply_outcome = on_apply_outcome
        self._on_answer = on_answer

    @property
    def offer_count(self) -> int:
        """Count offers across accepted-session replacements."""
        return self._offer_count

    @property
    def last_offered_at(self) -> float | None:
        """Return the last offer time without establishing native acceptance."""
        return self._last_offered_at

    def close(self) -> None:
        """Stop future work, preserving custody of any emitted command."""
        self._closed = True
        if self._transport is not None:
            self._transport.close()

    def _current_transport(self) -> EntityFilterDelivery | None:
        sessions = self._hass.data.get(DOMAIN, {}).get(DATA_TRANSPORT)
        session = sessions.get(self._entry_id) if sessions is not None else None
        if session is None or session.closed_at is not None:
            return None
        if self._transport is None or not self._transport.is_bound_to(session):
            if self._transport is not None:
                self._transport.close()
            self._transport = EntityFilterDelivery(
                self._hass,
                session,
                on_apply_outcome=self._on_apply_outcome,
                on_answer=self._on_answer,
            )
        return self._transport

    def can_resume(self, session: PanelSession) -> bool:
        """Require settled custody on this lifetime, or a replacement session."""
        if self._closed or self._active:
            return False
        return (
            self._transport is None
            or not self._transport.is_bound_to(session)
            or self._transport.can_resume(session)
        )

    def release_confirmed(self, session: PanelSession) -> bool:
        """Read the accepted result without changing repeated-send semantics."""
        return (
            not self._closed
            and self._transport is not None
            and self._transport.release_confirmed(session)
        )

    async def async_reconcile(
        self, preparation: PanelHandoverPreparation | None = None
    ) -> FilterDeliveryResult:
        """Offer a current prepared intent once on its accepted session."""
        if self._closed:
            return FilterDeliveryResult("unavailable", "closed")
        if self._active:
            return FilterDeliveryResult("unavailable", "busy")
        transport = self._current_transport()
        if transport is None:
            return FilterDeliveryResult("unavailable", "panel_unavailable")

        self._active = True
        before = transport.offer_count
        try:
            if preparation is None:
                preparation = await async_prepare_server_reconciliation(
                    self._hass, self._entry_id
                )
            if preparation.entry_id != self._entry_id:
                return FilterDeliveryResult("unavailable", "handover_unavailable")
            if preparation.status != "prepared":
                return FilterDeliveryResult("unavailable", preparation.reason)
            return await async_apply_prepared_handover(preparation, transport=transport)
        finally:
            self._offer_count += transport.offer_count - before
            if transport.offer_count != before:
                self._last_offered_at = transport.last_offered_at
            self._active = False

    async def async_release(
        self,
        *,
        current: Callable[[], bool],
        authorize: Callable[[], Awaitable[bool]],
    ) -> FilterDeliveryResult:
        """Release through the same accepted-session adapter as prior applies."""
        if self._closed:
            return FilterDeliveryResult("unavailable", "closed")
        if self._active:
            return FilterDeliveryResult("unavailable", "busy")
        transport = self._current_transport()
        if transport is None:
            return FilterDeliveryResult("unavailable", "panel_unavailable")
        self._active = True
        before = transport.offer_count
        try:
            return await transport.async_release(current=current, authorize=authorize)
        finally:
            self._offer_count += transport.offer_count - before
            if transport.offer_count != before:
                self._last_offered_at = transport.last_offered_at
            self._active = False
