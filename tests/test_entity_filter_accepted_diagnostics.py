"""Read the last accepted filter tuple through the regular admin HTTP route."""

from datetime import datetime
from typing import Any

import pytest
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant.entity_filter_transport import (
    async_setup_native_filter_transport,
)
from tests.test_entity_filter_native_registration import _hello_result
from tests.test_entity_filter_observations import Core
from tests.test_entity_filter_observations import core as core
from tests.test_entity_filter_observations import hass_storage as hass_storage
from tests.test_entity_filter_transport import _applied, _report, _send
from tests.test_transport import entry as entry


@pytest.mark.parametrize("end", ["disconnect", "replace", "revoke"])
async def test_admin_diagnostics_show_only_current_accepted_filter_status(
    core: Core, entry: Any, hass_client: Any, hass_read_only_access_token: str, end: str
) -> None:
    hass = core.hass
    async_setup_native_filter_transport(hass, entry_ids=frozenset({entry.entry_id}))
    assert await async_setup_component(hass, "diagnostics", {})
    admin = await hass_client()
    panel = await core.clients(hass, hass_read_only_access_token)
    token = (await _hello_result(panel))["session"]

    async def transport() -> dict[str, Any]:
        response = await admin.get(f"/api/diagnostics/config_entry/{entry.entry_id}")
        assert response.status == 200
        return (await response.json())["data"]["transport"]

    assert "filter_status" not in await transport()
    applied = _applied(
        authority="server",
        hash="0123456789abcdef",
        count=7,
        stream="filtered",
        pending="fedcba9876543210",
    )
    report = await _send(panel, _report(token, applied=applied))
    assert report["success"], report
    record = (await transport())["filter_status"]
    assert record == {"applied": applied, "received_at": record["received_at"]}
    assert datetime.fromisoformat(record["received_at"]).utcoffset() is not None
    if end == "disconnect":
        await panel.close()
        await hass.async_block_till_done()
    elif end == "replace":
        replacement = await core.clients(hass, hass_read_only_access_token)
        assert (await _hello_result(replacement))["session"] != token
    else:
        async_setup_native_filter_transport(hass)
    assert "filter_status" not in await transport()
