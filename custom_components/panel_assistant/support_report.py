"""Render and submit Panel Assistant support reports."""

from __future__ import annotations

import logging
import re
from typing import Any

import aiohttp
from homeassistant.const import __version__ as ha_version
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .build import INTEGRATION_BUILD
from .const import INTEGRATION_VERSION

_LOGGER = logging.getLogger(__name__)
SUPPORT_REPORT_MARKER = "# Panel Assistant support report"
SUPPORT_REPORT_SEND_URL = "https://panel-assistant.io/api/support-report"
_SEND_TIMEOUT = aiohttp.ClientTimeout(total=20)
_REPORT_REFERENCE = re.compile(r"^PA-[1-9][0-9]{5}$")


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


def render_support_report(details: dict[str, Any], *, for_upload: bool = False) -> str:
    """Render versioned details and add the intake marker for uploads."""
    report = fence_report(
        "\n".join(report_detail_lines("", {**support_report_header(), **details}))
    )
    return f"{SUPPORT_REPORT_MARKER}\n\n{report}" if for_upload else report


async def async_upload_support_report(hass: HomeAssistant, body: str) -> str | None:
    """Send a confirmed report to the developer's intake."""
    try:
        async with async_get_clientsession(hass).post(
            SUPPORT_REPORT_SEND_URL,
            data=body.encode("utf-8"),
            headers={
                "Content-Type": "text/markdown; charset=utf-8",
                "X-Panel-Assistant-Version": INTEGRATION_VERSION,
                "X-Panel-Assistant-Build": str(INTEGRATION_BUILD),
                "X-Home-Assistant-Version": ha_version,
            },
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
