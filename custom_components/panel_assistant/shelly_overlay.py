"""Owner-facing control and notice for Shelly's floating launcher buttons.

Shelly Wall Displays ship ``cloud.shelly.stargate``, which draws floating
buttons over every app via ``SYSTEM_ALERT_WINDOW``. Setup denies that overlay
by default (recording the prior mode on the panel so removal restores it).
This module keeps the owner's preference (``hidden`` by default, or ``shown``
which survives updates), observes whether the overlay is still showing on a
panel with Shelly's launcher, applies changes over ADB (asking for ADB approval
on the panel only when needed), and manages the Repair notice when the buttons
are still showing without the owner choosing ``shown``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from secrets import token_hex
from typing import Any, Final

import voluptuous as vol
from adb_shell.adb_device_async import AdbDeviceAsync
from homeassistant.components.repairs import RepairsFlow, RepairsFlowResult
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send

from . import adb_protocol as adb
from . import local_adb
from .adb_authorization import (
    AdbAuthorization,
    _install_network_error,
    async_authorize_adb_form,
    async_authorize_existing_panel_adb,
)
from .adb_credentials import AdbCredentialError, async_get_durable_adb_credential
from .client import PanelHealth, normalize_address
from .client_errors import CannotConnectError, InvalidAddressError, InvalidResponseError
from .const import (
    CONF_DEVICE_SETUP_OWED,
    CONF_SHELLY_OVERLAY,
    CONF_SHELLY_OVERLAY_STATE,
    DOMAIN,
    help_url,
)
from .identity_records import _panel_did
from .install_network import (
    InstallNetworkError,
    async_pin_entry_target,
    async_revalidate_install_target,
)
from .panel_names import panel_display_name
from .panel_operations import claim_panel_operation, release_panel_operation
from .provisioning import InstallTargetState, async_probe_install_target
from .transport_sessions import SIGNAL_SIDEBAR
from .vendor_provisioning import (
    META_PORTAL_DEVICES,
    VendorResponseError,
    parse_shelly_overlay,
    shelly_overlay_read_command,
    shelly_overlay_set_command,
)
from .wire_values import is_valid_discovery_id

_LOGGER = logging.getLogger(__name__)

SHELLY_OVERLAY_HIDDEN: Final = "hidden"
SHELLY_OVERLAY_SHOWN: Final = "shown"
SHELLY_OVERLAY_CHOICES: Final = (SHELLY_OVERLAY_HIDDEN, SHELLY_OVERLAY_SHOWN)

ISSUE_SHELLY_OVERLAY: Final = "shelly_overlay_showing"

_SHOWING_MODES: Final = frozenset({"allow", "default", "foreground"})
_HIDDEN_MODES: Final = frozenset({"deny", "ignore"})
_PRESENT_MODES: Final = _SHOWING_MODES | _HIDDEN_MODES
_SHELL_READ_TIMEOUT_SECONDS: Final = 15.0


def shelly_overlay_issue_id(entry_id: str) -> str:
    """One overlay notice Repair per configured panel."""
    return f"{ISSUE_SHELLY_OVERLAY}_{entry_id}"


def shelly_overlay_preference(entry: ConfigEntry) -> str:
    """Return the owner's saved preference: ``shown`` or ``hidden`` (default)."""
    value = entry.options.get(CONF_SHELLY_OVERLAY)
    return (
        SHELLY_OVERLAY_SHOWN if value == SHELLY_OVERLAY_SHOWN else SHELLY_OVERLAY_HIDDEN
    )


def shelly_overlay_shown(entry: ConfigEntry | None) -> bool:
    """Whether the owner explicitly chose to keep Shelly's buttons shown."""
    return (
        entry is not None and shelly_overlay_preference(entry) == SHELLY_OVERLAY_SHOWN
    )


def shelly_overlay_observed(entry: ConfigEntry) -> str | None:
    """Return the last observed appops mode for Shelly's launcher, or None."""
    value = entry.data.get(CONF_SHELLY_OVERLAY_STATE)
    return value if isinstance(value, str) else None


def shelly_overlay_is_showing(entry: ConfigEntry) -> bool | None:
    """Whether the last observed mode shows Shelly's buttons; None if unknown."""
    mode = shelly_overlay_observed(entry)
    if mode in _SHOWING_MODES:
        return True
    if mode in _HIDDEN_MODES:
        return False
    return None


def _coordinator(entry: ConfigEntry) -> Any:
    return getattr(getattr(entry, "runtime_data", None), "coordinator", None)


def has_shelly_launcher(
    hass: HomeAssistant, entry: ConfigEntry, *, snapshot: Any = None
) -> bool:
    """Whether this panel carries Shelly's ``cloud.shelly.stargate`` launcher."""
    observed = shelly_overlay_observed(entry)
    if observed == "absent":
        return False
    if observed in _PRESENT_MODES:
        return True
    if snapshot is None:
        coordinator = _coordinator(entry)
        snapshot = None if coordinator is None else getattr(coordinator, "data", None)
    status = None if snapshot is None else getattr(snapshot, "status", None)
    if status is None:
        return False
    device = getattr(status, "panel_assistant_device", None)
    if device is not None and getattr(device, "manufacturer", None) == "Shelly":
        return True
    device_setup = getattr(status, "device_setup", None)
    if device_setup is not None and getattr(
        device_setup, "vendor_setup_required", False
    ):
        hardware = getattr(status, "panel_assistant_hardware", None) or {}
        if hardware.get("device") not in META_PORTAL_DEVICES and (
            device is None or getattr(device, "manufacturer", None) != "Meta"
        ):
            return True
    return False


@callback
def async_delete_shelly_overlay_issue(hass: HomeAssistant, entry_id: str) -> None:
    """Clear the Shelly overlay Repair for an entry."""
    ir.async_delete_issue(hass, DOMAIN, shelly_overlay_issue_id(entry_id))


@callback
def async_reconcile_shelly_overlay_issue(
    hass: HomeAssistant, entry: ConfigEntry, *, snapshot: Any = None
) -> None:
    """Show the Repair only when Shelly's overlay is confirmed showing and unwanted."""
    if (
        has_shelly_launcher(hass, entry, snapshot=snapshot)
        and not shelly_overlay_shown(entry)
        and shelly_overlay_is_showing(entry) is True
        and CONF_DEVICE_SETUP_OWED not in entry.data
    ):
        learn_more_url = help_url("repair", issue=ISSUE_SHELLY_OVERLAY)
        ir.async_create_issue(
            hass,
            DOMAIN,
            shelly_overlay_issue_id(entry.entry_id),
            is_fixable=True,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_SHELLY_OVERLAY,
            learn_more_url=learn_more_url,
            translation_placeholders={
                "panel": panel_display_name(hass, entry),
                "learn_more_url": learn_more_url,
            },
            data={"entry_id": entry.entry_id},
        )
        return
    async_delete_shelly_overlay_issue(hass, entry.entry_id)


def _notify_panel_changed(hass: HomeAssistant, entry: ConfigEntry) -> None:
    coordinator = _coordinator(entry)
    if coordinator is not None:
        coordinator.async_update_listeners()
    async_dispatcher_send(hass, SIGNAL_SIDEBAR, entry.entry_id, None)


@callback
def async_record_shelly_overlay(
    hass: HomeAssistant, entry: ConfigEntry, mode: str
) -> None:
    """Persist an observed Shelly overlay mode and reconcile the Repair."""
    if mode not in (*_PRESENT_MODES, "absent"):
        return
    current = hass.config_entries.async_get_entry(entry.entry_id)
    if current is None:
        return
    if current.data.get(CONF_SHELLY_OVERLAY_STATE) != mode:
        data = dict(current.data)
        data[CONF_SHELLY_OVERLAY_STATE] = mode
        hass.config_entries.async_update_entry(current, data=data)
        current = hass.config_entries.async_get_entry(entry.entry_id) or current
        _notify_panel_changed(hass, current)
    async_reconcile_shelly_overlay_issue(hass, current)


@callback
def async_set_shelly_overlay_preference(
    hass: HomeAssistant, entry: ConfigEntry, preference: str
) -> None:
    """Persist the owner's Hidden / Shown choice and reconcile the Repair."""
    if preference not in SHELLY_OVERLAY_CHOICES:
        raise ValueError(f"Unsupported Shelly overlay preference: {preference!r}")
    current = hass.config_entries.async_get_entry(entry.entry_id)
    if current is None:
        return
    options = dict(current.options)
    if preference == SHELLY_OVERLAY_SHOWN:
        options[CONF_SHELLY_OVERLAY] = SHELLY_OVERLAY_SHOWN
    else:
        options.pop(CONF_SHELLY_OVERLAY, None)
    if options != dict(current.options):
        hass.config_entries.async_update_entry(current, options=options)
        current = hass.config_entries.async_get_entry(entry.entry_id) or current
        _notify_panel_changed(hass, current)
    async_reconcile_shelly_overlay_issue(hass, current)


@dataclass(frozen=True, slots=True)
class ShellyOverlayResult:
    """Outcome of applying a Shelly overlay change over ADB."""

    applied: bool = False
    needs_adb_authorization: bool = False
    absent: bool = False
    error: str | None = None
    placeholders: dict[str, str] | None = None


def _expected_health(entry: ConfigEntry) -> PanelHealth | None:
    coordinator = _coordinator(entry)
    health = getattr(getattr(coordinator, "data", None), "health", None)
    return health if isinstance(health, PanelHealth) else None


def _expected_did(entry: ConfigEntry) -> str | None:
    entry_did = entry.unique_id
    if entry_did is not None and is_valid_discovery_id(entry_did):
        return entry_did
    return _panel_did(entry)


async def _async_open_adb(
    hass: HomeAssistant,
    entry: ConfigEntry,
    *,
    purpose: str,
) -> tuple[AdbDeviceAsync | None, str | None, dict[str, str] | None, bool]:
    """Open an already-trusted ADB session to the pinned panel, never prompting.

    Returns ``(device, error_key, placeholders, needs_adb_authorization)``.
    """
    expected = _expected_health(entry)
    if expected is None:
        return None, "cannot_connect", None, False
    stored_address = entry.data.get(CONF_ADDRESS)
    if not isinstance(stored_address, str):
        return None, "cannot_connect", None, False
    try:
        address = normalize_address(stored_address)
    except InvalidAddressError:
        return None, "invalid_install_address", None, False

    local_target = await local_adb.async_target(hass, entry, address)
    if local_target is not None and local_target.local_shell is not None:
        return local_target.local_shell, None, None, False

    try:
        pinned = await async_pin_entry_target(
            hass, address, expected, _expected_did(entry)
        )
        if pinned is None:
            return None, "panel_identity_changed", None, False
        await async_revalidate_install_target(hass, pinned)
        credential = await async_get_durable_adb_credential(hass)
        kept: list[AdbDeviceAsync] = []
        probe = await async_probe_install_target(
            pinned.pinned,
            credential.signer,
            authorize=False,
            keep_installed=kept.append,
        )
        await async_revalidate_install_target(hass, pinned)
    except InstallNetworkError as err:
        return None, _install_network_error(err), None, False
    except CannotConnectError, InvalidResponseError:
        return None, "cannot_connect", None, False
    except AdbCredentialError:
        return None, "adb_credential_error", None, False

    if probe.state is InstallTargetState.ADB_UNAUTHORIZED:
        if kept:
            await adb._async_close(kept[0])
        return None, None, None, True
    if probe.state is InstallTargetState.INSTALLED:
        if kept:
            return kept[0], None, None, False
        target = probe.adb_target(pinned.pinned)
        if target is None:
            return None, "panel_identity_changed", None, False
        device = await adb._async_connect(target, credential.signer, authorize=False)
        return device, None, None, False

    if kept:
        await adb._async_close(kept[0])
    if probe.state is InstallTargetState.ADB_UNREACHABLE and (
        lease := await local_adb.async_held_lease(hass, entry, pinned.pinned, purpose)
    ):
        error, found = lease.reason()
        return None, error, found, False
    return (
        None,
        {
            InstallTargetState.ADB_UNREACHABLE: "adb_unreachable",
            InstallTargetState.RETAINED_OR_AMBIGUOUS: "retained_or_ambiguous",
        }.get(probe.state, "panel_identity_changed"),
        None,
        False,
    )


async def async_observe_shelly_overlay(
    hass: HomeAssistant, entry: ConfigEntry, *, snapshot: Any = None
) -> str | None:
    """Quietly read Shelly's overlay mode over existing ADB trust, never prompting."""
    if (
        hass.is_stopping
        or not has_shelly_launcher(hass, entry, snapshot=snapshot)
        or shelly_overlay_shown(entry)
        or CONF_DEVICE_SETUP_OWED in entry.data
    ):
        return None
    if not claim_panel_operation(hass, entry.entry_id):
        return None
    device: AdbDeviceAsync | None = None
    try:
        device, error, _placeholders, needs_auth = await _async_open_adb(
            hass, entry, purpose="Checking Shelly's buttons"
        )
        if device is None or error is not None or needs_auth:
            return None
        nonce = token_hex(16)
        body = await adb._async_shell(
            device,
            shelly_overlay_read_command(nonce),
            read_timeout=_SHELL_READ_TIMEOUT_SECONDS,
        )
        lines, status = adb._parse_single_section(
            body, prefix="SHELLY_OVERLAY", nonce=nonce
        )
        if status != 0:
            return None
        observed = parse_shelly_overlay(lines)
        async_record_shelly_overlay(hass, entry, observed.launcher_overlay)
        return observed.launcher_overlay
    except (
        AdbCredentialError,
        InstallNetworkError,
        CannotConnectError,
        InvalidResponseError,
        adb.InstallAdbError,
        adb._MalformedAdbResponse,
        adb._UnsafeAdbPacket,
        VendorResponseError,
        *adb._ADB_EXCEPTIONS,
        OSError,
        TimeoutError,
    ):
        _LOGGER.debug("Could not read Shelly overlay mode on %s", entry.title)
        return None
    finally:
        await adb._async_close(device)
        release_panel_operation(hass, entry.entry_id)


async def async_apply_shelly_overlay(
    hass: HomeAssistant,
    entry: ConfigEntry,
    *,
    show: bool,
    authorize: bool = False,
) -> ShellyOverlayResult:
    """Hide or show Shelly's buttons over ADB, asking for approval only if asked."""
    entry_id = entry.entry_id
    if authorize:
        placeholders: dict[str, str] = {}
        auth_error = await async_authorize_existing_panel_adb(hass, entry, placeholders)
        if auth_error is not None:
            return ShellyOverlayResult(
                error=auth_error, placeholders=placeholders or None
            )
        reloaded = hass.config_entries.async_get_entry(entry_id)
        if reloaded is None:
            return ShellyOverlayResult(error="cannot_connect")
        entry = reloaded

    if not claim_panel_operation(hass, entry_id):
        return ShellyOverlayResult(error="panel_busy")
    device: AdbDeviceAsync | None = None
    try:
        device, error, placeholders_out, needs_auth = await _async_open_adb(
            hass,
            entry,
            purpose=("Showing Shelly's buttons" if show else "Hiding Shelly's buttons"),
        )
        if needs_auth:
            return ShellyOverlayResult(needs_adb_authorization=True)
        if device is None or error is not None:
            return ShellyOverlayResult(
                error=error or "adb_unreachable", placeholders=placeholders_out
            )
        nonce = token_hex(16)
        body = await adb._async_shell(
            device,
            shelly_overlay_set_command(nonce, show=show),
            read_timeout=_SHELL_READ_TIMEOUT_SECONDS,
        )
        lines, status = adb._parse_single_section(
            body, prefix="SHELLY_OVERLAY", nonce=nonce
        )
        if status != 0:
            return ShellyOverlayResult(error="shelly_overlay_failed")
        observed = parse_shelly_overlay(lines)
    except (
        adb.InstallAdbError,
        adb._MalformedAdbResponse,
        adb._UnsafeAdbPacket,
        VendorResponseError,
        *adb._ADB_EXCEPTIONS,
        OSError,
        TimeoutError,
    ):
        return ShellyOverlayResult(error="shelly_overlay_failed")
    finally:
        await adb._async_close(device)
        release_panel_operation(hass, entry_id)

    current = hass.config_entries.async_get_entry(entry_id)
    if current is None:
        return ShellyOverlayResult(error="cannot_connect")
    if observed.launcher_overlay == "absent":
        async_record_shelly_overlay(hass, current, "absent")
        return ShellyOverlayResult(applied=True, absent=True)
    converged = (
        observed.launcher_overlay == "allow"
        if show
        else observed.record is not None and observed.launcher_overlay == "deny"
    )
    if not converged:
        async_record_shelly_overlay(hass, current, observed.launcher_overlay)
        return ShellyOverlayResult(error="shelly_overlay_failed")
    async_set_shelly_overlay_preference(
        hass, current, SHELLY_OVERLAY_SHOWN if show else SHELLY_OVERLAY_HIDDEN
    )
    async_record_shelly_overlay(hass, current, observed.launcher_overlay)
    return ShellyOverlayResult(applied=True)


class ShellyOverlayFlow(RepairsFlow):
    """Hide Shelly's floating buttons or keep them shown."""

    def __init__(self, entry_id: str) -> None:
        self._entry_id = entry_id
        self._adb_authorization = AdbAuthorization()

    def _entry(self) -> ConfigEntry | None:
        return self.hass.config_entries.async_get_entry(self._entry_id)

    def _placeholders(
        self, entry: ConfigEntry, extra: dict[str, str] | None = None
    ) -> dict[str, str]:
        return {
            "panel": panel_display_name(self.hass, entry),
            "learn_more_url": help_url("repair", issue=ISSUE_SHELLY_OVERLAY),
            **(extra or {}),
        }

    def _abort_removed(self) -> RepairsFlowResult:
        async_delete_shelly_overlay_issue(self.hass, self._entry_id)
        return self.async_abort(
            reason="entry_removed",
            description_placeholders={
                "learn_more_url": help_url("repair", issue=ISSUE_SHELLY_OVERLAY)
            },
        )

    def _with_learn_more(self, result: RepairsFlowResult) -> RepairsFlowResult:
        placeholders = dict(result.get("description_placeholders") or {})
        placeholders.setdefault(
            "learn_more_url", help_url("repair", issue=ISSUE_SHELLY_OVERLAY)
        )
        result["description_placeholders"] = placeholders
        return result

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Offer one button to hide Shelly's buttons, or keep them shown."""
        entry = self._entry()
        if entry is None:
            return self._abort_removed()
        return self.async_show_menu(
            step_id="init",
            menu_options=["hide_buttons", "keep_shown"],
            description_placeholders=self._placeholders(entry),
        )

    async def async_step_keep_shown(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Remember the owner wants Shelly's buttons shown and clear the notice."""
        entry = self._entry()
        if entry is None:
            return self._abort_removed()
        async_set_shelly_overlay_preference(self.hass, entry, SHELLY_OVERLAY_SHOWN)
        return self.async_create_entry(data={})

    async def async_step_hide_buttons(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Hide Shelly's buttons immediately, asking for ADB approval only if needed."""
        entry = self._entry()
        if entry is None:
            return self._abort_removed()
        result = await async_apply_shelly_overlay(self.hass, entry, show=False)
        if result.applied:
            return self.async_create_entry(data={})
        if result.needs_adb_authorization:
            return await self.async_step_authorize_adb(user_input={})
        return self.async_show_form(
            step_id="hide_buttons",
            data_schema=vol.Schema({}),
            description_placeholders=self._placeholders(entry, result.placeholders),
            errors={"base": result.error or "shelly_overlay_failed"},
        )

    async def async_step_authorize_adb(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Ask the panel for ADB approval only when hiding needed it."""
        entry = self._entry()
        if entry is None:
            return self._abort_removed()
        form = await async_authorize_adb_form(
            self,
            entry,
            panel_display_name(self.hass, entry),
            user_input,
            self._adb_authorization,
        )
        if form is not None:
            return self._with_learn_more(form)
        return await self.async_step_hide_buttons()

    async def async_step_authorize_adb_done(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Finish hiding once Android on the panel has allowed Home Assistant."""
        entry = self._entry()
        if entry is None:
            return self._abort_removed()
        form = await async_authorize_adb_form(
            self,
            entry,
            panel_display_name(self.hass, entry),
            None,
            self._adb_authorization,
            done=True,
        )
        if form is not None:
            return self._with_learn_more(form)
        return await self.async_step_hide_buttons()
