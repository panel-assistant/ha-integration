# ruff: noqa: F401, F811 -- the imported adb_open fixture is also a test argument.
"""The owner's background search for panels other integrations know.

It never runs while Home Assistant starts: it waits a delay after start, then
until Home Assistant is idle, and it stops with Home Assistant or Panel
Assistant. The search Add integration makes is the same as without it.
"""

import asyncio
from collections.abc import Callable
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, EVENT_HOMEASSISTANT_STOP
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant import known_panel_search
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.known_panel_search import (
    BUSY_GIVE_UP,
    BUSY_RETRY,
    START_DELAY,
    STORAGE_KEY,
)

from .test_availability import _load
from .test_migration_targets import (
    _add_integration_opened,
    _companion,
    _discovered,
    _host_entry,
    adb_open,
)

LAG = "custom_components.panel_assistant.known_panel_search.async_loop_lag"


@pytest.fixture
def lag() -> Any:
    """Home Assistant's measured loop lag: idle unless a test says otherwise."""
    with patch(LAG, AsyncMock(return_value=0.0)) as measured:
        yield measured


def _owner_chose(hass_storage: dict[str, Any], enabled: bool) -> None:
    hass_storage[STORAGE_KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": STORAGE_KEY,
        "data": {"enabled": enabled},
    }


def _known_panels(hass: HomeAssistant, adb_open: SimpleNamespace) -> None:
    _companion(hass, "Wall screen", "192.168.1.30", "a")
    _host_entry(hass, "fully_kiosk", "Stairs tablet", "192.168.1.11")
    adb_open.open.update({"192.168.1.30", "192.168.1.11"})


async def _start(hass: HomeAssistant, *, entry: bool = False, user_id: str = "") -> Any:
    """Start Home Assistant with one panel, as a restart does.

    Unless a test needs that panel loaded, it is one still waiting to load.
    """
    hass.set_state(CoreState.not_running)
    if entry:
        loaded = await _load(hass, user_id)
    else:
        assert await async_setup_component(hass, DOMAIN, {})
        await hass.async_block_till_done()
        loaded = MockConfigEntry(domain=DOMAIN, state=ConfigEntryState.SETUP_RETRY)
        loaded.add_to_hass(hass)
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done(wait_background_tasks=True)
    return loaded


class _Clock:
    """Home Assistant's clock, moved forward by the test."""

    def __init__(self, hass: HomeAssistant, freezer: Any) -> None:
        self._hass = hass
        self._freezer = freezer

    def tick(self, seconds: float) -> None:
        self._freezer.tick(timedelta(seconds=seconds))
        async_fire_time_changed(self._hass)

    async def advance(self, seconds: float) -> None:
        self.tick(seconds)
        await self._hass.async_block_till_done(wait_background_tasks=True)


@pytest.fixture
def clock(hass: HomeAssistant, freezer: Any) -> _Clock:
    return _Clock(hass, freezer)


async def test_search_waits_past_startup_then_offers_the_known_panels(
    hass: HomeAssistant, adb_open: SimpleNamespace, lag, clock
) -> None:
    """On for an owner who never chose, but not during start or the delay after."""
    _known_panels(hass, adb_open)

    await _start(hass)
    assert adb_open.asked == []
    await clock.advance(START_DELAY - 1)
    assert adb_open.asked == []
    lag.assert_not_called()
    assert _discovered(hass) == {}

    await clock.advance(1)

    assert sorted(adb_open.asked) == ["192.168.1.11", "192.168.1.30"]
    assert set(_discovered(hass)) == {"Wall screen", "Stairs tablet"}


async def test_search_waits_while_home_assistant_is_busy(
    hass: HomeAssistant, hass_storage, adb_open: SimpleNamespace, lag, clock
) -> None:
    """A busy loop puts the search off until it is idle."""
    _owner_chose(hass_storage, True)
    _known_panels(hass, adb_open)
    lag.side_effect = [1.0, 1.0, 0.0]

    await _start(hass)
    await clock.advance(START_DELAY)
    await clock.advance(BUSY_RETRY)
    assert lag.await_count == 2
    assert adb_open.asked == []

    await clock.advance(BUSY_RETRY)

    assert lag.await_count == 3
    assert set(_discovered(hass)) == {"Wall screen", "Stairs tablet"}


async def test_search_gives_up_when_home_assistant_stays_busy(
    hass: HomeAssistant, hass_storage, adb_open: SimpleNamespace, lag, clock
) -> None:
    _owner_chose(hass_storage, True)
    _known_panels(hass, adb_open)
    lag.return_value = 1.0

    await _start(hass)
    await clock.advance(START_DELAY)
    for _ in range(BUSY_GIVE_UP // BUSY_RETRY + 2):
        await clock.advance(BUSY_RETRY)
    checks = lag.await_count
    lag.return_value = 0.0
    await clock.advance(BUSY_RETRY * 3)

    assert lag.await_count == checks
    assert adb_open.asked == []


async def test_search_stays_off_for_an_owner_who_turned_it_off(
    hass: HomeAssistant, hass_storage, adb_open: SimpleNamespace, lag, clock
) -> None:
    """The stored choice outlives a restart and wins over the default."""
    _owner_chose(hass_storage, False)
    _known_panels(hass, adb_open)

    await _start(hass)
    await clock.advance(START_DELAY * 4)

    lag.assert_not_called()
    assert adb_open.asked == []
    # Add integration still looks for them.
    await _add_integration_opened(hass)
    assert set(_discovered(hass)) == {"Wall screen", "Stairs tablet"}


async def test_unloading_panel_assistant_stops_the_waiting_search(
    hass: HomeAssistant,
    hass_storage,
    adb_open: SimpleNamespace,
    lag,
    clock,
    hass_read_only_user,
) -> None:
    _owner_chose(hass_storage, True)
    _known_panels(hass, adb_open)
    entry = await _start(hass, entry=True, user_id=hass_read_only_user.id)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await clock.advance(START_DELAY * 2)

    lag.assert_not_called()
    assert adb_open.asked == []


@pytest.mark.parametrize("gone", ["kept", "removed", "disabled"])
async def test_search_needs_a_panel_that_is_still_wanted(
    hass: HomeAssistant, hass_storage, adb_open: SimpleNamespace, lag, clock, gone: str
) -> None:
    """A panel that never loaded has no unload, so its removal is seen when due."""
    _owner_chose(hass_storage, True)
    _known_panels(hass, adb_open)
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    with patch(
        "custom_components.panel_assistant.async_setup_entry",
        AsyncMock(side_effect=ConfigEntryNotReady),
    ):
        hass.set_state(CoreState.not_running)
        assert await async_setup_component(hass, DOMAIN, {})
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.SETUP_RETRY
        hass.set_state(CoreState.running)
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
        await hass.async_block_till_done(wait_background_tasks=True)
        await clock.advance(START_DELAY / 2)

        if gone == "removed":
            await hass.config_entries.async_remove(entry.entry_id)
        elif gone == "disabled":
            await hass.config_entries.async_set_disabled_by(
                entry.entry_id, ConfigEntryDisabler.USER
            )
        await clock.advance(START_DELAY)

    if gone == "kept":
        assert sorted(adb_open.asked) == ["192.168.1.11", "192.168.1.30"]
    else:
        assert adb_open.asked == []


async def test_a_reload_keeps_the_wait_counted_from_start(
    hass: HomeAssistant,
    hass_storage,
    adb_open: SimpleNamespace,
    lag,
    clock,
    hass_read_only_user,
) -> None:
    """Reloading the panel inside the delay neither drops nor restarts the wait."""
    _owner_chose(hass_storage, True)
    _known_panels(hass, adb_open)
    entry = await _start(hass, entry=True, user_id=hass_read_only_user.id)
    await clock.advance(START_DELAY / 2)

    assert await hass.config_entries.async_unload(entry.entry_id)
    from custom_components.panel_assistant.client import HaPaneldClient
    from custom_components.panel_assistant.client_errors import CannotConnectError

    from .test_availability import HEALTH, STATUS

    async def health(client: HaPaneldClient) -> Any:
        # Only the added panel answers; the known ones have no app yet.
        if client.address.host != "panel.local":
            raise CannotConnectError
        return HEALTH

    with (
        patch.object(
            HaPaneldClient, "async_get_health", autospec=True, side_effect=health
        ),
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_status",
            AsyncMock(return_value=STATUS),
        ),
        patch(
            "custom_components.panel_assistant.async_resume_loaded_install_jobs",
            AsyncMock(return_value=()),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        await clock.advance(START_DELAY / 2 - 1)
        assert adb_open.asked == []
        await clock.advance(1)

    assert set(_discovered(hass)) == {"Wall screen", "Stairs tablet"}


async def test_stopping_home_assistant_cancels_a_search_under_way(
    hass: HomeAssistant, hass_storage, adb_open: SimpleNamespace, lag, clock
) -> None:
    """Hosts still waiting their turn are never contacted after Core stops."""
    _owner_chose(hass_storage, True)
    for last in range(10, 20):
        _host_entry(hass, "fully_kiosk", f"Tablet {last}", f"192.168.1.{last}")
    adb_open.gate = asyncio.Event()

    await _start(hass)
    clock.tick(START_DELAY)
    for _ in range(50):
        await asyncio.sleep(0)
    contacted = list(adb_open.asked)
    assert len(contacted) == known_panel_search.CONCURRENCY

    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    adb_open.gate.set()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert adb_open.asked == contacted
    assert (
        hass.config_entries.flow.async_progress_by_handler(
            DOMAIN, include_uninitialized=True
        )
        == []
    )


async def test_a_host_that_does_not_answer_in_time_leaves_no_flow(
    hass: HomeAssistant, hass_storage, adb_open: SimpleNamespace, lag, clock
) -> None:
    _owner_chose(hass_storage, True)
    _known_panels(hass, adb_open)
    adb_open.gate = asyncio.Event()

    with patch.object(known_panel_search, "migration_lookup_seconds", lambda: 0.05):
        await _start(hass)
        clock.tick(START_DELAY)
        for _ in range(20):
            await asyncio.sleep(0)
        await clock.advance(1)

    assert sorted(adb_open.asked) == ["192.168.1.11", "192.168.1.30"]
    assert (
        hass.config_entries.flow.async_progress_by_handler(
            DOMAIN, include_uninitialized=True
        )
        == []
    )


async def test_search_contacts_at_most_a_few_hosts_at_once(
    hass: HomeAssistant, hass_storage, adb_open: SimpleNamespace, lag, clock
) -> None:
    _owner_chose(hass_storage, True)
    for last in range(10, 20):
        _host_entry(hass, "fully_kiosk", f"Tablet {last}", f"192.168.1.{last}")
    adb_open.gate = asyncio.Event()

    await _start(hass)
    clock.tick(START_DELAY)
    for _ in range(50):
        await asyncio.sleep(0)

    assert len(adb_open.asked) == known_panel_search.CONCURRENCY
    adb_open.gate.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(adb_open.asked) == 10


async def test_search_skips_added_panels_and_runs_once(
    hass: HomeAssistant,
    hass_ws_client,
    hass_storage,
    adb_open: SimpleNamespace,
    lag,
    clock,
) -> None:
    """An added panel's address is never contacted; one search per start."""
    from custom_components.panel_assistant.client import HaPaneldClient
    from custom_components.panel_assistant.client_errors import CannotConnectError

    _owner_chose(hass_storage, True)
    _known_panels(hass, adb_open)
    # Added, but not loaded here, so nothing else contacts it either.
    MockConfigEntry(
        domain=DOMAIN,
        title="Stairs",
        data={"address": "192.168.1.11"},
        disabled_by=ConfigEntryDisabler.USER,
    ).add_to_hass(hass)
    asked_health: list[str] = []

    async def health(client: HaPaneldClient) -> Any:
        asked_health.append(client.address.host)
        raise CannotConnectError

    with patch.object(
        HaPaneldClient, "async_get_health", autospec=True, side_effect=health
    ):
        await _start(hass)
        await clock.advance(START_DELAY)
        assert adb_open.asked == ["192.168.1.30"]
        assert "192.168.1.11" not in asked_health
        flow = _discovered(hass)["Wall screen"]
        hass.config_entries.flow.async_abort(flow["flow_id"])

        # Turned off and on again: this start's search has run.
        client = await hass_ws_client(hass)
        for enabled in (False, True):
            await client.send_json_auto_id(
                {"type": f"{DOMAIN}/known_panel_search/set", "enabled": enabled}
            )
            assert (await client.receive_json())["success"]
        await clock.advance(START_DELAY * 2)

    assert adb_open.asked == ["192.168.1.30"]
    assert lag.await_count == 1


async def test_owner_turns_the_search_off_and_on(
    hass: HomeAssistant,
    hass_ws_client,
    hass_storage,
    adb_open: SimpleNamespace,
    lag,
    clock,
) -> None:
    """On with nothing stored; turning it off cancels the wait and is kept."""
    _known_panels(hass, adb_open)
    await _start(hass)
    client = await hass_ws_client(hass)

    await client.send_json_auto_id({"type": f"{DOMAIN}/known_panel_search"})
    assert (await client.receive_json())["result"] == {
        "enabled": True,
        "default": True,
    }
    await client.send_json_auto_id(
        {"type": f"{DOMAIN}/known_panel_search/set", "enabled": False}
    )
    assert (await client.receive_json())["result"]["enabled"] is False
    assert hass_storage[STORAGE_KEY]["data"] == {"enabled": False}
    await clock.advance(START_DELAY * 2)
    lag.assert_not_called()
    assert adb_open.asked == []

    await client.send_json_auto_id(
        {"type": f"{DOMAIN}/known_panel_search/set", "enabled": True}
    )
    assert (await client.receive_json())["result"]["enabled"] is True
    assert hass_storage[STORAGE_KEY]["data"] == {"enabled": True}
    # Turned on after the delay passed: it looks once Home Assistant is idle.
    await clock.advance(1)
    assert set(_discovered(hass)) == {"Wall screen", "Stairs tablet"}


async def test_a_choice_that_cannot_be_saved_is_refused_and_changes_nothing(
    hass: HomeAssistant,
    hass_ws_client,
    hass_storage,
    adb_open: SimpleNamespace,
    lag,
    clock,
    fill_disk: Callable[[str], None],
) -> None:
    _owner_chose(hass_storage, True)
    _known_panels(hass, adb_open)
    await _start(hass)
    client = await hass_ws_client(hass)
    fill_disk(STORAGE_KEY)

    await client.send_json_auto_id(
        {"type": f"{DOMAIN}/known_panel_search/set", "enabled": False}
    )
    assert (await client.receive_json())["success"] is False
    await client.send_json_auto_id({"type": f"{DOMAIN}/known_panel_search"})
    assert (await client.receive_json())["result"]["enabled"] is True
    await clock.advance(START_DELAY)
    assert set(_discovered(hass)) == {"Wall screen", "Stairs tablet"}


def _probe_held(lag: AsyncMock, result: float) -> tuple[asyncio.Event, asyncio.Event]:
    """Hold the idle probe once it starts; it answers `result` when released."""
    entered, release = asyncio.Event(), asyncio.Event()

    async def measured() -> float:
        entered.set()
        await release.wait()
        return result

    lag.side_effect = measured
    return entered, release


@pytest.mark.parametrize("measured", [0.0, 1.0], ids=["idle", "busy"])
@pytest.mark.parametrize("route", ["switched off", "last entry unloaded", "core stops"])
async def test_stopping_while_the_idle_probe_runs_stops_the_search(
    hass: HomeAssistant,
    hass_ws_client,
    hass_storage,
    adb_open: SimpleNamespace,
    lag,
    clock,
    hass_read_only_user,
    route: str,
    measured: float,
) -> None:
    """A stop that lands during the busy test leaves nothing to search or retry."""
    from custom_components.panel_assistant.client import HaPaneldClient
    from custom_components.panel_assistant.client_errors import CannotConnectError

    _owner_chose(hass_storage, True)
    _known_panels(hass, adb_open)
    entry = await _start(hass, entry=True, user_id=hass_read_only_user.id)
    client = await hass_ws_client(hass)
    entered, release = _probe_held(lag, measured)
    asked_health: list[str] = []

    async def health(panel: HaPaneldClient) -> Any:
        asked_health.append(panel.address.host)
        raise CannotConnectError

    contacts = patch.object(
        HaPaneldClient, "async_get_health", autospec=True, side_effect=health
    )
    contacts.start()
    clock.tick(START_DELAY)
    async with asyncio.timeout(5):
        await entered.wait()
    if route == "switched off":
        await client.send_json_auto_id(
            {"type": f"{DOMAIN}/known_panel_search/set", "enabled": False}
        )
        assert (await client.receive_json())["result"]["enabled"] is False
    elif route == "last entry unloaded":
        assert await hass.config_entries.async_unload(entry.entry_id)
    else:
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    release.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    await clock.advance(BUSY_GIVE_UP)
    contacts.stop()

    assert lag.await_count == 1
    assert not {"192.168.1.11", "192.168.1.30"} & set(asked_health)
    assert adb_open.asked == []
    assert _discovered(hass) == {}


async def test_search_skips_a_panel_added_while_waiting_its_turn(
    hass: HomeAssistant, hass_storage, adb_open: SimpleNamespace, lag, clock
) -> None:
    """Adding a queued address keeps the background search from contacting it."""
    from custom_components.panel_assistant.client import HaPaneldClient

    _owner_chose(hass_storage, True)
    for last in range(10, 15):
        _host_entry(hass, "fully_kiosk", f"Tablet {last}", f"192.168.1.{last}")
    adb_open.gate = asyncio.Event()
    await _start(hass)
    clock.tick(START_DELAY)
    for _ in range(50):
        await asyncio.sleep(0)
    assert len(adb_open.asked) == known_panel_search.CONCURRENCY
    queued = next(
        f"192.168.1.{last}"
        for last in range(10, 15)
        if f"192.168.1.{last}" not in adb_open.asked
    )
    MockConfigEntry(
        domain=DOMAIN,
        title="Added while queued",
        data={"address": queued},
        disabled_by=ConfigEntryDisabler.USER,
    ).add_to_hass(hass)
    with patch.object(HaPaneldClient, "async_get_health", AsyncMock()) as health:
        adb_open.gate.set()
        await hass.async_block_till_done(wait_background_tasks=True)
    health.assert_not_awaited()
    assert queued not in adb_open.asked
