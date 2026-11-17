"""The Home Assistant facts Panel Assistant tells each panel.

A panel used to read its device and Area, the area list, the site and the
Assist pipelines from Home Assistant itself. The accepted hello now carries
them as ``ha``, and a session that grants management is sent a section again
whenever its value changes: a changed ``area`` as ``ha_area.refresh`` (which an
older panel answers by reading its Area again, as before), anything else as
``ha_facts.update``. Each session remembers what it was last sent, so an
unchanged section is never sent twice.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Final

from homeassistant.auth.models import User
from homeassistant.const import EVENT_CORE_CONFIG_UPDATE
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN
from .transport_protocol import (
    MANAGE_HA_AREA_REFRESH,
    MANAGE_HA_FACTS_UPDATE,
    MAX_STRING_LENGTH,
)
from .transport_sessions import (
    PanelSession,
    async_get_sessions,
    async_manage,
    session_manages,
)

_LOGGER = logging.getLogger(__name__)

DATA_HA_FACTS: Final = "ha_facts"
MAX_AREAS: Final = 256
MAX_PIPELINES: Final = 64
_UNKNOWN_COMMAND: Final = "unknown_command"
# The section each op carries; every other section goes as ``ha_facts.update``.
_AREA: Final = "area"


def _fits(*values: str | None) -> bool:
    return all(value is None or len(value) <= MAX_STRING_LENGTH for value in values)


def _area(
    hass: HomeAssistant, device: dr.DeviceEntry | None, user: User
) -> dict[str, Any]:
    areas = ar.async_get(hass)
    own = areas.async_get_area(device.area_id) if device and device.area_id else None
    if own is not None and not _fits(own.id, own.name):
        own = None
    rows = [
        {"area_id": area.id, "name": area.name, "icon": area.icon}
        for area in areas.async_list_areas()
        if _fits(area.id, area.name, area.icon)
    ][:MAX_AREAS]
    return {
        "id": own.id if own else None,
        "name": own.name if own else None,
        "admin": user.is_admin,
        "areas": rows,
    }


def _site(hass: HomeAssistant) -> dict[str, Any] | None:
    config = hass.config
    if not _fits(config.time_zone):
        return None
    return {
        "latitude": round(config.latitude, 2),
        "longitude": round(config.longitude, 2),
        "elevation": config.elevation,
        "time_zone": config.time_zone,
    }


def _pipelines(hass: HomeAssistant) -> dict[str, Any] | None:
    if "assist_pipeline" not in hass.config.components:
        return None
    from homeassistant.components.assist_pipeline import (
        PipelineNotFound,
        async_get_pipelines,
    )
    from homeassistant.components.assist_pipeline.pipeline import (
        async_get_pipeline,
    )

    try:
        preferred: str | None = async_get_pipeline(hass).id
    except PipelineNotFound:
        preferred = None
    rows = [
        {
            "id": pipeline.id,
            "name": pipeline.name,
            "tts_language": pipeline.tts_language,
        }
        for pipeline in async_get_pipelines(hass)
        if _fits(pipeline.id, pipeline.name, pipeline.tts_language)
    ][:MAX_PIPELINES]
    return {
        "preferred_pipeline": preferred if _fits(preferred) else None,
        "pipelines": rows,
    }


@callback
def async_build_ha_facts(
    hass: HomeAssistant, entry_id: str, user: User
) -> dict[str, Any]:
    """Return the facts a panel is told, each section left out when unknown."""
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry_id), entry_id
    )
    facts: dict[str, Any] = {}
    if device is not None:
        facts["device_id"] = device.id
    facts[_AREA] = _area(hass, device, user)
    if (site := _site(hass)) is not None:
        facts["site"] = site
    if (pipelines := _pipelines(hass)) is not None:
        facts["pipelines"] = pipelines
    return facts


def _changed(
    session: PanelSession, facts: dict[str, Any], area: bool
) -> dict[str, Any]:
    """The sections one op would send, forgetting those no longer stated."""
    for name in tuple(session.ha_facts_sent):
        if name not in facts:
            del session.ha_facts_sent[name]
    return {
        name: value
        for name, value in facts.items()
        if (name == _AREA) is area and session.ha_facts_sent.get(name) != value
    }


class HaFacts:
    """Follows what the facts come from and pushes each change to its panels."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize with no entries attached and no listeners."""
        self._hass = hass
        self._entries: set[str] = set()
        self._unsubscribe: list[CALLBACK_TYPE] = []

    @callback
    def hello(self, session: PanelSession, user: User) -> dict[str, Any]:
        """Return the facts for an accepted hello and remember them as sent."""
        facts = async_build_ha_facts(self._hass, session.entry_id, user)
        session.ha_facts_sent = dict(facts)
        return facts

    @callback
    def refresh(self, session: PanelSession | None) -> None:
        """Send a managing session each section whose value changed."""
        if not session_manages(session):
            return
        assert session is not None
        if async_get_sessions(self._hass).get(session.entry_id) is not session:
            return
        facts = async_build_ha_facts(
            self._hass, session.entry_id, session.connection.user
        )
        for op, area in (
            (MANAGE_HA_AREA_REFRESH, True),
            (MANAGE_HA_FACTS_UPDATE, False),
        ):
            if (
                op in session.ha_facts_in_flight
                or (not area and session.ha_facts_update_disabled)
                or not _changed(session, facts, area)
            ):
                continue
            session.ha_facts_in_flight.add(op)
            self._hass.async_create_background_task(
                self._async_send(session, op, area),
                f"{DOMAIN} {op} {session.entry_id}",
                eager_start=False,
            )

    async def _async_send(self, session: PanelSession, op: str, area: bool) -> None:
        """Send one op's changed sections until nothing new is left to send."""
        try:
            while area or not session.ha_facts_update_disabled:
                if async_get_sessions(self._hass).get(session.entry_id) is not session:
                    return
                facts = async_build_ha_facts(
                    self._hass, session.entry_id, session.connection.user
                )
                if not (changed := _changed(session, facts, area)):
                    return
                session.ha_facts_sent.update(changed)
                try:
                    await async_manage(self._hass, session, op, args={"ha": changed})
                except HomeAssistantError as err:
                    if err.translation_key == _UNKNOWN_COMMAND:
                        # An older panel: it keeps its own reads. The Area
                        # request is still sent on a real change, never again
                        # for the same value; the facts update never again.
                        if not area:
                            session.ha_facts_update_disabled = True
                    else:
                        # Sent again at the next trigger, never within this one.
                        for name in changed:
                            session.ha_facts_sent.pop(name, None)
                    _LOGGER.debug(
                        "%s: the panel did not take %s: %s", session.entry_id, op, err
                    )
                    return
        finally:
            session.ha_facts_in_flight.discard(op)

    @callback
    def refresh_all(self) -> None:
        """Send every attached entry's managing session what changed."""
        sessions = async_get_sessions(self._hass)
        for entry_id in self._entries:
            self.refresh(sessions.get(entry_id))

    @callback
    def attach(self, entry_id: str) -> Callable[[], None]:
        """Follow the facts for one entry; the first attach starts the listeners."""
        if not self._entries:
            bus = self._hass.bus
            self._unsubscribe = [
                bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, self._device),
                bus.async_listen(ar.EVENT_AREA_REGISTRY_UPDATED, self._everyone),
                bus.async_listen(EVENT_CORE_CONFIG_UPDATE, self._everyone),
            ]
        self._entries.add(entry_id)

        @callback
        def detach() -> None:
            self._entries.discard(entry_id)
            if not self._entries:
                for unsubscribe in self._unsubscribe:
                    unsubscribe()
                self._unsubscribe = []

        return detach

    @callback
    def _everyone(self, _event: Event[Any]) -> None:
        self.refresh_all()

    @callback
    def _device(self, event: Event[dr.EventDeviceRegistryUpdatedData]) -> None:
        # Created, restored (an update) or moved: the diff against what the
        # session was sent decides whether anything goes, so an update that
        # changes neither the device id nor its Area sends nothing.
        if event.data["action"] not in ("create", "update"):
            return
        device = dr.async_get(self._hass).async_get(event.data["device_id"])
        if device is None:
            return
        sessions = async_get_sessions(self._hass)
        for domain, entry_id in device.identifiers:
            if domain == DOMAIN and entry_id in self._entries:
                self.refresh(sessions.get(entry_id))


@callback
def async_get_ha_facts(hass: HomeAssistant) -> HaFacts:
    """Return the installation's facts follower, creating it on first use."""
    domain_data: dict[str, Any] = hass.data.setdefault(DOMAIN, {})
    facts: HaFacts | None = domain_data.get(DATA_HA_FACTS)
    if facts is None:
        facts = domain_data[DATA_HA_FACTS] = HaFacts(hass)
    return facts
