"""A later update recovered after a timeout replaces the cleared wait."""

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from custom_components.panel_assistant import device_setup, update
from custom_components.panel_assistant.const import CONF_DEVICE_SETUP_AWAITS
from custom_components.panel_assistant.failure_store import async_setup_update_pending
from custom_components.panel_assistant.repairs_failure import (
    async_clear_update_failure_if_installed,
    async_record_apk_submission,
    async_record_update_failure,
)
from custom_components.panel_assistant.update_route import ROUTE_STAGED

from .test_one_repair_failed_update import (
    HOME_READY,
    SETUP,
    UPDATE,
    Panel,
    panel,  # noqa: F401
)
from .test_update_failure_repairs import _entity


@pytest.mark.parametrize("exact_delivery_proven", [False, True])
async def test_later_update_finishes_after_the_entity_times_out(
    panel: Panel,  # noqa: F811
    exact_delivery_proven: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hass, entry = panel.hass, panel.entry
    device_setup.async_mark_owed(hass, entry, device_setup.OWED_UPDATE)
    await async_record_update_failure(
        hass,
        entry.entry_id,
        entry.title,
        "0.9.11 build 103",
        RuntimeError("download failed"),
    )
    await panel.clear_error()
    awaited = [{"target_version": "0.9.11 build 103"}]
    assert entry.data[CONF_DEVICE_SETUP_AWAITS] == awaited

    entity, _client = _entity(hass)
    entity._entry_id = entry.entry_id
    entity._async_install_route = AsyncMock(return_value=(ROUTE_STAGED, None, None))
    monkeypatch.setattr(update, "async_update_webview", AsyncMock(return_value=None))

    async def deliver(_hass, artifact) -> None:
        if exact_delivery_proven:
            await async_record_apk_submission(
                hass, entry.entry_id, "0.9.10 build 102", artifact
            )
        raise RuntimeError("timed out following delivery")

    entity._delivery.async_deliver_build = AsyncMock(side_effect=deliver)
    with pytest.raises(RuntimeError, match="timed out following delivery"):
        await entity.async_install(None, backup=False)
    await panel.settle()
    assert panel.visible() == {UPDATE}
    assert panel.attempt.await_count == 0

    if exact_delivery_proven:
        await panel.clear_error()

    health = replace(entity.coordinator.data.health, version="0.9.10", version_code=102)
    home = AsyncMock(return_value=HOME_READY)
    if exact_delivery_proven:
        await async_clear_update_failure_if_installed(
            hass,
            entry.entry_id,
            health.version,
            health.version_code,
            installed_package=health.package,
            webview_completed=True,
            read_home_proof=home,
        )
    await entry.runtime_data.coordinator._async_clear_update_failure(
        health, webview_completed=True, read_home_proof=home
    )
    await panel.settle()
    assert not await async_setup_update_pending(hass, entry.entry_id)
    if exact_delivery_proven:
        home.assert_awaited_once()
        assert CONF_DEVICE_SETUP_AWAITS not in entry.data
        assert panel.visible() == {SETUP}
    else:
        home.assert_not_awaited()
        assert panel.visible() == set()
        assert entry.data[CONF_DEVICE_SETUP_AWAITS] == awaited
