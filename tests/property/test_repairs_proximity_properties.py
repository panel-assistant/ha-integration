"""Property tests for ``panel_assistant.repairs_proximity``.

Covers the per-panel issue id, the extraction of the calibration state from a
panel status, and the reconcile rule that raises, keeps or clears the
proximity setup Repair (issue registry calls are replaced by recorders).
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import repairs_proximity as rp
from custom_components.panel_assistant.const import DOMAIN

from ..patch_bindings import patch_everywhere

_ENTRY_IDS = st.text(min_size=1, max_size=40)
_STATES = st.one_of(
    st.sampled_from(
        ["calibration_required", "calibrating", "source_unavailable", "calibrated"]
    ),
    st.text(max_size=20),
)
_JUNK = st.one_of(
    st.none(),
    st.integers(),
    st.floats(allow_nan=False),
    st.booleans(),
    st.lists(st.text(max_size=5), max_size=3),
)


def _status(proximity):
    return SimpleNamespace(proximity=proximity)


@given(_ENTRY_IDS, _ENTRY_IDS)
def test_issue_id_is_unique_per_entry(a, b):
    """Distinct entries get distinct issue ids, equal entries the same id.

    Promised by ``proximity_issue_id``: one issue per configured panel.
    """
    assert (rp.proximity_issue_id(a) == rp.proximity_issue_id(b)) == (a == b)
    assert rp.proximity_issue_id(a).endswith(a)


@given(_STATES, st.dictionaries(st.text(max_size=8), _JUNK, max_size=3))
def test_proximity_state_returns_reported_string(state, extra):
    """A string ``state`` in the proximity component is returned unchanged.

    Promised by ``proximity_state``: the panel's calibration state.
    """
    comp = {**extra, "state": state}
    assert rp.proximity_state(_status(comp)) == state


@given(_JUNK, st.dictionaries(st.text(max_size=8), _JUNK, max_size=3))
def test_proximity_state_is_none_without_a_string_state(junk, extra):
    """No component, no state key or a non-string state gives ``None``.

    Promised by ``proximity_state``: None when the panel reports none.
    """
    assert rp.proximity_state(None) is None
    assert rp.proximity_state(_status(None)) is None
    comp = {k: v for k, v in extra.items() if k != "state"}
    assert rp.proximity_state(_status(comp)) is None
    assert rp.proximity_state(_status({**comp, "state": junk})) is None


def _reconcile(state):
    created: list = []
    deleted: list = []
    entry = SimpleNamespace(entry_id="abc123")
    proximity = None if state is None else {"state": state}
    with (
        patch.object(
            rp.ir,
            "async_create_issue",
            lambda hass, domain, issue_id, **kw: created.append((domain, issue_id, kw)),
        ),
        patch.object(
            rp.ir,
            "async_delete_issue",
            lambda hass, domain, issue_id: deleted.append((domain, issue_id)),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.panel_names.panel_display_name",
            lambda h, e: "P",
        ),
        patch_everywhere(
            "custom_components.panel_assistant.panel_names.sidebar_url", lambda *a: "/x"
        ),
    ):
        rp.async_reconcile_proximity_issue(object(), entry, _status(proximity))
    return created, deleted


@given(st.one_of(st.none(), _STATES))
def test_reconcile_acts_per_state(state):
    """Raise on calibration_required, keep while calibrating or unreadable, else clear.

    Promised by ``async_reconcile_proximity_issue``. Exactly one registry
    call happens except in the keep states, where there is none.
    """
    created, deleted = _reconcile(state)
    issue_id = rp.proximity_issue_id("abc123")
    if state == "calibration_required":
        assert deleted == []
        assert len(created) == 1
        domain, iid, kw = created[0]
        assert (domain, iid) == (DOMAIN, issue_id)
        assert kw["is_fixable"] is False
        assert kw["data"] == {"entry_id": "abc123"}
    elif state in ("calibrating", "source_unavailable"):
        assert created == [] and deleted == []
    else:
        assert created == []
        assert deleted == [(DOMAIN, issue_id)]
