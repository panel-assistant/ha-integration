"""Bluetooth connections through a panel, driven as Home Assistant makes them.

Each test connects with the retry library every Bluetooth integration uses,
through Home Assistant's own choice of scanner, to a simulated panel that
answers on its WebSocket session as the app does.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import bleak_retry_connector
import pytest
from bleak.exc import BleakError
from bleak_retry_connector import establish_connection
from habluetooth import get_manager
from habluetooth.usage import HaBleakClientWithServiceCache
from homeassistant.components.bluetooth import (
    async_ble_device_from_address,
    async_scanner_by_source,
)
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from tests.connection_messages import MESSAGES
from tests.test_bluetooth_proxy import (
    PROXY,
    SOURCE,
    _advert,
)
from tests.test_bluetooth_proxy import _bluetooth as _bluetooth
from tests.test_bluetooth_proxy import (
    expected_lingering_timers as expected_lingering_timers,
)
from tests.test_transport import (
    DID,
    HELLO,
    OTHER_DID,
    SWITCH,
    WsClientFactory,
    _hello,
    _send,
)
from tests.test_transport import entry as entry
from tests.test_voice_stream import _second_entry

OTHER_SOURCE = "AA:BB:CC:DD:EE:02"
# What the app's own test sends and accepts: the shared examples.
CONNECTED = MESSAGES["panel_sends"]["command_result, Bluetooth connected"]["result"]
REQUESTS = [
    (message["op"], {k: v for k, v in message["args"].items() if k != "conn"})
    for message in MESSAGES["home_assistant_sends"]["manage"]
    if message["op"].startswith("bluetooth.")
]
ADDRESS = REQUESTS[0][1]["address"]
BATTERY = "00002a19-0000-1000-8000-00805f9b34fb"
Answer = dict[str, Any] | None


class ConnectingPanel:
    """A panel that connects, reads and writes, and reports, as the app does."""

    def __init__(self, ws: Any, token: str, limit: int) -> None:
        self.ws = ws
        self.token = token
        self.limit = limit
        self.links: dict[str, str] = {}
        self.asked: list[tuple[str, dict[str, Any]]] = []
        # A test's own answer to a request; None leaves it unanswered.
        self.answers: dict[str, Callable[[dict[str, Any]], Answer]] = {}
        self.held: dict[str, str] = {}
        self.results: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.task = asyncio.get_running_loop().create_task(self._run())

    def ops(self, op: str) -> list[dict[str, Any]]:
        return [args for name, args in self.asked if name == op]

    async def answer(self, command_id: str, result: dict[str, Any]) -> None:
        await self.ws.send_json_auto_id(
            {
                "type": "panel_assistant/command_result",
                "session": self.token,
                "command_id": command_id,
                "outcome": "applied",
                "result": result,
            }
        )

    async def report(self, *events: dict[str, Any]) -> None:
        await self.ws.send_json_auto_id(
            {
                "type": "panel_assistant/report_gatt",
                "session": self.token,
                "limit": self.limit,
                "allocated": list(self.links.values()),
                "events": list(events),
            }
        )

    async def hear(self) -> None:
        """Hear the device, once Home Assistant has taken what was sent before."""
        while not self.results.empty():
            self.results.get_nowait()
        sent = await self.ws.send_json_auto_id(
            {
                "type": "panel_assistant/report_ble",
                "session": self.token,
                "adverts": [_advert(address=ADDRESS)],
                "dropped": 0,
            }
        )
        assert sent is None
        async with asyncio.timeout(5):
            await self.results.get()

    async def _run(self) -> None:
        while True:
            try:
                message = await self.ws.receive_json()
            except TypeError, ValueError:
                return
            if message.get("type") == "result":
                assert message["success"], message
                if message["result"] == {}:
                    self.results.put_nowait(message)
                continue
            event = message.get("event") or {}
            if event.get("kind") != "manage" or not event["op"].startswith("bluetooth"):
                continue
            op, args = event["op"], event["args"]
            conn = args["conn"]
            self.asked.append((op, args))
            changed = False
            if op == "bluetooth.connect" and len(self.links) < self.limit:
                self.links[conn] = args["address"]
                changed = True
            if op == "bluetooth.disconnect":
                changed = self.links.pop(conn, None) is not None
            result = self.answers.get(op, self._usual)({**args, "op": op})
            if result is not None and "error" in result:
                changed = self.links.pop(conn, None) is not None or changed
            # As the app does: a slot taken or freed is reported before the answer,
            # and nothing is reported when none was.
            if changed:
                await self.report()
            if result is None:
                self.held[op] = event["command_id"]
                continue
            await self.answer(event["command_id"], result)

    def _usual(self, args: dict[str, Any]) -> Answer:
        if args["op"] == "bluetooth.connect":
            return CONNECTED if args["conn"] in self.links else {"error": "no_slot"}
        if str(args.get("action")).startswith("read"):
            return {"value": "Yg=="}
        return {}

    def stop(self) -> None:
        self.task.cancel()


@asynccontextmanager
async def _panel(
    hass: HomeAssistant,
    factory: WsClientFactory,
    token: str,
    *,
    did: str = DID,
    source: str = SOURCE,
    limit: int = 2,
) -> AsyncIterator[ConnectingPanel]:
    """Open a panel's session, its switch on, that has heard the device."""
    ws = await factory(hass, token)
    response = await _send(
        ws,
        _hello(
            did=did,
            capabilities=[*HELLO["capabilities"], "management"],
            channels=[SWITCH, PROXY],
            bluetooth={"version": 1, "source": source, "gatt": 1},
        ),
    )
    assert response["result"]["bluetooth"] == {
        "version": 1,
        "source": source,
        "gatt": 1,
    }
    panel = ConnectingPanel(ws, response["result"]["session"], limit)
    try:
        await panel.report()
        await ws.send_json_auto_id(
            {
                "type": "panel_assistant/report_state",
                "session": panel.token,
                "sync": "delta",
                "observations": [
                    {
                        "channel": "bluetooth_proxy",
                        "state": "known",
                        "value": True,
                        "attributes": {"status": "scanning"},
                    }
                ],
            }
        )
        await _until(lambda: not panel.results.empty())
        await panel.hear()
        yield panel
    finally:
        panel.stop()


@pytest.fixture(autouse=True)
def _connect_again_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """After a failed attempt the library waits up to 4 s before it goes on."""
    monkeypatch.setattr(
        bleak_retry_connector, "calculate_backoff_time", lambda _error: 0
    )


async def _until(true: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not true():  # noqa: ASYNC110
            await asyncio.sleep(0.01)


async def _connect(
    hass: HomeAssistant, ended: Callable[[Any], None] | None = None, attempts: int = 1
) -> HaBleakClientWithServiceCache:
    device = async_ble_device_from_address(hass, ADDRESS, connectable=True)
    assert device is not None
    return await establish_connection(
        HaBleakClientWithServiceCache,
        device,
        "Example",
        disconnected_callback=ended,
        max_attempts=attempts,
    )


def _slots(source: str = SOURCE) -> tuple[int, int, list[str]]:
    """What Home Assistant's Bluetooth page shows for the panel."""
    [found] = get_manager().async_current_allocations(source)
    return found.slots, found.free, list(found.allocated)


async def test_a_device_is_connected_read_written_and_heard(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """The whole of what an integration does, in the shared examples' requests."""
    async with _panel(hass, hass_ws_client, hass_read_only_access_token) as panel:
        assert _slots() == (2, 2, [])
        ended: list[Any] = []
        client = await _connect(hass, ended.append)
        assert client.is_connected
        assert client.mtu_size == CONNECTED["mtu"]
        battery = client.services.get_characteristic(BATTERY)
        assert battery is not None
        assert battery.properties == ["read", "notify"]
        assert battery.max_write_without_response_size == CONNECTED["mtu"] - 3
        await _until(lambda: _slots() == (2, 1, [ADDRESS]))

        await client.write_gatt_char(battery, b"\x01\x02", response=True)
        assert await client.read_gatt_char(battery) == b"b"
        heard: list[bytes] = []
        await client.start_notify(battery, lambda _sender, data: heard.append(data))
        [conn] = panel.links
        await panel.report({"conn": conn, "handle": battery.handle, "value": "YWI="})
        await panel.report({"conn": "older", "handle": battery.handle, "value": "eA=="})
        await panel.report({"conn": conn, "handle": battery.handle, "value": ""})
        await _until(lambda: len(heard) == 2)
        assert heard == [b"ab", b""]
        await client.stop_notify(battery)
        [_, description] = battery.descriptors
        assert await client.read_gatt_descriptor(description) == b"b"
        await client.write_gatt_descriptor(description, b"\x01\x00")

        assert ended == []
        await client.disconnect()
        assert not client.is_connected
        await _until(lambda: _slots() == (2, 2, []) and len(ended) == 1)
        assert [
            (op, {k: v for k, v in args.items() if k != "conn"})
            for op, args in panel.asked
        ] == REQUESTS
        assert {args["conn"] for _, args in panel.asked} == {conn}
        with pytest.raises(BleakError):
            await client.read_gatt_char(battery)


async def test_a_device_that_leaves_is_told_once_and_ends_what_waits(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    async with _panel(hass, hass_ws_client, hass_read_only_access_token) as panel:
        ended: list[Any] = []
        client = await _connect(hass, ended.append)
        panel.answers["bluetooth.gatt"] = lambda _: None
        reading = asyncio.create_task(client.read_gatt_char(BATTERY))
        await _until(lambda: "bluetooth.gatt" in panel.held)
        [conn] = panel.links
        panel.links.clear()
        await panel.answer(
            panel.held["bluetooth.gatt"], {"error": "disconnected", "status": 19}
        )
        await panel.report({"conn": conn, "closed": 19})
        await panel.report({"conn": conn, "closed": 19})
        with pytest.raises(BleakError, match=r"disconnected .*status 19"):
            await reading
        await _until(lambda: _slots() == (2, 2, []) and bool(ended))
        assert not client.is_connected
        # Another connection to the same device is a new one.
        del panel.answers["bluetooth.gatt"]
        again = await _connect(hass)
        await panel.report({"conn": conn, "closed": 19})
        assert await again.read_gatt_char(BATTERY) == b"b"
        assert again.is_connected and len(ended) == 1
        await again.disconnect()


async def test_connections_end_with_the_session_and_the_next_one_starts_free(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    ended: list[Any] = []
    async with _panel(hass, hass_ws_client, hass_read_only_access_token) as panel:
        client = await _connect(hass, ended.append)
        scanner = async_scanner_by_source(hass, SOURCE)
        panel.answers["bluetooth.gatt"] = lambda _: None
        reading = asyncio.create_task(client.read_gatt_char(BATTERY))
        await _until(lambda: "bluetooth.gatt" in panel.held)
        panel.stop()
        await panel.ws.close()
        with pytest.raises(BleakError):
            await reading
        await _until(lambda: len(ended) == 1)
        assert not client.is_connected
        # The panel is still known, and nothing is asked of it while it is away.
        assert async_scanner_by_source(hass, SOURCE) is scanner
        assert _slots() == (0, 0, [])
        with pytest.raises(BleakError):
            await _connect(hass)
    async with _panel(hass, hass_ws_client, hass_read_only_access_token):
        assert async_scanner_by_source(hass, SOURCE) is scanner
        client = await _connect(hass)
        assert client.is_connected
        await client.disconnect()


async def test_a_full_panel_leaves_the_device_to_another(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    await _second_entry(hass, hass_read_only_user.id)
    token = hass_read_only_access_token
    async with (
        _panel(hass, hass_ws_client, token, limit=1) as first,
        _panel(
            hass, hass_ws_client, token, did=OTHER_DID, source=OTHER_SOURCE
        ) as second,
    ):
        first.links["elsewhere"] = "AA:BB:CC:DD:EE:09"
        await first.report()
        await _until(lambda: _slots()[1] == 0)
        client = await _connect(hass)
        assert first.asked == []
        assert _slots(OTHER_SOURCE)[1] == 1 and len(second.links) == 1
        await client.disconnect()


@pytest.mark.parametrize(
    "answer,message",
    [
        ({"error": "no_slot"}, "connection slot"),
        ({"error": "not_found"}, "not heard"),
        ({"error": "timeout"}, "in time"),
        ({"error": "failed", "status": 133}, "status 133"),
        ({"mtu": 23, "services": [{"uuid": "180f"}]}, "unreadable"),
    ],
)
async def test_a_failed_attempt_is_an_ordinary_error_and_frees_its_slot(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    answer: dict[str, Any],
    message: str,
) -> None:
    async with _panel(hass, hass_ws_client, hass_read_only_access_token) as panel:
        panel.answers["bluetooth.connect"] = lambda _: answer
        ended: list[Any] = []
        with pytest.raises(BleakError, match=message):
            await _connect(hass, ended.append)
        await _until(lambda: _slots() == (2, 2, []) and panel.links == {})
        assert ended == []
        del panel.answers["bluetooth.connect"]
        client = await _connect(hass)
        assert client.is_connected
        await client.disconnect()


async def test_an_attempt_given_up_is_ended_even_if_it_succeeds_afterwards(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    async with _panel(hass, hass_ws_client, hass_read_only_access_token) as panel:
        panel.answers["bluetooth.connect"] = lambda _: None
        connecting = asyncio.create_task(_connect(hass))
        await _until(lambda: "bluetooth.connect" in panel.held)
        # It counts before the panel has reported it.
        scanner: Any = async_scanner_by_source(hass, SOURCE)
        assert scanner.get_allocations().free == 1
        connecting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await connecting
        await _until(lambda: len(panel.ops("bluetooth.disconnect")) == 1)
        await panel.answer(panel.held["bluetooth.connect"], CONNECTED)
        await _until(lambda: len(panel.ops("bluetooth.disconnect")) == 2)
        [asked] = panel.ops("bluetooth.connect")
        assert panel.ops("bluetooth.disconnect") == [{"conn": asked["conn"]}] * 2
        assert scanner.get_allocations().free == 2


async def test_a_connection_reported_closed_never_becomes_a_client(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    async with _panel(hass, hass_ws_client, hass_read_only_access_token) as panel:
        panel.answers["bluetooth.connect"] = lambda _: None
        ended: list[Any] = []
        connecting = asyncio.create_task(_connect(hass, ended.append))
        await _until(lambda: "bluetooth.connect" in panel.held)
        [conn] = panel.links
        panel.links.clear()
        await panel.report({"conn": conn, "closed": 8})
        await panel.answer(panel.held["bluetooth.connect"], CONNECTED)
        with pytest.raises(BleakError, match="disconnected"):
            await connecting
        assert ended == []


async def test_the_scanner_connects_only_while_the_panel_says_it_can(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Android's permission can be missing at first, and be taken away again."""

    def connectable() -> bool:
        scanner = async_scanner_by_source(hass, SOURCE)
        assert scanner is not None
        return bool(scanner.connectable)

    token = hass_read_only_access_token
    async with _panel(hass, hass_ws_client, token, limit=0) as panel:
        assert not connectable()
        assert async_ble_device_from_address(hass, ADDRESS, connectable=False)
        panel.limit = 3
        await panel.report()
        await panel.hear()
        await panel.hear()
        assert connectable() and _slots() == (3, 3, [])
        client = await _connect(hass)
        [conn] = panel.links
        panel.limit = 0
        panel.links.clear()
        await panel.report({"conn": conn, "closed": 22})
        await _until(lambda: not client.is_connected)
        await panel.hear()
        await panel.hear()
        assert not connectable()
        # The adapter entry a passive scanner has is the one it had all along.
        assert len(hass.config_entries.async_entries("bluetooth")) == 2


async def test_pairing_is_refused(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    async with _panel(hass, hass_ws_client, hass_read_only_access_token):
        client = await _connect(hass)
        with pytest.raises(NotImplementedError):
            await client.pair()
        assert client.is_connected
        await client.disconnect()


async def test_only_a_session_that_was_granted_connections_may_report_them(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """An older app, or one without management, keeps the passive proxy."""
    for offer, capabilities in (
        ({"version": 1}, ["management"]),
        ({"version": 1, "gatt": 2}, ["management"]),
        ({"version": 1, "gatt": True}, ["management"]),
        ({"version": 1, "gatt": 1}, []),
    ):
        ws = await hass_ws_client(hass, hass_read_only_access_token)
        opened = await _send(
            ws,
            _hello(
                channels=[SWITCH, PROXY],
                bluetooth={**offer, "source": SOURCE},
                capabilities=[*HELLO["capabilities"], *capabilities],
            ),
        )
        assert opened["result"]["bluetooth"] == {"version": 1, "source": SOURCE}
        report = {
            "type": "panel_assistant/report_gatt",
            "session": opened["result"]["session"],
            "limit": 2,
            "allocated": [],
            "events": [],
        }
        refused = await _send(ws, report)
        assert refused["error"]["code"] == "bluetooth_not_granted"
        unknown = await _send(ws, {**report, "session": "unknown"})
        assert unknown["error"]["code"] == "session_unknown"
