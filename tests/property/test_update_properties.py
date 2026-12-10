"""Property tests for the offer comparison in ``panel_assistant.update``.

Covers ``HaPaneldUpdateEntity.version_is_newer``, the rule Home Assistant uses to
decide whether the panel's update entity shows an update: irreflexivity,
antisymmetry, transitivity, name-first ordering with the build number as a
tie-break, refusal of unparseable names, the WebView-only offer, and the signed
feed build order (versionCode first).
"""

from __future__ import annotations

from types import SimpleNamespace

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.build_feed import (
    build_label,
)
from custom_components.panel_assistant.release import feed_build_tag
from custom_components.panel_assistant.update import (
    WEBVIEW_ONLY_SUFFIX,
    HaPaneldUpdateEntity,
)
from custom_components.panel_assistant.update_policy import feed_build_newer

num = st.integers(0, 30)
names = st.builds(
    lambda a, b, c, rc: f"{a}.{b}.{c}" + ("" if rc is None else f"-rc{rc}"),
    num,
    num,
    num,
    st.one_of(st.none(), st.integers(1, 20)),
)
codes = st.integers(1, 2_000_000)
plain = st.one_of(
    names,
    st.builds(build_label, names, codes),
)


class _Offer:
    """A plain offer: no feed build is selected."""

    def __init__(self, release=None, label=None):
        self._release = release
        self._label = label

    def host_release(self):
        return self._release

    def label(self, _release):
        return self._label


def _newer(latest: str, installed: str, offer=None) -> bool:
    fake = SimpleNamespace(_offer=offer or _Offer())
    return HaPaneldUpdateEntity.version_is_newer(fake, latest, installed)


@given(plain)
def test_a_version_is_never_newer_than_itself(value: str) -> None:
    """No update is offered for the installed label (version_is_newer)."""
    assert not _newer(value, value)


@given(plain, plain)
def test_newer_is_antisymmetric(a: str, b: str) -> None:
    """Two labels are never each newer than the other (version_is_newer)."""
    assert not (_newer(a, b) and _newer(b, a))


@given(plain, plain, plain)
def test_newer_is_transitive(a: str, b: str, c: str) -> None:
    """An offer newer than a newer one is newer than the old one (version_is_newer)."""
    if _newer(a, b) and _newer(b, c):
        assert _newer(a, c)


@given(names, codes, names, codes)
def test_release_name_decides_before_build_number(
    a: str, x: int, b: str, y: int
) -> None:
    """Different names order by name, whatever build numbers they carry.

    version_is_newer: "semantic version first, build number only as a tie-break".
    """
    if a != b:
        assert _newer(build_label(a, x), build_label(b, y)) == _newer(a, b)


@given(names, codes, codes)
def test_same_name_is_ordered_by_build_number(name: str, x: int, y: int) -> None:
    """With equal names, the higher build is newer (version_is_newer docstring)."""
    assert _newer(build_label(name, x), build_label(name, y)) == (x > y)


@given(names, codes)
def test_bare_name_never_beats_same_name_build(name: str, code: int) -> None:
    """Without a build number on both sides the tie-break refuses an offer."""
    assert not _newer(name, build_label(name, code))
    assert not _newer(build_label(name, code), name)


@given(
    st.text(max_size=12).filter(lambda s: parse_name(s) is None),
    names,
)
def test_unparseable_names_are_never_newer(junk: str, good: str) -> None:
    """A name that is not a version never compares as newer either way."""
    assert not _newer(junk, good)
    assert not _newer(good, junk)


def parse_name(value: str):
    from custom_components.panel_assistant.client import _version_key

    return _version_key(value.partition(" build ")[0])


@given(plain, plain)
def test_webview_only_offer_is_newer_only_for_the_same_installed(
    installed: str, other: str
) -> None:
    """A "+ WebView" offer is an update exactly for its own installed version.

    Promised by version_is_newer's WEBVIEW_ONLY_SUFFIX branch.
    """
    offer = installed + WEBVIEW_ONLY_SUFFIX
    assert _newer(offer, installed)
    assert _newer(offer, other) == (other == installed)


@given(names, codes, names, codes)
def test_feed_build_offer_follows_the_feed_order(
    latest: str, latest_code: int, installed: str, installed_code: int
) -> None:
    """A signed feed build offer compares by versionCode first (feed_build_newer).

    version_is_newer: "A signed feed build offer compares in the feed's own
    order instead, versionCode first."
    """
    label = build_label(latest, latest_code)
    release = SimpleNamespace(tag=feed_build_tag(latest_code))
    offer = _Offer(release, label)
    got = _newer(label, build_label(installed, installed_code), offer)
    assert got == feed_build_newer(latest, latest_code, installed, installed_code)
    if latest_code != installed_code:
        assert got == (latest_code > installed_code)
