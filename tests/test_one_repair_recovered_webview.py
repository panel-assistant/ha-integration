"""A recovered WebView step names no app build, so it waits for none."""

from unittest.mock import AsyncMock

import pytest

from custom_components.panel_assistant import device_setup, repairs, repairs_webview
from custom_components.panel_assistant.const import CONF_DEVICE_SETUP_AWAITS
from custom_components.panel_assistant.repairs_failure import (
    async_clear_update_failure_if_installed,
    async_failure_events,
    async_record_update_failure,
    panel_failure_issue_id,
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


async def test_clearing_a_recovered_webview_step_waits_for_no_build(
    panel: Panel,  # noqa: F811
) -> None:
    """Clear error leaves nothing to reach: Finish setting up is the Repair left."""
    device_setup.async_mark_owed(panel.hass, panel.entry, device_setup.OWED_UPDATE)
    await _recovered_webview_step(panel)

    await panel.clear_error()

    assert CONF_DEVICE_SETUP_AWAITS not in panel.entry.data
    assert panel.visible() == {SETUP}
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
