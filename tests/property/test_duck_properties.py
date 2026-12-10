"""Properties of the volume ducking rules in ``duck.py``.

Covers ``_lower`` (how a sounding player is held down: by level, by mute, or
not at all) and ``RoomDuck._untouched`` (whether a player still sits where the
duck left it) against plain fake states and a fake Home Assistant object.
"""

from __future__ import annotations

from types import SimpleNamespace

from homeassistant.components.media_player import DATA_COMPONENT
from homeassistant.components.media_player.const import (
    ATTR_MEDIA_VOLUME_LEVEL,
    ATTR_MEDIA_VOLUME_MUTED,
    MediaPlayerEntityFeature,
)
from homeassistant.const import ATTR_SUPPORTED_FEATURES
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import duck

_SET = int(MediaPlayerEntityFeature.VOLUME_SET)
_MUTE = int(MediaPlayerEntityFeature.VOLUME_MUTE)
_OTHER_BITS = st.integers(0, 2**22).map(lambda n: n & ~(_SET | _MUTE))
_LEVELS = st.floats(0.0, 1.0, allow_nan=False)
_MUTED = st.sampled_from([True, False, None])


def _state(features: int, level, muted):
    attrs = {ATTR_SUPPORTED_FEATURES: features}
    if level is not None:
        attrs[ATTR_MEDIA_VOLUME_LEVEL] = level
    if muted is not None:
        attrs[ATTR_MEDIA_VOLUME_MUTED] = muted
    return SimpleNamespace(attributes=attrs)


@given(_LEVELS, _MUTED, st.booleans(), _OTHER_BITS)
def test_level_player_is_held_at_the_duck_factor_of_its_level(
    level, muted, can_mute, other
) -> None:
    """A level-settable player keeps its old level and drops to DUCK_FACTOR of it.

    Promised by the ``_Ducked`` docstring and the DUCK_FACTOR comment in duck.py,
    and level wins over mute.
    """
    features = _SET | other | (_MUTE if can_mute else 0)
    held = duck._lower(_state(features, level, muted))
    assert held is not None
    assert held.level == level
    assert held.lowered == level * duck.DUCK_FACTOR
    assert held.lowered <= held.level


@given(st.booleans(), _OTHER_BITS, _MUTED)
def test_player_without_a_level_cannot_be_ducked_by_level(
    can_set, other, muted
) -> None:
    """A level-settable player that reports no level has no level to restore.

    ``_lower`` never invents a level: it falls back to mute only when the
    player can mute and is not already muted, else returns None.
    """
    features = (_SET if can_set else 0) | other
    assert duck._lower(_state(features, None, muted)) is None
    held = duck._lower(_state(features | _MUTE, None, muted))
    if muted is False:
        assert held is not None
        assert held.level is None and held.lowered is None
    else:
        assert held is None


@given(_LEVELS, _MUTED, _OTHER_BITS)
def test_player_that_can_neither_set_nor_mute_is_left_alone(
    level, muted, other
) -> None:
    """A player with neither volume feature is never held (``_lower`` returns None)."""
    assert duck._lower(_state(other, level, muted)) is None


@given(_MUTED, _OTHER_BITS)
def test_mute_only_player_is_ducked_only_when_audibly_unmuted(muted, other) -> None:
    """A mute-only player is muted only if it reports muted is False.

    An already muted (or unreporting) player is not held, so a restore never
    unmutes something the listener muted. Promised by ``_Ducked`` and ``_lower``.
    """
    held = duck._lower(_state(_MUTE | other, None, muted))
    assert (held is not None) == (muted is False)


def _room(state_level, step: float):
    player = SimpleNamespace(volume_step=step)
    state = (
        None
        if state_level == "missing"
        else SimpleNamespace(
            attributes={}
            if state_level is None
            else {ATTR_MEDIA_VOLUME_LEVEL: state_level}
        )
    )
    hass = SimpleNamespace(
        states=SimpleNamespace(get=lambda _entity_id: state),
        data={DATA_COMPONENT: SimpleNamespace(get_entity=lambda _entity_id: player)},
    )
    return duck.RoomDuck(hass, "entry")


_STEPS = st.floats(0.01, 0.5, allow_nan=False)
_MARK = st.one_of(st.none(), _LEVELS)


@given(st.one_of(st.none(), _LEVELS), _MARK, _MARK, _STEPS)
def test_untouched_means_within_half_a_step_of_a_mark(
    level, lowered, old, step
) -> None:
    """A player is untouched iff its level is within half its step of a mark.

    The marks are the lowered level and the old one; a missing level or mark
    never counts. Promised by the ``RoomDuck._untouched`` docstring.
    """
    room = _room(level, step)
    held = duck._Ducked(old, lowered)
    expected = level is not None and any(
        mark is not None and abs(level - mark) <= step / 2 for mark in (lowered, old)
    )
    assert room._untouched("media_player.x", held) is expected
