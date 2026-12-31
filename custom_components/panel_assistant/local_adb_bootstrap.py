"""Bootstrap the independent recovery owner over the original admitted ADB."""

from __future__ import annotations

import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath
from secrets import token_hex
from typing import Any

from adb_shell.adb_device_async import AdbDeviceAsync
from adb_shell.auth.sign_pythonrsa import PythonRSASigner

from . import adb_protocol as adb
from .app_identity import PACKAGE_ID
from .install_adb import _async_prove_su

ROOT_PARENT = "/data/local"
RECOVERY_DIRECTORY = f"{ROOT_PARENT}/panel-assistant-adb-recovery"
RECOVERY_EXECUTABLE = f"{RECOVERY_DIRECTORY}/helper"
# ``--adb-recovery`` decides within its own bounds: the recovery directory lock
# (2 s), the main socket connect (2 s) and its VERSION, BUILDID and STATUS
# reads (2 s). It is still running after them only once it has started serving.
SETTLE_SECONDS = 8
# The bootstrap shell's whole budget: preparation plus the settle wait.
BOOTSTRAP_SECONDS = 30
_SHA = re.compile(r"[0-9a-f]{64}")
_LEASE = re.compile(r"[0-9a-f]{32}")
_REFUSED = re.compile(r"refused ([1-9][0-9]{0,2})")


@dataclass(frozen=True, slots=True)
class PreparedAsset:
    path: str
    sha256: str
    build_id: str
    lease: str | None


def prepared_asset(result: dict[str, Any], *, leased: bool = False) -> PreparedAsset:
    """Admit only the exact bundled file staged in this app's private cache."""
    path, sha, build = (result.get(key) for key in ("path", "sha256", "build_id"))
    fields = {"path", "sha256", "build_id"}
    lease = result.get("lease")
    filename = f"helper-{sha}"
    if leased:
        fields.add("lease")
        filename = f"managed-{sha}"
        if not isinstance(lease, str) or _LEASE.fullmatch(lease) is None:
            raise adb.InstallAdbError(adb.InstallAdbErrorCode.INVALID_REQUEST)
    if (
        set(result) != fields
        or not isinstance(path, str)
        or not isinstance(sha, str)
        or not isinstance(build, str)
        or _SHA.fullmatch(sha) is None
        or _SHA.fullmatch(build) is None
        or path
        not in tuple(
            f"{prefix}/{PACKAGE_ID}/cache/adb-recovery/{filename}"
            for prefix in ("/data/user/0", "/data/data")
        )
    ):
        raise adb.InstallAdbError(adb.InstallAdbErrorCode.INVALID_REQUEST)
    return PreparedAsset(path, sha, build, lease)


def bootstrap_command(path: str, sha: str, nonce: str) -> str:
    """Publish and execute only a verified root-owned copy, never the app file.

    The signed app owns its source directory and already has administrator
    authority. Its source may change during copy: the digest is proved on the
    root-owned copy before execution. No unrelated app can replace that copy
    or either destination directory. The incumbent helper is never touched.
    """
    source = shlex.quote(path)
    private = shlex.quote(str(PurePosixPath(path).parent))
    cache = shlex.quote(str(PurePosixPath(path).parents[1]))
    package = shlex.quote(str(PurePosixPath(path).parents[2]))
    parent, directory, executable = map(
        shlex.quote, (ROOT_PARENT, RECOVERY_DIRECTORY, RECOVERY_EXECUTABLE)
    )
    stage = shlex.quote(f"{RECOVERY_DIRECTORY}/.stage-{nonce}")
    # Refusing an existing stage avoids clobbering an interrupted or competing
    # bootstrap. Only this invocation's newly created directory is cleaned.
    program = "; ".join(
        (
            '[ "$(id -u)" = 0 ] || exit 1',
            f"[ -d {parent} ] && [ ! -L {parent} ] || exit 1",
            f'case "$(stat -c %u:%a {parent})" in '
            "0:700|0:750|0:751|0:755) ;; *) exit 1 ;; esac",
            f"if [ ! -e {directory} ] && [ ! -L {directory} ]; then "
            f"mkdir -m 700 {directory} || exit 1; fi",
            f"[ -d {directory} ] && [ ! -L {directory} ] && "
            f'[ "$(stat -c %u:%a {directory})" = 0:700 ] || exit 1',
            f"[ -d {package} ] && [ ! -L {package} ] && "
            f"[ -d {cache} ] && [ ! -L {cache} ] && "
            f"[ -d {private} ] && [ ! -L {private} ] || exit 1",
            f'uid=$(stat -c %u {package}); [ "$uid" -ge 10000 ] || exit 1',
            f'[ "$(stat -c %u:%a {private})" = "$uid:700" ] || exit 1',
            f"[ -f {source} ] && [ ! -L {source} ] && "
            f'[ "$(stat -c %u:%a:%h {source})" = "$uid:600:1" ] || exit 1',
            f"size=$(stat -c %s {source}) || exit 1",
            '[ "$size" -ge 1 ] && [ "$size" -le 8388608 ] || exit 1',
            f"mkdir -m 700 {stage} || exit 1",
            f"trap 'rm -f {stage}/helper; rmdir {stage}' EXIT",
            f"cp {source} {stage}/helper && chmod 700 {stage}/helper || exit 1",
            f"[ -f {stage}/helper ] && [ ! -L {stage}/helper ] && "
            f'[ "$(stat -c %u:%a:%h {stage}/helper)" = 0:700:1 ] || exit 1',
            f'set -- $(sha256sum {stage}/helper); [ "$1" = {sha} ] || exit 1',
            f"if [ -e {executable} ] || [ -L {executable} ]; then "
            f"[ -f {executable} ] && [ ! -L {executable} ] && "
            f'[ "$(stat -c %u:%a:%h {executable})" = 0:700:1 ] || exit 1; fi',
            f"mv -f {stage}/helper {executable} || exit 1",
            f"nohup {executable} --adb-recovery >/dev/null 2>&1 </dev/null & hp_pid=$!",
            # launched: still running after its bounds; serving: exit 0, the
            # current main helper already serves recovery; refused: any other.
            "hp_wait=0",
            f'while [ "$hp_wait" -lt {SETTLE_SECONDS} ] && '
            'kill -0 "$hp_pid" 2>/dev/null; '
            "do sleep 1; hp_wait=$((hp_wait + 1)); done",
            'if kill -0 "$hp_pid" 2>/dev/null; then echo launched; '
            'else wait "$hp_pid"; hp_rc=$?; '
            'if [ "$hp_rc" = 0 ]; then echo serving; '
            'else echo "refused $hp_rc"; fi; fi',
        )
    )
    return (
        f"echo HAPANELD_BOOTSTRAP_BEGIN:{nonce}; sh -c {shlex.quote(program)}; "
        f"echo HAPANELD_BOOTSTRAP_END:{nonce}:$?"
    )


async def async_bootstrap(
    target: adb.AdbInstallTarget,
    signer: PythonRSASigner,
    path: str,
    sha: str,
    *,
    before_mutation: Callable[[], bool],
    keep_route: Callable[[AdbDeviceAsync], None] | None = None,
    device: AdbDeviceAsync | None = None,
) -> str | None:
    """Use the same physical target and a freshly proven root dialect.

    Returns ``launched`` (still running after its bounds), ``serving`` (it
    exited 0: the current main helper already serves recovery), or None on a
    rootless panel, where nothing runs.

    ``keep_route`` takes the open connection whatever the helper did, so its
    caller can finish on it instead of opening another: a rootless panel runs
    no helper, and one that started may still never answer ready.
    ``device`` is the probe's connection to ``target``, which this then owns.
    """
    mutation_started = False
    try:
        if device is None:
            device = await adb._async_connect(target, signer, authorize=False)
        nonce = token_hex(16)
        mode = adb._parse_identity_root(
            await adb._async_shell(
                device, adb._identity_root_command(nonce), read_timeout=10
            ),
            nonce,
            target,
        )
        if mode is adb.AdbRootMode.ROOTLESS:
            if keep_route is not None:
                keep_route(device)
                device = None
            return None
        prefix = None
        if mode is adb.AdbRootMode.ROOT_SU:
            try:
                prefix = await _async_prove_su(device, admitted=None)
            except adb.InstallAdbError as refusal:
                if adb.su_did_not_prove_root(refusal) and keep_route is not None:
                    # su gave this shell no root: as on a rootless panel, the
                    # caller finishes on this connection.
                    keep_route(device)
                    device = None
                raise
        if not before_mutation():
            raise adb.InstallAdbError(adb.InstallAdbErrorCode.TARGET_CHANGED)
        nonce = token_hex(16)
        command = bootstrap_command(path, sha, nonce)
        if prefix is not None:
            command = f"{prefix} {shlex.quote(command)}"
        mutation_started = True
        lines, status = adb._parse_single_section(
            # The script is silent while it copies and verifies the asset and then
            # for up to SETTLE_SECONDS, so no packet may be due before its own end.
            await adb._async_shell(
                device,
                command,
                read_timeout=BOOTSTRAP_SECONDS,
                transport_timeout=BOOTSTRAP_SECONDS,
            ),
            prefix="BOOTSTRAP",
            nonce=nonce,
        )
        refused = _REFUSED.fullmatch(lines[0]) if len(lines) == 1 else None
        answered = refused is not None or lines in (["launched"], ["serving"])
        if status == 0 and answered and keep_route is not None:
            keep_route(device)
            device = None
        if status == 0 and refused is not None:
            # The recovery helper exited at once: nothing was launched to wait
            # for, and network ADB itself worked, so this is not unreachable.
            err = adb.InstallAdbError(adb.InstallAdbErrorCode.TARGET_RESPONSE_INVALID)
            err.recovery_refused = True  # type: ignore[attr-defined]
            err.local_step = (  # type: ignore[attr-defined]
                "network bootstrap: the recovery helper exited at once "
                f"(status {refused[1]})"
            )
            raise err
        if status != 0 or lines not in (["launched"], ["serving"]):
            raise adb.InstallAdbError(adb.InstallAdbErrorCode.TARGET_RESPONSE_INVALID)
        return lines[0]
    except adb.InstallAdbError as err:
        err.via_network_adb = True
        raise
    except (
        TimeoutError,
        adb._MalformedAdbResponse,
        adb._UnsafeAdbPacket,
        *adb._ADB_EXCEPTIONS,
    ):
        raise adb.InstallAdbError(
            adb.InstallAdbErrorCode.INSTALL_AMBIGUOUS
            if mutation_started
            else adb.InstallAdbErrorCode.TARGET_UNREACHABLE,
            via_network_adb=True,
        ) from None
    finally:
        await adb._async_close(device)
