"""One app-changing operation at a time per panel.

An update, a removal, the adoption of a reinstalled panel, a replacement by
another panel and a Shelly vendor recovery each change or prove which app the
panel runs, and two at once would each judge the panel from a state the other is
changing. Each claims the entry first and gives up when another holds it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .const import DOMAIN
from .runtime import async_get_panel_updates

DATA_PANEL_OPERATIONS: Final = "panel_operations"
_DATA_PANEL_REVISIONS: Final = "panel_operation_revisions"
_DATA_RELEASE_WAITERS: Final = "panel_operation_release_waiters"


def signal_panel_operation(entry_id: str) -> str:
    """Signal a change in whether this panel can restart its app."""
    return f"{DOMAIN}_panel_operation_{entry_id}"


def restart_app_blocked(hass: HomeAssistant, entry_id: str) -> bool:
    """Include installs recovered after Core restarted, even between status reads."""
    if panel_operation_active(hass, entry_id):
        return True
    updates = async_get_panel_updates(hass)
    if updates is not None and updates.in_progress(entry_id):
        return True
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or not hasattr(entry, "runtime_data"):
        return True
    operation = entry.runtime_data.update_coordinator.data.operation
    return bool(operation and operation.running)


def _operations(hass: HomeAssistant) -> set[str]:
    operations: set[str] = hass.data.setdefault(DOMAIN, {}).setdefault(
        DATA_PANEL_OPERATIONS, set()
    )
    return operations


@callback
def claim_panel_operation(hass: HomeAssistant, entry_id: str) -> bool:
    """Reserve the panel for one app-changing operation."""
    operations = _operations(hass)
    if entry_id in operations:
        return False
    operations.add(entry_id)
    revisions: dict[str, int] = hass.data[DOMAIN].setdefault(_DATA_PANEL_REVISIONS, {})
    revisions[entry_id] = revisions.get(entry_id, 0) + 1
    async_dispatcher_send(hass, signal_panel_operation(entry_id))
    return True


@callback
def panel_operation_active(hass: HomeAssistant, entry_id: str) -> bool:
    """Return whether an app-changing operation owns this panel."""
    return entry_id in hass.data.get(DOMAIN, {}).get(DATA_PANEL_OPERATIONS, ())


@callback
def idle_panel_operation_revision(hass: HomeAssistant, entry_id: str) -> int | None:
    """Fence a read against operations that start even if they finish during it."""
    if panel_operation_active(hass, entry_id):
        return None
    revisions: dict[str, int] = hass.data.get(DOMAIN, {}).get(_DATA_PANEL_REVISIONS, {})
    return revisions.get(entry_id, 0)


@callback
def async_when_released(
    hass: HomeAssistant, entry_id: str, action: Callable[[], None]
) -> None:
    """Run ``action`` once, soon after the panel's current operation ends.

    Soon after rather than inside the release, so the operation's own
    follow-up runs first: an update starts the setup pass it owes there.
    """
    waiters: dict[str, list[Callable[[], None]]] = hass.data.setdefault(
        DOMAIN, {}
    ).setdefault(_DATA_RELEASE_WAITERS, {})
    waiters.setdefault(entry_id, []).append(action)


@callback
def release_panel_operation(hass: HomeAssistant, entry_id: str) -> None:
    """End the reservation taken by claim_panel_operation."""
    _operations(hass).discard(entry_id)
    async_dispatcher_send(hass, signal_panel_operation(entry_id))
    waiters = hass.data.get(DOMAIN, {}).get(_DATA_RELEASE_WAITERS, {})
    for action in waiters.pop(entry_id, ()):
        hass.loop.call_soon(action)
