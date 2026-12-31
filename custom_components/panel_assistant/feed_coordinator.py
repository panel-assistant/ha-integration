"""Poll the signed release sources every panel on this Home Assistant shares."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from yarl import URL

from .app_identity import PACKAGE_ID
from .build_feed import (
    BuildFeed,
    BuildFeedError,
    BuildFeedTooLargeError,
    FeedBuild,
    async_download_build,
    async_fetch_build_feed,
    feed_release_artifact,
)
from .client import _version_key
from .const import DOMAIN
from .release import (
    ReleaseArtifact,
    ReleaseResolutionError,
)
from .release_catalog import async_resolve_update_candidates
from .update_policy import build_allowed, feed_build_key, prereleases_allowed

_LOGGER = logging.getLogger(__name__)
CONF_BUILD_FEED = "build_feed"
FEED_REFRESH = timedelta(minutes=15)
DATA_STABLE_RELEASE = "stable_release"
STABLE_REFRESH = timedelta(hours=6)
# After a failed read, for example when Home Assistant starts before the router.
STABLE_RETRY = timedelta(minutes=15)
# A requested re-read of GitHub's release catalogue (a check for updates, or a
# script polling every panel) runs at once and then at most once per cooldown:
# one read costs about seven of the network's 60 unauthenticated calls an hour.
STABLE_REQUEST_COOLDOWN = timedelta(minutes=5)


def newest_feed_build(builds: Iterable[FeedBuild]) -> FeedBuild | None:
    """Rank signed feed builds by versionCode, never by name first.

    Every offer and pre-verification of a feed build ranks through here, so the
    build Home Assistant verifies is the build the update entity offers.
    """
    return max(
        builds,
        key=lambda build: feed_build_key(build.version_name, build.version_code),
        default=None,
    )


def _channel_head(
    feed: BuildFeed, package_id: str | None, allow_prerelease: bool
) -> FeedBuild | None:
    return newest_feed_build(
        candidate
        for candidate in feed.builds
        if candidate.package_id == package_id
        and build_allowed(
            candidate.version_name,
            candidate.protocol_min,
            candidate.protocol_max,
            allow_prerelease=allow_prerelease,
        )
    )


class BuildFeedCoordinator(DataUpdateCoordinator[BuildFeed]):
    """One authenticated feed shared by every panel on this Home Assistant."""

    def __init__(self, hass: HomeAssistant, feed_url: URL) -> None:
        """Remember exactly which feed this Home Assistant was pointed at."""
        super().__init__(
            hass,
            logger=_LOGGER,
            name=f"{DOMAIN} build feed",
            update_interval=FEED_REFRESH,
        )
        self.feed_url = feed_url
        self._verified_apks: dict[str, bytes] = {}
        self._downloads: dict[str, asyncio.Task[bytes | None]] = {}

    def verified_newest(
        self, package_id: str | None, *, allow_prerelease: bool | None = None
    ) -> FeedBuild | None:
        """Return only a newest build whose exact APK is already verified here."""
        feed: BuildFeed | None = self.data
        if feed is None:
            return None
        if allow_prerelease is None:
            allow_prerelease = prereleases_allowed()
        build = _channel_head(feed, package_id, allow_prerelease)
        return (
            build
            if build is not None and self.verified_apk(build) is not None
            else None
        )

    def verified_apk(self, build: FeedBuild) -> bytes | None:
        """Keep the verified offer's bytes available for its install attempt."""
        if self.data is not None and self.data.contains(build):
            apk = self._verified_apks.get(build.apk_sha256)
            if apk is not None and len(apk) == build.apk_size:
                return apk
        return None

    async def async_verify_build(self, build: FeedBuild) -> bytes | None:
        """Verify a selected authenticated candidate before offering its APK."""
        if self.data is None or not self.data.contains(build):
            return None
        apk = self.verified_apk(build)
        if apk is not None:
            return apk
        digest = build.apk_sha256
        task = self._downloads.get(digest)
        if task is None:
            task = self.hass.async_create_background_task(
                self._async_download(build),
                f"{DOMAIN} verify build {build.version_code}",
                eager_start=False,
            )
            self._downloads[digest] = task
            task.add_done_callback(lambda _: self._downloads.pop(digest))
        # Unloading a panel must not cancel verification for the others.
        apk = await asyncio.shield(task)
        if apk is None or len(apk) != build.apk_size:
            return None
        if self.data is None or not self.data.contains(build):
            return None
        return apk

    async def _async_download(self, build: FeedBuild) -> bytes | None:
        """Fetch the bytes once for all panels waiting on this digest."""
        try:
            apk = await async_download_build(
                self.hass,
                async_get_clientsession(self.hass),
                feed_release_artifact(build),
            )
        except BuildFeedError:
            _LOGGER.warning(
                "Signed build %s for %s has no verifiable APK; not offering it",
                build.version_code,
                build.package_id,
            )
            return None
        if self.data is None or not self.data.contains(build):
            return None
        # Downloads can finish after refresh supersedes an offer. Historical
        # variants are usable by this caller but must not refill the cache.
        if build.renderer == "webview" or any(
            head is not None and build in head.variants
            for head in (
                _channel_head(self.data, build.package_id, False),
                _channel_head(self.data, build.package_id, True),
            )
        ):
            self._verified_apks[build.apk_sha256] = apk
        return apk

    async def _async_update_data(self) -> BuildFeed:
        try:
            session = async_get_clientsession(self.hass)
            feed = await async_fetch_build_feed(session, self.feed_url, renderers=True)
        except BuildFeedTooLargeError as err:
            raise UpdateFailed(str(err)) from err
        except BuildFeedError as err:
            raise UpdateFailed("The build feed could not be authenticated") from err
        # History is installable by version, but only the stable and preview
        # offers merit keeping APKs in memory. Copy their verified bytes by
        # digest, including either ABI already fetched on demand.
        cached: dict[str, bytes] = {}
        for allow_prerelease in (False, True):
            build = _channel_head(feed, PACKAGE_ID, allow_prerelease)
            if build is None:
                continue
            for candidate in (build, *build.variants):
                digest = candidate.apk_sha256
                previous = self._verified_apks.get(digest)
                if previous is not None and len(previous) == candidate.apk_size:
                    cached[digest] = previous
            apk = cached.get(build.apk_sha256)
            if apk is None or len(apk) != build.apk_size:
                try:
                    apk = await async_download_build(
                        self.hass, session, feed_release_artifact(build)
                    )
                except BuildFeedError:
                    _LOGGER.warning(
                        "Signed build %s has no verifiable APK; not offering it",
                        build.version_code,
                    )
                    continue
                cached[build.apk_sha256] = apk
        self._verified_apks = cached
        return feed


class StableReleaseCoordinator(DataUpdateCoordinator[ReleaseArtifact | None]):
    """Compatible recent releases, authenticated here rather than on the panel.

    A panel that cannot reach GitHub never learns of a release itself, so Home
    Assistant finds it, and sends the exact signed APK over the LAN.
    """

    def __init__(self, hass: HomeAssistant) -> None:
        """Share one bounded release catalogue across every configured panel."""
        super().__init__(
            hass,
            logger=_LOGGER,
            # Shared by every panel, so it belongs to none: bound to the entry
            # that happened to create it, it would stop when that entry unloads.
            config_entry=None,
            name=f"{DOMAIN} stable release",
            update_interval=STABLE_REFRESH,
            request_refresh_debouncer=Debouncer(
                hass,
                _LOGGER,
                cooldown=STABLE_REQUEST_COOLDOWN.total_seconds(),
                immediate=True,
            ),
        )
        self._candidates: dict[tuple[str, str], ReleaseArtifact] = {}

    def candidates_for(self, package_id: str) -> tuple[ReleaseArtifact, ...]:
        """Return every authenticated candidate for installed-state selection."""
        return tuple(
            artifact
            for (_, candidate_package), artifact in self._candidates.items()
            if candidate_package == package_id
        )

    def artifact_for(
        self,
        package_id: str,
        *,
        allow_prerelease: bool | None = None,
        version: str | None = None,
    ) -> ReleaseArtifact | None:
        """Return the newest authenticated compatible APK, optionally by version."""
        if allow_prerelease is None:
            allow_prerelease = prereleases_allowed()
        return max(
            (
                candidate
                for candidate in self.candidates_for(package_id)
                if (version is None or candidate.version == version)
                and build_allowed(
                    candidate.version,
                    candidate.protocol_min,
                    candidate.protocol_max,
                    allow_prerelease=allow_prerelease,
                )
            ),
            key=lambda candidate: (
                _version_key(candidate.version) or ((0, 0, 0), False, ()),
                candidate.descriptor.version_code
                if candidate.descriptor is not None
                else 0,
            ),
            default=None,
        )

    async def _async_update_data(self) -> ReleaseArtifact | None:
        # Until this read succeeds, whatever stops it.
        self.update_interval = STABLE_RETRY
        unread: set[str] = set()
        try:
            candidates = await async_resolve_update_candidates(
                async_get_clientsession(self.hass),
                repeated=not self.last_update_success,
                unread=unread,
            )
        except ReleaseResolutionError as err:
            # GitHub's answer, when it refused the listing, says why: a rate
            # limit reads differently from a release that failed its checks.
            reason = "The recent releases could not be authenticated"
            if str(err):
                reason = f"{reason}: {err}"
            if self.last_update_success:
                # Once per outage: the reads after it repeat every few minutes.
                _LOGGER.warning(reason, exc_info=True)
            raise UpdateFailed(reason) from err
        self.update_interval = STABLE_REFRESH
        # Still listed, but not downloadable just now: keep the verified copy.
        authenticated = {
            key: artifact
            for key, artifact in self._candidates.items()
            if key[0] in unread
        }
        for bundle in candidates:
            artifact = bundle.artifact
            if artifact.descriptor is not None:
                authenticated[artifact.tag, artifact.descriptor.package_id] = artifact
        self._candidates = authenticated
        if unread - {tag for tag, _ in authenticated}:
            # A listed release with no copy to keep would stay hidden until then.
            self.update_interval = STABLE_RETRY
        return self.artifact_for(PACKAGE_ID)


def async_get_stable_release_coordinator(
    hass: HomeAssistant,
) -> StableReleaseCoordinator:
    """Return the one stable-release coordinator, reading it once when created."""
    data = hass.data.setdefault(DOMAIN, {})
    coordinator = data.get(DATA_STABLE_RELEASE)
    if not isinstance(coordinator, StableReleaseCoordinator):
        coordinator = data[DATA_STABLE_RELEASE] = StableReleaseCoordinator(hass)
        hass.async_create_background_task(
            coordinator.async_refresh(), f"{DOMAIN} first stable release read"
        )
    return coordinator
