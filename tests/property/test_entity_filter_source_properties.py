"""Properties of ``source_identity`` in ``entity_filter_source.py``.

Covers the bounded semantic hash of a parsed Lovelace source: equal values give
equal identities whatever the dict insertion order or number spelling, different
values give different identities, unsupported values (non-finite or oversized
numbers, non-string keys, cycles, excess depth, lone surrogates, foreign types)
give no identity, and hashing never mutates its input.
"""

from __future__ import annotations

import math

from annotatedyaml.objects import NodeDictClass, NodeListClass, NodeStrClass
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.entity_filter_source import (
    SOURCE_IDENTITY_VERSION,
    SourceIdentity,
    source_identity,
)

_MAX_INTEGER = (1 << 53) - 1

_TEXT = st.text(max_size=12)
_SCALARS = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-_MAX_INTEGER, _MAX_INTEGER),
    st.floats(-1e15, 1e15, allow_nan=False, allow_infinity=False),
    _TEXT,
)
_VALUES = st.recursive(
    _SCALARS,
    lambda children: st.one_of(
        st.lists(children, max_size=4),
        st.dictionaries(_TEXT, children, max_size=4),
    ),
    max_leaves=12,
)


def _canon(value):
    """Model of semantic equality: bool apart from number, key order free."""
    if value is None or isinstance(value, bool):
        return ("lit", value)
    if isinstance(value, (int, float)):
        return ("num", float(value))
    if isinstance(value, str):
        return ("str", value)
    if isinstance(value, list):
        return ("list", tuple(_canon(item) for item in value))
    return ("obj", tuple(sorted((key, _canon(item)) for key, item in value.items())))


def _reordered(value, reverse):
    if isinstance(value, list):
        return [_reordered(item, reverse) for item in value]
    if isinstance(value, dict):
        keys = sorted(value, reverse=reverse)
        return {key: _reordered(value[key], reverse) for key in keys}
    return value


@given(_VALUES)
def test_supported_value_gets_a_versioned_sha256_identity(value):
    """Supported input gives the module version and a 64 hex digit hash."""
    identity = source_identity(value)
    assert isinstance(identity, SourceIdentity)
    assert identity.version == SOURCE_IDENTITY_VERSION
    assert len(identity.hash) == 64
    int(identity.hash, 16)


@given(_VALUES)
def test_identity_ignores_dict_insertion_order(value):
    """Keys hash in sorted order, so insertion order never matters (_Encoder)."""
    assert source_identity(_reordered(value, False)) == source_identity(
        _reordered(value, True)
    )


@given(_VALUES, _VALUES)
def test_identity_equality_matches_semantic_equality(first, second):
    """Equal values share an identity and different values do not (source_identity)."""
    same_identity = source_identity(first) == source_identity(second)
    assert same_identity == (_canon(first) == _canon(second))


@given(st.integers(-_MAX_INTEGER, _MAX_INTEGER))
def test_integer_and_float_spellings_share_an_identity(number):
    """An integral float and the int of equal value are one number (_Encoder.value)."""
    assert source_identity(number) == source_identity(float(number))
    assert source_identity(number) != source_identity(str(number))


def test_negative_zero_is_zero():
    """Negative zero hashes as zero (``0.0 if number == 0`` in _Encoder.value)."""
    assert source_identity(-0.0) == source_identity(0.0) == source_identity(0)


@given(_TEXT)
def test_yaml_node_types_hash_like_plain_types(text):
    """YAML node str, list and dict types hash like their plain forms (_Encoder)."""
    plain = {"k": [text, 1], text: None}
    nodes = NodeDictClass()
    nodes["k"] = NodeListClass([NodeStrClass(text), 1])
    nodes[NodeStrClass(text)] = None
    assert source_identity(nodes) == source_identity(plain)


@given(
    st.one_of(
        st.sampled_from([math.nan, math.inf, -math.inf]),
        st.integers(_MAX_INTEGER + 1, 1 << 80),
        st.integers(-(1 << 80), -_MAX_INTEGER - 1),
        st.floats(1e16, 1e300).filter(float.is_integer),
        st.just(b"bytes"),
        st.just((1, 2)),
        st.just({1, 2}),
        st.just(object()),
        st.just("\ud800"),
    ),
    _VALUES,
    st.integers(0, 3),
)
def test_unsupported_value_anywhere_gives_no_identity(bad, other, where):
    """Unsupported values refuse the whole snapshot, however deeply buried."""
    assert source_identity(bad) is None
    wrapped = [other, {"deep": [bad]}] if where else {"k": [bad, other]}
    assert source_identity(wrapped) is None


@given(
    st.dictionaries(
        st.one_of(st.integers(), st.booleans(), st.none()),
        _SCALARS,
        min_size=1,
        max_size=3,
    )
)
def test_non_string_mapping_keys_are_refused(mapping):
    """Mapping keys must be strings; other key types give no identity (_Encoder)."""
    assert source_identity(mapping) is None


@given(st.integers(1, 5), st.booleans())
def test_cycles_are_refused_but_shared_references_are_not(size, use_dict):
    """A container reaching itself has no identity; reusing one object twice is fine."""
    cyclic = {"a": 1} if use_dict else [1]
    if use_dict:
        cyclic["self"] = cyclic
    else:
        cyclic.append(cyclic)
    assert source_identity(cyclic) is None

    shared = [1] * size
    assert source_identity([shared, shared]) == source_identity(
        [list(shared), list(shared)]
    )


@given(st.one_of(st.integers(1, 80), st.sampled_from([63, 64, 65, 66])))
def test_nesting_depth_is_bounded(depth):
    """Containers nested deeper than the depth limit give no identity (_MAX_DEPTH)."""
    value: object = 0
    for _ in range(depth):
        value = [value]
    assert (source_identity(value) is None) == (depth > 64)


_MARKERS = st.text(alphabet="sdnatfo:0123456789", max_size=6)


@given(_MARKERS, st.text(alphabet="s", max_size=4), _MARKERS)
def test_string_boundaries_are_unambiguous(first, second, third):
    """Re-splitting the same characters across strings changes the identity.

    Strings carry their length, so type markers inside text cannot be mistaken
    for structure (_Encoder.string).
    """
    left = [first + second, third]
    right = [first, second + third]
    assert (source_identity(left) == source_identity(right)) == (left == right)
