"""Property tests for the pure rendering rules in ``panel_assistant.support_report``.

Covers the fenced report block, the flattening of nested details into lines,
the upload marker, and the compact copy that must fit in one GitHub issue while
keeping the newest event.
"""

from __future__ import annotations

import re

from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant.support_report import (
    COMPACT_REPORT_LIMIT,
    SUPPORT_REPORT_MARKER,
    compact_support_report,
    fence_report,
    render_support_report,
    report_detail_lines,
)

tick_text = st.one_of(
    st.text(alphabet="`ab \n\r", max_size=60),
    st.lists(
        st.sampled_from(["`", "``", "```", "````", "`````", "a", "\n"]), max_size=8
    ).map("".join),
)
keys = st.text(alphabet="abc_", min_size=1, max_size=5)
scalars = st.one_of(
    st.none(), st.booleans(), st.integers(), st.text(max_size=40), tick_text
)
values = st.recursive(
    scalars,
    lambda inner: st.one_of(
        st.lists(inner, max_size=4), st.dictionaries(keys, inner, max_size=4)
    ),
    max_leaves=12,
)


@given(tick_text)
def test_fence_is_longer_than_every_backtick_run(details):
    """fence_report: the fence is at least three ticks and outlasts any run inside.

    Promised by fence_report, which sizes the fence from the longest run so the
    details cannot close the block early.
    """
    out = fence_report(details)
    fence = re.match(r"^(`+)text\n", out).group(1)
    assert len(fence) >= 3
    assert all(len(run) < len(fence) for run in re.findall(r"`+", details))
    assert out == f"{fence}text\n{details}\n{fence}"


@given(st.dictionaries(keys, values, min_size=1, max_size=5))
def test_detail_lines_are_single_line_and_carry_no_carriage_return(details):
    """report_detail_lines: no emitted line holds a raw newline or carriage return.

    Promised by report_detail_lines, which escapes returns and splits newlines
    so the output can be joined with newlines and stay line-oriented.
    """
    lines = report_detail_lines("", details)
    assert lines
    for line in lines:
        assert "\n" not in line
        assert "\r" not in line


@given(keys, scalars)
def test_scalar_leaf_keeps_its_text(path, value):
    """report_detail_lines: a scalar is rendered under its path, None as null.

    Promised by report_detail_lines: multi-line values get a heading line and
    indented continuation lines that rejoin to the escaped value.
    """
    lines = report_detail_lines(path, value)
    text = "null" if value is None else str(value).replace("\r", "\\r")
    if "\n" in text:
        assert lines[0] == f"{path}:"
        assert "\n".join(line[2:] for line in lines[1:]) == text
        assert all(line.startswith("  ") for line in lines[1:])
    else:
        assert lines == [f"{path}: {text}"]


@given(st.dictionaries(keys, values, max_size=4), st.booleans())
def test_render_marker_only_for_upload(details, for_upload):
    """render_support_report: the intake marker leads uploads and only uploads.

    Promised by render_support_report: it adds the marker for uploads, and the
    body is the same fenced block either way.
    """
    plain = render_support_report(details)
    out = render_support_report(details, for_upload=for_upload)
    assert not plain.startswith(SUPPORT_REPORT_MARKER)
    if for_upload:
        assert out == f"{SUPPORT_REPORT_MARKER}\n\n{plain}"
    else:
        assert out == plain
    assert "panel_assistant.version" in plain
    assert "home_assistant.version" in plain


big_text = st.builds(
    lambda n, c: c * n, st.integers(0, 90_000), st.sampled_from(["x", "ab\n", "`"])
)
event = st.fixed_dictionaries(
    {"kind": st.text(alphabet="abc", min_size=1, max_size=6)},
    optional={
        "at": st.text(alphabet="0123:-", max_size=20),
        "reason": st.text(max_size=400),
        "exception": big_text,
        "panel_logs": st.fixed_dictionaries(
            {"lines": st.lists(st.text(max_size=300), max_size=400)}
        ),
    },
)
events = st.lists(st.one_of(event, st.integers(), st.none()), min_size=0, max_size=5)


@settings(max_examples=25)
@given(st.dictionaries(keys, st.text(max_size=100), max_size=4), events)
def test_compact_report_fits_one_github_issue(context, evs):
    """compact_support_report: the result never exceeds the issue size limit.

    Promised by COMPACT_REPORT_LIMIT's comment and the function docstring: the
    copy is shortened to one GitHub issue.
    """
    assert len(compact_support_report(context, evs)) <= COMPACT_REPORT_LIMIT


@settings(max_examples=25)
@given(st.dictionaries(keys, st.text(max_size=100), max_size=4), events)
def test_compact_report_counts_events_and_keeps_newest_kind(context, evs):
    """compact_support_report: it states the event count and the newest event.

    Promised by the docstring: shortening happens without losing the newest event.
    """
    out = compact_support_report(context, evs)
    assert f"events.count: {len(evs)}" in out
    newest = evs[-1] if evs else None
    if isinstance(newest, dict):
        assert f"kind: {newest['kind']}" in out


@given(st.lists(st.text(alphabet="abcdef", min_size=1, max_size=20), max_size=30))
def test_compact_report_small_input_is_not_trimmed(log_lines):
    """compact_support_report: a report under the limit keeps every log line.

    Promised by the trimming loop, which only runs while over the limit.
    """
    ev = {"kind": "k", "panel_logs": {"lines": log_lines}}
    out = compact_support_report({}, [ev])
    assert "shortened" not in out
    for i, line in enumerate(log_lines):
        assert f"events[0].panel_logs.lines[{i}]: {line}" in out


@settings(max_examples=15)
@given(st.integers(600, 900), st.integers(150, 400), st.sampled_from("abc"))
def test_compact_report_trims_logs_from_the_start(count, width, fill):
    """compact_support_report: oversized logs lose their oldest lines first.

    Promised by the note text: the log is shortened "from the start", so the
    newest log line survives.
    """
    log_lines = [f"{n:04d}" + fill * width for n in range(count)]
    ev = {"kind": "k", "panel_logs": {"lines": log_lines}}
    out = compact_support_report({}, [ev])
    assert len(out) <= COMPACT_REPORT_LIMIT
    assert log_lines[-1] in out
    assert log_lines[0] not in out
    assert "shortened by" in out


@settings(max_examples=10)
@given(st.integers(61_000, 120_000), st.sampled_from("xy"))
def test_compact_report_cuts_oversized_identity_fields(size, fill):
    """compact_support_report: with nothing else to trim, the end is cut to fit.

    Promised by the final branch's comment: oversized identity fields are cut at
    the end and the result still fits the issue limit.
    """
    out = compact_support_report({"identity": fill * size}, [])
    assert len(out) <= COMPACT_REPORT_LIMIT
    assert "[shortened to fit in one GitHub issue]" in out
