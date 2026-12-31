"""A panel its owner switched off has no Repairs left to act on."""

import json
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import frame
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import coordinator as coordinator_module
from custom_components.panel_assistant import update_route
from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
)
from custom_components.panel_assistant.repairs_update_route import (
    async_reconcile_update_route_issue,
)
from custom_components.panel_assistant.status import parse_status_response

from .test_availability import _load as _load_for_account
from .test_local_account_owner_recovery import _reopen_core
from .test_management import HEALTH_LINE, MANAGED, _connect, _http_blocked
from .test_permission_repairs import HELD
from .test_transport import DID, HEALTH, WsClientFactory

HEALTHY: dict[str, Any] = {
    "permissions": HELD,
    "root_lost_since_boot": False,
    "install_capability": "api",
}
FAULTY: dict[str, Any] = {
    "permissions": {**HELD, "camera": "missing"},
    "root_lost_since_boot": True,
    "proximity": {"state": "calibration_required"},
    "install_capability": "none",
}


@pytest.fixture
def hass_storage() -> dict:
    """Let the disposable Core write and reopen its real stores."""
    return {}


@asynccontextmanager
async def _core(config_dir: Path) -> AsyncIterator[HomeAssistant]:
    """Start Core with the Repairs it stored; the test Core keeps none itself."""
    async with _reopen_core(config_dir) as hass:
        frame.async_setup(hass)
        hass.data.pop(ir.DATA_REGISTRY)
        await ir.async_load(hass)
        yield hass


def _listed(hass: HomeAssistant) -> set[str | None]:
    """What Settings > Repairs lists for Panel Assistant."""
    return {
        issue.translation_key
        for (domain, _), issue in ir.async_get(hass).issues.items()
        if domain == DOMAIN and issue.active
    }


@contextmanager
def _answers(fields: dict[str, Any], protocol: tuple[int, int]) -> Iterator[None]:
    status = parse_status_response(
        json.dumps({"warnings": [], "capabilities": [], **fields})
    )
    with (
        patch.object(
            HaPaneldClient,
            "async_get_health",
            AsyncMock(return_value=replace(HEALTH, protocol=protocol)),
        ),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=status)
        ),
        # The panel's ADB refuses Home Assistant's key.
        patch.object(
            update_route,
            "async_probe_install_target",
            AsyncMock(
                return_value=InstallTargetProbe(
                    state=InstallTargetState.ADB_UNAUTHORIZED
                )
            ),
        ),
    ):
        yield


async def _load(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        minor_version=3,
        title="Kitchen",
        unique_id=DID,
        data={"address": "192.168.1.10"},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry


@pytest.mark.parametrize(
    ("fields", "protocol", "raised"),
    [
        pytest.param(HEALTHY, (5, 5), set(), id="healthy"),
        pytest.param(
            FAULTY,
            (1, 1),
            {
                "panel_permissions",
                "panel_root_lost",
                "panel_proximity_setup",
                "panel_app_too_old",
                "no_update_route",
            },
            id="faulty",
        ),
    ],
)
async def test_disabling_a_panel_withdraws_its_repairs(
    tmp_path: Path,
    fields: dict[str, Any],
    protocol: tuple[int, int],
    raised: set[str],
) -> None:
    """Nothing asks the owner to mend a panel they disabled, now or after a restart."""
    with _answers(fields, protocol):
        async with _core(tmp_path) as hass:
            entry = await _load(hass)
            assert _listed(hass) == raised
            await hass.config_entries.async_set_disabled_by(
                entry.entry_id, ConfigEntryDisabler.USER
            )
            await hass.async_block_till_done()
            after_disabling = _listed(hass)

        async with _core(tmp_path) as hass:
            (entry,) = hass.config_entries.async_entries(DOMAIN)
            assert entry.disabled_by is ConfigEntryDisabler.USER
            # Another panel's entry loads the integration at a real start.
            assert await async_setup_component(hass, DOMAIN, {})
            await hass.async_block_till_done()
            after_restart = _listed(hass)

    assert {"disabled": after_disabling, "restarted": after_restart} == {
        "disabled": set(),
        "restarted": set(),
    }


async def test_disabling_a_panel_that_is_waiting_to_load_withdraws_its_repairs(
    tmp_path: Path,
) -> None:
    """Home Assistant never unloads an entry that is waiting to load again."""
    with _answers(FAULTY, (1, 1)):
        async with _core(tmp_path) as hass:
            entry = await _load(hass)
            assert await hass.config_entries.async_unload(entry.entry_id)
            entry.mock_state(hass, ConfigEntryState.SETUP_RETRY)
            assert "panel_permissions" in _listed(hass)

            await hass.config_entries.async_set_disabled_by(
                entry.entry_id, ConfigEntryDisabler.USER
            )
            await hass.async_block_till_done()

            assert _listed(hass) == set()


async def test_a_panel_disabled_before_the_upgrade_loses_its_repairs_at_startup(
    tmp_path: Path,
) -> None:
    """An earlier version left them behind, so only startup can withdraw them."""
    async with _core(tmp_path) as hass:
        entry = MockConfigEntry(
            domain=DOMAIN,
            minor_version=3,
            title="Kitchen",
            unique_id=DID,
            data={"address": "192.168.1.10"},
            disabled_by=ConfigEntryDisabler.USER,
        )
        entry.add_to_hass(hass)
        async_reconcile_update_route_issue(hass, entry, has_route=False, status=None)
        assert _listed(hass) == {"no_update_route"}

        assert await async_setup_component(hass, DOMAIN, {})
        await hass.async_block_till_done()

        assert _listed(hass) == set()


async def _disable(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_set_disabled_by(
        entry.entry_id, ConfigEntryDisabler.USER
    )
    assert _listed(hass) == set()


async def test_a_status_read_from_before_the_disabling_raises_nothing(
    tmp_path: Path,
) -> None:
    """A Repair's own check can still wait for the panel when it is disabled."""
    with _answers(FAULTY, (1, 1)):
        async with _core(tmp_path) as hass:
            entry = await _load(hass)
            late = await HaPaneldClient.async_get_status(None)

            async def answer_after_disabling(**_: Any) -> Any:
                await _disable(hass, entry)
                return late

            with patch.object(
                HaPaneldClient, "async_get_status", side_effect=answer_after_disabling
            ):
                await entry.runtime_data.coordinator.async_refresh()
            await hass.async_block_till_done()

            assert entry.disabled_by is ConfigEntryDisabler.USER
            assert _listed(hass) == set()


async def test_an_update_check_from_before_the_disabling_raises_nothing(
    tmp_path: Path,
) -> None:
    """An owner's refresh of the update entity can outlast the entry too."""
    with _answers(FAULTY, (5, 5)):
        async with _core(tmp_path) as hass:
            entry = await _load(hass)
            (entity_id,) = hass.states.async_entity_ids("update")
            entity = hass.data["entity_components"]["update"].get_entity(entity_id)

            async def refused_after_disabling(*_: Any, **__: Any) -> InstallTargetProbe:
                await _disable(hass, entry)
                return InstallTargetProbe(state=InstallTargetState.ADB_UNAUTHORIZED)

            with patch.object(
                update_route,
                "async_probe_install_target",
                side_effect=refused_after_disabling,
            ) as probe:
                await entity._async_refresh_route()
            await hass.async_block_till_done()

            probe.assert_awaited()
            assert entry.disabled_by is ConfigEntryDisabler.USER
            assert _listed(hass) == set()


async def test_a_session_read_from_before_the_disabling_raises_nothing(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    """The same answer can come over the panel's own session."""
    entry = await _load_for_account(hass, hass_read_only_user.id)
    snapshot = {
        "health": HEALTH_LINE,
        "status": json.dumps({"warnings": [], "capabilities": [], **FAULTY}),
    }

    async def answer_after_disabling(*_: Any, **__: Any) -> dict[str, str]:
        await _disable(hass, entry)
        return snapshot

    with _http_blocked():
        await entry.runtime_data.coordinator.async_refresh()
        panel = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, MANAGED
        )
        await panel.answer(await panel.manage(), "applied", result=snapshot)
        await hass.async_block_till_done()
        assert "panel_permissions" in _listed(hass)

        with patch.object(
            coordinator_module, "async_manage", side_effect=answer_after_disabling
        ) as manage:
            await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()

    manage.assert_awaited()
    assert entry.disabled_by is ConfigEntryDisabler.USER
    assert _listed(hass) == set()
