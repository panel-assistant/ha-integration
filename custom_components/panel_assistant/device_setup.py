"""The device setup pass, run only inside an operation the owner started.

The pass finishes what the panel's first-run setup asked of Home Assistant:
the home-screen request it left pending (``home_pending``), the device admin
the app locks the screen with, and the panel model's own setup
(``vendor_provisioning.py``). It changes panel settings, so it runs only when
the owner asked for it: at the end of an install (the add-panel flow, once the
panel reports its setup complete), at the end of an update the owner started,
or when the owner confirms its Repair. Nothing else starts it: not the poll, a
session connecting, entry setup after a restart, or a timer.

An operation records that it owes the pass (``CONF_DEVICE_SETUP_OWED``) before
it starts it, and the pass removes that record when it finishes. A pass the
panel cannot finish within its bounded wait, or one a restart or reload
interrupted, becomes one Repair, which runs it again only when confirmed.

An update that failed owes the pass as its last step, so while the panel's
update Repair is open that Repair is the only one: its Try again finishes the
setup too. The setup Repair appears when the update Repair closes with the
pass still owed and nothing about to run it.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import voluptuous as vol
from adb_shell.adb_device_async import AdbDeviceAsync
from homeassistant.components.repairs import RepairsFlowResult
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from .const import (
    CONF_DEVICE_SETUP,
    CONF_DEVICE_SETUP_AWAITS,
    CONF_DEVICE_SETUP_OWED,
    CONF_INSTALL_APPS_PENDING,
    CONF_INSTALL_AREA_PENDING,
    DOMAIN,
    help_url,
)
from .panel_operations import (
    async_when_released,
    claim_panel_operation,
    panel_operation_active,
    release_panel_operation,
)
from .repairs_send import SEND_STEPS, RepairReportFlow

# How long an operation's pass waits for the panel to be ready: the same
# twelve tries, fifteen seconds apart, that the permission repair after an
# update allows the panel's ADB to answer again.
from .update_panel_install import (
    _PERMISSION_REPAIR_ATTEMPTS as SETUP_ATTEMPTS,
)
from .update_panel_install import (
    _PERMISSION_REPAIR_RETRY_SECONDS as SETUP_RETRY_SECONDS,
)

_LOGGER = logging.getLogger(__name__)

ISSUE_DEVICE_SETUP = "device_setup_unfinished"
# Told once, when a pass first finishes on a panel whose Android keeps its own
# launcher as the home screen.
ISSUE_HOME_SCREEN_KEPT = "home_screen_kept"
# The finished pass's record says so, and the next pass keeps quiet.
HOME_SCREEN_KEPT = "kept_by_android"
OWED_INSTALL = "install"
OWED_UPDATE = "update"
_DATA_RUNS = "device_setup_runs"
# Unique ids of panels an install is adding over an Ignored entry: Core
# creates that entry without ``async_on_create_entry``, so its first setup
# starts the pass the install owes.
_DATA_START_AT_SETUP = "device_setup_start_at_setup"


class SetupApprovalPending(Exception):
    """The panel asked someone at its screen to allow the pass's shell."""


def device_setup_issue_id(entry_id: str) -> str:
    """One Repair per panel."""
    return f"{ISSUE_DEVICE_SETUP}_{entry_id}"


def home_screen_kept_issue_id(entry_id: str) -> str:
    """One notice per panel."""
    return f"{ISSUE_HOME_SCREEN_KEPT}_{entry_id}"


def update_unconfirmed(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Whether the panel's last update is not yet confirmed.

    Its Repair, of any kind, still exists (an ignored one too: ignoring is not
    confirming), or the owner cleared it before the panel was seen on its build.
    """
    return CONF_DEVICE_SETUP_AWAITS in entry.data or _update_repair_open(
        hass, entry.entry_id
    )


def _update_repair_open(hass: HomeAssistant, entry_id: str) -> bool:
    from .repairs_failure import panel_failure_issue_id

    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    return ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None


def _learn_more_url() -> str:
    """The generic Repair destination, until the issue has its own page."""
    return help_url("repair", issue=ISSUE_DEVICE_SETUP)


@dataclass(slots=True)
class _Run:
    """The pass an operation started for one entry, while it runs."""

    task: asyncio.Task[None] | None = None
    # Raised by every request, so a pass that finishes for an earlier request
    # does not settle one made while it ran.
    generation: int = 0
    # Try again's authority to run under its own update Repair; a later
    # update failure takes it away (async_update_failed).
    held: bool = False


def _runs(hass: HomeAssistant) -> dict[str, _Run]:
    runs: dict[str, _Run] = hass.data.setdefault(DOMAIN, {}).setdefault(_DATA_RUNS, {})
    return runs


def _running(hass: HomeAssistant, entry_id: str) -> _Run | None:
    run = _runs(hass).get(entry_id)
    return run if run is not None and run.task is not None else None


def _coordinator(entry: ConfigEntry) -> Any:
    """The loaded entry's panel coordinator, or None before setup or after unload."""
    return getattr(getattr(entry, "runtime_data", None), "coordinator", None)


@callback
def async_mark_owed(
    hass: HomeAssistant,
    entry: ConfigEntry,
    reason: str,
    *,
    replace_awaited: bool = True,
) -> None:
    """Record that the owner's install or update owes this panel the pass.

    Written before the pass starts, so a restart or reload before it finishes
    leaves the Repair rather than a pass nobody owes. ``replace_awaited`` is
    False for an update not yet delivered: until it is, the cleared update
    that was still awaited stays awaited.
    """
    data = dict(entry.data)
    if replace_awaited:
        # A delivered operation replaces the cleared update still awaited.
        data.pop(CONF_DEVICE_SETUP_AWAITS, None)
    owed = data.get(CONF_DEVICE_SETUP_OWED)
    if owed != OWED_INSTALL and not (
        owed == OWED_UPDATE and _update_repair_open(hass, entry.entry_id)
    ):
        # The first reason recorded stays; both owe the same pass. An install
        # does not take the pass from a failed update whose Repair still
        # stands: clearing that Repair still waits for its build.
        data[CONF_DEVICE_SETUP_OWED] = reason
    if reason == OWED_INSTALL:
        # Only a successful install applies the previous setup's defaults.
        data[CONF_INSTALL_AREA_PENDING] = data[CONF_INSTALL_APPS_PENDING] = True
    if data != dict(entry.data):
        hass.config_entries.async_update_entry(entry, data=data)
    run = _running(hass, entry.entry_id)
    if run is not None:
        run.generation += 1


@callback
def async_withdraw_owed(hass: HomeAssistant, entry: ConfigEntry, reason: str) -> None:
    """An operation that recorded the pass and then changed nothing takes it back."""
    if entry.data.get(CONF_DEVICE_SETUP_OWED) != reason:
        return
    hass.config_entries.async_update_entry(
        entry,
        data={k: v for k, v in entry.data.items() if k != CONF_DEVICE_SETUP_OWED},
    )
    _debt_settled(entry.entry_id)
    _forget_tries(entry.entry_id)


@callback
def async_stop_asking(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """The owner chose to leave the panel as it is: forget what is owed.

    Nothing is sent to the panel and nothing is retried; the next install or
    update the owner starts owes the pass again. A pass already running sees
    nothing owed at its next try and stops.
    """
    if CONF_DEVICE_SETUP_OWED in entry.data:
        hass.config_entries.async_update_entry(
            entry,
            data={k: v for k, v in entry.data.items() if k != CONF_DEVICE_SETUP_OWED},
        )
    ir.async_delete_issue(hass, DOMAIN, device_setup_issue_id(entry.entry_id))
    _forget_tries(entry.entry_id)
    _debt_settled(entry.entry_id)


@callback
def async_start(
    hass: HomeAssistant,
    entry: ConfigEntry,
    *,
    after: asyncio.Task[Any] | None = None,
    retry: bool = False,
) -> None:
    """Run the pass an operation recorded as owed, once, with a bounded wait.

    ``after`` is work the pass must not overlap (an update's grant repair): the
    pass counts as running from now and starts its tries when that ends.
    ``retry`` is the update Repair's Try again, the one caller that may run the
    pass while that Repair still stands.
    """
    if CONF_DEVICE_SETUP_OWED not in entry.data or _running(hass, entry.entry_id):
        # A running pass sees the newer request through its generation.
        return
    run = _runs(hass).setdefault(entry.entry_id, _Run())
    run.task = entry.async_create_background_task(
        hass,
        _async_run(hass, entry.entry_id, run, after, retry=retry),
        f"{DOMAIN} device setup for {entry.title}",
    )


@callback
def async_request(hass: HomeAssistant, entry: ConfigEntry, reason: str) -> None:
    """An owner-started install or update: record the pass, then run it."""
    async_mark_owed(hass, entry, reason)
    async_start(hass, entry)


@callback
def async_request_at_setup(hass: HomeAssistant, unique_id: str) -> None:
    """An install replacing an Ignored entry: its pass starts at entry setup."""
    pending: set[str] = hass.data.setdefault(DOMAIN, {}).setdefault(
        _DATA_START_AT_SETUP, set()
    )
    pending.add(unique_id)


@callback
def async_reconcile(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """At entry setup: a pass a restart or reload interrupted becomes the Repair.

    Sends nothing to the panel, except for the entry an install has just
    created over an Ignored one, whose pass starts here. An entry no
    operation owed the pass to has nothing to reconcile.
    """
    pending: set[str] | None = hass.data.get(DOMAIN, {}).get(_DATA_START_AT_SETUP)
    if pending and entry.unique_id in pending:
        pending.discard(entry.unique_id)
        async_request(hass, entry, OWED_INSTALL)
        return
    if CONF_DEVICE_SETUP_OWED in entry.data and not _running(hass, entry.entry_id):
        async_raise_issue(hass, entry)


@callback
def async_raise_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Ask the owner to confirm the pass the panel was not ready for.

    Not while the panel's update is unconfirmed: that one problem keeps one
    Repair, and its Try again runs the pass.
    """
    from .device import panel_display_name

    if update_unconfirmed(hass, entry):
        ir.async_delete_issue(hass, DOMAIN, device_setup_issue_id(entry.entry_id))
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        device_setup_issue_id(entry.entry_id),
        is_fixable=True,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_DEVICE_SETUP,
        learn_more_url=_learn_more_url(),
        translation_placeholders={
            "panel": panel_display_name(hass, entry),
            "learn_more_url": _learn_more_url(),
        },
        data={"entry_id": entry.entry_id},
    )


@callback
def _async_settle(hass: HomeAssistant, entry_id: str) -> None:
    """Fold the setup Repair into an unconfirmed update, or show it alone.

    Shown once the update is confirmed with the pass still owed and nothing
    about to run it: no pass running, and no operation that may start one when
    it ends.
    """
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None:
        return
    if update_unconfirmed(hass, entry):
        ir.async_delete_issue(hass, DOMAIN, device_setup_issue_id(entry_id))
        return
    if CONF_DEVICE_SETUP_OWED not in entry.data or _running(hass, entry_id):
        return
    if entry.state is ConfigEntryState.SETUP_IN_PROGRESS:
        # Its reconcile may have run already: settle again once it is loaded.
        _async_settle_when_set_up(hass, entry)
        return
    if entry.state is not ConfigEntryState.LOADED:
        return
    if panel_operation_active(hass, entry_id):
        # An update that confirmed itself starts the pass it owes as it ends.
        async_when_released(hass, entry_id, lambda: _async_settle(hass, entry_id))
        return
    async_raise_issue(hass, entry)


@callback
def _async_settle_when_set_up(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Settle once the entry's setup ends, however it ends."""
    done = False

    @callback
    def changed() -> None:
        nonlocal done
        if done or entry.state is ConfigEntryState.SETUP_IN_PROGRESS:
            return
        done = True
        # Not while Core still walks its list of these callbacks.
        hass.loop.call_soon(ended)

    @callback
    def ended() -> None:
        remove()
        _async_settle(hass, entry.entry_id)

    remove = entry.async_on_state_change(changed)


@callback
def async_await_update(
    hass: HomeAssistant, entry: ConfigEntry, events: list[dict[str, Any]]
) -> None:
    """The owner cleared an update's Repair: its pass waits for the builds it named.

    Clearing is not confirming. Only a debt this update left waits; one an
    install left is for the build already running, and stays the owner's.
    Every build waits, one an earlier cleared Repair named too: a later
    WebView-only failure names only the build already running.
    """
    from .repairs_failure import names_app_build

    if entry.data.get(CONF_DEVICE_SETUP_OWED) != OWED_UPDATE:
        return
    awaited = list(entry.data.get(CONF_DEVICE_SETUP_AWAITS, []))
    for event in events:
        if not names_app_build(event):
            # A recovered WebView step: the app is the build already running.
            continue
        # Only the app build: the pass does not depend on the WebView.
        build = {
            key: event[key]
            for key in ("target_version", "observed_before")
            if key in event
        }
        if build not in awaited:
            awaited.append(build)
    if awaited:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_DEVICE_SETUP_AWAITS: awaited}
        )


@callback
def async_awaited_update_confirmed(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """The panel runs every build a cleared update named: the pass it owes shows."""
    hass.config_entries.async_update_entry(
        entry,
        data={k: v for k, v in entry.data.items() if k != CONF_DEVICE_SETUP_AWAITS},
    )
    _async_settle(hass, entry.entry_id)


@callback
def async_follow_update_repairs(hass: HomeAssistant) -> CALLBACK_TYPE:
    """Keep each panel's setup Repair in step with its update Repair."""
    from .repairs_failure import ISSUE_INSTALLER_FAILURE, panel_failure_issue_id

    @callback
    def changed(event: Event[ir.EventIssueRegistryUpdatedData]) -> None:
        issue_id = event.data["issue_id"]
        if event.data["domain"] != DOMAIN or not issue_id.startswith(
            f"{ISSUE_INSTALLER_FAILURE}_"
        ):
            return
        for entry in hass.config_entries.async_entries(DOMAIN):
            if panel_failure_issue_id(f"update:{entry.entry_id}") == issue_id:
                _async_settle(hass, entry.entry_id)
                return

    return hass.bus.async_listen(ir.EVENT_REPAIRS_ISSUE_REGISTRY_UPDATED, changed)


@callback
def _async_finished(
    hass: HomeAssistant, entry: ConfigEntry, record: dict[str, Any], settled: bool
) -> None:
    """Keep the record; a pass for the latest request also settles what is owed."""
    previous = entry.data.get(CONF_DEVICE_SETUP)
    kept = record.get("home_screen") == HOME_SCREEN_KEPT
    if not kept:
        ir.async_delete_issue(hass, DOMAIN, home_screen_kept_issue_id(entry.entry_id))
    elif not (
        isinstance(previous, dict) and previous.get("home_screen") == HOME_SCREEN_KEPT
    ):
        from .device import panel_display_name

        ir.async_create_issue(
            hass,
            DOMAIN,
            home_screen_kept_issue_id(entry.entry_id),
            is_fixable=False,
            is_persistent=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_HOME_SCREEN_KEPT,
            learn_more_url=help_url("repair", issue=ISSUE_HOME_SCREEN_KEPT),
            translation_placeholders={
                "panel": panel_display_name(hass, entry),
                "help_url": help_url("repair", issue=ISSUE_HOME_SCREEN_KEPT),
            },
            data={"entry_id": entry.entry_id},
        )
    data = {**entry.data, CONF_DEVICE_SETUP: record}
    if settled:
        data.pop(CONF_DEVICE_SETUP_OWED, None)
        _forget_tries(entry.entry_id)
        ir.async_delete_issue(hass, DOMAIN, device_setup_issue_id(entry.entry_id))
        _debt_settled(entry.entry_id)
    if data != dict(entry.data):
        hass.config_entries.async_update_entry(entry, data=data)


def async_update_failed(hass: HomeAssistant, entry_id: str) -> None:
    """A later update failure ends a running pass's Try again authority."""
    if (run := _runs(hass).get(entry_id)) is not None:
        run.held = False


async def _async_run(
    hass: HomeAssistant,
    entry_id: str,
    run: _Run,
    after: asyncio.Task[Any] | None = None,
    *,
    retry: bool = False,
) -> None:
    """Try the pass a bounded number of times, then leave the Repair."""
    # Only Try again runs the pass while its update Repair still stands; any
    # other caller that finds the update unconfirmed leaves the pass to it.
    # Judged as the caller starts the pass, before any wait for grants.
    start = hass.config_entries.async_get_entry(entry_id)
    run.held = retry and start is not None and update_unconfirmed(hass, start)
    try:
        if after is not None:
            await asyncio.wait((after,))
            if after.cancelled():
                # Unloaded meanwhile: what is owed stays recorded, and the
                # entry's next setup turns it into the Repair.
                return
        attempt = 0
        while attempt < SETUP_ATTEMPTS:
            if attempt:
                await asyncio.sleep(SETUP_RETRY_SECONDS)
            attempt += 1
            entry = hass.config_entries.async_get_entry(entry_id)
            if entry is None or CONF_DEVICE_SETUP_OWED not in entry.data:
                # Removed, or the Repair finished it meanwhile.
                return
            if not run.held and update_unconfirmed(hass, entry):
                # A later update failed meanwhile: its Repair runs the pass.
                return
            coordinator = _coordinator(entry)
            if coordinator is None:
                # Not loaded: what is owed stays recorded, and the entry's
                # next setup turns it into the Repair.
                return
            generation = run.generation
            try:
                record = await async_attempt(
                    hass,
                    entry,
                    coordinator,
                )
            except SetupApprovalPending:
                # Hardened mode: someone must be at the panel for every shell.
                # One prompt, then the Repair, never a prompt per retry.
                break
            if record is None:
                continue
            settled = generation == run.generation
            if not run.held and update_unconfirmed(hass, entry):
                return
            if hass.config_entries.async_get_entry(entry_id) is entry:
                _async_finished(hass, entry, record, settled)
            if settled:
                return
            # Another operation asked while this one ran: its pass gets the
            # full wait of its own.
            attempt = 0
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is not None and CONF_DEVICE_SETUP_OWED in entry.data:
            _LOGGER.info(
                "The panel %s was not ready to finish its setup; a Repair asks "
                "the owner to run it",
                entry.title,
            )
            async_raise_issue(hass, entry)
    finally:
        if _runs(hass).get(entry_id) is run:
            del _runs(hass)[entry_id]


@dataclass(frozen=True, slots=True)
class AdminClaim:
    """What the admin claim proved, and Android's answer for a support report.

    ``active`` is the only proof of the admin; ``details`` never changes it.
    """

    active: bool
    home: str
    details: dict[str, str]


_ROUTE_NETWORK = "network ADB"
_ROUTE_LOCAL_SHELL = "panel's local ADB shell"
_ROUTE_HELPER = "panel helper (PA_ADMIN)"


def _dpm_answer(line: str | None) -> str:
    """Describe the claim's ``dpm:<status>:<output>`` line in words."""
    if line is None or not line.startswith("dpm:"):
        return "not reported"
    status, _, output = line.removeprefix("dpm:").partition(":")
    if status == "listed":
        return "not run: Android already listed the admin"
    output = output.strip()
    return f"exit {status}: {output}" if output else f"exit {status}, no output"


_HELPER_SILENT = "not reported by the panel app's helper"


def _helper_admin_answer(fields: dict[str, str]) -> dict[str, str]:
    """The claim's answer from the helper's PA_ADMIN reply.

    An older helper replies with the readback only.
    """
    details = {
        "route": _ROUTE_HELPER,
        "readback": f"admin {fields.get('admin', 'not reported')}",
        "dpm_set_active_admin": _HELPER_SILENT,
    }
    status = fields.get("dpm_status")
    if status is not None:
        output = fields.get("dpm_output", "")
        details["dpm_set_active_admin"] = (
            _dpm_answer(f"dpm:{status}:{output}")
            if status == "listed" or status.isdigit()
            # timeout, failed or signal N: dpm did not exit on its own.
            else f"did not finish ({status})" + (f": {output}" if output else "")
        )
    readback = fields.get("readback_status")
    if readback is not None:
        details["readback"] = (
            "admin listed"
            if fields.get("admin") == "active"
            else f"admin not listed (dumpsys exit {readback})"
        )
    return details


async def async_admin_claim(
    device: AdbDeviceAsync, target: Any, package: str
) -> AdminClaim:
    """Claim the device admin if absent; return its readback and the HOME seen.

    Only a successful, matching readback proves the admin, on either route.
    """
    from secrets import token_hex

    from . import adb_protocol as adb
    from . import local_commands as typed
    from .app_identity import DEVICE_ADMIN_RECEIVER
    from .home_chooser import HOME_QUERY
    from .install_adb import _async_typed

    if target.local_commands is not None:
        fields = await _async_typed(target, typed.VERB_ADMIN)
        active, home = typed.admin_from_fields(fields)
        return AdminClaim(active, home, _helper_admin_answer(fields))
    route = _ROUTE_LOCAL_SHELL if target.local_shell is not None else _ROUTE_NETWORK
    listed = f"{package}/{DEVICE_ADMIN_RECEIVER.removeprefix(package)}:"

    def command(nonce: str) -> str:
        return "; ".join(
            (
                f"echo HAPANELD_ADMIN_BEGIN:{nonce}",
                adb.device_admin_claim_command(package),
                # Only a successful, matching readback proves admin.
                "policy=$(dumpsys device_policy 2>/dev/null); result=$?",
                f'case "$result:$policy" in 0:*"{listed}"*) echo active ;; '
                "*) echo unknown ;; esac",
                f'echo "home:$({HOME_QUERY})"',
                # dpm's answer as one bounded line of printable ASCII, so no
                # answer can add a line or break the reply's encoding. Its
                # error lines come first: Android 8 prints the usage text
                # before the error and exits 0; later versions exit 255 with
                # the exception first.
                "dpm_line=$(printf '%s\\n' \"$dpm_out\" "
                "| grep -iE 'error|exception' | head -c 400)",
                '[ -n "$dpm_line" ] || dpm_line=$(printf %s "$dpm_out" | head -c 400)',
                # printf, never echo, which expands backslashes in the text.
                "printf 'dpm:%s:%s\\n' \"$dpm_status\" "
                "\"$(printf %s \"$dpm_line\" | tr -c ' -~' ' ')\"",
                'echo "readback:$result"',
                f"echo HAPANELD_ADMIN_END:{nonce}:0",
            )
        )

    nonce = token_hex(16)
    lines, status = adb._parse_single_section(
        await adb._async_shell(
            device, command(nonce), read_timeout=adb._READ_TIMEOUT_SECONDS
        ),
        prefix="ADMIN",
        nonce=nonce,
    )
    # The answer's two lines come last; the verdict and HOME keep their rule.
    answer: list[str] = []
    if (
        len(lines) >= 4
        and lines[-2].startswith("dpm:")
        and lines[-1].startswith("readback:")
    ):
        answer, lines = lines[-2:], lines[:-2]
    readback = answer[1].removeprefix("readback:") if answer else None
    details = {
        "route": route,
        "dpm_set_active_admin": _dpm_answer(answer[0] if answer else None),
        "readback": (
            "not reported"
            if readback is None
            else "admin listed"
            if lines[:1] == ["active"]
            else f"admin not listed (dumpsys exit {readback})"
        ),
    }
    if status != 0 or len(lines) != 2:
        return AdminClaim(False, "", {**details, "readback": "reply incomplete"})
    return AdminClaim(lines[0] == "active", lines[1].removeprefix("home:"), details)


# Why each entry's latest try did not finish, for the Repair's answer to Submit.
_LAST_REASON: dict[str, str] = {}
_ADB_UNREACHABLE_NEXT_STEP = (
    "Home Assistant could not open an ADB connection to the panel. "
    "Check that network debugging is on, then select Submit."
)
_NO_ANSWER_NEXT_STEP = (
    "The panel did not answer. Check that it is on and connected, then select Submit."
)
# Only when the panel asked for on-screen approval of the local route.
_LOCAL_APPROVAL_NEXT_STEP = (
    "The panel's local setup connection was not ready. "
    "Check for an approval prompt on the panel, then select Submit."
)
_LOCAL_FAILED_NEXT_STEP = (
    "The panel's local setup connection stopped before setup finished. "
    "Check that the panel is on and connected, then select Submit."
)


def _approvals(hass: HomeAssistant, entry: ConfigEntry) -> int:
    """How many approval prompts the panel has shown, across its sessions."""
    from .transport_sessions import async_get_sessions

    return async_get_sessions(hass).approval_prompts.get(entry.entry_id, 0)


def _require_proved_panel(hass: HomeAssistant, entry: Any, target: Any) -> None:
    """The panel a local route last proved for this entry is the one ADB reached."""
    from . import adb_protocol as adb
    from . import local_adb

    proved = local_adb.proved_identity(hass, entry)
    if proved is not None and proved != (
        target.serial,
        target.model,
        target.primary_abi,
        target.android_sdk,
    ):
        raise adb.InstallAdbError(adb.InstallAdbErrorCode.TARGET_CHANGED)


def _local_route_unreachable(err: Any) -> bool:
    """A local route that failed to open without touching network ADB.

    Only this may fall back to network ADB, and only when no approval prompt
    was shown meanwhile: a prompt waits for its owner, an explicit refusal
    from the app is its answer, and network ADB the local route already
    opened (its bootstrap) is not opened twice.
    """
    from . import adb_protocol as adb
    from .local_commands import LocalCommandRefused

    return (
        err.code is adb.InstallAdbErrorCode.TARGET_UNREACHABLE
        and not err.via_network_adb
        and not getattr(err, "network_opened", False)
        and not isinstance(err, LocalCommandRefused)
    )


# Each entry's latest tries, newest last, for the Repair's support report. In
# memory only: a Home Assistant restart starts the list again.
_RECENT_TRIES: dict[str, deque[dict[str, str]]] = {}
# The try this task is running: who started it and the route it reached. Per
# task, not per entry: a second try that overlaps one in progress (and is
# turned away) must never relabel the first one's route.
_CURRENT_TRY: ContextVar[dict[str, str] | None] = ContextVar(
    "panel_assistant_device_setup_try", default=None
)
# The Home Assistant the running try belongs to, to tell a removed entry.
_TRY_HASS: ContextVar[HomeAssistant | None] = ContextVar(
    "panel_assistant_device_setup_try_hass", default=None
)


# Raised each time an entry stops owing the pass (finished, withdrawn, or the
# owner chose Stop asking). A try records only into the pass it started in, so
# one still running when its pass ended never joins the next pass's report.
_PASSES: dict[str, int] = {}
_TRY_PASS: ContextVar[int | None] = ContextVar(
    "panel_assistant_device_setup_try_pass", default=None
)


def recent_tries(entry_id: str) -> list[dict[str, str]]:
    """The tries kept for one entry's pass that did not finish, oldest first."""
    return list(_RECENT_TRIES.get(entry_id, ()))


def _forget_tries(entry_id: str) -> None:
    _RECENT_TRIES.pop(entry_id, None)
    _PASSES[entry_id] = _PASSES.get(entry_id, 0) + 1


# The newest unfinished try per entry, for the setup Repair's support report,
# and the owed pass each belongs to. A pass is owed from the operation that
# records it until it is finished, withdrawn or stopped (``_debt_settled``);
# a try keeps its answer only for the pass it started under.
_LAST_ATTEMPT: dict[str, tuple[object, dict[str, Any]]] = {}
_DEBT: dict[str, object] = {}
_ATTEMPT_DEBT: ContextVar[tuple[HomeAssistant, object] | None] = ContextVar(
    "panel_assistant_device_setup_debt", default=None
)


def _debt(entry: ConfigEntry) -> object | None:
    """The pass the entry owes now, or None when nothing is owed."""
    if CONF_DEVICE_SETUP_OWED not in entry.data:
        return None
    return _DEBT.setdefault(entry.entry_id, object())


def _debt_settled(entry_id: str) -> None:
    """What was owed went away: its tries are no longer anyone's to report."""
    _DEBT.pop(entry_id, None)
    _LAST_ATTEMPT.pop(entry_id, None)


@callback
def async_forget_entry(entry_id: str) -> None:
    """A removed entry owes nothing: drop everything kept for its setup Repair.

    Core takes the entry out of its registry before the removal callback
    runs; a try still running sees that and records nothing when it returns.
    """
    _RECENT_TRIES.pop(entry_id, None)
    _PASSES.pop(entry_id, None)
    _debt_settled(entry_id)
    _LAST_REASON.pop(entry_id, None)


def _owes_this_try(entry: ConfigEntry) -> bool:
    """Whether the entry still owes the pass the running try started under."""
    attempt = _ATTEMPT_DEBT.get()
    if attempt is None:
        return False
    hass, debt = attempt
    # A removed entry keeps its last data: only the live entry owes a pass.
    live = hass.config_entries.async_get_entry(entry.entry_id)
    return live is entry and _debt(entry) is debt


def attempt_details(hass: HomeAssistant, entry_id: str) -> dict[str, Any] | None:
    """The newest try that did not finish since Home Assistant started, if any.

    ``reason`` is the logged reason; ``admin`` is Android's answer to the
    device admin claim when the claim ran and the admin was not confirmed.
    Only a try of the pass the entry owes now: ``_debt_settled`` drops it
    when that pass finishes, is withdrawn or is stopped, and a try that
    returns later keeps nothing (``_owes_this_try``).
    """
    kept = _LAST_ATTEMPT.get(entry_id)
    if kept is None or hass.config_entries.async_get_entry(entry_id) is None:
        return None
    return dict(kept[1])


def _helper_refusal(err: BaseException, claiming: bool) -> dict[str, str] | None:
    """The helper's refusal of the admin claim, as the claim's answer."""
    from .local_commands import LocalCommandRefused

    if not claiming or not isinstance(err, LocalCommandRefused):
        return None
    return {
        "route": _ROUTE_HELPER,
        "readback": f"helper refused: {err.refusal}",
        "dpm_set_active_admin": _HELPER_SILENT,
    }


def _not_finished(
    entry: ConfigEntry,
    reason: str,
    *,
    next_step: str | None = None,
    admin: dict[str, str] | None = None,
    home: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """Log the result and keep the owner's explanation for Repair Submit."""
    if admin is not None and not _owes_this_try(entry):
        # Stopped, withdrawn or finished meanwhile: the answer is nobody's.
        admin = None
    if admin is None:
        _LOGGER.info("Device setup on %s did not finish: %s", entry.title, reason)
    else:
        _LOGGER.info(
            "Device setup on %s did not finish: %s; route: %s; "
            "dpm set-active-admin: %s; readback: %s",
            entry.title,
            reason,
            admin.get("route"),
            admin.get("dpm_set_active_admin"),
            admin.get("readback"),
        )
    hass = _TRY_HASS.get()
    if hass is not None and hass.config_entries.async_get_entry(entry.entry_id) is None:
        # Removed while it ran: its Repair is gone, so nothing is kept.
        return None
    _LAST_REASON[entry.entry_id] = next_step if next_step is not None else reason
    attempt = {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        **(_CURRENT_TRY.get() or {"trigger": "unknown", "route": "not reached"}),
        "reason": reason,
    }
    if next_step is not None:
        attempt["next_step"] = next_step
    if home is not None:
        attempt.update(home)
    if _TRY_PASS.get() != _PASSES.get(entry.entry_id, 0):
        # Its pass ended while it ran: the next pass's report starts clean.
        return None
    _RECENT_TRIES.setdefault(entry.entry_id, deque(maxlen=SETUP_ATTEMPTS)).append(
        attempt
    )
    if _owes_this_try(entry):
        local_route = attempt.get("local_route")
        _LAST_ATTEMPT[entry.entry_id] = (
            _debt(entry),
            {
                "at": dt_util.utcnow().isoformat(),
                "reason": reason,
                **({"local_route": local_route} if local_route else {}),
                **({"admin": dict(admin)} if admin is not None else {}),
                **(home or {}),
            },
        )
    return None


async def async_attempt(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: Any,
    *,
    vendor: bool = True,
    approval: bool = False,
    refresh: bool = False,
    abandon: Callable[[], bool] | None = None,
) -> dict[str, Any] | None:
    """Run the pass once; return its record when it finished.

    It acts on the coordinator's latest health, which the regular poll keeps
    current between an operation's tries; ``refresh`` reads it again first.

    Finished means Android read the device admin back and the panel no longer
    reports its home-screen request pending: claimed here, or handed back by
    the owner meanwhile. A panel whose Android keeps another launcher as HOME
    finishes too, with the request still pending: nothing is left for the
    owner to finish there, and the record says so (``HOME_SCREEN_KEPT``).
    Every operation's pass includes the vendor setup: an update interrupted
    before its own grant repair has not applied it, and
    writing the same vendor values again changes nothing. Waits on an on-panel
    approval only with ``approval`` (a confirmed Repair); otherwise a panel
    that asks for one raises SetupApprovalPending, so prompts never stack.
    """
    from . import adb_protocol as adb
    from . import local_adb
    from .adb_credentials import (
        AdbCredentialError,
        async_get_durable_adb_credential,
    )
    from .app_identity import EQUIVALENT_HOME_COMPONENTS, LAUNCH_COMPONENTS
    from .client import HaPaneldError
    from .install_adb import (
        _async_identity_root,
        _async_repair_app_permissions,
        _async_vendor_setup,
    )
    from .install_jobs import async_get_install_job_manager
    from .install_network import (
        InstallNetworkError,
        async_pin_entry_target,
        async_revalidate_install_target,
    )
    from .install_receipt import InstallJobError
    from .provisioning import InstallTargetState, async_probe_install_target
    from .repairs_permission import turned_off_reporter

    current = {
        # Only a confirmed Repair waits for approval on the panel.
        "trigger": "repair" if approval else "operation",
        "route": "not reached",
    }
    # Every caller runs in its own task (a Repair dialog, an operation's pass),
    # so this try's record is seen by its own results only.
    _CURRENT_TRY.set(current)
    _TRY_HASS.set(hass)
    # Every answer this try keeps belongs to the pass owed as it starts.
    debt = _debt(entry)
    _ATTEMPT_DEBT.set(None if debt is None else (hass, debt))
    _TRY_PASS.set(_PASSES.get(entry.entry_id, 0))
    if refresh:
        await coordinator.async_refresh()
    snapshot = coordinator.data
    health = None if snapshot is None else snapshot.health
    if health is None or not coordinator.last_update_success:
        return _not_finished(
            entry, "the panel did not answer", next_step=_NO_ANSWER_NEXT_STEP
        )
    waiting = (
        "the panel's own setup is not finished"
        if not health.setup_complete
        else "the panel is unavailable"
        if not coordinator.available
        else "the panel reports a different identity"
        if not health.discovery_id
        or health.discovery_id != entry.unique_id
        or coordinator.identity_mismatch
        else "the panel runs an app Panel Assistant does not manage"
        if health.package not in LAUNCH_COMPONENTS
        else "Home Assistant is stopping"
        if hass.is_stopping
        else "an update failed meanwhile"
        if abandon is not None and abandon()
        else "another operation is changing the panel"
        if not claim_panel_operation(hass, entry.entry_id)
        else None
    )
    if waiting is not None:
        return _not_finished(entry, waiting)
    package = health.package
    assert package is not None
    address = entry.data[CONF_ADDRESS]
    session = local_adb.session_for(hass, entry)
    asked = _approvals(hass, entry)
    fell_back = False
    device: AdbDeviceAsync | None = None
    uses_network_adb = False
    admin = False
    claim: AdminClaim | None = None
    claiming = False
    root = False
    # What the home-screen claim did (``home_chooser.CHOOSER_OUTCOMES``) and
    # whether Android lists the panel app as a home screen at all.
    chooser: str | None = None
    offered: bool | None = None
    own_homes = {
        home
        for launch in LAUNCH_COMPONENTS[package]
        for home in EQUIVALENT_HOME_COMPONENTS[launch]
    }
    try:
        async with asyncio.timeout(None if session is not None else 45) as scope:
            manager = await async_get_install_job_manager(hass)
            try:
                # The note says, in the report, why the local route was not used.
                target = await local_adb.async_target(
                    hass,
                    entry,
                    coordinator.client.address,
                    approval=approval,
                    note=current,
                )
            except adb.InstallAdbError as err:
                if (
                    not _local_route_unreachable(err)
                    or _approvals(hass, entry) != asked
                ):
                    raise
                # The local route never opened and nobody was asked to approve
                # it: the pinned network route below may still reach the panel.
                _LOGGER.info(
                    "Device setup on %s: the local setup route failed (%s); "
                    "trying network ADB",
                    entry.title,
                    current.get("local_route", err),
                )
                target = None
                fell_back = True
                scope.reschedule(asyncio.get_running_loop().time() + 45)
            signer = None
            current["route"] = "network" if target is None else "local"
            if target is None:
                uses_network_adb = True
                credential = await async_get_durable_adb_credential(hass)
                pinned = await async_pin_entry_target(
                    hass, coordinator.client.address, health, entry.unique_id
                )
                if pinned is None:
                    return _not_finished(entry, "network ADB: no proved address")
                if await manager.async_find_active(address, pinned.pinned.stored_value):
                    return _not_finished(entry, "an install is running on the panel")
                probe = await async_probe_install_target(
                    pinned.pinned, credential.signer
                )
                target = probe.adb_target(pinned.pinned)
                if fell_back and target is not None:
                    # The address must still be the panel a local route
                    # proved, even across a reconnect.
                    _require_proved_panel(hass, entry, target)
                if probe.state is not InstallTargetState.INSTALLED or target is None:
                    return _not_finished(
                        entry,
                        f"network ADB: the panel answered {probe.state.value}",
                        next_step=(
                            _ADB_UNREACHABLE_NEXT_STEP
                            if probe.state is InstallTargetState.ADB_UNREACHABLE
                            else None
                        ),
                    )
                await async_revalidate_install_target(hass, pinned)
                if (
                    hass.config_entries.async_get_entry(entry.entry_id) is not entry
                    or entry.unique_id != health.discovery_id
                    or entry.data[CONF_ADDRESS] != address
                    or await manager.async_find_active(
                        address, pinned.pinned.stored_value
                    )
                ):
                    return _not_finished(entry, "the panel changed while checked")
                signer = credential.signer
            elif any(
                not receipt.is_terminal
                and address in (receipt.target.address, receipt.target.pinned_address)
                for receipt in await manager.async_list()
            ):
                return _not_finished(entry, "an install of the panel is not finished")
            if (
                hass.config_entries.async_get_entry(entry.entry_id) is not entry
                or entry.data[CONF_ADDRESS] != address
            ):
                return _not_finished(entry, "the panel changed while checked")
            device = await adb._async_connect(target, signer, authorize=False)
            root = await _async_identity_root(device, target) in (
                adb.AdbRootMode.ROOT_ADBD,
                adb.AdbRootMode.ROOT_SU,
            )
            if health.home_pending:
                # Only initial setup's durable pending intent permits a HOME
                # takeover here. Explicit handback clears it, across reloads.
                chooser = await _async_repair_app_permissions(
                    device,
                    target,
                    package,
                    LAUNCH_COMPONENTS[package][-1],
                    deferred_setup=True,
                    report_denials=turned_off_reporter(hass, entry.entry_id),
                )
            claiming = True
            claim = await async_admin_claim(device, target, package)
            claiming = False
            admin, home = claim.active, claim.home
            if (
                health.home_pending
                and chooser != "other_home"
                and target.local_commands is None
                and _another_launcher(home, package)
            ):
                # Only needed when the claim itself did not show the refusal.
                offered = await _async_home_offered(device, package)
            if admin and vendor and not health.home_pending and home in own_homes:
                # Native completion can finish HOME before this pass. Finish
                # vendor commissioning only while the app still owns HOME;
                # a deliberate handback is never undone.
                await _async_vendor_setup(device, target)
    except (
        AdbCredentialError,
        InstallNetworkError,
        InstallJobError,
        HaPaneldError,
        adb.InstallAdbError,
        adb._MalformedAdbResponse,
        adb._UnsafeAdbPacket,
        *adb._ADB_EXCEPTIONS,
        OSError,
        TimeoutError,
    ) as err:
        if (
            not (uses_network_adb or getattr(err, "via_network_adb", False))
            and current["route"] == "local"
            and "local_route" not in current
        ):
            # Failed on the local route after it was chosen: say where, before
            # any return, a pending approval's included.
            current["local_route"] = "after the route opened: " + (
                local_adb.failure_note(err)
            )
        # Admin readback alone cannot finish a pass whose vendor I/O failed.
        if not approval and local_adb.approval_pending(err):
            # Kept with the other tries: the Repair raised next reports it.
            _not_finished(entry, f"approval pending on the panel: {type(err).__name__}")
            raise SetupApprovalPending from err
        next_step = (
            "Setup could not finish. Check the panel for a setup or approval prompt, "
            "then select Submit."
        )
        network = uses_network_adb or getattr(err, "via_network_adb", False)
        if (
            isinstance(err, adb.InstallAdbError)
            and err.code is adb.InstallAdbErrorCode.TARGET_UNREACHABLE
        ):
            next_step = (
                _ADB_UNREACHABLE_NEXT_STEP
                if network
                else _LOCAL_APPROVAL_NEXT_STEP
                if _approvals(hass, entry) != asked
                else _LOCAL_FAILED_NEXT_STEP
            )
        route = "network ADB" if network else "local route"
        return _not_finished(
            entry,
            f"{route}: {type(err).__name__}: {err}",
            next_step=next_step,
            admin=_helper_refusal(err, claiming),
        )
    finally:
        try:
            await adb._async_close(device)
        finally:
            release_panel_operation(hass, entry.entry_id)
    if not admin:
        return _not_finished(
            entry,
            "Android did not read the device admin back",
            next_step=(
                "Android did not confirm the device administrator. "
                "Allow the request on the panel if it appears, then select Submit."
            ),
            admin=None if claim is None else claim.details,
        )
    if hass.config_entries.async_get_entry(entry.entry_id) is not entry:
        return None
    # A home-screen request still pending after the claim is not finished.
    await coordinator.async_refresh()
    fresh = coordinator.data
    if (
        fresh is None
        or not coordinator.last_update_success
        or fresh.health.discovery_id != health.discovery_id
    ):
        return _not_finished(entry, "the panel did not answer after the claim")
    kept = False
    if fresh.health.home_pending:
        home = "" if claim is None else claim.home
        # Android was asked and still names another launcher, or never lists
        # the panel app as a home screen: no request is left to finish.
        kept = _another_launcher(home, package) and (
            chooser == "other_home" or offered is False
        )
        if not kept:
            return _not_finished(
                entry,
                "the panel still reports its home-screen request pending",
                next_step=(
                    "The home-screen request is still pending. "
                    "Finish the request on the panel, then select Submit."
                ),
                home={
                    "home_chooser": chooser or "not run",
                    "home_readback": home or "unread",
                    "home_listed": _listed(offered),
                },
            )
        _LOGGER.info(
            "Device setup on %s finished without the home screen: Android keeps "
            "%s (%s, panel app listed as a home screen: %s)",
            entry.title,
            home,
            chooser,
            _listed(offered),
        )
    return {
        "did": health.discovery_id,
        "package": package,
        "version_code": health.version_code,
        "root": root,
        **({"home_screen": HOME_SCREEN_KEPT} if kept else {}),
    }


def _listed(offered: bool | None) -> str:
    return "not read" if offered is None else "yes" if offered else "no"


def _another_launcher(home: str, package: str) -> bool:
    """Whether HOME reads back as one component of another app.

    Android's chooser (``android/…``) is not: the owner can still pick there.
    Nor is Settings' ``FallbackHome``, which Android shows only until the
    panel unlocks after a boot.
    """
    owner, slash, name = home.partition("/")
    return (
        bool(slash and owner and name)
        and owner not in (package, "android")
        and not name.endswith("FallbackHome")
        and not any(character.isspace() for character in home)
    )


async def _async_home_offered(device: AdbDeviceAsync, package: str) -> bool | None:
    """Whether Android lists the panel app as a home screen; None when unread."""
    from secrets import token_hex

    from . import adb_protocol as adb

    nonce = token_hex(16)
    command = "; ".join(
        (
            f"echo HAPANELD_HOMES_BEGIN:{nonce}",
            "homes=$(cmd package query-activities --brief "
            "-a android.intent.action.MAIN -c android.intent.category.HOME "
            "2>/dev/null); status=$?",
            # A listing starts "No activities found" or "N activities found:";
            # anything else (an error, even with exit 0) is unread.
            "first=$(printf '%s\\n' \"$homes\" | sed -n 1p)",
            f'case "$status:$homes" in 0:*"{package}/"*) echo offered ;; '
            '0:*) case "$first" in "No activities found"|'
            '[0-9]*" activities found:") echo absent ;; *) echo unknown ;; esac ;; '
            "*) echo unknown ;; esac",
            f"echo HAPANELD_HOMES_END:{nonce}:0",
        )
    )
    try:
        lines, status = adb._parse_single_section(
            await adb._async_shell(
                device, command, read_timeout=adb._READ_TIMEOUT_SECONDS
            ),
            prefix="HOMES",
            nonce=nonce,
        )
    except adb._MalformedAdbResponse:
        return None
    if status != 0 or len(lines) != 1:
        return None
    return {"offered": True, "absent": False}.get(lines[0])


def _without_identity(record: Any, *, redact: bool) -> Any:
    """The recorded pass, or an entry's older marker such as ``adopt``.

    The panel's identity goes only in a sent report.
    """
    if not (redact and isinstance(record, dict)):
        return record
    return {key: value for key, value in record.items() if key != "did"}


class DeviceSetupFlow(RepairReportFlow):
    """Run the pass once, now, because the owner confirmed it."""

    # The owed pass the open Send confirmation was built for.
    _confirmed_pass: object | None = None

    def __init__(self, entry_id: str) -> None:
        self._entry_id = entry_id

    def _owed_pass(self) -> object | None:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        return None if entry is None else _debt(entry)

    async def async_step_send_report(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Send only a report built for the pass owed now.

        A confirmation opened before that pass ended (withdrawn, stopped,
        finished) is built again, so its old try is never uploaded.
        """
        owed = self._owed_pass()
        if user_input is not None and owed is not self._confirmed_pass:
            user_input = None
        if user_input is None:
            self._confirmed_pass = owed
        return await super().async_step_send_report(user_input)

    def report_entry_id(self) -> str | None:
        return self._entry_id

    def report_details(self, *, redact: bool) -> dict[str, Any]:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        data = entry.data if entry is not None else {}
        return {
            "device_setup": {
                "owed": data.get(CONF_DEVICE_SETUP_OWED),
                "running": _running(self.hass, self._entry_id) is not None,
                "last_finished": _without_identity(
                    data.get(CONF_DEVICE_SETUP), redact=redact
                ),
                "tries_kept": (
                    f"the latest {SETUP_ATTEMPTS} since Home Assistant started"
                ),
                # Android's answer to the newest try's device admin claim.
                "newest_attempt": attempt_details(self.hass, self._entry_id),
            }
        }

    def report_events(self) -> list[dict[str, Any]]:
        return list(recent_tries(self._entry_id))

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        # Core passes issue metadata here; only a chosen option acts.
        from .device import panel_display_name

        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None or entry.domain != DOMAIN:
            return await self.async_step_confirm_setup()
        return self.async_show_menu(
            step_id="init",
            menu_options=["confirm_setup", *SEND_STEPS, "stop_asking"],
            description_placeholders={
                "panel": panel_display_name(self.hass, entry),
                "learn_more_url": _learn_more_url(),
            },
        )

    async def async_step_stop_asking(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Leave the panel as it is; nothing is sent to it."""
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if (
            entry is None
            or entry.domain != DOMAIN
            or update_unconfirmed(self.hass, entry)
        ):
            return await self.async_step_confirm_setup()
        async_stop_asking(self.hass, entry)
        return self.async_create_entry(data={})

    async def async_step_confirm_setup(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        from .device import panel_display_name

        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None or entry.domain != DOMAIN:
            ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
            return self.async_abort(
                reason="entry_removed",
                description_placeholders={"learn_more_url": _learn_more_url()},
            )
        if update_unconfirmed(self.hass, entry):
            # A dialog opened before the update failed: the pass now belongs
            # to the update's Repair, and what is owed stays for its Try again.
            return self.async_abort(
                reason="update_unconfirmed",
                description_placeholders={
                    "panel": panel_display_name(self.hass, entry),
                    "learn_more_url": _learn_more_url(),
                },
            )
        errors: dict[str, str] = {}
        reason = ""
        if user_input is not None:
            coordinator = _coordinator(entry)
            if _running(self.hass, self._entry_id) is not None:
                errors["base"] = "panel_busy"
            elif coordinator is None:
                errors["base"] = "panel_not_ready"
                reason = "the panel is not loaded in Home Assistant"
            else:
                _LAST_REASON.pop(entry.entry_id, None)
                # The owner asked: a panel that wants approval on its screen
                # for each shell is waited on.
                record = await async_attempt(
                    self.hass,
                    entry,
                    coordinator,
                    approval=True,
                    refresh=True,
                    abandon=lambda: update_unconfirmed(self.hass, entry),
                )
                if update_unconfirmed(self.hass, entry):
                    # An update failed while the panel was read: its Repair
                    # now owns the pass, finished or not.
                    return await self.async_step_confirm_setup()
                if record is not None:
                    if (
                        self.hass.config_entries.async_get_entry(entry.entry_id)
                        is entry
                    ):
                        _async_finished(self.hass, entry, record, True)
                    return self.async_create_entry(data={})
                errors["base"] = "panel_not_ready"
                reason = _LAST_REASON.pop(entry.entry_id, "not recorded")
        return self.async_show_form(
            step_id="confirm_setup",
            data_schema=vol.Schema({}),
            description_placeholders={
                "panel": panel_display_name(self.hass, entry),
                "learn_more_url": _learn_more_url(),
                "reason": reason,
            },
            errors=errors,
            last_step=True,
        )
