"""One authorized HOME navigation after Shelly stops its dashboard app.

The watch is armed from the panel's own session: the app states its boot,
uptime and HOME there, so a connected panel sees no network ADB and no HTTP
from it. Network ADB is used only by the recovery itself, after the vendor
has force-stopped the app and its session has ended. No Shelly model the
watch covers has a privileged helper, so that is the ADB recovery exception.

A Shelly firmware update stops the app too. Recovery never sends HOME while
the vendor's update script runs; it hands over to a bounded update watch that
restarts a stalled signature check, or raises a Repair when it cannot.
"""

from __future__ import annotations

import asyncio
import logging
import re
import shlex
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from secrets import token_hex
from typing import TYPE_CHECKING, Any
from uuid import UUID

from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store

from . import adb_protocol as adb
from .adb_credentials import AdbCredentialError, async_get_durable_adb_credential
from .app_identity import (
    EQUIVALENT_HOME_COMPONENTS,
    HOME_COMPONENTS,
    LAUNCH_COMPONENTS,
)
from .client_errors import CannotConnectError, HaPaneldError
from .const import DOMAIN, help_url
from .home_chooser import HOME_QUERY
from .install_jobs import async_get_install_job_manager
from .install_network import (
    InstallNetworkError,
    async_pin_install_target,
    async_revalidate_install_target,
)
from .install_receipt import InstallJobError
from .panel_names import panel_display_name
from .panel_operations import claim_panel_operation, release_panel_operation
from .store_save import async_save_or_log
from .transport_protocol import ERR_PANEL_UNAVAILABLE, MANAGE_RECOVERY_OBSERVE
from .transport_sessions import async_get_sessions, async_manage, session_manages
from .vendor_provisioning import (
    SHELLY_HOME_LOCKDOWN_PROBE,
    VendorResponseError,
    parse_shelly_home_lockdown,
    shelly_home_lockdown_command,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

    from .coordinator import HaPaneldDataUpdateCoordinator
    from .runtime import PanelSnapshot
    from .transport_sessions import PanelSession

_LOGGER = logging.getLogger(__name__)
_VENDOR = "cloud.shelly.stargate"
_X2I_MODEL = "Wall Display X2i"
# Shelly models eligible for locked-HOME (2.8.6+) recovery. Legacy Wall
# Display X1 and X2 are excluded; legacy "Wall Display" is rejected by the
# V2 codename + version lockdown probe before any action runs.
_LOCKED_HOME_MODELS = frozenset(
    {
        _X2I_MODEL,
        "Wall Display XL",
        "Wall Display X1i",
        "Wall Display U1",
        "Wall Display D1",
        "Wall Display",
    }
)
_GRACE_SECONDS = 1.0
_RECOVERY_SECONDS = 8.0
_STOP_AGE_SECONDS = 10.0
_LOG_LINE = re.compile(
    r"^\s*(-?\d+\.\d+)\s+\d+\s+\d+\s+[VDIWEF]\s+ActivityManager:\s+(.*)$"
)
_START = re.compile(r"Start proc (\d+):([^/\s]+)/")
# Stargate force-stops third-party apps in its shutdown hook and then exits,
# so by the time recovery reads the log its process is usually gone.
_VENDOR_DEATH = re.compile(rf"Process {re.escape(_VENDOR)} \(pid (\d+)\) has died\b.*")

# A Shelly firmware update (bench X2i, 2026-12-04). The vendor's root script
# broadcasts CHECK_FILE_SIGNATURE and loops on `sleep 1` until Stargate writes
# the result. Stargate registers that receiver only while its MainActivity
# exists, so a broadcast sent while it is gone or recreating waits for ever
# (stock script) or for 300 s before failing (the odm script, argv `1`).
_UPDATE_PROPERTY = "cloud.shelly.update_arrived"
_SIGNATURE_ACTION = "cloud.shelly.intent.action.CHECK_FILE_SIGNATURE"
_STARGATE_MAIN = f"{_VENDOR}/.activities.MainActivity"
# The column set run on the panel; its header says ELAPSED.
_PS = "ps -A -o PID,PPID,ETIME,USER,ARGS"
_SCRIPT_ARGS = r"sh (/[^ ]*/)?check_stargate_update\.sh( |$)"
_SCRIPT_ROW = rf"^ *[0-9]+ +[0-9]+ +[0-9:-]+ +root +{_SCRIPT_ARGS}"
_MAIN_ACTIVITY = (
    r"cloud\.shelly\.stargate/(cloud\.shelly\.stargate)?\.activities\.MainActivity"
)
_RESUMED = "dumpsys activity activities | grep -F mResumedActivity | head -n 1"
# The HOME shell's foreground read: the dump must succeed and name a resumed
# activity, or HOME is refused. A Binder error can exit 0 with no record.
_RESUMED_READ = (
    "hp_r=$(dumpsys activity activities) && "
    "hp_t=$(printf '%s\\n' \"$hp_r\" | grep -F mResumedActivity | head -n 1) && "
    "printf '%s\\n' \"$hp_t\" | grep -qE "
    "'mResumedActivity: ActivityRecord[{][0-9a-f]+ u[0-9]+ [A-Za-z0-9_.]+/'"
)
# Empty, not a count, when dumpsys fails: a partial dump proves nothing.
# Action shells read the dump into hp_a first and test it with _MAIN_LISTED.
_MAIN_LISTED = (
    f"printf '%s\\n' \"$hp_a\" | grep -F 'Hist #' | grep -qE '{_MAIN_ACTIVITY}'"
)
_MAIN_COUNT = (
    "hp_a=$(dumpsys activity activities) && printf '%s\\n' \"$hp_a\" "
    f"| grep -F 'Hist #' | grep -cE '{_MAIN_ACTIVITY}'"
)
# One line for recovery: whether getprop and ps answered (0 each), the
# number of running scripts, and the property. Any non-empty property is an
# update starting or running: the stock script stores its file path there.
_UPDATE_PROBE = (
    f"hp_u=$(getprop {_UPDATE_PROPERTY}) && hp_g=0 || hp_g=1; "
    f"hp_p=$({_PS}) && hp_q=0 || hp_q=1; "
    'printf \'update=%s%s:%s:%s\\n\' "$hp_g" "$hp_q" '
    f'"$(printf \'%s\\n\' "$hp_p" | grep -cE \'{_SCRIPT_ROW}\')" "$hp_u"'
)
# The HOME shell repeats it: no navigation while an update attempt starts or
# runs, nor when either read fails.
_NO_UPDATE = (
    f'hp_u=$(getprop {_UPDATE_PROPERTY}) && [ -z "$hp_u" ] && '
    f"hp_p=$({_PS}) && ! printf '%s\\n' \"$hp_p\" | grep -qE '{_SCRIPT_ROW}'"
)
# No screen-lock credential, read as uid shell without verifying one (a
# verify can count as a failed attempt). Android 11 prints one CredentialType
# line per user (bench X2i: `CredentialType: None`). It fails closed: a dump
# or user listing that exits non-zero, fewer CredentialType lines than
# users, or any other value is a lock: a stock update can reboot the panel,
# and a locked panel cannot start the app until someone unlocks it.
_NO_CREDENTIAL = (
    "hp_d=$(dumpsys lock_settings) && "
    "hp_m=$(pm list users) && "
    "hp_n=$(printf '%s\\n' \"$hp_m\" | grep -c 'UserInfo{') && "
    "hp_l=$(printf '%s\\n' \"$hp_d\" | grep -F 'CredentialType:') && "
    '[ "$(printf \'%s\\n\' "$hp_l" | grep -c .)" = "$hp_n" ] && '
    "! printf '%s\\n' \"$hp_l\" | grep -qvE '^ *CredentialType: None$'"
)
_VERIFY_LOG = (
    "logcat -d -v monotonic -s ShellyWallDisplay "
    "| grep -F 'Verifying whole-file signature of ' | tail -n 1"
)
# Healthy signature waits measured 1.25 s and 1.4 s (three runs); the stall
# of run 2 was confirmed after 60 s. Sixty seconds is over forty times the
# healthy wait, and leaves both attempts, each at most _ACTIVITY_WAIT_SECONDS
# + _SETTLE_SECONDS + _CONFIRM_SECONDS = 30 s plus its reads, inside the odm
# script's 300 s VERIFY_TIMEOUT: 60 + 2 x (30 + reads) is about 140 s.
_UPDATE_STUCK_SECONDS = 60.0
# Twelve or more samples inside the stuck bound; one ADB connection each.
_UPDATE_POLL_SECONDS = 5.0
# Steps inside an attempt; the stalled `sleep 1` child went within 2 s.
_STEP_POLL_SECONDS = 2.0
# MainActivity was listed at once after `am start` (stall run 2).
_ACTIVITY_WAIT_SECONDS = 10.0
# The re-send that worked followed Stargate's start by 5 s (stall run 2).
_SETTLE_SECONDS = 5.0
# The check passed 4.8 s after the re-send that worked; a re-send with no
# receiver showed no effect in 15 s.
_CONFIRM_SECONDS = 15.0
# Healthy updates took 3.5 to 5.3 min; an odm stall that runs its 300 s bound
# and then applies takes about 10.3 min. Fifteen minutes covers both.
_UPDATE_WATCH_SECONDS = 900.0
_UPDATE_ATTEMPTS = 2
# The clock the stuck bound is measured on.
_monotonic = time.monotonic
# Connecting and authenticating one ADB session, chosen rather than measured;
# the shell's own read is added to it.
_UPDATE_READ_SECONDS = 15.0
# Between output chunks of one read (ps, dumpsys, logcat); chosen, as the
# recovery's own 2 s read is for a lighter shell.
_SHELL_READ_SECONDS = 5.0
# Past its bound, a watch whose Repair stands ends only after this many
# reads in a row fail: this X2i drops a single shell now and then. Chosen.
_UPDATE_LOST_READS = 3
# A vendor action's shell exits with this when its guard refuses it.
_GUARD_REFUSED = 3
_ROW = re.compile(r"\s*(\d+)\s+(\d+)\s+(\S+)\s+(\S+)\s+(.*?)\s*")
_SCRIPT = re.compile(r"sh (?:/\S*/)?check_stargate_update\.sh(?: (\S+))?")
_VERIFYING = re.compile(
    r"ShellyWallDisplay\s*: Verifying whole-file signature of (\S+?)\u2026?\s*$"
)
_SAFE_PATH = re.compile(r"/[A-Za-z0-9._/-]+")
_SAFE_ARG = re.compile(r"[A-Za-z0-9._/-]+")
# Where each script's start is read: field 22 of /proc/<pid>/stat, clock
# ticks (100 a second on Android) since boot, the monotonic log's clock.
_PROC = "/proc"
ISSUE_UPDATE_STUCK = "shelly_update_stuck"
# Why the Repair stands: both attempts failed, the file is unknown, or a
# screen lock kept recovery from acting. Each has its own wording.
_REASON_KEYS = {
    "failed": ISSUE_UPDATE_STUCK,
    "unknown_file": f"{ISSUE_UPDATE_STUCK}_unknown_file",
    "locked": f"{ISSUE_UPDATE_STUCK}_locked",
}
_STORE_VERSION = 1
_ADB_FAILURES = (
    AdbCredentialError,
    InstallJobError,
    InstallNetworkError,
    HaPaneldError,
    adb.InstallAdbError,
    adb._MalformedAdbResponse,
    adb._UnsafeAdbPacket,
    *adb._ADB_EXCEPTIONS,
    ValueError,
    TimeoutError,
)


def update_issue_id(entry_id: str) -> str:
    """One stuck-update issue per configured panel."""
    return f"{ISSUE_UPDATE_STUCK}_{entry_id}"


def _raise_update_issue(hass: HomeAssistant, entry: ConfigEntry, reason: str) -> None:
    learn_more_url = help_url("repair", issue=ISSUE_UPDATE_STUCK)
    # Every key in _REASON_KEYS has English text (test_vendor_recovery).
    translation_key = _REASON_KEYS[reason]
    ir.async_create_issue(
        hass,
        DOMAIN,
        update_issue_id(entry.entry_id),
        is_fixable=False,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=translation_key,
        learn_more_url=learn_more_url,
        translation_placeholders={
            "panel": panel_display_name(hass, entry),
            "learn_more_url": learn_more_url,
        },
        data={"entry_id": entry.entry_id},
    )


def async_delete_update_issue(hass: HomeAssistant, entry_id: str) -> None:
    """Withdraw the issue once no update script runs, or the panel is unloaded."""
    ir.async_delete_issue(hass, DOMAIN, update_issue_id(entry_id))


@dataclass(frozen=True, slots=True)
class _Update:
    """One reading of a Shelly update attempt over ADB."""

    boot: str
    main: bool
    # ended; starting (the property, no script yet); applying; waiting; or
    # between (a script with no child).
    phase: str
    pid: int | None
    path: str | None
    # The resumed activity's line from dumpsys.
    top: str
    # The script's argument: the file (stock) or `1` (the odm script).
    arg: str | None
    # A screen-lock credential is set, or could not be read.
    locked: bool


def _update_running(line: str) -> bool | None:
    """Whether an update starts or runs; None when a read failed."""
    match = re.fullmatch(r"update=([01])([01]):(\d+):(.*)", line)
    if match is None:
        raise ValueError("invalid update probe")
    if match[1] != "0" or match[2] != "0":
        return None
    return match[4] != "" or int(match[3]) > 0


def _ere(text: str) -> str:
    """A safe path or argument as a literal extended regular expression."""
    if not _SAFE_ARG.fullmatch(text):
        raise ValueError("unsafe argument")
    return text.replace(".", "[.]")


def _start_ticks(pid: str) -> str:
    """Shell: a process's start in clock ticks since boot (stat field 22)."""
    return f"sed 's/.*) //' {_PROC}/{pid}/stat | cut -d' ' -f20"


def _update_command(nonce: str) -> str:
    return "; ".join(
        [
            f"echo HAPANELD_UPDATE_BEGIN:{nonce}",
            "cat /proc/sys/kernel/random/boot_id || exit 1",
            f"hp_u=$(getprop {_UPDATE_PROPERTY}) || exit 1",
            "printf 'prop=%s\\n' \"$hp_u\"",
            f"printf 'main=%s\\n' \"$({_MAIN_COUNT})\"",
            f"printf 'log=%s\\n' \"$({_VERIFY_LOG})\"",
            f"printf 'top=%s\\n' \"$({_RESUMED})\"",
            f"if {_NO_CREDENTIAL}; then echo cred=none; else echo cred=set; fi",
            f"p=$({_PS}) || exit 1",
            f"s=$(printf '%s\\n' \"$p\" | grep -E '{_SCRIPT_ROW}')",
            "[ -z \"$s\" ] || printf '%s\\n' \"$s\" | sed 's/^/script=/'",
            # Each script's children, by their PPID column.
            "for i in $(printf '%s\\n' \"$s\" | sed -E 's/^ *([0-9]+) .*/\\1/'); "
            f'do printf \'start=%s:%s\\n\' "$i" "$({_start_ticks("$i")})"; '
            'printf \'%s\\n\' "$p" | grep -E "^ *[0-9]+ +$i " '
            "| sed 's/^/child=/'; done",
            f"echo HAPANELD_UPDATE_END:{nonce}:$?",
        ]
    )


def _update(lines: list[str]) -> _Update:
    if (
        len(lines) < 6
        or str(UUID(lines[0])) != lines[0]
        or not lines[1].startswith("prop=")
        or not re.fullmatch(r"main=\d+", lines[2])
        or not lines[3].startswith("log=")
        or not lines[4].startswith("top=")
        or lines[5] not in ("cred=none", "cred=set")
    ):
        raise ValueError("incomplete update observation")
    scripts: list[tuple[int, str, str]] = []
    children: list[tuple[int, str]] = []
    starts: dict[int, int] = {}
    for line in lines[6:]:
        kind, _, row = line.partition("=")
        if kind == "start":
            # An unreadable start leaves the script's logged file unknown.
            start = re.fullmatch(r"(\d+):(\d*)", row)
            if start is None:
                raise ValueError("invalid script start")
            if start[2]:
                starts[int(start[1])] = int(start[2])
            continue
        match = _ROW.fullmatch(row)
        if match is None or kind not in ("script", "child"):
            raise ValueError("invalid process row")
        if kind == "script":
            scripts.append((int(match[1]), match[4], match[5]))
        else:
            children.append((int(match[2]), match[5]))
    main = int(lines[2][5:]) > 0
    locked = lines[5] != "cred=none"
    if not scripts:
        phase = "starting" if lines[1][5:] else "ended"
        return _Update(lines[0], main, phase, None, None, lines[4], None, locked)
    pid, user, args = scripts[0]
    script = _SCRIPT.fullmatch(args)
    if user != "root" or script is None:
        raise ValueError("invalid update script")
    arg = script[1]
    path = None
    if arg is not None and arg.startswith("/"):
        # The stock script carries its file as its argument.
        path = arg
    elif arg == "1":
        # The odm script only logs it: a line from before this script
        # started belongs to an earlier attempt. Both times are on the
        # monotonic clock: the log in milliseconds, the start in ticks.
        verifying = _VERIFYING.search(lines[3])
        logged = re.match(r"log=\s*(\d+)\.(\d{3})\s", lines[3])
        began = starts.get(pid)
        if (
            verifying is not None
            and logged is not None
            and began is not None
            and int(logged[1]) * 1000 + int(logged[2]) >= began * 10
        ):
            path = verifying[1]
    if path is not None and (not _SAFE_PATH.fullmatch(path) or ".." in path.split("/")):
        path = None
    own = [child for parent, child in children if parent == pid]
    if any(child == "sleep 1" or _SIGNATURE_ACTION in child for child in own):
        phase = "waiting"
    elif own:
        phase = "applying"
    else:
        phase = "between"
    return _Update(lines[0], main, phase, pid, path, lines[4], arg, locked)


def _outcome(seen: _Update, now: _Update) -> str | None:
    """How the signature wait ``seen`` stands at ``now``; None: still waiting.

    Success only when the same script, in the same boot, has left its wait:
    applying, or "between" (no child), which counts only when two reads in a
    row see it, since a waiting script has no child between two `sleep 1`.
    """
    if (
        now.boot != seen.boot
        or now.pid != seen.pid
        or now.phase in ("ended", "starting")
    ):
        return "ended"
    if now.phase == "applying":
        return "success"
    if now.phase == "between":
        return "between"
    return None


@dataclass(frozen=True, slots=True)
class SessionObservation:
    """What the panel app states about itself over its session."""

    boot: str
    uptime: float
    home: str


def _session_observation(result: dict[str, Any]) -> SessionObservation:
    if set(result) != {"boot_id", "uptime", "home"}:
        raise ValueError("unexpected observation")
    boot, uptime, home = result["boot_id"], result["uptime"], result["home"]
    if not isinstance(boot, str) or str(UUID(boot)) != boot:
        raise ValueError("invalid boot id")
    if not isinstance(uptime, str) or not re.fullmatch(r"\d+\.\d+", uptime):
        raise ValueError("invalid uptime")
    if float(uptime) <= 0 or not isinstance(home, str) or len(home) > 255:
        raise ValueError("invalid observation")
    return SessionObservation(boot, float(uptime), home)


async def async_session_observation(
    hass: HomeAssistant, session: PanelSession
) -> SessionObservation | None:
    """The app's boot id, uptime and HOME over its session; None if unknown.

    Never ADB and never HTTP. A panel app too old for the request refuses it.
    """
    try:
        return await _async_observation(hass, session)
    except ObservationNotNow:
        return None


class ObservationNotNow(Exception):
    """The app answers ``recovery.observe`` but could not read itself just now."""


# Replies that mean "not now": the app's own read failed (its boot id or
# uptime), the request outlived its deadline, or the reply was unusable (as
# is an applied reply whose fields do not parse). An
# app too old for the request refuses it with ``unknown_command`` instead.
_OBSERVATION_NOT_NOW = frozenset({"failed", "expired", ERR_PANEL_UNAVAILABLE})


async def _async_observation(
    hass: HomeAssistant, session: PanelSession
) -> SessionObservation | None:
    """As ``async_session_observation``; a passing miss raises ObservationNotNow."""
    if not session_manages(session):
        return None
    try:
        return _session_observation(
            await async_manage(hass, session, MANAGE_RECOVERY_OBSERVE)
        )
    except HomeAssistantError as err:
        if err.translation_key in _OBSERVATION_NOT_NOW:
            raise ObservationNotNow from err
        return None
    except ValueError as err:
        # An applied reply missing or malforming its fields is unusable, not a
        # refusal: the same bounded retry as a failed read.
        raise ObservationNotNow from err


@dataclass(frozen=True, slots=True)
class _Context:
    entry: ConfigEntry
    did: str
    address: str
    # None for a watch resumed after Home Assistant restarted.
    session: PanelSession | None
    package: str
    # Only Wall Display X2i uses ordinary own-HOME recovery; other V2 models
    # recover solely when 2.8.6+ firmware keeps Stargate as HOME.
    own_home_recovery: bool = True


@dataclass(frozen=True, slots=True)
class _Witness:
    context: _Context
    boot: str
    uptime: float
    home: str


def _observation(nonce: str, package: str, *, logs: bool = False) -> str:
    # All package/component inputs come from the accepted identity catalogue.
    commands = [
        f"echo HAPANELD_RECOVERY_BEGIN:{nonce}",
        "cat /proc/sys/kernel/random/boot_id || exit 1",
        "cut -d' ' -f1 /proc/uptime || exit 1",
        HOME_QUERY,
        f'hp_pid=$(pidof {_VENDOR}); echo "${{hp_pid:-0}}"',
        f"dumpsys package {package} | grep '^ *User 0:.* installed=true'",
    ]
    if logs:
        # Retain all process reassignments, including other packages, to reject
        # recycled actor PIDs. Missing history at the arm cursor refuses recovery.
        commands.append(_UPDATE_PROBE)
        commands.extend(SHELLY_HOME_LOCKDOWN_PROBE)
        commands.append(
            "logcat -d -v monotonic -s ActivityManager:I "
            "| grep -E 'Start proc |Force stopping |"
            "Process cloud.shelly.stargate .pid [0-9]+. has died' | tail -n 120"
        )
        commands.append("cut -d' ' -f1 /proc/uptime || exit 1")
    return "; ".join([*commands, f"echo HAPANELD_RECOVERY_END:{nonce}:$?"])


def _homes(package: str) -> set[str]:
    return {
        home
        for launch in LAUNCH_COMPONENTS[package]
        for home in EQUIVALENT_HOME_COMPONENTS[launch]
    }


def _dashboard_component(package: str) -> str:
    return HOME_COMPONENTS[LAUNCH_COMPONENTS[package][-1]]


def _is_vendor_home(home: str) -> bool:
    return (
        home.startswith(f"{_VENDOR}/")
        and adb._SERVICE_COMPONENT.fullmatch(home) is not None
    )


def _long_component(component: str) -> str:
    """``pkg/.Cls`` as ``pkg/pkg.Cls``, the form both readers may print."""
    package, _, name = component.partition("/")
    return f"{package}/{package}{name}" if name.startswith(".") else component


def _read(lines: list[str]) -> tuple[str, float, str, int, bool]:
    if len(lines) < 5 or str(UUID(lines[0])) != lines[0]:
        raise ValueError("incomplete vendor observation")
    uptime = float(lines[1])
    if not re.fullmatch(r"\d+\.\d+", lines[1]) or uptime <= 0:
        raise ValueError("invalid uptime")
    pid = int(lines[3])
    if pid < 0 or not re.fullmatch(r"\d+", lines[3]):
        raise ValueError("ambiguous vendor process")
    if not re.match(r"^\s*User 0:.*\binstalled=true\b", lines[4]):
        raise ValueError("missing installed package")
    stopped = re.findall(r"\bstopped=(true|false)\b", lines[4])
    if len(stopped) != 1:
        raise ValueError("unknown stopped state")
    return lines[0], uptime, lines[2], pid, stopped[0] == "true"


def _vendor_died(after: list[tuple[float, str]], pid: int) -> bool:
    """Whether ``pid`` next leaves the log as the vendor's process dying."""
    for _when, message in after:
        if (start := _START.match(message)) and int(start[1]) == pid:
            return False
        if (death := _VENDOR_DEATH.fullmatch(message)) and int(death[1]) == pid:
            return True
    return False


def _vendor_stop(
    lines: list[str], witness: _Witness, now: float, vendor_pid: int
) -> str | None:
    """The app's last stop when the vendor's process made it, else None.

    The history must reach back to the arm cursor, so every app process
    started since then has its start line. A stopping pid is the vendor's
    when the start since the cursor that last named it was the vendor's; or,
    started before the cursor, when the vendor's death names it with no start
    between, or when it is the vendor's running pid and no start since the
    cursor reused it. Any other actor, including a shell, is never the vendor.
    """
    entries: list[tuple[float, str]] = []
    previous = witness.uptime
    first = None
    for line in lines:
        match = _LOG_LINE.fullmatch(line)
        if match is None:
            return None
        when, message = float(match[1]), match[2]
        if first is None:
            first = when
        if when <= witness.uptime:
            continue
        if when < previous:
            return None
        previous = when
        entries.append((when, message))
    if first is None or first > witness.uptime:
        return None
    restarted = {int(start[1]) for _when, m in entries if (start := _START.match(m))}
    actors: dict[int, str] = {}
    if vendor_pid > 0 and vendor_pid not in restarted:
        actors[vendor_pid] = _VENDOR
    latest: tuple[float, str | None, str] | None = None
    for index, (when, message) in enumerate(entries):
        if start := _START.match(message):
            actors[int(start[1])] = start[2]
        if message.startswith(f"Force stopping {witness.context.package} "):
            actor = re.fullmatch(
                rf"Force stopping {re.escape(witness.context.package)} "
                r"appid=\d+ user=0: from pid (\d+)",
                message,
            )
            name = None
            if actor is not None:
                pid = int(actor[1])
                name = actors.get(pid)
                if name is None and _vendor_died(entries[index + 1 :], pid):
                    name = _VENDOR
            latest = (when, name, message)
    if (
        latest is not None
        and latest[1] == _VENDOR
        and 0 <= now - latest[0] <= _STOP_AGE_SECONDS
    ):
        return latest[2]
    return None


# Arming reads one session generation may try before it stays unarmed: a
# panel that cannot read its own boot id now is unlikely to on the next poll.
_ARM_ATTEMPTS = 3


class VendorRecovery:
    """The coordinator owns one witness and at most one bounded task."""

    def __init__(self, coordinator: HaPaneldDataUpdateCoordinator) -> None:
        self._coordinator = coordinator
        self._task: asyncio.Task[None] | None = None
        self._key: tuple[str, str, str, str] | None = None
        # The session generation whose arming read missed, and how often.
        self._arm_misses: tuple[tuple[str, str, str, str] | None, int] = (None, 0)
        self._witness: _Witness | None = None
        self._closed = False
        # The update watch outlives session churn: the app restarts mid-update.
        self._update_task: asyncio.Task[None] | None = None
        self._resume_task: asyncio.Task[None] | None = None
        self._attempts: dict[tuple[str, int | None], int] = {}
        # The persisted record of the watched attempt (P11), as last saved.
        self._record: dict[str, Any] | None = None

    def _current(self, context: _Context, *, connected: bool | None) -> bool:
        """Whether ``context`` still names this entry, address and panel.

        ``connected`` None leaves the session out: the update watch.
        """
        coordinator = self._coordinator
        entry = coordinator.hass.config_entries.async_get_entry(context.entry.entry_id)
        sessions = async_get_sessions(coordinator.hass)
        session = sessions.get(context.entry.entry_id)
        return (
            not self._closed
            and not coordinator.hass.is_stopping
            and entry is context.entry
            and entry.unique_id == context.did
            and entry.data[CONF_ADDRESS] == context.address
            and coordinator.client.address.stored_value == context.address
            and not coordinator.identity_mismatch
            and (
                connected is None
                or (
                    (session is context.session if connected else session is None)
                    and sessions.latest(context.entry.entry_id) is context.session
                )
            )
        )

    def observe(self, snapshot: PanelSnapshot | None) -> None:
        """Arm once for a healthy, identity-accepted Shelly session generation."""
        coordinator = self._coordinator
        if snapshot is None or snapshot.status is None or coordinator._entry_id is None:
            return
        device = snapshot.status.panel_assistant_device
        entry = coordinator.hass.config_entries.async_get_entry(coordinator._entry_id)
        session = async_get_sessions(coordinator.hass).get(coordinator._entry_id)
        health = snapshot.health
        if (
            device is None
            or device.manufacturer != "Shelly"
            or device.model not in _LOCKED_HOME_MODELS
            or entry is None
            or session is None
            or not session_manages(session)
            or not health.discovery_id
            or health.discovery_id != entry.unique_id
            or session.did != entry.unique_id
            or health.package is None
            or health.package not in LAUNCH_COMPONENTS
        ):
            return
        context = _Context(
            entry,
            health.discovery_id,
            entry.data[CONF_ADDRESS],
            session,
            health.package,
            own_home_recovery=device.model == _X2I_MODEL,
        )
        key = (context.did, context.address, session.token, context.package)
        if key == self._key or not self._current(context, connected=True):
            return
        self._key = key
        self._witness = None
        self._replace(self._arm(context))

    def changed(self) -> None:
        """Use a completed witness once, only after its actual session ends."""
        witness = self._witness
        if witness is not None and self._current(witness.context, connected=False):
            self._witness = None
            self._replace(self._recover(witness))
        elif self._coordinator.connected:
            self.observe(self._coordinator.data)

    def _replace(self, work: Coroutine[Any, Any, None]) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = self._coordinator.hass.async_create_task(
            work,
            "Shelly dashboard recovery",
            # A session opens before its hello is answered, and the app drops
            # what it is asked until then.
            eager_start=False,
        )

    def close(self) -> None:
        """Retire the entry before its session unload signal can trigger recovery."""
        self._closed = True
        self._witness = None
        if self._task is not None:
            self._task.cancel()
        if self._update_task is not None:
            self._update_task.cancel()
        if self._resume_task is not None:
            self._resume_task.cancel()
        # The persisted record stays: a restart resumes it.
        # Withdrawn after the cancel: a closed watch can no longer raise it.
        if self._coordinator._entry_id is not None:
            async_delete_update_issue(
                self._coordinator.hass, self._coordinator._entry_id
            )

    async def _arm(self, context: _Context) -> None:
        hass = self._coordinator.hass
        if context.session is None:
            return  # Only a resumed update watch has no session.
        # The app's own statement over its session: no ADB, no HTTP. An app too
        # old to answer leaves the watch unarmed.
        key = (context.did, context.address, context.session.token, context.package)
        try:
            async with asyncio.timeout(15):
                observed = await _async_observation(hass, context.session)
        except TimeoutError, ObservationNotNow:
            # Unanswered or not readable just now is not refused: a later poll
            # of this session tries again, a bounded number of times. An app
            # too old to answer refuses at once and stays unarmed.
            misses = self._arm_misses[1] + 1 if self._arm_misses[0] == key else 1
            self._arm_misses = (key, misses)
            _LOGGER.debug(
                "Shelly dashboard recovery could not be armed (%s of %s)",
                misses,
                _ARM_ATTEMPTS,
            )
            if self._key == key and misses < _ARM_ATTEMPTS:
                self._key = None
            return
        # Recovery compares this HOME with the one it reads over ADB.
        if (
            observed is not None
            and (context.own_home_recovery or _is_vendor_home(observed.home))
            and self._current(context, connected=True)
        ):
            self._witness = _Witness(
                context, observed.boot, observed.uptime, observed.home
            )

    async def _recover(self, witness: _Witness) -> None:
        coordinator = self._coordinator
        hass, context = coordinator.hass, witness.context
        entry_id = context.entry.entry_id
        claimed = False
        device = None
        try:
            async with asyncio.timeout(_RECOVERY_SECONDS):
                await asyncio.sleep(_GRACE_SECONDS)
                if not self._allowed(context) or not claim_panel_operation(
                    hass, entry_id
                ):
                    return
                claimed = True
                try:
                    await coordinator.client.async_get_health()
                    return  # Any answering app needs no navigation recovery.
                except CannotConnectError:
                    pass
                pinned = await async_pin_install_target(
                    hass, coordinator.client.address
                )
                manager = await async_get_install_job_manager(hass)
                if await manager.async_find_active(
                    context.address, pinned.pinned.stored_value
                ):
                    return
                credential = await async_get_durable_adb_credential(hass)
                await async_revalidate_install_target(hass, pinned)
                if not self._allowed(context):
                    return
                # One connection, as few shells as before the arm moved to the
                # session. Its identity is the boot id the app stated, checked
                # below before anything is sent; no serial is needed to connect.
                device = await adb._async_connect(
                    adb.AdbInstallTarget(pinned.pinned, "", "", "", 0),
                    credential.signer,
                    authorize=False,
                )
                if not self._allowed(context):
                    return
                nonce = token_hex(16)
                body = await adb._async_shell(
                    device,
                    _observation(nonce, context.package, logs=True),
                    read_timeout=2,
                )
                lines, status = adb._parse_single_section(
                    body, prefix="RECOVERY", nonce=nonce
                )
                if len(lines) < 9:
                    return
                # Monotonic log rendering can move slightly between logcat
                # invocations. Sample uptime after the scan, and compare the
                # final stop's message rather than its rendered timestamp.
                boot, now, home, vendor_pid, stopped = _read(
                    [lines[0], lines[-1], *lines[2:5]]
                )
                running = _update_running(lines[5])
                if running is None:
                    return  # The update state is unknown: never HOME.
                locked = parse_shelly_home_lockdown(lines[6:8])
                if running:
                    # A Shelly update stops the app on purpose: never HOME.
                    # The watch needs only this panel's identity; the stop,
                    # HOME and stopped state belong to the update now.
                    if status == 0 and boot == witness.boot and self._allowed(context):
                        # The HOME read over ADB, accepted as the recovery
                        # accepts it, is the one a later hand-back may act on.
                        hand_back_home: str | None = None
                        locked_match = False
                        if _long_component(home) == _long_component(witness.home):
                            if context.own_home_recovery and home in _homes(
                                context.package
                            ):
                                hand_back_home = home
                            elif _is_vendor_home(home) and locked:
                                hand_back_home = home
                                locked_match = True
                        if context.own_home_recovery or locked_match:
                            self._watch_update(context, boot, hand_back_home)
                    return
                if status == 0 and boot == witness.boot:
                    async_delete_update_issue(hass, entry_id)
                stop = _vendor_stop(lines[8:-1], witness, now, vendor_pid)
                # The boot id the app stated over its session binds this ADB
                # endpoint to the same physical panel in the same boot.
                if (
                    status != 0
                    or boot != witness.boot
                    or _long_component(home) != _long_component(witness.home)
                    or not stopped
                    or stop is None
                    or not self._allowed(context)
                ):
                    return
                locked_home = False
                if not (context.own_home_recovery and home in _homes(context.package)):
                    if not (_is_vendor_home(home) and locked):
                        return
                    locked_home = True
                fresh = await async_get_durable_adb_credential(hass)
                if (
                    fresh.generation_id != credential.generation_id
                    or await manager.async_find_active(
                        context.address, pinned.pinned.stored_value
                    )
                    or not self._allowed(context)
                ):
                    return
                action = (
                    f"am start -n {_dashboard_component(context.package)} >/dev/null"
                    if locked_home
                    else "input keyevent 3"
                )
                nonce = token_hex(16)
                # Repeat the mutable navigation guards in the shell that acts;
                # never repair the default or bypass an explicit Admin HOME.
                command = "; ".join(
                    [
                        f"echo HAPANELD_LAUNCH_BEGIN:{nonce}",
                        f"if {_NO_UPDATE} && "
                        f'[ "$({HOME_QUERY})" = {shlex.quote(home)} ] && '
                        f"dumpsys package {context.package} "
                        "| grep '^ *User 0:.* installed=true' "
                        "| grep -q ' stopped=true' && "
                        '[ "$(logcat -d -v monotonic -s ActivityManager:I '
                        f"| grep -F 'Force stopping {context.package} ' "
                        "| tail -n 1 | sed 's/^.*ActivityManager: //')\" = "
                        f"{shlex.quote(stop)} ]; "
                        f"then {action}; else false; fi",
                        f"echo HAPANELD_LAUNCH_END:{nonce}:$?",
                    ]
                )
                outcome = adb._parse_launch_outcome(
                    await adb._async_shell(device, command, read_timeout=2), nonce
                )
                if outcome is adb.LaunchOutcome.STARTED:
                    _LOGGER.info(
                        "Started dashboard on %s after Shelly stopped its app"
                        if locked_home
                        else "Sent HOME to %s after Shelly stopped its app",
                        context.entry.title,
                    )
                    await coordinator.async_request_refresh()
        except (
            AdbCredentialError,
            InstallJobError,
            InstallNetworkError,
            HaPaneldError,
            adb.InstallAdbError,
            adb._MalformedAdbResponse,
            adb._UnsafeAdbPacket,
            *adb._ADB_EXCEPTIONS,
            ValueError,
            TimeoutError,
        ):
            _LOGGER.debug("Shelly dashboard recovery was not completed")
        finally:
            try:
                await adb._async_close(device)
            finally:
                if claimed:
                    release_panel_operation(hass, entry_id)

    def _watch_update(
        self, context: _Context, boot: str, home: str | None, pid: int | None = None
    ) -> None:
        """Watch one update attempt; one watch at a time, untracked by Core."""
        if self._update_task is not None and not self._update_task.done():
            return
        self._update_task = self._coordinator.hass.async_create_background_task(
            self._update_watch(context, boot, home, pid), "Shelly update watch"
        )

    def resume(self) -> None:
        """Resume a persisted update attempt once the entry follows its session."""
        if self._coordinator._entry_id is None or self._closed:
            return
        self._resume_task = self._coordinator.hass.async_create_background_task(
            self._resume(self._coordinator._entry_id), "Shelly update resume"
        )

    def _store(self, entry_id: str) -> Store[dict[str, Any]]:
        return Store(
            self._coordinator.hass, _STORE_VERSION, f"{DOMAIN}.shelly_update.{entry_id}"
        )

    async def _resume(self, entry_id: str) -> None:
        hass = self._coordinator.hass
        record = await self._store(entry_id).async_load()
        if record is None:
            return
        entry = hass.config_entries.async_get_entry(entry_id)
        try:
            boot, did, address = record["boot"], record["did"], record["address"]
            package, home, pid = record["package"], record["home"], record["pid"]
            attempts, reason = record["attempts"], record["reason"]
            if (
                not isinstance(boot, str)
                or str(UUID(boot)) != boot
                or package not in LAUNCH_COMPONENTS
                or not (
                    home is None
                    or home in _homes(package)
                    or (isinstance(home, str) and _is_vendor_home(home))
                )
                or not (pid is None or (isinstance(pid, int) and pid > 0))
                or not isinstance(attempts, int)
                or not 0 <= attempts <= _UPDATE_ATTEMPTS
                or not (reason is None or reason in _REASON_KEYS)
            ):
                raise ValueError("invalid record")
        except KeyError, TypeError, ValueError:
            await self._clear(entry_id)
            return
        if (
            entry is None
            or entry.unique_id != did
            or entry.data[CONF_ADDRESS] != address
        ):
            await self._clear(entry_id)
            return
        context = _Context(entry, did, address, None, package)
        if not self._current(context, connected=None):
            return
        self._record = record
        if pid is not None:
            key = (boot, pid)
            self._attempts[key] = max(self._attempts.get(key, 0), attempts)
        if reason is not None and self._allowed(context, connected=None):
            _raise_update_issue(hass, entry, reason)
        # A different boot is seen by the watch's first read: it ends there.
        self._watch_update(context, boot, home, pid)

    async def _save(self, context: _Context, **changes: Any) -> None:
        record = {**(self._record or {}), **changes}
        if record != self._record:
            self._record = record
            await async_save_or_log(self._store(context.entry.entry_id), record)

    async def _clear(self, entry_id: str) -> None:
        self._record = None
        await self._store(entry_id).async_remove()

    async def _end(self, context: _Context) -> None:
        """The attempt is over: withdraw its Repair and forget its record."""
        async_delete_update_issue(self._coordinator.hass, context.entry.entry_id)
        await self._clear(context.entry.entry_id)

    async def _raise(self, context: _Context, reason: str) -> None:
        _raise_update_issue(self._coordinator.hass, context.entry, reason)
        await self._save(context, reason=reason)

    async def _update_watch(
        self, context: _Context, boot: str, home: str | None, pid: int | None
    ) -> None:
        hass = self._coordinator.hass
        registry = ir.async_get(hass)
        issue_id = update_issue_id(context.entry.entry_id)
        loop = asyncio.get_running_loop()
        started = loop.time()
        waiting: tuple[float, int | None] | None = None
        lost = 0
        # The script this watch has seen; a property alone is an update starting.
        script = pid
        if self._record is None or self._record.get("boot") != boot:
            self._record = None
            await self._save(
                context,
                did=context.did,
                address=context.address,
                package=context.package,
                boot=boot,
                home=home,
                pid=pid,
                attempts=0,
                reason=None,
            )
        while self._current(context, connected=None):
            seen = await self._read_update(context)
            lost = 0 if seen is not None else lost + 1
            if seen is not None and (
                seen.boot != boot
                or seen.phase == "ended"
                or (seen.phase == "starting" and script is not None)
            ):
                await self._end(context)
                if (
                    seen.boot == boot
                    and home is not None
                    and f" {context.package}/" not in seen.top
                ):
                    # Healthy updates end with the system starting
                    # the app by HOME; one left behind Stargate is
                    # handed back once, under the recovery's guards.
                    await self._hand_back(context, boot, home)
                await self._coordinator.async_request_refresh()
                return
            # The bound ends a watch, but never while its Repair stands and
            # the panel still answers: the script ending withdraws it then.
            if loop.time() >= started + _UPDATE_WATCH_SECONDS and (
                lost >= _UPDATE_LOST_READS
                or registry.async_get_issue(DOMAIN, issue_id) is None
            ):
                _LOGGER.debug("Shelly update watch reached its bound")
                await self._end(context)
                return
            if seen is not None and seen.pid is not None and seen.pid != script:
                script = seen.pid
                await self._save(
                    context,
                    pid=script,
                    attempts=self._attempts.get((boot, script), 0),
                )
            if seen is not None and seen.phase == "applying":
                waiting = None
                if (self._record or {}).get("reason") is not None or (
                    registry.async_get_issue(DOMAIN, issue_id) is not None
                ):
                    # The same script moved on: the stall it reported is over.
                    async_delete_update_issue(hass, context.entry.entry_id)
                    await self._save(context, reason=None)
            elif seen is not None and seen.phase == "waiting":
                # Only a contrary reading breaks the wait: a failed
                # read, or the gap between `sleep 1` children, does not.
                if waiting is None or waiting[1] != seen.pid:
                    waiting = (_monotonic(), seen.pid)
                if _monotonic() - waiting[0] >= _UPDATE_STUCK_SECONDS:
                    await self._stuck(context, seen)
            await asyncio.sleep(_UPDATE_POLL_SECONDS)

    async def _hand_back(self, context: _Context, boot: str, home: str) -> None:
        """Return to the dashboard once after the update, if it is not in front."""
        hass = self._coordinator.hass
        entry_id = context.entry.entry_id
        if not self._allowed(context, connected=None) or not claim_panel_operation(
            hass, entry_id
        ):
            return
        try:
            locked_home = False
            if home not in _homes(context.package):
                if not _is_vendor_home(home):
                    return
                probe_nonce = token_hex(16)
                _probe_dispatched, probe_result = await self._adb(
                    context,
                    shelly_home_lockdown_command(probe_nonce),
                    "SHELLY_LOCKDOWN",
                    probe_nonce,
                    mutate=False,
                )
                if probe_result is None or probe_result[1] != 0:
                    return
                try:
                    if not parse_shelly_home_lockdown(probe_result[0]):
                        return
                except VendorResponseError:
                    return
                locked_home = True
            action = (
                f"am start -n {_dashboard_component(context.package)} >/dev/null"
                if locked_home
                else "input keyevent 3"
            )
            nonce = token_hex(16)
            # The shell repeats every navigation guard: the same boot, no
            # update running, the HOME the app stated, and the app not in front.
            command = "; ".join(
                [
                    f"echo HAPANELD_LAUNCH_BEGIN:{nonce}",
                    '[ "$(cat /proc/sys/kernel/random/boot_id)" = '
                    f"{shlex.quote(boot)} ] && {_NO_UPDATE} && "
                    f'[ "$({HOME_QUERY})" = {shlex.quote(home)} ] && '
                    f"{_RESUMED_READ} && "
                    f"! printf '%s\\n' \"$hp_t\" | grep -qF ' {context.package}/' "
                    f"&& {action}",
                    f"echo HAPANELD_LAUNCH_END:{nonce}:$?",
                ]
            )
            _dispatched, result = await self._adb(
                context, command, "LAUNCH", nonce, mutate=True
            )
            if result is not None and result[1] == 0:
                _LOGGER.info(
                    "Started dashboard on %s after its Shelly update ended"
                    if locked_home
                    else "Sent HOME to %s after its Shelly update ended",
                    context.entry.title,
                )
        finally:
            release_panel_operation(hass, entry_id)

    async def _stuck(self, context: _Context, seen: _Update) -> None:
        key = (seen.boot, seen.pid)
        attempts = self._attempts.get(key, 0)
        reason = None
        if attempts >= _UPDATE_ATTEMPTS:
            reason = "failed"
        elif seen.locked:
            reason = "locked"
        elif seen.path is None:
            reason = "unknown_file"
        if reason is not None:
            if self._allowed(context, connected=None):
                await self._raise(context, reason)
            return
        outcome = await self._attempt(context, seen, attempts)
        if outcome == "success":
            _LOGGER.info(
                "Restarted the stalled Shelly update check on %s",
                context.entry.title,
            )
            async_delete_update_issue(self._coordinator.hass, context.entry.entry_id)
            await self._save(context, reason=None)
        elif outcome == "ended":
            _LOGGER.info(
                "The stalled Shelly update on %s ended without a signature outcome",
                context.entry.title,
            )
        elif (
            outcome == "failed"
            and attempts + 1 >= _UPDATE_ATTEMPTS
            and self._allowed(context, connected=None)
        ):
            await self._raise(context, "failed")

    async def _attempt(
        self, context: _Context, seen: _Update, attempts: int
    ) -> str | None:
        """Start MainActivity if absent, settle, send the check again.

        "success" when the same script left its wait, "ended" when it or the
        boot ended first, "failed" when neither followed a send, and None
        when nothing was sent. The attempt is counted and persisted before
        anything is sent, and given back only when nothing was.
        """
        hass = self._coordinator.hass
        entry_id = context.entry.entry_id
        if not self._allowed(context, connected=None) or not claim_panel_operation(
            hass, entry_id
        ):
            return None
        key = (seen.boot, seen.pid)
        sent = False

        async def act(
            action: str, *, absent: bool = False, present: bool = False
        ) -> bool:
            nonlocal sent
            self._attempts[key] = attempts + 1
            await self._save(context, attempts=attempts + 1)
            if await self._stargate(
                context, seen, action, absent=absent, present=present
            ):
                sent = True
                return True
            return False

        try:
            outcome = await self._attempt_steps(context, seen, act)
        finally:
            release_panel_operation(hass, entry_id)
        if not sent:
            self._attempts[key] = attempts
            await self._save(context, attempts=attempts)
            return None
        return outcome

    async def _attempt_steps(
        self,
        context: _Context,
        seen: _Update,
        act: Callable[..., Coroutine[Any, Any, bool]],
    ) -> str | None:
        loop = asyncio.get_running_loop()
        started = False
        if not seen.main:
            if not await act(f"am start -n {_STARGATE_MAIN}", absent=True):
                return None
            started = True
            deadline = loop.time() + _ACTIVITY_WAIT_SECONDS
            while True:
                await asyncio.sleep(_STEP_POLL_SECONDS)
                now = await self._read_update(context)
                if now is not None and now.main:
                    break
                if loop.time() >= deadline:
                    return "failed"
            # Stargate registers the receiver in MainActivity.onCreate.
            await asyncio.sleep(_SETTLE_SECONDS)
        now = await self._read_update(context)
        if now is None:
            return "failed" if started else None
        moved = _outcome(seen, now)
        if moved == "ended" or now.phase == "applying":
            # It moved on before the send: credit the start, if any.
            return (moved or "success") if started else None
        if not now.main or not await act(
            f"am broadcast -a {_SIGNATURE_ACTION} "
            f"-e file {shlex.quote(seen.path or '')}",
            present=True,
        ):
            return "failed" if started else None
        deadline = loop.time() + _CONFIRM_SECONDS
        between = False
        while loop.time() < deadline:
            await asyncio.sleep(_STEP_POLL_SECONDS)
            now = await self._read_update(context)
            if now is None:
                continue  # A lost read neither confirms nor breaks a gap.
            moved = _outcome(seen, now)
            if moved == "between" and between:
                return "success"
            between = moved == "between"
            if moved is not None and not between:
                return moved
        return "failed"

    async def _read_update(self, context: _Context) -> _Update | None:
        nonce = token_hex(16)
        _dispatched, result = await self._adb(
            context, _update_command(nonce), "UPDATE", nonce, mutate=False
        )
        if result is None or result[1] != 0:
            return None
        try:
            return _update(result[0])
        except ValueError:
            return None

    async def _stargate(
        self,
        context: _Context,
        seen: _Update,
        action: str,
        *,
        absent: bool = False,
        present: bool = False,
    ) -> bool:
        """Run one vendor action while the same stalled script still waits.

        False only when nothing was sent: refused before the shell, or by its
        guard. A shell that was sent but gave no usable answer may have acted,
        so it counts as sent.
        """
        if seen.pid is None or seen.arg is None or seen.path is None:
            return False
        try:
            arg, path = _ere(seen.arg), _ere(seen.path)
        except ValueError:
            return False
        pid = seen.pid
        rows = "printf '%s\\n' \"$hp_p\""
        wait = (
            rf"^ *[0-9]+ +{pid} +[0-9:-]+ +root +(sleep 1|(sh )?(/[^ ]*/)?am "
            rf"broadcast -a {_ere(_SIGNATURE_ACTION)} -e file [^ ]+) *$"
        )
        # The same boot, no screen lock, the same script with the same
        # argument, and only its signature wait as its child: `sleep 1` or
        # the broadcast. A child that is anything else is the update applying.
        checks = [
            f'[ "$(cat /proc/sys/kernel/random/boot_id)" = {shlex.quote(seen.boot)} ]',
            _NO_CREDENTIAL,
            f"hp_p=$({_PS})",
            f"{rows} | grep -qE '^ *{pid} +[0-9]+ +[0-9:-]+ +root +"
            rf"sh (/[^ ]*/)?check_stargate_update\.sh {arg} *$'",
            f"hp_c=$({rows} | grep -E '^ *[0-9]+ +{pid} ')",
            f"! printf '%s\\n' \"$hp_c\" | grep -qvE '{wait}'",
        ]
        if seen.arg != seen.path:
            # The odm script's file is the one its latest log line names,
            # logged after this script started (monotonic clock both).
            checks += [
                f"hp_s=$({_start_ticks(str(pid))})",
                '[ -n "$hp_s" ]',
                f"hp_v=$({_VERIFY_LOG})",
                "printf '%s\\n' \"$hp_v\" | "
                f"grep -qE 'signature of {path}([^A-Za-z0-9._/-]|$)'",
                "printf '%s\\n' \"$hp_v\" | "
                "awk -v s=\"$hp_s\" 'NR == 1 {ok = $1 * 100 >= s} END {exit !ok}'",
            ]
        if absent or present:
            # A failed dump refuses either way. Stargate's receiver lives
            # only while MainActivity does.
            checks.append("hp_a=$(dumpsys activity activities)")
            if present:
                checks.append(_MAIN_LISTED)
            else:
                # Absent only from a dump that lists an activity stack at all.
                checks.append("printf '%s\\n' \"$hp_a\" | grep -qF 'Hist #'")
                checks.append(f"! {_MAIN_LISTED}")
        nonce = token_hex(16)
        command = "; ".join(
            [
                f"echo HAPANELD_STARGATE_BEGIN:{nonce}",
                f"if {' && '.join(checks)}; then {action}; "
                f"else (exit {_GUARD_REFUSED}); fi",
                f"echo HAPANELD_STARGATE_END:{nonce}:$?",
            ]
        )
        dispatched, result = await self._adb(
            context, command, "STARGATE", nonce, mutate=True
        )
        return dispatched and (result is None or result[1] != _GUARD_REFUSED)

    async def _adb(
        self, context: _Context, command: str, prefix: str, nonce: str, *, mutate: bool
    ) -> tuple[bool, tuple[list[str], int] | None]:
        """One connection, one shell: whether it was sent, and its answer.

        This X2i can stall a second shell on one connection during an update,
        so every read reconnects.
        """
        coordinator = self._coordinator
        hass = coordinator.hass

        def allowed() -> bool:
            if mutate:
                return self._allowed(context, connected=None)
            return self._current(context, connected=None)

        device = None
        dispatched = False
        # An action's shell may wait on `am`, which waits for the receiver:
        # give it the confirm bound the check is allowed to take.
        read = _CONFIRM_SECONDS if mutate else _SHELL_READ_SECONDS
        try:
            async with asyncio.timeout(_UPDATE_READ_SECONDS + read):
                if not allowed():
                    return False, None
                pinned = await async_pin_install_target(
                    hass, coordinator.client.address
                )
                manager = await async_get_install_job_manager(hass)
                credential = await async_get_durable_adb_credential(hass)
                await async_revalidate_install_target(hass, pinned)
                if not allowed() or (
                    mutate
                    and await manager.async_find_active(
                        context.address, pinned.pinned.stored_value
                    )
                ):
                    return False, None
                device = await adb._async_connect(
                    adb.AdbInstallTarget(pinned.pinned, "", "", "", 0),
                    credential.signer,
                    authorize=False,
                )
                if mutate:
                    fresh = await async_get_durable_adb_credential(hass)
                    if fresh.generation_id != credential.generation_id or (
                        await manager.async_find_active(
                            context.address, pinned.pinned.stored_value
                        )
                    ):
                        return False, None
                if not allowed():
                    return False, None
                dispatched = True
                body = await adb._async_shell(device, command, read_timeout=read)
                return True, adb._parse_single_section(body, prefix=prefix, nonce=nonce)
        except _ADB_FAILURES:
            _LOGGER.debug("Shelly update watch could not reach the panel")
            return dispatched, None
        finally:
            await adb._async_close(device)

    def _allowed(self, context: _Context, *, connected: bool | None = False) -> bool:
        runtime = getattr(context.entry, "runtime_data", None)
        update = getattr(getattr(runtime, "update_coordinator", None), "data", None)
        operation = getattr(update, "operation", None)
        return (
            self._current(context, connected=connected)
            and self._coordinator.restart_notice is None
            and not (operation is not None and operation.running)
        )
