"""Waiting for an updated panel to come back, and what the update shows meanwhile.

Once a panel accepts an update it installs, restarts and returns on the new build.
This waits for that return, proves the exact build and its dashboard, and keeps the
update entity's versions, progress bar and availability steady through the
restart it caused.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval

from .app_identity import PACKAGE_ID, reports_package
from .client import (
    LEGACY_HELPER_FAILURE,
    PORTAL_VERIFIER,
    VERIFIER_REFUSAL,
    PanelHealth,
    PanelInstallStatus,
    _version_key,
    legacy_staged_install_refusal_label,
)
from .client_errors import (
    CannotConnectError,
    HaPaneldError,
    InvalidResponseError,
    UpdateRejectedError,
)
from .coordinator import HaPaneldDataUpdateCoordinator
from .panel_names import panel_display_name
from .release import ReleaseArtifact
from .session_carrier import SessionFirst
from .status import PanelStatus, home_ui_allows, running_renderer
from .transport_sessions import async_get_sessions
from .update_coordinator import PanelUpdateCoordinator
from .update_errors import (
    UPDATE_LOGGER,
    PanelInstallFailureError,
    PanelInstallOutcomeUnknownError,
    _update_error,
    _UpdateRefusalError,
    refusal_error,
)

_LEGACY_HELPER_REASONS = {
    LEGACY_HELPER_FAILURE: "helper_failure",
    "install failed: daemon busy": "daemon_busy",
    "install failed: daemon stream staging failed": "staging_failed",
}

_ANDROID_DOWNLOAD_MAX_SECONDS = 10 * 60
_ANDROID_CONFIRMATION_MAX_SECONDS = 5 * 60
_ANDROID_PACKAGE_INSTALL_MAX_SECONDS = 3 * 60
_RESTART_HEALTH_GRACE_SECONDS = 60
# Android bounds the signed release download to ten minutes and package-manager
# installation to three minutes. Retain one more minute for service replacement
# and fresh health before declaring the panel unreachable.
_UPDATE_TIMEOUT_SECONDS = (
    _ANDROID_DOWNLOAD_MAX_SECONDS
    + _ANDROID_PACKAGE_INSTALL_MAX_SECONDS
    + _RESTART_HEALTH_GRACE_SECONDS
)
_UPDATE_RECHECK_SECONDS = 2
_TERMINAL_STATUS_GRACE_SECONDS = 60


class StagedInstallRefusedError(_UpdateRefusalError):
    """The accepted update ended without submitting or installing the APK."""


@dataclass
class _CompletionObservation:
    """Last successful reads, separate from whether the latest read succeeded."""

    health: PanelHealth | None = None
    health_available: bool = False
    home: PanelStatus | None = None
    home_probe: str = "not_requested"

    def log_timeout(
        self,
        entry_id: str,
        *,
        package: str | None = None,
        version: str | None = None,
        build: str | None = None,
        code: int | None = None,
    ) -> None:
        health = self.health
        home = self.home.home_ui if self.home is not None else None
        UPDATE_LOGGER.warning(
            "Update completion timed out: entry=%s requested_package=%s "
            "requested_version=%s requested_build=%s requested_code=%s "
            "health_available=%s observed_package=%s observed_version=%s "
            "observed_build=%s observed_code=%s home_probe=%s "
            "home_state=%s home_reason=%s home_evidence=%s",
            entry_id,
            package,
            version,
            build,
            code,
            self.health_available,
            health.package if health else None,
            health.version if health else None,
            health.build if health else None,
            health.version_code if health else None,
            self.home_probe,
            home.get("state") if home else None,
            home.get("reason") if home else None,
            home.get("evidence") if home else None,
        )


@dataclass
class _Attempt:
    """What one update shows from its start until the panel runs the target.

    The versions stay as they were when the update started, so a restart, a
    panel still answering from the old app, or a build number read late never
    shows an old or half-changed version; both change, with `in_progress`, in
    the single write that ends the attempt.
    """

    installed: str | None
    latest: str | None
    started: float = field(default_factory=lambda: _now())
    # After the panel accepts: installing, then away restarting, then back on
    # the target build until its dashboard shows. None until accepted. Names
    # the step on the dialog's line; the bar follows time alone.
    stage: str | None = None
    restart_projected: bool = False


_STAGES = ("installing", "away", "back")
# The bar follows elapsed time on one curve, so no step can make it jump.
# Fifty measured fleet updates (2026-09/10) took 75 s at the median, 112 s at
# the 90th percentile and 262 s at most; this pace puts those at about 60 %,
# 74 % and 92 %, and the bar never passes 95 % until the update ends.
_PROGRESS_PACE_SECONDS = 75
_PROGRESS_REDRAW = timedelta(seconds=2)


def _now() -> float:
    return time.monotonic()


def _confirmation_completion_deadline(
    operation: PanelInstallStatus | None, component: str
) -> float | None:
    """Bound the panel's five-minute prompt plus installation and fresh health."""
    if (
        operation is not None
        and operation.running
        and operation.component == component
        and operation.awaiting_confirmation
    ):
        return (
            asyncio.get_running_loop().time()
            + _ANDROID_CONFIRMATION_MAX_SECONDS
            + _ANDROID_PACKAGE_INSTALL_MAX_SECONDS
            + _RESTART_HEALTH_GRACE_SECONDS
        )
    return None


class UpdateProgress:
    """One panel's update attempt, from acceptance to its proven return."""

    def __init__(
        self,
        entry_id: str,
        coordinator: HaPaneldDataUpdateCoordinator,
        update_coordinator: PanelUpdateCoordinator,
        write_state: Callable[[], None],
    ) -> None:
        self._entry_id = entry_id
        self._coordinator = coordinator
        self._update_coordinator = update_coordinator
        self._write_state = write_state
        self.attempt: _Attempt | None = None
        self._stop_redraw: Callable[[], None] | None = None

    def _panel(self, hass: HomeAssistant) -> SessionFirst:
        """The panel's reads: its session first, its address as the fallback."""
        return SessionFirst(hass, self._entry_id, lambda: self._coordinator.client)

    def begin(
        self, hass: HomeAssistant, installed: str | None, latest: str | None
    ) -> None:
        """Fix what the update shows until the panel runs the target build."""
        if self.attempt is None:
            self.attempt = _Attempt(installed, latest)
            self._coordinator.expected_restart = True
            self._stop_redraw = async_track_time_interval(
                hass, self._redraw, _PROGRESS_REDRAW
            )

    def end(self) -> None:
        self.attempt = None
        self._coordinator.expected_restart = False
        if self._stop_redraw is not None:
            self._stop_redraw()
            self._stop_redraw = None

    @callback
    def _redraw(self, _now: datetime) -> None:
        self._write_state()

    def enter(self, stage: str, *, write: bool = True) -> None:
        """Advance the update stage; stages never go back within a delivery."""
        attempt = self.attempt
        if attempt is None or (
            attempt.stage is not None
            and _STAGES.index(stage) <= _STAGES.index(attempt.stage)
        ):
            return
        attempt.stage = stage
        if write:
            self._write_state()

    def hold_through_restart(self, hass: HomeAssistant) -> None:
        """Show an accepted update's absent app as restarting, once.

        Called before any state write a failed poll causes, so the entity
        never shows Unavailable for the restart it asked for.
        """
        attempt = self.attempt
        if (
            attempt is None
            or attempt.stage is None
            or attempt.restart_projected
            or self._coordinator.available
        ):
            return
        attempt.restart_projected = True
        # The write about to follow must retain availability for this restart.
        self.enter("away", write=False)
        sessions = async_get_sessions(hass)
        if sessions.restart_notice(self._entry_id) is None:
            sessions.set_restart_notice(
                self._entry_id,
                "app",
                "update",
                1000
                * (
                    _ANDROID_PACKAGE_INSTALL_MAX_SECONDS + _RESTART_HEALTH_GRACE_SECONDS
                ),
            )

    @property
    def restarting(self) -> bool:
        """The panel is away for the restart its accepted update causes.

        Held for the whole delivery, not only while the notice is retained:
        the returning panel's poll ends the notice before it is marked a
        success, and a write in between would otherwise read Unavailable.
        The delivery's own wait still bounds it.
        """
        return (
            self.attempt is not None
            and self.attempt.restart_projected
            and not self._coordinator.available
        )

    @property
    def percentage(self) -> int | None:
        """Report how far the current update has got, by time alone."""
        if self.attempt is None:
            return None
        waited = max(0.0, _now() - self.attempt.started)
        return int(95 * (1 - math.exp(-waited / _PROGRESS_PACE_SECONDS)))

    def _raise_finished_failure(
        self, hass: HomeAssistant, operation: PanelInstallStatus | None, component: str
    ) -> None:
        """Keep explicit failed results; an empty or successful slot proves nothing."""
        if operation is None or operation.running or operation.component != component:
            return
        if operation.install_reason == "unknown_reply" and operation.message.startswith(
            "install outcome unknown:"
        ):
            return  # This result can resolve through the build and HOME checks.
        terminal_refusal = component == "APK" and (
            legacy_staged_install_refusal_label(operation.message) is not None
            # The app says this once Android has dropped the unanswered install.
            # Apps without attempt IDs did not wait for Android to drop it.
            or (
                operation.attempt_id is not None
                and operation.message.startswith("update not confirmed")
            )
        )
        if (
            operation.install_reason is None
            and not terminal_refusal
            and not operation.message.startswith(
                (
                    "refused (",
                    "update not installed:",
                    "update not confirmed",
                    "install failed",
                    "install blocked",
                    "cancelled",
                    "error:",
                )
            )
        ):
            return
        if (
            component == "APK"
            and operation.install_reason is None
            and operation.message.startswith("refused (")
        ):
            raise UpdateRejectedError(operation.message)
        entry = hass.config_entries.async_get_entry(self._entry_id)
        panel = panel_display_name(hass, entry) if entry is not None else "This panel"
        if operation.install_reason is not None:
            raise PanelInstallFailureError(
                panel,
                operation.install_reason,
                operation.message or "See the update status on the panel for details.",
            )
        legacy_reason = _LEGACY_HELPER_REASONS.get(operation.message)
        if legacy_reason is not None and not operation.unrecognized_install_reason:
            raise PanelInstallFailureError(panel, legacy_reason, operation.message)
        if (
            terminal_refusal
            and VERIFIER_REFUSAL in operation.message
            and (snapshot := self._coordinator.data) is not None
            and snapshot.status is not None
            and snapshot.status.meta_portal
        ):
            raise PanelInstallFailureError(
                panel,
                PORTAL_VERIFIER,
                f"Android's package verifier refused the update ({VERIFIER_REFUSAL}).",
            )
        if terminal_refusal:
            raise StagedInstallRefusedError(panel, operation.message)
        # Other free-text failures may still leave the package install in flight.
        raise refusal_error(panel, UpdateRejectedError(operation.message))

    async def async_wait_for_installed_version(self, hass: HomeAssistant) -> bool:
        """Poll through restart; return false when recovered outcome is unknown."""
        coordinator = self._coordinator
        starting_health = (
            coordinator.data.health if coordinator.data is not None else None
        )
        deadline = asyncio.get_running_loop().time() + _UPDATE_TIMEOUT_SECONDS
        # Retain the first prompt observation; later polls cannot renew it.
        confirmation_deadline: float | None = None
        starting_version = (
            _version_key(starting_health.version)
            if starting_health is not None
            else None
        )
        terminal_status_deadline: float | None = None
        status = None
        verified = False
        observation = _CompletionObservation()
        while asyncio.get_running_loop().time() < deadline:
            await coordinator.async_request_refresh()
            self.hold_through_restart(hass)
            snapshot = coordinator.data
            # The last poll read this health, over the session or the address.
            observation.health_available = coordinator.last_update_success
            if observation.health_available and snapshot is not None:
                observation.health = snapshot.health
            verified = (
                snapshot is not None
                and starting_health is not None
                and (
                    (
                        starting_version is not None
                        and (current_version := _version_key(snapshot.health.version))
                        is not None
                        and current_version > starting_version
                    )
                    or (
                        snapshot.health.version == starting_health.version
                        and starting_health.version_code is not None
                        and snapshot.health.version_code is not None
                        and snapshot.health.version_code > starting_health.version_code
                    )
                )
            )
            if coordinator.last_update_success and verified:
                # The new build answers; the update ends once its dashboard
                # shows, as on the staged route.
                self.enter("back")
                try:
                    home = await self._panel(hass).async_get_status(home_proof=True)
                except HaPaneldError:
                    home = None
                    observation.home_probe = "unavailable"
                else:
                    observation.home = home
                    observation.home_probe = "observed"
                if home is not None and home_ui_allows(home):
                    await self._update_coordinator.async_request_refresh()
                    return True
                await asyncio.sleep(_UPDATE_RECHECK_SECONDS)
                continue
            try:
                await self._update_coordinator.async_request_refresh()
                status = self._update_coordinator.data.operation
            except CannotConnectError, InvalidResponseError:
                status = None
            if confirmation_deadline is None:
                confirmation_deadline = _confirmation_completion_deadline(
                    status, "ha-paneld"
                )
                if confirmation_deadline is not None:
                    deadline = max(deadline, confirmation_deadline)
            if (
                status is not None
                and not status.running
                and status.component == "ha-paneld"
            ):
                # Without a recovered target, a finished slot cannot prove
                # failure. Allow its health hand-off before ending as unknown.
                if terminal_status_deadline is None:
                    terminal_status_deadline = min(
                        deadline,
                        asyncio.get_running_loop().time()
                        + _TERMINAL_STATUS_GRACE_SECONDS,
                    )
                if asyncio.get_running_loop().time() >= terminal_status_deadline:
                    return False
            await asyncio.sleep(_UPDATE_RECHECK_SECONDS)
        observation.log_timeout(self._entry_id)
        if not verified and not (
            status is not None and status.component == "ha-paneld" and status.running
        ):
            return False
        raise _update_error("update_not_complete", "The panel update did not complete")

    async def async_wait_for_build(
        self,
        hass: HomeAssistant,
        artifact: ReleaseArtifact,
        before: tuple[str, str | None],
        *,
        watch_refusal: bool = False,
        attempt_id: str | None = None,
        absent: Callable[[], Awaitable[bool]] | None = None,
    ) -> tuple[int, tuple[str, str]] | None:
        """Wait for the panel to restart into exactly the committed build.

        Returns the proven build number with the version and build it was read
        for, or None when the build carries no number to prove. With
        ``watch_refusal``, a panel that finished the committed install by
        refusing it raises ``UpdateRejectedError`` with its reason at once.
        ``absent`` is called once when the panel has answered nothing for the
        restart grace; when it starts the app, the wait runs a full restart
        window from then.
        """
        panel = self._panel(hass)
        build = artifact.descriptor
        package_id = build.package_id if build else PACKAGE_ID
        loop = asyncio.get_running_loop()
        deadline = (
            loop.time()
            + _ANDROID_PACKAGE_INSTALL_MAX_SECONDS
            + _RESTART_HEALTH_GRACE_SECONDS
        )
        # Retain the first prompt observation; later polls cannot renew it.
        confirmation_deadline: float | None = None
        observation = _CompletionObservation()
        absent_since: float | None = None
        unknown_result: str | None = None
        while loop.time() < deadline:
            # A reload of the entry gives the panel a new coordinator; the old
            # one never polls again, so it would never see the new build.
            entry = hass.config_entries.async_get_entry(self._entry_id)
            coordinator = getattr(
                getattr(entry, "runtime_data", None), "coordinator", self._coordinator
            )
            await coordinator.async_request_refresh()
            self.hold_through_restart(hass)
            # A prompt still open keeps the old app answering, so only an app
            # gone from both its address and its session counts as absent.
            if coordinator.available:
                absent_since = None
            elif absent_since is None:
                absent_since = loop.time()
            elif (
                absent is not None
                and loop.time() - absent_since >= _RESTART_HEALTH_GRACE_SECONDS
            ):
                started = await absent()
                absent = None
                if started:
                    deadline = max(
                        deadline,
                        loop.time()
                        + _ANDROID_PACKAGE_INSTALL_MAX_SECONDS
                        + _RESTART_HEALTH_GRACE_SECONDS,
                    )
                    # A new process cannot report the old process's refusal.
                    if attempt_id is None:
                        watch_refusal = False
            health = coordinator.data.health if coordinator.data else None
            # The last poll read this health, over the session or the address.
            observation.health_available = coordinator.last_update_success
            if observation.health_available and health is not None:
                observation.health = health
                # The panel can also restart into another build on its own.
                if attempt_id is None and (health.build, health.package) != before:
                    watch_refusal = False
            if (
                coordinator.last_update_success
                and health is not None
                and (health.build, health.package) != before
                and health.version == artifact.version
                and reports_package(health.package, package_id)
            ):
                code = health.version_code
                if (
                    build is not None
                    and code is not None
                    and code != build.version_code
                ):
                    code = None
                if build is None or code is not None:
                    self.enter("back")
                    try:
                        status = await panel.async_get_status(home_proof=True)
                    except HaPaneldError:
                        status = None
                        observation.home_probe = "unavailable"
                    else:
                        observation.home = status
                        observation.home_probe = "observed"
                    # Both APKs share the same version code. Confirm the running
                    # engine as well before declaring the replacement complete.
                    if (
                        status is not None
                        and home_ui_allows(status)
                        and running_renderer(status) == artifact.renderer
                    ):
                        if code is not None:
                            return code, (health.version, health.build)
                        return None
            if watch_refusal:
                try:
                    install = await panel.async_get_panel_install_status()
                except HaPaneldError:
                    install = None
                # The panel's latest operation can be replaced by another actor.
                if install is not None and install.attempt_id != attempt_id:
                    install = None
                if (
                    install is not None
                    and not install.running
                    and install.component == "APK"
                ):
                    # Only the first finished legacy result can answer this
                    # delivery. A replacement cannot settle the earlier one.
                    if attempt_id is None and unknown_result is not None:
                        if install.message != unknown_result:
                            watch_refusal = False
                    else:
                        self._raise_finished_failure(hass, install, "APK")
                        if (
                            attempt_id is None
                            or install.install_reason == "unknown_reply"
                        ):
                            unknown_result = install.message
                if confirmation_deadline is None:
                    confirmation_deadline = _confirmation_completion_deadline(
                        install, "APK"
                    )
                    if confirmation_deadline is not None:
                        deadline = max(deadline, confirmation_deadline)
            await asyncio.sleep(_UPDATE_RECHECK_SECONDS)
        observation.log_timeout(
            self._entry_id,
            package=package_id,
            version=artifact.version,
            build=artifact.tag,
            code=build.version_code if build else None,
        )
        # A blank result or OK gives no failure reason to show the owner.
        if unknown_result and unknown_result != "OK":
            entry = hass.config_entries.async_get_entry(self._entry_id)
            panel_name = panel_display_name(hass, entry) if entry else "This panel"
            raise PanelInstallOutcomeUnknownError(panel_name, unknown_result)
        raise _update_error("update_not_complete", "The panel update did not complete")
