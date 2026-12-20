"""Property tests for the built-in renderer settings group.

Covers ``valid_value``, ``panel_value``, ``valid_renderer`` and
``seed_renderer`` in ``panel_assistant.renderer_settings``: what a value must
look like on the wire, how a panel's reported spelling is read back, and how
the first All panels values are seeded from the connected panels.
"""

from __future__ import annotations

import voluptuous as vol
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.renderer_settings import (
    DEFAULTS,
    FULLSCREEN,
    IDLE_RETURN,
    KEYS,
    MAX_IDLE_RETURN,
    NATIVE_KIOSK,
    THEME,
    THEMES,
    RendererPanel,
    panel_value,
    seed_renderer,
    valid_renderer,
    valid_value,
)

valid_values = {
    THEME: st.sampled_from(THEMES),
    IDLE_RETURN: st.integers(0, MAX_IDLE_RETURN),
    FULLSCREEN: st.booleans(),
    NATIVE_KIOSK: st.booleans(),
}
any_key = st.sampled_from(KEYS)
valid_pair = any_key.flatmap(lambda k: st.tuples(st.just(k), valid_values[k]))
junk = st.one_of(
    st.none(),
    st.integers(-5000, 5000),
    st.floats(allow_nan=False),
    st.booleans(),
    st.text(max_size=12),
    st.lists(st.integers(), max_size=2),
)
valid_config = st.fixed_dictionaries(valid_values)


def _casing(text: str, mask: list[bool]) -> str:
    return "".join(
        c.upper() if mask[i % len(mask)] else c.lower() for i, c in enumerate(text)
    )


@given(valid_pair)
def test_valid_value_accepts_valid_unchanged(pair):
    """A value of the right shape is returned as is (``valid_value``)."""
    key, value = pair
    result = valid_value(key, value)
    assert result == value and type(result) is type(value)


@given(st.text(max_size=20).filter(lambda t: t not in THEMES))
def test_unknown_theme_refused(text):
    """Only the four listed theme names are valid (``valid_value`` and
    ``THEMES``)."""
    try:
        valid_value(THEME, text)
    except vol.Invalid:
        return
    raise AssertionError("accepted")


@given(
    st.sampled_from([FULLSCREEN, NATIVE_KIOSK]),
    st.one_of(st.none(), st.integers(), st.text(max_size=6)),
)
def test_flags_refuse_non_booleans(key, value):
    """The on and off keys take only a real boolean (``valid_value``)."""
    try:
        valid_value(key, value)
    except vol.Invalid:
        return
    raise AssertionError("accepted")


@given(
    st.one_of(
        st.sampled_from(["1", "0", "yes", "no", "on", "off", ""]),
        st.text(max_size=8),
    ).filter(lambda t: t.strip().lower() not in ("true", "false"))
)
def test_flags_other_words_unusable(text):
    """A stored word other than true or false is unusable, so None
    (``panel_value``)."""
    assert panel_value(FULLSCREEN, text) is None
    assert panel_value(NATIVE_KIOSK, text) is None


@given(st.integers().filter(lambda n: not 0 <= n <= MAX_IDLE_RETURN))
def test_idle_return_range_refused(minutes):
    """Idle return outside 0 to 1440 whole minutes is refused (``valid_value``)."""
    try:
        valid_value(IDLE_RETURN, minutes)
    except vol.Invalid:
        return
    raise AssertionError("accepted")


@given(st.booleans())
def test_booleans_are_not_minutes(flag):
    """A boolean is not whole minutes, though ``bool`` is an ``int``
    (``valid_value``: ``type(value) is int``)."""
    try:
        valid_value(IDLE_RETURN, flag)
    except vol.Invalid:
        return
    raise AssertionError("accepted")


@given(valid_pair)
def test_panel_value_reads_valid_values_back(pair):
    """A value already in the sent form is read back as itself (``panel_value``)."""
    key, value = pair
    result = panel_value(key, value)
    assert result == value and type(result) is type(value)


@given(any_key, junk)
def test_panel_value_output_is_sendable(key, raw):
    """What ``panel_value`` returns is None or passes ``valid_value``: both
    claim the same value rules (``panel_value``, ``valid_value``)."""
    result = panel_value(key, raw)
    if result is not None:
        assert valid_value(key, result) == result


@given(
    st.sampled_from(THEMES),
    st.lists(st.booleans(), min_size=1, max_size=8),
    st.text(" \t", max_size=3),
)
def test_theme_reads_any_case_and_padding(theme, mask, pad):
    """A stored theme name matches whatever its letter case or padding
    (``panel_value`` for the theme key)."""
    assert panel_value(THEME, pad + _casing(theme, mask) + pad) == theme


@given(st.integers(0, MAX_IDLE_RETURN), st.text(" ", max_size=3), st.integers(0, 3))
def test_idle_return_reads_stored_digits(minutes, pad, zeros):
    """A panel's stored digit string reads as the same whole minutes
    (``panel_value`` for the idle return key)."""
    assert panel_value(IDLE_RETURN, pad + "0" * zeros + str(minutes) + pad) == minutes


@given(st.integers(MAX_IDLE_RETURN + 1, 10**6))
def test_idle_return_out_of_range_string_is_unusable(minutes):
    """A stored string beyond 1440 minutes is unusable, so None
    (``panel_value``)."""
    assert panel_value(IDLE_RETURN, str(minutes)) is None


@given(st.sampled_from([FULLSCREEN, NATIVE_KIOSK]), st.booleans(), st.booleans())
def test_flags_read_stored_words(key, flag, upper):
    """A stored ``true`` or ``false`` word reads as the boolean in any case
    (``panel_value`` for the on and off keys)."""
    word = str(flag).lower()
    assert panel_value(key, f" {word.upper() if upper else word} ") is flag


@given(valid_config)
def test_valid_renderer_round_trips(config):
    """A full valid set of values passes ``valid_renderer`` unchanged."""
    assert valid_renderer(config) == config


@given(valid_config, any_key, st.sampled_from(["drop", "extra"]))
def test_valid_renderer_needs_exactly_the_keys(config, key, how):
    """Missing or additional keys are refused: every key, nothing else
    (``valid_renderer``)."""
    bad = dict(config)
    if how == "drop":
        del bad[key]
    else:
        bad["dashboard_unknown"] = 1
    try:
        valid_renderer(bad)
    except vol.Invalid:
        return
    raise AssertionError("accepted")


def test_defaults_are_valid():
    """The defaults pass the wire check, so an unseeded panel can be sent them."""
    assert valid_renderer(dict(DEFAULTS)) == DEFAULTS


@st.composite
def panels(draw, min_size=0):
    names = draw(
        st.lists(
            st.text("abcdefgh", min_size=1, max_size=3),
            min_size=min_size,
            max_size=6,
            unique=True,
        )
    )
    out = []
    for i, name in enumerate(names):
        values = {}
        unavailable = set()
        for key in KEYS:
            kind = draw(st.sampled_from(["value", "none", "unavailable"]))
            if kind == "value":
                values[key] = draw(valid_values[key])
            elif kind == "unavailable":
                unavailable.add(key)
                values[key] = draw(valid_values[key])
        out.append(
            RendererPanel(
                entry_id=f"e{i}",
                panel=name,
                values=values,
                own=frozenset(),
                unavailable=frozenset(unavailable),
            )
        )
    return out


@given(panels())
def test_seed_is_none_only_without_panels(plist):
    """No panel gives None; any panel gives a valid full set (``seed_renderer``)."""
    seeded = seed_renderer(plist)
    if not plist:
        assert seeded is None
    else:
        assert valid_renderer(seeded) == seeded


@given(panels(min_size=2), st.randoms(use_true_random=False))
def test_seed_ignores_panel_order(plist, rnd):
    """The seed does not depend on the order panels arrive in: it sorts by
    name (``seed_renderer``)."""
    shuffled = list(plist)
    rnd.shuffle(shuffled)
    assert seed_renderer(shuffled) == seed_renderer(plist)


@given(valid_config, st.integers(1, 5))
def test_seed_takes_unanimous_values(config, count):
    """Panels that all report the same values seed exactly those values."""
    plist = [
        RendererPanel(
            entry_id=f"e{i}",
            panel=f"p{i}",
            values=dict(config),
            own=frozenset(),
            unavailable=frozenset(),
        )
        for i in range(count)
    ]
    assert seed_renderer(plist) == config


def _fleet(key, votes, prefix):
    return [
        RendererPanel(
            entry_id=f"{prefix}{i}",
            panel=f"{prefix}{i:02d}",
            values={**DEFAULTS, key: v},
            own=frozenset(),
            unavailable=frozenset(),
        )
        for i, v in enumerate(votes)
    ]


@given(
    any_key.flatmap(lambda k: st.tuples(st.just(k), valid_values[k], valid_values[k])),
    st.integers(2, 4),
    st.integers(1, 3),
)
def test_seed_majority_wins_and_ties_go_to_default(trio, high, low):
    """Per key the value most panels use wins; a tie goes to the default when
    it is among the tied values (``CentralGroup.seed`` via ``seed_renderer``)."""
    key, a, b = trio
    if a == b or low >= high:
        return
    assert seed_renderer(_fleet(key, [b] * low + [a] * high, "m"))[key] == a
    tied = seed_renderer(_fleet(key, [a, b], "t"))[key]
    assert tied == (DEFAULTS[key] if DEFAULTS[key] in (a, b) else a)


@given(valid_config, any_key)
def test_seed_ignores_panels_not_offering_the_key(config, key):
    """A panel that does not offer a key has no say on it
    (``CentralGroup.seed``)."""
    other = {k: v for k, v in config.items()}
    offering = RendererPanel("e0", "a", dict(config), frozenset(), frozenset())
    refusing = RendererPanel("e1", "b", other, frozenset(), frozenset({key}))
    refusing2 = RendererPanel("e2", "c", other, frozenset(), frozenset({key}))
    # two non-offering panels carry a value that would out-vote the offering one
    refusing.values[key] = "x"
    refusing2.values[key] = "x"
    assert seed_renderer([offering, refusing, refusing2])[key] == config[key]
