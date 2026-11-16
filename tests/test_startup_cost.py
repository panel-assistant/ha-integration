"""Panel Assistant's share of Home Assistant's start stays small and bounded.

Home Assistant waits for every integration's setup before it says it has
started. Panel Assistant's setup reads each panel once; a panel that is off,
or that accepts the connection and never answers, must not hold that start
for longer than the bounded first-read wait, and a fleet that answers must
set up within the budget measured for it.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from time import monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    CONF_ADDRESS,
    EVENT_HOMEASSISTANT_STARTED,
    STATE_UNAVAILABLE,
)
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.panel_assistant as panel_assistant
from custom_components.panel_assistant.client import (
    CannotConnectError,
    HaPaneldClient,
)
from custom_components.panel_assistant.const import CONF_DEVICE_SETUP_OWED, DOMAIN
from custom_components.panel_assistant.device_setup import device_setup_issue_id
from custom_components.panel_assistant.repairs_upgrade import needs_090_issue_id

from .test_transport import HEALTH, STATUS

PANELS = 30
# The largest fleet measured; Home Assistant sets entries up side by side.
# On the development rig, 30 panels answering at production latency set up
# in a median of 0.37 s (0.14 s shared, then 0.23 s for the slowest panel,
# most of it the panel's own answer time). Here the panels answer at once.
# Pinned to two cores beside another test file, as on a hosted runner, 12 runs
# across both supported Home Assistant releases took at most 0.74 s for the
# whole test, setup included. The budget is about three times that.
ANSWERING_BUDGET_SECONDS = 2.5
# Beyond the bounded wait, a panel that never answers costs only the setup
# work that follows it, which the answering budget already covers.
SILENT_BUDGET_SECONDS = ANSWERING_BUDGET_SECONDS
# Short in the tests: the bound, not its production value, is under test.
WAIT = 0.2


def _did(index: int) -> str:
    return f"{index:064x}"


def _index(client: HaPaneldClient) -> int:
    return int(client.address.host.rsplit(".", 1)[1])


def _entries(hass: HomeAssistant, count: int = PANELS) -> list[MockConfigEntry]:
    entries = []
    for index in range(1, count + 1):
        entry = MockConfigEntry(
            domain=DOMAIN,
            title=f"panel {index}",
            data={CONF_ADDRESS: f"192.0.2.{index}", "installation_identity": True},
            unique_id=_did(index),
            version=1,
            minor_version=3,
        )
        entry.add_to_hass(hass)
        entries.append(entry)
    return entries


async def _answer_health(self: HaPaneldClient):
    index = _index(self)
    return replace(HEALTH, discovery_id=_did(index), panel_id=f"panel_{index}")


async def _never_answers(self: HaPaneldClient, *args: object, **kwargs: object):
    await asyncio.Event().wait()


def _status_entities(hass: HomeAssistant) -> list[str]:
    registry = er.async_get(hass)
    return [
        entity.entity_id
        for entity in registry.entities.values()
        if entity.platform == DOMAIN and entity.entity_id.endswith("_status")
    ]


async def _timed_setup(hass: HomeAssistant) -> float:
    began = monotonic()
    async with asyncio.timeout(30):
        assert await async_setup_component(hass, DOMAIN, {})
    return monotonic() - began


@pytest.fixture
def short_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        panel_assistant, "FIRST_ANSWER_WAIT_SECONDS", WAIT, raising=False
    )


async def test_answering_fleet_sets_up_within_budget(hass: HomeAssistant) -> None:
    """Thirty panels that answer set up, side by side, inside the budget."""
    entries = _entries(hass)
    with (
        patch.object(HaPaneldClient, "async_get_health", _answer_health),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
        ),
    ):
        elapsed = await _timed_setup(hass)
        await hass.async_block_till_done()

    assert all(entry.state is ConfigEntryState.LOADED for entry in entries)
    assert elapsed < ANSWERING_BUDGET_SECONDS, elapsed
    states = [hass.states.get(entity_id) for entity_id in _status_entities(hass)]
    assert len(states) == PANELS
    assert all(state is not None and state.state == "online" for state in states)


async def test_silent_panels_hold_setup_only_for_the_bounded_wait(
    hass: HomeAssistant, short_wait: None
) -> None:
    """Panels that accept the connection and never answer cost the wait, no more.

    Before the bound, each such panel held its entry, and Home Assistant's
    start, for two request timeouts plus address recovery.
    """
    entries = _entries(hass)
    with patch.object(HaPaneldClient, "_async_get_bounded", _never_answers):
        elapsed = await _timed_setup(hass)

        assert all(entry.state is ConfigEntryState.LOADED for entry in entries)
        assert elapsed < WAIT + SILENT_BUDGET_SECONDS, elapsed
        # Not heard from yet, so not "online": unavailable, as for a panel
        # that cannot be reached, until it answers or opens its session.
        states = [hass.states.get(entity_id) for entity_id in _status_entities(hass)]
        assert len(states) == PANELS
        assert all(s is not None and s.state == STATE_UNAVAILABLE for s in states)
        for entry in entries:
            await hass.config_entries.async_unload(entry.entry_id)


async def test_a_late_answer_makes_the_panel_available(
    hass: HomeAssistant, short_wait: None
) -> None:
    """The first read carries on after setup and its answer reaches the entities."""
    (entry,) = _entries(hass, 1)
    release = asyncio.Event()

    async def late_health(self: HaPaneldClient):
        await release.wait()
        return await _answer_health(self)

    with (
        patch.object(HaPaneldClient, "async_get_health", late_health),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
        ),
    ):
        await _timed_setup(hass)
        assert entry.state is ConfigEntryState.LOADED
        (status,) = _status_entities(hass)
        assert hass.states.get(status).state == STATE_UNAVAILABLE

        release.set()
        await hass.async_block_till_done(wait_background_tasks=True)

    assert hass.states.get(status).state == "online"


async def test_a_late_answer_still_raises_an_owed_device_setup(
    hass: HomeAssistant, short_wait: None
) -> None:
    """An install a restart finished still gets its Repair after a late answer."""
    (entry,) = _entries(hass, 1)
    release = asyncio.Event()

    async def late_health(self: HaPaneldClient):
        await release.wait()
        return await _answer_health(self)

    executor = SimpleNamespace(async_reconcile_entry=AsyncMock(return_value=True))
    with (
        patch.object(HaPaneldClient, "async_get_health", late_health),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
        ),
        patch(
            "custom_components.panel_assistant.async_get_install_executor",
            AsyncMock(return_value=executor),
        ),
    ):
        await _timed_setup(hass)
        executor.async_reconcile_entry.assert_not_awaited()

        release.set()
        await hass.async_block_till_done(wait_background_tasks=True)

    executor.async_reconcile_entry.assert_awaited_once()
    assert CONF_DEVICE_SETUP_OWED in entry.data
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, device_setup_issue_id(entry.entry_id)
    )
    assert issue is not None


async def test_one_info_line_gives_the_setup_time_at_start(
    hass: HomeAssistant, short_wait: None, caplog: pytest.LogCaptureFixture
) -> None:
    """Each start logs Panel Assistant's own setup time once, at INFO."""
    _entries(hass, 3)
    hass.set_state(CoreState.not_running)
    caplog.set_level(logging.INFO, logger="custom_components.panel_assistant")

    async def health(self: HaPaneldClient):
        if _index(self) == 3:
            raise CannotConnectError
        return await _answer_health(self)

    with (
        patch.object(HaPaneldClient, "async_get_health", health),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
        ),
    ):
        await _timed_setup(hass)
        await hass.async_block_till_done()
        assert "Panel Assistant set up in" not in caplog.text

        hass.set_state(CoreState.running)
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
        await hass.async_block_till_done()

    lines = [
        record
        for record in caplog.records
        if record.getMessage().startswith("Panel Assistant set up in")
    ]
    assert len(lines) == 1
    assert lines[0].levelno == logging.INFO
    assert "panels 3 set up side by side" in lines[0].getMessage()


async def test_a_slow_panel_refused_by_its_late_answer_stays_refused(
    hass: HomeAssistant, short_wait: None
) -> None:
    """A panel never moved off MQTT that always answers late is refused once.

    Without the refusal carried across the reload, each setup would drop the
    Repair, load the entities, and reload again at the next late answer.
    """
    mqtt = MockConfigEntry(domain="mqtt", title="MQTT")
    mqtt.add_to_hass(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=mqtt.entry_id, identifiers={("mqtt", "ha-paneld-panel_1")}
    )
    (entry,) = _entries(hass, 1)
    health_reads = 0

    async def slow_health(self: HaPaneldClient):
        nonlocal health_reads
        health_reads += 1
        await asyncio.sleep(WAIT * 2)
        return await _answer_health(self)

    with (
        patch.object(HaPaneldClient, "async_get_health", slow_health),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
        ),
    ):
        await _timed_setup(hass)
        assert entry.state is ConfigEntryState.LOADED
        async with asyncio.timeout(10):
            while entry.state is not ConfigEntryState.SETUP_ERROR:
                await hass.async_block_till_done(wait_background_tasks=True)
        await asyncio.sleep(WAIT * 4)
        await hass.async_block_till_done(wait_background_tasks=True)
        reads = health_reads

    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert ir.async_get(hass).async_get_issue(
        DOMAIN, needs_090_issue_id(entry.entry_id)
    )
    # Refused, not reloaded again: no further reads after the refusal.
    await asyncio.sleep(WAIT * 4)
    assert health_reads == reads
