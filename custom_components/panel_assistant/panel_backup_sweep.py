"""Take approval-free panel backups once a day, before Home Assistant backs up.

The sweep runs ``SWEEP_LEAD`` before Home Assistant's next scheduled automatic
backup, read from the backup integration's own "next scheduled automatic
backup" sensor, so Home Assistant's copy holds each eligible panel as it is
that day. With no backup scheduled it runs at ``FALLBACK_HOUR`` local time.
An archive identical to the panel's newest snapshot adds nothing to the store.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
)
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .panel_backup import TRIGGER_CHANGE, TRIGGER_SCHEDULED
from .panel_backup_reclaim import async_wake_reclaim
from .runtime import async_get_panel_backups
from .session_carrier import SessionCarrier

_LOGGER = logging.getLogger(__name__)

# Twelve panels backed up one after another, each within the backup timeout
# (120 s), is 24 minutes; half an hour covers it before Home Assistant starts.
SWEEP_LEAD: Final = timedelta(minutes=30)
FALLBACK_HOUR: Final = 4
_NEXT_BACKUP_SENSOR: Final = ("sensor", "backup", "next_scheduled_automatic_backup")
_NOW_MARGIN: Final = timedelta(seconds=1)
DATA_SWEEP: Final = "panel_backup_sweep"


# A burst of edits makes one backup, not one each: at most one change backup an
# hour per panel. The recorder shows at most 7.2 setting changes a week on any
# panel (2026-11-18), so this delays a backup, it never drops one.
CHANGE_SPACING: Final = timedelta(hours=1)

_Backup = Callable[[], Awaitable[tuple[bytes, str | None]]]


@dataclass(frozen=True, slots=True)
class _Target:
    entry_id: str
    backup: _Backup
    code: int | None
    fingerprint: str | None
    carrier: SessionCarrier | None = None


def next_sweep_time(
    now: datetime, next_backup: datetime | None, time_zone: str
) -> datetime:
    """When the sweep runs next, in UTC."""
    if next_backup is not None and next_backup > now:
        return max(next_backup - SWEEP_LEAD, now + _NOW_MARGIN)
    local = now.astimezone(ZoneInfo(time_zone))
    at = local.replace(hour=FALLBACK_HOUR, minute=0, second=0, microsecond=0)
    if at <= local:
        at += timedelta(days=1)
    return at.astimezone(now.tzinfo)


def next_home_assistant_backup(hass: HomeAssistant) -> datetime | None:
    """Home Assistant's next scheduled automatic backup, if one is scheduled."""
    entity_id = er.async_get(hass).async_get_entity_id(*_NEXT_BACKUP_SENSOR)
    state = hass.states.get(entity_id) if entity_id is not None else None
    if state is None:
        return None
    return dt_util.parse_datetime(state.state)


def _sweep_targets(hass: HomeAssistant) -> list[_Target]:
    """Set-up panels whose sessions can back up without approval."""
    targets = []
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        runtime = getattr(entry, "runtime_data", None)
        if runtime is None:
            continue
        carrier = SessionCarrier(hass, entry.entry_id)
        if not carrier.supports_unattended_backup:
            continue
        data = runtime.coordinator.data
        code = data.health.version_code if data is not None else None
        status = data.status if data is not None else None
        fingerprint = status.backup_fingerprint if status is not None else None
        targets.append(
            _Target(
                entry.entry_id,
                carrier.async_unattended_backup,
                code,
                fingerprint,
                carrier,
            )
        )
    return targets


async def async_sweep_panel_backups(hass: HomeAssistant) -> None:
    """Back up eligible panels in turn and log failures independently."""
    if (store := async_get_panel_backups(hass)) is None:
        return
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        async_wake_reclaim(hass, entry.entry_id)
    for target in _sweep_targets(hass):
        newest = store.snapshots(target.entry_id)[:1]
        if target.fingerprint is not None and [s.fingerprint for s in newest] == [
            target.fingerprint
        ]:
            # The panel says nothing a restore would put back has changed.
            await store.async_note(target.entry_id, "unchanged", newest[0].id)
            continue
        try:
            data, fingerprint = await target.backup()
            await store.async_add(
                target.entry_id,
                data,
                trigger=TRIGGER_SCHEDULED,
                version_code=target.code,
                fingerprint=fingerprint,
                reclaim_did=target.carrier.backup_did if target.carrier else None,
            )
        except Exception as err:  # one panel's failure never stops the sweep
            _LOGGER.info("Scheduled backup of %s failed: %r", target.entry_id, err)
            await store.async_note(target.entry_id, "failed", type(err).__name__)
    await store.async_prune()


class _Sweep:
    """The one pending sweep; moved whenever Home Assistant's schedule moves."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._cancel: CALLBACK_TYPE | None = None
        self._stopped = False
        # The Home Assistant backup the pending sweep is for, and the one the
        # last sweep was for: one sweep per backup, however long it stays upcoming.
        self._for_backup: datetime | None = None
        self._swept_backup: datetime | None = None

    @callback
    def schedule(self) -> None:
        # A sweep still running when Home Assistant stops must not schedule again.
        if self._stopped:
            return
        if self._cancel is not None:
            self._cancel()
        next_backup = next_home_assistant_backup(self._hass)
        if next_backup is not None and next_backup == self._swept_backup:
            # Already swept for it; the sensor moves on once Home Assistant backs up.
            next_backup = None
        self._for_backup = next_backup
        at = next_sweep_time(dt_util.utcnow(), next_backup, self._hass.config.time_zone)
        self._cancel = async_track_point_in_utc_time(self._hass, self._run, at)

    async def _run(self, _now: datetime) -> None:
        self._cancel = None
        self._swept_backup = self._for_backup
        try:
            await async_sweep_panel_backups(self._hass)
        except OSError as err:
            # The store refuses a save once Home Assistant stops; the next sweep prunes.
            if not self._stopped:
                raise
            _LOGGER.debug("Backup sweep ended as Home Assistant stopped: %s", err)
        finally:
            self.schedule()

    @callback
    def stop(self) -> None:
        self._stopped = True
        if self._cancel is not None:
            self._cancel()
            self._cancel = None


@callback
def async_setup_panel_backup_sweep(hass: HomeAssistant) -> None:
    """Schedule the daily sweep once Home Assistant has started."""
    async_follow_backup_schedule(hass)


@callback
def async_follow_backup_schedule(hass: HomeAssistant) -> CALLBACK_TYPE:
    """Schedule the daily sweep and follow Home Assistant's backup schedule."""
    sweep = _Sweep(hass)
    sweep.schedule()
    hass.data.setdefault(DOMAIN, {})[DATA_SWEEP] = sweep

    @callback
    def _moved(event: Event[EventStateChangedData]) -> None:
        sweep.schedule()

    entity_id = er.async_get(hass).async_get_entity_id(*_NEXT_BACKUP_SENSOR)
    unfollow = (
        async_track_state_change_event(hass, entity_id, _moved)
        if entity_id is not None
        else None
    )

    @callback
    def _stop(_event: Event | None = None) -> None:
        sweep.stop()
        if unfollow is not None:
            unfollow()

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _stop)
    return _stop


class PanelBackupChangeWatch:
    """Back a panel up when the fingerprint it reports moves away from its newest.

    A new fingerprint must be seen on two reads in a row (one read can land in
    the middle of an edit), and change backups are ``CHANGE_SPACING`` apart.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        backup: Callable[[], Awaitable[tuple[bytes, str | None] | None]],
        code: Callable[[], int | None],
        backup_did: Callable[[], str | None] = lambda: None,
    ) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._backup = backup
        self._code = code
        self._backup_did = backup_did
        self._seen: str | None = None
        self._running = False

    @callback
    def observe(self, fingerprint: str | None) -> None:
        store = async_get_panel_backups(self._hass)
        if fingerprint is None or store is None or self._running:
            self._seen = fingerprint
            return
        snapshots = store.snapshots(self._entry_id)
        if snapshots and snapshots[0].fingerprint == fingerprint:
            self._seen = None
            return
        if self._seen != fingerprint:
            self._seen = fingerprint
            return
        now = dt_util.utcnow()
        for snapshot in snapshots:
            taken = dt_util.parse_datetime(snapshot.taken_at)
            if (
                snapshot.trigger == TRIGGER_CHANGE
                and taken is not None
                and now - taken < CHANGE_SPACING
            ):
                return
        self._running = True
        self._hass.async_create_background_task(
            self._async_take(), f"{DOMAIN} change backup {self._entry_id}"
        )

    async def _async_take(self) -> None:
        store = async_get_panel_backups(self._hass)
        try:
            if store is None:
                return
            captured = await self._backup()
            if captured is None:
                self._seen = None
                return
            data, fingerprint = captured
            await store.async_add(
                self._entry_id,
                data,
                trigger=TRIGGER_CHANGE,
                version_code=self._code(),
                fingerprint=fingerprint,
                reclaim_did=self._backup_did(),
            )
        except Exception as err:  # recorded on the panel's log
            _LOGGER.info("Change backup of %s failed: %r", self._entry_id, err)
            if store is not None:
                await store.async_note(self._entry_id, "failed", type(err).__name__)
        finally:
            self._running = False
