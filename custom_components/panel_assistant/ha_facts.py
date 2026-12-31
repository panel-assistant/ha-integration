"""The Home Assistant facts Panel Assistant tells each panel.

A panel used to read its device and Area, the area list, the site and the
Assist pipelines from Home Assistant itself, and found the other panels for
its header switcher by browsing mDNS every minute. The accepted hello now
carries them as ``ha``, the other panels as its ``panels`` roster, and a
session that grants management is sent a section again whenever its value
changes (for the roster: a panel joining, leaving, moving or renamed): a
changed ``area`` as ``ha_area.refresh`` (which an older panel answers by
reading its Area again, as before), anything else as ``ha_facts.update``.
An Area chosen on the panel comes back as ``panel_assistant/area``, which moves
that panel's own device.
Each session remembers what was delivered so failed pushes can be retried
on the next trigger.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any, Final

import voluptuous as vol
from homeassistant.auth.models import User
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import websocket_command
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, EVENT_CORE_CONFIG_UPDATE
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .assist_pipelines import async_get_pipelines
from .client import PanelAddress, normalize_address
from .client_errors import InvalidAddressError
from .const import (
    CONF_RELAY_LABELS,
    DOMAIN,
    MAX_RELAY_LABEL_LENGTH,
    MAX_RELAY_LABELS,
)
from .device import async_settle_install_area
from .shared_settings import MAX_PIPELINE_ID
from .transport_protocol import (
    AREA_SCHEMA,
    ERR_INVALID_VALUE,
    ERR_SESSION_UNKNOWN,
    FEATURE_HA_FACTS_PANELS,
    MANAGE_HA_AREA_REFRESH,
    MANAGE_HA_FACTS_UPDATE,
    MAX_STRING_LENGTH,
)
from .transport_sessions import (
    SIDEBAR_SESSION,
    SIGNAL_SIDEBAR,
    PanelSession,
    async_get_sessions,
    async_manage,
    session_manages,
)
from .wire_values import normalize_interface_address

_LOGGER = logging.getLogger(__name__)

DATA_HA_FACTS: Final = "ha_facts"
MAX_AREAS: Final = 256
MAX_PIPELINES: Final = 64
MAX_PANELS: Final = 64
MAX_PANEL_ADDRESSES: Final = 16
_UNKNOWN_COMMAND: Final = "unknown_command"
# The section each op carries; every other section goes as ``ha_facts.update``.
_AREA: Final = "area"
_PANELS: Final = "panels"
_RELAY_LABELS: Final = "relay_labels"


def session_relay_count(session: PanelSession | None) -> int:
    """Return the highest 1-based relay index a session describes, or 0."""
    if session is None:
        return 0
    highest = 0
    for descriptor in session.descriptors.values():
        if descriptor.get("family") != "relay":
            continue
        index = descriptor.get("index")
        if (
            isinstance(index, int)
            and not isinstance(index, bool)
            and 1 <= index <= MAX_RELAY_LABELS
            and index > highest
        ):
            highest = index
    return highest


def relay_labels_from_options(options: Any) -> dict[str, str]:
    """Return normalized 1-based relay labels from an entry's options mapping."""
    if not isinstance(options, Mapping):
        return {}
    raw = options.get(CONF_RELAY_LABELS)
    if not isinstance(raw, Mapping):
        return {}
    labels: dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        if not key.isdigit():
            continue
        index = int(key)
        if not (1 <= index <= MAX_RELAY_LABELS) or str(index) != key:
            continue
        cleaned = value.strip()
        if cleaned and len(cleaned) <= MAX_RELAY_LABEL_LENGTH:
            labels[key] = cleaned
    return labels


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
    from homeassistant.components.assist_pipeline import PipelineNotFound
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
        if len(pipeline.id) <= MAX_PIPELINE_ID
        and _fits(pipeline.name, pipeline.tts_language)
    ][:MAX_PIPELINES]
    return {
        "preferred_pipeline": preferred if _fits(preferred) else None,
        "pipelines": rows,
    }


def _panel_endpoint(
    entry: ConfigEntry, session: PanelSession
) -> tuple[list[str], int | None]:
    """Keep each switcher address paired with the port reachable at that address."""
    stated = list(session.addresses)
    listener = session.http_port
    try:
        stored = normalize_address(entry.data[CONF_ADDRESS])
    except InvalidAddressError, KeyError:
        return stated, listener
    runtime = getattr(entry, "runtime_data", None)
    rejected = (
        runtime.coordinator.rejected_endpoints(stored, session.did)
        if runtime is not None
        else ()
    )
    if rejected and listener is not None:
        stated = [
            address
            for address in stated
            if PanelAddress(address, listener) not in rejected
        ]

    try:
        host = normalize_interface_address(stored.host)
    except ValueError:
        host = None
    if host is None or (rejected and PanelAddress(host, stored.port) in rejected):
        # A hostname or a local tunnel can supply a port for an addressless
        # self row. Other rows use a complete reported endpoint.
        if not stated and listener is None:
            return [], stored.port
        return stated, listener

    if not stated or listener is None:
        return [host], stored.port

    # A different interface or port in the hello can sit behind a working
    # forward. The switcher selects the first IPv4 and uses the row's only port.
    if ":" not in host and (host not in stated or stored.port != listener):
        return [host], stored.port
    if stored.port != listener:
        if host in stated and all(":" in address for address in stated):
            return [host], stored.port
        return stated, listener

    if host in stated:
        return [host, *(address for address in stated if address != host)], listener
    return [*stated, host], listener


def _panel(
    hass: HomeAssistant, entry: ConfigEntry, session: PanelSession, own: bool
) -> dict[str, Any] | None:
    """One panel of the roster, or None when another panel cannot be reached."""
    addresses, port = _panel_endpoint(entry, session)
    row: dict[str, Any] = {
        "id": session.did or entry.entry_id,
        "addresses": addresses[:MAX_PANEL_ADDRESSES],
        "port": port,
        "self": own,
    }
    if own:
        # The panel names itself: its own name is its setting, sent as one, so
        # its rename is not a roster change for it.
        return row
    if not addresses or port is None:
        return None
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    name = (device.name_by_user or device.name) if device is not None else None
    name = name or entry.title
    if not _fits(name):
        return None
    row["name"] = name
    return row


def _panels(hass: HomeAssistant, recipient: PanelSession) -> list[dict[str, Any]]:
    """Every panel with a session, the recipient flagged as itself and unnamed.

    A panel whose session just ended stays while it is held for its return
    (``rendered``), so a reconnect is not seen as a leave and a join. The
    recipient's own hello is answered before its session is installed, so it
    is added from the session itself.
    """
    sessions = async_get_sessions(hass)
    rows: list[dict[str, Any]] = []
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        own = entry.entry_id == recipient.entry_id
        session = recipient if own else sessions.rendered(entry.entry_id)
        if session is not None and (row := _panel(hass, entry, session, own)):
            rows.append(row)
    # In a fixed order, so only a real change differs from what was sent; the
    # panel's switcher sorts by name itself. Its own row is always kept.
    rows.sort(key=lambda row: (not row["self"], row["id"]))
    return rows[:MAX_PANELS]


def _supports_roster(session: PanelSession) -> bool:
    # The panel says so in its hello; version names and build numbers do not.
    return FEATURE_HA_FACTS_PANELS in session.features


@callback
def async_build_ha_facts(
    hass: HomeAssistant, session: PanelSession, user: User
) -> dict[str, Any]:
    """Return the facts a panel is told, each section left out when unknown."""
    entry_id = session.entry_id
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
    if _supports_roster(session):
        facts[_PANELS] = _panels(hass, session)
    entry = hass.config_entries.async_get_entry(entry_id)
    labels = relay_labels_from_options(entry.options) if entry is not None else {}
    if labels or session_relay_count(session) > 0 or session.ha_facts_relay_labels_sent:
        facts[_RELAY_LABELS] = labels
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
        facts = async_build_ha_facts(self._hass, session, user)
        if _RELAY_LABELS in facts:
            session.ha_facts_relay_labels_sent = True
        session.ha_facts_sent = dict(facts)
        return facts

    @callback
    def refresh(self, session: PanelSession | None) -> None:
        """Send a managing session each section whose value changed."""
        # While Home Assistant stops, every session ends in turn, and each
        # panel's device shows it gone: telling the others would leave each
        # panel keeping a shrinking last roster.
        if not session_manages(session) or self._hass.is_stopping:
            return
        assert session is not None
        if async_get_sessions(self._hass).get(session.entry_id) is not session:
            return
        facts = async_build_ha_facts(self._hass, session, session.connection.user)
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
                if (
                    self._hass.is_stopping
                    or async_get_sessions(self._hass).get(session.entry_id)
                    is not session
                ):
                    return
                facts = async_build_ha_facts(
                    self._hass, session, session.connection.user
                )
                if not (changed := _changed(session, facts, area)):
                    return
                if _RELAY_LABELS in changed:
                    session.ha_facts_relay_labels_sent = True
                session.ha_facts_sent.update(changed)
                try:
                    await async_manage(self._hass, session, op, args={"ha": changed})
                except HomeAssistantError as err:
                    if err.translation_key == _UNKNOWN_COMMAND and (
                        area or not _supports_roster(session)
                    ):
                        # An older panel: it keeps its own reads. The Area
                        # request is still sent on a real change, never again
                        # for the same value; the facts update never again.
                        if not area:
                            session.ha_facts_update_disabled = True
                    else:
                        # Retry on the next trigger.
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
    def attach(self, entry: ConfigEntry) -> Callable[[], None]:
        """Follow the facts for one entry; the first attach starts the listeners."""
        address = entry.data.get(CONF_ADDRESS)
        labels = relay_labels_from_options(entry.options)

        async def entry_changed(_hass: HomeAssistant, updated: ConfigEntry) -> None:
            nonlocal address, labels
            if (current_address := updated.data.get(CONF_ADDRESS)) != address:
                address = current_address
                self.refresh_all()
            if (current_labels := relay_labels_from_options(updated.options)) != labels:
                labels = current_labels
                self.refresh(async_get_sessions(self._hass).get(updated.entry_id))

        unsubscribe_address = entry.add_update_listener(entry_changed)
        if not self._entries:
            bus = self._hass.bus
            self._unsubscribe = [
                bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, self._device),
                bus.async_listen(ar.EVENT_AREA_REGISTRY_UPDATED, self._everyone),
                bus.async_listen(EVENT_CORE_CONFIG_UPDATE, self._everyone),
                # A panel joining, leaving or returning changes every roster.
                async_dispatcher_connect(self._hass, SIGNAL_SIDEBAR, self._session),
            ]
        self._entries.add(entry.entry_id)

        @callback
        def detach() -> None:
            unsubscribe_address()
            self._entries.discard(entry.entry_id)
            if not self._entries:
                for unsubscribe in self._unsubscribe:
                    unsubscribe()
                self._unsubscribe = []

        return detach

    @callback
    def _everyone(self, _event: Event[Any]) -> None:
        self.refresh_all()

    @callback
    def _session(self, _entry_id: str | None, topic: str) -> None:
        if topic == SIDEBAR_SESSION:
            self.refresh_all()

    @callback
    def _device(self, event: Event[dr.EventDeviceRegistryUpdatedData]) -> None:
        # Created, restored (an update), moved or renamed: the diff against
        # what each session was sent decides whether anything goes, so an
        # update that changes neither the device id, its Area nor its name
        # sends nothing. A panel's name is in every panel's roster.
        if event.data["action"] not in ("create", "update"):
            return
        device = dr.async_get(self._hass).async_get(event.data["device_id"])
        if device is None:
            return
        if any(
            domain == DOMAIN and entry_id in self._entries
            for domain, entry_id in device.identifiers
        ):
            self.refresh_all()


@callback
def async_get_ha_facts(hass: HomeAssistant) -> HaFacts:
    """Return the installation's facts follower, creating it on first use."""
    domain_data: dict[str, Any] = hass.data.setdefault(DOMAIN, {})
    facts: HaFacts | None = domain_data.get(DATA_HA_FACTS)
    if facts is None:
        facts = domain_data[DATA_HA_FACTS] = HaFacts(hass)
    return facts


@callback
@websocket_command(vol.All(AREA_SCHEMA))
def ws_area(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Move the asking panel's own device to an Area that exists, or to none.

    The device is the session's, never one the message names. No administrator
    account is needed: a panel's own account usually is not one. The panel
    learns the result as it learns any other move, by ``ha_area.refresh``.
    """
    session = async_get_sessions(hass).for_request(msg["session"], connection)
    if session is None:
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return
    registry = dr.async_get(hass)
    device = registry.async_get_device_by_identifier(
        (DOMAIN, session.entry_id), session.entry_id
    )
    area_id = msg["area_id"]
    if device is None or (
        area_id is not None and ar.async_get(hass).async_get_area(area_id) is None
    ):
        connection.send_error(msg["id"], ERR_INVALID_VALUE, "No such device or area.")
        return
    # Choosing none is an answer too: the install default must not fill it in.
    if (entry := hass.config_entries.async_get_entry(session.entry_id)) is not None:
        async_settle_install_area(hass, entry)
    registry.async_update_device(device.id, area_id=area_id)
    connection.send_result(msg["id"])
