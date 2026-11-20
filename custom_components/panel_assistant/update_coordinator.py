"""Local operation recovery for configured Panel Assistant updates."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from . import transport_sessions
from .client import (
    CannotConnectError,
    HaPaneldClient,
    HaPaneldError,
    InvalidResponseError,
    PanelAddress,
    PanelInstallStatus,
)
from .const import DEFAULT_SCAN_INTERVAL, DOMAIN
from .identity import accept_health
from .session_carrier import CARRIED_BY_SESSION, SessionFirst

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _RestoreOwner:
    """The immutable entry/address context that supplied an observation."""

    entry: ConfigEntry
    address: PanelAddress
    data: object = field(repr=False)
    identity: str | None
    session: transport_sessions.PanelSession | None = field(
        default=None, repr=False, compare=False
    )

    def current(self, hass: HomeAssistant, client: HaPaneldClient) -> bool:
        """Even moving away and back retires the old entry data/address objects."""
        return (
            hass.config_entries.async_get_entry(self.entry.entry_id) is self.entry
            and client.address is self.address
            and self.address.stored_value == self.entry.data[CONF_ADDRESS]
            and self.entry.data is self.data
            and self.entry.unique_id == self.identity
        )


class RestoreStatusOrder:
    """One status sample at a time for a panel's current loaded entry."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._latest = 0

    @asynccontextmanager
    async def sample(self) -> AsyncIterator[int]:
        # Native manage reads run on independent workers. Dispatch order alone
        # does not order their samples, so wait for each response before the next.
        async with self._lock:
            self._latest += 1
            yield self._latest

    def current(self, sequence: int) -> bool:
        """The sample is still most recent, including a sample in flight."""
        return sequence == self._latest


@dataclass(frozen=True, slots=True)
class PanelUpdateSnapshot:
    """One local operation-status observation, without a release lookup."""

    operation: PanelInstallStatus | None
    error: str | None
    _restore_owner: _RestoreOwner | None = field(default=None, repr=False)
    _restore_session: transport_sessions.PanelSession | None = field(
        default=None, repr=False, compare=False
    )
    _restore_via_session: bool = field(default=False, repr=False, compare=False)
    _restore_sequence: int = field(default=0, repr=False, compare=False)


class PanelUpdateCoordinator(DataUpdateCoordinator[PanelUpdateSnapshot]):
    """Follow only the panel's local destructive-operation state."""

    def __init__(
        self, hass: HomeAssistant, client: HaPaneldClient, entry_id: str | None = None
    ) -> None:
        """Initialize a local-only companion to the health coordinator."""
        super().__init__(
            hass,
            logger=_LOGGER,
            config_entry=(
                hass.config_entries.async_get_entry(entry_id) if entry_id else None
            ),
            name=f"{DOMAIN}_update",
            update_interval=DEFAULT_SCAN_INTERVAL,
        )
        self.client = client
        self._entry_id = entry_id
        self.restore_status_order = RestoreStatusOrder()

    def _panel(self) -> HaPaneldClient | SessionFirst:
        """Reads go over the panel's session first, its address as the fallback."""
        if self._entry_id is None:
            return self.client
        return SessionFirst(self.hass, self._entry_id, lambda: self.client)

    @property
    def restore_snapshot(self) -> PanelUpdateSnapshot | None:
        """Only the current runtime owner may use admitted data for a Repair."""
        snapshot = self.data
        if snapshot is None or (owner := snapshot._restore_owner) is None:
            return None
        runtime = getattr(owner.entry, "runtime_data", None)
        if (
            runtime is None
            or runtime.update_coordinator is not self
            or runtime.coordinator.identity_mismatch
            or not owner.current(self.hass, self.client)
            or not self.restore_status_order.current(snapshot._restore_sequence)
            or snapshot._restore_session is not self._restore_session()
        ):
            return None
        return snapshot

    async def _async_restore_owner(
        self, entry_id: str, *, http_only: bool = False
    ) -> _RestoreOwner | None:
        """Admit fresh health and record the connection that supplied it."""
        entry = self.hass.config_entries.async_get_entry(entry_id)
        if entry is None:
            return None
        owner = _RestoreOwner(entry, self.client.address, entry.data, entry.unique_id)
        runtime = getattr(entry, "runtime_data", None)
        if runtime is not None and runtime.update_coordinator is not self:
            return None
        panel = self.client if http_only else self._panel()
        session = self._restore_session()
        try:
            health = await panel.async_get_health()
        except HaPaneldError:
            return None
        except Exception:  # A failed identity proof must not fail entry setup.
            _LOGGER.debug("Health for the restore Repair owner failed", exc_info=True)
            return None
        via_session = (
            isinstance(panel, SessionFirst) and panel.carried_by == CARRIED_BY_SESSION
        )
        if (
            not owner.current(self.hass, self.client)
            or (session is not None and session is not self._restore_session())
            or (session is not None and health.discovery_id != session.did)
            or getattr(entry, "runtime_data", None) is not runtime
            or not health.installation_identity
            or health.discovery_id is None
            or not accept_health(self.hass, entry, health)
        ):
            return None
        # Admission may adopt an installation identity; bind its accepted state.
        return _RestoreOwner(
            entry,
            self.client.address,
            entry.data,
            entry.unique_id,
            session=session if via_session else None,
        )

    async def _async_update_data(self) -> PanelUpdateSnapshot:
        """Keep progress separate from the identity proof required by Repairs."""
        if self._entry_id is None:
            return await self._async_operation()
        # Keep the order through health admission. A legacy ambiguous reply
        # must not let capture overtake an observed interruption. The refresh
        # publishes this snapshot to its Repair listener without another await.
        async with self.restore_status_order.sample() as sequence:
            owner, snapshot = await asyncio.gather(
                self._async_restore_owner(self._entry_id), self._async_operation()
            )
            if owner is not None and snapshot.operation is not None:
                status_session = (
                    snapshot._restore_session if snapshot._restore_via_session else None
                )
                if (
                    snapshot._restore_via_session
                    and owner.session is not status_session
                ):
                    owner = None
                elif status_session is None and owner.session is not None:
                    # Native health cannot identify the HTTP status endpoint.
                    owner = (
                        await self._async_restore_owner(self._entry_id, http_only=True)
                        if owner.current(self.hass, self.client)
                        else None
                    )
            return replace(snapshot, _restore_owner=owner, _restore_sequence=sequence)

    def _restore_session(self) -> transport_sessions.PanelSession | None:
        if self._entry_id is None:
            return None
        return transport_sessions.async_get_sessions(self.hass).get(self._entry_id)

    async def _async_operation(self) -> PanelUpdateSnapshot:
        """Keep an unavailable local progress endpoint out of normal entry setup."""
        session = self._restore_session()
        panel = self._panel()
        try:
            operation = await panel.async_get_panel_install_status()
        except CannotConnectError:
            return PanelUpdateSnapshot(operation=None, error="unavailable")
        except InvalidResponseError:
            return PanelUpdateSnapshot(operation=None, error="invalid_response")
        return PanelUpdateSnapshot(
            operation=operation,
            error=None,
            _restore_session=session,
            _restore_via_session=(
                isinstance(panel, SessionFirst)
                and panel.carried_by == CARRIED_BY_SESSION
            ),
        )
