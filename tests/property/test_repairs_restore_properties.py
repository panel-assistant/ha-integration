"""Property tests for the restore-interrupted Repair decision.

Covers custom_components/panel_assistant/repairs_restore.py: the per-panel
issue id and the reconcile rules that raise, keep, promote or clear the
"restore interrupted" Repair. The issue registry is replaced by a small
in-memory fake, so no Home Assistant instance is needed.
"""

from types import SimpleNamespace
from unittest.mock import patch

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import repairs_restore as rr
from custom_components.panel_assistant.client import PanelInstallStatus
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.update_coordinator import PanelUpdateSnapshot

from ..patch_bindings import patch_everywhere

_IDS = st.text(min_size=0, max_size=30)
_BOOLS = st.booleans()


class _FakeRegistry:
    def __init__(self, issue):
        self.issue = issue

    def async_get_issue(self, domain, issue_id):
        assert domain == DOMAIN
        return self.issue


class _Run:
    """Run a reconcile against a fake registry and record what it did."""

    def __init__(self, recorded):
        self.created: list[dict] = []
        self.deleted: list[str] = []
        self.registry = _FakeRegistry(recorded)

    def __enter__(self):
        ir = SimpleNamespace(
            async_get=lambda hass: self.registry,
            async_create_issue=lambda hass, domain, issue_id, **kw: self.created.append(
                {"domain": domain, "issue_id": issue_id, **kw}
            ),
            async_delete_issue=lambda hass, domain, issue_id: self.deleted.append(
                issue_id
            ),
            IssueSeverity=SimpleNamespace(WARNING="warning"),
        )
        self._patches = [
            patch.object(rr, "ir", ir),
            patch_everywhere(
                "custom_components.panel_assistant.panel_names.panel_display_name",
                lambda hass, entry: "p",
            ),
        ]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self._patches:
            p.stop()


def _status(interrupted, recovered):
    return PanelInstallStatus(
        running=False,
        component="",
        restore_interrupted=interrupted,
        restore_recovered=recovered,
    )


_RECORDED = st.one_of(
    st.none(),
    st.builds(lambda p: SimpleNamespace(is_persistent=p), _BOOLS),
)


def _reconcile(entry_id, operation, recorded):
    entry = SimpleNamespace(entry_id=entry_id)
    with _Run(recorded) as run:
        rr.async_reconcile_restore_status(None, entry, operation)
    return run


# Pairs that often share a long prefix or suffix, so truncation would collide.
_ID_PAIRS = st.one_of(
    st.tuples(_IDS, _IDS),
    st.builds(lambda a, x, y: (a + x, a + y), _IDS, _IDS, _IDS),
    st.builds(lambda a, x, y: (x + a, y + a), _IDS, _IDS, _IDS),
)


@given(_ID_PAIRS)
def test_issue_id_is_one_per_panel(pair):
    """restore_issue_id: one issue per configured panel (distinct entries differ)."""
    a, b = pair
    assert (rr.restore_issue_id(a) == rr.restore_issue_id(b)) == (a == b)
    assert rr.restore_issue_id(a).startswith(rr.ISSUE_RESTORE_INTERRUPTED)


@given(_IDS, _BOOLS, _RECORDED)
def test_interrupted_report_raises_a_persistent_fixable_issue(
    entry_id, recovered, recorded
):
    """async_reconcile_restore_status: a reported interruption raises the Repair.

    The issue is persistent and fixable, bound to this panel's id and entry.
    """
    run = _reconcile(entry_id, _status(True, recovered), recorded)
    assert run.deleted == []
    (created,) = run.created
    assert created["issue_id"] == rr.restore_issue_id(entry_id)
    assert created["is_persistent"] is True
    assert created["is_fixable"] is True
    assert created["data"] == {"entry_id": entry_id}


@given(_IDS, _RECORDED)
def test_recovered_report_clears_the_issue_whatever_is_recorded(entry_id, recorded):
    """async_reconcile_restore_status: a completed restore clears the Repair."""
    run = _reconcile(entry_id, _status(False, True), recorded)
    assert run.deleted == [rr.restore_issue_id(entry_id)]
    assert run.created == []


@given(_IDS, _BOOLS, _RECORDED)
def test_silent_status_keeps_persistent_and_promotes_pre_upgrade_issue(
    entry_id, use_status, recorded
):
    """async_reconcile_restore_status: no report leaves custody alone.

    With no operation or one that neither reports nor recovers, a recorded
    persistent issue stays untouched, a recorded non-persistent one is
    promoted to a persistent issue, and nothing recorded means nothing is made.
    """
    operation = _status(False, False) if use_status else None
    run = _reconcile(entry_id, operation, recorded)
    assert run.deleted == []
    if recorded is None or recorded.is_persistent:
        assert run.created == []
    else:
        (created,) = run.created
        assert created["is_persistent"] is True
        assert created["issue_id"] == rr.restore_issue_id(entry_id)


@given(_IDS, st.one_of(st.none(), st.builds(_status, _BOOLS, _BOOLS)), _RECORDED)
def test_snapshot_with_error_is_treated_as_no_observation(entry_id, op, recorded):
    """async_reconcile_restore_issue: custody survives an unavailable panel.

    A failed snapshot or a missing one behaves as no operation; a good snapshot
    behaves as its operation.
    """
    entry = SimpleNamespace(entry_id=entry_id)
    for snapshot, expected in (
        (None, None),
        (PanelUpdateSnapshot(operation=op, error="down"), None),
        (PanelUpdateSnapshot(operation=op, error=None), op),
    ):
        with _Run(recorded) as got:
            rr.async_reconcile_restore_issue(None, entry, snapshot)
        want = _reconcile(entry_id, expected, recorded)
        assert (got.created, got.deleted) == (want.created, want.deleted)
