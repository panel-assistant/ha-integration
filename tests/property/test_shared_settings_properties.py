"""Properties of the pure voice and gesture-grant helpers in ``shared_settings.py``.

Covers ``valid_voice`` (the wire shape of the central voice settings),
``seed_voice`` (the first central voice settings from what panels use),
``differs`` (what a panel gains and loses), ``_saved_voice`` (reading saved
voice settings back) and ``_held`` (reading saved gesture grants back).
"""

from __future__ import annotations

import pytest
import voluptuous as vol
from hypothesis import example, given
from hypothesis import strategies as st

from custom_components.panel_assistant import shared_settings as ss
from custom_components.panel_assistant.gestures import (
    DEFAULTS,
    runs_in_home_assistant,
    valid_action,
)

_WORD = st.from_regex(r"[a-z][a-z0-9_]{0,15}", fullmatch=True)
_WORDS = st.lists(_WORD, min_size=1, max_size=ss.MAX_VOICE_WAKE_WORDS, unique=True)
_PIPELINE = st.text(max_size=ss.MAX_PIPELINE_ID)


@st.composite
def _voice(draw):
    words = draw(_WORDS)
    keys = st.sampled_from(words) | _WORD
    pipelines = draw(st.dictionaries(keys, _PIPELINE, max_size=6))
    return {
        "wake_words": words,
        "pipelines": pipelines,
        "stop_word": draw(st.booleans()),
    }


@st.composite
def _panels(draw):
    count = draw(st.integers(0, 5))
    names = draw(
        st.lists(
            st.sampled_from(["A", "b", "C", "d", "E"]), min_size=count, max_size=count
        )
    )
    panels = []
    for index, name in enumerate(names):
        active = tuple(draw(st.lists(_WORD, max_size=6, unique=True)))
        panels.append(
            ss.VoicePanel(
                entry_id=f"e{index}",
                panel=name,
                active=active,
                pipelines=draw(
                    st.dictionaries(
                        st.sampled_from(active or ("x",)), _PIPELINE, max_size=4
                    )
                ),
                stop_word=draw(st.none() | st.booleans()),
            )
        )
    return panels


@given(_voice())
def test_valid_voice_output_is_normal_and_stable(value):
    """``valid_voice`` keeps words in order, drops stray/blank pipelines, is idempotent.

    Promised by the ``valid_voice`` docstring in ``shared_settings.py``.
    """
    out = ss.valid_voice(value)
    assert out["wake_words"] == value["wake_words"]
    assert out["stop_word"] is value["stop_word"]
    assert set(out["pipelines"]) <= set(out["wake_words"])
    assert all(p.strip() for p in out["pipelines"].values())
    assert ss.valid_voice(out) == out


@given(
    _voice(),
    st.one_of(
        st.just([]),
        st.lists(_WORD, min_size=33, max_size=33, unique=True),
        st.integers(),
        st.none(),
        st.just(["Bad Id"]),
    ),
)
def test_valid_voice_refuses_bad_wake_words(value, bad):
    """Wake words that are not 1..32 distinct valid ids raise ``vol.Invalid``."""
    with pytest.raises(vol.Invalid):
        ss.valid_voice({**value, "wake_words": bad})


@given(_voice(), _WORD)
def test_valid_voice_refuses_duplicate_words_and_non_bool_stop(value, word):
    """Duplicate wake words and a non-boolean stop word raise ``vol.Invalid``."""
    with pytest.raises(vol.Invalid):
        ss.valid_voice({**value, "wake_words": [word, word]})
    with pytest.raises(vol.Invalid):
        ss.valid_voice({**value, "stop_word": 1})


@given(_panels())
def test_seed_voice_is_order_independent_and_valid(panels):
    """``seed_voice`` orders panels by name, so input order never changes the result.

    The result is None only when no panel listens; otherwise it is a valid
    voice holding the union of active words (capped at the limit), and
    ``seed_voice`` documents this in its docstring.
    """
    result = ss.seed_voice(panels)
    assert ss.seed_voice(list(reversed(panels))) == result
    voice, changes = result
    union = {word for panel in panels for word in panel.active}
    if not union:
        assert result == (None, {})
        return
    assert ss.valid_voice(voice) == voice
    assert set(voice["wake_words"]) <= union
    assert len(voice["wake_words"]) == min(len(union), ss.MAX_VOICE_WAKE_WORDS)
    assert voice["stop_word"] == any(p.stop_word is True for p in panels)
    for panel in panels:
        change = changes.get(panel.entry_id)
        expected = ss.differs(panel.panel, panel.active, voice["wake_words"])
        assert change == expected


@given(
    st.lists(_WORD, unique=True, max_size=8), st.lists(_WORD, unique=True, max_size=8)
)
def test_differs_reports_exact_set_differences(own, central):
    """``differs`` is None when the sets agree; else gains and loses are the diffs."""
    out = ss.differs("p", own, central)
    if set(own) == set(central):
        assert out is None
        return
    assert out["panel"] == "p"
    assert out["gains"] == [w for w in central if w not in own]
    assert out["loses"] == [w for w in own if w not in central]
    assert not set(out["gains"]) & set(out["loses"])


_ROW = st.fixed_dictionaries(
    {"panel": st.text(max_size=5)},
    optional={
        "gains": st.lists(st.text(max_size=5) | st.integers(), max_size=3),
        "loses": st.lists(st.text(max_size=5) | st.integers(), max_size=3),
        "dismissed": st.booleans() | st.integers() | st.none(),
    },
)


@given(
    _voice(),
    st.none() | st.text(max_size=8) | st.integers(),
    st.dictionaries(st.text(max_size=4), _ROW, max_size=3),
)
def test_saved_voice_is_stable_and_clean(voice, seeded_at, differed):
    """Saved voice settings read back clean (strings, strict booleans), idempotently.

    Promised by the ``_saved_voice`` docstring and its use when the Store loads.
    """
    saved = {**voice, "seeded_at": seeded_at, "differed": differed}
    out = ss._saved_voice(saved)
    assert out["seeded_at"] == (seeded_at if isinstance(seeded_at, str) else None)
    for row in out["differed"].values():
        assert all(isinstance(w, str) for w in row["gains"] + row["loses"])
        assert isinstance(row["dismissed"], bool)
    assert ss._saved_voice(out) == out


def test_saved_voice_none_is_unseeded():
    """No saved voice means unseeded (None), per the ``_saved_voice`` docstring."""
    assert ss._saved_voice(None) is None


_ACTIONS = st.sampled_from(
    [
        "none",
        "reload",
        "back",
        "ignore",
        "bogus",
        "event",
        "area:lights_on",
        "area:lights_off",
        "script:script.go",
        "automation:automation.a",
        "script:light.x",
        "dashboard:lovelace",
        "camera:camera.c",
        5,
        None,
    ]
) | st.text(max_size=12)
_TRIGGERS = st.sampled_from(sorted(DEFAULTS)) | st.sampled_from(["zz_unknown", "x"])


@given(
    st.dictionaries(
        st.text(max_size=4) | st.just("a"),
        st.dictionaries(
            _TRIGGERS,
            st.lists(_ACTIONS, max_size=4) | st.integers(),
            max_size=4,
        )
        | st.none(),
        max_size=3,
    )
    | st.none()
    | st.integers()
)
@example({"e": {"zz_unknown": ["event"], "edge_top": ["event", "reload"]}})
def test_held_keeps_only_known_triggers_and_ha_actions(saved):
    """``_held`` never raises; keeps only known triggers and valid HA actions."""
    out = ss._held(saved)
    for entry_id, triggers in out.items():
        assert isinstance(saved, dict) and entry_id in saved
        assert triggers
        for trigger, actions in triggers.items():
            assert trigger in DEFAULTS
            assert actions
            assert all(valid_action(a) and runs_in_home_assistant(a) for a in actions)
            assert actions <= set(saved[entry_id][trigger])


@given(
    st.lists(
        st.tuples(
            st.text("aAbBcC", min_size=1, max_size=3),
            st.lists(_WORD, max_size=24, unique=True),
        ),
        min_size=1,
        max_size=4,
        unique_by=lambda item: item[0],
    )
)
def test_seed_voice_lists_words_by_panel_name_and_caps_them(rows):
    """Seeded words follow panels ordered by name (case-insensitive), at most 32.

    Promised by the ``seed_voice`` docstring and ``MAX_VOICE_WAKE_WORDS``.
    """
    panels = [
        ss.VoicePanel(f"e{i}", name, tuple(active), {}, None)
        for i, (name, active) in enumerate(rows)
    ]
    voice, _ = ss.seed_voice(panels)
    expected: list[str] = []
    for panel in sorted(panels, key=lambda p: (p.panel.casefold(), p.entry_id)):
        expected += [w for w in panel.active if w not in expected]
    if not expected:
        assert voice is None
    else:
        assert voice["wake_words"] == expected[: ss.MAX_VOICE_WAKE_WORDS]


@given(
    st.lists(
        st.text("pq", max_size=3),
        min_size=1,
        max_size=4,
    )
)
def test_seed_voice_pipeline_is_first_non_blank_by_panel_name(pipelines):
    """A seeded word's pipeline is the first non-blank one a panel holding it maps.

    Promised by the ``seed_voice`` docstring; panels are taken in name order.
    """
    panels = [
        ss.VoicePanel(f"e{i}", f"n{i}", ("w",), {"w": pipe}, None)
        for i, pipe in enumerate(pipelines)
    ]
    voice, _ = ss.seed_voice(panels)
    first = next((p for p in pipelines if p.strip()), None)
    assert voice["pipelines"] == ({"w": first} if first is not None else {})


@pytest.mark.xfail(
    strict=True,
    reason="A whitespace-only pipeline from an earlier panel hides a later real one.",
)
def test_seed_voice_whitespace_pipeline_does_not_hide_a_later_real_one():
    panels = [
        ss.VoicePanel("e0", "a", ("w",), {"w": " "}, None),
        ss.VoicePanel("e1", "b", ("w",), {"w": "p"}, None),
    ]
    voice, _ = ss.seed_voice(panels)
    assert voice["pipelines"] == {"w": "p"}
