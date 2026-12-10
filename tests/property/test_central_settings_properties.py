"""Properties of the central settings groups.

Covers ``CentralGroup`` in ``custom_components/panel_assistant/central_settings.py``:
the vote tie-break (``_tied_first``), ``valid``/``valid_value`` (the wire shape),
``choices`` (what every reporting panel accepts) and ``seed`` (the first All
panels values), using a small group declared here.
"""

from __future__ import annotations

from collections import Counter

import pytest
import voluptuous as vol
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.central_settings import (
    CentralGroup,
    CentralPanel,
    _tied_first,
)

KEYS = ("a", "b", "c")
DEFAULTS = {"a": "x", "b": "y", "c": "z"}
VALUES = ["x", "y", "z", "w", "v"]


def _check(key, value):
    if not isinstance(value, str):
        raise vol.Invalid("string expected")
    return value


def _group(**kw):
    return CentralGroup(
        name="demo",
        keys=KEYS,
        defaults=DEFAULTS,
        check=_check,
        read=lambda key, value: value,
        reset_refused="refused",
        **kw,
    )


@st.composite
def panels(draw, min_size=0, max_size=6):
    count = draw(st.integers(min_size, max_size))
    out = []
    for index in range(count):
        values = {
            key: draw(st.sampled_from(VALUES)) for key in KEYS if draw(st.booleans())
        }
        unavailable = frozenset(k for k in KEYS if draw(st.booleans()))
        options = {
            key: tuple(
                draw(
                    st.permutations(VALUES).map(lambda p: p[: draw(st.integers(1, 5))])
                )
            )
            for key in KEYS
            if draw(st.booleans())
        }
        out.append(
            CentralPanel(
                entry_id=f"e{index}",
                panel=draw(
                    st.sampled_from(["Alpha", "alpha", "Beta", "gamma", "Delta"])
                ),
                values=values,
                own=frozenset(),
                unavailable=unavailable,
                options=options,
            )
        )
    return out


@given(
    st.lists(st.sampled_from(VALUES), min_size=1, max_size=12), st.sampled_from(VALUES)
)
def test_tied_first_picks_a_most_used_vote(votes, default):
    """A tie goes to the default, else the first vote (_tied_first)."""
    result = _tied_first(votes, default)
    counts = Counter(votes)
    most = max(counts.values())
    assert counts[result] == most
    tied = [v for v in votes if counts[v] == most]
    assert result == (default if default in tied else tied[0])


@given(st.dictionaries(st.sampled_from((*KEYS, "q")), st.text(max_size=5)))
def test_valid_accepts_exactly_the_key_set(value):
    """valid() returns every key checked and nothing else, or raises (valid)."""
    group = _group()
    if set(value) == set(KEYS):
        assert group.valid(value) == value
        assert group.valid(group.valid(value)) == group.valid(value)
    else:
        with pytest.raises(vol.Invalid):
            group.valid(value)


@given(
    st.text(min_size=1, max_size=4).filter(lambda k: k not in KEYS), st.text(max_size=3)
)
def test_valid_value_refuses_foreign_keys(key, value):
    """A key outside the group is refused (CentralGroup.valid_value)."""
    with pytest.raises(vol.Invalid):
        _group().valid_value(key, value)


@given(panels(), st.sampled_from(KEYS), st.randoms(use_true_random=False))
def test_choices_are_accepted_by_every_reporter(plist, key, rnd):
    """choices() holds what every reporter accepts, in the first one's order;
    with no report only the default (CentralGroup.choices)."""
    group = _group()
    result = group.choices(plist, key)
    reporters = sorted(
        (p for p in plist if key in p.options),
        key=lambda p: (p.panel.casefold(), p.entry_id),
    )
    if not reporters:
        assert result == [DEFAULTS[key]]
        return
    for p in reporters:
        assert set(result) <= set(p.options[key])
    assert result == [
        v
        for v in reporters[0].options[key]
        if all(v in p.options[key] for p in reporters)
    ]
    shuffled = list(plist)
    rnd.shuffle(shuffled)
    assert group.choices(shuffled, key) == result


@given(panels(), st.randoms(use_true_random=False))
def test_seed_is_valid_and_independent_of_panel_order(plist, rnd):
    """seed() is None only without panels, always a valid wire shape, and does not
    depend on the order panels are given (CentralGroup.seed)."""
    group = _group()
    result = group.seed(plist)
    if not plist:
        assert result is None
        return
    assert result is not None
    assert group.valid(result) == result
    shuffled = list(plist)
    rnd.shuffle(shuffled)
    assert group.seed(shuffled) == result


@given(panels(min_size=1))
def test_seed_takes_a_most_used_value_of_the_panels_with_a_say(plist):
    """Per key the seed is the value most panels use, ignoring panels that do not offer
    the key or report none; the default with no vote (CentralGroup.seed)."""
    group = _group()
    result = group.seed(plist)
    for key in KEYS:
        votes = [
            p.values[key]
            for p in plist
            if key not in p.unavailable and p.values.get(key) is not None
        ]
        if not votes:
            assert result[key] == DEFAULTS[key]
        else:
            counts = Counter(votes)
            assert counts[result[key]] == max(counts.values())


@given(panels(min_size=1))
def test_seed_never_sends_a_value_a_reporter_would_refuse(plist):
    """With reported_options, the seeded value is among the choices every panel accepts,
    else the default (CentralGroup.seed)."""
    group = _group(reported_options=("a",))
    result = group.seed(plist)
    assert result["a"] in group.choices(plist, "a") or result["a"] == DEFAULTS["a"]
