"""Property tests for the pure history rules in ``panel_assistant.presence_evidence``.

Covers the sensor change normaliser, ON episode extraction, the Auto sleep
evidence classifier and lease suggestion, lux parsing and the per-minute
time-weighted light rows.
"""

from __future__ import annotations

import math
from itertools import pairwise

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import presence_evidence as pe

START = 1_700_000_000_000

raw_state = st.one_of(
    st.sampled_from(["on", "off", "ON", " Off ", "unavailable", "unknown", ""]),
    st.text(max_size=8),
)
rows = st.lists(
    st.tuples(st.integers(START - 3 * pe.DAY_MS, START + 8 * pe.DAY_MS), raw_state),
    max_size=40,
).map(sorted)
states = st.sampled_from([pe.ON, pe.OFF, pe.UNAVAILABLE])
clean = st.lists(st.tuples(st.integers(0, 3 * pe.MINUTE_MS), states), max_size=60).map(
    lambda steps: [
        (START + sum(d for d, _ in steps[: i + 1]), v) for i, (_, v) in enumerate(steps)
    ]
)

# ON/OFF pulses with realistic durations and gaps spread over several days.
pulses = st.lists(
    st.tuples(st.integers(1, 4 * pe.DAY_MS // 20), st.integers(1, 40 * pe.MINUTE_MS)),
    max_size=40,
)


def _history(parts: list[tuple[int, int]]) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = [(START, pe.OFF)]
    at = START
    for gap, length in parts:
        at += gap * 10
        out.append((at, pe.ON))
        at += length
        out.append((at, pe.OFF))
    return out


@given(rows)
def test_transitions_are_clean_ordered_and_clamped(data):
    """Changes stay in the window, in known values and never repeat an instant.

    Promised by ``transitions``: times clamp to the start, a same-instant change
    replaces the earlier one and a change to the held value is dropped.
    """
    out = pe.transitions(data, START)
    assert all(t >= START for t, _ in out)
    assert all(v in (pe.ON, pe.OFF, pe.UNAVAILABLE) for _, v in out)
    for (t1, _), (t2, _) in pairwise(out):
        assert t1 < t2


@given(clean)
def test_episodes_start_on_an_on_after_off_and_end_on_an_off(changes):
    """Each episode is a positive span from an ON change to a later OFF change.

    Promised by ``episodes``: an ON counts only after a known OFF, and an open or
    unavailable interval never becomes an episode.
    """
    found = pe.episodes(changes)
    ons = {t for t, v in changes if v == pe.ON}
    offs = {t for t, v in changes if v == pe.OFF}
    prev_end = None
    for start, end in found:
        assert start < end
        assert start in ons
        assert end in offs
        if prev_end is not None:
            assert start >= prev_end
        prev_end = end
    assert len(found) <= sum(1 for _, v in changes if v == pe.OFF)


@given(clean)
def test_evidence_is_consistent_with_its_episodes(changes):
    """Evidence counts the episodes, bounds the lease and gates eligibility.

    Promised by ``Evidence`` and ``evidence``: no episodes is insufficient with
    the minimum lease, ``eligible`` means not insufficient, and the lease stays
    between ``MIN_LEASE_MS`` and ``MAX_LEASE_MS``.
    """
    result = pe.evidence(changes)
    found = pe.episodes(changes)
    assert result.eligible == (result.behaviour != pe.BEHAVIOUR_INSUFFICIENT)
    assert pe.MIN_LEASE_MS <= result.suggested_lease_ms <= pe.MAX_LEASE_MS
    if not found:
        assert result == pe.INSUFFICIENT
    else:
        assert result.episodes == len(found)
    if result.behaviour in (pe.BEHAVIOUR_INSUFFICIENT, pe.BEHAVIOUR_SUSTAINED):
        assert result.suggested_lease_ms == pe.MIN_LEASE_MS


@given(pulses)
def test_evidence_classifies_any_on_off_history(parts):
    """Any ON/OFF history classifies to one of the four behaviours.

    Promised by ``evidence``: any episode history classifies to one of the four
    behaviours with an episode count equal to the pulses seen.
    """
    result = pe.evidence(_history(parts))
    assert result.behaviour in (
        pe.BEHAVIOUR_PULSE,
        pe.BEHAVIOUR_SUSTAINED,
        pe.BEHAVIOUR_MIXED,
        pe.BEHAVIOUR_INSUFFICIENT,
    )
    assert result.episodes == len(parts)


@given(st.integers(1, 20), st.integers(60_000, 300_000), st.integers(2, 55))
def test_regular_short_pulses_over_days_are_pulse_with_gap_lease(n, length, gap_min):
    """Many equal short pulses over several days are a pulse source.

    Promised by ``evidence``: recurring, short and tight episodes over at least
    two days are ``pulse`` and the lease is the 80th percentile gap plus two
    minutes, clamped to the lease range.
    """
    gap = gap_min * pe.MINUTE_MS
    changes: list[tuple[int, str]] = [(START, pe.OFF)]
    at = START
    count = 8 + n
    for i in range(count):
        at += gap if i != count // 2 else gap + pe.DAY_MS
        changes.append((at, pe.ON))
        at += length
        changes.append((at, pe.OFF))
    result = pe.evidence(changes)
    assert result.behaviour == pe.BEHAVIOUR_PULSE
    expected = min(max(gap + 2 * pe.MINUTE_MS, pe.MIN_LEASE_MS), pe.MAX_LEASE_MS)
    assert result.suggested_lease_ms == expected


@given(st.floats(0, 10_000_000, allow_nan=False), st.sampled_from(["", " ", "\t"]))
def test_lux_value_round_trips_in_range_readings(value, pad):
    """A printed reading inside the range parses back to the same number.

    Promised by ``lux_value``: a finite reading from 0 to 10,000,000 lux.
    """
    assert pe.lux_value(f"{pad}{value!r}{pad}") == value


@given(st.text(max_size=12))
def test_lux_value_is_none_or_finite_in_range(raw):
    """Any text yields None or a finite reading in range (``lux_value``)."""
    got = pe.lux_value(raw)
    assert got is None or (math.isfinite(got) and 0.0 <= got <= 10_000_000.0)


@given(
    st.one_of(
        st.sampled_from(["nan", "inf", "-inf", "-0.5", "10000001", "unavailable"]),
        st.floats(max_value=-1e-9, allow_nan=False).map(repr),
        st.floats(min_value=10_000_000.5, allow_infinity=False).map(repr),
    )
)
def test_lux_value_refuses_out_of_range_readings(raw):
    """Non-finite, negative, too large or non-numeric text is not light."""
    assert pe.lux_value(raw) is None


lux_rows = st.lists(
    st.tuples(
        st.integers(START - 5 * pe.MINUTE_MS, START + 30 * pe.MINUTE_MS),
        st.one_of(
            st.floats(0, 100_000, allow_nan=False).map(repr),
            st.sampled_from(["unavailable", "unknown", "-1"]),
        ),
    ),
    max_size=15,
).map(sorted)


@given(lux_rows, st.integers(0, 20 * pe.MINUTE_MS), st.integers(0, 20 * pe.MINUTE_MS))
def test_lux_minutes_rows_are_well_formed(data, offset, span):
    """Minute rows are in-window, consistent and never over-cover a minute.

    Promised by ``lux_minutes``: coverage is the milliseconds reported within the
    minute, min, max and last are held values, and the integrals are weighted by
    that time.
    """
    start, end = START + offset, START + offset + span
    out = pe.lux_minutes(data, start, end)
    seen = set()
    total = 0
    for minute, integral, coverage, low, high, last, samples, log_int in out:
        assert minute not in seen
        seen.add(minute)
        assert start // pe.MINUTE_MS <= minute <= max(start, end - 1) // pe.MINUTE_MS
        assert 0 < coverage <= pe.MINUTE_MS
        assert low <= last <= high
        assert samples >= 1
        assert low * coverage - 1e-3 <= integral <= high * coverage + 1e-3 * (1 + high)
        assert log_int <= math.log1p(high) * coverage + 1e-6 * (1 + coverage)
        total += coverage
    assert total <= span


@given(
    st.floats(0, 100_000, allow_nan=False),
    st.integers(0, 59_999),
    st.integers(1, 30 * pe.MINUTE_MS),
)
def test_constant_light_covers_exactly_the_window(value, offset, span):
    """One reading held across a window covers every millisecond of it.

    Promised by ``lux_minutes``: a reading holds until the next one, so a single
    earlier reading fills the whole window with its own value.
    """
    start = START + offset
    out = pe.lux_minutes([(START - pe.MINUTE_MS, repr(value))], start, start + span)
    assert sum(row[2] for row in out) == span
    assert all(row[3] == row[4] == row[5] == value for row in out)


@given(lux_rows)
def test_lux_minutes_empty_when_window_is_empty(data):
    """A window with no length has no rows (``lux_minutes``)."""
    assert pe.lux_minutes(data, START, START) == []


@given(
    st.lists(
        st.tuples(
            st.integers(1, pe.MINUTE_MS), st.sampled_from([pe.ON, pe.UNAVAILABLE])
        ),
        max_size=20,
    ),
    st.integers(1, pe.MINUTE_MS),
)
def test_no_episode_without_a_known_off_first(steps, tail):
    """ON changes seen before any known OFF never open an episode.

    Promised by ``episodes``: an episode counts only after a known OFF, so a
    history of ON and unavailable values ending in OFF has none.
    """
    changes = [
        (START + sum(d for d, _ in steps[: i + 1]), v) for i, (_, v) in enumerate(steps)
    ]
    changes.append(((changes[-1][0] if changes else START) + tail, pe.OFF))
    assert pe.episodes(changes) == []


@given(st.integers(1, pe.MINUTE_MS), st.integers(1, pe.MINUTE_MS))
def test_zero_length_on_is_not_an_episode(lead, d):
    """An ON that is turned OFF at the same instant leaves no episode.

    Promised by ``episodes``: an episode is a ``(start, end)`` span with the end
    after the start.
    """
    at = START + lead
    assert pe.episodes([(START, pe.OFF), (at, pe.ON), (at, pe.OFF)]) == []
    assert pe.episodes([(START, pe.OFF), (at, pe.ON), (at + d, pe.OFF)]) == [
        (at, at + d)
    ]


@given(st.text(max_size=10), st.sampled_from(["", " ", "\n"]))
def test_presence_value_is_three_valued_and_case_blind(raw, pad):
    """Only on and off, any case and padding, survive; anything else is unavailable.

    Promised by ``presence_value``.
    """
    got = pe.presence_value(raw)
    assert got in (pe.ON, pe.OFF, pe.UNAVAILABLE)
    for word in (pe.ON, pe.OFF):
        assert pe.presence_value(pad + word.upper() + pad) == word
    if raw.strip().lower() not in (pe.ON, pe.OFF):
        assert got == pe.UNAVAILABLE


@given(
    st.permutations([5 * pe.MINUTE_MS] * 5 + [20 * pe.MINUTE_MS] * 5),
)
def test_lease_follows_the_eightieth_percentile_gap(gaps):
    """The lease is the 80th percentile (nearest rank) of the gaps plus margin.

    Promised by ``evidence``: with equal short episodes recurring over days, five
    short and five long gaps put the 80th percentile on a long gap.
    """
    length = 2 * pe.MINUTE_MS
    changes: list[tuple[int, str]] = [(START, pe.OFF)]
    at = START
    gap_iter = iter(gaps)
    for i in range(11):
        at += pe.DAY_MS if i == 5 else next(gap_iter) if i else pe.MINUTE_MS
        changes += [(at, pe.ON), (at + length, pe.OFF)]
        at += length
    got = pe.evidence(changes)
    assert got.behaviour == pe.BEHAVIOUR_PULSE
    assert got.suggested_lease_ms == 20 * pe.MINUTE_MS + 2 * pe.MINUTE_MS


@given(st.integers(1, 12))
def test_scattered_recurring_episodes_are_mixed_and_few_are_insufficient(n):
    """Recurring episodes of two lengths are mixed; fewer than eight short ones are not.

    Promised by ``evidence``: recurring over two days without a tight spread is
    ``mixed``; too few short episodes are ``insufficient`` and ineligible.
    """
    changes: list[tuple[int, str]] = [(START, pe.OFF)]
    at = START
    for i in range(2 * n):
        at += pe.DAY_MS // 2 if i == n else 10 * pe.MINUTE_MS
        length = pe.MINUTE_MS if i % 2 else 4 * pe.MINUTE_MS
        changes += [(at, pe.ON), (at + length, pe.OFF)]
        at += length
    got = pe.evidence(changes)
    if 2 * n >= 8:
        assert got.behaviour == pe.BEHAVIOUR_MIXED
        assert got.eligible
    else:
        assert got.behaviour == pe.BEHAVIOUR_INSUFFICIENT
        assert not got.eligible


@given(
    st.lists(
        st.tuples(st.integers(1, 9_000), st.floats(0, 5_000, allow_nan=False)),
        min_size=1,
        max_size=6,
    ),
    st.integers(0, 5_000),
)
def test_lux_minutes_single_minute_aggregates_exactly(steps, tail):
    """Inside one minute the row sums, extremes, last and sample count are exact.

    Promised by ``lux_minutes``: lux-milliseconds weighted by hold time, lowest,
    highest and last value, and how many held values touched the minute.
    """
    base = (START // pe.MINUTE_MS) * pe.MINUTE_MS
    rows_ = []
    at = base
    for gap, value in steps:
        rows_.append((at, repr(value)))
        at += gap
    end = at + tail
    (row,) = pe.lux_minutes(rows_, base, end)
    values = [v for _, v in steps]
    # each reading holds until the next; the last until the window end
    holds = [steps[i][0] for i in range(len(steps) - 1)] + [end - (at - steps[-1][0])]
    assert row[0] == base // pe.MINUTE_MS
    assert row[2] == sum(holds) == end - base
    assert row[3] == min(values)
    assert row[4] == max(values)
    assert row[5] == values[-1]
    assert row[6] == len(values)
    assert math.isclose(row[1], sum(v * h for v, h in zip(values, holds, strict=True)))
