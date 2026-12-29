"""Native entities rendered from a panel's transport session.

Every entity's shape comes from the descriptor the panel sent in ``hello``: its
platform, translation key, category, default enablement, device class, unit
and options. Its unique ID is ``<did>_<unique_suffix>``. Entities are added
when a session describes them and never removed when a later session does
not: a channel that disappears only becomes unavailable.
The one exception is a hello that lists a channel as unsupported, the panel's
explicit statement that it cannot serve it: that channel's native entity is
removed (see ``async_remove_unsupported_channels``), and a later session that
describes the channel again adds it anew. Existing reboot and reload entries
are preserved, since a temporary helper or root loss must not erase their
registry identity or customisation. A channel another entity already shows
renders none of its own (see ``shown_elsewhere``), and the hello removes the
entity an earlier version rendered for it.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from enum import StrEnum
from typing import Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .contract import catalogue_entry
from .transport_protocol import STATE_KNOWN, STATE_UNKNOWN
from .transport_sessions import (
    Observation,
    PanelSession,
    async_get_sessions,
    async_send_command,
    session_available,
    signal_native_removed,
    signal_observations,
    signal_session_changed,
)

# The YAML key that once turned native entities on or off; still accepted, and
# ignored.
CONF_NATIVE_ENTITIES: Final = "native_entities"

# Platforms only native entities use. Sensor and update are set up for the
# status sensor and the ha-paneld update entity too.
NATIVE_ONLY_PLATFORMS: Final = (
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.EVENT,
    Platform.LIGHT,
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SWITCH,
    Platform.TEXT,
)

# Channels no native entity renders. The ha-paneld update already has its one
# entity, keyed by config entry, so its channel adds no second one. Older panels
# also describe a Companion app update, which Home Assistant cannot install.
NOT_RENDERED: Final = frozenset({"update_companion", "update_paneld"})

# A channel whose own entity is redundant while the channel named for it is
# described: the media player shows and sets the volume through the volume
# channel, so a panel with a speaker has no separate volume number.
SHOWN_BY: Final = {"volume": "media"}

# Platforms whose channels are never reported, only described.
_UNREPORTED: Final = frozenset({Platform.BUTTON, Platform.EVENT})
# Platforms shown as unknown, with the panel's reason, while there is no reading.
_NO_READING: Final = frozenset({Platform.SENSOR, Platform.BINARY_SENSOR})
# The attribute naming that reason; every sensor and binary sensor translates it.
UNKNOWN_REASON: Final = "unknown_reason"


def native_unique_id(did: str, unique_suffix: str) -> str:
    """Return a native entity's unique ID."""
    return f"{did}_{unique_suffix}"


def shown_elsewhere(
    channel: str, descriptors: Mapping[str, Any], unknown: Collection[str]
) -> bool:
    """Return whether another described channel's entity already shows this one."""
    owner = SHOWN_BY.get(channel)
    return owner is not None and owner in descriptors and owner not in unknown


def enum_or_none[E: StrEnum](enum: type[E], value: str | None) -> E | None:
    """Return a Home Assistant enum member for a code, or None if it has none."""
    if value is None:
        return None
    try:
        return enum(value)
    except ValueError:
        return None


class NativeEntity(Entity):
    """One channel of one panel, as its latest session describes it."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self, entry_id: str, session: PanelSession, descriptor: Mapping[str, Any]
    ) -> None:
        """Take the entity's registry shape from the descriptor."""
        self._entry_id = entry_id
        self._did = session.did
        self._channel: str = descriptor["channel"]
        self._descriptor = descriptor
        self._attr_unique_id = native_unique_id(
            session.did, descriptor["unique_suffix"]
        )
        self._attr_translation_key = descriptor["translation_key"]
        if descriptor["index"] is not None:
            self._attr_translation_placeholders = {"index": str(descriptor["index"])}
        self._attr_entity_category = enum_or_none(
            EntityCategory, descriptor["entity_category"]
        )
        self._attr_entity_registry_enabled_default = descriptor["enabled_default"]
        # The entry's own device, which its status sensor already describes.
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry_id)})
        entry = catalogue_entry(descriptor)
        # Only attributes the catalogue names are shown: they have English
        # names, and a panel cannot overwrite Home Assistant's own attributes.
        self._attributes = frozenset(() if entry is None else entry["attributes"])

    @property
    def session(self) -> PanelSession | None:
        """Return the live session, only while it describes this very entity.

        Commands go to this session. A session for another panel identity on
        the same entry, or one that describes the channel in a shape the
        catalogue does not know, does not render into this entity.
        """
        return self._describing(async_get_sessions(self.hass).get(self._entry_id))

    @property
    def shown(self) -> PanelSession | None:
        """Return the session whose reports this entity shows.

        The live session once it is synced; while the panel reconnects, its
        last synced session for a bounded grace (``TransportSessions.rendered``).
        """
        return self._describing(async_get_sessions(self.hass).rendered(self._entry_id))

    def _describing(self, session: PanelSession | None) -> PanelSession | None:
        if (
            session is None
            or session.did != self._did
            or self._channel not in session.descriptors
            or self._channel in session.unknown_channels
        ):
            return None
        return session

    @property
    def descriptor(self) -> Mapping[str, Any]:
        """Return the shown session's descriptor, else the last one seen."""
        session = self.shown
        return (
            self._descriptor if session is None else session.descriptors[self._channel]
        )

    @property
    def observation(self) -> Observation | None:
        """Return the shown session's latest known observation of this channel."""
        session = self.shown
        if session is None:
            return None
        observation = session.observations.get(self._channel)
        if observation is None or observation.state != STATE_KNOWN:
            return None
        return observation

    @property
    def no_reading_reason(self) -> str | None:
        """Return why the panel has no reading for this sensor, or None."""
        session = self.shown
        if session is None or self.platform_name not in _NO_READING:
            return None
        observation = session.observations.get(self._channel)
        if observation is None or observation.state != STATE_UNKNOWN:
            return None
        return observation.reason

    @property
    def reported_value(self) -> Any:
        """Return the latest known value, or None."""
        observation = self.observation
        return None if observation is None else observation.value

    @property
    def available(self) -> bool:
        """Available while a synced session describes and reports the channel."""
        if self.shown is None or not session_available(self.hass, self._entry_id):
            return False
        return (
            self.platform_name in _UNREPORTED
            or self.observation is not None
            or self.no_reading_reason is not None
        )

    @property
    def platform_name(self) -> str:
        """Return the entity platform the descriptor declared."""
        platform: str = self._descriptor["platform"]
        return platform

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the reported attributes, whose keys are translation codes."""
        if (reason := self.no_reading_reason) is not None:
            return {UNKNOWN_REASON: reason}
        observation = self.observation
        if observation is None:
            return None
        shown = {
            key: value
            for key, value in observation.attributes.items()
            if key in self._attributes
        }
        return shown or None

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Keep entry-keyed subscriptions attached when only the entity ID changes."""
        # Core before 2026.11 has no hook and still removes/re-adds on rename.
        if changed := getattr(super(), "async_entity_id_changed", None):
            changed(old_entity_id)

    async def async_added_to_hass(self) -> None:
        """Follow the session and this channel's reports."""
        await super().async_added_to_hass()
        self.handle_observation()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_session_changed(self._entry_id), self._refresh
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_observations(self._entry_id), self._observed
            )
        )

    @callback
    def _refresh(self) -> None:
        if (session := self.shown) is not None:
            self._descriptor = session.descriptors[self._channel]
        self.handle_observation()
        self.async_write_ha_state()

    @callback
    def _observed(self, channels: frozenset[str]) -> None:
        if self._channel in channels:
            self.handle_observation()
            self.async_write_ha_state()

    @callback
    def handle_observation(self) -> None:
        """React to the observation now shown before the state is written."""

    async def async_command(self, value: Any) -> None:
        """Send this channel's command to the panel and wait for its outcome."""
        await async_send_command(self.hass, self.session, self._channel, value)


type NativeFactory = Callable[[str, PanelSession, Mapping[str, Any]], Entity | None]


@callback
def async_setup_native_platform(
    hass: HomeAssistant,
    entry: ConfigEntry,
    platform: Platform,
    async_add_entities: AddConfigEntryEntitiesCallback,
    factory: NativeFactory,
) -> None:
    """Add an entity for each channel of this platform a session describes."""
    added: set[str] = set()

    @callback
    def _add_described() -> None:
        session = async_get_sessions(hass).get(entry.entry_id)
        if session is None:
            return
        new: list[Entity] = []
        for channel, descriptor in session.descriptors.items():
            if (
                descriptor["platform"] != platform
                or channel in session.unknown_channels
                or channel in NOT_RENDERED
                or shown_elsewhere(
                    channel, session.descriptors, session.unknown_channels
                )
            ):
                continue
            unique_id = native_unique_id(session.did, descriptor["unique_suffix"])
            if unique_id in added:
                continue
            if (entity := factory(entry.entry_id, session, descriptor)) is not None:
                added.add(unique_id)
                new.append(entity)
        if new:
            async_add_entities(new)

    @callback
    def _forget_removed(unique_ids: frozenset[str]) -> None:
        added.difference_update(unique_ids)

    entry.async_on_unload(
        async_dispatcher_connect(
            hass, signal_native_removed(entry.entry_id), _forget_removed
        )
    )
    entry.async_on_unload(
        async_dispatcher_connect(
            hass, signal_session_changed(entry.entry_id), _add_described
        )
    )
    _add_described()
