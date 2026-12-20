"""Property tests for the pure rules in ``panel_assistant.entity_filter_streamline``.

Covers card discovery in saved configuration (``uses_streamline``), the bounded
YAML parse (``_parse``) with its include discovery and replacement, and the
snapshot isolation of ``StreamlineInputs``.
"""

from __future__ import annotations

import hashlib
import json

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import entity_filter_streamline as sl
from custom_components.panel_assistant.entity_filter_streamline import (
    StreamlineInputs,
    uses_streamline,
)

MARK = "custom:streamline-card"

# Printable text only: YAML itself refuses control and surrogate characters.
_printable = st.characters(categories=("L", "N", "P", "S"))
_decoys = st.sampled_from(
    ["custom:", "custom:other-card", "streamline-card", "custom:streamline", "card"]
)
plain_text = st.one_of(
    _decoys, st.text(_printable, max_size=12).filter(lambda s: MARK not in s)
)
keys = st.one_of(
    _decoys, st.text(_printable, min_size=1, max_size=8).filter(lambda s: MARK not in s)
)
scalars = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-(2**53) + 1, 2**53 - 1),
    st.floats(allow_nan=False, allow_infinity=False),
    plain_text,
)
trees = st.recursive(
    scalars,
    lambda kids: st.one_of(
        st.lists(kids, max_size=4), st.dictionaries(keys, kids, max_size=4)
    ),
    max_leaves=12,
)
mappings = st.dictionaries(keys, trees, max_size=4)


@given(mappings)
def test_config_without_marker_is_not_streamline(config):
    """Configuration with no card type text anywhere is not a Streamline user.

    Promised by ``uses_streamline``: matches the card type anywhere in config.
    """
    assert uses_streamline(config) is False


def _plant(config, path_choice, as_key, pad_a, pad_b):
    """Insert a marker-bearing string into a random container of ``config``."""
    text = pad_a + MARK + pad_b
    containers = []

    def walk(node):
        if isinstance(node, dict):
            containers.append(node)
            for child in list(node.values()):
                walk(child)
        elif isinstance(node, list):
            containers.append(node)
            for child in node:
                walk(child)

    walk(config)
    target = containers[path_choice % len(containers)]
    if isinstance(target, list):
        target.append(text)
    elif as_key:
        target[text] = 1
    else:
        target["planted"] = text
    return config


@given(
    mappings,
    st.integers(0, 50),
    st.booleans(),
    plain_text,
    plain_text,
)
def test_marker_at_any_depth_is_found(config, choice, as_key, pad_a, pad_b):
    """A card type string planted in any key or value, at any depth, is found.

    Promised by ``uses_streamline``: native discovery 'anywhere in saved
    configuration', both in keys and in list or mapping values.
    """
    assert uses_streamline(_plant(config, choice, as_key, pad_a, pad_b)) is True


@given(mappings, st.integers(-(2**20), 2**20))
def test_inputs_snapshot_is_isolated(templates, junk):
    """Caller mutation and consumer mutation never reach the stored snapshot.

    Promised by ``StreamlineInputs``: 'keep nested caller mutation outside the
    captured snapshot' and 'give each analysis its own template tree'.
    """
    expected = json.dumps(templates, sort_keys=True)
    inputs = StreamlineInputs(templates, "id", "loaded")
    templates["added"] = junk
    first = inputs.templates
    assert json.dumps(first, sort_keys=True) == expected
    first["scribble"] = junk
    assert json.dumps(inputs.templates, sort_keys=True) == expected
    assert inputs.templates is not inputs.templates


@given(mappings)
def test_parse_round_trips_json_documents(doc):
    """A JSON document parses to the same tree, with no includes and its digest.

    Promised by ``_parse``: the digest is the sha256 of the raw bytes and a
    plain document yields its tree unchanged.
    """
    raw = json.dumps(doc, ensure_ascii=False).encode("utf-8")
    parsed = sl._parse(raw)
    assert parsed.reason is None
    assert parsed.tree == doc
    assert parsed.includes == ()
    assert parsed.digest == hashlib.sha256(raw).hexdigest()


@given(st.binary(max_size=200))
def test_parse_never_raises_and_always_reports_digest(raw):
    """Arbitrary bytes never escape ``_parse`` as an exception.

    Promised by ``_parse``: every failure becomes a fixed reason string, and
    the digest always covers the raw bytes.
    """
    parsed = sl._parse(raw)
    assert parsed.digest == hashlib.sha256(raw).hexdigest()
    assert isinstance(parsed.reason, str) or parsed.reason is None
    if parsed.reason is not None:
        assert parsed.tree is None


@given(st.integers(2**53, 2**80), st.booleans())
def test_parse_refuses_unsafe_integers(number, negative):
    """Integers beyond 2**53 - 1 are refused rather than silently kept.

    Promised by ``_integer``: magnitude above (1 << 53) - 1 is unsupported.
    """
    value = -number if negative else number
    parsed = sl._parse(f"a: {value}\n".encode())
    assert parsed.reason == "yaml_number_unsupported"
    assert parsed.tree is None


@given(st.integers(-(2**53) + 1, 2**53 - 1))
def test_parse_accepts_safe_integers(number):
    """Integers inside the safe range parse to themselves, in decimal and hex.

    Promised by ``_integer``: only magnitudes above the safe bound are refused.
    Hex is checked for non-negative values only (no signed hex integers).
    """
    assert sl._parse(f"a: {number}\n".encode()).tree == {"a": number}
    if number >= 0:
        assert sl._parse(f"a: 0x{number:x}\n".encode()).tree == {"a": number}


@given(keys, st.lists(st.integers(0, 9), min_size=2, max_size=2))
def test_parse_refuses_duplicate_keys(key, values):
    """A repeated mapping key is refused instead of last-one-wins.

    Promised by ``_mapping``: raises the ``yaml_duplicate_key`` reason.
    """
    key_text = json.dumps(key)
    raw = f"{key_text}: {values[0]}\n{key_text}: {values[1]}\n".encode()
    parsed = sl._parse(raw)
    assert parsed.reason == "yaml_duplicate_key"


@given(
    st.lists(
        st.text("abcdefgh/._-", min_size=1, max_size=8).map(lambda s: "p" + s),
        min_size=1,
        max_size=5,
    )
)
def test_includes_are_found_and_replaced(paths):
    """Each include is reported in order and replaced by its resolved value.

    Promised by ``_parse``/``_replace``: includes are collected for loading
    and then substituted in place; structure and other values are untouched.
    """
    lines = "".join(f"k{i}: !include {p}\n" for i, p in enumerate(paths))
    parsed = sl._parse(lines.encode())
    assert parsed.reason is None
    assert [inc.path for inc in parsed.includes] == paths
    replacements = {inc: {"from": inc.path} for inc in parsed.includes}
    result = sl._replace(parsed.tree, replacements)
    assert result == {f"k{i}": {"from": p} for i, p in enumerate(paths)}
    # the parsed tree is not modified by replacement
    assert all(isinstance(v, sl._Include) for v in parsed.tree.values())


@given(trees)
def test_replace_without_includes_is_identity_copy(tree):
    """Replacing in an include-free tree returns an equal, independent copy.

    Promised by ``_replace``/``_TreeCopy.copy``: output is a rebuilt tree.
    """
    result = sl._replace(tree, {})
    assert result == tree
    if isinstance(tree, (dict, list)):
        assert result is not tree
