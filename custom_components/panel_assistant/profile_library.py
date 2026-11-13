"""Durable exact profile bytes, assignments and non-destructive migration receipts."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from collections import Counter
from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .device import panel_display_name
from .profile_migration import _catalog as _migration_catalog
from .profile_migration import _ref as _migration_ref
from .ui_relay import live_ui_session

_LOGGER = logging.getLogger(__name__)
DATA_PROFILES = "device_profiles"
MAX_DOCUMENT_BYTES = 128 * 1024
MAX_REVISIONS = 128
MAX_PER_ID = 16
MAX_LIBRARY_BYTES = 4 * 1024 * 1024
_ID = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,126}[a-z0-9])?")


def _profile(document: str, source: str) -> dict[str, Any]:
    """Check storage bounds and YAML structure; panels validate compatibility."""
    data = document.encode("utf-8")
    if not data or len(data) > MAX_DOCUMENT_BYTES:
        raise ValueError("A profile must contain at most 128 KiB of UTF-8 YAML.")
    depth = 0
    for event in yaml.parse(document, Loader=yaml.SafeLoader):
        if isinstance(event, yaml.AliasEvent) or getattr(event, "anchor", None):
            raise ValueError("YAML anchors and aliases are not supported.")
        if isinstance(event, yaml.CollectionStartEvent):
            depth += 1
            if depth > 20:
                raise ValueError("YAML nesting exceeds 20 levels.")
        elif isinstance(event, yaml.CollectionEndEvent):
            depth -= 1
    node = yaml.compose(document, Loader=yaml.SafeLoader)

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
        raise ValueError("A profile must be one YAML mapping.")
    check(node)
    metadata = yaml.safe_load(document)
    profile_id = metadata.get("id")
    if type(metadata.get("schema")) is not int or metadata["schema"] != 2:
        raise ValueError("This library accepts schema 2 profiles.")
    if not isinstance(profile_id, str) or _ID.fullmatch(profile_id) is None:
        raise ValueError(
            "Use a lowercase profile id with letters, digits, dots or dashes."
        )
    for field in ("version", "display_name"):
        value = metadata.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > 256:
            raise ValueError(
                f"The profile needs a {field} string of at most 256 characters."
            )
    revision = hashlib.sha256(data).hexdigest()
    return {
        "key": f"{source}:{profile_id}:{revision}",
        "ref": {"id": profile_id, "revision": revision},
        "display_name": metadata["display_name"],
        "content_version": metadata["version"],
        "source": source,
        "yaml": document,
    }


def _stock() -> list[dict[str, Any]]:
    return [
        _profile(path.read_bytes().decode("utf-8"), "stock")
        for path in sorted(Path(__file__).with_name("device_profiles").glob("*.yaml"))
    ]


class ProfileConflict(ValueError):
    """Another browser saved after this browser read the library."""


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
        self.generation = 0
        self._stock: list[dict[str, Any]] = []
        self._custom: list[dict[str, Any]] = []
        self._retained: list[dict[str, Any]] = []
        self._recovery: list[dict[str, Any]] = []
        self._assignments: list[dict[str, str]] = []
        self._migrations: dict[str, Any] = {}
        self._lock = asyncio.Lock()
        self._load_error = False

    async def async_load(self) -> None:
        """Load supplied profiles and validate saved revisions without rewriting."""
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
            self._custom = profiles
            self._retained = retained
            self._recovery = recovery
            self._assignments = assignments
            self._migrations = migrations
            self.generation = generation
        except ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError:
            self._load_error = True
            _LOGGER.error("Saved profile library is invalid; refusing to overwrite it")

    @classmethod
    def _validate_state(
        cls,
        custom: list[dict[str, Any]],
        retained: list[dict[str, Any]],
        recovery: list[dict[str, Any]],
        assignments: list[dict[str, str]],
        migrations: dict[str, Any],
    ) -> None:
        cls._bounds(custom)
        cls._bounds(retained)
        if (
            not isinstance(recovery, list)
            or not isinstance(assignments, list)
            or not isinstance(migrations, dict)
        ):
            raise ValueError("Invalid profile management state.")
        if len(recovery) + len(custom) > MAX_REVISIONS:
            raise ValueError(
                "The library holds at most 128 custom and recovery revisions."
            )
        byte_count = sum(len(p["yaml"].encode("utf-8")) for p in custom)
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
            byte_count += len(data)
        if byte_count > MAX_LIBRARY_BYTES:
            raise ValueError(
                "The library holds at most 4 MiB of custom and recovery bytes."
            )
        counts = Counter(p["ref"]["id"] for p in (*custom, *recovery))
        if any(count > MAX_PER_ID for count in counts.values()):
            raise ValueError("The library holds at most 16 custom revisions per id.")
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
    ) -> None:
        self._validate_state(custom, retained, recovery, assignments, migrations)
        generation = self.generation + 1
        saved = {
            "generation": generation,
            "profiles": [p["yaml"] for p in custom],
            "retained": [p["yaml"] for p in retained],
            "recovery": recovery,
            "assignments": assignments,
            "migrations": migrations,
        }
        await self.store.async_save(saved)
        if await self.store.async_load() != saved:
            raise HomeAssistantError("The profile library could not be saved.")
        self._custom, self._retained, self._recovery = custom, retained, recovery
        self._assignments, self._migrations = assignments, migrations
        self.generation = generation

    @staticmethod
    def _bounds(profiles: list[dict[str, Any]]) -> None:
        counts = Counter(profile["ref"]["id"] for profile in profiles)
        if (
            len(profiles) > MAX_REVISIONS
            or any(count > MAX_PER_ID for count in counts.values())
            or sum(len(profile["yaml"].encode("utf-8")) for profile in profiles)
            > MAX_LIBRARY_BYTES
        ):
            raise ValueError(
                "Library limit reached: 128 revisions, 16 per id, 4 MiB total."
            )

    def get(self, key: str) -> dict[str, Any]:
        """Read one exact revision, including its unmodified YAML."""
        for profile in (*self._stock, *self._custom, *self._retained):
            if profile["key"] == key:
                return deepcopy(profile)
        raise ValueError("No such profile revision.")

    def recovery(self, ref: dict[str, str]) -> dict[str, Any]:
        """Export retained opaque recovery bytes without making them assignable."""
        for document in self._recovery:
            if document["ref"] == ref:
                return deepcopy(document)
        raise ValueError("No such recovery revision.")

    def view(self) -> dict[str, Any]:
        """List revisions and known panels without requiring a panel connection."""
        return {
            "generation": self.generation,
            "writable": not self._load_error,
            "storage_status": "unreadable" if self._load_error else "ready",
            "profiles": [
                {
                    key: deepcopy(value)
                    for key, value in profile.items()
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
                }
                for entry in self.hass.config_entries.async_entries(DOMAIN)
            ],
        }

    async def async_save(
        self, document: str, expected_generation: int
    ) -> dict[str, Any]:
        """Create an immutable revision under a library-generation compare and swap."""
        profile = _profile(document, "custom")
        async with self._lock:
            self._expected(expected_generation)
            if any(old["key"] == profile["key"] for old in self._custom):
                return {"profile": profile, "generation": self.generation}
            updated = [*self._custom, profile]
            await self._commit(
                updated,
                self._retained,
                self._recovery,
                self._assignments,
                self._migrations,
            )
            return {"profile": deepcopy(profile), "generation": self.generation}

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
                if profile["source"] == "stock" and not any(
                    p["key"] == key for p in retained
                ):
                    retained.append(profile)
                assignments.append({"scope": scope, "target": target, "key": key})
            if assignments != self._assignments:
                await self._commit(
                    self._custom,
                    retained,
                    self._recovery,
                    assignments,
                    self._migrations,
                )
            return self.view()

    def desired(self, entry_id: str, catalog: dict[str, Any]) -> dict[str, Any]:
        """Resolve panel overrides; ambiguous type matches remain unresolved."""
        overrides = [
            a
            for a in self._assignments
            if a["scope"] == "panel" and a["target"] == entry_id
        ]
        types = {
            p["ref"]["id"]
            for p in catalog.get("profiles", [])
            if p.get("origin") == "bundled"
            and p.get("compatible") is True
            and p.get("matches_this_device") is True
        }
        if not overrides and len(types) > 1:
            return {"state": "ambiguous", "types": sorted(types), "candidates": []}
        if not types and any(
            p.get("origin") == "bundled"
            and p.get("compatible") is True
            and p.get("ref", {}).get("id") == "generic"
            for p in catalog.get("profiles", [])
        ):
            types = {"generic"}
        candidates = overrides or [
            a
            for a in self._assignments
            if a["scope"] == "type" and a["target"] in types
        ]
        if len(candidates) != 1:
            return {
                "state": "ambiguous" if candidates else "unassigned",
                "candidates": deepcopy(candidates),
            }
        assignment = candidates[0]
        return {
            "state": "assigned",
            "assignment": deepcopy(assignment),
            "profile": self.get(assignment["key"]),
        }

    async def async_delete(self, key: str, expected_generation: int) -> dict[str, Any]:
        """Remove an unassigned custom revision without changing panel bytes."""
        async with self._lock:
            self._expected(expected_generation)
            profile = self.get(key)
            if profile["source"] != "custom":
                raise ValueError("Supplied profiles are read-only.")
            if any(a["key"] == key for a in self._assignments) or any(
                key in m.get("keys", []) for m in self._migrations.values()
            ):
                raise ValueError(
                    "This revision is retained by an assignment or migration."
                )
            custom = [p for p in self._custom if p["key"] != key]
            await self._commit(
                custom,
                self._retained,
                self._recovery,
                self._assignments,
                self._migrations,
            )
            return self.view()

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
            migrations = deepcopy(self._migrations)
            snapshot = inventory["snapshot"]
            entry_id = snapshot["entry_id"]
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
            ):
                await self._commit(
                    list(custom.values()),
                    list(retained.values()),
                    list(recovery.values()),
                    self._assignments,
                    migrations,
                )
            return {"generation": self.generation, "migration": deepcopy(receipt)}
