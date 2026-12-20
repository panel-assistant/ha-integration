"""Property tests for the native event entity's naming and event routing.

Covers ``NativeEvent`` in ``custom_components/panel_assistant/event.py``: how
declared codes are shown (Android key names for the button channel, codes as
declared elsewhere) and which counted events are fired or refused. The entity is
built without Home Assistant; its session lookup, trigger and state write are
replaced by recording stubs.
"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.event import NativeEvent

CODE = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyz_0123456789", min_size=1, max_size=20
)
CODES = st.lists(CODE, max_size=8)
CHANNEL = st.sampled_from(["button", "edge", "gesture", "other"])


class _Probe(NativeEvent):
    """A NativeEvent with no hass: records triggers and state writes."""

    def __init__(self, channel: str, options: list[str] | None) -> None:
        self._channel = channel
        self._descriptor = {"options": options}
        self.fired: list[str] = []
        self.writes = 0

    @property
    def shown(self):  # type: ignore[override]
        return None

    def _trigger_event(self, event_type, event_attributes=None) -> None:
        self.fired.append(event_type)

    def async_write_ha_state(self) -> None:
        self.writes += 1


@given(CHANNEL, CODES)
def test_event_types_show_button_codes_as_android_key_names(channel, codes):
    """Button codes show upper-case, all other channels as declared, in order.

    Promised by the NativeEvent docstring and event_types in event.py.
    """
    shown = _Probe(channel, codes).event_types
    expected = [c.upper() for c in codes] if channel == "button" else list(codes)
    assert shown == expected


def test_event_types_without_options_is_empty():
    """A descriptor with no options declares no event types (event_types)."""
    assert _Probe("button", None).event_types == []


@given(CHANNEL, CODES, CODE, CHANNEL)
def test_handle_event_fires_once_only_for_own_declared_events(
    channel, codes, code, event_channel
):
    """An event fires once, under its shown name, only if it is this channel's
    and declared; anything else changes nothing (NativeEvent._handle_event)."""
    entity = _Probe(channel, codes)
    entity._handle_event(event_channel, code)
    wanted = event_channel == channel and entity._shown(code) in entity.event_types
    if wanted:
        assert entity.fired == [entity._shown(code)]
        assert entity.writes == 1
    else:
        assert entity.fired == []
        assert entity.writes == 0


@given(CODES.filter(bool), st.data())
def test_button_wire_code_fires_android_key_name(codes, data):
    """A declared lowercase wire code on the button channel fires its
    upper-case key name, which is a listed event type (NativeEvent docstring)."""
    code = data.draw(st.sampled_from(codes))
    entity = _Probe("button", codes)
    entity._handle_event("button", code)
    assert entity.fired == [code.upper()]
    assert entity.fired[0] in entity.event_types
