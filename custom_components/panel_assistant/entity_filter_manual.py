"""The choices an owner makes in a filter document."""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, cast

from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .entity_filter_analyzer import MAX_ENTITY_IDS, finding_id, is_entity_id
from .entity_filter_document_schema import (
    _MAX_EDIT_REVISION,
    _active_acceptance,
    _effective,
    _finding_descriptor,
    _finding_static,
    _retired_digest,
    _source,
    _valid,
)
from .entity_filter_finding_sets import review_groups, target_groups, valid_target
from .entity_filter_seed_schema import ManualEditError, _dashboard_key, _finding_group
from .entity_filter_store import _DATA_UNCONFIRMED_WRITE, _ManualStore, storage_key
from .lovelace_adapter import (
    AnalysisUnavailable,
    LoadedDashboard,
    async_load_dashboard,
    dashboard_registry,
)

if TYPE_CHECKING:
    from .entity_filter_documents import EntityFilterDocuments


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


class EntityFilterManual:
    """Own an owner's choices, and the fences that keep an edit current."""

    def __init__(self, documents: EntityFilterDocuments) -> None:
        self.documents = documents
        self.hass = documents.hass
        self._manual_mutation_epochs: dict[str, int] = {}
        self._manual_static_fences: dict[str, dict[str, Any]] = {}

    def _manual_fence(self, dashboard: str) -> tuple[str, int, int]:
        return (
            self.documents._context_epoch,
            self.documents._context_fences.get(dashboard, 0),
            self._manual_mutation_epochs.get(dashboard, 0),
        )

    async def _async_confirm_source(
        self, current: dict[str, Any], mode: str, fence: tuple[str, int, int]
    ) -> tuple[str, int, int]:
        """Read the dashboard again; return the fence an unchanged one leaves."""
        dashboard = current["dashboard"]
        try:
            loaded = (
                LoadedDashboard(dashboard, None)
                if mode == "builtin"
                else await async_load_dashboard(
                    self.hass, dashboard, force=mode == "yaml"
                )
            )
            source_hash, _, _, _ = await self.hass.async_add_executor_job(
                _source, loaded
            )
        except Exception as err:
            raise ManualEditError("analysis_unavailable") from err
        if source_hash != current["source_hash"]:
            raise ManualEditError("analysis_unavailable")
        # Core announces every forced YAML read as an update, changed or not.
        # That one step is this edit's own; any other still refuses the edit.
        # The analysis record keeps the old fence, so the refresh that follows
        # publishes the dashboard again.
        epoch, context, mutation = fence
        own_read = (epoch, context + 1, mutation)
        if mode == "yaml" and self._manual_fence(dashboard) == own_read:
            return own_read
        return fence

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
            or any(k in self.documents.unavailable for k in (key, "adapter", "index"))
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
                k in self.documents.unavailable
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
        selected["context_fence"] = self.documents.context_fence(key)
        selected["manual_fence"] = self._manual_fence(key)
        return {
            "snapshot": _retired_digest(
                b"pa-entity-filter-clear-observed-v1\0", selected
            ),
            "count": len(document["observed"]),
        }

    async def async_set_add_only(
        self,
        dashboard: str,
        add_only: bool,
        *,
        incarnation: str,
        edit_revision: int,
        authorize: Callable[[], Awaitable[bool]],
    ) -> dict[str, Any]:
        """Store whether this dashboard's set only grows; its entities stay as they are.

        Turned off, the ordinary rules apply again: an entity unread for the
        retention period leaves at the next report-day.
        """
        async with self.documents.lock:
            current = self.documents.documents.get(dashboard)
            if current is None:
                raise ManualEditError("not_found")

            def still_current() -> bool:
                try:
                    metadata = dashboard_registry(self.hass).get(dashboard)
                except AnalysisUnavailable:
                    return False
                return (
                    self.documents.documents.get(dashboard) is current
                    and metadata is not None
                    and metadata["identity"] == current["identity"]
                    and dashboard not in self.documents.retirement._retired_contexts
                )

            if incarnation != current["incarnation"] or not still_current():
                raise ManualEditError("stale_incarnation")
            if edit_revision != current.get("edit_revision", 0):
                raise ManualEditError("conflict")
            candidate = copy.deepcopy(current)
            candidate.pop("add_only", None)
            if add_only:
                candidate["add_only"] = True
            if await authorize() is not True:
                raise ManualEditError("unauthorized")
            changed = candidate != current
            if not await self.documents._async_commit_observed(
                dashboard, current, candidate, "add_only", still_current
            ):
                raise ManualEditError("storage_error")
            stored = self.documents.documents[dashboard]
            return {
                "dashboard": dashboard,
                "incarnation": incarnation,
                "edit_revision": stored.get("edit_revision", 0),
                "revision": stored["revision"],
                "add_only": add_only,
                "changed": changed,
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
        async with self.documents.lock:
            if self.documents._stopped or _DATA_UNCONFIRMED_WRITE in self.hass.data.get(
                DOMAIN, {}
            ):
                raise ManualEditError("storage_error")
            try:
                metadata = dashboard_registry(self.hass).get(dashboard)
            except AnalysisUnavailable as err:
                raise ManualEditError("analysis_unavailable") from err
            current = self.documents.documents.get(dashboard)
            if current is None or metadata is None:
                raise ManualEditError("not_found")
            if (
                incarnation != current["incarnation"]
                or current["identity"] != metadata["identity"]
                or dashboard in self.documents.retirement._retired_contexts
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
            if count and dashboard not in self.documents._indexed:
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
                or dashboard in self.documents.retirement._retired_contexts
            ):
                raise ManualEditError("stale_incarnation")
            if (
                self.documents.documents.get(dashboard) is not current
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
                            self.documents.documents[dashboard] = candidate
                            self.documents._notify_documents()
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
        finding_id: str | None,
        action: str,
        *,
        incarnation: str,
        edit_revision: int,
        actor_id: str,
        acceptance_confirmation: str | None = None,
        finding_set_key: str | None = None,
        authorize: Callable[[], Awaitable[bool]],
    ) -> dict[str, Any]:
        """Persist one finding or set decision; accepting never serves a panel."""
        if (
            not _dashboard_key(dashboard)
            or not valid_target(action, finding_id, finding_set_key)
            or type(edit_revision) is not int
            or not 0 <= edit_revision <= _MAX_EDIT_REVISION
            or not isinstance(actor_id, str)
            or not 1 <= len(actor_id) <= 128
        ):
            raise ManualEditError("invalid_edit")
        async with self.documents.lock:
            if self.documents._stopped or _DATA_UNCONFIRMED_WRITE in self.hass.data.get(
                DOMAIN, {}
            ):
                raise ManualEditError("storage_error")
            try:
                registry = dashboard_registry(self.hass)
            except AnalysisUnavailable as err:
                raise ManualEditError("analysis_unavailable") from err
            current = self.documents.documents.get(dashboard)
            if current is None or dashboard not in registry:
                raise ManualEditError("not_found")
            if (
                incarnation != current["incarnation"]
                or current["identity"] != registry[dashboard]["identity"]
                or dashboard in self.documents.retirement._retired_contexts
            ):
                raise ManualEditError("stale_incarnation")
            if not _valid(current, dashboard):
                raise ManualEditError("invalid_edit")
            if edit_revision != current.get("edit_revision", 0):
                raise ManualEditError("conflict")
            finding, groups = target_groups(
                self.finding_rows(current), action, finding_id, finding_set_key
            )
            fence = self._manual_fence(dashboard)
            if action == "accept":
                if finding["type"] != "broad_selector" or not finding["present"]:
                    raise ManualEditError("finding_not_acceptable")
                token = self._finding_confirmation(current, cast(str, finding_id))
                if token is None:
                    raise ManualEditError("analysis_unavailable")
                if acceptance_confirmation != token:
                    raise ManualEditError("acceptance_confirmation_required")
                fence = await self._async_confirm_source(
                    current, registry[dashboard]["mode"], fence
                )
            candidate = copy.deepcopy(current)
            candidate.setdefault("static_base", list(current["static"]))
            acceptances = candidate.setdefault("finding_acceptances", {})
            now = dt_util.utcnow().isoformat()
            changed = review_groups(
                candidate, groups, action, finding_id, actor_id, now
            )
            if action == "accept":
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
            if dashboard not in self.documents._indexed:
                try:
                    await self.documents._save_index()
                except OSError as err:
                    raise ManualEditError("storage_error") from err
                if dashboard not in self.documents._indexed:
                    raise ManualEditError("storage_error")
            if await authorize() is not True:
                raise ManualEditError("unauthorized")
            if self.documents._stopped:
                raise ManualEditError("storage_error")
            try:
                latest = dashboard_registry(self.hass).get(dashboard)
            except AnalysisUnavailable as err:
                raise ManualEditError("analysis_unavailable") from err
            if (
                latest is None
                or latest["identity"] != current["identity"]
                or dashboard in self.documents.retirement._retired_contexts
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
                            self.documents.documents[dashboard] = candidate
                            record = self._manual_static_fences.get(dashboard)
                            if record is not None and record[
                                "fence"
                            ] == self._manual_fence(dashboard):
                                record["static"] = list(candidate["static"])
                                record["ids"] = frozenset(candidate["static"])
                                record["basis"] = _manual_basis(
                                    candidate, record["fence"]
                                )
                            self.documents._notify_documents()
                except OSError as err:
                    raise ManualEditError("storage_error") from err
            return {
                "dashboard": dashboard,
                "incarnation": incarnation,
                "edit_revision": candidate.get("edit_revision", 0),
                "revision": candidate["revision"],
                **({"finding_set": finding_set_key} if finding_set_key else {}),
                **({"finding_id": finding_id} if finding_id else {}),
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
        """Persist one manual intent, then tell the publishers that serve the panels."""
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

        async with self.documents.lock:
            if self.documents._stopped or _DATA_UNCONFIRMED_WRITE in self.hass.data.get(
                DOMAIN, {}
            ):
                raise ManualEditError("storage_error")
            try:
                registry = dashboard_registry(self.hass)
            except AnalysisUnavailable as err:
                raise ManualEditError("analysis_unavailable") from err
            current = self.documents.documents.get(dashboard)
            if current is None or dashboard not in registry:
                raise ManualEditError("not_found")
            if (
                incarnation != current["incarnation"]
                or current["identity"] != registry[dashboard]["identity"]
                or dashboard in self.documents.retirement._retired_contexts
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
                        k in self.documents.unavailable
                        for k in (dashboard, "adapter", "index")
                    )
                    or record["source_hash"] != current["source_hash"]
                    or record["incarnation"] != current["incarnation"]
                    or record["static"] != current["static"]
                ):
                    raise ManualEditError("analysis_unavailable")
                static = set(current["static"])
                needed = [i for i in ids if i in static]
                tokens = self.manual_exclusion_confirmations(current, needed)
                fence = await self._async_confirm_source(
                    current, registry[dashboard]["mode"], fence
                )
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
            if dashboard not in self.documents._indexed:
                try:
                    await self.documents._save_index()
                except OSError as err:
                    raise ManualEditError("storage_error") from err
                if dashboard not in self.documents._indexed:
                    raise ManualEditError("storage_error")
            if await authorize() is not True:
                raise ManualEditError("unauthorized")
            if self.documents._stopped:
                raise ManualEditError("storage_error")
            try:
                latest = dashboard_registry(self.hass).get(dashboard)
            except AnalysisUnavailable as err:
                raise ManualEditError("analysis_unavailable") from err
            if (
                latest is None
                or latest["identity"] != current["identity"]
                or dashboard in self.documents.retirement._retired_contexts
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
                            self.documents.documents[dashboard] = candidate
                            self.documents._notify_documents()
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
