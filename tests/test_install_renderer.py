"""The selected engine follows the actual network preview and USB cache callers."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import (
    browser_delivery,
    browser_release_cache,
    config_flow,
)
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.install_artifacts import InstallArtifact
from custom_components.panel_assistant.release import (
    InstallReleaseBundle,
    SignedReleaseMetadata,
)

from . import config_flow_helpers as flow
from .patch_bindings import set_everywhere
from .test_renderer_order import _webview

install_release_catalog = flow.install_release_catalog
install_network_pin = flow.install_network_pin

SIZE = 200 * 1024 * 1024
GECKO = replace(
    flow.RELEASE,
    sha256="b" * 64,
    descriptor=replace(
        flow.DESCRIPTOR,
        apk_size=SIZE,
        apk_sha256="b" * 64,
        supported_abis=("arm64-v8a",),
    ),
    renderer_manifest=b"manifest",
    renderer_signature=b"signature",
)
RELEASE = replace(flow.RELEASE, variants=(GECKO,))


def _configured_panel(hass, *, reason="current", pinned=True, renderer=None):
    # An existing panel can report a supplied profile without having a
    # profile library assignment or a cached device catalog.
    data = {CONF_ADDRESS: "panel.local"}
    if pinned:
        data["renderer_preference"] = "gecko"
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="a" * 64,
        data=data,
    )
    entry.add_to_hass(hass)
    entry.runtime_data = SimpleNamespace(
        coordinator=SimpleNamespace(
            data=SimpleNamespace(
                status=SimpleNamespace(
                    webview=_webview(reason, renderer, profile_id="tpa10")
                )
            )
        )
    )
    return entry


@pytest.mark.parametrize(
    ("device", "space", "expected"),
    [
        ("trona", 2 * SIZE, GECKO),
        ("trona", 2 * SIZE - 1, RELEASE),
        ("other", 2 * SIZE, RELEASE),
        ("tpa10", 2 * SIZE, GECKO),
    ],
)
async def test_network_preview(hass, monkeypatch, device, space, expected):
    if device == "tpa10":
        _configured_panel(hass)
    await _check_preview(hass, monkeypatch, device, space, expected)


@pytest.mark.parametrize(
    ("reason", "expected"), [("current", RELEASE), ("signer_mismatch", GECKO)]
)
async def test_automatic_reinstall_preview(hass, monkeypatch, reason, expected):
    _configured_panel(hass, reason=reason, pinned=False)
    await _check_preview(hass, monkeypatch, "tpa10", 2 * SIZE, expected)


@pytest.mark.parametrize(
    ("space", "expected"), [(2 * SIZE, GECKO), (2 * SIZE - 1, RELEASE)]
)
async def test_reinstall_over_a_panel_on_its_own_engine(
    hass, monkeypatch, space, expected
):
    """An update waits for room; a reinstall its owner asked for never does."""
    running = {"engine": "gecko", "version": "162.0"}
    _configured_panel(hass, reason="signer_mismatch", pinned=False, renderer=running)
    await _check_preview(hass, monkeypatch, "tpa10", space, expected)


async def _check_preview(hass, monkeypatch, device, space, expected):
    probe = flow._probe(
        "install_candidate",
        model="TPA10" if device == "tpa10" else "KFTRWI",
        device_name=device,
        primary_abi="arm64-v8a",
        serial="serial-123",
        android_sdk=28,
        available_bytes=space,
    )
    monkeypatch.setattr(
        config_flow.HaPaneldClient,
        "async_get_health",
        AsyncMock(side_effect=CannotConnectError),
    )
    set_everywhere(
        monkeypatch,
        config_flow,
        "async_probe_install_target",
        AsyncMock(return_value=probe),
    )
    monkeypatch.setattr(
        config_flow, "async_resolve_install_choice", AsyncMock(return_value=RELEASE)
    )
    form = await flow._start_step(hass, "add_panel")
    choose = await hass.config_entries.flow.async_configure(
        form["flow_id"], {CONF_ADDRESS: "Panel.local"}
    )
    confirm = await hass.config_entries.flow.async_configure(choose["flow_id"], {})
    assert confirm["step_id"] == (
        "confirm_reinstall_candidate"
        if device == "tpa10"
        else "confirm_install_candidate"
    )
    assert confirm["description_placeholders"]["sha256"] == expected.sha256


async def test_usb_changes_cached_artifact_only_for_matching_panel(
    hass, hass_client, monkeypatch
):
    assert await async_setup_component(hass, "http", {})
    browser_delivery.async_register_browser_delivery(hass)
    client = await hass_client()
    url = "/api/panel_assistant/usb/release"
    bundle = InstallReleaseBundle(
        RELEASE, SignedReleaseMetadata(b"sum", b"sig", b"desc", b"sig")
    )
    monkeypatch.setattr(
        browser_release_cache,
        "async_resolve_install_bundle_choice",
        AsyncMock(return_value=bundle),
    )
    downloaded = []

    async def download(hass, session, artifact, bundle_id):
        downloaded.append(artifact.sha256)
        return InstallArtifact(
            bundle_id, "/private/path", artifact.descriptor.apk_size, artifact.sha256
        )

    monkeypatch.setattr(
        browser_release_cache, "async_download_browser_artifact", download
    )
    panel = dict(
        model="KFTRWI",
        device="trona",
        sdk=28,
        abis=["arm64-v8a"],
        available_bytes=2 * SIZE,
        discovery_id=None,
        legacy_discovery_id=None,
    )
    initial = await (await client.post(url, json={})).json()
    assert initial["apk_sha256"] == RELEASE.sha256
    selected = await (await client.post(url, json={"panel": panel})).json()
    assert selected["apk_sha256"] == GECKO.sha256
    assert selected["default_sha256"] == RELEASE.sha256
    assert selected["renderer_abi"] == "arm64-v8a"
    assert selected["renderer_manifest"] == "bWFuaWZlc3Q="
    assert selected["renderer_signature"] == "c2lnbmF0dXJl"
    assert await (await client.post(url, json={"panel": panel})).json() == selected
    assert (
        await (
            await client.post(url, json={"panel": dict(panel, available_bytes=None)})
        ).json()
        == initial
    )
    assert (
        await client.post(url, json={"panel": dict(panel, renderer="gecko")})
    ).status == 400
    entry = _configured_panel(hass)
    configured = dict(
        panel, model="TPA10", device="tpa10", discovery_id=entry.unique_id
    )
    retry = await client.post(url, json={"panel": configured})
    assert retry.status == 200
    assert (await retry.json())["apk_sha256"] == GECKO.sha256
    assert (
        await client.post(url, json={"panel": dict(configured, available_bytes=None)})
    ).status == 503
    assert downloaded == [RELEASE.sha256, GECKO.sha256]
