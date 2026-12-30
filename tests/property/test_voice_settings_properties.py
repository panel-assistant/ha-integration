"""Property tests for the pure rules in ``panel_assistant.voice_settings``.

Covers the wake-word id validator and the ``voice/set`` command schema, and the
status summary of which panels follow the central voice settings.
"""

from __future__ import annotations

import re
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import voluptuous as vol
from hypothesis import assume, given
from hypothesis import strategies as st

from custom_components.panel_assistant import voice_settings as vs
from custom_components.panel_assistant.shared_settings import (
    MAX_PIPELINE_ID,
    MAX_VOICE_WAKE_WORDS,
)
from custom_components.panel_assistant.transport_protocol import CAPABILITY_VOICE

word_ids = st.from_regex(r"[a-z][a-z0-9_]{0,63}", fullmatch=True)
any_text = st.text(max_size=80)
set_schema = vs.ws_voice_set._ws_schema


def _fullmatch_ok(text: str) -> bool:
    return re.fullmatch(r"[a-z][a-z0-9_]{0,63}", text) is not None


@given(st.integers(62, 66), st.sampled_from("a_9"))
def test_word_id_length_limit(extra, filler):
    """An id is accepted up to 64 characters and refused beyond.

    Promised by ``wake_words.WAKE_WORD_ID`` used as ``voice_settings._WORD_ID``.
    """
    word = "a" + filler * (extra - 1)
    if extra <= 64:
        assert vs._WORD_ID(word) == word
    else:
        try:
            vs._WORD_ID(word)
        except vol.Invalid:
            return
        raise AssertionError("over-long id accepted")


@given(word_ids)
def test_wellformed_word_ids_are_accepted(word):
    """Every id of the documented wake-word shape passes the card's validator.

    Promised by ``wake_words.WAKE_WORD_ID`` and ``voice_settings._WORD_ID``.
    """
    assert vs._WORD_ID(word) == word


@given(st.one_of(any_text, st.integers(), st.none(), st.lists(st.text())))
def test_word_id_validator_refuses_what_the_pattern_refuses(value):
    """The validator accepts only strings of the wake-word id pattern.

    Promised by ``voice_settings._WORD_ID`` built on ``WAKE_WORD_ID``.
    """
    # A trailing newline slips past the pattern's ``$``; kept out of the strategy.
    assume(not (isinstance(value, str) and value.endswith("\n")))
    ok = isinstance(value, str) and _fullmatch_ok(value)
    if ok:
        assert vs._WORD_ID(value) == value
    else:
        try:
            vs._WORD_ID(value)
        except vol.Invalid:
            return
        raise AssertionError(f"accepted {value!r}")


@given(
    st.integers(MAX_VOICE_WAKE_WORDS - 2, MAX_VOICE_WAKE_WORDS + 3).flatmap(
        lambda n: st.lists(word_ids, min_size=n, max_size=n)
    )
)
def test_set_schema_bounds_the_chosen_wake_words(words):
    """A ``wake_words`` list is accepted up to the maximum and refused beyond it.

    Promised by the ``voice/set`` schema in ``voice_settings.ws_voice_set``.
    """
    msg = {"id": 1, "type": "panel_assistant/voice/set", "wake_words": words}
    if len(words) <= MAX_VOICE_WAKE_WORDS:
        assert set_schema(msg)["wake_words"] == words
    else:
        try:
            set_schema(msg)
        except vol.Invalid:
            return
        raise AssertionError("over-long list accepted")


@given(
    st.sets(
        st.sampled_from(["wake_words", "enable", "disable", "wake_word", "stop_word"]),
        min_size=2,
    )
)
def test_set_schema_allows_one_change_at_a_time(keys):
    """Two of the exclusive change keys in one ``voice/set`` message are refused.

    Promised by the ``vol.Exclusive(..., "change")`` keys of ``ws_voice_set``.
    """
    values = {
        "wake_words": ["okay"],
        "enable": "okay",
        "disable": "okay",
        "wake_word": "okay",
        "stop_word": True,
    }
    msg = {"id": 1, "type": "panel_assistant/voice/set"}
    msg.update({key: values[key] for key in keys})
    try:
        set_schema(msg)
    except vol.Invalid:
        return
    raise AssertionError(f"accepted together: {sorted(keys)}")


@given(
    st.integers(MAX_PIPELINE_ID - 2, MAX_PIPELINE_ID + 3).map(lambda n: "p" * n)
    | st.text(max_size=MAX_PIPELINE_ID + 20)
)
def test_set_schema_bounds_the_pipeline_id(pipeline):
    """A pipeline id is a string of at most the maximum pipeline id length.

    Promised by the ``pipeline`` key of ``ws_voice_set`` and ``MAX_PIPELINE_ID``.
    """
    msg = {"id": 1, "type": "panel_assistant/voice/set", "pipeline": pipeline}
    if len(pipeline) <= MAX_PIPELINE_ID:
        assert set_schema(msg)["pipeline"] == pipeline
    else:
        try:
            set_schema(msg)
        except vol.Invalid:
            return
        raise AssertionError("over-long pipeline accepted")


POOL = st.sampled_from(["aa", "bb", "cc"])
names = st.text(
    alphabet=st.characters(codec="ascii", categories=("L", "N")), min_size=1, max_size=6
)


@st.composite
def panels(draw):
    """One connected-panel scenario: its name, session and voice report."""
    name = draw(names)
    kind = draw(st.sampled_from(["nosession", "novoice", "silent", "mic"]))
    if kind == "nosession":
        return name, None
    if kind == "novoice":
        return name, SimpleNamespace(
            capabilities=[], voice=None, voice_central=draw(st.booleans())
        )
    missing = draw(st.lists(POOL, max_size=3))
    microphone = (
        SimpleNamespace(presence="absent")
        if kind == "silent"
        else draw(
            st.one_of(
                st.none(),
                st.sampled_from(["present", "unknown"]).map(
                    lambda p: SimpleNamespace(presence=p)
                ),
            )
        )
    )
    voice = SimpleNamespace(
        microphone=microphone,
        central=draw(st.booleans()),
        missing=missing,
        enabled=draw(st.booleans()),
    )
    return name, SimpleNamespace(
        capabilities=[CAPABILITY_VOICE],
        voice=voice,
        voice_central=draw(st.booleans()),
    )


def _run_status(rows, phrases, available=()):
    entries = [
        SimpleNamespace(entry_id=f"e{i}", title=name)
        for i, (name, _) in enumerate(rows)
    ]
    sessions = {
        f"e{i}": session for i, (_, session) in enumerate(rows) if session is not None
    }
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_entries=lambda domain: entries)
    )
    with (
        patch.object(vs, "async_get_sessions", lambda _h: sessions),
        patch.object(vs, "panel_display_name", lambda _h, e: e.title),
    ):
        return vs._status(hass, phrases, available)


@given(
    st.lists(panels(), max_size=8),
    st.dictionaries(POOL, st.text(max_size=12), max_size=4),
)
def test_status_partitions_microphone_panels_and_sorts_names(rows, phrases):
    """Each microphone panel is in one group, or in none while its voice is off.

    Promised by ``voice_settings._status``: which panels with a microphone
    follow the settings, which wait and which cannot.
    """
    status = _run_status(rows, phrases)
    expected = {"following": [], "waiting": [], "cannot_follow": []}
    microphones = 0
    for name, session in rows:
        voice = getattr(session, "voice", None)
        if (
            session is None
            or CAPABILITY_VOICE not in session.capabilities
            or voice is None
            or (voice.microphone is not None and voice.microphone.presence == "absent")
        ):
            continue
        microphones += 1
        if not session.voice_central:
            expected["cannot_follow"].append(name)
        elif voice.central:
            expected["following"].append(name)
        elif voice.enabled:
            expected["waiting"].append(name)
    assert status["microphones"] == microphones
    for key, names_ in expected.items():
        assert sorted(status[key]) == sorted(names_)
    for key in ("following", "waiting", "cannot_follow"):
        assert status[key] == sorted(status[key], key=str.casefold)
    assert [row["panel"] for row in status["installing"]] == sorted(
        (row["panel"] for row in status["installing"]), key=str.casefold
    )
    assert {row["panel"] for row in status["installing"]} <= set(status["following"])


@given(
    st.lists(panels(), max_size=8),
    st.dictionaries(POOL, st.text(max_size=12), max_size=4),
    st.sets(POOL),
)
def test_status_names_missing_words_by_phrase(rows, phrases, available):
    """Words a following panel lacks are shown by phrase, or by id when unknown.

    Promised by ``voice_settings._status``: ``installing`` rows name the words
    Panel Assistant can send, ``no_copy`` rows the rest.
    """
    status = _run_status(rows, phrases, available)
    expected = {"installing": [], "no_copy": []}
    for name, session in rows:
        if (
            session is not None
            and CAPABILITY_VOICE in session.capabilities
            and session.voice is not None
            and not (
                session.voice.microphone is not None
                and session.voice.microphone.presence == "absent"
            )
            and session.voice_central
            and session.voice.central
            and session.voice.missing
        ):
            for key, sendable in (("installing", True), ("no_copy", False)):
                missing = [
                    w for w in session.voice.missing if (w in available) is sendable
                ]
                if missing:
                    expected[key].append((name, [phrases.get(w, w) for w in missing]))
    for key, wanted in expected.items():
        got = [(row["panel"], row["words"]) for row in status[key]]
        assert sorted(got) == sorted(wanted)


def test_word_id_with_trailing_newline_is_refused():
    """An id outside ``[a-z][a-z0-9_]{0,63}`` is refused, newline included."""
    with pytest.raises(vol.Invalid):
        vs._WORD_ID("a\n")
