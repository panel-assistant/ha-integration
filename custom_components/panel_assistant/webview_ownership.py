"""Bounded v1 WebView rollback ownership schema, durable mirror, and acks.

The signed panel app captures the original baseline and verified system
fallback before submitting a WebView update and projects the bounded v1
ownership record alongside its WebView status. Home Assistant mirrors that
record onto the bound panel entry (or bounded pending storage before the entry
exists) so custody outlives app uninstall, and acknowledges mirrored revisions
back to the panel.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final, TypeGuard

from homeassistant.config_entries import (
    STORAGE_KEY,
    STORAGE_VERSION,
    ConfigEntry,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import STORAGE_DIR, Store
from homeassistant.util.file import WriteError
from homeassistant.util.json import load_json_object

from .const import CONF_WEBVIEW_OWNERSHIP, DOMAIN
from .transport_sessions import async_get_sessions, async_manage, session_manages
from .wire_values import is_valid_discovery_id

if TYPE_CHECKING:
    from .client import HaPaneldClient

_LOGGER = logging.getLogger(__name__)

MAX_OWNERSHIP_BYTES: Final = 4096
OWNERSHIP_STATES: Final = frozenset(
    {"prepared", "committed", "unknown", "foreign", "restored"}
)
PENDING_OWNERSHIP_STORAGE_KEY: Final = f"{DOMAIN}.webview_ownership"
PENDING_OWNERSHIP_STORAGE_VERSION: Final = 1
MAX_PENDING_OWNERSHIP_PANELS: Final = 64
DATA_PENDING_WEBVIEW_OWNERSHIP: Final = "pending_webview_ownership"

_SHA256 = re.compile(r"^[0-9a-f]{64}\Z")
_SPLIT_DIGEST = re.compile(r"^[A-Za-z0-9_.-]{1,64}:[0-9a-f]{64}\Z")
_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}\Z")
_PACKAGE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+\Z")
_SAFE_PATH = re.compile(r"^/[A-Za-z0-9._/@+=~-]{1,256}\Z")
_PRINTABLE_TOKEN = re.compile(r"^[\x21-\x7e]{1,128}\Z")
SYSTEM_PATH_PREFIXES: Final = (
    "/system/",
    "/product/",
    "/system_ext/",
    "/vendor/",
    "/apex/",
)


def _is_int(value: object) -> TypeGuard[int]:
    return type(value) is int


def _is_bool(value: object) -> TypeGuard[bool]:
    return type(value) is bool


def is_sha256(value: object) -> TypeGuard[str]:
    """Return whether ``value`` is a 64-character lowercase SHA-256 hex digest."""
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def is_package_name(value: object) -> TypeGuard[str]:
    """Return whether ``value`` is a valid dotted Android package name."""
    return isinstance(value, str) and _PACKAGE_NAME.fullmatch(value) is not None


def is_safe_path(value: object) -> TypeGuard[str]:
    """Return whether ``value`` is a bounded absolute POSIX path without ``..``."""
    return (
        isinstance(value, str)
        and _SAFE_PATH.fullmatch(value) is not None
        and ".." not in value
    )


def is_system_path(path: object) -> TypeGuard[str]:
    """Return whether ``path`` lives under an Android system partition prefix."""
    return is_safe_path(path) and any(
        path.startswith(prefix) for prefix in SYSTEM_PATH_PREFIXES
    )


def _valid_text(value: object) -> str | None:
    if isinstance(value, str) and _PRINTABLE_TOKEN.fullmatch(value) is not None:
        return value
    return None


def _valid_signers(value: object) -> list[str] | None:
    if not isinstance(value, list) or not 1 <= len(value) <= 8:
        return None
    result: list[str] = []
    for item in value:
        if not is_sha256(item):
            return None
        result.append(item)
    return sorted(set(result))


def _valid_splits(value: object) -> list[str] | None:
    if not isinstance(value, list) or len(value) > 16:
        return None
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or _SPLIT_DIGEST.fullmatch(item) is None:
            return None
        result.append(item)
    return sorted(result)


def _parse_package_core(value: object, expected_pkg: str) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    pkg = value.get("package")
    version_name = _valid_text(value.get("version_name"))
    version_code = value.get("version_code")
    signers = _valid_signers(value.get("signer_sha256"))
    apk_sha256 = value.get("apk_sha256")
    if (
        pkg != expected_pkg
        or version_name is None
        or not _is_int(version_code)
        or version_code <= 0
        or signers is None
        or not is_sha256(apk_sha256)
    ):
        return None
    return {
        "package": pkg,
        "version_name": version_name,
        "version_code": version_code,
        "signer_sha256": signers,
        "apk_sha256": apk_sha256,
    }


def _parse_baseline(value: object, expected_pkg: str) -> dict[str, Any] | None:
    core = _parse_package_core(value, expected_pkg)
    if core is None or not isinstance(value, Mapping):
        return None
    splits = _valid_splits(value.get("split_sha256"))
    system_app = value.get("system_app")
    updated_system_app = value.get("updated_system_app")
    installer_readable = value.get("installer_readable")
    installer_raw = value.get("installer_package")
    installer = None if installer_raw is None else _valid_text(installer_raw)
    if (
        splits is None
        or not _is_bool(system_app)
        or not _is_bool(updated_system_app)
        or not _is_bool(installer_readable)
        or (installer_raw is not None and installer is None)
    ):
        return None
    return {
        **core,
        "split_sha256": splits,
        "system_app": system_app,
        "updated_system_app": updated_system_app,
        "installer_package": installer,
        "installer_readable": installer_readable,
    }


def _parse_fallback(value: object, expected_pkg: str) -> dict[str, Any] | None:
    core = _parse_package_core(value, expected_pkg)
    if core is None or not isinstance(value, Mapping):
        return None
    code_path = value.get("code_path")
    splits = _valid_splits(value.get("split_sha256"))
    enabled = value.get("enabled")
    installed = value.get("installed")
    framework_valid = value.get("framework_valid")
    if (
        not is_system_path(code_path)
        or splits is None
        or not _is_bool(enabled)
        or not _is_bool(installed)
        or not _is_bool(framework_valid)
    ):
        return None
    return {
        **core,
        "code_path": code_path,
        "split_sha256": splits,
        "enabled": enabled,
        "installed": installed,
        "framework_valid": framework_valid,
    }


def fallback_eligible(fallback: Mapping[str, Any]) -> bool:
    """Return whether a recorded system fallback was captured enabled and valid."""
    return (
        fallback.get("enabled") is True
        and fallback.get("installed") is True
        and fallback.get("framework_valid") is True
    )


def _parse_prepared(value: object, expected_pkg: str) -> dict[str, Any] | None:
    core = _parse_package_core(value, expected_pkg)
    if core is None or not isinstance(value, Mapping):
        return None
    request_id = value.get("request_id")
    if not isinstance(request_id, str) or _REQUEST_ID.fullmatch(request_id) is None:
        return None
    return {"request_id": request_id, **core}


def _parse_committed(value: object, expected_pkg: str) -> dict[str, Any] | None:
    prepared = _parse_prepared(value, expected_pkg)
    if prepared is None or not isinstance(value, Mapping):
        return None
    source_path = value.get("source_path")
    pred_sha = value.get("predecessor_apk_sha256")
    pred_code = value.get("predecessor_version_code")
    if (
        not is_safe_path(source_path)
        or (pred_sha is not None and not is_sha256(pred_sha))
        or (pred_code is not None and (not _is_int(pred_code) or pred_code <= 0))
    ):
        return None
    return {
        **prepared,
        "source_path": source_path,
        "predecessor_apk_sha256": pred_sha,
        "predecessor_version_code": pred_code,
    }


def parse_webview_ownership(value: object) -> dict[str, Any] | None:
    """Validate and normalize the bounded v1 WebView ownership projection."""
    if not isinstance(value, Mapping):
        return None
    schema = value.get("schema")
    state = value.get("state")
    revision = value.get("revision")
    acked = value.get("mirror_acked_revision")
    if (
        not _is_int(schema)
        or schema != 1
        or not isinstance(state, str)
        or state not in OWNERSHIP_STATES
        or not _is_int(revision)
        or revision < 0
        or not _is_int(acked)
        or not 0 <= acked <= revision
    ):
        return None
    mirror_pending_raw = value.get("mirror_pending")
    if mirror_pending_raw is None:
        mirror_pending = revision > 0 and acked < revision
    elif _is_bool(mirror_pending_raw):
        mirror_pending = mirror_pending_raw
    else:
        return None

    panel_id = value.get("panel_id")
    if panel_id is not None and (
        not isinstance(panel_id, str) or not is_valid_discovery_id(panel_id)
    ):
        return None
    provider_package = value.get("provider_package")
    if provider_package is not None and not is_package_name(provider_package):
        return None
    android_sdk = value.get("android_sdk")
    if android_sdk is not None and (not _is_int(android_sdk) or android_sdk <= 0):
        return None
    fingerprint = value.get("build_fingerprint_sha256")
    if fingerprint is not None and not is_sha256(fingerprint):
        return None
    user_id = value.get("user_id")
    if user_id is not None and (not _is_int(user_id) or user_id < 0):
        return None
    single_user = value.get("single_user")
    if single_user is not None and not _is_bool(single_user):
        return None
    reason_raw = value.get("reason")
    reason = None if reason_raw is None else _valid_text(reason_raw)
    if reason_raw is not None and reason is None:
        return None

    base_fields: dict[str, Any] = {
        "schema": 1,
        "state": state,
        "revision": revision,
        "mirror_acked_revision": acked,
        "mirror_pending": mirror_pending,
        "panel_id": panel_id,
        "provider_package": provider_package,
        "android_sdk": android_sdk,
        "build_fingerprint_sha256": fingerprint,
        "user_id": user_id,
        "single_user": single_user,
        "reason": reason,
    }
    if revision == 0:
        if state != "unknown":
            return None
        return {
            **base_fields,
            "original_baseline": None,
            "system_fallback": None,
            "prepared": None,
            "committed": None,
        }

    # Persisted records (revision >= 1) require full device and provider binding.
    if (
        panel_id is None
        or provider_package is None
        or android_sdk is None
        or fingerprint is None
        or user_id is None
    ):
        return None

    sections: dict[str, dict[str, Any] | None] = {}
    for key, parser in (
        ("original_baseline", _parse_baseline),
        ("system_fallback", _parse_fallback),
        ("prepared", _parse_prepared),
        ("committed", _parse_committed),
    ):
        raw = value.get(key)
        parsed = None if raw is None else parser(raw, provider_package)
        if raw is not None and parsed is None:
            return None
        sections[key] = parsed

    baseline = sections["original_baseline"]
    fallback = sections["system_fallback"]
    prepared = sections["prepared"]
    committed = sections["committed"]
    if state == "prepared":
        if (
            baseline is None
            or fallback is None
            or not fallback_eligible(fallback)
            or prepared is None
            or committed is not None
        ):
            return None
    elif state == "committed":
        if (
            baseline is None
            or fallback is None
            or not fallback_eligible(fallback)
            or prepared is not None
            or committed is None
        ):
            return None
    elif prepared is not None or committed is not None:
        return None

    normalized = {**base_fields, **sections}
    encoded = json.dumps(normalized, separators=(",", ":")).encode("utf-8")
    return normalized if len(encoded) <= MAX_OWNERSHIP_BYTES else None


def _stored_mirror_copy(record: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize volatile ack flags before persisting into HA's durable mirror."""
    return {
        **record,
        "mirror_acked_revision": record["revision"],
        "mirror_pending": False,
    }


def _should_replace_mirrored(
    existing: Mapping[str, Any] | None, incoming: Mapping[str, Any]
) -> bool:
    """Return whether ``incoming`` advances HA's durable mirror over ``existing``."""
    if existing is None:
        return True
    parsed_existing = parse_webview_ownership(existing)
    if parsed_existing is None or parsed_existing["revision"] < 1:
        return True
    if parsed_existing["panel_id"] != incoming["panel_id"]:
        return True
    if (
        parsed_existing["build_fingerprint_sha256"]
        != incoming["build_fingerprint_sha256"]
    ):
        return True
    return int(incoming["revision"]) > int(parsed_existing["revision"])


def _covers_mirrored(
    existing: Mapping[str, Any] | None, incoming: Mapping[str, Any]
) -> bool:
    """Return whether HA already durably holds this revision or a newer one."""
    if existing is None:
        return False
    parsed_existing = parse_webview_ownership(existing)
    return (
        parsed_existing is not None
        and parsed_existing["revision"] >= 1
        and parsed_existing["panel_id"] == incoming["panel_id"]
        and parsed_existing["build_fingerprint_sha256"]
        == incoming["build_fingerprint_sha256"]
        and int(parsed_existing["revision"]) >= int(incoming["revision"])
    )


class _DurablePendingStore(Store[dict[str, Any]]):
    """Store whose ``async_save`` proves the write completed instead of only logging."""

    _written: dict[str, Any] | None = None

    async def async_save(self, data: dict[str, Any]) -> None:
        if self.hass.is_stopping:
            raise WriteError(f"Cannot persist {self.key} while stopping")
        self._written = None
        try:
            await super().async_save(data)
            if self._written is not data:
                raise WriteError(f"Failed to persist {self.key}")
        finally:
            self._written = None

    async def _async_write_data(self, data: dict[str, Any]) -> None:
        await super()._async_write_data(data)
        self._written = data["data"]


class PendingWebViewOwnership:
    """Bounded durable store for ownership mirrored before a config entry exists."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._store: Store[dict[str, Any]] = _DurablePendingStore(
            hass,
            PENDING_OWNERSHIP_STORAGE_VERSION,
            PENDING_OWNERSHIP_STORAGE_KEY,
            atomic_writes=True,
        )
        self._lock = asyncio.Lock()
        self._records: dict[str, dict[str, Any]] = {}

    def get(self, panel_id: str) -> dict[str, Any] | None:
        """Return a copy of the pending record for ``panel_id``, if any."""
        record = self._records.get(panel_id)
        return dict(record) if record is not None else None

    async def async_load(self) -> None:
        data = await self._store.async_load()
        panels = data.get("panels") if isinstance(data, dict) else None
        self._records = {}
        if isinstance(panels, Mapping):
            for panel_id, raw in panels.items():
                if not isinstance(panel_id, str) or not is_valid_discovery_id(panel_id):
                    continue
                parsed = parse_webview_ownership(raw)
                if (
                    parsed is not None
                    and parsed["revision"] >= 1
                    and parsed["panel_id"] == panel_id
                ):
                    self._records[panel_id] = _stored_mirror_copy(parsed)
        self._trim(self._records)

    async def async_put(self, record: Mapping[str, Any]) -> bool:
        panel_id = record["panel_id"]
        assert isinstance(panel_id, str)
        async with self._lock:
            existing = self._records.get(panel_id)
            if _should_replace_mirrored(existing, record):
                updated = dict(self._records)
                updated.pop(panel_id, None)
                updated[panel_id] = _stored_mirror_copy(record)
                self._trim(updated)
                await self._async_save(updated)
                return True
            return _covers_mirrored(existing, record)

    async def async_pop(
        self, panel_id: str, *, expected: Mapping[str, Any] | None = None
    ) -> dict[str, Any] | None:
        async with self._lock:
            current = self._records.get(panel_id)
            if current is None or (expected is not None and current != expected):
                return None
            updated = dict(self._records)
            record = updated.pop(panel_id)
            await self._async_save(updated)
            return record

    @staticmethod
    def _trim(records: dict[str, dict[str, Any]]) -> None:
        while len(records) > MAX_PENDING_OWNERSHIP_PANELS:
            del records[next(iter(records))]

    async def _async_save(self, records: dict[str, dict[str, Any]]) -> None:
        data = {"panels": dict(records)}
        task = self._hass.async_create_task(self._store.async_save(data))
        cancelled = None
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError as err:
                cancelled = err
        task.result()
        self._records = records
        if cancelled is not None:
            raise cancelled


async def async_load_pending_webview_ownership(
    hass: HomeAssistant,
) -> PendingWebViewOwnership:
    """Load the pending ownership store once per domain."""
    data = hass.data.setdefault(DOMAIN, {})
    store: PendingWebViewOwnership | None = data.get(DATA_PENDING_WEBVIEW_OWNERSHIP)
    if store is None:
        loaded = PendingWebViewOwnership(hass)
        await loaded.async_load()
        result: PendingWebViewOwnership = data.setdefault(
            DATA_PENDING_WEBVIEW_OWNERSHIP, loaded
        )
        return result
    return store


def _entry_for_panel_id(hass: HomeAssistant, panel_id: str) -> ConfigEntry | None:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.unique_id == panel_id:
            return entry
    return None


def _entry_ownership_is_saved(
    path: str,
    entry_id: str,
    panel_id: str,
    record: Mapping[str, Any],
) -> bool:
    """Witness that Core's config_entries file on disk holds this revision or newer."""
    try:
        document = load_json_object(path)
    except HomeAssistantError:
        return False
    if (
        document.get("key") != STORAGE_KEY
        or document.get("version") != STORAGE_VERSION
        or not isinstance(data := document.get("data"), dict)
        or not isinstance(entries := data.get("entries"), list)
    ):
        return False
    for item in entries:
        if (
            isinstance(item, dict)
            and item.get("domain") == DOMAIN
            and item.get("entry_id") == entry_id
            and item.get("unique_id") == panel_id
            and isinstance(entry_data := item.get("data"), dict)
        ):
            saved = entry_data.get(CONF_WEBVIEW_OWNERSHIP)
            return isinstance(saved, Mapping) and _covers_mirrored(saved, record)
    return False


async def _async_entry_ownership_is_saved(
    hass: HomeAssistant,
    entry: ConfigEntry,
    panel_id: str,
    record: Mapping[str, Any],
) -> bool:
    return await hass.async_add_executor_job(
        _entry_ownership_is_saved,
        hass.config.path(STORAGE_DIR, STORAGE_KEY),
        entry.entry_id,
        panel_id,
        record,
    )


async def async_mirror_webview_ownership(
    hass: HomeAssistant,
    ownership: object,
    *,
    entry: ConfigEntry | None = None,
    discovery_id: str | None = None,
) -> tuple[bool, int, str | None]:
    """Durably mirror a validated ownership record against its bound panel identity."""
    parsed = parse_webview_ownership(ownership)
    if parsed is None or parsed["revision"] < 1 or parsed["panel_id"] is None:
        return False, 0, None
    panel_id: str = parsed["panel_id"]
    if entry is None and (
        discovery_id is None or not is_valid_discovery_id(discovery_id)
    ):
        return False, 0, None
    if discovery_id is not None and discovery_id != panel_id:
        return False, 0, None
    target_entry = entry if entry is not None else _entry_for_panel_id(hass, panel_id)
    if target_entry is not None:
        if (
            hass.config_entries.async_get_entry(target_entry.entry_id)
            is not target_entry
            or target_entry.unique_id != panel_id
        ):
            return False, 0, None
        store = await async_load_pending_webview_ownership(hass)
        stored = store.get(panel_id)
        existing = target_entry.data.get(CONF_WEBVIEW_OWNERSHIP)
        if (
            stored is not None
            and _should_replace_mirrored(existing, stored)
            and not _should_replace_mirrored(stored, parsed)
        ):
            hass.config_entries.async_update_entry(
                target_entry,
                data={
                    **target_entry.data,
                    CONF_WEBVIEW_OWNERSHIP: _stored_mirror_copy(stored),
                },
            )
            if _covers_mirrored(stored, parsed):
                return True, int(parsed["revision"]), panel_id
            return False, 0, None
        should_replace = _should_replace_mirrored(existing, parsed)
        if not should_replace and not _covers_mirrored(existing, parsed):
            return False, 0, None
        # Core's async_update_entry uses a delayed save (SAVE_DELAY); persist to our
        # immediate atomic store before returning or sending any panel ACK.
        if not _covers_mirrored(
            stored, parsed
        ) and not await _async_entry_ownership_is_saved(
            hass, target_entry, panel_id, parsed
        ):
            await store.async_put(parsed)
        if should_replace:
            hass.config_entries.async_update_entry(
                target_entry,
                data={
                    **target_entry.data,
                    CONF_WEBVIEW_OWNERSHIP: _stored_mirror_copy(parsed),
                },
            )
        return True, int(parsed["revision"]), panel_id
    store = await async_load_pending_webview_ownership(hass)
    if await store.async_put(parsed):
        return True, int(parsed["revision"]), panel_id
    return False, 0, None


async def async_adopt_pending_webview_ownership(
    hass: HomeAssistant, entry: ConfigEntry
) -> bool:
    """Copy durable pending ownership onto ``entry``; retire only once entry saves."""
    panel_id = entry.unique_id
    if not isinstance(panel_id, str) or not is_valid_discovery_id(panel_id):
        return False
    try:
        store = await async_load_pending_webview_ownership(hass)
        pending = store.get(panel_id)
    except Exception:
        _LOGGER.debug(
            "Could not adopt pending WebView ownership for %s",
            entry.title,
            exc_info=True,
        )
        return False
    if pending is None:
        return False
    existing = entry.data.get(CONF_WEBVIEW_OWNERSHIP)
    if _should_replace_mirrored(existing, pending):
        hass.config_entries.async_update_entry(
            entry,
            data={
                **entry.data,
                CONF_WEBVIEW_OWNERSHIP: _stored_mirror_copy(pending),
            },
        )
    if await _async_entry_ownership_is_saved(hass, entry, panel_id, pending):
        try:
            await store.async_pop(panel_id, expected=pending)
        except Exception:
            _LOGGER.debug(
                "Could not clear adopted pending WebView ownership for %s",
                entry.title,
                exc_info=True,
            )
    return _covers_mirrored(entry.data.get(CONF_WEBVIEW_OWNERSHIP), pending)


async def async_resolve_mirrored_webview_ownership(
    hass: HomeAssistant, entry: ConfigEntry
) -> object:
    """Return newest mirrored ownership across entry data and pending store."""
    entry_record = entry.data.get(CONF_WEBVIEW_OWNERSHIP)
    panel_id = entry.unique_id
    pending_record: dict[str, Any] | None = None
    if isinstance(panel_id, str) and is_valid_discovery_id(panel_id):
        try:
            store = await async_load_pending_webview_ownership(hass)
            pending_record = store.get(panel_id)
        except Exception:
            _LOGGER.debug(
                "Could not read pending WebView ownership for %s",
                entry.title,
                exc_info=True,
            )
    if pending_record is not None and _should_replace_mirrored(
        entry_record if isinstance(entry_record, Mapping) else None, pending_record
    ):
        return pending_record
    return entry_record


async def async_clear_pending_webview_ownership(
    hass: HomeAssistant, panel_id: str | None
) -> None:
    """Best-effort cleanup of a panel's durable pending copy after removal resolves."""
    if not isinstance(panel_id, str) or not is_valid_discovery_id(panel_id):
        return
    try:
        store = await async_load_pending_webview_ownership(hass)
        await store.async_pop(panel_id)
    except Exception:
        _LOGGER.debug(
            "Could not clear pending WebView ownership for %s",
            panel_id,
            exc_info=True,
        )


async def async_ack_webview_ownership_on_session(
    hass: HomeAssistant, entry: ConfigEntry, revision: int, panel_id: str
) -> bool:
    """Best-effort acknowledgement over the panel's managing session."""
    session = async_get_sessions(hass).get(entry.entry_id)
    if (
        session is None
        or not session_manages(session)
        or session.did != panel_id
        or entry.unique_id != panel_id
    ):
        return False
    try:
        await async_manage(
            hass,
            session,
            "webview.observe",
            args={"ack_revision": revision, "ack_panel_id": panel_id},
        )
    except Exception:
        return False
    return True


async def async_ack_webview_ownership_on_client(
    client: HaPaneldClient, revision: int, panel_id: str
) -> bool:
    """Best-effort acknowledgement over HTTP during pre-session setup."""
    try:
        await client.async_ack_webview_ownership(revision, panel_id)
    except Exception:
        return False
    return True


async def async_mirror_and_ack_webview_ownership(
    hass: HomeAssistant,
    ownership: object,
    *,
    entry: ConfigEntry | None = None,
    discovery_id: str | None = None,
    client: HaPaneldClient | None = None,
) -> bool:
    """Mirror ownership durably and acknowledge if the panel still marks it pending."""
    mirrored, revision, panel_id = await async_mirror_webview_ownership(
        hass, ownership, entry=entry, discovery_id=discovery_id
    )
    if not mirrored or panel_id is None:
        return False
    parsed = parse_webview_ownership(ownership)
    if parsed is None or parsed.get("mirror_pending") is not True:
        return True
    target_entry = entry if entry is not None else _entry_for_panel_id(hass, panel_id)
    if target_entry is not None and await async_ack_webview_ownership_on_session(
        hass, target_entry, revision, panel_id
    ):
        return True
    if client is not None:
        await async_ack_webview_ownership_on_client(client, revision, panel_id)
    return True
