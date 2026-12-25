"""How much a panel writes to its flash storage, shown daily and warned about."""

import asyncio
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.panel_storage import async_setup_panel_storage

from .test_availability import _load
from .test_panel_storage import (
    FIRST,
    _http_refresh,
    _status,
    _unknown_usage,
    _usage,
)

HOUR = 3_600_000
DAY = 24 * HOUR
START_KB = 2_349_094_005


class _Panel:
    """A panel whose count of written bytes Home Assistant polls."""

    def __init__(self, hass: HomeAssistant, entry: Any, total_bytes: int) -> None:
        self.hass, self.entry, self.total_bytes = hass, entry, total_bytes
        self.now, self.written_kb = FIRST, START_KB
        self.room: int | None = None

    async def report(
        self, *, hours: float = 0, mib: int = 0, count_only: bool = False
    ) -> None:
        self.now += int(hours * HOUR)
        self.written_kb += mib * 1024
        usage = _usage(self.now, 400_000_000)
        usage["total_bytes"] = self.total_bytes
        usage["max_app_update_bytes"] = self.room
        if count_only:
            usage = _unknown_usage(self.now)
        usage["emmc"] = {"ext4_lifetime_write_kbytes": self.written_kb}
        await _http_refresh(self.hass, self.entry, _status(usage))
        await self.hass.async_block_till_done()

    async def day(self, mib: int) -> None:
        """One day, read by the panel every six hours."""
        for _ in range(4):
            await self.report(hours=6, mib=mib // 4)

    async def save(self) -> None:
        """Let Home Assistant write what is still to be saved."""
        self.hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
        await self.hass.async_block_till_done()

    async def restart(self) -> None:
        """Start again from what is on disk, as after a crash unless saved first."""
        # A save asked for at once is on disk a moment later.
        await asyncio.sleep(0)
        await self.hass.async_block_till_done()
        assert await self.hass.config_entries.async_unload(self.entry.entry_id)
        await async_setup_panel_storage(self.hass)
        assert await self.hass.config_entries.async_setup(self.entry.entry_id)
        await self.hass.async_block_till_done()

    @property
    def shown(self) -> str | None:
        entity_id = er.async_get(self.hass).async_get_entity_id(
            "sensor", DOMAIN, f"{self.entry.entry_id}_panel_storage_writes"
        )
        state = self.hass.states.get(entity_id) if entity_id else None
        return state.state if state else None

    @property
    def warning(self) -> ir.IssueEntry | None:
        return ir.async_get(self.hass).async_get_issue(
            DOMAIN, f"panel_storage_writes_{self.entry.entry_id}"
        )


@pytest.fixture
async def panel(hass: HomeAssistant, hass_read_only_user: Any) -> _Panel:
    entry = await _load(hass, hass_read_only_user.id)
    panel = _Panel(hass, entry, 3_606_081_536)
    await panel.report()
    return panel


async def test_the_daily_figure_appears_after_a_day_and_follows_the_last_day(
    panel: _Panel,
) -> None:
    await panel.report(hours=23, mib=230)
    assert panel.shown is None

    await panel.report(hours=1, mib=10)
    assert panel.shown == "240"

    await panel.day(800)
    assert panel.shown == "800"
    # The panel repeats its last count until it reads it again.
    await panel.report(hours=1)
    assert panel.shown == "800"


async def test_the_warning_needs_days_of_writing_and_clears_by_itself(
    panel: _Panel,
) -> None:
    await panel.day(4000)
    await panel.day(4000)
    assert panel.warning is None

    await panel.day(4000)
    warning = panel.warning
    assert warning is not None
    assert warning.severity is ir.IssueSeverity.WARNING
    assert warning.translation_placeholders is not None
    assert warning.translation_placeholders["written"] == "4000"
    assert warning.translation_placeholders["limit"] == "1000"

    # The week's average carries the heavy days until they are a week old.
    await panel.day(200)
    assert panel.warning is not None
    for _ in range(7):
        await panel.day(200)
    assert panel.warning is None


async def test_the_limit_itself_and_one_day_of_updates_are_no_warning(
    panel: _Panel,
) -> None:
    await panel.day(2400)
    for _ in range(6):
        await panel.day(280)
        assert panel.warning is None
    for _ in range(8):
        await panel.day(1000)
        assert panel.warning is None
    await panel.day(1100)
    assert panel.warning is not None


async def test_larger_storage_takes_more_writing(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    panel = _Panel(hass, entry, 48 * 1024**3)
    await panel.report()

    for _ in range(4):
        await panel.day(12_288)
    assert panel.warning is None
    for _ in range(4):
        await panel.day(16_000)
    assert panel.warning is not None


async def test_a_report_with_only_the_count_still_counts(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    """The panel sends no other figure while its own storage cannot be read."""
    entry = await _load(hass, hass_read_only_user.id)
    panel = _Panel(hass, entry, 3_606_081_536)
    await panel.report(count_only=True)
    await panel.report(hours=24, mib=240, count_only=True)

    assert panel.shown == "240"


async def test_a_report_without_the_size_keeps_the_limit_of_larger_storage(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    panel = _Panel(hass, entry, 48 * 1024**3)
    await panel.report()
    for _ in range(3):
        await panel.day(4000)

    await panel.report(hours=6, mib=1000, count_only=True)

    assert panel.shown == "4000"
    assert panel.warning is None


async def test_the_days_are_kept_over_a_home_assistant_restart(panel: _Panel) -> None:
    for _ in range(2):
        await panel.day(4000)

    # Home Assistant stops, which writes what is still to be saved, and starts.
    await panel.save()
    await panel.restart()
    assert panel.shown == "4000"

    await panel.day(4000)
    assert panel.warning is not None


async def test_a_count_that_starts_over_starts_the_days_over(panel: _Panel) -> None:
    for _ in range(3):
        await panel.day(4000)
    assert panel.warning is not None
    panel.written_kb = 500_000

    await panel.report(hours=6)
    assert panel.shown == "unknown"
    # Nothing is known any more that the warning could rest on.
    assert panel.warning is None
    await panel.day(300)
    assert panel.shown == "300"
    for _ in range(2):
        await panel.day(300)
    assert panel.warning is None


async def test_a_crash_does_not_bring_back_days_a_new_count_ended(
    panel: _Panel,
) -> None:
    for _ in range(3):
        await panel.day(4000)
    await panel.save()
    before = panel.written_kb
    panel.written_kb = before - 10 * 1024
    await panel.report(hours=6)
    assert panel.warning is None

    await panel.restart()
    # The panel returns with a count that has passed the one it had before.
    panel.written_kb = before
    await panel.report(hours=6, mib=10)
    assert panel.warning is None
    # No figure either, until the new count covers a day.
    assert panel.shown == "unavailable"


async def test_a_panel_that_cannot_count_its_writes_gets_neither(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    panel = _Panel(hass, entry, 3_606_081_536)
    for day in range(5):
        usage = _usage(FIRST + day * DAY, 400_000_000)
        usage["emmc"] = {"status": "unsupported", "ext4_lifetime_write_kbytes": None}
        await _http_refresh(hass, entry, _status(usage))

    assert panel.shown is None
    assert panel.warning is None


async def test_the_warning_goes_with_the_panel(panel: _Panel) -> None:
    for _ in range(3):
        await panel.day(4000)
    assert panel.warning is not None

    await panel.hass.config_entries.async_remove(panel.entry.entry_id)
    assert panel.warning is None


@pytest.mark.parametrize("reading", [False, True], ids=["idle", "mid-poll"])
async def test_disabling_the_panel_withdraws_the_warning_until_it_is_enabled(
    panel: _Panel, reading: bool
) -> None:
    """A poll that outlasts the disabling must not raise either warning again."""
    hass, entry_id = panel.hass, panel.entry.entry_id

    def listed() -> set[str | None]:
        return {
            issue.translation_key
            for (domain, _), issue in ir.async_get(hass).issues.items()
            if domain == DOMAIN and issue.active
        }

    warnings = {"panel_storage_writes", "panel_storage_low"}
    panel.room = 0
    for _ in range(3):
        await panel.day(4000)
    assert warnings <= listed()
    kept = listed() - warnings
    ir.async_create_issue(
        hass,
        DOMAIN,
        "unrelated",
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="unrelated",
    )
    coordinator = panel.entry.runtime_data.coordinator

    async def disable() -> None:
        await hass.config_entries.async_set_disabled_by(
            entry_id, ConfigEntryDisabler.USER
        )
        await hass.async_block_till_done()

    if reading:
        # A panel without a session is asked for its account at the end of a poll.
        coordinator._no_session_since = dt_util.utcnow() - timedelta(days=1)
        with patch.object(
            coordinator.client, "async_get_configured_ha_url", side_effect=disable
        ) as late:
            await panel.report(hours=6, mib=1000)
        assert panel.entry.disabled_by is ConfigEntryDisabler.USER
        late.assert_awaited()
    else:
        await disable()
    assert listed() == kept | {"unrelated"}

    await hass.config_entries.async_set_disabled_by(entry_id, None)
    await hass.async_block_till_done()
    await panel.report(hours=6, mib=1000)
    assert warnings <= listed()
