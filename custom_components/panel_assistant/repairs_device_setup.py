"""The Repair for a panel whose device setup has not finished."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from functools import partial
from typing import Any

import voluptuous as vol
from homeassistant.components.repairs import RepairsFlowResult
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.helpers import issue_registry as ir

from . import device_setup as setup
from .adb_authorization import AdbAuthorization, async_authorize_adb_form
from .const import CONF_DEVICE_SETUP, CONF_DEVICE_SETUP_OWED, DOMAIN
from .panel_names import panel_display_name
from .panel_operations import idle_panel_operation_revision
from .repairs_send import RepairReportFlow, async_report_choice
from .status import web_viewer_too_old
from .support_page import SUPPORT_STEP, chose_manual


@dataclass(frozen=True, slots=True)
class _DebuggingRequest:
    """The panel and setup debt that led to the explicit consent screen."""

    did: str | None
    address: str | None
    issue: ir.IssueEntry
    operation_revision: int
    panel: str


def _without_identity(record: Any, *, redact: bool) -> Any:
    """The recorded pass, or an entry's older marker such as ``adopt``.

    The panel's identity goes only in a sent report.
    """
    if not (redact and isinstance(record, dict)):
        return record
    return {key: value for key, value in record.items() if key != "did"}


class DeviceSetupFlow(RepairReportFlow):
    """Run the setup pass and ask for debugging consent when it needs it."""

    def __init__(self, entry_id: str) -> None:
        self._entry_id = entry_id
        self._debugging_request: _DebuggingRequest | None = None
        self._adb_authorization = AdbAuthorization()
        self._confirmed_pass: object | None = None

    async def async_step_support(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Refresh an open Support page when its setup pass has ended."""
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        owed = setup._debt(entry) if entry is not None else None
        if owed is not self._confirmed_pass and not chose_manual(user_input):
            user_input = None
        self._confirmed_pass = owed
        return await super().async_step_support(user_input)

    def report_entry_id(self) -> str | None:
        return self._entry_id

    def report_details(self, *, redact: bool) -> dict[str, Any]:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        data = entry.data if entry is not None else {}
        return {
            "device_setup": {
                "owed": data.get(CONF_DEVICE_SETUP_OWED),
                "running": setup._running(self.hass, self._entry_id) is not None,
                "last_finished": _without_identity(
                    data.get(CONF_DEVICE_SETUP), redact=redact
                ),
                "tries_kept": (
                    f"the latest {setup.SETUP_ATTEMPTS} since Home Assistant started"
                ),
                # Android's own answer to the newest try's device admin claim;
                # after a restart, the last pass's last try.
                "newest_attempt": setup.attempt_details(self.hass, self._entry_id),
            }
        }

    def report_events(self) -> list[dict[str, Any]]:
        return list(setup.recent_tries(self._entry_id))

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        # Core passes issue metadata here; only a chosen option acts.
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None or entry.domain != DOMAIN:
            return await self.async_step_confirm_setup()
        placeholders = {
            "panel": panel_display_name(self.hass, entry),
            "learn_more_url": setup._learn_more_url(),
        }
        snapshot = getattr(setup._coordinator(entry), "data", None)
        step = "init"
        if (
            snapshot is not None
            and not snapshot.health.setup_complete
            and web_viewer_too_old(snapshot.status)
        ):
            step = "browser_engine"
            webview = snapshot.status.webview
            version = webview and (
                webview.provider_engine_version or webview.provider_version
            )
            placeholders["webview"] = f"WebView {version}" if version else "WebView"
        return self.async_show_menu(
            step_id=step,
            menu_options=["confirm_setup", SUPPORT_STEP, "stop_asking"],
            description_placeholders=placeholders,
        )

    async def async_step_browser_engine(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """The same menu; Home Assistant needs a handler for the step it shows."""
        return await self.async_step_init()

    async def async_step_stop_asking(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Leave the panel as it is; nothing is sent to it."""
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if (
            entry is None
            or entry.domain != DOMAIN
            or setup.update_unconfirmed(self.hass, entry.entry_id)
        ):
            return await self.async_step_confirm_setup()
        setup.async_stop_asking(self.hass, entry)
        return self.async_create_entry(data={})

    async def async_step_confirm_setup(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None or entry.domain != DOMAIN:
            ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
            return self.async_abort(
                reason="entry_removed",
                description_placeholders={"learn_more_url": setup._learn_more_url()},
            )
        if setup.update_unconfirmed(self.hass, entry.entry_id):
            # A dialog opened before the update failed or was cleared: the pass
            # now belongs to that update, and what is owed stays for it.

            return self.async_abort(
                reason="update_unconfirmed",
                description_placeholders={
                    "panel": panel_display_name(self.hass, entry),
                    "learn_more_url": setup._learn_more_url(),
                },
            )
        if (chosen := await async_report_choice(self, user_input)) is not None:
            return chosen
        errors: dict[str, str] = {}
        if user_input is not None:
            coordinator = setup._coordinator(entry)
            if CONF_DEVICE_SETUP_OWED not in entry.data:
                ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
                return self.async_create_entry(data={})
            if setup._running(self.hass, self._entry_id) is not None:
                errors["base"] = "panel_busy"
            elif coordinator is None:
                errors["base"] = "panel_not_loaded"
            else:

                def report(key: str) -> None:
                    errors["base"] = key

                entry_id = self._entry_id
                did, address = entry.unique_id, entry.data.get(CONF_ADDRESS)
                run = setup._Run(task=asyncio.current_task())
                runs = setup._runs(self.hass)
                runs[entry_id] = run
                try:
                    record = await setup.async_attempt(
                        self.hass,
                        entry,
                        coordinator,
                        approval=True,
                        refresh=True,
                        on_failure=report,
                    )
                    current = self.hass.config_entries.async_get_entry(entry_id)
                    if current is None or current.domain != DOMAIN:
                        ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
                        return self.async_abort(
                            reason="entry_removed",
                            description_placeholders={
                                "learn_more_url": setup._learn_more_url()
                            },
                        )
                    if CONF_DEVICE_SETUP_OWED not in current.data:
                        return self.async_create_entry(data={})
                    if run.generation:
                        errors["base"] = "panel_busy"
                    elif record is not None and (
                        key := setup._update_unconfirmed_error(self.hass, entry_id)
                    ):
                        # The update's Repair was raised again while the panel
                        # was set up: the result is left to that Repair.
                        errors["base"] = key
                    elif record is not None:
                        if setup._async_finished(
                            self.hass, entry_id, did, address, record, True
                        ):
                            return self.async_create_entry(data={})
                        errors["base"] = "panel_identity_changed"
                    else:
                        errors.setdefault("base", "panel_setup_failed")
                finally:
                    del runs[entry_id]
                    setup.async_keep_last_try(self.hass, entry_id)
                    current = self.hass.config_entries.async_get_entry(entry_id)
                    if (
                        run.generation
                        and current is not None
                        and current.domain == DOMAIN
                    ):
                        setup.async_start(self.hass, current)
        if errors.get("base") == "panel_adb_unauthorized":
            issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
            revision = idle_panel_operation_revision(self.hass, self._entry_id)
            if issue is not None and revision is not None:
                self._debugging_request = _DebuggingRequest(
                    entry.unique_id,
                    entry.data.get(CONF_ADDRESS),
                    issue,
                    revision,
                    panel_display_name(self.hass, entry),
                )
                return await self.async_step_authorize_adb()
            errors["base"] = "panel_busy"
        return self._show_confirmation(entry, errors)

    async def async_step_authorize_adb(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        request = self._debugging_request
        task = self._adb_authorization.task
        if request is not None and task is not None:
            # Core requires progress to finish before the next step can
            # recheck entry identity and return a form or finish the Repair.
            if task.done():
                return self.async_show_progress_done(next_step_id="authorize_adb_done")
            return self.async_show_progress(
                step_id="authorize_adb",
                progress_action="authorize_adb",
                description_placeholders={"panel": request.panel},
                progress_task=task,
            )
        return await self._async_authorize_adb(user_input, done=False)

    async def async_step_authorize_adb_done(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Continue setup only when the explicit wait has succeeded."""
        return await self._async_authorize_adb(None, done=True)

    def _clear_debugging_request(self) -> None:
        self._debugging_request = None
        task = self._adb_authorization.task
        if task is not None and not task.done():
            task.cancel()
        self._adb_authorization.task = None
        self._adb_authorization.placeholders.clear()

    async def _async_authorize_adb(
        self, user_input: dict[str, Any] | None, *, done: bool
    ) -> RepairsFlowResult:
        request = self._debugging_request
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if request is None or entry is None or entry.domain != DOMAIN:
            self._clear_debugging_request()
            return await self.async_step_confirm_setup()
        if not done:
            report = await async_report_choice(self, user_input)
            if report is not None:
                return report

        def still_requested() -> bool:
            current = setup._current_entry(
                self.hass, self._entry_id, request.did, request.address
            )
            issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
            return (
                self._debugging_request is request
                and current is not None
                and setup._coordinator(current) is not None
                and CONF_DEVICE_SETUP_OWED in current.data
                and issue is not None
                and issue.created == request.issue.created
                and issue.active
                and issue.dismissed_version is None
                and not self.hass.is_stopping
                and setup._running(self.hass, self._entry_id) is None
                and idle_panel_operation_revision(self.hass, self._entry_id)
                == request.operation_revision
            )

        if (
            entry.unique_id != request.did
            or entry.data.get(CONF_ADDRESS) != request.address
        ):
            self._clear_debugging_request()
            return self._show_confirmation(entry, {"base": "panel_identity_changed"})
        if CONF_DEVICE_SETUP_OWED not in entry.data:
            self._clear_debugging_request()
            return self.async_create_entry(data={})
        if setup._coordinator(entry) is None or not still_requested():
            self._clear_debugging_request()
            error = (
                "panel_not_loaded"
                if setup._coordinator(entry) is None
                else "panel_busy"
            )
            return self._show_confirmation(entry, {"base": error})
        form = await async_authorize_adb_form(
            self,
            entry,
            request.panel,
            user_input,
            self._adb_authorization,
            done=done,
            still_requested=still_requested,
            failed=partial(self.failed, "authorize_adb"),
        )
        if form is not None:
            return form
        self._clear_debugging_request()
        return await self.async_step_confirm_setup({})

    def _show_confirmation(
        self, entry: ConfigEntry, errors: dict[str, str]
    ) -> RepairsFlowResult:
        return self.async_show_form(
            step_id="confirm_setup",
            data_schema=(
                self.failed("confirm_setup", errors["base"])
                if errors
                else vol.Schema({})
            ),
            description_placeholders={
                "panel": panel_display_name(self.hass, entry),
                "learn_more_url": setup._learn_more_url(),
            },
            errors=errors,
            last_step=True,
        )
