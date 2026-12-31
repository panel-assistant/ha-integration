"""Exercise the opt-in TLS site through Core HTTP and panel setup handover."""

from __future__ import annotations

import asyncio
import json
import socket
import ssl
from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import ClientConnectorCertificateError, ClientSession, web
from homeassistant.components.http.config import DATA_STORE
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.http import HomeAssistantView
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util.file import WriteError
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant import core_http_bindings, local_https
from custom_components.panel_assistant.client import HaPaneldClient, PanelAddress
from custom_components.panel_assistant.const import (
    DOMAIN,
    SETTING_HA_TRUSTED_CERTIFICATES,
)
from custom_components.panel_assistant.ha_certificate import async_get_ha_certificates
from custom_components.panel_assistant.ha_url import async_offer_ha_url
from custom_components.panel_assistant.transport_protocol import (
    FEATURE_HA_TRUSTED_CERTIFICATES,
)

from .config_flow_helpers import CURRENT_FORMAT

_READ_SETUP = HaPaneldClient.async_get_setup_state


@pytest.fixture(autouse=True)
def disable_http_server(socket_enabled: None) -> None:
    """Allow Core's real listener on a test port."""


@pytest.fixture
def reserved_tcp_port_factory(socket_enabled: None) -> Iterator[Callable[[], int]]:
    """Return loopback ports that stay reserved until the test ends.

    pytest-asyncio's unused_tcp_port_factory closes its socket before Core or
    Panel Assistant binds the port, and another xdist worker's connection could
    take it in between. A bound, non-listening socket with SO_REUSEADDR keeps
    the kernel from handing the port to anyone else, while the listeners, which
    also set SO_REUSEADDR, can still bind and listen on it.
    """
    held: list[socket.socket] = []

    def reserve() -> int:
        sock = socket.socket()
        held.append(sock)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port

    yield reserve
    for sock in held:
        sock.close()


@pytest.fixture
def hass_storage() -> dict:
    """Use the real storage layer in this test's isolated config directory."""
    return {}


class ConnectionView(HomeAssistantView):
    """Report which listener served the request, with Core's auth middleware."""

    url = "/api/test-local-https"
    name = "api:test-local-https"

    @callback
    def get(self, request: web.Request) -> web.Response:
        """Return the direct client and whether the request arrived over TLS."""
        return web.json_response({"client": request.remote, "secure": request.secure})


async def _start(
    hass: HomeAssistant,
    primary_port: int,
    secondary_port: int,
    monkeypatch: pytest.MonkeyPatch,
    *,
    opt_in: bool = True,
    allow_loopback: bool = True,
    bind_host: str = "127.0.0.1",
    detected: str | None = None,
) -> None:
    monkeypatch.setattr(local_https, "PORT", secondary_port)
    monkeypatch.setattr(
        "homeassistant.components.http.async_get_source_ip",
        AsyncMock(
            return_value=detected or ("127.0.0.1" if allow_loopback else "192.168.1.2")
        ),
    )
    if allow_loopback:
        # A private LAN interface is not guaranteed in CI. Treat this real
        # loopback listener as a LAN address, keeping Core's bind and the
        # address choice, SAN, and handover under test.
        is_private = core_http_bindings.is_private_panel_address
        monkeypatch.setattr(
            core_http_bindings,
            "is_private_panel_address",
            lambda address: str(address) == "127.0.0.1" or is_private(address),
        )
    if bind_host == "pa-bind.example.test":
        getaddrinfo = hass.loop.getaddrinfo

        async def resolve(host: str, *args: Any, **kwargs: Any) -> Any:
            if host == bind_host:
                host = "127.0.0.1"
            return await getaddrinfo(host, *args, **kwargs)

        monkeypatch.setattr(hass.loop, "getaddrinfo", resolve)
    config = {
        "http": {"server_host": bind_host, "server_port": primary_port},
        DOMAIN: {"local_https": True} if opt_in else {},
    }
    assert await async_setup_component(hass, "http", config)
    assert hass.http is not None
    hass.http.register_view(ConnectionView)
    assert await async_setup_component(hass, DOMAIN, config)
    await hass.async_start()
    await hass.async_block_till_done()
    # Core treats the new YAML port as a trial. Promote it so firing the
    # renewal timer does not also ask Core to revert and restart.
    await hass.data[DATA_STORE].async_promote_pending()
    await hass.config.async_update(internal_url=f"http://127.0.0.1:{primary_port}")


async def _handover(
    hass: HomeAssistant, *, supported: bool = True, alternates: bool = False
) -> dict[str, str]:
    features = [FEATURE_HA_TRUSTED_CERTIFICATES] if supported else []
    status = json.dumps(
        {"features": features, "warnings": [], "capabilities": []}
    ).encode()
    client = HaPaneldClient(Mock(), PanelAddress(host="127.0.0.1", port=8888))
    client.async_get_setup_state = _READ_SETUP.__get__(client)
    setup = json.dumps(
        {"complete": False, "handover": {"supported": True, "alternates": alternates}}
    ).encode()
    client._async_get_bounded = AsyncMock(side_effect=[setup, status])
    post = AsyncMock(return_value=(200, b"{}"))
    client._async_post_bounded = post
    assert await async_offer_ha_url(hass, client) == "handed_over"
    post.assert_awaited_once()
    assert post.call_args.args[0].path == "/api/v1/config"
    return post.call_args.args[1]


async def _assert_untrusted(
    hass: HomeAssistant, client: ClientSession, url: str
) -> None:
    # The asyncio debug loop logs a reset from the intentionally aborted
    # server-side handshake. Restore its normal exception handler afterwards.
    loop = hass.loop
    original = loop.get_exception_handler()
    assert original is not None

    reset = asyncio.Event()

    def ignore_rejected_handshake(loop, context):
        if context.get(
            "message"
        ) == "Error on transport creation for incoming connection" and isinstance(
            context.get("exception"), ConnectionResetError
        ):
            reset.set()
        else:
            original(loop, context)

    loop.set_exception_handler(ignore_rejected_handshake)
    try:
        with pytest.raises(ClientConnectorCertificateError):
            await client.get(url)
        if loop.get_debug():
            await asyncio.wait_for(reset.wait(), timeout=2)
    finally:
        loop.set_exception_handler(original)


async def _leaf(port: int, trust: ssl.SSLContext) -> bytes:
    _, writer = await asyncio.open_connection("127.0.0.1", port, ssl=trust)
    try:
        return writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
    finally:
        writer.close()
        await writer.wait_closed()


@pytest.mark.parametrize(
    ("bind_host", "detected"),
    [
        ("127.0.0.1", "127.0.0.1"),
        ("127.0.0.1", "192.0.2.10"),
        ("pa-bind.example.test", "192.0.2.10"),
    ],
    ids=["detected-address", "different-explicit-address", "resolved-hostname"],
)
async def test_opt_in_serves_core_tls_and_hands_over_only_the_public_authority(
    hass: HomeAssistant,
    hass_access_token: str,
    reserved_tcp_port_factory: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
    bind_host: str,
    detected: str,
) -> None:
    primary, secondary = reserved_tcp_port_factory(), reserved_tcp_port_factory()
    await _start(
        hass, primary, secondary, monkeypatch, bind_host=bind_host, detected=detected
    )
    monkeypatch.setattr(
        "custom_components.panel_assistant.ha_url.network.async_get_loaded_adapters",
        Mock(
            return_value=[
                {
                    "default": True,
                    "ipv4": [{"address": "192.168.1.10"}],
                    "ipv6": [],
                }
            ]
        ),
    )
    handover = await _handover(hass, alternates=True)
    pem = handover[SETTING_HA_TRUSTED_CERTIFICATES]
    assert handover == {
        "ha_setup_handover": "true",
        "ha_url_handover": f"https://127.0.0.1:{secondary}",
        SETTING_HA_TRUSTED_CERTIFICATES: pem,
    }
    assert pem.startswith("-----BEGIN CERTIFICATE-----")
    assert "PRIVATE KEY" not in pem
    identity_path = Path(hass.config.path(".storage", f"{DOMAIN}.local_https"))
    assert (await asyncio.to_thread(identity_path.stat)).st_mode & 0o777 == 0o600
    stored = json.loads(await asyncio.to_thread(identity_path.read_text))
    assert stored["data"]["certificate"] == pem
    # The private CA is setup-specific. It must not replace a normal HTTP
    # panel's trust list via the session or ADB certificate-delivery path.
    assert await async_get_ha_certificates(hass).async_bundle() is None

    tls_url = handover["ha_url_handover"] + ConnectionView.url
    http_url = f"http://127.0.0.1:{primary}" + ConnectionView.url
    trust = ssl.create_default_context(cadata=pem)
    headers = {"Authorization": f"Bearer {hass_access_token}"}
    async with ClientSession() as client:
        await _assert_untrusted(hass, client, tls_url)
        async with client.get(tls_url, ssl=trust) as response:
            assert response.status == 401
        async with client.get(tls_url, ssl=trust, headers=headers) as response:
            assert await response.json() == {"client": "127.0.0.1", "secure": True}
        async with client.get(http_url, headers=headers) as response:
            assert await response.json() == {"client": "127.0.0.1", "secure": False}

    assert await _handover(hass, supported=False, alternates=True) == {
        "ha_setup_handover": "true",
        "ha_url_handover": f"http://127.0.0.1:{primary}",
        "ha_url_handover_alternates": f"http://192.168.1.10:{primary}",
    }


async def test_leaf_renewal_keeps_the_port_and_original_trust(
    hass: HomeAssistant,
    reserved_tcp_port_factory: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    primary, secondary = reserved_tcp_port_factory(), reserved_tcp_port_factory()
    await _start(hass, primary, secondary, monkeypatch)
    handover = await _handover(hass)
    pem = handover[SETTING_HA_TRUSTED_CERTIFICATES]
    first = await _leaf(secondary, ssl.create_default_context(cadata=pem))
    # Force the next due-time check to renew, without otherwise changing the
    # clock used for actual OpenSSL certificate validity checks.
    monkeypatch.setattr(local_https, "_ROTATE_BEFORE", timedelta(days=91))
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(days=2))
    await hass.async_block_till_done()
    assert await _leaf(secondary, ssl.create_default_context(cadata=pem)) != first
    assert await _handover(hass) == handover


@pytest.mark.parametrize(
    ("opt_in", "allow_loopback"),
    [(False, True), (True, False)],
    ids=["disabled-by-default", "outside-core-bind-scope"],
)
async def test_the_handover_keeps_the_original_url_without_a_listening_site(
    hass: HomeAssistant,
    reserved_tcp_port_factory: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
    opt_in: bool,
    allow_loopback: bool,
) -> None:
    primary, secondary = reserved_tcp_port_factory(), reserved_tcp_port_factory()
    await _start(
        hass,
        primary,
        secondary,
        monkeypatch,
        opt_in=opt_in,
        allow_loopback=allow_loopback,
    )
    assert await _handover(hass) == {
        "ha_setup_handover": "true",
        "ha_url_handover": f"http://127.0.0.1:{primary}",
    }
    with pytest.raises(ConnectionRefusedError):
        await asyncio.open_connection("127.0.0.1", secondary)


async def test_a_busy_tls_port_does_not_change_core_or_the_handover(
    hass: HomeAssistant,
    hass_access_token: str,
    reserved_tcp_port_factory: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def close_connection(
        _reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        writer.close()

    async with await asyncio.start_server(close_connection, "127.0.0.1", 0) as occupied:
        primary, secondary = (
            reserved_tcp_port_factory(),
            occupied.sockets[0].getsockname()[1],
        )
        await _start(hass, primary, secondary, monkeypatch)
        handover = await _handover(hass)
        assert handover == {
            "ha_setup_handover": "true",
            "ha_url_handover": f"http://127.0.0.1:{primary}",
        }
        async with (
            ClientSession() as client,
            client.get(
                handover["ha_url_handover"] + ConnectionView.url,
                headers={"Authorization": f"Bearer {hass_access_token}"},
            ) as response,
        ):
            assert await response.json() == {"client": "127.0.0.1", "secure": False}


@pytest.mark.parametrize(
    "landed", [True, False], ids=["after-rename", "nothing-written"]
)
async def test_a_raised_authority_write_is_judged_by_what_the_disk_holds(
    hass: HomeAssistant,
    reserved_tcp_port_factory: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
    landed: bool,
) -> None:
    """Core 2027.1 raises a failed write; the authority readback still decides."""
    write = Store.async_save

    async def raising(self: Store[Any], data: Any) -> None:
        if self.key != f"{DOMAIN}.local_https":
            await write(self, data)
            return
        if landed:
            await write(self, data)
        raise WriteError("controlled failure after the write")

    monkeypatch.setattr(Store, "async_save", raising)
    await _start(
        hass, reserved_tcp_port_factory(), reserved_tcp_port_factory(), monkeypatch
    )

    assert (local_https.async_local_https(hass) is not None) is landed


def _panel_entry(
    hass: HomeAssistant, *, options: dict[str, Any] | None = None
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_ADDRESS: "192.168.1.50"},
        options=options or {},
        **CURRENT_FORMAT,
    )
    entry.add_to_hass(hass)
    return entry


async def _open_local_https_option(
    hass: HomeAssistant, entry: MockConfigEntry
) -> dict[str, Any]:
    menu = await hass.config_entries.options.async_init(entry.entry_id)
    assert menu["type"] is FlowResultType.MENU
    assert "local_https" in menu["menu_options"]
    return await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "local_https"}
    )


async def test_options_flow_enables_disables_and_reuses_ca_without_changing_core(
    hass: HomeAssistant,
    hass_access_token: str,
    reserved_tcp_port_factory: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The options switch starts and stops port 8124 live and keeps Core intact."""
    primary, secondary = reserved_tcp_port_factory(), reserved_tcp_port_factory()
    await _start(hass, primary, secondary, monkeypatch, opt_in=False)
    entry = _panel_entry(hass, options={"duck_players": False})
    headers = {"Authorization": f"Bearer {hass_access_token}"}
    http_url = f"http://127.0.0.1:{primary}" + ConnectionView.url

    assert await local_https.async_local_https_enabled(hass) is False
    assert local_https.async_local_https(hass) is None

    form = await _open_local_https_option(hass, entry)
    assert form["type"] is FlowResultType.FORM
    assert form["step_id"] == "local_https"
    schema_defaults = {key.schema: key.default() for key in form["data_schema"].schema}
    assert schema_defaults == {local_https.CONF_LOCAL_HTTPS: False}

    enabled = await hass.config_entries.options.async_configure(
        form["flow_id"], {local_https.CONF_LOCAL_HTTPS: True}
    )
    assert enabled["type"] is FlowResultType.CREATE_ENTRY
    assert dict(entry.options) == {"duck_players": False}
    assert hass.config.api is not None
    assert hass.config.api.use_ssl is False
    assert hass.config.api.port == primary
    assert await local_https.async_local_https_enabled(hass) is True
    handover = await _handover(hass)
    first_ca = handover[SETTING_HA_TRUSTED_CERTIFICATES]
    tls_url = f"https://127.0.0.1:{secondary}" + ConnectionView.url
    assert handover["ha_url_handover"] == f"https://127.0.0.1:{secondary}"

    settings_path = Path(hass.config.path(".storage", f"{DOMAIN}.local_https_settings"))
    stored = json.loads(await asyncio.to_thread(settings_path.read_text))
    assert stored["data"] == {"enabled": True}

    trust = ssl.create_default_context(cadata=first_ca)
    async with (
        ClientSession() as client,
        client.get(tls_url, ssl=trust, headers=headers) as response,
    ):
        assert await response.json() == {"client": "127.0.0.1", "secure": True}
        async with client.get(http_url, headers=headers) as response:
            assert await response.json() == {"client": "127.0.0.1", "secure": False}

    # Turning the switch off stops port 8124 immediately and keeps Core HTTP up.
    form_on = await _open_local_https_option(hass, entry)
    assert form_on["type"] is FlowResultType.FORM
    assert {key.schema: key.default() for key in form_on["data_schema"].schema} == {
        local_https.CONF_LOCAL_HTTPS: True
    }
    disabled = await hass.config_entries.options.async_configure(
        form_on["flow_id"], {local_https.CONF_LOCAL_HTTPS: False}
    )
    assert disabled["type"] is FlowResultType.CREATE_ENTRY
    assert await local_https.async_local_https_enabled(hass) is False
    assert local_https.async_local_https(hass) is None
    assert await _handover(hass) == {
        "ha_setup_handover": "true",
        "ha_url_handover": f"http://127.0.0.1:{primary}",
    }
    with pytest.raises(ConnectionRefusedError):
        await asyncio.open_connection("127.0.0.1", secondary)
    async with (
        ClientSession() as client,
        client.get(http_url, headers=headers) as response,
    ):
        assert await response.json() == {"client": "127.0.0.1", "secure": False}
    stored = json.loads(await asyncio.to_thread(settings_path.read_text))
    assert stored["data"] == {"enabled": False}

    # Turning it back on reuses the existing CA so no certificate step repeats.
    form_again = await _open_local_https_option(hass, entry)
    reenabled = await hass.config_entries.options.async_configure(
        form_again["flow_id"], {local_https.CONF_LOCAL_HTTPS: True}
    )
    assert reenabled["type"] is FlowResultType.CREATE_ENTRY
    assert (await _handover(hass))[SETTING_HA_TRUSTED_CERTIFICATES] == first_ca
    async with (
        ClientSession() as client,
        client.get(tls_url, ssl=trust, headers=headers) as response,
    ):
        assert await response.json() == {"client": "127.0.0.1", "secure": True}


async def test_yaml_local_https_is_imported_once_and_ui_choice_wins_on_restart(
    hass: HomeAssistant,
    reserved_tcp_port_factory: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Existing YAML imports once, keeps working without YAML, and respects UI off."""
    primary, secondary = reserved_tcp_port_factory(), reserved_tcp_port_factory()
    await _start(hass, primary, secondary, monkeypatch, opt_in=True)
    entry = _panel_entry(hass)
    settings_path = Path(hass.config.path(".storage", f"{DOMAIN}.local_https_settings"))
    assert json.loads(await asyncio.to_thread(settings_path.read_text))["data"] == {
        "enabled": True
    }
    assert local_https.async_local_https(hass) is not None

    # Turn off in the UI while YAML still says true on disk.
    form = await _open_local_https_option(hass, entry)
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {local_https.CONF_LOCAL_HTTPS: False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert local_https.async_local_https(hass) is None

    # Simulate a restart with YAML still set to true: the UI off choice stays.
    hass.data[DOMAIN].pop(local_https._DATA_LOCAL_HTTPS_STATE, None)
    await local_https.async_setup_local_https_settings(hass, yaml_enabled=True)
    assert await local_https.async_local_https_enabled(hass) is False
    assert local_https.async_local_https(hass) is None

    # Turn on in the UI, then simulate a restart after YAML has been removed.
    form_on = await _open_local_https_option(hass, entry)
    result_on = await hass.config_entries.options.async_configure(
        form_on["flow_id"], {local_https.CONF_LOCAL_HTTPS: True}
    )
    assert result_on["type"] is FlowResultType.CREATE_ENTRY
    assert local_https.async_local_https(hass) is not None

    # Stop the active site to simulate a fresh start with no YAML key at all.
    state = hass.data[DOMAIN].pop(local_https._DATA_LOCAL_HTTPS_STATE)
    await local_https._async_stop_locked(hass, state)
    assert local_https.async_local_https(hass) is None

    await local_https.async_setup_local_https_settings(hass, yaml_enabled=None)
    assert await local_https.async_local_https_enabled(hass) is True
    assert local_https.async_local_https(hass) is not None


async def test_options_flow_aborts_when_core_already_uses_ssl(
    hass: HomeAssistant,
    reserved_tcp_port_factory: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When Core already serves HTTPS, options explains why no listener is added."""
    primary, secondary = reserved_tcp_port_factory(), reserved_tcp_port_factory()
    await _start(hass, primary, secondary, monkeypatch, opt_in=False)
    entry = _panel_entry(hass)
    assert hass.config.api is not None
    monkeypatch.setattr(hass.config.api, "use_ssl", True)

    result = await _open_local_https_option(hass, entry)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "local_https_core_ssl"
    assert local_https.async_local_https(hass) is None


async def test_options_flow_reports_busy_port_and_keeps_setting_off(
    hass: HomeAssistant,
    reserved_tcp_port_factory: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A busy port reports an error on the form and does not save enabled=True."""

    def close_connection(
        _reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        writer.close()

    async with await asyncio.start_server(close_connection, "127.0.0.1", 0) as occupied:
        primary = reserved_tcp_port_factory()
        secondary = occupied.sockets[0].getsockname()[1]
        await _start(hass, primary, secondary, monkeypatch, opt_in=False)
        entry = _panel_entry(hass)

        form = await _open_local_https_option(hass, entry)
        result = await hass.config_entries.options.async_configure(
            form["flow_id"], {local_https.CONF_LOCAL_HTTPS: True}
        )
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": "local_https_port_in_use"}
        assert await local_https.async_local_https_enabled(hass) is False
        assert local_https.async_local_https(hass) is None


async def test_options_flow_reports_missing_private_address_and_keeps_setting_off(
    hass: HomeAssistant,
    reserved_tcp_port_factory: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a private address in bind scope, the form reports it and stays off."""
    primary, secondary = reserved_tcp_port_factory(), reserved_tcp_port_factory()
    await _start(
        hass, primary, secondary, monkeypatch, opt_in=False, allow_loopback=False
    )
    entry = _panel_entry(hass)

    form = await _open_local_https_option(hass, entry)
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {local_https.CONF_LOCAL_HTTPS: True}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "local_https_no_address"}
    assert await local_https.async_local_https_enabled(hass) is False
    assert local_https.async_local_https(hass) is None


async def test_options_flow_rolls_back_listener_when_settings_save_fails(
    hass: HomeAssistant,
    reserved_tcp_port_factory: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed settings write stops the just-started listener and reports failure."""
    primary, secondary = reserved_tcp_port_factory(), reserved_tcp_port_factory()
    await _start(hass, primary, secondary, monkeypatch, opt_in=False)
    entry = _panel_entry(hass)
    write = Store.async_save

    async def fail_settings_save(self: Store[Any], data: Any) -> None:
        if self.key == f"{DOMAIN}.local_https_settings":
            raise WriteError("controlled settings save failure")
        await write(self, data)

    monkeypatch.setattr(Store, "async_save", fail_settings_save)
    form = await _open_local_https_option(hass, entry)
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {local_https.CONF_LOCAL_HTTPS: True}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "local_https_failed"}
    assert await local_https.async_local_https_enabled(hass) is False
    assert local_https.async_local_https(hass) is None
    with pytest.raises(ConnectionRefusedError):
        await asyncio.open_connection("127.0.0.1", secondary)


async def test_storage_read_error_does_not_overwrite_stored_off_with_yaml(
    hass: HomeAssistant,
    reserved_tcp_port_factory: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A read error is not absence: YAML true must neither overwrite off nor bind."""
    primary, secondary = reserved_tcp_port_factory(), reserved_tcp_port_factory()
    await _start(hass, primary, secondary, monkeypatch, opt_in=True)
    entry = _panel_entry(hass)
    form = await _open_local_https_option(hass, entry)
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {local_https.CONF_LOCAL_HTTPS: False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    settings_path = Path(hass.config.path(".storage", f"{DOMAIN}.local_https_settings"))
    assert json.loads(await asyncio.to_thread(settings_path.read_text))["data"] == {
        "enabled": False
    }

    # Simulate a restart where reading the settings store raises HomeAssistantError
    # while YAML still has local_https: true.
    hass.data[DOMAIN].pop(local_https._DATA_LOCAL_HTTPS_STATE, None)
    real_load = Store.async_load

    async def failing_load(self: Store[Any]) -> Any:
        if self.key == f"{DOMAIN}.local_https_settings":
            raise HomeAssistantError("transient settings read failure")
        return await real_load(self)

    monkeypatch.setattr(Store, "async_load", failing_load)
    await local_https.async_setup_local_https_settings(hass, yaml_enabled=True)
    assert local_https.async_local_https(hass) is None
    with pytest.raises(ConnectionRefusedError):
        await asyncio.open_connection("127.0.0.1", secondary)
    assert json.loads(await asyncio.to_thread(settings_path.read_text))["data"] == {
        "enabled": False
    }

    # Once storage recovers, reading the setting still sees the stored False.
    monkeypatch.setattr(Store, "async_load", real_load)
    assert await local_https.async_local_https_enabled(hass) is False


async def test_cancelling_enable_during_save_does_not_advertise_or_leave_port_open(
    hass: HomeAssistant,
    reserved_tcp_port_factory: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A paused enable save must not advertise 8124 and must stop it if cancelled."""
    primary, secondary = reserved_tcp_port_factory(), reserved_tcp_port_factory()
    await _start(hass, primary, secondary, monkeypatch, opt_in=False)

    entered = asyncio.Event()
    release = asyncio.Event()
    real_save = Store.async_save

    async def paused_save(self: Store[Any], data: Any) -> None:
        if self.key == f"{DOMAIN}.local_https_settings":
            entered.set()
            await release.wait()
        await real_save(self, data)

    monkeypatch.setattr(Store, "async_save", paused_save)
    task = asyncio.create_task(local_https.async_set_local_https_enabled(hass, True))
    await asyncio.wait_for(entered.wait(), timeout=5)

    # Bound but not saved yet: must not be advertised to handovers.
    assert local_https.async_local_https(hass) is None

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert local_https.async_local_https(hass) is None
    assert await local_https.async_local_https_enabled(hass) is False
    with pytest.raises(ConnectionRefusedError):
        await asyncio.open_connection("127.0.0.1", secondary)


async def test_truncated_settings_file_does_not_reimport_yaml_across_restarts(
    hass: HomeAssistant,
    reserved_tcp_port_factory: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Truncated settings renamed to .corrupt by Core never re-import YAML."""
    primary, secondary = reserved_tcp_port_factory(), reserved_tcp_port_factory()
    await _start(hass, primary, secondary, monkeypatch, opt_in=True)
    entry = _panel_entry(hass)
    form = await _open_local_https_option(hass, entry)
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {local_https.CONF_LOCAL_HTTPS: False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    settings_path = Path(hass.config.path(".storage", f"{DOMAIN}.local_https_settings"))
    await asyncio.to_thread(
        settings_path.write_text, '{"version": 1, "data":', encoding="utf-8"
    )

    # First restart after truncation: Core renames to .corrupt.* and returns None.
    hass.data[DOMAIN].pop(local_https._DATA_LOCAL_HTTPS_STATE, None)
    await local_https.async_setup_local_https_settings(hass, yaml_enabled=True)
    assert local_https.async_local_https(hass) is None
    assert await local_https.async_local_https_enabled(hass) is False
    assert not await asyncio.to_thread(settings_path.exists)
    assert await asyncio.to_thread(
        lambda: list(settings_path.parent.glob(f"{settings_path.name}.corrupt.*"))
    )
    with pytest.raises(ConnectionRefusedError):
        await asyncio.open_connection("127.0.0.1", secondary)

    # Second restart: main file is absent, .corrupt.* remains, still no YAML import.
    hass.data[DOMAIN].pop(local_https._DATA_LOCAL_HTTPS_STATE, None)
    await local_https.async_setup_local_https_settings(hass, yaml_enabled=True)
    assert local_https.async_local_https(hass) is None
    assert await local_https.async_local_https_enabled(hass) is False
    assert not await asyncio.to_thread(settings_path.exists)
    with pytest.raises(ConnectionRefusedError):
        await asyncio.open_connection("127.0.0.1", secondary)

    # Explicit UI choice still recovers cleanly despite the earlier .corrupt.* file.
    form_on = await _open_local_https_option(hass, entry)
    enabled = await hass.config_entries.options.async_configure(
        form_on["flow_id"], {local_https.CONF_LOCAL_HTTPS: True}
    )
    assert enabled["type"] is FlowResultType.CREATE_ENTRY
    assert local_https.async_local_https(hass) is not None

    state = hass.data[DOMAIN].pop(local_https._DATA_LOCAL_HTTPS_STATE)
    await local_https._async_stop_locked(hass, state)
    await local_https.async_setup_local_https_settings(hass, yaml_enabled=None)
    assert await local_https.async_local_https_enabled(hass) is True
    assert local_https.async_local_https(hass) is not None


async def test_missing_envelope_version_does_not_crash_setup_or_import_yaml(
    hass: HomeAssistant,
    reserved_tcp_port_factory: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A settings file missing Core's version envelope stays off without crashing."""
    primary, secondary = reserved_tcp_port_factory(), reserved_tcp_port_factory()
    await _start(hass, primary, secondary, monkeypatch, opt_in=False)
    settings_path = Path(hass.config.path(".storage", f"{DOMAIN}.local_https_settings"))
    await asyncio.to_thread(settings_path.parent.mkdir, parents=True, exist_ok=True)
    damaged = '{"data": {"enabled": false}}'
    await asyncio.to_thread(settings_path.write_text, damaged, encoding="utf-8")

    hass.data[DOMAIN].pop(local_https._DATA_LOCAL_HTTPS_STATE, None)
    await local_https.async_setup_local_https_settings(hass, yaml_enabled=True)
    assert local_https.async_local_https(hass) is None
    assert await local_https.async_local_https_enabled(hass) is False
    assert await asyncio.to_thread(settings_path.read_text, encoding="utf-8") == damaged
    with pytest.raises(ConnectionRefusedError):
        await asyncio.open_connection("127.0.0.1", secondary)
