"""Property tests for the pure helpers in ``panel_assistant.entity_filter_admin``.

Covers document id collection, traffic ranking, paging order, page slicing,
registration status and the request validators used by the read and edit commands.
"""

from __future__ import annotations

import pytest
import voluptuous as vol
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.entity_filter_admin import (
    _FIELDS,
    _VOLUME_KEYS,
    _VOLUME_SORTS,
    _document_ids,
    _ordered_ids,
    _ranked_volume,
    _registration,
    _unique_entity_ids,
)
from custom_components.panel_assistant.entity_filter_admin_pages import (
    _LIMIT,
    _OFFSET,
    _page,
)

ids = st.from_regex(r"[a-z]{1,4}\.[a-z0-9_]{1,6}", fullmatch=True)
id_sets = st.sets(ids, max_size=6)


@st.composite
def documents(draw):
    doc = {key: draw(id_sets) for key in _FIELDS}
    if draw(st.booleans()):
        doc["inactive_exclusions"] = {i: {} for i in draw(id_sets)}
    return doc


@st.composite
def volumes(draw):
    entities = {}
    for entity_id in draw(id_sets):
        row = {key: draw(st.integers(0, 50)) for key in _VOLUME_KEYS}
        row["recorded"] = draw(st.booleans())
        entities[entity_id] = row
    return {"available": True, "entities": entities}


@given(documents())
def test_document_ids_is_union_of_all_sets(doc):
    """Every entity a document lists, in any set or dormant exclusions, is returned.

    Promised by the ``_document_ids`` docstring.
    """
    expected = set(doc.get("inactive_exclusions", {}))
    for key in _FIELDS:
        expected |= doc[key]
    assert _document_ids(doc) == expected


@given(
    st.lists(st.integers(), max_size=30),
    st.integers(0, 40),
    st.integers(1, 100),
)
def test_page_slices_and_reports_next_offset(items, offset, limit):
    """A page is the slice at offset; next_offset is set only while items remain.

    Promised by the ``_page`` shape used for paging in ``_project``.
    """
    page = _page(items, offset, limit)
    assert page["items"] == items[offset : offset + limit]
    assert page["total"] == len(items)
    if offset + limit < len(items):
        assert page["next_offset"] == offset + limit
    else:
        assert page["next_offset"] is None


@given(st.lists(st.integers(), max_size=40), st.integers(1, 100))
def test_following_next_offset_visits_every_item_once(items, limit):
    """Following next_offset from zero yields the whole list exactly once, in order.

    Promised by the paging contract of ``_page``.
    """
    seen, offset = [], 0
    while offset is not None:
        page = _page(items, offset, limit)
        seen.extend(page["items"])
        offset = page["next_offset"]
    assert seen == items


@given(volumes())
def test_ranked_volume_ranks_follow_the_docstring(volume):
    """Ranks are shares below a figure; idle or unrecorded entities rank lowest (0).

    Promised by the ``_ranked_volume`` docstring.
    """
    ranked = _ranked_volume(volume)
    assert set(ranked) == set(volume["entities"])
    recorded = [r for r in volume["entities"].values() if r["recorded"]]
    for entity_id, row in ranked.items():
        original = volume["entities"][entity_id]
        for key in _VOLUME_KEYS:
            assert row[key] == original[key]
            rank = row[f"{key}_rank"]
            assert 0 <= rank < 1
            if not original["recorded"] or original[key] == 0:
                assert rank == 0
            else:
                below = sum(1 for r in recorded if r[key] < original[key])
                assert rank == below / len(recorded)


@given(volumes())
def test_ranked_volume_is_monotone_in_the_figure(volume):
    """A larger recorded figure never ranks below a smaller one.

    Promised by the ``_ranked_volume`` docstring (rank is a share below it).
    """
    ranked = _ranked_volume(volume)
    rows = list(ranked.values())
    for key in _VOLUME_KEYS:
        for a in rows:
            for b in rows:
                if a["recorded"] and b["recorded"] and a[key] <= b[key]:
                    assert a[f"{key}_rank"] <= b[f"{key}_rank"]


@given(volumes(), st.booleans())
def test_ranked_volume_without_traffic_is_empty(volume, missing):
    """A missing or unavailable recorder yields no ranked rows.

    Promised by the early return in ``_ranked_volume``.
    """
    volume = None if missing else {**volume, "available": False}
    assert _ranked_volume(volume) == {}


@given(documents(), volumes(), st.booleans())
def test_id_order_is_sorted_permutation_and_reversible(doc, volume, descending):
    """The default order lists every document id once, sorted, or reversed on request.

    Promised by the ``_ordered_ids`` docstring ("by id").
    """
    msg = {"sort": "id", "descending": descending}
    ordered = _ordered_ids(doc, msg, _ranked_volume(volume))
    expected = sorted(_document_ids(doc), reverse=descending)
    assert ordered == expected


@given(
    documents(),
    volumes(),
    st.sampled_from(sorted(_VOLUME_SORTS)),
    st.booleans(),
)
def test_traffic_order_follows_last_day_figure(doc, volume, sort, descending):
    """A traffic sort orders ids by the last-day figure; unrecorded ones sort lowest.

    Promised by the ``_VOLUME_SORTS`` comment and ``_ordered_ids``.
    """
    ranked = _ranked_volume(volume)
    msg = {"sort": sort, "descending": descending}
    ordered = _ordered_ids(doc, msg, ranked)
    assert sorted(ordered) == sorted(_document_ids(doc))
    metric = _VOLUME_SORTS[sort]

    def figure(entity_id):
        row = ranked.get(entity_id)
        return row[metric] if row is not None and row["recorded"] else -1

    figures = [figure(i) for i in ordered]
    assert figures == sorted(figures, reverse=descending)


@given(
    st.sampled_from(["panel", "other"]),
    st.sampled_from(["a", "b"]),
    st.sampled_from(["a", "b"]),
    st.booleans(),
    st.sets(st.sampled_from(["panel", "other"])),
    st.booleans(),
)
def test_registration_title_only_for_registered_route(
    key, doc_identity, row_identity, has_row, retired, has_registry
):
    """A replaced or missing route never lends its title to retained intent.

    Promised by the ``_registration`` docstring.
    """
    document = {"dashboard": key, "identity": doc_identity}
    registry = (
        ({key: {"identity": row_identity, "title": "T"}} if has_row else {})
        if has_registry
        else None
    )
    result = _registration(document, registry, retired)
    if registry is None:
        assert result == {"title": None, "registration_status": "unavailable"}
    elif not has_row:
        assert result == {"title": None, "registration_status": "missing"}
    elif doc_identity != row_identity or key in retired:
        assert result == {"title": None, "registration_status": "replaced"}
    else:
        assert result == {"title": "T", "registration_status": "registered"}


@given(
    st.one_of(
        st.booleans(),
        st.floats(),
        st.text(),
        st.none(),
        st.integers(),
        st.sampled_from([-1, 0, 1, 100, 101]),
    )
)
def test_paging_validators_reject_non_integers_and_out_of_range(value):
    """Offsets are non-negative ints and limits 1..100; bools and floats are refused.

    Promised by the ``_integer``, ``_OFFSET`` and ``_LIMIT`` definitions.
    """
    is_int = type(value) is int
    if is_int and value >= 0:
        assert _OFFSET(value) == value
    else:
        with pytest.raises(vol.Invalid):
            _OFFSET(value)
    if is_int and 1 <= value <= 100:
        assert _LIMIT(value) == value
    else:
        with pytest.raises(vol.Invalid):
            _LIMIT(value)


@given(st.lists(ids, max_size=10))
def test_unique_entity_ids_accepts_only_duplicate_free_lists(values):
    """Bulk edit ids pass unchanged when unique and are refused when repeated.

    Promised by ``_unique_entity_ids`` ("Expected unique entity ids").
    """
    if len(set(values)) == len(values):
        assert _unique_entity_ids(values) == values
    else:
        with pytest.raises(vol.Invalid):
            _unique_entity_ids(values)
