"""Property tests for the pure surface of ``panel_assistant.voice``.

Covers the ``voice_configuration`` schema (wake word consistency), the
lenient microphone report, the Sendspin frame decoder, the stream and
announcement identifier patterns, the ``voice_run`` pipeline selection, the
``VoiceConfiguration`` lookups and the ``PipelineColors`` assignment, run
against an in-memory store.
"""

from __future__ import annotations

import asyncio
import base64
from types import SimpleNamespace

import pytest
import voluptuous as vol
from hypothesis import example, given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import voice
from custom_components.panel_assistant.voice import (
    MAX_MICROPHONE_DETAIL,
    MAX_SENDSPIN_FRAME,
    MAX_WAKE_WORDS,
    MICROPHONE_CHECKS,
    MICROPHONE_PRESENCES,
    PIPELINE_COLORS,
    VOICE_CONFIGURATION_SCHEMA,
    VOICE_PLAYED_SCHEMA,
    VOICE_RUN_SCHEMA,
    VOICE_STREAM_READY_SCHEMA,
    VOICE_STREAM_STOP_SCHEMA,
    PipelineColors,
    VoiceConfiguration,
    WakeWord,
    _microphone,
    _sendspin_frame,
)

SESSION = "a" * 32
codes = st.from_regex(r"[a-z][a-z0-9_]{0,15}", fullmatch=True)


def _wake(code: str) -> dict:
    return {"id": code, "wake_word": f"hey {code}"}


@st.composite
def configurations(draw):
    """A configuration whose active list may stray outside what is held."""
    ids = draw(st.lists(codes, max_size=6, unique=True))
    missing = draw(st.lists(codes, max_size=3, unique=True))
    pool = st.sampled_from(ids + missing + ["zz_other"])
    active = draw(st.lists(pool, max_size=6))
    return {
        "type": voice.COMMAND_VOICE_CONFIGURATION,
        "session": SESSION,
        "enabled": True,
        "wake_words": [_wake(i) for i in ids],
        "active": active,
        "missing": missing,
    }


@given(configurations())
def test_configuration_accepts_exactly_consistent_reports(msg):
    """Active wake words must be held or still installing; ids are unique.

    Promised by ``_configuration_consistent`` in voice.py.
    """
    ids = {w["id"] for w in msg["wake_words"]}
    consistent = set(msg["active"]) <= ids | set(msg["missing"])
    if consistent:
        assert VOICE_CONFIGURATION_SCHEMA(msg)["active"] == msg["active"]
    else:
        with pytest.raises(vol.Invalid):
            VOICE_CONFIGURATION_SCHEMA(msg)


@given(codes, st.integers(2, 4))
def test_configuration_refuses_duplicate_wake_word_ids(code, copies):
    """Two held wake words may not share an id (``_configuration_consistent``)."""
    msg = {
        "type": voice.COMMAND_VOICE_CONFIGURATION,
        "session": SESSION,
        "enabled": True,
        "wake_words": [_wake(code)] * copies,
        "active": [],
    }
    with pytest.raises(vol.Invalid):
        VOICE_CONFIGURATION_SCHEMA(msg)


@given(st.integers(MAX_WAKE_WORDS + 1, MAX_WAKE_WORDS + 5))
def test_configuration_refuses_more_than_the_wake_word_bound(count):
    """The wake word list is bounded by MAX_WAKE_WORDS (schema in voice.py)."""
    msg = {
        "type": voice.COMMAND_VOICE_CONFIGURATION,
        "session": SESSION,
        "enabled": True,
        "wake_words": [_wake(f"w{i}") for i in range(count)],
        "active": [],
    }
    with pytest.raises(vol.Invalid):
        VOICE_CONFIGURATION_SCHEMA(msg)


json_scalars = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.text(max_size=300),
    st.lists(st.integers(), max_size=3),
    st.dictionaries(st.text(max_size=3), st.integers(), max_size=3),
)
noisy_text = st.text(
    alphabet=st.one_of(
        st.characters(min_codepoint=0, max_codepoint=31),
        st.sampled_from(["\x7f", " ", "a", "b", "\n"]),
    ),
    max_size=400,
)
long_text = st.integers(150, 300).map(lambda n: "x" * n)
mic_reports = st.one_of(
    json_scalars,
    st.fixed_dictionaries(
        {},
        optional={
            "presence": st.one_of(
                st.sampled_from(sorted(MICROPHONE_PRESENCES)),
                st.sampled_from(sorted(MICROPHONE_CHECKS)),
                st.text(max_size=8),
                json_scalars,
            ),
            "check": st.one_of(
                st.sampled_from(sorted(MICROPHONE_CHECKS)),
                st.sampled_from(sorted(MICROPHONE_PRESENCES)),
                st.text(max_size=8),
                json_scalars,
            ),
            "detail": st.one_of(noisy_text, long_text, json_scalars),
        },
    ),
)


@example({"detail": "ab\x01cd\x00e"})
@example({"detail": " \x07 "})
@given(mic_reports)
def test_microphone_report_never_refuses_and_stays_bounded(value):
    """The microphone report is read leniently (``_microphone`` docstring).

    Unknown values become None, and detail has no control characters, is
    trimmed and is at most MAX_MICROPHONE_DETAIL long.
    """
    result = _microphone(value)
    if type(value) is not dict:
        assert result is None
        return
    assert result.presence is None or result.presence in MICROPHONE_PRESENCES
    assert result.check is None or result.check in MICROPHONE_CHECKS
    presence, check = value.get("presence"), value.get("check")
    known_presence = type(presence) is str and presence in MICROPHONE_PRESENCES
    known_check = type(check) is str and check in MICROPHONE_CHECKS
    assert result.presence == (presence if known_presence else None)
    assert result.check == (check if known_check else None)
    detail = value.get("detail")
    if type(detail) is str and detail.strip() and detail == "x" * len(detail):
        assert result.detail == detail[:MAX_MICROPHONE_DETAIL]
    if result.detail is not None:
        assert result.detail
        assert len(result.detail) <= MAX_MICROPHONE_DETAIL
        assert not any(ord(c) < 32 or ord(c) == 127 for c in result.detail)
        assert result.detail == result.detail.strip()


@given(st.binary(max_size=MAX_SENDSPIN_FRAME))
@settings(max_examples=25)
def test_sendspin_frame_round_trips_base64(data):
    """A base64 Sendspin message decodes to its bytes (``_sendspin_frame``)."""
    assert _sendspin_frame(base64.b64encode(data).decode()) == data


@given(st.integers(1, 2000))
def test_sendspin_frame_refuses_a_message_over_one_noise_frame(extra):
    """One Sendspin message is at most 64 KiB (``MAX_SENDSPIN_FRAME``)."""
    data = b"\0" * (MAX_SENDSPIN_FRAME + extra)
    with pytest.raises(vol.Invalid):
        _sendspin_frame(base64.b64encode(data).decode())


@given(st.one_of(json_scalars, st.text(alphabet="AB=!_- \n", max_size=20)))
def test_sendspin_frame_only_raises_invalid(value):
    """A bad frame is always ``vol.Invalid``, never another exception."""
    try:
        out = _sendspin_frame(value)
    except vol.Invalid:
        return
    assert isinstance(out, bytes)
    assert base64.b64encode(out).decode().rstrip("=") == value.rstrip("=")


@given(st.text(max_size=80).filter(lambda s: not s.endswith("\n")))
def test_stream_ids_follow_the_identifier_pattern(stream_id):
    """A stream id is 1-64 of letters, digits, underscore, hyphen.

    ``STREAM_ID_PATTERN`` in voice.py; ready and stop share it.
    """
    msg = {"session": SESSION, "stream_id": stream_id}
    ok = (
        1 <= len(stream_id) <= 64
        and stream_id.isascii()
        and all(c.isalnum() or c in "_-" for c in stream_id)
    )
    for schema, kind in (
        (VOICE_STREAM_STOP_SCHEMA, voice.COMMAND_VOICE_STREAM_STOP),
        (VOICE_STREAM_READY_SCHEMA, voice.COMMAND_VOICE_STREAM_READY),
    ):
        if ok:
            assert schema({**msg, "type": kind})["stream_id"] == stream_id
        else:
            with pytest.raises(vol.Invalid):
                schema({**msg, "type": kind})


@given(st.text(max_size=70))
def test_voice_run_pipeline_selection_is_non_blank_and_bounded(pipeline_id):
    """A ``voice_run`` pipeline_id is a bounded, non-blank plain string.

    Promised by ``VOICE_RUN_SCHEMA``; blank would mean no selection.
    """
    msg = {
        "type": voice.COMMAND_VOICE_RUN,
        "session": SESSION,
        "pipeline_id": pipeline_id,
    }
    ok = (
        len(pipeline_id) <= 64
        and pipeline_id.strip() != ""
        and not any(ord(c) < 32 or ord(c) == 127 for c in pipeline_id)
    )
    if ok:
        assert VOICE_RUN_SCHEMA(msg)["pipeline_id"] == pipeline_id
    else:
        with pytest.raises(vol.Invalid):
            VOICE_RUN_SCHEMA(msg)


@given(
    st.lists(codes, max_size=6, unique=True),
    st.lists(codes, max_size=8),
    st.lists(st.tuples(codes, st.text(max_size=8)), max_size=4),
)
def test_listening_is_the_active_held_wake_words_in_order(ids, active, phrases):
    """``listening`` is the active wake words the panel holds, in active order.

    ``phrase`` finds a held wake word's phrase and is None for others.
    """
    words = tuple(WakeWord(i, f"p {i}", ("en",)) for i in ids)
    config = VoiceConfiguration(True, words, tuple(active), {})
    assert config.listening == tuple(a for a in active if a in ids)
    for i in ids:
        assert config.phrase(i) == f"p {i}"
    for other, _ in phrases:
        if other not in ids:
            assert config.phrase(other) is None
    assert config.phrase(None) is None


class _MemoryStore:
    saved: dict | None = None

    def __init__(self, hass, version, key):
        pass

    async def async_load(self):
        return _MemoryStore.saved

    def async_delay_save(self, data_func, delay):
        _MemoryStore.saved = data_func()


def _colors(monkeypatch, saved=None):
    monkeypatch.setattr(voice, "Store", _MemoryStore)
    _MemoryStore.saved = saved
    return PipelineColors(SimpleNamespace())


pipeline_ids = st.text(
    alphabet=st.characters(min_codepoint=97, max_codepoint=122), min_size=1, max_size=4
)


@given(st.lists(st.lists(pipeline_ids, max_size=12), min_size=1, max_size=5))
@settings(max_examples=30)
def test_pipeline_colours_are_stable_and_spread(batches):
    """A pipeline's colour never moves and new ones take the least used colour.

    Promised by the ``PipelineColors`` docstring; the first few are all
    different.
    """
    monkeypatch = pytest.MonkeyPatch()
    try:
        colors = _colors(monkeypatch)

        async def run():
            seen: dict[str, str] = {}
            for batch in batches:
                out = await colors.async_colors(batch)
                assert set(out) == set(batch)
                for pid, colour in out.items():
                    assert colour in PIPELINE_COLORS
                    assert seen.setdefault(pid, colour) == colour
            return seen

        seen = asyncio.run(run())
    finally:
        monkeypatch.undo()
    counts = [list(seen.values()).count(c) for c in PIPELINE_COLORS]
    if len(seen) <= len(PIPELINE_COLORS):
        assert max(counts) <= 1
    assert max(counts) - min(counts) <= 1


@given(
    st.dictionaries(
        pipeline_ids,
        st.one_of(
            st.integers(-3, len(PIPELINE_COLORS) + 3), st.text(max_size=2), st.none()
        ),
        max_size=6,
    )
)
@settings(max_examples=30)
def test_pipeline_colours_restore_valid_stored_assignments(stored):
    """A stored assignment is kept; an invalid one is ignored and reassigned.

    ``PipelineColors.async_colors`` keeps an int index that names a palette
    colour; with nothing valid stored, pipelines take the palette in order.
    """
    monkeypatch = pytest.MonkeyPatch()
    try:
        colors = _colors(monkeypatch, {"pipelines": stored})
        out = asyncio.run(colors.async_colors(list(stored)))
    finally:
        monkeypatch.undo()
    valid = {
        p: i
        for p, i in stored.items()
        if type(i) is int and 0 <= i < len(PIPELINE_COLORS)
    }
    for pid, index in valid.items():
        assert out[pid] == PIPELINE_COLORS[index]
    if not valid:
        assert list(out.values()) == list(PIPELINE_COLORS[: len(stored)])


@given(st.text(max_size=80).filter(lambda s: not s.endswith("\n")))
def test_played_announce_id_follows_the_identifier_pattern(announce_id):
    """An announcement id is 1-64 of letters, digits, underscore, hyphen.

    ``_ANNOUNCE_ID_PATTERN`` guards ``VOICE_PLAYED_SCHEMA`` in voice.py.
    """
    msg = {
        "type": voice.COMMAND_VOICE_PLAYED,
        "session": SESSION,
        "announce_id": announce_id,
    }
    ok = (
        1 <= len(announce_id) <= 64
        and announce_id.isascii()
        and all(c.isalnum() or c in "_-" for c in announce_id)
    )
    if ok:
        assert VOICE_PLAYED_SCHEMA(msg)["announce_id"] == announce_id
    else:
        with pytest.raises(vol.Invalid):
            VOICE_PLAYED_SCHEMA(msg)
