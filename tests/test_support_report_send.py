"""Support reports copy compactly and send in full to the developer."""

from __future__ import annotations

from typing import Any

import aiohttp
import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.const import __version__ as ha_version
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.panel_assistant.build import INTEGRATION_BUILD
from custom_components.panel_assistant.const import DOMAIN, INTEGRATION_VERSION
from custom_components.panel_assistant.repairs import SUPPORT_REPORT_SEND_URL
from custom_components.panel_assistant.repairs_failure import (
    COMPACT_REPORT_LIMIT,
    SUPPORT_REPORT_MARKER,
    _failure_store,
    async_clear_failure,
    async_record_update_failure,
    async_support_report,
)

REFERENCE = "PA-7K3M-9QX2"


def report_field(form: dict[str, Any]) -> str:
    """The copyable report is the default of the Support report field."""
    field = next(item for item in form["data_schema"] if item["name"] == "report")
    assert field["selector"]["text"]["multiline"] is True
    return field["default"]


@pytest.fixture
async def repairs_ready(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "repairs", {})
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()


async def _update_repair(hass: HomeAssistant) -> str:
    entry = MockConfigEntry(
        domain=DOMAIN, title="Kitchen", data={CONF_ADDRESS: "kitchen.local"}
    )
    entry.add_to_hass(hass)
    await async_record_update_failure(
        hass, entry.entry_id, entry.title, "0.9.10", RuntimeError("download failed")
    )
    return next(
        issue_id for (domain, issue_id) in ir.async_get(hass).issues if domain == DOMAIN
    )


def _event(index: int, *, log_bytes: int = 16 * 1024) -> dict[str, Any]:
    prefix = f"11-26 10:00:00.000  1234  5678 W PanelApp: event {index:02d} line"
    lines = [
        f"{prefix} {line:04d} ".ljust(100, "w") for line in range(log_bytes // 101)
    ]
    return {
        "kind": "update",
        "at": f"2026-11-26T10:{index:02d}:00+00:00",
        "address": "kitchen.local",
        "panel": "Kitchen",
        "reason": f"reason number {index}",
        "entry_id": "entry-1",
        "target_version": f"1.0.{index}",
        "exception": (
            "Traceback (most recent call last):\n"
            + "  frame line\n" * 1100
            + f"RuntimeError: failure number {index}"
        )[-12000:],
        "panel_logs": {"status": "captured", "lines": lines, "truncated": False},
    }


async def _seed(hass: HomeAssistant, issue_id: str, events: list[dict]) -> None:
    for event in events:
        await _failure_store(hass).append(issue_id, event)


async def _open(client: Any, issue_id: str) -> dict[str, Any]:
    response = await client.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    return await response.json()


async def _step(client: Any, flow_id: str, body: dict[str, Any]) -> dict[str, Any]:
    response = await client.post(f"/api/repairs/issues/fix/{flow_id}", json=body)
    assert response.status == 200
    return await response.json()


async def _send(client: Any, issue_id: str) -> dict[str, Any]:
    menu = await _open(client, issue_id)
    assert "send_report" in menu["menu_options"]
    confirm = await _step(client, menu["flow_id"], {"next_step_id": "send_report"})
    assert confirm["step_id"] == "send_report"
    assert confirm["errors"] is None or confirm["errors"] == {}
    return await _step(client, menu["flow_id"], {})


async def test_installer_failure_menu_offers_send_before_support_report(
    hass: HomeAssistant, repairs_ready: None, hass_client: Any
) -> None:
    issue_id = await _update_repair(hass)
    menu = await _open(await hass_client(), issue_id)
    assert menu["menu_options"] == [
        "retry",
        "send_report",
        "support_report",
        "clear_error",
    ]


async def test_send_uploads_the_full_report_once_and_shows_its_reference(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
) -> None:
    issue_id = await _update_repair(hass)
    await _seed(hass, issue_id, [_event(index) for index in range(16)])
    aioclient_mock.post(
        SUPPORT_REPORT_SEND_URL,
        status=201,
        json={"id": REFERENCE, "received": "2026-11-26T10:00:00Z"},
    )
    client = await hass_client()

    sent = await _send(client, issue_id)
    assert sent["step_id"] == "report_sent"
    assert sent["description_placeholders"]["reference"] == REFERENCE
    assert len(aioclient_mock.mock_calls) == 1
    _method, _url, body, headers = aioclient_mock.mock_calls[0]
    text = body.decode("utf-8")
    full = await async_support_report(hass, issue_id)
    assert text == f"{SUPPORT_REPORT_MARKER}\n\n{full}"
    assert len(text) > COMPACT_REPORT_LIMIT
    for index in range(16):
        assert f"RuntimeError: failure number {index}" in text
    assert headers["Content-Type"] == "text/markdown; charset=utf-8"
    assert headers["X-Panel-Assistant-Version"] == INTEGRATION_VERSION
    assert headers["X-Panel-Assistant-Build"] == str(INTEGRATION_BUILD)
    assert headers["X-Home-Assistant-Version"] == ha_version
    done = await _step(client, sent["flow_id"], {})
    assert done["type"] == "menu"

    # The same report is never uploaded twice, even from a new dialog.
    again = await _send(client, issue_id)
    assert again["step_id"] == "report_sent"
    assert again["description_placeholders"]["reference"] == REFERENCE
    assert len(aioclient_mock.mock_calls) == 1

    # A new event is a new report; clearing forgets the reference.
    await _seed(hass, issue_id, [_event(16)])
    await _send(client, issue_id)
    assert len(aioclient_mock.mock_calls) == 2
    await async_clear_failure(hass, issue_id)
    assert issue_id not in await _failure_store(hass).load()


@pytest.mark.parametrize(
    "answer",
    [
        {"exc": aiohttp.ClientConnectionError()},
        {"exc": TimeoutError()},
        {"status": 500, "json": {"error": "unavailable"}},
        {"status": 201, "text": "not json"},
        {"status": 201, "json": {"id": "PA-ILOU-0000"}},
        {"status": 201, "json": ["PA-7K3M-9QX2"]},
        {"status": 200, "json": {"id": REFERENCE}},
    ],
)
async def test_send_failure_keeps_the_owner_on_the_confirmation(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
    answer: dict[str, Any],
) -> None:
    issue_id = await _update_repair(hass)
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, **answer)
    result = await _send(await hass_client(), issue_id)
    assert result["step_id"] == "send_report"
    assert result["errors"] == {"base": "send_failed"}
    assert result["description_placeholders"]["issue_url"]
    record = (await _failure_store(hass).load())[issue_id]
    assert "sent" not in record


async def test_support_report_field_is_compact_and_bounded(
    hass: HomeAssistant, repairs_ready: None, hass_client: Any
) -> None:
    issue_id = await _update_repair(hass)
    await _seed(hass, issue_id, [_event(index) for index in range(16)])
    client = await hass_client()
    menu = await _open(client, issue_id)
    form = await _step(client, menu["flow_id"], {"next_step_id": "support_report"})
    assert form["step_id"] == "support_report"
    assert "report" not in (form["description_placeholders"] or {})
    report = report_field(form)
    full = await async_support_report(hass, issue_id)

    assert len(report) <= COMPACT_REPORT_LIMIT < len(full)
    assert report.startswith("```text\n")
    assert report.endswith("\n```")
    assert f"panel_assistant.version: {INTEGRATION_VERSION}" in report
    assert "events.count: 16" in report
    assert "note: 15 earlier events are summarised" in report
    assert report.count("kitchen.local") == 1
    assert "events[*].panel: Kitchen" in report
    # The newest event keeps its reason, traceback tail and warnings.
    assert "events[15].reason: reason number 15" in report
    assert "RuntimeError: failure number 15" in report
    assert "events[15].panel_logs.lines[0]: 11-26" in report
    # Earlier ones keep time, kind, reason, target and their distinct last line.
    assert "events[3].at: 2026-11-26T10:03:00+00:00" in report
    assert "events[3].reason: reason number 3" in report
    assert "events[3].target_version: 1.0.3" in report
    assert "events[3].exception_final_line: RuntimeError: failure number 3" in report
    assert "events[3].panel_logs" not in report
    for index in range(16):
        assert f"RuntimeError: failure number {index}" in full

    assert (await _step(client, form["flow_id"], {}))["type"] == "menu"


async def test_an_oversized_newest_event_is_trimmed_from_the_front(
    hass: HomeAssistant, repairs_ready: None, hass_client: Any
) -> None:
    issue_id = await _update_repair(hass)
    newest = _event(1, log_bytes=80 * 1024)
    await _seed(hass, issue_id, [_event(0), newest])
    client = await hass_client()
    menu = await _open(client, issue_id)
    form = await _step(client, menu["flow_id"], {"next_step_id": "support_report"})
    report = report_field(form)

    assert len(report) <= COMPACT_REPORT_LIMIT
    assert "panel log and traceback were shortened by" in report
    # The first event is the real failure that raised the Repair.
    assert "events[2].reason: reason number 1" in report
    assert "RuntimeError: failure number 1" in report
    # The newest warnings survive; only the oldest lines were dropped.
    lines = newest["panel_logs"]["lines"]
    assert lines[-1] in report
    assert lines[0] not in report
    assert newest["panel_logs"]["lines"][-1] in await async_support_report(
        hass, issue_id
    )
    assert lines[0] in await async_support_report(hass, issue_id)
