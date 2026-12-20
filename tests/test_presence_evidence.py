"""A week of history reads the same in Panel Assistant as it did on the panel.

The cases are the panel app's own (``HaPresenceProtocolTest`` and
``HaAmbientHistoryProtocolTest``), so the evidence and minute rows Panel
Assistant sends are the ones the panel used to work out for itself.
"""

from __future__ import annotations

import math

import pytest

from custom_components.panel_assistant import presence_evidence as pe

MINUTE = 60_000


def _gaps(gap_minutes: list[int]) -> list[tuple[int, str]]:
    cursor = 23 * 60 * MINUTE
    changes = [(cursor, pe.OFF)]
    for index in range(len(gap_minutes) + 1):
        changes.append((cursor, pe.ON))
        cursor += MINUTE
        changes.append((cursor, pe.OFF))
        if index < len(gap_minutes):
            cursor += gap_minutes[index] * MINUTE
    return changes


def test_fixed_short_episodes_are_pulse_like_with_a_bounded_lease() -> None:
    changes = [(0, pe.OFF)]
    for index in range(10):
        start = index * 20 * MINUTE + (index // 5) * pe.DAY_MS
        changes += [(start + MINUTE, pe.ON), (start + 2 * MINUTE, pe.OFF)]

    evidence = pe.evidence(sorted(changes))

    assert evidence.behaviour == pe.BEHAVIOUR_PULSE
    assert evidence.eligible
    assert pe.MIN_LEASE_MS <= evidence.suggested_lease_ms <= pe.MAX_LEASE_MS


def test_the_lease_is_the_eightieth_percentile_gap_plus_two_minutes() -> None:
    evidence = pe.evidence(_gaps([5, 6, 7, 8, 9, 10, 11, 12, 20, 30]))

    assert evidence.behaviour == pe.BEHAVIOUR_PULSE
    assert evidence.suggested_lease_ms == 14 * MINUTE


def test_sparse_gaps_take_the_nearest_rank_and_cap_at_an_hour() -> None:
    evidence = pe.evidence(_gaps([5, 5, 60, 61, 61, 61, 61]))

    assert evidence.behaviour == pe.BEHAVIOUR_PULSE
    assert evidence.suggested_lease_ms == 60 * MINUTE


def test_open_and_unavailable_intervals_never_become_episodes() -> None:
    changes = [
        (0, pe.ON),
        (5_000, pe.OFF),
        (10_000, pe.ON),
        (12_000, pe.UNAVAILABLE),
        (20_000, pe.OFF),
        (30_000, pe.ON),
        (35_000, pe.OFF),
    ]

    assert pe.episodes(changes) == [(30_000, 35_000)]
    assert not pe.evidence(changes).eligible


def test_long_episodes_on_two_days_are_sustained_with_the_floor_lease() -> None:
    changes = [(0, pe.OFF)]
    for day in (0, 1, 1):
        start = day * pe.DAY_MS + len(changes) * 60 * MINUTE
        changes += [(start, pe.ON), (start + 30 * MINUTE, pe.OFF)]

    evidence = pe.evidence(changes)

    assert evidence.behaviour == pe.BEHAVIOUR_SUSTAINED
    assert evidence.suggested_lease_ms == pe.MIN_LEASE_MS


def test_recurring_but_scattered_episodes_are_mixed() -> None:
    # Short but uneven episodes over two days: not tight enough to be pulses,
    # none long enough to count as sustained.
    changes = [(0, pe.OFF)]
    cursor = 0
    for index, minutes in enumerate((1, 1, 1, 1, 2, 4, 5, 5)):
        cursor += pe.DAY_MS if index == 4 else 20 * MINUTE
        changes += [(cursor, pe.ON), (cursor + minutes * MINUTE, pe.OFF)]
        cursor += minutes * MINUTE

    evidence = pe.evidence(changes)

    assert evidence.behaviour == pe.BEHAVIOUR_MIXED
    assert evidence.eligible


def test_history_is_kept_as_the_panel_kept_it() -> None:
    rows = [(-5, "off"), (1_000, "on"), (1_000, "off"), (2_000, "off"), (3_000, "x")]

    # Clamped to the start; same instant replaces; a repeat is dropped.
    assert pe.transitions(rows, 0) == [
        (0, pe.OFF),
        (1_000, pe.OFF),
        (3_000, pe.UNAVAILABLE),
    ]


def test_minimal_history_preserves_unavailable() -> None:
    rows = [(0, "off"), (1_000, "on"), (2_000, "unavailable")]

    assert [value for _, value in pe.transitions(rows, 0)] == [
        pe.OFF,
        pe.ON,
        pe.UNAVAILABLE,
    ]


def test_light_history_is_a_time_weighted_step_function() -> None:
    start = 1_000 * MINUTE
    rows = pe.lux_minutes(
        [(start - MINUTE, "10"), (start + 90_000, "30")], start, start + 3 * MINUTE
    )

    assert [row[0] for row in rows] == [1_000, 1_001, 1_002]
    assert rows[0][1] / rows[0][2] == pytest.approx(10.0)
    assert rows[1][1] / rows[1][2] == pytest.approx(20.0)
    assert (rows[1][3], rows[1][4]) == (10.0, 30.0)
    assert rows[2][5] == 30.0
    assert all(row[2] == MINUTE for row in rows)
    assert rows[1][6] == 2
    assert rows[1][7] == pytest.approx(
        math.log1p(10) * 30_000 + math.log1p(30) * 30_000
    )


def test_unavailable_light_leaves_a_gap_rather_than_invented_light() -> None:
    start = 1_000 * MINUTE
    rows = pe.lux_minutes(
        [(start, "10"), (start + 30_000, "unavailable"), (start + 90_000, "20")],
        start,
        start + 2 * MINUTE,
    )

    assert [(row[2], row[5]) for row in rows] == [(30_000, 10.0), (30_000, 20.0)]


def test_equal_light_timestamps_are_last_wins() -> None:
    start = 1_000 * MINUTE
    (row,) = pe.lux_minutes([(start, "10"), (start, "40")], start, start + MINUTE)

    assert row[5] == 40.0


@pytest.mark.parametrize("raw", ["-1", "nan", "inf", "10000001", "dark"])
def test_a_reading_out_of_range_is_not_light(raw: str) -> None:
    assert pe.lux_value(raw) is None
