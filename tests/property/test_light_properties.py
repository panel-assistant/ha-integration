"""Properties of the native light entity's pure behaviour.

Covers ``custom_components/panel_assistant/light.py``: the colour mode a light
reports (plainest declared mode, RGB once a colour was seen, always exactly one
mode), what ``handle_observation`` remembers, the state properties read from a
reported value, the effect offer, and the command value ``async_turn_on`` and
``async_turn_off`` send. The entity is built without a running Home Assistant:
a subclass supplies the reported value and descriptor and records commands.
"""

from __future__ import annotations

import asyncio
from typing import Any

from homeassistant.components.light.const import ColorMode, LightEntityFeature
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.light import NativeLight

MODE_SETS = st.frozensets(
    st.sampled_from([ColorMode.ONOFF, ColorMode.BRIGHTNESS, ColorMode.RGB]),
    min_size=1,
)
BYTE = st.integers(0, 255)
COLOR = st.fixed_dictionaries({"r": BYTE, "g": BYTE, "b": BYTE})
EFFECTS = st.lists(
    st.text("abcdefghij_", min_size=1, max_size=8), unique=True, max_size=5
)


@st.composite
def values(draw: st.DrawFn) -> dict[str, Any]:
    """Return a reported light value, with optional parts present or absent."""
    value: dict[str, Any] = {"on": draw(st.booleans())}
    if draw(st.booleans()):
        value["brightness"] = draw(BYTE)
    if draw(st.booleans()):
        value["color"] = draw(COLOR)
    if draw(st.booleans()):
        value["effect"] = draw(st.text("abcdefghij_", min_size=1, max_size=8))
    return value


class FakeLight(NativeLight):
    """A light with a canned reading and descriptor, recording its commands."""

    def __init__(
        self,
        modes: frozenset[ColorMode],
        value: dict[str, Any] | None = None,
        options: list[str] | None = None,
    ) -> None:
        """Skip registry setup; keep only what light.py reads."""
        self._modes = modes
        self._color_seen = False
        self._value = value
        self._opts = options
        self.sent: list[Any] = []

    @property
    def reported_value(self) -> Any:
        return self._value

    @property
    def descriptor(self) -> dict[str, Any]:
        return {"options": self._opts, "channel": "led"}

    async def async_command(self, value: Any) -> None:
        self.sent.append(value)


@given(modes=MODE_SETS, seen=st.booleans())
def test_color_mode_is_one_plainest_mode(modes: frozenset, seen: bool) -> None:
    """A light is RGB once a colour was seen, else brightness if declared, else
    on/off, and supports exactly that one mode (NativeLight.color_mode)."""
    light = FakeLight(modes)
    light._color_seen = seen
    if seen:
        expected = ColorMode.RGB
    elif ColorMode.BRIGHTNESS in modes:
        expected = ColorMode.BRIGHTNESS
    else:
        expected = ColorMode.ONOFF
    assert light.color_mode is expected
    assert light.supported_color_modes == {expected}


@given(modes=MODE_SETS, value=st.one_of(st.none(), values()))
def test_brightness_hidden_for_onoff_lights(
    modes: frozenset, value: dict[str, Any] | None
) -> None:
    """An on/off-only light reports no brightness; others report the reading
    (NativeLight.brightness)."""
    light = FakeLight(modes, value)
    if value is None or light.color_mode is ColorMode.ONOFF:
        assert light.brightness is None
    else:
        assert light.brightness == value.get("brightness")


@given(
    modes=MODE_SETS,
    readings=st.lists(st.one_of(st.none(), values()), max_size=6),
)
def test_colour_seen_only_by_reported_colour_and_sticky(
    modes: frozenset, readings: list[dict[str, Any] | None]
) -> None:
    """A colour reading marks the light colour-capable only when RGB is
    declared, and nothing later un-marks it (NativeLight.handle_observation)."""
    light = FakeLight(modes)
    expected = False
    for reading in readings:
        light._value = reading
        light.handle_observation()
        if reading is not None and "color" in reading and ColorMode.RGB in modes:
            expected = True
        assert light._color_seen is expected


@given(modes=MODE_SETS, value=st.one_of(st.none(), values()))
def test_state_properties_mirror_reading(
    modes: frozenset, value: dict[str, Any] | None
) -> None:
    """is_on, rgb_color and effect are the reported value, None without one
    (NativeLight.is_on, rgb_color, effect)."""
    light = FakeLight(modes, value)
    if value is None:
        assert light.is_on is None
        assert light.rgb_color is None
        assert light.effect is None
        return
    assert light.is_on is value["on"]
    assert light.effect == value.get("effect")
    if "color" in value:
        c = value["color"]
        assert light.rgb_color == (c["r"], c["g"], c["b"])
    else:
        assert light.rgb_color is None


@given(options=st.one_of(st.none(), EFFECTS))
def test_effects_offered_only_when_declared(options: list[str] | None) -> None:
    """The effect feature and list appear exactly when the panel declared
    options, and list them in order (NativeLight.supported_features, effect_list)."""
    light = FakeLight(frozenset((ColorMode.BRIGHTNESS,)), None, options)
    if options:
        assert light.supported_features == LightEntityFeature.EFFECT
        assert light.effect_list == options
    else:
        assert light.supported_features == LightEntityFeature(0)
        assert light.effect_list is None


@given(
    brightness=st.one_of(st.none(), BYTE, st.floats(0, 255, allow_nan=False)),
    color=st.one_of(
        st.none(), st.tuples(BYTE, BYTE, BYTE), st.tuples(*[st.floats(0, 255)] * 3)
    ),
    effect=st.one_of(st.none(), st.text("abcdefghij_", min_size=1, max_size=8)),
)
def test_turn_on_sends_only_what_was_asked(
    brightness: Any, color: Any, effect: str | None
) -> None:
    """Turn-on sends on=True plus whichever of brightness, colour and effect was
    asked for, as integer channels (NativeLight.async_turn_on)."""
    light = FakeLight(frozenset((ColorMode.RGB,)))
    kwargs: dict[str, Any] = {}
    if brightness is not None:
        kwargs["brightness"] = brightness
    if color is not None:
        kwargs["rgb_color"] = color
    if effect is not None:
        kwargs["effect"] = effect
    asyncio.run(light.async_turn_on(**kwargs))
    expected: dict[str, Any] = {"on": True}
    if brightness is not None:
        expected["brightness"] = int(brightness)
    if color is not None:
        expected["color"] = {"r": int(color[0]), "g": int(color[1]), "b": int(color[2])}
    if effect is not None:
        expected["effect"] = effect
    assert light.sent == [expected]
    assert all(type(v) is int for k, v in light.sent[0].items() if k == "brightness")


def test_turn_off_sends_off() -> None:
    """Turn-off sends exactly on=False (NativeLight.async_turn_off)."""
    light = FakeLight(frozenset((ColorMode.BRIGHTNESS,)))
    asyncio.run(light.async_turn_off())
    assert light.sent == [{"on": False}]
