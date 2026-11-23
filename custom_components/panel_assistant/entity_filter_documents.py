"""Dashboard filter documents and coalesced change detection.

This foundation records proposed sets only; no panel consumes these documents.
The review editor retains its independent Store and revision semantics.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import math
import re
import uuid
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import timedelta
from typing import Any, cast
from urllib.parse import urlsplit

from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, EVENT_PANELS_UPDATED
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import entity_filter_evidence as evidence
from .const import CONF_TRANSPORT_USER_ID, DOMAIN
from .entity_filter_analyzer import (
    MAX_ENTITY_IDS,
    AnalysisResult,
    async_analyze_dashboard,
    finding_id,
    is_entity_id,
    uses_state_selectors,
)
from .entity_filter_evidence import _valid_date
from .entity_filter_streamline import uses_streamline
from .lovelace_adapter import (
    AnalysisUnavailable,
    LoadedDashboard,
    async_load_dashboard,
    dashboard_registry,
)

DATA_DOCUMENTS = "entity_filter_documents"
_DATA_DOCUMENT_LOCK = "entity_filter_document_lock"
_DATA_UNCONFIRMED_WRITE = "entity_filter_unconfirmed_write"
_DATA_SEED_HANDLES = "entity_filter_seed_handles"
_PIN_OWNERSHIP_VERSION = 1
INDEX_KEY = f"{DOMAIN}.entity_filter_index"
DEBOUNCE_SECONDS = 1.0
SCOPE_LIMIT = 16
MAX_MANUAL_METADATA_BYTES = 4_194_304
MAX_INACTIVE_EXCLUSION_BYTES = 1_048_576
# Retain two existing attributed rows even for accepted legacy timestamps.
MAX_MANUAL_CONFLICT_BYTES = MAX_MANUAL_METADATA_BYTES + 2048
MAX_DOCUMENT_SUBSCRIPTIONS = 128
_SOURCE_HASH_VERSION = "pa-internal-analysis-v2"
_LEGACY_SOURCE_HASH_VERSION = "pa-internal-json-v1"
_LOGGER = logging.getLogger(__name__)
_MAX_EDIT_REVISION = 2**53 - 1
_MANUAL_REFRESH_REASONS = {
    "resources",
    "lovelace_updated",
    "state_structure",
    "state_selector",
    "state_changed",
    "entity_registry_updated",
    "device_registry_updated",
    "area_registry_updated",
    "floor_registry_updated",
    "label_registry_updated",
}


@dataclass(frozen=True)
class PublishedDocumentFence:
    """One confirmed analysis and the document revisions selected by a reader."""

    dashboard: str
    context: tuple[Any, ...]
    identity: str
    revision: int
    edit_revision: int
    source_revision: int
    source_version: str
    source_hash: str
    static: tuple[str, ...]


@dataclass(frozen=True)
class PublishedReadFence:
    """An owner-local read fence, never permission or authority to serve."""

    documents: tuple[PublishedDocumentFence, ...]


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


def _retired_digest(domain: bytes, value: Any) -> str:
    try:
        raw = json.dumps(
            value,
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode()
    except (TypeError, ValueError) as err:
        raise ManualEditError("invalid_document") from err
    return hashlib.sha256(domain + raw).hexdigest()


def retired_snapshot(document: dict[str, Any]) -> str:
    """Fence the whole validated archive, independently of a projected page."""
    return _retired_digest(b"pa-entity-filter-retired-archive-v1\0", document)


def retired_catalogue_snapshot(rows: list[dict[str, Any]]) -> str:
    """Fence a safe complete catalogue, without exposing its storage locators."""
    return _retired_digest(b"pa-entity-filter-retired-catalogue-v1\0", rows)


def inactive_exclusion_snapshot(document: dict[str, Any], entity_id: str) -> str:
    """Fence one complete dormant intent, without exposing its origin identifier."""
    return _retired_digest(
        b"pa-entity-filter-inactive-exclusion-v1\0",
        [
            document["dashboard"],
            document["incarnation"],
            entity_id,
            document["inactive_exclusions"][entity_id],
        ],
    )


def _valid_retired_removal(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == {"snapshot", "actor", "at"}
        and isinstance(value["snapshot"], str)
        and re.fullmatch(r"[a-f0-9]{64}", value["snapshot"]) is not None
        and isinstance(value["actor"], str)
        and 1 <= len(value["actor"]) <= 128
        and _valid_date(value["at"])
    )


@dataclass(frozen=True)
class _UnconfirmedWrite:
    key: str
    version: int
    minor_version: int
    snapshot: dict[str, Any]
    owner: EntityFilterDocuments | None
    rollback_required: bool = False


class _ManualStore(Store[dict[str, Any]]):
    """Confirm readable saved data, retaining custody through cancellation."""

    confirmed: dict[str, Any] | None = None

    async def _save_immediate(
        self, data: dict[str, Any], snapshot: dict[str, Any], *, restoring: bool
    ) -> None:
        stopping = self.hass.state is CoreState.stopping
        if not restoring and (stopping or self.hass.state is CoreState.final_write):
            raise OSError("Filter document storage is stopping")
        await super().async_save(snapshot)
        if stopping:
            # Store defers writes during STOPPING. Flush the exact allowed
            # restoration now and clear its queued final-write callback.
            await super()._async_handle_write_data()  # type: ignore[no-untyped-call]
        for attempt in range(2):
            try:
                # A fresh reader cannot return this writer's pending data.
                saved = await Store[dict[str, Any]](
                    self.hass,
                    self.version,
                    self.key,
                    minor_version=self.minor_version,
                    read_only=True,
                ).async_load()
                break
            except HomeAssistantError as err:
                if attempt == 0:
                    continue
                state = self.hass.data.setdefault(DOMAIN, {})
                owner = state.get(DATA_DOCUMENTS)
                state.setdefault(
                    _DATA_UNCONFIRMED_WRITE,
                    _UnconfirmedWrite(
                        self.key, self.version, self.minor_version, snapshot, owner
                    ),
                )
                if owner is not None:
                    owner.unavailable["index"] = "storage_error"
                raise OSError("Filter document write outcome is unknown") from err
        if saved != snapshot:
            raise OSError("Filter document storage did not retain the saved data")
        self.confirmed = data

    async def async_save(
        self, data: dict[str, Any], *, rollback: _UnconfirmedWrite | None = None
    ) -> None:
        snapshot = copy.deepcopy(data)
        self.confirmed = None
        pending = self.hass.data.get(DOMAIN, {}).get(_DATA_UNCONFIRMED_WRITE)
        if pending is not rollback or (
            rollback is not None
            and (
                not rollback.rollback_required
                or self.key != rollback.key
                or data is not rollback.snapshot
            )
        ):
            raise OSError("Filter document storage requires a validated reload")
        task = self.hass.async_create_task(
            self._save_immediate(data, snapshot, restoring=rollback is not None),
            f"{DOMAIN} filter document write",
            eager_start=False,
        )
        cancellation = None
        while not task.done():
            try:
                # Cancellation of this wait never cancels the owned transaction.
                await asyncio.wait((task,))
            except asyncio.CancelledError as err:
                cancellation = err
        task.result()
        if cancellation is not None:
            raise cancellation


@dataclass(frozen=True)
class _Rename:
    old: str
    new: str
    intent: tuple[dict[str, Any] | None, bool, bool, dict[str, Any] | None]


def _has_manual_intent(doc: dict[str, Any]) -> bool:
    return bool(
        doc["pins"]
        or doc["exclusions"]
        or doc.get("manual_entries")
        or doc.get("manual_conflict")
        or doc.get("inactive_exclusions")
        or doc.get("edit_revision", 0)
    )


def _manual_intent(
    doc: dict[str, Any], entity_id: str
) -> tuple[dict[str, Any] | None, bool, bool, dict[str, Any] | None]:
    return (
        copy.deepcopy(doc.get("manual_entries", {}).get(entity_id)),
        entity_id in doc["pins"],
        entity_id in doc["exclusions"],
        copy.deepcopy(doc.get("inactive_exclusions", {}).get(entity_id)),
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


def _valid_inactive_exclusions(value: Any) -> bool:
    if not isinstance(value, dict) or len(value) > MAX_ENTITY_IDS:
        return False
    for entity_id, row in value.items():
        if (
            not isinstance(entity_id, str)
            or not is_entity_id(entity_id)
            or not isinstance(row, dict)
            or set(row) != {"reason", "source", "at"}
            or row["reason"]
            not in ("panel_conflict", "previously_served", "unverified_import")
            or not isinstance(row["source"], str)
            or not 1 <= len(row["source"]) <= 128
            or not _valid_date(row["at"])
        ):
            return False
    try:
        size = len(
            json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
        )
    except UnicodeError:
        return False
    return size <= MAX_INACTIVE_EXCLUSION_BYTES


def _valid_manual(doc: dict[str, Any]) -> bool:
    revision = doc.get("edit_revision", 0)
    entries = doc.get("manual_entries", {})
    if (
        type(revision) is not int
        or not 0 <= revision <= _MAX_EDIT_REVISION
        or not isinstance(entries, dict)
        or len(entries) > MAX_ENTITY_IDS
        or set(doc["pins"]) & set(doc["exclusions"])
        or not _valid_inactive_exclusions(doc.get("inactive_exclusions", {}))
        or set(doc.get("inactive_exclusions", {})) & set(doc["exclusions"])
    ):
        return False
    for entity_id, row in entries.items():
        if (
            not isinstance(entity_id, str)
            or not is_entity_id(entity_id)
            or not isinstance(row, dict)
            or set(row) != {"mode", "actor", "at"}
            or not isinstance(row["mode"], str)
            or row["mode"] not in {"automatic", "pinned", "excluded"}
            or not isinstance(row["actor"], str)
            or not 1 <= len(row["actor"]) <= 128
            or not _valid_date(row["at"])
            or row["mode"] != _manual_mode(doc, entity_id)
        ):
            return False
    return (
        len(json.dumps(entries, separators=(",", ":")).encode())
        <= MAX_MANUAL_METADATA_BYTES
    )


def _conflict_intent(doc: dict[str, Any], entity_id: str) -> dict[str, Any]:
    entry, pinned, excluded, inactive = _manual_intent(doc, entity_id)
    result = {"entry": entry, "pinned": pinned, "excluded": excluded}
    if inactive is not None:
        result["inactive_exclusion"] = inactive
    return result


def _valid_manual_conflict(value: Any) -> bool:
    if not isinstance(value, dict) or set(value) != {
        "old",
        "new",
        "source",
        "destination",
    }:
        return False
    for name, intent in (("old", "source"), ("new", "destination")):
        entity_id, row = value[name], value[intent]
        if (
            not isinstance(entity_id, str)
            or not is_entity_id(entity_id)
            or not isinstance(row, dict)
            or set(row)
            not in (
                {"entry", "pinned", "excluded"},
                {"entry", "pinned", "excluded", "inactive_exclusion"},
            )
            or type(row["pinned"]) is not bool
            or type(row["excluded"]) is not bool
            or (row["entry"] is not None and not isinstance(row["entry"], dict))
            or not _valid_manual(
                {
                    "pins": [entity_id] if row["pinned"] else [],
                    "exclusions": [entity_id] if row["excluded"] else [],
                    "manual_entries": (
                        {entity_id: row["entry"]} if row["entry"] is not None else {}
                    ),
                    "inactive_exclusions": (
                        {entity_id: row["inactive_exclusion"]}
                        if "inactive_exclusion" in row
                        else {}
                    ),
                }
            )
        ):
            return False
    return (
        value["old"] != value["new"]
        and len(json.dumps(value, separators=(",", ":")).encode())
        <= MAX_MANUAL_CONFLICT_BYTES
    )


def _manual_mode(doc: dict[str, Any], entity_id: str) -> str:
    return (
        "excluded"
        if entity_id in doc["exclusions"]
        else "pinned"
        if entity_id in doc["pins"]
        else "automatic"
    )


def _manual_basis(doc: dict[str, Any], fence: tuple[str, int, int]) -> bytes:
    return hashlib.sha256(
        b"pa-entity-filter-exclusion-review-v1\0"
        + json.dumps(
            [
                fence,
                doc["incarnation"],
                doc["source_hash"],
                doc["source_revision"],
                doc["static"],
            ],
            separators=(",", ":"),
        ).encode()
    ).digest()


def _dashboard_key(value: Any) -> bool:
    return (
        isinstance(value, str) and re.fullmatch(r"[a-z0-9_-]{1,256}", value) is not None
    )


def _seconds(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def storage_key(dashboard: str) -> str:
    """Return the Store key for one registered dashboard."""
    return f"{DOMAIN}.entity_filter.{dashboard}"


def _finding_descriptor(row: dict[str, Any]) -> dict[str, Any]:
    return {
        k: row.get(k) for k in ("type", "view", "source", "reason", "size", "limit")
    }


def _valid_finding_descriptor(row: Any) -> bool:
    return bool(
        isinstance(row, dict)
        and set(row) == {"type", "view", "source", "reason", "size", "limit"}
        and all(isinstance(row[k], str) for k in ("type", "view", "source", "reason"))
        and all(
            row[k] is None or (type(row[k]) is int and row[k] >= 0)
            for k in ("size", "limit")
        )
    )


def _finding_group(row: dict[str, Any]) -> str:
    return hashlib.sha256(
        b"pa-entity-filter-finding-group-v1\0"
        + json.dumps(
            [row["type"], row["view"]], ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def _active_acceptance(doc: dict[str, Any], row: dict[str, Any]) -> bool:
    return bool(
        row["source_hash"] == doc["source_hash"]
        and row["source_revision"] == doc["source_revision"]
    )


def _finding_static(doc: dict[str, Any]) -> list[str]:
    ids = set(doc.get("static_base", doc["static"]))
    for row in doc.get("finding_acceptances", {}).values():
        if _active_acceptance(doc, row):
            ids.update(row["entities"])
    return sorted(ids)


def _valid_finding_intent(doc: dict[str, Any]) -> bool:
    acknowledgements = doc.get("finding_acknowledgements", {})
    acceptances = doc.get("finding_acceptances", {})
    base = doc.get("static_base", doc["static"])
    if (
        not isinstance(acknowledgements, dict)
        or not isinstance(acceptances, dict)
        or len(acknowledgements) + len(acceptances) > MAX_ENTITY_IDS
        or not isinstance(base, list)
        or len(base) > MAX_ENTITY_IDS
        or any(not isinstance(i, str) or not is_entity_id(i) for i in base)
    ):
        return False
    count = 0
    for group, row in acknowledgements.items():
        if (
            not isinstance(group, str)
            or not isinstance(row, dict)
            or set(row) != {"type", "view", "actor", "at", "finding"}
            or any(not isinstance(row.get(k), str) for k in ("type", "view", "actor"))
            or not 1 <= len(row["actor"]) <= 128
            or not _valid_date(row["at"])
            or _finding_group(row) != group
            or not _valid_finding_descriptor(row["finding"])
            or (row["finding"]["type"], row["finding"]["view"])
            != (row["type"], row["view"])
        ):
            return False
    for key, row in acceptances.items():
        if (
            not isinstance(key, str)
            or re.fullmatch(r"[a-f0-9]{64}", key) is None
            or not isinstance(row, dict)
            or set(row)
            != {"source_hash", "source_revision", "entities", "actor", "at", "finding"}
            or not _valid_finding_descriptor(row["finding"])
            or row["finding"]["type"] != "broad_selector"
            or finding_id(row["finding"]) != key
            or not isinstance(row["source_hash"], str)
            or re.fullmatch(r"[a-f0-9]{64}", row["source_hash"]) is None
            or type(row["source_revision"]) is not int
            or not 0 <= row["source_revision"] <= doc["source_revision"]
            or not isinstance(row["actor"], str)
            or not 1 <= len(row["actor"]) <= 128
            or not _valid_date(row["at"])
            or not isinstance(row["entities"], list)
            or any(
                not isinstance(i, str) or not is_entity_id(i) for i in row["entities"]
            )
            or row["entities"] != sorted(set(row["entities"]))
        ):
            return False
        count += len(row["entities"])
        if count > MAX_ENTITY_IDS:
            return False
    if "static_base" in doc and doc["static"] != _finding_static(doc):
        return False
    return (
        len(json.dumps([acknowledgements, acceptances], separators=(",", ":")).encode())
        <= MAX_MANUAL_METADATA_BYTES
    )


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


def _effective(doc: dict[str, Any]) -> list[str]:
    return sorted(
        (set(doc["static"]) | set(doc["observed"]) | set(doc["pins"]))
        - set(doc["exclusions"])
    )


def _valid(doc: Any, key: str) -> bool:
    if (
        not _dashboard_key(key)
        or not isinstance(doc, dict)
        or doc.get("dashboard") != key
    ):
        return False
    for name in ("identity", "incarnation"):
        if not isinstance(doc.get(name), str) or not doc[name]:
            return False
    for name in ("revision", "source_revision", "audit_generation", "report_day"):
        if type(doc.get(name)) is not int or doc[name] < 0:
            return False
    for name in ("static", "candidates", "pins", "exclusions"):
        ids = doc.get(name)
        if (
            not isinstance(ids, list)
            or len(ids) > MAX_ENTITY_IDS
            or any(not isinstance(i, str) or not is_entity_id(i) for i in ids)
        ):
            return False
    if not isinstance(doc.get("observed"), dict) or any(
        not isinstance(i, str) or not is_entity_id(i) for i in doc["observed"]
    ):
        return False
    if any(
        not isinstance(row, dict)
        or type(row.get("last_day")) is not int
        or row["last_day"] < 0
        or ("unfiltered" in row and type(row["unfiltered"]) is not bool)
        for row in doc["observed"].values()
    ):
        return False
    if any(
        type(doc.get(name)) is not bool for name in ("structural", "analysis_available")
    ):
        return False
    # Documents saved before selector support omit this optional dependency flag.
    if "state_selectors" in doc and type(doc["state_selectors"]) is not bool:
        return False
    if doc.get("source_hash") is not None and (
        not isinstance(doc["source_hash"], str)
        or re.fullmatch(r"[a-f0-9]{64}", doc["source_hash"]) is None
    ):
        return False
    source_version = doc.get("source_hash_version", _LEGACY_SOURCE_HASH_VERSION)
    if not isinstance(source_version, str) or source_version not in {
        _LEGACY_SOURCE_HASH_VERSION,
        _SOURCE_HASH_VERSION,
    }:
        return False
    renames = doc.get("renames", {})
    if not isinstance(renames, dict) or any(
        not isinstance(old, str)
        or not isinstance(new, str)
        or not is_entity_id(old)
        or not is_entity_id(new)
        for old, new in renames.items()
    ):
        return False
    return (
        all(
            isinstance(doc.get(name), kind)
            for name, kind in (("findings", list), ("audits", dict), ("seeded", list))
        )
        and len(_effective(doc)) <= MAX_ENTITY_IDS
        and _valid_manual(doc)
        and _valid_finding_intent(doc)
        and _valid_seeded(doc)
        and (
            "manual_conflict" not in doc
            or _valid_manual_conflict(doc["manual_conflict"])
        )
    )


def _new(key: str, metadata: dict[str, Any]) -> dict[str, Any]:
    return {
        "dashboard": key,
        **metadata,
        "incarnation": uuid.uuid4().hex,
        "revision": 0,
        "edit_revision": 0,
        "manual_entries": {},
        "finding_acknowledgements": {},
        "finding_acceptances": {},
        "static_base": [],
        "source_revision": 0,
        "source_hash": None,
        "source_hash_version": _LEGACY_SOURCE_HASH_VERSION,
        "analyzer_version": 1,
        "audit_generation": 0,
        "report_day": 0,
        "static": [],
        "candidates": [],
        "findings": [],
        "observed": {},
        "pins": [],
        "exclusions": [],
        "audits": {},
        "seeded": [],
        "analysis_available": False,
        "analyzed_at": None,
        "last_change": None,
        "structural": False,
        "state_selectors": False,
    }


def _source(loaded: LoadedDashboard) -> tuple[str, bool, set[str], bool]:
    # Analysis identity includes captured external inputs; the protocol identity
    # remains the raw Core configuration stored separately in source_binding.
    config = loaded.config
    inputs = loaded.streamline
    if inputs is None and config is not None and uses_streamline(config):
        raise AnalysisUnavailable("External Streamline input custody is unavailable")
    if inputs is not None and inputs.status == "unavailable":
        raise AnalysisUnavailable("External Streamline inputs are unavailable")
    basis: Any = config
    if inputs is not None:
        basis = [
            _SOURCE_HASH_VERSION,
            config,
            {"streamline": inputs.identity},
        ]
    raw = json.dumps(
        basis,
        sort_keys=True,
        ensure_ascii=True,
        allow_nan=False,
        separators=(",", ":"),
    )
    paths: set[str] = set()
    structural = False

    def walk(value: Any) -> None:
        nonlocal structural
        if isinstance(value, dict):
            structural |= bool(
                set(value)
                & {
                    "area",
                    "area_id",
                    "device_id",
                    "label",
                    "label_id",
                    "floor",
                    "floor_id",
                    "filter",
                    "strategy",
                    "target",
                }
            )
            path = value.get("navigation_path")
            if (
                isinstance(path, str)
                and path.startswith("/")
                and not path.startswith("//")
            ):
                parts = urlsplit(path)
                if not parts.netloc and not parts.scheme:
                    key = parts.path.strip("/").split("/")[0]
                    if key:
                        paths.add(key)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(config)
    if inputs is not None:
        walk(inputs.templates)
    return (
        hashlib.sha256(raw.encode()).hexdigest(),
        structural,
        paths,
        uses_state_selectors(config, inputs),
    )


class EntityFilterDocuments:
    """Own persistent documents; event callbacks only queue bounded background work."""

    def __init__(self, hass: HomeAssistant) -> None:
        from .entity_filter_observations import EntityFilterObservations

        self.hass = hass
        self.documents: dict[str, dict[str, Any]] = {}
        self.scopes: dict[str, list[str]] = {}
        self.panels: dict[str, dict[str, Any]] = {}
        self.browsers: dict[str, str] = {}
        self.retired: list[dict[str, Any]] = []
        self.unavailable: dict[str, str] = {}
        self.invalid: set[str] = set()
        self.index = _ManualStore(hass, 1, INDEX_KEY, atomic_writes=True)
        self._indexed: set[str] = set()
        self.lock = hass.data.setdefault(DOMAIN, {}).setdefault(
            _DATA_DOCUMENT_LOCK, asyncio.Lock()
        )
        self._refresh_lock = asyncio.Lock()
        self._stopped = False
        self._timer: asyncio.TimerHandle | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._reasons: set[str] = set()
        self._unsub: list[Any] = []
        self._users: dict[str, Any] = {}
        self._resources: Any = None
        self._renames: dict[tuple[str, str], list[_Rename]] = {}
        self._candidate_changes: set[str] = set()
        self._revived_aliases: set[str] = set()
        self._audit_invalidated = False
        self._running_ticks: dict[str, tuple[str, float]] = {}
        self._context_epoch = uuid.uuid4().hex
        self._context_fences: dict[str, int] = {}
        self._retired_contexts: set[str] = set()
        self._published_analyses: dict[str, tuple[Any, ...]] = {}
        self._pending_analyses: set[str] = set()
        self._raw_dirty: set[str] = set()
        self._consumption_write_done: asyncio.Event | None = None
        self._raw_expiry_at: Any = None
        self.observation_drops = {"capacity": 0, "invalid_stored": 0}
        self.observations = EntityFilterObservations(self)
        self._manual_mutation_epochs: dict[str, int] = {}
        self._manual_static_fences: dict[str, dict[str, Any]] = {}
        self._document_listeners: dict[
            object, tuple[Callable[[], None], Callable[[], None]]
        ] = {}

    @callback
    def async_subscribe_documents(
        self, on_change: Callable[[], None], on_stop: Callable[[], None]
    ) -> Callable[[], None]:
        """Listen for completed publications, without retaining document copies."""
        if self._stopped or len(self._document_listeners) >= MAX_DOCUMENT_SUBSCRIPTIONS:
            raise ValueError("Filter document subscription unavailable")
        key = object()
        self._document_listeners[key] = (on_change, on_stop)

        @callback
        def unsubscribe() -> None:
            self._document_listeners.pop(key, None)

        return unsubscribe

    @callback
    def _notify_documents(self) -> None:
        """Invalidate reads only after the owning transaction confirms storage."""
        if self._stopped:
            return
        for key, (listener, _) in tuple(self._document_listeners.items()):
            if key not in self._document_listeners:
                continue
            try:
                listener()
            except Exception:
                # A subscriber cannot change the outcome of a confirmed write.
                _LOGGER.exception("Filter document invalidation listener failed")

    async def async_load(self) -> None:
        # A replaced service may still own an executor write and its index commit.
        async with self.lock:
            state = self.hass.data.setdefault(DOMAIN, {})
            pending = state.get(_DATA_UNCONFIRMED_WRITE)
            recovered = None
            if pending is not None:
                # Recovery belongs to a replacement, never the stale writer.
                if pending.owner is self:
                    raise OSError("Filter document storage requires a replacement")
                if pending.rollback_required:
                    store = _ManualStore(
                        self.hass,
                        pending.version,
                        pending.key,
                        minor_version=pending.minor_version,
                        atomic_writes=True,
                    )
                    await store.async_save(pending.snapshot, rollback=pending)
                    recovered = pending.snapshot
                else:
                    try:
                        recovered = await Store[dict[str, Any]](
                            self.hass,
                            pending.version,
                            pending.key,
                            minor_version=pending.minor_version,
                            read_only=True,
                        ).async_load()
                    except HomeAssistantError as err:
                        raise OSError(
                            "Filter document storage is still unreadable"
                        ) from err
                dashboard = pending.snapshot.get("dashboard")
                if pending.key == storage_key(dashboard) and _dashboard_key(dashboard):
                    if not _valid(recovered, dashboard):
                        raise OSError("Unconfirmed filter document is invalid")
                elif recovered is None or (
                    pending.key != INDEX_KEY and recovered != pending.snapshot
                ):
                    raise OSError("Unconfirmed filter storage is unavailable")
            valid = await self._async_load()
            if pending is not None:
                if (
                    self.invalid
                    or "index" in self.unavailable
                    or (not valid and (pending.owner is None or pending.owner._indexed))
                ):
                    raise OSError("Filter document reload is invalid")
                dashboard = pending.snapshot.get("dashboard")
                if pending.key == storage_key(dashboard) and _dashboard_key(dashboard):
                    # A new document can precede its index commit. Preserve it
                    # for the normal index writer instead of losing discovery.
                    assert recovered is not None
                    self.documents[dashboard] = recovered
                    await evidence.async_restore_evidence(self)
                if pending.owner is not None:
                    pending.owner.async_stop()
                del state[_DATA_UNCONFIRMED_WRITE]
            for key, document in self.documents.items():
                # Older stored documents cannot prove that the binding and
                # static set came from one analysis. Keep them as last-good
                # until the normal owner refresh analyzes the source again.
                if document.get("source_binding") is not None:
                    document["analysis_available"] = False
                if "manual_conflict" in document:
                    self.unavailable[key] = "manual_conflict"

    async def _async_load(self) -> bool:
        data = await self.index.async_load()
        if data is None:
            return False
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("dashboards"), list)
            or any(not _dashboard_key(key) for key in data["dashboards"])
        ):
            self.unavailable["index"] = "invalid_document"
            return False
        panels, browsers, retired = (
            data.get("panels", {}),
            data.get("browsers", {}),
            data.get("retired", []),
        )
        if (
            not isinstance(panels, dict)
            or not isinstance(browsers, dict)
            or not isinstance(retired, list)
            or any(
                isinstance(row, dict)
                and "removal" in row
                and not _valid_retired_removal(row["removal"])
                for row in retired
            )
        ):
            self.unavailable["index"] = "invalid_document"
            return False
        if any(
            not isinstance(k, str)
            or not isinstance(v, dict)
            or not isinstance(v.get("home"), str)
            or not isinstance(v.get("reported"), dict)
            or not _seconds(v.get("running_seconds", 0.0))
            or (v.get("user_id") is not None and not isinstance(v["user_id"], str))
            or any(
                not _dashboard_key(path) or not _seconds(date)
                for path, date in v["reported"].items()
            )
            for k, v in panels.items()
        ):
            self.unavailable["index"] = "invalid_document"
            return False
        if any(
            not isinstance(k, str) or not _valid_date(v) for k, v in browsers.items()
        ):
            self.unavailable["index"] = "invalid_document"
            return False
        self.panels, self.browsers, self.retired = panels, browsers, retired
        self._indexed = set(data["dashboards"])
        for key in data["dashboards"]:
            if not isinstance(key, str):
                continue
            value = await Store[dict[str, Any]](
                self.hass, 1, storage_key(key)
            ).async_load()
            if not _valid(value, key):
                self.invalid.add(key)
                self.unavailable[key] = "invalid_document"
            else:
                assert value is not None
                value.setdefault("edit_revision", 0)
                value.setdefault("manual_entries", {})
                value.setdefault("finding_acknowledgements", {})
                value.setdefault("finding_acceptances", {})
                value.setdefault("static_base", list(value["static"]))
                self.documents[key] = value
        await evidence.async_restore_evidence(self)
        return True

    def context_fence(self, dashboard: str) -> tuple[Any, ...]:
        """Return a lifetime fence; C->D->C never restores the old value."""
        doc = self.documents.get(dashboard, {})
        return (
            self._context_fences.get(dashboard, 0),
            self._context_epoch,
            doc.get("incarnation"),
            doc.get("audit_generation", 0),
            doc.get("source_binding", {}).get("revision", 0),
        )

    @staticmethod
    def _published_basis(
        document: dict[str, Any], context: tuple[Any, ...]
    ) -> tuple[Any, ...]:
        binding = document.get("source_binding", {})
        return (
            context,
            document["identity"],
            document["source_hash"],
            tuple(document["static"]),
            binding.get("version"),
            binding.get("hash"),
        )

    def capture_published_read_fence(
        self, dashboards: Iterable[str]
    ) -> PublishedReadFence | None:
        """Capture confirmed analysis; the caller holds the owner lock.

        This does not validate a plan made before capture, authenticate a caller,
        or establish freshness for source changes the owner has not observed.
        """
        state = self.hass.data.get(DOMAIN, {})
        if (
            self._stopped
            or state.get(DATA_DOCUMENTS) is not self
            or self.hass.state in {CoreState.stopping, CoreState.final_write}
            or _DATA_UNCONFIRMED_WRITE in state
            or any(key in self.unavailable for key in ("adapter", "index"))
        ):
            return None
        try:
            registry = dashboard_registry(self.hass)
        except AnalysisUnavailable:
            return None
        keys: set[str] = set()
        for key in dashboards:
            if not _dashboard_key(key):
                return None
            keys.add(key)
            if len(keys) > SCOPE_LIMIT:
                return None
        if not keys:
            return None
        rows = []
        for key in sorted(keys):
            document = self.documents.get(key)
            if (
                document is None
                or registry.get(key, {}).get("identity") != document["identity"]
                or key not in self._indexed
                or key in self.invalid
                or key in self.unavailable
                or key in self._retired_contexts
                or document.get("analysis_available") is not True
                or "source_binding" not in document
                or self._published_analyses.get(key)
                != self._published_basis(document, self.context_fence(key))
            ):
                return None
            binding = document["source_binding"]
            rows.append(
                PublishedDocumentFence(
                    key,
                    self.context_fence(key),
                    document["identity"],
                    document["revision"],
                    document.get("edit_revision", 0),
                    document["source_revision"],
                    binding["version"],
                    binding["hash"],
                    tuple(document["static"]),
                )
            )
        return PublishedReadFence(tuple(rows))

    def published_read_fence_current(self, fence: PublishedReadFence) -> bool:
        """Recheck the same read after awaits; the caller holds the owner lock."""
        return (
            isinstance(fence, PublishedReadFence)
            and self.capture_published_read_fence(
                row.dashboard for row in fence.documents
            )
            == fence
        )

    async def async_confirm_consumption(
        self,
        dashboard: str,
        entity_ids: tuple[str, ...],
        authorized: Callable[[], bool],
    ) -> bool:
        """Persist a qualified native cohort while admission holds the owner lock."""
        current = self.documents[dashboard]
        candidate = copy.deepcopy(current)
        for entity_id in entity_ids:
            previous = candidate["observed"].get(entity_id, {})
            candidate["observed"][entity_id] = {
                **previous,
                "last_day": max(current["report_day"], previous.get("last_day", 0)),
                "unfiltered": True,
            }
        if candidate == current:
            return authorized()
        candidate["edit_revision"] = current.get("edit_revision", 0) + 1
        before, after = _effective(current), _effective(candidate)
        candidate["effective"] = after
        if before != after:
            candidate["revision"] += 1
            candidate["last_change"] = {
                "reasons": ["native_consumption"],
                "added": sorted(set(after) - set(before)),
                "removed": sorted(set(before) - set(after)),
                "at": dt_util.utcnow().isoformat(),
            }
        if (
            candidate["edit_revision"] > _MAX_EDIT_REVISION
            or candidate["revision"] > _MAX_EDIT_REVISION
            or len(candidate["observed"]) > MAX_ENTITY_IDS
            or not _valid(candidate, dashboard)
        ):
            return False
        key = storage_key(dashboard)
        try:
            previous = await Store[dict[str, Any]](
                self.hass, 1, key, read_only=True
            ).async_load()
        except HomeAssistantError:
            return False
        if previous is None or not _valid(previous, dashboard) or not authorized():
            return False
        store = _ManualStore(self.hass, 1, key, atomic_writes=True)
        finished = self._consumption_write_done = asyncio.Event()
        committed = False
        try:
            await store.async_save(candidate)
            if authorized():
                self.documents[dashboard] = candidate
                self._raw_dirty.discard(dashboard)
                committed = True
                self._notify_documents()
        except OSError:
            return False
        finally:
            try:
                if not committed:
                    await self._async_restore_consumption(store, previous)
            finally:
                self._consumption_write_done = None
                finished.set()
        return committed

    async def _async_restore_consumption(
        self, store: _ManualStore, previous: dict[str, Any]
    ) -> None:
        # Keep the owner lock and make reload restore the exact prior disk
        # state if the immediate rollback cannot be confirmed.
        state = self.hass.data[DOMAIN]
        rollback = state[_DATA_UNCONFIRMED_WRITE] = _UnconfirmedWrite(
            store.key,
            store.version,
            store.minor_version,
            previous,
            self,
            rollback_required=True,
        )
        self.unavailable["index"] = "storage_error"
        try:
            await store.async_save(previous, rollback=rollback)
        except OSError:
            pass
        finally:
            if store.confirmed is previous:
                state.pop(_DATA_UNCONFIRMED_WRITE)
                self.unavailable.pop("index")

    def _fence_context(self, dashboard: str | None = None) -> None:
        keys = (
            self.documents.keys() | self._pending_analyses
            if dashboard is None
            else (dashboard,)
        )
        for key in keys:
            self._context_fences[key] = self._context_fences.get(key, 0) + 1

    async def _retire_document(self, key: str, doc: dict[str, Any], now: Any) -> None:
        if any(
            row["dashboard"] == key
            and row["incarnation"] == doc["incarnation"]
            and "removal" in row
            for row in self._retired_locators()
        ):
            raise OSError("Retired filter document removal is pending")
        archive = (
            key not in self.browsers
            or any(key in scope for scope in self.scopes.values())
            or _has_manual_intent(doc)
        )
        if archive:
            retired_key = f"{storage_key(key)}.retired.{doc['incarnation']}"
            archived = {
                field: value
                for field, value in doc.items()
                if field != "raw_observations"
            }
            await _ManualStore(
                self.hass, 1, retired_key, atomic_writes=True
            ).async_save(copy.deepcopy(archived) | {"retired_at": now.isoformat()})
            if not any(
                isinstance(row, dict) and row.get("storage_key") == retired_key
                for row in self.retired
            ):
                retirement = {
                    "dashboard": key,
                    "identity": doc["identity"],
                    "incarnation": doc["incarnation"],
                    "storage_key": retired_key,
                    "retired_at": now.isoformat(),
                }
                self.retired.append(retirement)
                try:
                    # Publish the archive locator before removing its active copy.
                    await self._save_index()
                except BaseException:
                    self.retired.remove(retirement)
                    raise
        await Store[dict[str, Any]](self.hass, 1, storage_key(key)).async_remove()
        self.documents.pop(key, None)
        self._indexed.discard(key)
        self._retired_contexts.discard(key)

    async def _save_index(self, *, retired: list[dict[str, Any]] | None = None) -> None:
        if "index" in self.unavailable:
            return
        for key in self.documents.keys() - self._indexed:
            await _ManualStore(
                self.hass, 1, storage_key(key), atomic_writes=True
            ).async_save(self.documents[key])
        data: dict[str, Any] = {
            "dashboards": sorted(self.documents.keys() | self.invalid),
            "panels": copy.deepcopy(self.panels),
            "browsers": copy.deepcopy(self.browsers),
            "retired": copy.deepcopy(self.retired if retired is None else retired),
        }
        try:
            await self.index.async_save(data)
        finally:
            if self.index.confirmed is data:
                self._indexed = set(data["dashboards"])
                if retired is not None:
                    self.retired = retired
                    self._notify_documents()

    async def async_get_document(self, dashboard: str) -> dict[str, Any] | None:
        """Read an independent diagnostic snapshot, never a mutable live document."""
        doc = self.documents.get(dashboard)
        return copy.deepcopy(doc) if doc is not None else None

    def _retired_locators(self) -> list[dict[str, Any]]:
        """Validate indexed custody before following any archive locator."""
        if (
            self._stopped
            or "index" in self.unavailable
            or _DATA_UNCONFIRMED_WRITE in self.hass.data.get(DOMAIN, {})
        ):
            raise ManualEditError("storage_error")
        rows = []
        seen: set[tuple[str, str]] = set()
        for row in self.retired:
            if not isinstance(row, dict):
                raise ManualEditError("invalid_document")
            dashboard, incarnation = row.get("dashboard"), row.get("incarnation")
            if (
                not isinstance(dashboard, str)
                or not _dashboard_key(dashboard)
                or not isinstance(incarnation, str)
                or re.fullmatch(r"[a-f0-9]{32}", incarnation) is None
                or not isinstance(row.get("identity"), str)
                or not row["identity"]
                or not _valid_date(row.get("retired_at"))
                or row.get("storage_key")
                != f"{storage_key(dashboard)}.retired.{incarnation}"
                or (dashboard, incarnation) in seen
                or ("removal" in row and not _valid_retired_removal(row["removal"]))
            ):
                raise ManualEditError("invalid_document")
            seen.add((dashboard, incarnation))
            rows.append(row)
        return rows

    async def async_list_retired(self) -> list[dict[str, Any]]:
        """Copy safe catalogue metadata; the caller holds the owner lock."""
        return [
            {
                key: copy.deepcopy(row[key])
                for key in (
                    "dashboard",
                    "identity",
                    "incarnation",
                    "retired_at",
                    "removal",
                )
                if key in row
            }
            for row in sorted(
                self._retired_locators(),
                key=lambda row: (row["dashboard"], row["incarnation"]),
            )
        ]

    def _retired_locator(
        self, dashboard: str, retired_incarnation: str
    ) -> dict[str, Any]:
        if (
            not _dashboard_key(dashboard)
            or not isinstance(retired_incarnation, str)
            or re.fullmatch(r"[a-f0-9]{32}", retired_incarnation) is None
        ):
            raise ManualEditError("invalid_edit")
        locator = next(
            (
                row
                for row in self._retired_locators()
                if row["dashboard"] == dashboard
                and row["incarnation"] == retired_incarnation
            ),
            None,
        )
        if locator is None:
            raise ManualEditError("retired_not_found")
        return locator

    async def _async_read_retired(
        self, locator: dict[str, Any]
    ) -> dict[str, Any] | None:
        try:
            archive = await Store[dict[str, Any]](
                self.hass, 1, locator["storage_key"], read_only=True
            ).async_load()
        except (HomeAssistantError, OSError) as err:
            raise ManualEditError("storage_error") from err
        if archive is not None and (
            not _valid(archive, locator["dashboard"])
            or archive["incarnation"] != locator["incarnation"]
            or archive["identity"] != locator["identity"]
            or not _valid_date(archive.get("retired_at"))
        ):
            raise ManualEditError("invalid_document")
        return copy.deepcopy(archive)

    async def async_get_retired(
        self, dashboard: str, retired_incarnation: str
    ) -> dict[str, Any]:
        """Read one validated full archive; the caller holds the owner lock."""
        locator = self._retired_locator(dashboard, retired_incarnation)
        if "removal" in locator:
            raise ManualEditError("removal_pending")
        archive = await self._async_read_retired(locator)
        if archive is None:
            raise ManualEditError("retired_not_found")
        return archive

    async def async_remove_retired(
        self,
        dashboard: str,
        retired_incarnation: str,
        *,
        retired_snapshot: str,
        actor_id: str,
        authorize: Callable[[], Awaitable[bool]],
    ) -> dict[str, Any]:
        """Keep custody of every deletion phase despite caller cancellation."""
        if (
            not isinstance(retired_snapshot, str)
            or re.fullmatch(r"[a-f0-9]{64}", retired_snapshot) is None
            or not isinstance(actor_id, str)
            or not 1 <= len(actor_id) <= 128
        ):
            raise ManualEditError("invalid_edit")
        task = self.hass.async_create_task(
            self._async_remove_retired(
                dashboard, retired_incarnation, retired_snapshot, actor_id, authorize
            ),
            f"{DOMAIN} retired filter document removal",
            eager_start=False,
        )
        cancellation = None
        while not task.done():
            try:
                await asyncio.wait((task,))
            except asyncio.CancelledError as err:
                cancellation = err
        result = task.result()
        if cancellation is not None:
            raise cancellation
        return result

    async def _async_remove_retired(
        self,
        dashboard: str,
        retired_incarnation: str,
        snapshot: str,
        actor_id: str,
        authorize: Callable[[], Awaitable[bool]],
    ) -> dict[str, Any]:
        async with self.lock:
            locator = self._retired_locator(dashboard, retired_incarnation)
            removal = locator.get("removal")
            if removal is not None and removal["snapshot"] != snapshot:
                raise ManualEditError("snapshot_changed")
            archive = await self._async_read_retired(locator)
            if archive is None:
                if removal is None:
                    raise ManualEditError("retired_not_found")
            elif (
                await self.hass.async_add_executor_job(retired_snapshot, archive)
                != snapshot
            ):
                raise ManualEditError("snapshot_changed")
            if await authorize() is not True:
                raise ManualEditError("unauthorized")
            # Authorization may have stopped/replaced the service. A current
            # replacement route is unrelated; only this old active copy blocks.
            self._retired_locators()
            current = self.documents.get(dashboard)
            if current is not None and current["incarnation"] == retired_incarnation:
                raise ManualEditError("retirement_pending")
            try:
                if removal is None:
                    marked = copy.deepcopy(self.retired)
                    target = marked[self.retired.index(locator)]
                    target["removal"] = {
                        "snapshot": snapshot,
                        "actor": actor_id,
                        "at": dt_util.utcnow().isoformat(),
                    }
                    await self._save_index(retired=marked)
                    if self.retired is not marked:
                        raise OSError("Retired removal intent was not confirmed")
                # The durable marker owns an absent archive even if this call
                # loses its result or final index confirmation fails.
                key = locator["storage_key"]
                await Store[dict[str, Any]](self.hass, 1, key).async_remove()
                if (
                    await Store[dict[str, Any]](
                        self.hass, 1, key, read_only=True
                    ).async_load()
                    is not None
                ):
                    raise OSError("Retired archive removal was not confirmed")
                remaining = [
                    row
                    for row in self.retired
                    if (row["dashboard"], row["incarnation"])
                    != (dashboard, retired_incarnation)
                ]
                await self._save_index(retired=remaining)
                if self.retired is not remaining:
                    raise OSError("Retired removal index was not confirmed")
            except (HomeAssistantError, OSError) as err:
                raise ManualEditError("storage_error") from err
            return {
                "dashboard": dashboard,
                "retired_incarnation": retired_incarnation,
                "removed": True,
            }

    async def async_adopt_retired_pins(
        self,
        dashboard: str,
        retired_incarnation: str,
        *,
        retired_snapshot: str,
        incarnation: str,
        edit_revision: int,
        actor_id: str,
        authorize: Callable[[], Awaitable[bool]],
    ) -> dict[str, Any]:
        """Import only historical pins through the existing manual transaction."""
        if (
            not _dashboard_key(dashboard)
            or not isinstance(retired_snapshot, str)
            or re.fullmatch(r"[a-f0-9]{64}", retired_snapshot) is None
            or type(edit_revision) is not int
            or not 0 <= edit_revision <= _MAX_EDIT_REVISION
            or not isinstance(actor_id, str)
            or not 1 <= len(actor_id) <= 128
        ):
            raise ManualEditError("invalid_edit")
        async with self.lock:
            if (
                self._stopped
                or _DATA_UNCONFIRMED_WRITE in self.hass.data.get(DOMAIN, {})
                or "index" in self.unavailable
            ):
                raise ManualEditError("storage_error")
            archive = await self.async_get_retired(dashboard, retired_incarnation)
            if (
                await self.hass.async_add_executor_job(
                    _retired_digest, b"pa-entity-filter-retired-archive-v1\0", archive
                )
                != retired_snapshot
            ):
                raise ManualEditError("snapshot_changed")
            current = self.documents.get(dashboard)
            if current is not None and current["incarnation"] == retired_incarnation:
                raise ManualEditError("retirement_pending")
            try:
                registry = dashboard_registry(self.hass)
            except AnalysisUnavailable as err:
                raise ManualEditError("analysis_unavailable") from err
            if current is None or dashboard not in registry:
                raise ManualEditError("not_found")
            if (
                current["incarnation"] != incarnation
                or current["identity"] != registry[dashboard]["identity"]
                or dashboard in self._retired_contexts
            ):
                raise ManualEditError("stale_incarnation")
            if not _valid(current, dashboard):
                raise ManualEditError("invalid_edit")
            if current.get("edit_revision", 0) != edit_revision:
                raise ManualEditError("conflict")
            old_pins, exclusions = set(current["pins"]), set(current["exclusions"])
            source_pins = set(archive["pins"])
            added = source_pins - old_pins - exclusions
            candidate = copy.deepcopy(current)
            changed = bool(added)
            if changed:
                now = dt_util.utcnow().isoformat()
                candidate["pins"] = sorted(old_pins | added)
                for entity_id in sorted(added):
                    candidate.setdefault("manual_entries", {})[entity_id] = {
                        "mode": "pinned",
                        "actor": actor_id,
                        "at": now,
                    }
                candidate["edit_revision"] = edit_revision + 1
                before, after = _effective(current), _effective(candidate)
                candidate["effective"] = after
                if before != after:
                    candidate["revision"] += 1
                    candidate["last_change"] = {
                        "reasons": ["retired_pins_adopted"],
                        "added": sorted(set(after) - set(before)),
                        "removed": sorted(set(before) - set(after)),
                        "at": now,
                    }
                if not _valid(candidate, dashboard):
                    raise ManualEditError("result_limit")
            if dashboard not in self._indexed:
                try:
                    await self._save_index()
                except OSError as err:
                    raise ManualEditError("storage_error") from err
                if dashboard not in self._indexed:
                    raise ManualEditError("storage_error")
            if await authorize() is not True:
                raise ManualEditError("unauthorized")
            if self._stopped or _DATA_UNCONFIRMED_WRITE in self.hass.data.get(
                DOMAIN, {}
            ):
                raise ManualEditError("storage_error")
            try:
                latest = dashboard_registry(self.hass).get(dashboard)
            except AnalysisUnavailable as err:
                raise ManualEditError("analysis_unavailable") from err
            if (
                latest is None
                or latest["identity"] != current["identity"]
                or dashboard in self._retired_contexts
            ):
                raise ManualEditError("stale_incarnation")
            if changed:
                store = _ManualStore(
                    self.hass, 1, storage_key(dashboard), atomic_writes=True
                )
                try:
                    try:
                        await store.async_save(candidate)
                    finally:
                        if store.confirmed is candidate:
                            self.documents[dashboard] = candidate
                            self._notify_documents()
                except OSError as err:
                    raise ManualEditError("storage_error") from err
            return {
                "dashboard": dashboard,
                "incarnation": incarnation,
                "edit_revision": candidate.get("edit_revision", 0),
                "revision": candidate["revision"],
                "retired_incarnation": retired_incarnation,
                "changed": changed,
                "added": len(added),
                "already_pinned": len(source_pins & old_pins),
                "skipped_excluded": len(source_pins & exclusions),
            }

    async def _seed_admission(
        self, dashboard: str, inventory: SeedInventory, *, settle_only: bool = False
    ) -> tuple[Any, ...]:
        """Authenticate supplied peers and independently determine peer coverage."""
        from .transport_sessions import DATA_TRANSPORT, async_get_sessions

        state = self.hass.data.get(DOMAIN, {})
        if state.get(DATA_TRANSPORT) is None:
            raise ManualEditError("inventory_changed")
        sessions = async_get_sessions(self.hass)
        homes: dict[str, tuple[Any, ...]] = {}
        panel_rows = {
            key: (value["home"], value.get("user_id"))
            for key, value in self.panels.items()
        }
        scope_rows = tuple(
            sorted((key, tuple(sorted(value))) for key, value in self.scopes.items())
        )
        scoped = dict(scope_rows)
        from homeassistant.components.frontend import storage

        for panel_id, (registered_home, registered_user) in panel_rows.items():
            home = registered_home.strip("/")
            user_store = system_store = None
            user_default = system_default = None
            if not home:
                try:
                    await self._subscribe_user(registered_user)
                    user_store = self._users.get(registered_user or "")
                    if user_store is not None:
                        user_default = (
                            cast(Any, user_store).data.get("core") or {}
                        ).get("default_panel")
                    home = user_default or ""
                    if not home:
                        system_store = await storage.async_system_store(self.hass)
                        system_default = (system_store.data.get("core") or {}).get(
                            "default_panel"
                        )
                        home = system_default or "lovelace"
                except OSError, HomeAssistantError:
                    # An unreadable home may belong to this dashboard. It can
                    # never complete coverage or authenticate a supplied peer.
                    homes[panel_id] = (
                        None,
                        user_store,
                        user_default,
                        system_store,
                        system_default,
                    )
                    continue
            homes[panel_id] = (
                str(home).strip("/").split("/")[0],
                user_store,
                user_default,
                system_store,
                system_default,
            )
        relevant = {
            panel_id
            for panel_id in panel_rows.keys() | scoped.keys()
            if dashboard in scoped.get(panel_id, ())
            or homes.get(panel_id, (None,))[0] == dashboard
            or (panel_id in homes and homes[panel_id][0] is None)
        }
        supplied = {p.entry_id for p in inventory.panels}
        if not supplied <= relevant:
            raise ManualEditError("inventory_changed")
        complete = relevant == supplied and all(
            row[0] is not None for row in homes.values()
        )
        admissions: list[tuple[Any, ...]] = []
        for panel in inventory.panels:
            entry = self.hass.config_entries.async_get_entry(panel.entry_id)
            session = sessions.get(panel.entry_id)
            if (
                entry is None
                or session is not panel.session
                or sessions.for_request(panel.token, panel.connection) is not session
                or session is None
                or session.closed_at is not None
                or session.token != panel.token
                or session.connection is not panel.connection
                or session.entry_id != panel.entry_id
                or session.user_id != panel.user_id
                or entry.data.get(CONF_TRANSPORT_USER_ID) != panel.user_id
                or homes.get(panel.entry_id, (None,))[0] != panel.home_dashboard
                or self.panels.get(panel.entry_id, {}).get("user_id") != panel.user_id
            ):
                raise ManualEditError("inventory_changed")
            entry_data = dict(entry.data)
            user = await self.hass.auth.async_get_user(panel.user_id)
            ids = set(panel.subscribed) | {i.entity_id for i in panel.manual}
            aliases = self.documents.get(dashboard, {}).get("renames", {})
            # Raw custody stays intact, but a retained registry rename also
            # requires permission for the current pin destination.
            if not settle_only:
                ids.update(
                    aliases.get(i.entity_id, i.entity_id)
                    for i in panel.manual
                    if i.pinned
                )
            previous = next(
                (
                    row
                    for row in self.documents.get(dashboard, {}).get("seeded", [])
                    if isinstance(row, dict) and row["entry_id"] == panel.entry_id
                ),
                None,
            )
            if (
                not settle_only
                and (retained := _retained_seed_pins(previous, panel, aliases))
                is not None
            ):
                ids.update(retained)
            if (
                user is None
                or user.id != panel.user_id
                or not user.is_active
                or user.system_generated
                or evidence.dashboard_metadata(self, user, dashboard) is None
                or evidence.dashboard_metadata(self, user, panel.home_dashboard) is None
                or any(not user.permissions.check_entity(i, POLICY_READ) for i in ids)
            ):
                raise ManualEditError("unauthorized")
            admissions.append((panel, entry, entry_data, user, user.permissions, ids))
        captured = (
            sessions,
            panel_rows,
            homes,
            scope_rows,
            tuple(admissions),
            complete,
            tuple(sorted(relevant)),
        )
        if not self._seed_admission_current(dashboard, captured):
            raise ManualEditError("inventory_changed")
        return captured

    def _seed_admission_current(
        self, dashboard: str, captured: tuple[Any, ...]
    ) -> bool:
        from .transport_sessions import DATA_TRANSPORT

        sessions, panels, homes, scopes, admissions, _complete, _relevant = captured
        if (
            self.hass.data.get(DOMAIN, {}).get(DATA_TRANSPORT) is not sessions
            or panels
            != {
                key: (value.get("home"), value.get("user_id"))
                for key, value in self.panels.items()
            }
            or scopes
            != tuple(
                sorted(
                    (key, tuple(sorted(value))) for key, value in self.scopes.items()
                )
            )
        ):
            return False
        for panel_id, (
            _,
            user_store,
            user_default,
            system_store,
            system_default,
        ) in homes.items():
            if (
                user_store is not None
                and (
                    self._users.get(self.panels[panel_id].get("user_id") or "")
                    is not user_store
                    or (cast(Any, user_store).data.get("core") or {}).get(
                        "default_panel"
                    )
                    != user_default
                )
            ) or (
                system_store is not None
                and (
                    (system_store.data.get("core") or {}).get("default_panel")
                    != system_default
                )
            ):
                return False
        for panel, entry, entry_data, user, permissions, ids in admissions:
            session = panel.session
            if (
                entry is None
                or sessions.get(panel.entry_id) is not session
                or sessions.for_request(panel.token, panel.connection) is not session
                or session.closed_at is not None
                or session.token != panel.token
                or session.connection is not panel.connection
                or session.entry_id != panel.entry_id
                or session.user_id != panel.user_id
                or self.hass.config_entries.async_get_entry(panel.entry_id) is not entry
                or dict(cast(Any, entry).data) != entry_data
                or user.id != panel.user_id
                or not user.is_active
                or user.system_generated
                or user.permissions != permissions
                or evidence.dashboard_metadata(self, user, dashboard) is None
                or evidence.dashboard_metadata(self, user, panel.home_dashboard) is None
                or any(not user.permissions.check_entity(i, POLICY_READ) for i in ids)
            ):
                return False
        return True

    def seed_pin_owners_needing_custody(
        self, dashboard: str, entry_id: str | None
    ) -> tuple[str, ...]:
        """Return unresolved peers from the caller-held owner snapshot."""
        document = self.documents[dashboard]
        aliases = document.get("renames", {})
        return tuple(
            sorted(
                row["entry_id"]
                for row in document["seeded"]
                if isinstance(row, dict)
                and row["entry_id"] != entry_id
                and "pin_ownership_version" not in row
                and any(intent["pinned"] for intent in row["manual"])
                and not _legacy_pin_claims_consistent(row, aliases)
            )
        )

    async def async_seed_panel(
        self,
        dashboard: str,
        entry_id: str,
        inventory: SeedInventory,
        *,
        incarnation: str,
        edit_revision: int,
        published_fence: PublishedReadFence,
        authorize: Callable[[], Awaitable[bool]],
        settle_only: bool = False,
    ) -> dict[str, Any]:
        """Confirm native manual intent and an optional filtered baseline."""
        _validate_seed_inventory(inventory)
        if (
            not _dashboard_key(dashboard)
            or not _seed_id(entry_id)
            or not isinstance(incarnation, str)
            or not incarnation
            or type(edit_revision) is not int
            or not 0 <= edit_revision <= _MAX_EDIT_REVISION
            or not isinstance(published_fence, PublishedReadFence)
            or dashboard not in {row.dashboard for row in published_fence.documents}
            or not callable(authorize)
            or type(settle_only) is not bool
        ):
            raise ManualEditError("invalid_seed")
        target = next((p for p in inventory.panels if p.entry_id == entry_id), None)
        if target is None or (target.home_dashboard != dashboard) != settle_only:
            raise ManualEditError("invalid_seed")
        # A first unfiltered target may preserve manual intent, never observations.
        if (
            target.authority not in ("panel", "server")
            or (settle_only and target.stream == "filtered")
            or (
                target.stream != "filtered"
                and (target.authority != "panel" or target.subscribed)
            )
            or not target.filtering_enabled
            or not target.automatic
        ):
            raise ManualEditError("not_commandable")
        async with self.lock:
            if settle_only and dashboard not in self.scopes.get(entry_id, ()):
                raise ManualEditError("inventory_changed")
            if (
                self._stopped
                or self.hass.data.get(DOMAIN, {}).get(DATA_DOCUMENTS) is not self
                or _DATA_UNCONFIRMED_WRITE in self.hass.data.get(DOMAIN, {})
                or "index" in self.unavailable
                or self.hass.state in {CoreState.stopping, CoreState.final_write}
            ):
                raise ManualEditError("storage_error")
            current = self.documents.get(dashboard)
            try:
                metadata = dashboard_registry(self.hass).get(dashboard)
            except AnalysisUnavailable as err:
                raise ManualEditError("analysis_unavailable") from err
            if current is None or metadata is None:
                raise ManualEditError("not_found")
            if (
                current["incarnation"] != incarnation
                or metadata["identity"] != current["identity"]
                or dashboard in self._retired_contexts
            ):
                raise ManualEditError("stale_incarnation")
            if not _valid(current, dashboard):
                raise ManualEditError("invalid_seed")
            if current.get("edit_revision", 0) != edit_revision:
                raise ManualEditError("conflict")
            if any(
                type(current.get(name)) is not int
                or not 0 <= current[name] <= _MAX_EDIT_REVISION
                for name in (
                    "revision",
                    "source_revision",
                    "audit_generation",
                    "report_day",
                )
            ):
                raise ManualEditError("result_limit")
            if not self.published_read_fence_current(published_fence):
                raise ManualEditError("analysis_unavailable")
            admission = await self._seed_admission(
                dashboard, inventory, settle_only=settle_only
            )
            # A token can be reused by a replacement accepted session. Retain one
            # owner-local nonce for each actual handle across service replacement.
            handles = self.hass.data[DOMAIN].setdefault(_DATA_SEED_HANDLES, {})
            sessions = admission[0]
            for key in list(handles):
                if sessions.get(key) is not handles[key][0]:
                    handles.pop(key)
            if entry_id not in handles:
                if len(handles) >= 128:
                    raise ManualEditError("result_limit")
                handles[entry_id] = (
                    target.session,
                    target.connection,
                    uuid.uuid4().hex,
                )
            elif handles[entry_id][1] is not target.connection:
                raise ManualEditError("inventory_changed")
            unsupported_build = (
                target.session.app_version_code
                if target.add_policy_unavailable
                else None
            )
            policy_facts = sorted(
                (panel.entry_id, panel.auto_static, panel.auto_runtime)
                for panel in inventory.panels
                if panel.auto_static is not None
            )
            handover = _retired_digest(
                b"pa-entity-filter-seed-handover-v1\0",
                [
                    handles[entry_id][2],
                    target.token,
                    target.custody_hash,
                    target.authority,
                    target.stream,
                    target.filtering_enabled,
                    target.automatic,
                    target.history,
                    sorted(target.subscribed),
                    sorted((i.entity_id, i.pinned, i.excluded) for i in target.manual),
                    sorted((g.type, g.view) for g in target.acknowledgements),
                    admission[5:],
                    *([policy_facts] if policy_facts else []),
                    *(
                        [{"add_policy_unavailable_build": unsupported_build}]
                        if unsupported_build is not None
                        else []
                    ),
                    sorted(
                        (
                            panel.entry_id,
                            panel.home_dashboard,
                            panel.custody_hash,
                            panel.authority,
                            panel.stream,
                            panel.filtering_enabled,
                            panel.automatic,
                            panel.history,
                            sorted(panel.subscribed),
                            sorted(
                                (intent.entity_id, intent.pinned, intent.excluded)
                                for intent in panel.manual
                            ),
                            sorted(
                                (group.type, group.view)
                                for group in panel.acknowledgements
                            ),
                        )
                        for panel in inventory.panels
                    ),
                ],
            )
            previous = next(
                (
                    row
                    for row in current["seeded"]
                    if (row if isinstance(row, str) else row["entry_id"]) == entry_id
                ),
                None,
            )
            if settle_only:
                previous = None
            previous_policy = (
                previous.get("add_policy") if isinstance(previous, dict) else None
            )
            if (
                previous_policy is not None
                and target.authority == "panel"
                and target.auto_static is None
            ):
                raise ManualEditError("invalid_seed")
            seed_manual = () if settle_only else target.manual
            aliases = current.get("renames", {})
            ownership_state: dict[str, Any] = {
                "pin_ownership_version": _PIN_OWNERSHIP_VERSION
            }
            surviving_legacy_pins = (
                {
                    intent["entity_id"]
                    for intent in previous["manual"]
                    if intent["pinned"]
                }
                & {intent.entity_id for intent in seed_manual if intent.pinned}
                if isinstance(previous, dict)
                and "pin_ownership_version" not in previous
                else set()
            )
            if isinstance(previous, dict) and surviving_legacy_pins:
                if not _legacy_pin_claims_consistent(previous, aliases):
                    if target.stream != "filtered":
                        # A scan cannot identify an unchanged historical pin.
                        raise LegacyPinOwnershipError((entry_id,))
                    ownership_state = {"pin_ownership_unresolved": True}
                elif target.stream == "filtered" and not {
                    aliases.get(i, i) for i in surviving_legacy_pins
                } <= {aliases.get(i, i) for i in previous["imported_pins"]}:
                    # The filtered baseline does not import surviving raw pins
                    # or certify an unrecorded claim as authoritative empty.
                    ownership_state = {}
            if (
                target.stream == "filtered"
                and isinstance(previous, dict)
                and previous["imported_pins"]
                and (
                    previous.get("pin_ownership_unresolved") is True
                    or not any(intent["pinned"] for intent in previous["manual"])
                    or {
                        intent["entity_id"]
                        for intent in previous["manual"]
                        if intent["pinned"]
                    }
                    - {intent.entity_id for intent in seed_manual if intent.pinned}
                )
            ):
                # Filtered continuity retains the serving baseline, but a native
                # withdrawal no longer proves that aggregate is current intent.
                ownership_state = {"pin_ownership_unresolved": True}
            entries = current.get("manual_entries", {})
            retained_pins = (
                set() if settle_only else _retained_seed_pins(previous, target, aliases)
            )
            incoming_pins = (
                retained_pins
                if retained_pins is not None
                else {
                    aliases.get(intent.entity_id, intent.entity_id)
                    for intent in seed_manual
                    if intent.pinned and intent.entity_id not in entries
                }
            ) - set(entries)
            retired_peer_pins = {
                aliases.get(entity_id, entity_id)
                for row in current["seeded"]
                if isinstance(row, dict)
                and (settle_only or row["entry_id"] != entry_id)
                and not any(intent["pinned"] for intent in row["manual"])
                for entity_id in row["imported_pins"]
            }
            changed = (
                bool(retired_peer_pins)
                if settle_only
                else (
                    not isinstance(previous, dict)
                    or previous["handover"] != handover
                    or {
                        key: previous[key]
                        for key in ("pin_ownership_version", "pin_ownership_unresolved")
                        if key in previous
                    }
                    != ownership_state
                    or (target.stream != "filtered" and bool(retired_peer_pins))
                )
            )
            if target.stream != "filtered":
                other_pins = {
                    entity_id
                    for row in current["seeded"]
                    if isinstance(row, dict)
                    and (settle_only or row["entry_id"] != entry_id)
                    for entity_id in _current_seed_pins(row, aliases)
                }
                owners = self.seed_pin_owners_needing_custody(
                    dashboard, None if settle_only else entry_id
                )
                unresolved_peer_pins = {
                    aliases.get(entity_id, entity_id)
                    for row in current["seeded"]
                    if isinstance(row, dict)
                    and row["entry_id"] in owners
                    and row.get("pin_ownership_unresolved") is True
                    for entity_id in row["imported_pins"]
                }
                ownership_dependencies = (
                    (
                        (
                            {
                                aliases.get(entity_id, entity_id)
                                for entity_id in previous["imported_pins"]
                            }
                            if isinstance(previous, dict)
                            else set()
                        )
                        | retired_peer_pins
                        | unresolved_peer_pins
                    )
                    - incoming_pins
                    - set(entries)
                    - other_pins
                )
                ownership_dependencies &= set(current["pins"])
                if ownership_dependencies and owners:
                    # A first offer cannot rely on an unresolved peer baseline
                    # or withdraw a possibly shared pin. Refresh its owner first.
                    raise LegacyPinOwnershipError(owners)
            candidate = copy.deepcopy(current)
            now = dt_util.utcnow().isoformat()
            added_observed: set[str] = set()
            added_pins: set[str] = set()
            if changed:
                # Seed membership is a distinct migration, not raw-evidence promotion.
                added_observed = (
                    set() if settle_only else set(target.subscribed)
                ) - set(current["observed"])
                for entity_id in sorted(added_observed):
                    candidate["observed"][entity_id] = {
                        "last_day": current["report_day"]
                    }
                pins, exclusions = set(candidate["pins"]), set(candidate["exclusions"])
                entries = candidate.get("manual_entries", {})
                inactive = (
                    candidate.get("inactive_exclusions", {})
                    if settle_only
                    else candidate.setdefault("inactive_exclusions", {})
                )
                aliases = current.get("renames", {})
                imported_pins = {
                    aliases.get(i, i)
                    for row in current["seeded"]
                    if isinstance(row, dict)
                    for i in row["imported_pins"]
                }
                # Older seeds recorded only the first peer to add a pin. Retain
                # their compatibility recovery, without treating complete raw
                # snapshots as new claims on a later reused entity spelling.
                for row in candidate["seeded"]:
                    if (
                        not settle_only
                        and isinstance(row, dict)
                        and row["entry_id"] != entry_id
                    ):
                        owned_pins = {aliases.get(i, i) for i in row["imported_pins"]}
                        if _legacy_pin_claims_consistent(row, aliases):
                            owned_pins.update(
                                aliases.get(intent["entity_id"], intent["entity_id"])
                                for intent in row["manual"]
                                if intent["pinned"]
                                and aliases.get(
                                    intent["entity_id"], intent["entity_id"]
                                )
                                in imported_pins
                            )
                        row["imported_pins"] = sorted(owned_pins)
                imported_exclusions = {
                    i
                    for row in current["seeded"]
                    if isinstance(row, dict)
                    for i in row["imported_exclusions"]
                }
                conflict_all = not admission[5] or any(
                    p.entry_id != entry_id and p.stream != "filtered"
                    for p in inventory.panels
                )
                conflicting = {
                    i
                    for p in inventory.panels
                    if p.entry_id != entry_id
                    for i in (
                        *p.subscribed,
                        *(
                            aliases.get(m.entity_id, m.entity_id)
                            for m in p.manual
                            if m.pinned
                        ),
                    )
                }
                # Later peers may contradict earlier imported exclusions.
                for entity_id in (
                    set()
                    if settle_only
                    else exclusions & imported_exclusions - set(entries)
                ):
                    if (
                        conflict_all
                        or entity_id in conflicting
                        or entity_id in target.subscribed
                        or entity_id in incoming_pins
                    ):
                        exclusions.remove(entity_id)
                        inactive[entity_id] = {
                            "reason": "panel_conflict",
                            "source": entry_id,
                            "at": now,
                        }
                prior_pins = (
                    {aliases.get(i, i) for i in previous["imported_pins"]}
                    if isinstance(previous, dict)
                    else set()
                )
                prior_exclusions = (
                    set(previous["imported_exclusions"])
                    if isinstance(previous, dict)
                    else set()
                )
                if target.stream != "filtered":
                    # Replace this target's contribution from fresh custody and
                    # retire peers' confirmed withdrawals from the old baseline.
                    for row in candidate["seeded"]:
                        if (
                            isinstance(row, dict)
                            and (settle_only or row["entry_id"] != entry_id)
                            and not any(intent["pinned"] for intent in row["manual"])
                        ):
                            # Empty current custody withdraws this peer's old
                            # baseline; keep its raw receipt and attribution.
                            row["imported_pins"] = []
                    fresh_pins = incoming_pins - exclusions
                    other_pins = {
                        entity_id
                        for row in candidate["seeded"]
                        if isinstance(row, dict)
                        and (settle_only or row["entry_id"] != entry_id)
                        for entity_id in _current_seed_pins(row, aliases)
                    }
                    pins.difference_update(
                        (prior_pins | retired_peer_pins)
                        - fresh_pins
                        - set(entries)
                        - other_pins
                    )
                    prior_pins.intersection_update(fresh_pins)
                if retained_pins is not None:
                    prior_pins.difference_update(set(entries) | exclusions)
                for pin_id in sorted(incoming_pins - exclusions):
                    if pin_id not in pins:
                        added_pins.add(pin_id)
                    # Record shared imported ownership, preserving unattributed
                    # central membership as an independent contribution.
                    if pin_id not in pins or pin_id in imported_pins:
                        prior_pins.add(pin_id)
                    pins.add(pin_id)
                for intent in seed_manual:
                    entity_id = intent.entity_id
                    # Even explicit Automatic is retained as a central decision.
                    if entity_id in entries:
                        continue
                    if intent.excluded:
                        central_excluded = (
                            entity_id in exclusions
                            and entity_id not in imported_exclusions
                        )
                        if central_excluded:
                            continue
                        active = (
                            target.history == "never_served"
                            and previous is None
                            and target.authority == "panel"
                            and not conflict_all
                            and entity_id not in conflicting
                            and entity_id not in pins
                            and entity_id not in incoming_pins
                        )
                        if active:
                            exclusions.add(entity_id)
                            inactive.pop(entity_id, None)
                            prior_exclusions.add(entity_id)
                        else:
                            if entity_id in imported_exclusions:
                                exclusions.discard(entity_id)
                            if entity_id not in exclusions:
                                inactive.setdefault(
                                    entity_id,
                                    {
                                        "reason": "panel_conflict"
                                        if (
                                            conflict_all
                                            or entity_id in conflicting
                                            or entity_id in pins
                                            or entity_id in incoming_pins
                                        )
                                        else (
                                            "previously_served"
                                            if target.history == "previously_served"
                                            else "unverified_import"
                                        ),
                                        "source": entry_id,
                                        "at": now,
                                    },
                                )
                candidate["pins"], candidate["exclusions"] = (
                    sorted(pins),
                    sorted(exclusions),
                )
                if not settle_only:
                    groups = candidate.setdefault(
                        "imported_finding_acknowledgements", {}
                    )
                    restores = set(candidate.get("imported_finding_restores", []))
                    accepted_groups = {
                        _finding_group(acceptance["finding"])
                        for acceptance in candidate.get(
                            "finding_acceptances", {}
                        ).values()
                    }
                    for group in target.acknowledgements:
                        row = {"type": group.type, "view": group.view}
                        key = _finding_group(row)
                        if (
                            key not in restores | accepted_groups
                            and key not in candidate.get("finding_acknowledgements", {})
                        ):
                            groups.setdefault(
                                key, {**row, "entry_id": entry_id, "at": now}
                            )
                    record = {
                        "entry_id": entry_id,
                        "custody_hash": target.custody_hash,
                        "handover": handover,
                        "at": now,
                        "history": target.history,
                        "manual": [asdict(i) for i in target.manual],
                        "acknowledgements": [
                            asdict(g) for g in target.acknowledgements
                        ],
                        "imported_pins": sorted(prior_pins),
                        "imported_exclusions": sorted(prior_exclusions),
                        **ownership_state,
                    }
                    if target.auto_static is not None:
                        # After a server restore, its first filtered receipt proves
                        # current membership only. Once a baseline exists, only a
                        # new locally filtered handover may replace it.
                        baseline = sorted(target.subscribed)
                        if previous_policy is not None and (
                            target.stream != "filtered" or target.authority == "server"
                        ):
                            baseline = previous_policy["baseline"]
                        record["add_policy"] = {
                            "auto_static": target.auto_static,
                            "auto_runtime": target.auto_runtime,
                            "baseline": baseline,
                        }
                    elif previous_policy is not None:
                        record["add_policy"] = previous_policy
                    elif unsupported_build is not None:
                        record["add_policy_unavailable_build"] = unsupported_build
                    candidate["seeded"] = [
                        row
                        for row in candidate["seeded"]
                        if (row if isinstance(row, str) else row["entry_id"])
                        != entry_id
                    ] + [record]
                candidate["edit_revision"] = edit_revision + 1
                before, after = _effective(current), _effective(candidate)
                candidate["effective"] = after
                if before != after:
                    candidate["revision"] += 1
                    candidate["last_change"] = {
                        "reasons": ["panel_seed"],
                        "added": sorted(set(after) - set(before)),
                        "removed": sorted(set(before) - set(after)),
                        "at": now,
                    }
                if (
                    any(
                        type(candidate.get(k)) is not int
                        or not 0 <= candidate[k] <= _MAX_EDIT_REVISION
                        for k in (
                            "revision",
                            "edit_revision",
                            "source_revision",
                            "audit_generation",
                            "report_day",
                        )
                    )
                    or len(candidate["observed"]) > MAX_ENTITY_IDS
                    or not _valid(candidate, dashboard)
                ):
                    raise ManualEditError("result_limit")
            if dashboard not in self._indexed:
                try:
                    await self._save_index()
                except OSError as err:
                    raise ManualEditError("storage_error") from err
                if dashboard not in self._indexed:
                    raise ManualEditError("storage_error")
            final_admission = await self._seed_admission(
                dashboard, inventory, settle_only=settle_only
            )
            if (
                admission[:4] != final_admission[:4]
                or admission[5] != final_admission[5]
                or any(
                    old[1:3] != new[1:3] or old[4] != new[4]
                    for old, new in zip(admission[4], final_admission[4], strict=True)
                )
            ):
                raise ManualEditError("inventory_changed")
            if await authorize() is not True:
                raise ManualEditError("unauthorized")
            if (
                self._stopped
                or self.hass.data.get(DOMAIN, {}).get(DATA_DOCUMENTS) is not self
                or _DATA_UNCONFIRMED_WRITE in self.hass.data.get(DOMAIN, {})
                or self.hass.state in {CoreState.stopping, CoreState.final_write}
            ):
                raise ManualEditError("storage_error")
            try:
                latest = dashboard_registry(self.hass).get(dashboard)
            except AnalysisUnavailable as err:
                raise ManualEditError("analysis_unavailable") from err
            if (
                latest is None
                or latest["identity"] != current["identity"]
                or dashboard in self._retired_contexts
                or self.documents.get(dashboard) is not current
            ):
                raise ManualEditError("stale_incarnation")
            if not self._seed_admission_current(dashboard, final_admission):
                raise ManualEditError("inventory_changed")
            if not self.published_read_fence_current(published_fence):
                raise ManualEditError("analysis_unavailable")
            if changed:
                store = _ManualStore(
                    self.hass, 1, storage_key(dashboard), atomic_writes=True
                )
                try:
                    try:
                        await store.async_save(candidate)
                    finally:
                        if store.confirmed is candidate:
                            self.documents[dashboard] = candidate
                            self._notify_documents()
                except OSError as err:
                    raise ManualEditError("storage_error") from err
            return {
                "dashboard": dashboard,
                "entry_id": entry_id,
                "incarnation": incarnation,
                "edit_revision": candidate.get("edit_revision", 0),
                "revision": candidate["revision"],
                "changed": changed,
                "seeded": not settle_only,
                "added_observed": len(added_observed),
                "added_pins": len(added_pins),
                "inactive_exclusions": len(candidate.get("inactive_exclusions", {})),
            }

    def _manual_fence(self, dashboard: str) -> tuple[str, int, int]:
        return (
            self._context_epoch,
            self._context_fences.get(dashboard, 0),
            self._manual_mutation_epochs.get(dashboard, 0),
        )

    def manual_exclusion_confirmation(
        self, document: dict[str, Any], entity_id: str
    ) -> str | None:
        """Review token for one current static ID; callers hold the owner lock."""
        return self.manual_exclusion_confirmations(document, [entity_id]).get(entity_id)

    def manual_exclusion_confirmations(
        self, document: dict[str, Any], entity_ids: list[str]
    ) -> dict[str, str]:
        """Validate one copied snapshot once, then hash only the requested IDs."""
        key = document["dashboard"]
        record = self._manual_static_fences.get(key)
        if (
            record is None
            or record["fence"] != self._manual_fence(key)
            or not document["analysis_available"]
            or any(k in self.unavailable for k in (key, "adapter", "index"))
            or record["incarnation"] != document["incarnation"]
            or record["source_hash"] != document["source_hash"]
            or record["static"] != document["static"]
        ):
            return {}
        return {
            entity_id: hashlib.sha256(
                record["basis"] + b"\0" + entity_id.encode()
            ).hexdigest()
            for entity_id in entity_ids
            if entity_id in record["ids"]
        }

    def _finding_confirmation(self, document: dict[str, Any], key: str) -> str | None:
        record = self._manual_static_fences.get(document["dashboard"])
        if (
            record is None
            or record["fence"] != self._manual_fence(document["dashboard"])
            or not document["analysis_available"]
            or any(
                k in self.unavailable
                for k in (document["dashboard"], "adapter", "index")
            )
            or record["incarnation"] != document["incarnation"]
            or record["source_hash"] != document["source_hash"]
            or record["static"] != document["static"]
            or key not in record.get("broad_expansions", {})
        ):
            return None
        return hashlib.sha256(
            b"pa-entity-filter-finding-accept-v1\0"
            + record["basis"]
            + key.encode()
            + json.dumps(
                record["broad_expansions"][key], separators=(",", ":")
            ).encode()
        ).hexdigest()

    def finding_rows(self, document: dict[str, Any]) -> list[dict[str, Any]]:
        """Project current findings and safe attributed decisions under owner lock."""
        result = []
        acknowledgements = document.get("finding_acknowledgements", {})
        acceptances = document.get("finding_acceptances", {})
        current = {
            finding_id(f): f
            for f in document["findings"]
            if isinstance(f, dict)
            and all(
                isinstance(f.get(k), str) for k in ("type", "view", "source", "reason")
            )
        }
        retained = {
            finding_id(row["finding"]): row["finding"]
            for row in (*acknowledgements.values(), *acceptances.values())
        }
        for key, finding in (retained | current).items():
            if not isinstance(finding, dict) or any(
                not isinstance(finding.get(k), str)
                for k in ("type", "view", "source", "reason")
            ):
                continue
            key = finding_id(finding)
            acknowledgement = acknowledgements.get(_finding_group(finding))
            imported_acknowledgement = document.get(
                "imported_finding_acknowledgements", {}
            ).get(_finding_group(finding))
            acceptance = acceptances.get(key)
            row = {
                k: finding.get(k)
                for k in ("type", "view", "source", "reason", "size", "limit")
            }
            row.update(
                id=key,
                present=key in current,
                acknowledged=acknowledgement is not None
                or imported_acknowledgement is not None,
                accepted=acceptance is not None
                and _active_acceptance(document, acceptance),
                acceptance_stale=acceptance is not None
                and not _active_acceptance(document, acceptance),
            )
            for name, decision in (
                ("acknowledgement", acknowledgement),
                ("acceptance", acceptance),
            ):
                if decision is not None:
                    row[name] = {k: decision[k] for k in ("actor", "at")}
            if acknowledgement is None and imported_acknowledgement is not None:
                row["acknowledgement"] = {"actor": None, "at": None}
            token = self._finding_confirmation(document, key)
            if token is not None:
                row["acceptance_confirmation"] = token
            result.append(row)
        return result

    def clear_observed_confirmation(self, document: dict[str, Any]) -> dict[str, Any]:
        """Select promoted evidence and current owner fences, never raw activity."""
        key = document["dashboard"]
        selected = {
            name: document.get(name)
            for name in (
                "dashboard",
                "incarnation",
                "edit_revision",
                "observed",
                "report_day",
                "audit_generation",
                "audits",
                "source_revision",
                "source_binding",
                "static",
                "pins",
                "exclusions",
            )
        }
        selected["context_fence"] = self.context_fence(key)
        selected["manual_fence"] = self._manual_fence(key)
        return {
            "snapshot": _retired_digest(
                b"pa-entity-filter-clear-observed-v1\0", selected
            ),
            "count": len(document["observed"]),
        }

    async def async_clear_observed(
        self,
        dashboard: str,
        *,
        incarnation: str,
        edit_revision: int,
        observed_snapshot: str,
        authorize: Callable[[], Awaitable[bool]],
    ) -> dict[str, Any]:
        """Clear selected promoted evidence; raw diagnostics never become learned."""
        if (
            not _dashboard_key(dashboard)
            or not isinstance(incarnation, str)
            or not 1 <= len(incarnation) <= 128
            or type(edit_revision) is not int
            or not 0 <= edit_revision <= _MAX_EDIT_REVISION
            or not isinstance(observed_snapshot, str)
            or re.fullmatch(r"[a-f0-9]{64}", observed_snapshot) is None
        ):
            raise ManualEditError("invalid_edit")
        async with self.lock:
            if self._stopped or _DATA_UNCONFIRMED_WRITE in self.hass.data.get(
                DOMAIN, {}
            ):
                raise ManualEditError("storage_error")
            try:
                metadata = dashboard_registry(self.hass).get(dashboard)
            except AnalysisUnavailable as err:
                raise ManualEditError("analysis_unavailable") from err
            current = self.documents.get(dashboard)
            if current is None or metadata is None:
                raise ManualEditError("not_found")
            if (
                incarnation != current["incarnation"]
                or current["identity"] != metadata["identity"]
                or dashboard in self._retired_contexts
            ):
                raise ManualEditError("stale_incarnation")
            if not _valid(current, dashboard):
                raise ManualEditError("invalid_edit")
            if edit_revision != current.get("edit_revision", 0):
                raise ManualEditError("conflict")
            if (
                observed_snapshot
                != self.clear_observed_confirmation(current)["snapshot"]
            ):
                raise ManualEditError("snapshot_changed")
            count = len(current["observed"])
            candidate = copy.deepcopy(current)
            if count:
                candidate["observed"] = {}
                candidate["audits"] = {}
                candidate["edit_revision"] = edit_revision + 1
                candidate["audit_generation"] += 1
                before, after = _effective(current), _effective(candidate)
                candidate["effective"] = after
                if before != after:
                    candidate["revision"] += 1
                    candidate["last_change"] = {
                        "reasons": ["clear_observed"],
                        "added": sorted(set(after) - set(before)),
                        "removed": sorted(set(before) - set(after)),
                        "at": dt_util.utcnow().isoformat(),
                    }
            # Preflight response and increments before even index assurance.
            if any(
                type(candidate.get(name, 0)) is not int
                or not 0 <= candidate.get(name, 0) <= _MAX_EDIT_REVISION
                for name in ("edit_revision", "revision", "audit_generation")
            ) or not _valid(candidate, dashboard):
                raise ManualEditError("result_limit")
            if count and dashboard not in self._indexed:
                try:
                    await self._save_index()
                except OSError as err:
                    raise ManualEditError("storage_error") from err
                if dashboard not in self._indexed:
                    raise ManualEditError("storage_error")
            if await authorize() is not True:
                raise ManualEditError("unauthorized")
            if self._stopped or _DATA_UNCONFIRMED_WRITE in self.hass.data.get(
                DOMAIN, {}
            ):
                raise ManualEditError("storage_error")
            try:
                latest = dashboard_registry(self.hass).get(dashboard)
            except AnalysisUnavailable as err:
                raise ManualEditError("analysis_unavailable") from err
            if (
                latest is None
                or latest["identity"] != current["identity"]
                or dashboard in self._retired_contexts
            ):
                raise ManualEditError("stale_incarnation")
            if (
                self.documents.get(dashboard) is not current
                or observed_snapshot
                != self.clear_observed_confirmation(current)["snapshot"]
            ):
                raise ManualEditError("snapshot_changed")
            if count:
                store = _ManualStore(
                    self.hass, 1, storage_key(dashboard), atomic_writes=True
                )
                try:
                    try:
                        await store.async_save(candidate)
                    finally:
                        if store.confirmed is candidate:
                            self.documents[dashboard] = candidate
                            self._notify_documents()
                except OSError as err:
                    raise ManualEditError("storage_error") from err
            return {
                "dashboard": dashboard,
                "incarnation": incarnation,
                "edit_revision": candidate.get("edit_revision", 0),
                "revision": candidate["revision"],
                "audit_generation": candidate["audit_generation"],
                "changed": bool(count),
                "cleared_observed": count,
            }

    async def async_set_finding_action(
        self,
        dashboard: str,
        finding_id: str,
        action: str,
        *,
        incarnation: str,
        edit_revision: int,
        actor_id: str,
        acceptance_confirmation: str | None = None,
        authorize: Callable[[], Awaitable[bool]],
    ) -> dict[str, Any]:
        """Persist one finding decision; accepting static data never serves a panel."""
        if (
            not _dashboard_key(dashboard)
            or not isinstance(finding_id, str)
            or re.fullmatch(r"[a-f0-9]{64}", finding_id) is None
            or action not in ("acknowledge", "accept", "restore")
            or type(edit_revision) is not int
            or not 0 <= edit_revision <= _MAX_EDIT_REVISION
            or not isinstance(actor_id, str)
            or not 1 <= len(actor_id) <= 128
        ):
            raise ManualEditError("invalid_edit")
        async with self.lock:
            if self._stopped or _DATA_UNCONFIRMED_WRITE in self.hass.data.get(
                DOMAIN, {}
            ):
                raise ManualEditError("storage_error")
            try:
                registry = dashboard_registry(self.hass)
            except AnalysisUnavailable as err:
                raise ManualEditError("analysis_unavailable") from err
            current = self.documents.get(dashboard)
            if current is None or dashboard not in registry:
                raise ManualEditError("not_found")
            if (
                incarnation != current["incarnation"]
                or current["identity"] != registry[dashboard]["identity"]
                or dashboard in self._retired_contexts
            ):
                raise ManualEditError("stale_incarnation")
            if not _valid(current, dashboard):
                raise ManualEditError("invalid_edit")
            if edit_revision != current.get("edit_revision", 0):
                raise ManualEditError("conflict")
            rows = {row["id"]: row for row in self.finding_rows(current)}
            finding = rows.get(finding_id)
            if finding is None:
                raise ManualEditError("finding_not_found")
            fence = self._manual_fence(dashboard)
            if action == "accept":
                if finding["type"] != "broad_selector" or not finding["present"]:
                    raise ManualEditError("finding_not_acceptable")
                token = self._finding_confirmation(current, finding_id)
                if token is None:
                    raise ManualEditError("analysis_unavailable")
                if acceptance_confirmation != token:
                    raise ManualEditError("acceptance_confirmation_required")
                try:
                    loaded = (
                        LoadedDashboard(dashboard, None)
                        if registry[dashboard]["mode"] == "builtin"
                        else await async_load_dashboard(
                            self.hass,
                            dashboard,
                            force=registry[dashboard]["mode"] == "yaml",
                        )
                    )
                    source_hash, _, _, _ = await self.hass.async_add_executor_job(
                        _source, loaded
                    )
                except Exception as err:
                    raise ManualEditError("analysis_unavailable") from err
                if source_hash != current["source_hash"]:
                    raise ManualEditError("analysis_unavailable")
            candidate = copy.deepcopy(current)
            candidate.setdefault("static_base", list(current["static"]))
            acknowledgements = candidate.setdefault("finding_acknowledgements", {})
            acceptances = candidate.setdefault("finding_acceptances", {})
            group = _finding_group(finding)
            changed = False
            now = dt_util.utcnow().isoformat()
            if action == "acknowledge" and group not in acknowledgements:
                acknowledgements[group] = {
                    "type": finding["type"],
                    "view": finding["view"],
                    "actor": actor_id,
                    "at": now,
                    "finding": _finding_descriptor(finding),
                }
                changed = True
            elif action == "restore":
                imported = candidate.get("imported_finding_acknowledgements", {})
                imported_before = group in imported or any(
                    isinstance(seed, dict)
                    and any(
                        _finding_group(g) == group for g in seed["acknowledgements"]
                    )
                    for seed in candidate["seeded"]
                )
                changed = (
                    group in acknowledgements
                    or finding_id in acceptances
                    or group in imported
                )
                acknowledgements.pop(group, None)
                acceptances.pop(finding_id, None)
                imported.pop(group, None)
                if changed or imported_before:
                    restores = set(candidate.get("imported_finding_restores", []))
                    changed |= group not in restores
                    candidate["imported_finding_restores"] = sorted(restores | {group})
            elif action == "accept":
                previous = acceptances.get(finding_id)
                if previous is None or not _active_acceptance(current, previous):
                    acceptances[finding_id] = {
                        "source_hash": current["source_hash"],
                        "source_revision": current["source_revision"],
                        "finding": _finding_descriptor(finding),
                        "entities": list(
                            self._manual_static_fences[dashboard]["broad_expansions"][
                                finding_id
                            ]
                        ),
                        "actor": actor_id,
                        "at": now,
                    }
                    changed = True
            if changed:
                candidate["static"] = _finding_static(candidate)
                candidate["edit_revision"] = edit_revision + 1
                before, after = _effective(current), _effective(candidate)
                candidate["effective"] = after
                if before != after:
                    candidate["revision"] += 1
                    candidate["last_change"] = {
                        "reasons": ["finding_edit"],
                        "added": sorted(set(after) - set(before)),
                        "removed": sorted(set(before) - set(after)),
                        "at": now,
                    }
                if not _valid(candidate, dashboard):
                    raise ManualEditError("result_limit")
            if dashboard not in self._indexed:
                try:
                    await self._save_index()
                except OSError as err:
                    raise ManualEditError("storage_error") from err
                if dashboard not in self._indexed:
                    raise ManualEditError("storage_error")
            if await authorize() is not True:
                raise ManualEditError("unauthorized")
            if self._stopped:
                raise ManualEditError("storage_error")
            try:
                latest = dashboard_registry(self.hass).get(dashboard)
            except AnalysisUnavailable as err:
                raise ManualEditError("analysis_unavailable") from err
            if (
                latest is None
                or latest["identity"] != current["identity"]
                or dashboard in self._retired_contexts
            ):
                raise ManualEditError("stale_incarnation")
            if action == "accept" and fence != self._manual_fence(dashboard):
                raise ManualEditError("analysis_unavailable")
            if changed:
                store = _ManualStore(
                    self.hass, 1, storage_key(dashboard), atomic_writes=True
                )
                try:
                    try:
                        await store.async_save(candidate)
                    finally:
                        if store.confirmed is candidate:
                            self.documents[dashboard] = candidate
                            record = self._manual_static_fences.get(dashboard)
                            if record is not None and record[
                                "fence"
                            ] == self._manual_fence(dashboard):
                                record["static"] = list(candidate["static"])
                                record["ids"] = frozenset(candidate["static"])
                                record["basis"] = _manual_basis(
                                    candidate, record["fence"]
                                )
                            self._notify_documents()
                except OSError as err:
                    raise ManualEditError("storage_error") from err
            return {
                "dashboard": dashboard,
                "incarnation": incarnation,
                "edit_revision": candidate.get("edit_revision", 0),
                "revision": candidate["revision"],
                "finding_id": finding_id,
                "action": action,
                "changed": changed,
            }

    async def async_set_manual_mode(
        self,
        dashboard: str,
        entity_id: str,
        mode: str,
        *,
        incarnation: str,
        edit_revision: int,
        actor_id: str,
        exclusion_confirmation: str | None = None,
        inactive_snapshot: str | None = None,
        authorize: Callable[[], Awaitable[bool]],
    ) -> dict[str, Any]:
        """Persist one manual intent; acceptance never applies anything to a panel."""
        if (
            not isinstance(entity_id, str)
            or not is_entity_id(entity_id)
            or (
                inactive_snapshot is not None
                and (
                    mode != "excluded"
                    or not isinstance(inactive_snapshot, str)
                    or re.fullmatch(r"[a-f0-9]{64}", inactive_snapshot) is None
                )
            )
        ):
            raise ManualEditError("invalid_edit")
        result = await self._async_set_manual_modes(
            dashboard,
            [entity_id],
            mode,
            incarnation=incarnation,
            edit_revision=edit_revision,
            actor_id=actor_id,
            exclusion_confirmations=(
                {}
                if exclusion_confirmation is None
                else {entity_id: exclusion_confirmation}
            ),
            inactive_snapshots=(
                {} if inactive_snapshot is None else {entity_id: inactive_snapshot}
            ),
            authorize=authorize,
        )
        return {
            "dashboard": result["dashboard"],
            "incarnation": result["incarnation"],
            "edit_revision": result["edit_revision"],
            "revision": result["revision"],
            "entity_id": entity_id,
            "mode": mode,
            "changed": result["changed"] == 1,
        }

    async def async_set_manual_modes(
        self,
        dashboard: str,
        entity_ids: list[str],
        mode: str,
        *,
        incarnation: str,
        edit_revision: int,
        actor_id: str,
        exclusion_confirmations: dict[str, str] | None = None,
        authorize: Callable[[], Awaitable[bool]],
    ) -> dict[str, Any]:
        """Persist many manual intents as one edit; never activates dormant intent."""
        confirmations = (
            {} if exclusion_confirmations is None else exclusion_confirmations
        )
        if (
            not isinstance(entity_ids, list)
            or not 1 <= len(entity_ids) <= MAX_ENTITY_IDS
            or any(not isinstance(i, str) or not is_entity_id(i) for i in entity_ids)
            or len(set(entity_ids)) != len(entity_ids)
            or not isinstance(confirmations, dict)
            or len(confirmations) > MAX_ENTITY_IDS
            or any(
                not isinstance(i, str)
                or not is_entity_id(i)
                or not isinstance(token, str)
                or re.fullmatch(r"[a-f0-9]{64}", token) is None
                for i, token in confirmations.items()
            )
        ):
            raise ManualEditError("invalid_edit")
        return await self._async_set_manual_modes(
            dashboard,
            list(entity_ids),
            mode,
            incarnation=incarnation,
            edit_revision=edit_revision,
            actor_id=actor_id,
            exclusion_confirmations=dict(confirmations),
            inactive_snapshots={},
            authorize=authorize,
            skip_unknown=True,
        )

    async def _async_set_manual_modes(
        self,
        dashboard: str,
        ids: list[str],
        mode: str,
        *,
        incarnation: str,
        edit_revision: int,
        actor_id: str,
        exclusion_confirmations: dict[str, str],
        inactive_snapshots: dict[str, str],
        authorize: Callable[[], Awaitable[bool]],
        skip_unknown: bool = False,
    ) -> dict[str, Any]:
        """Apply every manual-mode rule to every requested ID in one stored edit.

        A one-ID edit refuses an ID that is not an entity; a selection leaves
        such IDs as they are and counts them.

        Each check runs over all IDs before the next one, so a one-ID edit keeps
        the single writer's order.
        """
        if (
            not _dashboard_key(dashboard)
            or not isinstance(mode, str)
            or mode not in {"automatic", "pinned", "excluded"}
            or type(edit_revision) is not int
            or not 0 <= edit_revision <= _MAX_EDIT_REVISION
            or not isinstance(actor_id, str)
            or not 1 <= len(actor_id) <= 128
            or not set(inactive_snapshots) <= set(ids)
        ):
            raise ManualEditError("invalid_edit")

        def unknown(entity_id: str) -> bool:
            return (
                self.hass.states.get(entity_id) is None
                and entity_id not in er.async_get(self.hass).entities
            )

        async with self.lock:
            if self._stopped or _DATA_UNCONFIRMED_WRITE in self.hass.data.get(
                DOMAIN, {}
            ):
                raise ManualEditError("storage_error")
            try:
                registry = dashboard_registry(self.hass)
            except AnalysisUnavailable as err:
                raise ManualEditError("analysis_unavailable") from err
            current = self.documents.get(dashboard)
            if current is None or dashboard not in registry:
                raise ManualEditError("not_found")
            if (
                incarnation != current["incarnation"]
                or current["identity"] != registry[dashboard]["identity"]
                or dashboard in self._retired_contexts
            ):
                raise ManualEditError("stale_incarnation")
            if not _valid(current, dashboard):
                raise ManualEditError("invalid_edit")
            if edit_revision != current.get("edit_revision", 0):
                raise ManualEditError("conflict")
            inactive = current.get("inactive_exclusions", {})
            if any(i not in inactive for i in inactive_snapshots):
                raise ManualEditError("inactive_exclusion_not_found")
            if mode == "excluded" and any(
                i in inactive
                and inactive_snapshots.get(i) != inactive_exclusion_snapshot(current, i)
                for i in ids
            ):
                raise ManualEditError("inactive_confirmation_required")
            pins, exclusions = set(current["pins"]), set(current["exclusions"])
            changed_ids = [
                i
                for i in ids
                if mode
                != (
                    "excluded"
                    if i in exclusions
                    else "pinned"
                    if i in pins
                    else "automatic"
                )
            ]
            # A dashboard can list a name that is not an entity; only an entity
            # can be pinned or excluded.
            not_entities = (
                []
                if mode == "automatic"
                else [
                    i for i in changed_ids if i not in inactive_snapshots and unknown(i)
                ]
            )
            if not_entities and not skip_unknown:
                raise ManualEditError("unknown_entity")
            left_out = set(not_entities)
            changed_ids = [i for i in changed_ids if i not in left_out]
            fence = self._manual_fence(dashboard)
            if mode == "excluded":
                record = self._manual_static_fences.get(dashboard)
                if (
                    record is None
                    or record["fence"] != fence
                    or not current["analysis_available"]
                    or any(
                        k in self.unavailable for k in (dashboard, "adapter", "index")
                    )
                    or record["source_hash"] != current["source_hash"]
                    or record["incarnation"] != current["incarnation"]
                    or record["static"] != current["static"]
                ):
                    raise ManualEditError("analysis_unavailable")
                try:
                    loaded = (
                        LoadedDashboard(dashboard, None)
                        if registry[dashboard]["mode"] == "builtin"
                        else await async_load_dashboard(
                            self.hass,
                            dashboard,
                            force=registry[dashboard]["mode"] == "yaml",
                        )
                    )
                    source_hash, _, _, _ = await self.hass.async_add_executor_job(
                        _source, loaded
                    )
                except Exception as err:
                    raise ManualEditError("analysis_unavailable") from err
                if source_hash != current["source_hash"]:
                    raise ManualEditError("analysis_unavailable")
                static = set(current["static"])
                needed = [i for i in ids if i in static]
                tokens = self.manual_exclusion_confirmations(current, needed)
                if any(exclusion_confirmations.get(i) != tokens.get(i) for i in needed):
                    raise ManualEditError("exclusion_confirmation_required")
            candidate = copy.deepcopy(current)
            if changed_ids:
                now = dt_util.utcnow().isoformat()
                moved = set(changed_ids)
                candidate.setdefault("manual_entries", {})
                for entity_id in inactive_snapshots:
                    candidate["inactive_exclusions"].pop(entity_id)
                for field in ("pins", "exclusions"):
                    candidate[field] = [i for i in candidate[field] if i not in moved]
                if mode != "automatic":
                    candidate["pins" if mode == "pinned" else "exclusions"].extend(
                        changed_ids
                    )
                    candidate["pins"] = sorted(candidate["pins"])
                    candidate["exclusions"] = sorted(candidate["exclusions"])
                for entity_id in changed_ids:
                    candidate["manual_entries"][entity_id] = {
                        "mode": mode,
                        "actor": actor_id,
                        "at": now,
                    }
                candidate["edit_revision"] = edit_revision + 1
                before, after = _effective(current), _effective(candidate)
                candidate["effective"] = after
                if before != after:
                    candidate["revision"] += 1
                    candidate["last_change"] = {
                        "reasons": ["manual_edit"],
                        "added": sorted(set(after) - set(before)),
                        "removed": sorted(set(before) - set(after)),
                        "at": now,
                    }
                if not _valid(candidate, dashboard):
                    raise ManualEditError("result_limit")
            if dashboard not in self._indexed:
                try:
                    await self._save_index()
                except OSError as err:
                    raise ManualEditError("storage_error") from err
                if dashboard not in self._indexed:
                    raise ManualEditError("storage_error")
            if await authorize() is not True:
                raise ManualEditError("unauthorized")
            if self._stopped:
                raise ManualEditError("storage_error")
            try:
                latest = dashboard_registry(self.hass).get(dashboard)
            except AnalysisUnavailable as err:
                raise ManualEditError("analysis_unavailable") from err
            if (
                latest is None
                or latest["identity"] != current["identity"]
                or dashboard in self._retired_contexts
            ):
                raise ManualEditError("stale_incarnation")
            if mode != "automatic" and any(
                i not in inactive_snapshots and unknown(i) for i in changed_ids
            ):
                raise ManualEditError("unknown_entity")
            if mode == "excluded" and fence != self._manual_fence(dashboard):
                raise ManualEditError("analysis_unavailable")
            if changed_ids:
                store = _ManualStore(
                    self.hass, 1, storage_key(dashboard), atomic_writes=True
                )
                try:
                    try:
                        await store.async_save(candidate)
                    finally:
                        if store.confirmed is candidate:
                            self.documents[dashboard] = candidate
                            self._notify_documents()
                except OSError as err:
                    raise ManualEditError("storage_error") from err
            return {
                "dashboard": dashboard,
                "incarnation": incarnation,
                "edit_revision": candidate.get("edit_revision", 0),
                "revision": candidate["revision"],
                "mode": mode,
                "requested": len(ids),
                "changed": len(changed_ids),
                "skipped": len(not_entities),
            }

    def diagnostics(self) -> dict[str, Any]:
        """Expose scope, unavailable documents and retained retired incarnations."""
        return copy.deepcopy(
            {
                "scopes": self.scopes,
                "retired": self.retired,
                "unavailable": self.unavailable,
                "documents": {
                    key: {
                        field: copy.deepcopy(doc.get(field))
                        for field in (
                            "revision",
                            "source_revision",
                            "audit_generation",
                            "analysis_available",
                            "last_change",
                        )
                    }
                    for key, doc in self.documents.items()
                },
                "observation_drops": self.observation_drops,
                "raw_observations": {
                    key: {
                        "ids": len(doc["raw_observations"]["ids"]),
                        "bytes": doc["raw_observations"]["bytes"],
                        "dropped": dict(doc["raw_observations"]["dropped"]),
                    }
                    for key, doc in self.documents.items()
                    if "raw_observations" in doc
                },
                "serving": False,
            }
        )

    @callback
    def schedule(self, reason: str = "change") -> None:
        """Coalesce a burst without analyzing in a dispatcher callback."""
        if self._stopped:
            return
        if reason in _MANUAL_REFRESH_REASONS:
            for key, document in self.documents.items():
                relevant = (
                    (
                        document["structural"]
                        and reason not in {"lovelace_updated", "resources"}
                    )
                    or bool(
                        self._candidate_changes.intersection(
                            set(document["candidates"]) | set(document["static"])
                        )
                    )
                    or bool(
                        self._candidate_changes.intersection(
                            document.get("renames", {})
                        )
                    )
                )
                if reason == "state_selector":
                    relevant = bool(document.get("state_selectors"))
                relevant |= bool(self._renames.get((key, document["incarnation"])))
                if relevant:
                    if reason not in {
                        "lovelace_updated",
                        "resources",
                        "state_changed",
                        "state_selector",
                    }:
                        self._fence_context(key)
                    self._manual_mutation_epochs[key] = (
                        self._manual_mutation_epochs.get(key, 0) + 1
                    )
        if reason == "resources":
            self._fence_context()
        self._reasons.add(reason)
        if self._timer is not None:
            self._timer.cancel()
        self._timer = self.hass.loop.call_later(DEBOUNCE_SECONDS, self._start)

    @callback
    def _start(self) -> None:
        self._timer = None
        task = self.hass.async_create_task(self.async_refresh())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def async_set_panel_scope(
        self, panel_id: str, home_dashboard: str, user_id: str | None = None
    ) -> None:
        self.panels[panel_id] = {
            "home": home_dashboard,
            "user_id": user_id,
            "reported": self.panels.get(panel_id, {}).get("reported", {}),
            "running_seconds": self.panels.get(panel_id, {}).get(
                "running_seconds", 0.0
            ),
        }
        await self._subscribe_user(user_id)
        self.schedule("scope")

    async def async_remove_panel(self, panel_id: str) -> None:
        """Release scope only on entry deletion, never on a transient disconnect."""
        self.panels.pop(panel_id, None)
        self.scopes.pop(panel_id, None)
        self._running_ticks.pop(panel_id, None)
        self.schedule("panel_removed")

    def _update_running(self) -> None:
        # Age navigated scope only while an authenticated panel session is
        # connected. Offline gaps and integration restarts never age it.
        from .transport_sessions import async_get_sessions

        sessions = async_get_sessions(self.hass)
        now = self.hass.loop.time()
        for panel_id, panel in self.panels.items():
            session = sessions.get(panel_id)
            previous = self._running_ticks.pop(panel_id, None)
            if session is None:
                continue
            if previous is not None and previous[0] == session.token:
                panel["running_seconds"] = panel.get("running_seconds", 0.0) + max(
                    0.0, now - previous[1]
                )
            self._running_ticks[panel_id] = (session.token, now)

    async def async_report_dashboard(self, panel_id: str, dashboard: str) -> None:
        registry = dashboard_registry(self.hass)
        if dashboard not in registry or panel_id not in self.panels:
            return
        self._update_running()
        self.panels[panel_id]["reported"][dashboard] = self.panels[panel_id][
            "running_seconds"
        ]
        # Re-reporting an already covered storage dashboard changes accounting,
        # not its source or scope. YAML reports still force the actual reread.
        accounting_only = (
            dashboard in self.scopes.get(panel_id, ())
            and registry[dashboard]["mode"] != "yaml"
            and not any(
                key in self.scopes.get(entry_id, ())
                and panel.get("running_seconds", 0.0) - date >= 30 * 86400
                for entry_id, panel in self.panels.items()
                for key, date in panel.get("reported", {}).items()
            )
        )
        self.schedule(
            "reported_accounting" if accounting_only else "reported_dashboard"
        )

    async def async_report_browser(self, dashboard: str) -> None:
        """Reserve a browser-only document without static analysis."""
        if dashboard not in dashboard_registry(self.hass):
            return
        self.browsers[dashboard] = dt_util.utcnow().isoformat()
        self.schedule("browser")

    async def _subscribe_user(self, user_id: str | None) -> None:
        if not user_id or user_id in self._users:
            return
        from homeassistant.components.frontend import storage

        user = await storage.async_user_store(self.hass, user_id)
        self._users[user_id] = user
        self._unsub.append(
            user.async_subscribe("core", lambda: self.schedule("default_dashboard"))
        )

    async def _home(self, panel: dict[str, Any]) -> str:
        from homeassistant.components.frontend import storage

        home = panel["home"].strip("/")
        if not home:
            await self._subscribe_user(panel.get("user_id"))
            user = self._users.get(panel.get("user_id") or "")
            home = (
                (user.data.get("core") or {}).get("default_panel") if user else None
            ) or ""
            if not home:
                system = await storage.async_system_store(self.hass)
                home = (system.data.get("core") or {}).get(
                    "default_panel"
                ) or "lovelace"
        return str(home).strip("/").split("/")[0]

    async def async_reread_yaml(self, _now: Any = None) -> None:
        """Re-read YAML on the same seam used by the hourly timer and reports."""
        await self.async_refresh(reason="yaml_reread")

    async def async_refresh(self, *, reason: str | None = None) -> None:
        """Refresh scopes and documents from immutable Core source snapshots."""

        async def refresh() -> None:
            try:
                await self._async_refresh(reason=reason)
            except BaseException as err:
                # A failed attempt cannot resurrect old read tokens on retry.
                self._fence_context()
                self._published_analyses.clear()
                # Shutdown refuses new writes; manual edits still report that refusal.
                if not (
                    isinstance(err, OSError)
                    and self.hass.state in {CoreState.stopping, CoreState.final_write}
                ):
                    raise

        task = self.hass.async_create_task(
            refresh(),
            f"{DOMAIN} filter document refresh",
            eager_start=False,
        )
        cancellation = None
        while not task.done():
            try:
                # Cancellation of this wait never cancels the owned transaction.
                await asyncio.wait((task,))
            except asyncio.CancelledError as err:
                cancellation = err
        task.result()
        if cancellation is not None:
            raise cancellation

    def _consume_renames(self, scope: tuple[str, str], captured: list[_Rename]) -> None:
        consumed = {id(item) for item in captured}
        remaining = [
            item for item in self._renames.get(scope, ()) if id(item) not in consumed
        ]
        if remaining:
            self._renames[scope] = remaining
        else:
            self._renames.pop(scope, None)

    def _refresh_panel_inputs(self) -> dict[str, tuple[Any, ...]]:
        """Scope inputs, excluding receipt times and cumulative traffic noise."""
        return {
            panel_id: (
                panel["home"],
                panel.get("user_id"),
                tuple(
                    sorted(
                        key
                        for key, date in panel.get("reported", {}).items()
                        if panel.get("running_seconds", 0.0) - date < 30 * 86400
                    )
                ),
            )
            for panel_id, panel in self.panels.items()
        }

    async def _async_refresh(self, *, reason: str | None = None) -> None:
        # This serializer belongs to the owned task that async_refresh joins
        # despite caller cancellation, including its confirmed-write commit.
        async with self._refresh_lock:
            await self._async_refresh_serialized(reason=reason)

    async def _async_refresh_serialized(self, *, reason: str | None = None) -> None:
        async with self.lock:
            if self._stopped:
                return
            if _DATA_UNCONFIRMED_WRITE in self.hass.data.get(DOMAIN, {}):
                raise OSError("Filter document storage requires a validated reload")
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            reasons = sorted(self._reasons | ({reason} if reason else set())) or [
                "refresh"
            ]
            self._reasons.clear()
            if reasons == ["reported_accounting"]:
                await self._save_index()
                return
            previous_analyses, self._published_analyses = self._published_analyses, {}
            self._pending_analyses.clear()
            try:
                registry = dashboard_registry(self.hass)
            except AnalysisUnavailable:
                self._fence_context()
                self.unavailable["adapter"] = "analysis_unavailable"
                return
            self.unavailable.pop("adapter", None)
            if "index" in self.unavailable:
                self._fence_context()
                return
            renames = {scope: list(items) for scope, items in self._renames.items()}
            candidate_changes, self._candidate_changes = self._candidate_changes, set()
            audit_invalidated, self._audit_invalidated = self._audit_invalidated, False
            revived_aliases, self._revived_aliases = self._revived_aliases, set()
            registered_ids = set(er.async_get(self.hass).entities)
            now = dt_util.utcnow()
            await evidence.async_expire_evidence(self, now)
            # Retire before creating a replacement, including identical config
            # with a new Core storage-dashboard id.
            for key, doc in list(self.documents.items()):
                metadata = registry.get(key)
                if (
                    metadata is None
                    or metadata["identity"] != doc["identity"]
                    or key in self._retired_contexts
                ):
                    await self._retire_document(key, doc, now)
            for scope in tuple(self._renames):
                if self.documents.get(scope[0], {}).get("incarnation") != scope[1]:
                    self._renames.pop(scope)
            self._update_running()
            panels = copy.deepcopy(self.panels)
            panel_inputs = self._refresh_panel_inputs()
            browser_inputs = dict(self.browsers)
            owner = self.hass.data.get(DOMAIN, {}).get(DATA_DOCUMENTS)
            owner_epoch = self._context_epoch

        loaded: dict[str, LoadedDashboard] = {}
        details: dict[str, tuple[str, bool, set[str], bool]] = {}
        state_sources: dict[str, bool] = {}
        manual_captures: dict[str, tuple[str, int, int]] = {}
        source_fences: dict[str, tuple[Any, ...]] = {}
        edit_captures: dict[str, tuple[Any, ...]] = {}
        analysis_documents: dict[str, dict[str, Any]] = {}
        manual_static_fences: dict[str, Any] = {}
        failed: set[str] = set()
        results: dict[str, AnalysisResult | None] = {}

        async def load(key: str) -> bool:
            if key in loaded:
                return True
            if key in failed:
                return False
            async with self.lock:
                # Register first-publication and newly discovered navigation
                # keys before any source/registry-dependent await.
                self._pending_analyses.add(key)
                manual_captures[key] = self._manual_fence(key)
                source_fences[key] = self.context_fence(key)
                current = self.documents.get(key, {})
                edit_captures[key] = (
                    current.get("incarnation"),
                    current.get("edit_revision", 0),
                )
                analysis_documents[key] = copy.deepcopy(
                    {k: v for k, v in current.items() if k != "raw_observations"}
                )
                manual_static_fences[key] = self._manual_static_fences.get(key, {}).get(
                    "fence"
                )
            try:
                source = (
                    LoadedDashboard(key, None)
                    if registry[key]["mode"] == "builtin"
                    else await async_load_dashboard(
                        self.hass,
                        key,
                        force=registry[key]["mode"] == "yaml"
                        and any(
                            r in reasons for r in ("yaml_reread", "reported_dashboard")
                        ),
                    )
                )
                detail = await self.hass.async_add_executor_job(_source, source)
                state_sources[key] = detail[3]
            except Exception:
                failed.add(key)
                return False
            loaded[key], details[key] = source, detail
            return True

        scopes = {}
        for panel_id, panel in panels.items():
            queue = [await self._home(panel)] + [
                key
                for key, date in panel.get("reported", {}).items()
                if panel.get("running_seconds", 0.0) - date < 30 * 86400
            ]
            found: list[str] = []
            while queue and len(found) < SCOPE_LIMIT:
                key = queue.pop(0)
                if key in found or key not in registry:
                    continue
                found.append(key)
                if await load(key):
                    queue.extend(sorted(details[key][2] - set(found)))
            scopes[panel_id] = found
        wanted = (
            set().union(*(set(scope) for scope in scopes.values())) if scopes else set()
        )
        for key in sorted(wanted & loaded.keys()):
            doc = analysis_documents[key]
            should_analyze = (
                not doc
                or key not in previous_analyses
                or not doc["analysis_available"]
                or details[key][0] != doc["source_hash"]
                or bool(
                    set(doc.get("renames", {})) & (registered_ids | revived_aliases)
                )
                or bool(renames.get((key, doc["incarnation"])))
                or bool(set(doc.get("candidates", ())) & candidate_changes)
                or (
                    doc.get("structural")
                    and (
                        "state_structure" in reasons
                        or any("registry" in r for r in reasons)
                    )
                )
                or ("state_selector" in reasons and state_sources.get(key, False))
                or "resources" in reasons
                or (
                    registry[key]["mode"] == "yaml"
                    and any(r in reasons for r in ("yaml_reread", "reported_dashboard"))
                )
                or "refresh" in reasons
                or manual_static_fences[key] != manual_captures[key]
            )
            if should_analyze:
                try:
                    results[key] = await async_analyze_dashboard(
                        self.hass, key, loaded=loaded[key]
                    )
                except Exception:
                    results[key] = None

        async with self.lock:
            state = self.hass.data.get(DOMAIN, {})
            if self._stopped or state.get(DATA_DOCUMENTS) is not owner:
                self._pending_analyses.difference_update(source_fences)
                return
            if _DATA_UNCONFIRMED_WRITE in state:
                raise OSError("Filter document storage requires a validated reload")
            try:
                current_registry = dashboard_registry(self.hass)
            except AnalysisUnavailable:
                # An observed metadata outage must permanently stale old read
                # tokens, even when the next retry obtains identical inputs.
                self._fence_context()
                current_registry = None
            diagnostic_keys: set[str] | None = None
            if (
                self._context_epoch != owner_epoch
                or current_registry != registry
                or registered_ids != set(er.async_get(self.hass).entities)
                or self._refresh_panel_inputs() != panel_inputs
                or self.browsers != browser_inputs
                or "default_dashboard" in self._reasons
                or "index" in self.unavailable
                or any(
                    self.context_fence(key) != captured
                    or self._manual_fence(key) != manual_captures[key]
                    or (
                        self.documents.get(key, {}).get("incarnation"),
                        self.documents.get(key, {}).get("edit_revision", 0),
                    )
                    != edit_captures[key]
                    for key, captured in source_fences.items()
                )
            ):
                # Preserve existing first-load/YAML diagnostic visibility, but
                # never associate these results with a fresh publication token.
                # A forced Core YAML load emits its own lovelace_updated event;
                # replaying that force on every stale retry would never settle.
                diagnostic_keys = {
                    key
                    for key in loaded
                    if current_registry is not None
                    and self._context_epoch == owner_epoch
                    and self._refresh_panel_inputs() == panel_inputs
                    and self.browsers == browser_inputs
                    and "default_dashboard" not in self._reasons
                    and "index" not in self.unavailable
                    and current_registry.get(key, {}).get("identity")
                    == registry[key]["identity"]
                    and current_registry.get(key, {}).get("mode")
                    == registry[key]["mode"]
                    and self._manual_mutation_epochs.get(key, 0)
                    == manual_captures[key][2]
                    and self.context_fence(key)[2:] == source_fences[key][2:]
                    and (
                        self.documents.get(key, {}).get("incarnation"),
                        self.documents.get(key, {}).get("edit_revision", 0),
                    )
                    == edit_captures[key]
                    and (
                        not analysis_documents[key]
                        or (
                            registry[key]["mode"] == "yaml"
                            and any(
                                r in reasons
                                for r in ("yaml_reread", "reported_dashboard")
                            )
                        )
                    )
                }
                self._reasons.update(
                    set(reasons) - {"yaml_reread", "reported_dashboard"}
                    if diagnostic_keys
                    else reasons
                )
                self._candidate_changes.update(candidate_changes)
                self._revived_aliases.update(revived_aliases)
                self._audit_invalidated |= audit_invalidated
                self.schedule("refresh")
                if not diagnostic_keys:
                    self._pending_analyses.difference_update(source_fences)
                    return
            publications: dict[str, tuple[Any, ...]] = {}
            for key in failed:
                self._fence_context(key)
                self.unavailable[key] = "analysis_unavailable"
            if diagnostic_keys is None:
                self.scopes = scopes
            for key, date in (
                list(self.browsers.items()) if diagnostic_keys is None else ()
            ):
                if (
                    key not in registry
                    or (now - cast(Any, dt_util.parse_datetime(date))).days >= 30
                ):
                    del self.browsers[key]
                    if (
                        key not in wanted
                        and key in self.documents
                        and not _has_manual_intent(self.documents[key])
                    ):
                        current = self.documents[key]
                        activity = current.get("diagnostic_activity")
                        if activity is not None and (
                            now - cast(Any, dt_util.parse_datetime(activity))
                        ) < timedelta(days=evidence.RAW_RETENTION_DAYS):
                            replacement = _new(key, registry[key])
                            replacement["diagnostic_only"] = True
                            replacement["diagnostic_activity"] = activity
                            if "raw_observations" in current:
                                replacement["raw_observations"] = current[
                                    "raw_observations"
                                ]
                            self.documents[key] = replacement
                            self._raw_dirty.add(key)
                        else:
                            del self.documents[key]
                            await Store[dict[str, Any]](
                                self.hass, 1, storage_key(key)
                            ).async_remove()
            for key, current in (
                tuple(self.documents.items()) if diagnostic_keys is None else ()
            ):
                if (
                    key not in wanted
                    and key not in self.browsers
                    and current.get("diagnostic_only") is True
                    and not _has_manual_intent(current)
                    and "diagnostic_activity" not in current
                ):
                    self.documents.pop(key)
                    self._raw_dirty.discard(key)
                    await Store[dict[str, Any]](
                        self.hass, 1, storage_key(key)
                    ).async_remove()
            for key in sorted(
                wanted
                | self.browsers.keys()
                | {
                    key
                    for key, incarnation in renames
                    if self.documents.get(key, {}).get("incarnation") == incarnation
                }
            ):
                if key in self.invalid or (
                    diagnostic_keys is not None and key not in diagnostic_keys
                ):
                    continue
                current = self.documents.get(key) or _new(key, registry[key])
                rename_scope = (key, current["incarnation"])
                if "manual_conflict" in current:
                    # One sticky first-conflict record is not a replayable
                    # lineage. Neither analysis nor later edits resolve it.
                    self.unavailable[key] = "manual_conflict"
                    self._renames.pop(rename_scope, None)
                    continue
                captured_renames = renames.get(rename_scope, [])
                projection = {
                    "pins": current["pins"],
                    "exclusions": current["exclusions"],
                    "manual_entries": dict(current.get("manual_entries", {})),
                    "inactive_exclusions": dict(current.get("inactive_exclusions", {})),
                }
                transitions = []
                stale_renames = []
                for item in captured_renames:
                    if item.intent != _manual_intent(projection, item.old):
                        stale_renames.append(item)
                        continue
                    transitions.append((item.old, item.new))
                    if not _move_manual(projection, item.old, item.new):
                        break
                self._consume_renames(rename_scope, stale_renames)
                doc = copy.deepcopy(
                    {
                        field: value
                        for field, value in current.items()
                        if field != "raw_observations"
                    }
                )
                if "raw_observations" in current:
                    # Raw rows are replaced atomically and never changed by analysis.
                    doc["raw_observations"] = current["raw_observations"]
                if key in wanted or key in self.browsers:
                    doc.pop("diagnostic_only", None)
                doc.setdefault("static_base", list(doc["static"]))
                doc.setdefault("finding_acknowledgements", {})
                doc.setdefault("finding_acceptances", {})
                before = _effective(doc)
                analyzed_manual = None
                manual_before = (
                    list(doc["pins"]),
                    list(doc["exclusions"]),
                    copy.deepcopy(doc.get("manual_entries", {})),
                    copy.deepcopy(doc.get("inactive_exclusions", {})),
                )
                aliases = dict(doc.get("renames", {}))
                referenced = (
                    set(doc["static"])
                    | set(doc["candidates"])
                    | set(doc["pins"])
                    | set(doc["exclusions"])
                    | set(doc.get("inactive_exclusions", {}))
                    | _selected_seed_baselines(doc)
                    | set(doc["observed"])
                )
                for old, new in transitions:
                    if old in referenced or old in aliases.values():
                        aliases[old] = new
                        referenced.discard(old)
                        referenced.add(new)
                # Collapse a burst A -> B -> C to A -> C before considering
                # reuse of intermediate spellings. Bound traversal and drop
                # self/cyclic aliases rather than manufacture another id.
                for old in list(aliases):
                    target = aliases[old]
                    visited = {old}
                    while target in aliases and target not in visited:
                        visited.add(target)
                        target = aliases[target]
                    if target in visited:
                        aliases.pop(old, None)
                    else:
                        aliases[old] = target
                # The old spelling may later identify a different real entity.
                # Registry reuse is authoritative; state-only reuse requires a
                # new state after absence, not a lingering state from the rename.
                retained_aliases = dict(aliases)
                released_aliases = set(aliases) & (registered_ids | revived_aliases)
                live_aliases = set(aliases) - released_aliases
                # A central merge may clear the last imported pin. Capture its
                # legacy attribution before that evidence can disappear.
                legacy_pin_rows = {
                    row["entry_id"]: _legacy_pin_claims_consistent(
                        row, aliases, live_aliases=live_aliases
                    )
                    for row in doc["seeded"]
                    if isinstance(row, dict)
                    and "pin_ownership_version" not in row
                    and (
                        {
                            intent["entity_id"]
                            for intent in row["manual"]
                            if intent["pinned"]
                        }
                        | set(row["imported_pins"])
                    )
                    & aliases.keys()
                }
                # Freeze raw recovery across the whole copied rename burst;
                # finalization below still uses the captured legacy evidence.
                for row in doc["seeded"]:
                    if isinstance(row, dict) and row["entry_id"] in legacy_pin_rows:
                        row["pin_ownership_version"] = _PIN_OWNERSHIP_VERSION
                aliases = {
                    old: new
                    for old, new in aliases.items()
                    if old not in released_aliases
                }
                doc["renames"] = aliases
                analyzed = results.get(key)
                if analyzed is not None and analyzed.available:
                    selector_ids = analyzed.static
                    uses_selector = analyzed.state_selectors
                else:
                    selector_ids = frozenset(doc["static"])
                    uses_selector = bool(doc.get("state_selectors", False))
                selector_rename_pending = uses_selector and any(
                    old in selector_ids and self.hass.states.get(old) is not None
                    for old in aliases
                )
                # Registry rename precedes the entity platform's state move.
                # Current-state selector membership cannot be aliased to a
                # destination until the old live state has gone. Retain its
                # last-good static set while normal manual migration proceeds;
                # the unavailable analysis below withholds offer authority.
                manual_conflict = None
                for old, new in transitions:
                    conflict = {
                        "old": old,
                        "new": new,
                        "source": _conflict_intent(doc, old),
                        "destination": _conflict_intent(doc, new),
                    }
                    if not _move_manual(doc, old, new):
                        manual_conflict = conflict
                        break
                    for row in doc["seeded"]:
                        policy = (
                            row.get("add_policy") if isinstance(row, dict) else None
                        )
                        if policy is not None and old in policy["baseline"]:
                            policy["baseline"] = sorted(
                                (set(policy["baseline"]) - {old}) | {new}
                            )
                    for field in (
                        ("candidates",)
                        if selector_rename_pending
                        else ("static", "candidates", "static_base")
                    ):
                        doc[field] = sorted(
                            {
                                new if item == old else item
                                for item in doc.get(field, [])
                            }
                        )
                    if not selector_rename_pending:
                        for approval in doc["finding_acceptances"].values():
                            approval["entities"] = sorted(
                                {new if i == old else i for i in approval["entities"]}
                            )
                    if old in doc["observed"]:
                        doc["observed"][new] = doc["observed"].pop(old)
                if manual_conflict is None:
                    _finalize_renamed_pin_ownership(
                        doc, retained_aliases, legacy_pin_rows
                    )
                if manual_before != (
                    doc["pins"],
                    doc["exclusions"],
                    doc.get("manual_entries", {}),
                    doc.get("inactive_exclusions", {}),
                ):
                    doc["edit_revision"] = doc.get("edit_revision", 0) + 1
                if manual_conflict is not None:
                    self.unavailable[key] = "manual_conflict"
                    # Discard the entire projected transaction, including any
                    # successful prefix; retain both original attributions.
                    conflicted = dict(current, manual_conflict=manual_conflict)
                    if not _valid(conflicted, key):
                        self.unavailable[key] = "invalid_document"
                        continue
                    store = _ManualStore(
                        self.hass, 1, storage_key(key), atomic_writes=True
                    )
                    try:
                        await store.async_save(conflicted)
                    finally:
                        if store.confirmed is conflicted:
                            self.documents[key] = conflicted
                            self._renames.pop(rename_scope, None)
                    continue
                should_analyze = (
                    key not in self.documents
                    or key not in previous_analyses
                    or not doc["analysis_available"]
                    or (key in details and details[key][0] != doc["source_hash"])
                    or bool(released_aliases)
                    or bool(set(doc["candidates"]) & candidate_changes)
                    or (
                        doc["structural"]
                        and (
                            "state_structure" in reasons
                            or any("registry" in r for r in reasons)
                        )
                    )
                    or ("state_selector" in reasons and state_sources.get(key, False))
                    or "resources" in reasons
                    or (
                        registry[key]["mode"] == "yaml"
                        and any(
                            r in reasons for r in ("yaml_reread", "reported_dashboard")
                        )
                    )
                    or "refresh" in reasons
                    or self._manual_static_fences.get(key, {}).get("fence")
                    != self._manual_fence(key)
                )
                if selector_rename_pending:
                    self._fence_context(key)
                    doc["analysis_available"] = False
                    self.unavailable[key] = "analysis_unavailable"
                elif key in wanted and should_analyze and key in loaded:
                    result = results.get(key)
                    if result is not None and (
                        result.source != loaded[key].source
                        or result.streamline is not loaded[key].streamline
                    ):
                        result = None
                    if result is not None and result.available:
                        broad_ids = {
                            finding_id(asdict(f))
                            for f in result.findings
                            if f.type == "broad_selector"
                        }
                        active_ids = {
                            fid
                            for fid, approval in doc["finding_acceptances"].items()
                            if _active_acceptance(doc, approval)
                        }
                        if (
                            details[key][0] == doc["source_hash"]
                            and (broad_ids & active_ids)
                            - result.broad_expansions.keys()
                        ):
                            result = None
                    if result is not None and result.available:
                        source_hash, structural, _paths, _state_selector = details[key]
                        source_changed = source_hash != doc["source_hash"]
                        static, candidates = set(result.static), set(result.candidates)
                        for old, new in aliases.items():
                            if old in static or old in candidates:
                                static.discard(old)
                                candidates.discard(old)
                                static.add(new)
                        doc["renames"] = aliases
                        doc["source_revision"] += int(source_changed)
                        doc["source_hash_version"] = (
                            _SOURCE_HASH_VERSION
                            if loaded[key].streamline is not None
                            else _LEGACY_SOURCE_HASH_VERSION
                        )
                        binding_changed = False
                        identity = loaded[key].source
                        if identity is not None:
                            previous_binding = doc.get("source_binding", {})
                            binding_changed = (
                                previous_binding.get("hash") != identity.hash
                                or previous_binding.get("version") != identity.version
                            )
                            if binding_changed:
                                doc["source_binding"] = {
                                    "version": identity.version,
                                    "hash": identity.hash,
                                    "revision": previous_binding.get("revision", 0) + 1,
                                }
                        else:
                            # Internal analysis can succeed without a supported
                            # protocol identity; an older identity cannot name it.
                            binding_changed |= "source_binding" in doc
                            doc.pop("source_binding", None)
                        doc["audit_generation"] += int(
                            source_changed
                            or binding_changed
                            or audit_invalidated
                            or "resources" in reasons
                            or ("state_selector" in reasons and result.state_selectors)
                        )
                        doc["static_base"] = sorted(static)
                        broad_expansions = {
                            fid: sorted({aliases.get(i, i) for i in ids})
                            for fid, ids in result.broad_expansions.items()
                        }
                        for fid, approval in doc["finding_acceptances"].items():
                            if _active_acceptance(doc, approval):
                                approval["entities"] = broad_expansions.get(fid, [])
                        doc["static"] = _finding_static(doc)
                        doc.update(
                            static=doc["static"],
                            candidates=sorted(candidates),
                            findings=[asdict(f) for f in result.findings],
                            source_hash=source_hash,
                            structural=structural,
                            state_selectors=result.state_selectors,
                            analysis_available=True,
                            analyzed_at=now.isoformat(),
                        )
                        analyzed_manual = {
                            "fence": manual_captures[key],
                            "incarnation": doc["incarnation"],
                            "source_hash": doc["source_hash"],
                            "static": list(doc["static"]),
                            "ids": frozenset(doc["static"]),
                            "broad_expansions": broad_expansions,
                            "basis": await self.hass.async_add_executor_job(
                                _manual_basis, doc, manual_captures[key]
                            ),
                        }
                        self.unavailable.pop(key, None)
                    else:
                        self._fence_context(key)
                        doc["analysis_available"] = False
                        self.unavailable[key] = "analysis_unavailable"
                elif key in wanted and key not in loaded:
                    doc["analysis_available"] = False
                after = _effective(doc)
                if after != before:
                    doc["revision"] += 1
                    doc["last_change"] = {
                        "reasons": reasons,
                        "added": sorted(set(after) - set(before)),
                        "removed": sorted(set(before) - set(after)),
                        "at": now.isoformat(),
                    }
                doc["effective"] = after
                if not _valid(doc, key):
                    self._fence_context(key)
                    self.unavailable[key] = "invalid_document"
                    continue
                captured = source_fences.get(key)
                if (
                    diagnostic_keys is None
                    and captured is not None
                    and captured == self.context_fence(key)
                    and doc["analysis_available"]
                    and key not in self.unavailable
                    and "source_binding" in doc
                    and (
                        analyzed_manual is not None
                        or previous_analyses.get(key)
                        == self._published_basis(doc, captured)
                    )
                ):
                    # Candidate lineage may legitimately advance, but its event
                    # counter and owner epoch must still be the PRE-load ones.
                    published_context = (
                        *captured[:2],
                        doc["incarnation"],
                        doc["audit_generation"],
                        doc["source_binding"]["revision"],
                    )
                    publications[key] = self._published_basis(doc, published_context)
                if doc == self.documents.get(key) and key not in self._raw_dirty:
                    if analyzed_manual is not None:
                        self._manual_static_fences[key] = analyzed_manual
                    self._consume_renames(rename_scope, captured_renames)
                    continue
                await _ManualStore(
                    self.hass, 1, storage_key(key), atomic_writes=True
                ).async_save(doc)
                self.documents[key] = doc
                if analyzed_manual is not None:
                    self._manual_static_fences[key] = analyzed_manual
                self._raw_dirty.discard(key)
                self._consume_renames(rename_scope, captured_renames)
            for key in tuple(self._raw_dirty):
                if key in self.documents:
                    await _ManualStore(
                        self.hass, 1, storage_key(key), atomic_writes=True
                    ).async_save(self.documents[key])
                self._raw_dirty.discard(key)
            await self._save_index()
            try:
                published_registry = dashboard_registry(self.hass)
            except AnalysisUnavailable:
                self._fence_context()
                published_registry = {}
            for key, basis in publications.items():
                document = self.documents.get(key)
                if (
                    document is not None
                    and published_registry.get(key) == registry.get(key)
                    and published_registry.get(key, {}).get("identity")
                    == document["identity"]
                    and key in self._indexed
                    and key not in self._retired_contexts
                    and not self._stopped
                    and not any(
                        k in self.unavailable for k in (key, "adapter", "index")
                    )
                    and _DATA_UNCONFIRMED_WRITE not in self.hass.data.get(DOMAIN, {})
                    and basis
                    == self._published_basis(document, self.context_fence(key))
                ):
                    self._published_analyses[key] = basis
                    self._pending_analyses.discard(key)
                else:
                    self._fence_context(key)
            self._notify_documents()

    async def async_start(self) -> None:
        from homeassistant.components.frontend import storage
        from homeassistant.components.lovelace.const import LOVELACE_DATA

        system = await storage.async_system_store(self.hass)
        self._unsub.append(
            system.async_subscribe("core", lambda: self.schedule("default_dashboard"))
        )
        for panel in list(self.panels.values()):
            await self._subscribe_user(panel.get("user_id"))

        @callback
        def changed(event: Any) -> None:
            if event.event_type == "lovelace_updated":
                self._fence_context(event.data.get("url_path") or "lovelace")
            elif event.event_type == EVENT_PANELS_UPDATED:
                self._fence_context()
            if event.event_type.endswith("registry_updated"):
                # The captured new source may use selectors absent from the old
                # publication, including before a dashboard's first publication.
                for key in self._pending_analyses:
                    self._fence_context(key)
                changes = event.data.get("changes", {})
                relevant = {
                    "device_id",
                    "area_id",
                    "hidden_by",
                    "disabled_by",
                    "entity_category",
                    "labels",
                    "name",
                    "original_name",
                }
                invalidates = bool(relevant & changes.keys())
                if (
                    event.event_type == "device_registry_updated"
                    and (
                        event.data.get("action") in {"create", "remove"}
                        or {"name", "name_by_user"} & changes.keys()
                    )
                ) or (
                    event.event_type == "entity_registry_updated"
                    and (
                        event.data.get("action") in {"create", "remove"}
                        or "old_entity_id" in event.data
                        or "device_id" in changes
                    )
                ):
                    self.observations.async_invalidate_consumption()
                if event.event_type == "entity_registry_updated":
                    if event.data.get("action") == "create":
                        entity = er.async_get(self.hass).async_get(
                            event.data.get("entity_id", "")
                        )
                        device = (
                            dr.async_get(self.hass).async_get(entity.device_id)
                            if entity is not None and entity.device_id
                            else None
                        )
                        invalidates |= bool(
                            entity is not None
                            and (
                                entity.area_id
                                or (device is not None and device.area_id)
                            )
                        )
                elif event.event_type != "device_registry_updated":
                    invalidates = True
                if invalidates:
                    self._audit_invalidated = True
                    self._fence_context()
            if event.event_type in (EVENT_PANELS_UPDATED, "lovelace_updated"):
                try:
                    registered = dashboard_registry(self.hass)
                    self._retired_contexts.update(
                        key
                        for key, doc in self.documents.items()
                        if key not in registered
                        or registered[key]["identity"] != doc["identity"]
                    )
                except AnalysisUnavailable:
                    pass
            state_structure = False
            state_selector = False
            if event.event_type == "call_service":
                if (
                    event.data.get("domain") != "lovelace"
                    or event.data.get("service") != "reload_resources"
                ):
                    return
                self.schedule("resources")
                return
            if event.event_type == "entity_registry_updated":
                old = event.data.get("old_entity_id")
                new = event.data.get("entity_id")
                if isinstance(old, str) and isinstance(new, str) and is_entity_id(new):
                    for key, doc in self.documents.items():
                        if "manual_conflict" in doc:
                            # Further registry events are not permission to move
                            # either attribution or resolve the first conflict.
                            continue
                        scope = (key, doc["incarnation"])
                        pending = self._renames.get(scope, [])
                        referenced = (
                            set(doc["static"])
                            | set(doc["candidates"])
                            | set(doc["pins"])
                            | set(doc["exclusions"])
                            | set(doc["observed"])
                            | _selected_seed_baselines(doc)
                            | doc.get("manual_entries", {}).keys()
                            | doc.get("inactive_exclusions", {}).keys()
                            | set(doc.get("renames", {}).values())
                            | {item.new for item in pending}
                        )
                        if old not in referenced:
                            continue
                        projection = {
                            "pins": doc["pins"],
                            "exclusions": doc["exclusions"],
                            "manual_entries": dict(doc.get("manual_entries", {})),
                            "inactive_exclusions": dict(
                                doc.get("inactive_exclusions", {})
                            ),
                        }
                        for item in pending:
                            if item.intent == _manual_intent(
                                projection, item.old
                            ) and not _move_manual(projection, item.old, item.new):
                                break
                        else:
                            self._renames.setdefault(scope, []).append(
                                _Rename(old, new, _manual_intent(projection, old))
                            )
                elif not any(
                    doc["structural"]
                    or new in doc["candidates"]
                    or new in doc["static"]
                    or new in doc.get("renames", {})
                    for doc in self.documents.values()
                ):
                    return
            elif event.event_type == "state_changed":
                old_state = event.data.get("old_state")
                new_state = event.data.get("new_state")
                existence_changed = old_state is None or new_state is None
                selector_changed = bool(
                    old_state and old_state.attributes.get("is_volume_muted") is True
                ) != bool(
                    new_state and new_state.attributes.get("is_volume_muted") is True
                )
                if selector_changed:
                    for key in self._pending_analyses | self.documents.keys():
                        if key in self._pending_analyses or self.documents[key].get(
                            "state_selectors"
                        ):
                            # Pending source may introduce its first attribute
                            # selector. Retire the PRE-load capture before any
                            # analyzer, permission or confirmed-write await ends.
                            self._fence_context(key)
                            state_selector = True
                # Structural supersets use existence and friendly_name. The
                # qualified family separately tracks boolean-muted membership;
                # raw states and unrelated attributes cannot change that rule.
                metadata_changed = existence_changed or (
                    old_state.attributes.get("friendly_name")
                    != new_state.attributes.get("friendly_name")
                )
                if metadata_changed:
                    entity_id = event.data.get("entity_id")
                    for key in self._pending_analyses | self.documents.keys():
                        document = self.documents.get(key, {})
                        if (
                            key in self._pending_analyses
                            or document.get("structural")
                            or entity_id in document.get("candidates", ())
                            or (
                                existence_changed
                                and entity_id in document.get("static", ())
                            )
                            or entity_id in document.get("renames", {})
                        ):
                            self._fence_context(key)
                state_structure = metadata_changed and any(
                    doc["structural"]
                    and any(key in scope for scope in self.scopes.values())
                    for key, doc in self.documents.items()
                )
                tracked = any(
                    event.data.get("entity_id") in doc["candidates"]
                    or (
                        existence_changed
                        and event.data.get("entity_id") in doc["static"]
                    )
                    or event.data.get("entity_id") in doc.get("renames", {})
                    for doc in self.documents.values()
                )
                if not state_structure and not state_selector and not tracked:
                    return
            elif event.event_type.endswith("registry_updated") and not any(
                doc["structural"] for doc in self.documents.values()
            ):
                return
            if (
                event.event_type == "state_changed"
                and event.data.get("old_state") is None
                and event.data.get("new_state") is not None
            ):
                self._revived_aliases.add(event.data["entity_id"])
            if event.event_type in ("state_changed", "entity_registry_updated"):
                entity_id = event.data.get("entity_id")
                if isinstance(entity_id, str):
                    self._candidate_changes.add(entity_id)
            if state_selector and state_structure:
                self._reasons.add("state_selector")
            self.schedule(
                "state_structure"
                if state_structure
                else "state_selector"
                if state_selector
                else event.event_type
            )

        for event in (
            "lovelace_updated",
            "call_service",
            EVENT_PANELS_UPDATED,
            "entity_registry_updated",
            "device_registry_updated",
            "area_registry_updated",
            "floor_registry_updated",
            "label_registry_updated",
            "state_changed",
        ):
            self._unsub.append(self.hass.bus.async_listen(event, changed))
        resources: Any = getattr(self.hass.data.get(LOVELACE_DATA), "resources", None)
        if hasattr(resources, "async_add_listener"):
            self._resources = resources

            async def resources_changed(*_items: Any) -> None:
                self.schedule("resources")

            self._unsub.append(resources.async_add_listener(resources_changed))
        self._unsub.append(
            async_track_time_interval(
                self.hass, self.async_reread_yaml, timedelta(hours=1)
            )
        )
        self._unsub.append(
            self.hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, self.async_stop)
        )
        self.schedule("startup")

    @callback
    def async_stop(self, _event: Any = None) -> None:
        self._stopped = True
        if _event is not None and self._consumption_write_done is not None:
            # Core waits tasks registered during STOP, separately from requests
            # that were already waiting on Store I/O before shutdown started.
            self.hass.async_create_task(
                self._consumption_write_done.wait(),
                f"{DOMAIN} finish filter document write",
                eager_start=False,
            )
        listeners, self._document_listeners = self._document_listeners, {}
        for _, stopped in listeners.values():
            try:
                stopped()
            except Exception:
                _LOGGER.exception("Filter document subscription cleanup failed")
        self._context_epoch = uuid.uuid4().hex
        self.observations.async_stop()
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()
        for unsubscribe in self._unsub:
            unsubscribe()
        self._unsub.clear()


async def async_setup_filter_documents(hass: HomeAssistant) -> EntityFilterDocuments:
    """Set up once independently from the prototype's proposal Store."""
    data = hass.data.setdefault(DOMAIN, {})
    if DATA_DOCUMENTS in data:
        return cast(EntityFilterDocuments, data[DATA_DOCUMENTS])
    service = EntityFilterDocuments(hass)
    await service.async_load()
    data[DATA_DOCUMENTS] = service
    await service.async_start()
    return service


@callback
def async_panel_scope_changed(hass: HomeAssistant, session: Any) -> None:
    """Queue scope reconciliation after an authenticated native observation."""
    service = hass.data.get(DOMAIN, {}).get(DATA_DOCUMENTS)
    if service is None:
        return
    observation = session.observations.get("home_dashboard")
    if observation is None or observation.state != "known":
        return
    home = observation.value
    if not isinstance(home, str):
        return
    hass.async_create_task(
        service.async_set_panel_scope(session.entry_id, home, session.user_id)
    )
