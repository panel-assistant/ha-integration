"""Properties of the per-panel operation reservation in ``panel_operations.py``.

Covers ``claim_panel_operation``, ``release_panel_operation``,
``panel_operation_active`` and ``idle_panel_operation_revision`` against a plain
fake ``hass`` (an object with a ``data`` dict): claims are exclusive per entry,
entries are independent, release frees the entry, and the revision fence changes
whenever an operation starts, even one that has finished again.
"""

from __future__ import annotations

from types import SimpleNamespace

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.panel_operations import (
    claim_panel_operation,
    idle_panel_operation_revision,
    panel_operation_active,
    release_panel_operation,
)

_IDS = st.sampled_from(["a", "b", "c", "01HXYZ", ""])
_OPS = st.lists(st.tuples(st.sampled_from(["claim", "release"]), _IDS), max_size=40)


def _hass():
    return SimpleNamespace(data={}, verify_event_loop_thread=lambda name: None)


@given(_OPS)
def test_reservation_matches_a_simple_model(ops):
    """Claim succeeds only on an idle entry, release frees it, entries are independent.

    Promised by the module docstring ("claims the entry first and gives up when
    another holds it") and the docstrings of claim_panel_operation,
    panel_operation_active and release_panel_operation.
    """
    hass = _hass()
    held: set[str] = set()
    for kind, entry in ops:
        if kind == "claim":
            assert claim_panel_operation(hass, entry) is (entry not in held)
            held.add(entry)
        else:
            release_panel_operation(hass, entry)
            held.discard(entry)
        for probe in ("a", "b", "c", "01HXYZ", ""):
            assert panel_operation_active(hass, probe) is (probe in held)


@given(_OPS)
def test_idle_revision_is_none_exactly_while_held_and_counts_claims(ops):
    """The fence is None while active, else the number of successful claims so far.

    Promised by idle_panel_operation_revision ("Fence a read against operations
    that start even if they finish during it").
    """
    hass = _hass()
    held: set[str] = set()
    claims: dict[str, int] = {}
    for kind, entry in ops:
        if kind == "claim":
            if claim_panel_operation(hass, entry):
                claims[entry] = claims.get(entry, 0) + 1
                held.add(entry)
        else:
            release_panel_operation(hass, entry)
            held.discard(entry)
        for probe in ("a", "b", "c", "01HXYZ", ""):
            expected = None if probe in held else claims.get(probe, 0)
            assert idle_panel_operation_revision(hass, probe) == expected


@given(_IDS, st.integers(min_value=1, max_value=5))
def test_a_finished_operation_still_changes_the_fence(entry, rounds):
    """A claim and release between two idle reads makes the two fences differ.

    Promised by idle_panel_operation_revision: operations that start "even if
    they finish during" the read must be detectable.
    """
    hass = _hass()
    for _ in range(rounds):
        before = idle_panel_operation_revision(hass, entry)
        assert before is not None
        assert claim_panel_operation(hass, entry)
        release_panel_operation(hass, entry)
        assert idle_panel_operation_revision(hass, entry) != before


@given(_IDS, _IDS, st.integers(min_value=0, max_value=4))
def test_refused_claims_and_reads_leave_state_unchanged(entry, other, extra):
    """A refused claim, a release of an unheld entry and the reads change nothing.

    Promised by the module docstring ("gives up when another holds it") and the
    read-only queries; the fence must not move for refusals.
    """
    hass = _hass()
    assert claim_panel_operation(hass, entry)
    for _ in range(extra):
        assert claim_panel_operation(hass, entry) is False
    if other != entry:
        release_panel_operation(hass, other)
    panel_operation_active(hass, other)
    idle_panel_operation_revision(hass, other)
    assert panel_operation_active(hass, entry)
    release_panel_operation(hass, entry)
    assert idle_panel_operation_revision(hass, entry) == 1


@given(_IDS)
def test_queries_on_a_fresh_hass_do_not_create_state(entry):
    """Asking about an unknown panel reports idle revision 0 and stores nothing.

    Promised by panel_operation_active and idle_panel_operation_revision, which
    read through ``.get`` and are plain queries.
    """
    hass = _hass()
    assert panel_operation_active(hass, entry) is False
    assert idle_panel_operation_revision(hass, entry) == 0
    assert hass.data == {}
