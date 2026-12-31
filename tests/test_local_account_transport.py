"""Fresh panel account cutover through Core HTTP and the PA WebSocket."""

import asyncio
import json
from dataclasses import replace
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import load_der_public_key
from homeassistant.auth.auth_store import AuthStore
from homeassistant.auth.const import GROUP_ID_ADMIN
from homeassistant.auth.models import RefreshToken, User
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import local_account
from custom_components.panel_assistant.blob import async_get_blobs
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import (
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
)

from . import test_native
from .test_availability import MOVED, STORED, _health_by_host, _poll
from .test_local_account import _core_saves_soon as _core_saves_soon
from .test_native import panel_patches
from .test_transport import (
    DID,
    OTHER_DID,
    WsClientFactory,
    _hello,
    _issue,
    _issue_id,
    _send,
    _start_fix_flow,
    _submit_fix_flow,
)
from .test_transport import forced_socket_cleanup as forced_socket_cleanup
from .test_transport import repairs as repairs
from .test_transport_commands import _result

_CLIENT_ID = "http://panel.local:8888/"


@pytest.fixture
def hass_storage(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    # Keep Core's real on-disk auth writes, but skip the debounce so a busy
    # executor has the full durability window before the offer is abandoned.
    schedule = AuthStore._async_schedule_save

    def save(store: AuthStore, delay: float = 0) -> None:
        schedule(store, delay)

    monkeypatch.setattr(AuthStore, "_async_schedule_save", save)
    return {}


async def _setup(
    hass: HomeAssistant,
    previous: RefreshToken,
    did: str,
    *,
    fresh: bool = True,
    address: str | None = None,
    legacy_did: str | None = None,
) -> MockConfigEntry:
    data: dict[str, Any] = {
        CONF_ADDRESS: address or f"panel-{did[0]}.local",
        "installation_identity": True,
        CONF_TRANSPORT_USER_ID: previous.user.id,
    }
    if fresh:
        data[CONF_LOCAL_ACCOUNT_SETUP_DID] = did
    entry = MockConfigEntry(domain=DOMAIN, title=f"Panel {did[0]}", data=data)
    entry.add_to_hass(hass)
    with (
        patch.object(
            test_native,
            "HEALTH",
            replace(
                test_native.HEALTH, discovery_id=did, legacy_discovery_id=legacy_did
            ),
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


async def _offered(
    client: Any, previous: RefreshToken, did: str, *, paired: bool = False
) -> tuple[dict[str, Any], dict[str, Any]]:
    hello = await (
        _send(
            client,
            _hello(
                did=did,
                capabilities=["management", "rest_api_optional"],
                rest_api_fallback=1,
            ),
        )
        if paired
        else _hello_as(client, did)
    )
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
    return offer, hello["result"]


@pytest.mark.usefixtures("forced_socket_cleanup")
async def test_fresh_panels_switch_independently_and_revoke_only_managed_grants(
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
        offer, _ = await _offered(old_socket, previous, did)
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
        obsolete_socket = await hass_ws_client(hass, access)
        retired = await _hello_as(obsolete_socket, did, management=False)
        assert retired["error"]["code"] == "panel_user_mismatch"
        assert await _exchange(http, previous.token) is not None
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
    # An inert auth store entry with no enrollment, seeded by the fixture.
    surplus = RefreshToken(
        user=managed,
        client_id=_CLIENT_ID,
        access_token_expiration=timedelta(minutes=5),
        id="fixture-surplus-grant",
        token="fixture",
        jwt_key="fixture",
    )
    managed.refresh_tokens[surplus.id] = surplus
    hass.auth._store._token_id_to_user_id[surplus.id] = managed.id
    assert hass.auth.async_get_refresh_token(surplus.id) is surplus
    assert (await hass.config_entries.async_remove(b.entry_id))[
        "require_restart"
    ] is False
    assert await _exchange(http, b_refresh) is None
    assert hass.auth.async_get_refresh_token(surplus.id) is None
    assert await hass.auth.async_get_user(managed.id) is managed


async def _managed_panel(hass, hass_ws_client, http, owner, did=DID):
    setup = await hass.auth.async_create_refresh_token(owner, _CLIENT_ID)
    entry = await _setup(
        hass,
        setup,
        did,
        address=STORED if did == DID else None,
        legacy_did="c" * 64 if did == DID else None,
    )
    setup_access = await _exchange(http, setup.token)
    assert setup_access is not None
    old_socket = await hass_ws_client(hass, setup_access)
    offer, _ = await _offered(old_socket, setup, did)
    managed = _open(offer, setup.token)["refresh_token"]
    await old_socket.close()
    managed_access = await _exchange(http, managed)
    assert managed_access is not None
    socket = await hass_ws_client(hass, managed_access)
    assert (await _hello_as(socket, did, management=False))["success"]
    await hass.async_block_till_done()
    return entry, setup, managed, socket


@pytest.mark.parametrize("source", ["stored_health", "refused_hello"])
async def test_copied_managed_grant_cannot_adopt_fresh_installation(
    hass, hass_ws_client, hass_client_no_auth, hass_owner_user, source
):
    assert await async_setup_component(hass, "auth", {})
    http = await hass_client_no_auth()
    entry, _setup_grant, managed, socket = await _managed_panel(
        hass, hass_ws_client, http, hass_owner_user
    )
    await socket.close()
    await hass.async_block_till_done()
    original_grant_id = entry.data[CONF_LOCAL_ACCOUNT_REFRESH_ID]
    registry = er.async_get(hass)
    entity = registry.async_get_or_create(
        "switch", DOMAIN, f"{DID}_relay9", config_entry=entry
    )
    clone_health = replace(
        test_native.HEALTH, discovery_id=OTHER_DID, legacy_discovery_id="c" * 64
    )
    if source == "stored_health":
        await _poll(hass, entry, {STORED: clone_health})
        assert not entry.runtime_data.coordinator.last_update_success
    else:
        await _poll(hass, entry, {STORED: CannotConnectError()})
        access = await _exchange(http, managed)
        assert access is not None
        clone = await hass_ws_client(hass, access)
        with patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
            _health_by_host(
                {
                    STORED: CannotConnectError(),
                    MOVED: clone_health,
                    "127.0.0.1": CannotConnectError(),
                }
            ),
        ):
            result = await _send(clone, _hello(did=OTHER_DID, addresses=[MOVED]))
            assert result["error"]["code"] == "unknown_panel"
            await hass.async_block_till_done()

    assert entry.unique_id == DID
    assert entry.data[CONF_ADDRESS] == STORED
    assert entry.data[CONF_LOCAL_ACCOUNT_REFRESH_ID] == original_grant_id
    assert registry.async_get(entity.entity_id).unique_id == entity.unique_id
    assert _issue(hass, entry.entry_id) is None
    assert await _exchange(http, managed) is not None


@pytest.mark.parametrize("live", [False, True], ids=["stale-hello", "live-session"])
async def test_managed_address_recovery_requires_live_authorized_session(
    hass, hass_ws_client, hass_client_no_auth, hass_owner_user, live
):
    assert await async_setup_component(hass, "auth", {})
    http = await hass_client_no_auth()
    entry, _setup_grant, managed, socket = await _managed_panel(
        hass, hass_ws_client, http, hass_owner_user
    )
    access = await _exchange(http, managed)
    assert access is not None
    moved = await hass_ws_client(hass, access)
    response = await _send(moved, _hello(did=DID, addresses=[MOVED]))
    assert response["success"]
    await socket.close()
    await hass.async_block_till_done()
    if not live:
        await moved.close()
        await hass.async_block_till_done()

    await _poll(
        hass,
        entry,
        {
            STORED: CannotConnectError(),
            MOVED: replace(test_native.HEALTH, discovery_id=DID),
            "127.0.0.1": CannotConnectError(),
        },
    )
    assert entry.data[CONF_ADDRESS] == (MOVED if live else STORED)
    assert entry.unique_id == DID


@pytest.mark.usefixtures("repairs")
@pytest.mark.parametrize("activation", ["complete", "active-journal"])
async def test_offline_managed_panel_requires_confirmation_of_restored_setup_grant(
    hass, hass_ws_client, hass_client_no_auth, hass_client, hass_owner_user, activation
):
    assert await async_setup_component(hass, "auth", {})
    http = await hass_client_no_auth()
    entry, setup, managed, socket = await _managed_panel(
        hass, hass_ws_client, http, hass_owner_user
    )
    await socket.close()
    await hass.async_block_till_done()
    if activation == "active-journal":
        # Activation's private journal was saved, but the Core entry write did
        # not survive the restart. Reload the actual journal with pre-bind data.
        data = dict(entry.data)
        data.pop(CONF_LOCAL_ACCOUNT_REFRESH_ID)
        data[CONF_LOCAL_ACCOUNT_SETUP_DID] = DID
        data[CONF_TRANSPORT_USER_ID] = setup.user.id
        hass.config_entries.async_update_entry(entry, data=data)
        hass.data.pop(local_account.DATA_LOCAL_ACCOUNTS)
        await local_account.async_local_accounts(hass)
        stranger = await hass.auth.async_create_refresh_token(setup.user, _CLIENT_ID)
        stranger_access = await _exchange(http, stranger.token)
        stranger_socket = await hass_ws_client(hass, stranger_access)
        rejected = await _hello_as(stranger_socket, DID, management=False)
        assert rejected["error"]["code"] == "panel_user_mismatch"
        assert _issue(hass, entry.entry_id) is None

    access = await _exchange(http, setup.token)
    assert access is not None
    restored = await hass_ws_client(hass, access)
    custody = dict(entry.data)

    refused = await _hello_as(restored, DID, management=False)
    assert refused["error"]["code"] == "panel_user_mismatch"
    assert entry.data == custody
    assert await _exchange(http, managed) is not None

    owner = await hass_client(access)
    status, form = await _start_fix_flow(owner, _issue_id(hass, entry.entry_id))
    assert status == 200
    assert form["step_id"] == (
        "confirm_bind" if activation == "active-journal" else "confirm_rebind"
    )
    result = await _submit_fix_flow(owner, form["flow_id"])
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()

    assert (await _hello_as(restored, DID, management=False))["success"]
    assert entry.unique_id == DID
    assert entry.data[CONF_ADDRESS] == STORED
    assert CONF_LOCAL_ACCOUNT_REFRESH_ID not in entry.data
    assert CONF_LOCAL_ACCOUNT_SETUP_DID not in entry.data
    assert await _exchange(http, managed) is None
    assert await _exchange(http, setup.token) is not None


@pytest.mark.parametrize("older_online", [False, True])
async def test_restored_setup_grant_still_works_for_older_panel_after_cutover(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    hass_owner_user: User,
    older_online: bool,
) -> None:
    assert await async_setup_component(hass, "auth", {})
    shared = await hass.auth.async_create_refresh_token(hass_owner_user, _CLIENT_ID)
    hass.auth.async_set_expiry(shared, enable_expiry=False)
    # After a Core restart, the older entry can be loaded with no remembered
    # session. A fresh panel restored from its backup has the exact same grant.
    older = await _setup(hass, shared, OTHER_DID, fresh=False)
    fresh = await _setup(hass, shared, DID)
    http = await hass_client_no_auth()
    access = await _exchange(http, shared.token)
    assert access is not None
    if older_online:
        older_socket = await hass_ws_client(hass, access)
        assert (await _hello_as(older_socket, OTHER_DID, management=False))["success"]
    old_socket = await hass_ws_client(hass, access)
    offer, _ = await _offered(old_socket, shared, DID)
    grant = _open(offer, shared.token)
    await old_socket.close()
    candidate = await _exchange(http, grant["refresh_token"])
    assert candidate is not None
    new_socket = await hass_ws_client(hass, candidate)
    assert (await _hello_as(new_socket, DID, management=False))["success"]
    await hass.async_block_till_done()
    assert fresh.data[CONF_TRANSPORT_USER_ID] == grant["user_id"]
    assert shared.expire_at is not None

    access = await _exchange(http, shared.token)
    assert access is not None
    older_socket = await hass_ws_client(hass, access)
    assert (await _hello_as(older_socket, OTHER_DID, management=False))["success"]
    assert older.data[CONF_TRANSPORT_USER_ID] == hass_owner_user.id
    refused = await _hello_as(older_socket, DID, management=False)
    assert refused["error"]["code"] == "panel_user_mismatch"
    assert _issue(hass, fresh.entry_id) is None


@pytest.mark.parametrize("previous_pair", [False, True])
async def test_first_managed_hello_can_sign_rest_fallback(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    hass_owner_user: User,
    previous_pair: bool,
) -> None:
    assert await async_setup_component(hass, "auth", {})
    previous = await hass.auth.async_create_refresh_token(hass_owner_user, _CLIENT_ID)
    verifier: ec.EllipticCurvePublicKey | None = None
    challenges: set[str] = set()
    signed_requests: list[str] = []
    issued = 0

    async def health(request: web.Request) -> web.Response:
        nonlocal issued
        body = (
            f"ha-paneld 1.1.0-rc1 panel=alpha build=1000 cfg=1a2b3c4d did={DID}"
            " identity=install proto=5-5 pkg=io.panelassistant.android"
        )
        if request.query.get("rest_api_challenge") == "1":
            issued += 1
            challenge = f"{issued:064x}"
            challenges.add(challenge)
            body += f" rest_api_challenge={challenge}"
        return web.Response(text=body + "\n")

    async def status(request: web.Request) -> web.Response:
        challenge = request.headers.get("X-Panel-REST-Challenge", "")
        if verifier is None or challenge not in challenges:
            raise web.HTTPForbidden
        challenges.remove(challenge)
        try:
            verifier.verify(
                bytes.fromhex(request.headers.get("X-Panel-REST-Proof", "")),
                f"rest-api-v1\n{challenge}\nGET\n{request.raw_path}".encode(),
                ec.ECDSA(hashes.SHA256()),
            )
        except (InvalidSignature, ValueError) as err:
            raise web.HTTPForbidden from err
        signed_requests.append(request.raw_path)
        return web.json_response({"warnings": [], "capabilities": []})

    paired_hello = _hello(
        capabilities=["management", "rest_api_optional"], rest_api_fallback=1
    )
    app = web.Application()
    app.router.add_get("/api/v1/health", health)
    app.router.add_get("/api/v1/status", status)
    async with TestServer(app, host="127.0.0.1") as server:
        entry = await _setup(hass, previous, DID, address=f"127.0.0.1:{server.port}")
        access = hass.auth.async_create_access_token(previous)
        old_socket = await hass_ws_client(hass, access)
        offer, old_hello = await _offered(
            old_socket, previous, DID, paired=previous_pair
        )
        grant = _open(offer, previous.token)
        await old_socket.close()
        http = await hass_client_no_auth()
        candidate = await _exchange(http, grant["refresh_token"])
        assert candidate is not None
        new_socket = await hass_ws_client(hass, candidate)
        hello = await _send(new_socket, paired_hello)
        assert hello["success"]
        key = hello["result"]["rest_api_fallback_key"]
        parsed = load_der_public_key(bytes.fromhex(key))
        assert isinstance(parsed, ec.EllipticCurvePublicKey)
        verifier = parsed
        await hass.async_block_till_done()
        await entry.runtime_data.coordinator.client.async_get_status()
        assert signed_requests == ["/api/v1/status"]
        assert key != old_hello.get("rest_api_fallback_key")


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
        offer, _ = await _offered(client, previous, DID)
        candidate = _open(offer, previous.token)["refresh_token"]
    reply = await _send(
        client,
        _result(
            offer["session"], offer["command_id"], "refused", code="not_commandable"
        ),
    )
    assert reply["success"]
    await hass.async_block_till_done(wait_background_tasks=True)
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


@pytest.mark.usefixtures("forced_socket_cleanup")
@pytest.mark.parametrize("supports_handoff", [False, True])
async def test_setup_sign_in_again_retires_pending_offer(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    hass_owner_user: User,
    supports_handoff: bool,
) -> None:
    assert await async_setup_component(hass, "auth", {})
    previous = await hass.auth.async_create_refresh_token(hass_owner_user, _CLIENT_ID)
    entry = await _setup(hass, previous, DID, address="127.0.0.1:1")
    other = await _setup(hass, previous, OTHER_DID, address="127.0.0.1:2")
    http = await hass_client_no_auth()
    previous_access = hass.auth.async_create_access_token(previous)
    other_socket = await hass_ws_client(hass, previous_access)
    other_offer, _ = await _offered(other_socket, previous, OTHER_DID)
    other_grant = _open(other_offer, previous.token)["refresh_token"]
    await other_socket.close()
    old_socket = await hass_ws_client(hass, previous_access)
    stale_offer, _ = await _offered(old_socket, previous, DID)
    stale_grant = _open(stale_offer, previous.token)["refresh_token"]
    stale_access = await _exchange(http, stale_grant)
    assert stale_access is not None
    stale_socket = await hass_ws_client(hass, stale_access)
    await old_socket.close()

    current = await hass.auth.async_create_refresh_token(hass_owner_user, _CLIENT_ID)
    current_access = await _exchange(http, current.token)
    assert current_access is not None
    current_socket = await hass_ws_client(hass, current_access)
    if supports_handoff:
        offer, _ = await _offered(current_socket, current, DID)
        grant = _open(offer, current.token)
        assert grant["refresh_token"] != stale_grant
        access = await _exchange(http, grant["refresh_token"])
        assert access is not None
        active = await hass_ws_client(hass, access)
        assert (await _hello_as(active, DID, management=False))["success"]
        assert entry.data[CONF_TRANSPORT_USER_ID] == grant["user_id"]
    else:
        assert (await _hello_as(current_socket, DID))["success"]
        probe = await _operation(current_socket, "local_account.probe")
        reply = await _send(
            current_socket,
            _result(
                probe["session"], probe["command_id"], "refused", code="not_commandable"
            ),
        )
        assert reply["success"]
        await hass.async_block_till_done(wait_background_tasks=True)
        assert entry.data[CONF_TRANSPORT_USER_ID] == hass_owner_user.id
        assert CONF_LOCAL_ACCOUNT_REFRESH_ID not in entry.data

    assert CONF_LOCAL_ACCOUNT_SETUP_DID not in entry.data
    assert await _exchange(http, stale_grant) is None
    await stale_socket.receive(timeout=3)
    assert stale_socket.closed
    assert await _exchange(http, previous.token) is not None
    assert await _exchange(http, current.token) is not None
    assert await _exchange(http, other_grant) is not None
    assert other.data[CONF_TRANSPORT_USER_ID] == hass_owner_user.id
    assert _issue(hass, entry.entry_id) is None


def _deleted_issue(hass, entry):
    return ir.async_get(hass).async_get_issue(
        DOMAIN, f"managed_user_deleted_{entry.entry_id}"
    )


@pytest.mark.parametrize("before_start", [True, False])
async def test_managed_user_deleted_without_journal(
    hass, hass_owner_user, before_start
):
    user = await hass.auth.async_create_user("Panel Assistant", local_only=True)
    assert user.id != hass_owner_user.id and not user.is_owner
    if before_start:
        await hass.auth.async_remove_user(user)
        await hass.async_block_till_done()
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Hall",
        unique_id=DID,
        data={
            CONF_ADDRESS: STORED,
            CONF_TRANSPORT_USER_ID: user.id,
            CONF_LOCAL_ACCOUNT_REFRESH_ID: "revoked",
        },
    )
    entry.add_to_hass(hass)
    with panel_patches():
        assert await async_setup_component(hass, DOMAIN, {})
        await hass.async_block_till_done()
    if not before_start:
        assert _deleted_issue(hass, entry) is None
        await hass.auth.async_remove_user(user)
        await hass.async_block_till_done()
    issue = _deleted_issue(hass, entry)
    assert issue is not None and issue.translation_key == "managed_user_deleted"
    assert entry.data[CONF_TRANSPORT_USER_ID] == user.id


@pytest.mark.usefixtures("forced_socket_cleanup")
async def test_new_install_after_shared_user_deleted(
    hass, hass_ws_client, hass_client_no_auth, hass_owner_user
):
    assert await async_setup_component(hass, "auth", {})
    http = await hass_client_no_auth()
    args = hass, hass_ws_client, http, hass_owner_user
    first, _, _, _ = await _managed_panel(*args)
    second, _, _, _ = await _managed_panel(*args, OTHER_DID)
    old = await hass.auth.async_get_user(first.data[CONF_TRANSPORT_USER_ID])
    assert old is not None and second.data[CONF_TRANSPORT_USER_ID] == old.id
    await hass.auth.async_remove_user(old)
    await hass.async_block_till_done()
    assert all(u.name != "Panel Assistant" for u in await hass.auth.async_get_users())

    fresh, _, _, _ = await _managed_panel(*args, "f" * 64)
    assert fresh.data[CONF_TRANSPORT_USER_ID] != old.id
    assert _deleted_issue(hass, fresh) is None
    for entry in (first, second):
        assert entry.data[CONF_TRANSPORT_USER_ID] == old.id
        assert _deleted_issue(hass, entry) is not None
    await hass.config_entries.async_remove(first.entry_id)
    assert _deleted_issue(hass, first) is None
    assert _deleted_issue(hass, second) is not None


@pytest.mark.usefixtures("forced_socket_cleanup")
@pytest.mark.parametrize("panel_online", [True, False])
@pytest.mark.parametrize(
    "cause",
    [
        "user_deleted",
        "user_deactivated",
        "token_revoked_or_expired",
        "older_backup_restored",
    ],
)
async def test_panel_whose_managed_sign_in_is_gone_comes_back_by_signing_in_again(
    hass,
    hass_ws_client,
    hass_client_no_auth,
    hass_client,
    hass_owner_user,
    cause,
    panel_online,
):
    """Home Assistant no longer holds the panel's grant: a new sign-in is the way back.

    After an older backup is restored, the entry names a grant Home Assistant
    still holds while the panel presents a newer one it has never seen.
    """
    assert await async_setup_component(hass, "auth", {})
    http = await hass_client_no_auth()
    entry, _setup_grant, managed, socket = await _managed_panel(
        hass, hass_ws_client, http, hass_owner_user
    )
    if not panel_online:
        await socket.close()
        await hass.async_block_till_done()
    grant = hass.auth.async_get_refresh_token(entry.data[CONF_LOCAL_ACCOUNT_REFRESH_ID])
    assert grant is not None
    if cause == "user_deleted":
        await hass.auth.async_remove_user(grant.user)
    elif cause == "user_deactivated":
        await hass.auth.async_deactivate_user(grant.user)
    elif cause == "token_revoked_or_expired":
        hass.auth.async_remove_refresh_token(grant)
    else:
        managed = "f" * 128
    await hass.async_block_till_done()

    deletion = _deleted_issue(hass, entry)
    if cause == "user_deleted":
        assert deletion is not None
        assert deletion.translation_placeholders["panel"] == "alpha"
    else:
        assert deletion is None

    # The panel stays bound, and its token is refused as one Home Assistant
    # does not hold (`_exchange` checks the 400 `invalid_grant` answer).
    custody = dict(entry.data)
    assert custody[CONF_LOCAL_ACCOUNT_REFRESH_ID] == grant.id
    assert await _exchange(http, managed) is None

    # The owner signs in again at the panel with an ordinary account.
    signed_in = await hass.auth.async_create_refresh_token(hass_owner_user, _CLIENT_ID)
    access = await _exchange(http, signed_in.token)
    assert access is not None
    panel = await hass_ws_client(hass, access)
    refused = await _hello_as(panel, DID, management=False)
    assert refused["error"]["code"] == "panel_user_mismatch"
    assert entry.data == custody
    issue = _issue(hass, entry.entry_id)
    assert issue is not None
    assert issue.translation_placeholders["panel"] == "alpha"

    owner = await hass_client(access)
    status, form = await _start_fix_flow(owner, issue.issue_id)
    assert status == 200
    result = await _submit_fix_flow(owner, form["flow_id"])
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()

    assert (await _hello_as(panel, DID, management=False))["success"]
    assert entry.data[CONF_TRANSPORT_USER_ID] == hass_owner_user.id
    assert _deleted_issue(hass, entry) is None
    assert CONF_LOCAL_ACCOUNT_REFRESH_ID not in entry.data
    assert hass.auth.async_get_refresh_token(grant.id) is None
    assert _issue(hass, entry.entry_id) is None
