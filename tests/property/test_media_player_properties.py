"""Property tests for the pure surface of the panel media player platform.

Covers the state, mute and volume read-outs of ``NativeMediaPlayer``, the
volume write path and its round trip with the read-out, the transport
commands, and the rule for when a volume report re-renders the player.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.components.media_player.const import MediaPlayerState
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import media_player as mod
from custom_components.panel_assistant.media_player import (
    VOLUME_CHANNEL,
    NativeMediaPlayer,
)
from custom_components.panel_assistant.native import NativeEntity
from custom_components.panel_assistant.transport_protocol import STATE_KNOWN

_STATE_NAMES = {
    "idle": MediaPlayerState.IDLE,
    "playing": MediaPlayerState.PLAYING,
    "paused": MediaPlayerState.PAUSED,
    "buffering": MediaPlayerState.BUFFERING,
}


def _read(prop: str, fake):
    return getattr(NativeMediaPlayer, prop).fget(fake)


def _volume_fake(observations):
    session = SimpleNamespace(observations=observations)
    return SimpleNamespace(shown=session)


@given(st.sampled_from(sorted(_STATE_NAMES)), st.booleans())
def test_state_maps_each_reported_state(name, muted):
    """The reported state name maps to its media player state (``state``)."""
    fake = SimpleNamespace(reported_value={"state": name, "muted": muted})
    assert _read("state", fake) is _STATE_NAMES[name]


def test_state_and_mute_are_none_without_a_report():
    """No reported value means unknown state and mute (``NativeMediaPlayer.state``)."""
    fake = SimpleNamespace(reported_value=None)
    assert _read("state", fake) is None
    assert _read("is_volume_muted", fake) is None


@given(
    st.one_of(
        st.booleans(), st.integers(-2, 2), st.text(max_size=3), st.none(), st.just([])
    )
)
def test_mute_is_always_a_bool(muted):
    """``is_volume_muted`` returns a real bool for any reported muted value."""
    fake = SimpleNamespace(reported_value={"state": "idle", "muted": muted})
    result = _read("is_volume_muted", fake)
    assert isinstance(result, bool)
    assert result is bool(muted)


@given(st.integers(0, 100))
def test_volume_level_is_a_fraction_of_the_channel(percent):
    """A known volume channel value is shown as a 0..1 fraction (``volume_level``)."""
    obs = SimpleNamespace(state=STATE_KNOWN, value=percent)
    level = _read("volume_level", _volume_fake({VOLUME_CHANNEL: obs}))
    assert level == percent / 100
    assert 0.0 <= level <= 1.0


@given(
    st.sampled_from(["unknown", "unavailable", "other"]),
    st.integers(0, 100),
)
def test_volume_level_none_unless_known(state, percent):
    """Only a known volume observation yields a level (``volume_level``)."""
    obs = SimpleNamespace(state=state, value=percent)
    assert _read("volume_level", _volume_fake({VOLUME_CHANNEL: obs})) is None


@given(st.sets(st.text(alphabet="abc", min_size=1, max_size=3)))
def test_volume_level_none_when_channel_or_session_missing(others):
    """No session or no volume observation means no level (``volume_level``)."""
    obs = SimpleNamespace(state=STATE_KNOWN, value=50)
    assert _read("volume_level", SimpleNamespace(shown=None)) is None
    fake = _volume_fake({name: obs for name in others if name != VOLUME_CHANNEL})
    assert _read("volume_level", fake) is None


@given(st.integers(0, 100))
def test_volume_write_then_read_round_trips(percent):
    """Setting a displayed level re-sends the same channel percent.

    ``async_set_volume_level`` and ``volume_level`` are inverse views of the
    volume channel's 0..100 value.
    """
    obs = SimpleNamespace(state=STATE_KNOWN, value=percent)
    level = _read("volume_level", _volume_fake({VOLUME_CHANNEL: obs}))
    sent = []

    async def fake_send(hass, session, channel, value):
        sent.append((channel, value))

    fake = SimpleNamespace(hass=object(), session=object(), shown=None, _asked=None)
    with patch.object(mod, "async_send_command", fake_send):
        asyncio.run(NativeMediaPlayer.async_set_volume_level(fake, level))
    assert sent == [(VOLUME_CHANNEL, percent)]


@given(st.booleans())
def test_mute_command_carries_the_flag(mute):
    """``async_mute_volume`` sends a mute action with the requested flag."""
    sent = []

    async def command(value):
        sent.append(value)

    fake = SimpleNamespace(async_command=command)
    asyncio.run(NativeMediaPlayer.async_mute_volume(fake, mute))
    assert sent == [{"action": "mute", "muted": mute}]


@given(st.sampled_from(["media_play", "media_pause", "media_stop"]))
def test_transport_commands_send_their_action(method):
    """Play, pause and stop send resume, pause and stop (docstrings of each)."""
    expected = {
        "media_play": "resume",
        "media_pause": "pause",
        "media_stop": "stop",
    }[method]
    sent = []

    async def command(value):
        sent.append(value)

    fake = SimpleNamespace(async_command=command)
    asyncio.run(getattr(NativeMediaPlayer, f"async_{method}")(fake))
    assert sent == [{"action": expected}]


@given(
    st.sets(st.sampled_from([VOLUME_CHANNEL, "own", "x", "y"])),
)
def test_volume_report_rerenders_unless_own_channel_does(channels):
    """A volume report re-renders the player unless its own channel already will.

    The base ``_observed`` handles the own channel (``NativeMediaPlayer._observed``).
    """
    writes = []
    fake = object.__new__(NativeMediaPlayer)
    fake._channel = "own"
    with (
        patch.object(
            NativeMediaPlayer, "async_write_ha_state", lambda s: writes.append(1)
        ),
        patch.object(NativeEntity, "_observed", lambda s, c: None),
    ):
        NativeMediaPlayer._observed(fake, frozenset(channels))
    assert bool(writes) == (VOLUME_CHANNEL in channels and "own" not in channels)
