"""Own confirmed filter publication for selected panel entries."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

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
from .entity_filter_transport import async_register_native_filter_commands
from .runtime import DATA_FILTER_RUNTIME, async_get_filter_runtime
from .transport_protocol import REASON_ENTRY_UNLOADED, REASON_SUPERSEDED
from .transport_sessions import (
    DATA_TRANSPORT,
    CommandOutcome,
    PanelSession,
    session_manages,
    signal_session_changed,
)

_LOGGER = logging.getLogger(__name__)


@dataclass
class _Entry:
    entry: ConfigEntry
    publisher: PanelFilterPublisher
    unsubscribe: Callable[[], None]
    settings: asyncio.Task[None] | None = None
    uncertain_settings: PanelSession | None = None
    handover_required: bool = False


class EntityFilterRuntime:
    """Own publishers, bounded budgets and cleanup for exact loaded entries."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        enabled: bool = False,
        enrolled: frozenset[str] | None = frozenset(),
    ) -> None:
        # None enrolls every panel entry: a panel that offers the capability is
        # served centrally and one that does not keeps its own filter.
        self._hass = hass
        self._enabled = enabled
        self._enrolled = enrolled
        self._selected: frozenset[str] | None = None
        self._stopped = False
        self._entries: dict[str, _Entry] = {}
        self._closing: dict[str, asyncio.Task[None]] = {}
        self._additions: dict[str, list[float]] = {}
        self._stop_task: asyncio.Task[None] | None = None
        self._unsubscribe_stop = hass.bus.async_listen_once(
            EVENT_HOMEASSISTANT_STOP, self.async_stop
        )

    def _enrolls(self, entry_id: str) -> bool:
        return self._enrolled is None or entry_id in self._enrolled

    def _selects(self, entry_id: str) -> bool:
        return self._enrolls(entry_id) or (
            self._enabled if self._selected is None else entry_id in self._selected
        )

    @callback
    def attach(self, entry: ConfigEntry) -> Callable[[], None]:
        """Attach once during setup; the returned cleanup is entry-specific."""
        if self._stopped or not self._selects(entry.entry_id):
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
            if self._enrolls(entry.entry_id):
                async_register_native_filter_commands(self._hass)
                sessions = self._hass.data.get(DOMAIN, {}).get(DATA_TRANSPORT)
                session = sessions.get(entry.entry_id) if sessions is not None else None
                if session is not None and "entity_filter" not in session.capabilities:
                    sessions.close(session, REASON_SUPERSEDED)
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

    @callback
    def enrollment_configured(self, entry_id: str) -> bool:
        """Return the durable household selection, including transient disconnects."""
        return self._enrolls(entry_id)

    @callback
    def enrollment_active(self, entry_id: str) -> bool:
        """Grant native filtering only while the enrolled entry has a current owner."""
        slot = self._entries.get(entry_id)
        return self._enrolls(entry_id) and slot is not None and self._current(slot)

    @callback
    def consumption_selected(self, entry_id: str) -> bool:
        """Limit finite render evidence to an explicitly selected live entry."""
        slot = self._entries.get(entry_id)
        return (
            (
                self._enrolls(entry_id)
                or (self._selected is not None and entry_id in self._selected)
            )
            and slot is not None
            and self._current(slot)
        )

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
            if not current():
                return False
            user = await self._hass.auth.async_get_user(user_id)
            return (
                current()
                and user is not None
                and user.is_active
                and await authorize() is True
                and current()
                and user.is_active
            )

        if not await authorized():
            return FilterDeliveryResult("unavailable", "identity_or_permission_changed")
        result = await slot.publisher.async_release(
            current=current, authorize=authorized
        )
        if current() and (
            result.status == "applied"
            or (
                result.status == "already_sent"
                and slot.publisher.release_confirmed(session)
            )
        ):
            slot.handover_required = True
        return result

    async def async_settings(
        self,
        session: PanelSession,
        enabled: bool,
        *,
        authorize: Callable[[], Awaitable[bool]],
        send: Callable[
            [asyncio.Future[CommandOutcome | None]],
            Awaitable[tuple[CommandOutcome, bytes | None]],
        ],
    ) -> tuple[CommandOutcome, bytes | None] | None:
        """Serialize existing mode changes with this exact owner's publication."""
        slot = self._entries.get(session.entry_id)
        if (
            slot is None
            or not self._current(slot)
            or "entity_filter" not in session.capabilities
        ):
            return None
        if slot.settings is not None and not slot.settings.done():
            return self._settings_refused("busy")
        if slot.uncertain_settings is session:
            return self._settings_refused("uncertain_settings")
        sessions = self._hass.data.get(DOMAIN, {}).get(DATA_TRANSPORT)
        token, connection, user_id = session.token, session.connection, session.user_id
        caller_present = True

        def current() -> bool:
            return (
                self._current(slot)
                and self._hass.data.get(DOMAIN, {}).get(DATA_TRANSPORT) is sessions
                and sessions is not None
                and sessions.get(session.entry_id) is session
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
            if not caller_present or not current():
                return False
            user = await self._hass.auth.async_get_user(user_id)
            return (
                caller_present
                and current()
                and user is not None
                and user.is_active
                and await authorize() is True
                and caller_present
                and current()
                and user.is_active
            )

        answer: asyncio.Future[tuple[CommandOutcome, bytes | None]] = (
            self._hass.loop.create_future()
        )
        settled: asyncio.Future[CommandOutcome | None] = self._hass.loop.create_future()

        def respond(value: tuple[CommandOutcome, bytes | None]) -> None:
            if not answer.done():
                answer.set_result(value)

        async def run() -> None:
            try:
                if not await authorized():
                    respond(self._settings_refused("identity_or_permission_changed"))
                    return
                if not enabled:
                    released = await self.async_release(
                        session.entry_id, authorize=authorized
                    )
                    if released.status != "applied" and not (
                        released.status == "already_sent"
                        and slot.publisher.release_confirmed(session)
                    ):
                        # Filtering stays on. An unanswered release stays paused
                        # until the panel answers it.
                        slot.publisher.resume(session)
                        respond(
                            self._settings_refused(
                                released.reason or "release_unconfirmed"
                            )
                        )
                        return
                if (
                    not slot.publisher.can_resume(session)
                    or not await authorized()
                    or not slot.publisher.can_resume(session)
                ):
                    if not enabled:
                        slot.publisher.resume(session)
                    respond(self._settings_refused("identity_or_permission_changed"))
                    return
                try:
                    result = await send(settled)
                except Exception as err:
                    # The browser keeps its normal deadline. The owner remains
                    # serialized while the panel can still answer this command.
                    if not answer.done():
                        answer.set_exception(err)
                    terminal = await asyncio.shield(settled)
                    if terminal is None:
                        slot.uncertain_settings = session
                        return
                    result = (terminal, None)
                if (
                    (
                        self._settings_enabled(result[0])
                        if enabled
                        else result[0].outcome != "applied"
                    )
                    # The panel answered; the page that asked may have closed.
                    and current()
                ):
                    slot.publisher.resume(session)
                respond(result)
            except asyncio.CancelledError:
                respond(self._settings_refused("entry_unavailable"))
            except Exception as err:
                if not answer.done():
                    answer.set_exception(err)
            finally:
                if slot.settings is asyncio.current_task():
                    slot.settings = None

        task = self._hass.async_create_task(
            run(), f"filter settings {session.entry_id}", eager_start=False
        )
        slot.settings = task
        try:
            return await asyncio.shield(answer)
        except asyncio.CancelledError:
            caller_present = False
            answer.cancel()
            raise

    @staticmethod
    def _settings_refused(reason: str) -> tuple[CommandOutcome, None]:
        return CommandOutcome("refused", "invalid_value", {"reason": reason}), None

    @staticmethod
    def _settings_enabled(outcome: CommandOutcome) -> bool:
        result = outcome.result
        if outcome.outcome != "applied" or not isinstance(result, dict):
            return False
        settings = result.get("settings")
        status = result.get("status")
        return (
            result.get("ok") is True
            and isinstance(status, str)
            and status in {"saved", "saved-apply-pending", "no-op"}
            and isinstance(settings, dict)
            and settings.get("dashboard_entity_learning") is True
        )

    def _current(self, slot: _Entry) -> bool:
        return (
            not self._stopped
            and self._selects(slot.entry.entry_id)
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
        if session is not None and status is None:
            # A held renderer has no document observer yet. The handover owns
            # the separate authenticated, scan-independent first-intent READ.
            prepared = await async_prepare_panel_handover(self._hass, entry_id)
            if self._current(slot) and prepared.status == "prepared":
                slot.handover_required = False
                return prepared
            return (
                prepared
                if self._current(slot)
                else PanelHandoverPreparation(
                    entry_id, "unavailable", "entry_unavailable"
                )
            )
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
        if applied["authority"] == "manual" or (
            applied["authority"] == "server" and applied["stream"] != "filtered"
        ):
            return PanelHandoverPreparation(
                entry_id, "unavailable", "target_not_commandable"
            )
        if session is not None and slot.publisher.release_confirmed(session):
            # A release can finish after its original caller stopped waiting.
            slot.handover_required = True
        if slot.handover_required and applied["authority"] != "panel":
            return PanelHandoverPreparation(
                entry_id, "unavailable", "native_handover_status_required"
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
        if prepared.status == "prepared":
            slot.handover_required = False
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
                if slot.settings is not None:
                    await asyncio.shield(slot.settings)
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

    async def async_detach(
        self,
        entry_id: str,
        *,
        forget: bool = False,
        entry: ConfigEntry | None = None,
    ) -> None:
        """Stop entry work and join it before unload/removal returns."""
        slot = self._entries.get(entry_id)
        registered = self._hass.config_entries.async_get_entry(entry_id)
        if entry is not None and (
            entry.entry_id != entry_id
            or (slot is not None and slot.entry is not entry)
            or (registered is not None and registered is not entry)
        ):
            return
        if slot is not None:
            self._detach(slot)
        if (closing := self._closing.get(entry_id)) is not None:
            await asyncio.shield(closing)
        if forget:
            registered = self._hass.config_entries.async_get_entry(entry_id)
            if entry is not None and (
                entry_id in self._entries
                or (registered is not None and registered is not entry)
            ):
                return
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
def async_setup_filter_runtime(
    hass: HomeAssistant,
    *,
    enabled: bool = False,
    enrolled: frozenset[str] | None = frozenset(),
) -> EntityFilterRuntime:
    """Create the owner once; ``enrolled=None`` enrolls every panel entry."""
    domain = hass.data.setdefault(DOMAIN, {})
    owner = async_get_filter_runtime(hass)
    if owner is None:
        owner = EntityFilterRuntime(hass, enabled=enabled, enrolled=enrolled)
        domain[DATA_FILTER_RUNTIME] = owner
    return owner


@callback
def async_select_filter_runtime(
    hass: HomeAssistant, *, entry_ids: frozenset[str] = frozenset()
) -> EntityFilterRuntime:
    """Select existing panel entries on the current runtime without replacing it."""
    owner = async_get_filter_runtime(hass)
    if owner is None or owner._stopped:
        raise RuntimeError("Filter runtime unavailable")
    selected = frozenset(entry_ids)
    entries: list[ConfigEntry] = []
    for entry_id in selected:
        entry = (
            hass.config_entries.async_get_entry(entry_id)
            if isinstance(entry_id, str)
            else None
        )
        if entry is None or entry.domain != DOMAIN:
            raise ValueError("Filter selection requires existing panel entries")
        entries.append(entry)
    owner._selected = selected
    for slot in tuple(owner._entries.values()):
        if not owner._selects(slot.entry.entry_id):
            owner._detach(slot)
    for entry in entries:
        owner.attach(entry)
    return owner
