"""Panels as Home Assistant remote Bluetooth scanners (protocol section 27).

A panel whose owner turned on its ``bluetooth_proxy`` switch sends the
advertisements it hears in ``report_ble`` batches on its session. Each entry
gets one remote scanner, registered on its first accepted batch; the
``bluetooth`` component is set up only then, so a fleet without the switch on
never loads it (its requirements are still installed with Panel Assistant's,
as for every after-dependency).

The scanner outlives sessions: a reconnect feeds the same one, and the
scanner's own watchdog marks it idle in the gap. Turning the switch off and
removing the panel remove it from Home Assistant; unloading the entry only
unregisters it, so its remote-adapter entry survives a restart.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component

from .const import DOMAIN

if TYPE_CHECKING:
    from .transport_sessions import PanelSession

_LOGGER = logging.getLogger(__name__)

CHANNEL: Final = "bluetooth_proxy"
BLUETOOTH_VERSION: Final = 1
DATA_BLUETOOTH_PROXIES: Final = f"{DOMAIN}_bluetooth_proxies"
# What ``BluetoothAdapter.getAddress()`` returns to an ordinary app: never real.
_HIDDEN_ADDRESS: Final = "02:00:00:00:00:00"
# bluetooth's CONF_SOURCE_CONFIG_ENTRY_ID, spelled here so a hello never
# imports the bluetooth package before a panel turns its proxy on.
_CONF_SOURCE_CONFIG_ENTRY_ID: Final = "source_config_entry_id"


def derived_source(did: str) -> str:
    """Return the stable, locally administered source for a panel identity."""
    digest = bytearray(
        hashlib.sha256(f"panel_assistant_bluetooth:{did}".encode()).digest()[:6]
    )
    digest[0] = (digest[0] | 0x02) & 0xFE
    return ":".join(f"{byte:02X}" for byte in digest)


def hello_grant(
    hass: HomeAssistant, entry_id: str, offer: dict[str, Any] | None, did: str
) -> dict[str, Any] | None:
    """Return the hello result's ``bluetooth`` object, or None for no grant.

    An offered address that another adapter or panel already owns is not
    granted: the derived source is, so the panel never shadows that adapter.
    """
    if offer is None:
        return None
    for source in (offer.get("source"), derived_source(did)):
        if (
            source is not None
            and source != _HIDDEN_ADDRESS
            and source_owner(hass, entry_id, source) is None
        ):
            return {"version": BLUETOOTH_VERSION, "source": source}
    return None


def source_owner(hass: HomeAssistant, entry_id: str, source: str) -> str | None:
    """Name what other than this entry holds a Bluetooth source, or None.

    A source is this entry's to register and remove only when no other panel
    entry registered it, no scanner of anyone else is registered under it,
    and no Bluetooth config entry for it belongs to anything but this entry.
    """
    proxies: BluetoothProxies | None = hass.data.get(DATA_BLUETOOTH_PROXIES)
    if proxies is not None and (other := proxies.claimant(entry_id, source)):
        return f"panel entry {other}"
    if "bluetooth" in hass.config.components:
        from homeassistant.components.bluetooth import async_scanner_by_source

        scanner = async_scanner_by_source(hass, source)
        if scanner is not None and (
            proxies is None or scanner is not proxies.scanner(entry_id)
        ):
            return "a registered Bluetooth scanner"
    for bluetooth_entry in hass.config_entries.async_entries("bluetooth"):
        if (
            bluetooth_entry.unique_id == source
            and bluetooth_entry.data.get(_CONF_SOURCE_CONFIG_ENTRY_ID) != entry_id
        ):
            return f"Bluetooth config entry {bluetooth_entry.entry_id}"
    return None


def switch_on(session: PanelSession) -> bool:
    """Return whether the session's latest switch observation is on."""
    observation = session.observations.get(CHANNEL)
    return (
        observation is not None
        and observation.state == "known"
        and observation.value is True
    )


def switch_off(session: PanelSession) -> bool:
    """Return whether the session's latest switch observation is off."""
    observation = session.observations.get(CHANNEL)
    return (
        observation is not None
        and observation.state == "known"
        and observation.value is False
    )


@dataclass(slots=True)
class _Proxy:
    source: str
    scanner: Any
    unregister: CALLBACK_TYPE
    unsetup: CALLBACK_TYPE


class BluetoothProxies:
    """The registered scanner of each entry, and the sources ever registered."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._proxies: dict[str, _Proxy] = {}
        # Sources registered for an entry in this run, kept across unload so
        # a later removal finds them even when the entry is no longer loaded.
        self._sources: dict[str, set[str]] = {}
        # Each registration of a source is removed from Home Assistant once:
        # while its adapter entry is being removed, and after, until the
        # source is registered again. A removal that raised is neither, so the
        # next teardown tries again.
        self._removing: set[str] = set()
        self._removed: set[str] = set()
        self._registrations: dict[str, int] = {}
        self._lock = asyncio.Lock()

    def claimant(self, entry_id: str, source: str) -> str | None:
        """Return another panel entry that registered the source in this run."""
        for other, sources in self._sources.items():
            if other != entry_id and source in sources:
                return other
        return None

    def scanner(self, entry_id: str) -> Any:
        """Return the entry's registered scanner, if any."""
        proxy = self._proxies.get(entry_id)
        return None if proxy is None else proxy.scanner

    async def async_accept(self, session: PanelSession, msg: dict[str, Any]) -> None:
        """Feed one validated batch to the entry's scanner, registering it first."""
        source = session.bluetooth_source
        assert source is not None
        async with self._lock:
            if not self._current(session):
                return
            proxy = self._proxies.get(session.entry_id)
            if proxy is not None and proxy.source != source:
                # The panel now reports another source: the old one is gone.
                self._stop(session.entry_id, remove=True)
                proxy = None
            if proxy is None:
                if "bluetooth" not in self._hass.config.components and not (
                    await async_setup_component(self._hass, "bluetooth", {})
                ):
                    return
                # The entry may have gone, or the switch turned off, while
                # bluetooth loaded.
                if not self._current(session):
                    return
                # Ownership is checked again: another adapter may have taken
                # the granted source since the hello.
                if (
                    owner := source_owner(self._hass, session.entry_id, source)
                ) is not None:
                    _LOGGER.warning(
                        "Bluetooth source %s is held by %s; the panel's batches are dropped",  # noqa: E501
                        source,
                        owner,
                    )
                    return
                proxy = self._register(session, source)
        from . import bluetooth_scanner

        bluetooth_scanner.ingest(proxy.scanner, msg["adverts"])

    def _current(self, session: PanelSession) -> bool:
        """Whether a batch may still act after a wait.

        Unload and removal close the entry's sessions, and a supersede replaces
        it, so a live current session with the switch on means no teardown ran.
        """
        from .transport_sessions import async_get_sessions

        return (
            session.closed_at is None
            and async_get_sessions(self._hass).get(session.entry_id) is session
            and switch_on(session)
        )

    def _register(self, session: PanelSession, source: str) -> _Proxy:
        from homeassistant.components.bluetooth import async_register_scanner

        from .bluetooth_scanner import PanelScanner

        device = dr.async_get(self._hass).async_get_device_by_identifier(
            (DOMAIN, session.entry_id), session.entry_id
        )
        scanner = PanelScanner(source)
        unregister = async_register_scanner(
            self._hass,
            scanner,
            source_domain=DOMAIN,
            source_model=None if device is None else device.model,
            source_config_entry_id=session.entry_id,
            source_device_id=None if device is None else device.id,
        )
        proxy = _Proxy(source, scanner, unregister, scanner.async_setup())
        self._proxies[session.entry_id] = proxy
        self._removed.discard(source)
        self._registrations[source] = self._registrations.get(source, 0) + 1
        self._sources.setdefault(session.entry_id, set()).add(source)
        return proxy

    @callback
    def entry_unloaded(self, entry_id: str) -> None:
        """Unregister the entry's scanner, keeping its remote-adapter entry."""
        self._stop(entry_id, remove=False)

    @callback
    def remove(self, entry_id: str) -> None:
        """Unregister and remove every scanner the entry registered.

        Called when the switch is observed off and when the panel is removed.
        """
        # One attempt per source each teardown: the scanner's own source was
        # just tried, so a refusal there waits for the next teardown.
        tried = self._stop(entry_id, remove=True)
        sources = self._sources.pop(entry_id, set())
        if "bluetooth" not in self._hass.config.components:
            return
        from homeassistant.components.bluetooth.const import (
            CONF_SOURCE_CONFIG_ENTRY_ID,
        )
        from homeassistant.const import CONF_SOURCE

        # A scanner registered before a restart is known only by its entry.
        for bluetooth_entry in self._hass.config_entries.async_entries("bluetooth"):
            if bluetooth_entry.data.get(CONF_SOURCE_CONFIG_ENTRY_ID) == entry_id:
                sources.add(bluetooth_entry.data[CONF_SOURCE])
        for source in sources - {tried}:
            if source_owner(self._hass, entry_id, source) is None:
                self._remove_source(source)

    @callback
    def _remove_source(self, source: str) -> None:
        """Remove the source's scanner and adapter entry, at most once each time.

        Home Assistant's own removal schedules the adapter entry's removal and
        cannot tell that one is already under way, so a second teardown before
        it finished removed the entry twice. The entry is removed here instead,
        and the scanner's history once the entry is gone.
        """
        if source in self._removing or source in self._removed:
            return
        from homeassistant.components.bluetooth import async_remove_scanner

        adapter = self._hass.config_entries.async_entry_for_domain_unique_id(
            "bluetooth", source
        )
        if adapter is None:
            self._removed.add(source)
            async_remove_scanner(self._hass, source)
            return
        self._removing.add(source)
        self._hass.async_create_task(
            self._async_remove_adapter(
                source, adapter.entry_id, self._registrations.get(source, 0)
            ),
            f"Removing {source} Bluetooth config entry",
        )

    async def _async_remove_adapter(
        self, source: str, adapter_id: str, registration: int
    ) -> None:
        from homeassistant.components.bluetooth import async_remove_scanner
        from homeassistant.config_entries import UnknownEntry

        try:
            await self._hass.config_entries.async_remove(adapter_id)
        except UnknownEntry:
            pass  # Removed by someone else meanwhile: gone all the same.
        except Exception:
            _LOGGER.exception(
                "Bluetooth config entry for %s could not be removed; the next"
                " removal of the panel's scanner tries again",
                source,
            )
            return
        finally:
            self._removing.discard(source)
        # Registered again while the entry was being removed: that
        # registration is not removed by this one.
        if self._registrations.get(source, 0) != registration:
            return
        self._removed.add(source)
        async_remove_scanner(self._hass, source)

    def _stop(self, entry_id: str, *, remove: bool) -> str | None:
        """Stop the entry's scanner; return the source whose removal was tried."""
        if (proxy := self._proxies.get(entry_id)) is None:
            return None
        # Asked while the proxy is still recorded, so its own scanner counts
        # as the entry's. Home Assistant keys scanners by source alone, so
        # unregistering a scanner whose source another one has since taken
        # would drop that scanner's lookup and history: the panel's scanner
        # is left behind instead, until Home Assistant restarts, retired so
        # it supplies no devices.
        owner = source_owner(self._hass, entry_id, proxy.source)
        del self._proxies[entry_id]
        proxy.unsetup()
        if owner is not None:
            proxy.scanner.retire()
            _LOGGER.warning(
                "Bluetooth source %s was taken by %s; the panel's scanner is "
                "left registered so that one keeps working",
                proxy.source,
                owner,
            )
            return None
        proxy.unregister()
        if not remove:
            return None
        self._remove_source(proxy.source)
        return proxy.source


@callback
def async_get_bluetooth_proxies(hass: HomeAssistant) -> BluetoothProxies:
    """Return the domain-wide proxy table, creating it on first use."""
    proxies: BluetoothProxies | None = hass.data.get(DATA_BLUETOOTH_PROXIES)
    if proxies is None:
        proxies = hass.data[DATA_BLUETOOTH_PROXIES] = BluetoothProxies(hass)
    return proxies
