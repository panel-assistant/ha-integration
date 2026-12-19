"""Native observation adapter callers with explicit test-only registration.

The real hello deliberately does not negotiate entity_filter. A test-only grant
exercises these dormant handlers without claiming production registration.
"""

import asyncio
import json
import threading
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import pytest
from homeassistant.components import websocket_api
from homeassistant.helpers import entity_registry as er

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_evidence as evidence
from custom_components.panel_assistant.entity_filter_transport import (
    ws_filter_context,
    ws_filter_report,
)
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests.test_entity_filter_observations import Core, _binding, _wait_saved
from tests.test_entity_filter_observations import core as core
from tests.test_entity_filter_observations import hass_storage as hass_storage
from tests.test_transport import HELLO, _open
from tests.test_transport import entry as entry

REPORT = "panel_assistant/filter_report"
CONTEXT = "panel_assistant/filter_context"
_PROMOTED = (
    "static",
    "observed",
    "pins",
    "exclusions",
    "seeded",
    "report_day",
    "audits",
    "audit_generation",
    "revision",
    "effective",
)


def _applied(**changes: Any) -> dict[str, Any]:
    return {
        "hash": "",
        "count": 0,
        "authority": "manual",
        "stream": "unfiltered",
        "pending": None,
        **changes,
    }


def _report(token: str, **changes: Any) -> dict[str, Any]:
    return {
        "type": REPORT,
        "session": token,
        "dashboard": "lovelace",
        "view": "room",
        "read": [],
        "missing": [],
        "dropped": 0,
        "complete": False,
        "applied": _applied(),
        **changes,
    }


async def _send(client: Any, message: dict[str, Any]) -> dict[str, Any]:
    await client.send_json_auto_id(message)
    async with asyncio.timeout(5):
        return await client.receive_json()


@dataclass
class Native:
    core: Core
    client: Any
    token: str
    session: Any


@pytest.fixture
async def native(core: Core, entry: Any, hass_read_only_access_token: str) -> Native:
    # The candidate handlers stay dormant in production setup.
    websocket_api.async_register_command(core.hass, ws_filter_report)
    websocket_api.async_register_command(core.hass, ws_filter_context)
    client = await core.clients(core.hass, hass_read_only_access_token)
    token = await _open(client)
    session = async_get_sessions(core.hass).get(entry.entry_id)
    assert session is not None
    assert "entity_filter" not in session.capabilities
    session.capabilities |= {"entity_filter"}  # Test-only grant; hello stays unchanged.
    await core.hass.async_block_till_done()
    await core.service.async_refresh()
    return Native(core, client, token, session)


@pytest.mark.parametrize("stream", ["unfiltered", "filtered", "held"])
async def test_registered_native_report_uses_common_ingestion(
    native: Native, stream: str
) -> None:
    before = await native.core.service.async_get_document("lovelace")
    applied = _applied(
        stream=stream,
        hash="" if stream == "unfiltered" else "a" * 16,
        count=0 if stream == "unfiltered" else 1,
    )
    response = await _send(
        native.client, _report(native.token, read=["light.static"], applied=applied)
    )
    assert response["success"], response
    assert response["result"]["accepted"] == 1
    saved = await _wait_saved(native.core.hass, "lovelace", {"light.static"})
    row = saved["raw_observations"]["ids"]["light.static"]
    assert row["observer"] == "panel" and row["stream"] == stream
    assert native.session.filter_status["applied"] == applied
    # A filtered render's read counts a report-day (test_entity_filter_report_days);
    # nothing else that is promoted moves, and other streams move nothing.
    counted = 1 if stream == "filtered" else 0
    assert {key: saved.get(key) for key in _PROMOTED} == {
        **{key: before.get(key) for key in _PROMOTED},
        "report_day": before["report_day"] + counted,
    }


def _context(token: str, **changes: Any) -> dict[str, Any]:
    return {
        "type": CONTEXT,
        "session": token,
        "dashboard": "lovelace",
        "view": "room",
        "render_nonce": "render_1",
        **changes,
    }


async def test_production_setup_grants_the_filter_only_where_it_is_offered(
    core: Core,
    entry: Any,
    hass_read_only_access_token: str,
) -> None:
    client = await core.clients(core.hass, hass_read_only_access_token)
    token = await _open(client, capabilities=[*HELLO["capabilities"], "management"])
    session = async_get_sessions(core.hass).get(entry.entry_id)
    assert "entity_filter" not in session.capabilities
    response = await _send(client, _report(token))
    assert response["success"] and response["result"]["accepted"] == 0
    client = await core.clients(core.hass, hass_read_only_access_token)
    token = await _open(
        client, capabilities=[*HELLO["capabilities"], "management", "entity_filter"]
    )
    session = async_get_sessions(core.hass).get(entry.entry_id)
    assert "entity_filter" in session.capabilities
    response = await _send(client, _report(token))
    assert response["success"], response


@pytest.mark.parametrize(
    "changes",
    [
        {"complete": 1},
        {"dropped": True},
        {"dropped": -1},
        {"read": ["INVALID"]},
        {"read": ["light.static"] * 1025},
        {"extra": "not permitted"},
        {"context": "partial"},
        {"applied": _applied(count=True)},
        {"applied": _applied(count=50001)},
        {"applied": _applied(authority="future")},
        {"applied": _applied(pending="short")},
        {"applied": _applied(hash="a" * 16)},
        {"applied": {**_applied(), "extra": True}},
    ],
)
async def test_native_report_schema_rejects_invalid_values_without_effects(
    native: Native,
    changes: dict[str, Any],
) -> None:
    before = await native.core.service.async_get_document("lovelace")
    response = await _send(native.client, _report(native.token, **changes))
    assert not response["success"]
    assert response["error"]["code"] == "invalid_format"
    assert native.session.filter_status is None
    assert await native.core.service.async_get_document("lovelace") == before


async def test_native_context_uses_core_id_and_strict_schema(native: Native) -> None:
    response = await _send(native.client, _context(native.token))
    assert response["success"]
    context = response["result"]
    assert context["audit_eligible"] is False
    response = await _send(
        native.client,
        _report(
            native.token, read=["light.static"], complete=True, **_binding(context)
        ),
    )
    assert response["success"] and response["result"]["accepted"] == 1
    for changes in ({"render_nonce": True}, {"view": False}, {"extra": True}):
        response = await _send(native.client, _context(native.token, **changes))
        assert not response["success"] and response["error"]["code"] == "invalid_format"


async def test_native_report_id_cannot_be_boolean(native: Native) -> None:
    await native.client.send_json({"id": True, **_report(native.token)})
    async with asyncio.timeout(5):
        response = await native.client.receive_json()
    assert not response["success"] and response["error"]["code"] == "invalid_format"
    assert native.session.filter_status is None


@pytest.mark.parametrize("fence", ["unknown", "wrong_connection", "replaced"])
async def test_native_session_fences_apply_to_context_and_report(
    native: Native,
    hass_read_only_access_token: str,
    fence: str,
) -> None:
    client, token = native.client, native.token
    if fence == "unknown":
        token = "x" * 64
    elif fence == "wrong_connection":
        client = await native.core.clients(
            native.core.hass, hass_read_only_access_token
        )
    else:
        replacement = await native.core.clients(
            native.core.hass, hass_read_only_access_token
        )
        assert await _open(replacement) != token
        closed = await native.client.receive_json()
        assert closed["event"]["kind"] == "session_closed"
    for message in (_report(token), _context(token)):
        response = await _send(client, message)
        assert (
            not response["success"] and response["error"]["code"] == "session_unknown"
        )
    assert native.session.filter_status is None


async def test_ungranted_native_report_is_zero_and_context_refused(
    native: Native,
) -> None:
    native.session.capabilities -= {"entity_filter"}
    before = await native.core.service.async_get_document("lovelace")
    response = await _send(native.client, _report(native.token, read=["light.static"]))
    assert response["success"] and response["result"]["accepted"] == 0
    assert response["result"]["audit"] == {
        "status": "incomplete",
        "reason": "evidence_only",
    }
    assert native.core.service.observation_drops["capability_not_granted"] == 1
    response = await _send(native.client, _context(native.token))
    assert (
        not response["success"] and response["error"]["code"] == "analysis_unavailable"
    )
    assert native.session.filter_status is None
    assert await native.core.service.async_get_document("lovelace") == before


@pytest.mark.parametrize("array", ["read", "missing"])
async def test_native_both_arrays_obey_core_entity_read_permissions(
    native: Native,
    hass_read_only_user: Any,
    array: str,
) -> None:
    hass_read_only_user.mock_policy(
        {"entities": {"entity_ids": {"sensor.allowed": {"read": True}}}}
    )
    if array == "read":
        for entity_id in ("sensor.allowed", "sensor.denied"):
            native.core.hass.states.async_set(entity_id, "1")
    else:
        for name in ("allowed", "denied"):
            er.async_get(native.core.hass).async_get_or_create(
                "sensor", "test", name, suggested_object_id=name
            )
    response = await _send(
        native.client,
        _report(
            native.token,
            **{array: ["sensor.allowed", "sensor.denied", "sensor.absent"]},
        ),
    )
    assert response["success"] and response["result"]["accepted"] == 1
    saved = await _wait_saved(native.core.hass, "lovelace", {"sensor.allowed"})
    raw = saved["raw_observations"]
    assert set(raw["ids"]) == {"sensor.allowed"}
    assert raw["dropped"]["denied"] == raw["dropped"]["unknown"] == 1
    assert raw["ids"]["sensor.allowed"]["missing"] == (array == "missing")


async def test_native_envelope_dashboard_admission_is_independent_of_context(
    native: Native,
) -> None:
    await native.core.dashboard("dashboard-other")
    begin = await _send(native.client, _context(native.token))
    assert begin["success"]
    response = await _send(
        native.client,
        _report(
            native.token,
            dashboard="dashboard-other",
            read=["light.static"],
            **_binding(begin["result"]),
        ),
    )
    assert response["success"] and response["result"]["accepted"] == 1
    saved = await _wait_saved(native.core.hass, "dashboard-other", {"light.static"})
    assert (
        saved["raw_observations"]["ids"]["light.static"]["context_status"]
        == "stale_context"
    )
    assert native.session.filter_status["dashboard"] == "dashboard-other"


async def test_status_only_report_is_latest_volatile_and_cleared_on_replacement(
    native: Native,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await native.core.dashboard("dashboard-other")
    await native.core.dashboard("dashboard-admin", admin_only=True)
    # Finish dashboard setup before measuring effects of status-only reports.
    await native.core.hass.async_block_till_done()
    await native.core.service.async_refresh()
    before = {
        path: await native.core.service.async_get_document(path)
        for path in ("lovelace", "dashboard-other")
    }
    for path in ("lovelace", "dashboard-other"):
        response = await _send(native.client, _report(native.token, dashboard=path))
        assert response["success"] and response["result"]["accepted"] == 0
        status = native.session.filter_status
        assert status["dashboard"] == path and status["view"] == "room"
        assert status["applied"] == _applied()
        assert datetime.fromisoformat(status["received_at"]).utcoffset() is not None
        assert await native.core.service.async_get_document(path) == before[path]
    latest = deepcopy(native.session.filter_status)
    for path in ("dashboard-absent", "dashboard-admin"):
        response = await _send(
            native.client, _report(native.token, dashboard=path, read=["light.static"])
        )
        assert response["success"] and response["result"]["accepted"] == 0
        assert native.session.filter_status == latest
        response = await _send(native.client, _context(native.token, dashboard=path))
        assert not response["success"] and response["error"]["code"] == "not_found"
    # An explicit analysis may advance its diagnostic timestamp independently
    # of status ingestion. Force that distinction even with Core's frozen clock.
    after_reports = documents.dt_util.utcnow() + timedelta(seconds=1)
    monkeypatch.setattr(documents.dt_util, "utcnow", lambda: after_reports)
    await native.core.service.async_refresh()
    await native.core.reload()
    for path, original in before.items():
        current = await native.core.service.async_get_document(path)
        if original is None:
            assert current is None
            continue
        assert current is not None
        assert current["analyzed_at"] != original["analyzed_at"]
        # Reload invalidates analysis authority; persisted evidence is stable
        # except for the explicitly refreshed analysis timestamp.
        original = {
            key: value for key, value in original.items() if key != "analyzed_at"
        }
        current.pop("analyzed_at")
        assert current == {**original, "analysis_available": False}
    replacement = await native.core.clients(
        native.core.hass, hass_read_only_access_token
    )
    await _open(replacement)
    assert native.session.filter_status is None
    assert (
        async_get_sessions(native.core.hass).get(native.session.entry_id).filter_status
        is None
    )


@pytest.mark.parametrize(
    "applied",
    [
        _applied(stream="held"),
        _applied(stream="filtered"),
        _applied(
            stream="filtered",
            hash="a" * 16,
            count=50000,
            authority="server",
            pending="b" * 16,
        ),
    ],
)
async def test_native_applied_status_accepts_documented_limits(
    native: Native, applied: dict[str, Any]
) -> None:
    response = await _send(native.client, _report(native.token, applied=applied))
    assert response["success"] and response["result"]["accepted"] == 0
    assert native.session.filter_status["applied"] == applied


def _sized_report(token: str, size: int, message_id: int) -> dict[str, Any]:
    message = {"id": message_id, **_report(token, view="café", read=["light.static"])}

    def length() -> int:
        return len(
            json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode()
        )

    while size - length() > 258:
        message["read"].append("sensor." + "a" * 248)
    remaining = size - length()
    if remaining < 11:
        message["read"][-1] = message["read"][-1][:-20]
        remaining += 20
    message["read"].append("sensor." + "b" * (remaining - 10))
    assert length() == size
    return message


async def test_complete_native_utf8_envelope_boundary(native: Native) -> None:
    accepted = _sized_report(native.token, 66560, 2**53 - 2)
    await native.client.send_json(accepted)
    response = await native.client.receive_json()
    assert response["success"], response
    assert response["result"]["accepted"] == 1
    saved = await _wait_saved(native.core.hass, "lovelace", {"light.static"})
    assert set(saved["raw_observations"]["ids"]) == {"light.static"}
    latest = deepcopy(native.session.filter_status)
    await native.client.send_json(_sized_report(native.token, 66561, 2**53 - 1))
    response = await native.client.receive_json()
    assert not response["success"] and response["error"]["code"] == "invalid_format"
    assert native.session.filter_status == latest


async def test_status_only_does_not_extend_browser_document_retention(
    native: Native,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = "dashboard-browser"
    await native.core.dashboard(path)
    await native.core.service.async_report_browser(path)
    await native.core.service.async_refresh()
    before = await native.core.service.async_get_document(path)
    assert before is not None
    start = documents.dt_util.utcnow()
    monkeypatch.setattr(documents.dt_util, "utcnow", lambda: start + timedelta(days=29))
    response = await _send(native.client, _report(native.token, dashboard=path))
    assert response["success"] and response["result"]["accepted"] == 0
    assert await native.core.service.async_get_document(path) == before
    monkeypatch.setattr(documents.dt_util, "utcnow", lambda: start + timedelta(days=31))
    await native.core.service.async_refresh()
    await native.core.reload()
    assert await native.core.service.async_get_document(path) is None


async def test_websocket_close_clears_volatile_status(native: Native) -> None:
    response = await _send(native.client, _report(native.token))
    assert response["success"] and native.session.filter_status is not None
    await native.client.close()
    await native.core.hass.async_block_till_done()
    assert native.session.closed_at is not None
    assert native.session.filter_status is None
    assert async_get_sessions(native.core.hass).get(native.session.entry_id) is None


@pytest.mark.parametrize("guard", ["dashboard_revoked", "session_replaced"])
async def test_inflight_native_report_cannot_write_status_after_admission_changes(
    native: Native,
    monkeypatch: pytest.MonkeyPatch,
    hass_read_only_access_token: str,
    guard: str,
) -> None:
    await native.core.dashboard("dashboard-racing")
    assert (await _send(native.client, _report(native.token)))["success"]
    latest = deepcopy(native.session.filter_status)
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
        assert (
            not response["success"] and response["error"]["code"] == "session_unknown"
        )
        assert native.session.filter_status is None
        assert (
            async_get_sessions(native.core.hass)
            .get(native.session.entry_id)
            .filter_status
            is None
        )
