"""Native event entities, dormant unless native entities are turned on."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .native import NativeEntity, async_setup_native_platform
from .runtime import HaPaneldConfigEntry
from .transport_sessions import signal_event


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HaPaneldConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add an event entity for each event channel a panel describes."""
    async_setup_native_platform(
        hass, entry, Platform.EVENT, async_add_entities, NativeEvent
    )


class NativeEvent(NativeEntity, EventEntity):
    """A panel button press or gesture, fired once per event the session counts.

    The wire carries lowercase codes (``keycode_home``). The button entity
    shows the Android key names (``KEYCODE_HOME``) the panel's MQTT button
    entity always used, so automations matching them keep working after the
    move; every other event entity shows the codes as they are (``edge_top``).
    """

    def _shown(self, code: str) -> str:
        return code.upper() if self._channel == "button" else code

    @property
    def event_types(self) -> list[str]:
        """Return the event types the panel declared."""
        return [self._shown(code) for code in self.descriptor["options"] or ()]

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Opt this class's lifecycle override in to in-place renames too."""
        super().async_entity_id_changed(old_entity_id)

    async def async_added_to_hass(self) -> None:
        """Also follow this entry's counted events."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_event(self._entry_id), self._handle_event
            )
        )

    @callback
    def _handle_event(self, channel: str, event_type: str) -> None:
        # The session counts an event only after its full sync, so only an
        # event type the panel did not declare needs refusing here.
        name = self._shown(event_type)
        if channel != self._channel or name not in self.event_types:
            return
        self._trigger_event(name)
        self.async_write_ha_state()
