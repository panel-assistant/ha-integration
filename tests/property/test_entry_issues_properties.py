"""Properties of the Repair clean-up in ``entry_issues.py``.

Covers ``async_delete_entry_issues`` and ``async_reconcile_issues`` against a
plain fake issue registry: deleting an entry's Repairs touches only that entry's
(and only this integration's), orphan Repairs go while live entries are
restored, and the link refresh keeps each retained Repair's record and is
idempotent.
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from types import SimpleNamespace

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import entry_issues
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.repairs_send import REPORT_ONLY_ISSUES

_IDS = st.sampled_from(["a1b2", "c3d4", "e5f6", "0789"])
_PREFIXES = st.sampled_from(
    ["panel_permissions", "adb_authorization", "permissions_turned_off", "other"]
)
_DOMAINS = st.sampled_from([DOMAIN, "other_domain"])
_DATA = st.one_of(
    st.none(),
    st.just({}),
    st.builds(lambda e: {"entry_id": e}, _IDS),
    st.builds(lambda e: {"entry_id": e}, st.integers()),
)
_KEYS = st.sampled_from(
    [
        "installer_failure",
        "installer_failure_update_panel",
        "installer_failure_other",
        "volume_number_removed",
        "panel_permissions",
        "adb_update_authorization",
        "no_update_route",
        "unrelated_key",
        "cannot_reach_home_assistant",
        None,
    ]
)


def _first3(t):
    return t[:3]


def _issue(**overrides):
    base = {
        "data": None,
        "translation_key": None,
        "is_persistent": False,
        "is_fixable": False,
        "severity": "warning",
        "breaks_in_ha_version": None,
        "issue_domain": None,
        "translation_placeholders": None,
    }
    return SimpleNamespace(**{**base, **overrides})


class _Registry:
    def __init__(self, issues):
        self.issues = dict(issues)


@contextmanager
def _patched(issues, live_entries=(), named=()):
    """Swap the Home Assistant helpers for plain fakes; yield the call log."""
    registry = _Registry(issues)
    log = SimpleNamespace(reports=[], restored=[], created=[])

    def delete(_hass, domain, issue_id):
        registry.issues.pop((domain, issue_id), None)

    def create(_hass, domain, issue_id, **kwargs):
        registry.issues[(domain, issue_id)] = _issue(**kwargs)
        log.created.append(issue_id)

    async def delete_and_report(_hass, issue_id):
        log.reports.append(issue_id)
        registry.issues.pop((DOMAIN, issue_id), None)

    async def by_saved_reports(_hass):
        """Judged by the saved reports, which this fake registry has none of."""

    async def failure_ids(_hass):
        return set(named)

    async def restore(_hass, entry_id):
        log.restored.append(entry_id)

    fake_ir = SimpleNamespace(
        async_get=lambda _hass: registry,
        async_delete_issue=delete,
        async_create_issue=create,
    )
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(
            async_get_entry=lambda eid: object() if eid in live_entries else None
        )
    )
    originals = {
        name: getattr(entry_issues, name)
        for name in (
            "ir",
            "async_delete_ended_failures",
            "async_delete_issue_and_report",
            "async_restore_install_failures",
            "async_update_failure_entry_ids",
            "async_restore_update_failure",
        )
    }
    entry_issues.ir = fake_ir
    entry_issues.async_delete_ended_failures = by_saved_reports
    entry_issues.async_restore_install_failures = by_saved_reports
    entry_issues.async_delete_issue_and_report = delete_and_report
    entry_issues.async_update_failure_entry_ids = failure_ids
    entry_issues.async_restore_update_failure = restore
    try:
        yield hass, registry, log
    finally:
        for name, value in originals.items():
            setattr(entry_issues, name, value)


@given(
    entry_id=_IDS,
    items=st.lists(
        st.tuples(_DOMAINS, _PREFIXES, _IDS, _DATA),
        max_size=12,
        unique_by=_first3,
    ),
)
def test_delete_removes_only_this_entrys_repairs_of_this_integration(entry_id, items):
    """Deleting an entry's Repairs removes those about it and nothing else.

    Promised by the module docstring and ``async_delete_entry_issues``: every
    Repair of this integration about the entry goes (ID ending in the entry ID,
    or data naming it); other entries' and other domains' Repairs stay.
    """
    issues = {
        (domain, f"{prefix}_{suffix}"): _issue(data=data)
        for domain, prefix, suffix, data in items
    }

    def about(domain, issue_id, issue):
        data = issue.data if isinstance(issue.data, dict) else {}
        return domain == DOMAIN and (
            issue_id.endswith(f"_{entry_id}") or data.get("entry_id") == entry_id
        )

    with _patched(issues) as (hass, registry, log):
        before = dict(registry.issues)
        asyncio.run(entry_issues.async_delete_entry_issues(hass, entry_id))
        after = registry.issues
    for key, issue in before.items():
        assert (key not in after) == about(*key, issue)
    # The hashed update failure and its saved report are always cleared too.
    assert log.reports == [panel_failure_issue_id(f"update:{entry_id}")]


@given(
    live=st.sets(_IDS, max_size=4),
    gone=st.sets(_IDS, max_size=4),
    named=st.sets(_IDS, max_size=4),
)
def test_reconcile_clears_orphans_and_restores_live_entries(live, gone, named):
    """Every entry a Repair names is restored if it exists, cleared if not.

    Promised by ``async_reconcile_issues`` ("Clear orphan Repairs"): entries
    named by saved failure reports or by Repair data are checked against the
    configured entries; orphans lose their Repairs and live ones are restored.
    """
    gone = gone - live
    data_named = {
        (DOMAIN, f"other_{eid}"): _issue(data={"entry_id": eid}) for eid in live | gone
    }
    with _patched(data_named, live_entries=live, named=named) as (
        hass,
        registry,
        log,
    ):
        asyncio.run(entry_issues.async_reconcile_issues(hass))
        remaining = registry.issues
    expected_named = named | live | gone
    assert set(log.restored) == {e for e in expected_named if e in live}
    for eid in gone:
        assert (DOMAIN, f"other_{eid}") not in remaining
    for eid in live:
        assert (DOMAIN, f"other_{eid}") in remaining
    # An orphan entry's report is cleared exactly when it is not configured.
    expected_cleared = {
        panel_failure_issue_id(f"update:{e}") for e in expected_named if e not in live
    }
    assert set(log.reports) == expected_cleared


_RETAINED = st.builds(
    lambda key, fixable, placeholders, data, severity: _issue(
        translation_key=key,
        is_persistent=True,
        is_fixable=fixable,
        translation_placeholders=placeholders,
        data=data,
        severity=severity,
    ),
    key=_KEYS,
    fixable=st.booleans(),
    placeholders=st.one_of(
        st.none(), st.dictionaries(st.sampled_from(["name", "a"]), st.text(max_size=5))
    ),
    data=st.one_of(st.none(), st.just({"x": 1})),
    severity=st.sampled_from(["warning", "error", "critical", None]),
)


def _link_names(key):
    """Placeholder names each Repair kind's translation text relies on."""
    if key.startswith("installer_failure"):
        return {"repair_url", "guide_url", "approval_url"}
    return {
        "volume_number_removed": {"automations_url", "scripts_url"},
        "panel_permissions": {"permissions_url"},
        "adb_update_authorization": {"approval_url"},
        "no_update_route": {"recovery_url"},
    }.get(key, set())


@given(
    issues=st.lists(
        st.tuples(_IDS, _RETAINED, st.booleans()), max_size=6, unique_by=lambda t: t[0]
    )
)
def test_refresh_keeps_the_record_and_adds_links_idempotently(issues):
    """The upgrade refresh keeps each retained Repair's record and settles.

    Promised by the comment in ``async_reconcile_issues``: the refresh changes
    presentation without changing the record (key, data, severity, existing
    placeholders), only fixable Repairs with a known key and severity are
    re-created, a report-only Repair gains a flow, and running it twice gives
    the same registry as running it once.
    """
    registry_issues = {}
    for issue_id, issue, persistent in issues:
        issue.is_persistent = persistent
        registry_issues[(DOMAIN, f"p_{issue_id}")] = issue
    originals = {k: v for k, v in registry_issues.items()}
    with _patched(registry_issues) as (hass, registry, log):
        asyncio.run(entry_issues.async_reconcile_issues(hass))
        first = {k: vars(v).copy() for k, v in registry.issues.items()}
        created_first = list(log.created)
        asyncio.run(entry_issues.async_reconcile_issues(hass))
        second = {k: vars(v).copy() for k, v in registry.issues.items()}
        after = dict(registry.issues)
    assert first == second
    assert set(after) == set(originals)
    for key, old in originals.items():
        new = after[key]
        assert new.translation_key == old.translation_key
        assert new.data == old.data
        assert new.severity == old.severity
        assert (key[1] in created_first) == (
            bool(old.is_persistent)
            and old.severity is not None
            and old.translation_key is not None
            and _link_names(old.translation_key) != set()
        )
        if key[1] in created_first:
            assert old.is_persistent and old.translation_key is not None
            assert new.is_persistent is True
            assert new.is_fixable == (
                bool(old.is_fixable) or old.translation_key in REPORT_ONLY_ISSUES
            )
            assert new.translation_placeholders["learn_more_url"].startswith("http")
            for name, value in (old.translation_placeholders or {}).items():
                assert new.translation_placeholders[name] == value
            assert _link_names(old.translation_key) <= set(new.translation_placeholders)
        else:
            assert new is old
