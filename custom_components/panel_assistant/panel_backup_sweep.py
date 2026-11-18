"""Take every panel's backup once a day, before Home Assistant backs up.

The sweep runs ``SWEEP_LEAD`` before Home Assistant's next scheduled automatic
backup, read from the backup integration's own "next scheduled automatic
backup" sensor, so the copy Home Assistant takes holds each panel as it is
that day. With no backup scheduled it runs at ``FALLBACK_HOUR`` local time.
An archive identical to the panel's newest snapshot adds nothing to the store.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final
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
from .panel_backup import TRIGGER_SCHEDULED, async_get_panel_backups

_LOGGER = logging.getLogger(__name__)

# Twelve panels backed up one after another, each within the backup timeout
# (120 s), is 24 minutes; half an hour covers it before Home Assistant starts.
SWEEP_LEAD: Final = timedelta(minutes=30)
FALLBACK_HOUR: Final = 4
_NEXT_BACKUP_SENSOR: Final = ("sensor", "backup", "next_scheduled_automatic_backup")
_NOW_MARGIN: Final = timedelta(seconds=1)
DATA_SWEEP: Final = "panel_backup_sweep"


@dataclass(frozen=True, slots=True)
class _Target:
    entry_id: str
    backup: Callable[[], Awaitable[bytes]]
    code: int | None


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


def _client_of(runtime: Any) -> Callable[[], Any]:
    """The entry's HTTP client, read at each call: its address can move."""
    return lambda: runtime.client


def _sweep_targets(hass: HomeAssistant) -> list[_Target]:
    """Every set-up panel, through its session first and its address second."""
    from .session_carrier import SessionFirst

    targets = []
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        runtime = getattr(entry, "runtime_data", None)
        if runtime is None:
            continue
        carrier = SessionFirst(hass, entry.entry_id, _client_of(runtime))
        data = runtime.coordinator.data
        code = data.health.version_code if data is not None else None
        targets.append(_Target(entry.entry_id, carrier.async_backup_panel, code))
    return targets


async def async_sweep_panel_backups(hass: HomeAssistant) -> None:
    """Back up each panel in turn; one panel's failure is logged, never fatal."""
    if (store := async_get_panel_backups(hass)) is None:
        return
    for target in _sweep_targets(hass):
        try:
            data = await target.backup()
            await store.async_add(
                target.entry_id,
                data,
                trigger=TRIGGER_SCHEDULED,
                version_code=target.code,
            )
        except Exception as err:  # recorded on the panel's log
            _LOGGER.info("Scheduled backup of %s failed: %r", target.entry_id, err)
            await store.async_note(target.entry_id, "failed", type(err).__name__)
    await store.async_prune()


class _Sweep:
    """The one pending sweep; moved whenever Home Assistant's schedule moves."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._cancel: CALLBACK_TYPE | None = None
        self._stopped = False

    @callback
    def schedule(self) -> None:
        # A sweep still running when Home Assistant stops must not schedule again.
        if self._stopped:
            return
        if self._cancel is not None:
            self._cancel()
        at = next_sweep_time(
            dt_util.utcnow(),
            next_home_assistant_backup(self._hass),
            self._hass.config.time_zone,
        )
        self._cancel = async_track_point_in_utc_time(self._hass, self._run, at)

    async def _run(self, _now: datetime) -> None:
        self._cancel = None
        try:
            await async_sweep_panel_backups(self._hass)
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
