"""Clear error on an unfinished WebView update, seen across the next poll."""

from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir

from custom_components.panel_assistant.client import normalize_address
from custom_components.panel_assistant.const import DOMAIN

from .test_panel_install_failure_repair import repairs_ready  # noqa: F401
from .test_webview import observation, status
from .test_webview_update_outcomes import _install, _native


@pytest.mark.usefixtures("repairs_ready")
@pytest.mark.parametrize("started_by", ["poll-found-it", "app-update", "webview-only"])
async def test_an_unfinished_webview_update_stays_cleared_at_the_next_poll(
    hass: HomeAssistant, hass_client: Any, started_by: str
) -> None:
    """One Clear error is enough while the panel reports the same failed attempt.

    ``poll-found-it`` is the control: no update from here names an app build.
    """
    entity, client, entry, issue_id = _native(hass)
    coordinator = entity.coordinator
    coordinator._entry_id = entry.entry_id
    document = observation()

    def fail(request_id: str) -> None:
        document.update(observation("deferred"))
        document["transaction"].update(
            request_id=request_id, reason="download_failed", cause="unreachable"
        )

    async def manage(
        _hass: Any, _session: Any, operation: str, *, args: Any = None, **_: Any
    ) -> Any:
        if operation == "webview.install":
            fail(args["request_id"])
        return document

    async def read_status(**_: Any) -> Any:
        return replace(status(document), home_ui={"state": "ready"})

    async def poll() -> None:
        client.async_get_health = AsyncMock(
            return_value=replace(coordinator.data.health, discovery_id=entry.unique_id)
        )
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert coordinator.data.status is not None
        await hass.async_block_till_done()

    def shown() -> bool:
        return ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

    client.address = normalize_address(entry.data[CONF_ADDRESS])
    client.async_get_status = AsyncMock(side_effect=read_status)
    if started_by != "app-update":
        # The panel already runs the newest app.
        coordinator.data = replace(
            coordinator.data,
            health=replace(coordinator.data.health, version="0.9.10", version_code=102),
        )
        await poll()
        assert not shown()
    if started_by == "poll-found-it":
        fail("attempt-the-panel-kept")
    else:
        with pytest.raises(HomeAssistantError) as raised:
            await _install(hass, entity, entry, manage)
        assert raised.value.translation_key == "update_webview_unfinished"
        assert entity._delivery.async_deliver_build.await_count == (
            started_by == "app-update"
        )
    assert coordinator.data.health.version == "0.9.10"
    # The panel is polled with the Repair open, as it is every 30 seconds.
    await poll()
    assert shown()

    admin = await hass_client()
    response = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    url = f"/api/repairs/issues/fix/{(await response.json())['flow_id']}"
    response = await admin.post(url, json={"next_step_id": "clear_error"})
    assert (await response.json())["step_id"] == "clear_error"
    response = await admin.post(url, json={})
    assert (await response.json())["type"] == "create_entry"
    await hass.async_block_till_done()
    assert not shown()

    await poll()

    assert not shown(), "the Repair the owner cleared is back at the next poll"
