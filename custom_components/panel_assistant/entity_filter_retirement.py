"""Filter documents of dashboards no panel shows any more."""

from __future__ import annotations

import asyncio
import copy
import re
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .entity_filter_document_schema import (
    _MAX_EDIT_REVISION,
    _effective,
    _retired_digest,
    _valid,
)
from .entity_filter_pins import _has_manual_intent
from .entity_filter_seed_schema import ManualEditError, _dashboard_key, _valid_date
from .entity_filter_store import _DATA_UNCONFIRMED_WRITE, _ManualStore, storage_key
from .lovelace_adapter import AnalysisUnavailable, dashboard_registry

if TYPE_CHECKING:
    from .entity_filter_documents import EntityFilterDocuments


def retired_snapshot(document: dict[str, Any]) -> str:
    """Fence the whole validated archive, independently of a projected page."""
    return _retired_digest(b"pa-entity-filter-retired-archive-v1\0", document)


def retired_catalogue_snapshot(rows: list[dict[str, Any]]) -> str:
    """Fence a safe complete catalogue, without exposing its storage locators."""
    return _retired_digest(b"pa-entity-filter-retired-catalogue-v1\0", rows)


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


class EntityFilterRetirement:
    """Own the documents of retired dashboards until their owner removes them."""

    def __init__(self, documents: EntityFilterDocuments) -> None:
        self.documents = documents
        self.hass = documents.hass
        self.retired: list[dict[str, Any]] = []
        self._retired_contexts: set[str] = set()

    async def _retire_document(self, key: str, doc: dict[str, Any], now: Any) -> None:
        if any(
            row["dashboard"] == key
            and row["incarnation"] == doc["incarnation"]
            and "removal" in row
            for row in self._retired_locators()
        ):
            raise OSError("Retired filter document removal is pending")
        archive = (
            key not in self.documents.browsers
            or any(key in scope for scope in self.documents.scopes.values())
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
                    await self.documents._save_index()
                except BaseException:
                    self.retired.remove(retirement)
                    raise
        await Store[dict[str, Any]](self.hass, 1, storage_key(key)).async_remove()
        self.documents.documents.pop(key, None)
        self.documents._indexed.discard(key)
        self._retired_contexts.discard(key)

    def _retired_locators(self) -> list[dict[str, Any]]:
        """Validate indexed custody before following any archive locator."""
        if (
            self.documents._stopped
            or "index" in self.documents.unavailable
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
        async with self.documents.lock:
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
            current = self.documents.documents.get(dashboard)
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
                    await self.documents._save_index(retired=marked)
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
                await self.documents._save_index(retired=remaining)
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
        async with self.documents.lock:
            if (
                self.documents._stopped
                or _DATA_UNCONFIRMED_WRITE in self.hass.data.get(DOMAIN, {})
                or "index" in self.documents.unavailable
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
            current = self.documents.documents.get(dashboard)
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
            if dashboard not in self.documents._indexed:
                try:
                    await self.documents._save_index()
                except OSError as err:
                    raise ManualEditError("storage_error") from err
                if dashboard not in self.documents._indexed:
                    raise ManualEditError("storage_error")
            if await authorize() is not True:
                raise ManualEditError("unauthorized")
            if self.documents._stopped or _DATA_UNCONFIRMED_WRITE in self.hass.data.get(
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
                            self.documents.documents[dashboard] = candidate
                            self.documents._notify_documents()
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
