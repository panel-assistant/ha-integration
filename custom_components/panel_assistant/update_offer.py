"""Which build a panel is offered, and whether it may still be installed.

The newest eligible build across the signed feed and the releases Home
Assistant authenticated, checked against the panel's update policy and its
running build. Every update route installs only what this admits, and admits it
again right before each command that changes the panel.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextvars import ContextVar, copy_context
from typing import TYPE_CHECKING

from .app_identity import PACKAGE_ID, reports_package
from .build_feed import BuildFeed, FeedBuild, build_label, feed_release_artifact
from .client import PanelHealth, _version_key, is_newer_stable_version
from .feed_coordinator import (
    BuildFeedCoordinator,
    StableReleaseCoordinator,
    newest_feed_build,
)
from .release import ReleaseArtifact, is_feed_build_tag
from .renderer_order import (
    RendererChoice,
    choose_renderer,
    resolve_renderers,
    select_renderer_build,
)
from .renderer_preference import AUTOMATIC, renderer_preference
from .repairs_upgrade import speaks_this_protocol
from .runtime import PanelSnapshot, async_get_panel_updates
from .status import PanelCachedUpdate
from .update_errors import _update_error
from .update_policy import (
    build_allowed,
    feed_build_newer,
    paired_app,
    prereleases_allowed,
    version_allowed,
)

if TYPE_CHECKING:
    from .coordinator import HaPaneldDataUpdateCoordinator


# The first ha-paneld release that can be backed up and sent an app over the LAN.
# Older panels cannot use this route to receive an authenticated replacement.
_FIRST_LAN_UPDATE_VERSION = "0.8.6"

# What Android wants room for while a panel installs an app update, when its app
# reports no limit: the app's own rule (AppUpdateRoom.kt) for the route that needs
# the most. The upload, the root helper's copy and Android's, then one more APK
# and its libraries.
_INSTALL_COPIES = 5

# HA's versionless install service runs under the caller's context. Carry the
# reviewed stable APK through it so a refreshed offer cannot redirect a Retry.
stable_retry_artifact: ContextVar[tuple[str, ReleaseArtifact] | None] = ContextVar(
    "stable_retry_artifact", default=None
)


def unpinned[T](func: Callable[[], T]) -> T:
    """Run ``func`` as if no install were pinned to a build."""
    context = copy_context()
    context.run(stable_retry_artifact.set, None)
    return context.run(func)


class UpdateOffer:
    """The build offered to one panel, from the authenticated sources."""

    def __init__(
        self,
        entry_id: str,
        coordinator: HaPaneldDataUpdateCoordinator,
        feed: BuildFeedCoordinator | None,
        release: StableReleaseCoordinator | None,
        installed_code: Callable[[], int | None],
    ) -> None:
        self._entry_id = entry_id
        self._coordinator = coordinator
        # A signed build feed, when configured. Internal builds
        # share one version name, so they are told apart by build number.
        self.feed = feed
        # The compatible release as Home Assistant itself authenticated it,
        # so a panel without internet access is offered and sent it too.
        self.release = release
        # The running build number as the entity last read it.
        self._installed_code = installed_code
        self._eligible_inputs: tuple[object, ...] | None = None
        self._eligible_builds: tuple[ReleaseArtifact, ...] = ()

    def select_renderer[T: (ReleaseArtifact, FeedBuild)](
        self, build: T, *, staged_sha256: str | None = None
    ) -> tuple[T | None, RendererChoice]:
        """Choose from the authenticated variants of one eligible build."""
        coordinator = self._coordinator
        snapshot = coordinator.data
        status = snapshot.status if snapshot else None
        webview = status.webview if status else None
        order = resolve_renderers(
            coordinator.hass, self._entry_id, webview.profile_id if webview else None
        )
        entry = coordinator.hass.config_entries.async_get_entry(self._entry_id)
        storage = coordinator.reported_storage_usage if build.variants else None
        room = coordinator.reported_update_room if build.variants else None
        limit = storage.max_app_update_bytes if storage else None
        if limit is None and room is not None:
            limit = room // _INSTALL_COPIES
        abis = webview.supported_abis if webview else ()
        # ADB preflight admits only the primary ABI. The native installer can
        # choose any supported ABI in Android preference order.
        if abis and build.variants and api_capability(snapshot) != "api":
            abis = abis[:1]
        return select_renderer_build(
            build,
            order,
            status=webview,
            preference=renderer_preference(entry) if entry else AUTOMATIC,
            abis=abis,
            sdk=webview.android_sdk if webview else None,
            available_bytes=storage.available_bytes if storage else room,
            max_update_bytes=limit,
            staged_sha256=staged_sha256,
        )

    def fits(self, artifact: ReleaseArtifact) -> bool | None:
        """Whether the panel's latest report leaves room to install this build.

        None while nothing says: an older app reports no limit, and a panel
        that just restarted has not measured yet.
        """
        usage = self._coordinator.reported_storage_usage
        limit = usage.max_app_update_bytes if usage else None
        descriptor = artifact.descriptor
        if limit is None or descriptor is None:
            return None
        return descriptor.apk_size <= limit

    def allowed(self, artifact: ReleaseArtifact, *, staged: bool = False) -> bool:
        """Revalidate the pinned bytes against the current choice before delivery."""
        if not self._version_allowed(artifact):
            return False
        default = artifact
        if artifact.renderer == "gecko":
            if is_feed_build_tag(artifact.tag):
                feed = (
                    self.feed.data
                    if self.feed and self.feed.last_update_success
                    else None
                )
                build = (
                    feed.find(artifact.descriptor.version_code)
                    if feed and artifact.descriptor
                    else None
                )
                if build is None:
                    return False
                default = feed_release_artifact(build)
            else:
                candidates = (
                    self.release.candidates_for(PACKAGE_ID) if self.release else ()
                )
                match = next(
                    (item for item in candidates if item.tag == artifact.tag), None
                )
                if match is None:
                    return False
                default = match
        selected, _ = self.select_renderer(
            default, staged_sha256=artifact.sha256 if staged else None
        )
        return selected == artifact

    def _version_allowed(self, artifact: ReleaseArtifact) -> bool:
        """Recheck policy and prevent a post-1.0 downgrade before delivery."""
        if not build_allowed(
            artifact.version,
            artifact.protocol_min,
            artifact.protocol_max,
            allow_prerelease=prereleases_allowed(),
        ):
            return False
        snapshot: PanelSnapshot | None = self._coordinator.data
        if snapshot is None:
            return False
        return version_allowed(
            artifact.version,
            artifact.descriptor.version_code
            if artifact.descriptor is not None
            else None,
            snapshot.health.version,
            snapshot.health.version_code
            if snapshot.health.version_code is not None
            else self._installed_code(),
            feed=is_feed_build_tag(artifact.tag),
        )

    async def async_admit(
        self, artifact: ReleaseArtifact, *, staged: bool = False
    ) -> None:
        """Check this exact candidate against current policy before a fresh command."""
        if not self.allowed(artifact, staged=staged):
            raise _update_error(
                "update_unavailable", "The requested update is unavailable"
            )

    def host_release(self) -> ReleaseArtifact | None:
        """Choose the newest eligible artifact across the authenticated sources.

        An install pinned to the app build this Panel Assistant release
        declares gets that build while it is still eligible, so a panel that
        missed it catches up to the rest of the fleet rather than to a newer
        release of the app alone.
        """
        candidate = self._candidate()
        return self.select_renderer(candidate)[0] if candidate else None

    def offered_choice(self) -> RendererChoice | None:
        """Explain the next build even when an owner pin blocks it."""
        candidate = self._candidate()
        return self.select_renderer(candidate)[1] if candidate else None

    def _candidate(self) -> ReleaseArtifact | None:
        eligible = self._eligible()
        pin = stable_retry_artifact.get()
        if pin is not None and pin[0] == self._entry_id and _declared(pin[1]):
            for item in eligible:
                if pin[1] == item or pin[1] in item.variants:
                    return item
        return max(
            eligible,
            key=lambda artifact: (
                _version_key(artifact.version),
                artifact.descriptor.version_code if artifact.descriptor else 0,
            ),
            default=None,
        )

    def paired_release(self) -> ReleaseArtifact | None:
        """The app build this Panel Assistant release declares, if offered."""
        candidate = next(filter(_declared, self._eligible()), None)
        return self.select_renderer(candidate)[0] if candidate else None

    def _eligible(self) -> tuple[ReleaseArtifact, ...]:
        """Every authenticated artifact newer than the panel's app.

        One state write asks a dozen times, and each answer walks every
        published build, so it is kept until something it is worked out from
        changes. Choosing among these builds (renderer, free storage, a pinned
        install) is never kept, nor is the admission before a command.
        """
        snapshot: PanelSnapshot | None = self._coordinator.data
        if snapshot is None:
            return ()
        health = snapshot.health
        feed = (
            self.feed.data
            if self.feed is not None and self.feed.last_update_success
            else None
        )
        candidates = (
            self.release.candidates_for(PACKAGE_ID) if self.release is not None else ()
        )
        inputs = (
            health.version,
            health.version_code,
            health.package,
            self._installed_code(),
            feed,
            candidates,
        )
        if inputs != self._eligible_inputs:
            self._eligible_builds = tuple(self._newer(health, feed, candidates))
        # Always the newest: a feed read again with nothing new is an equal object,
        # which is then compared in full only once.
        self._eligible_inputs = inputs
        return self._eligible_builds

    def _newer(
        self,
        health: PanelHealth,
        feed: BuildFeed | None,
        candidates: tuple[ReleaseArtifact, ...],
    ) -> Iterator[ReleaseArtifact]:
        """Walk the authenticated sources for builds newer than the panel's app."""
        if is_newer_stable_version(_FIRST_LAN_UPDATE_VERSION, health.version):
            return
        if not reports_package(health.package, PACKAGE_ID):
            # A panel still on the old app is offered nothing (repairs_upgrade).
            return
        installed_key = _version_key(health.version)
        if installed_key is None:
            return
        installed_code = health.version_code or self._installed_code()
        if feed is not None:
            # The feed's own order: versionCode first, whatever the name.
            feed_offer = newest_feed_build(
                build
                for build in feed.builds
                if build.package_id == PACKAGE_ID
                and feed_build_newer(
                    build.version_name,
                    build.version_code,
                    health.version,
                    installed_code,
                )
                and self._version_allowed(feed_release_artifact(build))
            )
            if feed_offer is not None:
                yield feed_release_artifact(feed_offer)
        for artifact in candidates:
            if not self._version_allowed(artifact):
                continue
            code = artifact.descriptor.version_code if artifact.descriptor else None
            candidate_key = _version_key(artifact.version)
            if candidate_key is None:
                continue
            if candidate_key > installed_key or (
                artifact.version == health.version
                and code is not None
                and installed_code is not None
                and code > installed_code
            ):
                yield artifact

    def adb_artifact(self) -> ReleaseArtifact | None:
        """The offered build, when it carries the details an ADB install needs."""
        artifact = self.host_release()
        return artifact if artifact is not None and artifact.descriptor else None

    def label(self, artifact: ReleaseArtifact) -> str:
        """Keep same-version rebuilds distinguishable in Home Assistant."""
        if artifact.descriptor is not None and (
            is_feed_build_tag(artifact.tag)
            or artifact.version == self._coordinator.data.health.version
        ):
            return build_label(artifact.version, artifact.descriptor.version_code)
        return artifact.version

    def stable_target(self) -> PanelCachedUpdate | None:
        """Project only the host's authenticated compatible release."""
        release = self.host_release()
        if release is None:
            return None
        return PanelCachedUpdate(
            self._coordinator.data.health.version,
            self.label(release),
            release.tag,
        )

    def feed_mode(self) -> BuildFeed | None:
        """Use feed delivery only when the chosen artifact comes from the feed."""
        artifact = self.host_release()
        return (
            self.feed.data
            if self.feed is not None
            and artifact is not None
            and is_feed_build_tag(artifact.tag)
            else None
        )

    def selected_feed_build(self, artifact: ReleaseArtifact | None) -> FeedBuild | None:
        """Find the exact signed feed record chosen for this panel."""
        if (
            artifact is None
            or not is_feed_build_tag(artifact.tag)
            or self.feed is None
            or self.feed.data is None
        ):
            return None
        return next(
            (
                build
                for default in self.feed.data.builds
                for build in (default, *default.variants)
                if build.apk_sha256 == artifact.sha256
                and feed_release_artifact(build) == artifact
            ),
            None,
        )

    def feed_package(self) -> str | None:
        """Choose the package the panel actually runs."""
        snapshot: PanelSnapshot | None = self._coordinator.data
        if snapshot is None:
            return None
        return snapshot.health.package


def _declared(artifact: ReleaseArtifact) -> bool:
    """Whether this is the declared app build, not a feed test build."""
    return not is_feed_build_tag(artifact.tag) and paired_app(
        artifact.version,
        artifact.descriptor.version_code if artifact.descriptor else None,
    )


def renderer_choice(
    coordinator: HaPaneldDataUpdateCoordinator, entry_id: str
) -> RendererChoice | None:
    """Share the update entity's actual offer with diagnostics and the menu."""
    updates = async_get_panel_updates(coordinator.hass)
    if updates is not None and (choice := updates.offered_choice(entry_id)) is not None:
        return choice
    snapshot = coordinator.data
    webview = snapshot.status.webview if snapshot and snapshot.status else None
    if webview is None:
        return None
    entry = coordinator.hass.config_entries.async_get_entry(entry_id)
    return choose_renderer(
        resolve_renderers(coordinator.hass, entry_id, webview.profile_id),
        webview,
        preference=renderer_preference(entry) if entry else AUTOMATIC,
    )


def api_capability(snapshot: PanelSnapshot | None) -> str | None:
    if snapshot is not None and not speaks_this_protocol(snapshot.health):
        # An app on an older protocol has no session here, and installs an
        # update for itself only with the policy a session hands it, so only
        # the authorized ADB route can update it.
        return "none"
    return snapshot.status.install_capability if snapshot and snapshot.status else None
