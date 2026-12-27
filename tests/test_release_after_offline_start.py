"""An app release is offered once the internet returns after Home Assistant starts."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import ClientConnectionError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from yarl import URL

from custom_components.panel_assistant import feed_coordinator
from custom_components.panel_assistant.release_catalog import (
    _LATEST_RELEASE_URL,
    _SITE_RELEASES_URL,
)

from . import test_update_candidate_selection as selection
from .http_fakes import FakeResponse
from .test_availability import UPDATE_ENTITY
from .test_upgrade_repairs import CURRENT, STATUS, _entry, _panel

key = selection.key
trust = selection.trust
real_release_reader = selection.real_release_reader


class _Internet:
    """The release site and GitHub, behind a router that can be offline."""

    def __init__(self, github: Any, *, online: bool) -> None:
        self._github = github
        self.online = online
        self.refused: list[str] = []

    def get(self, url: URL, **kwargs: Any) -> FakeResponse:
        if not self.online:
            self.refused.append(str(url))
            raise ClientConnectionError("Network unreachable")
        return self._github.get(url, **kwargs)


@pytest.mark.parametrize(
    ("online_at_start", "reload"),
    [(True, False), (False, False), (False, True)],
    ids=["online-at-start", "offline-at-start", "offline-at-start-then-reloaded"],
)
async def test_release_is_offered_soon_after_the_internet_returns(
    hass: HomeAssistant,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
    trust: None,
    key: Any,
    freezer: FrozenDateTimeFactory,
    online_at_start: bool,
    reload: bool,
) -> None:
    """A router slower than Home Assistant must not hide an update for hours."""
    github, _ = selection._public_pool(key, monkeypatch, [("1.1.0", 900, (5, 5))])
    internet = _Internet(github, online=online_at_start)
    monkeypatch.setattr(
        feed_coordinator, "async_get_clientsession", lambda _hass: internet
    )
    entry = _entry(hass, hass_read_only_user.id)
    with (
        _panel(replace(CURRENT, version_code=800)),
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_status",
            AsyncMock(return_value=replace(STATUS, install_capability="api")),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert internet.refused == (
            []
            if online_at_start
            else [str(_SITE_RELEASES_URL), str(_LATEST_RELEASE_URL)]
        )

        internet.online = True
        if reload:
            assert await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done(wait_background_tasks=True)
        # An hour of ordinary running, with every timer due in it firing.
        for _ in range(60):
            freezer.tick(timedelta(minutes=1))
            async_fire_time_changed(hass)
            await hass.async_block_till_done(wait_background_tasks=True)

        state = hass.states.get(UPDATE_ENTITY)
        assert state is not None
        shown = (
            state.state,
            state.attributes["installed_version"],
            state.attributes["latest_version"],
        )
        assert await hass.config_entries.async_unload(entry.entry_id)
    assert shown == ("on", "1.0.0", "1.1.0")


async def test_a_long_outage_is_logged_once_and_the_usual_interval_returns(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    trust: None,
    key: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A Home Assistant with no internet must not fill its log with one fact."""
    github, _ = selection._public_pool(key, monkeypatch, [("1.1.0", 900, (5, 5))])
    internet = _Internet(github, online=False)
    monkeypatch.setattr(
        feed_coordinator, "async_get_clientsession", lambda _hass: internet
    )
    coordinator = feed_coordinator.StableReleaseCoordinator(hass)

    def warnings() -> int:
        return sum(record.levelno >= logging.WARNING for record in caplog.records)

    await coordinator.async_refresh()
    logged = warnings()
    assert logged
    for _ in range(3):
        await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert coordinator.update_interval == timedelta(minutes=15)
    assert warnings() == logged

    internet.online = True
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.update_interval == timedelta(hours=6)

    # A later outage is news again.
    internet.online = False
    await coordinator.async_refresh()
    assert warnings() == 2 * logged


async def test_a_read_that_runs_out_of_time_is_tried_again_soon(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A connection too slow for the whole read is an outage like any other."""
    monkeypatch.setattr(
        feed_coordinator,
        "async_resolve_update_candidates",
        AsyncMock(side_effect=TimeoutError),
    )
    coordinator = feed_coordinator.StableReleaseCoordinator(hass)
    await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert coordinator.update_interval == timedelta(minutes=15)
