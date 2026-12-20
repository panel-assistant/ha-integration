"""Property tests for the pure rules in ``panel_assistant.repairs_upgrade``.

Covers the app release a Repair tells the owner to install (stable versus
prerelease integration), the per-entry Repair issue ids, the old-app-id check
on a health read, and the protocol overlap check.
"""

from __future__ import annotations

from unittest.mock import patch

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import repairs_upgrade as ru
from custom_components.panel_assistant.app_identity import (
    LEGACY_PACKAGE_ID,
    PACKAGE_ID,
)
from custom_components.panel_assistant.client import PanelHealth
from custom_components.panel_assistant.const import PROTOCOL_MAX, PROTOCOL_MIN

core = st.builds(
    lambda a, b, c: f"{a}.{b}.{c}",
    st.integers(0, 3),
    st.integers(0, 3),
    st.integers(0, 3),
)
suffix = st.sampled_from(["rc1", "rc2", "beta1", "dev3"])
versions = st.one_of(core, st.builds(lambda c, s: f"{c}-{s}", core, suffix))
entry_ids = st.text(min_size=1, max_size=40)
packages = st.one_of(
    st.none(), st.text(max_size=30), st.sampled_from([PACKAGE_ID, LEGACY_PACKAGE_ID])
)


def _health(package=None, protocol=None) -> PanelHealth:
    return PanelHealth(
        version="1.0.0",
        panel_id="p",
        build="b",
        config_hash="h",
        package=package,
        protocol=protocol,
    )


@given(required=versions, integration=versions)
def test_required_app_version_is_required_or_its_stable_release(
    required: str, integration: str
) -> None:
    """The named app is the required release or its stable part, never other.

    Promised by ``_required_app_version``: only a prerelease of the same release
    points at the prerelease app; everything else names the stable app.
    """
    stable = required.split("-", 1)[0]
    with (
        patch.object(ru, "REQUIRED_APP_VERSION", required),
        patch.object(ru, "INTEGRATION_VERSION", integration),
    ):
        result = ru._required_app_version()
    integration_is_same_line_prerelease = (
        "-" in integration and integration.split("-", 1)[0] == stable
    )
    if integration_is_same_line_prerelease:
        assert result == required
    else:
        assert result == stable
        assert "-" not in result


@given(required=versions, core_version=core)
def test_stable_integration_never_names_a_prerelease_app(
    required: str, core_version: str
) -> None:
    """A stable integration never asks for a prerelease app, which promotion deletes.

    Promised by the ``_required_app_version`` docstring.
    """
    with (
        patch.object(ru, "REQUIRED_APP_VERSION", required),
        patch.object(ru, "INTEGRATION_VERSION", core_version),
    ):
        assert "-" not in ru._required_app_version()


@given(a=entry_ids, b=entry_ids)
def test_issue_ids_are_distinct_per_entry_and_per_repair(a: str, b: str) -> None:
    """Issue ids carry the entry id: two entries, or two Repairs, never share one.

    Promised by ``app_too_old_issue_id`` and ``old_app_issue_id`` (one issue per
    entry per Repair, so each can be raised and withdrawn on its own).
    """
    assert (ru.app_too_old_issue_id(a) == ru.app_too_old_issue_id(b)) == (a == b)
    assert (ru.old_app_issue_id(a) == ru.old_app_issue_id(b)) == (a == b)
    assert ru.app_too_old_issue_id(a) != ru.old_app_issue_id(b)
    assert ru.app_too_old_issue_id(a).endswith(a)
    assert ru.old_app_issue_id(a).endswith(a)


@given(package=packages)
def test_runs_old_app_follows_the_reported_package(package: str | None) -> None:
    """A health line runs the old app only if it reports no package or the old id.

    Promised by ``reports_package`` (builds that predate the new id report no
    package and are the old app) and used by ``runs_old_app``.
    """
    expected = package is None or package == LEGACY_PACKAGE_ID
    assert ru.runs_old_app(_health(package=package)) is expected


def test_runs_old_app_is_false_without_a_health_read() -> None:
    """No health read means no claim that the panel runs the old app.

    Promised by ``runs_old_app`` (``health is not None`` guard).
    """
    assert ru.runs_old_app(None) is False


@given(low=st.integers(0, 12), span=st.integers(0, 12))
def test_speaks_this_protocol_means_ranges_share_a_version(low: int, span: int) -> None:
    """A panel speaks our protocol exactly when some version lies in both ranges.

    Promised by ``speaks_this_protocol`` and ``overlaps`` ("shares a version").
    """
    high = low + span
    shared = set(range(low, high + 1)) & set(range(PROTOCOL_MIN, PROTOCOL_MAX + 1))
    assert ru.speaks_this_protocol(_health(protocol=(low, high))) is bool(shared)


def test_absent_protocol_never_speaks_this_protocol() -> None:
    """A health line with no protocol range (protocol 4 or older) does not speak ours.

    Promised by the ``PanelHealth.protocol`` comment and ``speaks_this_protocol``.
    """
    assert ru.speaks_this_protocol(_health(protocol=None)) is False
