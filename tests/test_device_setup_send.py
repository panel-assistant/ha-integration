"""The setup Repair sends its report: the raw reason, the route and recent tries.

The owner of a panel whose device setup did not finish can send what Panel
Assistant knows to the developer, or copy a redacted report. Each case drives
the Repair's own steps, as the Repairs dialog does, against the stand-in panel
the setup trigger tests use, with the intake answered by the HTTP mock.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterator
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from custom_components.panel_assistant import device_setup, local_adb, provisioning
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP,
    CONF_DEVICE_SETUP_OWED,
    DEVICE_SETUP_ADOPT,
    DOMAIN,
)
from custom_components.panel_assistant.local_adb import ERR_APPROVAL_PENDING
from custom_components.panel_assistant.repairs import async_create_fix_flow
from custom_components.panel_assistant.support_report import (
    SUPPORT_REPORT_MARKER,
    SUPPORT_REPORT_SEND_URL,
)

from .patch_bindings import set_everywhere
from .repair_flow_helpers import bind_issue
from .test_deferred_admin import DID, PACKAGE, panel  # noqa: F401
from .test_device_setup_trigger import _prepare, sent  # noqa: F401

REFERENCE = "PA-482913"
PROBE_REASON = "network ADB: the panel answered adb_unreachable"
PANEL_ID = "kitchen7"


@pytest.fixture(autouse=True)
def no_tries_kept() -> Iterator[None]:
    """Tries live in memory for the process: each test starts with none."""
    device_setup._RECENT_TRIES.clear()
    yield
    device_setup._RECENT_TRIES.clear()


async def _open_setup_repair(hass: HomeAssistant, entry: Any) -> RepairsFlow:
    """Raise the setup Repair and open its flow as the Repairs dialog does."""
    device_setup.async_raise_issue(hass, entry)
    issue_id = device_setup.device_setup_issue_id(entry.entry_id)
    flow = await async_create_fix_flow(hass, issue_id, {"entry_id": entry.entry_id})
    flow.hass = hass
    bind_issue(flow, issue_id)
    flow.handler = DOMAIN
    flow.flow_id = "fix"
    return flow


def _owe(hass: HomeAssistant, panel: Any) -> None:  # noqa: F811
    """An install has recorded that it owes the panel the pass."""
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )


async def _failed_repair(hass: HomeAssistant, panel: Any) -> Any:  # noqa: F811
    """A setup Repair whose confirmed try failed over network ADB."""
    _prepare(panel, "no_record")
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    await panel.coordinator.async_refresh()
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    await flow.async_step_confirm_setup()
    result = await flow.async_step_confirm_setup({})
    assert result["errors"] == {"base": "panel_connection_unavailable"}
    return flow


@pytest.fixture
def unreachable_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    set_everywhere(
        monkeypatch,
        provisioning,
        "async_probe_install_target",
        AsyncMock(
            return_value=provisioning.InstallTargetProbe(
                provisioning.InstallTargetState.ADB_UNREACHABLE
            )
        ),
    )


async def test_the_setup_repair_menu_offers_send_and_the_copy(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
) -> None:
    flow = await _open_setup_repair(hass, panel.entry)
    menu = await flow.async_step_init()
    assert menu["menu_options"] == [
        "confirm_setup",
        "send_report",
        "support_report",
        "stop_asking",
    ]
    # Opening the report steps contacts nobody.
    await flow.async_step_send_report()
    await flow.async_step_support_report()
    assert sent == []


async def test_send_uploads_the_raw_reason_route_and_tries_unredacted(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    unreachable_probe: None,
) -> None:
    flow = await _failed_repair(hass, panel)
    aioclient_mock.post(
        SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE, "received": "x"}
    )
    confirm = await flow.async_step_send_report()
    assert confirm["step_id"] == "send_report"
    # The panel's status moves on while the dialog is open: what was confirmed goes.
    panel.state.health = replace(panel.state.health, version="1.0.1")
    await panel.coordinator.async_refresh()
    result = await flow.async_step_send_report({})

    assert result["step_id"] == "report_sent"
    assert result["description_placeholders"]["reference"] == REFERENCE
    assert (
        REFERENCE in URL(result["description_placeholders"]["issue_url"]).query["title"]
    )
    assert len(aioclient_mock.mock_calls) == 1
    body = aioclient_mock.mock_calls[0][2].decode("utf-8")
    assert body.startswith(f"{SUPPORT_REPORT_MARKER}\n\n")
    # The report opens with the versions, the Repair, then the panel section.
    assert body.index("panel_assistant.version") < body.index("repair.issue_id")
    assert body.index("repair.issue_id") < body.index("panel.health")
    assert body.index("panel.health") < body.index("issue.translation_key")
    assert body.index("issue.translation_key") < body.index("events[0]")
    assert f"panel.health.discovery_id: {DID}" in body
    assert "panel.address.stored: 192.168.1.23" in body
    assert "panel.health.version: 1.0.0" in body
    assert re.search(r"^panel\.snapshot_age_seconds: \d+$", body, re.MULTILINE)
    assert f"events[0].reason: {PROBE_REASON}" in body
    assert "events[0].route: network" in body
    assert "events[0].trigger: repair" in body
    assert "device_setup.owed: install" in body
    # The credential the pass signs with never enters a report.
    assert "PythonRSASigner" not in body

    # Returning to the menu, then confirming the same report, uploads nothing new.
    assert (await flow.async_step_report_sent({}))["type"] == "menu"


async def test_the_copy_hides_identifiers_and_keeps_the_tries(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    unreachable_probe: None,
) -> None:
    flow = await _failed_repair(hass, panel)
    form = await flow.async_step_support_report()
    field = next(item for item in form["data_schema"].schema if item == "report")
    report = field.default()
    assert DID not in report
    assert "192.168.1.23" not in report
    assert "panel.health.discovery_id: **REDACTED**" in report
    assert f"reason: {PROBE_REASON}" in report
    assert "route: network" in report


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param({"status": 503, "json": {"error": "unavailable"}}, id="503"),
        pytest.param({"exc": TimeoutError()}, id="timeout"),
        pytest.param({"status": 201, "json": {"id": "nope"}}, id="bad_reference"),
    ],
)
async def test_a_failed_send_keeps_the_owner_on_the_copy_path(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    unreachable_probe: None,
    answer: dict[str, Any],
) -> None:
    flow = await _failed_repair(hass, panel)
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, **answer)
    await flow.async_step_send_report()
    result = await flow.async_step_send_report({})
    assert result["step_id"] == "send_report"
    assert result["errors"] == {"base": "send_failed"}
    assert result["description_placeholders"]["issue_url"]
    # The copy is still there to take.
    assert (await flow.async_step_support_report())["step_id"] == "support_report"


async def test_simultaneous_confirmations_upload_once(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    unreachable_probe: None,
) -> None:
    flow = await _failed_repair(hass, panel)
    release = asyncio.Event()

    async def held(*_args: Any, **_kwargs: Any) -> AiohttpClientMockResponse:
        await release.wait()
        return AiohttpClientMockResponse(
            "POST", URL(SUPPORT_REPORT_SEND_URL), status=201, json={"id": REFERENCE}
        )

    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, side_effect=held)
    await flow.async_step_send_report()
    first = hass.async_create_task(flow.async_step_send_report({}))
    second = hass.async_create_task(flow.async_step_send_report({}))
    await asyncio.sleep(0)
    release.set()
    results = await asyncio.gather(first, second)
    assert [result["step_id"] for result in results] == ["report_sent"] * 2
    assert len(aioclient_mock.mock_calls) == 1


async def test_a_repair_cleared_before_submit_sends_nothing(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    unreachable_probe: None,
) -> None:
    flow = await _failed_repair(hass, panel)
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})
    await flow.async_step_send_report()
    ir.async_delete_issue(hass, DOMAIN, flow.issue_id)
    result = await flow.async_step_send_report({})
    assert result["type"] == "abort"
    assert result["reason"] == "report_cleared"
    assert aioclient_mock.mock_calls == []


async def test_tries_from_the_background_pass_reach_the_report_and_clear_when_done(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    unreachable_probe: None,
) -> None:
    flow = await _failed_repair(hass, panel)
    entry_id = panel.entry.entry_id
    # An operation's own try is recorded as one, beside the Repair's.
    await device_setup.async_attempt(hass, panel.entry, panel.coordinator)
    triggers = [attempt["trigger"] for attempt in device_setup.recent_tries(entry_id)]
    assert triggers == ["repair", "operation"]
    report = (await flow.async_step_support_report())["data_schema"].schema
    assert any(item == "report" for item in report)
    device_setup.async_stop_asking(hass, panel.entry)
    assert device_setup.recent_tries(entry_id) == []


async def test_an_entry_adopted_before_the_record_existed_still_reports(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    unreachable_probe: None,
) -> None:
    """Upgraded entries keep the ``adopt`` marker instead of a pass record."""
    flow = await _failed_repair(hass, panel)
    hass.config_entries.async_update_entry(
        panel.entry, data={**panel.entry.data, CONF_DEVICE_SETUP: DEVICE_SETUP_ADOPT}
    )
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})
    copy = await flow.async_step_support_report()
    assert copy["step_id"] == "support_report"
    await flow.async_step_send_report()
    result = await flow.async_step_send_report({})
    assert result["step_id"] == "report_sent"
    body = aioclient_mock.mock_calls[0][2].decode("utf-8")
    assert f"device_setup.last_finished: {DEVICE_SETUP_ADOPT}" in body


async def test_a_panel_named_by_its_id_is_not_named_in_the_copy(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    unreachable_probe: None,
) -> None:
    """Onboarding names a panel by its ID until the owner renames it."""
    panel.state.health = replace(panel.state.health, panel_id=PANEL_ID)
    hass.config_entries.async_update_entry(panel.entry, title=PANEL_ID)
    flow = await _failed_repair(hass, panel)
    form = await flow.async_step_support_report()
    report = next(item for item in form["data_schema"].schema if item == "report")
    copy = report.default()
    assert PANEL_ID not in copy
    # Keys keep their shape; only values are hidden.
    assert "issue.placeholders.panel: **REDACTED**" in copy
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})
    await flow.async_step_send_report()
    await flow.async_step_send_report({})
    body = aioclient_mock.mock_calls[0][2].decode("utf-8")
    assert f"issue.placeholders.panel: {PANEL_ID}" in body


async def test_the_same_problem_is_sent_once_while_the_panel_status_moves(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    unreachable_probe: None,
    freezer: Any,
) -> None:
    flow = await _failed_repair(hass, panel)
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})
    await flow.async_step_send_report()
    first = await flow.async_step_send_report({})
    assert first["step_id"] == "report_sent"
    # Ten seconds and a poll later, the same Repair is confirmed again.
    freezer.tick(10)
    panel.state.health = replace(panel.state.health, version="1.0.1")
    await panel.coordinator.async_refresh()
    await flow.async_step_report_sent({})
    await flow.async_step_send_report()
    again = await flow.async_step_send_report({})
    assert again["description_placeholders"]["reference"] == REFERENCE
    assert len(aioclient_mock.mock_calls) == 1


async def test_a_confirmation_never_sends_for_a_repair_raised_again(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    unreachable_probe: None,
    freezer: Any,
) -> None:
    flow = await _failed_repair(hass, panel)
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})
    await flow.async_step_send_report()
    # Cleared and raised again under the same ID while the dialog stayed open.
    ir.async_delete_issue(hass, DOMAIN, flow.issue_id)
    freezer.tick(1)
    device_setup.async_raise_issue(hass, panel.entry)
    result = await flow.async_step_send_report({})
    assert result["type"] == "menu"
    assert aioclient_mock.mock_calls == []


async def test_a_pass_waiting_for_approval_on_the_panel_keeps_its_try(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The background pass stops at the approval prompt; the report still sees it."""
    _prepare(panel, "no_record")
    _owe(hass, panel)
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    await panel.coordinator.async_refresh()

    async def asks_for_approval(*_args: Any, **_kwargs: Any) -> Any:
        try:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key=ERR_APPROVAL_PENDING
            )
        except HomeAssistantError as cause:
            raise OSError("approval") from cause

    monkeypatch.setattr(local_adb, "async_target", asks_for_approval)
    with pytest.raises(device_setup.SetupApprovalPending):
        await device_setup.async_attempt(hass, panel.entry, panel.coordinator)
    tries = device_setup.recent_tries(panel.entry.entry_id)
    assert [attempt["trigger"] for attempt in tries] == ["operation"]
    assert tries[0]["reason"] == "approval pending on the panel: OSError"


async def test_an_overlapping_try_turned_away_keeps_the_first_tries_route(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Repair confirmed while an operation's pass is probing the panel."""
    _prepare(panel, "no_record")
    _owe(hass, panel)
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    await panel.coordinator.async_refresh()
    probing = asyncio.Event()
    release = asyncio.Event()

    async def slow_probe(*_args: Any) -> provisioning.InstallTargetProbe:
        probing.set()
        await release.wait()
        return provisioning.InstallTargetProbe(
            provisioning.InstallTargetState.ADB_UNREACHABLE
        )

    set_everywhere(monkeypatch, provisioning, "async_probe_install_target", slow_probe)
    first = hass.async_create_task(
        device_setup.async_attempt(hass, panel.entry, panel.coordinator)
    )
    await probing.wait()
    second = await hass.async_create_task(
        device_setup.async_attempt(hass, panel.entry, panel.coordinator, approval=True)
    )
    release.set()
    assert second is None and await first is None

    tries = device_setup.recent_tries(panel.entry.entry_id)
    assert [(item["trigger"], item["route"]) for item in tries] == [
        ("repair", "not reached"),
        ("operation", "network"),
    ]
    assert tries[0]["reason"] == "another operation is changing the panel"
    assert tries[1]["reason"] == PROBE_REASON


@pytest.mark.parametrize("ends", ["stop_asking", "withdrawn"])
async def test_a_try_that_outlives_its_pass_never_joins_the_next_report(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    ends: str,
) -> None:
    """The pass ends while a try probes; a new install then owes it again."""
    _prepare(panel, "no_record")
    _owe(hass, panel)
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    await panel.coordinator.async_refresh()
    probing = asyncio.Event()
    release = asyncio.Event()

    async def slow_probe(*_args: Any) -> provisioning.InstallTargetProbe:
        probing.set()
        await release.wait()
        return provisioning.InstallTargetProbe(
            provisioning.InstallTargetState.ADB_UNREACHABLE
        )

    set_everywhere(monkeypatch, provisioning, "async_probe_install_target", slow_probe)
    running = hass.async_create_task(
        device_setup.async_attempt(hass, panel.entry, panel.coordinator)
    )
    await probing.wait()
    if ends == "stop_asking":
        device_setup.async_stop_asking(hass, panel.entry)
    else:
        device_setup.async_withdraw_owed(hass, panel.entry, device_setup.OWED_INSTALL)
    _owe(hass, panel)
    release.set()
    assert await running is None

    assert device_setup.recent_tries(panel.entry.entry_id) == []


async def test_a_refused_admin_claim_reaches_the_sent_report(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
) -> None:
    """Android's answer to the newest try's device admin claim is sent."""
    _prepare(panel, "no_record")
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    _owe(hass, panel)
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    await panel.coordinator.async_refresh()
    panel.state.refused = True
    panel.state.dpm_out = "Error: admin refused by policy"
    panel.state.dpm_status = 255
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    result = await flow.async_step_confirm_setup({})
    assert result["errors"] == {"base": "panel_admin_unconfirmed"}
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})

    await flow.async_step_send_report()
    sent_report = await flow.async_step_send_report({})

    assert sent_report["step_id"] == "report_sent"
    body = aioclient_mock.mock_calls[0][2].decode("utf-8")
    assert (
        "device_setup.newest_attempt.admin.dpm_set_active_admin: "
        "exit 255: Error: admin refused by policy"
    ) in body


async def test_a_try_that_keeps_failing_can_be_sent_from_its_failed_page(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    unreachable_probe: None,
) -> None:
    """The owner whose Submit keeps failing sends the report from that page."""
    flow = await _failed_repair(hass, panel)
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})
    again = await flow.async_step_confirm_setup({})
    assert again["errors"] == {"base": "panel_connection_unavailable"}
    # Submit alone, as Core passes it through the page's form, tries again.
    assert again["data_schema"]({}) == {"after_failure": "try_again"}

    confirm = await flow.async_step_confirm_setup(
        again["data_schema"]({"after_failure": "send_report"})
    )

    assert confirm["step_id"] == "send_report"
    assert aioclient_mock.mock_calls == []
    result = await flow.async_step_send_report({})
    assert result["step_id"] == "report_sent"
    body = aioclient_mock.mock_calls[0][2].decode("utf-8")
    assert "dialog_failures[0].step: confirm_setup" in body
    assert "dialog_failures[0].error: panel_connection_unavailable" in body
    assert "dialog_failures[0].count: 2" in body
    # Each failed try is still listed with the reason and route it reached.
    assert f"events[1].reason: {PROBE_REASON}" in body
