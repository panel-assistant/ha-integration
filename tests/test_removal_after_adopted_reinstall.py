"""Removing the app after an earlier removal stopped and the app was reinstalled."""

from __future__ import annotations

from typing import Any

import pytest
from aiohttp.test_utils import TestServer
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.panel_assistant.app_identity import PACKAGE_ID

from .test_reinstalled_panel import NEW, OLD, Network, _adopted, _health, _poll, _set_up
from .test_reinstalled_panel import _entry as _installation_entry
from .test_reinstalled_panel import network as network
from .test_removal import APP_HOME, FakePanel, _remove
from .test_removal import panel as panel


@pytest.mark.parametrize(
    ("stopped_before", "reinstalled"),
    [
        pytest.param(False, True, id="reinstall-only"),
        pytest.param(True, False, id="stopped-removal-only"),
        pytest.param(True, True, id="stopped-removal-then-reinstall"),
    ],
)
async def test_the_owner_can_remove_the_app_from_their_own_connected_panel(
    hass: HomeAssistant,
    hass_read_only_user: Any,
    network: Network,
    panel: tuple[FakePanel, TestServer],
    stopped_before: bool,
    reinstalled: bool,
) -> None:
    fake, server = panel
    network.answers["127.0.0.1"] = _health(OLD)
    entry = _installation_entry(
        hass, hass_read_only_user.id, address=f"127.0.0.1:{server.port}"
    )
    await _set_up(hass, entry)
    assert entry.state is ConfigEntryState.LOADED

    if stopped_before:
        # The panel asks for approval, which the owner does not give.
        fake.hand_back = "approval"
        stopped = await _remove(hass, entry)
        assert stopped.get("errors") == {"base": "removal_approval_required"}
        assert fake.installed == [PACKAGE_ID]
        fake.hand_back = "hand"
    if reinstalled:
        # A clean reinstall on the same hardware: only the app's identity is new.
        fake.set(installed=[PACKAGE_ID], home=APP_HOME)
        network.answers["127.0.0.1"] = _health(NEW)
        await _poll(hass, entry)
        assert _adopted(hass, entry)
        assert entry.state is ConfigEntryState.LOADED
        assert entry.runtime_data.coordinator.last_update_success

    result = await _remove(hass, entry)
    await hass.async_block_till_done()

    assert result.get("errors") is None
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "removed_entry_deleted"
    assert fake.installed == []
    assert hass.config_entries.async_get_entry(entry.entry_id) is None
