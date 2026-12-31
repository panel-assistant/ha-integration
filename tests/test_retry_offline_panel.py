"""Try again on a failed update says so when the panel is offline."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.repairs_failure import (
    async_failure_events,
    async_record_update_failure,
)

from .test_availability import (  # noqa: F401
    STORED,
    UPDATE_ENTITY,
    _poll,
    _state,
    entry,
)
from .test_failure_repair_flow import repairs_ready  # noqa: F401
from .test_transport import HEALTH
from .test_webview_recovery_guidance import _retry


@pytest.mark.parametrize("offline", [False, True], ids=["online", "offline"])
async def test_try_again_on_a_failed_update_explains_why_nothing_was_updated(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    repairs_ready: None,  # noqa: F811
    hass_client: Any,
    offline: bool,
) -> None:
    """The panel stayed off after its update, and the owner presses Try again."""
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    await async_record_update_failure(
        hass,
        entry.entry_id,
        entry.title,
        "0.9.10",
        RuntimeError("the panel did not come back"),
    )
    await _poll(hass, entry, {STORED: CannotConnectError() if offline else HEALTH})
    assert (_state(hass, UPDATE_ENTITY) == STATE_UNAVAILABLE) is offline

    reported = await async_failure_events(hass, issue_id)
    admin = await hass_client()
    response = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    result = await _retry(hass, admin, await response.json())

    # Nothing was updated, so the Repair stays and the dialog gives the reason.
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    assert result["step_id"] == "retry_error", result["type"]
    if offline:
        assert result["errors"] == {"base": "retry_update_unavailable"}
        # Nothing new failed, so the Repair keeps the report of the update.
        assert await async_failure_events(hass, issue_id) == reported
