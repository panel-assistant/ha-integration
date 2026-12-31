"""A panel's profile catalogue, read and checked."""

from __future__ import annotations

import json
import re
from copy import deepcopy
from typing import Any

_MAX_IMPORTED = 128
_MAX_CATALOG_BYTES = 512 * 1024
_ID = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,126}[a-z0-9])?")
_SHA = re.compile(r"[a-f0-9]{64}")


def _ref(value: Any) -> tuple[str, str]:
    if (
        not isinstance(value, dict)
        or set(value) != {"id", "revision"}
        or not isinstance(value["id"], str)
        or _ID.fullmatch(value["id"]) is None
        or ".." in value["id"]
        or not isinstance(value["revision"], str)
        or _SHA.fullmatch(value["revision"]) is None
    ):
        raise ValueError("The panel returned an invalid profile reference.")
    return value["id"], value["revision"]


def _selection(value: Any) -> tuple[str, str] | None:
    if not isinstance(value, dict):
        raise ValueError("The panel returned an invalid profile selection.")
    if value.get("mode") == "auto" and "ref" not in value:
        return None
    if value.get("mode") == "pinned":
        return _ref(value.get("ref"))
    raise ValueError("The panel returned an unknown profile selection mode.")


def _effective_configuration(summary: dict[str, Any]) -> dict[str, Any] | None:
    """Accept the native comparison contract without inferring YAML equality."""
    value = summary.get("effective_configuration")
    if value is None:
        return None
    if (
        summary.get("schema") != 2
        or summary.get("compatible") is not True
        or not isinstance(value, dict)
        or set(value) != {"version", "sha256"}
        or type(value.get("version")) is not int
        or value["version"] != 1
        or not isinstance(value.get("sha256"), str)
        or _SHA.fullmatch(value["sha256"]) is None
    ):
        raise ValueError("The panel returned invalid effective profile metadata.")
    return deepcopy(value)


def _catalog(value: Any) -> tuple[dict[str, Any], dict[tuple[str, str], Any]]:
    """Validate the declared native shape before following any export refs."""
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, TypeError, UnicodeError, RecursionError) as err:
        raise ValueError("The panel returned an invalid profile catalogue.") from err
    if len(encoded) > _MAX_CATALOG_BYTES or not isinstance(value, dict):
        raise ValueError("The panel profile catalogue exceeds its metadata limit.")
    revision = value.get("catalog_revision")
    profiles = value.get("profiles")
    if (
        type(revision) is not int
        or revision < 0
        or not isinstance(profiles, list)
        or len(profiles) > 256
    ):
        raise ValueError("The panel returned an invalid profile catalogue.")
    _selection(value.get("selection"))
    indexed: dict[tuple[str, str], Any] = {}
    imported = 0
    for summary in profiles:
        if (
            not isinstance(summary, dict)
            or summary.get("origin") not in ("imported", "bundled")
            or type(summary.get("schema")) is not int
            or type(summary.get("compatible")) is not bool
        ):
            raise ValueError("The panel returned an invalid profile summary.")
        _effective_configuration(summary)
        ref = _ref(summary.get("ref"))
        if ref in indexed:
            raise ValueError("The panel returned duplicate immutable revisions.")
        indexed[ref] = summary
        imported += summary["origin"] == "imported"
    if imported > _MAX_IMPORTED:
        raise ValueError("The panel profile inventory exceeds 128 imported revisions.")
    active = value.get("active")
    if active is not None:
        if not isinstance(active, dict):
            raise ValueError("The panel returned invalid active profile metadata.")
        _ref(active.get("ref"))
        if (
            active.get("origin") not in ("imported", "bundled")
            or type(active.get("schema")) is not int
            or type(active.get("compatible")) is not bool
        ):
            raise ValueError("The panel returned invalid active profile metadata.")
        _effective_configuration(active)
    if value.get("rollback_ref") is not None:
        _ref(value["rollback_ref"])
    if type(value.get("rollback_auto")) is not bool:
        raise ValueError("The panel returned invalid rollback metadata.")
    if value["rollback_auto"] and value.get("rollback_ref") is not None:
        raise ValueError("The panel returned ambiguous rollback metadata.")
    activation = value.get("activation")
    if not isinstance(activation, dict) or activation.get("state") not in (
        "active",
        "pending",
        "applying",
        "rolled_back",
    ):
        raise ValueError("The panel returned invalid activation metadata.")
    for name in ("previous", "desired"):
        if activation.get(name) is not None:
            _selection(activation[name])
    issues = value.get("issues")
    if not isinstance(issues, list) or any(
        not isinstance(issue, dict)
        or issue.get("severity") not in ("error", "warning", "info")
        or not isinstance(issue.get("path"), str)
        or not isinstance(issue.get("message"), str)
        for issue in issues
    ):
        raise ValueError("The panel returned invalid catalogue issues.")
    return deepcopy(value), indexed


class ProfileConflict(ValueError):
    """A concurrent operation prevents the requested library edit."""
