"""Update every panel automatically when Panel Assistant offers a newer app.

One All panels System setting, kept by Panel Assistant alone: the panels never
see it, so unlike the other System settings no panel can keep its own value.
While it is on, Panel Assistant installs each panel's offered app release
through that panel's own update entity, by the ``update.install`` service that
Update all also calls:

- one panel at a time, in name order;
- each panel is read just before its install, so one that has started running
  the release since its last poll is not sent it again;
- a panel that is offline is installed when it comes back, since its entity's
  state changes then and that starts a pass;
- only the app build this Panel Assistant release declares
  (``const.PAIRED_APP``, set by the release that pairs the two), so the
  binding comes with the Panel Assistant update itself, never from when the
  release catalogue was read or from a version number an app-only release
  might share. Any other app release, a WebView-only offer and a test build
  from the build feed stay for the owner; a Panel Assistant release that
  declares no app installs nothing. A panel that missed that build gets it
  even when a newer release of the app alone is also offered, so it catches
  up to the rest of the fleet;
- the release chosen is pinned through the install, as the Repair's Try again
  pins it, so an offer refreshed in between cannot change what is installed;
- a version the owner skipped is installed anyway: with ``auto_update`` on,
  Home Assistant no longer lets the owner clear a skip;
- a failed install leaves the panel's one failed-update Repair, and Panel
  Assistant does not try that panel again while it stands; its Try again is
  the retry. A target that failed without a Repair is tried again after
  ``RETRY_AFTER``, once the panel has been offline, or when the offer changes.
  A panel whose connection went before it answered the read is asked again over
  its next one, at most once per ``RETRY_AFTER``.
- a panel that was sent a build and has not shown it runs it stops the pass
  for that build on every panel: one that leaves the app unable to start is
  not installed on the rest. The saved update report is what says so, so it
  holds across a restart or a reload; the panel showing its dashboard on the
  build or finishing an update to a newer one, a retry that succeeds, the owner
  clearing the Repair or removing the panel, or a different declared build ends
  it. A panel that was offline, or refused before anything was sent, stops
  nobody.

While the setting is on the update entities report ``auto_update``. Home
Assistant uses it only to refuse Skip; it still lists a pending update, so the
updates leave Settings > Updates only because they are installed promptly.

Default: on for a new install, known positively: every panel was added after
this Panel Assistant code was first imported in this Home Assistant run, which
is before any panel of a new install can exist. An install with any panel added
earlier keeps manual updates until the owner turns it on. The choice is saved
when it is first made, with a panel to judge by, so it never changes later.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any, Final

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.config_entries import (
    SIGNAL_CONFIG_ENTRY_CHANGED,
    ConfigEntry,
    ConfigEntryChange,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    EVENT_HOMEASSISTANT_STOP,
    STATE_UNAVAILABLE,
)
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
)
from homeassistant.helpers.storage import Store

from .const import DOMAIN, LOADED_AT
from .failure_store import async_unproven_app_builds
from .issue_ids import adb_authorization_issue_id, panel_failure_issue_id
from .runtime import DATA_PANEL_UPDATES, async_get_panel_updates
from .transport_sessions import (
    SIDEBAR_SESSION,
    SIGNAL_SIDEBAR,
    PanelSession,
    async_get_sessions,
    async_sidebar_changed,
)
from .update_offer import stable_retry_artifact

if TYPE_CHECKING:
    from .release import ReleaseArtifact
    from .renderer_order import RendererChoice
    from .saved_updates import UnprovenAppBuild
    from .update import HaPaneldUpdateEntity

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY: Final = f"{DOMAIN}.panel_updates"
STORAGE_VERSION: Final = 1
# What a new install starts with.
DEFAULT_NEW_INSTALL: Final = True
# A target that failed without leaving a Repair is tried again after this:
# the update entity's own route refresh interval (update._ROUTE_REFRESH_INTERVAL).
RETRY_AFTER: Final = 10 * 60


class PanelUpdates:
    """The owner's choice and the one pass that installs panels in turn."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._enabled = False
        self._decided = False
        # One choice is saved and shown at a time, so what is shown is what
        # was saved: a save that fails changes nothing, and requests that
        # overlap are shown in the order they were saved.
        self._choosing = asyncio.Lock()
        # entry id -> the panel's update entity, while it is added.
        self._entities: dict[str, HaPaneldUpdateEntity] = {}
        # entry id -> (target, when) of the last automatic attempt.
        self._attempted: dict[str, tuple[str, float]] = {}
        # entry id -> the connection its last read began on, if it got no answer.
        self._unanswered: dict[str, PanelSession | None] = {}
        # entry id -> when it was last asked again for that reason.
        self._asked_again: dict[str, float] = {}
        self._task: asyncio.Task[None] | None = None
        self._again = False
        # entry id -> the wake for its retry after RETRY_AFTER.
        self._timers: dict[str, Callable[[], None]] = {}
        # The state listener on the panels' update entities, while it is on.
        self._unlisten: Callable[[], None] | None = None
        self._stopping = False
        # App builds some panel was sent and has not shown it runs, as the
        # running pass last read them.
        self._unproven: dict[UnprovenAppBuild, dict[str, str]] = {}
        self._unlisten_signals: list[Callable[[], None]] = []

    @property
    def enabled(self) -> bool:
        """Whether panels are updated automatically."""
        return self._enabled

    async def async_load(self) -> None:
        """Read the choice; at the first load decide it once and save it."""
        self._hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._stop)
        self._hass.bus.async_listen(
            ir.EVENT_REPAIRS_ISSUE_REGISTRY_UPDATED, self._repair_changed
        )
        self._unlisten_signals = [
            async_dispatcher_connect(
                self._hass, SIGNAL_CONFIG_ENTRY_CHANGED, self._entry_changed
            ),
            async_dispatcher_connect(self._hass, SIGNAL_SIDEBAR, self._sidebar_changed),
        ]
        stored = await self._store.async_load()
        if isinstance(stored, dict) and isinstance(stored.get("enabled"), bool):
            self._enabled = stored["enabled"]
            self._decided = True
        else:
            await self._async_decide()

    async def _async_decide(self) -> None:
        """Make the first choice once there is a panel to judge by, and save it."""
        async with self._choosing:
            entries = self._hass.config_entries.async_entries(DOMAIN)
            # The owner may have chosen while this waited.
            if self._decided or not entries:
                return
            fresh = all(entry.created_at.timestamp() >= LOADED_AT for entry in entries)
            try:
                await self._async_choose(DEFAULT_NEW_INSTALL and fresh)
            except Exception:
                # Nothing changed, so it stays undecided and off; the next
                # panel to arrive, or the next start, decides it again.
                _LOGGER.warning(
                    "Could not save whether to update panels automatically",
                    exc_info=True,
                )

    async def async_set_enabled(self, enabled: bool) -> None:
        """Save the owner's choice and show it on every panel's update."""
        async with self._choosing:
            await self._async_choose(enabled)
        async_sidebar_changed(self._hass, "system")

    async def _async_choose(self, enabled: bool) -> None:
        """Save the choice, then follow it; a save that raises changes nothing."""
        await self._store.async_save({"enabled": enabled})
        self._enabled = enabled
        self._decided = True
        for entity in list(self._entities.values()):
            entity.set_auto_update(enabled)
        self.poke()

    def offered_choice(self, entry_id: str) -> RendererChoice | None:
        """Return the active entity's update choice, if one is available."""
        entity = self._entities.get(entry_id)
        return entity.offered_choice() if entity else None

    @callback
    def in_progress(self, entry_id: str) -> bool:
        """Return whether a panel update is still being observed."""
        entity = self._entities.get(entry_id)
        return entity is not None and entity.in_progress

    @callback
    def add(self, entry_id: str, entity: HaPaneldUpdateEntity) -> None:
        """A panel's update entity was added."""
        self._entities[entry_id] = entity
        entity.set_auto_update(self._enabled, write=False)
        if not self._decided:
            self._hass.async_create_task(self._async_decide())
        self._listen()
        self.poke()

    @callback
    def remove(self, entry_id: str, entity: HaPaneldUpdateEntity) -> None:
        """A panel's update entity was removed."""
        if self._entities.get(entry_id) is entity:
            del self._entities[entry_id]
            # Core before 2026.11 renames an entity by removing it and adding
            # it again; its registry entry already has the new entity ID. The
            # panel's pending retry stays for when it is back, unless the same
            # update disabled it, which removes it for good.
            entry = entity.registry_entry
            renaming = (
                entry is not None
                and not entry.disabled
                and entry.entity_id != entity.entity_id
            )
            if not renaming and (wake := self._timers.pop(entry_id, None)) is not None:
                wake()
            self._listen()

    @callback
    def _repair_changed(self, event: Event[ir.EventIssueRegistryUpdatedData]) -> None:
        # A panel whose Repair is gone is due again, and its retry may have come
        # and gone while the Repair stood, or been lost in a restart.
        if event.data["domain"] == DOMAIN and event.data["action"] == "remove":
            self.poke()

    @callback
    def _entry_changed(self, change: ConfigEntryChange, entry: ConfigEntry) -> None:
        if change is ConfigEntryChange.REMOVED and entry.domain == DOMAIN:
            self._unanswered.pop(entry.entry_id, None)
            self._asked_again.pop(entry.entry_id, None)
            self.poke()

    @callback
    def renamed(self, entry_id: str, entity: HaPaneldUpdateEntity) -> None:
        """A panel's update entity kept its place under a new entity ID."""
        if self._entities.get(entry_id) is entity:
            self._listen()

    @callback
    def _listen(self) -> None:
        """Follow the panels' update entities only, never every state change."""
        if self._unlisten is not None:
            self._unlisten()
            self._unlisten = None
        entity_ids = [e.entity_id for e in self._entities.values() if e.entity_id]
        if not self._stopping and entity_ids:
            self._unlisten = async_track_state_change_event(
                self._hass, entity_ids, self._state_changed
            )

    @callback
    def _state_changed(self, event: Event[Any]) -> None:
        old, new = event.data.get("old_state"), event.data.get("new_state")
        if (
            old is not None
            and new is not None
            and old.state == STATE_UNAVAILABLE
            and new.state != STATE_UNAVAILABLE
        ):
            # Back from offline: a target that failed may be tried again.
            for entry_id, entity in self._entities.items():
                if entity.entity_id == new.entity_id:
                    self._attempted.pop(entry_id, None)
        self.poke()

    @callback
    def _sidebar_changed(self, entry_id: str | None, topic: str) -> None:
        if entry_id is not None and topic == SIDEBAR_SESSION:
            self._ask_again_if_reconnected(entry_id)

    @callback
    def _ask_again_if_reconnected(self, entry_id: str) -> None:
        """Look again at a panel whose read was lost with its connection.

        Its entities stay available through a short drop, so ``_state_changed``
        never hears of one. A panel whose every connection drops is left to its
        retry: it would keep the pass from the panels after it.
        """
        session = async_get_sessions(self._hass).get(entry_id)
        now = time.monotonic()
        asked = self._asked_again.get(entry_id)
        if (
            entry_id in self._unanswered
            and session is not None
            and session is not self._unanswered[entry_id]
            and (asked is None or now - asked >= RETRY_AFTER)
        ):
            self._asked_again[entry_id] = now
            del self._unanswered[entry_id]
            self._attempted.pop(entry_id, None)
            self.poke()

    @callback
    def poke(self) -> None:
        """Start a pass, or ask the running one to look again when it ends."""
        if not self._can_run():
            return
        if self._task is not None:
            self._again = True
            return
        # Whether a build is unproven is read by the pass itself, from disk.
        if self._next(held=False) is None:
            return
        self._task = self._hass.async_create_background_task(
            self._run(),
            "panel_assistant update every panel",
            # A panel that connects is ready before its hello is answered, and
            # drops what it is asked until then.
            eager_start=False,
        )

    def _repair_open(self, entry_id: str) -> bool:
        issues = ir.async_get(self._hass)
        return (
            issues.async_get_issue(DOMAIN, panel_failure_issue_id(f"update:{entry_id}"))
            is not None
            or issues.async_get_issue(DOMAIN, adb_authorization_issue_id(entry_id))
            is not None
        )

    async def _async_unproven_holders(
        self, *, settled_only: bool = False
    ) -> dict[UnprovenAppBuild, dict[str, str]]:
        """Snapshot which panels received each still-unanswered build."""
        found: dict[UnprovenAppBuild, dict[str, str]] = {}
        entries = self._hass.config_entries.async_entries(DOMAIN)
        reports = await async_unproven_app_builds(
            self._hass,
            (entry.entry_id for entry in entries),
            settled_only=settled_only,
        )
        for entry_id, builds in reports.items():
            if (
                entry := self._hass.config_entries.async_get_entry(entry_id)
            ) is not None:
                for build in builds:
                    found.setdefault(build, {})[entry_id] = entry.title
        return found

    async def _async_read_unproven(self) -> None:
        found = await self._async_unproven_holders()
        for build, panels in found.items():
            if build not in self._unproven:
                _LOGGER.warning(
                    "Automatic panel updates to %s are stopped: %s was sent it "
                    "and has not come back on it. Use that panel's Repair to "
                    "try again or clear it",
                    build.version,
                    ", ".join(panels.values()),
                )
        self._unproven = found

    @staticmethod
    def _matching_holders(
        holds: dict[UnprovenAppBuild, dict[str, str]],
        target: str,
        artifact: ReleaseArtifact,
    ) -> dict[str, str]:
        return {
            entry_id: panel
            for build, panels in holds.items()
            if build.matches(target, artifact)
            for entry_id, panel in panels.items()
        }

    async def async_stopped_by_entries(self) -> dict[str, str]:
        """The panels actually blocking an automatic offer on another panel."""
        if not self._can_run():
            return {}
        # A delivery still in flight holds the others too, but it is not a
        # stop: nobody is told to act on it, whatever older Repair is open.
        holds = await self._async_unproven_holders(settled_only=True)
        if not holds or not self._can_run():
            return {}
        stopped_by: dict[str, str] = {}
        for _, entry_id, _, target, artifact in self._due():
            stopped_by.update(
                (holder_id, name)
                for holder_id, name in self._matching_holders(
                    holds, target, artifact
                ).items()
                if holder_id != entry_id
            )
        return stopped_by

    async def async_stopped_by(self) -> list[str]:
        """The panels actually holding a build back, sorted by name."""
        return sorted(
            set((await self.async_stopped_by_entries()).values()), key=str.casefold
        )

    def _next(
        self, *, held: bool = True
    ) -> tuple[str, HaPaneldUpdateEntity, str, ReleaseArtifact] | None:
        """The first panel, by name, with a newer app release to install now.

        With ``held``, a build some panel has not shown it runs is no one's.
        """
        due = [
            item
            for item in self._due()
            if not held or not self._matching_holders(self._unproven, item[3], item[4])
        ]
        if not due:
            return None
        _, entry_id, entity, target, artifact = min(due, key=lambda each: each[:2])
        return entry_id, entity, target, artifact

    def _due(
        self,
    ) -> Iterable[tuple[str, str, HaPaneldUpdateEntity, str, ReleaseArtifact]]:
        now = time.monotonic()
        for entry_id, entity in self._entities.items():
            offer = entity.auto_install_offer()
            if offer is None:
                continue
            target, artifact = offer
            if self._repair_open(entry_id):
                continue
            tried = self._attempted.get(entry_id)
            if (
                tried is not None
                and tried[0] == target
                and now - tried[1] < RETRY_AFTER
            ):
                continue
            yield entity.panel_name().casefold(), entry_id, entity, target, artifact

    async def _run(self) -> None:
        read: str | None = None
        try:
            while self._can_run():
                self._again = False
                await self._async_read_unproven()
                if not self._can_run():
                    break
                picked = self._next()
                if picked is None:
                    break
                entry_id, entity, target, artifact = picked
                if read != entry_id:
                    # The last poll can be older than what an update has shown
                    # since, and a Repair goes before the poll that proved its
                    # panel is published. Read it, then pick again.
                    self._unanswered.pop(entry_id, None)
                    session = async_get_sessions(self._hass).get(entry_id)
                    if await entity.async_read_panel():
                        read = entry_id
                    else:
                        read = None
                        self._attempted[entry_id] = (target, time.monotonic())
                        self._schedule_retry(entry_id)
                        self._unanswered[entry_id] = session
                        self._ask_again_if_reconnected(entry_id)
                    continue
                read = None
                self._attempted[entry_id] = (target, time.monotonic())
                # The install refuses (RetrySafetyHold) if the offer changed since.
                token = stable_retry_artifact.set((entry_id, artifact))
                try:
                    await self._hass.services.async_call(
                        "update",
                        "install",
                        {ATTR_ENTITY_ID: entity.entity_id},
                        blocking=True,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as err:
                    _LOGGER.info(
                        "Automatic update of %s to %s did not finish: %s",
                        entity.panel_name(),
                        target,
                        err,
                    )
                    self._schedule_retry(entry_id)
                finally:
                    stable_retry_artifact.reset(token)
        except Exception:
            # The saved reports could not be read: the next poke tries again.
            _LOGGER.exception("The check for automatic panel updates stopped early")
        finally:
            self._task = None
        if self._again:
            self.poke()

    def _can_run(self) -> bool:
        return self._enabled and not self._stopping

    def _schedule_retry(self, entry_id: str) -> None:
        """Wake for this panel when its retry is due; each panel has its own."""
        if self._stopping:
            return
        if (wake := self._timers.pop(entry_id, None)) is not None:
            wake()

        @callback
        def due(_now: Any) -> None:
            self._timers.pop(entry_id, None)
            self.poke()

        self._timers[entry_id] = async_call_later(self._hass, RETRY_AFTER, due)

    @callback
    def _stop(self, _event: Event[Any]) -> None:
        self._stopping = True
        while self._unlisten_signals:
            self._unlisten_signals.pop()()
        for wake in self._timers.values():
            wake()
        self._timers.clear()
        if self._unlisten is not None:
            self._unlisten()
            self._unlisten = None


async def async_setup_panel_updates(hass: HomeAssistant) -> None:
    """Load the choice and register its sidebar commands."""
    if async_get_panel_updates(hass) is not None:
        return
    updates = PanelUpdates(hass)
    hass.data.setdefault(DOMAIN, {})[DATA_PANEL_UPDATES] = updates
    await updates.async_load()
    websocket_api.async_register_command(hass, ws_panel_updates)
    websocket_api.async_register_command(hass, ws_panel_updates_set)


async def _async_view(updates: PanelUpdates) -> dict[str, Any]:
    """The setting, and the panels whose unanswered update stops the rest."""
    return {
        "enabled": updates.enabled,
        "stopped_by": await updates.async_stopped_by(),
    }


@require_admin
@websocket_command({vol.Required("type"): f"{DOMAIN}/panel_updates"})
@async_response
async def ws_panel_updates(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Whether every panel is updated automatically, and what stops it."""
    updates = async_get_panel_updates(hass)
    assert updates is not None
    connection.send_result(msg["id"], await _async_view(updates))


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/panel_updates/set",
        vol.Required("enabled"): bool,
    }
)
@async_response
async def ws_panel_updates_set(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Turn automatic panel updates on or off."""
    updates = async_get_panel_updates(hass)
    assert updates is not None
    await updates.async_set_enabled(msg["enabled"])
    connection.send_result(msg["id"], await _async_view(updates))
