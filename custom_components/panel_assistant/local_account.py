"""Own the shared local account and one managed refresh grant per panel entry."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from homeassistant.auth.const import GROUP_ID_USER
from homeassistant.auth.models import TOKEN_TYPE_NORMAL, RefreshToken, User
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util.hass_dict import HassKey

from .const import (
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    DOMAIN,
)

_STORAGE_KEY = f"{DOMAIN}.local_account"
_MAX_BINDINGS = 1024
_MAX_DOCUMENT_BYTES = 1024 * 1024
_MAX_AUTH_BYTES = 16 * 1024 * 1024
_AUTH_TIMEOUT = 4.0
_DATA = HassKey["LocalAccounts"](_STORAGE_KEY)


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


def _read_store(path: Path, key: str, maximum: int) -> dict[str, Any]:
    with path.open("rb") as file:
        raw = file.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("Storage is too large")
    envelope = json.loads(raw)
    if (
        envelope["key"] != key
        or envelope["version"] != 1
        or envelope.get("minor_version", 1) != 1
        or not isinstance(data := envelope["data"], dict)
    ):
        raise ValueError("Unsupported storage")
    return data


def _identifier(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 128


def _load_bindings(
    path: Path,
) -> tuple[str | None, dict[str, _Enrollment]] | None:
    try:
        document = _read_store(path, _STORAGE_KEY, _MAX_DOCUMENT_BYTES)
        user_id = document["user_id"]
        bindings = document["bindings"]
        if (
            not _identifier(user_id)
            or not isinstance(bindings, dict)
            or len(bindings) > _MAX_BINDINGS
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
        return user_id, enrollments
    except FileNotFoundError:
        return None, {}
    except OSError, ValueError, AttributeError, KeyError, TypeError, RecursionError:
        return None


def _observe_auth(
    path: Path,
    user_id: str,
    client_id: str,
    refresh_id: str | None,
    marker: str | None,
    *,
    present: bool,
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
                row["user_id"] != user_id or row["client_name"] != marker
                for row in tokens
            )

        matches = [
            row
            for row in tokens
            if row["user_id"] == user_id
            and (refresh_id is None or row["id"] == refresh_id)
            and (marker is None or row["client_name"] == marker)
            and row["token_type"] == TOKEN_TYPE_NORMAL
            and row["client_id"] == client_id
        ]
        return len(matches) == 1 and any(
            row["id"] == user_id
            and row["is_active"] is True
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
        self._available = False
        self._user_id: str | None = None
        self._created_user: User | None = None
        self._bindings: dict[str, _Enrollment] = {}

    async def async_load(self) -> None:
        async with self._lock:
            if self._loaded:
                return
            state = await self.hass.async_add_executor_job(
                _load_bindings, Path(self._store.path)
            )
            if state is not None:
                self._user_id, self._bindings = state
                self._available = True
            self._loaded = True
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

    async def _commit(self, user_id: str, bindings: dict[str, _Enrollment]) -> bool:
        async def write() -> bool:
            if self.hass.state in {CoreState.stopping, CoreState.final_write}:
                return False
            await self._store.async_save(
                {
                    "user_id": user_id,
                    "bindings": {key: asdict(row) for key, row in bindings.items()},
                }
            )
            verified = await self.hass.async_add_executor_job(
                _load_bindings, Path(self._store.path)
            )
            if verified != (user_id, bindings):
                return False
            self._user_id = user_id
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
        client_id: str,
        refresh_id: str | None,
        marker: str | None = None,
        *,
        present: bool = True,
    ) -> bool:
        try:
            async with asyncio.timeout(_AUTH_TIMEOUT):
                # Core does not emit an event when its delayed auth save completes.
                while not await self.hass.async_add_executor_job(  # noqa: ASYNC110
                    lambda: _observe_auth(
                        self._auth_path,
                        user_id,
                        client_id,
                        refresh_id,
                        marker,
                        present=present,
                    )
                ):
                    await asyncio.sleep(0.1)
        except TimeoutError:
            return False
        return True

    async def _async_user(self) -> User | None:
        auth = self.hass.auth
        if self._user_id is not None:
            if (user := await auth.async_get_user(self._user_id)) is not None:
                return user if _managed_user(user) else None
            if self._bindings:
                return None

        if self._created_user is None:
            if not any(user.is_owner for user in await auth.async_get_users()):
                return None
            self._created_user = await auth.async_create_user(
                "Panel Assistant", group_ids=[GROUP_ID_USER], local_only=True
            )
        user = self._created_user
        if not _managed_user(user) or not await self._commit(user.id, {}):
            return None
        self._created_user = None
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

    async def async_prepare(
        self, entry_id: str, old_refresh: RefreshToken
    ) -> RefreshToken | None:
        """Prepare or resume a replacement for the exact authenticated session."""
        async with self._lock:
            client_id = old_refresh.client_id
            old_user_id = old_refresh.user.id
            if (
                not self._available
                or self.hass.state in {CoreState.stopping, CoreState.final_write}
                or not _identifier(entry_id)
                or old_user_id == self._user_id
                or old_refresh.token_type != TOKEN_TYPE_NORMAL
                or not client_id
                or len(client_id) > 1024
                or self.hass.auth.async_get_refresh_token(old_refresh.id)
                is not old_refresh
            ):
                return None

            row = self._bindings.get(entry_id)
            if row is not None and row.status == "discarding":
                if not await self._discard(entry_id, row):
                    return None
                row = None
            if row is not None and (
                row.status == "active"
                or row.previous_user_id != old_user_id
                or row.previous_refresh_id != old_refresh.id
                or row.client_id != client_id
            ):
                return None
            if row is None and len(self._bindings) >= _MAX_BINDINGS:
                return None
            if not await self._wait_auth(old_user_id, client_id, old_refresh.id):
                return None
            if (
                self.hass.auth.async_get_refresh_token(old_refresh.id)
                is not old_refresh
            ):
                return None
            if (user := await self._async_user()) is None:
                return None

            if row is None:
                row = _Enrollment(
                    old_user_id,
                    old_refresh.id,
                    client_id,
                    f"Panel Assistant {uuid4().hex}",
                )
                if not await self._commit(user.id, self._bindings | {entry_id: row}):
                    return None
            refresh, ambiguous = self._find_refresh(user, row)
            if ambiguous:
                return None
            if refresh is None:
                if row.refresh_id is not None:
                    # An issued grant has gone away. An explicit discard must
                    # retire its binding before a new grant can be issued.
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
            if binding.active:
                return True
            if not await self._commit(
                binding.user_id,
                self._bindings | {entry_id: replace(row, status="active")},
            ):
                return False
            return await self._candidate_is_durable(binding, row)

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

    async def async_retire_previous(
        self, entry_id: str, *, can_retire: Callable[[], bool] | None = None
    ) -> bool:
        """Retire the exact old grant once the caller confirms the active cutover."""
        async with self._lock:
            binding = self.binding(entry_id)
            if binding is None or not binding.active:
                return False
            row = self._bindings[entry_id]
            if any(
                other.previous_refresh_id == binding.previous_refresh_id
                and other.status != "active"
                for other in self._bindings.values()
            ):
                return False
            if not await self._candidate_is_durable(binding, row):
                return False
            previous = self.hass.auth.async_get_refresh_token(
                binding.previous_refresh_id
            )
            if previous is not None:
                if (
                    previous.user.id != binding.previous_user_id
                    or previous.token_type != TOKEN_TYPE_NORMAL
                    or previous.client_id != row.client_id
                    or can_retire is None
                    or not can_retire()
                ):
                    return False
                self.hass.auth.async_remove_refresh_token(previous)
            return await self._wait_auth(
                binding.previous_user_id,
                row.client_id,
                binding.previous_refresh_id,
                present=False,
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

    async def _discard(self, entry_id: str, row: _Enrollment) -> bool:
        user_id = self._user_id
        if user_id is None:
            return False
        if row.status != "discarding" and not await self._commit(
            user_id, self._bindings | {entry_id: replace(row, status="discarding")}
        ):
            return False
        if (user := await self.hass.auth.async_get_user(user_id)) is not None:
            refresh, ambiguous = self._find_refresh(user, row)
            if ambiguous:
                return False
            if refresh is not None:
                self.hass.auth.async_remove_refresh_token(refresh)
        if not await self._wait_auth(
            user_id,
            row.client_id,
            row.refresh_id,
            row.marker,
            present=False,
        ):
            return False
        return await self._commit(
            user_id,
            {key: value for key, value in self._bindings.items() if key != entry_id},
        )


async def async_local_accounts(hass: HomeAssistant) -> LocalAccounts:
    """Return the loaded singleton for this Home Assistant instance."""
    if (accounts := hass.data.get(_DATA)) is None:
        accounts = hass.data[_DATA] = LocalAccounts(hass)
    await accounts.async_load()
    return accounts


def get_local_accounts(hass: HomeAssistant) -> LocalAccounts | None:
    """Return the service after loading if it is available to synchronous callers."""
    accounts = hass.data.get(_DATA)
    return accounts if accounts is not None and accounts._loaded else None
