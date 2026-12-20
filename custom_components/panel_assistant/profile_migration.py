"""Capture a bounded, consistent profile inventory without changing the panel."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from copy import deepcopy
from typing import Any

from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .transport_sessions import CommandOutcome
from .ui_relay import async_browser_manage, live_ui_session

_MAX_DOCUMENT_BYTES = 128 * 1024
_MAX_IMPORTED = 128
_MAX_IMPORTED_BYTES = 4 * 1024 * 1024
_MAX_RETAINED = 5  # selected, active, rollback, pending previous and desired
_MAX_CATALOG_BYTES = 512 * 1024
_ID = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,126}[a-z0-9])?")
_SHA = re.compile(r"[a-f0-9]{64}")

type JsonManage = Callable[
    [HomeAssistant, ActiveConnection, str, str, dict[str, Any]],
    Awaitable[CommandOutcome],
]
type Manage = Callable[
    [HomeAssistant, ActiveConnection, str, str, dict[str, Any]],
    Awaitable[tuple[CommandOutcome, bytes | None]],
]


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


async def async_inventory(
    hass: HomeAssistant,
    connection: ActiveConnection,
    entry_id: str,
    *,
    json_manage: JsonManage,
    manage: Manage = async_browser_manage,
) -> dict[str, Any]:
    """Read exact imported and recovery bytes, fenced by session and catalogue.

    Documents are opaque here: the durable library separates editable schema 2
    revisions from recovery bytes. A successful inventory is not permission to
    delete local revisions or change Auto, selection, activation or rollback.
    """
    session = live_ui_session(hass, entry_id)
    if session is None:
        raise HomeAssistantError("The panel cannot be reached now.")

    def check_session() -> None:
        if live_ui_session(hass, entry_id) is not session:
            raise HomeAssistantError("The panel session changed. Retry migration.")

    async def read_catalog() -> tuple[dict[str, Any], dict[tuple[str, str], Any]]:
        check_session()
        outcome = await json_manage(hass, connection, entry_id, "profiles", {})
        check_session()
        if outcome.outcome != "applied":
            raise HomeAssistantError("The panel did not return its profile catalogue.")
        return _catalog(outcome.result)

    snapshot, summaries = await read_catalog()
    requested = dict.fromkeys(
        ref for ref, summary in summaries.items() if summary["origin"] == "imported"
    )
    critical = [_selection(snapshot["selection"])]
    active = snapshot.get("active")
    if active is not None:
        critical.append(_ref(active["ref"]))
    if snapshot.get("rollback_ref") is not None:
        critical.append(_ref(snapshot["rollback_ref"]))
    for name in ("previous", "desired"):
        if snapshot["activation"].get(name) is not None:
            critical.append(_selection(snapshot["activation"][name]))
    requested.update(dict.fromkeys(ref for ref in critical if ref is not None))
    retained: list[dict[str, Any]] = []
    # Catalogue errors can describe files omitted by native validation or quota
    # admission. No existing export endpoint enumerates those on-disk bytes.
    catalog_errors = [
        issue for issue in snapshot["issues"] if issue["severity"] == "error"
    ]
    if catalog_errors:
        retained.append(
            {"reason": "catalogue_reports_errors", "issues": catalog_errors}
        )
    documents: list[dict[str, Any]] = []
    imported_bytes = 0
    retained_bytes = 0
    for ref in requested:
        check_session()
        reference = {"id": ref[0], "revision": ref[1]}
        outcome, data = await manage(
            hass, connection, entry_id, "profiles.revision", reference
        )
        check_session()
        if outcome.outcome != "applied" or data is None:
            retained.append({"ref": reference, "reason": "revision_not_exported"})
            continue
        if not data or len(data) > _MAX_DOCUMENT_BYTES:
            raise ValueError("An exported profile exceeds the 128 KiB document limit.")
        if hashlib.sha256(data).hexdigest() != ref[1]:
            raise ValueError("The exported bytes do not match the requested revision.")
        try:
            document = data.decode("utf-8")
        except UnicodeError as err:
            raise ValueError("The exported profile is not valid UTF-8.") from err
        summary = summaries.get(ref, {})
        if not summary and active is not None and _ref(active["ref"]) == ref:
            summary = active
        if summary.get("origin") == "imported":
            imported_bytes += len(data)
        else:
            retained_bytes += len(data)
        if (
            imported_bytes > _MAX_IMPORTED_BYTES
            or retained_bytes > _MAX_RETAINED * _MAX_DOCUMENT_BYTES
        ):
            raise ValueError("The panel profile inventory exceeds its byte limit.")
        captured = {
            "ref": reference,
            "yaml": document,
            "origin": summary.get("origin"),
            "schema": summary.get("schema"),
            "compatible": summary.get("compatible", False),
        }
        if (effective := _effective_configuration(summary)) is not None:
            captured["effective_configuration"] = effective
        documents.append(captured)
    after, _ = await read_catalog()
    # Activation/health may advance without changing a catalogue revision.
    # Comparing all bounded metadata also prevents mixed recovery identities.
    if after != snapshot:
        raise HomeAssistantError(
            "The panel profile catalogue changed. Retry migration."
        )
    snapshot["entry_id"] = entry_id
    return {
        "snapshot": snapshot,
        "documents": documents,
        "retained_local": retained,
        "complete": not retained,
    }
