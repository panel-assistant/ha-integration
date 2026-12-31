"""Property tests for the pure surface of ``panel_assistant.repairs_failure``.

Covers the Repair issue ids (``panel_failure_issue_id``,
``adb_authorization_issue_id``) and their inverse lookup
(``update_failure_entry_id``), the saved-report readers
(``saved_panel_install_reason``, ``saved_typed_update``, ``saved_apk_update``)
and the goal tracking of ``_unresolved_apk_updates`` and ``_matches_failed_app``.
"""

from __future__ import annotations

import re

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.client import (
    LEGACY_HELPER_FAILURE,
    PANEL_INSTALL_FAILURE_REASONS,
)
from custom_components.panel_assistant.issue_ids import (
    ISSUE_ADB_AUTHORIZATION,
    ISSUE_INSTALLER_FAILURE,
    adb_authorization_issue_id,
    panel_failure_issue_id,
)
from custom_components.panel_assistant.saved_updates import (
    _matches_failed_app,
    _unresolved_apk_updates,
    saved_apk_update,
    saved_panel_install_reason,
    saved_typed_update,
    update_failure_entry_id,
)

identities = st.text(max_size=40)
entry_ids = st.text(
    alphabet=st.characters(min_codepoint=48, max_codepoint=122), min_size=1, max_size=26
)
typed_reasons = st.sampled_from(sorted(PANEL_INSTALL_FAILURE_REASONS))
codes = st.integers(min_value=1, max_value=2_000_000_000)
versions = st.from_regex(r"[0-9]{1,2}\.[0-9]{1,2}\.[0-9]{1,2}", fullmatch=True)
junk = st.one_of(
    st.none(), st.integers(), st.text(max_size=8), st.lists(st.integers(), max_size=3)
)


def _goal_event(version: str, code: int, **extra: object) -> dict:
    return {
        "kind": "update",
        "target_version": f"{version} build {code}",
        **extra,
    }


@given(identities, identities)
def test_issue_id_is_stable_hash_of_identity(a: str, b: str) -> None:
    """Issue ids are deterministic, shaped and distinct per identity.

    Promised by ``panel_failure_issue_id``: "Use physical install identity or the
    update entry, not a changeable address".
    """
    first = panel_failure_issue_id(a)
    assert first == panel_failure_issue_id(a)
    assert re.fullmatch(f"{ISSUE_INSTALLER_FAILURE}_[0-9a-f]{{24}}", first)
    if a != b:
        assert first != panel_failure_issue_id(b)


@given(entry_ids, entry_ids)
def test_adb_authorization_id_keeps_entry_attached(a: str, b: str) -> None:
    """The authorization issue id embeds its entry id and is injective in it.

    Promised by ``adb_authorization_issue_id``: "Keep the authorization request
    attached to the configured panel".
    """
    issue = adb_authorization_issue_id(a)
    assert issue == f"{ISSUE_ADB_AUTHORIZATION}_{a}"
    assert (issue == adb_authorization_issue_id(b)) == (a == b)


@given(
    entry_ids,
    st.lists(junk, max_size=4),
    st.sampled_from(["update", "retry_hold"]),
    st.lists(junk, max_size=4),
)
def test_update_failure_entry_id_inverts_issue_id(
    entry_id: str, before: list, kind: str, after: list
) -> None:
    """An update issue id resolves back to the entry whose event produced it.

    Promised by ``update_failure_entry_id``: "Return the entry an update failure
    Repair belongs to"; the id comes from ``panel_failure_issue_id``.
    """
    event = {"kind": kind, "entry_id": entry_id}
    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    assert update_failure_entry_id(issue_id, [*before, event, *after]) == entry_id


@given(entry_ids, entry_ids, st.sampled_from(["update", "retry_hold", "other"]))
def test_update_failure_entry_id_refuses_foreign_events(
    entry_id: str, other: str, kind: str
) -> None:
    """Events of another entry, or of another kind, never claim the issue.

    Promised by ``update_failure_entry_id``: "if it is one".
    """
    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    events = [{"kind": kind, "entry_id": other}]
    expected = entry_id if kind != "other" and other == entry_id else None
    assert update_failure_entry_id(issue_id, events) == expected


@given(st.dictionaries(st.text(max_size=12), junk, max_size=5), junk, junk)
def test_saved_reason_is_known_or_none(
    event: dict, reason: object, key: object
) -> None:
    """A saved panel reason is always a known fixed cause or ``None``.

    Promised by ``saved_panel_install_reason``: "Read a fixed panel cause".
    """
    event = {**event, "install_reason": reason, "translation_key": key}
    result = saved_panel_install_reason(event)
    assert result is None or result in PANEL_INSTALL_FAILURE_REASONS | {
        "helper_failure"
    }


@given(typed_reasons, st.text(max_size=20))
def test_saved_reason_reads_typed_and_legacy_reports(reason: str, host: str) -> None:
    """Typed reasons are kept; an old result line maps to ``helper_failure``.

    Promised by ``saved_panel_install_reason``: "including old reports with only a
    result line".
    """
    assert saved_panel_install_reason({"install_reason": reason}) == reason
    assert (
        saved_panel_install_reason({"install_reason": "helper_failure"})
        == "helper_failure"
    )
    legacy = {
        "translation_key": "update_refused_by_panel",
        "reason": f"{host} refused the update: {LEGACY_HELPER_FAILURE}",
    }
    assert saved_panel_install_reason(legacy) == "helper_failure"
    assert saved_panel_install_reason({**legacy, "translation_key": "x"}) is None
    other = {**legacy, "reason": f"{host} refused the update: {LEGACY_HELPER_FAILURE}!"}
    assert saved_panel_install_reason(other) is None


@given(
    st.lists(
        st.fixed_dictionaries(
            {},
            optional={
                "kind": st.sampled_from(["update", "retry_hold", "other"]),
                "install_reason": st.one_of(typed_reasons, junk),
                "target_version": st.one_of(versions, junk),
                "apk_submission": st.booleans(),
                "app_verified": st.booleans(),
            },
        ),
        max_size=8,
    )
)
def test_saved_updates_are_latest_matching_events(events: list) -> None:
    """The typed/APK finders return the newest qualifying update, else ``None``.

    Promised by ``saved_typed_update`` ("latest concrete APK result") and
    ``saved_apk_update`` ("APK whose submission or saved terminal result requires
    proof"); a typed result also requires proof.
    """
    for finder, qualifies in (
        (
            saved_typed_update,
            lambda e: saved_panel_install_reason(e) is not None,
        ),
        (
            saved_apk_update,
            lambda e: (
                isinstance(e.get("target_version"), str)
                and (
                    e.get("apk_submission") is True
                    or e.get("app_verified") is True
                    or saved_panel_install_reason(e) is not None
                )
            ),
        ),
    ):
        matching = [e for e in events if e.get("kind") == "update" and qualifies(e)]
        found = finder(events)
        if matching:
            assert found is matching[-1]
        else:
            assert found is None


@given(junk)
def test_finders_refuse_non_lists(value: object) -> None:
    """Saved-report readers treat anything but a list as no events.

    Promised by the ``events: object`` parameter of the readers.
    """
    if isinstance(value, list):
        return
    assert saved_typed_update(value) is None
    assert saved_apk_update(value) is None
    assert _unresolved_apk_updates(value) == []


@given(versions, codes)
def test_submission_is_unresolved_until_verified(version: str, code: int) -> None:
    """A submitted APK goal stays unresolved until a verified result settles it.

    Promised by ``_unresolved_apk_updates``: "Track each APK goal until a result
    for that goal settles its outcome".
    """
    submission = _goal_event(version, code, apk_submission=True)
    verified = _goal_event(version, code, app_verified=True)
    assert _unresolved_apk_updates([submission]) == [submission]
    assert _unresolved_apk_updates([submission, verified]) == []
    assert _unresolved_apk_updates([verified, submission]) == [submission]


@given(versions, codes, st.integers(min_value=1, max_value=2_000_000_000))
def test_verified_result_settles_only_its_own_goal(
    version: str, code: int, other_code: int
) -> None:
    """Settling one goal leaves a different build's goal unresolved.

    Promised by ``_unresolved_apk_updates``: goals are keyed by version, build
    code and package.
    """
    if other_code == code:
        return
    submission = _goal_event(version, code, apk_submission=True)
    verified_other = _goal_event(version, other_code, app_verified=True)
    assert _unresolved_apk_updates([submission, verified_other]) == [submission]


@given(
    st.lists(
        st.one_of(
            st.builds(
                lambda v, c, ks: _goal_event(v, c, **dict.fromkeys(ks, True)),
                versions,
                st.integers(min_value=1, max_value=3),
                st.sets(
                    st.sampled_from(
                        ["apk_submission", "app_verified", "apk_refused", "other"]
                    ),
                    max_size=3,
                ),
            ),
            junk,
        ),
        max_size=10,
    )
)
def test_unresolved_is_subset_of_submissions(events: list) -> None:
    """Only events from the input can remain unresolved, one per goal.

    Promised by ``_unresolved_apk_updates``: returns the list of saved update
    events whose goal is still open.
    """
    result = _unresolved_apk_updates(events)
    assert all(any(r is e for e in events) for r in result)
    goals = [r["target_version"] for r in result]
    assert len(goals) == len(set(goals))
    assert not any(r.get("apk_refused") is True for r in result)


@given(versions, codes)
def test_matches_failed_app_exact_build(version: str, code: int) -> None:
    """A panel reporting the failed goal's exact version, build and app matches.

    Promised by ``_matches_failed_app``; without a verified successor a different
    build or package never matches.
    """
    event = _goal_event(version, code)
    assert _matches_failed_app(event, version, code, PACKAGE_ID, False, None)
    assert not _matches_failed_app(event, version, code + 1, PACKAGE_ID, False, None)
    assert not _matches_failed_app(event, version, code, "other.app", False, None)
    assert not _matches_failed_app(event, version, None, PACKAGE_ID, False, None)


@given(versions, codes, st.integers(min_value=1, max_value=1000))
def test_matches_failed_app_successor_needs_higher_code(
    version: str, code: int, step: int
) -> None:
    """A verified successor build above the goal's code counts, a lower one not.

    Promised by ``_matches_failed_app``: ``verified_successor`` admits a newer
    build code than the target.
    """
    event = _goal_event(version, code)
    assert _matches_failed_app(event, "9.9.9x", code + step, PACKAGE_ID, True, None)
    assert not _matches_failed_app(event, "9.9.9x", code, PACKAGE_ID, True, None)
    assert not _matches_failed_app(
        event, "9.9.9x", max(code - step, 0), PACKAGE_ID, True, None
    )


@given(junk)
def test_matches_failed_app_refuses_unlabelled_event(target: object) -> None:
    """An event without a text target version never matches a panel.

    Promised by ``_matches_failed_app``.
    """
    if isinstance(target, str):
        return
    event = {"kind": "update", "target_version": target}
    assert not _matches_failed_app(event, "1.0.0", 1, PACKAGE_ID, True, 1)


@given(versions)
def test_matches_failed_app_needs_a_reported_build(version: str) -> None:
    """A panel reporting no build never matches a goal that has no build either.

    Promised by ``_matches_failed_app``: an old stable receipt "has only a version
    label" and only a signed stable descriptor can supply its build identity.
    """
    event = {"kind": "update", "target_version": version}
    assert not _matches_failed_app(event, version, None, PACKAGE_ID, False, None)
    assert _matches_failed_app(event, version, 7, PACKAGE_ID, False, 7)
    assert not _matches_failed_app(event, version, 7, PACKAGE_ID, False, None)


@given(
    st.lists(
        st.builds(
            lambda v, sub, ver: {
                "kind": "update",
                "target_version": v,
                "apk_submission": sub,
                "app_verified": ver,
                "n": 0,
            },
            versions,
            st.booleans(),
            st.booleans(),
        ),
        max_size=6,
    )
)
def test_saved_apk_update_prefers_the_newest_proof_event(events: list) -> None:
    """With several submissions or verified results, the newest one is returned.

    Promised by ``saved_apk_update``: it finds the APK whose submission or saved
    terminal result requires proof, reading the saved events newest first.
    """
    for index, event in enumerate(events):
        event["n"] = index
    proof = [e for e in events if e["apk_submission"] or e["app_verified"]]
    found = saved_apk_update(events)
    assert found is (proof[-1] if proof else None)
