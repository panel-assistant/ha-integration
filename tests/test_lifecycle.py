"""Core lifecycle notices travel through authenticated production sessions."""

import asyncio
from dataclasses import replace
from time import monotonic
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import WSMsgType
from aiohttp._websocket.writer import WebSocketWriter
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.const import EVENT_CALL_SERVICE, EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import CONF_TRANSPORT_USER_ID, DOMAIN

from .test_transport import (
    HEALTH,
    OTHER_DID,
    WsClientFactory,
    _hello,
    _send,
    entry,
    forced_socket_cleanup,  # noqa: F401
)

pytestmark = pytest.mark.usefixtures("forced_socket_cleanup")


def _report_setup_waits(hass: HomeAssistant, waits: dict[str, float]) -> None:
    """Report integrations still starting the way the installed Core does."""
    try:
        from homeassistant.helpers import bootstrap_progress
    except ImportError:
        from homeassistant.const import SIGNAL_BOOTSTRAP_INTEGRATIONS

        async_dispatcher_send(hass, SIGNAL_BOOTSTRAP_INTEGRATIONS, waits)
        return
    now = monotonic()
    watcher = bootstrap_progress.WatchPendingSetups(
        hass, {(domain, None): now - wait for domain, wait in waits.items()}, now
    )
    bootstrap_progress._async_set_bootstrap_progress_source(
        hass, watcher._async_progress
    )


@pytest.mark.parametrize("failed_sender", [False, True])
async def test_shutdown_broadcasts_unknown_to_every_authority(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    failed_sender: bool,
) -> None:
    """Stop's empty event and a failed service intent cannot invent a reason."""
    other = MockConfigEntry(
        domain=DOMAIN,
        unique_id=OTHER_DID,
        data={
            CONF_TRANSPORT_USER_ID: hass_read_only_user.id,
            "address": "other.local",
        },
    )
    other.add_to_hass(hass)
    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
        AsyncMock(return_value=replace(HEALTH, discovery_id=OTHER_DID)),
    ):
        assert await hass.config_entries.async_setup(other.entry_id)
    clients = [
        await hass_ws_client(hass, hass_read_only_access_token) for _ in range(2)
    ]
    for client, did in zip(clients, (entry.unique_id, OTHER_DID), strict=True):
        reply = await _send(client, _hello(did=did))
        assert reply["success"]
        assert reply["result"]["lifecycle"]["phase"] == "ready"
        assert reply["result"]["protocol"] == 5
    hass.bus.async_fire(
        EVENT_CALL_SERVICE, {"domain": "hassio", "service": "host_reboot"}
    )
    await hass.async_block_till_done()
    if failed_sender:
        from custom_components.panel_assistant.transport_sessions import (
            async_get_sessions,
        )

        session = async_get_sessions(hass).get(entry.entry_id)
        assert session is not None
        # Core 2026.11 keeps the writer behind a read-only send_message method.
        writer = (
            "_send_message"
            if "_send_message" in ActiveConnection.__slots__
            else "send_message"
        )
        setattr(
            session.connection,
            writer,
            lambda _message: (_ for _ in ()).throw(RuntimeError("closed writer")),
        )
    await asyncio.wait_for(hass.async_stop(force=True), 2)
    for client in clients[1:] if failed_sender else clients:
        event = await client.receive_json()
        assert event["event"] == {
            "kind": "lifecycle",
            "phase": "shutting_down",
            "reason": "unknown",
            "elapsed_ms": 0,
            "expected_ms": None,
        }
        await client.close()


async def test_blocked_writer_never_holds_core_shutdown(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """The authenticated writer attempts the notice but shutdown ignores delivery."""
    entered = asyncio.Event()
    never = asyncio.Event()
    send_frame = WebSocketWriter.send_frame

    async def blocked(
        self: WebSocketWriter, message: bytes, opcode: int, compress: int | None = None
    ) -> None:
        if (
            opcode == WSMsgType.TEXT
            and b'"kind"' in message
            and b'"lifecycle"' in message
        ):
            entered.set()
            await never.wait()
        await send_frame(self, message, opcode, compress)

    with patch.object(WebSocketWriter, "send_frame", blocked):
        client = await hass_ws_client(hass, hass_read_only_access_token)
        assert (await _send(client, _hello()))["success"]
        await asyncio.wait_for(hass.async_stop(force=True), 2)
    assert entered.is_set()
    assert not never.is_set()
    await client.close()


async def test_starting_integrations_follow_core_setup(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """Hello and updates show the longest waits, without periodic clock refreshes."""
    hass.set_state(CoreState.starting)
    async for _entry in entry.__wrapped__(hass, hass_read_only_user):
        client = await hass_ws_client(hass, hass_read_only_access_token)
        waits = {
            "other": 1.0,
            "local_bridge": 8.0,
            "websocket_api": 10.0,
            "x" * 80: 2.0,
        }
        _report_setup_waits(hass, waits)
        hello = (await _send(client, _hello()))["result"]["lifecycle"]
        assert hello["starting_integrations"] == [
            "Home Assistant WebSocket API",
            "Local Bridge",
            "X" + "x" * 47,
        ]
        for pending in (
            {domain: wait + 5 for domain, wait in waits.items()},
            {"local_bridge": 18.0},
            {},
            {"other": 1.0},
        ):
            _report_setup_waits(hass, pending)
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
        await hass.async_block_till_done()
        _report_setup_waits(hass, {"late": 5.0})
        await asyncio.wait_for(hass.async_stop(force=True), 2)
        for names in (["Local Bridge"], [], ["Other"]):
            update = (await client.receive_json())["event"]
            assert update == {
                "kind": "lifecycle",
                **hello,
                "starting_integrations": names,
            }
        for phase in ("ready", "shutting_down"):
            event = (await client.receive_json())["event"]
            assert event["phase"] == phase
            assert "starting_integrations" not in event
        await client.close()


async def test_loaded_stamp_starting_ready_and_next_stop_measurement(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """Early authentication stays starting; STARTED supplies measured timing."""
    hass.set_state(CoreState.starting)
    now = dt_util.utcnow().timestamp()
    hass_storage[f"{DOMAIN}.lifecycle"] = {
        "version": 1,
        "minor_version": 1,
        "key": f"{DOMAIN}.lifecycle",
        "data": {
            "pending": {"reason": "restart", "at": now - 20},
            "history": {"restart": [{"at": now - 100, "duration_ms": 30000}]},
        },
    }
    async for config_entry in entry.__wrapped__(hass, hass_read_only_user):
        client = await hass_ws_client(hass, hass_read_only_access_token)
        reply = await _send(client, _hello())
        assert reply["success"]
        lifecycle = reply["result"]["lifecycle"]
        assert lifecycle["phase"] == "starting"
        assert lifecycle["reason"] == "restart"
        assert lifecycle["elapsed_ms"] >= 20000
        assert lifecycle["expected_ms"] == 30000
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
        await hass.async_block_till_done()
        ready = (await client.receive_json())["event"]
        assert ready["phase"] == "ready"
        assert 24000 <= ready["expected_ms"] <= 26000
        hass.data["hassio_jobs_coordinator"] = SimpleNamespace(
            last_update_success=True,
            current_jobs=[
                SimpleNamespace(name="home_assistant_core_restart", done=False),
            ],
        )
        await asyncio.wait_for(hass.async_stop(force=True), 2)
        stop = (await client.receive_json())["event"]
        assert stop["reason"] == "restart"
        assert stop["expected_ms"] == ready["expected_ms"]
        saved = hass_storage[f"{DOMAIN}.lifecycle"]["data"]
        assert saved["pending"]["reason"] == "restart"
        assert len(saved["history"]["restart"]) == 2
        await client.close()
        assert config_entry.entry_id


@pytest.mark.parametrize(
    "reason,done,expected",
    [
        ("home_assistant_core_update", False, "core_update"),
        ("home_assistant_core_restart", False, "restart"),
        ("home_assistant_core_update", True, "unknown"),
        ("home_assistant_core_update", None, "unknown"),
    ],
)
async def test_only_unfinished_cached_jobs_classify_shutdown(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    reason: str,
    done: bool | None,
    expected: str,
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    assert (await _send(client, _hello()))["success"]
    hass.data["hassio_jobs_coordinator"] = SimpleNamespace(
        last_update_success=True,
        current_jobs=[
            SimpleNamespace(name=reason, done=done),
        ],
    )
    await asyncio.wait_for(hass.async_stop(force=True), 2)
    event = (await client.receive_json())["event"]
    assert event["reason"] == expected
    assert event["expected_ms"] is None
    await client.close()


@pytest.mark.parametrize(
    "stamp,samples",
    [
        (-7200, [{"duration_ms": 30000, "at_offset": -100}]),
        (100, [{"duration_ms": 30000, "at_offset": -100}]),
        (
            -20,
            [
                {"duration_ms": 0, "at_offset": -100},
                {"duration_ms": True, "at_offset": -100},
                {"duration_ms": 4000000, "at_offset": -100},
                {"duration_ms": 30000, "at_offset": -3000000},
                {"duration_ms": 30000, "at_offset": 100},
            ],
        ),
    ],
)
async def test_invalid_or_stale_clock_samples_are_not_advertised(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    stamp: int,
    samples: list[dict[str, Any]],
) -> None:
    hass.set_state(CoreState.starting)
    now = dt_util.utcnow().timestamp()
    hass_storage[f"{DOMAIN}.lifecycle"] = {
        "version": 1,
        "minor_version": 1,
        "key": f"{DOMAIN}.lifecycle",
        "data": {
            "pending": {"reason": "restart", "at": now + stamp},
            "history": {
                "restart": [
                    {
                        "duration_ms": sample["duration_ms"],
                        "at": now + sample["at_offset"],
                    }
                    for sample in samples
                ]
            },
        },
    }
    async for _config_entry in entry.__wrapped__(hass, hass_read_only_user):
        client = await hass_ws_client(hass, hass_read_only_access_token)
        reply = await _send(client, _hello())
        assert reply["success"]
        lifecycle = reply["result"]["lifecycle"]
        assert lifecycle["expected_ms"] is None
        if stamp != -20:
            assert lifecycle["reason"] == "unknown"
            assert lifecycle["elapsed_ms"] is None
        await client.close()
