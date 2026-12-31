"""Say so when a panel answers polls but never connects to Home Assistant.

A panel whose sign-in never finished answers its health, so it looks online,
yet it has no session: its device card stays at the static entities and its
sidebar page never loads. Nothing else would tell the owner why. A panel that
is signed in and still cannot connect is on a network that stops it reaching
Home Assistant, and is told the address and port it needs instead. One that
reports it refuses the certificate Home Assistant presented is told that, and
neither of the others; Panel Assistant hands it the certificate over ADB when
it can (``ha_certificate_recovery.py``), and tells the owner what to do when it
cannot. A panel that says Home Assistant refused its sign-in is told that, even
while its session is still open.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from yarl import URL

from .const import (
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
    help_url,
)
from .ha_certificate_recovery import async_get_certificate_recovery
from .issue_ids import (
    ISSUE_MANAGED_USER_DELETED,
    foreign_ha_issue_id,
    managed_user_deleted_issue_id,
)
from .local_account import async_local_accounts
from .panel_names import panel_display_name
from .saved_account import panel_needs_tls_1_3_update

ISSUE_NOT_SIGNED_IN = "not_signed_in"
# The same Repair when the panel says Home Assistant refused its sign-in.
ISSUE_SIGN_IN_REFUSED = "sign_in_refused"
ISSUE_CANNOT_REACH_HOME_ASSISTANT = "cannot_reach_home_assistant"
# The same Repair when an Android 8/9 panel needs the TLS 1.3 app update.
ISSUE_TLS_1_3_APP_UPDATE_REQUIRED = "tls_1_3_app_update_required"
ISSUE_CERTIFICATE_UNTRUSTED = "ha_certificate_untrusted"
# The same Repair once Panel Assistant cannot hand the certificate over itself.
ISSUE_CERTIFICATE_UNTRUSTED_OWNER = "ha_certificate_untrusted_owner"


async def async_check_managed_users(hass: HomeAssistant) -> None:
    """Recover missing accounts on startup and on deletion, even for offline panels."""
    accounts = await async_local_accounts(hass)
    await accounts.async_reconcile_deleted_user()
    users = {user.id for user in await hass.auth.async_get_users()}
    for entry in hass.config_entries.async_entries(DOMAIN):
        if (
            entry.data.get(CONF_LOCAL_ACCOUNT_REFRESH_ID) is None
            or (bound := entry.data.get(CONF_TRANSPORT_USER_ID)) is None
            or bound in users
        ):
            continue
        ir.async_delete_issue(hass, DOMAIN, not_signed_in_issue_id(entry.entry_id))
        url = help_url("repair", issue=ISSUE_MANAGED_USER_DELETED)
        ir.async_create_issue(
            hass,
            DOMAIN,
            managed_user_deleted_issue_id(entry.entry_id),
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_MANAGED_USER_DELETED,
            translation_placeholders={
                "panel": panel_display_name(hass, entry),
                "learn_more_url": url,
            },
            learn_more_url=url,
            data={"entry_id": entry.entry_id},
        )


def not_signed_in_issue_id(entry_id: str) -> str:
    """One Repair for each added panel."""
    return f"{ISSUE_NOT_SIGNED_IN}_{entry_id}"


def cannot_reach_home_assistant_issue_id(entry_id: str) -> str:
    """One Repair for each added panel."""
    return f"{ISSUE_CANNOT_REACH_HOME_ASSISTANT}_{entry_id}"


def certificate_untrusted_issue_id(entry_id: str) -> str:
    """One Repair for each added panel."""
    return f"{ISSUE_CERTIFICATE_UNTRUSTED}_{entry_id}"


@callback
def _withdraw(hass: HomeAssistant, issue_id: str, *, keep_ignored: bool) -> None:
    """Delete one Repair; Home Assistant forgets the owner's Ignore with it."""
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    if not keep_ignored or issue is None or issue.dismissed_version is None:
        ir.async_delete_issue(hass, DOMAIN, issue_id)


@callback
def async_delete_not_signed_in_issue(
    hass: HomeAssistant, entry_id: str, *, keep_ignored: bool = False
) -> None:
    """Withdraw the Repairs once the panel connects, or its entry unloads.

    An unload says nothing about the panel, so it keeps an ignored Repair.
    """
    for issue_id in (
        not_signed_in_issue_id(entry_id),
        cannot_reach_home_assistant_issue_id(entry_id),
        certificate_untrusted_issue_id(entry_id),
    ):
        _withdraw(hass, issue_id, keep_ignored=keep_ignored)
    async_get_certificate_recovery(hass).forget(entry_id)


@callback
def async_evaluate_not_signed_in(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Raise or clear the Repairs from the coordinator's latest answer.

    A missed poll, or the wait after a restart, clears a Repair that returns
    once the panel answers, so one the owner ignored stays until the panel
    connects.
    """
    coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
    if (
        coordinator is None
        # A panel signed in to another Home Assistant already has its Repair.
        or ir.async_get(hass).async_get_issue(
            DOMAIN, foreign_ha_issue_id(entry.entry_id)
        )
        is not None
    ):
        async_delete_not_signed_in_issue(hass, entry.entry_id)
        return
    keep_ignored = not coordinator.connected
    panel_page = f"{coordinator.client.address.base_url}/"
    recovery = async_get_certificate_recovery(hass)
    # Starts, when due, Panel Assistant's own recovery of a panel that refuses
    # the certificate; forgets it once the panel no longer does.
    recovery.consider(
        entry, coordinator, lambda: async_evaluate_not_signed_in(hass, entry)
    )
    if coordinator.certificate_untrusted:
        key = (
            ISSUE_CERTIFICATE_UNTRUSTED_OWNER
            if recovery.needs_owner(entry.entry_id)
            else ISSUE_CERTIFICATE_UNTRUSTED
        )
        ir.async_create_issue(
            hass,
            DOMAIN,
            certificate_untrusted_issue_id(entry.entry_id),
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=key,
            learn_more_url=help_url("repair", issue=key),
            translation_placeholders={
                "learn_more_url": help_url("repair", issue=key),
                "panel": panel_display_name(hass, entry),
                "panel_connection": f"{panel_page}configure#cfg-ha_url",
            },
            data={"entry_id": entry.entry_id},
        )
    else:
        _withdraw(
            hass,
            certificate_untrusted_issue_id(entry.entry_id),
            keep_ignored=keep_ignored,
        )
    if (trying := coordinator.unreached_ha_url) is not None:
        status = coordinator.data.status if coordinator.data is not None else None
        if panel_needs_tls_1_3_update(hass, trying, status):
            ir.async_create_issue(
                hass,
                DOMAIN,
                cannot_reach_home_assistant_issue_id(entry.entry_id),
                is_fixable=False,
                is_persistent=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_TLS_1_3_APP_UPDATE_REQUIRED,
                learn_more_url=help_url(
                    "repair", issue=ISSUE_TLS_1_3_APP_UPDATE_REQUIRED
                ),
                translation_placeholders={
                    "panel": panel_display_name(hass, entry),
                    "home_assistant": trying,
                    "learn_more_url": help_url(
                        "repair", issue=ISSUE_TLS_1_3_APP_UPDATE_REQUIRED
                    ),
                },
                data={"entry_id": entry.entry_id},
            )
        else:
            url = URL(trying)
            ir.async_create_issue(
                hass,
                DOMAIN,
                cannot_reach_home_assistant_issue_id(entry.entry_id),
                is_fixable=True,
                is_persistent=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_CANNOT_REACH_HOME_ASSISTANT,
                learn_more_url=help_url(
                    "repair", issue=ISSUE_CANNOT_REACH_HOME_ASSISTANT
                ),
                translation_placeholders={
                    "learn_more_url": help_url(
                        "repair", issue=ISSUE_CANNOT_REACH_HOME_ASSISTANT
                    ),
                    "panel": panel_display_name(hass, entry),
                    "home_assistant": trying,
                    "host": str(url.host),
                    "port": str(url.port),
                },
                data={"entry_id": entry.entry_id},
            )
    else:
        _withdraw(
            hass,
            cannot_reach_home_assistant_issue_id(entry.entry_id),
            keep_ignored=keep_ignored,
        )
    refused = coordinator.sign_in_refused
    if (
        not (coordinator.not_signed_in or refused)
        or ir.async_get(hass).async_get_issue(
            DOMAIN, managed_user_deleted_issue_id(entry.entry_id)
        )
        is not None
    ):
        _withdraw(
            hass, not_signed_in_issue_id(entry.entry_id), keep_ignored=keep_ignored
        )
        return
    key = ISSUE_SIGN_IN_REFUSED if refused else ISSUE_NOT_SIGNED_IN
    learn_more = help_url("repair", issue=key)
    ir.async_create_issue(
        hass,
        DOMAIN,
        not_signed_in_issue_id(entry.entry_id),
        is_fixable=not refused,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=key,
        learn_more_url=learn_more,
        translation_placeholders={
            "learn_more_url": learn_more,
            "panel": panel_display_name(hass, entry),
            "panel_page": panel_page,
        },
        data={"entry_id": entry.entry_id},
    )
