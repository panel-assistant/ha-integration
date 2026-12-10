"""Property tests for the pure parts of ``device_profiles``.

Covers the outcome-frame builder and the recovery-action planner, which offer
"select Auto" and "roll back" only when the choice would survive central
convergence. The profile library is replaced by a plain fake.
"""

from __future__ import annotations

from typing import Any

from hypothesis import example, given
from hypothesis import strategies as st

from custom_components.panel_assistant.device_profiles import (
    _frame,
    _recovery_actions,
)
from custom_components.panel_assistant.transport_sessions import CommandOutcome

_IDS = st.sampled_from(["generic", "a", "b"])
_REFS = st.builds(lambda i, r: {"id": i, "revision": r}, _IDS, st.sampled_from("12"))
_PROFILES = st.lists(
    st.fixed_dictionaries(
        {
            "ref": _REFS,
            "origin": st.sampled_from(["bundled", "bundled", "supplied", "saved"]),
            "compatible": st.sampled_from([True, True, True, False]),
            "matches_this_device": st.booleans(),
        },
    ),
    max_size=5,
)
_SELECTIONS = st.one_of(
    st.just({"mode": "auto"}),
    _REFS.map(lambda r: {"mode": "pinned", "ref": r}),
    st.just({"mode": "weird"}),
    st.none(),
)


@st.composite
def _catalogs(draw: st.DrawFn) -> dict[str, Any]:
    catalog: dict[str, Any] = {
        "profiles": draw(_PROFILES),
        "selection": draw(_SELECTIONS),
    }
    if draw(st.booleans()):
        catalog["activation"] = {
            "state": draw(st.sampled_from(["active", "pending", "applying"]))
        }
    if draw(st.booleans()):
        catalog["automatic_ref"] = draw(_REFS)
    if draw(st.booleans()):
        catalog["rollback_auto"] = draw(st.booleans())
    if draw(st.booleans()):
        catalog["rollback_ref"] = draw(_REFS)
    return catalog


_DESIRED = st.fixed_dictionaries(
    {},
    optional={
        "assignment": st.fixed_dictionaries(
            {"scope": st.sampled_from(["panel", "type", "other"])}
        ),
        "type_assignment_conflict": st.booleans(),
    },
)


_GENERIC = {"id": "generic", "revision": "1"}
_PINNED_A = {"mode": "pinned", "ref": {"id": "a", "revision": "1"}}
_BUNDLED_GENERIC = {
    "ref": _GENERIC,
    "origin": "bundled",
    "compatible": True,
    "matches_this_device": True,
}


class _Library:
    """Projects every selection to a configured answer and counts the calls."""

    def __init__(self, projected: dict[str, Any]) -> None:
        self._projected = projected
        self.calls = 0

    def desired(self, entry_id: str, catalog: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        return self._projected


_PROJECTED = st.one_of(
    st.just({"state": "unassigned"}),
    st.builds(
        lambda ref, source: {
            "state": "assigned",
            "profile": {"ref": ref},
            "source": source,
        },
        _REFS,
        st.sampled_from(["supplied", "bundled"]),
    ),
)


def _plan(catalog, desired, projected, legacy):
    library = _Library(projected)
    actions = _recovery_actions(
        library,  # type: ignore[arg-type]
        "e1",
        catalog,
        desired,
        legacy_session=legacy,
    )
    return actions, library


@given(_catalogs(), _DESIRED, _PROJECTED, st.booleans())
def test_managed_assignment_offers_no_selection(catalog, desired, projected, legacy):
    """A panel or type assignment (or a type conflict) is managed, nothing offered.

    Promised by ``_recovery_actions``: only selections that survive central
    convergence are offered.
    """
    managed = (
        desired.get("assignment", {}).get("scope") in {"panel", "type"}
        or desired.get("type_assignment_conflict") is True
    )
    actions, library = _plan(catalog, desired, projected, legacy)
    if managed:
        assert actions == {
            "select_auto": False,
            "rollback": False,
            "managed": True,
        }
        assert library.calls == 0


@given(_catalogs(), _DESIRED, _PROJECTED, st.booleans())
@example(
    {
        "profiles": [_BUNDLED_GENERIC],
        "selection": _PINNED_A,
        "activation": {"state": "pending"},
    },
    {},
    {"state": "unassigned"},
    False,
)
def test_pending_or_unknown_selection_offers_nothing(
    catalog, desired, projected, legacy
):
    """An unusable selection or an in-flight activation offers no action.

    Promised by ``_recovery_actions``: the early return before any candidate is
    considered.
    """
    selection = catalog["selection"]
    blocked = (
        not isinstance(selection, dict)
        or selection.get("mode") not in {"auto", "pinned"}
        or catalog.get("activation", {}).get("state") in {"pending", "applying"}
    )
    actions, library = _plan(catalog, desired, projected, legacy)
    if blocked:
        assert not actions["select_auto"] and not actions["rollback"]
        assert library.calls == 0


@given(_catalogs(), _DESIRED, _PROJECTED, st.booleans())
def test_plan_shape_and_no_mutation(catalog, desired, projected, legacy):
    """The plan has the three boolean keys and never alters its inputs.

    Promised by the ``_recovery_actions`` return type; the catalogue is shared
    state read by other callers.
    """
    import copy

    before = copy.deepcopy((catalog, desired))
    actions, _ = _plan(catalog, desired, projected, legacy)
    assert {"select_auto", "rollback", "managed"} <= set(actions)
    assert set(actions) <= {
        "select_auto",
        "rollback",
        "managed",
        "automatic_uncertain",
    }
    assert all(isinstance(v, bool) for v in actions.values())
    assert (catalog, desired) == before


@given(_catalogs(), _DESIRED, _PROJECTED)
def test_no_action_for_current_selection(catalog, desired, projected):
    """Select-Auto is never offered when Auto is already selected.

    Promised by ``_recovery_actions``: a target equal to the selection is skipped.
    """
    actions, _ = _plan(catalog, desired, projected, True)
    if catalog["selection"] == {"mode": "auto"}:
        assert actions["select_auto"] is False


@given(_catalogs(), _DESIRED, _PROJECTED)
@example(
    {"profiles": [_BUNDLED_GENERIC], "selection": _PINNED_A},
    {},
    {"state": "unassigned"},
)
def test_rollback_needs_a_rollback_target(catalog, desired, projected):
    """Rollback is offered only when the catalogue names a rollback target.

    Promised by ``_recovery_actions``: no rollback_ref and no rollback_auto means
    there is nothing to roll back to.
    """
    actions, _ = _plan(catalog, desired, projected, False)
    if not catalog.get("rollback_ref") and catalog.get("rollback_auto") is not True:
        assert actions["rollback"] is False


@given(_catalogs(), _DESIRED, _PROJECTED)
def test_legacy_session_never_consults_the_library(catalog, desired, projected):
    """A legacy session skips the override projection entirely.

    Promised by ``_recovery_actions``: overrides are computed only when
    ``legacy_session`` is false, so no override can mark the panel managed.
    """
    actions, library = _plan(catalog, desired, projected, True)
    assert library.calls == 0
    assert "automatic_uncertain" not in actions


@given(
    st.sampled_from(["applied", "refused", "failed"]),
    st.one_of(st.none(), st.text(max_size=5)),
    st.one_of(st.none(), st.integers(), st.just(0), st.just({})),
    st.one_of(st.none(), st.integers(100, 599)),
)
def test_frame_keeps_exactly_the_present_fields(outcome, code, result, status):
    """The frame always has the outcome and carries each field iff it is not None.

    Promised by ``_frame`` in device_profiles: falsy values such as 0 survive.
    """
    frame = _frame(CommandOutcome(outcome, code, result, status))
    assert frame["outcome"] == outcome
    expected = {"code": code, "result": result, "status": status}
    for key, value in expected.items():
        if value is None:
            assert key not in frame
        else:
            assert frame[key] == value
