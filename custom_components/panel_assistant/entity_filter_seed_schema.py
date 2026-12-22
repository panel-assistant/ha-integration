"""Panel seed inventory shapes and their validation for filter documents.

A panel's first handover to Panel Assistant brings its native pins, exclusions
and acknowledged findings (the seed). These shapes and checks are pure: they
read a document or an inventory and never touch storage or Core state.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from homeassistant.util import dt as dt_util

from .entity_filter_analyzer import MAX_ENTITY_IDS, is_entity_id

MAX_MANUAL_METADATA_BYTES = 4_194_304
_PIN_OWNERSHIP_VERSION = 1


@dataclass(frozen=True)
class SeedManualIntent:
    """Native flags, including catalogue orphans and ambiguous both-flags rows."""

    entity_id: str
    pinned: bool
    excluded: bool


@dataclass(frozen=True)
class SeedFindingGroup:
    """Actual finding kind/view evidence, never a fingerprint inference."""

    type: str
    view: str


@dataclass(frozen=True)
class SeedPanelSnapshot:
    """One captured native inventory and its actual accepted connection."""

    entry_id: str
    session: Any
    token: str
    connection: Any
    user_id: str
    home_dashboard: str
    custody_hash: str
    authority: str
    stream: str
    filtering_enabled: bool
    automatic: bool
    subscribed: tuple[str, ...]
    manual: tuple[SeedManualIntent, ...]
    acknowledgements: tuple[SeedFindingGroup, ...] = ()
    history: str = "unknown"
    auto_static: bool | None = None
    auto_runtime: bool | None = None
    add_policy_unavailable: bool = False


@dataclass(frozen=True)
class SeedInventory:
    """A complete target plus optional peers; omissions never prove no use."""

    panels: tuple[SeedPanelSnapshot, ...]


class ManualEditError(Exception):
    """A refused or unconfirmed authoritative manual change."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class LegacyPinOwnershipError(ManualEditError):
    """Require fresh custody from unresolved legacy pin owners."""

    def __init__(self, owner_entry_ids: tuple[str, ...]) -> None:
        super().__init__("legacy_pin_ownership")
        self.owner_entry_ids = owner_entry_ids


def _dashboard_key(value: Any) -> bool:
    return (
        isinstance(value, str) and re.fullmatch(r"[a-z0-9_-]{1,256}", value) is not None
    )


def _finding_group(row: dict[str, Any]) -> str:
    return hashlib.sha256(
        b"pa-entity-filter-finding-group-v1\0"
        + json.dumps(
            [row["type"], row["view"]], ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def _seed_group_valid(kind: Any, view: Any) -> bool:
    try:
        return (
            isinstance(kind, str)
            and 1 <= len(kind.encode()) <= 128
            and isinstance(view, str)
            and len(view.encode()) <= 1024
        )
    except UnicodeError:
        return False


def _seed_id(value: Any) -> bool:
    return isinstance(value, str) and 1 <= len(value) <= 128


def _seed_digest(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _sorted_seed_ids(ids: Any) -> bool:
    return (
        isinstance(ids, list)
        and len(ids) <= MAX_ENTITY_IDS
        and all(isinstance(i, str) and is_entity_id(i) for i in ids)
        and ids == sorted(set(ids))
    )


def _selected_seed_baselines(doc: dict[str, Any]) -> set[str]:
    return {
        entity_id
        for row in doc["seeded"]
        if isinstance(row, dict) and "add_policy" in row
        for entity_id in row["add_policy"]["baseline"]
    }


def _valid_seeded(doc: dict[str, Any]) -> bool:
    rows = doc.get("seeded", [])
    groups = doc.get("imported_finding_acknowledgements", {})
    restores = doc.get("imported_finding_restores", [])
    if (
        not isinstance(rows, list)
        or len(rows) > 128
        or not isinstance(groups, dict)
        or len(groups) > MAX_ENTITY_IDS
        or not isinstance(restores, list)
        or len(restores) > MAX_ENTITY_IDS
        or any(not _seed_digest(key) for key in restores)
        or restores != sorted(set(restores))
    ):
        return False
    seen = set()
    for row in rows:
        if isinstance(row, str):
            if not _seed_id(row) or row in seen:
                return False
            seen.add(row)
            continue
        if (
            not isinstance(row, dict)
            or set(row)
            - {
                "pin_ownership_version",
                "pin_ownership_unresolved",
                "add_policy",
                "add_policy_unavailable_build",
            }
            != {
                "entry_id",
                "custody_hash",
                "handover",
                "at",
                "history",
                "manual",
                "acknowledgements",
                "imported_pins",
                "imported_exclusions",
            }
            or (
                "pin_ownership_version" in row
                and (
                    type(row["pin_ownership_version"]) is not int
                    or row["pin_ownership_version"] != _PIN_OWNERSHIP_VERSION
                )
            )
            or (
                "pin_ownership_unresolved" in row
                and (
                    row["pin_ownership_unresolved"] is not True
                    or "pin_ownership_version" in row
                )
            )
            or not _seed_id(row["entry_id"])
            or row["entry_id"] in seen
            or not _seed_digest(row["custody_hash"])
            or not _seed_digest(row["handover"])
            or not _valid_date(row["at"])
            or row["history"] not in ("never_served", "previously_served", "unknown")
            or not isinstance(row["manual"], list)
            or len(row["manual"]) > MAX_ENTITY_IDS
            or not isinstance(row["acknowledgements"], list)
            or len(row["acknowledgements"]) > MAX_ENTITY_IDS
        ):
            return False
        seen.add(row["entry_id"])
        manual_ids = set()
        for intent in row["manual"]:
            if (
                not isinstance(intent, dict)
                or set(intent) != {"entity_id", "pinned", "excluded"}
                or not isinstance(intent["entity_id"], str)
                or not is_entity_id(intent["entity_id"])
                or intent["entity_id"] in manual_ids
                or type(intent["pinned"]) is not bool
                or type(intent["excluded"]) is not bool
            ):
                return False
            manual_ids.add(intent["entity_id"])
        group_keys = set()
        for group in row["acknowledgements"]:
            if (
                not isinstance(group, dict)
                or set(group) != {"type", "view"}
                or not _seed_group_valid(group["type"], group["view"])
                or _finding_group(group) in group_keys
            ):
                return False
            group_keys.add(_finding_group(group))
        if "add_policy_unavailable_build" in row and (
            "add_policy" in row
            or type(row["add_policy_unavailable_build"]) is not int
            or not 0 <= row["add_policy_unavailable_build"] <= 2**31 - 1
        ):
            return False
        if "add_policy" in row:
            policy = row["add_policy"]
            if (
                not isinstance(policy, dict)
                or set(policy) != {"auto_static", "auto_runtime", "baseline"}
                or type(policy["auto_static"]) is not bool
                or type(policy["auto_runtime"]) is not bool
                or not _sorted_seed_ids(policy["baseline"])
            ):
                return False
        if not all(
            _sorted_seed_ids(row[k]) for k in ("imported_pins", "imported_exclusions")
        ):
            return False
    for key, group in groups.items():
        if (
            not isinstance(group, dict)
            or set(group) != {"type", "view", "entry_id", "at"}
            or not _seed_group_valid(group["type"], group["view"])
            or key != _finding_group(group)
            or not _seed_id(group["entry_id"])
            or not _valid_date(group["at"])
        ):
            return False
    try:
        return (
            len(
                json.dumps(
                    [rows, groups, restores], ensure_ascii=False, separators=(",", ":")
                ).encode()
            )
            <= MAX_MANUAL_METADATA_BYTES
        )
    except UnicodeError, ValueError:
        return False


def _validate_seed_inventory(inventory: SeedInventory) -> None:
    if (
        type(inventory) is not SeedInventory
        or type(inventory.panels) is not tuple
        or not 1 <= len(inventory.panels) <= 128
    ):
        raise ManualEditError("invalid_seed")
    seen = set()
    count = byte_count = 0
    for panel in inventory.panels:
        if (
            type(panel) is not SeedPanelSnapshot
            or not _seed_id(panel.entry_id)
            or panel.entry_id in seen
            or not _seed_id(panel.user_id)
            or not _seed_id(panel.token)
            or not _dashboard_key(panel.home_dashboard)
            or not _seed_digest(panel.custody_hash)
            or panel.authority not in ("panel", "server", "manual")
            or panel.stream not in ("filtered", "held", "unfiltered")
            or panel.history not in ("never_served", "previously_served", "unknown")
            or type(panel.filtering_enabled) is not bool
            or type(panel.automatic) is not bool
            or type(panel.add_policy_unavailable) is not bool
            or (panel.add_policy_unavailable and panel.auto_static is not None)
            or not (
                (panel.auto_static is None and panel.auto_runtime is None)
                or (
                    type(panel.auto_static) is bool and type(panel.auto_runtime) is bool
                )
            )
            or type(panel.subscribed) is not tuple
            or len(panel.subscribed) > MAX_ENTITY_IDS
            or any(
                not isinstance(i, str) or not is_entity_id(i) for i in panel.subscribed
            )
            or len(set(panel.subscribed)) != len(panel.subscribed)
            or type(panel.manual) is not tuple
            or len(panel.manual) > MAX_ENTITY_IDS
            or type(panel.acknowledgements) is not tuple
            or len(panel.acknowledgements) > MAX_ENTITY_IDS
        ):
            raise ManualEditError("invalid_seed")
        seen.add(panel.entry_id)
        count += len(panel.subscribed) + len(panel.manual) + len(panel.acknowledgements)
        if count > MAX_ENTITY_IDS:
            raise ManualEditError("result_limit")
        ids = set()
        for intent in panel.manual:
            if (
                type(intent) is not SeedManualIntent
                or not isinstance(intent.entity_id, str)
                or not is_entity_id(intent.entity_id)
                or intent.entity_id in ids
                or type(intent.pinned) is not bool
                or type(intent.excluded) is not bool
            ):
                raise ManualEditError("invalid_seed")
            ids.add(intent.entity_id)
        groups = set()
        for group in panel.acknowledgements:
            if (
                type(group) is not SeedFindingGroup
                or not _seed_group_valid(group.type, group.view)
                or (group.type, group.view) in groups
            ):
                raise ManualEditError("invalid_seed")
            groups.add((group.type, group.view))
        try:
            byte_count += sum(
                len(value.encode())
                for value in (
                    panel.entry_id,
                    panel.token,
                    panel.user_id,
                    panel.home_dashboard,
                    panel.custody_hash,
                    *panel.subscribed,
                    *(intent.entity_id for intent in panel.manual),
                    *(
                        value
                        for group in panel.acknowledgements
                        for value in (group.type, group.view)
                    ),
                )
            )
        except UnicodeError as err:
            raise ManualEditError("invalid_seed") from err
        if byte_count > MAX_MANUAL_METADATA_BYTES:
            raise ManualEditError("result_limit")


def _valid_date(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        date = dt_util.parse_datetime(value)
        return date is not None and date.tzinfo is not None
    except ValueError, TypeError:
        return False
