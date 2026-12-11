"""A cleared update stays awaited until a later update is actually delivered."""

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from custom_components.panel_assistant import device_setup, update
from custom_components.panel_assistant.const import CONF_DEVICE_SETUP_AWAITS
from custom_components.panel_assistant.repairs_failure import (
    async_clear_update_failure_if_installed,
    async_record_update_failure,
)
from custom_components.panel_assistant.update_route import ROUTE_STAGED

from .test_one_repair_failed_update import (
    SETUP,
    UPDATE,
    Panel,
    panel,  # noqa: F401
)
from .test_update_failure_repairs import _entity


@pytest.mark.parametrize(
    "older_delivery_succeeds", [False, True], ids=["failed", "verified"]
)
async def test_an_older_update_replaces_the_cleared_wait_only_once_delivered(
    panel: Panel,  # noqa: F811
    older_delivery_succeeds: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hass, entry = panel.hass, panel.entry
    device_setup.async_mark_owed(hass, entry, device_setup.OWED_UPDATE)
    await async_record_update_failure(
        hass, entry.entry_id, entry.title, "0.9.11 build 103", RuntimeError("timeout")
    )
    await panel.clear_error()
    awaited = [{"target_version": "0.9.11 build 103"}]
    assert entry.data[CONF_DEVICE_SETUP_AWAITS] == awaited

    entity, _client = _entity(hass)
    entity._entry_id = entry.entry_id
    entity._async_install_route = AsyncMock(return_value=(ROUTE_STAGED, None, None))
    monkeypatch.setattr(update, "async_update_webview", AsyncMock(return_value=None))

    async def deliver(*_args, **_kwargs) -> None:
        if not older_delivery_succeeds:
            raise RuntimeError("upload failed")
        current = entity.coordinator.data
        entity.coordinator.data = replace(
            current, health=replace(current.health, version="0.9.10", version_code=102)
        )

    entity._delivery.async_deliver_build = AsyncMock(side_effect=deliver)

    if older_delivery_succeeds:
        await entity.async_install(None, backup=False)
        await panel.settle()
        assert panel.attempt.await_count == 1
        assert panel.owed() is None
        assert CONF_DEVICE_SETUP_AWAITS not in entry.data
        return

    with pytest.raises(RuntimeError, match="upload failed"):
        await entity.async_install(None, backup=False)
    await panel.settle()
    assert panel.visible() == {UPDATE}
    assert panel.attempt.await_count == 0

    # A later ordinary health observation, distinct from verified delivery,
    # can resolve the older failure but cannot confirm build 103.
    await async_clear_update_failure_if_installed(hass, entry.entry_id, "0.9.10", 102)
    await panel.settle()
    assert panel.visible() == set(), (
        "Finish setting up appeared below the cleared build 103"
    )
    assert panel.owed() == device_setup.OWED_UPDATE
    assert entry.data[CONF_DEVICE_SETUP_AWAITS] == awaited

    current = entity.coordinator.data.health
    await device_setup.async_confirm_awaited_update(
        hass, entry, replace(current, version="0.9.11", version_code=103)
    )
    await panel.settle()
    assert panel.visible() == {SETUP}
