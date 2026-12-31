"""Native pending notifications with best-effort panel arrival presentation.

The legacy notify service is intentional: NotifyEntity accepts only message and
title, whereas existing mobile_app automations also pass a nested data object.
The service validates that object and refuses features it cannot present.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import math
import re
import secrets
from collections import OrderedDict, deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Final, TypeGuard

import voluptuous as vol
from homeassistant.components import persistent_notification, websocket_api
from homeassistant.components.http.auth import async_sign_path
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
    FEATURE_NOTIFICATION_CAMERA,
    NOTIFICATION_CALLBACK_SCHEMA,
    OUTCOME_APPLIED,
)
from .transport_sessions import PanelSession, async_deliver, async_get_sessions

if TYPE_CHECKING:
    from homeassistant.components.assist_pipeline import Pipeline

    from .voice import VoiceConfiguration

DATA_NOTIFICATIONS: Final = "notifications"
DATA_NOTIFICATION_LOCK: Final = "notification_setup_lock"
CONF_NOTIFY_SLUG: Final = "notification_service_slug"
MAX_REQUEST_BYTES: Final = 16 * 1024
MAX_IMAGE_PATH_BYTES: Final = 2048
MAX_TTS_TEXT_BYTES: Final = 2048
_COMPANION_SOUND = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_. -]{0,127}")
# The app's own rule for a camera: anything else would cost the panel the whole card.
_CAMERA = re.compile(r"camera\.[a-z0-9_]{1,248}")
_TTS_PROXY_PATH = re.compile(r"/api/tts_proxy/[A-Za-z0-9_-]{1,128}\.mp3")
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
# Panel refusal codes, in the words of the warning that reports them.
_REFUSALS = {
    "hardware_unavailable": (
        "Panel notifications is off on the panel, or its dashboard is not showing"
    ),
    "expired": "the panel could not show it in time",
}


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
    speech: str | None = None
    chime: bool = False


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


def _valid_push_sound(value: Any) -> bool:
    """Recognize Companion sound requests without accepting a path or URL."""
    if isinstance(value, dict):
        if value.keys() - {"name", "critical", "volume"}:
            return False
        critical, volume = value.get("critical", 0), value.get("volume", 1)
        if (
            type(critical) is not int
            or critical not in (0, 1)
            or type(volume) not in (int, float)
            or not 0 <= volume <= 1
        ):
            return False
        value = value.get("name")
    return isinstance(value, str) and _COMPANION_SOUND.fullmatch(value) is not None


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
        raise _error(
            "invalid",
            reason="message, title or data contains a value that cannot be sent, "
            "such as a date",
        ) from err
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
    }:
        raise _error("unsupported", feature="Companion device commands")
    for unsupported in ("video", "attachment", "sound"):
        if unsupported in data:
            raise _error("unsupported", feature=unsupported)
    speech = None
    if message == "TTS":
        text = data.get("tts_text")
        if (
            not isinstance(text, str)
            or not text.strip()
            or len(text.encode("utf-8")) > MAX_TTS_TEXT_BYTES
        ):
            raise _error(
                "invalid",
                reason=(
                    f"data.tts_text must contain 1 to {MAX_TTS_TEXT_BYTES} UTF-8 bytes "
                    "and cannot be blank"
                ),
            )
        speech = text
    elif "tts_text" in data:
        raise _error("unsupported", feature="tts_text")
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
    if "sound" in push and not _valid_push_sound(push["sound"]):
        raise _error("invalid", reason="data.push.sound must name a Companion sound")
    chime = "sound" in push or level in ("time-sensitive", "critical")
    image = data.get("image")
    if image is not None and not _same_ha_path(image):
        # The panel fetches through the HA document's own authenticated
        # connection, so only a path on that HA instance can be honoured.
        raise _error(
            "invalid", reason="data.image must be a path on this Home Assistant"
        )
    # The Companion app's camera field. It carries other entities there too, and
    # those stay ignored here.
    camera = data.get("entity_id")
    if not isinstance(camera, str) or not camera.startswith("camera."):
        camera = None
    elif _CAMERA.fullmatch(camera) is None:
        raise _error("invalid", reason="data.entity_id must name a camera entity")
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
    known = {
        "ttl",
        "priority",
        "push",
        "image",
        "actions",
        "tag",
        "timeout",
        "sticky",
        "tts_text",
    }
    if camera is not None:
        known.add("entity_id")
    unknown = len(data.keys() - known) + len(
        push.keys() - {"interruption-level", "sound"}
    )
    if unknown:
        # No notification content, field names or values enter diagnostics.
        _LOGGER.debug("Ignoring %s unsupported optional notification options", unknown)
    if speech is not None:
        return _Request({"prominence": level}, ttl, data, speech=speech)

    notification: dict[str, Any] = {"message": message, "prominence": level}
    if title is not None:
        notification["title"] = title
    if image is not None:
        notification["image"] = image
    if camera is not None:
        notification["camera"] = camera
    if actions is not None:
        notification["actions"] = actions
    if timeout is not None:
        notification["timeout"] = timeout
    return _Request(notification, ttl, data, tag, sticky in (True, "true"), chime=chime)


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


@callback
def _speech_pipeline(hass: HomeAssistant, voice: VoiceConfiguration | None) -> Pipeline:
    """Return the assistant whose voice speaks a panel's notifications."""
    from homeassistant.components.assist_pipeline.pipeline import async_get_pipeline

    from .assist_satellite import wake_word_pipeline

    pipeline_id = wake_word_pipeline(hass, voice)
    # An assistant that hears and speaks by itself has no voice to lend.
    if pipeline_id is not None and pipeline_id.startswith("conversation."):
        pipeline_id = None
    return async_get_pipeline(hass, pipeline_id)


@callback
def _speech_path(
    hass: HomeAssistant, session: PanelSession, message: str
) -> str | None:
    """Prepare a Core TTS stream with the voice selected for this panel."""
    if "assist_pipeline" not in hass.config.components:
        return None

    from homeassistant.components import tts
    from homeassistant.components.assist_satellite import const as satellite

    try:
        pipeline = _speech_pipeline(hass, session.voice)
        if pipeline.tts_engine is None:
            return None
        options: dict[str, Any] = {tts.ATTR_PREFERRED_FORMAT: "mp3"}
        # As loud as the panel's voice replies, which Home Assistant raises from
        # 2027.1; before that it does not know the option.
        if (gain := getattr(satellite, "SPEECH_GAIN_DB", None)) is not None:
            options["preferred_gain"] = gain
        if pipeline.tts_voice is not None:
            options[tts.ATTR_VOICE] = pipeline.tts_voice
        stream = tts.async_create_stream(
            hass, pipeline.tts_engine, language=pipeline.tts_language, options=options
        )
        if _TTS_PROXY_PATH.fullmatch(stream.url) is None:
            return None
        # Speech-only notifications are transient. Keep Core's in-memory stream.
        stream.use_file_cache = False
        stream.async_set_message(message)
    except HomeAssistantError:
        _LOGGER.debug("Panel notification speech unavailable")
        return None
    return stream.url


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
        if request.speech is None:
            if request.tag is not None:
                # A tag names one notification per panel: the new one replaces it.
                self._clear_tag(entry_id, request.tag)
            # The native HA list owns pending state and renders Markdown.
            # The panel presents the same text literally.
            persistent_notification.async_create(
                self.hass, message, kwargs.get("title"), notification_id=command_id
            )
            if request.tag is not None:
                self.tags[(entry_id, request.tag)] = command_id
                while len(self.tags) > MAX_TAGS:
                    self.tags.popitem(last=False)
        session = async_get_sessions(self.hass).get(entry_id)
        if session is None or not session.full_sync_complete:
            self._not_shown(entry_id, "the panel is not connected")
            return
        if CAPABILITY_NOTIFICATIONS not in session.capabilities:
            self._not_shown(entry_id, "the panel app cannot show notifications")
            return
        speech_path = None
        if request.speech is not None:
            if not session.notification_audio:
                self._not_shown(entry_id, "the panel cannot play speech")
                return
            speech_path = _speech_path(self.hass, session, request.speech)
            if speech_path is None:
                self._not_shown(entry_id, "no text-to-speech engine could prepare it")
                return
        # Core prepares the stream synchronously. The first yield is in
        # async_deliver, after the event is already on this session's socket.
        remaining_ms = (
            COMMAND_DEADLINE_MS
            if ttl == 0
            else min(
                COMMAND_DEADLINE_MS,
                math.floor((admitted_at + ttl - self.hass.loop.time()) * 1000),
            )
        )
        if remaining_ms <= 0:
            self._not_shown(entry_id, "its ttl ran out before delivery")
            return
        if FEATURE_NOTIFICATION_CAMERA not in session.features:
            notification.pop("camera", None)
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
        fields = {"notification": {"id": command_id, **notification}}
        try:
            if speech_path is not None:
                fields["audio"] = {
                    "type": "speech",
                    "path": async_sign_path(
                        self.hass,
                        speech_path,
                        timedelta(seconds=math.ceil(remaining_ms / 1000)),
                        refresh_token_id=session.connection.refresh_token_id,
                    ),
                }
            elif request.chime and session.notification_audio:
                fields["audio"] = {"type": "chime"}
            result = await async_deliver(
                self.hass,
                session,
                "notification",
                fields,
                COMMAND_TIMEOUT,
                kind="notification",
                command_id=command_id,
                deadline_ms=remaining_ms,
            )
        except (
            Exception
        ) as err:  # A presentation failure cannot undo native queue acceptance.
            _LOGGER.debug("Panel notification delivery failed", exc_info=True)
            if getattr(err, "no_answer", False):
                # Sent, but no answer came: the panel may still have shown it.
                self._unconfirmed(entry_id)
            else:
                self._not_shown(entry_id, "delivery to the panel failed")
            return
        if result.outcome != OUTCOME_APPLIED:
            reason = _REFUSALS.get(result.code or "")
            self._not_shown(
                entry_id,
                reason or f"the panel answered {result.outcome} ({result.code})",
            )

    def _panel(self, entry_id: str) -> str:
        entry = self.hass.config_entries.async_get_entry(entry_id)
        return entry.title if entry is not None else entry_id

    def _not_shown(self, entry_id: str, reason: str) -> None:
        # The log says why no card appeared, without the notification's text.
        _LOGGER.warning(
            "Notification for %s was not shown on the panel: %s",
            self._panel(entry_id),
            reason,
        )

    def _unconfirmed(self, entry_id: str) -> None:
        _LOGGER.warning(
            "Notification for %s was sent, but the panel did not confirm it was shown",
            self._panel(entry_id),
        )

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
        device = dr.async_get(self.hass).async_get_device_by_identifier(
            (DOMAIN, entry_id), entry_id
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
