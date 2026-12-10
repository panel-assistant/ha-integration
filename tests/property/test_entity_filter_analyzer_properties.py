"""Property tests for the pure rules in ``panel_assistant.entity_filter_analyzer``.

Covers the whole-id rule, finding identity hashing, the bounded selector pattern
rules, the explicit-id reader, the dynamic-template marker scan and the static set
that a dashboard plan proposes from literal entity ids.
"""

from __future__ import annotations

import re

from hypothesis import example, given
from hypothesis import strategies as st

from custom_components.panel_assistant.entity_filter_analyzer import (
    MAX_ENTITY_ID_LENGTH,
    Finding,
    _build_plan,
    _dynamic,
    _Entity,
    _explicit,
    _pattern,
    _rules,
    _safe_regex,
    _strings,
    finding_id,
    is_entity_id,
    uses_state_selectors,
)

_part = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyz0123456789_", min_size=1, max_size=12
)
entity_ids = st.builds("{}.{}".format, _part, _part)
free_text = st.text(max_size=40)
# Text that is close to an id: mixed case, extra dots, newlines, dashes.
near_ids = st.text(alphabet="aZ09_.-\n :", max_size=30)


def _oracle(value: str) -> bool:
    parts = value.split(".")
    return (
        len(value) <= MAX_ENTITY_ID_LENGTH
        and len(parts) == 2
        and all(
            p and all(c in "abcdefghijklmnopqrstuvwxyz0123456789_" for c in p)
            for p in parts
        )
    )


@given(st.one_of(near_ids, free_text, entity_ids))
def test_is_entity_id_means_exactly_one_dot_between_lowercase_words(value):
    """The whole-id rule accepts only ``domain.object`` of [a-z0-9_] parts.

    Promised by ``is_entity_id``: the panel's whole-id rule at every boundary.
    """
    assert is_entity_id(value) == _oracle(value)


@given(_part, _part)
def test_is_entity_id_enforces_the_length_limit(a, b):
    """An id longer than the maximum is refused even when well formed."""
    long_id = a + "." + b + "x" * MAX_ENTITY_ID_LENGTH
    assert not is_entity_id(long_id)
    assert not is_entity_id(a + "." + b + "\n")


_text_field = st.text(max_size=20)
_findings = st.builds(
    Finding,
    type=_text_field,
    view=_text_field,
    source=_text_field,
    reason=_text_field,
    size=st.none() | st.integers(0, 10**6),
    limit=st.none() | st.integers(0, 10**6),
)


@given(_findings, st.none() | st.integers(0, 10**6), st.none() | st.integers(0, 10**6))
def test_finding_id_ignores_volatile_size_and_limit(finding, size, limit):
    """A finding's id does not change with size or limit.

    Promised by ``finding_id``: identity without volatile size or source revision.
    """
    other = Finding(
        finding.type, finding.view, finding.source, finding.reason, size, limit
    )
    assert finding_id(finding) == finding_id(other)
    assert re.fullmatch(r"[0-9a-f]{64}", finding_id(finding))


@given(_findings)
def test_finding_id_agrees_between_dataclass_and_dict_forms(finding):
    """A stored dict row and the live Finding yield the same identity."""
    row = {
        "type": finding.type,
        "view": finding.view,
        "source": finding.source,
        "reason": finding.reason,
        "size": finding.size,
    }
    assert finding_id(row) == finding_id(finding)


_small = st.builds(
    Finding,
    type=st.text('ab,"', max_size=3),
    view=st.text('ab,"', max_size=3),
    source=st.text('ab,"', max_size=3),
    reason=st.text('ab,"', max_size=3),
)


@given(_small, _small)
def test_finding_id_separates_findings_that_differ_in_an_identity_field(a, b):
    """Findings differing in type, view, source or reason get different ids.

    Field boundaries must not blur, even when a value contains separators.
    """
    key = lambda f: (f.type, f.view, f.source, f.reason)  # noqa: E731
    assert (key(a) == key(b)) == (finding_id(a) == finding_id(b))


@given(
    _findings,
    st.sampled_from(["type", "view", "source", "reason"]),
    st.one_of(st.none(), st.integers()),
)
def test_finding_id_refuses_non_string_identity_fields(finding, field, bad):
    """A row whose identity field is not a string is refused with ValueError."""
    row = {
        "type": finding.type,
        "view": finding.view,
        "source": finding.source,
        "reason": finding.reason,
    }
    row[field] = bad
    try:
        finding_id(row)
    except ValueError:
        return
    raise AssertionError("expected ValueError")


@given(
    entity_ids,
    st.sampled_from(["", "x", "_", "1"]),
    st.sampled_from(["", "x", "_", "1"]),
)
def test_literal_entity_id_pattern_matches_only_itself(target, pre, post):
    """A literal entity id selector matches that id and nothing else.

    Promised by ``_pattern``: whole ids compile to an anchored exact match.
    """
    pattern = _pattern(target)
    assert pattern is not None
    other = pre + target + post
    assert pattern.search(target) is not None
    assert (pattern.search(other) is not None) == (other == target)


_regex_tokens = [
    "a",
    "b",
    ".",
    "*",
    "+",
    "?",
    "[ab]",
    "[a",
    "]",
    "(a)",
    "(",
    ")",
    "a|b",
    "{2}",
    "^",
    "$",
    "\\d",
    "\\.",
    "\\1",
    "\\",
]
_regex_chars = st.lists(st.sampled_from(_regex_tokens), max_size=6).map("".join)


@example("a*b*")
@example("a+b*")
@given(_regex_chars)
def test_regex_selector_accepted_only_if_bounded_subset(source):
    """A /regex/ selector is compiled only when it stays in the bounded subset.

    Promised by ``_safe_regex`` and ``_pattern``: no groups, alternation, counted
    repeats or backreferences, and at most one unbounded quantifier.
    """
    pattern = _pattern("/" + source + "/")
    if pattern is not None:
        assert _safe_regex(source)
        assert not any(c.isdigit() for c in re.findall(r"\\(.)", source))
        stripped = re.sub(r"\\.|\[[^\]]*\]", "", source)
        assert not any(c in stripped for c in "(){}|")
        assert len(re.findall(r"[*+]", stripped)) <= 1
    if not _safe_regex(source):
        assert pattern is None


_markers = ["{{", "{%", "[[[", "${", "hass.states", "states["]
_json = st.recursive(
    st.one_of(free_text, st.integers(), st.none(), st.booleans()),
    lambda kids: (
        st.lists(kids, max_size=3)
        | st.dictionaries(st.text(max_size=5), kids, max_size=3)
    ),
    max_leaves=8,
)


@given(_json, st.sampled_from(_markers), free_text, free_text)
def test_dynamic_finds_a_marker_at_any_depth(value, marker, pre, post):
    """A template marker inside nested lists and dicts makes the value dynamic."""
    text = pre + marker + post
    assert _dynamic(text)
    assert _dynamic([value, {"k": [text]}])
    assert _dynamic({"a": {"b": text}, "c": value})


@given(st.lists(st.text(alphabet="abc.", max_size=10)))
def test_markerless_values_are_not_dynamic(items):
    """Values without any marker are static, at any nesting."""
    assert not _dynamic({"k": items})


@given(_json)
def test_string_and_rule_normalisers_keep_only_well_typed_items(value):
    """``_strings`` yields non-empty strings; ``_rules`` yields only dicts."""
    assert all(isinstance(s, str) and s for s in _strings(value))
    assert all(isinstance(r, dict) for r in _rules(value))


@given(_json)
def test_explicit_ids_are_lowercase_valid_ids(value):
    """Explicit ids read from config are always valid, lowercased entity ids."""
    ids = _explicit(value)
    assert all(is_entity_id(i) and i == i.lower() for i in ids)


@given(st.lists(entity_ids, max_size=6), st.sampled_from(["lower", "upper"]))
def test_explicit_ignores_case_of_the_configured_id(ids, case):
    """An id configured in any case is read as its lowercase form."""
    configured = [i.upper() if case == "upper" else i for i in ids]
    assert _explicit(configured) == set(ids)


@given(st.lists(entity_ids, max_size=8), st.sets(entity_ids, max_size=8))
def test_static_set_is_the_known_subset_of_literal_entities(ids, known_ids):
    """The proposed static set is exactly the configured ids that exist.

    Promised by ``_build_plan``: literal ids intersected with the known entities.
    """
    known = {i: _Entity() for i in known_ids}
    config = {"views": [{"cards": [{"type": "entities", "entities": ids}]}]}
    plan = _build_plan(config, known, frozenset())
    assert plan.static == set(ids) & known_ids
    assert plan.static <= plan.literals


@given(free_text)
def test_state_selector_needs_a_dict_with_the_exact_declaration(text):
    """Non-dict configs never use the state selector, and an empty dashboard none."""
    assert not uses_state_selectors(text)
    assert not uses_state_selectors({"views": [{"cards": []}]})
    selector = {
        "type": "custom:auto-entities",
        "card": {"type": "entities"},
        "filter": {"include": [{"attributes": {"is_volume_muted": True}}]},
    }
    assert uses_state_selectors({"views": [{"cards": [selector]}]})
    other_card = {**selector, "card": {"type": "glance"}}
    assert not uses_state_selectors({"views": [{"cards": [other_card]}]})
    for bad in (1, "true", False):
        broken = {
            **selector,
            "filter": {"include": [{"attributes": {"is_volume_muted": bad}}]},
        }
        assert not uses_state_selectors({"views": [{"cards": [broken]}]})


@given(_json)
def test_rules_keeps_every_string_and_dict_item_of_a_list(value):
    """``_rules`` drops only items that are neither a string nor a dict."""
    items = value if isinstance(value, list) else [value]
    kept = [v for v in items if isinstance(v, (str, dict))]
    assert len(_rules(value)) == len(kept)
