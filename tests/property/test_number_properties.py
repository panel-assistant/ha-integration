"""Property tests for the pure surface of ``number.py``.

Covers the bounds a ``NativeNumber`` reports (declared value, else Home
Assistant's default), the whole-number rule when a value is set, and the input
mode rule (a slider unless the catalogue asks for a box). Home Assistant and the
panel session are replaced by plain fakes.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.components.number import (
    DEFAULT_MAX_VALUE,
    DEFAULT_MIN_VALUE,
    NumberMode,
)
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import contract, number

NUMBER_ENTRIES = [
    e
    for e in contract.CONTRACT["channels"]
    if e["platform"] == "number" and e["family"] is None
]


class _Number(number.NativeNumber):
    """A number whose session and shown descriptor are plain fakes."""

    @property
    def shown(self):
        return None

    @property
    def session(self):
        return SimpleNamespace()


def _descriptor(channel="volume", **extra):
    base = {
        "channel": channel,
        "family": None,
        "platform": "number",
        "unique_suffix": channel,
        "translation_key": channel,
        "index": None,
        "entity_category": None,
        "enabled_default": True,
        "min": None,
        "max": None,
        "step": None,
        "unit": None,
    }
    return base | extra


def _make(descriptor):
    session = SimpleNamespace(did="did1")
    return _Number("entry1", session, descriptor)


bound = st.one_of(
    st.none(),
    st.integers(-(10**6), 10**6),
    st.floats(-1e9, 1e9, allow_nan=False),
)


@given(bound, bound, bound)
def test_declared_bounds_win_and_missing_ones_use_defaults(low, high, step):
    """A declared min, max or step is reported as a float; a missing min or max
    is Home Assistant's default and a missing step stays None.

    Promised by ``native_min_value``, ``native_max_value`` and ``native_step``.
    """
    entity = _make(_descriptor(min=low, max=high, step=step))
    if low is None:
        assert entity.native_min_value == DEFAULT_MIN_VALUE
    else:
        assert entity.native_min_value == float(low)
        assert isinstance(entity.native_min_value, float)
    if high is None:
        assert entity.native_max_value == DEFAULT_MAX_VALUE
    else:
        assert entity.native_max_value == float(high)
        assert isinstance(entity.native_max_value, float)
    if step is None:
        assert entity.native_step is None
    else:
        assert entity.native_step == float(step)


@given(st.floats(allow_nan=False, allow_infinity=False, width=64))
def test_set_value_sends_a_whole_number_as_an_int(value):
    """A whole value goes to the panel as an int, any other as the same float.

    Promised by the ``async_set_native_value`` docstring ("as a whole number
    when it is one").
    """
    sent = []

    async def fake_send(hass, session, channel, payload):
        sent.append((channel, payload))

    entity = _make(_descriptor("screen_off_timeout"))
    with patch(
        "custom_components.panel_assistant.native.async_send_command", fake_send
    ):
        asyncio.run(entity.async_set_native_value(value))

    assert len(sent) == 1
    channel, payload = sent[0]
    assert channel == "screen_off_timeout"
    assert payload == value
    if value.is_integer():
        assert type(payload) is int
    else:
        assert type(payload) is float


@given(st.sampled_from(NUMBER_ENTRIES))
def test_mode_follows_the_catalogue_and_defaults_to_slider(entry):
    """A catalogue number is a box only when its entry asks for one.

    Promised by the ``NativeNumber`` docstring ("A slider unless the catalogue
    asks for a box").
    """
    descriptor = _descriptor(
        entry["channel"],
        translation_key=entry["translation_key"],
        unique_suffix=entry["unique_suffix"],
    )
    expected = NumberMode(entry.get("mode", NumberMode.SLIDER))
    assert _make(descriptor).mode == expected
    if entry.get("mode") != "box":
        assert expected == NumberMode.SLIDER


@given(st.text(min_size=1, max_size=20))
def test_unknown_channel_is_a_slider(channel):
    """A descriptor the catalogue does not know shows as a slider.

    Promised by ``NativeNumber.__init__`` (``(entry or {}).get("mode", ...)``).
    """
    descriptor = _descriptor(channel, translation_key="no_such_key_" + channel)
    assert _make(descriptor).mode == NumberMode.SLIDER
