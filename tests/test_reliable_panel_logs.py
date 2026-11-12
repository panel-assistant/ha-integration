"""Durable log receipts exercised through the authenticated WebSocket handlers."""

import json
from typing import Any

import pytest
from aiohttp import web
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from tests.test_panel_logs import RECORD, _batch
from tests.test_panel_logs import log_policy as log_policy
from tests.test_transport import DID, WsClientFactory, _hello, _receive, _send
from tests.test_transport import entry as entry

STREAM = "a" * 32


async def _reliable(client: Any, stream: str = STREAM) -> dict[str, Any]:
    result = await _send(
        client, _hello(capabilities=["logs"], logs={"reliable": 1, "stream": stream})
    )
    assert result["success"], result
    assert result["result"]["logs"] == {
        "sources": {"app": 5},
        "reliable": 1,
        "stream": stream,
    }
    return result["result"]


def _report(token: str, **changes: Any) -> dict[str, Any]:
    return {
        **_batch(token, RECORD),
        "stream": STREAM,
        "sequence": 1,
        "drops": {"spool_overflow": 2},
        "dropped": 3,
        **changes,
    }


async def test_receipt_survives_router_reconstruction_and_replay(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from custom_components.panel_assistant.panel_logs import PanelLogRouter
    from custom_components.panel_assistant.transport_sessions import async_get_sessions

    client = await hass_ws_client(hass, hass_read_only_access_token)
    grant = await _reliable(client)
    result = await _send(client, _report(grant["session"]))
    assert result["result"] == {
        "accepted": 1,
        "dropped": 3,
        "stream": STREAM,
        "sequence": 1,
    }
    assert len(hass.data["panel_assistant"]["panel_logs"].backlog()) == 2
    # Model a Core unload/reload: discard sessions and rebuild the router from Store.
    async_get_sessions(hass).close(
        async_get_sessions(hass).get(entry.entry_id), "test_reload"
    )
    await _receive(client)
    router = PanelLogRouter(hass)
    await router.async_load()
    hass.data["panel_assistant"]["panel_logs"] = router
    grant = await _reliable(client)
    replay = await _send(client, _report(grant["session"]))
    assert replay["result"] == {
        "accepted": 0,
        "dropped": 0,
        "stream": STREAM,
        "sequence": 1,
        "duplicate": True,
    }
    assert router.backlog() == []
    written = [
        r.getMessage() for r in caplog.records if r.name.endswith(f".panel.{DID}")
    ]
    assert len(written) == 2
    assert "spool_overflow=2" in written[1]
    mismatch = await _send(client, _report(grant["session"], stream="b" * 32))
    assert mismatch["error"]["code"] == "log_stream_mismatch"
    other = await hass_ws_client(hass, hass_read_only_access_token)
    stale = await _send(other, _report(grant["session"]))
    assert stale["error"]["code"] == "session_unknown"
    grant = await _reliable(other, "b" * 32)
    await _receive(client)
    new = await _send(other, _report(grant["session"], stream="b" * 32))
    assert new["result"]["accepted"] == 1


async def test_failed_collector_is_retryable_then_replay_is_silent(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    from custom_components.panel_assistant.panel_logs import async_get_log_router

    bodies = []

    async def receive(request: web.Request) -> web.Response:
        bodies.append(
            [json.loads(line) for line in (await request.read()).splitlines()]
        )
        return web.Response(status=503 if len(bodies) == 1 else 200)

    app = web.Application()
    app.router.add_post("/", receive)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        router = async_get_log_router(hass)
        await router.async_configure(
            {
                "destination": {
                    "protocol": "http",
                    "host": "127.0.0.1",
                    "port": runner.addresses[0][1],
                },
                "sources": {"app": 5},
            }
        )
        client = await hass_ws_client(hass, hass_read_only_access_token)
        grant = await _reliable(client)
        failed = await _send(client, _report(grant["session"]))
        assert failed["error"]["code"] == "log_delivery_failed"
        assert router.backlog() == []
        accepted = await _send(client, _report(grant["session"]))
        assert accepted["result"]["accepted"] == 1
        duplicate = await _send(client, _report(grant["session"]))
        assert duplicate["result"]["duplicate"]
        assert len(bodies) == 2
        assert bodies[0][0] == bodies[1][0]
        assert len(router.backlog()) == 2
    finally:
        await runner.cleanup()


@pytest.mark.parametrize(
    "change",
    [
        {"sequence": True},
        {"stream": STREAM + "\n"},
        {"sequence": 0},
        {"sequence": 9007199254740992},
        {"drops": {"spool_overflow": True}},
        {"drops": {"spool_overflow": 4}},
    ],
)
async def test_invalid_reliable_envelope_is_refused(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    change: dict[str, Any],
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    grant = await _reliable(client)
    response = await _send(client, _report(grant["session"], **change))
    assert response["error"]["code"] == "invalid_format"


async def test_two_panels_deliver_concurrently_and_both_receipts_reload(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """A blocked collector for one DID cannot queue another panel behind it."""
    import asyncio
    from dataclasses import replace
    from types import SimpleNamespace

    from homeassistant.config_entries import ConfigEntryState

    from custom_components.panel_assistant.const import CONF_TRANSPORT_USER_ID, DOMAIN
    from custom_components.panel_assistant.panel_logs import (
        PanelLogRouter,
        async_get_log_router,
    )
    from tests.test_transport import HEALTH, OTHER_DID

    second = MockConfigEntry(
        domain=DOMAIN,
        title="second",
        unique_id=OTHER_DID,
        data={
            CONF_TRANSPORT_USER_ID: hass_read_only_user.id,
            "installation_identity": True,
        },
    )
    second.add_to_hass(hass)
    second.mock_state(hass, ConfigEntryState.LOADED)
    second.runtime_data = SimpleNamespace(
        coordinator=SimpleNamespace(
            data=SimpleNamespace(health=replace(HEALTH, discovery_id=OTHER_DID)),
            last_update_success=True,
        )
    )
    entered = {did: asyncio.Event() for did in (DID, OTHER_DID)}
    release = asyncio.Event()

    async def receive(request: web.Request) -> web.Response:
        body = [json.loads(line) for line in (await request.read()).splitlines()]
        entered[body[0]["host"]].set()
        await release.wait()
        return web.Response()

    app = web.Application()
    app.router.add_post("/", receive)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        router = async_get_log_router(hass)
        await router.async_configure(
            {
                "destination": {
                    "protocol": "http",
                    "host": "127.0.0.1",
                    "port": runner.addresses[0][1],
                },
                "sources": {"app": 5},
            }
        )
        clients, grants = [], []
        for did in (DID, OTHER_DID):
            client = await hass_ws_client(hass, hass_read_only_access_token)
            granted = await _send(
                client,
                _hello(
                    did=did,
                    capabilities=["logs"],
                    logs={"reliable": 1, "stream": STREAM},
                ),
            )
            assert granted["success"], granted
            clients.append(client)
            grants.append(granted["result"])
        for client, grant in zip(clients, grants, strict=True):
            await client.send_json_auto_id(_report(grant["session"]))
        async with asyncio.timeout(5):
            await asyncio.gather(*(event.wait() for event in entered.values()))
        busy = await _send(clients[1], _report(grants[1]["session"]))
        assert busy["error"]["code"] == "log_busy"
        # Dropping a socket after collector submission must not lose the receipt.
        await clients[0].close()
        release.set()
        accepted = await _receive(clients[1])
        assert accepted["result"]["accepted"] == 1
        await hass.async_block_till_done()
        reloaded = PanelLogRouter(hass)
        await reloaded.async_load()
        hass.data[DOMAIN]["panel_logs"] = reloaded
        for did, old_client in zip((DID, OTHER_DID), clients, strict=True):
            client = await hass_ws_client(hass, hass_read_only_access_token)
            granted = await _send(
                client,
                _hello(
                    did=did,
                    capabilities=["logs"],
                    logs={"reliable": 1, "stream": STREAM},
                ),
            )
            if did == OTHER_DID:
                await _receive(old_client)
            replay = await _send(client, _report(granted["result"]["session"]))
            assert replay["result"]["duplicate"], replay
    finally:
        release.set()
        await runner.cleanup()


async def test_session_lost_during_tcp_connect_does_not_claim_delivery(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A socket opened for an obsolete session must leave its batch retryable."""
    import asyncio

    from custom_components.panel_assistant.panel_logs import async_get_log_router

    entered, release = asyncio.Event(), asyncio.Event()
    received = []

    async def receiver(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        while line := await reader.readline():
            received.append(line)
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(receiver, "127.0.0.1", 0)
    real_connect = asyncio.open_connection

    async def stalled_connect(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        await release.wait()
        return await real_connect(*args, **kwargs)

    try:
        router = async_get_log_router(hass)
        await router.async_configure(
            {
                "destination": {
                    "protocol": "tcp",
                    "host": "127.0.0.1",
                    "port": server.sockets[0].getsockname()[1],
                },
                "sources": {"app": 5},
            }
        )
        client = await hass_ws_client(hass, hass_read_only_access_token)
        grant = await _reliable(client)
        monkeypatch.setattr(asyncio, "open_connection", stalled_connect)
        await client.send_json_auto_id(_report(grant["session"]))
        async with asyncio.timeout(5):
            await entered.wait()
        await client.close()
        release.set()
        await hass.async_block_till_done()
        monkeypatch.setattr(asyncio, "open_connection", real_connect)
        assert received == []
        assert router.backlog() == []
        client = await hass_ws_client(hass, hass_read_only_access_token)
        grant = await _reliable(client)
        accepted = await _send(client, _report(grant["session"]))
        assert accepted["result"]["accepted"] == 1
        await hass.async_block_till_done()
        assert len(received) == 2
    finally:
        release.set()
        server.close()
        await server.wait_closed()


async def test_receipt_write_failure_never_acknowledges_delivery(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unavailable Store leaves the batch retryable, including the crash window."""
    from custom_components.panel_assistant.panel_logs import async_get_log_router

    client = await hass_ws_client(hass, hass_read_only_access_token)
    grant = await _reliable(client)
    router = async_get_log_router(hass)
    real_save = router.receipt_store.async_save

    async def unavailable(data: Any) -> None:
        raise OSError("storage unavailable")

    monkeypatch.setattr(router.receipt_store, "async_save", unavailable)
    failed = await _send(client, _report(grant["session"]))
    assert failed["error"]["code"] == "log_delivery_failed"
    monkeypatch.setattr(router.receipt_store, "async_save", real_save)
    accepted = await _send(client, _report(grant["session"]))
    assert accepted["result"]["accepted"] == 1
    replay = await _send(client, _report(grant["session"]))
    assert replay["result"]["duplicate"]
