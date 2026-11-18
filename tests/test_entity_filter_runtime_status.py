"""Optional runtime wakeups through authenticated observation callers.

Native/browser handlers and the native capability are enabled only by fixtures;
this does not qualify production registration or runtime construction.
"""

import asyncio
import threading
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import pytest
from homeassistant.components import websocket_api

from custom_components.panel_assistant import entity_filter_evidence as evidence
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.entity_filter_transport import (
    ws_browser_filter_report,
)
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests.test_entity_filter_observations import _report as _common_report
from tests.test_entity_filter_transport import (
    Native,
    _applied,
    _report,
    _send,
)
from tests.test_entity_filter_transport import core as core
from tests.test_entity_filter_transport import entry as entry
from tests.test_entity_filter_transport import hass_storage as hass_storage
from tests.test_entity_filter_transport import native as native
from tests.test_transport import _open


@dataclass
class RuntimeSink:
    """Capture the public session status when a synchronous consumer is woken."""

    session: Any
    received: list[tuple[str, Any]] = field(default_factory=list)

    def changed(self, entry_id: str) -> None:
        self.received.append((entry_id, deepcopy(self.session.filter_status)))


@pytest.fixture
def runtime(native: Native) -> Iterator[RuntimeSink]:
    sink = RuntimeSink(native.session)
    domain = native.core.hass.data[DOMAIN]
    original = domain.get("entity_filter_runtime")
    domain["entity_filter_runtime"] = sink
    try:
        yield sink
    finally:
        if original is None:
            domain.pop("entity_filter_runtime", None)
        else:
            domain["entity_filter_runtime"] = original


@pytest.mark.parametrize("read", [[], ["light.static"]])
async def test_admitted_native_status_wakes_with_fully_assigned_claim(
    native: Native, runtime: RuntimeSink, read: list[str]
) -> None:
    applied = _applied(
        stream="held",
        hash="a" * 16,
        count=1,
        authority="server",
        pending="b" * 16,
    )
    response = await _send(
        native.client, _report(native.token, read=read, applied=applied)
    )
    assert response["success"] and response["result"]["accepted"] == len(read)
    status = native.session.filter_status
    assert runtime.received == [
        (
            native.session.entry_id,
            {
                "dashboard": "lovelace",
                "view": "room",
                "applied": applied,
                "received_at": status["received_at"],
            },
        )
    ]
    assert runtime.received[0][1] == status
    assert datetime.fromisoformat(status["received_at"]).utcoffset() is not None


async def test_native_status_without_runtime_remains_usable(
    native: Native, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        patch.delitem(native.core.hass.data[DOMAIN], "entity_filter_runtime")
        assert "entity_filter_runtime" not in native.core.hass.data[DOMAIN]
        response = await _send(native.client, _report(native.token))
        assert response["success"] and response["result"]["accepted"] == 0
        assert native.session.filter_status["applied"] == _applied()
        assert "entity_filter_runtime" not in native.core.hass.data[DOMAIN]


async def test_browser_and_native_without_applied_do_not_wake(
    native: Native, runtime: RuntimeSink
) -> None:
    websocket_api.async_register_command(native.core.hass, ws_browser_filter_report)
    browser_report = _report(native.token, read=["light.static"])
    browser_report["type"] = "panel_assistant/browser_filter_report"
    browser_report.pop("session")
    browser_report.pop("applied")
    response = await _send(native.client, browser_report)
    assert response["success"] and response["result"]["accepted"] == 1
    # The shared operation also accepts native evidence without an applied claim.
    result = await _common_report(
        native.client, session=native.token, read=["light.static"]
    )
    assert result["accepted"] == 1
    assert native.session.filter_status is None
    assert runtime.received == []


@pytest.mark.parametrize(
    "refusal", ["malformed", "stale_session", "inaccessible", "ungranted"]
)
async def test_refused_native_status_does_not_wake(
    native: Native, runtime: RuntimeSink, refusal: str
) -> None:
    message = _report(native.token)
    if refusal == "malformed":
        message["applied"] = _applied(count=True)
    elif refusal == "stale_session":
        message["session"] = "x" * 64
    elif refusal == "inaccessible":
        await native.core.dashboard("dashboard-admin", admin_only=True)
        message["dashboard"] = "dashboard-admin"
    else:
        native.session.capabilities -= {"entity_filter"}
    response = await _send(native.client, message)
    if refusal in ("malformed", "stale_session"):
        assert not response["success"]
        assert response["error"]["code"] == (
            "invalid_format" if refusal == "malformed" else "session_unknown"
        )
    else:
        assert response["success"] and response["result"]["accepted"] == 0
    assert native.session.filter_status is None
    assert runtime.received == []


@pytest.mark.parametrize("guard", ["dashboard_revoked", "session_replaced"])
async def test_inflight_native_status_cannot_wake_after_admission_changes(
    native: Native,
    runtime: RuntimeSink,
    monkeypatch: pytest.MonkeyPatch,
    hass_read_only_access_token: str,
    guard: str,
) -> None:
    await native.core.dashboard("dashboard-racing")
    assert (await _send(native.client, _report(native.token)))["success"]
    assert len(runtime.received) == 1
    latest = deepcopy(native.session.filter_status)
    runtime.received.clear()
    entered, release = asyncio.Event(), threading.Event()
    update = evidence._raw_update

    def paused_update(*args: Any, **kwargs: Any) -> Any:
        native.core.hass.loop.call_soon_threadsafe(entered.set)
        assert release.wait(5), "native raw report was never released"
        return update(*args, **kwargs)

    monkeypatch.setattr(evidence, "_raw_update", paused_update)
    await native.client.send_json_auto_id(
        _report(native.token, dashboard="dashboard-racing", read=["light.static"])
    )
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        if guard == "dashboard_revoked":
            response = await _send(
                native.core.admin,
                {
                    "type": "frontend/update_panel",
                    "url_path": "dashboard-racing",
                    "require_admin": True,
                },
            )
            assert response["success"]
        else:
            replacement = await native.core.clients(
                native.core.hass, hass_read_only_access_token
            )
            await _open(replacement)
            closed = await native.client.receive_json()
            assert closed["event"]["kind"] == "session_closed"
    finally:
        release.set()
    async with asyncio.timeout(5):
        response = await native.client.receive_json()
    if guard == "dashboard_revoked":
        assert response["success"] and response["result"]["accepted"] == 0
        assert native.session.filter_status == latest
    else:
        assert not response["success"]
        assert response["error"]["code"] == "session_unknown"
        assert native.session.filter_status is None
        assert (
            async_get_sessions(native.core.hass)
            .get(native.session.entry_id)
            .filter_status
            is None
        )
    assert runtime.received == []
