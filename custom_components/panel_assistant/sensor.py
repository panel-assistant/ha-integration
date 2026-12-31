"""Diagnostic sensor for ha-paneld, and native sensors when turned on."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import (
    STATE_UNKNOWN,
    EntityCategory,
    Platform,
    UnitOfInformation,
)
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .build import INTEGRATION_BUILD
from .const import DOMAIN, INTEGRATION_VERSION
from .coordinator import HaPaneldDataUpdateCoordinator, PanelCoordinatorEntity
from .device import version_with_build
from .frontend_floor import modern_floor
from .history import (
    DETAIL_REFRESH,
    FREE_SPACE_STEP,
    MEASUREMENT_REFRESH,
    QUIET_ATTRIBUTES,
    moved,
    older_than,
)
from .native import NativeEntity, async_setup_native_platform, enum_or_none
from .panel_status import panel_status
from .panel_storage import (
    STORAGE_CATEGORIES,
    StorageHistory,
    async_get_panel_storage,
    storage_timestamp,
)
from .runtime import HaPaneldConfigEntry, PanelSnapshot
from .transport_sessions import Observation
from .update_offer import renderer_choice


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HaPaneldConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the ha-paneld diagnostic sensors, and any native sensors."""
    async_add_entities(
        [
            HaPaneldStatusSensor(entry.entry_id, entry.runtime_data.coordinator),
            PanelAssistantVersionSensor(entry.entry_id),
        ]
    )
    async_setup_native_platform(
        hass, entry, Platform.SENSOR, async_add_entities, NativeSensor
    )

    free, writes = PanelAvailableStorageSensor(entry), PanelStorageWritesSensor(entry)
    waiting: list[SensorEntity] = [free, writes]

    @callback
    def add_storage_sensors() -> None:
        ready: list[SensorEntity] = []
        if free in waiting and free.history is not None:
            ready.append(free)
        if writes in waiting and writes.native_value is not None:
            ready.append(writes)
        for sensor in ready:
            waiting.remove(sensor)
        if ready:
            async_add_entities(ready)

    add_storage_sensors()
    if waiting:
        entry.async_on_unload(
            entry.runtime_data.coordinator.async_observe_polls(add_storage_sensors)
        )


class HaPaneldStatusSensor(PanelCoordinatorEntity, SensorEntity):
    """Represent the health of one ha-paneld panel.

    Online is the ordinary answer. A panel that holds a session while its
    stored address does not answer polls is connected, and says so, rather
    than being folded into one flat answer that sends a person to look at the
    network when it is the address record that is stale.
    """

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_has_entity_name = True
    _attr_translation_key = "status"

    def __init__(
        self,
        entry_id: str,
        coordinator: HaPaneldDataUpdateCoordinator,
    ) -> None:
        """Initialize the sensor from cached coordinator data."""
        super().__init__(coordinator)
        self._entry_id = entry_id
        self._attr_unique_id = f"{entry_id}_status"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry_id)})

    @property
    def native_value(self) -> str:
        """Return the panel state and surface any known outbound failure."""
        return panel_status(self.coordinator.hass, self.coordinator, self._entry_id)

    @property
    def available(self) -> bool:
        """Keep the restart state visible while the panel is temporarily away."""
        return self.coordinator.available or self.coordinator.restart_notice is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the cached health diagnostics and both halves of availability."""
        availability: dict[str, Any] = {
            "reachable": self.coordinator.reachable,
            "connected": self.coordinator.connected,
        }
        if (notice := self.coordinator.restart_notice) is not None:
            availability.update(
                scope=notice.scope,
                reason=notice.reason,
                expected_back_ms=notice.expected_back_ms,
            )
        snapshot: PanelSnapshot | None = self.coordinator.data
        if snapshot is None:
            return availability
        health = snapshot.health
        webview = snapshot.status.webview if snapshot.status is not None else None
        name, engine = (
            webview.dashboard_engine if webview is not None else ("chromium", None)
        )
        floor = modern_floor(self.coordinator.hass)
        choice = renderer_choice(self.coordinator, self._entry_id)
        return {
            **availability,
            "build": health.build,
            "config_hash": health.config_hash,
            "home_assistant_state": health.ha_state,
            # Whether this panel's WebView gets Home Assistant's modern dashboard build.
            # A bundled engine is named; the system WebView stays a bare version.
            "renderer_engine": engine
            if name == "chromium" or engine is None
            else f"{name} {engine}",
            "modern_floor": floor.minimum(name) if floor is not None else None,
            "renderer_floor": floor.state(engine, name)
            if floor is not None
            else "unknown",
            # The profile's renderers in order of preference, the one Panel
            # Assistant comes to on this panel, and why any before it were passed.
            "renderer_order": list(choice.order) if choice is not None else None,
            "renderer_choice": choice.chosen if choice is not None else None,
            "renderer_blocked_reason": choice.blocked_reason if choice else None,
            "renderer_passed_over": dict(choice.passed_over)
            if choice is not None
            else None,
        }


class PanelAvailableStorageSensor(PanelCoordinatorEntity, SensorEntity):
    """Record panel data-volume headroom and show the sampled breakdown."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_has_entity_name = True
    _attr_translation_key = "panel_available_storage"
    _attr_device_class = SensorDeviceClass.DATA_SIZE
    _attr_native_unit_of_measurement = UnitOfInformation.BYTES
    _attr_state_class = SensorStateClass.MEASUREMENT
    # The recorder keeps only the free-space value; the entity page still shows
    # the whole breakdown.
    _unrecorded_attributes = frozenset(
        {
            "measured_at",
            "baseline_at",
            "health_checked_at",
            *(f"{key}_bytes" for key in STORAGE_CATEGORIES),
            *(
                f"{key}_{suffix}"
                for key in ("available", *STORAGE_CATEGORIES)
                for suffix in ("change_bytes", "baseline_at")
            ),
        }
    )

    def __init__(self, entry: HaPaneldConfigEntry) -> None:
        """Attach the sensor to the existing panel device."""
        super().__init__(entry.runtime_data.coordinator)
        # The state this sensor last wrote, and the free bytes it was rounded from.
        self._written: State | None = None
        self._written_free: int | None = None
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_panel_available_storage"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})

    @property
    def history(self) -> StorageHistory | None:
        """Look up the history for the entry's currently accepted installation."""
        storage = async_get_panel_storage(self.coordinator.hass)
        return (
            storage.get(self._entry.entry_id, self._entry.unique_id)
            if storage
            else None
        )

    @property
    def available(self) -> bool:
        """Keep timestamped historical counters accessible during an outage."""
        return self.history is not None

    @callback
    def _handle_coordinator_update(self) -> None:
        """Write what is worth a history row, and the breakdown once an hour."""
        shown = self.hass.states.get(self.entity_id)
        if shown is None or self._worth_a_row(shown):
            super()._handle_coordinator_update()
            history = self.history
            self._written = self.hass.states.get(self.entity_id)
            self._written_free = history.latest.available_bytes if history else None

    def _worth_a_row(self, shown: State) -> bool:
        """Compare with the state shown, which Home Assistant writes too."""
        attributes = self.extra_state_attributes
        value, history = self.native_value, self.history
        if (
            shown.attributes.get("current_report")
            and not attributes.get("current_report")
            and self._between_sessions(history)
        ):
            return False
        if (
            shown is not self._written
            or older_than(shown.last_updated, DETAIL_REFRESH)
            or (value is None) != (shown.state == STATE_UNKNOWN)
            or any(
                shown.attributes.get(key) != attributes.get(key)
                for key in (
                    "current_report",
                    "total_bytes",
                    "owner_action",
                    "baseline_at",
                )
            )
        ):
            return True
        free = history.latest.available_bytes if history else None
        return (
            value is not None
            and free is not None
            and self._written_free is not None
            and abs(free - self._written_free) >= FREE_SPACE_STEP
        )

    def _between_sessions(self, history: StorageHistory | None) -> bool:
        """Return whether the sample shown only lost the session that carried it.

        A reconnecting panel sends the next one with its next poll, and that poll,
        not the gap before it, is worth a row. With polling switched off none comes.
        """
        data = self.coordinator.data
        return (
            history is not None
            and not self._entry.pref_disable_polling
            and self.coordinator.last_update_success
            and data is not None
            and isinstance(data.status_carrier, str)
            and data.status is not None
            and data.status.storage_usage == history.latest
        )

    @property
    def native_value(self) -> int | None:
        """Record rounded free space while the latest measurement is reported."""
        history = self.history
        if (
            history is None
            or history.latest != self.coordinator.reported_storage_usage
            or (free := history.latest.available_bytes) is None
        ):
            return None
        return round(free / FREE_SPACE_STEP) * FREE_SPACE_STEP

    @property
    def extra_state_attributes(self) -> dict[str, str | bool | int | None]:
        """Expose apparent bytes, unknown counters, and changes from the baseline."""
        history = self.history
        if history is None:
            return {}
        latest = history.latest
        live = latest == self.coordinator.reported_storage_usage
        attributes: dict[str, str | bool | int | None] = {
            "current_report": live,
            "measured_at": storage_timestamp(latest.measured_at_ms),
            "total_bytes": latest.total_bytes,
            **{f"{key}_bytes": value for key, value in latest.categories.items()},
        }
        if not live:
            attributes["last_reported_available_bytes"] = latest.available_bytes
        if changes := history.changes():
            attributes["baseline_at"] = storage_timestamp(
                history.baseline.measured_at_ms
            )
            attributes.update(
                {f"{key}_change_bytes": value for key, value in changes.items()}
            )
            attributes.update(
                {
                    f"{key}_baseline_at": storage_timestamp(
                        history.counter_baselines[key].measured_at_ms
                    )
                    for key, value in changes.items()
                    if value is not None
                }
            )
        snapshot = self.coordinator.data
        if live and snapshot is not None and snapshot.status is not None:
            health = snapshot.status.storage_health
            if health is not None:
                state = health.get("state")
                pressure = health.get("pressure_state", state)
                if checked_at := storage_timestamp(health.get("checked_at")):
                    attributes["health_checked_at"] = checked_at
                if state == "database_failure":
                    attributes["owner_action"] = "database_failure"
                elif pressure in ("warning", "critical"):
                    attributes["owner_action"] = "review_pressure"
        return attributes


class PanelStorageWritesSensor(PanelCoordinatorEntity, SensorEntity):
    """Show how much the panel writes to its flash storage, which wears out."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_has_entity_name = True
    _attr_translation_key = "panel_storage_writes"
    _attr_device_class = SensorDeviceClass.DATA_SIZE
    _attr_native_unit_of_measurement = UnitOfInformation.MEBIBYTES
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, entry: HaPaneldConfigEntry) -> None:
        """Attach the sensor to the existing panel device."""
        super().__init__(entry.runtime_data.coordinator)
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_panel_storage_writes"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})

    @property
    def available(self) -> bool:
        """The last day's figure stands while the panel is away."""
        return True

    @property
    def native_value(self) -> int | None:
        """MiB written over the last day the panel's counts cover."""
        storage = async_get_panel_storage(self.coordinator.hass)
        history = (
            storage.get(self._entry.entry_id, self._entry.unique_id)
            if storage
            else None
        )
        return history.written_last_day if history is not None else None


class PanelAssistantVersionSensor(SensorEntity):
    """Name the Panel Assistant build this panel is connected through.

    A device card has no field for the integration that connects it:
    `sw_version` is the panel's own software and `via_device` names a parent
    device, which Panel Assistant is not. A diagnostic entity on the panel's
    device is where Home Assistant puts such a fact, beside the Update entity
    that shows the app's own build.
    """

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_has_entity_name = True
    _attr_translation_key = "panel_assistant_version"
    _attr_should_poll = False
    _attr_native_value = version_with_build(INTEGRATION_VERSION, INTEGRATION_BUILD)

    def __init__(self, entry_id: str) -> None:
        """Attach to the entry's device, leaving its card to the status sensor."""
        self._attr_unique_id = f"{entry_id}_panel_assistant_version"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry_id)})


class NativeSensor(NativeEntity, SensorEntity):
    """A panel measurement, enum code, time or text, as its descriptor declares."""

    # The observation shown and recorded, which a report with no news leaves alone.
    _held: Observation | None = None

    @property
    def observation(self) -> Observation | None:
        """Return the observation shown, while the panel has a reading at all."""
        return None if super().observation is None else self._held

    @callback
    def handle_observation(self) -> None:
        """Show the reported observation if it says something new."""
        reported, held = super().observation, self._held
        telling = self._attributes - QUIET_ATTRIBUTES.get(self._channel, frozenset())
        if (
            reported is None
            or held is None
            or moved(self._channel, held.value, reported.value)
            or any(
                held.attributes.get(key) != reported.attributes.get(key)
                for key in telling
            )
            or (
                held.attributes != reported.attributes
                and older_than(held.received_at, DETAIL_REFRESH)
            )
        ):
            self._held = reported

    @property
    def device_class(self) -> SensorDeviceClass | None:
        """Return the declared device class; declared options make an enum."""
        descriptor = self.descriptor
        if descriptor["options"] is not None:
            return SensorDeviceClass.ENUM
        return enum_or_none(SensorDeviceClass, descriptor["device_class"])

    @property
    def options(self) -> list[str] | None:
        """Return the enum codes the panel declared."""
        options = self.descriptor["options"]
        return None if options is None else list(options)

    @property
    def state_class(self) -> SensorStateClass | None:
        """Return the declared state class."""
        return enum_or_none(SensorStateClass, self.descriptor["state_class"])

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the declared unit."""
        unit: str | None = self.descriptor["unit"]
        return unit

    @property
    def force_update(self) -> bool:
        """Record a repeated measurement again once its last row is old enough."""
        if (
            not self.descriptor["force_update"]
            or self.observation is None
            or not self.available
        ):
            return False
        last = self.hass.states.get(self.entity_id)
        return last is not None and older_than(last.last_updated, MEASUREMENT_REFRESH)

    @property
    def native_value(self) -> str | int | float | datetime | None:
        """Return the value shown, parsing a declared timestamp."""
        value: Any = self.reported_value
        if value is not None and self.device_class is SensorDeviceClass.TIMESTAMP:
            return dt_util.parse_datetime(value)
        return value  # type: ignore[no-any-return]
