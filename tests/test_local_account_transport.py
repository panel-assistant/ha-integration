"""Fresh panel account cutover through Core HTTP and the PA WebSocket."""

import asyncio
import json
from dataclasses import replace
from typing import Any
from unittest.mock import patch

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from homeassistant.auth.const import GROUP_ID_ADMIN
from homeassistant.auth.models import RefreshToken, User
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.blob import async_get_blobs
from custom_components.panel_assistant.const import (
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
)

from . import test_native
from .test_native import panel_patches
from .test_transport import (
    DID,
    OTHER_DID,
    WsClientFactory,
    _hello,
    _issue,
    _send,
)
from .test_transport import forced_socket_cleanup as forced_socket_cleanup
from .test_transport_commands import _result

_CLIENT_ID = "http://panel.local:8888/"


@pytest.fixture
def hass_storage() -> dict[str, Any]:
    return {}


async def _setup(
    hass: HomeAssistant, previous: RefreshToken, did: str, *, fresh: bool = True
) -> MockConfigEntry:
    data: dict[str, Any] = {
        CONF_ADDRESS: f"panel-{did[0]}.local",
        "installation_identity": True,
        CONF_TRANSPORT_USER_ID: previous.user.id,
    }
    if fresh:
        data[CONF_LOCAL_ACCOUNT_SETUP_DID] = did
    entry = MockConfigEntry(domain=DOMAIN, title=f"Panel {did[0]}", data=data)
    entry.add_to_hass(hass)
    with (
        patch.object(
            test_native, "HEALTH", replace(test_native.HEALTH, discovery_id=did)
        ),
        panel_patches(),
    ):
        assert await async_setup_component(hass, DOMAIN, {})
        if entry.state is not ConfigEntryState.LOADED:
            assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id == did
    return entry


async def _exchange(http: Any, refresh: str) -> str | None:
    response = await http.post(
        "/auth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": _CLIENT_ID,
            "refresh_token": refresh,
        },
    )
    body = await response.json()
    if response.status == 400:
        assert body["error"] == "invalid_grant"
        return None
    assert response.status == 200, response
    assert body["token_type"] == "Bearer"
    return body["access_token"]


async def _hello_as(
    client: Any, did: str, *, management: bool = True
) -> dict[str, Any]:
    return await _send(
        client, _hello(did=did, capabilities=["management"] if management else [])
    )


async def _operation(client: Any, op: str) -> dict[str, Any]:
    async with asyncio.timeout(18):
        while True:
            event = (await client.receive_json())["event"]
            if event.get("op") == op:
                return event


def _open(offer: dict[str, Any], bootstrap: str) -> dict[str, str]:
    args = offer["args"]
    info = (
        f"panel-assistant/local-account/v1:{offer['session']}:{args['offer_id']}"
    ).encode()
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(
        bootstrap.encode()
    )
    plaintext = AESGCM(key).decrypt(
        bytes.fromhex(args["nonce"]), bytes.fromhex(args["ciphertext"]), info
    )
    return json.loads(plaintext)


async def _offered(client: Any, previous: RefreshToken, did: str) -> dict[str, Any]:
    hello = await _hello_as(client, did)
    assert (
        hello["success"]
        and hello["result"]["connection"]["user_id"] == previous.user.id
    )
    probe = await _operation(client, "local_account.probe")
    reply = await _send(
        client, _result(probe["session"], probe["command_id"], "applied")
    )
    assert reply["success"]
    offer = await _operation(client, "local_account.offer")
    assert previous.token not in json.dumps(offer)
    return offer


@pytest.mark.usefixtures("forced_socket_cleanup")
async def test_fresh_panels_switch_independently_and_retire_exact_setup_grants(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    hass_owner_user: User,
) -> None:
    assert await async_setup_component(hass, "auth", {})
    owner = hass_owner_user
    old_a = await hass.auth.async_create_refresh_token(owner, _CLIENT_ID)
    old_b = await hass.auth.async_create_refresh_token(owner, _CLIENT_ID)
    browser = await hass.auth.async_create_refresh_token(owner, _CLIENT_ID)
    a = await _setup(hass, old_a, DID)
    b = await _setup(hass, old_b, OTHER_DID)
    http = await hass_client_no_auth()

    async def switch(
        entry: MockConfigEntry, previous: RefreshToken, did: str
    ) -> tuple[str, str]:
        access = await _exchange(http, previous.token)
        assert access is not None
        old_socket = await hass_ws_client(hass, access)
        offer = await _offered(old_socket, previous, did)
        grant = _open(offer, previous.token)
        assert grant["client_id"] == _CLIENT_ID
        assert grant["refresh_token"] not in json.dumps(offer)

        candidate = await _exchange(http, grant["refresh_token"])
        assert candidate is not None
        assert await _exchange(http, previous.token) is not None
        assert entry.data[CONF_TRANSPORT_USER_ID] == owner.id
        # Lose the old socket without acknowledging the offer, as can happen
        # when the panel has committed and is reconnecting with the new grant.
        await old_socket.close()
        browser_access = await _exchange(http, browser.token)
        assert browser_access is not None
        previous_connection = await hass_ws_client(hass, browser_access)
        pending = await _hello_as(previous_connection, did, management=False)
        assert pending["success"]
        new_socket = await hass_ws_client(hass, candidate)
        hello = await _hello_as(new_socket, did)
        assert hello["success"]
        assert hello["result"]["connection"]["user_id"] == grant["user_id"]
        await hass.async_block_till_done()
        assert entry.data[CONF_TRANSPORT_USER_ID] == grant["user_id"]
        assert CONF_LOCAL_ACCOUNT_SETUP_DID not in entry.data
        assert entry.data.get(CONF_LOCAL_ACCOUNT_REFRESH_ID)
        assert await _exchange(http, previous.token) is None
        assert _issue(hass, entry.entry_id) is None
        return candidate, grant["refresh_token"]

    a_access, a_refresh = await switch(a, old_a, DID)
    b_access, b_refresh = await switch(b, old_b, OTHER_DID)
    assert a.data[CONF_TRANSPORT_USER_ID] == b.data[CONF_TRANSPORT_USER_ID]
    assert (
        a.data[CONF_LOCAL_ACCOUNT_REFRESH_ID] != b.data[CONF_LOCAL_ACCOUNT_REFRESH_ID]
    )
    managed = await hass.auth.async_get_user(a.data[CONF_TRANSPORT_USER_ID])
    assert (
        managed is not None
        and managed.local_only
        and not managed.is_admin
        and not managed.is_owner
    )
    assert managed.name == "Panel Assistant"
    assert await _exchange(http, browser.token) is not None

    other_socket = await hass_ws_client(hass, b_access)
    refused = await _hello_as(other_socket, DID)
    assert refused["error"]["code"] == "panel_user_mismatch"
    assert _issue(hass, a.entry_id) is None

    _, blob = await async_get_blobs(hass).async_download(
        a.entry_id, b"data", "text/plain"
    )
    response = await http.get(
        blob["url"], headers={"Authorization": f"Bearer {b_access}"}
    )
    assert response.status == 404
    response = await http.get(
        blob["url"], headers={"Authorization": f"Bearer {a_access}"}
    )
    assert response.status == 200 and await response.read() == b"data"

    assert (await hass.config_entries.async_remove(a.entry_id))[
        "require_restart"
    ] is False
    assert await _exchange(http, a_refresh) is None
    assert await _exchange(http, b_refresh) is not None
    assert (await hass.config_entries.async_remove(b.entry_id))[
        "require_restart"
    ] is False
    assert await _exchange(http, b_refresh) is None
    assert await hass.auth.async_get_user(managed.id) is managed


@pytest.mark.parametrize("old_app", [False, True])
async def test_refused_handoff_keeps_setup_sign_in(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    old_app: bool,
    hass_owner_user: User,
) -> None:
    assert await async_setup_component(hass, "auth", {})
    owner = hass_owner_user
    previous = await hass.auth.async_create_refresh_token(owner, _CLIENT_ID)
    entry = await _setup(hass, previous, DID)
    access = hass.auth.async_create_access_token(previous)
    client = await hass_ws_client(hass, access)
    candidate: str | None = None
    if old_app:
        assert (await _hello_as(client, DID))["success"]
        offer = await _operation(client, "local_account.probe")
    else:
        offer = await _offered(client, previous, DID)
        candidate = _open(offer, previous.token)["refresh_token"]
    reply = await _send(
        client,
        _result(
            offer["session"], offer["command_id"], "refused", code="not_commandable"
        ),
    )
    assert reply["success"]
    await hass.async_block_till_done()
    http = await hass_client_no_auth()
    assert await _exchange(http, previous.token) is not None
    if candidate is not None:
        assert await _exchange(http, candidate) is None
    assert entry.data[CONF_TRANSPORT_USER_ID] == owner.id
    assert CONF_LOCAL_ACCOUNT_SETUP_DID not in entry.data
    assert CONF_LOCAL_ACCOUNT_REFRESH_ID not in entry.data
    assert _issue(hass, entry.entry_id) is None


async def test_existing_panel_receives_no_account_probe(
    hass: HomeAssistant, hass_ws_client: WsClientFactory
) -> None:
    owner = await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
    previous = await hass.auth.async_create_refresh_token(owner, _CLIENT_ID)
    entry = await _setup(hass, previous, DID, fresh=False)
    client = await hass_ws_client(hass, hass.auth.async_create_access_token(previous))
    assert (await _hello_as(client, DID))["success"]
    await hass.async_block_till_done()
    await client.send_json_auto_id({"type": "ping"})
    assert (await client.receive_json())["type"] == "pong"
    assert [user.name for user in await hass.auth.async_get_users()].count(
        "Panel Assistant"
    ) == 0
    assert _issue(hass, entry.entry_id) is None
