"""Property tests for tools/profile_discovery.py.

Covers the vendor mDNS pattern translation (matcher_from_pattern), the catalogue
projection (project) and the artifact serialiser (render).
"""

from __future__ import annotations

import fnmatch
import json
import string
import tempfile
from pathlib import Path
from typing import Any

import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

from tools.profile_discovery import (
    FIXED_SERVICES,
    ProjectionError,
    matcher_from_pattern,
    project,
    render,
)

_INSTANCE_CHARS = string.ascii_letters + string.digits + "-"
_instance = st.text(_INSTANCE_CHARS + "*", min_size=1, max_size=20)
_service = st.builds(
    lambda body, proto: f"_{body}._{proto}",
    st.text(string.ascii_lowercase + string.digits + "-", min_size=1, max_size=15),
    st.sampled_from(["tcp", "udp"]),
)
_pattern = st.builds(lambda i, s: f"{i}.{s}", _instance, _service)
_ident = st.text(string.ascii_lowercase + string.digits + "-", min_size=1, max_size=12)


def _catalogue(profiles: list[tuple[str, list[str]]]) -> Path:
    root = Path(tempfile.mkdtemp())
    directory = root / "device_profiles"
    directory.mkdir()
    for index, (profile_id, declarations) in enumerate(profiles):
        (directory / f"p{index:03d}.yaml").write_text(
            yaml.safe_dump(
                {
                    "schema": 2,
                    "id": profile_id,
                    "display_name": f"Name {profile_id}",
                    "platform": {"vendor_mdns": declarations},
                }
            )
        )
    return root


@given(_pattern)
def test_matcher_matches_announcements_of_its_own_pattern(pattern: str) -> None:
    """The matcher is lowercase and matches a real full DNS-SD service name.

    Promised by matcher_from_pattern: HA matches the whole lowercase name
    including .local., so exact names and globs must match announcements.
    """
    matcher = matcher_from_pattern(pattern)
    instance, service = pattern.split(".", 1)
    assert matcher["type"] == service + ".local."
    assert matcher["name"] == matcher["name"].lower()
    announced = instance.lower().replace("*", "zz") + "." + matcher["type"]
    assert fnmatch.fnmatchcase(announced, matcher["name"])


@given(st.one_of(st.text(max_size=40), st.integers(), st.none(), st.lists(st.text())))
def test_matcher_only_raises_projection_error(pattern: object) -> None:
    """Any input yields a matcher dict or ProjectionError, never another error.

    Promised by matcher_from_pattern (non-string and malformed values refused).
    """
    try:
        matcher = matcher_from_pattern(pattern)
    except ProjectionError:
        return
    assert set(matcher) == {"type", "name"}


@st.composite
def _catalogue_and_order(draw: Any) -> tuple[dict[str, list[str]], list[str]]:
    catalogue = draw(
        st.dictionaries(
            _ident, st.lists(_pattern, max_size=4, unique=True), min_size=1, max_size=6
        )
    )
    return catalogue, draw(st.permutations(list(catalogue)))


@given(_catalogue_and_order())
def test_projection_is_ordered_and_matches_its_zeroconf_list(
    case: tuple[dict[str, list[str]], list[str]],
) -> None:
    """Projection is deterministic and sorted; zeroconf lists every matcher once.

    Promised by project: "deterministic projection", sorted records, and
    zeroconf = FIXED_SERVICES plus the unique matchers.
    """
    catalogue, order = case
    items = list(catalogue.items())
    shuffled = [(k, catalogue[k]) for k in order]
    result = project(_catalogue(items))
    assert result == project(_catalogue(shuffled))
    assert result["schema"] == 1
    keys = [
        (r["profile_id"], r["matcher"]["type"], r["matcher"]["name"])
        for r in result["services"]
    ]
    assert keys == sorted(keys)
    assert len(result["services"]) == sum(len(v) for v in catalogue.values())
    assert result["zeroconf"][:2] == list(FIXED_SERVICES)
    extra = result["zeroconf"][2:]
    pairs = [(m["type"], m["name"]) for m in extra]
    assert pairs == sorted(set(pairs))
    assert set(pairs) == {
        (r["matcher"]["type"], r["matcher"]["name"]) for r in result["services"]
    }


@given(
    st.dictionaries(
        _ident, st.lists(_pattern, max_size=3, unique=True), min_size=1, max_size=4
    )
)
def test_render_round_trips_and_is_newline_terminated(
    catalogue: dict[str, list[str]],
) -> None:
    """render emits reproducible JSON that parses back to the projection.

    Promised by render: "Serialize the checked-in artifact reproducibly".
    """
    result = project(_catalogue(list(catalogue.items())))
    text = render(result)
    assert text.endswith("\n")
    assert json.loads(text) == result
    assert render(result) == text


@given(_ident, _pattern)
def test_duplicate_declarations_and_ids_are_refused(
    profile_id: str, pattern: str
) -> None:
    """A repeated vendor_mdns name or repeated profile id is refused.

    Promised by project: ProjectionError on duplicate vendor_mdns / profile id.
    """
    for profiles in (
        [(profile_id, [pattern, pattern])],
        [(profile_id, []), (profile_id, [])],
    ):
        root = _catalogue(profiles)
        try:
            project(root)
        except ProjectionError:
            continue
        raise AssertionError("duplicate accepted")


@given(_ident, st.lists(_pattern, min_size=9, max_size=10, unique=True))
@settings(max_examples=20)
def test_more_than_eight_declarations_refused(
    profile_id: str, patterns: list[str]
) -> None:
    """More than eight vendor_mdns names in one profile are refused.

    Promised by project: "vendor_mdns must be a list of at most 8 names".
    """
    try:
        project(_catalogue([(profile_id, patterns)]))
    except ProjectionError:
        return
    raise AssertionError("accepted")


class _Stringy:
    def __init__(self, text: str) -> None:
        self.text = text

    def __str__(self) -> str:
        return self.text


@given(_pattern)
def test_non_string_declarations_are_refused(pattern: str) -> None:
    """A non-string declaration is refused even if its text form is valid.

    Promised by matcher_from_pattern, which takes `pattern: object` and
    rejects anything that is not a string.
    """
    for bad in (_Stringy(pattern), pattern.encode(), [pattern]):
        try:
            matcher_from_pattern(bad)
        except ProjectionError:
            continue
        raise AssertionError("non-string accepted")
