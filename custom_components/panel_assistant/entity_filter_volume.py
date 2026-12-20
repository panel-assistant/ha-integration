"""State traffic per entity, read from the Home Assistant recorder.

The Entity filter tab shows, for each entity, how many state rows the recorder
stored for it in the last hour and the last 24 hours, and roughly how much data
those rows carry. The figures guide an administrator towards heavy entities;
they come from the recorder database, not from anything a panel reports.

``changes`` counts recorder state rows whose ``last_updated`` falls in the
window, so an attribute-only update counts as a change. ``bytes`` is an
estimate of what those state updates carry, not bytes on any wire: for each row
it adds the length of the state string and the length of the row's shared
attributes JSON. Lengths are taken by the database's ``length()`` function,
which counts characters on SQLite and PostgreSQL and bytes on MariaDB/MySQL;
the two agree for ASCII text.

The recorder is optional. When it is not loaded, or its database is not ready,
the answer says so with ``available: False`` instead of raising. An entity the
recorder is configured to exclude reports ``recorded: False`` with zero counts.

The query runs on the recorder's own database executor in a read-only session,
is bounded to the requested entities (through their recorder metadata ids) and
to the last 24 hours, uses the ``(metadata_id, last_updated_ts)`` index, and is
chunked under the recorder's bind-variable limit. Figures are cached per entity
in ``hass.data`` for ``CACHE_TTL`` and concurrent callers share one query.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.recorder import DATA_INSTANCE, get_instance, session_scope
from homeassistant.util import dt as dt_util

from .const import DOMAIN

if TYPE_CHECKING:
    from sqlalchemy.orm.session import Session

_LOGGER = logging.getLogger(__name__)

WINDOW_SHORT = timedelta(hours=1)
WINDOW_LONG = timedelta(hours=24)
# 1/12 of the shortest window: a cached 1 h figure misses at most the last
# 5 minutes of a 60-minute window, so it is at most about 8 % (5/60) stale.
CACHE_TTL = WINDOW_SHORT / 12

DATA_VOLUME_CACHE = "entity_volume_cache"

_ZERO = {"changes_1h": 0, "changes_24h": 0, "bytes_1h": 0, "bytes_24h": 0}


@dataclass(slots=True)
class _Entry:
    """Cached figures for one entity."""

    generated_at: datetime
    figures: dict[str, int]


@dataclass(slots=True)
class _VolumeCache:
    """Per-entity figures and the queries still running for them."""

    entries: dict[str, _Entry] = field(default_factory=dict)
    inflight: dict[str, asyncio.Task[dict[str, _Entry]]] = field(default_factory=dict)


def _cache(hass: HomeAssistant) -> _VolumeCache:
    data: dict[str, Any] = hass.data.setdefault(DOMAIN, {})
    cache = data.get(DATA_VOLUME_CACHE)
    if cache is None:
        cache = data[DATA_VOLUME_CACHE] = _VolumeCache()
    return cache


def _recorder_ready(hass: HomeAssistant) -> bool:
    """Return whether the recorder is loaded and its database can be read."""
    if DATA_INSTANCE not in hass.data:
        return False
    ready = get_instance(hass).async_db_ready
    return ready.done() and not ready.cancelled() and ready.result() is True


def query_volume_rows(
    session: Session,
    metadata_ids: Collection[int],
    start_long_ts: float,
    start_short_ts: float,
) -> list[tuple[int, int, int, int, int]]:
    """Return per metadata id: changes and bytes in the short and long windows.

    One grouped statement produces both windows with conditional sums. It reads
    only rows of the given metadata ids newer than ``start_long_ts``, which the
    ``(metadata_id, last_updated_ts)`` index serves as one range per id.
    """
    from homeassistant.components.recorder.db_schema import (
        StateAttributes,
        States,
    )
    from sqlalchemy import case, func, select

    size = func.coalesce(func.length(States.state), 0) + func.coalesce(
        func.length(StateAttributes.shared_attrs), 0
    )
    in_short = States.last_updated_ts > start_short_ts
    stmt = (
        select(
            States.metadata_id,
            func.sum(case((in_short, 1), else_=0)),
            func.count(),
            func.sum(case((in_short, size), else_=0)),
            func.sum(size),
        )
        .outerjoin(
            StateAttributes, States.attributes_id == StateAttributes.attributes_id
        )
        .where(
            States.metadata_id.in_(list(metadata_ids)),
            States.last_updated_ts > start_long_ts,
        )
        .group_by(States.metadata_id)
    )
    # MariaDB and PostgreSQL return sums as Decimal.
    return [
        (int(mid), int(ch_1h or 0), int(ch_24h or 0), int(by_1h or 0), int(by_24h or 0))
        for mid, ch_1h, ch_24h, by_1h, by_24h in session.execute(stmt)
    ]


def _query_volume(
    hass: HomeAssistant, entity_ids: list[str], now: datetime
) -> dict[str, dict[str, int]]:
    """Read the figures for ``entity_ids``; runs on the recorder executor."""
    from homeassistant.util.collection import chunked_or_all

    instance = get_instance(hass)
    # Logbook keeps half the limit for the statement's other parameters
    # (recorder/logbook processor), and this statement binds a few more.
    chunk_size = max(1, instance.max_bind_vars // 2)
    start_long_ts = (now - WINDOW_LONG).timestamp()
    start_short_ts = (now - WINDOW_SHORT).timestamp()
    results = {entity_id: dict(_ZERO) for entity_id in entity_ids}
    with session_scope(hass=hass, read_only=True) as session:
        metadata = instance.states_meta_manager.get_many(
            entity_ids, session, from_recorder=False
        )
        by_metadata_id = {
            metadata_id: entity_id
            for entity_id, metadata_id in metadata.items()
            if metadata_id is not None
        }
        for chunk in chunked_or_all(list(by_metadata_id), chunk_size):
            for metadata_id, ch_1h, ch_24h, by_1h, by_24h in query_volume_rows(
                session, chunk, start_long_ts, start_short_ts
            ):
                results[by_metadata_id[metadata_id]] = {
                    "changes_1h": ch_1h,
                    "changes_24h": ch_24h,
                    "bytes_1h": by_1h,
                    "bytes_24h": by_24h,
                }
    return results


async def _run_query(
    hass: HomeAssistant, cache: _VolumeCache, entity_ids: list[str]
) -> dict[str, _Entry]:
    """Query ``entity_ids`` once, cache the figures and hand them to the waiters."""
    now = dt_util.utcnow()
    try:
        figures = await get_instance(hass).async_add_executor_job(
            _query_volume, hass, entity_ids, now
        )
        entries = {
            entity_id: _Entry(now, values) for entity_id, values in figures.items()
        }
        cache.entries.update(entries)
        return entries
    finally:
        for entity_id in entity_ids:
            if cache.inflight.get(entity_id) is asyncio.current_task():
                del cache.inflight[entity_id]


def _drop_expired(cache: _VolumeCache, now: datetime) -> None:
    expired = [
        entity_id
        for entity_id, entry in cache.entries.items()
        if now - entry.generated_at >= CACHE_TTL
    ]
    for entity_id in expired:
        del cache.entries[entity_id]


def _unavailable() -> dict[str, Any]:
    return {"available": False, "generated_at": None, "entities": {}}


async def async_entity_volume(
    hass: HomeAssistant, entity_ids: Collection[str]
) -> dict[str, Any]:
    """Return recorder state traffic for exactly the ``entity_ids`` asked.

    ``generated_at`` is the time the oldest returned figure was read from the
    database (figures can come from different, cached queries), or None when the
    recorder is unavailable or no recorded entity was asked for.
    """
    if not _recorder_ready(hass):
        return _unavailable()

    from homeassistant.components.recorder.entity_options import is_entity_recorded

    requested = list(dict.fromkeys(entity_ids))
    recorded = [e for e in requested if is_entity_recorded(hass, e)]

    cache = _cache(hass)
    _drop_expired(cache, dt_util.utcnow())

    # Take the cached entries now: another caller may drop them while this one waits.
    found = {e: cache.entries[e] for e in recorded if e in cache.entries}
    to_query = [e for e in recorded if e not in found and e not in cache.inflight]
    if to_query:
        task = hass.async_create_task(
            _run_query(hass, cache, to_query),
            name=f"{DOMAIN} entity volume query",
            eager_start=False,
        )
        for entity_id in to_query:
            cache.inflight[entity_id] = task
    waits = {cache.inflight[e] for e in recorded if e not in found}

    from sqlalchemy.exc import SQLAlchemyError

    try:
        # A cancelled caller leaves the shared query running for the others.
        for task in waits:
            found.update(await asyncio.shield(task))
    except SQLAlchemyError as err:
        _LOGGER.warning(
            "Could not read entity state traffic from the recorder: %s", err
        )
        return _unavailable()

    entities: dict[str, dict[str, Any]] = {}
    oldest: datetime | None = None
    for entity_id in requested:
        if (entry := found.get(entity_id)) is None:
            entities[entity_id] = {"recorded": False, **_ZERO}
            continue
        entities[entity_id] = {"recorded": True, **entry.figures}
        if oldest is None or entry.generated_at < oldest:
            oldest = entry.generated_at
    return {
        "available": True,
        "generated_at": oldest.isoformat() if oldest is not None else None,
        "entities": entities,
    }
