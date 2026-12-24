"""The Backups tab names a panel as the rest of the sidebar does.

An owner renames a panel's device in Home Assistant. The All panels overview
shows that name, so the Backups tab must show it too, also after the panel is
removed and only its kept backups remain.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.panel_backup import PanelBackupStore
from custom_components.panel_assistant.panel_backup_reclaim import async_follow_reclaim

from .test_availability import _load
from .test_panel_backup_store import _archive

SETUP_NAME = "alpha"
OWNER_NAME = "Living room"


async def _call(client: Any, **message: Any) -> Any:
    await client.send_json_auto_id(message)
    reply = await client.receive_json()
    assert reply["success"], reply
    return reply["result"]


async def _overview_name(hass: HomeAssistant, hass_ws_client: Any) -> str:
    client = await hass_ws_client(hass)
    await _call(client, type=f"{DOMAIN}/overview")
    (card,) = (await client.receive_json())["event"]["panels"]
    await client.close()
    return card["title"]


async def _backups_row(client: Any) -> dict[str, Any]:
    (row,) = (await _call(client, type=f"{DOMAIN}/panel_backups"))["panels"]
    assert len(row["snapshots"]) == 1
    return row


async def _panel_with_a_backup(
    hass: HomeAssistant, hass_ws_client: Any, user_id: str
) -> tuple[MockConfigEntry, Any]:
    """One loaded panel, backed up by the owner from the Backups tab."""
    assert await async_setup_component(hass, "config", {})
    entry = await _load(hass, user_id)
    client = await hass_ws_client(hass)
    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_backup_panel",
        AsyncMock(return_value=_archive("1")),
    ):
        await _call(
            client, type=f"{DOMAIN}/panel_backups/back_up", entry_id=entry.entry_id
        )
    return entry, client


async def _rename(hass: HomeAssistant, client: Any, entry: MockConfigEntry) -> None:
    """Rename the device as Home Assistant's own device page does."""
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    assert device is not None
    await _call(
        client,
        type="config/device_registry/update",
        device_id=device.id,
        name_by_user=OWNER_NAME,
    )
    await hass.async_block_till_done()


@pytest.mark.parametrize("renamed", [False, True], ids=["not-renamed", "renamed"])
async def test_backups_tab_shows_the_name_the_overview_shows(
    hass: HomeAssistant, hass_ws_client: Any, hass_read_only_user: Any, renamed: bool
) -> None:
    entry, client = await _panel_with_a_backup(
        hass, hass_ws_client, hass_read_only_user.id
    )
    if renamed:
        await _rename(hass, client, entry)
    expected = OWNER_NAME if renamed else SETUP_NAME

    assert await _overview_name(hass, hass_ws_client) == expected
    assert (await _backups_row(client))["name"] == expected


@pytest.mark.parametrize("renamed", [False, True], ids=["not-renamed", "renamed"])
async def test_a_removed_panels_backups_keep_the_name_it_had(
    hass: HomeAssistant, hass_ws_client: Any, hass_read_only_user: Any, renamed: bool
) -> None:
    entry, client = await _panel_with_a_backup(
        hass, hass_ws_client, hass_read_only_user.id
    )
    if renamed:
        await _rename(hass, client, entry)
    expected = OWNER_NAME if renamed else SETUP_NAME
    assert await _overview_name(hass, hass_ws_client) == expected

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    row = await _backups_row(client)
    assert row["removed_at"] is not None
    assert row["name"] == expected


@pytest.mark.parametrize("renamed", [False, True], ids=["not-renamed", "renamed"])
async def test_the_cleanup_repair_names_the_panel_the_backups_tab_shows(
    hass: HomeAssistant, hass_ws_client: Any, hass_read_only_user: Any, renamed: bool
) -> None:
    entry, client = await _panel_with_a_backup(
        hass, hass_ws_client, hass_read_only_user.id
    )
    if renamed:
        await _rename(hass, client, entry)
    with patch.object(PanelBackupStore, "reclaim_attention", return_value={"1"}):
        async_follow_reclaim(hass, entry.entry_id)

    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, f"panel_backup_reclaim_attention_{entry.entry_id}"
    )
    assert issue is not None
    assert issue.translation_placeholders is not None
    assert issue.translation_placeholders["panel"] == (
        OWNER_NAME if renamed else SETUP_NAME
    )
