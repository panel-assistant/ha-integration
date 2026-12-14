"""WebView delivery enforces each panel's profile ABI, provider and Chromium cap."""

from __future__ import annotations

import asyncio
import hashlib
import io
import struct
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant.client import HaPaneldClient, normalize_address
from custom_components.panel_assistant.const import CONF_TRANSPORT_USER_ID, DOMAIN
from custom_components.panel_assistant.profile_library import (
    DATA_PROFILES,
    ProfileLibrary,
)
from custom_components.panel_assistant.repairs_webview import async_update_webview
from custom_components.panel_assistant.status import parse_status_response
from custom_components.panel_assistant.update import (
    WEBVIEW_ONLY_SUFFIX,
    HaPaneldUpdateEntity,
)
from custom_components.panel_assistant.webview import (
    WebViewPolicy,
    async_provision_webview,
    supplied_webview_policy,
)
from custom_components.panel_assistant.webview_supply import (
    DATA_SUPPLY,
    WebViewSupply,
    inspect_webview_apk,
)

from .test_permission_repairs import HEALTH, _panel
from .test_update_finished_proofs import _session

pytest_plugins = ["tests.test_voice"]


def _build_axml(package_name: str, *, utf8: bool = False) -> bytes:
    """Build a minimal valid Android binary XML manifest with a package attribute."""
    strings = ["manifest", "package", package_name]
    pool_bytes = bytearray()
    offsets: list[int] = []
    for text in strings:
        offsets.append(len(pool_bytes))
        if utf8:
            encoded = text.encode("utf-8")
            pool_bytes.append(len(text))
            pool_bytes.append(len(encoded))
            pool_bytes.extend(encoded)
            pool_bytes.append(0)
        else:
            encoded = text.encode("utf-16le")
            pool_bytes.extend(struct.pack("<H", len(text)))
            pool_bytes.extend(encoded)
            pool_bytes.extend(b"\x00\x00")
    while len(pool_bytes) % 4:
        pool_bytes.append(0)
    header_size = 28
    strings_start = header_size + len(offsets) * 4
    pool_size = strings_start + len(pool_bytes)
    flags = (1 << 8) if utf8 else 0
    string_pool = (
        struct.pack(
            "<HHIIIIII",
            0x0001,
            header_size,
            pool_size,
            len(strings),
            0,
            flags,
            strings_start,
            0,
        )
        + b"".join(struct.pack("<I", off) for off in offsets)
        + bytes(pool_bytes)
    )
    # ResXMLTree_node (16B) + ResXMLTree_attrExt (20B) + 1 attribute (20B)
    attr = struct.pack("<iiiHBBi", -1, 1, 2, 8, 0, 0x03, 2)
    start_elem_hdr = struct.pack("<HHIii", 0x0102, 16, 16 + 20 + len(attr), 1, -1)
    attr_ext = struct.pack("<iiHHHHHH", -1, 0, 20, 20, 1, 0, 0, 0)
    start_elem = start_elem_hdr + attr_ext + attr
    total_size = 8 + len(string_pool) + len(start_elem)
    return struct.pack("<HHI", 0x0003, 8, total_size) + string_pool + start_elem


def _build_apk(
    package_name: str, abis: tuple[str, ...], *, utf8: bool = False
) -> bytes:
    """Create a real ZIP APK containing binary AndroidManifest.xml and ELF paths."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("AndroidManifest.xml", _build_axml(package_name, utf8=utf8))
        for abi in abis:
            archive.writestr(f"lib/{abi}/libwebviewchromium.so", b"\x7fELF")
    return buf.getvalue()


def _observation(
    *,
    profile_id: str,
    sdk: int,
    supported_abis: list[str],
    provider_package: str | None,
    candidate_package: str,
    candidate_abis: list[str],
    candidate_version: str,
    candidate_sha256: str = "c" * 64,
    candidate_size: int | None = None,
    candidate_min_sdk: int = 26,
    candidate_max_sdk: int | None = None,
    accepts_blob: bool = False,
    state: str | None = None,
    eligible: bool = True,
) -> dict[str, Any]:
    candidate: dict[str, Any] = {
        "package": candidate_package,
        "abis": candidate_abis,
        "version_name": candidate_version,
        "engine_version": candidate_version,
        "sha256": candidate_sha256,
        "min_sdk": candidate_min_sdk,
        "max_sdk": candidate_max_sdk,
    }
    if candidate_size is not None:
        candidate["size"] = candidate_size
    return {
        "schema": 1,
        "supported": True,
        "accepts_blob": accepts_blob,
        "eligible": eligible,
        "reason": None if eligible else "current",
        "profile_id": profile_id,
        "android_sdk": sdk,
        "supported_abis": supported_abis,
        "provider": {"package": provider_package} if provider_package else None,
        "candidate": candidate,
        "transaction": (
            {"state": state, "request_id": "req-1", "reason": None} if state else None
        ),
    }


def test_supplied_profiles_expose_exact_abi_provider_and_ceiling_policy() -> None:
    """Both repositories read the exact same profile webview constraints."""
    assert supplied_webview_policy("tpa10") == WebViewPolicy(
        abis=("armeabi-v7a",),
        providers=("com.android.webview",),
        max_major=None,
    )
    assert supplied_webview_policy("s9e") == WebViewPolicy(
        abis=("arm64-v8a", "armeabi-v7a"),
        providers=("com.android.webview",),
        max_major=None,
    )
    assert supplied_webview_policy("nspanel-pro") == WebViewPolicy(
        abis=("arm64-v8a", "armeabi-v7a"),
        providers=("com.android.webview",),
        max_major=138,
    )


@pytest.mark.parametrize("utf8", [False, True])
def test_apk_inspector_reads_manifest_package_and_native_abis(
    tmp_path: Path, utf8: bool
) -> None:
    apk_path = tmp_path / "webview.apk"
    apk_path.write_bytes(
        _build_apk("com.android.webview", ("armeabi-v7a",), utf8=utf8)
    )
    pkg, abis = inspect_webview_apk(str(apk_path))
    assert pkg == "com.android.webview"
    assert abis == frozenset({"armeabi-v7a"})


@pytest.mark.parametrize(
    ("label", "payload", "should_post"),
    [
        (
            "tpa10-valid-32bit",
            _observation(
                profile_id="tpa10",
                sdk=30,
                supported_abis=["armeabi-v7a", "armeabi"],
                provider_package="com.android.webview",
                candidate_package="com.android.webview",
                candidate_abis=["armeabi-v7a"],
                candidate_version="156.0.8078.47",
                candidate_min_sdk=29,
            ),
            True,
        ),
        (
            "tpa10-arm64-only-refused",
            _observation(
                profile_id="tpa10",
                sdk=30,
                supported_abis=["armeabi-v7a", "armeabi"],
                provider_package="com.android.webview",
                candidate_package="com.android.webview",
                candidate_abis=["arm64-v8a"],
                candidate_version="156.0.8078.47",
                candidate_min_sdk=29,
            ),
            False,
        ),
        (
            "tpa10-google-webview-refused",
            _observation(
                profile_id="tpa10",
                sdk=30,
                supported_abis=["armeabi-v7a", "armeabi"],
                provider_package="com.google.android.webview",
                candidate_package="com.google.android.webview",
                candidate_abis=["armeabi-v7a"],
                candidate_version="156.0.8078.47",
                candidate_min_sdk=29,
            ),
            False,
        ),
        (
            "s9e-32bit-only-refused",
            _observation(
                profile_id="s9e",
                sdk=30,
                supported_abis=["arm64-v8a", "armeabi-v7a", "armeabi"],
                provider_package="com.android.webview",
                candidate_package="com.android.webview",
                candidate_abis=["armeabi-v7a"],
                candidate_version="156.0.8078.47",
                candidate_min_sdk=29,
            ),
            False,
        ),
        (
            "tpa10-policy-abis-refuses-arm64-even-when-device-lists-arm64",
            _observation(
                profile_id="tpa10",
                sdk=30,
                supported_abis=["arm64-v8a", "armeabi-v7a"],
                provider_package="com.android.webview",
                candidate_package="com.android.webview",
                candidate_abis=["arm64-v8a"],
                candidate_version="156.0.8078.47",
                candidate_min_sdk=29,
            ),
            False,
        ),
        (
            "tpa10-policy-package-refuses-google-candidate-without-provider",
            _observation(
                profile_id="tpa10",
                sdk=30,
                supported_abis=["armeabi-v7a", "armeabi"],
                provider_package=None,
                candidate_package="com.google.android.webview",
                candidate_abis=["armeabi-v7a"],
                candidate_version="156.0.8078.47",
                candidate_min_sdk=29,
            ),
            False,
        ),
        (
            "nspanel-pro-above-chromium-138-refused",
            _observation(
                profile_id="nspanel-pro",
                sdk=27,
                supported_abis=["arm64-v8a", "armeabi-v7a"],
                provider_package="com.android.webview",
                candidate_package="com.android.webview",
                candidate_abis=["arm64-v8a", "armeabi-v7a"],
                candidate_version="150.0.7871.63",
                candidate_min_sdk=26,
            ),
            False,
        ),
    ],
)
async def test_first_install_provision_refuses_mismatched_abi_provider_and_ceiling(
    socket_enabled: None, label: str, payload: dict[str, Any], should_post: bool
) -> None:
    """First-install WebView provisioning calls real HTTP and blocks bad APKs."""
    requests: list[str] = []

    async def observe(_request: web.Request) -> web.Response:
        requests.append("GET")
        if len(requests) > 1:
            return web.json_response(
                {
                    **payload,
                    "eligible": False,
                    "transaction": {
                        "state": "installed",
                        "request_id": "req",
                        "reason": None,
                    },
                }
            )
        return web.json_response(payload)

    async def install(_request: web.Request) -> web.Response:
        requests.append("POST")
        return web.json_response(
            {
                **payload,
                "transaction": {
                    "state": "downloading",
                    "request_id": "req",
                    "reason": None,
                },
            },
            status=202,
        )

    app = web.Application()
    app.router.add_get("/api/v1/webview", observe)
    app.router.add_post("/api/v1/webview", install)
    async with TestServer(app, host="127.0.0.1") as server, ClientSession() as session:
        client = HaPaneldClient(session, normalize_address(f"127.0.0.1:{server.port}"))
        async with asyncio.timeout(5):
            await async_provision_webview(client, f"pa-install-{label}")

    assert requests.count("POST") == (1 if should_post else 0)


@pytest.mark.parametrize(
    ("apk_package", "apk_abis", "should_install"),
    [
        ("com.android.webview", ("armeabi-v7a",), True),
        ("com.android.webview", ("arm64-v8a",), False),
        ("com.google.android.webview", ("armeabi-v7a",), False),
    ],
)
async def test_update_webview_inspects_downloaded_apk_before_delivering_blob(
    hass: HomeAssistant,
    tmp_path: Path,
    apk_package: str,
    apk_abis: tuple[str, ...],
    should_install: bool,
) -> None:
    """Home Assistant inspects real APK bytes before delivering over webview.install."""
    assert await async_setup_component(hass, "http", {})
    entry, _coordinator = _panel(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_TRANSPORT_USER_ID: "owner"}
    )
    apk_bytes = _build_apk(apk_package, apk_abis)
    sha256 = hashlib.sha256(apk_bytes).hexdigest()
    supply_dir = tmp_path / "supply"
    supply_dir.mkdir()
    (supply_dir / f"{sha256}.apk").write_bytes(apk_bytes)
    hass.data.setdefault(DOMAIN, {})[DATA_SUPPLY] = WebViewSupply(
        hass, str(supply_dir)
    )

    observed_payload = _observation(
        profile_id="tpa10",
        sdk=30,
        supported_abis=["armeabi-v7a", "armeabi"],
        provider_package="com.android.webview",
        candidate_package="com.android.webview",
        candidate_abis=["armeabi-v7a"],
        candidate_version="156.0.8078.47",
        candidate_sha256=sha256,
        candidate_size=len(apk_bytes),
        candidate_min_sdk=29,
        accepts_blob=True,
    )
    operations: list[tuple[str, dict[str, Any] | None]] = []

    async def manage(
        _hass: HomeAssistant,
        _session: Any,
        op: str,
        *,
        args: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        operations.append((op, args))
        if op == "webview.install":
            return {
                **observed_payload,
                "eligible": False,
                "transaction": {
                    "state": "installed",
                    "request_id": args["request_id"] if args else "req",
                    "reason": None,
                },
            }
        return observed_payload

    with (
        patch(
            "custom_components.panel_assistant.repairs_webview.async_get_sessions"
        ) as sessions,
        patch(
            "custom_components.panel_assistant.repairs_webview.async_manage",
            manage,
        ),
    ):
        sessions.return_value.get.return_value = _session(entry)
        result = await async_update_webview(hass, entry.entry_id)

    assert result is None
    install_calls = [args for op, args in operations if op == "webview.install"]
    assert len(install_calls) == (1 if should_install else 0)
    if should_install:
        assert install_calls[0] is not None
        assert "blob" in install_calls[0]


async def test_custom_thinksmart_profile_policy_gates_update_entity_and_delivery(
    hass: HomeAssistant,
) -> None:
    """An assigned custom profile's WebView ABI, provider and 138 ceiling govern PA."""
    entry, coordinator = _panel(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_TRANSPORT_USER_ID: "owner"}
    )
    library = ProfileLibrary(hass)
    await library.async_load()
    thinksmart_yaml = """\
schema: 2
id: community.lenovo-thinksmart-view-lineageos
version: 0.4.0
display_name: Unofficial Lenovo ThinkSmart View (LineageOS)
soc_class: Qualcomm MSM8953
metadata:
  author: Community contributor
  license: Apache-2.0
  maturity: draft
requires:
  min_core_version: 1.0.0
  drivers:
    - access.android-su
    - screen.keyevent
    - sensor.android
    - update.webview
match:
  priority: 500
  fallback: false
  any:
    - priority: 950
      all:
        - field: device
          op: equals
          values:
            - starfire
platform:
  su_form: android
  app_can_su: true
hardware:
  led:
    mechanism: none
  screen_off: keyevent
provisioning:
  software:
    webview:
      abis:
        - armeabi-v7a
      providers:
        - com.android.webview
      max_major: 138
"""
    saved = await library.async_save(thinksmart_yaml, library.generation)
    await library.async_assign(
        "panel", entry.entry_id, saved["profile"]["key"], library.generation
    )
    hass.data.setdefault(DOMAIN, {})[DATA_PROFILES] = library

    over_cap = _observation(
        profile_id="community.lenovo-thinksmart-view-lineageos",
        sdk=27,
        supported_abis=["armeabi-v7a"],
        provider_package="com.android.webview",
        candidate_package="com.android.webview",
        candidate_abis=["arm64-v8a", "armeabi-v7a"],
        candidate_version="139.0.7258.0",
    )
    valid_138 = _observation(
        profile_id="community.lenovo-thinksmart-view-lineageos",
        sdk=27,
        supported_abis=["armeabi-v7a"],
        provider_package="com.android.webview",
        candidate_package="com.android.webview",
        candidate_abis=["arm64-v8a", "armeabi-v7a"],
        candidate_version="138.0.7204.63",
        candidate_max_sdk=28,
    )

    # Update entity suppresses WebView-only offer when candidate exceeds max_major 138,
    # and offers it when Chromium 138 matches the ThinkSmart View policy.
    update_coordinator = SimpleNamespace(
        async_add_listener=lambda _cb: (lambda: None),
        data=None,
    )
    release = SimpleNamespace(
        data=SimpleNamespace(
            version=HEALTH.version, tag=f"v{HEALTH.version}", descriptor=None
        ),
        candidates_for=lambda _pkg: (),
        async_add_listener=lambda _cb: (lambda: None),
    )
    entity = HaPaneldUpdateEntity(
        entry.entry_id, coordinator, update_coordinator, release=release
    )
    entity.hass = hass
    entity._has_install_route = lambda: True  # type: ignore[method-assign]

    def set_webview(payload: dict[str, Any]) -> None:
        import json

        coordinator.data = SimpleNamespace(
            health=HEALTH,
            status=parse_status_response(
                json.dumps({"warnings": [], "capabilities": [], "webview": payload})
            ),
        )

    set_webview(over_cap)
    assert entity.latest_version == HEALTH.version

    set_webview(valid_138)
    assert entity.latest_version == f"{HEALTH.version}{WEBVIEW_ONLY_SUFFIX}"

    # async_update_webview refuses the over-cap candidate without webview.install.
    manage = AsyncMock(return_value=over_cap)
    with (
        patch(
            "custom_components.panel_assistant.repairs_webview.async_get_sessions"
        ) as sessions,
        patch(
            "custom_components.panel_assistant.repairs_webview.async_manage",
            manage,
        ),
    ):
        sessions.return_value.get.return_value = _session(entry)
        assert await async_update_webview(hass, entry.entry_id) is None

    assert [call.args[2] for call in manage.await_args_list] == ["webview.observe"]
