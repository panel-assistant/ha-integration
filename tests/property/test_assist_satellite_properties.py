"""Property tests for the pure surface of the Assist satellite platform.

Covers ``wake_word_pipeline`` (which saved pipeline a wake word speaks through)
and the turn-end event built by ``PanelAssistSatellite._end_event``.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import assist_satellite as mod
from custom_components.panel_assistant.assist_satellite import (
    PanelAssistSatellite,
    wake_word_pipeline,
)

_ids = st.text(alphabet="abcdez_-0123", min_size=0, max_size=4)
_nonblank = _ids.filter(bool)


def _voice(active, pipelines):
    return SimpleNamespace(active=tuple(active), pipelines=pipelines)


def _call(voice, saved, wake_word_id=None, **kwargs):
    pipelines = [SimpleNamespace(id=i) for i in saved]
    with patch.object(mod, "async_get_pipelines", return_value=pipelines):
        return wake_word_pipeline(None, voice, wake_word_id, **kwargs)


@given(st.sets(_ids), st.one_of(st.none(), _ids), st.booleans())
def test_no_voice_configuration_uses_the_preferred_pipeline(saved, word, warn):
    """No voice configuration gives None, the preferred one (wake_word_pipeline)."""
    assert _call(None, saved, word, warn=warn) is None


@given(
    st.lists(_nonblank, max_size=4, unique=True),
    st.dictionaries(_ids, _ids, max_size=5),
    st.one_of(st.none(), _ids),
    st.sets(_ids),
    st.booleans(),
)
def test_result_is_the_mapped_pipeline_only_when_it_still_exists(
    active, mapping, word, saved, warn
):
    """A mapped pipeline is returned only if saved; otherwise None (preferred)."""
    result = _call(_voice(active, mapping), saved, word, warn=warn)
    key = word if word is not None else (active[0] if active else "")
    expected = mapping.get(key or "", "")
    if expected and expected in saved:
        assert result == expected
    else:
        assert result is None


@given(
    st.lists(_nonblank, min_size=1, max_size=4, unique=True),
    st.dictionaries(_nonblank, _nonblank, max_size=5),
    st.sets(_ids),
)
def test_no_wake_word_falls_back_to_the_first_active_one(active, mapping, saved):
    """With no wake word given, the first active wake word's pipeline speaks."""
    voice = _voice(active, mapping)
    assert _call(voice, saved, None) == _call(voice, saved, active[0])


@given(
    st.dictionaries(_nonblank, _nonblank, min_size=1, max_size=5),
    st.sets(_ids),
)
def test_warning_flag_only_logs(mapping, saved):
    """warn=True never changes the result and warns only for a vanished pipeline."""
    word = next(iter(mapping))
    voice = _voice([word], mapping)
    quiet = _call(voice, saved, word)
    with patch.object(mod, "_LOGGER") as log:
        loud = _call(voice, saved, word, warn=True)
    assert loud == quiet
    assert log.warning.called == (mapping[word] not in saved)


@given(
    st.one_of(st.none(), st.text(max_size=8)),
    st.one_of(st.none(), st.text(max_size=8)),
    st.booleans(),
    st.booleans(),
)
def test_end_event_reports_outcome_and_code_only_when_known(
    outcome, code, early, follow_up
):
    """The end event always has kind end; outcome and code appear iff known.

    A reply that started early carries the follow-up decision on the end.
    """
    fake = SimpleNamespace(
        _outcome=outcome,
        _code=code,
        _reply_early=early,
        _continue_conversation=follow_up,
    )
    event = PanelAssistSatellite._end_event(fake)
    assert event["kind"] == "end"
    assert ("outcome" in event) == (outcome is not None)
    assert ("code" in event) == (code is not None)
    assert ("continue_conversation" in event) == early
    if early:
        assert event["continue_conversation"] is follow_up
    if outcome is not None:
        assert event["outcome"] == outcome
    if code is not None:
        assert event["code"] == code
