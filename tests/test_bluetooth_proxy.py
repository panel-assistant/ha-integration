"""Panels as remote Bluetooth scanners, driven through the WebSocket handlers."""

import asyncio
from base64 import b64encode
from datetime import timedelta
from typing import Any

import pytest
from habluetooth import get_manager
from homeassistant.components.bluetooth import (
    async_ble_device_from_address,
    async_scanner_by_source,
)
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant.bluetooth_proxy import (
    async_get_bluetooth_proxies,
    derived_source,
)
from tests.test_transport import (
    DID,
    SWITCH,
    WsClientFactory,
    _hello,
    _open,
    _send,
)
from tests.test_transport import entry as entry

PROXY = {
    "channel": "bluetooth_proxy",
    "platform": "switch",
    "translation_key": "bluetooth_proxy",
    "unique_suffix": "bluetooth_proxy",
    "commandable": True,
}
SOURCE = "AA:BB:CC:DD:EE:01"
ADDRESS = "C0:FF:EE:00:00:01"
# Flags, then a complete local name "pa".
RAW = bytes([0x02, 0x01, 0x06, 0x03, 0x09, 0x70, 0x61])


@pytest.fixture(autouse=True)
def _bluetooth(mock_bluetooth: None) -> None:
    """Start the real bluetooth component without any local adapter."""


@pytest.fixture
def expected_lingering_timers() -> bool:
    """Core 2026.8's mocked local adapter leaves its expiry timer behind."""
    return True


def _advert(**changes: Any) -> dict[str, Any]:
    return {
        "address": ADDRESS,
        "rssi": -71,
        "raw": b64encode(RAW).decode(),
        "age_ms": 120,
        **changes,
    }


def _batch(token: str, *adverts: dict[str, Any], dropped: int = 0) -> dict[str, Any]:
    return {
        "type": "panel_assistant/report_ble",
        "session": token,
        "adverts": list(adverts) or [_advert()],
        "dropped": dropped,
    }


async def _connect(
    hass: HomeAssistant, factory: WsClientFactory, token: str, **offer: Any
) -> tuple[Any, str, dict[str, Any]]:
    client = await factory(hass, token)
    response = await _send(
        client,
        _hello(channels=[SWITCH, PROXY], bluetooth={"version": 1, **offer}),
    )
    assert response["success"], response
    return client, response["result"]["session"], response["result"]


async def _switch(client: Any, token: str, value: bool) -> None:
    response = await _send(
        client,
        {
            "type": "panel_assistant/report_state",
            "session": token,
            "sync": "delta",
            "observations": [
                {
                    "channel": "bluetooth_proxy",
                    "state": "known",
                    "value": value,
                    "attributes": {"status": "scanning" if value else "off"},
                }
            ],
        },
    )
    assert response["success"] and response["result"]["rejected"] == [], response


def _registered(hass: HomeAssistant, source: str) -> bool:
    return async_scanner_by_source(hass, source) is not None


async def test_hello_grants_offered_or_derived_source(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """The offered MAC is kept; none, or Android's placeholder, derives one."""
    _, _, result = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, source=SOURCE
    )
    assert result["bluetooth"] == {"version": 1, "source": SOURCE}
    derived = derived_source(DID)
    for offer in ({}, {"source": "02:00:00:00:00:00"}):
        _, _, result = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, **offer
        )
        assert result["bluetooth"] == {"version": 1, "source": derived}
    first = int(derived[:2], 16)
    assert first & 0x02 and not first & 0x01
    assert derived == derived.upper() and len(derived.split(":")) == 6

    client = await hass_ws_client(hass, hass_read_only_access_token)
    response = await _send(client, _hello())
    assert "bluetooth" not in response["result"]
    client = await hass_ws_client(hass, hass_read_only_access_token)
    response = await _send(client, _hello(bluetooth={"version": 2}))
    assert "bluetooth" not in response["result"]


@pytest.mark.parametrize(
    ("offer", "granted"),
    [
        ({"version": 1, "source": "aa:bb:cc:dd:ee:01"}, "derived"),
        ({"version": 1, "source": ""}, "derived"),
        ({"version": 1, "source": 7}, "derived"),
        (None, None),
        ({"version": 1001}, None),
        ({"version": True}, None),
        ("v1", None),
    ],
)
async def test_an_unusable_offer_never_costs_the_hello(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    offer: Any,
    granted: str | None,
) -> None:
    """A bad source is replaced by the derived one; a bad offer is no offer."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    response = await _send(client, _hello(channels=[SWITCH, PROXY], bluetooth=offer))
    assert response["success"], response
    if granted is None:
        assert "bluetooth" not in response["result"]
    else:
        assert response["result"]["bluetooth"] == {
            "version": 1,
            "source": derived_source(DID),
        }


async def test_derived_source_matches_the_contract_vector() -> None:
    """The contract's recipe, step by step, for a fixed identity."""
    import hashlib

    digest = bytearray(
        hashlib.sha256(b"panel_assistant_bluetooth:" + DID.encode()).digest()[:6]
    )
    digest[0] = (digest[0] | 0x02) & 0xFE
    assert derived_source(DID) == ":".join(f"{b:02X}" for b in digest)


async def test_report_ble_errors_in_contract_order(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Unknown session first, then no grant; neither registers a scanner."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    response = await _send(client, _batch("x" * 32))
    assert response["error"]["code"] == "session_unknown"
    token = await _open(client, channels=[SWITCH, PROXY])
    await _switch(client, token, True)
    response = await _send(client, _batch(token))
    assert response["error"]["code"] == "bluetooth_not_granted"
    assert async_get_bluetooth_proxies(hass).scanner(entry.entry_id) is None


@pytest.mark.parametrize(
    "advert",
    [
        {"address": "c0:ff:ee:00:00:01"},
        {"address": "C0-FF-EE-00-00-01"},
        {"rssi": -128},
        {"rssi": 21},
        {"rssi": True},
        {"age_ms": -1},
        {"age_ms": 60_001},
        {"raw": ""},
        {"raw": "not base64!"},
        {"raw": b64encode(bytes(256)).decode()},
        {"raw": 7},
    ],
)
async def test_invalid_adverts_are_schema_errors(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    advert: dict[str, Any],
) -> None:
    """Every bound in the contract refuses the whole batch."""
    client, token, _ = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    response = await _send(client, _batch(token, _advert(**advert)))
    assert response["error"]["code"] == "invalid_format", response


@pytest.mark.parametrize(
    "changes",
    [
        {"adverts": []},
        {"adverts": [_advert()] * 257},
        {"dropped": -1},
        {"dropped": 2**31},
    ],
)
async def test_invalid_batches_are_schema_errors(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    changes: dict[str, Any],
) -> None:
    """Batch bounds: 1 to 256 adverts, a 31-bit drop count."""
    client, token, _ = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    response = await _send(client, {**_batch(token), **changes})
    assert response["error"]["code"] == "invalid_format", response


async def test_largest_batch_is_accepted(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """256 adverts of 255 bytes each, at the extremes of every field."""
    client, token, _ = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    await _switch(client, token, True)
    raw = b64encode(bytes([0xFE, 0xFF]) + bytes(253)).decode()
    adverts = [
        _advert(
            address=f"C0:FF:EE:00:{i // 256:02X}:{i % 256:02X}",
            raw=raw,
            rssi=20,
            age_ms=60_000,
        )
        for i in range(256)
    ]
    response = await _send(client, {**_batch(token, *adverts), "dropped": 2**31 - 1})
    assert response == {**response, "success": True, "result": {}}


async def test_batch_is_dropped_until_the_switch_is_on(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """No observation, or an off one, drops the batch without loading bluetooth."""
    client, token, _ = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    assert (await _send(client, _batch(token)))["result"] == {}
    await _switch(client, token, False)
    assert (await _send(client, _batch(token)))["result"] == {}
    assert async_get_bluetooth_proxies(hass).scanner(entry.entry_id) is None
    assert "bluetooth" not in hass.config.components


async def test_a_failing_batch_is_still_answered(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A delivery error is logged and answered, so the panel keeps its session."""
    client, token, _ = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, source=SOURCE
    )
    await _switch(client, token, True)
    from custom_components.panel_assistant import bluetooth_scanner

    def broken(*_: Any) -> None:
        raise RuntimeError("scanner rejected the advert")

    monkeypatch.setattr(bluetooth_scanner, "ingest", broken)
    assert (await _send(client, _batch(token)))["result"] == {}
    monkeypatch.undo()
    assert (await _send(client, _batch(token)))["result"] == {}
    assert async_ble_device_from_address(hass, ADDRESS, connectable=False) is not None


@pytest.mark.parametrize("teardown", ["switch_off", "unload", "remove"])
async def test_a_teardown_while_bluetooth_loads_wins(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    teardown: str,
) -> None:
    """A batch waiting on bluetooth's setup registers nothing after a teardown."""
    from custom_components.panel_assistant import bluetooth_proxy
    from tests.test_transport import _receive

    started, release = asyncio.Event(), asyncio.Event()
    real_setup = bluetooth_proxy.async_setup_component

    async def gated(*args: Any) -> bool:
        started.set()
        await release.wait()
        return await real_setup(*args)

    monkeypatch.setattr(bluetooth_proxy, "async_setup_component", gated)
    registered: list[str] = []
    real_register = bluetooth_proxy.BluetoothProxies._register

    def recorded(self: Any, session: Any, source: str) -> Any:
        registered.append(session.entry_id)
        return real_register(self, session, source)

    monkeypatch.setattr(bluetooth_proxy.BluetoothProxies, "_register", recorded)
    client, token, _ = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, source=SOURCE
    )
    await _switch(client, token, True)
    await client.send_json_auto_id(_batch(token))
    await asyncio.wait_for(started.wait(), 5)

    if teardown == "switch_off":
        await _switch(client, token, False)
    elif teardown == "unload":
        assert await hass.config_entries.async_unload(entry.entry_id)
    else:
        assert await hass.config_entries.async_remove(entry.entry_id)
    release.set()
    # The batch is still answered; wait for it so its handler has finished.
    while (message := await _receive(client, 5)).get("type") != "result":
        pass
    assert message["result"] == {}
    await hass.async_block_till_done()

    assert registered == []
    assert async_get_bluetooth_proxies(hass).scanner(entry.entry_id) is None
    assert not _registered(hass, SOURCE)


def _foreign_scanner(hass: HomeAssistant, source: str) -> Any:
    """Register a scanner Panel Assistant does not own, as another integration would."""
    from homeassistant.components.bluetooth import (
        BaseHaRemoteScanner,
        BluetoothScanningMode,
        async_register_scanner,
    )

    scanner = BaseHaRemoteScanner(
        source,
        source,
        None,
        False,
        requested_mode=BluetoothScanningMode.ACTIVE,
        current_mode=BluetoothScanningMode.ACTIVE,
    )
    return scanner, async_register_scanner(hass, scanner)


async def _switch_on_off_and_remove(
    hass: HomeAssistant, entry: MockConfigEntry, client: Any, token: str
) -> None:
    await _switch(client, token, True)
    assert (await _send(client, _batch(token)))["result"] == {}
    await _switch(client, token, False)
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()


async def test_a_source_another_adapter_holds_is_never_granted_or_removed(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A live scanner or a Bluetooth entry of someone else keeps its source."""
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, "bluetooth", {})
    scanner, unregister = _foreign_scanner(hass, SOURCE)
    held = "AA:BB:CC:DD:EE:02"
    adapter_entry = MockConfigEntry(domain="bluetooth", unique_id=held, data={})
    adapter_entry.add_to_hass(hass)

    for offered in (SOURCE, held):
        _, _, result = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, source=offered
        )
        assert result["bluetooth"]["source"] == derived_source(DID)

    client, token, _ = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, source=SOURCE
    )
    await _switch_on_off_and_remove(hass, entry, client, token)
    assert async_scanner_by_source(hass, SOURCE) is scanner
    assert hass.config_entries.async_get_entry(adapter_entry.entry_id) is not None
    unregister()


async def test_a_source_taken_after_the_hello_is_not_registered(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A source granted free but taken before the first batch stays the taker's."""
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, "bluetooth", {})
    client, token, result = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, source=SOURCE
    )
    assert result["bluetooth"]["source"] == SOURCE
    scanner, unregister = _foreign_scanner(hass, SOURCE)
    await _switch(client, token, True)
    assert (await _send(client, _batch(token)))["result"] == {}
    assert async_get_bluetooth_proxies(hass).scanner(entry.entry_id) is None
    await _switch_on_off_and_remove(hass, entry, client, token)
    assert async_scanner_by_source(hass, SOURCE) is scanner
    unregister()


async def test_removal_spares_a_source_another_adapter_took_after_unload(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The panel's source, taken by another scanner while unloaded, survives removal."""
    from homeassistant.components import bluetooth

    client, token, _ = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, source=SOURCE
    )
    await _switch(client, token, True)
    assert (await _send(client, _batch(token)))["result"] == {}
    assert await hass.config_entries.async_unload(entry.entry_id)
    scanner, unregister = _foreign_scanner(hass, SOURCE)
    removed: list[str] = []
    real_remove = bluetooth.async_remove_scanner

    def recorded(hass: HomeAssistant, source: str) -> None:
        removed.append(source)
        real_remove(hass, source)

    monkeypatch.setattr(bluetooth, "async_remove_scanner", recorded)
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert removed == []
    assert async_scanner_by_source(hass, SOURCE) is scanner
    unregister()


@pytest.mark.parametrize("teardown", ["switch_off", "unload", "remove"])
async def test_a_source_taken_while_registered_survives_the_teardown(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    teardown: str,
) -> None:
    """Another scanner registering the panel's live source keeps it afterwards."""
    from homeassistant.components import bluetooth

    client, token, _ = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, source=SOURCE
    )
    await _switch(client, token, True)
    assert (await _send(client, _batch(token)))["result"] == {}
    panel = async_get_bluetooth_proxies(hass).scanner(entry.entry_id)
    assert panel is not None
    scanner, unregister = _foreign_scanner(hass, SOURCE)
    assert async_scanner_by_source(hass, SOURCE) is scanner
    removed: list[str] = []
    real_remove = bluetooth.async_remove_scanner

    def recorded(hass: HomeAssistant, source: str) -> None:
        removed.append(source)
        real_remove(hass, source)

    monkeypatch.setattr(bluetooth, "async_remove_scanner", recorded)

    if teardown == "switch_off":
        await _switch(client, token, False)
    elif teardown == "unload":
        assert await hass.config_entries.async_unload(entry.entry_id)
    else:
        assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    assert async_get_bluetooth_proxies(hass).scanner(entry.entry_id) is None
    assert async_scanner_by_source(hass, SOURCE) is scanner
    assert removed == []
    assert async_ble_device_from_address(hass, ADDRESS, connectable=False)

    # The scanner left behind supplies nothing: what only the panel heard goes
    # unavailable once Home Assistant's sweep finds it stale. The clock cannot
    # be patched, so the history is made old and the sweep's timer is run.
    assert not panel.scanning
    get_manager()._all_history[ADDRESS].time -= 1_000_000
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(hours=1))
    await hass.async_block_till_done()
    assert async_ble_device_from_address(hass, ADDRESS, connectable=False) is None
    unregister()


async def test_two_panels_never_share_a_source(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A second panel offering the first panel's address gets a derived one."""
    from types import SimpleNamespace

    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, "bluetooth", {})
    proxies = async_get_bluetooth_proxies(hass)
    other = proxies._register(SimpleNamespace(entry_id="other-panel"), SOURCE)  # type: ignore[arg-type]

    client, token, result = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, source=SOURCE
    )
    assert result["bluetooth"]["source"] == derived_source(DID)
    await _switch_on_off_and_remove(hass, entry, client, token)
    assert async_scanner_by_source(hass, SOURCE) is other.scanner
    proxies.remove("other-panel")
    assert not _registered(hass, SOURCE)


async def _journey(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    factory: WsClientFactory,
    token: str,
) -> None:
    """Register, reconnect, switch off, switch on, unload, reload, remove."""
    proxies = async_get_bluetooth_proxies(hass)

    # First accepted batch: bluetooth loads, one scanner, the advert lands.
    client, session, _ = await _connect(hass, factory, token, source=SOURCE)
    await _switch(client, session, True)
    assert (await _send(client, _batch(session)))["result"] == {}
    scanner = proxies.scanner(entry.entry_id)
    assert scanner is not None and scanner.source == SOURCE
    assert scanner.connectable is False
    assert _registered(hass, SOURCE)
    device = async_ble_device_from_address(hass, ADDRESS, connectable=False)
    assert device is not None and device.name == "pa"

    # Superseded / reconnect: the same scanner is fed by the next session.
    client, session, _ = await _connect(hass, factory, token, source=SOURCE)
    await _switch(client, session, True)
    await _send(client, _batch(session, _advert(rssi=-50)))
    assert proxies.scanner(entry.entry_id) is scanner
    assert _registered(hass, SOURCE)

    # Switch observed off: unregistered and removed; later batches dropped.
    await _switch(client, session, False)
    assert proxies.scanner(entry.entry_id) is None
    assert not _registered(hass, SOURCE)
    await _send(client, _batch(session))
    assert proxies.scanner(entry.entry_id) is None

    # On again: a fresh scanner on the next batch.
    await _switch(client, session, True)
    await _send(client, _batch(session))
    assert _registered(hass, SOURCE)

    # Entry unload: unregistered, the remote-adapter entry kept.
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert proxies.scanner(entry.entry_id) is None
    assert not _registered(hass, SOURCE)
    assert any(
        e.unique_id == SOURCE for e in hass.config_entries.async_entries("bluetooth")
    ) or not hass.config_entries.async_entries("bluetooth")


async def test_scanner_lifetime_table_converges(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Each event in the contract's table, run twice to show it converges."""
    for _ in range(2):
        await _journey(hass, entry, hass_ws_client, hass_read_only_access_token)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


async def test_panel_removal_removes_the_scanner(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Removing the panel unregisters and removes its scanner."""
    client, session, _ = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, source=SOURCE
    )
    await _switch(client, session, True)
    await _send(client, _batch(session))
    assert _registered(hass, SOURCE)

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert async_get_bluetooth_proxies(hass).scanner(entry.entry_id) is None
    assert not _registered(hass, SOURCE)
    assert not [
        e
        for e in hass.config_entries.async_entries("bluetooth")
        if e.unique_id == SOURCE
    ]


class _Removals:
    """Every scanner removal and every Bluetooth entry removal, as they end.

    ``hold`` keeps the next Bluetooth entry removal waiting until released, so
    a second teardown can run while the first is still removing the entry.
    """

    def __init__(self, hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> None:
        import homeassistant.components.bluetooth as bluetooth
        from homeassistant.exceptions import HomeAssistantError

        self.scanners: list[str] = []
        self.entries: list[tuple[str | None, str]] = []
        self.hold: asyncio.Event | None = None
        self.fail_next = False
        remove_scanner = bluetooth.async_remove_scanner
        remove_entry = hass.config_entries.async_remove

        def scanner(hass: HomeAssistant, source: str) -> None:
            self.scanners.append(source)
            remove_scanner(hass, source)

        async def entry(entry_id: str) -> dict[str, Any]:
            found = hass.config_entries.async_get_entry(entry_id)
            if found is None or found.domain != "bluetooth":
                return await remove_entry(entry_id)
            unique_id = found.unique_id
            if (hold := self.hold) is not None:
                self.hold = None
                await hold.wait()
            if self.fail_next:
                self.fail_next = False
                self.entries.append((unique_id, "HomeAssistantError"))
                raise HomeAssistantError("removal refused")
            try:
                result = await remove_entry(entry_id)
            except Exception as err:
                self.entries.append((unique_id, type(err).__name__))
                raise
            self.entries.append((unique_id, "removed"))
            return result

        monkeypatch.setattr(bluetooth, "async_remove_scanner", scanner)
        monkeypatch.setattr(hass.config_entries, "async_remove", entry)


def _adapter_entry(hass: HomeAssistant, source: str) -> Any:
    return hass.config_entries.async_entry_for_domain_unique_id("bluetooth", source)


async def _registered_on(
    hass: HomeAssistant, client: Any, token: str, entry: MockConfigEntry
) -> None:
    await _switch(client, token, True)
    assert (await _send(client, _batch(token)))["result"] == {}
    await hass.async_block_till_done()
    assert _registered(hass, SOURCE)
    adapter = _adapter_entry(hass, SOURCE)
    assert adapter is not None
    assert adapter.data["source_config_entry_id"] == entry.entry_id


async def test_switch_off_then_panel_removal_removes_the_scanner_once(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A removal already under way makes every later teardown a no-op."""
    removals = _Removals(hass, monkeypatch)
    client, token, _ = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, source=SOURCE
    )
    await _registered_on(hass, client, token, entry)

    removals.hold = release = asyncio.Event()
    await _switch(client, token, False)
    # The panel goes while its adapter entry is still being removed.
    assert await hass.config_entries.async_remove(entry.entry_id)
    async_get_bluetooth_proxies(hass).remove(entry.entry_id)
    release.set()
    await hass.async_block_till_done()

    assert removals.entries == [(SOURCE, "removed")]
    assert removals.scanners == [SOURCE]
    assert _adapter_entry(hass, SOURCE) is None
    assert not _registered(hass, SOURCE)


async def test_a_refused_removal_is_retried_by_the_next_teardown(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A removal that raised leaves the source to the next removal, once."""
    removals = _Removals(hass, monkeypatch)
    client, token, _ = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, source=SOURCE
    )
    await _registered_on(hass, client, token, entry)

    removals.fail_next = True
    await _switch(client, token, False)
    await hass.async_block_till_done()
    assert removals.entries == [(SOURCE, "HomeAssistantError")]
    assert _adapter_entry(hass, SOURCE) is not None

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    async_get_bluetooth_proxies(hass).remove(entry.entry_id)
    await hass.async_block_till_done()

    assert removals.entries == [(SOURCE, "HomeAssistantError"), (SOURCE, "removed")]
    assert removals.scanners == [SOURCE]
    assert _adapter_entry(hass, SOURCE) is None


async def test_a_source_registered_again_is_removed_again(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each registration of a source is removed exactly once."""
    removals = _Removals(hass, monkeypatch)
    client, token, _ = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, source=SOURCE
    )
    for removed in (1, 2):
        await _registered_on(hass, client, token, entry)
        await _switch(client, token, False)
        await hass.async_block_till_done()
        assert removals.entries == [(SOURCE, "removed")] * removed
        assert removals.scanners == [SOURCE] * removed
        assert _adapter_entry(hass, SOURCE) is None
        assert not _registered(hass, SOURCE)
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert removals.scanners == [SOURCE] * 2
