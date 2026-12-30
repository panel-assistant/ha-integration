"""Durable exact profile bytes, assignments and non-destructive migration receipts."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import uuid
from collections.abc import Callable, Coroutine
from contextlib import suppress
from copy import deepcopy
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from pathlib import Path
from typing import Any, Literal, cast

import yaml  # type: ignore[import-untyped]
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError

from . import profile_messages as messages
from .const import CONF_TRANSPORT_USER_ID, DOMAIN
from .identity_records import _panel_did
from .panel_names import attached_panels, panel_display_name
from .profile_catalog import ProfileConflict
from .profile_catalog import _catalog as _migration_catalog
from .profile_catalog import _ref as _migration_ref
from .runtime import async_get_panel_backups
from .transport_protocol import REASON_SUPERSEDED
from .transport_sessions import (
    REASON_CONNECTION_CLOSED,
    PanelSession,
    async_get_sessions,
    async_sidebar_changed,
    live_ui_session,
)
from .webview import SUPPLIED_PROFILES

_LOGGER = logging.getLogger(__name__)
MAX_DOCUMENT_BYTES = 128 * 1024
_ID = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,126}[a-z0-9])?")
_INTENT_RECEIPT_FIELDS = ("intent_id", "sequence", "ref")
# What a panel was last seen doing. Every start and every session change observes
# it again, and nothing but the display reads the stored word before that.
_PROGRESS = frozenset(
    {"pending", "offline", "unsupported", "applying", "current", "error"}
)


def _profile(
    document: str, source: str, *, loader: type = yaml.SafeLoader
) -> dict[str, Any]:
    """Check storage bounds and YAML structure; panels validate compatibility."""
    data = document.encode("utf-8")
    if not data or len(data) > MAX_DOCUMENT_BYTES:
        raise ValueError(messages.EMPTY_OR_TOO_LARGE)
    depth = 0
    for event in yaml.parse(document, Loader=loader):
        if isinstance(event, yaml.AliasEvent) or getattr(event, "anchor", None):
            raise ValueError("YAML anchors and aliases are not supported.")
        if isinstance(event, yaml.CollectionStartEvent):
            depth += 1
            if depth > 20:
                raise ValueError("YAML nesting exceeds 20 levels.")
        elif isinstance(event, yaml.CollectionEndEvent):
            depth -= 1
    node = yaml.compose(document, Loader=loader)

    def check(value: yaml.Node) -> None:
        if isinstance(value, yaml.MappingNode):
            keys: set[str] = set()
            for key, child in value.value:
                if (
                    not isinstance(key, yaml.ScalarNode)
                    or key.tag != "tag:yaml.org,2002:str"
                ):
                    raise ValueError("YAML mapping keys must be strings.")
                if key.value in keys:
                    raise ValueError(f"Duplicate YAML key: {key.value}.")
                keys.add(key.value)
                check(child)
        elif isinstance(value, yaml.SequenceNode):
            for child in value.value:
                check(child)

    if not isinstance(node, yaml.MappingNode):
        raise ValueError(messages.NOT_A_PROFILE)
    check(node)
    metadata = yaml.load(document, Loader=loader)
    profile_id = metadata.get("id")
    if type(metadata.get("schema")) is not int or metadata["schema"] != 2:
        raise ValueError(messages.OLD_FORMAT)
    if not isinstance(profile_id, str) or _ID.fullmatch(profile_id) is None:
        raise ValueError(
            "Use a lowercase profile id with letters, digits, dots or dashes."
        )
    for field in ("version", "display_name"):
        value = metadata.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > 256:
            raise ValueError(messages.missing_field(field))
    revision = hashlib.sha256(data).hexdigest()
    hardware = metadata.get("hardware")
    hardware = hardware if isinstance(hardware, dict) else {}
    return {
        "key": f"{source}:{profile_id}:{revision}",
        "ref": {"id": profile_id, "revision": revision},
        "display_name": metadata["display_name"],
        "content_version": metadata["version"],
        "source": source,
        # The panel refuses a supplied profile that fixes its relays on any other
        # board (RuntimeProfileRegistry.stockRelayIdentityIssue).
        "own_board_only": hardware.get("relay_count") is not None
        or bool(hardware.get("relay_gpio_control")),
        "yaml": document,
    }


def _stock() -> list[dict[str, Any]]:
    # Only accelerate packaged files. Restored stock revisions also use "stock".
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    documents = SUPPLIED_PROFILES.values()
    return [_profile(document, "stock", loader=loader) for document in documents]


@dataclass(frozen=True)
class CatalogMutation:
    """The catalogue floor contributed by one dispatched mutation."""

    epoch: int
    minimum_revision: int


@dataclass
class _CatalogMutations:
    """Keep active attempts separate from already unresolved panel changes."""

    active: int = 0
    epoch: int = 0
    unresolved_floor: int | None = None
    prepared: dict[int, int] = dataclass_field(default_factory=dict)

    def floor(self, *, without: int | None = None) -> int | None:
        contributions = [
            floor for epoch, floor in self.prepared.items() if epoch != without
        ]
        if self.unresolved_floor is not None:
            contributions.append(self.unresolved_floor)
        return max(contributions, default=None)


@dataclass
class _CatalogReads:
    active: set[int] = dataclass_field(default_factory=set)
    unresolved: bool = False


def _catalog_shown(catalog: Any) -> Any:
    """What the Profiles tab shows of a panel catalogue, without its prose."""
    if not isinstance(catalog, dict):
        return None
    activation = catalog.get("activation")
    active = catalog.get("active")
    return (
        catalog.get("catalog_revision"),
        active.get("ref") if isinstance(active, dict) else None,
        activation.get("state") if isinstance(activation, dict) else None,
        catalog.get("selection"),
    )


def _custom_ref_keys(*records: Any) -> set[str]:
    """Find exact custom revision keys in stored panel records."""
    keys = set()
    pending = list(records)
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            profile_id, revision = value.get("id"), value.get("revision")
            if isinstance(profile_id, str) and isinstance(revision, str):
                keys.add(f"custom:{profile_id}:{revision}")
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return keys


def _complete_catalog(catalog: dict[str, Any]) -> bool:
    """Require every dependency field before accepting evidence of absence."""
    activation = catalog.get("activation")
    if (
        not {"active", "rollback_ref"} <= catalog.keys()
        or not isinstance(activation, dict)
        or not {"previous", "desired"} <= activation.keys()
    ):
        return False
    try:
        snapshot, _ = _migration_catalog(catalog)
    except ValueError:
        return False
    # Native read and quota errors can omit on-disk revisions from inventory.
    return all(issue["severity"] != "error" for issue in snapshot["issues"])


def _observed_catalog_keys(catalog: dict[str, Any], *references: Any) -> set[str]:
    """Keep valid positive dependencies even from a partial catalogue."""
    profiles = catalog.get("profiles")
    activation = catalog.get("activation")
    records = [catalog.get("selection"), catalog.get("active")]
    if isinstance(profiles, list):
        records.extend(profiles[:256])
    if isinstance(activation, dict):
        records.extend((activation.get("previous"), activation.get("desired")))
    refs = (record.get("ref") for record in records if isinstance(record, dict))
    keys = set()
    for ref in (*refs, catalog.get("rollback_ref"), *references):
        try:
            profile_id, revision = _migration_ref(ref)
        except ValueError:
            continue
        keys.add(f"custom:{profile_id}:{revision}")
    return keys


def _healthy_bundled_ref(catalog: dict[str, Any]) -> dict[str, Any] | None:
    activation = catalog.get("activation")
    active = catalog.get("active")
    if (
        isinstance(activation, dict)
        and activation.get("state") == "active"
        and isinstance(active, dict)
        and active.get("origin") == "bundled"
        and active.get("compatible") is True
        and isinstance(ref := active.get("ref"), dict)
        and any(
            p.get("ref") == ref
            and p.get("origin") == "bundled"
            and p.get("compatible") is True
            for p in catalog.get("profiles", [])
        )
    ):
        return ref
    return None


def _dotted(version: Any) -> tuple[int, ...] | None:
    if not isinstance(version, str) or not version:
        return None
    parts = version.split(".")
    if not all(part.isdigit() for part in parts):
        return None
    return tuple(int(part) for part in parts)


def _runs_newer(catalog: dict[str, Any], supplied: dict[str, Any] | None) -> bool:
    """The panel's healthy bundled revision is newer than the supplied copy.

    An app update can bundle a newer revision than Panel Assistant supplies, and
    implicit following must not replace it with the older one. Versions that are
    not plain dotted numbers never count as newer, so following still applies.
    """
    active = catalog.get("active")
    if supplied is None or not isinstance(active, dict):
        return False
    running = _dotted(active.get("content_version"))
    offered = _dotted(supplied.get("content_version"))
    return running is not None and offered is not None and running > offered


def _validate_prior_intent(token: Any, sequence: int) -> None:
    if (
        not isinstance(token, dict)
        or not isinstance(token.get("intent_id"), str)
        or re.fullmatch(r"[a-f0-9]{64}", token["intent_id"]) is None
        or type(token.get("sequence")) is not int
        or not 1 <= token["sequence"] <= sequence
        or (
            "activation_generation" in token
            and (
                type(token["activation_generation"]) is not int
                or token["activation_generation"] < 0
            )
        )
    ):
        raise ValueError("Invalid prior profile intent.")
    _migration_ref(token.get("ref"))


def _matches_receipt(receipt: dict[str, Any], token: dict[str, Any] | None) -> bool:
    return token is not None and all(
        receipt.get(key) == token[key] for key in _INTENT_RECEIPT_FIELDS
    )


def _crash_safe(stored: dict[str, Any] | None, latest: dict[str, Any]) -> bool:
    """Whether the stored library lacks nothing but progress from the latest one.

    A stored rejection or rollback stops its intent from being sent again, so
    leaving one is written. A stored "applied" stops nothing.
    """
    if stored is None:
        return False
    before, after = stored.get("managed", {}), latest["managed"]
    if {**stored, "managed": {**before, "intents": None}} != {
        **latest,
        "managed": {**after, "intents": None},
    }:
        return False
    old, new = before.get("intents", {}), after["intents"]
    return old.keys() == new.keys() and all(
        old[entry_id] == intent
        or (
            intent["state"] in _PROGRESS
            and old[entry_id]["state"] in _PROGRESS | {"applied"}
            and {**old[entry_id], "state": None, "result": None}
            == {**intent, "state": None, "result": None}
        )
        for entry_id, intent in new.items()
    )


def _activation_generation(catalog: dict[str, Any]) -> int | None:
    activation = catalog.get("activation")
    generation = activation.get("generation") if isinstance(activation, dict) else None
    return generation if type(generation) is int and generation >= 0 else None


def _owned_pin_ref(
    catalog: dict[str, Any],
    receipt: dict[str, Any],
    current: dict[str, Any] | None,
    released: dict[str, Any] | None,
    applied: dict[str, Any] | None,
) -> dict[str, Any] | None:
    activation = catalog.get("activation")
    if not isinstance(activation, dict):
        return None
    active = catalog.get("active")
    generation = applied.get("activation_generation") if applied is not None else None
    observed_generation = _activation_generation(catalog)
    same_generation = generation is not None and observed_generation == generation
    state = receipt.get("state")
    if state in {"rejected", "rolled_back"}:
        # A failed successor may replace the old receipt. It owns the rollback
        # only if no intervening native activation changed the prior selection.
        rolled_back = (
            _matches_receipt(receipt, released)
            and receipt.get("error") == "activation-rolled-back"
            and generation is not None
            and observed_generation == generation + 1
            and activation.get("state") == "rolled_back"
        )
        rejected = (
            released is not None
            and receipt.get("intent_id") == released["intent_id"]
            and receipt.get("sequence") == released["sequence"]
            and receipt.get("ref") in (None, released["ref"])
            and same_generation
            and activation.get("state") in {"active", "rolled_back"}
        )
        if (
            not (rejected if state == "rejected" else rolled_back)
            or applied is None
            or not isinstance(active, dict)
            or active.get("ref") != applied["ref"]
        ):
            return None
        ref = applied["ref"]
    elif state in {"pending", "applying", "applied"} and any(
        _matches_receipt(receipt, token) for token in (current, released, applied)
    ):
        ref = receipt["ref"]
        if state == "applied" and (
            activation.get("state") != "active"
            or not isinstance(active, dict)
            or active.get("ref") != ref
            or (
                _matches_receipt(receipt, applied)
                and generation is not None
                and not same_generation
            )
        ):
            return None
    else:
        return None
    return ref if catalog.get("selection") == {"mode": "pinned", "ref": ref} else None


class ProfileLibrary:
    """Keep exact YAML revisions; publish changes only after durable storage."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.store: Store[dict[str, Any]] = Store(
            hass,
            1,
            f"{DOMAIN}.device_profiles",
            atomic_writes=True,
            serialize_in_event_loop=False,
        )
        self._catalog_evidence_store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.device_profiles.catalog_evidence", atomic_writes=True
        )
        self._catalog_evidence: dict[str, dict[str, Any]] = {
            "pending": {},
            "observations": {},
        }
        self._catalog_evidence_load_error = False
        self._catalog_reads: dict[tuple[str, str], _CatalogReads] = {}
        self._catalog_read_sequence = 0
        self._catalog_read_pending: dict[str, Any] = {}
        self._deleting = False
        self._catalog_requests = 0
        self._catalog_mutations: dict[tuple[str, str], _CatalogMutations] = {}
        self.generation = 0
        self._stock: list[dict[str, Any]] = []
        self._custom: list[dict[str, Any]] = []
        self._retained: list[dict[str, Any]] = []
        self._recovery: list[dict[str, Any]] = []
        self._assignments: list[dict[str, str]] = []
        self._migrations: dict[str, Any] = {}
        self._lock = asyncio.Lock()
        self._load_error = False
        # The document last read back from the store; None once that is unknown.
        self._stored: dict[str, Any] | None = None
        self._installation = uuid.uuid4().hex
        self._heads: dict[str, str] = {}
        self._members: dict[str, str] = {}
        self._effective: dict[str, dict[str, Any]] = {}
        self._intents: dict[str, dict[str, Any]] = {}
        self._catalogs: dict[str, dict[str, Any]] = {}
        self._catalog_observations: dict[str, dict[str, Any]] = {}
        self._catalog_uncertain: dict[str, dict[str, Any]] = {}
        self._catalog_observations_dirty = False
        self._deferred_clears: dict[str, dict[str, Any]] = {}
        self._sequence = 0
        self._listeners: list[Callable[[], None]] = []

    async def async_load(self) -> None:
        """Load supplied profiles and saved revisions."""
        self._stock = await self.hass.async_add_executor_job(_stock)
        existed = await self.hass.async_add_executor_job(Path(self.store.path).exists)
        try:
            saved = await self.store.async_load()
        except HomeAssistantError:
            self._load_error = True
            _LOGGER.exception("Saved profile library could not be read")
            return
        if saved is None:
            # Store preserves corrupt JSON separately and returns None. Do not
            # mistake that recovery case for a newly created empty library.
            self._load_error = existed
            return
        try:
            generation = saved["generation"]
            if type(generation) is not int or generation < 0:
                raise ValueError("Invalid library generation")
            documents = saved["profiles"]
            if not isinstance(documents, list):
                raise ValueError("Invalid saved profiles")
            profiles = [_profile(document, "custom") for document in documents]
            retained = [
                _profile(document, "stock") for document in saved.get("retained", [])
            ]
            recovery = saved.get("recovery", [])
            assignments = saved.get("assignments", [])
            migrations = saved.get("migrations", {})
            self._validate_state(profiles, retained, recovery, assignments, migrations)
            managed = saved.get("managed", {})
            if not isinstance(managed, dict):
                raise ValueError("Invalid managed profile state.")
            installation = managed.get("installation", self._installation)
            heads = deepcopy(managed.get("heads", {}))
            members = deepcopy(managed.get("members", {}))
            effective = deepcopy(managed.get("effective", {}))
            intents = deepcopy(managed.get("intents", {}))
            catalogs = deepcopy(managed.get("catalogs", {}))
            observations = deepcopy(managed.get("catalog_observations", {}))
            uncertain = deepcopy(managed.get("catalog_uncertain", {}))
            self._validate_catalog_pending(uncertain)
            read_pending = deepcopy(managed.get("catalog_read_pending", {}))
            self._validate_catalog_pending(read_pending)
            deferred_clears = deepcopy(managed.get("deferred_clears", {}))
            sequence = managed.get("sequence", 0)
            if "sequence" not in managed and isinstance(intents, dict):
                # Existing libraries predate the durable high-water mark.
                sequence = max(
                    (
                        intent.get("sequence", 0)
                        for intent in intents.values()
                        if isinstance(intent, dict)
                    ),
                    default=0,
                )
            assignments = deepcopy(assignments)
            if "managed" not in saved:
                for profile in profiles:
                    key = profile["key"]
                    logical = hashlib.sha256(key.encode()).hexdigest()
                    members[key] = logical
                    heads[logical] = key
                for assignment in assignments:
                    assignment["profile_id"] = members.get(
                        assignment["key"],
                        f"stock:{assignment['key'].split(':')[1]}",
                    )
            self._validate_managed(
                heads,
                members,
                intents,
                catalogs,
                profiles,
                retained,
                installation=installation,
                effective=effective,
                assignments=assignments,
                sequence=sequence,
                deferred_clears=deferred_clears,
            )
            self._validate_catalog_observations(observations)
            self._custom, self._retained, self._recovery = profiles, retained, recovery
            self._assignments, self._migrations = assignments, migrations
            self._installation = installation
            self._heads, self._members, self._effective = heads, members, effective
            self._intents, self._catalogs = intents, catalogs
            self._catalog_observations = observations
            self._catalog_uncertain = uncertain
            self._catalog_read_pending = read_pending
            self._sequence = sequence
            self._deferred_clears = deferred_clears
            self.generation = generation
            self._stored = saved
        except ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError:
            self._load_error = True
            _LOGGER.error("Saved profile library is invalid; refusing to overwrite it")
            return
        if self._custom:
            await self._async_load_catalog_evidence()

    async def _async_load_catalog_evidence(self) -> None:
        store = self._catalog_evidence_store
        existed = await self.hass.async_add_executor_job(Path(store.path).exists)
        try:
            saved = await store.async_load()
            if saved is None and not existed:
                return
            if not isinstance(saved, dict):
                raise ValueError("Invalid profile catalogue evidence.")
            pending, observations = saved["pending"], saved["observations"]
            self._validate_catalog_pending(pending)
            self._validate_catalog_observations(observations)
            if any(
                seen is None
                for observation in observations.values()
                for seen in observation["keys"].values()
            ):
                raise ValueError("Invalid fallback profile catalogue revision.")
        except HomeAssistantError, OSError, TypeError, KeyError, ValueError:
            self._catalog_evidence_load_error = True
            _LOGGER.exception("Saved profile catalogue evidence could not be read")
            return
        self._catalog_evidence = saved

        for entry in self.hass.config_entries.async_entries(DOMAIN):
            entry_id = entry.entry_id
            fallback = observations.get(entry_id)
            did = _panel_did(entry)
            if fallback is None or did != fallback["did"]:
                continue
            previous = self._catalog_observations.get(entry_id)
            old_revision, complete, keys = self._observation_base(
                fallback["did"], previous, self._catalogs.get(entry_id, {})
            )
            merged = keys.copy()
            for key, seen in fallback["keys"].items():
                if key in self._members and (complete is None or seen >= complete):
                    merged[key] = max(merged.get(key) or 0, seen)
            if merged != keys:
                self._catalog_observations[entry_id] = {
                    "did": did,
                    "revision": max(old_revision, fallback["revision"]),
                    "complete_revision": complete,
                    "keys": merged,
                }
                self._catalog_observations_dirty = True

    async def _async_finish_storage[T](self, operation: Coroutine[Any, Any, T]) -> T:
        """Let an admitted storage operation finish after its caller disconnects."""

        async def finish() -> tuple[T | None, Exception | None]:
            try:
                return await operation, None
            except Exception as error:
                return None, error

        result, error = await asyncio.shield(self.hass.async_create_task(finish()))
        if error is not None:
            raise error
        return cast(T, result)

    @staticmethod
    async def _async_save_verified(
        store: Store[dict[str, Any]], saved: dict[str, Any], *, durable: bool = False
    ) -> dict[str, Any]:
        """Save and return the store's own copy of what it now holds."""
        # Core can expose its queued data on readback before writing it to disk.
        if durable and store.hass.is_stopping:
            raise HomeAssistantError(messages.SHUTTING_DOWN)
        # Core 2027.1 raises a failed write, possibly after the rename: the
        # readback, not the error, decides whether the profiles were saved.
        with suppress(WriteError):
            await store.async_save(saved)
        stored = await store.async_load()
        if stored is None or stored != saved:
            raise HomeAssistantError(messages.LIBRARY_NOT_SAVED)
        return stored

    @staticmethod
    def _validate_state(
        custom: list[dict[str, Any]],
        retained: list[dict[str, Any]],
        recovery: list[dict[str, Any]],
        assignments: list[dict[str, str]],
        migrations: dict[str, Any],
    ) -> None:
        if (
            not isinstance(recovery, list)
            or not isinstance(assignments, list)
            or not isinstance(migrations, dict)
        ):
            raise ValueError("Invalid profile management state.")
        recovery_identities = set()
        for document in recovery:
            data = document["yaml"].encode("utf-8")
            ref = document["ref"]
            identity = _migration_ref(ref)
            if identity in recovery_identities:
                raise ValueError("Duplicate recovery revision.")
            recovery_identities.add(identity)
            if (
                not data
                or len(data) > MAX_DOCUMENT_BYTES
                or hashlib.sha256(data).hexdigest() != ref["revision"]
            ):
                raise ValueError("Invalid recovery revision bytes.")
            if not isinstance(ref["id"], str) or _ID.fullmatch(ref["id"]) is None:
                raise ValueError("Invalid recovery profile id.")
        keys = {p["key"] for p in (*custom, *retained)}
        identities: set[tuple[str, str]] = set()
        for assignment in assignments:
            scope, target = assignment["scope"], assignment["target"]
            if (
                scope not in {"panel", "type"}
                or not isinstance(target, str)
                or not target
                or len(target) > 128
                or assignment["key"] not in keys
            ):
                raise ValueError("Invalid or missing assigned revision.")
            if (scope, target) in identities:
                raise ValueError("Duplicate profile assignment.")
            identities.add((scope, target))
        if (
            len(assignments) > 256
            or len(migrations) > 64
            or len(json.dumps(migrations).encode()) > 4 * 1024 * 1024
        ):
            raise ValueError("Profile management metadata limit reached.")
        for entry_id, receipt in migrations.items():
            if (
                not isinstance(entry_id, str)
                or not entry_id
                or len(entry_id) > 128
                or not isinstance(receipt, dict)
            ):
                raise ValueError("Invalid migration receipt.")
            snapshot, _ = _migration_catalog(receipt["snapshot"])
            if snapshot.get("entry_id") != entry_id:
                raise ValueError("Migration receipt belongs to another panel.")
            saved_keys = receipt["keys"]
            raw_refs = receipt["recovery_refs"]
            retained_local = receipt["retained_local"]
            if (
                not isinstance(saved_keys, list)
                or any(
                    not isinstance(key, str) or key not in keys for key in saved_keys
                )
                or len(saved_keys) != len(set(saved_keys))
                or not isinstance(raw_refs, list)
                or not isinstance(retained_local, list)
                or any(not isinstance(item, dict) for item in retained_local)
                or type(receipt["complete"]) is not bool
            ):
                raise ValueError("Invalid migration retention metadata.")
            raw_identities = [_migration_ref(ref) for ref in raw_refs]
            if (
                len(raw_identities) != len(set(raw_identities))
                or not set(raw_identities) <= recovery_identities
                or (receipt["complete"] and (raw_refs or retained_local))
            ):
                raise ValueError("Missing or inconsistent migration recovery data.")

    @staticmethod
    def _validate_catalog_pending(pending: Any) -> None:
        if not isinstance(pending, dict) or any(
            not isinstance(entry, str)
            or not isinstance(marker, dict)
            or not isinstance(marker.get("did"), str)
            or type(marker.get("minimum_revision")) is not int
            or marker["minimum_revision"] < 0
            for entry, marker in pending.items()
        ):
            raise ValueError("Invalid pending profile catalogue state.")

    @staticmethod
    def _validate_catalog_observations(observations: Any) -> None:
        if not isinstance(observations, dict):
            raise ValueError("Invalid profile catalogue observations.")
        for entry_id, observation in observations.items():
            if (
                not isinstance(entry_id, str)
                or not isinstance(observation, dict)
                or not isinstance(observation.get("did"), str)
                or type(observation.get("revision")) is not int
                or observation["revision"] < 0
            ):
                raise ValueError("Invalid profile catalogue observation.")
            revision = observation["revision"]
            complete_revision = observation.get("complete_revision")
            if complete_revision is not None and (
                type(complete_revision) is not int
                or not 0 <= complete_revision <= revision
            ):
                raise ValueError("Invalid complete profile catalogue revision.")
            keys = observation.get("keys")
            if isinstance(keys, list):
                # Old snapshots only knew the latest revision across all keys.
                keys = observation["keys"] = dict.fromkeys(keys, revision)
            if not isinstance(keys, dict):
                raise ValueError("Invalid observed profile revisions.")
            for key, last_seen in keys.items():
                if (
                    not isinstance(key, str)
                    or not key.startswith("custom:")
                    or (
                        last_seen is not None
                        and (
                            type(last_seen) is not int or not 0 <= last_seen <= revision
                        )
                    )
                ):
                    raise ValueError("Invalid observed profile revision.")
                _, profile_id, digest = key.split(":")
                _migration_ref({"id": profile_id, "revision": digest})

    def _expected(self, expected_generation: int) -> None:
        if self._load_error:
            raise ValueError(
                "The saved library could not be read; restore it before saving."
            )
        if (
            type(expected_generation) is not int
            or expected_generation != self.generation
        ):
            raise ProfileConflict(
                "The library changed. Refresh it before saving again."
            )

    async def _commit(
        self,
        custom: list[dict[str, Any]],
        retained: list[dict[str, Any]],
        recovery: list[dict[str, Any]],
        assignments: list[dict[str, str]],
        migrations: dict[str, Any],
        *,
        heads: dict[str, str] | None = None,
        members: dict[str, str] | None = None,
        effective: dict[str, dict[str, Any]] | None = None,
        intents: dict[str, dict[str, Any]] | None = None,
        catalogs: dict[str, dict[str, Any]] | None = None,
        catalog_observations: dict[str, dict[str, Any]] | None = None,
        catalog_uncertain: dict[str, dict[str, Any]] | None = None,
        catalog_read_pending: dict[str, Any] | None = None,
        cleared_assignment: tuple[str, str] | None = None,
        resolve_entry: str | None = None,
        recovered_pin: dict[str, Any] | None = None,
        type_revision: str | None = None,
        require_durable: bool = False,
        advance: bool = True,
        notify: bool = True,
    ) -> None:
        self._validate_state(custom, retained, recovery, assignments, migrations)
        shown = self.view()
        observed = {entry: _catalog_shown(c) for entry, c in self._catalogs.items()}
        heads = deepcopy(self._heads if heads is None else heads)
        members = deepcopy(self._members if members is None else members)
        effective = deepcopy(self._effective if effective is None else effective)
        intents = deepcopy(self._intents if intents is None else intents)
        catalogs = deepcopy(self._catalogs if catalogs is None else catalogs)
        deferred_clears = {
            entry: proof
            for entry, proof in self._deferred_clears.items()
            if entry in catalogs
        }
        # Keep one durable high-water mark even after all assignments/intents
        # disappear. Native sequences are monotonic per panel and allow gaps.
        sequence = max(
            (self._sequence, *(intent["sequence"] for intent in intents.values()))
        )
        cleared_prefix = (
            ":".join((*cleared_assignment, "")) if cleared_assignment else ""
        )
        # The desired revision and every known follower change in the same write.
        affected = set()
        record_catalog = (
            catalog_observations is not None or catalog_uncertain is not None
        )
        if catalog_uncertain is None:
            catalog_uncertain = self._catalog_uncertain
        if catalog_read_pending is None:
            catalog_read_pending = self._catalog_read_pending
            if custom and not self._custom:
                catalog_read_pending = {
                    entry_id: self._new_read_marker(entry_id, did)
                    for (entry_id, did), reads in self._catalog_reads.items()
                    if reads.active
                }
        if catalog_observations is None:
            catalog_observations = self._catalog_observations
            affected = (
                set(catalogs)
                | set(intents)
                | {a["target"] for a in assignments if a["scope"] == "panel"}
            )
        for entry_id in affected:
            previous = intents.get(entry_id, {})
            catalog = catalogs.get(entry_id, {})
            restore_pin = recovered_pin if entry_id == resolve_entry else None
            released = bool(
                cleared_prefix
                and previous.get("identity", "").startswith(cleared_prefix)
            )
            retired = (
                (
                    previous.get("dispatched_intent")
                    or {key: previous[key] for key in _INTENT_RECEIPT_FIELDS}
                )
                if released
                else previous.get("released_intent")
            )
            desired = self._resolve(
                entry_id,
                catalog,
                assignments,
                heads,
                members,
                custom,
                retained,
                released=released or restore_pin is not None,
                type_revision=type_revision if entry_id == resolve_entry else None,
            )
            if (
                previous.get("source") == "supplied"
                and entry_id != resolve_entry
                and desired.get("source") in {None, "supplied"}
            ):
                # Only a fresh native observation may replace an implicit
                # follower's token. It may be the proof needed to recover a
                # native commit that happened before HA saved its receipt.
                continue
            if desired["state"] != "assigned":
                if retired is not None and entry_id in catalogs:
                    deferred_clears[entry_id] = {
                        "released_intent": retired,
                        "applied_intent": previous.get("applied_intent"),
                    }
                elif entry_id == resolve_entry and catalog.get("selection") == {
                    "mode": "auto"
                }:
                    deferred_clears.pop(entry_id, None)
                intents.pop(entry_id, None)
                continue
            deferred_clears.pop(entry_id, None)
            profile = desired["profile"]
            if desired["assignment"]["scope"] == "supplied" and not any(
                p["key"] == profile["key"] for p in retained
            ):
                # A future integration supplies different bytes. Keep this
                # exact revision so its durable intent remains loadable then.
                retained = [*retained, deepcopy(profile)]
            identity = ":".join(
                (
                    desired["assignment"]["scope"],
                    desired["assignment"]["target"],
                    profile["profile_id"],
                    profile["key"],
                )
            )
            if previous.get("identity") != identity:
                sequence += 1
                token = hashlib.sha256(
                    f"{self._installation}:{entry_id}:{sequence}:{identity}:{uuid.uuid4().hex}".encode()
                ).hexdigest()
                intents[entry_id] = {
                    "assignment_id": f"{self._installation}:{entry_id}",
                    "intent_id": token,
                    "sequence": sequence,
                    "identity": identity,
                    "key": profile["key"],
                    "profile_id": profile["profile_id"],
                    "ref": profile["ref"],
                    "state": "pending",
                    "source": desired["assignment"]["scope"],
                    "desired_ref": profile["ref"],
                    "applied_ref": previous.get("applied_ref"),
                    **(
                        {
                            "supplied_pin_ref": deepcopy(previous["supplied_pin_ref"]),
                            "supplied_pin_generation": previous.get(
                                "supplied_pin_generation"
                            ),
                        }
                        if desired["assignment"]["scope"] == "supplied"
                        and previous.get("source") == "supplied"
                        and previous.get("supplied_pin_ref") is not None
                        else {}
                    ),
                }
                if retired is not None and desired["source"] == "supplied":
                    # The panel may commit the explicit apply before HA can
                    # observe it. Keep that token across desired revisions.
                    intents[entry_id]["released_intent"] = retired
                if dispatched := previous.get("dispatched_intent"):
                    intents[entry_id]["dispatched_intent"] = dispatched
                applied = previous.get("applied_intent")
                if applied is None and previous.get("state") == "applied":
                    applied = {key: previous[key] for key in _INTENT_RECEIPT_FIELDS}
                if applied is not None:
                    intents[entry_id]["applied_intent"] = applied
            if restore_pin is not None and desired["source"] == "supplied":
                intents[entry_id].update(
                    supplied_pin_ref=deepcopy(restore_pin),
                    supplied_pin_generation=_activation_generation(catalog),
                )
            # Older pinned catalogues omit the result of native Auto.
            # Keep the verified type so overlapping matches can return to it.
            if (
                catalog.get("selection") == {"mode": "auto"}
                and (active_ref := _healthy_bundled_ref(catalog)) is not None
            ):
                supplied_type = active_ref.get("id")
            else:
                supplied_type = previous.get("supplied_type")
            if supplied_type is not None:
                intents[entry_id]["supplied_type"] = supplied_type
            if desired.get("supplied_pin_ref") is not None and (
                intents[entry_id].get("supplied_pin_ref") is None
                or desired["supplied_pin_ref"] == profile["ref"]
            ):
                intents[entry_id].update(
                    supplied_pin_ref=deepcopy(desired["supplied_pin_ref"]),
                    supplied_pin_generation=_activation_generation(catalog),
                )
        # A fresh read can resolve a follower even with identical panel bytes.
        # Compare after resolution, including any newly retained supplied YAML.
        if (
            resolve_entry is not None
            and not self._catalog_observations_dirty
            and catalogs == self._catalogs
            and intents == self._intents
            and retained == self._retained
            and deferred_clears == self._deferred_clears
        ):
            return
        self._validate_state(custom, retained, recovery, assignments, migrations)
        self._validate_managed(
            heads,
            members,
            intents,
            catalogs,
            custom,
            retained,
            installation=self._installation,
            effective=effective,
            assignments=assignments,
            sequence=sequence,
            deferred_clears=deferred_clears,
        )
        generation = self.generation + int(advance)
        saved = {
            "generation": generation,
            "profiles": [p["yaml"] for p in custom],
            "retained": [p["yaml"] for p in retained],
            "recovery": recovery,
            "assignments": assignments,
            "migrations": migrations,
            "managed": {
                "installation": self._installation,
                "heads": heads,
                "members": members,
                "effective": effective,
                "intents": intents,
                "catalogs": catalogs,
                "catalog_observations": catalog_observations,
                "catalog_uncertain": catalog_uncertain if custom else {},
                "catalog_read_pending": catalog_read_pending if custom else {},
                "deferred_clears": deferred_clears,
                "sequence": sequence,
            },
        }
        durable = require_durable or record_catalog
        # A save that needs the disk is still refused while Core is stopping.
        if (durable and self.hass.is_stopping) or not _crash_safe(self._stored, saved):
            self._stored = None  # A failed write can still have reached the disk.
            self._stored = await self._async_save_verified(
                self.store, saved, durable=durable
            )
        self._custom, self._retained, self._recovery = custom, retained, recovery
        self._assignments, self._migrations = assignments, migrations
        self._heads, self._members, self._effective = heads, members, effective
        self._intents, self._catalogs = intents, catalogs
        self._catalog_observations = catalog_observations
        self._catalog_uncertain = catalog_uncertain
        self._catalog_read_pending = catalog_read_pending if custom else {}
        self._catalog_observations_dirty = False
        self._deferred_clears = deferred_clears
        self._sequence = sequence
        self.generation = generation
        # A panel catalogue read here (the convergence worker's) that shows a
        # change a pushed list has not announced moves that panel's revision,
        # so an open Profiles tab reads it again: a managed apply can settle
        # after its answer, within the same session.
        for entry, catalog in catalogs.items():
            if entry in observed and observed[entry] != _catalog_shown(catalog):
                async_get_sessions(self.hass).catalog_changed(entry)
        # A commit that changes what the Profiles tab shows is news to it; the
        # worker's bookkeeping commits that change nothing send nothing.
        if self.view() != shown:
            async_sidebar_changed(self.hass, "profiles")
        if notify:
            for listener in tuple(self._listeners):
                try:
                    listener()
                except Exception:  # a committed edit cannot be undone by a listener
                    _LOGGER.exception("Profile library change listener failed")

    def async_listen(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Observe committed changes; callbacks schedule work without awaiting it."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def _validate_managed(
        self,
        heads: dict[str, str],
        members: dict[str, str],
        intents: dict[str, dict[str, Any]],
        catalogs: dict[str, dict[str, Any]],
        custom: list[dict[str, Any]],
        retained: list[dict[str, Any]],
        *,
        installation: str,
        effective: dict[str, dict[str, Any]],
        assignments: list[dict[str, str]],
        sequence: int,
        deferred_clears: dict[str, dict[str, Any]],
    ) -> None:
        profiles = {p["key"]: p for p in (*custom, *retained, *self._stock)}
        keys = set(profiles)
        custom_keys = {p["key"] for p in custom}
        mappings = (heads, members, effective, intents, catalogs, deferred_clears)
        if any(not isinstance(value, dict) for value in mappings):
            raise ValueError("Invalid managed profile state.")
        if (
            not isinstance(installation, str)
            or re.fullmatch(r"[a-f0-9]{32}", installation) is None
            or type(sequence) is not int
            or not 0 <= sequence <= 2**53 - 1
            or any(
                not isinstance(logical, str)
                or not logical
                or len(logical) > 128
                or not isinstance(key, str)
                or key not in custom_keys
                for logical, key in heads.items()
            )
            or any(
                not isinstance(key, str)
                or key not in custom_keys
                or not isinstance(logical, str)
                or logical not in heads
                for key, logical in members.items()
            )
            or set(members) != custom_keys
            or any(members[head] != logical for logical, head in heads.items())
            or any(key not in custom_keys for key in effective)
            or len(catalogs) > 64
            or len(intents) > 64
            or len(
                json.dumps(
                    {
                        "intents": intents,
                        "catalogs": catalogs,
                    }
                ).encode()
            )
            > 4 * 1024 * 1024
        ):
            raise ValueError("Invalid managed profile state or metadata limit.")
        for value in effective.values():
            if (
                not isinstance(value, dict)
                or set(value) != {"version", "sha256"}
                or type(value["version"]) is not int
                or value["version"] != 1
                or not isinstance(value["sha256"], str)
                or re.fullmatch(r"[a-f0-9]{64}", value["sha256"]) is None
            ):
                raise ValueError("Invalid effective profile comparison.")
        for assignment in assignments:
            logical = assignment.get("profile_id")
            if logical is not None and (
                not isinstance(logical, str)
                or (
                    logical not in heads
                    and logical != f"stock:{profiles[assignment['key']]['ref']['id']}"
                )
            ):
                raise ValueError("Invalid assigned logical profile.")
        for entry_id, catalog in catalogs.items():
            if (
                not isinstance(entry_id, str)
                or not entry_id
                or len(entry_id) > 128
                or not isinstance(catalog, dict)
                or not isinstance(catalog.get("profiles"), list)
                or len(catalog["profiles"]) > 256
                or len(json.dumps(catalog).encode()) > 512 * 1024
            ):
                raise ValueError("Invalid cached profile catalogue.")
            for summary in catalog["profiles"]:
                if (
                    not isinstance(summary, dict)
                    or summary.get("origin") not in {"bundled", "imported"}
                    or type(summary.get("compatible")) is not bool
                    or (
                        "matches_this_device" in summary
                        and type(summary["matches_this_device"]) is not bool
                    )
                ):
                    raise ValueError("Invalid cached profile summary.")
                _migration_ref(summary.get("ref"))
        for entry_id, proof in deferred_clears.items():
            if (
                entry_id not in catalogs
                or entry_id in intents
                or not isinstance(proof, dict)
                or set(proof) != {"released_intent", "applied_intent"}
            ):
                raise ValueError("Invalid deferred profile clear.")
            _validate_prior_intent(proof["released_intent"], sequence)
            if proof["applied_intent"] is not None:
                _validate_prior_intent(proof["applied_intent"], sequence)
        states = {
            "pending",
            "offline",
            "unsupported",
            "applying",
            "applied",
            "current",
            "rejected",
            "rolled_back",
            "error",
        }
        for entry_id, intent in intents.items():
            if (
                not isinstance(entry_id, str)
                or not entry_id
                or len(entry_id) > 128
                or not isinstance(intent, dict)
                or intent.get("key") not in keys
                or type(intent.get("sequence")) is not int
                or not 1 <= intent["sequence"] <= 2**53 - 1
                or intent["sequence"] > sequence
                or not isinstance(intent.get("intent_id"), str)
                or re.fullmatch(r"[a-f0-9]{64}", intent.get("intent_id", "")) is None
                or intent.get("assignment_id") != f"{installation}:{entry_id}"
                or not isinstance(intent.get("identity"), str)
                or not intent["identity"]
                or len(intent["identity"]) > 1024
                or not isinstance(intent.get("profile_id"), str)
                or (
                    intent["profile_id"] not in heads
                    and intent["profile_id"]
                    != f"stock:{profiles[intent['key']]['ref']['id']}"
                )
                or intent.get("ref") != profiles[intent["key"]]["ref"]
                or intent.get("desired_ref") != intent["ref"]
                or intent.get("state") not in states
            ):
                raise ValueError("Invalid managed profile intent.")
            if intent.get("applied_ref") is not None:
                _migration_ref(intent["applied_ref"])
            if intent.get("source") not in {None, "supplied", "type", "panel"}:
                raise ValueError("Invalid profile following source.")
            if (supplied_type := intent.get("supplied_type")) is not None and (
                not isinstance(supplied_type, str)
                or _ID.fullmatch(supplied_type) is None
            ):
                raise ValueError("Invalid previously resolved supplied type.")
            if intent.get("supplied_pin_ref") is not None:
                _migration_ref(intent["supplied_pin_ref"])
                if intent.get("source") != "supplied":
                    raise ValueError("Invalid supplied profile ownership.")
            pin_generation = intent.get("supplied_pin_generation")
            if pin_generation is not None and (
                type(pin_generation) is not int
                or pin_generation < 0
                or intent.get("supplied_pin_ref") is None
            ):
                raise ValueError("Invalid supplied profile activation generation.")
            for field in ("released_intent", "applied_intent", "dispatched_intent"):
                token = intent.get(field)
                if token is None:
                    continue
                _validate_prior_intent(token, intent["sequence"])
                if field == "released_intent" and (
                    intent.get("source") != "supplied"
                    or token["sequence"] == intent["sequence"]
                ):
                    raise ValueError("Invalid prior profile intent.")
            result = intent.get("result")
            if result is None and intent["state"] != "pending":
                raise ValueError("Missing managed profile result.")
            if result is not None and (
                not isinstance(result, dict)
                or result.get("state") != intent["state"]
                or result.get("desired_ref") != intent["ref"]
                or result.get("applied_ref") != intent.get("applied_ref")
                or ("sequence" in result and result["sequence"] != intent["sequence"])
            ):
                raise ValueError("Invalid managed profile result.")
            if intent["state"] == "applied":
                receipt = result.get("receipt") if result is not None else None
                if (
                    not isinstance(receipt, dict)
                    or receipt.get("assignment_id") != intent["assignment_id"]
                    or receipt.get("intent_id") != intent["intent_id"]
                    or receipt.get("sequence") != intent["sequence"]
                    or receipt.get("ref") != intent["ref"]
                    or receipt.get("state") != "applied"
                    or intent.get("applied_ref") != intent["ref"]
                ):
                    raise ValueError("Invalid healthy profile receipt.")

    def discovery_documents(self) -> list[dict[str, Any]]:
        """Current supplied and custom heads, excluding history and recovery."""
        keys = set(self._heads.values())
        return deepcopy([*self._stock, *(p for p in self._custom if p["key"] in keys)])

    def get(self, key: str) -> dict[str, Any]:
        """Read one exact revision, including its unmodified YAML."""
        for profile in (*self._stock, *self._custom, *self._retained):
            if profile["key"] == key:
                return self._describe(profile, self._delete_protected_keys())
        raise ValueError(messages.VERSION_GONE)

    def _catalog_custody_panels(self) -> dict[str, ConfigEntry | None]:
        """Find configured panels and removed entries with retained snapshots."""
        panels: dict[str, ConfigEntry | None] = {
            entry.entry_id: entry
            for entry in self.hass.config_entries.async_entries(DOMAIN)
        }
        if (backups := async_get_panel_backups(self.hass)) is not None:
            panels.update(
                (entry_id, None)
                for entry_id in backups.panels()
                if entry_id not in panels and backups.snapshots(entry_id)
            )
        return panels

    @staticmethod
    def _catalog_matches_panel(
        entry: ConfigEntry | None, evidence: dict[str, Any]
    ) -> bool:

        # The backup index retains the original config entry ID.
        return entry is None or _panel_did(entry) == evidence["did"]

    def _delete_protected_keys(self) -> set[str]:
        """Keep stored recovery evidence and the head of any retained history."""
        protected = {a["key"] for a in self._assignments} | self._effective.keys()
        panels = self._catalog_custody_panels()
        if self._has_catalog_uncertainty(panels):
            protected.update(profile["key"] for profile in self._custom)
        protected.update(
            self._heads[logical]
            for key, logical in self._members.items()
            if key != self._heads[logical]
        )
        protected.update(intent["key"] for intent in self._intents.values())
        for migration in self._migrations.values():
            protected.update(migration["keys"])
        protected.update(
            _custom_ref_keys(
                self._intents,
                self._deferred_clears,
                self._migrations,
                self._recovery,
            )
        )
        for entry_id, entry in panels.items():
            observation = self._catalog_observations.get(entry_id)
            if observation is not None:
                protected.update(observation["keys"])
            else:
                protected.update(_custom_ref_keys(self._catalogs.get(entry_id)))
            fallback = self._catalog_evidence["observations"].get(entry_id)
            if fallback is None or not self._catalog_matches_panel(entry, fallback):
                continue
            complete = (
                observation.get("complete_revision")
                if observation is not None and observation["did"] == fallback["did"]
                else None
            )
            protected.update(
                key
                for key, seen in fallback["keys"].items()
                if complete is None or seen >= complete
            )
        return protected

    def _central_only(self) -> bool:
        """An edit can discard its former head only with no evidence of panel use."""
        if (
            self.hass.config_entries.async_entries(DOMAIN)
            or self._assignments
            or self._migrations
            or self._recovery
            or self._effective
            or self._intents
            or self._catalogs
            or self._catalog_observations
            or self._deferred_clears
            or self._sequence
        ):
            return False
        backups = async_get_panel_backups(self.hass)
        return backups is None or not any(
            backups.snapshots(entry_id) for entry_id in backups.panels()
        )

    def _describe(
        self, profile: dict[str, Any], delete_protected: set[str]
    ) -> dict[str, Any]:
        logical = self._members.get(profile["key"], f"stock:{profile['ref']['id']}")
        return {
            **deepcopy(profile),
            "profile_id": logical,
            "is_head": self._heads.get(logical, profile["key"]) == profile["key"],
            "can_delete": (
                not self._load_error
                and profile["source"] == "custom"
                and profile["key"] not in delete_protected
            ),
            "follower_count": sum(
                i.get("profile_id") == logical
                and (profile["source"] == "custom" or i["key"] == profile["key"])
                for i in self._intents.values()
            ),
            **(
                {"effective_configuration": deepcopy(self._effective[profile["key"]])}
                if profile["key"] in self._effective
                else {}
            ),
        }

    def recovery(self, ref: dict[str, str]) -> dict[str, Any]:
        """Export retained opaque recovery bytes without making them assignable."""
        for document in self._recovery:
            if document["ref"] == ref:
                return deepcopy(document)
        raise ValueError("No such recovery revision.")

    def view(self) -> dict[str, Any]:
        """List revisions and known panels without requiring a panel connection."""
        delete_protected = self._delete_protected_keys()
        return {
            "generation": self.generation,
            "writable": not self._load_error,
            "storage_status": "unreadable" if self._load_error else "ready",
            "stored_yaml_bytes": sum(
                len(profile["yaml"].encode("utf-8"))
                for profile in (*self._custom, *self._retained, *self._recovery)
            ),
            "profiles": [
                {
                    key: deepcopy(value)
                    for key, value in self._describe(profile, delete_protected).items()
                    if key != "yaml"
                }
                for profile in {
                    p["key"]: p for p in (*self._retained, *self._stock, *self._custom)
                }.values()
            ],
            "assignments": deepcopy(self._assignments),
            "migrations": deepcopy(self._migrations),
            "recovery": [
                {
                    "ref": deepcopy(p["ref"]),
                    "origin": p.get("origin"),
                    "reason": p.get("reason"),
                }
                for p in self._recovery
            ],
            "panels": [
                {
                    "entry_id": entry.entry_id,
                    "title": panel_display_name(self.hass, entry),
                    "online": live_ui_session(self.hass, entry.entry_id) is not None,
                    "convergence": self.convergence(entry.entry_id),
                    "default": self._default(entry.entry_id),
                }
                for entry in attached_panels(self.hass)
            ],
        }

    async def async_save(
        self, document: str, expected_generation: int, edit_key: str | None = None
    ) -> dict[str, Any]:
        """Create an immutable revision under a library-generation compare and swap."""
        profile = _profile(document, "custom")
        # Panels refuse ".." ids; check new saves only so stored ids stay loadable.
        if ".." in profile["ref"]["id"]:
            raise ValueError("A profile id cannot contain two dots in a row.")
        async with self._lock:
            self._expected(expected_generation)
            heads, members = deepcopy(self._heads), deepcopy(self._members)
            assignments = deepcopy(self._assignments)
            if edit_key is not None:
                original = self.get(edit_key)
                if original["source"] != "custom":
                    raise ValueError(
                        "Supplied profiles are read-only; save a custom copy."
                    )
                logical = original["profile_id"]
                if heads.get(logical) != edit_key:
                    raise ProfileConflict(
                        "This profile was edited. Refresh before saving."
                    )
                if profile["key"] in members and members[profile["key"]] != logical:
                    raise ValueError(messages.IN_ANOTHER_PROFILE)
                for assignment in assignments:
                    if (
                        assignment.get(
                            "profile_id", self._members.get(assignment["key"])
                        )
                        == logical
                    ):
                        assignment.update(key=profile["key"], profile_id=logical)
            else:
                # Importing/copying exact historical bytes cannot roll a shared
                # logical profile back. Only an explicit edit advances its head.
                if profile["key"] in members:
                    return {
                        "profile": self.get(profile["key"]),
                        "generation": self.generation,
                    }
                logical = members.get(profile["key"], uuid.uuid4().hex)
            if heads.get(logical) == profile["key"] and any(
                old["key"] == profile["key"] for old in self._custom
            ):
                return {
                    "profile": self.get(profile["key"]),
                    "generation": self.generation,
                }
            heads[logical] = profile["key"]
            members[profile["key"]] = logical
            updated = [*self._custom]
            if not any(old["key"] == profile["key"] for old in updated):
                updated.append(profile)
            if edit_key is not None and self._central_only():
                updated = [old for old in updated if old["key"] != edit_key]
                del members[edit_key]
            await self._commit(
                updated,
                self._retained,
                self._recovery,
                assignments,
                self._migrations,
                heads=heads,
                members=members,
            )
            return {"profile": self.get(profile["key"]), "generation": self.generation}

    async def async_assign(
        self, scope: str, target: str, key: str | None, expected_generation: int
    ) -> dict[str, Any]:
        """Persist desired bytes without sending a panel command or selecting them."""
        async with self._lock:
            self._expected(expected_generation)
            retained = list(self._retained)
            assignments = [
                a
                for a in self._assignments
                if (a["scope"], a["target"]) != (scope, target)
            ]
            if scope not in {"panel", "type"} or not target or len(target) > 128:
                raise ValueError("Choose a panel or supplied profile type.")
            if scope == "panel" and not any(
                e.entry_id == target
                for e in self.hass.config_entries.async_entries(DOMAIN)
            ):
                raise ValueError("No such panel.")
            if scope == "type" and target not in {
                p["ref"]["id"] for p in (*self._stock, *self._retained)
            }:
                raise ValueError("No such supplied profile type.")
            if key is not None:
                profile = self.get(key)
                logical = profile["profile_id"]
                key = self._heads.get(logical, key)
                profile = self.get(key)
                if profile["source"] == "stock" and not any(
                    p["key"] == key for p in retained
                ):
                    retained.append(profile)
                assignments.append(
                    {
                        "scope": scope,
                        "target": target,
                        "key": key,
                        "profile_id": logical,
                    }
                )
            if assignments != self._assignments:
                await self._commit(
                    self._custom,
                    retained,
                    self._recovery,
                    assignments,
                    self._migrations,
                    cleared_assignment=(scope, target) if key is None else None,
                )
            return self.view()

    def _default(self, entry_id: str) -> dict[str, Any] | None:
        """What the panel would follow with no panel override (cached catalogue).

        The Profiles tab names this beside a panel's choice, so it shows the
        resolver's outcome rather than guessing from type matches.
        """
        catalog = self._catalogs.get(entry_id)
        if not catalog:
            return None
        others = [
            a
            for a in self._assignments
            if not (a["scope"] == "panel" and a["target"] == entry_id)
        ]
        try:
            resolved = self._resolve(
                entry_id,
                catalog,
                others,
                self._heads,
                self._members,
                self._custom,
                self._retained,
                released=len(others) != len(self._assignments),
            )
        except KeyError, StopIteration:
            return None
        if resolved.get("state") != "assigned":
            return {"state": resolved.get("state")}
        return {
            "state": "assigned",
            "scope": resolved["assignment"]["scope"],
            "target": resolved["assignment"]["target"],
            "key": resolved["profile"]["key"],
        }

    def desired(self, entry_id: str, catalog: dict[str, Any]) -> dict[str, Any]:
        """Resolve panel overrides; ambiguous type matches remain unresolved."""
        result = self._resolve(
            entry_id,
            catalog,
            self._assignments,
            self._heads,
            self._members,
            self._custom,
            self._retained,
        )
        result["convergence"] = self.convergence(entry_id)
        return result

    def _resolve(
        self,
        entry_id: str,
        catalog: dict[str, Any],
        assignments: list[dict[str, str]],
        heads: dict[str, str],
        members: dict[str, str],
        custom: list[dict[str, Any]],
        retained: list[dict[str, Any]],
        *,
        released: bool = False,
        type_revision: str | None = None,
    ) -> dict[str, Any]:
        overrides = [
            a for a in assignments if a["scope"] == "panel" and a["target"] == entry_id
        ]
        types = {
            p["ref"]["id"]
            for p in catalog.get("profiles", [])
            if p.get("origin") == "bundled"
            and p.get("compatible") is True
            and p.get("matches_this_device") is True
        }
        if not types and any(
            p.get("origin") == "bundled"
            and p.get("compatible") is True
            and p.get("ref", {}).get("id") == "generic"
            for p in catalog.get("profiles", [])
        ):
            types = {"generic"}
        candidates = overrides or [
            a for a in assignments if a["scope"] == "type" and a["target"] in types
        ]
        if not overrides and candidates and len(types) > 1:
            return {
                "state": "ambiguous",
                "types": sorted(types),
                "candidates": [],
                "type_assignment_conflict": True,
            }
        if not candidates and types and catalog.get("automatic_ref", {}) is not None:
            previous = self._intents.get(entry_id, {})
            selection = catalog.get("selection", {})
            pin_generation = previous.get("supplied_pin_generation")
            managed_pin = (
                previous.get("source") == "supplied"
                and (
                    pin_generation is None
                    or pin_generation == _activation_generation(catalog)
                )
                and previous.get("supplied_pin_ref") is not None
                and selection == {"mode": "pinned", "ref": previous["supplied_pin_ref"]}
            )
            # Native selection already resolves overlapping family/model
            # matchers. Reuse that choice only for implicit supplied following;
            # the health, provenance and selection checks below still apply.
            active_ref = _healthy_bundled_ref(catalog)
            active_type = active_ref.get("id") if active_ref is not None else None
            automatic_ref = catalog.get("automatic_ref")
            automatic_type = (
                automatic_ref.get("id") if isinstance(automatic_ref, dict) else None
            )
            native_automatic = (
                isinstance(automatic_type, str)
                and (automatic_type in types or automatic_type == "generic")
                and any(
                    p.get("ref") == automatic_ref
                    and p.get("origin") == "bundled"
                    and p.get("compatible") is True
                    for p in catalog.get("profiles", [])
                )
            )
            profile_type: str | None
            if native_automatic:
                profile_type = automatic_type
            elif len(types) == 1:
                profile_type = next(iter(types))
            elif selection == {"mode": "auto"}:
                profile_type = active_type
            elif (
                released
                or previous.get("released_intent") is not None
                or entry_id in self._deferred_clears
            ):
                # The active pin can itself be the cleared override. Only
                # independently observed Auto identifies the default here.
                profile_type = previous.get("supplied_type")
            elif managed_pin:
                profile_type = previous["ref"]["id"]
            else:
                profile_type = active_type
            supplied = next(
                (
                    p
                    for p in self._stock
                    if p["ref"]["id"] == profile_type
                    and (profile_type in types or native_automatic)
                ),
                None,
            )
            current_stock_pin = (
                supplied is not None
                and selection == {"mode": "pinned", "ref": supplied["ref"]}
                and active_ref == supplied["ref"]
            )
            native_auto = (
                (selection == {"mode": "auto"} or current_stock_pin)
                and active_type == profile_type
                and not _runs_newer(catalog, supplied)
            )
            if supplied is not None and (native_auto or managed_pin or released):
                return {
                    "state": "assigned",
                    "source": "supplied",
                    **(
                        {"supplied_pin_ref": deepcopy(selection["ref"])}
                        if current_stock_pin or managed_pin
                        else {}
                    ),
                    "assignment": {
                        "scope": "supplied",
                        "target": profile_type,
                        "key": supplied["key"],
                        "profile_id": f"stock:{profile_type}",
                    },
                    "profile": {
                        **deepcopy(supplied),
                        "profile_id": f"stock:{profile_type}",
                    },
                }
        if not candidates and len(types) > 1:
            return {"state": "ambiguous", "types": sorted(types), "candidates": []}
        if len(candidates) != 1:
            return {
                "state": "ambiguous" if candidates else "unassigned",
                "candidates": deepcopy(candidates),
            }
        assignment = candidates[0]
        logical = assignment.get("profile_id", members.get(assignment["key"]))
        key = heads.get(logical, assignment["key"]) if logical else assignment["key"]
        previous = self._intents.get(entry_id, {})
        if (
            assignment["scope"] == "type"
            and key.startswith("stock:")
            and assignment in self._assignments
            and previous.get("identity", "").startswith(f"type:{assignment['target']}:")
            and previous.get("profile_id") == logical
        ):
            # A type choice is shared, but each panel takes its new built-in
            # revision when its own app updates. A new choice always wins.
            key = type_revision or previous["key"]
        profile = next(p for p in (*custom, *retained, *self._stock) if p["key"] == key)
        return {
            "state": "assigned",
            "source": assignment["scope"],
            "assignment": deepcopy(assignment),
            "profile": {
                **deepcopy(profile),
                "profile_id": logical or f"stock:{profile['ref']['id']}",
            },
        }

    def convergence(self, entry_id: str) -> dict[str, Any]:
        """Expose desired versus last independently confirmed healthy state."""
        intent = self._intents.get(entry_id)
        if intent is None:
            return {
                "state": "unassigned",
                "source": None,
                "desired_ref": None,
                "applied_ref": None,
            }
        result = deepcopy(intent.get("result", {}))
        return {
            "state": intent["state"],
            "source": intent.get("source", intent["identity"].split(":", 1)[0]),
            "desired_ref": deepcopy(intent["ref"]),
            "applied_ref": deepcopy(intent.get("applied_ref")),
            **result,
        }

    def _head_profile(self, assignment: dict[str, str]) -> dict[str, Any] | None:
        logical = assignment.get("profile_id", self._members.get(assignment["key"]))
        key = (
            self._heads.get(logical, assignment["key"])
            if logical
            else assignment["key"]
        )
        return next(
            (
                p
                for p in (*self._custom, *self._retained, *self._stock)
                if p["key"] == key
            ),
            None,
        )

    def active_yaml_for_entry(
        self,
        entry_id: str | None,
        profile_id: str | None = None,
    ) -> str | None:
        """Return YAML only for the panel's confirmed, current active revision.

        Unlike ``yaml_for_entry``, pending panel/type assignments and intents
        are never consulted, and cached catalog entries behind newer recorded
        observations or with pending uncertainty/mutations are rejected:
        releasing a device admin must reflect what is confirmed running on the
        panel now, never stale or unproven state.
        """
        if self._load_error or self._catalog_evidence_load_error:
            return None
        if entry_id and (
            entry_id in self._catalog_uncertain
            or entry_id in self._catalog_read_pending
            or entry_id in self._catalog_evidence["pending"]
            or any(
                eid == entry_id and (state.active > 0 or bool(state.prepared))
                for (eid, _), state in self._catalog_mutations.items()
            )
        ):
            return None
        catalog = self._catalogs.get(entry_id) if entry_id else None
        observation = self._catalog_observations.get(entry_id) if entry_id else None
        if isinstance(observation, dict):
            obs_rev = observation.get("revision")
            cached_rev = (
                catalog.get("catalog_revision") if isinstance(catalog, dict) else None
            )
            if type(obs_rev) is int and (
                type(cached_rev) is not int or cached_rev < obs_rev
            ):
                return None
        if isinstance(catalog, dict):
            activation = catalog.get("activation")
            if isinstance(activation, dict) and activation.get("state") == "applying":
                return None
            active = catalog.get("active")
            active_ref = active.get("ref") if isinstance(active, dict) else None
            if isinstance(active_ref, dict):
                if profile_id is not None and active_ref.get("id") != profile_id:
                    return None
                matched = next(
                    (
                        p
                        for p in (*self._custom, *self._retained, *self._stock)
                        if p["ref"] == active_ref
                    ),
                    None,
                )
                return str(matched["yaml"]) if matched is not None else None
            return None
        if profile_id:
            if any(
                p["ref"]["id"] == profile_id for p in (*self._custom, *self._retained)
            ):
                return None
            for profile in self._stock:
                if profile["ref"]["id"] == profile_id:
                    return str(profile["yaml"])
        return None

    def yaml_for_entry(
        self,
        entry_id: str | None,
        profile_id: str | None,
        *,
        catalog: dict[str, Any] | None = None,
    ) -> str | None:
        """Return the YAML of a panel's active resolved profile revision, if stored."""
        effective_catalog = (
            catalog
            if catalog is not None
            else (self._catalogs.get(entry_id) if entry_id else None)
        )
        if effective_catalog is not None:
            try:
                resolved = self._resolve(
                    entry_id or "",
                    effective_catalog,
                    self._assignments,
                    self._heads,
                    self._members,
                    self._custom,
                    self._retained,
                )
            except KeyError, StopIteration:
                resolved = {}
            if resolved.get("state") == "assigned" and isinstance(
                resolved.get("profile"), dict
            ):
                return str(resolved["profile"]["yaml"])
            active = effective_catalog.get("active")
            active_ref = active.get("ref") if isinstance(active, dict) else None
            if isinstance(active_ref, dict):
                matched = next(
                    (
                        p
                        for p in (*self._custom, *self._retained, *self._stock)
                        if p["ref"] == active_ref
                    ),
                    None,
                )
                if matched is not None:
                    return str(matched["yaml"])
        if entry_id:
            for assignment in self._assignments:
                if (
                    assignment.get("scope") == "panel"
                    and assignment.get("target") == entry_id
                    and (profile := self._head_profile(assignment)) is not None
                ):
                    return str(profile["yaml"])
        if profile_id:
            for assignment in self._assignments:
                if (
                    assignment.get("scope") == "type"
                    and assignment.get("target") == profile_id
                    and (profile := self._head_profile(assignment)) is not None
                ):
                    return str(profile["yaml"])
            active_type_matches = [
                profile
                for assignment in self._assignments
                if assignment.get("scope") == "type"
                and (profile := self._head_profile(assignment)) is not None
                and profile["ref"]["id"] == profile_id
            ]
            if len(active_type_matches) == 1:
                return str(active_type_matches[0]["yaml"])
        if (
            entry_id
            and isinstance((intent := self._intents.get(entry_id)), dict)
            and isinstance((intent_yaml := intent.get("yaml")), str)
        ):
            return intent_yaml
        if profile_id:
            for profile in self._stock:
                if profile["ref"]["id"] == profile_id:
                    return str(profile["yaml"])
            head_keys = set(self._heads.values())
            custom_matches = [
                profile
                for profile in (*self._custom, *self._retained)
                if profile["key"] in head_keys and profile["ref"]["id"] == profile_id
            ]
            if len(custom_matches) == 1:
                return str(custom_matches[0]["yaml"])
        return None

    def _has_catalog_uncertainty(self, panels: dict[str, ConfigEntry | None]) -> bool:
        if self._catalog_evidence_load_error:
            return True
        markers = (
            self._catalog_uncertain,
            self._catalog_read_pending,
            self._catalog_evidence["pending"],
        )
        return any(
            self._catalog_matches_panel(entry, pending[entry_id])
            for entry_id, entry in panels.items()
            for pending in markers
            if entry_id in pending
        )

    def begin_catalog_request(
        self, session: PanelSession, *, mutation: bool
    ) -> int | None:
        """Reserve a request and identify inventory sent between mutations."""
        if self._deleting:
            raise ProfileConflict(
                "A profile revision is being removed. Refresh and retry."
            )
        self._catalog_requests += 1
        identity = (session.entry_id, session.did)
        state = self._catalog_mutations.get(identity)
        if not mutation:
            return 0 if state is None else None if state.active else state.epoch
        if state is None:
            state = self._catalog_mutations[identity] = _CatalogMutations()
        state.active += 1
        state.epoch += 1
        return state.epoch

    def end_catalog_request(
        self,
        session: PanelSession,
        *,
        mutation: bool,
        mutation_epoch: int | None,
        read_preparation: int | None = None,
    ) -> None:
        """Release a request when its authenticated evidence is settled."""
        assert self._catalog_requests > 0
        self._catalog_requests -= 1
        if mutation:
            assert mutation_epoch is not None
            state = self._catalog_mutations[(session.entry_id, session.did)]
            state.active -= 1
            if (floor := state.prepared.pop(mutation_epoch, None)) is not None:
                # Without a definitive no-change receipt, the on-disk floor
                # still applies after the request has finished.
                state.unresolved_floor = max(state.unresolved_floor or 0, floor)
        if read_preparation is not None:
            reads = self._catalog_reads[(session.entry_id, session.did)]
            if read_preparation in reads.active:
                reads.active.remove(read_preparation)
                reads.unresolved = True

    async def _async_commit_catalog_evidence(
        self, pending: dict[str, Any], observations: dict[str, Any]
    ) -> None:
        evidence = {"pending": pending, "observations": observations}
        if evidence != self._catalog_evidence:
            try:
                await self._async_save_verified(
                    self._catalog_evidence_store, evidence, durable=True
                )
            except (HomeAssistantError, OSError) as err:
                raise HomeAssistantError(messages.RECORDS_NOT_SAVED) from err
            self._catalog_evidence = evidence

    async def async_prepare_catalog_read(self, session: PanelSession) -> int:
        """Reserve panel custody before an evidence-bearing request can run."""
        entry_id = session.entry_id
        async with self._lock:
            if (
                self._load_error
                or self._catalog_evidence_load_error
                or self.hass.is_stopping
            ):
                raise HomeAssistantError(messages.RECORDS_UNAVAILABLE)
            if async_get_sessions(self.hass).get(entry_id) is not session:
                raise HomeAssistantError(
                    "The panel catalogue changed. Refresh and retry."
                )
            pending = self._catalog_evidence["pending"]
            existing = self._read_marker(session)
            reads = self._catalog_reads.setdefault(
                (entry_id, session.did), _CatalogReads()
            )
            if self._custom and existing is None:
                await self._async_commit_catalog_evidence(
                    {**pending, entry_id: self._new_read_marker(entry_id, session.did)},
                    self._catalog_evidence["observations"],
                )
            if not reads.active:
                reads.unresolved = existing is not None
            self._catalog_read_sequence += 1
            reads.active.add(self._catalog_read_sequence)
            return self._catalog_read_sequence

    def _new_read_marker(self, entry_id: str, did: str) -> dict[str, Any]:
        revision, _, _ = self._observation_base(
            did,
            self._catalog_observations.get(entry_id),
            self._catalogs.get(entry_id, {}),
        )
        return {"did": did, "minimum_revision": revision + 1}

    def _read_marker(self, session: PanelSession) -> dict[str, Any] | None:
        markers = (
            pending[session.entry_id]
            for pending in (
                self._catalog_read_pending,
                self._catalog_evidence["pending"],
            )
            if pending.get(session.entry_id, {}).get("did") == session.did
        )
        return max(markers, key=lambda marker: marker["minimum_revision"], default=None)

    async def async_finish_catalog_read(
        self, session: PanelSession, preparation: int | None
    ) -> None:
        """Retire a verified read while preserving earlier uncertainty."""
        if preparation is not None:
            async with self._lock:
                await self._async_settle_catalog_read(session, preparation)

    async def _async_settle_catalog_read(
        self,
        session: PanelSession,
        preparation: int,
        *,
        complete_revision: int | None = None,
        positive: dict[str, int] | None = None,
    ) -> None:
        entry_id = session.entry_id
        reads = self._catalog_reads[(entry_id, session.did)]
        if preparation not in reads.active:
            return
        marker = self._read_marker(session)
        resolved = not reads.unresolved or (
            complete_revision is not None
            and marker is not None
            and complete_revision >= marker["minimum_revision"]
        )
        pending = self._catalog_evidence["pending"]
        observations = self._catalog_evidence["observations"]
        prior = observations.get(entry_id, {})
        if positive:
            keys = (
                prior.get("keys", {}).copy() if prior.get("did") == session.did else {}
            )
            for key, seen in positive.items():
                keys[key] = max(keys.get(key, 0), seen)
            observations = {
                **observations,
                entry_id: {
                    "did": session.did,
                    "revision": max(keys.values()),
                    "keys": keys,
                },
            }
        elif complete_revision is not None and prior.get("did") == session.did:
            keys = {
                key: seen
                for key, seen in prior["keys"].items()
                if seen >= complete_revision
            }
            if keys != prior["keys"]:
                observations = observations.copy()
                if keys:
                    observations[entry_id] = {**prior, "keys": keys}
                else:
                    observations.pop(entry_id)
        settled = resolved and reads.active == {preparation}
        if settled and pending.get(entry_id, {}).get("did") == session.did:
            pending = pending.copy()
            pending.pop(entry_id)
        await self._async_commit_catalog_evidence(pending, observations)
        primary = self._catalog_read_pending
        if (
            settled
            and primary.get(entry_id, {}).get("did") == session.did
            and not positive
        ):
            primary = primary.copy()
            primary.pop(entry_id)
            await self._commit(
                self._custom,
                self._retained,
                self._recovery,
                self._assignments,
                self._migrations,
                catalog_read_pending=primary,
                require_durable=True,
                advance=False,
                notify=False,
            )
        reads.active.remove(preparation)
        if settled:
            reads.unresolved = False

    def _catalog_with_floor(
        self, session: PanelSession, floor: int | None
    ) -> dict[str, dict[str, Any]]:
        entry_id = session.entry_id
        uncertain = self._catalog_uncertain
        previous = uncertain.get(entry_id, {})
        marker = {"did": session.did, "minimum_revision": floor}
        if marker == previous or (floor is None and previous.get("did") != session.did):
            return uncertain
        uncertain = uncertain.copy()
        if floor is None:
            uncertain.pop(entry_id)
        else:
            uncertain[entry_id] = marker
        return uncertain

    async def _async_commit_catalog_floor(
        self, uncertain: dict[str, dict[str, Any]]
    ) -> None:
        if uncertain is self._catalog_uncertain:
            return
        if not self._custom:
            # The first Save will carry this marker if custom YAML is added.
            self._catalog_uncertain = uncertain
            return
        await self._commit(
            self._custom,
            self._retained,
            self._recovery,
            self._assignments,
            self._migrations,
            catalog_observations=self._catalog_observations,
            catalog_uncertain=uncertain,
            advance=False,
            notify=False,
        )

    async def async_prepare_catalog_mutation(
        self,
        session: PanelSession,
        *,
        expected_catalog_revision: Any = None,
        mutation_epoch: int,
    ) -> CatalogMutation:
        """Retain custody until this device supplies a later complete inventory."""
        entry_id = session.entry_id
        async with self._lock:
            if async_get_sessions(self.hass).get(entry_id) is not session:
                raise HomeAssistantError(
                    "The panel catalogue changed. Refresh and retry."
                )
            if self.hass.is_stopping:
                raise HomeAssistantError(messages.SHUTTING_DOWN)
            previous_revision, _, _ = self._observation_base(
                session.did,
                self._catalog_observations.get(entry_id),
                self._catalogs.get(entry_id, {}),
            )
            minimum = previous_revision + 1
            if (
                type(expected_catalog_revision) is int
                and expected_catalog_revision >= 0
            ):
                minimum = max(minimum, expected_catalog_revision + 1)
            state = self._catalog_mutations[(entry_id, session.did)]
            if not state.prepared:
                previous = self._catalog_uncertain.get(entry_id, {})
                state.unresolved_floor = (
                    previous["minimum_revision"]
                    if previous.get("did") == session.did
                    else None
                )
            await self._async_commit_catalog_floor(
                self._catalog_with_floor(session, max(minimum, state.floor() or 0))
            )
            state.prepared[mutation_epoch] = minimum
            return CatalogMutation(mutation_epoch, minimum)

    def _unchanged_catalog_mutation(
        self, session: PanelSession, mutation: CatalogMutation
    ) -> _CatalogMutations | None:
        state = self._catalog_mutations.get((session.entry_id, session.did))
        if (
            state is not None
            and state.prepared.get(mutation.epoch) == mutation.minimum_revision
        ):
            return state
        return None

    async def async_cancel_catalog_mutation(
        self, session: PanelSession, mutation: CatalogMutation | None
    ) -> None:
        """Retire the preparation for work cancelled before native dispatch."""
        if mutation is None:
            return
        async with self._lock:
            if not self._owns_catalog_reply(session):
                return
            if (
                state := self._unchanged_catalog_mutation(session, mutation)
            ) is not None:
                await self._async_commit_catalog_floor(
                    self._catalog_with_floor(
                        session, state.floor(without=mutation.epoch)
                    )
                )
                del state.prepared[mutation.epoch]

    def _owns_catalog_reply(self, session: PanelSession) -> bool:
        """Check that an authenticated reply still belongs to this device entry."""

        entry = self.hass.config_entries.async_get_entry(session.entry_id)
        latest = async_get_sessions(self.hass).latest(session.entry_id)
        return (
            entry is not None
            and entry.domain == DOMAIN
            and _panel_did(entry) == session.did
            and entry.data.get(CONF_TRANSPORT_USER_ID) == session.user_id
            and latest is not None
            and latest.did == session.did
            and latest.user_id == session.user_id
            and (
                (latest is session and session.closed_at is None)
                or session.close_reason in {REASON_CONNECTION_CLOSED, REASON_SUPERSEDED}
            )
        )

    async def async_record_catalog(
        self,
        session: PanelSession,
        catalog: dict[str, Any],
        *,
        allow_release: bool = True,
        references: tuple[Any, ...] = (),
        inventory_epoch: int | None = None,
        unchanged_mutation: CatalogMutation | None = None,
        read_preparation: int | None = None,
    ) -> bool:
        """Persist authenticated deletion evidence without resolving followers."""
        keys = _observed_catalog_keys(catalog, *references)
        complete = allow_release and _complete_catalog(catalog)
        revision = catalog.get("catalog_revision")
        if type(revision) is not int or revision < 0:
            revision = None
        return await self._async_persist_catalog(
            session,
            revision,
            keys,
            complete,
            inventory_epoch,
            unchanged_mutation,
            read_preparation,
        )

    @staticmethod
    def _observation_base(
        did: str,
        previous: dict[str, Any] | None,
        legacy: dict[str, Any],
        *,
        complete: bool = False,
    ) -> tuple[int, int | None, dict[str, int | None]]:
        if previous is None:
            revision = legacy.get("catalog_revision")
            if type(revision) is not int or revision < 0:
                revision = 0
            return (
                revision,
                None,
                dict.fromkeys(_observed_catalog_keys(legacy), revision),
            )
        if previous["did"] == did:
            return (
                previous["revision"],
                previous.get("complete_revision"),
                previous["keys"],
            )
        return 0, None, {} if complete else dict.fromkeys(previous["keys"], 0)

    async def _async_persist_catalog(
        self,
        session: PanelSession,
        revision: int | None,
        keys: set[str],
        complete: bool,
        inventory_epoch: int | None,
        unchanged_mutation: CatalogMutation | None,
        read_preparation: int | None,
    ) -> bool:
        entry_id = session.entry_id
        async with self._lock:
            if not self._owns_catalog_reply(session):
                if read_preparation is not None:
                    # Keep the reservation when this reply cannot settle its owner.
                    raise HomeAssistantError(
                        "The panel catalogue changed. Refresh and retry."
                    )
                return False
            live = async_get_sessions(self.hass).get(entry_id) is session
            state = self._catalog_mutations.get((entry_id, session.did))
            settled_epoch = (
                0 if state is None else None if state.active else state.epoch
            )
            complete = (
                complete
                and live
                and inventory_epoch is not None
                and inventory_epoch == settled_epoch
            )
            if not complete and not keys and unchanged_mutation is None:
                return live
            previous = self._catalog_observations.get(entry_id)
            old_revision, complete_revision, old_keys = self._observation_base(
                session.did,
                previous,
                self._catalogs.get(entry_id, {}),
                complete=complete,
            )
            if self._load_error:
                durable_keys = (
                    old_keys
                    if previous is not None and previous["did"] == session.did
                    else {}
                )
                unverified = {
                    key
                    for key in keys
                    if key not in durable_keys
                    or (
                        revision is not None
                        and ((seen := durable_keys[key]) is None or revision > seen)
                    )
                }
                if unverified and (
                    revision is None
                    or complete_revision is None
                    or revision >= complete_revision
                ):
                    raise HomeAssistantError(
                        "The profile recovery evidence could not be saved."
                    )
                return live
            numbered = revision is not None
            if revision is None:
                revision = old_revision
            if complete_revision is not None and revision < complete_revision:
                # Don't show outdated references that this installation no longer keeps.
                return live and keys <= old_keys.keys()
            positive = old_keys.copy()
            for key in keys:
                if numbered or positive.get(key, 0) is not None:
                    positive[key] = max(positive.get(key) or 0, revision)
            observation = {
                "did": session.did,
                "revision": max(old_revision, revision),
                "complete_revision": revision if complete else complete_revision,
                "keys": (
                    {
                        key: seen
                        for key, seen in positive.items()
                        if seen is None or seen >= revision
                    }
                    if complete
                    else positive
                ),
            }
            uncertain = self._catalog_uncertain
            marker = uncertain.get(entry_id, {})
            if (
                complete
                and marker.get("did") == session.did
                and revision >= max(old_revision, marker["minimum_revision"])
            ):
                uncertain = uncertain.copy()
                uncertain.pop(entry_id)
            retired = None
            if (
                unchanged_mutation is not None
                and (
                    retired := self._unchanged_catalog_mutation(
                        session, unchanged_mutation
                    )
                )
                is not None
            ):
                uncertain = self._catalog_with_floor(
                    session, retired.floor(without=unchanged_mutation.epoch)
                )
            if (
                previous != observation
                or uncertain is not self._catalog_uncertain
                or self._catalog_observations_dirty
            ):
                if (
                    not self._custom
                    and observation == previous
                    and not self._catalog_observations_dirty
                ):
                    self._catalog_uncertain = uncertain
                    if retired is not None and unchanged_mutation is not None:
                        del retired.prepared[unchanged_mutation.epoch]
                    return live
                try:
                    await self._commit(
                        self._custom,
                        self._retained,
                        self._recovery,
                        self._assignments,
                        self._migrations,
                        catalog_observations={
                            **self._catalog_observations,
                            entry_id: observation,
                        },
                        catalog_uncertain=uncertain,
                        advance=False,
                        notify=False,
                    )
                except (HomeAssistantError, OSError) as err:
                    # Keep exact positive evidence in memory. A failed full
                    # inventory cannot prove absence or clear a device marker.
                    if positive != old_keys:
                        if previous is not None and previous["did"] != session.did:
                            positive = {
                                **dict.fromkeys(previous["keys"], 0),
                                **positive,
                            }
                        self._catalog_observations[entry_id] = {
                            **observation,
                            "complete_revision": complete_revision,
                            "keys": positive,
                        }
                        self._catalog_observations_dirty = True
                        async_sidebar_changed(self.hass, "profiles")
                    if read_preparation is not None and (
                        exact := {key: revision for key in keys & self._members.keys()}
                    ):
                        await self._async_settle_catalog_read(
                            session, read_preparation, positive=exact
                        )
                    raise HomeAssistantError(messages.RECORDS_NOT_SAVED) from err
            if retired is not None and unchanged_mutation is not None:
                del retired.prepared[unchanged_mutation.epoch]
            if complete and read_preparation is not None:
                await self._async_settle_catalog_read(
                    session, read_preparation, complete_revision=revision
                )
            return live

    async def async_drop_removed_panels(self) -> None:
        """Discard the choices of panels removed before removal dropped them."""
        kept = {a["target"] for a in self._assignments if a["scope"] == "panel"}
        current = {entry.entry_id for entry in attached_panels(self.hass)}
        for entry_id in (kept | self._intents.keys()) - current:
            try:
                await self.async_remove_panel(entry_id)
            except HomeAssistantError, OSError:
                # Still stored, so the next start tries again.
                _LOGGER.exception("Could not drop a removed panel's profile choice")

    async def async_remove_panel(self, entry_id: str, did: str | None = None) -> None:
        """Discard what is kept for a panel, preserving snapshot dependencies."""

        async with self._lock:
            assignments = [
                a
                for a in self._assignments
                if (a["scope"], a["target"]) != ("panel", entry_id)
            ]
            if self._load_error or (
                entry_id not in self._catalogs
                and entry_id not in self._migrations
                and entry_id not in self._intents
                and assignments == self._assignments
            ):
                return
            intents = self._intents.copy()
            intent = intents.pop(entry_id, {})
            catalogs = self._catalogs.copy()
            migrations = self._migrations.copy()
            catalog = catalogs.pop(entry_id, {})
            migration = migrations.pop(entry_id, {})
            observations = self._catalog_observations.copy()
            backups = async_get_panel_backups(self.hass)
            if backups is not None and backups.snapshots(entry_id):
                # Older libraries have no separate observation. Carry only
                # exact revision references until the last snapshot expires.
                keys = _custom_ref_keys(
                    migration, intent, self._deferred_clears.get(entry_id)
                )
                if entry_id not in observations:
                    keys.update(_custom_ref_keys(catalog))
                keys.update(migration.get("keys", ()))
                if keys:
                    observation = observations.get(
                        entry_id, {"did": did or "", "revision": 0}
                    )
                    observations[entry_id] = {
                        **observation,
                        "keys": {
                            **dict.fromkeys(keys & {p["key"] for p in self._custom}),
                            **observation.get("keys", {}),
                        },
                    }
            else:
                observations.pop(entry_id, None)
            await self._commit(
                self._custom,
                self._retained,
                self._recovery,
                assignments,
                migrations,
                intents=intents,
                catalogs=catalogs,
                catalog_observations=observations,
            )

    async def async_follow_intent(
        self, entry_id: str, catalog: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        """Durably resolve a follower, including offline cached type matching."""
        async with self._lock:
            if self._load_error:
                return None
            catalogs = deepcopy(self._catalogs)
            if catalog is not None:
                catalogs[entry_id] = deepcopy(catalog)
            desired = self._resolve(
                entry_id,
                catalogs.get(entry_id, {}),
                self._assignments,
                self._heads,
                self._members,
                self._custom,
                self._retained,
            )
            if catalog is not None or (
                desired["state"] == "assigned" and entry_id not in self._intents
            ):
                await self._commit(
                    self._custom,
                    self._retained,
                    self._recovery,
                    self._assignments,
                    self._migrations,
                    catalogs=catalogs,
                    resolve_entry=entry_id if catalog is not None else None,
                    advance=False,
                    notify=False,
                )
            intent = self._intents.get(entry_id)
            return (
                {**deepcopy(intent), "yaml": self.get(intent["key"])["yaml"]}
                if intent is not None
                else None
            )

    async def async_follow_recover(
        self, entry_id: str, catalog: dict[str, Any], receipt: dict[str, Any] | None
    ) -> bool | Literal["await_library"]:
        """Reconcile pending dispatches and ownership against native status."""
        async with self._lock:
            current = self._intents.get(entry_id)
            deferred = self._deferred_clears.get(entry_id)
            owner = deferred if deferred is not None else current
            if self._load_error or owner is None or not isinstance(receipt, dict):
                return False

            generation = _activation_generation(catalog)
            state = receipt.get("state")
            dispatched = owner.get("dispatched_intent")
            released = owner.get("released_intent")
            recovered_pin: dict[str, Any] | None = None
            intents = None
            if receipt.get("assignment_id") != f"{self._installation}:{entry_id}":
                pin = owner.get("supplied_pin_ref")
                if (
                    pin is None
                    or state != "applied"
                    or receipt.get("ref") != pin
                    or _owned_pin_ref(catalog, receipt, receipt, None, None) != pin
                ):
                    return False
                # A foreign controller can adopt the exact same pin without
                # incrementing the native activation generation.
                intents = deepcopy(self._intents)
                intents[entry_id].pop("supplied_pin_ref", None)
                intents[entry_id].pop("supplied_pin_generation", None)
            elif state in {"pending", "applying"} and (
                _matches_receipt(receipt, released)
                or (
                    _matches_receipt(receipt, dispatched)
                    and (
                        owner.get("source") == "supplied"
                        or not _matches_receipt(receipt, current)
                    )
                )
            ):
                # Preserve the running pin until native either activates
                # the stock revision or rolls back to the prior pin.
                return True
            elif (
                state == "rolled_back"
                and current is not None
                and current.get("source") == "supplied"
                and _matches_receipt(receipt, current)
                and (
                    running := _owned_pin_ref(
                        catalog,
                        receipt,
                        None,
                        dispatched,
                        {
                            "ref": current.get("supplied_pin_ref"),
                            "activation_generation": current.get(
                                "supplied_pin_generation"
                            ),
                        },
                    )
                )
                is not None
            ):
                # Settle the exact dispatch before generic catalogue resolution
                # can drop the intent at the incremented native generation.
                intents = deepcopy(self._intents)
                intents[entry_id].update(
                    state=state,
                    applied_ref=deepcopy(running),
                    supplied_pin_generation=generation,
                    result={
                        "state": state,
                        "sequence": current["sequence"],
                        "desired_ref": deepcopy(current["ref"]),
                        "applied_ref": deepcopy(running),
                        "receipt": deepcopy(receipt),
                        "error": receipt["error"],
                    },
                )
            elif (
                deferred is None
                and owner.get("source") in {"panel", "type"}
                and owner["key"].startswith("stock:")
                and state == "rolled_back"
                and receipt.get("error") == "activation-superseded"
                and _matches_receipt(receipt, owner)
                and (active := _healthy_bundled_ref(catalog)) is not None
                and active.get("id") == owner["ref"]["id"]
                and active.get("revision")
                and active != owner["ref"]
                and catalog["selection"] == {"mode": "pinned", "ref": active}
            ):
                # An app update moved this panel's chosen built-in profile.
                # Until we have those exact bytes, leave the healthy pin alone.
                stock = next((p for p in self._stock if p["ref"] == active), None)
                assignments = deepcopy(self._assignments)
                retained = {p["key"]: p for p in self._retained}
                type_revision = None
                if stock is None:
                    intents = deepcopy(self._intents)
                    intents[entry_id].update(state="pending", applied_ref=active)
                    intents[entry_id].pop("result", None)
                else:
                    if owner["source"] == "type":
                        type_revision = stock["key"]
                    else:
                        for choice in assignments:
                            if (
                                choice["scope"] == "panel"
                                and choice["target"] == entry_id
                            ):
                                choice["key"] = stock["key"]
                    retained[stock["key"]] = stock
                await self._commit(
                    self._custom,
                    list(retained.values()),
                    self._recovery,
                    assignments,
                    self._migrations,
                    intents=intents,
                    catalogs={**self._catalogs, entry_id: catalog},
                    resolve_entry=entry_id if type_revision is not None else None,
                    type_revision=type_revision,
                    advance=stock is not None,
                    notify=False,
                )
                # A new type match can replace this intent in the same commit.
                if stock is None and _matches_receipt(
                    receipt, self._intents.get(entry_id)
                ):
                    return "await_library"
                return False
            elif deferred is None and owner.get("source") != "supplied":
                # A successor can replace the sole native receipt. Remember
                # the confirmed earlier dispatch before sending that successor.
                if dispatched is None or generation is None:
                    return False
                prior = owner.get("applied_intent")
                if (
                    state == "rolled_back"
                    and prior is not None
                    and _owned_pin_ref(catalog, receipt, None, dispatched, prior)
                    is not None
                ):
                    # The rollback restored the exact proven prior pin at a
                    # new generation. A following rejection can replace this
                    # receipt without changing the pin or generation again.
                    running_intent = prior
                elif (
                    state == "applied"
                    and not _matches_receipt(receipt, current)
                    and _owned_pin_ref(catalog, receipt, dispatched, None, None)
                    is not None
                ):
                    running_intent = dispatched
                else:
                    return False
                confirmed = {**running_intent, "activation_generation": generation}
                if prior == confirmed:
                    return False
                intents = deepcopy(self._intents)
                intents[entry_id]["applied_intent"] = confirmed
            else:
                applied = owner.get("applied_intent") if released is not None else None
                ref = _owned_pin_ref(catalog, receipt, current, released, applied)
                if (
                    ref is None
                    or (released is not None and generation is None)
                    or (
                        owner.get("supplied_pin_ref") == ref
                        and owner.get("supplied_pin_generation") == generation
                    )
                ):
                    return False
                if deferred is not None:
                    desired = self._resolve(
                        entry_id,
                        catalog,
                        self._assignments,
                        self._heads,
                        self._members,
                        self._custom,
                        self._retained,
                        released=True,
                    )
                    if desired.get("source") != "supplied":
                        return False
                    recovered_pin = ref
                else:
                    intents = deepcopy(self._intents)
                    intents[entry_id].update(
                        supplied_pin_ref=deepcopy(ref),
                        supplied_pin_generation=generation,
                    )
                    if state == "applied" and _matches_receipt(receipt, current):
                        intents[entry_id].pop("released_intent", None)

            await self._commit(
                self._custom,
                self._retained,
                self._recovery,
                self._assignments,
                self._migrations,
                intents=intents,
                catalogs=(
                    {**self._catalogs, entry_id: catalog}
                    if recovered_pin is not None
                    else None
                ),
                resolve_entry=entry_id if recovered_pin is not None else None,
                recovered_pin=recovered_pin,
                advance=False,
                notify=False,
            )
            return False

    async def async_follow_sequence(
        self, entry_id: str, intent_id: str, minimum: int
    ) -> dict[str, Any] | None:
        """Advance a restored desired intent beyond the native durable fence."""
        async with self._lock:
            current = self._intents.get(entry_id)
            if current is None or current["intent_id"] != intent_id:
                return None
            if type(minimum) is not int or minimum < 1:
                raise ValueError("Invalid managed sequence.")
            if current["sequence"] < minimum:
                intents = deepcopy(self._intents)
                intents[entry_id]["sequence"] = minimum
                intents[entry_id].pop("result", None)
                intents[entry_id]["state"] = "pending"
                await self._commit(
                    self._custom,
                    self._retained,
                    self._recovery,
                    self._assignments,
                    self._migrations,
                    intents=intents,
                    advance=False,
                    notify=False,
                )
            return {
                **deepcopy(self._intents[entry_id]),
                "yaml": self.get(current["key"])["yaml"],
            }

    async def async_follow_result(
        self, entry_id: str, intent_id: str, result: dict[str, Any]
    ) -> bool:
        """Publish only a result for the still-current desired content."""
        async with self._lock:
            current = self._intents.get(entry_id)
            if current is None or current["intent_id"] != intent_id:
                return False
            if "sequence" in result and result["sequence"] != current["sequence"]:
                return False
            if result.get("state") not in {
                "offline",
                "unsupported",
                "pending",
                "applying",
                "applied",
                "current",
                "rejected",
                "rolled_back",
                "error",
            }:
                raise ValueError("Invalid profile application result.")
            result = dict(result)
            dispatched = (
                {key: current[key] for key in _INTENT_RECEIPT_FIELDS}
                if result.pop("dispatched", False)
                else current.get("dispatched_intent")
            )
            generation = result.pop("activation_generation", None)
            previous_applied = current.get("applied_intent", {})
            if (
                current.get("result") == result
                and dispatched == current.get("dispatched_intent")
                and (
                    generation is None
                    or generation == previous_applied.get("activation_generation")
                )
            ):
                return True
            intents = deepcopy(self._intents)
            intents[entry_id].update(
                result=deepcopy(result),
                state=result["state"],
                applied_ref=deepcopy(result.get("applied_ref")),
            )
            if dispatched is not None:
                intents[entry_id]["dispatched_intent"] = dispatched
            if result["state"] == "applied" or (
                current["state"] == "applied" and "applied_intent" not in current
            ):
                applied = {key: current[key] for key in _INTENT_RECEIPT_FIELDS}
                if generation is not None:
                    applied["activation_generation"] = generation
                elif all(
                    previous_applied.get(key) == value for key, value in applied.items()
                ):
                    applied = previous_applied
                intents[entry_id]["applied_intent"] = applied
            receipt = result.get("receipt")
            if (
                current.get("source") == "supplied"
                and isinstance(receipt, dict)
                and receipt.get("assignment_id") == current["assignment_id"]
                and receipt.get("intent_id") == current["intent_id"]
                and receipt.get("sequence") == current["sequence"]
                and receipt.get("ref") == current["ref"]
                and result["state"] == "applied"
            ):
                intents[entry_id].update(
                    supplied_pin_ref=deepcopy(current["ref"]),
                    supplied_pin_generation=generation,
                )
                intents[entry_id].pop("released_intent", None)
            await self._commit(
                self._custom,
                self._retained,
                self._recovery,
                self._assignments,
                self._migrations,
                intents=intents,
                advance=False,
                notify=False,
            )
            return True

    async def async_delete(self, key: str, expected_generation: int) -> dict[str, Any]:
        """Remove an unreferenced custom revision without changing panel bytes."""
        if self._catalog_requests or self._deleting:
            raise ProfileConflict(
                "A profile operation is in progress. Refresh and retry."
            )
        # Reserve before any await and keep the reservation if the browser disconnects.
        self._deleting = True
        return await self._async_finish_storage(
            self._async_delete(key, expected_generation)
        )

    async def _async_delete(self, key: str, expected_generation: int) -> dict[str, Any]:
        try:
            async with self._lock:
                self._expected(expected_generation)
                profile = self.get(key)
                if profile["source"] != "custom":
                    raise ValueError("Supplied profiles are read-only.")
                if not profile["can_delete"]:
                    raise ValueError(messages.VERSION_KEPT)
                custom = [p for p in self._custom if p["key"] != key]
                members = {k: group for k, group in self._members.items() if k != key}
                heads = {
                    group: head for group, head in self._heads.items() if head != key
                }
                effective = {
                    k: value for k, value in self._effective.items() if k != key
                }
                await self._commit(
                    custom,
                    self._retained,
                    self._recovery,
                    self._assignments,
                    self._migrations,
                    heads=heads,
                    members=members,
                    effective=effective,
                    require_durable=True,
                )
                return self.view()
        finally:
            self._deleting = False

    async def async_migrate(
        self, inventory: dict[str, Any], expected_generation: int
    ) -> dict[str, Any]:
        """Atomically retain exported bytes and source selection metadata."""
        async with self._lock:
            self._expected(expected_generation)
            custom = {p["key"]: p for p in self._custom}
            retained = {p["key"]: p for p in self._retained}
            recovery = {
                (p["ref"]["id"], p["ref"]["revision"]): p for p in self._recovery
            }
            keys = []
            recovery_refs = []
            heads, members = deepcopy(self._heads), deepcopy(self._members)
            effective = deepcopy(self._effective)
            assignments = deepcopy(self._assignments)
            active_ref = inventory["snapshot"].get("active", {})
            active_ref = active_ref.get("ref") if isinstance(active_ref, dict) else None
            for document in inventory["documents"]:
                try:
                    profile = _profile(
                        document["yaml"],
                        "stock" if document["origin"] == "bundled" else "custom",
                    )
                    if profile["ref"] != document["ref"]:
                        raise ValueError(
                            "Document id differs from its stored reference."
                        )
                except (ValueError, TypeError, yaml.YAMLError) as err:
                    recovery[(document["ref"]["id"], document["ref"]["revision"])] = {
                        **document,
                        "reason": str(err),
                    }
                    recovery_refs.append(document["ref"])
                    continue
                (retained if profile["source"] == "stock" else custom)[
                    profile["key"]
                ] = profile
                keys.append(profile["key"])
                fingerprint = document.get("effective_configuration")
                key = profile["key"]
                if profile["source"] == "custom":
                    if fingerprint is not None:
                        if (
                            fingerprint.get("version") != 1
                            or re.fullmatch(
                                r"[a-f0-9]{64}", fingerprint.get("sha256", "")
                            )
                            is None
                        ):
                            raise ValueError("Invalid effective profile comparison.")
                        effective[key] = deepcopy(fingerprint)
                    logical = members.get(key)
                    # A panel can still be running a historical revision after
                    # its former shared head was edited. Preserve its working
                    # settings in a separate group, leaving existing followers
                    # attached to their explicit logical identity.
                    if logical is None or (
                        heads[logical] != key and profile["ref"] == active_ref
                    ):
                        logical = uuid.uuid4().hex
                        members[key] = logical
                        heads[logical] = key
                    if heads[logical] == key and fingerprint is not None:
                        equivalent = next(
                            (
                                group
                                for group, head in heads.items()
                                if group != logical
                                and effective.get(head) == fingerprint
                            ),
                            None,
                        )
                        if equivalent is not None:
                            # Only a proved current head can authorize merging;
                            # historical fingerprints say nothing about edits.
                            for member, group in tuple(members.items()):
                                if group == logical:
                                    members[member] = equivalent
                            for assignment in assignments:
                                if (
                                    assignment.get(
                                        "profile_id",
                                        self._members.get(assignment["key"]),
                                    )
                                    == logical
                                ):
                                    assignment.update(
                                        profile_id=equivalent, key=heads[equivalent]
                                    )
                            del heads[logical]
            migrations = deepcopy(self._migrations)
            snapshot = inventory["snapshot"]
            entry_id = snapshot["entry_id"]
            # Adopt a settled, fully captured custom profile for this panel only.
            # Shared type defaults require an explicit assignment.
            active = snapshot.get("active")
            if (
                inventory["complete"]
                and not recovery_refs
                and active is not None
                and snapshot.get("activation", {}).get("state") == "active"
                and active.get("origin") == "imported"
                and active.get("compatible") is True
            ):
                active_profile = next(
                    (p for p in custom.values() if p["ref"] == active["ref"]), None
                )
                if active_profile is not None and not any(
                    a["scope"] == "panel" and a["target"] == entry_id
                    for a in assignments
                ):
                    logical = members[active_profile["key"]]
                    assignments.append(
                        {
                            "scope": "panel",
                            "target": entry_id,
                            "key": heads[logical],
                            "profile_id": logical,
                        }
                    )
            receipt = {
                "snapshot": snapshot,
                "keys": keys,
                "retained_local": inventory["retained_local"],
                "complete": inventory["complete"] and not recovery_refs,
                "recovery_refs": recovery_refs,
            }
            migrations[entry_id] = receipt
            if (
                migrations != self._migrations
                or len(custom) != len(self._custom)
                or len(retained) != len(self._retained)
                or len(recovery) != len(self._recovery)
                or assignments != self._assignments
                or heads != self._heads
                or effective != self._effective
            ):
                await self._commit(
                    list(custom.values()),
                    list(retained.values()),
                    list(recovery.values()),
                    assignments,
                    migrations,
                    heads=heads,
                    members=members,
                    effective=effective,
                    catalogs={**self._catalogs, entry_id: snapshot},
                )
            return {"generation": self.generation, "migration": deepcopy(receipt)}
