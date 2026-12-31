"""An app update's own restart is not reported as a panel health error."""

import logging
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import update_coordinator

from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    NoAnswerError,
)

from .test_permission_repairs import HEALTH, _panel
from .test_update_failure_repairs import _entity

COORDINATOR_LOGGER = "custom_components.panel_assistant.coordinator"


@pytest.mark.parametrize("updating", [True, False])
async def test_restart_during_a_driven_update_logs_no_error(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture, updating: bool
) -> None:
    _entry, coordinator = _panel(hass)
    entity, _client = _entity(hass)
    # The update entity's progress drives this panel's coordinator.
    entity._progress._coordinator = coordinator
    with (
        patch.object(
            coordinator.client, "async_get_health", AsyncMock(return_value=HEALTH)
        ),
        patch.object(
            coordinator.client,
            "async_get_status",
            AsyncMock(side_effect=CannotConnectError),
        ),
    ):
        await coordinator.async_refresh()
    assert coordinator.last_update_success
    if updating:
        entity._progress.begin(hass, "0.9.9", "0.9.10")
    caplog.clear()
    with (
        caplog.at_level(logging.DEBUG, COORDINATOR_LOGGER),
        patch.object(
            coordinator.client,
            "async_get_health",
            AsyncMock(side_effect=NoAnswerError),
        ),
    ):
        # The app restarts into the new build and cannot answer for a while.
        await coordinator.async_refresh()
    entity._progress.end()
    assert not coordinator.last_update_success
    failures = [
        record
        for record in caplog.records
        if record.name == COORDINATOR_LOGGER
        and (
            "Error fetching" in record.getMessage()
            or "is unavailable" in record.getMessage()
        )
    ]
    if updating:
        assert failures == []
    else:
        # Home Assistant 2026.12 logs an unreachable panel at info level.
        level = (
            logging.INFO
            if hasattr(update_coordinator, "UpdateFailedUnreachable")
            else logging.ERROR
        )
        assert [record.levelno for record in failures] == [level], failures
    # After the update ends, failures are reported again.
    assert not coordinator.expected_restart
