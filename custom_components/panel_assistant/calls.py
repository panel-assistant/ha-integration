"""A hands-free call from a dashboard to a panel.

Panel Assistant keeps the record of a call and carries none of its sound. The
caller's Broadcast card asks to start; each chosen panel rings with a
notification card; the first to answer has the call. The caller then opens the
one sound link, to that panel's hidden Intercom camera, over Home Assistant's own
WebRTC.

The card at each end holds one subscription for as long as the call lasts:
``call/start`` for the caller, ``call/answer`` for the panel. Whichever ends
first, by a press or because its connection went, ends the call at both ends.

Nothing here can open a microphone. The panel's app opens its own for a press on
Answer, and closes it when the card's subscription ends or was refused.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Final, NamedTuple

import voluptuous as vol
from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.components import persistent_notification, websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.const import (
    ERR_NOT_FOUND,
    ERR_UNAUTHORIZED,
)
from homeassistant.components.websocket_api.decorators import websocket_command
from homeassistant.components.websocket_api.messages import event_message
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_translations

from .broadcast import ERR_BUSY, MAX_SENDER
from .const import DOMAIN
from .panel_names import panel_display_name
from .status import can_ring
from .transport_protocol import (
    COMMAND_TIMEOUT,
    FEATURE_CALLS,
    OUTCOME_APPLIED,
)
from .transport_sessions import (
    PanelSession,
    async_deliver,
    async_get_sessions,
    known_value,
)
from .voice import satellites

_LOGGER = logging.getLogger(__name__)

DATA_CALLS: Final = "calls"
RING_SECONDS: Final = 30
# A call lasts until somebody hangs up. This only ends one that everybody forgot.
MAX_CALL_SECONDS: Final = 60 * 60

# What came of the call in one room.
ROOM_RINGING: Final = "ringing"
ROOM_ANSWERED: Final = "answered"
ROOM_DECLINED: Final = "declined"
ROOM_NO_ANSWER: Final = "no_answer"
ROOM_BUSY: Final = "busy"
ROOM_OFFLINE: Final = "offline"
# It has no speaker, or its app is too old to be called.
ROOM_UNSUPPORTED: Final = "unsupported"


def _entity_id(hass: HomeAssistant, session: PanelSession, channel: str) -> str | None:
    """Return the camera entity of one of a panel's channels."""
    if (descriptor := session.descriptors.get(channel)) is None:
        return None
    return er.async_get(hass).async_get_entity_id(
        "camera", DOMAIN, f"{session.did}_{descriptor['unique_suffix']}"
    )


def _picture(hass: HomeAssistant, session: PanelSession) -> str | None:
    """Return a panel's own camera while its owner has it on."""
    if known_value(session, "camera_enabled") is not True:
        return None
    return _entity_id(hass, session, "camera_enabled")


class Ring(NamedTuple):
    """A panel that is ringing: its notification, and what only that panel is told."""

    notification_id: str
    token: str


@dataclass(eq=False, slots=True)
class Call:
    """One call, from the caller's press until it is over at both ends."""

    hass: HomeAssistant
    connection: ActiveConnection
    msg_id: int
    source: str | None  # the calling panel, by config entry
    caller: str
    # By room: how it stands there, and the ring while it lasts.
    rooms: dict[str, str] = field(default_factory=dict)
    rings: dict[str, Ring] = field(default_factory=dict)
    answered: str | None = None
    # The panel that answered: its connection and its subscription.
    panel: tuple[ActiveConnection, int] | None = None
    over: bool = False
    timer: asyncio.TimerHandle | None = None

    def tell(self, kind: str, **fields: Any) -> None:
        """Send the caller's card one event, while it still listens."""
        if self.msg_id in self.connection.subscriptions:
            self.connection.send_message(
                event_message(self.msg_id, {"kind": kind, **fields})
            )

    def stop_ringing(self, room: str, result: str) -> None:
        """Take the ring off one panel, for the reason the caller is shown."""
        # Out of the record first: its removal is then no answer to the ring.
        ring = self.rings.pop(room, None)
        self.rooms[room] = result
        if ring is not None:
            persistent_notification.async_dismiss(self.hass, ring.notification_id)

    def room_left(self, room: str, result: str) -> None:
        """One room will not answer; the call is over once none is left."""
        self.stop_ringing(room, result)
        if self.answered is not None or self.over:
            return
        if self.rings:
            self.tell("ringing", rooms=self.rooms)
        else:
            self.end()

    def end(self, left: ActiveConnection | None = None) -> None:
        """End the call at both ends, once; ``left`` is the one that ended it."""
        if self.over:
            return
        self.over = True
        if self.timer is not None:
            self.timer.cancel()
        for room in tuple(self.rings):
            self.stop_ringing(room, ROOM_NO_ANSWER)
        _calls(self.hass).discard(self)
        ends = [(self.connection, self.msg_id, {"kind": "end", "rooms": self.rooms})]
        if self.panel is not None:
            ends.append((*self.panel, {"kind": "end"}))
        for connection, msg_id, event in ends:
            # Home Assistant drops the subscriptions of the one that left itself.
            if connection is left:
                continue
            if connection.subscriptions.pop(msg_id, None) is not None:
                connection.send_message(event_message(msg_id, event))


@callback
def _calls(hass: HomeAssistant) -> set[Call]:
    """Return the calls that ring or are held now."""
    calls: set[Call] = hass.data.setdefault(DOMAIN, {}).setdefault(DATA_CALLS, set())
    return calls


@callback
def async_busy(hass: HomeAssistant, entry_id: str) -> bool:
    """Return whether a panel is one end of a call, or is ringing for one."""
    return any(
        entry_id in (call.source, call.answered) or entry_id in call.rings
        for call in _calls(hass)
    )


@callback
def async_talking(hass: HomeAssistant, entry_id: str) -> bool:
    """Return whether somebody is talking at a panel in a call that was answered."""
    return any(
        call.answered is not None and entry_id in (call.source, call.answered)
        for call in _calls(hass)
    )


async def _async_ring(call: Call, room: str, session: PanelSession) -> None:
    """Ring one panel: a notification card that names the call it belongs to."""
    hass = call.hass
    prefix = f"component.{DOMAIN}.common.call_ring"
    strings = await async_get_translations(
        hass, hass.config.language, "common", [DOMAIN]
    )
    title = strings.get(f"{prefix}_title", "{caller} is calling").format(
        caller=call.caller
    )
    message = strings.get(f"{prefix}_message", "Answer to talk.")
    # It may have been called off, or answered elsewhere, in the meantime.
    if (ring := call.rings.get(room)) is None:
        return
    persistent_notification.async_create(
        hass, message, title=title, notification_id=ring.notification_id
    )
    notification: dict[str, Any] = {
        "id": ring.notification_id,
        "title": title,
        "message": message,
        "prominence": "time-sensitive",
        "timeout": RING_SECONDS,
        "call": ring.token,
    }
    caller = async_get_sessions(hass).get(call.source) if call.source else None
    if caller is not None and (camera := _picture(hass, caller)) is not None:
        notification["camera"] = camera
    try:
        shown = await async_deliver(
            hass,
            session,
            "notification",
            # The card rings itself, for as long as it is on the screen.
            {"notification": notification},
            COMMAND_TIMEOUT,
            kind="notification",
            command_id=ring.notification_id,
        )
    except HomeAssistantError as err:
        _LOGGER.debug("A panel could not be rung: %s", err)
        result = ROOM_OFFLINE
    else:
        if shown.outcome == OUTCOME_APPLIED:
            return
        # It is there, but shows no dashboard to ring on.
        _LOGGER.debug("A panel refused to ring: %s", shown.code)
        result = ROOM_NO_ANSWER
    if room in call.rings:
        call.room_left(room, result)


def _why_not(hass: HomeAssistant, session: PanelSession | None, room: str) -> str:
    """Return how a room stands before it rings: ringing, or why it will not."""
    if session is None or not session.full_sync_complete:
        return ROOM_OFFLINE
    if (
        FEATURE_CALLS not in session.features
        or _entity_id(hass, session, "intercom") is None
    ):
        return ROOM_UNSUPPORTED
    if async_busy(hass, room):
        return ROOM_BUSY
    entry = hass.config_entries.async_get_entry(room)
    runtime = getattr(entry, "runtime_data", None)
    snapshot = runtime.coordinator.data if runtime is not None else None
    if snapshot is not None and not can_ring(snapshot.status):
        return ROOM_NO_ANSWER
    return ROOM_RINGING


@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/call/start",
        vol.Required("rooms"): vol.All([str], vol.Length(min=1, max=64), vol.Unique()),
        # The panel somebody is calling from, by config entry.
        vol.Optional("source"): str,
    }
)
@callback
def ws_start(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Ring the chosen panels and tell the caller how it goes until it is over."""
    msg_id: int = msg["id"]
    sessions = async_get_sessions(hass)
    # A call lights a screen and speaks in a room: seeing the panel is not enough.
    allowed = connection.user.permissions.check_entity
    if not all(
        allowed(entity, POLICY_CONTROL)
        for room in msg["rooms"]
        if (session := sessions.get(room)) is not None
        and (entity := _entity_id(hass, session, "intercom")) is not None
    ):
        connection.send_error(msg_id, ERR_UNAUTHORIZED, "You may not call that panel.")
        return
    if (source := msg.get("source")) is None:
        caller = connection.user.name or ""
    else:
        calling = sessions.get(source)
        # A panel's dashboard is signed in with the panel's own account.
        if calling is None or calling.user_id != connection.user.id:
            connection.send_error(msg_id, ERR_NOT_FOUND, "No such panel to call from.")
            return
        if async_busy(hass, source):
            connection.send_error(msg_id, ERR_BUSY, "That panel is in a call.")
            return
        # Panels' dashboards may all be signed in as one account: say which room.
        entry = hass.config_entries.async_get_entry(source)
        caller = panel_display_name(hass, entry) if entry is not None else ""

    call = Call(
        hass,
        connection,
        msg_id,
        source,
        caller.strip()[:MAX_SENDER] or "Home Assistant",
    )
    ringing: dict[str, PanelSession] = {}
    for room in msg["rooms"]:
        if room == source:
            continue
        session = sessions.get(room)
        call.rooms[room] = _why_not(hass, session, room)
        if session is not None and call.rooms[room] == ROOM_RINGING:
            ringing[room] = session
            call.rings[room] = Ring(
                secrets.token_urlsafe(24), secrets.token_urlsafe(24)
            )
    _calls(hass).add(call)
    connection.subscriptions[msg_id] = partial(call.end, connection)
    connection.send_result(msg_id)
    if not ringing:
        call.end()
        return
    call.tell("ringing", rooms=call.rooms)
    call.timer = hass.loop.call_later(RING_SECONDS, call.end)
    for room, session in ringing.items():
        hass.async_create_background_task(
            _async_ring(call, room, session), f"{DOMAIN} ring"
        )


@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/call/answer",
        vol.Required("call"): vol.All(str, vol.Length(min=1, max=64)),
    }
)
@callback
def ws_answer(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Give the call to the first panel where somebody pressed Answer."""
    msg_id: int = msg["id"]
    call, room = next(
        (
            (call, room)
            for call in _calls(hass)
            for room, ring in call.rings.items()
            if ring.token == msg["call"]
        ),
        (None, ""),
    )
    session = async_get_sessions(hass).get(room)
    if call is None or session is None:
        # It was called off, or somebody else was first.
        connection.send_error(msg_id, ERR_NOT_FOUND, "That call is over.")
        return
    call.answered = room
    call.panel = (connection, msg_id)
    for other in tuple(call.rings):
        call.stop_ringing(other, ROOM_ANSWERED if other == room else ROOM_NO_ANSWER)
    assert call.timer is not None
    call.timer.cancel()
    call.timer = hass.loop.call_later(MAX_CALL_SECONDS, call.end)
    for end in (room, call.source or ""):
        if (satellite := satellites(hass).get(end)) is not None:
            satellite.async_call_taken()
    connection.subscriptions[msg_id] = partial(call.end, connection)
    connection.send_result(msg_id)
    connection.send_message(
        event_message(msg_id, {"kind": "talking", "caller": call.caller})
    )
    entry = hass.config_entries.async_get_entry(room)
    call.tell(
        "answered",
        room=room,
        name=panel_display_name(hass, entry) if entry is not None else "",
        intercom=_entity_id(hass, session, "intercom"),
        camera=_picture(hass, session),
    )


@callback
def async_setup_calls(hass: HomeAssistant) -> None:
    """Register the call commands, and read a dismissed ring as a decline."""

    @callback
    def _changed(
        update_type: persistent_notification.UpdateType, notifications: dict[str, Any]
    ) -> None:
        if update_type != persistent_notification.UpdateType.REMOVED:
            return
        for call in tuple(_calls(hass)):
            for room, ring in tuple(call.rings.items()):
                if ring.notification_id in notifications:
                    call.room_left(room, ROOM_DECLINED)

    persistent_notification.async_register_callback(hass, _changed)
    websocket_api.async_register_command(hass, ws_start)
    websocket_api.async_register_command(hass, ws_answer)
