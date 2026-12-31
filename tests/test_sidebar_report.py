"""Ask the developer from the sidebar, through the administrator's WebSocket."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.panel_assistant import support_report
from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.panel_report import panel_report_copy
from custom_components.panel_assistant.runtime import async_get_log_router
from custom_components.panel_assistant.support_links import report_issue_url
from custom_components.panel_assistant.support_report import (
    SUPPORT_REPORT_MARKER,
    SUPPORT_REPORT_SEND_URL,
)
from custom_components.panel_assistant.transport_sessions import (
    SIGNAL_SIDEBAR,
    async_get_sessions,
)

from .config_flow_helpers import _zeroconf_info
from .test_availability import STORED, _health_by_host, _load, _poll
from .test_discovery_identity import _NEW, _REINSTALLED, _original
from .test_panel_logs import log_policy as log_policy
from .test_reliable_panel_logs import _reliable, _report
from .test_transport import (
    DID,
    HEALTH,
    OTHER_DID,
    STATUS,
    WsClientFactory,
    _hello,
    _send,
)

COPY = "panel_assistant/sidebar_report/copy"
SEND = "panel_assistant/sidebar_report/send"
REFERENCE = "PA-482913"
RECEIPT = {
    "reference": REFERENCE,
    "issue_url": report_issue_url(
        REFERENCE,
        title="Message to the developer",
        questions="What would you like to discuss?\n",
    ),
}


@pytest.fixture(autouse=True)
async def _mock_intake(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[None]:
    # The integration may already have cached HA's shared client during setup.
    async with aioclient_mock.create_session(hass.loop) as session:
        monkeypatch.setattr(
            support_report, "async_get_clientsession", lambda _: session
        )
        yield


@pytest.fixture
async def unreachable_entry(
    hass: HomeAssistant, hass_read_only_user: Any
) -> MockConfigEntry:
    entry = await _load(hass, hass_read_only_user.id)
    await _poll(hass, entry, {STORED: CannotConnectError()})
    return entry


def _connection(entry: MockConfigEntry, **fields: Any) -> dict[str, Any]:
    """The request of a panel whose page does not open."""
    return {"entry_id": entry.entry_id, "connection": True, **fields}


async def _copy(client: Any, request: dict[str, Any]) -> str:
    reply = await _send(client, {"type": COPY, **request})
    assert reply["success"], reply
    text: str = reply["result"]["report"]
    return text


async def _ask(
    client: Any, aioclient_mock: AiohttpClientMocker, request: dict[str, Any]
) -> str:
    """Send, check the receipt, and answer the one body that was uploaded."""
    aioclient_mock.clear_requests()
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})
    reply = await _send(client, {"type": SEND, **request})
    assert reply["success"], reply
    assert reply["result"] == RECEIPT
    [(method, url, body, headers)] = aioclient_mock.mock_calls
    assert method == "POST"
    assert str(url) == SUPPORT_REPORT_SEND_URL
    assert headers["Content-Type"] == "text/markdown; charset=utf-8"
    upload: str = body.decode()
    assert upload.startswith(f"{SUPPORT_REPORT_MARKER}\n\n")
    return upload


def _error(reply: dict[str, Any], expected: str) -> None:
    assert not reply["success"], reply
    assert reply["error"]["code"] == expected


def _record(message: str, *, priority: int = 5, source: str = "app") -> dict[str, Any]:
    return {
        "timestamp": dt_util.utcnow().isoformat(),
        "source": source,
        "priority": priority,
        "tag": "SidebarReportTest",
        "pid": 123,
        "message": message,
    }


async def test_connection_report_holds_only_the_selected_panels_facts(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    unreachable_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    other_address = "other-panel.local"
    other = await _load(
        hass,
        hass_read_only_user.id,
        OTHER_DID,
        other_address,
        health=replace(HEALTH, discovery_id=OTHER_DID),
    )
    router = async_get_log_router(hass)
    router.remember(
        unreachable_entry.entry_id,
        DID,
        [
            _record("selected warning"),
            _record("selected informational message", priority=4),
            _record("selected system warning", source="system"),
        ],
    )
    router.remember(other.entry_id, OTHER_DID, [_record("other panel warning")])
    client = await hass_ws_client(hass)
    request = _connection(unreachable_entry, message="It went dark")
    text = await _copy(client, request)
    assert aioclient_mock.mock_calls == []
    assert text.startswith("It went dark\n\n```text\n")
    upload = await _ask(client, aioclient_mock, request)
    assert "\nmessage: It went dark\n" in upload
    for report in (text, upload):
        assert "events[0].kind: panel_unreachable" in report
        assert "panel.name: alpha" in report
        assert "panel.address: http://panel.local:8888" in report
        assert "http://panel.local:8888/api/v1/health" in report
        assert "selected warning" in report
        assert other_address not in report
        assert "other panel warning" not in report
        assert "selected informational message" not in report
        assert "selected system warning" not in report


async def test_a_working_panel_sends_the_configure_report_with_the_message(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    client = await hass_ws_client(hass)
    message = "Better contrast please\n```\nevents[1].kind: literal"
    request = {"entry_id": entry.entry_id, "message": f"  {message} "}
    with patch.object(
        HaPaneldClient, "async_get_diag", AsyncMock(return_value="panel dump")
    ) as diag:
        text = await _copy(client, request)
        assert text == f"{message}\n\n{panel_report_copy(hass, entry)}"
        assert not diag.called, "the text to copy reads nothing from the panel"
        upload = await _ask(client, aioclient_mock, request)
        # The message is optional once there is a panel to report on.
        silent = await _ask(client, aioclient_mock, {"entry_id": entry.entry_id})
    assert "message:" not in silent.split("report.kind")[0]
    # The owner's own fence and look-alike lines stay inside the report.
    assert upload.startswith(
        f"{SUPPORT_REPORT_MARKER}\n\n````text\nmessage:\n"
        "  Better contrast please\n  ```\n  events[1].kind: literal\n"
        "panel_assistant.version: "
    )
    assert "\nreport.kind: panel\n" in upload
    assert "\npanel_diagnostics.text: panel dump\n" in upload
    assert await _copy(client, {"entry_id": entry.entry_id}) == panel_report_copy(
        hass, entry
    )


async def test_a_panel_that_is_not_loaded_still_sends_and_copies(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    unreachable_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    assert await hass.config_entries.async_unload(unreachable_entry.entry_id)
    client = await hass_ws_client(hass)
    request = {"entry_id": unreachable_entry.entry_id, "message": "Help"}
    with patch.object(
        HaPaneldClient, "async_get_diag", AsyncMock(side_effect=CannotConnectError())
    ):
        upload = await _ask(client, aioclient_mock, request)
    assert "message: Help\n" in upload
    assert "\nreport.kind: panel\n" in upload
    assert (await _copy(client, request)).startswith("Help\n\n")


async def test_without_a_panel_only_the_message_and_versions_go(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    unreachable_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    client = await hass_ws_client(hass)
    upload = await _ask(client, aioclient_mock, {"message": "Lovely"})
    lines = upload.split("```text\n")[1].removesuffix("\n```").splitlines()
    assert lines[0] == "message: Lovely"
    versions = ["panel_assistant.version", "panel_assistant.build"]
    assert [line.partition(": ")[0] for line in lines[1:]] == [
        *versions,
        "home_assistant.version",
    ]
    text = await _copy(client, {"message": "Lovely"})
    assert text == "Lovely\n\n" + "\n".join(["```text", *lines[1:], "```"])


@pytest.mark.parametrize(
    ("status", "response"), [(503, {}), (201, {"id": "external/123456"})]
)
async def test_transport_refusal_or_invalid_receipt_does_not_report_success(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    unreachable_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    status: int,
    response: dict[str, str],
) -> None:
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=status, json=response)
    client = await hass_ws_client(hass)
    request = {"type": SEND, **_connection(unreachable_entry)}
    _error(await _send(client, request), "send_failed")
    assert len(aioclient_mock.mock_calls) == 1


@pytest.mark.parametrize("command", [COPY, SEND])
async def test_refuses_what_it_cannot_report(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    unreachable_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    command: str,
) -> None:
    request = {"type": command, **_connection(unreachable_entry, message="Hi")}
    reader = await hass_ws_client(hass, hass_read_only_access_token)
    _error(await _send(reader, request), "unauthorized")
    client = await hass_ws_client(hass)
    for invalid in ({"message": "x" * 4001}, {"address": "panel.local"}):
        _error(await _send(client, {**request, **invalid}), "invalid_format")
    foreign = MockConfigEntry(domain="other")
    foreign.add_to_hass(hass)
    for unavailable in (
        {"message": "  "},
        {"entry_id": "unknown-panel", "message": "Hi"},
        {"entry_id": foreign.entry_id, "message": "Hi"},
    ):
        reply = await _send(client, {"type": command, **unavailable})
        _error(reply, "not_available")
    assert await hass.config_entries.async_unload(unreachable_entry.entry_id)
    _error(await _send(client, request), "not_available")
    assert not aioclient_mock.mock_calls


@pytest.mark.usefixtures("log_policy")
async def test_report_excludes_late_warnings_from_the_retired_installation(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = await _original(hass, hass_read_only_user.id)
    sessions = async_get_sessions(hass)
    router = async_get_log_router(hass)
    delivery_started = asyncio.Event()
    finish_delivery = asyncio.Event()
    old_disconnected = asyncio.Event()
    await router.async_configure(
        {
            "destination": {"protocol": "tcp", "host": "collector", "port": 514},
            "sources": {"app": 5},
        }
    )

    async def hold_delivery(*args: Any) -> bool:
        delivery_started.set()
        await finish_delivery.wait()
        return True

    monkeypatch.setattr(router, "_forward", hold_delivery)
    old_panel = await hass_ws_client(hass, hass_read_only_access_token)
    old_grant = await _reliable(old_panel)
    await old_panel.send_json(
        {
            "id": 73,
            **_report(
                old_grant["session"],
                records=[_record("retired warning")],
                dropped=0,
                drops={},
            ),
        }
    )

    # On the event loop: a plain function runs in the executor, and setting an
    # asyncio.Event from a worker thread never wakes a test already waiting on it.
    @callback
    def session_changed(entry_id: str | None, _topic: str) -> None:
        if entry_id == entry.entry_id and sessions.get(entry_id) is None:
            old_disconnected.set()

    unsubscribe = async_dispatcher_connect(hass, SIGNAL_SIDEBAR, session_changed)
    try:
        await asyncio.wait_for(delivery_started.wait(), 5)
        await old_panel.close()
        await asyncio.wait_for(old_disconnected.wait(), 5)
        with (
            patch.object(
                HaPaneldClient,
                "async_get_health",
                _health_by_host({STORED: CannotConnectError(), _NEW: _REINSTALLED}),
            ),
            patch.object(
                HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
            ),
        ):
            adoption = await hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": config_entries.SOURCE_ZEROCONF},
                data=_zeroconf_info(discovery_id=OTHER_DID, host=_NEW),
            )
            assert adoption["step_id"] == "confirm_discovery"
            adoption = await hass.config_entries.flow.async_configure(
                adoption["flow_id"], {}
            )
            assert adoption["type"] is FlowResultType.ABORT
            assert adoption["reason"] == "already_configured"
            assert entry.unique_id == OTHER_DID
            finish_delivery.set()
            await hass.async_block_till_done(wait_background_tasks=True)
            assert DID not in router.receipts

            new_panel = await hass_ws_client(hass, hass_read_only_access_token)
            current_stream = "b" * 32
            reply = await _send(
                new_panel,
                _hello(
                    did=OTHER_DID,
                    addresses=[_NEW],
                    capabilities=["logs"],
                    logs={"reliable": 1, "stream": current_stream},
                ),
            )
            assert reply["success"], reply
            batch = _report(
                reply["result"]["session"],
                stream=current_stream,
                records=[_record("current warning")],
                dropped=0,
                drops={},
            )
            delivery = await _send(new_panel, batch)
            assert delivery["success"], delivery
            assert delivery["result"]["accepted"] == 1
            await new_panel.close()
            await hass.async_block_till_done()
        await _poll(hass, entry, {_NEW: CannotConnectError()})
        admin = await hass_ws_client(hass)
        for report in (
            await _copy(admin, _connection(entry)),
            await _ask(admin, aioclient_mock, _connection(entry)),
        ):
            assert "current warning" in report
            assert "retired warning" not in report
    finally:
        unsubscribe()
        finish_delivery.set()
        await hass.async_block_till_done()
