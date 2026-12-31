"""What a sidebar subscription says when Home Assistant ends it.

Command numbers start again on every WebSocket connection. After a reconnect,
Home Assistant's own page may end a subscription of the old connection by its
old number (seen on Core 2026.8), and Core then ends whichever subscription
holds that number now. Core tells nobody, so the subscription says so itself,
in its last event, and the sidebar subscribes again. A sidebar that ended the
subscription itself has stopped listening and ignores it.
"""

from __future__ import annotations

from typing import Final

from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.messages import event_message
from homeassistant.core import callback

ENDED: Final = {"kind": "ended"}


@callback
def send_ended(connection: ActiveConnection, msg_id: int) -> None:
    """Send the last event; Core calls this before it answers the request."""
    connection.send_message(event_message(msg_id, ENDED))
