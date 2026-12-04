"""Explicit native selection through authenticated Core hello and report callers."""

import asyncio
from typing import Any

import pytest
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.entity_filter_source import source_identity
from custom_components.panel_assistant.entity_filter_transport import (
    async_setup_native_filter_transport,
)
from custom_components.panel_assistant.transport_sessions import (
    async_get_sessions,
    signal_native_removed,
    signal_session_changed,
)
from tests.test_entity_filter_observations import (
    _PROMOTED_FIELDS,
    Core,
    _binding,
    _wait_saved,
)
from tests.test_entity_filter_observations import core as core
from tests.test_entity_filter_observations import hass_storage as hass_storage
from tests.test_entity_filter_transport import _context, _report, _send
from tests.test_transport import DID, HELLO, _hello
from tests.test_transport import entry as entry

_OFFER = [*HELLO["capabilities"], "management", "entity_filter"]
# The released native offer, the explicitly selected diagnostic capability and
# central voice.
_NATIVE_OFFER = [
    "state",
    "logs",
    "events",
    "commands",
    "approval",
    "voice",
    "media",
    "voice_stream_session",
    "management",
    "local_adb",
    "local_adb_commands_v1",
    "ui_subscribe",
    "ui_bundle",
    "unknown_state",
    "notifications_v2",
    "notification_rich_v1",
    "entity_filter",
    "voice_central",
]


async def _hello_result(client: Any, capabilities: list[str] = _OFFER) -> Any:
    response = await _send(client, _hello(capabilities=capabilities))
    assert response["success"], response
    return response["result"]


async def test_default_setup_leaves_native_commands_and_grant_disabled(
    core: Core, entry: Any, hass_read_only_access_token: str
) -> None:
    async_setup_native_filter_transport(core.hass)
    client = await core.clients(core.hass, hass_read_only_access_token)
    result = await _hello_result(client)
    assert "management" in result["capabilities"]
    assert "entity_filter" not in result["capabilities"]
    for message in (
        _context(result["session"]),
        _report(result["session"]),
        {"type": "panel_assistant/browser_filter_report"},
    ):
        response = await _send(client, message)
        assert response["error"]["code"] == "unknown_command"


async def test_selected_hello_admits_source_bound_raw_native_evidence(
    core: Core, entry: Any, hass_read_only_access_token: str
) -> None:
    async_setup_native_filter_transport(
        core.hass, entry_ids=frozenset({entry.entry_id})
    )
    client = await core.clients(core.hass, hass_read_only_access_token)
    result = await _hello_result(client)
    assert "entity_filter" in result["capabilities"]
    token = result["session"]
    session = async_get_sessions(core.hass).get(entry.entry_id)
    assert session is not None and session.token == token
    core.hass.states.async_set("sensor.native_extra", "1")
    await core.hass.async_block_till_done()
    await core.service.async_refresh()
    before = await core.service.async_get_document("lovelace")

    response = await _send(client, _context(token))
    assert response["success"], response
    context = response["result"]
    actual = await _send(client, {"type": "lovelace/config"})
    assert actual["success"], actual
    identity = source_identity(actual["result"])
    assert identity is not None
    assert context["source"]["hash"] == identity.hash
    assert context["source"]["version"] == identity.version

    response = await _send(
        client,
        _report(
            token,
            read=["light.static", "sensor.native_extra"],
            complete=True,
            **_binding(context),
        ),
    )
    assert response["success"] and response["result"]["accepted"] == 2
    saved = await _wait_saved(core.hass, "lovelace", {"sensor.native_extra"})
    row = saved["raw_observations"]["ids"]["sensor.native_extra"]
    assert row["observer"] == "panel" and row["stream"] == "unfiltered"
    assert session.filter_status["applied"] == _report(token)["applied"]
    assert {key: saved.get(key) for key in _PROMOTED_FIELDS} == {
        key: before.get(key) for key in _PROMOTED_FIELDS
    }
    # Native selection does not register the separately owned browser adapter.
    response = await _send(client, {"type": "panel_assistant/browser_filter_report"})
    assert response["error"]["code"] == "unknown_command"


@pytest.mark.parametrize("missing", ["selection", "offer", "management"])
async def test_native_grant_requires_selected_entry_offer_and_management(
    core: Core, entry: Any, hass_read_only_access_token: str, missing: str
) -> None:
    selected_id = entry.entry_id
    if missing == "selection":
        other = MockConfigEntry(domain=DOMAIN, title="unconnected", data={})
        other.add_to_hass(core.hass)
        selected_id = other.entry_id
    async_setup_native_filter_transport(core.hass, entry_ids=frozenset({selected_id}))
    offer = [
        capability
        for capability in _OFFER
        if capability
        != {"offer": "entity_filter", "management": "management"}.get(missing)
    ]
    client = await core.clients(core.hass, hass_read_only_access_token)
    result = await _hello_result(client, offer)
    assert "entity_filter" not in result["capabilities"]
    response = await _send(client, _context(result["session"]))
    assert response["error"]["code"] == "analysis_unavailable"
    response = await _send(client, _report(result["session"], read=["light.static"]))
    assert response["success"]
    assert response["result"] == {
        "accepted": 0,
        "audit": {"status": "incomplete", "reason": "evidence_only"},
    }


async def test_selection_changes_require_new_hello_and_fence_old_connections(
    core: Core, entry: Any, hass_read_only_access_token: str
) -> None:
    first = await core.clients(core.hass, hass_read_only_access_token)
    initial = await _hello_result(first)
    selected = frozenset({entry.entry_id})
    async_setup_native_filter_transport(core.hass, entry_ids=selected)
    closed = await first.receive_json()
    assert closed["event"]["kind"] == "session_closed"
    assert closed["event"]["reason"] == "superseded"
    admitted = await _hello_result(first)
    assert admitted["session"] != initial["session"]
    assert "entity_filter" in admitted["capabilities"]
    context = await _send(first, _context(admitted["session"]))
    assert context["success"], context

    async_setup_native_filter_transport(core.hass, entry_ids=selected)
    with pytest.raises(ValueError):
        async_setup_native_filter_transport(core.hass, entry_ids=frozenset({"missing"}))
    # Idempotent or invalid selection must not interrupt the accepted session.
    response = await _send(
        first, _context(admitted["session"], render_nonce="render_2")
    )
    assert response["success"], response

    second = await core.clients(core.hass, hass_read_only_access_token)
    replacement = await _hello_result(second)
    closed = await first.receive_json()
    assert closed["event"]["kind"] == "session_closed"
    for token in (admitted["session"], replacement["session"]):
        response = await _send(first, _report(token, **_binding(context["result"])))
        assert response["error"]["code"] == "session_unknown"
    response = await _send(second, _context(replacement["session"]))
    assert response["success"], response

    async_setup_native_filter_transport(core.hass)
    closed = await second.receive_json()
    assert closed["event"]["kind"] == "session_closed"
    response = await _send(second, _report(replacement["session"]))
    assert response["error"]["code"] == "session_unknown"
    revoked = await _hello_result(second)
    assert "entity_filter" not in revoked["capabilities"]
    response = await _send(second, _context(revoked["session"]))
    assert response["error"]["code"] == "analysis_unavailable"


async def test_full_eighteen_capability_offer_and_nineteen_item_refusal(
    core: Core, entry: Any, hass_read_only_access_token: str
) -> None:
    async_setup_native_filter_transport(
        core.hass, entry_ids=frozenset({entry.entry_id})
    )
    client = await core.clients(core.hass, hass_read_only_access_token)
    result = await _hello_result(client, _NATIVE_OFFER)
    assert "entity_filter" in result["capabilities"]
    assert "voice_central" in result["capabilities"]
    response = await _send(
        client, _hello(capabilities=[*_NATIVE_OFFER, "future_capability"])
    )
    assert response["error"]["code"] == "invalid_format"
    # Setup can queue another analysis after the core fixture refreshes.
    await core.hass.async_block_till_done()
    await core.service.async_refresh()
    response = await _send(client, _context(result["session"]))
    assert response["success"], response


async def test_native_retirement_listener_can_revoke_selection_before_hello_grant(
    core: Core, entry: Any, hass_read_only_access_token: str
) -> None:
    async_setup_native_filter_transport(
        core.hass, entry_ids=frozenset({entry.entry_id})
    )
    registry = er.async_get(core.hass)
    legacy = registry.async_get_or_create(
        "image", DOMAIN, f"{DID}_camera_snapshot", config_entry=entry
    )
    retired: list[frozenset[str]] = []

    @callback
    def revoke(removed: frozenset[str]) -> None:
        retired.append(removed)
        async_setup_native_filter_transport(core.hass)

    remove_listener = async_dispatcher_connect(
        core.hass, signal_native_removed(entry.entry_id), revoke
    )
    try:
        client = await core.clients(core.hass, hass_read_only_access_token)
        result = await _hello_result(client)
    finally:
        remove_listener()
    assert retired == [frozenset({legacy.unique_id})]
    assert registry.async_get(legacy.entity_id) is None
    assert "entity_filter" not in result["capabilities"]
    session = async_get_sessions(core.hass).get(entry.entry_id)
    assert session is not None and session.token == result["session"]
    assert sorted(session.capabilities) == result["capabilities"]
    response = await _send(client, _context(result["session"]))
    assert response["error"]["code"] == "analysis_unavailable"


async def test_session_open_listener_cannot_leave_or_report_a_revoked_native_grant(
    core: Core, entry: Any, hass_read_only_access_token: str
) -> None:
    async_setup_native_filter_transport(
        core.hass, entry_ids=frozenset({entry.entry_id})
    )
    sessions = async_get_sessions(core.hass)
    opened: list[str] = []

    @callback
    def revoke() -> None:
        if (session := sessions.get(entry.entry_id)) is not None:
            opened.append(session.token)
            async_setup_native_filter_transport(core.hass)

    remove_listener = async_dispatcher_connect(
        core.hass, signal_session_changed(entry.entry_id), revoke
    )
    client = await core.clients(core.hass, hass_read_only_access_token)
    try:
        await client.send_json_auto_id(_hello(capabilities=_OFFER))
        async with asyncio.timeout(5):
            response = await client.receive_json()
            if response["type"] == "event":
                assert response["event"]["kind"] == "session_closed"
                response = await client.receive_json()
    finally:
        remove_listener()
    assert len(opened) == 1
    assert sessions.get(entry.entry_id) is None
    if response["success"]:
        assert "entity_filter" not in response["result"]["capabilities"]
    else:
        assert response["error"]["code"] == "session_unknown"
    response = await _send(client, _context(opened[0]))
    assert response["error"]["code"] == "session_unknown"
