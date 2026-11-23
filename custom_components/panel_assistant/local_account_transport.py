"""Move a newly installed panel from its setup grant to its own managed grant."""

from __future__ import annotations

import asyncio
import json
import secrets
from typing import Final

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from homeassistant.auth.const import GROUP_ID_USER
from homeassistant.auth.models import TOKEN_TYPE_NORMAL, RefreshToken
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .const import (
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    CONF_REST_API_FALLBACK,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
)
from .local_account import LocalAccountBinding, LocalAccounts, get_local_accounts
from .transport_protocol import OUTCOME_APPLIED, OUTCOME_REFUSED
from .transport_sessions import (
    PanelSession,
    async_get_sessions,
    async_manage_outcome,
    session_manages,
)

_PROBE: Final = "local_account.probe"
_OFFER: Final = "local_account.offer"
_RUNNING: Final = "local_account_offers"


def _seal(
    session_token: str, previous_refresh: str, candidate: RefreshToken
) -> dict[str, str]:
    offer_id = secrets.token_hex(16)
    nonce = secrets.token_bytes(12)
    context = f"panel-assistant/local-account/v1:{session_token}:{offer_id}".encode(
        "ascii"
    )
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=context).derive(
        previous_refresh.encode()
    )
    payload = json.dumps(
        {
            "user_id": candidate.user.id,
            "client_id": candidate.client_id,
            "refresh_token": candidate.token,
        },
        separators=(",", ":"),
    ).encode()
    return {
        "offer_id": offer_id,
        "nonce": nonce.hex(),
        "ciphertext": AESGCM(key).encrypt(nonce, payload, context).hex(),
    }


def _managed_grant(hass: HomeAssistant, user_id: str, refresh_id: str | None) -> bool:
    if (
        refresh_id is None
        or (grant := hass.auth.async_get_refresh_token(refresh_id)) is None
    ):
        return False
    user = grant.user
    return (
        grant.token_type == TOKEN_TYPE_NORMAL
        and user.id == user_id
        and user.is_active
        and user.local_only
        and not user.system_generated
        and not user.is_admin
        and not user.is_owner
        and [group.id for group in user.groups] == [GROUP_ID_USER]
    )


def _attached_binding(
    entry: ConfigEntry, accounts: LocalAccounts | None
) -> LocalAccountBinding | None:
    binding = accounts.binding(entry.entry_id) if accounts is not None else None
    if binding is not None and (
        entry.data.get(CONF_LOCAL_ACCOUNT_SETUP_DID) is not None
        or entry.data.get(CONF_LOCAL_ACCOUNT_REFRESH_ID) == binding.refresh_id
    ):
        return binding
    return None


@callback
def panel_auth_matches(
    hass: HomeAssistant, entry: ConfigEntry, user_id: str, refresh_id: str | None
) -> bool:
    """Check the panel's own grant while preserving ordinary account bindings."""
    accounts = get_local_accounts(hass)
    bound = entry.data.get(CONF_TRANSPORT_USER_ID)
    binding = _attached_binding(entry, accounts)
    if binding is not None and bound in (binding.previous_user_id, binding.user_id):
        if binding.user_id == user_id:
            return binding.refresh_id == refresh_id and _managed_grant(
                hass, user_id, refresh_id
            )
        return not binding.active and bound == binding.previous_user_id == user_id
    if (stored := entry.data.get(CONF_LOCAL_ACCOUNT_REFRESH_ID)) is not None:
        return (
            bound == user_id
            and stored == refresh_id
            and _managed_grant(hass, user_id, refresh_id)
        )
    return bound == user_id and (accounts is None or not accounts.manages_user(user_id))


@callback
def is_retired_setup_grant(
    hass: HomeAssistant, entry: ConfigEntry, user_id: str, refresh_id: str | None
) -> bool:
    accounts = get_local_accounts(hass)
    binding = _attached_binding(entry, accounts)
    return (
        binding is not None
        and binding.active
        and binding.previous_user_id == user_id
        and binding.previous_refresh_id == refresh_id
    )


@callback
def async_release_local_account(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Detach a managed grant when an administrator chooses a different account."""
    data = dict(entry.data)
    data.pop(CONF_LOCAL_ACCOUNT_SETUP_DID, None)
    data.pop(CONF_LOCAL_ACCOUNT_REFRESH_ID, None)
    if data == entry.data:
        return
    hass.config_entries.async_update_entry(entry, data=data)
    if (accounts := get_local_accounts(hass)) is not None:
        hass.async_create_task(
            accounts.async_discard(entry.entry_id), eager_start=False
        )


def _current(hass: HomeAssistant, entry: ConfigEntry, session: PanelSession) -> bool:
    return (
        hass.config_entries.async_get_entry(entry.entry_id) is entry
        and async_get_sessions(hass).get(entry.entry_id) is session
    )


def _eligible(hass: HomeAssistant, entry: ConfigEntry, session: PanelSession) -> bool:
    return (
        _current(hass, entry, session)
        and entry.unique_id == session.did
        and entry.data.get(CONF_LOCAL_ACCOUNT_SETUP_DID) == session.did
        and entry.data.get(CONF_TRANSPORT_USER_ID) == session.user_id
        and session_manages(session)
    )


def _exclusive(hass: HomeAssistant, entry_id: str, refresh_id: str) -> bool:
    sessions = async_get_sessions(hass)
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.entry_id == entry_id:
            continue
        # Keep the last authenticated evidence for panels currently offline.
        other = sessions.get(entry.entry_id) or sessions.latest(entry.entry_id)
        if other is not None and other.connection.refresh_token_id == refresh_id:
            return False
    return True


def _finish_setup(hass: HomeAssistant, entry: ConfigEntry) -> None:
    data = dict(entry.data)
    if data.pop(CONF_LOCAL_ACCOUNT_SETUP_DID, None) is not None:
        hass.config_entries.async_update_entry(entry, data=data)


async def _offer(
    hass: HomeAssistant,
    accounts: LocalAccounts,
    entry: ConfigEntry,
    session: PanelSession,
) -> None:
    refresh_id = session.connection.refresh_token_id
    if not _eligible(hass, entry, session) or refresh_id is None:
        return
    old = hass.auth.async_get_refresh_token(refresh_id)
    if (
        old is None
        or old.user.id != session.user_id
        or not old.user.is_active
        or not old.user.is_admin
        or old.token_type != TOKEN_TYPE_NORMAL
        or not _exclusive(hass, entry.entry_id, refresh_id)
    ):
        return
    try:
        probe = await async_manage_outcome(hass, session, _PROBE, 10)
    except HomeAssistantError:
        return
    if not _eligible(hass, entry, session):
        return
    if probe.outcome != OUTCOME_APPLIED:
        binding = accounts.binding(entry.entry_id)
        may_finish = binding is None or (
            not binding.active
            and binding.previous_refresh_id == refresh_id
            and await accounts.async_discard(
                entry.entry_id, refresh_id=binding.refresh_id
            )
        )
        if may_finish and _eligible(hass, entry, session):
            _finish_setup(hass, entry)
        return
    try:
        candidate = await accounts.async_prepare(entry.entry_id, old)
        if candidate is None or not _eligible(hass, entry, session):
            return
        result = await async_manage_outcome(
            hass,
            session,
            _OFFER,
            42,
            deadline_ms=40_000,
            args=_seal(session.token, old.token, candidate),
        )
    except HomeAssistantError:
        # A replacement hello can supersede this session before its reply.
        # Only a definitive refusal on the original session disposes the offer.
        return
    if (
        result.outcome == OUTCOME_REFUSED
        and _eligible(hass, entry, session)
        and await accounts.async_discard(entry.entry_id, refresh_id=candidate.id)
        and _eligible(hass, entry, session)
    ):
        _finish_setup(hass, entry)


async def _activate(
    hass: HomeAssistant,
    accounts: LocalAccounts,
    entry: ConfigEntry,
    session: PanelSession,
    refresh_id: str,
) -> None:
    if _attached_binding(entry, accounts) is None or not await accounts.async_activate(
        entry.entry_id, refresh_id
    ):
        return
    binding = _attached_binding(entry, accounts)
    if (
        not _current(hass, entry, session)
        or binding is None
        or binding.refresh_id != refresh_id
        or entry.data.get(CONF_TRANSPORT_USER_ID)
        not in (binding.previous_user_id, binding.user_id)
    ):
        return
    data = dict(entry.data)
    data.pop(CONF_LOCAL_ACCOUNT_SETUP_DID, None)
    if data.get(CONF_TRANSPORT_USER_ID) != binding.user_id:
        data.pop(CONF_REST_API_FALLBACK, None)
    data[CONF_TRANSPORT_USER_ID] = binding.user_id
    data[CONF_LOCAL_ACCOUNT_REFRESH_ID] = binding.refresh_id
    if data != entry.data:
        hass.config_entries.async_update_entry(entry, data=data)
    await accounts.async_retire_previous(
        entry.entry_id,
        can_retire=lambda: (
            _current(hass, entry, session)
            and entry.data.get(CONF_LOCAL_ACCOUNT_REFRESH_ID) == refresh_id
            and _exclusive(hass, entry.entry_id, binding.previous_refresh_id)
        ),
    )


@callback
def async_local_account_hello(
    hass: HomeAssistant, entry: ConfigEntry, session: PanelSession
) -> None:
    """Resume a handoff only after the authenticated hello was accepted."""
    accounts = get_local_accounts(hass)
    if accounts is None:
        return
    binding = _attached_binding(entry, accounts)
    if (
        binding is not None
        and binding.user_id == session.user_id
        and binding.refresh_id == session.connection.refresh_token_id
    ):
        hass.async_create_task(
            _activate(hass, accounts, entry, session, binding.refresh_id),
            eager_start=False,
        )
        return
    if not _eligible(hass, entry, session):
        return

    running: dict[str, asyncio.Task[None]] = hass.data[DOMAIN].setdefault(_RUNNING, {})
    previous = running.get(entry.entry_id)
    if previous is not None:
        previous.cancel()
    task = hass.async_create_task(
        _offer(hass, accounts, entry, session), eager_start=False
    )
    running[entry.entry_id] = task

    def clear(finished: asyncio.Task[None]) -> None:
        if running.get(entry.entry_id) is finished:
            running.pop(entry.entry_id)

    task.add_done_callback(clear)
