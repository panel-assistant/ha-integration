"""Ask the developer from a Repair that states a failure.

The installer-failure Repair has its own saved report; every other failing
Repair builds one when the owner asks, from what Home Assistant already holds:
the panel section of Download diagnostics, the Repair itself and the flow's own
recent events. Nothing contacts the panel to build it.

A send uploads exactly the report its confirmation was opened for, through the
one upload path in ``support_report``. Confirming the same report again shows
the reference it already has.
"""

from __future__ import annotations

import json
from hashlib import sha256
from typing import Any, Protocol

import voluptuous as vol
from homeassistant.components.repairs import RepairsFlow, RepairsFlowResult
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)
from homeassistant.util import dt as dt_util

from .const import DOMAIN, help_url
from .diagnostics import hide_panel_identifiers, panel_report_section
from .support_links import REPORT_ISSUE_URL, SUPPORT_REPORT_GUIDE_URL, report_issue_url
from .support_page import SUPPORT_STEP, chose_manual, support_page_schema
from .support_report import (
    async_send_support_report,
    compact_support_report,
    render_support_report,
)

# The choice a form gains once its Submit has failed; the default tries again.
AFTER_FAILURE = "after_failure"
TRY_AGAIN = "try_again"
# Repairs that state a failure but have no action of their own to offer: the
# owner reads the guidance, and can send or copy a report, or ignore it.
REPORT_ONLY_ISSUES = frozenset(
    {
        "camera_stream",
        "cannot_reach_home_assistant",
        "dashboard_unfiltered",
        "merged_panel_identity",
        "no_update_route",
        "not_signed_in",
        "panel_address_unreachable",
        "panel_address_unverified",
        "panel_identity_mismatch",
        "panel_link_shared",
        "panel_restore_interrupted",
        "panel_storage_writes",
        "voice_microphone_no_audio",
        "voice_microphone_no_audio_detail",
        "voice_microphone_silent",
        "wake_word_refused",
    }
)
# References of reports already sent, by Repair, its creation and report digest.
_SENT = f"{DOMAIN}.repair_sent_reports"


_MERGED_IDENTITY = "merged_panel_identity"


def _replace_in_values(data: Any, value: str) -> Any:
    if isinstance(data, str):
        return data.replace(value, "**REDACTED**")
    if isinstance(data, dict):
        return {key: _replace_in_values(item, value) for key, item in data.items()}
    if isinstance(data, list | tuple):
        return [_replace_in_values(item, value) for item in data]
    return data


def after_failure_schema() -> vol.Schema:
    """The choice a form shown again after a failed Submit offers."""
    return vol.Schema(
        {
            vol.Required(AFTER_FAILURE, default=TRY_AGAIN): SelectSelector(
                SelectSelectorConfig(
                    options=[TRY_AGAIN, SUPPORT_STEP],
                    translation_key=AFTER_FAILURE,
                    # A list keeps Ask the developer in view beside the retry.
                    mode=SelectSelectorMode.LIST,
                )
            )
        }
    )


class _SupportFlow(Protocol):
    """A flow with Ask the developer: the installer's or a RepairReportFlow."""

    async def async_step_support(self) -> RepairsFlowResult: ...


async def async_report_choice(
    flow: _SupportFlow, user_input: dict[str, Any] | None
) -> RepairsFlowResult | None:
    """Open Ask the developer when a failed form chose it, else None."""
    if (user_input or {}).get(AFTER_FAILURE) != SUPPORT_STEP:
        return None
    return await flow.async_step_support()


def _sent(hass: HomeAssistant) -> dict[tuple[str, str, str], str]:
    sent: dict[tuple[str, str, str], str] = hass.data.setdefault(_SENT, {})
    return sent


class RepairReportFlow(RepairsFlow):
    """A Repair flow whose menu offers Ask the developer.

    Subclasses name the panel entry and may add their own events and details;
    the menu step they return to is ``init``.

    A send uploads the report its confirmation showed, and only while the same
    Repair is open: one deleted and raised again meanwhile is a new problem.
    Reports of one Repair that differ only in the panel's status, which moves
    with every poll, are one report, sent once.
    """

    # The report, its Repair's creation and its digest, as confirmed.
    _confirmed: tuple[str, str, str] | None = None
    _sent_reference: str | None = None
    # Each Submit of this dialog that failed, oldest first, for the report.
    _failures: list[dict[str, Any]] | None = None

    def failed(
        self, step_id: str, error: str, details: dict[str, str] | None = None
    ) -> vol.Schema:
        """Keep a failed Submit for the report; return its form's choice.

        The same failure again is counted on the one entry, so a Submit that
        keeps failing reads as one line.
        """
        if self._failures is None:
            self._failures = []
        now = dt_util.utcnow().isoformat()
        failure = {"step": step_id, "error": error, "details": dict(details or {})}
        last = self._failures[-1] if self._failures else None
        if last is not None and all(last[key] == failure[key] for key in failure):
            last["count"] += 1
            last["last"] = now
        else:
            self._failures.append({**failure, "count": 1, "first": now, "last": now})
        return after_failure_schema()

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """The Repair's menu, which offers the report steps."""
        raise NotImplementedError

    def report_entry_id(self) -> str | None:
        """The panel this Repair is about, or None when it names no one panel."""
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        data = issue.data if issue is not None else None
        entry_id = data.get("entry_id") if isinstance(data, dict) else None
        if isinstance(entry_id, str):
            return entry_id
        # Some Repairs name their panel only in their ID, as one suffix.
        return next(
            (
                entry.entry_id
                for entry in self.hass.config_entries.async_entries(DOMAIN)
                if self.issue_id.endswith(f"_{entry.entry_id}")
            ),
            None,
        )

    def report_entry_ids(self) -> list[str]:
        """Every panel this Repair is about: one, or several sharing an identity."""
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        data = issue.data if issue is not None else None
        entry_ids = data.get("entry_ids") if isinstance(data, dict) else None
        if isinstance(entry_ids, str) and entry_ids:
            return entry_ids.split(",")
        entry_id = self.report_entry_id()
        return [] if entry_id is None else [entry_id]

    def report_details(self, *, redact: bool) -> dict[str, Any]:
        """Facts about this Repair beyond the issue and the panel section.

        ``redact`` is set for the copy meant for public pasting: identifiers
        that reconcile reports about one panel are left out of it.
        """
        return {}

    def report_events(self) -> list[dict[str, Any]]:
        """What happened, oldest first; the copy keeps the newest in full."""
        return []

    def _problem(self, issue: ir.IssueEntry, *, redact: bool) -> dict[str, Any]:
        """What this Repair says, apart from the panel's moving status."""
        return {
            "issue": {
                "translation_key": issue.translation_key,
                "created": issue.created.isoformat(),
                "severity": None if issue.severity is None else str(issue.severity),
                # The values the Repair's own text shows the owner.
                "placeholders": dict(issue.translation_placeholders or {}),
            },
            **self.report_details(redact=redact),
            **({"dialog_failures": self._failures} if self._failures else {}),
        }

    def _report_context(self, issue: ir.IssueEntry, *, redact: bool) -> dict[str, Any]:
        # Diagnostics reads the package's entry type: imported when it runs.
        entry_ids: list[str | None] = [*self.report_entry_ids()] or [None]
        sections = [
            panel_report_section(self.hass, entry_id, redact=redact)
            for entry_id in entry_ids
        ]
        return {
            # After the versions: the Repair, then what Home Assistant holds
            # about its panel (each panel, when several share one identity),
            # then what this Repair says.
            "repair": {"issue_id": self.issue_id},
            "panel": sections[0] if len(sections) == 1 else sections,
            **self._problem(issue, redact=redact),
        }

    def _hidden(self, data: Any) -> Any:
        """``data`` with the identifiers of every panel of this Repair hidden."""
        for entry_id in self.report_entry_ids():
            data = hide_panel_identifiers(self.hass, entry_id, data)
        # A shared identity names itself in this Repair's ID. The panels may
        # have taken new identities since, so it is hidden by the ID itself.
        shared = self.issue_id.removeprefix(f"{_MERGED_IDENTITY}_")
        if shared != self.issue_id and shared:
            data = _replace_in_values(data, shared)
        return data

    def menu_placeholders(self) -> dict[str, str]:
        """The Repair's own placeholders, for a menu that repeats its guidance."""
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        if issue is None:
            return {"learn_more_url": help_url("repair")}
        return {
            **(issue.translation_placeholders or {}),
            "learn_more_url": issue.learn_more_url
            or help_url("repair", issue=issue.translation_key or ""),
        }

    def _report_placeholders(self) -> dict[str, str]:
        return {
            "guide_url": SUPPORT_REPORT_GUIDE_URL,
            "issue_url": REPORT_ISSUE_URL,
            "learn_more_url": help_url("support-report"),
        }

    def _cleared(self) -> RepairsFlowResult:
        return self.async_abort(
            reason="report_cleared",
            description_placeholders=self._report_placeholders(),
        )

    async def async_step_support_report(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Show the report to copy; identifiers stay hidden for public pasting."""
        if user_input is not None:
            return await self.async_step_init()
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        if issue is None:
            return self._cleared()
        report = compact_support_report(
            self._hidden(self._report_context(issue, redact=True)),
            self._hidden(self.report_events()),
        )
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
            description_placeholders=self._report_placeholders(),
        )

    async def async_step_support(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Ask how to report; Automatic uploads the report this page was opened for."""
        errors: dict[str, str] = {}
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        if issue is None:
            # The problem cleared while the dialog was open: nothing to send.
            return self._cleared()
        if chose_manual(user_input):
            return await self.async_step_support_report()
        if user_input is None or self._confirmed is None:
            events = self.report_events()
            problem = json.dumps(
                {**self._problem(issue, redact=False), "events": events},
                sort_keys=True,
                default=str,
            )
            self._confirmed = (
                render_support_report(
                    {**self._report_context(issue, redact=False), "events": events},
                    for_upload=True,
                ),
                issue.created.isoformat(),
                sha256(problem.encode("utf-8")).hexdigest(),
            )
        else:
            body, created, digest = self._confirmed
            if issue.created.isoformat() != created:
                # Deleted and raised again since it was confirmed: show the
                # Repair as it is now instead of sending the older report.
                self._confirmed = None
                return await self.async_step_init()
            reference = await self._async_send(body, created, digest)
            if reference is not None:
                self._sent_reference = reference
                return await self.async_step_report_sent()
            errors["base"] = "send_failed"
        return self.async_show_form(
            step_id=SUPPORT_STEP,
            data_schema=support_page_schema(),
            errors=errors,
            description_placeholders=self._report_placeholders(),
        )

    async def _async_send(self, body: str, created: str, digest: str) -> str | None:
        key = (self.issue_id, created, digest)
        sent = _sent(self.hass)
        if key in sent:
            return sent[key]

        async def remember(reference: str) -> None:
            sent[key] = reference

        # Prefixed so it never shares an upload with another kind of report.
        return await async_send_support_report(
            self.hass, ("repair_flow", *key), body, remember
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
                **self._report_placeholders(),
                "reference": self._sent_reference,
                "issue_url": report_issue_url(
                    self._sent_reference, title="Panel Assistant problem"
                ),
            },
        )


class ReportOnlyFlow(RepairReportFlow):
    """Repeat a failure Repair's guidance, with Ask the developer and Ignore."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        return self.async_show_menu(
            step_id="init",
            menu_options=[SUPPORT_STEP, "ignore"],
            description_placeholders=self.menu_placeholders(),
        )

    async def async_step_ignore(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Hide the Repair as Ignore does for one without a flow; it stays listed."""
        if ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id) is None:
            return self._cleared()
        ir.async_ignore_issue(self.hass, DOMAIN, self.issue_id, True)
        return self.async_abort(reason="ignored")
