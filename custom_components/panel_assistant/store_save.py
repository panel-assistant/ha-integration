"""Save to Home Assistant's storage when the caller works on without the file."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError
from homeassistant.util.json import SerializationError

_LOGGER = logging.getLogger(__name__)


async def async_save_or_log(store: Store[dict[str, Any]], data: dict[str, Any]) -> None:
    """Save now; a full or read-only disk is logged and the caller carries on.

    Core 2027.1 (#195133) raises a failed write that earlier Cores logged. What
    was not saved is lost at the next restart, on every Core.
    """
    try:
        await store.async_save(data)
    except (SerializationError, WriteError) as err:
        _LOGGER.error("Error writing config for %s: %s", store.key, err)
