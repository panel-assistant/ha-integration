"""A held retry cannot erase an app target when the owner clears the error."""

import pytest

from custom_components.panel_assistant import device_setup
from custom_components.panel_assistant.const import CONF_DEVICE_SETUP_AWAITS
from custom_components.panel_assistant.repairs_failure import (
    async_failure_events,
    async_record_update_failure,
    panel_failure_issue_id,
)

from .test_one_repair_failed_update import (  # noqa: F401
    SETUP,
    TARGET,
    UPDATE,
    Panel,
    _gone,
    _recovered_update_failed,
    panel,
)


@pytest.mark.parametrize("held_retries", [15, 16], ids=["control", "history-full"])
async def test_clear_keeps_failed_app_target_after_held_retries(
    panel: Panel,  # noqa: F811
    held_retries: int,
) -> None:
    await panel.fails_after_delivery()
    await _gone(panel)
    for _ in range(held_retries):
        menu = await panel._open(UPDATE)
        result = await panel._step(menu, {"next_step_id": "retry"})
        if result["type"] == "progress":
            await panel.hass.async_block_till_done()
            result = await panel._step(menu, {})
        assert result["step_id"] == "retry_error"
        assert result["errors"] == {"base": "retry_update_unavailable"}
        assert panel.visible() == {UPDATE}
        response = await panel.client.delete(
            f"/api/repairs/issues/fix/{menu['flow_id']}"
        )
        assert response.status == 200
    issue_id = panel_failure_issue_id(f"update:{panel.entry.entry_id}")
    event_kinds = [
        event["kind"] for event in await async_failure_events(panel.hass, issue_id)
    ]
    # Held Try agains are diagnostics: the history stays at its cap.
    assert len(event_kinds) <= 16, event_kinds
    await panel.clear_error()
    await panel.panel_reports_old_build()
    observed = (
        panel.visible(),
        panel.entry.data.get(CONF_DEVICE_SETUP_AWAITS),
        panel.owed(),
    )
    assert observed == (
        set(),
        [{"target_version": TARGET}],
        device_setup.OWED_UPDATE,
    ), f"Reported event kinds before clear: {event_kinds}"
    await panel.panel_reports_target()
    assert panel.visible() == {SETUP}


@pytest.mark.parametrize("later_failures", [14, 16], ids=["control", "history-full"])
async def test_clear_keeps_an_earlier_target_after_repeated_later_failures(
    panel: Panel,  # noqa: F811
    later_failures: int,
) -> None:
    await panel.fails_after_delivery()
    later = "1.0.8 build 1600"
    for _ in range(later_failures):
        await async_record_update_failure(
            panel.hass,
            panel.entry.entry_id,
            panel.entry.title,
            later,
            RuntimeError("download failed"),
        )
    await panel.clear_error()
    awaited = panel.entry.data.get(CONF_DEVICE_SETUP_AWAITS, [])
    assert {build["target_version"] for build in awaited} == {TARGET, later}


@pytest.mark.parametrize("held_retries", [15, 16], ids=["control", "history-full"])
async def test_clear_keeps_recovered_update_proof_after_held_retries(
    panel: Panel,  # noqa: F811
    held_retries: int,
) -> None:
    await _recovered_update_failed(panel)
    await _gone(panel)
    for _ in range(held_retries):
        menu = await panel._open(UPDATE)
        result = await panel._step(menu, {"next_step_id": "retry"})
        if result["type"] == "progress":
            await panel.hass.async_block_till_done()
            result = await panel._step(menu, {})
        assert result["step_id"] == "retry_error"
        assert result["errors"] == {"base": "retry_update_unavailable"}
        assert panel.visible() == {UPDATE}
        response = await panel.client.delete(
            f"/api/repairs/issues/fix/{menu['flow_id']}"
        )
        assert response.status == 200

    issue_id = panel_failure_issue_id(f"update:{panel.entry.entry_id}")
    event_kinds = [
        event["kind"] for event in await async_failure_events(panel.hass, issue_id)
    ]
    await panel.clear_error()
    await panel.panel_reports_old_build()
    assert (
        panel.visible(),
        panel.entry.data.get(CONF_DEVICE_SETUP_AWAITS),
        panel.owed(),
        panel.attempt.await_count,
    ) == (
        set(),
        [{"target_version": None, "observed_before": ["1.0.6", 1400]}],
        device_setup.OWED_UPDATE,
        0,
    ), f"Reported event kinds before Clear error: {event_kinds}"
    await panel.panel_reports_target()
    assert panel.visible() == {SETUP}
