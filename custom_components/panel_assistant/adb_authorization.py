"""Waiting for a configured panel to allow Home Assistant over ADB."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import voluptuous as vol
from adb_shell.auth.sign_pythonrsa import PythonRSASigner
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowHandler, FlowResult

from . import local_adb
from .adb_credentials import (
    AdbCredentialError,
    async_get_adb_credential,
    async_get_durable_adb_credential,
)
from .client import PanelAddress, PanelHealth, normalize_address
from .client_errors import CannotConnectError, InvalidResponseError
from .const import INSTALL_RECOVERY_PLACEHOLDERS
from .failure_issues import async_clear_adb_authorization
from .identity_records import _panel_did
from .install_network import (
    InstallNetworkError,
    InstallNetworkErrorCode,
    async_pin_entry_target,
    async_revalidate_install_target,
)
from .provisioning import (
    InstallTargetProbe,
    InstallTargetState,
    async_probe_install_target,
)
from .repairs_update_route import async_confirm_update_route
from .wire_values import is_valid_discovery_id

# Named for the module this moved from, so a level set for it still applies.
_LOGGER = logging.getLogger(f"{__package__}.config_flow")

# Long enough to walk to the panel and answer Android's Allow prompt.
_ADB_APPROVAL_SECONDS = 120.0
_ADB_ALLOW_POLL_SECONDS = 3.0


def _install_network_error(error: InstallNetworkError) -> str:
    """Map a privacy-safe network refusal to a translated flow error."""
    return {
        InstallNetworkErrorCode.INVALID_HOST: "invalid_install_address",
        InstallNetworkErrorCode.RESOLUTION_FAILED: "install_resolution_failed",
        InstallNetworkErrorCode.RESOLUTION_TIMEOUT: "install_resolution_timeout",
        InstallNetworkErrorCode.TOO_MANY_RESULTS: "install_too_many_addresses",
        InstallNetworkErrorCode.UNSAFE_TARGET: "unsafe_install_target",
        InstallNetworkErrorCode.PINNED_TARGET_REMOVED: "install_target_changed",
    }[error.code]


@dataclass
class AdbAuthorization:
    """One existing-panel wait, retained until its completion screen is shown."""

    task: asyncio.Task[str | None] | None = None
    #: Values the finished wait's error text names.
    placeholders: dict[str, str] = field(default_factory=dict)


async def async_authorize_adb_form[ResultT: FlowResult[Any, Any]](
    flow: FlowHandler[Any, ResultT, Any],
    entry: ConfigEntry,
    panel: str,
    user_input: dict[str, Any] | None,
    authorization: AdbAuthorization,
    *,
    done: bool = False,
    still_requested: Callable[[], bool] | None = None,
    failed: Callable[[str, dict[str, str]], vol.Schema] | None = None,
) -> ResultT | None:
    """Share the Options/Repairs wait; only the done step may finish it.

    Core forwards progress input to the next step. That input must neither
    offer the key again nor select an installer-failure menu action.

    ``failed`` gives the form a Repair shows once the wait has failed.
    """
    error = None
    task = authorization.task
    if done:
        if task is not None and task.done():
            authorization.task = None
            error = task.result()
            if error is None:
                async_clear_adb_authorization(flow.hass, entry.entry_id)
                return None
    else:
        if task is not None and task.done():
            return flow.async_show_progress_done(next_step_id="authorize_adb_done")
        if task is None and user_input is not None:
            task = authorization.task = flow.hass.async_create_task(
                async_authorize_existing_panel_adb(
                    flow.hass,
                    entry,
                    authorization.placeholders,
                    still_requested=still_requested,
                ),
                "wait for the configured panel to allow Home Assistant",
            )
        if task is not None:
            return flow.async_show_progress(
                step_id="authorize_adb",
                progress_action="authorize_adb",
                description_placeholders={
                    "panel": panel,
                    "recovery_url": INSTALL_RECOVERY_PLACEHOLDERS["recovery_url"],
                },
                progress_task=task,
            )
    return flow.async_show_form(
        step_id="authorize_adb",
        data_schema=(
            failed(error, authorization.placeholders)
            if error and failed is not None
            else vol.Schema({})
        ),
        description_placeholders={
            "panel": panel,
            **INSTALL_RECOVERY_PLACEHOLDERS,
            **authorization.placeholders,
        },
        errors={"base": error} if error else None,
    )


async def async_authorize_existing_panel_adb(
    hass: HomeAssistant,
    entry: ConfigEntry,
    placeholders: dict[str, str] | None = None,
    *,
    still_requested: Callable[[], bool] | None = None,
) -> str | None:
    """Authorize the loaded entry's pinned panel through the existing ADB seam."""
    if still_requested is not None and not still_requested():
        return "panel_busy"

    coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
    expected = getattr(getattr(coordinator, "data", None), "health", None)
    if not isinstance(expected, PanelHealth):
        return "cannot_connect"
    # The entry identity survives an address change even if a recent
    # coordinator read followed that address to a different panel.
    entry_did = entry.unique_id
    expected_did = (
        entry_did
        if entry_did is not None and is_valid_discovery_id(entry_did)
        else _panel_did(entry)
    )
    try:
        stored_address = entry.data[CONF_ADDRESS]
        address = normalize_address(stored_address)
        target = await async_pin_entry_target(hass, address, expected, expected_did)
        if target is None:
            return "panel_identity_changed"
        await async_revalidate_install_target(hass, target)
        credential = await async_get_adb_credential(hass)
        if still_requested is not None and not still_requested():
            return "panel_busy"
        probe = await async_wait_for_adb_allow(
            target.pinned, credential.signer, still_requested=still_requested
        )
        await async_revalidate_install_target(hass, target)
        if probe.state is InstallTargetState.INSTALLED:
            durable = await async_get_durable_adb_credential(hass)
            if durable.generation_id != credential.generation_id:
                return "adb_credential_error"
    except InstallNetworkError as err:
        return _install_network_error(err)
    except CannotConnectError, InvalidResponseError:
        return "cannot_connect"
    except AdbCredentialError:
        return "adb_credential_error"
    except Exception:
        _LOGGER.exception("Unexpected exception authorizing ADB for configured panel")
        return "unknown"

    if still_requested is not None and not still_requested():
        return "panel_busy"
    if probe.state is InstallTargetState.ADB_UNAUTHORIZED:
        return "adb_still_unauthorized"
    if probe.state in {
        InstallTargetState.INSTALLED,
        InstallTargetState.MIGRATION_CANDIDATE,
    }:
        if (
            probe.state is InstallTargetState.INSTALLED
            and hass.config_entries.async_get_entry(entry.entry_id) is entry
            and entry.data.get(CONF_ADDRESS) == stored_address
        ):
            async_confirm_update_route(hass, entry)
        if await hass.config_entries.async_reload(entry.entry_id):
            return None
        return "unknown"
    if probe.state is InstallTargetState.ADB_UNREACHABLE and (
        lease := await local_adb.async_held_lease(
            hass, entry, target.pinned, "Allowing updates"
        )
    ):
        error, found = lease.reason()
        if placeholders is not None:
            placeholders.update(found)
        return error
    return {
        InstallTargetState.ADB_UNREACHABLE: "adb_unreachable",
        InstallTargetState.RETAINED_OR_AMBIGUOUS: "retained_or_ambiguous",
    }.get(probe.state, "panel_identity_changed")


async def async_wait_for_adb_allow(
    address: PanelAddress,
    signer: PythonRSASigner,
    *,
    still_requested: Callable[[], bool] | None = None,
) -> InstallTargetProbe:
    """Hold one key offer until a fresh connection is trusted.

    Android may deliver a remembered Allow to another transport, leaving the
    offering connection unopened after the owner allowed. While the offer is
    pending, fresh connections that never offer the key are probed too, and
    the first one the panel trusts ends the offer early.
    """

    async def watch_fresh_connections() -> InstallTargetProbe:
        try:
            while True:
                await asyncio.sleep(_ADB_ALLOW_POLL_SECONDS)
                fresh = await async_probe_install_target(address, signer)
                if fresh.state not in (
                    InstallTargetState.ADB_UNAUTHORIZED,
                    InstallTargetState.ADB_UNREACHABLE,
                ):
                    return fresh
        finally:
            # A trusted connection or a failure ends the offer; a cancellation
            # means the offer already ended.
            task = asyncio.current_task()
            if task is not None and not task.cancelling():
                ends_offer.reschedule(asyncio.get_running_loop().time())

    watcher: asyncio.Task[InstallTargetProbe] | None = None
    try:
        # The offer stays awaited here, so closing the dialog cancels it at once.
        async with asyncio.timeout(None) as ends_offer:
            watcher = asyncio.create_task(watch_fresh_connections())
            consent: dict[str, Any] = (
                {"still_requested": still_requested}
                if still_requested is not None
                else {}
            )
            offered = await async_probe_install_target(
                address,
                signer,
                authorize=True,
                approval_seconds=_ADB_APPROVAL_SECONDS,
                **consent,
            )
    except TimeoutError:
        if watcher is None or not watcher.done():
            raise
        return watcher.result()
    finally:
        if watcher is not None and not watcher.done():
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await watcher
            # Closing the dialog during the watcher's connection close must
            # still end this wait, not be absorbed with the watcher's own.
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise asyncio.CancelledError
    if watcher.done() and not watcher.cancelled():
        # A trusted connection that ended in the offer's own loop step wins.
        return watcher.result()
    if offered.state in (
        InstallTargetState.ADB_UNAUTHORIZED,
        InstallTargetState.ADB_UNREACHABLE,
    ):
        return offered
    # Android allows the offering connection; every later operation opens its
    # own, which works only if the panel remembered the key.
    return await async_probe_install_target(address, signer)
