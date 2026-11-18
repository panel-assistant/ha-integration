"""Default-disabled entry ownership for confirmed filter publication.

Enabling this owner is an internal integration seam. Normal setup retains the
inert default and grants no transport capability or observation qualification.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import CONF_TRANSPORT_USER_ID, DOMAIN
from .entity_filter_delivery import FilterDeliveryResult
from .entity_filter_handover import (
    PanelHandoverPreparation,
    async_prepare_panel_handover,
    async_prepare_server_reconciliation,
)
from .entity_filter_observations import ObservationError, validate_applied
from .entity_filter_publication import PanelFilterPublisher
from .transport_protocol import REASON_ENTRY_UNLOADED
from .transport_sessions import DATA_TRANSPORT, session_manages, signal_session_changed

_LOGGER = logging.getLogger(__name__)
DATA_FILTER_RUNTIME: Final = "entity_filter_runtime"


@dataclass
class _Entry:
    entry: ConfigEntry
    publisher: PanelFilterPublisher
    unsubscribe: Callable[[], None]


class EntityFilterRuntime:
    """Own publishers, bounded budgets and cleanup for exact loaded entries."""

    def __init__(self, hass: HomeAssistant, *, enabled: bool = False) -> None:
        self._hass = hass
        self._enabled = enabled
        self._stopped = False
        self._entries: dict[str, _Entry] = {}
        self._closing: dict[str, asyncio.Task[None]] = {}
        self._additions: dict[str, list[float]] = {}
        self._stop_task: asyncio.Task[None] | None = None
        self._unsubscribe_stop = hass.bus.async_listen_once(
            EVENT_HOMEASSISTANT_STOP, self.async_stop
        )

    @callback
    def attach(self, entry: ConfigEntry) -> Callable[[], None]:
        """Attach once during setup; the returned cleanup is entry-specific."""
        if not self._enabled or self._stopped:
            return lambda: None
        if (previous := self._entries.get(entry.entry_id)) is not None:
            if previous.entry is entry:
                return lambda: self._detach(previous)
            self._detach(previous)

        async def prepare() -> PanelHandoverPreparation:
            return await self._async_prepare(slot)

        publisher = PanelFilterPublisher(
            self._hass,
            entry.entry_id,
            prepare=prepare,
            additions=self._additions.setdefault(entry.entry_id, []),
            entry=entry,
            current=lambda: self._current(slot),
        )
        slot = _Entry(
            entry,
            publisher,
            async_dispatcher_connect(
                self._hass,
                signal_session_changed(entry.entry_id),
                publisher.notify,
            ),
        )
        self._entries[entry.entry_id] = slot
        try:
            publisher.start()
        except BaseException:
            self._detach(slot)
            raise
        publisher.notify()
        return lambda: self._detach(slot)

    @callback
    def changed(self, entry_id: str) -> None:
        """Coalesce only an attached entry's newly validated status."""
        if (slot := self._entries.get(entry_id)) is not None and self._current(slot):
            slot.publisher.notify()

    async def async_release(
        self, entry_id: str, *, authorize: Callable[[], Awaitable[bool]]
    ) -> FilterDeliveryResult:
        """Quiesce an exact entry and return native authority to its panel."""
        slot = self._entries.get(entry_id)
        if slot is None or not self._current(slot):
            return FilterDeliveryResult("unavailable", "entry_unavailable")
        sessions = self._hass.data.get(DOMAIN, {}).get(DATA_TRANSPORT)
        session = sessions.get(entry_id) if sessions is not None else None
        if session is None:
            return FilterDeliveryResult("unavailable", "panel_unavailable")
        token, connection, user_id = session.token, session.connection, session.user_id

        def current() -> bool:
            return (
                self._current(slot)
                and self._hass.data.get(DOMAIN, {}).get(DATA_TRANSPORT) is sessions
                and sessions.get(entry_id) is session
                and sessions.for_request(token, connection) is session
                and session.token == token
                and session.connection is connection
                and session.user_id == user_id
                and slot.entry.data.get(CONF_TRANSPORT_USER_ID) == user_id
                and session.closed_at is None
                and session_manages(session)
                and "entity_filter" in session.capabilities
            )

        async def authorized() -> bool:
            if not current() or await authorize() is not True or not current():
                return False
            user = await self._hass.auth.async_get_user(user_id)
            return current() and user is not None and user.is_active

        if not await authorized():
            return FilterDeliveryResult("unavailable", "identity_or_permission_changed")
        return await slot.publisher.async_release(current=current, authorize=authorized)

    def _current(self, slot: _Entry) -> bool:
        return (
            self._enabled
            and not self._stopped
            and self._entries.get(slot.entry.entry_id) is slot
            and self._hass.config_entries.async_get_entry(slot.entry.entry_id)
            is slot.entry
            and async_get_filter_runtime(self._hass) is self
        )

    async def _async_prepare(self, slot: _Entry) -> PanelHandoverPreparation:
        entry_id = slot.entry.entry_id
        # A predecessor can still charge an emitted attempt in its finally block.
        if (closing := self._closing.get(entry_id)) is not None:
            await asyncio.shield(closing)
        if not self._current(slot):
            return PanelHandoverPreparation(
                entry_id, "unavailable", "entry_unavailable"
            )
        sessions = self._hass.data.get(DOMAIN, {}).get(DATA_TRANSPORT)
        session = sessions.get(entry_id) if sessions is not None else None
        status = session.filter_status if session is not None else None
        if not isinstance(status, dict):
            return PanelHandoverPreparation(
                entry_id, "unavailable", "native_status_unavailable"
            )
        try:
            applied = validate_applied(status.get("applied"))
        except ObservationError:
            return PanelHandoverPreparation(
                entry_id, "unavailable", "native_status_unavailable"
            )
        if applied["authority"] == "manual" or applied["stream"] != "filtered":
            return PanelHandoverPreparation(
                entry_id, "unavailable", "target_not_commandable"
            )
        if applied["authority"] == "panel":
            prepared = await async_prepare_panel_handover(self._hass, entry_id)
        else:
            prepared = await async_prepare_server_reconciliation(self._hass, entry_id)
            if prepared.reason == "seed_required" and self._current(slot):
                prepared = await async_prepare_panel_handover(self._hass, entry_id)
        if not self._current(slot):
            return PanelHandoverPreparation(
                entry_id, "unavailable", "entry_unavailable"
            )
        return prepared

    @callback
    def _detach(self, slot: _Entry) -> None:
        entry_id = slot.entry.entry_id
        if self._entries.get(entry_id) is not slot:
            return
        del self._entries[entry_id]
        slot.unsubscribe()
        slot.publisher.close()
        # Entry unload already owns this close. Do it before discarding the
        # publisher so a reload cannot reuse an unresolved command's session.
        predecessor = self._closing.get(entry_id)

        async def join() -> None:
            try:
                if predecessor is not None:
                    await asyncio.shield(predecessor)
                await slot.publisher.async_close()
            finally:
                if self._closing.get(entry_id) is asyncio.current_task():
                    self._closing.pop(entry_id, None)

        self._closing[entry_id] = self._hass.async_create_task(
            join(), f"filter entry cleanup {entry_id}", eager_start=False
        )
        sessions = self._hass.data.get(DOMAIN, {}).get(DATA_TRANSPORT)
        if sessions is not None:
            try:
                sessions.close_entry(entry_id, REASON_ENTRY_UNLOADED)
            except Exception:
                # The registry forgets the session before sending its notice.
                # A failed notice must leave the owned join intact.
                _LOGGER.debug(
                    "Could not notify closed filter entry %s", entry_id, exc_info=True
                )

    async def async_detach(self, entry_id: str, *, forget: bool = False) -> None:
        """Stop entry work and join it before unload/removal returns."""
        if (slot := self._entries.get(entry_id)) is not None:
            self._detach(slot)
        if (closing := self._closing.get(entry_id)) is not None:
            await asyncio.shield(closing)
        if forget:
            self._additions.pop(entry_id, None)

    async def async_stop(self, event: Event | None = None) -> None:
        """Join only owned work, without implicitly releasing native authority."""
        if self._stop_task is None:
            self._stopped = True
            if event is None:
                self._unsubscribe_stop()
            for slot in tuple(self._entries.values()):
                self._detach(slot)
            self._stop_task = self._hass.async_create_task(
                self._async_finish_stop(), "filter runtime cleanup", eager_start=False
            )
        # Concurrent/repeated stop and caller cancellation share one cleanup.
        await asyncio.shield(self._stop_task)

    async def _async_finish_stop(self) -> None:
        if self._closing:
            await asyncio.gather(*tuple(self._closing.values()))
        self._additions.clear()
        domain = self._hass.data.get(DOMAIN, {})
        if domain.get(DATA_FILTER_RUNTIME) is self:
            domain.pop(DATA_FILTER_RUNTIME)


@callback
def async_get_filter_runtime(hass: HomeAssistant) -> EntityFilterRuntime | None:
    """Return the optional integration-owned lifecycle object."""
    owner: EntityFilterRuntime | None = hass.data.get(DOMAIN, {}).get(
        DATA_FILTER_RUNTIME
    )
    return owner


@callback
def async_setup_filter_runtime(
    hass: HomeAssistant, *, enabled: bool = False
) -> EntityFilterRuntime:
    """Create the inert default once; enabling is an internal caller decision."""
    domain = hass.data.setdefault(DOMAIN, {})
    owner = async_get_filter_runtime(hass)
    if owner is None:
        owner = EntityFilterRuntime(hass, enabled=enabled)
        domain[DATA_FILTER_RUNTIME] = owner
    return owner
