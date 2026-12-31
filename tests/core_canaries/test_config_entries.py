"""The config flow and saved-file parts of Core's config entries and sign-ins."""

from pathlib import Path
from typing import Any

import pytest
from homeassistant.auth.const import GROUP_ID_USER
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN

from . import core_part


@pytest.fixture
def hass_storage() -> dict[str, Any]:
    """Use Core's real files, in this run's disposable config directory."""
    return {}


async def _write_files(hass: HomeAssistant) -> None:
    """Have Core write its pending files now."""
    hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
    await hass.async_block_till_done()


async def test_a_waiting_card_can_be_retitled(hass: HomeAssistant) -> None:
    with core_part(
        "the live context in config_entries.flow.async_progress_by_handler",
        used_in="discovery.py",
        owners_lose="telling apart two discovered panels that have the same name",
    ):
        flows = hass.config_entries.flow
        await flows.async_init(DOMAIN, context={"source": SOURCE_USER})
        [card] = flows.async_progress_by_handler(DOMAIN)
        card["context"]["title_placeholders"] = {"name": "Hall (2)"}
        [shown] = flows.async_progress_by_handler(DOMAIN)
        assert shown["context"]["title_placeholders"] == {"name": "Hall (2)"}


async def test_saved_entries_can_be_read_back(hass: HomeAssistant) -> None:
    with core_part(
        "the .storage/core.config_entries file",
        used_in="removed_panels.py",
        owners_lose="a removed panel signing in again after it is added back",
    ):
        from homeassistant.config_entries import STORAGE_KEY

        from custom_components.panel_assistant.removed_panels import (
            _replacement_is_saved,
        )

        entry = MockConfigEntry(domain=DOMAIN, unique_id="did")
        entry.add_to_hass(hass)
        hass.config_entries.async_update_entry(entry, title="Hall")
        await _write_files(hass)
        path = hass.config.path(".storage", STORAGE_KEY)
        assert await hass.async_add_executor_job(
            _replacement_is_saved, path, entry.entry_id, "did"
        )


async def test_saved_sign_ins_can_be_read_back(hass: HomeAssistant) -> None:
    with core_part(
        "the .storage/auth and .storage/core.config_entries files",
        used_in="local_account.py",
        owners_lose="panels signing in with the account Panel Assistant keeps for them",
    ):
        from custom_components.panel_assistant.local_account import (
            _deletion_saved,
            _observe_auth,
        )

        entry = MockConfigEntry(domain=DOMAIN)
        entry.add_to_hass(hass)
        hass.config_entries.async_update_entry(entry, title="Hall")
        await hass.auth.async_create_user("The first user owns Home Assistant")
        user = await hass.auth.async_create_user(
            "Panels", group_ids=[GROUP_ID_USER], local_only=True
        )
        token = await hass.auth.async_create_refresh_token(
            user, client_id="http://panel/", client_name="marker"
        )
        await _write_files(hass)
        path = Path(hass.config.path(".storage", "auth"))

        def readable() -> bool:
            return _observe_auth(
                path,
                user.id,
                "http://panel/",
                token.id,
                "marker",
                present=True,
                require_expiry=True,
            ) and _deletion_saved(path, "someone else", {entry.entry_id})

        assert await hass.async_add_executor_job(readable)

        # A change to no field is our way to have Core save its sign-ins again.
        await hass.async_add_executor_job(path.unlink)
        await hass.auth.async_update_user(user)
        await _write_files(hass)
        assert await hass.async_add_executor_job(readable)
