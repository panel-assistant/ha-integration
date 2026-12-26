"""The choice on Ask the developer, shared by Repairs and a panel's Configure menu.

Automatic sends the report when the page is submitted. Manual only opens the
flow's own ``support_report`` step, which shows the text to copy: removing it
means deleting that step, its strings, ``MANUAL`` and ``chose_manual``.
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

SUPPORT_STEP = "support"
HOW_TO_REPORT = "how_to_report"
AUTOMATIC = "automatic"
MANUAL = "manual"


def support_page_schema() -> vol.Schema:
    """Ask how to report, with Automatic selected so one Submit sends."""
    return vol.Schema(
        {
            vol.Required(HOW_TO_REPORT, default=AUTOMATIC): SelectSelector(
                SelectSelectorConfig(
                    options=[AUTOMATIC, MANUAL],
                    translation_key=HOW_TO_REPORT,
                    mode=SelectSelectorMode.LIST,
                )
            )
        }
    )


def chose_manual(user_input: dict[str, Any] | None) -> bool:
    """Whether the submitted page asks for the text to copy instead."""
    return (user_input or {}).get(HOW_TO_REPORT) == MANUAL
