"""Own the shared local account and one managed refresh grant per panel entry."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from homeassistant.auth.const import GROUP_ID_USER
from homeassistant.auth.models import TOKEN_TYPE_NORMAL, RefreshToken, User
from homeassistant.config_entries import STORAGE_VERSION_MINOR, ConfigEntry
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError

from .const import (
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    DOMAIN,
)
from .identity_records import _panel_did
from .local_account_transport import async_bind_local_account
from .removed_panels import async_load_removed_panels, async_remember_removed_panel
from .runtime import DATA_LOCAL_ACCOUNTS
from .wire_values import is_valid_discovery_id

_LOGGER = logging.getLogger(__name__)

_STORAGE_KEY = f"{DOMAIN}.local_account"
_ACCOUNT_NAME = "Panel Assistant"
_MAX_BINDINGS = 1024
_MAX_DOCUMENT_BYTES = 1024 * 1024
_MAX_AUTH_BYTES = 16 * 1024 * 1024
_AUTH_TIMEOUT = 4.0


@dataclass(frozen=True, slots=True)
class LocalAccountBinding:
    """The exact authentication identities for a managed panel."""

    previous_user_id: str
    previous_refresh_id: str
    user_id: str
    refresh_id: str
    active: bool


@dataclass(frozen=True, slots=True)
class _Enrollment:
    previous_user_id: str
    previous_refresh_id: str
    client_id: str
    marker: str
    refresh_id: str | None = None
    status: Literal["pending", "active", "discarding"] = "pending"
    did: str | None = None


def _read_store(path: Path, key: str, maximum: int, minor: int = 1) -> dict[str, Any]:
    with path.open("rb") as file:
        raw = file.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("Storage is too large")
    envelope = json.loads(raw)
    if (
        envelope["key"] != key
        or envelope["version"] != 1
        or envelope.get("minor_version", 1) != minor
        or not isinstance(data := envelope["data"], dict)
    ):
        raise ValueError("Unsupported storage")
    return data


def _identifier(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 128


def _load_bindings(
    path: Path,
) -> tuple[str | None, str | None, dict[str, _Enrollment]] | None:
    try:
        document = _read_store(path, _STORAGE_KEY, _MAX_DOCUMENT_BYTES)
        user_id = document["user_id"]
        creation_name = document.get("creation_name")
        bindings = document["bindings"]
        if (
            not isinstance(bindings, dict)
            or len(bindings) > _MAX_BINDINGS
            or (user_id is None and (creation_name is None or bindings))
            or (user_id is not None and not _identifier(user_id))
            or (
                creation_name is not None
                and (
                    not isinstance(creation_name, str)
                    or not re.fullmatch(
                        rf"{_ACCOUNT_NAME} [0-9a-f]{{32}}", creation_name
                    )
                )
            )
        ):
            return None
        enrollments = {}
        seen_refresh_ids = set()
        seen_markers = set()
        for entry_id, data in bindings.items():
            row = _Enrollment(**data)
            if (
                not _identifier(entry_id)
                or not _identifier(row.previous_user_id)
                or row.previous_user_id == user_id
                or not _identifier(row.previous_refresh_id)
                or not _identifier(row.marker)
                or row.marker in seen_markers
                or not isinstance(row.client_id, str)
                or not 0 < len(row.client_id) <= 1024
                or (
                    row.did is not None
                    and (
                        not isinstance(row.did, str)
                        or not is_valid_discovery_id(row.did)
                    )
                )
                or row.status not in {"pending", "active", "discarding"}
                or (row.status == "active" and row.refresh_id is None)
                or (
                    row.refresh_id is not None
                    and (
                        not _identifier(row.refresh_id)
                        or row.refresh_id == row.previous_refresh_id
                        or row.refresh_id in seen_refresh_ids
                    )
                )
            ):
                return None
            seen_markers.add(row.marker)
            if row.refresh_id is not None:
                seen_refresh_ids.add(row.refresh_id)
            enrollments[entry_id] = row
        return user_id, creation_name, enrollments
    except FileNotFoundError:
        return None, None, {}
    except OSError, ValueError, AttributeError, KeyError, TypeError, RecursionError:
        return None


def _observe_auth(
    path: Path,
    user_id: str,
    client_id: str | None,
    refresh_id: str | None,
    marker: str | None,
    *,
    present: bool,
    require_expiry: bool,
) -> bool:
    """Check a fresh on-disk Core snapshot and expose only the match result."""
    try:
        data = _read_store(path, "auth", _MAX_AUTH_BYTES)
        users = data["users"]
        tokens = data["refresh_tokens"]
        if not isinstance(users, list) or not isinstance(tokens, list):
            return False
        if not present:
            if refresh_id is not None:
                return all(row["id"] != refresh_id for row in tokens)
            return all(
                row["user_id"] != user_id
                or (marker is not None and row["client_name"] != marker)
                for row in tokens
            )

        if client_id is not None:
            matches = [
                row
                for row in tokens
                if row["user_id"] == user_id
                and (refresh_id is None or row["id"] == refresh_id)
                and (marker is None or row["client_name"] == marker)
                and row["token_type"] == TOKEN_TYPE_NORMAL
                and row["client_id"] == client_id
                and (not require_expiry or type(row.get("expire_at")) in (int, float))
            ]
            if len(matches) != 1:
                return False

        return any(
            row["id"] == user_id
            and row["is_active"] is True
            and (client_id is not None or row["name"] == marker)
            and (
                marker is None
                or (
                    row["local_only"] is True
                    and row["is_owner"] is False
                    and row["system_generated"] is False
                    and row["group_ids"] == [GROUP_ID_USER]
                )
            )
            for row in users
        )
    except OSError, ValueError, AttributeError, KeyError, TypeError, RecursionError:
        return False


def _deletion_saved(auth_path: Path, user_id: str, active: set[str]) -> bool:
    """Do not lose custody if Core restarts before its delayed writes settle."""
    try:
        auth = _read_store(auth_path, "auth", _MAX_AUTH_BYTES)
        if any(user["id"] == user_id for user in auth["users"]) or any(
            grant["user_id"] == user_id for grant in auth["refresh_tokens"]
        ):
            return False
        if not active:
            return True
        key = "core.config_entries"
        entries = _read_store(
            auth_path.with_name(key), key, _MAX_AUTH_BYTES, STORAGE_VERSION_MINOR
        )
        return all(
            entry["data"].get(CONF_LOCAL_ACCOUNT_SETUP_DID) is None
            for entry in entries["entries"]
            if entry["entry_id"] in active
        )
    except OSError, ValueError, AttributeError, KeyError, TypeError, RecursionError:
        return False


def _managed_user(user: User) -> bool:
    return (
        user.is_active
        and user.local_only
        and not user.is_admin
        and not user.is_owner
        and not user.system_generated
        and [group.id for group in user.groups] == [GROUP_ID_USER]
    )


class LocalAccounts:
    """Persist ownership before issuing or admitting managed credentials."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store = Store[dict[str, Any]](
            hass, 1, _STORAGE_KEY, private=True, atomic_writes=True
        )
        self._auth_path = Path(hass.config.path(".storage", "auth"))
        self._lock = asyncio.Lock()
        self._loaded = False
        self._recovery_started = False
        self._available = False
        self._user_id: str | None = None
        self._creation_name: str | None = None
        self._bindings: dict[str, _Enrollment] = {}

    async def async_load(self, *, recover: bool = True) -> None:
        async with self._lock:
            if not self._loaded:
                state = await self.hass.async_add_executor_job(
                    _load_bindings, Path(self._store.path)
                )
                if state is not None:
                    self._user_id, self._creation_name, self._bindings = state
                    self._available = True
                self._loaded = True
            if self._recovery_started or not recover:
                return
            self._recovery_started = True
            interrupted = tuple(
                entry_id
                for entry_id, row in self._bindings.items()
                if row.status == "discarding"
                or not self._entry_retains_binding(entry_id, row)
            )
            if interrupted:
                self.hass.async_create_background_task(
                    self._async_recover_discards(interrupted),
                    "Panel Assistant managed grant cleanup",
                    eager_start=False,
                )

    def _entry_retains_binding(self, entry_id: str, row: _Enrollment) -> bool:
        entry = self.hass.config_entries.async_get_entry(entry_id)
        return entry is not None and (
            entry.data.get(CONF_LOCAL_ACCOUNT_SETUP_DID) is not None
            or (
                row.refresh_id is not None
                and row.refresh_id == entry.data.get(CONF_LOCAL_ACCOUNT_REFRESH_ID)
            )
        )

    async def _async_recover_discards(self, entry_ids: tuple[str, ...]) -> None:
        for entry_id in entry_ids:
            async with self._lock:
                row = self._bindings.get(entry_id)
                if row is not None and (
                    row.status == "discarding"
                    or not self._entry_retains_binding(entry_id, row)
                ):
                    await self._discard(entry_id, row)

    async def async_recover_removed_panel(self, did: str) -> None:
        """Retry an interrupted Remove when the owner asks to re-add that panel."""
        async with self._lock:
            for entry_id, row in tuple(self._bindings.items()):
                if (
                    row.did == did
                    and self.hass.config_entries.async_get_entry(entry_id) is None
                ):
                    if not await self._async_record_removal(did):
                        return
                    await self._discard(entry_id, row, removal_recorded=True)

    async def _async_record_removal(self, did: str) -> bool:
        removed = await async_load_removed_panels(self.hass)
        return await removed.async_add(did, managed=True)

    def manages_user(self, user_id: str) -> bool:
        """Reserve the stored user ID for exact managed bindings."""
        return self._user_id == user_id

    def binding(self, entry_id: str) -> LocalAccountBinding | None:
        """Expose only fully identified pending and active bindings."""
        row = self._bindings.get(entry_id)
        if (
            self._user_id is None
            or row is None
            or row.refresh_id is None
            or row.status == "discarding"
        ):
            return None
        return LocalAccountBinding(
            row.previous_user_id,
            row.previous_refresh_id,
            self._user_id,
            row.refresh_id,
            row.status == "active",
        )

    async def _commit(
        self,
        user_id: str | None,
        bindings: dict[str, _Enrollment],
        *,
        creation_name: str | None = None,
    ) -> bool:
        creation_name = creation_name or self._creation_name

        async def write() -> bool:
            if self.hass.state in {CoreState.stopping, CoreState.final_write}:
                return False
            # Core 2027.1 (#195133) raises a failed write that earlier Cores
            # logged; it may follow the rename, so the readback decides.
            with suppress(WriteError):
                await self._store.async_save(
                    {
                        "user_id": user_id,
                        "creation_name": creation_name,
                        "bindings": {key: asdict(row) for key, row in bindings.items()},
                    }
                )
            verified = await self.hass.async_add_executor_job(
                _load_bindings, Path(self._store.path)
            )
            if verified != (user_id, creation_name, bindings):
                return False
            self._user_id = user_id
            self._creation_name = creation_name
            self._bindings = bindings
            return True

        # Keep the lock until the atomic write and its readback both settle.
        task = self.hass.async_create_task(write(), eager_start=False)
        cancelled = None
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError as err:
                cancelled = err
        result = task.result()
        if cancelled is not None:
            raise cancelled
        return result

    async def _wait_auth(
        self,
        user_id: str,
        client_id: str | None,
        refresh_id: str | None,
        marker: str | None = None,
        *,
        present: bool = True,
        require_expiry: bool = False,
        retry_user: User | None = None,
    ) -> bool:
        retry_at = self.hass.loop.time() + _AUTH_TIMEOUT / 2
        try:
            async with asyncio.timeout(_AUTH_TIMEOUT):
                # Core emits no event after saving its delayed auth changes.
                while not await self.hass.async_add_executor_job(
                    lambda: _observe_auth(
                        self._auth_path,
                        user_id,
                        client_id,
                        refresh_id,
                        marker,
                        present=present,
                        require_expiry=require_expiry,
                    )
                ):
                    if (
                        retry_user is not None
                        and self.hass.loop.time() >= retry_at
                        and self.hass.state
                        not in {CoreState.stopping, CoreState.final_write}
                    ):
                        # A fieldless update reschedules Core's auth save.
                        await self.hass.auth.async_update_user(retry_user)
                        retry_user = None
                    await asyncio.sleep(0.1)
        except TimeoutError:
            return False
        return True

    async def async_reconcile_deleted_user(self) -> None:
        """Complete interrupted activation before reporting lost sign-ins."""
        async with self._lock:
            if (
                self._user_id
                and await self.hass.auth.async_get_user(self._user_id) is None
            ):
                self._restore_custody(self._user_id)

    def _restore_custody(self, user_id: str) -> set[str]:
        active = set()
        for entry_id, row in self._bindings.items():
            entry = self.hass.config_entries.async_get_entry(entry_id)
            if row.status == "active" and entry is not None:
                active.add(entry_id)
                if entry.data.get(CONF_LOCAL_ACCOUNT_SETUP_DID) is not None:
                    async_bind_local_account(self.hass, entry, user_id, row.refresh_id)
        return active

    async def _can_retire(self, user_id: str) -> bool:
        active = self._restore_custody(user_id)
        for entry_id, row in self._bindings.items():
            if (
                row.did is not None
                and self.hass.config_entries.async_get_entry(entry_id) is None
                and not await self._async_record_removal(row.did)
            ):
                return False
        try:
            async with asyncio.timeout(_AUTH_TIMEOUT):
                while not await self.hass.async_add_executor_job(  # noqa: ASYNC110 - Core has no post-save event
                    _deletion_saved, self._auth_path, user_id, active
                ):
                    await asyncio.sleep(0.1)
        except TimeoutError:
            return False
        return True

    async def _async_user(self) -> User | None:
        auth = self.hass.auth
        if self._user_id is not None:
            if (user := await auth.async_get_user(self._user_id)) is not None:
                return await self._async_name_managed_user(user)
            if not await self._can_retire(self._user_id):
                return None

        users = await auth.async_get_users()
        if not any(user.is_owner for user in users):
            return None

        creation_name = self._creation_name if self._user_id is None else None
        if creation_name is None:
            # Core allocates the ID when creating the user. Record an exact
            # random name first so an interrupted create can recover that user.
            creation_name = f"{_ACCOUNT_NAME} {uuid4().hex}"
            if not await self._commit(None, {}, creation_name=creation_name):
                return None

        matches = [user for user in users if user.name == creation_name]
        if len(matches) > 1:
            return None
        if matches:
            user = matches[0]
        else:
            user = await auth.async_create_user(
                creation_name, group_ids=[GROUP_ID_USER], local_only=True
            )
        durable = await self._wait_auth(user.id, None, None, creation_name)
        if (
            await auth.async_get_user(user.id) is not user
            or user.name != creation_name
            or not _managed_user(user)
            or user.credentials
            or user.refresh_tokens
        ):
            return None
        if not durable:
            # Retry a failed delayed Core save without creating another user.
            await auth.async_update_user(user, name=creation_name)
            return None
        if not await self._commit(user.id, {}):
            return None
        return await self._async_name_managed_user(user)

    async def _async_name_managed_user(self, user: User) -> User | None:
        if not _managed_user(user):
            return None
        # The temporary name remains in the journal so a crash between recording
        # the ID and renaming can finish the same rename on the next attempt.
        if self._creation_name is not None and user.name == self._creation_name:
            await self.hass.auth.async_update_user(user, name=_ACCOUNT_NAME)
        return user

    def _find_refresh(
        self, user: User, row: _Enrollment
    ) -> tuple[RefreshToken | None, bool]:
        # Before a refresh ID has been committed, the journal marker identifies
        # any grant Core created before we were interrupted.
        matches = [
            refresh
            for refresh in user.refresh_tokens.values()
            if (row.refresh_id is None or row.refresh_id == refresh.id)
            and row.marker == refresh.client_name
            and row.client_id == refresh.client_id
            and refresh.token_type == TOKEN_TYPE_NORMAL
        ]
        return (matches[0] if len(matches) == 1 else None), len(matches) > 1

    async def _durable_setup_client(self, refresh: RefreshToken) -> str | None:
        client_id = refresh.client_id
        if (
            not self._available
            or self.hass.state in {CoreState.stopping, CoreState.final_write}
            or refresh.user.id == self._user_id
            or refresh.token_type != TOKEN_TYPE_NORMAL
            or not client_id
            or len(client_id) > 1024
            or self.hass.auth.async_get_refresh_token(refresh.id) is not refresh
            or not await self._wait_auth(refresh.user.id, client_id, refresh.id)
            or self.hass.auth.async_get_refresh_token(refresh.id) is not refresh
        ):
            return None
        return client_id

    async def async_prepare(
        self, entry_id: str, old_refresh: RefreshToken, *, did: str | None = None
    ) -> RefreshToken | None:
        """Prepare or resume a replacement for the exact authenticated session."""
        async with self._lock:
            old_user_id = old_refresh.user.id
            if not _identifier(entry_id):
                return None
            if did is not None:
                entry = self.hass.config_entries.async_get_entry(entry_id)
                if (
                    not is_valid_discovery_id(did)
                    or entry is None
                    or entry.unique_id != did
                    or entry.data.get(CONF_LOCAL_ACCOUNT_SETUP_DID) != did
                ):
                    return None

            row = self._bindings.get(entry_id)
            if row is not None and (
                row.status == "active"
                or (row.did is not None and did != row.did)
                or row.previous_user_id != old_user_id
                or (
                    row.previous_refresh_id == old_refresh.id
                    and row.client_id != old_refresh.client_id
                )
            ):
                return None
            if (client_id := await self._durable_setup_client(old_refresh)) is None:
                return None
            if row is not None:
                needs_retirement = (
                    row.status == "discarding"
                    or row.previous_refresh_id != old_refresh.id
                    or (
                        row.refresh_id is not None
                        and self.hass.auth.async_get_refresh_token(row.refresh_id)
                        is None
                    )
                )
                # Retire the old offer before replacing a missing grant or
                # preparing one for a new setup sign-in. Keep the setup grants.
                if needs_retirement and (
                    not await self._discard(entry_id, row)
                    or self.hass.auth.async_get_refresh_token(old_refresh.id)
                    is not old_refresh
                ):
                    return None
            if (user := await self._async_user()) is None:
                return None

            # Replacing a deleted user clears the old enrollment journal.
            row = self._bindings.get(entry_id)
            if row is None:
                # A replacement account starts with an empty enrollment journal.
                if len(self._bindings) >= _MAX_BINDINGS:
                    return None
                row = _Enrollment(
                    old_user_id,
                    old_refresh.id,
                    client_id,
                    f"Panel Assistant {uuid4().hex}",
                    did=did,
                )
                if not await self._commit(user.id, self._bindings | {entry_id: row}):
                    return None
            elif row.did is None and did is not None:
                row = replace(row, did=did)
                if not await self._commit(user.id, self._bindings | {entry_id: row}):
                    return None
            refresh, ambiguous = self._find_refresh(user, row)
            if ambiguous:
                return None
            if refresh is None:
                if row.refresh_id is not None:
                    # A recorded grant must match its journal metadata.
                    return None
                try:
                    refresh = await self.hass.auth.async_create_refresh_token(
                        user, client_id=client_id, client_name=row.marker
                    )
                except ValueError:
                    return None

            if not await self._wait_auth(user.id, client_id, refresh.id, row.marker):
                if (
                    row.refresh_id is None
                    and self.hass.auth.async_get_refresh_token(refresh.id) is refresh
                ):
                    # This grant was never issued. A fresh attempt can schedule
                    # another Core write after a failed delayed save.
                    self.hass.auth.async_remove_refresh_token(refresh)
                return None
            if row.refresh_id is None and not await self._commit(
                user.id,
                self._bindings | {entry_id: replace(row, refresh_id=refresh.id)},
            ):
                return None
            if (
                not _managed_user(user)
                or self.hass.auth.async_get_refresh_token(refresh.id) is not refresh
                or self.hass.auth.async_get_refresh_token(old_refresh.id)
                is not old_refresh
            ):
                return None
            return refresh

    async def async_activate(self, entry_id: str, refresh_id: str) -> bool:
        """Durably admit the exact prepared grant after the panel proves it."""
        async with self._lock:
            binding = self.binding(entry_id)
            if binding is None or binding.refresh_id != refresh_id:
                return False
            row = self._bindings[entry_id]
            if not await self._candidate_is_durable(binding, row):
                return False
            if not await self._setup_grant_expiry_is_durable(row):
                return False
            if binding.active:
                return True
            if not await self._commit(
                binding.user_id,
                self._bindings | {entry_id: replace(row, status="active")},
            ):
                return False
            return await self._candidate_is_durable(binding, row)

    async def _setup_grant_expiry_is_durable(self, row: _Enrollment) -> bool:
        # Restored panels can still share the setup grant. Enable Core's idle
        # expiry before the entry moves away from its previous sign-in.
        auth = self.hass.auth
        previous = auth.async_get_refresh_token(row.previous_refresh_id)
        if previous is None:
            return await self._wait_auth(
                row.previous_user_id,
                row.client_id,
                row.previous_refresh_id,
                present=False,
                retry_user=await auth.async_get_user(row.previous_user_id),
            )
        if (
            previous.user.id != row.previous_user_id
            or previous.token_type != TOKEN_TYPE_NORMAL
            or previous.client_id != row.client_id
        ):
            return False
        if previous.expire_at is None:
            auth.async_set_expiry(previous, enable_expiry=True)
        return await self._wait_auth(
            row.previous_user_id,
            row.client_id,
            row.previous_refresh_id,
            require_expiry=True,
            retry_user=previous.user,
        )

    async def _candidate_is_durable(
        self, binding: LocalAccountBinding, row: _Enrollment
    ) -> bool:
        user = await self.hass.auth.async_get_user(binding.user_id)
        if user is None or not _managed_user(user):
            return False
        refresh, _ = self._find_refresh(user, row)
        if refresh is None or not await self._wait_auth(
            user.id, row.client_id, binding.refresh_id, row.marker
        ):
            return False
        return _managed_user(user) and (
            self.hass.auth.async_get_refresh_token(binding.refresh_id) is refresh
        )

    async def async_remove_panel(self, entry: ConfigEntry) -> bool:
        """Save the panel's recovery record before revoking its exact grant."""
        async with self._lock:
            entry_id = entry.entry_id
            row = self._bindings.get(entry_id)
            managed = row is not None or (
                entry.data.get(CONF_LOCAL_ACCOUNT_REFRESH_ID) is not None
            )
            saved = await async_remember_removed_panel(
                self.hass, entry, managed=managed
            )
            if row is not None and row.did is None:
                did = _panel_did(entry)
                if did is not None:
                    row = replace(row, did=did)
                    if not await self._commit(
                        self._user_id, self._bindings | {entry_id: row}
                    ):
                        return False
            if managed and not saved:
                return False
            if row is None:
                # The list of sign-ins cannot be read, but the entry names its own.
                grant = entry.data.get(CONF_LOCAL_ACCOUNT_REFRESH_ID)
                if grant and (token := self.hass.auth.async_get_refresh_token(grant)):
                    self.hass.auth.async_remove_refresh_token(token)
                return not managed or self._available
            return await self._discard(
                entry_id, row, removal_recorded=True, reconcile_removed_siblings=True
            )

    async def async_discard(
        self, entry_id: str, *, refresh_id: str | None = None
    ) -> bool:
        """Revoke a replacement, keeping the shared account and other grants."""
        async with self._lock:
            row = self._bindings.get(entry_id)
            if row is None:
                return self._available
            if refresh_id is not None and (
                row.refresh_id != refresh_id or row.status == "active"
            ):
                return False
            return await self._discard(entry_id, row)

    async def async_discard_former(self, entry_id: str, did: str) -> bool:
        """Revoke the sign-in of the panel whose entry the panel `did` now has."""
        async with self._lock:
            row = self._bindings.get(entry_id)
            if row is None or row.did == did:
                return True
            return await self._discard(entry_id, row)

    async def async_discard_setup_offer(
        self, entry_id: str, setup_refresh: RefreshToken
    ) -> bool:
        """Retire an unfinished handoff after its setup user declined it."""
        async with self._lock:
            row = self._bindings.get(entry_id)
            if row is None:
                return self._available
            if (
                row.status == "active"
                or row.previous_user_id != setup_refresh.user.id
                or await self._durable_setup_client(setup_refresh) is None
            ):
                return False
            return await self._discard(entry_id, row)

    async def _discard(
        self,
        entry_id: str,
        row: _Enrollment,
        *,
        removal_recorded: bool = False,
        reconcile_removed_siblings: bool = False,
    ) -> bool:
        user_id = self._user_id
        if user_id is None:
            return False
        if row.status != "discarding" and not await self._commit(
            user_id, self._bindings | {entry_id: replace(row, status="discarding")}
        ):
            return False
        user = await self.hass.auth.async_get_user(user_id)
        entries = self.hass.config_entries
        entry_removed = entries.async_get_entry(entry_id) is None
        orphaned = not removal_recorded and entry_removed
        if (
            orphaned
            and row.did is not None
            and not await self._async_record_removal(row.did)
        ):
            return False
        if user is not None:
            refresh, ambiguous = self._find_refresh(user, row)
            if ambiguous:
                return False
            if refresh is not None:
                # Preserve an old orphan grant if the journal lost the DID
                # needed to record its removal and recover the panel.
                if orphaned and row.did is None:
                    return False
                self.hass.auth.async_remove_refresh_token(refresh)
        remaining = {
            key: value for key, value in self._bindings.items() if key != entry_id
        }
        retiring = {
            key: did
            for key, sibling in remaining.items()
            if (sibling.status == "discarding" or reconcile_removed_siblings)
            and (did := sibling.did) is not None
            and entries.async_get_entry(key) is None
        }
        # A failed recovery or auth save can leave an absent panel in the journal.
        last_binding = not remaining or (
            entry_removed and len(retiring) == len(remaining)
        )
        if user is not None and _managed_user(user) and last_binding:
            for did in retiring.values():
                if not await self._async_record_removal(did):
                    return False
            if retiring and (
                await self.hass.auth.async_get_user(user_id) is not user
                or not _managed_user(user)
                or entries.async_get_entry(entry_id) is not None
                or any(entries.async_get_entry(key) is not None for key in retiring)
            ):
                return False
            remaining_grants = tuple(user.refresh_tokens.values())
            if remaining_grants:
                _LOGGER.warning("Revoking remaining Panel Assistant account grants")
                for grant in remaining_grants:
                    self.hass.auth.async_remove_refresh_token(grant)
            # Verify the whole account on disk before forgetting retiring rows.
            if not await self._wait_auth(
                user_id, None, None, present=False, retry_user=user
            ):
                return False
            remaining.clear()
        elif not await self._wait_auth(
            user_id,
            row.client_id,
            row.refresh_id,
            row.marker,
            present=False,
        ):
            return False
        return await self._commit(user_id, remaining)


async def async_local_accounts(
    hass: HomeAssistant, *, recover: bool = True
) -> LocalAccounts:
    """Return the loaded singleton for this Home Assistant instance."""
    if (accounts := hass.data.get(DATA_LOCAL_ACCOUNTS)) is None:
        accounts = hass.data[DATA_LOCAL_ACCOUNTS] = LocalAccounts(hass)
    await accounts.async_load(recover=recover)
    return accounts
