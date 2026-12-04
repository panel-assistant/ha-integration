"""Group analyzer findings into the sets an owner reads.

Findings the panel learns as it runs (custom cards, templates, strategies) are
only counted. Every other present finding is listed once in a set by type, one
row per dashboard card, so a card with several rules appears once.
"""

from __future__ import annotations

import re
from typing import Any

# Display order. "dashboard" problems cannot be dismissed.
FINDING_SETS = ("dashboard", "area_rule", "broad", "expression", "template", "other")
DISMISSIBLE_SETS = frozenset(FINDING_SETS) - {"dashboard"}
LEARNED = "learned"

_CARD = re.compile(r"(?:views|sections|cards)\[\d+\]")


def finding_set(kind: str) -> str:
    """Return the set a finding type belongs to."""
    if kind == "runtime_coverage":
        return LEARNED
    if kind == "unbounded_selector":
        return "area_rule"
    if kind.startswith("broad_"):
        return "broad"
    if kind == "opaque_expression":
        return "expression"
    if kind.startswith("template_"):
        return "template"
    if kind in ("analysis_unavailable", "result_limit"):
        return "dashboard"
    return "other"


def finding_card(source: str) -> str:
    """Return the card path a finding's source sits in.

    The longest prefix ending in a view, section or card index; a source with
    none (a whole-dashboard finding) is its first segment.
    """
    ends = [match.end() for match in _CARD.finditer(source)]
    return source[: ends[-1]] if ends else source.split(".", 1)[0]


def finding_sets(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarise present finding rows as the learned count and the listed sets."""
    learned = 0
    sets: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.get("present") is not True:
            continue
        key = finding_set(row["type"])
        if key == LEARNED:
            learned += 1
            continue
        entry = sets.setdefault(
            key,
            {
                "set": key,
                "findings": 0,
                "dismissed": True,
                "dismissible": key in DISMISSIBLE_SETS,
                "cards": {},
            },
        )
        entry["findings"] += 1
        entry["dismissed"] = entry["dismissed"] and row.get("acknowledged") is True
        card = (row["view"], finding_card(row["source"]))
        entry["cards"].setdefault(
            card, {"view": card[0], "card": card[1], "findings": []}
        )["findings"].append(row)
    return {
        "learned": learned,
        "sets": [
            {
                **sets[key],
                "dismissed": sets[key]["dismissed"] and sets[key]["dismissible"],
                "cards": list(sets[key]["cards"].values()),
            }
            for key in FINDING_SETS
            if key in sets
        ],
    }
