"""What an update leaves to the panel after Home Assistant sends the build.

After any update Home Assistant did not send over ADB, an already-authorized ADB
route restores the runtime permissions Android dropped with the old package.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from aiohttp import ClientConnectorError
from homeassistant.config_entries import ConfigEntryState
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
    async_compile_installed_app,
    async_repair_installed_app_permissions,
)
from .install_network import InstallNetworkError
from .panel_operations import panel_operation_active
from .panel_storage import StorageUsage
from .release import ReleaseArtifact
from .repairs_permission import turned_off_reporter
from .shelly_overlay import async_record_shelly_overlay, shelly_overlay_shown
from .update_errors import UPDATE_LOGGER as _LOGGER

if TYPE_CHECKING:
    from .coordinator import HaPaneldDataUpdateCoordinator
    from .runtime import PanelSnapshot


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


# Leave Android's low-storage reserve (10% of /data, at most 500 MiB) plus room
# for the compiled oat/vdex files while the old and new copies coexist.
_COMPILE_MAX_RESERVE_BYTES = 500 * 1024 * 1024
_COMPILE_WORKING_BYTES = 100 * 1024 * 1024


def _compile_has_room(storage: StorageUsage | None) -> bool:
    if (
        storage is None
        or storage.available_bytes is None
        or storage.total_bytes is None
    ):
        return True
    reserve = min(storage.total_bytes // 10, _COMPILE_MAX_RESERVE_BYTES)
    return storage.available_bytes >= reserve + _COMPILE_WORKING_BYTES


def _compile_skip_reason(
    hass: HomeAssistant,
    coordinator: HaPaneldDataUpdateCoordinator,
    artifact: ReleaseArtifact,
    *,
    update_running: Callable[[], bool],
) -> str | None:
    descriptor = artifact.descriptor
    entry = coordinator._entry()
    snapshot: PanelSnapshot | None = coordinator.data
    if descriptor is None:
        return "no install descriptor"
    if entry is None or entry.state is not ConfigEntryState.LOADED:
        return "panel entry not loaded"
    if panel_operation_active(hass, entry.entry_id) or update_running():
        return "update or panel operation active"
    if snapshot is None:
        return "no panel reading"
    if coordinator.identity_mismatch:
        return "panel identity changed"
    if not coordinator.available:
        return "last panel reading failed"
    if snapshot.health.version != artifact.version:
        return f"panel reports {snapshot.health.version}, not {artifact.version}"
    if (
        snapshot.health.version_code is not None
        and snapshot.health.version_code != descriptor.version_code
    ):
        return (
            f"panel reports build {snapshot.health.version_code}, "
            f"not {descriptor.version_code}"
        )
    if not reports_package(snapshot.health.package, descriptor.package_id):
        return f"panel reports package {snapshot.health.package}"
    if snapshot.status is not None and not _compile_has_room(
        snapshot.status.storage_usage
    ):
        return "storage is short"
    return None


async def async_compile_updated_app(
    hass: HomeAssistant,
    coordinator: HaPaneldDataUpdateCoordinator,
    artifact: ReleaseArtifact,
    *,
    admit_adb_target: Callable[
        [ReleaseArtifact, AdbCredential | None],
        Awaitable[tuple[AdbInstallTarget, AdbCredential, AdbRootMode] | None],
    ],
    panel_name: Callable[[], str],
    after: tuple[asyncio.Task[Any], ...] = (),
    update_running: Callable[[], bool] = lambda: False,
) -> bool:
    """Compile the updated app once over existing ADB when the panel has no root.

    Waits for post-update permission repair and device setup to finish so ADB
    commands never overlap, then skips whenever an update is active, the panel
    is unhealthy, the helper or root is available (the app compiles itself), or
    no already-authorized ADB route exists.
    """
    pending = tuple(task for task in after if not task.done())
    if pending:
        await asyncio.wait(pending)
    skipped = _compile_skip_reason(
        hass, coordinator, artifact, update_running=update_running
    )
    if skipped is not None:
        _LOGGER.debug("No app compile after updating %s: %s", panel_name(), skipped)
        return False
    entry = coordinator._entry()
    descriptor = artifact.descriptor
    assert entry is not None and descriptor is not None
    try:
        session = local_adb.session_for(hass, entry)
        if session is not None:
            try:
                recovery = await local_adb.async_recovery_state(hass, entry, session)
            except InstallAdbError, HaPaneldError, OSError:
                recovery = None
            if recovery is not None and (
                recovery.ready or recovery.managed or recovery.helper_needs_upgrade
            ):
                _LOGGER.debug(
                    "No app compile after updating %s: panel helper compiles itself",
                    panel_name(),
                )
                return False
        if await local_adb.async_held_lease(
            hass,
            entry,
            coordinator.client.address,
            "Compiling the app after an update",
            reported_only=True,
            client=coordinator.client,
        ):
            _LOGGER.debug(
                "No app compile after updating %s: panel helper holds ADB lease",
                panel_name(),
            )
            return False
        # Never create or request new ADB trust for post-update compilation.
        credential = await async_get_durable_adb_credential(hass)
        admitted = await admit_adb_target(artifact, credential)
        if admitted is None:
            _LOGGER.debug(
                "No app compile after updating %s: ADB target not admitted",
                panel_name(),
            )
            return False
        target, credential, root_mode = admitted
        if root_mode is not AdbRootMode.ROOTLESS or target.local_shell is not None:
            _LOGGER.debug(
                "No app compile after updating %s: panel has root (%s)",
                panel_name(),
                root_mode,
            )
            return False

        def _may_start_compile() -> bool:
            reason = _compile_skip_reason(
                hass, coordinator, artifact, update_running=update_running
            )
            if reason is not None:
                _LOGGER.debug(
                    "No app compile after updating %s: %s", panel_name(), reason
                )
                return False
            return True

        if not _may_start_compile():
            return False
        compiled = await async_compile_installed_app(
            target,
            credential.signer,
            descriptor,
            expected_root_mode=root_mode,
            may_start=_may_start_compile,
        )
    except (
        InstallAdbError,
        AdbCredentialError,
        InstallNetworkError,
        HaPaneldError,
        OSError,
    ) as err:
        _LOGGER.debug("No app compile after updating %s: %r", panel_name(), err)
        return False
    if compiled:
        _LOGGER.info(
            "Compiled %s on %s after updating to %s",
            descriptor.package_id,
            panel_name(),
            artifact.version,
        )
    else:
        _LOGGER.debug(
            "App compile after updating %s did not finish",
            panel_name(),
        )
    return compiled
