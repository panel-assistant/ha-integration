"""Property tests for the build admission rules in ``panel_assistant.update_policy``.

Covers protocol range overlap, the prerelease channel and native range check in
``build_allowed``, the never-older rule in ``version_allowed`` and
``version_not_older``, versionCode-first feed ordering and the advertised hello
policy.
"""

from __future__ import annotations

from hypothesis import assume, given
from hypothesis import strategies as st

from custom_components.panel_assistant import update_policy as up
from custom_components.panel_assistant.const import (
    MAX_ANDROID_INTEGER,
    PROTOCOL_MAX,
    PROTOCOL_MIN,
)

num = st.integers(0, 40)
code = st.integers(1, MAX_ANDROID_INTEGER)
releases = st.builds(lambda a, b, c: f"{a}.{b}.{c}", num, num, num)
prereleases = st.builds(
    lambda a, b, c, n: f"{a}.{b}.{c}-rc{n}", num, num, num, st.integers(1, 30)
)
names = st.one_of(releases, prereleases)
big_releases = st.builds(lambda a, b, c: f"{a}.{b}.{c}", st.integers(1, 40), num, num)
inside_range = st.integers(PROTOCOL_MIN, PROTOCOL_MAX)


@given(low=st.integers(-5, 20), high=st.integers(-5, 20))
def test_overlaps_matches_shared_version(low: int, high: int) -> None:
    """A range overlaps exactly when some integer version lies in both ranges.

    Promised by ``overlaps`` ("shares a version with ours").
    """
    shared = any(low <= v <= high for v in range(PROTOCOL_MIN, PROTOCOL_MAX + 1))
    if low <= high:
        assert up.overlaps(low, high) is shared


@given(name=releases, low=inside_range, flag=st.booleans())
def test_release_admitted_on_any_channel(name: str, low: int, flag: bool) -> None:
    """A valid release with a native range sharing our protocol is admitted.

    Promised by ``build_allowed`` ("Require a proven channel and native range").
    """
    assert up.build_allowed(name, low, PROTOCOL_MAX, allow_prerelease=flag) is True


@given(name=prereleases, flag=st.booleans())
def test_prerelease_needs_prerelease_channel(name: str, flag: bool) -> None:
    """A prerelease is admitted only when the prerelease channel is allowed.

    Promised by ``build_allowed`` ("Require a proven channel") and
    ``prereleases_allowed``.
    """
    assert (
        up.build_allowed(name, PROTOCOL_MIN, PROTOCOL_MAX, allow_prerelease=flag)
        is flag
    )


@given(
    name=names,
    low=st.integers(-3, MAX_ANDROID_INTEGER + 3),
    high=st.integers(-3, MAX_ANDROID_INTEGER + 3),
)
def test_unsound_native_range_refused(name: str, low: int, high: int) -> None:
    """A range that is inverted, out of bounds or disjoint from ours is refused.

    Promised by ``build_allowed`` (native range check, 1 <= min <= max <= int max).
    """
    sound = 1 <= low <= high <= MAX_ANDROID_INTEGER and up.overlaps(low, high)
    if not sound:
        assert up.build_allowed(name, low, high, allow_prerelease=True) is False


@given(name=names, flag=st.booleans(), junk=st.sampled_from([None, 5.0, "5", True]))
def test_non_int_protocol_refused(name: str, flag: bool, junk: object) -> None:
    """Missing or non-integer protocol bounds (including bool) are refused.

    Promised by ``build_allowed`` (``type(...) is int`` checks).
    """
    assert not up.build_allowed(name, junk, PROTOCOL_MAX, allow_prerelease=flag)  # type: ignore[arg-type]
    assert not up.build_allowed(name, PROTOCOL_MIN, junk, allow_prerelease=flag)  # type: ignore[arg-type]


@given(name=names, low=inside_range, over=st.integers(1, 5))
def test_range_above_android_integer_refused(name: str, low: int, over: int) -> None:
    """A native range ending past the Android integer limit is refused.

    Promised by build_allowed (native range check, max <= int max).
    """
    assert not up.build_allowed(
        name, low, MAX_ANDROID_INTEGER + over, allow_prerelease=True
    )


@given(name=names, c=st.none() | code)
def test_version_not_older_reflexive(name: str, c: int | None) -> None:
    """A build is never older than itself.

    Promised by ``version_not_older`` ("the installed release or a later one").
    """
    assert up.version_not_older(name, c, name, c) is True


@given(a=names, b=names, ca=code, cb=code)
def test_version_not_older_requires_both_name_and_code(
    a: str, b: str, ca: int, cb: int
) -> None:
    """A lower versionCode refuses the build whatever its name.

    Promised by ``version_not_older`` ("by name and code").
    """
    if ca < cb:
        assert up.version_not_older(a, ca, b, cb) is False


@given(a=names, b=names, ca=code, cb=code)
def test_feed_build_newer_is_strict_order(a: str, b: str, ca: int, cb: int) -> None:
    """Feed ranking is irreflexive and asymmetric.

    Promised by ``feed_build_newer`` ("only when it ranks above the installed").
    """
    assert up.feed_build_newer(a, ca, a, ca) is False
    assert not (up.feed_build_newer(a, ca, b, cb) and up.feed_build_newer(b, cb, a, ca))


@given(a=names, b=names, ca=code, cb=code)
def test_feed_orders_by_version_code_first(a: str, b: str, ca: int, cb: int) -> None:
    """A higher versionCode ranks higher whatever the names say.

    Promised by ``feed_build_key`` ("by versionCode, then by name").
    """
    if ca > cb:
        assert up.feed_build_newer(a, ca, b, cb) is True


@given(a=names, b=big_releases, ca=code, cb=code)
def test_feed_upgrade_is_admitted(a: str, b: str, ca: int, cb: int) -> None:
    """A feed build that ranks above the installed 1.0+ build is admitted.

    Promised by ``version_allowed`` and ``feed_build_newer`` sharing one key.
    """
    if up.feed_build_newer(a, ca, b, cb):
        assert up.version_allowed(a, ca, b, cb, feed=True) is True


@given(a=names, b=big_releases, ca=code, cb=code)
def test_feed_older_build_refused(a: str, b: str, ca: int, cb: int) -> None:
    """Once 1.0+ runs, a feed build ranking below it is refused.

    Promised by ``version_allowed`` ("Never older than the installed build").
    """
    assume(up.feed_build_newer(b, cb, a, ca))
    assert up.version_allowed(a, ca, b, cb, feed=True) is False


pre_1_0 = st.one_of(
    st.builds(lambda b, c: f"0.{b}.{c}", num, num),
    st.builds(lambda b, c, n: f"0.{b}.{c}-rc{n}", num, num, st.integers(1, 30)),
)


@given(a=names, b=pre_1_0, ca=code, cb=code, feed=st.booleans())
def test_pre_1_0_installed_allows_any_build_before_1_1(
    a: str, b: str, ca: int, cb: int, feed: bool
) -> None:
    """Below 1.0 any parseable build before 1.1 is allowed regardless of order.

    Promised by ``version_allowed`` ("goes to 1.0.x first").
    """
    before_1_1 = tuple(int(part) for part in a.split(".")[:2]) < (1, 1)
    assert up.version_allowed(a, ca, b, cb, feed=feed) is before_1_1


@given(a=names, b=big_releases, ca=code, cb=code)
def test_release_path_agrees_with_version_not_older(
    a: str, b: str, ca: int, cb: int
) -> None:
    """Without the feed, the 1.0+ verdict is the name-first not-older rule.

    Promised by ``version_allowed`` ("a GitHub release by name first").
    """
    assert up.version_allowed(a, ca, b, cb) is up.version_not_older(a, ca, b, cb)


@given(
    a=st.text(max_size=12),
    b=names,
    ca=code,
    cb=code,
    feed=st.booleans(),
)
def test_unparseable_version_refused(
    a: str, b: str, ca: int, cb: int, feed: bool
) -> None:
    """A name that is not SemVer is never allowed.

    Promised by ``version_allowed`` (``_version_key`` None returns False).
    """
    assume(up._version_key(a) is None)
    assert up.version_allowed(a, ca, b, cb, feed=feed) is False
