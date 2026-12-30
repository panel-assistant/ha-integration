"""Home Assistant sending a signed build to a panel: over the LAN, or over ADB.

Each delivery attempts a panel backup first, fetches and verifies the exact build,
stages it on the panel or replaces the installed package over authorized ADB,
re-admits it immediately before the command that changes the panel, and then
waits for the panel to return on that build.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from functools import partial
from pathlib import Path
from tempfile import mkstemp

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.translation import async_get_translations

from . import local_adb, update_progress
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
    PANEL_INSTALL_FAILURE_REASONS,
    PORTAL_VERIFIER,
    PanelHealth,
    normalize_address,
)
from .client_errors import (
    CannotConnectError,
    HaPaneldError,
    InvalidResponseError,
    PanelSessionRequiredError,
    UpdateApprovalRequiredError,
    UpdateBusyError,
    UpdateRejectedError,
    UploadDisabledError,
)
from .const import DOMAIN
from .coordinator import HaPaneldDataUpdateCoordinator
from .install_adb import (
    async_launch_installed_app,
    async_preflight_install,
    async_update_installed_apk,
)
from .install_artifacts import check_artifact_directory
from .panel_backup import async_store_panel_backup
from .release import (
    _RELEASE_SIGNER_CERTIFICATE_SHA256,
    ReleaseArtifact,
    is_feed_build_tag,
)
from .repairs_failure import ApkSubmission, async_record_apk_submission
from .repairs_permission import turned_off_reporter
from .repairs_update_route import async_confirm_update_route
from .runtime import PanelSnapshot
from .session_carrier import (
    CARRIED_BY_SESSION,
    SessionApprovalPendingError,
    SessionFirst,
    SessionNotServedError,
)
from .shelly_overlay import async_record_shelly_overlay, shelly_overlay_shown
from .transport_sessions import (
    async_get_sessions,
    session_manages,
    signal_session_changed,
)
from .update_errors import UPDATE_LOGGER as _LOGGER
from .update_errors import (
    PanelInstallFailureError,
    PanelInstallOutcomeUnknownError,
    PanelNoSpaceError,
    _update_error,
    _UpdateRefusalError,
    _verification_error,
    older_panel_approval_refusal,
    panel_session_error,
)
from .update_offer import UpdateOffer
from .update_panel_install import _retry_unstarted_install, install_connection_unstarted
from .update_progress import StagedInstallRefusedError, UpdateProgress
from .update_route import (
    ROUTE_ADB,
    ROUTE_SESSION,
    ROUTE_STAGED,
    async_adb_route,
    async_relaunch_stopped_app,
)

# A panel's refusal of a build its own order ranks lower (panelUpdateRefusal).
_DOWNGRADE_REFUSAL = "panel-app downgrades are not permitted"
_BUSY_BACKUP_RETRY_SECONDS = 5

type _PanelTarget = tuple[ConfigEntry | None, str | None, str | None]


class UpdateTransferInterrupted(Exception):
    """The paired panel disconnected before any install was submitted."""


class _BackupTargetChangedError(HomeAssistantError):
    """The update no longer owns the target of its backup retry."""

    def __init__(self) -> None:
        super().__init__(
            "The panel changed while preparing the update",
            translation_domain=DOMAIN,
            translation_key="panel_changed_during_update",
        )


def _write_update_apk(apk: bytes, directory: str) -> Path:
    """Write the verified APK to a new private temporary file; return its path."""
    check_artifact_directory(directory)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    descriptor, name = mkstemp(
        dir=directory, prefix="panel-assistant-update-", suffix=".apk"
    )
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
    created = hass.async_add_executor_job(
        _write_update_apk, apk, hass.config.path(".cache", DOMAIN, "updates")
    )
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

    def _panel_target(self, hass: HomeAssistant) -> _PanelTarget:
        entry = hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return None, None, None
        return entry, entry.data.get(CONF_ADDRESS), entry.unique_id

    def _panel_target_current(self, hass: HomeAssistant, target: _PanelTarget) -> bool:
        return (
            not self._coordinator.identity_mismatch
            and self._panel_target(hass) == target
        )

    async def _record_admitted_submission(
        self,
        hass: HomeAssistant,
        artifact: ReleaseArtifact,
        target: _PanelTarget,
        *,
        staged: bool = False,
    ) -> ApkSubmission:
        submission = await async_record_apk_submission(
            hass, self._entry_id, self._offer.label(artifact), artifact
        )
        # The durable write and consent check can yield while Home Assistant
        # withdraws or rekeys the panel's installation at the same address.
        try:
            await self._offer.async_admit(artifact, staged=staged)
            if not self._panel_target_current(hass, target):
                raise _update_error(
                    "panel_changed_during_update",
                    "The panel changed while preparing the update",
                )
        except HomeAssistantError, asyncio.CancelledError:
            await submission.discard()
            raise
        return submission

    def _carrier(self, hass: HomeAssistant) -> SessionFirst:
        """The session for paired panels, with HTTP available to legacy panels."""
        return SessionFirst(hass, self._entry_id, lambda: self._coordinator.client)

    def _require_room(self, artifact: ReleaseArtifact) -> None:
        """Check again: a backup or download before this can take minutes."""
        if self._offer.fits(artifact) is False:
            raise PanelNoSpaceError(self._panel_name())

    def _before_transfer(
        self, artifact: ReleaseArtifact, retry_guard: Callable[[], None] | None
    ) -> Callable[[], None]:
        """The last check on every route, run as the transfer is asked for."""

        def check() -> None:
            if retry_guard is not None:
                retry_guard()
            self._require_room(artifact)

        return check

    async def _async_wait_for_reconnect(self, hass: HomeAssistant) -> None:
        """Wait once for a management session, including one already back."""
        sessions = async_get_sessions(hass)
        connected = asyncio.Event()

        @callback
        def changed() -> None:
            if session_manages(sessions.get(self._entry_id)):
                connected.set()

        unsubscribe = async_dispatcher_connect(
            hass, signal_session_changed(self._entry_id), changed
        )
        try:
            changed()
            async with asyncio.timeout(update_progress._RESTART_HEALTH_GRACE_SECONDS):
                await connected.wait()
        except TimeoutError as err:
            raise UpdateTransferInterrupted from err
        finally:
            unsubscribe()

    async def async_deliver_build(
        self,
        hass: HomeAssistant,
        artifact: ReleaseArtifact,
        *,
        before_commit: Callable[[], Awaitable[None]] | None = None,
        apk: bytes | None = None,
    ) -> None:
        """Deliver one signed build and wait for the panel's approval if required."""
        if self._coordinator.identity_mismatch:
            raise _update_error("update_unavailable", "The panel identity has changed")
        if not self._offer.allowed(artifact):
            raise _update_error(
                "update_unavailable", "The requested update is unavailable"
            )
        carrier = self._carrier(hass)
        snapshot: PanelSnapshot | None = self._coordinator.data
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
        panel = self._panel_target(hass)
        sessions = async_get_sessions(hass)
        retry_guard: Callable[[], None] | None = None
        reconnected = False

        async def transfer[T](send: Callable[[], Awaitable[T]]) -> T:
            """Backup and stage share one reconnect. Commit must never use it."""
            nonlocal reconnected
            while True:
                session = sessions.get(self._entry_id)
                try:
                    return await send()
                except PanelSessionRequiredError:
                    if session is not None and sessions.get(self._entry_id) is session:
                        # A malformed or refused reply on a live session.
                        raise
                    if reconnected:
                        raise UpdateTransferInterrupted from None
                reconnected = True
                await self._async_wait_for_reconnect(hass)
                current = sessions.get(self._entry_id)
                if current is None:
                    raise UpdateTransferInterrupted
                if not self._panel_target_current(hass, panel) or (
                    session is not None and current.did != session.did
                ):
                    raise _BackupTargetChangedError
                await self._coordinator.async_refresh()
                if sessions.get(self._entry_id) is not current:
                    raise UpdateTransferInterrupted
                if not self._panel_target_current(hass, panel):
                    raise _BackupTargetChangedError
                if not self._coordinator.last_update_success:
                    raise UpdateTransferInterrupted
                if retry_guard is not None:
                    retry_guard()
                self._require_room(artifact)
                if is_feed_build_tag(artifact.tag):
                    available = self._offer.selected_feed_build(artifact) is not None
                else:
                    available = self._offer.host_release() == artifact
                if not available:
                    raise _update_error(
                        "update_unavailable", "The requested update is unavailable"
                    )
                await self._offer.async_admit(artifact)

        try:
            retry_guard = await self._async_backup_panel(
                hass, carrier, panel, transfer=transfer
            )
            if apk is None:
                try:
                    apk = await async_download_build(
                        hass, async_get_clientsession(hass), artifact
                    )
                except BuildDownloadError as err:
                    raise _update_error(
                        "release_download_failed",
                        "The app release could not be downloaded",
                    ) from err
                except BuildFeedError as err:
                    raise _verification_error(artifact) from err
            if not self._panel_target_current(hass, panel):
                raise _BackupTargetChangedError
            if retry_guard is not None:
                retry_guard()
            # First, because a renderer that lost its room is no longer allowed.
            self._require_room(artifact)
            await self._offer.async_admit(artifact)
            staged = await transfer(
                partial(
                    carrier.async_stage_apk,
                    apk,
                    before_dispatch=self._before_transfer(artifact, retry_guard),
                )
            )
            if retry_guard is not None:
                retry_guard()

            async def discard_staged() -> None:
                if retry_guard is not None:
                    try:
                        retry_guard()
                    except _BackupTargetChangedError:
                        return
                if self._panel_target_current(hass, panel):
                    with contextlib.suppress(HaPaneldError):
                        await carrier.async_discard_apk(staged.token)

            health = self._coordinator.data.health if self._coordinator.data else None
            panel_changed = (
                not self._panel_target_current(hass, panel)
                or health is None
                or not reports_package(health.package, package_id)
            )
            staged_mismatch = (
                staged.package != package_id
                or staged.signer != _RELEASE_SIGNER_CERTIFICATE_SHA256
                or staged.version != artifact.version
            )
            if panel_changed or staged_mismatch:
                await discard_staged()
                if panel_changed:
                    raise _update_error(
                        "panel_changed_during_update",
                        "The panel changed while preparing the update",
                    )
                raise _update_error(
                    "staged_app_mismatch",
                    "The staged app does not match the signed release details",
                )

            refuse_submission: Callable[[], Awaitable[None]] | None = None
            attempt_id: str | None = None

            async def commit() -> None:
                nonlocal refuse_submission, attempt_id
                try:
                    submission = await self._record_admitted_submission(
                        hass, artifact, panel, staged=True
                    )
                except HomeAssistantError, asyncio.CancelledError:
                    await discard_staged()
                    raise

                async def check_retry() -> None:
                    if retry_guard is not None:
                        try:
                            retry_guard()
                        except _BackupTargetChangedError:
                            await submission.discard()
                            raise

                async def admit_http() -> None:
                    await check_retry()
                    if not self._panel_target_current(hass, panel):
                        await submission.discard()
                        raise _update_error(
                            "panel_changed_during_update",
                            "The panel changed while preparing the update",
                        )

                await check_retry()
                try:
                    attempt_id = await carrier.async_commit_apk(
                        staged.token, before_http=admit_http
                    )
                except SessionApprovalPendingError:
                    # The submitted command may still resume after approval.
                    raise
                except (UpdateRejectedError, CannotConnectError) as err:
                    if (
                        isinstance(err, UpdateRejectedError)
                        or install_connection_unstarted(err)
                        or (
                            isinstance(err, PanelSessionRequiredError)
                            and isinstance(err.__cause__, SessionNotServedError)
                        )
                    ):
                        try:
                            await submission.discard()
                        except asyncio.CancelledError:
                            await discard_staged()
                            raise
                    raise
                if attempt_id is not None:
                    refuse_submission = submission.refuse
                elif snapshot.health.version.startswith("1.0."):
                    # Starting clears the slot, so a refusal is a fresh answer.
                    # A later install can replace it before our poll. Only the
                    # fleet may proceed without proof for this exact attempt.
                    refuse_submission = submission.answered

            if before_commit is not None:
                await before_commit()
            await _retry_unstarted_install(commit)
        except PanelSessionRequiredError as err:
            raise panel_session_error() from err
        except UploadDisabledError as err:
            raise _update_error(
                "upload_disabled", "The panel does not accept app uploads"
            ) from err
        except UpdateBusyError as err:
            raise _update_error(
                "update_busy", "The panel is busy with another operation"
            ) from err
        except UpdateApprovalRequiredError as err:
            raise older_panel_approval_refusal() from err
        except (CannotConnectError, InvalidResponseError) as err:
            raise _update_error(
                "update_not_accepted", "The panel did not accept the update request"
            ) from err
        self._record_route(
            ROUTE_SESSION if carrier.carried_by == CARRIED_BY_SESSION else ROUTE_STAGED,
            artifact.tag,
        )
        self._progress.enter("installing")
        try:
            await self.async_wait_for_build(
                hass,
                artifact,
                before,
                watch_refusal=True,
                legacy_answer=attempt_id is None and refuse_submission is not None,
                attempt_id=attempt_id,
                carrier=carrier,
            )
        except (StagedInstallRefusedError, PanelInstallFailureError) as failure:
            # Only a status tied to this request can refuse its submission.
            # Generic errors and indeterminate replies can follow a commit.
            if (
                refuse_submission is not None
                and self._panel_target_current(hass, panel)
                and (
                    isinstance(failure, StagedInstallRefusedError)
                    or failure.install_reason
                    in (PANEL_INSTALL_FAILURE_REASONS | {PORTAL_VERIFIER})
                    - {"unknown_reply", "helper_failure"}
                )
            ):
                await refuse_submission()

            # The old helper must verify the very APK that fixes it. Keep the
            # legacy ERR receipt until replacement, since ERR is ambiguous.
            installed_code = snapshot.health.version_code
            if (
                not isinstance(failure, PanelInstallFailureError)
                or not failure.verifier_unavailable(snapshot.health.version)
                or installed_code is None
                or not 0 < installed_code < descriptor.version_code
                or (snapshot.status and snapshot.status.network_adb_managed)
            ):
                raise

            def guard_upgrade() -> None:
                if retry_guard is not None:
                    retry_guard()
                current = self._coordinator.data
                if (
                    not self._panel_target_current(hass, panel)
                    or current is None
                    or current.health.app_build != snapshot.health.app_build
                    or current.health.package != snapshot.health.package
                    or current.health.discovery_id != snapshot.health.discovery_id
                    or current.health.panel_id != snapshot.health.panel_id
                    or (current.status and current.status.network_adb_managed)
                ):
                    raise _BackupTargetChangedError

            # A working session does not prove the stored address. Never
            # reopen network ADB for this retry, even for an explicit install.
            if (carrier.requires_session or self._coordinator.connected) and not (
                await self._coordinator.async_verify_address()
            ):
                raise
            guard_upgrade()
            adb = await async_adb_route(
                hass,
                self._entry_id,
                self._coordinator,
                self._offer,
                self._panel_name,
                expected_build=snapshot.health,
            )
            if adb is None or adb[0].android_sdk < 29:
                raise
            _LOGGER.info(
                "%s reported %s; retrying %s over ADB",
                self._panel_name(),
                failure.install_message,
                artifact.tag,
            )
            await self.async_deliver_adb(
                hass,
                artifact,
                *adb,
                apk=apk,
                verified_backup_guard=guard_upgrade,
                expected_build=snapshot.health,
            )
        except UpdateRejectedError as refusal:
            if not self._panel_target_current(hass, panel):
                raise
            if refuse_submission is not None:
                await refuse_submission()
            if attempt_id is None and str(refusal) != f"refused ({_DOWNGRADE_REFUSAL})":
                raise
            # A panel whose own rule refuses a higher build (its version-name
            # order predates build-number order) can only be crossed by
            # Android's installer, which orders by build number alone.
            # For an older panel the status cannot settle this submission.
            # Retain its receipt until the signed replacement is verified.
            adb = (
                await async_adb_route(
                    hass,
                    self._entry_id,
                    self._coordinator,
                    self._offer,
                    self._panel_name,
                )
                if not carrier.requires_session
                and _DOWNGRADE_REFUSAL in str(refusal)
                and descriptor is not None
                and (
                    installed := snapshot.health.version_code or self._installed_code()
                )
                and descriptor.version_code > installed
                else None
            )
            if adb is None:
                raise
            _LOGGER.info(
                "%s refused %s (%s); installing it over ADB",
                self._panel_name(),
                artifact.tag,
                refusal,
            )
            if retry_guard is not None:
                retry_guard()
            await self.async_deliver_adb(
                hass, artifact, *adb, apk=apk, verified_backup_guard=retry_guard
            )

    async def _async_backup_panel(
        self,
        hass: HomeAssistant,
        carrier: SessionFirst,
        target: _PanelTarget,
        *,
        transfer: Callable[[Callable[[], Awaitable[None]]], Awaitable[None]]
        | None = None,
    ) -> Callable[[], None] | None:
        """Require a verified fresh backup if the panel first reports contention."""

        async def save_backup(guard: Callable[[], None] | None = None) -> None:
            if guard is not None:
                guard()
            data, fingerprint = await carrier.async_backup_with_fingerprint(
                before_http=guard
            )
            if guard is not None:
                guard()
            await async_store_panel_backup(
                hass,
                self._entry_id,
                self._installed_code(),
                data,
                fingerprint=fingerprint,
                reclaim_did=carrier.backup_did,
                before_save=guard,
            )
            if guard is not None:
                guard()

        async def backup(guard: Callable[[], None] | None = None) -> None:
            # Reconnect inside the busy retry so it keeps the original target guard.
            if transfer is None:
                await save_backup(guard)
            else:
                await transfer(partial(save_backup, guard))

        notification_id = f"{DOMAIN}_update_backup_failed_{self._entry_id}"
        retry_guard: Callable[[], None] | None = None
        try:
            try:
                await backup()
            except UpdateBusyError:
                client = self._coordinator.client
                revision = client.address_revision
                configured_address = target[1]

                def check_target() -> None:
                    if (
                        not self._panel_target_current(hass, target)
                        or configured_address is None
                        or self._coordinator.client is not client
                        or client.address_revision != revision
                        or client.address != normalize_address(configured_address)
                    ):
                        raise _BackupTargetChangedError

                retry_guard = check_target
                # Progress can be idle while a backup still owns its delivery gate.
                await asyncio.sleep(_BUSY_BACKUP_RETRY_SECONDS)
                await backup(retry_guard)
        except HomeAssistantError, UpdateTransferInterrupted:
            raise
        except Exception as err:
            retrying = retry_guard is not None
            session_required = isinstance(err, PanelSessionRequiredError)
            if (session_required and not retrying) or (
                isinstance(err, UpdateApprovalRequiredError)
                and (retrying or carrier.requires_session)
            ):
                raise
            panel = self._panel_name()
            if not retrying:
                ending = "continues"
            elif isinstance(err, UpdateBusyError):
                ending = "busy"
            elif session_required:
                ending = "reconnect"
            else:
                ending = "stopped"
            _LOGGER.warning(
                "No fresh recovery backup of %s was saved before its update (%s: %s)",
                panel,
                type(err).__name__,
                err,
            )
            key = f"component.{DOMAIN}.common.update_backup_failed_notification"
            strings = await async_get_translations(
                hass, hass.config.language, "common", [DOMAIN]
            )
            persistent_notification.async_create(
                hass,
                strings[f"{key}_{ending}"].format(panel=panel),
                title=strings[f"{key}_title"],
                notification_id=notification_id,
            )
            if session_required or (retrying and isinstance(err, UpdateBusyError)):
                raise
            if retrying:
                raise _update_error(
                    "panel_backup_failed",
                    "The panel could not be backed up, so nothing was installed",
                ) from err
            return None

        persistent_notification.async_dismiss(hass, notification_id)
        return retry_guard

    async def async_deliver_adb(
        self,
        hass: HomeAssistant,
        artifact: ReleaseArtifact,
        target: AdbInstallTarget,
        credential: AdbCredential,
        *,
        apk: bytes | None = None,
        verified_backup_guard: Callable[[], None] | None = None,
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
        if verified_backup_guard is not None:
            verified_backup_guard()
        panel = self._panel_target(hass)
        entry, entry_address, did = panel
        carrier = self._carrier(hass)
        retry_guard = verified_backup_guard
        if retry_guard is None:
            try:
                retry_guard = await self._async_backup_panel(hass, carrier, panel)
            except PanelSessionRequiredError as err:
                raise panel_session_error() from err
            except UpdateApprovalRequiredError as err:
                raise older_panel_approval_refusal() from err
            except UpdateBusyError as err:
                raise _update_error(
                    "update_busy", "The panel is busy with another operation"
                ) from err
        if apk is None:
            try:
                apk = await async_download_build(
                    hass, async_get_clientsession(hass), artifact
                )
            except BuildDownloadError as err:
                raise _update_error(
                    "release_download_failed", "The app release could not be downloaded"
                ) from err
            except BuildFeedError as err:
                raise _verification_error(artifact) from err
        if retry_guard is not None:
            retry_guard()
        # A download or backup may take minutes. Re-prove the same panel and
        # credential immediately before replacing its installed package.
        stored_address = self._coordinator.client.address.stored_value
        if carrier.requires_session and not session_manages(
            async_get_sessions(hass).get(self._entry_id)
        ):
            raise panel_session_error()
        rechecked_panel = self._panel_target(hass)
        rechecked_entry, rechecked_address, rechecked_did = rechecked_panel
        moved = rechecked_address != entry_address

        def managing_session_current() -> bool:
            session = async_get_sessions(hass).get(self._entry_id)
            return session_manages(session) and (
                not moved or (session is not None and bool(did) and session.did == did)
            )

        fresh = await async_adb_route(
            hass,
            self._entry_id,
            self._coordinator,
            self._offer,
            self._panel_name,
            expected_build=expected_build,
        )
        fresh_target, fresh_credential = fresh if fresh else (None, None)
        self._require_room(artifact)
        if (
            rechecked_entry is not entry
            or rechecked_did != did
            or not self._panel_target_current(hass, rechecked_panel)
            or (moved and not managing_session_current())
            or not self._offer.allowed(artifact)
            or fresh_target != target
            or fresh_credential is None
            or fresh_credential.generation_id != credential.generation_id
        ):
            raise _update_error(
                "update_unavailable",
                "The requested Panel Assistant update is unavailable",
            )

        refuse_submission: Callable[[], Awaitable[None]] | None = None

        async def admit_install() -> Callable[[], Awaitable[None]]:
            nonlocal refuse_submission
            # Backup approval can fail before the panel checks for an active
            # operation. Check again before replacing the package over ADB.
            try:
                status = await carrier.async_get_panel_install_status()
            except PanelSessionRequiredError as err:
                raise panel_session_error() from err
            except HaPaneldError:
                pass
            else:
                if status.running:
                    raise _update_error(
                        "update_busy", "The panel is busy with another operation"
                    )
            submission = await self._record_admitted_submission(
                hass, artifact, rechecked_panel, staged=True
            )
            if retry_guard is not None:
                try:
                    retry_guard()
                except _BackupTargetChangedError:
                    await submission.discard()
                    raise
            if (carrier.requires_session or moved) and not managing_session_current():
                await submission.discard()
                raise panel_session_error()

            async def record_refusal() -> None:
                nonlocal refuse_submission
                refuse_submission = None
                await submission.refuse()

            refuse_submission = record_refusal
            return record_refusal

        try:
            async with _async_update_apk_file(hass, apk) as apk_path:
                outcome = await async_update_installed_apk(
                    target,
                    credential.signer,
                    descriptor,
                    apk_path,
                    before_stage=self._before_transfer(artifact, retry_guard),
                    before_install=admit_install,
                )
        except InstallAdbError as err:
            raise _update_error(
                "update_not_complete", "The panel update did not complete"
            ) from err
        if outcome is InstallOutcome.REFUSED:
            if refuse_submission is not None:
                await refuse_submission()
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
                    keep_shelly_overlay=shelly_overlay_shown(entry),
                    on_shelly_overlay=None
                    if entry is None
                    else lambda mode: async_record_shelly_overlay(hass, entry, mode),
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
        await self.async_wait_for_build(hass, artifact, before, carrier=carrier)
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
        carrier: SessionFirst,
        watch_refusal: bool = False,
        legacy_answer: bool = False,
        attempt_id: str | None = None,
    ) -> None:
        """Wait for exactly the committed build, then remember its number.

        Paired panels wait for their native session. A legacy app that
        installed but never came back is started once over
        authorized ADB, and the owner is told it had stopped. Where no ADB
        lease has to lapse first, that start is tried as soon as the app has
        been absent for the restart grace, not when the whole wait ends.
        """
        started = False

        async def relaunch() -> bool:
            nonlocal started
            if started or carrier.requires_session:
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
                attempt_id=attempt_id,
                absent=early,
            )

        try:
            proven = await wait()
        except HomeAssistantError as err:
            if err.translation_key != "update_not_complete" and not isinstance(
                err, PanelInstallOutcomeUnknownError
            ):
                raise
            if carrier.requires_session:
                if not isinstance(
                    err, PanelInstallOutcomeUnknownError
                ) and not session_manages(async_get_sessions(hass).get(self._entry_id)):
                    raise panel_session_error() from err
                raise
            if self._coordinator.available:
                raise
            if not await relaunch() and not self._coordinator.available:
                raise
            # A relaunched app has a new result slot. Only the installed
            # build can settle an earlier delivery without an attempt ID.
            if legacy_answer:
                watch_refusal = False
            # Independent recovery can outlast the app's own restart. A panel
            # that returned meanwhile still has to prove this exact build.
            try:
                proven = await wait()
            except HomeAssistantError as later:
                # The restarted app may have lost the install status. Keep the
                # earlier explanation unless the new watch has its own.
                if later.translation_key == "update_not_complete" and isinstance(
                    err, PanelInstallOutcomeUnknownError
                ):
                    raise err from None
                raise
        if proven is not None:
            self._record_code(*proven)
