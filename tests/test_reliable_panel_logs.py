"""Durable log receipts exercised through the authenticated WebSocket handlers."""

import json
from typing import Any

import pytest
from aiohttp import web
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import storage
from homeassistant.helpers.storage import Store
from pytest_homeassistant_custom_component.common import MockConfigEntry

from tests.test_panel_logs import RECORD, _batch
from tests.test_panel_logs import log_policy as log_policy
from tests.test_transport import DID, WsClientFactory, _hello, _receive, _send
from tests.test_transport import entry as entry

_REAL_STORE_WRITE_DATA = Store._async_write_data
_REAL_STORE_LOAD = Store._async_load
_REAL_FILE_STORE_IO = getattr(storage, "_FileStoreIO", None)


def _real_store_io(patch: pytest.MonkeyPatch, store: Store[Any]) -> None:
    """Keep unrelated stores and their fresh readers on the same HA fixture."""
    if _REAL_FILE_STORE_IO is not None:
        patch.setattr(
            store,
            "_io",
            _REAL_FILE_STORE_IO(store.hass, store.key, store.path, True, True),
        )
        return

    # Older Core fixtures replace Store methods. Receipt writes call super(),
    # so route only this key to disk and leave background refreshes in memory.
    fixture_write = Store._async_write_data
    fixture_load = Store._async_load

    async def write(target: Store[Any], data: dict[str, Any]) -> None:
        writer = _REAL_STORE_WRITE_DATA if target.key == store.key else fixture_write
        await writer(target, data)

    async def load(target: Store[Any]) -> Any:
        reader = _REAL_STORE_LOAD if target.key == store.key else fixture_load
        return await reader(target)

    patch.setattr(Store, "_async_write_data", write)
    patch.setattr(Store, "_async_load", load)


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
        await hass.async_block_till_done(wait_background_tasks=True)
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

    from custom_components.panel_assistant.panel_logs import async_get_log_router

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
    from homeassistant.util.file import WriteError

    real_write = router.receipt_store._async_write_data

    async def unavailable(data: Any) -> None:
        raise WriteError("storage unavailable")

    monkeypatch.setattr(router.receipt_store, "_async_write_data", unavailable)
    failed = await _send(client, _report(grant["session"]))
    assert "error" in failed, failed
    assert failed["error"]["code"] == "log_delivery_failed"
    monkeypatch.setattr(router.receipt_store, "_async_write_data", real_write)
    accepted = await _send(client, _report(grant["session"]))
    assert accepted["result"]["accepted"] == 1
    replay = await _send(client, _report(grant["session"]))
    assert replay["result"]["duplicate"]


@pytest.mark.parametrize("fault", ["write", "stopping"])
async def test_real_store_failed_write_preserves_previous_receipt(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> None:
    """Real Store failure/defer cannot ACK or overwrite the last durable receipt."""
    from pathlib import Path

    from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
    from homeassistant.util.file import WriteError

    from custom_components.panel_assistant.panel_logs import (
        PanelLogRouter,
        async_get_log_router,
    )

    client = await hass_ws_client(hass, hass_read_only_access_token)
    grant = await _reliable(client)
    router = async_get_log_router(hass)
    # Keep real Store save, serialization, file IO and reload. The normal HA
    # fixture replaces these methods with an in-memory dictionary.
    with monkeypatch.context() as disk_patch:
        _real_store_io(disk_patch, router.receipt_store)
        first = await _send(client, _report(grant["session"]))
        assert first["result"]["accepted"] == 1
        path = Path(router.receipt_store.path)
        old_bytes = await hass.async_add_executor_job(path.read_bytes)

        import homeassistant.helpers.storage as storage

        original_write = storage.write_utf8_file_atomic

        def failed_write(*args: Any, **kwargs: Any) -> None:
            raise WriteError("disk unavailable")

        if fault == "write":
            disk_patch.setattr(storage, "write_utf8_file_atomic", failed_write)
            disk_patch.setattr(storage, "write_utf8_file", failed_write)
        else:
            hass.set_state(CoreState.stopping)
        try:
            failed = await _send(client, _report(grant["session"], sequence=2))
            assert "error" in failed, failed
            assert failed["error"]["code"] == "log_delivery_failed"
            # A later final-write event must not persist the refused receipt either.
            hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
            await hass.async_block_till_done()
            assert await hass.async_add_executor_job(path.read_bytes) == old_bytes
        finally:
            hass.set_state(CoreState.running)
            disk_patch.setattr(storage, "write_utf8_file_atomic", original_write)
            # Only atomic writes may be used after enabling reliable receipts.
        renewed = PanelLogRouter(hass)
        if _REAL_FILE_STORE_IO is not None:
            _real_store_io(disk_patch, renewed.receipt_store)
        await renewed.async_load()
        hass.data["panel_assistant"]["panel_logs"] = renewed
        accepted = await _send(client, _report(grant["session"], sequence=2))
        assert accepted["result"]["accepted"] == 1
        assert "duplicate" not in accepted["result"]
        replay = await _send(client, _report(grant["session"], sequence=2))
        assert replay["result"]["duplicate"]


@pytest.mark.parametrize("phase", ["collector", "write", "cancel_write"])
async def test_shutdown_during_delivery_waits_for_actual_receipt_write(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    phase: str,
) -> None:
    """Stopping cannot defer a receipt; an in-flight write retains its lock."""
    import asyncio
    import threading

    import homeassistant.helpers.storage as storage

    from custom_components.panel_assistant.panel_logs import (
        PanelLogRouter,
        async_get_log_router,
    )

    collector_entered, collector_release = asyncio.Event(), asyncio.Event()
    writer_entered, writer_release = threading.Event(), threading.Event()
    delivered = []

    async def receive(request: web.Request) -> web.Response:
        delivered.append(await request.read())
        collector_entered.set()
        await collector_release.wait()
        return web.Response()

    app = web.Application()
    app.router.add_post("/", receive)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    router = async_get_log_router(hass)
    write = storage.write_utf8_file_atomic

    def suspended_write(*args: Any, **kwargs: Any) -> None:
        writer_entered.set()
        if not writer_release.wait(5):
            raise OSError("test writer timeout")
        write(*args, **kwargs)

    delivery_tasks = []
    deliver = router._deliver

    async def track(*args: Any, **kwargs: Any) -> None:
        delivery_tasks.append(asyncio.current_task())
        await deliver(*args, **kwargs)

    monkeypatch.setattr(router, "_deliver", track)
    try:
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
        with monkeypatch.context() as disk_patch:
            _real_store_io(disk_patch, router.receipt_store)
            if phase != "collector":
                disk_patch.setattr(storage, "write_utf8_file_atomic", suspended_write)
            await client.send_json_auto_id(_report(grant["session"]))
            async with asyncio.timeout(5):
                await collector_entered.wait()
            if phase == "collector":
                hass.set_state(CoreState.stopping)
                collector_release.set()
                refused = await _receive(client)
                assert refused["error"]["code"] == "log_delivery_failed"
            else:
                collector_release.set()
                assert await asyncio.to_thread(writer_entered.wait, 2)
                hass.set_state(CoreState.stopping)
                if phase == "cancel_write":
                    delivery_tasks[0].cancel()
                    await asyncio.sleep(0)
                    delivery_tasks[0].cancel()
                    await asyncio.sleep(0)
                    assert not delivery_tasks[0].done()
                # The same panel remains busy until the submitted writer finishes.
                busy = await _send(client, _report(grant["session"]))
                assert busy["error"]["code"] == "log_busy"
                writer_release.set()
                if phase == "write":
                    accepted = await _receive(client)
                    assert accepted["result"]["accepted"] == 1
                await hass.async_block_till_done(wait_background_tasks=True)
            hass.set_state(CoreState.running)
            renewed = PanelLogRouter(hass)
            if _REAL_FILE_STORE_IO is not None:
                _real_store_io(disk_patch, renewed.receipt_store)
            await renewed.async_load()
            hass.data["panel_assistant"]["panel_logs"] = renewed
            replay = await _send(client, _report(grant["session"]))
            if phase == "collector":
                assert replay["result"]["accepted"] == 1
                assert len(delivered) == 2
            else:
                assert replay["result"]["duplicate"]
                assert len(delivered) == 1
                # The existing router's memory must also reflect a canceled save
                # that reached disk, so it cannot deliver the same pending batch again.
                hass.data["panel_assistant"]["panel_logs"] = router
                duplicate = await _send(client, _report(grant["session"]))
                assert duplicate["result"]["duplicate"]

    finally:
        collector_release.set()
        writer_release.set()
        hass.set_state(CoreState.running)
        await runner.cleanup()


@pytest.mark.parametrize("blocked", ["lock", "write"])
async def test_stalled_receipt_answers_once_and_keeps_custody(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    blocked: str,
) -> None:
    """A reply must not depend on an earlier panel's write or our own."""
    import asyncio
    import logging

    from custom_components.panel_assistant.panel_logs import (
        PanelLogRouter,
        async_get_log_router,
    )

    client = await hass_ws_client(hass, hass_read_only_access_token)
    grant = await _reliable(client)
    batch = _report(grant["session"])
    router = async_get_log_router(hass)
    release = asyncio.Event()
    write = router.receipt_store._async_write_data

    async def stalled(data: dict[str, Any]) -> None:
        await release.wait()
        await write(data)

    if blocked == "lock":
        await router._receipt_lock.acquire()
    else:
        monkeypatch.setattr(router.receipt_store, "_async_write_data", stalled)
    caplog.set_level(logging.DEBUG, logger=PanelLogRouter.__module__)
    try:
        # Leave room for all ten seconds of collector delivery in a 15 s session.
        refused = await _send(client, batch, receive_timeout=4.5)
        assert refused["error"]["code"] == "log_delivery_failed"
        busy = await _send(client, batch)
        assert busy["error"]["code"] == "log_busy"
    finally:
        release.set()
        if blocked == "lock":
            router._receipt_lock.release()
        await hass.async_block_till_done(wait_background_tasks=True)

    # A stray late ACK would be consumed instead of the duplicate response.
    replay = await _send(client, batch)
    assert replay["result"]["duplicate"]
    assert any(
        record.levelno == logging.DEBUG and "receipt save" in record.message.lower()
        for record in caplog.records
    ) == (blocked == "write")
