"""Administrator-owned profile heads with durable automatic following."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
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

from .const import DOMAIN
from .profile_library import (
    DATA_PROFILES,
    MAX_DOCUMENT_BYTES,
    ProfileConflict,
    ProfileLibrary,
    _profile,
)
from .profile_migration import async_inventory
from .transport_sessions import CommandOutcome
from .ui_relay import async_browser_manage, live_ui_session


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
    *,
    before_dispatch: Callable[[], Awaitable[None]] | None = None,
) -> CommandOutcome:
    """Resolve the native transport's large JSON response representation."""
    outcome, data = await async_browser_manage(
        hass, connection, entry_id, op, args, before_dispatch=before_dispatch
    )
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


async def _catalog(
    hass: HomeAssistant, connection: ActiveConnection, entry_id: str
) -> dict[str, Any]:
    outcome = await _async_json_manage(hass, connection, entry_id, "profiles", {})
    if outcome.outcome != "applied" or not isinstance(outcome.result, dict):
        raise HomeAssistantError("The panel did not return its profile catalogue.")
    return outcome.result


async def _deliver(
    hass: HomeAssistant,
    connection: ActiveConnection,
    entry_id: str,
    profile: dict[str, Any],
    catalog: dict[str, Any] | None = None,
    before_import: Callable[[], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """Observe exact existing refs, otherwise preview and import without selection."""
    if catalog is None:
        catalog = (
            await _catalog(hass, connection, entry_id)
            if profile["source"] == "stock"
            else {}
        )
    existing = next(
        (p for p in catalog.get("profiles", []) if p.get("ref") == profile["ref"]), None
    )
    if existing is not None:
        if existing.get("compatible") is not True:
            return {
                "outcome": "refused",
                "code": "profile_invalid",
                "result": {"compatible": False, "ref": profile["ref"]},
                "existing": True,
                "origin": existing.get("origin"),
            }
        return {
            "outcome": "applied",
            "result": {
                "ok": True,
                "imported_ref": profile["ref"],
                "restart_required": False,
            },
            "existing": True,
            "origin": existing.get("origin"),
        }
    outcome = await _async_json_manage(
        hass, connection, entry_id, "profiles.preview", {"body": profile["yaml"]}
    )
    preview = outcome.result
    if outcome.outcome != "applied":
        return _frame(outcome)
    if (
        not isinstance(preview, dict)
        or preview.get("compatible") is not True
        or not isinstance(preview.get("preview_token"), str)
        or not preview["preview_token"]
        or preview.get("content_sha256") != profile["ref"]["revision"]
    ):
        return {"outcome": "refused", "code": "profile_invalid", "result": preview}
    if before_import is not None:
        await before_import()
    outcome = await _async_json_manage(
        hass,
        connection,
        entry_id,
        "profiles.import",
        {"body": profile["yaml"], "preview_token": preview["preview_token"]},
        before_dispatch=before_import,
    )
    if outcome.outcome == "applied" and (
        not isinstance(outcome.result, dict)
        or outcome.result.get("ok") is not True
        or outcome.result.get("imported_ref") != profile["ref"]
    ):
        raise HomeAssistantError(
            "The panel returned a different revision. Refresh its catalogue."
        )
    return {**_frame(outcome), "existing": False, "origin": "imported"}


async def _reconcile(
    hass: HomeAssistant,
    connection: ActiveConnection,
    library: ProfileLibrary,
    entry_id: str,
    generation: int,
) -> dict[str, Any]:
    """Deliver one desired revision only while the requesting administrator is live."""
    if library.generation != generation:
        raise ProfileConflict("The assignments changed. Refresh before delivery.")
    if live_ui_session(hass, entry_id) is None:
        return {"entry_id": entry_id, "state": "pending", "reason": "offline"}
    catalog = await _catalog(hass, connection, entry_id)
    desired = library.desired(entry_id, catalog)
    if desired["state"] != "assigned":
        return {"entry_id": entry_id, **desired}
    if library.generation != generation:
        raise ProfileConflict("The assignments changed. Refresh before delivery.")

    async def check_assignment() -> None:
        if library.generation != generation:
            raise ProfileConflict("The assignments changed. Refresh before delivery.")

    result = await _deliver(
        hass, connection, entry_id, desired["profile"], catalog, check_assignment
    )
    return {
        "entry_id": entry_id,
        "assignment": desired["assignment"],
        "ref": desired["profile"]["ref"],
        "state": "delivered" if result["outcome"] == "applied" else "refused",
        "assignment_changed": library.generation != generation,
        **result,
    }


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
                "schema",
                "validate",
                "deliver",
                "activate",
                "assign",
                "desired",
                "reconcile",
                "delete",
                "migrate",
                "migration",
                "recovery",
                "select_auto",
                "rollback",
                "panel_delete",
            }
        ),
        vol.Optional("key"): vol.Any(str, None),
        vol.Optional("edit_key"): str,
        vol.Optional("yaml"): str,
        vol.Optional("entry_id"): str,
        vol.Optional("entry_ids"): vol.All([str], vol.Length(max=64)),
        vol.Optional("scope"): vol.In({"panel", "type"}),
        vol.Optional("target"): str,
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
    """Perform library edits or explicit native recovery operations."""
    library = await async_get_profile_library(hass)
    action = msg["action"]
    try:
        if action == "list":
            result = library.view()
            if runtime := hass.data[DOMAIN].get("profile_discovery_runtime"):
                result["discovery"] = runtime.view()
        elif action == "get":
            result = {
                "profile": library.get(msg["key"]),
                "generation": library.generation,
            }
        elif action == "save":
            result = await library.async_save(
                msg["yaml"], msg["expected_generation"], msg.get("edit_key")
            )
        elif action == "assign":
            result = await library.async_assign(
                msg["scope"], msg["target"], msg.get("key"), msg["expected_generation"]
            )
        elif action == "delete":
            result = await library.async_delete(msg["key"], msg["expected_generation"])
        elif action == "migrate":
            inventory = await async_inventory(
                hass, connection, msg["entry_id"], json_manage=_async_json_manage
            )
            result = await library.async_migrate(inventory, msg["expected_generation"])
        elif action == "migration":
            result = {
                "generation": library.generation,
                "migration": library.view()["migrations"].get(msg["entry_id"]),
            }
        elif action == "recovery":
            result = library.recovery(msg["ref"])
        elif action == "desired":
            entry_id = msg["entry_id"]
            catalog = await _catalog(hass, connection, entry_id)
            result = {
                **library.desired(entry_id, catalog),
                "catalog": catalog,
                "generation": library.generation,
            }
        elif action == "reconcile":
            generation = msg["expected_generation"]
            if generation != library.generation:
                raise ProfileConflict(
                    "The assignments changed. Refresh before delivery."
                )
            targets = msg.get(
                "entry_ids",
                [e.entry_id for e in hass.config_entries.async_entries(DOMAIN)],
            )
            known = {e.entry_id for e in hass.config_entries.async_entries(DOMAIN)}
            if (
                len(targets) > 64
                or len(set(targets)) != len(targets)
                or not set(targets) <= known
            ):
                raise ValueError("Choose at most 64 distinct known panels.")
            results = []
            for target in targets:
                try:
                    results.append(
                        await _reconcile(hass, connection, library, target, generation)
                    )
                except ProfileConflict as err:
                    if library.generation == generation:
                        results.append(
                            {"entry_id": target, "state": "pending", "reason": str(err)}
                        )
                        continue
                    results.extend(
                        {
                            "entry_id": remaining,
                            "state": "pending",
                            "reason": "assignment_changed",
                        }
                        for remaining in targets[len(results) :]
                    )
                    break
                except HomeAssistantError as err:
                    results.append(
                        {"entry_id": target, "state": "pending", "reason": str(err)}
                    )
            result = {"generation": library.generation, "results": results}
        elif action in {"select_auto", "rollback", "panel_delete"}:
            revision = msg["expected_catalog_revision"]
            if (
                msg.get("confirm") is not True
                or type(revision) is not int
                or revision < 0
            ):
                raise ValueError(
                    "Confirm this action with a current catalogue revision."
                )
            args = {"expected_catalog_revision": revision, "confirm": True}
            if action == "select_auto":
                args["auto"] = True
            elif action == "panel_delete":
                args["ref"] = msg["ref"]
            op = (
                "profiles.rollback"
                if action == "rollback"
                else "profiles.delete"
                if action == "panel_delete"
                else "profiles.select"
            )
            result = _frame(
                await _async_json_manage(hass, connection, msg["entry_id"], op, args)
            )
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
        elif action == "deliver":
            key = msg["key"]

            async def check_revision() -> None:
                # Import rechecks after reserving the catalogue against Delete.
                library.get(key)

            result = await _deliver(
                hass,
                connection,
                msg["entry_id"],
                library.get(key),
                before_import=check_revision,
            )
        elif action == "preview":
            profile = library.get(msg["key"])
            result = _frame(
                await _async_json_manage(
                    hass,
                    connection,
                    msg["entry_id"],
                    "profiles.preview",
                    {"body": profile["yaml"]},
                )
            )
        elif action == "schema":
            outcome = await _async_json_manage(
                hass, connection, msg["entry_id"], "profiles.schema", {}
            )
            if outcome.outcome != "applied" or not isinstance(outcome.result, dict):
                raise HomeAssistantError("The panel did not return its profile schema.")
            result = outcome.result
        elif action == "validate":
            # Unsaved editor text: the same bound as a saved document, checked here
            # so oversized text never reaches the panel.
            document = msg["yaml"]
            if not document or len(document.encode("utf-8")) > MAX_DOCUMENT_BYTES:
                raise ValueError(
                    "A profile must contain at most 128 KiB of UTF-8 YAML."
                )
            result = _frame(
                await _async_json_manage(
                    hass,
                    connection,
                    msg["entry_id"],
                    "profiles.preview",
                    {"body": document},
                )
            )
        else:
            profile = library.get(msg["key"])
            revision = msg["expected_catalog_revision"]
            if (
                msg.get("confirm") is not True
                or type(revision) is not int
                or revision < 0
            ):
                raise ValueError(
                    "Confirm activation with a current catalogue revision."
                )
            result = _frame(
                await _async_json_manage(
                    hass,
                    connection,
                    msg["entry_id"],
                    "profiles.select",
                    {
                        "ref": profile["ref"],
                        "expected_catalog_revision": revision,
                        "confirm": True,
                    },
                )
            )
        connection.send_result(msg["id"], result)
    except ProfileConflict as err:
        connection.send_error(msg["id"], "profile_conflict", str(err))
    except (ValueError, TypeError, KeyError, yaml.YAMLError) as err:
        connection.send_error(msg["id"], "profile_invalid", str(err))
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "profile_unavailable", str(err))
