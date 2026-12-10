"""Property tests for the Overview tab's pure helpers (``overview.py``).

Covers the screen-control value validator, the Repairs listing for a card, the
reading and control-availability helpers, and the hero-image choice, using
plain fake objects instead of a running Home Assistant.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
import voluptuous as vol
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import overview
from custom_components.panel_assistant.transport_protocol import STATE_KNOWN

_json_leaf = st.one_of(
    st.none(), st.booleans(), st.integers(), st.floats(), st.text(max_size=5)
)

_valid_screen = st.one_of(
    st.builds(lambda b: {"on": b}, st.booleans()),
    st.builds(
        lambda b, br: {"on": b, "brightness": br},
        st.booleans(),
        st.integers(min_value=1, max_value=255),
    ),
)


@given(_valid_screen, st.dictionaries(st.text(max_size=4), _json_leaf, max_size=3))
def test_screen_value_keeps_only_on_and_valid_brightness(
    value: dict[str, Any], extra: dict[str, Any]
) -> None:
    """A valid screen value yields only ``on`` and, when on, its brightness.

    Promised by ``_screen_value`` in overview.py: the result carries ``on`` and
    brightness only for a lit screen; unknown keys are dropped.
    """
    noisy = {**extra, **value}
    result = overview._screen_value(noisy)
    assert result["on"] is value["on"]
    assert set(result) <= {"on", "brightness"}
    if value["on"] and "brightness" in value:
        assert result["brightness"] == value["brightness"]
    else:
        assert "brightness" not in result


@given(_valid_screen)
def test_screen_value_is_idempotent(value: dict[str, Any]) -> None:
    """Validating an already validated screen value changes nothing.

    ``_screen_value`` in overview.py returns the canonical form it accepts.
    """
    once = overview._screen_value(value)
    assert overview._screen_value(once) == once


@given(
    st.one_of(
        st.integers(max_value=0),
        st.integers(min_value=256, max_value=300),
        st.sampled_from([0, 256]),
        st.booleans(),
        st.floats(),
        st.text(max_size=4),
        st.none(),
    )
)
def test_screen_value_rejects_bad_brightness_of_a_lit_screen(brightness: Any) -> None:
    """Brightness outside the integers 1 to 255 (or not an int) is refused.

    Promised by ``_screen_value`` in overview.py ("brightness is 1 to 255").
    """
    with pytest.raises(vol.Invalid):
        overview._screen_value({"on": True, "brightness": brightness})


@given(st.one_of(_json_leaf, st.lists(_json_leaf, max_size=3)))
def test_screen_value_needs_a_mapping_with_boolean_on(value: Any) -> None:
    """A non-mapping value is refused.

    Promised by ``_screen_value`` in overview.py ("screen needs on").
    """
    with pytest.raises(vol.Invalid):
        overview._screen_value(value)


@given(
    st.one_of(
        st.integers(),
        st.text(max_size=3),
        st.none(),
    ),
    st.integers(),
)
def test_screen_value_on_must_be_a_real_boolean(on: Any, brightness: int) -> None:
    """``on`` must be a bool; ints such as 0 and 1 do not count.

    ``_screen_value`` in overview.py checks ``type(...) is bool``.
    """
    with pytest.raises(vol.Invalid):
        overview._screen_value({"on": on, "brightness": brightness})


@given(st.integers(min_value=-1000, max_value=1000))
def test_screen_value_ignores_brightness_of_an_off_screen(brightness: int) -> None:
    """An off screen never carries a brightness, valid or not.

    ``_screen_value`` in overview.py only reads brightness when ``on`` is true.
    """
    assert overview._screen_value({"on": False, "brightness": brightness}) == {
        "on": False
    }


# --- Repairs listing ------------------------------------------------------

_SEVERITIES = ["critical", "error", "warning", "other"]


def _issue(issue_id: str, severity: str, active: bool, dismissed: Any) -> Any:
    return SimpleNamespace(
        issue_id=issue_id,
        translation_key="k",
        translation_placeholders={"a": "b"},
        severity=severity,
        active=active,
        dismissed_version=dismissed,
    )


_issue_lists = st.lists(
    st.builds(
        _issue,
        st.text(alphabet="ab", min_size=1, max_size=4),
        st.sampled_from(_SEVERITIES),
        st.booleans(),
        st.one_of(st.none(), st.just("2026.1")),
    ),
    max_size=10,
    unique_by=lambda i: i.issue_id,
)


@given(_issue_lists, st.sampled_from(["a", "b", "ab"]))
def test_issues_lists_only_open_issues_of_the_panel(
    issues: list[Any], entry_id: str
) -> None:
    """Only active, undismissed issues naming the panel are listed.

    Promised by ``_issues`` in overview.py ("the panel's open Repairs").
    """
    expected = {
        i.issue_id
        for i in issues
        if entry_id in i.issue_id and i.active and i.dismissed_version is None
    }
    got = overview._issues(issues, entry_id)
    assert {g["issue_id"] for g in got} == expected
    assert len(got) == len(expected)


@given(
    _issue_lists.flatmap(lambda xs: st.tuples(st.just(xs), st.permutations(xs))),
    st.sampled_from(["a", "b", "ab"]),
)
def test_issues_are_most_severe_first_and_order_independent(
    pair: tuple[list[Any], list[Any]], entry_id: str
) -> None:
    """Issues come most severe first, and input order does not matter.

    Promised by ``_issues`` in overview.py ("most severe first").
    """
    issues, shuffled = pair
    got = overview._issues(issues, entry_id)
    rank = {"critical": 0, "error": 1, "warning": 2}
    ranks = [rank.get(g["severity"], 3) for g in got]
    assert ranks == sorted(ranks)
    assert overview._issues(shuffled, entry_id) == got


# --- Readings and controls --------------------------------------------------


def _session(
    descriptors: dict[str, dict[str, Any]],
    unknown: set[str],
    observations: dict[str, Any],
) -> Any:
    return SimpleNamespace(
        descriptors=descriptors, unknown_channels=unknown, observations=observations
    )


_channels = st.sampled_from([*overview.READINGS, "screen", "other"])


@given(
    st.sets(_channels),
    st.sets(_channels),
    st.dictionaries(
        _channels,
        st.builds(
            lambda s, v: SimpleNamespace(state=s, value=v),
            st.sampled_from([STATE_KNOWN, "unknown", "stale"]),
            st.integers(),
        ),
    ),
    _channels,
)
def test_reading_needs_a_described_known_channel(
    described: set[str], unknown: set[str], observed: dict[str, Any], channel: str
) -> None:
    """A reading exists only for a described channel; its value only when known.

    Promised by ``_reading``, ``_described`` and ``_known`` in overview.py:
    a panel that does not describe a channel has no such reading.
    """
    session = _session({c: {"unit": "u"} for c in described}, unknown, observed)
    result = overview._reading(session, channel)
    if channel not in described or channel in unknown:
        assert result is None
        assert overview._described(session, channel) is False
        return
    observation = observed.get(channel)
    known = observation is not None and observation.state == STATE_KNOWN
    assert result == {"value": observation.value if known else None, "unit": "u"}


@given(_channels)
def test_no_session_means_nothing_described_or_known(channel: str) -> None:
    """Without a session no channel is described, known or read.

    ``_described``, ``_known`` and ``_reading`` in overview.py accept ``None``.
    """
    assert overview._described(None, channel) is False
    assert overview._known(None, channel) is None
    assert overview._reading(None, channel) is None


# --- Hero choice ------------------------------------------------------------


class _Heroes:
    def __init__(self, match: tuple[bool, str | None], lookup: str | None) -> None:
        self._match = match
        self._lookup = lookup
        self.matched_with: list[Any] = []

    def match(self, manufacturer: Any, model: Any, role: str) -> Any:
        self.matched_with.append(model)
        return self._match

    def lookup(self, manufacturer: Any, model: Any, role: str) -> Any:
        return self._lookup


_maybe_url = st.one_of(st.none(), st.text(min_size=1, max_size=6))


@given(
    st.tuples(st.booleans(), _maybe_url),
    _maybe_url,
    st.one_of(st.none(), st.text(min_size=1, max_size=5)),
    st.one_of(st.none(), st.text(min_size=1, max_size=5)),
    st.sampled_from(["url", "dark", "icon", "icon_dark"]),
)
def test_hero_prefers_a_matched_exact_model(
    match: tuple[bool, str | None],
    lookup: str | None,
    state_variant: str | None,
    model_id: str | None,
    role: str,
) -> None:
    """A matched exact model decides, even with no hero of its own.

    Promised by ``_hero`` in overview.py: the stated variant (else the device's
    model id) is tried first and a match ends the search; otherwise the device
    card's model is looked up. No device means no hero.
    """
    device = SimpleNamespace(manufacturer="m", model="card", model_id=model_id, id="d")
    hardware = {"model_variant": state_variant} if state_variant else {}
    coordinator = SimpleNamespace(
        data=SimpleNamespace(status=SimpleNamespace(panel_assistant_hardware=hardware))
    )
    heroes = _Heroes(match, lookup)
    result = overview._hero(heroes, device, coordinator, role)
    variant = state_variant or model_id
    if variant and match[0]:
        assert result == match[1]
    else:
        assert result == lookup
    assert heroes.matched_with == ([variant] if variant else [])
    assert overview._hero(heroes, None, coordinator, role) is None
