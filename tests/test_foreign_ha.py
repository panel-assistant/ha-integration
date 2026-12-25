"""A saved foreign account is an advisory, never permission to move a panel."""

import asyncio
import json
from collections.abc import Generator
from datetime import timedelta
from ipaddress import ip_address
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import psutil
import pytest
from aiohttp import ClientSession, CookieJar, web
from aiohttp.test_utils import TestServer
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import load_der_public_key
from freezegun.api import FrozenDateTimeFactory
from homeassistant import loader
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import instance_id
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import (
    CLIENT_ID,
    MockConfigEntry,
    MockUser,
    async_fire_time_changed,
    async_test_home_assistant,
)
from pytest_socket import socket_allow_hosts
from yarl import URL

from custom_components.panel_assistant import foreign_ha as foreign_ha_module
from custom_components.panel_assistant.client import HaPaneldClient, PanelAddress
from custom_components.panel_assistant.const import CONF_TRANSPORT_USER_ID, DOMAIN
from custom_components.panel_assistant.foreign_ha import (
    async_connected_to_other_ha,
    async_raise_foreign_ha_issue,
)
from custom_components.panel_assistant.ha_url import DATA_INSTANCE_ID
from custom_components.panel_assistant.issue_ids import foreign_ha_issue_id
from custom_components.panel_assistant.status import parse_status_response
from custom_components.panel_assistant.transport_binding import (
    async_raise_binding_issue,
    async_record_binding_request,
)
from tests.test_repair_links import assert_repair_links

from .config_flow_helpers import (
    DISCOVERY_HEALTH,
    DISCOVERY_ID,
    _connect_found,
    _start_step,
    install_network_pin,  # noqa: F401
    install_release_catalog,  # noqa: F401
)
from .patch_bindings import patch_everywhere
from .test_availability import STATUS_ENTITY, _connect, _load
from .test_cannot_reach_home_assistant import (
    SAVED,
    _polls,
    _repairs,
    _status,
    _warnings,
)
from .test_transport import DID, HEALTH, STATUS, _hello, _open, _send

OWN_ID = "1" * 32
OTHER_ID = "2" * 32
PANEL_CONFIG = "http://192.168.1.23:8888/api/v1/config?saved_account=1"
OTHER_ORIGIN = "https://another-ha.example"
IDENTITY = OTHER_ORIGIN + "/api/panel_assistant/instance"
PANEL_CLIENT = "custom_components.panel_assistant.client.HaPaneldClient"


def _config(url=OTHER_ORIGIN, configured=True):
    return {"settings": {"ha_url": url}, "ha_auth": {"configured": configured}}


def _client(hass: HomeAssistant) -> HaPaneldClient:
    hass.data.setdefault(DOMAIN, {})[DATA_INSTANCE_ID] = OWN_ID
    return HaPaneldClient(
        async_get_clientsession(hass), PanelAddress("192.168.1.23", 8888)
    )


@pytest.mark.parametrize(
    ("saved_url", "internal", "external", "identity", "expected"),
    [
        (OTHER_ORIGIN, None, None, OTHER_ID, True),
        ("https://ANOTHER-HA.example:443/", None, None, OTHER_ID, True),
        (OTHER_ORIGIN, None, None, OWN_ID, False),
        (OTHER_ORIGIN, OTHER_ORIGIN, None, OWN_ID, False),
        (OTHER_ORIGIN, None, OTHER_ORIGIN, OWN_ID, False),
        # Matching a configured address is not evidence of matching identity.
        (OTHER_ORIGIN, OTHER_ORIGIN, OTHER_ORIGIN, OTHER_ID, True),
    ],
    ids=[
        "foreign",
        "normalized-origin",
        "own-alias",
        "internal",
        "external",
        "same-address-different-server",
    ],
)
async def test_saved_server_is_compared_by_identity_without_a_write(
    hass: HomeAssistant,
    aioclient_mock,
    saved_url,
    internal,
    external,
    identity,
    expected,
) -> None:
    await hass.config.async_update(internal_url=internal, external_url=external)
    aioclient_mock.get(PANEL_CONFIG, json=_config(saved_url))
    aioclient_mock.get(IDENTITY, json={"instance_id": identity})

    assert await async_connected_to_other_ha(hass, _client(hass)) == (
        OTHER_ORIGIN if expected else None
    )
    assert [request[0] for request in aioclient_mock.mock_calls] == ["GET", "GET"]
    assert (await _client(hass).async_get_configured_ha_url()) == saved_url


async def test_authenticated_local_binding_question_retires_foreign_warning(
    hass: HomeAssistant,
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Study display",
        unique_id=DISCOVERY_ID,
        data={CONF_ADDRESS: "192.168.1.23"},
    )
    entry.add_to_hass(hass)
    assert async_raise_foreign_ha_issue(hass, entry, OTHER_ORIGIN) is True
    registry = ir.async_get(hass)
    assert (
        registry.async_get_issue(DOMAIN, foreign_ha_issue_id(entry.entry_id))
        is not None
    )

    async_raise_binding_issue(hass, entry, "authenticated-local-user")

    assert registry.async_get_issue(DOMAIN, foreign_ha_issue_id(entry.entry_id)) is None
    assert any(
        issue.translation_key == "panel_user_mismatch"
        for issue in registry.issues.values()
    )


async def test_loaded_device_warning_clears_on_session_and_unload(
    hass: HomeAssistant,
    hass_read_only_user,
    hass_ws_client,
    hass_read_only_access_token,
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    assert async_raise_foreign_ha_issue(hass, entry, OTHER_ORIGIN) is True
    await hass.async_block_till_done()
    assert hass.states.get(STATUS_ENTITY).state == "another_home_assistant"

    client = await _connect(hass, hass_ws_client, hass_read_only_access_token, entry)
    await hass.async_block_till_done()
    assert hass.states.get(STATUS_ENTITY).state == "online"
    registry = ir.async_get(hass)
    assert registry.async_get_issue(DOMAIN, foreign_ha_issue_id(entry.entry_id)) is None

    await client.close()
    await hass.async_block_till_done()
    assert hass.states.get(STATUS_ENTITY).state == "online"
    assert registry.async_get_issue(DOMAIN, foreign_ha_issue_id(entry.entry_id)) is None

    assert async_raise_foreign_ha_issue(hass, entry, OTHER_ORIGIN) is True
    await hass.config_entries.async_unload(entry.entry_id)
    assert registry.async_get_issue(DOMAIN, foreign_ha_issue_id(entry.entry_id)) is None


@pytest.mark.parametrize(
    "document",
    [
        {},
        {"settings": {"ha_url": OTHER_ORIGIN}},
        _config(configured=False),
        _config(configured="true"),
        _config(url=None),
        _config(url=""),
        _config(url="ftp://another-ha.example"),
        _config(url="https://user:password@another-ha.example"),
        _config(url=OTHER_ORIGIN + "/dashboard"),
        _config(url=OTHER_ORIGIN + "?token=secret"),
        _config(url="http://127.0.0.1:8123"),
    ],
)
async def test_missing_credentials_or_unusable_address_never_probes_a_server(
    hass: HomeAssistant,
    aioclient_mock,
    document,
) -> None:
    aioclient_mock.get(PANEL_CONFIG, json=document)
    aioclient_mock.get(IDENTITY, json={"instance_id": OTHER_ID})
    assert await async_connected_to_other_ha(hass, _client(hass)) is None
    assert aioclient_mock.call_count == 1


@pytest.mark.parametrize(
    "response",
    [
        {"text": "not json"},
        {"json": []},
        {"json": {}},
        {"json": {"instance_id": None}},
        {"json": {"instance_id": "A" * 32}},
        {"json": {"instance_id": "2" * 31}},
        {"text": '{"instance_id":"' + OTHER_ID + '","padding":"' + "x" * 512 + '"}'},
        {"text": '{"instance_id":"' + OTHER_ID + '","instance_id":"' + OWN_ID + '"}'},
        {"status": 503},
        {"status": 302, "headers": {"Location": "https://redirect.example/probe"}},
        {"exc": TimeoutError()},
    ],
    ids=[
        "invalid-json",
        "array",
        "missing-id",
        "null-id",
        "uppercase-id",
        "short-id",
        "oversized",
        "duplicate-id",
        "unavailable",
        "redirect",
        "timeout",
    ],
)
async def test_unknown_identity_is_silent_and_redirects_are_not_followed(
    hass: HomeAssistant,
    aioclient_mock,
    response,
) -> None:
    aioclient_mock.get(PANEL_CONFIG, json=_config())
    aioclient_mock.get(IDENTITY, **response)
    assert await async_connected_to_other_ha(hass, _client(hass)) is None
    assert aioclient_mock.call_count == 2
    assert not ir.async_get(hass).issues


@pytest.mark.parametrize(
    "response", [{"status": 503}, {"text": "invalid"}, {"exc": TimeoutError()}]
)
async def test_config_failure_is_unknown_not_an_adoption_failure(
    hass: HomeAssistant,
    aioclient_mock,
    response,
) -> None:
    aioclient_mock.get(PANEL_CONFIG, **response)
    assert await async_connected_to_other_ha(hass, _client(hass)) is None
    assert aioclient_mock.call_count == 1


@pytest.mark.parametrize("redirect", [False, True], ids=["direct", "redirect"])
async def test_identity_probe_sends_no_credentials_and_does_not_follow_redirects(
    hass: HomeAssistant,
    socket_enabled: None,
    redirect: bool,
) -> None:
    # A real HTTP peer sees the headers after aiohttp has merged session state.
    # Loopback is rejected by production normalization, so bind a local
    # interface address without performing DNS or contacting another machine.
    host = next(
        address.address
        for addresses in psutil.net_if_addrs().values()
        for address in addresses
        if address.family.name == "AF_INET"
        and not ip_address(address.address).is_loopback
    )
    socket_allow_hosts([host, "127.0.0.1"])
    seen = []
    saved = {}

    async def config(request: web.Request) -> web.Response:
        seen.append((request.method, request.path, dict(request.headers)))
        return web.json_response(saved)

    async def identity(request: web.Request) -> web.Response:
        seen.append((request.method, request.path, dict(request.headers)))
        if redirect and request.path.endswith("/instance"):
            return web.Response(
                status=302, headers={"Location": "/redirected-identity"}
            )
        response = web.json_response({"instance_id": OTHER_ID})
        response.set_cookie("foreign-cookie", "must-not-return")
        return response

    app = web.Application()
    app.router.add_get("/api/v1/config", config)
    app.router.add_get("/api/panel_assistant/instance", identity)
    app.router.add_get("/redirected-identity", identity)
    async with (
        TestServer(app, host=host) as server,
        ClientSession(
            headers={"Authorization": "Bearer panel-only-secret"},
            cookie_jar=CookieJar(unsafe=True),
        ) as panel_session,
    ):
        origin = str(server.make_url("/")).rstrip("/")
        saved.update(_config(origin))
        shared = async_get_clientsession(hass)
        shared.cookie_jar.update_cookies({"core-cookie": "secret"}, URL(origin))
        panel_session.cookie_jar.update_cookies({"panel-cookie": "secret"}, URL(origin))
        hass.data.setdefault(DOMAIN, {})[DATA_INSTANCE_ID] = OWN_ID
        client = HaPaneldClient(panel_session, PanelAddress(host, server.port))

        sessions = []
        create = foreign_ha_module.async_create_clientsession

        def recording(*args, **kwargs):
            sessions.append(create(*args, **kwargs))
            return sessions[-1]

        with (
            patch.object(foreign_ha_module, "async_create_clientsession", recording),
            patch("homeassistant.helpers.frame.report_usage") as report_usage,
        ):
            for _ in range(2):
                assert await async_connected_to_other_ha(hass, client) == (
                    None if redirect else origin
                )

    # Each probe releases its own session; closing one would only report a
    # misuse to Core and leave it open ("Unclosed client session" on production).
    assert len(sessions) == 2
    assert all(session.closed for session in sessions)
    report_usage.assert_not_called()
    probes = [headers for _, path, headers in seen if path.endswith("/instance")]
    assert len(probes) == 2
    config_headers = [headers for _, path, headers in seen if path.endswith("/config")]
    assert all(
        headers["Authorization"] == "Bearer panel-only-secret"
        for headers in config_headers
    )
    assert all("panel-cookie=secret" in headers["Cookie"] for headers in config_headers)
    assert all(
        "Authorization" not in headers and "Cookie" not in headers for headers in probes
    )
    assert all(method == "GET" for method, _, _ in seen)
    assert all(path != "/redirected-identity" for _, path, _ in seen)
    assert saved == _config(origin)


@pytest.mark.parametrize(
    ("response", "warning"),
    [
        ({"json": {"instance_id": OTHER_ID}}, True),
        ({"json": {"instance_id": OWN_ID}}, False),
        ({"status": 503}, False),
    ],
    ids=["foreign-warning", "own-alias", "unavailable-silent"],
)
async def test_adoption_completes_and_links_only_positive_evidence_to_device(
    hass: HomeAssistant,
    aioclient_mock,
    response,
    warning,
) -> None:
    _client(hass)
    aioclient_mock.get(PANEL_CONFIG, json=_config())
    aioclient_mock.get(IDENTITY, **response)
    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            AsyncMock(return_value=DISCOVERY_HEALTH),
        ),
        patch(
            "custom_components.panel_assistant.async_setup_entry",
            AsyncMock(return_value=True),
        ),
        patch(
            "custom_components.panel_assistant.async_unload_entry",
            AsyncMock(return_value=True),
        ),
        patch(
            "custom_components.panel_assistant.ha_url.instance_id.async_get",
            AsyncMock(return_value=OWN_ID),
        ),
    ):
        form = await _start_step(hass, "add_panel")
        _client(hass)
        found = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "192.168.1.23"}
        )
        result = await _connect_found(hass, found)
        await hass.config_entries.async_unload(result["result"].entry_id)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_ADDRESS: "192.168.1.23"}
    entry = result["result"]
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, foreign_ha_issue_id(entry.entry_id)
    )
    if warning:
        assert result["description"] == "another_home_assistant"
        assert issue is not None
        assert issue.translation_key == "another_home_assistant"
        assert_repair_links(issue)
        assert issue.data == {
            "entry_id": entry.entry_id,
            "home_assistant": OTHER_ORIGIN,
        }
        assert issue.is_persistent is False
        assert {"panel": entry.title}.items() <= issue.translation_placeholders.items()
    else:
        assert result.get("description") != "another_home_assistant"
        assert issue is None
    assert all(call[0] == "GET" for call in aioclient_mock.mock_calls)


@pytest.mark.parametrize("local_evidence", ["connected", "binding-request"])
async def test_delayed_adoption_probe_cannot_recreate_warning_after_local_contact(
    hass: HomeAssistant,
    aioclient_mock,
    local_evidence,
) -> None:
    aioclient_mock.get(PANEL_CONFIG, json=_config())
    aioclient_mock.get(IDENTITY, json={"instance_id": OTHER_ID})
    entered = asyncio.Event()
    release = asyncio.Event()
    read_config = HaPaneldClient.async_get_configured_ha_url

    async def delayed_read(client):
        result = await read_config(client)
        entered.set()
        await release.wait()
        return result

    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            AsyncMock(return_value=DISCOVERY_HEALTH),
        ),
        patch(
            "custom_components.panel_assistant.async_setup_entry",
            AsyncMock(return_value=True),
        ),
        patch(
            "custom_components.panel_assistant.async_unload_entry",
            AsyncMock(return_value=True),
        ),
        patch.object(HaPaneldClient, "async_get_configured_ha_url", delayed_read),
    ):
        form = await _start_step(hass, "add_panel")
        _client(hass)
        found = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "192.168.1.23"}
        )
        task = asyncio.create_task(_connect_found(hass, found))
        await asyncio.wait_for(entered.wait(), timeout=2)
        entry = hass.config_entries.async_entries(DOMAIN)[0]
        if local_evidence == "connected":
            entry.runtime_data = SimpleNamespace(
                coordinator=SimpleNamespace(
                    connected=True, async_update_listeners=Mock()
                )
            )
        else:
            async_record_binding_request(hass, DISCOVERY_ID, "local-user")
        release.set()
        result = await task
        await hass.config_entries.async_unload(entry.entry_id)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result.get("description") != "another_home_assistant"
    assert (
        ir.async_get(hass).async_get_issue(DOMAIN, foreign_ha_issue_id(entry.entry_id))
        is None
    )
    assert [request[0] for request in aioclient_mock.mock_calls] == ["GET", "GET"]


async def test_a_panel_that_connected_once_and_then_cannot_is_told_what_to_allow(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    socket_enabled: None,
    caplog: pytest.LogCaptureFixture,
    hass_ws_client: Any,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """After a session drops, a signed account read can name the route to allow."""
    verifier: ec.EllipticCurvePublicKey | None = None
    challenges: set[str] = set()
    issued = 0
    account_targets: list[str] = []
    account_target = "/api/v1/config?saved_account=1"

    def check_proof(request: web.Request) -> None:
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

    async def health(request: web.Request) -> web.Response:
        nonlocal issued
        body = (
            f"ha-paneld 1.1.0-rc1 panel=alpha build=1000 cfg=1a2b3c4d did={DID}"
            " identity=install proto=5-5 pkg=io.panelassistant.android"
        )
        if request.query.get("rest_api_challenge") == "1" and verifier is not None:
            issued += 1
            challenge = f"{issued:064x}"
            challenges.add(challenge)
            body += f" rest_api_challenge={challenge}"
        return web.Response(text=body + "\n")

    async def status(request: web.Request) -> web.Response:
        if verifier is not None:
            check_proof(request)
        return web.json_response(
            {
                "warnings": [],
                "capabilities": [],
                "panel_assistant_transport": {"refusal": "route_unavailable"},
            }
        )

    async def account(request: web.Request) -> web.Response:
        account_targets.append(request.raw_path)
        if request.raw_path != account_target:
            raise web.HTTPNotFound
        check_proof(request)
        return web.json_response(
            {"ha_auth": {"configured": True}, "settings": {"ha_url": SAVED + "/"}}
        )

    app = web.Application()
    app.router.add_get("/api/v1/health", health)
    app.router.add_get("/api/v1/status", status)
    app.router.add_get("/api/v1/config", account)
    async with TestServer(app, host="127.0.0.1") as server:
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="alpha",
            unique_id=DID,
            data={
                CONF_ADDRESS: f"127.0.0.1:{server.port}",
                "installation_identity": True,
                CONF_TRANSPORT_USER_ID: hass_read_only_user.id,
            },
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        client = await hass_ws_client(hass, hass_read_only_access_token)
        response = await _send(
            client,
            _hello(
                capabilities=["management", "rest_api_optional"], rest_api_fallback=1
            ),
        )
        assert response["success"], response
        key = load_der_public_key(
            bytes.fromhex(response["result"]["rest_api_fallback_key"])
        )
        assert isinstance(key, ec.EllipticCurvePublicKey)
        verifier = key
        await hass.async_block_till_done()
        # Let the original grace pass while the pair is connected.
        freezer.tick(timedelta(minutes=5))
        await client.close()
        await hass.async_block_till_done()

        # The account route stays on real TCP. Stub the separate HA identity probe.
        with patch_everywhere(
            "custom_components.panel_assistant.foreign_ha.async_other_ha_serves",
            AsyncMock(return_value=False),
        ):
            coordinator = entry.runtime_data.coordinator
            freezer.tick(timedelta(seconds=90))
            await coordinator.async_refresh()
            assert _repairs(hass, entry) == set()
            assert not account_targets
            freezer.tick(timedelta(seconds=60))
            await coordinator.async_refresh()
            await hass.async_block_till_done()

        assert account_targets == [account_target]
        assert _repairs(hass, entry) == {"cannot_reach_home_assistant"}
        assert _status(hass, entry) == "cannot_reach_home_assistant"
        (warning,) = _warnings(caplog)
        assert "alpha" in warning and SAVED in warning

        client = await hass_ws_client(hass, hass_read_only_access_token)
        await _open(client)
        await hass.async_block_till_done()
        assert _repairs(hass, entry) == set()
        assert _status(hass, entry) == "online"
        await client.close()


@pytest.fixture
def panel_answers_polls() -> Generator[None]:
    """A panel that answers its health and status, and never opens a session."""
    executor = SimpleNamespace(async_reconcile_entry=AsyncMock())
    with (
        patch(f"{PANEL_CLIENT}.async_get_health", AsyncMock(return_value=HEALTH)),
        patch(f"{PANEL_CLIENT}.async_get_status", AsyncMock(return_value=STATUS)),
        patch(
            "custom_components.panel_assistant.async_resume_loaded_install_jobs",
            AsyncMock(return_value=()),
        ),
        patch(
            "custom_components.panel_assistant.async_get_install_executor",
            AsyncMock(return_value=executor),
        ),
    ):
        yield


async def _repairs_page(hass: HomeAssistant, hass_ws_client: Any) -> set[str]:
    """The connection Repairs an administrator sees in Settings > Repairs."""
    user = MockUser(is_owner=True).add_to_hass(hass)
    refresh = await hass.auth.async_create_refresh_token(user, CLIENT_ID)
    client = await hass_ws_client(hass, hass.auth.async_create_access_token(refresh))
    await client.send_json_auto_id({"type": "repairs/list_issues"})
    answer = await client.receive_json()
    assert answer["success"], answer
    await client.close()
    return {
        issue["translation_key"]
        for issue in answer["result"]["issues"]
        if issue["domain"] == DOMAIN
    }


@pytest.mark.parametrize(
    ("signed_in_here", "expected"),
    [(False, "not_signed_in"), (True, "cannot_reach_home_assistant")],
    ids=["then-signed-out", "then-signed-in-here-but-blocked"],
)
@pytest.mark.parametrize(
    "other_ha_answers",
    [False, True],
    ids=["control-no-warning-on-adding", "warned-on-adding"],
)
async def test_restart_does_not_hide_why_a_panel_added_from_another_server_is_offline(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    hass_ws_client: Any,
    aioclient_mock: Any,
    freezer: FrozenDateTimeFactory,
    panel_answers_polls: None,
    other_ha_answers: bool,
    signed_in_here: bool,
    expected: str,
) -> None:
    """Adding the panel warned about the other server; a restart ends that warning.

    The panel is then signed out, or signed in here on a network that stops it
    connecting. The owner must be told that, as for any other panel. The control
    differs only in whether the other server answered when the panel was added.
    """
    aioclient_mock.get(
        PANEL_CONFIG,
        json=_config(),
    )
    aioclient_mock.get(
        IDENTITY,
        **(
            {"json": {"instance_id": OTHER_ID}} if other_ha_answers else {"status": 503}
        ),
    )
    assert await async_setup_component(hass, "repairs", {})
    form = await _start_step(hass, "add_panel")
    found = await hass.config_entries.flow.async_configure(
        form["flow_id"], {CONF_ADDRESS: "192.168.1.23"}
    )
    added = await _connect_found(hass, found)
    await hass.async_block_till_done()
    assert added["type"] is FlowResultType.CREATE_ENTRY
    entry_id = added["result"].entry_id
    warned = {"another_home_assistant"} if other_ha_answers else set()
    assert await _repairs_page(hass, hass_ws_client) == warned

    # Home Assistant stops without unloading its entries, and saves on the way.
    await hass.async_stop(force=True)
    own_id = await instance_id.async_get(hass)

    aioclient_mock.clear_requests()
    aioclient_mock.get(
        PANEL_CONFIG,
        json=_config(SAVED, configured=signed_in_here),
    )
    aioclient_mock.get(
        f"{SAVED}/api/panel_assistant/instance", json={"instance_id": own_id}
    )

    async with async_test_home_assistant(
        config_dir=hass.config.config_dir
    ) as restarted:
        restarted.data.pop(loader.DATA_CUSTOM_COMPONENTS, None)
        # The test Core starts with empty registries; read back what was saved.
        await ir.async_load(restarted)
        await restarted.config_entries.async_initialize()
        assert await async_setup_component(restarted, "repairs", {})
        assert await async_setup_component(restarted, DOMAIN, {})
        await restarted.async_block_till_done()
        entry = restarted.config_entries.async_get_entry(entry_id)
        assert entry is not None and entry.state is ConfigEntryState.LOADED
        try:
            for _ in range(6):
                freezer.tick(timedelta(seconds=31))
                async_fire_time_changed(restarted)
                await restarted.async_block_till_done()

            assert not entry.runtime_data.coordinator.connected
            shown = await _repairs_page(restarted, hass_ws_client)
            assert (_status(restarted, entry), shown) == (expected, {expected})
        finally:
            await restarted.config_entries.async_unload(entry_id)
            await restarted.async_stop(force=True)


HERE = "https://this-ha.example"
CERTIFICATE_REFUSED = parse_status_response(
    json.dumps(
        {
            "warnings": [],
            "capabilities": [],
            "panel_assistant_transport": {
                "phase": "waiting",
                "refusal": "transport_failure",
            },
            "renderer": {
                "mode": "builtin",
                "state": "blocked",
                "outcome": "transport_failed",
                "fault": "tls_trust",
                "fault_detail": "CertificateException",
                "transport": "https",
                "rendered": False,
            },
        }
    )
)


@pytest.mark.parametrize(
    ("added_while_elsewhere", "polls_before_move"),
    [(False, 0), (True, 6), (True, 1)],
    ids=["added-after-move", "moved-after-add", "moved-at-once"],
)
@pytest.mark.parametrize(
    ("configured", "reported", "fault", "repair"),
    [
        (False, STATUS, "not_signed_in", "not_signed_in"),
        (
            True,
            STATUS,
            "cannot_reach_home_assistant",
            "cannot_reach_home_assistant",
        ),
        (
            True,
            CERTIFICATE_REFUSED,
            "certificate_untrusted",
            "ha_certificate_untrusted_owner",
        ),
    ],
    ids=["signed-out", "session-blocked", "certificate-refused"],
)
async def test_a_panel_moved_here_is_told_what_stops_it_now(
    hass: HomeAssistant,
    aioclient_mock: Any,
    freezer: FrozenDateTimeFactory,
    added_while_elsewhere: bool,
    polls_before_move: int,
    configured: bool,
    reported: Any,
    fault: str,
    repair: str,
) -> None:
    """The add-time warning ends once the panel proves it left the other server.

    The owner follows that Repair and saves this Home Assistant's address, but
    the panel's first connection here fails. A panel added after the same move
    is the control: it never had the warning.
    """
    own_id = await instance_id.async_get(hass)

    def panel_saves(url: str, configured: bool) -> None:
        aioclient_mock.clear_requests()
        aioclient_mock.get(PANEL_CONFIG, json=_config(url, configured))
        aioclient_mock.get(IDENTITY, json={"instance_id": OTHER_ID})
        aioclient_mock.get(
            f"{HERE}/api/panel_assistant/instance", json={"instance_id": own_id}
        )

    def told(entry: Any) -> tuple[str, set[str | None]]:
        return _status(hass, entry), {
            issue.translation_key
            for issue in ir.async_get(hass).issues.values()
            if issue.domain == DOMAIN
            and issue.active
            and (issue.data or {}).get("entry_id") == entry.entry_id
        }

    read_status = AsyncMock(return_value=STATUS)
    with (
        patch.object(
            HaPaneldClient, "async_get_health", AsyncMock(return_value=DISCOVERY_HEALTH)
        ),
        patch.object(HaPaneldClient, "async_get_status", read_status),
    ):
        if added_while_elsewhere:
            panel_saves(OTHER_ORIGIN, True)
        else:
            panel_saves(HERE, configured)
            read_status.return_value = reported
        form = await _start_step(hass, "add_panel")
        found = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "192.168.1.23"}
        )
        result = await _connect_found(hass, found)
        assert result["type"] is FlowResultType.CREATE_ENTRY
        entry = result["result"]
        await hass.async_block_till_done()
        await _polls(hass, freezer, polls_before_move or 6)
        if added_while_elsewhere:
            # Right so far: the panel is still signed in to the other server.
            assert told(entry) == ("another_home_assistant", {"another_home_assistant"})

            panel_saves(HERE, configured)
            read_status.return_value = reported
            await _polls(hass, freezer, 6)
            # The panel was asked again and answered with what it now holds.
            assert any(
                str(call[1]) == PANEL_CONFIG for call in aioclient_mock.mock_calls
            )

        assert told(entry) == (fault, {repair})
