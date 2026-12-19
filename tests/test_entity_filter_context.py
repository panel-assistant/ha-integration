"""Shared begin callers; command registration is explicitly test-only."""

from typing import Any

import pytest
from homeassistant.components import websocket_api

from custom_components.panel_assistant.entity_filter_source import source_identity
from custom_components.panel_assistant.entity_filter_transport import ws_filter_context
from tests.test_entity_filter_observations import Core, _binding, _report
from tests.test_entity_filter_observations import core as core
from tests.test_entity_filter_observations import hass_storage as hass_storage
from tests.test_entity_filter_transport import Native, _context, _send
from tests.test_entity_filter_transport import _report as _native_report
from tests.test_entity_filter_transport import native as native
from tests.test_transport import _open
from tests.test_transport import entry as entry


def _browser_context(**changes: Any) -> dict[str, Any]:
    message = _context("")
    del message["session"]
    return {**message, **changes}


@pytest.fixture
async def context_core(core: Core) -> Core:
    websocket_api.async_register_command(core.hass, ws_filter_context)
    await core.hass.async_block_till_done()
    await core.service.async_refresh()
    return core


@pytest.mark.parametrize("admin", [True, False])
async def test_browser_begin_without_native_hello_binds_core_source(
    context_core: Core, hass_read_only_access_token: str, admin: bool
) -> None:
    client = (
        context_core.admin
        if admin
        else await context_core.clients(context_core.hass, hass_read_only_access_token)
    )
    response = await _send(client, _browser_context())
    assert response["success"], response
    context = response["result"]
    assert context["dashboard"] == "lovelace" and context["view"] == "room"
    assert context["audit_eligible"] is False
    loaded = await _send(client, {"type": "lovelace/config"})
    assert loaded["success"]
    identity = source_identity(loaded["result"])
    assert {key: context["source"][key] for key in ("version", "hash")} == {
        "version": identity.version,
        "hash": identity.hash,
    }
    result = await _report(client, read=["light.static"], **_binding(context))
    assert result == {
        "accepted": 1,
        "audit": {"status": "incomplete", "reason": "evidence_only"},
    }


async def test_browser_begin_does_not_expose_inaccessible_source(
    context_core: Core, hass_read_only_access_token: str
) -> None:
    await context_core.dashboard("dashboard-private", admin_only=True)
    client = await context_core.clients(context_core.hass, hass_read_only_access_token)
    errors = []
    for path in ("dashboard-private", "dashboard-absent"):
        response = await _send(client, _browser_context(dashboard=path))
        assert not response["success"] and "result" not in response
        assert response["error"]["code"] == "not_found"
        errors.append(response["error"])
    assert errors[0] == errors[1]
    response = await _send(
        context_core.admin, _browser_context(dashboard="dashboard-private")
    )
    assert response["success"] and response["result"]["audit_eligible"] is False


@pytest.mark.parametrize("session", [None, "", False, 1, [], "x" * 65])
async def test_explicit_invalid_session_never_becomes_browser(
    context_core: Core, session: Any
) -> None:
    response = await _send(context_core.admin, _browser_context(session=session))
    assert not response["success"] and response["error"]["code"] == "invalid_format"
    assert "result" not in response


async def test_unknown_native_token_does_not_fall_back_to_browser(
    context_core: Core,
) -> None:
    response = await _send(context_core.admin, _context("x" * 64))
    assert not response["success"] and response["error"]["code"] == "session_unknown"
    # The same authenticated connection can begin only by explicitly omitting it.
    response = await _send(context_core.admin, _browser_context())
    assert response["success"] and response["result"]["audit_eligible"] is False


async def test_browser_begin_on_native_socket_has_no_native_lease_authority(
    native: Native,
) -> None:
    browser = await _send(native.client, _browser_context())
    assert browser["success"]
    native_context = await _send(native.client, _context(native.token))
    assert native_context["success"]
    browser_context = browser["result"]
    panel_context = native_context["result"]
    assert browser_context["context"] != panel_context["context"]
    for context, same_principal in ((browser_context, True), (panel_context, False)):
        result = await _report(
            native.client, read=["light.static"], **_binding(context)
        )
        assert result["accepted"] == 1
        assert result["audit"]["reason"] == (
            "evidence_only" if same_principal else "unknown_context"
        )
    for context, same_principal in ((panel_context, True), (browser_context, False)):
        response = await _send(
            native.client,
            _native_report(native.token, read=["light.static"], **_binding(context)),
        )
        assert response["success"] and response["result"]["accepted"] == 1
        assert response["result"]["audit"]["reason"] == (
            "evidence_only" if same_principal else "unknown_context"
        )


async def test_browser_begin_cannot_bypass_supplied_native_capability(
    native: Native,
) -> None:
    native.session.capabilities -= {"entity_filter"}
    response = await _send(native.client, _context(native.token))
    assert not response["success"]
    assert response["error"]["code"] == "analysis_unavailable"
    response = await _send(native.client, _browser_context())
    assert response["success"] and response["result"]["audit_eligible"] is False
    # A browser lease grants no native reporting authority on that same socket.
    response = await _send(
        native.client,
        _native_report(
            native.token, read=["light.static"], **_binding(response["result"])
        ),
    )
    assert response["success"] and response["result"]["accepted"] == 0
    assert response["result"]["audit"] == {
        "status": "incomplete",
        "reason": "evidence_only",
    }
    assert native.session.filter_status is None


async def test_replaced_native_token_never_becomes_browser(
    native: Native, hass_read_only_access_token: str
) -> None:
    replacement = await native.core.clients(
        native.core.hass, hass_read_only_access_token
    )
    assert await _open(replacement) != native.token
    closed = await native.client.receive_json()
    assert closed["event"]["kind"] == "session_closed"
    response = await _send(replacement, _context(native.token))
    assert not response["success"] and response["error"]["code"] == "session_unknown"
    response = await _send(replacement, _browser_context())
    assert response["success"] and response["result"]["audit_eligible"] is False


async def test_production_admits_an_admin_browser_context_without_audit(
    core: Core, entry: Any
) -> None:
    """Default enrolment registers the shared context; a browser cannot audit."""
    response = await _send(core.admin, _browser_context())
    assert response["success"], response
    assert response["result"]["audit_eligible"] is False
