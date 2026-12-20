"""Render and submit Panel Assistant support reports."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Hashable
from typing import Any

import aiohttp
from homeassistant.const import __version__ as ha_version
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .build import INTEGRATION_BUILD
from .const import DOMAIN, INTEGRATION_VERSION

_LOGGER = logging.getLogger(__name__)
SUPPORT_REPORT_MARKER = "# Panel Assistant support report"
SUPPORT_REPORT_SEND_URL = "https://panel-assistant.io/api/support-report"
_SEND_TIMEOUT = aiohttp.ClientTimeout(total=20)
_REPORT_REFERENCE = re.compile(r"^PA-[1-9][0-9]{5}\Z")


def support_report_header() -> dict[str, Any]:
    """Return the versions shared by all report types."""
    return {
        "panel_assistant": {"version": INTEGRATION_VERSION, "build": INTEGRATION_BUILD},
        "home_assistant": {"version": ha_version},
    }


def report_detail_lines(path: str, value: Any) -> list[str]:
    if isinstance(value, dict) and value:
        return [
            line
            for key, item in value.items()
            for line in report_detail_lines(f"{path}.{key}" if path else str(key), item)
        ]
    if isinstance(value, list) and value:
        return [
            line
            for index, item in enumerate(value)
            for line in report_detail_lines(f"{path}[{index}]", item)
        ]
    scalar = "null" if value is None else str(value)
    escaped = scalar.replace("\r", "\\r")
    if "\n" in escaped:
        return [f"{path}:", *(f"  {line}" for line in escaped.split("\n"))]
    return [f"{path}: {escaped}"]


def fence_report(details: str) -> str:
    longest_ticks = max((len(run) for run in re.findall(r"`+", details)), default=0)
    fence = "`" * max(3, longest_ticks + 1)
    return f"{fence}text\n{details}\n{fence}"


def render_support_report(
    details: dict[str, Any], *, for_upload: bool = False, include_versions: bool = True
) -> str:
    """Render versioned details and add the intake marker for uploads."""
    if include_versions:
        details = {**support_report_header(), **details}
    report = fence_report("\n".join(report_detail_lines("", details)))
    return f"{SUPPORT_REPORT_MARKER}\n\n{report}" if for_upload else report


# GitHub refuses an issue body over 65,536 characters; the copy stays below it.
COMPACT_REPORT_LIMIT = 60_000
_SUMMARY_VALUE_LIMIT = 300
_SUMMARY_KEYS = ("at", "kind", "reason", "target_version")


def _final_exception_line(event: Any) -> str | None:
    value = event.get("exception") if isinstance(event, dict) else None
    if not isinstance(value, str):
        return None
    lines = [line for line in value.splitlines() if line.strip()]
    return lines[-1].strip() if lines else None


def compact_support_report(context: dict[str, Any], events: list[Any]) -> str:
    """Shorten the report to one GitHub issue without losing the newest event."""
    dicts = [event for event in events if isinstance(event, dict)]
    shared: dict[str, Any] = {}
    if len(dicts) > 1:
        # Identity facts repeated in every event are printed once.
        shared = {
            key: value
            for key, value in dicts[-1].items()
            if isinstance(value, (str, int, float, bool))
            and key not in {"at", "reason", "exception"}
            and all(event.get(key) == value for event in dicts)
        }
    newest = events[-1] if events and isinstance(events[-1], dict) else None
    newest_index = len(events) - 1
    newest_final = _final_exception_line(newest)
    summaries: list[str] = []
    for index, event in enumerate(events[:-1]):
        if not isinstance(event, dict):
            continue
        summary = {
            key: str(event[key])[:_SUMMARY_VALUE_LIMIT]
            for key in _SUMMARY_KEYS
            if key in event and key not in shared
        }
        final = _final_exception_line(event)
        if final is not None and final != newest_final:
            summary["exception_final_line"] = final[:_SUMMARY_VALUE_LIMIT]
        summaries.extend(
            report_detail_lines(f"events[{index}]", summary)
            if summary
            else [f"events[{index}]: as events[*]"]
        )
    exception = newest.get("exception") if newest is not None else None
    logs = newest.get("panel_logs") if newest is not None else None
    lines = logs.get("lines") if isinstance(logs, dict) else None
    lines = list(lines) if isinstance(lines, list) else []
    trimmed = 0

    def render() -> str:
        notes: list[str] = []
        if len(events) > 1:
            notes.append(
                f"{len(events) - 1} earlier events are summarised; "
                "Send to the developer sends every detail."
            )
        if trimmed:
            notes.append(
                "The newest event's panel log and traceback were shortened by "
                f"{trimmed} characters from the start to fit in one GitHub issue."
            )
        detail: dict[str, Any] = {}
        if newest is not None:
            detail = {key: value for key, value in newest.items() if key not in shared}
            if isinstance(exception, str):
                detail["exception"] = exception
            if isinstance(logs, dict) and "lines" in logs:
                detail["panel_logs"] = {**logs, "lines": lines}
        return "\n".join(
            [
                *report_detail_lines("", {**support_report_header(), **context}),
                f"events.count: {len(events)}",
                *(f"note: {note}" for note in notes),
                *(report_detail_lines("events[*]", shared) if shared else []),
                *summaries,
                *(
                    report_detail_lines(f"events[{newest_index}]", detail)
                    if detail
                    else []
                ),
            ]
        )

    details = render()
    while len(fence_report(details)) > COMPACT_REPORT_LIMIT:
        # A margin covers the note that the trimming itself adds.
        overflow = len(fence_report(details)) - COMPACT_REPORT_LIMIT + 200
        if lines:
            while lines and overflow > 0:
                dropped = len(str(lines.pop(0))) + 1
                trimmed += dropped
                overflow -= dropped
        elif isinstance(exception, str) and exception:
            cut = min(len(exception), overflow)
            exception = exception[cut:]
            trimmed += cut
        else:
            # Only oversized identity or summary fields remain: cut the end.
            suffix = "\n[shortened to fit in one GitHub issue]"
            excess = len(fence_report(details)) - COMPACT_REPORT_LIMIT
            details = details[: len(details) - excess - len(suffix)] + suffix
            break
        details = render()
    return fence_report(details)


async def async_upload_support_report(
    hass: HomeAssistant, body: str, *, include_versions: bool = True
) -> str | None:
    """Send a confirmed report to the developer's intake."""
    headers = {"Content-Type": "text/markdown; charset=utf-8"}
    if include_versions:
        headers.update(
            {
                "X-Panel-Assistant-Version": INTEGRATION_VERSION,
                "X-Panel-Assistant-Build": str(INTEGRATION_BUILD),
                "X-Home-Assistant-Version": ha_version,
            }
        )
    else:
        # Home Assistant's default user agent also carries its version.
        headers["User-Agent"] = "Panel Assistant"
    try:
        async with async_get_clientsession(hass).post(
            SUPPORT_REPORT_SEND_URL,
            data=body.encode("utf-8"),
            headers=headers,
            timeout=_SEND_TIMEOUT,
            # The confirmation names this endpoint; a redirect could hand the
            # unredacted report to another host.
            allow_redirects=False,
        ) as response:
            if response.status != 201:
                _LOGGER.warning(
                    "Support report upload refused with HTTP %s", response.status
                )
                return None
            reply = await response.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        _LOGGER.warning("Support report upload failed: %s", type(err).__name__)
        return None
    reference = reply.get("id") if isinstance(reply, dict) else None
    if not isinstance(reference, str) or not _REPORT_REFERENCE.fullmatch(reference):
        _LOGGER.warning("Support report upload returned no valid reference")
        return None
    return reference


async def async_send_support_report(
    hass: HomeAssistant,
    key: Hashable,
    body: str,
    record: Callable[[str], Awaitable[None]],
) -> str | None:
    """Share one confirmed upload and finish recording if its dialog closes."""
    sends: dict[Hashable, asyncio.Task[str | None]] = hass.data.setdefault(
        f"{DOMAIN}.support_report_sends", {}
    )

    async def upload() -> str | None:
        try:
            reference = await async_upload_support_report(hass, body)
            if reference is not None:
                await record(reference)
            return reference
        finally:
            sends.pop(key, None)

    task = sends.get(key)
    if task is None:
        task = hass.async_create_task(
            upload(), "panel_assistant support report upload", eager_start=False
        )
        sends[key] = task
    return await asyncio.shield(task)
