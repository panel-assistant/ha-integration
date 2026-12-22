"""Capture a bounded, consistent profile inventory without changing the panel."""

from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable
from typing import Any

from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .profile_catalog import (
    _catalog,
    _effective_configuration,
    _ref,
    _selection,
)
from .transport_sessions import CommandOutcome, live_ui_session
from .ui_relay import async_browser_manage

_MAX_DOCUMENT_BYTES = 128 * 1024
_MAX_IMPORTED_BYTES = 4 * 1024 * 1024
_MAX_RETAINED = 5  # selected, active, rollback, pending previous and desired

type JsonManage = Callable[
    [HomeAssistant, ActiveConnection, str, str, dict[str, Any]],
    Awaitable[CommandOutcome],
]
type Manage = Callable[
    [HomeAssistant, ActiveConnection, str, str, dict[str, Any]],
    Awaitable[tuple[CommandOutcome, bytes | None]],
]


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
