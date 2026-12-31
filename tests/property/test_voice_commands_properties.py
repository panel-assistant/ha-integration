"""Property tests for the pure rules in ``panel_assistant.voice_commands``.

Covers spoken-name normalisation, the volume/brightness step arithmetic,
grammar selection by language, observation reading, the shipped locale
grammars (every reply a command can need, with only the placeholders its caller
fills) and the screen step command against a fake session.
"""

from __future__ import annotations

import asyncio
import string
from types import SimpleNamespace
from unittest.mock import patch

from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import voice_commands as vc
from custom_components.panel_assistant.transport_protocol import STATE_KNOWN

GRAMMARS = vc._load_grammars()

spoken = st.text(
    alphabet=st.one_of(
        st.sampled_from(list(" \t\n_-")), st.characters(codec="utf-8"), st.just("ß")
    ),
    max_size=30,
)

# Placeholders each reply may use: the ones its caller passes to ``format``.
FIELDS = {
    "show_page": {"page"},
    "page_unknown": {"page"},
    "screen_brighter": {"brightness"},
    "screen_dimmer": {"brightness"},
    "volume_up": {"volume"},
    "volume_down": {"volume"},
    "panel_unknown": {"panel"},
    "panel_ambiguous": {"panel"},
}


@given(spoken)
def test_normalized_is_idempotent_and_trimmed(text):
    """Normalising twice equals once, with no outer or doubled spaces.

    Promised by ``_normalized`` and its use to compare spoken page and panel
    names with configured ones.
    """
    once = vc._normalized(text)
    assert vc._normalized(once) == once
    assert once == once.strip()
    assert "  " not in once


@given(
    st.lists(
        st.text(alphabet=string.ascii_lowercase, min_size=1, max_size=6), min_size=1
    ),
    st.lists(
        st.sampled_from([" ", "_", "-", "  ", "_-", " \t "]), min_size=8, max_size=8
    ),
)
def test_normalized_treats_separators_alike(words, seps):
    """Spaces, underscores and hyphens between words compare equal.

    Promised by ``_normalized`` (page and panel names match however spoken).
    """
    joined = "".join(w + seps[i % len(seps)] for i, w in enumerate(words))
    assert vc._normalized(joined) == " ".join(words)


@given(st.text(alphabet=string.ascii_letters + " _-", max_size=30))
def test_normalized_ignores_case(text):
    """Upper and lower case forms of a name normalise the same.

    Promised by the ``casefold`` in ``_normalized``.
    """
    assert vc._normalized(text.upper()) == vc._normalized(text.lower())


@given(st.integers(-1000, 1000), st.sampled_from([1, -1]))
def test_stepped_stays_on_the_scale(percent, direction):
    """A step result is within 0..100 and never moves against the direction.

    Promised by ``_stepped`` (the volume and brightness percent scale).
    """
    result = vc._stepped(percent, direction)
    assert 0 <= result <= 100
    clamped = max(0, min(100, percent))
    if direction > 0:
        assert result >= clamped
    else:
        assert result <= clamped


@given(st.integers(0, 100), st.sampled_from([1, -1]))
def test_stepped_moves_one_step_unless_clamped(percent, direction):
    """Inside the scale a step is exactly STEP_PERCENT, else it stops at the end.

    Promised by ``STEP_PERCENT`` ("one brighter, dimmer, louder or quieter
    step") and ``_stepped``.
    """
    expected = percent + direction * vc.STEP_PERCENT
    result = vc._stepped(percent, direction)
    assert result == (
        expected if 0 <= expected <= 100 else (100 if direction > 0 else 0)
    )


@given(st.one_of(st.none(), st.text(max_size=12)))
def test_grammar_always_yields_a_shipped_grammar(language):
    """Any request language, even unknown or empty, gets some shipped grammar.

    Promised by ``_grammar`` falling back to ``FALLBACK_LANGUAGE``.
    """
    assert any(vc._grammar(GRAMMARS, language) is g for g in GRAMMARS.values())


@given(st.sampled_from(sorted(GRAMMARS)))
def test_grammar_exact_language_wins(language):
    """Asking in a shipped language gets that language's grammar.

    Promised by ``_grammar`` (replies come "in the request's language").
    """
    assert vc._grammar(GRAMMARS, language) is GRAMMARS[language]


@given(
    st.sampled_from(["screen", "volume", "other"]),
    st.sampled_from([STATE_KNOWN, "unknown", "unavailable", "stale"]),
    st.one_of(st.none(), st.integers(), st.text(), st.booleans()),
)
def test_known_returns_only_known_values(channel, state, value):
    """A channel's value is returned only when its state is known.

    Promised by ``known_value`` (None for an absent or not-known observation).
    """
    session = SimpleNamespace(
        observations={"screen": SimpleNamespace(state=state, value=value)}
    )
    result = vc.known_value(session, channel)
    if channel == "screen" and state == STATE_KNOWN:
        assert result == value
    else:
        assert result is None


@given(st.sampled_from(["home_pages", "back_pages", "panel_words"]))
def test_words_are_normalized_and_cover_every_locale(key):
    """Word lists are normalised and include every locale's words.

    Promised by ``_words`` ("in every locale") and its use against
    ``_normalized`` input.
    """
    words = vc._words(GRAMMARS, key)
    assert all(vc._normalized(w) == w for w in words)
    for grammar in GRAMMARS.values():
        for word in grammar[key]:
            assert vc._normalized(word) in words


def test_every_locale_answers_every_command_with_known_placeholders():
    """Each locale has every reply a command can need, using only fillable fields.

    Promised by ``async_run_command`` indexing ``replies[...]`` and formatting
    with only the fields its callers pass.
    """
    needed = {
        *vc.COMMANDS,
        "back_none",
        "screen_brightest",
        "screen_dimmest",
        "screen_dark",
        "volume_max",
        "volume_min",
        "page_unknown",
        "panel_unknown",
        "panel_ambiguous",
        "not_a_panel",
        "panel_unavailable",
        "panel_refused",
        "panel_locked",
        "needs_update",
    }
    for language, grammar in GRAMMARS.items():
        replies = grammar["responses"]
        assert needed <= set(replies), language
        for key in needed:
            names = {
                name for _, name, _, _ in string.Formatter().parse(replies[key]) if name
            }
            assert names <= FIELDS.get(key, set()), (language, key)


def _run_screen_step(command, screen):
    sent = []

    async def fake_send(hass, session, channel, value):
        sent.append((channel, value))

    session = SimpleNamespace(
        observations={"screen": SimpleNamespace(state=STATE_KNOWN, value=screen)}
    )
    replies = GRAMMARS["en"]["responses"]
    with patch.object(vc, "async_send_command", fake_send):
        done, _ = asyncio.run(vc._async_step_screen(None, session, command, replies))
    return done, sent


@settings(max_examples=40)
@given(st.integers(0, 255), st.sampled_from(["screen_brighter", "screen_dimmer"]))
def test_screen_step_moves_the_right_way_and_never_below_minimum(level, command):
    """A lit-screen step changes brightness in its direction, never under the minimum.

    Promised by ``_async_step_screen`` ("never down to off") and
    ``MIN_SCREEN_BRIGHTNESS``; a refused step sends nothing.
    """
    done, sent = _run_screen_step(command, {"on": True, "brightness": level})
    if not done:
        assert sent == []
        return
    ((channel, value),) = sent
    assert channel == "screen"
    target = value["brightness"]
    assert vc.MIN_SCREEN_BRIGHTNESS <= target <= 255
    if command == "screen_brighter":
        assert target > level
    else:
        assert target < level


@given(st.sampled_from(["screen_brighter", "screen_dimmer"]))
def test_dark_screen_dimmer_is_refused_and_brighter_wakes(command):
    """On a dark screen dimmer is refused, brighter wakes it.

    Promised by the ``_async_step_screen`` docstring ("a dark screen wakes").
    """
    done, sent = _run_screen_step(command, {"on": False, "brightness": 100})
    if command == "screen_dimmer":
        assert (done, sent) == (False, [])
    else:
        assert (done, sent) == (True, [("screen", {"on": True})])
