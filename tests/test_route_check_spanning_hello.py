"""A route check that began before a managing session opened raises nothing after it."""

import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
)
from custom_components.panel_assistant.transport_sessions import (
    async_get_sessions,
    session_manages,
)

from .test_availability import _load
from .test_connected_panel_repairs import _issues
from .test_management import MANAGED, _connect
from .test_transport import DID, HEALTH, STATUS


@pytest.mark.parametrize(
    "connect_while_pending", [False, True], ids=["disconnected", "managed-hello"]
)
async def test_a_refused_adb_check_spanning_a_managed_hello_raises_no_repair(
    hass,
    hass_ws_client,
    hass_read_only_user,
    hass_read_only_access_token,
    connect_while_pending,
):
    entry = await _load(
        hass, hass_read_only_user.id, unique_id=DID, address="192.168.1.225"
    )
    coordinator = entry.runtime_data.coordinator
    await hass.async_block_till_done(wait_background_tasks=True)
    probe_started = asyncio.Event()
    finish_probe = asyncio.Event()
    panel = None
    legacy = AsyncMock(return_value=False)

    async def adb_refuses(*_args):
        probe_started.set()
        await finish_probe.wait()
        return InstallTargetProbe(state=InstallTargetState.ADB_UNREACHABLE)

    with (
        patch.multiple(
            HaPaneldClient,
            async_get_health=AsyncMock(return_value=replace(HEALTH, build="2001")),
            async_get_status=AsyncMock(return_value=STATUS),
            async_get_legacy_install_capability=legacy,
        ),
        patch(
            "custom_components.panel_assistant.update_route.async_probe_install_target",
            new=adb_refuses,
        ),
    ):
        try:
            await coordinator.async_refresh()
            await asyncio.wait_for(probe_started.wait(), timeout=5)
            assert legacy.await_count == 2
            assert coordinator.reachable
            assert coordinator.data.status.install_capability is None
            assert not _issues(hass, entry)["no_update_route"]
            assert not session_manages(async_get_sessions(hass).get(entry.entry_id))
            if connect_while_pending:
                panel = await _connect(
                    hass, hass_ws_client, hass_read_only_access_token, MANAGED
                )
                assert session_manages(async_get_sessions(hass).get(entry.entry_id))
            finish_probe.set()
            await hass.async_block_till_done(wait_background_tasks=True)
            assert coordinator.reachable
            assert coordinator.data.status.install_capability is None
            assert _issues(hass, entry)["no_update_route"] == (
                not connect_while_pending
            )
        finally:
            finish_probe.set()
            if panel:
                await panel.client.close()
