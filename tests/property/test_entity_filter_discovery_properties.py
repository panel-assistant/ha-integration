"""Property tests for ``panel_assistant.entity_filter_discovery``.

Covers ``discovery_summary``: the per-observer evidence counts (ids, missing,
outside the effective filter, latest report time), the panel "added" count and
the server block, over arbitrary documents including malformed rows.
"""

from __future__ import annotations

import copy

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.entity_filter_discovery import (
    discovery_summary,
)

ids = st.sampled_from([f"light.e{n}" for n in range(12)])
observers = st.sampled_from(["panel", "browser", "other", None])
stamps = st.one_of(
    st.none(),
    st.integers(0, 5),
    st.sampled_from(["2026-01-01T00:00:00", "2026-06-01T10:00:00", "2026-12-31"]),
)
flags = st.one_of(st.none(), st.booleans(), st.integers(0, 2))
good_row = st.fixed_dictionaries(
    {},
    optional={
        "observer": observers,
        "last_seen": stamps,
        "missing": flags,
    },
)
rows = st.one_of(good_row, st.none(), st.integers(), st.text(max_size=3))
documents = st.fixed_dictionaries(
    {},
    optional={
        "raw_observations": st.fixed_dictionaries(
            {}, optional={"ids": st.dictionaries(ids, rows, max_size=10)}
        ),
        "effective": st.lists(ids, max_size=12),
        "observed": st.dictionaries(
            ids,
            st.fixed_dictionaries({}, optional={"reported": flags}),
            max_size=8,
        ),
        "static": st.lists(ids, max_size=8),
        "analyzed_at": stamps,
    },
)
reads = st.one_of(st.none(), st.fixed_dictionaries({}, optional={"at": stamps}))


def _mine(document: dict, observer: str) -> dict:
    found = document.get("raw_observations", {}).get("ids", {})
    return {
        k: v
        for k, v in found.items()
        if isinstance(v, dict) and v.get("observer") == observer
    }


@given(documents, reads)
def test_counts_are_bounded_by_the_observer_rows(document, read):
    """Missing and outside never exceed ids; panel and browser rows are disjoint.

    Promised by ``discovery_summary``: per-observer evidence counts, where
    missing and outside are subsets of that observer's rows.
    """
    out = discovery_summary(document, read)
    for observer in ("panel", "browser"):
        assert out[observer]["missing"] <= out[observer]["ids"]
        assert out[observer]["outside"] <= out[observer]["ids"]
        assert out[observer]["ids"] == len(_mine(document, observer))
    total = sum(
        isinstance(v, dict)
        for v in document.get("raw_observations", {}).get("ids", {}).values()
    )
    assert out["panel"]["ids"] + out["browser"]["ids"] <= total


@given(documents, reads)
def test_outside_counts_ids_not_in_effective(document, read):
    """Outside is exactly the observer's ids absent from the effective list.

    Promised by ``discovery_summary``: "outside" reports evidence for entities
    the effective filter does not include.
    """
    out = discovery_summary(document, read)
    effective = set(document.get("effective", ()))
    for observer in ("panel", "browser"):
        expected = [k for k in _mine(document, observer) if k not in effective]
        assert out[observer]["outside"] == len(expected)


@given(documents, reads)
def test_missing_counts_only_literal_true(document, read):
    """Only a missing flag of True counts; truthy values such as 1 do not.

    Promised by ``discovery_summary`` (the ``is True`` test on each row).
    """
    out = discovery_summary(document, read)
    for observer in ("panel", "browser"):
        expected = sum(
            r.get("missing") is True for r in _mine(document, observer).values()
        )
        assert out[observer]["missing"] == expected


timed_rows = st.dictionaries(
    ids,
    st.fixed_dictionaries(
        {
            "observer": st.sampled_from(["panel", "browser"]),
            "last_seen": st.one_of(
                st.integers(0, 3), st.sampled_from(["2026-01-01", "2026-06-01"])
            ),
        }
    ),
    min_size=2,
    max_size=10,
)


@given(timed_rows)
def test_last_is_latest_string_timestamp(rows_by_id):
    """Last is the greatest string last_seen of the observer, else None.

    Promised by ``discovery_summary``: non-string timestamps are ignored.
    """
    document = {"raw_observations": {"ids": rows_by_id}}
    out = discovery_summary(document, None)
    for observer in ("panel", "browser"):
        strings = [
            r.get("last_seen")
            for r in _mine(document, observer).values()
            if isinstance(r.get("last_seen"), str)
        ]
        assert out[observer]["last"] == (max(strings) if strings else None)


@given(documents, reads)
def test_added_and_server_block(document, read):
    """Panel added counts reported-True entries; server block echoes inputs.

    Promised by ``discovery_summary``: server read and analysis times and the
    static count come from data already held.
    """
    out = discovery_summary(document, read)
    reported = sum(
        r.get("reported") is True for r in document.get("observed", {}).values()
    )
    assert out["panel"]["added"] == reported
    assert "added" not in out["browser"]
    assert out["server"] == {
        "read_at": (read or {}).get("at"),
        "analyzed_at": document.get("analyzed_at"),
        "static": len(document.get("static", ())),
    }


@given(documents, reads)
def test_summary_is_pure(document, read):
    """The inputs are not modified and repeating the call gives the same answer.

    Promised by the "from data already held" contract of ``discovery_summary``.
    """
    before = copy.deepcopy((document, read))
    first = discovery_summary(document, read)
    assert (document, read) == before
    assert discovery_summary(document, read) == first
