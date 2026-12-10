"""Property tests for the pure selection rules in ``feed_coordinator``.

Covers ``newest_feed_build`` (versionCode-first ranking of signed feed builds) and
the candidate selection of ``StableReleaseCoordinator`` (``candidates_for`` and
``artifact_for``), exercised on a coordinator built without Home Assistant.
"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st
from yarl import URL

from custom_components.panel_assistant.build_feed import FeedBuild
from custom_components.panel_assistant.client import _version_key
from custom_components.panel_assistant.feed_coordinator import (
    StableReleaseCoordinator,
    newest_feed_build,
)
from custom_components.panel_assistant.release import ReleaseArtifact
from custom_components.panel_assistant.update_policy import (
    PROTOCOL_MIN,
    build_allowed,
)

_NUM = st.integers(0, 30)
_PRE = st.sampled_from(["", "-rc1", "-rc2", "-beta.1", "-alpha"])
_VERSIONS = st.builds(lambda a, b, c, p: f"{a}.{b}.{c}{p}", _NUM, _NUM, _NUM, _PRE)
_PACKAGES = st.sampled_from(["pkg.a", "pkg.b", "pkg.c"])


def _build(code: int, name: str) -> FeedBuild:
    return FeedBuild(
        version_code=code,
        version_name=name,
        apk_url=URL("https://example.test/a.apk"),
        apk_sha256="0" * 64,
        apk_size=1,
        commit="c" * 40,
        database_compatibility="1",
        min_sdk=26,
        published="2026-01-01T00:00:00Z",
        package_id="pkg.a",
        launch_component="pkg.a/.Main",
    )


_BUILDS = st.lists(
    st.tuples(st.integers(1, 10**6), _VERSIONS),
    unique_by=lambda item: item[0],
    max_size=8,
).map(lambda items: [_build(code, name) for code, name in items])


def _artifact(version: str) -> ReleaseArtifact:
    return ReleaseArtifact(
        tag=f"v{version}",
        version=version,
        apk_name=f"{version}.apk",
        apk_url="https://example.test/a.apk",
        sha256="0" * 64,
        protocol_min=PROTOCOL_MIN,
        protocol_max=PROTOCOL_MIN,
    )


def _coordinator(entries: list[tuple[str, str]]) -> StableReleaseCoordinator:
    coordinator = StableReleaseCoordinator.__new__(StableReleaseCoordinator)
    coordinator._candidates = {
        (version, package): _artifact(version) for version, package in entries
    }
    return coordinator


_ENTRIES = st.lists(st.tuples(_VERSIONS, _PACKAGES), unique=True, max_size=10)


@given(_BUILDS)
def test_newest_feed_build_is_the_highest_version_code(builds):
    """newest_feed_build picks the highest versionCode, as its docstring says."""
    newest = newest_feed_build(builds)
    if not builds:
        assert newest is None
    else:
        assert newest in builds
        assert newest.version_code == max(b.version_code for b in builds)


@given(_ENTRIES, _PACKAGES)
def test_candidates_for_returns_exactly_the_package_entries(entries, package):
    """``candidates_for`` returns every candidate of that package and no other."""
    got = _coordinator(entries).candidates_for(package)
    assert sorted(a.version for a in got) == sorted(
        v for v, p in entries if p == package
    )


@given(_ENTRIES, _PACKAGES, st.booleans())
def test_artifact_for_is_allowed_and_newest(entries, package, allow_pre):
    """``artifact_for`` returns the newest candidate that ``build_allowed`` admits."""
    coordinator = _coordinator(entries)
    result = coordinator.artifact_for(package, allow_prerelease=allow_pre)
    allowed = [
        a
        for a in coordinator.candidates_for(package)
        if build_allowed(
            a.version, a.protocol_min, a.protocol_max, allow_prerelease=allow_pre
        )
    ]
    if not allowed:
        assert result is None
    else:
        assert result in allowed
        assert all(
            _version_key(a.version) <= _version_key(result.version) for a in allowed
        )
        if not allow_pre:
            assert _version_key(result.version)[1]


@given(_ENTRIES, _PACKAGES, _VERSIONS, st.booleans())
def test_artifact_for_version_filter_pins_the_version(
    entries, package, version, allow_pre
):
    """A requested version is returned only as that exact version, never another."""
    result = _coordinator(entries).artifact_for(
        package, allow_prerelease=allow_pre, version=version
    )
    if result is not None:
        assert result.version == version
