"""The Repair asking to allow ADB updates goes once the panel needs no ADB."""

from contextlib import ExitStack
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from adb_shell.exceptions import DeviceAuthError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import provisioning
from custom_components.panel_assistant.build_feed import BuildFeedError
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.issue_ids import (
    adb_authorization_issue_id,
    panel_failure_issue_id,
)
from custom_components.panel_assistant.repairs_failure import (
    async_record_update_failure,
)
from custom_components.panel_assistant.repairs_update_route import (
    no_update_route_issue_id,
)
from custom_components.panel_assistant.status import PanelStatus
from custom_components.panel_assistant.update_errors import adb_authorization_error

from .test_feed_update import (
    APK,
    FEED_URL,
    FETCH,
    NAME,
    _feed_data,
    _health,
    _setup_patches,
    _update_state,
)

CLIENT = "custom_components.panel_assistant.client.HaPaneldClient"
CURRENT_APP = _health(NAME)
# An app on an older protocol: its health line names none.
OLDER_APP = replace(CURRENT_APP, protocol=None)
UPDATED_APP = replace(CURRENT_APP, version_code=772, build="1001")
DOWNLOADS = {"return_value": APK}
DOWNLOAD_FAILS = {"side_effect": BuildFeedError("no answer")}


def _status(capability: str) -> PanelStatus:
    return PanelStatus(
        warning_count=0, capability_count=0, install_capability=capability
    )


@pytest.mark.parametrize(
    ("before", "after", "capability", "download", "needs_adb"),
    [
        pytest.param(
            OLDER_APP, OLDER_APP, "none", DOWNLOADS, True, id="nothing-changed"
        ),
        pytest.param(
            OLDER_APP, UPDATED_APP, "api", DOWNLOADS, False, id="app-updated-by-hand"
        ),
        pytest.param(
            CURRENT_APP,
            CURRENT_APP,
            "api",
            DOWNLOADS,
            False,
            id="own-installer-came-back",
        ),
        pytest.param(
            CURRENT_APP,
            CURRENT_APP,
            "api",
            DOWNLOAD_FAILS,
            False,
            id="own-installer-came-back-and-the-new-build-cannot-be-downloaded",
        ),
    ],
)
async def test_the_allow_updates_repair_goes_once_the_panel_needs_no_adb(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    before: Any,
    after: Any,
    capability: str,
    download: dict[str, Any],
    needs_adb: bool,
) -> None:
    """The background check asked for it, so a later check must withdraw it.

    The panel has network ADB on and does not trust Home Assistant's key. No
    one presses Install and no one answers the Repair.
    """
    entry = MockConfigEntry(
        domain=DOMAIN, title="Study display", data={CONF_ADDRESS: "192.168.1.10"}
    )
    entry.add_to_hass(hass)
    device = MagicMock(
        connect=AsyncMock(side_effect=DeviceAuthError("No key available")),
        close=AsyncMock(),
    )
    monkeypatch.setattr(provisioning, "AdbDeviceAsync", lambda *_a, **_kw: device)
    health = AsyncMock(return_value=before)
    status = AsyncMock(return_value=_status("none"))

    def repair(issue_id: str) -> ir.IssueEntry | None:
        return ir.async_get(hass).async_get_issue(DOMAIN, issue_id)

    allow_updates = adb_authorization_issue_id(entry.entry_id)
    no_route = no_update_route_issue_id(entry.entry_id)

    with ExitStack() as stack:
        for context in (
            *_setup_patches(),
            patch(f"{CLIENT}.async_get_health", health),
            patch(f"{CLIENT}.async_get_status", status),
            patch(FETCH, AsyncMock(return_value=_feed_data(771, 772))),
            patch(
                "custom_components.panel_assistant.feed_coordinator.async_download_build",
                AsyncMock(**download),
            ),
        ):
            stack.enter_context(context)
        assert await async_setup_component(
            hass, DOMAIN, {DOMAIN: {"build_feed": str(FEED_URL)}}
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        assert entry.state is ConfigEntryState.LOADED
        device.connect.assert_awaited()
        assert repair(allow_updates) is not None
        assert repair(no_route) is not None

        health.return_value = after
        status.return_value = _status(capability)
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)
        polled = repair(allow_updates)
        sibling = repair(no_route)
        state = _update_state(hass, entry)

        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        reloaded = repair(allow_updates)
        assert await hass.config_entries.async_unload(entry.entry_id)

    assert state.attributes["installed_version"] == (
        f"{NAME} build {after.version_code}"
    )
    if capability == "api":
        # The poll did settle the panel's route: the other Repair went.
        offered = 772 if download is DOWNLOADS else 771
        assert state.attributes["latest_version"] == f"{NAME} build {offered}"
        assert sibling is None
    assert (polled is not None, reloaded is not None) == (needs_adb, needs_adb), (
        "'Allow updates' Repair shown after the (poll, reload)"
    )


async def test_a_failed_update_still_asks_for_the_approval_it_needs(
    hass: HomeAssistant,
) -> None:
    """A panel can install for itself and still have an update only ADB can finish.

    When its own installer refuses a build, Panel Assistant tries ADB, and the
    failed update's Repair then asks for the approval. A later check must not
    take that instruction away.
    """
    entry = MockConfigEntry(
        domain=DOMAIN, title="Study display", data={CONF_ADDRESS: "192.168.1.10"}
    )
    entry.add_to_hass(hass)
    health = AsyncMock(return_value=CURRENT_APP)
    status = AsyncMock(return_value=_status("api"))

    def failure() -> ir.IssueEntry | None:
        return ir.async_get(hass).async_get_issue(
            DOMAIN, panel_failure_issue_id(f"update:{entry.entry_id}")
        )

    with ExitStack() as stack:
        for context in (
            *_setup_patches(),
            patch(f"{CLIENT}.async_get_health", health),
            patch(f"{CLIENT}.async_get_status", status),
            patch(FETCH, AsyncMock(return_value=_feed_data(771, 772))),
            patch(
                "custom_components.panel_assistant.feed_coordinator.async_download_build",
                AsyncMock(return_value=APK),
            ),
        ):
            stack.enter_context(context)
        assert await async_setup_component(
            hass, DOMAIN, {DOMAIN: {"build_feed": str(FEED_URL)}}
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        await async_record_update_failure(
            hass,
            entry.entry_id,
            entry.title,
            f"{NAME} build 772",
            adb_authorization_error(hass, entry.entry_id, entry.title),
        )
        raised = failure()
        assert raised is not None
        assert raised.translation_key == "installer_failure_adb_authorization"

        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)

        kept = failure()
        assert kept is not None
        assert kept.translation_key == "installer_failure_adb_authorization"
        assert await hass.config_entries.async_unload(entry.entry_id)
