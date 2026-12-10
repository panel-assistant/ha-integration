"""Property tests for ``panel_assistant.entity_filter_finding_sets``.

Covers the finding-type to set mapping, card path extraction, the grouping of
finding rows into owner-readable sets with paging, action target validation,
target group selection and the acknowledgement bookkeeping of review actions.
"""

from __future__ import annotations

import copy
import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.entity_filter_finding_sets import (
    CARDS_PAGE,
    FINDING_SETS,
    LEARNED,
    finding_card,
    finding_set,
    finding_sets,
    review_groups,
    target_groups,
    valid_target,
)
from custom_components.panel_assistant.entity_filter_seed_schema import (
    ManualEditError,
    _finding_group,
)

KINDS = st.sampled_from(
    [
        "runtime_coverage",
        "unbounded_selector",
        "broad_selector",
        "broad_area",
        "opaque_expression",
        "template_inline",
        "template_macro",
        "analysis_unavailable",
        "result_limit",
        "something_new",
    ]
)
ANY_KIND = st.one_of(KINDS, st.text(max_size=20))
VIEWS = st.sampled_from(["home", "lights", "ünï"])
SOURCES = st.one_of(
    st.builds(
        lambda v, c, tail: f"views[{v}].cards[{c}]{tail}",
        st.integers(0, 3),
        st.integers(0, 60),
        st.sampled_from(["", ".entity", ".cards[0].x"]),
    ),
    st.sampled_from(["dashboard", "dashboard.x", "views[1].title", ""]),
)
_INDEX = re.compile(r"(?:views|sections|cards)\[\d+\]")
HEX_ID = st.text("0123456789abcdef", min_size=64, max_size=64)


@st.composite
def rows(draw):
    return {
        "id": draw(HEX_ID),
        "type": draw(KINDS),
        "view": draw(VIEWS),
        "source": draw(SOURCES),
        "reason": "r",
        "size": None,
        "limit": None,
        "present": draw(st.booleans()),
        "accepted": draw(st.booleans()),
        "acceptance_stale": draw(st.booleans()),
        "acknowledged": draw(st.booleans()),
    }


ROW_LISTS = st.lists(rows(), max_size=40, unique_by=lambda r: r["id"])


@given(ANY_KIND)
def test_finding_set_is_a_known_set_with_prefix_rules(kind):
    """Every type maps to a listed set or the learned bucket; prefixes decide.

    Promised by ``finding_set`` and the ``FINDING_SETS`` display order.
    """
    key = finding_set(kind)
    assert key in FINDING_SETS or key == LEARNED
    assert key != LEARNED or kind == "runtime_coverage"
    if kind.startswith("broad_"):
        assert key == "broad"
    if kind.startswith("template_"):
        assert key == "template"


@given(SOURCES | st.text(max_size=30))
def test_finding_card_is_longest_index_prefix_and_idempotent(source):
    """A card path is a prefix of the source ending at its last view, section or
    card index, else the first segment; taking it twice changes nothing.

    Promised by the ``finding_card`` docstring.
    """
    card = finding_card(source)
    assert source.startswith(card)
    assert finding_card(card) == card
    if _INDEX.search(source):
        assert card.endswith("]")
        assert not _INDEX.search(source[len(card) :])
    else:
        assert card == source.split(".", 1)[0]


@given(ROW_LISTS)
def test_finding_sets_counts_and_membership(data):
    """Learned findings are only counted; every other listed row sits once in
    exactly one card of its own set, and present rows are the finding count.

    Promised by the ``finding_sets`` module and function docstrings.
    """
    pages = {key: 0 for key in FINDING_SETS}
    out = finding_sets(data, pages)
    assert out["learned"] == sum(
        1 for r in data if r["type"] == "runtime_coverage" and r["present"]
    )
    keys = [s["set"] for s in out["sets"]]
    assert keys == [k for k in FINDING_SETS if k in keys]
    assert len(keys) == len(set(keys))
    for entry in out["sets"]:
        members = [r for r in data if finding_set(r["type"]) == entry["set"]]
        listed = [
            r for r in members if r["present"] or r["accepted"] or r["acceptance_stale"]
        ]
        assert entry["findings"] == sum(1 for r in members if r["present"])
        assert listed
        assert entry["decided"] <= entry["cards_total"]


@given(ROW_LISTS)
def test_cards_hold_each_listed_row_once_when_not_dismissed(data):
    """In a set that is not dismissed every listed row is in exactly one card,
    and a card is one (view, card path).

    Promised by the module docstring ("one row per dashboard card").
    """
    out = finding_sets(data, {k: 0 for k in FINDING_SETS})
    for entry in out["sets"]:
        if entry["dismissed"]:
            continue
        listed = [
            r
            for r in data
            if finding_set(r["type"]) == entry["set"]
            and (r["present"] or r["accepted"] or r["acceptance_stale"])
        ]
        page = entry["cards"]
        if page["next_offset"] is not None:
            continue
        flat = [r["id"] for c in page["items"] for r in c["findings"]]
        assert sorted(flat) == sorted(r["id"] for r in listed)
        pairs = [(c["view"], c["card"]) for c in page["items"]]
        assert len(pairs) == len(set(pairs)) == page["total"] == entry["cards_total"]
        for c in page["items"]:
            for r in c["findings"]:
                assert (r["view"], finding_card(r["source"])) == (c["view"], c["card"])


@given(st.lists(rows(), min_size=0, max_size=40), st.integers(0, 120))
def test_paging_windows_are_bounded_and_chain(data, offset):
    """A page holds at most CARDS_PAGE cards; next_offset is set exactly when
    more remain; sets absent from ``pages`` carry no cards.

    Promised by the ``finding_sets`` docstring.
    """
    wide = [
        dict(r, view=f"v{i}", source=f"cards[{i}]", present=True, type="broad_x")
        for i, r in enumerate(data * 3)
    ]
    out = finding_sets(wide, {"broad": offset})
    for entry in out["sets"]:
        if entry["set"] != "broad":
            assert entry["cards"] is None
            continue
        page = entry["cards"]
        assert len(page["items"]) <= CARDS_PAGE
        assert page["total"] == len(wide) or entry["dismissed"]
        end = offset + CARDS_PAGE
        assert page["next_offset"] == (end if end < page["total"] else None)
    assert all(e["cards"] is None for e in finding_sets(wide)["sets"])


@given(
    st.sampled_from(
        ["dismiss_set", "show_set", "acknowledge", "accept", "restore", "x"]
    ),
    st.one_of(st.none(), HEX_ID, st.text(max_size=70), st.integers()),
    st.one_of(st.none(), st.sampled_from(FINDING_SETS), st.text(max_size=8)),
)
def test_valid_target_names_exactly_one_target(action, finding_id, set_key):
    """A finding action names one 64-hex owner ID and no set; a set action names
    one known set and no ID; anything else is refused.

    Promised by the ``valid_target`` docstring.
    """
    ok = valid_target(action, finding_id, set_key)
    if action in ("dismiss_set", "show_set"):
        assert ok == (finding_id is None and set_key in FINDING_SETS)
    elif action in ("acknowledge", "accept", "restore"):
        assert ok == (
            set_key is None
            and isinstance(finding_id, str)
            and len(finding_id) == 64
            and all(c in "0123456789abcdef" for c in finding_id)
        )
    else:
        assert not ok


@given(
    ROW_LISTS,
    st.sampled_from(["dismiss_set", "show_set"]),
    st.sampled_from(FINDING_SETS),
)
def test_set_target_groups_cover_the_set(data, action, set_key):
    """Dismiss covers each (type, view) group with a present finding in the
    set; Show again covers every group of the set; no group means refusal.

    Promised by the ``target_groups`` docstring.
    """
    members = [r for r in data if finding_set(r["type"]) == set_key]
    chosen = [r for r in members if r["present"] or action == "show_set"]
    expected = {_finding_group(r) for r in chosen}
    if not expected:
        with pytest.raises(ManualEditError):
            target_groups(data, action, None, set_key)
        return
    first, groups = target_groups(data, action, None, set_key)
    assert set(groups) == expected
    assert all(_finding_group(r) == g for g, r in groups.items())
    assert first in groups.values()


@given(ROW_LISTS, st.data())
def test_finding_target_is_that_finding_or_refused(data, draw):
    """A finding action covers exactly the group of the named finding, and an
    unknown ID is refused.

    Promised by the ``target_groups`` docstring.
    """
    ids = {r["id"] for r in data}
    if data:
        row = draw.draw(st.sampled_from(data))
        finding, groups = target_groups(data, "acknowledge", row["id"], None)
        assert finding["id"] == row["id"]
        assert set(groups) == {_finding_group(row)}
    missing = draw.draw(HEX_ID.filter(lambda i: i not in ids))
    with pytest.raises(ManualEditError):
        target_groups(data, "restore", missing, None)


def _candidate():
    return {"seeded": []}


@given(ROW_LISTS.filter(bool), st.sampled_from(["acknowledge", "dismiss_set"]))
def test_acknowledging_is_idempotent(data, action):
    """Acknowledging groups records each once; repeating reports no change and
    leaves the candidate as it was.

    Promised by the ``review_groups`` docstring ("report a change").
    """
    groups = {_finding_group(r): r for r in data}
    cand = _candidate()
    assert review_groups(cand, groups, action, None, "me", "t1") is True
    assert set(cand["finding_acknowledgements"]) == set(groups)
    before = copy.deepcopy(cand)
    assert review_groups(cand, groups, action, None, "other", "t2") is False
    assert cand == before


@given(ROW_LISTS.filter(bool), st.data())
def test_show_again_never_removes_acceptances(data, draw):
    """Show again clears acknowledgements but never undoes an Include all, while
    Restore of one finding removes that finding's acceptance.

    Promised by the ``review_groups`` docstring.
    """
    groups = {_finding_group(r): r for r in data}
    row = draw.draw(st.sampled_from(data))
    cand = _candidate()
    review_groups(cand, groups, "dismiss_set", None, "me", "t")
    cand["finding_acceptances"] = {row["id"]: {"x": 1}}
    review_groups(cand, groups, "show_set", None, "me", "t")
    assert cand["finding_acknowledgements"] == {}
    assert row["id"] in cand["finding_acceptances"]
    review_groups(cand, {_finding_group(row): row}, "restore", row["id"], "me", "t")
    assert row["id"] not in cand["finding_acceptances"]


@given(
    st.sampled_from(
        ["broad_selector", "broad_", "broadcast", "broad", "template_x", "templates"]
    )
)
def test_finding_set_prefix_boundaries(kind):
    """Only the underscore prefixes select the broad and template sets.

    Promised by ``finding_set``.
    """
    expected = (
        "broad"
        if kind.startswith("broad_")
        else "template"
        if kind.startswith("template_")
        else "other"
    )
    assert finding_set(kind) == expected


def test_finding_set_named_types():
    """The named types map to their documented sets.

    Promised by ``finding_set`` and the ``FINDING_SETS`` order.
    """
    assert finding_set("unbounded_selector") == "area_rule"
    assert finding_set("opaque_expression") == "expression"
    assert finding_set("analysis_unavailable") == "dashboard"
    assert finding_set("result_limit") == "dashboard"
    assert finding_set("runtime_coverage") == LEARNED


@given(
    st.sampled_from([1, 49, 50, 51, 100, 101]),
    st.sampled_from([0, 50, 100]),
    st.lists(st.booleans(), min_size=1, max_size=1),
)
def test_paging_next_offset_exact_boundaries(count, offset, _unused):
    """A page that ends exactly at the last card has no next offset.

    Promised by the ``finding_sets`` docstring (at most ``CARDS_PAGE`` per page).
    """
    data = [
        {
            "id": f"{i:064x}",
            "type": "broad_x",
            "view": "v",
            "source": f"cards[{i}]",
            "present": True,
            "acknowledged": False,
        }
        for i in range(count)
    ]
    page = finding_sets(data, {"broad": offset})["sets"][0]["cards"]
    assert page["total"] == count
    assert len(page["items"]) == max(0, min(CARDS_PAGE, count - offset))
    assert page["next_offset"] == (
        offset + CARDS_PAGE if offset + CARDS_PAGE < count else None
    )


@given(st.lists(st.booleans(), max_size=6))
def test_dismissed_means_present_findings_all_acknowledged(acks):
    """A set is dismissed only when it has present findings and all are
    acknowledged; a set listed only by retained decisions is not dismissed.

    Promised by the ``finding_sets`` docstring.
    """
    data = [
        {
            "id": f"{i:064x}",
            "type": "broad_x",
            "view": "v",
            "source": f"cards[{i}]",
            "present": True,
            "acknowledged": a,
        }
        for i, a in enumerate(acks)
    ]
    data.append(
        {
            "id": "f" * 64,
            "type": "broad_x",
            "view": "v",
            "source": "cards[99]",
            "present": False,
            "accepted": True,
            "acknowledged": False,
        }
    )
    entry = finding_sets(data)["sets"][0]
    assert entry["dismissed"] == (bool(acks) and all(acks))
    assert entry["decided"] == 1


@given(HEX_ID, st.sampled_from(["restore"]))
def test_restore_removes_acceptance_and_reports_change(finding_id, action):
    """Restoring a finding that has only an acceptance removes it and reports a
    change; restoring one with no decision reports none.

    Promised by the ``review_groups`` docstring.
    """
    row = {"id": finding_id, "type": "broad_x", "view": "v"}
    groups = {_finding_group(row): row}
    cand = _candidate()
    cand["finding_acceptances"] = {finding_id: {"x": 1}}
    assert review_groups(cand, groups, action, finding_id, "me", "t") is True
    assert finding_id not in cand["finding_acceptances"]
    assert review_groups(cand, groups, action, finding_id, "me", "t") is False
