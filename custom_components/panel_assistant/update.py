"""Panel-owned ha-paneld software update entity."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from homeassistant.components.update import (
    UpdateDeviceClass,
    UpdateEntity,
    UpdateEntityFeature,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from .adb_credentials import AdbCredential
from .adb_protocol import AdbInstallTarget
from .build_feed import (
    BuildFeed,
    FeedBuild,
    build_label,
    feed_release_artifact,
    parse_build_request,
)
from .client import PORTAL_VERIFIER, _version_key
from .client_errors import UpdateRejectedError
from .const import (
    CONF_DEVICE_SETUP_OWED,
    DOMAIN,
    update_unique_id,
)
from .coordinator import HaPaneldDataUpdateCoordinator, PanelCoordinatorEntity
from .device_setup import (
    OWED_UPDATE,
    async_confirm_awaited_update,
    async_mark_owed,
    async_raise_issue,
    async_replace_awaited,
    async_start,
    async_withdraw_owed,
)
from .device_setup import (
    running_task as running_setup_task,
)
from .failure_store import async_setup_update_pending
from .feed_coordinator import (
    BuildFeedCoordinator,
    StableReleaseCoordinator,
    async_get_stable_release_coordinator,
)
from .install_retry import RetrySafetyHold
from .issue_ids import adb_authorization_issue_id, panel_failure_issue_id
from .native import NativeEntity, async_setup_native_platform
from .panel_names import panel_display_name
from .panel_operations import (
    claim_panel_operation,
    release_panel_operation,
    signal_panel_operation,
)
from .release import ReleaseArtifact, artifact_record, is_feed_build_tag
from .release_summaries import async_release_notes as async_app_release_notes
from .release_summaries import discussion_link
from .renderer_order import RendererChoice
from .repairs_failure import (
    async_clear_update_failure_if_installed,
    async_failure_events,
    async_record_update_bundle,
    async_record_update_failure,
    async_refresh_update_failure_name,
)
from .repairs_update_route import (
    async_reconcile_update_route_issue,
    no_update_route_issue_id,
    update_route_issue_revision,
)
from .repairs_upgrade import runs_old_app
from .repairs_webview import async_update_webview, webview_offer_ready
from .rest_api_fallback import paired_session_required
from .runtime import (
    HaPaneldConfigEntry,
    PanelSnapshot,
    async_get_feed_coordinator,
    async_get_panel_updates,
)
from .saved_updates import saved_panel_install_reason, saved_typed_update
from .status import PanelCachedUpdate
from .transport_sessions import async_get_sessions, session_manages
from .update_coordinator import PanelUpdateCoordinator
from .update_errors import (
    PanelNoSpaceError,
    _update_error,
    panel_session_error,
    refusal_error,
    route_unavailable_reason,
)
from .update_offer import UpdateOffer, api_capability, stable_retry_artifact, unpinned
from .update_panel_install import (
    async_compile_updated_app,
    async_repair_update_permissions,
)
from .update_policy import feed_build_newer
from .update_progress import UpdateProgress
from .update_route import (
    ROUTE_ADB,
    ROUTE_ATTRIBUTE,
    ROUTE_UNAVAILABLE_ATTRIBUTE,
    async_adb_route,
    async_admit_adb_target,
    async_install_route,
    async_observe_update_route,
    entry_discovery_id,
    session_route,
)
from .update_staging import BuildDelivery

_AWAITING_CONFIRMATION_SUMMARY = "Tap Install on the panel to finish the update."
AWAITING_CONFIRMATION_ATTRIBUTE = "awaiting_confirmation"

_LOGGER = logging.getLogger(__name__)
# Marks an offer that installs only the WebView on a panel whose app is current.
WEBVIEW_ONLY_SUFFIX = " + WebView"
_ROUTE_REFRESH_INTERVAL = timedelta(minutes=10)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HaPaneldConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the one panel-owned firmware update entity."""
    async_add_entities(
        [
            HaPaneldUpdateEntity(
                entry.entry_id,
                entry.runtime_data.coordinator,
                entry.runtime_data.update_coordinator,
                async_get_feed_coordinator(hass),
                title=entry.title,
                release=async_get_stable_release_coordinator(hass),
            )
        ]
    )
    # The ha-paneld update keeps its one entity above; native entities add only
    # other components' updates, read-only until commands travel natively.
    async_setup_native_platform(
        hass, entry, Platform.UPDATE, async_add_entities, NativeUpdate
    )


class HaPaneldUpdateEntity(PanelCoordinatorEntity, UpdateEntity):
    """Project a policy-admitted update through the panel's own transaction."""

    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_has_entity_name = True
    _attr_supported_features = (
        UpdateEntityFeature.INSTALL
        | UpdateEntityFeature.PROGRESS
        | UpdateEntityFeature.RELEASE_NOTES
    )
    _attr_translation_key = "paneld_update"
    _attr_title = "Panel Assistant"

    def __init__(
        self,
        entry_id: str,
        coordinator: HaPaneldDataUpdateCoordinator,
        update_coordinator: PanelUpdateCoordinator,
        feed: BuildFeedCoordinator | None = None,
        title: str | None = None,
        release: StableReleaseCoordinator | None = None,
    ) -> None:
        """Bind update state to the existing config-entry and health authority."""
        super().__init__(coordinator)
        self._entry_id = entry_id
        self._title = title
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry_id)})
        self._update_coordinator = update_coordinator
        self._offer = UpdateOffer(
            entry_id,
            coordinator,
            feed,
            release,
            lambda: self._installed_code,
        )
        self._installed_code: int | None = None
        if feed is not None:
            self._attr_supported_features |= UpdateEntityFeature.SPECIFIC_VERSION
        self._attr_unique_id = update_unique_id(entry_id)
        self._progress = UpdateProgress(
            entry_id,
            coordinator,
            update_coordinator,
            lambda: self.async_write_ha_state(),
        )
        self._delivery = BuildDelivery(
            entry_id,
            coordinator,
            self._offer,
            self._progress,
            installed_code=lambda: self._installed_code,
            record_code=self._remember_code,
            record_route=self._record_route,
            panel_name=self._panel_name,
        )
        self._observer_task: asyncio.Task[None] | None = None
        # Set when this install delivered the app: the device setup pass it
        # owes runs once the install has ended, after this grant repair.
        self._setup_owed: asyncio.Task[None] | bool = False
        self._compile_artifact: ReleaseArtifact | None = None
        self._compile_task: asyncio.Task[bool] | None = None
        self._recovery_started = False
        self._attr_extra_state_attributes = {}
        self._delivered_route: str = ""
        self._waits_for_space = False
        self._adb_ready_key: tuple[object, ...] | None = None
        self._route_checked_key: tuple[object, ...] | None = None
        self._route_refresh_stopped = False
        self._route_task: asyncio.Task[None] | None = None
        self._route_attempt_key: tuple[object, ...] | None = None
        self._route_next_check_at: datetime | None = None
        self._route_timer: Callable[[], None] | None = None

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Keep coordinator listeners and pending operations through a rename."""
        # Core before 2026.11 has no hook and still removes/re-adds on rename.
        if changed := getattr(super(), "async_entity_id_changed", None):
            changed(old_entity_id)

        if (updates := async_get_panel_updates(self.hass)) is not None:
            updates.renamed(self._entry_id, self)

    async def async_added_to_hass(self) -> None:
        """Refresh presentation when the panel's local operation state changes."""
        await super().async_added_to_hass()
        async_refresh_update_failure_name(self.hass, self._entry_id)
        self.async_on_remove(
            self._update_coordinator.async_add_listener(
                self._handle_update_coordinator_update
            )
        )
        self.async_on_remove(self._cancel_observer)
        self.async_on_remove(self._cancel_post_update_compile)
        if self._offer.feed is not None:
            self.async_on_remove(
                self._offer.feed.async_add_listener(self._handle_offer_refresh)
            )
            self._refresh_installed_code()
        if self._offer.release is not None:
            self.async_on_remove(
                self._offer.release.async_add_listener(self._handle_offer_refresh)
            )
        self._resume_running_operation()
        self._route_refresh_stopped = False
        if entry := self.hass.config_entries.async_get_entry(self._entry_id):

            @callback
            def entry_state_changed() -> None:
                # Unload can await other cleanup before removing this entity.
                if entry.state is ConfigEntryState.UNLOAD_IN_PROGRESS:
                    self._cancel_route_refresh()

            self.async_on_remove(entry.async_on_state_change(entry_state_changed))
            entry_state_changed()
        self.async_on_remove(self._cancel_route_refresh)
        self._schedule_route_refresh()

        if (updates := async_get_panel_updates(self.hass)) is not None:
            updates.add(self._entry_id, self)
            self.async_on_remove(partial(updates.remove, self._entry_id, self))

    @callback
    def set_auto_update(self, enabled: bool, *, write: bool = True) -> None:
        """Show whether Panel Assistant installs this panel's updates itself."""
        if self._attr_auto_update == enabled:
            return
        self._attr_auto_update = enabled
        if write:
            self.async_write_ha_state()

    def panel_name(self) -> str:
        """The panel's name as Home Assistant shows it."""
        return self._panel_name()

    def auto_install_offer(self) -> tuple[str, ReleaseArtifact] | None:
        """The app build this Panel Assistant release declares, when offered.

        Its label and the exact artifact, which the automatic install pins:
        Install then puts that build on the panel even when a newer release of
        the app alone is also offered. A WebView-only offer, a feed test build
        and any other release stay for the owner. A skipped version counts.
        """
        if not self.available or self.in_progress or not self._has_install_route():
            # Without a route Core refuses the install; the check that finds
            # one writes the offer's state, which wakes automatic updates.
            return None
        artifact = self._offer.paired_release()
        if artifact is None:
            return None
        # Not a failure: it is offered again once the panel reports room. A
        # report that is merely missing, as after a restart, ends no wait.
        fits = self._offer.fits(artifact)
        if fits is not None:
            self._waits_for_space = not fits
        if self._waits_for_space:
            return None
        return self._offer.label(artifact), artifact

    async def async_read_panel(self) -> bool:
        """Read the panel now, and say whether it answered."""
        await self.coordinator.async_refresh()
        return self.coordinator.last_update_success

    def _handle_coordinator_update(self) -> None:
        """Re-read the build number whenever the app on the panel changes."""
        self._progress.hold_through_restart(self.hass)
        self._refresh_installed_code()
        self._schedule_route_refresh()
        super()._handle_coordinator_update()
        if (
            self._waits_for_space
            and self.auto_install_offer() is not None
            and (updates := async_get_panel_updates(self.hass)) is not None
        ):
            # Free space alone changes nothing in this entity's state.
            updates.poke()

    def _handle_offer_refresh(self) -> None:
        self._route_checked_key = None
        self._schedule_route_refresh()
        self.async_write_ha_state()
        # A refresh can add the declared build behind an unchanged newer offer,
        # which leaves the state as it was: wake automatic updates directly.

        if (updates := async_get_panel_updates(self.hass)) is not None:
            updates.poke()

    def _panel_name(self) -> str:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        return (
            panel_display_name(self.hass, entry)
            if entry is not None
            else self._title or "This panel"
        )

    def _route_key(self) -> tuple[object, ...] | None:
        snapshot: PanelSnapshot | None = self.coordinator.data
        if snapshot is None:
            return None
        # The background check proves the route for the offer itself. An
        # install pinned to the declared build admits that build afresh.
        artifact = unpinned(self._offer.adb_artifact)
        return (
            snapshot.health.panel_id,
            snapshot.health.package,
            snapshot.health.build,
            snapshot.health.discovery_id,
            entry_discovery_id(self.hass, self._entry_id),
            getattr(self.coordinator.client, "address", None),
            api_capability(self.coordinator.data),
            artifact,
        )

    def _session_route(self) -> bool:
        return session_route(self.hass, self._entry_id, self.coordinator)

    def _has_install_route(self) -> bool:
        managing = session_manages(async_get_sessions(self.hass).get(self._entry_id))
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if paired_session_required(entry) and not managing:
            return False
        if (
            managing
            and self._offer.adb_artifact() is not None
            and api_capability(self.coordinator.data) is not None
        ):
            # Offer the update without probing an otherwise idle address.
            # The requested job still proves and admits its actual route,
            # which waits for a status read to say how the panel installs.
            return True
        if not self.coordinator.reachable:
            return self._session_route()
        if api_capability(self.coordinator.data) == "api":
            return True
        return (
            self._adb_ready_key is not None
            and self._adb_ready_key == self._route_key()
            and self._offer.adb_artifact() is not None
        )

    def _withdraw_route_reason(self) -> None:
        if ROUTE_UNAVAILABLE_ATTRIBUTE in self._attr_extra_state_attributes:
            attributes = dict(self._attr_extra_state_attributes)
            del attributes[ROUTE_UNAVAILABLE_ATTRIBUTE]
            self._attr_extra_state_attributes = attributes

    def _schedule_route_refresh(self) -> None:
        if stable_retry_artifact.get() is not None:
            # A pinned install can trigger this; its check and timer still
            # prove the offer itself, as _route_key says.
            unpinned(self._schedule_route_refresh)
            return
        if self._route_refresh_stopped:
            return
        if api_capability(self.coordinator.data) is None:
            # Until a status read says how the panel installs, its route is
            # unknown rather than lost. That holds whatever carries the panel
            # and however a check ends, so no reason is shown, and a Repair
            # already raised waits for the read that settles it.
            self._withdraw_route_reason()
        elif api_capability(self.coordinator.data) == "api" and self._route_observed():
            # A panel that installs for itself needs no ADB approval, whether or
            # not the offered build could be downloaded. A failed update that
            # asks for one keeps its own Repair.
            ir.async_delete_issue(
                self.hass, DOMAIN, adb_authorization_issue_id(self._entry_id)
            )
        artifact = self._offer.host_release()
        build = self._offer.selected_feed_build(artifact)
        needs_verification = (
            build is not None
            and self._offer.feed is not None
            and self._offer.feed.verified_apk(build) is None
        )
        if api_capability(self.coordinator.data) == "api" and not needs_verification:
            self._adb_ready_key = None
            self._route_checked_key = None
            self._route_attempt_key = None
            self._cancel_route_timer()
            # A panel that can install for itself needs no route resolved, so this
            # returns before the refresh runs. Withdraw the issue here too, or a
            # panel that regains the privileged route keeps a repair saying it
            # cannot be updated.
            if self._route_observed():
                self._async_reconcile_route_issue(has_route=True)
            if self._has_install_route():
                self._withdraw_route_reason()
            return
        if self._route_task is not None and not self._route_task.done():
            return
        # A lost ADB authorization does not change the identity/build key.
        # Recheck on a timer, and immediately on reconnect or changed inputs.
        attempt_key = (self._route_key(), self.coordinator.reachable)
        now = dt_util.utcnow()
        if (
            attempt_key == self._route_attempt_key
            and self._route_next_check_at is not None
            and now < self._route_next_check_at
        ):
            return
        self._route_attempt_key = attempt_key
        self._route_next_check_at = now + _ROUTE_REFRESH_INTERVAL
        self._cancel_route_timer()
        self._route_timer = async_call_later(
            self.hass,
            _ROUTE_REFRESH_INTERVAL.total_seconds(),
            self._route_interval_elapsed,
        )
        self._route_task = self.hass.async_create_background_task(
            self._async_refresh_route(),
            f"check ha-paneld update route {self._entry_id}",
        )
        self._route_task.add_done_callback(self._route_refresh_finished)

    def _route_observed(self) -> bool:
        """Whether the last answer came from the panel rather than from its absence."""
        return self.coordinator.data is not None and (
            self.coordinator.reachable or self._session_route()
        )

    def _async_reconcile_route_issue(self, *, has_route: bool) -> None:
        """Keep the repair in step with the route from every path that decides one."""
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None or entry.disabled_by is not None:
            return
        snapshot: PanelSnapshot | None = self.coordinator.data
        if snapshot is not None and runs_old_app(snapshot.health):
            # The old-app refusal already says what to do; a no-route Repair
            # beside it would disagree.
            ir.async_delete_issue(
                self.hass, DOMAIN, no_update_route_issue_id(self._entry_id)
            )
            return
        async_reconcile_update_route_issue(
            self.hass,
            entry,
            has_route=has_route,
            status=snapshot.status if snapshot else None,
        )

    def _route_refresh_finished(self, task: asyncio.Task[None]) -> None:
        if self._route_task is task:
            self._route_task = None
            if task.cancelled() or task.exception() is not None:
                # The key stays unchecked, so checking again at once would fail
                # the same way without end; the next interval checks again.
                return
            if (
                self._route_checked_key != self._route_key()
                or self._route_attempt_key
                != (self._route_key(), self.coordinator.reachable)
                or self._route_timer is None
            ):
                self._schedule_route_refresh()

    @callback
    def _route_interval_elapsed(self, _now: datetime) -> None:
        self._route_timer = None
        self._schedule_route_refresh()

    def _cancel_route_timer(self) -> None:
        if self._route_timer is not None:
            self._route_timer()
            self._route_timer = None

    def _cancel_route_refresh(self) -> None:
        self._route_refresh_stopped = True
        self._route_attempt_key = None
        self._route_next_check_at = None
        self._cancel_route_timer()
        task = self._route_task
        self._route_task = None
        if task is not None and not task.done():
            task.cancel()

    async def _async_refresh_route(self) -> None:
        key = self._route_key()
        issue_revision = update_route_issue_revision(self.hass, self._entry_id)
        error: Exception | None = None
        try:
            build = self._offer.selected_feed_build(self._offer.host_release())
            if build is not None and self._offer.feed is not None:
                await self._offer.feed.async_verify_build(build)
            if (
                session_manages(async_get_sessions(self.hass).get(self._entry_id))
                and not self._session_route()
            ):
                # A live session's API route needs no address proof. Other
                # routes are proved only when an update actually needs them.
                return
            route, _target, _credential = await self._async_install_route()
        except Exception as err:
            _LOGGER.debug(
                "Could not check update route for %s: %s", self._entry_id, err
            )
            route = None
            error = err
        if (
            session_manages(async_get_sessions(self.hass).get(self._entry_id))
            and not self._session_route()
        ):
            # Feed verification failing must not start a network route probe.
            return
        # Admission can fail because no newer signed build is available. That
        # says nothing about the panel's physical route: observe its current app
        # passively, without generating a key or requesting new authorization.
        has_route: bool | None = route is not None
        if not has_route and self._route_observed():
            sessions = async_get_sessions(self.hass)
            observed_session = sessions.get(self._entry_id)
            has_route = await async_observe_update_route(
                self.hass, self._entry_id, self.coordinator
            )
            # A panel can reconnect and prove its route while the old check waits.
            if sessions.get(self._entry_id) is not observed_session:
                return
        if issue_revision != update_route_issue_revision(self.hass, self._entry_id):
            return
        if key == self._route_key():
            # The status the check ends under answers it. One read only while
            # it ran, and unread again now, offers nothing and settles nothing.
            read = api_capability(self.coordinator.data) is not None
            self._route_checked_key = key
            self._adb_ready_key = key if route == ROUTE_ADB and read else None
            attributes = dict(self._attr_extra_state_attributes)
            if not self._has_install_route() and read:
                attributes[ROUTE_UNAVAILABLE_ATTRIBUTE] = route_unavailable_reason(
                    error, has_adb_artifact=self._offer.adb_artifact() is not None
                )
            else:
                # A route needs no reason, nor does an unknown one.
                attributes.pop(ROUTE_UNAVAILABLE_ATTRIBUTE, None)
            if read and self._route_observed() and has_route is not None:
                self._async_reconcile_route_issue(has_route=has_route)
            self._attr_extra_state_attributes = attributes
        self.async_write_ha_state()

    async def _async_install_route(
        self,
    ) -> tuple[str | None, AdbInstallTarget | None, AdbCredential | None]:
        """Choose from the panel's live install route, then authorized ADB."""
        return await async_install_route(
            self.hass, self._entry_id, self.coordinator, self._offer, self._panel_name
        )

    async def _async_portal_refuses_updates(self) -> bool:
        """Whether a Meta Portal's package verifier refuses the app's own installs.

        The app reports the setting. One too old to report it is the very app a
        refusing Portal stays on, so its last refusal answers instead.
        """
        snapshot = self.coordinator.data
        status = snapshot.status if snapshot is not None else None
        if status is None or not status.meta_portal:
            return False
        if status.package_verifier_enable is not None:
            return status.package_verifier_enable != "0"
        failed = saved_typed_update(
            await async_failure_events(
                self.hass, panel_failure_issue_id(f"update:{self._entry_id}")
            )
        )
        return failed is not None and (
            saved_panel_install_reason(failed) == PORTAL_VERIFIER
        )

    def _refresh_installed_code(self) -> None:
        """Use the build number carried by the current health observation."""
        # The panel can answer before any snapshot has been read.
        if not self.coordinator.available or self.coordinator.data is None:
            return
        health = self.coordinator.data.health
        self._installed_code = health.version_code

    async def async_update(self) -> None:
        """A manual refresh also re-reads the build feed, so a build just
        published can be installed straight away."""
        await super().async_update()
        await self._async_refresh_route()
        if self._offer.feed is not None:
            await self._offer.feed.async_refresh()
        if self._offer.release is not None:
            # One release catalogue serves every panel: a fleet-wide refresh
            # reads it once, not once per panel against GitHub's rate limit.
            await self._offer.release.async_request_refresh()

    def _awaiting_confirmation(self) -> bool:
        """The panel's own installer waits for a tap on Install."""
        snapshot = self._update_coordinator.data
        operation = snapshot.operation if snapshot is not None else None
        # Either can wait: an older app's own update runs as "ha-paneld",
        # an update Home Assistant sent runs as the uploaded "APK".
        return (
            operation is not None
            and operation.running
            and operation.awaiting_confirmation
        )

    @property
    def release_summary(self) -> str | None:
        """Show the announcement unless an install needs attention."""
        if self._awaiting_confirmation():
            return _AWAITING_CONFIRMATION_SUMMARY
        if not self.in_progress and self._has_install_route():
            artifact = self._offer.host_release()
            if artifact is not None and not is_feed_build_tag(artifact.tag):
                return discussion_link(artifact.version)
        return super().release_summary

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Route facts, plus the panel's wait for a tap when there is one."""
        attributes = super().extra_state_attributes
        if not self._awaiting_confirmation():
            return None if attributes is None else dict(attributes)
        return {**(attributes or {}), AWAITING_CONFIRMATION_ATTRIBUTE: True}

    def _handle_update_coordinator_update(self) -> None:
        """Keep a recovered operation latched across transient status samples."""
        self._resume_running_operation()
        self.async_write_ha_state()

    def _resume_running_operation(self) -> None:
        """Resume one bounded observer for panel-owned work found after reload."""
        operation = self._update_coordinator.data.operation
        if (
            self._recovery_started
            or (self._observer_task is not None and not self._observer_task.done())
            or operation is None
            or not operation.running
            or operation.component != "ha-paneld"
        ):
            return
        self._recovery_started = True
        self._start_observer()
        # Found running after a reload: the panel already took the update.
        self._progress.enter("installing")

    def _start_observer(self) -> asyncio.Task[None]:
        """Start or reuse the entity's sole bounded health observer."""
        if self._observer_task is not None and not self._observer_task.done():
            return self._observer_task
        self._progress.begin(self.hass, self.installed_version, self.latest_version)
        task = self.hass.async_create_task(
            self._run_observer(),
            f"observe ha-paneld update {self._entry_id}",
        )
        self._observer_task = task
        task.add_done_callback(self._observer_finished)
        return task

    async def _run_observer(self) -> None:
        """Observe recovered work and release its latch before awaiters resume."""
        starting_health = (
            self.coordinator.data.health if self.coordinator.data else None
        )
        try:
            verified = await self._progress.async_wait_for_installed_version(self.hass)
        except Exception as err:
            await async_record_update_failure(
                self.hass,
                self._entry_id,
                self._panel_name(),
                None,
                err,
                observed_before=(
                    starting_health.version,
                    starting_health.version_code,
                )
                if starting_health is not None
                else None,
            )
            raise
        else:
            if verified:
                health = self.coordinator.data.health
                await async_clear_update_failure_if_installed(
                    self.hass,
                    self._entry_id,
                    health.version,
                    health.version_code,
                    verified_success=True,
                )
        finally:
            self._progress.end()
            self._recovery_started = False
            if asyncio.current_task() is self._observer_task:
                self._observer_task = None
            self.async_write_ha_state()
            async_dispatcher_send(self.hass, signal_panel_operation(self._entry_id))

    def _observer_finished(self, task: asyncio.Task[None]) -> None:
        """Release the latch only when its observer exits or is cancelled."""
        if not task.cancelled() and (error := task.exception()) is not None:
            _LOGGER.warning("ha-paneld update observer stopped: %s", error)

    def _cancel_observer(self) -> None:
        """Stop polling when Home Assistant unloads the entity."""
        task = self._observer_task
        self._observer_task = None
        self._progress.end()
        self._recovery_started = False
        if task is not None and not task.done():
            task.cancel()

    @property
    def available(self) -> bool:
        """Stay available while the panel restarts for its own update."""
        return super().available or self._progress.restarting

    @property
    def update_percentage(self) -> int | None:
        """Report how far the current update has got, by time alone."""
        return self._progress.percentage

    @property
    def in_progress(self) -> bool:
        """Retain local work and recover panel-owned work after an HA restart."""
        operation = self._update_coordinator.data.operation
        return (
            (self._observer_task is not None and not self._observer_task.done())
            or self._progress.attempt is not None
            or (
                operation is not None
                and operation.running
                and (
                    operation.component == "ha-paneld"
                    or (
                        operation.component == "APK" and operation.awaiting_confirmation
                    )
                )
            )
        )

    @property
    def installed_version(self) -> str | None:
        """Return the version shown: the starting one until an update ends."""
        if (attempt := self._progress.attempt) is not None:
            return attempt.installed
        return self._running_version()

    def _running_version(self) -> str | None:
        """Return the current version from the health authority, once read."""
        snapshot: PanelSnapshot | None = self.coordinator.data
        if snapshot is None:
            return None
        version = snapshot.health.version
        artifact = self._offer.host_release()
        code = snapshot.health.version_code or self._installed_code
        if code is not None and (
            (
                self._offer.feed is not None
                and self._offer.feed.last_update_success
                and self._offer.feed.data is not None
            )
            or (
                artifact is not None
                and artifact.descriptor is not None
                and artifact.version == version
            )
        ):
            return build_label(version, code)
        return version

    @property
    def latest_version(self) -> str | None:
        """Report the installed version when no newer admitted target exists."""
        if (attempt := self._progress.attempt) is not None:
            return attempt.latest
        latest = self._app_latest_version()
        if latest is not None and self._webview_only_offer(latest):
            return f"{latest}{WEBVIEW_ONLY_SUFFIX}"
        return latest

    async def async_release_notes(self) -> str | None:
        """What changed in the offered app release, with a link to the full notes."""
        if not self._has_install_route():
            return None
        artifact = self._offer.host_release()
        # The dialog task does not inherit a catch-up install's release pin.
        attempt = self._progress.attempt
        if attempt and artifact and self._offer.label(artifact) != attempt.latest:
            artifact = self._offer.paired_release()
            if artifact and self._offer.label(artifact) != attempt.latest:
                artifact = None
        if artifact is None:
            return self.release_summary
        snapshot: PanelSnapshot | None = self.coordinator.data
        notes = await async_app_release_notes(
            self.hass,
            artifact.version,
            snapshot.health.version if snapshot is not None else None,
            test_build=(
                artifact.descriptor.version_code
                if is_feed_build_tag(artifact.tag) and artifact.descriptor
                else None
            ),
        )
        # With release notes the dialog no longer shows release_summary.
        if self._awaiting_confirmation():
            return f"<ha-alert>{_AWAITING_CONFIRMATION_SUMMARY}</ha-alert>\n\n{notes}"
        return notes

    def _webview_only_offer(self, app_latest: str | None) -> bool:
        """The app is current, but the panel offers a WebView it has not installed.

        Covers an app updated before Panel Assistant, or a WebView rolled back
        since: eligible outweighs a finished install. Only Install starts it.
        """
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        snapshot: PanelSnapshot | None = self.coordinator.data
        observation = (
            snapshot.status.webview
            if snapshot is not None and snapshot.status is not None
            else None
        )
        return app_latest == self._running_version() and webview_offer_ready(
            self.hass, entry, observation
        )

    def _app_latest_version(self) -> str | None:
        """The newest admitted app, or the installed one."""
        if not self._has_install_route():
            return self.installed_version
        artifact = self._offer.host_release()
        if artifact is None:
            return self.installed_version
        build = self._offer.selected_feed_build(artifact)
        if (
            build is not None
            and self._offer.feed is not None
            and self._offer.feed.verified_apk(build) is None
        ):
            return self.installed_version
        return self._offer.label(artifact)

    def version_is_newer(self, latest_version: str, installed_version: str) -> bool:
        """Compare semantic version first and build number only as a tie-break.

        A signed feed build offer compares in the feed's own order instead,
        versionCode first.
        """
        if latest_version.endswith(WEBVIEW_ONLY_SUFFIX):
            return latest_version.removesuffix(WEBVIEW_ONLY_SUFFIX) == installed_version
        release = self._offer.host_release()
        latest_name = latest_version.partition(" build ")[0]
        installed_name = installed_version.partition(" build ")[0]
        latest_key = _version_key(latest_name)
        installed_key = _version_key(installed_name)
        if latest_key is None or installed_key is None:
            return False
        if (
            release is not None
            and is_feed_build_tag(release.tag)
            and latest_version == self._offer.label(release)
        ):
            return feed_build_newer(
                latest_name,
                parse_build_request(latest_version),
                installed_name,
                parse_build_request(installed_version),
            )
        if latest_key != installed_key:
            return latest_key > installed_key
        latest_code = parse_build_request(latest_version)
        installed_code = parse_build_request(installed_version)
        return (
            latest_code is not None
            and installed_code is not None
            and latest_code > installed_code
        )

    async def async_install(
        self, version: str | None, backup: bool, **_kwargs: object
    ) -> None:
        """Install while no other app-changing operation runs on the same panel."""
        if not claim_panel_operation(self.hass, self._entry_id):
            raise _update_error(
                "update_busy", "The panel is busy with another operation"
            )
        self._cancel_post_update_compile()
        self._compile_artifact = None
        try:
            await self._async_install_claimed(version)
        finally:
            release_panel_operation(self.hass, self._entry_id)
            repair_task = (
                self._setup_owed if isinstance(self._setup_owed, asyncio.Task) else None
            )
            self._start_owed_setup()
            self._start_post_update_compile(repair_task)

    @callback
    def _cancel_post_update_compile(self) -> None:
        task, self._compile_task = self._compile_task, None
        if task is not None and not task.done():
            task.cancel()

    @callback
    def _post_update_compile_finished(self, task: asyncio.Task[bool]) -> None:
        if self._compile_task is task:
            self._compile_task = None

    @callback
    def _start_post_update_compile(
        self, repair_task: asyncio.Task[None] | None
    ) -> None:
        """Compile the app once over existing ADB after a rootless update finishes."""
        artifact, self._compile_artifact = self._compile_artifact, None
        owner = self.hass.config_entries.async_get_entry(self._entry_id)
        if (
            artifact is None
            or artifact.descriptor is None
            or owner is None
            or owner.state is not ConfigEntryState.LOADED
            or getattr(getattr(owner, "runtime_data", None), "coordinator", None)
            is not self.coordinator
        ):
            return
        setup_task = running_setup_task(self.hass, self._entry_id)
        after = tuple(
            task
            for task in (repair_task, setup_task)
            if task is not None and not task.done()
        )
        task = owner.async_create_background_task(
            self.hass,
            async_compile_updated_app(
                self.hass,
                self.coordinator,
                artifact,
                admit_adb_target=partial(
                    async_admit_adb_target,
                    self.hass,
                    self._entry_id,
                    self.coordinator,
                    panel_name=self._panel_name,
                    authorize=False,
                ),
                panel_name=self._panel_name,
                after=after,
                update_running=self._panel_update_running,
            ),
            f"compile app after updating {owner.title}",
        )
        self._compile_task = task
        task.add_done_callback(self._post_update_compile_finished)

    def _panel_update_running(self) -> bool:
        snapshot = self._update_coordinator.data
        operation = snapshot.operation if snapshot is not None else None
        return self.in_progress or (operation is not None and operation.running)

    @callback
    def _start_owed_setup(self) -> None:
        """Run the device setup pass a delivered update owes, once it has ended.

        After the grant repair, so the two never send ADB work at once, and
        after this install released the panel, so the pass is not refused as
        busy by the update that asked for it. While the update is
        unconfirmed the pass leaves itself to that Repair's Try again.
        """
        owed, self._setup_owed = self._setup_owed, False
        owner = self.hass.config_entries.async_get_entry(self._entry_id)
        if owed is False or owner is None or CONF_DEVICE_SETUP_OWED not in owner.data:
            return
        # A repair cancelled by an unload leaves what is owed recorded; the
        # entry's next setup turns it into the Repair.
        async_start(
            self.hass,
            owner,
            after=owed if isinstance(owed, asyncio.Task) and not owed.done() else None,
        )

    async def _async_install_claimed(self, version: str | None) -> None:
        """Start one exact admitted offer, then follow the expected panel restart."""
        if self.coordinator.identity_mismatch:
            raise _update_error("update_unavailable", "The panel identity has changed")
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        setup_was_owed = entry is not None and CONF_DEVICE_SETUP_OWED in entry.data
        if (
            entry is not None
            and self.coordinator.data is not None
            and runs_old_app(self.coordinator.data.health)
        ):
            raise _update_error(
                "old_app_needs_090",
                "This panel still runs the old app: follow its Repair to export "
                "settings, uninstall the old app, add the panel again, import "
                "settings and sign in again",
            )
        if paired_session_required(entry) and not session_manages(
            async_get_sessions(self.hass).get(self._entry_id)
        ):
            raise panel_session_error()
        pin = stable_retry_artifact.get()
        pinned_artifact = (
            pin[1] if pin is not None and pin[0] == self._entry_id else None
        )
        if (
            pinned_artifact is None
            and version in (None, self.latest_version)
            and self._webview_only_offer(self._app_latest_version())
        ):
            await self._async_install_webview_only()
            return
        try:
            refuses = await self._async_portal_refuses_updates()
            if self.coordinator.connected and (refuses or not self._session_route()):
                # The periodic session snapshot says nothing about the stored
                # address. Prove it now, before admitting this update's route.
                await self.coordinator.async_verify_address()
            route, adb_target, adb_credential = await self._async_install_route()
            if refuses and route not in (None, ROUTE_ADB):
                # Meta's verifier does not check an ADB install, and the grant
                # step after one runs the Portal setup again. Without ADB the
                # panel gets the update as usual, and its refusal says what to do.
                adb = await async_adb_route(
                    self.hass,
                    self._entry_id,
                    self.coordinator,
                    self._offer,
                    self._panel_name,
                )
                if adb is not None:
                    route, (adb_target, adb_credential) = ROUTE_ADB, adb
        except HomeAssistantError as route_error:
            if route_error.translation_key == "adb_authorization_required":
                artifact = self._offer.adb_artifact()
                failed_target = version
                if failed_target is None and artifact is not None:
                    failed_target = (
                        build_label(artifact.version, artifact.descriptor.version_code)
                        if self._offer.feed_mode() is not None and artifact.descriptor
                        else artifact.version
                    )
                await async_record_update_failure(
                    self.hass,
                    self._entry_id,
                    self._panel_name(),
                    failed_target,
                    route_error,
                )
            raise
        if route is None:
            error = _update_error(
                "update_unavailable",
                "The requested Panel Assistant update is unavailable",
            )
            if self.latest_version != self.installed_version:
                await async_record_update_failure(
                    self.hass,
                    self._entry_id,
                    self._panel_name(),
                    self.latest_version,
                    error,
                )
            raise error
        chosen_artifact = self._offer.host_release()
        feed = self._offer.feed_mode()
        if (
            version is not None
            and parse_build_request(version) is not None
            and self._offer.feed is not None
            and (
                chosen_artifact is None or version != self._offer.label(chosen_artifact)
            )
        ):
            feed = self._offer.feed.data
        if feed is not None:
            build = await self._async_select_feed_build(feed, version)
            target_version = build.label
            selected_artifact = feed_release_artifact(build)
            repair_artifact: ReleaseArtifact | None = selected_artifact
            verified_apk = (
                self._offer.feed.verified_apk(build) if self._offer.feed else None
            )
        else:
            offer = self._offer.stable_target()
            if route == ROUTE_ADB:
                release = self._offer.adb_artifact()
                if release is not None:
                    offer = PanelCachedUpdate(
                        self.coordinator.data.health.version,
                        self._offer.label(release),
                        release.tag,
                    )
            if (
                self.in_progress
                or offer is None
                or version not in (None, offer.target_version)
            ):
                raise _update_error(
                    "update_unavailable",
                    "The requested Panel Assistant update is unavailable",
                )
            target_version = offer.target_version
            release = self._offer.host_release()
            repair_artifact = release
        wanted = pinned_artifact or repair_artifact
        if wanted is not None and self._offer.fits(wanted) is False:
            # Before the backup and the transfer, and with no failure to clear.
            raise PanelNoSpaceError(self._panel_name())
        if pinned_artifact is not None and repair_artifact != pinned_artifact:
            raise RetrySafetyHold("retry_release_changed")
        descriptor = repair_artifact.descriptor if repair_artifact else None
        failure_artifact = (
            artifact_record(repair_artifact) if repair_artifact and descriptor else None
        )
        # Only WebView work the panel still holds keeps the Repair past the
        # target build; a read that failed before any submission does not.
        webview_pending = False
        await async_record_update_bundle(
            self.hass, self._entry_id, target_version, failure_artifact
        )
        self._progress.begin(self.hass, self.installed_version, self.latest_version)
        self.async_write_ha_state()
        # Recorded before delivery: the panel may install the build before it
        # reports it, so a restart in between still leaves the Repair. Honor
        # a dismissal during preparation or delivery for this same update.
        owed_by_delivery = self._record_setup_owed(unless_dismissed=setup_was_owed)
        delivered = False
        self._delivered_route = route
        try:
            if feed is not None:
                if route == ROUTE_ADB:
                    assert adb_target is not None and adb_credential is not None
                    await self._delivery.async_deliver_adb(
                        self.hass,
                        selected_artifact,
                        adb_target,
                        adb_credential,
                        apk=verified_apk,
                    )
                else:
                    await self._delivery.async_deliver_build(
                        self.hass, selected_artifact, apk=verified_apk
                    )
            else:
                assert offer is not None
                if route == ROUTE_ADB:
                    assert release is not None
                    assert adb_target is not None and adb_credential is not None
                    await self._delivery.async_deliver_adb(
                        self.hass, release, adb_target, adb_credential
                    )
                # The offer is the release Home Assistant authenticated; the
                # panel no longer fetches one itself.
                else:
                    assert release is not None
                    await self._delivery.async_deliver_build(self.hass, release)
            # The app is delivered: the pass it owes starts when the install
            # ends, and stays recorded through the WebView step, so a restart
            # or unload during that step still leaves the Repair.
            delivered = True
            delivered_route = self._delivered_route
            self._setup_owed = True
            self._replace_awaited()
            try:
                await async_record_update_bundle(
                    self.hass,
                    self._entry_id,
                    target_version,
                    failure_artifact,
                    app_verified=True,
                )
                reason = await async_update_webview(
                    self.hass, self._entry_id, allow_legacy=True
                )
            finally:
                # The app is on its new build whatever the WebView step says.
                self._schedule_permission_repair(delivered_route, repair_artifact)
            if reason not in (None, "webview_download_deferred"):
                webview_pending = reason == "webview_deferred"
                raise _update_error(
                    "update_webview_unfinished",
                    f"The app is installed; its WebView update is unfinished: {reason}",
                )
        except UpdateRejectedError as refusal:
            if not delivered:
                await self._async_settle_failed_setup(owed_by_delivery)
            error = refusal_error(self._panel_name(), refusal)
            await async_record_update_failure(
                self.hass,
                self._entry_id,
                self._panel_name(),
                target_version,
                error,
                artifact=failure_artifact,
                webview_pending=webview_pending,
                app_verified=delivered,
                apk_attempt_scoped=True,
            )
            raise error from None
        except Exception as err:
            await async_record_update_failure(
                self.hass,
                self._entry_id,
                self._panel_name(),
                target_version,
                err,
                artifact=failure_artifact,
                webview_pending=webview_pending,
                app_verified=delivered,
                apk_attempt_scoped=True,
            )
            if not delivered:
                await self._async_settle_failed_setup(owed_by_delivery)
            raise
        else:
            await async_clear_update_failure_if_installed(
                self.hass,
                self._entry_id,
                selected_artifact.version
                if feed is not None
                else release.version
                if release
                else target_version,
                descriptor.version_code if descriptor else None,
                verified_success=True,
                installed_package=descriptor.package_id if descriptor else None,
                verified_successor=descriptor is not None,
                verified_stable_code=(
                    descriptor.version_code if descriptor and feed is None else None
                ),
                app_completed=True,
                webview_completed=True,
                installed_artifact=repair_artifact,
            )
            self._compile_artifact = repair_artifact
        finally:
            self._progress.end()
            self.async_write_ha_state()

    async def _async_install_webview_only(self) -> None:
        """Install only the offered WebView on a panel whose app is current."""
        installed = self._running_version()
        reason = await async_update_webview(
            self.hass, self._entry_id, allow_legacy=True
        )
        if reason in (None, "webview_download_deferred"):
            if self.coordinator.data is not None:
                # No app was delivered, so this proves no app build: a failed
                # update clears only once the panel runs the build it needed.
                health = self.coordinator.data.health
                await async_clear_update_failure_if_installed(
                    self.hass,
                    self._entry_id,
                    health.version,
                    health.version_code,
                    webview_completed=True,
                )
            owner = self.hass.config_entries.async_get_entry(self._entry_id)
            snapshot = self.coordinator.data
            if owner is not None and snapshot is not None:
                # The build an update the owner cleared named may be the one
                # running: judged as the poll judges it.
                await async_confirm_awaited_update(self.hass, owner, snapshot.health)
            if (
                owner is not None
                and CONF_DEVICE_SETUP_OWED in owner.data
                and not await async_setup_update_pending(
                    self.hass,
                    self._entry_id,
                    snapshot.health if snapshot is not None else None,
                )
            ):
                # This finishes the update that left the pass owed: run it,
                # unless that update is unconfirmed (``_start_owed_setup``).
                # An APK still unverified keeps it with the update Repair.
                self._setup_owed = True
            await self.coordinator.async_request_refresh()
            return
        error = _update_error(
            "update_webview_unfinished",
            f"The app is installed; its WebView update is unfinished: {reason}",
        )
        await async_record_update_failure(
            self.hass,
            self._entry_id,
            self._panel_name(),
            installed,
            error,
            webview_pending=reason == "webview_deferred",
        )
        raise error

    def _record_setup_owed(self, *, unless_dismissed: bool) -> bool:
        """Record the pass on the entry; True when this update added the record."""
        owner = self.hass.config_entries.async_get_entry(self._entry_id)
        if owner is None:
            return False
        added = CONF_DEVICE_SETUP_OWED not in owner.data
        if added and unless_dismissed:
            return False
        async_mark_owed(self.hass, owner, OWED_UPDATE, replace_awaited=False)
        return added

    def _replace_awaited(self) -> None:
        """The delivered build replaces the cleared update still awaited."""
        owner = self.hass.config_entries.async_get_entry(self._entry_id)
        if owner is not None:
            async_replace_awaited(self.hass, owner)

    async def _async_settle_failed_setup(self, added: bool) -> None:
        if await async_setup_update_pending(self.hass, self._entry_id):
            # A current or earlier submission may still take effect.
            self._raise_owed_setup_issue()
        else:
            self._withdraw_setup_owed(added)

    def _withdraw_setup_owed(self, added: bool) -> None:
        """Take back a record this update added for a build it never delivered."""
        owner = self.hass.config_entries.async_get_entry(self._entry_id)
        if added and owner is not None:
            async_withdraw_owed(self.hass, owner, OWED_UPDATE)

    def _raise_owed_setup_issue(self) -> None:
        """Expose retained setup debt if the owner has not dismissed it."""
        owner = self.hass.config_entries.async_get_entry(self._entry_id)
        if owner is not None and CONF_DEVICE_SETUP_OWED in owner.data:
            async_raise_issue(self.hass, owner)

    def _schedule_permission_repair(
        self, route: str, repair_artifact: ReleaseArtifact | None
    ) -> None:
        """Restore the panel's permissions after an app delivery succeeded.

        The device setup pass this update owes was recorded before delivery
        (``_record_setup_owed``) and starts when the install ends
        (``_start_owed_setup``). Over ADB the launch has already repaired the
        grants.
        """
        owner = self.hass.config_entries.async_get_entry(self._entry_id)
        if owner is None:
            return
        if (
            route != ROUTE_ADB
            and repair_artifact is not None
            and owner is not None
            # Only a loaded entry that still runs this entity's coordinator
            # may own the task. An unload marks the entry unloading before
            # it awaits anything and drops its runtime data at the end; a
            # reload brings another coordinator. This check and the
            # scheduling below share one event-loop step, so a task created
            # here is always among those the next unload cancels.
            and owner.state is ConfigEntryState.LOADED
            and getattr(getattr(owner, "runtime_data", None), "coordinator", None)
            is self.coordinator
        ):
            # Not awaited: the panel already runs the update, and its ADB
            # may take minutes to answer again. The entry owns the task,
            # so unloading or removing the panel ends the repair.
            self._setup_owed = owner.async_create_background_task(
                self.hass,
                async_repair_update_permissions(
                    self.hass,
                    self.coordinator,
                    repair_artifact,
                    admit_adb_target=partial(
                        async_admit_adb_target,
                        self.hass,
                        self._entry_id,
                        self.coordinator,
                        panel_name=self._panel_name,
                    ),
                    panel_name=self._panel_name,
                ),
                f"permission repair after updating {owner.title}",
            )

    def _remember_code(self, code: int, key: tuple[str, str]) -> None:
        """Keep the build number a delivery proved, for the version just read."""
        self._installed_code = code

    def _record_route(self, route: str, tag: str) -> None:
        """Say which way this update reached the panel."""
        self._delivered_route = route
        self._attr_extra_state_attributes = {ROUTE_ATTRIBUTE: route}
        _LOGGER.info("Updating %s to %s: %s", self.entity_id, tag, route)

    def offered_choice(self) -> RendererChoice | None:
        """Expose the same renderer decision to the menu and sensor."""
        return self._offer.offered_choice()

    async def _async_select_feed_build(
        self, feed: BuildFeed, version: str | None
    ) -> FeedBuild:
        """Resolve a valid signed-feed target before starting an update attempt."""
        package_id = self._offer.feed_package()
        newest = self._offer.selected_feed_build(self._offer.host_release())
        code = (
            parse_build_request(version)
            if version is not None
            else (newest.version_code if newest is not None else None)
        )
        build = feed.find(code, package_id) if code is not None else None
        if build is None and code is not None and self._offer.feed is not None:
            # The build may have been published since the last scheduled read.
            await self._offer.feed.async_refresh()
            if (
                self._offer.feed.last_update_success
                and self._offer.feed.data is not None
            ):
                build = self._offer.feed.data.find(code, package_id)
        if build is not None:
            build, _ = self._offer.select_renderer(build)
        if (
            self.in_progress
            or build is None
            or (
                build.version_name == self.coordinator.data.health.version
                and build.version_code
                == (self.coordinator.data.health.version_code or self._installed_code)
            )
            or (
                self.coordinator.data.health.version_code is None
                and self._installed_code is None
            )
            or (
                version is None
                and (
                    self._offer.feed is None
                    or self._offer.feed.verified_apk(build) is None
                )
            )
            or not self._offer.allowed(feed_release_artifact(build))
        ):
            raise _update_error(
                "update_unavailable",
                "The requested Panel Assistant update is unavailable",
            )
        return build


class NativeUpdate(NativeEntity, UpdateEntity):
    """Another component's update as the panel reports it, such as the Companion app."""

    @property
    def installed_version(self) -> str | None:
        """Return the reported installed version."""
        value = self.reported_value
        return None if value is None else value["installed_version"]

    @property
    def latest_version(self) -> str | None:
        """Return the reported latest version."""
        value = self.reported_value
        return None if value is None else value["latest_version"]

    @property
    def release_url(self) -> str | None:
        """Return the reported release link."""
        value = self.reported_value
        return None if value is None else value["release_url"]

    @property
    def in_progress(self) -> bool:
        """Return whether the panel reports an installation in progress."""
        value = self.reported_value
        return value is not None and bool(value["in_progress"])
