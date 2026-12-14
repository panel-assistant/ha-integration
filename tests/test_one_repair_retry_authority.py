"""Try again's authority to run setup ends when a later update fails."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.panel_assistant import device_setup
from custom_components.panel_assistant import update as product_update
from custom_components.panel_assistant.repairs_failure import (
    async_record_retry_hold,
    panel_failure_issue_id,
)
from custom_components.panel_assistant.update_route import ROUTE_STAGED

from .test_one_repair_failed_update import (  # noqa: F401
    RECORD,
    TARGET,
    UPDATE,
    Panel,
    panel,
)
from .test_update_failure_repairs import _entity
from .test_webview_update_outcomes import _app_current, observation


@pytest.mark.parametrize("later_fails", [None, "retry-hold", "new-repair"])
async def test_try_again_authority_expires_for_a_later_failure(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    later_fails: str | None,
) -> None:
    await panel.setup_repair_then_failed_update(device_setup.OWED_UPDATE)
    panel.show_update(installed=TARGET, offered=TARGET)

    in_backoff, resume = asyncio.Event(), asyncio.Event()

    async def wait_for_next_try(_delay: float) -> None:
        in_backoff.set()
        await resume.wait()

    panel.attempt.side_effect = [None, RECORD]
    monkeypatch.setattr(
        device_setup, "asyncio", SimpleNamespace(sleep=wait_for_next_try)
    )
    menu = await panel._open(UPDATE)
    try:
        result = await panel._step(menu, {"next_step_id": "retry"})
        await asyncio.wait_for(in_backoff.wait(), 2)
        if result["type"] == "progress":
            await panel.hass.async_block_till_done()
            result = await panel._step(menu, {})
        assert result["type"] == "create_entry"
        assert panel.visible() == set()
        assert panel.attempt.await_count == 1
        if later_fails == "retry-hold":
            await async_record_retry_hold(
                panel.hass,
                panel_failure_issue_id(f"update:{panel.entry.entry_id}"),
                {"entry_id": panel.entry.entry_id},
                RuntimeError("Download failed"),
            )
            assert panel.visible() == {UPDATE}
        elif later_fails:
            entity, _client = _entity(panel.hass)
            entity._entry_id = panel.entry.entry_id
            route = (ROUTE_STAGED, None, None)
            entity._async_install_route = AsyncMock(return_value=route)
            _app_current(entity, observation())
            monkeypatch.setattr(
                product_update,
                "async_update_webview",
                AsyncMock(return_value="webview_deferred"),
            )
            with pytest.raises(HomeAssistantError):
                await entity.async_install(None, backup=False)
            assert panel.visible() == {UPDATE}
    finally:
        resume.set()
    await panel.settle()
    assert panel.visible() == ({UPDATE} if later_fails else set())
    expected = (1, device_setup.OWED_UPDATE) if later_fails else (2, None)
    assert (panel.attempt.await_count, panel.owed()) == expected
