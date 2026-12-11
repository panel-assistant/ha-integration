"""Read a DeviceInfo the same way on every supported Core.

Core 2026.8 types it as a dict; from 2026.11 it is a dataclass, and from 2026.12
(core #192323) reading it as a mapping reports a deprecation, which the test
fixture turns into an error.
"""

from dataclasses import fields, is_dataclass
from typing import Any

from homeassistant.helpers.typing import UndefinedType


def device_info_fields(info: Any) -> dict[str, Any]:
    """The fields a device info sets, as a plain dict."""
    if not is_dataclass(info):
        return dict(info)
    return {
        field.name: value
        for field in fields(info)
        if not isinstance(value := getattr(info, field.name), UndefinedType)
    }
