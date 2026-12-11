"""A USB reinstall leaves the setup pass to a standing update Repair."""

from unittest.mock import AsyncMock

import pytest
from homeassistant.const import CONF_ADDRESS

from custom_components.panel_assistant import config_flow, device_setup
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.client import PanelHealth
from custom_components.panel_assistant.const import DOMAIN, SOURCE_USB_INSTALL

from .test_one_repair_failed_update import SETUP, UPDATE, Panel, panel  # noqa: F401


@pytest.mark.parametrize("failed", [False, True], ids=["control", "live-update"])
async def test_usb_reinstall_respects_live_update_repair(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    failed: bool,
) -> None:
    if failed:
        await panel.fails_after_delivery()
        assert panel.visible() == {UPDATE}
        panel.attempt.reset_mock()
    health = PanelHealth(
        version="1.0.6",
        version_code=1400,
        panel_id="portal",
        build="1400",
        config_hash="abcd",
        discovery_id=panel.entry.unique_id,
        package=PACKAGE_ID,
        setup_complete=True,
    )
    monkeypatch.setattr(
        config_flow.HaPaneldClient, "async_get_health", AsyncMock(return_value=health)
    )

    flow = await panel.hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USB_INSTALL},
        data={CONF_ADDRESS: panel.entry.data[CONF_ADDRESS]},
    )
    assert (flow["type"], flow["reason"]) == ("abort", "already_configured")
    await panel.settle()
    actual = (panel.visible(), panel.attempt.await_count, panel.owed())
    expected = ({UPDATE}, 0, device_setup.OWED_UPDATE) if failed else (set(), 1, None)
    assert actual == expected


@pytest.mark.parametrize(
    "usb_reinstall", [False, True], ids=["clear-alone", "usb-then-clear"]
)
async def test_clear_after_usb_waits_for_failed_app_target(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    usb_reinstall: bool,
) -> None:
    await panel.fails_after_delivery()
    assert panel.visible() == {UPDATE}
    panel.attempt.reset_mock()
    if usb_reinstall:
        health = PanelHealth(
            version="1.0.6",
            version_code=1400,
            panel_id="portal",
            build="1400",
            config_hash="abcd",
            discovery_id=panel.entry.unique_id,
            package=PACKAGE_ID,
            setup_complete=True,
        )
        monkeypatch.setattr(
            config_flow.HaPaneldClient,
            "async_get_health",
            AsyncMock(return_value=health),
        )
        flow = await panel.hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_USB_INSTALL},
            data={CONF_ADDRESS: panel.entry.data[CONF_ADDRESS]},
        )
        assert (flow["type"], flow["reason"]) == ("abort", "already_configured")
        await panel.settle()
        assert panel.visible() == {UPDATE}
        assert panel.attempt.await_count == 0
    await panel.clear_error()
    await panel.panel_reports_old_build()
    assert panel.attempt.await_count == 0
    assert panel.owed() is not None
    assert panel.visible() == set()
    await panel.panel_reports_target()
    assert panel.visible() == {SETUP}
