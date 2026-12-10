"""Property tests for ``panel_assistant.entity_filter_document_schema``.

Covers the shape rules for a stored dashboard filter document: the top-level
validator accepts a well-formed document and refuses a wrong dashboard key or a
wrong field type without raising; manual pins, exclusions and entries must agree;
the effective entity set and the finding-derived static set are sorted and follow
their set algebra; calendar dates, durations and finding descriptors are accepted
only in their promised form; and intent snapshots are independent copies. The
validator is pure, so no Home Assistant instance is involved.
"""

from __future__ import annotations

import copy
from datetime import date
from typing import Any

from hypothesis import example, given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import entity_filter_document_schema as schema
from custom_components.panel_assistant.entity_filter_analyzer import finding_id

WHEN = "2026-01-01T00:00:00+00:00"

entity_ids = st.builds(
    "{}.{}".format,
    st.from_regex(r"[a-z0-9_]{1,12}", fullmatch=True),
    st.from_regex(r"[a-z0-9_]{1,12}", fullmatch=True),
)
id_sets = st.sets(entity_ids, max_size=8)
actors = st.text(min_size=1, max_size=20)


def base_doc() -> dict[str, Any]:
    return {
        "dashboard": "d",
        "identity": "i",
        "incarnation": "x",
        "revision": 0,
        "source_revision": 0,
        "audit_generation": 0,
        "report_day": 0,
        "static": [],
        "candidates": [],
        "pins": [],
        "exclusions": [],
        "observed": {},
        "structural": False,
        "analysis_available": True,
        "findings": [],
        "audits": {},
        "seeded": [],
    }


@st.composite
def valid_docs(draw: st.DrawFn) -> dict[str, Any]:
    """A well-formed document with consistent pins, exclusions and entries."""
    ids = draw(st.lists(entity_ids, unique=True, max_size=8))
    doc = base_doc()
    entries = {}
    for entity_id in ids:
        mode = draw(st.sampled_from(["automatic", "pinned", "excluded"]))
        if mode == "pinned":
            doc["pins"].append(entity_id)
        elif mode == "excluded":
            doc["exclusions"].append(entity_id)
        if draw(st.booleans()):
            entries[entity_id] = {"mode": mode, "actor": draw(actors), "at": WHEN}
    doc["manual_entries"] = entries
    doc["static"] = sorted(draw(id_sets))
    doc["observed"] = {
        i: {"last_day": draw(st.integers(0, 10**6))} for i in draw(id_sets)
    }
    doc["edit_revision"] = draw(st.integers(0, schema._MAX_EDIT_REVISION))
    return doc


@settings(max_examples=40)
@given(valid_docs())
def test_well_formed_document_is_valid(doc: dict[str, Any]) -> None:
    """A consistent document is accepted (entity_filter_document_schema._valid)."""
    assert schema._valid(doc, "d") is True


@settings(max_examples=40)
@given(valid_docs(), st.from_regex(r"[a-z0-9_-]{1,20}", fullmatch=True))
def test_dashboard_key_must_match_document(doc: dict[str, Any], other: str) -> None:
    """A document is valid only for the dashboard it names (``_valid``)."""
    assert schema._valid(doc, other) is (other == "d")


@settings(max_examples=40)
@given(
    valid_docs(),
    st.sampled_from(["revision", "source_revision", "audit_generation", "report_day"]),
    st.one_of(
        st.integers(max_value=-1),
        st.booleans(),
        st.floats(allow_nan=True),
        st.none(),
        st.text(max_size=5),
    ),
)
def test_counters_must_be_non_negative_ints(
    doc: dict[str, Any], name: str, bad: Any
) -> None:
    """Counters must be real non-negative integers; booleans do not count

    Promised by (``_valid``).
    """
    doc[name] = bad
    assert schema._valid(doc, "d") is False


@settings(max_examples=40)
@given(valid_docs(), st.data())
def test_pin_exclusion_overlap_is_refused(
    doc: dict[str, Any], data: st.DataObject
) -> None:
    """An entity cannot be both pinned and excluded (``_valid_manual``)."""
    entity_id = data.draw(entity_ids)
    doc["pins"] = sorted({*doc["pins"], entity_id})
    doc["exclusions"] = sorted({*doc["exclusions"], entity_id})
    assert schema._valid_manual(doc) is False


@settings(max_examples=40)
@given(valid_docs(), st.data())
def test_manual_entry_mode_must_match_lists(
    doc: dict[str, Any], data: st.DataObject
) -> None:
    """A manual entry's mode must equal the mode the lists imply (``_valid_manual``)."""
    entity_id = data.draw(entity_ids)
    implied = schema._manual_mode(doc, entity_id)
    mode = data.draw(st.sampled_from(["automatic", "pinned", "excluded"]))
    entries = dict(doc["manual_entries"])
    entries[entity_id] = {"mode": mode, "actor": "a", "at": WHEN}
    doc["manual_entries"] = entries
    assert schema._valid_manual(doc) is (mode == implied)


@settings(max_examples=40)
@given(id_sets, id_sets, id_sets, id_sets)
def test_effective_set_algebra(
    static: set[str], observed: set[str], pins: set[str], exclusions: set[str]
) -> None:
    """The effective set is sorted: static, observed and pins, minus exclusions

    Promised by (``_effective``).
    """
    doc = {
        "static": list(static),
        "observed": {i: {} for i in observed},
        "pins": list(pins),
        "exclusions": list(exclusions),
    }
    result = schema._effective(doc)
    assert result == sorted(result)
    assert set(result) == (static | observed | pins) - exclusions
    assert len(result) == len(set(result))


@settings(max_examples=40)
@given(
    st.dates(min_value=date(1, 1, 1), max_value=date(9999, 12, 31)),
)
def test_calendar_date_accepts_iso_dates(day: date) -> None:
    """Every real date written as YYYY-MM-DD is accepted (``_calendar_date``)."""
    assert schema._calendar_date(day.isoformat()) is True


@settings(max_examples=40)
@given(st.integers(0, 9999), st.integers(0, 99), st.integers(0, 99))
def test_calendar_date_agrees_with_calendar(year: int, month: int, day: int) -> None:
    """A YYYY-MM-DD string is accepted exactly when it names a real date

    Promised by (``_calendar_date``).
    """
    text = f"{year:04d}-{month:02d}-{day:02d}"
    try:
        date(year, month, day)
        real = True
    except ValueError:
        real = False
    assert schema._calendar_date(text) is real


@example("20260101")
@example("2026-W01-1")
@example("2026-001")
@settings(max_examples=40)
@given(st.text(alphabet="0123456789-W", max_size=12))
def test_calendar_date_rejects_other_shapes(text: str) -> None:
    """Only the ten-character YYYY-MM-DD shape can be accepted (``_calendar_date``)."""
    if schema._calendar_date(text):
        assert len(text) == 10 and text[4] == text[7] == "-"


@settings(max_examples=40)
@given(st.one_of(st.integers(), st.floats(), st.booleans(), st.none(), st.text()))
def test_seconds_means_finite_non_negative_number(value: Any) -> None:
    """A duration is a finite, non-negative int or float, never a bool

    Promised by (``_seconds``).
    """
    expected = (
        type(value) in (int, float)
        and value == value
        and abs(value) != float("inf")
        and value >= 0
    )
    assert schema._seconds(value) is expected


@settings(max_examples=40)
@given(
    st.text(max_size=6),
    st.text(max_size=6),
    st.text(max_size=6),
    st.text(max_size=6),
    st.none() | st.integers(),
    st.none() | st.integers(),
)
def test_descriptor_from_valid_row_is_valid(
    kind: str, view: str, source: str, reason: str, size: Any, limit: Any
) -> None:
    """A descriptor built from a row is valid when its types are

    Promised by (``_finding_descriptor``).
    """
    row = dict(
        type=kind, view=view, source=source, reason=reason, size=size, limit=limit
    )
    row["extra"] = "ignored"
    descriptor = schema._finding_descriptor(row)
    assert set(descriptor) == {"type", "view", "source", "reason", "size", "limit"}
    ok = all(v is None or v >= 0 for v in (size, limit))
    assert schema._valid_finding_descriptor(descriptor) is ok
    assert schema._finding_descriptor(descriptor) == descriptor


@settings(max_examples=40)
@given(valid_docs(), entity_ids)
def test_manual_intent_is_an_independent_copy(
    doc: dict[str, Any], entity_id: str
) -> None:
    """The intent snapshot shares no mutable state with the document

    Promised by (``_manual_intent``).
    """
    doc["manual_entries"][entity_id] = {"mode": "automatic", "actor": "a", "at": WHEN}
    doc["inactive_exclusions"] = {
        entity_id: {"reason": "panel_conflict", "source": "s", "at": WHEN}
    }
    before = copy.deepcopy(doc)
    entry, pinned, excluded, inactive = schema._manual_intent(doc, entity_id)
    assert entry == before["manual_entries"][entity_id]
    assert pinned is (entity_id in doc["pins"])
    assert excluded is (entity_id in doc["exclusions"])
    entry["actor"] = "changed"
    inactive["source"] = "changed"
    assert doc == before


@settings(max_examples=40)
@given(valid_docs(), valid_docs(), entity_ids, entity_ids)
def test_conflict_intents_of_valid_documents_validate(
    old_doc: dict[str, Any], new_doc: dict[str, Any], old: str, new: str
) -> None:
    """Intents captured from valid documents form a valid conflict

    Promised by (``_valid_manual_conflict``).
    """
    value = {
        "old": old,
        "new": new,
        "source": schema._conflict_intent(old_doc, old),
        "destination": schema._conflict_intent(new_doc, new),
    }
    assert schema._valid_manual_conflict(value) is (old != new)


@settings(max_examples=40)
@given(
    id_sets, st.dictionaries(st.text(max_size=3), id_sets, max_size=4), st.booleans()
)
def test_finding_static_includes_base_and_active_acceptances(
    base: set[str], accepted: dict[str, set[str]], active: bool
) -> None:
    """The static set is sorted: base ids plus active acceptances only.

    Promised by (``_finding_static``).
    """
    doc: dict[str, Any] = {
        "static": [],
        "static_base": sorted(base),
        "source_hash": "a" * 64,
        "source_revision": 3,
        "finding_acceptances": {
            key: {
                "source_hash": "a" * 64 if active else "b" * 64,
                "source_revision": 3,
                "entities": sorted(ids),
            }
            for key, ids in accepted.items()
        },
    }
    result = schema._finding_static(doc)
    assert result == sorted(set(result))
    expected = set(base)
    if active:
        for ids in accepted.values():
            expected |= ids
    assert set(result) == expected


@settings(max_examples=40)
@given(
    st.text(max_size=5), st.text(max_size=5), st.text(max_size=5), st.text(max_size=5)
)
def test_acceptance_key_must_be_its_finding_id(
    kind: str, view: str, source: str, reason: str
) -> None:
    """An acceptance keyed by anything but its finding's id is refused

    Promised by (``_valid_finding_intent``).
    """
    finding = dict(
        type="broad_selector",
        view=view,
        source=source,
        reason=reason,
        size=None,
        limit=None,
    )
    key = finding_id(finding)
    row = {
        "source_hash": "a" * 64,
        "source_revision": 0,
        "entities": [],
        "actor": "a",
        "at": WHEN,
        "finding": finding,
    }
    doc = base_doc() | {"finding_acceptances": {key: row}}
    assert schema._valid_finding_intent(doc) is True
    wrong = "0" * 64 if key != "0" * 64 else "1" * 64
    doc["finding_acceptances"] = {wrong: row}
    assert schema._valid_finding_intent(doc) is False
