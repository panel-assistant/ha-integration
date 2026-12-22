"""Long absences are measured across polls and Core restarts."""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.core import HomeAssistant
from homeassistant.helpers import frame
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.client_errors import NoAnswerError
from custom_components.panel_assistant.const import DOMAIN

from .test_availability import STORED, _connect, _load, _poll
from .test_local_account_owner_recovery import _reopen_core
from .test_transport import DID, HEALTH, OTHER_DID, STATUS, WsClientFactory


@pytest.fixture
def hass_storage() -> dict:
    """Let the disposable Core write and reopen its real config entry store."""
    return {}


def warnings(hass: HomeAssistant) -> list[ir.IssueEntry]:
    return [
        issue
        for issue in ir.async_get(hass).issues.values()
        if issue.translation_key == "panel_offline" and issue.active
    ]


async def test_offline_repair(tmp_path: Path) -> None:
    """Only a known panel gets one warning, after a whole day of silence."""
    now = dt_util.utcnow()
    with (
        patch.object(
            HaPaneldClient, "async_get_health", new_callable=AsyncMock
        ) as health,
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
        ),
        patch.object(dt_util, "utcnow", side_effect=lambda: now),
    ):
        async with _reopen_core(tmp_path) as hass:
            frame.async_setup(hass)
            entries = hass.config_entries
            entry = MockConfigEntry(
                domain=DOMAIN,
                minor_version=3,
                title="Kitchen",
                unique_id=DID,
                data={"address": "panel.local"},
            )
            entry.add_to_hass(hass)
            health.side_effect = NoAnswerError()
            assert await entries.async_setup(entry.entry_id)
            coordinator = entry.runtime_data.coordinator
            now += timedelta(days=2)
            await coordinator.async_refresh()
            assert not warnings(hass)
            health.side_effect = None
            health.return_value = HEALTH
            await coordinator.async_refresh()
            assert coordinator.last_update_success
            health.side_effect = NoAnswerError()
            await coordinator.async_refresh()
            now += timedelta(hours=23, minutes=59)
            await coordinator.async_refresh()
            assert not warnings(hass)

        async with _reopen_core(tmp_path) as hass:
            frame.async_setup(hass)
            entries = hass.config_entries
            (entry,) = entries.async_entries(DOMAIN)
            assert await entries.async_setup(entry.entry_id)
            assert not warnings(hass)
            coordinator = entry.runtime_data.coordinator
            now += timedelta(minutes=1)
            await coordinator.async_refresh()
            await coordinator.async_refresh()
            (warning,) = warnings(hass)
            assert warning.severity == ir.IssueSeverity.WARNING
            assert warning.translation_placeholders["panel"] == "Kitchen"
            health.side_effect = None
            await coordinator.async_refresh()
            assert not warnings(hass)

            health.side_effect = NoAnswerError()
            await coordinator.async_refresh()
            assert not warnings(hass)
            now += timedelta(days=1)
            await coordinator.async_refresh()
            assert warnings(hass)
            await entries.async_set_disabled_by(
                entry.entry_id, ConfigEntryDisabler.USER
            )
            assert not warnings(hass)
            now += timedelta(days=2)
            await entries.async_set_disabled_by(entry.entry_id, None)
            assert not warnings(hass)
            now += timedelta(days=1)
            await entry.runtime_data.coordinator.async_refresh()
            assert warnings(hass)
            await entries.async_remove(entry.entry_id)
            assert not warnings(hass)


async def test_session_restores_panel_with_dead_address(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user,
) -> None:
    """An inbound connection ends the warning even when HTTP still fails."""
    entry = await _load(hass, hass_read_only_user.id)
    offline = {STORED: NoAnswerError()}
    await _poll(hass, entry, offline)
    with patch.object(
        dt_util, "utcnow", return_value=dt_util.utcnow() + timedelta(days=2)
    ):
        await _poll(hass, entry, offline)
        assert warnings(hass)
        with patch.object(
            HaPaneldClient, "async_get_health", side_effect=NoAnswerError()
        ):
            await _connect(
                hass, hass_ws_client, hass_read_only_access_token, entry, None
            )
            await _poll(hass, entry, offline)
            assert not warnings(hass)


async def test_existing_installation_starts_clock_on_upgrade(
    hass: HomeAssistant,
) -> None:
    """An installation verified before the upgrade need not reconnect first."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        minor_version=3,
        title="Hall",
        unique_id=DID,
        data={"address": STORED, "installation_identity": True},
    )
    entry.add_to_hass(hass)
    with patch.object(HaPaneldClient, "async_get_health", side_effect=NoAnswerError()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        assert not warnings(hass)
        with patch.object(
            dt_util, "utcnow", return_value=dt_util.utcnow() + timedelta(days=1)
        ):
            await entry.runtime_data.coordinator.async_refresh()
            assert warnings(hass)


async def test_update_health_ends_silence(hass: HomeAssistant, hass_admin_user) -> None:
    """A verified update poll restarts the clock and clears an active Repair."""
    entry = await _load(hass, hass_admin_user.id)
    updates = entry.runtime_data.update_coordinator
    offline = {STORED: NoAnswerError()}
    now = dt_util.utcnow()
    with (
        patch.object(dt_util, "utcnow", side_effect=lambda: now),
        patch.object(HaPaneldClient, "async_get_health", return_value=HEALTH) as health,
    ):
        await _poll(hass, entry, offline)
        now += timedelta(hours=23, minutes=59)
        await updates.async_refresh()
        assert updates.restore_snapshot is not None
        now += timedelta(minutes=1)
        await _poll(hass, entry, offline)
        assert not warnings(hass)
        now += timedelta(days=1)
        await _poll(hass, entry, offline)
        assert warnings(hass)
        health.return_value = replace(HEALTH, discovery_id=OTHER_DID)
        await updates.async_refresh()
        assert warnings(hass)
        health.return_value = HEALTH
        await updates.async_refresh()
        assert not warnings(hass)
