"""WebView delivery enforces each panel's profile ABI, provider and Chromium cap."""

# ruff: noqa: F401, F811 -- shared HA and authenticated native-session fixtures.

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
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant.client import HaPaneldClient, normalize_address
from custom_components.panel_assistant.const import CONF_TRANSPORT_USER_ID, DOMAIN
from custom_components.panel_assistant.profile_convergence import ProfileConvergence
from custom_components.panel_assistant.profile_library import ProfileLibrary
from custom_components.panel_assistant.repairs_webview import async_update_webview
from custom_components.panel_assistant.runtime import DATA_PROFILES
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
from .test_profile_convergence import (
    NativeProfiles,
    SessionPanel,
    entry,
    panel,
    session_panels,
)
from .test_update_finished_proofs import _session

pytest_plugins = ["tests.test_voice"]


def _build_axml(
    package_name: str,
    *,
    version_name: str | None = "138.0.7204.63",
    utf8: bool = False,
) -> bytes:
    """Build a minimal binary AndroidManifest.xml with package and versionName."""
    android_ns = "http://schemas.android.com/apk/res/android"
    strings = ["versionName", "manifest", "package", package_name, android_ns]
    if version_name is not None:
        strings.append(version_name)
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
    # RES_XML_RESOURCE_MAP_TYPE mapping index 0 ("versionName") to android:versionName.
    res_map = struct.pack("<HHII", 0x0180, 8, 12, 0x0101021C)
    attrs = [struct.pack("<iiiHBBi", -1, 2, 3, 8, 0, 0x03, 3)]
    if version_name is not None:
        attrs.append(struct.pack("<iiiHBBi", 4, 0, 5, 8, 0, 0x03, 5))
    attr_bytes = b"".join(attrs)
    start_elem_hdr = struct.pack("<HHIii", 0x0102, 16, 16 + 20 + len(attr_bytes), 1, -1)
    attr_ext = struct.pack("<iiHHHHHH", -1, 1, 20, 20, len(attrs), 0, 0, 0)
    start_elem = start_elem_hdr + attr_ext + attr_bytes
    total_size = 8 + len(string_pool) + len(res_map) + len(start_elem)
    return (
        struct.pack("<HHI", 0x0003, 8, total_size) + string_pool + res_map + start_elem
    )


def _build_apk(
    package_name: str,
    abis: tuple[str, ...],
    *,
    version_name: str | None = "138.0.7204.63",
    utf8: bool = False,
) -> bytes:
    """Create a real ZIP APK containing binary AndroidManifest.xml and ELF paths."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "AndroidManifest.xml",
            _build_axml(package_name, version_name=version_name, utf8=utf8),
        )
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
        _build_apk(
            "com.android.webview",
            ("armeabi-v7a",),
            version_name="138.0.7204.63",
            utf8=utf8,
        )
    )
    pkg, abis, version_name = inspect_webview_apk(str(apk_path))
    assert pkg == "com.android.webview"
    assert abis == frozenset({"armeabi-v7a"})
    assert version_name == "138.0.7204.63"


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
    (
        "profile_id",
        "supported_abis",
        "apk_package",
        "apk_abis",
        "apk_version",
        "expected_result",
    ),
    [
        (
            "tpa10",
            ["armeabi-v7a", "armeabi"],
            "com.android.webview",
            ("armeabi-v7a",),
            "156.0.8078.47",
            None,
        ),
        (
            "tpa10",
            ["armeabi-v7a", "armeabi"],
            "com.android.webview",
            ("arm64-v8a",),
            "156.0.8078.47",
            "unsupported_abi",
        ),
        (
            "tpa10",
            ["armeabi-v7a", "armeabi"],
            "com.google.android.webview",
            ("armeabi-v7a",),
            "156.0.8078.47",
            "different_provider",
        ),
        (
            "nspanel-pro",
            ["arm64-v8a", "armeabi-v7a"],
            "com.android.webview",
            ("arm64-v8a", "armeabi-v7a"),
            "139.0.7258.143",
            "unsupported_sdk",
        ),
    ],
)
async def test_update_webview_inspects_downloaded_apk_before_delivering_blob(
    hass: HomeAssistant,
    tmp_path: Path,
    profile_id: str,
    supported_abis: list[str],
    apk_package: str,
    apk_abis: tuple[str, ...],
    apk_version: str,
    expected_result: str | None,
) -> None:
    """Inspect real APK bytes (ABI, package, versionName) before blob delivery."""
    assert await async_setup_component(hass, "http", {})
    entry, _coordinator = _panel(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_TRANSPORT_USER_ID: "owner"}
    )
    apk_bytes = _build_apk(apk_package, apk_abis, version_name=apk_version)
    sha256 = hashlib.sha256(apk_bytes).hexdigest()
    supply_dir = tmp_path / "supply"
    supply_dir.mkdir()
    (supply_dir / f"{sha256}.apk").write_bytes(apk_bytes)
    hass.data.setdefault(DOMAIN, {})[DATA_SUPPLY] = WebViewSupply(hass, str(supply_dir))

    # Candidate metadata passes policy so only real APK inspection catches bad APKs.
    observed_payload = _observation(
        profile_id=profile_id,
        sdk=27 if profile_id == "nspanel-pro" else 30,
        supported_abis=supported_abis,
        provider_package="com.android.webview",
        candidate_package="com.android.webview",
        candidate_abis=supported_abis[:2]
        if profile_id == "nspanel-pro"
        else ["armeabi-v7a"],
        candidate_version="138.0.7204.63",
        candidate_sha256=sha256,
        candidate_size=len(apk_bytes),
        candidate_min_sdk=26,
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

    assert result == expected_result
    should_install = expected_result is None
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
        async_add_listener=lambda _cb: lambda: None,
        data=None,
    )
    release = SimpleNamespace(
        data=SimpleNamespace(
            version=HEALTH.version, tag=f"v{HEALTH.version}", descriptor=None
        ),
        candidates_for=lambda _pkg: (),
        async_add_listener=lambda _cb: lambda: None,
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
        assert await async_update_webview(hass, entry.entry_id) == "unsupported_sdk"

    assert [call.args[2] for call in manage.await_args_list] == ["webview.observe"]


async def test_standalone_webview_update_entity_raises_visible_refusal_without_install(
    hass: HomeAssistant,
    tmp_path: Path,
) -> None:
    """Standalone WebView update refuses bad APKs visibly instead of completing."""
    import json

    assert await async_setup_component(hass, "http", {})
    entry, coordinator = _panel(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_TRANSPORT_USER_ID: "owner"}
    )
    # Metadata passes nspanel-pro's Chromium 138 cap, but the APK manifest is 139.
    apk_bytes = _build_apk(
        "com.android.webview",
        ("arm64-v8a", "armeabi-v7a"),
        version_name="139.0.7258.143",
    )
    sha256 = hashlib.sha256(apk_bytes).hexdigest()
    supply_dir = tmp_path / "supply"
    supply_dir.mkdir()
    (supply_dir / f"{sha256}.apk").write_bytes(apk_bytes)
    hass.data.setdefault(DOMAIN, {})[DATA_SUPPLY] = WebViewSupply(hass, str(supply_dir))

    payload = _observation(
        profile_id="nspanel-pro",
        sdk=27,
        supported_abis=["arm64-v8a", "armeabi-v7a"],
        provider_package="com.android.webview",
        candidate_package="com.android.webview",
        candidate_abis=["arm64-v8a", "armeabi-v7a"],
        candidate_version="138.0.7204.63",
        candidate_sha256=sha256,
        candidate_size=len(apk_bytes),
        candidate_min_sdk=26,
        accepts_blob=True,
    )
    coordinator.async_request_refresh = AsyncMock()  # type: ignore[method-assign]
    coordinator.data = SimpleNamespace(
        health=HEALTH,
        status=parse_status_response(
            json.dumps({"warnings": [], "capabilities": [], "webview": payload})
        ),
    )
    update_coordinator = SimpleNamespace(
        async_add_listener=lambda _cb: lambda: None,
        data=None,
    )
    release = SimpleNamespace(
        data=SimpleNamespace(
            version=HEALTH.version, tag=f"v{HEALTH.version}", descriptor=None
        ),
        candidates_for=lambda _pkg: (),
        async_add_listener=lambda _cb: lambda: None,
    )
    entity = HaPaneldUpdateEntity(
        entry.entry_id, coordinator, update_coordinator, release=release
    )
    entity.hass = hass
    entity._has_install_route = lambda: True  # type: ignore[method-assign]
    entity.async_write_ha_state = lambda: None  # type: ignore[method-assign]
    assert entity.latest_version == f"{HEALTH.version}{WEBVIEW_ONLY_SUFFIX}"

    manage = AsyncMock(return_value=payload)
    session = _session(entry)
    with (
        patch(
            "custom_components.panel_assistant.update.async_get_sessions"
        ) as update_sessions,
        patch(
            "custom_components.panel_assistant.repairs_webview.async_get_sessions"
        ) as webview_sessions,
        patch(
            "custom_components.panel_assistant.repairs_webview.async_manage",
            manage,
        ),
        patch(
            "custom_components.panel_assistant.update.async_clear_update_failure_if_installed",
            new_callable=AsyncMock,
        ) as clear_failure,
        pytest.raises(HomeAssistantError, match="unsupported_sdk"),
    ):
        update_sessions.return_value.get.return_value = session
        webview_sessions.return_value.get.return_value = session
        await entity.async_install(version=None, backup=False)

    assert [call.args[2] for call in manage.await_args_list] == ["webview.observe"]
    clear_failure.assert_not_awaited()


async def test_type_assigned_custom_profile_applies_on_first_install_and_activation(
    hass: HomeAssistant,
    socket_enabled: None,
) -> None:
    """First-install and post-activation both resolve the canonical revision."""
    import json

    entry, coordinator = _panel(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_TRANSPORT_USER_ID: "owner"}
    )
    library = ProfileLibrary(hass)
    await library.async_load()
    custom_rev1 = """\
schema: 2
id: custom.tpa10-capped
version: 1.0.0
display_name: Custom TPA10 Capped
soc_class: rk3566
metadata:
  author: Maintainer
  license: Apache-2.0
  maturity: draft
requires:
  min_core_version: 1.1.0-rc1
  drivers:
    - update.webview
match:
  priority: 500
  fallback: false
  any:
    - priority: 1000
      all:
        - field: model
          op: equals
          values:
            - tpa10
platform:
  su_form: android
  app_can_su: false
hardware:
  led:
    mechanism: none
  screen_off: daemon-blpower
provisioning:
  software:
    webview:
      abis:
        - armeabi-v7a
      providers:
        - com.android.webview
      max_major: 140
"""
    custom_rev2 = custom_rev1.replace("version: 1.0.0", "version: 1.0.1").replace(
        "max_major: 140", "max_major: 138"
    )
    saved1 = await library.async_save(custom_rev1, library.generation)
    await library.async_assign(
        "type", "tpa10", saved1["profile"]["key"], library.generation
    )
    # Edit the assigned logical profile so its head revision tightens max_major to 138.
    saved2 = await library.async_save(
        custom_rev2,
        library.generation,
        edit_key=saved1["profile"]["key"],
    )
    hass.data.setdefault(DOMAIN, {})[DATA_PROFILES] = library

    # Path A: first-install provisioning receives bundled profile_id="tpa10" and must
    # enforce the type-assigned custom profile's head revision (max_major: 138).
    over_rev2_first_install = _observation(
        profile_id="tpa10",
        sdk=30,
        supported_abis=["armeabi-v7a"],
        provider_package="com.android.webview",
        candidate_package="com.android.webview",
        candidate_abis=["armeabi-v7a"],
        candidate_version="139.0.7258.0",
    )
    first_install_requests: list[str] = []

    async def observe(_request: web.Request) -> web.Response:
        first_install_requests.append("GET")
        return web.json_response(over_rev2_first_install)

    async def install(_request: web.Request) -> web.Response:
        first_install_requests.append("POST")
        return web.json_response(over_rev2_first_install, status=202)

    app = web.Application()
    app.router.add_get("/api/v1/webview", observe)
    app.router.add_post("/api/v1/webview", install)
    async with TestServer(app, host="127.0.0.1") as server, ClientSession() as session:
        client = HaPaneldClient(session, normalize_address(f"127.0.0.1:{server.port}"))
        async with asyncio.timeout(5):
            await async_provision_webview(client, "pa-install-type-custom", hass=hass)
    assert first_install_requests == ["GET"]

    # Path B: after the type-assigned custom profile activates on the panel, the panel
    # reports profile_id="custom.tpa10-capped" (not "tpa10"). Canonical resolution via
    # the panel's recorded catalog must still enforce rev 2's max_major: 138.
    stock_tpa10 = next(
        p for p in library.view()["profiles"] if p["ref"]["id"] == "tpa10"
    )
    recorded_catalog = {
        "catalog_revision": 3,
        "profiles": [
            {
                "ref": stock_tpa10["ref"],
                "origin": "bundled",
                "compatible": True,
                "matches_this_device": True,
            },
            {
                "ref": saved2["profile"]["ref"],
                "origin": "imported",
                "compatible": True,
                "matches_this_device": True,
            },
        ],
        "selection": {"mode": "pinned", "ref": saved2["profile"]["ref"]},
        "active": {
            "ref": saved2["profile"]["ref"],
            "origin": "imported",
            "compatible": True,
            "matches_this_device": True,
        },
        "activation": {"state": "active"},
    }
    session_obj = _session(entry)
    intent = await library.async_follow_intent(entry.entry_id, recorded_catalog)
    assert intent is not None
    assert intent["ref"] == saved2["profile"]["ref"]

    post_activation = _observation(
        profile_id="custom.tpa10-capped",
        sdk=30,
        supported_abis=["armeabi-v7a"],
        provider_package="com.android.webview",
        candidate_package="com.android.webview",
        candidate_abis=["armeabi-v7a"],
        candidate_version="139.0.7258.0",
    )
    coordinator.async_request_refresh = AsyncMock()  # type: ignore[method-assign]
    coordinator.data = SimpleNamespace(
        health=HEALTH,
        status=parse_status_response(
            json.dumps({"warnings": [], "capabilities": [], "webview": post_activation})
        ),
    )
    update_coordinator = SimpleNamespace(
        async_add_listener=lambda _cb: lambda: None,
        data=None,
    )
    release = SimpleNamespace(
        data=SimpleNamespace(
            version=HEALTH.version, tag=f"v{HEALTH.version}", descriptor=None
        ),
        candidates_for=lambda _pkg: (),
        async_add_listener=lambda _cb: lambda: None,
    )
    entity = HaPaneldUpdateEntity(
        entry.entry_id, coordinator, update_coordinator, release=release
    )
    entity.hass = hass
    entity._has_install_route = lambda: True  # type: ignore[method-assign]
    assert entity.latest_version == HEALTH.version

    manage = AsyncMock(return_value=post_activation)
    with (
        patch(
            "custom_components.panel_assistant.repairs_webview.async_get_sessions"
        ) as sessions,
        patch(
            "custom_components.panel_assistant.repairs_webview.async_manage",
            manage,
        ),
    ):
        sessions.return_value.get.return_value = session_obj
        assert await async_update_webview(hass, entry.entry_id) == "unsupported_sdk"
    assert [call.args[2] for call in manage.await_args_list] == ["webview.observe"]


@pytest.mark.parametrize("profile_id", ["tpa10", "smt1019"])
async def test_convergence_gates_supplied_webview_policy_profile_for_older_app_builds(
    hass: HomeAssistant,
    entry: Any,
    session_panels: list[SessionPanel],
    hass_ws_client: Any,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    profile_id: str,
) -> None:
    """v1.0.8 panels stay unsupported instead of rejected until 1.1.0-rc1.

    tpa10 also lists renderers, which older builds cannot read; smt1019 is
    held back by its minimum app version alone.
    """
    from copy import deepcopy

    from custom_components.panel_assistant.device_profiles import (
        async_get_profile_library,
    )
    from custom_components.panel_assistant.profile_convergence import (
        async_get_profile_convergence,
    )
    from custom_components.panel_assistant.transport_sessions import async_get_sessions

    from .test_embed import HELLO, _connect_panel

    if existing := async_get_profile_convergence(hass):
        await existing.async_stop()
    library = await async_get_profile_library(hass)

    stock = next(
        library.get(p["key"])
        for p in library.view()["profiles"]
        if p["ref"]["id"] == profile_id
    )
    older_ref = {"id": profile_id, "revision": "1" * 64}
    older_summary = {
        "ref": older_ref,
        "origin": "bundled",
        "compatible": True,
        "matches_this_device": True,
        "content_version": "2.0.5",
    }
    observed = {
        "catalog_revision": 4,
        "profiles": [deepcopy(older_summary)],
        "selection": {"mode": "auto"},
        "active": deepcopy(older_summary),
        "activation": {"state": "active"},
    }
    native = NativeProfiles()
    native.status = deepcopy(observed)
    v108_panel = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
        {
            **HELLO,
            "app": {**HELLO["app"], "version": "1.0.8", "version_code": 2845},
            "managed_profiles": {"version": 1},
        },
    )
    native.serve(v108_panel)
    worker = ProfileConvergence(hass, library)
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        status = library.convergence(entry.entry_id)
        assert status["state"] == "unsupported"
        assert status["source"] == "supplied"
        assert status["desired_ref"] == stock["ref"]
        assert native.applies == []

        # Once upgraded to the required core version, convergence applies cleanly.
        required_version = "1.1.0-rc2" if profile_id == "tpa10" else "1.1.0-rc1"
        await v108_panel.ws.close()
        upgraded_panel = await _connect_panel(
            hass,
            hass_ws_client,
            hass_client,
            session_panels,
            entry,
            hass_read_only_user.id,
            hass_read_only_access_token,
            {
                **HELLO,
                "app": {
                    **HELLO["app"],
                    "version": required_version,
                    "version_code": 93280,
                },
                "managed_profiles": {"version": 1},
            },
        )
        native.serve(upgraded_panel)

        async def apply_stock(event: dict[str, Any]) -> dict[str, Any]:
            args = deepcopy(event["args"])
            native.applies.append(args)
            native.receipt = {
                key: args[key] for key in ("assignment_id", "intent_id", "sequence")
            }
            native.receipt.update(ref=stock["ref"], state="applied")
            native.status["selection"] = {"mode": "pinned", "ref": stock["ref"]}
            native.status["active"] = {
                "ref": stock["ref"],
                "origin": "imported",
                "compatible": True,
                "matches_this_device": True,
            }
            native.status["activation"] = {"state": "active"}
            return native.result()

        upgraded_panel.answers["profiles.managed_apply"] = apply_stock
        worker.changed(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert len(native.applies) == 1
        assert native.applies[0]["body"] == stock["yaml"]
        assert library.convergence(entry.entry_id)["state"] == "applied"
    finally:
        await worker.async_stop()


async def test_usb_webview_admit_endpoint_enforces_canonical_profile_policy(
    hass: HomeAssistant,
    hass_client: Any,
) -> None:
    """USB installer WebView admission enforces PA's canonical profile policy."""
    from custom_components.panel_assistant.browser_delivery import (
        async_register_browser_delivery,
    )

    assert await async_setup_component(hass, "http", {})
    async_register_browser_delivery(hass)
    library = ProfileLibrary(hass)
    await library.async_load()
    tpa10_capped_yaml = """\
schema: 2
id: custom.tpa10-usb-cap
version: 1.0.0
display_name: Custom TPA10 USB Cap
soc_class: rk3566
metadata:
  author: Maintainer
  license: Apache-2.0
  maturity: draft
requires:
  min_core_version: 1.1.0-rc1
  drivers:
    - update.webview
match:
  priority: 500
  fallback: false
  any:
    - priority: 1000
      all:
        - field: model
          op: equals
          values:
            - tpa10
platform:
  su_form: android
  app_can_su: false
hardware:
  led:
    mechanism: none
  screen_off: daemon-blpower
provisioning:
  software:
    webview:
      abis:
        - armeabi-v7a
      providers:
        - com.android.webview
      max_major: 138
"""
    saved = await library.async_save(tpa10_capped_yaml, library.generation)
    await library.async_assign(
        "type", "tpa10", saved["profile"]["key"], library.generation
    )
    hass.data.setdefault(DOMAIN, {})[DATA_PROFILES] = library

    client = await hass_client()
    new_panel_identity = {
        "discovery_id": "1" * 64,
        "legacy_discovery_id": None,
    }
    # Released TPA10 Chromium 156 pin is refused by the type-assigned 138 cap.
    refused_cap = await client.post(
        "/api/panel_assistant/usb/webview_admit",
        json={
            "observation": _observation(
                profile_id="tpa10",
                sdk=30,
                supported_abis=["armeabi-v7a"],
                provider_package="com.android.webview",
                candidate_package="com.android.webview",
                candidate_abis=["armeabi-v7a"],
                candidate_version="156.0.8078.47",
            ),
            "identity": new_panel_identity,
        },
    )
    assert refused_cap.status == 200
    assert await refused_cap.json() == {
        "admitted": False,
        "reason": "unsupported_sdk",
    }

    # Wrong ABI on TPA10 is refused.
    refused_abi = await client.post(
        "/api/panel_assistant/usb/webview_admit",
        json={
            "observation": _observation(
                profile_id="tpa10",
                sdk=30,
                supported_abis=["armeabi-v7a"],
                provider_package="com.android.webview",
                candidate_package="com.android.webview",
                candidate_abis=["arm64-v8a"],
                candidate_version="138.0.7204.63",
            ),
            "identity": new_panel_identity,
        },
    )
    assert refused_abi.status == 200
    assert await refused_abi.json() == {
        "admitted": False,
        "reason": "unsupported_abi",
    }

    # Compliant 32-bit com.android.webview Chromium 138 is admitted.
    admitted = await client.post(
        "/api/panel_assistant/usb/webview_admit",
        json={
            "observation": _observation(
                profile_id="tpa10",
                sdk=30,
                supported_abis=["armeabi-v7a"],
                provider_package="com.android.webview",
                candidate_package="com.android.webview",
                candidate_abis=["armeabi-v7a"],
                candidate_version="138.0.7204.63",
            ),
            "identity": new_panel_identity,
        },
    )
    assert admitted.status == 200
    assert await admitted.json() == {"admitted": True, "reason": None}

    # Malformed observation or missing identity is rejected with 400.
    bad = await client.post(
        "/api/panel_assistant/usb/webview_admit",
        json={"observation": {"schema": 99}, "identity": new_panel_identity},
    )
    assert bad.status == 400
    missing_identity = await client.post(
        "/api/panel_assistant/usb/webview_admit",
        json={
            "observation": _observation(
                profile_id="tpa10",
                sdk=30,
                supported_abis=["armeabi-v7a"],
                provider_package="com.android.webview",
                candidate_package="com.android.webview",
                candidate_abis=["armeabi-v7a"],
                candidate_version="138.0.7204.63",
            )
        },
    )
    assert missing_identity.status == 400


async def test_policy_tightened_during_mirror_fetch_refuses_before_webview_install(
    hass: HomeAssistant,
    tmp_path: Path,
) -> None:
    """Re-resolving live policy after mirror fetch blocks delivery when cap tightens."""
    import contextlib

    assert await async_setup_component(hass, "http", {})
    panel_entry, _coordinator = _panel(hass)
    hass.config_entries.async_update_entry(
        panel_entry, data={**panel_entry.data, CONF_TRANSPORT_USER_ID: "owner"}
    )
    library = ProfileLibrary(hass)
    await library.async_load()
    hass.data.setdefault(DOMAIN, {})[DATA_PROFILES] = library

    # Initially TPA10 has no max_major cap, so major 139 passes the pre-fetch check.
    apk_bytes = _build_apk(
        "com.android.webview",
        ("armeabi-v7a",),
        version_name="139.0.7258.143",
    )
    sha256 = hashlib.sha256(apk_bytes).hexdigest()
    supply_dir = tmp_path / "supply"
    supply_dir.mkdir()
    apk_file = supply_dir / f"{sha256}.apk"
    apk_file.write_bytes(apk_bytes)
    tightened_yaml = """\
schema: 2
id: custom.tpa10-tightened
version: 1.0.0
display_name: TPA10 Tightened Mid-Fetch
soc_class: rk3566
metadata:
  author: Maintainer
  license: Apache-2.0
  maturity: draft
requires:
  min_core_version: 1.1.0-rc1
  drivers:
    - update.webview
match:
  priority: 500
  fallback: false
  any:
    - priority: 1000
      all:
        - field: model
          op: equals
          values:
            - tpa10
platform:
  su_form: android
  app_can_su: false
hardware:
  led:
    mechanism: none
  screen_off: daemon-blpower
provisioning:
  software:
    webview:
      abis:
        - armeabi-v7a
      providers:
        - com.android.webview
      max_major: 138
"""

    class _TighteningSupply(WebViewSupply):
        @contextlib.asynccontextmanager
        async def async_lease(self, digest: str, size: int) -> Any:
            # While mirror acquisition awaits, the owner tightens TPA10's cap to 138.
            saved = await library.async_save(tightened_yaml, library.generation)
            await library.async_assign(
                "panel",
                panel_entry.entry_id,
                saved["profile"]["key"],
                library.generation,
            )
            async with super().async_lease(digest, size) as path:
                yield path

    supply = _TighteningSupply(hass, str(supply_dir))
    hass.data.setdefault(DOMAIN, {})[DATA_SUPPLY] = supply

    observed_139 = _observation(
        profile_id="tpa10",
        sdk=30,
        supported_abis=["armeabi-v7a"],
        provider_package="com.android.webview",
        candidate_package="com.android.webview",
        candidate_abis=["armeabi-v7a"],
        candidate_version="139.0.7258.143",
        candidate_sha256=sha256,
        candidate_size=len(apk_bytes),
        accepts_blob=True,
    )
    manage = AsyncMock(return_value=observed_139)
    with (
        patch(
            "custom_components.panel_assistant.repairs_webview.async_get_sessions"
        ) as sessions,
        patch(
            "custom_components.panel_assistant.repairs_webview.async_manage",
            manage,
        ),
    ):
        sessions.return_value.get.return_value = _session(panel_entry)
        result = await async_update_webview(hass, panel_entry.entry_id)

    assert result == "unsupported_sdk"
    assert [call.args[2] for call in manage.await_args_list] == ["webview.observe"]


async def test_missing_installer_copy_blocks_legacy_popup_and_gates_capable_popup(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_client: Any,
    aioclient_mock: Any,
) -> None:
    """When /{version}/ is 404, root fallback blocks 1.0.9 popups before handoff."""
    import asyncio
    import json
    from pathlib import Path as FsPath

    from custom_components.panel_assistant import browser_panel
    from custom_components.panel_assistant.browser_delivery import (
        async_register_browser_delivery,
    )
    from custom_components.panel_assistant.const import INTEGRATION_VERSION

    assert await async_setup_component(hass, "http", {})
    await browser_panel.async_register_browser_panel(hass)
    async_register_browser_delivery(hass)
    library = ProfileLibrary(hass)
    await library.async_load()
    tpa10_capped_yaml = """\
schema: 2
id: custom.tpa10-usb-fallback-cap
version: 1.0.0
display_name: Custom TPA10 Fallback Cap
soc_class: rk3566
metadata:
  author: Maintainer
  license: Apache-2.0
  maturity: draft
requires:
  min_core_version: 1.1.0-rc1
  drivers:
    - update.webview
match:
  priority: 500
  fallback: false
  any:
    - priority: 1000
      all:
        - field: model
          op: equals
          values:
            - tpa10
platform:
  su_form: android
  app_can_su: false
hardware:
  led:
    mechanism: none
  screen_off: daemon-blpower
provisioning:
  software:
    webview:
      abis:
        - armeabi-v7a
      providers:
        - com.android.webview
      max_major: 138
"""
    saved = await library.async_save(tpa10_capped_yaml, library.generation)
    await library.async_assign(
        "type", "tpa10", saved["profile"]["key"], library.generation
    )
    hass.data.setdefault(DOMAIN, {})[DATA_PROFILES] = library

    # Missing /{version}/ returns 404 -> WS resolves PUBLISHED_INSTALLER_ROOT.
    aioclient_mock.head(
        f"https://install.panel-assistant.io/{INTEGRATION_VERSION}/",
        status=404,
    )
    ws = await hass_ws_client(hass)
    await ws.send_json_auto_id({"type": "panel_assistant/installer_url"})
    ws_reply = await ws.receive_json()
    assert ws_reply["success"], ws_reply
    resolved_url = ws_reply["result"]["url"]
    assert resolved_url == browser_panel.PUBLISHED_INSTALLER_ROOT

    # Real HA USB WebView admission endpoint refuses TPA10 Chromium 156 under cap 138.
    tpa10_156 = _observation(
        profile_id="tpa10",
        sdk=30,
        supported_abis=["armeabi-v7a"],
        provider_package="com.android.webview",
        candidate_package="com.android.webview",
        candidate_abis=["armeabi-v7a"],
        candidate_version="156.0.8078.47",
    )
    http_client = await hass_client()
    panel_identity = {"discovery_id": "2" * 64, "legacy_discovery_id": None}
    admit_resp = await http_client.post(
        "/api/panel_assistant/usb/webview_admit",
        json={"observation": tpa10_156, "identity": panel_identity},
    )
    assert admit_resp.status == 200
    admit_body = await admit_resp.json()
    assert admit_body == {"admitted": False, "reason": "unsupported_sdk"}

    # Replay the real JS opener + popup callers against the resolved fallback URL.
    frontend_src = (
        FsPath(browser_panel.__file__).parent / "frontend" / "src"
    ).resolve()
    ha_handoff_uri = json.dumps((frontend_src / "ha-release-handoff.mjs").as_uri())
    rel_handoff_uri = json.dumps((frontend_src / "release-handoff.mjs").as_uri())
    webview_uri = json.dumps((frontend_src / "webview.mjs").as_uri())
    script = f"""
import assert from 'node:assert/strict';
import {{ webcrypto }} from 'node:crypto';
import {{ startReleaseHandoff }} from {ha_handoff_uri};
import {{
  handoffOptions,
  receiveReleaseHandoff,
  requestWebViewAdmission,
}} from {rel_handoff_uri};
import {{ provisionUsbWebView }} from {webview_uri};

const resolvedUrl = {json.dumps(resolved_url)};
const admitBody = {json.dumps(admit_body)};
const tpa10_156 = {json.dumps(tpa10_156)};
const panelIdentity = {json.dumps(panel_identity)};
const metadata = {{
  id: 'a'.repeat(32), tag: 'v1.2.3', checksum: btoa('checksum'),
  checksum_signature: btoa('s'.repeat(256)), descriptor: btoa('{{}}'),
  descriptor_signature: btoa('d'.repeat(256)), apk_size: 3, apk_sha256: 'b'.repeat(64),
}};
const jsonResp = value => new Response(JSON.stringify(value), {{
  status: 200, headers: {{ 'Content-Type': 'application/json' }},
}});
const tick = () => new Promise(resolve => setImmediate(resolve));

// 1) Legacy v1.0.9 popup at PUBLISHED_INSTALLER_ROOT: blocked before handoff.
const haListeners = new Set(), popupListeners = new Set();
const legacyCalls = [], legacyMessages = [];
let openedUrl;
let closes = 0;
const child = {{
  closed: false,
  close() {{ closes++; }},
  postMessage(data) {{
    legacyMessages.push(data);
    for (const fn of [...popupListeners]) {{
      fn({{ source: openerProxy, origin: 'http://ha.example:8123', data }});
    }}
  }},
}};
const openerProxy = {{
  closed: false,
  postMessage(data) {{
    for (const fn of [...haListeners]) {{
      fn({{ source: child, origin: new URL(resolvedUrl).origin, data }});
    }}
  }},
}};
const haWindow = {{
  crypto: webcrypto, location: {{ origin: 'http://ha.example:8123' }},
  addEventListener: (type, fn) => {{ if (type === 'message') haListeners.add(fn); }},
  removeEventListener: (_, fn) => haListeners.delete(fn),
  open: url => {{ openedUrl = new URL(url); return child; }},
}};
const legacy = startReleaseHandoff(
  {{
    fetchWithAuth: async (...a) => {{
      legacyCalls.push(a);
      return jsonResp(metadata);
    }},
  }},
  resolvedUrl,
  {{ windowObject: haWindow }},
);
const legacyNonce = new URLSearchParams(openedUrl.hash.slice(1)).get('nonce');
openerProxy.postMessage({{ type: 'ha-paneld/usb-ready', nonce: legacyNonce }});
let legacyCode = null;
try {{ await legacy.completion; }} catch (e) {{ legacyCode = e.code; }}
assert.equal(legacyCode, 'unavailable');
assert.equal(legacyCalls.length, 0);
assert.deepEqual(
  legacyMessages.map(({{ type, code }}) => [type, code]),
  [['ha-paneld/usb-stopped', 'unavailable']],
);
assert.equal(closes, 1);

// 2) Gate-capable popup at PUBLISHED_INSTALLER_ROOT: WebView 156 refused.
const capableCalls = [];
const capableResponses = [jsonResp(metadata), new Response('apk'), jsonResp(admitBody)];
const capable = startReleaseHandoff(
  {{
    fetchWithAuth: async (...a) => {{
      capableCalls.push(a);
      return capableResponses.shift();
    }},
  }},
  resolvedUrl,
  {{ windowObject: haWindow }},
);
const popupWindow = {{
  isSecureContext: true, crypto: webcrypto, opener: openerProxy,
  location: {{ search: openedUrl.search, hash: openedUrl.hash }},
  addEventListener: (type, fn) => {{ if (type === 'message') popupListeners.add(fn); }},
  removeEventListener: (_, fn) => popupListeners.delete(fn),
}};
const receiver = receiveReleaseHandoff({{
  windowObject: popupWindow,
  options: handoffOptions(openedUrl.hash),
}});
receiver.completion.catch(() => {{}});
receiver.cancel(); // Stop after usb-ready, before checking the dummy signature.
await tick(); await tick();
const capableNonce = new URLSearchParams(openedUrl.hash.slice(1)).get('nonce');
openerProxy.postMessage({{ type: 'ha-paneld/usb-verified', nonce: capableNonce }});
await capable.completion;
let webviewPosts = 0;
const outcome = await provisionUsbWebView(
  {{}},
  'pa-usb-fallback-156',
  {{
    admit: (observation, identity) => requestWebViewAdmission({{
      windowObject: popupWindow,
      options: {{ origin: 'http://ha.example:8123', nonce: capableNonce }},
      observation,
      identity,
    }}),
  }},
  {{
    read: async (_, opts) => {{
      if (opts?.request) webviewPosts++;
      return tpa10_156;
    }},
    readIdentity: async () => panelIdentity,
  }},
);
assert.equal(outcome, 'unsupported_sdk');
assert.equal(webviewPosts, 0);
assert.equal(capableCalls.at(-1)[0], '/api/panel_assistant/usb/webview_admit');
assert.deepEqual(
  JSON.parse(capableCalls.at(-1)[1].body),
  {{ observation: tpa10_156, identity: panelIdentity }},
);
receiver.cancel();
capable.cancel();
process.stdout.write('OK');
"""
    proc = await asyncio.create_subprocess_exec(
        "node",
        "--input-type=module",
        "-e",
        script,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    assert proc.returncode == 0, stderr.decode() or stdout.decode()
    assert stdout.decode() == "OK"


async def test_usb_webview_admit_enforces_panel_scoped_policy_by_identity(
    hass: HomeAssistant,
    hass_client: Any,
) -> None:
    """USB admission resolves panel-scoped profile overrides via panel identity."""
    import json
    from pathlib import Path as FsPath

    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.panel_assistant import browser_panel
    from custom_components.panel_assistant.browser_delivery import (
        async_register_browser_delivery,
    )
    from custom_components.panel_assistant.identity_records import CONF_LEGACY_DID

    assert await async_setup_component(hass, "http", {})
    async_register_browser_delivery(hass)
    library = ProfileLibrary(hass)
    await library.async_load()
    tpa10_capped_yaml = """\
schema: 2
id: custom.tpa10-panel-cap
version: 1.0.0
display_name: Custom TPA10 Panel Cap
soc_class: rk3566
metadata:
  author: Maintainer
  license: Apache-2.0
  maturity: draft
requires:
  min_core_version: 1.1.0-rc1
  drivers:
    - update.webview
match:
  priority: 500
  fallback: false
  any:
    - priority: 1000
      all:
        - field: model
          op: equals
          values:
            - tpa10
platform:
  su_form: android
  app_can_su: false
hardware:
  led:
    mechanism: none
  screen_off: daemon-blpower
provisioning:
  software:
    webview:
      abis:
        - armeabi-v7a
      providers:
        - com.android.webview
      max_major: 138
"""
    registered_did = "a" * 64
    legacy_did = "b" * 64
    reinstalled_did = "c" * 64
    unregistered_did = "d" * 64
    managed_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=registered_did,
        data={CONF_LEGACY_DID: legacy_did},
    )
    managed_entry.add_to_hass(hass)
    saved = await library.async_save(tpa10_capped_yaml, library.generation)
    await library.async_assign(
        "panel", managed_entry.entry_id, saved["profile"]["key"], library.generation
    )
    hass.data.setdefault(DOMAIN, {})[DATA_PROFILES] = library

    tpa10_156 = _observation(
        profile_id="tpa10",
        sdk=30,
        supported_abis=["armeabi-v7a"],
        provider_package="com.android.webview",
        candidate_package="com.android.webview",
        candidate_abis=["armeabi-v7a"],
        candidate_version="156.0.8078.47",
    )
    client = await hass_client()

    # 1) Direct identity match (USB adopt of registered panel): refused under cap 138.
    direct_resp = await client.post(
        "/api/panel_assistant/usb/webview_admit",
        json={
            "observation": tpa10_156,
            "identity": {
                "discovery_id": registered_did,
                "legacy_discovery_id": legacy_did,
            },
        },
    )
    assert direct_resp.status == 200
    direct_body = await direct_resp.json()
    assert direct_body == {"admitted": False, "reason": "unsupported_sdk"}

    # 2) Clean reinstall (new did, preserved legacy_did): refused under cap 138.
    reinstall_resp = await client.post(
        "/api/panel_assistant/usb/webview_admit",
        json={
            "observation": tpa10_156,
            "identity": {
                "discovery_id": reinstalled_did,
                "legacy_discovery_id": legacy_did,
            },
        },
    )
    assert reinstall_resp.status == 200
    assert await reinstall_resp.json() == {
        "admitted": False,
        "reason": "unsupported_sdk",
    }

    # 3) Brand-new unregistered panel (distinct did): bundled TPA10 admits 156.
    other_resp = await client.post(
        "/api/panel_assistant/usb/webview_admit",
        json={
            "observation": tpa10_156,
            "identity": {
                "discovery_id": unregistered_did,
                "legacy_discovery_id": None,
            },
        },
    )
    assert other_resp.status == 200
    assert await other_resp.json() == {"admitted": True, "reason": None}

    # 4) Unidentified panel while a panel-scoped cap exists: fails closed.
    unidentified_resp = await client.post(
        "/api/panel_assistant/usb/webview_admit",
        json={
            "observation": tpa10_156,
            "identity": {
                "discovery_id": None,
                "legacy_discovery_id": None,
            },
        },
    )
    assert unidentified_resp.status == 200
    assert await unidentified_resp.json() == {
        "admitted": False,
        "reason": "policy_unavailable",
    }

    # 5) Real JS USB caller (provisionUsbWebView + readUsbPanelIdentity over mock ADB
    # loopback + requestWebViewAdmission + startReleaseHandoff) reads /api/v1/health,
    # forwards the registered panel's did/legacy_did, and sends zero panel POSTs.
    frontend_src = (
        FsPath(browser_panel.__file__).parent / "frontend" / "src"
    ).resolve()
    ha_handoff_uri = json.dumps((frontend_src / "ha-release-handoff.mjs").as_uri())
    rel_handoff_uri = json.dumps((frontend_src / "release-handoff.mjs").as_uri())
    webview_uri = json.dumps((frontend_src / "webview.mjs").as_uri())
    health_line = (
        f"ha-paneld 1.1.0-rc1 panel=tpa10 build=1.1.0-rc1 cfg=01234567 "
        f"did={registered_did} identity=install legacy_did={legacy_did}\n"
    )
    script = f"""
import assert from 'node:assert/strict';
import {{ webcrypto }} from 'node:crypto';
import {{ startReleaseHandoff }} from {ha_handoff_uri};
import {{ requestWebViewAdmission }} from {rel_handoff_uri};
import {{ provisionUsbWebView }} from {webview_uri};

const tpa10_156 = {json.dumps(tpa10_156)};
const directBody = {json.dumps(direct_body)};
const healthLine = {json.dumps(health_line)};
const expectedIdentity = {{
  discovery_id: {json.dumps(registered_did)},
  legacy_discovery_id: {json.dumps(legacy_did)},
}};
const metadata = {{
  id: 'a'.repeat(32), tag: 'v1.2.3', checksum: btoa('checksum'),
  checksum_signature: btoa('s'.repeat(256)), descriptor: btoa('{{}}'),
  descriptor_signature: btoa('d'.repeat(256)), apk_size: 3, apk_sha256: 'b'.repeat(64),
}};
const jsonResp = value => new Response(JSON.stringify(value), {{
  status: 200, headers: {{ 'Content-Type': 'application/json' }},
}});
const tick = () => new Promise(resolve => setImmediate(resolve));
const haListeners = new Set(), popupListeners = new Set(), calls = [];
let openedUrl;
const child = {{
  closed: false,
  postMessage(data) {{
    for (const fn of [...popupListeners]) {{
      fn({{ source: openerProxy, origin: 'http://ha.example:8123', data }});
    }}
  }},
}};
const openerProxy = {{
  closed: false,
  postMessage(data) {{
    for (const fn of [...haListeners]) {{
      fn({{ source: child, origin: 'https://installer.example', data }});
    }}
  }},
}};
const haWindow = {{
  crypto: webcrypto, location: {{ origin: 'http://ha.example:8123' }},
  addEventListener: (type, fn) => {{ if (type === 'message') haListeners.add(fn); }},
  removeEventListener: (_, fn) => haListeners.delete(fn),
  open: url => {{ openedUrl = new URL(url); return child; }},
}};
const popupWindow = {{
  crypto: webcrypto, opener: openerProxy,
  addEventListener: (type, fn) => {{ if (type === 'message') popupListeners.add(fn); }},
  removeEventListener: (_, fn) => popupListeners.delete(fn),
}};
const responses = [jsonResp(metadata), new Response('apk'), jsonResp(directBody)];
const handoff = startReleaseHandoff(
  {{
    fetchWithAuth: async (...a) => {{
      calls.push(a);
      return responses.shift();
    }},
  }},
  'https://installer.example/',
  {{ windowObject: haWindow }},
);
const nonce = new URLSearchParams(openedUrl.hash.slice(1)).get('nonce');
openerProxy.postMessage({{
  type: 'ha-paneld/usb-ready', nonce, webviewAdmit: 1, rendererAdmit: 1,
}});
await tick(); await tick();
openerProxy.postMessage({{ type: 'ha-paneld/usb-verified', nonce }});
await handoff.completion;

let webviewPosts = 0;
const adb = {{
  createSocket: async () => {{
    let reqText = '';
    let done;
    const ready = new Promise(resolve => {{ done = resolve; }});
    return {{
      writable: new WritableStream({{
        write(bytes) {{
          reqText += new TextDecoder().decode(bytes);
          if (reqText.startsWith('POST /api/v1/webview')) webviewPosts++;
          done(reqText);
        }},
      }}),
      readable: new ReadableStream({{
        async start(controller) {{
          const text = await ready;
          const body = text.startsWith('GET /api/v1/health')
            ? healthLine : JSON.stringify(tpa10_156);
          const head = 'HTTP/1.1 200 OK\\r\\n'
            + `Content-Length: ${{body.length}}\\r\\n\\r\\n`;
          controller.enqueue(new TextEncoder().encode(head + body));
          controller.close();
        }},
      }}),
      close: async () => {{}},
    }};
  }},
}};
const outcome = await provisionUsbWebView(adb, 'pa-usb-panel-cap-156', {{
  quarantine: () => {{ throw new Error('unexpected quarantine'); }},
  admit: (observation, identity) => requestWebViewAdmission({{
    windowObject: popupWindow,
    options: {{ origin: 'http://ha.example:8123', nonce }},
    observation,
    identity,
  }}),
}});
assert.equal(outcome, 'unsupported_sdk');
assert.equal(webviewPosts, 0);
assert.equal(calls.at(-1)[0], '/api/panel_assistant/usb/webview_admit');
assert.deepEqual(
  JSON.parse(calls.at(-1)[1].body),
  {{ observation: tpa10_156, identity: expectedIdentity }},
);
handoff.cancel();
process.stdout.write('OK');
"""
    proc = await asyncio.create_subprocess_exec(
        "node",
        "--input-type=module",
        "-e",
        script,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    assert proc.returncode == 0, stderr.decode() or stdout.decode()
    assert stdout.decode() == "OK"


def test_supplied_profiles_enforce_fleet_webview_regimes_and_pure_abis() -> None:
    """Supplied profiles gate WebView provider regimes and pure-ABI panels."""
    sunworld = supplied_webview_policy("sunworld-p76s01")
    assert sunworld.abis == ("arm64-v8a",)
    assert sunworld.providers == ("com.google.android.webview",)
    assert not sunworld.admits_package("com.android.webview")
    assert sunworld.admits_package("com.google.android.webview")
    assert not sunworld.admits_abis(("armeabi-v7a",))
    assert sunworld.admits_abis(("arm64-v8a",))

    for portal_id in ("meta-portal", "meta-portal-10-gen2"):
        portal = supplied_webview_policy(portal_id)
        assert portal.providers == ("com.facebook.portal.webview",)
        assert not portal.admits_package("com.android.webview")
        assert not portal.admits_package("com.google.android.webview")
        assert portal.admits_package("com.facebook.portal.webview")

    smt1019 = supplied_webview_policy("smt1019")
    assert smt1019.abis == ("arm64-v8a",)
    assert smt1019.admits_package("com.android.webview")
    assert smt1019.admits_package("com.google.android.webview")
    assert smt1019.admits_abis(("arm64-v8a",))
    assert smt1019.admits_abis(("arm64-v8a", "armeabi-v7a"))
    assert not smt1019.admits_abis(("armeabi-v7a",))

    shelly_x1 = supplied_webview_policy("shelly-wall-display-x1")
    assert shelly_x1.abis == ("armeabi-v7a",)
    assert shelly_x1.admits_package("com.android.webview")
    assert shelly_x1.admits_package("com.google.android.webview")
    assert shelly_x1.max_major == 119
    assert not shelly_x1.admits_abis(("arm64-v8a",))
    assert shelly_x1.admits_abis(("armeabi-v7a",))
    assert not shelly_x1.admits_major(120)
    assert shelly_x1.admits_major(119)

    # Aggregate legacy Shelly matches Pegasus/X2 too, so leave X1-only caps off it.
    shelly_legacy = supplied_webview_policy("shelly-wall-display")
    assert shelly_legacy.is_empty
    assert shelly_legacy.admits_major(138)
