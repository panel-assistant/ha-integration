"""Bounded pages the entity filter's administrator commands answer with."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

MAX_RESPONSE_BYTES = 262_144


def _integer(value: Any) -> int:
    if type(value) is not int:
        raise vol.Invalid("Expected an integer")
    return value


_OFFSET = vol.All(_integer, vol.Range(min=0))
_LIMIT = vol.All(_integer, vol.Range(min=1, max=100))


def _page(items: list[Any], offset: int, limit: int) -> dict[str, Any]:
    end = offset + limit
    return {
        "items": items[offset:end],
        "total": len(items),
        "next_offset": end if end < len(items) else None,
    }
