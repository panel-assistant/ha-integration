"""Diagnostic sensor for ha-paneld, and native sensors when turned on."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, Platform, UnitOfInformation
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import HaPaneldConfigEntry
from .build import INTEGRATION_BUILD
from .const import DOMAIN, INTEGRATION_VERSION
from .coordinator import (
    HaPaneldDataUpdateCoordinator,
    PanelCoordinatorEntity,
    PanelSnapshot,
)
from .device import version_with_build
from .frontend_floor import modern_floor
from .native import NativeEntity, async_setup_native_platform, enum_or_none
from .panel_status import panel_status
from .panel_storage import (
    STORAGE_CATEGORIES,
    StorageHistory,
    async_get_panel_storage,
    storage_timestamp,
)
from .renderer_order import choose_renderer, resolve_renderers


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

    sensor = PanelAvailableStorageSensor(entry)
    added = False

    @callback
    def add_storage_sensor() -> None:
        nonlocal added
        if not added and sensor.history is not None:
            added = True
            async_add_entities([sensor])

    add_storage_sensor()
    if not added:
        entry.async_on_unload(
            entry.runtime_data.coordinator.async_observe_polls(add_storage_sensor)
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
        choice = (
            choose_renderer(
                resolve_renderers(
                    self.coordinator.hass, self._entry_id, webview.profile_id
                ),
                webview,
            )
            if webview is not None
            else None
        )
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
    # The breakdown moves with every sample's time; the recorder keeps only the
    # free-space value, and the entity page still shows the whole breakdown.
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

    @property
    def native_value(self) -> int | None:
        """Record free space only while the latest measurement is being reported."""
        history = self.history
        if history is None or history.latest != self.coordinator.reported_storage_usage:
            return None
        return history.latest.available_bytes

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
        """Record every periodic report of a measurement that declares it."""
        force: bool = self.descriptor["force_update"]
        return force

    @property
    def native_value(self) -> str | int | float | datetime | None:
        """Return the reported value, parsing a declared timestamp."""
        value: Any = self.reported_value
        if value is not None and self.device_class is SensorDeviceClass.TIMESTAMP:
            return dt_util.parse_datetime(value)
        return value  # type: ignore[no-any-return]
