"""An immutable HA profile library with explicit, administrator-owned delivery."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from collections import Counter
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any

import voluptuous as vol
import yaml  # type: ignore[import-untyped]
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .device import panel_display_name
from .transport_sessions import CommandOutcome
from .ui_relay import async_browser_manage, live_ui_session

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
        self._lock = asyncio.Lock()
        self._load_error = False

    async def async_load(self) -> None:
        """Load supplied profiles and validate saved revisions without rewriting."""
        self._stock = await self.hass.async_add_executor_job(_stock)
        saved = await self.store.async_load()
        if saved is None:
            return
        try:
            generation = saved["generation"]
            if type(generation) is not int or generation < 0:
                raise ValueError("Invalid library generation")
            documents = saved["profiles"]
            if not isinstance(documents, list):
                raise ValueError("Invalid saved profiles")
            profiles = [_profile(document, "custom") for document in documents]
            self._bounds(profiles)
            self._custom = profiles
            self.generation = generation
        except ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError:
            self._load_error = True
            _LOGGER.error("Saved profile library is invalid; refusing to overwrite it")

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
        for profile in (*self._stock, *self._custom):
            if profile["key"] == key:
                return deepcopy(profile)
        raise ValueError("No such profile revision.")

    def view(self) -> dict[str, Any]:
        """List revisions and known panels without requiring a panel connection."""
        return {
            "generation": self.generation,
            "profiles": [
                {
                    key: deepcopy(value)
                    for key, value in profile.items()
                    if key != "yaml"
                }
                for profile in (*self._stock, *self._custom)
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
            if any(old["key"] == profile["key"] for old in self._custom):
                return {"profile": profile, "generation": self.generation}
            updated = [*self._custom, profile]
            self._bounds(updated)
            generation = self.generation + 1
            saved = {"generation": generation, "profiles": [p["yaml"] for p in updated]}
            await self.store.async_save(saved)
            # Store logs write errors instead of raising them. Read through its
            # invalidated cache before acknowledging a revision to the browser.
            if await self.store.async_load() != saved:
                raise HomeAssistantError("The profile library could not be saved.")
            self._custom = updated
            self.generation = generation
            return {"profile": deepcopy(profile), "generation": generation}


async def async_get_profile_library(hass: HomeAssistant) -> ProfileLibrary:
    """Return the library loaded during integration setup."""
    library: ProfileLibrary = hass.data[DOMAIN][DATA_PROFILES]
    return library


async def async_setup_device_profiles(hass: HomeAssistant) -> None:
    """Load once and register the administrator-only sidebar interface."""
    domain = hass.data.setdefault(DOMAIN, {})
    if DATA_PROFILES not in domain:
        library = ProfileLibrary(hass)
        await library.async_load()
        domain[DATA_PROFILES] = library
    websocket_api.async_register_command(hass, ws_profiles)


def _frame(outcome: CommandOutcome) -> dict[str, Any]:
    frame: dict[str, Any] = {"outcome": outcome.outcome}
    for key in ("code", "result", "status"):
        if (value := getattr(outcome, key)) is not None:
            frame[key] = value
    return frame


async def _async_json_manage(
    hass: HomeAssistant,
    connection: ActiveConnection,
    entry_id: str,
    op: str,
    args: dict[str, Any],
) -> CommandOutcome:
    """Resolve the native transport's large JSON response representation."""
    outcome, data = await async_browser_manage(hass, connection, entry_id, op, args)
    if data is None:
        return outcome
    try:
        if len(data) > 8 * 1024 * 1024:
            raise ValueError("Profile response exceeds 8 MiB.")
        return replace(outcome, result=json.loads(data))
    except (ValueError, UnicodeError) as err:
        raise HomeAssistantError(
            "The panel returned an invalid profile response."
        ) from err


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/profiles",
        vol.Required("action"): vol.In(
            {
                "list",
                "get",
                "save",
                "panel",
                "capture",
                "preview",
                "deliver",
                "activate",
            }
        ),
        vol.Optional("key"): str,
        vol.Optional("yaml"): str,
        vol.Optional("entry_id"): str,
        vol.Optional("ref"): {vol.Required("id"): str, vol.Required("revision"): str},
        vol.Optional("expected_generation"): int,
        vol.Optional("expected_catalog_revision"): int,
        vol.Optional("confirm"): bool,
    }
)
@async_response
async def ws_profiles(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Perform one library or panel operation; never queue or select after import."""
    library = await async_get_profile_library(hass)
    action = msg["action"]
    try:
        if action == "list":
            result = library.view()
        elif action == "get":
            result = {
                "profile": library.get(msg["key"]),
                "generation": library.generation,
            }
        elif action == "save":
            result = await library.async_save(msg["yaml"], msg["expected_generation"])
        elif action == "capture":
            outcome, data = await async_browser_manage(
                hass, connection, msg["entry_id"], "profiles.revision", msg["ref"]
            )
            if outcome.outcome != "applied" or data is None:
                raise HomeAssistantError("The panel did not export that revision.")
            document = data.decode("utf-8")
            if _profile(document, "custom")["ref"] != msg["ref"]:
                raise ValueError(
                    "The exported bytes do not match the requested revision."
                )
            result = await library.async_save(document, msg["expected_generation"])
        elif action == "panel":
            outcome = await _async_json_manage(
                hass, connection, msg["entry_id"], "profiles", {}
            )
            if outcome.outcome != "applied" or not isinstance(outcome.result, dict):
                raise HomeAssistantError(
                    "The panel did not return its profile catalogue."
                )
            result = {"catalog": outcome.result}
        else:
            profile = library.get(msg["key"])
            args: dict[str, Any]
            if action == "activate":
                revision = msg["expected_catalog_revision"]
                if (
                    msg.get("confirm") is not True
                    or type(revision) is not int
                    or revision < 0
                ):
                    raise ValueError(
                        "Confirm activation with a current catalogue revision."
                    )
                op = "profiles.select"
                args = {
                    "ref": profile["ref"],
                    "expected_catalog_revision": revision,
                    "confirm": True,
                }
            else:
                outcome = await _async_json_manage(
                    hass,
                    connection,
                    msg["entry_id"],
                    "profiles.preview",
                    {"body": profile["yaml"]},
                )
                result = _frame(outcome)
                preview = outcome.result
                if action == "preview" or outcome.outcome != "applied":
                    connection.send_result(msg["id"], result)
                    return
                if (
                    not isinstance(preview, dict)
                    or preview.get("compatible") is not True
                    or not isinstance(preview.get("preview_token"), str)
                    or not preview["preview_token"]
                    or preview.get("content_sha256") != profile["ref"]["revision"]
                ):
                    connection.send_result(
                        msg["id"],
                        {**result, "outcome": "refused", "code": "profile_invalid"},
                    )
                    return
                op = "profiles.import"
                args = {
                    "body": profile["yaml"],
                    "preview_token": preview["preview_token"],
                }
            outcome = await _async_json_manage(
                hass, connection, msg["entry_id"], op, args
            )
            result = _frame(outcome)
            if (
                action == "deliver"
                and outcome.outcome == "applied"
                and (
                    not isinstance(outcome.result, dict)
                    or outcome.result.get("ok") is not True
                    or outcome.result.get("imported_ref") != profile["ref"]
                )
            ):
                raise HomeAssistantError(
                    "The panel returned a different revision. Refresh its catalogue."
                )
        connection.send_result(msg["id"], result)
    except ProfileConflict as err:
        connection.send_error(msg["id"], "profile_conflict", str(err))
    except (ValueError, TypeError, KeyError, yaml.YAMLError) as err:
        connection.send_error(msg["id"], "profile_invalid", str(err))
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "profile_unavailable", str(err))
