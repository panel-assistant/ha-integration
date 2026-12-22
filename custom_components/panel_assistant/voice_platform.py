"""Load a panel's Assist satellite while the panel offers voice and has it on."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_platform
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import DOMAIN
from .transport_protocol import CAPABILITY_VOICE, MANAGE_SETTINGS
from .transport_sessions import async_get_sessions, async_manage, signal_session_changed
from .voice import VoiceConfiguration, satellite_unique_id, satellites

# Logged under the voice module's name, which predates this one.
_LOGGER = logging.getLogger(f"{__package__}.voice")


def satellite_known(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Whether this panel has been a satellite before, so its entity is restored."""
    return (
        er.async_get(hass).async_get_entity_id(
            Platform.ASSIST_SATELLITE, DOMAIN, satellite_unique_id(entry.entry_id)
        )
        is not None
    )


async def async_load_voice(
    hass: HomeAssistant, entry: ConfigEntry, platforms: list[Platform]
) -> None:
    """Finish optional voice setup before recording it for unload."""
    previous = set(entity_platform.async_get_platforms(hass, DOMAIN))
    try:
        await hass.config_entries.async_forward_entry_setups(
            entry, [Platform.ASSIST_SATELLITE]
        )
    except Exception:
        _LOGGER.exception("Unable to load the panel's voice platform")
    # Forwarding does not return the platform's setup result. Core records it
    # only after setup and all entity-add tasks finish, including disabled
    # entities that never enter our satellite registry.
    loaded = [
        platform
        for platform in entity_platform.async_get_platforms(hass, DOMAIN)
        if platform not in previous
        and platform.domain == Platform.ASSIST_SATELLITE
        and platform.config_entry is entry
    ]
    if loaded and all(platform._setup_complete for platform in loaded):
        platforms.append(Platform.ASSIST_SATELLITE)
    elif loaded:
        # Core keeps the entity platform even when its setup fails. Remove
        # this attempt so a later hello can retry without half-registration.
        await hass.config_entries.async_forward_entry_unload(
            entry, Platform.ASSIST_SATELLITE
        )


@callback
def async_follow_voice(
    hass: HomeAssistant, entry: ConfigEntry, platforms: list[Platform]
) -> Callable[[], Awaitable[None]]:
    """Load voice when offered, and let unload await its pending setup."""
    task: asyncio.Task[None] | None = None

    @callback
    def _changed() -> None:
        nonlocal task
        if (
            entry.state is not ConfigEntryState.LOADED
            or Platform.ASSIST_SATELLITE in platforms
            or (task is not None and not task.done())
        ):
            return
        session = async_get_sessions(hass).get(entry.entry_id)
        if session is None or CAPABILITY_VOICE not in session.capabilities:
            return
        task = entry.async_create_task(
            hass,
            async_load_voice(hass, entry, platforms),
            f"{DOMAIN}_voice_platform",
            eager_start=False,
        )

    entry.async_on_unload(
        async_dispatcher_connect(hass, signal_session_changed(entry.entry_id), _changed)
    )
    _follow_voice_switch(hass, entry)

    async def _wait() -> None:
        if task is not None:
            await task

    return _wait


@callback
def _follow_voice_switch(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Keep the satellite entity enabled exactly while the panel's voice is on.

    The panel's ``voice_enabled`` setting is the one switch. While it is off,
    the entity is disabled by the integration rather than left unavailable;
    when it comes on, an entity the integration disabled is enabled again. An
    entity disabled by anyone else is never touched. Enabling the entity in
    Home Assistant turns voice on at the panel (maintainer, 2026-10-15).
    """
    registry = er.async_get(hass)
    unique_id = satellite_unique_id(entry.entry_id)

    def _voice() -> VoiceConfiguration | None:
        session = async_get_sessions(hass).get(entry.entry_id)
        if session is None or CAPABILITY_VOICE not in session.capabilities:
            return None
        voice: VoiceConfiguration | None = session.voice
        return voice

    def _entity() -> er.RegistryEntry | None:
        entity_id = registry.async_get_entity_id(
            Platform.ASSIST_SATELLITE, DOMAIN, unique_id
        )
        return None if entity_id is None else registry.async_get(entity_id)

    @callback
    def _sync() -> None:
        voice = _voice()
        entity = _entity()
        if voice is None or entity is None:
            return
        if not voice.enabled and entity.disabled_by is None:
            registry.async_update_entity(
                entity.entity_id, disabled_by=er.RegistryEntryDisabler.INTEGRATION
            )
        elif (
            voice.enabled and entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        ):
            # Core reloads the entry 30 s after an entity is enabled, ending the
            # panel's session; it skips the reload for an entity enabled from
            # CONFIG_ENTRY. Pass through it and add the satellite here instead.
            registry.async_update_entity(
                entity.entity_id, disabled_by=er.RegistryEntryDisabler.CONFIG_ENTRY
            )
            registry.async_update_entity(entity.entity_id, disabled_by=None)
            entry.async_create_task(hass, _add_satellite(), f"{DOMAIN}_voice_satellite")

    async def _add_satellite() -> None:
        from .assist_satellite import PanelAssistSatellite

        # A satellite still registered was disabled moments ago and is leaving.
        if (leaving := satellites(hass).get(entry.entry_id)) is not None:
            await leaving.async_remove()
        if entry.state is not ConfigEntryState.LOADED:
            return  # Unloading meanwhile; setup adds the satellite again.
        for platform in entity_platform.async_get_platforms(hass, DOMAIN):
            if (
                platform.domain == Platform.ASSIST_SATELLITE
                and platform.config_entry is entry
                and entry.entry_id not in satellites(hass)
            ):
                await platform.async_add_entities(
                    [PanelAssistSatellite(entry.entry_id)]
                )

    async def _turn_voice_on() -> None:
        session = async_get_sessions(hass).get(entry.entry_id)
        try:
            if session is None:
                raise HomeAssistantError("the panel is not connected")
            await async_manage(
                hass, session, MANAGE_SETTINGS, settings={"voice_enabled": "true"}
            )
        except HomeAssistantError as err:
            # An older panel refuses the setting; its satellite is disabled again.
            # On success the panel's next voice configuration settles it.
            _LOGGER.warning(
                "%s: the Assist entity was enabled, but the panel did not turn "
                "voice on: %s",
                entry.title,
                err,
            )
            _sync()

    @callback
    def _session_changed() -> None:
        # After the dispatch, so a satellite removed by being disabled is not
        # handed the same session change on its way out.
        hass.loop.call_soon(_sync)

    @callback
    def _registry_updated(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        data = event.data
        entity = _entity()
        if entity is None or data["entity_id"] != entity.entity_id:
            return
        if data["action"] == "create":
            # A new satellite starts enabled; disable it at once if voice is off.
            _sync()
            return
        if (
            data["action"] != "update"
            or data["changes"].get("disabled_by")
            is not er.RegistryEntryDisabler.INTEGRATION
            or entity.disabled_by is not None
        ):
            return
        voice = _voice()
        if voice is None:
            _LOGGER.warning(
                "%s: the Assist entity was enabled while the panel is not "
                "connected; turn voice on at the panel",
                entry.title,
            )
        elif not voice.enabled:
            entry.async_create_task(hass, _turn_voice_on(), f"{DOMAIN}_voice_on")

    entry.async_on_unload(
        async_dispatcher_connect(
            hass, signal_session_changed(entry.entry_id), _session_changed
        )
    )
    entry.async_on_unload(
        hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _registry_updated)
    )
