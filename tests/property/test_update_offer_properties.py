"""Property tests for ``panel_assistant.update_offer``.

Covers the build a panel is offered (``UpdateOffer.host_release``): every offer
passes the admission recheck and is a real upgrade, it is the newest eligible
artifact across the signed feed and the authenticated releases, it does not
depend on source order, and a panel that cannot be offered anything gets
nothing. Also covers the admission recheck (``allowed`` and ``async_admit``)
and the derived views of the offer (``label``, ``stable_target``,
``feed_mode``, ``selected_feed_build``, ``adb_artifact``). The coordinators are
plain fakes; the policy, version ordering and feed conversion run for real.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest
from homeassistant.exceptions import HomeAssistantError
from hypothesis import given, settings
from hypothesis import strategies as st
from yarl import URL

from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.build_feed import (
    BuildFeed,
    FeedBuild,
    build_label,
    feed_release_artifact,
)
from custom_components.panel_assistant.client import _version_key
from custom_components.panel_assistant.const import PROTOCOL_MAX, PROTOCOL_MIN
from custom_components.panel_assistant.feed_coordinator import newest_feed_build
from custom_components.panel_assistant.release import (
    InstallDescriptor,
    ReleaseArtifact,
    is_feed_build_tag,
)
from custom_components.panel_assistant.update_offer import UpdateOffer
from custom_components.panel_assistant.update_policy import feed_build_newer

# A small pool so the installed name, equal names and equal codes collide often.
versions = st.sampled_from(
    ["0.9.0", "0.9.0-rc1", "1.0.0-rc1", "1.0.0", "1.0.1", "1.1.0-rc1", "1.1.0"]
)
installed_versions = versions
codes = st.integers(1, 8)
protocols = st.sampled_from([(PROTOCOL_MIN, PROTOCOL_MAX), (None, None), (9, 9)])


def _feed_build(version: str, code: int, protocol=(PROTOCOL_MIN, PROTOCOL_MAX), **kw):
    return FeedBuild(
        version_code=code,
        version_name=version,
        apk_url=URL(f"https://example.invalid/{code}.apk"),
        apk_sha256=f"{code:064x}",
        apk_size=1000,
        commit="0" * 40,
        database_compatibility="1",
        min_sdk=26,
        published="2026-01-01T00:00:00Z",
        package_id=kw.get("package_id", PACKAGE_ID),
        launch_component="x/.Main",
        protocol_min=protocol[0],
        protocol_max=protocol[1],
    )


def _release(version: str, code: int | None, protocol=(PROTOCOL_MIN, PROTOCOL_MAX)):
    descriptor = None
    if code is not None:
        descriptor = InstallDescriptor(
            schema="s",
            release_tag=f"v{version}",
            version_name=version,
            version_code=code,
            apk_name="a.apk",
            apk_size=1,
            apk_sha256="0" * 64,
            package_id=PACKAGE_ID,
            signer_certificate_sha256="0" * 64,
            min_sdk=26,
            supported_abis=("arm64-v8a",),
            database_compatibility="1",
            launch_component="x/.Main",
        )
    return ReleaseArtifact(
        tag=f"v{version}",
        version=version,
        apk_name="a.apk",
        apk_url="https://example.invalid/a.apk",
        sha256="0" * 64,
        descriptor=descriptor,
        protocol_min=protocol[0],
        protocol_max=protocol[1],
    )


class _Release:
    def __init__(self, artifacts):
        self._artifacts = tuple(artifacts)

    def candidates_for(self, package_id):
        return self._artifacts if package_id == PACKAGE_ID else ()


def _offer(
    version,
    code,
    *,
    builds=(),
    artifacts=(),
    package=PACKAGE_ID,
    feed_ok=True,
    has_feed=True,
    snapshot=True,
    fallback_code=None,
):
    health = SimpleNamespace(version=version, version_code=code, package=package)
    coordinator = SimpleNamespace(
        data=SimpleNamespace(health=health, status=None) if snapshot else None,
        hass=SimpleNamespace(
            data={},
            config_entries=SimpleNamespace(
                async_get_entry=lambda _: SimpleNamespace(data={})
            ),
        ),
    )
    feed = (
        SimpleNamespace(
            last_update_success=feed_ok, data=BuildFeed("dev", tuple(builds))
        )
        if has_feed
        else None
    )
    return UpdateOffer(
        "entry", coordinator, feed, _Release(artifacts), lambda: fallback_code
    )


@st.composite
def scenarios(draw):
    version = draw(installed_versions)
    code = draw(st.one_of(st.none(), codes))
    feed_codes = draw(st.lists(codes, max_size=5, unique=True))
    builds = [
        _feed_build(draw(versions), c, draw(protocols), package_id=PACKAGE_ID)
        for c in feed_codes
    ]
    release_versions = draw(st.lists(versions, max_size=6, unique=True))
    artifacts = [
        _release(v, draw(st.one_of(st.none(), codes)), draw(protocols))
        for v in release_versions
    ]
    return version, code, builds, artifacts


def _rank(artifact):
    return (
        _version_key(artifact.version),
        artifact.descriptor.version_code if artifact.descriptor else 0,
    )


@settings(max_examples=80)
@given(scenarios())
def test_offer_is_admitted_and_a_real_upgrade(scenario):
    """An offered build passes the recheck and outranks the installed one.

    Promised by ``UpdateOffer.host_release`` ("newest eligible artifact"), and
    the module docstring: every route installs only what ``allowed`` admits.
    """
    version, code, builds, artifacts = scenario
    offer = _offer(version, code, builds=builds, artifacts=artifacts)
    chosen = offer.host_release()
    if chosen is None:
        return
    assert offer.allowed(chosen)
    if is_feed_build_tag(chosen.tag):
        assert feed_build_newer(
            chosen.version, chosen.descriptor.version_code, version, code
        )
    else:
        same_name_newer_code = (
            chosen.version == version
            and chosen.descriptor is not None
            and code is not None
            and chosen.descriptor.version_code > code
        )
        assert _version_key(chosen.version) > _version_key(version) or (
            same_name_newer_code
        )


@settings(max_examples=80)
@given(scenarios())
def test_offer_is_never_outranked_by_an_eligible_release(scenario):
    """No admitted newer release outranks the offer, so the newest is chosen.

    Promised by ``UpdateOffer.host_release``: "Choose the newest eligible
    artifact across the authenticated sources".
    """
    version, code, builds, artifacts = scenario
    offer = _offer(version, code, builds=builds, artifacts=artifacts)
    chosen = offer.host_release()
    for artifact in artifacts:
        if not offer.allowed(artifact):
            continue
        key = _version_key(artifact.version)
        art_code = artifact.descriptor.version_code if artifact.descriptor else None
        is_upgrade = key > _version_key(version) or (
            artifact.version == version
            and art_code is not None
            and code is not None
            and art_code > code
        )
        if is_upgrade:
            assert chosen is not None
            assert _rank(chosen) >= _rank(artifact)


@settings(max_examples=80)
@given(scenarios())
def test_feed_offer_is_the_feed_order_winner(scenario):
    """A feed offer is the build the feed's own ordering ranks first.

    Promised by the comment in ``host_release`` ("The feed's own order:
    versionCode first") and ``newest_feed_build``, which every offer shares.
    """
    version, code, builds, _ = scenario
    offer = _offer(version, code, builds=builds)
    admitted = [
        b
        for b in builds
        if feed_build_newer(b.version_name, b.version_code, version, code)
        and offer.allowed(feed_release_artifact(b))
    ]
    chosen = offer.host_release()
    expected = newest_feed_build(admitted)
    if expected is None:
        assert chosen is None
    else:
        assert chosen == feed_release_artifact(expected)


@settings(max_examples=100)
@given(scenarios(), st.data())
def test_offer_does_not_depend_on_source_order(scenario, data):
    """Reordering the feed builds and the releases leaves the offer unchanged.

    Promised by ``host_release``: the choice is by rank, not by position.
    """
    version, code, builds, artifacts = scenario
    shuffled_builds = data.draw(st.permutations(builds))
    shuffled_artifacts = data.draw(st.permutations(artifacts))
    base = _offer(version, code, builds=builds, artifacts=artifacts)
    other = _offer(version, code, builds=shuffled_builds, artifacts=shuffled_artifacts)
    assert base.host_release() == other.host_release()


@settings(max_examples=100)
@given(
    scenarios(),
    st.sampled_from(["no_snapshot", "old_app", "other_package", "ancient"]),
)
def test_unofferable_panel_gets_nothing(scenario, reason):
    """No health, an old app, a foreign package or a pre-LAN build gets no offer.

    Promised by ``host_release``: returns None for a panel older than the first
    LAN-update release and "A panel still on the old app is offered nothing".
    """
    version, code, builds, artifacts = scenario
    kwargs = {"builds": builds, "artifacts": artifacts}
    if reason == "no_snapshot":
        offer = _offer(version, code, snapshot=False, **kwargs)
    elif reason == "old_app":
        offer = _offer(version, code, package=None, **kwargs)
    elif reason == "other_package":
        offer = _offer(version, code, package="com.example.other", **kwargs)
    else:
        offer = _offer("0.8.5", code, **kwargs)
    assert offer.host_release() is None
    assert offer.stable_target() is None
    assert offer.feed_mode() is None
    assert offer.adb_artifact() is None


@settings(max_examples=100)
@given(scenarios())
def test_failed_or_absent_feed_never_contributes(scenario):
    """A feed that failed its last refresh, or is absent, is never offered from.

    Promised by ``host_release``: the feed is used only when
    ``last_update_success`` and it carries data.
    """
    version, code, builds, artifacts = scenario
    for kwargs in ({"feed_ok": False}, {"has_feed": False}):
        offer = _offer(version, code, builds=builds, artifacts=artifacts, **kwargs)
        chosen = offer.host_release()
        assert chosen is None or not is_feed_build_tag(chosen.tag)
        assert offer.feed_mode() is None


@settings(max_examples=100)
@given(installed_versions, codes, versions, codes, protocols)
def test_allowed_matches_policy_for_release_artifacts(
    installed, installed_code, version, code, protocol
):
    """A release at or above 1.0 is admitted only when it is not older.

    Promised by ``allowed`` ("prevent a post-1.0 downgrade before delivery") and
    ``version_allowed`` ("Never older than the installed build once it runs 1.0
    or later").
    """
    offer = _offer(installed, installed_code)
    artifact = _release(version, code, protocol)
    if protocol != (PROTOCOL_MIN, PROTOCOL_MAX):
        assert not offer.allowed(artifact)
        return
    if _version_key(installed)[0] >= (1, 0, 0) and (
        _version_key(version) < _version_key(installed)
        or (_version_key(version) == _version_key(installed) and code < installed_code)
    ):
        assert not offer.allowed(artifact)


@given(installed_versions, codes, versions, codes)
def test_nothing_is_allowed_without_health(installed, installed_code, version, code):
    """Without a panel snapshot nothing is admitted, and admission raises.

    Promised by ``allowed`` (returns False for no snapshot) and ``async_admit``
    ("Check this exact candidate against current policy").
    """
    offer = _offer(installed, installed_code, snapshot=False)
    artifact = _release(version, code)
    assert not offer.allowed(artifact)
    with pytest.raises(HomeAssistantError):
        import asyncio

        asyncio.run(offer.async_admit(artifact))


@settings(max_examples=100)
@given(scenarios())
def test_async_admit_agrees_with_allowed(scenario):
    """``async_admit`` refuses exactly the artifacts ``allowed`` refuses.

    Promised by ``async_admit``: raises "update_unavailable" when not allowed.
    """
    import asyncio

    version, code, builds, artifacts = scenario
    offer = _offer(version, code, builds=builds, artifacts=artifacts)
    for artifact in artifacts + [feed_release_artifact(b) for b in builds]:
        if offer.allowed(artifact):
            asyncio.run(offer.async_admit(artifact))
        else:
            with pytest.raises(HomeAssistantError):
                asyncio.run(offer.async_admit(artifact))


@settings(max_examples=80)
@given(scenarios())
def test_views_of_the_offer_agree_with_the_chosen_artifact(scenario):
    """The label, target, feed mode, ADB artifact and feed record follow the offer.

    Promised by the docstrings of ``stable_target``, ``feed_mode``,
    ``adb_artifact`` and ``selected_feed_build``: each derives from the one
    artifact ``host_release`` chose.
    """
    version, code, builds, artifacts = scenario
    offer = _offer(version, code, builds=builds, artifacts=artifacts)
    chosen = offer.host_release()
    target = offer.stable_target()
    if chosen is None:
        assert target is None
        assert offer.feed_mode() is None
        assert offer.adb_artifact() is None
        assert offer.selected_feed_build(None) is None
        return
    assert target.tag == chosen.tag
    assert target.current_version == version
    assert target.target_version == offer.label(chosen)
    assert (offer.feed_mode() is not None) == is_feed_build_tag(chosen.tag)
    assert offer.adb_artifact() == (chosen if chosen.descriptor else None)
    selected = offer.selected_feed_build(chosen)
    if is_feed_build_tag(chosen.tag):
        assert selected is not None
        assert feed_release_artifact(selected) == chosen
    else:
        assert selected is None


@given(installed_versions, codes, versions, codes)
def test_label_tells_same_version_rebuilds_apart(installed, icode, version, code):
    """A feed build, or one named like the installed build, shows its number.

    Promised by ``label``: "Keep same-version rebuilds distinguishable".
    """
    offer = _offer(installed, icode)
    feed_artifact = feed_release_artifact(_feed_build(version, code))
    assert offer.label(feed_artifact) == build_label(version, code)
    same = replace(_release(installed, code))
    assert offer.label(same) == build_label(installed, code)
    other = _release(version, code)
    if version != installed:
        assert offer.label(other) == version


@given(installed_versions, codes, versions, codes)
def test_feed_build_admission_ranks_by_version_code_first(
    installed, installed_code, version, code
):
    """A feed build is admitted from 1.0 on exactly when it is not older by code.

    Promised by ``version_allowed`` ("A signed build feed entry is older or
    newer by versionCode first"), reached through ``allowed`` for a feed tag.
    """
    offer = _offer(installed, installed_code)
    artifact = feed_release_artifact(_feed_build(version, code))
    if _version_key(installed)[0] < (1, 0, 0):
        assert offer.allowed(artifact) == (not version.startswith("1.1."))
    else:
        assert offer.allowed(artifact) == (
            (code, _version_key(version)) >= (installed_code, _version_key(installed))
        )
