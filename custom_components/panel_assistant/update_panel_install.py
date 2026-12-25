"""What an update leaves to the panel after Home Assistant sends the build.

After any update Home Assistant did not send over ADB, an already-authorized ADB
route restores the runtime permissions Android dropped with the old package.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from aiohttp import ClientConnectorError
from homeassistant.core import HomeAssistant

from . import local_adb
from .adb_credentials import (
    AdbCredential,
    AdbCredentialError,
    async_get_durable_adb_credential,
)
from .adb_protocol import (
    AdbInstallTarget,
    AdbRootMode,
    InstallAdbError,
    InstallAdbErrorCode,
    _MalformedAdbResponse,
)
from .app_identity import reports_package
from .client_errors import CannotConnectError, HaPaneldError
from .install_adb import (
    _async_repair_app_permissions,
    async_repair_installed_app_permissions,
)
from .install_network import InstallNetworkError
from .release import ReleaseArtifact
from .repairs_permission import turned_off_reporter
from .shelly_overlay import async_record_shelly_overlay, shelly_overlay_shown
from .update_errors import UPDATE_LOGGER as _LOGGER

if TYPE_CHECKING:
    from .coordinator import HaPaneldDataUpdateCoordinator


# How long the permission repair after an update waits for the panel's ADB to
# answer again: twelve tries, fifteen seconds apart.
_PERMISSION_REPAIR_ATTEMPTS = 12
_PERMISSION_REPAIR_RETRY_SECONDS = 15


def install_connection_unstarted(error: CannotConnectError) -> bool:
    """Only an aiohttp connection failure proves a commit was never sent."""
    return isinstance(error.__cause__, ClientConnectorError)


async def _retry_unstarted_install(start: Callable[[], Awaitable[None]]) -> None:
    """Retry once only when no connection was made to the panel."""
    try:
        await start()
    except CannotConnectError as err:
        if not install_connection_unstarted(err):
            raise
        await asyncio.sleep(1)
        await start()


async def async_repair_update_permissions(
    hass: HomeAssistant,
    coordinator: HaPaneldDataUpdateCoordinator,
    artifact: ReleaseArtifact,
    *,
    admit_adb_target: Callable[
        [ReleaseArtifact, AdbCredential | None],
        Awaitable[tuple[AdbInstallTarget, AdbCredential, AdbRootMode] | None],
    ],
    panel_name: Callable[[], str],
) -> None:
    """Reuse already-authorized ADB after a healthy LAN update, without relaunch."""
    for attempt in range(_PERMISSION_REPAIR_ATTEMPTS):
        if attempt:
            await asyncio.sleep(_PERMISSION_REPAIR_RETRY_SECONDS)
        snapshot = coordinator.data
        # Read again on every try: the panel may have changed while ADB
        # was quiet.
        descriptor = artifact.descriptor
        skipped = (
            "no install descriptor"
            if descriptor is None
            else "no panel reading"
            if snapshot is None
            else "panel identity changed"
            if coordinator.identity_mismatch
            else "last panel reading failed"
            if not coordinator.available
            else f"panel reports {snapshot.health.version}, not {artifact.version}"
            if snapshot.health.version != artifact.version
            else f"panel reports package {snapshot.health.package}"
            if not reports_package(snapshot.health.package, descriptor.package_id)
            else None
        )
        if skipped is not None:
            _LOGGER.debug(
                "No permission repair after updating %s: %s",
                panel_name(),
                skipped,
            )
            return
        assert descriptor is not None
        try:
            entry = coordinator._entry()
            report = (
                None if entry is None else turned_off_reporter(hass, entry.entry_id)
            )
            target = (
                await local_adb.async_target(hass, entry, coordinator.client.address)
                if entry is not None
                else None
            )
            keep_shelly = shelly_overlay_shown(entry)
            record_shelly = (
                None
                if entry is None
                else lambda mode, target_entry=entry: async_record_shelly_overlay(
                    hass, target_entry, mode
                )
            )
            if target is not None:
                device = target.local_shell
                assert device is not None

                try:
                    await _async_repair_app_permissions(
                        device,
                        target,
                        descriptor.package_id,
                        descriptor.launch_component,
                        report_denials=report,
                        keep_shelly_overlay=keep_shelly,
                        on_shelly_overlay=record_shelly,
                    )
                except _MalformedAdbResponse as err:
                    raise InstallAdbError(
                        InstallAdbErrorCode.TARGET_UNREACHABLE
                    ) from err
                return
            # A successful update never requests new ADB trust or creates a key.
            credential = await async_get_durable_adb_credential(hass)
            admitted = await admit_adb_target(artifact, credential)
            if admitted is None:
                _LOGGER.debug(
                    "No permission repair after updating %s: ADB target not admitted",
                    panel_name(),
                )
                return
            target, credential, root_mode = admitted
            await async_repair_installed_app_permissions(
                target,
                credential.signer,
                descriptor,
                expected_root_mode=root_mode,
                report_denials=report,
                keep_shelly_overlay=keep_shelly,
                on_shelly_overlay=record_shelly,
            )
        except InstallAdbError as err:
            # A restarting app re-asserts network ADB, so the panel's ADB
            # can stop answering for a while after the dashboard is back.
            if (
                err.code is InstallAdbErrorCode.TARGET_UNREACHABLE
                and attempt + 1 < _PERMISSION_REPAIR_ATTEMPTS
                and not await local_adb.async_held_lease(
                    hass,
                    coordinator._entry(),
                    coordinator.client.address,
                    "Repairing permissions after an update",
                    # A restarted app that has not said so may yet reconnect.
                    reported_only=True,
                    client=coordinator.client,
                )
            ):
                _LOGGER.debug(
                    "ADB on %s not answering yet after the update; retrying",
                    panel_name(),
                )
                continue
            _LOGGER.debug(
                "No permission repair after updating %s: %r",
                panel_name(),
                err,
            )
            return
        except (
            AdbCredentialError,
            InstallNetworkError,
            HaPaneldError,
            OSError,
        ) as err:
            # The dashboard already runs. An unavailable optional repair
            # route does not change the successful update's result.
            _LOGGER.debug(
                "No permission repair after updating %s: %r",
                panel_name(),
                err,
            )
            return
        _LOGGER.debug("Repaired permissions after updating %s", panel_name())
        return
