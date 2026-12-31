"""One failed OFF must not stop filter updates to a panel still filtering."""

import asyncio
from typing import Any

import pytest

from custom_components.panel_assistant import entity_filter_delivery as delivery
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from tests.test_entity_filter_admin import _edit as _admin_edit
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_handover import HandoverPeer
from tests.test_entity_filter_handover import handover_peer as handover_peer
from tests.test_entity_filter_handover_delivery import _quiet
from tests.test_entity_filter_reconciliation import _BASELINE
from tests.test_entity_filter_runtime import _edit, _replacement, _report
from tests.test_entity_filter_runtime import entry as entry
from tests.test_entity_filter_runtime import runtime_owner as runtime_owner
from tests.test_entity_filter_runtime import runtime_peer as runtime_peer
from tests.test_entity_filter_runtime import transport_entry as transport_entry
from tests.test_entity_filter_settings import (
    _drain_snapshot,
    _off,
    _request,
    _saved,
    _settings,
    _ui_capability,
)
from tests.test_entity_filter_shadow_transport import peer as peer
from tests.test_entity_filter_transport import _report as _filter_report
from tests.test_management import HEALTH_LINE, STATUS_BODY
from tests.test_transport import WsClientFactory
from tests.test_transport import forced_socket_cleanup as forced_socket_cleanup

_PIN = "sensor.added_later"


async def _serve_panel(peer: HandoverPeer, received: list[list[str]]) -> None:
    """Answer as the panel does, and report each entity set it takes on."""
    client = peer.panel.client
    while True:
        message = await client.receive_json()
        if message["type"] == "result":
            assert message["success"], message
            continue
        event = message["event"]
        assert event["kind"] == "manage", event
        if event["op"] == "snapshot":
            result = {"health": HEALTH_LINE, "status": STATUS_BODY}
        elif event["op"] == "entity_filter.apply":
            result = {"pending": False}
        else:
            result = peer.result(event)
        await peer.panel.reply(event, "applied", result=result)
        if event["op"] == "entity_filter.apply":
            wanted = event["args"]["entity_ids"]
            received.append(wanted)
            peer.applied.update(
                authority="server", hash=filter_hash(wanted), count=len(wanted)
            )
            await client.send_json_auto_id(
                _filter_report(peer.panel.token, applied=dict(peer.applied))
            )


async def _receives(
    serving: asyncio.Task[None], received: list[list[str]], wanted: list[str]
) -> None:
    """The panel takes on ``wanted`` within 3 s, and nothing else after it."""
    for _ in range(300):
        if received[-1:] == [wanted] or serving.done():
            break
        await asyncio.wait([serving], timeout=0.01)
    await asyncio.wait([serving], timeout=0.3)
    if serving.done():
        serving.result()  # The panel must have stayed connected and answering.
    assert received[-1:] == [wanted]


@pytest.mark.parametrize(
    ("off", "authority", "reconnects", "browser_closes"),
    [
        ("not_tried", "server", True, False),
        ("panel_drops", "server", True, False),
        ("release_refused", "server", True, False),
        ("release_refused", "server", False, False),
        # A panel that released the filter goes back to its own set.
        ("not_tried", "panel", True, False),
        ("settings_refused", "panel", True, False),
        ("settings_refused", "panel", False, False),
        # The page that asked is closed before the panel answers.
        ("release_refused", "server", False, True),
        ("settings_not_sent", "panel", False, True),
        ("settings_refused", "panel", False, True),
        ("turned_back_on", "panel", False, True),
    ],
)
async def test_failed_off_leaves_a_filtering_panel_receiving_new_pins(
    runtime_peer: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    off: str,
    authority: str,
    reconnects: bool,
    browser_closes: bool,
) -> None:
    """Filtering ends up on, whether or not the panel or the page that asked left."""
    peer, _owner, clock = runtime_peer
    _ui_capability(peer)
    browser = await hass_ws_client(peer.hass)

    received: list[list[str]] = []
    serving = changing = None

    async def close_browser() -> None:
        if browser_closes:
            assert changing is not None
            await browser.close()
            await asyncio.gather(changing, return_exceptions=True)

    if off == "turned_back_on":
        await _off(peer, browser)
        changing = _settings(peer, browser, True)
        settings = await _request(peer, "settings")
        await close_browser()
        await peer.panel.answer(settings, "applied", result=_saved(True))
    elif off != "not_tried":
        changing = _settings(peer, browser, False)
        release = await _request(peer, "entity_filter.release")
        if off == "release_refused":
            await close_browser()
            await peer.panel.answer(release, "refused", code="not_commandable")
        elif off == "settings_not_sent":
            await close_browser()
            await peer.panel.answer(release, "applied", result={"pending": False})
        elif off == "settings_refused":
            await peer.panel.answer(release, "applied", result={"pending": False})
            settings = await _request(peer, "settings")
            await close_browser()
            await peer.panel.answer(
                settings, "refused", code="invalid_value", result=_saved(True)
            )
        if off != "panel_drops" and not browser_closes:
            assert (await changing)["result"]["outcome"] == "refused"
    if browser_closes:
        await peer.hass.async_block_till_done()
        browser = await hass_ws_client(peer.hass)

    if reconnects:
        await _replacement(peer, hass_ws_client, hass_read_only_access_token)
    try:
        _ui_capability(peer)
        if off == "panel_drops":
            assert changing is not None
            assert (await changing)["result"]["outcome"] == "refused"
        await _drain_snapshot(peer)
        # The panel is back and still filtering, with the served set or its own.
        held = _BASELINE if authority == "server" else peer.subscribed
        await _report(
            peer,
            authority=authority,
            hash=filter_hash(held),
            count=len(held),
            pending=None,
        )
        serving = asyncio.create_task(_serve_panel(peer, received))
        await peer.hass.async_block_till_done()

        peer.hass.states.async_set(_PIN, "on")
        pinned = await _admin_edit(browser, _PIN, "pinned")
        assert pinned["success"], pinned
        await peer.hass.async_block_till_done()
        clock.advance(1200)
        await _receives(serving, received, sorted((*_BASELINE, _PIN)))
    finally:
        if serving is not None:
            serving.cancel()
            await asyncio.gather(serving, return_exceptions=True)
        await peer.panel.client.close()


@pytest.mark.parametrize(
    ("unanswered", "outcome", "authority"),
    [
        ("entity_filter.release", "refused", "server"),
        # The panel gave up the served set, but was never told to stop filtering.
        ("entity_filter.release", "applied", "panel"),
        # An earlier update was still unanswered, so the release was never sent.
        ("entity_filter.apply", "applied", "server"),
    ],
)
async def test_a_late_answer_brings_the_pins_saved_after_a_failed_off(
    runtime_peer: Any,
    hass_ws_client: WsClientFactory,
    monkeypatch: pytest.MonkeyPatch,
    unanswered: str,
    outcome: str,
    authority: str,
) -> None:
    """The panel answers after the OFF was already reported as failed."""
    peer, _owner, clock = runtime_peer
    _ui_capability(peer)
    browser = await hass_ws_client(peer.hass)
    held = _BASELINE
    with monkeypatch.context() as impatient:
        impatient.setattr(delivery, "COMMAND_TIMEOUT", 0.05)
        if unanswered == "entity_filter.apply":
            held = ("light.first", "light.second")
            await _edit(peer, "sensor.manual_orphan", "automatic")
            command = await _request(peer, unanswered)
            await asyncio.sleep(0.1)
            changing = _settings(peer, browser, False)
        else:
            changing = _settings(peer, browser, False)
            command = await _request(peer, unanswered)
        assert (await changing)["result"]["outcome"] == "refused"

    peer.hass.states.async_set(_PIN, "on")
    pinned = await _admin_edit(browser, _PIN, "pinned")
    assert pinned["success"], pinned
    if authority == "panel":
        await _report(
            peer,
            authority="panel",
            hash=filter_hash(peer.subscribed),
            count=len(peer.subscribed),
            pending=None,
        )
    else:
        await _report(peer, hash=filter_hash(held), count=len(held), pending=None)
    await peer.hass.async_block_till_done()
    await _quiet(peer.panel.client)

    if outcome == "refused":
        await peer.panel.answer(command, "refused", code="not_commandable")
    else:
        await peer.panel.answer(command, "applied", result={"pending": False})
    received: list[list[str]] = []
    serving = asyncio.create_task(_serve_panel(peer, received))
    try:
        await peer.hass.async_block_till_done()
        clock.advance(1200)
        await _receives(serving, received, sorted((*held, _PIN)))
    finally:
        serving.cancel()
        await asyncio.gather(serving, return_exceptions=True)
        await peer.panel.client.close()


@pytest.mark.parametrize(
    "report",
    [
        {"authority": "manual"},
        {"authority": "panel", "hash": "", "count": 0},
        None,  # The panel has shown no dashboard yet.
    ],
)
async def test_a_saved_off_stays_off_after_the_panel_reconnects(
    runtime_peer: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    report: dict[str, Any] | None,
) -> None:
    """The reconnected panel answers that it no longer filters, so gets no set."""
    peer, _owner, clock = runtime_peer
    _ui_capability(peer)
    browser = await hass_ws_client(peer.hass)
    await _off(peer, browser)
    peer.status["learning"].update(requested_enabled=False)

    await _replacement(peer, hass_ws_client, hass_read_only_access_token)
    received: list[list[str]] = []
    serving = None
    try:
        await _drain_snapshot(peer)
        if report is not None:
            await _report(peer, pending=None, **report)
        serving = asyncio.create_task(_serve_panel(peer, received))
        peer.hass.states.async_set(_PIN, "on")
        pinned = await _admin_edit(browser, _PIN, "pinned")
        assert pinned["success"], pinned
        await peer.hass.async_block_till_done()
        clock.advance(1200)
        await asyncio.wait([serving], timeout=1)
        if serving.done():
            serving.result()
        assert received == []
    finally:
        if serving is not None:
            serving.cancel()
            await asyncio.gather(serving, return_exceptions=True)
        await peer.panel.client.close()
