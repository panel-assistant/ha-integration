"""Repairs for Panel Assistant: an administrator binds a panel to its user."""

from __future__ import annotations

import asyncio
import json
import re
from functools import partial
from typing import Any

import voluptuous as vol
from homeassistant.components.repairs import RepairsFlow, RepairsFlowResult
from homeassistant.components.update import UpdateEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, Platform
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResultType, UnknownStep
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig
from homeassistant.helpers.translation import async_get_translations

from .adb_authorization import AdbAuthorization, async_authorize_adb_form
from .build_feed import build_label, parse_build_request
from .client import PANEL_INSTALL_FAILURE_REASONS, HaPaneldClient, normalize_address
from .client_errors import CannotConnectError, InvalidAddressError, InvalidResponseError
from .const import (
    CONF_DEVICE_SETUP_AWAITS,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
    help_url,
    update_unique_id,
)
from .coordinator import HaPaneldDataUpdateCoordinator
from .device_setup import (
    ISSUE_DEVICE_SETUP,
    async_await_update,
    async_start,
    async_try_again_confirmed_awaited,
    device_setup_issue_id,
    update_unconfirmed,
)
from .failure_reports import (
    async_compact_support_report,
    async_record_consent_failure,
    async_record_sent_report,
    async_report_snapshot,
)
from .failure_store import UpdateReportStorageError
from .identity import ISSUE_IDENTITY, can_confirm_identity, confirm_identity
from .identity_records import has_local_account_custody, is_installation
from .install_executor import async_get_install_executor
from .install_jobs import async_get_install_job_manager
from .install_receipt import PANEL_INSTALL_ENDINGS, InstallPhase
from .install_retry import (
    RetrySafetyHold,
    async_record_retry_hold,
    async_retry_install_job,
)
from .issue_ids import (
    ISSUE_ADB_AUTHORIZATION,
    ISSUE_INSTALLER_FAILURE,
    ISSUE_REMOVE_FROM_PANEL,
    adb_authorization_issue_id,
    removal_issue_id,
)
from .panel_names import panel_display_name
from .panel_operations import claim_panel_operation, release_panel_operation
from .release import (
    ReleaseArtifact,
    ReleaseResolutionError,
    artifact_record,
    is_feed_build_tag,
)
from .release_catalog import async_resolve_install_choice
from .repairs_device_setup import DeviceSetupFlow
from .repairs_failure import (
    async_clear_failure,
    async_clear_judged_failure,
    async_clear_update_failure_if_installed,
    async_delete_issue_and_report,
    async_failure_events,
    async_record_webview_completion,
)
from .repairs_floor import (
    ISSUE_RENDERER_BELOW_FLOOR,
    RendererBelowFloorFlow,
    floor_issue_id,
)
from .repairs_permission import (
    ISSUE_PANEL_PERMISSIONS,
    permission_issue_id,
    permission_observations,
    permissions_held,
)
from .repairs_removal import RemoveFromPanelFlow
from .repairs_restart import ISSUE_RESTART_REQUIRED, RestartRequiredFlow
from .repairs_root import ISSUE_PANEL_ROOT_LOST, PanelRootLostFlow, root_issue_id
from .repairs_send import (
    REPORT_ONLY_ISSUES,
    RepairReportFlow,
    ReportOnlyFlow,
    after_failure_schema,
    async_report_choice,
)
from .repairs_webview import (
    async_dismiss_webview_transaction,
    async_read_webview_transaction,
    async_update_webview,
)
from .runtime import PanelSnapshot, async_get_panel_updates
from .saved_updates import (
    requires_app_completion_proof,
    saved_apk_update,
    saved_attempt,
    saved_panel_install_reason,
    saved_target_renderer,
    update_failure_entry_id,
    updates_reached,
)
from .shelly_overlay import (
    ISSUE_SHELLY_OVERLAY,
    ShellyOverlayFlow,
    shelly_overlay_issue_id,
)
from .support_links import REPORT_ISSUE_URL, SUPPORT_REPORT_GUIDE_URL, report_issue_url
from .support_page import SUPPORT_STEP, chose_manual, support_page_schema
from .support_report import async_send_support_report
from .transport_binding import (
    ISSUE_DATA_ENTRY_ID,
    ISSUE_DATA_FORMER_SETUP,
    ISSUE_DATA_USER_ID,
    ISSUE_PANEL_USER_MISMATCH,
    async_bind_user,
    async_confirmable_user,
    async_delete_binding_issue,
    binding_issue_id,
)
from .transport_sessions import async_get_sessions
from .update import WEBVIEW_ONLY_SUFFIX
from .update_errors import PanelInstallFailureError, PanelNoSpaceError
from .update_offer import stable_retry_artifact
from .webview import WEBVIEW_HOST
from .wire_values import is_valid_discovery_id

ABORT_ENTRY_REMOVED = "entry_removed"
ABORT_USER_UNAVAILABLE = "user_unavailable"
_NOT_SHOWN = object()


async def _async_entry_removed(flow: RepairsFlow) -> RepairsFlowResult:
    """Clear a Repair whose panel was removed, and say so."""
    await async_delete_issue_and_report(flow.hass, flow.issue_id)
    return flow.async_abort(reason=ABORT_ENTRY_REMOVED)


# What a send returns when the error was cleared while its dialog was open.
_REPORT_CLEARED = ""
# What a send returns when the report is no longer the one the owner confirmed.
_REPORT_CHANGED = "changed"


class PanelIdentityFlow(RepairReportFlow):
    """Confirm exactly the pending panel setups shown when this flow opened."""

    def __init__(self, values: dict[str, str | int | float | None]) -> None:
        self._values = dict(values)
        self._candidates: list[dict[str, Any]] | None = None
        self._registered: set[str] = set()
        self._panels = ""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        # Core passes issue metadata here; only the next step accepts consent.
        return self.async_show_menu(
            step_id="init",
            menu_options=["confirm_identity", SUPPORT_STEP],
            description_placeholders=self.menu_placeholders(),
        )

    def report_entry_id(self) -> str | None:
        entry_id = self._values.get("entry_id")
        return entry_id if isinstance(entry_id, str) else None

    def report_details(self, *, redact: bool) -> dict[str, Any]:
        hidden = {"did", "legacy_did"} if redact else set()
        return {
            "identity": {
                key: "**REDACTED**" if key in hidden else self._values.get(key)
                for key in ("did", "legacy_did", "address")
            }
        }

    def _unchanged(self, values: dict[str, Any]) -> bool:
        entry = self.hass.config_entries.async_get_entry(values["entry_id"])
        if (
            entry is None
            or is_installation(entry)
            or entry.unique_id != values["legacy_did"]
            or entry.data.get("address") != values["address"]
        ):
            return False
        try:
            normalize_address(values["address"])
        except InvalidAddressError:
            return False
        if values["entry_id"] in self._registered:
            issue = ir.async_get(self.hass).async_get_issue(
                DOMAIN, f"{ISSUE_IDENTITY}_{entry.entry_id}"
            )
            if issue is None or issue.data != values:
                return False
        return True

    async def async_step_confirm_identity(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        if self._candidates is None:
            registry = ir.async_get(self.hass)
            snapshot_values: list[dict[str, Any]] = [self._values]
            for (domain, issue_id), issue in registry.issues.items():
                if (
                    domain == DOMAIN
                    and issue.translation_key == ISSUE_IDENTITY
                    and issue.is_fixable
                    and isinstance(issue.data, dict)
                    and isinstance(issue.data.get("entry_id"), str)
                    and issue_id == f"{ISSUE_IDENTITY}_{issue.data.get('entry_id')}"
                ):
                    entry_id = issue.data["entry_id"]
                    assert isinstance(entry_id, str)
                    self._registered.add(entry_id)
                    if issue.data.get("entry_id") != self._values.get("entry_id"):
                        snapshot_values.append(dict(issue.data))
            self._candidates = []
            names = []
            for candidate in snapshot_values:
                if (
                    not all(
                        isinstance(candidate.get(key), str)
                        for key in ("entry_id", "did", "legacy_did", "address")
                    )
                    or not is_valid_discovery_id(candidate["did"])
                    or not is_valid_discovery_id(candidate["legacy_did"])
                    or candidate["did"] == candidate["legacy_did"]
                    or not self._unchanged(candidate)
                ):
                    if candidate is self._values:
                        return self.async_abort(reason="identity_changed")
                    continue
                entry = self.hass.config_entries.async_get_entry(candidate["entry_id"])
                assert entry is not None
                self._candidates.append(candidate)
                names.append(
                    f"- {panel_display_name(self.hass, entry)} ({candidate['address']})"
                )
            self._panels = "\n".join(names)
        if not self._candidates or not all(
            self._unchanged(values) for values in self._candidates
        ):
            return self.async_abort(reason="identity_changed")
        if (report := await async_report_choice(self, user_input)) is not None:
            return report
        errors = {}
        if user_input is not None:
            healths = []
            try:
                for values in self._candidates:
                    healths.append(
                        await HaPaneldClient(
                            async_get_clientsession(self.hass),
                            normalize_address(values["address"]),
                        ).async_get_health()
                    )
            except CannotConnectError, InvalidResponseError, InvalidAddressError:
                errors["base"] = "cannot_connect"
            else:
                # All reads finish before checking the entire frozen batch. No
                # await divides these checks from the registry mutations below.
                targets = [values["did"] for values in self._candidates]
                if len(set(targets)) != len(targets):
                    return self.async_abort(reason="identity_changed")
                entries = []
                for values, health in zip(self._candidates, healths, strict=True):
                    if not self._unchanged(values):
                        return self.async_abort(reason="identity_changed")
                    entry = self.hass.config_entries.async_get_entry(values["entry_id"])
                    assert entry is not None
                    if (
                        health.discovery_id != values["did"]
                        or health.legacy_discovery_id != values["legacy_did"]
                        or not can_confirm_identity(self.hass, entry, health)
                    ):
                        return self.async_abort(reason="identity_changed")
                    entries.append(entry)
                for entry, health in zip(entries, healths, strict=True):
                    if not confirm_identity(self.hass, entry, health):
                        return self.async_abort(reason="identity_changed")
                return self.async_create_entry(data={})
        return self.async_show_form(
            step_id="confirm_identity",
            data_schema=(
                self.failed("confirm_identity", errors["base"])
                if errors
                else vol.Schema({})
            ),
            errors=errors,
            description_placeholders={"panels": self._panels},
        )


class PanelUserBindingFlow(RepairReportFlow):
    """Confirm the user a panel asked to connect as, then bind the panel to it.

    The user is the one the issue named when this flow started. A later
    ``hello`` from someone else changes the issue, never this flow, so the
    administrator binds exactly the user they were shown.
    """

    def __init__(
        self, entry_id: str, user_id: str, *, former_setup: bool = False
    ) -> None:
        """Remember the entry and the user this flow was started for."""
        self._entry_id = entry_id
        self._user_id = user_id
        # The binding the shown form described. Submitting it binds only if the
        # entry is still bound that way.
        self._shown_binding: object = _NOT_SHOWN
        self._shown_did: object = _NOT_SHOWN
        self._former_setup = former_setup
        self._shown_former_setup: ir.IssueEntry | None = None

    def _former_setup_issue_current(self, entry: ConfigEntry) -> bool:
        """Require the offline request still to be current after seeing the form."""
        issue = ir.async_get(self.hass).async_get_issue(
            DOMAIN, binding_issue_id(self._entry_id)
        )
        if (
            not has_local_account_custody(entry)
            or async_get_sessions(self.hass).get(entry.entry_id) is not None
            or issue is None
            or (data := issue.data) is None
            or data.get(ISSUE_DATA_FORMER_SETUP) is not True
            or data.get(ISSUE_DATA_USER_ID) != self._user_id
        ):
            return False
        if self._shown_former_setup is None:
            self._shown_former_setup = issue
        return self._shown_former_setup is issue

    def _confirmation(self) -> str:
        """The confirmation that fits the entry's current binding."""
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None or entry.data.get(CONF_TRANSPORT_USER_ID) in (
            None,
            self._user_id,
        ):
            return "confirm_bind"
        return "confirm_rebind"

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Offer the confirmation that fits the binding, or a report."""
        if (
            self.hass.config_entries.async_get_entry(self._entry_id) is None
            or await async_confirmable_user(self.hass, self._user_id) is None
        ):
            # A request that can never be confirmed clears itself on open.
            return await self._async_confirm(self._confirmation(), None)
        return self.async_show_menu(
            step_id="init",
            menu_options=[self._confirmation(), SUPPORT_STEP],
            description_placeholders=self.menu_placeholders(),
        )

    def report_entry_id(self) -> str | None:
        return self._entry_id

    def report_details(self, *, redact: bool) -> dict[str, Any]:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        bound = entry.data.get(CONF_TRANSPORT_USER_ID) if entry is not None else None
        return {
            "binding": {
                "requested_user_id": "**REDACTED**" if redact else self._user_id,
                "bound_user_id": "**REDACTED**" if redact and bound else bound,
            }
        }

    async def async_step_confirm_bind(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Confirm binding a panel that has no user yet."""
        return await self._async_confirm("confirm_bind", user_input)

    async def async_step_confirm_rebind(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Confirm moving a panel from its current user to another."""
        return await self._async_confirm("confirm_rebind", user_input)

    async def _async_confirm(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> RepairsFlowResult:
        # Everything is checked again on submit: the user or the entry may have
        # gone while the form was open.
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            async_delete_binding_issue(self.hass, self._entry_id)
            return self.async_abort(reason=ABORT_ENTRY_REMOVED)
        if self._shown_did is _NOT_SHOWN:
            self._shown_did = entry.unique_id
        user = await async_confirmable_user(self.hass, self._user_id)
        if (
            self.hass.config_entries.async_get_entry(self._entry_id) is not entry
            or entry.unique_id != self._shown_did
            or (self._former_setup and not self._former_setup_issue_current(entry))
        ):
            return self.async_abort(reason="binding_installation_changed")
        if user is None:
            # Core keeps an issue whose flow aborts, but a request that can
            # never be confirmed is only noise. A newer request stays.
            async_delete_binding_issue(self.hass, self._entry_id, self._user_id)
            return self.async_abort(reason=ABORT_USER_UNAVAILABLE)
        bound_id = entry.data.get(CONF_TRANSPORT_USER_ID)
        if user_input is not None:
            if bound_id != self._shown_binding:
                # Someone changed the binding while this form was open, so the
                # administrator confirmed something that is no longer true.
                return await self._async_confirm(self._confirmation(), None)
            async_bind_user(
                self.hass, entry, user.id, release_local_account=self._former_setup
            )
            return self.async_create_entry(data={})

        self._shown_binding = bound_id
        placeholders = {
            "panel": panel_display_name(self.hass, entry),
            "user": user.name or "",
        }
        if step_id == "confirm_rebind":
            bound = await self.hass.auth.async_get_user(bound_id) if bound_id else None
            bound_name = bound.name if bound is not None else None
            placeholders["bound_user"] = bound_name or ""
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema({}),
            description_placeholders=placeholders,
        )


class InstallerFailureFlow(RepairsFlow):
    """Keep a failed panel's retry, report and clear action together."""

    def __init__(self) -> None:
        self._retry_task: asyncio.Task[str | None] | None = None
        # The owner-facing message of the error that ended the latest retry.
        self._retry_reason: str | None = None
        # The report the latest retry judged; its success clears only that.
        self._retry_judged: list[Any] = []
        self._initial_issue_key: str | None = None
        self._adb_authorization = AdbAuthorization()
        self._consent_event: dict[str, Any] | None = None
        self._sent_reference: str | None = None
        # The report, and the Repair generation, the open Send confirmation describes.
        self._confirmed_digest: str | None = None
        self._confirmed_generation: str | None = None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        if issue is not None and self._initial_issue_key is None:
            self._initial_issue_key = issue.translation_key
        events = await async_failure_events(self.hass, self.issue_id)
        entry_id = update_failure_entry_id(self.issue_id, events)
        if entry_id is not None and not self.hass.config_entries.async_get_entry(
            entry_id
        ):
            return await _async_entry_removed(self)
        options = ["retry", SUPPORT_STEP, "clear_error"]
        entry = self._adb_entry()
        if entry is not None:
            options.insert(1, "authorize_adb")
        # Keep the native options open under the original translation key,
        # while replacing the earlier failure's menu after an update Retry.
        show_current_issue = (
            entry_id is not None
            and issue is not None
            and issue.translation_key != self._initial_issue_key
        )
        placeholders = await self._async_recovery_guidance(
            events[-1] if events else {},
            show_current_issue=show_current_issue,
            entry_id=entry_id,
        )
        if entry is not None:
            placeholders["panel"] = panel_display_name(self.hass, entry)
        return self.async_show_menu(
            step_id="retry_menu" if show_current_issue else "init",
            menu_options=options,
            description_placeholders=placeholders,
        )

    async def async_step_retry_menu(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Refresh the update menu under the original Repair namespace."""
        return await self.async_step_init()

    async def _async_recovery_guidance(
        self,
        latest: dict[str, Any],
        retry_result: str | None = None,
        *,
        show_current_issue: bool = False,
        entry_id: str | None = None,
    ) -> dict[str, str]:
        """Explain the latest saved panel observation without starting more work."""
        # A retry can replace the registry issue while its original WebView
        # dialog stays open. Supply a fallback even for that older dialog;
        # other installer descriptions simply do not use these placeholders.
        value = latest.get("webview")
        webview = value if isinstance(value, dict) else {}
        reason = webview.get("transaction_reason")
        cause = webview.get("transaction_cause")
        submitted_unknown = webview.get("transaction_state") == "submitted_unknown"
        reply_uncertain = submitted_unknown and cause == "unknown_reply"
        action = "unknown"
        if webview.get("reason") == "current":
            action = "current"
        elif reply_uncertain:
            action = "uncertain"
        elif webview.get("reason") == "no_install_route":
            action = "installer"
        elif reason in {"install_refused", "package_manager_rejected"}:
            action = "refused"
        elif reason == "artifact_mismatch":
            action = "mismatch"
        elif submitted_unknown:
            action = "uncertain"
        elif reason == "download_failed" and webview.get("transaction_cause") not in {
            None,
            "not_found",
            "no_space",
        }:
            # The file did not arrive: name the server it comes from.
            action = "download"
        elif reason in {
            "interrupted",
            "staging_failed",
            "operation_failed",
            "download_failed",
            "install_unavailable",
        }:
            action = "retry"
        strings = await async_get_translations(
            self.hass, self.hass.config.language, "common", [DOMAIN]
        )
        prefix = f"component.{DOMAIN}.common"
        webview_guidance = strings[f"{prefix}.webview_recovery_{action}"].replace(
            "{webview_site}", f"https://{WEBVIEW_HOST}"
        )
        # Keep the provider's current or unconfirmed state ahead of its
        # historical installer receipt in the guidance.
        if (
            action != "current"
            and not reply_uncertain
            and reason != "download_failed"
            and isinstance(cause, str)
            and cause in PANEL_INSTALL_FAILURE_REASONS
        ):
            webview_guidance = strings[f"{prefix}.panel_install_recovery_{cause}"]
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        install_reason = (
            saved_panel_install_reason(issue.data or {}) if issue is not None else None
        )
        panel_install_guidance = strings[
            f"{prefix}.panel_install_recovery_{install_reason or 'helper_failure'}"
        ]
        # The frontend continues using the issue key from when the dialog
        # opened, so changed updates show their latest advice in either step.
        issue_key = issue.translation_key if issue is not None else None
        webview_guide_url = help_url("update-webview")
        retry_install_reason = install_reason if show_current_issue else None
        show_webview = (
            show_current_issue and issue_key == "installer_failure_update_webview"
        )
        if retry_result == "retry_failed":
            retry_install_reason = saved_panel_install_reason(latest)
            show_webview = latest.get("translation_key") == "update_webview_unfinished"
        retry_guidance = ""
        if retry_install_reason is not None:
            retry_guidance = strings[
                f"{prefix}.panel_install_recovery_{retry_install_reason}"
            ]
        elif show_webview:
            guide = strings[f"{prefix}.webview_retry_guide"].format(
                webview_guide_url=webview_guide_url
            )
            retry_guidance = f"{webview_guidance}\n\n{guide}"
        elif retry_result is None and issue_key == "installer_failure_retry_hold":
            errors = await async_get_translations(
                self.hass, self.hass.config.language, "issues", [DOMAIN]
            )
            error_prefix = f"component.{DOMAIN}.issues.{issue_key}.fix_flow.error"
            retry_guidance = errors.get(
                f"{error_prefix}.{latest.get('reason')}",
                errors[f"{error_prefix}.retry_failed"],
            )
        install_guidance = ""
        receipt = latest.get("receipt")
        subcode = receipt.get("result_subcode") if isinstance(receipt, dict) else None
        if ending := PANEL_INSTALL_ENDINGS.get(subcode or ""):
            endings = await async_get_translations(
                self.hass, self.hass.config.language, "config", [DOMAIN]
            )
            install_guidance = (
                f"\n\n{endings[f'component.{DOMAIN}.config.abort.{ending}']}"
            )
        stopped_guidance = ""
        if entry_id is not None:
            updates = async_get_panel_updates(self.hass)
            if (
                updates is not None
                and entry_id in await updates.async_stopped_by_entries()
            ):
                stopped_guidance = f"\n\n{strings[f'{prefix}.panel_updates_held']}"
        receipt = latest.get("receipt")
        launcher = receipt.get("home_launcher") if isinstance(receipt, dict) else None
        links = (issue.translation_placeholders or {}) if issue is not None else {}
        return {
            # Hassfest refuses a URL in a string: the site arrives as a placeholder.
            "webview_guidance": webview_guidance,
            "webview_guide_url": webview_guide_url,
            "panel_install_guidance": panel_install_guidance,
            "install_guidance": install_guidance,
            "retry_guidance": (
                (f"\n\n{retry_guidance}" if retry_guidance else "") + stopped_guidance
            ),
            "stopped_guidance": stopped_guidance,
            "launcher_guidance": (
                "\n\n"
                + strings[f"{prefix}.install_home_launcher"].format(launcher=launcher)
                if launcher
                else ""
            ),
            # The original dialog still has the earlier issue's help links.
            **{
                key: links[key]
                for key in ("repair_url", "learn_more_url")
                if key in links
            },
        }

    def _adb_entry(self) -> ConfigEntry | None:
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        # A held retry identifies the panel without asking for ADB approval.
        if issue is None or issue.translation_key == "installer_failure_retry_hold":
            return None
        data = issue.data
        entry_id = data.get("entry_id") if isinstance(data, dict) else None
        entry = (
            self.hass.config_entries.async_get_entry(entry_id)
            if isinstance(entry_id, str)
            else None
        )
        return entry if entry is not None and entry.domain == DOMAIN else None

    async def async_step_authorize_adb(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Restore ADB trust, then leave the failed update report available."""
        entry = self._adb_entry()
        if entry is None:
            # Approval arrived while the menu was open, or the panel went: the
            # menu shows what is left, and clears the Repair of a removed panel.
            return await self.async_step_init()
        if (report := await async_report_choice(self, user_input)) is not None:
            return report
        if user_input is not None and self._adb_authorization.task is None:
            events = await async_failure_events(self.hass, self.issue_id)
            self._consent_event = events[-1] if events else None
        panel = panel_display_name(self.hass, entry)
        form = await async_authorize_adb_form(
            self,
            entry,
            panel,
            user_input,
            self._adb_authorization,
        )
        if form is not None:
            return form
        return await self.async_step_init()

    async def async_step_authorize_adb_done(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Return to the report menu without treating forwarded input as retry."""
        entry = self._adb_entry()
        if entry is None:
            return await self.async_step_init()
        form = await async_authorize_adb_form(
            self,
            entry,
            panel_display_name(self.hass, entry),
            None,
            self._adb_authorization,
            done=True,
            failed=lambda _error, _details: after_failure_schema(),
        )
        event, self._consent_event = self._consent_event, None
        if event is not None and form is not None and (errors := form.get("errors")):
            await async_record_consent_failure(
                self.hass, self.issue_id, event, errors["base"]
            )
        if form is not None:
            return form
        return await self.async_step_init()

    async def async_step_support_report(
        self,
        user_input: dict[str, Any] | None = None,
        *,
        storage_error: bool = False,
    ) -> RepairsFlowResult:
        if user_input is not None:
            return await self.async_step_init()
        report = await async_compact_support_report(self.hass, self.issue_id)
        storage_guidance = ""
        if storage_error:
            strings = await async_get_translations(
                self.hass, self.hass.config.language, "exceptions", [DOMAIN]
            )
            message = strings[
                f"component.{DOMAIN}.exceptions.update_report_storage_failed.message"
            ]
            storage_guidance = f"\n\n{message}"
        return self.async_show_form(
            step_id="support_report",
            # A field, unlike the description, lets Select All take only the report.
            data_schema=vol.Schema(
                {
                    vol.Optional("report", default=report): TextSelector(
                        TextSelectorConfig(multiline=True)
                    )
                }
            ),
            description_placeholders={
                "storage_guidance": storage_guidance,
                "guide_url": SUPPORT_REPORT_GUIDE_URL,
                "issue_url": REPORT_ISSUE_URL,
            },
        )

    async def async_step_support(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Ask how to report; Automatic uploads what this page was opened for."""
        errors: dict[str, str] = {}
        if user_input is None:
            # Send only the report this confirmation was opened for.
            snapshot = await async_report_snapshot(self.hass, self.issue_id)
            if snapshot.body is None:
                return self.async_create_entry(data={})
            # Bound to the saved failure, not the panel's moving status.
            self._confirmed_digest = snapshot.digest
            self._confirmed_generation = snapshot.generation
        elif chose_manual(user_input):
            if ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id) is None:
                # Cleared while the page was open: nothing is left to copy.
                return self.async_create_entry(data={})
            return await self.async_step_support_report()
        else:
            reference = await self._async_send_report()
            if reference == _REPORT_CLEARED:
                # Another dialog cleared this error: nothing is left to send.
                return self.async_create_entry(data={})
            if reference == _REPORT_CHANGED:
                # The error was cleared and a new failure took this Repair, or
                # it gained an event: show the Repair as it is now instead.
                return await self.async_step_init()
            if reference is not None:
                self._sent_reference = reference
                return await self.async_step_report_sent()
            errors["base"] = "send_failed"
        return self.async_show_form(
            step_id=SUPPORT_STEP,
            data_schema=support_page_schema(),
            errors=errors,
            description_placeholders={
                "guide_url": SUPPORT_REPORT_GUIDE_URL,
                "issue_url": REPORT_ISSUE_URL,
            },
        )

    async def _async_send_report(self) -> str | None:
        """Return the reference for the current report, uploading it only once."""
        snapshot = await async_report_snapshot(self.hass, self.issue_id)
        body, digest, generation = snapshot.body, snapshot.digest, snapshot.generation
        # Checked after the last await, so a cleared or replaced report is never sent.
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        if body is None or digest is None or issue is None or not issue.active:
            return _REPORT_CLEARED
        sent = snapshot.sent.get(digest)
        if digest != self._confirmed_digest or generation != self._confirmed_generation:
            return _REPORT_CHANGED
        if sent is not None:
            return sent

        async def remember(reference: str) -> None:
            await async_record_sent_report(
                self.hass, self.issue_id, reference, digest, generation
            )

        return await async_send_support_report(
            self.hass, ("repair", self.issue_id, generation, digest), body, remember
        )

    async def async_step_report_sent(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        if user_input is not None or self._sent_reference is None:
            return await self.async_step_init()
        return self.async_show_form(
            step_id="report_sent",
            data_schema=vol.Schema({}),
            description_placeholders={
                "reference": self._sent_reference,
                "issue_url": report_issue_url(self._sent_reference),
            },
        )

    async def async_step_clear_error(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        if user_input is None:
            return self.async_show_form(
                step_id="clear_error", data_schema=vol.Schema({})
            )
        try:
            # What it clears stays unconfirmed: read in the same step.
            cleared = await async_clear_failure(self.hass, self.issue_id)
        except UpdateReportStorageError:
            return await self.async_step_support_report(storage_error=True)
        if cleared is not None:
            entry_id, awaited, apk_pending = cleared
            entry = self.hass.config_entries.async_get_entry(entry_id)
            if entry is not None:
                # Recorded before Core deletes this Repair as the flow ends,
                # so the setup Repair stays folded into the cleared update.
                async_await_update(self.hass, entry, awaited, apk_pending)
                coordinator = getattr(
                    getattr(entry, "runtime_data", None), "coordinator", None
                )
                snapshot = getattr(coordinator, "data", None)
                if not awaited or (
                    snapshot is not None
                    and updates_reached(
                        awaited, snapshot.health.version, snapshot.health.version_code
                    )
                ):
                    # Only the WebView step is unfinished: it stays cleared.
                    async_dismiss_webview_transaction(self.hass, entry)
        return self.async_create_entry(data={})

    async def async_step_retry(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Retry in this repair, keeping the underlying installer process-owned."""
        if self._retry_task is None:
            retry = self.hass.async_create_task(
                self._async_retry(), f"retry panel failure {self.issue_id}"
            )

            async def wait_for_retry() -> str | None:
                # Home Assistant cancels the progress task when the dialog closes.
                return await asyncio.shield(retry)

            self._retry_task = self.hass.async_create_task(
                wait_for_retry(), f"watch panel retry {self.issue_id}"
            )
        return await self.async_step_retry_progress()

    async def async_step_retry_progress(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        task = self._retry_task
        if task is None:
            return await self.async_step_init()
        if not task.done():
            return self.async_show_progress(
                step_id="retry_progress",
                progress_action="retrying",
                progress_task=task,
            )
        return self.async_show_progress_done(next_step_id="retry_result")

    async def async_step_retry_result(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        task = self._retry_task
        if task is None:
            return await self.async_step_init()
        self._retry_task = None
        try:
            reason = task.result()
        except UpdateReportStorageError:
            return await self.async_step_support_report(storage_error=True)
        except Exception:
            reason = "retry_failed"
        if reason == "_update_completed":
            if (
                ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
                is not None
            ):
                return await self.async_step_init()
            return self.async_create_entry(data={})
        if reason is None:
            try:
                cleared = await async_clear_judged_failure(
                    self.hass, self.issue_id, self._retry_judged
                )
            except UpdateReportStorageError:
                return await self.async_step_support_report(storage_error=True)
            if not cleared:
                # A newer failure joined the report meanwhile: it stays.
                return await self.async_step_init()
            return self.async_create_entry(data={})
        if reason == "retry_failed_reason" and self._retry_reason is None:
            reason = "retry_failed"
        events = await async_failure_events(self.hass, self.issue_id)
        # A failure with its own message keeps the failed retry's guidance.
        placeholders = await self._async_recovery_guidance(
            events[-1] if events else {},
            "retry_failed" if reason == "retry_failed_reason" else reason,
        )
        if reason == "retry_failed_reason":
            placeholders["retry_reason"] = self._retry_reason or ""
        return self.async_show_form(
            step_id="retry_error",
            data_schema=vol.Schema({}),
            errors={"base": reason},
            description_placeholders=placeholders,
        )

    async def async_step_retry_error(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        return await self.async_step_init()

    async def _async_retry(self) -> str | None:
        self._retry_reason = None
        events = await async_failure_events(self.hass, self.issue_id)
        self._retry_judged = list(events)
        previous = saved_attempt(events)
        if previous is None and events and "entry_id" not in events[-1]:
            # The install's own report was not saved, but a refused Try again
            # names the install it was for.
            hold = events[-1]
            previous = {**hold, "kind": "install", "job_id": hold.get("previous")}
        if previous is None:
            return "retry_cannot_prove_safe"
        try:
            if previous["kind"] == "install":
                manager = await async_get_install_job_manager(self.hass)
                receipt = await manager.async_get(previous["job_id"])
                executor = await async_get_install_executor(self.hass)
                # This panel's install whose worker stopped is ended; the new
                # one would only join it and never run.
                ended = await executor.async_end_stalled_jobs(
                    stopped_serial=receipt.target.adb_serial
                )
                if any(
                    job.phase is InstallPhase.RECOVERY_REQUIRED
                    and job.target.adb_serial == receipt.target.adb_serial
                    for job in ended
                ):
                    # The panel may still be installing: its owner is told to
                    # look first, and the next Retry starts.
                    return "retry_panel_ambiguous"
                # This retry also judged the stopped worker it just replaced.
                self._retry_judged.extend(
                    {"kind": "install", "job_id": job.job_id}
                    for job in ended
                    if job.target.adb_serial == receipt.target.adb_serial
                )
                fresh = await async_retry_install_job(self.hass, receipt)
                finished = await executor.async_wait(fresh.job_id)
                if finished.phase is InstallPhase.HEALTHY_UNCLAIMED:
                    result = await self.hass.config_entries.flow.async_init(
                        DOMAIN,
                        context={"source": "repair_finalize"},
                        data={"job_id": fresh.job_id},
                    )
                    if result["type"] is FlowResultType.CREATE_ENTRY:
                        return None
                    # A panel that is already added keeps its entry: the flow
                    # aborts, and the install says whether that entry took it.
                    finished = await manager.async_get(fresh.job_id)
                    if finished.phase is not InstallPhase.CONSUMED:
                        return "retry_finalization"
                elif finished.phase is not InstallPhase.CONSUMED:
                    return "retry_failed"
                return None
            # A pre-submission Retry can change the displayed failure without
            # changing the APK target whose completion still needs proof.
            goal = saved_apk_update(events)
            if goal is not None:
                previous = goal
            entry_id = previous["entry_id"]
            entity_id = er.async_get(self.hass).async_get_entity_id(
                Platform.UPDATE, DOMAIN, update_unique_id(entry_id)
            )
            if entity_id is None:
                raise RetrySafetyHold("retry_update_unavailable")
            state = self.hass.states.get(entity_id)
            if state is not None and state.state == STATE_UNAVAILABLE:
                # Home Assistant skips an unavailable entity without an error.
                return "retry_update_unavailable"
            if state is not None and state.attributes.get("in_progress"):
                # The update is still running; its own outcome ends this Repair.
                return "retry_panel_busy"
            offered = state.attributes.get("latest_version") if state else None
            installed = (
                state.attributes.get("installed_version", state.state)
                if state
                else None
            )
            target = previous.get("target_version")
            # The rule the health poll confirms the update by: every build the
            # Repair's updates named, and any an earlier cleared Repair's
            # update still awaits; one that named no build needs one newer
            # than the panel ran before it.
            owner = self.hass.config_entries.async_get_entry(entry_id)
            awaited = owner.data.get(CONF_DEVICE_SETUP_AWAITS) if owner else None
            running_code = (
                parse_build_request(installed) if isinstance(installed, str) else None
            )
            if (
                running_code is None
                and state is not None
                and state.state == STATE_ON
                and isinstance(offered, str)
                and not offered.endswith(WEBVIEW_ONLY_SUFFIX)
            ):
                # A release's name can be shared by two builds, and with a newer
                # app on offer the WebView step alone is not enough for the other.
                snapshot = getattr(
                    getattr(getattr(owner, "runtime_data", None), "coordinator", None),
                    "data",
                    None,
                )
                if snapshot is not None:
                    running_code = snapshot.health.version_code
            app_reached = isinstance(installed, str) and updates_reached(
                [event for event in events if event.get("kind") == "update"]
                + (awaited if isinstance(awaited, list) else []),
                installed.partition(" build ")[0],
                running_code,
            )
            if (
                previous.get("webview_pending")
                and app_reached
                and isinstance(installed, str)
            ):
                if not claim_panel_operation(self.hass, entry_id):
                    return "retry_panel_busy"
                try:
                    entry = self.hass.config_entries.async_get_entry(entry_id)
                    if entry is None or not entry.data.get(CONF_TRANSPORT_USER_ID):
                        return "retry_failed"
                    reason = await async_update_webview(
                        self.hass, entry_id, allow_legacy=True
                    )
                    # Unpublished WebView files end the bundle as the install
                    # does: the app is current, the WebView is offered later.
                    if reason not in (None, "webview_download_deferred"):
                        # The attempt replaced the panel's WebView transaction:
                        # read it, so Clear error dismisses this one.
                        await async_read_webview_transaction(entry)
                        raise HomeAssistantError(reason)
                    if goal is not None:
                        await async_record_webview_completion(
                            self.hass, self.issue_id, previous
                        )
                    else:
                        await async_clear_update_failure_if_installed(
                            self.hass,
                            entry_id,
                            installed.partition(" build ")[0],
                            parse_build_request(installed),
                            verified_success=True,
                            webview_completed=True,
                        )
                finally:
                    release_panel_operation(self.hass, entry_id)
                coordinator = getattr(
                    getattr(entry, "runtime_data", None), "coordinator", None
                )
                if goal is None:
                    # The update is confirmed: finish the setup it left owed,
                    # and confirm a build an earlier cleared update awaited.
                    _start_owed_setup(self.hass, entry_id)
                    _confirm_awaited(self.hass, entry_id)
                elif isinstance(coordinator, HaPaneldDataUpdateCoordinator):
                    await _async_refresh_then_finish_setup(
                        self.hass, self.issue_id, entry_id, coordinator
                    )
                return "_update_completed"
            if (
                state is not None
                and state.state == STATE_OFF
                and isinstance(installed, str)
                and offered == installed
            ):
                if previous.get("webview_pending"):
                    return "retry_cannot_prove_safe"
                # An identical version label can belong to the other APK.
                if (
                    requires_app_completion_proof(self.hass, self.issue_id, previous)
                    or saved_target_renderer(previous.get("artifact")) is not None
                ):
                    entry = self.hass.config_entries.async_get_entry(entry_id)
                    coordinator = getattr(
                        getattr(entry, "runtime_data", None), "coordinator", None
                    )
                    if isinstance(
                        coordinator, HaPaneldDataUpdateCoordinator
                    ) and await _async_refresh_then_finish_setup(
                        self.hass, self.issue_id, entry_id, coordinator
                    ):
                        return "_update_completed"
                    return "retry_failed"
                if not app_reached:
                    # A missing offer is not proof that the saved app target landed.
                    return "retry_cannot_prove_safe"
                # The panel reached the saved target and nothing newer is offered;
                # asking Home Assistant to install would only be refused. What
                # the update left owed is finished now, and a build an earlier
                # cleared update awaited is confirmed with it.
                _start_owed_setup(self.hass, entry_id)
                _confirm_awaited(self.hass, entry_id)
                return None
            saved_artifact = previous.get("artifact")
            pin: tuple[str, ReleaseArtifact] | None = None
            if isinstance(saved_artifact, dict):
                tag = saved_artifact.get("tag")
                stable = isinstance(tag, str) and not is_feed_build_tag(tag)
                descriptor = saved_artifact.get("descriptor")
                saved_version = saved_artifact.get("version")
                if stable and isinstance(descriptor, dict):
                    code = descriptor.get("version_code")
                    if (
                        isinstance(saved_version, str)
                        and isinstance(code, int)
                        and offered in (saved_version, build_label(saved_version, code))
                    ):
                        # HA appends the code to a stable offer after seeing
                        # the same version name on the panel.
                        target = offered
            current_retry = (
                isinstance(offered, str) and offered != installed and offered != target
            )
            if isinstance(saved_artifact, dict) and not current_retry:
                tag = saved_artifact.get("tag")
                if not isinstance(tag, str):
                    raise RetrySafetyHold("retry_release_changed")
                try:
                    current = await async_resolve_install_choice(self.hass, tag)
                except ReleaseResolutionError as err:
                    raise RetrySafetyHold("retry_release_changed") from err
                # Retry only the approved digest, even if the release now
                # advertises additional renderer builds.
                current = next(
                    (
                        candidate
                        for candidate in current.variants
                        if candidate.sha256 == saved_artifact.get("sha256")
                    ),
                    current,
                )
                if json.dumps(artifact_record(current), sort_keys=True) != json.dumps(
                    saved_artifact, sort_keys=True
                ):
                    raise RetrySafetyHold("retry_release_changed")
                # One feed version can identify several APKs. Keep the exact
                # reviewed artifact through the update service as well.
                pin = (entry_id, current)
            service_data = {"entity_id": entity_id}
            # Home Assistant refuses a version for an entity that cannot pick
            # one; a stable-only entity installs its current offer instead.
            if (
                not current_retry
                and isinstance(target, str)
                and (
                    state is None
                    or UpdateEntityFeature.SPECIFIC_VERSION
                    & state.attributes.get("supported_features", 0)
                )
            ):
                service_data["version"] = target

            @callback
            def _mirror_progress(event: Event[EventStateChangedData]) -> None:
                # The spinner shows the same progress as the update itself.
                new_state = event.data["new_state"]
                value = (
                    new_state.attributes.get("update_percentage")
                    if new_state is not None
                    else None
                )
                if isinstance(value, int | float):
                    self.async_update_progress(min(max(value / 100, 0.0), 1.0))

            stop_mirror = async_track_state_change_event(
                self.hass, entity_id, _mirror_progress
            )
            token = stable_retry_artifact.set(pin)
            try:
                await self.hass.services.async_call(
                    Platform.UPDATE,
                    "install",
                    service_data,
                    blocking=True,
                )
            except HomeAssistantError as err:
                # An update that began after the state was read is refused,
                # by Home Assistant or by the panel's own operation claim.
                state = self.hass.states.get(entity_id)
                if err.translation_key == "update_busy" or (
                    state is not None and state.attributes.get("in_progress")
                ):
                    return "retry_panel_busy"
                raise
            finally:
                stable_retry_artifact.reset(token)
                stop_mirror()
            return "_update_completed"
        except RetrySafetyHold as err:
            await async_record_retry_hold(self.hass, self.issue_id, previous, err)
            return err.reason
        except UpdateReportStorageError:
            # The failed Store cannot record a more recent Retry report.
            raise
        except PanelNoSpaceError as err:
            # The panel is well, so no check of its state is owed.
            self._retry_reason = await _async_error_message(self.hass, err)
            return "retry_failed_reason"
        except PanelInstallFailureError:
            # The update entity recorded the new terminal result and owner action.
            return "retry_failed"
        except Exception as err:
            await async_record_retry_hold(self.hass, self.issue_id, previous, err)
            self._retry_reason = await _async_error_message(self.hass, err)
            return "retry_failed_reason"


@callback
def _confirm_awaited(hass: HomeAssistant, entry_id: str) -> None:
    """Try again's reach rule counted the builds a cleared update awaits."""
    async_try_again_confirmed_awaited(hass, entry_id)


def _start_owed_setup(
    hass: HomeAssistant, entry_id: str, *, after: asyncio.Task[Any] | None = None
) -> None:
    """Run the device setup pass a confirmed update left owed.

    Try again is the owner's request for the whole update, its last step
    included; a pass that cannot finish leaves the setup Repair.
    """
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is not None:
        async_start(hass, entry, after=after, retry=True)


async def _async_refresh_then_finish_setup(
    hass: HomeAssistant,
    issue_id: str,
    entry_id: str,
    coordinator: HaPaneldDataUpdateCoordinator,
) -> bool:
    """Confirm a saved APK through a refresh, then finish the setup it left owed.

    Only the panel's own proof in that refresh resolves the update Repair. The
    pass counts as running from now, so Finish setting up never shows while
    the refresh resolves it; it starts its tries only if that confirmed the
    update, and otherwise the update keeps what is owed. An owner who cleared
    or ignored the Repair meanwhile dismissed it; that confirms nothing.
    Returns whether the update was confirmed.
    """

    async def confirm() -> bool:
        await coordinator.async_refresh()
        return not update_unconfirmed(hass, entry_id)

    # Not started eagerly: the pass is marked running before the refresh
    # can resolve the Repair.
    confirmed = hass.async_create_task(
        confirm(), f"{DOMAIN} confirm {issue_id}", eager_start=False
    )
    _start_owed_setup(hass, entry_id, after=confirmed)
    return await asyncio.shield(confirmed)


async def _async_error_message(hass: HomeAssistant, err: Exception) -> str | None:
    """The owner-facing text a keyed error carries, in Home Assistant's language."""
    domain = getattr(err, "translation_domain", None)
    key = getattr(err, "translation_key", None)
    if not isinstance(domain, str) or not isinstance(key, str):
        return None
    strings = await async_get_translations(
        hass, hass.config.language, "exceptions", [domain]
    )
    message = strings.get(f"component.{domain}.exceptions.{key}.message")
    if message is None:
        return None
    values = getattr(err, "translation_placeholders", None) or {}
    # One pass: braces inside a panel name or reason stay as written.
    return re.sub(
        r"\{(\w+)\}",
        lambda match: str(values.get(match[1], match[0])),
        message,
    )


class PanelPermissionFlow(RepairReportFlow):
    """Explain manual commissioning and recheck what the named panel now holds."""

    def __init__(self, entry_id: str) -> None:
        self._entry_id = entry_id

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        if self.hass.config_entries.async_get_entry(self._entry_id) is None:
            # A Repair of a removed panel clears itself there.
            return await self.async_step_commission_permissions()
        return self.async_show_menu(
            step_id="init",
            menu_options=["commission_permissions", SUPPORT_STEP],
            description_placeholders=self.menu_placeholders(),
        )

    def report_entry_id(self) -> str | None:
        return self._entry_id

    async def async_step_commission_permissions(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None or entry.domain != DOMAIN:
            return await _async_entry_removed(self)
        if (report := await async_report_choice(self, user_input)) is not None:
            return report
        errors = {}
        if user_input is not None:
            coordinator = getattr(
                getattr(entry, "runtime_data", None), "coordinator", None
            )
            if isinstance(coordinator, HaPaneldDataUpdateCoordinator):
                previous = coordinator.data
                # async_refresh waits for a fresh read; async_request_refresh
                # may merely schedule a debounced poll and retain old data.
                await coordinator.async_refresh()
                if (
                    self.hass.config_entries.async_get_entry(self._entry_id)
                    is not entry
                ):
                    return await _async_entry_removed(self)
                snapshot: PanelSnapshot | None = coordinator.data
                if (
                    not coordinator.last_update_success
                    or snapshot is previous
                    or getattr(
                        getattr(entry, "runtime_data", None), "coordinator", None
                    )
                    is not coordinator
                ):
                    snapshot = None
                status = snapshot.status if snapshot is not None else None
                permissions = (
                    permission_observations(self.hass, entry, status)
                    if status is not None
                    else None
                )
                if permissions_held(permissions):
                    return self.async_create_entry(data={})
                if permissions is not None and "missing" in permissions.values():
                    errors["base"] = "permissions_missing"
            if not errors:
                errors["base"] = "permissions_unreadable"
        return self.async_show_form(
            step_id="commission_permissions",
            data_schema=(
                self.failed("commission_permissions", errors["base"])
                if errors
                else vol.Schema({})
            ),
            description_placeholders={"panel": panel_display_name(self.hass, entry)},
            errors=errors,
        )


class AdbAuthorizationFlow(RepairReportFlow):
    """Offer the configured panel the same authorization as its Options flow."""

    def __init__(self, entry_id: str) -> None:
        self._entry_id = entry_id
        self._adb_authorization = AdbAuthorization()

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        if self.hass.config_entries.async_get_entry(self._entry_id) is None:
            # A Repair of a removed panel clears itself there.
            return await self.async_step_authorize_adb()
        return self.async_show_menu(
            step_id="init",
            menu_options=["authorize_adb", SUPPORT_STEP],
            description_placeholders=self.menu_placeholders(),
        )

    def report_entry_id(self) -> str | None:
        return self._entry_id

    async def async_step_authorize_adb(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None or entry.domain != DOMAIN:
            return await _async_entry_removed(self)
        if (report := await async_report_choice(self, user_input)) is not None:
            return report
        panel = panel_display_name(self.hass, entry)
        form = await async_authorize_adb_form(
            self,
            entry,
            panel,
            user_input,
            self._adb_authorization,
            failed=partial(self.failed, "authorize_adb"),
        )
        if form is not None:
            return form
        return self.async_create_entry(data={})

    async def async_step_authorize_adb_done(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Show the wait's outcome, ignoring progress input."""
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None or entry.domain != DOMAIN:
            return await _async_entry_removed(self)
        form = await async_authorize_adb_form(
            self,
            entry,
            panel_display_name(self.hass, entry),
            None,
            self._adb_authorization,
            done=True,
            failed=partial(self.failed, "authorize_adb"),
        )
        if form is not None:
            return form
        return self.async_create_entry(data={})


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, str | int | float | None] | None,
) -> RepairsFlow:
    """Create the fix flow for a Panel Assistant issue."""
    values = data or {}
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    if issue is not None and issue.translation_key in REPORT_ONLY_ISSUES:
        return ReportOnlyFlow()
    if issue_id.startswith(f"{ISSUE_PANEL_ROOT_LOST}_"):
        entry_id = values.get("entry_id")
        if not isinstance(entry_id, str) or issue_id != root_issue_id(entry_id):
            raise UnknownStep
        return PanelRootLostFlow(entry_id)
    if issue_id.startswith(f"{ISSUE_RENDERER_BELOW_FLOOR}_"):
        entry_id = values.get("entry_id")
        if not isinstance(entry_id, str) or issue_id != floor_issue_id(entry_id):
            raise UnknownStep
        return RendererBelowFloorFlow(entry_id)
    if issue_id.startswith(f"{ISSUE_REMOVE_FROM_PANEL}_"):
        entry_id = values.get("entry_id")
        if not isinstance(entry_id, str) or issue_id != removal_issue_id(entry_id):
            raise UnknownStep
        return RemoveFromPanelFlow(entry_id)
    if issue_id == ISSUE_RESTART_REQUIRED:
        return RestartRequiredFlow()
    if issue_id.startswith(f"{ISSUE_DEVICE_SETUP}_"):
        entry_id = values.get("entry_id")
        if not isinstance(entry_id, str) or issue_id != device_setup_issue_id(entry_id):
            raise UnknownStep
        return DeviceSetupFlow(entry_id)
    if issue_id.startswith(f"{ISSUE_SHELLY_OVERLAY}_"):
        entry_id = values.get("entry_id")
        if not isinstance(entry_id, str) or issue_id != shelly_overlay_issue_id(
            entry_id
        ):
            raise UnknownStep
        return ShellyOverlayFlow(entry_id)
    if issue_id.startswith(f"{ISSUE_PANEL_PERMISSIONS}_"):
        entry_id = values.get("entry_id")
        if not isinstance(entry_id, str) or issue_id != permission_issue_id(entry_id):
            raise UnknownStep
        return PanelPermissionFlow(entry_id)
    if issue_id.startswith(f"{ISSUE_ADB_AUTHORIZATION}_"):
        entry_id = values.get("entry_id")
        if not isinstance(entry_id, str) or issue_id != adb_authorization_issue_id(
            entry_id
        ):
            raise UnknownStep
        return AdbAuthorizationFlow(entry_id)
    if issue_id.startswith(f"{ISSUE_IDENTITY}_"):
        return PanelIdentityFlow(values)
    if issue_id.startswith(f"{ISSUE_INSTALLER_FAILURE}_"):
        return InstallerFailureFlow()
    entry_id = values.get(ISSUE_DATA_ENTRY_ID)
    user_id = values.get(ISSUE_DATA_USER_ID)
    # The flow reads the entry itself to decide which confirmation to show.
    if (
        not issue_id.startswith(f"{ISSUE_PANEL_USER_MISMATCH}_")
        or not isinstance(entry_id, str)
        or not isinstance(user_id, str)
    ):
        raise UnknownStep
    return PanelUserBindingFlow(
        entry_id, user_id, former_setup=values.get(ISSUE_DATA_FORMER_SETUP) is True
    )
