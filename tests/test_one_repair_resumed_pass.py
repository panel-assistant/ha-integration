"""A setup pass already retrying stops when a later update fails."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.panel_assistant import device_setup, update
from custom_components.panel_assistant.repairs_failure import (
    async_record_update_failure,
)
from custom_components.panel_assistant.update_route import ROUTE_STAGED

from .test_one_repair_failed_update import RECORD, UPDATE, Panel, panel  # noqa: F401
from .test_update_failure_repairs import _entity
from .test_webview_update_outcomes import _app_current, observation


@pytest.mark.parametrize("later_fails", [False, True], ids=["control", "repair-open"])
async def test_an_earlier_setup_pass_stops_if_a_later_update_fails(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    later_fails: bool,
) -> None:
    entity, _client = _entity(panel.hass)
    entity._entry_id = panel.entry.entry_id
    entity._async_install_route = AsyncMock(return_value=(ROUTE_STAGED, None, None))
    deliver = AsyncMock()
    entity._delivery.async_deliver_build = deliver
    webview = AsyncMock(return_value=None)
    monkeypatch.setattr(update, "async_update_webview", webview)
    panel.attempt.side_effect = [None, RECORD]

    in_backoff, resume = asyncio.Event(), asyncio.Event()

    async def wait_for_next_try(_delay: float) -> None:
        in_backoff.set()
        await resume.wait()

    monkeypatch.setattr(
        device_setup, "asyncio", SimpleNamespace(sleep=wait_for_next_try)
    )
    await entity.async_install(None, backup=False)
    try:
        await asyncio.wait_for(in_backoff.wait(), 2)
        assert panel.attempt.await_count == 1
        assert panel.owed() == device_setup.OWED_UPDATE
        assert panel.visible() == set()
        if later_fails:
            # At the verified build, the panel offers a standalone WebView
            # update. Its transaction remains unconfirmed.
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
        resume.set()
    await panel.settle()
    if later_fails:
        assert panel.visible() == {UPDATE}
        assert (panel.attempt.await_count, panel.owed()) == (
            1,
            device_setup.OWED_UPDATE,
        )
    else:
        assert (panel.attempt.await_count, panel.owed()) == (2, None)


async def test_a_setup_try_finishing_under_a_later_update_failure_leaves_the_pass(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A later update that fails while a try runs keeps the pass owed."""
    tries = 0

    async def attempt(*_args: object, **_kwargs: object) -> object:
        nonlocal tries
        tries += 1
        if tries == 1:
            return None
        await async_record_update_failure(
            panel.hass,
            panel.entry.entry_id,
            panel.entry.title,
            "1.0.8 build 1600",
            RuntimeError("download timed out"),
        )
        return RECORD

    panel.attempt.side_effect = attempt
    monkeypatch.setattr(device_setup, "SETUP_RETRY_SECONDS", 0)
    device_setup.async_request(panel.hass, panel.entry, device_setup.OWED_UPDATE)
    await panel.settle()
    assert tries == 2
    assert panel.visible() == {UPDATE}
    assert panel.owed() == device_setup.OWED_UPDATE
