"""Route observation belongs to the mounted update entity and its entry."""

import asyncio
from dataclasses import replace
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.panel_assistant import install_network, update_route
from tests.test_upgrade_repairs import CURRENT, STATUS, _entry, _panel


@pytest.mark.parametrize("end", ["loaded", "unloading", "removed"])
async def test_pending_route_refresh_resolves_only_for_a_loaded_entry(
    hass: HomeAssistant,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
    end: str,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Unload cancels observation before platform teardown gets its turn."""
    entry = _entry(hass, hass_read_only_user.id)
    waiting = asyncio.Event()
    release = asyncio.Event()
    observed = asyncio.Event()
    settled = asyncio.Event()
    unloading = asyncio.Event()
    finish_unload = asyncio.Event()

    async def credential(_hass: HomeAssistant) -> None:
        waiting.set()
        try:
            await release.wait()
        finally:
            settled.set()
        return None

    async def resolve(*_args: Any) -> frozenset:
        observed.set()
        raise install_network.InstallNetworkError(
            install_network.InstallNetworkErrorCode.RESOLUTION_FAILED
        )

    async def voice_cleanup() -> None:
        unloading.set()
        await finish_unload.wait()

    resolver = AsyncMock(side_effect=resolve)
    pin = update_route.async_pin_adb_target
    with _panel(CURRENT), monkeypatch.context() as patches:
        patches.setattr(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_status",
            AsyncMock(return_value=replace(STATUS, install_capability="none")),
        )
        patches.setattr(update_route, "async_pin_adb_target", pin)
        patches.setattr(update_route, "async_get_durable_adb_credential", credential)
        patches.setattr(install_network, "_async_resolve", resolver)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await asyncio.wait_for(waiting.wait(), 5)
        assert entry.state is ConfigEntryState.LOADED
        resolver.assert_not_called()

        if end == "unloading":
            entry.runtime_data.voice_setup = voice_cleanup
            task = hass.async_create_task(
                hass.config_entries.async_unload(entry.entry_id)
            )
            try:
                await asyncio.wait_for(unloading.wait(), 5)
                assert entry.state is ConfigEntryState.UNLOAD_IN_PROGRESS
                # Entry cleanup is still waiting; the platform has not removed
                # the update entity. The entry must already stop its work.
                release.set()
                await asyncio.wait_for(settled.wait(), 5)
            finally:
                release.set()
                finish_unload.set()
            assert await task
            resolver.assert_not_called()
            assert entry.state is ConfigEntryState.NOT_LOADED
        elif end == "removed":
            entity = next(iter(hass.data["update"].entities))
            await entity.async_remove()
            # A callback retained before removal must not restart observation.
            freezer.tick(timedelta(minutes=11))
            entity._route_interval_elapsed(dt_util.utcnow())
            release.set()
            try:
                await hass.async_block_till_done(wait_background_tasks=True)
                resolver.assert_not_called()
            finally:
                entity._cancel_route_refresh()
                assert await hass.config_entries.async_unload(entry.entry_id)
        else:
            release.set()
            await asyncio.wait_for(observed.wait(), 5)
            await hass.async_block_till_done(wait_background_tasks=True)
            resolver.assert_awaited_once()
            assert resolver.await_args.args[1].host == "panel.local"
            assert await hass.config_entries.async_unload(entry.entry_id)
