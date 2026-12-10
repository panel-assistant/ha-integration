"""Property tests for the gesture contract in ``panel_assistant.gestures``.

Covers action validation (fixed menu actions, dashboard and entity targets),
the voluptuous validator, the split between panel and Home Assistant actions,
normalisation of a saved fleet map and parsing of a panel's override string.
"""

from __future__ import annotations

import json

import pytest
import voluptuous as vol
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.gestures import (
    DEFAULTS,
    FIXED,
    HA_FIXED,
    IGNORE,
    MENU,
    NONE,
    TARGETS,
    TRIGGERS,
    action,
    normalized_bindings,
    parse_overrides,
    runs_in_home_assistant,
    valid_action,
)

slug = st.from_regex(r"[a-z0-9]+(_[a-z0-9]+){0,3}", fullmatch=True)
url_path = st.from_regex(r"[a-z0-9][a-z0-9_-]{0,254}", fullmatch=True)


@st.composite
def valid_actions(draw):
    kind = draw(st.sampled_from(["fixed", "plain", "dashboard", "entity"]))
    if kind == "fixed":
        return draw(st.sampled_from(sorted(FIXED)))
    if kind == "plain":
        return draw(st.sampled_from([NONE, IGNORE]))
    if kind == "dashboard":
        return f"dashboard:{draw(url_path)}"
    prefix = draw(st.sampled_from(["camera", "script", "automation"]))
    return f"{prefix}:{prefix}.{draw(slug)}"


junk = st.one_of(
    st.none(),
    st.integers(),
    st.text(max_size=30),
    st.lists(st.integers(), max_size=3),
    st.dictionaries(st.text(max_size=8), st.integers(), max_size=3),
)
triggers = st.sampled_from(TRIGGERS)
mixed_map = st.dictionaries(
    st.one_of(triggers, st.text(max_size=12)),
    st.one_of(valid_actions(), junk),
    max_size=20,
)


@given(valid_actions())
def test_generated_valid_actions_are_accepted_and_returned_unchanged(value):
    """valid_action accepts every defined action and ``action`` returns it as is."""
    assert valid_action(value)
    assert action(value) == value


@given(st.one_of(junk, st.text(max_size=40)))
def test_validator_agrees_with_predicate(value):
    """``action`` raises vol.Invalid exactly when valid_action is False"""
    if valid_action(value):
        assert action(value) == value
    else:
        with pytest.raises(vol.Invalid):
            action(value)


@given(st.sampled_from(sorted(TARGETS)), slug, slug)
def test_entity_target_must_match_the_prefix_domain(prefix, name, other):
    """A camera/script/automation target is valid only with its own domain (TARGETS)."""
    domain = TARGETS[prefix][1]
    if domain is None:
        assert valid_action(f"{prefix}:{name}")
        return
    assert valid_action(f"{prefix}:{domain}.{name}")
    wrong = "light" if other != "light" else "switch"
    assert not valid_action(f"{prefix}:{wrong}.{name}")
    assert not valid_action(f"{prefix}:{name}")
    assert not valid_action(f"{prefix}:")


_PATH_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789_-"


@given(
    st.one_of(
        st.text(alphabet=_PATH_CHARS, min_size=1, max_size=300),
        st.text(alphabet="ab", min_size=250, max_size=260),
    )
)
def test_dashboard_path_is_bounded_like_an_entity_id(path):
    """A dashboard url_path starts with a letter or digit and has at most 255 chars."""
    ok = path[0] not in "_-" and len(path) <= 255
    assert valid_action(f"dashboard:{path}") is ok


@given(st.text(max_size=40))
def test_bare_prefixes_and_uppercase_paths_are_not_actions(text):
    """A target prefix alone, or a path with uppercase or a slash, is refused."""
    assert not valid_action("dashboard")
    assert not valid_action(f"dashboard:{text}/x")
    assert not valid_action(f"dashboard:A{text}")


@given(valid_actions())
def test_home_assistant_split_matches_the_fixed_set_and_target_prefixes(value):
    """Only HA_FIXED actions and script/automation targets run in Home Assistant."""
    expected = value in HA_FIXED or value.split(":")[0] in ("script", "automation")
    assert runs_in_home_assistant(value) is expected


@given(
    st.sampled_from(
        sorted(
            action
            for group, actions in MENU
            if group in {"navigation", "screen", "panel", "assist", "media"}
            for action in actions or ()
        )
    )
)
def test_panel_side_menu_groups_never_run_in_home_assistant(value):
    """Navigation, screen, panel, assist and media actions stay on the panel."""
    assert not runs_in_home_assistant(value)
    if value in (NONE, IGNORE) or value.startswith(("camera:", "dashboard:")):
        assert not runs_in_home_assistant(value)


@given(st.one_of(mixed_map, junk))
def test_normalized_bindings_covers_every_trigger_with_a_valid_action(saved):
    """Every trigger, in the contract's order, gets a valid action."""
    result = normalized_bindings(saved)
    assert list(result) == list(TRIGGERS)
    assert all(valid_action(v) for v in result.values())


@given(mixed_map)
def test_normalized_bindings_keeps_valid_choices_and_defaults_the_rest(saved):
    """One bad entry costs only its own trigger its saved choice, never the rest."""
    result = normalized_bindings(saved)
    for trigger in TRIGGERS:
        choice = saved.get(trigger)
        expected = choice if valid_action(choice) else DEFAULTS[trigger]
        assert result[trigger] == expected


@given(st.one_of(mixed_map, junk))
def test_normalized_bindings_is_idempotent(saved):
    """Normalising an already normalised map changes nothing."""
    once = normalized_bindings(saved)
    assert normalized_bindings(once) == once


@given(st.one_of(mixed_map, junk))
def test_parse_overrides_keeps_only_known_triggers_with_valid_actions(value):
    """Overrides hold only known triggers and defined actions, whatever the input."""
    for source in (value, json.dumps(value, default=str) if value else value):
        result = parse_overrides(source)
        assert set(result) <= set(TRIGGERS)
        assert all(valid_action(v) for v in result.values())


@given(mixed_map)
def test_parse_overrides_json_string_equals_the_mapping(value):
    """A JSON object string parses to the same overrides as the mapping itself."""
    assert parse_overrides(json.dumps(value)) == parse_overrides(value)
    expected = {t: c for t, c in value.items() if t in TRIGGERS and valid_action(c)}
    assert parse_overrides(value) == expected


@given(st.text(max_size=40))
def test_parse_overrides_never_raises_on_text(text):
    """Any text yields a dict; text that is not a JSON object yields an empty one."""
    result = parse_overrides(text)
    assert isinstance(result, dict)
    try:
        parsed = json.loads(text) if text.strip() else {}
    except ValueError:
        parsed = None
    if not isinstance(parsed, dict):
        assert result == {}


@given(st.one_of(st.none(), st.integers(), st.lists(st.integers(), max_size=3)))
def test_parse_overrides_non_mapping_is_empty(value):
    """A value that is neither a string nor a mapping gives no overrides."""
    assert parse_overrides(value) == {}
