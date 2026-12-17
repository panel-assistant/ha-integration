"""A final newline is not part of a voice identifier or digest."""

import pytest
import voluptuous as vol

from custom_components.panel_assistant import voice


@pytest.mark.parametrize(
    ("schema", "command", "field"),
    [
        (voice.VOICE_STREAM_STOP_SCHEMA, voice.COMMAND_VOICE_STREAM_STOP, "stream_id"),
        (voice.VOICE_PLAYED_SCHEMA, voice.COMMAND_VOICE_PLAYED, "announce_id"),
    ],
)
def test_voice_ids_must_match_in_full(
    schema: vol.Schema, command: str, field: str
) -> None:
    message = {"type": command, "session": "abc", field: "sample"}
    schema(message)
    with pytest.raises(vol.Invalid):
        schema({**message, field: "sample\n"})


def test_wake_word_digest_must_match_in_full() -> None:
    word = {"id": "hey_pickle", "wake_word": "Hey Pickle", "sha256": "a" * 64}
    message = {
        "type": voice.COMMAND_VOICE_CONFIGURATION,
        "session": "abc",
        "enabled": True,
        "wake_words": [word],
        "active": [],
    }
    voice.VOICE_CONFIGURATION_SCHEMA(message)
    word["sha256"] += "\n"
    with pytest.raises(vol.Invalid):
        voice.VOICE_CONFIGURATION_SCHEMA(message)
