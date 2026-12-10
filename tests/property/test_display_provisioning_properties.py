"""Properties of ``display_provisioning.py``.

Covers the pure surface: ``recommended_sizing`` (only a well-formed, in-range,
non-privileged recommendation survives), ``font_scale_text`` spelling,
``parse_display_sizing`` and ``parse_display_restore`` (accept the shapes the
shell program prints, refuse anything else), ``DisplayResult.converged`` and the
generated shell commands (nonce framing, wanted values present).
"""

from __future__ import annotations

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from custom_components.panel_assistant import display_provisioning as dp
from custom_components.panel_assistant.display_provisioning import (
    DENSITY_RANGE,
    FONT_SCALE_RANGE,
    DisplayResponseError,
    DisplayResult,
    DisplaySizing,
)

_DENSITIES = st.integers(DENSITY_RANGE[0], DENSITY_RANGE[1])
_FONTS = st.one_of(
    st.integers(1, 1),
    st.floats(
        FONT_SCALE_RANGE[0], FONT_SCALE_RANGE[1], allow_nan=False, allow_infinity=False
    ),
)
_ODD = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-10, 5000),
    st.floats(allow_nan=True, allow_infinity=True),
    st.text(max_size=5),
    st.lists(st.integers(), max_size=2),
)
_NONCE = st.text(
    st.characters(min_codepoint=48, max_codepoint=122, categories=("L", "N")),
    min_size=1,
    max_size=16,
)
_DENSITY_TEXT = st.one_of(
    st.sampled_from(["none", "unknown"]), st.integers(10, 999).map(str)
)
_FONT_TEXT = st.one_of(
    st.just("null"),
    st.integers(0, 99).map(str),
    st.tuples(st.integers(0, 99), st.integers(0, 999999)).map(
        lambda t: f"{t[0]}.{t[1]}"
    ),
)


def _display(density, font, privileged=False):
    return {
        "privileged_sizing": privileged,
        "recommended": {"density": density, "font_scale": font},
    }


@given(density=_ODD, font=_ODD)
def test_recommended_sizing_only_passes_valid_values(density, font):
    """A returned sizing always holds an in-range int density / float scale.

    Promised by ``recommended_sizing`` (None for any shape it does not know)
    and ``DENSITY_RANGE`` / ``FONT_SCALE_RANGE``; bools are never numbers here.
    """
    sizing = dp.recommended_sizing(_display(density, font))
    if sizing is None:
        return
    assert sizing.density is not None or sizing.font_scale is not None
    if sizing.density is not None:
        assert type(density) is int
        assert DENSITY_RANGE[0] <= sizing.density <= DENSITY_RANGE[1]
    else:
        assert density is None
    if sizing.font_scale is not None:
        assert type(font) in (int, float)
        assert FONT_SCALE_RANGE[0] <= sizing.font_scale <= FONT_SCALE_RANGE[1]
        assert type(sizing.font_scale) is float
    else:
        assert font is None


@given(density=_DENSITIES, font=_FONTS)
def test_recommended_sizing_accepts_every_in_range_value(density, font):
    """Every in-range density and text size is returned unchanged."""
    sizing = dp.recommended_sizing(_display(density, font))
    assert sizing == DisplaySizing(density, float(font))


@given(density=_ODD, font=_ODD, privileged=_ODD.filter(lambda v: v is not False))
def test_recommended_sizing_none_unless_privileged_is_false(density, font, privileged):
    """Only an explicit ``privileged_sizing: False`` yields a sizing."""
    assert dp.recommended_sizing(_display(density, font, privileged)) is None
    assert dp.recommended_sizing({"recommended": {"density": 200}}) is None


@given(value=st.floats(0, 99, allow_nan=False, allow_infinity=False))
def test_font_scale_text_never_pads_whole_numbers(value):
    """``font_scale_text`` spells whole numbers without ``.0``."""
    text = dp.font_scale_text(value)
    assert not text.endswith(".0")
    if value == int(value):
        assert text == str(int(value))


@given(density=_DENSITY_TEXT, font=_FONT_TEXT, sizing_density=st.none() | _DENSITIES)
def test_parse_display_sizing_round_trips_without_record(density, font, sizing_density):
    """Well-formed readback lines parse to the same values, record None."""
    sizing = DisplaySizing(sizing_density, None)
    result = dp.parse_display_sizing(
        [f"density={density}", f"font_scale={font}"], sizing
    )
    assert result == DisplayResult(None, density, font, sizing)
    assert result.converged is False


@given(
    old_density=st.sampled_from(["none"]) | st.integers(10, 999).map(str),
    old_font=_FONT_TEXT,
    density=_DENSITY_TEXT,
    font=_FONT_TEXT,
)
def test_parse_display_sizing_round_trips_with_record(
    old_density, old_font, density, font
):
    """Record lines come back as the (density, font) pair that was recorded."""
    sizing = DisplaySizing(None, None)
    lines = [
        f"record:density={old_density}",
        f"record:font_scale={old_font}",
        f"density={density}",
        f"font_scale={font}",
    ]
    result = dp.parse_display_sizing(lines, sizing)
    assert result.record == (old_density, old_font)
    assert (result.density, result.font_scale) == (density, font)
    assert result.converged is True


@given(font=_FONT_TEXT)
def test_parse_display_sizing_refuses_unknown_recorded_density(font):
    """A record whose density is ``unknown`` is never accepted as undo data."""
    lines = [
        "record:density=unknown",
        f"record:font_scale={font}",
        "density=none",
        "font_scale=1",
    ]
    with pytest.raises(DisplayResponseError):
        dp.parse_display_sizing(lines, DisplaySizing(None, None))


@given(nrecords=st.sampled_from([1, 3, 4]))
def test_parse_display_sizing_refuses_wrong_record_counts(nrecords):
    """Anything but zero or two record lines is refused."""
    lines = ["record:density=none"] * nrecords + ["density=none", "font_scale=1"]
    with pytest.raises(DisplayResponseError):
        dp.parse_display_sizing(lines, DisplaySizing(None, None))


@given(extra=st.lists(st.just("density=none"), min_size=1, max_size=3))
def test_parse_display_sizing_refuses_wrong_readback_counts(extra):
    """Anything but two readback lines is refused."""
    sizing = DisplaySizing(None, None)
    with pytest.raises(DisplayResponseError):
        dp.parse_display_sizing(["density=none", "font_scale=1", *extra], sizing)
    with pytest.raises(DisplayResponseError):
        dp.parse_display_sizing(["density=none"], sizing)


@given(density=st.text(max_size=8))
def test_parse_display_sizing_refuses_malformed_values(density):
    """Values outside the printed grammar raise ``DisplayResponseError``."""
    assume(
        density not in ("none", "unknown")
        and not (density.isascii() and density.isdigit() and 2 <= len(density) <= 3)
    )
    with pytest.raises(DisplayResponseError):
        dp.parse_display_sizing(
            [f"density={density}", "font_scale=1"], DisplaySizing(None, None)
        )


@given(scale=st.sampled_from(["1", "1.0", "null"]), density=_DENSITIES)
def test_converged_treats_unset_font_as_one(scale, density):
    """A recommended text size of 1 reads back as ``1``, ``1.0`` or ``null``."""
    sizing = DisplaySizing(density, 1.0)
    result = DisplayResult(("none", "null"), str(density), scale, sizing)
    assert result.converged is True
    other = DisplayResult(("none", "null"), str(density), "1.1", sizing)
    assert other.converged is False


@given(density=_DENSITIES, other=_DENSITIES)
def test_converged_requires_record_and_matching_density(density, other):
    """No record, or a different density, is never converged."""
    sizing = DisplaySizing(density, None)
    assert DisplayResult(None, str(density), "1", sizing).converged is False
    assume(other != density)
    assert DisplayResult(("none", "1"), str(other), "1", sizing).converged is False
    assert DisplayResult(("none", "1"), str(density), "9", sizing).converged is True


@given(nonce=_NONCE, density=st.none() | _DENSITIES, font=st.none() | _FONTS)
def test_sizing_command_frames_nonce_and_carries_values(nonce, density, font):
    """The program is framed by the nonce and names exactly the wanted writes."""
    sizing = DisplaySizing(density, None if font is None else float(font))
    cmd = dp.display_sizing_command(nonce, sizing)
    assert cmd.startswith(f"echo HAPANELD_DISPLAY_BEGIN:{nonce}; ")
    assert cmd.endswith(f"echo HAPANELD_DISPLAY_END:{nonce}:0")
    assert (density is not None) == (f"wm density {density} " in cmd)
    if font is not None:
        assert (
            f"settings put system font_scale {dp.font_scale_text(float(font))} " in cmd
        )
    else:
        assert "settings put system font_scale" not in cmd


@given(nonce=_NONCE)
def test_restore_command_frames_nonce(nonce):
    """The restore program is framed by the nonce and guarded by the record."""
    cmd = dp.display_restore_command(nonce)
    assert cmd.startswith(f"echo HAPANELD_DISPLAY_RESTORE_BEGIN:{nonce}; ")
    assert cmd.endswith(f"echo HAPANELD_DISPLAY_RESTORE_END:{nonce}:0")
    assert f"if [ -f {dp.DISPLAY_RESTORE_RECORD} ]" in cmd


@given(
    lines=st.lists(
        st.sampled_from(["restored", "unrestored", "none", "x", ""]), max_size=3
    )
)
def test_parse_display_restore_accepts_only_one_known_word(lines):
    """Exactly one of the three documented words is accepted."""
    if len(lines) == 1 and lines[0] in ("restored", "unrestored", "none"):
        assert dp.parse_display_restore(lines) == lines[0]
    else:
        with pytest.raises(DisplayResponseError):
            dp.parse_display_restore(lines)
