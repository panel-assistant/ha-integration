"""Existing panel shell programs carried by their authenticated live session."""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import math
import re
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace
from enum import StrEnum
from secrets import token_hex
from typing import Any

from adb_shell.adb_device_async import AdbDeviceAsync
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import adb_protocol as adb
from . import local_adb_bootstrap
from . import local_commands as typed
from .adb_credentials import AdbCredentialError, async_get_durable_adb_credential
from .client import HaPaneldClient, PanelAddress, handed_back_launcher
from .client_errors import (
    HandBackRefusedError,
    HaPaneldError,
    NoAnswerError,
    UpdateApprovalRequiredError,
)
from .const import DOMAIN
from .install_network import (
    InstallNetworkError,
    async_pin_entry_target,
    async_revalidate_install_target,
)
from .provisioning import InstallTargetState, async_probe_install_target
from .rest_api_fallback import current_fallback_credentials
from .transport_protocol import (
    CAPABILITY_LOCAL_ADB,
    CAPABILITY_LOCAL_ADB_COMMANDS,
    ERR_APPROVAL_PENDING,
    ERR_INVALID_VALUE,
    OUTCOME_APPLIED,
    OUTCOME_REFUSED,
)
from .transport_sessions import (
    CommandOutcome,
    PanelSession,
    async_get_sessions,
    async_manage_outcome,
    no_answer,
    session_manages,
)

LOCAL_ADB_APPROVAL_SECONDS = 600.0
_LOGGER = logging.getLogger(__name__)

LOCAL_ADB_RECOVERY_SECONDS = 300
LOCAL_ADB_RECOVERY_OVERHEAD_SECONDS = 15
LOCAL_ADB_RECOVERY_RETRY_SECONDS = 15


def approval_pending(err: BaseException) -> bool:
    """Whether a local request failed because the panel asked for approval."""
    cause = err.__cause__
    return (
        isinstance(cause, HomeAssistantError)
        and cause.translation_key == ERR_APPROVAL_PENDING
    )


def _failure(step: str = "", detail: str = "") -> adb.InstallAdbError:
    """The local route did not answer as it must.

    ``step`` and ``detail`` say where, for the setup Repair's report. Both are
    fixed vocabulary or a code checked by ``_code``: never peer text.
    """
    err = adb.InstallAdbError(adb.InstallAdbErrorCode.TARGET_UNREACHABLE)
    if step:
        err.local_step = f"{step}: {detail}" if detail else step  # type: ignore[attr-defined]
    return err


_CODE = re.compile(r"[a-z][a-z0-9_-]{0,39}")


def _code(value: object) -> str:
    """A wire code as the report may carry it; anything else is ``other``."""
    return value if isinstance(value, str) and _CODE.fullmatch(value) else "other"


def failure_note(err: BaseException) -> str:
    """Where the local route failed and why, in the report's fixed words.

    The step, the error's class and code, and the class of the error that
    caused it (an unanswered request, a malformed reply).
    """
    step = getattr(err, "local_step", None) or "unknown step"
    code = getattr(err, "code", None)
    kind = type(err).__name__
    if isinstance(err, typed.LocalCommandRefused):
        kind = f"{kind} {_code(err.refusal)}"
    elif isinstance(code, adb.InstallAdbErrorCode):
        kind = f"{kind} {code.value}"
        probe = getattr(err, "probe", None)
        if probe:
            kind = f"{kind} ({probe})"
    # A cause suppressed with ``from None`` is still the error that caused it.
    cause = err.__cause__ or err.__context__
    return f"{step}; {kind}" + (
        f"; caused by {type(cause).__name__}" if cause is not None else ""
    )


def _ready_note(result: dict[str, Any], build: str | None = None) -> str:
    """The panel's readiness answer: ready, and which helper build answered.

    Only for an answer ``_ready`` accepted, so every value is a bool or a hash.
    """
    observed = result.get("build_id", ...)
    return f"ready {str(result.get('ready')).lower()}, build " + (
        "not reported"
        if observed is ...
        else "none"
        if observed is None
        else "current"
        if build is not None and observed == build
        else "other"
        if build is not None
        else "reported"
    )


def session_for(hass: HomeAssistant, entry: ConfigEntry) -> PanelSession | None:
    """Select only this entry's current, authenticated local command carrier."""
    session = async_get_sessions(hass).get(entry.entry_id)
    if (
        hass.config_entries.async_get_entry(entry.entry_id) is not entry
        or session is None
        or session.did != entry.unique_id
        or not session_manages(session)
        or CAPABILITY_LOCAL_ADB not in session.capabilities
    ):
        return None
    return session


async def _request_outcome(
    hass: HomeAssistant,
    entry: ConfigEntry,
    session: PanelSession,
    op: str,
    args: dict[str, Any],
    wait_seconds: float,
    approval: bool = True,
) -> CommandOutcome:
    if session_for(hass, entry) is not session:
        raise _failure(op, "the session changed")
    try:
        return await async_manage_outcome(
            hass,
            session,
            op,
            wait_seconds,
            args=args,
            approval_seconds=LOCAL_ADB_APPROVAL_SECONDS
            if op in ("adb.shell", "adb.recover", "adb.cmd")
            else 0,
            wait_for_approval=approval,
        )
    except HomeAssistantError as err:
        raise _failure(op, f"no answer ({_code(err.translation_key)})") from err


def _applied_result(outcome: CommandOutcome, op: str) -> dict[str, Any]:
    if outcome.outcome != OUTCOME_APPLIED:
        raise _failure(op, f"{_code(outcome.outcome)} {_code(outcome.code)}")
    if not isinstance(outcome.result, dict):
        raise _failure(op, "malformed answer")
    return outcome.result


def _shape_refused(outcome: CommandOutcome) -> bool:
    return outcome.outcome == OUTCOME_REFUSED and outcome.code == ERR_INVALID_VALUE


async def _request(
    hass: HomeAssistant,
    entry: ConfigEntry,
    session: PanelSession,
    op: str,
    args: dict[str, Any],
    wait_seconds: float,
    approval: bool = True,
) -> dict[str, Any]:
    outcome = await _request_outcome(
        hass, entry, session, op, args, wait_seconds, approval
    )
    if (
        op == "adb.ready"
        and args == {"include_build_id": True}
        and _shape_refused(outcome)
    ):
        # Older apps reject any ready arguments. Only their explicit read-only
        # shape refusal permits a same-session retry without optional metadata.
        return await _request(hass, entry, session, op, {}, wait_seconds)
    return _applied_result(outcome, op)


async def async_shell(
    hass: HomeAssistant,
    entry: ConfigEntry,
    command: str,
    timeout_ms: int,
    *,
    session: PanelSession | None = None,
    approval: bool = True,
    before_write: Callable[[], None] | None = None,
) -> bytes:
    """Execute once; an incomplete or ambiguous result is never retried.

    Without ``approval``, a panel that asks for on-screen approval fails the
    request at once instead of waiting for someone to answer it.
    """
    session = session or session_for(hass, entry)
    if (
        session is None
        or not command
        or len(command.encode()) > 65536
        or type(timeout_ms) is not int
        or not 1 <= timeout_ms <= 180000
    ):
        raise _failure("adb.shell", "not offered" if session is None else "invalid")
    if before_write is not None:
        before_write()
    result = await _request(
        hass,
        entry,
        session,
        "adb.shell",
        {"command": command, "timeout_ms": timeout_ms},
        timeout_ms / 1000 + 10,
        approval,
    )
    if (
        set(result) != {"stdout_b64", "exit_code", "timed_out", "truncated"}
        or type(result["exit_code"]) is not int
        or result["exit_code"] != 0
        or result["timed_out"] is not False
        or result["truncated"] is not False
        or not isinstance(result["stdout_b64"], str)
        or len(result["stdout_b64"]) > 43692
    ):
        exit_code = result.get("exit_code")
        raise _failure(
            "adb.shell",
            f"exit code {exit_code}"
            if type(exit_code) is int and exit_code != 0
            else "timed out"
            if result.get("timed_out") is True
            else "output truncated"
            if result.get("truncated") is True
            else "malformed answer",
        )
    try:
        body = base64.b64decode(result["stdout_b64"], validate=True)
    except (ValueError, binascii.Error) as err:
        raise _failure("adb.shell", "malformed answer") from err
    if len(body) > 32768:
        raise _failure("adb.shell", "malformed answer")
    return body


class LocalAdbDevice(AdbDeviceAsync):
    """The shell interface existing command parsers use, with no TCP fallback."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        session: PanelSession,
        approval: bool = True,
        before_write: Callable[[], None] | None = None,
    ) -> None:
        self.hass, self.entry, self.session = hass, entry, session
        self.approval = approval
        self.before_write = before_write

    async def streaming_shell(
        self,
        command: str,
        transport_timeout_s: float | None = None,
        read_timeout_s: float = 10,
        decode: bool = True,
    ) -> AsyncIterator[Any]:
        body = await async_shell(
            self.hass,
            self.entry,
            command,
            min(180000, max(1, int(read_timeout_s * 1000))),
            session=self.session,
            approval=self.approval,
            before_write=self.before_write,
        )
        yield body.decode() if decode else body

    async def close(self) -> None:
        """Closing an operation does not end the panel's shared session."""

    async def push(self, *args: Any, **kwargs: Any) -> None:
        """File streaming belongs to the original admitted installation route."""
        raise adb.InstallAdbError(adb.InstallAdbErrorCode.INVALID_REQUEST)


class LocalAdbCommands:
    """Typed helper commands on the session, approved exactly like a shell.

    Chosen from the session's capability, never from a refusal: ``expired``
    (the helper is being replaced) fails the call and changes nothing, and
    only ``unknown_command`` turns typed commands off for this session.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        session: PanelSession,
        approval: bool = True,
        before_write: Callable[[], None] | None = None,
    ) -> None:
        self.hass, self.entry, self.session = hass, entry, session
        self.approval = approval
        self.before_write = before_write

    async def run(self, verb: str, args: tuple[str, ...] = ()) -> dict[str, str]:
        """Run one command; return its bounded fields or raise its refusal."""
        if not typed.valid_args(verb, args):
            raise adb.InstallAdbError(adb.InstallAdbErrorCode.INVALID_REQUEST)
        session = self.session
        if (
            session_for(self.hass, self.entry) is not session
            or CAPABILITY_LOCAL_ADB_COMMANDS not in session.capabilities
            or session.local_adb_commands_disabled
        ):
            raise _failure(f"adb.cmd {verb}", "typed commands not offered")
        if self.before_write is not None:
            self.before_write()
        try:
            outcome = await async_manage_outcome(
                self.hass,
                session,
                "adb.cmd",
                typed.WAIT_SECONDS[verb],
                args={"verb": verb, "args": list(args)},
                approval_seconds=LOCAL_ADB_APPROVAL_SECONDS,
                wait_for_approval=self.approval,
            )
        except HomeAssistantError as err:
            raise _failure(
                f"adb.cmd {verb}", f"no answer ({_code(err.translation_key)})"
            ) from err
        if outcome.outcome == OUTCOME_REFUSED:
            if outcome.code == typed.REFUSAL_UNKNOWN_COMMAND:
                # A backstop only: the capability promised the command.
                session.local_adb_commands_disabled = True
            result = outcome.result if isinstance(outcome.result, dict) else {}
            helper = result.get("code")
            refused = typed.LocalCommandRefused(
                helper
                if isinstance(helper, str) and helper
                else str(outcome.code or "refused")
            )
            refused.local_step = f"adb.cmd {verb}: refused"  # type: ignore[attr-defined]
            raise refused
        if outcome.outcome != OUTCOME_APPLIED:
            result = outcome.result if isinstance(outcome.result, dict) else {}
            if outcome.code == "busy" or result.get("code") == "busy":
                # A held helper lock (the app answers failed/busy) clears by
                # itself; callers defer, as the shell's failed flock did.
                busy = typed.LocalCommandRefused("busy")
                busy.local_step = f"adb.cmd {verb}: busy"  # type: ignore[attr-defined]
                raise busy
            raise _failure(
                f"adb.cmd {verb}", f"{_code(outcome.outcome)} {_code(outcome.code)}"
            )
        try:
            return typed.bounded_fields(outcome.result)
        except adb.InstallAdbError as err:
            err.local_step = f"adb.cmd {verb}: malformed answer"  # type: ignore[attr-defined]
            raise


def commands_for(
    hass: HomeAssistant,
    entry: ConfigEntry,
    session: PanelSession,
    approval: bool = True,
    before_write: Callable[[], None] | None = None,
) -> LocalAdbCommands | None:
    """Typed commands when the session was granted them and has not lost them."""
    if (
        CAPABILITY_LOCAL_ADB_COMMANDS not in session.capabilities
        or session.local_adb_commands_disabled
    ):
        return None
    return LocalAdbCommands(hass, entry, session, approval, before_write)


def _ready(result: dict[str, Any], *, include_bundled: bool = False) -> bool:
    required = {"ready", "managed", "recovery_hold"}
    optional = {"security_unverified", "build_id"}
    if include_bundled:
        optional = optional | {"bundled_build_id", "helper_needs_upgrade"}
    if not required <= result.keys() or result.keys() - required - optional:
        raise _failure("adb.ready", "malformed answer")
    if any(
        type(result[key]) is not bool
        for key in result
        if key not in ("build_id", "bundled_build_id")
    ):
        raise _failure("adb.ready", "malformed answer")
    if "build_id" in result:
        build = result["build_id"]
        if not (
            (isinstance(build, str) and re.fullmatch(r"[0-9a-f]{64}", build))
            or (build is None and result["ready"] is False)
        ):
            raise _failure("adb.ready", "malformed answer")
    if "bundled_build_id" in result:
        bundled = result["bundled_build_id"]
        if not (isinstance(bundled, str) and re.fullmatch(r"[0-9a-f]{64}", bundled)):
            raise _failure("adb.ready", "malformed answer")
    return result["ready"] is True


async def _prepare(
    hass: HomeAssistant,
    entry: ConfigEntry,
    session: PanelSession,
    before_write: Callable[[], None] | None,
) -> local_adb_bootstrap.PreparedAsset:
    if before_write is not None:
        before_write()
    outcome = await _request_outcome(
        hass, entry, session, "adb.prepare", {"leased": True}, 30
    )
    if _shape_refused(outcome):
        # The app explicitly rejected the arguments before exporting an asset.
        if before_write is not None:
            before_write()
        result = await _request(hass, entry, session, "adb.prepare", {}, 30)
        return _prepared(result)
    return _prepared(_applied_result(outcome, "adb.prepare"), leased=True)


def _prepared(
    result: dict[str, Any], *, leased: bool = False
) -> local_adb_bootstrap.PreparedAsset:
    try:
        return local_adb_bootstrap.prepared_asset(result, leased=leased)
    except adb.InstallAdbError as err:
        err.local_step = "adb.prepare: malformed answer"  # type: ignore[attr-defined]
        raise


async def _release(
    hass: HomeAssistant,
    entry: ConfigEntry,
    session: PanelSession,
    prepared: local_adb_bootstrap.PreparedAsset,
) -> None:
    if prepared.lease is None:
        return
    try:
        result = await _request(
            hass,
            entry,
            session,
            "adb.release",
            {"sha256": prepared.sha256, "lease": prepared.lease},
            10,
            approval=False,
        )
        if set(result) != {"released"} or result["released"] is not True:
            raise _failure("adb.release", "malformed answer")
    except adb.InstallAdbError:
        _LOGGER.debug("The panel did not acknowledge the local ADB asset release")


class _RecoveryStart(StrEnum):
    """Result of attempting recovery bootstrap over network ADB."""

    READY = "ready"
    UNREACHABLE = "unreachable"
    FAILED = "failed"


def _identity_mismatch(entry: ConfigEntry) -> bool:
    """Whether the coordinator has flagged a panel identity mismatch."""
    coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
    return bool(getattr(coordinator, "identity_mismatch", False))


def _adb_protected(entry: ConfigEntry, ready: dict[str, Any]) -> bool:
    """Whether Keep ADB off or an armed helper lease holds network ADB closed."""
    if ready["managed"] is True:
        return True
    coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
    snapshot = getattr(coordinator, "data", None)
    status = getattr(snapshot, "status", None)
    return getattr(status, "network_adb_managed", None) is True


async def _bootstrap(
    hass: HomeAssistant,
    entry: ConfigEntry,
    session: PanelSession,
    address: PanelAddress,
    prepared: local_adb_bootstrap.PreparedAsset | None,
    before_write: Callable[[], None] | None,
    keep_route: Callable[[BootstrapRoute], None] | None = None,
    why: list[str] | None = None,
) -> local_adb_bootstrap.PreparedAsset | _RecoveryStart:
    """Keep the original admitted network route until independent recovery works.

    When it does not launch recovery, ``why`` receives the reason in the
    report's words.
    """
    why = [] if why is None else why

    coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
    if _identity_mismatch(entry):
        why.append("network bootstrap: not run (the identity differs)")
        return _RecoveryStart.FAILED
    snapshot = getattr(coordinator, "data", None)
    if snapshot is None:
        why.append("network bootstrap: not run (no panel health)")
        return _RecoveryStart.UNREACHABLE

    def before_mutation() -> bool:
        if before_write is not None:
            before_write()
        return session_for(hass, entry) is session

    try:
        credential = await async_get_durable_adb_credential(hass)
        pinned = await async_pin_entry_target(
            hass, address, snapshot.health, entry.unique_id
        )
        if pinned is None:
            why.append("network bootstrap: not run (no proved address)")
            return _RecoveryStart.FAILED
        # The probe's connection is the bootstrap's: one network dial.
        held: list[AdbDeviceAsync] = []
        try:
            probe = await async_probe_install_target(
                pinned.pinned, credential.signer, keep_installed=held.append
            )
            target = probe.adb_target(pinned.pinned)
            if target is None or probe.state is not InstallTargetState.INSTALLED:
                why.append(
                    "network bootstrap: not run "
                    f"(network ADB answered {probe.state.value})"
                )
                return _RecoveryStart.UNREACHABLE
            try:
                require_recovery_identity(hass, entry, target)
            except adb.InstallAdbError as err:
                err.local_step = "network bootstrap: another panel answered"  # type: ignore[attr-defined]
                raise
            if prepared is None:
                prepared = await _prepare(hass, entry, session, before_write)
            await async_revalidate_install_target(hass, pinned)
            try:
                launched = await local_adb_bootstrap.async_bootstrap(
                    target,
                    credential.signer,
                    prepared.path,
                    prepared.sha256,
                    before_mutation=before_mutation,
                    keep_route=(
                        None
                        if keep_route is None
                        else lambda device: keep_route(BootstrapRoute(target, device))
                    ),
                    device=held.pop() if held else None,
                )
            except adb.InstallAdbError as err:
                if adb.su_did_not_prove_root(err):
                    # The ADB shell sees su but su gives it no root: nothing was
                    # copied, so setup goes on over network ADB as on a rootless
                    # panel. The panel's own root is not the shell's.
                    why.append(f"network bootstrap: not run ({err.probe})")
                    _record_su_refused(hass, entry, session)
                    return _RecoveryStart.FAILED
                if keep_route is not None and getattr(err, "recovery_refused", False):
                    # Root over network ADB works; only the helper stopped.
                    _record_su_refused(hass, entry, None)
                    why.append(err.local_step)  # type: ignore[attr-defined]
                    return _RecoveryStart.FAILED
                if not getattr(err, "local_step", None):
                    err.local_step = "network bootstrap: failed"  # type: ignore[attr-defined]
                raise
        finally:
            for device in held:
                await adb._async_close(device)
        if launched:
            _record_su_refused(hass, entry, None)
        why.append(
            "network bootstrap: the recovery helper was already serving"
            if launched == "serving"
            else "network bootstrap: launched"
            if launched
            else "network bootstrap: not run (the panel is rootless)"
        )
        return prepared if launched else _RecoveryStart.FAILED
    except (AdbCredentialError, InstallNetworkError, NoAnswerError) as err:
        code = getattr(err, "code", None)
        why.append(
            f"network bootstrap: not run ({type(err).__name__}"
            + (f" {code.value}" if isinstance(code, StrEnum) else "")
            + ")"
        )
        return _RecoveryStart.UNREACHABLE


@dataclass(frozen=True, slots=True)
class BootstrapRoute:
    """The pinned network ADB connection a bootstrap opened and setup can use."""

    target: adb.AdbInstallTarget
    device: AdbDeviceAsync


async def _async_start_recovery(
    hass: HomeAssistant,
    entry: ConfigEntry,
    session: PanelSession,
    address: PanelAddress,
    prepared: local_adb_bootstrap.PreparedAsset | None,
    legacy: bool,
    before_write: Callable[[], None] | None = None,
    keep_route: Callable[[BootstrapRoute], None] | None = None,
    why: list[str] | None = None,
) -> _RecoveryStart:
    """Bootstrap over network ADB, then require the launched build to answer.

    Distinguishes an unreachable network ADB route (closed port or missing
    durable credentials) from an attempted bootstrap that did not launch or
    never answered ready. ``keep_route`` receives any open connection that
    still works.
    """
    opened: list[BootstrapRoute] = []
    try:
        result = await _bootstrap(
            hass,
            entry,
            session,
            address,
            prepared,
            before_write,
            None if keep_route is None else opened.append,
            why,
        )
        if isinstance(result, local_adb_bootstrap.PreparedAsset):
            if await _async_recovery_answers(
                hass, entry, session, result, legacy, why if opened else None
            ):
                return _RecoveryStart.READY
            if opened and keep_route is not None:
                keep_route(opened.pop())
            return _RecoveryStart.FAILED
        if opened and keep_route is not None:
            keep_route(opened.pop())
        return result
    finally:
        for route in opened:
            await adb._async_close(route.device)


async def _async_recovery_answers(
    hass: HomeAssistant,
    entry: ConfigEntry,
    session: PanelSession,
    prepared: local_adb_bootstrap.PreparedAsset,
    legacy: bool,
    why: list[str] | None,
) -> bool:
    """Whether the launched build answers ready.

    With ``why``, one that never does, or an app still connected that does not
    answer, is a reason and False: its caller goes on over the connection that
    launched it. Without, it is an error.
    """
    build = prepared.build_id
    legacy_build = build if legacy and prepared.lease is None else None
    try:
        for _attempt in range(10):
            ready = await _request(
                hass, entry, session, "adb.ready", {"include_build_id": True}, 10
            )
            if _ready(ready) and ready.get("build_id", legacy_build) == build:
                await _release(hass, entry, session, prepared)
                return True
            await asyncio.sleep(0.2)
        # The launch was reported, yet its build never answered ready.
        reason = f"not ready after the network bootstrap ({_ready_note(ready, build)})"
        if why is not None:
            why.append(f"recovery readiness: {reason}")
            return False
        raise _failure("recovery readiness", reason)
    except adb.InstallAdbError as err:
        if (
            why is not None
            and err.__cause__ is not None
            and no_answer(err.__cause__)
            and session_for(hass, entry) is session
        ):
            # Not asked again: each silent question costs its whole wait.
            why.append("recovery readiness: no answer after the network bootstrap")
            return False
        # Network ADB already launched recovery: callers must not open it again.
        err.network_opened = True  # type: ignore[attr-defined]
        raise


@dataclass(frozen=True, slots=True)
class RecoveryState:
    """Observed recovery-owner and helper-convergence state from ``adb.ready``."""

    ready: bool
    legacy: bool
    managed: bool
    helper_needs_upgrade: bool


async def async_recovery_state(
    hass: HomeAssistant, entry: ConfigEntry, session: PanelSession
) -> RecoveryState:
    """Observe the panel's recovery owner and whether its helper is outdated.

    Only ``adb.ready`` over the session: no ADB connection and no on-panel
    approval. Older apps that refuse ``include_bundled_build_id`` fall back to
    the original ``include_build_id`` probe, and legacy apps report no build id.
    """
    outcome = await _request_outcome(
        hass,
        entry,
        session,
        "adb.ready",
        {"include_build_id": True, "include_bundled_build_id": True},
        10,
    )
    bundled_requested = not _shape_refused(outcome)
    if bundled_requested:
        result = _applied_result(outcome, "adb.ready")
    else:
        result = await _request(
            hass, entry, session, "adb.ready", {"include_build_id": True}, 10
        )
    is_ready = _ready(result, include_bundled=bundled_requested)
    build_id = result.get("build_id")
    bundled_build_id = result.get("bundled_build_id")
    needs_upgrade = result.get("helper_needs_upgrade") is True or (
        is_ready and isinstance(bundled_build_id, str) and build_id != bundled_build_id
    )
    return RecoveryState(
        ready=is_ready,
        legacy="build_id" not in result,
        managed=result["managed"] is True,
        helper_needs_upgrade=needs_upgrade,
    )


async def async_start_recovery(
    hass: HomeAssistant,
    entry: ConfigEntry,
    session: PanelSession,
    address: PanelAddress,
    legacy: bool,
) -> bool:
    """Start a recovery owner that is not running, over network ADB.

    Preparation, readiness, release and the pinned network route run without
    on-panel approval. A false result or an error leaves recovery unverified.
    """
    if session_for(hass, entry) is not session:
        return False
    return (
        await _async_start_recovery(hass, entry, session, address, None, legacy)
        is _RecoveryStart.READY
    )


async def async_target(
    hass: HomeAssistant,
    entry: ConfigEntry,
    address: PanelAddress,
    *,
    approval: bool = True,
    before_write: Callable[[], None] | None = None,
    keep_route: Callable[[BootstrapRoute], None] | None = None,
    note: dict[str, str] | None = None,
) -> adb.AdbInstallTarget | None:
    """Prove actual readiness and physical identity before selecting local I/O.

    ``approval`` applies to every shell the returned target carries.
    ``before_write`` can retire the attempt before recovery or any local command.
    A bootstrap whose recovery helper cannot serve this panel (rootless, no
    root from su, refused, never ready, or the app never says) returns None;
    ``keep_route`` then receives its open network connection, which the caller
    must close.
    When the local route is not used, ``note["local_route"]`` says why, for
    the setup Repair's report: the step, the panel's readiness answer and the
    error.
    """
    answer: list[str] = []
    try:
        target = await _async_target(
            hass, entry, address, approval, before_write, keep_route, answer
        )
    except adb.InstallAdbError as err:
        if note is not None:
            note["local_route"] = "; ".join((*answer, failure_note(err)))
        raise
    if target is None and note is not None:
        note["local_route"] = "; ".join(answer)
    return target


async def _async_target(
    hass: HomeAssistant,
    entry: ConfigEntry,
    address: PanelAddress,
    approval: bool,
    before_write: Callable[[], None] | None,
    keep_route: Callable[[BootstrapRoute], None] | None,
    answer: list[str],
) -> adb.AdbInstallTarget | None:
    session = session_for(hass, entry)
    if session is None:
        answer.append("not offered by the panel's session")
        return None
    ready = await _request(
        hass, entry, session, "adb.ready", {"include_build_id": True}, 10
    )
    is_ready = _ready(ready)
    answer.append(f"adb.ready: {_ready_note(ready)}")
    legacy = "build_id" not in ready
    prepared = None
    bootstrapped = not is_ready
    if is_ready and not legacy:
        prepared = await _prepare(hass, entry, session, before_write)
        answer[-1] = f"adb.ready: {_ready_note(ready, prepared.build_id)}"
        if ready["build_id"] == prepared.build_id:
            await _release(hass, entry, session, prepared)
        elif _identity_mismatch(entry):
            answer.append("network bootstrap: not run (the identity differs)")
            return None
        elif _adb_protected(entry, ready):
            await _release(hass, entry, session, prepared)
        else:
            # Never call adb.recover here: RECOVER opens port 5555 and leaves
            # it open on panels without an armed lease. Upgrade over network
            # ADB only when port 5555 is already open; otherwise keep the
            # already-ready helper without opening ADB.
            if before_write is not None:
                before_write()
                if session_for(hass, entry) is not session:
                    raise _failure("adb.prepare", "the session changed")
            upgrade = await _async_start_recovery(
                hass,
                entry,
                session,
                address,
                prepared,
                legacy,
                before_write,
                keep_route,
                answer,
            )
            if upgrade is _RecoveryStart.READY:
                bootstrapped = True
            elif upgrade is _RecoveryStart.UNREACHABLE:
                await _release(hass, entry, session, prepared)
            else:
                return None
    elif (
        bootstrapped
        and await _async_start_recovery(
            hass,
            entry,
            session,
            address,
            prepared,
            legacy,
            before_write,
            keep_route,
            answer,
        )
        is not _RecoveryStart.READY
    ):
        return None
    try:
        device = LocalAdbDevice(hass, entry, session, approval, before_write)
        commands = commands_for(hass, entry, session, approval, before_write)
        if commands is not None:
            target = await _typed_identity(commands, address)
        else:
            target = await _shell_identity(
                hass, entry, session, address, approval, before_write
            )
        identity = (target.serial, target.model, target.primary_abi, target.android_sdk)
        if (
            session.local_adb_identity is not None
            and session.local_adb_identity != identity
        ):
            changed = adb.InstallAdbError(adb.InstallAdbErrorCode.TARGET_CHANGED)
            changed.local_step = "local identity: another panel answered"  # type: ignore[attr-defined]
            raise changed
        record_identity(hass, entry, session, identity)
    except adb.InstallAdbError as err:
        if bootstrapped:
            # Network ADB already launched recovery: never opened twice.
            err.network_opened = True  # type: ignore[attr-defined]
        raise
    return replace(target, local_shell=device, local_commands=commands)


async def _typed_identity(
    commands: LocalAdbCommands, address: PanelAddress
) -> adb.AdbInstallTarget:
    """One typed read gives the identity and posture the two shells read."""
    fields = await commands.run(typed.VERB_IDENTITY)
    try:
        observed = typed.identity_from_fields(fields)
        typed.root_mode_from_fields(fields)
    except adb._MalformedAdbResponse as err:
        raise _failure(f"adb.cmd {typed.VERB_IDENTITY}", "malformed answer") from err
    return adb.AdbInstallTarget(
        address,
        observed.serial,
        observed.model,
        observed.primary_abi,
        observed.android_sdk,
    )


async def _shell_identity(
    hass: HomeAssistant,
    entry: ConfigEntry,
    session: PanelSession,
    address: PanelAddress,
    approval: bool,
    before_write: Callable[[], None] | None,
) -> adb.AdbInstallTarget:
    nonce = token_hex(16)
    try:
        observed = adb._parse_identity(
            await async_shell(
                hass,
                entry,
                "; ".join(adb._framed_value_commands("ID", nonce)),
                10000,
                session=session,
                approval=approval,
                before_write=before_write,
            ),
            nonce,
            "ID",
        )
        target = adb.AdbInstallTarget(
            address,
            observed.serial,
            observed.model,
            observed.primary_abi,
            observed.android_sdk,
        )
        nonce = token_hex(16)
        adb._parse_identity_root(
            await async_shell(
                hass,
                entry,
                adb._identity_root_command(nonce),
                10000,
                session=session,
                approval=approval,
                before_write=before_write,
            ),
            nonce,
            target,
        )
    except adb._MalformedAdbResponse as err:
        raise _failure("adb.shell identity", "malformed answer") from err
    return target


async def async_recover(
    hass: HomeAssistant,
    entry: ConfigEntry,
    *,
    approval: bool = True,
    before_write: Callable[[], None] | None = None,
) -> None:
    """Request independent network recovery; callers still prove its identity."""
    session = session_for(hass, entry)
    if session is None:
        raise _failure("adb.recover", "not offered by the panel's session")
    if before_write is not None:
        before_write()
    result = await _request(hass, entry, session, "adb.recover", {}, 30, approval)
    if set(result) != {"enabled"} or result["enabled"] is not True:
        raise _failure("adb.recover", "malformed answer")


async def async_hand_back_home(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Request the app's existing HOME handback through its current session."""
    session = session_for(hass, entry)
    if session is None:
        raise HaPaneldError
    try:
        outcome = await async_manage_outcome(
            hass,
            session,
            "hand_back_home",
            30,
            args={},
            approval_seconds=LOCAL_ADB_APPROVAL_SECONDS,
        )
    except HomeAssistantError as err:
        if err.translation_key == ERR_APPROVAL_PENDING:
            raise UpdateApprovalRequiredError from err
        raise HaPaneldError from err
    result = outcome.result if isinstance(outcome.result, dict) else {}
    if outcome.outcome != OUTCOME_APPLIED:
        raise HandBackRefusedError.from_refusal(
            result.get("error"), result.get("original_home")
        )
    handed_back_launcher(result)


def installation_finished(hass: HomeAssistant, entry_id: str) -> None:
    """Re-negotiate a deferred grant after the existing finalizer consumes it."""
    sessions = async_get_sessions(hass)
    session = sessions.get(entry_id)
    if session is not None and session.local_adb_deferred:
        sessions.close(session, "binding_changed")


def recovery_wait(hass: HomeAssistant, entry: ConfigEntry) -> float:
    """Allow the independent lease to expire for a managed local channel."""
    session = async_get_sessions(hass).latest(entry.entry_id)
    if (
        session is None
        or session.did != entry.unique_id
        or (
            session.local_adb_identity is None
            and (
                not session_manages(session)
                or CAPABILITY_LOCAL_ADB not in session.capabilities
            )
        )
    ):
        return 0
    return LOCAL_ADB_RECOVERY_SECONDS + LOCAL_ADB_RECOVERY_OVERHEAD_SECONDS


@dataclass(frozen=True, slots=True)
class HeldLease:
    """The panel app answers without a session and keeps ADB off for us."""

    #: Seconds until the owner's own Network ADB switch works; None: it does not.
    switch_wait_s: int | None

    def reason(self, prefix: str = "") -> tuple[str, dict[str, str]]:
        """Name the text for this lease and the placeholders it needs."""
        if self.switch_wait_s is None:
            return f"{prefix}adb_lease", {}
        if self.switch_wait_s == 0:
            return f"{prefix}adb_lease_switch_now", {}
        return f"{prefix}adb_lease_switch", {
            "minutes": str(math.ceil(self.switch_wait_s / 60))
        }


async def async_held_lease(
    hass: HomeAssistant,
    entry: ConfigEntry | None,
    address: PanelAddress,
    purpose: str,
    *,
    reported_only: bool = False,
    client: HaPaneldClient | None = None,
) -> HeldLease | None:
    """Whether ADB is closed by our own lease that no lapse will end.

    Only without a session: the app answering on its own port is still
    renewing, so waiting for the lease to lapse cannot help. An app that does
    not answer, or reports it is not renewing, lets the lease lapse by itself.
    """
    if entry is not None and session_for(hass, entry) is not None:
        return None
    if client is None:
        client = HaPaneldClient(
            async_get_clientsession(hass),
            address,
            rest_api_fallback=lambda: current_fallback_credentials(hass, entry),
        )
    try:
        status = await client.async_get_status()
    except HaPaneldError, OSError, TimeoutError:
        return None
    if status.network_adb_managed is False or (
        reported_only and status.network_adb_managed is not True
    ):
        return None
    if status.network_adb_managed is None and (
        entry is None or recovery_wait(hass, entry) == 0
    ):
        return None
    _LOGGER.warning(
        "%s on the panel at %s needs its Android Debug Bridge, which the panel "
        "app keeps off while this Home Assistant manages it; the panel has no "
        "session with Home Assistant, and its app answered on port %s (%s)",
        purpose,
        address.host,
        address.port,
        "reports managed"
        if status.network_adb_managed
        else "last session granted local ADB",
    )
    return HeldLease(status.network_adb_switch_wait_s)


_DATA_PROVED = "local_adb_proved_identity"
_DATA_SU_REFUSED = "local_adb_su_refused"


def _record_su_refused(
    hass: HomeAssistant, entry: ConfigEntry, session: PanelSession | None
) -> None:
    """Keep, for this session, that su gave the ADB shell no root."""
    refused = hass.data.setdefault(DOMAIN, {}).setdefault(_DATA_SU_REFUSED, {})
    if session is None:
        refused.pop(entry.entry_id, None)
    else:
        refused[entry.entry_id] = session


def su_refused(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Whether su refused the ADB shell root on this entry's current session.

    A refused su is not usable root: setup records the panel without it, so
    nothing relaunches recovery on a poll and asks su again. A new session,
    or a later bootstrap that launches, asks afresh.
    """
    session = session_for(hass, entry)
    refused = hass.data.get(DOMAIN, {}).get(_DATA_SU_REFUSED, {})
    return session is not None and refused.get(entry.entry_id) is session


def record_identity(
    hass: HomeAssistant,
    entry: ConfigEntry,
    session: PanelSession,
    identity: tuple[str, str, str, int],
) -> None:
    """Keep the device a local route proved, on its session and for the entry.

    The entry's copy outlives a reconnect, so a later route of another kind
    can still be held to the device this run of Home Assistant last proved.
    """
    session.local_adb_identity = identity
    hass.data.setdefault(DOMAIN, {}).setdefault(_DATA_PROVED, {})[entry.entry_id] = (
        identity
    )


def proved_identity(
    hass: HomeAssistant, entry: ConfigEntry
) -> tuple[str, str, str, int] | None:
    """The device a local route last proved for this entry, across sessions."""
    proved: dict[str, tuple[str, str, str, int]] = hass.data.get(DOMAIN, {}).get(
        _DATA_PROVED, {}
    )
    return proved.get(entry.entry_id)


def require_recovery_identity(
    hass: HomeAssistant, entry: ConfigEntry, target: adb.AdbInstallTarget
) -> None:
    """A reopened address cannot replace the panel the local channel proved."""
    session = async_get_sessions(hass).latest(entry.entry_id)
    if (
        session is not None
        and session.did == entry.unique_id
        and session.local_adb_identity is not None
        and session.local_adb_identity
        != (
            target.serial,
            target.model,
            target.primary_abi,
            target.android_sdk,
        )
    ):
        raise adb.InstallAdbError(adb.InstallAdbErrorCode.TARGET_CHANGED)
