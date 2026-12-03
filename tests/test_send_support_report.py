"""A panel's support report sent through Panel Assistant on its session."""

from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.panel_assistant.support_report import (
    SUPPORT_REPORT_MARKER,
    SUPPORT_REPORT_SEND_URL,
)
from custom_components.panel_assistant.transport_protocol import (
    MAX_SUPPORT_REPORT_BYTES,
)
from tests.test_transport import WsClientFactory, _hello, _send
from tests.test_transport import entry as entry

REFERENCE = "PA-482913"
REPORT = (
    f"{SUPPORT_REPORT_MARKER}\n\n"
    '```json\n{"panel": "Küche", "note": "a \\"quoted\\" line"}\n```\n'
    "Crash: Ünïcode — 日本語 ✓\r\n"
)


OFFER = {"support_report": {"version": 1}}


async def _granted(client: Any, **offer: Any) -> str:
    hello = await _send(client, _hello(**offer))
    assert hello["success"], hello
    token: str = hello["result"]["session"]
    return token


def _report(token: str, report: Any = REPORT) -> dict[str, Any]:
    return {
        "type": "panel_assistant/send_support_report",
        "session": token,
        "report": report,
    }


async def test_a_granted_session_uploads_its_report_unchanged(
    aioclient_mock: AiohttpClientMocker,
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})
    client = await hass_ws_client(hass, hass_read_only_access_token)
    hello = await _send(client, _hello(**OFFER))
    assert hello["result"]["support_report"] == {"version": 1}
    assert "support_report" not in hello["result"]["capabilities"]

    answer = await _send(client, _report(hello["result"]["session"]))

    assert answer["success"], answer
    assert answer["result"] == {"id": REFERENCE}
    assert aioclient_mock.call_count == 1
    assert aioclient_mock.mock_calls[0][2] == REPORT.encode("utf-8")


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param({"status": 503, "json": {"error": "busy"}}, id="unavailable"),
        pytest.param({"status": 201, "json": {"id": "PA-1"}}, id="bad_reference"),
        pytest.param({"status": 201, "json": ["PA-482913"]}, id="not_an_object"),
    ],
)
async def test_an_intake_failure_answers_send_failed(
    aioclient_mock: AiohttpClientMocker,
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    answer: dict[str, Any],
) -> None:
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, **answer)
    client = await hass_ws_client(hass, hass_read_only_access_token)
    token = await _granted(client, **OFFER)

    response = await _send(client, _report(token))

    assert not response["success"]
    assert response["error"]["code"] == "send_failed"
    assert aioclient_mock.call_count == 1


async def test_an_unknown_session_is_refused_and_nothing_is_sent(
    aioclient_mock: AiohttpClientMocker,
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})
    client = await hass_ws_client(hass, hass_read_only_access_token)
    token = await _granted(client, **OFFER)
    other = await hass_ws_client(hass, hass_read_only_access_token)

    response = await _send(other, _report(token))

    assert response["error"]["code"] == "session_unknown"
    assert aioclient_mock.call_count == 0


@pytest.mark.parametrize(
    "offer",
    [
        pytest.param({}, id="not_offered"),
        pytest.param({"support_report": {"version": 2}}, id="unknown_version"),
        pytest.param({"support_report": {"version": "1"}}, id="malformed_version"),
        # An old panel's capability is not the grant.
        pytest.param({"capabilities": ["state", "support_report"]}, id="capability"),
    ],
)
async def test_a_session_without_the_grant_is_refused_and_nothing_is_sent(
    aioclient_mock: AiohttpClientMocker,
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    offer: dict[str, Any],
) -> None:
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})
    client = await hass_ws_client(hass, hass_read_only_access_token)
    hello = await _send(client, _hello(**offer))
    assert hello["success"], hello
    assert "support_report" not in hello["result"]
    assert "support_report" not in hello["result"]["capabilities"]
    token = hello["result"]["session"]

    response = await _send(client, _report(token))

    assert response["error"]["code"] == "support_report_not_granted"
    assert aioclient_mock.call_count == 0


@pytest.mark.parametrize(
    "report",
    [
        pytest.param("A report without its heading", id="no_marker"),
        pytest.param(f"\n{SUPPORT_REPORT_MARKER}\n", id="marker_not_first"),
        pytest.param(
            SUPPORT_REPORT_MARKER + "x" * MAX_SUPPORT_REPORT_BYTES, id="over_1_mib"
        ),
        # Under the bound in characters, over it in UTF-8 bytes.
        pytest.param(
            SUPPORT_REPORT_MARKER + "é" * (MAX_SUPPORT_REPORT_BYTES // 2),
            id="over_1_mib_in_bytes",
        ),
        pytest.param(None, id="not_a_string"),
    ],
)
async def test_a_malformed_report_is_rejected_and_nothing_is_sent(
    aioclient_mock: AiohttpClientMocker,
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    report: Any,
) -> None:
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})
    client = await hass_ws_client(hass, hass_read_only_access_token)
    token = await _granted(client, **OFFER)

    response = await _send(client, _report(token, report))

    assert response["error"]["code"] == "invalid_format"
    assert aioclient_mock.call_count == 0


async def test_a_report_at_the_bound_is_accepted(
    aioclient_mock: AiohttpClientMocker,
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})
    client = await hass_ws_client(hass, hass_read_only_access_token)
    token = await _granted(client, **OFFER)
    report = SUPPORT_REPORT_MARKER + "x" * (
        MAX_SUPPORT_REPORT_BYTES - len(SUPPORT_REPORT_MARKER)
    )

    response = await _send(client, _report(token, report))

    assert response["success"], response
    assert aioclient_mock.mock_calls[0][2] == report.encode("utf-8")
