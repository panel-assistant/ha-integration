"""Clear error keeps the first failed build after many later, different failures."""

from dataclasses import replace
from datetime import UTC
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.util import dt as dt_util

try:
    from homeassistant.components.update import async_install
except ImportError:
    from homeassistant.components.update.services import _async_install as async_install

from custom_components.panel_assistant import device_setup, update_route
from custom_components.panel_assistant.build_feed import BuildFeed
from custom_components.panel_assistant.client import PanelHealth
from custom_components.panel_assistant.const import CONF_DEVICE_SETUP_AWAITS
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.repairs_failure import (
    async_failure_events,
    panel_failure_issue_id,
)
from custom_components.panel_assistant.status import PanelStatus
from tests.test_one_repair_failed_update import (  # noqa: F401
    SETUP,
    TARGET,
    UPDATE,
    Panel,
    panel,
)
from tests.test_update_failure_repairs import _entity


@pytest.mark.parametrize("later_failures", [15, 16], ids=["control", "history-full"])
async def test_clear_keeps_initial_unconfirmed_signed_build(
    panel: Panel,  # noqa: F811
    later_failures: int,
) -> None:
    await panel.restart_interrupted_update()
    assert panel.visible() == {UPDATE}
    assert panel.owed() == device_setup.OWED_UPDATE

    entity, _ = _entity(panel.hass, feed=True)
    entity._entry_id = panel.entry.entry_id
    entity.entity_id = panel.entity_id
    panel.entry.runtime_data = SimpleNamespace(coordinator=entity.coordinator)
    snapshot = entity.coordinator.data
    entity.coordinator.data = replace(
        snapshot,
        health=replace(
            snapshot.health, version="1.0.6", version_code=1400, build="1400"
        ),
    )
    feed = entity._offer.feed
    builds = tuple(
        replace(feed.data.builds[0], version_name="1.0.6", version_code=code)
        for code in range(1401, 1417)
    )
    feed.data = BuildFeed(channel="maintainer", builds=builds)
    entity._async_install_route = AsyncMock(
        return_value=(update_route.ROUTE_STAGED, None, None)
    )
    delivery = entity._delivery.async_deliver_build = AsyncMock(
        side_effect=OSError("delivery unavailable")
    )
    for code in range(1401, 1401 + later_failures):
        with pytest.raises(OSError, match="delivery unavailable"):
            await async_install(
                entity, SimpleNamespace(data={"version": str(code), "backup": False})
            )
        assert delivery.await_args.args[1].descriptor.version_code == code
        await panel.settle()
        assert panel.visible() == {UPDATE}
        assert panel.owed() == device_setup.OWED_UPDATE

    issue = panel_failure_issue_id(f"update:{panel.entry.entry_id}")
    saved = [
        event["target_version"]
        for event in await async_failure_events(panel.hass, issue)
        if event["kind"] == "update"
    ]
    await panel.clear_error()
    awaiting_before_poll = panel.entry.data.get(CONF_DEVICE_SETUP_AWAITS)
    client = SimpleNamespace(
        address="panel.local",
        async_get_health=AsyncMock(),
        async_get_status=AsyncMock(return_value=PanelStatus(0, 0)),
        async_get_version_code=AsyncMock(),
    )
    coordinator = HaPaneldDataUpdateCoordinator(
        panel.hass, client, panel.entry.entry_id
    )

    async def poll(version, code):
        client.async_get_health.return_value = PanelHealth(
            version=version,
            version_code=code,
            panel_id="alpha",
            discovery_id=panel.entry.unique_id,
            build=str(code),
            config_hash="abcd",
            protocol=(5, 5),
        )
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        await panel.settle()

    await poll("1.0.6", 1416)
    shown_before_target = panel.visible()
    waiting_before_target = panel.entry.data.get(CONF_DEVICE_SETUP_AWAITS)
    await poll("1.0.7", 1500)
    assert panel.visible() == {SETUP}
    panel.entry.mock_state(panel.hass, ConfigEntryState.NOT_LOADED)
    await panel.hass.async_stop(force=True)
    dt_util.set_default_time_zone(UTC)
    assert shown_before_target == set(), (
        f"{TARGET} still unconfirmed; saved={saved}; "
        f"before_poll={awaiting_before_poll}; "
        f"after_poll={waiting_before_target}; shown={shown_before_target}"
    )
