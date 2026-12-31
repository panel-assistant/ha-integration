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
from .profile_catalog import ProfileConflict
from .profile_convergence import (
    async_get_profile_convergence,
    follow_target_supported,
)
from .profile_library import MAX_DOCUMENT_BYTES, ProfileLibrary, _profile
from .profile_migration import async_inventory
from .runtime import DATA_PROFILES
from .transport_sessions import CommandOutcome, live_ui_session
from .ui_relay import async_browser_manage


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
        await library.async_drop_removed_panels()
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
            "Home Assistant could not read the panel's answer. Try again. "
            "If it keeps happening, check whether the panel has an app update."
        ) from err


async def _catalog(
    hass: HomeAssistant,
    connection: ActiveConnection,
    entry_id: str,
    *,
    include_matched_rule: bool = False,
) -> dict[str, Any]:
    args = {"include_matched_rule": "1"} if include_matched_rule else {}
    outcome = await _async_json_manage(hass, connection, entry_id, "profiles", args)
    if outcome.outcome != "applied" or not isinstance(outcome.result, dict):
        raise HomeAssistantError(
            "The panel did not send its list of profiles. Select Refresh to try again."
        )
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
            "The panel did not confirm that it received the right profile. "
            "Select Refresh, then try again."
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
    delivered = result["outcome"] == "applied"
    if (
        delivered
        and library.generation == generation
        and (worker := async_get_profile_convergence(hass)) is not None
    ):
        await worker.async_send_again(entry_id)
    return {
        "entry_id": entry_id,
        "assignment": desired["assignment"],
        "ref": desired["profile"]["ref"],
        "state": "delivered" if delivered else "refused",
        "assignment_changed": library.generation != generation,
        **result,
    }


def _recovery_would_be_overridden(
    library: ProfileLibrary,
    entry_id: str,
    catalog: dict[str, Any],
    target: dict[str, Any],
    profile: dict[str, Any],
    *,
    app_version: str | None = None,
    app_version_code: int | None = None,
) -> bool:
    # The worker resolves a fresh healthy snapshot after native recovery.
    # A cached intent does not survive an unresolved fresh selection.
    projected = library.desired(
        entry_id,
        {
            **catalog,
            "selection": target,
            "active": profile,
            "activation": {"state": "active"},
        },
    )
    if projected["state"] != "assigned":
        return False
    follow_ref = projected["profile"]["ref"]
    return follow_ref != profile["ref"] and follow_target_supported(
        catalog,
        follow_ref,
        projected["source"],
        intent_yaml=projected["profile"].get("yaml"),
        app_version=app_version,
        app_version_code=app_version_code,
    )


def _recovery_actions(
    library: ProfileLibrary,
    entry_id: str,
    catalog: dict[str, Any],
    desired: dict[str, Any],
    *,
    legacy_session: bool,
    app_version: str | None = None,
    app_version_code: int | None = None,
) -> dict[str, bool]:
    """Offer only selections expected to survive central convergence."""
    actions = {"select_auto": False, "rollback": False, "managed": False}
    actions["managed"] = (
        desired.get("assignment", {}).get("scope") in {"panel", "type"}
        or desired.get("type_assignment_conflict") is True
    )
    selection = catalog.get("selection")
    if (
        actions["managed"]
        or not isinstance(selection, dict)
        or selection.get("mode") not in {"auto", "pinned"}
        or catalog.get("activation", {}).get("state") in {"pending", "applying"}
    ):
        return actions
    automatic = {"mode": "auto"}
    rollback = (
        automatic
        if catalog.get("rollback_auto") is True
        else {"mode": "pinned", "ref": catalog["rollback_ref"]}
        if catalog.get("rollback_ref")
        else None
    )
    eligible = [
        profile
        for profile in catalog.get("profiles", [])
        if profile.get("compatible") is True and isinstance(profile.get("ref"), dict)
    ]
    for action, target in (("select_auto", automatic), ("rollback", rollback)):
        if target is None or target == selection:
            continue
        auto = target == automatic
        unknown_auto = auto and "automatic_ref" not in catalog
        if unknown_auto:
            # Older catalogues omit native ranking and rollback-only metadata.
            # Current assets and retained snapshots can have identical summaries.
            candidates = [
                profile
                for profile in eligible
                if profile.get("origin") == "bundled"
                and (
                    profile.get("matches_this_device") is True
                    or profile["ref"].get("id") == "generic"
                )
            ]
        else:
            ref = catalog.get("automatic_ref") if auto else target["ref"]
            candidates = [
                profile
                for profile in eligible
                if profile["ref"] == ref
                and (
                    profile.get("origin") == "bundled"
                    or (not auto and profile.get("matches_this_device") is True)
                )
            ]
        if not candidates:
            continue
        overrides = (
            [
                _recovery_would_be_overridden(
                    library,
                    entry_id,
                    catalog,
                    target,
                    profile,
                    app_version=app_version,
                    app_version_code=app_version_code,
                )
                for profile in candidates
            ]
            if not legacy_session
            else []
        )
        if any(overrides):
            if not unknown_auto or all(overrides):
                actions["managed"] = True
                continue
            # Let older panels resolve Auto. PA will still follow its default
            # policy, so tell the user it may replace the panel's choice.
            actions["automatic_uncertain"] = True
        actions[action] = True
    return actions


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
                "report",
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
        vol.Optional("include_matched_rule"): bool,
        vol.Optional("entry_ids"): vol.All([str], vol.Length(max=64)),
        vol.Optional("scope"): vol.In({"panel", "type"}),
        vol.Optional("target"): str,
        vol.Optional("ref"): {vol.Required("id"): str, vol.Required("revision"): str},
        vol.Optional("expected_generation"): int,
        vol.Optional("expected_catalog_revision"): int,
        vol.Optional("confirm"): bool,
        vol.Optional("acknowledge_automatic_uncertainty"): bool,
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
            session = live_ui_session(hass, entry_id)
            catalog = await _catalog(hass, connection, entry_id)
            desired = library.desired(entry_id, catalog)
            result = {
                **desired,
                "catalog": catalog,
                "generation": library.generation,
                "recovery": _recovery_actions(
                    library,
                    entry_id,
                    catalog,
                    desired,
                    legacy_session=(
                        session is not None
                        and session.managed_profiles_offer is None
                        and live_ui_session(hass, entry_id) is session
                    ),
                    app_version=(
                        session.app_version
                        if session is not None
                        and live_ui_session(hass, entry_id) is session
                        else None
                    ),
                    app_version_code=(
                        session.app_version_code
                        if session is not None
                        and live_ui_session(hass, entry_id) is session
                        else None
                    ),
                ),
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
                raise ValueError(
                    "Choose up to 64 panels that are set up in Home Assistant, "
                    "each only once."
                )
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
            entry_id = msg["entry_id"]
            before_dispatch = None
            # The sidebar supplies the central generation. Existing native
            # recovery callers can still use the panel-only CAS contract.
            generation = msg.get("expected_generation")
            if action != "panel_delete" and generation is not None:
                session = live_ui_session(hass, entry_id)

                async def check_assignment() -> None:
                    if library.generation != generation:
                        raise ProfileConflict(
                            "The assignments changed. Refresh before recovery."
                        )
                    if live_ui_session(hass, entry_id) is not session:
                        raise ProfileConflict(
                            "The panel reconnected. Refresh before recovery."
                        )

                await check_assignment()
                catalog = await _catalog(hass, connection, entry_id)
                await check_assignment()
                if catalog.get("catalog_revision") != revision:
                    raise ProfileConflict(
                        "The panel catalogue changed. Refresh before recovery."
                    )
                desired = library.desired(entry_id, catalog)
                recovery = _recovery_actions(
                    library,
                    entry_id,
                    catalog,
                    desired,
                    legacy_session=(
                        session is not None and session.managed_profiles_offer is None
                    ),
                    app_version=session.app_version if session is not None else None,
                    app_version_code=(
                        session.app_version_code if session is not None else None
                    ),
                )
                if not recovery[action]:
                    raise ValueError(
                        "This panel’s profile is managed by Panel Assistant, so going "  # noqa: RUF001
                        "back here may be unavailable. Choose the profile you want "
                        "for it under Your panels instead."
                        if recovery["managed"]
                        else "The panel cannot go back to that profile now. "
                        "Select Refresh, then try again."
                    )
                changes_automatic = (
                    action == "select_auto" or catalog.get("rollback_auto") is True
                )
                if (
                    changes_automatic
                    and recovery.get("automatic_uncertain")
                    and msg.get("acknowledge_automatic_uncertainty") is not True
                ):
                    raise ProfileConflict(
                        "Review the automatic profile warning before confirming."
                    )
                before_dispatch = check_assignment
            result = _frame(
                await _async_json_manage(
                    hass,
                    connection,
                    entry_id,
                    op,
                    args,
                    before_dispatch=before_dispatch,
                )
            )
        elif action == "capture":
            outcome, data = await async_browser_manage(
                hass, connection, msg["entry_id"], "profiles.revision", msg["ref"]
            )
            if outcome.outcome != "applied" or data is None:
                raise HomeAssistantError(
                    "The panel did not send that profile, so it was not copied. "
                    "Select Refresh, then try again."
                )
            document = data.decode("utf-8")
            if _profile(document, "custom")["ref"] != msg["ref"]:
                raise ValueError(
                    "The panel sent something other than the profile it listed, so it "
                    "was not copied. Select Refresh, then try again."
                )
            result = await library.async_save(document, msg["expected_generation"])
        elif action == "panel":
            result = {
                "catalog": await _catalog(
                    hass,
                    connection,
                    msg["entry_id"],
                    include_matched_rule=msg.get("include_matched_rule") is True,
                )
            }
        elif action == "report":
            # The panel's own hardware facts, which supplied profiles match on.
            # None when the panel has no report yet or its app predates it.
            outcome = await _async_json_manage(
                hass, connection, msg["entry_id"], "profiles.report", {}
            )
            report = outcome.result if outcome.outcome == "applied" else None
            facts = report.get("facts") if isinstance(report, dict) else None
            result = {
                "facts": {
                    key: facts.get(key)
                    for key in (
                        "model",
                        "device",
                        "product_version",
                        "lineage_device",
                        "system_device",
                    )
                }
                if isinstance(facts, dict)
                else None
            }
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
                raise ValueError("A profile cannot be empty or larger than 128 KiB.")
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
