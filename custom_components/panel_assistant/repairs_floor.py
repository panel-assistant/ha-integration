"""A Repair for a panel below Home Assistant's modern floor that an update lifts.

Invariant: the Repair is up only while the served floor is known, the panel's
WebView is below it, the WebView the panel offers is installable now (the
update entity's own rule) and reaches the floor, and no update-failure Repair
already speaks for the panel. A panel whose WebView cannot be raised (a
vendor-locked one, or one whose offer the profile refuses) shows the state on
its Status sensor and gets no Repair. An observation the floor cannot judge
leaves the Repair as it is, so an owner's Ignore survives it. Reconciling never
installs: only the owner's Submit starts the panel's update.
"""

from __future__ import annotations

from typing import Literal

from homeassistant.components.repairs import ConfirmRepairFlow, RepairsFlowResult
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN, help_url, update_unique_id
from .frontend_floor import modern_floor
from .repairs_webview import webview_offer_ready
from .status import PanelStatus

ISSUE_RENDERER_BELOW_FLOOR = "renderer_below_floor"


def floor_issue_id(entry_id: str) -> str:
    """Keep one below-floor Repair per panel."""
    return f"{ISSUE_RENDERER_BELOW_FLOOR}_{entry_id}"


def _decide(
    hass: HomeAssistant, entry: ConfigEntry, status: PanelStatus | None
) -> Literal["raise", "clear", "leave", "above"]:
    """Apply the module invariant to one observation."""
    from .repairs_failure import panel_failure_issue_id

    floor = modern_floor(hass)
    observation = status.webview if status is not None else None
    if floor is None or observation is None:
        return "leave"
    state = floor.state(observation.provider_engine_version)
    if state == "unknown":
        return "leave"
    if state == "above":
        return "above"
    if (
        webview_offer_ready(hass, entry, observation)
        and floor.state(observation.candidate_version) == "above"
        and ir.async_get(hass).async_get_issue(
            DOMAIN, panel_failure_issue_id(f"update:{entry.entry_id}")
        )
        is None
    ):
        return "raise"
    return "clear"


@callback
def async_reconcile_floor_issue(
    hass: HomeAssistant, entry: ConfigEntry, status: PanelStatus
) -> None:
    """Raise, clear or leave the Repair from one explicit status observation."""
    from .device import panel_display_name

    decision = _decide(hass, entry, status)
    issue_id = floor_issue_id(entry.entry_id)
    if decision == "leave":
        return
    if decision != "raise":
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return
    floor = modern_floor(hass)
    observation = status.webview
    if floor is None or observation is None:
        return
    learn_more_url = help_url("repair", issue=ISSUE_RENDERER_BELOW_FLOOR)
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_RENDERER_BELOW_FLOOR,
        learn_more_url=learn_more_url,
        translation_placeholders={
            "panel": panel_display_name(hass, entry),
            "engine": str(observation.provider_engine_version),
            "floor": str(floor.chromium),
            "candidate": str(observation.candidate_version),
            "learn_more_url": learn_more_url,
        },
        data={"entry_id": entry.entry_id},
    )


class RendererBelowFloorFlow(ConfirmRepairFlow):
    """Install the panel's offered update through its update entity.

    Every way out names the next step that exists: the update's own Repair
    only when one was raised, otherwise the panel's update in Settings.
    """

    def __init__(self, entry_id: str) -> None:
        self._entry_id = entry_id
        self._placeholders: dict[str, str] = {}

    def _abort(self, reason: str) -> RepairsFlowResult:
        # Core fills an abort only from the placeholders it is given.
        return self.async_abort(
            reason=reason, description_placeholders=self._placeholders
        )

    def _not_installed(self) -> RepairsFlowResult:
        from .repairs_failure import panel_failure_issue_id

        failure = ir.async_get(self.hass).async_get_issue(
            DOMAIN, panel_failure_issue_id(f"update:{self._entry_id}")
        )
        return self._abort("update_failed" if failure else "update_unavailable")

    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> RepairsFlowResult:
        from .device import panel_display_name

        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if user_input is None:
            issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
            self._placeholders = {
                "panel": panel_display_name(self.hass, entry)
                if entry is not None
                else "",
                "learn_more_url": help_url("repair", issue=ISSUE_RENDERER_BELOW_FLOOR),
                **((issue.translation_placeholders or {}) if issue else {}),
            }
            return await super().async_step_confirm()
        if entry is None or entry.domain != DOMAIN:
            ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
            return self._abort("entry_removed")
        coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
        # Judged again on the newest status: it may have changed while the
        # dialog was open.
        decision = _decide(
            self.hass,
            entry,
            getattr(getattr(coordinator, "data", None), "status", None),
        )
        if decision == "above":
            return self.async_create_entry(data={})
        entity_id = er.async_get(self.hass).async_get_entity_id(
            "update", DOMAIN, update_unique_id(self._entry_id)
        )
        if decision != "raise" or entity_id is None:
            return self._not_installed()
        state = self.hass.states.get(entity_id)
        if state is not None and state.attributes.get("in_progress") not in (
            None,
            False,
        ):
            return self._abort("panel_busy")
        try:
            # The update entity's own install: it claims the panel, shows
            # progress, and records an update Repair if it does not finish.
            await self.hass.services.async_call(
                "update", "install", {"entity_id": entity_id}, blocking=True
            )
        except HomeAssistantError as err:
            if err.translation_key == "update_busy":
                return self._abort("panel_busy")
            return self._not_installed()
        # An install can end without the new WebView (its files not published
        # yet): only a panel that now reports it above the floor is fixed. The
        # install itself asked the coordinator for the panel's new status; a
        # stale one keeps the Repair until the next status read clears it.
        snapshot = getattr(coordinator, "data", None)
        if _decide(self.hass, entry, getattr(snapshot, "status", None)) == "above":
            return self.async_create_entry(data={})
        webview = getattr(getattr(snapshot, "status", None), "webview", None)
        if webview is not None and webview.provider_engine_version:
            self._placeholders["engine"] = webview.provider_engine_version
        return self._abort("update_not_finished")
