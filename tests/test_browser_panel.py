"""Hidden panel registration, static delivery and retry contracts."""

import asyncio
import gzip
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.components import frontend
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant import browser_panel
from custom_components.panel_assistant.build import INTEGRATION_BUILD
from custom_components.panel_assistant.const import (
    INTEGRATION_VERSION,
)


@pytest.fixture
async def panel_http(hass, tmp_path, monkeypatch):
    """Serve only a temporary module until production assets are selected."""
    static = tmp_path / "static"
    static.mkdir()
    (static / "ha-panel.js").write_text("export const testModule = true;\n")
    (static / "pickles.svg").write_bytes(
        (Path(browser_panel.__file__).parent / "static" / "pickles.svg").read_bytes()
    )
    (tmp_path / "private.txt").write_text("not a static asset")
    monkeypatch.setattr(browser_panel, "STATIC_PATH", static)
    assert await async_setup_component(hass, "http", {})


@pytest.mark.usefixtures("panel_http")
async def test_real_panel_registration_and_admin_visibility(hass):
    await browser_panel.async_register_browser_panel(hass)
    await browser_panel.async_register_browser_panel(hass)
    assert not hass.config_entries.async_entries("panel_assistant")
    panel = hass.data[frontend.DATA_PANELS][browser_panel.PANEL_PATH]
    assert panel.sidebar_title is None
    assert panel.require_admin is True
    sidebar = hass.data[frontend.DATA_PANELS][browser_panel.SIDEBAR_PANEL_PATH]
    assert sidebar.sidebar_title == "Panel Assistant"
    assert sidebar.require_admin is True
    assert sidebar.config["_panel_custom"]["name"] == "panel-assistant-sidebar"
    assert sidebar.config["version"] == INTEGRATION_VERSION
    assert sidebar.config["build"] == INTEGRATION_BUILD
    assert panel.config == {
        "installer_url": f"https://install.panel-assistant.io/{INTEGRATION_VERSION}/",
        "version": INTEGRATION_VERSION,
        "build": INTEGRATION_BUILD,
        "_panel_custom": {
            "name": "panel-assistant-usb-install",
            "embed_iframe": False,
            "trust_external": False,
            "handle_safe_area": False,
            "module_url": f"/panel_assistant/usb/ha-panel.js?v={INTEGRATION_BUILD}",
        },
    }
    hass.data[frontend.DATA_PANELS_CONFIG] = {}
    for is_admin in (True, False):
        connection = SimpleNamespace(
            hass=hass, user=SimpleNamespace(is_admin=is_admin), send_message=Mock()
        )
        frontend.websocket_get_panels(hass, connection, {"id": 1})
        result = connection.send_message.call_args.args[0]["result"]
        assert (browser_panel.PANEL_PATH in result) is is_admin
        assert (browser_panel.SIDEBAR_PANEL_PATH in result) is is_admin


def _frontend_panels(hass) -> dict:
    """The panels as the frontend asks for them over its WebSocket."""
    hass.data[frontend.DATA_PANELS_CONFIG] = {}
    connection = SimpleNamespace(
        hass=hass, user=SimpleNamespace(is_admin=True), send_message=Mock()
    )
    frontend.websocket_get_panels(hass, connection, {"id": 1})
    return connection.send_message.call_args.args[0]["result"]


@pytest.mark.usefixtures("panel_http")
async def test_updated_build_sends_browsers_to_a_new_module(
    hass, hass_client_no_auth, monkeypatch
):
    """A browser that cached an older build's sidebar must not keep running it.

    The module is served without a lifetime, so a browser reuses the copy it last
    loaded for as long as its address stays the same; an older sidebar cannot
    relay a panel's requests, and its cards never load.
    """
    addresses = []
    for build in (721, 722):
        monkeypatch.setattr(browser_panel, "INTEGRATION_BUILD", build)
        hass.data.get("panel_assistant", {}).pop(browser_panel.DATA_BROWSER_PANEL, None)
        for path in (browser_panel.PANEL_PATH, browser_panel.SIDEBAR_PANEL_PATH):
            if path in hass.data.get(frontend.DATA_PANELS, {}):
                frontend.async_remove_panel(hass, path)
        await browser_panel.async_register_browser_panel(hass)
        panels = _frontend_panels(hass)
        urls = {
            panels[path]["config"]["_panel_custom"]["module_url"]
            for path in (browser_panel.PANEL_PATH, browser_panel.SIDEBAR_PANEL_PATH)
        }
        assert len(urls) == 1
        addresses.append(urls.pop())
    assert addresses[0] != addresses[1]
    client = await hass_client_no_auth()
    for address in addresses:
        response = await client.get(address)
        assert response.status == 200
        assert await response.text() == "export const testModule = true;\n"


@pytest.mark.usefixtures("panel_http")
@pytest.mark.parametrize("accepted", ["gzip", "identity"])
async def test_a_browser_gets_the_compressed_copy_when_it_accepts_one(
    hass, hass_client_no_auth, accepted
):
    """Home Assistant sends the file a release packs beside the sidebar's own."""
    module = browser_panel.STATIC_PATH / "ha-panel.js"
    copy = browser_panel.STATIC_PATH / "ha-panel.js.gz"
    copy.write_bytes(gzip.compress(module.read_bytes()))
    await browser_panel.async_register_browser_panel(hass)
    client = await hass_client_no_auth()
    response = await client.get(
        "/panel_assistant/usb/ha-panel.js", headers={"Accept-Encoding": accepted}
    )
    assert response.status == 200
    assert response.content_type in ("text/javascript", "application/javascript")
    assert response.headers.get("Content-Encoding", "identity") == accepted
    # The client unpacks what the header says is compressed.
    assert await response.read() == module.read_bytes()


@pytest.mark.usefixtures("panel_http")
@pytest.mark.parametrize(
    "left_behind", [gzip.compress(b"an older sidebar\n"), b"", b"not gzip"]
)
async def test_a_compressed_copy_of_another_release_is_not_served(
    hass, hass_client_no_auth, left_behind
):
    """Files copied by hand over a release leave its compressed copy in place."""
    module = browser_panel.STATIC_PATH / "ha-panel.js"
    (browser_panel.STATIC_PATH / "ha-panel.js.gz").write_bytes(left_behind)
    await browser_panel.async_register_browser_panel(hass)
    client = await hass_client_no_auth()
    response = await client.get("/panel_assistant/usb/ha-panel.js")
    assert response.status == 200
    assert await response.read() == module.read_bytes()


SCRIPTS = ("ha-panel.js", "broadcast-card.js", "profile-editor/codemirror.js")


def _install(build: str) -> None:
    """Put a build's scripts on disk as an install does: a new folder in place."""
    static = browser_panel.STATIC_PATH
    static.rename(static.with_name(f"before-{build}"))
    for script in SCRIPTS:
        path = static / script
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{script} of the {build} build\n")
    module = static / "ha-panel.js"
    module.with_name("ha-panel.js.gz").write_bytes(gzip.compress(module.read_bytes()))


@pytest.mark.usefixtures("panel_http")
@pytest.mark.parametrize("accepted", ["gzip", "identity"])
async def test_an_install_without_a_restart_changes_no_script(
    hass, hass_client_no_auth, accepted
):
    """The page stays the one of the integration Home Assistant is still running."""
    _install("loaded")
    await browser_panel.async_register_browser_panel(hass)
    _install("newer")
    client = await hass_client_no_auth()
    for script in SCRIPTS:
        response = await client.get(
            f"/panel_assistant/usb/{script}?v={INTEGRATION_BUILD}",
            headers={"Accept-Encoding": accepted},
        )
        assert response.status == 200
        assert await response.text() == f"{script} of the loaded build\n"


@pytest.mark.usefixtures("panel_http")
@pytest.mark.parametrize("accepted", ["gzip", "identity"])
async def test_a_browser_asks_before_it_uses_a_copy_it_kept(
    hass, hass_client_no_auth, accepted
):
    """After a return to an earlier build its address may hold another one's page."""
    _install("loaded")
    await browser_panel.async_register_browser_panel(hass)
    client = await hass_client_no_auth()
    for script in SCRIPTS:
        address = f"/panel_assistant/usb/{script}?v={INTEGRATION_BUILD}"
        headers = {"Accept-Encoding": accepted}
        response = await client.get(address, headers=headers)
        assert response.headers["Cache-Control"] == "no-cache"
        assert response.headers["Vary"] == "Accept-Encoding"
        kept = response.headers["ETag"]
        # A proxy that compresses a reply marks its tag as weak.
        for tag in (kept, f"W/{kept}"):
            response = await client.get(
                address, headers={**headers, "If-None-Match": tag}
            )
            assert response.status == 304
            assert await response.read() == b""
            assert response.headers["Cache-Control"] == "no-cache"
        response = await client.get(
            address, headers={**headers, "If-None-Match": '"another-build"'}
        )
        assert response.status == 200
        assert await response.text() == f"{script} of the loaded build\n"


@pytest.mark.usefixtures("panel_http")
async def test_legacy_domain_panel_does_not_block_setup(hass):
    """The predecessor owns `ha-paneld-usb`; sharing that path aborted our setup."""
    from homeassistant.components import panel_custom

    await panel_custom.async_register_panel(
        hass,
        frontend_url_path="ha-paneld-usb",
        webcomponent_name="ha-paneld-usb-install",
        module_url="/ha_paneld/usb/ha-panel.js",
        embed_iframe=False,
        require_admin=True,
    )

    await browser_panel.async_register_browser_panel(hass)

    panels = hass.data[frontend.DATA_PANELS]
    assert browser_panel.PANEL_PATH in panels
    assert browser_panel.SIDEBAR_PANEL_PATH in panels
    assert panels["ha-paneld-usb"].config["_panel_custom"]["name"] == (
        "ha-paneld-usb-install"
    )


def test_registered_panel_paths_carry_the_current_brand() -> None:
    """A rename that misses a panel path silently collides with the old domain."""
    for path in (browser_panel.PANEL_PATH, browser_panel.SIDEBAR_PANEL_PATH):
        assert path == "panel-assistant" or path.startswith("panel-assistant-")


@pytest.mark.usefixtures("panel_http")
async def test_actual_static_scope_and_cache(hass, hass_client_no_auth):
    await browser_panel.async_register_browser_panel(hass)
    client = await hass_client_no_auth()
    response = await client.get("/panel_assistant/usb/ha-panel.js")
    assert response.status == 200
    assert await response.text() == "export const testModule = true;\n"
    assert "max-age" not in response.headers.get("Cache-Control", "")
    response = await client.get("/panel_assistant/usb/pickles.svg")
    assert response.status == 200
    assert response.content_type == "image/svg+xml"
    assert (
        await response.read()
        == (browser_panel.STATIC_PATH / "pickles.svg").read_bytes()
    )
    for path in ("private.txt", "manifest.json", "browser_panel.py"):
        response = await client.get(f"/panel_assistant/usb/{path}")
        assert response.status == 404


async def test_concurrent_registration_is_awaited_once(hass, monkeypatch):
    entered = asyncio.Event()
    release = asyncio.Event()

    async def static_paths(paths):
        assert len(paths) == 1
        assert paths[0].url_path == "/panel_assistant/usb"
        assert paths[0].path == str(browser_panel.STATIC_PATH)
        assert paths[0].cache_headers is False
        entered.set()
        await release.wait()

    static = AsyncMock(side_effect=static_paths)
    hass.http = SimpleNamespace(
        async_register_static_paths=static, register_view=Mock()
    )
    panel = AsyncMock()
    monkeypatch.setattr(browser_panel.panel_custom, "async_register_panel", panel)
    first = asyncio.create_task(browser_panel.async_register_browser_panel(hass))
    await entered.wait()
    second = asyncio.create_task(browser_panel.async_register_browser_panel(hass))
    await asyncio.sleep(0)
    panel.assert_not_called()
    release.set()
    await asyncio.gather(first, second)
    static.assert_awaited_once()
    assert panel.await_count == 2


async def test_actual_shipped_module_is_served(hass, hass_client_no_auth):
    """The production route serves the committed standalone module only."""
    assert await async_setup_component(hass, "http", {})
    await browser_panel.async_register_browser_panel(hass)
    client = await hass_client_no_auth()
    for script in SCRIPTS:
        response = await client.get(f"/panel_assistant/usb/{script}")
        assert response.status == 200
        assert response.content_type == "text/javascript"
        assert (
            await response.read() == (browser_panel.STATIC_PATH / script).read_bytes()
        )
    response = await client.get("/panel_assistant/usb/ha-panel.js")
    assert response.status == 200
    expected = (browser_panel.STATIC_PATH / "ha-panel.js").read_bytes()
    assert await response.read() == expected
    # Source-text reason: the standalone published bundle must register this HA
    # custom element and ship without a reference to an unavailable source map.
    assert b"panel-assistant-usb-install" in expected
    assert b"sourceMappingURL" not in expected
    for path in ("index.html", "package.json", "src/ha-install-panel.mjs"):
        assert (await client.get(f"/panel_assistant/usb/{path}")).status == 404


@pytest.mark.parametrize("failure_step", ["static", "panel"])
async def test_retry_preserves_completed_steps(hass, monkeypatch, failure_step):
    static = AsyncMock()
    panel = AsyncMock()
    hass.http = SimpleNamespace(
        async_register_static_paths=static, register_view=Mock()
    )
    monkeypatch.setattr(browser_panel.panel_custom, "async_register_panel", panel)
    failing = static if failure_step == "static" else panel
    failing.side_effect = [RuntimeError("registration failed"), None, None]
    with pytest.raises(RuntimeError, match="registration failed"):
        await browser_panel.async_register_browser_panel(hass)
    if failure_step == "static":
        panel.assert_not_called()
    await browser_panel.async_register_browser_panel(hass)
    await browser_panel.async_register_browser_panel(hass)
    assert static.await_count == (2 if failure_step == "static" else 1)
    assert panel.await_count == (3 if failure_step == "panel" else 2)


def test_installer_address_defaults_to_published_and_can_be_self_hosted(monkeypatch):
    """Self-hosters and development instances point Home Assistant at their own copy."""
    import importlib

    monkeypatch.delenv("PANEL_ASSISTANT_INSTALLER_URL", raising=False)
    installer_url = importlib.reload(browser_panel).INSTALLER_URL
    assert installer_url == f"https://install.panel-assistant.io/{INTEGRATION_VERSION}/"
    monkeypatch.setenv("PANEL_ASSISTANT_INSTALLER_URL", "https://installer.example/")
    try:
        assert importlib.reload(browser_panel).INSTALLER_URL == (
            "https://installer.example/"
        )
    finally:
        monkeypatch.delenv("PANEL_ASSISTANT_INSTALLER_URL")
        importlib.reload(browser_panel)


@pytest.mark.usefixtures("panel_http")
async def test_setup_asks_the_installer_copy_site_nothing(hass, aioclient_mock):
    """Starting Home Assistant makes no request to the installer site."""
    aioclient_mock.head(
        f"https://install.panel-assistant.io/{INTEGRATION_VERSION}/", status=404
    )
    assert await async_setup_component(hass, "panel_assistant", {})
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 0
    panel = hass.data[frontend.DATA_PANELS][browser_panel.PANEL_PATH]
    assert panel.config["installer_url"] == (
        f"https://install.panel-assistant.io/{INTEGRATION_VERSION}/"
    )


@pytest.mark.usefixtures("panel_http")
async def test_non_admin_cannot_resolve_the_installer_url(
    hass, hass_ws_client, hass_read_only_access_token, aioclient_mock
):
    """Home Assistant refuses the request before checking the installer site."""
    aioclient_mock.head(
        f"https://install.panel-assistant.io/{INTEGRATION_VERSION}/", status=200
    )
    assert await async_setup_component(hass, "panel_assistant", {})
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json_auto_id({"type": "panel_assistant/installer_url"})
    response = await client.receive_json()
    assert not response["success"]
    assert response["error"]["code"] == "unauthorized"
    assert aioclient_mock.call_count == 0
