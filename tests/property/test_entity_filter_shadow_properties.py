"""Property tests for the pure surface of ``panel_assistant.entity_filter_shadow``.

Covers ``filter_hash`` (order, duplicate and whitespace independence, the empty
hash for an unfiltered stream, refusal of malformed ids), the ``_Progress``
snapshot (non-negative, bounded timings; ``enter`` clears the request fields),
the paged ``_rows`` reader against a fake panel (full, ordered reassembly and
refusal of inconsistent pages) and the reason mapping of ``async_collect_shadow``.
Home Assistant is replaced by plain fakes.
"""

from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.exceptions import HomeAssistantError
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import entity_filter_shadow as shadow
from custom_components.panel_assistant.entity_filter_shadow import (
    _Progress,
    _rows,
    _Unavailable,
    async_collect_shadow,
    filter_hash,
)

_name = st.text("abcdefghij0123456789_", min_size=1, max_size=8).filter(
    lambda s: not s.startswith("_") and not s.endswith("_") and "__" not in s
)
entity_ids = st.builds(
    lambda d, n: f"{d}.{n}", st.sampled_from(["light", "sensor", "switch"]), _name
)
id_sets = st.sets(entity_ids, max_size=30)
spaces = st.text(" \t\n", max_size=3)


def _run(coro):
    return asyncio.run(coro)


@given(id_sets, st.data())
def test_hash_ignores_order_duplicates_and_padding(ids, data):
    """filter_hash depends only on the set of stripped ids and is 16 hex chars.

    Promised by ``filter_hash``: it sorts the unique stripped ids, so the same
    set sent in any order, repeated or padded gives the same hash.
    """
    base = filter_hash(ids)
    assert re.fullmatch(r"[0-9a-f]{16}", base)
    shuffled = data.draw(st.permutations(list(ids) + list(ids)))
    padded = [data.draw(spaces) + i + data.draw(spaces) for i in shuffled]
    blanks = data.draw(st.lists(spaces, max_size=3))
    assert filter_hash(padded + blanks) == base


@given(st.lists(st.text(max_size=12), max_size=8))
def test_unfiltered_stream_has_no_hash(ids):
    """An unfiltered stream hashes to the empty string whatever ids are given.

    Promised by the ``filter_hash`` docstring: an unfiltered stream has no set
    hash, so malformed ids are not even inspected.
    """
    assert filter_hash(ids, filtered=False) == ""


@given(id_sets, id_sets)
def test_distinct_sets_get_distinct_hashes(first, extra):
    """Adding any id to a set changes its hash, so a changed filter is noticed.

    Promised by the use of the hash as the panel filter identity
    (``filter_hash`` matches ``EntityFilterProtocol.hash``).
    """
    grown = first | extra
    if grown != first:
        assert filter_hash(grown) != filter_hash(first)


@given(
    id_sets,
    st.sampled_from(["", "Light.x", "light", "light.", ".x", "light.x y", "a" * 300]),
)
def test_malformed_id_is_refused(ids, bad):
    """A set holding an id the panel would not accept raises ValueError.

    Promised by ``filter_hash`` (``invalid_entity_ids``) using ``is_entity_id``.
    Blank strings are skipped, everything else must be a whole entity id.
    """
    if not bad.strip():
        assert filter_hash([*ids, bad]) == filter_hash(ids)
        return
    with pytest.raises(ValueError, match="invalid_entity_ids"):
        filter_hash([*ids, bad])


def test_too_many_ids_are_refused():
    """More than MAX_ENTITY_IDS distinct ids are refused, exactly at the limit.

    Promised by ``filter_hash`` through the shared MAX_ENTITY_IDS bound.
    """
    limit = shadow.MAX_ENTITY_IDS
    ok = [f"sensor.x{i}" for i in range(limit)]
    assert len(filter_hash(ok)) == 16
    with pytest.raises(ValueError, match="invalid_entity_ids"):
        filter_hash([*ok, "sensor.extra"])


_times = st.floats(0, 1e5, allow_nan=False)


@given(
    _times,
    st.floats(0, 100, allow_nan=False),
    st.lists(st.tuples(_times, st.sampled_from(["a", "b", "c"])), max_size=4),
    _times,
)
def test_progress_snapshot_is_bounded_and_enter_clears_request(
    start, budget, enters, now
):
    """Snapshot timings are never negative, remaining is capped by the budget.

    Promised by ``_Progress.snapshot`` (``max(0, ...)``) and ``_Progress.enter``,
    which resets the operation, selector and offset of the new stage.
    """
    progress = _Progress(start, budget)
    progress.operation, progress.selector, progress.offset = "op", "sel", 3
    for when, stage in enters:
        progress.enter(start + when, stage)
        assert (progress.operation, progress.selector, progress.offset) == (
            None,
            None,
            None,
        )
        assert progress.stage == stage
    snap = progress.snapshot(now)
    assert snap["elapsed_ms"] >= 0
    assert snap["stage_elapsed_ms"] >= 0
    assert snap["remaining_ms"] >= 0
    if now >= start:
        assert snap["remaining_ms"] <= round(budget * 1000, 3)
    assert snap["completed_pages"] == {"subscribed": 0, "all": 0}
    snap["completed_pages"]["all"] = 9
    assert progress.completed_pages["all"] == 0


class _Panel:
    """A fake panel serving ``dashboard.entities`` pages from a fixed list."""

    def __init__(self, ids, mode="filtered", mutate=None):
        self.ids = sorted(ids)
        self.mode = mode
        self.mutate = mutate
        self.requests = []

    async def __call__(self, hass, session, operation, **fields):
        args = fields["args"]
        self.requests.append(args)
        offset, limit = args["offset"], args["limit"]
        page = {
            "items": [{"entity_id": i} for i in self.ids[offset : offset + limit]],
            "total": len(self.ids),
            "offset": offset,
            "stream_mode": self.mode,
        }
        return self.mutate(page, len(self.requests)) if self.mutate else page


def _read_rows(panel, selection, page_size):
    hass = SimpleNamespace(loop=SimpleNamespace(time=lambda: 5.0))
    progress = _Progress(0.0, 20.0)
    with (
        patch.object(shadow, "async_manage", panel),
        patch.object(shadow, "PAGE_SIZE", page_size),
    ):
        return _run(_rows(hass, object(), selection, progress)), progress


@given(
    id_sets,
    st.integers(1, 7),
    st.sampled_from(["subscribed", "all"]),
    st.sampled_from(["filtered", "unfiltered", "held"]),
)
def test_rows_reassemble_every_page_in_order(ids, page_size, selection, mode):
    """Paging returns every row exactly once, sorted, asking for each next offset.

    Promised by ``_rows``: it requests ``offset=len(rows)`` until ``total`` rows
    are held and the progress counts the completed pages per selection.
    """
    panel = _Panel(ids, mode)
    result, progress = _read_rows(panel, selection, page_size)
    assert [r["entity_id"] for r in result["items"]] == sorted(ids)
    assert result["stream_mode"] == (mode if selection == "subscribed" else None)
    offsets = [a["offset"] for a in panel.requests]
    assert offsets == [min(i * page_size, len(ids)) for i in range(len(offsets))]
    assert progress.completed_pages[selection] == len(panel.requests)
    assert progress.completed_requests == progress.request_index == len(panel.requests)


@given(st.sets(entity_ids, min_size=2, max_size=12), st.integers(1, 3), st.data())
def test_rows_refuse_inconsistent_pages(ids, page_size, data):
    """A changed total, repeated or unsorted rows, or a stalled reader is refused.

    Promised by ``_rows``: it raises ``_Unavailable`` instead of returning a
    partial or misleading set (docstring of ``async_collect_shadow``).
    """
    kind = data.draw(st.sampled_from(["total", "reverse", "stall", "bad_id", "offset"]))

    def mutate(page, n):
        if kind == "total" and n == 2:
            page["total"] += 1
        elif kind == "reverse" and n == 1:
            page["items"].reverse()
        elif kind == "stall" and n == 2:
            page["items"] = []
        elif kind == "offset" and n == 1:
            page["offset"] += 1
        elif kind == "bad_id" and n == 1:
            page["items"][0] = {"entity_id": "Not An Id"}
        return page

    if kind == "reverse":
        page_size = max(page_size, 2)
    panel = _Panel(ids, mutate=mutate)
    if kind in {"total", "stall"} and len(ids) <= page_size:
        return
    with pytest.raises(_Unavailable):
        _read_rows(panel, "all", page_size)


@given(
    st.sampled_from(
        [
            (_Unavailable("why_not"), "why_not"),
            (TimeoutError(), "collection_timeout"),
            (HomeAssistantError("x"), "panel_read_failed"),
            (KeyError("k"), "invalid_read_evidence"),
            (TypeError("t"), "invalid_read_evidence"),
            (ValueError("v"), "invalid_read_evidence"),
            (AttributeError("a"), "invalid_read_evidence"),
        ]
    ),
    st.floats(0, 100, allow_nan=False),
)
def test_failed_collection_reports_unavailable_with_reason(case, now):
    """A failing read yields an unavailable result with the mapped reason.

    Promised by ``async_collect_shadow``: failed or partial reads return
    unavailable and never an empty comparison that could read as a pass.
    """
    error, reason = case

    async def boom(hass, entry_id, progress):
        raise error

    hass = SimpleNamespace(loop=SimpleNamespace(time=lambda: now))
    with patch.object(shadow, "_collect", boom):
        result = _run(async_collect_shadow(hass, "entry"))
    assert result["status"] == "unavailable"
    assert result["reason"] == reason
    assert result["comparison"] is None
    assert result["collection"]["remaining_ms"] >= 0


def test_cancellation_propagates():
    """Cancellation from the caller is not swallowed into an unavailable result.

    Promised by the ``async_collect_shadow`` docstring.
    """

    async def cancelled(hass, entry_id, progress):
        raise asyncio.CancelledError

    hass = SimpleNamespace(loop=SimpleNamespace(time=lambda: 0.0))
    with (
        patch.object(shadow, "_collect", cancelled),
        pytest.raises(asyncio.CancelledError),
    ):
        _run(async_collect_shadow(hass, "entry"))
