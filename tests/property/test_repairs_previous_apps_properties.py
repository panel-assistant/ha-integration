"""Property tests for the pure helpers in ``panel_assistant.repairs_previous_apps``.

Covers the left-over app list built from a panel's package answer (which items
count, their order, the label fallback, the protected packages, tolerance of
malformed answers) and the per-panel issue id.
"""

from __future__ import annotations

import copy

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.repairs_previous_apps import (
    ISSUE_REMOVE_PREVIOUS_APPS,
    PROTECTED_PACKAGES,
    _leftovers,
    previous_apps_issue_id,
)

_PKG = st.from_regex(r"[a-z]{1,6}(\.[a-z]{1,6}){1,3}", fullmatch=True)
_JUNK = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.text(max_size=5),
    st.lists(st.integers(), max_size=2),
)
_LABEL = st.one_of(st.text(max_size=8), _JUNK)
_FLAG = st.one_of(st.booleans(), st.just(1), st.just("true"), st.none())


@st.composite
def _items(draw):
    return {
        k: v
        for k, v in {
            "pkg": draw(
                st.one_of(_PKG, st.sampled_from(sorted(PROTECTED_PACKAGES)), _JUNK)
            ),
            "label": draw(_LABEL),
            "previous_setup": draw(_FLAG),
        }.items()
        if draw(st.booleans()) or k == "pkg"
    }


_ENTRY = st.one_of(_items(), _JUNK)


def _eligible(item):
    return (
        isinstance(item, dict)
        and item.get("previous_setup") is True
        and isinstance(item.get("pkg"), str)
        and bool(item["pkg"])
        and item["pkg"] not in PROTECTED_PACKAGES
    )


@given(st.lists(_ENTRY, max_size=8))
def test_leftovers_are_exactly_the_marked_unprotected_apps_in_panel_order(items):
    """Marked, removable apps are listed once each in the panel's order.

    Promised by the ``_leftovers`` docstring: labels of the removable apps the
    panel marks as left over, in its order.
    """
    expected = [
        i["label"] if isinstance(i.get("label"), str) and i["label"] else i["pkg"]
        for i in items
        if _eligible(i)
    ]
    assert _leftovers({"packages": items}) == expected


@given(st.lists(_ENTRY, max_size=8), st.sampled_from(sorted(PROTECTED_PACKAGES)))
def test_protected_packages_are_never_listed(items, protected):
    """A protected package is dropped, and its neighbours are unaffected.

    Promised by ``PROTECTED_PACKAGES`` in repairs_previous_apps ("Never listed,
    whatever a panel reports").
    """
    planted = {"pkg": protected, "label": "zz-protected", "previous_setup": True}
    assert _leftovers({"packages": [planted, *items]}) == _leftovers(
        {"packages": items}
    )


@given(_PKG, st.one_of(st.none(), st.just(""), st.integers(), st.text(min_size=1)))
def test_label_falls_back_to_the_package_name(pkg, label):
    """A missing, empty or non-text label lists the package name instead.

    Promised by ``_leftovers``: only a non-empty string label is used.
    """
    item = {"pkg": pkg, "label": label, "previous_setup": True}
    want = label if isinstance(label, str) and label else pkg
    assert _leftovers({"packages": [item]}) == [want]


@given(
    st.lists(_ENTRY, max_size=6),
    st.one_of(_JUNK, st.dictionaries(st.text(max_size=3), _JUNK, max_size=3)),
)
def test_leftovers_tolerate_malformed_answers_and_do_not_mutate(items, junk):
    """Any answer shape returns a list of text and leaves the answer unchanged.

    Promised by ``_leftovers``: it checks every type and so cannot raise on a
    panel's answer; a non-list ``packages`` value yields nothing.
    """
    answer = {"packages": items}
    before = copy.deepcopy(answer)
    out = _leftovers(answer)
    assert answer == before
    assert all(isinstance(x, str) for x in out)
    if not isinstance(junk, list):
        assert _leftovers({"packages": junk}) == []


@given(_PKG)
def test_only_the_literal_true_marks_a_leftover(pkg):
    """A previous_setup value other than the boolean True lists nothing.

    Promised by ``_leftovers``: the mark is tested with ``is True``.
    """
    for flag in (False, None, 1, "true", [True]):
        item = {"pkg": pkg, "label": "x", "previous_setup": flag}
        assert _leftovers({"packages": [item]}) == []


@given(st.text(max_size=20), st.text(max_size=20))
def test_issue_id_is_prefixed_and_distinct_per_entry(a, b):
    """The issue id starts with the issue key and differs for different entries.

    Promised by ``previous_apps_issue_id``: one offer stays attached to its
    panel's entry.
    """
    ia, ib = previous_apps_issue_id(a), previous_apps_issue_id(b)
    assert ia.startswith(ISSUE_REMOVE_PREVIOUS_APPS)
    assert (ia == ib) == (a == b)


@given(st.lists(st.tuples(_PKG, st.text(min_size=1, max_size=6)), max_size=8))
def test_removable_apps_keep_the_panels_order(pairs):
    """Labels come out in the order the panel listed the apps, unsorted.

    Promised by the ``_leftovers`` docstring: "in its order".
    """
    items = [{"pkg": p, "label": n, "previous_setup": True} for p, n in pairs]
    assert _leftovers({"packages": items}) == [n for _, n in pairs]
