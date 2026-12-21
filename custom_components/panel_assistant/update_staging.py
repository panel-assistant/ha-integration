"""Home Assistant sending a signed build to a panel: over the LAN, or over ADB.

Each delivery backs the panel up first, fetches and verifies the exact build,
stages it on the panel or replaces the installed package over authorized ADB,
re-admits it immediately before the command that changes the panel, and then
waits for the panel to return on that build.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import AsyncIterator, Callable
from functools import partial
from pathlib import Path
from tempfile import mkstemp

from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import local_adb
from .adb_credentials import (
    AdbCredential,
    AdbCredentialError,
    async_get_durable_adb_credential,
)
from .adb_protocol import (
    AdbInstallTarget,
    InstallAdbError,
    InstallOutcome,
    LaunchOutcome,
)
from .app_identity import reports_package
from .build_feed import BuildDownloadError, BuildFeedError, async_download_build
from .client import (
    CannotConnectError,
    HaPaneldError,
    InvalidResponseError,
    PanelHealth,
    UpdateApprovalRequiredError,
    UpdateBusyError,
    UpdateRejectedError,
    UploadDisabledError,
)
from .coordinator import HaPaneldDataUpdateCoordinator, PanelSnapshot
from .install_adb import (
    async_launch_installed_app,
    async_preflight_install,
    async_update_installed_apk,
)
from .panel_backup import PanelBackupInvalidError, async_store_panel_backup
from .release import _RELEASE_SIGNER_CERTIFICATE_SHA256, ReleaseArtifact
from .repairs_permission import turned_off_reporter
from .repairs_update_route import async_confirm_update_route
from .session_carrier import SessionCarrier, UpdateCarrier
from .update_errors import UPDATE_LOGGER as _LOGGER
from .update_errors import (
    PanelInstallFailureError,
    _KeyedUpdateRefusalError,
    _update_error,
    _UpdateRefusalError,
    _verification_error,
)
from .update_offer import UpdateOffer
from .update_panel_install import _retry_unstarted_install
from .update_progress import UpdateProgress
from .update_route import (
    ROUTE_ADB,
    ROUTE_SESSION,
    ROUTE_STAGED,
    async_adb_route,
    async_relaunch_stopped_app,
)

# A panel's refusal of a build its own order ranks lower (panelUpdateRefusal).
_DOWNGRADE_REFUSAL = "panel-app downgrades are not permitted"
LEGACY_HELPER_FAILURE = "install failed: daemon install failed"
_VERIFIER_UNAVAILABLE = "install failed: the root helper could not run APK verification"


def _write_update_apk(apk: bytes) -> Path:
    """Write the verified APK to a new private temporary file; return its path."""
    descriptor, name = mkstemp(prefix="panel-assistant-update-", suffix=".apk")
    path = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as file:
            file.write(apk)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def _remove_update_apk(path: Path) -> None:
    path.unlink(missing_ok=True)


def _remove_when_written(hass: HomeAssistant, created: asyncio.Future[Path]) -> None:
    """Remove a file whose writer was abandoned, once the write has finished."""
    if not created.cancelled() and created.exception() is None:
        hass.async_add_executor_job(_remove_update_apk, created.result())


@contextlib.asynccontextmanager
async def _async_update_apk_file(
    hass: HomeAssistant, apk: bytes
) -> AsyncIterator[Path]:
    """Hold the APK in a temporary file whose filesystem work runs in the executor.

    The file is owned here from the moment the executor creates it. A caller
    cancelled while it is being written still has it removed when the write
    ends, and the removal itself cannot be cancelled once it is submitted.
    """
    created = hass.async_add_executor_job(_write_update_apk, apk)
    try:
        path = await asyncio.shield(created)
    except asyncio.CancelledError:
        created.add_done_callback(partial(_remove_when_written, hass))
        raise
    try:
        yield path
    finally:
        await asyncio.shield(hass.async_add_executor_job(_remove_update_apk, path))


class BuildDelivery:
    """Send one panel a signed build and follow it until the panel runs it."""

    def __init__(
        self,
        entry_id: str,
        coordinator: HaPaneldDataUpdateCoordinator,
        offer: UpdateOffer,
        progress: UpdateProgress,
        *,
        installed_code: Callable[[], int | None],
        record_code: Callable[[int, tuple[str, str]], None],
        record_route: Callable[[str, str], None],
        panel_name: Callable[[], str],
    ) -> None:
        self._entry_id = entry_id
        self._coordinator = coordinator
        self._offer = offer
        self._progress = progress
        # The running build number: read, and set once a delivery proves it.
        self._installed_code = installed_code
        self._record_code = record_code
        # Says on the entity which way this update reached the panel.
        self._record_route = record_route
        self._panel_name = panel_name
        # Set for the length of one update carried by the panel's session.
        self.session = False

    def _carrier(self, hass: HomeAssistant) -> UpdateCarrier:
        """The panel calls of the update in progress: its session, or HTTP."""
        if self.session:
            return SessionCarrier(hass, self._entry_id)
        return self._coordinator.client

    async def async_deliver_build(
        self,
        hass: HomeAssistant,
        artifact: ReleaseArtifact,
        *,
        apk: bytes | None = None,
    ) -> None:
        """Back up, verify, upload and commit one signed build, then prove it."""
        coordinator = self._coordinator
        if coordinator.identity_mismatch:
            raise _update_error("update_unavailable", "The panel identity has changed")
        if not self._offer.allowed(artifact):
            raise _update_error(
                "update_unavailable", "The requested update is unavailable"
            )
        session = coordinator._session()
        entry = hass.config_entries.async_get_entry(self._entry_id)
        address = entry.data.get(CONF_ADDRESS) if entry else None
        identity = entry.unique_id if entry else None
        carrier = self._carrier(hass)
        route = ROUTE_SESSION if self.session else ROUTE_STAGED
        snapshot: PanelSnapshot | None = coordinator.data
        descriptor = artifact.descriptor
        if snapshot is None or descriptor is None:
            # Nothing has been read from the panel, so there is no build to
            # replace and none to prove the replacement against; a release
            # without its signed descriptor names no app to prove.
            raise _update_error(
                "update_unavailable",
                "The requested Panel Assistant update is unavailable",
            )
        package_id = descriptor.package_id
        if not reports_package(snapshot.health.package, package_id):
            raise _update_error(
                "panel_changed_during_update",
                "The panel changed while preparing the update",
            )
        before = (snapshot.health.build, snapshot.health.package)
        await self._async_backup_panel(hass)
        if apk is None:
            try:
                apk = await async_download_build(
                    async_get_clientsession(hass), artifact
                )
            except BuildDownloadError as err:
                raise _update_error(
                    "release_download_failed", "The app release could not be downloaded"
                ) from err
            except BuildFeedError as err:
                raise _verification_error(artifact) from err
        try:
            staged = await carrier.async_stage_apk(apk)
            health = self._coordinator.data.health if self._coordinator.data else None
            panel_changed = health is None or not reports_package(
                health.package, package_id
            )
            staged_mismatch = (
                staged.package != package_id
                or staged.signer != _RELEASE_SIGNER_CERTIFICATE_SHA256
                or staged.version != artifact.version
            )
            if panel_changed or staged_mismatch:
                with contextlib.suppress(HaPaneldError):
                    await carrier.async_discard_apk(staged.token)
                if panel_changed:
                    raise _update_error(
                        "panel_changed_during_update",
                        "The panel changed while preparing the update",
                    )
                raise _update_error(
                    "staged_app_mismatch",
                    "The staged app does not match the signed release details",
                )

            async def commit() -> None:
                try:
                    await self._offer.async_admit(artifact)
                except HomeAssistantError:
                    with contextlib.suppress(HaPaneldError):
                        await carrier.async_discard_apk(staged.token)
                    raise
                await carrier.async_commit_apk(staged.token)

            await _retry_unstarted_install(commit)
        except UploadDisabledError as err:
            raise _update_error(
                "upload_disabled", "The panel does not accept app uploads"
            ) from err
        except UpdateBusyError as err:
            raise _update_error(
                "update_busy", "The panel is busy with another operation"
            ) from err
        except UpdateApprovalRequiredError as err:
            raise _KeyedUpdateRefusalError(
                "update_approval_required",
                "Approve this update on the panel, then try again",
            ) from err
        except (CannotConnectError, InvalidResponseError) as err:
            raise _update_error(
                "update_not_accepted", "The panel did not accept the update request"
            ) from err
        self._record_route(route, artifact.tag)
        self._progress.enter("installing")
        try:
            await self.async_wait_for_build(hass, artifact, before, watch_refusal=True)
        except (UpdateRejectedError, PanelInstallFailureError) as refusal:
            helper = isinstance(refusal, PanelInstallFailureError)
            installed = snapshot.health.version_code
            if installed is None and not helper:
                installed = self._installed_code()
            if installed is None or not 0 < installed < descriptor.version_code:
                raise
            if isinstance(refusal, PanelInstallFailureError):
                # Remove once the old helpers that cannot run the verifier
                # on Android 10+ are no longer in use.
                result = refusal.operation
                if not (
                    (
                        result.install_reason == "staging_failed"
                        and result.message == _VERIFIER_UNAVAILABLE
                    )
                    or (
                        result.install_reason in (None, "helper_failure")
                        and result.message == LEGACY_HELPER_FAILURE
                        and snapshot.health.version in ("1.0.10", "1.0.11")
                    )
                ):
                    raise
            elif _DOWNGRADE_REFUSAL not in str(refusal):
                # Older panels sometimes order higher builds as downgrades.
                raise

            def retry_guard() -> bool:
                # The refresh in the wait proves the stored address against
                # the session. ADB admission then pins that address to this app.
                current = coordinator.data
                if current is None or any(
                    state.status and state.status.network_adb_managed
                    for state in (snapshot, current)
                ):
                    return False
                return (
                    coordinator.reachable
                    and coordinator.last_update_success
                    and not coordinator.identity_mismatch
                    and coordinator._session() is session
                    and hass.config_entries.async_get_entry(self._entry_id) is entry
                    and (
                        entry is None
                        or (
                            entry.unique_id == identity
                            and entry.data.get(CONF_ADDRESS) == address
                        )
                    )
                    and current.health.discovery_id == snapshot.health.discovery_id
                    and current.health.panel_id == snapshot.health.panel_id
                    and current.health.package == snapshot.health.package
                    and current.health.app_build == snapshot.health.app_build
                )

            if helper and not retry_guard():
                raise
            adb = await async_adb_route(
                hass,
                self._entry_id,
                coordinator,
                self._offer,
                self._panel_name,
                expected_build=snapshot.health if helper else None,
            )
            if adb is None or (
                helper and (adb[0].android_sdk < 29 or not retry_guard())
            ):
                raise
            _LOGGER.info(
                "%s refused %s (%s); installing it over ADB",
                self._panel_name(),
                artifact.tag,
                refusal,
            )
            await self.async_deliver_adb(
                hass,
                artifact,
                *adb,
                apk=apk,
                verified_backup_guard=retry_guard if helper else None,
                expected_build=snapshot.health if helper else None,
            )

    async def _async_backup_panel(self, hass: HomeAssistant) -> None:
        """Keep the existing verified backup gate for both install routes."""
        try:
            await async_store_panel_backup(
                hass,
                self._entry_id,
                self._installed_code(),
                await self._carrier(hass).async_backup_panel(),
            )
        except UpdateApprovalRequiredError as err:
            raise _KeyedUpdateRefusalError(
                "update_approval_required",
                "Approve this update on the panel, then try again",
            ) from err
        except PanelBackupInvalidError as err:
            # The archive was unreadable, so nothing here is a backup. Refuse
            # the upgrade rather than replace the app that still holds the
            # only copy of this panel's settings.
            raise _KeyedUpdateRefusalError(
                "panel_backup_failed", "The panel could not be backed up first"
            ) from err
        except (HaPaneldError, OSError) as err:
            raise _KeyedUpdateRefusalError(
                "panel_backup_failed", "The panel could not be backed up first"
            ) from err

    async def async_deliver_adb(
        self,
        hass: HomeAssistant,
        artifact: ReleaseArtifact,
        target: AdbInstallTarget,
        credential: AdbCredential,
        *,
        apk: bytes | None = None,
        verified_backup_guard: Callable[[], bool] | None = None,
        expected_build: PanelHealth | None = None,
    ) -> None:
        """Send one signed replacement through the already-authorized ADB peer."""
        descriptor = artifact.descriptor
        snapshot: PanelSnapshot | None = self._coordinator.data
        if not self._offer.allowed(artifact):
            raise _update_error(
                "update_unavailable", "The requested update is unavailable"
            )
        if (
            descriptor is None
            or snapshot is None
            or not reports_package(snapshot.health.package, descriptor.package_id)
        ):
            raise _update_error(
                "panel_changed_during_update",
                "The panel changed while preparing the update",
            )
        before = (snapshot.health.build, snapshot.health.package)
        entry = hass.config_entries.async_get_entry(self._entry_id)
        if verified_backup_guard is None:
            await self._async_backup_panel(hass)
        if apk is None:
            try:
                apk = await async_download_build(
                    async_get_clientsession(hass), artifact
                )
            except BuildDownloadError as err:
                raise _update_error(
                    "release_download_failed", "The app release could not be downloaded"
                ) from err
            except BuildFeedError as err:
                raise _verification_error(artifact) from err
        # A download or backup may take minutes. Re-prove the same panel and
        # credential immediately before replacing its installed package.
        stored_address = self._coordinator.client.address.stored_value
        fresh = await async_adb_route(
            hass,
            self._entry_id,
            self._coordinator,
            self._offer,
            self._panel_name,
            expected_build=expected_build,
        )
        fresh_target, fresh_credential = fresh if fresh else (None, None)
        if (
            not self._offer.allowed(artifact)
            or (verified_backup_guard is not None and not verified_backup_guard())
            or fresh_target != target
            or fresh_credential is None
            or fresh_credential.generation_id != credential.generation_id
        ):
            raise _update_error(
                "update_unavailable",
                "The requested Panel Assistant update is unavailable",
            )

        async def before_install() -> None:
            await self._offer.async_admit(artifact)
            if verified_backup_guard is not None and not verified_backup_guard():
                raise _update_error(
                    "panel_changed_during_update",
                    "The panel changed while preparing the update",
                )

        try:
            async with _async_update_apk_file(hass, apk) as apk_path:
                outcome = await async_update_installed_apk(
                    target,
                    credential.signer,
                    descriptor,
                    apk_path,
                    before_install=before_install,
                )
        except InstallAdbError as err:
            raise _update_error(
                "update_not_complete", "The panel update did not complete"
            ) from err
        if outcome is InstallOutcome.REFUSED:
            raise _UpdateRefusalError(self._panel_name())
        self._progress.enter("installing")
        try:
            installed = await async_preflight_install(
                target,
                credential.signer,
                descriptor,
                admit_installed_target=True,
            )
            if not installed.target_installed or (
                await async_launch_installed_app(
                    target,
                    credential.signer,
                    descriptor,
                    expected_root_mode=installed.root_mode,
                    report_denials=turned_off_reporter(hass, self._entry_id),
                )
                is not LaunchOutcome.STARTED
            ):
                raise _update_error(
                    "update_not_complete", "The panel update did not complete"
                )
        except InstallAdbError as err:
            raise _update_error(
                "update_not_complete", "The panel update did not complete"
            ) from err
        self._record_route(ROUTE_ADB, artifact.tag)
        await self.async_wait_for_build(hass, artifact, before)
        if entry is None:
            return
        try:
            durable = await async_get_durable_adb_credential(hass)
        except AdbCredentialError:
            # The build returned, but the key used to deliver it is gone.
            return
        if (
            durable.generation_id == credential.generation_id
            and hass.config_entries.async_get_entry(self._entry_id) is entry
            and entry.data.get(CONF_ADDRESS) == stored_address
        ):
            async_confirm_update_route(hass, entry)

    async def async_wait_for_build(
        self,
        hass: HomeAssistant,
        artifact: ReleaseArtifact,
        before: tuple[str, str | None],
        *,
        watch_refusal: bool = False,
    ) -> None:
        """Wait for exactly the committed build, then remember its number.

        An app that installed but never came back is started once over
        authorized ADB, and the owner is told it had stopped. Where no ADB
        lease has to lapse first, that start is tried as soon as the app has
        been absent for the restart grace, not when the whole wait ends.
        """
        started = False

        async def relaunch() -> bool:
            nonlocal started
            if started:
                return False
            started = await async_relaunch_stopped_app(
                hass, self._coordinator, artifact, self._panel_name
            )
            if started:
                _LOGGER.warning(
                    "%s installed %s but its app did not start again; "
                    "Panel Assistant started it over ADB",
                    self._panel_name(),
                    artifact.tag,
                )
            return started

        async def early() -> bool:
            # A lease the stopped app held keeps ADB closed until it lapses,
            # which the end of the wait already allows for.
            entry = self._coordinator._entry()
            if entry is not None and local_adb.recovery_wait(hass, entry):
                return False
            return await relaunch()

        async def wait() -> tuple[int, tuple[str, str]] | None:
            return await self._progress.async_wait_for_build(
                hass,
                artifact,
                before,
                watch_refusal=watch_refusal,
                carrier=self._carrier(hass) if self.session else None,
                absent=early,
            )

        try:
            proven = await wait()
        except HomeAssistantError as err:
            if (
                err.translation_key != "update_not_complete"
                # A panel that answers, over HTTP or its own session, has its app.
                or self._coordinator.available
            ):
                raise
            if not await relaunch() and not self._coordinator.available:
                raise
            # Independent recovery can outlast the app's own restart. A panel
            # that returned meanwhile still has to prove this exact build.
            proven = await wait()
        if proven is not None:
            self._record_code(*proven)
