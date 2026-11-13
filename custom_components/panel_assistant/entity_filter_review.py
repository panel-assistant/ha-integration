"""Administrator review documents for the development entity filter prototype.

These are proposals only. No transport command, panel setting or served entity
set reads this store. Keep manual edits durable while the owner reviews the UI.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
from dataclasses import asdict
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .entity_filter_analyzer import (
    MAX_ENTITY_IDS,
    async_analyze_dashboard,
    is_entity_id,
)
from .lovelace_adapter import AnalysisUnavailable, async_list_dashboards

DATA_REVIEW = "entity_filter_review"
STORAGE_KEY = f"{DOMAIN}.entity_filter_review"
_DASHBOARD = vol.All(str, vol.Length(min=1, max=256))
_IDS = vol.All([str], vol.Length(max=MAX_ENTITY_IDS))


class ReviewError(Exception):
    """An edit or request that cannot be applied."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _ids(value: Any) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_ENTITY_IDS:
        raise ReviewError("invalid_entity_id")
    if any(not isinstance(item, str) or not is_entity_id(item) for item in value):
        raise ReviewError("invalid_entity_id")
    return sorted(set(value))


def _blank(dashboard: str, title: str) -> dict[str, Any]:
    return {
        "dashboard": dashboard,
        "title": title,
        "revision": 0,
        "analysis_available": False,
        "analyzed_at": None,
        "static": [],
        "candidates": [],
        "pins": [],
        "exclusions": [],
        "findings": [],
    }


class EntityFilterReview:
    """Serialize edits and analysis; never subscribe analysis to state changes."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.store: Store[dict[str, Any]] = Store(hass, 1, STORAGE_KEY)
        self.documents: dict[str, dict[str, Any]] = {}
        self.lock = asyncio.Lock()

    async def async_load(self) -> None:
        stored = await self.store.async_load()
        if not isinstance(stored, dict):
            return
        documents = stored.get("documents", {})
        if not isinstance(documents, dict):
            return
        for key, value in documents.items():
            if not isinstance(key, str) or not isinstance(value, dict):
                continue
            try:
                for field in ("static", "candidates", "pins", "exclusions"):
                    value[field] = _ids(value.get(field, []))
                if not isinstance(value.get("revision"), int) or value["revision"] < 0:
                    continue
                if not isinstance(value.get("findings"), list):
                    continue
            except ReviewError:
                continue
            self.documents[key] = {**_blank(key, key), **value, "dashboard": key}

    async def _document(self, dashboard: str) -> dict[str, Any]:
        try:
            listing = await async_list_dashboards(self.hass)
        except AnalysisUnavailable as err:
            raise ReviewError("analysis_unavailable") from err
        match = next((row for row in listing if row["dashboard"] == dashboard), None)
        if match is None:
            raise ReviewError("unknown_dashboard")
        return copy.deepcopy(
            self.documents.get(dashboard, _blank(dashboard, match["title"]))
        ) | {"title": match["title"]}

    @staticmethod
    def view(document: dict[str, Any]) -> dict[str, Any]:
        preview = (set(document["static"]) | set(document["pins"])) - set(
            document["exclusions"]
        )
        return copy.deepcopy(document) | {
            "preview": sorted(preview) if len(preview) <= MAX_ENTITY_IDS else [],
            "preview_available": len(preview) <= MAX_ENTITY_IDS,
            "prototype": True,
            "serving": False,
        }

    async def _save(self, document: dict[str, Any]) -> dict[str, Any]:
        document["revision"] += 1
        # Publish to readers only after the atomic Store write succeeds.
        documents = self.documents | {document["dashboard"]: document}
        await self.store.async_save({"documents": documents})
        self.documents = documents
        return self.view(document)

    async def async_get(self, dashboard: str) -> dict[str, Any]:
        async with self.lock:
            return self.view(await self._document(dashboard))

    async def async_analyze(self, dashboard: str) -> dict[str, Any]:
        async with self.lock:
            document = await self._document(dashboard)
            try:
                async with asyncio.timeout(30):
                    result = await async_analyze_dashboard(self.hass, dashboard)
            except Exception:
                # A Core adapter or template failure preserves the last proposal.
                document["analysis_available"] = False
                document["error"] = "analysis_unavailable"
                return await self._save(document)
            document["analysis_available"] = result.available
            acknowledged = {
                finding["id"]
                for finding in document["findings"]
                if finding.get("acknowledged")
            }
            findings = []
            for finding in result.findings:
                key = hashlib.sha256(
                    repr(
                        (finding.type, finding.view, finding.source, finding.reason)
                    ).encode()
                ).hexdigest()[:24]
                findings.append(
                    asdict(finding) | {"id": key, "acknowledged": key in acknowledged}
                )
            if result.available:
                document.update(
                    static=_ids(sorted(result.static)),
                    candidates=_ids(sorted(result.candidates)),
                    findings=findings,
                    analyzed_at=dt_util.utcnow().isoformat(),
                )
                document.pop("error", None)
            else:
                document["error"] = "analysis_unavailable"
                # Retain the last proposal while explaining this failed pass,
                # including the measured size of a result that exceeded the cap.
                previous = {finding["id"]: finding for finding in document["findings"]}
                previous.update({finding["id"]: finding for finding in findings})
                document["findings"] = list(previous.values())
            return await self._save(document)

    async def async_update(self, msg: dict[str, Any]) -> dict[str, Any]:
        async with self.lock:
            document = await self._document(msg["dashboard"])
            if msg["revision"] != document["revision"]:
                raise ReviewError("stale_revision")
            pins = _ids(msg["pins"])
            exclusions = _ids(msg["exclusions"])
            if set(pins) & set(exclusions):
                raise ReviewError("invalid_edit")
            added_exclusions = set(exclusions) - set(document["exclusions"])
            if added_exclusions & set(document["static"]) and not msg.get(
                "confirm_exclusions", False
            ):
                raise ReviewError("exclusion_confirmation_required")
            acknowledged = set(msg["acknowledged"])
            if acknowledged - {finding["id"] for finding in document["findings"]}:
                raise ReviewError("invalid_edit")
            if (
                len((set(document["static"]) | set(pins)) - set(exclusions))
                > MAX_ENTITY_IDS
            ):
                raise ReviewError("result_limit")
            document.update(pins=pins, exclusions=exclusions)
            document["findings"] = [
                finding | {"acknowledged": finding["id"] in acknowledged}
                for finding in document["findings"]
            ]
            return await self._save(document)


@require_admin
@websocket_command({vol.Required("type"): "panel_assistant/entity_filter/list"})
@async_response
async def ws_list(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """List the real dashboard registry, or report the adapter unavailable."""
    try:
        dashboards = await async_list_dashboards(hass)
        connection.send_result(msg["id"], {"dashboards": dashboards, "available": True})
    except AnalysisUnavailable:
        connection.send_result(
            msg["id"],
            {"dashboards": [], "available": False, "error": "analysis_unavailable"},
        )


@require_admin
@websocket_command(
    {
        vol.Required("type"): "panel_assistant/entity_filter/get",
        vol.Required("dashboard"): _DASHBOARD,
    }
)
@async_response
async def ws_document(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Read a saved review proposal."""
    review: EntityFilterReview = hass.data[DOMAIN][DATA_REVIEW]
    try:
        connection.send_result(msg["id"], await review.async_get(msg["dashboard"]))
    except ReviewError as err:
        connection.send_error(msg["id"], err.code, str(err))


@require_admin
@websocket_command(
    {
        vol.Required("type"): "panel_assistant/entity_filter/analyze",
        vol.Required("dashboard"): _DASHBOARD,
    }
)
@async_response
async def ws_analyze(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Run analysis on explicit administrator request."""
    review: EntityFilterReview = hass.data[DOMAIN][DATA_REVIEW]
    try:
        connection.send_result(msg["id"], await review.async_analyze(msg["dashboard"]))
    except ReviewError as err:
        connection.send_error(msg["id"], err.code, str(err))


@require_admin
@websocket_command(
    {
        vol.Required("type"): "panel_assistant/entity_filter/update",
        vol.Required("dashboard"): _DASHBOARD,
        vol.Required("revision"): vol.All(int, vol.Range(min=0)),
        vol.Required("pins"): _IDS,
        vol.Required("exclusions"): _IDS,
        vol.Required("acknowledged"): vol.All([str], vol.Length(max=MAX_ENTITY_IDS)),
        vol.Optional("confirm_exclusions", default=False): bool,
    }
)
@async_response
async def ws_update(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Persist a revision-checked edit without writing to a panel."""
    review: EntityFilterReview = hass.data[DOMAIN][DATA_REVIEW]
    try:
        connection.send_result(msg["id"], await review.async_update(msg))
    except ReviewError as err:
        connection.send_error(msg["id"], err.code, str(err))


async def async_setup_entity_filter(hass: HomeAssistant) -> None:
    """Load review proposals and expose administrator-only commands once."""
    from .entity_filter_admin import async_setup_filter_admin
    from .entity_filter_documents import async_setup_filter_documents

    await async_setup_filter_documents(hass)
    await async_setup_filter_admin(hass)
    data = hass.data.setdefault(DOMAIN, {})
    if DATA_REVIEW in data:
        return
    review = EntityFilterReview(hass)
    await review.async_load()
    data[DATA_REVIEW] = review
    websocket_api.async_register_command(hass, ws_list)
    websocket_api.async_register_command(hass, ws_document)
    websocket_api.async_register_command(hass, ws_analyze)
    websocket_api.async_register_command(hass, ws_update)
