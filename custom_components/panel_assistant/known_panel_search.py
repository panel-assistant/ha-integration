"""Look for the panels other integrations know some time after Home Assistant starts.

Fully Kiosk, Shelly, ESPHome and the mobile app integration may already know a
wall panel. Opening Add integration always looks for them (`discovery.py`).
Unless the owner turned it off, this module also looks once in the background,
so their Discovered cards are waiting without anyone opening Add integration:

- never during startup: the search waits `START_DELAY` after Home Assistant has
  started, then until the event loop is idle (`BUSY_LAG_SECONDS`), checking
  again every `BUSY_RETRY` and giving up for this start after `BUSY_GIVE_UP`;
- one search per start, `CONCURRENCY` hosts at a time, each given at most the
  time the add-panel form gives it (`_MIGRATION_LOOKUP_SECONDS`);
- an address Panel Assistant already has an entry for is never contacted, and a
  card already offered or ignored is not raised again;
- stopped by Home Assistant stopping, by the last panel entry unloading, being
  removed or being disabled, and by the owner turning it off.

The search raises its cards through the same discovery step as Add integration,
so the two cannot disagree about what is offered.
"""

from __future__ import annotations

import asyncio
import logging
import statistics
from datetime import datetime, timedelta
from typing import Any, Final

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.config_entries import (
    SOURCE_INTEGRATION_DISCOVERY,
    ConfigEntryState,
    ConfigFlowContext,
)
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .discovery import (
    background_candidates,
    configured_entries_for_host,
    migration_lookup_seconds,
)
from .transport_sessions import async_sidebar_changed

_LOGGER = logging.getLogger(__name__)

DATA_KNOWN_PANEL_SEARCH: Final = "known_panel_search"
STORAGE_KEY: Final = f"{DOMAIN}.known_panel_search"
STORAGE_VERSION: Final = 1

# Only an owner who never chose follows this; a stored choice, on or off, wins.
DEFAULT_ENABLED: Final = True

# On production, the rate of state writes after `homeassistant_started` fell
# back within 1.5x its pre-restart baseline by minute 1 (median), minute 13
# (p90) and minute 15 (max) over the 25 restarts of 2026-11-05 to 2026-11-14.
# Fifteen minutes is past all of them; the busy test covers anything later.
START_DELAY: Final = 15 * 60
# The event loop counts as busy while a short sleep overshoots by this much
# (the median of `LAG_SAMPLES`). Idle dev Home Assistant on 2026-11-14, over
# the 18 minutes after a start in 10-second windows of 0.2 s sleeps: medians
# 0.9 to 7.3 ms, worst single sleep 42 ms. Production records no loop lag.
BUSY_LAG_SECONDS: Final = 0.05
LAG_SAMPLES: Final = 5
LAG_SAMPLE_SECONDS: Final = 0.2
BUSY_RETRY: Final = 60
BUSY_GIVE_UP: Final = 60 * 60
# The add-panel form checks every candidate at once; in the background a few
# at a time is enough and keeps the burst of connections small.
CONCURRENCY: Final = 4
# Marks the flows this search starts, in their context.
_MARK: Final = "known_panel_search"


async def async_loop_lag() -> float:
    """The median overshoot, in seconds, of a few short sleeps."""
    loop = asyncio.get_running_loop()
    lags = []
    for _ in range(LAG_SAMPLES):
        begun = loop.time()
        await asyncio.sleep(LAG_SAMPLE_SECONDS)
        lags.append(max(0.0, loop.time() - begun - LAG_SAMPLE_SECONDS))
    return statistics.median(lags)


class KnownPanelSearch:
    """The owner's choice, and the one background search of this start."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._chosen: bool | None = None
        self._started_at: datetime | None = None
        self._timer: CALLBACK_TYPE | None = None
        self._task: asyncio.Task[None] | None = None
        self._busy_since: datetime | None = None
        self._done = False
        self._stopping = False
        # Moved on by every stop, so a busy test under way when it came finds
        # its turn gone and neither searches nor tries again.
        self._turn = 0

    @property
    def enabled(self) -> bool:
        """Whether the background search runs: the owner's choice, or the default."""
        return DEFAULT_ENABLED if self._chosen is None else self._chosen

    async def async_load(self) -> None:
        """Read the owner's choice, and arm the search for when Core has started."""
        stored = await self._store.async_load()
        if isinstance(stored, dict) and isinstance(stored.get("enabled"), bool):
            self._chosen = stored["enabled"]
        self._hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._async_stop)
        async_at_started(self._hass, self._async_started)

    async def async_set_enabled(self, enabled: bool) -> None:
        """Save the owner's choice; turning it off stops a search under way.

        A save that raises (Core 2027.1 on) changes nothing: the owner sees it.
        """
        await self._store.async_save({"enabled": enabled})
        self._chosen = enabled
        if enabled:
            self.arm()
        else:
            self.stop()
        async_sidebar_changed(self._hass, "search")

    async def _async_started(self, _hass: HomeAssistant) -> None:
        self._started_at = dt_util.utcnow()
        self.arm()

    @callback
    def arm(self) -> None:
        """Schedule this start's search, unless it ran, runs or is scheduled.

        The delay counts from when Core started, so a panel entry reloaded
        within it neither restarts nor skips the wait.
        """
        if (
            not self.enabled
            or self._done
            or self._stopping
            or self._started_at is None
            or self._timer is not None
            or self._task is not None
        ):
            return
        remaining = (
            self._started_at + timedelta(seconds=START_DELAY) - dt_util.utcnow()
        ).total_seconds()
        self._timer = async_call_later(self._hass, max(0.0, remaining), self._check)

    @callback
    def stop(self) -> None:
        """Cancel the wait or the search; a later `arm` may schedule it again."""
        self._turn += 1
        if self._timer is not None:
            self._timer()
            self._timer = None
        if self._task is not None:
            self._task.cancel()
            self._task = None
        self._busy_since = None

    @callback
    def entry_unloaded(self, entry_id: str) -> None:
        """Stop once no other panel entry is loaded: Panel Assistant is going away.

        A reload sets its entry up again, which arms the search once more.
        """
        if not any(
            entry.state is ConfigEntryState.LOADED and entry.entry_id != entry_id
            for entry in self._hass.config_entries.async_entries(DOMAIN)
        ):
            self.stop()

    async def _async_stop(self, _event: Event) -> None:
        self._stopping = True
        self.stop()

    async def _check(self, _now: datetime) -> None:
        """Search now if the loop is idle; otherwise look again shortly."""
        self._timer = None
        if not self.enabled or self._stopping:
            return
        turn = self._turn
        lag = await async_loop_lag()
        if (
            turn != self._turn
            or self._timer is not None
            or self._task is not None
            or self._stopping
            # A panel that never loaded has no unload to stop the search. One added
            # or enabled later arms it again.
            or not self._hass.config_entries.async_entries(
                DOMAIN, include_ignore=False, include_disabled=False
            )
        ):
            return
        now = dt_util.utcnow()
        if lag > BUSY_LAG_SECONDS:
            if self._busy_since is None:
                self._busy_since = now
            if (now - self._busy_since).total_seconds() >= BUSY_GIVE_UP:
                _LOGGER.debug(
                    "Not looking for panels other integrations know: Home"
                    " Assistant stayed busy (loop lag %.3f s)",
                    lag,
                )
                self._done = True
                return
            _LOGGER.debug("Home Assistant is busy (loop lag %.3f s): waiting", lag)
            self._timer = async_call_later(self._hass, BUSY_RETRY, self._check)
            return
        _LOGGER.debug(
            "Loop lag %.3f s: looking for panels other integrations know", lag
        )
        self._busy_since = None
        self._task = self._hass.async_create_background_task(
            self._async_search(), f"{DOMAIN} known panel search"
        )

    async def _async_search(self) -> None:
        try:
            limit = asyncio.Semaphore(CONCURRENCY)
            candidates = background_candidates(self._hass)
            _LOGGER.debug(
                "Looking at the addresses other integrations know: %s",
                ", ".join(candidate["address"] for candidate in candidates) or "none",
            )
            await asyncio.gather(
                *(self._async_offer(limit, candidate) for candidate in candidates)
            )
            self._done = True
        finally:
            if self._task is asyncio.current_task():
                self._task = None

    async def _async_offer(
        self, limit: asyncio.Semaphore, candidate: dict[str, Any]
    ) -> None:
        """Raise one candidate's card through the discovery step, within its time."""
        async with limit:
            # An owner may have added this address while it waited its turn.
            if configured_entries_for_host(self._hass, candidate["address"]):
                return
            try:
                async with asyncio.timeout(migration_lookup_seconds()):
                    result = await self._hass.config_entries.flow.async_init(
                        DOMAIN,
                        context=_context(),
                        data=candidate,
                    )
                _LOGGER.debug(
                    "%s: %s",
                    candidate["address"],
                    result.get("reason") or result.get("step_id"),
                )
            except TimeoutError:
                _LOGGER.debug("No answer in time from %s", candidate["address"])
            except Exception:
                _LOGGER.debug("Could not check %s", candidate["address"], exc_info=True)
            finally:
                # Also when cancelled: nothing awaits in between.
                self._abandon(candidate)

    @callback
    def _abandon(self, candidate: dict[str, Any]) -> None:
        """Remove our flow if a cut-short step left it with no result to show.

        Only a flow this search started is touched, never one Add integration
        started for the same panel.
        """
        flows = self._hass.config_entries.flow
        for flow in flows.async_progress_by_handler(
            DOMAIN,
            include_uninitialized=True,
            match_context={"unique_id": candidate["key"], _MARK: True},
        ):
            if flow.get("step_id") is None:
                flows.async_abort(flow["flow_id"])


def _context() -> ConfigFlowContext:
    """A discovery flow's context, marked as this search's own."""
    context = ConfigFlowContext(source=SOURCE_INTEGRATION_DISCOVERY)
    context[_MARK] = True  # type: ignore[typeddict-unknown-key]
    return context


@callback
def async_get_known_panel_search(hass: HomeAssistant) -> KnownPanelSearch | None:
    """This start's search, once Panel Assistant is set up."""
    search = hass.data.get(DOMAIN, {}).get(DATA_KNOWN_PANEL_SEARCH)
    return search if isinstance(search, KnownPanelSearch) else None


async def async_setup_known_panel_search(hass: HomeAssistant) -> None:
    """Load the owner's choice, arm the search and register its settings."""
    if async_get_known_panel_search(hass) is not None:
        return
    search = KnownPanelSearch(hass)
    hass.data.setdefault(DOMAIN, {})[DATA_KNOWN_PANEL_SEARCH] = search
    await search.async_load()
    websocket_api.async_register_command(hass, ws_known_panel_search)
    websocket_api.async_register_command(hass, ws_known_panel_search_set)


def _view(search: KnownPanelSearch) -> dict[str, Any]:
    return {"enabled": search.enabled, "default": DEFAULT_ENABLED}


@require_admin
@websocket_command({vol.Required("type"): f"{DOMAIN}/known_panel_search"})
@callback
def ws_known_panel_search(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Whether the background search for panels other integrations know is on."""
    search = async_get_known_panel_search(hass)
    assert search is not None
    connection.send_result(msg["id"], _view(search))


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/known_panel_search/set",
        vol.Required("enabled"): bool,
    }
)
@async_response
async def ws_known_panel_search_set(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Turn the background search on or off."""
    search = async_get_known_panel_search(hass)
    assert search is not None
    await search.async_set_enabled(msg["enabled"])
    connection.send_result(msg["id"], _view(search))
