"""Discover bounded install choices; selections still require verification."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from threading import Lock
from typing import Any

from aiohttp import ClientSession
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.json import save_json
from yarl import URL

from .build_feed import BuildFeed, FeedBuild, FeedInstallBundle, feed_release_artifact
from .client import _version_key
from .const import ANDROID_RELEASES_API, DOMAIN
from .release import (
    _API_HEADERS,
    _LATEST_RELEASE_URL,
    _MAX_RELEASE_ASSETS,
    _MAX_RELEASE_RESPONSE_BYTES,
    InstallReleaseBundle,
    ReleaseArtifact,
    ReleaseDownloadError,
    ReleaseNotFoundError,
    ReleaseResolutionError,
    _async_fetch_bounded,
    _async_resolve_release,
    _parse_release_metadata,
    feed_build_code,
    feed_build_package,
    feed_build_tag,
    is_install_release_tag,
    is_rc_release_tag,
    release_descriptor_name,
    strict_json_hooks,
)
from .runtime import async_get_feed_coordinator
from .update_policy import build_allowed, feed_build_key, prereleases_allowed

_LOGGER = logging.getLogger(__name__)

_SITE_RELEASES_URL = URL("https://panel-assistant.io/releases/v1.json")
_RECENT_RELEASES_URL = URL(f"{ANDROID_RELEASES_API}?per_page=30")
_MAX_RECENT_RELEASES = 30
_MAX_CATALOG_BYTES = 1024 * 1024


def _decode(body: bytes) -> Any:
    try:
        return json.loads(
            body.decode("utf-8"),
            **strict_json_hooks(ReleaseResolutionError),
        )
    except (UnicodeError, ValueError, RecursionError) as err:
        raise ReleaseResolutionError("Invalid JSON release list") from err


def _choice(document: Any, *, prerelease: bool) -> dict[str, str | bool] | None:
    if not isinstance(document, dict):
        return None
    tag = document.get("tag_name")
    if prerelease and not is_rc_release_tag(tag):
        return None
    try:
        tag, _, assets = _parse_release_metadata(
            json.dumps(document).encode(),
            expected_rc_tag=tag if prerelease else None,
        )
    except ReleaseResolutionError:
        return None
    descriptor = release_descriptor_name(tag)
    if descriptor not in assets or f"{descriptor}.sig" not in assets:
        return None
    return {"tag": tag, "prerelease": prerelease}


def _catalog_release(document: Any) -> bool:
    """Validate the discovery wire shape; artifact trust is checked separately."""
    return (
        isinstance(document, dict)
        and isinstance(document.get("tag_name"), str)
        and type(document.get("draft")) is bool
        and type(document.get("prerelease")) is bool
        and isinstance(document.get("assets"), list)
        and len(document["assets"]) <= _MAX_RELEASE_ASSETS
        and all(
            isinstance(asset, dict)
            and isinstance(asset.get("name"), str)
            and isinstance(asset.get("browser_download_url"), str)
            for asset in document["assets"]
        )
    )


async def _async_site_release_documents(
    session: ClientSession,
) -> tuple[Any, list[Any]]:
    """Read a bounded snapshot. Age alone never makes a snapshot unreadable."""
    catalog = _decode(
        await _async_fetch_bounded(
            session,
            _SITE_RELEASES_URL,
            _MAX_CATALOG_BYTES,
            allow_release_redirects=False,
            allow_catalog_redirects=True,
            headers={"Accept": "application/json", "Cache-Control": "no-cache"},
        )
    )
    if (
        not isinstance(catalog, dict)
        or type(catalog.get("schema")) is not int
        or catalog["schema"] != 1
        or "latest" not in catalog
        or not isinstance(catalog.get("releases"), list)
        or len(catalog["releases"]) > _MAX_RECENT_RELEASES
        or (catalog["latest"] is not None and not _catalog_release(catalog["latest"]))
        or not all(_catalog_release(row) for row in catalog["releases"])
    ):
        raise ReleaseResolutionError("Invalid release list schema or shape")
    return catalog["latest"], catalog["releases"]


async def _async_release_documents(
    session: ClientSession, *, repeated: bool
) -> tuple[Any, list[Any], bool]:
    """Fall back only on transport or schema errors, never authentication failure."""
    try:
        latest, recent = await _async_site_release_documents(session)
        return latest, recent, True
    except ReleaseResolutionError as err:
        site_failure = str(err) or type(err.__cause__ or err).__name__
        _LOGGER.log(
            logging.DEBUG if repeated else logging.WARNING,
            "Release list %s unavailable (%s); using GitHub",
            _SITE_RELEASES_URL,
            site_failure,
        )
    try:
        async with asyncio.timeout(20):
            latest = _decode(
                await _async_fetch_bounded(
                    session,
                    _LATEST_RELEASE_URL,
                    _MAX_RELEASE_RESPONSE_BYTES,
                    allow_release_redirects=False,
                    headers=_API_HEADERS,
                )
            )
            recent = _decode(
                await _async_fetch_bounded(
                    session,
                    _RECENT_RELEASES_URL,
                    _MAX_CATALOG_BYTES,
                    allow_release_redirects=False,
                    headers=_API_HEADERS,
                )
            )
        if (
            not isinstance(latest, dict)
            or not isinstance(recent, list)
            or len(recent) > _MAX_RECENT_RELEASES
        ):
            raise ReleaseResolutionError("Invalid GitHub release list shape")
    except (ReleaseResolutionError, TimeoutError) as err:
        raise ReleaseResolutionError(
            f"Release list {_SITE_RELEASES_URL} unavailable ({site_failure}); "
            f"GitHub failed ({str(err) or type(err.__cause__ or err).__name__})"
        ) from err
    return latest, recent, False


def _release_choices(
    latest: Any, recent: list[Any]
) -> list[tuple[dict[str, str | bool], Any]]:
    """Keep the existing latest-stable plus recent, thirty-choice bound."""
    choices = []
    stable = _choice(latest, prerelease=False)
    if stable is not None:
        choices.append((stable, latest))
    seen = {choice["tag"] for choice, _ in choices}
    for document in recent:
        choice = _choice(
            document,
            prerelease=isinstance(document, dict)
            and document.get("prerelease") is True,
        )
        if choice is not None and choice["tag"] not in seen:
            choices.append((choice, document))
            seen.add(choice["tag"])
            if len(choices) == _MAX_RECENT_RELEASES:
                break
    return choices


async def _async_release_choice(
    session: ClientSession, tag: str, *, release_body: bytes | None = None
) -> InstallReleaseBundle:
    """Authenticate an exact published tag and its hash-bound protocol range."""
    # Validate before constructing a URL; unknown strings are never URL paths.
    if not is_install_release_tag(tag):
        raise ReleaseResolutionError
    artifact, metadata = await _async_resolve_release(
        session,
        URL(f"{ANDROID_RELEASES_API}/tags/{tag}"),
        expected_rc_tag=tag if is_rc_release_tag(tag) else None,
        release_body=release_body,
    )
    if artifact.tag != tag or metadata is None:
        raise ReleaseResolutionError
    return InstallReleaseBundle(artifact=artifact, metadata=metadata)


async def async_resolve_update_candidates(
    session: ClientSession, *, repeated: bool = False, unread: set[str] | None = None
) -> list[InstallReleaseBundle]:
    """Authenticate the bounded recent catalogue, including stable promotions.

    A missing or incompatible head must not conceal a compatible older build.
    No APK is downloaded here. A release that fails is ineligible, but when
    every release fails to download the check itself has failed, so raise
    rather than report that nothing is available.

    A read repeated because the last one failed has already logged why.

    unread collects the listed tags whose files could not be fetched this time.
    A file that is gone (404) is a withdrawn release, not an unread one.
    """
    latest, recent, site_snapshot = await _async_release_documents(
        session, repeated=repeated
    )
    choices = _release_choices(latest, recent)

    async def resolve(tag: str, document: Any) -> InstallReleaseBundle | None:
        try:
            return await _async_release_choice(
                session,
                tag,
                release_body=json.dumps(document).encode() if site_snapshot else None,
            )
        except ReleaseDownloadError as err:
            download_errors.append(err)
            if unread is not None and not isinstance(err, ReleaseNotFoundError):
                unread.add(tag)
            return None
        except ReleaseResolutionError:
            return None

    download_errors: list[ReleaseDownloadError] = []
    async with asyncio.timeout(60):
        resolved = await asyncio.gather(
            *(resolve(str(choice["tag"]), document) for choice, document in choices)
        )
    if choices and len(download_errors) == len(choices):
        raise ReleaseResolutionError(
            f"No release could be downloaded: {download_errors[0]}"
        )
    return sorted(
        (bundle for bundle in resolved if bundle is not None),
        key=lambda bundle: (
            _version_key(bundle.artifact.version) or ((0, 0, 0), False, ())
        ),
        reverse=True,
    )


def _allowed(artifact: ReleaseArtifact, *, allow_prerelease: bool) -> bool:
    return build_allowed(
        artifact.version,
        artifact.protocol_min,
        artifact.protocol_max,
        allow_prerelease=allow_prerelease,
    )


def _stable_release_key(tag: str) -> tuple[int, ...]:
    """Rank canonical authenticated stable tags without prerelease policy."""
    return tuple(int(part) for part in tag[1:].split("."))


def _retain_stable_floor(path: Path, tag: str, lock: Lock) -> str:
    """Strict durable admission: unreadable state and failed writes refuse installs."""
    # The executor owns the whole transaction; cancelling its asyncio waiter
    # cannot release this lock while the thread is still reading or writing.
    with lock:
        try:
            saved = json.loads(
                path.read_bytes(), **strict_json_hooks(ReleaseResolutionError)
            )
            if saved is None:
                raise ReleaseResolutionError("Invalid stored stable release floor")
        except FileNotFoundError:
            saved = None
        except (OSError, ValueError) as err:
            raise ReleaseResolutionError("Cannot read stable release floor") from err
        floor = saved.get("tag") if isinstance(saved, dict) else None
        if saved is not None and (
            not isinstance(saved, dict)
            or type(saved.get("schema")) is not int
            or saved.get("schema") != 1
            or not isinstance(floor, str)
            or not is_install_release_tag(floor)
            or is_rc_release_tag(floor)
        ):
            raise ReleaseResolutionError("Invalid stored stable release floor")
        if floor is None or _stable_release_key(tag) > _stable_release_key(floor):
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                save_json(str(path), {"schema": 1, "tag": tag}, atomic_writes=True)
            except (OSError, HomeAssistantError) as err:
                raise ReleaseResolutionError(
                    "Cannot retain stable release floor"
                ) from err
            floor = tag
        return str(floor)


async def _async_apply_release_floor(
    hass: HomeAssistant, bundles: list[InstallReleaseBundle]
) -> list[InstallReleaseBundle]:
    """Admit authenticated compatible stable releases monotonically per HA store.

    The first observation bootstraps the floor; it cannot prove global freshness.
    Prereleases and separately authenticated maintainer feeds retain their policy.
    """
    stable = [b for b in bundles if not is_rc_release_tag(b.artifact.tag)]
    if not stable:
        return bundles
    lock = hass.data.setdefault(f"{DOMAIN}_release_floor", Lock())
    newest = max(stable, key=lambda b: _stable_release_key(b.artifact.tag))
    try:
        floor = await hass.async_add_executor_job(
            _retain_stable_floor,
            Path(hass.config.path(".storage", f"{DOMAIN}.release_floor")),
            newest.artifact.tag,
            lock,
        )
    except ReleaseResolutionError:
        # Stable storage cannot veto independently authenticated RC choices.
        prereleases = [b for b in bundles if is_rc_release_tag(b.artifact.tag)]
        if not prereleases:
            raise
        return prereleases
    return [
        b
        for b in bundles
        if is_rc_release_tag(b.artifact.tag)
        or _stable_release_key(b.artifact.tag) >= _stable_release_key(floor)
    ]


async def _async_current_feed(hass: HomeAssistant) -> BuildFeed | None:
    """Read the configured build feed afresh, or None when there is none."""
    coordinator = async_get_feed_coordinator(hass)
    if coordinator is None:
        return None
    await coordinator.async_refresh()
    if not coordinator.last_update_success or coordinator.data is None:
        return None
    return coordinator.data


def _install_feed_builds(
    feed: BuildFeed | None, *, allow_prerelease: bool
) -> list[FeedBuild]:
    """Keep the newest compatible feed build per install channel, by code."""
    newest: dict[bool, FeedBuild] = {}
    for build in feed.builds if feed is not None else ():
        if not _allowed(
            feed_release_artifact(build), allow_prerelease=allow_prerelease
        ):
            continue
        prerelease = "-" in build.version_name
        previous = newest.get(prerelease)
        if previous is None or feed_build_key(
            build.version_name, build.version_code
        ) > feed_build_key(previous.version_name, previous.version_code):
            newest[prerelease] = build
    return list(newest.values())


async def async_list_install_choices(
    hass: HomeAssistant,
) -> list[dict[str, str | bool]]:
    """The one version list every install path offers.

    Offer only the newest compatible choice per running PA channel. Feed builds
    retain exact version-code identities; either source can remain available
    when the other is unavailable.
    """
    allowed_pre = prereleases_allowed()
    feed = await _async_current_feed(hass)
    builds: list[dict[str, str | bool]] = [
        {
            "tag": feed_build_tag(build.version_code),
            "prerelease": "-" in build.version_name,
            "name": build.label,
        }
        for build in _install_feed_builds(feed, allow_prerelease=allowed_pre)
    ]
    try:
        candidates = await async_resolve_update_candidates(
            async_get_clientsession(hass)
        )
        candidates = await _async_apply_release_floor(
            hass,
            [
                b
                for b in candidates
                if _allowed(b.artifact, allow_prerelease=allowed_pre)
            ],
        )
        releases: list[dict[str, str | bool]] = [
            {
                "tag": bundle.artifact.tag,
                "prerelease": is_rc_release_tag(bundle.artifact.tag),
            }
            for bundle in candidates
            if _allowed(bundle.artifact, allow_prerelease=allowed_pre)
        ]
    except ReleaseResolutionError, TimeoutError:
        if not builds:
            raise ReleaseResolutionError from None
        releases = []
    versions = (
        {bundle.artifact.tag: bundle.artifact.version for bundle in candidates}
        if releases
        else {}
    )
    version_codes = (
        {
            bundle.artifact.tag: bundle.artifact.descriptor.version_code
            for bundle in candidates
            if bundle.artifact.descriptor is not None
        }
        if releases
        else {}
    )
    if feed is not None:
        versions.update(
            {feed_build_tag(b.version_code): b.version_name for b in feed.builds}
        )
        version_codes.update(
            {feed_build_tag(b.version_code): b.version_code for b in feed.builds}
        )
    choices = sorted(
        [*releases, *builds],
        key=lambda choice: (
            _version_key(versions[str(choice["tag"])]) or ((0, 0, 0), False, ()),
            version_codes.get(str(choice["tag"]), 0),
        ),
        reverse=True,
    )
    # Keep one choice per channel, after compatibility filtering and ranking.
    newest: dict[bool, dict[str, str | bool]] = {}
    for choice in choices:
        newest.setdefault(bool(choice["prerelease"]), choice)
    return list(newest.values())


async def async_resolve_feed_choice(
    hass: HomeAssistant, tag: str
) -> tuple[BuildFeed, FeedBuild]:
    """Find exactly the feed build a choice names, in a freshly read feed."""
    code = feed_build_code(tag)
    feed = await _async_current_feed(hass) if code is not None else None
    package_id = feed_build_package(tag)
    build = (
        feed.find(code, package_id) if feed is not None and code is not None else None
    )
    if (
        feed is None
        or build is None
        or not _allowed(feed_release_artifact(build), allow_prerelease=True)
    ):
        raise ReleaseResolutionError
    return feed, build


async def async_resolve_install_choice(
    hass: HomeAssistant, tag: str | None
) -> ReleaseArtifact:
    """Resolve the PA-channel default or one explicit compatible panel choice."""
    return (await async_resolve_install_bundle_choice(hass, tag)).artifact


async def async_resolve_install_bundle_choice(
    hass: HomeAssistant, tag: str | None
) -> InstallReleaseBundle | FeedInstallBundle:
    """Authenticate every selection before any browser or ADB installation."""
    if tag is not None and feed_build_code(tag) is not None:
        feed, build = await async_resolve_feed_choice(hass, tag)
        return FeedInstallBundle(
            artifact=feed_release_artifact(build),
            feed=feed.raw,
            feed_signature=feed.signature,
        )
    if tag is not None and not is_install_release_tag(tag):
        raise ReleaseResolutionError
    session = async_get_clientsession(hass)
    if tag is not None:
        release_body = None
        site_failure = None
        try:
            latest, recent = await _async_site_release_documents(session)
        except ReleaseResolutionError as err:
            site_failure = str(err) or type(err.__cause__ or err).__name__
            _LOGGER.warning(
                "Release list %s unavailable (%s); using GitHub",
                _SITE_RELEASES_URL,
                site_failure,
            )
        else:
            document = next(
                (
                    row
                    for row in [latest, *recent]
                    if isinstance(row, dict) and row["tag_name"] == tag
                ),
                None,
            )
            if document is None:
                raise ReleaseResolutionError
            release_body = json.dumps(document).encode()
        try:
            bundle = await _async_release_choice(
                session, tag, release_body=release_body
            )
        except ReleaseResolutionError as err:
            if site_failure is None:
                raise
            raise ReleaseResolutionError(
                f"Release list {_SITE_RELEASES_URL} unavailable ({site_failure}); "
                f"GitHub failed ({str(err) or type(err.__cause__ or err).__name__})"
            ) from err
        if not _allowed(bundle.artifact, allow_prerelease=True):
            raise ReleaseResolutionError
        if not await _async_apply_release_floor(hass, [bundle]):
            raise ReleaseResolutionError("Release is below the retained stable floor")
        return bundle
    current_feed = await _async_current_feed(hass)
    eligible_feed = _install_feed_builds(
        current_feed, allow_prerelease=prereleases_allowed()
    )
    eligible: list[InstallReleaseBundle | FeedInstallBundle]
    try:
        candidates = await async_resolve_update_candidates(session)
        eligible = list(
            await _async_apply_release_floor(
                hass,
                [
                    b
                    for b in candidates
                    if _allowed(b.artifact, allow_prerelease=prereleases_allowed())
                ],
            )
        )
    except ReleaseResolutionError, TimeoutError:
        if not eligible_feed:
            raise ReleaseResolutionError from None
        eligible = []
    if current_feed is not None:
        eligible.extend(
            FeedInstallBundle(
                artifact=feed_release_artifact(build),
                feed=current_feed.raw,
                feed_signature=current_feed.signature,
            )
            for build in eligible_feed
        )
    if not eligible:
        raise ReleaseResolutionError
    return max(
        eligible,
        key=lambda bundle: (
            _version_key(bundle.artifact.version) or ((0, 0, 0), False, ()),
            bundle.artifact.descriptor.version_code
            if bundle.artifact.descriptor
            else 0,
        ),
    )
