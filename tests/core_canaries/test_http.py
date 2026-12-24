"""Private parts of Home Assistant's HTTP server, sign-ins and WebSocket API."""

import asyncio
import json
import socket
from collections.abc import Awaitable, Callable, Iterator
from functools import partial
from ipaddress import IPv4Address
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from aiohttp import ClientSession
from homeassistant.auth.const import GROUP_ID_ADMIN
from homeassistant.components import websocket_api
from homeassistant.components.http import HomeAssistantHTTP
from homeassistant.core import HomeAssistant, callback
from homeassistant.setup import async_setup_component
from homeassistant.util.ssl import client_context_no_verify
from pytest_homeassistant_custom_component.common import MockConfigEntry, MockUser
from pytest_homeassistant_custom_component.typing import (
    ClientSessionGenerator,
    MockHAClientWebSocket,
    WebSocketGenerator,
)

from custom_components.panel_assistant import (
    core_http_bindings,
    local_account,
    local_https,
)
from custom_components.panel_assistant.blob import BLOB_PATH, BlobView
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.ha_certificate import (
    _async_configured_chain,
    _async_served_chain,
)
from custom_components.panel_assistant.ha_url import InstanceView
from custom_components.panel_assistant.local_account import async_local_accounts
from custom_components.panel_assistant.subscription_end import ENDED, send_ended
from custom_components.panel_assistant.transport_binding import _may_ask_to_bind
from custom_components.panel_assistant.wake_clips import _sign

from . import core_part

LAN_IP = "192.168.1.2"
LOCAL_HTTPS = "the optional local HTTPS address that panels connect to"
CERTIFICATE = (
    "panels trusting this Home Assistant's own HTTPS certificate, so they cannot"
    " connect when it is self-signed"
)

_BIND = HomeAssistantHTTP.async_bind
_START = HomeAssistantHTTP.start

type StartHttp = Callable[..., Awaitable[int]]
type Connected = tuple[MockHAClientWebSocket, websocket_api.ActiveConnection]


@pytest.fixture
def hass_storage() -> dict[str, Any]:
    """Use Core's real stores: our account code reads the file one of them writes."""
    return {}


# --------------------------------------------------------------------------
# The HTTP server, really listening
# --------------------------------------------------------------------------


@pytest.fixture
def free_port(socket_enabled: None) -> Iterator[Callable[[], int]]:
    """Ports no other process can be given before Core binds them."""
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
def start_http(
    hass: HomeAssistant,
    free_port: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[StartHttp]:
    """Start Core's real HTTP server on a free port."""

    async def start(host: str = "0.0.0.0", lan_ip: str = LAN_IP, **tls: str) -> int:
        monkeypatch.setattr(
            "homeassistant.components.http.async_get_source_ip",
            AsyncMock(return_value=lan_ip),
        )
        port = free_port()
        config = {"http": {"server_host": host, "server_port": port, **tls}}
        assert await async_setup_component(hass, "http", config)
        await hass.async_start()
        await hass.async_block_till_done()
        return port

    # The test plugin replaces both, so that other tests never listen.
    with (
        patch.object(HomeAssistantHTTP, "async_bind", _BIND),
        patch.object(HomeAssistantHTTP, "start", _START),
    ):
        yield start


async def test_running_server(hass: HomeAssistant, start_http: StartHttp) -> None:
    port = await start_http()
    with core_part(
        "homeassistant.components.http.HomeAssistantHTTP._server",
        used_in="core_http_bindings.py",
        owners_lose=f"{LOCAL_HTTPS}, and {CERTIFICATE}",
    ):
        server = core_http_bindings.core_serving_server(hass)
        assert server is not None
        assert core_http_bindings.core_bound_addresses(server, port) == (
            IPv4Address("0.0.0.0"),
        )


async def test_detected_address(hass: HomeAssistant, start_http: StartHttp) -> None:
    await start_http()
    with core_part(
        "homeassistant.components.http.ApiConfig.local_ip and .port (hass.config.api)",
        used_in="core_http_bindings.py and ha_url.py",
        owners_lose="giving a panel this Home Assistant's address during setup",
    ):
        assert core_http_bindings.core_panel_addresses(hass) == (IPv4Address(LAN_IP),)


async def test_second_site_on_the_runner(
    hass: HomeAssistant,
    start_http: StartHttp,
    free_port: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await start_http("127.0.0.1", "127.0.0.1")
    monkeypatch.setattr(local_https, "PORT", free_port())
    # Only loopback is certain to exist here, so it stands in for the LAN.
    monkeypatch.setattr(core_http_bindings, "is_private_panel_address", bool)
    hass.http.register_view(InstanceView("canary"))
    with core_part(
        "homeassistant.components.http.HomeAssistantHTTP.runner",
        used_in="local_https.py",
        owners_lose=LOCAL_HTTPS,
    ):
        await local_https.async_setup_local_https(hass)
        site = local_https.async_local_https(hass)
        assert site is not None
        async with (
            ClientSession() as client,
            client.get(
                site.url + InstanceView.url, ssl=client_context_no_verify()
            ) as response,
        ):
            assert response.status == 200


async def test_served_and_configured_certificate(
    hass: HomeAssistant, start_http: StartHttp, tmp_path: Path
) -> None:
    identity = local_https._new_authority()
    for name, pem in identity.items():
        (tmp_path / name).write_text(pem)
    await start_http(
        "127.0.0.1",
        ssl_certificate=str(tmp_path / "certificate"),
        ssl_key=str(tmp_path / "key"),
    )
    with core_part(
        "homeassistant.components.http.HomeAssistantHTTP.context and .ssl_certificate",
        used_in="ha_certificate.py",
        owners_lose=CERTIFICATE,
    ):
        assert await _async_served_chain(hass) == [identity["certificate"].strip()]
        assert await _async_configured_chain(hass) == [identity["certificate"].strip()]


# --------------------------------------------------------------------------
# What Core puts on an authenticated request
# --------------------------------------------------------------------------


@pytest.fixture
async def claims(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Who Core says is asking, as our file transfer view passes it on."""
    seen: list[dict[str, Any]] = []

    def claim(_token: str, user_id: str, **grant: Any) -> None:
        seen.append({"user_id": user_id, **grant})

    assert await async_setup_component(hass, "http", {})
    hass.http.register_view(BlobView(SimpleNamespace(claim=claim)))
    return seen


async def test_request_user(
    hass_client: ClientSessionGenerator,
    claims: list[dict[str, Any]],
    hass_admin_user: MockUser,
) -> None:
    await (await hass_client()).get(f"{BLOB_PATH}token")
    with core_part(
        'homeassistant.components.http request["hass_user"]',
        used_in="blob.py and browser_delivery.py",
        owners_lose="panel backup and restore, and installing a panel over USB",
    ):
        assert claims[0]["user_id"] == hass_admin_user.id


async def test_request_refresh_token(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    claims: list[dict[str, Any]],
    hass_access_token: str,
) -> None:
    grant = hass.auth.async_validate_access_token(hass_access_token)
    await (await hass_client()).get(f"{BLOB_PATH}token")
    with core_part(
        "homeassistant.components.http.const.KEY_HASS_REFRESH_TOKEN_ID",
        used_in="blob.py",
        owners_lose="backup and restore of a panel that has its own local account",
    ):
        assert grant is not None
        assert claims[0]["refresh_id"] == grant.id


async def test_signed_path(
    hass: HomeAssistant,
    hass_client_no_auth: ClientSessionGenerator,
    claims: list[dict[str, Any]],
    hass_access_token: str,
) -> None:
    grant = hass.auth.async_validate_access_token(hass_access_token)
    assert grant is not None
    client = await hass_client_no_auth()
    with core_part(
        "homeassistant.components.http.auth.async_sign_path",
        used_in="notifications.py and wake_clips.py",
        owners_lose="spoken notifications, and playing or saving wake word recordings",
    ):
        await client.get(_sign(hass, f"{BLOB_PATH}token", grant.id))
        assert claims[0]["refresh_id"] == grant.id


# --------------------------------------------------------------------------
# The sign-in store
# --------------------------------------------------------------------------


async def test_saved_sign_ins(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Our account code reads Core's file: Core has no event for a finished save."""
    # Core saves a second later; a busy test machine must not look like a change.
    monkeypatch.setattr(local_account, "_AUTH_TIMEOUT", 15)
    owner = await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
    setup = await hass.auth.async_create_refresh_token(
        owner, client_id="http://127.0.0.1:8888/"
    )
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    accounts = await async_local_accounts(hass)
    with core_part(
        "homeassistant.auth.auth_store's .storage/auth file",
        used_in="local_account.py",
        owners_lose="giving each panel its own local account in place of the owner's",
    ):
        grant = await accounts.async_prepare(entry.entry_id, setup)
        assert grant is not None
        assert await accounts.async_activate(entry.entry_id, grant.id)
        assert await accounts.async_discard(entry.entry_id)


# --------------------------------------------------------------------------
# The WebSocket connection
# --------------------------------------------------------------------------


@pytest.fixture
async def connected(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator
) -> Connected:
    """A real client, and the connection Core hands to a command."""
    connections: list[websocket_api.ActiveConnection] = []

    @websocket_api.websocket_command({vol.Required("type"): "canary"})
    @callback
    def canary(
        _hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        connections.append(connection)
        connection.send_result(msg["id"])

    client = await hass_ws_client(hass)
    websocket_api.async_register_command(hass, canary)
    await client.send_json_auto_id({"type": "canary"})
    assert (await client.receive_json())["success"]
    return client, connections[0]


async def test_unsubscribe_runs_our_callback_before_the_answer(
    connected: Connected,
) -> None:
    client, connection = connected
    with core_part(
        "homeassistant.components.websocket_api.ActiveConnection.subscriptions"
        " (unsubscribe)",
        used_in="subscription_end.py, embed.py, overview.py and panel_logs.py",
        owners_lose="a sidebar that keeps updating after Home Assistant reconnects",
    ):
        connection.subscriptions[70] = partial(send_ended, connection, 70)
        await client.send_json_auto_id(
            {"type": "unsubscribe_events", "subscription": 70}
        )
        assert (await client.receive_json())["event"] == ENDED
        assert (await client.receive_json())["success"]


async def test_close_runs_every_callback(connected: Connected) -> None:
    client, connection = connected
    with core_part(
        "homeassistant.components.websocket_api.ActiveConnection.subscriptions (close)",
        used_in="transport_sessions.py, ui_relay.py and entity_filter_admin.py",
        owners_lose="seeing that a panel has disconnected",
    ):
        closed = asyncio.Event()
        connection.subscriptions[object()] = closed.set
        await client.close()
        await asyncio.wait_for(closed.wait(), 5)


async def test_connection_refresh_token(
    hass: HomeAssistant, connected: Connected
) -> None:
    with core_part(
        "homeassistant.components.websocket_api.ActiveConnection.refresh_token_id",
        used_in="transport.py, transport_binding.py and embed.py",
        owners_lose="adding a panel by its sign-in, and opening a panel in the sidebar",
    ):
        assert _may_ask_to_bind(hass, connected[1])


async def test_connection_remote(connected: Connected) -> None:
    with core_part(
        "homeassistant.components.websocket_api.ActiveConnection.remote",
        used_in="transport.py",
        owners_lose="finding a panel again after its network address changes",
    ):
        assert connected[1].remote == "127.0.0.1"


async def test_send_event(connected: Connected) -> None:
    client, connection = connected
    with core_part(
        "homeassistant.components.websocket_api.ActiveConnection.send_event",
        used_in="entity_filter_admin.py",
        owners_lose="the entity filter page refreshing when a filter changes",
    ):
        connection.send_event(70, {"type": "invalidate"})
        assert await client.receive_json() == {
            "id": 70,
            "type": "event",
            "event": {"type": "invalidate"},
        }


async def test_binary_handler(connected: Connected) -> None:
    client, connection = connected
    with core_part(
        "homeassistant.components.websocket_api.ActiveConnection"
        ".async_register_binary_handler",
        used_in="voice.py",
        owners_lose="Assist voice control: Home Assistant hears nothing from a panel",
    ):
        heard: asyncio.Queue[bytes] = asyncio.Queue()
        handler_id, unregister = connection.async_register_binary_handler(
            lambda _hass, _connection, data: heard.put_nowait(data)
        )
        await client.send_bytes(bytes([handler_id]) + b"audio")
        assert await asyncio.wait_for(heard.get(), 5) == b"audio"
        unregister()


def test_message_size() -> None:
    with core_part(
        "homeassistant.components.websocket_api.messages.message_to_json_bytes",
        used_in="entity_filter_admin.py and entity_filter_retired_admin.py",
        owners_lose="opening a panel's entity filter",
    ):
        from homeassistant.components.websocket_api.messages import (
            message_to_json_bytes,
        )

        message = websocket_api.result_message(1, {"rows": ["é"]})
        encoded = message_to_json_bytes(message)
        assert isinstance(encoded, bytes)
        assert json.loads(encoded) == message
