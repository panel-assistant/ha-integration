"""Coherent published document diagnostics, without serving or authority."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .const import CONF_TRANSPORT_USER_ID, DOMAIN
from .entity_filter_consumption import ConsumptionReceipt
from .entity_filter_document_schema import SCOPE_LIMIT
from .entity_filter_evidence import dashboard_metadata
from .entity_filter_shadow import filter_hash
from .entity_filter_source import SOURCE_IDENTITY_VERSION
from .entity_filter_store import DATA_DOCUMENTS
from .lovelace_adapter import AnalysisUnavailable
from .transport_sessions import DATA_TRANSPORT, async_get_sessions


@dataclass(frozen=True)
class DocumentFence:
    """The document and source incarnation used by a diagnostic plan."""

    dashboard: str
    identity: str
    incarnation: str
    revision: int
    source_revision: int
    audit_generation: int
    source_version: str | None
    source_hash: str | None


@dataclass(frozen=True)
class PanelFilterPlan:
    """A diagnostic snapshot only; this never establishes readiness to serve."""

    entry_id: str
    status: Literal["diagnostic", "unavailable"]
    reason: str | None
    user_id: str | None = None
    scope: tuple[str, ...] = ()
    entity_ids: tuple[str, ...] = ()
    filter_hash: str | None = None
    documents: tuple[DocumentFence, ...] = ()


class _Unavailable(Exception):
    """The public reads cannot establish a coherent diagnostic snapshot."""


def _ids(values: Any) -> tuple[str, ...]:
    if not isinstance(values, list) or any(not isinstance(i, str) for i in values):
        raise _Unavailable("invalid_snapshot")
    # Use the shared wire normalization, validation and union budget.
    filter_hash(values)
    return tuple(sorted({i.strip() for i in values if i.strip()}))


def _panel_members(
    document: dict[str, Any],
    policy: dict[str, Any],
    *,
    first: bool,
    consumed: tuple[str, ...],
) -> tuple[str, ...]:
    """Apply one panel's migrated add preferences to this scoped dashboard."""
    selected = set(_ids(document["pins"]))
    if policy["auto_static"]:
        selected.update(_ids(document["static"]))
        # References the dashboard dropped while add-only was on.
        selected.update(
            entity_id
            for entity_id, row in document["observed"].items()
            if row.get("kept") is True
        )
    if policy["auto_runtime"]:
        if first:
            selected.update(consumed)
        else:
            # Other panels can seed their old IDs into the same observed map.
            # Only a qualified runtime observation carries the unfiltered mark,
            # or the reported mark of a filtered panel's admitted miss.
            selected.update(
                entity_id
                for entity_id, row in document["observed"].items()
                if row.get("unfiltered") is True or row.get("reported") is True
            )
    selected.difference_update(_ids(document["exclusions"]))
    return tuple(sorted(selected))


async def _snapshot(
    service: Any,
    entry_id: str,
    user: Any,
    *,
    static_only: bool = False,
    consumption: ConsumptionReceipt | None = None,
) -> tuple[
    tuple[str, ...], tuple[tuple[DocumentFence, tuple[str, ...], int | None], ...]
]:
    """Copy only relevant document state while the caller holds the owner lock."""
    diagnostics = service.diagnostics()
    scopes, unavailable = diagnostics["scopes"], diagnostics["unavailable"]
    if not isinstance(scopes, dict) or not isinstance(unavailable, dict):
        raise _Unavailable("invalid_snapshot")
    scope = scopes.get(entry_id)
    if not scope:
        raise _Unavailable("scope_unavailable")
    if (
        not isinstance(scope, list)
        or len(scope) > SCOPE_LIMIT
        or any(not isinstance(key, str) or not key for key in scope)
    ):
        raise _Unavailable("invalid_snapshot")
    keys = tuple(sorted(set(scope)))
    if any(key in unavailable for key in ("adapter", "index", *keys)):
        raise _Unavailable("document_unavailable")
    rows = []
    # Scope discovery starts at this panel's home. Read its seed once and
    # reuse the same per-panel policy for every reachable dashboard.
    home = scope[0]
    policy = None
    baseline: set[str] = set()
    saved_uses: set[str] = set()
    saved_removals: set[str] = set()
    required_static: set[str] = set()
    for key in (home, *(other for other in keys if other != home)):
        document = await service.async_get_document(key)
        if document is None or document.get("analysis_available") is not True:
            raise _Unavailable("document_unavailable")
        metadata = dashboard_metadata(service, user, key)
        if metadata is None or metadata["identity"] != document["identity"]:
            raise _Unavailable("document_unavailable")
        if document["dashboard"] != key or any(
            not isinstance(document[name], str) or not document[name]
            for name in ("identity", "incarnation")
        ):
            raise _Unavailable("invalid_snapshot")
        for name in ("revision", "source_revision", "audit_generation"):
            if type(document[name]) is not int or document[name] < 0:
                raise _Unavailable("invalid_snapshot")
        binding = document.get("source_binding")
        version = source_hash = binding_revision = None
        if binding is not None:
            version, source_hash = binding["version"], binding["hash"]
            binding_revision = binding["revision"]
            if (
                version != SOURCE_IDENTITY_VERSION
                or not isinstance(source_hash, str)
                or len(source_hash) != 64
                or any(char not in "0123456789abcdef" for char in source_hash)
                or type(binding_revision) is not int
                or binding_revision < 0
            ):
                raise _Unavailable("invalid_snapshot")
        fence = DocumentFence(
            key,
            document["identity"],
            document["incarnation"],
            document["revision"],
            document["source_revision"],
            document["audit_generation"],
            version,
            source_hash,
        )
        # A first static offer has no subscribed baseline. Historical observations
        # can belong to another panel. Only this load's receipt can supplement it.
        consumed = (
            consumption.entity_ids
            if consumption is not None and key == consumption.dashboard
            else ()
        )
        if key == home:
            policy = next(
                (
                    row.get("add_policy")
                    for row in document.get("seeded", ())
                    if isinstance(row, dict) and row["entry_id"] == entry_id
                ),
                None,
            )
            if policy is not None:
                baseline = set(_ids(policy["baseline"]))
        if policy is not None:
            # The old panel stored one set across its dashboards. Associate a
            # surviving legacy member with its current source or render where it
            # is used. An explicit home removal governs the original seed.
            removed = set(_ids(document["exclusions"])) | {
                entity_id
                for entity_id, change in document.get("manual_entries", {}).items()
                if change["mode"] == "automatic"
            }
            if key == home:
                baseline.difference_update(removed)
            saved_removals.update(baseline & removed)
            saved_uses.update(
                baseline.intersection(set(_ids(document["static"])) | set(consumed))
                - removed
            )
            if static_only and not policy["auto_static"] and not policy["baseline"]:
                # A formerly unfiltered target has no owner-approved subset to
                # preserve. Hold rather than newly hide a readable configured card.
                required_static.update(
                    set(document["static"]) - set(document["exclusions"])
                )
            membership = _panel_members(
                document,
                policy,
                first=static_only,
                consumed=consumed,
            )
        elif static_only:
            initial = (
                set(_ids(document["static"]))
                | set(_ids(document["pins"]))
                | set(consumed)
            ) - set(_ids(document["exclusions"]))
            membership = tuple(sorted(initial))
        else:
            membership = _ids(document["effective"])
        rows.append((fence, membership, binding_revision))
    if baseline:
        # First acquisition needs current use. A filtered reconciliation may
        # keep previously selected orphans unless a central edit removed them.
        saved = saved_uses if static_only else saved_uses | (baseline - saved_removals)
        home_fence, home_ids, revision = rows[0]
        rows[0] = home_fence, tuple(sorted(set(home_ids) | saved)), revision
    if required_static:
        offered = {entity_id for _, membership, _ in rows for entity_id in membership}
        if any(
            user.permissions.check_entity(i, POLICY_READ)
            for i in required_static - offered
        ):
            raise _Unavailable("first_set_selection_incomplete")
    return keys, tuple(sorted(rows, key=lambda row: row[0].dashboard))


async def async_plan_panel_filter(
    hass: HomeAssistant,
    entry_id: str,
    *,
    require_published_readiness: bool = False,
    static_only: bool = False,
    consumption: ConsumptionReceipt | None = None,
) -> PanelFilterPlan:
    """Project the published owner documents into a user's diagnostic snapshot.

    Public document reads do not establish service write readiness. This dormant
    planner makes no transport request and grants no authority to use its result.
    By default pending source changes can still be debouncing. Opt-in published
    readiness binds the read to one confirmed owner analysis before any document
    await and rechecks that same lifetime after authentication. It remains a
    diagnostic, not serving authority or unobserved-source freshness. A static
    first offer selects STATIC, pins and an applicable current cohort minus
    exclusions. Historical observations cannot contribute to that offer.
    Caller cancellation propagates.
    """
    try:
        return await _plan(
            hass,
            entry_id,
            require_published_readiness=require_published_readiness,
            static_only=static_only,
            consumption=consumption,
        )
    except _Unavailable as err:
        reason = str(err)
    except AnalysisUnavailable, HomeAssistantError:
        reason = "document_unavailable"
    except KeyError, TypeError, ValueError, AttributeError:
        reason = "invalid_snapshot"
    return PanelFilterPlan(entry_id, "unavailable", reason)


async def _plan(
    hass: HomeAssistant,
    entry_id: str,
    *,
    require_published_readiness: bool,
    static_only: bool,
    consumption: ConsumptionReceipt | None,
) -> PanelFilterPlan:
    service = hass.data.get(DOMAIN, {}).get(DATA_DOCUMENTS)
    if service is None:
        raise _Unavailable("documents_unavailable")
    if hass.data.get(DOMAIN, {}).get(DATA_TRANSPORT) is None:
        raise _Unavailable("panel_unavailable")
    sessions = async_get_sessions(hass)
    session = sessions.get(entry_id)
    if session is None or session.closed_at is not None:
        raise _Unavailable("panel_unavailable")
    token, connection, user_id = session.token, session.connection, session.user_id
    entry = hass.config_entries.async_get_entry(entry_id)
    if (
        entry is None
        or not isinstance(user_id, str)
        or not user_id
        or entry.data.get(CONF_TRANSPORT_USER_ID) != user_id
    ):
        raise _Unavailable("binding_unavailable")
    entry_data = dict(entry.data)
    user = await hass.auth.async_get_user(user_id)
    if (
        user is None
        or user.id != user_id
        or not user.is_active
        or user.system_generated
    ):
        raise _Unavailable("user_unavailable")
    permissions = user.permissions
    published = None
    async with service.lock:
        if require_published_readiness:
            selected = service.diagnostics()["scopes"].get(entry_id)
            if not isinstance(selected, list):
                raise _Unavailable("scope_unavailable")
            published = service.capture_published_read_fence(selected)
            if published is None:
                raise _Unavailable("published_analysis_unavailable")
        if consumption is not None and (
            not static_only
            or published is None
            or service.observations.current_consumption(
                session, consumption.dashboard, user
            )
            is not consumption
        ):
            raise _Unavailable("native_consumption_changed")
        before = await _snapshot(
            service, entry_id, user, static_only=static_only, consumption=consumption
        )
    scope, rows = before
    effective = sorted({i for _, ids, _ in rows for i in ids})
    projected = tuple(i for i in effective if permissions.check_entity(i, POLICY_READ))
    after_user = await hass.auth.async_get_user(user_id)
    if after_user is None or not after_user.is_active or after_user.system_generated:
        raise _Unavailable("identity_or_permission_changed")
    async with service.lock:
        if before != await _snapshot(
            service,
            entry_id,
            after_user,
            static_only=static_only,
            consumption=consumption,
        ):
            raise _Unavailable("documents_changed")
        # Auth may change while waiting for the owner lock or snapshot reads.
        # The owner lock keeps these documents stable during the final lookup.
        after_user = await hass.auth.async_get_user(user_id)
        if (
            after_user is None
            or not after_user.is_active
            or after_user.system_generated
        ):
            raise _Unavailable("identity_or_permission_changed")
        # All potentially yielding reads have finished. Check live registration,
        # binding and permission membership together, then return without yielding.
        if (
            consumption is not None
            and service.observations.current_consumption(
                session, consumption.dashboard, after_user
            )
            is not consumption
        ):
            raise _Unavailable("native_consumption_changed")
        if any(
            (metadata := dashboard_metadata(service, after_user, fence.dashboard))
            is None
            or metadata["identity"] != fence.identity
            for fence, _, _ in rows
        ):
            raise _Unavailable("documents_changed")
        if (
            hass.data.get(DOMAIN, {}).get(DATA_DOCUMENTS) is not service
            or hass.data.get(DOMAIN, {}).get(DATA_TRANSPORT) is not sessions
            or sessions.get(entry_id) is not session
            or sessions.for_request(token, connection) is not session
            or session.closed_at is not None
            or session.token != token
            or session.connection is not connection
            or session.entry_id != entry_id
            or session.user_id != user_id
            or hass.config_entries.async_get_entry(entry_id) is not entry
            or dict(entry.data) != entry_data
            or after_user.id != user_id
            or not after_user.is_active
            or after_user.system_generated
            or after_user.permissions != permissions
            or projected
            != tuple(
                i
                for i in effective
                if after_user.permissions.check_entity(i, POLICY_READ)
            )
        ):
            raise _Unavailable("identity_or_permission_changed")
        if require_published_readiness:
            if (
                published is None
                or tuple(row.dashboard for row in published.documents) != scope
                or not service.published_read_fence_current(published)
            ):
                raise _Unavailable("published_analysis_changed")
            for (fence, _, _), captured in zip(rows, published.documents, strict=True):
                if (
                    fence.dashboard,
                    fence.identity,
                    fence.revision,
                    fence.source_revision,
                    fence.source_version,
                    fence.source_hash,
                ) != (
                    captured.dashboard,
                    captured.identity,
                    captured.revision,
                    captured.source_revision,
                    captured.source_version,
                    captured.source_hash,
                ):
                    raise _Unavailable("published_analysis_changed")
        return PanelFilterPlan(
            entry_id,
            "diagnostic",
            None,
            user_id,
            scope,
            projected,
            filter_hash(projected),
            tuple(fence for fence, _, _ in rows),
        )
