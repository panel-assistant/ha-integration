"""Dormant reconciliation custody for one panel's accepted sessions.

The eventual publication owner supplies debounce and additions budgets before
calling this operation. Setup does not construct it or schedule delivery.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .entity_filter_delivery import EntityFilterDelivery, FilterDeliveryResult
from .entity_filter_handover import (
    PanelHandoverPreparation,
    async_apply_prepared_handover,
    async_prepare_server_reconciliation,
)
from .transport_sessions import DATA_TRANSPORT


class PanelFilterReconciler:
    """Retain delivery custody across fresh plans for one accepted lifetime.

    A caller may supply the confirmed first handover. Later calls prepare the
    server-owned set afresh without importing the panel's old membership.
    A changed session gets a new adapter. An unanswered command remains owned
    by its old adapter and the existing management transport.
    """

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._transport: EntityFilterDelivery | None = None
        self._active = False
        self._closed = False
        self._offer_count = 0
        self._last_offered_at: float | None = None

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

    async def async_reconcile(
        self, preparation: PanelHandoverPreparation | None = None
    ) -> FilterDeliveryResult:
        """Offer a current prepared intent once on its accepted session."""
        if self._closed:
            return FilterDeliveryResult("unavailable", "closed")
        if self._active:
            return FilterDeliveryResult("unavailable", "busy")
        sessions = self._hass.data.get(DOMAIN, {}).get(DATA_TRANSPORT)
        session = sessions.get(self._entry_id) if sessions is not None else None
        if session is None or session.closed_at is not None:
            return FilterDeliveryResult("unavailable", "panel_unavailable")
        if self._transport is None or not self._transport.is_bound_to(session):
            if self._transport is not None:
                self._transport.close()
            self._transport = EntityFilterDelivery(self._hass, session)

        self._active = True
        before = self._transport.offer_count
        try:
            if preparation is None:
                preparation = await async_prepare_server_reconciliation(
                    self._hass, self._entry_id
                )
            if preparation.entry_id != self._entry_id:
                return FilterDeliveryResult("unavailable", "handover_unavailable")
            if preparation.status != "prepared":
                return FilterDeliveryResult("unavailable", preparation.reason)
            return await async_apply_prepared_handover(
                preparation, transport=self._transport
            )
        finally:
            self._offer_count += self._transport.offer_count - before
            if self._transport.offer_count != before:
                self._last_offered_at = self._transport.last_offered_at
            self._active = False
