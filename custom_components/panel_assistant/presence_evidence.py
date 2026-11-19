"""What a week of recorder history says about a presence or light sensor.

Pure functions, ported from the panel app, which used to read this history
itself: they turn a sensor's state changes into Auto sleep evidence (how its
ON episodes behave and what lease that suggests) or into the per-minute light
rows that seed a panel's adaptive brightness. Times are integer milliseconds,
as on the panel, so both sides agree to the millisecond on the same history.
Nothing here reads Home Assistant; ``presence_sources.py`` reads the recorder
and calls these in the recorder's executor.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Final

ON: Final = "on"
OFF: Final = "off"
UNAVAILABLE: Final = "unavailable"

MINUTE_MS: Final = 60_000
DAY_MS: Final = 24 * 60 * MINUTE_MS
# The window both reads cover, as the panel read it.
HISTORY_WINDOW_MS: Final = 7 * DAY_MS
MIN_LEASE_MS: Final = 10 * MINUTE_MS
MAX_LEASE_MS: Final = 60 * MINUTE_MS
_MIN_PULSE_EPISODES: Final = 8
_MIN_SUSTAINED_EPISODES: Final = 3
_MIN_COVERED_DAYS: Final = 2
_MIN_GAP_EVIDENCE: Final = 3
_MAX_PULSE_DURATION_MS: Final = 5 * MINUTE_MS
_MIN_TIGHT_SPREAD_MS: Final = MINUTE_MS
_LEASE_MARGIN_MS: Final = 2 * MINUTE_MS
_MAX_LUX: Final = 10_000_000.0

BEHAVIOUR_PULSE: Final = "pulse"
BEHAVIOUR_SUSTAINED: Final = "sustained"
BEHAVIOUR_MIXED: Final = "mixed"
BEHAVIOUR_INSUFFICIENT: Final = "insufficient"


@dataclass(frozen=True, slots=True)
class Evidence:
    """One source's 7-day behaviour and the Auto sleep lease it suggests."""

    behaviour: str
    episodes: int
    suggested_lease_ms: int

    @property
    def eligible(self) -> bool:
        """Whether the source may be selected automatically."""
        return self.behaviour != BEHAVIOUR_INSUFFICIENT


INSUFFICIENT: Final = Evidence(BEHAVIOUR_INSUFFICIENT, 0, MIN_LEASE_MS)


def presence_value(raw: str) -> str:
    """``on``, ``off`` or, for anything else, ``unavailable``."""
    value = raw.strip().lower()
    return value if value in (ON, OFF) else UNAVAILABLE


def transitions(
    rows: Iterable[tuple[int, str]], start_ms: int
) -> list[tuple[int, str]]:
    """A sensor's changes as the panel kept them, from ``(at_ms, state)`` rows.

    Each time is clamped to the window start; a change at the same instant
    replaces the one before it; a change to the value already held is dropped.
    """
    out: list[tuple[int, str]] = []
    for at, raw in rows:
        value = presence_value(raw)
        at = max(start_ms, at)
        if out and out[-1][0] == at:
            out[-1] = (at, value)
        elif not out or out[-1][1] != value:
            out.append((at, value))
    return out


def episodes(changes: Sequence[tuple[int, str]]) -> list[tuple[int, int]]:
    """ON episodes as ``(start, end)``; one counts only after a known OFF."""
    known_off = False
    started: int | None = None
    out: list[tuple[int, int]] = []
    for at, value in changes:
        if value == OFF:
            if started is not None and at > started:
                out.append((started, at))
            started = None
            known_off = True
        elif value == ON:
            if known_off and started is None:
                started = at
        else:
            started = None
            known_off = False
    return out


def _percentile(ordered: Sequence[int], fraction: float) -> int:
    return ordered[min(max(int((len(ordered) - 1) * fraction), 0), len(ordered) - 1)]


def _nearest_rank(ordered: Sequence[int], fraction: float) -> int:
    index = math.ceil(len(ordered) * fraction) - 1
    return ordered[min(max(index, 0), len(ordered) - 1)]


def evidence(changes: Sequence[tuple[int, str]]) -> Evidence:
    """Classify a source's episodes and suggest its lease, as the panel did."""
    found = episodes(changes)
    if not found:
        return INSUFFICIENT
    durations = sorted(end - start for start, end in found)
    covered_days = len({start // DAY_MS for start, _ in found})
    median = _percentile(durations, 0.50)
    spread = _percentile(durations, 0.90) - _percentile(durations, 0.10)
    tight = spread <= max(_MIN_TIGHT_SPREAD_MS, median // 2)
    enough_days = covered_days >= _MIN_COVERED_DAYS
    recurring = len(found) >= _MIN_PULSE_EPISODES and enough_days
    pulse = recurring and median <= _MAX_PULSE_DURATION_MS and tight
    long_ones = sum(1 for d in durations if d > _MAX_PULSE_DURATION_MS)
    sustained = long_ones >= _MIN_SUSTAINED_EPISODES and enough_days
    if pulse:
        behaviour = BEHAVIOUR_PULSE
    elif sustained:
        behaviour = BEHAVIOUR_SUSTAINED
    elif recurring:
        behaviour = BEHAVIOUR_MIXED
    else:
        behaviour = BEHAVIOUR_INSUFFICIENT
    suggested = MIN_LEASE_MS
    if behaviour in (BEHAVIOUR_PULSE, BEHAVIOUR_MIXED):
        gaps = sorted(
            gap
            for (_, end), (start, _) in pairwise(found)
            if 1 <= (gap := start - end) <= MAX_LEASE_MS
        )
        if len(gaps) >= _MIN_GAP_EVIDENCE:
            suggested = min(
                max(_nearest_rank(gaps, 0.80) + _LEASE_MARGIN_MS, MIN_LEASE_MS),
                MAX_LEASE_MS,
            )
    return Evidence(behaviour, len(found), suggested)


def lux_value(raw: str) -> float | None:
    """A finite reading from 0 to 10,000,000 lux, else None."""
    try:
        value = float(raw.strip())
    except ValueError:
        return None
    return value if math.isfinite(value) and 0.0 <= value <= _MAX_LUX else None


def lux_minutes(
    rows: Sequence[tuple[int, str]], start_ms: int, end_ms: int
) -> list[list[float | int]]:
    """Time-weighted minute rows of a light sensor, as the panel seeds them.

    Each row is ``[minute, lux_integral, coverage_ms, min, max, last, samples,
    log_integral]``: the minute since the epoch, the lux-milliseconds and the
    milliseconds the sensor reported in it, its lowest, highest and last value,
    how many held values touched it, and the ``ln(1 + lux)``-milliseconds the
    panel's baseline uses. A reading holds until the next one; a value that is
    not a lux reading holds nothing.
    """
    held: list[tuple[int, float | None]] = []
    for at, raw in rows:
        value = lux_value(raw)
        if held and held[-1][0] == at:
            held[-1] = (at, value)
        else:
            held.append((at, value))
    minutes: dict[int, list[float | int]] = {}
    for index, (at, value) in enumerate(held):
        if value is None:
            continue
        cursor = max(start_ms, at)
        until = min(end_ms, held[index + 1][0] if index + 1 < len(held) else end_ms)
        while cursor < until:
            minute = cursor // MINUTE_MS
            duration = min(until, (minute + 1) * MINUTE_MS) - cursor
            row = minutes.get(minute)
            if row is None:
                row = minutes[minute] = [minute, 0.0, 0, value, value, value, 0, 0.0]
            row[1] += value * duration
            row[2] += duration
            row[3] = min(row[3], value)
            row[4] = max(row[4], value)
            row[5] = value
            row[6] += 1
            row[7] += math.log1p(value) * duration
            cursor += duration
    for row in minutes.values():
        row[2] = min(row[2], MINUTE_MS)
    return list(minutes.values())
