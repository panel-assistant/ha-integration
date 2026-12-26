"""Guarded platform-qualified WebView rollback executed over independent ADB.

Runs during Remove from this panel only after both supported panel app
identities are positively absent. Re-verifies hardware identity, firmware
fingerprint, single-user scope, exact committed APK path/version/SHA-256,
non-Play provenance, and exact recorded system fallback path/version/SHA-256/
validity immediately before issuing any package-manager rollback command.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath
from secrets import token_hex
from typing import TYPE_CHECKING, Any, Final

from . import adb_protocol, install_adb
from .webview_ownership import (
    fallback_eligible,
    is_package_name,
    is_sha256,
    is_system_path,
    parse_webview_ownership,
)

if TYPE_CHECKING:
    from adb_shell.adb_device_async import AdbDeviceAsync
    from adb_shell.auth.sign_pythonrsa import PythonRSASigner

    from .adb_protocol import AdbInstallTarget

_LOGGER = logging.getLogger(__name__)

PLAY_INSTALLERS: Final = frozenset({"com.android.vending"})
_ROLLBACK_TIMEOUT_SECONDS: Final = 90.0
_POST_OBSERVE_ATTEMPTS: Final = 3
_POST_OBSERVE_SETTLE_SECONDS: Final = 1.0

_SPLIT_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}\Z")
_USER_INFO_RE = re.compile(r"UserInfo\{(\d+):")
_VERSION_CODE_RE = re.compile(r"\bversionCode=(\d+)\b")
_TARGET_SDK_RE = re.compile(r"\btargetSdk=(\d+)\b")
_USER_INSTALLED_RE = re.compile(r"\binstalled=(true|false)\b")
_USER_HIDDEN_RE = re.compile(r"\bhidden=(true|false)\b")
_USER_ENABLED_RE = re.compile(r"\benabled=(\d+)\b")
_SHA256SUM_LINE_RE = re.compile(r"^([0-9a-fA-F]{64})\s+(.+)\Z")
_CURRENT_WV_RE = re.compile(
    r"^Current WebView package \(name, version\):\s*\(([^,)]+),\s*([^)]+)\)\Z"
)


class WebViewRollbackOutcome(StrEnum):
    """Completed disposition of the removal WebView rollback phase."""

    SKIPPED = "skipped"
    ALREADY_RESTORED = "already_restored"
    ROLLED_BACK = "rolled_back"


class WebViewRollbackError(Exception):
    """An eligible WebView rollback failed or remained unconfirmed."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True, slots=True)
class _ParsedPackageBlock:
    code_path: str
    version_name: str
    version_code: int
    target_sdk: int | None
    system_app: bool
    updated_system_app: bool
    installer_package: str | None
    initiating_package: str | None
    user_installed: bool
    user_hidden: bool
    user_enabled: bool
    splits: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class _WebViewServiceState:
    package_configured: bool
    package_valid: bool
    min_version_code: int | None
    min_target_sdk: int | None
    current_package: str | None
    current_version: str | None


@dataclass(frozen=True, slots=True)
class WebViewRollbackObservation:
    """Live Android WebView package and fallback state read over identity-bound ADB."""

    android_sdk: int
    build_fingerprint_sha256: str
    single_user: bool | None
    active: _ParsedPackageBlock | None
    hidden_system: _ParsedPackageBlock | None
    active_paths: tuple[str, ...]
    active_digests: Mapping[str, str]
    fallback_digests: Mapping[str, str]
    webview_service: _WebViewServiceState | None
    active_paths_ok: bool = True
    active_sha_ok: bool = True


def _parse_dumpsys_package_block(
    lines: list[str], section_header: str, pkg: str, user_id: int
) -> _ParsedPackageBlock | None:
    """Parse one ``Package [<pkg>]`` block in a dumpsys package section."""
    section_start = next(
        (i for i, line in enumerate(lines) if line.strip() == section_header), -1
    )
    if section_start < 0:
        return None
    pkg_prefix = f"Package [{pkg}]"
    block_start = -1
    for idx in range(section_start + 1, len(lines)):
        raw = lines[idx]
        if raw and not raw[0].isspace():
            break
        if raw.lstrip().startswith(pkg_prefix):
            block_start = idx
            break
    if block_start < 0:
        return None

    code_path = version_name = installer_package = initiating_package = None
    version_code = target_sdk = None
    flags: set[str] = set()
    pkg_flags: set[str] = set()
    has_pkg_flags = False
    splits: tuple[str, ...] | None = None
    user_installed: bool | None = None
    user_hidden: bool | None = None
    user_enabled: bool | None = None
    user_prefix = f"User {user_id}:"

    for idx in range(block_start + 1, len(lines)):
        raw = lines[idx]
        if raw and not raw[0].isspace():
            break
        trimmed = raw.strip()
        if trimmed.startswith("Package ["):
            break
        if trimmed.startswith("codePath="):
            code_path = trimmed.removeprefix("codePath=").strip()
        elif trimmed.startswith("versionCode="):
            if match := _VERSION_CODE_RE.search(trimmed):
                version_code = int(match.group(1))
            if match := _TARGET_SDK_RE.search(trimmed):
                target_sdk = int(match.group(1))
        elif trimmed.startswith("versionName="):
            version_name = trimmed.removeprefix("versionName=").strip()
        elif trimmed.startswith("installerPackageName="):
            val = trimmed.removeprefix("installerPackageName=").strip()
            installer_package = None if val in ("", "null") else val
        elif trimmed.startswith("initiatingPackageName="):
            val = trimmed.removeprefix("initiatingPackageName=").strip()
            initiating_package = None if val in ("", "null") else val
        elif trimmed.startswith("splits=[") and trimmed.endswith("]"):
            raw_splits = trimmed.partition("[")[2].rpartition("]")[0]
            splits = tuple(
                part.strip() for part in raw_splits.split(",") if part.strip()
            )
        elif trimmed.startswith("flags=[") and trimmed.endswith("]"):
            flags.update(trimmed.partition("[")[2].rpartition("]")[0].split())
        elif trimmed.startswith("pkgFlags=[") and trimmed.endswith("]"):
            has_pkg_flags = True
            pkg_flags.update(trimmed.partition("[")[2].rpartition("]")[0].split())
        elif trimmed.startswith(user_prefix):
            if match := _USER_INSTALLED_RE.search(trimmed):
                user_installed = match.group(1) == "true"
            if match := _USER_HIDDEN_RE.search(trimmed):
                user_hidden = match.group(1) == "true"
            if match := _USER_ENABLED_RE.search(trimmed):
                user_enabled = int(match.group(1)) in (0, 1)

    if not code_path or not version_name or version_code is None or version_code <= 0:
        return None
    effective_flags = pkg_flags if has_pkg_flags else flags
    return _ParsedPackageBlock(
        code_path=code_path,
        version_name=version_name,
        version_code=version_code,
        target_sdk=target_sdk,
        system_app="SYSTEM" in effective_flags,
        updated_system_app="UPDATED_SYSTEM_APP" in effective_flags,
        installer_package=installer_package,
        initiating_package=initiating_package,
        user_installed=user_installed is True,
        user_hidden=True if user_hidden is None else user_hidden,
        user_enabled=user_enabled is True,
        splits=splits,
    )


def _parse_single_user(lines: list[str], expected_user_id: int) -> bool | None:
    ids = {
        int(match.group(1)) for line in lines for match in _USER_INFO_RE.finditer(line)
    }
    return None if not ids else ids == {expected_user_id}


def _parse_webview_update_service(
    lines: list[str], pkg: str
) -> _WebViewServiceState | None:
    if not any(
        "WebView Update Service" in line or line.strip() == "WebView packages:"
        for line in lines
    ):
        return None
    min_vc = min_target_sdk = None
    cur_pkg = cur_ver = None
    in_packages = configured = valid = False
    for raw in lines:
        trimmed = raw.strip()
        if match := _CURRENT_WV_RE.fullmatch(trimmed):
            cur_pkg, cur_ver = match.group(1).strip(), match.group(2).strip()
        elif trimmed.startswith("Minimum WebView version code:"):
            val = trimmed.removeprefix("Minimum WebView version code:").strip()
            if val.isdigit():
                min_vc = int(val)
        elif trimmed.startswith("Minimum targetSdkVersion:"):
            val = trimmed.removeprefix("Minimum targetSdkVersion:").strip()
            if val.isdigit():
                min_target_sdk = int(val)
        elif trimmed == "WebView packages:":
            in_packages = True
        elif in_packages and trimmed.startswith(f"Valid package {pkg} "):
            configured = valid = True
        elif in_packages and (
            trimmed.startswith(f"Invalid package {pkg} ")
            or trimmed.startswith(f"WebView package {pkg} ")
        ):
            configured = True
    return _WebViewServiceState(
        configured, valid, min_vc, min_target_sdk, cur_pkg, cur_ver
    )


def _parse_sha256_lines(lines: list[str]) -> dict[str, str]:
    digests: dict[str, str] = {}
    for line in lines:
        if match := _SHA256SUM_LINE_RE.fullmatch(line.strip()):
            digests[match.group(2).strip()] = match.group(1).lower()
    return digests


def _split_digests_from_paths(paths: Mapping[str, str], base_path: str) -> list[str]:
    splits: list[str] = []
    for path, digest in paths.items():
        if path == base_path:
            continue
        name = PurePosixPath(path).name
        if name.endswith(".apk"):
            stem = name.removesuffix(".apk").removeprefix("split_")
            splits.append(f"{stem}:{digest}")
    return sorted(splits)


def _validate_shell_inputs(
    pkg: str, fallback_code_path: str, split_digests: list[str]
) -> tuple[str, str, tuple[str, ...]]:
    if not is_package_name(pkg) or not is_system_path(fallback_code_path):
        raise ValueError("invalid_webview_rollback_inputs")
    split_names: list[str] = []
    for entry in split_digests:
        name, sep, digest = entry.partition(":")
        if not sep or _SPLIT_NAME.fullmatch(name) is None or not is_sha256(digest):
            raise ValueError("invalid_webview_split_input")
        split_names.append(name)
    return pkg, fallback_code_path, tuple(split_names)


# Read-only observation probes redirect stderr (`2>/dev/null`) and keep section
# delimiters flowing (`; true`) so noisy Android shell errors cannot corrupt
# section framing; any missing field or hash fails closed in _parse_observe_webview.
def _observe_webview_command(
    nonce: str, pkg: str, fallback_code_path: str, fallback_splits: list[str]
) -> str:
    pkg, fallback_code_path, split_names = _validate_shell_inputs(
        pkg, fallback_code_path, fallback_splits
    )
    fallback_dir = str(PurePosixPath(fallback_code_path).parent)
    split_checks = "".join(
        f"; sha256sum '{fallback_dir}/split_{name}.apk' 2>/dev/null "
        f"|| sha256sum '{fallback_dir}/{name}.apk' 2>/dev/null"
        for name in split_names
    )
    pkg_filter = (
        f"hp_pkg=$(dumpsys package {pkg} 2>/dev/null); hp_rc=$?; "
        'printf "%s\\n" "$hp_pkg" | sed -n '
        "-e '/^[A-Za-z][A-Za-z0-9 _-]*:$/p' "
        "-e '/^[[:space:]]*Package \\[/p' "
        "-e '/^[[:space:]]*codePath=/p' "
        "-e '/^[[:space:]]*versionCode=/p' "
        "-e '/^[[:space:]]*versionName=/p' "
        "-e '/^[[:space:]]*installerPackageName=/p' "
        "-e '/^[[:space:]]*initiatingPackageName=/p' "
        "-e '/^[[:space:]]*flags=\\[/p' "
        "-e '/^[[:space:]]*pkgFlags=\\[/p' "
        "-e '/^[[:space:]]*splits=\\[/p' "
        "-e '/^[[:space:]]*User [0-9][0-9]*:/p'; "
        '(exit "$hp_rc")'
    )
    active_sha = (
        f"hp_rc=0; hp_paths=$(pm path {pkg} 2>/dev/null) || hp_rc=$?; "
        'if [ "$hp_rc" -eq 0 ]; then '
        'printf "%s\\n" "$hp_paths" | while IFS= read -r hp_l; do '
        "hp_p=${hp_l#package:}; "
        'if [ "$hp_p" != "$hp_l" ]; then '
        'sha256sum "$hp_p" 2>/dev/null || exit 1; '
        "fi; "
        "done || hp_rc=1; "
        'fi; (exit "$hp_rc")'
    )
    fallback_sha = f"sha256sum '{fallback_code_path}' 2>/dev/null{split_checks}; true"
    sections = (
        ("SDK", "getprop ro.build.version.sdk 2>/dev/null"),
        ("FINGERPRINT", "getprop ro.build.fingerprint 2>/dev/null"),
        ("USERS", "pm list users 2>/dev/null"),
        ("PKG", pkg_filter),
        ("ACTIVE_PATHS", f"pm path {pkg} 2>/dev/null"),
        ("ACTIVE_SHA", active_sha),
        ("FALLBACK_SHA", fallback_sha),
        ("WVU", "dumpsys webviewupdate 2>/dev/null"),
    )
    parts = [f"echo HAPANELD_WVOBS_BEGIN:{nonce}"]
    for name, cmd in sections:
        parts.append(
            f"echo HAPANELD_WVOBS_{name}_BEGIN:{nonce}; "
            f"{cmd}; echo HAPANELD_WVOBS_{name}_END:{nonce}:$?"
        )
    parts.append(f"echo HAPANELD_WVOBS_END:{nonce}")
    return "; ".join(parts)


def _parse_observe_webview(
    body: bytes, nonce: str, pkg: str, user_id: int
) -> WebViewRollbackObservation:
    sections = adb_protocol._parse_sections(
        body,
        prefix="WVOBS",
        nonce=nonce,
        names=(
            "SDK",
            "FINGERPRINT",
            "USERS",
            "PKG",
            "ACTIVE_PATHS",
            "ACTIVE_SHA",
            "FALLBACK_SHA",
            "WVU",
        ),
    )
    sdk_lines, sdk_rc = sections["SDK"]
    fp_lines, fp_rc = sections["FINGERPRINT"]
    if (
        sdk_rc != 0
        or len(sdk_lines) != 1
        or not sdk_lines[0].strip().isdigit()
        or fp_rc != 0
        or len(fp_lines) != 1
        or not fp_lines[0].strip()
    ):
        raise adb_protocol._MalformedAdbResponse
    fp_sha = hashlib.sha256(fp_lines[0].strip().encode("utf-8")).hexdigest()
    users_lines, users_rc = sections["USERS"]
    pkg_lines, pkg_rc = sections["PKG"]
    active_paths_lines, active_paths_rc = sections["ACTIVE_PATHS"]
    active_sha_lines, active_sha_rc = sections["ACTIVE_SHA"]
    wvu_lines, wvu_rc = sections["WVU"]
    active_paths = (
        tuple(
            line.removeprefix("package:").strip()
            for line in active_paths_lines
            if line.startswith("package:") and line.removeprefix("package:").strip()
        )
        if active_paths_rc == 0
        else ()
    )
    return WebViewRollbackObservation(
        android_sdk=int(sdk_lines[0].strip()),
        build_fingerprint_sha256=fp_sha,
        single_user=_parse_single_user(users_lines, user_id) if users_rc == 0 else None,
        active=(
            _parse_dumpsys_package_block(pkg_lines, "Packages:", pkg, user_id)
            if pkg_rc == 0
            else None
        ),
        hidden_system=(
            _parse_dumpsys_package_block(
                pkg_lines, "Hidden system packages:", pkg, user_id
            )
            if pkg_rc == 0
            else None
        ),
        active_paths=active_paths,
        active_digests=(
            _parse_sha256_lines(active_sha_lines) if active_sha_rc == 0 else {}
        ),
        fallback_digests=_parse_sha256_lines(sections["FALLBACK_SHA"][0]),
        webview_service=(
            _parse_webview_update_service(wvu_lines, pkg) if wvu_rc == 0 else None
        ),
        active_paths_ok=active_paths_rc == 0,
        active_sha_ok=active_sha_rc == 0,
    )


def rollback_shell_command(nonce: str, pkg: str, android_sdk: int) -> str:
    """Build the platform-qualified package-specific rollback command.

    Android 8/8.1 (API 26-27): ``pm uninstall <pkg>`` without ``--user`` or ``-k``.
    Android 9/10 (API 28-29): refused — ``pm uninstall-system-updates PACKAGE``
    ignores the package argument and removes all system-app updates.
    Android 11+ (API 30+): ``pm uninstall-system-updates <pkg>`` (package mandatory).
    """
    if not is_package_name(pkg):
        raise ValueError("invalid_webview_package")
    if android_sdk in (26, 27):
        cmd = f"pm uninstall {pkg}"
    elif android_sdk >= 30:
        cmd = f"pm uninstall-system-updates {pkg}"
    else:
        raise ValueError(f"unsupported_android_sdk:{android_sdk}")
    return (
        f"echo HAPANELD_WVROLLBACK_BEGIN:{nonce}; "
        f"{cmd} 2>&1; echo HAPANELD_WVROLLBACK_END:{nonce}:$?"
    )


def _code_path_contains(code_path: str, apk_path: str) -> bool:
    return apk_path == code_path or apk_path.startswith(code_path.rstrip("/") + "/")


def _fallback_paths_match(
    obs: WebViewRollbackObservation,
    fallback: Mapping[str, Any],
    code_path: str,
    *,
    allow_uninstalled_empty: bool = False,
) -> bool:
    """Return whether observed APK paths and hashes match the recorded fallback."""
    expected_count = 1 + len(fallback["split_sha256"])
    if not obs.active_paths:
        if not allow_uninstalled_empty:
            return False
        return bool(
            obs.fallback_digests.get(fallback["code_path"]) == fallback["apk_sha256"]
            and _split_digests_from_paths(obs.fallback_digests, fallback["code_path"])
            == fallback["split_sha256"]
        )
    if (
        len(obs.active_paths) != expected_count
        or len(set(obs.active_paths)) != expected_count
        or fallback["code_path"] not in obs.active_paths
        or any(
            not is_system_path(path) or not _code_path_contains(code_path, path)
            for path in obs.active_paths
        )
        or set(obs.active_digests) != set(obs.active_paths)
    ):
        return False
    return bool(
        obs.active_digests.get(fallback["code_path"]) == fallback["apk_sha256"]
        and _split_digests_from_paths(obs.active_digests, fallback["code_path"])
        == fallback["split_sha256"]
    )


def _fallback_is_exposed(
    obs: WebViewRollbackObservation, record: Mapping[str, Any]
) -> bool:
    """Return whether the unmodified recorded system fallback is the active package."""
    fallback = record["system_fallback"]
    active = obs.active
    return (
        active is not None
        and obs.build_fingerprint_sha256 == record["build_fingerprint_sha256"]
        and obs.single_user is True
        and active.system_app
        and not active.updated_system_app
        and active.version_code == fallback["version_code"]
        and active.version_name == fallback["version_name"]
        and _code_path_contains(active.code_path, fallback["code_path"])
        and _fallback_paths_match(
            obs,
            fallback,
            active.code_path,
            allow_uninstalled_empty=not active.user_installed,
        )
    )


def _fallback_matches_active(
    obs: WebViewRollbackObservation, record: Mapping[str, Any]
) -> bool:
    """Return whether the recorded system fallback is active, current, and usable."""
    fallback = record["system_fallback"]
    active = obs.active
    wvu = obs.webview_service
    if (
        not _fallback_is_exposed(obs, record)
        or active is None
        or wvu is None
        or not active.user_installed
        or active.user_hidden
        or not active.user_enabled
        or not obs.active_paths
        or not wvu.package_configured
        or not wvu.package_valid
        or wvu.current_package != record["provider_package"]
    ):
        return False
    if (
        wvu.min_version_code is not None
        and fallback["version_code"] < wvu.min_version_code
    ):
        return False
    return not (
        wvu.min_target_sdk is not None
        and (active.target_sdk is None or active.target_sdk < wvu.min_target_sdk)
    )


def _hidden_splits_match(
    hidden: _ParsedPackageBlock, fallback: Mapping[str, Any]
) -> bool:
    """Return whether hidden system split membership matches the recorded fallback."""
    if (
        hidden.splits is None
        or "base" not in hidden.splits
        or len(hidden.splits) != len(set(hidden.splits))
    ):
        return False
    expected = sorted(entry.partition(":")[0] for entry in fallback["split_sha256"])
    actual = sorted(name for name in hidden.splits if name != "base")
    return actual == expected


def _incomplete_observation_reason(obs: WebViewRollbackObservation) -> str | None:
    """Return a reason when live probes were incomplete rather than foreign/changed."""
    if obs.single_user is None:
        return "users_unreadable"
    if obs.active is None:
        return "active_package_missing"
    if obs.webview_service is None:
        return "webview_service_unreadable"
    if obs.active.user_installed and (not obs.active_paths_ok or not obs.active_paths):
        return "active_paths_unavailable"
    if obs.active_paths and (
        not obs.active_sha_ok or not set(obs.active_paths).issubset(obs.active_digests)
    ):
        return "active_digest_unavailable"
    if (
        not obs.active.user_installed
        and not obs.active_paths
        and not obs.fallback_digests
    ):
        return "fallback_digest_unavailable"
    return None


def _pre_mutation_skip_reason(
    obs: WebViewRollbackObservation, record: Mapping[str, Any]
) -> str | None:
    """Return a skip reason if live state is NOT an eligible PA-owned update."""
    active = obs.active
    if active is None:
        return "active_package_missing"
    if (
        active.installer_package in PLAY_INSTALLERS
        or active.initiating_package in PLAY_INSTALLERS
    ):
        return "play_managed"
    committed = record["committed"]
    source_path: str = committed["source_path"]
    if (
        not active.updated_system_app
        or not source_path.startswith("/data/")
        or active.version_code != committed["version_code"]
        or active.version_name != committed["version_name"]
        or (active.splits is not None and active.splits != ("base",))
        or not _code_path_contains(active.code_path, source_path)
        or obs.active_paths != (source_path,)
        or dict(obs.active_digests) != {source_path: committed["apk_sha256"]}
    ):
        return "live_update_foreign"

    fallback = record["system_fallback"]
    hidden = obs.hidden_system
    wvu = obs.webview_service
    if wvu is not None and wvu.current_package != record["provider_package"]:
        return "provider_changed"
    if (
        hidden is None
        or wvu is None
        or not hidden.system_app
        or hidden.updated_system_app
        or not hidden.user_installed
        or hidden.user_hidden
        or not hidden.user_enabled
        or hidden.version_code != fallback["version_code"]
        or hidden.version_name != fallback["version_name"]
        or not _code_path_contains(hidden.code_path, fallback["code_path"])
        or not _hidden_splits_match(hidden, fallback)
        or obs.fallback_digests.get(fallback["code_path"]) != fallback["apk_sha256"]
        or _split_digests_from_paths(obs.fallback_digests, fallback["code_path"])
        != fallback["split_sha256"]
        or not wvu.package_configured
        or not wvu.package_valid
    ):
        return "fallback_changed_or_unusable"
    if (
        wvu.min_version_code is not None
        and fallback["version_code"] < wvu.min_version_code
    ):
        return "fallback_below_floor"
    if wvu.min_target_sdk is not None and (
        hidden.target_sdk is None or hidden.target_sdk < wvu.min_target_sdk
    ):
        return "fallback_below_target_sdk"
    if obs.android_sdk in (28, 29) or obs.android_sdk < 26:
        return "unsupported_android_version"
    return None


def _record_skip_reason(
    raw_ownership: object, expected_panel_id: str | None
) -> tuple[dict[str, Any] | None, str | None]:
    """Validate mirrored ownership before opening any ADB connection."""
    if raw_ownership is None:
        return None, "no_record"
    record = parse_webview_ownership(raw_ownership)
    if record is None or record["revision"] < 1:
        return None, "malformed_record"
    if expected_panel_id is None or record["panel_id"] != expected_panel_id:
        return None, "panel_id_mismatch"
    if record["state"] != "committed":
        return None, f"ownership_{record['state']}"
    if record["single_user"] is not True:
        return None, "multi_user_unverified"
    fallback = record.get("system_fallback")
    if fallback is None or not fallback_eligible(fallback):
        return None, "unverified_fallback"
    if record.get("committed") is None:
        return None, "missing_committed"
    return record, None


def _adb_seams() -> Any:
    """Resolve install_adb dynamically so removal fixtures share one ADB seam."""
    return install_adb


async def _async_verify_identity(
    device: AdbDeviceAsync, target: AdbInstallTarget
) -> None:
    adb = _adb_seams()
    nonce = token_hex(16)
    adb._parse_identity_root(
        await adb._async_shell(
            device,
            adb._identity_root_command(nonce),
            read_timeout=adb._READ_TIMEOUT_SECONDS,
        ),
        nonce,
        target,
    )


async def _async_observe_on_device(
    device: AdbDeviceAsync, record: Mapping[str, Any]
) -> WebViewRollbackObservation:
    adb = _adb_seams()
    nonce = token_hex(16)
    pkg: str = record["provider_package"]
    fallback = record["system_fallback"]
    command = _observe_webview_command(
        nonce, pkg, fallback["code_path"], fallback["split_sha256"]
    )
    body = await adb._async_shell(
        device,
        command,
        read_timeout=adb._INSTALL_READ_TIMEOUT_SECONDS,
        transport_timeout=adb._INSTALL_READ_TIMEOUT_SECONDS,
    )
    return _parse_observe_webview(body, nonce, pkg, int(record["user_id"]))


async def _async_post_observe_on_device(
    device: AdbDeviceAsync, record: Mapping[str, Any]
) -> WebViewRollbackObservation:
    """Re-read live state after rollback, allowing brief WebViewUpdateService settle."""
    observed = await _async_observe_on_device(device, record)
    for _ in range(_POST_OBSERVE_ATTEMPTS - 1):
        if _fallback_matches_active(observed, record):
            return observed
        if (
            _incomplete_observation_reason(observed) is None
            and observed.active is not None
            and observed.active.updated_system_app
        ):
            return observed
        await asyncio.sleep(_POST_OBSERVE_SETTLE_SECONDS)
        observed = await _async_observe_on_device(device, record)
    return observed


async def async_rollback_owned_webview(
    target: AdbInstallTarget,
    signer: PythonRSASigner | None,
    raw_ownership: object,
    *,
    expected_panel_id: str | None,
    panel_name: str = "panel",
) -> tuple[WebViewRollbackOutcome, str]:
    """Remove only a provably PA-owned WebView update over an independent ADB route."""
    adb = _adb_seams()
    record, skip_reason = _record_skip_reason(raw_ownership, expected_panel_id)
    if record is None:
        assert skip_reason is not None
        _LOGGER.info(
            "Leaving WebView provider unchanged while removing %s (%s)",
            panel_name,
            skip_reason,
        )
        return WebViewRollbackOutcome.SKIPPED, skip_reason

    if target.local_shell is not None:
        raise WebViewRollbackError("webview_rollback_unknown", "local_shell_route")
    try:
        adb._validate_target(target)
    except adb_protocol.InstallAdbError as err:
        raise WebViewRollbackError("webview_rollback_unknown", err.code.value) from err

    pkg: str = record["provider_package"]
    device: AdbDeviceAsync | None = None
    mutation_started = False
    try:
        async with asyncio.timeout(_ROLLBACK_TIMEOUT_SECONDS):
            device = await adb._async_connect(target, signer)
            await _async_verify_identity(device, target)
            observed = await _async_observe_on_device(device, record)
            if observed.build_fingerprint_sha256 != record["build_fingerprint_sha256"]:
                _LOGGER.warning(
                    "Leaving WebView provider %s unchanged while removing %s (%s)",
                    pkg,
                    panel_name,
                    "firmware_changed",
                )
                return WebViewRollbackOutcome.SKIPPED, "firmware_changed"
            if observed.single_user is False:
                _LOGGER.warning(
                    "Leaving WebView provider %s unchanged while removing %s (%s)",
                    pkg,
                    panel_name,
                    "multi_user_ambiguous",
                )
                return WebViewRollbackOutcome.SKIPPED, "multi_user_ambiguous"
            if incomplete := _incomplete_observation_reason(observed):
                _LOGGER.warning(
                    "Incomplete WebView observation for %s on %s (%s); "
                    "retaining rollback Repair",
                    pkg,
                    panel_name,
                    incomplete,
                )
                raise WebViewRollbackError("webview_rollback_unknown", incomplete)
            if _fallback_matches_active(observed, record):
                _LOGGER.info(
                    "Recorded system WebView fallback is already active on %s; "
                    "no rollback needed",
                    panel_name,
                )
                return WebViewRollbackOutcome.ALREADY_RESTORED, "already_restored"
            if _fallback_is_exposed(observed, record):
                _LOGGER.warning(
                    "Recorded system WebView fallback for %s on %s is exposed "
                    "but not currently usable",
                    pkg,
                    panel_name,
                )
                raise WebViewRollbackError(
                    "webview_rollback_failed", "fallback_unusable"
                )

            live_skip = _pre_mutation_skip_reason(observed, record)
            if live_skip is not None:
                _LOGGER.warning(
                    "Leaving WebView provider %s unchanged while removing %s (%s)",
                    pkg,
                    panel_name,
                    live_skip,
                )
                return WebViewRollbackOutcome.SKIPPED, live_skip

            nonce = token_hex(16)
            command = rollback_shell_command(nonce, pkg, observed.android_sdk)
            mutation_started = True
            body = await adb._async_shell(
                device,
                command,
                read_timeout=adb._INSTALL_READ_TIMEOUT_SECONDS,
                transport_timeout=adb._INSTALL_READ_TIMEOUT_SECONDS,
            )
            # Parse framing only: Android 11 returns exit 1 even after printing Success.
            adb_protocol._parse_single_section(body, prefix="WVROLLBACK", nonce=nonce)
            after = await _async_post_observe_on_device(device, record)
            if _fallback_matches_active(after, record):
                _LOGGER.info(
                    "Removed Panel Assistant's WebView update for %s on %s; "
                    "system fallback %s (%s) is active and valid",
                    pkg,
                    panel_name,
                    record["system_fallback"]["version_name"],
                    record["system_fallback"]["version_code"],
                )
                return WebViewRollbackOutcome.ROLLED_BACK, "rolled_back"
            if incomplete := _incomplete_observation_reason(after):
                raise WebViewRollbackError("webview_rollback_unknown", incomplete)
            _LOGGER.warning(
                "WebView rollback of %s on %s did not expose the verified recorded "
                "system fallback",
                pkg,
                panel_name,
            )
            raise WebViewRollbackError(
                "webview_rollback_failed", "post_observe_mismatch"
            )
    except WebViewRollbackError:
        raise
    except adb_protocol.InstallAdbError as err:
        if err.code is adb_protocol.InstallAdbErrorCode.AUTHORIZATION_REQUIRED:
            raise WebViewRollbackError("adb_authorization", err.code.value) from err
        if err.code is adb_protocol.InstallAdbErrorCode.TARGET_CHANGED:
            raise WebViewRollbackError("panel_changed", err.code.value) from err
        if not mutation_started:
            raise WebViewRollbackError(
                "webview_rollback_unknown", err.code.value
            ) from err
    except (
        TimeoutError,
        adb_protocol._MalformedAdbResponse,
        adb_protocol._UnsafeAdbPacket,
        *adb_protocol._ADB_EXCEPTIONS,
    ) as err:
        if not mutation_started:
            raise WebViewRollbackError(
                "webview_rollback_unknown", type(err).__name__
            ) from err
    finally:
        await adb._async_close(device)

    # Transport dropped or timed out during/after rollback submission: reconnect
    # once to the same verified hardware identity and observe without replaying.
    reconnect_device: AdbDeviceAsync | None = None
    try:
        async with asyncio.timeout(adb._INSTALL_READ_TIMEOUT_SECONDS * 2):
            reconnect_device = await adb._async_connect(target, signer)
            await _async_verify_identity(reconnect_device, target)
            after = await _async_post_observe_on_device(reconnect_device, record)
            if _fallback_matches_active(after, record):
                _LOGGER.info(
                    "Confirmed WebView rollback of %s on %s after reconnecting",
                    pkg,
                    panel_name,
                )
                return WebViewRollbackOutcome.ROLLED_BACK, "rolled_back_after_reconnect"
            if incomplete := _incomplete_observation_reason(after):
                raise WebViewRollbackError("webview_rollback_unknown", incomplete)
            if _fallback_is_exposed(after, record):
                raise WebViewRollbackError(
                    "webview_rollback_failed", "fallback_unusable"
                )
    except adb_protocol.InstallAdbError as err:
        if err.code is adb_protocol.InstallAdbErrorCode.TARGET_CHANGED:
            raise WebViewRollbackError("panel_changed", err.code.value) from err
        if err.code is adb_protocol.InstallAdbErrorCode.AUTHORIZATION_REQUIRED:
            raise WebViewRollbackError("adb_authorization", err.code.value) from err
    except (
        TimeoutError,
        adb_protocol._MalformedAdbResponse,
        adb_protocol._UnsafeAdbPacket,
        *adb_protocol._ADB_EXCEPTIONS,
    ):
        pass
    finally:
        with suppress(Exception):
            await adb._async_close(reconnect_device)

    raise WebViewRollbackError("webview_rollback_unknown", "transport_lost")
