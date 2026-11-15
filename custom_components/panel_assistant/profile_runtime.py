"""Own profile following and discovery for the integration's lifetime."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Final

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, callback

from .const import DOMAIN
from .device_profiles import async_get_profile_library
from .profile_convergence import DATA_PROFILE_CONVERGENCE, ProfileConvergence
from .profile_discovery_runtime import ProfileDiscoveryRuntime
from .profile_library import ProfileLibrary

_LOGGER = logging.getLogger(__name__)
DATA_PROFILE_RUNTIME: Final = "profile_runtime"


class ProfileRuntime:
    """Connect committed library changes to one pair of runtime owners."""

    def __init__(self, hass: HomeAssistant, library: ProfileLibrary) -> None:
        self._hass = hass
        self._library = library
        self._worker = ProfileConvergence(hass, library)
        self._discovery = ProfileDiscoveryRuntime(hass)
        self._start_lock = asyncio.Lock()
        self._started = False
        self._stopped = False
        self._dirty = False
        self._task: asyncio.Task[None] | None = None
        self._unsubscribe: Callable[[], None] | None = None
        self._unsubscribe_stop: Callable[[], None] | None = None

    async def async_start(self) -> None:
        """Start once, retaining changes committed while startup awaits IO."""
        async with self._start_lock:
            if self._started or self._stopped:
                return
            self._unsubscribe = self._library.async_listen(self.changed)
            self._unsubscribe_stop = self._hass.bus.async_listen_once(
                EVENT_HOMEASSISTANT_STOP, self.async_stop
            )
            self._hass.data[DOMAIN][DATA_PROFILE_CONVERGENCE] = self._worker
            try:
                await self._discovery.async_start(self._library.discovery_documents())
                if self._stopped:
                    # A shutdown callback can run while startup awaits IO.
                    return  # type: ignore[unreachable]
                await self._worker.async_start()
                self._started = True
                if self._dirty:
                    self._queue_discovery()
            except BaseException:
                await self.async_stop()
                raise

    @callback
    def changed(self) -> None:
        """Schedule effects only after the library publishes a durable commit."""
        if self._stopped:
            return
        self._dirty = True
        if self._started:
            self._worker.changed()
            self._queue_discovery()

    @callback
    def _queue_discovery(self) -> None:
        if self._task is None and not self._stopped:
            self._task = self._hass.async_create_background_task(
                self._async_reconcile(),
                f"{DOMAIN} current profile discovery rules",
                eager_start=False,
            )

    async def _async_reconcile(self) -> None:
        try:
            while self._dirty and not self._stopped:
                self._dirty = False
                # Read here, not in the notification: rapid saves coalesce to
                # the newest committed snapshot, with one reconciliation in flight.
                documents = self._library.discovery_documents()
                try:
                    await self._discovery.async_reconcile(documents)
                except Exception:
                    _LOGGER.exception("Could not refresh profile discovery rules")
        finally:
            self._task = None

    async def async_stop(self, event: Event | None = None) -> None:
        """Remove notifications and await only the tasks owned by this runtime."""
        if self._stopped:
            return
        self._stopped = True
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        if self._unsubscribe_stop is not None:
            # The one-shot event wrapper removes itself before invoking us.
            if event is None:
                self._unsubscribe_stop()
            self._unsubscribe_stop = None
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        try:
            await self._worker.async_stop()
        finally:
            await self._discovery.async_stop()
            domain = self._hass.data.get(DOMAIN, {})
            if domain.get(DATA_PROFILE_CONVERGENCE) is self._worker:
                domain.pop(DATA_PROFILE_CONVERGENCE)
            if domain.get(DATA_PROFILE_RUNTIME) is self:
                domain.pop(DATA_PROFILE_RUNTIME)


async def async_setup_profile_runtime(hass: HomeAssistant) -> ProfileRuntime:
    """Join the loaded library to following and discovery exactly once."""
    domain = hass.data.setdefault(DOMAIN, {})
    owner: ProfileRuntime | None = domain.get(DATA_PROFILE_RUNTIME)
    if owner is None:
        owner = ProfileRuntime(hass, await async_get_profile_library(hass))
        domain[DATA_PROFILE_RUNTIME] = owner
    await owner.async_start()
    return owner
