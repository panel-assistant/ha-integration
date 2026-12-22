"""The support report an owner reads, copies or sends for a failure."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN
from .diagnostics import hide_panel_identifiers, panel_report_section
from .failure_store import UpdateReportStorageError, _failure_store
from .repairs_failure import async_failure_events
from .saved_updates import update_failure_entry_id
from .support_report import compact_support_report, render_support_report

# Named for the module this moved from, so a level set for it still applies.
_LOGGER = logging.getLogger(f"{__package__}.repairs_failure")


def _report_entry_id(
    hass: HomeAssistant, issue_id: str, events: list[Any]
) -> str | None:
    """The panel a failure Repair is about; an install before adding has none."""
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    data = issue.data if issue is not None else None
    entry_id = data.get("entry_id") if isinstance(data, dict) else None
    if isinstance(entry_id, str):
        return entry_id
    return update_failure_entry_id(issue_id, events)


def _full_report(
    issue_id: str,
    events: list[Any],
    *,
    panel: dict[str, Any] | None = None,
    for_upload: bool = False,
) -> str:
    return render_support_report(
        {
            "repair": {"issue_id": issue_id},
            **({"panel": panel} if panel is not None else {}),
            "events": events,
        },
        for_upload=for_upload,
    )


def _panel(
    hass: HomeAssistant, issue_id: str, events: list[Any], *, redact: bool
) -> dict[str, Any]:
    return panel_report_section(
        hass, _report_entry_id(hass, issue_id, events), redact=redact
    )


async def async_support_report(hass: HomeAssistant, issue_id: str) -> str:
    """Produce the full, unredacted report for support."""
    events = await async_failure_events(hass, issue_id)
    return _full_report(
        issue_id, events, panel=_panel(hass, issue_id, events, redact=False)
    )


async def async_compact_support_report(hass: HomeAssistant, issue_id: str) -> str:
    """Produce the copyable report, bounded to one GitHub issue body."""
    events = await async_failure_events(hass, issue_id)
    entry_id = _report_entry_id(hass, issue_id, events)
    # The copy is meant for pasting in public: identifiers stay hidden.
    return compact_support_report(
        hide_panel_identifiers(
            hass,
            entry_id,
            {
                "repair": {"issue_id": issue_id},
                "panel": _panel(hass, issue_id, events, redact=True),
            },
        ),
        hide_panel_identifiers(hass, entry_id, events),
    )


async def async_support_report_upload(hass: HomeAssistant, issue_id: str) -> str:
    """The never-compacted body sent to the developer's report intake."""
    return (await async_report_snapshot(hass, issue_id)).body or ""


@dataclass(frozen=True, slots=True)
class ReportSnapshot:
    """One store read of a failure Repair's report.

    ``digest`` covers the saved failure only, never the panel section, whose
    cached status and age change with every poll: a confirmation stays bound to
    the failure the owner confirmed while the panel's status moves on. A body of
    None means the report was cleared or hidden.
    """

    body: str | None
    digest: str | None
    generation: str | None
    sent: dict[str, str]


async def async_report_snapshot(hass: HomeAssistant, issue_id: str) -> ReportSnapshot:
    """The upload body, its digest, the Repair's generation and sent references.

    One store read keeps the report and its generation together, so a Clear and a
    recurrence landing between two reads can never pair one with the other.
    """
    store = _failure_store(hass)
    async with store.lock:
        records = await store.load()
        record = records.get(issue_id, {})
    record = record if isinstance(record, dict) else {}
    if record.get("owner_cleared") or record.get("report_hidden"):
        return ReportSnapshot(None, None, None, {})
    events = record.get("events")
    if not (isinstance(events, list) and events):
        # An install failure without a saved record reads its receipts instead.
        events = await async_failure_events(hass, issue_id)
    generation = record.get("generation")
    sent = record.get("sent")
    # The failure alone, as sent before reports opened with the panel section:
    # its digest matches the references already recorded.
    failure = _full_report(issue_id, events, for_upload=True)
    return ReportSnapshot(
        body=_full_report(
            issue_id,
            events,
            panel=_panel(hass, issue_id, events, redact=False),
            for_upload=True,
        ),
        digest=sha256(failure.encode("utf-8")).hexdigest(),
        generation=generation if isinstance(generation, str) else None,
        sent={
            digest: reference
            for digest, reference in (sent.items() if isinstance(sent, dict) else [])
            if isinstance(digest, str) and isinstance(reference, str)
        },
    )


async def async_record_consent_failure(
    hass: HomeAssistant, issue_id: str, event: dict[str, Any], error: str
) -> None:
    """Annotate the same failure the owner tried to resolve, if still current."""
    store = _failure_store(hass)
    async with store.lock:
        records = await store.load()
        record = records.get(issue_id, {})
        events = record.get("events")
        if (
            not events
            or events[-1] is not event
            or record.get("owner_cleared")
            or record.get("report_hidden")
        ):
            return
        # Retry and pending APK submissions depend on the original event identity.
        event["authorize_adb"] = {
            "error": error,
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        try:
            await store.store.async_save(records)
        except UpdateReportStorageError:
            # The owner can still send this report in the current runtime.
            _LOGGER.warning("Could not save the failed debugging consent")


async def async_record_sent_report(
    hass: HomeAssistant,
    issue_id: str,
    reference: str,
    digest: str,
    generation: str | None,
) -> None:
    """Keep the reference with the generation and digest that were sent."""
    store = _failure_store(hass)
    async with store.lock:
        records = await store.load()
        issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
        if issue is None or not issue.active:
            return
        record = records.get(issue_id, {})
        if (
            not isinstance(record, dict)
            or record.get("generation") != generation
            or record.get("owner_cleared")
            or record.get("report_hidden")
        ):
            return
        sent = record.get("sent")
        updated = {
            **records,
            issue_id: {
                **record,
                "sent": {**(sent if isinstance(sent, dict) else {}), digest: reference},
            },
        }
        try:
            await store.store.async_save(updated)
        except UpdateReportStorageError:
            # The report has already arrived. Keep the reference for this
            # runtime even if storage cannot persist it across a restart.
            _LOGGER.warning("Could not save the support report reference")
        store.records = updated
