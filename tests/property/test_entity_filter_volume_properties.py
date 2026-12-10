"""Property tests for the recorder state-traffic query in entity_filter_volume.

Covers ``query_volume_rows`` against a real in-memory SQLite database built from
the recorder's own table definitions (compared with a plain Python model), the
chunk-independence of that query, and the cache expiry rule ``_drop_expired``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from homeassistant.components.recorder.db_schema import (
    StateAttributes,
    States,
    StatesMeta,
)
from hypothesis import example, given, settings
from hypothesis import strategies as st
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from custom_components.panel_assistant import entity_filter_volume as volume

_ENGINE = create_engine("sqlite://")
for _table in (States, StateAttributes, StatesMeta):
    _table.__table__.create(_ENGINE)

START_LONG = 1000.0
START_SHORT = 1500.0
_TTL_SECONDS = int(volume.CACHE_TTL.total_seconds())

_text = st.text(
    alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"),
    max_size=12,
)
# Timestamps cluster on the two window edges so boundary handling is exercised.
_ts = st.one_of(
    st.sampled_from(
        [
            START_LONG - 1,
            START_LONG,
            START_LONG + 1,
            START_SHORT - 1,
            START_SHORT,
            START_SHORT + 1,
            2000.0,
        ]
    ),
    st.floats(min_value=0, max_value=3000, allow_nan=False),
)
_attrs = st.lists(st.one_of(st.none(), _text), min_size=0, max_size=4)
_rows = st.lists(
    st.tuples(
        st.integers(min_value=1, max_value=6),  # metadata id
        st.one_of(st.none(), _text),  # state
        _ts,
        st.one_of(st.none(), st.integers(min_value=0, max_value=5)),  # attrs index
    ),
    max_size=25,
)
_requested = st.sets(st.integers(min_value=1, max_value=8), max_size=8)


def _load(session: Session, rows, attrs) -> None:
    for index, shared in enumerate(attrs):
        session.add(StateAttributes(attributes_id=index, shared_attrs=shared))
    for metadata_id, state, ts, attr_index in rows:
        # A row may point at a missing attributes row; the join must tolerate it.
        session.add(
            States(
                metadata_id=metadata_id,
                state=state,
                last_updated_ts=ts,
                attributes_id=attr_index,
            )
        )
    session.flush()


def _model(rows, attrs, requested):
    """Expected figures computed directly from the stated counting rules."""
    out: dict[int, list[int]] = {}
    for metadata_id, state, ts, attr_index in rows:
        if metadata_id not in requested or not ts > START_LONG:
            continue
        shared = (
            attrs[attr_index]
            if attr_index is not None and attr_index < len(attrs)
            else None
        )
        size = len(state or "") + len(shared or "")
        figures = out.setdefault(metadata_id, [0, 0, 0, 0])
        figures[1] += 1
        figures[3] += size
        if ts > START_SHORT:
            figures[0] += 1
            figures[2] += size
    return {mid: tuple(f) for mid, f in out.items()}


def _query(rows, attrs, requested, chunk=None):
    with Session(_ENGINE) as session:
        try:
            _load(session, rows, attrs)
            ids = sorted(requested)
            if chunk is None:
                got = volume.query_volume_rows(session, ids, START_LONG, START_SHORT)
            else:
                got = []
                for i in range(0, len(ids), chunk):
                    got += volume.query_volume_rows(
                        session, ids[i : i + chunk], START_LONG, START_SHORT
                    )
        finally:
            session.rollback()
    return got


@settings(max_examples=100)
@given(rows=_rows, attrs=_attrs, requested=_requested)
@example(  # a row exactly on each window edge, with and without attributes
    rows=[
        (1, "on", START_SHORT, 0),
        (1, "on", START_LONG, 0),
        (1, "x", START_SHORT + 1, None),
        (1, None, START_SHORT + 1, 0),
    ],
    attrs=["{}"],
    requested={1},
)
def test_query_matches_counting_rules(rows, attrs, requested) -> None:
    """Changes are row counts and bytes are state plus attribute lengths per window.

    Promised in the module docstring and ``query_volume_rows``: only requested
    ids, only rows newer than the long start, short figures only for rows newer
    than the short start, missing state or attributes count as zero length.
    """
    got = _query(rows, attrs, requested)
    got_map = {mid: (a, b, c, d) for mid, a, b, c, d in got}
    assert len(got_map) == len(got)  # one row per metadata id
    assert got_map == _model(rows, attrs, requested)


@settings(max_examples=60)
@given(rows=_rows, attrs=_attrs, requested=_requested)
def test_short_window_never_exceeds_long_window(rows, attrs, requested) -> None:
    """The 1 h figures are a subset of the 24 h figures for every entity.

    Promised by the two windows in the module docstring (last hour inside last
    24 hours) and the conditional sums in ``query_volume_rows``.
    """
    for _mid, ch_1h, ch_24h, by_1h, by_24h in _query(rows, attrs, requested):
        assert 0 <= ch_1h <= ch_24h
        assert 0 <= by_1h <= by_24h
        assert ch_24h >= 1


@settings(max_examples=60)
@given(
    rows=_rows,
    attrs=_attrs,
    requested=_requested,
    chunk=st.integers(min_value=1, max_value=4),
)
def test_chunking_does_not_change_the_answer(rows, attrs, requested, chunk) -> None:
    """Querying ids in chunks yields the same rows as one query.

    Promised in the module docstring ("chunked under the recorder's bind-variable
    limit") and used that way by ``_query_volume``.
    """
    whole = sorted(_query(rows, attrs, requested))
    chunked = sorted(_query(rows, attrs, requested, chunk=chunk))
    assert chunked == whole


@settings(max_examples=100)
@given(
    ages=st.dictionaries(
        st.text(min_size=1, max_size=6),
        st.one_of(
            st.sampled_from([_TTL_SECONDS - 1, _TTL_SECONDS, _TTL_SECONDS + 1]),
            st.integers(min_value=0, max_value=2 * _TTL_SECONDS),
        ),
        max_size=10,
    )
)
def test_drop_expired_removes_exactly_the_entries_at_or_past_the_ttl(ages) -> None:
    """Entries older than or equal to CACHE_TTL are dropped, younger ones kept.

    Promised by ``CACHE_TTL`` and the cache description in the module docstring;
    kept entries must be untouched.
    """
    now = datetime(2026, 1, 1, tzinfo=UTC)
    entries = {
        key: volume._Entry(now - timedelta(seconds=age), {"changes_1h": age})
        for key, age in ages.items()
    }
    cache = volume._VolumeCache(entries=dict(entries))
    volume._drop_expired(cache, now)
    ttl = volume.CACHE_TTL.total_seconds()
    assert set(cache.entries) == {k for k, a in ages.items() if a < ttl}
    for key, entry in cache.entries.items():
        assert entry is entries[key]
