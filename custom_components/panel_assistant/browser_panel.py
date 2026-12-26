"""Register the integration's administrator sidebar and hidden USB panel."""

from __future__ import annotations

import asyncio
import hashlib
import os
import zlib
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

import aiohttp
import voluptuous as vol
from aiohttp import hdrs, web
from homeassistant.components import panel_custom, websocket_api
from homeassistant.components.http.server import StaticPathConfig
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.http import HomeAssistantView

from .build import INTEGRATION_BUILD
from .const import DOMAIN, INTEGRATION_VERSION
from .embed import EmbedView

DATA_BROWSER_PANEL = "browser_panel"
STATIC_PATH = Path(__file__).parent / "static"
STATIC_URL = "/panel_assistant/usb"
PANEL_PATH = "panel-assistant-usb"
SIDEBAR_PANEL_PATH = "panel-assistant"
# Each release opens the installer copy published with it, so a later installer
# deploy never changes what an installed release talks to. The root keeps the
# newest copy for releases up to 0.9.0, which open the root.
PUBLISHED_INSTALLER_ROOT = "https://install.panel-assistant.io/"
DEFAULT_INSTALLER_URL = f"https://install.panel-assistant.io/{INTEGRATION_VERSION}/"
# A self-hosted or development installer can replace the published one. The browser
# side still refuses anything that is not HTTPS or plain HTTP on localhost.
INSTALLER_URL = os.environ.get("PANEL_ASSISTANT_INSTALLER_URL", DEFAULT_INSTALLER_URL)


async def _async_copy_missing(hass: HomeAssistant, url: str) -> bool:
    """Whether the site answers that this installer copy does not exist."""
    try:
        async with async_get_clientsession(hass).head(
            url, timeout=aiohttp.ClientTimeout(total=5)
        ) as response:
            return response.status == 404
    except aiohttp.ClientError, TimeoutError:
        return False


async def _async_installer_url(hass: HomeAssistant) -> str:
    """Open this release's copy, or the newest one while its own is unpublished.

    A build numbered ahead of its release tag has no copy yet, and the site
    publishes one only when the tag is pushed. Only a definite 404 falls back,
    so a check that cannot reach the site changes nothing. The USB panel asks
    when an administrator opens it, so starting Home Assistant makes no request.
    """
    if INSTALLER_URL == DEFAULT_INSTALLER_URL and await _async_copy_missing(
        hass, INSTALLER_URL
    ):
        return PUBLISHED_INSTALLER_ROOT
    return INSTALLER_URL


@require_admin
@websocket_command({vol.Required("type"): "panel_assistant/installer_url"})
@async_response
async def ws_installer_url(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Answer the installer copy the USB panel opens."""
    connection.send_result(msg["id"], {"url": await _async_installer_url(hass)})


@callback
def _register_commands(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_installer_url)


@dataclass
class _Registration:
    """Retain successful registration steps across concurrent calls and retries."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    view_registered: bool = False
    scripts_registered: bool = False
    static_registered: bool = False
    panel_registered: bool = False
    sidebar_registered: bool = False


@dataclass(frozen=True)
class _Script:
    """One script, and the compressed copy a release packs beside it."""

    body: bytes
    packed: bytes | None
    tag: str


@cache
def _read_scripts(folder: Path) -> dict[str, _Script]:
    """Read every script a browser loads, by its path below the folder.

    Read once a process, as the integration's own Python is: a test run keeps many
    Home Assistant instances alive, and each would hold megabytes of its own.
    """
    scripts = {}
    for file in folder.rglob("*.js"):
        body = file.read_bytes()
        copy = file.with_name(f"{file.name}.gz")
        packed = copy.read_bytes() if copy.exists() else None
        # A gzip file ends with the checksum and length of what it holds. Files copied
        # by hand over a release can leave its copy beside a newer script.
        ending = zlib.crc32(body).to_bytes(4, "little") + len(body).to_bytes(
            4, "little"
        )
        if packed is not None and not packed.endswith(ending):
            packed = None
        scripts[file.relative_to(folder).as_posix()] = _Script(
            body, packed, hashlib.sha256(body).hexdigest()[:16]
        )
    return scripts


class _ScriptView(HomeAssistantView):
    """Serve the scripts Home Assistant started with until it restarts.

    An install replaces the files while Home Assistant goes on running the Python it
    loaded, so a script read from disk could be a newer build's.
    """

    url = STATIC_URL + r"/{path:.+\.js}"
    name = "panel_assistant:scripts"
    requires_auth = False

    def __init__(self, scripts: dict[str, _Script]) -> None:
        """Initialize the view."""
        self._scripts = scripts

    async def get(self, request: web.Request, path: str) -> web.Response:
        """Serve one script, or say that the browser's copy is still right."""
        if (script := self._scripts.get(path)) is None:
            raise web.HTTPNotFound
        accepted = request.headers.get(hdrs.ACCEPT_ENCODING, "")
        packed = script.packed if "gzip" in accepted else None
        tag = script.tag if packed is None else f"{script.tag}-gzip"
        # An address names a build, and after a return to an earlier build a browser
        # may hold another one's script under it, so it always asks before using it.
        headers = {
            hdrs.CACHE_CONTROL: "no-cache",
            hdrs.ETAG: f'"{tag}"',
            hdrs.VARY: hdrs.ACCEPT_ENCODING,
        }
        if any(kept.value == tag for kept in request.if_none_match or ()):
            return web.Response(status=304, headers=headers)
        if packed is not None:
            headers[hdrs.CONTENT_ENCODING] = "gzip"
        return web.Response(
            body=script.body if packed is None else packed,
            headers=headers,
            content_type="text/javascript",
        )

    head = get


async def async_register_browser_panel(hass: HomeAssistant) -> None:
    """Register once per HA lifetime, independently of configuration entries."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    registration = domain_data.setdefault(DATA_BROWSER_PANEL, _Registration())
    # The module's address names its build, so a page left open over a restart loads
    # the new build's module, which reloads the page (stale-module.mjs).
    module_url = f"{STATIC_URL}/ha-panel.js?v={INTEGRATION_BUILD}"
    async with registration.lock:
        if not registration.view_registered:
            hass.http.register_view(EmbedView(hass))
            _register_commands(hass)
            registration.view_registered = True
        if not registration.scripts_registered:
            # Before the folder, which would otherwise answer for the scripts too.
            scripts = await hass.async_add_executor_job(_read_scripts, STATIC_PATH)
            hass.http.register_view(_ScriptView(scripts))
            registration.scripts_registered = True
        if not registration.static_registered:
            await hass.http.async_register_static_paths(
                [StaticPathConfig(STATIC_URL, str(STATIC_PATH), cache_headers=False)]
            )
            registration.static_registered = True
        if not registration.panel_registered:
            await panel_custom.async_register_panel(
                hass,
                frontend_url_path=PANEL_PATH,
                webcomponent_name="panel-assistant-usb-install",
                module_url=module_url,
                sidebar_title=None,
                embed_iframe=False,
                require_admin=True,
                # The version caption under the brand, as in the sidebar's top menu.
                config={
                    # The panel asks for the copy to open when it is opened.
                    "installer_url": INSTALLER_URL,
                    "version": INTEGRATION_VERSION,
                    "build": INTEGRATION_BUILD,
                },
            )
            registration.panel_registered = True
        if not registration.sidebar_registered:
            # Hiding the panel from non-administrators is not the gate: the
            # embed commands and the embed view check the user themselves.
            await panel_custom.async_register_panel(
                hass,
                frontend_url_path=SIDEBAR_PANEL_PATH,
                webcomponent_name="panel-assistant-sidebar",
                module_url=module_url,
                sidebar_title="Panel Assistant",
                sidebar_icon="mdi:tablet-dashboard",
                embed_iframe=False,
                require_admin=True,
                # Shown in the top menu, so which build is running is visible without
                # downloading diagnostics.
                config={"version": INTEGRATION_VERSION, "build": INTEGRATION_BUILD},
            )
            registration.sidebar_registered = True
