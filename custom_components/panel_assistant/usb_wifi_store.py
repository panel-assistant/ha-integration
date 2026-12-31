"""Persistent integration-owned Wi-Fi credentials for USB panel onboarding."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

_STORE_VERSION = 1
_STORE_KEY = f"{DOMAIN}.usb_wifi"
_LOCK_KEY = f"{DOMAIN}.usb_wifi_lock"
ALLOWED_SECURITIES = frozenset({"open", "owe", "wpa2", "wpa3"})
_OPEN_SECURITIES = frozenset({"open", "owe"})
_MAX_SSID_UTF8_BYTES = 32
_MIN_PASSPHRASE_LENGTH = 8
_MAX_PASSPHRASE_LENGTH = 63


@dataclass(frozen=True, repr=False, slots=True)
class SavedWifi:
    """Validated Wi-Fi credentials remembered for future USB installs."""

    ssid: str
    security: str
    password: str

    def to_dict(self) -> dict[str, str]:
        """Serialize to a plain JSON-safe mapping."""
        return {
            "ssid": self.ssid,
            "security": self.security,
            "password": self.password,
        }


def validate_wifi_payload(value: Any) -> SavedWifi:
    """Validate and normalize a Wi-Fi credential payload, or raise ValueError."""
    if not isinstance(value, dict) or set(value) != {"ssid", "security", "password"}:
        raise ValueError("invalid_wifi_payload")
    ssid = value["ssid"]
    security = value["security"]
    password = value["password"]
    if not isinstance(ssid, str) or not ssid:
        raise ValueError("invalid_ssid")
    if len(ssid.encode("utf-8")) > _MAX_SSID_UTF8_BYTES:
        raise ValueError("invalid_ssid")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in ssid):
        raise ValueError("invalid_ssid")
    if not isinstance(security, str) or security not in ALLOWED_SECURITIES:
        raise ValueError("invalid_security")
    if not isinstance(password, str):
        raise ValueError("invalid_password")
    if security in _OPEN_SECURITIES:
        if password != "":
            raise ValueError("invalid_password")
    elif not (_MIN_PASSPHRASE_LENGTH <= len(password) <= _MAX_PASSPHRASE_LENGTH) or any(
        ord(ch) < 0x20 or ord(ch) > 0x7E for ch in password
    ):
        raise ValueError("invalid_password")
    return SavedWifi(ssid=ssid, security=security, password=password)


def _lock(hass: HomeAssistant) -> asyncio.Lock:
    domain_data = hass.data.setdefault(DOMAIN, {})
    lock = domain_data.get(_LOCK_KEY)
    if not isinstance(lock, asyncio.Lock):
        lock = asyncio.Lock()
        domain_data[_LOCK_KEY] = lock
    return lock


def _store(hass: HomeAssistant) -> Store[dict[str, str]]:
    return Store(hass, _STORE_VERSION, _STORE_KEY, private=True)


async def async_load_saved_wifi(hass: HomeAssistant) -> SavedWifi | None:
    """Load remembered Wi-Fi credentials, returning None when absent or invalid."""
    async with _lock(hass):
        data = await _store(hass).async_load()
    if data is None:
        return None
    try:
        return validate_wifi_payload(data)
    except ValueError:
        return None


async def async_save_wifi(hass: HomeAssistant, wifi: SavedWifi) -> None:
    """Persist validated Wi-Fi credentials in private Home Assistant storage."""
    async with _lock(hass):
        await _store(hass).async_save(wifi.to_dict())


async def async_clear_wifi(hass: HomeAssistant) -> None:
    """Remove remembered Wi-Fi credentials from Home Assistant storage."""
    async with _lock(hass):
        await _store(hass).async_remove()
