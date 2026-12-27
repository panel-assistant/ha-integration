"""The install-failure Repair of a panel already added goes when it is back.

An owner reinstalls the app on a panel Home Assistant already has. The app is
installed and started, but does not answer on port 8888 before the install
stops waiting, so a Repair says the installation could not be confirmed. Once
that panel answers as itself, by the ADB serial its app reports, the Repair is
no longer true, whether the panel is new or was already added.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

from custom_components.panel_assistant import failure_store, transport_sessions
from custom_components.panel_assistant.const import DOMAIN, SOURCE_USB_INSTALL
from custom_components.panel_assistant.failure_issues import record_install_failure
from custom_components.panel_assistant.install_receipt import (
    HEALTH_UNREACHABLE_SUBCODE,
)
from custom_components.panel_assistant.install_retry import (
    RetrySafetyHold,
    async_record_retry_hold,
)
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id

from . import (
    config_flow_helpers,
    install_executor_harness,
    test_install_port_unreachable,
)
from .config_flow_helpers import RELEASE, _connect_found
from .test_address_repair_follows_session import HEALTH_LINE, _connected
from .test_availability import STORED, _load, _poll
from .test_install_jobs import durable_receipt
from .test_install_jobs import target as install_target
from .test_install_port_unreachable import (
    PANEL,
    PANEL_IP,
    _add,
    _install_issues,
    _install_without_port_8888,
)
from .test_management import STATUS_BODY
from .test_transport import HEALTH

# Bind the shared fixtures here so pytest applies them to this module.
install_release_catalog = config_flow_helpers.install_release_catalog
emulate_home_assistant_store_file = (
    install_executor_harness.emulate_home_assistant_store_file
)
pins = test_install_port_unreachable.pins


def _panel_answers(aioclient_mock: Any) -> None:
    """The app has finished starting: port 8888 answers as the same panel."""
    url = f"http://{PANEL_IP}:8888/api/v1"
    aioclient_mock.get(
        f"{url}/health",
        text=(
            f"ha-paneld {RELEASE.version} panel=alpha build=1000 cfg=1a2b3c4d "
            f"did={HEALTH.discovery_id} identity=install "
            f"pkg=io.panelassistant.android proto=5-5 adb={PANEL.adb_serial} "
            "setup_complete=1\n"
        ),
    )
    aioclient_mock.get(f"{url}/status", text=STATUS_BODY)


def _update_state(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    """The state of the panel's update entity, as the owner sees it."""
    (entity_id,) = (
        item.entity_id
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if item.domain == "update"
    )
    state = hass.states.get(entity_id)
    assert state is not None
    return state.state


@pytest.mark.usefixtures("pins")
@pytest.mark.parametrize("already_added", [False, True], ids=["new", "already-added"])
async def test_a_failed_install_repair_goes_when_the_panel_is_back(
    hass: HomeAssistant,
    hass_read_only_user: Any,
    aioclient_mock: Any,
    monkeypatch: pytest.MonkeyPatch,
    already_added: bool,
) -> None:
    """The panel works again, so nothing says its installation failed."""
    monkeypatch.setattr(AiohttpClientMockResponse, "connection", None, raising=False)
    entry = (
        await _load(hass, hass_read_only_user.id, address=PANEL_IP)
        if already_added
        else None
    )

    _harness, ended = await _install_without_port_8888(hass, monkeypatch)
    assert ended["reason"] == "install_health_unreachable"
    (failure,) = _install_issues(hass)
    assert failure.issue_id == panel_failure_issue_id(f"install:{PANEL.adb_serial}")

    _panel_answers(aioclient_mock)
    if entry is None:
        with patch(
            "custom_components.panel_assistant.async_setup_entry",
            AsyncMock(return_value=True),
        ):
            added = await _connect_found(hass, await _add(hass, PANEL_IP))
            await hass.async_block_till_done()
        assert added["type"] is FlowResultType.CREATE_ENTRY
        assert _install_issues(hass) == []
        return

    # The panel's own entry reconnects at its next poll.
    coordinator = entry.runtime_data.coordinator
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert coordinator.last_update_success
    assert coordinator.data.health.adb_serial == PANEL.adb_serial
    assert _update_state(hass, entry) != STATE_UNAVAILABLE
    left_open = {"reconnected": len(_install_issues(hass))}

    # The owner then adds it again, by address and over USB.
    again = await _add(hass, PANEL_IP)
    await hass.async_block_till_done()
    assert (again["type"], again["reason"]) == ("abort", "already_configured")
    left_open["added again"] = len(_install_issues(hass))
    usb = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USB_INSTALL},
        data={CONF_ADDRESS: PANEL_IP},
    )
    await hass.async_block_till_done()
    assert (usb["type"], usb["reason"]) == ("abort", "already_configured")
    left_open["installed over USB"] = len(_install_issues(hass))

    assert left_open == {
        "reconnected": 0,
        "added again": 0,
        "installed over USB": 0,
    }


@pytest.mark.parametrize("route", ["address", "connection", "silent-connection"])
@pytest.mark.parametrize(
    ("subcode", "retried", "left"),
    [
        (HEALTH_UNREACHABLE_SUBCODE, False, False),
        (HEALTH_UNREACHABLE_SUBCODE, True, False),
        ("adb:authorization_required", False, True),
    ],
    ids=["unreachable", "unreachable-then-try-again-failed", "another-reason"],
)
async def test_an_answer_ends_only_the_repair_it_disproves(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    route: str,
    subcode: str,
    retried: bool,
    left: bool,
) -> None:
    """Whichever way the panel answers, a refused install keeps its Repair."""
    serial = "SERIAL-1"
    if route != "address":
        entry, panel = await _connected(
            hass, hass_ws_client, hass_read_only_user.id, hass_read_only_access_token
        )
    else:
        entry = await _load(hass, hass_read_only_user.id)
    receipt = replace(
        durable_receipt(), target=install_target(serial=serial), result_subcode=subcode
    )
    record_install_failure(hass, receipt)
    await hass.async_block_till_done()
    issue_id = panel_failure_issue_id(f"install:{serial}")
    if retried:
        await async_record_retry_hold(
            hass,
            issue_id,
            {"kind": "install", "job_id": receipt.job_id, "panel": "alpha"},
            RetrySafetyHold("retry_target_changed"),
        )
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

    if route == "connection":
        refresh = asyncio.ensure_future(entry.runtime_data.coordinator.async_refresh())
        await panel.answer(
            await panel.manage(),
            "applied",
            result={
                "health": f"{HEALTH_LINE.rstrip()} adb={serial}\n",
                "status": STATUS_BODY,
            },
        )
        await refresh
        await hass.async_block_till_done()
    else:
        # A connection that stays silent leaves the address to answer the read.
        monkeypatch.setattr(transport_sessions, "MANAGE_TIMEOUT", 0.05)
        await _poll(hass, entry, {STORED: replace(HEALTH, adb_serial=serial)})
    assert entry.runtime_data.coordinator.data.health.adb_serial == serial

    still_open = ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    assert still_open is left


async def test_an_older_saved_outage_does_not_end_a_newer_unsaved_refusal(
    hass: HomeAssistant, hass_read_only_user: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The disk refused the newer report, so the saved one is not the last install."""
    serial = "SERIAL-1"
    entry = await _load(hass, hass_read_only_user.id)
    outage = replace(
        durable_receipt(),
        target=install_target(serial=serial),
        result_subcode=HEALTH_UNREACHABLE_SUBCODE,
    )
    record_install_failure(hass, outage)
    await hass.async_block_till_done()
    with monkeypatch.context() as disk:
        refuse = AsyncMock(side_effect=failure_store.UpdateReportStorageError)
        disk.setattr(failure_store._FailureStore, "append", refuse)
        record_install_failure(
            hass, replace(outage, result_subcode="adb:authorization_required")
        )
        await hass.async_block_till_done()

    await _poll(hass, entry, {STORED: replace(HEALTH, adb_serial=serial)})

    issue_id = panel_failure_issue_id(f"install:{serial}")
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
