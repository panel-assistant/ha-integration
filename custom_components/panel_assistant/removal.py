"""Remove the panel app from a panel, leaving the panel its own home screen.

The app first gives HOME back to another launcher and re-enables the vendor
apps it switched off (where an ordinary app cannot make the vendor's launcher
HOME, Panel Assistant does that over ADB), and the vendor settings
installation changed (``vendor_provisioning``) are put back; only then is it
uninstalled, under both of its ids, over the ADB connection Panel Assistant
already holds. The uninstall runs only while HOME resolves to another
launcher, read in the same shell, so a panel is never left without a home
screen. Every step is safe to repeat: a retry after an interrupted run finds
what is left and finishes it.
"""

from __future__ import annotations

import logging
from typing import Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import adb_protocol, install_adb, local_adb, vendor_provisioning
from .adb_credentials import (
    AdbCredentialError,
    async_get_durable_adb_credential,
)
from .adb_protocol import (
    AdbInstallTarget,
    InstallAdbError,
    InstallAdbErrorCode,
)
from .app_identity import LEGACY_PACKAGE_ID, PACKAGE_ID
from .client import HaPaneldClient, normalize_address
from .client_errors import (
    HandBackRefusedError,
    HaPaneldError,
    PanelSessionRequiredError,
    UpdateApprovalRequiredError,
)
from .const import CONF_REMOVAL_TARGET
from .install_adb import (
    MoveObservation,
    MoveStep,
    async_move_step,
    firmware_number,
)
from .install_network import InstallNetworkError, async_pin_install_target
from .panel_operations import claim_panel_operation, release_panel_operation
from .provisioning import InstallTargetState, async_probe_install_target
from .rest_api_fallback import paired_session_required
from .session_carrier import SessionFirst
from .transport_sessions import (
    async_get_sessions,
    async_send_command,
    session_manages,
)
from .webview import parse_webview
from .webview_ownership import (
    async_clear_pending_webview_ownership,
    async_mirror_webview_ownership,
    async_resolve_mirrored_webview_ownership,
)
from .webview_rollback import (
    WebViewRollbackError,
    async_rollback_owned_webview,
)
from .wire_values import is_valid_discovery_id

_LOGGER = logging.getLogger(__name__)

#: Why a removal stopped; each is an options-flow error with its own text.
REASON_BUSY: Final = "busy"
REASON_ADB_UNREACHABLE: Final = "adb_unreachable"
REASON_ADB_AUTHORIZATION: Final = "adb_authorization"
REASON_PANEL_CHANGED: Final = "panel_changed"
REASON_APPROVAL_REQUIRED: Final = "approval_required"
REASON_NO_REPLACEMENT_HOME: Final = "no_replacement_home"
REASON_ORIGINAL_HOME_MISSING: Final = "original_home_missing"
REASON_ORIGINAL_HOME_MISSING_UNNAMED: Final = "original_home_missing_unnamed"
REASON_OWNERSHIP_UNREADABLE: Final = "ownership_unreadable"
REASON_PACKAGE_STATE_UNKNOWN: Final = "package_state_unknown"
REASON_HOME_NOT_HANDED: Final = "home_not_handed"
REASON_BRIGHTNESS_NOT_RESTORED: Final = "brightness_not_restored"
REASON_UNSUPPORTED: Final = "hand_back_unsupported"
REASON_APP_UNREACHABLE: Final = "app_unreachable"
REASON_SESSION_REQUIRED: Final = "session_required"
REASON_REMOVE_FAILED: Final = "remove_failed"
REASON_WEBVIEW_ROLLBACK_FAILED: Final = "webview_rollback_failed"
REASON_WEBVIEW_ROLLBACK_UNKNOWN: Final = "webview_rollback_unknown"

_HAND_BACK_REASONS: Final = {
    "no-replacement-home": REASON_NO_REPLACEMENT_HOME,
    "original-home-missing": REASON_ORIGINAL_HOME_MISSING_UNNAMED,
    "ownership-unreadable": REASON_OWNERSHIP_UNREADABLE,
    "package-state-unknown": REASON_PACKAGE_STATE_UNKNOWN,
    "unsupported": REASON_UNSUPPORTED,
    "vendor-brightness-unrestored": REASON_BRIGHTNESS_NOT_RESTORED,
}
#: Packages HOME may resolve to that are not a home screen an owner can use.
_NOT_A_LAUNCHER: Final = frozenset(
    {LEGACY_PACKAGE_ID, PACKAGE_ID, "com.android.settings"}
)


class RemovalError(Exception):
    """A removal stopped; ``reason`` says why and what is still installed.

    ``placeholders`` fill the reason's text, such as the launcher it names.
    """

    def __init__(self, reason: str, placeholders: dict[str, str] | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.placeholders = placeholders or {}


async def async_read_firmware(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Read the panel's firmware number for the risks page, or None."""
    try:
        found = await async_app_target(hass, entry)
        if found is None:
            return None
        observed = await _async_step(found, MoveStep.OBSERVE)
    except RemovalError:
        return None
    if found[0].local_commands is None or not observed.shelly_installed:
        return observed.firmware
    # The app's helper answers with Android's build ID, which never changes on a
    # Shelly. The app's own status names the Shelly version; one that still
    # repeats the build ID names nothing a help page could match.
    coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
    status = getattr(getattr(coordinator, "data", None), "status", None)
    hardware = getattr(status, "panel_assistant_hardware", None) or {}
    reported = firmware_number(hardware.get("firmware") or "")
    # Without the build ID to compare with, the two cannot be told apart.
    return reported if observed.firmware not in (None, reported) else None


async def async_remove_app(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove the app from the entry's panel; return once neither id is left."""
    _require_entry(hass, entry)
    if not claim_panel_operation(hass, entry.entry_id):
        raise RemovalError(REASON_BUSY)
    try:
        await _async_remove_app(hass, entry)
    finally:
        release_panel_operation(hass, entry.entry_id)


async def async_app_target(
    hass: HomeAssistant,
    entry: ConfigEntry,
    *,
    verify_entry: bool = False,
    force_network: bool = False,
    only_if_absent: bool = False,
    absent_target: list[tuple[AdbInstallTarget, Any]] | None = None,
) -> tuple[AdbInstallTarget, Any] | None:
    """Reach the panel over ADB; None when Android holds neither app id.

    A panel holding only the old app is reached too, so its stray app can go.
    An offline retry may check package absence solely on the saved target.
    """
    address = normalize_address(entry.data[CONF_ADDRESS])
    if not force_network and not only_if_absent:
        try:
            local = await local_adb.async_target(hass, entry, address)
        except InstallAdbError as err:
            raise RemovalError(REASON_ADB_UNREACHABLE) from err
        if local is not None:
            saved = entry.data.get(CONF_REMOVAL_TARGET)
            identity = {
                "did": entry.unique_id,
                **{
                    name: getattr(local, name)
                    for name in ("serial", "model", "primary_abi", "android_sdk")
                },
            }
            if verify_entry:
                if saved is not None and saved != identity:
                    raise RemovalError(REASON_PANEL_CHANGED)
                _require_entry(hass, entry)
                hass.config_entries.async_update_entry(
                    entry, data={**entry.data, CONF_REMOVAL_TARGET: identity}
                )
            return local, None
    try:
        credential = await async_get_durable_adb_credential(hass)
        # An entry whose app is already gone may not have loaded, so the stored
        # address stands in for the running client's.
        client = getattr(getattr(entry, "runtime_data", None), "client", None)
        address = (
            client.address
            if client is not None
            else normalize_address(entry.data[CONF_ADDRESS])
        )
        pinned = await async_pin_install_target(hass, address)
    except (AdbCredentialError, InstallNetworkError, HaPaneldError) as err:
        raise RemovalError(REASON_ADB_UNREACHABLE) from err
    probe = await async_probe_install_target(pinned.pinned, credential.signer)
    if probe.state is InstallTargetState.ADB_UNAUTHORIZED:
        raise RemovalError(REASON_ADB_AUTHORIZATION)
    adb_target = probe.adb_target(pinned.pinned)
    if adb_target is None or probe.state not in {
        InstallTargetState.INSTALLED,
        InstallTargetState.MIGRATION_CANDIDATE,
        InstallTargetState.INSTALL_CANDIDATE,
    }:
        if (
            verify_entry
            and not only_if_absent
            and probe.state is InstallTargetState.ADB_UNREACHABLE
        ) and (
            lease := await local_adb.async_held_lease(
                hass, entry, pinned.pinned, "Removing the app"
            )
        ):
            raise RemovalError(*lease.reason())
        raise RemovalError(REASON_ADB_UNREACHABLE)
    saved = entry.data.get(CONF_REMOVAL_TARGET)
    if only_if_absent and saved is None:
        raise RemovalError(REASON_SESSION_REQUIRED)
    if (
        verify_entry
        and saved is not None
        and (
            not isinstance(saved, dict)
            or saved.get("did") != entry.unique_id
            or any(
                saved.get(name) != getattr(probe, name)
                for name in ("serial", "model", "primary_abi", "android_sdk")
            )
        )
    ):
        raise RemovalError(REASON_PANEL_CHANGED)
    if probe.state is InstallTargetState.INSTALL_CANDIDATE:
        if absent_target is not None and saved is not None:
            absent_target.append((adb_target, credential.signer))
        return None
    if only_if_absent:
        raise RemovalError(REASON_SESSION_REQUIRED)
    if verify_entry:
        # Bind the shell identity to this entry before HOME or package changes.
        # Keep it across a restart: the app may already be gone when a retry runs.
        try:
            health = await HaPaneldClient(
                async_get_clientsession(hass), pinned.pinned
            ).async_get_health()
        except HaPaneldError as err:
            if saved is None:
                raise RemovalError(REASON_APP_UNREACHABLE) from err
            return adb_target, credential.signer
        if (
            entry.unique_id is None
            or not is_valid_discovery_id(entry.unique_id)
            or health.discovery_id != entry.unique_id
            or health.package not in (PACKAGE_ID, LEGACY_PACKAGE_ID)
        ):
            raise RemovalError(REASON_PANEL_CHANGED)
        _require_entry(hass, entry)
        hass.config_entries.async_update_entry(
            entry,
            data={
                **entry.data,
                CONF_REMOVAL_TARGET: {
                    "did": entry.unique_id,
                    "serial": adb_target.serial,
                    "model": adb_target.model,
                    "primary_abi": adb_target.primary_abi,
                    "android_sdk": adb_target.android_sdk,
                },
            },
        )
    return adb_target, credential.signer


async def _async_remove_app(hass: HomeAssistant, entry: ConfigEntry) -> None:
    did = entry.unique_id
    requires_session = paired_session_required(entry)

    def session_ready() -> bool:
        session = async_get_sessions(hass).get(entry.entry_id)
        return session is not None and session.did == did and session_manages(session)

    waiting = requires_session and not session_ready()
    if waiting and entry.data.get(CONF_REMOVAL_TARGET) is None:
        raise RemovalError(REASON_SESSION_REQUIRED)
    absent: list[tuple[AdbInstallTarget, Any]] = []
    try:
        found = await async_app_target(
            hass,
            entry,
            verify_entry=True,
            only_if_absent=waiting,
            absent_target=absent,
        )
        _require_entry(hass, entry)
        if entry.unique_id != did:
            raise RemovalError(REASON_PANEL_CHANGED)
        if found is not None:
            observed = await _async_step(found, MoveStep.OBSERVE)
    except RemovalError as err:
        if (
            requires_session
            and not session_ready()
            and err.reason != REASON_PANEL_CHANGED
        ):
            raise RemovalError(REASON_SESSION_REQUIRED) from err
        raise
    if found is None:
        if absent:
            _require_entry(hass, entry)
            await _async_rollback_owned_webview(hass, entry, absent[0])
        return
    _require_entry(hass, entry)
    if entry.unique_id != did:
        raise RemovalError(REASON_PANEL_CHANGED)
    requires_session = requires_session or paired_session_required(entry)
    await _async_refresh_webview_ownership(
        hass,
        entry,
        found,
        requires_session=requires_session,
        session_ready=session_ready(),
    )

    def require_native_write() -> bool:
        _require_entry(hass, entry)
        if entry.unique_id != did:
            raise RemovalError(REASON_PANEL_CHANGED)
        return requires_session or paired_session_required(entry)

    try:
        if found[0].local_shell is not None and not requires_session:
            await local_adb.async_hand_back_home(hass, entry)
        else:
            address = found[0].address
            await SessionFirst(
                hass,
                entry.entry_id,
                lambda: HaPaneldClient(
                    async_get_clientsession(hass),
                    address,
                    session_required=require_native_write,
                ),
                did=did,
            ).async_hand_back_home()
    except PanelSessionRequiredError as err:
        raise RemovalError(REASON_SESSION_REQUIRED) from err
    except UpdateApprovalRequiredError as err:
        raise RemovalError(REASON_APPROVAL_REQUIRED) from err
    except HandBackRefusedError as err:
        # An app that could not make the vendor's launcher HOME answers
        # without one; the panel's shell still can.
        if err.code == "not-handed" and err.home_target is not None:
            _require_entry(hass, entry)
            await _async_step(
                found, MoveStep.HAND_BACK_HOME, home_target=err.home_target
            )
        elif (
            err.code != "not-handed"
            or require_native_write()
            or (await _async_step(found, MoveStep.VENDOR_HOME)).home
            not in vendor_provisioning.VENDOR_HOME_PACKAGES
        ):
            if err.code == "original-home-missing" and err.launcher is not None:
                raise RemovalError(
                    REASON_ORIGINAL_HOME_MISSING, {"launcher": err.launcher}
                ) from err
            raise RemovalError(
                _HAND_BACK_REASONS.get(err.code, REASON_HOME_NOT_HANDED)
            ) from err
    except HaPaneldError as err:
        # An interrupted run may already have handed HOME back and removed the
        # app under one id, which leaves nothing to answer. Only a panel whose
        # HOME is already another launcher goes on without the app.
        if (
            require_native_write()
            or observed.home is None
            or observed.home in _NOT_A_LAUNCHER
            # The surviving app owns the original brightness record. HOME alone cannot
            # prove it was restored; keep the app and its custody until it answers.
            or observed.shelly_installed
        ):
            raise RemovalError(REASON_APP_UNREACHABLE) from err
    _require_entry(hass, entry)
    await _async_restore_vendor_setup(found)
    _require_entry(hass, entry)
    await _async_restore_display_sizing(found)
    _require_entry(hass, entry)
    if found[0].local_shell is not None:
        try:
            await local_adb.async_recover(hass, entry)
            network = await async_app_target(
                hass, entry, verify_entry=True, force_network=True
            )
            if network is None:
                raise RemovalError(REASON_PANEL_CHANGED)
            # The surviving route is deliberately detached from the app session.
            found = network
            await _async_step(found, MoveStep.OBSERVE)
        except InstallAdbError as err:
            if requires_session and not session_ready():
                raise RemovalError(REASON_SESSION_REQUIRED) from err
            raise RemovalError(REASON_ADB_UNREACHABLE) from err
    _require_entry(hass, entry)
    await _async_restore_android_settings(hass, entry)
    _require_entry(hass, entry)
    try:
        removed = await _async_step(found, MoveStep.REMOVE_APP)
    except RemovalError as err:
        # The uninstall may have run before the connection dropped or the
        # answer stalled (a Shelly Wall Display's did, for 30 s, once the app
        # was gone), so what is left is read again; a retry does the rest.
        try:
            removed = await _async_step(found, MoveStep.OBSERVE)
        except RemovalError:
            raise RemovalError(REASON_REMOVE_FAILED) from err
    if _app_left(removed):
        raise RemovalError(
            REASON_HOME_NOT_HANDED
            if removed.home is None or removed.home in _NOT_A_LAUNCHER
            else REASON_REMOVE_FAILED
        )
    _require_entry(hass, entry)
    await _async_rollback_owned_webview(hass, entry, found)


async def _async_refresh_webview_ownership(
    hass: HomeAssistant,
    entry: ConfigEntry,
    found: tuple[AdbInstallTarget, Any],
    *,
    requires_session: bool,
    session_ready: bool,
) -> None:
    """Best-effort fresh WebView ownership mirror before the app is uninstalled.

    Uses the latest coordinator snapshot when present (without sending an extra
    session manage op ahead of hand-back-home) and reads ``/api/v1/webview``
    over HTTP only on unpaired panels.
    """
    try:
        coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
        status = getattr(getattr(coordinator, "data", None), "status", None)
        webview = getattr(status, "webview", None)
        ownership = getattr(webview, "ownership", None)
        if ownership is not None:
            await async_mirror_webview_ownership(hass, ownership, entry=entry)
        if not requires_session and not session_ready:
            client = HaPaneldClient(async_get_clientsession(hass), found[0].address)
            observed = parse_webview(await client.async_get_webview())
            if observed.ownership is not None:
                await async_mirror_webview_ownership(
                    hass, observed.ownership, entry=entry
                )
    except Exception:
        _LOGGER.debug(
            "Pre-removal WebView ownership refresh skipped for %s", entry.title
        )


async def _async_rollback_owned_webview(
    hass: HomeAssistant,
    entry: ConfigEntry,
    found: tuple[AdbInstallTarget, Any],
) -> None:
    """Undo only a provably PA-owned WebView update after both app IDs are gone."""
    target, signer = found
    ownership = await async_resolve_mirrored_webview_ownership(hass, entry)
    try:
        await async_rollback_owned_webview(
            target,
            signer,
            ownership,
            expected_panel_id=entry.unique_id,
            panel_name=entry.title,
        )
    except WebViewRollbackError as err:
        raise RemovalError(err.reason) from err
    await async_clear_pending_webview_ownership(hass, entry.unique_id)


async def _async_restore_vendor_setup(found: tuple[AdbInstallTarget, Any]) -> None:
    """Give the vendor back what installing changed, once HOME is not the app's.

    Never a reason to keep the app: a panel whose values could not be put
    back is reported, and removal goes on. A retry finds the record and tries
    again while the app is still there.
    """
    target, signer = found
    try:
        outcome = await install_adb.async_restore_vendor_setup(target, signer)
    except adb_protocol.InstallAdbError:
        outcome = "unreachable"
    if outcome not in ("restored", "none"):
        _LOGGER.warning(vendor_provisioning.RESTORE_WARNING, outcome)


async def _async_restore_display_sizing(found: tuple[AdbInstallTarget, Any]) -> None:
    """Put back the display and text size setup changed; never keeps the app."""
    target, signer = found
    try:
        outcome = await install_adb.async_restore_display_sizing(target, signer)
    except adb_protocol.InstallAdbError:
        outcome = "unreachable"
    if outcome not in ("restored", "none"):
        _LOGGER.warning(
            "Could not put back the display and text size this panel had before "
            "Panel Assistant set it up (%s); they stay as set after the app is "
            "removed",
            outcome,
        )


async def _async_restore_android_settings(
    hass: HomeAssistant, entry: ConfigEntry
) -> None:
    """Turn off the app settings that hold an Android value of the owner's.

    Only the app knows the screen timeout and the volumes it replaced, and it
    puts them back when these settings go off. A sleeping screen can be held off
    by a one-second timeout, and the owner's is then written on waking, so the
    screen is woken last. Never a reason to keep the app.
    """
    session = async_get_sessions(hass).get(entry.entry_id)
    if session is None:
        return
    commands: list[tuple[str, Any]] = [
        (channel, False)
        for channel in ("prevent_idle_dim", "silence_boot_chime")
        if (reported := session.observations.get(channel)) and reported.value is True
    ]
    # Always on reserves a screen edge that survives removal.
    navbar = session.observations.get("navbar")
    if navbar and navbar.value == "always_on":
        commands.append(("navbar", "off"))
    # Always asked: the app does nothing for a screen that is already on.
    commands.append(("screen", {"on": True}))
    for channel, value in commands:
        try:
            await async_send_command(hass, session, channel, value)
        except HomeAssistantError as err:
            _LOGGER.warning(
                "Could not set %s before removing the app (%s); the panel may "
                "keep the Android setting the app changed",
                channel,
                err,
            )


def _app_left(observed: MoveObservation) -> bool:
    return observed.legacy_installed or observed.successor_installed


async def _async_step(
    found: tuple[AdbInstallTarget, Any],
    step: MoveStep,
    *,
    home_target: str | None = None,
) -> MoveObservation:
    target, signer = found
    try:
        if home_target is not None:
            return await async_move_step(target, signer, step, home_target=home_target)
        return await async_move_step(target, signer, step)
    except InstallAdbError as err:
        if err.code is InstallAdbErrorCode.AUTHORIZATION_REQUIRED:
            raise RemovalError(REASON_ADB_AUTHORIZATION) from err
        if err.code is InstallAdbErrorCode.TARGET_CHANGED:
            raise RemovalError(REASON_PANEL_CHANGED) from err
        raise RemovalError(REASON_ADB_UNREACHABLE) from err


def _require_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """A deleted entry withdraws consent before the next panel change."""
    if hass.config_entries.async_get_entry(entry.entry_id) is not entry:
        raise RemovalError(REASON_PANEL_CHANGED)
