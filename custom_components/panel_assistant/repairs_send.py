"""Send to the developer and Support report for a Repair that states a failure.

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
from typing import Any

import voluptuous as vol
from homeassistant.components.repairs import RepairsFlow, RepairsFlowResult
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig

from .const import DOMAIN, help_url
from .support_report import (
    async_send_support_report,
    compact_support_report,
    render_support_report,
)

SEND_STEPS = ("send_report", "support_report")
# References of reports already sent, by Repair, its creation and report digest.
_SENT = f"{DOMAIN}.repair_sent_reports"


def _sent(hass: HomeAssistant) -> dict[tuple[str, str, str], str]:
    sent: dict[tuple[str, str, str], str] = hass.data.setdefault(_SENT, {})
    return sent


class RepairReportFlow(RepairsFlow):
    """A Repair flow whose menu offers Send to the developer and Support report.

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
        return entry_id if isinstance(entry_id, str) else None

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
        }

    def _report_context(self, issue: ir.IssueEntry, *, redact: bool) -> dict[str, Any]:
        # Diagnostics reads the package's entry type: imported when it runs.
        from .diagnostics import panel_report_section

        return {
            # After the versions: the Repair, then what Home Assistant holds
            # about its panel, then what this Repair says.
            "repair": {"issue_id": self.issue_id},
            "panel": panel_report_section(
                self.hass, self.report_entry_id(), redact=redact
            ),
            **self._problem(issue, redact=redact),
        }

    def _report_placeholders(self) -> dict[str, str]:
        from .repairs import REPORT_ISSUE_URL, SUPPORT_REPORT_GUIDE_URL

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
        from .diagnostics import hide_panel_identifiers

        if user_input is not None:
            return await self.async_step_init()
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        if issue is None:
            return self._cleared()
        entry_id = self.report_entry_id()
        report = compact_support_report(
            hide_panel_identifiers(
                self.hass, entry_id, self._report_context(issue, redact=True)
            ),
            hide_panel_identifiers(self.hass, entry_id, self.report_events()),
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

    async def async_step_send_report(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Upload the report this confirmation was opened for."""
        errors: dict[str, str] = {}
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        if issue is None:
            # The problem cleared while the dialog was open: nothing to send.
            return self._cleared()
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
            step_id="send_report",
            data_schema=vol.Schema({}),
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
        from .repairs import report_issue_url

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
