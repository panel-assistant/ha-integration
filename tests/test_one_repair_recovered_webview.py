"""A recovered WebView step names no app build, so it waits for none."""

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from custom_components.panel_assistant import (
    adb_protocol,
    device_setup,
    install_adb,
    install_jobs,
    local_adb,
    repairs,
    repairs_webview,
)
from custom_components.panel_assistant.app_identity import (
    EQUIVALENT_HOME_COMPONENTS,
    LAUNCH_COMPONENTS,
    PACKAGE_ID,
)
from custom_components.panel_assistant.client import PanelHealth
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP_AWAITS,
    CONF_WEBVIEW_DISMISSED,
)
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.repairs_failure import (
    async_clear_update_failure_if_installed,
    async_failure_events,
    async_record_update_failure,
)
from tests.test_one_repair_failed_update import (  # noqa: F401
    INSTALLED,
    SETUP,
    TARGET,
    UPDATE,
    Panel,
    panel,
)
from tests.test_webview import observation, status

from .patch_bindings import set_everywhere

# The helper's fixture replaces it; the Finish setting up tests run the real one.
REAL_ATTEMPT = device_setup.async_attempt


async def _recovered_webview_step(panel: Panel) -> None:  # noqa: F811
    """The provider finds the app current and its WebView step unfinished."""
    document = observation("deferred")
    document["transaction"].update(reason="download_failed", cause="unreachable")
    await repairs_webview.async_reconcile_webview_issue(
        panel.hass, panel.entry, status(document)
    )
    events = await async_failure_events(
        panel.hass, panel_failure_issue_id(f"update:{panel.entry.entry_id}")
    )
    assert [
        (event.get("target_version"), event["webview_pending"]) for event in events
    ] == [(None, True)]
    assert "observed_before" not in events[0]
    await panel.settle()
    assert panel.visible() == {UPDATE}


@pytest.mark.parametrize("recovered", [False, True], ids=["named-control", "recovered"])
async def test_a_webview_repair_can_retry_without_an_app_offer(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    recovered: bool,
) -> None:
    """Try again finishes the WebView and the setup with the app current."""
    device_setup.async_mark_owed(panel.hass, panel.entry, device_setup.OWED_UPDATE)
    if recovered:
        await _recovered_webview_step(panel)
    else:
        await async_record_update_failure(
            panel.hass,
            panel.entry.entry_id,
            panel.entry.title,
            INSTALLED,
            RuntimeError("WebView install was interrupted"),
            webview_pending=True,
        )
        await panel.settle()
    assert panel.attempt.await_count == 0
    panel.show_update(installed=INSTALLED, offered=INSTALLED)
    webview = AsyncMock(return_value=None)
    monkeypatch.setattr(repairs, "async_update_webview", webview)

    result = await panel.try_again()

    assert (
        result["type"],
        result.get("errors"),
        webview.await_count,
        panel.visible(),
        panel.attempt.await_count,
        panel.owed(),
    ) == ("create_entry", None, 1, set(), 1, None)


async def test_a_recovered_webview_retry_keeps_an_earlier_cleared_build(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The step that names no build does not confirm one cleared before it."""
    await panel.restart_interrupted_update()
    await panel.clear_error()
    assert panel.entry.data[CONF_DEVICE_SETUP_AWAITS] == [{"target_version": TARGET}]
    await _recovered_webview_step(panel)
    panel.show_update(installed=INSTALLED, offered=INSTALLED)
    webview = AsyncMock(return_value=None)
    monkeypatch.setattr(repairs, "async_update_webview", webview)

    result = await panel.try_again()

    assert result["errors"] == {"base": "retry_cannot_prove_safe"}
    assert (webview.await_count, panel.attempt.await_count) == (0, 0)
    assert panel.visible() == {UPDATE}
    assert panel.owed() == device_setup.OWED_UPDATE


async def test_the_poll_leaves_a_recovered_webview_step_to_its_repair(
    panel: Panel,  # noqa: F811
) -> None:
    """Seeing the app build confirms nothing while the WebView is unfinished."""
    device_setup.async_mark_owed(panel.hass, panel.entry, device_setup.OWED_UPDATE)
    await _recovered_webview_step(panel)

    await async_clear_update_failure_if_installed(
        panel.hass, panel.entry.entry_id, "1.0.6", 1400
    )
    await panel.settle()

    assert panel.visible() == {UPDATE}
    assert (panel.attempt.await_count, panel.owed()) == (
        0,
        device_setup.OWED_UPDATE,
    )


ORIGINAL = "original-provider-transaction"


def _deferred(request_id: str | None) -> dict[str, Any]:
    document = observation("deferred")
    document["transaction"].update(
        request_id=request_id, reason="download_failed", cause="unreachable"
    )
    return document


async def _raised_with_a_real_coordinator(
    panel: Panel,  # noqa: F811
    request_id: str | None = ORIGINAL,
) -> tuple[HaPaneldDataUpdateCoordinator, SimpleNamespace]:
    """The poll raises the recovered WebView Repair."""
    client = SimpleNamespace(
        address="panel.local",
        health_url="http://panel.local:8888/health",
        health_peer=None,
        async_get_health=AsyncMock(
            return_value=PanelHealth(
                version="1.0.6",
                version_code=1400,
                panel_id="portal",
                build="1400",
                config_hash="abcd",
                protocol=(5, 5),
                package=PACKAGE_ID,
                setup_complete=True,
                discovery_id=panel.entry.unique_id,
            )
        ),
        async_get_status=AsyncMock(return_value=status(_deferred(request_id))),
    )
    coordinator = HaPaneldDataUpdateCoordinator(
        panel.hass, client, panel.entry.entry_id
    )
    panel.entry.runtime_data.coordinator = coordinator
    panel.show_update(installed=INSTALLED, offered=INSTALLED)
    device_setup.async_mark_owed(panel.hass, panel.entry, device_setup.OWED_UPDATE)
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    await panel.settle()
    assert panel.visible() == {UPDATE}
    return coordinator, client


async def _cleared_with_a_real_coordinator(
    panel: Panel,  # noqa: F811
    request_id: str | None = ORIGINAL,
) -> tuple[HaPaneldDataUpdateCoordinator, SimpleNamespace]:
    """The poll raises the recovered WebView Repair and the owner clears it."""
    coordinator, client = await _raised_with_a_real_coordinator(panel, request_id)
    await panel.clear_error()
    # It named no app build, so the next poll confirms it (the table's
    # provider-recovered-webview-cleared row).
    assert panel.visible() == set()
    return coordinator, client


@pytest.mark.parametrize(
    ("reported", "shown"),
    [
        (_deferred(ORIGINAL), {SETUP}),
        (observation("installed", eligible=False), {SETUP}),
        (_deferred("new-provider-transaction"), {UPDATE}),
    ],
    ids=["same-transaction", "settled", "new-transaction"],
)
@pytest.mark.parametrize("restart", [False, True], ids=["running", "restarted"])
async def test_a_cleared_webview_step_stays_cleared_until_another_fails(
    panel: Panel,  # noqa: F811
    reported: dict[str, Any],
    shown: set[str],
    restart: bool,
) -> None:
    """The next poll raises the Repair again only for a different transaction."""
    coordinator, client = await _cleared_with_a_real_coordinator(panel)
    client.async_get_status.return_value = status(reported)
    if restart:
        await panel.restart()

    await coordinator.async_refresh()
    assert coordinator.last_update_success
    await panel.settle()

    assert panel.visible() == shown
    assert panel.owed() == device_setup.OWED_UPDATE


@pytest.mark.parametrize("settled", [False, True], ids=["same-transaction", "settled"])
async def test_finish_setting_up_runs_after_a_cleared_webview_step(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    settled: bool,
) -> None:
    """Its own refresh still sees the cleared transaction and raises nothing."""
    coordinator, client = await _cleared_with_a_real_coordinator(panel)
    if settled:
        client.async_get_status.return_value = status(
            observation("installed", eligible=False)
        )
    await coordinator.async_refresh()
    await panel.settle()
    assert panel.visible() == {SETUP}
    monkeypatch.setattr(device_setup, "async_attempt", REAL_ATTEMPT)
    claims = AsyncMock(
        return_value=device_setup.AdminClaim(
            True, EQUIVALENT_HOME_COMPONENTS[LAUNCH_COMPONENTS[PACKAGE_ID][-1]][0], {}
        )
    )
    monkeypatch.setattr(device_setup, "async_admin_claim", claims)
    set_everywhere(monkeypatch, install_adb, "_async_vendor_setup", AsyncMock())
    monkeypatch.setattr(local_adb, "session_for", lambda *_args: None)
    monkeypatch.setattr(local_adb, "async_target", AsyncMock(return_value=object()))
    set_everywhere(
        monkeypatch,
        install_jobs,
        "async_get_install_job_manager",
        AsyncMock(return_value=SimpleNamespace(async_list=AsyncMock(return_value=[]))),
    )
    monkeypatch.setattr(
        adb_protocol, "_async_connect", AsyncMock(return_value=object())
    )
    monkeypatch.setattr(adb_protocol, "_async_close", AsyncMock())
    set_everywhere(
        monkeypatch, install_adb, "_async_identity_root", AsyncMock(return_value=None)
    )

    result = await panel.finish_setup()

    assert (
        result["type"],
        result.get("reason"),
        claims.await_count,
        panel.owed(),
        panel.visible(),
    ) == ("create_entry", None, 1, None, set())


async def test_a_webview_step_without_a_request_id_returns_as_before(
    panel: Panel,  # noqa: F811
) -> None:
    """Nothing identifies the transaction, so nothing is kept cleared."""
    coordinator, _client = await _cleared_with_a_real_coordinator(panel, None)
    assert CONF_WEBVIEW_DISMISSED not in panel.entry.data

    await coordinator.async_refresh()
    await panel.settle()

    assert panel.visible() == {UPDATE}


async def test_clearing_a_failed_app_update_keeps_no_webview_step_cleared(
    panel: Panel,  # noqa: F811
) -> None:
    """Only a Repair for the WebView step alone dismisses its transaction."""
    coordinator, client = await _cleared_with_a_real_coordinator(panel)
    client.async_get_status.return_value = status(_deferred("second-transaction"))
    await coordinator.async_refresh()
    await async_record_update_failure(
        panel.hass,
        panel.entry.entry_id,
        panel.entry.title,
        TARGET,
        RuntimeError("The panel did not return after the update"),
    )
    await panel.settle()
    assert panel.visible() == {UPDATE}

    await panel.clear_error()

    assert panel.entry.data[CONF_WEBVIEW_DISMISSED] == ORIGINAL
    assert panel.entry.data[CONF_DEVICE_SETUP_AWAITS] == [{"target_version": TARGET}]


async def test_clear_error_after_a_failed_try_again_clears_its_transaction(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Try again's own attempt replaced the transaction; that one stays cleared."""
    coordinator, client = await _raised_with_a_real_coordinator(panel)

    async def retried(*_args: Any, **_kwargs: Any) -> str:
        client.async_get_status.return_value = status(_deferred("pa-update-retry"))
        return "webview_deferred"

    monkeypatch.setattr(repairs, "async_update_webview", retried)
    result = await panel.try_again()
    assert result["errors"] == {"base": "retry_failed"}
    assert panel.visible() == {UPDATE}

    await panel.clear_error()
    await coordinator.async_refresh()
    await panel.settle()

    assert panel.entry.data[CONF_WEBVIEW_DISMISSED] == "pa-update-retry"
    assert panel.visible() == {SETUP}


async def test_clear_error_after_a_failed_status_read_clears_the_last_transaction(
    panel: Panel,  # noqa: F811
) -> None:
    """A status read that fails does not lose the transaction Clear error keeps."""
    coordinator, client = await _raised_with_a_real_coordinator(panel)
    client.async_get_status.side_effect = CannotConnectError("status unavailable")
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.data.status is None
    await panel.settle()
    assert panel.visible() == {UPDATE}

    await panel.clear_error()
    client.async_get_status.side_effect = None
    await coordinator.async_refresh()
    await panel.settle()

    assert panel.entry.data[CONF_WEBVIEW_DISMISSED] == ORIGINAL
    assert panel.visible() == {SETUP}
