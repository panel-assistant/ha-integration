"""The entities an owner or a panel pinned in a filter document."""

from __future__ import annotations

from typing import Any

from .entity_filter_seed_schema import (
    _PIN_OWNERSHIP_VERSION,
    LegacyPinOwnershipError,
    SeedPanelSnapshot,
)


def _has_manual_intent(doc: dict[str, Any]) -> bool:
    return bool(
        doc["pins"]
        or doc["exclusions"]
        or doc.get("manual_entries")
        or doc.get("manual_conflict")
        or doc.get("inactive_exclusions")
        or doc.get("edit_revision", 0)
    )


def _legacy_pin_claims_consistent(
    row: dict[str, Any],
    aliases: dict[str, str],
    *,
    live_aliases: set[str] | None = None,
) -> bool:
    """Require recorded ownership or a live alias for every legacy raw pin."""
    if "pin_ownership_version" in row or row.get("pin_ownership_unresolved") is True:
        return False
    raw_pins = {intent["entity_id"] for intent in row["manual"] if intent["pinned"]}
    owned = {aliases.get(i, i) for i in row["imported_pins"]}
    claim_aliases = aliases.keys() if live_aliases is None else live_aliases
    return owned <= {aliases.get(i, i) for i in raw_pins} and all(
        aliases.get(i, i) in owned or i in claim_aliases for i in raw_pins
    )


def _retained_seed_pins(
    row: Any, panel: SeedPanelSnapshot, aliases: dict[str, str]
) -> set[str] | None:
    """Resolve pin edits without treating receipt freshness as entity identity."""
    if not isinstance(row, dict):
        return None
    previous = {intent["entity_id"] for intent in row["manual"] if intent["pinned"]}
    incoming = {intent.entity_id for intent in panel.manual if intent.pinned}
    owned = {aliases.get(i, i) for i in row["imported_pins"]}
    added = {aliases.get(i, i) for i in incoming - previous}
    if panel.stream == "filtered":
        return owned | added
    if row.get("pin_ownership_version") != _PIN_OWNERSHIP_VERSION:
        return None
    if not incoming or not previous:
        return added
    if previous <= incoming:
        return owned | added
    surviving = previous & incoming
    if not surviving or not owned:
        return added
    # Aggregate ownership cannot pair a partial removal with surviving raw
    # spellings; a current alias may belong to a reused entity incarnation.
    raise LegacyPinOwnershipError((panel.entry_id,))


def _current_seed_pins(row: dict[str, Any], aliases: dict[str, str]) -> set[str]:
    """Separate current recorded ownership from a retained serving baseline."""
    if not any(intent["pinned"] for intent in row["manual"]) or (
        row.get("pin_ownership_version") != _PIN_OWNERSHIP_VERSION
        and not _legacy_pin_claims_consistent(row, aliases)
    ):
        return set()
    return {aliases.get(entity_id, entity_id) for entity_id in row["imported_pins"]}


def _finalize_renamed_pin_ownership(
    doc: dict[str, Any], aliases: dict[str, str], legacy_rows: dict[str, bool]
) -> None:
    """Settle legacy attribution before known entity aliases can be released."""
    known_pins = {
        aliases.get(entity_id, entity_id)
        for row in doc["seeded"]
        if isinstance(row, dict)
        for entity_id in row["imported_pins"]
    }
    for row in doc["seeded"]:
        if not isinstance(row, dict) or row["entry_id"] not in legacy_rows:
            continue
        owned = {
            aliases.get(entity_id, entity_id) for entity_id in row["imported_pins"]
        }
        if legacy_rows[row["entry_id"]]:
            owned.update(
                aliases.get(intent["entity_id"], intent["entity_id"])
                for intent in row["manual"]
                if intent["pinned"]
                and aliases.get(intent["entity_id"], intent["entity_id"]) in known_pins
            )
            row["pin_ownership_version"] = _PIN_OWNERSHIP_VERSION
            row.pop("pin_ownership_unresolved", None)
        else:
            row.pop("pin_ownership_version", None)
            row["pin_ownership_unresolved"] = True
        row["imported_pins"] = sorted(owned)


def _move_manual(doc: dict[str, Any], old: str, new: str) -> bool:
    entries = doc.get("manual_entries", {})
    inactive = doc.get("inactive_exclusions", {})
    if old != new and (
        (old in inactive and new in inactive and inactive[old] != inactive[new])
        or (old in inactive and new in doc["exclusions"])
        or (old in doc["exclusions"] and new in inactive)
    ):
        return False
    if (
        old != new
        and old in entries
        and new in entries
        and entries[old] != entries[new]
    ):
        return False
    imported_pins = {
        i
        for row in doc.get("seeded", [])
        if isinstance(row, dict)
        for i in row["imported_pins"]
    }
    aliases = doc.get("renames", {})
    known_pins = {aliases.get(i, i) for i in imported_pins}
    old_alias = aliases.get(old, old)
    central_pin = (
        any(
            entity_id in doc["pins"]
            and (entity_id not in imported_pins or entity_id in entries)
            for entity_id in (old, new)
        )
        or new in entries
    )
    imported_exclusions = {
        i
        for row in doc.get("seeded", [])
        if isinstance(row, dict)
        for i in row["imported_exclusions"]
    }
    central_exclusion = (
        any(
            entity_id in doc["exclusions"]
            and (entity_id not in imported_exclusions or entity_id in entries)
            for entity_id in (old, new)
        )
        or new in entries
    )
    for row in doc.get("seeded", []):
        if isinstance(row, dict):
            for name in ("imported_pins", "imported_exclusions"):
                moved = {new if i == old else i for i in row[name]}
                if name == "imported_pins":
                    # Preserve old-format shared ownership while this actual
                    # rename still proves which entity each raw claim names.
                    if _legacy_pin_claims_consistent(row, aliases):
                        moved.update(
                            new if claimed == old_alias else claimed
                            for i in row["manual"]
                            if i["pinned"]
                            and (claimed := aliases.get(i["entity_id"], i["entity_id"]))
                            in known_pins
                        )
                    if central_pin:
                        moved = {
                            i
                            for i in moved
                            if aliases.get(i, i) != aliases.get(new, new)
                        }
                if name == "imported_exclusions" and central_exclusion:
                    moved.discard(new)
                row[name] = sorted(moved)
    for field in ("pins", "exclusions"):
        doc[field] = sorted({new if item == old else item for item in doc[field]})
    if old in entries:
        entries.setdefault(new, entries.pop(old))
    if old in inactive:
        inactive.setdefault(new, inactive.pop(old))
    return not (set(doc["pins"]) & set(doc["exclusions"]))
