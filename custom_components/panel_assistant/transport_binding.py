"""Which Home Assistant account may hold a panel's session.

An entry not yet bound to an account is bound by the first ``hello`` for its
panel's identity from a live account that is not one of Home Assistant's own,
so an install never stops to ask. A panel that says ``hello`` before its entry
exists has that account remembered for up to ``BINDING_REQUEST_TTL``; the entry
the add-panel flow then creates is bound to it if it still exists, is active and
is not one of Home Assistant's own. Every other account's ``hello`` is refused;
one from another live account raises a Repairs issue, and only an administrator
confirming it moves the panel to that account.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final

from homeassistant.auth.models import User
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from .const import (
    CONF_REST_API_FALLBACK,
    CONF_SESSION_WRITES,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
    help_url,
)
from .identity_records import has_local_account_custody
from .panel_names import panel_display_name, sidebar_url
from .transport_protocol import (
    ERR_PANEL_USER_MISMATCH,
    REASON_BINDING_CHANGED,
)
from .transport_sessions import async_get_sessions

# The account a panel asked to connect as before it had a config entry at all,
# kept so that adding the panel binds that account at once, rather than leaving
# the panel to wait for its next retry.
DATA_BINDING_REQUESTS: Final = "binding_requests"

# The Repairs issue raised when another account asks for a bound panel: someone
# asking to take it over, which must never read as routine.
ISSUE_PANEL_USER_MISMATCH: Final = ERR_PANEL_USER_MISMATCH
ISSUE_DATA_ENTRY_ID: Final = "entry_id"
ISSUE_DATA_USER_ID: Final = "user_id"
ISSUE_DATA_FORMER_SETUP: Final = "former_setup"


# ---------------------------------------------------------------------------
# Binding. A new panel binds its own account; a change of account is confirmed.

# A panel that asks before it has a config entry is remembered for this long, so
# that adding it binds the account it asked as. Long enough to cover
# setting a panel up and then adding it, short enough that an account which
# asked in some earlier session is not bound as though it were asking now.
BINDING_REQUEST_TTL: Final = timedelta(minutes=30)
MAX_BINDING_REQUESTS: Final = 16


def binding_issue_id(entry_id: str) -> str:
    """Return the Repairs issue ID that asks about an entry's user."""
    return f"{ISSUE_PANEL_USER_MISMATCH}_{entry_id}"


@callback
def _may_ask_to_bind(hass: HomeAssistant, connection: ActiveConnection) -> bool:
    """Return whether this connection's account may be bound at all.

    A removed user's socket survives its removal, but its refresh token does
    not. Such a connection, and Home Assistant's own accounts, may not even ask.
    """
    from .local_account import get_local_accounts

    accounts = get_local_accounts(hass)
    return (
        (accounts is None or not accounts.manages_user(connection.user.id))
        and not connection.user.system_generated
        and connection.refresh_token_id is not None
        and hass.auth.async_get_refresh_token(connection.refresh_token_id) is not None
    )


@dataclass(frozen=True, slots=True)
class BindingRequest:
    """An ordinary user's recent hello before an entry exists."""

    user_id: str
    asked_at: datetime
    setup_proof: str | None = field(repr=False)
    refresh_id: str | None = field(repr=False)


@callback
def async_record_binding_request(
    hass: HomeAssistant,
    did: str,
    user_id: str,
    *,
    setup_proof: str | None = None,
    refresh_id: str | None = None,
) -> None:
    """Remember the account a panel asked to connect as before binding."""
    requests: dict[str, BindingRequest] = hass.data.setdefault(DOMAIN, {}).setdefault(
        DATA_BINDING_REQUESTS, {}
    )
    if setup_proof is None:
        pending = async_fresh_binding_request(hass, did)
        if pending is not None and pending.setup_proof is not None:
            # Ordinary retries cannot displace or renew a pending recovery grant.
            return
    requests[did] = BindingRequest(user_id, dt_util.utcnow(), setup_proof, refresh_id)
    for stale in sorted(requests, key=lambda panel: requests[panel].asked_at)[
        :-MAX_BINDING_REQUESTS
    ]:
        del requests[stale]


@callback
def async_fresh_binding_request(
    hass: HomeAssistant, did: str | None
) -> BindingRequest | None:
    """Return a recent request and its optional exact setup-read grant."""
    if did is None:
        return None
    requests: dict[str, BindingRequest] = hass.data.get(DOMAIN, {}).get(
        DATA_BINDING_REQUESTS, {}
    )
    record = requests.get(did)
    if record is not None and dt_util.utcnow() - record.asked_at > BINDING_REQUEST_TTL:
        del requests[did]
        return None
    return record


@callback
def async_binding_request(hass: HomeAssistant, did: str | None) -> str | None:
    """Return the account a panel asked to connect as, while that is still fresh."""
    record = async_fresh_binding_request(hass, did)
    return record.user_id if record is not None else None


async def async_confirmable_user(
    hass: HomeAssistant, user_id: str | None
) -> User | None:
    """The account an administrator may still bind: present, active, not Core's."""
    user = await hass.auth.async_get_user(user_id) if user_id else None
    if user is None or not user.is_active or user.system_generated:
        return None
    return user


@callback
def async_discard_binding_request(hass: HomeAssistant, did: str | None) -> None:
    """Forget a request the add-panel flow has now put to an administrator."""
    if did is None:
        return
    hass.data.get(DOMAIN, {}).get(DATA_BINDING_REQUESTS, {}).pop(did, None)


@callback
def async_raise_binding_issue(
    hass: HomeAssistant,
    entry: ConfigEntry,
    user_id: str,
    *,
    former_setup: bool = False,
) -> None:
    """Ask an administrator whether this user may connect as the entry's panel."""
    from .foreign_ha import async_clear_foreign_ha_issue

    async_clear_foreign_ha_issue(hass, entry.entry_id)
    issue_id = binding_issue_id(entry.entry_id)
    data: dict[str, str | int | float | None] = {
        ISSUE_DATA_ENTRY_ID: entry.entry_id,
        ISSUE_DATA_USER_ID: user_id,
    }
    if former_setup:
        data[ISSUE_DATA_FORMER_SETUP] = True
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    if issue is not None and issue.data != data:
        # Replacing an issue keeps its dismissal, and any signed-in user may
        # dismiss one. A request from someone new must be seen again.
        ir.async_delete_issue(hass, DOMAIN, issue_id)
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        data=data,
        is_fixable=True,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_PANEL_USER_MISMATCH,
        learn_more_url=help_url("repair", issue=ISSUE_PANEL_USER_MISMATCH),
        translation_placeholders={
            "panel": panel_display_name(hass, entry),
            "configure_url": sidebar_url(entry.entry_id, "configure", "cfg-ha-oauth"),
            "learn_more_url": help_url("repair", issue=ISSUE_PANEL_USER_MISMATCH),
        },
    )


@callback
def async_delete_binding_issue(
    hass: HomeAssistant,
    entry_id: str,
    user_id: str | None = None,
    *,
    also_former_setup: bool = False,
) -> None:
    """Delete a matching binding request, including obsolete setup Recovery."""
    issue_id = binding_issue_id(entry_id)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    if issue is None:
        return
    data = issue.data or {}
    if (
        user_id is None
        or data.get(ISSUE_DATA_USER_ID) == user_id
        or (also_former_setup and data.get(ISSUE_DATA_FORMER_SETUP) is True)
    ):
        ir.async_delete_issue(hass, DOMAIN, issue_id)


@callback
def async_bind_user(
    hass: HomeAssistant,
    entry: ConfigEntry,
    user_id: str,
    *,
    release_local_account: bool = False,
    preserve_setup: bool = False,
) -> None:
    """Bind an entry to a user, preserving eligibility on its fresh setup bind."""
    from .local_account_transport import async_release_local_account
    from .repairs_not_signed_in import managed_user_deleted_issue_id

    bound = entry.data.get(CONF_TRANSPORT_USER_ID)
    if release_local_account or (
        bound != user_id
        and (
            bound is not None
            or (has_local_account_custody(entry) and not preserve_setup)
        )
    ):
        async_release_local_account(hass, entry)
        ir.async_delete_issue(
            hass, DOMAIN, managed_user_deleted_issue_id(entry.entry_id)
        )
    sessions = async_get_sessions(hass)
    session = sessions.get(entry.entry_id)
    if session is not None and session.user_id != user_id:
        sessions.close(session, REASON_BINDING_CHANGED)
    if entry.data.get(CONF_TRANSPORT_USER_ID) != user_id:
        data = dict(entry.data)
        if CONF_REST_API_FALLBACK in data:
            del data[CONF_REST_API_FALLBACK]
            data[CONF_SESSION_WRITES] = True
        data[CONF_TRANSPORT_USER_ID] = user_id
        hass.config_entries.async_update_entry(entry, data=data)
    async_delete_binding_issue(hass, entry.entry_id, user_id)


@callback
def async_unbind_user(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Forget an entry's account, so the panel's next hello binds its own."""
    from .local_account_transport import async_release_local_account

    async_release_local_account(hass, entry)
    if CONF_TRANSPORT_USER_ID in entry.data:
        data = dict(entry.data)
        del data[CONF_TRANSPORT_USER_ID]
        if CONF_REST_API_FALLBACK in data:
            del data[CONF_REST_API_FALLBACK]
            data[CONF_SESSION_WRITES] = True
        hass.config_entries.async_update_entry(entry, data=data)
