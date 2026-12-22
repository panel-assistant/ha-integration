"""Repairs issues that a module other than their owner withdraws."""

from __future__ import annotations

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN

ISSUE_MANAGED_USER_DELETED = "managed_user_deleted"


def managed_user_deleted_issue_id(entry_id: str) -> str:
    return f"{ISSUE_MANAGED_USER_DELETED}_{entry_id}"


ISSUE_REMOVE_FROM_PANEL = "remove_from_panel"


def removal_issue_id(entry_id: str) -> str:
    """Keep one owner-started removal request attached to its panel."""
    return f"{ISSUE_REMOVE_FROM_PANEL}_{entry_id}"


def removal_notification_id(entry_id: str) -> str:
    """Name the notice that points the owner at the removal Repair."""
    return f"{DOMAIN}_{ISSUE_REMOVE_FROM_PANEL}_{entry_id}"


@callback
def async_dismiss_removal_notification(hass: HomeAssistant, entry_id: str) -> None:
    """Withdraw the notice once its Repair has ended."""
    persistent_notification.async_dismiss(hass, removal_notification_id(entry_id))


def foreign_ha_issue_id(entry_id: str) -> str:
    """One advisory for each added panel."""
    return f"another_home_assistant_{entry_id}"


@callback
def async_clear_foreign_ha_issue(hass: HomeAssistant, entry_id: str) -> None:
    """Retire stale foreign-server evidence when a panel connects here."""
    ir.async_delete_issue(hass, DOMAIN, foreign_ha_issue_id(entry_id))
