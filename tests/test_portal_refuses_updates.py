"""A Meta Portal whose package verifier is on refuses the app's own updates."""

import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.panel_assistant import update_progress, update_staging
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.client import (
    StagedApk,
    parse_panel_install_status,
)
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.failure_restore import (
    async_restore_update_failure,
)
from custom_components.panel_assistant.failure_store import async_setup_update_pending
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
)
from custom_components.panel_assistant.release import _RELEASE_SIGNER_CERTIFICATE_SHA256
from custom_components.panel_assistant.status import PanelDevice
from custom_components.panel_assistant.update_errors import PanelNoSpaceError
from tests.test_failure_repair_flow import repairs_ready  # noqa: F401
from tests.test_update_adb_route import route  # noqa: F401

ISSUE = panel_failure_issue_id("update:entry-id")
ATTEMPT = "d724ba94-07f1-4369-b519-19010b2b0f86"
CODE = "INSTALL_FAILED_VERIFICATION_FAILURE"
#: What apps up to 1.1.0-rc1 say, and what later ones do.
OLD_APP = (
    "update not installed: cancelled on the panel or refused by its package "
    f"verifier ({CODE})"
)
NEW_APP = (
    f"install blocked on the panel (Android's package verifier refused it: {CODE})"
)
CANCELLED = (
    "update not installed: cancelled on the panel or refused by its package "
    "verifier (INSTALL_FAILED_ABORTED: User rejected permissions)"
)
OLD_PORTAL = {"panel_assistant_device": PanelDevice(manufacturer="Meta")}
NO_ADB = InstallTargetProbe(state=InstallTargetState.ADB_UNREACHABLE)
UNAUTHORIZED = InstallTargetProbe(state=InstallTargetState.ADB_UNAUTHORIZED)

pytestmark = pytest.mark.usefixtures("repairs_ready")


@pytest.fixture
def portal(
    route: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> SimpleNamespace:
    """A panel that takes updates itself, and ends each with ``portal.message``."""
    portal = route
    portal.message = OLD_APP
    portal.probe_target.return_value = NO_ADB
    portal.client.async_stage_apk.return_value = StagedApk(
        token="token-1",
        package=PACKAGE_ID,
        version="0.9.7-rc4",
        signer=_RELEASE_SIGNER_CERTIFICATE_SHA256,
    )
    portal.client.async_commit_apk.return_value = ATTEMPT

    async def install_status() -> Any:
        return parse_panel_install_status(
            json.dumps(
                {
                    "running": False,
                    "component": "APK",
                    "message": portal.message
                    if portal.client.async_commit_apk.await_count
                    else "",
                    "attempt_id": ATTEMPT,
                }
            ).encode()
        )

    portal.client.async_get_panel_install_status.side_effect = install_status
    monkeypatch.setattr(update_staging, "async_store_panel_backup", AsyncMock())
    monkeypatch.setattr(update_progress, "_ANDROID_PACKAGE_INSTALL_MAX_SECONDS", 0.3)
    monkeypatch.setattr(update_progress, "_RESTART_HEALTH_GRACE_SECONDS", 0)
    monkeypatch.setattr(update_progress, "_UPDATE_RECHECK_SECONDS", 0)

    def reports(**status: Any) -> None:
        coordinator = portal.entity.coordinator
        coordinator.data = replace(
            coordinator.data,
            status=replace(
                coordinator.data.status, **{"install_capability": "api", **status}
            ),
        )

    portal.reports = reports
    return portal


async def _refused(portal: SimpleNamespace) -> HomeAssistantError:
    with pytest.raises(HomeAssistantError) as error:
        await portal.entity.async_install(None, False)
    return error.value


async def _listed(hass: HomeAssistant, hass_ws_client: Any) -> str | None:
    """The translation key Home Assistant lists for the panel's update Repair."""
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "repairs/list_issues"})
    issues = (await client.receive_json())["result"]["issues"]
    return next(
        (issue["translation_key"] for issue in issues if issue["issue_id"] == ISSUE),
        None,
    )


async def _guidance(hass_client: Any) -> str:
    client = await hass_client()
    response = await client.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": ISSUE}
    )
    menu = await response.json()
    assert "retry" in menu["menu_options"], menu
    return menu["description_placeholders"]["panel_install_guidance"]


@pytest.mark.parametrize(
    ("message", "status"),
    [
        pytest.param(OLD_APP, OLD_PORTAL, id="old_app"),
        pytest.param(NEW_APP, {"device_codename": "omni"}, id="new_app"),
    ],
)
async def test_a_refusal_names_the_portal_setup_and_how_to_run_it_again(
    hass: HomeAssistant,
    hass_client: Any,
    hass_ws_client: Any,
    portal: SimpleNamespace,
    message: str,
    status: dict[str, Any],
) -> None:
    portal.reports(**status)
    portal.message = message

    error = await _refused(portal)

    assert error.translation_key == "update_failed_on_panel"
    assert "cancelled" not in str(error)
    portal.client.async_commit_apk.assert_awaited_once()
    # The refusal is final, so nothing keeps waiting for that build.
    health = portal.entity.coordinator.data.health
    assert not await async_setup_update_pending(hass, "entry-id", health)
    for restarted in (False, True):
        if restarted:
            await async_restore_update_failure(hass, "entry-id")
        assert await _listed(hass, hass_ws_client) == "installer_failure_update_panel"
        guidance = await _guidance(hass_client)
        assert "Meta Portal setup" in guidance
        assert "Install using USB on this computer" in guidance


@pytest.mark.parametrize(
    ("message", "status"),
    [
        pytest.param(CANCELLED, OLD_PORTAL, id="cancelled_on_a_portal"),
        pytest.param(OLD_APP, {}, id="another_panels_verifier"),
    ],
)
async def test_other_unfinished_installs_do_not_name_the_portal_setup(
    hass: HomeAssistant,
    hass_ws_client: Any,
    portal: SimpleNamespace,
    message: str,
    status: dict[str, Any],
) -> None:
    portal.reports(**status)
    portal.message = message

    assert (await _refused(portal)).translation_key == "update_refused_by_panel"

    assert await _listed(hass, hass_ws_client) == "installer_failure_update"
    await _refused(portal)
    portal.probe_target.assert_not_awaited()


async def test_after_a_refusal_the_update_goes_over_adb_once_it_is_on(
    hass: HomeAssistant,
    hass_ws_client: Any,
    portal: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What the Repair asks for works: ADB back on, then the update again."""
    portal.reports(**OLD_PORTAL)
    await _refused(portal)
    portal.adb_install.assert_not_awaited()

    # Debugging is on, but the panel has not allowed this Home Assistant yet.
    portal.probe_target.return_value = UNAUTHORIZED
    assert (await _refused(portal)).translation_key == "adb_authorization_required"
    assert await _listed(hass, hass_ws_client) == "installer_failure_adb_authorization"

    portal.probe_target.return_value = portal.probe
    monkeypatch.setattr(portal.entity._delivery, "async_wait_for_build", AsyncMock())
    await portal.entity.async_install(None, False)

    # The launch after an ADB install is what runs the Portal setup.
    portal.adb_install.assert_awaited_once()
    portal.launch.assert_awaited_once()
    portal.client.async_commit_apk.assert_awaited_once()
    assert await _listed(hass, hass_ws_client) is None


@pytest.mark.parametrize("status", [OLD_PORTAL, {"package_verifier_enable": "1"}])
async def test_another_failure_after_the_refusal_keeps_the_update_on_adb(
    portal: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    status: dict[str, Any],
) -> None:
    portal.reports(device_codename="omni", **status)
    await _refused(portal)
    portal.client.async_commit_apk.reset_mock()
    portal.probe_target.return_value = portal.probe
    monkeypatch.setattr(portal.entity._delivery, "async_wait_for_build", AsyncMock())
    install = portal.adb_install.side_effect
    portal.adb_install.side_effect = PanelNoSpaceError("Portal")
    assert (await _refused(portal)).translation_key == "update_no_space"

    portal.adb_install.side_effect = install
    await portal.entity.async_install(None, False)

    assert portal.adb_install.await_count == 2
    portal.client.async_commit_apk.assert_not_awaited()


@pytest.mark.parametrize(
    ("refused", "verifier", "over_adb"),
    [
        pytest.param(True, "1", True, id="still_on"),
        pytest.param(True, "unset", True, id="still_unset"),
        pytest.param(True, "0", False, id="off_since"),
        # Nothing has told the owner yet that the Portal setup would run again.
        pytest.param(False, "1", False, id="on_but_never_refused"),
    ],
)
async def test_only_a_refusal_the_owner_was_told_about_moves_the_update_to_adb(
    portal: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    refused: bool,
    verifier: str,
    over_adb: bool,
) -> None:
    portal.reports(device_codename="omni", package_verifier_enable=verifier)
    if refused:
        await _refused(portal)
        portal.client.async_commit_apk.reset_mock()
    portal.probe_target.return_value = portal.probe
    monkeypatch.setattr(portal.entity._delivery, "async_wait_for_build", AsyncMock())

    await portal.entity.async_install(None, False)

    assert portal.adb_install.await_count == over_adb
    assert portal.client.async_commit_apk.await_count == (not over_adb)
