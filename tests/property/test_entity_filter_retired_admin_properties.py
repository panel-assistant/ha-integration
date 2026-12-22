"""Properties of the page projections in ``entity_filter_retired_admin.py``.

Covers ``_list_page`` and ``_archive_page``: paging walks reassemble the whole
catalogue or pin list, the snapshot fence does not depend on the requested
page, the response is flagged read-only and not serving, pins are listed in
sorted order, and only the documented manual-entry fields are exposed.
"""

from __future__ import annotations

import copy
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import entity_filter_retired_admin as admin
from custom_components.panel_assistant.entity_filter_retirement import (
    retired_catalogue_snapshot,
    retired_snapshot,
)

_text = st.text(max_size=12)
_entity_ids = st.from_regex(r"[a-z_]{1,8}\.[a-z0-9_]{1,8}", fullmatch=True)
_rows = st.lists(
    st.fixed_dictionaries({"dashboard": _text, "pins": st.integers(0, 50)}),
    max_size=40,
)
_offsets = st.integers(0, 60)
_limits = st.integers(1, 100)


@st.composite
def _documents(draw: st.DrawFn) -> dict[str, Any]:
    pins = draw(st.lists(_entity_ids, unique=True, max_size=30))
    exclusions = draw(st.lists(_entity_ids, unique=True, max_size=10))
    manual_ids = draw(st.lists(st.sampled_from(pins), unique=True)) if pins else []
    manual = {
        entity_id: {
            "mode": draw(_text),
            "actor": draw(_text),
            "at": draw(_text),
            "secret_extra": draw(_text),
        }
        for entity_id in manual_ids
    }
    document: dict[str, Any] = {
        "dashboard": draw(_text),
        "identity": draw(_text),
        "incarnation": draw(_text),
        "retired_at": draw(_text),
        "pins": pins,
        "exclusions": exclusions,
    }
    if draw(st.booleans()):
        document["edit_revision"] = draw(st.integers(0, 1000))
    if draw(st.booleans()):
        document["manual_entries"] = manual
    return document


def _walk(fetch: Any, limit: int) -> tuple[list[Any], int]:
    """Follow ``next_offset`` from zero and gather every item."""
    items: list[Any] = []
    offset = 0
    pages = 0
    while offset is not None:
        page = fetch({"offset": offset, "limit": limit})
        items.extend(page["items"])
        offset = page["next_offset"]
        pages += 1
        assert pages < 1000
    return items, pages


@given(_rows, _limits)
def test_list_pages_reassemble_the_catalogue(rows: list[dict], limit: int) -> None:
    """Following next_offset yields every catalogue row once, in order.

    Promised by ``_list_page`` through the shared ``_page`` helper: ``total``
    counts all rows and ``next_offset`` is None only after the last row.
    """
    before = copy.deepcopy(rows)
    items, _ = _walk(lambda m: admin._list_page(rows, m)["retired"], limit)
    assert items == rows
    assert rows == before
    assert admin._list_page(rows, {"offset": 0, "limit": limit})["retired"][
        "total"
    ] == len(rows)


@given(_rows, _offsets, _limits, _offsets, _limits)
def test_list_snapshot_fences_the_whole_catalogue(
    rows: list[dict], o1: int, l1: int, o2: int, l2: int
) -> None:
    """The list snapshot is the catalogue fence and ignores the requested page.

    Promised by ``_list_page`` and ``retired_catalogue_snapshot`` ("Fence a safe
    complete catalogue"); the response is read-only and not serving.
    """
    one = admin._list_page(rows, {"offset": o1, "limit": l1})
    two = admin._list_page(rows, {"offset": o2, "limit": l2})
    assert one["snapshot"] == two["snapshot"] == retired_catalogue_snapshot(rows)
    assert one["read_only"] is True
    assert one["serving"] is False


@given(_documents(), st.integers(1, 12))
def test_archive_pins_reassemble_sorted_with_exact_manual_fields(
    document: dict[str, Any], limit: int
) -> None:
    """Pin pages cover the sorted pins and expose only mode, actor and at.

    Promised by ``_archive_page``: pins are sorted, an entry carries a
    ``manual`` block only when the pin has a manual entry, and that block holds
    only the three documented fields. The archive is not modified.
    """
    before = copy.deepcopy(document)
    items, _ = _walk(lambda m: admin._archive_page(document, m)["pins"], limit)
    assert [item["entity_id"] for item in items] == sorted(document["pins"])
    manual = document.get("manual_entries", {})
    for item in items:
        entity_id = item["entity_id"]
        if entity_id in manual:
            assert item["manual"] == {
                key: manual[entity_id][key] for key in ("mode", "actor", "at")
            }
        else:
            assert set(item) == {"entity_id"}
    assert document == before


@given(_documents(), _offsets, _limits, _offsets, _limits)
def test_archive_metadata_and_snapshot_do_not_depend_on_the_page(
    document: dict[str, Any], o1: int, l1: int, o2: int, l2: int
) -> None:
    """Metadata, counts and the snapshot describe the whole archive.

    Promised by ``_archive_page`` and ``retired_snapshot`` ("Fence the whole
    validated archive, independently of a projected page"): ``edit_revision``
    defaults to 0 and counts equal the full pin and exclusion totals.
    """
    one = admin._archive_page(document, {"offset": o1, "limit": l1})
    two = admin._archive_page(document, {"offset": o2, "limit": l2})
    assert one["snapshot"] == two["snapshot"] == retired_snapshot(document)
    assert one["document"] == two["document"]
    meta = one["document"]
    for key in ("dashboard", "identity", "incarnation", "retired_at"):
        assert meta[key] == document[key]
    assert meta["edit_revision"] == document.get("edit_revision", 0)
    assert meta["counts"] == {
        "pins": len(document["pins"]),
        "exclusions": len(document["exclusions"]),
    }
    assert one["pins"]["total"] == len(document["pins"])
    assert one["read_only"] is True
    assert one["serving"] is False
