"""A Finish setting up dialog stops when an update fails while it reads the panel."""

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.panel_assistant import (
    adb_protocol,
    device_setup,
    install_adb,
    install_jobs,
    local_adb,
)
from custom_components.panel_assistant import update as product_update
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.panel_operations import panel_operation_active
from custom_components.panel_assistant.update_route import ROUTE_STAGED

from .test_one_repair_failed_update import (  # noqa: F401
    SETUP,
    UPDATE,
    Panel,
    panel,
)
from .test_update_failure_repairs import _entity
from .test_webview_update_outcomes import _app_current, observation

_real_attempt = device_setup.async_attempt


@pytest.mark.parametrize(
    "failure_at", [0, 1, 2], ids=["control", "before-claim", "after-release"]
)
async def test_manual_setup_obeys_an_update_repair_raised_while_it_reads(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    failure_at: int,
) -> None:
    device_setup.async_mark_owed(panel.hass, panel.entry, device_setup.OWED_UPDATE)
    device_setup.async_raise_issue(panel.hass, panel.entry)

    blocked_refresh, resume = asyncio.Event(), asyncio.Event()
    refreshes = 0

    async def refresh() -> None:
        nonlocal refreshes
        refreshes += 1
        if refreshes == failure_at:
            blocked_refresh.set()
            await resume.wait()

    panel.entry.runtime_data.coordinator = SimpleNamespace(
        async_refresh=refresh,
        data=SimpleNamespace(
            health=SimpleNamespace(
                setup_complete=True,
                discovery_id=panel.entry.unique_id,
                package=PACKAGE_ID,
                home_pending=False,
                version_code=1400,
            )
        ),
        available=True,
        last_update_success=True,
        identity_mismatch=False,
        client=SimpleNamespace(address="panel.local"),
    )
    claims: list[set[str]] = []

    async def claim_admin(*_args: Any) -> device_setup.AdminClaim:
        claims.append(panel.visible())
        return device_setup.AdminClaim(True, "com.vendor.launcher/.Home", {})

    monkeypatch.setattr(device_setup, "async_attempt", _real_attempt)
    monkeypatch.setattr(device_setup, "async_admin_claim", claim_admin)
    monkeypatch.setattr(local_adb, "session_for", lambda *_args: None)
    monkeypatch.setattr(local_adb, "async_target", AsyncMock(return_value=object()))
    manager = SimpleNamespace(async_list=AsyncMock(return_value=[]))
    monkeypatch.setattr(
        install_jobs,
        "async_get_install_job_manager",
        AsyncMock(return_value=manager),
    )
    monkeypatch.setattr(
        adb_protocol, "_async_connect", AsyncMock(return_value=object())
    )
    monkeypatch.setattr(adb_protocol, "_async_close", AsyncMock())
    monkeypatch.setattr(
        install_adb, "_async_identity_root", AsyncMock(return_value=None)
    )

    menu = await panel._open(SETUP)
    confirm = await panel._step(menu, {"next_step_id": "confirm_setup"})
    assert confirm["type"] == "form"
    submitted = asyncio.create_task(panel._step(menu, {}))
    if failure_at:
        try:
            await asyncio.wait_for(blocked_refresh.wait(), 2)
            assert not panel_operation_active(panel.hass, panel.entry.entry_id)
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
    result = await submitted
    await panel.settle()
    observed = (
        result["type"],
        result.get("reason"),
        claims,
        panel.owed(),
        panel.visible(),
    )
    if not failure_at:
        expected: tuple[Any, ...] = ("create_entry", None, [{SETUP}], None, set())
    else:
        expected = (
            "abort",
            "update_unconfirmed",
            [] if failure_at == 1 else [{SETUP}],
            device_setup.OWED_UPDATE,
            {UPDATE},
        )
    assert observed == expected
