"""Settings transitions through actual administrator and native Core sockets."""

import asyncio
from typing import Any

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.panel_assistant import entity_filter_delivery as delivery
from custom_components.panel_assistant import (
    entity_filter_handover,
    transport_sessions,
    ui_relay,
)
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.transport_sessions import (
    async_get_sessions,
    async_manage,
)
from tests.test_embed import _ui
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_handover import HandoverPeer
from tests.test_entity_filter_handover import handover_peer as handover_peer
from tests.test_entity_filter_handover_delivery import _quiet
from tests.test_entity_filter_reconciliation import _BASELINE
from tests.test_entity_filter_runtime import _edit, _offer, _replacement, _report
from tests.test_entity_filter_runtime import entry as entry
from tests.test_entity_filter_runtime import runtime_owner as runtime_owner
from tests.test_entity_filter_runtime import runtime_peer as runtime_peer
from tests.test_entity_filter_runtime import transport_entry as transport_entry
from tests.test_entity_filter_shadow_transport import peer as peer
from tests.test_management import HEALTH_LINE, STATUS_BODY
from tests.test_transport import WsClientFactory
from tests.test_transport import forced_socket_cleanup as forced_socket_cleanup


def _ui_capability(peer: HandoverPeer) -> Any:
    session = async_get_sessions(peer.hass).get(peer.entry.entry_id)
    assert session is not None
    session.capabilities |= {"ui_bundle"}  # Fixture-only native capability.
    return session


def _saved(enabled: bool, status: str = "saved") -> dict[str, Any]:
    return {
        "ok": True,
        "status": status,
        "applied": ["dashboard_entity_learning"],
        "pending": [],
        "rejected": [],
        "settings": {"dashboard_entity_learning": enabled},
    }


def _settings(
    peer: HandoverPeer, browser: Any, enabled: Any, *, deadline: int = 10000
) -> asyncio.Task[Any]:
    return asyncio.create_task(
        _ui(
            browser,
            peer.entry.entry_id,
            {
                "kind": "manage",
                "command_id": "browser-settings",
                "op": "settings",
                "args": {"dashboard_entity_learning": enabled},
                "deadline_ms": deadline,
            },
        )
    )


async def _request(peer: HandoverPeer, op: str) -> dict[str, Any]:
    async with asyncio.timeout(5):
        event = await peer.panel.manage()
    assert event["op"] == op, event
    return event


async def _off(peer: HandoverPeer, browser: Any) -> None:
    changing = _settings(peer, browser, False)
    release = await _request(peer, "entity_filter.release")
    assert release["args"] == {}
    await peer.panel.answer(release, "applied", result={"pending": False})
    settings = await _request(peer, "settings")
    await peer.panel.answer(settings, "applied", result=_saved(False))
    assert (await changing)["success"]


async def _drain_snapshot(peer: HandoverPeer) -> None:
    await peer.panel.client.send_json_auto_id({"type": "ping"})
    async with asyncio.timeout(5):
        while (message := await peer.panel.client.receive_json())["type"] != "pong":
            event = message["event"]
            assert event["op"] == "snapshot", event
            await peer.panel.reply(
                event, "applied", result={"health": HEALTH_LINE, "status": STATUS_BODY}
            )


async def test_off_waits_for_apply_then_release_before_unchanged_settings(
    runtime_peer: Any, hass_ws_client: WsClientFactory, hass_admin_user: Any
) -> None:
    peer, _owner, clock = runtime_peer
    _ui_capability(peer)
    browser = await hass_ws_client(peer.hass)
    await _edit(peer, "sensor.manual_orphan", "automatic")
    applying = await _request(peer, "entity_filter.apply")
    changing = _settings(peer, browser, " off ")
    await _quiet(peer.panel.client)
    assert not changing.done()
    await peer.panel.answer(applying, "applied", result={"pending": False})
    release = await _request(peer, "entity_filter.release")
    assert release["args"] == {}
    await _quiet(peer.panel.client)
    assert not changing.done()
    await peer.panel.answer(release, "applied", result={"pending": False})
    settings = await _request(peer, "settings")
    assert settings["args"].keys() == {"dashboard_entity_learning", "blob_token"}
    assert settings["args"]["dashboard_entity_learning"] == " off "
    assert settings["origin"]["user"] == hass_admin_user.id
    assert settings["origin"]["connection"]
    assert settings["command_id"] != "browser-settings"
    await peer.panel.answer(settings, "applied", result=_saved(False))
    reply = await changing
    assert reply["result"]["outcome"] == "applied"
    await _report(peer, authority="panel", hash="", count=0, pending=None)
    peer.hass.states.async_set("sensor.manual_orphan", "off")
    await _edit(peer, "sensor.manual_orphan", "pinned")
    await peer.hass.async_block_till_done()
    clock.advance(1200)
    await peer.hass.async_block_till_done()
    assert clock.pending == []
    await _quiet(peer.panel.client)


async def test_only_confirmed_on_resumes_fresh_handover_including_native_noop(
    runtime_peer: Any, hass_ws_client: WsClientFactory
) -> None:
    peer, _owner, clock = runtime_peer
    _ui_capability(peer)
    browser = await hass_ws_client(peer.hass)
    await _off(peer, browser)
    await _report(
        peer,
        authority="panel",
        hash=filter_hash(peer.subscribed),
        count=2,
        pending=None,
    )
    partial = _saved(True, "saved-apply-pending")
    partial["settings"]["dashboard_entity_learning"] = False
    numeric = _saved(True)
    numeric["settings"]["dashboard_entity_learning"] = 1
    malformed_list = _saved(True)
    malformed_list["status"] = ["saved"]
    malformed_dict = _saved(True)
    malformed_dict["status"] = {"saved": True}
    failed_partial = _saved(True, "saved-partial")
    failed_partial["ok"] = False
    for outcome, result in [
        ("refused", _saved(True)),
        ("applied", {"ok": True, "status": "saved"}),
        ("applied", partial),
        ("applied", numeric),
        ("applied", malformed_list),
        ("applied", malformed_dict),
        ("failed", failed_partial),
    ]:
        changing = _settings(peer, browser, True)
        settings = await _request(peer, "settings")
        await peer.panel.answer(
            settings,
            outcome,
            result=result,
            **({"code": "invalid_value"} if outcome in {"refused", "failed"} else {}),
            **({"status": 500} if outcome == "failed" else {}),
        )
        reply = await changing
        assert reply["success"]
        assert reply["result"]["result"] == result
        if outcome == "failed":
            assert reply["result"]["status"] == 500
        await peer.hass.async_block_till_done()
        clock.advance(1200)
        await peer.hass.async_block_till_done()
        assert clock.pending == []
        await _quiet(peer.panel.client)
    changing = _settings(peer, browser, True)
    settings = await _request(peer, "settings")
    await peer.panel.answer(settings, "applied", result=_saved(True, "no-op"))
    assert (await changing)["success"]
    await _offer(peer, _BASELINE)
    assert {event["op"] for event in peer.requests} >= {
        "config.values",
        "dashboard.entities.evidence",
    }


@pytest.mark.parametrize("runtime_owner", [False], indirect=True)
async def test_default_runtime_relays_settings_without_filter_release(
    handover_peer: HandoverPeer, runtime_owner: Any, hass_ws_client: WsClientFactory
) -> None:
    peer = handover_peer
    _ui_capability(peer)
    await _drain_snapshot(peer)
    browser = await hass_ws_client(peer.hass)
    changing = _settings(peer, browser, False)
    settings = await _request(peer, "settings")
    assert settings["args"]["dashboard_entity_learning"] is False
    await peer.panel.answer(settings, "applied", result=_saved(False))
    assert (await changing)["result"]["outcome"] == "applied"
    await _quiet(peer.panel.client)


async def test_admin_revocation_during_release_prevents_settings_enqueue(
    runtime_peer: Any, hass_ws_client: WsClientFactory, hass_admin_user: Any
) -> None:
    peer, _owner, _clock = runtime_peer
    _ui_capability(peer)
    browser = await hass_ws_client(peer.hass)
    changing = _settings(peer, browser, False)
    release = await _request(peer, "entity_filter.release")
    hass_admin_user.is_active = False
    try:
        await peer.panel.answer(release, "applied", result={"pending": False})
        reply = await changing
        assert not reply["success"] or reply["result"]["outcome"] == "refused"
        await _quiet(peer.panel.client)
    finally:
        hass_admin_user.is_active = True


async def test_browser_close_during_release_prevents_settings_enqueue(
    runtime_peer: Any, hass_ws_client: WsClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    peer, _owner, _clock = runtime_peer
    _ui_capability(peer)
    browser = await hass_ws_client(peer.hass)
    monkeypatch.setattr(delivery, "COMMAND_TIMEOUT", 0.05)
    changing = _settings(peer, browser, False)
    release = await _request(peer, "entity_filter.release")
    reply = await changing
    assert reply["result"]["outcome"] == "refused"
    refused = await _settings(peer, browser, True)
    assert refused["result"]["outcome"] == "refused"
    await _quiet(peer.panel.client)
    await peer.panel.answer(release, "applied", result={"pending": False})
    await peer.hass.async_block_till_done()
    # Settling release cannot silently send the abandoned OFF settings.
    await _quiet(peer.panel.client)
    await _edit(peer, "sensor.manual_orphan", "automatic")
    changing = _settings(peer, browser, True)
    settings = await _request(peer, "settings")
    await peer.panel.answer(
        settings, "applied", result=_saved(True, "saved-apply-pending")
    )
    assert (await changing)["result"]["outcome"] == "applied"
    await _report(
        peer,
        authority="panel",
        hash=filter_hash(peer.subscribed),
        count=2,
        pending=None,
    )
    await _offer(peer, ("light.first", "light.second"))
    monkeypatch.setattr(delivery, "COMMAND_TIMEOUT", 10)
    # The panel leaves the last read unanswered; its wait ends well before 20 s.
    monkeypatch.setattr(entity_filter_handover, "COLLECTION_TIMEOUT", 0.5)
    changing = _settings(peer, browser, False)
    release = await _request(peer, "entity_filter.release")
    await browser.close()
    await asyncio.gather(changing, return_exceptions=True)
    await peer.panel.answer(release, "applied", result={"pending": False})
    await peer.hass.async_block_till_done()
    # Updates resume by reading the panel; the abandoned OFF is never sent.
    await peer.panel.client.send_json_auto_id({"type": "ping"})
    sent = []
    async with asyncio.timeout(5):
        while (message := await peer.panel.client.receive_json())["type"] != "pong":
            sent.append(message["event"]["op"])
    assert sent == ["config.values"]


async def test_session_replacement_during_release_cannot_relay_old_settings(
    runtime_peer: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    peer, _owner, _clock = runtime_peer
    _ui_capability(peer)
    browser = await hass_ws_client(peer.hass)
    changing = _settings(peer, browser, False)
    await _request(peer, "entity_filter.release")
    panel = await _replacement(peer, hass_ws_client, hass_read_only_access_token)
    _ui_capability(peer)
    reply = await changing
    assert not reply["success"] or reply["result"]["outcome"] == "refused"
    await _drain_snapshot(peer)
    await _quiet(panel.client)


async def test_browser_cancellation_keeps_owned_settings_busy_until_native_settles(
    runtime_peer: Any, hass_ws_client: WsClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    peer, owner, _clock = runtime_peer
    session = _ui_capability(peer)
    browser = await hass_ws_client(peer.hass)
    changing = _settings(peer, browser, True)
    settings = await _request(peer, "settings")
    await browser.close()
    await asyncio.gather(changing, return_exceptions=True)
    assert settings["command_id"] in session.pending
    assert settings["command_id"] not in session.late
    other = await hass_ws_client(peer.hass)
    refused = await _settings(peer, other, False)
    assert refused["result"]["outcome"] == "refused"
    await _quiet(peer.panel.client)
    await peer.panel.answer(settings, "applied", result=_saved(True))
    await peer.hass.async_block_till_done()
    assert settings["command_id"] not in session.pending
    await _quiet(peer.panel.client)
    connection_class = type(session.connection)
    original_send = connection_class.send_message
    failed_ids = []

    def fail_settings(connection: Any, message: Any) -> None:
        event = message.get("event", {}) if isinstance(message, dict) else {}
        if connection is session.connection and event.get("op") == "settings":
            command_id = event["command_id"]
            assert command_id in session.pending
            failed_ids.append(command_id)
            raise HomeAssistantError("fixture settings send failure after registration")
        original_send.__get__(connection, connection_class)(message)

    with monkeypatch.context() as send_failure:
        send_failure.setattr(connection_class, "send_message", fail_settings)
        failed = await _settings(peer, other, True)
        assert not failed["success"]
        assert len(failed_ids) == 1
        assert failed_ids[0] in session.pending
        refused = await _settings(peer, other, True)
        assert refused["result"]["outcome"] == "refused"
        assert refused["result"]["result"]["reason"] == "uncertain_settings"
        await _quiet(peer.panel.client)
    await owner.async_detach(peer.entry.entry_id)
    assert not session.pending
    assert not session.late


async def test_timeout_retains_settings_until_late_result_and_detach_joins_release(
    runtime_peer: Any,
    hass_ws_client: WsClientFactory,
    monkeypatch: pytest.MonkeyPatch,
    hass_read_only_access_token: str,
) -> None:
    peer, owner, _clock = runtime_peer
    session = _ui_capability(peer)
    browser = await hass_ws_client(peer.hass)
    await _off(peer, browser)
    await _edit(peer, "sensor.manual_orphan", "automatic")
    monkeypatch.setattr(ui_relay, "ANSWER_GRACE_SECONDS", 0)
    monkeypatch.setattr(ui_relay, "APPROVAL_SECONDS", 0)
    changing = _settings(peer, browser, True, deadline=1)
    settings = await _request(peer, "settings")
    assert not (await changing)["success"]
    assert settings["command_id"] in session.late
    refused = await _settings(peer, browser, False)
    assert refused["result"]["outcome"] == "refused"
    await _quiet(peer.panel.client)
    await peer.panel.answer(settings, "applied", result=_saved(True))
    await _report(
        peer,
        authority="panel",
        hash=filter_hash(peer.subscribed),
        count=2,
        pending=None,
    )
    await _offer(peer, ("light.first", "light.second"))
    assert settings["command_id"] not in session.late
    monkeypatch.setattr(transport_sessions, "MAX_LATE_COMMANDS", 1)
    expiring = _settings(peer, browser, True, deadline=1)
    evicted = await _request(peer, "settings")
    assert not (await expiring)["success"]
    assert evicted["command_id"] in session.late
    snapshot = asyncio.create_task(async_manage(peer.hass, session, "snapshot"))
    reading = await _request(peer, "snapshot")
    snapshot.cancel()
    with pytest.raises(asyncio.CancelledError):
        await snapshot
    await peer.hass.async_block_till_done()
    assert evicted["command_id"] not in session.late
    refused = await _settings(peer, browser, True)
    assert refused["result"]["outcome"] == "refused"
    assert refused["result"]["result"]["reason"] == "uncertain_settings"
    await peer.panel.answer(reading, "applied", result={})
    await _quiet(peer.panel.client)
    await _replacement(peer, hass_ws_client, hass_read_only_access_token)
    session = _ui_capability(peer)
    assert session.filter_status is None
    await _drain_snapshot(peer)
    monkeypatch.setattr(ui_relay, "ANSWER_GRACE_SECONDS", 5)
    accepted = _settings(peer, browser, True)
    settings = await _request(peer, "settings")
    await peer.panel.answer(settings, "applied", result=_saved(True))
    assert (await accepted)["result"]["outcome"] == "applied"
    successor = _settings(peer, browser, False)
    # The replacement has no report yet, but the panel already accepted a set.
    home = await _request(peer, "config.values")
    await peer.answer(home, peer.result(home))
    first_set = await _request(peer, "dashboard.entities.evidence")
    assert first_set["args"] == {"first_set": True}
    assert not successor.done()
    await peer.answer(
        first_set, {"available": False, "reason": "first_set_unavailable"}
    )
    event = await _request(peer, "entity_filter.release")
    assert event["args"] == {}
    assert event["command_id"] in session.pending
    await owner.async_detach(peer.entry.entry_id)
    await peer.hass.async_block_till_done()
    reply = await successor
    assert reply["success"]
    assert reply["result"]["outcome"] == "refused"
    assert reply["result"]["result"]["reason"] == "entry_unavailable"
    assert not session.pending
    assert not session.late


async def test_on_after_release_waits_for_fresh_panel_report_before_native_inventory(
    runtime_peer: Any, hass_ws_client: WsClientFactory
) -> None:
    peer, _owner, clock = runtime_peer
    _ui_capability(peer)
    browser = await hass_ws_client(peer.hass)
    await _off(peer, browser)
    peer.hass.states.async_set("sensor.fresh_pin", "off")
    await _edit(peer, "sensor.fresh_pin", "pinned")
    changing = _settings(peer, browser, True)
    settings = await _request(peer, "settings")
    await peer.panel.answer(settings, "applied", result=_saved(True))
    assert (await changing)["result"]["outcome"] == "applied"
    await peer.hass.async_block_till_done()
    clock.advance(1200)
    await peer.hass.async_block_till_done()
    assert peer.requests == []
    assert clock.pending == []
    await _quiet(peer.panel.client)
    await _report(
        peer,
        authority="panel",
        hash=filter_hash(peer.subscribed),
        count=2,
        pending=None,
    )
    settling = asyncio.create_task(peer.hass.async_block_till_done())
    peer.native.calls.append(settling)
    await peer.finish(settling)
    assert len(clock.pending) == 1
    clock.advance(20)
    await _offer(
        peer,
        ("light.first", "light.second", "sensor.fresh_pin", "sensor.manual_orphan"),
    )
    assert {event["op"] for event in peer.requests} >= {
        "config.values",
        "dashboard.entity_filter",
        "dashboard.entities",
        "dashboard.entities.evidence",
    }
