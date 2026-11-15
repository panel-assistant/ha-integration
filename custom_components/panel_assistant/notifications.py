"""Native pending notifications with best-effort panel arrival presentation.

The legacy notify service is intentional: NotifyEntity accepts only message and
title, whereas existing mobile_app automations also pass a nested data object.
This first slice validates that object and refuses features it cannot present.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import secrets
from collections.abc import Mapping
from typing import Any, Final

from homeassistant.components import persistent_notification
from homeassistant.components.notify.legacy import BaseNotificationService
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import slugify

from .const import DOMAIN
from .transport_protocol import (
    CAPABILITY_NOTIFICATION_IMAGES,
    CAPABILITY_NOTIFICATIONS,
    COMMAND_DEADLINE_MS,
    COMMAND_TIMEOUT,
    OUTCOME_APPLIED,
)
from .transport_sessions import async_deliver, async_get_sessions

DATA_NOTIFICATIONS: Final = "notifications"
DATA_NOTIFICATION_LOCK: Final = "notification_setup_lock"
CONF_NOTIFY_SLUG: Final = "notification_service_slug"
MAX_REQUEST_BYTES: Final = 16 * 1024
MAX_IMAGE_PATH_BYTES: Final = 2048
_LOGGER = logging.getLogger(__name__)


def _error(key: str, **placeholders: str) -> HomeAssistantError:
    key = f"notification_{key}"
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders or None,
    )


def _request(message: Any, title: Any, data: Any) -> tuple[dict[str, Any], int]:
    """Validate the mobile_app-shaped request before attempting any delivery."""
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise _error("invalid", reason="data must be an object")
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
    for field in ("actions", "video", "attachment", "tts_text", "sound"):
        if field in data:
            raise _error("unsupported", feature=field)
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
    unknown = len(data.keys() - {"ttl", "priority", "push", "image"}) + len(
        push.keys() - {"interruption-level"}
    )
    if unknown:
        # No notification content, field names or values enter diagnostics.
        _LOGGER.debug("Ignoring %s unsupported optional notification options", unknown)
    notification: dict[str, Any] = {"message": message, "prominence": level}
    if title is not None:
        notification["title"] = title
    if image is not None:
        notification["image"] = image
    return notification, ttl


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


class PanelNotificationService(BaseNotificationService):
    """One notifier whose independently removable targets are panel entries."""

    def __init__(self) -> None:
        self.entries: dict[str, str] = {}
        self.generic_registered = False

    @property
    def targets(self) -> Mapping[str, str]:
        return self.entries

    async def async_send_message(self, message: str, **kwargs: Any) -> None:
        admitted_at = self.hass.loop.time()
        notification, ttl = _request(message, kwargs.get("title"), kwargs.get("data"))
        targets = kwargs.get("target")
        if not isinstance(targets, list) or len(targets) != 1:
            raise _error("invalid", reason="select exactly one panel notify target")
        entry_id = targets[0]
        if entry_id not in self.entries.values():
            raise _error("unavailable")
        command_id = secrets.token_urlsafe(24)
        # The native HA list is the pending-state owner. Its normal Markdown
        # rendering applies; panel arrival presentation renders the same text literally.
        persistent_notification.async_create(
            self.hass, message, kwargs.get("title"), notification_id=command_id
        )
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
        if CAPABILITY_NOTIFICATION_IMAGES not in session.capabilities:
            # An older panel refuses unknown fields; it still presents the text.
            notification.pop("image", None)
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
