"""Coalesced log receipts exercised through the authenticated WebSocket handlers."""

import asyncio
import json
from typing import Any

import pytest
from aiohttp import web
from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import storage
from homeassistant.helpers.storage import Store
from pytest_homeassistant_custom_component.common import MockConfigEntry

from tests.test_panel_logs import RECORD, _batch
from tests.test_panel_logs import log_policy as log_policy
from tests.test_transport import DID, WsClientFactory, _hello, _receive, _send
from tests.test_transport import entry as entry

_REAL_STORE_WRITE_DATA = Store._async_write_data
_REAL_FILE_STORE_IO = getattr(storage, "_FileStoreIO", None)


def _real_store_io(patch: pytest.MonkeyPatch, store: Store[Any]) -> None:
    """Keep unrelated stores on the HA fixture, with real writes for this key."""
    if _REAL_FILE_STORE_IO is not None:
        io = store._io
        patch.setattr(io, "async_write", _REAL_FILE_STORE_IO.async_write.__get__(io))
        return

    # Older Core fixtures replace Store methods. Route only this key to disk.
    fixture_write = Store._async_write_data

    async def write(target: Store[Any], data: dict[str, Any]) -> None:
        writer = _REAL_STORE_WRITE_DATA if target.key == store.key else fixture_write
        await writer(target, data)

    patch.setattr(Store, "_async_write_data", write)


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
    hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
    await hass.async_block_till_done()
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
    from custom_components.panel_assistant.runtime import async_get_log_router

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
    from custom_components.panel_assistant.panel_logs import PanelLogRouter
    from custom_components.panel_assistant.runtime import async_get_log_router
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
        await hass.async_block_till_done(wait_background_tasks=True)
        hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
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


async def test_pending_delivery_does_not_hold_startup_wait(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Bootstrap's wait for pending work must not wait on a slow log destination."""
    import asyncio

    from custom_components.panel_assistant.runtime import async_get_log_router

    entered, release = asyncio.Event(), asyncio.Event()

    async def receive(request: web.Request) -> web.Response:
        entered.set()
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
        client = await hass_ws_client(hass, hass_read_only_access_token)
        grant = await _reliable(client)
        await client.send_json_auto_id(_report(grant["session"]))
        async with asyncio.timeout(5):
            await entered.wait()
        # Well inside the delivery's own 10 s limit: only a tracked task waits here.
        async with asyncio.timeout(2):
            await hass.async_block_till_done()
        release.set()
        accepted = await _receive(client)
        assert accepted["result"]["accepted"] == 1
        assert router.receipts[DID] == {"stream": STREAM, "sequence": 1}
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

    from custom_components.panel_assistant.runtime import async_get_log_router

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
        await hass.async_block_till_done(wait_background_tasks=True)
        monkeypatch.setattr(asyncio, "open_connection", real_connect)
        assert received == []
        assert router.backlog() == []
        client = await hass_ws_client(hass, hass_read_only_access_token)
        grant = await _reliable(client)
        accepted = await _send(client, _report(grant["session"]))
        assert accepted["result"]["accepted"] == 1
        await hass.async_block_till_done(wait_background_tasks=True)
        assert len(received) == 2
    finally:
        release.set()
        server.close()
        await server.wait_closed()


@pytest.mark.parametrize("flush", ["timer", "shutdown"])
async def test_log_burst_writes_latest_receipt_once(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    flush: str,
) -> None:
    """Acknowledge and deduplicate before disk IO, then save the latest sequence."""
    from datetime import timedelta
    from pathlib import Path

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    from custom_components.panel_assistant.runtime import async_get_log_router

    client = await hass_ws_client(hass, hass_read_only_access_token)
    grant = await _reliable(client)
    store = async_get_log_router(hass).receipt_store
    with monkeypatch.context() as disk_patch:
        _real_store_io(disk_patch, store)
        path = Path(store.path)
        writes: list[str] = []

        def track(method: str) -> None:
            write = getattr(storage, method)

            def counted(target: str, *args: Any, **kwargs: Any) -> None:
                write(target, *args, **kwargs)
                if Path(target) == path:
                    writes.append(method)

            disk_patch.setattr(storage, method, counted)

        track("write_utf8_file")
        track("write_utf8_file_atomic")
        for sequence in range(1, 11):
            batch = _report(grant["session"], sequence=sequence)
            assert (await _send(client, batch))["result"]["accepted"] == 1
            assert (await _send(client, batch))["result"]["duplicate"]
        assert writes == []
        if flush == "timer":
            async_fire_time_changed(
                hass, dt_util.utcnow() + timedelta(minutes=5, seconds=1)
            )
        else:
            hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
        await hass.async_block_till_done()
        assert writes == ["write_utf8_file"]
        data = json.loads(await hass.async_add_executor_job(path.read_bytes))["data"]
        assert data == {DID: {"stream": STREAM, "sequence": 10}}
        if flush == "timer":
            # A later batch must open a fresh window.
            batch = _report(grant["session"], sequence=11)
            assert (await _send(client, batch))["result"]["accepted"] == 1
            assert len(writes) == 1
            hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
            await hass.async_block_till_done()
            assert len(writes) == 2
            data = json.loads(await hass.async_add_executor_job(path.read_bytes))[
                "data"
            ]
            assert data[DID]["sequence"] == 11


async def test_removal_forgets_pending_receipt(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    from custom_components.panel_assistant.runtime import async_get_log_router

    client = await hass_ws_client(hass, hass_read_only_access_token)
    grant = await _reliable(client)
    assert (await _send(client, _report(grant["session"])))["result"]["accepted"] == 1
    router = async_get_log_router(hass)
    assert DID in router.receipts
    await hass.config_entries.async_remove(entry.entry_id)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
    await hass.async_block_till_done()
    assert DID not in router.receipts
    assert await Store(hass, 1, router.receipt_store.key).async_load() == {}


async def test_reload_prunes_orphaned_log_receipts(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    from custom_components.panel_assistant.panel_logs import PanelLogRouter
    from tests.test_transport import OTHER_DID

    router = PanelLogRouter(hass)
    receipt = {"stream": STREAM, "sequence": 9}
    store = Store(hass, 1, router.receipt_store.key)
    await store.async_save({DID: receipt, OTHER_DID: receipt})
    await router.async_load()
    hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
    await hass.async_block_till_done()
    assert await store.async_load() == {DID: receipt}


async def test_batch_sent_as_the_destination_is_unset_is_refused(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """The panel hears at once, rather than waiting out its answer deadline."""
    from custom_components.panel_assistant.runtime import async_get_log_router

    client = await hass_ws_client(hass, hass_read_only_access_token)
    result = await _send(
        client,
        _hello(
            capabilities=["logs", "management"],
            logs={"reliable": 1, "stream": STREAM},
            shared_settings={},
        ),
    )
    assert result["success"], result
    router = async_get_log_router(hass)
    await router.async_configure({"destination": None, "sources": {"app": 5}})

    # The panel has not yet taken its new grant, so its next batch still comes.
    await client.send_json_auto_id(_report(result["result"]["session"]))
    events = []
    async with asyncio.timeout(3):
        while (reply := await client.receive_json())["type"] != "result":
            events.append(reply["event"])
    # The change that empties the grant is already on its way.
    assert any(
        event.get("op") == "shared_settings.apply"
        and event["args"]["settings"]["logs"] == {"sources": {}}
        for event in events
    ), events
    assert reply["error"]["code"] == "logs_not_granted"
    assert router.receipts == {}
    assert router.backlog() == []
