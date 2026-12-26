"""Caller-level tests for WebView rollback ownership mirroring and removal rollback.

Drives the real Remove from this panel callers (Options flow and Repairs fix
flow), first-install/update/poll mirror paths, USB mirror view, and a real
POSIX shell fake panel (``pm``, ``dumpsys``, ``getprop``, ``sha256sum``, ``cmd``)
so the shell guards and parsers production sends are exercised end to end.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import (
    browser_delivery,
    install_adb,
    removal,
    removed_panels,
    repairs_webview,
    webview,
    webview_ownership,
    webview_rollback,
)
from custom_components.panel_assistant.adb_protocol import AdbInstallTarget
from custom_components.panel_assistant.app_identity import (
    LEGACY_PACKAGE_ID,
    PACKAGE_ID,
)
from custom_components.panel_assistant.client import (
    HaPaneldClient,
    PanelAddress,
)
from custom_components.panel_assistant.const import (
    CONF_TRANSPORT_USER_ID,
    CONF_WEBVIEW_OWNERSHIP,
    DOMAIN,
)
from custom_components.panel_assistant.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.panel_assistant.install_network import PinnedPanelTarget
from custom_components.panel_assistant.issue_ids import removal_issue_id
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
)
from custom_components.panel_assistant.repairs_removal import async_request_removal
from custom_components.panel_assistant.status import PanelStatus

from .config_flow_helpers import CURRENT_FORMAT

PANEL_DID = "a" * 64
SIGNER_AOSP = "1" * 64
SIGNER_GOOGLE = "2" * 64
VENDOR_HOME = "com.vendor.launcher/.HomeActivity"
APP_HOME = f"{PACKAGE_ID}/.DashboardActivity"

_ANDROID_81_FINGERPRINT = (
    "vendor/panel81/panel81:8.1.0/OPM1.171019.011/20260101:userdebug/test-keys"
)
_ANDROID_11_FINGERPRINT = (
    "vendor/panel11/panel11:11/RD2A.211001.002/20260101:user/release-keys"
)
_ANDROID_14_FINGERPRINT = (
    "vendor/panel14/panel14:14/UQ1A.240205.004/20260101:userdebug/release-keys"
)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# Real POSIX shell stand-in for Android commands used by removal & WebView rollback.
_FAKE_ROLLBACK_PANEL = r"""#!/bin/sh
s=$PANEL_STATE
cmdname="${0##*/}"
echo "CMD:$cmdname $*" >> "$s/commands"
case "$cmdname $1 $2" in
"cmd package resolve-activity")
    echo "priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=true"
    cat "$s/home" ;;
"cmd package set-home-activity")
    [ -e "$s/installed/${3%%/*}" ] || exit 1
    echo "$3" > "$s/home"
    echo "set home $3" >> "$s/events" ;;
"pm list users")
    cat "$s/users"
    if [ -f "$s/users_rc1" ]; then exit 1; fi ;;
"pm list packages")
    for p; do :; done
    if [ -e "$s/installed/$p" ]; then echo "package:$p"; fi ;;
"pm path "*)
    pkg="$2"
    if [ "$pkg" = "$(cat "$s/wv_pkg")" ]; then
        cat "$s/wv_active_paths"
    elif [ -e "$s/installed/$pkg" ]; then
        echo "package:/data/app/$pkg/base.apk"
    else
        exit 1
    fi ;;
"pm uninstall "*)
    # Never allow --user or -k for WebView rollback!
    for arg in "$@"; do
        case "$arg" in
        --user|-k) echo "forbidden-flag:$arg" >> "$s/events" ;;
        esac
    done
    pkg="$2"
    if [ "$pkg" = "$(cat "$s/wv_pkg")" ]; then
        echo "wv_uninstall:$*" >> "$s/events"
        if [ -f "$s/wv_fail_uninstall" ]; then
            echo "Failure [DELETE_FAILED_INTERNAL_ERROR]"
            exit 1
        fi
        cp "$s/wv_post_dumpsys" "$s/wv_dumpsys"
        cp "$s/wv_post_paths" "$s/wv_active_paths"
        cp "$s/wv_post_wvu" "$s/wvu"
        echo "Success"
        exit 0
    fi
    if [ -e "$s/fail_uninstall/$pkg" ]; then
        echo "Failure [DELETE_FAILED_INTERNAL_ERROR]"; exit 1
    fi
    if [ -e "$s/installed/$pkg" ]; then
        rm -f "$s/installed/$pkg"
        echo "uninstall $pkg" >> "$s/events"
        echo "Success"
    else
        echo "Failure [DELETE_FAILED_INTERNAL_ERROR]"; exit 1
    fi ;;
"pm uninstall-system-updates"*)
    echo "wv_uninstall_sys_updates:$*" >> "$s/events"
    if [ -z "$2" ]; then
        echo "global-uninstall-forbidden" >> "$s/events"
        exit 1
    fi
    if [ -f "$s/wv_fail_uninstall" ]; then
        echo "Failure"
        exit 1
    fi
    cp "$s/wv_post_dumpsys" "$s/wv_dumpsys"
    cp "$s/wv_post_paths" "$s/wv_active_paths"
    cp "$s/wv_post_wvu" "$s/wvu"
    echo "Success"
    # Android 11 returns exit 1 even after printing Success.
    if [ -f "$s/wv_exit_one_on_success" ]; then
        exit 1
    fi
    exit 0 ;;
"pm clear"*)
    echo "forbidden_pm_clear:$*" >> "$s/events"
    exit 1 ;;
"getprop ro.build.version.sdk"*)
    cat "$s/sdk" ;;
"getprop ro.build.fingerprint"*)
    cat "$s/fingerprint" ;;
"getprop ro.build.display.id"*)
    echo "1.0.0" ;;
"dumpsys package "*)
    pkg="$2"
    if [ "$pkg" = "$(cat "$s/wv_pkg")" ]; then
        cat "$s/wv_dumpsys"
    fi ;;
"dumpsys webviewupdate"*)
    cat "$s/wvu" ;;
"sha256sum "*)
    # Map virtual Android APK paths to real files under $s/apks/
    for target in "$@"; do
        mapped="$s/apks$target"
        if [ -f "$mapped" ]; then
            sum=$(/usr/bin/sha256sum "$mapped" | cut -d' ' -f1)
            printf '%s  %s\n' "$sum" "$target"
        else
            exit 1
        fi
    done ;;
"am force-stop"*) ;;
"settings "*|"appops "*|"wm "*|"sleep "*) ;;
*) exit 1 ;;
esac
"""


_DEFAULT_USER_LINE = (
    "User 0: ceDataInode=1 installed=true hidden=false suspended=false enabled=0"
)


def _make_dumpsys_package(
    pkg: str,
    *,
    active_code_path: str,
    active_version_code: int,
    active_version_name: str,
    active_flags: str = "HAS_CODE ALLOW_BACKUP",
    active_pkg_flags: str = "SYSTEM UPDATED_SYSTEM_APP",
    active_installer: str | None = None,
    active_initiating: str | None = None,
    active_user_line: str = _DEFAULT_USER_LINE,
    active_target_sdk: int = 34,
    hidden_code_path: str | None = None,
    hidden_version_code: int | None = None,
    hidden_version_name: str | None = None,
    hidden_flags: str = "HAS_CODE ALLOW_BACKUP",
    hidden_pkg_flags: str = "SYSTEM",
    hidden_splits: str = "base",
    hidden_user_line: str = _DEFAULT_USER_LINE,
    hidden_target_sdk: int = 33,
) -> str:
    lines = [
        "Activity Resolver Table:",
        "  Non-Data Actions:",
        "Packages:",
        f"  Package [{pkg}] (123456):",
        f"    codePath={active_code_path}",
        (
            f"    versionCode={active_version_code} minSdk=26 "
            f"targetSdk={active_target_sdk}"
        ),
        f"    versionName={active_version_name}",
        "    splits=[base]",
        f"    flags=[ {active_flags} ]",
        f"    pkgFlags=[ {active_pkg_flags} ]",
    ]
    if active_installer is not None:
        lines.append(f"    installerPackageName={active_installer}")
    if active_initiating is not None:
        lines.append(f"    initiatingPackageName={active_initiating}")
    lines.append(f"    {active_user_line}")
    if hidden_code_path is not None:
        lines.extend(
            [
                "Hidden system packages:",
                f"  Package [{pkg}] (654321):",
                f"    codePath={hidden_code_path}",
                (
                    f"    versionCode={hidden_version_code} minSdk=26 "
                    f"targetSdk={hidden_target_sdk}"
                ),
                f"    versionName={hidden_version_name}",
                f"    splits=[{hidden_splits}]",
                f"    flags=[ {hidden_flags} ]",
                f"    pkgFlags=[ {hidden_pkg_flags} ]",
                f"    {hidden_user_line}",
            ]
        )
    lines.append("Compiler stats:")
    lines.append("  done")
    return "\n".join(lines) + "\n"


def _make_wvu(
    pkg: str,
    *,
    current_version: str,
    current_pkg: str | None = None,
    valid: bool = True,
    min_version_code: int = 530410503,
    min_target_sdk: int | None = None,
) -> str:
    selected_pkg = pkg if current_pkg is None else current_pkg
    lines = [
        "Current WebView Update Service state",
        (
            f"  Current WebView package (name, version): "
            f"({selected_pkg}, {current_version})"
        ),
        f"  Minimum WebView version code: {min_version_code}",
    ]
    if min_target_sdk is not None:
        lines.append(f"  Minimum targetSdkVersion: {min_target_sdk}")
    lines.append("  WebView packages:")
    status = "Valid" if valid else "Invalid"
    lines.append(
        f"    {status} package {pkg} (versionName: {current_version}, "
        f"versionCode: {min_version_code})"
    )
    return "\n".join(lines) + "\n"


class RollbackFakePanel:
    """Fake panel wiring HTTP + POSIX sh package manager + virtual APK files."""

    def __init__(
        self,
        directory: Path,
        *,
        android_sdk: int = 27,
        fingerprint: str = _ANDROID_81_FINGERPRINT,
        pkg: str = "com.android.webview",
        fallback_dir: str = "/system/app/WebView",
        fallback_apk_name: str = "WebView.apk",
        fallback_vc: int = 530410503,
        fallback_vn: str = "107.0.5304.105",
        committed_path: str = "/data/app/com.android.webview-1/base.apk",
        committed_vc: int = 720406301,
        committed_vn: str = "138.0.7204.63",
        signer: str = SIGNER_AOSP,
    ) -> None:
        self.directory = directory
        self.android_sdk = android_sdk
        self.fingerprint = fingerprint
        self.pkg = pkg
        self.fallback_dir = fallback_dir
        self.fallback_apk_path = f"{fallback_dir}/{fallback_apk_name}"
        self.fallback_vc = fallback_vc
        self.fallback_vn = fallback_vn
        self.committed_path = committed_path
        self.committed_vc = committed_vc
        self.committed_vn = committed_vn
        self.signer = signer
        self.did = PANEL_DID
        self.serial = "PANELWV1"

        self.bin = directory / "bin"
        self.bin.mkdir(parents=True, exist_ok=True)
        prog = directory / "fake_panel"
        prog.write_text(_FAKE_ROLLBACK_PANEL)
        prog.chmod(prog.stat().st_mode | stat.S_IEXEC)
        for cmd in (
            "cmd",
            "pm",
            "am",
            "getprop",
            "dumpsys",
            "sha256sum",
            "settings",
            "appops",
            "wm",
            "sleep",
        ):
            (self.bin / cmd).symlink_to(prog)

        self.state = directory / "state"
        for sub in ("installed", "fail_uninstall", "apks"):
            (self.state / sub).mkdir(parents=True)
        (self.state / "events").touch()
        (self.state / "commands").touch()
        (self.state / "installed" / PACKAGE_ID).touch()
        (self.state / "home").write_text(f"{APP_HOME}\n")
        (self.state / "sdk").write_text(f"{android_sdk}\n")
        (self.state / "fingerprint").write_text(f"{fingerprint}\n")
        (self.state / "users").write_text("Users:\n\tUserInfo{0:Owner:13} running\n")
        (self.state / "wv_pkg").write_text(f"{pkg}\n")

        self.fallback_bytes = b"fallback-webview-apk-bytes"
        self.committed_bytes = b"pa-committed-webview-apk-bytes"
        self.fallback_sha256 = _sha256_bytes(self.fallback_bytes)
        self.committed_sha256 = _sha256_bytes(self.committed_bytes)
        self.write_apk(self.fallback_apk_path, self.fallback_bytes)
        self.write_apk(self.committed_path, self.committed_bytes)

        self.set_active_committed()
        self.set_post_rollback_valid()

        self.webview_response: dict[str, Any] | None = None
        self.ownership_acks: list[dict[str, Any]] = []
        self.drop_on_command: str | None = None
        self.drop_on_connect_count = 0
        self.fail_on_rollback_after_drop = False
        self.empty_active_sha = False
        self.shell_calls: list[str] = []

    def write_apk(self, android_path: str, data: bytes) -> str:
        full = self.state / "apks" / android_path.lstrip("/")
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(data)
        return _sha256_bytes(data)

    def remove_apk(self, android_path: str) -> None:
        full = self.state / "apks" / android_path.lstrip("/")
        if full.exists():
            full.unlink()

    def set_active_committed(
        self,
        *,
        installer: str | None = None,
        initiating: str | None = None,
        hidden_user_line: str = _DEFAULT_USER_LINE,
        hidden_vc: int | None = None,
        hidden_splits: str = "base",
        wvu_valid: bool = True,
        min_version_code: int | None = None,
        min_target_sdk: int | None = None,
        hidden_target_sdk: int = 33,
    ) -> None:
        (self.state / "wv_dumpsys").write_text(
            _make_dumpsys_package(
                self.pkg,
                active_code_path=str(Path(self.committed_path).parent),
                active_version_code=self.committed_vc,
                active_version_name=self.committed_vn,
                active_pkg_flags="SYSTEM UPDATED_SYSTEM_APP",
                active_installer=installer,
                active_initiating=initiating,
                hidden_code_path=self.fallback_dir,
                hidden_version_code=hidden_vc or self.fallback_vc,
                hidden_version_name=self.fallback_vn,
                hidden_pkg_flags="SYSTEM",
                hidden_splits=hidden_splits,
                hidden_user_line=hidden_user_line,
                hidden_target_sdk=hidden_target_sdk,
            )
        )
        (self.state / "wv_active_paths").write_text(f"package:{self.committed_path}\n")
        (self.state / "wvu").write_text(
            _make_wvu(
                self.pkg,
                current_version=self.committed_vn,
                valid=wvu_valid,
                min_version_code=(
                    min_version_code
                    if min_version_code is not None
                    else self.fallback_vc
                ),
                min_target_sdk=min_target_sdk,
            )
        )

    def set_active_restored(
        self,
        *,
        stale_current_version: str | None = None,
        current_pkg: str | None = None,
        wvu_valid: bool = True,
        user_enabled: int = 0,
        extra_paths: tuple[str, ...] = (),
    ) -> None:
        (self.state / "wv_dumpsys").write_text(
            _make_dumpsys_package(
                self.pkg,
                active_code_path=self.fallback_dir,
                active_version_code=self.fallback_vc,
                active_version_name=self.fallback_vn,
                active_pkg_flags="SYSTEM",
                active_user_line=(
                    f"User 0: ceDataInode=1 installed=true hidden=false "
                    f"suspended=false enabled={user_enabled}"
                ),
                hidden_code_path=None,
            )
        )
        paths = (self.fallback_apk_path, *extra_paths)
        (self.state / "wv_active_paths").write_text(
            "".join(f"package:{path}\n" for path in paths)
        )
        (self.state / "wvu").write_text(
            _make_wvu(
                self.pkg,
                current_version=stale_current_version or self.fallback_vn,
                current_pkg=current_pkg,
                valid=wvu_valid,
                min_version_code=self.fallback_vc,
            )
        )

    def set_post_rollback_valid(
        self,
        *,
        stale_current_version: str | None = None,
        current_pkg: str | None = None,
        wvu_valid: bool = True,
        user_enabled: int = 0,
    ) -> None:
        (self.state / "wv_post_dumpsys").write_text(
            _make_dumpsys_package(
                self.pkg,
                active_code_path=self.fallback_dir,
                active_version_code=self.fallback_vc,
                active_version_name=self.fallback_vn,
                active_pkg_flags="SYSTEM",
                active_user_line=(
                    f"User 0: ceDataInode=1 installed=true hidden=false "
                    f"suspended=false enabled={user_enabled}"
                ),
                hidden_code_path=None,
            )
        )
        (self.state / "wv_post_paths").write_text(f"package:{self.fallback_apk_path}\n")
        (self.state / "wv_post_wvu").write_text(
            _make_wvu(
                self.pkg,
                current_version=stale_current_version or self.fallback_vn,
                current_pkg=current_pkg,
                valid=wvu_valid,
                min_version_code=self.fallback_vc,
            )
        )

    def committed_ownership_record(
        self,
        *,
        revision: int = 2,
        mirror_acked_revision: int = 0,
        panel_id: str | None = None,
        state: str = "committed",
        baseline_was_earlier_update: bool = False,
        single_user: bool | None = True,
        reason: str | None = None,
    ) -> dict[str, Any]:
        pid = panel_id if panel_id is not None else self.did
        fp_sha = _sha256_text(self.fingerprint)
        baseline = (
            {
                "package": self.pkg,
                "version_name": "129.0.6668.100",
                "version_code": 666810001,
                "signer_sha256": [self.signer],
                "apk_sha256": _sha256_bytes(b"earlier-owner-update-129"),
                "split_sha256": [],
                "system_app": True,
                "updated_system_app": True,
                "installer_package": None,
                "installer_readable": True,
            }
            if baseline_was_earlier_update
            else {
                "package": self.pkg,
                "version_name": self.fallback_vn,
                "version_code": self.fallback_vc,
                "signer_sha256": [self.signer],
                "apk_sha256": self.fallback_sha256,
                "split_sha256": [],
                "system_app": True,
                "updated_system_app": False,
                "installer_package": None,
                "installer_readable": True,
            }
        )
        fallback = {
            "package": self.pkg,
            "code_path": self.fallback_apk_path,
            "version_name": self.fallback_vn,
            "version_code": self.fallback_vc,
            "signer_sha256": [self.signer],
            "apk_sha256": self.fallback_sha256,
            "split_sha256": [],
            "enabled": True,
            "installed": True,
            "framework_valid": True,
        }
        committed = (
            {
                "request_id": "pa-install-1",
                "package": self.pkg,
                "version_name": self.committed_vn,
                "version_code": self.committed_vc,
                "signer_sha256": [self.signer],
                "apk_sha256": self.committed_sha256,
                "source_path": self.committed_path,
                "predecessor_apk_sha256": baseline["apk_sha256"],
                "predecessor_version_code": baseline["version_code"],
            }
            if state == "committed"
            else None
        )
        prepared = (
            {
                "request_id": "pa-install-1",
                "package": self.pkg,
                "version_name": self.committed_vn,
                "version_code": self.committed_vc,
                "signer_sha256": [self.signer],
                "apk_sha256": self.committed_sha256,
            }
            if state == "prepared"
            else None
        )
        return {
            "schema": 1,
            "state": state,
            "revision": revision,
            "mirror_acked_revision": mirror_acked_revision,
            "mirror_pending": revision > 0 and mirror_acked_revision < revision,
            "panel_id": pid,
            "provider_package": self.pkg,
            "android_sdk": self.android_sdk,
            "build_fingerprint_sha256": fp_sha,
            "user_id": 0,
            "single_user": single_user,
            "original_baseline": baseline if revision > 0 else None,
            "system_fallback": fallback if revision > 0 else None,
            "prepared": prepared,
            "committed": committed,
            "reason": reason,
        }

    def events(self) -> list[str]:
        return (self.state / "events").read_text().splitlines()

    def commands(self) -> list[str]:
        return (self.state / "commands").read_text().splitlines()

    async def probe(self, *_args: Any, **_kwargs: Any) -> InstallTargetProbe:
        installed = {p.name for p in (self.state / "installed").iterdir()}
        if PACKAGE_ID in installed:
            state = InstallTargetState.INSTALLED
        elif LEGACY_PACKAGE_ID in installed:
            state = InstallTargetState.MIGRATION_CANDIDATE
        else:
            state = InstallTargetState.INSTALL_CANDIDATE
        return InstallTargetProbe(
            state=state,
            model="px30_evb",
            serial=self.serial,
            primary_abi="arm64-v8a",
            android_sdk=self.android_sdk,
        )

    async def connect(self, *_args: Any, **_kwargs: Any) -> object:
        if self.drop_on_connect_count > 0:
            self.drop_on_connect_count -= 1
            raise ConnectionResetError
        return object()

    async def shell(self, _device: Any, command: str, **_kwargs: Any) -> bytes:
        self.shell_calls.append(command)
        if self.drop_on_command is not None and self.drop_on_command in command:
            # Optionally still apply the rollback before dropping, simulating a
            # transport drop AFTER Android executed the uninstall.
            drop_match = self.drop_on_command
            self.drop_on_command = None
            if not self.fail_on_rollback_after_drop and "WVROLLBACK" in drop_match:
                await asyncio.to_thread(
                    subprocess.run,
                    ["sh", "-c", command],
                    capture_output=True,
                    env={
                        "PATH": f"{self.bin}:{os.environ['PATH']}",
                        "PANEL_STATE": str(self.state),
                    },
                    check=False,
                )
            raise ConnectionResetError
        result = await asyncio.to_thread(
            subprocess.run,
            ["sh", "-c", command],
            capture_output=True,
            env={
                "PATH": f"{self.bin}:{os.environ['PATH']}",
                "PANEL_STATE": str(self.state),
            },
            check=False,
        )
        stdout = result.stdout
        if self.empty_active_sha and b"HAPANELD_WVOBS_ACTIVE_SHA_BEGIN:" in stdout:
            filtered: list[bytes] = []
            dropping = False
            for line in stdout.splitlines(keepends=True):
                if line.startswith(b"HAPANELD_WVOBS_ACTIVE_SHA_BEGIN:"):
                    filtered.append(line)
                    dropping = True
                elif line.startswith(b"HAPANELD_WVOBS_ACTIVE_SHA_END:"):
                    dropping = False
                    filtered.append(line)
                elif not dropping:
                    filtered.append(line)
            stdout = b"".join(filtered)
        return stdout


async def _start_panel(
    tmp_path: Path, **panel_kwargs: Any
) -> tuple[RollbackFakePanel, TestServer, PinnedPanelTarget]:
    fake = RollbackFakePanel(tmp_path, **panel_kwargs)
    app = web.Application()

    async def health(_request: web.Request) -> web.Response:
        if not (fake.state / "installed" / PACKAGE_ID).exists():
            return web.Response(status=503)
        return web.Response(
            text=(
                f"ha-paneld 1.1.0-rc2 panel=test build=200 cfg=abcd1234 "
                f"did={fake.did} pkg={PACKAGE_ID}"
            )
        )

    async def hand_back(_request: web.Request) -> web.Response:
        (fake.state / "home").write_text(f"{VENDOR_HOME}\n")
        return web.json_response(
            {
                "ok": True,
                "restored": ["com.vendor.launcher"],
                "adopted": [],
                "outstanding": [],
                "home_handed_to": "com.vendor.launcher",
            }
        )

    async def get_webview(_request: web.Request) -> web.Response:
        if fake.webview_response is None:
            return web.Response(status=404)
        return web.json_response(fake.webview_response)

    async def post_ack(request: web.Request) -> web.Response:
        data = await request.post()
        fake.ownership_acks.append(dict(data))
        return web.json_response({"ok": True})

    app.router.add_get("/api/v1/health", health)
    app.router.add_post("/api/v1/hand-back-home", hand_back)
    app.router.add_get("/api/v1/webview", get_webview)
    app.router.add_post("/api/v1/webview/ownership-ack", post_ack)
    server = TestServer(app, host="127.0.0.1")
    await server.start_server()
    pin = PinnedPanelTarget(
        original=PanelAddress(host="127.0.0.1", port=server.port),
        pinned=PanelAddress(host="192.168.1.30", port=8888),
    )
    return fake, server, pin


def _patch_panel(fake: RollbackFakePanel, server: TestServer, pin: PinnedPanelTarget):
    def panel_client(
        session: Any, address: PanelAddress, **kwargs: Any
    ) -> HaPaneldClient:
        assert address == pin.pinned
        return HaPaneldClient(session, PanelAddress("127.0.0.1", server.port), **kwargs)

    return (
        patch.object(removal, "HaPaneldClient", side_effect=panel_client),
        patch.object(
            removal,
            "async_get_durable_adb_credential",
            AsyncMock(return_value=SimpleNamespace(signer=object())),
        ),
        patch.object(removal, "async_pin_install_target", AsyncMock(return_value=pin)),
        patch.object(removal, "async_probe_install_target", fake.probe),
        patch.object(install_adb, "_async_connect", side_effect=fake.connect),
        patch.object(install_adb, "_async_close", AsyncMock()),
        patch.object(install_adb, "_parse_identity_root", lambda *_args: None),
        patch.object(install_adb, "_async_shell", fake.shell),
    )


def _make_entry(
    hass: HomeAssistant,
    server: TestServer,
    *,
    ownership: dict[str, Any] | None = None,
    removal_target: dict[str, Any] | None = None,
    transport_user_id: str | None = None,
    did: str = PANEL_DID,
) -> MockConfigEntry:
    data: dict[str, Any] = {CONF_ADDRESS: f"127.0.0.1:{server.port}"}
    if ownership is not None:
        data[CONF_WEBVIEW_OWNERSHIP] = ownership
    if removal_target is not None:
        data[removal.CONF_REMOVAL_TARGET] = removal_target
    if transport_user_id is not None:
        data[CONF_TRANSPORT_USER_ID] = transport_user_id
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test Panel",
        unique_id=did,
        data=data,
        **CURRENT_FORMAT,
    )
    entry.add_to_hass(hass)
    return entry


async def _run_options_remove(
    hass: HomeAssistant, entry: MockConfigEntry
) -> dict[str, Any]:
    init = await hass.config_entries.options.async_init(entry.entry_id)
    form = await hass.config_entries.options.async_configure(
        init["flow_id"], {"next_step_id": "remove_app"}
    )
    result = await hass.config_entries.options.async_configure(form["flow_id"], {})
    await hass.async_block_till_done()
    return result


async def _run_repair_remove(
    hass: HomeAssistant, entry: MockConfigEntry, admin: Any
) -> dict[str, Any]:
    issue_id = removal_issue_id(entry.entry_id)
    if ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None:
        await async_request_removal(hass, entry, notify=False)
    start = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert start.status == 200
    menu = await start.json()
    confirm = await admin.post(
        f"/api/repairs/issues/fix/{menu['flow_id']}",
        json={"next_step_id": "confirm"},
    )
    assert confirm.status == 200
    form = await confirm.json()
    submit = await admin.post(f"/api/repairs/issues/fix/{form['flow_id']}", json={})
    assert submit.status == 200
    return await submit.json()


async def test_android_81_removal_rolls_back_pa_owned_webview_and_deletes_entry(
    hass: HomeAssistant, tmp_path: Path, socket_enabled: None
) -> None:
    """Android 8.1 removes PA's WebView update with package-specific pm uninstall."""
    fake, server, pin = await _start_panel(tmp_path, android_sdk=27)
    try:
        entry = _make_entry(
            hass,
            server,
            ownership=fake.committed_ownership_record(mirror_acked_revision=2),
        )
        patches = _patch_panel(fake, server, pin)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
        ):
            result = await _run_options_remove(hass, entry)
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "removed_entry_deleted"
        assert hass.config_entries.async_get_entry(entry.entry_id) is None
        events = fake.events()
        assert f"uninstall {PACKAGE_ID}" in events
        assert "wv_uninstall:uninstall com.android.webview" in events
        assert events.index(f"uninstall {PACKAGE_ID}") < events.index(
            "wv_uninstall:uninstall com.android.webview"
        )
        assert not any("forbidden" in e for e in events)
        assert not any("pm clear" in c for c in fake.commands())
    finally:
        await server.close()


@pytest.mark.parametrize(
    ("sdk", "fingerprint", "exit_one", "stale_current"),
    [
        (30, _ANDROID_11_FINGERPRINT, True, None),
        (34, _ANDROID_14_FINGERPRINT, False, "156.0.8078.47"),
    ],
)
async def test_android_11_plus_removal_uses_package_specific_uninstall_system_updates(
    hass: HomeAssistant,
    tmp_path: Path,
    socket_enabled: None,
    sdk: int,
    fingerprint: str,
    exit_one: bool,
    stale_current: str | None,
) -> None:
    """Android 11+ targets the recorded package and ignores exit-1 / stale display."""
    fake, server, pin = await _start_panel(
        tmp_path,
        android_sdk=sdk,
        fingerprint=fingerprint,
        pkg="com.google.android.webview",
        fallback_dir="/product/app/WebViewGoogle",
        fallback_apk_name="WebViewGoogle.apk",
        fallback_vc=636767931,
        fallback_vn="124.0.6367.179",
        committed_path="/data/app/~~abc/com.google.android.webview-1/base.apk",
        committed_vc=807804703,
        committed_vn="156.0.8078.47",
        signer=SIGNER_GOOGLE,
    )
    try:
        if exit_one:
            (fake.state / "wv_exit_one_on_success").touch()
        fake.set_post_rollback_valid(stale_current_version=stale_current)
        entry = _make_entry(
            hass,
            server,
            ownership=fake.committed_ownership_record(mirror_acked_revision=2),
        )
        patches = _patch_panel(fake, server, pin)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
        ):
            result = await _run_options_remove(hass, entry)
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "removed_entry_deleted"
        events = fake.events()
        expected_event = (
            "wv_uninstall_sys_updates:uninstall-system-updates "
            "com.google.android.webview"
        )
        assert expected_event in events
        assert "global-uninstall-forbidden" not in events
    finally:
        await server.close()


@pytest.mark.parametrize("sdk", [28, 29])
async def test_android_9_and_10_refuse_global_uninstall_system_updates(
    hass: HomeAssistant, tmp_path: Path, socket_enabled: None, sdk: int
) -> None:
    """Android 9/10 ignore package args on uninstall-system-updates: never run it."""
    with pytest.raises(ValueError, match="unsupported_android_sdk"):
        webview_rollback.rollback_shell_command("n" * 32, "com.android.webview", sdk)

    fake, server, pin = await _start_panel(tmp_path, android_sdk=sdk)
    try:
        entry = _make_entry(
            hass,
            server,
            ownership=fake.committed_ownership_record(mirror_acked_revision=2),
        )
        patches = _patch_panel(fake, server, pin)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
        ):
            result = await _run_options_remove(hass, entry)
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "removed_entry_deleted"
        events = fake.events()
        assert f"uninstall {PACKAGE_ID}" in events
        assert not any(e.startswith("wv_uninstall") for e in events)
    finally:
        await server.close()


async def test_pa_replacement_of_earlier_owner_update_rolls_back_to_system_fallback(
    hass: HomeAssistant, tmp_path: Path, socket_enabled: None
) -> None:
    """PA replacement of an earlier owner update rolls back to system fallback."""
    fake, server, pin = await _start_panel(tmp_path, android_sdk=27)
    try:
        entry = _make_entry(
            hass,
            server,
            ownership=fake.committed_ownership_record(
                mirror_acked_revision=2, baseline_was_earlier_update=True
            ),
        )
        patches = _patch_panel(fake, server, pin)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
        ):
            result = await _run_options_remove(hass, entry)
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "removed_entry_deleted"
        assert "wv_uninstall:uninstall com.android.webview" in fake.events()
    finally:
        await server.close()


async def test_app_uninstall_failure_never_runs_webview_rollback(
    hass: HomeAssistant, tmp_path: Path, socket_enabled: None
) -> None:
    """If Panel Assistant itself is still installed, WebView must not be touched."""
    fake, server, pin = await _start_panel(tmp_path, android_sdk=27)
    try:
        (fake.state / "fail_uninstall" / PACKAGE_ID).touch()
        entry = _make_entry(
            hass,
            server,
            ownership=fake.committed_ownership_record(mirror_acked_revision=2),
        )
        patches = _patch_panel(fake, server, pin)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
        ):
            result = await _run_options_remove(hass, entry)
        assert result.get("errors") == {"base": "removal_remove_failed"}
        assert hass.config_entries.async_get_entry(entry.entry_id) is entry
        assert CONF_WEBVIEW_OWNERSHIP in entry.data
        assert not any(e.startswith("wv_uninstall") for e in fake.events())
    finally:
        await server.close()


async def test_rollback_refusal_retains_entry_and_repair_then_retry_finishes(
    hass: HomeAssistant, tmp_path: Path, socket_enabled: None, hass_client: Any
) -> None:
    """Refused rollback keeps entry+mirror+Repair; retry finishes after app absence."""
    assert await async_setup_component(hass, "repairs", {})
    assert await async_setup_component(hass, DOMAIN, {})
    fake, server, pin = await _start_panel(tmp_path, android_sdk=27)
    try:
        (fake.state / "wv_fail_uninstall").touch()
        entry = _make_entry(
            hass,
            server,
            ownership=fake.committed_ownership_record(mirror_acked_revision=2),
            transport_user_id="owner-user",
        )
        admin = await hass_client()
        patches = _patch_panel(fake, server, pin)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
            patch.object(
                removal,
                "async_get_sessions",
                return_value={
                    entry.entry_id: SimpleNamespace(
                        did=PANEL_DID,
                        capabilities=frozenset({"manage"}),
                        observations={},
                    )
                },
            ),
            patch.object(removal, "session_manages", return_value=True),
            patch.object(removal, "async_send_command", AsyncMock()),
            patch.object(
                removal,
                "SessionFirst",
                return_value=SimpleNamespace(
                    async_hand_back_home=AsyncMock(
                        side_effect=lambda: (fake.state / "home").write_text(
                            f"{VENDOR_HOME}\n"
                        )
                    )
                ),
            ),
        ):
            first = await _run_repair_remove(hass, entry, admin)
        assert first["type"] == "form"
        assert first["errors"] == {"base": "removal_webview_rollback_failed"}
        # App is gone, but entry, removal target, mirror, and Repair all stay.
        assert not (fake.state / "installed" / PACKAGE_ID).exists()
        assert hass.config_entries.async_get_entry(entry.entry_id) is entry
        assert removal.CONF_REMOVAL_TARGET in entry.data
        assert CONF_WEBVIEW_OWNERSHIP in entry.data
        issue = ir.async_get(hass).async_get_issue(
            DOMAIN, removal_issue_id(entry.entry_id)
        )
        assert issue is not None

        # Panel stops refusing WebView uninstall; no session exists since app is gone.
        (fake.state / "wv_fail_uninstall").unlink()
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
        ):
            retry = await _run_repair_remove(hass, entry, admin)
        assert retry["type"] == "create_entry"
        assert hass.config_entries.async_get_entry(entry.entry_id) is None
        issue_after = ir.async_get(hass).async_get_issue(
            DOMAIN, removal_issue_id(entry.entry_id)
        )
        assert issue_after is None
        assert fake.events().count("wv_uninstall:uninstall com.android.webview") == 2
    finally:
        await server.close()


async def test_unusable_fallback_after_rollback_reports_failure_and_keeps_repair(
    hass: HomeAssistant, tmp_path: Path, socket_enabled: None
) -> None:
    """If fallback is disabled/invalid after uninstall, never fabricate completion."""
    fake, server, pin = await _start_panel(tmp_path, android_sdk=27)
    try:
        fake.set_post_rollback_valid(wvu_valid=False)
        entry = _make_entry(
            hass,
            server,
            ownership=fake.committed_ownership_record(mirror_acked_revision=2),
        )
        patches = _patch_panel(fake, server, pin)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
            patch.object(webview_rollback, "_POST_OBSERVE_SETTLE_SECONDS", 0.0),
        ):
            result = await _run_options_remove(hass, entry)
        assert result.get("errors") == {"base": "removal_webview_rollback_failed"}
        assert hass.config_entries.async_get_entry(entry.entry_id) is entry
        assert CONF_WEBVIEW_OWNERSHIP in entry.data
    finally:
        await server.close()


async def test_already_restored_fallback_completes_without_re_running_uninstall(
    hass: HomeAssistant, tmp_path: Path, socket_enabled: None
) -> None:
    """When verified system fallback is already active, skip uninstall cleanly."""
    fake, server, pin = await _start_panel(tmp_path, android_sdk=27)
    try:
        (fake.state / "installed" / PACKAGE_ID).unlink()
        fake.set_active_restored()
        entry = _make_entry(
            hass,
            server,
            ownership=fake.committed_ownership_record(mirror_acked_revision=2),
            removal_target={
                "did": PANEL_DID,
                "serial": fake.serial,
                "model": "px30_evb",
                "primary_abi": "arm64-v8a",
                "android_sdk": 27,
            },
        )
        patches = _patch_panel(fake, server, pin)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
        ):
            result = await _run_options_remove(hass, entry)
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "removed_entry_deleted"
        assert not any(e.startswith("wv_uninstall") for e in fake.events())
    finally:
        await server.close()


async def test_transport_loss_before_and_after_rollback_submission(
    hass: HomeAssistant, tmp_path: Path, socket_enabled: None
) -> None:
    """Lost transport before rollback -> unknown; after -> reconnect observes."""
    # 1) Drop BEFORE rollback submission (during pre-observation after app removal)
    fake1, server1, pin1 = await _start_panel(tmp_path / "before", android_sdk=27)
    try:
        fake1.drop_on_command = "WVOBS"
        entry1 = _make_entry(
            hass,
            server1,
            ownership=fake1.committed_ownership_record(mirror_acked_revision=2),
        )
        patches = _patch_panel(fake1, server1, pin1)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
        ):
            res1 = await _run_options_remove(hass, entry1)
        assert res1.get("errors") == {"base": "removal_webview_rollback_unknown"}
        assert hass.config_entries.async_get_entry(entry1.entry_id) is entry1
        assert not any(e.startswith("wv_uninstall") for e in fake1.events())
    finally:
        await server1.close()

    # 2) Drop DURING rollback submission; Android completed it -> reconnect proves it
    fake2, server2, pin2 = await _start_panel(tmp_path / "after_ok", android_sdk=27)
    try:
        fake2.drop_on_command = "WVROLLBACK"
        fake2.fail_on_rollback_after_drop = False
        entry2 = _make_entry(
            hass,
            server2,
            ownership=fake2.committed_ownership_record(mirror_acked_revision=2),
        )
        patches = _patch_panel(fake2, server2, pin2)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
        ):
            res2 = await _run_options_remove(hass, entry2)
        assert res2["type"] is FlowResultType.ABORT
        assert res2["reason"] == "removed_entry_deleted"
        assert fake2.events().count("wv_uninstall:uninstall com.android.webview") == 1
    finally:
        await server2.close()

    # 3) Drop DURING rollback submission AND reconnect fails -> unknown (no replay)
    fake3, server3, pin3 = await _start_panel(tmp_path / "after_lost", android_sdk=27)
    try:
        fake3.drop_on_command = "WVROLLBACK"
        fake3.fail_on_rollback_after_drop = True
        entry3 = _make_entry(
            hass,
            server3,
            ownership=fake3.committed_ownership_record(mirror_acked_revision=2),
        )
        patches = _patch_panel(fake3, server3, pin3)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
        ):
            res3 = await _run_options_remove(hass, entry3)
        assert res3.get("errors") == {"base": "removal_webview_rollback_unknown"}
        assert hass.config_entries.async_get_entry(entry3.entry_id) is entry3
        assert not any(e.startswith("wv_uninstall") for e in fake3.events())
    finally:
        await server3.close()


@pytest.mark.parametrize(
    "case",
    [
        "no_record",
        "malformed",
        "state_unknown",
        "state_prepared",
        "state_foreign",
        "state_restored",
        "panel_id_mismatch",
        "foreign_hash",
        "foreign_version",
        "play_installer",
        "play_initiating",
        "multi_user",
        "firmware_changed",
        "fallback_changed_hash",
        "fallback_missing_file",
        "fallback_disabled",
        "fallback_below_floor",
        "absent_without_removal_target",
    ],
)
async def test_unowned_foreign_play_legacy_or_changed_cases_never_remove_webview(
    hass: HomeAssistant, tmp_path: Path, socket_enabled: None, case: str
) -> None:
    """Every provenance, Play, multi-user, firmware, and fallback guard blocks it."""
    fake, server, pin = await _start_panel(tmp_path / case, android_sdk=27)
    try:
        ownership: Any = fake.committed_ownership_record(mirror_acked_revision=2)
        if case == "no_record":
            ownership = None
        elif case == "malformed":
            ownership = {"schema": 1, "state": "committed", "bogus": True}
        elif case == "state_unknown":
            ownership = fake.committed_ownership_record(
                revision=1, state="unknown", reason="completion_unwitnessed"
            )
        elif case == "state_prepared":
            ownership = fake.committed_ownership_record(revision=1, state="prepared")
        elif case == "state_foreign":
            ownership = fake.committed_ownership_record(
                revision=3, state="foreign", reason="foreign_update"
            )
        elif case == "state_restored":
            ownership = fake.committed_ownership_record(
                revision=3, state="restored", reason="restored"
            )
        elif case == "panel_id_mismatch":
            ownership = fake.committed_ownership_record(panel_id="b" * 64)
        elif case == "foreign_hash":
            fake.write_apk(fake.committed_path, b"different-foreign-webview-bytes")
        elif case == "foreign_version":
            fake.committed_vc = 999999999
            fake.committed_vn = "140.0.9999.1"
            fake.set_active_committed()
        elif case == "play_installer":
            fake.set_active_committed(installer="com.android.vending")
        elif case == "play_initiating":
            fake.set_active_committed(initiating="com.android.vending")
        elif case == "multi_user":
            (fake.state / "users").write_text(
                "Users:\n\tUserInfo{0:Owner:13} running\n\tUserInfo{10:Guest:10}\n"
            )
        elif case == "firmware_changed":
            (fake.state / "fingerprint").write_text("vendor/panel81/ota2:8.1.0/NEW\n")
        elif case == "fallback_changed_hash":
            fake.write_apk(fake.fallback_apk_path, b"modified-system-fallback-bytes")
        elif case == "fallback_missing_file":
            fake.remove_apk(fake.fallback_apk_path)
        elif case == "fallback_disabled":
            fake.set_active_committed(
                hidden_user_line=(
                    "User 0: ceDataInode=1 installed=true hidden=false enabled=2"
                )
            )
        elif case == "fallback_below_floor":
            fake.set_active_committed(min_version_code=fake.fallback_vc + 100)
        elif case == "absent_without_removal_target":
            (fake.state / "installed" / PACKAGE_ID).unlink()

        entry = _make_entry(hass, server, ownership=ownership)
        patches = _patch_panel(fake, server, pin)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
        ):
            result = await _run_options_remove(hass, entry)
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "removed_entry_deleted"
        assert not any(e.startswith("wv_uninstall") for e in fake.events())
    finally:
        await server.close()


async def test_pre_removal_refresh_mirrors_fresh_and_foreign_ownership(
    hass: HomeAssistant, tmp_path: Path, socket_enabled: None
) -> None:
    """Pre-removal observe pulls latest revision before app uninstall."""
    # 1) Unmirrored committed update gets mirrored right before uninstall -> rolled back
    fake1, server1, pin1 = await _start_panel(tmp_path / "fresh_commit", android_sdk=27)
    try:
        fake1.webview_response = {
            "schema": 1,
            "supported": True,
            "eligible": False,
            "reason": "current",
            "ownership": fake1.committed_ownership_record(revision=2),
        }
        entry1 = _make_entry(hass, server1, ownership=None)
        patches = _patch_panel(fake1, server1, pin1)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
        ):
            res1 = await _run_options_remove(hass, entry1)
        assert res1["type"] is FlowResultType.ABORT
        assert res1["reason"] == "removed_entry_deleted"
        assert "wv_uninstall:uninstall com.android.webview" in fake1.events()
    finally:
        await server1.close()

    # 2) App recently detected foreign replacement -> newer revision leaves it alone
    fake2, server2, pin2 = await _start_panel(
        tmp_path / "fresh_foreign", android_sdk=27
    )
    try:
        fake2.webview_response = {
            "schema": 1,
            "supported": True,
            "eligible": False,
            "reason": "current",
            "ownership": fake2.committed_ownership_record(
                revision=3, state="foreign", reason="foreign_update"
            ),
        }
        entry2 = _make_entry(
            hass, server2, ownership=fake2.committed_ownership_record(revision=2)
        )
        patches = _patch_panel(fake2, server2, pin2)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
        ):
            res2 = await _run_options_remove(hass, entry2)
        assert res2["type"] is FlowResultType.ABORT
        assert res2["reason"] == "removed_entry_deleted"
        assert not any(e.startswith("wv_uninstall") for e in fake2.events())
    finally:
        await server2.close()


async def test_mirror_ack_pending_adoption_and_cross_panel_isolation(
    hass: HomeAssistant, tmp_path: Path, socket_enabled: None, hass_client: Any
) -> None:
    """Cover poll/update/install/USB mirror+ack, pending adoption, and isolation."""
    fake, server, _pin = await _start_panel(tmp_path, android_sdk=27)
    try:
        committed = fake.committed_ownership_record(revision=2, mirror_acked_revision=0)
        synthetic_unknown = {
            "schema": 1,
            "state": "unknown",
            "revision": 0,
            "mirror_acked_revision": 0,
            "mirror_pending": False,
            "panel_id": PANEL_DID,
            "provider_package": "com.android.webview",
            "android_sdk": 27,
            "build_fingerprint_sha256": _sha256_text(fake.fingerprint),
            "user_id": 0,
            "single_user": True,
            "original_baseline": None,
            "system_fallback": None,
            "prepared": None,
            "committed": None,
            "reason": "no_record",
        }

        # 1) Network first-install before any config entry exists: mirrors to pending
        # store and acknowledges via HTTP /api/v1/webview/ownership-ack!
        fake.webview_response = {
            "schema": 1,
            "supported": True,
            "eligible": False,
            "reason": "current",
            "ownership": committed,
        }
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        client = HaPaneldClient(
            async_get_clientsession(hass), PanelAddress("127.0.0.1", server.port)
        )
        await webview.async_provision_webview(
            client, "pa-install-job1", hass=hass, discovery_id=PANEL_DID
        )
        assert fake.ownership_acks == [{"revision": "2", "panel_id": PANEL_DID}]

        # Adopting pending ownership on entry setup moves it into entry.data!
        entry = _make_entry(hass, server, ownership=None)
        assert await webview_ownership.async_adopt_pending_webview_ownership(
            hass, entry
        )
        assert entry.data[CONF_WEBVIEW_OWNERSHIP]["revision"] == 2
        assert entry.data[CONF_WEBVIEW_OWNERSHIP]["state"] == "committed"

        # 2) Poll with synthetic revision=0 (no_record) MUST NOT erase durable mirror,
        # nor create a mirror on a fresh entry!
        parsed_unknown = webview.parse_webview(
            {
                "schema": 1,
                "supported": True,
                "eligible": False,
                "reason": "current",
                "ownership": synthetic_unknown,
            }
        )
        fresh_entry = _make_entry(hass, server, ownership=None, did=PANEL_DID)
        await repairs_webview.async_reconcile_webview_issue(
            hass,
            fresh_entry,
            PanelStatus(warning_count=0, capability_count=0, webview=parsed_unknown),
        )
        assert CONF_WEBVIEW_OWNERSHIP not in fresh_entry.data
        await repairs_webview.async_reconcile_webview_issue(
            hass,
            entry,
            PanelStatus(warning_count=0, capability_count=0, webview=parsed_unknown),
        )
        assert entry.data[CONF_WEBVIEW_OWNERSHIP]["revision"] == 2
        assert entry.data[CONF_WEBVIEW_OWNERSHIP]["state"] == "committed"

        # 3) Poll with newer revision & mirror_pending=True mirrors + acks over session!
        rev3 = fake.committed_ownership_record(revision=3, mirror_acked_revision=2)
        parsed_rev3 = webview.parse_webview(
            {
                "schema": 1,
                "supported": True,
                "eligible": False,
                "reason": "current",
                "ownership": rev3,
            }
        )
        manage_calls: list[tuple[str, Any]] = []

        async def fake_manage(
            _hass: Any, _session: Any, op: str, *, args: Any = None
        ) -> dict[str, Any]:
            manage_calls.append((op, args))
            return {"ok": True}

        with (
            patch.object(
                webview_ownership,
                "async_get_sessions",
                return_value={
                    entry.entry_id: SimpleNamespace(
                        did=PANEL_DID, capabilities=frozenset({"manage"})
                    )
                },
            ),
            patch.object(webview_ownership, "session_manages", return_value=True),
            patch.object(webview_ownership, "async_manage", side_effect=fake_manage),
        ):
            await repairs_webview.async_reconcile_webview_issue(
                hass,
                entry,
                PanelStatus(warning_count=0, capability_count=0, webview=parsed_rev3),
            )
        assert entry.data[CONF_WEBVIEW_OWNERSHIP]["revision"] == 3
        assert manage_calls == [
            ("webview.observe", {"ack_revision": 3, "ack_panel_id": PANEL_DID})
        ]
        # Older revision must NEVER downgrade a newer durable mirror.
        await repairs_webview.async_reconcile_webview_issue(
            hass,
            entry,
            PanelStatus(
                warning_count=0,
                capability_count=0,
                webview=webview.parse_webview(
                    {
                        "schema": 1,
                        "supported": True,
                        "eligible": False,
                        "reason": "current",
                        "ownership": fake.committed_ownership_record(
                            revision=1, state="prepared", mirror_acked_revision=0
                        ),
                    }
                ),
            ),
        )
        assert entry.data[CONF_WEBVIEW_OWNERSHIP]["revision"] == 3
        assert entry.data[CONF_WEBVIEW_OWNERSHIP]["state"] == "committed"

        # 4) Panel replacement place strips WebView ownership so custody never copies!
        place = removed_panels.panel_place(hass, entry)
        assert CONF_WEBVIEW_OWNERSHIP not in place.data

        # 5) Diagnostics redacts CONF_WEBVIEW_OWNERSHIP and status.webview.ownership.
        assert parsed_rev3.as_dict()["ownership"] == rev3
        diag = await async_get_config_entry_diagnostics(hass, entry)
        assert diag["entry"][CONF_WEBVIEW_OWNERSHIP] == "**REDACTED**"
        from homeassistant.components.diagnostics import async_redact_data

        from custom_components.panel_assistant.diagnostics import (
            _STATUS_KEYS_TO_REDACT,
        )

        redacted_status = async_redact_data(
            PanelStatus(
                warning_count=0, capability_count=0, webview=parsed_rev3
            ).as_dict(),
            _STATUS_KEYS_TO_REDACT,
        )
        assert redacted_status["webview"]["ownership"] == "**REDACTED**"

        # 6) USB BrowserWebViewMirrorView mirrors ownership and rejects mismatches.
        assert await async_setup_component(hass, "http", {})
        browser_delivery.async_register_browser_delivery(hass)
        admin = await hass_client()
        other_did = "c" * 64
        rev4_other = fake.committed_ownership_record(
            revision=4, mirror_acked_revision=0, panel_id=other_did
        )
        resp_ok = await admin.post(
            "/api/panel_assistant/usb/webview_mirror",
            json={
                "observation": {
                    "schema": 1,
                    "supported": True,
                    "eligible": False,
                    "reason": "current",
                    "ownership": rev4_other,
                },
                "identity": {
                    "discovery_id": other_did,
                    "legacy_discovery_id": None,
                },
            },
        )
        assert resp_ok.status == 200
        assert await resp_ok.json() == {
            "mirrored": True,
            "revision": 4,
            "panel_id": other_did,
        }
        # Identity mismatch refused cleanly (mirrored: False)
        resp_mismatch = await admin.post(
            "/api/panel_assistant/usb/webview_mirror",
            json={
                "observation": {
                    "schema": 1,
                    "supported": True,
                    "eligible": False,
                    "reason": "current",
                    "ownership": rev4_other,
                },
                "identity": {
                    "discovery_id": PANEL_DID,
                    "legacy_discovery_id": None,
                },
            },
        )
        assert resp_mismatch.status == 200
        assert (await resp_mismatch.json())["mirrored"] is False
    finally:
        await server.close()


async def test_local_shell_route_refused_for_webview_rollback(tmp_path: Path) -> None:
    """WebView rollback must never run over the app's own local shell."""
    fake = RollbackFakePanel(tmp_path, android_sdk=27)
    target = AdbInstallTarget(
        address=PanelAddress("192.168.1.30", 8888),
        serial=fake.serial,
        model="px30_evb",
        primary_abi="arm64-v8a",
        android_sdk=27,
        local_shell=object(),  # type: ignore[arg-type]
    )
    with pytest.raises(webview_rollback.WebViewRollbackError) as exc:
        await webview_rollback.async_rollback_owned_webview(
            target,
            None,
            fake.committed_ownership_record(mirror_acked_revision=2),
            expected_panel_id=PANEL_DID,
        )
    assert exc.value.reason == "webview_rollback_unknown"


def test_android_81_hidden_system_package_prefers_pkgflags_over_live_flags() -> None:
    """Android 8.1 dumps UPDATED_SYSTEM_APP in flags=[] on Hidden system packages,
    while pkgFlags=[] carries the unmodified hidden system package flags."""
    updated_flags = "SYSTEM HAS_CODE ALLOW_CLEAR_USER_DATA UPDATED_SYSTEM_APP"
    base_flags = "SYSTEM HAS_CODE ALLOW_CLEAR_USER_DATA ALLOW_BACKUP"
    dumpsys_android_81 = _make_dumpsys_package(
        "com.android.webview",
        active_code_path="/data/app/com.android.webview-X_EpP3D92xRKTtdcoEHFNA==",
        active_version_code=720406301,
        active_version_name="138.0.7204.63",
        active_flags=updated_flags,
        active_pkg_flags=updated_flags,
        hidden_code_path="/system/app/WebView",
        hidden_version_code=530410503,
        hidden_version_name="107.0.5304.105",
        hidden_flags=updated_flags,
        hidden_pkg_flags=base_flags,
    )
    lines = dumpsys_android_81.splitlines()
    active = webview_rollback._parse_dumpsys_package_block(
        lines, "Packages:", "com.android.webview", 0
    )
    hidden = webview_rollback._parse_dumpsys_package_block(
        lines, "Hidden system packages:", "com.android.webview", 0
    )
    assert active is not None
    assert active.system_app is True
    assert active.updated_system_app is True
    assert hidden is not None
    assert hidden.system_app is True
    assert hidden.updated_system_app is False

    # A hidden block whose pkgFlags itself claims UPDATED_SYSTEM_APP stays rejected.
    corrupt_hidden = _make_dumpsys_package(
        "com.android.webview",
        active_code_path="/data/app/com.android.webview-1",
        active_version_code=720406301,
        active_version_name="138.0.7204.63",
        hidden_code_path="/system/app/WebView",
        hidden_version_code=530410503,
        hidden_version_name="107.0.5304.105",
        hidden_flags=updated_flags,
        hidden_pkg_flags=updated_flags,
    )
    bad_hidden = webview_rollback._parse_dumpsys_package_block(
        corrupt_hidden.splitlines(), "Hidden system packages:", "com.android.webview", 0
    )
    assert bad_hidden is not None
    assert bad_hidden.updated_system_app is True


async def test_unrecorded_split_on_matching_base_never_uninstalls_update(
    hass: HomeAssistant, tmp_path: Path, socket_enabled: None
) -> None:
    """Matching base.apk plus an unrecorded split is foreign and must not be removed."""
    fake, server, pin = await _start_panel(tmp_path, android_sdk=27)
    try:
        split_path = "/data/app/com.android.webview-1/split_config.arm64_v8a.apk"
        fake.write_apk(split_path, b"foreign-split-apk-bytes")
        (fake.state / "wv_active_paths").write_text(
            f"package:{fake.committed_path}\npackage:{split_path}\n"
        )
        entry = _make_entry(
            hass,
            server,
            ownership=fake.committed_ownership_record(mirror_acked_revision=2),
        )
        patches = _patch_panel(fake, server, pin)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
        ):
            result = await _run_options_remove(hass, entry)
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "removed_entry_deleted"
        assert not any(e.startswith("wv_uninstall") for e in fake.events())
    finally:
        await server.close()


async def test_another_current_provider_does_not_count_as_restored_and_retains_repair(
    hass: HomeAssistant, tmp_path: Path, socket_enabled: None, hass_client: Any
) -> None:
    """Another current WebView provider fails rollback and stays failed on retry."""
    assert await async_setup_component(hass, "repairs", {})
    assert await async_setup_component(hass, DOMAIN, {})
    fake, server, pin = await _start_panel(tmp_path, android_sdk=27)
    try:
        fake.set_post_rollback_valid(current_pkg="com.android.chrome")
        entry = _make_entry(
            hass,
            server,
            ownership=fake.committed_ownership_record(mirror_acked_revision=2),
        )
        admin = await hass_client()
        patches = _patch_panel(fake, server, pin)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
            patch.object(webview_rollback, "_POST_OBSERVE_SETTLE_SECONDS", 0.0),
        ):
            first = await _run_repair_remove(hass, entry, admin)
            assert first["type"] == "form"
            assert first["errors"] == {"base": "removal_webview_rollback_failed"}
            assert hass.config_entries.async_get_entry(entry.entry_id) is entry
            assert (
                ir.async_get(hass).async_get_issue(
                    DOMAIN, removal_issue_id(entry.entry_id)
                )
                is not None
            )
            wv_uninstall = "wv_uninstall:uninstall com.android.webview"
            assert fake.events().count(wv_uninstall) == 1

            # Retry while another provider is still selected: must NOT skip as foreign
            # and must NOT blindly replay pm uninstall.
            second = await _run_repair_remove(hass, entry, admin)
            assert second["type"] == "form"
            assert second["errors"] == {"base": "removal_webview_rollback_failed"}
            assert hass.config_entries.async_get_entry(entry.entry_id) is entry
            assert (
                ir.async_get(hass).async_get_issue(
                    DOMAIN, removal_issue_id(entry.entry_id)
                )
                is not None
            )
            assert fake.events().count(wv_uninstall) == 1

            # Once the recorded fallback package is selected (even with a stale
            # Android 14 version label), retry finishes without repeating uninstall.
            fake.set_active_restored(
                current_pkg=fake.pkg, stale_current_version=fake.committed_vn
            )
            third = await _run_repair_remove(hass, entry, admin)
            assert third["type"] == "create_entry"
            assert hass.config_entries.async_get_entry(entry.entry_id) is None
            assert (
                ir.async_get(hass).async_get_issue(
                    DOMAIN, removal_issue_id(entry.entry_id)
                )
                is None
            )
            assert fake.events().count(wv_uninstall) == 1
    finally:
        await server.close()


@pytest.mark.parametrize("failure_kind", ["wvu_invalid", "disabled"])
async def test_unusable_fallback_retains_repair_across_retries_until_usable(
    hass: HomeAssistant,
    tmp_path: Path,
    socket_enabled: None,
    hass_client: Any,
    failure_kind: str,
) -> None:
    """Unusable exposed fallback fails first try, stays failed on retry, then heals."""
    assert await async_setup_component(hass, "repairs", {})
    assert await async_setup_component(hass, DOMAIN, {})
    fake, server, pin = await _start_panel(tmp_path / failure_kind, android_sdk=27)
    try:
        fake.set_post_rollback_valid(
            wvu_valid=(failure_kind != "wvu_invalid"),
            user_enabled=(2 if failure_kind == "disabled" else 0),
        )
        entry = _make_entry(
            hass,
            server,
            ownership=fake.committed_ownership_record(mirror_acked_revision=2),
        )
        admin = await hass_client()
        patches = _patch_panel(fake, server, pin)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
            patch.object(webview_rollback, "_POST_OBSERVE_SETTLE_SECONDS", 0.0),
        ):
            first = await _run_repair_remove(hass, entry, admin)
            assert first["type"] == "form"
            assert first["errors"] == {"base": "removal_webview_rollback_failed"}
            assert hass.config_entries.async_get_entry(entry.entry_id) is entry
            wv_uninstall = "wv_uninstall:uninstall com.android.webview"
            assert fake.events().count(wv_uninstall) == 1

            # Retry while fallback is still unusable retains Repair (never skips).
            second = await _run_repair_remove(hass, entry, admin)
            assert second["type"] == "form"
            assert second["errors"] == {"base": "removal_webview_rollback_failed"}
            assert hass.config_entries.async_get_entry(entry.entry_id) is entry
            assert (
                ir.async_get(hass).async_get_issue(
                    DOMAIN, removal_issue_id(entry.entry_id)
                )
                is not None
            )
            assert fake.events().count(wv_uninstall) == 1

            # Once fallback is usable again, retry completes without re-running.
            fake.set_active_restored()
            third = await _run_repair_remove(hass, entry, admin)
            assert third["type"] == "create_entry"
            assert hass.config_entries.async_get_entry(entry.entry_id) is None
            assert fake.events().count(wv_uninstall) == 1
    finally:
        await server.close()


async def test_mirror_requires_bound_independent_identity_across_lan_usb_and_helper(
    hass: HomeAssistant, tmp_path: Path, socket_enabled: None, hass_client: Any
) -> None:
    """Helper, USB mirror view, and LAN handover all refuse unbound panel IDs."""
    from custom_components.panel_assistant.client import PanelHealth, PanelSetupState

    fake, server, _pin = await _start_panel(tmp_path, android_sdk=27)
    try:
        victim_did = PANEL_DID
        other_did = "e" * 64
        fresh_did = "f" * 64
        victim_rev2 = fake.committed_ownership_record(
            revision=2, mirror_acked_revision=2, panel_id=victim_did
        )
        forged_victim_rev9 = fake.committed_ownership_record(
            revision=9,
            mirror_acked_revision=0,
            panel_id=victim_did,
            state="foreign",
            reason="foreign_update",
        )
        victim_entry = _make_entry(
            hass,
            server,
            ownership=victim_rev2,
            did=victim_did,
            transport_user_id="paired-user",
        )
        hass.config_entries.async_update_entry(
            victim_entry, data={**victim_entry.data, CONF_ADDRESS: "192.168.1.10"}
        )

        # 1) Direct helper without entry or discovery_id MUST refuse.
        mirrored, rev, pid = await webview_ownership.async_mirror_webview_ownership(
            hass, forged_victim_rev9
        )
        assert (mirrored, rev, pid) == (False, 0, None)
        assert victim_entry.data[CONF_WEBVIEW_OWNERSHIP]["revision"] == 2
        assert victim_entry.data[CONF_WEBVIEW_OWNERSHIP]["state"] == "committed"

        assert await async_setup_component(hass, "http", {})
        browser_delivery.async_register_browser_delivery(hass)
        admin = await hass_client()

        # 2) USB mirror view with discovery_id=None MUST refuse.
        resp_usb_null = await admin.post(
            "/api/panel_assistant/usb/webview_mirror",
            json={
                "observation": {
                    "schema": 1,
                    "supported": True,
                    "eligible": False,
                    "reason": "current",
                    "ownership": forged_victim_rev9,
                },
                "identity": {
                    "discovery_id": None,
                    "legacy_discovery_id": None,
                },
            },
        )
        assert resp_usb_null.status == 200
        assert await resp_usb_null.json() == {
            "mirrored": False,
            "revision": 0,
            "panel_id": None,
        }
        assert victim_entry.data[CONF_WEBVIEW_OWNERSHIP]["revision"] == 2

        # 3) LAN handover at 192.168.1.20: absent did, mismatched did, and spoofed
        # paired/other-IP victim did leave victim_entry untouched and send no ACK.
        client_cls = "custom_components.panel_assistant.client.HaPaneldClient"
        for health_did in (None, other_did, victim_did):
            ack_mock = AsyncMock()
            health = PanelHealth(
                version="1.1.0-rc2",
                panel_id="sonoff",
                build="200",
                config_hash="abcd1234",
                discovery_id=health_did,
                package=PACKAGE_ID,
            )
            with (
                patch(
                    f"{client_cls}.async_get_setup_state",
                    AsyncMock(
                        return_value=PanelSetupState(
                            complete=False, accepts_handover=True
                        )
                    ),
                ),
                patch(f"{client_cls}.async_hand_over_ha_url", AsyncMock()),
                patch(f"{client_cls}.async_get_display", AsyncMock(return_value={})),
                patch(f"{client_cls}.async_get_health", AsyncMock(return_value=health)),
                patch(
                    f"{client_cls}.async_get_webview",
                    AsyncMock(
                        return_value={
                            "schema": 1,
                            "supported": True,
                            "eligible": False,
                            "reason": "current",
                            "ownership": forged_victim_rev9,
                        }
                    ),
                ),
                patch(f"{client_cls}.async_ack_webview_ownership", ack_mock),
                patch.object(
                    browser_delivery,
                    "_async_register_usb_panel",
                    AsyncMock(return_value="pending"),
                ),
            ):
                resp = await admin.post(
                    "/api/panel_assistant/usb/handover",
                    json={"address": "192.168.1.20"},
                )
                assert resp.status == 200
            ack_mock.assert_not_awaited()
            assert victim_entry.data[CONF_WEBVIEW_OWNERSHIP]["revision"] == 2
            assert victim_entry.data[CONF_WEBVIEW_OWNERSHIP]["state"] == "committed"

        # 4) Genuine fresh panel at 192.168.1.20 with matching health.discovery_id
        # mirrors to pending storage and acknowledges back to the panel.
        fresh_record = fake.committed_ownership_record(
            revision=2, mirror_acked_revision=0, panel_id=fresh_did
        )
        fresh_acks: list[tuple[int, str]] = []
        fresh_health = PanelHealth(
            version="1.1.0-rc2",
            panel_id="sonoff",
            build="200",
            config_hash="abcd1234",
            discovery_id=fresh_did,
            package=PACKAGE_ID,
        )
        with (
            patch(
                f"{client_cls}.async_get_setup_state",
                AsyncMock(
                    return_value=PanelSetupState(complete=False, accepts_handover=True)
                ),
            ),
            patch(f"{client_cls}.async_hand_over_ha_url", AsyncMock()),
            patch(f"{client_cls}.async_get_display", AsyncMock(return_value={})),
            patch(
                f"{client_cls}.async_get_health", AsyncMock(return_value=fresh_health)
            ),
            patch(
                f"{client_cls}.async_get_webview",
                AsyncMock(
                    return_value={
                        "schema": 1,
                        "supported": True,
                        "eligible": False,
                        "reason": "current",
                        "ownership": fresh_record,
                    }
                ),
            ),
            patch(
                f"{client_cls}.async_ack_webview_ownership",
                AsyncMock(side_effect=lambda r, p: fresh_acks.append((r, p))),
            ),
            patch.object(
                browser_delivery,
                "_async_register_usb_panel",
                AsyncMock(return_value="pending"),
            ),
        ):
            resp_fresh = await admin.post(
                "/api/panel_assistant/usb/handover",
                json={"address": "192.168.1.20"},
            )
            assert resp_fresh.status == 200
        assert fresh_acks == [(2, fresh_did)]
        reloaded = webview_ownership.PendingWebViewOwnership(hass)
        await reloaded.async_load()
        assert reloaded.get(fresh_did) is not None
        assert reloaded.get(fresh_did)["revision"] == 2  # type: ignore[index]
    finally:
        await server.close()


async def test_pending_ownership_save_failure_propagates_before_ack(
    hass: HomeAssistant,
    tmp_path: Path,
    socket_enabled: None,
    hass_client: Any,
    fill_disk: Any,
) -> None:
    """Failed pending-store writes fail closed before ACK on both old and new Cores."""
    from homeassistant.helpers import storage
    from homeassistant.helpers.aiohttp_client import async_get_clientsession
    from homeassistant.util.file import WriteError

    fake, server, _pin = await _start_panel(tmp_path, android_sdk=27)
    try:
        assert await async_setup_component(hass, "http", {})
        browser_delivery.async_register_browser_delivery(hass)
        admin = await hass_client()

        usb_did = "d" * 64
        usb_record = fake.committed_ownership_record(
            revision=2, mirror_acked_revision=0, panel_id=usb_did
        )
        payload = {
            "observation": {
                "schema": 1,
                "supported": True,
                "eligible": False,
                "reason": "current",
                "ownership": usb_record,
            },
            "identity": {
                "discovery_id": usb_did,
                "legacy_discovery_id": None,
            },
        }

        # 1) Simulate HA 2026.8/2026.12 full disk (_async_write_data raises
        # WriteError, which Core's Store._async_handle_write_data only logs).
        real_write = storage.Store._async_write_data

        async def fail_pending_write(
            store_self: storage.Store[Any], data: dict[str, Any]
        ) -> None:
            if store_self.key == webview_ownership.PENDING_OWNERSHIP_STORAGE_KEY:
                raise WriteError("disk full")
            await real_write(store_self, data)

        with patch.object(storage.Store, "_async_write_data", fail_pending_write):
            first = await admin.post(
                "/api/panel_assistant/usb/webview_mirror", json=payload
            )
            assert first.status == 503
            # In-memory cache must not falsely claim it was persisted on a retry!
            second = await admin.post(
                "/api/panel_assistant/usb/webview_mirror", json=payload
            )
            assert second.status == 503

        # Once disk space returns, retry persists durably to disk and succeeds.
        ok = await admin.post("/api/panel_assistant/usb/webview_mirror", json=payload)
        assert ok.status == 200
        assert await ok.json() == {
            "mirrored": True,
            "revision": 2,
            "panel_id": usb_did,
        }
        reloaded = webview_ownership.PendingWebViewOwnership(hass)
        await reloaded.async_load()
        saved = reloaded.get(usb_did)
        assert saved is not None
        assert saved["revision"] == 2

        # 2) Simulate Core 2027.1+ direct Store.async_save WriteError (fill_disk):
        # async_provision_webview must NOT send ownership-ack to the panel.
        net_did = "9" * 64
        net_record = fake.committed_ownership_record(
            revision=2, mirror_acked_revision=0, panel_id=net_did
        )
        fake.webview_response = {
            "schema": 1,
            "supported": True,
            "eligible": False,
            "reason": "current",
            "ownership": net_record,
        }
        fill_disk(webview_ownership.PENDING_OWNERSHIP_STORAGE_KEY)
        with pytest.raises(WriteError):
            await webview_ownership.async_mirror_webview_ownership(
                hass, net_record, discovery_id=net_did
            )
        client = HaPaneldClient(
            async_get_clientsession(hass), PanelAddress("127.0.0.1", server.port)
        )
        await webview.async_provision_webview(
            client, "pa-install-full-disk", hass=hass, discovery_id=net_did
        )
        assert fake.ownership_acks == []
    finally:
        await server.close()


@pytest.mark.parametrize("panel_state", ["restored_fallback", "committed_update"])
async def test_incomplete_active_sha_read_retains_unknown_and_repair(
    hass: HomeAssistant,
    tmp_path: Path,
    socket_enabled: None,
    hass_client: Any,
    panel_state: str,
) -> None:
    """Empty ACTIVE_SHA with exact FALLBACK_SHA retains unknown Repair (never skips)."""
    assert await async_setup_component(hass, "repairs", {})
    assert await async_setup_component(hass, DOMAIN, {})
    fake, server, pin = await _start_panel(tmp_path / panel_state, android_sdk=27)
    try:
        (fake.state / "installed" / PACKAGE_ID).unlink()
        if panel_state == "restored_fallback":
            fake.set_active_restored()
        fake.empty_active_sha = True
        entry = _make_entry(
            hass,
            server,
            ownership=fake.committed_ownership_record(mirror_acked_revision=2),
            removal_target={
                "did": PANEL_DID,
                "serial": fake.serial,
                "model": "px30_evb",
                "primary_abi": "arm64-v8a",
                "android_sdk": 27,
            },
        )
        admin = await hass_client()
        patches = _patch_panel(fake, server, pin)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
        ):
            first = await _run_repair_remove(hass, entry, admin)
            assert first["type"] == "form"
            assert first["errors"] == {"base": "removal_webview_rollback_unknown"}
            assert hass.config_entries.async_get_entry(entry.entry_id) is entry
            assert (
                ir.async_get(hass).async_get_issue(
                    DOMAIN, removal_issue_id(entry.entry_id)
                )
                is not None
            )
            assert not any(e.startswith("wv_uninstall") for e in fake.events())

            # Once ACTIVE_SHA succeeds on retry, removal finishes cleanly.
            fake.empty_active_sha = False
            retry = await _run_repair_remove(hass, entry, admin)
            assert retry["type"] == "create_entry"
            assert hass.config_entries.async_get_entry(entry.entry_id) is None
    finally:
        await server.close()


async def test_failed_users_probe_with_user_zero_never_uninstalls_and_retains_unknown(
    hass: HomeAssistant, tmp_path: Path, socket_enabled: None, hass_client: Any
) -> None:
    """USERS rc=1 with only user 0 printed must not uninstall and must retain Repair."""
    assert await async_setup_component(hass, "repairs", {})
    assert await async_setup_component(hass, DOMAIN, {})
    fake, server, pin = await _start_panel(tmp_path, android_sdk=27)
    try:
        (fake.state / "users_rc1").touch()
        entry = _make_entry(
            hass,
            server,
            ownership=fake.committed_ownership_record(mirror_acked_revision=2),
        )
        admin = await hass_client()
        patches = _patch_panel(fake, server, pin)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
        ):
            result = await _run_repair_remove(hass, entry, admin)
        assert result["type"] == "form"
        assert result["errors"] == {"base": "removal_webview_rollback_unknown"}
        assert hass.config_entries.async_get_entry(entry.entry_id) is entry
        assert (
            ir.async_get(hass).async_get_issue(DOMAIN, removal_issue_id(entry.entry_id))
            is not None
        )
        assert not any(e.startswith("wv_uninstall") for e in fake.events())
    finally:
        await server.close()


async def test_hidden_system_unrecorded_split_never_uninstalls_update(
    hass: HomeAssistant, tmp_path: Path, socket_enabled: None
) -> None:
    """Hidden system splits=[base, new] against base-only fallback never uninstalls."""
    fake, server, pin = await _start_panel(tmp_path, android_sdk=27)
    try:
        fake.set_active_committed(hidden_splits="base, new")
        entry = _make_entry(
            hass,
            server,
            ownership=fake.committed_ownership_record(mirror_acked_revision=2),
        )
        patches = _patch_panel(fake, server, pin)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
        ):
            result = await _run_options_remove(hass, entry)
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "removed_entry_deleted"
        assert not any(e.startswith("wv_uninstall") for e in fake.events())
    finally:
        await server.close()


async def test_delayed_entry_save_retains_durable_copy_through_ack_and_adoption(
    hass: HomeAssistant, tmp_path: Path, socket_enabled: None
) -> None:
    """Durable mirror survives interrupted adoption and delayed config_entries save."""
    import json

    from homeassistant.config_entries import STORAGE_KEY, STORAGE_VERSION
    from homeassistant.helpers import storage
    from homeassistant.helpers.aiohttp_client import async_get_clientsession
    from homeassistant.util.file import WriteError

    fake, server, _pin = await _start_panel(tmp_path, android_sdk=27)
    try:
        entry = _make_entry(hass, server, ownership=None)
        rev2 = fake.committed_ownership_record(revision=2, mirror_acked_revision=0)
        client = HaPaneldClient(
            async_get_clientsession(hass), PanelAddress("127.0.0.1", server.port)
        )

        # 1) Full disk while mirroring onto an existing entry must fail before ACK.
        real_write = storage.Store._async_write_data

        async def fail_pending_write(
            store_self: storage.Store[Any], data: dict[str, Any]
        ) -> None:
            if store_self.key == webview_ownership.PENDING_OWNERSHIP_STORAGE_KEY:
                raise WriteError("disk full")
            await real_write(store_self, data)

        with (
            patch.object(storage.Store, "_async_write_data", fail_pending_write),
            pytest.raises(WriteError),
        ):
            await webview_ownership.async_mirror_and_ack_webview_ownership(
                hass, rev2, entry=entry, client=client
            )
        assert CONF_WEBVIEW_OWNERSHIP not in entry.data
        assert fake.ownership_acks == []

        # 2) Once durable save works, mirror writes to durable store BEFORE ACK.
        assert await webview_ownership.async_mirror_and_ack_webview_ownership(
            hass, rev2, entry=entry, client=client
        )
        assert fake.ownership_acks == [{"revision": "2", "panel_id": PANEL_DID}]

        # Simulate Core restart BEFORE delayed core.config_entries save flushed:
        # entry.data loses CONF_WEBVIEW_OWNERSHIP and in-memory cache resets.
        hass.config_entries.async_update_entry(
            entry,
            data={k: v for k, v in entry.data.items() if k != CONF_WEBVIEW_OWNERSHIP},
        )
        hass.data.get(DOMAIN, {}).pop(
            webview_ownership.DATA_PENDING_WEBVIEW_OWNERSHIP, None
        )
        resolved = await webview_ownership.async_resolve_mirrored_webview_ownership(
            hass, entry
        )
        assert isinstance(resolved, dict)
        assert resolved["revision"] == 2

        # 3) Adoption copies into entry.data but MUST retain pending on disk until
        # core.config_entries on disk actually holds the record.
        assert await webview_ownership.async_adopt_pending_webview_ownership(
            hass, entry
        )
        assert entry.data[CONF_WEBVIEW_OWNERSHIP]["revision"] == 2

        # Simulate a second crash right after adoption before delayed entry save.
        hass.config_entries.async_update_entry(
            entry,
            data={k: v for k, v in entry.data.items() if k != CONF_WEBVIEW_OWNERSHIP},
        )
        hass.data.get(DOMAIN, {}).pop(
            webview_ownership.DATA_PENDING_WEBVIEW_OWNERSHIP, None
        )
        reloaded = await webview_ownership.async_load_pending_webview_ownership(hass)
        assert reloaded.get(PANEL_DID) is not None
        assert reloaded.get(PANEL_DID)["revision"] == 2  # type: ignore[index]

        # 4) Once core.config_entries on disk actually contains the saved revision,
        # adoption retires the redundant pending copy cleanly.
        storage_path = Path(hass.config.path(storage.STORAGE_DIR, STORAGE_KEY))
        saved_entries = json.dumps(
            {
                "version": STORAGE_VERSION,
                "minor_version": 1,
                "key": STORAGE_KEY,
                "data": {
                    "entries": [
                        {
                            "domain": DOMAIN,
                            "entry_id": entry.entry_id,
                            "unique_id": PANEL_DID,
                            "data": {
                                CONF_WEBVIEW_OWNERSHIP: (
                                    webview_ownership._stored_mirror_copy(rev2)
                                )
                            },
                        }
                    ]
                },
            }
        )

        def _write_entries() -> None:
            storage_path.parent.mkdir(parents=True, exist_ok=True)
            storage_path.write_text(saved_entries)

        await hass.async_add_executor_job(_write_entries)
        assert await webview_ownership.async_adopt_pending_webview_ownership(
            hass, entry
        )
        reloaded_after = webview_ownership.PendingWebViewOwnership(hass)
        await reloaded_after.async_load()
        assert reloaded_after.get(PANEL_DID) is None
    finally:
        await server.close()
