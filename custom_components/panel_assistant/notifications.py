"""Native pending notifications with best-effort panel arrival presentation.

The legacy notify service is intentional: NotifyEntity accepts only message and
title, whereas existing mobile_app automations also pass a nested data object.
This first slice validates that object and refuses features it cannot present.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import math
import secrets
from collections import OrderedDict, deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final, TypeGuard

import voluptuous as vol
from homeassistant.components import persistent_notification, websocket_api
from homeassistant.components.notify.legacy import BaseNotificationService
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import websocket_command
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.util import slugify

from .const import DOMAIN
from .transport_protocol import (
    CAPABILITY_NOTIFICATION_RICH,
    CAPABILITY_NOTIFICATIONS,
    COMMAND_DEADLINE_MS,
    COMMAND_TIMEOUT,
    ERR_INVALID_VALUE,
    ERR_SESSION_UNKNOWN,
    NOTIFICATION_CALLBACK_SCHEMA,
    OUTCOME_APPLIED,
)
from .transport_sessions import async_deliver, async_get_sessions

DATA_NOTIFICATIONS: Final = "notifications"
DATA_NOTIFICATION_LOCK: Final = "notification_setup_lock"
CONF_NOTIFY_SLUG: Final = "notification_service_slug"
MAX_REQUEST_BYTES: Final = 16 * 1024
MAX_IMAGE_PATH_BYTES: Final = 2048
MAX_ACTIONS: Final = 3
MAX_TIMEOUT_S: Final = 86400
# Bounded correlation, not an inbox: each record lives only while HA still
# lists its notification, and the oldest goes first past the bound.
# Per panel, so one panel's traffic never evicts another's live card; the
# renderer holds at most 8 cards.
MAX_CALLBACK_RECORDS_PER_PANEL: Final = 16
MAX_TAGS: Final = 256
MAX_TAPS: Final = 16
EVENT_NOTIFICATION_ACTION: Final = "mobile_app_notification_action"
EVENT_NOTIFICATION_CLEARED: Final = "mobile_app_notification_cleared"
_LOGGER = logging.getLogger(__name__)


def _error(key: str, **placeholders: str) -> HomeAssistantError:
    key = f"notification_{key}"
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders or None,
    )


@dataclass
class _Request:
    notification: dict[str, Any]
    ttl: int
    data: dict[str, Any]
    tag: str | None = None
    sticky: bool = False


def _plain(value: Any, max_bytes: int) -> TypeGuard[str]:
    """Non-empty text within a UTF-8 byte bound, with no control characters."""
    return (
        isinstance(value, str)
        and 0 < len(value.encode("utf-8")) <= max_bytes
        and all(char >= " " and char != "\x7f" for char in value)
    )


def _data(data: Any) -> dict[str, Any]:
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise _error("invalid", reason="data must be an object")
    return data


def _tag(data: dict[str, Any]) -> str | None:
    tag = data.get("tag")
    if tag is not None and not _plain(tag, 128):
        raise _error("invalid", reason="data.tag must contain 1 to 128 UTF-8 bytes")
    return tag


def _actions(value: Any) -> list[dict[str, str]]:
    """The Companion action list: an id and a label each, URI only on this HA."""
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_ACTIONS:
        raise _error("invalid", reason="data.actions must list 1 to 3 actions")
    actions: list[dict[str, str]] = []
    for item in value:
        if not isinstance(item, dict):
            raise _error("invalid", reason="each action must be an object")
        if (
            "behavior" in item
            or "authenticationRequired" in item
            or item.get("action") == "REPLY"
        ):
            raise _error("unsupported", feature="reply and authenticated actions")
        action, title = item.get("action"), item.get("title")
        if not _plain(action, 128) or not _plain(title, 96):
            raise _error(
                "invalid",
                reason="each action needs an action (128 bytes) and a title (96 bytes)",
            )
        # Several URI buttons are allowed, as in the Companion app; any other
        # action id names one button.
        if action != "URI" and any(known["action"] == action for known in actions):
            raise _error("invalid", reason="action identifiers must be unique")
        admitted: dict[str, str] = {"action": action, "title": title}
        if action == "URI" or "uri" in item:
            uri = item.get("uri")
            if action != "URI" or not isinstance(uri, str) or not _same_ha_path(uri):
                raise _error(
                    "invalid",
                    reason="a URI action opens a path on this Home Assistant",
                )
            admitted["uri"] = uri
        actions.append(admitted)
    return actions


def _request(message: Any, title: Any, data: Any) -> _Request:
    """Validate the mobile_app-shaped request before attempting any delivery."""
    data = _data(data)
    try:
        size = len(
            json.dumps(
                {"message": message, "title": title, "data": data},
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
        )
    except (TypeError, ValueError, UnicodeError, RecursionError) as err:
        raise _error("invalid", reason="the request must be valid JSON text") from err
    if size > MAX_REQUEST_BYTES:
        raise _error("invalid", reason="the request exceeds 16 KiB")
    if (
        not isinstance(message, str)
        or not message
        or len(message.encode("utf-8")) > 4096
    ):
        raise _error("invalid", reason="message must contain 1 to 4096 UTF-8 bytes")
    if title is not None and (
        not isinstance(title, str) or len(title.encode("utf-8")) > 256
    ):
        raise _error("invalid", reason="title must contain at most 256 UTF-8 bytes")
    if message.startswith("command_") or message in {
        "clear_notification",
        "request_location_update",
        "TTS",
    }:
        raise _error("unsupported", feature="Companion device commands")
    for unsupported in ("video", "attachment", "tts_text", "sound"):
        if unsupported in data:
            raise _error("unsupported", feature=unsupported)
    ttl = data.get("ttl", 60)
    if type(ttl) is not int or not 0 <= ttl <= 3600:
        raise _error("invalid", reason="data.ttl must be an integer from 0 to 3600")
    if data.get("priority", "normal") not in ("normal", "high"):
        raise _error("invalid", reason="data.priority must be normal or high")
    push = data.get("push", {})
    if not isinstance(push, dict):
        raise _error("invalid", reason="data.push must be an object")
    level = push.get("interruption-level", "passive")
    if level not in ("passive", "active", "time-sensitive", "critical"):
        raise _error("invalid", reason="data.push.interruption-level is invalid")
    if "sound" in push:
        raise _error("unsupported", feature="push.sound")
    image = data.get("image")
    if image is not None and not _same_ha_path(image):
        # The panel fetches through the HA document's own authenticated
        # connection, so only a path on that HA instance can be honoured.
        raise _error(
            "invalid", reason="data.image must be a path on this Home Assistant"
        )
    actions = _actions(data["actions"]) if "actions" in data else None
    tag = _tag(data)
    timeout = data.get("timeout")
    if timeout is not None and (
        type(timeout) is not int or not 0 < timeout <= MAX_TIMEOUT_S
    ):
        raise _error(
            "invalid", reason="data.timeout must be an integer from 1 to 86400"
        )
    sticky = data.get("sticky", False)
    if sticky not in (True, False, "true", "false"):
        raise _error("invalid", reason="data.sticky must be true or false")
    known = {"ttl", "priority", "push", "image", "actions", "tag", "timeout", "sticky"}
    unknown = len(data.keys() - known) + len(push.keys() - {"interruption-level"})
    if unknown:
        # No notification content, field names or values enter diagnostics.
        _LOGGER.debug("Ignoring %s unsupported optional notification options", unknown)
    notification: dict[str, Any] = {"message": message, "prominence": level}
    if title is not None:
        notification["title"] = title
    if image is not None:
        notification["image"] = image
    if actions is not None:
        notification["actions"] = actions
    if timeout is not None:
        notification["timeout"] = timeout
    return _Request(notification, ttl, data, tag, sticky in (True, "true"))


def _same_ha_path(value: Any) -> bool:
    """A root-relative path: no scheme, authority, backslash or control text."""
    return (
        isinstance(value, str)
        and 1 < len(value.encode("utf-8")) <= MAX_IMAGE_PATH_BYTES
        and value.startswith("/")
        and not value.startswith("//")
        and "\\" not in value
        and all(" " < char != "\x7f" for char in value)
    )


@dataclass
class _CallbackRecord:
    """What Panel Assistant delivered, so a tap can only name what it sent."""

    entry_id: str
    actions: frozenset[str]
    sticky: bool
    event_data: dict[str, Any]
    # Loop time after which the card's timeout has ended it, if it has one.
    expires_at: float | None = None
    taps: deque[str] = field(default_factory=lambda: deque(maxlen=MAX_TAPS))


class PanelNotificationService(BaseNotificationService):
    """One notifier whose independently removable targets are panel entries."""

    def __init__(self) -> None:
        self.entries: dict[str, str] = {}
        self.generic_registered = False
        self.callbacks: OrderedDict[str, _CallbackRecord] = OrderedDict()
        self.tags: OrderedDict[tuple[str, str], str] = OrderedDict()

    @callback
    def async_notifications_changed(
        self,
        update_type: persistent_notification.UpdateType,
        notifications: Mapping[str, Any],
    ) -> None:
        """Retire records whose HA notification was removed or replaced.

        Every change after Panel Assistant created and recorded an item ends
        that revision: a tap on the old card can no longer emit anything.
        """
        if update_type == persistent_notification.UpdateType.CURRENT:
            return
        for notification_id in notifications:
            self.callbacks.pop(notification_id, None)
            if update_type == persistent_notification.UpdateType.REMOVED:
                for key, value in tuple(self.tags.items()):
                    if value == notification_id:
                        del self.tags[key]

    def _clear_tag(self, entry_id: str, tag: str) -> None:
        notification_id = self.tags.pop((entry_id, tag), None)
        if notification_id is not None:
            persistent_notification.async_dismiss(self.hass, notification_id)

    @property
    def targets(self) -> Mapping[str, str]:
        return self.entries

    async def async_send_message(self, message: str, **kwargs: Any) -> None:
        admitted_at = self.hass.loop.time()
        if message == "clear_notification":
            # The Companion command: remove this panel's notification with the tag.
            tag = _tag(_data(kwargs.get("data")))
            if tag is None:
                raise _error("invalid", reason="clear_notification needs data.tag")
            self._clear_tag(self._target(kwargs.get("target")), tag)
            return
        request = _request(message, kwargs.get("title"), kwargs.get("data"))
        notification, ttl = request.notification, request.ttl
        entry_id = self._target(kwargs.get("target"))
        command_id = secrets.token_urlsafe(24)
        if request.tag is not None:
            # A tag names one notification per panel: the new one replaces it.
            self._clear_tag(entry_id, request.tag)
        # The native HA list is the pending-state owner. Its normal Markdown
        # rendering applies; panel arrival presentation renders the same text literally.
        persistent_notification.async_create(
            self.hass, message, kwargs.get("title"), notification_id=command_id
        )
        if request.tag is not None:
            self.tags[(entry_id, request.tag)] = command_id
            while len(self.tags) > MAX_TAGS:
                self.tags.popitem(last=False)
        session = async_get_sessions(self.hass).get(entry_id)
        if session is None or not session.full_sync_complete:
            return
        if CAPABILITY_NOTIFICATIONS not in session.capabilities:
            return
        remaining_ms = (
            COMMAND_DEADLINE_MS
            if ttl == 0
            else min(
                COMMAND_DEADLINE_MS,
                math.floor((admitted_at + ttl - self.hass.loop.time()) * 1000),
            )
        )
        if remaining_ms <= 0:
            return
        if CAPABILITY_NOTIFICATION_RICH not in session.capabilities:
            # An older panel refuses unknown fields; it still presents the text.
            notification.pop("image", None)
            notification.pop("actions", None)
            notification.pop("timeout", None)
        elif "actions" in notification:
            # Recorded before delivery: the card can be tapped before the
            # panel's result arrives.
            event_data: dict[str, Any] = {"message": message}
            if kwargs.get("title") is not None:
                event_data["title"] = kwargs["title"]
            # As the Companion Android app does, the event carries the data
            # the notification was sent with, so automations can match its tag.
            event_data.update(copy.deepcopy(request.data))
            self.callbacks[command_id] = _CallbackRecord(
                entry_id,
                frozenset(action["action"] for action in notification["actions"]),
                request.sticky,
                event_data,
                None
                if "timeout" not in notification
                else self.hass.loop.time() + notification["timeout"],
            )
            mine = [
                key for key, held in self.callbacks.items() if held.entry_id == entry_id
            ]
            for key in mine[: max(0, len(mine) - MAX_CALLBACK_RECORDS_PER_PANEL)]:
                del self.callbacks[key]
        try:
            result = await async_deliver(
                self.hass,
                session,
                "notification",
                {"notification": {"id": command_id, **notification}},
                COMMAND_TIMEOUT,
                kind="notification",
                command_id=command_id,
                deadline_ms=remaining_ms,
            )
        except Exception:  # A presentation failure cannot undo native queue acceptance.
            _LOGGER.debug("Native notification queued; panel arrival unavailable")
            return
        if result.outcome != OUTCOME_APPLIED:
            _LOGGER.debug("Native notification queued; panel arrival not admitted")

    def _target(self, targets: Any) -> str:
        if not isinstance(targets, list) or len(targets) != 1:
            raise _error("invalid", reason="select exactly one panel notify target")
        entry_id = targets[0]
        if entry_id not in self.entries.values():
            raise _error("unavailable")
        return entry_id  # type: ignore[no-any-return]

    @callback
    def async_panel_callback(
        self, entry_id: str, msg: dict[str, Any], connection: ActiveConnection
    ) -> bool:
        """Fire one Companion event for a tap the panel's card reports.

        True when the tap names a live record of this panel: a repeat of the
        same tap is answered again but fires nothing.
        """
        notification_id = msg["notification_id"]
        record = self.callbacks.get(notification_id)
        if record is None or record.entry_id != entry_id:
            return False
        if record.expires_at is not None and self.hass.loop.time() >= record.expires_at:
            # Its card has timed out: the HA record stays, the buttons are gone.
            del self.callbacks[notification_id]
            return False
        if msg["tap"] in record.taps:
            return True
        if msg["event"] == "action":
            action = msg.get("action")
            if action not in record.actions:
                return False
            event_type, data = (
                EVENT_NOTIFICATION_ACTION,
                {**record.event_data, "action": action},
            )
        else:
            event_type, data = EVENT_NOTIFICATION_CLEARED, dict(record.event_data)
        device = dr.async_get(self.hass).async_get_device(
            identifiers={(DOMAIN, entry_id)}
        )
        if device is not None:
            data["device_id"] = device.id
        if msg["event"] == "action" and record.sticky:
            record.taps.append(msg["tap"])
        else:
            # Consumed before the event fires, so no second tap can follow it.
            del self.callbacks[notification_id]
        self.hass.bus.async_fire(event_type, data, context=connection.context(msg))
        if notification_id not in self.callbacks:
            # Dealt with, as on a phone: it leaves HA's list and every panel.
            persistent_notification.async_dismiss(self.hass, notification_id)
        return True


@callback
@websocket_command(vol.All(NOTIFICATION_CALLBACK_SCHEMA))
def ws_notification_callback(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """A tap on a panel notification card, from that panel's own session."""
    session = async_get_sessions(hass).for_request(msg["session"], connection)
    if session is None:
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return
    notifier = hass.data.get(DOMAIN, {}).get(DATA_NOTIFICATIONS)
    if not (
        CAPABILITY_NOTIFICATION_RICH in session.capabilities
        and isinstance(notifier, PanelNotificationService)
        and notifier.async_panel_callback(session.entry_id, msg, connection)
    ):
        # Stale, replaced, removed or never delivered here: nothing fires.
        connection.send_error(msg["id"], ERR_INVALID_VALUE, "No such notification.")
        return
    connection.send_result(msg["id"])


@callback
def async_setup_notification_callbacks(hass: HomeAssistant) -> None:
    """Register the tap command once for the domain."""
    websocket_api.async_register_command(hass, ws_notification_callback)


async def async_add_notify_target(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Register a stable target, including while its panel is disconnected."""
    shared = hass.data.setdefault(DOMAIN, {})
    async with shared.setdefault(DATA_NOTIFICATION_LOCK, asyncio.Lock()):
        await _async_register_notify_target(hass, entry)


async def _async_register_notify_target(
    hass: HomeAssistant, entry: ConfigEntry
) -> None:
    """Serialize initialization while Core loads panel entries concurrently."""
    shared = hass.data.setdefault(DOMAIN, {})
    notifier = shared.get(DATA_NOTIFICATIONS)
    if notifier is None:
        if hass.services.has_service("notify", DOMAIN):
            raise _error("invalid", reason="the notify service name is already in use")
        notifier = PanelNotificationService()
        await notifier.async_setup(hass, DOMAIN, DOMAIN)
        persistent_notification.async_register_callback(
            hass, notifier.async_notifications_changed
        )
        shared[DATA_NOTIFICATIONS] = notifier
    if not notifier.generic_registered and hass.services.has_service("notify", DOMAIN):
        raise _error("invalid", reason="the notify service name is already in use")
    slug = entry.data.get(CONF_NOTIFY_SLUG)
    if not isinstance(slug, str) or not slug:
        slug = slugify(f"{slugify(entry.title) or 'panel'}_{entry.entry_id}")
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_NOTIFY_SLUG: slug}
        )
    if slugify(slug) != slug:
        raise _error("invalid", reason="the stored notify target name is not a slug")
    service_name = slugify(f"{DOMAIN}_{slug}")
    if slug in notifier.entries and notifier.entries[slug] != entry.entry_id:
        raise _error("invalid", reason="another panel already owns this notify target")
    if (
        hass.services.has_service("notify", service_name)
        and service_name not in notifier.registered_targets
    ):
        raise _error(
            "invalid", reason="the panel notify service name is already in use"
        )
    notifier.entries[slug] = entry.entry_id
    await notifier.async_register_services()
    notifier.generic_registered = True


@callback
def async_remove_notify_target(hass: HomeAssistant, entry_id: str) -> None:
    """Remove only this entry's target; other panels keep their services."""
    notifier = hass.data.get(DOMAIN, {}).get(DATA_NOTIFICATIONS)
    if not isinstance(notifier, PanelNotificationService):
        return
    for slug, target in tuple(notifier.entries.items()):
        if target != entry_id:
            continue
        del notifier.entries[slug]
        service_name = slugify(f"{DOMAIN}_{slug}")
        if notifier.registered_targets.pop(service_name, None) is not None:
            hass.services.async_remove("notify", service_name)
    if not notifier.entries and notifier.generic_registered:
        hass.services.async_remove("notify", DOMAIN)
        notifier.generic_registered = False
