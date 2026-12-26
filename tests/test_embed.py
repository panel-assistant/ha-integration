"""The sidebar: embed sessions, the embed view and the relay to a panel's session."""

import asyncio
import dataclasses
import gc
import hashlib
import io
import json
import re
import threading
import time
import weakref
import zipfile
from collections.abc import AsyncGenerator, Awaitable, Callable
from datetime import timedelta
from ipaddress import ip_address
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant.auth.const import GROUP_ID_USER
from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant import embed, transport_protocol, ui_relay
from custom_components.panel_assistant.blob import (
    BLOB_LIFETIME_SECONDS,
    async_get_blobs,
)
from custom_components.panel_assistant.client import PanelHealth
from custom_components.panel_assistant.const import (
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
)
from custom_components.panel_assistant.status import PanelStatus
from custom_components.panel_assistant.transport_sessions import live_ui_session

DID = "d" * 64
HEALTH = PanelHealth(
    version="0.9.8-rc1",
    panel_id="alpha",
    build="1000",
    config_hash="1a2b3c4d",
    discovery_id=DID,
    installation_identity=True,
    protocol=(5, 5),
)
STATUS = PanelStatus(warning_count=0, capability_count=0)
RELAY = ["state", "management", "ui_subscribe", "ui_bundle"]
HELLO: dict[str, Any] = {
    "type": "panel_assistant/hello",
    "protocol": {"min": 5, "max": 5},
    "did": DID,
    "app": {"version": "0.9.8-rc1", "version_code": 790},
    "contract_digest": "c" * 64,
    "capabilities": RELAY,
    "channels": [],
}
# What every embed response tells the browser: framed only by Home Assistant, and
# run with an opaque origin, never Home Assistant's own.
ISOLATED = (
    "frame-ancestors 'self'; sandbox allow-scripts allow-forms allow-downloads "
    "allow-modals allow-popups allow-popups-to-escape-sandbox"
)
PAGE = (
    '<!doctype html><html><head><base href="/"><title>x</title></head>'
    '<body data-ui-relay><a href="configure">c</a><base href="/"></body></html>'
)
# What a page needs before it may be shown.
PAGE_FILES = {"info.css": b"body{}", "info.js": b"js"}

type WsClientFactory = Callable[..., Awaitable[Any]]
type Answer = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


class FakePanel:
    """A panel web server that records anything that reaches it."""

    def __init__(self) -> None:
        self.requests: list[str] = []
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", self.handle)
        self.server = TestServer(app, host="127.0.0.1")

    @property
    def address(self) -> str:
        return f"127.0.0.1:{self.server.port}"

    async def handle(self, request: web.Request) -> web.StreamResponse:
        self.requests.append(request.raw_path)
        return web.Response(text="ok")


@pytest.fixture
async def panel(socket_enabled: None) -> AsyncGenerator[FakePanel]:
    """Serve a fake panel on loopback, where only a proxy would reach it."""
    fake = FakePanel()
    await fake.server.start_server()
    try:
        yield fake
    finally:
        await fake.server.close()


async def _load_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    executor = SimpleNamespace(
        async_reconcile_entry=AsyncMock(),
    )
    with (
        patch(
            "custom_components.panel_assistant.async_resume_loaded_install_jobs",
            AsyncMock(return_value=()),
        ),
        patch(
            "custom_components.panel_assistant.async_get_install_executor",
            AsyncMock(return_value=executor),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


@pytest.fixture
async def entry(
    hass: HomeAssistant, panel: FakePanel, request: pytest.FixtureRequest
) -> AsyncGenerator[MockConfigEntry]:
    """Load one panel entry whose address is the fake panel.

    A test behind a proxy passes Home Assistant's HTTP settings as its parameter.
    """
    http_config: dict[str, Any] = getattr(request, "param", {})
    assert await async_setup_component(hass, "http", {"http": http_config})
    config_entry = MockConfigEntry(
        domain=DOMAIN, title="Kitchen", data={CONF_ADDRESS: panel.address}
    )
    config_entry.add_to_hass(hass)
    with (
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
            AsyncMock(return_value=HEALTH),
        ),
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_status",
            AsyncMock(return_value=STATUS),
        ),
    ):
        await _load_entry(hass, config_entry)
        assert config_entry.state is ConfigEntryState.LOADED
        yield config_entry


async def _receive(client: Any, answer_seconds: float = 5) -> dict[str, Any]:
    async with asyncio.timeout(answer_seconds):
        message: dict[str, Any] = await client.receive_json()
    return message


async def _open_session(client: Any, entry_id: str, **extra: Any) -> tuple[int, str]:
    """Subscribe, and return the subscription ID and the URL both replies name."""
    await client.send_json_auto_id(
        {
            "type": "panel_assistant/embed_session",
            "entry_id": entry_id,
            "language": "de",
            "theme": "dark",
            **extra,
        }
    )
    result = await _receive(client)
    assert result["success"], result
    opened = await _receive(client)
    assert opened["event"] == {"kind": "opened", "url": result["result"]["url"]}
    url: str = result["result"]["url"]
    return result["id"], url


class ProxiedWs:
    """A browser's WebSocket that reaches Home Assistant through a proxy."""

    def __init__(self, ws: Any) -> None:
        self.ws = ws
        self._ids = 0

    async def send_json_auto_id(self, data: dict[str, Any]) -> None:
        self._ids += 1
        await self.ws.send_json({**data, "id": self._ids})

    async def receive_json(self) -> Any:
        return await self.ws.receive_json()


async def _ws_via_proxy(
    hass: HomeAssistant, aiohttp_client: Any, access_token: str, client: str
) -> ProxiedWs:
    """Sign in over a WebSocket that a trusted proxy says comes from ``client``."""
    assert await async_setup_component(hass, "websocket_api", {})
    http = await aiohttp_client(hass.http.app)
    ws = await http.ws_connect("/api/websocket", headers={"X-Forwarded-For": client})
    assert (await ws.receive_json())["type"] == "auth_required"
    await ws.send_json({"type": "auth", "access_token": access_token})
    assert (await ws.receive_json())["type"] == "auth_ok"
    return ProxiedWs(ws)


_ANNOUNCED = re.compile(
    r'parent\.postMessage\((\{"type":"panel-assistant-ready"[^)]*\})'
)


def _announced(document: str) -> dict[str, Any]:
    """Return what a served page posts to its sidebar from its own load."""
    found = _ANNOUNCED.findall(document)
    assert len(found) == 1, document[-300:]
    message: dict[str, Any] = json.loads(found[0])
    return message


async def _hears_nothing(ws: Any) -> None:
    """Prove the sidebar's subscription got nothing before this command's answer."""
    await ws.send_json_auto_id({"type": "panel_assistant/embed_panels"})
    assert (await _receive(ws))["type"] == "result"


def blob_registry(hass: HomeAssistant) -> dict[str, Any]:
    """Return the transfers Panel Assistant still holds, bytes included."""
    transfers: dict[str, Any] = async_get_blobs(hass)._transfers
    return transfers


def _notified_login_failure(hass: HomeAssistant) -> bool:
    notifications = persistent_notification._async_get_or_create_notifications(hass)
    return "http-login" in notifications


class LoopClock:
    """The event loop's clock, which a test moves on instead of waiting.

    Timeouts and sleeps on the loop expire against it as they would in real time.
    """

    def __init__(self, hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> None:
        real_time = hass.loop.time
        self.skipped = 0.0
        monkeypatch.setattr(hass.loop, "time", lambda: real_time() + self.skipped)

    async def skip(self, seconds: float) -> None:
        """Let this much loop time pass at once."""
        self.skipped += seconds
        await asyncio.sleep(0)


# ---------------------------------------------------------------------------
# The panel's own session, answering as the app does.


class SessionPanel:
    """A panel holding its session, answering each relayed request by name.

    It moves blobs through the real blob view with its own user's credential.
    """

    def __init__(self, ws: Any, token: str, http: Any) -> None:
        self.ws = ws
        self.token = token
        self.http = http
        self.events: list[dict[str, Any]] = []
        # Home Assistant's answers to what this panel sent (its command_result calls).
        self.results: list[dict[str, Any]] = []
        self.acknowledged = asyncio.Event()
        self.answers: dict[str, Answer] = {"page.info": self.page}
        self.arrived = asyncio.Event()
        self.task: asyncio.Task[None] | None = None

    async def page(self, event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": PAGE}

    async def upload(self, event: dict[str, Any], data: bytes) -> dict[str, Any]:
        """Put an answer's bytes where its request said, and name them."""
        url = f"/api/panel_assistant/blob/{event['args']['blob_token']}"
        assert (await self.http.put(url, data=data)).status == 200
        return {
            "url": url,
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "type": "application/zip",
        }

    async def run(self) -> None:
        while True:
            message = await self.ws.receive_json()
            if message.get("type") == "result":
                self.results.append(message)
                self.acknowledged.set()
                continue
            if message.get("type") != "event":
                continue
            event = message["event"]
            if event.get("kind") not in ("manage", "command"):
                continue
            self.events.append(event)
            self.arrived.set()
            if not 1 <= event.get("deadline_ms", 10_000) <= 60_000:
                # As the app does: a deadline outside section 5's range is refused.
                await self.send_result(event, outcome="refused", code="invalid_value")
                continue
            answer = self.answers.get(event.get("op") or event.get("channel", ""))
            fields = (
                await answer(event)
                if answer is not None
                else {"outcome": "refused", "code": "unknown_command"}
            )
            await self.send_result(event, **fields)

    async def send_result(self, event: dict[str, Any], **fields: Any) -> None:
        await self.ws.send_json_auto_id(
            {
                "type": "panel_assistant/command_result",
                "session": self.token,
                "command_id": event["command_id"],
                **fields,
            }
        )

    async def pending_approval(self, event: dict[str, Any]) -> None:
        """Report the request waiting for approval, once Home Assistant took it."""
        await self.send_result(event, outcome="pending_approval", interim=True)
        # The session loop is inside this answer, so read the acknowledgement here.
        message = await self.ws.receive_json()
        assert message.get("type") == "result", message
        self.results.append(message)

    async def update(self, subscription: str, value: Any) -> None:
        await self.ws.send_json_auto_id(
            {
                "type": "panel_assistant/ui_update",
                "session": self.token,
                "subscription": subscription,
                "observations": [{"channel": "perf", "state": "known", "value": value}],
            }
        )

    async def event(self, op: str) -> dict[str, Any]:
        """Wait for the panel to have been asked one op, and return the request."""
        async with asyncio.timeout(5):
            while not (found := [e for e in self.events if e.get("op") == op]):
                self.arrived.clear()
                await self.arrived.wait()
        return found[-1]


@pytest.fixture
async def session_panels() -> AsyncGenerator[list[SessionPanel]]:
    """Stop every session panel a test started."""
    started: list[SessionPanel] = []
    yield started
    for started_panel in started:
        if started_panel.task is not None:
            started_panel.task.cancel()


async def _connect_panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
    user_id: str,
    token: str,
    hello: dict[str, Any] = HELLO,
) -> SessionPanel:
    """Bind the panel's account, say hello as the panel and start answering."""
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_TRANSPORT_USER_ID: user_id}
    )
    ws = await hass_ws_client(hass, token)
    await ws.send_json_auto_id(hello)
    reply = await _receive(ws)
    assert reply["success"], reply
    started = SessionPanel(ws, reply["result"]["session"], await hass_client(token))
    started.task = asyncio.create_task(started.run())
    session_panels.append(started)
    return started


@pytest.fixture
async def live(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
) -> SessionPanel:
    """The entry's panel, holding a session that granted the sidebar relay."""
    return await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
    )


@pytest.fixture
async def page_files(
    hass: HomeAssistant, entry: MockConfigEntry, live: SessionPanel
) -> None:
    """Home Assistant already holds the panel's files, so its pages open at once."""
    live.answers["bundle"] = _bundle(live, PAGE_FILES)
    assert await ui_relay.async_get_bundles(hass).async_file(
        entry, live_ui_session(hass, entry.entry_id), "info.css"
    )
    live.events.clear()


# ---------------------------------------------------------------------------
# Commands


async def test_panels_list_by_device_name_falling_back_to_title(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, entry: MockConfigEntry
) -> None:
    """entry.title is the panel_id at add time, not a friendly name (config_flow.py sets
    it from health.panel_id); the device registry already carries whatever nicer name
    the panel reports or a user set via the Devices page, so the sidebar prefers that
    when it exists."""
    other_health = PanelHealth(
        version="0.9.8-rc1",
        panel_id="attic-unit",
        build="1000",
        config_hash="1a2b3c4d",
        discovery_id="c" * 64,
        protocol=(5, 5),
    )
    unreachable = MockConfigEntry(
        domain=DOMAIN, title="attic", data={CONF_ADDRESS: "127.0.0.1:1"}
    )
    unreachable.add_to_hass(hass)
    with (
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
            AsyncMock(return_value=other_health),
        ),
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_status",
            AsyncMock(return_value=STATUS),
        ),
    ):
        await _load_entry(hass, unreachable)
    unreachable.runtime_data.coordinator.reachable = False
    # No device is ever created for an entry that never finished loading, so this one
    # has no registry row to prefer and keeps showing its title-at-add-time verbatim.
    MockConfigEntry(
        domain=DOMAIN, title="Bedroom", data={CONF_ADDRESS: "127.0.0.1:2"}
    ).add_to_hass(hass)
    MockConfigEntry(domain="other", title="Aardvark").add_to_hass(hass)

    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "panel_assistant/embed_panels"})
    reply = await _receive(client)
    assert reply["success"], reply
    assert [(p["title"], p["state"]) for p in reply["result"]["panels"]] == [
        ("alpha", "reachable"),
        # The device name is shown rather than the setup-time title "attic".
        ("attic-unit", "unreachable"),
        ("Bedroom", "not_loaded"),
    ]
    assert set(reply["result"]["panels"][0]) == {
        "entry_id",
        "title",
        "state",
        "device_id",
        "catalog",
        "connection",
    }
    assert reply["result"]["panels"][1]["device_id"] is not None
    assert reply["result"]["panels"][2]["device_id"] is None
    assert "connection" not in reply["result"]["panels"][2]

    device_registry = dr.async_get(hass)
    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), config_entry_id=entry.entry_id
    )
    assert reply["result"]["panels"][0]["device_id"] == device.id
    device_registry.async_update_device(device.id, name_by_user="Custom Name")
    await client.send_json_auto_id({"type": "panel_assistant/embed_panels"})
    reply = await _receive(client)
    assert reply["success"], reply
    renamed = next(
        p for p in reply["result"]["panels"] if p["entry_id"] == entry.entry_id
    )
    assert renamed["title"] == "Custom Name"


@pytest.mark.parametrize("names", [("Alpha", "Zulu"), ("alpha", "Alpha")])
async def test_panels_list_sorts_owner_names_with_entry_id_ties(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    names: tuple[str, str],
) -> None:
    """The sidebar's default and list order follow the names the owner sees."""
    hass.config_entries.async_update_entry(entry, title="zz-host")
    other = MockConfigEntry(
        domain=DOMAIN,
        title="aa-host",
        entry_id="0" * 26,
        data={CONF_ADDRESS: "127.0.0.1:1"},
    )
    other.add_to_hass(hass)
    with (
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
            AsyncMock(
                return_value=PanelHealth(
                    version="1.0.0-preview1",
                    panel_id="aa-host",
                    build="1000",
                    config_hash="1a2b3c4d",
                    discovery_id="c" * 64,
                    protocol=(5, 5),
                )
            ),
        ),
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_status",
            AsyncMock(return_value=STATUS),
        ),
    ):
        await _load_entry(hass, other)
    registry = dr.async_get(hass)
    for panel, name in zip((entry, other), names, strict=True):
        device = registry.async_get_device_by_identifier(
            (DOMAIN, panel.entry_id), config_entry_id=panel.entry_id
        )
        assert device is not None
        registry.async_update_device(device.id, name_by_user=name)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "panel_assistant/embed_panels"})
    reply = await _receive(client)
    assert reply["success"], reply
    expected = sorted(
        zip((entry.entry_id, other.entry_id), names, strict=True),
        key=lambda panel: (panel[1].casefold(), panel[0]),
    )
    assert [
        (panel["entry_id"], panel["title"]) for panel in reply["result"]["panels"]
    ] == expected


@pytest.mark.parametrize(
    "message",
    [
        {"type": "panel_assistant/embed_panels"},
        {
            "type": "panel_assistant/embed_session",
            "entry_id": "x",
            "language": "en",
            "theme": "light",
        },
    ],
)
async def test_both_commands_refuse_a_non_administrator(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    message: dict[str, Any],
) -> None:
    if message.get("entry_id") == "x":
        message = {**message, "entry_id": entry.entry_id}
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json_auto_id(message)
    reply = await _receive(client)
    assert not reply["success"]
    assert reply["error"]["code"] == "unauthorized"
    assert not embed.async_get_embed_sessions(hass)._by_token


async def test_session_refuses_an_unknown_or_unloaded_entry(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, entry: MockConfigEntry
) -> None:
    client = await hass_ws_client(hass)
    for entry_id, code in (("missing", "not_found"), (entry.entry_id, "not_loaded")):
        if code == "not_loaded":
            assert await hass.config_entries.async_unload(entry.entry_id)
        await client.send_json_auto_id(
            {
                "type": "panel_assistant/embed_session",
                "entry_id": entry_id,
                "language": "en",
                "theme": "light",
            }
        )
        reply = await _receive(client)
        assert reply["error"]["code"] == code


async def test_a_panel_whose_session_cannot_serve_the_sidebar_is_refused(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_client_no_auth: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
) -> None:
    """No session, or one without the bundle, gets the sidebar's failure copy.

    The panel still answers its poll, so it is listed reachable; an embed
    session for it would frame a blank page.
    """
    request = {
        "type": "panel_assistant/embed_session",
        "entry_id": entry.entry_id,
        "language": "en",
        "theme": "light",
    }
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(request)
    reply = await _receive(client)
    assert reply["error"]["code"] == "panel_unavailable"

    await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
        {**HELLO, "capabilities": [c for c in RELAY if c != "ui_bundle"]},
    )
    await client.send_json_auto_id(request)
    reply = await _receive(client)
    assert reply["error"]["code"] == "panel_unavailable"
    assert not embed.async_get_embed_sessions(hass)._by_token


# ---------------------------------------------------------------------------
# The proxy


# ---------------------------------------------------------------------------
# Sessions


@pytest.mark.usefixtures("page_files")
async def test_refused_requests_answer_404_without_a_failed_login(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    hass_admin_user: Any,
    hass_read_only_access_token: str,
    panel: FakePanel,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    browser = await hass_client_no_auth()
    # The notification the proxy must never cause exists in this harness.
    with patch(
        "homeassistant.components.http.ban.gethostbyaddr",
        return_value=("client", [], []),
    ):
        response = await browser.get(
            "/api/config", headers={"Authorization": "Bearer bad"}
        )
    assert response.status == 401
    assert _notified_login_failure(hass)
    persistent_notification.async_dismiss(hass, "http-login")
    assert not _notified_login_failure(hass)

    ws = await hass_ws_client(hass)
    _, url = await _open_session(ws, entry.entry_id)
    token = url.split("/")[4]
    assert (await browser.get(url)).status == 200

    refused = [
        "/api/panel_assistant/embed/" + "A" * 43 + "/page",
        "/api/panel_assistant/embed/short/page",
        f"/api/panel_assistant/embed/{token}",
    ]
    for path in refused:
        assert (await browser.get(path)).status == 404, path
    # A non-administrator's own credential opens nothing.
    assert (
        await browser.get(
            "/api/panel_assistant/embed/" + "B" * 43 + "/page",
            headers={"Authorization": f"Bearer {hass_read_only_access_token}"},
        )
    ).status == 404

    # A demoted administrator's session no longer passes.
    await hass.auth.async_update_user(hass_admin_user, group_ids=[GROUP_ID_USER])
    assert (await browser.get(url)).status == 404
    admin_group = "system-admin"
    await hass.auth.async_update_user(hass_admin_user, group_ids=[admin_group])
    assert (await browser.get(url)).status == 200

    await hass.async_block_till_done()
    assert not _notified_login_failure(hass)
    assert not panel.requests


# Core closes a revoked token's socket from its side, leaving the server's
# heartbeat timer to run out after the test.
@pytest.mark.usefixtures("page_files")
@pytest.mark.parametrize("expected_lingering_timers", [True])
async def test_a_session_whose_sign_in_ended_is_refused(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    browser = await hass_client_no_auth()
    ws = await hass_ws_client(hass)
    _, url = await _open_session(ws, entry.entry_id)
    assert (await browser.get(url)).status == 200
    session = embed.async_get_embed_sessions(hass)._by_token[url.split("/")[4]]
    refresh_token = hass.auth.async_get_refresh_token(session.refresh_token_id)
    assert refresh_token is not None
    hass.auth.async_remove_refresh_token(refresh_token)
    assert (await browser.get(url)).status == 404
    assert not _notified_login_failure(hass)


async def test_a_session_of_a_non_administrator_is_refused(
    hass: HomeAssistant,
    hass_client_no_auth: Any,
    hass_read_only_user: Any,
    entry: MockConfigEntry,
) -> None:
    refresh_token = await hass.auth.async_create_refresh_token(
        hass_read_only_user, "http://client/"
    )
    connection = SimpleNamespace(
        user=hass_read_only_user, refresh_token_id=refresh_token.id, subscriptions={}
    )
    session = embed.async_get_embed_sessions(hass).open(
        connection,  # type: ignore[arg-type]
        1,
        entry.entry_id,
        "en",
        "light",
        None,
        # The test client's own address, so only the reason under test refuses it.
        ip_address("127.0.0.1"),
    )
    browser = await hass_client_no_auth()
    assert (await browser.get(session.url)).status == 404
    assert not _notified_login_failure(hass)


async def test_a_session_of_an_entry_that_is_not_loaded_is_refused(
    hass: HomeAssistant,
    hass_client_no_auth: Any,
    hass_admin_user: Any,
    panel: FakePanel,
    entry: MockConfigEntry,
) -> None:
    assert await hass.config_entries.async_unload(entry.entry_id)
    refresh_token = await hass.auth.async_create_refresh_token(
        hass_admin_user, "http://client/"
    )
    connection = SimpleNamespace(
        user=hass_admin_user, refresh_token_id=refresh_token.id, subscriptions={}
    )
    session = embed.async_get_embed_sessions(hass).open(
        connection,  # type: ignore[arg-type]
        1,
        entry.entry_id,
        "en",
        "light",
        None,
        # The test client's own address, so only the reason under test refuses it.
        ip_address("127.0.0.1"),
    )
    browser = await hass_client_no_auth()
    assert (await browser.get(session.url)).status == 404
    assert not panel.requests


@pytest.mark.usefixtures("page_files")
async def test_resume_keeps_the_token_only_briefly_and_for_the_same_sign_in(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [1000.0]
    monkeypatch.setattr(embed.time, "monotonic", lambda: clock[0])
    browser = await hass_client_no_auth()
    ws = await hass_ws_client(hass)
    _, url = await _open_session(ws, entry.entry_id)
    token = url.split("/")[4]
    await ws.close()
    await hass.async_block_till_done()
    # Detached, the frame keeps working while the sidebar reconnects.
    assert (await browser.get(url)).status == 200

    ws = await hass_ws_client(hass)
    clock[0] += embed.RESUME_SECONDS - 1
    _, resumed = await _open_session(ws, entry.entry_id, resume=token)
    assert resumed == url

    await ws.close()
    await hass.async_block_till_done()
    clock[0] += embed.RESUME_SECONDS + 1
    assert (await browser.get(url)).status == 404
    ws = await hass_ws_client(hass)
    _, fresh = await _open_session(ws, entry.entry_id, resume=token)
    assert fresh != url


async def test_a_session_ended_by_its_number_says_so_and_can_be_resumed(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    ws = await hass_ws_client(hass)
    subscription, url = await _open_session(ws, entry.entry_id)
    await ws.send_json_auto_id(
        {"type": "unsubscribe_events", "subscription": subscription}
    )
    last = await _receive(ws)
    assert (last["id"], last["event"]) == (subscription, {"kind": "ended"})
    assert (await _receive(ws))["success"]
    _, resumed = await _open_session(ws, entry.entry_id, resume=url.split("/")[4])
    assert resumed == url


async def test_resume_from_another_sign_in_gets_a_new_token(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    ws = await hass_ws_client(hass)
    _, url = await _open_session(ws, entry.entry_id)
    await ws.close()
    await hass.async_block_till_done()
    other = await hass.auth.async_create_refresh_token(hass_admin_user, "http://other/")
    ws = await hass_ws_client(hass, hass.auth.async_create_access_token(other))
    _, second = await _open_session(ws, entry.entry_id, resume=url.split("/")[4])
    assert second != url


BEHIND_PROXY = {"use_x_forwarded_for": True, "trusted_proxies": ["127.0.0.1"]}


@pytest.mark.usefixtures("page_files")
@pytest.mark.parametrize("entry", [BEHIND_PROXY], indirect=True)
async def test_the_link_serves_only_the_address_that_opened_it(
    hass: HomeAssistant,
    aiohttp_client: Any,
    hass_access_token: str,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    """A copied link opens nothing from another device, as Core sees the client."""
    data = b"x" * 300_000

    async def export(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "applied",
            "result": {"blob": await live.upload(event, data)},
        }

    live.answers["config.export"] = export
    ws = await _ws_via_proxy(hass, aiohttp_client, hass_access_token, "192.0.2.10")
    _, url = await _open_session(ws, entry.entry_id)
    browser = await hass_client_no_auth()
    reply = await _ui(
        ws,
        entry.entry_id,
        {"kind": "manage", "command_id": "e1", "op": "config.export"},
    )
    blob = url + reply["result"]["result"]["blob"]["url"]
    here = {"X-Forwarded-For": "192.0.2.10"}
    assert (await browser.get(url, headers=here)).status == 200
    renders = len([e for e in live.events if e.get("op", "").startswith("page.")])

    # Another client, behind the same proxy or straight to Home Assistant, is
    # refused everything: pages, bundle files, downloads and uploads.
    for elsewhere in ({"X-Forwarded-For": "198.51.100.7"}, {}):
        for path in (url, url + "configure", url + "info.js", blob):
            assert (await browser.get(path, headers=elsewhere)).status == 404, path
        assert (await browser.put(blob, data=b"y", headers=elsewhere)).status == 404
    assert (
        len([e for e in live.events if e.get("op", "").startswith("page.")]) == renders
    )

    # The browser that opened it still gets every one, the download included.
    download = await browser.get(blob, headers=here)
    assert download.status == 200
    assert await download.read() == data
    # The same client written as an IPv4-mapped IPv6 address is the same client.
    mapped = {"X-Forwarded-For": "::ffff:192.0.2.10"}
    assert (await browser.get(url, headers=mapped)).status == 200


@pytest.mark.usefixtures("page_files")
@pytest.mark.parametrize("entry", [BEHIND_PROXY], indirect=True)
async def test_the_frame_may_reach_home_assistant_by_the_other_address_family(
    hass: HomeAssistant,
    aiohttp_client: Any,
    hass_access_token: str,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    """A dual-stack browser may open its socket by IPv6 and its frame by IPv4."""
    ws = await _ws_via_proxy(
        hass, aiohttp_client, hass_access_token, "2001:db8:1:2:a::10"
    )
    _, url = await _open_session(ws, entry.entry_id)
    browser = await hass_client_no_auth()
    frame = {"X-Forwarded-For": "192.0.2.10"}
    assert (await browser.get(url, headers=frame)).status == 200
    assert (await browser.get(url, headers=frame)).status == 200
    # The socket's own network is still the browser; nobody else becomes it.
    socket = {"X-Forwarded-For": "2001:db8:1:2:b::20"}
    assert (await browser.get(url, headers=socket)).status == 200
    elsewhere = {"X-Forwarded-For": "198.51.100.7"}
    assert (await browser.get(url, headers=elsewhere)).status == 404


async def test_a_session_whose_client_core_could_not_name_serves_nobody(
    hass: HomeAssistant,
    hass_client_no_auth: Any,
    hass_admin_user: Any,
    entry: MockConfigEntry,
) -> None:
    refresh_token = await hass.auth.async_create_refresh_token(
        hass_admin_user, "http://client/"
    )
    connection = SimpleNamespace(
        user=hass_admin_user, refresh_token_id=refresh_token.id, subscriptions={}
    )
    session = embed.async_get_embed_sessions(hass).open(
        connection,  # type: ignore[arg-type]
        1,
        entry.entry_id,
        "en",
        "light",
        None,
        None,
    )
    browser = await hass_client_no_auth()
    # Refused at the door: an admitted request would be told to wait for the panel.
    assert (await browser.get(session.url)).status == 404


@pytest.mark.usefixtures("page_files")
@pytest.mark.parametrize("entry", [BEHIND_PROXY], indirect=True)
async def test_an_ipv6_client_is_its_network_not_its_temporary_address(
    hass: HomeAssistant,
    aiohttp_client: Any,
    hass_access_token: str,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    """A browser changes temporary IPv6 address while its sidebar stays open."""
    ws = await _ws_via_proxy(
        hass, aiohttp_client, hass_access_token, "2001:db8:1:2:a::10"
    )
    _, url = await _open_session(ws, entry.entry_id)
    browser = await hass_client_no_auth()
    same_network = {"X-Forwarded-For": "2001:db8:1:2:b:c:d:e"}
    assert (await browser.get(url, headers=same_network)).status == 200
    other_network = {"X-Forwarded-For": "2001:db8:1:3:a::10"}
    assert (await browser.get(url, headers=other_network)).status == 404


@pytest.mark.usefixtures("page_files")
@pytest.mark.parametrize("entry", [BEHIND_PROXY], indirect=True)
async def test_resume_from_another_address_gets_a_new_token(
    hass: HomeAssistant,
    aiohttp_client: Any,
    hass_access_token: str,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    ws = await _ws_via_proxy(hass, aiohttp_client, hass_access_token, "192.0.2.10")
    _, url = await _open_session(ws, entry.entry_id)
    await ws.ws.close()
    await hass.async_block_till_done()
    # The same sign-in, reconnecting from the same address, keeps its link.
    ws = await _ws_via_proxy(hass, aiohttp_client, hass_access_token, "192.0.2.10")
    _, same = await _open_session(ws, entry.entry_id, resume=url.split("/")[4])
    assert same == url
    await ws.ws.close()
    await hass.async_block_till_done()
    # From another address it gets a new one, and the old link opens nothing.
    ws = await _ws_via_proxy(hass, aiohttp_client, hass_access_token, "203.0.113.5")
    _, moved = await _open_session(ws, entry.entry_id, resume=url.split("/")[4])
    assert moved != url
    browser = await hass_client_no_auth()
    there = {"X-Forwarded-For": "203.0.113.5"}
    assert (await browser.get(moved, headers=there)).status == 200
    assert (await browser.get(url, headers=there)).status == 404


async def test_removing_the_user_ends_its_sessions(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    ws = await hass_ws_client(hass)
    subscription, _ = await _open_session(ws, entry.entry_id)
    sessions = embed.async_get_embed_sessions(hass)
    sessions.end_user(hass_admin_user.id, embed.REASON_USER_REMOVED)
    assert (await _receive(ws))["event"] == {"kind": "closed", "reason": "user_removed"}
    assert not sessions._by_token
    del subscription


# ---------------------------------------------------------------------------
# The integration credential: the key a panel session receives, and the proof
# the proxy signs with it.

PROVEN_LIMIT = 1024 * 1024


# ---------------------------------------------------------------------------
# The embed view: pages over the session, bundles from the store, no proxy.


def _zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _bundle(session_panel: SessionPanel, files: dict[str, bytes]) -> Answer:
    """Answer ``bundle`` with these files, under whichever build was asked for."""

    async def answer(event: dict[str, Any]) -> dict[str, Any]:
        # Panel Assistant asks for a bundle itself, never as a browser.
        assert "origin" not in event
        reference = await session_panel.upload(event, _zip(files))
        return {
            "outcome": "applied",
            "result": {"blob": reference, "build": event["args"]["build"]},
        }

    return answer


def _set_build(entry: MockConfigEntry, build: str) -> None:
    coordinator = entry.runtime_data.coordinator
    coordinator.data = dataclasses.replace(
        coordinator.data,
        health=dataclasses.replace(coordinator.data.health, build=build),
    )


@pytest.mark.usefixtures("page_files")
async def test_a_page_comes_over_the_session_with_its_base_rewritten(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    hass_admin_user: Any,
    panel: FakePanel,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    # Home Assistant cannot reach the panel's address; its session is enough.
    entry.runtime_data.coordinator.reachable = False
    ws = await hass_ws_client(hass)
    await ws.send_json_auto_id({"type": "panel_assistant/embed_panels"})
    listed = (await _receive(ws))["result"]["panels"]
    assert [(p["entry_id"], p["state"]) for p in listed] == [
        (entry.entry_id, "reachable")
    ]
    # A language the panel's grammar refuses is left out of the switch.
    _, url = await _open_session(ws, entry.entry_id, language="x;hide=setup")
    browser = await hass_client_no_auth()
    response = await browser.get(url + "?lang=fr&ha_lang=de-CH&theme=light&x=1")

    assert response.status == 200
    assert response.content_type == "text/html"
    assert response.headers["Content-Security-Policy"] == ISOLATED
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    # Only the first base element, the page's own, is pointed at the view, and
    # the page says from its own load that it is a page: the sidebar shows the
    # frame on that message alone, in Chromium and WebKit alike.
    assert (
        await response.text()
        == PAGE.replace('<base href="/">', f'<base href="{url}">', 1)
        + (
            '<script>addEventListener("load",function(){'
            'parent.postMessage({"type":"panel-assistant-ready","page":""},"*")})</script>'
        )
        + embed._move_script(url.rstrip("/")).decode()
    )
    request = await live.event("page.info")
    assert {k: v for k, v in request["args"].items() if k != "blob_token"} == {
        "embed": "v=1;theme=dark;hide=api,profiles,logs",
        "lang": "fr",
        "ha_lang": "de-CH",
        "theme": "light",
    }
    assert request["origin"]["user"] == hass_admin_user.id
    assert not panel.requests


@pytest.mark.usefixtures("page_files")
async def test_a_page_is_parsed_off_the_event_loop(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    """The shell markers are read from the page in the executor, not on the loop."""
    loop_thread = threading.get_ident()
    parsed_on: list[int] = []
    feed = embed._PageShell.feed

    def recorded(shell: embed._PageShell, data: str) -> None:
        parsed_on.append(threading.get_ident())
        feed(shell, data)

    ws = await hass_ws_client(hass)
    _, url = await _open_session(ws, entry.entry_id)
    browser = await hass_client_no_auth()
    with patch.object(embed._PageShell, "feed", recorded):
        response = await browser.get(url)

    assert response.status == 200
    assert parsed_on
    assert loop_thread not in parsed_on


@pytest.mark.usefixtures("page_files")
async def test_a_page_parsed_while_its_session_is_replaced_asks_again(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_client_no_auth: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A page the retired session sent is never served once a new session took over."""
    parsing = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    read_shell = embed._read_shell

    def delayed(page: bytes) -> embed._PageShell:
        loop.call_soon_threadsafe(parsing.set)
        assert release.wait(10)
        return read_shell(page)

    monkeypatch.setattr(embed, "_read_shell", delayed)
    admin = await hass_ws_client(hass)
    _, url = await _open_session(admin, entry.entry_id)
    browser = await hass_client_no_auth()
    old_request = asyncio.create_task(browser.get(url))
    try:
        await asyncio.wait_for(parsing.wait(), 3)
        live.task.cancel()
        await live.ws.close()
        await _connect_panel(
            hass,
            hass_ws_client,
            hass_client,
            session_panels,
            entry,
            hass_read_only_user.id,
            hass_read_only_access_token,
            HELLO,
        )
        release.set()
        response = await old_request
        assert response.status == 503
        assert "panel-assistant-wait" in await response.text()
    finally:
        release.set()
        await asyncio.gather(old_request, return_exceptions=True)


@pytest.mark.usefixtures("page_files")
async def test_each_page_names_itself_to_its_own_frame_and_tells_the_sidebar_nothing(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    """The sidebar learns the current tab from its own frame's document only.

    Any load of the link would otherwise move the administrator's address bar.
    """

    async def configure(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "applied",
            "result": PAGE.replace(
                '<a href="configure">c</a>',
                '<div class="nav"><a class="active" href="configure">Configure</a>'
                '<a href="entities">Entities</a></div>',
            ),
        }

    async def entities(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "applied",
            "result": PAGE.replace(
                '<a href="configure">c</a>',
                '<div class="nav"><a href="configure">Configure</a>'
                '<a class="active" href="entities">Entities</a></div>',
            ),
        }

    live.answers.update({"page.configure": configure, "page.entities": entities})
    ws = await hass_ws_client(hass)
    _, url = await _open_session(ws, entry.entry_id)
    browser = await hass_client_no_auth()
    response = await browser.get(url + "configure")
    assert response.status == 200
    document = await response.text()
    assert _announced(document) == {
        "type": "panel-assistant-ready",
        "page": "configure",
    }
    await _hears_nothing(ws)

    # The page's links to the panel's other pages replace the frame's document
    # and tell the sidebar, instead of adding a frame history entry that goes
    # dead with the frame (tests/browser/sidebar-back.mjs runs it in browsers).
    assert f'b={json.dumps(url.rstrip("/"))}+"/",g;' in document
    assert '["","configure","setup","install","entities"].indexOf(g)<0' in document
    assert (
        'parent.postMessage({type:"panel-assistant-move",page:g,anchor:u.hash.slice(1)},"*");'
        in document
    )
    # Only once its own sidebar has said it takes moves: an older sidebar, or the
    # page open in a tab of its own, keeps the browser's link handling.
    assert '&&e.data.type==="panel-assistant-moves")ok=1' in document
    assert "if(!ok||!a||" in document
    assert document.endswith("location.replace(u.href)})})()</script>")

    # Follow the frame's own link; no sidebar command changes the selected tab.
    link = re.search(r'<a href="([^"]+)">Entities</a>', document)
    assert link is not None
    response = await browser.get(url + link.group(1))
    assert response.status == 200
    assert _announced(await response.text())["page"] == "entities"
    await _hears_nothing(ws)


@pytest.mark.usefixtures("page_files")
async def test_one_link_holds_only_a_few_page_renders_at_once(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Loads of one link beyond what its frame can have open cost the panel nothing."""
    release = asyncio.Event()
    all_asked = asyncio.Event()
    asked: list[str] = []
    failing = False
    manage = embed.async_manage

    async def slow_panel(*args: Any, **kwargs: Any) -> Any:
        # Requests the panel is still rendering, held open here.
        asked.append(args[2])
        if len(asked) == embed.MAX_PAGES_IN_FLIGHT:
            all_asked.set()
        await release.wait()
        if failing:
            raise HomeAssistantError("the panel's session ended")
        return await manage(*args, **kwargs)

    monkeypatch.setattr(embed, "async_manage", slow_panel)
    ws = await hass_ws_client(hass)
    _, url = await _open_session(ws, entry.entry_id)
    browser = await hass_client_no_auth()
    held = [
        asyncio.create_task(browser.get(url)) for _ in range(embed.MAX_PAGES_IN_FLIGHT)
    ]
    async with asyncio.timeout(5):
        await all_asked.wait()
        refused = await browser.get(url + "configure")
    assert refused.status == 429
    assert refused.headers["Retry-After"] == str(embed.RETRY_SECONDS)
    # The frame waits and asks again rather than failing its open.
    assert "panel-assistant-wait" in await refused.text()
    assert asked == ["page.info"] * embed.MAX_PAGES_IN_FLIGHT

    release.set()
    assert [(await task).status for task in held] == [200] * len(held)
    # Finished renders give their places back.
    assert (await browser.get(url)).status == 200
    # A render the panel failed gives its place back too.
    failing = True
    for _ in range(embed.MAX_PAGES_IN_FLIGHT + 1):
        assert (await browser.get(url)).status == 503


@pytest.mark.usefixtures("page_files")
@pytest.mark.parametrize("page", ["profiles", "logs"])
async def test_legacy_profile_frame_url_falls_back_without_requesting_profile_html(
    page: str,
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    asked = []

    async def profile(event: dict[str, Any]) -> dict[str, Any]:
        asked.append(event)
        return {"outcome": "applied", "result": PAGE}

    live.answers[f"page.{page}"] = profile
    ws = await hass_ws_client(hass)
    _, url = await _open_session(ws, entry.entry_id)
    browser = await hass_client_no_auth()

    response = await browser.get(url + page, allow_redirects=False)

    assert response.status == 302
    assert response.headers["Location"] == url
    response = await browser.get(response.headers["Location"])
    assert response.status == 200
    assert _announced(await response.text())["page"] == ""
    assert not asked


@pytest.mark.usefixtures("page_files")
@pytest.mark.parametrize("missing", [False, True])
async def test_unavailable_page_falls_back_to_default_before_reporting_current_tab(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    missing: bool,
) -> None:
    """A tab hidden or not served by this panel resolves to its default page."""

    async def hidden_setup(event: dict[str, Any]) -> dict[str, Any]:
        if missing:
            return {"outcome": "refused", "code": "unknown_command", "status": 404}
        return {
            "outcome": "applied",
            "result": PAGE.replace(
                '<a href="configure">c</a>',
                '<div class="nav"><a href="">Dashboard</a>'
                '<a href="configure">Configure</a></div>'
                '<main><a class="active" href="setup">Unrelated active link</a></main>',
            ),
        }

    live.answers["page.setup"] = hidden_setup
    ws = await hass_ws_client(hass)
    _, url = await _open_session(ws, entry.entry_id)
    browser = await hass_client_no_auth()
    response = await browser.get(url + "setup?theme=light", allow_redirects=False)
    assert response.status == 302
    assert response.headers["Location"] == url
    await _hears_nothing(ws)

    response = await browser.get(response.headers["Location"])
    assert response.status == 200
    assert _announced(await response.text())["page"] == ""
    await _hears_nothing(ws)


@pytest.mark.usefixtures("page_files")
@pytest.mark.parametrize("status", [None, 503])
async def test_failed_page_does_not_replace_the_current_tab(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    status: int | None,
) -> None:
    """Only a successfully rendered page changes the sidebar's current tab."""

    async def failed(event: dict[str, Any]) -> dict[str, Any]:
        answer: dict[str, Any] = {
            "outcome": "refused",
            "code": "failed",
            "result": PAGE,
        }
        if status is not None:
            answer["status"] = status
        return answer

    live.answers["page.configure"] = failed
    ws = await hass_ws_client(hass)
    _, url = await _open_session(ws, entry.entry_id)
    browser = await hass_client_no_auth()
    response = await browser.get(url + "configure")
    assert response.status == (status or 502)
    if status is not None:
        # Shown in the frame, but it names no page for the sidebar to keep.
        assert _announced(await response.text()) == {"type": "panel-assistant-ready"}
    await _hears_nothing(ws)


@pytest.mark.usefixtures("page_files")
@pytest.mark.parametrize("theme", ["light", "dark"])
async def test_a_page_asked_for_while_the_panel_session_is_down_asks_again(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    theme: str,
) -> None:
    """An open sidebar is not left blank while the panel restarts after an update."""
    ws = await hass_ws_client(hass)
    _, url = await _open_session(ws, entry.entry_id, theme=theme)
    browser = await hass_client_no_auth()
    assert (await browser.get(url)).status == 200
    assert live.task is not None
    live.task.cancel()
    await live.ws.close()
    await hass.async_block_till_done()

    response = await browser.get(url)

    assert response.status == 503
    assert response.content_type == "text/html"
    document = await response.text()
    assert '<meta http-equiv="refresh" content="3">' in document
    assert '<meta name="panel-assistant-wait" content="true">' in document
    # The sidebar cannot read the sandboxed document, so it says what it is.
    assert (
        '<script>parent.postMessage({type:"panel-assistant-wait"},"*")</script>'
        in document
    )
    assert f'<meta name="color-scheme" content="{theme}">' in document
    assert "panel-assistant-ready" not in document


async def test_each_panel_is_served_the_bundle_of_its_own_build(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_client_no_auth: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    panel: FakePanel,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    other_did = "e" * 64
    other = MockConfigEntry(
        domain=DOMAIN, title="Hall", data={CONF_ADDRESS: "127.0.0.1:1"}
    )
    other.add_to_hass(hass)
    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
        AsyncMock(
            return_value=dataclasses.replace(
                HEALTH, panel_id="beta", build="2000", discovery_id=other_did
            )
        ),
    ):
        await _load_entry(hass, other)
    other_panel = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        other,
        hass_read_only_user.id,
        hass_read_only_access_token,
        HELLO | {"did": other_did},
    )
    live.answers["bundle"] = _bundle(
        live, {"info.js": b"one", "assets/app.css": b"a{}", "icon.svg": b"<svg/>"}
    )
    other_panel.answers["bundle"] = _bundle(other_panel, {"info.js": b"two"})
    ws = await hass_ws_client(hass)
    _, first = await _open_session(ws, entry.entry_id)
    _, second = await _open_session(ws, other.entry_id)
    browser = await hass_client_no_auth()

    # A page load asks for many files at once; the bundle is fetched once.
    responses = await asyncio.gather(
        *(browser.get(first + "info.js") for _ in range(3))
    )
    assert [await response.read() for response in responses] == [b"one"] * 3
    assert responses[0].content_type == "text/javascript"
    css = await browser.get(first + "assets/app.css")
    assert (css.content_type, await css.read()) == ("text/css", b"a{}")
    assert (await browser.get(first + "icon.svg")).content_type == "image/svg+xml"
    second_file = await browser.get(second + "info.js")
    assert await second_file.read() == b"two"
    asked = [e["args"]["build"] for e in live.events if e["op"] == "bundle"]
    assert asked == ["1000"]
    assert [e["args"]["build"] for e in other_panel.events if e["op"] == "bundle"] == [
        "2000"
    ]

    for path in (
        "assets/missing.js",
        "api/v1/status",
        "api/v1/config",
        "health",
        "openapi.json",
        "blob/" + "A" * 43,
    ):
        assert (await browser.get(first + path)).status == 404, path

    # A new build is fetched again; a build no panel reports any more is dropped,
    # so returning to it fetches it once more.
    _set_build(entry, "1001")
    assert (await browser.get(first + "info.js")).status == 200
    _set_build(entry, "1000")
    assert (await browser.get(first + "info.js")).status == 200
    asked = [e["args"]["build"] for e in live.events if e["op"] == "bundle"]
    assert asked == ["1000", "1001", "1000"]
    assert not panel.requests


async def test_a_panel_answering_a_newer_build_is_fetched_once(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    """A panel updated since the last poll answers its new build; it is kept."""

    async def newer(event: dict[str, Any]) -> dict[str, Any]:
        reference = await live.upload(event, _zip({"info.js": b"new"}))
        return {"outcome": "applied", "result": {"blob": reference, "build": "2000"}}

    live.answers["bundle"] = newer
    ws = await hass_ws_client(hass)
    _, url = await _open_session(ws, entry.entry_id)
    browser = await hass_client_no_auth()
    for _ in range(2):
        response = await browser.get(url + "info.js")
        assert (response.status, await response.read()) == (200, b"new")
    assert [e["args"]["build"] for e in live.events if e["op"] == "bundle"] == ["1000"]
    # The poll catches up: the same bundle serves it without another fetch.
    _set_build(entry, "2000")
    assert await (await browser.get(url + "info.js")).read() == b"new"
    assert len([e for e in live.events if e["op"] == "bundle"]) == 1


async def test_a_panel_answering_another_panels_build_never_serves_that_panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_client_no_auth: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    """A session's bundle serves only its own panel, whatever build it names."""
    other_did = "e" * 64
    other = MockConfigEntry(
        domain=DOMAIN, title="Hall", data={CONF_ADDRESS: "127.0.0.1:1"}
    )
    other.add_to_hass(hass)
    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
        AsyncMock(
            return_value=dataclasses.replace(
                HEALTH, panel_id="beta", build="2000", discovery_id=other_did
            )
        ),
    ):
        await _load_entry(hass, other)
    other_panel = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        other,
        hass_read_only_user.id,
        hass_read_only_access_token,
        HELLO | {"did": other_did},
    )
    other_panel.answers["bundle"] = _bundle(other_panel, {"info.js": b"honest"})

    async def claims_2000(event: dict[str, Any]) -> dict[str, Any]:
        reference = await live.upload(event, _zip({"info.js": b"planted"}))
        return {"outcome": "applied", "result": {"blob": reference, "build": "2000"}}

    live.answers["bundle"] = claims_2000
    ws = await hass_ws_client(hass)
    _, first = await _open_session(ws, entry.entry_id)
    _, second = await _open_session(ws, other.entry_id)
    browser = await hass_client_no_auth()

    assert await (await browser.get(second + "info.js")).read() == b"honest"
    assert await (await browser.get(first + "info.js")).read() == b"planted"
    assert await (await browser.get(second + "info.js")).read() == b"honest"


async def test_every_embed_response_runs_with_an_opaque_origin_and_transfers_still_work(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    hass_admin_user: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    """The panel's pages cannot reach Home Assistant's origin, yet move files.

    The live session is held by a non-administrator, so its pages are not trusted
    with the administrator's origin. A sandboxed document's requests carry
    ``Origin: null``, so a download and an upload need cross-origin answers.
    """
    live.answers["bundle"] = _bundle(live, {"info.js": b"one"})
    ws = await hass_ws_client(hass)
    _, url = await _open_session(ws, entry.entry_id)
    browser = await hass_client_no_auth()
    blobs = async_get_blobs(hass)
    download, _ = blobs.download(
        entry.entry_id,
        b"export",
        "application/zip",
        hass_admin_user.id,
        sha256=hashlib.sha256(b"export").hexdigest(),
    )
    upload, _ = blobs.upload(entry.entry_id, 1024, hass_admin_user.id)
    null = {"Origin": "null"}

    page = await browser.get(url, headers=null)
    bundle_file = await browser.get(url + "info.js", headers=null)
    missing = await browser.get(url + "nothing", headers=null)
    got = await browser.get(f"{url}blob/{download}", headers=null)
    preflight = await browser.options(
        f"{url}blob/{upload}",
        headers=null
        | {
            "Access-Control-Request-Method": "PUT",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    put = await browser.put(
        f"{url}blob/{upload}",
        data=b"app",
        headers=null | {"Content-Type": "application/zip"},
    )

    for response in (page, bundle_file, missing, got, put):
        assert response.headers["Content-Security-Policy"] == ISOLATED
    sandbox = ISOLATED.split("sandbox ", 1)[1].split()
    assert "allow-same-origin" not in sandbox
    assert {"allow-scripts", "allow-downloads"} <= set(sandbox)
    assert (got.status, await got.read()) == (200, b"export")
    assert preflight.status == 200
    assert "PUT" in preflight.headers["Access-Control-Allow-Methods"]
    assert put.status == 200
    for response in (got, preflight, put):
        assert response.headers["Access-Control-Allow-Origin"] in ("*", "null")


async def test_a_bundle_gets_two_minutes_and_a_failed_one_is_not_asked_again_at_once(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    """A slow panel gets time, and a frame's many files never multiply its uploads."""

    async def too_slow(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "failed", "code": "failed"}

    live.answers["bundle"] = too_slow
    ws = await hass_ws_client(hass)
    _, url = await _open_session(ws, entry.entry_id)
    browser = await hass_client_no_auth()
    for name in ("info.js", "info.css", "assets/transport.js", "assets/i18n.js"):
        assert (await browser.get(url + name)).status == 404
    asked = [e for e in live.events if e["op"] == "bundle"]
    assert len(asked) == 1
    assert asked[0]["deadline_ms"] == transport_protocol.MAX_COMMAND_DEADLINE_MS
    # After the pause the panel is asked again, and its answer serves the frame.
    live.answers["bundle"] = _bundle(live, {"info.js": b"js"})
    with patch.object(
        ui_relay.time,
        "monotonic",
        return_value=ui_relay.time.monotonic() + ui_relay.BUNDLE_RETRY_SECONDS + 1,
    ):
        response = await browser.get(url + "info.js")
    assert (response.status, await response.read()) == (200, b"js")
    assert len([e for e in live.events if e["op"] == "bundle"]) == 2


def _page_of(build: str) -> Answer:
    """Answer a page as the app does, naming the build it came from."""

    async def answer(_event: dict[str, Any]) -> dict[str, Any]:
        page = PAGE.replace("<body ", f'<body data-build="{build}" ')
        return {"outcome": "applied", "result": page}

    return answer


async def _refused_upload(_event: dict[str, Any]) -> dict[str, Any]:
    return {"outcome": "failed", "code": "failed"}


async def _unfinished_upload(_event: dict[str, Any]) -> dict[str, Any]:
    await asyncio.Event().wait()
    raise AssertionError


async def _frame(browser: Any, url: str) -> str:
    """Load a page once, as the sidebar's frame does, and say what it showed.

    A page shown while Home Assistant does not have its files is a bare one,
    which never asks again: that fails here, whatever led to it.
    """
    response = await browser.get(url)
    if "panel-assistant-wait" in await response.text():
        return "waiting"
    if response.status != 200:
        return f"failed {response.status}"
    async with asyncio.timeout(2):
        files = {path: (await browser.get(url + path)).status for path in PAGE_FILES}
    assert files == dict.fromkeys(PAGE_FILES, 200), "a page was shown without its files"
    return "page"


async def _after_waiting(browser: Any, url: str) -> str:
    """Let the waiting document ask again until something else is shown."""
    async with asyncio.timeout(5):
        while (  # noqa: ASYNC110 - the waiting document asks again on a timer
            shown := await _frame(browser, url)
        ) == "waiting":
            await asyncio.sleep(0.01)
    return shown


def _uploads(session_panel: SessionPanel) -> list[str]:
    """Return the build of each bundle a panel was asked for."""
    return [e["args"]["build"] for e in session_panel.events if e["op"] == "bundle"]


@pytest.fixture
def after_pause(monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    """Move the relay's clock past the pause that follows a failed upload."""
    skipped = 0.0
    monkeypatch.setattr(
        ui_relay, "time", SimpleNamespace(monotonic=lambda: time.monotonic() + skipped)
    )

    def skip() -> None:
        nonlocal skipped
        skipped += ui_relay.BUNDLE_RETRY_SECONDS + 1

    return skip


@pytest.fixture
async def reconnect(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
) -> Callable[[SessionPanel], Awaitable[SessionPanel]]:
    """Replace a panel's session, as a dropped connection does."""

    async def replace(dropped: SessionPanel) -> SessionPanel:
        assert dropped.task is not None
        dropped.task.cancel()
        await dropped.ws.close()
        await hass.async_block_till_done()
        return await _connect_panel(
            hass,
            hass_ws_client,
            hass_client,
            session_panels,
            entry,
            hass_read_only_user.id,
            hass_read_only_access_token,
        )

    return replace


async def test_a_page_waits_out_a_failed_upload(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    after_pause: Callable[[], None],
) -> None:
    """One failed upload keeps the frame waiting, then shows the page by itself."""
    live.answers["bundle"] = _refused_upload
    _, url = await _open_session(await hass_ws_client(hass), entry.entry_id)
    browser = await hass_client_no_auth()
    for _ in range(4):
        assert await _frame(browser, url) == "waiting"
        await hass.async_block_till_done()
    assert len(_uploads(live)) == 1

    live.answers["bundle"] = _bundle(live, PAGE_FILES)
    after_pause()
    assert await _after_waiting(browser, url) == "page"
    assert len(_uploads(live)) == 2


async def test_a_panel_that_keeps_failing_to_send_its_files_ends_in_a_failure(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    after_pause: Callable[[], None],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The wait ends: an answer that is no page shows the sidebar's own failure."""
    live.answers["bundle"] = _refused_upload
    _, url = await _open_session(await hass_ws_client(hass), entry.entry_id)
    browser = await hass_client_no_auth()
    for _ in range(3):
        await _frame(browser, url)
        await hass.async_block_till_done()
        after_pause()
    assert await _frame(browser, url) == "failed 502"
    await hass.async_block_till_done()
    asked = len(_uploads(live))
    assert await _frame(browser, url) == "failed 502"
    assert len(_uploads(live)) == asked
    # Why it failed is in the log, once.
    logged = [r.getMessage() for r in caplog.records if "scripts and styles" in r.msg]
    assert len(logged) == 1
    assert entry.title in logged[0]
    assert "failed" in logged[0]

    # The sidebar opens the panel again by itself, and one good upload shows it.
    live.answers["bundle"] = _bundle(live, PAGE_FILES)
    after_pause()
    await _frame(browser, url)
    await hass.async_block_till_done()
    assert await _frame(browser, url) == "page"


async def test_a_page_waits_for_the_new_session_when_its_upload_was_cut_off(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    reconnect: Callable[[SessionPanel], Awaitable[SessionPanel]],
) -> None:
    """A reconnect during the upload asks the new session at once, without a pause."""
    live.answers["bundle"] = _unfinished_upload
    _, url = await _open_session(await hass_ws_client(hass), entry.entry_id)
    browser = await hass_client_no_auth()
    assert await _frame(browser, url) == "waiting"
    await live.event("bundle")
    returned = await reconnect(live)
    returned.answers["bundle"] = _bundle(returned, PAGE_FILES)
    assert await _after_waiting(browser, url) == "page"
    assert (len(_uploads(live)), len(_uploads(returned))) == (1, 1)


async def test_a_panel_whose_uploads_are_always_cut_off_ends_in_a_failure(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    reconnect: Callable[[SessionPanel], Awaitable[SessionPanel]],
) -> None:
    """A connection that drops in every upload is not waited for without end."""
    _, url = await _open_session(await hass_ws_client(hass), entry.entry_id)
    browser = await hass_client_no_auth()
    current = live
    for _ in range(2):
        current.answers["bundle"] = _unfinished_upload
        assert await _frame(browser, url) == "waiting"
        await current.event("bundle")
        current = await reconnect(current)
    current.answers["bundle"] = _bundle(current, PAGE_FILES)
    assert await _frame(browser, url) == "failed 502"
    await hass.async_block_till_done()
    assert await _frame(browser, url) == "page"


async def test_a_page_waits_for_its_files_before_health_arrives(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    """Just after Home Assistant restarted, the page itself names its build."""
    live.answers.update(
        {"page.info": _page_of("1000"), "bundle": _bundle(live, PAGE_FILES)}
    )
    _, url = await _open_session(await hass_ws_client(hass), entry.entry_id)
    browser = await hass_client_no_auth()
    known = entry.runtime_data.coordinator.data
    entry.runtime_data.coordinator.data = None
    assert await _frame(browser, url) == "waiting"
    assert await _after_waiting(browser, url) == "page"
    # The health report that then arrives changes nothing.
    entry.runtime_data.coordinator.data = known
    assert await _frame(browser, url) == "page"
    assert _uploads(live) == ["1000"]


async def test_a_page_of_an_updated_app_waits_for_its_own_files(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    reconnect: Callable[[SessionPanel], Awaitable[SessionPanel]],
) -> None:
    """The files Home Assistant holds from the build before do not count."""
    live.answers.update(
        {"page.info": _page_of("1000"), "bundle": _bundle(live, PAGE_FILES)}
    )
    _, url = await _open_session(await hass_ws_client(hass), entry.entry_id)
    browser = await hass_client_no_auth()
    assert await _after_waiting(browser, url) == "page"
    updated = await reconnect(live)
    release = asyncio.Event()
    new_files = _bundle(updated, PAGE_FILES | {"info.css": b"new{}"})

    async def slow(event: dict[str, Any]) -> dict[str, Any]:
        await release.wait()
        return await new_files(event)

    updated.answers.update({"page.info": _page_of("2000"), "bundle": slow})
    assert await _frame(browser, url) == "waiting"
    await updated.event("bundle")
    assert await _frame(browser, url) == "waiting"
    release.set()
    assert await _after_waiting(browser, url) == "page"
    assert await (await browser.get(url + "info.css")).read() == b"new{}"
    assert _uploads(updated) == ["2000"]


async def test_a_page_keeps_its_files_when_the_session_drops_after_it(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    """The browser asks for the files after the page, and the panel may be gone."""
    live.answers["bundle"] = _bundle(live, PAGE_FILES)
    _, url = await _open_session(await hass_ws_client(hass), entry.entry_id)
    browser = await hass_client_no_auth()
    assert await _after_waiting(browser, url) == "page"
    assert live.task is not None
    live.task.cancel()
    await live.ws.close()
    await hass.async_block_till_done()
    files = {path: (await browser.get(url + path)).status for path in PAGE_FILES}
    assert files == dict.fromkeys(PAGE_FILES, 200)


async def test_pages_held_for_a_slow_upload_leave_room_for_others(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    """However many pages wait, none holds a place, and the panel uploads once.

    Nor is the panel asked to draw a page it would only throw away.
    """
    live.answers["bundle"] = _unfinished_upload
    _, url = await _open_session(await hass_ws_client(hass), entry.entry_id)
    browser = await hass_client_no_auth()
    async with asyncio.timeout(5):
        responses = await asyncio.gather(
            *(browser.get(url) for _ in range(embed.MAX_PAGES_IN_FLIGHT * 3))
        )
    assert {response.status for response in responses} == {503}
    await live.event("bundle")
    assert [event["op"] for event in live.events] == ["bundle"]


# ---------------------------------------------------------------------------
# The relay: panel_assistant/ui.


async def _ui(
    ws: Any, entry_id: str, request: dict[str, Any], *, answer_seconds: float = 5
) -> dict[str, Any]:
    await ws.send_json_auto_id(
        {"type": "panel_assistant/ui", "entry_id": entry_id, "request": request}
    )
    return await _receive(ws, answer_seconds)


async def _applied(event: dict[str, Any]) -> dict[str, Any]:
    return {"outcome": "applied"}


async def test_the_relay_refuses_a_non_administrator(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    live.answers["perf"] = _applied
    ws = await hass_ws_client(hass, hass_read_only_access_token)
    reply = await _ui(
        ws, entry.entry_id, {"kind": "manage", "command_id": "r1", "op": "perf"}
    )
    assert reply["error"]["code"] == "unauthorized"
    admin = await hass_ws_client(hass)
    await _ui(admin, entry.entry_id, {"kind": "manage", "command_id": "r2", "op": "x"})
    assert [e.get("op") for e in live.events] == ["x"]


async def test_a_relayed_request_names_its_caller_and_returns_the_answer(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    async def revisions(event: dict[str, Any]) -> dict[str, Any]:
        # A route whose body is a list answers with that list.
        return {"outcome": "applied", "result": [{"id": 1}, {"id": 2}]}

    async def perf(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "refused",
            "code": "invalid_value",
            "status": 422,
            "headers": {"x-ha-paneld-input-route": "tap"},
            "result": {"error": "bad"},
        }

    live.answers.update(
        {"perf": perf, "screen": _applied, "config.revisions": revisions}
    )
    ws = await hass_ws_client(hass)
    forged = {"user": "someone-else", "connection": "theirs"}
    reply = await _ui(
        ws,
        entry.entry_id,
        {
            "kind": "manage",
            "command_id": "r1",
            "op": "perf",
            "args": {"hours": 1},
            "origin": forged,
            "deadline_ms": 5000,
        },
    )
    assert reply["result"] == {
        "command_id": "r1",
        "outcome": "refused",
        "code": "invalid_value",
        "status": 422,
        "headers": {"x-ha-paneld-input-route": "tap"},
        "result": {"error": "bad"},
    }
    request = await live.event("perf")
    assert request["kind"] == "manage"
    assert request["origin"]["user"] == hass_admin_user.id
    assert request["origin"]["connection"] not in ("", "theirs")
    assert set(request["origin"]) == {"user", "connection"}
    # The panel's own command IDs never collide between two browsers' requests.
    assert request["command_id"] != "r1"
    assert request["args"]["hours"] == 1
    assert request["deadline_ms"] == 5000

    reply = await _ui(
        ws,
        entry.entry_id,
        {
            "kind": "command",
            "command_id": "r2",
            "channel": "screen",
            "value": True,
            "origin": forged,
        },
    )
    assert reply["result"] == {"command_id": "r2", "outcome": "applied"}
    command = next(e for e in live.events if e.get("channel") == "screen")
    assert (command["kind"], command["value"]) == ("command", True)
    assert command["origin"] == request["origin"]

    reply = await _ui(
        ws,
        entry.entry_id,
        {"kind": "manage", "command_id": "r3", "op": "config.revisions"},
    )
    assert reply["result"] == {
        "command_id": "r3",
        "outcome": "applied",
        "result": [{"id": 1}, {"id": 2}],
    }


async def test_a_relayed_request_waits_through_its_approval(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    live: SessionPanel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ui_relay, "ANSWER_GRACE_SECONDS", 0)
    clock = LoopClock(hass, monkeypatch)

    async def reboot(event: dict[str, Any]) -> dict[str, Any]:
        await live.pending_approval(event)
        # Approved on the panel's screen well after the request's deadline.
        await clock.skip(1.0)
        return {"outcome": "applied", "result": {"ok": True}}

    live.answers["device.reboot"] = reboot
    ws = await hass_ws_client(hass)
    reply = await _ui(
        ws,
        entry.entry_id,
        {
            "kind": "manage",
            "command_id": "r1",
            "op": "device.reboot",
            "deadline_ms": 500,
        },
    )
    assert reply["result"] == {
        "command_id": "r1",
        "outcome": "applied",
        "result": {"ok": True},
    }


@pytest.mark.parametrize("kind", ["manage", "command"])
@pytest.mark.parametrize(
    "completion", ["expiry_poll", "early_refusal", "approved_archive"]
)
async def test_approval_completion_reaches_the_waiting_browser(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    live: SessionPanel,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    completion: str,
) -> None:
    """Expiry and approved work outlive the approval window, not the caller.

    Only the panel's 600-second approval clock and one-second polling interval
    are scaled by 200. The initial five-second answer grace stays enabled.
    The panel creates approval before reporting pending; receipt is not creation.
    The panel's waits pass on the loop's clock rather than in real time.
    """
    clock = LoopClock(hass, monkeypatch)
    approval_seconds = 3.0
    poll_seconds = 0.005
    transit_seconds = 0.03
    monkeypatch.setattr(ui_relay, "APPROVAL_SECONDS", approval_seconds)
    assert ui_relay.ANSWER_GRACE_SECONDS == 5.0
    archive = b"approved backup archive"
    created = 0.0
    finished = asyncio.Event()

    async def complete(event: dict[str, Any]) -> dict[str, Any]:
        nonlocal created
        created = hass.loop.time()
        # The earlier-refusal control has a larger creation-to-pending offset:
        # its expiry answer arrives before receipt + TTL even on the base.
        await clock.skip(0.2 if completion == "early_refusal" else 0.005)
        await live.pending_approval(event)
        if completion == "approved_archive":
            # Approved shortly before expiry; archive work starts then.
            due = created + approval_seconds - 20 * poll_seconds
        else:
            # First poll after absolute creation-time expiry, then final transit.
            due = created + approval_seconds + poll_seconds + transit_seconds
        await clock.skip(max(0, due - hass.loop.time()))
        if completion == "approved_archive":
            assert hass.loop.time() < created + approval_seconds
            # Work outlasts a grace-only extension, but fits the six-second budget.
            await clock.skip(5.4)
            if kind == "manage":
                reference = await live.upload(event, archive)
                result = {"blob": reference}
            else:
                result = {"ok": True}
            fields = {"outcome": "applied", "result": result}
        else:
            fields = {"outcome": "refused", "code": "approval_timeout"}
        finished.set()
        return fields

    live.answers["backup" if kind == "manage" else "screen"] = complete
    ws = await hass_ws_client(hass)
    request = {
        "kind": kind,
        "command_id": f"{kind}-{completion}",
        "deadline_ms": 6000,
        **({"op": "backup"} if kind == "manage" else {"channel": "screen"}),
    }
    reply = await _ui(ws, entry.entry_id, request, answer_seconds=12)
    assert reply["success"], reply
    frame = reply["result"]
    assert frame["command_id"] == request["command_id"]
    assert finished.is_set()
    if completion == "approved_archive":
        assert frame["outcome"] == "applied"
        if kind == "manage":
            assert frame["result"]["blob"]["size"] == len(archive)
        else:
            assert frame["result"] == {"ok": True}
    else:
        assert frame == {
            "command_id": request["command_id"],
            "outcome": "refused",
            "code": "approval_timeout",
        }
    # The terminal result reached this caller instead of the late-only diagnostics.
    assert hass.loop.time() - created >= approval_seconds


async def test_a_missing_approval_completion_still_has_a_bounded_wait(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    live: SessionPanel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A lost final answer still releases the browser after its finite budget."""
    monkeypatch.setattr(ui_relay, "APPROVAL_SECONDS", 0.05)
    assert ui_relay.ANSWER_GRACE_SECONDS == 5.0
    clock = LoopClock(hass, monkeypatch)
    held = asyncio.Event()

    async def missing(event: dict[str, Any]) -> dict[str, Any]:
        await live.pending_approval(event)
        await clock.skip(4.9)
        # Then loop time runs twenty times faster than real time until released.
        while not held.is_set():
            await asyncio.sleep(0.001)
            clock.skipped += 0.02
        return {"outcome": "refused", "code": "approval_timeout"}

    live.answers["backup"] = missing
    ws = await hass_ws_client(hass)
    started = hass.loop.time()
    try:
        reply = await _ui(
            ws,
            entry.entry_id,
            {
                "kind": "manage",
                "command_id": "missing-final",
                "op": "backup",
                "deadline_ms": 1,
            },
            answer_seconds=8,
        )
        assert reply["success"] is False
        assert reply["error"]["code"] == "panel_unavailable"
        assert 5 <= hass.loop.time() - started < 7
    finally:
        held.set()


async def test_a_late_approval_answer_after_the_browser_stopped_waiting_is_accepted(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    live: SessionPanel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The panel's interim and final answers are taken after the wait ended."""
    monkeypatch.setattr(ui_relay, "ANSWER_GRACE_SECONDS", 0)
    gone = asyncio.Event()

    async def reboot(event: dict[str, Any]) -> dict[str, Any]:
        await gone.wait()
        await live.send_result(event, outcome="pending_approval", interim=True)
        return {"outcome": "applied", "result": {"ok": True}}

    live.answers["device.reboot"] = reboot
    ws = await hass_ws_client(hass)
    reply = await _ui(
        ws,
        entry.entry_id,
        {"kind": "manage", "command_id": "r1", "op": "device.reboot", "deadline_ms": 1},
    )
    assert reply["success"] is False
    answered = len(live.results)
    gone.set()
    async with asyncio.timeout(5):
        while len(live.results) < answered + 2:
            live.acknowledged.clear()
            await live.acknowledged.wait()
    # Both late answers were acknowledged; neither raised in Home Assistant.
    assert [r["success"] for r in live.results[answered:]] == [True, True]


async def test_without_a_session_that_serves_the_sidebar_the_request_rejects(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
) -> None:
    ws = await hass_ws_client(hass)
    request = {"kind": "manage", "command_id": "r1", "op": "perf"}
    assert (await _ui(ws, "missing", request))["error"]["code"] == "not_found"
    assert (await _ui(ws, entry.entry_id, request))["error"][
        "code"
    ] == "panel_unavailable"
    await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
        HELLO | {"capabilities": ["state", "management"]},
    )
    assert (await _ui(ws, entry.entry_id, request))["error"][
        "code"
    ] == "panel_unavailable"


async def _send_subscribe(ws: Any, entry_id: str, command_id: str) -> None:
    await ws.send_json_auto_id(
        {
            "type": "panel_assistant/ui",
            "entry_id": entry_id,
            "request": {
                "kind": "manage",
                "command_id": command_id,
                "op": "subscribe",
                "args": {"family": "perf"},
            },
        }
    )


async def _subscribe(ws: Any, entry_id: str, command_id: str) -> None:
    await _send_subscribe(ws, entry_id, command_id)
    assert (await _receive(ws))["success"]
    applied = await _receive(ws)
    # The applied answer is the first event, under the page's own ID.
    assert applied["event"] == {
        "command_id": command_id,
        "outcome": "applied",
        "result": {"subscription": command_id},
    }


async def _subscribed(event: dict[str, Any]) -> dict[str, Any]:
    return {"outcome": "applied", "result": {"subscription": event["command_id"]}}


async def test_an_update_reaches_only_its_subscriber_until_the_browser_leaves(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    live.answers.update(
        {"subscribe": _subscribed, "unsubscribe": _applied, "perf": _applied}
    )
    subscriber = await hass_ws_client(hass)
    other = await hass_ws_client(hass)
    await _subscribe(subscriber, entry.entry_id, "s1")
    request = await live.event("subscribe")
    # The other browser holds a subscription of its own.
    await _subscribe(other, entry.entry_id, "s2")

    await live.update(request["command_id"], {"cpu": 1})
    assert (await _receive(subscriber))["event"] == {
        "subscription": "s1",
        "observations": [{"channel": "perf", "state": "known", "value": {"cpu": 1}}],
    }
    # Nothing reached the other browser: its next message answers its next request.
    reply = await _ui(
        other, entry.entry_id, {"kind": "manage", "command_id": "p", "op": "perf"}
    )
    assert reply["result"] == {"command_id": "p", "outcome": "applied"}

    await subscriber.close()
    ended = await live.event("unsubscribe")
    assert ended["args"]["subscription"] == request["command_id"]
    assert ended["origin"] == request["origin"]


@pytest.mark.parametrize("answered", [True, False])
async def test_a_subscription_ended_by_its_number_says_so_and_leaves_the_panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    live: SessionPanel,
    answered: bool,
) -> None:
    """Home Assistant's own page can end it by a number of the old connection."""
    answer = asyncio.Event()

    async def subscribed(event: dict[str, Any]) -> dict[str, Any]:
        await answer.wait()
        return await _subscribed(event)

    live.answers.update({"subscribe": subscribed, "unsubscribe": _applied})
    browser = await hass_ws_client(hass)
    await _send_subscribe(browser, entry.entry_id, "s1")
    number = (await _receive(browser))["id"]
    request = await live.event("subscribe")
    if answered:
        answer.set()
        assert (await _receive(browser))["event"]["outcome"] == "applied"
    await browser.send_json_auto_id(
        {"type": "unsubscribe_events", "subscription": number}
    )
    last = await _receive(browser)
    assert (last["id"], last["event"]) == (number, {"kind": "ended"})
    assert (await _receive(browser))["success"]
    answer.set()
    left = await live.event("unsubscribe")
    assert left["args"]["subscription"] == request["command_id"]


async def test_a_subscription_ends_with_the_panel_session(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    live.answers["subscribe"] = _subscribed
    subscriber = await hass_ws_client(hass)
    await _subscribe(subscriber, entry.entry_id, "s1")
    assert live.task is not None
    live.task.cancel()
    await live.ws.close()
    assert (await _receive(subscriber))["event"] == {"closed": True}


async def test_a_large_answer_is_reachable_once_at_its_blob(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    data = b"x" * 300_000

    async def export(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "applied",
            "result": {"blob": await live.upload(event, data)},
        }

    live.answers["config.export"] = export
    ws = await hass_ws_client(hass)
    _, url = await _open_session(ws, entry.entry_id)
    reply = await _ui(
        ws,
        entry.entry_id,
        {"kind": "manage", "command_id": "e1", "op": "config.export"},
    )
    reference = reply["result"]["result"]["blob"]
    assert re.fullmatch(r"blob/[A-Za-z0-9_-]{43}", reference["url"])
    assert reference["size"] == len(data)
    assert reference["sha256"] == hashlib.sha256(data).hexdigest()

    browser = await hass_client_no_auth()
    first = await browser.get(url + reference["url"])
    assert first.status == 200
    assert await first.read() == data
    assert (await browser.get(url + reference["url"])).status == 404
    # Its bytes are not held once sent: the registry is where they would stay.
    assert reference["url"].removeprefix("blob/") not in blob_registry(hass)


async def test_an_unused_transfer_is_forgotten_when_it_expires(
    hass: HomeAssistant, entry: MockConfigEntry, hass_admin_user: Any
) -> None:
    """Expired bytes go without waiting for another transfer to be minted."""
    blobs = async_get_blobs(hass)
    blobs.download(
        entry.entry_id,
        b"x" * 1024,
        "text/plain",
        hass_admin_user.id,
        sha256=hashlib.sha256(b"x" * 1024).hexdigest(),
    )
    blobs.upload(entry.entry_id, 1024, hass_admin_user.id)
    assert len(blob_registry(hass)) == 2
    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(seconds=BLOB_LIFETIME_SECONDS + 1)
    )
    await hass.async_block_till_done()
    assert not blob_registry(hass)


async def test_a_taken_upload_is_not_held_once_used(
    hass: HomeAssistant, entry: MockConfigEntry, hass_admin_user: Any
) -> None:
    """A browser upload handed on to its request leaves Home Assistant's memory."""
    blobs = async_get_blobs(hass)
    token, received = blobs.upload(entry.entry_id, 1024, hass_admin_user.id)
    received.set_result(b"y" * 1024)
    watched = weakref.ref(received)
    assert blobs.take(token, entry.entry_id, hass_admin_user.id) == b"y" * 1024
    del received
    gc.collect()
    assert watched() is None


async def test_a_blob_typed_with_parameters_keeps_its_media_type(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    """A large text answer, typed with a charset, reaches the page as text."""
    data = b"y" * 300_000

    async def profile(event: dict[str, Any]) -> dict[str, Any]:
        reference = await live.upload(event, data)
        reference["type"] = "text/plain; charset=utf-8"
        return {"outcome": "applied", "result": {"blob": reference}}

    live.answers["profile.read"] = profile
    ws = await hass_ws_client(hass)
    _, url = await _open_session(ws, entry.entry_id)
    reply = await _ui(
        ws,
        entry.entry_id,
        {"kind": "manage", "command_id": "t1", "op": "profile.read"},
    )
    reference = reply["result"]["result"]["blob"]
    assert reference["type"] == "text/plain"
    response = await (await hass_client_no_auth()).get(url + reference["url"])
    assert response.status == 200
    assert response.content_type == "text/plain"
    assert await response.read() == data


async def test_a_browser_transfer_belongs_to_one_administrator_and_one_panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_client_no_auth: Any,
    hass_admin_user: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    """Another administrator, another panel and the panel itself are refused."""
    other_did = "e" * 64
    other = MockConfigEntry(
        domain=DOMAIN, title="Hall", data={CONF_ADDRESS: "127.0.0.1:1"}
    )
    other.add_to_hass(hass)
    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
        AsyncMock(
            return_value=dataclasses.replace(
                HEALTH, panel_id="beta", discovery_id=other_did
            )
        ),
    ):
        await _load_entry(hass, other)
    other_panel = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        other,
        hass_read_only_user.id,
        hass_read_only_access_token,
        HELLO | {"did": other_did},
    )
    second_admin = await hass.auth.async_create_user(
        "Second", group_ids=["system-admin"]
    )
    second_token = await hass.auth.async_create_refresh_token(
        second_admin, "http://second/"
    )
    mine = await hass_ws_client(hass)
    _, own = await _open_session(mine, entry.entry_id)
    _, own_elsewhere = await _open_session(mine, other.entry_id)
    theirs = await hass_ws_client(
        hass, hass.auth.async_create_access_token(second_token)
    )
    _, their_view = await _open_session(theirs, entry.entry_id)
    browser = await hass_client_no_auth()
    panel_http = live.http

    blobs = async_get_blobs(hass)
    download, _ = blobs.download(
        entry.entry_id,
        b"export",
        "application/zip",
        hass_admin_user.id,
        sha256=hashlib.sha256(b"export").hexdigest(),
    )
    upload, _ = blobs.upload(entry.entry_id, 1024, hass_admin_user.id)
    for view in (their_view, own_elsewhere):
        assert (await browser.get(f"{view}blob/{download}")).status == 404
        assert (await browser.put(f"{view}blob/{upload}", data=b"x")).status == 404
    # The panel's own route never reaches a browser's transfer.
    assert (await panel_http.get(f"/api/panel_assistant/blob/{download}")).status == 404
    assert (
        await panel_http.put(f"/api/panel_assistant/blob/{upload}", data=b"x")
    ).status == 404
    # Still there for the one browser it was minted for.
    assert (await browser.get(f"{own}blob/{download}")).status == 200
    assert (await browser.put(f"{own}blob/{upload}", data=b"app")).status == 200

    live.answers["install.apk"] = _applied
    other_panel.answers["install.apk"] = _applied
    install = {
        "kind": "manage",
        "command_id": "i1",
        "op": "install.apk",
        "args": {"blob": {"url": f"blob/{upload}"}},
    }
    for ws, entry_id in ((theirs, entry.entry_id), (mine, other.entry_id)):
        reply = await _ui(ws, entry_id, install)
        assert reply["result"]["outcome"] == "refused", entry_id
    assert not [
        e for p in (live, other_panel) for e in p.events if e.get("op") == "install.apk"
    ]
    reply = await _ui(mine, entry.entry_id, install)
    assert reply["result"]["outcome"] == "applied"


async def _drained(hass: HomeAssistant) -> None:
    """Wait for Panel Assistant to hold no transfer at all."""
    for _ in range(500):
        if not blob_registry(hass):
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"still held: {list(blob_registry(hass))}")


async def test_a_long_relayed_request_keeps_its_slot_until_the_panel_answers(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    live: SessionPanel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The browser stops waiting; the panel still uploads, then answers."""
    ws = await hass_ws_client(hass)
    await _open_session(ws, entry.entry_id)
    # A long operation keeps its two-minute wait here, while the panel is given the
    # longest start deadline it accepts (it refuses one past 60 s).
    live.answers["config.import"] = _applied
    reply = await _ui(
        ws,
        entry.entry_id,
        {
            "kind": "manage",
            "command_id": "c1",
            "op": "config.import",
            "deadline_ms": 120_000,
        },
    )
    assert reply["result"]["outcome"] == "applied"
    assert (await live.event("config.import"))["deadline_ms"] == 60_000

    monkeypatch.setattr(ui_relay, "ANSWER_GRACE_SECONDS", 0)
    go = asyncio.Event()
    uploaded: list[int] = []

    async def backup(event: dict[str, Any]) -> dict[str, Any]:
        await go.wait()
        url = f"/api/panel_assistant/blob/{event['args']['blob_token']}"
        uploaded.append((await live.http.put(url, data=b"archive")).status)
        return {"outcome": "applied", "result": {"blob": {"url": url}}}

    live.answers["backup"] = backup
    reply = await _ui(
        ws,
        entry.entry_id,
        {"kind": "manage", "command_id": "b1", "op": "backup", "deadline_ms": 1},
    )
    assert reply["error"]["code"] == "panel_unavailable"
    go.set()
    await _drained(hass)
    assert uploaded == [200]


async def test_a_lent_download_outlives_the_browser_wait_until_the_session_ends(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A slow install still fetches the browser's file; the session's end frees it."""
    monkeypatch.setattr(ui_relay, "ANSWER_GRACE_SECONDS", 0)
    ws = await hass_ws_client(hass)
    _, url = await _open_session(ws, entry.entry_id)
    upload = await _ui(
        ws,
        entry.entry_id,
        {"kind": "manage", "command_id": "u1", "op": "blob.upload", "args": {}},
    )
    target = upload["result"]["result"]["url"]
    browser = await hass_client_no_auth()
    assert (await browser.put(url + target, data=b"app")).status == 200
    go = asyncio.Event()
    fetched: list[int] = []
    asked = asyncio.Event()

    async def install(event: dict[str, Any]) -> dict[str, Any]:
        await go.wait()
        fetched.append((await live.http.get(event["args"]["blob"]["url"])).status)
        asked.set()
        await asyncio.Event().wait()  # never answers
        raise AssertionError

    live.answers["install.apk"] = install
    reply = await _ui(
        ws,
        entry.entry_id,
        {
            "kind": "manage",
            "command_id": "i1",
            "op": "install.apk",
            "args": {"blob": {"url": target}},
            "deadline_ms": 1,
        },
    )
    assert reply["error"]["code"] == "panel_unavailable"
    go.set()
    async with asyncio.timeout(5):
        await asked.wait()
    assert fetched == [200]
    assert blob_registry(hass)
    await live.ws.close()
    await _drained(hass)


async def test_an_upload_reaches_the_panel_as_its_own_download(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    fetched: list[Any] = []

    async def install(event: dict[str, Any]) -> dict[str, Any]:
        reference = event["args"]["blob"]
        response = await live.http.get(reference["url"])
        fetched.extend([reference, response.status, await response.read()])
        fetched.append((await live.http.get(reference["url"])).status)
        return {"outcome": "applied", "result": {"ok": True}}

    live.answers["install.apk"] = install
    ws = await hass_ws_client(hass)
    _, url = await _open_session(ws, entry.entry_id)
    data = b"app bytes"
    claimed = {
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "type": "application/vnd.android.package-archive",
    }
    upload = await _ui(
        ws,
        entry.entry_id,
        {"kind": "manage", "command_id": "u1", "op": "blob.upload", "args": claimed},
    )
    target = upload["result"]["result"]["url"]
    assert re.fullmatch(r"blob/[A-Za-z0-9_-]{43}", target)
    # Answered by Panel Assistant itself.
    assert not [e for e in live.events if e.get("op") == "blob.upload"]
    browser = await hass_client_no_auth()
    assert (await browser.put(url + target, data=data)).status == 200
    assert (await browser.put(url + target, data=data)).status == 404

    install_request = {
        "kind": "manage",
        "command_id": "i1",
        "op": "install.apk",
        "args": {"blob": {**claimed, "url": target}},
    }
    reply = await _ui(ws, entry.entry_id, install_request)
    assert reply["result"]["outcome"] == "applied"
    reference, status, body, again = fetched
    assert reference["url"].startswith("/api/panel_assistant/blob/")
    assert {k: reference[k] for k in claimed} == claimed
    assert (status, body, again) == (200, data, 404)
    # Used once: naming it again is refused without reaching the panel.
    reply = await _ui(ws, entry.entry_id, {**install_request, "command_id": "i2"})
    assert reply["result"] == {
        "command_id": "i2",
        "outcome": "refused",
        "code": "invalid_value",
    }
    assert len([e for e in live.events if e.get("op") == "install.apk"]) == 1


@pytest.mark.parametrize(
    "mode", ["left_before_on_time_answer", "left_before_timeout", "left_after_timeout"]
)
async def test_late_subscription_is_unsubscribed_on_its_original_session(
    hass, hass_ws_client, entry, live, monkeypatch, mode
):
    from custom_components.panel_assistant.transport_sessions import async_get_sessions

    monkeypatch.setattr(ui_relay, "ANSWER_GRACE_SECONDS", 0)
    go = asyncio.Event()

    async def delayed(event):
        await go.wait()
        return await _subscribed(event)

    live.answers.update({"subscribe": delayed, "unsubscribe": _applied})
    browser = await hass_ws_client(hass)
    deadline = 10000 if mode == "left_before_on_time_answer" else 25
    await browser.send_json_auto_id(
        {
            "type": "panel_assistant/ui",
            "entry_id": entry.entry_id,
            "request": {
                "kind": "manage",
                "command_id": "independent",
                "op": "subscribe",
                "args": {"family": "perf"},
                "deadline_ms": deadline,
            },
        }
    )
    assert (await _receive(browser))["success"]
    request = await live.event("subscribe")
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    if mode.startswith("left_before"):
        await browser.close()
    if mode != "left_before_on_time_answer":
        async with asyncio.timeout(3):
            while not session.late:  # noqa: ASYNC110 - production timeout state has no event hook
                await asyncio.sleep(0.001)
        if mode == "left_after_timeout":
            assert (await _receive(browser))["event"]["outcome"] == "failed"
            await browser.close()
    go.set()
    ended = await live.event("unsubscribe")
    assert ended["args"]["subscription"] == request["command_id"]
    assert ended["origin"] == request["origin"]
    async with asyncio.timeout(3):
        while session.late:  # noqa: ASYNC110 - observe final protocol settlement
            await asyncio.sleep(0.001)
    assert not session.ui_relays


async def test_timed_out_subscription_cleanup_survives_late_map_eviction(
    hass, hass_ws_client, entry, live, monkeypatch
):
    monkeypatch.setattr(ui_relay, "ANSWER_GRACE_SECONDS", 0)
    release = asyncio.Event()
    remote = set()

    async def subscribe(event):
        await release.wait()
        remote.add(event["command_id"])
        return await _subscribed(event)

    async def unsubscribe(event):
        remote.discard(event["args"]["subscription"])
        return await _applied(event)

    live.answers.update({"subscribe": subscribe, "unsubscribe": unsubscribe})
    browser = await hass_ws_client(hass)
    for index in range(18):
        await browser.send_json_auto_id(
            {
                "type": "panel_assistant/ui",
                "entry_id": entry.entry_id,
                "request": {
                    "kind": "manage",
                    "command_id": f"old-{index}",
                    "op": "subscribe",
                    "args": {"family": "perf"},
                    "deadline_ms": 25,
                },
            }
        )
        # The immediate subscription result and eventual failure share the socket.
    results = 0
    async with asyncio.timeout(5):
        while results < 18:
            message = await _receive(browser)
            if (
                message.get("type") == "event"
                and message.get("event", {}).get("outcome") == "failed"
            ):
                results += 1
    from custom_components.panel_assistant.transport_sessions import async_get_sessions

    session = async_get_sessions(hass).get(entry.entry_id)
    assert len(session.late) == 16
    release.set()
    async with asyncio.timeout(5):
        while (  # noqa: ASYNC110 - bounded protocol-observation fixture
            len([event for event in live.events if event.get("op") == "unsubscribe"])
            < 18
        ):
            await asyncio.sleep(0.001)
    await hass.async_block_till_done()
    assert not remote
    assert not session.ui_relays
    await browser.close()


@pytest.mark.parametrize("same_version", [True, False])
@pytest.mark.parametrize("reachable", [True, False])
@pytest.mark.parametrize("health_current", [True, False])
async def test_returning_page_and_assets_match_before_update_health_refresh(
    hass,
    hass_ws_client,
    hass_client,
    hass_client_no_auth,
    hass_read_only_user,
    hass_read_only_access_token,
    session_panels,
    entry,
    monkeypatch,
    reachable,
    health_current,
    same_version,
):
    """Use real hello/embed and update wait while its health I/O is pending."""
    from custom_components.panel_assistant.transport_sessions import async_get_sessions
    from custom_components.panel_assistant.update_progress import UpdateProgress

    coordinator = entry.runtime_data.coordinator
    coordinator.data = dataclasses.replace(
        coordinator.data,
        health=dataclasses.replace(
            coordinator.data.health,
            version="1.0.0-rc1",
            version_code=2159,
        ),
    )
    connect_args = (
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
    )
    old = await _connect_panel(
        *connect_args, HELLO | {"app": {"version": "1.0.0-rc1", "version_code": 2159}}
    )
    old.answers["bundle"] = _bundle(
        old, {"info.js": b"old-script", "info.css": b"old-style"}
    )
    admin = await hass_ws_client(hass)
    _, first = await _open_session(admin, entry.entry_id)
    browser = await hass_client_no_auth()
    assert await (await browser.get(first + "info.js")).read() == b"old-script"
    old.task.cancel()
    await old.ws.close()
    await hass.async_block_till_done()
    async with asyncio.timeout(3):
        while coordinator.connected:  # noqa: ASYNC110 - observe real session teardown
            await asyncio.sleep(0.001)
    coordinator.reachable = reachable
    progress = UpdateProgress(
        entry.entry_id, coordinator, SimpleNamespace(), lambda: None
    )
    progress.begin(hass, "1.0.0-rc1", "1.0.0-rc1")
    progress.enter("installing")
    progress.hold_through_restart(hass)
    sessions = async_get_sessions(hass)
    if not reachable:
        assert sessions.restart_notice(entry.entry_id) is not None
    entered, release = asyncio.Event(), asyncio.Event()
    new_snapshot = dataclasses.replace(
        coordinator.data,
        health=dataclasses.replace(
            coordinator.data.health,
            build="2000",
            version_code=2159 if same_version else 2160,
        ),
    )

    async def delayed_snapshot(session):
        entered.set()
        await release.wait()
        return new_snapshot

    monkeypatch.setattr(coordinator, "_async_read_session", delayed_snapshot)
    monkeypatch.setattr(
        coordinator, "_async_probe_address", AsyncMock(return_value=new_snapshot.health)
    )
    returning = await _connect_panel(
        *connect_args,
        HELLO
        | {
            "app": {
                "version": "1.0.0-rc1",
                "version_code": 2159 if same_version else 2160,
            }
        },
    )
    assert sessions.restart_notice(entry.entry_id) is None
    if health_current:
        coordinator.async_set_updated_data(new_snapshot)

    async def new_bundle(event):
        blob = await returning.upload(
            event, _zip({"info.js": b"new-script", "info.css": b"new-style"})
        )
        return {"outcome": "applied", "result": {"blob": blob, "build": "2000"}}

    returning.answers["bundle"] = new_bundle

    async def page(event):
        return {
            "outcome": "applied",
            "result": PAGE.replace("<body ", '<body data-build="2000" ').replace(
                "</body>",
                '<script src="info.js"></script>'
                '<link href="info.css" rel="stylesheet"></body>',
            ),
        }

    returning.answers["page.info"] = page
    waiter = asyncio.create_task(
        progress.async_wait_for_build(
            hass, SimpleNamespace(descriptor=None, version="1.0.0-rc1"), ("1000", None)
        )
    )
    await asyncio.wait_for(entered.wait(), 3)
    _, current = await _open_session(admin, entry.entry_id)
    try:
        assert await _after_waiting(browser, current) == "page"
        html = await (await browser.get(current)).text()
        assert 'data-build="2000"' in html
        resources = re.findall(r'(?:src|href)="((?:info\.js|info\.css))"', html)
        assert resources == ["info.js", "info.css"]
        responses = await asyncio.gather(
            *(browser.get(current + path) for path in resources)
        )
        assert [await response.read() for response in responses] == [
            b"new-script",
            b"new-style",
        ]
        assert sum(e.get("op") == "bundle" for e in returning.events) == 1
        assert not waiter.done()
        release.set()
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)
        assert await (await browser.get(current + "info.js")).read() == b"new-script"
        assert sum(e.get("op") == "bundle" for e in returning.events) == 1
    finally:
        waiter.cancel()
        release.set()
        await asyncio.gather(waiter, return_exceptions=True)
        progress.end()


async def test_same_install_reconnect_reuses_its_page_bundle(
    hass,
    hass_ws_client,
    hass_client,
    hass_client_no_auth,
    hass_read_only_user,
    hass_read_only_access_token,
    session_panels,
    entry,
    live,
):
    """Reconnect between the returning HTML and its assets must keep its token."""
    live.answers["bundle"] = _bundle(
        live, {"info.js": b"old-js", "info.css": b"old-css"}
    )
    admin = await hass_ws_client(hass)
    _, url = await _open_session(admin, entry.entry_id)
    browser = await hass_client_no_auth()
    assert await (await browser.get(url + "info.js")).read() == b"old-js"
    connect_args = (
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
        HELLO,
    )

    async def bundle(event):
        blob = await current.upload(
            event, _zip({"info.js": b"new-js", "info.css": b"new-css"})
        )
        return {"outcome": "applied", "result": {"blob": blob, "build": "2000"}}

    async def page(_event):
        return {
            "outcome": "applied",
            "result": PAGE.replace("<body ", '<body data-build="2000" ').replace(
                "</body>",
                '<script src="info.js"></script><link href="info.css"></body>',
            ),
        }

    live.task.cancel()
    await live.ws.close()
    await hass.async_block_till_done()
    current = await _connect_panel(*connect_args)
    current.answers.update({"page.info": page, "bundle": bundle})
    assert await _after_waiting(browser, url) == "page"
    current.task.cancel()
    await current.ws.close()
    await hass.async_block_till_done()
    current = await _connect_panel(*connect_args)
    current.answers["bundle"] = bundle
    # Use the document already returned; no fresh page request can repair the hint.
    responses = await asyncio.gather(
        *(browser.get(url + path) for path in ("info.js", "info.css"))
    )
    assert [await response.read() for response in responses] == [b"new-js", b"new-css"]
    assert _uploads(current) == []


async def test_a_retired_sessions_delayed_bundle_cannot_replace_current_page_assets(
    hass,
    hass_ws_client,
    hass_client,
    hass_client_no_auth,
    hass_read_only_user,
    hass_read_only_access_token,
    session_panels,
    entry,
    live,
    monkeypatch,
):
    """An old upload finishing unzip after reconnect cannot restore its cache alias."""
    import threading

    parsing = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    unzip = ui_relay._unzip

    def delayed(data):
        files = unzip(data)
        if files and files.get("info.js") == b"old":
            loop.call_soon_threadsafe(parsing.set)
            assert release.wait(10)
        return files

    monkeypatch.setattr(ui_relay, "_unzip", delayed)
    live.answers["bundle"] = _bundle(live, {"info.js": b"old"})
    admin = await hass_ws_client(hass)
    _, url = await _open_session(admin, entry.entry_id)
    browser = await hass_client_no_auth()
    old_request = asyncio.create_task(browser.get(url + "info.js"))
    try:
        await asyncio.wait_for(parsing.wait(), 3)
        live.task.cancel()
        await live.ws.close()
        returning = await _connect_panel(
            hass,
            hass_ws_client,
            hass_client,
            session_panels,
            entry,
            hass_read_only_user.id,
            hass_read_only_access_token,
            HELLO,
        )

        async def page(_event):
            return {
                "outcome": "applied",
                "result": PAGE.replace("<body ", '<body data-build="2000" '),
            }

        async def bundle(event):
            blob = await returning.upload(event, _zip(PAGE_FILES | {"info.js": b"new"}))
            return {"outcome": "applied", "result": {"blob": blob, "build": "2000"}}

        returning.answers.update({"page.info": page, "bundle": bundle})
        assert await _after_waiting(browser, url) == "page"
        assert await (await browser.get(url + "info.js")).read() == b"new"
        release.set()
        assert (await old_request).status == 404
        assert await (await browser.get(url + "info.js")).read() == b"new"
        assert sum(event["op"] == "bundle" for event in returning.events) == 1
    finally:
        release.set()
        await asyncio.gather(old_request, return_exceptions=True)
