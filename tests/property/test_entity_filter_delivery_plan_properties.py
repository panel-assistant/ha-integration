"""Property tests for the pure helpers in ``entity_filter_delivery_plan``.

Covers the entity-id list normaliser (``_ids``) and the per-panel membership rule
(``_panel_members``) that the diagnostic planner uses for every dashboard.
"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.entity_filter_delivery_plan import (
    _ids,
    _panel_members,
    _Unavailable,
)

_part = st.text(alphabet="abcdefghij0123456789", min_size=1, max_size=4)
entity_id = st.builds(lambda d, o: f"{d}.{o}", _part, _part)
padding = st.text(alphabet=" \t\n", max_size=2)
raw_id = st.builds(lambda a, e, b: a + e + b, padding, entity_id, padding)
blank = padding
id_list = st.lists(st.one_of(raw_id, blank), max_size=12)
id_set = st.sets(entity_id, max_size=10)
policy = st.fixed_dictionaries(
    {"auto_static": st.booleans(), "auto_runtime": st.booleans()}
)


def _document(pins, static, exclusions, observed):
    return {
        "pins": sorted(pins),
        "static": sorted(static),
        "exclusions": sorted(exclusions),
        "observed": observed,
    }


observed_map = st.dictionaries(
    entity_id,
    st.fixed_dictionaries(
        {}, optional={"unfiltered": st.sampled_from([True, False, None, 1, "yes"])}
    ),
    max_size=8,
)


@given(id_list)
def test_ids_are_sorted_unique_and_stripped(values):
    """_ids returns a sorted, de-duplicated tuple of stripped, non-blank ids.

    Promised by ``_ids`` in entity_filter_delivery_plan.py, which uses the shared
    wire normalisation (strip, drop blanks, sorted set).
    """
    result = _ids(values)
    expected = tuple(sorted({v.strip() for v in values if v.strip()}))
    assert result == expected
    assert list(result) == sorted(set(result))


@given(id_list, st.randoms(use_true_random=False))
def test_ids_ignore_order_and_are_idempotent(values, rnd):
    """_ids does not depend on input order, and re-normalising its output is a no-op.

    Promised by ``_ids`` (a sorted set result) in entity_filter_delivery_plan.py.
    """
    shuffled = list(values)
    rnd.shuffle(shuffled)
    result = _ids(values)
    assert _ids(shuffled) == result
    assert _ids(list(result)) == result


@given(
    id_list,
    st.integers(min_value=0, max_value=12),
    st.one_of(st.integers(), st.none(), st.binary(max_size=3)),
)
def test_ids_refuse_non_string_members(values, position, bad):
    """A list with any non-string member is refused as an invalid snapshot.

    Promised by ``_ids`` in entity_filter_delivery_plan.py.
    """
    mixed = list(values)
    mixed.insert(min(position, len(mixed)), bad)
    with pytest.raises(_Unavailable, match="invalid_snapshot"):
        _ids(mixed)


@given(id_set, st.sampled_from(["tuple", "set", "frozenset", "none", "str"]))
def test_ids_refuse_non_list_containers(values, kind):
    """Only a list is accepted; any other container is an invalid snapshot.

    Promised by ``_ids`` in entity_filter_delivery_plan.py.
    """
    container = {
        "tuple": tuple(values),
        "set": set(values),
        "frozenset": frozenset(values),
        "none": None,
        "str": "light.a",
    }[kind]
    with pytest.raises(_Unavailable, match="invalid_snapshot"):
        _ids(container)


@given(id_list, st.sampled_from(["Light.A", "light", "light.", ".a", "a b.c", "a..b"]))
def test_ids_reject_malformed_entity_ids(values, bad):
    """A malformed entity id is rejected by the shared validation, not passed on.

    Promised by the ``_ids`` comment about shared wire validation in
    entity_filter_delivery_plan.py.
    """
    with pytest.raises(ValueError):
        _ids([*values, bad])


@given(id_set, id_set, id_set, observed_map, policy, st.booleans(), id_set)
def test_panel_members_are_sorted_and_never_contain_exclusions(
    pins, static, exclusions, observed, pol, first, consumed
):
    """Members are a sorted unique tuple and an exclusion always wins.

    Promised by ``_panel_members`` in entity_filter_delivery_plan.py, which removes
    the document's exclusions last.
    """
    doc = _document(pins, static, exclusions, observed)
    result = _panel_members(doc, pol, first=first, consumed=tuple(sorted(consumed)))
    assert list(result) == sorted(set(result))
    assert not set(result) & exclusions


@given(id_set, id_set, id_set, observed_map, st.booleans(), id_set)
def test_panel_members_without_auto_adds_are_pins_only(
    pins, static, exclusions, observed, first, consumed
):
    """With both add preferences off, only pins (minus exclusions) are members.

    Promised by ``_panel_members`` in entity_filter_delivery_plan.py: static and
    runtime entries join only when their add preference is on.
    """
    doc = _document(pins, static, exclusions, observed)
    pol = {"auto_static": False, "auto_runtime": False}
    result = _panel_members(doc, pol, first=first, consumed=tuple(sorted(consumed)))
    assert set(result) == pins - exclusions


@given(id_set, id_set, id_set, observed_map, st.booleans(), id_set)
def test_panel_members_static_pref_adds_static(
    pins, static, exclusions, observed, first, consumed
):
    """Turning on auto_static adds exactly the static entries.

    Promised by ``_panel_members`` in entity_filter_delivery_plan.py.
    """
    doc = _document(pins, static, exclusions, observed)
    pol = {"auto_static": True, "auto_runtime": False}
    result = _panel_members(doc, pol, first=first, consumed=tuple(sorted(consumed)))
    assert set(result) == (pins | static) - exclusions


@given(id_set, id_set, id_set, observed_map, id_set)
def test_panel_members_runtime_source_depends_on_first(
    pins, static, exclusions, observed, consumed
):
    """Runtime adds come from this load's receipt for the first offer, and only
    from observations marked unfiltered otherwise.

    Promised by ``_panel_members`` comments in entity_filter_delivery_plan.py:
    only a qualified runtime observation carries the unfiltered mark.
    """
    doc = _document(pins, static, exclusions, observed)
    pol = {"auto_static": False, "auto_runtime": True}
    marked = {k for k, row in observed.items() if row.get("unfiltered") is True}
    first = _panel_members(doc, pol, first=True, consumed=tuple(sorted(consumed)))
    later = _panel_members(doc, pol, first=False, consumed=tuple(sorted(consumed)))
    assert set(first) == (pins | consumed) - exclusions
    assert set(later) == (pins | marked) - exclusions
