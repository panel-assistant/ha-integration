"""Property tests for the wire validators in ``panel_assistant.transport_protocol``.

Covers the wake clip WAV and upload checks, the typed per-platform value
validators, attribute validation, observation and command result consistency
rules, channel descriptor normalisation and the Bluetooth advert decoding.
"""

from __future__ import annotations

import base64
import hashlib
import math
import struct
from typing import Any

import pytest
import voluptuous as vol
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import transport_protocol as tp
from custom_components.panel_assistant.transport_protocol import (
    COMMAND_RESULT_SCHEMA,
    DESCRIPTOR_SCHEMA,
    MAX_ATTRIBUTES,
    MAX_STRING_LENGTH,
    OBSERVATION_SCHEMA,
    OUTCOME_CODES,
    OUTCOMES,
    OUTCOMES_WITH_CODE,
    ValueRejected,
    _ble_raw,
    _validate_attributes,
    _validate_light,
    _validate_number,
    validate_wake_clip,
    verify_wake_clip,
)


def wav(samples: int, fill: int = 0) -> bytes:
    """Build the one WAV layout a panel records: 16 kHz, mono, 16-bit PCM."""
    data = bytes([fill]) * (samples * 2)
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + len(data),
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        16_000,
        32_000,
        2,
        16,
        b"data",
        len(data),
    )
    return header + data


valid_wavs = st.builds(
    wav,
    st.integers(0, tp.MAX_WAKE_CLIP_DATA_BYTES // 2),
    st.integers(0, 255),
)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@given(valid_wavs)
def test_verify_wake_clip_accepts_a_matching_wav(data: bytes) -> None:
    """A WAV whose size and sha256 match its report is returned unchanged.

    Promised by ``verify_wake_clip`` ("Return uploaded clip bytes that match
    their report").
    """
    assert verify_wake_clip(data, sha(data), len(data)) == data


@given(valid_wavs, st.data())
def test_verify_wake_clip_refuses_a_report_that_does_not_match(
    data: bytes, draw: st.DataObject
) -> None:
    """A wrong size or a wrong digest is refused with ``vol.Invalid``.

    Promised by ``verify_wake_clip`` ("or raise ``vol.Invalid``").
    """
    wrong_size = draw.draw(st.integers(0, 200_000).filter(lambda n: n != len(data)))
    with pytest.raises(vol.Invalid):
        verify_wake_clip(data, sha(data), wrong_size)
    other = draw.draw(st.binary(max_size=64))
    if other != data:
        with pytest.raises(vol.Invalid):
            verify_wake_clip(data, sha(other), len(data))


@given(st.integers(0, 2000), st.integers(0, 43), st.integers(1, 255))
def test_every_wake_clip_header_byte_is_pinned(
    samples: int, index: int, flip: int
) -> None:
    """Changing any one of the 44 header bytes, digest kept honest, is refused.

    Promised by ``_wake_clip_wav`` ("the one WAV layout a panel records"):
    each header field is compared to its single accepted value or to the
    length of the data.
    """
    data = bytearray(wav(samples))
    data[index] ^= flip
    forged = bytes(data)
    with pytest.raises(vol.Invalid):
        verify_wake_clip(forged, sha(forged), len(forged))


@given(st.integers(0, 2000), st.integers(1, 40))
def test_wake_clip_with_trailing_or_missing_audio_is_refused(
    samples: int, extra: int
) -> None:
    """Audio bytes that disagree with the header's data size are refused.

    Promised by ``_wake_clip_wav`` (data size must equal the bytes present).
    """
    data = wav(samples)
    for changed in (data + b"\x00" * extra, data[: max(0, len(data) - extra)]):
        with pytest.raises(vol.Invalid):
            verify_wake_clip(changed, sha(changed), len(changed))


clip_meta = st.fixed_dictionaries(
    {
        "clip": st.binary(min_size=16, max_size=16).map(bytes.hex),
        "recorded_at": st.just("2026-12-01T10:00:00+00:00"),
        "wake_word": st.text(
            st.characters(min_codepoint=32, max_codepoint=126), max_size=64
        ),
        "phrase": st.text(
            st.characters(min_codepoint=32, max_codepoint=126), max_size=128
        ),
        "score": st.floats(0, 1),
        "cutoff": st.floats(0, 1),
        "command_followed": st.booleans(),
        "version_code": st.integers(0, 2**31 - 1),
        "sha256": st.binary(min_size=32, max_size=32).map(bytes.hex),
        "bytes": st.integers(45, tp.MAX_WAKE_CLIP_BYTES),
    }
)


@given(
    clip_meta,
    st.none()
    | st.text(st.characters(min_codepoint=32, max_codepoint=126), max_size=256),
)
def test_validate_wake_clip_splits_size_and_upload_from_metadata(
    meta: dict[str, Any], upload: str | None
) -> None:
    """The size and upload path come out separately; the rest is the metadata.

    Promised by ``validate_wake_clip`` ("Return a reported clip's metadata,
    its WAV size and upload path"). Unknown fields are dropped.
    """
    msg = dict(meta, extra_field="ignored")
    if upload is not None:
        msg["upload"] = upload
    body, size, path = validate_wake_clip(msg)
    assert size == meta["bytes"]
    assert path == upload
    assert body == {k: v for k, v in meta.items() if k != "bytes"}


@given(clip_meta, st.binary(max_size=8))
def test_validate_wake_clip_refuses_audio_in_the_frame(
    meta: dict[str, Any], audio: bytes
) -> None:
    """A frame carrying a ``wav`` key is invalid whatever else it holds.

    Promised by ``validate_wake_clip`` ("a frame that carries it is invalid").
    """
    with pytest.raises(vol.Invalid):
        validate_wake_clip(dict(meta, wav=audio))


numbers = st.integers(-(2**63), 2**63) | st.floats(
    allow_nan=False, allow_infinity=False
)
bounds = st.none() | numbers


@given(
    st.one_of(
        numbers,
        st.just(math.nan),
        st.just(math.inf),
        st.booleans(),
        st.text(),
        st.none(),
    ),
    bounds,
    bounds,
)
def test_number_value_is_accepted_only_finite_and_inside_its_bounds(
    value: Any, low: float | None, high: float | None
) -> None:
    """A number value must be a finite non-bool number inside min and max.

    Promised by ``_validate_number`` and the strict-type note above the scalar
    validators ("``True`` is not a number and "1" is not 1").
    """
    descriptor = {"min": low, "max": high}
    is_number = type(value) in (int, float) and not (
        isinstance(value, float) and not math.isfinite(value)
    )
    in_range = (
        is_number
        and (type(value) is float or abs(value) <= 2**63)
        and (low is None or value >= low)
        and (high is None or value <= high)
    )
    if in_range:
        assert _validate_number(value, descriptor) == value
    else:
        with pytest.raises(ValueRejected):
            _validate_number(value, descriptor)


attribute_values = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-(2**63), 2**63),
    st.floats(allow_nan=False, allow_infinity=False),
    st.text(
        st.characters(min_codepoint=32, max_codepoint=126), max_size=MAX_STRING_LENGTH
    ),
)
attribute_keys = st.from_regex(r"[a-z][a-z0-9_]{0,63}", fullmatch=True)


@given(st.dictionaries(attribute_keys, attribute_values, max_size=MAX_ATTRIBUTES))
def test_valid_attributes_pass_through_and_validation_is_idempotent(
    attributes: dict[str, Any],
) -> None:
    """Well formed attributes are returned as sent; validating again is a no-op.

    Promised by ``_validate_attributes`` (it copies accepted items) and used
    on every observation in ``transport.py``.
    """
    once = _validate_attributes(attributes)
    assert once == attributes
    assert _validate_attributes(once) == once


@given(
    st.dictionaries(attribute_keys, attribute_values, max_size=MAX_ATTRIBUTES),
    st.sampled_from(
        ["bad\x00ctl", "x" * (MAX_STRING_LENGTH + 1), [1], {"a": 1}, math.inf, math.nan]
    ),
)
def test_attributes_with_an_unsupported_value_are_refused_whole(
    attributes: dict[str, Any], bad: Any
) -> None:
    """One bad item (control character, long string, container, NaN) refuses all.

    Promised by ``_validate_attributes`` (every item is checked; none is
    dropped silently).
    """
    attributes = dict(attributes)
    attributes["zz_bad"] = bad
    if len(attributes) > MAX_ATTRIBUTES:
        attributes.pop(next(iter(attributes)))
        attributes["zz_bad"] = bad
    with pytest.raises(ValueRejected):
        _validate_attributes(attributes)


light_dicts = st.fixed_dictionaries(
    {"on": st.booleans()},
    optional={
        "brightness": st.none() | st.integers(0, 255),
        "color": st.none()
        | st.fixed_dictionaries({c: st.integers(0, 255) for c in "rgb"}),
        "effect": st.none() | st.just("rainbow"),
        "junk": st.integers(),
    },
)


@given(light_dicts)
def test_light_value_is_normalised_idempotently_without_unknown_keys(
    light: dict[str, Any],
) -> None:
    """A light keeps only on, brightness, colour and effect; re-validating is stable.

    Promised by ``_validate_light`` (builds a fresh result from named fields).
    """
    descriptor = {"options": None}
    once = _validate_light(light, descriptor)
    assert set(once) <= {"on", "brightness", "color", "effect"}
    assert once["on"] == light["on"]
    assert _validate_light(once, descriptor) == once


@given(
    st.dictionaries(
        st.sampled_from(["on", "brightness"]),
        st.one_of(st.booleans(), st.integers(-1000, 1000)),
    )
)
def test_light_brightness_outside_a_byte_is_refused(light: dict[str, Any]) -> None:
    """Brightness must be an integer from 0 to 255 and ``on`` a real boolean.

    Promised by ``_validate_light`` and ``_byte``.
    """
    light = dict(light)
    ok = type(light.get("on")) is bool
    brightness = light.get("brightness")
    if brightness is not None and not (
        type(brightness) is int and 0 <= brightness <= 255
    ):
        ok = False
    if ok:
        assert _validate_light(light, {"options": None})["on"] == light["on"]
    else:
        with pytest.raises(ValueRejected):
            _validate_light(light, {"options": None})


channels = st.from_regex(r"[a-z][a-z0-9_]{0,47}", fullmatch=True)
codes = st.from_regex(r"[a-z][a-z0-9_]{0,63}", fullmatch=True)
known_values = st.none() | st.integers() | st.text(max_size=8) | st.booleans()


@given(
    channels,
    st.sampled_from([tp.STATE_KNOWN, tp.STATE_UNAVAILABLE, tp.STATE_UNKNOWN]),
    st.none() | codes,
    st.none() | known_values,
    st.booleans(),
)
def test_observation_consistency_rules(
    channel: str, state: str, reason: str | None, value: Any, has_value: bool
) -> None:
    """A known observation needs a value; an unknown one, and only that, has a reason.

    Promised by ``_observation_consistent`` and its error text.
    """
    obs: dict[str, Any] = {"channel": channel, "state": state}
    if reason is not None:
        obs["reason"] = reason
    if has_value:
        obs["value"] = value
    valid = not (state == tp.STATE_KNOWN and not has_value) and (
        (state == tp.STATE_UNKNOWN) == (reason is not None)
    )
    if valid:
        out = OBSERVATION_SCHEMA(obs)
        assert out["refresh"] is False
        assert out["state"] == state
    else:
        with pytest.raises(vol.Invalid):
            OBSERVATION_SCHEMA(obs)


@given(
    st.sampled_from(OUTCOMES),
    st.none() | st.sampled_from(sorted(OUTCOME_CODES)),
)
def test_command_result_code_only_with_refused_or_failed(
    outcome: str, code: str | None
) -> None:
    """Refused and failed results carry a code; every other outcome carries none.

    Promised by ``_outcome_consistent`` and its error text.
    """
    msg: dict[str, Any] = {
        "type": tp.COMMAND_COMMAND_RESULT,
        "session": "abc",
        "command_id": "cmd1",
        "outcome": outcome,
    }
    if code is not None:
        msg["code"] = code
    if (outcome in OUTCOMES_WITH_CODE) == (code is not None):
        assert COMMAND_RESULT_SCHEMA(msg)["outcome"] == outcome
    else:
        with pytest.raises(vol.Invalid):
            COMMAND_RESULT_SCHEMA(msg)


descriptors = st.builds(
    lambda channel, platform, key, suffix, extra: {
        "channel": channel,
        "platform": platform,
        "translation_key": key,
        "unique_suffix": suffix,
        **extra,
    },
    channels,
    st.sampled_from(["sensor", "switch", "text", "binary_sensor"]),
    codes,
    st.from_regex(r"[a-z0-9][a-z0-9_]{0,47}", fullmatch=True),
    st.fixed_dictionaries(
        {},
        optional={
            "enabled_default": st.booleans(),
            "commandable": st.booleans(),
            "unit": st.text(
                st.characters(min_codepoint=33, max_codepoint=126),
                min_size=1,
                max_size=16,
            ),
            "unknown_field": st.integers(),
        },
    ),
)


@given(descriptors)
def test_descriptor_normalisation_drops_unknown_fields_and_is_idempotent(
    descriptor: dict[str, Any],
) -> None:
    """A descriptor gets defaults, loses unknown fields, and a second pass is a no-op.

    Promised by the message schema comment ("Unknown fields are dropped, never
    stored or rejected") and the schema's ``default=`` entries.
    """
    once = DESCRIPTOR_SCHEMA(descriptor)
    assert "unknown_field" not in once
    assert once["family"] is None and once["index"] is None
    assert once["options"] is None
    assert DESCRIPTOR_SCHEMA(once) == once


@given(descriptors, st.integers(0, 5), st.integers(0, 5))
def test_descriptor_refuses_min_above_max_and_non_positive_step(
    descriptor: dict[str, Any], low: int, high: int
) -> None:
    """Min above max, or a step of zero or less, makes the descriptor invalid.

    Promised by ``_descriptor_consistent`` and its error text.
    """
    bounded = dict(descriptor, min=low, max=high)
    if low > high:
        with pytest.raises(vol.Invalid):
            DESCRIPTOR_SCHEMA(bounded)
    else:
        assert DESCRIPTOR_SCHEMA(bounded)["min"] == low
    with pytest.raises(vol.Invalid):
        DESCRIPTOR_SCHEMA(dict(descriptor, step=-low))


@given(st.binary(min_size=1, max_size=255))
def test_ble_raw_round_trips_standard_base64(raw: bytes) -> None:
    """Standard base64 of 1 to 255 bytes decodes back to those bytes.

    Promised by ``_ble_raw`` ("Decode standard base64 of 1 to 255 bytes").
    """
    assert _ble_raw(base64.b64encode(raw).decode()) == raw


@given(st.binary(min_size=256, max_size=400))
def test_ble_raw_refuses_more_than_255_bytes(raw: bytes) -> None:
    """More than 255 decoded bytes is refused, however it is encoded.

    Promised by ``_ble_raw`` ("refusing anything else").
    """
    with pytest.raises(vol.Invalid):
        _ble_raw(base64.b64encode(raw).decode())


@given(st.integers(0, 2000))
def test_wake_clip_with_a_half_sample_is_refused(samples: int) -> None:
    """A WAV whose consistent header declares an odd data size is refused.

    Promised by ``_wake_clip_wav`` (16-bit mono PCM: whole samples only).
    """
    data = wav(samples) + b"\x00"
    data = (
        data[:4]
        + struct.pack("<I", len(data) - 8)
        + data[8:40]
        + struct.pack("<I", len(data) - 44)
        + data[44:]
    )
    with pytest.raises(vol.Invalid):
        verify_wake_clip(data, sha(data), len(data))


@given(
    st.text(max_size=MAX_STRING_LENGTH + 20)
    | st.text(st.characters(min_codepoint=0, max_codepoint=0x9F), max_size=6)
    | st.one_of(st.integers(), st.none(), st.booleans(), st.binary(max_size=4))
)
def test_text_value_is_a_bounded_string_without_control_characters(
    value: Any,
) -> None:
    """A text value is a string of at most 255 characters with no control characters.

    Promised by ``_validate_text`` and the ``_plain_string`` validator.
    """
    descriptor = {"options": None}
    ok = (
        type(value) is str
        and len(value) <= MAX_STRING_LENGTH
        and not any(ord(c) < 32 or ord(c) == 127 for c in value)
    )
    if ok:
        assert tp._validate_text(value, descriptor) == value
    else:
        with pytest.raises(ValueRejected):
            tp._validate_text(value, descriptor)


@given(st.integers(0, MAX_ATTRIBUTES + 10))
def test_attribute_count_is_bounded(count: int) -> None:
    """Up to 32 attributes are accepted and one more is refused.

    Promised by ``_validate_attributes`` and the ``MAX_ATTRIBUTES`` bound.
    """
    attributes = {f"k{i}": i for i in range(count)}
    if count <= MAX_ATTRIBUTES:
        assert _validate_attributes(attributes) == attributes
    else:
        with pytest.raises(ValueRejected):
            _validate_attributes(attributes)


@given(descriptors, st.none() | codes, st.none() | st.integers(0, 10))
def test_descriptor_family_and_index_go_together(
    descriptor: dict[str, Any], family: str | None, index: int | None
) -> None:
    """A descriptor names both a family and an index, or neither.

    Promised by ``_descriptor_consistent`` ("family and index go together").
    """
    msg = dict(descriptor)
    if family is not None:
        msg["family"] = family
    if index is not None:
        msg["index"] = index
    if (family is None) == (index is None):
        out = DESCRIPTOR_SCHEMA(msg)
        assert (out["family"], out["index"]) == (family, index)
    else:
        with pytest.raises(vol.Invalid):
            DESCRIPTOR_SCHEMA(msg)
