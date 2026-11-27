"""One panel's status word, shared by its status sensor and the All panels overview."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN
from .foreign_ha import foreign_ha_issue_id

if TYPE_CHECKING:
    from .coordinator import HaPaneldDataUpdateCoordinator


def panel_status(
    hass: HomeAssistant, coordinator: HaPaneldDataUpdateCoordinator, entry_id: str
) -> str:
    """Return the panel state and surface any known outbound failure.

    Online is the ordinary answer. A panel that holds a session while its
    stored address does not answer polls is connected, and says so.
    """
    if (notice := coordinator.restart_notice) is not None:
        return f"restarting_{notice.reason}"
    if (
        not coordinator.connected
        and ir.async_get(hass).async_get_issue(DOMAIN, foreign_ha_issue_id(entry_id))
        is not None
    ):
        return "another_home_assistant"
    if coordinator.certificate_untrusted:
        return "certificate_untrusted"
    if coordinator.unreached_ha_url is not None:
        return "cannot_reach_home_assistant"
    if coordinator.not_signed_in:
        return "not_signed_in"
    return "connected" if coordinator.reachable is False else "online"
