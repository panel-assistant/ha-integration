"""Shelly recovery through the coordinator's real session-change callback."""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import shlex
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from adb_shell.auth.sign_pythonrsa import PythonRSASigner
from adb_shell.exceptions import DeviceAuthError
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import adb_protocol, vendor_recovery
from custom_components.panel_assistant.adb_credentials import AdbCredential
from custom_components.panel_assistant.client import (
    HaPaneldClient,
    PanelHealth,
    normalize_address,
)
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.panel_operations import (
    claim_panel_operation,
    panel_operation_active,
    release_panel_operation,
)
from custom_components.panel_assistant.runtime import PanelSnapshot
from custom_components.panel_assistant.status import PanelDevice, PanelStatus
from custom_components.panel_assistant.transport_sessions import (
    PanelSession,
    async_get_sessions,
)

from .install_adb_fakes import _identity_root_output, _single_output

DID = "d" * 64
PACKAGE = "io.panelassistant.android"
HOME = f"{PACKAGE}/.DashboardActivity"
BOOT = "fb44645c-76bf-4550-a94e-b510ef9e8c67"

# Shelly firmware update rows from the bench X2i (2026-12-04), verbatim from
# `ps -A -o PID,PPID,ETIME,USER,ARGS`, whose header says ELAPSED.
PS_HEADER = "   PID   PPID     ELAPSED USER         ARGS                       "
STARGATE_ROW = " 17148    296  9-18:17:05 system       cloud.shelly.stargate"
UPDATE_ZIP = "/data/stargate_update/work/update.zip"
# A healthy signature wait: the security package's odm script (argv `1`) with
# its broadcast child and Stargate alive.
ODM_WAIT = [
    STARGATE_ROW,
    " 16524      1       00:01 root         sh /system/bin/check_stargate_update.sh 1",
    " 16557  16524       00:00 root         sh /system/bin/am broadcast -a "
    f"cloud.shelly.intent.action.CHECK_FILE_SIGNATURE -e file {UPDATE_ZIP}",
]
ODM_APPLY = [
    STARGATE_ROW,
    " 16524      1       00:04 root         sh /system/bin/check_stargate_update.sh 1",
    " 16586  16524       00:01 root         unzip -d "
    f"/data/stargate_update/work/extract {UPDATE_ZIP}",
]
# The longest apply phase compiles Stargate while Stargate is gone.
ODM_COMPILE = [
    " 16524      1       02:51 root         sh /system/bin/check_stargate_update.sh 1",
    " 18101  16524       01:10 root         cmd package compile -f -m speed "
    "cloud.shelly.stargate",
]
# Between two `sleep 1` children the script has no child at all.
ODM_GAP = [
    "  8690      1       00:06 root         sh /system/bin/check_stargate_update.sh 1",
]
# Stall run 2: the script loops on `sleep 1` with no receiver.
ODM_STALL = [
    "  8690      1       00:05 root         sh /system/bin/check_stargate_update.sh 1",
    "  8900   8690       00:01 root         sleep 1",
]
# The stock script (2026-11-14) carries the zip as its argument.
STOCK_STALL = [
    STARGATE_ROW,
    "  7311      1     2-03:14 root         sh /system/bin/check_stargate_update.sh "
    "/cache/update.zip",
    "  9902   7311       00:00 root         sleep 1",
]
# The panel's clock at the stall-run-2 sample, and at the healthy window's.
STALL_EPOCH = 1796417335
WINDOW_EPOCH = 1796412222
# The odm script's log line, as `logcat -v monotonic` renders it (seconds
# since boot); the fixture keeps the sample clock on the same scale. Stall run
# 2 logged it 2.3 s before the sample at STALL_EPOCH.
VERIFY_LOG = (
    "1796417332.709  8691  8691 E ShellyWallDisplay: "
    f"Verifying whole-file signature of {UPDATE_ZIP}\u2026"
)
# The healthy window's line, 19:23:43.146 against its sample at WINDOW_EPOCH.
VERIFY_LOG_WINDOW = (
    "1796412220.589 16551 16551 E ShellyWallDisplay: "
    f"Verifying whole-file signature of {UPDATE_ZIP}\u2026"
)
# The same line from an earlier attempt, five minutes before this script.
VERIFY_LOG_STALE = (
    "1796417030.112  7001  7001 E ShellyWallDisplay: "
    f"Verifying whole-file signature of {UPDATE_ZIP}\u2026"
)
# `dumpsys lock_settings` on the bench X2i (Android 11, 2026-11-19).
LOCK_NONE = ["    SP Handle: 0", "    Quality: 0", "    CredentialType: None"]
LOCK_PIN = ["    SP Handle: 4f1c", "    Quality: 131072", "    CredentialType: Pin"]
HIST_STARGATE = (
    "      * Hist #0: ActivityRecord{12a36f4 u0 "
    "cloud.shelly.stargate/.activities.MainActivity t1013}"
)
SIGNATURE = "broadcast -a cloud.shelly.intent.action.CHECK_FILE_SIGNATURE -e file "


def vendor_recovery_etime(text: str) -> int:
    """Seconds in a toybox ETIME column: [[dd-]hh:]mm:ss."""
    days, _, clock = text.rpartition("-")
    seconds = 0
    for part in clock.split(":"):
        seconds = seconds * 60 + int(part)
    return seconds + int(days or 0) * 86400


def applying(script: list[str]) -> list[str]:
    """The same script, now with an unzip child: it left its wait."""
    pid = script[0].split()[0]
    return [
        *script,
        f" 16586 {pid:>6}       00:01 root         unzip -d "
        f"/data/stargate_update/work/extract {UPDATE_ZIP}",
    ]


@pytest.fixture
async def panel(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Any:
    """A healthy configured panel and authenticated ADB, with real shell parsers."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Panel",
        data={CONF_ADDRESS: "192.168.1.23"},
        unique_id=DID,
    )
    entry.add_to_hass(hass)
    health = PanelHealth(
        "1.0.0", "panel", "1", "cfg", discovery_id=DID, package=PACKAGE, version_code=1
    )
    state = SimpleNamespace(
        online=True,
        stopped=False,
        home=HOME,
        boot=BOOT,
        now=100.0,
        vendor_pid=1371,
        serial="SERIAL-1",
        credential="host-key",
        authorized=True,
        commands=[],
        homes=0,
        logs=[
            "  90.000  475  500 I ActivityManager: "
            "Start proc 1371:cloud.shelly.stargate/1000 for broadcast {native}"
        ],
        block=None,
        drop_now=102.0,
        stop_time=101.0,
        active_install=False,
        reading=asyncio.Event(),
        final_home=None,
        final_stop=None,
        malformed=False,
        real_format=False,
        old_app=False,
        unanswered_observations=0,
        miss="timeout",
        after_stop=[],
        session_boot=None,
        session_home=None,
        # A Shelly update in progress: `ps` rows per watch observation, the
        # update property, Stargate's MainActivity, its log, and `am` calls.
        update_prop="",
        phases=[[]],
        phase=0,
        main_activity=True,
        vendor_log=[],
        am=[],
        am_seen=0,
        start_works=True,
        resend_resolves=True,
        observed_update=None,
        update_observations=0,
        garble_broadcast=False,
        after_start=None,
        resumed=HOME,
        epoch=STALL_EPOCH,
        lock_lines=list(LOCK_NONE),
        getprop_fails=False,
        ps_fails=False,
        # What an action shell sees, when it differs from the last reading.
        dispatch_rows=None,
        dispatch_log=None,
        lock_on_broadcast=False,
        # `dumpsys lock_settings` exit status, and users `pm list users` lists.
        lock_status=0,
        users=1,
        pm_status=0,
        # The script's start in clock ticks since boot, when a test fixes it;
        # otherwise derived from the sample clock and the row's ETIME.
        script_start=None,
        # Whether Stargate's MainActivity is listed when the broadcast runs.
        dispatch_main=None,
        # `dumpsys activity` exit status when the broadcast's shell runs.
        dispatch_activity_status=0,
        # `dumpsys activity` exit status when the hand-back's HOME shell runs.
        launch_activity_status=0,
        # What that dump prints instead of the activity stack, when set.
        launch_activity_lines=None,
        # What the dump prints when the start's shell runs, when set.
        start_activity_lines=None,
        # What a re-send that Stargate answers leads to: apply, exit, between,
        # or gap (the same wait, sampled between two `sleep 1` children).
        resend_outcome="apply",
        # Update reads whose answer is lost, one per observation.
        fail_reads=0,
        # Shelly device codename and Stargate versionName for lockdown probes.
        model="Wall Display X2i",
        device="Jenna",
        stargate_version="2.8.5",
        lockdown_fail=False,
        stall_second_shell=False,
        dashboard_starts=[],
    )

    def current_status() -> PanelStatus:
        return PanelStatus(
            0,
            0,
            panel_assistant_device=PanelDevice(
                manufacturer="Shelly", model=state.model
            ),
        )

    async def get_health(_client: HaPaneldClient) -> PanelHealth:
        if not state.online:
            raise CannotConnectError
        return health

    monkeypatch.setattr(HaPaneldClient, "async_get_health", get_health)
    monkeypatch.setattr(
        HaPaneldClient,
        "async_get_status",
        AsyncMock(side_effect=lambda *_args, **_kwargs: current_status()),
    )
    signer = object.__new__(PythonRSASigner)

    async def credential(_hass: HomeAssistant) -> AdbCredential:
        return AdbCredential(signer, state.credential)

    monkeypatch.setattr(vendor_recovery, "async_get_durable_adb_credential", credential)
    monkeypatch.setattr(vendor_recovery, "_GRACE_SECONDS", 0)
    proc = tmp_path / "proc"
    monkeypatch.setattr(vendor_recovery, "_PROC", str(proc), raising=False)
    observed: list[str] = []

    async def manage(
        _hass: HomeAssistant, _session: PanelSession, op: str, **_fields: Any
    ) -> dict[str, Any]:
        # What the panel app states about itself over its session.
        observed.append(op)
        if op == "recovery.observe" and state.unanswered_observations:
            state.unanswered_observations -= 1
            if state.miss in ("empty", "partial"):
                # Applied, but with no result or a field missing.
                return {} if state.miss == "empty" else {"boot_id": state.boot}
            if state.miss == "failed":
                # What the app replies when its boot id or uptime is unreadable.
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="failed"
                )
            raise TimeoutError
        if op != "recovery.observe" or state.old_app:
            raise HomeAssistantError("unknown_command")
        return {
            "boot_id": state.session_boot or state.boot,
            "uptime": f"{state.now:.2f}",
            "home": state.session_home or state.home,
        }

    monkeypatch.setattr(vendor_recovery, "async_manage", manage, raising=False)

    async def read_session(
        _coordinator: HaPaneldDataUpdateCoordinator, _session: PanelSession
    ) -> PanelSnapshot:
        # The coordinator's own reads over the managing session.
        if not state.online:
            raise UpdateFailed("offline")
        return PanelSnapshot(health, current_status(), None)

    monkeypatch.setattr(
        HaPaneldDataUpdateCoordinator, "_async_read_session", read_session
    )
    monkeypatch.setattr(
        vendor_recovery,
        "async_get_install_job_manager",
        AsyncMock(
            return_value=SimpleNamespace(
                async_find_active=AsyncMock(
                    side_effect=lambda *_args: (
                        object() if state.active_install else None
                    )
                )
            )
        ),
    )

    def rows() -> list[str]:
        return state.phases[min(state.phase, len(state.phases) - 1)]

    async def shell(
        command: str, *, advance: bool = False, dispatch: bool = False
    ) -> bytes:
        # Execute production observation/navigation programs against platform stubs.
        current = rows()
        vendor_log = state.vendor_log
        if dispatch:
            if state.dispatch_rows is not None:
                current = state.dispatch_rows
            if state.dispatch_log is not None:
                vendor_log = state.dispatch_log
            if state.lock_on_broadcast and "am broadcast" in command:
                state.lock_lines = list(LOCK_PIN)
        main_activity = state.main_activity
        activity_status = 0
        if dispatch and "am broadcast" in command:
            activity_status = state.dispatch_activity_status
        activity_lines = None
        if "HAPANELD_LAUNCH_BEGIN" in command:
            activity_status = state.launch_activity_status
            activity_lines = state.launch_activity_lines
        if dispatch and "am start" in command:
            activity_lines = state.start_activity_lines
        if dispatch and "am broadcast" in command and state.dispatch_main is not None:
            main_activity = state.dispatch_main
        # /proc/<pid>/stat for each update script: field 22 is its start in
        # clock ticks (100 a second) since boot, on the same clock as the
        # monotonic log line.
        for row in current:
            if "check_stargate_update" not in row:
                continue
            pid, _ppid, elapsed = row.split()[:3]
            start = state.script_start
            if start is None:
                age = vendor_recovery_etime(elapsed)
                start = round((state.epoch - age - 0.5) * 100)
            stat = tmp_path / "proc" / pid / "stat"
            stat.parent.mkdir(parents=True, exist_ok=True)
            fields = ["S", "1", pid, "0", "0", "-1", *["0"] * 13, "1", "0"]
            stat.write_text(
                f"{pid} (sh) "
                + " ".join([*fields[:19], str(start), *fields[19:]])
                + "\n"
            )
        if advance:
            state.phase += 1
            state.update_observations += 1
        bins = tmp_path / "bin"
        bins.mkdir(exist_ok=True)
        effects = tmp_path / "home-effects"
        am_effects = tmp_path / "am-effects"
        users = (
            [
                "    User 0: ceDataInode=1957 installed=true hidden=false "
                "suspended=false distractionFlags=0 stopped=false notLaunched=false "
                "enabled=0 instant=false virtual=false",
                "    User 0:",
                "  User 0:",
            ]
            if state.real_format
            else ["  User 0: installed=true stopped=false"]
        )
        users = [
            line.replace("stopped=false", "stopped=" + str(state.stopped).lower())
            for line in users
        ]
        version_line = (
            f"echo {shlex.quote(f'    versionName={state.stargate_version}')}"
            if state.stargate_version is not None
            else ":"
        )
        scripts = {
            "cat": "echo " + shlex.quote(state.boot),
            "cut": 'case "$*" in */proc/uptime*) echo '
            + str(state.now)
            + ';; *) exec /usr/bin/cut "$@";; esac',
            "pm": "printf '%s\\n' Users:"
            + "".join(
                f" '\tUserInfo{{{user}:Owner:c13}} running'"
                for user in range(state.users)
            )
            + f"; exit {state.pm_status}",
            "pidof": "echo " + str(state.vendor_pid),
            "cmd": "printf '%s\\n' " + shlex.quote(state.final_home or state.home),
            "dumpsys": "case \"$1\" in lock_settings) printf '%s\\n' "
            + " ".join(shlex.quote(line) for line in state.lock_lines)
            + f"; exit {state.lock_status};; activity) printf '%s\\n' "
            + " ".join(
                shlex.quote(line)
                for line in (
                    activity_lines
                    if activity_lines is not None
                    else [
                        "    mResumedActivity: ActivityRecord{554c298 u0 "
                        f"{state.resumed} t1012}}",
                        f"      * Hist #0: ActivityRecord{{554c298 u0 {HOME} t1012}}",
                        *([HIST_STARGATE] if main_activity else []),
                    ]
                )
            )
            + f"; exit {activity_status}"
            + ';; package) if [ "$2" = cloud.shelly.stargate ]; then '
            + f"{version_line}; else printf '%s\\n' "
            + " ".join(shlex.quote(line) for line in users)
            + "; fi;; *) printf '%s\\n' "
            + " ".join(shlex.quote(line) for line in users)
            + ";; esac",
            "logcat": "case \"$*\" in *ShellyWallDisplay*) printf '%s\\n' "
            + " ".join(shlex.quote(line) for line in vendor_log)
            + ";; *) printf '%s\\n' "
            + " ".join(
                shlex.quote(line.replace("101.000", "101.087"))
                for line in [
                    *state.logs,
                    *([state.final_stop] if state.final_stop else []),
                ]
            )
            + ";; esac",
            "input": "echo HOME >> " + shlex.quote(str(effects)),
            "getprop": 'case "$1" in ro.product.device) '
            + (
                "exit 1"
                if state.device is None
                else f"printf '%s\\n' {shlex.quote(state.device)}"
            )
            + ";; cloud.shelly.update_arrived) "
            + (
                "exit 1"
                if state.getprop_fails
                else f"echo {shlex.quote(state.update_prop)}"
            )
            + ";; esac",
            # The panel's toybox `ps`, in the column set the evidence used.
            "ps": "exit 1"
            if state.ps_fails
            else "printf '%s\\n' "
            + " ".join(shlex.quote(line) for line in [PS_HEADER, *current]),
            "date": f"echo {state.epoch}",
            "am": 'echo "$*" >> '
            + shlex.quote(str(am_effects))
            + "; echo 'Broadcast completed: result=0'",
        }
        for name, script in scripts.items():
            path = bins / name
            path.write_text("#!/bin/sh\n" + script + "\n")
            path.chmod(0o700)

        async def shell() -> tuple[bytes, bytes]:
            process = await asyncio.create_subprocess_exec(
                "/bin/sh",
                "-c",
                command,
                env={**os.environ, "PATH": str(bins) + ":/usr/bin:/bin"},
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            return await process.communicate()

        # Start and reap each child in one task that a cancelled watch never
        # interrupts: on Python 3.14 a cancel while asyncio is still connecting
        # the pipes resolves the exit waiter twice (InvalidStateError at
        # teardown). The fake shells end on their own, so a cancelled watch
        # waits for its child and leaves none behind for the next test.
        run = asyncio.ensure_future(shell())
        try:
            output, error = await asyncio.shield(run)
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                await run
            raise
        assert not error
        state.homes = len(effects.read_text().splitlines()) if effects.exists() else 0
        if state.homes:
            state.stopped = False
            state.online = True
        sent = am_effects.read_text().splitlines() if am_effects.exists() else []
        for line in sent[state.am_seen :]:
            state.am.append((time.monotonic(), line))
            if line == f"start -n {PACKAGE}/{PACKAGE}.DashboardActivity":
                state.dashboard_starts.append(line)
                state.stopped = False
                state.online = True
            elif line.startswith("start ") and state.start_works:
                state.main_activity = True
                if state.after_start is not None:
                    state.after_start()
            elif (
                line.startswith("broadcast ")
                and state.main_activity
                and state.resend_resolves
            ):
                # Stargate answers. The same script moves on to apply, then
                # ends; or it exits; or its next sample falls between steps.
                script = [row for row in rows() if "check_stargate_update" in row]
                if state.resend_outcome == "exit":
                    state.phases, state.update_prop = [[]], ""
                elif state.resend_outcome == "between":
                    state.phases = [script, script, []]
                elif state.resend_outcome == "gap":
                    state.phases = [script, rows()] * 20
                else:
                    state.phases = [applying(script), []]
                state.phase = 0
        state.am_seen = len(sent)
        return output

    class Device:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            self._shells = 0

        async def connect(self, **kwargs: Any) -> bool:
            if not state.authorized:
                kwargs["auth_callback"](self)
                raise DeviceAuthError
            return True

        async def close(self) -> None:
            pass

        async def streaming_shell(self, command: str, **_kwargs: Any) -> Any:
            self._shells += 1
            state.commands.append(command)
            if state.stall_second_shell and self._shells >= 2:
                raise TimeoutError("second shell stalled on same connection")
            nonce = re.search(r"HAPANELD_\w+_BEGIN:([a-f0-9]{32})", command)[1]
            if "HAPANELD_POSTURE_BEGIN" in command:
                yield _identity_root_output(nonce, serial=state.serial)
            elif "HAPANELD_RECOVERY_BEGIN" in command:
                if state.block is not None and "logcat" in command:
                    state.reading.set()
                    await state.block.wait()
                if state.real_format:
                    yield await shell(command)
                    return
                lines = [
                    state.boot,
                    f"{state.now:.2f}",
                    state.home,
                    str(state.vendor_pid),
                    f"  User 0: installed=true stopped={str(state.stopped).lower()}",
                ]
                if "check_stargate_update" in command:
                    scripts = sum("check_stargate_update" in row for row in rows())
                    lines.append(
                        state.observed_update
                        or f"update=00:{scripts}:{state.update_prop}"
                    )
                if "stargate_version:" in command:
                    if state.lockdown_fail:
                        lines.extend(["garbage", "garbage"])
                    else:
                        lines.append(f"device:{state.device or ''}")
                        lines.append(f"stargate_version:{state.stargate_version or ''}")
                if "logcat" in command:
                    lines.extend(state.logs)
                    lines.append(f"{state.now:.2f}")
                yield _single_output(
                    "RECOVERY", nonce, [] if state.malformed else lines, 0
                )
            elif "HAPANELD_UPDATE_BEGIN" in command:
                if state.fail_reads:
                    state.fail_reads -= 1
                    state.update_observations += 1
                    yield b"garbled\n"
                    return
                yield await shell(command, advance=True)
            elif "HAPANELD_SHELLY_LOCKDOWN_BEGIN" in command:
                if state.lockdown_fail:
                    yield _single_output("SHELLY_LOCKDOWN", nonce, ["garbage"], 0)
                    return
                yield await shell(command)
            elif "HAPANELD_STARGATE_BEGIN" in command:
                output = await shell(command, dispatch=True)
                # The broadcast went out but its answer was lost.
                if state.garble_broadcast and "am broadcast" in command:
                    output = b"garbled\n"
                yield output
            else:
                assert "input keyevent 3" in command or "am start -n " in command
                yield await shell(command)

    monkeypatch.setattr(adb_protocol, "AdbDeviceAsync", Device)
    client = HaPaneldClient(MagicMock(), normalize_address(entry.data[CONF_ADDRESS]))
    coordinator = HaPaneldDataUpdateCoordinator(hass, client, entry.entry_id)
    entry.runtime_data = SimpleNamespace(
        coordinator=coordinator,
        update_coordinator=SimpleNamespace(data=SimpleNamespace(operation=None)),
    )
    connection = SimpleNamespace(
        subscriptions={}, send_message=MagicMock(), user=MagicMock()
    )
    session = PanelSession(
        entry.entry_id,
        DID,
        "session-one",
        connection,
        1,
        "user",
        "1.0.0",
        1,
        "c" * 64,
        frozenset({"management"}),
        {},
        dt_util.utcnow(),
    )
    stop = coordinator.async_follow_session()
    sessions = async_get_sessions(hass)
    sessions.open(session)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    async def shutdown(actor: int = 1371, *, vendor_exits: bool = False) -> None:
        state.online = False
        state.stopped = True
        state.now = state.drop_now
        state.logs.append(
            f"  {state.stop_time:.3f}  475  1207 I ActivityManager: "
            f"Force stopping {PACKAGE} appid=10115 user=0: from pid {actor}"
        )
        state.logs.extend(state.after_stop)
        if vendor_exits:
            # Stargate's shutdown hook force-stops the app, then the vendor
            # process exits (bench X2i log, 2026-11-13).
            state.vendor_pid = 0
            state.logs.append(
                f"  {state.stop_time + 0.2:.3f}  475  857 I ActivityManager: "
                f"Process cloud.shelly.stargate (pid {actor}) has died: fg  TOP "
            )
        sessions.close(sessions.get(entry.entry_id) or session, "test socket ended")
        await hass.async_block_till_done()

    rearm_count = 0

    async def rearm(
        home: str,
        *,
        device: str | None = "Jenna",
        stargate_version: str | None = "2.8.5",
        session_home: str | None = None,
        model: str | None = None,
    ) -> None:
        nonlocal rearm_count
        rearm_count += 1
        state.home = home
        state.session_home = session_home
        state.device = device
        state.stargate_version = stargate_version
        if model is not None:
            state.model = model
            coordinator._vendor_recovery._witness = None
            await coordinator.async_refresh()
        sessions.open(replace(session, token=f"session-rearm-{rearm_count}"))
        await hass.async_block_till_done()

    yield SimpleNamespace(
        state=state,
        coordinator=coordinator,
        entry=entry,
        session=session,
        sessions=sessions,
        shutdown=shutdown,
        rearm=rearm,
        stop=stop,
        health=health,
        observed=observed,
    )
    stop()
    sessions.clear_restart_notice(entry.entry_id)
    release_panel_operation(hass, entry.entry_id)
    await coordinator.async_shutdown()
    await hass.async_block_till_done()


@pytest.mark.parametrize("vendor_exits", [False, True])
async def test_vendor_shutdown_returns_home_once_and_health_answers(
    panel: Any, vendor_exits: bool
) -> None:
    # The stop is the vendor's whether its process still runs or the log
    # records it exiting, as Stargate's shutdown hook does.
    await panel.shutdown(vendor_exits=vendor_exits)
    assert panel.state.homes == 1
    assert panel.coordinator.reachable
    assert not panel.state.stopped
    assert not any(
        "pm grant" in c or "set-home-activity" in c or " install " in c
        for c in panel.state.commands
    )
    # Repeating state changes after the witness was consumed never sends HOME again.
    panel.sessions.close_entry(panel.entry.entry_id, "repeat")
    await panel.coordinator.async_refresh()
    assert panel.state.homes == 1


@pytest.mark.parametrize(
    "reason",
    [
        "settings",
        "wrong_home",
        "healthy",
        "address",
        "did",
        "unload",
        "restart",
        "operation",
        "busy",
        "no_adb",
        "boot",
        "old",
        "malformed",
        "old_logs",
        "first_install",
        "final_home",
        "final_settings_stop",
        "unknown_actor",
        "recycled_actor",
        "truncated",
        "vendor_gone_unlogged",
        "vendor_restarted",
        "recycled_vendor_pid",
        "recycled_then_died",
        "admin_home",
        "old_app",
        "session_home",
        "session_boot",
    ],
)
async def test_only_a_current_vendor_stop_is_recovered(
    panel: Any, hass: HomeAssistant, reason: str
) -> None:
    state = panel.state
    if reason == "wrong_home":
        state.home = f"{PACKAGE}/.AdminLauncherActivity"
    elif reason == "address":
        hass.config_entries.async_update_entry(
            panel.entry, data={CONF_ADDRESS: "192.168.1.24"}
        )
    elif reason == "did":
        hass.config_entries.async_update_entry(panel.entry, unique_id="e" * 64)
    elif reason == "credential":
        state.credential = "replacement"
    elif reason == "unload":
        panel.stop()
    elif reason == "restart":
        panel.sessions.set_restart_notice(panel.entry.entry_id, "app", "settings", 5000)
    elif reason == "operation":
        panel.entry.runtime_data.update_coordinator.data.operation = SimpleNamespace(
            running=True
        )
    elif reason == "busy":
        assert claim_panel_operation(hass, panel.entry.entry_id)
    elif reason == "no_adb":
        state.authorized = False
    elif reason == "boot":
        state.boot = "fb44645c-76bf-4550-a94e-b510ef9e8c68"
    elif reason == "truncated":
        state.logs = []
    elif reason == "recycled_actor":
        state.logs.append(
            "  100.500  475  500 I ActivityManager: "
            "Start proc 1371:com.android.settings/1000 for top {Settings}"
        )
    elif reason == "vendor_gone_unlogged":
        # The vendor's process is gone and nothing in the log names the actor.
        state.vendor_pid = 0
    elif reason == "vendor_restarted":
        # The running vendor's pid was started after the arm: the pid that
        # stopped the app is not proved to be the vendor's.
        state.logs.append(
            "  100.500  475  500 I ActivityManager: "
            "Start proc 1372:cloud.shelly.stargate/1000 for top {Stargate}"
        )
        state.vendor_pid = 1372
    elif reason == "recycled_vendor_pid":
        # A shell stopped the app, then a new vendor process took its pid: the
        # running vendor's pid says nothing about who stopped the app.
        state.after_stop = [
            "  101.500  475  500 I ActivityManager: "
            "Start proc 1234:cloud.shelly.stargate/1000 for top {Stargate}"
        ]
        state.vendor_pid = 1234
    elif reason == "recycled_then_died":
        # The vendor process that dies took the stopping pid after the stop.
        state.after_stop = [
            "  101.500  475  500 I ActivityManager: "
            "Start proc 1234:cloud.shelly.stargate/1000 for top {Stargate}",
            "  101.800  475  857 I ActivityManager: "
            "Process cloud.shelly.stargate (pid 1234) has died: fg  TOP ",
        ]
        state.vendor_pid = 0
    elif reason == "admin_home":
        # The app's Admin launcher holds HOME on both readings: never pressed.
        state.home = state.session_home = f"{PACKAGE}/.AdminLauncherActivity"
        panel.sessions.open(replace(panel.session, token="session-admin"))
        await hass.async_block_till_done()
    elif reason in {"old_app", "session_home", "session_boot"}:
        # The arm is the app's own statement over its session.
        state.old_app = reason == "old_app"
        if reason == "session_home":
            state.session_home = f"{PACKAGE}/.AdminLauncherActivity"
        if reason == "session_boot":
            state.session_boot = "fb44645c-76bf-4550-a94e-b510ef9e8c68"
        panel.sessions.open(replace(panel.session, token="session-rearmed"))
        await hass.async_block_till_done()
    elif reason == "malformed":
        state.malformed = True
    elif reason == "old":
        state.drop_now = 120.0
    elif reason == "old_logs":
        state.stop_time = 99.0
    elif reason == "first_install":
        state.active_install = True
    elif reason == "settings":
        state.logs.append(
            "  100.500  475  500 I ActivityManager: "
            "Start proc 1234:com.android.settings/1000 for top {Settings}"
        )
    elif reason == "final_home":
        state.final_home = f"{PACKAGE}/.AdminLauncherActivity"
    elif reason == "final_settings_stop":
        state.final_stop = (
            f"  102.000  475  1207 I ActivityManager: Force stopping {PACKAGE} "
            "appid=10115 user=0: from pid 1234"
        )
    if reason == "healthy":
        state.online = True
        panel.sessions.close(panel.session, "socket only")
        await hass.async_block_till_done()
    else:
        await panel.shutdown(
            actor=1234
            if reason
            in {
                "settings",
                "unknown_actor",
                "recycled_vendor_pid",
                "recycled_then_died",
            }
            else 1371
        )
    assert state.homes == 0


@pytest.mark.parametrize(
    "change", ["address", "did", "credential", "unload", "reconnect"]
)
async def test_state_change_during_adb_read_retires_navigation(
    panel: Any, hass: HomeAssistant, change: str
) -> None:
    state = panel.state
    state.block = asyncio.Event()
    state.online = False
    state.stopped = True
    state.now = 102.0
    state.logs.append(
        f"  101.000  475  1207 I ActivityManager: Force stopping {PACKAGE} "
        "appid=10115 user=0: from pid 1371"
    )
    panel.sessions.close(panel.session, "socket ended")
    await asyncio.wait_for(state.reading.wait(), 1)
    if change == "address":
        hass.config_entries.async_update_entry(
            panel.entry, data={CONF_ADDRESS: "192.168.1.24"}
        )
    elif change == "did":
        hass.config_entries.async_update_entry(panel.entry, unique_id="e" * 64)
    elif change == "credential":
        state.credential = "replacement"
    elif change == "unload":
        panel.stop()
    else:
        panel.sessions.open(replace(panel.session, token="session-two", closed_at=None))
    state.block.set()
    await hass.async_block_till_done()
    assert state.homes == 0


@pytest.mark.parametrize("vendor_exits", [False, True])
async def test_vendor_shutdown_with_real_android_user_sections_and_old_negative_log(
    panel: Any, vendor_exits: bool
) -> None:
    # Rootless Android 11 emits several User 0 headings, and historical logcat
    # records can become negative after the boot clock was corrected.
    panel.state.real_format = True
    panel.state.logs.insert(
        0,
        " -2851.244   475   500 I ActivityManager: "
        "Start proc 618:com.android.bluetooth/1002 for service "
        "{com.android.bluetooth/com.android.bluetooth.btservice.AdapterService}",
    )
    # Other processes' deaths are not read; the vendor's is.
    panel.state.logs.append(
        "  100.900   475   857 I ActivityManager: "
        "Process com.android.settings (pid 1300) has died: cch  CEM "
    )
    await panel.shutdown(vendor_exits=vendor_exits)
    assert panel.state.homes == 1
    assert panel.coordinator.reachable


# The real routes, captured before any fixture replaces them.
REAL_DEVICE = adb_protocol.AdbDeviceAsync


async def test_a_connected_shelly_panel_sees_no_adb_from_the_watch(
    panel: Any, hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Arming on each session and a day of polls open no ADB connection.

    Trapped at the TCP transport every ADB route uses. Only the recovery
    after the session ends, the stated exception, may connect.
    """
    from adb_shell.transport.tcp_transport_async import TcpTransportAsync

    attempts: list[tuple[str, int]] = []

    async def connect(self: Any, *_args: Any, **_kwargs: Any) -> None:
        attempts.append((self._host, self._port))
        raise OSError("trapped")

    monkeypatch.setattr(TcpTransportAsync, "connect", connect)
    monkeypatch.setattr(adb_protocol, "AdbDeviceAsync", REAL_DEVICE)
    for generation in range(3):
        panel.sessions.open(replace(panel.session, token=f"generation-{generation}"))
        await hass.async_block_till_done()
        for _ in range(96):
            panel.state.now += 900
            await panel.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert attempts == []
        assert panel.coordinator._vendor_recovery._witness is not None
    # The fixture's connect armed once, then each new session once.
    assert panel.observed == ["recovery.observe"] * 4
    await panel.shutdown()
    assert attempts == [("192.168.1.23", 5555)]
    assert panel.state.homes == 0


@pytest.mark.parametrize("miss", ["timeout", "failed", "empty", "partial"])
async def test_an_unanswered_arming_read_is_tried_again_on_the_next_poll(
    panel: Any, hass: HomeAssistant, miss: str
) -> None:
    """A session whose first observation missed still gets a witness, and recovers."""
    panel.state.miss = miss
    panel.state.unanswered_observations = 1
    panel.sessions.open(replace(panel.session, token="session-slow"))
    await hass.async_block_till_done()
    assert panel.coordinator._vendor_recovery._witness is None
    await panel.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert panel.coordinator._vendor_recovery._witness is not None
    # One missed read, one answered: the arm is retried once, not every poll.
    await panel.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert panel.observed == ["recovery.observe"] * 3
    await panel.shutdown()
    assert panel.state.homes == 1


async def test_a_reconnected_panel_is_asked_only_after_its_connection_is_answered(
    panel: Any, hass: HomeAssistant
) -> None:
    """The app drops what reaches it before that answer; no poll comes to retry."""
    panel.state.unanswered_observations = 1
    panel.sessions.open(replace(panel.session, token="session-back"))
    # The hello reply follows in the same step; the app answers from here on.
    panel.state.unanswered_observations = 0
    await hass.async_block_till_done()

    await panel.shutdown()

    assert panel.state.homes == 1


@pytest.mark.parametrize("miss", ["timeout", "failed", "empty", "partial"])
async def test_a_session_that_never_reads_itself_stops_asking(
    panel: Any, hass: HomeAssistant, miss: str
) -> None:
    """Three missed arming reads for one session, then it stays unarmed."""
    panel.state.miss = miss
    panel.state.unanswered_observations = 1000
    panel.sessions.open(replace(panel.session, token="session-unreadable"))
    await hass.async_block_till_done()
    for _ in range(6):
        await panel.coordinator.async_refresh()
        await hass.async_block_till_done()
    assert panel.coordinator._vendor_recovery._witness is None
    # The fixture's own arm, then three for the unreadable session.
    assert panel.observed == ["recovery.observe"] * 4


async def test_an_app_too_old_to_answer_is_asked_once_per_session(
    panel: Any, hass: HomeAssistant
) -> None:
    panel.state.old_app = True
    panel.sessions.open(replace(panel.session, token="session-old"))
    await hass.async_block_till_done()
    for _ in range(3):
        await panel.coordinator.async_refresh()
        await hass.async_block_till_done()
    assert panel.coordinator._vendor_recovery._witness is None
    assert panel.observed == ["recovery.observe"] * 2


# A Shelly firmware update in progress: never HOME, watch it, recover a stall.

STUCK_ISSUE = "shelly_update_stuck"


async def _until(check: Any) -> None:
    """Let the background watch run until ``check`` holds, for at most 10 s."""
    for _ in range(1000):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not reached")


def _sent(panel: Any) -> list[str]:
    return [line for _when, line in panel.state.am]


def _issue(hass: HomeAssistant, panel: Any) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(
        DOMAIN, f"{STUCK_ISSUE}_{panel.entry.entry_id}"
    )


@pytest.fixture
async def update(panel: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Fast bounds, a refresh counter, and an update that starts at the stop."""
    confirm_seconds = vendor_recovery._CONFIRM_SECONDS
    # Absent names are tolerated so that a missing watch fails on behaviour.
    for name, value in {
        "_UPDATE_POLL_SECONDS": 0.01,
        "_STEP_POLL_SECONDS": 0.01,
        "_SETTLE_SECONDS": 0.0,
        "_ACTIVITY_WAIT_SECONDS": 1.0,
        "_CONFIRM_SECONDS": 0.3,
    }.items():
        monkeypatch.setattr(vendor_recovery, name, value, raising=False)
    refreshes: list[None] = []
    original = panel.coordinator.async_request_refresh

    async def refresh() -> None:
        refreshes.append(None)
        await original()

    monkeypatch.setattr(panel.coordinator, "async_request_refresh", refresh)
    panel.state.update_prop = "1"
    yield SimpleNamespace(refreshes=refreshes, confirm_seconds=confirm_seconds)
    # Retire the background watch before the panel fixture's teardown.
    watch = panel.coordinator._vendor_recovery._update_task
    panel.stop()
    if watch is not None:
        with contextlib.suppress(asyncio.CancelledError):
            await watch


def _stuck_after(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    monkeypatch.setattr(
        vendor_recovery, "_UPDATE_STUCK_SECONDS", seconds, raising=False
    )


async def test_a_healthy_signature_wait_is_left_alone(
    panel: Any, update: Any, hass: HomeAssistant
) -> None:
    # The measured bound stands: one healthy wait sample is never stuck, so
    # nothing is sent although the zip is known.
    panel.state.epoch = WINDOW_EPOCH
    panel.state.vendor_log = [VERIFY_LOG_WINDOW]
    panel.state.phases = [ODM_WAIT, ODM_WAIT, ODM_APPLY, ODM_APPLY, []]
    await panel.shutdown()
    await _until(lambda: update.refreshes)
    assert _sent(panel) == []
    assert panel.state.homes == 0
    assert not any("input keyevent 3" in c for c in panel.state.commands)
    assert _issue(hass, panel) is None


async def test_the_apply_phase_is_left_alone(
    panel: Any, update: Any, monkeypatch: pytest.MonkeyPatch, hass: HomeAssistant
) -> None:
    # Children that are not the signature wait are the update applying,
    # however long, even with Stargate gone and a zero stuck bound.
    _stuck_after(monkeypatch, 0)
    panel.state.main_activity = False
    panel.state.vendor_log = [VERIFY_LOG]
    panel.state.phases = [ODM_APPLY, ODM_COMPILE, ODM_COMPILE, ODM_COMPILE, []]
    await panel.shutdown()
    await _until(lambda: update.refreshes)
    assert panel.state.update_observations >= 5
    assert _sent(panel) == []
    assert panel.state.homes == 0
    assert _issue(hass, panel) is None


async def test_the_end_of_the_update_refreshes_and_clears_the_repair(
    panel: Any, update: Any, hass: HomeAssistant
) -> None:
    ir.async_create_issue(
        hass,
        DOMAIN,
        f"{STUCK_ISSUE}_{panel.entry.entry_id}",
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=STUCK_ISSUE,
    )
    panel.state.phases = [ODM_APPLY, []]
    await panel.shutdown()
    await _until(lambda: update.refreshes)
    assert len(update.refreshes) == 1
    assert _issue(hass, panel) is None
    assert _sent(panel) == []
    # The watch has ended: no further observations.
    seen = panel.state.update_observations
    await asyncio.sleep(0.1)
    assert panel.state.update_observations == seen
    assert panel.state.homes == 0


@pytest.mark.parametrize(
    ("rows", "log", "path", "epoch"),
    [
        # The odm script's argv is `1`; the zip comes from its own log line.
        (ODM_STALL, [VERIFY_LOG], UPDATE_ZIP, STALL_EPOCH),
        # The stock script names the zip as its argument.
        (STOCK_STALL, [], "/cache/update.zip", STALL_EPOCH),
        # Its own argument wins over a logged path.
        (STOCK_STALL, [VERIFY_LOG], "/cache/update.zip", STALL_EPOCH),
        # Stalled while its broadcast child is still listed.
        (ODM_WAIT, [VERIFY_LOG_WINDOW], UPDATE_ZIP, WINDOW_EPOCH),
    ],
    ids=["odm", "stock", "stock_over_log", "broadcast_child"],
)
async def test_a_stall_with_stargate_shown_is_sent_the_check_again(
    panel: Any,
    update: Any,
    monkeypatch: pytest.MonkeyPatch,
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    rows: list[str],
    log: list[str],
    path: str,
    epoch: int,
) -> None:
    _stuck_after(monkeypatch, 0)
    panel.state.epoch = epoch
    panel.state.phases = [rows]
    panel.state.vendor_log = log
    with caplog.at_level("INFO", logger=vendor_recovery.__name__):
        await panel.shutdown()
        await _until(lambda: update.refreshes)
    # MainActivity is there, so its receiver is: the re-send alone.
    assert _sent(panel) == [SIGNATURE + path]
    assert _issue(hass, panel) is None
    infos = [
        r
        for r in caplog.records
        if r.name == vendor_recovery.__name__ and r.levelname == "INFO"
    ]
    assert len(infos) == 1 and "Shelly update" in infos[0].getMessage()
    assert panel.state.homes == 0


@pytest.mark.parametrize("reconnect", [False, True])
async def test_a_stall_without_stargate_starts_it_settles_and_sends_again(
    panel: Any,
    update: Any,
    monkeypatch: pytest.MonkeyPatch,
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    reconnect: bool,
) -> None:
    _stuck_after(monkeypatch, 0)
    monkeypatch.setattr(vendor_recovery, "_SETTLE_SECONDS", 0.2, raising=False)
    state = panel.state
    state.main_activity = False
    state.vendor_log = [VERIFY_LOG]
    state.phases = [ODM_COMPILE] if reconnect else [ODM_STALL]
    with caplog.at_level("INFO", logger=vendor_recovery.__name__):
        await panel.shutdown()
        if reconnect:
            # The app restarts mid-update: the watch does not need it gone.
            await _until(lambda: state.update_observations >= 1)
            panel.sessions.open(replace(panel.session, token="session-back"))
            await hass.async_block_till_done()
            state.phases, state.phase = [ODM_STALL], 0
        await _until(lambda: update.refreshes)
    sent = _sent(panel)
    assert sent == [
        "start -n cloud.shelly.stargate/.activities.MainActivity",
        SIGNATURE + UPDATE_ZIP,
    ]
    # Stargate's receiver registers in MainActivity.onCreate: settle first.
    assert state.am[1][0] - state.am[0][0] >= 0.2
    assert _issue(hass, panel) is None
    infos = [
        r
        for r in caplog.records
        if r.name == vendor_recovery.__name__ and r.levelname == "INFO"
    ]
    assert len(infos) == 1
    assert state.homes == 0


@pytest.mark.parametrize("full_disk", [False, True])
async def test_a_stall_that_never_answers_gets_two_attempts_then_a_repair(
    panel: Any,
    update: Any,
    monkeypatch: pytest.MonkeyPatch,
    hass: HomeAssistant,
    fill_disk: Callable[[str], None],
    full_disk: bool,
) -> None:
    _stuck_after(monkeypatch, 0)
    state = panel.state
    state.resend_resolves = False
    state.vendor_log = [VERIFY_LOG]
    state.phases = [ODM_STALL]
    if full_disk:
        fill_disk("panel_assistant.shelly_update")
    await panel.shutdown()
    await _until(lambda: _issue(hass, panel) is not None)
    issue = _issue(hass, panel)
    assert not issue.is_fixable
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.translation_key == STUCK_ISSUE
    assert issue.data == {"entry_id": panel.entry.entry_id}
    assert issue.learn_more_url
    # It keeps watching, without a third attempt.
    seen = state.update_observations
    await _until(lambda: state.update_observations >= seen + 20)
    assert _sent(panel) == [SIGNATURE + UPDATE_ZIP] * 2
    # A later observation with no script clears the Repair.
    state.phases, state.phase = [[]], 0
    await _until(lambda: update.refreshes)
    assert _issue(hass, panel) is None
    assert state.homes == 0


async def test_a_stall_with_no_known_zip_raises_the_repair_and_sends_nothing(
    panel: Any, update: Any, monkeypatch: pytest.MonkeyPatch, hass: HomeAssistant
) -> None:
    _stuck_after(monkeypatch, 0)
    panel.state.main_activity = False
    panel.state.phases = [ODM_STALL]
    await panel.shutdown()
    await _until(lambda: _issue(hass, panel) is not None)
    seen = panel.state.update_observations
    await _until(lambda: panel.state.update_observations >= seen + 10)
    assert _sent(panel) == []
    assert panel.state.homes == 0


@pytest.mark.parametrize("guard", ["observation", "shell_script", "shell_property"])
async def test_home_is_never_sent_while_an_update_runs(
    panel: Any, update: Any, hass: HomeAssistant, guard: str
) -> None:
    state = panel.state
    state.phases = [ODM_STALL]
    if guard == "shell_script":
        # The script starts after the observation: the HOME shell refuses.
        state.update_prop = ""
        state.observed_update = "update=00:0:"
    elif guard == "shell_property":
        state.phases = [[]]
        state.observed_update = "update=00:0:"
    await panel.shutdown()
    await hass.async_block_till_done()
    assert state.homes == 0
    if guard == "observation":
        # Refused in Python: no navigation command is even sent.
        assert not any("input keyevent 3" in c for c in state.commands)
        await _until(lambda: state.update_observations >= 1)
    else:
        assert any("input keyevent 3" in c for c in state.commands)


async def test_close_cancels_the_update_watch(
    panel: Any, update: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A long poll: only cancellation ends the watch at once.
    monkeypatch.setattr(vendor_recovery, "_UPDATE_POLL_SECONDS", 30.0)
    panel.state.phases = [ODM_STALL]
    await panel.shutdown()
    await _until(lambda: panel.state.update_observations >= 1)
    watch = panel.coordinator._vendor_recovery._update_task
    panel.stop()
    # Well inside the 30 s poll, so only the cancel can end it.
    await _until(watch.done)
    assert watch.cancelled()
    assert _sent(panel) == []


async def test_a_broadcast_whose_answer_is_lost_still_counts_as_an_attempt(
    panel: Any, update: Any, monkeypatch: pytest.MonkeyPatch, hass: HomeAssistant
) -> None:
    _stuck_after(monkeypatch, 0)
    state = panel.state
    state.resend_resolves = False
    state.garble_broadcast = True
    state.vendor_log = [VERIFY_LOG]
    state.phases = [ODM_STALL]
    await panel.shutdown()
    await _until(lambda: _issue(hass, panel) is not None)
    seen = state.update_observations
    await _until(lambda: state.update_observations >= seen + 20)
    assert _sent(panel) == [SIGNATURE + UPDATE_ZIP] * 2


@pytest.mark.parametrize(
    ("between", "sends"),
    [
        # A sample between `sleep 1` children keeps the wait going.
        (ODM_GAP, 1),
        # An apply sample ends it, so alternating never reaches the bound.
        (ODM_APPLY, 0),
    ],
    ids=["gap", "apply"],
)
async def test_only_a_contrary_sample_restarts_the_stuck_bound(
    panel: Any,
    update: Any,
    monkeypatch: pytest.MonkeyPatch,
    between: list[str],
    sends: int,
) -> None:
    state = panel.state
    # One second per sample: the bound is three unbroken wait samples.
    _stuck_after(monkeypatch, 3)
    monkeypatch.setattr(
        vendor_recovery, "_monotonic", lambda: float(state.update_observations)
    )
    state.vendor_log = [VERIFY_LOG]
    # Three wait samples, then the other, ten times, then the script ends.
    # Three in a row span two seconds, under the bound; the attempt's read
    # and its guarded shell need the wait samples after the one that is stuck.
    state.phases = [ODM_STALL, ODM_STALL, ODM_STALL, between] * 10 + [[]]
    await panel.shutdown()
    await _until(lambda: update.refreshes)
    assert len(_sent(panel)) == sends


async def test_an_operation_starting_mid_attempt_stops_the_send(
    panel: Any, update: Any, monkeypatch: pytest.MonkeyPatch, hass: HomeAssistant
) -> None:
    # Each action re-checks the guards: an update operation that starts after
    # MainActivity was started keeps the check from being sent.
    _stuck_after(monkeypatch, 0)
    state = panel.state
    state.main_activity = False
    state.vendor_log = [VERIFY_LOG]
    state.phases = [ODM_STALL]

    def operation() -> None:
        panel.entry.runtime_data.update_coordinator.data.operation = SimpleNamespace(
            running=True
        )

    state.after_start = operation
    await panel.shutdown()
    await _until(lambda: _sent(panel))
    seen = state.update_observations
    await _until(lambda: state.update_observations >= seen + 10)
    assert _sent(panel) == ["start -n cloud.shelly.stargate/.activities.MainActivity"]
    assert state.homes == 0


@pytest.mark.parametrize("guard", ["operation", "busy", "install", "address"])
async def test_the_watch_acts_only_while_the_panel_is_free(
    panel: Any,
    update: Any,
    monkeypatch: pytest.MonkeyPatch,
    hass: HomeAssistant,
    guard: str,
) -> None:
    _stuck_after(monkeypatch, 0)
    state = panel.state
    state.vendor_log = [VERIFY_LOG]
    state.phases = [ODM_APPLY]
    await panel.shutdown()
    await _until(lambda: state.update_observations >= 1)
    # Block after the handover, then let the script stall.
    runtime = panel.entry.runtime_data
    if guard == "operation":
        runtime.update_coordinator.data.operation = SimpleNamespace(running=True)
    elif guard == "busy":
        assert claim_panel_operation(hass, panel.entry.entry_id)
    elif guard == "install":
        state.active_install = True
    else:
        hass.config_entries.async_update_entry(
            panel.entry, data={CONF_ADDRESS: "192.168.1.24"}
        )
    state.phases, state.phase = [ODM_STALL], 0
    await asyncio.sleep(0.3)
    assert _sent(panel) == []
    assert _issue(hass, panel) is None
    if guard == "address":
        return
    # Released, the first attempt is still available.
    if guard == "operation":
        runtime.update_coordinator.data.operation = None
    elif guard == "busy":
        release_panel_operation(hass, panel.entry.entry_id)
    else:
        state.active_install = False
    await _until(lambda: update.refreshes)
    assert _sent(panel) == [SIGNATURE + UPDATE_ZIP]


@pytest.mark.parametrize(
    ("front", "prop", "dump_exit", "dump", "homes"),
    [
        # Stargate was left in front: the dashboard is handed back once.
        ("cloud.shelly.stargate/.activities.MainActivity", "", 0, None, 1),
        # The system already brought the app back, as healthy runs saw.
        (HOME, "", 0, None, 0),
        # The HOME shell repeats the update guard.
        ("cloud.shelly.stargate/.activities.MainActivity", "1", 0, None, 0),
        # The dump behind the foreground read failed: an unknown foreground
        # is not permission to interrupt the screen.
        ("cloud.shelly.stargate/.activities.MainActivity", "", 1, None, 0),
        # A Binder error that still exits 0 names no resumed activity.
        (
            "cloud.shelly.stargate/.activities.MainActivity",
            "",
            0,
            ["Can't find service: activity"],
            0,
        ),
    ],
    ids=[
        "stargate_in_front",
        "app_in_front",
        "property_still_set",
        "foreground_unreadable",
        "foreground_missing",
    ],
)
async def test_the_dashboard_is_handed_back_when_the_update_ends(
    panel: Any,
    update: Any,
    front: str,
    prop: str,
    dump_exit: int,
    dump: list[str] | None,
    homes: int,
) -> None:
    state = panel.state
    state.update_prop = prop
    state.resumed = front
    state.launch_activity_status = dump_exit
    state.launch_activity_lines = dump
    state.phases = [ODM_APPLY, []]
    await panel.shutdown()
    await _until(lambda: update.refreshes)
    await asyncio.sleep(0.05)
    assert state.homes == homes
    sent = sum("input keyevent 3" in c for c in state.commands)
    assert sent == (0 if front == HOME else 1)


async def test_the_watch_outlives_its_bound_while_the_repair_is_raised(
    panel: Any, update: Any, monkeypatch: pytest.MonkeyPatch, hass: HomeAssistant
) -> None:
    _stuck_after(monkeypatch, 0)
    monkeypatch.setattr(vendor_recovery, "_CONFIRM_SECONDS", 0.05)
    state = panel.state
    state.resend_resolves = False
    state.phases = [STOCK_STALL]
    await panel.shutdown()
    await _until(lambda: _issue(hass, panel) is not None)
    # Past the watch's bound, the stock script still waits.
    monkeypatch.setattr(vendor_recovery, "_UPDATE_WATCH_SECONDS", 0.0)
    seen = state.update_observations
    await _until(lambda: state.update_observations >= seen + 5)
    state.phases, state.phase = [[]], 0
    await _until(lambda: update.refreshes)
    assert _issue(hass, panel) is None


async def test_closing_withdraws_the_repair_and_a_late_poll_cannot_raise_it(
    panel: Any, update: Any, monkeypatch: pytest.MonkeyPatch, hass: HomeAssistant
) -> None:
    _stuck_after(monkeypatch, 0)
    panel.state.phases = [ODM_STALL]
    await panel.shutdown()
    await _until(lambda: _issue(hass, panel) is not None)
    panel.stop()
    await asyncio.sleep(0.1)
    assert _issue(hass, panel) is None


async def test_the_recovery_probe_counts_a_real_update_script_row(
    panel: Any, update: Any
) -> None:
    # The probe runs through the shell: a root script row alone, with the
    # property already cleared, keeps HOME from even being sent.
    state = panel.state
    state.real_format = True
    state.update_prop = ""
    state.phases = [ODM_STALL]
    await panel.shutdown()
    await _until(lambda: state.update_observations >= 1)
    assert not any("input keyevent 3" in c for c in state.commands)
    assert state.homes == 0


async def test_the_recovery_probe_sees_no_update_without_a_script_row(
    panel: Any, update: Any
) -> None:
    state = panel.state
    state.real_format = True
    state.update_prop = ""
    # Stargate and the app run; no update script does.
    state.phases = [[STARGATE_ROW]]
    await panel.shutdown()
    assert state.homes == 1
    assert state.update_observations == 0


# The rework: credential gate, live file, dispatch phase, HOME states,
# outcomes, ADB loss, the persisted record and per-reason Repairs.


@pytest.mark.parametrize("lock", [LOCK_PIN, []], ids=["pin", "unreadable"])
async def test_a_screen_lock_raises_the_locked_repair_and_sends_nothing(
    panel: Any,
    update: Any,
    monkeypatch: pytest.MonkeyPatch,
    hass: HomeAssistant,
    lock: list[str],
) -> None:
    # The stock updater can reboot on a tzdata change: never act on a panel
    # that a PIN would then strand. An unreadable answer counts as locked.
    _stuck_after(monkeypatch, 0)
    state = panel.state
    state.lock_lines = lock
    state.main_activity = False
    state.vendor_log = [VERIFY_LOG]
    state.phases = [ODM_STALL]
    await panel.shutdown()
    await _until(lambda: _issue(hass, panel) is not None)
    seen = state.update_observations
    await _until(lambda: state.update_observations >= seen + 10)
    assert _issue(hass, panel).translation_key == f"{STUCK_ISSUE}_locked"
    assert _sent(panel) == []


async def test_a_lock_set_just_before_the_send_stops_it_on_the_panel(
    panel: Any, update: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stuck_after(monkeypatch, 0)
    state = panel.state
    state.lock_on_broadcast = True
    state.vendor_log = [VERIFY_LOG]
    state.phases = [ODM_STALL]
    await panel.shutdown()
    await _until(lambda: state.update_observations >= 10)
    assert _sent(panel) == []


async def test_a_log_line_older_than_the_script_is_not_its_file(
    panel: Any, update: Any, monkeypatch: pytest.MonkeyPatch, hass: HomeAssistant
) -> None:
    _stuck_after(monkeypatch, 0)
    state = panel.state
    state.vendor_log = [VERIFY_LOG_STALE]
    state.phases = [ODM_STALL]
    await panel.shutdown()
    await _until(lambda: _issue(hass, panel) is not None)
    seen = state.update_observations
    await _until(lambda: state.update_observations >= seen + 10)
    assert _issue(hass, panel).translation_key == f"{STUCK_ISSUE}_unknown_file"
    assert _sent(panel) == []


@pytest.mark.parametrize("change", ["unzip_child", "other_file"])
async def test_the_send_is_refused_unless_the_live_script_still_waits_on_it(
    panel: Any, update: Any, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    # The last reading saw the wait; the panel, when the action runs, does not.
    _stuck_after(monkeypatch, 0)
    state = panel.state
    state.vendor_log = [VERIFY_LOG]
    state.phases = [ODM_STALL]
    if change == "unzip_child":
        state.dispatch_rows = applying(ODM_STALL[:1])
    else:
        state.dispatch_log = [
            VERIFY_LOG.replace(UPDATE_ZIP, "/data/stargate_update/work/other.zip")
        ]
    await panel.shutdown()
    await _until(lambda: state.update_observations >= 15)
    assert _sent(panel) == []


@pytest.mark.parametrize(
    "guard", ["path_property", "getprop_fails", "ps_fails", "probe_unknown"]
)
async def test_home_is_refused_while_the_update_state_is_unknown_or_starting(
    panel: Any, update: Any, hass: HomeAssistant, guard: str
) -> None:
    state = panel.state
    state.phases = [[]]
    if guard == "path_property":
        # The stock script's property names its file before the script runs.
        state.update_prop = "/cache/update.zip"
        state.observed_update = "update=00:0:"
    elif guard == "probe_unknown":
        # The recovery's own probe cannot read the property: no HOME at all.
        state.real_format = True
        state.update_prop = ""
        state.getprop_fails = True
    else:
        state.update_prop = ""
        state.observed_update = "update=00:0:"
        state.getprop_fails = guard == "getprop_fails"
        state.ps_fails = guard == "ps_fails"
    await panel.shutdown()
    await hass.async_block_till_done()
    assert state.homes == 0
    homes = sum("input keyevent 3" in c for c in state.commands)
    assert homes == (0 if guard == "probe_unknown" else 1)


async def test_a_property_without_a_script_is_an_update_starting(
    panel: Any, update: Any
) -> None:
    state = panel.state
    state.phases = [[], [], [], ODM_APPLY, []]
    await panel.shutdown()
    await _until(lambda: update.refreshes)
    # The watch ended only once a script came and went.
    assert state.update_observations == 5


async def test_an_update_that_never_starts_ends_at_the_bound(
    panel: Any, update: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = panel.state
    state.phases = [[]]
    await panel.shutdown()
    # Inside its bound the watch keeps reading an update that never starts.
    await _until(lambda: state.update_observations >= 5)
    watch = panel.coordinator._vendor_recovery._update_task
    assert not watch.done()
    monkeypatch.setattr(vendor_recovery, "_UPDATE_WATCH_SECONDS", 0.0)
    await _until(watch.done)
    assert update.refreshes == []
    assert not any("input keyevent 3" in c for c in state.commands)


@pytest.mark.parametrize(
    ("outcome", "message"),
    [
        ("exit", "ended without a signature outcome"),
        ("between", "Restarted the stalled Shelly update check"),
    ],
)
async def test_success_is_claimed_only_when_the_same_script_leaves_its_wait(
    panel: Any,
    update: Any,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    outcome: str,
    message: str,
) -> None:
    _stuck_after(monkeypatch, 0)
    state = panel.state
    # Two consecutive samples must fit in the confirmation window. Keep the
    # production budget here because the simulated panel runs real shell commands.
    monkeypatch.setattr(vendor_recovery, "_CONFIRM_SECONDS", update.confirm_seconds)
    state.resend_outcome = outcome
    state.vendor_log = [VERIFY_LOG]
    state.phases = [ODM_STALL]
    with caplog.at_level("INFO", logger=vendor_recovery.__name__):
        await panel.shutdown()
        await _until(lambda: update.refreshes)
    infos = [
        r.getMessage()
        for r in caplog.records
        if r.name == vendor_recovery.__name__ and r.levelname == "INFO"
    ]
    assert len(infos) == 1 and message in infos[0]
    assert _sent(panel) == [SIGNATURE + UPDATE_ZIP]


async def test_losing_adb_past_the_bound_ends_the_watch_and_its_repair(
    panel: Any, update: Any, monkeypatch: pytest.MonkeyPatch, hass: HomeAssistant
) -> None:
    _stuck_after(monkeypatch, 0)
    state = panel.state
    state.phases = [ODM_STALL]
    await panel.shutdown()
    await _until(lambda: _issue(hass, panel) is not None)
    monkeypatch.setattr(vendor_recovery, "_UPDATE_WATCH_SECONDS", 0.0)
    state.authorized = False
    watch = panel.coordinator._vendor_recovery._update_task
    await _until(watch.done)
    assert _issue(hass, panel) is None


async def test_a_restart_inside_an_attempt_resumes_its_watch_and_budget(
    panel: Any, update: Any, monkeypatch: pytest.MonkeyPatch, hass: HomeAssistant
) -> None:
    _stuck_after(monkeypatch, 0)
    monkeypatch.setattr(vendor_recovery, "_CONFIRM_SECONDS", 1.0)
    state = panel.state
    state.resend_resolves = False
    state.vendor_log = [VERIFY_LOG]
    state.phases = [ODM_STALL]
    await panel.shutdown()
    await _until(lambda: len(_sent(panel)) == 1)
    # Home Assistant restarts inside the first attempt's confirm window.
    watch = panel.coordinator._vendor_recovery._update_task
    panel.stop()
    with contextlib.suppress(asyncio.CancelledError):
        await watch
    await hass.async_block_till_done()
    restarted = HaPaneldDataUpdateCoordinator(
        hass, panel.coordinator.client, panel.entry.entry_id
    )
    stop = restarted.async_follow_session()
    try:
        await _until(lambda: _issue(hass, panel) is not None)
        # One attempt was left: exactly one more send, then the Repair.
        assert _sent(panel) == [SIGNATURE + UPDATE_ZIP] * 2
        assert _issue(hass, panel).translation_key == STUCK_ISSUE
        # The script ends: the record and the Repair go.
        state.phases, state.phase = [[]], 0
        state.update_prop = ""
        resumed = restarted._vendor_recovery._update_task
        await _until(resumed.done)
        assert _issue(hass, panel) is None
    finally:
        stop()
        await restarted.async_shutdown()
    # Nothing is left to resume.
    again = HaPaneldDataUpdateCoordinator(
        hass, panel.coordinator.client, panel.entry.entry_id
    )
    stop = again.async_follow_session()
    await asyncio.sleep(0.2)
    assert again._vendor_recovery._update_task is None
    stop()
    await again.async_shutdown()


async def test_one_gap_sample_after_a_send_is_not_success(
    panel: Any,
    update: Any,
    monkeypatch: pytest.MonkeyPatch,
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A waiting script has no child between two `sleep 1` children: one such
    # sample is the same wait, not the script leaving it.
    _stuck_after(monkeypatch, 0)
    state = panel.state
    state.resend_outcome = "gap"
    state.vendor_log = [VERIFY_LOG]
    state.phases = [ODM_STALL]
    with caplog.at_level("INFO", logger=vendor_recovery.__name__):
        await panel.shutdown()
        await _until(lambda: _issue(hass, panel) is not None)
    assert _issue(hass, panel).translation_key == STUCK_ISSUE
    assert _sent(panel) == [SIGNATURE + UPDATE_ZIP] * 2
    assert not [
        r
        for r in caplog.records
        if r.name == vendor_recovery.__name__ and r.levelname == "INFO"
    ]


async def test_a_read_lost_past_the_bound_keeps_the_repair(
    panel: Any, update: Any, monkeypatch: pytest.MonkeyPatch, hass: HomeAssistant
) -> None:
    # This X2i drops a shell now and then: two lost reads past the bound do
    # not withdraw a Repair while the script still waits.
    _stuck_after(monkeypatch, 0)
    state = panel.state
    state.phases = [ODM_STALL]
    await panel.shutdown()
    await _until(lambda: _issue(hass, panel) is not None)
    monkeypatch.setattr(vendor_recovery, "_UPDATE_WATCH_SECONDS", 0.0)
    state.fail_reads = 2
    seen = state.update_observations
    await _until(lambda: state.update_observations >= seen + 10)
    assert _issue(hass, panel) is not None
    assert not panel.coordinator._vendor_recovery._update_task.done()


def test_every_stuck_update_reason_has_english_words() -> None:
    """Each Repair reason shows its own English title and description."""
    import json

    strings = json.loads(
        (Path(vendor_recovery.__file__).parent / "strings.json").read_text(
            encoding="utf-8"
        )
    )
    keys = set(vendor_recovery._REASON_KEYS.values())
    assert len(keys) == len(vendor_recovery._REASON_KEYS)
    for key in keys:
        issue = strings["issues"][key]
        assert issue["title"].strip()
        assert issue["description"].strip()


# A lock read that fails closed, the receiver and the log line
# re-checked when the action runs, and a Repair cleared on apply.


@pytest.mark.parametrize("read", ["status", "partial", "users_status"])
async def test_a_failed_or_partial_lock_read_counts_as_a_lock(
    panel: Any,
    update: Any,
    monkeypatch: pytest.MonkeyPatch,
    hass: HomeAssistant,
    read: str,
) -> None:
    # A dump that failed, or that lists fewer credentials than users, can
    # still print `CredentialType: None`: neither proves the panel unlocked.
    _stuck_after(monkeypatch, 0)
    state = panel.state
    if read == "status":
        state.lock_status = 1
    elif read == "partial":
        state.users = 2
    else:
        # The user listing printed one user, then failed: it may be partial.
        state.pm_status = 1
    state.phases = [STOCK_STALL]
    await panel.shutdown()
    await _until(lambda: _issue(hass, panel) is not None)
    seen = state.update_observations
    await _until(lambda: state.update_observations >= seen + 10)
    assert _issue(hass, panel).translation_key == f"{STUCK_ISSUE}_locked"
    assert _sent(panel) == []


async def test_a_receiver_gone_by_the_send_is_not_sent_and_costs_no_attempt(
    panel: Any, update: Any, monkeypatch: pytest.MonkeyPatch, hass: HomeAssistant
) -> None:
    # The reading saw MainActivity; by the broadcast's own shell it is gone.
    _stuck_after(monkeypatch, 0)
    state = panel.state
    state.dispatch_main = False
    state.vendor_log = [VERIFY_LOG]
    state.phases = [ODM_STALL]
    await panel.shutdown()
    await _until(lambda: state.update_observations >= 30)
    assert not [line for line in _sent(panel) if line.startswith("broadcast ")]
    assert _issue(hass, panel) is None


@pytest.mark.parametrize("where", ["reading", "dispatch"])
async def test_a_log_line_from_before_the_script_start_is_never_sent(
    panel: Any,
    update: Any,
    monkeypatch: pytest.MonkeyPatch,
    hass: HomeAssistant,
    where: str,
) -> None:
    # The sample clock and ETIME would admit the line; the script's own start
    # in /proc, on the log's clock, says it came from an earlier attempt.
    _stuck_after(monkeypatch, 0)
    state = panel.state
    state.vendor_log = [VERIFY_LOG]
    state.phases = [ODM_STALL]
    if where == "reading":
        state.script_start = 179641733300  # 0.3 s after the logged line
    else:
        state.dispatch_log = [VERIFY_LOG_STALE]
    await panel.shutdown()
    await _until(lambda: state.update_observations >= 15)
    assert _sent(panel) == []
    if where == "reading":
        assert _issue(hass, panel).translation_key == f"{STUCK_ISSUE}_unknown_file"


async def test_a_raised_repair_clears_when_the_same_script_starts_applying(
    panel: Any, update: Any, monkeypatch: pytest.MonkeyPatch, hass: HomeAssistant
) -> None:
    _stuck_after(monkeypatch, 0)
    state = panel.state
    state.lock_lines = list(LOCK_PIN)
    state.vendor_log = [VERIFY_LOG]
    state.phases = [ODM_STALL]
    await panel.shutdown()
    await _until(lambda: _issue(hass, panel) is not None)
    # The owner unlocked it; the same script moved on to apply.
    state.lock_lines = list(LOCK_NONE)
    state.phases, state.phase = [applying(ODM_STALL[:1])] * 200, 0
    await _until(lambda: _issue(hass, panel) is None)
    assert state.phase < 200


@pytest.mark.parametrize("ending", ["success", "failure", "cancelled"])
async def test_an_attempt_gives_back_the_panel_operation_on_every_exit(
    panel: Any,
    update: Any,
    monkeypatch: pytest.MonkeyPatch,
    hass: HomeAssistant,
    ending: str,
) -> None:
    # The attempt holds the panel operation; every exit releases it.
    _stuck_after(monkeypatch, 0)
    state = panel.state
    state.main_activity = False
    state.vendor_log = [VERIFY_LOG]
    state.phases = [ODM_STALL]
    if ending == "failure":
        state.resend_resolves = False
    elif ending == "cancelled":
        # Close the panel while the attempt waits out its settle period.
        monkeypatch.setattr(vendor_recovery, "_SETTLE_SECONDS", 30.0)
    await panel.shutdown()
    entry_id = panel.entry.entry_id
    if ending == "cancelled":
        await _until(lambda: any(line.startswith("start ") for line in _sent(panel)))
        assert panel_operation_active(hass, entry_id)
        watch = panel.coordinator._vendor_recovery._update_task
        panel.stop()
        await _until(watch.done)
    elif ending == "success":
        await _until(lambda: update.refreshes)
    else:
        await _until(lambda: _issue(hass, panel) is not None)
    await _until(lambda: not panel_operation_active(hass, entry_id))
    assert claim_panel_operation(hass, entry_id)
    release_panel_operation(hass, panel.entry.entry_id)


async def test_a_failed_activity_dump_at_the_send_is_no_receiver(
    panel: Any, update: Any, monkeypatch: pytest.MonkeyPatch, hass: HomeAssistant
) -> None:
    # The dump listed MainActivity, then failed: a partial dump proves nothing.
    _stuck_after(monkeypatch, 0)
    state = panel.state
    state.dispatch_activity_status = 1
    state.vendor_log = [VERIFY_LOG]
    state.phases = [ODM_STALL]
    await panel.shutdown()
    await _until(lambda: state.update_observations >= 30)
    assert not [line for line in _sent(panel) if line.startswith("broadcast ")]
    assert _issue(hass, panel) is None


async def test_a_dump_without_an_activity_stack_starts_nothing(
    panel: Any, update: Any, monkeypatch: pytest.MonkeyPatch, hass: HomeAssistant
) -> None:
    # MainActivity looked absent; the start's own dump is a Binder error that
    # exits 0. No stack is no evidence it is absent: nothing is started.
    _stuck_after(monkeypatch, 0)
    state = panel.state
    state.main_activity = False
    state.start_activity_lines = ["Can't find service: activity"]
    state.vendor_log = [VERIFY_LOG]
    state.phases = [ODM_STALL]
    await panel.shutdown()
    await _until(lambda: state.update_observations >= 30)
    assert _sent(panel) == []
    assert _issue(hass, panel) is None


SHELLY_HOME = "cloud.shelly.stargate/.activities.SplashActivity"
SHELLY_HOME_LONG = (
    "cloud.shelly.stargate/cloud.shelly.stargate.activities.SplashActivity"
)
DASHBOARD_COMPONENT = f"{PACKAGE}/{PACKAGE}.DashboardActivity"


@pytest.mark.parametrize(
    ("device", "version", "session_home", "real_format"),
    [
        ("Jenna", "20261208-133308/2.8.6-a461cb29b", SHELLY_HOME, False),
        ("Jenna", "2.8.7-ae4f77ca9", SHELLY_HOME_LONG, True),
        ("SAWD-3A", "2.8.6", SHELLY_HOME, False),
    ],
    ids=["jenna-286-short", "jenna-287-long-real-shell", "sawd3a-286"],
)
async def test_locked_shelly_recovers_by_starting_dashboard_not_home_key(
    panel: Any,
    caplog: pytest.LogCaptureFixture,
    device: str,
    version: str,
    session_home: str,
    real_format: bool,
) -> None:
    """On 2.8.6+ where Shelly keeps HOME, recovery starts our dashboard directly."""
    panel.state.real_format = real_format
    await panel.rearm(
        SHELLY_HOME,
        device=device,
        stargate_version=version,
        session_home=session_home,
    )
    assert panel.coordinator._vendor_recovery._witness is not None
    # Arming over the app session opens no ADB connection.
    assert panel.state.commands == []

    with caplog.at_level("INFO", logger=vendor_recovery.__name__):
        await panel.shutdown(vendor_exits=True)

    assert panel.state.homes == 0
    assert panel.state.dashboard_starts == [f"start -n {DASHBOARD_COMPONENT}"]
    assert not any("HAPANELD_SHELLY_LOCKDOWN_BEGIN" in c for c in panel.state.commands)
    assert panel.coordinator.reachable
    assert not panel.state.stopped
    assert any(
        "Started dashboard on Panel after Shelly stopped its app" in r.getMessage()
        for r in caplog.records
    )
    # Witness was consumed once; repeated session closure never starts again.
    panel.sessions.close_entry(panel.entry.entry_id, "repeat")
    await panel.coordinator.async_refresh()
    assert panel.state.dashboard_starts == [f"start -n {DASHBOARD_COMPONENT}"]


@pytest.mark.parametrize(
    "reason",
    [
        "boot",
        "home_changed",
        "final_home",
        "final_settings_stop",
        "downgraded",
        "unreadable_version",
        "gen1_device",
        "malformed_lockdown",
        "update_arrived",
        "update_script",
        "getprop_fails",
        "ps_fails",
        "active_install",
        "operation",
    ],
)
async def test_locked_shelly_recovery_still_enforces_every_guard(
    panel: Any, reason: str
) -> None:
    """Every existing recovery and update guard still protects locked 2.8.6+."""
    await panel.rearm(
        SHELLY_HOME,
        device="Jenna",
        stargate_version="20261208-133308/2.8.6-a461cb29b",
    )
    state = panel.state
    if reason == "boot":
        state.boot = "fb44645c-76bf-4550-a94e-b510ef9e8c68"
    elif reason == "home_changed":
        state.home = "com.example.kiosk/.HomeActivity"
    elif reason == "final_home":
        state.final_home = "com.example.kiosk/.HomeActivity"
    elif reason == "final_settings_stop":
        state.final_stop = (
            f"  102.000  475  1207 I ActivityManager: Force stopping {PACKAGE} "
            "appid=10115 user=0: from pid 1234"
        )
    elif reason == "downgraded":
        state.stargate_version = "2.8.5"
    elif reason == "unreadable_version":
        state.stargate_version = None
    elif reason == "gen1_device":
        state.device = "stargate"
    elif reason == "malformed_lockdown":
        state.lockdown_fail = True
    elif reason == "update_arrived":
        state.update_prop = "/data/ota/stargate.zip"
        state.observed_update = "update=00:0:"
    elif reason == "update_script":
        state.phases = [ODM_STALL]
        state.observed_update = "update=00:0:"
    elif reason == "getprop_fails":
        state.observed_update = "update=00:0:"
        state.getprop_fails = True
    elif reason == "ps_fails":
        state.observed_update = "update=00:0:"
        state.ps_fails = True
    elif reason == "active_install":
        state.active_install = True
    elif reason == "operation":
        panel.entry.runtime_data.update_coordinator.data.operation = SimpleNamespace(
            running=True
        )

    await panel.shutdown()

    assert state.homes == 0
    assert state.dashboard_starts == []


@pytest.mark.parametrize(
    ("device", "version", "home"),
    [
        ("Jenna", "2.8.5", SHELLY_HOME),
        ("Jenna", None, SHELLY_HOME),
        ("stargate", "2.8.6", SHELLY_HOME),
        ("pegasus", "2.8.7-ae4f77ca9", SHELLY_HOME),
        ("Jenna", "2.8.6", "com.example.kiosk/.HomeActivity"),
        ("Jenna", "2.8.6", f"{SHELLY_HOME};id"),
    ],
    ids=[
        "handback-285",
        "unreadable-version",
        "gen1-stargate",
        "gen1-pegasus",
        "other-launcher",
        "unsafe-component",
    ],
)
async def test_unlocked_or_other_launcher_home_never_starts_dashboard(
    panel: Any, device: str, version: str | None, home: str
) -> None:
    """2.8.5 hand-backs, Gen 1, unreadable versions, and other launchers never act."""
    await panel.rearm(home, device=device, stargate_version=version)

    await panel.shutdown()

    assert panel.state.homes == 0
    assert panel.state.dashboard_starts == []
    assert not any("HAPANELD_LAUNCH_BEGIN" in c for c in panel.state.commands)
    assert not any("HAPANELD_SHELLY_LOCKDOWN_BEGIN" in c for c in panel.state.commands)


async def test_locked_shelly_update_never_acts_while_running_and_hands_back_dashboard(
    panel: Any, update: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """A running Shelly update blocks launch; update end starts dashboard directly."""
    await panel.rearm(
        SHELLY_HOME,
        device="Jenna",
        stargate_version="2.8.7-ae4f77ca9",
    )
    state = panel.state
    state.resumed = "cloud.shelly.stargate/.activities.MainActivity"
    state.phases = [ODM_APPLY, ODM_APPLY, []]

    with caplog.at_level("INFO", logger=vendor_recovery.__name__):
        await panel.shutdown()
        # While the update is running, neither HOME nor dashboard start may run.
        await _until(lambda: state.update_observations >= 1)
        assert state.homes == 0
        assert state.dashboard_starts == []
        state.update_prop = ""
        await _until(lambda: update.refreshes)

    assert state.homes == 0
    assert state.dashboard_starts == [f"start -n {DASHBOARD_COMPONENT}"]
    assert not any("input keyevent 3" in c for c in state.commands)
    assert any(
        "Started dashboard on Panel after its Shelly update ended" in r.getMessage()
        for r in caplog.records
    )


@pytest.mark.parametrize(
    "blocker",
    [
        "app_in_front",
        "downgraded_after_update",
        "property_still_set",
        "foreground_unreadable",
        "home_changed",
    ],
)
async def test_locked_shelly_update_hand_back_enforces_every_guard(
    panel: Any, update: Any, blocker: str
) -> None:
    """Post-update dashboard hand-back checks lockdown, foreground, HOME, and update."""
    await panel.rearm(
        SHELLY_HOME,
        device="Jenna",
        stargate_version="2.8.7-ae4f77ca9",
    )
    state = panel.state
    state.resumed = (
        HOME
        if blocker == "app_in_front"
        else "cloud.shelly.stargate/.activities.MainActivity"
    )
    if blocker == "foreground_unreadable":
        state.launch_activity_status = 1
    elif blocker == "home_changed":
        state.final_home = "com.example.kiosk/.HomeActivity"
    state.phases = [ODM_APPLY, []]

    await panel.shutdown()
    await _until(lambda: state.update_observations >= 1)
    if blocker == "downgraded_after_update":
        state.stargate_version = "2.8.5"
    if blocker != "property_still_set":
        state.update_prop = ""
    await _until(lambda: update.refreshes)
    await asyncio.sleep(0.05)

    assert state.homes == 0
    assert state.dashboard_starts == []


@pytest.mark.parametrize(
    ("model", "device"),
    [("Wall Display X2i", "Jenna"), ("Wall Display XL", "Blake")],
    ids=["x2i-jenna", "xl-blake"],
)
async def test_second_shell_stall_during_update_still_hands_back_dashboard(
    panel: Any, update: Any, model: str, device: str
) -> None:
    """A connection stalling on its second shell during an update still hands back."""
    await panel.rearm(
        SHELLY_HOME,
        device=device,
        stargate_version="2.8.7-ae4f77ca9",
        model=model,
    )
    state = panel.state
    state.stall_second_shell = True
    state.resumed = "cloud.shelly.stargate/.activities.MainActivity"
    state.phases = [ODM_APPLY, []]

    await panel.shutdown()
    await _until(lambda: state.update_observations >= 1)
    assert state.homes == 0
    assert state.dashboard_starts == []
    state.update_prop = ""
    await _until(lambda: update.refreshes)

    assert state.homes == 0
    assert state.dashboard_starts == [f"start -n {DASHBOARD_COMPONENT}"]


async def test_update_watch_still_starts_when_version_unreadable_mid_update(
    panel: Any, update: Any
) -> None:
    """An unreadable Stargate version mid-update still starts the X2i update watch."""
    await panel.rearm(
        SHELLY_HOME,
        device="Jenna",
        stargate_version=None,
    )
    state = panel.state
    state.resumed = "cloud.shelly.stargate/.activities.MainActivity"
    state.phases = [ODM_APPLY, []]

    await panel.shutdown()
    await _until(lambda: update.refreshes)

    assert state.update_observations >= 2
    assert state.homes == 0
    assert state.dashboard_starts == []


async def test_285_handback_during_update_does_not_hand_back_dashboard(
    panel: Any, update: Any
) -> None:
    """Deliberate 2.8.5 hand-back to Shelly HOME stays untouched after an update."""
    await panel.rearm(
        SHELLY_HOME,
        device="Jenna",
        stargate_version="2.8.5",
    )
    state = panel.state
    state.resumed = "cloud.shelly.stargate/.activities.MainActivity"
    state.phases = [ODM_APPLY, []]

    await panel.shutdown()
    await _until(lambda: state.update_observations >= 1)
    state.update_prop = ""
    await _until(lambda: update.refreshes)

    assert state.homes == 0
    assert state.dashboard_starts == []


async def test_restart_resumes_locked_shelly_update_watch_and_hands_back_dashboard(
    panel: Any, update: Any, hass: HomeAssistant
) -> None:
    """A persisted Shelly-HOME update watch resumes and hands back by component."""
    await panel.rearm(
        SHELLY_HOME,
        device="Jenna",
        stargate_version="2.8.7-ae4f77ca9",
    )
    state = panel.state
    state.resumed = "cloud.shelly.stargate/.activities.MainActivity"
    state.phases = [ODM_APPLY]

    await panel.shutdown()
    await _until(lambda: state.update_observations >= 1)
    watch = panel.coordinator._vendor_recovery._update_task
    panel.stop()
    with contextlib.suppress(asyncio.CancelledError):
        await watch
    await hass.async_block_till_done()

    restarted = HaPaneldDataUpdateCoordinator(
        hass, panel.coordinator.client, panel.entry.entry_id
    )
    stop = restarted.async_follow_session()
    try:
        state.phases, state.phase = [[]], 0
        state.update_prop = ""
        await _until(lambda: len(state.dashboard_starts) == 1)
        resumed = restarted._vendor_recovery._update_task
        assert resumed is not None
        await _until(resumed.done)
    finally:
        stop()
        await restarted.async_shutdown()

    assert state.homes == 0
    assert state.dashboard_starts == [f"start -n {DASHBOARD_COMPONENT}"]


@pytest.mark.parametrize(
    "bad_home",
    [f"{SHELLY_HOME};id", "com.example.kiosk/.HomeActivity", 123],
    ids=["shell-metachar", "other-launcher", "non-string"],
)
async def test_resume_rejects_invalid_persisted_home(
    panel: Any, hass: HomeAssistant, bad_home: Any
) -> None:
    """Corrupt or non-Shelly persisted HOME values are rejected and cleared."""
    store = panel.coordinator._vendor_recovery._store(panel.entry.entry_id)
    await store.async_save(
        {
            "did": DID,
            "address": "192.168.1.23",
            "package": PACKAGE,
            "boot": BOOT,
            "home": bad_home,
            "pid": 16524,
            "attempts": 0,
            "reason": None,
        }
    )
    restarted = HaPaneldDataUpdateCoordinator(
        hass, panel.coordinator.client, panel.entry.entry_id
    )
    await restarted._vendor_recovery._resume(panel.entry.entry_id)
    assert restarted._vendor_recovery._update_task is None
    assert await store.async_load() is None
    await restarted.async_shutdown()


@pytest.mark.parametrize(
    ("model", "device", "version"),
    [
        ("Wall Display XL", "Blake", "2.8.7-ae4f77ca9"),
        ("Wall Display X1i", "Cally", "2.8.6"),
        ("Wall Display U1", "Maverick", "2.8.6-a461cb29b"),
        ("Wall Display D1", "Dayna", "2.8.7"),
        ("Wall Display", "Jenna", "20261208-133308/2.8.6-a461cb29b"),
    ],
    ids=["xl-blake", "x1i-cally", "u1-maverick", "d1-dayna", "generic-v2-jenna"],
)
async def test_locked_shelly_v2_models_recover_by_starting_dashboard(
    panel: Any, model: str, device: str, version: str
) -> None:
    """Every Shelly V2 model recovers by starting our dashboard on 2.8.6+."""
    await panel.rearm(
        SHELLY_HOME,
        device=device,
        stargate_version=version,
        model=model,
    )
    assert panel.coordinator._vendor_recovery._witness is not None
    assert panel.state.commands == []

    await panel.shutdown(vendor_exits=True)

    assert panel.state.homes == 0
    assert panel.state.dashboard_starts == [f"start -n {DASHBOARD_COMPONENT}"]
    assert panel.coordinator.reachable
    assert not panel.state.stopped


async def test_locked_shelly_xl_update_hands_back_dashboard_after_update_ends(
    panel: Any, update: Any
) -> None:
    """A Shelly Wall Display XL (Blake 2.8.7) watches updates and hands back."""
    await panel.rearm(
        SHELLY_HOME,
        device="Blake",
        stargate_version="2.8.7-ae4f77ca9",
        model="Wall Display XL",
    )
    state = panel.state
    state.resumed = "cloud.shelly.stargate/.activities.MainActivity"
    state.phases = [ODM_APPLY, []]

    await panel.shutdown()
    await _until(lambda: state.update_observations >= 1)
    assert state.homes == 0
    assert state.dashboard_starts == []
    state.update_prop = ""
    await _until(lambda: update.refreshes)

    assert state.homes == 0
    assert state.dashboard_starts == [f"start -n {DASHBOARD_COMPONENT}"]


@pytest.mark.parametrize(
    ("model", "device"),
    [
        ("Wall Display XL", "Blake"),
        ("Wall Display X1i", "Cally"),
        ("Wall Display U1", "Maverick"),
        ("Wall Display D1", "Dayna"),
        ("Wall Display", "Jenna"),
    ],
    ids=["xl-285", "x1i-285", "u1-285", "d1-285", "generic-285"],
)
async def test_non_x2i_shelly_v2_does_not_arm_for_ordinary_own_home_recovery(
    panel: Any, model: str, device: str
) -> None:
    """Ordinary own-HOME recovery stays strictly scoped to Wall Display X2i."""
    await panel.rearm(
        HOME,
        device=device,
        stargate_version="2.8.5",
        model=model,
    )
    assert panel.coordinator._vendor_recovery._witness is None

    await panel.shutdown()

    assert panel.state.commands == []
    assert panel.state.homes == 0
    assert panel.state.dashboard_starts == []


@pytest.mark.parametrize(
    ("model", "device"),
    [("Wall Display X1", "stargate"), ("Wall Display X2", "pegasus")],
    ids=["x1-stargate", "x2-pegasus"],
)
async def test_legacy_gen1_x1_and_x2_models_never_arm_or_probe(
    panel: Any, model: str, device: str
) -> None:
    """Legacy Gen 1 Wall Display X1 and X2 are rejected before observing."""
    before = len(panel.observed)
    await panel.rearm(
        SHELLY_HOME,
        device=device,
        stargate_version="2.8.6",
        model=model,
    )
    assert len(panel.observed) == before
    assert panel.coordinator._vendor_recovery._witness is None

    await panel.shutdown()

    assert panel.state.commands == []
    assert panel.state.homes == 0
    assert panel.state.dashboard_starts == []


@pytest.mark.parametrize("running_update", [False, True], ids=["stop", "update"])
async def test_legacy_gen1_generic_wall_display_never_triggers_recovery(
    panel: Any, running_update: bool
) -> None:
    """Gen 1 'Wall Display' (stargate) is rejected by the lockdown probe."""
    await panel.rearm(
        SHELLY_HOME,
        device="stargate",
        stargate_version="2.8.6",
        model="Wall Display",
    )
    if running_update:
        panel.state.update_prop = "1"
        panel.state.phases = [ODM_APPLY]

    await panel.shutdown()

    assert panel.state.homes == 0
    assert panel.state.dashboard_starts == []
    assert panel.coordinator._vendor_recovery._update_task is None
