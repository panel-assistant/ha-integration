"""An uncorrelated panel status cannot settle an accepted update."""

from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.panel_assistant.client import PanelInstallStatus
from custom_components.panel_assistant.repairs_failure import async_unproven_app_builds

from .test_failure_repair_flow import repairs_ready  # noqa: F401
from .test_feed_update import _entity, delivery  # noqa: F401
from .test_panel_install_failure_repair import _register_update
from .test_update_finished_proofs import added  # noqa: F401


@pytest.mark.usefixtures("delivery", "repairs_ready")
async def test_update_install_keeps_delivery_when_legacy_status_is_uncorrelated(
    hass: HomeAssistant,
    added: list[Any],  # noqa: F811
) -> None:
    entity, client = _entity(hass)
    entity_id = await _register_update(hass, entity, added)
    client.async_commit_apk.return_value = None
    entity.coordinator.async_request_refresh = AsyncMock()
    entity._update_coordinator.async_request_refresh = AsyncMock()
    client.async_get_panel_install_status.side_effect = [
        PanelInstallStatus(
            running=False,
            component="APK",
            message="install outcome unknown: dropped reply",
            install_reason="unknown_reply",
        ),
        PanelInstallStatus(
            running=False,
            component="APK",
            message="A separate update ran out of space",
            install_reason="no_space",
        ),
    ]

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "update", "install", {"entity_id": entity_id}, blocking=True
        )
    client.async_commit_apk.assert_awaited_once()
    assert client.async_get_panel_install_status.await_count == 2
    assert entity.installed_version.endswith("771")
    assert (await async_unproven_app_builds(hass, ["entry-id"])).get("entry-id")
