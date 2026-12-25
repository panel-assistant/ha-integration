"""Shape validation for a dashboard's stored filter document.

A document read back from its Store is accepted only when every field has the
shape the owner writes; anything else is treated as invalid rather than
repaired. Moved out of entity_filter_documents.py unchanged.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import uuid
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from .entity_filter_analyzer import (
    MAX_ENTITY_IDS,
    finding_id,
    is_entity_id,
    uses_state_selectors,
)
from .entity_filter_seed_schema import (
    MAX_MANUAL_METADATA_BYTES,
    ManualEditError,
    _dashboard_key,
    _finding_group,
    _valid_date,
    _valid_seeded,
)
from .entity_filter_streamline import uses_streamline
from .lovelace_adapter import AnalysisUnavailable, LoadedDashboard

MAX_INACTIVE_EXCLUSION_BYTES = 1_048_576
# Retain two existing attributed rows even for accepted legacy timestamps.
MAX_MANUAL_CONFLICT_BYTES = MAX_MANUAL_METADATA_BYTES + 2048
_SOURCE_HASH_VERSION = "pa-internal-analysis-v2"
_LEGACY_SOURCE_HASH_VERSION = "pa-internal-json-v1"
_MAX_EDIT_REVISION = 2**53 - 1


def _manual_intent(
    doc: dict[str, Any], entity_id: str
) -> tuple[dict[str, Any] | None, bool, bool, dict[str, Any] | None]:
    return (
        copy.deepcopy(doc.get("manual_entries", {}).get(entity_id)),
        entity_id in doc["pins"],
        entity_id in doc["exclusions"],
        copy.deepcopy(doc.get("inactive_exclusions", {}).get(entity_id)),
    )


def _manual_mode(doc: dict[str, Any], entity_id: str) -> str:
    return (
        "excluded"
        if entity_id in doc["exclusions"]
        else "pinned"
        if entity_id in doc["pins"]
        else "automatic"
    )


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


def _seconds(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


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
        or any(
            type(row.get(k, False)) is not bool
            for k in ("unfiltered", "reported", "kept")
        )
        for row in doc["observed"].values()
    ):
        return False
    if any(
        type(doc.get(name)) is not bool for name in ("structural", "analysis_available")
    ):
        return False
    # Documents saved before report-days were counted omit the day last counted.
    if "report_date" in doc and (
        not isinstance(doc["report_date"], str)
        or not _calendar_date(doc["report_date"])
    ):
        return False
    # Present only while the owner has the dashboard add entities and never drop any.
    if "add_only" in doc and doc["add_only"] is not True:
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


def _calendar_date(value: str) -> bool:
    """Return whether value is a real calendar date written as YYYY-MM-DD."""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is None:
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


SCOPE_LIMIT = 16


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
