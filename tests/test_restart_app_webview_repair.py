"""Restart app stays steady while an unfinished WebView update waits."""

from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import EVENT_STATE_CHANGED, STATE_UNAVAILABLE
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant.const import DEFAULT_SCAN_INTERVAL, DOMAIN
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id

from .test_native import DESCRIPTORS, _setup, panel_patches
from .test_transport import WsClientFactory
from .test_transport_commands import _connect, _entity_id
from .test_webview import observation, status


@pytest.fixture
async def native(hass: HomeAssistant, hass_read_only_user: Any) -> MockConfigEntry:
    """A bound entry."""
    return await _setup(hass, hass_read_only_user.id)


@pytest.mark.parametrize("unfinished", [False, True], ids=["finished", "unfinished"])
async def test_restart_app_stays_available_while_a_webview_repair_waits(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    unfinished: bool,
) -> None:
    """Polling a panel whose WebView Repair is already open changes no button."""
    document = observation(
        "deferred" if unfinished else "installed", eligible=unfinished
    )
    if unfinished:
        document["transaction"].update(reason="download_failed", cause="unreachable")
    get_status = AsyncMock(return_value=status(document))
    issue = (DOMAIN, panel_failure_issue_id(f"update:{native.entry_id}"))
    now = dt_util.utcnow()

    async def poll() -> None:
        """Let the panel's next scheduled status poll run."""
        nonlocal now
        reads = get_status.await_count
        now += DEFAULT_SCAN_INTERVAL + timedelta(seconds=1)
        async_fire_time_changed(hass, now)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert get_status.await_count > reads
        assert native.runtime_data.coordinator.last_update_success

    with (
        panel_patches(),
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_status",
            get_status,
        ),
    ):
        await _connect(
            hass, hass_ws_client, hass_read_only_access_token, channels=DESCRIPTORS
        )
        button = _entity_id(hass, native, "restart_app")
        # The first poll opens the Repair, when there is one to open.
        await poll()
        assert (issue in ir.async_get(hass).issues) is unfinished
        before = hass.states.get(button).state
        assert before != STATE_UNAVAILABLE

        history: list[str | None] = []

        @callback
        def record(event: Event[EventStateChangedData]) -> None:
            if event.data["entity_id"] == button:
                new = event.data["new_state"]
                history.append(None if new is None else new.state)

        hass.bus.async_listen(EVENT_STATE_CHANGED, record)
        await poll()
        await poll()

    assert (issue in ir.async_get(hass).issues) is unfinished
    assert hass.states.get(button).state == before
    assert history == []
