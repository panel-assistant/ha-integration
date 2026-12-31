"""Repairs for Panel Assistant: an administrator binds a panel to its user."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import asdict
from typing import Any
from urllib.parse import urlencode

import voluptuous as vol
from homeassistant.components.repairs import RepairsFlow, RepairsFlowResult
from homeassistant.components.update import DATA_COMPONENT as UPDATE_COMPONENT
from homeassistant.components.update import UpdateEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_OFF, Platform
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResultType, UnknownStep
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig
from homeassistant.helpers.translation import async_get_translations

from .build_feed import parse_build_request
from .client import (
    CannotConnectError,
    HaPaneldClient,
    InvalidAddressError,
    InvalidResponseError,
    is_valid_discovery_id,
    normalize_address,
)
from .config_flow import AdbAuthorization, async_authorize_adb_form
from .const import (
    CONF_DEVICE_SETUP_AWAITS,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
    help_url,
    update_unique_id,
)
from .coordinator import HaPaneldDataUpdateCoordinator, PanelSnapshot
from .device import panel_display_name
from .device_setup import ISSUE_DEVICE_SETUP, DeviceSetupFlow, device_setup_issue_id
from .identity import (
    ISSUE_IDENTITY,
    can_confirm_identity,
    confirm_identity,
    is_installation,
)
from .install_executor import async_get_install_executor
from .install_jobs import async_get_install_job_manager
from .install_receipt import InstallPhase
from .panel_operations import claim_panel_operation, release_panel_operation
from .release import ReleaseResolutionError
from .release_catalog import async_resolve_install_choice
from .repairs_failure import (
    ISSUE_ADB_AUTHORIZATION,
    ISSUE_INSTALLER_FAILURE,
    RetrySafetyHold,
    adb_authorization_issue_id,
    async_clear_failure,
    async_clear_judged_failure,
    async_clear_update_failure_if_installed,
    async_compact_support_report,
    async_delete_issue_and_report,
    async_failure_events,
    async_record_retry_hold,
    async_record_sent_report,
    async_report_snapshot,
    async_retry_install_job,
    names_app_build,
    update_failure_entry_id,
    updates_reached,
)
from .repairs_permission import (
    ISSUE_PANEL_PERMISSIONS,
    permission_issue_id,
    permission_observations,
    permissions_held,
)
from .repairs_removal import (
    ISSUE_REMOVE_FROM_PANEL,
    RemoveFromPanelFlow,
    removal_issue_id,
)
from .repairs_restart import ISSUE_RESTART_REQUIRED, RestartRequiredFlow
from .repairs_root import ISSUE_PANEL_ROOT_LOST, PanelRootLostFlow, root_issue_id
from .repairs_send import (
    REPORT_ONLY_ISSUES,
    SEND_STEPS,
    RepairReportFlow,
    ReportOnlyFlow,
)
from .repairs_webview import (
    async_dismiss_webview_transaction,
    async_read_webview_transaction,
    async_update_webview,
)
from .support_report import async_send_support_report
from .transport_binding import (
    ISSUE_DATA_ENTRY_ID,
    ISSUE_DATA_USER_ID,
    ISSUE_PANEL_USER_MISMATCH,
    async_bind_user,
    async_confirmable_user,
    async_delete_binding_issue,
)
from .webview import WEBVIEW_HOST

ABORT_ENTRY_REMOVED = "entry_removed"
ABORT_USER_UNAVAILABLE = "user_unavailable"
_NOT_SHOWN = object()


async def _async_entry_removed(flow: RepairsFlow) -> RepairsFlowResult:
    """Clear a Repair whose panel was removed, and say so."""
    await async_delete_issue_and_report(flow.hass, flow.issue_id)
    return flow.async_abort(reason=ABORT_ENTRY_REMOVED)


_LOGGER = logging.getLogger(__name__)

SUPPORT_REPORT_GUIDE_URL = "https://panel-assistant.io/go/support-report"
REPORT_ISSUE_URL = "https://panel-assistant.io/go/report-issue"
# /go drops a query on its way to GitHub, so the prefilled issue goes direct.
NEW_ISSUE_URL = "https://github.com/panel-assistant/ha-integration/issues/new"


def report_issue_url(reference: str, *, title: str = "Failed install or update") -> str:
    """A new issue with the reference already in its title and body."""
    return f"{NEW_ISSUE_URL}?" + urlencode(
        {
            "title": f"{title} (support report {reference})",
            "body": (
                f"Support report reference: {reference}\n\n"
                "What were you doing?\n\n\nWhat happened on the panel?\n"
            ),
        }
    )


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
            menu_options=["confirm_identity", *SEND_STEPS],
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
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={"panels": self._panels},
        )


class PanelUserBindingFlow(RepairReportFlow):
    """Confirm the user a panel asked to connect as, then bind the panel to it.

    The user is the one the issue named when this flow started. A later
    ``hello`` from someone else changes the issue, never this flow, so the
    administrator binds exactly the user they were shown.
    """

    def __init__(self, entry_id: str, user_id: str) -> None:
        """Remember the entry and the user this flow was started for."""
        self._entry_id = entry_id
        self._user_id = user_id
        # The binding the shown form described. Submitting it binds only if the
        # entry is still bound that way.
        self._shown_binding: object = _NOT_SHOWN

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
            menu_options=[self._confirmation(), *SEND_STEPS],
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
        user = await async_confirmable_user(self.hass, self._user_id)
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
            async_bind_user(self.hass, entry, user.id)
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
        self._adb_authorization = AdbAuthorization()
        self._sent_reference: str | None = None
        # The report, and the Repair generation, the open Send confirmation describes.
        self._confirmed_digest: str | None = None
        self._confirmed_generation: str | None = None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        entry_id = update_failure_entry_id(
            self.issue_id, await async_failure_events(self.hass, self.issue_id)
        )
        if entry_id is not None and not self.hass.config_entries.async_get_entry(
            entry_id
        ):
            return await _async_entry_removed(self)
        options = ["retry", "send_report", "support_report", "clear_error"]
        entry = self._adb_entry()
        if entry is not None:
            options.insert(1, "authorize_adb")
        placeholders = await self._async_webview_guidance()
        if entry is not None:
            placeholders["panel"] = panel_display_name(self.hass, entry)
        return self.async_show_menu(
            step_id="init",
            menu_options=options,
            description_placeholders=placeholders,
        )

    async def _async_webview_guidance(self) -> dict[str, str]:
        """Explain the latest saved panel observation without starting more work."""
        # A retry can replace the registry issue while its original WebView
        # dialog stays open. Supply a fallback even for that older dialog;
        # other installer descriptions simply do not use these placeholders.
        events = await async_failure_events(self.hass, self.issue_id)
        latest = events[-1] if events else {}
        # The open dialog keeps its original translation key. A safety hold
        # can replace the issue before a WebView check even starts.
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        if (
            issue is not None
            and issue.translation_key == "installer_failure_retry_hold"
            and latest.get("kind") == "retry_hold"
        ):
            errors = await async_get_translations(
                self.hass, self.hass.config.language, "issues", [DOMAIN]
            )
            prefix = f"component.{DOMAIN}.issues.{issue.translation_key}.fix_flow.error"
            guidance = errors.get(
                f"{prefix}.{latest.get('reason')}", errors[f"{prefix}.retry_failed"]
            )
            return {
                **(issue.translation_placeholders or {}),
                "webview_guidance": guidance,
                "webview_guide_url": help_url("update-webview"),
                "retry_guidance": f"\n\n{guidance}",
            }
        value = latest.get("webview")
        webview = value if isinstance(value, dict) else {}
        reason = webview.get("transaction_reason")
        action = "unknown"
        if webview.get("reason") == "current":
            action = "current"
        elif (
            webview.get("reason") == "no_install_route"
            or reason == "install_unavailable"
        ):
            action = "installer"
        elif reason == "install_refused":
            action = "refused"
        elif reason == "artifact_mismatch":
            action = "mismatch"
        elif webview.get("transaction_state") == "submitted_unknown":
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
        }:
            action = "retry"
        strings = await async_get_translations(
            self.hass, self.hass.config.language, "common", [DOMAIN]
        )
        prefix = f"component.{DOMAIN}.common.webview_recovery_"
        return {
            # Hassfest refuses a URL in a string: the site arrives as a placeholder.
            "retry_guidance": "",
            "webview_guidance": strings[f"{prefix}{action}"].replace(
                "{webview_site}", f"https://{WEBVIEW_HOST}"
            ),
            "webview_guide_url": help_url("update-webview"),
        }

    def _adb_entry(self) -> ConfigEntry | None:
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        data = issue.data if issue is not None else None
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
        panel = panel_display_name(self.hass, entry)
        form = await async_authorize_adb_form(
            self, entry, panel, user_input, self._adb_authorization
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
        )
        if form is not None:
            return form
        return await self.async_step_init()

    async def async_step_support_report(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        if user_input is not None:
            return await self.async_step_init()
        report = await async_compact_support_report(self.hass, self.issue_id)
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
                "guide_url": SUPPORT_REPORT_GUIDE_URL,
                "issue_url": REPORT_ISSUE_URL,
            },
        )

    async def async_step_send_report(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Upload the full report after the owner confirms what it contains."""
        errors: dict[str, str] = {}
        if user_input is None:
            # Send only the report this confirmation was opened for.
            snapshot = await async_report_snapshot(self.hass, self.issue_id)
            self._confirmed_digest = snapshot.digest
            self._confirmed_generation = snapshot.generation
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
            step_id="send_report",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={
                "guide_url": SUPPORT_REPORT_GUIDE_URL,
                "issue_url": REPORT_ISSUE_URL,
            },
        )

    async def _async_send_report(self) -> str | None:
        """Return the reference for the current report, uploading it only once."""
        snapshot = await async_report_snapshot(self.hass, self.issue_id)
        digest, generation = snapshot.digest, snapshot.generation
        # Checked after the last await, so a cleared or replaced report is never sent.
        if ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id) is None:
            return _REPORT_CLEARED
        if digest != self._confirmed_digest or generation != self._confirmed_generation:
            return _REPORT_CHANGED
        sent = snapshot.sent.get(digest)
        if sent is not None:
            return sent

        async def remember(reference: str) -> None:
            await async_record_sent_report(self.hass, self.issue_id, reference, digest)

        # Dialogs confirming the same report share one upload and one reference;
        # uploads of different reports for this Repair run side by side. A closed
        # dialog cancels only its wait: the upload still records its reference.
        return await async_send_support_report(
            self.hass, (self.issue_id, digest), snapshot.body, remember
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
        # What it clears stays unconfirmed: read in the same step.
        events = await async_clear_failure(self.hass, self.issue_id)
        entry_id = update_failure_entry_id(self.issue_id, events)
        entry = self.hass.config_entries.async_get_entry(entry_id) if entry_id else None
        updates = [e for e in events if e.get("kind") == "update"]
        if entry is not None and updates:
            # Written before Core deletes the Repair, whose removal settles.
            from .device_setup import async_await_update

            async_await_update(self.hass, entry, updates)
            if not any(names_app_build(update) for update in updates):
                async_dismiss_webview_transaction(self.hass, entry)
        return self.async_create_entry(data={})

    async def async_step_retry(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Retry in this repair, keeping the underlying installer process-owned."""
        if self._retry_task is None:
            self._retry_task = self.hass.async_create_task(
                self._async_retry(), f"retry panel failure {self.issue_id}"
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
        try:
            reason = task.result()
        except Exception:
            reason = "retry_failed"
        self._retry_task = None
        if reason == "_update_completed":
            if (
                ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
                is not None
            ):
                return await self.async_step_init()
            return self.async_create_entry(data={})
        if reason is None:
            if not await async_clear_judged_failure(
                self.hass, self.issue_id, self._retry_judged
            ):
                # A newer failure joined the report meanwhile: it stays.
                return await self.async_step_init()
            return self.async_create_entry(data={})
        if reason == "retry_failed_reason" and self._retry_reason is None:
            reason = "retry_failed"
        placeholders = await self._async_webview_guidance()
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
        previous = next(
            (
                event
                for event in reversed(events)
                if event.get("kind") in {"install", "update"}
            ),
            None,
        )
        if previous is None:
            return "retry_cannot_prove_safe"
        try:
            if previous["kind"] == "install":
                manager = await async_get_install_job_manager(self.hass)
                receipt = await manager.async_get(previous["job_id"])
                fresh = await async_retry_install_job(self.hass, receipt)
                executor = await async_get_install_executor(self.hass)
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
            entry_id = previous["entry_id"]
            entity_id = er.async_get(self.hass).async_get_entity_id(
                Platform.UPDATE, DOMAIN, update_unique_id(entry_id)
            )
            if entity_id is None:
                raise RetrySafetyHold("retry_update_unavailable")
            state = self.hass.states.get(entity_id)
            if state is not None and state.attributes.get("in_progress"):
                # The update is still running; its own outcome ends this Repair.
                return "retry_panel_busy"
            offered = state.attributes.get("latest_version") if state else None
            installed = (
                state.attributes.get("installed_version", state.state)
                if state
                else None
            )
            # The rule the health poll confirms the update by: every build the
            # Repair's updates named, and any an earlier cleared Repair's
            # update still awaits; one that named no build needs one newer
            # than the panel ran before it.
            owner = self.hass.config_entries.async_get_entry(entry_id)
            awaited = owner.data.get(CONF_DEVICE_SETUP_AWAITS) if owner else None
            app_reached = isinstance(installed, str) and updates_reached(
                [event for event in events if event.get("kind") == "update"]
                + (awaited if isinstance(awaited, list) else []),
                installed.partition(" build ")[0],
                parse_build_request(installed),
                webview_completed=True,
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
                # The update is confirmed: finish the setup it left owed.
                _start_owed_setup(self.hass, entry_id)
                return "_update_completed"
            if (
                state is not None
                and state.state == STATE_OFF
                and isinstance(installed, str)
                and offered == installed
            ):
                if previous.get("webview_pending") or not app_reached:
                    # A missing offer is not proof that the saved app target landed.
                    return "retry_cannot_prove_safe"
                # The panel reached the saved target and nothing newer is offered;
                # asking Home Assistant to install would only be refused. What
                # the update left owed is finished now, and a build an earlier
                # cleared update awaited is confirmed with it.
                _start_owed_setup(self.hass, entry_id)
                await async_clear_update_failure_if_installed(
                    self.hass,
                    entry_id,
                    installed.partition(" build ")[0],
                    parse_build_request(installed),
                )
                return None
            current_retry = (
                isinstance(offered, str)
                and offered != installed
                and offered != previous.get("target_version")
            )
            saved_artifact = previous.get("artifact")
            if isinstance(saved_artifact, dict) and not current_retry:
                tag = saved_artifact.get("tag")
                if not isinstance(tag, str):
                    raise RetrySafetyHold("retry_release_changed")
                try:
                    current = await async_resolve_install_choice(self.hass, tag)
                except ReleaseResolutionError as err:
                    raise RetrySafetyHold("retry_release_changed") from err
                if json.dumps(asdict(current), sort_keys=True) != json.dumps(
                    saved_artifact, sort_keys=True
                ):
                    raise RetrySafetyHold("retry_release_changed")
            service_data = {"entity_id": entity_id}
            # Home Assistant refuses a version for an entity that cannot pick
            # one; a stable-only entity installs its current offer instead.
            if (
                not current_retry
                and isinstance(previous.get("target_version"), str)
                and (
                    state is None
                    or UpdateEntityFeature.SPECIFIC_VERSION
                    & state.attributes.get("supported_features", 0)
                )
            ):
                service_data["version"] = previous["target_version"]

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
                component = self.hass.data.get(UPDATE_COMPONENT)
                entity = component.get_entity(entity_id) if component else None
                if err.translation_key == "update_busy" or (
                    entity is not None and entity.in_progress
                ):
                    return "retry_panel_busy"
                raise
            finally:
                stop_mirror()
            return "_update_completed"
        except RetrySafetyHold as err:
            await async_record_retry_hold(self.hass, self.issue_id, previous, err)
            return err.reason
        except Exception as err:
            await async_record_retry_hold(self.hass, self.issue_id, previous, err)
            self._retry_reason = await _async_error_message(self.hass, err)
            return "retry_failed_reason"


@callback
def _start_owed_setup(hass: HomeAssistant, entry_id: str) -> None:
    """Run the device setup pass a confirmed update left owed.

    Try again is the owner's request for the whole update, its last step
    included; a pass that cannot finish leaves the setup Repair.
    """
    from .device_setup import async_start

    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is not None:
        async_start(hass, entry, retry=True)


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
            menu_options=["commission_permissions", *SEND_STEPS],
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
            data_schema=vol.Schema({}),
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
            menu_options=["authorize_adb", *SEND_STEPS],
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
        panel = panel_display_name(self.hass, entry)
        form = await async_authorize_adb_form(
            self, entry, panel, user_input, self._adb_authorization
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
    return PanelUserBindingFlow(entry_id, user_id)
