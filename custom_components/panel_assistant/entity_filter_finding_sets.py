"""Group analyzer findings into the sets an owner reads, and apply set decisions.

Findings the panel learns as it runs (custom cards, templates, strategies) are
only counted. Every other present finding is listed once in a set by type, one
row per dashboard card, so a card with several rules appears once. A retained
acceptance whose finding left the dashboard stays listed so it can be undone,
and a dismissed set still lists the cards that carry such a decision.
"""

from __future__ import annotations

import re
from typing import Any

from .entity_filter_document_schema import _finding_descriptor
from .entity_filter_seed_schema import ManualEditError, _finding_group

# Display order.
FINDING_SETS = ("dashboard", "area_rule", "broad", "expression", "template", "other")
LEARNED = "learned"
CARDS_PAGE = 50

_CARD = re.compile(r"(?:views|sections|cards)\[\d+\]")
_ID = re.compile(r"[a-f0-9]{64}")
_FINDING_ACTIONS = ("acknowledge", "accept", "restore")
_SET_ACTIONS = ("dismiss_set", "show_set")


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


def _decided(row: dict[str, Any]) -> bool:
    return bool(row.get("accepted") or row.get("acceptance_stale"))


def _listed(row: dict[str, Any]) -> bool:
    return row.get("present") is True or _decided(row)


def finding_sets(
    rows: list[dict[str, Any]], pages: dict[str, int] | None = None
) -> dict[str, Any]:
    """Summarise finding rows as the learned count and the listed sets.

    Each set carries its counts; only the sets named in ``pages`` carry a page
    of their cards (at most ``CARDS_PAGE``) from the given offset. ``decided``
    counts the cards holding an Include all; a dismissed set pages only those.
    """
    pages = pages or {}
    learned = 0
    sets: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = finding_set(row["type"])
        if key == LEARNED:
            learned += row.get("present") is True
            continue
        if not _listed(row):
            continue
        entry = sets.setdefault(
            key, {"set": key, "findings": 0, "present": [], "cards": {}}
        )
        if row.get("present") is True:
            entry["findings"] += 1
            entry["present"].append(row.get("acknowledged") is True)
        card = (row["view"], finding_card(row["source"]))
        entry["cards"].setdefault(
            card, {"view": card[0], "card": card[1], "findings": []}
        )["findings"].append(row)
    result = []
    for key in FINDING_SETS:
        if key not in sets:
            continue
        entry = sets[key]
        cards = list(entry["cards"].values())
        decided = [
            card for card in cards if any(_decided(row) for row in card["findings"])
        ]
        dismissed = bool(entry["present"]) and all(entry["present"])
        shown = decided if dismissed else cards
        offset = pages.get(key)
        result.append(
            {
                "set": key,
                "findings": entry["findings"],
                "cards_total": len(cards),
                "decided": len(decided),
                "dismissed": dismissed,
                "cards": None
                if offset is None
                else {
                    "items": shown[offset : offset + CARDS_PAGE],
                    "total": len(shown),
                    "next_offset": offset + CARDS_PAGE
                    if offset + CARDS_PAGE < len(shown)
                    else None,
                },
            }
        )
    return {"learned": learned, "sets": result}


def valid_target(action: Any, finding_id: Any, set_key: Any) -> bool:
    """A finding action names one owner ID; a set action names one set."""
    if action in _SET_ACTIONS:
        return finding_id is None and set_key in FINDING_SETS
    return (
        action in _FINDING_ACTIONS
        and set_key is None
        and isinstance(finding_id, str)
        and _ID.fullmatch(finding_id) is not None
    )


def target_groups(
    rows: list[dict[str, Any]], action: str, finding_id: str | None, set_key: str | None
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Return the finding an action names and the (type, view) groups it covers.

    Dismiss covers each group with a present finding in the set; Show again
    covers every group of the set, retained ones included.
    """
    if action in _SET_ACTIONS:
        groups: dict[str, dict[str, Any]] = {}
        for row in rows:
            if finding_set(row["type"]) == set_key and (
                row["present"] or action == "show_set"
            ):
                groups.setdefault(_finding_group(row), row)
        if not groups:
            raise ManualEditError("finding_not_found")
        return next(iter(groups.values())), groups
    finding = next((row for row in rows if row["id"] == finding_id), None)
    if finding is None:
        raise ManualEditError("finding_not_found")
    return finding, {_finding_group(finding): finding}


def review_groups(
    candidate: dict[str, Any],
    groups: dict[str, dict[str, Any]],
    action: str,
    finding_id: str | None,
    actor_id: str,
    now: str,
) -> bool:
    """Acknowledge or clear review of the groups in ``candidate``; report a change.

    Only Restore of one finding also removes that finding's acceptance: Show
    again never undoes an Include all.
    """
    acknowledgements = candidate.setdefault("finding_acknowledgements", {})
    acceptances = candidate.setdefault("finding_acceptances", {})
    changed = False
    if action in ("acknowledge", "dismiss_set"):
        for group, row in groups.items():
            if group not in acknowledgements:
                acknowledgements[group] = {
                    "type": row["type"],
                    "view": row["view"],
                    "actor": actor_id,
                    "at": now,
                    "finding": _finding_descriptor(row),
                }
                changed = True
    elif action in ("restore", "show_set"):
        imported = candidate.get("imported_finding_acknowledgements", {})
        for group in groups:
            imported_before = group in imported or any(
                isinstance(seed, dict)
                and any(_finding_group(g) == group for g in seed["acknowledgements"])
                for seed in candidate["seeded"]
            )
            cleared = (
                group in acknowledgements
                or group in imported
                or (action == "restore" and finding_id in acceptances)
            )
            acknowledgements.pop(group, None)
            imported.pop(group, None)
            if action == "restore" and finding_id is not None:
                acceptances.pop(finding_id, None)
            changed |= cleared
            if cleared or imported_before:
                restores = set(candidate.get("imported_finding_restores", []))
                changed |= group not in restores
                candidate["imported_finding_restores"] = sorted(restores | {group})
    return changed
