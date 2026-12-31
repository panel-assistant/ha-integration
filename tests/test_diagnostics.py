"""Diagnostics downloaded from Home Assistant."""

from http import HTTPStatus
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.diagnostics import REDACTED
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import (
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
)


@pytest.mark.parametrize("loaded", [True, False])
@pytest.mark.parametrize(
    ("key", "identifier"),
    [
        (CONF_LOCAL_ACCOUNT_SETUP_DID, "a" * 64),
        (CONF_LOCAL_ACCOUNT_REFRESH_ID, "b" * 32),
    ],
)
async def test_diagnostics_download_redacts_local_account_binding(
    hass: HomeAssistant,
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    loaded: bool,
    key: str,
    identifier: str,
) -> None:
    """Pending setup and managed sign-in IDs stay private in support downloads."""
    monkeypatch.setattr(
        HaPaneldClient, "async_get_health", AsyncMock(side_effect=CannotConnectError)
    )
    assert await async_setup_component(hass, "diagnostics", {})
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Panel",
        data={CONF_ADDRESS: "panel.local"},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    if not loaded:
        assert await hass.config_entries.async_unload(entry.entry_id)
    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, key: identifier, CONF_TRANSPORT_USER_ID: "c" * 32},
    )

    client = await hass_client()
    response = await client.get(f"/api/diagnostics/config_entry/{entry.entry_id}")
    assert response.status == HTTPStatus.OK
    payload = await response.json()
    assert ("state" not in payload["data"]) is loaded
    assert identifier not in await response.text()
    assert payload["data"]["entry"][key] == REDACTED
    assert payload["data"]["entry"][CONF_TRANSPORT_USER_ID] == REDACTED
