"""Process-wide orchestration for one durable clean-panel installation.

The worker deliberately stops at ``HEALTHY_UNCLAIMED``.  Config-entry
creation remains a config-flow responsibility so a background worker can never
change the integration's endpoint identity contract.  Everything else about a
healthy receipt is owned here: the finalization lease, the read-only re-proof
before an entry is created, recording the entry it became, and settling it when
an entry loads after a restart.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from functools import partial
from hashlib import sha256
from pathlib import Path
from time import monotonic

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util
from yarl import URL

from .adb_credentials import (
    AdbCredential,
    AdbCredentialError,
    async_get_durable_adb_credential,
)
from .adb_protocol import (
    AdbInstallTarget,
    AdbPreflight,
    AdbRootMode,
    InstallAdbError,
    InstallAdbErrorCode,
    InstallOutcome,
    LaunchOutcome,
    async_loopback_get,
    same_physical_target,
)
from .app_identity import reports_package
from .client import (
    HaPaneldClient,
    PanelHealth,
    home_proof_query,
    normalize_address,
    refused_as_rest_off,
)
from .client_errors import (
    CannotConnectError,
    InvalidResponseError,
    NoAnswerError,
    RequestRefusedError,
)
from .const import (
    ANDROID_RELEASE_DOWNLOAD_ROOT,
    DEFAULT_PORT,
    DOMAIN,
    MAX_STATUS_RESPONSE_BYTES,
    STATUS_PATH,
)
from .display_provisioning import async_read_recommended_sizing
from .ha_url import async_offer_ha_url
from .install_adb import (
    DefiniteCleanupReason,
    DisplaySettlementError,
    StagedApk,
    async_apply_display_sizing,
    async_cleanup_staged_apk,
    async_install_staged_apk,
    async_installed_artifact_size,
    async_open_files_install,
    async_preflight_install,
    async_settle_vendor_display,
    async_stage_apk,
    async_start_installed_app,
    async_verify_installed_target,
)
from .install_artifacts import (
    ArtifactCustodyError,
    ArtifactErrorCode,
    async_cleanup_install_artifact,
    async_download_install_artifact,
    async_reconcile_install_artifacts,
)
from .install_artifacts import (
    InstallArtifact as CustodiedArtifact,
)
from .install_jobs import (
    InstallJobManager,
    async_get_install_job_manager,
)
from .install_network import (
    InstallNetworkError,
    InstallNetworkErrorCode,
    PinnedPanelTarget,
    async_revalidate_install_target,
)
from .install_receipt import (
    _CANCELLABLE_PHASES,
    _RESTART_INTERRUPTED_PHASES,
    ADB_INSTALL_BLOCKED_SUBCODE,
    HEALTH_UNREACHABLE_SUBCODE,
    PANEL_TAP_MISSING_SUBCODE,
    InstallArtifact,
    InstallEndReason,
    InstallJobCleanupRequiredError,
    InstallJobError,
    InstallJobReceipt,
    InstallJobRevisionError,
    InstallJobStoreError,
    InstallJobTransitionError,
    InstallPhase,
    InstallResultCode,
    _now_timestamp,
)
from .local_adb import installation_finished
from .release import InstallDescriptor, ReleaseArtifact, is_feed_build_tag
from .renderer_order import WEBVIEW
from .renderer_switch import async_use_bundled_engine
from .runtime import async_get_feed_coordinator
from .status import PanelStatus, home_ui_allows, parse_status_response
from .update_policy import build_allowed, prereleases_allowed
from .webview import WebViewStatus, async_provision_webview

_LOGGER = logging.getLogger(__name__)
_EXECUTOR_DATA_KEY = f"{DOMAIN}.install_executor"
_EXECUTOR_LOCK_DATA_KEY = f"{DOMAIN}.install_executor_lock"
_EXECUTION_ID_DOMAIN = b"ha-paneld-install-execution-v1\0"
# The path is device-local, so one fixed slot bounds remote residue to one file
# without creating a cross-panel collision. Stage removes a file an earlier
# attempt left there in the same ADB connection before writing, so a copy that
# stopped part-way never blocks the next install.
_REMOTE_STAGING_SLOT_ID = sha256(
    b"ha-paneld-device-local-staging-slot-v1\0"
).hexdigest()[:32]
_RELEASE_DOWNLOAD_ROOT = ANDROID_RELEASE_DOWNLOAD_ROOT
_REMOTE_STAGING_PREFIX = "/data/local/tmp/ha-paneld-install-"
# The installed app restarts and may take a while to answer on 8888 and to
# show its setup screen, so the wait ends on the installed app's own identity
# rather than on the first reply. A healthy install leaves on its first
# answer, so the long budget costs nothing when the panel is quick.
_HEALTH_ATTEMPTS = 90
_HEALTH_RETRY_SECONDS = 2.0
# How long nothing may answer on 8888 before the install says so. Measured on
# real panels, the app listens on 8888 within 5 to 14 seconds of starting; a
# minute leaves four times the slowest. A clock bound, because a firewall that
# drops the port makes every attempt also wait out its request timeout.
_HEALTH_WAIT_SECONDS = 60.0
# An app that answered on 8888 earlier in the job and then went silent has not
# shown that the network blocks the port; that keeps the cautious result text.
_HEALTH_STOPPED_ANSWERING = "health:stopped_answering"
# Something answered on 8888 (an HTTP refusal or failure, a dropped reply, a
# stalled body) but not with health: the port is open, so it is not blamed.
_HEALTH_ANSWER_FAILED = "health:answer_failed"
# A fresh panel whose vendor launcher kept the screen hides the app's setup
# screen; after this many such answers the app is started once more.
_SETUP_RELAUNCH_ATTEMPT = 10
_FINALIZER_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}\Z", flags=re.ASCII)
# Every step a live worker takes is bounded on its own, so a job that is still
# unfinished with no worker has stopped. It is ended this long after its
# receipt last changed, so it cannot own its panel for ever; a restart inside
# the window still resumes or quarantines it as before. When a person is at
# the dialog, a job whose worker cannot run again in this process is ended at
# once instead, so they see its result and can start again.
_STALLED_AFTER = timedelta(minutes=15)
# A healthy install waits for its owner to finish the panel's own setup, which
# can mean a walk to the panel. A day later nobody is coming back to that
# dialog: the receipt is let go, and the installed app is added like any other.
_UNCLAIMED_AFTER = timedelta(hours=24)
# How long the owner has to tap the app on a panel whose firmware refuses
# installs over ADB. They may have to walk there; a missed tap is only a retry.
_PANEL_TAP_SECONDS = 15 * 60.0
_PANEL_TAP_POLL_SECONDS = 3.0
# How long a cancel waits for a live worker to notice it and stop.
_CANCEL_WAIT_SECONDS = 30.0

_SAFE_RESUME_PHASES = frozenset(
    {
        InstallPhase.APPROVED,
        InstallPhase.AUTHORIZING,
        InstallPhase.PREFLIGHT,
        InstallPhase.DOWNLOADING,
        InstallPhase.ARTIFACT_READY,
        InstallPhase.REVALIDATING,
        InstallPhase.INSTALLED,
        InstallPhase.HEALTH_CHECK,
    }
)
_AMBIGUOUS_ADB_ERRORS = frozenset(
    {
        InstallAdbErrorCode.STAGE_AMBIGUOUS,
        InstallAdbErrorCode.STAGE_VERIFICATION_FAILED,
        InstallAdbErrorCode.INSTALL_AMBIGUOUS,
        InstallAdbErrorCode.LAUNCH_AMBIGUOUS,
        InstallAdbErrorCode.CLEANUP_AMBIGUOUS,
    }
)
_PREFLIGHT_REJECTIONS = frozenset(
    {
        InstallAdbErrorCode.TARGET_CHANGED,
        InstallAdbErrorCode.TARGET_INCOMPATIBLE,
        InstallAdbErrorCode.TARGET_NOT_CLEAN,
        InstallAdbErrorCode.ROOT_STATE_AMBIGUOUS,
    }
)
_ARTIFACT_REJECTIONS = frozenset(
    {
        ArtifactErrorCode.DESCRIPTOR_REQUIRED,
        ArtifactErrorCode.CONTRACT_INVALID,
        ArtifactErrorCode.JOB_ID_INVALID,
        ArtifactErrorCode.PATH_INVALID,
        ArtifactErrorCode.READY_INVALID,
        ArtifactErrorCode.REDIRECT_INVALID,
        ArtifactErrorCode.HTTP_STATUS,
        ArtifactErrorCode.RESPONSE_INVALID,
        ArtifactErrorCode.TOO_LARGE,
        ArtifactErrorCode.SIZE_MISMATCH,
        ArtifactErrorCode.DIGEST_MISMATCH,
        ArtifactErrorCode.IO_FAILED,
    }
)


@dataclass(frozen=True, slots=True)
class _FrozenExecution:
    """Runtime forms reconstructed solely from one authenticated receipt."""

    pinned: PinnedPanelTarget
    adb_target: AdbInstallTarget
    descriptor: InstallDescriptor
    release: ReleaseArtifact
    execution_id: str


def health_is_installed_app(
    health: PanelHealth, installed: InstallArtifact | InstallDescriptor
) -> bool:
    """Decide whether this health line is the app a receipt installed.

    The one definition every consumer of a receipt applies: the worker's health
    phase, flow finalization and entry recovery must never disagree about what
    counts as installed.

    The version alone is not enough: the old app is built from the same tree
    and can carry the very version being installed. The app always reports its
    own application id, so an install requires that id and never accepts a
    reply that omits it.
    """
    return health.version == installed.version_name and reports_package(
        health.package, installed.package_id
    )


class FinalizationOutcome(StrEnum):
    """What re-proving one healthy receipt concluded, for the flow to present."""

    # The installed app is proven. The caller keeps the lease until the entry
    # exists and it hands the entry id to async_consume_finalization.
    VERIFIED = "verified"
    # Another owner holds finalization, this owner is already verifying, or the
    # receipt is no longer waiting to be claimed.
    BUSY = "busy"
    # Transient loss: the receipt is untouched and may be finalized again.
    RETRY = "retry"
    # The panel no longer matches the receipt; that drift is now durable.
    RECOVERY_REQUIRED = "recovery_required"
    # The durable store refused the receipt.
    RECEIPT_ERROR = "receipt_error"


@dataclass(frozen=True, slots=True)
class FinalizationResult:
    """One finalization verdict, with the health that proved a VERIFIED one."""

    outcome: FinalizationOutcome
    health: PanelHealth | None = None
    installed_by_job: bool = False


@dataclass(slots=True)
class _FinalizerLease:
    """The one owner allowed to finalize a healthy receipt, and what it is doing."""

    owner: str
    verifying: bool = False
    release_requested: bool = False


def _setup_screen_hidden(status: PanelStatus, home_claim_deferred: bool) -> bool:
    """Whether a fresh panel only has its setup screen behind another app.

    Only a HOME claim the app deferred until its first setup may pass this way;
    a claimed HOME keeps the strict proof.
    """
    return (
        home_claim_deferred
        and status.home_ui is not None
        and status.home_ui.get("state") == "blocked"
    )


class _LoopbackInvalidResponseError(InvalidResponseError):
    """The panel's loopback answered, but not with a status it could prove."""


@dataclass(slots=True)
class _HomeLoopback:
    """Whether this run's HEALTH_CHECK may still read HOME over loopback.

    One failed loopback read ends the fallback for the whole phase, a
    display-settlement relaunch's poll included, so a stalled ADB costs its
    timeout once.
    """

    available: bool = True
    #: A Shelly display was settled and the app started again after it: from
    #: here on only an app in front is a success.
    display_settled: bool = False


class _CancellationObserved(Exception):
    """Carry a freshly read cancellation without losing its receipt revision."""

    def __init__(self, receipt: InstallJobReceipt) -> None:
        self.receipt = receipt
        super().__init__()


class _PauseJob(Exception):
    """Leave a safe durable phase resumable after local cleanup could not finish."""

    def __init__(self, *, nonrestartable: bool = False) -> None:
        self.nonrestartable = nonrestartable
        super().__init__()


class InstallExecutor:
    """Own exactly one detached background worker for each durable job."""

    def __init__(self, hass: HomeAssistant, manager: InstallJobManager) -> None:
        self._hass = hass
        self._manager = manager
        self._lock = asyncio.Lock()
        self._resume_lock = asyncio.Lock()
        self._tasks: dict[str, asyncio.Task[None]] = {}
        # What a waiting dialog says while a job's worker runs, when that is
        # not plain installing, and the event that wakes it at each change.
        self._dialog_steps: dict[str, str] = {}
        self._dialog_changes: dict[str, asyncio.Event] = {}
        self._finalizers: dict[str, _FinalizerLease] = {}
        # A cancelled worker may have been interrupted inside a mutation phase.
        # Never restart it in the same process, whose manager still owns the old
        # in-memory claim. A new HA process will reclaim or quarantine durably.
        self._nonrestartable_workers: set[str] = set()
        # Jobs being ended right now. Ending awaits the removal of the job's
        # private download, and no finalizer may take the job in that gap.
        self._ending: set[str] = set()
        # The next look at unfinished jobs nobody is advancing, and its time.
        self._end_timer: CALLBACK_TYPE | None = None
        self._next_look: datetime | None = None
        self._stop_listener: CALLBACK_TYPE | None = None

    def _feed_url(self) -> URL | None:
        """Where feed builds are fetched from, when a build feed is configured."""
        coordinator = async_get_feed_coordinator(self._hass)
        return coordinator.feed_url if coordinator is not None else None

    async def async_ensure_job(self, job_id: str) -> asyncio.Task[None] | None:
        """Start or join one process-wide worker without duplicating side effects."""
        async with self._lock:
            running = self._tasks.get(job_id)
            if running is not None:
                return running
            if job_id in self._nonrestartable_workers:
                return None
            receipt = await self._manager.async_get(job_id)
            if receipt.is_terminal or receipt.phase is InstallPhase.HEALTHY_UNCLAIMED:
                return None
            task = self._hass.async_create_background_task(
                self._async_run(job_id),
                f"ha-paneld install {job_id}",
                eager_start=False,
            )
            self._tasks[job_id] = task
            task.add_done_callback(partial(self._worker_done, job_id))
            return task

    async def async_wait(
        self, job_id: str, *, while_step: str | None = None
    ) -> InstallJobReceipt:
        """Wait for current progress without giving the caller worker ownership.

        With ``while_step`` the wait also ends when the worker is no longer in
        that ``dialog_step``, so the dialog can say what happens now.
        """
        task = await self.async_ensure_job(job_id)
        if task is not None:
            if while_step is not None:
                if self.dialog_step(job_id) == while_step:
                    change = self._dialog_changes.setdefault(job_id, asyncio.Event())
                    changed = asyncio.ensure_future(change.wait())
                    try:
                        await asyncio.wait(
                            {task, changed}, return_when=asyncio.FIRST_COMPLETED
                        )
                    finally:
                        changed.cancel()
            else:
                await asyncio.shield(task)
        return await self._manager.async_get(job_id)

    def _enter_dialog_step(self, job_id: str, step: str) -> None:
        self._dialog_steps[job_id] = step
        if (change := self._dialog_changes.pop(job_id, None)) is not None:
            change.set()

    def dialog_step(self, job_id: str) -> str | None:
        """The progress text for the job's live worker; None without one."""
        task = self._tasks.get(job_id)
        if task is None or task.done():
            return None
        return self._dialog_steps.get(job_id, "installing")

    async def async_resume_loaded_jobs(self) -> tuple[str, ...]:
        """Resume durable jobs when the domain starts, with or without an entry.

        This function does not register an HA startup hook. With neither a
        config entry nor YAML configuration Home Assistant does not set up the
        custom integration, so a later config flow must call
        :meth:`async_ensure_job` to resume the job.
        """
        async with self._resume_lock:
            resumed: list[str] = []
            for receipt in await self._manager.async_list():
                # A running worker is never duplicated nor has its artifact
                # cleaned, even when a failed read or save dropped its claim.
                if (
                    receipt.is_terminal
                    or receipt.phase is InstallPhase.HEALTHY_UNCLAIMED
                    or receipt.job_id in self._tasks
                ):
                    continue
                try:
                    if receipt.phase in _RESTART_INTERRUPTED_PHASES:
                        try:
                            await self._async_claim(receipt)
                        except InstallJobRevisionError:
                            receipt = await self._manager.async_get(receipt.job_id)
                            if receipt.phase in _RESTART_INTERRUPTED_PHASES:
                                await self._async_claim(receipt)
                    elif (
                        receipt.phase in _SAFE_RESUME_PHASES
                        and await self.async_ensure_job(receipt.job_id) is not None
                    ):
                        resumed.append(receipt.job_id)
                except (_PauseJob, InstallJobError) as err:
                    # Left as it is for the look that ends stalled jobs; the
                    # others are still resumed.
                    _LOGGER.warning(
                        "Install resume paused: panel=%s stage=%s cause=%s job=%s",
                        receipt.target.address,
                        receipt.phase.value,
                        type(err).__name__,
                        receipt.job_id,
                    )
            return tuple(resumed)

    async def _async_acquire_finalizer(
        self, job_id: str, owner: str
    ) -> InstallJobReceipt | None:
        """Grant one owner the exclusive HEALTHY_UNCLAIMED finalization lease.

        Returns the receipt read under the lease, or None when another owner
        holds it or the receipt is no longer waiting to be claimed.
        """
        if not isinstance(owner, str) or _FINALIZER_ID.fullmatch(owner) is None:
            raise InstallJobTransitionError
        async with self._lock:
            receipt = await self._manager.async_get(job_id)
            if receipt.phase is not InstallPhase.HEALTHY_UNCLAIMED:
                return None
            lease = self._finalizers.get(job_id)
            if lease is None:
                self._finalizers[job_id] = _FinalizerLease(owner)
                return receipt
            return receipt if lease.owner == owner else None

    def release_finalizer(self, job_id: str, owner: str) -> None:
        """Release only this owner's lease, and never mid-verification.

        Synchronous, so no cancellation can interrupt a release half-done and
        nothing has to be drained. A release asked for while this owner's own
        verification is still reading the panel takes effect when that
        verification exits, so a second finalizer never verifies beside it.
        """
        lease = self._finalizers.get(job_id)
        if lease is None or lease.owner != owner:
            return
        if lease.verifying:
            lease.release_requested = True
            return
        del self._finalizers[job_id]

    def is_finalizer_active(self, job_id: str) -> bool:
        """Tell whether any owner currently holds finalization of this receipt."""
        return job_id in self._finalizers

    async def async_verify_finalization(
        self, job_id: str, owner: str
    ) -> FinalizationResult:
        """Re-prove one healthy receipt under the lease, before an entry exists.

        Every outcome but VERIFIED releases the lease before returning, and so
        does cancellation. VERIFIED keeps it, because the entry is not added
        yet: the owner hands the lease back through async_consume_finalization,
        or through release_finalizer if it adds no entry after all.
        """
        if not isinstance(owner, str) or _FINALIZER_ID.fullmatch(owner) is None:
            return FinalizationResult(FinalizationOutcome.RECEIPT_ERROR)
        if job_id in self._ending:
            # The install is being ended; its panel is not verified under it.
            return FinalizationResult(FinalizationOutcome.BUSY)
        # Reserved before the first await, so a release asked for while the
        # receipt is still being read is recorded rather than lost, and the
        # panel is never contacted for an owner that has already gone.
        lease = self._finalizers.get(job_id)
        if lease is None:
            lease = self._finalizers[job_id] = _FinalizerLease(owner, verifying=True)
        elif lease.owner != owner or lease.verifying:
            return FinalizationResult(FinalizationOutcome.BUSY)
        else:
            lease.verifying = True
        keep = False
        try:
            receipt = await self._manager.async_get(job_id)
            if (
                receipt.phase is not InstallPhase.HEALTHY_UNCLAIMED
                or lease.release_requested
            ):
                return FinalizationResult(FinalizationOutcome.BUSY)
            result = await self._async_reverify(receipt)
            keep = result.outcome is FinalizationOutcome.VERIFIED
            return result
        except InstallJobError:
            return FinalizationResult(FinalizationOutcome.RECEIPT_ERROR)
        except Exception:
            _LOGGER.exception("Unexpected exception while verifying final install")
            return FinalizationResult(FinalizationOutcome.RETRY)
        finally:
            lease.verifying = False
            if not keep or lease.release_requested:
                self.release_finalizer(job_id, owner)

    async def async_consume_finalization(
        self, job_id: str, owner: str, entry_id: str
    ) -> None:
        """Record the entry a verified receipt became, then release its lease.

        The entry already exists when this runs. Nothing here may raise into
        Home Assistant, which would report the entry failed or remove it.
        """
        try:
            receipt = await self._async_acquire_finalizer(job_id, owner)
            if receipt is not None:
                await self._manager.async_transition(
                    job_id,
                    receipt.revision,
                    InstallPhase.CONSUMED,
                    result_code=InstallResultCode.ENTRY_CREATED,
                    consumed_entry_id=entry_id,
                )

                installation_finished(self._hass, entry_id)
        except Exception:
            _LOGGER.warning("Unable to consume a completed ha-paneld install receipt")
        finally:
            self.release_finalizer(job_id, owner)

    async def async_reconcile_entry(
        self, entry_id: str, address: str, health: PanelHealth
    ) -> bool:
        """Settle a healthy receipt a loaded entry turns out to be the result of.

        A restart between entry creation and consumption leaves the receipt
        waiting to be claimed. The entry's own first health read settles it with
        the same rule the worker and the flow apply, under the same lease, so a
        flow still finalizing it keeps it. True when it consumed one here.
        """
        owner = f"setup_{entry_id}"
        job_id: str | None = None
        try:
            job_id = next(
                (
                    candidate.job_id
                    for candidate in await self._manager.async_list()
                    if candidate.phase is InstallPhase.HEALTHY_UNCLAIMED
                    and candidate.target.address == address
                ),
                None,
            )
            if job_id is None:
                return False
            receipt = await self._async_acquire_finalizer(job_id, owner)
            if receipt is None:
                return False
            if health_is_installed_app(health, receipt.artifact):
                await self._manager.async_transition(
                    job_id,
                    receipt.revision,
                    InstallPhase.CONSUMED,
                    result_code=InstallResultCode.ENTRY_CREATED,
                    consumed_entry_id=entry_id,
                )

                installation_finished(self._hass, entry_id)
                return True
            await self._manager.async_transition(
                job_id,
                receipt.revision,
                InstallPhase.RECOVERY_REQUIRED,
                result_code=InstallResultCode.VERIFICATION_REQUIRED,
                result_subcode="finalization:entry_health_mismatch",
            )
        except Exception:
            _LOGGER.warning("Unable to reconcile a durable ha-paneld install receipt")
        finally:
            if job_id is not None:
                self.release_finalizer(job_id, owner)
        return False

    async def _async_reverify(self, receipt: InstallJobReceipt) -> FinalizationResult:
        """Prove the panel still is what this receipt installed, read-only."""
        try:
            await async_revalidate_install_target(self._hass, _pinned_target(receipt))
        except InstallNetworkError as err:
            if err.code in {
                InstallNetworkErrorCode.RESOLUTION_FAILED,
                InstallNetworkErrorCode.RESOLUTION_TIMEOUT,
            }:
                return FinalizationResult(FinalizationOutcome.RETRY)
            return await self._async_reject_healthy(receipt, _result_subcode(err))

        try:
            credential = await async_get_durable_adb_credential(self._hass)
        except AdbCredentialError as err:
            return await self._async_reject_healthy(receipt, _result_subcode(err))
        except Exception:
            _LOGGER.exception("Unexpected exception while loading final ADB identity")
            return await self._async_reject_healthy(
                receipt, "finalization:credential_error"
            )
        if credential.generation_id != receipt.adb_credential_id:
            return await self._async_reject_healthy(
                receipt, "finalization:credential_changed"
            )

        stored_root_mode = receipt.preflight_root_mode
        if stored_root_mode is None:
            return await self._async_reject_healthy(
                receipt, "finalization:root_mode_missing"
            )
        adb_target = _adb_target(receipt)
        try:
            await async_verify_installed_target(
                adb_target,
                credential.signer,
                expected_root_mode=AdbRootMode(stored_root_mode),
                # The package this receipt installed.
                package_id=receipt.artifact.package_id,
            )
        except InstallAdbError as err:
            if err.code is InstallAdbErrorCode.TARGET_UNREACHABLE:
                return FinalizationResult(FinalizationOutcome.RETRY)
            return await self._async_reject_healthy(receipt, _result_subcode(err))

        panel = HaPaneldClient(async_get_clientsession(self._hass), adb_target.address)
        try:
            health = await panel.async_get_health()
        except CannotConnectError:
            return FinalizationResult(FinalizationOutcome.RETRY)
        except InvalidResponseError:
            return await self._async_reject_healthy(receipt, "health:invalid_response")

        if not health_is_installed_app(health, receipt.artifact):
            return await self._async_reject_healthy(receipt, "health:identity_mismatch")
        try:
            status = await self._async_home_status(
                panel, receipt, adb_target, receipt.home_claim_deferred
            )
        except CannotConnectError, AdbCredentialError, InstallAdbError:
            return FinalizationResult(FinalizationOutcome.RETRY)
        except InvalidResponseError:
            return await self._async_reject_healthy(receipt, "home_ui:invalid_response")
        if not home_ui_allows(status, setup=True) and (
            receipt.display_settled
            or not _setup_screen_hidden(status, receipt.home_claim_deferred)
        ):
            return await self._async_reject_healthy(receipt, "home_ui:not_ready")
        return FinalizationResult(
            FinalizationOutcome.VERIFIED,
            health,
            installed_by_job=receipt.installed_by_job,
        )

    async def _async_home_status(
        self,
        panel: HaPaneldClient,
        receipt: InstallJobReceipt,
        adb_target: AdbInstallTarget,
        setup_foreground: bool,
        *,
        loopback: bool = True,
    ) -> PanelStatus:
        """Read the HOME proof, over the panel's own loopback when REST is managed.

        A set-up panel whose REST API is managed serves its status only to the
        Home Assistant addresses its session recorded, and to loopback. This
        install may come from another address, so that refusal is answered
        through ADB with the key generation the receipt approved. Without
        ``loopback`` the refusal is raised as it came. A failed loopback read
        raises ``AdbCredentialError`` or ``InstallAdbError``; an unusable
        loopback answer raises ``_LoopbackInvalidResponseError``.
        """
        try:
            return await panel.async_get_status(
                home_proof=True, setup_foreground=setup_foreground
            )
        except RequestRefusedError as err:
            if not loopback or not refused_as_rest_off(err):
                raise
        credential = await self._async_current_credential(receipt)
        body = await async_loopback_get(
            adb_target,
            credential.signer,
            panel.address.port,
            str(URL(STATUS_PATH).with_query(home_proof_query(setup_foreground))),
        )
        try:
            if len(body) > MAX_STATUS_RESPONSE_BYTES:
                raise InvalidResponseError
            return parse_status_response(body.decode("utf-8"))
        except (InvalidResponseError, UnicodeDecodeError) as err:
            raise _LoopbackInvalidResponseError from err

    async def _async_reject_healthy(
        self, receipt: InstallJobReceipt, subcode: str
    ) -> FinalizationResult:
        """Make final verification drift durable before refusing the entry."""
        try:
            await self._manager.async_transition(
                receipt.job_id,
                receipt.revision,
                InstallPhase.RECOVERY_REQUIRED,
                result_code=InstallResultCode.VERIFICATION_REQUIRED,
                result_subcode=subcode,
            )
        except InstallJobError:
            return FinalizationResult(FinalizationOutcome.RECEIPT_ERROR)
        except Exception:
            _LOGGER.exception("Unexpected exception while rejecting install receipt")
            return FinalizationResult(FinalizationOutcome.RECEIPT_ERROR)
        return FinalizationResult(FinalizationOutcome.RECOVERY_REQUIRED)

    def _worker_done(self, job_id: str, task: asyncio.Task[None]) -> None:
        if self._tasks.get(job_id) is task:
            self._tasks.pop(job_id, None)
            self._dialog_steps.pop(job_id, None)
            self._dialog_changes.pop(job_id, None)
        if task.cancelled() or task.exception() is not None:
            self._nonrestartable_workers.add(job_id)
        # A worker that left its job unfinished is nobody's now: end it when
        # its time is up, without waiting for someone to add the panel again.
        self.async_look_soon()

    @callback
    def async_look_soon(self) -> None:
        """Look at the unfinished jobs without making the caller wait.

        Also for whoever stores an approval, however that goes: the receipt can
        be saved although its caller met an error or was cancelled, and then no
        worker starts for it.
        """
        if not self._hass.is_stopping:
            self._hass.async_create_task(
                self._async_end_stalled_quietly(),
                f"{DOMAIN} end stalled installs",
                eager_start=False,
            )

    def _unowned(self, job_id: str) -> bool:
        """Whether no worker or finalizer of this process holds the job."""
        return job_id not in self._tasks and job_id not in self._finalizers

    def can_cancel(self, receipt: InstallJobReceipt) -> bool:
        """Whether this unfinished job can be ended for its owner right now."""
        if receipt.is_terminal:
            return False
        if receipt.job_id in self._tasks:
            return receipt.phase in _CANCELLABLE_PHASES
        return receipt.job_id not in self._finalizers

    def _end_due(
        self, receipt: InstallJobReceipt, *, stopped_now: bool
    ) -> tuple[datetime, InstallEndReason]:
        """When an unfinished job nobody is advancing ends, and why."""
        changed = datetime.fromisoformat(receipt.updated_at)
        if receipt.phase is InstallPhase.HEALTHY_UNCLAIMED:
            return changed + _UNCLAIMED_AFTER, InstallEndReason.UNCLAIMED_EXPIRED
        if receipt.job_id in self._nonrestartable_workers:
            return (
                changed if stopped_now else changed + _STALLED_AFTER,
                InstallEndReason.WORKER_STOPPED,
            )
        return changed + _STALLED_AFTER, InstallEndReason.STALLED

    async def _async_end(
        self, receipt: InstallJobReceipt, reason: InstallEndReason
    ) -> InstallJobReceipt | None:
        """End one unowned job under the custody rule a restart applies.

        The job's private download is removed first, exactly as before a
        restart claims an interrupted job; if that cannot be done the receipt
        is left as it is, and the next look tries again. The caller has just
        seen that nobody holds the job; it is marked as ending before the
        first await, so no finalizer takes it while the download is removed.
        """
        self._ending.add(receipt.job_id)
        try:
            await self._async_cleanup_local(_execution_id(receipt))
            ended = await self._manager.async_end(
                receipt.job_id,
                receipt.revision,
                reason,
                cleanup_confirmed_revision=receipt.revision,
            )
        except (ArtifactCustodyError, InstallJobError) as err:
            _LOGGER.warning(
                "Panel Assistant could not end an unfinished install: panel=%s "
                "stage=%s reason=%s cause=%s job=%s",
                receipt.target.address,
                receipt.phase.value,
                reason.value,
                _result_subcode(err)
                if isinstance(err, ArtifactCustodyError)
                else type(err).__name__,
                receipt.job_id,
            )
            return None
        finally:
            self._ending.discard(receipt.job_id)
        _LOGGER.warning(
            "Panel Assistant ended an unfinished install: panel=%s stage=%s "
            "reason=%s result=%s job=%s",
            receipt.target.address,
            receipt.phase.value,
            reason.value,
            ended.result_code.value if ended.result_code else "unknown",
            receipt.job_id,
        )
        return ended

    async def async_end_stalled_jobs(
        self, *, stopped_serial: str | None = None
    ) -> tuple[InstallJobReceipt, ...]:
        """End each unfinished job nobody is advancing whose time is up.

        A job stays unfinished when its worker stopped, when Home Assistant
        restarted and nothing resumed it, or when a healthy install was never
        claimed. Left alone it would own its panel for ever and refuse every
        later attempt. Returns the receipts ended, and arranges the next look
        for the ones not due yet. ``stopped_serial`` is the panel of a person
        waiting: its job ends now if its worker cannot run again in this
        process. Another panel's is left to its own time, or its own owner.
        """
        if self._hass.is_stopping:
            return ()
        ended: list[InstallJobReceipt] = []
        next_look: datetime | None = None
        # Not while a start is still resuming jobs: the ones it has yet to reach
        # look as if nobody is advancing them, for as long as it was off.
        async with self._resume_lock, self._lock:
            now = dt_util.utcnow()
            for receipt in await self._manager.async_list():
                if receipt.is_terminal or receipt.job_id in self._tasks:
                    continue
                due, reason = self._end_due(
                    receipt,
                    stopped_now=receipt.target.adb_serial == stopped_serial,
                )
                if receipt.job_id in self._finalizers:
                    # A dialog is completing it right now. It is left to that
                    # dialog, and looked at again in case the dialog lets go.
                    due = max(due, now + _STALLED_AFTER)
                elif due <= now:
                    result = await self._async_end(receipt, reason)
                    if result is not None:
                        ended.append(result)
                        continue
                    due = now + _STALLED_AFTER
                next_look = due if next_look is None else min(next_look, due)
        self._async_look_again(next_look)
        return tuple(ended)

    async def _async_end_stalled_quietly(self, fired: datetime | None = None) -> None:
        """The look nobody is waiting on: a failure is logged and tried again."""
        if fired is not None:
            # The timer called, so no look is arranged any more.
            self._next_look = None
        try:
            await self.async_end_stalled_jobs()
        except InstallJobError as err:
            _LOGGER.warning(
                "Panel Assistant could not check for unfinished installs: cause=%s",
                type(err).__name__,
                exc_info=True,
            )
            again = dt_util.utcnow() + _STALLED_AFTER
            self._async_look_again(min(again, self._next_look or again))

    @callback
    def _async_look_again(self, when: datetime | None) -> None:
        """Arrange the next look at unfinished jobs, replacing any earlier one."""
        if self._end_timer is not None:
            self._end_timer()
            self._end_timer = None
        self._next_look = when
        if when is None or self._hass.is_stopping:
            return
        if self._stop_listener is None:
            self._stop_listener = self._hass.bus.async_listen_once(
                EVENT_HOMEASSISTANT_STOP, self._async_stop_looking
            )
        self._end_timer = async_call_later(
            self._hass,
            max((when - dt_util.utcnow()).total_seconds(), 0.0) + 1.0,
            self._async_end_stalled_quietly,
        )

    @callback
    def _async_stop_looking(self, _event: Event) -> None:
        self._stop_listener = None
        if self._end_timer is not None:
            self._end_timer()
            self._end_timer = None

    async def async_cancel_job(self, job_id: str) -> InstallJobReceipt | None:
        """End an unfinished install its owner no longer wants.

        Returns the ended receipt, or None when the job cannot stop right now:
        it is changing the panel, another dialog is completing it, or its
        worker has not noticed the request yet.
        """
        receipt = await self._manager.async_get(job_id)
        if receipt.is_terminal:
            return receipt
        task = self._tasks.get(job_id)
        if task is not None:
            try:
                await self._manager.async_request_cancel(job_id, receipt.revision)
            except InstallJobRevisionError, InstallJobTransitionError:
                # It is changing the panel, or the worker moved on between the
                # read and the request.
                return None
            await asyncio.wait({task}, timeout=_CANCEL_WAIT_SECONDS)
            receipt = await self._manager.async_get(job_id)
            return receipt if receipt.is_terminal else None
        async with self._lock:
            receipt = await self._manager.async_get(job_id)
            if receipt.is_terminal:
                return receipt
            if not self._unowned(job_id):
                return None
            return await self._async_end(receipt, InstallEndReason.OWNER_CANCELLED)

    async def _async_run(self, job_id: str) -> None:
        local_artifact: CustodiedArtifact | None = None
        staged: StagedApk | None = None
        stale_partial_removed = False
        home_loopback = _HomeLoopback()
        receipt: InstallJobReceipt | None = None
        try:
            receipt = await self._manager.async_get(job_id)
            try:
                receipt = await self._async_claim(receipt)
            except InstallJobRevisionError:
                receipt = await self._manager.async_get(job_id)
                receipt = await self._async_claim(receipt)
            while (
                not receipt.is_terminal
                and receipt.phase is not InstallPhase.HEALTHY_UNCLAIMED
            ):
                if receipt.cancel_requested:
                    receipt = await self._async_cancel_requested(
                        receipt, local_artifact, staged
                    )
                    continue

                execution = _frozen_execution(receipt, self._feed_url())
                phase = receipt.phase
                if phase is InstallPhase.APPROVED:
                    receipt = await self._async_transition(
                        receipt, InstallPhase.AUTHORIZING
                    )
                elif phase is InstallPhase.AUTHORIZING:
                    try:
                        await self._async_current_credential(receipt)
                    except AdbCredentialError as err:
                        receipt = await self._async_fail(
                            receipt,
                            InstallResultCode.AUTHORIZATION_FAILED,
                            _result_subcode(err),
                        )
                    else:
                        receipt = await self._async_transition(
                            receipt, InstallPhase.PREFLIGHT
                        )
                elif phase is InstallPhase.PREFLIGHT:
                    installed_bytes = None
                    try:
                        # This is the one read that may report a panel already
                        # holding the target. A retry has to converge on a
                        # panel that is already where its owner asked for, and
                        # refusing that as unclean is what used to strand them.
                        observed = await self._async_preflight(
                            receipt, execution, admit_installed_target=True
                        )
                        if observed.target_installed:
                            installed_bytes = await self._async_installed_bytes(
                                receipt, execution, observed
                            )
                            if installed_bytes is None:
                                # The app is there at other bytes. A clean
                                # install still never replaces it, which is
                                # exactly the refusal this path always made.
                                raise InstallAdbError(
                                    InstallAdbErrorCode.TARGET_NOT_CLEAN
                                )
                    except (AdbCredentialError, InstallNetworkError) as err:
                        receipt = await self._async_fail(
                            receipt,
                            InstallResultCode.TRANSPORT_FAILED,
                            _result_subcode(err),
                        )
                    except InstallAdbError as err:
                        receipt = await self._async_fail(
                            receipt, _preflight_result(err), _result_subcode(err)
                        )
                    else:
                        if installed_bytes is None:
                            receipt = await self._async_transition(
                                receipt,
                                InstallPhase.DOWNLOADING,
                                preflight_root_mode=observed.root_mode.value,
                            )
                        else:
                            # Nothing to download, copy or install: the panel
                            # already runs these exact bytes. Launch, health
                            # and setup still run, so the job converges on the
                            # same successful outcome as a fresh install.
                            receipt = await self._async_transition(
                                receipt,
                                InstallPhase.INSTALLED,
                                preflight_root_mode=observed.root_mode.value,
                                actual_apk_bytes=installed_bytes,
                            )
                elif phase is InstallPhase.DOWNLOADING:
                    try:
                        _require_build_admission(receipt.artifact)
                        local_artifact = await async_download_install_artifact(
                            self._hass,
                            async_get_clientsession(self._hass),
                            execution.release,
                            execution.execution_id,
                        )
                        _require_local_artifact(
                            local_artifact, execution.execution_id, receipt.artifact
                        )
                    except ArtifactCustodyError as err:
                        if err.code is ArtifactErrorCode.BUSY:
                            stale_partial_removed = (
                                await self._async_clear_stale_partial(
                                    execution.execution_id,
                                    already_removed=stale_partial_removed,
                                )
                            )
                        else:
                            receipt = await self._async_cleanup_local_then_fail(
                                receipt,
                                execution.execution_id,
                                _artifact_result(err),
                                _result_subcode(err),
                            )
                    else:
                        receipt = await self._async_transition(
                            receipt,
                            InstallPhase.ARTIFACT_READY,
                            actual_apk_bytes=local_artifact.size,
                        )
                elif phase is InstallPhase.ARTIFACT_READY:
                    try:
                        if local_artifact is None:
                            local_artifact = await self._async_ensure_local_artifact(
                                receipt, execution
                            )
                        else:
                            _require_local_artifact(
                                local_artifact,
                                execution.execution_id,
                                receipt.artifact,
                            )
                    except ArtifactCustodyError as err:
                        if err.code is ArtifactErrorCode.BUSY:
                            stale_partial_removed = (
                                await self._async_clear_stale_partial(
                                    execution.execution_id,
                                    already_removed=stale_partial_removed,
                                )
                            )
                        else:
                            receipt = await self._async_cleanup_local_then_fail(
                                receipt,
                                execution.execution_id,
                                _artifact_result(err),
                                _result_subcode(err),
                            )
                    else:
                        receipt = await self._async_transition(
                            receipt, InstallPhase.REVALIDATING
                        )
                elif phase is InstallPhase.REVALIDATING:
                    try:
                        _require_build_admission(receipt.artifact)
                        if local_artifact is None:
                            local_artifact = await self._async_ensure_local_artifact(
                                receipt, execution
                            )
                        observed = await self._async_preflight(receipt, execution)
                        if observed.root_mode.value != receipt.preflight_root_mode:
                            raise InstallAdbError(
                                InstallAdbErrorCode.ROOT_STATE_AMBIGUOUS
                            )
                    except ArtifactCustodyError as err:
                        if err.code is ArtifactErrorCode.BUSY:
                            stale_partial_removed = (
                                await self._async_clear_stale_partial(
                                    execution.execution_id,
                                    already_removed=stale_partial_removed,
                                )
                            )
                        else:
                            receipt = await self._async_cleanup_local_then_fail(
                                receipt,
                                execution.execution_id,
                                _artifact_result(err),
                                _result_subcode(err),
                            )
                    except (AdbCredentialError, InstallNetworkError) as err:
                        receipt = await self._async_cleanup_local_then_fail(
                            receipt,
                            execution.execution_id,
                            InstallResultCode.TRANSPORT_FAILED,
                            _result_subcode(err),
                        )
                    except InstallAdbError as err:
                        receipt = await self._async_cleanup_local_then_fail(
                            receipt,
                            execution.execution_id,
                            _preflight_result(err),
                            _result_subcode(err),
                        )
                    else:
                        receipt = await self._async_transition(
                            receipt, InstallPhase.STAGING
                        )
                elif phase is InstallPhase.STAGING:
                    if local_artifact is None:
                        receipt = await self._async_recovery(
                            receipt,
                            InstallResultCode.AMBIGUOUS_MUTATION,
                            "staging:local_artifact_missing",
                        )
                        continue
                    try:
                        credential, receipt = await self._async_mutation_authority(
                            receipt, execution
                        )
                        staged = await async_stage_apk(
                            execution.adb_target,
                            credential.signer,
                            execution.descriptor,
                            _REMOTE_STAGING_SLOT_ID,
                            Path(local_artifact.path),
                            expected_root_mode=_root_mode(receipt),
                        )
                        _require_staged(staged, receipt.artifact)
                    except _CancellationObserved as err:
                        receipt = err.receipt
                    except ArtifactCustodyError as err:
                        receipt = await self._async_cleanup_local_then_fail(
                            receipt,
                            execution.execution_id,
                            InstallResultCode.ARTIFACT_REJECTED,
                            _result_subcode(err),
                        )
                    except (AdbCredentialError, InstallNetworkError) as err:
                        receipt = await self._async_cleanup_local_then_fail(
                            receipt,
                            execution.execution_id,
                            InstallResultCode.TRANSPORT_FAILED,
                            _result_subcode(err),
                        )
                    except InstallAdbError as err:
                        if err.code in _AMBIGUOUS_ADB_ERRORS:
                            receipt = await self._async_recovery(
                                receipt,
                                InstallResultCode.AMBIGUOUS_MUTATION,
                                _result_subcode(err),
                            )
                        else:
                            receipt = await self._async_cleanup_local_then_fail(
                                receipt,
                                execution.execution_id,
                                _stage_result(err),
                                _result_subcode(err),
                            )
                    else:
                        receipt = await self._async_transition(
                            receipt, InstallPhase.INSTALLING
                        )
                elif phase is InstallPhase.INSTALLING:
                    if staged is None:
                        receipt = await self._async_recovery(
                            receipt,
                            InstallResultCode.AMBIGUOUS_MUTATION,
                            "installing:staged_artifact_missing",
                        )
                        continue
                    try:
                        credential, receipt = await self._async_mutation_authority(
                            receipt, execution
                        )

                        async def admit_install(
                            artifact: InstallArtifact = receipt.artifact,
                        ) -> None:
                            _require_build_admission(artifact)

                        outcome = await async_install_staged_apk(
                            execution.adb_target,
                            credential.signer,
                            execution.descriptor,
                            _REMOTE_STAGING_SLOT_ID,
                            expected_root_mode=_root_mode(receipt),
                            before_install=admit_install,
                        )
                        refusal = "install:refused"
                        if outcome is InstallOutcome.SHELL_NOT_ALLOWED:
                            outcome, refusal = await self._async_install_on_panel(
                                receipt, execution, credential
                            )
                    except ArtifactCustodyError:
                        # Admission refused before the package manager ran;
                        # the staged file has the same safe cleanup as refusal.
                        receipt = await self._async_install_refused(
                            receipt, execution, staged
                        )
                    except (AdbCredentialError, InstallNetworkError) as err:
                        receipt = await self._async_recovery(
                            receipt,
                            InstallResultCode.VERIFICATION_REQUIRED,
                            _result_subcode(err),
                        )
                    except InstallAdbError as err:
                        if err.code in _AMBIGUOUS_ADB_ERRORS:
                            receipt = await self._async_recovery(
                                receipt,
                                InstallResultCode.AMBIGUOUS_MUTATION,
                                _result_subcode(err),
                            )
                        else:
                            receipt = await self._async_recovery(
                                receipt,
                                InstallResultCode.VERIFICATION_REQUIRED,
                                _result_subcode(err),
                            )
                    else:
                        if outcome is InstallOutcome.REFUSED:
                            receipt = await self._async_install_refused(
                                receipt, execution, staged, refusal
                            )
                        elif outcome is InstallOutcome.INSTALLED:
                            receipt = await self._async_transition(
                                receipt, InstallPhase.INSTALLED, installed_by_job=True
                            )
                        else:
                            # Retain a fail-closed runtime fallback if the dependency
                            # ever violates this currently exhaustive enum contract.
                            receipt = await self._async_recovery(
                                receipt,
                                InstallResultCode.AMBIGUOUS_MUTATION,
                                "installing:unexpected_outcome",
                            )
                elif phase is InstallPhase.INSTALLED:
                    staged = _staged_from_receipt(receipt)
                    try:
                        await self._async_cleanup_local(execution.execution_id)
                    except ArtifactCustodyError as err:
                        receipt = await self._async_recovery(
                            receipt,
                            InstallResultCode.VERIFICATION_REQUIRED,
                            _result_subcode(err),
                        )
                    else:
                        receipt = await self._async_transition(
                            receipt, InstallPhase.LAUNCHING
                        )
                elif phase is InstallPhase.LAUNCHING:
                    if staged is None:
                        receipt = await self._async_recovery(
                            receipt,
                            InstallResultCode.AMBIGUOUS_MUTATION,
                            "launching:staged_artifact_missing",
                        )
                        continue
                    receipt = await self._async_cleanup_and_launch(
                        receipt, execution, staged
                    )
                elif phase is InstallPhase.HEALTH_CHECK:
                    # One client for the whole health phase: the same panel is
                    # asked whether it is up and then, if it is, told where Home
                    # Assistant is.
                    panel = HaPaneldClient(
                        async_get_clientsession(self._hass), execution.pinned.pinned
                    )
                    receipt, health, health_subcode = await self._async_health(
                        execution, panel, receipt, home_loopback
                    )
                    if health is None or not health_is_installed_app(
                        health, receipt.artifact
                    ):
                        receipt = await self._async_recovery(
                            receipt,
                            InstallResultCode.VERIFICATION_REQUIRED,
                            health_subcode or "health:identity_mismatch",
                        )
                    else:
                        # The panel Home Assistant just installed is up and
                        # answering, and its setup wizard has not been touched.
                        # This is the earliest honest moment to tell it where
                        # Home Assistant is, so its owner is never asked for an
                        # address the installer already knew. Best-effort: an
                        # install that worked must not be failed by a
                        # convenience that did not.

                        self._enter_dialog_step(receipt.job_id, "updating_webview")
                        webview = await async_provision_webview(
                            panel,
                            f"pa-install-{receipt.job_id}",
                            hass=self._hass,
                            discovery_id=health.discovery_id,
                            legacy_discovery_id=health.legacy_discovery_id,
                        )
                        setup_state = await async_offer_ha_url(self._hass, panel)
                        # A rootless panel gets its recommended display and
                        # text size at setup, and only then: a reinstall over
                        # a set-up panel, or unreadable setup state, keeps
                        # the size its owner chose. A completed refusal
                        # is optional; an interrupted
                        # command cannot become acceptance.
                        if setup_state not in {
                            "setup_complete",
                            "setup_state_unreadable",
                        }:
                            try:
                                await self._async_offer_display_sizing(
                                    receipt, execution, panel
                                )
                            except _CancellationObserved as err:
                                receipt = err.receipt
                                continue
                            except (
                                AdbCredentialError,
                                InstallAdbError,
                                InstallNetworkError,
                            ) as err:
                                # A lost shell may still be writing display state.
                                # A later vendor resume cannot settle a write whose
                                # completion is unknown, so retain recovery instead
                                # of launching the app ahead of that command.
                                receipt = await self._async_recovery(
                                    receipt,
                                    InstallResultCode.VERIFICATION_REQUIRED,
                                    _result_subcode(err),
                                )
                                continue
                        # Display changes can leave a vendor shutdown pending.
                        # Even equal sizing must settle a restart left by an
                        # earlier attempt before this health becomes final.
                        # A restart after the exchange below finds the display
                        # settled already, and an app this receipt's bytes
                        # cannot match.
                        if not (
                            webview is not None
                            and webview.renderer_engine is not None
                            and execution.descriptor.renderer == WEBVIEW
                        ):
                            receipt = await self._async_settle_display_and_launch(
                                receipt, execution, panel, home_loopback
                            )
                        if (
                            receipt.phase is not InstallPhase.HEALTH_CHECK
                            or receipt.cancel_requested
                        ):
                            continue
                        # Before the owner starts the setup wizard: a dashboard
                        # this WebView cannot draw would never let it finish.
                        receipt = await self._async_use_bundled_engine(
                            receipt, execution, panel, health, webview, home_loopback
                        )
                        if receipt.phase is not InstallPhase.HEALTH_CHECK:
                            continue
                        receipt = await self._async_transition(
                            receipt,
                            InstallPhase.HEALTHY_UNCLAIMED,
                            health_checked_at=_now_timestamp(),
                            home_claim_deferred=receipt.home_claim_deferred,
                            home_launcher=receipt.home_launcher,
                            display_settled=home_loopback.display_settled,
                        )
                else:
                    raise InstallJobTransitionError
        except _PauseJob as err:
            if err.nonrestartable:
                self._nonrestartable_workers.add(job_id)
            _LOGGER.warning(
                "Install worker paused panel=%s stage=%s job=%s",
                receipt.target.address if receipt else "unknown",
                receipt.phase.value if receipt else "load",
                job_id,
            )
            return
        except asyncio.CancelledError:
            self._nonrestartable_workers.add(job_id)
            raise
        except (
            InstallJobRevisionError,
            InstallJobStoreError,
            InstallJobTransitionError,
        ) as err:
            # Fresh durable authority was lost. Some transition failures can
            # occur immediately after an external mutation, so never replay
            # this worker in the same process or invent a definite outcome.
            self._nonrestartable_workers.add(job_id)
            _LOGGER.warning(
                "Install worker stopped panel=%s stage=%s subcode=job:%s job=%s",
                receipt.target.address if receipt else "unknown",
                receipt.phase.value if receipt else "load",
                type(err).__name__,
                job_id,
            )
        except Exception as err:
            self._nonrestartable_workers.add(job_id)
            _LOGGER.warning(
                "Install worker stopped panel=%s stage=%s subcode=job:unexpected "
                "error=%s: %r job=%s",
                receipt.target.address if receipt else "unknown",
                receipt.phase.value if receipt else "load",
                type(err).__name__,
                err,
                job_id,
            )
            raise

    async def _async_claim(
        self,
        receipt: InstallJobReceipt,
    ) -> InstallJobReceipt:
        """Claim once, cleaning exact local custody before terminalization."""
        try:
            return await self._manager.async_claim(receipt.job_id, receipt.revision)
        except InstallJobCleanupRequiredError:
            current = await self._manager.async_get(receipt.job_id)
            try:
                await self._async_cleanup_local(_execution_id(current))
            except ArtifactCustodyError:
                raise _PauseJob(nonrestartable=True) from None
            return await self._manager.async_claim(
                current.job_id,
                current.revision,
                cleanup_confirmed_revision=current.revision,
            )

    async def _async_preflight(
        self,
        receipt: InstallJobReceipt,
        execution: _FrozenExecution,
        *,
        admit_installed_target: bool = False,
    ) -> AdbPreflight:
        await _require_pin(self._hass, execution.pinned)
        credential = await self._async_current_credential(receipt)
        observed = await async_preflight_install(
            execution.adb_target,
            credential.signer,
            execution.descriptor,
            admit_installed_target=admit_installed_target,
        )
        _require_preflight(observed, execution.adb_target)
        return observed

    async def _async_installed_bytes(
        self,
        receipt: InstallJobReceipt,
        execution: _FrozenExecution,
        observed: AdbPreflight,
    ) -> int | None:
        """Size of the installed APK when it is this artifact, byte for byte."""
        credential = await self._async_current_credential(receipt)
        return await async_installed_artifact_size(
            execution.adb_target,
            credential.signer,
            execution.descriptor,
            expected_root_mode=observed.root_mode,
        )

    async def _async_offer_display_sizing(
        self,
        receipt: InstallJobReceipt,
        execution: _FrozenExecution,
        panel: HaPaneldClient,
    ) -> None:
        """Offer sizing; a completed refusal is optional, lost custody is not."""
        sizing = await async_read_recommended_sizing(panel)
        if sizing is None:
            return
        credential, receipt = await self._async_mutation_authority(receipt, execution)
        result = await async_apply_display_sizing(
            execution.adb_target, credential.signer, sizing
        )
        if not result.converged:
            _LOGGER.warning(
                "The panel did not take the recommended display and text size "
                "(panel=%s density=%s font_scale=%s)",
                receipt.target.address,
                result.density,
                result.font_scale,
            )

    async def _async_settle_display_and_launch(
        self,
        receipt: InstallJobReceipt,
        execution: _FrozenExecution,
        panel: HaPaneldClient,
        home_loopback: _HomeLoopback,
    ) -> InstallJobReceipt:
        """Only settled native display state may precede final app acceptance."""
        try:
            credential, receipt = await self._async_mutation_authority(
                receipt, execution
            )
            settlement = await async_settle_vendor_display(
                execution.adb_target,
                credential.signer,
                execution.descriptor,
                expected_root_mode=_root_mode(receipt),
            )
            if settlement == "skipped":
                return receipt
            if settlement != "settled":
                return await self._async_recovery(
                    receipt,
                    InstallResultCode.VERIFICATION_REQUIRED,
                    "display_settlement:unexpected_outcome",
                )
            home_loopback.display_settled = True
            credential, receipt = await self._async_mutation_authority(
                receipt, execution
            )
            if (
                await async_installed_artifact_size(
                    execution.adb_target,
                    credential.signer,
                    execution.descriptor,
                    expected_root_mode=_root_mode(receipt),
                )
                != receipt.artifact.apk_size
            ):
                return await self._async_recovery(
                    receipt,
                    InstallResultCode.VERIFICATION_REQUIRED,
                    "display_settlement:artifact_changed",
                )
            credential, receipt = await self._async_mutation_authority(
                receipt, execution
            )
            try:
                launch = await async_start_installed_app(
                    execution.adb_target,
                    credential.signer,
                    execution.descriptor,
                    expected_root_mode=_root_mode(receipt),
                    previous_home_job_id=_REMOTE_STAGING_SLOT_ID,
                )
            except InstallAdbError as err:
                # The settlement finished; only this launch is in doubt.
                if err.code is InstallAdbErrorCode.LAUNCH_AMBIGUOUS:
                    raise DisplaySettlementError("relaunch") from None
                raise
            if launch.outcome is not LaunchOutcome.STARTED:
                return await self._async_recovery(
                    receipt,
                    InstallResultCode.VERIFICATION_REQUIRED,
                    "display_settlement:launch_refused",
                )
            # This launch's HOME claim replaces the first one's. It is
            # persisted with the HEALTHY_UNCLAIMED transition that follows, and
            # the launcher with a recovery too.
            receipt = replace(
                receipt,
                home_claim_deferred=launch.home_chooser == "deferred",
                home_launcher=launch.home_launcher or receipt.home_launcher,
            )
        except _CancellationObserved as err:
            return err.receipt
        except (AdbCredentialError, InstallAdbError, InstallNetworkError) as err:
            return await self._async_recovery(
                receipt,
                InstallResultCode.VERIFICATION_REQUIRED,
                _result_subcode(err),
            )
        receipt, health, subcode = await self._async_health(
            execution, panel, receipt, home_loopback, answered=True
        )
        if health is None or not health_is_installed_app(health, receipt.artifact):
            return await self._async_recovery(
                receipt,
                InstallResultCode.VERIFICATION_REQUIRED,
                subcode or "health:identity_mismatch",
            )
        return receipt

    async def _async_use_bundled_engine(
        self,
        receipt: InstallJobReceipt,
        execution: _FrozenExecution,
        panel: HaPaneldClient,
        health: PanelHealth,
        webview: WebViewStatus | None,
        home_loopback: _HomeLoopback,
    ) -> InstallJobReceipt:
        """Move a panel whose WebView refused its update to its own engine's build.

        Best-effort like the WebView step, but the panel must answer as the
        installed app afterwards, whatever became of the exchange. The receipt
        keeps naming the build its owner approved: version, build number,
        package and signer are the same, and those are what the health check
        and the finalizer compare.
        """

        async def admit() -> None:
            await self._async_mutation_authority(receipt, execution)

        try:
            launch = await async_use_bundled_engine(
                self._hass,
                execution.pinned,
                health,
                webview,
                tag=receipt.artifact.release_tag,
                expected=execution.adb_target,
                before_install=admit,
            )
        except InstallJobError, asyncio.CancelledError:
            raise
        except Exception as err:
            _LOGGER.warning(
                "The panel's own browser engine could not be installed: "
                "panel=%s cause=%s job=%s",
                receipt.target.address,
                _result_subcode(err)
                if isinstance(
                    err, AdbCredentialError | InstallAdbError | InstallNetworkError
                )
                else type(err).__name__,
                receipt.job_id,
            )
        else:
            if launch is None:
                return receipt
            receipt = replace(
                receipt,
                home_claim_deferred=launch.home_chooser == "deferred",
                home_launcher=launch.home_launcher or receipt.home_launcher,
            )
        receipt, answered, subcode = await self._async_health(
            execution, panel, receipt, home_loopback, answered=True
        )
        if answered is None or not health_is_installed_app(answered, receipt.artifact):
            return await self._async_recovery(
                receipt,
                InstallResultCode.VERIFICATION_REQUIRED,
                subcode or "health:identity_mismatch",
            )
        return receipt

    async def _async_current_credential(
        self, receipt: InstallJobReceipt
    ) -> AdbCredential:
        credential = await async_get_durable_adb_credential(self._hass)
        if credential.generation_id != receipt.adb_credential_id:
            raise AdbCredentialError
        return credential

    async def _async_mutation_authority(
        self, receipt: InstallJobReceipt, execution: _FrozenExecution
    ) -> tuple[AdbCredential, InstallJobReceipt]:
        await _require_pin(self._hass, execution.pinned)
        try:
            current = await self._manager.async_verify_mutation_barrier(
                receipt.job_id, receipt.revision, receipt.phase
            )
        except InstallJobRevisionError:
            current = await self._manager.async_get(receipt.job_id)
            if (
                current.phase is receipt.phase
                and current.executor_generation == receipt.executor_generation
                and current.cancel_requested
            ):
                raise _CancellationObserved(current) from None
            raise
        credential = await self._async_current_credential(current)
        if current.phase in {InstallPhase.STAGING, InstallPhase.INSTALLING}:
            _require_build_admission(current.artifact)
        # A launch may have met a home screen that no write has stored yet.
        return credential, replace(
            current, home_launcher=receipt.home_launcher or current.home_launcher
        )

    async def _async_cleanup_authority(
        self, receipt: InstallJobReceipt, execution: _FrozenExecution
    ) -> tuple[AdbCredential, InstallJobReceipt]:
        await _require_pin(self._hass, execution.pinned)
        current = await self._manager.async_get(receipt.job_id)
        if (
            current.revision != receipt.revision
            or current.phase is not receipt.phase
            or current.executor_generation != receipt.executor_generation
        ):
            raise InstallJobRevisionError
        current = await self._manager.async_verify_cleanup_barrier(
            current.job_id, current.revision, current.phase
        )
        credential = await self._async_current_credential(current)
        return credential, current

    async def _async_ensure_local_artifact(
        self, receipt: InstallJobReceipt, execution: _FrozenExecution
    ) -> CustodiedArtifact:
        _require_build_admission(receipt.artifact)
        local = await async_download_install_artifact(
            self._hass,
            async_get_clientsession(self._hass),
            execution.release,
            execution.execution_id,
        )
        _require_local_artifact(local, execution.execution_id, receipt.artifact)
        return local

    async def _async_cleanup_local(self, execution_id: str) -> None:
        await async_cleanup_install_artifact(self._hass, execution_id)

    async def _async_clear_stale_partial(
        self, execution_id: str, *, already_removed: bool
    ) -> bool:
        """Remove one exact crash partial, with no same-process cleanup loop."""
        if already_removed:
            raise _PauseJob(nonrestartable=True)
        # The process singleton cannot race another download for this job, so
        # BUSY at a safe durable phase is residue from an earlier worker.
        try:
            await self._async_cleanup_local(execution_id)
        except ArtifactCustodyError:
            raise _PauseJob from None
        return True

    async def _async_cleanup_local_then_fail(
        self,
        receipt: InstallJobReceipt,
        execution_id: str,
        result: InstallResultCode,
        subcode: str,
    ) -> InstallJobReceipt:
        try:
            await self._async_cleanup_local(execution_id)
        except ArtifactCustodyError as err:
            if receipt.phase is InstallPhase.STAGING:
                return await self._async_recovery(
                    receipt,
                    InstallResultCode.VERIFICATION_REQUIRED,
                    _result_subcode(err),
                )
            raise _PauseJob from None
        return await self._async_fail(receipt, result, subcode)

    async def _async_install_on_panel(
        self,
        receipt: InstallJobReceipt,
        execution: _FrozenExecution,
        credential: AdbCredential,
    ) -> tuple[InstallOutcome, str]:
        """Have the owner install the staged APK from the panel's Files app.

        For firmware that refuses every install over ADB. Only the installed
        app's own bytes, equal to the signed release's, end the wait as
        installed. The copy is removed with the staged APK, whichever way the
        job goes on.
        """
        root_mode = _root_mode(receipt)
        if not await async_open_files_install(
            execution.adb_target,
            credential.signer,
            execution.descriptor,
            _REMOTE_STAGING_SLOT_ID,
            expected_root_mode=root_mode,
        ):
            return InstallOutcome.REFUSED, ADB_INSTALL_BLOCKED_SUBCODE
        self._enter_dialog_step(receipt.job_id, "install_on_panel")
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _PANEL_TAP_SECONDS
        try:
            while True:
                # Read before the look, so a tap in the last pause still counts.
                last = loop.time() >= deadline
                try:
                    if (
                        await async_installed_artifact_size(
                            execution.adb_target,
                            credential.signer,
                            execution.descriptor,
                            expected_root_mode=root_mode,
                        )
                        is not None
                    ):
                        return InstallOutcome.INSTALLED, ""
                except InstallAdbError as err:
                    # A dropped link mends itself while the owner walks over.
                    if err.code not in {
                        InstallAdbErrorCode.TARGET_UNREACHABLE,
                        InstallAdbErrorCode.TARGET_RESPONSE_INVALID,
                    }:
                        raise
                if last:
                    return InstallOutcome.REFUSED, PANEL_TAP_MISSING_SUBCODE
                await asyncio.sleep(_PANEL_TAP_POLL_SECONDS)
        finally:
            self._enter_dialog_step(receipt.job_id, "installing")

    async def _async_install_refused(
        self,
        receipt: InstallJobReceipt,
        execution: _FrozenExecution,
        staged: StagedApk,
        subcode: str = "install:refused",
    ) -> InstallJobReceipt:
        try:
            credential, receipt = await self._async_cleanup_authority(
                receipt, execution
            )
            await async_cleanup_staged_apk(
                execution.adb_target,
                credential.signer,
                staged,
                DefiniteCleanupReason.INSTALL_REFUSED,
                expected_root_mode=_root_mode(receipt),
            )
            await self._async_cleanup_local(execution.execution_id)
        except (
            AdbCredentialError,
            ArtifactCustodyError,
            InstallNetworkError,
        ) as err:
            return await self._async_recovery(
                receipt,
                InstallResultCode.VERIFICATION_REQUIRED,
                _result_subcode(err),
            )
        except InstallAdbError as err:
            return await self._async_recovery(
                receipt, _cleanup_result(err), _result_subcode(err)
            )
        return await self._async_fail(
            receipt, InstallResultCode.INSTALL_FAILED, subcode
        )

    async def _async_cleanup_and_launch(
        self,
        receipt: InstallJobReceipt,
        execution: _FrozenExecution,
        staged: StagedApk,
    ) -> InstallJobReceipt:
        try:
            credential, receipt = await self._async_cleanup_authority(
                receipt, execution
            )
            await async_cleanup_staged_apk(
                execution.adb_target,
                credential.signer,
                staged,
                DefiniteCleanupReason.INSTALL_SUCCEEDED,
                expected_root_mode=_root_mode(receipt),
            )
        except (
            AdbCredentialError,
            InstallNetworkError,
        ) as err:
            return await self._async_recovery(
                receipt,
                InstallResultCode.VERIFICATION_REQUIRED,
                _result_subcode(err),
            )
        except InstallAdbError as err:
            return await self._async_recovery(
                receipt, _cleanup_result(err), _result_subcode(err)
            )
        try:
            credential, receipt = await self._async_mutation_authority(
                receipt, execution
            )
            launch = await async_start_installed_app(
                execution.adb_target,
                credential.signer,
                execution.descriptor,
                expected_root_mode=_root_mode(receipt),
                previous_home_job_id=_REMOTE_STAGING_SLOT_ID,
            )
        except (AdbCredentialError, InstallNetworkError) as err:
            return await self._async_fail(
                receipt, InstallResultCode.LAUNCH_FAILED, _result_subcode(err)
            )
        except InstallAdbError as err:
            if err.code in _AMBIGUOUS_ADB_ERRORS:
                return await self._async_recovery(
                    receipt, InstallResultCode.AMBIGUOUS_MUTATION, _result_subcode(err)
                )
            if err.code in {
                InstallAdbErrorCode.TARGET_CHANGED,
                InstallAdbErrorCode.ROOT_MODE_CHANGED,
            }:
                return await self._async_recovery(
                    receipt,
                    InstallResultCode.VERIFICATION_REQUIRED,
                    _result_subcode(err),
                )
            return await self._async_fail(
                receipt, InstallResultCode.LAUNCH_FAILED, _result_subcode(err)
            )
        outcome = launch.outcome
        if outcome is LaunchOutcome.STARTED:
            # Only a claim the app deferred until its first setup may let the
            # setup screen stand in for owned HOME; every other outcome keeps
            # demanding owned HOME.
            return await self._async_transition(
                receipt,
                InstallPhase.HEALTH_CHECK,
                home_claim_deferred=launch.home_chooser == "deferred",
                home_launcher=launch.home_launcher,
            )
        if outcome is LaunchOutcome.REFUSED:
            return await self._async_fail(
                receipt, InstallResultCode.LAUNCH_FAILED, "launch:refused"
            )
        # Retain a fail-closed runtime fallback if the dependency ever violates
        # this currently exhaustive enum contract.
        return await self._async_recovery(  # type: ignore[unreachable]
            receipt,
            InstallResultCode.AMBIGUOUS_MUTATION,
            "launch:unexpected_outcome",
        )

    async def _async_health(
        self,
        execution: _FrozenExecution,
        client: HaPaneldClient,
        receipt: InstallJobReceipt,
        home_loopback: _HomeLoopback,
        *,
        answered: bool = False,
    ) -> tuple[InstallJobReceipt, PanelHealth | None, str | None]:
        """Wait for the installed app; the receipt keeps the home screen it met."""
        artifact = execution.descriptor
        setup_foreground = receipt.home_claim_deferred
        attempts = _HEALTH_ATTEMPTS
        failure_subcode = "health:unavailable"
        setup_hidden = 0
        hidden_health: PanelHealth | None = None
        deadline = monotonic() + _HEALTH_WAIT_SECONDS
        unanswered = False
        for attempt in range(attempts):
            hidden_health = None
            last = attempt + 1 >= attempts
            try:
                await _require_pin(self._hass, execution.pinned)
                health = await client.async_get_health()
                answered = True
            except InstallNetworkError as err:
                return receipt, None, _result_subcode(err)
            except (CannotConnectError, InvalidResponseError) as err:
                if isinstance(err, NoAnswerError):
                    failure_subcode = HEALTH_UNREACHABLE_SUBCODE
                else:
                    # A status, a dropped reply or a stalled body: something
                    # answered on the port, so the network did not block it.
                    answered = True
                    failure_subcode = (
                        "health:invalid_response"
                        if isinstance(err, InvalidResponseError)
                        else _HEALTH_ANSWER_FAILED
                    )
                if not unanswered and failure_subcode == HEALTH_UNREACHABLE_SUBCODE:
                    unanswered = True
                    _LOGGER.info(
                        "Panel Assistant install is waiting for the panel to "
                        "answer on port %s: panel=%s result=%s wait=%ds job=%s",
                        DEFAULT_PORT,
                        receipt.target.address,
                        failure_subcode,
                        int(_HEALTH_WAIT_SECONDS),
                        receipt.job_id,
                    )
                # Nothing is answering on 8888 yet: the installed app is still
                # starting, a reason to wait rather than to fail.
                if last or monotonic() >= deadline:
                    break
                await asyncio.sleep(_HEALTH_RETRY_SECONDS)
                continue
            if health_is_installed_app(health, artifact):
                try:
                    status = await self._async_home_status(
                        client,
                        receipt,
                        execution.adb_target,
                        setup_foreground,
                        loopback=home_loopback.available,
                    )
                except (
                    AdbCredentialError,
                    InstallAdbError,
                    _LoopbackInvalidResponseError,
                ):
                    home_loopback.available = False
                    failure_subcode = "home_ui:unavailable"
                except CannotConnectError, InvalidResponseError:
                    failure_subcode = "home_ui:unavailable"
                else:
                    if home_ui_allows(status, setup=True):
                        return receipt, health, None
                    failure_subcode = "home_ui:not_ready"
                    if _setup_screen_hidden(status, setup_foreground):
                        hidden_health = health
                        setup_hidden += 1
                        if setup_hidden == _SETUP_RELAUNCH_ATTEMPT:
                            receipt = await self._async_relaunch_setup(
                                receipt, execution
                            )
                if not last:
                    await asyncio.sleep(_HEALTH_RETRY_SECONDS)
                continue
            if last:
                return receipt, health, None
            # Something healthy answered, but not yet as the app just installed.
            await asyncio.sleep(_HEALTH_RETRY_SECONDS)
        if hidden_health is not None and not home_loopback.display_settled:
            # The installed app is running and healthy; only its setup screen
            # is behind the vendor launcher, so setup is left to the panel.
            return receipt, hidden_health, None
        if answered and failure_subcode == HEALTH_UNREACHABLE_SUBCODE:
            return receipt, None, _HEALTH_STOPPED_ANSWERING
        return receipt, None, failure_subcode

    async def _async_relaunch_setup(
        self, receipt: InstallJobReceipt, execution: _FrozenExecution
    ) -> InstallJobReceipt:
        """Start the installed app once more so its setup screen comes to front."""
        try:
            credential, _ = await self._async_mutation_authority(receipt, execution)
            launch = await async_start_installed_app(
                execution.adb_target,
                credential.signer,
                execution.descriptor,
                expected_root_mode=_root_mode(receipt),
            )
        except _CancellationObserved:
            # The phase loop observes the cancel; a relaunch is only a nudge.
            return receipt
        except (AdbCredentialError, InstallAdbError, InstallNetworkError) as err:
            _LOGGER.debug("Setup screen relaunch failed: %s", _result_subcode(err))
            return receipt
        return replace(
            receipt, home_launcher=launch.home_launcher or receipt.home_launcher
        )

    async def _async_cancel_requested(
        self,
        receipt: InstallJobReceipt,
        local_artifact: CustodiedArtifact | None,
        staged: StagedApk | None,
    ) -> InstallJobReceipt:
        execution = _frozen_execution(receipt, self._feed_url())
        if receipt.phase is InstallPhase.STAGING and staged is not None:
            try:
                credential, receipt = await self._async_cleanup_authority(
                    receipt, execution
                )
                await async_cleanup_staged_apk(
                    execution.adb_target,
                    credential.signer,
                    staged,
                    DefiniteCleanupReason.CANCELLED,
                    expected_root_mode=_root_mode(receipt),
                )
            except (
                AdbCredentialError,
                InstallNetworkError,
            ) as err:
                return await self._async_recovery(
                    receipt,
                    InstallResultCode.VERIFICATION_REQUIRED,
                    _result_subcode(err),
                )
            except InstallAdbError as err:
                return await self._async_recovery(
                    receipt, _cleanup_result(err), _result_subcode(err)
                )
        if (
            local_artifact is not None
            or receipt.actual_apk_bytes is not None
            or receipt.phase is InstallPhase.DOWNLOADING
        ):
            try:
                await self._async_cleanup_local(execution.execution_id)
            except ArtifactCustodyError as err:
                if receipt.phase in {
                    InstallPhase.STAGING,
                    InstallPhase.INSTALLING,
                    InstallPhase.INSTALLED,
                    InstallPhase.LAUNCHING,
                    InstallPhase.HEALTH_CHECK,
                    InstallPhase.HEALTHY_UNCLAIMED,
                }:
                    return await self._async_recovery(
                        receipt,
                        InstallResultCode.VERIFICATION_REQUIRED,
                        _result_subcode(err),
                    )
                raise _PauseJob from None
        result = (
            InstallResultCode.CANCELLED_AFTER_STAGING_CLEANUP
            if receipt.phase is InstallPhase.STAGING
            else InstallResultCode.CANCELLED_BY_USER
        )
        return await self._async_transition(
            receipt, InstallPhase.CANCELLED, result_code=result
        )

    async def _async_transition(
        self,
        receipt: InstallJobReceipt,
        phase: InstallPhase,
        *,
        actual_apk_bytes: int | None = None,
        health_checked_at: str | None = None,
        result_code: InstallResultCode | None = None,
        preflight_root_mode: str | None = None,
        home_claim_deferred: bool | None = None,
        home_launcher: str | None = None,
        display_settled: bool = False,
        installed_by_job: bool = False,
    ) -> InstallJobReceipt:
        try:
            root_mode = (
                {}
                if preflight_root_mode is None
                else {"preflight_root_mode": preflight_root_mode}
            )
            return await self._manager.async_transition(
                receipt.job_id,
                receipt.revision,
                phase,
                actual_apk_bytes=actual_apk_bytes,
                health_checked_at=health_checked_at,
                result_code=result_code,
                home_claim_deferred=home_claim_deferred,
                home_launcher=home_launcher,
                display_settled=display_settled,
                installed_by_job=installed_by_job,
                **root_mode,
            )
        except InstallJobRevisionError:
            current = await self._manager.async_get(receipt.job_id)
            if (
                current.phase is receipt.phase
                and current.executor_generation == receipt.executor_generation
                and current.cancel_requested
            ):
                return current
            raise

    async def _async_fail(
        self, receipt: InstallJobReceipt, result: InstallResultCode, subcode: str
    ) -> InstallJobReceipt:
        return await self._async_finish(receipt, InstallPhase.FAILED, result, subcode)

    async def _async_finish(
        self,
        receipt: InstallJobReceipt,
        phase: InstallPhase,
        result: InstallResultCode,
        subcode: str,
    ) -> InstallJobReceipt:
        """Store how the job ended, also when its owner's cancel gets in first.

        The cancel came after the fact and does not change it. It is stored
        only once, so a write refused after it was read is a real loss.
        """
        while True:
            current = await self._manager.async_get(receipt.job_id)
            if current.is_terminal:
                return current
            try:
                return await self._manager.async_transition(
                    current.job_id,
                    current.revision,
                    phase,
                    result_code=result,
                    result_subcode=subcode,
                    home_launcher=receipt.home_launcher,
                )
            except InstallJobRevisionError:
                if current.cancel_requested:
                    raise

    async def _async_recovery(
        self,
        receipt: InstallJobReceipt,
        result: InstallResultCode,
        subcode: str,
    ) -> InstallJobReceipt:
        current = await self._manager.async_get(receipt.job_id)
        if current.is_terminal:
            return current
        try:
            # These bytes are reproducible from the frozen signed digest and
            # are not evidence of the panel-side mutation outcome. Cleanup is
            # restricted to this receipt's derived private custody ID.
            await self._async_cleanup_local(_execution_id(current))
        except ArtifactCustodyError:
            # The mutation truth remains in its current durable phase.  A new
            # process will remove local custody before it claims an ambiguous
            # phase, so a cleanup failure can never enable same-process replay.
            raise _PauseJob(nonrestartable=True) from None
        return await self._async_finish(
            receipt, InstallPhase.RECOVERY_REQUIRED, result, subcode
        )


def _execution_id(receipt: InstallJobReceipt) -> str:
    digest = sha256()
    digest.update(_EXECUTION_ID_DOMAIN)
    digest.update(bytes.fromhex(receipt.job_id))
    digest.update(bytes.fromhex(receipt.plan_sha256))
    return digest.hexdigest()[:32]


def _descriptor(artifact: InstallArtifact) -> InstallDescriptor:
    return InstallDescriptor(
        schema=artifact.descriptor_schema,
        release_tag=artifact.release_tag,
        version_name=artifact.version_name,
        version_code=artifact.version_code,
        apk_name=artifact.apk_name,
        apk_size=artifact.apk_size,
        apk_sha256=artifact.apk_sha256,
        package_id=artifact.package_id,
        signer_certificate_sha256=artifact.signer_certificate_sha256,
        min_sdk=artifact.min_sdk,
        supported_abis=artifact.supported_abis,
        database_compatibility=artifact.database_compatibility,
        launch_component=artifact.launch_component,
    )


def _apk_url(receipt: InstallJobReceipt, feed_url: URL | None) -> str:
    """Rebuild the download URL from the receipt, never from stored input.

    A feed build is fetched from the configured build feed. If no feed is
    configured any more, the empty URL is refused by custody and the job fails
    rather than fetching from anywhere else.
    """
    artifact = receipt.artifact
    if is_feed_build_tag(artifact.release_tag):
        if feed_url is None:
            return ""
        return str(feed_url.join(URL(f"apks/{artifact.apk_name}")))
    return f"{_RELEASE_DOWNLOAD_ROOT}/{artifact.release_tag}/{artifact.apk_name}"


def _pinned_target(receipt: InstallJobReceipt) -> PinnedPanelTarget:
    """Reconstruct the already-validated LAN pin from a durable receipt."""
    return PinnedPanelTarget(
        original=normalize_address(receipt.target.address),
        pinned=normalize_address(receipt.target.pinned_address),
    )


def _adb_target(receipt: InstallJobReceipt) -> AdbInstallTarget:
    """Reconstruct the exact ADB identity a durable receipt was approved for."""
    return AdbInstallTarget(
        address=normalize_address(receipt.target.pinned_address),
        serial=receipt.target.adb_serial,
        model=receipt.target.model,
        primary_abi=receipt.target.primary_abi,
        android_sdk=receipt.target.android_sdk,
    )


def _frozen_execution(
    receipt: InstallJobReceipt, feed_url: URL | None = None
) -> _FrozenExecution:
    descriptor = _descriptor(receipt.artifact)
    execution_id = _execution_id(receipt)
    return _FrozenExecution(
        pinned=_pinned_target(receipt),
        adb_target=_adb_target(receipt),
        descriptor=descriptor,
        release=ReleaseArtifact(
            tag=receipt.artifact.release_tag,
            version=receipt.artifact.version_name,
            apk_name=receipt.artifact.apk_name,
            apk_url=_apk_url(receipt, feed_url),
            sha256=receipt.artifact.apk_sha256,
            descriptor=descriptor,
            protocol_min=receipt.artifact.protocol_min,
            protocol_max=receipt.artifact.protocol_max,
        ),
        execution_id=execution_id,
    )


def _require_build_admission(artifact: InstallArtifact) -> None:
    """Recheck the running PA policy before retrieving or mutating an APK."""
    if not build_allowed(
        artifact.version_name,
        artifact.protocol_min,
        artifact.protocol_max,
        allow_prerelease=prereleases_allowed() or artifact.prerelease_opt_in,
    ):
        raise ArtifactCustodyError(ArtifactErrorCode.CONTRACT_INVALID)


async def _require_pin(hass: HomeAssistant, pinned: PinnedPanelTarget) -> None:
    revalidated = await async_revalidate_install_target(hass, pinned)
    if revalidated != pinned:
        raise InstallNetworkError(InstallNetworkErrorCode.PINNED_TARGET_REMOVED)


def _require_preflight(observed: AdbPreflight, target: AdbInstallTarget) -> None:
    if (
        not isinstance(observed, AdbPreflight)
        or not same_physical_target(observed, target)
        or observed.root_mode
        not in {AdbRootMode.ROOT_ADBD, AdbRootMode.ROOTLESS, AdbRootMode.ROOT_SU}
    ):
        raise InstallAdbError(InstallAdbErrorCode.TARGET_CHANGED)


def _require_local_artifact(
    local: CustodiedArtifact, execution_id: str, artifact: InstallArtifact
) -> None:
    if (
        not isinstance(local, CustodiedArtifact)
        or local.job_id != execution_id
        or local.size != artifact.apk_size
        or local.sha256 != artifact.apk_sha256
        or not isinstance(local.path, str)
        or not local.path
    ):
        raise ArtifactCustodyError(ArtifactErrorCode.READY_INVALID)


def _require_staged(staged: StagedApk, artifact: InstallArtifact) -> None:
    expected = _staged(artifact)
    if staged != expected:
        raise InstallAdbError(InstallAdbErrorCode.STAGE_VERIFICATION_FAILED)


def _staged(artifact: InstallArtifact) -> StagedApk:
    return StagedApk(
        job_id=_REMOTE_STAGING_SLOT_ID,
        remote_path=f"{_REMOTE_STAGING_PREFIX}{_REMOTE_STAGING_SLOT_ID}.apk",
        apk_size=artifact.apk_size,
        apk_sha256=artifact.apk_sha256,
    )


def _staged_from_receipt(receipt: InstallJobReceipt) -> StagedApk:
    if receipt.phase is not InstallPhase.INSTALLED:
        raise InstallJobTransitionError
    return _staged(receipt.artifact)


def _root_mode(receipt: InstallJobReceipt) -> AdbRootMode:
    stored_root_mode = receipt.preflight_root_mode
    if stored_root_mode is None:
        raise InstallJobStoreError
    try:
        return AdbRootMode(stored_root_mode)
    except ValueError:
        raise InstallJobStoreError from None


def _preflight_result(error: InstallAdbError) -> InstallResultCode:
    if error.code in _PREFLIGHT_REJECTIONS:
        return InstallResultCode.PREFLIGHT_REJECTED
    return InstallResultCode.TRANSPORT_FAILED


def _stage_result(error: InstallAdbError) -> InstallResultCode:
    if error.code in {
        InstallAdbErrorCode.INVALID_REQUEST,
        InstallAdbErrorCode.LOCAL_ARTIFACT_INVALID,
        InstallAdbErrorCode.FILESYNC_UNSAFE,
        InstallAdbErrorCode.STAGING_PATH_OCCUPIED,
    }:
        return InstallResultCode.ARTIFACT_REJECTED
    return InstallResultCode.TRANSPORT_FAILED


def _cleanup_result(error: InstallAdbError) -> InstallResultCode:
    if error.code is InstallAdbErrorCode.CLEANUP_AMBIGUOUS:
        return InstallResultCode.AMBIGUOUS_MUTATION
    return InstallResultCode.VERIFICATION_REQUIRED


def _artifact_result(error: ArtifactCustodyError) -> InstallResultCode:
    if error.code in _ARTIFACT_REJECTIONS:
        return InstallResultCode.ARTIFACT_REJECTED
    return InstallResultCode.TRANSPORT_FAILED


def _result_subcode(
    error: AdbCredentialError
    | InstallNetworkError
    | InstallAdbError
    | ArtifactCustodyError,
) -> str:
    if isinstance(error, AdbCredentialError):
        return "credential:unavailable"
    if isinstance(error, InstallNetworkError):
        return f"network:{error.code.value}"
    if isinstance(error, DisplaySettlementError):
        return f"display_settlement:{error.step}"
    if isinstance(error, InstallAdbError):
        return f"adb:{error.code.value}"
    return f"artifact:{error.code.value}"


async def async_get_install_executor(hass: HomeAssistant) -> InstallExecutor:
    """Return the one installer task owner for this Home Assistant process."""
    lock = hass.data.get(_EXECUTOR_LOCK_DATA_KEY)
    if lock is None:
        lock = asyncio.Lock()
        hass.data[_EXECUTOR_LOCK_DATA_KEY] = lock
    if not isinstance(lock, asyncio.Lock):
        raise InstallJobStoreError
    async with lock:
        executor = hass.data.get(_EXECUTOR_DATA_KEY)
        if executor is None:
            manager = await async_get_install_job_manager(hass)
            receipts = await manager.async_list()
            await async_reconcile_install_artifacts(
                hass,
                frozenset(
                    _execution_id(receipt)
                    for receipt in receipts
                    if not receipt.is_terminal
                ),
            )
            executor = InstallExecutor(hass, manager)
            hass.data[_EXECUTOR_DATA_KEY] = executor
        if not isinstance(executor, InstallExecutor):
            raise InstallJobStoreError
        return executor


async def async_resume_loaded_install_jobs(hass: HomeAssistant) -> tuple[str, ...]:
    """Resume safe jobs when the domain starts, whether or not a panel is added.

    What could not be resumed and has stood too long is ended here, and the
    rest are looked at again when their time is up.
    """
    executor = await async_get_install_executor(hass)
    try:
        return await executor.async_resume_loaded_jobs()
    finally:
        await executor._async_end_stalled_quietly()
