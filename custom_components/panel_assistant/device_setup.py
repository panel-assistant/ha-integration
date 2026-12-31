"""The device setup pass, run only when the owner asked for it.

The pass finishes what the panel's first-run setup asked of Home Assistant:
the home-screen request it left pending (``home_pending``), the device admin
the app locks the screen with, and the panel model's own setup
(``vendor_provisioning.py``). It changes panel settings, so it runs only when
the owner asked for it: at the end of an install (the add-panel flow, once the
panel reports its setup complete), at the end of an update the owner started or
switched automatic updates on for, or when the owner confirms its Repair. A
poll or entry setup can observe that the panel finished on its own and settle
the debt without sending a command.

An operation records that it owes the pass (``CONF_DEVICE_SETUP_OWED``) before
it starts it, and the pass removes that record when it finishes. A pass the
panel cannot finish within its bounded wait, or one a restart or reload
interrupted, becomes one Repair, which runs it again only when confirmed. The
pass's last try is saved as it ends (``CONF_DEVICE_SETUP_LAST_TRY``), so that
Repair can still say after a restart why the setup did not finish.

An update that failed owes the pass as its last step, so the setup Repair
appears only once that update is confirmed: while its Repair exists, open or
ignored, that Repair is the only one, and its Try again finishes the setup
too. Clearing the update Repair's error is not confirmation either. The entry
then keeps every build the update named (``CONF_DEVICE_SETUP_AWAITS``) until a
poll finds the panel running them, and only then does the setup Repair appear.
Until then the update control, which offers the build again, is the way on;
its install owes and runs the pass afresh.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from secrets import token_hex
from typing import Any, Final

from adb_shell.adb_device_async import AdbDeviceAsync
from adb_shell.exceptions import (
    AdbConnectionError,
    AdbTimeoutError,
    TcpTimeoutException,
)
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from . import adb_protocol as adb
from . import local_adb
from . import local_commands as typed
from .adb_authorization import _install_network_error
from .adb_credentials import AdbCredentialError, async_get_durable_adb_credential
from .adb_protocol import _SERVICE_COMPONENT
from .app_identity import (
    DEVICE_ADMIN_RECEIVER,
    EQUIVALENT_HOME_COMPONENTS,
    LAUNCH_COMPONENTS,
)
from .client_errors import CannotConnectError, HaPaneldError
from .const import (
    CONF_DEVICE_SETUP,
    CONF_DEVICE_SETUP_AWAITS,
    CONF_DEVICE_SETUP_LAST_TRY,
    CONF_DEVICE_SETUP_OWED,
    CONF_INSTALL_APPS_PENDING,
    CONF_INSTALL_AREA_PENDING,
    DOMAIN,
    help_url,
)
from .failure_store import async_setup_update_pending
from .home_chooser import HOME_QUERY
from .install_adb import (
    _async_identity_root,
    _async_repair_app_permissions,
    _async_shelly_keeps_home_screen,
    _async_typed,
    _async_vendor_setup,
)
from .install_jobs import async_get_install_job_manager
from .install_network import (
    InstallNetworkError,
    async_pin_entry_target,
    async_revalidate_install_target,
)
from .install_receipt import InstallJobConflictError, InstallJobError
from .issue_ids import ISSUE_INSTALLER_FAILURE, panel_failure_issue_id
from .local_commands import LocalCommandRefused
from .panel_names import panel_display_name
from .panel_operations import (
    async_when_released,
    claim_panel_operation,
    panel_operation_active,
    release_panel_operation,
)
from .profile_schema import field_values
from .provisioning import InstallTargetState, async_probe_install_target
from .repairs_permission import turned_off_reporter
from .runtime import async_get_profile_library
from .saved_updates import updates_reached
from .shelly_overlay import (
    async_reconcile_shelly_overlay_issue,
    async_record_shelly_overlay,
    has_shelly_launcher,
    shelly_overlay_observed,
    shelly_overlay_shown,
)
from .status import web_viewer_too_old
from .transport_sessions import async_get_sessions
from .update_panel_install import (
    _PERMISSION_REPAIR_ATTEMPTS,
    _PERMISSION_REPAIR_RETRY_SECONDS,
)
from .vendor_provisioning import (
    SHELLY_LAUNCHER,
    ShellySetup,
    VendorResponseError,
    parse_shelly_overlay,
    shelly_overlay_set_command,
)
from .webview import supplied_profile_yaml

_LOGGER = logging.getLogger(__name__)

# How long an operation's pass waits for the panel to be ready: the same
# twelve tries, fifteen seconds apart, that the permission repair after an
# update allows the panel's ADB to answer again.
SETUP_ATTEMPTS = _PERMISSION_REPAIR_ATTEMPTS
SETUP_RETRY_SECONDS = _PERMISSION_REPAIR_RETRY_SECONDS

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
# Entry ids whose settle waits for Core to finish setting the entry up.
_DATA_SETTLE_WHEN_SET_UP = "device_setup_settle_when_set_up"


class SetupApprovalPending(Exception):
    """The panel asked someone at its screen to allow the pass's shell."""


class _SetupAttemptObsolete(Exception):
    """The request no longer authorizes another panel write."""


def device_setup_issue_id(entry_id: str) -> str:
    """One Repair per panel."""
    return f"{ISSUE_DEVICE_SETUP}_{entry_id}"


def home_screen_kept_issue_id(entry_id: str) -> str:
    """One notice per panel."""
    return f"{ISSUE_HOME_SCREEN_KEPT}_{entry_id}"


def _update_issue(hass: HomeAssistant, entry_id: str) -> ir.IssueEntry | None:
    """The panel's update Repair, of any kind, open or ignored."""
    return ir.async_get(hass).async_get_issue(
        DOMAIN, panel_failure_issue_id(f"update:{entry_id}")
    )


def update_unconfirmed(hass: HomeAssistant, entry_id: str) -> bool:
    """Whether the panel's last update still waits for confirmation.

    Its Repair exists, open or ignored, or the owner cleared that Repair's
    error before the panel ran the build it named.
    """
    entry = hass.config_entries.async_get_entry(entry_id)
    return _update_issue(hass, entry_id) is not None or (
        entry is not None and CONF_DEVICE_SETUP_AWAITS in entry.data
    )


def _without_awaited(data: Any) -> dict[str, Any]:
    """Entry data no longer waiting for a cleared update."""
    return {
        key: value for key, value in data.items() if key != CONF_DEVICE_SETUP_AWAITS
    }


def _without_debt(data: Any) -> dict[str, Any]:
    """Entry data with the owed pass, and all that is kept with it, settled."""
    return {
        key: value
        for key, value in data.items()
        if key
        not in (
            CONF_DEVICE_SETUP_OWED,
            CONF_DEVICE_SETUP_AWAITS,
            CONF_DEVICE_SETUP_LAST_TRY,
        )
    }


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
    # An operation that asked for its pass while this one runs, as
    # ``async_start`` was given it: (after, retry).
    asked: tuple[asyncio.Task[Any] | None, bool] | None = None
    # Unfinished work of earlier such requests, which a newer ``after``
    # replaced: that pass waits for it too, but takes no answer from it.
    unfinished: tuple[asyncio.Task[Any], ...] = ()
    # A try of this pass has pressed Home to answer Android's chooser. The owner
    # may be using that chooser since, so later tries leave it open.
    home_asked: bool = False


def _runs(hass: HomeAssistant) -> dict[str, _Run]:
    runs: dict[str, _Run] = hass.data.setdefault(DOMAIN, {}).setdefault(_DATA_RUNS, {})
    return runs


def _running(hass: HomeAssistant, entry_id: str) -> _Run | None:
    run = _runs(hass).get(entry_id)
    return run if run is not None and run.task is not None else None


@callback
def running_task(hass: HomeAssistant, entry_id: str) -> asyncio.Task[Any] | None:
    """Return this panel's in-flight device setup task, if any."""
    run = _running(hass, entry_id)
    if run is None or run.task is None or run.task.done():
        return None
    return run.task


def _coordinator(entry: ConfigEntry) -> Any:
    """The loaded entry's panel coordinator, or None before setup or after unload."""
    return getattr(getattr(entry, "runtime_data", None), "coordinator", None)


@callback
def async_replace_awaited(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """A later update was delivered: it no longer waits for the cleared one."""
    if CONF_DEVICE_SETUP_AWAITS in entry.data:
        hass.config_entries.async_update_entry(entry, data=_without_awaited(entry.data))
        _async_settle(hass, entry.entry_id)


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
    that was still awaited stays awaited (``async_replace_awaited``).
    """
    data = dict(entry.data)
    owed = data.get(CONF_DEVICE_SETUP_OWED)
    # An install does not take the pass from a failed update that is still
    # unconfirmed: its Repair stands, or a cleared one still waits for its
    # build, and only that build or the Repair's Try again settles it.
    unconfirmed = reason == OWED_INSTALL and update_unconfirmed(hass, entry.entry_id)
    if owed != OWED_INSTALL and not (unconfirmed and owed == OWED_UPDATE):
        # The first reason recorded stays; both owe the same pass.
        data[CONF_DEVICE_SETUP_OWED] = reason
    if replace_awaited and not unconfirmed:
        # A delivered install or update replaces the cleared update awaited.
        data.pop(CONF_DEVICE_SETUP_AWAITS, None)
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
    hass.config_entries.async_update_entry(entry, data=_without_debt(entry.data))
    _debt_settled(entry.entry_id)
    _forget_tries(entry.entry_id)
    if (refreshed := hass.config_entries.async_get_entry(entry.entry_id)) is not None:
        async_reconcile_shelly_overlay_issue(hass, refreshed)


@callback
def async_stop_asking(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """The owner chose to leave the panel as it is: forget what is owed.

    Nothing is sent to the panel and nothing is retried; the next install or
    update the owner starts owes the pass again. A pass already running sees
    nothing owed at its next try and stops.
    """
    if CONF_DEVICE_SETUP_OWED in entry.data:
        hass.config_entries.async_update_entry(entry, data=_without_debt(entry.data))
    run = _running(hass, entry.entry_id)
    if run is not None:
        run.generation += 1
    ir.async_delete_issue(hass, DOMAIN, device_setup_issue_id(entry.entry_id))
    _debt_settled(entry.entry_id)
    _forget_tries(entry.entry_id)
    if (refreshed := hass.config_entries.async_get_entry(entry.entry_id)) is not None:
        async_reconcile_shelly_overlay_issue(hass, refreshed)


@callback
def async_start(
    hass: HomeAssistant,
    entry: ConfigEntry,
    *,
    after: asyncio.Task[Any] | None = None,
    unfinished: tuple[asyncio.Task[Any], ...] = (),
    retry: bool = False,
) -> None:
    """Run the pass an operation recorded as owed, once, with a bounded wait.

    ``after`` is work the pass must not overlap (an update's grant repair, or
    the refresh that confirms a retried update): the pass counts as running
    from now and starts its tries when that ends. Work that answers False did
    not confirm the update, which keeps what is owed. ``unfinished`` is earlier
    work to wait for whatever it answers. ``retry`` is the update
    Repair's Try again, the one caller that may run the pass while that
    Repair still stands.
    """
    if CONF_DEVICE_SETUP_OWED not in entry.data:
        return
    if (running := _running(hass, entry.entry_id)) is not None:
        # That pass ends before its next try, and this request gets its own.
        # With nothing to wait for itself, it keeps an earlier request's
        # unfinished work as its own, but not the answer of one that is over.
        earlier = running.asked[0] if running.asked is not None else None
        if earlier is not None and not earlier.done():
            if after is None:
                after = earlier
            else:
                unfinished = (*unfinished, earlier)
        running.unfinished = tuple(
            task
            for task in dict.fromkeys((*running.unfinished, *unfinished))
            if task is not after and not task.done()
        )
        running.asked = (after, retry)
        return
    run = _runs(hass).setdefault(entry.entry_id, _Run())
    run.task = entry.async_create_background_task(
        hass,
        _async_run(hass, entry.entry_id, run, after, unfinished, retry=retry),
        f"{DOMAIN} device setup for {entry.title}",
    )


@callback
def async_request(hass: HomeAssistant, entry: ConfigEntry, reason: str) -> None:
    """An owner-started install or update: record the pass, then run it."""
    async_mark_owed(hass, entry, reason)
    if entry.state is ConfigEntryState.UNLOAD_IN_PROGRESS and entry.unique_id:
        # The reinstalled app's new identity is reloading the entry, and the
        # unload would cancel a pass started now.
        async_request_at_setup(hass, entry.unique_id)
        return
    async_start(hass, entry)


@callback
def async_request_at_setup(hass: HomeAssistant, unique_id: str) -> None:
    """An install whose entry is replaced or reloading: its pass starts at setup."""
    pending: set[str] = hass.data.setdefault(DOMAIN, {}).setdefault(
        _DATA_START_AT_SETUP, set()
    )
    pending.add(unique_id)


@callback
def async_reconcile(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Resolve an interrupted pass from current evidence or offer the Repair.

    Entry setup itself sends nothing, except when handing off an owner-started
    install that created an entry over an Ignored one or that reloaded its own.
    """
    pending: set[str] | None = hass.data.get(DOMAIN, {}).get(_DATA_START_AT_SETUP)
    if pending and entry.unique_id in pending:
        pending.discard(entry.unique_id)
        async_request(hass, entry, OWED_INSTALL)
        return
    if CONF_DEVICE_SETUP_OWED not in entry.data or _running(hass, entry.entry_id):
        return
    if panel_operation_active(hass, entry.entry_id):
        # Reloaded during an update: nobody can finish the setup until it ends.
        async_when_released(
            hass, entry.entry_id, lambda: _async_settle(hass, entry.entry_id)
        )
    elif not async_observe_completion(hass, entry):
        async_raise_issue(hass, entry)


@callback
def async_observe_completion(
    hass: HomeAssistant, entry: ConfigEntry, *, submitting: _Run | None = None
) -> bool:
    """Settle an owed pass on fresh native evidence, without a panel command."""
    coordinator = _coordinator(entry)
    if (
        CONF_DEVICE_SETUP_OWED not in entry.data
        or hass.config_entries.async_get_entry(entry.entry_id) is not entry
        or panel_operation_active(hass, entry.entry_id)
        or _running(hass, entry.entry_id) is not submitting
        or coordinator is None
        or not coordinator.reports_device_setup_complete
    ):
        return False
    hass.config_entries.async_update_entry(entry, data=_without_debt(entry.data))
    ir.async_delete_issue(hass, DOMAIN, device_setup_issue_id(entry.entry_id))
    _debt_settled(entry.entry_id)
    _forget_tries(entry.entry_id)
    return True


@callback
def async_observe_home(hass: HomeAssistant, entry: ConfigEntry, health: Any) -> None:
    """End the home-screen notice once the panel no longer asks to be HOME.

    The owner chose the panel app as the home screen, or handed it back. The
    record forgets it too, so the owner is told again if Android ever keeps
    another launcher after that.
    """
    record = entry.data.get(CONF_DEVICE_SETUP)
    if (
        not isinstance(record, dict)
        or record.get("home_screen") != HOME_SCREEN_KEPT
        or not health.home_pending_known
        or health.home_pending
    ):
        return
    ir.async_delete_issue(hass, DOMAIN, home_screen_kept_issue_id(entry.entry_id))
    record = {key: value for key, value in record.items() if key != "home_screen"}
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_DEVICE_SETUP: record}
    )


def _update_unconfirmed_error(hass: HomeAssistant, entry_id: str) -> str | None:
    """Finish setting up's error while the panel's update is unconfirmed."""
    if not update_unconfirmed(hass, entry_id):
        return None
    if _update_issue(hass, entry_id) is not None:
        return "panel_update_unverified"
    return "panel_update_pending"


@callback
def async_raise_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Ask the owner to confirm the pass the panel was not ready for.

    Not while the panel's update is unconfirmed: that one problem keeps one
    Repair, the update's, and its Try again runs the pass.
    """
    if update_unconfirmed(hass, entry.entry_id):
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


def _current_entry(
    hass: HomeAssistant, entry_id: str, did: str | None, address: str | None
) -> ConfigEntry | None:
    entry = hass.config_entries.async_get_entry(entry_id)
    if (
        entry is None
        or entry.domain != DOMAIN
        or entry.unique_id != did
        or entry.data.get(CONF_ADDRESS) != address
    ):
        return None
    return entry


@callback
def _async_settle(hass: HomeAssistant, entry_id: str) -> None:
    """Fold the setup Repair into an unconfirmed update, or show it alone.

    Shown once the update is confirmed with the pass still owed and nothing
    about to run it: no pass running, and no operation that may start one
    when it ends.
    """
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None:
        return
    if update_unconfirmed(hass, entry_id):
        ir.async_delete_issue(hass, DOMAIN, device_setup_issue_id(entry_id))
        return
    if CONF_DEVICE_SETUP_OWED not in entry.data or _running(hass, entry_id):
        return
    if entry.state is ConfigEntryState.SETUP_IN_PROGRESS:
        # Confirmed after the entry's setup looked, before Core loaded it.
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
    """Settle again once Core has finished setting the entry up, loaded or not."""
    waiting: set[str] = hass.data.setdefault(DOMAIN, {}).setdefault(
        _DATA_SETTLE_WHEN_SET_UP, set()
    )
    if entry.entry_id in waiting:
        return
    waiting.add(entry.entry_id)

    @callback
    def changed() -> None:
        if entry.state is ConfigEntryState.SETUP_IN_PROGRESS:
            return
        if entry.entry_id not in waiting:
            return
        waiting.discard(entry.entry_id)
        # Core is calling its listeners from this list: leave it whole.
        hass.loop.call_soon(stop)
        _async_settle(hass, entry.entry_id)

    stop = entry.async_on_state_change(changed)


@callback
def async_follow_update_repairs(hass: HomeAssistant) -> CALLBACK_TYPE:
    """Keep each panel's setup Repair in step with its update Repair."""

    @callback
    def changed(event: Event[ir.EventIssueRegistryUpdatedData]) -> None:
        issue_id = event.data["issue_id"]
        if event.data["domain"] != DOMAIN or not issue_id.startswith(
            f"{ISSUE_INSTALLER_FAILURE}_"
        ):
            return
        for entry in hass.config_entries.async_entries(DOMAIN):
            if panel_failure_issue_id(f"update:{entry.entry_id}") == issue_id:
                if event.data["action"] == "create":
                    # Raised again, by any route (a failed update, a Retry's
                    # hold): a Try again that started before it gives way.
                    async_update_failed(hass, entry.entry_id)
                # A new failed update's Repair keeps the builds a cleared one
                # awaits: a WebView-only failure names only the running build.
                _async_settle(hass, entry.entry_id)
                return

    return hass.bus.async_listen(ir.EVENT_REPAIRS_ISSUE_REGISTRY_UPDATED, changed)


@callback
def async_await_update(
    hass: HomeAssistant,
    entry: ConfigEntry,
    builds: list[dict[str, Any]],
    apk_pending: bool,
) -> None:
    """The owner cleared the update Repair's error before the update was confirmed.

    Clearing it dismisses the Repair; it does not confirm the update. The pass
    that update owes stays hidden until the panel runs every build it named,
    and every build an earlier cleared Repair named: a later WebView-only
    failure names only the build already running. A debt an install left is
    the install's own, unless an APK the panel has not proved keeps every pass
    fenced: then it waits for the same builds.
    """
    owed = entry.data.get(CONF_DEVICE_SETUP_OWED)
    if owed is None or (owed != OWED_UPDATE and not apk_pending):
        return
    previous = entry.data.get(CONF_DEVICE_SETUP_AWAITS)
    awaited = list(previous) if isinstance(previous, list) else []
    for build in builds:
        if build not in awaited:
            awaited.append(build)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_DEVICE_SETUP_AWAITS: awaited}
    )


@callback
def async_try_again_confirmed_awaited(hass: HomeAssistant, entry_id: str) -> None:
    """Try again proved the panel runs every build a cleared update awaits.

    Its reach rule counted those builds. Called once the pass it runs is
    started, so the settle sees it running.
    """
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is not None and CONF_DEVICE_SETUP_AWAITS in entry.data:
        hass.config_entries.async_update_entry(entry, data=_without_awaited(entry.data))
        _async_settle(hass, entry_id)


async def async_confirm_awaited_update(
    hass: HomeAssistant,
    entry: ConfigEntry,
    health: Any,
    is_current: Callable[[], bool] | None = None,
) -> None:
    """A poll confirms the update the owner cleared once the panel runs its build.

    Judged as the update's own report is (``updates_reached``: every build it
    named), and, as the pass itself is fenced, with no APK left that the
    running app does not match. The setup Repair then shows if the pass is
    still owed.
    """
    awaited = entry.data.get(CONF_DEVICE_SETUP_AWAITS)
    if not isinstance(awaited, list) or not updates_reached(
        awaited, health.version, health.version_code
    ):
        return
    if await async_setup_update_pending(hass, entry.entry_id, health):
        return
    if (
        (is_current is not None and not is_current())
        or hass.config_entries.async_get_entry(entry.entry_id) is not entry
        or entry.data.get(CONF_DEVICE_SETUP_AWAITS) != awaited
    ):
        return
    hass.config_entries.async_update_entry(entry, data=_without_awaited(entry.data))
    _async_settle(hass, entry.entry_id)


@callback
def _async_finished(
    hass: HomeAssistant,
    entry_id: str,
    did: str | None,
    address: str | None,
    record: dict[str, Any],
    settled: bool,
) -> bool:
    """Commit a verified result to the current entry for the same panel."""
    entry = _current_entry(hass, entry_id, did, address)
    if entry is None:
        return False
    previous = entry.data.get(CONF_DEVICE_SETUP)
    if record.get("home_screen") != HOME_SCREEN_KEPT:
        ir.async_delete_issue(hass, DOMAIN, home_screen_kept_issue_id(entry_id))
    elif not (
        isinstance(previous, dict) and previous.get("home_screen") == HOME_SCREEN_KEPT
    ):
        ir.async_create_issue(
            hass,
            DOMAIN,
            home_screen_kept_issue_id(entry_id),
            is_fixable=False,
            is_persistent=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_HOME_SCREEN_KEPT,
            learn_more_url=help_url("repair", issue=ISSUE_HOME_SCREEN_KEPT),
            translation_placeholders={
                "panel": panel_display_name(hass, entry),
                "help_url": help_url("repair", issue=ISSUE_HOME_SCREEN_KEPT),
            },
            data={"entry_id": entry_id},
        )
    data = {**entry.data, CONF_DEVICE_SETUP: record}
    if settled:
        data = _without_debt(data)
        _forget_tries(entry_id)
        ir.async_delete_issue(hass, DOMAIN, device_setup_issue_id(entry_id))
        _debt_settled(entry_id)
    if data != dict(entry.data):
        hass.config_entries.async_update_entry(entry, data=data)
    return True


@callback
def async_update_failed(hass: HomeAssistant, entry_id: str) -> None:
    """A later update failure ends a running pass's Try again authority."""
    if (run := _runs(hass).get(entry_id)) is not None:
        run.held = False
        if run.asked is not None:
            run.asked = (run.asked[0], False)


async def _async_run(
    hass: HomeAssistant,
    entry_id: str,
    run: _Run,
    after: asyncio.Task[Any] | None = None,
    unfinished: tuple[asyncio.Task[Any], ...] = (),
    *,
    retry: bool = False,
) -> None:
    """Try the pass a bounded number of times, then leave the Repair."""
    # The task starts eagerly: its first try runs before ``async_start`` has it.
    run.task = asyncio.current_task()
    # Only Try again runs the pass while its update Repair still stands; any
    # other caller that finds the update unconfirmed leaves the pass to it.
    # Judged as the caller starts the pass, before any wait for grants.
    run.held = retry and update_unconfirmed(hass, entry_id)
    next_pass: Callable[[], None] | None = None

    def left_to_update() -> bool:
        if run.held or not update_unconfirmed(hass, entry_id):
            return False
        if not handed_over():
            # Settled once this run ends: the setup Repair folds into the
            # update's.
            hass.loop.call_soon(_async_settle, hass, entry_id)
        return True

    def handed_over() -> bool:
        nonlocal next_pass
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or run.asked is None:
            return False
        # An operation ended while this pass ran: it gets a pass of its own,
        # with its own tries, as this run ends.
        after, retry = run.asked
        next_pass = partial(
            async_start,
            hass,
            entry,
            after=after,
            unfinished=run.unfinished,
            retry=retry,
        )
        return True

    try:
        if unfinished:
            await asyncio.wait(unfinished)
        if after is not None:
            await asyncio.wait((after,))
            if after.cancelled():
                # Unloaded meanwhile: what is owed stays recorded, and the
                # entry's next setup turns it into the Repair.
                return
            if (error := after.exception()) is not None:
                # The pass still runs, as it does after any work it waited for.
                _LOGGER.warning(
                    "Work device setup waited for failed on %s",
                    entry_id,
                    exc_info=error,
                )
            elif after.result() is False:
                # Not confirmed: the update keeps what is owed. Settled once
                # this run ends, in case its Repair went meanwhile, cleared
                # with nothing left to wait for.
                if not handed_over():
                    hass.loop.call_soon(_async_settle, hass, entry_id)
                return
        attempt = 0
        while attempt < SETUP_ATTEMPTS:
            if attempt:
                await asyncio.sleep(SETUP_RETRY_SECONDS)
            attempt += 1
            if handed_over():
                return
            entry = hass.config_entries.async_get_entry(entry_id)
            if entry is None or CONF_DEVICE_SETUP_OWED not in entry.data:
                # Removed, or the Repair finished it meanwhile.
                return
            if left_to_update():
                return
            coordinator = _coordinator(entry)
            if coordinator is None:
                # Not loaded: what is owed stays recorded, and the entry's
                # next setup turns it into the Repair.
                return
            generation = run.generation
            did, address = entry.unique_id, entry.data.get(CONF_ADDRESS)
            try:
                record = await async_attempt(
                    hass,
                    entry,
                    coordinator,
                )
            except SetupApprovalPending:
                # An older panel can require approval for each local command.
                # Leave the Repair after one prompt.
                break
            if record is None:
                continue
            if left_to_update():
                # An update failed while the panel was set up: its Repair
                # now owns the pass, finished or not.
                return
            settled = generation == run.generation
            if not _async_finished(hass, entry_id, did, address, record, settled):
                continue
            if settled:
                return
            # Another operation asked while this one ran: its pass gets the
            # full wait of its own.
            attempt = 0
            run.home_asked = False
        entry = hass.config_entries.async_get_entry(entry_id)
        if (
            entry is not None
            and CONF_DEVICE_SETUP_OWED in entry.data
            and (coordinator := _coordinator(entry)) is not None
        ):
            # No poll settles the debt while this pass runs: ask the panel
            # whether it is complete before the owner is asked to finish it.
            generation = run.generation
            await coordinator.async_refresh()
            if handed_over():
                return
            entry = hass.config_entries.async_get_entry(entry_id)
            if (
                entry is not None
                and run.generation == generation
                and async_observe_completion(hass, entry, submitting=run)
            ):
                return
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
        async_keep_last_try(hass, entry_id)
        if next_pass is not None:
            # At once: a request in between would start a pass that does not
            # wait for the work this one's requests brought.
            next_pass()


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


# Each entry's latest tries, newest last, for the Repair's support report. In
# memory only: a restart starts the list again, and only the last try of an
# ended pass outlives it (``async_keep_last_try``).
_RECENT_TRIES: dict[str, deque[dict[str, str]]] = {}
# The try this task is running: who started it and the route it reached. Per
# task, not per entry: a second try that overlaps one in progress (and is
# turned away) must never relabel the first one's route.
_CURRENT_TRY: ContextVar[dict[str, str] | None] = ContextVar(
    "panel_assistant_device_setup_try", default=None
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


def _record_try(
    hass: HomeAssistant,
    entry_id: str,
    reason: str,
    extra: dict[str, str] | None = None,
) -> None:
    """Keep a try that did not finish, with the trigger and route it reached."""
    if hass.config_entries.async_get_entry(entry_id) is None:
        # Removed while it ran: its Repair is gone, so nothing is kept.
        return
    if _TRY_PASS.get() != _PASSES.get(entry_id, 0):
        # Its pass ended while it ran: the next pass's report starts clean.
        return
    _RECENT_TRIES.setdefault(entry_id, deque(maxlen=SETUP_ATTEMPTS)).append(
        {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            **(_CURRENT_TRY.get() or {"trigger": "unknown", "route": "not reached"}),
            "reason": reason,
            **(extra or {}),
        }
    )


_ADMIN_SCREEN_OFF_ROUTES: Final = frozenset(
    {"screen-timeout", "device-admin", "accessibility-lock", "vendor-rpc"}
)
_KNOWN_SCREEN_OFF_ROUTES: Final = frozenset(field_values("hardware.screen_off"))


def _profile_screen_off(document: str) -> str | None:
    """Return ``hardware.screen_off`` from a profile YAML document, if known."""
    import yaml  # type: ignore[import-untyped]

    try:
        parsed = yaml.safe_load(document)
    except yaml.YAMLError:
        return None
    if not isinstance(parsed, dict):
        return None
    hardware = parsed.get("hardware")
    if not isinstance(hardware, dict):
        return None
    route = hardware.get("screen_off")
    return (
        route if isinstance(route, str) and route in _KNOWN_SCREEN_OFF_ROUTES else None
    )


def _needs_device_admin(hass: HomeAssistant, entry_id: str, status: Any) -> bool:
    """Whether this panel's screen-off route can use Android's device admin.

    Prefers the app's own ``device_setup.admin_required`` (authoritative for
    live and custom profiles). Falls back to the panel's confirmed active
    profile YAML (never pending assignments or intents) when the app is older
    or status came over unauthenticated HTTP, and defaults to True when
    uncertain.
    """
    if status is not None and isinstance(
        required := getattr(status, "device_admin_required", None), bool
    ):
        return required

    webview = None if status is None else getattr(status, "webview", None)
    profile_id = None if webview is None else getattr(webview, "profile_id", None)
    library = async_get_profile_library(hass)
    if library is not None:
        document = library.active_yaml_for_entry(entry_id, profile_id)
    else:
        document = supplied_profile_yaml(profile_id)
    if document is not None and (route := _profile_screen_off(document)) is not None:
        return route in _ADMIN_SCREEN_OFF_ROUTES
    return True


async def async_admin_release(
    device: AdbDeviceAsync, target: Any, package: str
) -> AdminClaim:
    """Release an unneeded device admin if listed and return the HOME seen.

    Over the typed helper route, reads HOME with ``PA_OBSERVE move`` without
    invoking ``PA_ADMIN`` (the updated app releases an unneeded admin itself at
    startup). Over a shell route, broadcasts ``ReleaseDeviceAdminReceiver``
    only when Android currently lists the admin, then reads back status and
    HOME.
    """
    if target.local_commands is not None:
        fields = await _async_typed(target, typed.VERB_OBSERVE, "move")
        return AdminClaim(
            False,
            fields.get("home", ""),
            {"route": _ROUTE_HELPER, "readback": "admin not needed"},
        )
    route = _ROUTE_LOCAL_SHELL if target.local_shell is not None else _ROUTE_NETWORK
    listed = f"{package}/{DEVICE_ADMIN_RECEIVER.removeprefix(package)}:"

    def command(nonce: str) -> str:
        return "; ".join(
            (
                f"echo HAPANELD_ADMIN_BEGIN:{nonce}",
                adb.device_admin_release_command(package),
                # Capture exit status with stdout; keep stderr off the framed reply.
                "policy=$(dumpsys device_policy 2>/dev/null); result=$?",
                f'case "$result:$policy" in 0:*"{listed}"*) echo active ;; '
                "0:*) echo inactive ;; *) echo unknown ;; esac",
                f'echo "home:$({HOME_QUERY})"',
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
    if status != 0 or len(lines) != 2 or not lines[1].startswith("home:"):
        raise adb._MalformedAdbResponse("incomplete admin release reply")
    readback = lines[0]
    still_active = readback != "inactive"
    return AdminClaim(
        still_active,
        lines[1].removeprefix("home:"),
        {
            "route": route,
            "readback": (
                "admin not listed"
                if readback == "inactive"
                else "admin still listed"
                if readback == "active"
                else "admin readback unknown"
            ),
        },
    )


async def async_admin_claim(
    device: AdbDeviceAsync, target: Any, package: str
) -> AdminClaim:
    """Claim the device admin if absent; return its readback and the HOME seen.

    Only a successful, matching readback proves the admin, on either route.
    """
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


# The newest unfinished try per entry, for the setup Repair's support report,
# and the owed pass each belongs to. A pass is owed from the operation that
# records it until it is finished, withdrawn or stopped (``_debt_settled``);
# a try keeps its answer only for the pass it started under.
_LAST_ATTEMPT: dict[str, tuple[object, dict[str, Any]]] = {}
_DEBT: dict[str, object] = {}


def _debt(entry: ConfigEntry) -> object | None:
    """The pass the entry owes now, or None when nothing is owed."""
    if CONF_DEVICE_SETUP_OWED not in entry.data:
        return None
    return _DEBT.setdefault(entry.entry_id, object())


@callback
def async_forget_entry(entry_id: str) -> None:
    """A removed entry owes nothing: drop everything kept for its setup Repair.

    Core takes the entry out of its registry before the removal callback
    runs; a try still running sees that and records nothing when it returns.
    """
    _RECENT_TRIES.pop(entry_id, None)
    _PASSES.pop(entry_id, None)
    _debt_settled(entry_id)


def _debt_settled(entry_id: str) -> None:
    """What was owed went away: its tries are no longer anyone's to report."""
    _DEBT.pop(entry_id, None)
    _LAST_ATTEMPT.pop(entry_id, None)


@callback
def async_keep_last_try(hass: HomeAssistant, entry_id: str) -> None:
    """Save why a pass that just ended did not finish, once per pass.

    A pass that finished, or never got to a try, has nothing to save.
    """
    entry = hass.config_entries.async_get_entry(entry_id)
    tries = _RECENT_TRIES.get(entry_id)
    if entry is None or CONF_DEVICE_SETUP_OWED not in entry.data or not tries:
        return
    last: dict[str, Any] = dict(tries[-1])
    kept = _LAST_ATTEMPT.get(entry_id)
    # A try left waiting for approval leaves the answer of the one before it.
    if kept is not None and kept[1]["reason"] == last["reason"] and "admin" in kept[1]:
        last["admin"] = kept[1]["admin"]
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_DEVICE_SETUP_LAST_TRY: last}
    )


def attempt_details(hass: HomeAssistant, entry_id: str) -> dict[str, Any] | None:
    """The newest try that did not finish, if any.

    After a restart that is the last try of the last pass that ended before it.

    ``reason`` is the logged reason; ``admin`` is Android's answer to the
    device admin claim when the claim ran and the admin was not confirmed.
    Only a try of the pass the entry owes now: ``_debt_settled`` drops it
    when that pass finishes, is withdrawn, is stopped or settles natively, and
    a try that returns later keeps nothing.
    """
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None:
        return None
    if (kept := _LAST_ATTEMPT.get(entry_id)) is not None:
        return dict(kept[1])
    saved = entry.data.get(CONF_DEVICE_SETUP_LAST_TRY)
    return dict(saved) if isinstance(saved, dict) else None


def _helper_refusal(err: BaseException, claiming: bool) -> dict[str, str] | None:
    """The helper's refusal of the admin claim, as the claim's answer."""
    if not claiming or not isinstance(err, LocalCommandRefused):
        return None
    return {
        "route": _ROUTE_HELPER,
        "readback": f"helper refused: {err.refusal}",
        "dpm_set_active_admin": _HELPER_SILENT,
    }


def _approvals(hass: HomeAssistant, entry: ConfigEntry) -> int:
    """How many approval prompts the panel has shown, across its sessions."""
    return async_get_sessions(hass).approval_prompts.get(entry.entry_id, 0)


def _require_proved_panel(hass: HomeAssistant, entry: Any, target: Any) -> None:
    """The panel a local route last proved for this entry is the one ADB reached."""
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
    return (
        err.code is adb.InstallAdbErrorCode.TARGET_UNREACHABLE
        and not err.via_network_adb
        and not getattr(err, "network_opened", False)
        and not isinstance(err, LocalCommandRefused)
    )


async def async_awaits_web_viewer(coordinator: Any) -> bool:
    """Whether only the panel's WebView keeps its own setup from finishing.

    The status names a WebView without the bridge the dashboard needs. One that
    has the bridge but is too old to run the dashboard is named only by the
    panel's setup answers, which say so once every question is answered.
    """
    snapshot = getattr(coordinator, "data", None)
    if snapshot is None or snapshot.health.setup_complete:
        return False
    if web_viewer_too_old(snapshot.status):
        return True
    try:
        state = await coordinator.client.async_get_setup_state()
    except HaPaneldError:
        return False
    return bool(state.awaits_web_viewer)


async def async_attempt(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: Any,
    *,
    vendor: bool = True,
    approval: bool = False,
    refresh: bool = False,
    on_failure: Callable[[str], None] | None = None,
) -> dict[str, Any] | None:
    """Run the pass once; return its record when it finished.

    It acts on the coordinator's latest health, which the regular poll keeps
    current between an operation's tries; ``refresh`` reads it again first.

    A panel whose Android keeps another launcher as HOME finishes with its
    home-screen request still pending: nothing is left for the owner to finish
    there, and the record says so (``HOME_SCREEN_KEPT``).

    Finished means Android read the device admin back and the panel no longer
    reports its home-screen request pending: claimed here, or handed back by
    the owner meanwhile. Every operation's pass includes the vendor setup:
    an update interrupted before its own grant repair has not applied it, and
    writing the same vendor values again changes nothing. Waits on an on-panel
    approval only with ``approval`` (a confirmed Repair); otherwise a panel
    that asks for one raises SetupApprovalPending, so prompts never stack.
    """
    current_try = {
        # Only a confirmed Repair waits for approval on the panel.
        "trigger": "repair" if approval else "operation",
        "step": "before contact",
        "route": "not reached",
    }
    # Every caller runs in its own task (a Repair dialog, an operation's pass),
    # so this try's record is seen by its own results only.
    _CURRENT_TRY.set(current_try)
    _TRY_PASS.set(_PASSES.get(entry.entry_id, 0))
    entry_id, did = entry.entry_id, entry.unique_id
    # Every answer this try keeps belongs to the pass owed as it starts.
    debt = _debt(entry)
    address = entry.data.get(CONF_ADDRESS)
    run = _running(hass, entry_id)
    generation = None if run is None else run.generation
    had_runtime = _coordinator(entry) is coordinator

    def blocked(
        key: str,
        detail: str,
        *,
        admin: dict[str, str] | None = None,
        home: dict[str, str] | None = None,
    ) -> dict[str, Any] | None:
        owing = hass.config_entries.async_get_entry(entry_id)
        if owing is None or _debt(owing) is not debt:
            # Stopped, withdrawn or finished meanwhile: the answer is nobody's.
            admin = None
        if admin is None:
            _LOGGER.info("Device setup on %s did not finish: %s", entry.title, detail)
        else:
            _LOGGER.info(
                "Device setup on %s did not finish: %s; route: %s; "
                "dpm set-active-admin: %s; readback: %s",
                entry.title,
                detail,
                admin.get("route"),
                admin.get("dpm_set_active_admin"),
                admin.get("readback"),
            )
        if owing is not None and debt is not None and _debt(owing) is debt:
            local_route = current_try.get("local_route")
            _LAST_ATTEMPT[entry_id] = (
                debt,
                {
                    "at": dt_util.utcnow().isoformat(),
                    "reason": detail,
                    **({"local_route": local_route} if local_route else {}),
                    **({"admin": dict(admin)} if admin is not None else {}),
                    **(home or {}),
                },
            )
        _record_try(hass, entry_id, detail, home)
        if key == "panel_adb_unauthorized" and approval:
            # A delayed refusal may belong to a request the owner dismissed,
            # or to an earlier entry or coordinator for this panel.
            current = _current_entry(hass, entry_id, did, address)
            if current is None:
                key = "panel_identity_changed"
            elif (
                run is None
                or _running(hass, entry_id) is not run
                or run.generation != generation
                or CONF_DEVICE_SETUP_OWED not in current.data
            ):
                key = "panel_busy"
            elif current is not entry or (
                had_runtime and _coordinator(current) is not coordinator
            ):
                key = "panel_not_loaded"
        if on_failure is not None:
            on_failure(key)
        return None

    def require_current_attempt() -> None:
        current = _current_entry(hass, entry_id, did, address)
        if current is None:
            raise _SetupAttemptObsolete(
                "panel_identity_changed", "the panel changed while checked"
            )
        if current is not entry or (
            had_runtime and _coordinator(current) is not coordinator
        ):
            raise _SetupAttemptObsolete(
                "panel_not_loaded", "the entry reloaded before a setup command"
            )
        if run is not None and run.generation != generation:
            raise _SetupAttemptObsolete("panel_busy", "the setup request changed")
        if hass.is_stopping:
            raise _SetupAttemptObsolete("ha_stopping", "Home Assistant is stopping")

    if hass.is_stopping:
        return blocked("ha_stopping", "Home Assistant is stopping")
    if panel_operation_active(hass, entry.entry_id):
        return blocked("panel_busy", "another operation is changing the panel")
    if refresh:
        await coordinator.async_refresh()
    if approval and (key := _update_unconfirmed_error(hass, entry_id)):
        # Finish setting up opened before the update failed or was cleared:
        # it waits for that update, as its Repair would have, and so does
        # the panel's own report that setup is complete.
        return blocked(key, "the update this setup ends is not confirmed")
    if (
        refresh
        and approval
        and run is not None
        and run.generation == generation
        and async_observe_completion(hass, entry, submitting=run)
    ):
        return None
    if coordinator.identity_mismatch:
        return blocked(
            "panel_identity_changed", "the panel reports a different identity"
        )
    snapshot = coordinator.data
    health = None if snapshot is None else snapshot.health
    if health is None or not coordinator.last_update_success:
        return blocked("panel_unreachable", "the panel did not answer")
    if not health.discovery_id or health.discovery_id != did:
        return blocked(
            "panel_identity_changed", "the panel reports a different identity"
        )
    if not health.setup_complete:
        if await async_awaits_web_viewer(coordinator):
            return blocked(
                "panel_browser_engine",
                "the panel's own setup is not finished: its browser engine "
                "(WebView) cannot open the dashboard",
            )
        return blocked(
            "panel_setup_incomplete", "the panel's own setup is not finished"
        )
    if not coordinator.available:
        return blocked("panel_unreachable", "the panel is unavailable")
    package = health.package
    if package not in LAUNCH_COMPONENTS:
        return blocked("panel_app_unmanaged", "the panel runs an unmanaged app")
    assert package is not None
    if not address:
        return blocked("panel_connection_unavailable", "the panel address is missing")
    if run is not None and run.generation != generation:
        return blocked("panel_busy", "the setup request changed")
    if bool(hass.is_stopping):
        return blocked("ha_stopping", "Home Assistant is stopping")
    if not claim_panel_operation(hass, entry.entry_id):
        return blocked("panel_busy", "another operation is changing the panel")
    session = local_adb.session_for(hass, entry)
    asked = _approvals(hass, entry)
    fell_back = False
    device: AdbDeviceAsync | None = None
    network = False
    admin = False
    claim: AdminClaim | None = None
    claiming = False
    root = False
    # What the home-screen claim did (``home_chooser.CHOOSER_OUTCOMES``).
    chooser: str | None = None
    try:
        async with asyncio.timeout(None if session is not None else 45) as scope:
            if await async_setup_update_pending(hass, entry_id, health):
                # Only Finish setting up shows the key, and it answered
                # above while the update's Repair exists.
                return blocked(
                    "panel_update_pending", "an admitted app update is still pending"
                )
            manager = await async_get_install_job_manager(hass)
            require_current_attempt()
            kept: list[local_adb.BootstrapRoute] = []
            current_try["step"] = "opening the route"
            try:
                # The note says, in the report, why the local route was not used.
                target = await local_adb.async_target(
                    hass,
                    entry,
                    coordinator.client.address,
                    approval=approval,
                    before_write=require_current_attempt,
                    keep_route=kept.append,
                    note=current_try,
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
                    current_try.get("local_route", err),
                )
                target = None
                fell_back = True
                scope.reschedule(asyncio.get_running_loop().time() + 45)
            current_try["route"] = "network" if target is None else "local"
            signer = None
            if kept:
                # Recovery cannot serve this panel, but the bootstrap's pinned
                # network ADB works. It is the one network route this pass
                # opens: finish on it. A finished pass keeps no report.
                _LOGGER.info(
                    "Device setup on %s goes on over network ADB: %s",
                    entry.title,
                    current_try.get("local_route"),
                )
                device, target, network = kept[0].device, kept[0].target, True
                _require_proved_panel(hass, entry, target)
                if await manager.async_find_active(
                    address, target.address.stored_value
                ):
                    return blocked(
                        "panel_installing", "an install is running on the panel"
                    )
            if target is None:
                network = True
                credential = await async_get_durable_adb_credential(hass)
                pinned = await async_pin_entry_target(
                    hass, coordinator.client.address, health, entry.unique_id
                )
                if pinned is None:
                    return blocked(
                        "panel_connection_unavailable",
                        "network ADB: no proved address",
                    )
                if await manager.async_find_active(address, pinned.pinned.stored_value):
                    return blocked(
                        "panel_installing", "an install is running on the panel"
                    )
                probe = await async_probe_install_target(
                    pinned.pinned, credential.signer
                )
                target = probe.adb_target(pinned.pinned)
                if fell_back and target is not None:
                    # The address must still be the panel a local route
                    # proved, even across a reconnect.
                    _require_proved_panel(hass, entry, target)
                if probe.state is not InstallTargetState.INSTALLED or target is None:
                    detail = f"network ADB: the panel answered {probe.state.value}"
                    if probe.state is InstallTargetState.ADB_UNAUTHORIZED:
                        return blocked("panel_adb_unauthorized", detail)
                    return blocked("panel_connection_unavailable", detail)
                await async_revalidate_install_target(hass, pinned)
                if (
                    hass.config_entries.async_get_entry(entry.entry_id) is not entry
                    or entry.unique_id != health.discovery_id
                    or entry.data.get(CONF_ADDRESS) != address
                ):
                    return blocked(
                        "panel_identity_changed", "the panel changed while checked"
                    )
                if await manager.async_find_active(address, pinned.pinned.stored_value):
                    return blocked(
                        "panel_installing", "an install is running on the panel"
                    )
                signer = credential.signer
            elif any(
                not receipt.is_terminal
                and address in (receipt.target.address, receipt.target.pinned_address)
                for receipt in await manager.async_list()
            ):
                return blocked(
                    "panel_installing", "an install of the panel is not finished"
                )
            require_current_attempt()
            if device is None:
                device = await adb._async_connect(target, signer, authorize=False)
            current_try["step"] = "root check"
            mode = await _async_identity_root(device, target)
            # su that refused the ADB shell this session is not usable root.
            root = mode is adb.AdbRootMode.ROOT_ADBD or (
                mode is adb.AdbRootMode.ROOT_SU
                and not local_adb.su_refused(hass, entry)
            )
            require_current_attempt()
            if health.home_pending:
                # Only initial setup's durable pending intent permits a HOME
                # takeover here. Explicit handback clears it, across reloads.
                current_try["step"] = "home screen"
                press_home = run is None or not run.home_asked
                if run is not None:
                    run.home_asked = True
                chooser = await _async_repair_app_permissions(
                    device,
                    target,
                    package,
                    LAUNCH_COMPONENTS[package][-1],
                    deferred_setup=True,
                    press_home=press_home,
                    report_denials=turned_off_reporter(hass, entry.entry_id),
                    before_write=require_current_attempt,
                    keep_shelly_overlay=shelly_overlay_shown(entry),
                    on_shelly_overlay=lambda mode: async_record_shelly_overlay(
                        hass, entry, mode
                    ),
                )
                if run is not None and press_home:
                    # A later try may ask only if this one is known to have pressed
                    # nothing; an unread answer (None) does not say.
                    run.home_asked = chooser in (
                        None,
                        "tapped",
                        "other_app",
                        "no_button",
                    )
                require_current_attempt()
            current_try["step"] = "device admin"
            current_snapshot = coordinator.data
            if coordinator.identity_mismatch:
                raise _SetupAttemptObsolete(
                    "panel_identity_changed",
                    "the panel reports a different identity",
                )
            current_health = (
                None
                if current_snapshot is None
                else getattr(current_snapshot, "health", None)
            )
            if current_health is None or not coordinator.last_update_success:
                needs_admin = True
            else:
                if (
                    current_health.discovery_id != health.discovery_id
                    or current_health.package != package
                ):
                    raise _SetupAttemptObsolete(
                        "panel_identity_changed",
                        "the panel changed while checked",
                    )
                if (
                    current_health.version != health.version
                    or current_health.build != health.build
                    or current_health.version_code != health.version_code
                ):
                    raise _SetupAttemptObsolete(
                        "panel_build_changed",
                        "the running app build changed while checked",
                    )
                needs_admin = _needs_device_admin(
                    hass, entry_id, getattr(current_snapshot, "status", None)
                )
            if needs_admin:
                claiming = True
                claim = await async_admin_claim(device, target, package)
                claiming = False
                admin, home = claim.active, claim.home
            else:
                claim = await async_admin_release(device, target, package)
                admin, home = True, claim.home
                if claim.active:
                    _LOGGER.warning(
                        "Device setup on %s could not confirm release of an unneeded "
                        "device admin (%s)",
                        entry.title,
                        claim.details.get("readback", "unknown"),
                    )
            own_homes = {
                home
                for launch in LAUNCH_COMPONENTS[package]
                for home in EQUIVALENT_HOME_COMPONENTS[launch]
            }
            shelly_handled = False
            if admin and vendor and shelly_overlay_shown(entry):
                if target.local_commands is None:
                    if shelly_overlay_observed(entry) != "absent":
                        # An install denies the overlay before it knows this
                        # choice. Restore even if HOME was handed back; an
                        # absent launcher falls through to other vendor setup.
                        require_current_attempt()
                        current_try["step"] = "Shelly's buttons"
                        nonce = token_hex(16)
                        lines, section_status = adb._parse_single_section(
                            await adb._async_shell(
                                device,
                                shelly_overlay_set_command(nonce, show=True),
                                read_timeout=adb._READ_TIMEOUT_SECONDS,
                            ),
                            prefix="SHELLY_OVERLAY",
                            nonce=nonce,
                        )
                        if section_status != 0:
                            raise adb._MalformedAdbResponse
                        observed_shelly = parse_shelly_overlay(lines)
                        async_record_shelly_overlay(
                            hass, entry, observed_shelly.launcher_overlay
                        )
                        shelly_handled = observed_shelly.launcher_overlay != "absent"
                        if observed_shelly.launcher_overlay not in ("allow", "absent"):
                            _LOGGER.warning(
                                "Device setup on %s could not restore Shelly's "
                                "buttons (%s)",
                                entry.title,
                                observed_shelly.launcher_overlay,
                            )
                else:
                    shelly_handled = has_shelly_launcher(
                        entry, snapshot=current_snapshot
                    )
            if (
                admin
                and vendor
                and not shelly_handled
                # The grant step leaves it when the app declined the claim, as
                # it does once the owner has chosen the app, or gave no answer.
                and (not health.home_pending or chooser in (None, "deferred"))
                and (
                    home in own_homes
                    or (
                        home.startswith(f"{SHELLY_LAUNCHER}/")
                        and not shelly_overlay_shown(entry)
                        and await _async_shelly_keeps_home_screen(device, target)
                    )
                )
            ):
                # Native completion can finish HOME before this pass. Finish
                # vendor commissioning while the app owns HOME, or when
                # Shelly's firmware itself keeps the home screen; a
                # deliberate handback is never undone.
                require_current_attempt()
                current_try["step"] = "vendor setup"
                observed = await _async_vendor_setup(device, target)
                if isinstance(observed, ShellySetup):
                    async_record_shelly_overlay(hass, entry, observed.launcher_overlay)
        closing, device = device, None
        await adb._async_close(closing)
        if not admin:
            return blocked(
                "panel_admin_unconfirmed",
                "Android did not confirm device admin",
                admin=None if claim is None else claim.details,
            )
        current_try["step"] = "final readback"
        current = _current_entry(hass, entry.entry_id, health.discovery_id, address)
        if current is None:
            return blocked(
                "panel_identity_changed", "the entry changed after the claim"
            )
        # A reload can replace the coordinator while Android finishes the request.
        # Read back on the current one, without repeating any writes.
        reader = _coordinator(current)
        if reader is None:
            if had_runtime or current is not entry:
                return blocked("panel_not_loaded", "the entry reloaded after the claim")
            reader = coordinator
        await reader.async_refresh()
        current = _current_entry(hass, entry.entry_id, health.discovery_id, address)
        if current is None:
            return blocked(
                "panel_identity_changed", "the entry changed during readback"
            )
        current_reader = _coordinator(current)
        if current_reader is not None and current_reader is not reader:
            reader = current_reader
            await reader.async_refresh()
            current = _current_entry(hass, entry.entry_id, health.discovery_id, address)
            if current is None:
                return blocked(
                    "panel_identity_changed", "the entry changed during readback"
                )
        if (had_runtime or current is not entry) and _coordinator(
            current
        ) is not reader:
            return blocked("panel_not_loaded", "the entry reloaded during readback")
        if reader.identity_mismatch:
            return blocked(
                "panel_identity_changed", "the panel changed after the claim"
            )
        fresh = reader.data
        if fresh is None or not reader.last_update_success:
            return blocked(
                "panel_unreachable", "the panel did not answer after the claim"
            )
        if (
            fresh.health.discovery_id != health.discovery_id
            or fresh.health.package != package
        ):
            return blocked(
                "panel_identity_changed", "the panel changed after the claim"
            )
        if (
            fresh.health.version != health.version
            or fresh.health.build != health.build
            or fresh.health.version_code != health.version_code
        ):
            return blocked(
                "panel_build_changed", "the running app build changed after the claim"
            )
        # A status lost since the panel said it needs no admin changes nothing.
        status = getattr(fresh, "status", None)
        if (
            not needs_admin
            and status is not None
            and _needs_device_admin(hass, entry_id, status)
        ):
            return blocked(
                "panel_admin_unconfirmed",
                "the panel requires device admin after status refresh",
            )
        # Older apps omit home_pending. ADB can still prove that the app
        # owns HOME if the panel never confirmed the flag during this pass.
        legacy_home_confirmed = not health.home_pending_known and home in own_homes
        home_answer = {
            "home_chooser": chooser or "not run",
            "home_readback": home or "unread",
        }
        if fresh.health.home_pending and home.partition("/")[0] in _ANDROID_SETUP:
            return blocked(
                "panel_setup_incomplete",
                "Android's own setup is not finished",
                home=home_answer,
            )
        # Android was told to make the panel app HOME and still names
        # another launcher: no request is left for the owner to finish.
        home_kept = (
            fresh.health.home_pending
            and chooser == "other_home"
            and _another_launcher(home, package)
        )
        if not home_kept and (
            fresh.health.home_pending
            or (not fresh.health.home_pending_known and not legacy_home_confirmed)
        ):
            return blocked(
                "panel_home_pending",
                "Android did not confirm the home screen",
                home=home_answer,
            )
        # An app that reports the verifier reads the Portal setup back itself, so
        # a step that failed, or was left out because another app is HOME, shows.
        if (
            status is not None
            and status.meta_portal
            and status.package_verifier_enable is not None
            and status.vendor_setup_required
        ):
            return blocked(
                "panel_portal_setup_incomplete",
                "the Meta Portal setup is not in place (package_verifier_enable="
                f"{status.package_verifier_enable})",
                home=home_answer,
            )
        if home_kept:
            _LOGGER.info(
                "Device setup on %s finished without the home screen: Android keeps %s",
                entry.title,
                home,
            )
        return {
            "did": health.discovery_id,
            "package": package,
            "version_code": health.version_code,
            "root": root,
            **({"home_screen": HOME_SCREEN_KEPT} if home_kept else {}),
        }
    except _SetupAttemptObsolete as err:
        key, detail = err.args
        return blocked(key, detail)
    except (
        AdbCredentialError,
        InstallNetworkError,
        InstallJobError,
        HaPaneldError,
        VendorResponseError,
        adb.InstallAdbError,
        adb._MalformedAdbResponse,
        adb._UnsafeAdbPacket,
        *adb._ADB_EXCEPTIONS,
        OSError,
        TimeoutError,
    ) as err:
        # Admin readback alone cannot finish a pass whose vendor I/O failed.
        network = network or getattr(err, "via_network_adb", False)
        if (
            not network
            and current_try["route"] == "local"
            and "local_route" not in current_try
        ):
            # Failed on the local route after it was chosen: say where, before
            # any return, a pending approval's included.
            current_try["local_route"] = "after the route opened: " + (
                local_adb.failure_note(err)
            )
        route = "network ADB" if network else "local route"
        unclear = getattr(err, "probe", None)
        detail = f"{route}: {type(err).__name__}: {err}" + (
            f" ({unclear})" if unclear else ""
        )
        refusal = _helper_refusal(err, claiming)
        if local_adb.approval_pending(err):
            if not approval:
                # Kept with the other tries: the Repair raised next reports it.
                _record_try(
                    hass,
                    entry_id,
                    f"approval pending on the panel: {type(err).__name__}",
                )
                raise SetupApprovalPending from err
            return blocked("panel_approval", detail, admin=refusal)
        if not network and _approvals(hass, entry) != asked:
            # Denied or lapsed at the panel: the owner is asked to approve it.
            return blocked("panel_approval", detail, admin=refusal)
        # adb_shell's own errors derive from neither TimeoutError nor OSError.
        if isinstance(err, (TimeoutError, AdbTimeoutError, TcpTimeoutException)):
            return blocked("panel_setup_timeout", detail, admin=refusal)
        if isinstance(err, CannotConnectError):
            # Only the address check raises it: the panel's own connection can
            # be up while Home Assistant cannot reach the panel.
            return blocked("panel_unreachable", detail, admin=refusal)
        if isinstance(err, InstallNetworkError):
            # The address itself, not network debugging, is what to look at.
            return blocked(_install_network_error(err), detail, admin=refusal)
        if isinstance(err, InstallJobConflictError):
            # Its receipt names the same panel by another address.
            return blocked("panel_installing", detail, admin=refusal)
        if isinstance(err, (AdbCredentialError, AdbConnectionError, OSError)):
            return blocked("panel_connection_unavailable", detail, admin=refusal)
        if isinstance(err, adb.InstallAdbError):
            if err.code is adb.InstallAdbErrorCode.AUTHORIZATION_REQUIRED:
                return blocked("panel_adb_unauthorized", detail, admin=refusal)
            if err.code is adb.InstallAdbErrorCode.TARGET_UNREACHABLE:
                return blocked("panel_connection_unavailable", detail, admin=refusal)
            if err.code is adb.InstallAdbErrorCode.TARGET_CHANGED:
                return blocked("panel_identity_changed", detail, admin=refusal)
        return blocked("panel_setup_failed", detail, admin=refusal)
    finally:
        try:
            await adb._async_close(device)
        finally:
            release_panel_operation(hass, entry.entry_id)


#: Android's own first setup, the home screen until somebody finishes it.
_ANDROID_SETUP: Final = frozenset(
    {"com.google.android.setupwizard", "com.android.provision"}
)


def _another_launcher(home: str, package: str) -> bool:
    """Whether HOME reads back as one component of another app.

    Android's chooser (``android/…``) is not: the owner can still pick there.
    Nor is Settings' ``FallbackHome``, which Android shows only until the
    panel unlocks after a boot.
    """
    owner, _, name = home.partition("/")
    return (
        _SERVICE_COMPONENT.fullmatch(home) is not None
        and owner not in (package, "android")
        and not name.endswith("FallbackHome")
    )
