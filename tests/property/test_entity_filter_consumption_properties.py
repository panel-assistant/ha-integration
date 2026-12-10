"""Property tests for the saved device-card rules in ``entity_filter_consumption``.

Covers ``saved_device_card`` (the one exact supported declaration, literal
device equality, view path rules), ``DeviceCard.matches_view`` and
``DeviceCard.matches_finding``. ``current_members`` needs a running Home
Assistant and is not covered here.
"""

from __future__ import annotations

import copy

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.entity_filter_consumption import (
    DeviceCard,
    saved_device_card,
)

_LITERAL = st.text(
    alphabet=st.characters(
        categories=("L", "N", "Zs"), exclude_characters="*{}" + chr(0xFEFF) + chr(0xA0)
    ),
    min_size=1,
    max_size=40,
).filter(lambda s: s.strip() == s and s[0] not in "$<>=!/")
_PATHS = st.one_of(
    st.none(),
    st.text(alphabet="abcdefghij-_0123456789", min_size=1, max_size=20),
)


def _config(device: str, path: str | None, later: list | None = None) -> dict:
    view: dict = {
        "cards": [
            {
                "type": "custom:auto-entities",
                "card_param": "cards",
                "card": {"type": "grid"},
                "filter": {
                    "include": [{"device": device, "options": {"type": "entity"}}]
                },
            }
        ]
    }
    if path is not None:
        view["path"] = path
    return {"views": [view, *(later or [])]}


_JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=8),
    lambda c: (
        st.lists(c, max_size=3) | st.dictionaries(st.text(max_size=8), c, max_size=4)
    ),
    max_leaves=12,
)


@given(_LITERAL, _PATHS)
def test_canonical_declaration_is_recognised(device, path):
    """A literal device in the exact family shape is returned unchanged.

    Promised by ``saved_device_card``: the single supported declaration.
    """
    assert saved_device_card(_config(device, path)) == DeviceCard(device, path)


@given(_LITERAL, _PATHS)
def test_recognition_does_not_mutate_the_config(device, path):
    """Reading a saved config leaves it untouched (``saved_device_card``)."""
    config = _config(device, path)
    before = copy.deepcopy(config)
    saved_device_card(config)
    assert config == before


@given(
    _LITERAL,
    st.sampled_from(["$$", "<", ">", "=", "!"]),
)
def test_operator_prefixes_are_refused(device, prefix):
    """Operator prefixes are not literal equality, so the card is refused.

    Promised by the comment in ``saved_device_card`` about generic filters.
    """
    assert saved_device_card(_config(prefix + device, None)) is None


@given(_LITERAL)
def test_regex_wildcard_template_and_relative_time_are_refused(device):
    """Patterns, wildcards, templates and relative times are refused."""
    for bad in (
        f"/{device}/",
        f"{device}*",
        f"*{device}",
        f"{device}{{{{x}}}}",
        f"{device}{{%x%}}",
        "5 m ago",
        "2 H﻿AGO ",
    ):
        assert saved_device_card(_config(bad, None)) is None


@given(
    _LITERAL,
    st.sampled_from(["extra", "more"]),
    st.sampled_from(["card", "filter", "top", "rule"]),
)
def test_any_extra_key_in_the_exact_shape_is_refused(device, key, where):
    """The family is exact: an added key anywhere in the shape is refused."""
    config = _config(device, None)
    card = config["views"][0]["cards"][0]
    target = {
        "card": card["card"],
        "filter": card["filter"],
        "top": card,
        "rule": card["filter"]["include"][0],
    }[where]
    target[key] = 1
    assert saved_device_card(config) is None


@given(_LITERAL, _PATHS, st.integers(min_value=1, max_value=3))
def test_a_second_include_rule_or_second_card_is_not_the_family(device, path, n):
    """Exactly one include rule is supported (``saved_device_card``)."""
    config = _config(device, path)
    rules = config["views"][0]["cards"][0]["filter"]["include"]
    rules.extend(copy.deepcopy(rules[0]) for _ in range(n))
    assert saved_device_card(config) is None


@given(_LITERAL, _PATHS)
def test_later_view_may_not_shadow_view_zero(device, path):
    """A later view whose path is "0" or equals the first path is refused.

    Promised by the later-views check in ``saved_device_card``: ``matches_view``
    would otherwise be ambiguous.
    """
    for shadow in ("0", path):
        if not shadow:
            continue
        assert saved_device_card(_config(device, path, [{"path": shadow}])) is None
    assert saved_device_card(_config(device, path, [{"path": "zz-other"}])) == (
        DeviceCard(device, path)
    )


@given(
    _LITERAL,
    st.one_of(
        st.integers(256, 300).map(lambda n: "a" * n),
        st.tuples(st.text(max_size=10), st.text(max_size=10)).map(
            lambda t: "/".join(t)
        ),
    ),
)
def test_first_view_path_must_be_short_and_slash_free(device, path):
    """A first-view path with a slash or over 255 characters is refused."""
    assert saved_device_card(_config(device, path)) is None


@given(_JSON)
def test_arbitrary_json_never_raises(config):
    """Saved configs are untrusted JSON; anything else yields a card or None."""
    result = saved_device_card(config) if isinstance(config, dict) else None
    assert result is None or isinstance(result, DeviceCard)


@given(_LITERAL, _PATHS, st.text(max_size=20))
def test_matches_view_accepts_default_and_own_path_only(device, path, view):
    """View "" and "0" always match, the saved path matches, others do not."""
    card = DeviceCard(device, path)
    assert card.matches_view("")
    assert card.matches_view("0")
    if path is not None:
        assert card.matches_view(path)
    assert card.matches_view(view) == (view in ("", "0") or view == path)


@given(_LITERAL, _PATHS)
def test_matches_finding_requires_every_field(device, path):
    """A finding matches only with the exact type, view, source and reason."""
    card = DeviceCard(device, path)
    row = {
        "type": "unbounded_selector",
        "view": path or "views[0]",
        "source": "dashboard.views[0].cards[0].filter.include[0]",
        "reason": "no structural bound",
    }
    assert card.matches_finding(row)
    for key in row:
        assert not card.matches_finding({**row, key: "other"})
        assert not card.matches_finding({k: v for k, v in row.items() if k != key})


@given(st.integers(min_value=256, max_value=400))
def test_device_name_length_is_bounded(n):
    """An empty device or one over 255 characters is refused."""
    assert saved_device_card(_config("", None)) is None
    assert saved_device_card(_config("a" * n, None)) is None
    assert saved_device_card(_config("a" * 255, None)) == DeviceCard("a" * 255, None)
