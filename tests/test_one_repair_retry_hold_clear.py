"""Clearing a long update history still waits for each unconfirmed build."""

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from custom_components.panel_assistant import device_setup, repairs
from custom_components.panel_assistant.const import CONF_DEVICE_SETUP_AWAITS
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.repairs_failure import (
    async_failure_events,
    async_record_update_failure,
)

from .test_one_repair_failed_update import (
    INSTALLED,
    SETUP,
    TARGET,
    UPDATE,
    Panel,
    _gone,
    _provider_recovered_webview_failed,
    _recovered_update_failed,
    panel,  # noqa: F401
)


@pytest.mark.parametrize("recovered", [False, True])
async def test_clear_after_held_retries(
    panel: Panel,  # noqa: F811
    recovered: bool,
) -> None:
    if recovered:
        await _recovered_update_failed(panel)
    else:
        await panel.fails_after_delivery()
    await _gone(panel)
    for _ in range(16):
        menu = await panel._open(UPDATE)
        result = await panel._step(menu, {"next_step_id": "retry"})
        if result["type"] == "progress":
            await panel.hass.async_block_till_done()
            result = await panel._step(menu, {})
        assert result["errors"] == {"base": "retry_update_unavailable"}
        response = await panel.client.delete(
            f"/api/repairs/issues/fix/{menu['flow_id']}"
        )
        assert response.status == 200
    issue = panel_failure_issue_id(f"update:{panel.entry.entry_id}")
    assert len(await async_failure_events(panel.hass, issue)) == 16
    await panel.clear_error()
    await panel.poll()
    assert panel.visible() == set()
    assert panel.owed() == device_setup.OWED_UPDATE
    panel.runs(TARGET)
    await panel.poll()
    assert panel.visible() == {SETUP}


async def test_a_webview_step_can_be_tried_after_many_refusals(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It names no app build, so nothing else keeps it in the report."""
    await _provider_recovered_webview_failed(panel)
    panel.show_update(installed=INSTALLED, offered=INSTALLED)
    step = AsyncMock(return_value="webview_unavailable")
    monkeypatch.setattr(repairs, "async_update_webview", step)
    for _ in range(20):
        menu = await panel._open(UPDATE)
        await panel._step(menu, {"next_step_id": "retry"})
        await panel.hass.async_block_till_done()
        await panel.client.delete(f"/api/repairs/issues/fix/{menu['flow_id']}")
    assert step.await_count == 20


@pytest.mark.parametrize("distinct", [False, True])
async def test_clear_after_later_failures(
    panel: Panel,  # noqa: F811
    distinct: bool,
) -> None:
    await panel.fails_after_delivery()
    targets = set()
    for code in range(1401, 1417):
        later = f"1.0.6 build {code if distinct else 1416}"
        targets.add(later)
        await async_record_update_failure(
            panel.hass,
            panel.entry.entry_id,
            panel.entry.title,
            later,
            RuntimeError("download failed"),
        )
    await panel.clear_error()
    awaited = panel.entry.data[CONF_DEVICE_SETUP_AWAITS]
    assert {build["target_version"] for build in awaited} == targets | {TARGET}
    panel.health = replace(panel.health, version_code=1416, build="1416")
    await panel.poll()
    assert panel.visible() == set()
    panel.runs(TARGET)
    await panel.poll()
    assert panel.visible() == {SETUP}
