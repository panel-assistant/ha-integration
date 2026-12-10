"""A pending setup pass may not start after a standalone update fails."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.panel_assistant import device_setup, update
from custom_components.panel_assistant.update_route import ROUTE_STAGED

from .test_one_repair_failed_update import UPDATE, Panel, panel  # noqa: F401
from .test_update_failure_repairs import _entity
from .test_webview_update_outcomes import _app_current, observation


@pytest.mark.parametrize("later_fails", [False, True], ids=["control", "repair-open"])
async def test_a_pass_waiting_for_grants_stops_if_a_later_update_fails(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    later_fails: bool,
) -> None:
    entity, _client = _entity(panel.hass)
    entity._entry_id = panel.entry.entry_id
    panel.entry.runtime_data = SimpleNamespace(coordinator=entity.coordinator)
    entity._async_install_route = AsyncMock(return_value=(ROUTE_STAGED, None, None))
    deliver = AsyncMock()
    entity._delivery.async_deliver_build = deliver
    webview = AsyncMock(return_value=None)
    monkeypatch.setattr(update, "async_update_webview", webview)

    grants_pending, release_grants = asyncio.Event(), asyncio.Event()

    async def repair_permissions(*_args: object, **_kwargs: object) -> None:
        grants_pending.set()
        await release_grants.wait()

    monkeypatch.setattr(update, "async_repair_update_permissions", repair_permissions)
    await entity.async_install(None, backup=False)
    try:
        await asyncio.wait_for(grants_pending.wait(), 2)
        assert panel.attempt.await_count == 0
        assert panel.owed() == device_setup.OWED_UPDATE
        assert panel.visible() == set()
        if later_fails:
            _app_current(entity, observation())
            assert entity.latest_version.endswith(" + WebView")
            webview.return_value = "webview_deferred"
            with pytest.raises(HomeAssistantError) as error:
                await entity.async_install(None, backup=False)
            assert error.value.translation_key == "update_webview_unfinished"
            assert panel.visible() == {UPDATE}
            assert panel.owed() == device_setup.OWED_UPDATE
        deliver.assert_awaited_once()
    finally:
        release_grants.set()
    await panel.settle()
    if later_fails:
        assert panel.visible() == {UPDATE}
        assert (panel.attempt.await_count, panel.owed()) == (
            0,
            device_setup.OWED_UPDATE,
        )
    else:
        assert (panel.attempt.await_count, panel.owed()) == (1, None)
