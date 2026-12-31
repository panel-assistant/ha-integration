"""Ask for a restart when a different Panel Assistant build is on disk.

A new build is copied into Home Assistant without restarting it, so the code
running is the build that was loaded at startup. This compares that build with
the files on disk now and raises one Repairs issue while they differ, unless
Home Assistant, Marketplace or HACS already asks for a restart for Panel Assistant.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.components.repairs import RepairsFlow, RepairsFlowResult
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval

# Remove this fallback when the minimum Core version reaches 2026.12.
try:
    from homeassistant.helpers import system_state  # type: ignore[attr-defined]
except ImportError:
    system_state = None

from .build import INTEGRATION_BUILD
from .const import DOMAIN, INTEGRATION_VERSION, help_url

_LOGGER = logging.getLogger("custom_components.panel_assistant.restart_repair")

ISSUE_RESTART_REQUIRED = "restart_required"
DATA_RESTART_CHECK = "restart_check"
# Sent when restart_pending() changes, so the sidebar's title shows it at once.
SIGNAL_RESTART_PENDING = f"{DOMAIN}_restart_pending"
# A store update raises its own Repair and is noticed at once through the issue
# registry, so the interval only covers a build copied in by hand (Samba, SSH).
# That person restarts or opens Repairs next; 60 s shows the Repair within a
# minute of the copy for a sixtieth of the reads a one-second poll made.
CHECK_INTERVAL = timedelta(seconds=60)
STORE_DOMAINS = frozenset({"marketplace", "hacs"})
INTEGRATION_ROOT = Path(__file__).parent

_BUILD = re.compile(r"^INTEGRATION_BUILD\s*=\s*(\d+)\s*$", re.MULTILINE)

type Build = tuple[str, int]


def read_installed_build(root: Path | None = None) -> Build | None:
    """Return the version and build the files under root describe.

    None when they cannot be read, as while an update is still being copied:
    an unknown build leaves the last build comparison unchanged.
    """
    root = root or INTEGRATION_ROOT
    try:
        version = json.loads((root / "manifest.json").read_text(encoding="utf-8"))[
            "version"
        ]
        # A build from before the number had its own file (a kept rollback copy).
        source = root / "build.py"
        if not source.exists():
            source = root / "const.py"
        match = _BUILD.search(source.read_text(encoding="utf-8"))
    except OSError, ValueError, KeyError, TypeError:
        return None
    if not isinstance(version, str) or match is None:
        return None
    return version, int(match.group(1))


def _label(build: Build) -> str:
    return f"{build[0]} ({build[1]})"


async def async_check_restart_needed(
    hass: HomeAssistant,
    reader: Callable[[], Build | None] | None = None,
    loaded: Build = (INTEGRATION_VERSION, INTEGRATION_BUILD),
) -> None:
    """Raise or clear the restart issue from one read of the files on disk."""
    installed = await hass.async_add_executor_job(reader or read_installed_build)
    state = hass.data.setdefault(DOMAIN, {}).setdefault(DATA_RESTART_CHECK, {})
    registry = ir.async_get(hass)
    issue = registry.async_get_issue(DOMAIN, ISSUE_RESTART_REQUIRED)
    store_restart = any(
        entry.domain in STORE_DOMAINS
        and entry.issue_id.startswith("restart_required_")
        and entry.issue_domain == DOMAIN
        and entry.active
        and entry.dismissed_version is None
        for entry in registry.issues.values()
    )
    if system_state is not None:
        # From 2027.1 Marketplace asks through Home Assistant's own notice.
        core = system_state.async_get(hass)
        store_restart |= DOMAIN in (
            core.home_assistant_restart_sources
            - core.home_assistant_restart_dismissed_sources
        )
    if store_restart and issue is not None:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_RESTART_REQUIRED)
    if installed is None:
        return
    if installed == loaded:
        _set_pending(hass, state, None)
        if issue is not None:
            ir.async_delete_issue(hass, DOMAIN, ISSUE_RESTART_REQUIRED)
        return
    placeholders = {
        "loaded": _label(loaded),
        "installed": _label(installed),
        "integration_url": "/config/integrations/integration/panel_assistant",
        "learn_more_url": help_url("repair", issue=ISSUE_RESTART_REQUIRED),
    }
    _set_pending(
        hass,
        state,
        {
            "loaded_version": loaded[0],
            "loaded_build": loaded[1],
            "installed_version": installed[0],
            "installed_build": installed[1],
        },
    )
    # The build comparison still drives restart_pending(), even when the store
    # owns the visible Repair. A direct copy has no store issue to defer to.
    if store_restart:
        return
    if issue is not None and issue.translation_placeholders == placeholders:
        return
    _LOGGER.info(
        "Panel Assistant %s is installed but %s is running; restart Home Assistant",
        placeholders["installed"],
        placeholders["loaded"],
    )
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_RESTART_REQUIRED,
        is_fixable=True,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_RESTART_REQUIRED,
        learn_more_url=help_url("repair", issue=ISSUE_RESTART_REQUIRED),
        translation_placeholders=placeholders,
    )


def _set_pending(
    hass: HomeAssistant, state: dict[str, Any], pending: dict[str, Any] | None
) -> None:
    if state.get("pending") == pending:
        return
    state["pending"] = pending
    async_dispatcher_send(hass, SIGNAL_RESTART_PENDING)


def restart_pending(hass: HomeAssistant) -> dict[str, Any] | None:
    """Return the builds a pending restart would swap, or None when none is."""
    state = hass.data.get(DOMAIN, {}).get(DATA_RESTART_CHECK, {})
    pending: dict[str, Any] | None = state.get("pending")
    return pending


async def async_setup_restart_check(hass: HomeAssistant) -> None:
    """Check now, every CHECK_INTERVAL and on store restart issues, once per run."""
    state = hass.data.setdefault(DOMAIN, {}).setdefault(DATA_RESTART_CHECK, {})
    if "cancel" in state:
        return

    async def _async_tick(_now: datetime) -> None:
        await async_check_restart_needed(hass)

    cancel = async_track_time_interval(
        hass, _async_tick, CHECK_INTERVAL, name=f"{DOMAIN} restart check"
    )
    state["cancel"] = cancel

    @callback
    def _store_restart_changed(event_data: ir.EventIssueRegistryUpdatedData) -> bool:
        # A removed issue is gone from the registry, so its issue_domain is
        # unknown here; any store restart issue is a cheap reason to re-check.
        return event_data["domain"] in STORE_DOMAINS and event_data[
            "issue_id"
        ].startswith("restart_required_")

    async def _async_store_issue(
        _event: Event[ir.EventIssueRegistryUpdatedData],
    ) -> None:
        await async_check_restart_needed(hass)

    cancel_issues = hass.bus.async_listen(
        ir.EVENT_REPAIRS_ISSUE_REGISTRY_UPDATED,
        _async_store_issue,
        event_filter=_store_restart_changed,
    )

    @callback
    def _core_notice_changed(_state: Any) -> None:
        hass.async_create_task(async_check_restart_needed(hass))

    cancel_core = (
        system_state.async_subscribe(hass, _core_notice_changed)
        if system_state is not None
        else None
    )

    @callback
    def _async_stop(_event: Event) -> None:
        cancel()
        cancel_issues()
        if cancel_core is not None:
            cancel_core()

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _async_stop)
    await async_check_restart_needed(hass)


class RestartRequiredFlow(RepairsFlow):
    """Restart Home Assistant once the person confirms."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        return await self.async_step_confirm_restart()

    async def async_step_confirm_restart(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        if user_input is not None:
            await self.hass.services.async_call(
                "homeassistant", "restart", blocking=False
            )
            return self.async_create_entry(data={})
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        placeholders = (issue.translation_placeholders if issue else None) or {}
        return self.async_show_form(
            step_id="confirm_restart",
            data_schema=vol.Schema({}),
            description_placeholders={
                "loaded": placeholders.get("loaded", ""),
                "installed": placeholders.get("installed", ""),
            },
        )
