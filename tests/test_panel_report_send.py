"""The panel's Configure menu sends a report about the panel to the developer.

For problems no Repair names, the owner confirms and Panel Assistant sends its
own view of the panel, the panel's diagnostics dump and its recent log lines,
then shows the reference. Each case runs the real options flow, the session
stand-in the failure log tests use and the HTTP mock for the panel and intake.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)
from yarl import URL

from custom_components.panel_assistant.client import PanelHealth, normalize_address
from custom_components.panel_assistant.const import DIAG_PATH, DOMAIN
from custom_components.panel_assistant.runtime import PanelSnapshot
from custom_components.panel_assistant.support_report import (
    SUPPORT_REPORT_MARKER,
    SUPPORT_REPORT_SEND_URL,
)

from .config_flow_helpers import CURRENT_FORMAT
from .test_failure_panel_logs import BacklogPanel, line

REFERENCE = "PA-482913"
DID = "d" * 64
DIAG = "ha-paneld diagnostics — (1.0.6) build 2841\nzigbee: state=unknown\n"
DIAG_URL = str(normalize_address("kitchen.local").base_url.with_path(DIAG_PATH))


@pytest.fixture
async def entry(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> Any:
    assert await async_setup_component(hass, DOMAIN, {})
    result = MockConfigEntry(
        domain=DOMAIN,
        title="Kitchen",
        unique_id=DID,
        data={CONF_ADDRESS: "kitchen.local"},
        **CURRENT_FORMAT,
    )
    result.add_to_hass(hass)
    result.runtime_data = SimpleNamespace(
        coordinator=SimpleNamespace(
            data=PanelSnapshot(
                health=PanelHealth("1.0.6", "kitchen", "1", "cfg", discovery_id=DID),
                status=None,
                status_error=None,
            ),
            last_update_success=True,
            reachable=True,
            connected=True,
        )
    )
    return result


async def _menu(hass: HomeAssistant, entry: Any) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "menu"
    return result


async def _confirm(hass: HomeAssistant, entry: Any) -> dict[str, Any]:
    menu = await _menu(hass, entry)
    assert {"send_report", "support_report"} <= set(menu["menu_options"])
    return await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "send_report"}
    )


async def test_send_reads_nothing_until_confirmed_then_sends_everything(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, entry: Any
) -> None:
    aioclient_mock.get(DIAG_URL, text=DIAG)
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})
    panel = BacklogPanel(
        hass, entry.entry_id, [line("D", "zigbee probe"), line("W", "zigbee unknown")]
    )

    confirm = await _confirm(hass, entry)
    assert confirm["step_id"] == "send_report"
    assert aioclient_mock.mock_calls == [] and panel.requests == []
    sent = await hass.config_entries.options.async_configure(confirm["flow_id"], {})

    assert sent["step_id"] == "report_sent"
    assert sent["description_placeholders"]["reference"] == REFERENCE
    assert (
        REFERENCE in URL(sent["description_placeholders"]["issue_url"]).query["title"]
    )
    upload = [call for call in aioclient_mock.mock_calls if call[0] == "POST"]
    assert len(upload) == 1
    body = upload[0][2].decode("utf-8")
    assert body.startswith(f"{SUPPORT_REPORT_MARKER}\n\n")
    assert body.index("report.kind: panel") < body.index("panel.health")
    assert f"panel.health.discovery_id: {DID}" in body
    assert "panel_diagnostics.status: captured" in body
    assert "  zigbee: state=unknown" in body
    # Every recent line, not only warnings: the problem may be quiet.
    assert "zigbee probe" in body and "zigbee unknown" in body
    done = await hass.config_entries.options.async_configure(sent["flow_id"], {})
    assert done["type"] == "create_entry"


async def test_a_panel_that_does_not_answer_still_gets_its_report(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, entry: Any
) -> None:
    aioclient_mock.get(DIAG_URL, exc=TimeoutError())
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})

    confirm = await _confirm(hass, entry)
    sent = await hass.config_entries.options.async_configure(confirm["flow_id"], {})

    assert sent["step_id"] == "report_sent"
    body = next(c for c in aioclient_mock.mock_calls if c[0] == "POST")[2].decode()
    assert "panel_diagnostics.status: unavailable" in body
    assert "panel_logs.reason: No panel log lines could be taken: panel not" in body
    # The last status Home Assistant holds is still there.
    assert "panel.health.version: 1.0.6" in body


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param({"status": 503, "json": {"error": "unavailable"}}, id="503"),
        pytest.param({"exc": TimeoutError()}, id="timeout"),
        pytest.param({"status": 201, "json": {"id": "nope"}}, id="bad_reference"),
    ],
)
async def test_a_failed_send_leaves_the_owner_on_the_copy_path(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    entry: Any,
    answer: dict[str, Any],
) -> None:
    aioclient_mock.get(DIAG_URL, text=DIAG)
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, **answer)

    confirm = await _confirm(hass, entry)
    failed = await hass.config_entries.options.async_configure(confirm["flow_id"], {})

    assert failed["step_id"] == "send_report"
    assert failed["errors"] == {"base": "send_failed"}
    copy_menu = await _menu(hass, entry)
    copy = await hass.config_entries.options.async_configure(
        copy_menu["flow_id"], {"next_step_id": "support_report"}
    )
    report = next(
        item for item in copy["data_schema"].schema if item == "report"
    ).default()
    assert DID not in report
    assert "panel.health.discovery_id: **REDACTED**" in report
    # The panel's own dump and logs go only to the developer.
    assert "zigbee" not in report
