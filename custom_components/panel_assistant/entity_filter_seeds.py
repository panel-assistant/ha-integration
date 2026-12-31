"""The filters panels bring when they join the filter documents."""

from __future__ import annotations

import copy
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from typing import TYPE_CHECKING, Any, cast

from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.core import CoreState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from . import entity_filter_evidence as evidence
from .const import CONF_TRANSPORT_USER_ID, DOMAIN
from .entity_filter_analyzer import MAX_ENTITY_IDS
from .entity_filter_document_schema import (
    _MAX_EDIT_REVISION,
    _effective,
    _retired_digest,
    _valid,
)
from .entity_filter_pins import (
    _current_seed_pins,
    _legacy_pin_claims_consistent,
    _retained_seed_pins,
)
from .entity_filter_seed_schema import (
    _PIN_OWNERSHIP_VERSION,
    LegacyPinOwnershipError,
    ManualEditError,
    SeedInventory,
    _dashboard_key,
    _finding_group,
    _seed_id,
    _validate_seed_inventory,
)
from .entity_filter_store import (
    _DATA_UNCONFIRMED_WRITE,
    DATA_DOCUMENTS,
    PublishedReadFence,
    _ManualStore,
    storage_key,
)
from .lovelace_adapter import AnalysisUnavailable, dashboard_registry
from .transport_sessions import DATA_TRANSPORT, async_get_sessions

if TYPE_CHECKING:
    from .entity_filter_documents import EntityFilterDocuments

_DATA_SEED_HANDLES = "entity_filter_seed_handles"


class EntityFilterSeeds:
    """Admit the filter a panel brings, and add it to the documents."""

    def __init__(self, documents: EntityFilterDocuments) -> None:
        self.documents = documents
        self.hass = documents.hass

    async def _seed_admission(
        self, dashboard: str, inventory: SeedInventory, *, settle_only: bool = False
    ) -> tuple[Any, ...]:
        """Authenticate supplied peers and independently determine peer coverage."""
        state = self.hass.data.get(DOMAIN, {})
        if state.get(DATA_TRANSPORT) is None:
            raise ManualEditError("inventory_changed")
        sessions = async_get_sessions(self.hass)
        homes: dict[str, tuple[Any, ...]] = {}
        panel_rows = {
            key: (value["home"], value.get("user_id"))
            for key, value in self.documents.panels.items()
        }
        scope_rows = tuple(
            sorted(
                (key, tuple(sorted(value)))
                for key, value in self.documents.scopes.items()
            )
        )
        scoped = dict(scope_rows)
        from homeassistant.components.frontend import storage

        for panel_id, (registered_home, registered_user) in panel_rows.items():
            home = registered_home.strip("/")
            user_store = system_store = None
            user_default = system_default = None
            if not home:
                try:
                    await self.documents._subscribe_user(registered_user)
                    user_store = self.documents._users.get(registered_user or "")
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
                or self.documents.panels.get(panel.entry_id, {}).get("user_id")
                != panel.user_id
            ):
                raise ManualEditError("inventory_changed")
            entry_data = dict(entry.data)
            user = await self.hass.auth.async_get_user(panel.user_id)
            ids = set(panel.subscribed) | {i.entity_id for i in panel.manual}
            aliases = self.documents.documents.get(dashboard, {}).get("renames", {})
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
                    for row in self.documents.documents.get(dashboard, {}).get(
                        "seeded", []
                    )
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
                or evidence.dashboard_metadata(self.documents, user, dashboard) is None
                or evidence.dashboard_metadata(
                    self.documents, user, panel.home_dashboard
                )
                is None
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
        sessions, panels, homes, scopes, admissions, _complete, _relevant = captured
        if (
            self.hass.data.get(DOMAIN, {}).get(DATA_TRANSPORT) is not sessions
            or panels
            != {
                key: (value.get("home"), value.get("user_id"))
                for key, value in self.documents.panels.items()
            }
            or scopes
            != tuple(
                sorted(
                    (key, tuple(sorted(value)))
                    for key, value in self.documents.scopes.items()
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
                    self.documents._users.get(
                        self.documents.panels[panel_id].get("user_id") or ""
                    )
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
                or evidence.dashboard_metadata(self.documents, user, dashboard) is None
                or evidence.dashboard_metadata(
                    self.documents, user, panel.home_dashboard
                )
                is None
                or any(not user.permissions.check_entity(i, POLICY_READ) for i in ids)
            ):
                return False
        return True

    def seed_pin_owners_needing_custody(
        self, dashboard: str, entry_id: str | None
    ) -> tuple[str, ...]:
        """Return unresolved peers from the caller-held owner snapshot."""
        document = self.documents.documents[dashboard]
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
        async with self.documents.lock:
            if settle_only and dashboard not in self.documents.scopes.get(entry_id, ()):
                raise ManualEditError("inventory_changed")
            if (
                self.documents._stopped
                or self.hass.data.get(DOMAIN, {}).get(DATA_DOCUMENTS)
                is not self.documents
                or _DATA_UNCONFIRMED_WRITE in self.hass.data.get(DOMAIN, {})
                or "index" in self.documents.unavailable
                or self.hass.state in {CoreState.stopping, CoreState.final_write}
            ):
                raise ManualEditError("storage_error")
            current = self.documents.documents.get(dashboard)
            try:
                metadata = dashboard_registry(self.hass).get(dashboard)
            except AnalysisUnavailable as err:
                raise ManualEditError("analysis_unavailable") from err
            if current is None or metadata is None:
                raise ManualEditError("not_found")
            if (
                current["incarnation"] != incarnation
                or metadata["identity"] != current["identity"]
                or dashboard in self.documents.retirement._retired_contexts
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
            if not self.documents.published_read_fence_current(published_fence):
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
            if dashboard not in self.documents._indexed:
                try:
                    await self.documents._save_index()
                except OSError as err:
                    raise ManualEditError("storage_error") from err
                if dashboard not in self.documents._indexed:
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
                self.documents._stopped
                or self.hass.data.get(DOMAIN, {}).get(DATA_DOCUMENTS)
                is not self.documents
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
                or dashboard in self.documents.retirement._retired_contexts
                or self.documents.documents.get(dashboard) is not current
            ):
                raise ManualEditError("stale_incarnation")
            if not self._seed_admission_current(dashboard, final_admission):
                raise ManualEditError("inventory_changed")
            if not self.documents.published_read_fence_current(published_fence):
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
                            self.documents._notify_documents()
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
