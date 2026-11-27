"""Exercise panel-unreachable reports through the administrator's WebSocket."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from dataclasses import replace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.panel_assistant import support_report
from custom_components.panel_assistant.client import CannotConnectError
from custom_components.panel_assistant.panel_logs import async_get_log_router
from custom_components.panel_assistant.support_report import (
    SUPPORT_REPORT_MARKER,
    SUPPORT_REPORT_SEND_URL,
)
from custom_components.panel_assistant.transport_protocol import CAPABILITY_UI_BUNDLE

from .test_availability import STORED, _load, _poll
from .test_transport import HEALTH, HELLO, OTHER_DID, WsClientFactory, _open, _send

PREVIEW = "panel_assistant/sidebar_report"
SEND = "panel_assistant/sidebar_report/send"
REFERENCE = "PA-482913"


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


def _request(entry_id: str, token: str | None = None) -> dict[str, Any]:
    if token is None:
        return {"type": PREVIEW, "entry_id": entry_id}
    return {"type": SEND, "entry_id": entry_id, "token": token}


async def _preview(client: Any, entry_id: str) -> dict[str, Any]:
    reply = await _send(client, _request(entry_id))
    assert reply["success"], reply
    result: dict[str, Any] = reply["result"]
    return result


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


async def test_preview_and_confirm_send_only_the_selected_panels_report(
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
        [
            _record("selected warning"),
            _record("selected informational message", priority=4),
            _record("selected system warning", source="system"),
        ],
    )
    router.remember(other.entry_id, [_record("other panel warning")])
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})
    client = await hass_ws_client(hass)
    entry_id = unreachable_entry.entry_id
    preview = await _preview(client, entry_id)
    assert aioclient_mock.mock_calls == []
    report = preview["report"]
    assert "events[0].kind: panel_unreachable" in report
    assert "panel.name: alpha" in report
    assert "panel.address: http://panel.local:8888" in report
    assert "http://panel.local:8888/api/v1/health" in report
    assert "selected warning" in report
    assert other_address not in report
    assert "other panel warning" not in report
    assert "selected informational message" not in report
    assert "selected system warning" not in report

    router.remember(entry_id, [_record("warning after preview")])
    confirm = _request(entry_id, preview["token"])
    reply = await _send(client, confirm)
    assert reply["success"], reply
    assert reply["result"] == {"reference": REFERENCE}
    assert len(aioclient_mock.mock_calls) == 1
    method, url, body, headers = aioclient_mock.mock_calls[0]
    assert method == "POST"
    assert str(url) == SUPPORT_REPORT_SEND_URL
    upload = body.decode("utf-8")
    assert upload.startswith(f"{SUPPORT_REPORT_MARKER}\n\n")
    assert "selected warning" in upload
    assert "other panel warning" not in upload
    assert "warning after preview" not in upload
    assert headers["Content-Type"] == "text/markdown; charset=utf-8"

    repeated = await _send(client, confirm)
    assert repeated["success"], repeated
    assert repeated["result"] == {"reference": REFERENCE}
    assert len(aioclient_mock.mock_calls) == 1


async def test_report_token_is_scoped_to_entry_and_admin_browser_session(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_read_only_user: Any,
    unreachable_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    second_entry = await _load(
        hass,
        hass_read_only_user.id,
        OTHER_DID,
        "other-panel.local",
        health=replace(HEALTH, discovery_id=OTHER_DID),
    )
    entry_id = unreachable_entry.entry_id
    client = await hass_ws_client(hass)
    token = (await _preview(client, entry_id))["token"]
    confirm = _request(entry_id, token)
    wrong_token = ("A" if token[0] != "A" else "B") + token[1:]
    _error(await _send(client, _request(entry_id, wrong_token)), "stale_report")
    _error(await _send(client, _request(second_entry.entry_id, token)), "stale_report")
    _error(await _send(client, _request("unknown-panel")), "not_available")

    other_browser = await hass.auth.async_create_refresh_token(
        hass_admin_user, "http://other-browser/"
    )
    second_admin = await hass.auth.async_create_user(
        "Second", group_ids=["system-admin"]
    )
    other_admin = await hass.auth.async_create_refresh_token(
        second_admin, "http://other-admin/"
    )
    for refresh_token in (other_browser, other_admin):
        other = await hass_ws_client(
            hass, hass.auth.async_create_access_token(refresh_token)
        )
        _error(await _send(other, confirm), "stale_report")
    assert aioclient_mock.mock_calls == []


async def test_report_is_unavailable_once_the_sidebar_route_recovers(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    unreachable_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    client = await hass_ws_client(hass)
    entry_id = unreachable_entry.entry_id
    token = (await _preview(client, entry_id))["token"]
    panel = await hass_ws_client(hass, hass_read_only_access_token)
    await _open(panel, capabilities=[*HELLO["capabilities"], CAPABILITY_UI_BUNDLE])
    _error(await _send(client, _request(entry_id)), "not_available")
    _error(await _send(client, _request(entry_id, token)), "not_available")
    assert aioclient_mock.mock_calls == []


async def test_expired_report_token_cannot_upload(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    unreachable_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = await hass_ws_client(hass)
    entry_id = unreachable_entry.entry_id
    token = (await _preview(client, entry_id))["token"]

    from custom_components.panel_assistant import sidebar_report

    expired = sidebar_report.monotonic() + 601
    monkeypatch.setattr(sidebar_report, "monotonic", lambda: expired)
    _error(await _send(client, _request(entry_id, token)), "stale_report")
    assert aioclient_mock.mock_calls == []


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
    entry_id = unreachable_entry.entry_id
    token = (await _preview(client, entry_id))["token"]
    _error(await _send(client, _request(entry_id, token)), "send_failed")
    assert len(aioclient_mock.mock_calls) == 1


async def test_concurrent_confirmations_share_one_upload(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    unreachable_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    entered = asyncio.Event()
    release = asyncio.Event()

    async def held(method: str, url: Any, _data: Any) -> AiohttpClientMockResponse:
        entered.set()
        await release.wait()
        return AiohttpClientMockResponse(
            method, url, status=201, json={"id": REFERENCE}
        )

    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, side_effect=held)
    refresh_token = await hass.auth.async_create_refresh_token(
        hass_admin_user, "http://browser/"
    )
    access_token = hass.auth.async_create_access_token(refresh_token)
    client = await hass_ws_client(hass, access_token)
    resumed = await hass_ws_client(hass, access_token)
    entry_id = unreachable_entry.entry_id
    token = (await _preview(client, entry_id))["token"]
    confirm = _request(entry_id, token)
    try:
        async with asyncio.timeout(5):
            await client.send_json_auto_id(confirm)
            await entered.wait()
            await resumed.send_json_auto_id(confirm)
            await resumed.send_json_auto_id({"type": "ping"})
            assert (await resumed.receive_json())["type"] == "pong"
            release.set()
            for connection in (client, resumed):
                reply = await connection.receive_json()
                assert reply["success"], reply
                assert reply["result"] == {"reference": REFERENCE}
    finally:
        release.set()
    assert len(aioclient_mock.mock_calls) == 1


async def test_preview_and_send_refuse_non_administrator(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    unreachable_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    admin = await hass_ws_client(hass)
    entry_id = unreachable_entry.entry_id
    token = (await _preview(admin, entry_id))["token"]
    reader = await hass_ws_client(hass, hass_read_only_access_token)
    _error(await _send(reader, _request(entry_id)), "unauthorized")
    _error(await _send(reader, _request(entry_id, token)), "unauthorized")
    assert aioclient_mock.mock_calls == []
