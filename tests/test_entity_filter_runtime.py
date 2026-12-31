"""Entry runtime callers through actual Core sessions, Stores and lifecycle.

The remote native endpoint and dormant capability grant are fixture-only.
Publication uses a controlled clock while Core transport timing stays real.
"""

import asyncio
from collections.abc import AsyncGenerator
from typing import Any

import pytest
from aiohttp import WSMsgType
from homeassistant.components import frontend
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import label_registry as lr
from homeassistant.helpers.storage import Store
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import entity_filter_delivery as delivery
from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_publication as publication
from custom_components.panel_assistant.entity_filter_runtime import (
    EntityFilterRuntime,
    async_setup_filter_runtime,
)
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.runtime import async_get_filter_runtime
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests import test_transport
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_handover import HandoverPeer
from tests.test_entity_filter_handover import handover_peer as handover_peer
from tests.test_entity_filter_handover_delivery import _quiet
from tests.test_entity_filter_publication import PublicationClock
from tests.test_entity_filter_reconciliation import _BASELINE
from tests.test_entity_filter_shadow_transport import peer as peer
from tests.test_management import MANAGED, _connect
from tests.test_transport import WsClientFactory
from tests.test_transport import forced_socket_cleanup as forced_socket_cleanup

transport_entry = test_transport.entry


@pytest.fixture
async def runtime_owner(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> AsyncGenerator[tuple[EntityFilterRuntime | None, PublicationClock]]:
    clock = PublicationClock(hass.loop)
    monkeypatch.setattr(publication, "monotonic", clock.time)
    monkeypatch.setattr(delivery, "monotonic", clock.time)
    monkeypatch.setattr(hass.loop, "call_later", clock.call_later)
    owner = (
        async_setup_filter_runtime(hass, enabled=True)
        if getattr(request, "param", True)
        else None
    )
    try:
        yield owner, clock
    finally:
        if (current := async_get_filter_runtime(hass)) is not None:
            await current.async_stop()
        elif owner is not None:
            await owner.async_stop()


@pytest.fixture
async def entry(
    runtime_owner: Any, forced_socket_cleanup: None, transport_entry: Any
) -> Any:
    """Install the owner before actual integration and entry setup."""
    return transport_entry


async def _report(peer: HandoverPeer, **changes: Any) -> None:
    await peer.report_applied(**changes)


async def _offer(peer: HandoverPeer, wanted: tuple[str, ...]) -> None:
    async with asyncio.timeout(8):
        while True:
            event = await peer.panel.manage()
            if event["op"] == "entity_filter.apply":
                assert event["args"] == {
                    "hash": filter_hash(wanted),
                    "entity_ids": list(wanted),
                }
                response = await peer.panel.answer(
                    event, "applied", result={"pending": False}
                )
                assert response["success"], response
                await peer.hass.async_block_till_done()
                return
            peer.requests.append(event)
            await peer.answer(event, peer.result(event))


async def _prepare_first(peer: HandoverPeer, clock: PublicationClock) -> None:
    settling = asyncio.create_task(peer.hass.async_block_till_done())
    peer.native.calls.append(settling)
    await peer.finish(settling)
    stored = await Store(peer.hass, 1, documents.storage_key("lovelace")).async_load()
    assert stored["pins"] == ["sensor.manual_orphan"]
    assert stored["seeded"]
    assert {request["op"] for request in peer.requests} >= {
        "dashboard.entities.evidence",
        "dashboard.entities",
    }
    assert len(clock.pending) == 1
    assert clock.pending[0].due == clock.time() + 20


@pytest.fixture
async def runtime_peer(
    handover_peer: HandoverPeer, runtime_owner: Any, hass_read_only_user: Any
) -> tuple[HandoverPeer, EntityFilterRuntime, PublicationClock]:
    peer = handover_peer
    owner, clock = runtime_owner
    hass_read_only_user.mock_policy({"entities": True})
    await _prepare_first(peer, clock)
    clock.advance(20)
    await _offer(peer, _BASELINE)
    await _report(
        peer,
        authority="server",
        hash=filter_hash(_BASELINE),
        count=len(_BASELINE),
    )
    await peer.hass.async_block_till_done()
    peer.requests.clear()
    return peer, owner, clock


async def _edit(peer: HandoverPeer, entity_id: str, mode: str) -> None:
    current = await peer.service.async_get_document("lovelace")

    async def authorized() -> bool:
        return True

    await peer.service.manual.async_set_manual_mode(
        "lovelace",
        entity_id,
        mode,
        incarnation=current["incarnation"],
        edit_revision=current["edit_revision"],
        actor_id=peer.entry.data["transport_user_id"],
        authorize=authorized,
    )


async def _replacement(
    peer: HandoverPeer,
    hass_ws_client: WsClientFactory,
    token: str,
) -> Any:
    panel = await _connect(peer.hass, hass_ws_client, token, MANAGED)
    session = async_get_sessions(peer.hass).get(peer.entry.entry_id)
    assert session is not None
    session.capabilities |= {"entity_filter"}  # Fixture-only dormant grant.
    peer.panel = panel
    return panel


async def test_entry_setup_seeds_confirmed_store_before_first_apply(
    handover_peer: HandoverPeer, runtime_owner: Any
) -> None:
    peer = handover_peer
    _owner, clock = runtime_owner
    await _prepare_first(peer, clock)
    await _quiet(peer.panel.client)
    clock.advance(20)
    await _offer(peer, _BASELINE)


async def test_confirmed_manual_write_reconciles_without_native_reimport(
    runtime_peer: Any,
) -> None:
    peer, _owner, clock = runtime_peer
    await _edit(peer, "sensor.manual_orphan", "automatic")
    await _offer(peer, ("light.first", "light.second"))
    await _report(peer, hash=filter_hash(("light.first", "light.second")), count=2)
    await peer.hass.async_block_till_done()
    assert clock.pending == []
    assert peer.requests == []
    await _quiet(peer.panel.client)


@pytest.mark.parametrize("housekeeping", ["none", "add_label", "rename_entity"])
async def test_pin_reaches_panel_after_unrelated_registry_change(
    runtime_peer: Any, hass_ws_client: WsClientFactory, housekeeping: str
) -> None:
    """A stored pin is offered although Home Assistant was tidied beforehand.

    The dashboard names no area, label or device, and the idle panel reports
    nothing new, so only the registry change itself can renew the analysis.
    """
    peer, _owner, clock = runtime_peer
    hass = peer.hass
    hass.states.async_set("light.pinned", "off")
    unrelated = er.async_get(hass).async_get_or_create("sensor", "fixture", "spare")
    await asyncio.sleep(documents.DEBOUNCE_SECONDS * 1.5)
    await hass.async_block_till_done()

    if housekeeping == "add_label":
        lr.async_get(hass).async_create("Conservatory")
    elif housekeeping == "rename_entity":
        er.async_get(hass).async_update_entity(unrelated.entity_id, name="Spare")
    # Allow any refresh that the change scheduled to run and publish.
    await asyncio.sleep(documents.DEBOUNCE_SECONDS * 1.5)
    await hass.async_block_till_done()

    admin = await hass_ws_client(hass)
    prefix = "panel_assistant/entity_filter/document/"
    await admin.send_json_auto_id({"type": prefix + "get", "dashboard": "lovelace"})
    shown = (await admin.receive_json())["result"]["document"]
    assert shown["analysis_available"]
    await admin.send_json_auto_id(
        {
            "type": prefix + "set_mode",
            "dashboard": "lovelace",
            "entity_id": "light.pinned",
            "mode": "pinned",
            "incarnation": shown["incarnation"],
            "edit_revision": shown["edit_revision"],
        }
    )
    saved = await admin.receive_json()
    assert saved["success"] and saved["result"]["stored"], saved
    await hass.async_block_till_done()

    clock.advance(publication.ADDITIONS_DEBOUNCE)
    try:
        await _offer(peer, tuple(sorted((*_BASELINE, "light.pinned"))))
    except TimeoutError:
        pytest.fail("the pin was stored but the panel was never sent it")


@pytest.mark.parametrize("target", ["/saved-page/0", "/home"])
async def test_pin_reaches_panel_whose_dashboard_links_to_home_page(
    runtime_peer: Any, hass_ws_client: WsClientFactory, target: str
) -> None:
    """A button to Home Assistant's own Home page must not stop later choices.

    The button to another saved dashboard is the control: it joins the panel's
    dashboards in the same way, and the pin made afterwards reaches the panel.
    """
    peer, _owner, clock = runtime_peer
    hass = peer.hass
    hass.states.async_set("light.pinned", "off")
    admin = await hass_ws_client(hass)

    async def call(command: str, **fields: Any) -> Any:
        await admin.send_json_auto_id({"type": command, **fields})
        reply = await admin.receive_json()
        assert reply["success"], reply
        return reply["result"]

    # Home Assistant's frontend registers this page at every start.
    if not frontend.async_panel_exists(hass, "home"):
        frontend.async_register_built_in_panel(hass, "home")
    await call(
        "lovelace/dashboards/create",
        url_path="saved-page",
        title="Saved page",
        mode="storage",
        show_in_sidebar=False,
        require_admin=False,
    )
    await call("lovelace/config/save", url_path="saved-page", config={"views": []})
    dashboard = await call("lovelace/config", url_path=None)
    dashboard["views"][0]["cards"].append(
        {
            "type": "button",
            "tap_action": {"action": "navigate", "navigation_path": target},
        }
    )
    await call("lovelace/config/save", url_path=None, config=dashboard)
    await asyncio.sleep(documents.DEBOUNCE_SECONDS * 1.5)
    await hass.async_block_till_done()
    linked = target.split("/")[1]
    assert set(peer.service.diagnostics()["scopes"][peer.entry.entry_id]) == {
        "lovelace",
        linked,
    }

    prefix = "panel_assistant/entity_filter/document/"
    shown = (await call(prefix + "get", dashboard="lovelace"))["document"]
    assert shown["analysis_available"]
    saved = await call(
        prefix + "set_mode",
        dashboard="lovelace",
        entity_id="light.pinned",
        mode="pinned",
        incarnation=shown["incarnation"],
        edit_revision=shown["edit_revision"],
    )
    assert saved["stored"], saved
    await hass.async_block_till_done()

    clock.advance(publication.ADDITIONS_DEBOUNCE)
    try:
        await _offer(peer, tuple(sorted((*_BASELINE, "light.pinned"))))
    except TimeoutError:
        pytest.fail("the pin was stored but the panel was never sent it")


@pytest.mark.parametrize("matching", ["applied", "pending"])
async def test_validated_report_matching_desired_suppresses_new_offer(
    runtime_peer: Any, matching: str
) -> None:
    peer, _owner, clock = runtime_peer
    fields = (
        {"hash": filter_hash(_BASELINE), "pending": None}
        if matching == "applied"
        else {"hash": "a" * 16, "pending": filter_hash(_BASELINE)}
    )
    await _report(peer, **fields)
    await peer.hass.async_block_till_done()
    assert clock.pending == []
    await _quiet(peer.panel.client)


async def test_accepted_session_replacement_uses_current_report_and_new_delivery(
    runtime_peer: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    peer, _owner, clock = runtime_peer
    panel = await _replacement(peer, hass_ws_client, hass_read_only_access_token)
    try:
        await _report(peer, hash="", count=0)
        await _offer(peer, _BASELINE)
        assert clock.pending == []
        await _quiet(panel.client)
    finally:
        await panel.client.close()


@pytest.mark.parametrize("ending", ["unload", "stop"])
async def test_entry_unload_and_ha_stop_join_awaited_native_preparation(
    handover_peer: HandoverPeer, runtime_owner: Any, ending: str
) -> None:
    peer = handover_peer
    _owner, clock = runtime_owner
    request = await peer.next()
    assert request["op"] == "config.values"
    if ending == "unload":
        assert await peer.hass.config_entries.async_unload(peer.entry.entry_id)
    else:
        peer.hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await peer.hass.async_block_till_done()
    assert async_get_sessions(peer.hass).get(peer.entry.entry_id) is None
    assert clock.pending == []
    if ending == "unload":
        message = await peer.panel.client.receive_json()
        assert message["event"]["kind"] == "session_closed", message
        await _quiet(peer.panel.client)
    else:
        message = await peer.panel.client.receive()
        assert message.type is WSMsgType.CLOSE, message
    document = await peer.service.async_get_document("lovelace")
    assert document["seeded"] == []


async def test_stale_cleanup_cannot_detach_later_attachment(
    runtime_peer: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    peer, owner, _clock = runtime_peer
    stale_cleanup = owner.attach(peer.entry)
    await owner.async_detach(peer.entry.entry_id)
    owner.attach(peer.entry)
    stale_cleanup()
    panel = await _replacement(peer, hass_ws_client, hass_read_only_access_token)
    try:
        await _report(peer, hash="", count=0)
        await _offer(peer, _BASELINE)
        await _quiet(panel.client)
    finally:
        await panel.client.close()


@pytest.mark.parametrize("operation", ["reload", "remove"])
async def test_budget_survives_entry_reload_and_is_forgotten_on_removal(
    runtime_peer: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    operation: str,
) -> None:
    peer, _owner, clock = runtime_peer
    first_offer = clock.time()
    peer.hass.states.async_set("sensor.added_a", "off")
    await _edit(peer, "sensor.added_a", "pinned")
    await peer.hass.async_block_till_done()
    clock.advance(20)
    wanted = tuple(sorted((*_BASELINE, "sensor.added_a")))
    await _offer(peer, wanted)
    await _report(peer, hash=filter_hash(wanted), count=len(wanted))
    await peer.hass.async_block_till_done()
    if operation == "reload":
        assert await peer.hass.config_entries.async_unload(peer.entry.entry_id)
    else:
        previous = peer.entry
        assert await peer.hass.config_entries.async_remove(previous.entry_id)
        replacement = MockConfigEntry(
            domain=previous.domain,
            title=previous.title,
            entry_id=previous.entry_id,
            unique_id=previous.unique_id,
            data=dict(previous.data),
        )
        replacement.add_to_hass(peer.hass)
        peer.entry = replacement
    assert await peer.hass.config_entries.async_setup(peer.entry.entry_id)
    if operation == "remove":
        await peer.service.async_set_panel_scope(
            peer.entry.entry_id, "/lovelace", peer.entry.data["transport_user_id"]
        )
        await peer.service.async_refresh()
    peer.hass.states.async_set("sensor.added_b", "off")
    await _edit(peer, "sensor.added_b", "pinned")
    panel = await _replacement(peer, hass_ws_client, hass_read_only_access_token)
    try:
        await _report(peer, hash="", count=0)
        if operation == "reload":
            await peer.hass.async_block_till_done()
            assert len(clock.pending) == 1
            assert clock.pending[0].due == first_offer + 600
            clock.advance(579)
            await _quiet(panel.client)
            clock.advance(1)
        wanted = tuple(sorted((*wanted, "sensor.added_b")))
        await _offer(peer, wanted)
        assert clock.pending == []
    finally:
        await panel.client.close()


async def _hold_cancelled_payload(
    peer: HandoverPeer, monkeypatch: pytest.MonkeyPatch
) -> tuple[asyncio.Event, asyncio.Event, asyncio.Event]:
    ready, cancelling, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    executor = peer.hass.async_add_executor_job

    async def held(target: Any, *args: Any) -> Any:
        result = await executor(target, *args)
        if target.__module__ == delivery.__name__:
            ready.set()
            try:
                await asyncio.Future()
            finally:
                cancelling.set()
                await release.wait()
        return result

    monkeypatch.setattr(peer.hass, "async_add_executor_job", held)
    return ready, cancelling, release


async def test_cancelled_and_concurrent_stop_callers_join_owned_cleanup(
    runtime_peer: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    peer, owner, clock = runtime_peer
    ready, cancelling, release = await _hold_cancelled_payload(peer, monkeypatch)
    stops: list[asyncio.Task[None]] = []
    try:
        await _report(peer, hash="", count=0)
        async with asyncio.timeout(5):
            await ready.wait()
            first = asyncio.create_task(owner.async_stop())
            stops.append(first)
            await cancelling.wait()
            second = asyncio.create_task(owner.async_stop())
            stops.append(second)
            await asyncio.sleep(0)
            assert not first.done()
            assert not second.done()
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            assert not second.done()
            release.set()
            await second
        assert async_get_filter_runtime(peer.hass) is None
        assert async_get_sessions(peer.hass).get(peer.entry.entry_id) is None
        assert clock.pending == []
        message = await peer.panel.client.receive_json()
        assert message["event"]["kind"] == "session_closed", message
        await _quiet(peer.panel.client)
    finally:
        release.set()
        await asyncio.gather(*stops, return_exceptions=True)


async def test_failed_session_close_notice_still_joins_publisher_cleanup(
    runtime_peer: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    peer, owner, clock = runtime_peer
    ready, cancelling, release = await _hold_cancelled_payload(peer, monkeypatch)
    session = async_get_sessions(peer.hass).get(peer.entry.entry_id)
    assert session is not None
    # Core 2026.11 exposes send_message as a method over its stored sender.
    sender_attribute = (
        "_send_message"
        if hasattr(session.connection, "_send_message")
        else "send_message"
    )
    send_message = getattr(session.connection, sender_attribute)
    failed_notice = asyncio.Event()

    def failing_notice(message: Any) -> None:
        if (
            isinstance(message, dict)
            and message.get("event", {}).get("kind") == "session_closed"
        ):
            failed_notice.set()
            raise RuntimeError("fixture closed-session notice failure")
        send_message(message)

    monkeypatch.setattr(session.connection, sender_attribute, failing_notice)
    detaching: asyncio.Task[None] | None = None
    try:
        await _report(peer, hash="", count=0)
        async with asyncio.timeout(5):
            await ready.wait()
            detaching = asyncio.create_task(owner.async_detach(peer.entry.entry_id))
            await failed_notice.wait()
            await cancelling.wait()
            assert not detaching.done()
            release.set()
            await detaching
        assert async_get_sessions(peer.hass).get(peer.entry.entry_id) is None
        assert clock.pending == []
        await _quiet(peer.panel.client)
    finally:
        release.set()
        if detaching is not None:
            await asyncio.gather(detaching, return_exceptions=True)
