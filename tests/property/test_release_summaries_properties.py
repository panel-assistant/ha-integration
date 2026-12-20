"""Property tests for the pure rules in ``panel_assistant.release_summaries``.

Covers parsing and bounding of the published summaries document, the full-notes
link, choosing which releases a panel is shown, the earlier-release lookup for
test builds and the assembled notes text (with the summaries source replaced by
a plain value).
"""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import release_summaries as rs
from custom_components.panel_assistant.client import _version_key

core = st.tuples(*[st.integers(0, 30)] * 3).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}")
prerelease = st.one_of(
    st.just(""), st.integers(1, 12).map(lambda n: f"-rc{n}"), st.just("-beta")
)
versions = st.builds(lambda c, p: c + p, core, prerelease)
tags = versions.flatmap(lambda v: st.sampled_from([v, "v" + v]))
texts = st.text(max_size=80).filter(lambda s: s.strip())
summary_maps = st.dictionaries(tags, texts, max_size=8)


def _doc(summaries: dict) -> bytes:
    return json.dumps({"schema": 1, "summaries": summaries}).encode()


@given(st.binary(max_size=200))
def test_parse_summaries_never_raises_on_arbitrary_bytes(body: bytes) -> None:
    """A dict or None for any body (release_summaries.parse_summaries)."""
    parsed = rs.parse_summaries(body)
    assert parsed is None or isinstance(parsed, dict)


@given(
    st.dictionaries(
        st.text(max_size=10),
        st.one_of(st.text(max_size=3000), st.integers(), st.none()),
        max_size=8,
    )
)
def test_parsed_summaries_are_non_blank_strings_within_the_byte_bound(
    raw: dict,
) -> None:
    """Every kept pair is a string tag, a non-blank text within the byte bound
    and was present in the document (release_summaries._valid_summaries)."""
    parsed = rs.parse_summaries(_doc(raw))
    assert parsed is not None
    for tag, text in parsed.items():
        assert raw[tag] == text
        assert text.strip()
        assert len(text.encode()) <= rs._MAX_SUMMARY


@given(summary_maps)
def test_a_well_formed_document_round_trips(summaries: dict) -> None:
    """Short non-blank summaries survive parsing unchanged
    (release_summaries.parse_summaries)."""
    assert rs.parse_summaries(_doc(summaries)) == summaries


@given(
    st.one_of(st.integers().filter(lambda n: n != 1), st.none(), st.text()),
    summary_maps,
)
def test_a_document_of_another_schema_is_refused(
    schema: object, summaries: dict
) -> None:
    """Only schema 1 is read; anything else yields None
    (release_summaries._valid_summaries)."""
    body = json.dumps({"schema": schema, "summaries": summaries}).encode()
    assert rs.parse_summaries(body) is None


@given(versions)
def test_full_notes_url_carries_the_version_and_component(version: str) -> None:
    """The link's query decodes to the version and the panel-app component
    (release_summaries.full_notes_url)."""
    url = urlsplit(rs.full_notes_url(version))
    assert url.netloc == "panel-assistant.io"
    assert parse_qs(url.query) == {"v": [version], "component": ["panel-app"]}


@given(summary_maps, st.one_of(st.none(), versions), versions)
def test_releases_between_is_bounded_ordered_and_stable_or_offered(
    summaries: dict, installed: str | None, offered: str
) -> None:
    """At most three releases, newest first; any besides the offered one is a
    stable release strictly between installed and offered
    (release_summaries._releases_between)."""
    picked = rs._releases_between(summaries, installed, offered)
    assert len(picked) <= rs._MAX_RELEASES
    keys = [_version_key(v) for v, _ in picked]
    assert all(k is not None for k in keys)
    assert keys == sorted(keys, reverse=True)
    by_version = {t.removeprefix("v"): x for t, x in summaries.items()}
    for version, text in picked:
        assert text in summaries.values()
        assert version in by_version
        if version != offered:
            key = _version_key(version)
            assert installed is not None
            assert _version_key(installed) < key < _version_key(offered)
            assert key[1]


@given(summary_maps, versions)
def test_the_offered_release_is_shown_when_published(
    summaries: dict, offered: str
) -> None:
    """A published summary for the offered version is among the releases shown
    when it is among the newest three (release_summaries._releases_between)."""
    picked = rs._releases_between(summaries, None, offered)
    published = {t.removeprefix("v") for t in summaries}
    assert [v for v, _ in picked] == ([offered] if offered in published else [])


@given(summary_maps, versions)
def test_latest_release_before_is_the_newest_strictly_older_version(
    summaries: dict, offered: str
) -> None:
    """The result is published, older than the offered version, and no
    published version lies between it and the offered one
    (release_summaries._latest_release_before)."""
    got = rs._latest_release_before(summaries, offered)
    keys = {t.removeprefix("v"): _version_key(t.removeprefix("v")) for t in summaries}
    older = [k for k in keys.values() if k < _version_key(offered)]
    if got is None:
        assert not older
    else:
        assert keys[got] == max(older)


@given(summary_maps, st.one_of(st.none(), versions), versions)
def test_release_notes_always_link_the_full_notes(
    summaries: dict, installed: str | None, offered: str
) -> None:
    """The notes for an offered release always include the full-notes link
    (release_summaries.async_release_notes)."""
    with patch.object(rs, "_async_summaries", AsyncMock(return_value=summaries)):
        notes = asyncio.run(rs.async_release_notes(None, offered, installed))
    assert rs.full_notes_url(offered) in notes


@given(summary_maps, st.one_of(st.none(), versions), versions, st.integers(1, 10**6))
def test_an_unpublished_test_build_names_its_build_and_links_notes(
    summaries: dict, installed: str | None, offered: str, build: int
) -> None:
    """A test build with no summary says what it is, names its build number and
    links release notes (release_summaries.async_release_notes)."""
    published = {t.removeprefix("v") for t in summaries}
    if offered in published:
        return
    with patch.object(rs, "_async_summaries", AsyncMock(return_value=summaries)):
        notes = asyncio.run(
            rs.async_release_notes(None, offered, installed, test_build=build)
        )
    assert f"build {build}" in notes
    assert "https://panel-assistant.io/go/release-notes" in notes
    assert notes.endswith(")")


@given(st.integers(2030, 2066), st.sampled_from(["a", "é", "€"]))
def test_the_summary_byte_bound_is_exact(chars: int, glyph: str) -> None:
    """A summary is kept exactly when its UTF-8 size is within the bound
    (release_summaries._valid_summaries)."""
    text = glyph * chars
    kept = rs.parse_summaries(_doc({"v1.0.0": text}))
    assert (kept == {"v1.0.0": text}) == (len(text.encode()) <= rs._MAX_SUMMARY)


@given(st.integers(4, 12))
def test_a_skipping_panel_sees_at_most_three_newest_stable_releases(n: int) -> None:
    """A long run of skipped stable releases is cut to the newest three
    (release_summaries._releases_between)."""
    summaries = {f"v1.{i}.0": f"s{i}" for i in range(n + 1)}
    picked = rs._releases_between(summaries, "1.0.0", f"1.{n}.0")
    assert [v for v, _ in picked] == [f"1.{n - k}.0" for k in range(3)]


@given(summary_maps, versions)
def test_the_offered_version_is_never_its_own_earlier_release(
    summaries: dict, offered: str
) -> None:
    """The earlier-release lookup excludes the offered version even when it is
    published (release_summaries._latest_release_before)."""
    summaries = {**summaries, "v" + offered: "text"}
    assert rs._latest_release_before(summaries, offered) != offered


@given(summary_maps, versions, texts)
def test_a_summary_with_its_own_link_is_shown_as_published(
    summaries: dict, offered: str, text: str
) -> None:
    """A summary already holding the full-notes link gains no second link
    (release_summaries.async_release_notes)."""
    own = f"{text}\n{rs.full_notes_url(offered)}"
    with patch.object(
        rs, "_async_summaries", AsyncMock(return_value={"v" + offered: own})
    ):
        notes = asyncio.run(rs.async_release_notes(None, offered))
    assert (
        notes
        == f"{own}\n\n[Discuss this release](https://panel-assistant.io/go/discuss?v={offered})"
    )


@given(
    st.text(max_size=20).filter(lambda s: _version_key(s) is None), st.integers(1, 99)
)
def test_a_free_form_test_build_still_names_its_build(offered: str, build: int) -> None:
    """A feed build with a non-SemVer name gets the generic test-build note
    (release_summaries.async_release_notes)."""
    with patch.object(rs, "_async_summaries", AsyncMock(return_value={})):
        notes = asyncio.run(
            rs.async_release_notes(None, offered, None, test_build=build)
        )
    assert f"(build {build})" in notes
    assert "before its version is released" in notes
