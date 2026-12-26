"""Property tests for the pure helpers in ``entity_filter_delivery_plan``.

Covers the entity-id list normaliser (``_ids``).
"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.entity_filter_delivery_plan import (
    _ids,
    _Unavailable,
)

_part = st.text(alphabet="abcdefghij0123456789", min_size=1, max_size=4)
entity_id = st.builds(lambda d, o: f"{d}.{o}", _part, _part)
padding = st.text(alphabet=" \t\n", max_size=2)
raw_id = st.builds(lambda a, e, b: a + e + b, padding, entity_id, padding)
blank = padding
id_list = st.lists(st.one_of(raw_id, blank), max_size=12)
id_set = st.sets(entity_id, max_size=10)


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
