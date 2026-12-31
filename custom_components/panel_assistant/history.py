"""What is worth a new row in Home Assistant's history.

The recorder stores a row each time an entity's state or any of its attributes
changes. Leaving an attribute unrecorded only shortens the row. So an entity
that a panel reports every minute keeps showing what it last showed until a
report says something new; the limits for "new" are here.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, Final

from homeassistant.util import dt as dt_util

# The smallest move of a repeated measurement worth a new row. Channels not
# named here show every change.
SMALL_CHANGE: Final[Mapping[str, float]] = {
    "diag_cpu": 5,
    "diag_memory": 3,
    "diag_soc_temp": 0.5,
    "diag_wifi_rssi": 3,
    "proximity_level": 4,
    "room_temp": 0.2,
    "room_humidity": 1,
    "temperature": 0.1,
    "humidity": 1,
}
# A measurement that does not move is still recorded every five minutes, so its
# history never goes silent while the panel reports it (issue #135). Reports come
# a minute apart, and the fifth may arrive a moment early.
MEASUREMENT_REFRESH: Final = timedelta(minutes=4, seconds=30)

# Attributes that move on their own while nothing worth knowing happens. They
# are stored with the next row, and at least this often.
QUIET_ATTRIBUTES: Final[Mapping[str, frozenset[str]]] = {
    "storage_health": frozenset(
        {
            "checked_at_epoch_seconds",
            "usable_bytes",
            "used_percent",
            "freelist_count",
            "wal_bytes",
            "database_files_bytes",
            "main_database_bytes",
            "database_sidecar_bytes",
            "page_count",
        }
    ),
    "zigbee_gateway_health": frozenset({"gateway_cpu_percent", "guard_cpu_percent"}),
}
DETAIL_REFRESH: Final = timedelta(hours=1)

# Free space is shown in these steps, and moves once it is a whole step away.
FREE_SPACE_STEP: Final = 50_000_000


def older_than(since: datetime, age: timedelta) -> bool:
    """Return whether ``since`` is that long ago, or ahead of a clock set back."""
    return not timedelta(0) <= dt_util.utcnow() - since < age


def moved(channel: str, shown: Any, reported: Any) -> bool:
    """Return whether a channel's new value differs enough from the one shown."""
    step = SMALL_CHANGE.get(channel)
    if step is None or not all(isinstance(v, int | float) for v in (shown, reported)):
        return bool(shown != reported)
    # Rounded, because 21.2 - 21.1 is a hair under 0.1.
    return bool(round(abs(reported - shown), 6) >= step)
