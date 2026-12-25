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
# Maximum epoch milliseconds representable by datetime's UTC calendar.
_MAX_MEASURED_AT_MS = 253402300799999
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

    @property
    def has_measurement(self) -> bool:
        """Whether any byte counter was measured, including zero."""
        return (
            self.available_bytes is not None
            or self.total_bytes is not None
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
        }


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
    return StorageUsage(
        measured_at_ms=measured_at,
        available_bytes=available,
        total_bytes=total,
        categories={
            key: _byte_count(categories.get(key)) for key in STORAGE_CATEGORIES
        },
        max_app_update_bytes=_byte_count(value.get("max_app_update_bytes")),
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


@dataclass(frozen=True, slots=True)
class StorageHistory:
    """Keep the raw observations and a bounded start per comparable counter."""

    baseline: StorageUsage
    latest: StorageUsage
    counter_baselines: dict[str, CounterBaseline]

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
        }


class PanelStorage:
    """Keep bounded comparison history across Home Assistant restarts."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, _STORAGE_KEY, atomic_writes=True, serialize_in_event_loop=True
        )
        self._panels: dict[str, tuple[str | None, StorageHistory]] = {}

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
                        baseline, latest, _with_counter_baselines(latest, starts)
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
        self._panels[entry_id] = identity, StorageHistory(baseline, sample, starts)
        # Coalesce one event loop turn. A longer trailing delay can keep moving
        # as staggered panel polls arrive, leaving no recent baseline on disk.
        self._store.async_delay_save(self._serialize)

    async def async_forget(self, entry_id: str) -> None:
        """Drop storage history when the owner removes its config entry."""
        if self._panels.pop(entry_id, None) is not None:
            await async_save_or_log(self._store, self._serialize())

    async def async_flush(self, entry_id: str) -> None:
        """Save the latest observations before an entry unloads."""
        if entry_id in self._panels:
            await async_save_or_log(self._store, self._serialize())

    @callback
    def _serialize(self) -> dict[str, Any]:
        return {
            entry_id: {
                "identity": identity,
                "baseline": history.baseline.as_dict(),
                "latest": history.latest.as_dict(),
                "counter_baselines": {
                    key: point.as_dict()
                    for key, point in history.counter_baselines.items()
                },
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
