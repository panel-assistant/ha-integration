"""Refresh failures log at info only when nothing answered.

Mounted Core, a panel socket and the HTTP client, end to end.
"""

import asyncio
import logging

import pytest
from homeassistant.helpers import update_coordinator

from custom_components.panel_assistant.transport_sessions import async_get_sessions

from .test_address_repair_follows_session import HEALTH_LINE, _connected
from .test_availability import MOVED, _connect, _load
from .test_management import MANAGED, STATUS_BODY
from .test_management import _connect as connect_managed
from .test_transport import DID, OTHER_DID

PRIMARY = "http://panel.local:8888/api/v1/health"
RECOVERY = f"http://{MOVED}:8888/api/v1/health"


def _reply(answer):
    if answer == "silence":
        return {"exc": TimeoutError()}
    if answer == "wrong-did":
        return {"text": HEALTH_LINE.replace(DID, OTHER_DID)}
    return {"status": answer, "text": "endpoint answered"}


def _assert_refresh_level(coordinator, caplog, level):
    assert coordinator.last_update_success is False
    failures = [
        record
        for record in caplog.records
        if record.name == coordinator.logger.name
        and (
            "Error fetching" in record.getMessage()
            or "is unavailable" in record.getMessage()
        )
    ]
    assert [record.levelname for record in failures] == [logging.getLevelName(level)]


@pytest.mark.parametrize("answer", ["silence", 403, 500, "wrong-did"])
async def test_session_timeout_then_stored_http_probe(
    hass,
    hass_ws_client,
    hass_read_only_user,
    hass_read_only_access_token,
    aioclient_mock,
    caplog,
    monkeypatch,
    answer,
):
    entry, panel = await _connected(
        hass, hass_ws_client, hass_read_only_user.id, hass_read_only_access_token
    )
    coordinator = entry.runtime_data.coordinator
    assert coordinator.last_update_success
    monkeypatch.setattr(
        "custom_components.panel_assistant.transport_sessions.MANAGE_TIMEOUT", 0.05
    )
    aioclient_mock.clear_requests()
    aioclient_mock.get(PRIMARY, **_reply(answer))
    aioclient_mock.get(RECOVERY, **_reply("silence"))
    caplog.set_level(logging.INFO)
    caplog.clear()

    refresh = asyncio.create_task(coordinator.async_refresh())
    assert (await panel.manage())["op"] == "snapshot"
    await refresh

    attempted = {str(call[1]) for call in aioclient_mock.mock_calls}
    assert {PRIMARY, RECOVERY} <= attempted
    expected = (
        logging.INFO
        if answer == "silence"
        and hasattr(update_coordinator, "UpdateFailedUnreachable")
        else logging.ERROR
    )
    _assert_refresh_level(coordinator, caplog, expected)


@pytest.mark.parametrize("answer", ["silence", 403, "wrong-did"])
async def test_primary_http_timeout_then_recovery_http_probe(
    hass,
    hass_ws_client,
    hass_read_only_user,
    hass_read_only_access_token,
    aioclient_mock,
    caplog,
    answer,
):
    entry = await _load(hass, hass_read_only_user.id)
    await _connect(hass, hass_ws_client, hass_read_only_access_token, entry)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data.coordinator
    assert coordinator.last_update_success
    aioclient_mock.clear_requests()
    aioclient_mock.get(PRIMARY, **_reply("silence"))
    aioclient_mock.get(RECOVERY, **_reply(answer))
    caplog.set_level(logging.INFO)
    caplog.clear()

    await coordinator.async_refresh()

    attempted = {str(call[1]) for call in aioclient_mock.mock_calls}
    assert {PRIMARY, RECOVERY} <= attempted
    expected = (
        logging.INFO
        if answer == "silence"
        and hasattr(update_coordinator, "UpdateFailedUnreachable")
        else logging.ERROR
    )
    _assert_refresh_level(coordinator, caplog, expected)


async def test_malformed_session_reply_then_disconnect_while_http_probes(
    hass,
    hass_ws_client,
    hass_read_only_user,
    hass_read_only_access_token,
    aioclient_mock,
    caplog,
):
    entry, panel = await _connected(
        hass, hass_ws_client, hass_read_only_user.id, hass_read_only_access_token
    )
    coordinator = entry.runtime_data.coordinator
    assert coordinator.last_update_success
    probing = asyncio.Event()
    release = asyncio.Event()

    async def primary_timeout(*_args, **_kwargs):
        probing.set()
        await release.wait()
        raise TimeoutError

    aioclient_mock.clear_requests()
    aioclient_mock.get(PRIMARY, side_effect=primary_timeout)
    aioclient_mock.get(RECOVERY, **_reply("silence"))
    caplog.set_level(logging.INFO)
    caplog.clear()

    refresh = asyncio.create_task(coordinator.async_refresh())
    try:
        request = await panel.manage()
        assert request["op"] == "snapshot"
        await panel.answer(request, "applied", result=[1, 2])
        await asyncio.wait_for(probing.wait(), timeout=5)
        await panel.client.close()
        await hass.async_block_till_done(wait_background_tasks=False)
        assert async_get_sessions(hass).get(entry.entry_id) is None
    finally:
        release.set()
        await refresh

    _assert_refresh_level(coordinator, caplog, logging.ERROR)


@pytest.mark.parametrize("answer", [None, "pending_approval"])
async def test_disconnect_during_snapshot_with_optional_interim_answer(
    hass,
    hass_ws_client,
    hass_read_only_user,
    hass_read_only_access_token,
    aioclient_mock,
    caplog,
    answer,
):
    entry, panel = await _connected(
        hass, hass_ws_client, hass_read_only_user.id, hass_read_only_access_token
    )
    coordinator = entry.runtime_data.coordinator
    assert coordinator.last_update_success
    aioclient_mock.clear_requests()
    aioclient_mock.get(PRIMARY, **_reply("silence"))
    aioclient_mock.get(RECOVERY, **_reply("silence"))
    caplog.set_level(logging.INFO)
    caplog.clear()

    refresh = asyncio.create_task(coordinator.async_refresh())
    request = await panel.manage()
    assert request["op"] == "snapshot"
    if answer:
        reply = await panel.answer(request, answer)
        assert reply["success"]
    await panel.client.close()
    await refresh

    expected = (
        logging.INFO
        if answer is None and hasattr(update_coordinator, "UpdateFailedUnreachable")
        else logging.ERROR
    )
    _assert_refresh_level(coordinator, caplog, expected)


async def test_accepted_snapshot_then_replacement_silent(
    hass,
    hass_ws_client,
    hass_read_only_user,
    hass_read_only_access_token,
    aioclient_mock,
    caplog,
    monkeypatch,
):
    from custom_components.panel_assistant import coordinator as coordinator_module

    entry, old = await _connected(
        hass, hass_ws_client, hass_read_only_user.id, hass_read_only_access_token
    )
    coordinator = entry.runtime_data.coordinator
    assert coordinator.last_update_success
    aioclient_mock.clear_requests()
    aioclient_mock.get(PRIMARY, **_reply("silence"))
    aioclient_mock.get(RECOVERY, **_reply("silence"))
    caplog.set_level(logging.INFO)
    caplog.clear()
    monkeypatch.setattr(
        "custom_components.panel_assistant.transport_sessions.MANAGE_TIMEOUT", 0.15
    )
    observed = asyncio.Event()
    release = asyncio.Event()
    reconcile = coordinator_module.async_reconcile_webview_issue

    async def hold_reconciliation(*args, **kwargs):
        observed.set()
        await release.wait()
        await reconcile(*args, **kwargs)

    monkeypatch.setattr(
        coordinator_module, "async_reconcile_webview_issue", hold_reconciliation
    )
    refresh = asyncio.create_task(coordinator.async_refresh())
    try:
        request = await asyncio.wait_for(old.manage(), timeout=2)
        assert request["op"] == "snapshot"
        reply = await old.answer(
            request, "applied", result={"health": HEALTH_LINE, "status": STATUS_BODY}
        )
        assert reply["success"]
        await asyncio.wait_for(observed.wait(), timeout=2)
        new = await connect_managed(
            hass, hass_ws_client, hass_read_only_access_token, MANAGED
        )
        release.set()
        assert (await asyncio.wait_for(new.manage(), timeout=2))["op"] == "snapshot"
    finally:
        release.set()
        await refresh

    _assert_refresh_level(coordinator, caplog, logging.ERROR)


@pytest.mark.parametrize("late_reply", ["applied", "pending_approval", None])
async def test_late_snapshot_reply_then_replacement_silent(
    hass,
    hass_ws_client,
    hass_read_only_user,
    hass_read_only_access_token,
    aioclient_mock,
    caplog,
    monkeypatch,
    late_reply,
):
    entry, original_panel = await _connected(
        hass, hass_ws_client, hass_read_only_user.id, hass_read_only_access_token
    )
    coordinator = entry.runtime_data.coordinator
    original_session = async_get_sessions(hass).get(entry.entry_id)
    assert coordinator.last_update_success
    first_probe = asyncio.Event()
    release_probe = asyncio.Event()

    async def timeout_after_reply(*_args, **_kwargs):
        first_probe.set()
        await release_probe.wait()
        raise TimeoutError

    aioclient_mock.clear_requests()
    aioclient_mock.get(PRIMARY, side_effect=timeout_after_reply)
    aioclient_mock.get(RECOVERY, exc=TimeoutError())
    monkeypatch.setattr(
        "custom_components.panel_assistant.transport_sessions.MANAGE_TIMEOUT", 0.15
    )
    caplog.set_level(logging.INFO)
    caplog.clear()
    refresh = asyncio.create_task(coordinator.async_refresh())
    try:
        request = await asyncio.wait_for(original_panel.manage(), timeout=2)
        assert request["op"] == "snapshot"
        await asyncio.wait_for(first_probe.wait(), timeout=2)
        assert request["command_id"] in original_session.late
        if late_reply:
            fields = (
                {"result": {"health": HEALTH_LINE, "status": STATUS_BODY}}
                if late_reply == "applied"
                else {}
            )
            reply = await original_panel.answer(request, late_reply, **fields)
            assert reply["success"]
            assert original_session.recent_outcomes[-1]["late"] is True
            assert original_session.recent_outcomes[-1]["outcome"] == late_reply
        new = await connect_managed(
            hass, hass_ws_client, hass_read_only_access_token, MANAGED
        )
        release_probe.set()
        assert (await asyncio.wait_for(new.manage(), timeout=2))["op"] == "snapshot"
    finally:
        release_probe.set()
        await refresh

    expected_level = (
        logging.ERROR
        if late_reply or not hasattr(update_coordinator, "UpdateFailedUnreachable")
        else logging.INFO
    )
    _assert_refresh_level(coordinator, caplog, expected_level)
