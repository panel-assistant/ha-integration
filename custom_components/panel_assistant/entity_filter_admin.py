"""Administrator inspection and manual intent for authoritative filter documents."""

from __future__ import annotations

import asyncio
import bisect
import copy
import hashlib
import json
from collections.abc import Awaitable, Callable
from typing import Any, cast

import voluptuous as vol
from homeassistant.auth import EVENT_USER_REMOVED, EVENT_USER_UPDATED
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.components.websocket_api.messages import (
    message_to_json_bytes,
    result_message,
)
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN
from .entity_filter_admin_pages import (
    _LIMIT,
    _OFFSET,
    MAX_RESPONSE_BYTES,
    _integer,
    _page,
)
from .entity_filter_analyzer import MAX_ENTITY_IDS, is_entity_id
from .entity_filter_discovery import discovery_summary
from .entity_filter_documents import EntityFilterDocuments
from .entity_filter_finding_sets import FINDING_SETS, finding_sets
from .entity_filter_manual import inactive_exclusion_snapshot
from .entity_filter_retired_admin import async_setup_entity_filter_retired_admin
from .entity_filter_seed_schema import ManualEditError
from .entity_filter_store import DATA_DOCUMENTS
from .entity_filter_volume import async_entity_volume
from .lovelace_adapter import AnalysisUnavailable, dashboard_registry
from .subscription_end import send_ended

_DATA_REGISTERED = "entity_filter_admin_registered"
_DATA_SUBSCRIPTIONS = "entity_filter_admin_subscriptions"
_AUTH_TIMEOUT = 10
_PREFIX = "panel_assistant/entity_filter/document/"
_FIELDS = ("static", "candidates", "pins", "exclusions", "observed")
_VOLUME_KEYS = ("changes_1h", "changes_24h", "bytes_1h", "bytes_24h")
# A traffic sort orders the whole document by the last-day figure its column shows.
_VOLUME_SORTS = {"changes": "changes_24h", "bytes": "bytes_24h"}


def _document_ids(document: dict[str, Any]) -> set[str]:
    """Every entity a document lists: its five sets and its dormant exclusions."""
    return set(document.get("inactive_exclusions", {})).union(
        *(document[key] for key in _FIELDS)
    )


def _ranked_volume(volume: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Add each figure's rank: the share of the recorded entities below it.

    The tab colours a figure by thirds of this rank, as the panel's own
    Entities page does, so an idle entity (zero) always ranks lowest.
    """
    if volume is None or not volume["available"]:
        return {}
    figures: dict[str, dict[str, Any]] = volume["entities"]
    recorded = [row for row in figures.values() if row["recorded"]]
    ordered = {key: sorted(row[key] for row in recorded) for key in _VOLUME_KEYS}
    return {
        entity_id: row
        | {
            f"{key}_rank": (
                bisect.bisect_left(ordered[key], row[key]) / len(recorded)
                if row["recorded"] and row[key]
                else 0
            )
            for key in _VOLUME_KEYS
        }
        for entity_id, row in figures.items()
    }


def _ordered_ids(
    document: dict[str, Any], msg: dict[str, Any], volume: dict[str, dict[str, Any]]
) -> list[str]:
    """Order the document's ids for paging: by id, or by traffic then id."""
    ids = sorted(_document_ids(document))
    metric = _VOLUME_SORTS.get(msg["sort"])
    if metric is not None:
        # An entity the recorder leaves out, or one without a figure, sorts below zero.
        ids.sort(
            key=lambda entity_id: (
                volume[entity_id][metric]
                if entity_id in volume and volume[entity_id]["recorded"]
                else -1
            )
        )
    if msg["descending"]:
        ids.reverse()
    return ids


_METADATA = (
    "dashboard",
    "identity",
    "incarnation",
    "revision",
    "source_revision",
    "analyzer_version",
    "audit_generation",
    "report_day",
    "analysis_available",
    "analyzed_at",
    "structural",
)
_FINDING_FIELDS = (
    "type",
    "view",
    "source",
    "reason",
    "size",
    "limit",
    "id",
    "acknowledged",
    "accepted",
    "acceptance_stale",
    "present",
    "acceptance_confirmation",
    "acknowledgement",
    "acceptance",
)


def _registration(
    document: dict[str, Any],
    registry: dict[str, dict[str, Any]] | None,
    retired_contexts: set[str],
) -> dict[str, Any]:
    """Do not attach a replacement route's title to retained document intent."""
    key = document["dashboard"]
    row = registry.get(key) if registry is not None else None
    status = (
        "unavailable"
        if registry is None
        else "missing"
        if row is None
        else "replaced"
        if row["identity"] != document["identity"] or key in retired_contexts
        else "registered"
    )
    return {
        "title": row["title"] if row is not None and status == "registered" else None,
        "registration_status": status,
    }


def _metadata(
    document: dict[str, Any],
    unavailable: str | None,
    registration: dict[str, Any],
    config_read: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result = {key: copy.deepcopy(document.get(key)) for key in _METADATA}
    result.update(registration)
    result["coverage"] = {"status": "unqualified"}
    result["panel_status"] = {"status": "unavailable"}
    result["edit_revision"] = document.get("edit_revision", 0)
    result["add_only"] = "add_only" in document
    result["analysis_available"] = bool(
        document["analysis_available"] and unavailable is None
    )
    result["last_good"] = (
        not result["analysis_available"] and document.get("analyzed_at") is not None
    )
    binding = document.get("source_binding")
    result["source_binding"] = (
        {key: binding.get(key) for key in ("version", "hash", "revision")}
        if binding is not None
        else None
    )
    result["counts"] = {
        key: len(document.get(key, ())) for key in (*_FIELDS, "inactive_exclusions")
    }
    result["unavailable"] = unavailable
    change = document.get("last_change")
    result["last_change"] = (
        {
            "reasons": copy.deepcopy(change.get("reasons", [])),
            "at": change.get("at"),
            "added": len(change.get("added", ())),
            "removed": len(change.get("removed", ())),
        }
        if change is not None
        else None
    )
    raw = document.get("raw_observations", {})
    result["discovery"] = discovery_summary(document, config_read)
    result["raw_diagnostics"] = {
        "ids": len(raw.get("ids", {})),
        "bytes": raw.get("bytes", 0),
        "dropped": copy.deepcopy(raw.get("dropped", {})),
    }
    return result


def _unavailable(service: EntityFilterDocuments, dashboard: str) -> str | None:
    return (
        service.unavailable.get(dashboard)
        or service.unavailable.get("adapter")
        or service.unavailable.get("index")
    )


def _project(
    document: dict[str, Any],
    unavailable: str | None,
    msg: dict[str, Any],
    confirmations: dict[str, str],
    confirmation_snapshot: str | None,
    clear_observed_confirmation: dict[str, Any],
    registration: dict[str, Any],
    ids: list[str],
    volume: dict[str, dict[str, Any]],
    config_read: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Project only public read fields; fingerprint is never source identity.

    Recorder traffic rides on the rows and is no part of the fingerprint: it
    moves on its own clock and must not invalidate a page fence.
    """
    metadata = _metadata(document, unavailable, registration, config_read)
    fields = {key: sorted(document[key]) for key in _FIELDS}
    findings = [
        {key: finding.get(key) for key in _FINDING_FIELDS}
        for finding in document["findings"]
    ]
    manual = {
        entity_id: {key: entry.get(key) for key in ("mode", "actor", "at")}
        for entity_id, entry in document.get("manual_entries", {}).items()
    }
    inactive = {
        entity_id: {
            "reason": entry["reason"],
            "at": entry["at"],
            "snapshot": inactive_exclusion_snapshot(document, entity_id),
        }
        for entity_id, entry in document.get("inactive_exclusions", {}).items()
    }
    observed_days = {
        entity_id: entry["last_day"]
        for entity_id, entry in document["observed"].items()
    }
    # This fingerprint fences pagination of this read projection only. It is
    # neither the saved-source binding nor an edit-concurrency token.
    fingerprint = hashlib.sha256(
        b"pa-entity-filter-document-read-v1\0"
        + json.dumps(
            [
                # Discovery times move on their own clock, like recorder traffic.
                {key: value for key, value in metadata.items() if key != "discovery"},
                fields,
                findings,
                manual,
                inactive,
                confirmation_snapshot,
                clear_observed_confirmation,
                observed_days,
            ],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    page = _page(ids, msg["offset"], msg["limit"])
    members = {key: set(document[key]) for key in _FIELDS}
    page["items"] = [
        {
            "entity_id": entity_id,
            "manual": manual.get(entity_id),
            "last_read_report_day": observed_days.get(entity_id),
            **(
                {"inactive_exclusion": inactive[entity_id]}
                if entity_id in inactive
                else {}
            ),
            **(
                {"exclusion_confirmation": confirmations.get(entity_id)}
                if entity_id in members["static"]
                else {}
            ),
            **({"volume": volume[entity_id]} if entity_id in volume else {}),
            **{
                label: entity_id in members[key]
                for key, label in (
                    ("static", "static"),
                    ("candidates", "candidate"),
                    ("pins", "pinned"),
                    ("exclusions", "excluded"),
                    ("observed", "observed"),
                )
            },
        }
        for entity_id in page["items"]
    ]
    return {
        "read_only": True,
        "serving": False,
        "snapshot": fingerprint,
        "clear_observed_confirmation": clear_observed_confirmation,
        "document": metadata,
        "entities": page,
        "findings": _page(findings, msg["findings_offset"], msg["findings_limit"]),
        **(
            {"finding_sets": finding_sets(findings, msg["finding_cards"])}
            if msg["finding_sets"]
            else {}
        ),
    }


async def _read(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
    *,
    listing: bool,
) -> None:
    closed = False
    subscription_key = object()

    def disconnected() -> None:
        nonlocal closed
        closed = True

    connection.subscriptions[subscription_key] = disconnected
    error: str | None = None
    result: dict[str, Any] = {}
    figures: dict[str, Any] | None = None
    volume: dict[str, dict[str, Any]] = {}
    ids: list[str] = []
    try:
        service: EntityFilterDocuments | None = hass.data.get(DOMAIN, {}).get(
            DATA_DOCUMENTS
        )
        if service is None:
            error = "analysis_unavailable"
        else:
            if not listing and (msg["volume"] or msg["sort"] in _VOLUME_SORTS):
                # Read the recorder before taking the owner lock. An entity that
                # joins the document in between simply has no figure this time.
                listed = service.documents.get(msg["dashboard"])
                figures = await async_entity_volume(
                    hass, sorted(_document_ids(listed)) if listed else []
                )
                volume = _ranked_volume(figures)
            async with service.lock:
                try:
                    registry = dashboard_registry(hass)
                except AnalysisUnavailable:
                    registry = None
                if listing:
                    rows = [
                        _metadata(
                            document,
                            _unavailable(service, key),
                            _registration(
                                document, registry, service.retirement._retired_contexts
                            ),
                            copy.deepcopy(service.config_reads.get(key)),
                        )
                        for key, document in sorted(service.documents.items())
                    ]
                    result = {
                        "read_only": True,
                        "serving": False,
                        "unavailable": service.unavailable.get("adapter")
                        or service.unavailable.get("index"),
                        "documents": _page(rows, msg["offset"], msg["limit"]),
                    }
                    document = None
                    unavailable = None
                else:
                    document = await service.async_get_document(msg["dashboard"])
                    unavailable = _unavailable(service, msg["dashboard"])
                    confirmations = {}
                    confirmation_snapshot = None
                    clear_observed_confirmation = {}
                    if document is not None:
                        clear_observed_confirmation = (
                            service.manual.clear_observed_confirmation(document)
                        )
                        registration = _registration(
                            document, registry, service.retirement._retired_contexts
                        )
                        document["findings"] = service.manual.finding_rows(document)
                        ids = _ordered_ids(document, msg, volume)
                        page_ids = ids[msg["offset"] : msg["offset"] + msg["limit"]]
                        static = set(document["static"])
                        confirmation_ids = static.intersection(page_ids)
                        if static:
                            confirmation_ids.add(min(static))
                        confirmations = service.manual.manual_exclusion_confirmations(
                            document, sorted(confirmation_ids)
                        )
                        if static:
                            confirmation_snapshot = confirmations.get(min(static))
            if not listing:
                if document is None:
                    error = unavailable or "not_found"
                elif (
                    "incarnation" in msg
                    and document["incarnation"] != msg["incarnation"]
                ):
                    error = "stale_incarnation"
                else:
                    result = await hass.async_add_executor_job(
                        _project,
                        document,
                        unavailable,
                        msg,
                        confirmations,
                        confirmation_snapshot,
                        clear_observed_confirmation,
                        registration,
                        ids,
                        volume if msg["volume"] else {},
                        copy.deepcopy(service.config_reads.get(msg["dashboard"])),
                    )
                    if msg["volume"] and figures is not None:
                        result["volume"] = {
                            "available": figures["available"],
                            "generated_at": figures["generated_at"],
                        }
                    if "snapshot" in msg and result["snapshot"] != msg["snapshot"]:
                        error = "snapshot_changed"

        # The lock and projection can await while an administrator is revoked
        # or their socket closes. Authenticate again before publishing anything.
        current_user = await hass.auth.async_get_user(connection.user.id)
        if closed:
            return
        if (
            current_user is None
            or not current_user.is_active
            or not current_user.is_admin
        ):
            connection.send_error(msg["id"], "unauthorized", "Administrator required")
        elif error is not None:
            connection.send_error(msg["id"], error, error)
        elif (
            len(message_to_json_bytes(result_message(msg["id"], result)))
            > MAX_RESPONSE_BYTES
        ):
            connection.send_error(
                msg["id"], "snapshot_too_large", "Requested document page is too large"
            )
        else:
            connection.send_result(msg["id"], result)
    finally:
        connection.subscriptions.pop(subscription_key, None)


class _DocumentSubscription:
    """Own one connection's content-free, coalesced invalidation feed."""

    def __init__(
        self,
        hass: HomeAssistant,
        connection: ActiveConnection,
        msg_id: int,
        service: EntityFilterDocuments | None,
    ) -> None:
        self.hass = hass
        self.connection = connection
        self.msg_id = msg_id
        self.service = service
        self.closed = False
        self.dirty = True
        self.needs_auth = False
        self.admitted = False
        self.error: str | None = None
        self.task: asyncio.Task[None] | None = None
        self.unsubscribers: list[Callable[[], None]] = []
        self.disconnected = self._disconnected
        self.owners = cast(
            dict[ActiveConnection, _DocumentSubscription],
            self.hass.data.setdefault(DOMAIN, {}).setdefault(_DATA_SUBSCRIPTIONS, {}),
        )

    @callback
    def attach(self) -> None:
        previous = self.owners.get(self.connection)
        if previous is not None:
            previous.close(remove_subscription=True)
        self.owners[self.connection] = self
        self.connection.subscriptions[self.msg_id] = self.disconnected
        if self.service is None:
            self.error = "analysis_unavailable"
        else:
            try:
                self.unsubscribers.append(
                    self.service.async_subscribe_documents(
                        self.changed, self.service_stopped
                    )
                )
            except ValueError:
                self.error = "subscription_unavailable"
        for event_type in (EVENT_USER_UPDATED, EVENT_USER_REMOVED):
            self.unsubscribers.append(
                self.hass.bus.async_listen(event_type, self.user_changed)
            )

    @callback
    def _disconnected(self) -> None:
        # Core8 iterates the live mapping; Core11 deletes this key after calling
        # us. Only deliberate owner termination may remove its mapping entry.
        if not self.closed:
            send_ended(self.connection, self.msg_id)
        self.close(remove_subscription=False)

    @callback
    def service_stopped(self) -> None:
        if self.current() and not self.admitted:
            self.connection.send_error(
                self.msg_id, "analysis_unavailable", "Document service unavailable"
            )
        self.close(remove_subscription=True)

    @callback
    def close(self, *, remove_subscription: bool) -> None:
        if self.closed:
            return
        self.closed = True
        if self.owners.get(self.connection) is self:
            self.owners.pop(self.connection)
        if (
            remove_subscription
            and self.connection.subscriptions.get(self.msg_id) is self.disconnected
        ):
            self.connection.subscriptions.pop(self.msg_id)
        for unsubscribe in self.unsubscribers:
            unsubscribe()
        self.unsubscribers.clear()
        if self.task is not None and self.task is not asyncio.current_task():
            self.task.cancel()

    @callback
    def changed(self) -> None:
        if not self.closed:
            self.dirty = True
            self.schedule()

    @callback
    def user_changed(self, event: Any) -> None:
        if not self.closed and event.data.get("user_id") == self.connection.user.id:
            self.needs_auth = True
            self.schedule()

    @callback
    def schedule(self) -> None:
        if self.task is None:
            self.task = self.hass.async_create_background_task(
                self.drain(), "Panel Assistant document invalidation", eager_start=False
            )

    def current(self) -> bool:
        return bool(
            not self.closed
            and self.owners.get(self.connection) is self
            and self.connection.subscriptions.get(self.msg_id) is self.disconnected
        )

    async def drain(self) -> None:
        try:
            while self.current() and (self.dirty or self.needs_auth):
                invalidate = self.dirty
                self.dirty = self.needs_auth = False
                try:
                    # One bounded lookup per drain; a stuck auth dependency must
                    # not retain a service listener or connection indefinitely.
                    async with asyncio.timeout(_AUTH_TIMEOUT):
                        user = await self.hass.auth.async_get_user(
                            self.connection.user.id
                        )
                except TimeoutError:
                    user = None
                if not self.current():
                    return
                if self.needs_auth:
                    # A user event during the awaited lookup invalidates even a
                    # previously captured successful authorization result.
                    self.dirty |= invalidate
                    continue
                if user is None or not user.is_active or not user.is_admin:
                    if not self.admitted:
                        self.connection.send_error(
                            self.msg_id, "unauthorized", "Administrator required"
                        )
                    self.close(remove_subscription=True)
                    return
                if self.error is not None:
                    self.connection.send_error(self.msg_id, self.error, self.error)
                    self.close(remove_subscription=True)
                    return
                if (
                    self.hass.data.get(DOMAIN, {}).get(DATA_DOCUMENTS)
                    is not self.service
                ):
                    if not self.admitted:
                        self.connection.send_error(
                            self.msg_id,
                            "analysis_unavailable",
                            "Document service unavailable",
                        )
                    self.close(remove_subscription=True)
                    return
                if not self.admitted:
                    self.connection.send_result(
                        self.msg_id, {"read_only": True, "serving": False}
                    )
                    self.admitted = True
                if invalidate:
                    self.connection.send_event(self.msg_id, {"type": "invalidate"})
        except BaseException:
            self.close(remove_subscription=True)
            raise
        finally:
            self.task = None


@require_admin
@websocket_command({vol.Required("type"): _PREFIX + "subscribe"})
@async_response
async def ws_subscribe(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Invalidate bounded reads; never send a document or claim an edit revision."""
    subscription = _DocumentSubscription(
        hass,
        connection,
        msg["id"],
        hass.data.get(DOMAIN, {}).get(DATA_DOCUMENTS),
    )
    try:
        subscription.attach()
        subscription.task = asyncio.current_task()
        await subscription.drain()
    except BaseException:
        subscription.close(remove_subscription=True)
        raise


def _entity_id(value: Any) -> str:
    if not isinstance(value, str) or not is_entity_id(value):
        raise vol.Invalid("Expected a valid entity id")
    return value


@require_admin
@websocket_command(
    {
        vol.Required("type"): _PREFIX + "set_mode",
        vol.Required("dashboard"): vol.All(str, vol.Match(r"^[a-z0-9_-]{1,256}\Z")),
        vol.Required("entity_id"): _entity_id,
        vol.Required("mode"): vol.In(("automatic", "pinned", "excluded")),
        vol.Required("incarnation"): vol.All(str, vol.Length(min=1, max=128)),
        vol.Required("edit_revision"): vol.All(
            _integer, vol.Range(min=0, max=2**53 - 1)
        ),
        vol.Optional("exclusion_confirmation"): vol.All(
            str, vol.Match(r"^[a-f0-9]{64}\Z")
        ),
    }
)
@async_response
async def ws_set_mode(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Persist one manual choice; success never describes a panel-applied set."""
    await _manual_edit(
        hass,
        connection,
        msg,
        lambda service, authorized: service.manual.async_set_manual_mode(
            msg["dashboard"],
            msg["entity_id"],
            msg["mode"],
            incarnation=msg["incarnation"],
            edit_revision=msg["edit_revision"],
            actor_id=connection.user.id,
            exclusion_confirmation=msg.get("exclusion_confirmation"),
            authorize=authorized,
        ),
    )


def _unique_entity_ids(value: list[str]) -> list[str]:
    if len(set(value)) != len(value):
        raise vol.Invalid("Expected unique entity ids")
    return value


@require_admin
@websocket_command(
    {
        vol.Required("type"): _PREFIX + "set_modes",
        vol.Required("dashboard"): vol.All(str, vol.Match(r"^[a-z0-9_-]{1,256}\Z")),
        vol.Required("entity_ids"): vol.All(
            [_entity_id],
            vol.Length(min=1, max=MAX_ENTITY_IDS),
            _unique_entity_ids,
        ),
        vol.Required("mode"): vol.In(("automatic", "pinned", "excluded")),
        vol.Required("incarnation"): vol.All(str, vol.Length(min=1, max=128)),
        vol.Required("edit_revision"): vol.All(
            _integer, vol.Range(min=0, max=2**53 - 1)
        ),
        vol.Optional("exclusion_confirmations"): vol.All(
            {_entity_id: vol.All(str, vol.Match(r"^[a-f0-9]{64}\Z"))},
            vol.Length(max=MAX_ENTITY_IDS),
        ),
    }
)
@async_response
async def ws_set_modes(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Persist many manual choices as one edit; never activates dormant intent."""
    await _manual_edit(
        hass,
        connection,
        msg,
        lambda service, authorized: service.manual.async_set_manual_modes(
            msg["dashboard"],
            msg["entity_ids"],
            msg["mode"],
            incarnation=msg["incarnation"],
            edit_revision=msg["edit_revision"],
            actor_id=connection.user.id,
            exclusion_confirmations=msg.get("exclusion_confirmations"),
            authorize=authorized,
        ),
    )


@require_admin
@websocket_command(
    {
        vol.Required("type"): _PREFIX + "activate_exclusion",
        vol.Required("dashboard"): vol.All(str, vol.Match(r"^[a-z0-9_-]{1,256}\Z")),
        vol.Required("entity_id"): _entity_id,
        vol.Required("incarnation"): vol.All(str, vol.Length(min=1, max=128)),
        vol.Required("edit_revision"): vol.All(
            _integer, vol.Range(min=0, max=2**53 - 1)
        ),
        vol.Required("inactive_snapshot"): vol.All(str, vol.Match(r"^[a-f0-9]{64}\Z")),
        vol.Optional("exclusion_confirmation"): vol.All(
            str, vol.Match(r"^[a-f0-9]{64}\Z")
        ),
    }
)
@async_response
async def ws_activate_exclusion(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Activate one confirmed dormant choice through the existing manual writer."""
    await _manual_edit(
        hass,
        connection,
        msg,
        lambda service, authorized: service.manual.async_set_manual_mode(
            msg["dashboard"],
            msg["entity_id"],
            "excluded",
            incarnation=msg["incarnation"],
            edit_revision=msg["edit_revision"],
            actor_id=connection.user.id,
            exclusion_confirmation=msg.get("exclusion_confirmation"),
            inactive_snapshot=msg["inactive_snapshot"],
            authorize=authorized,
        ),
    )


async def _manual_edit(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
    write: Callable[
        [EntityFilterDocuments, Callable[[], Awaitable[bool]]],
        Awaitable[dict[str, Any]],
    ],
) -> None:
    closed = False
    subscription_key = object()

    def disconnected() -> None:
        nonlocal closed
        closed = True

    async def authorized() -> bool:
        current_user = await hass.auth.async_get_user(connection.user.id)
        return bool(
            not closed
            and current_user is not None
            and current_user.is_active
            and current_user.is_admin
        )

    connection.subscriptions[subscription_key] = disconnected
    result: dict[str, Any] = {}
    error: str | None = None
    try:
        service: EntityFilterDocuments | None = hass.data.get(DOMAIN, {}).get(
            DATA_DOCUMENTS
        )
        if service is None:
            error = "analysis_unavailable"
        else:
            try:
                result = await write(service, authorized)
            except ManualEditError as err:
                error = err.code
        current_admin = await authorized()
        if closed:
            return
        if not current_admin:
            connection.send_error(msg["id"], "unauthorized", "Administrator required")
        elif error is not None:
            connection.send_error(msg["id"], error, error)
        else:
            response = result | {"stored": True, "serving": False}
            if (
                len(message_to_json_bytes(result_message(msg["id"], response)))
                > MAX_RESPONSE_BYTES
            ):
                connection.send_error(msg["id"], "result_limit", "result_limit")
            else:
                connection.send_result(msg["id"], response)
    finally:
        connection.subscriptions.pop(subscription_key, None)


@require_admin
@websocket_command(
    {
        vol.Required("type"): _PREFIX + "set_add_only",
        vol.Required("dashboard"): vol.All(str, vol.Match(r"^[a-z0-9_-]{1,256}\Z")),
        vol.Required("incarnation"): vol.All(str, vol.Length(min=1, max=128)),
        vol.Required("edit_revision"): vol.All(
            _integer, vol.Range(min=0, max=2**53 - 1)
        ),
        vol.Required("add_only"): bool,
    }
)
@async_response
async def ws_set_add_only(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Store whether one dashboard's set only grows."""
    await _manual_edit(
        hass,
        connection,
        msg,
        lambda service, authorized: service.manual.async_set_add_only(
            msg["dashboard"],
            msg["add_only"],
            incarnation=msg["incarnation"],
            edit_revision=msg["edit_revision"],
            authorize=authorized,
        ),
    )


@require_admin
@websocket_command(
    {
        vol.Required("type"): _PREFIX + "clear_observed",
        vol.Required("dashboard"): vol.All(str, vol.Match(r"^[a-z0-9_-]{1,256}\Z")),
        vol.Required("incarnation"): vol.All(str, vol.Length(min=1, max=128)),
        vol.Required("edit_revision"): vol.All(
            _integer, vol.Range(min=0, max=2**53 - 1)
        ),
        vol.Required("observed_snapshot"): vol.All(str, vol.Match(r"^[a-f0-9]{64}\Z")),
    }
)
@async_response
async def ws_clear_observed(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Clear only the confirmed promoted observations through the document owner."""
    closed = False
    subscription_key = object()

    def disconnected() -> None:
        nonlocal closed
        closed = True

    async def authorized() -> bool:
        current_user = await hass.auth.async_get_user(connection.user.id)
        return bool(
            not closed
            and current_user is not None
            and current_user.is_active
            and current_user.is_admin
        )

    connection.subscriptions[subscription_key] = disconnected
    result: dict[str, Any] = {}
    error: str | None = None
    try:
        service: EntityFilterDocuments | None = hass.data.get(DOMAIN, {}).get(
            DATA_DOCUMENTS
        )
        if service is None:
            error = "analysis_unavailable"
        else:
            try:
                result = await service.manual.async_clear_observed(
                    msg["dashboard"],
                    incarnation=msg["incarnation"],
                    edit_revision=msg["edit_revision"],
                    observed_snapshot=msg["observed_snapshot"],
                    authorize=authorized,
                )
            except ManualEditError as err:
                error = err.code
        current_admin = await authorized()
        if closed:
            return
        if not current_admin:
            connection.send_error(msg["id"], "unauthorized", "Administrator required")
        elif error is not None:
            connection.send_error(msg["id"], error, error)
        else:
            response = result | {"stored": True, "serving": False}
            if (
                len(message_to_json_bytes(result_message(msg["id"], response)))
                > MAX_RESPONSE_BYTES
            ):
                connection.send_error(msg["id"], "result_limit", "result_limit")
            else:
                connection.send_result(msg["id"], response)
    finally:
        connection.subscriptions.pop(subscription_key, None)


@require_admin
@websocket_command(
    {
        vol.Required("type"): _PREFIX + "set_finding",
        vol.Required("dashboard"): vol.All(str, vol.Match(r"^[a-z0-9_-]{1,256}\Z")),
        vol.Required("finding_id"): vol.All(str, vol.Match(r"^[a-f0-9]{64}\Z")),
        vol.Required("action"): vol.In(("acknowledge", "accept", "restore")),
        vol.Required("incarnation"): vol.All(str, vol.Length(min=1, max=128)),
        vol.Required("edit_revision"): vol.All(
            _integer, vol.Range(min=0, max=2**53 - 1)
        ),
        vol.Optional("acceptance_confirmation"): vol.All(
            str, vol.Match(r"^[a-f0-9]{64}\Z")
        ),
    }
)
@async_response
async def ws_set_finding(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Persist one finding decision through the existing document owner."""
    await _set_finding(hass, connection, msg)


@require_admin
@websocket_command(
    {
        vol.Required("type"): _PREFIX + "set_finding_set",
        vol.Required("dashboard"): vol.All(str, vol.Match(r"^[a-z0-9_-]{1,256}\Z")),
        vol.Required("finding_set"): vol.In(FINDING_SETS),
        vol.Required("action"): vol.In(("dismiss_set", "show_set")),
        vol.Required("incarnation"): vol.All(str, vol.Length(min=1, max=128)),
        vol.Required("edit_revision"): vol.All(
            _integer, vol.Range(min=0, max=2**53 - 1)
        ),
    }
)
@async_response
async def ws_set_finding_set(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Dismiss or show again one set of findings in one write."""
    await _set_finding(hass, connection, msg)


async def _set_finding(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    closed = False
    subscription_key = object()

    def disconnected() -> None:
        nonlocal closed
        closed = True

    async def authorized() -> bool:
        current_user = await hass.auth.async_get_user(connection.user.id)
        return bool(
            not closed
            and current_user is not None
            and current_user.is_active
            and current_user.is_admin
        )

    connection.subscriptions[subscription_key] = disconnected
    result: dict[str, Any] = {}
    error: str | None = None
    try:
        service: EntityFilterDocuments | None = hass.data.get(DOMAIN, {}).get(
            DATA_DOCUMENTS
        )
        if service is None:
            error = "analysis_unavailable"
        else:
            try:
                result = await service.manual.async_set_finding_action(
                    msg["dashboard"],
                    msg.get("finding_id"),
                    msg["action"],
                    incarnation=msg["incarnation"],
                    edit_revision=msg["edit_revision"],
                    actor_id=connection.user.id,
                    acceptance_confirmation=msg.get("acceptance_confirmation"),
                    finding_set_key=msg.get("finding_set"),
                    authorize=authorized,
                )
            except ManualEditError as err:
                error = err.code
        current_admin = await authorized()
        if closed:
            return
        if not current_admin:
            connection.send_error(msg["id"], "unauthorized", "Administrator required")
        elif error is not None:
            connection.send_error(msg["id"], error, error)
        else:
            connection.send_result(
                msg["id"], result | {"stored": True, "serving": False}
            )
    finally:
        connection.subscriptions.pop(subscription_key, None)


@require_admin
@websocket_command(
    {
        vol.Required("type"): _PREFIX + "list",
        vol.Optional("offset", default=0): _OFFSET,
        vol.Optional("limit", default=50): _LIMIT,
    }
)
@async_response
async def ws_list(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """List bounded metadata pages from existing active documents."""
    await _read(hass, connection, msg, listing=True)


@require_admin
@websocket_command(
    {
        vol.Required("type"): _PREFIX + "get",
        vol.Required("dashboard"): vol.All(str, vol.Match(r"^[a-z0-9_-]{1,256}\Z")),
        vol.Optional("incarnation"): vol.All(str, vol.Length(min=1, max=128)),
        vol.Optional("snapshot"): vol.All(str, vol.Match(r"^[a-f0-9]{64}\Z")),
        vol.Optional("offset", default=0): _OFFSET,
        vol.Optional("limit", default=50): _LIMIT,
        vol.Optional("findings_offset", default=0): _OFFSET,
        vol.Optional("findings_limit", default=50): _LIMIT,
        # Set summaries, with a bounded page of cards for each set named here.
        vol.Optional("finding_sets", default=False): bool,
        vol.Optional("finding_cards", default=dict): vol.Schema(
            {vol.In(FINDING_SETS): _OFFSET}
        ),
        vol.Optional("volume", default=False): bool,
        vol.Optional("sort", default="entity_id"): vol.In(
            ("entity_id", *_VOLUME_SORTS)
        ),
        vol.Optional("descending", default=False): bool,
    }
)
@async_response
async def ws_get(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Read independent entity/finding pages without analysis or edits."""
    await _read(hass, connection, msg, listing=False)


async def async_setup_filter_admin(hass: HomeAssistant) -> None:
    """Register authoritative administrator commands once after documents exist."""
    data = hass.data.setdefault(DOMAIN, {})
    if data.get(_DATA_REGISTERED):
        return
    websocket_api.async_register_command(hass, ws_list)
    websocket_api.async_register_command(hass, ws_get)
    websocket_api.async_register_command(hass, ws_set_mode)
    websocket_api.async_register_command(hass, ws_set_modes)
    websocket_api.async_register_command(hass, ws_activate_exclusion)
    websocket_api.async_register_command(hass, ws_clear_observed)
    websocket_api.async_register_command(hass, ws_set_add_only)
    websocket_api.async_register_command(hass, ws_set_finding)
    websocket_api.async_register_command(hass, ws_set_finding_set)
    websocket_api.async_register_command(hass, ws_subscribe)
    await async_setup_entity_filter_retired_admin(hass)
    data[_DATA_REGISTERED] = True
