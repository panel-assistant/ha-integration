"""Proof replaces a cleared wait only for the APK attempt sent after it."""

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from custom_components.panel_assistant import device_setup, update
from custom_components.panel_assistant.const import CONF_DEVICE_SETUP_AWAITS
from custom_components.panel_assistant.failure_store import async_setup_update_pending
from custom_components.panel_assistant.repairs_failure import (
    async_record_apk_submission,
    async_record_update_failure,
)
from custom_components.panel_assistant.update_route import ROUTE_STAGED

from .test_one_repair_failed_update import (  # noqa: F401
    HOME_READY,
    SETUP,
    UPDATE,
    Panel,
    panel,
)
from .test_update_failure_repairs import _entity


@pytest.mark.parametrize("later_returns", [True, False], ids=["returned", "timed-out"])
@pytest.mark.parametrize(
    "prior_receipt", [True, False], ids=["prior-receipt", "no-prior-receipt"]
)
async def test_later_apk_replaces_wait(
    panel: Panel,  # noqa: F811
    monkeypatch,
    later_returns,
    prior_receipt,
):
    hass, entry = panel.hass, panel.entry
    earlier_target = "0.9.11 build 103"
    delivered_target = "0.9.10 build 102"
    device_setup.async_mark_owed(hass, entry, device_setup.OWED_UPDATE)
    await async_record_update_failure(
        hass,
        entry.entry_id,
        entry.title,
        earlier_target,
        RuntimeError("download failed"),
    )

    entity, _ = _entity(hass)
    entity._entry_id = entry.entry_id
    artifact = entity._offer.host_release()
    assert artifact is not None
    if prior_receipt:
        await async_record_apk_submission(
            hass, entry.entry_id, delivered_target, artifact
        )
        await async_record_update_failure(
            hass,
            entry.entry_id,
            entry.title,
            delivered_target,
            RuntimeError("first dispatch timed out"),
        )

    await panel.clear_error()
    assert earlier_target in [
        item["target_version"] for item in entry.data[CONF_DEVICE_SETUP_AWAITS]
    ]
    assert panel.visible() == set()
    entity._async_install_route = AsyncMock(return_value=(ROUTE_STAGED, None, None))
    monkeypatch.setattr(update, "async_update_webview", AsyncMock(return_value=None))

    health = replace(entity.coordinator.data.health, version="0.9.10", version_code=102)

    async def deliver(_hass, artifact):
        await async_record_apk_submission(
            hass, entry.entry_id, delivered_target, artifact
        )
        if not later_returns:
            raise RuntimeError("second dispatch timed out")
        entity.coordinator.data = replace(entity.coordinator.data, health=health)
        panel.health = health

    entity._delivery.async_deliver_build = AsyncMock(side_effect=deliver)
    if later_returns:
        await entity.async_install(None, backup=False)
    else:
        with pytest.raises(RuntimeError, match="second dispatch timed out"):
            await entity.async_install(None, backup=False)
        await panel.settle()
        assert panel.visible() == {UPDATE}
        home = AsyncMock(return_value=HOME_READY)
        await entry.runtime_data.coordinator._async_clear_update_failure(
            health,
            webview_completed=True,
            read_home_proof=home,
        )
        home.assert_awaited_once()
    await panel.settle()
    assert not await async_setup_update_pending(hass, entry.entry_id, health)
    assert CONF_DEVICE_SETUP_AWAITS not in entry.data
    if later_returns:
        panel.attempt.assert_awaited_once()
    else:
        assert panel.visible() == {SETUP}


@pytest.mark.parametrize(
    "later_undelivered_attempt", [True, False], ids=["reopened", "still-cleared"]
)
async def test_proof_of_cleared_receipt_does_not_replace_other_awaited_build(
    panel: Panel,  # noqa: F811
    monkeypatch,
    later_undelivered_attempt,
):
    hass, entry = panel.hass, panel.entry
    earlier_target = "0.9.11 build 103"
    cleared_target = "0.9.10 build 102"
    device_setup.async_mark_owed(hass, entry, device_setup.OWED_UPDATE)
    await async_record_update_failure(
        hass,
        entry.entry_id,
        entry.title,
        earlier_target,
        RuntimeError("download failed"),
    )

    entity, _ = _entity(hass)
    entity._entry_id = entry.entry_id
    artifact = entity._offer.host_release()
    assert artifact is not None
    await async_record_apk_submission(hass, entry.entry_id, cleared_target, artifact)
    await async_record_update_failure(
        hass,
        entry.entry_id,
        entry.title,
        cleared_target,
        RuntimeError("first dispatch timed out"),
    )

    await panel.clear_error()
    awaited = [{"target_version": earlier_target}, {"target_version": cleared_target}]
    assert entry.data[CONF_DEVICE_SETUP_AWAITS] == awaited
    assert panel.visible() == set()

    if later_undelivered_attempt:
        entity._async_install_route = AsyncMock(return_value=(ROUTE_STAGED, None, None))
        monkeypatch.setattr(
            update, "async_update_webview", AsyncMock(return_value=None)
        )
        entity._delivery.async_deliver_build = AsyncMock(
            side_effect=RuntimeError("later upload failed before submission")
        )
        with pytest.raises(RuntimeError, match="later upload failed before submission"):
            await entity.async_install(None, backup=False)
        await panel.settle()
        assert panel.visible() == {UPDATE}

    health = replace(entity.coordinator.data.health, version="0.9.10", version_code=102)
    home = AsyncMock(return_value=HOME_READY)
    await entry.runtime_data.coordinator._async_clear_update_failure(
        health,
        webview_completed=True,
        read_home_proof=home,
    )
    if later_undelivered_attempt:
        home.assert_awaited_once()
    await panel.settle()
    assert panel.visible() == set()
    assert entry.data[CONF_DEVICE_SETUP_AWAITS] == awaited
    panel.attempt.assert_not_awaited()


async def test_a_proven_apk_replaces_the_wait_while_a_newer_failure_keeps_its_repair(
    panel: Panel,  # noqa: F811
) -> None:
    """Nothing is left waiting for the cleared build once the newer one runs."""
    hass, entry = panel.hass, panel.entry

    async def fails(target: str) -> None:
        error = RuntimeError("the update failed")
        await async_record_update_failure(
            hass, entry.entry_id, entry.title, target, error
        )

    async def runs(version: str, code: int) -> None:
        health = replace(panel.health, version=version, version_code=code)
        await entry.runtime_data.coordinator._async_clear_update_failure(
            health,
            webview_completed=True,
            read_home_proof=AsyncMock(return_value=HOME_READY),
        )
        await panel.settle()

    device_setup.async_mark_owed(hass, entry, device_setup.OWED_UPDATE)
    await fails("0.9.13 build 105")
    await panel.clear_error()
    entity, _ = _entity(hass)
    sent = entity._offer.host_release()
    assert sent is not None
    await async_record_apk_submission(hass, entry.entry_id, "0.9.10 build 102", sent)
    await fails("0.9.10 build 102")
    await fails("0.9.12 build 104")

    await runs("0.9.10", 102)
    assert panel.visible() == {UPDATE}
    await runs("0.9.12", 104)
    assert panel.visible() == {SETUP}
