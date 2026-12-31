"""Install steps for a clean install or in-place app update over ADB.

This module deliberately does not own orchestration.  Every public operation
opens a fresh authenticated ADB connection (:mod:`adb_protocol`) and either
returns a small, privacy-safe result or raises :class:`InstallAdbError` with a
stable code.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import logging
import os
import re
import stat
from collections import defaultdict
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from secrets import token_hex
from time import time

from adb_shell.adb_device_async import AdbDeviceAsync
from adb_shell.auth.sign_pythonrsa import PythonRSASigner
from adb_shell.exceptions import (
    AdbConnectionError,
    AdbTimeoutError,
    DevicePathInvalidError,
    InvalidChecksumError,
    InvalidCommandError,
    InvalidResponseError,
    InvalidTransportError,
    PushFailedError,
    TcpTimeoutException,
)

from . import local_commands as typed
from .adb_protocol import (
    _ABI_PATTERN,
    _ADB_EXCEPTIONS,
    _READ_TIMEOUT_SECONDS,
    _RESIDUE_PATHS,
    _RESIDUE_PROBES,
    _ROOT_DATA_BASES,
    _SERIAL_PATTERN,
    _SERVICE_COMPONENT,
    _SU_PREFIXES,
    _SU_PROBE,
    _SU_TIMEOUT_SECONDS,
    _TRANSPORT_TIMEOUT_SECONDS,
    AdbInstallTarget,
    AdbPreflight,
    AdbRootMode,
    DenialReporter,
    InstallAdbError,
    InstallAdbErrorCode,
    InstallOutcome,
    LaunchOutcome,
    OwnerDenials,
    _artifact_observation_command,
    _async_close,
    _async_connect,
    _async_shell,
    _async_wait_for_completion,
    _boot_port_command,
    _bounded_uid,
    _cleanup_command,
    _compile_app_command,
    _decode_lines,
    _files_install_command,
    _identity_root_command,
    _install_command,
    _launch_command,
    _MalformedAdbResponse,
    _notification_grant_command,
    _package_command,
    _parse_artifact_observation,
    _parse_boot_port,
    _parse_cleanup,
    _parse_compile_app,
    _parse_files_install,
    _parse_identity_root,
    _parse_install_outcome,
    _parse_installed_apk_path,
    _parse_launch_outcome,
    _parse_notification_grant,
    _parse_package_present,
    _parse_path_state,
    _parse_permission_grant,
    _parse_preflight,
    _parse_remote_artifact,
    _parse_sections,
    _parse_single_section,
    _parse_status,
    _path_state_command,
    _permission_grant_command,
    _PermissionGrant,
    _preflight_command,
    _remote_artifact_command,
    _su_attempt_command,
    _UnsafeAdbPacket,
    _update_install_command,
    _validate_filesync_maxdata,
)
from .app_identity import (
    LEGACY_PACKAGE_ID,
    PACKAGE_ID,
    RELEASE_DEVICE_ADMIN_RECEIVER,
)
from .client import PanelAddress
from .client_errors import HandBackRefusedError
from .display_provisioning import (
    DisplayResponseError,
    DisplayResult,
    DisplaySizing,
    display_restore_command,
    display_sizing_command,
    parse_display_restore,
    parse_display_sizing,
)
from .home_chooser import HOME_QUERY as _HOME_QUERY
from .install_network import is_allowed_install_address
from .previous_home import transfer_previous_home
from .release import (
    _MAX_RENDERER_APK_BYTES as _MAX_APK_BYTES,
)
from .release import (
    _SHA256_PATTERN,
    InstallDescriptor,
    install_descriptor_valid,
)
from .vendor_provisioning import (
    SHELLY_LAUNCHER,
    UNREAD_SETUP_WARNING,
    VENDOR_HOME_COMMAND,
    DisplaySettlementRefused,
    ShellySetup,
    VendorResponseError,
    VendorSetup,
    parse_shelly_home_lockdown,
    parse_vendor_display_settlement,
    parse_vendor_restore,
    parse_vendor_setup,
    shelly_home_lockdown_command,
    vendor_display_settlement_command,
    vendor_restore_command,
    vendor_setup_command,
)

_LOGGER = logging.getLogger(__name__)


_REMOTE_PREFIX = "/data/local/tmp/ha-paneld-install-"
# One fixed name for every update of an installed app, so a lost connection can
# leave at most one APK behind. Clean installs have a slot of their own.
_UPDATE_SLOT_ID = hashlib.sha256(
    b"ha-paneld-device-local-update-slot-v1\0"
).hexdigest()[:32]
# Each host's slot has one owner at a time: an update, or the clean-up of what an
# interrupted one left.
_UPDATE_SLOTS: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


_INSTALL_READ_TIMEOUT_SECONDS = 30.0


_PREFLIGHT_TIMEOUT_SECONDS = 30.0


_STAGE_TIMEOUT_SECONDS = 180.0


# At 16 KiB/s a typical 16 MB APK gets about 19 minutes, while a panel
# which stops accepting bytes gets only 30 seconds. Even a large APK is bounded.
_STAGE_MIN_BYTES_PER_SECOND = 16 * 1024
_STAGE_MAX_TIMEOUT_SECONDS = 1800.0
_STAGE_NO_PROGRESS_SECONDS = 30.0
_SLOW_TRANSFER_BYTES_PER_SECOND = 100 * 1024


_INSTALL_TIMEOUT_SECONDS = 180.0


_COMPILE_TIMEOUT_SECONDS = 180.0


_LAUNCH_TIMEOUT_SECONDS = 30.0


_CLEANUP_TIMEOUT_SECONDS = 30.0


# The longest a clean-up may own the update slot. An update waits a little longer,
# so one still waiting then is behind another update.
_SLOT_CLEANUP_TIMEOUT_SECONDS = 10.0
_SLOT_WAIT_TIMEOUT_SECONDS = 15.0


_UPDATE_TIMEOUT_SECONDS = (
    _PREFLIGHT_TIMEOUT_SECONDS
    + _STAGE_TIMEOUT_SECONDS
    + _INSTALL_TIMEOUT_SECONDS
    + _CLEANUP_TIMEOUT_SECONDS
)


_REMOTE_MODE = stat.S_IFREG | 0o644


_JOB_ID_PATTERN = re.compile(r"^[0-9a-f]{32}\Z", flags=re.ASCII)


# A vendor build number travels to a public help page, so only a short,
# printable token is kept: Sonoff reports "4.0.12", others a longer build string.
_FIRMWARE_PATTERN = re.compile(r"[0-9A-Za-z][0-9A-Za-z ._+-]{0,79}", flags=re.ASCII)


class DefiniteCleanupReason(StrEnum):
    """States which allow deletion of the one job-owned staging path."""

    CANCELLED = "cancelled"
    INSTALL_SUCCEEDED = "install_succeeded"
    INSTALL_REFUSED = "install_refused"


@dataclass(frozen=True, slots=True)
class AppLaunch:
    """One launch's outcome and what the HOME claim before it did."""

    outcome: LaunchOutcome
    #: ``home_chooser.CHOOSER_OUTCOMES``, or None when the grant was unread.
    home_chooser: str | None
    #: The app that is the panel's home screen instead of this one, by package.
    home_launcher: str | None = None


@dataclass(frozen=True, slots=True)
class StagedApk:
    """Exact remote artifact verified after a completed FileSync push."""

    job_id: str
    remote_path: str
    apk_size: int
    apk_sha256: str


class DisplaySettlementError(InstallAdbError):
    """The vendor display settlement started and did not finish.

    The vendor may have been started or sent HOME, so the install still needs
    verification. ``step`` says why: the step the program named; ``timeout``,
    ``transport`` or ``unreadable`` when its answer never arrived whole or
    could not be read; or ``relaunch`` when it settled and the app's launch
    after it was in doubt.
    """

    def __init__(self, step: str) -> None:
        super().__init__(InstallAdbErrorCode.LAUNCH_AMBIGUOUS)
        self.step = step


class InstallAdbTransferError(InstallAdbError):
    """A failed copy's stable cause and measured, privacy-safe progress."""

    def __init__(
        self,
        code: InstallAdbErrorCode,
        *,
        reason: str,
        bytes_sent: int,
        elapsed_seconds: float,
        total_bytes: int,
    ) -> None:
        super().__init__(code)
        self.reason = reason
        self.bytes_sent = bytes_sent
        self.elapsed_seconds = elapsed_seconds
        self.total_bytes = total_bytes
        self.bytes_per_second = bytes_sent / max(elapsed_seconds, 0.001)
        self.slow = (
            elapsed_seconds >= _STAGE_NO_PROGRESS_SECONDS
            and self.bytes_per_second < _SLOW_TRANSFER_BYTES_PER_SECOND
        )
        self.args = (
            f"{code}: {reason}; {bytes_sent}/{total_bytes} bytes in "
            f"{elapsed_seconds:.1f}s ({self.bytes_per_second / 1024:.1f} KiB/s)",
        )


def _stage_timeout(apk_size: int) -> float:
    """Allow a slow copy time proportional to its verified local size."""
    return min(
        _STAGE_MAX_TIMEOUT_SECONDS,
        _STAGE_TIMEOUT_SECONDS + apk_size / _STAGE_MIN_BYTES_PER_SECOND,
    )


async def _async_push_apk(
    device: AdbDeviceAsync,
    file_descriptor: int,
    remote_path: str,
    descriptor: InstallDescriptor,
    code: InstallAdbErrorCode,
) -> None:
    """Keep copying while bytes advance, within one absolute size budget."""
    loop = asyncio.get_running_loop()
    started = loop.time()
    ceiling = started + _stage_timeout(descriptor.apk_size)
    deadline = min(ceiling, started + _STAGE_NO_PROGRESS_SECONDS)
    sent = 0
    try:
        async with asyncio.timeout_at(deadline) as timeout:

            async def progress(_path: str, amount: int, _total: int) -> None:
                # adb-shell reports each chunk's length, not a cumulative count.
                # Repeated/empty callbacks cannot extend the absolute ceiling.
                nonlocal sent, deadline
                if amount > 0 and sent < descriptor.apk_size:
                    sent = min(descriptor.apk_size, sent + amount)
                    deadline = min(ceiling, loop.time() + _STAGE_NO_PROGRESS_SECONDS)
                    timeout.reschedule(deadline)

            await device.push(
                f"/proc/self/fd/{file_descriptor}",
                remote_path,
                st_mode=_REMOTE_MODE,
                mtime=int(time()),
                progress_callback=progress,
                transport_timeout_s=_TRANSPORT_TIMEOUT_SECONDS,
                read_timeout_s=_INSTALL_READ_TIMEOUT_SECONDS,
            )
    except (
        TimeoutError,
        _MalformedAdbResponse,
        _UnsafeAdbPacket,
        *_ADB_EXCEPTIONS,
    ) as err:
        reason = (
            "stage_timeout"
            if isinstance(err, TimeoutError) and loop.time() >= ceiling
            else "no_progress"
            if isinstance(err, TimeoutError) and loop.time() >= deadline
            else "packet_timeout"
            if isinstance(err, (TimeoutError, AdbTimeoutError, TcpTimeoutException))
            else "connection_closed"
            if isinstance(err, (AdbConnectionError, OSError))
            else "response_invalid"
        )
        failure = InstallAdbTransferError(
            code,
            reason=reason,
            bytes_sent=sent,
            elapsed_seconds=loop.time() - started,
            total_bytes=descriptor.apk_size,
        )
        _LOGGER.warning("ADB APK transfer failed: %s", failure, exc_info=True)
        raise failure from err


def _remote_path(job_id: str) -> str:
    if not isinstance(job_id, str) or _JOB_ID_PATTERN.fullmatch(job_id) is None:
        raise InstallAdbError(InstallAdbErrorCode.INVALID_REQUEST)
    return f"{_REMOTE_PREFIX}{job_id}.apk"


def _validate_target(target: AdbInstallTarget) -> None:
    if (
        not isinstance(target.address, PanelAddress)
        or not isinstance(target.address.host, str)
        or isinstance(target.address.port, bool)
        or not isinstance(target.address.port, int)
        or not 1 <= target.address.port <= 65535
        or not isinstance(target.serial, str)
        or not isinstance(target.model, str)
        or not isinstance(target.primary_abi, str)
    ):
        raise InstallAdbError(InstallAdbErrorCode.INVALID_REQUEST)
    if target.local_shell is None:
        try:
            address = ipaddress.ip_address(target.address.host)
        except ValueError:
            raise InstallAdbError(InstallAdbErrorCode.INVALID_REQUEST) from None
        if not is_allowed_install_address(address):
            raise InstallAdbError(InstallAdbErrorCode.INVALID_REQUEST)
    if (
        _SERIAL_PATTERN.fullmatch(target.serial) is None
        or target.model != target.model.strip()
        or not 1 <= len(target.model) <= 128
        or not target.model.isprintable()
        or _ABI_PATTERN.fullmatch(target.primary_abi) is None
        or isinstance(target.android_sdk, bool)
        or not isinstance(target.android_sdk, int)
        or not 1 <= target.android_sdk <= 100
    ):
        raise InstallAdbError(InstallAdbErrorCode.INVALID_REQUEST)


def _validate_descriptor(descriptor: InstallDescriptor) -> None:
    # The contract also binds the file name, whichever engine the build brings.
    if not install_descriptor_valid(descriptor):
        raise InstallAdbError(InstallAdbErrorCode.INVALID_REQUEST)


def _validate_request(target: AdbInstallTarget, descriptor: InstallDescriptor) -> None:
    if not isinstance(target, AdbInstallTarget) or not isinstance(
        descriptor, InstallDescriptor
    ):
        raise InstallAdbError(InstallAdbErrorCode.INVALID_REQUEST)
    _validate_target(target)
    _validate_descriptor(descriptor)


# POST_NOTIFICATIONS became a runtime permission in Android 13 (API 33).
_NOTIFICATIONS_RUNTIME_SDK = 33

# What a person loses without a grant, by the permission parser's own names.
_GRANT_CONSEQUENCES = {
    "modify system settings": "touch sounds stay unavailable",
    "install packages": "the panel cannot install its own update with a tap",
    "secure settings": "the screen dims instead of switching off",
    "grant readback": "Panel Assistant cannot tell which permissions it lacks",
}


def _require_expected_root_mode(observed: AdbRootMode, expected: AdbRootMode) -> None:
    if observed is not expected:
        raise InstallAdbError(InstallAdbErrorCode.ROOT_MODE_CHANGED)


def _validate_expected_root_mode(expected: AdbRootMode) -> None:
    if not isinstance(expected, AdbRootMode):
        raise InstallAdbError(InstallAdbErrorCode.INVALID_REQUEST)


def _validate_staged_apk(staged: StagedApk) -> str:
    if (
        not isinstance(staged, StagedApk)
        or not isinstance(staged.job_id, str)
        or not isinstance(staged.remote_path, str)
        or isinstance(staged.apk_size, bool)
        or not isinstance(staged.apk_size, int)
        or not isinstance(staged.apk_sha256, str)
    ):
        raise InstallAdbError(InstallAdbErrorCode.INVALID_REQUEST)
    remote_path = _remote_path(staged.job_id)
    if (
        staged.remote_path != remote_path
        or not 1 <= staged.apk_size <= _MAX_APK_BYTES
        or _SHA256_PATTERN.fullmatch(staged.apk_sha256) is None
    ):
        raise InstallAdbError(InstallAdbErrorCode.INVALID_REQUEST)
    return remote_path


async def _async_preflight_on_device(
    device: AdbDeviceAsync,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
    *,
    admit_installed_target: bool = False,
) -> AdbPreflight:
    nonce = token_hex(16)
    body = await _async_shell(
        device, _preflight_command(nonce), read_timeout=_READ_TIMEOUT_SECONDS
    )
    preflight = _parse_preflight(
        body, nonce, target, descriptor, admit_installed_target=admit_installed_target
    )
    if preflight.root_mode is AdbRootMode.ROOT_SU:
        await _async_prove_su(
            device, admitted=preflight, target_package_id=descriptor.package_id
        )
    return preflight


async def _async_prove_su(
    device: AdbDeviceAsync,
    *,
    admitted: AdbPreflight | None,
    target_package_id: str | None = None,
) -> str:
    """Prove delegated root afresh without elevating any mutation command.

    ``admitted`` is the preflight this root reading has to agree with, or None
    when only root itself is being re-proved. ``target_package_id`` names the
    package that preflight was about, because the data an installed target owns
    is expected exactly where that target was reported.
    """
    clean = admitted is not None
    # How each form ended, for the report when none gives root.
    outcomes: list[str] = []
    for prefix in _SU_PREFIXES:
        nonce = token_hex(16)
        try:
            async with asyncio.timeout(_SU_TIMEOUT_SECONDS):
                body = await _async_shell(
                    device,
                    _su_attempt_command(prefix, nonce, clean=clean),
                    read_timeout=_SU_TIMEOUT_SECONDS,
                    transport_timeout=_SU_TIMEOUT_SECONDS,
                )
        except TimeoutError, AdbTimeoutError, TcpTimeoutException:
            # Some su dialects wait on stdin for a form they do not take
            # (Magisk's `su 0 '<cmd>'`); the next form may still answer.
            outcomes.append(f"{prefix}: timeout")
            continue
        lines = _decode_lines(body)
        if not lines or lines[0] != f"HAPANELD_DELEGATE_BEGIN:{nonce}":
            raise _MalformedAdbResponse
        status = _parse_status(lines[-1], "DELEGATE", nonce)
        if status is None:
            raise _MalformedAdbResponse
        if status != 0:
            outcomes.append(f"{prefix}: exit {status}")
            continue  # A different vendor dialect may be needed.
        names: tuple[str, ...] = ("UID",)
        if clean:
            names += tuple(f"BASE{i}" for i in range(len(_ROOT_DATA_BASES)))
            names += tuple(f"RESIDUE{i}" for i in range(len(_RESIDUE_PATHS)))
        sections = _parse_sections(
            ("\n".join(lines[1:-1]) + "\n").encode(),
            prefix="SU",
            nonce=nonce,
            names=names,
        )
        uid_lines, uid_status = sections["UID"]
        if (uid_lines, uid_status) != (["0"], 0):
            shown = _bounded_uid(uid_lines) if uid_status == 0 else "unread"
            raise InstallAdbError(
                InstallAdbErrorCode.ROOT_STATE_AMBIGUOUS,
                probe=f"{_SU_PROBE}{prefix} ran as uid {shown}",
            )
        if admitted is not None:
            for index, base in enumerate(_ROOT_DATA_BASES):
                if sections[f"BASE{index}"] != (["readable"], 0):
                    raise InstallAdbError(
                        InstallAdbErrorCode.ROOT_STATE_AMBIGUOUS,
                        probe=f"{_SU_PROBE}{prefix} cannot read {base}",
                    )
            # Root can see data directories the unprivileged shell cannot, so
            # this is the authoritative residue reading. It is judged against
            # the same rule.
            for index in range(len(_RESIDUE_PATHS)):
                values, status = sections[f"RESIDUE{index}"]
                if status != 0 or values not in (["absent"], ["present"]):
                    raise _MalformedAdbResponse
                owner = _RESIDUE_PROBES[index][0]
                expected = admitted.target_installed and owner == target_package_id
                if values == ["present"] and not expected:
                    raise InstallAdbError(InstallAdbErrorCode.TARGET_NOT_CLEAN)
        return prefix
    # No form answering at all means the panel itself is not answering.
    if all(outcome.endswith(": timeout") for outcome in outcomes):
        raise InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE)
    raise InstallAdbError(
        InstallAdbErrorCode.ROOT_STATE_AMBIGUOUS,
        probe=f"{_SU_PROBE}no form gave root ({', '.join(outcomes)})",
    )


async def _async_typed(
    target: AdbInstallTarget, verb: str, *args: str
) -> dict[str, str]:
    """Run one typed command and pin its reply to the proved panel."""
    if target.local_commands is None:
        raise InstallAdbError(InstallAdbErrorCode.INVALID_REQUEST)
    fields = await target.local_commands.run(verb, args)
    typed.require_target(fields, target)
    return fields


async def _async_identity_root(
    device: AdbDeviceAsync, target: AdbInstallTarget
) -> AdbRootMode:
    """Prove the panel's identity and read its posture, typed or by shell."""
    if target.local_commands is not None:
        fields = await target.local_commands.run(typed.VERB_IDENTITY)
        return typed.require_target(fields, target)
    nonce = token_hex(16)
    return _parse_identity_root(
        await _async_shell(
            device,
            _identity_root_command(nonce),
            read_timeout=_READ_TIMEOUT_SECONDS,
        ),
        nonce,
        target,
    )


async def _async_typed_section(
    target: AdbInstallTarget, verb: str, *args: str
) -> dict[str, str]:
    """A typed read-only or restore command, with the shell section's errors."""
    _validate_target(target)
    try:
        return await _async_typed(target, verb, *args)
    except InstallAdbError:
        raise
    except TimeoutError, _MalformedAdbResponse:
        raise InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE) from None


async def _async_require_identity_root(
    device: AdbDeviceAsync,
    target: AdbInstallTarget,
    expected_root_mode: AdbRootMode,
) -> None:
    observed_root_mode = await _async_identity_root(device, target)
    _require_expected_root_mode(observed_root_mode, expected_root_mode)
    if observed_root_mode is AdbRootMode.ROOT_SU:
        await _async_prove_su(device, admitted=None)


def _verified_apk_identity(
    status: os.stat_result, expected_size: int
) -> tuple[int, int, int, int, int, int, int, int]:
    if (
        not stat.S_ISREG(status.st_mode)
        or stat.S_IMODE(status.st_mode) != 0o600
        or status.st_uid != os.geteuid()
        or status.st_nlink != 1
        or status.st_size != expected_size
    ):
        raise InstallAdbError(InstallAdbErrorCode.LOCAL_ARTIFACT_INVALID)
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_uid,
        status.st_nlink,
        status.st_size,
        status.st_mtime_ns,
        status.st_ctime_ns,
    )


def _open_verified_apk(path: Path, descriptor: InstallDescriptor) -> int:
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_NONBLOCK"):
        raise InstallAdbError(InstallAdbErrorCode.LOCAL_ARTIFACT_INVALID)
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        path_stat = os.lstat(path)
        file_descriptor = os.open(path, flags)
    except OSError, TypeError, ValueError:
        raise InstallAdbError(InstallAdbErrorCode.LOCAL_ARTIFACT_INVALID) from None
    try:
        path_identity = _verified_apk_identity(path_stat, descriptor.apk_size)
        opened_identity = _verified_apk_identity(
            os.fstat(file_descriptor), descriptor.apk_size
        )
        if opened_identity != path_identity:
            raise InstallAdbError(InstallAdbErrorCode.LOCAL_ARTIFACT_INVALID)
        digest = hashlib.sha256()
        actual_size = 0
        while chunk := os.read(file_descriptor, 1024 * 1024):
            actual_size += len(chunk)
            if actual_size > descriptor.apk_size:
                raise InstallAdbError(InstallAdbErrorCode.LOCAL_ARTIFACT_INVALID)
            digest.update(chunk)
        if (
            actual_size != descriptor.apk_size
            or digest.hexdigest() != descriptor.apk_sha256
            or _verified_apk_identity(os.fstat(file_descriptor), descriptor.apk_size)
            != opened_identity
            or _verified_apk_identity(os.lstat(path), descriptor.apk_size)
            != opened_identity
        ):
            raise InstallAdbError(InstallAdbErrorCode.LOCAL_ARTIFACT_INVALID)
        os.lseek(file_descriptor, 0, os.SEEK_SET)
        return file_descriptor
    except InstallAdbError:
        os.close(file_descriptor)
        raise
    except OSError, TypeError, ValueError:
        os.close(file_descriptor)
        raise InstallAdbError(InstallAdbErrorCode.LOCAL_ARTIFACT_INVALID) from None
    except BaseException:
        os.close(file_descriptor)
        raise


async def _async_open_verified_apk(path: Path, descriptor: InstallDescriptor) -> int:
    """Retain custody of a raw descriptor across caller cancellation."""
    worker = asyncio.create_task(
        asyncio.to_thread(_open_verified_apk, path, descriptor)
    )
    cancelled = await _async_wait_for_completion(worker)
    if cancelled:
        try:
            file_descriptor = worker.result()
        except BaseException:
            pass
        else:
            with suppress(OSError):
                os.close(file_descriptor)
        raise asyncio.CancelledError
    return worker.result()


async def _async_verify_remote_artifact(
    device: AdbDeviceAsync, remote_path: str, descriptor: InstallDescriptor
) -> None:
    nonce = token_hex(16)
    body = await _async_shell(
        device,
        _remote_artifact_command(nonce, remote_path),
        read_timeout=_INSTALL_READ_TIMEOUT_SECONDS,
        transport_timeout=_INSTALL_READ_TIMEOUT_SECONDS,
    )
    try:
        mode, size, sha256 = _parse_remote_artifact(body, nonce, remote_path)
    except _MalformedAdbResponse:
        raise InstallAdbError(InstallAdbErrorCode.STAGE_VERIFICATION_FAILED) from None
    if (
        not stat.S_ISREG(mode)
        or stat.S_IMODE(mode) != 0o644
        or size != descriptor.apk_size
        or sha256 != descriptor.apk_sha256
    ):
        raise InstallAdbError(InstallAdbErrorCode.STAGE_VERIFICATION_FAILED)


async def async_preflight_install(
    target: AdbInstallTarget,
    signer: PythonRSASigner,
    descriptor: InstallDescriptor,
    *,
    admit_installed_target: bool = False,
    authorize: bool = True,
) -> AdbPreflight:
    """Re-prove clean admission, changing nothing the owner has on the panel.

    `admit_installed_target` reports a panel already holding exactly this
    package as `target_installed` instead of refusing it. The caller then owns
    what happens next, and may not stage or install on that panel. The APK an
    interrupted update left on such a panel is removed here.
    """
    _validate_request(target, descriptor)
    device: AdbDeviceAsync | None = None
    try:
        async with asyncio.timeout(_PREFLIGHT_TIMEOUT_SECONDS):
            device = await _async_connect(target, signer, authorize=authorize)
            preflight = await _async_preflight_on_device(
                device,
                target,
                descriptor,
                admit_installed_target=admit_installed_target,
            )
        # Outside that limit, so a slow clean-up cannot undo a good answer.
        if preflight.target_installed:
            await _async_clear_update_slot(device, target)
        return preflight
    except InstallAdbError:
        raise
    except (
        TimeoutError,
        _MalformedAdbResponse,
        _UnsafeAdbPacket,
        *_ADB_EXCEPTIONS,
    ):
        raise InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE) from None
    finally:
        await _async_close(device)


async def async_verify_installed_target(
    target: AdbInstallTarget,
    signer: PythonRSASigner,
    *,
    expected_root_mode: AdbRootMode,
    package_id: str,
) -> None:
    """Re-prove the exact target and installed package without mutation."""
    if not isinstance(target, AdbInstallTarget) or package_id != PACKAGE_ID:
        raise InstallAdbError(InstallAdbErrorCode.INVALID_REQUEST)
    _validate_target(target)
    _validate_expected_root_mode(expected_root_mode)
    device: AdbDeviceAsync | None = None
    try:
        async with asyncio.timeout(_PREFLIGHT_TIMEOUT_SECONDS):
            device = await _async_connect(target, signer)
            await _async_require_identity_root(device, target, expected_root_mode)
            nonce = token_hex(16)
            _parse_package_present(
                await _async_shell(
                    device,
                    _package_command(nonce, package_id),
                    read_timeout=_READ_TIMEOUT_SECONDS,
                ),
                nonce,
            )
    except InstallAdbError:
        raise
    except (
        TimeoutError,
        AdbConnectionError,
        AdbTimeoutError,
        OSError,
        TcpTimeoutException,
    ):
        raise InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE) from None
    except (
        _MalformedAdbResponse,
        _UnsafeAdbPacket,
        DevicePathInvalidError,
        InvalidChecksumError,
        InvalidCommandError,
        InvalidResponseError,
        InvalidTransportError,
        PushFailedError,
    ):
        raise InstallAdbError(InstallAdbErrorCode.TARGET_RESPONSE_INVALID) from None
    finally:
        await _async_close(device)


async def async_installed_artifact_size(
    target: AdbInstallTarget,
    signer: PythonRSASigner,
    descriptor: InstallDescriptor,
    *,
    expected_root_mode: AdbRootMode,
    authorize: bool = True,
) -> int | None:
    """Return the installed APK's size when the panel runs exactly these bytes.

    The installed package's own APK is measured and hashed, and compared with
    the signed descriptor. Equal size and digest mean the panel is already
    running the very bytes this job would install, so installing them again
    would change nothing on it. Anything else returns None: a different build
    of the same application is never admitted here, and this observation
    mutates nothing.
    """
    _validate_request(target, descriptor)
    _validate_expected_root_mode(expected_root_mode)
    device: AdbDeviceAsync | None = None
    try:
        async with asyncio.timeout(_PREFLIGHT_TIMEOUT_SECONDS):
            device = await _async_connect(target, signer, authorize=authorize)
            await _async_require_identity_root(device, target, expected_root_mode)
            return await _async_installed_artifact_size_on_device(device, descriptor)
    except InstallAdbError:
        raise
    except (
        TimeoutError,
        AdbConnectionError,
        AdbTimeoutError,
        OSError,
        TcpTimeoutException,
    ):
        raise InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE) from None
    except (
        _MalformedAdbResponse,
        _UnsafeAdbPacket,
        DevicePathInvalidError,
        InvalidChecksumError,
        InvalidCommandError,
        InvalidResponseError,
        InvalidTransportError,
        PushFailedError,
    ):
        raise InstallAdbError(InstallAdbErrorCode.TARGET_RESPONSE_INVALID) from None
    finally:
        await _async_close(device)


async def _async_installed_artifact_size_on_device(
    device: AdbDeviceAsync, descriptor: InstallDescriptor
) -> int | None:
    """Read exact installed bytes through the caller's verified connection."""
    nonce = token_hex(16)
    path = _parse_installed_apk_path(
        await _async_shell(
            device,
            _package_command(nonce, descriptor.package_id),
            read_timeout=_READ_TIMEOUT_SECONDS,
        ),
        nonce,
    )
    if path is None:
        return None
    nonce = token_hex(16)
    mode, size, digest = _parse_artifact_observation(
        await _async_shell(
            device,
            _artifact_observation_command(nonce, path, prepare=False),
            read_timeout=_READ_TIMEOUT_SECONDS,
        ),
        nonce,
        path,
        prepare=False,
    )
    if (
        not stat.S_ISREG(mode)
        or size != descriptor.apk_size
        or digest != descriptor.apk_sha256
    ):
        return None
    return size


async def _async_clear_interrupted_stage(
    target: AdbInstallTarget,
    signer: PythonRSASigner,
    root_mode: AdbRootMode,
    remote_path: str,
    *,
    device: AdbDeviceAsync | None = None,
) -> None:
    """Try once to remove this integration's own stage before any install ran.

    Best effort: a link that stalled usually stays down, and the next stage
    removes the file anyway. Without ``device`` a fresh connection is made and
    closed here.
    """
    connection = device
    try:
        async with asyncio.timeout(_CLEANUP_TIMEOUT_SECONDS):
            if connection is None:
                connection = await _async_connect(target, signer)
            await _async_require_identity_root(connection, target, root_mode)
            await _async_empty_slot(connection, remote_path)
    except (
        InstallAdbError,
        TimeoutError,
        _MalformedAdbResponse,
        _UnsafeAdbPacket,
        *_ADB_EXCEPTIONS,
    ):
        _LOGGER.warning("Could not clear an interrupted ADB stage")
    finally:
        if device is None:
            await _async_close(connection)


async def _async_clear_update_slot(
    device: AdbDeviceAsync, target: AdbInstallTarget
) -> None:
    """Remove the APK an update left when its connection was lost.

    The caller has proved the panel on this connection. Best effort: the next
    connection tries again, and the next update clears the slot itself.
    """
    slot = _UPDATE_SLOTS[target.address.host]
    if target.local_shell is not None or slot.locked():
        return
    try:
        async with asyncio.timeout(_SLOT_CLEANUP_TIMEOUT_SECONDS), slot:
            await _async_empty_slot(device, _remote_path(_UPDATE_SLOT_ID))
    except (
        TimeoutError,
        _MalformedAdbResponse,
        _UnsafeAdbPacket,
        *_ADB_EXCEPTIONS,
    ):
        _LOGGER.debug("Could not clear the update slot on %s", target.address.host)


async def _async_empty_slot(device: AdbDeviceAsync, remote_path: str) -> None:
    """Remove a staged APK. A package manager that has it open still reads it all."""
    nonce = token_hex(16)
    _parse_cleanup(
        await _async_shell(
            device,
            _cleanup_command(nonce, remote_path),
            read_timeout=_READ_TIMEOUT_SECONDS,
        ),
        nonce,
    )


async def async_stage_apk(
    target: AdbInstallTarget,
    signer: PythonRSASigner,
    descriptor: InstallDescriptor,
    job_id: str,
    local_apk: Path,
    *,
    expected_root_mode: AdbRootMode,
) -> StagedApk:
    """Revalidate, push and authenticate one exact job-owned APK."""
    _validate_request(target, descriptor)
    _validate_expected_root_mode(expected_root_mode)
    remote_path = _remote_path(job_id)
    if not isinstance(local_apk, Path):
        raise InstallAdbError(InstallAdbErrorCode.INVALID_REQUEST)
    device: AdbDeviceAsync | None = None
    file_descriptor: int | None = None
    mutation_started = False
    try:
        async with asyncio.timeout(
            _STAGE_TIMEOUT_SECONDS + _stage_timeout(descriptor.apk_size)
        ):
            file_descriptor = await _async_open_verified_apk(local_apk, descriptor)
            device = await _async_connect(target, signer)
            preflight = await _async_preflight_on_device(device, target, descriptor)
            _require_expected_root_mode(preflight.root_mode, expected_root_mode)
            nonce = token_hex(16)
            occupied = _parse_path_state(
                await _async_shell(
                    device,
                    _path_state_command(nonce, remote_path),
                    read_timeout=_READ_TIMEOUT_SECONDS,
                ),
                nonce,
            )
            if occupied:
                # Only this integration writes its staging slot, and nothing in
                # it is installed before its size and hash are checked, so an
                # earlier attempt's leftover is removed rather than refused:
                # refusing it locked the panel out of every later install.
                _LOGGER.warning(
                    "Removing a staged APK an earlier install left on %s",
                    target.address.host,
                )
                try:
                    await _async_empty_slot(device, remote_path)
                except _MalformedAdbResponse:
                    raise InstallAdbError(
                        InstallAdbErrorCode.STAGING_PATH_OCCUPIED
                    ) from None
            _validate_filesync_maxdata(device)
            mutation_started = True
            await _async_push_apk(
                device,
                file_descriptor,
                remote_path,
                descriptor,
                InstallAdbErrorCode.STAGE_INTERRUPTED,
            )
            await _async_verify_remote_artifact(device, remote_path, descriptor)
            return StagedApk(
                job_id=job_id,
                remote_path=remote_path,
                apk_size=descriptor.apk_size,
                apk_sha256=descriptor.apk_sha256,
            )
    except InstallAdbError:
        if mutation_started:
            await _async_close(device)
            device = None
            await _async_clear_interrupted_stage(
                target, signer, expected_root_mode, remote_path
            )
        raise
    except (
        TimeoutError,
        _MalformedAdbResponse,
        _UnsafeAdbPacket,
        *_ADB_EXCEPTIONS,
    ) as err:
        _LOGGER.warning("ADB operation failed: %s", type(err).__name__, exc_info=True)
        if not mutation_started:
            raise InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE) from err
        # The copy stopped. Nothing was installed, so this is a connection
        # failure the owner can retry; the stalled link is dropped and the
        # panel asked once more to remove the partial file.
        await _async_close(device)
        device = None
        await _async_clear_interrupted_stage(
            target, signer, expected_root_mode, remote_path
        )
        raise InstallAdbError(InstallAdbErrorCode.STAGE_INTERRUPTED) from err
    finally:
        try:
            await _async_close(device)
        finally:
            if file_descriptor is not None:
                descriptor_to_close = file_descriptor
                file_descriptor = None
                os.close(descriptor_to_close)


async def async_install_staged_apk(
    target: AdbInstallTarget,
    signer: PythonRSASigner,
    descriptor: InstallDescriptor,
    job_id: str,
    *,
    expected_root_mode: AdbRootMode,
    before_install: Callable[[], Awaitable[None]],
) -> InstallOutcome:
    """Revalidate and run exactly one non-replacing package installation."""
    _validate_request(target, descriptor)
    _validate_expected_root_mode(expected_root_mode)
    remote_path = _remote_path(job_id)
    device: AdbDeviceAsync | None = None
    mutation_started = False
    try:
        async with asyncio.timeout(_INSTALL_TIMEOUT_SECONDS):
            device = await _async_connect(target, signer)
            preflight = await _async_preflight_on_device(device, target, descriptor)
            _require_expected_root_mode(preflight.root_mode, expected_root_mode)
            await _async_verify_remote_artifact(device, remote_path, descriptor)
            await before_install()
            nonce = token_hex(16)
            mutation_started = True
            body = await _async_shell(
                device,
                _install_command(nonce, remote_path, target.android_sdk),
                read_timeout=_INSTALL_TIMEOUT_SECONDS,
                transport_timeout=_INSTALL_TIMEOUT_SECONDS,
            )
            return _parse_install_outcome(body, nonce)
    except InstallAdbError:
        raise
    except (
        TimeoutError,
        _MalformedAdbResponse,
        _UnsafeAdbPacket,
        *_ADB_EXCEPTIONS,
    ):
        code = (
            InstallAdbErrorCode.INSTALL_AMBIGUOUS
            if mutation_started
            else InstallAdbErrorCode.TARGET_UNREACHABLE
        )
        raise InstallAdbError(code) from None
    finally:
        await _async_close(device)


async def async_open_files_install(
    target: AdbInstallTarget,
    signer: PythonRSASigner,
    descriptor: InstallDescriptor,
    job_id: str,
    *,
    expected_root_mode: AdbRootMode,
) -> bool:
    """Open the panel's Files app beside a copy of the staged APK.

    False when the panel could not get that far, so its owner has nothing to
    tap. Nothing is installed here: only the owner's tap on the panel does it.
    """
    _validate_request(target, descriptor)
    _validate_expected_root_mode(expected_root_mode)
    remote_path = _remote_path(job_id)
    device: AdbDeviceAsync | None = None
    try:
        async with asyncio.timeout(_INSTALL_TIMEOUT_SECONDS):
            device = await _async_connect(target, signer)
            await _async_require_identity_root(device, target, expected_root_mode)
            nonce = token_hex(16)
            opened, lines = _parse_files_install(
                await _async_shell(
                    device,
                    _files_install_command(nonce, remote_path, descriptor.apk_sha256),
                    read_timeout=_INSTALL_TIMEOUT_SECONDS,
                    transport_timeout=_INSTALL_TIMEOUT_SECONDS,
                ),
                nonce,
            )
    except (
        TimeoutError,
        _MalformedAdbResponse,
        _UnsafeAdbPacket,
        *_ADB_EXCEPTIONS,
    ) as err:
        raise InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE) from err
    finally:
        await _async_close(device)
    if not opened:
        _LOGGER.warning(
            "The panel's Files app could not take over the install: %s",
            " / ".join(lines)[:500],
        )
    return opened


async def async_update_installed_apk(
    target: AdbInstallTarget,
    signer: PythonRSASigner,
    descriptor: InstallDescriptor,
    local_apk: Path,
    *,
    before_install: Callable[[], Awaitable[Callable[[], Awaitable[None]] | None]],
    before_stage: Callable[[], None] | None = None,
) -> InstallOutcome:
    """Replace one already installed app using a fresh, pinned ADB target.

    This is deliberately separate from clean installation. A verified APK is
    pushed to the one update slot, then both panel identity and exclusive
    ownership of the target package are re-proved before package mutation.
    Android's package manager enforces signer and version checks for ``-r``;
    this integration never supplies its downgrade override. The admission
    can return a callback to retire its receipt after a proved refusal.
    """
    _validate_request(target, descriptor)
    if not isinstance(local_apk, Path):
        raise InstallAdbError(InstallAdbErrorCode.INVALID_REQUEST)
    file_descriptor = await _async_open_verified_apk(local_apk, descriptor)
    slot = _UPDATE_SLOTS[target.address.host]
    slot_owned = False
    remote_path = _remote_path(_UPDATE_SLOT_ID)
    device: AdbDeviceAsync | None = None
    stage_started = False
    install_started = False
    outcome: InstallOutcome | None = None
    on_refusal: Callable[[], Awaitable[None]] | None = None
    admitted_root_mode: AdbRootMode | None = None
    try:
        try:
            async with asyncio.timeout(_SLOT_WAIT_TIMEOUT_SECONDS):
                slot_owned = await slot.acquire()
        except TimeoutError:
            raise InstallAdbError(InstallAdbErrorCode.STAGING_PATH_OCCUPIED) from None
        async with asyncio.timeout(
            _UPDATE_TIMEOUT_SECONDS
            - _STAGE_TIMEOUT_SECONDS
            + _stage_timeout(descriptor.apk_size)
        ):
            device = await _async_connect(target, signer)
            admitted = await _async_preflight_on_device(
                device, target, descriptor, admit_installed_target=True
            )
            admitted_root_mode = admitted.root_mode
            nonce = token_hex(16)
            _parse_package_present(
                await _async_shell(
                    device,
                    _package_command(nonce, descriptor.package_id),
                    read_timeout=_READ_TIMEOUT_SECONDS,
                ),
                nonce,
            )
            try:
                await _async_empty_slot(device, remote_path)
            except _MalformedAdbResponse:
                raise InstallAdbError(
                    InstallAdbErrorCode.STAGING_PATH_OCCUPIED
                ) from None
            _validate_filesync_maxdata(device)
            if before_stage is not None:
                before_stage()
            stage_started = True
            await _async_push_apk(
                device,
                file_descriptor,
                remote_path,
                descriptor,
                InstallAdbErrorCode.STAGE_AMBIGUOUS,
            )
            await _async_verify_remote_artifact(device, remote_path, descriptor)
            # The package and identity can change while the file crosses ADB.
            admitted = await _async_preflight_on_device(
                device, target, descriptor, admit_installed_target=True
            )
            assert admitted_root_mode is not None
            _require_expected_root_mode(admitted.root_mode, admitted_root_mode)
            nonce = token_hex(16)
            _parse_package_present(
                await _async_shell(
                    device,
                    _package_command(nonce, descriptor.package_id),
                    read_timeout=_READ_TIMEOUT_SECONDS,
                ),
                nonce,
            )
            await _async_verify_remote_artifact(device, remote_path, descriptor)
            on_refusal = await before_install()
            nonce = token_hex(16)
            install_started = True
            outcome = _parse_install_outcome(
                await _async_shell(
                    device,
                    _update_install_command(nonce, remote_path),
                    read_timeout=_INSTALL_TIMEOUT_SECONDS,
                    transport_timeout=_INSTALL_TIMEOUT_SECONDS,
                ),
                nonce,
            )
            if outcome is InstallOutcome.SHELL_NOT_ALLOWED:
                # Nothing was installed. The app's own update route is the one
                # that works on such a panel, so an update hands nothing over.
                outcome = InstallOutcome.REFUSED
            await _async_empty_slot(device, remote_path)
            return outcome
    except InstallAdbError:
        raise
    except (
        TimeoutError,
        _MalformedAdbResponse,
        _UnsafeAdbPacket,
        *_ADB_EXCEPTIONS,
    ) as err:
        _LOGGER.warning("ADB operation failed: %s", type(err).__name__, exc_info=True)
        code = (
            InstallAdbErrorCode.CLEANUP_AMBIGUOUS
            if outcome is not None
            else InstallAdbErrorCode.INSTALL_AMBIGUOUS
            if install_started
            else InstallAdbErrorCode.STAGE_AMBIGUOUS
            if stage_started
            else InstallAdbErrorCode.TARGET_UNREACHABLE
        )
        raise InstallAdbError(code) from err
    finally:
        try:
            # Once pm install starts, an unknown outcome may still be reading
            # the slot; the next connection to this panel clears it.
            if stage_started and not install_started and device is not None:
                assert admitted_root_mode is not None
                await _async_clear_interrupted_stage(
                    target, signer, admitted_root_mode, remote_path, device=device
                )
            await _async_close(device)
        finally:
            if slot_owned:
                slot.release()
            os.close(file_descriptor)
            # A staging cleanup failure does not undo a proved refusal.
            if outcome is InstallOutcome.REFUSED and on_refusal is not None:
                await on_refusal()


async def _async_repair_app_permissions(
    device: AdbDeviceAsync,
    target: AdbInstallTarget,
    package_id: str,
    launch_component: str,
    *,
    deferred_setup: bool = False,
    press_home: bool = True,
    report_denials: DenialReporter | None = None,
    before_write: Callable[[], None] | None = None,
    keep_shelly_overlay: bool = False,
    on_shelly_overlay: Callable[[str], None] | None = None,
    on_home_launcher: Callable[[str | None], None] | None = None,
) -> str | None:
    """Repair grants, retaining the caller's authority for HOME acquisition.

    Grants nobody decided are made; the ones the owner turned off are kept and
    passed to ``report_denials``. Returns what the HOME claim did
    (``home_chooser.CHOOSER_OUTCOMES``).
    """
    if target.local_commands is not None:
        return await _async_repair_typed(
            device,
            target,
            package_id,
            launch_component,
            deferred_setup,
            report_denials,
            before_write,
            keep_shelly_overlay=keep_shelly_overlay,
            on_shelly_overlay=on_shelly_overlay,
        )
    nonce = token_hex(16)
    _parse_package_present(
        await _async_shell(
            device,
            _package_command(nonce, package_id),
            read_timeout=_READ_TIMEOUT_SECONDS,
        ),
        nonce,
    )
    notifications = "unsupported"
    if target.android_sdk >= _NOTIFICATIONS_RUNTIME_SDK:
        if before_write is not None:
            before_write()
        # Never a reason not to start: a refusal is reported, and the app
        # still runs without notification visibility.
        nonce = token_hex(16)
        notifications = _parse_notification_grant(
            await _async_shell(
                device,
                _notification_grant_command(nonce, package_id),
                read_timeout=_READ_TIMEOUT_SECONDS,
            ),
            nonce,
        )
        if notifications == "unknown":
            _warn_notifications(package_id)
    # The same rule as notifications: a refusal is reported, never fatal.
    if before_write is not None:
        before_write()
    nonce = token_hex(16)
    grant = _parse_permission_grant(
        await _async_shell(
            device,
            _permission_grant_command(
                nonce,
                package_id,
                launch_component,
                deferred_setup=deferred_setup,
                press_home=press_home,
            ),
            # Pressing a HOME chooser's Always waits on the panel's UI dump.
            read_timeout=_INSTALL_READ_TIMEOUT_SECONDS,
        ),
        nonce,
        launch_component,
    )
    if on_home_launcher is not None:
        on_home_launcher(grant.home_launcher)
    return await _async_finish_grant(
        device,
        target,
        package_id,
        grant,
        deferred_setup,
        notifications=notifications,
        report_denials=report_denials,
        before_write=before_write,
        keep_shelly_overlay=keep_shelly_overlay,
        on_shelly_overlay=on_shelly_overlay,
    )


def _warn_notifications(package_id: str) -> None:
    _LOGGER.warning(
        "The panel did not grant %s the notification permission. "
        "The app runs without it; allow it on the panel in Android "
        "Settings, under the app's Notifications",
        package_id,
    )


async def _async_repair_typed(
    device: AdbDeviceAsync,
    target: AdbInstallTarget,
    package_id: str,
    launch_component: str,
    deferred_setup: bool,
    report_denials: DenialReporter | None,
    before_write: Callable[[], None] | None,
    *,
    keep_shelly_overlay: bool = False,
    on_shelly_overlay: Callable[[str], None] | None = None,
) -> str | None:
    """REPAIR then HOME, read back as the one grant the shell program prints."""
    launch = typed.launch_index(package_id, launch_component)
    # The helper re-checks whether the build asks for secure settings.
    if before_write is not None:
        before_write()
    repair = await _async_typed(target, typed.VERB_REPAIR, launch, "1")
    notifications = "unsupported"
    if target.android_sdk >= _NOTIFICATIONS_RUNTIME_SDK:
        notifications = typed.notifications_state(repair)
        if notifications == "unknown":
            _warn_notifications(package_id)
    if before_write is not None:
        before_write()
    try:
        home = await _async_typed(
            target, typed.VERB_HOME, launch, "deferred" if deferred_setup else "repair"
        )
    except typed.LocalCommandRefused as err:
        if err.refusal != "busy":
            raise
        # Another process holds the /system HOME lock: the shell claim's
        # flock failed then too, left the chooser deferred and went on.
        home = {"policy": "none", "chooser": "deferred", "home": "unknown"}
    grant = typed.permission_grant_from_fields(repair, home, launch_component)
    return await _async_finish_grant(
        device,
        target,
        package_id,
        grant,
        deferred_setup,
        notifications=notifications,
        report_denials=report_denials,
        before_write=before_write,
        keep_shelly_overlay=keep_shelly_overlay,
        on_shelly_overlay=on_shelly_overlay,
    )


async def _async_finish_grant(
    device: AdbDeviceAsync,
    target: AdbInstallTarget,
    package_id: str,
    grant: _PermissionGrant,
    deferred_setup: bool,
    *,
    notifications: str,
    report_denials: DenialReporter | None,
    before_write: Callable[[], None] | None,
    keep_shelly_overlay: bool = False,
    on_shelly_overlay: Callable[[str], None] | None = None,
) -> str | None:
    """Report a grant readback and finish vendor setup, on either route.

    ``notifications`` is ``granted``, ``denied``, ``unknown`` or, below
    Android 13, ``unsupported``.
    """
    if not grant.home and grant.chooser not in ("deferred", "retained"):
        _LOGGER.warning(
            "The panel did not make %s its home screen (%s). It still runs; "
            "choose it on the panel when Android asks which app to use for Home",
            package_id,
            grant.chooser or "unread",
        )
    if (
        grant.vendor_setup
        and not (keep_shelly_overlay and grant.vendor_shelly)
        and (
            (
                not deferred_setup
                and (
                    grant.chooser != "deferred"
                    or (
                        grant.vendor_shelly
                        and grant.home_launcher in (None, SHELLY_LAUNCHER)
                    )
                )
            )
            or (
                deferred_setup
                and grant.chooser != "deferred"
                and (
                    grant.home
                    or (
                        grant.shelly_home_candidate
                        and await _async_shelly_keeps_home_screen(device, target)
                    )
                )
            )
        )
    ):
        if before_write is not None:
            before_write()
        observed = await _async_vendor_setup(device, target)
        if on_shelly_overlay is not None and isinstance(observed, ShellySetup):
            on_shelly_overlay(observed.launcher_overlay)
    if not grant.granted:
        _LOGGER.warning(
            "The panel did not grant %s every permission it needs "
            "(missing: %s; panel %s). Until it does, %s; allow them on the "
            "panel in Android Settings, under the app",
            package_id,
            ", ".join(grant.missing),
            target.address.stored_value,
            "; ".join(
                _GRANT_CONSEQUENCES.get(name, f"what needs {name} stays unavailable")
                for name in grant.missing
            ),
        )
    denied = (*grant.denied, *(("notifications",) if notifications == "denied" else ()))
    if denied:
        _LOGGER.info(
            "Kept the owner's choice on panel %s: %s turned off for %s",
            target.address.stored_value,
            ", ".join(denied),
            package_id,
        )
    if report_denials is not None:
        report_denials(
            OwnerDenials(
                features=denied,
                complete=grant.denials_read and notifications != "unknown",
            )
        )
    return grant.chooser


async def _async_shelly_keeps_home_screen(
    device: AdbDeviceAsync, target: AdbInstallTarget | None = None
) -> bool:
    """Whether ADB reads a Shelly Wall Display whose firmware keeps HOME."""
    if target is not None and target.local_commands is not None:
        return False
    nonce = token_hex(16)
    lines, status = _parse_single_section(
        await _async_shell(
            device,
            shelly_home_lockdown_command(nonce),
            read_timeout=_READ_TIMEOUT_SECONDS,
        ),
        prefix="SHELLY_LOCKDOWN",
        nonce=nonce,
    )
    if status != 0:
        raise _MalformedAdbResponse
    try:
        return parse_shelly_home_lockdown(lines)
    except VendorResponseError:
        return False


async def _async_vendor_setup(
    device: AdbDeviceAsync, target: AdbInstallTarget | None = None
) -> VendorSetup | ShellySetup | None:
    """Apply a vendor's setup; a refusal is reported, never fatal.

    The typed route reports convergence only, so it returns None.
    """
    if target is not None and target.local_commands is not None:
        warning = typed.vendor_setup_warning(
            await _async_typed(target, typed.VERB_VENDOR, "setup")
        )
        if warning is not None:
            _LOGGER.warning(warning)
        return None
    nonce = token_hex(16)
    body = await _async_shell(
        device, vendor_setup_command(nonce), read_timeout=_READ_TIMEOUT_SECONDS
    )
    try:
        lines, status = _parse_single_section(body, prefix="VENDOR", nonce=nonce)
        if status != 0:
            raise _MalformedAdbResponse
        observed = parse_vendor_setup(lines)
    except _MalformedAdbResponse, VendorResponseError:
        observed = None
        converged = False
    else:
        converged = observed is None or observed.converged
    if not converged:
        _LOGGER.warning(UNREAD_SETUP_WARNING if observed is None else observed.warning)
    return observed


async def _async_target_section(
    target: AdbInstallTarget,
    signer: PythonRSASigner | None,
    command: Callable[[str], str],
    prefix: str,
) -> list[str]:
    """Run one framed program on the identified panel and return its lines."""
    _validate_target(target)
    device: AdbDeviceAsync | None = None
    try:
        async with asyncio.timeout(
            None if target.local_shell is not None else _LAUNCH_TIMEOUT_SECONDS
        ):
            device = await _async_connect(target, signer, authorize=False)
            await _async_identity_root(device, target)
            nonce = token_hex(16)
            lines, status = _parse_single_section(
                await _async_shell(
                    device, command(nonce), read_timeout=_READ_TIMEOUT_SECONDS
                ),
                prefix=prefix,
                nonce=nonce,
            )
            if status != 0:
                raise _MalformedAdbResponse
            return lines
    except InstallAdbError:
        raise
    except (
        TimeoutError,
        _MalformedAdbResponse,
        _UnsafeAdbPacket,
        *_ADB_EXCEPTIONS,
    ):
        raise InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE) from None
    finally:
        await _async_close(device)


async def async_apply_display_sizing(
    target: AdbInstallTarget, signer: PythonRSASigner | None, sizing: DisplaySizing
) -> DisplayResult:
    """Apply the profile's recommended display and text size at setup."""
    lines = await _async_target_section(
        target,
        signer,
        lambda nonce: display_sizing_command(nonce, sizing),
        "DISPLAY",
    )
    try:
        return parse_display_sizing(lines, sizing)
    except DisplayResponseError:
        raise InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE) from None


async def async_restore_display_sizing(
    target: AdbInstallTarget, signer: PythonRSASigner | None
) -> str:
    """Put back the display and text size setup changed, before the app goes.

    Returns ``restored``, ``unrestored`` or ``none`` (nothing was changed).
    """
    if target.local_commands is not None:
        return typed.restore_from_fields(
            await _async_typed_section(target, typed.VERB_RESTORE, "display")
        )
    lines = await _async_target_section(
        target, signer, display_restore_command, "DISPLAY_RESTORE"
    )
    try:
        return parse_display_restore(lines)
    except DisplayResponseError:
        raise InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE) from None


async def async_settle_vendor_display(
    target: AdbInstallTarget,
    signer: PythonRSASigner,
    descriptor: InstallDescriptor,
    *,
    expected_root_mode: AdbRootMode,
) -> str:
    """Finish a pending vendor display restart before the final app launch."""
    _validate_request(target, descriptor)
    _validate_expected_root_mode(expected_root_mode)
    device: AdbDeviceAsync | None = None
    mutation_started = False
    try:
        async with asyncio.timeout(_LAUNCH_TIMEOUT_SECONDS):
            device = await _async_connect(target, signer, authorize=False)
            await _async_require_identity_root(device, target, expected_root_mode)
            if (
                await _async_installed_artifact_size_on_device(device, descriptor)
                != descriptor.apk_size
            ):
                raise InstallAdbError(InstallAdbErrorCode.TARGET_CHANGED)
            nonce = token_hex(16)
            mutation_started = True
            lines, status = _parse_single_section(
                await _async_shell(
                    device,
                    vendor_display_settlement_command(
                        nonce, descriptor.package_id, descriptor.launch_component
                    ),
                    read_timeout=_INSTALL_READ_TIMEOUT_SECONDS,
                    transport_timeout=_INSTALL_READ_TIMEOUT_SECONDS,
                ),
                prefix="VENDOR_DISPLAY_SETTLEMENT",
                nonce=nonce,
            )
            if status != 0:
                raise VendorResponseError
            return parse_vendor_display_settlement(lines)
    except InstallAdbError:
        raise
    except DisplaySettlementRefused as err:
        raise DisplaySettlementError(err.step) from None
    except (
        TimeoutError,
        _MalformedAdbResponse,
        _UnsafeAdbPacket,
        VendorResponseError,
        *_ADB_EXCEPTIONS,
    ) as err:
        if not mutation_started:
            raise InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE) from None
        if isinstance(err, (TimeoutError, AdbTimeoutError, TcpTimeoutException)):
            raise DisplaySettlementError("timeout") from None
        if isinstance(err, (VendorResponseError, _MalformedAdbResponse)):
            raise DisplaySettlementError("unreadable") from None
        raise DisplaySettlementError("transport") from None
    finally:
        await _async_close(device)


async def async_restore_vendor_setup(
    target: AdbInstallTarget, signer: PythonRSASigner | None
) -> str:
    """Put back the vendor values an install changed, before the app goes.

    Returns ``restored``, ``unrestored`` or ``none`` (nothing was changed).
    """
    if target.local_commands is not None:
        return typed.restore_from_fields(
            await _async_typed_section(target, typed.VERB_RESTORE, "vendor")
        )
    lines = await _async_target_section(
        target, signer, vendor_restore_command, "VENDOR_RESTORE"
    )
    try:
        return parse_vendor_restore(lines)
    except VendorResponseError:
        raise InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE) from None


async def async_repair_installed_app_permissions(
    target: AdbInstallTarget,
    signer: PythonRSASigner,
    descriptor: InstallDescriptor,
    *,
    expected_root_mode: AdbRootMode,
    report_denials: DenialReporter | None = None,
    keep_shelly_overlay: bool = False,
    on_shelly_overlay: Callable[[str], None] | None = None,
) -> None:
    """Repair an installed app's grants without relaunching or replacing it."""
    _validate_request(target, descriptor)
    _validate_expected_root_mode(expected_root_mode)
    device: AdbDeviceAsync | None = None
    try:
        async with asyncio.timeout(_LAUNCH_TIMEOUT_SECONDS):
            device = await _async_connect(target, signer)
            await _async_require_identity_root(device, target, expected_root_mode)
            await _async_repair_app_permissions(
                device,
                target,
                descriptor.package_id,
                descriptor.launch_component,
                report_denials=report_denials,
                keep_shelly_overlay=keep_shelly_overlay,
                on_shelly_overlay=on_shelly_overlay,
            )
    except InstallAdbError:
        raise
    except (
        TimeoutError,
        _MalformedAdbResponse,
        _UnsafeAdbPacket,
        *_ADB_EXCEPTIONS,
    ):
        raise InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE) from None
    finally:
        await _async_close(device)


async def async_compile_installed_app(
    target: AdbInstallTarget,
    signer: PythonRSASigner,
    descriptor: InstallDescriptor,
    *,
    expected_root_mode: AdbRootMode,
    may_start: Callable[[], bool] | None = None,
) -> bool:
    """Compile the installed app once over an authorized rootless ADB route.

    Runs only when the live ADB posture is ``ROOTLESS`` and no local helper
    route is attached; rooted and helper-backed panels compile themselves.
    """
    _validate_request(target, descriptor)
    _validate_expected_root_mode(expected_root_mode)
    if expected_root_mode is not AdbRootMode.ROOTLESS or target.local_shell is not None:
        return False
    device: AdbDeviceAsync | None = None
    try:
        async with asyncio.timeout(_COMPILE_TIMEOUT_SECONDS + _READ_TIMEOUT_SECONDS):
            device = await _async_connect(target, signer, authorize=False)
            await _async_require_identity_root(device, target, AdbRootMode.ROOTLESS)
            if may_start is not None and not may_start():
                return False
            nonce = token_hex(16)
            body = await _async_shell(
                device,
                _compile_app_command(nonce, descriptor.package_id),
                read_timeout=_COMPILE_TIMEOUT_SECONDS,
            )
            return _parse_compile_app(body, nonce)
    except InstallAdbError:
        raise
    except (
        TimeoutError,
        _MalformedAdbResponse,
        _UnsafeAdbPacket,
        *_ADB_EXCEPTIONS,
    ):
        raise InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE) from None
    finally:
        await _async_close(device)


async def async_launch_installed_app(
    target: AdbInstallTarget,
    signer: PythonRSASigner,
    descriptor: InstallDescriptor,
    *,
    expected_root_mode: AdbRootMode,
    previous_home_job_id: str | None = None,
    report_denials: DenialReporter | None = None,
    keep_shelly_overlay: bool = False,
    on_shelly_overlay: Callable[[str], None] | None = None,
) -> LaunchOutcome:
    """Launch the descriptor's one fixed package component exactly once."""
    launch = await async_start_installed_app(
        target,
        signer,
        descriptor,
        expected_root_mode=expected_root_mode,
        previous_home_job_id=previous_home_job_id,
        report_denials=report_denials,
        keep_shelly_overlay=keep_shelly_overlay,
        on_shelly_overlay=on_shelly_overlay,
    )
    return launch.outcome


async def _async_keep_boot_port(device: AdbDeviceAsync) -> None:
    """Keep network ADB after a reboot even if the app never runs to arm it."""
    nonce = token_hex(16)
    try:
        kept = _parse_boot_port(
            await _async_shell(
                device, _boot_port_command(nonce), read_timeout=_READ_TIMEOUT_SECONDS
            ),
            nonce,
        )
    except _MalformedAdbResponse:
        kept = None
    if kept is None:
        _LOGGER.warning(
            "Could not keep network ADB enabled after a reboot on this panel; "
            "the app's helper sets it when it first runs"
        )
    elif kept == "written":
        _LOGGER.info("Kept network ADB enabled after a reboot on this panel")


async def async_start_installed_app(
    target: AdbInstallTarget,
    signer: PythonRSASigner,
    descriptor: InstallDescriptor,
    *,
    expected_root_mode: AdbRootMode,
    previous_home_job_id: str | None = None,
    report_denials: DenialReporter | None = None,
    keep_shelly_overlay: bool = False,
    on_shelly_overlay: Callable[[str], None] | None = None,
) -> AppLaunch:
    """Launch once, reporting what the HOME claim before the start did."""
    _validate_request(target, descriptor)
    _validate_expected_root_mode(expected_root_mode)
    device: AdbDeviceAsync | None = None
    mutation_started = False
    try:
        async with asyncio.timeout(_LAUNCH_TIMEOUT_SECONDS):
            device = await _async_connect(target, signer)
            await _async_require_identity_root(device, target, expected_root_mode)
            if previous_home_job_id is not None:
                remote_apk = _remote_path(previous_home_job_id)
                nonce = token_hex(16)
                transferred = await _async_shell(
                    device,
                    f"{transfer_previous_home(remote_apk)}; "
                    f"echo HAPANELD_PREVIOUS_HOME:{nonce}:$?",
                    read_timeout=_INSTALL_READ_TIMEOUT_SECONDS,
                )
                if (
                    transferred.replace(b"\r\n", b"\n")
                    != f"HAPANELD_PREVIOUS_HOME:{nonce}:0\n".encode()
                ):
                    raise InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE)
            home_launchers: list[str | None] = []
            home_chooser = await _async_repair_app_permissions(
                device,
                target,
                descriptor.package_id,
                descriptor.launch_component,
                report_denials=report_denials,
                keep_shelly_overlay=keep_shelly_overlay,
                on_shelly_overlay=on_shelly_overlay,
                on_home_launcher=home_launchers.append,
            )
            # The app's own session runs its helper, which keeps this itself.
            if (
                expected_root_mode is AdbRootMode.ROOT_ADBD
                and target.local_shell is None
            ):
                await _async_keep_boot_port(device)
            nonce = token_hex(16)
            mutation_started = True
            outcome = _parse_launch_outcome(
                await _async_shell(
                    device,
                    _launch_command(
                        nonce, descriptor.package_id, descriptor.launch_component
                    ),
                    read_timeout=_INSTALL_READ_TIMEOUT_SECONDS,
                    transport_timeout=_INSTALL_READ_TIMEOUT_SECONDS,
                ),
                nonce,
            )
            return AppLaunch(
                outcome,
                home_chooser,
                home_launchers[0] if home_launchers else None,
            )
    except InstallAdbError:
        raise
    except (
        TimeoutError,
        _MalformedAdbResponse,
        _UnsafeAdbPacket,
        *_ADB_EXCEPTIONS,
    ):
        code = (
            InstallAdbErrorCode.LAUNCH_AMBIGUOUS
            if mutation_started
            else InstallAdbErrorCode.TARGET_UNREACHABLE
        )
        raise InstallAdbError(code) from None
    finally:
        await _async_close(device)


async def async_cleanup_staged_apk(
    target: AdbInstallTarget,
    signer: PythonRSASigner,
    staged: StagedApk,
    reason: DefiniteCleanupReason,
    *,
    expected_root_mode: AdbRootMode,
) -> None:
    """Delete one verified job-owned stage after a definite disposition."""
    if not isinstance(target, AdbInstallTarget) or not isinstance(
        reason, DefiniteCleanupReason
    ):
        raise InstallAdbError(InstallAdbErrorCode.INVALID_REQUEST)
    _validate_target(target)
    _validate_expected_root_mode(expected_root_mode)
    remote_path = _validate_staged_apk(staged)
    device: AdbDeviceAsync | None = None
    mutation_started = False
    try:
        async with asyncio.timeout(_CLEANUP_TIMEOUT_SECONDS):
            device = await _async_connect(target, signer)
            await _async_require_identity_root(device, target, expected_root_mode)
            nonce = token_hex(16)
            mutation_started = True
            _parse_cleanup(
                await _async_shell(
                    device,
                    _cleanup_command(
                        nonce,
                        remote_path,
                        preserve_previous_home=reason
                        is DefiniteCleanupReason.INSTALL_SUCCEEDED,
                    ),
                    read_timeout=_READ_TIMEOUT_SECONDS,
                ),
                nonce,
            )
    except InstallAdbError:
        raise
    except (
        TimeoutError,
        _MalformedAdbResponse,
        _UnsafeAdbPacket,
        *_ADB_EXCEPTIONS,
    ):
        code = (
            InstallAdbErrorCode.CLEANUP_AMBIGUOUS
            if mutation_started
            else InstallAdbErrorCode.TARGET_UNREACHABLE
        )
        raise InstallAdbError(code) from None
    finally:
        await _async_close(device)


class MoveStep(StrEnum):
    """One package-manager step of removing the app from a panel (``removal``)."""

    OBSERVE = "OBSERVE"
    REMOVE_APP = "REMOVE_APP"
    VENDOR_HOME = "VENDOR_HOME"
    HAND_BACK_HOME = "HAND_BACK_HOME"


@dataclass(frozen=True, slots=True)
class MoveObservation:
    """What the panel reports after a step, read in the same shell."""

    legacy_installed: bool
    successor_installed: bool
    #: The package HOME resolves to now, or None when nothing single answers.
    home: str | None
    #: The vendor's own firmware number (the Shelly app's version on a Shelly,
    #: whose ``ro.build.display.id`` does not change; else that), or None
    #: when the panel reports none a help page could match.
    firmware: str | None = None
    shelly_installed: bool = False


#: The old app's APK that Panel Assistant 0.9.0's move kept on a panel while
#: it moved; removal deletes any copy left behind.
_LEGACY_COPY = "/data/local/tmp/panel-assistant-old-app.apk"


def _uninstall(package: str) -> str:
    """Uninstall the app, asking it first to give up a device admin that blocks it.

    Android refuses to uninstall an active device admin, and the shell cannot
    remove one, so only the app can, and only once asked. The admin goes once
    Android has told the app it is disabled, so the uninstall is retried for up
    to ten seconds. An app that cannot give it up stays installed, which the
    observation reports.
    """
    uninstall = f"pm uninstall {package}"
    blocked = "*DELETE_FAILED_DEVICE_POLICY_MANAGER*"
    return (
        f'case "$({uninstall})" in {blocked}) '
        "am broadcast --include-stopped-packages "
        f"-n {package}/{RELEASE_DEVICE_ADMIN_RECEIVER}; "
        "for n in 1 2 3 4 5 6 7 8 9 10; do "
        f'case "$({uninstall})" in {blocked}) sleep 1 ;; *) break ;; esac; '
        "done ;; esac"
    )


_MOVE_ACTIONS: dict[MoveStep, tuple[str, ...]] = {
    MoveStep.OBSERVE: (),
    # Removes the app under both ids, only while HOME resolves to one launcher
    # that is neither of them: never the system chooser, an empty answer, or
    # Settings' FallbackHome, each of which would leave the panel without a
    # home screen. Read in the same shell as the uninstall, so a HOME that
    # changed since the last observation counts. A stray old app goes first,
    # and the new app only once nothing of the old one is listed: the new app
    # is what a retry reaches the panel through.
    MoveStep.REMOVE_APP: (
        f'case "$({_HOME_QUERY})" in {LEGACY_PACKAGE_ID}/*|{PACKAGE_ID}/*'
        "|android/*|com.android.settings/*) ;; ?*/?*) "
        f"am force-stop {LEGACY_PACKAGE_ID}; {_uninstall(LEGACY_PACKAGE_ID)}; "
        f"rm -f {_LEGACY_COPY}; "
        f'packages="$(pm list packages -u {LEGACY_PACKAGE_ID} 2>&1)"; '
        'if [ "$?" = 0 ]; then case "$packages" in "") '
        f"am force-stop {PACKAGE_ID}; {_uninstall(PACKAGE_ID)} ;; "
        "esac; fi ;; esac",
    ),
    # The vendor's launcher takes HOME from the panel's shell when the app
    # cannot hand it back (vendor_provisioning names the panels).
    MoveStep.VENDOR_HOME: (VENDOR_HOME_COMMAND,),
}


def _move_command(nonce: str, step: MoveStep, home_target: str | None = None) -> str:
    actions = _MOVE_ACTIONS.get(step, ())
    if step is MoveStep.HAND_BACK_HOME:
        # The app chose this enabled component after clearing HOME ownership.
        # Re-read the exact component: a different activity in the same package
        # does not prove that the selected home screen took the role.
        actions = (f"cmd package set-home-activity {home_target}",)
    quiet = ">/dev/null 2>&1"
    return "; ".join(
        (
            f"echo HAPANELD_MOVE_BEGIN:{nonce}",
            *(f"{action} {quiet}" for action in actions),
            # An empty `pm path` also means PM failed. Require a successful
            # enumeration and its exact filtered result before accepting absence.
            # Capture stderr too: some Android versions print service errors
            # while returning success.
            *(
                f'packages="$(pm list packages {package} 2>&1)"; '
                'if [ "$?" != 0 ]; then echo observation-failed; '
                f'else case "$packages" in "package:{package}") '
                f'echo installed:{package} ;; "") ;; '
                "*) echo observation-failed ;; esac; fi"
                for package in (
                    LEGACY_PACKAGE_ID,
                    PACKAGE_ID,
                    SHELLY_LAUNCHER,
                )
            ),
            (
                f'hp_home="$({_HOME_QUERY})"; '
                'case "${hp_home#*/}" in .*) '
                'hp_home="${hp_home%/*}/${hp_home%/*}${hp_home#*/}" ;; esac; '
                f'[ "$hp_home" = "{home_target}" ] || echo observation-failed; '
                'echo "home:$hp_home"'
                if step is MoveStep.HAND_BACK_HOME
                else f'echo "home:$({_HOME_QUERY})"'
            ),
            # The loop above ended on the Shelly app. Where it is installed, only
            # its version will do: Android's build ID never changes there.
            f'case "$packages" in "package:{SHELLY_LAUNCHER}") '
            f'hp_fw="$(dumpsys package {SHELLY_LAUNCHER} 2>/dev/null '
            "| sed -n 's/^ *versionName=//p' | head -n 1)\" ;; "
            '*) hp_fw="$(getprop ro.build.display.id 2>/dev/null)" ;; esac; '
            'echo "firmware:$hp_fw"',
            f"echo HAPANELD_MOVE_END:{nonce}:0",
        )
    )


def _parse_move(body: bytes, nonce: str) -> MoveObservation:
    lines, status_code = _parse_single_section(body, prefix="MOVE", nonce=nonce)
    homes = [line for line in lines if line.startswith("home:")]
    installed = {
        line.removeprefix("installed:")
        for line in lines
        if line.startswith("installed:")
    }
    firmwares = [
        line.removeprefix("firmware:") for line in lines if line.startswith("firmware:")
    ]
    if (
        status_code != 0
        or len(homes) != 1
        or not installed <= {LEGACY_PACKAGE_ID, PACKAGE_ID, SHELLY_LAUNCHER}
        or len(firmwares) > 1
        or len(homes) + len(installed) + len(firmwares) != len(lines)
    ):
        raise _MalformedAdbResponse
    home = homes[0].removeprefix("home:").strip()
    package, slash, _activity = home.partition("/")
    return MoveObservation(
        shelly_installed=SHELLY_LAUNCHER in installed,
        legacy_installed=LEGACY_PACKAGE_ID in installed,
        successor_installed=PACKAGE_ID in installed,
        # The system chooser and an empty answer are not a HOME.
        home=package if slash and package and package != "android" else None,
        firmware=firmware_number(firmwares[0]) if firmwares else None,
    )


def _fields_to_move(fields: dict[str, str], *, handback: bool) -> MoveObservation:
    """The typed observation, read by the shell observation's rules."""
    states = [fields.get(key) for key in ("legacy", "new", "shelly")]
    home = fields.get("home")
    firmware = fields.get("firmware")
    if (
        any(state not in ("installed", "absent") for state in states)
        or home is None
        or firmware is None
        or (handback and fields.get("handed") != "1")
    ):
        raise _MalformedAdbResponse
    package, slash, _activity = home.partition("/")
    component = _SERVICE_COMPONENT.fullmatch(home) is not None
    return MoveObservation(
        shelly_installed=states[2] == "installed",
        legacy_installed=states[0] == "installed",
        successor_installed=states[1] == "installed",
        # The system chooser and an empty answer are not a HOME.
        home=package if component and slash and package != "android" else None,
        # The helper answers ``unknown`` for a value it could not read.
        firmware=None if firmware == "unknown" else firmware_number(firmware),
    )


def firmware_number(value: str) -> str | None:
    """Keep a firmware number a help page could match, and nothing else."""
    value = value.strip()
    return value if _FIRMWARE_PATTERN.fullmatch(value) else None


async def async_move_step(
    target: AdbInstallTarget,
    signer: PythonRSASigner | None,
    step: MoveStep,
    *,
    home_target: str | None = None,
) -> MoveObservation:
    """Run one removal step on the pinned panel and observe its result."""
    _validate_target(target)
    if step is MoveStep.HAND_BACK_HOME:
        # Validate again at the shell boundary, including callers other than removal.
        selected = HandBackRefusedError.from_not_handed({"home_target": home_target})
        if selected.home_target is None:
            raise InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE)
        home_target = selected.home_target
    device: AdbDeviceAsync | None = None
    mutation_started = False
    try:
        async with asyncio.timeout(
            None if target.local_shell is not None else _INSTALL_TIMEOUT_SECONDS
        ):
            if target.local_commands is not None and step is not MoveStep.REMOVE_APP:
                # Removal itself always runs over network ADB (``removal``).
                mutation_started = step is not MoveStep.OBSERVE
                if step is MoveStep.OBSERVE:
                    fields = await _async_typed(target, typed.VERB_OBSERVE, "move")
                elif step is MoveStep.VENDOR_HOME:
                    fields = await _async_typed(target, typed.VERB_HANDBACK, "vendor")
                else:
                    fields = await _async_typed(
                        target,
                        typed.VERB_HANDBACK,
                        "component",
                        str(home_target),
                    )
                # Only a component hand-back is verified here; removal judges
                # a vendor HOME from ``.home``, as on the shell route.
                return _fields_to_move(fields, handback=step is MoveStep.HAND_BACK_HOME)
            device = await _async_connect(target, signer)
            # Every connection proves the device at the address is the one the
            # removal started on before any command can change it.
            nonce = token_hex(16)
            _parse_identity_root(
                await _async_shell(
                    device,
                    _identity_root_command(nonce),
                    read_timeout=_READ_TIMEOUT_SECONDS,
                ),
                nonce,
                target,
            )
            mutation_started = step is not MoveStep.OBSERVE
            nonce = token_hex(16)
            observed = _parse_move(
                await _async_shell(
                    device,
                    _move_command(nonce, step, home_target),
                    read_timeout=_INSTALL_READ_TIMEOUT_SECONDS,
                    transport_timeout=_INSTALL_TIMEOUT_SECONDS,
                ),
                nonce,
            )
        if not (observed.legacy_installed or observed.successor_installed):
            # Often the last connection this panel gets, whether it removed the
            # app or, after a lost answer, found it already gone.
            await _async_clear_update_slot(device, target)
        return observed
    except InstallAdbError:
        raise
    except (
        TimeoutError,
        _MalformedAdbResponse,
        _UnsafeAdbPacket,
        *_ADB_EXCEPTIONS,
    ):
        code = (
            InstallAdbErrorCode.INSTALL_AMBIGUOUS
            if mutation_started
            else InstallAdbErrorCode.TARGET_UNREACHABLE
        )
        raise InstallAdbError(code) from None
    finally:
        await _async_close(device)
