"""Privacy-safe panel storage samples and their per-installation comparison."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store

from .const import DOMAIN, MAX_STATUS_INTEGER
from .store_save import async_save_or_log

_STORAGE_KEY = f"{DOMAIN}.panel_storage"
_LATEST_SAVE_DELAY = 3600
# Maximum epoch milliseconds representable by datetime's UTC calendar.
_MAX_MEASURED_AT_MS = 253402300799999
_DAY_MS = 86_400_000
# One app update writes a few hundred MiB, so a single day says little.
_WRITE_AVERAGE_MIN_MS = 3 * _DAY_MS
_WRITE_POINTS_KEPT_MS = 7 * _DAY_MS
STORAGE_CATEGORIES = (
    "apk",
    "compiled_code",
    "sqlite_main",
    "sqlite_wal",
    "webview_http_cache",
    "webview_profile",
    "screenshots",
    "logs",
    "transient_stages",
)


@dataclass(frozen=True, slots=True)
class StorageUsage:
    """One timestamped observation in apparent bytes, with explicit unknowns."""

    measured_at_ms: int
    available_bytes: int | None
    total_bytes: int | None
    categories: dict[str, int | None]
    # The largest app build the panel says it can take now; its app owns the rule.
    max_app_update_bytes: int | None = None
    # Everything ever written to the data volume; it survives a panel restart.
    written_kbytes: int | None = None

    @property
    def has_measurement(self) -> bool:
        """Whether any byte counter was measured, including zero."""
        return (
            self.available_bytes is not None
            or self.total_bytes is not None
            or self.written_kbytes is not None
            or any(value is not None for value in self.categories.values())
        )

    def as_dict(self) -> dict[str, Any]:
        """Return the bounded projection shared by storage and diagnostics."""
        return {
            "measured_at_ms": self.measured_at_ms,
            "available_bytes": self.available_bytes,
            "total_bytes": self.total_bytes,
            "categories": dict(self.categories),
            "max_app_update_bytes": self.max_app_update_bytes,
            "written_kbytes": self.written_kbytes,
        }


def low_storage_reserve(total_bytes: int) -> int:
    """What Android keeps free on the data volume: a tenth, at most 500 MiB."""
    return min(total_bytes // 10, 500 * 1024 * 1024)


def _byte_count(value: object) -> int | None:
    # In JSON a boolean is not a number, even though bool subclasses int.
    return (
        value
        if isinstance(value, int)
        and not isinstance(value, bool)
        and 0 <= value <= MAX_STATUS_INTEGER
        else None
    )


def parse_storage_usage(value: object) -> StorageUsage | None:
    """Accept only our timestamp and byte counters from the additive section."""
    if not isinstance(value, dict) or not isinstance(
        categories := value.get("categories"), dict
    ):
        return None
    measured_at = _byte_count(value.get("measured_at_ms"))
    if measured_at is None or not 0 < measured_at <= _MAX_MEASURED_AT_MS:
        return None
    available = _byte_count(value.get("available_bytes"))
    total = _byte_count(value.get("total_bytes"))
    if available is not None and total is not None and available > total:
        available = None
    # The panel sends the count inside its flash details; Home Assistant's own
    # saved copy holds only the count.
    flash = value.get("emmc")
    written = (
        flash.get("ext4_lifetime_write_kbytes")
        if isinstance(flash, dict)
        else value.get("written_kbytes")
    )
    return StorageUsage(
        measured_at_ms=measured_at,
        available_bytes=available,
        total_bytes=total,
        categories={
            key: _byte_count(categories.get(key)) for key in STORAGE_CATEGORIES
        },
        max_app_update_bytes=_byte_count(value.get("max_app_update_bytes")),
        written_kbytes=_byte_count(written),
    )


def storage_timestamp(value: object) -> str | None:
    """Render an available epoch-millisecond observation time in UTC."""
    epoch_ms = _byte_count(value)
    if epoch_ms is None or not 0 < epoch_ms <= _MAX_MEASURED_AT_MS:
        return None
    seconds, milliseconds = divmod(epoch_ms, 1000)
    return (
        datetime.fromtimestamp(seconds, tz=UTC)
        .replace(microsecond=milliseconds * 1000)
        .isoformat()
    )


@dataclass(frozen=True, slots=True)
class CounterBaseline:
    """The first comparable byte count and its panel measurement time."""

    value: int
    measured_at_ms: int
    total_bytes: int | None = None

    def as_dict(self) -> dict[str, int | None]:
        """Save the start without changing either raw observation."""
        return {
            "value": self.value,
            "measured_at_ms": self.measured_at_ms,
            "total_bytes": self.total_bytes,
        }


def _comparable_counters(sample: StorageUsage) -> dict[str, int | None]:
    return {
        "available": sample.available_bytes if sample.total_bytes is not None else None,
        **sample.categories,
    }


def _with_counter_baselines(
    sample: StorageUsage, baselines: dict[str, CounterBaseline]
) -> dict[str, CounterBaseline]:
    starts = dict(baselines)
    free_start = starts.get("available")
    if (
        free_start is not None
        and sample.total_bytes is not None
        and sample.total_bytes != free_start.total_bytes
    ):
        # A confirmed capacity change ends the old comparison even if this
        # report has no free-space count to begin the next one.
        del starts["available"]
    for key, value in _comparable_counters(sample).items():
        if value is None:
            continue
        total = sample.total_bytes if key == "available" else None
        if key not in starts:
            starts[key] = CounterBaseline(value, sample.measured_at_ms, total)
    return starts


def _load_counter_baselines(
    saved: object, latest: StorageUsage
) -> dict[str, CounterBaseline]:
    starts: dict[str, CounterBaseline] = {}
    if not isinstance(saved, dict):
        return starts
    for key in ("available", *STORAGE_CATEGORIES):
        record = saved.get(key)
        if not isinstance(record, dict):
            continue
        value = _byte_count(record.get("value"))
        measured_at = _byte_count(record.get("measured_at_ms"))
        if (
            value is None
            or measured_at is None
            or not 0 < measured_at <= latest.measured_at_ms
        ):
            continue
        total = _byte_count(record.get("total_bytes")) if key == "available" else None
        if key == "available" and (total is None or value > total):
            continue
        starts[key] = CounterBaseline(value, measured_at, total)
    return starts


def _with_write_point(
    sample: StorageUsage, points: tuple[CounterBaseline, ...]
) -> tuple[CounterBaseline, ...]:
    """Add a new count; the panel reads it every few hours and repeats it between."""
    written = sample.written_kbytes
    if written is None or (points and written == points[-1].value):
        return points
    if points and written < points[-1].value:
        # A reset panel, or one that lost power, counts on from less.
        points = ()
    oldest = sample.measured_at_ms - _WRITE_POINTS_KEPT_MS
    return (
        *(point for point in points if point.measured_at_ms >= oldest),
        CounterBaseline(written, sample.measured_at_ms),
    )


def _load_write_points(
    saved: object, latest: StorageUsage
) -> tuple[CounterBaseline, ...]:
    points: list[CounterBaseline] = []
    for record in saved if isinstance(saved, list) else ():
        if not isinstance(record, dict):
            continue
        value = _byte_count(record.get("value"))
        measured_at = _byte_count(record.get("measured_at_ms"))
        if value is None or measured_at is None:
            continue
        if points and (
            value <= points[-1].value or measured_at <= points[-1].measured_at_ms
        ):
            return ()
        if 0 < measured_at <= latest.measured_at_ms:
            points.append(CounterBaseline(value, measured_at))
    return tuple(points)


def _mib_a_day(first: CounterBaseline, last: CounterBaseline) -> int:
    days = (last.measured_at_ms - first.measured_at_ms) / _DAY_MS
    return round((last.value - first.value) / 1024 / days)


@dataclass(frozen=True, slots=True)
class StorageHistory:
    """Keep the raw observations and a bounded start per comparable counter."""

    baseline: StorageUsage
    latest: StorageUsage
    counter_baselines: dict[str, CounterBaseline]
    write_points: tuple[CounterBaseline, ...] = ()

    @property
    def capacity_bytes(self) -> int | None:
        """The data volume's size, also while the latest report leaves it out."""
        start = self.counter_baselines.get("available")
        return self.latest.total_bytes or (start.total_bytes if start else None)

    @property
    def written_last_day(self) -> int | None:
        """MiB a day over the last day the panel's counts cover."""
        if not self.write_points:
            return None
        last = self.write_points[-1]
        return next(
            (
                _mib_a_day(point, last)
                for point in reversed(self.write_points)
                if last.measured_at_ms - point.measured_at_ms >= _DAY_MS
            ),
            None,
        )

    @property
    def written_daily_average(self) -> int | None:
        """MiB a day over the last week, once three days of it are known."""
        if not self.write_points:
            return None
        first, last = self.write_points[0], self.write_points[-1]
        if last.measured_at_ms - first.measured_at_ms < _WRITE_AVERAGE_MIN_MS:
            return None
        return _mib_a_day(first, last)

    def changes(self) -> dict[str, int | None]:
        """Compare each latest value against its own earlier starting point."""
        if self.baseline.measured_at_ms == self.latest.measured_at_ms:
            return {}
        changes: dict[str, int | None] = {}
        for key, value in _comparable_counters(self.latest).items():
            start = self.counter_baselines.get(key)
            changes[key] = (
                value - start.value
                if value is not None
                and start is not None
                and start.measured_at_ms < self.latest.measured_at_ms
                and (key != "available" or start.total_bytes == self.latest.total_bytes)
                else None
            )
        return changes

    def as_dict(self) -> dict[str, Any]:
        """Return the raw observations plus the signed per-counter comparisons."""
        return {
            "baseline": self.baseline.as_dict(),
            "latest": self.latest.as_dict(),
            "changes_bytes": self.changes(),
            "baseline_at_ms_by_counter": {
                key: point.measured_at_ms
                for key, point in self.counter_baselines.items()
            },
            "elapsed_ms": self.latest.measured_at_ms - self.baseline.measured_at_ms,
            "written_last_day_mib": self.written_last_day,
            "written_daily_average_mib": self.written_daily_average,
        }


class PanelStorage:
    """Keep bounded comparison history across Home Assistant restarts."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, _STORAGE_KEY, atomic_writes=True, serialize_in_event_loop=True
        )
        self._panels: dict[str, tuple[str | None, StorageHistory]] = {}
        self._save_pending = False

    async def async_load(self, hass: HomeAssistant) -> None:
        """Keep valid data for current entries."""
        data = await self._store.async_load()
        if not isinstance(data, dict):
            return
        for entry in hass.config_entries.async_entries(DOMAIN):
            record = data.get(entry.entry_id)
            if (
                not isinstance(record, dict)
                or record.get("identity") != entry.unique_id
            ):
                continue
            baseline = parse_storage_usage(record.get("baseline"))
            latest = parse_storage_usage(record.get("latest"))
            if (
                baseline is None
                or latest is None
                or baseline.measured_at_ms > latest.measured_at_ms
            ):
                continue
            # Older versions could persist an all-unknown startup observation.
            # Keep any measured point as the starting comparison.
            if not baseline.has_measurement:
                baseline = latest
            if not latest.has_measurement:
                latest = baseline
            if baseline.has_measurement:
                saved_starts = record.get("counter_baselines")
                # A missing key in a saved map can mean the volume was resized.
                # Only legacy records without a map need the raw starting report.
                starts = (
                    _load_counter_baselines(saved_starts, latest)
                    if isinstance(saved_starts, dict)
                    else _with_counter_baselines(baseline, {})
                )
                self._panels[entry.entry_id] = (
                    entry.unique_id,
                    StorageHistory(
                        baseline,
                        latest,
                        _with_counter_baselines(latest, starts),
                        _load_write_points(record.get("write_points"), latest),
                    ),
                )

    @callback
    def get(self, entry_id: str, identity: str | None) -> StorageHistory | None:
        """Return a comparison only for the same installation."""
        record = self._panels.get(entry_id)
        return record[1] if record is not None and record[0] == identity else None

    @callback
    def async_observe(
        self, entry_id: str, identity: str | None, sample: StorageUsage
    ) -> None:
        """Keep measured samples in timestamp order for comparison."""
        if not sample.has_measurement:
            return
        previous = self.get(entry_id, identity)
        if (
            previous is not None
            and sample.measured_at_ms <= previous.latest.measured_at_ms
        ):
            return
        baseline = sample if previous is None else previous.baseline
        starts = _with_counter_baselines(
            sample, previous.counter_baselines if previous is not None else {}
        )
        points = previous.write_points if previous is not None else ()
        writes = _with_write_point(sample, points)
        self._panels[entry_id] = (
            identity,
            StorageHistory(baseline, sample, starts, writes),
        )
        # Only the start of a comparison cannot be reported again, so a new one
        # is saved at once. So is a write count that fell: once it has passed the
        # old one, nothing shows that the days before it no longer compare.
        # The latest report waits up to an hour: after a crash the panel's next
        # poll replaces it and repeats its write count. While a save is pending
        # the delay is not asked for again, because each request would move the
        # save later. Core writes a pending save when it stops.
        if (
            previous is None
            or starts != previous.counter_baselines
            or (points and writes[-1].value < points[-1].value)
        ):
            self._save_pending = True
            self._store.async_delay_save(self._serialize, 0)
        elif not self._save_pending:
            self._save_pending = True
            self._store.async_delay_save(self._serialize, _LATEST_SAVE_DELAY)

    async def async_forget(self, entry_id: str) -> None:
        """Drop storage history when the owner removes its config entry."""
        if self._panels.pop(entry_id, None) is not None:
            await async_save_or_log(self._store, self._serialize())

    @callback
    def _serialize(self) -> dict[str, Any]:
        # Every write passes through here and takes over the pending save.
        self._save_pending = False
        return {
            entry_id: {
                "identity": identity,
                "baseline": history.baseline.as_dict(),
                "latest": history.latest.as_dict(),
                "counter_baselines": {
                    key: point.as_dict()
                    for key, point in history.counter_baselines.items()
                },
                "write_points": [
                    {"value": point.value, "measured_at_ms": point.measured_at_ms}
                    for point in history.write_points
                ],
            }
            for entry_id, (identity, history) in self._panels.items()
        }


@callback
def async_get_panel_storage(hass: HomeAssistant) -> PanelStorage | None:
    """Return the storage tracker once integration setup loaded it."""
    storage: PanelStorage | None = hass.data.get(DOMAIN, {}).get(_STORAGE_KEY)
    return storage


async def async_setup_panel_storage(hass: HomeAssistant) -> None:
    """Load panel storage trends before polling the entries."""
    storage = PanelStorage(hass)
    await storage.async_load(hass)
    hass.data.setdefault(DOMAIN, {})[_STORAGE_KEY] = storage
