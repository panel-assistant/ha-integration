"""Offer, never force, removal of apps a panel kept from its previous setup.

When a panel finishes the setup Panel Assistant gave it, Home Assistant reads
the panel's app list once. Apps the panel marks as left over
from a previous setup become one Repair; the owner removes them or keeps
them, and kept apps are not offered again.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import voluptuous as vol
from homeassistant.components.repairs import RepairsFlow, RepairsFlowResult
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .app_identity import LEGACY_PACKAGE_ID, PACKAGE_ID
from .const import CONF_DEVICE_SETUP_OWED, DOMAIN, help_url
from .device import panel_display_name
from .transport_sessions import (
    async_get_sessions,
    async_manage,
    session_manages,
    signal_session_changed,
)

ISSUE_REMOVE_PREVIOUS_APPS = "remove_previous_apps"
CONF_DISMISSED_PREVIOUS_APPS = "dismissed_previous_apps"
CONF_APPS = "apps"
MANAGE_PACKAGES = "packages"
MANAGE_UNINSTALL = "uninstall"
# Never removed through this Repair, whatever a panel reports.
PROTECTED_PACKAGES = frozenset({PACKAGE_ID, LEGACY_PACKAGE_ID})


def previous_apps_issue_id(entry_id: str) -> str:
    """Keep one offer attached to its panel."""
    return f"{ISSUE_REMOVE_PREVIOUS_APPS}_{entry_id}"


def _dismissed(entry: ConfigEntry) -> set[str]:
    value = entry.options.get(CONF_DISMISSED_PREVIOUS_APPS, [])
    return {pkg for pkg in value if isinstance(pkg, str)}


def _offered(answer: dict[str, Any]) -> dict[str, str]:
    """Return package -> label for removable leftovers, in panel order."""
    if answer.get("uninstall_available") is not True:
        return {}
    packages = answer.get("packages")
    offered: dict[str, str] = {}
    for item in packages if isinstance(packages, list) else []:
        if not isinstance(item, dict) or item.get("previous_setup") is not True:
            continue
        pkg = item.get("pkg")
        if not isinstance(pkg, str) or not pkg or pkg in PROTECTED_PACKAGES:
            continue
        label = item.get("label")
        offered[pkg] = label if isinstance(label, str) and label else pkg
    return offered


async def async_read_previous_apps(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, str] | None:
    """Read the panel's current leftovers not yet kept; None when unreadable."""
    session = async_get_sessions(hass).get(entry.entry_id)
    if not session_manages(session):
        return None
    assert session is not None
    try:
        answer = await async_manage(hass, session, MANAGE_PACKAGES)
    except HomeAssistantError:
        return None
    dismissed = _dismissed(entry)
    return {
        pkg: label for pkg, label in _offered(answer).items() if pkg not in dismissed
    }


@callback
def _async_set_issue(
    hass: HomeAssistant, entry: ConfigEntry, offered: dict[str, str]
) -> None:
    issue_id = previous_apps_issue_id(entry.entry_id)
    if not offered:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_REMOVE_PREVIOUS_APPS,
        translation_placeholders={
            "panel": panel_display_name(hass, entry),
            "apps": ", ".join(offered.values()),
        },
        data={"entry_id": entry.entry_id},
    )


async def async_check_previous_apps(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Raise, refresh or withdraw the offer from the panel's current list."""
    offered = await async_read_previous_apps(hass, entry)
    if offered is not None:
        _async_set_issue(hass, entry, offered)


@callback
def async_follow_previous_apps(
    hass: HomeAssistant, entry: ConfigEntry
) -> Callable[[], None]:
    """Check once, when the panel finishes the setup Panel Assistant gave it.

    Only a panel this Home Assistant has just set up (its entry owed setup and
    no longer does) is checked, so an established panel's sessions never ask.
    """
    due = {"owed": CONF_DEVICE_SETUP_OWED in entry.data, "pending": False}

    @callback
    def _changed() -> None:
        if CONF_DEVICE_SETUP_OWED in entry.data:
            due["owed"] = True
            return
        if due["owed"]:
            due["owed"], due["pending"] = False, True
        session = async_get_sessions(hass).get(entry.entry_id)
        if not due["pending"] or not session_manages(session):
            return
        due["pending"] = False
        entry.async_create_background_task(
            hass,
            async_check_previous_apps(hass, entry),
            f"{DOMAIN}_previous_apps_{entry.entry_id}",
        )

    _changed()
    unsubscribe = async_dispatcher_connect(
        hass, signal_session_changed(entry.entry_id), _changed
    )

    # Setup finishing writes the entry, so a session already up is checked then.
    async def _updated(_hass: HomeAssistant, _entry: ConfigEntry) -> None:
        _changed()

    remove_listener = entry.add_update_listener(_updated)

    def _unsubscribe() -> None:
        unsubscribe()
        remove_listener()

    return _unsubscribe


def _placeholders(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, str]:
    """Name the panel and link its own Install page, which lists every app."""
    learn_more = help_url("repair", issue=ISSUE_REMOVE_PREVIOUS_APPS)
    runtime_data = getattr(entry, "runtime_data", None)
    client = getattr(runtime_data, "client", None)
    install = f"{client.address.base_url}/install" if client is not None else learn_more
    return {
        "panel": panel_display_name(hass, entry),
        "panel_install": install,
        "learn_more_url": learn_more,
    }


class RemovePreviousAppsFlow(RepairsFlow):
    """Remove the apps the owner selects; keep the rest without asking again."""

    def __init__(self, entry_id: str) -> None:
        self._entry_id = entry_id

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Start at the choice; the opening input carries only the issue id."""
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None or entry.domain != DOMAIN:
            return self.async_create_entry(data={})
        # The latest list is the only authority on what may be removed.
        offered = await async_read_previous_apps(self.hass, entry)
        placeholders = _placeholders(self.hass, entry)
        if offered is None:
            return self.async_abort(
                reason="previous_apps_unavailable",
                description_placeholders=placeholders,
            )
        if not offered:
            return self.async_create_entry(data={})
        if user_input is None:
            return self.async_show_form(
                step_id="confirm",
                data_schema=vol.Schema(
                    {
                        vol.Optional(CONF_APPS, default=list(offered)): cv.multi_select(
                            offered
                        )
                    }
                ),
                description_placeholders=placeholders,
            )
        selected = [pkg for pkg in user_input.get(CONF_APPS, []) if pkg in offered]
        kept = [pkg for pkg in offered if pkg not in selected]
        if kept:
            self.hass.config_entries.async_update_entry(
                entry,
                options={
                    **entry.options,
                    CONF_DISMISSED_PREVIOUS_APPS: sorted(_dismissed(entry) | set(kept)),
                },
            )
        failed: list[str] = []
        session = async_get_sessions(self.hass).get(entry.entry_id)
        for pkg in selected:
            if session is None or not session_manages(session):
                failed.append(offered[pkg])
                continue
            try:
                answer = await async_manage(
                    self.hass, session, MANAGE_UNINSTALL, pkg=pkg
                )
            except HomeAssistantError:
                failed.append(offered[pkg])
                continue
            if answer.get("ok") is not True:
                failed.append(offered[pkg])
        if failed:
            return self.async_abort(
                reason="previous_apps_failed",
                description_placeholders={**placeholders, "apps": ", ".join(failed)},
            )
        return self.async_create_entry(data={})
