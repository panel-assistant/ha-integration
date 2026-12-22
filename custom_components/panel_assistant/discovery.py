"""Every way a panel is discovered, and the one-card-per-panel rule.

The config flow's discovery steps delegate here: the app's own announcement
(`_ha-paneld._tcp`), a vendor's announcement (profile `vendor_mdns`), Android's
network ADB announcement, and the panels other integrations already know.

Those known panels are offered in the add-panel form so nobody has to look up an
address, and each is raised as a discovery under Discovered when someone opens
Add integration. They are never searched for as Panel Assistant starts; only
when the owner turns it on does `known_panel_search` also look once, some time
after Home Assistant has started and while it is idle. A device is a definite
target when its network ADB port answers, because that is what the installer
needs.
Otherwise it is listed only when its integration runs on nothing but Android
screens; a relay with ADB closed is left out, and a phone never appears.
"""

from __future__ import annotations

import asyncio
import contextlib
import fnmatch
import functools
import ipaddress
import json
import logging
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.config_entries import (
    SOURCE_IGNORE,
    SOURCE_INTEGRATION_DISCOVERY,
    ConfigFlowResult,
)
from homeassistant.const import CONF_ADDRESS, CONF_HOST
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import discovery_flow
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .adb_protocol import ADB_PORT
from .announced_addresses import announced_addresses, async_read_announced_health
from .client import HaPaneldClient, PanelAddress, normalize_address
from .client_errors import CannotConnectError, InvalidAddressError, InvalidResponseError
from .const import DEFAULT_TIMEOUT_SECONDS, DOMAIN
from .ha_url import async_offer_ha_url
from .identity import accept_health, reinstalled
from .identity_records import has_local_account_custody, is_installation
from .install_network import is_allowed_install_address
from .provisioning import InstallTargetState, async_probe_install_target
from .wire_values import is_valid_discovery_id

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

    from .config_flow import HaPaneldConfigFlow
    from .profile_discovery_runtime import ProfileDiscoveryRuntime

_LOGGER = logging.getLogger(__name__)

# Integration domain: (display name, runs only on Android screens).
_HOST_SOURCES: dict[str, tuple[str, bool]] = {
    "fully_kiosk": ("Fully Kiosk", True),
    "shelly": ("Shelly", False),
}
_COMPANION = "Home Assistant Companion"
# The Companion app's "Wi-Fi IP address" sensor; Core prefixes the webhook id.
_COMPANION_IP_SUFFIX = "_wifi_ip_address"
# The Companion app registers these, enabled or not, only on a device with
# telephony (`FEATURE_TELEPHONY`): a phone, never a wall panel.
_COMPANION_TELEPHONY_SUFFIXES = ("_phone_state", "_mobile_data", "_sim_1")
_ADB_PROBE_SECONDS = 2
# The add-panel form waits for its picker no longer than a candidate not yet
# added takes at worst: one health request, then the ADB port. A slower check
# (the reinstall classifier of an added address) is left to its card.
_MIGRATION_LOOKUP_SECONDS = DEFAULT_TIMEOUT_SECONDS + _ADB_PROBE_SECONDS
# Asking a waiting card's address whether the panel just proven answers there.
_SAME_PANEL_PROBE_SECONDS = 2
_SAME_PANEL_PROBE_CARDS = 8
# Android's adbd advertises this while network ADB listens (manifest zeroconf).
ADB_SERVICE_TYPE = "_adb._tcp.local."
# Services a panel's own vendor software announces, whether or not the app runs,
# with the label its card shows. Each mirrors a device profile's
# `platform.vendor_mdns`; the manifest's zeroconf matchers narrow it by name.
VENDOR_SERVICE_TYPES: dict[str, str] = {"_shelly._tcp.local.": "Shelly Wall Display"}


@functools.cache
def _vendor_service_labels() -> dict[str, str]:
    """Read the official static projection, retaining known vendor family labels."""
    projection = json.loads(
        Path(__file__).with_name("profile_discovery.json").read_text()
    )
    return {
        service["matcher"]["type"]: VENDOR_SERVICE_TYPES.get(
            service["matcher"]["type"], service["display_name"]
        )
        for service in projection["services"]
    }


def _vendor_service_rules() -> tuple[tuple[str, str, str], ...]:
    """Read supplied full-name matchers without widening a shared service type."""
    projection = json.loads(
        Path(__file__).with_name("profile_discovery.json").read_text()
    )
    return tuple(
        (
            service["matcher"]["type"],
            service["matcher"]["name"],
            VENDOR_SERVICE_TYPES.get(
                service["matcher"]["type"], service["display_name"]
            ),
        )
        for service in projection["services"]
    )


def _vendor_service_label(info: ZeroconfServiceInfo) -> str | None:
    """Match supplied vendor names for discoveries before domain setup."""
    return next(
        (
            label
            for service_type, name, label in _vendor_service_rules()
            if info.type.lower() == service_type
            and fnmatch.fnmatchcase(info.name.lower(), name)
        ),
        None,
    )


# An ignored card keeps its address, because the same device can be raised by
# the registries under one identity and by its ADB announcement under another.
_IGNORED_ADDRESS = "ignored_address"
# And every other address its announcement carried, so a later announcement of
# the same device in the other address family is covered too.
_IGNORED_HOSTS = "ignored_hosts"
# Set in a card's own title placeholders the moment someone presses its button:
# the flow is theirs from then on, though Core keeps reporting the card's step
# until the press has been handled. The card's title shows only {name}.
CONFIRMED = "confirmed"
# Set in a card's title placeholders while one of its steps runs (the flow sets
# it; see `closes_when_done`). A card is never aborted then: `close_offers` writes
# CLOSING instead, and the flow ends itself once that step returns.
RUNNING = "running"
CLOSING = "closing"
_DATA_DISCOVERY_NAMES = "discovery_names"
_DATA_CARD_HOSTS = "discovery_card_hosts"
_DATA_CARD_SERIALS = "discovery_card_serials"
_DATA_SERIAL_RECHECK = "discovery_serial_recheck"
# An app hears its own network ADB a moment after it starts. A card shown
# before then is asked once more after this long, while an ADB card waits.
_SERIAL_RECHECK_SECONDS = 15
_FRIENDLY_NAME_MAX_LENGTH = 64


@dataclass(frozen=True, slots=True)
class MigrationTarget:
    """One panel another integration knows, and whether its ADB answers."""

    address: str
    name: str
    source: str
    adb_open: bool


def _known(hass: HomeAssistant) -> list[tuple[str, str, str, str, bool]]:
    """Return (source entry id, host, name, source, panel_only) for each address."""
    found: list[tuple[str, str, str, str, bool]] = []
    for domain, (source, panel_only) in _HOST_SOURCES.items():
        for entry in hass.config_entries.async_entries(domain):
            host = entry.data.get(CONF_HOST)
            if isinstance(host, str) and host.strip():
                found.append((entry.entry_id, host, entry.title, source, panel_only))

    devices = dr.async_get(hass)
    # Homes hold hundreds of ESP32 boards, so ESPHome counts only for a device
    # reporting an Android model: ESPHome on Android is used by wall panels.
    for entry in hass.config_entries.async_entries("esphome"):
        host = entry.data.get(CONF_HOST)
        if isinstance(host, str) and any(
            (device.model or "").startswith("Android ")
            for device in dr.async_entries_for_config_entry(devices, entry.entry_id)
        ):
            found.append((entry.entry_id, host, entry.title, "ESPHome", True))

    entities = er.async_get(hass)
    # One Companion registration (config entry) per device.
    for entry in hass.config_entries.async_entries("mobile_app"):
        registered = er.async_entries_for_config_entry(entities, entry.entry_id)
        if any(
            entity.unique_id.endswith(_COMPANION_TELEPHONY_SUFFIXES)
            for entity in registered
        ):
            continue
        for entity in registered:
            if not entity.unique_id.endswith(_COMPANION_IP_SUFFIX):
                continue
            state = hass.states.get(entity.entity_id)
            if state is None:
                continue
            try:
                # An offline device reports "unavailable", which must not become a host.
                ipaddress.ip_address(state.state)
            except ValueError:
                continue
            device = devices.async_get(entity.device_id) if entity.device_id else None
            name = (device.name_by_user or device.name) if device else None
            found.append(
                (
                    entry.entry_id,
                    state.state,
                    name or entity.entity_id,
                    _COMPANION,
                    False,
                )
            )
    return found


async def _async_adb_answers(host: str) -> bool:
    """Whether the host accepts a connection on the network ADB port."""
    try:
        async with asyncio.timeout(_ADB_PROBE_SECONDS):
            _reader, writer = await asyncio.open_connection(host, ADB_PORT)
    except OSError, TimeoutError:
        return False
    writer.close()
    with contextlib.suppress(OSError, TimeoutError, asyncio.CancelledError):
        await writer.wait_closed()
    return True


def _lan_address(host: str) -> tuple[str, str] | None:
    """(stored value, host) for an address the installer may use, else None."""
    try:
        address = normalize_address(host)
    except InvalidAddressError:
        return None
    try:
        literal = ipaddress.ip_address(address.host)
    except ValueError:
        literal = None
    if literal is not None and not is_allowed_install_address(literal):
        return None
    return address.stored_value, address.host


def _candidates(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    """Known LAN addresses, keyed by stored address; nothing probed."""
    candidates: dict[str, dict[str, Any]] = {}
    for key, host, name, source, panel_only in _known(hass):
        lan = _lan_address(host)
        if lan is None:
            continue
        value, bare = lan
        # One device can be known twice; the panel-only sources come first.
        if value not in candidates:
            candidates[value] = {
                "key": f"migration:{key}",
                "address": value,
                "host": bare,
                "name": name,
                "source": source,
                "panel_only": panel_only,
            }
    return candidates


def adb_candidate(hass: HomeAssistant, host: str, serial: str) -> dict[str, Any] | None:
    """The device advertising network ADB, unless it is off the LAN.

    Network ADB is what the installer needs, so any such device is a candidate.
    One another integration already knows keeps that integration's name and
    card, so it is never offered twice.
    """
    return _unconfigured(
        hass, host, f"adb:{serial}", f"Android {serial}", "network ADB", False
    )


def vendor_candidate(
    hass: HomeAssistant,
    host: str,
    instance: str,
    source: str,
    *,
    service_type: str | None = None,
) -> dict[str, Any] | None:
    """The panel its vendor's software announces, unless it is off the LAN.

    The announcement names a panel model, so it is offered even with ADB closed.
    """
    identity = f"{instance}.{service_type}" if service_type is not None else instance
    return _unconfigured(hass, host, f"mdns:{identity.lower()}", instance, source, True)


def _unconfigured(
    hass: HomeAssistant, host: str, key: str, name: str, source: str, panel_only: bool
) -> dict[str, Any] | None:
    """A candidate card at this host, or the one another integration raises.

    A configured address is offered only after a clean-package probe.
    """
    lan = _lan_address(host)
    if lan is None:
        return None
    value, bare = lan
    if (known := _candidates(hass).get(value)) is not None:
        # Keep the other integration's card, but a vendor announcement naming a
        # panel model still proves a panel where that integration cannot.
        return {**known, "panel_only": known["panel_only"] or panel_only}
    return {
        "key": key,
        "address": value,
        "host": bare,
        "name": name,
        "source": source,
        "panel_only": panel_only,
    }


def announced_hosts(discovery_info: ZeroconfServiceInfo) -> frozenset[str]:
    """Every address an announcement carried that can name only one device.

    One panel is announced by its app, by Android's network ADB and by its
    vendor, each heard in whichever address family reached Home Assistant, so a
    card keeps them all and two cards sharing one are the same panel. A
    link-local address can repeat on another network, so it never joins two
    cards. Host names are not used: Android's ADB announcement names every
    device `Android.local`, and the app names its own after the panel id, so
    the channels never share one that proves anything.
    """
    return frozenset(
        str(address)
        for address in (discovery_info.ip_address, *discovery_info.ip_addresses)
        if not (
            address.is_link_local
            or address.is_loopback
            or address.is_multicast
            or address.is_unspecified
            or getattr(address, "scope_id", None) is not None
        )
    )


def _host_of(address: object) -> str | None:
    """The host of a stored address, without its port."""
    if not isinstance(address, str):
        return None
    try:
        return normalize_address(address).host
    except InvalidAddressError:
        return None


def _with_announced(own: str | None, announced: object) -> frozenset[str]:
    """A card's own host, and its announcement's while it still names that device.

    A card's form can be pointed at another panel; its address then changes and
    the addresses its announcement carried no longer describe it.
    """
    if own is None:
        return frozenset()
    hosts = (
        frozenset(h for h in announced if isinstance(h, str))
        if isinstance(announced, (list, tuple, set, frozenset))
        else frozenset()
    )
    return hosts | {own} if own in hosts else frozenset({own})


def _card_hosts_store(hass: HomeAssistant) -> dict[str, frozenset[str]]:
    """Each live card's announced addresses, by flow id."""
    store: dict[str, frozenset[str]] = hass.data.setdefault(DOMAIN, {}).setdefault(
        _DATA_CARD_HOSTS, {}
    )
    return store


def _remember_hosts(hass: HomeAssistant, flow_id: str, hosts: object) -> None:
    """Keep what this card's announcement carried, pruning finished cards."""
    store = _card_hosts_store(hass)
    live = {
        progress["flow_id"]
        for progress in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    }
    for stale in [f for f in store if f not in live and f != flow_id]:
        del store[stale]
    if isinstance(hosts, (list, tuple, set, frozenset)):
        store[flow_id] = frozenset(h for h in hosts if isinstance(h, str))


def _remember_serial(
    hass: HomeAssistant, flow_id: str, serial: object, discovery_id: str | None = None
) -> None:
    """Keep the ADB serial of a card being shown, pruning finished cards.

    An ADB card keeps the serial its announcement named; an app card keeps the
    one its health line reported, under its discovery id.
    """
    store: dict[str, tuple[str | None, str]] = hass.data.setdefault(
        DOMAIN, {}
    ).setdefault(_DATA_CARD_SERIALS, {})
    live = {
        progress["flow_id"]
        for progress in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    }
    for stale in [f for f in store if f not in live and f != flow_id]:
        del store[stale]
    if isinstance(serial, str):
        store[flow_id] = (discovery_id, serial)


def _card_serial(hass: HomeAssistant, flow: Any) -> str | None:
    """The serial of the ADB announcement that raised this card, if any."""
    kept: tuple[str | None, str] | None = (
        hass.data.get(DOMAIN, {}).get(_DATA_CARD_SERIALS, {}).get(flow["flow_id"])
    )
    return kept[1] if kept is not None and kept[0] is None else None


def _serial_reported(hass: HomeAssistant, serial: str) -> bool:
    """Whether a panel is known, without asking anyone, to report this serial.

    An added panel that answers, or an app card showing now, by what its
    health line last said. Read where a card is about to be shown, with no
    wait before it, so whatever another channel did meanwhile is seen.

    Two panels sharing one serial (a cloned image heard across joined
    networks) are not told apart: the ADB card of either folds. Neither has
    been seen in practice; such a panel is still added by its address.
    """
    live = {
        progress["flow_id"]
        for progress in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    }
    store: dict[str, tuple[str | None, str]] = hass.data.get(DOMAIN, {}).get(
        _DATA_CARD_SERIALS, {}
    )
    return any(
        _entry_serial(entry) == serial
        for entry in hass.config_entries.async_entries(DOMAIN)
    ) or any(
        flow_id in live and discovery_id is not None and kept == serial
        for flow_id, (discovery_id, kept) in store.items()
    )


def _entry_serial(entry: ConfigEntry) -> str | None:
    """The ADB serial the entry's panel reports on its health line, while it answers.

    A panel that no longer answers (its app removed, say) keeps its last health
    in memory; its serial then names nothing, so its ADB card is judged as
    before, and may still offer a reinstall.
    """
    coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
    if getattr(coordinator, "available", False) is not True:
        return None
    data = getattr(coordinator, "data", None)
    serial = getattr(getattr(data, "health", None), "adb_serial", None)
    return serial if isinstance(serial, str) else None


def _card_hosts(hass: HomeAssistant, flow: Any) -> frozenset[str]:
    """Every host by which this card names its panel."""
    return _with_announced(
        _host_of(flow["context"].get("title_placeholders", {}).get("address")),
        _card_hosts_store(hass).get(flow["flow_id"]),
    )


def _wanted(address: str, hosts: frozenset[str]) -> frozenset[str]:
    own = _host_of(address)
    return hosts | {own} if own is not None else hosts


def offer_blocked(
    hass: HomeAssistant,
    address: str,
    flow_id: str,
    hosts: frozenset[str] = frozenset(),
) -> bool:
    """Whether another card offers this panel, or it was ignored.

    The panel is the one at this address or at any other address its own
    announcement carried (`hosts`).
    """
    wanted = _wanted(address, hosts)
    if any(
        entry.source == SOURCE_IGNORE
        and wanted
        & _with_announced(
            _host_of(entry.data.get(_IGNORED_ADDRESS)), entry.data.get(_IGNORED_HOSTS)
        )
        for entry in hass.config_entries.async_entries(DOMAIN)
    ):
        return True
    return any(
        flow["flow_id"] != flow_id and wanted & _card_hosts(hass, flow)
        for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    )


async def _async_installing_from_a_card(
    flow: HaPaneldConfigFlow, discovery_id: str, address: str, hosts: frozenset[str]
) -> bool:
    """Whether a card a person confirmed is installing the panel at this address.

    Only for a panel Home Assistant does not know yet: an announcement of a
    known panel still re-adopts it or moves its address as before.
    """
    hass = flow.hass
    if any(
        entry.unique_id == discovery_id or entry.data.get(CONF_ADDRESS) == address
        for entry in hass.config_entries.async_entries(DOMAIN)
    ):
        return False
    wanted = _wanted(address, hosts)
    if not any(
        other["flow_id"] != flow.flow_id
        and CONFIRMED in other["context"].get("title_placeholders", {})
        and wanted & _card_hosts(hass, other)
        for other in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    ):
        return False
    from .install_jobs import async_get_install_job_manager
    from .install_receipt import InstallJobError

    try:
        receipts = await (await async_get_install_job_manager(hass)).async_list()
    except InstallJobError:
        return False
    return any(
        not receipt.is_terminal
        and wanted
        & {_host_of(receipt.target.address), _host_of(receipt.target.pinned_address)}
        for receipt in receipts
    )


@callback
def close_offers(
    hass: HomeAssistant,
    address: str,
    flow_id: str,
    *,
    pressed: bool = False,
    discovery_id: str | None = None,
    hosts: frozenset[str] = frozenset(),
    serial: str | None = None,
) -> None:
    """Close every other card offering this panel: it has a better one.

    The panel is the one at this address or any other its announcement
    carried (`hosts`), so a card raised in the other address family closes too,
    and the one whose network ADB announcement names `serial`, so a card heard
    at an address Home Assistant cannot reach the app on closes as well.

    Called where the panel's identity is proven at the address, by the app's
    own announcement or by an entry; every card is keyed by its channel, so
    Core's own same-identity close never reaches the cards of other channels.
    Only a card still waiting is closed: one a person has confirmed may be
    installing the very app whose announcement calls this, and still holds
    the address, so that announcement then stands down instead. Once the panel
    has an entry, `pressed` closes those too: nothing they could add remains,
    and one left on a form after its dialog was shut would stay listed. One
    whose step is running is only asked to close, so a person's press never
    meets a vanished flow.
    """
    wanted = _wanted(address, hosts)
    for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN):
        placeholders = flow["context"].get("title_placeholders", {})
        if (
            flow["flow_id"] == flow_id
            or (
                flow["context"].get("unique_id") != discovery_id
                if discovery_id is not None
                else not (
                    wanted & _card_hosts(hass, flow)
                    or (serial is not None and _card_serial(hass, flow) == serial)
                )
            )
            or not (pressed or CONFIRMED not in placeholders)
        ):
            continue
        if RUNNING in placeholders:
            flow["context"]["title_placeholders"] = {**placeholders, RUNNING: CLOSING}
        else:
            hass.config_entries.flow.async_abort(flow["flow_id"])


def ignored_card_data(hass: HomeAssistant, unique_id: str) -> dict[str, Any]:
    """Entry data for an Ignore: the addresses of the card being ignored, if any."""
    for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN):
        if flow["context"].get("unique_id") != unique_id:
            continue
        address = flow["context"].get("title_placeholders", {}).get("address")
        if isinstance(address, str):
            data: dict[str, Any] = {_IGNORED_ADDRESS: address}
            hosts = _card_hosts(hass, flow)
            if len(hosts) > 1:
                data[_IGNORED_HOSTS] = sorted(hosts)
            return data
    return {}


@callback
def configured_entries_for_host(hass: HomeAssistant, address: str) -> list[ConfigEntry]:
    """Find entries for this host irrespective of the panel's listener port."""
    host = normalize_address(address).host
    configured = []
    for entry in hass.config_entries.async_entries(DOMAIN):
        stored = entry.data.get(CONF_ADDRESS)
        if not isinstance(stored, str):
            continue
        try:
            matches = normalize_address(stored).host == host
        except InvalidAddressError:
            continue
        if matches:
            configured.append(entry)
    return configured


async def async_check_migration_target(
    hass: HomeAssistant,
    candidate: dict[str, Any],
) -> MigrationTarget | None:
    """Probe one candidate: a target when ADB answers or its source is panel-only."""
    configured = {
        entry.entry_id
        for entry in configured_entries_for_host(hass, candidate["address"])
    }
    if configured or any(
        is_installation(entry) for entry in hass.config_entries.async_entries(DOMAIN)
    ):
        try:
            address = normalize_address(candidate["address"])
            health = await HaPaneldClient(
                async_get_clientsession(hass), address
            ).async_get_health()
        except InvalidAddressError, CannotConnectError, InvalidResponseError:
            pass
        except Exception:
            _LOGGER.debug("Could not verify a discovery target", exc_info=True)
            return None
        else:
            known = (
                hass.config_entries.async_entry_for_domain_unique_id(
                    DOMAIN, health.discovery_id
                )
                if health.discovery_id is not None
                else None
            )
            if configured or (known is not None and is_installation(known)):
                return None
    if configured:
        # An unavailable app is not evidence of removal. Only the normal ADB
        # classifier can offer its kept entry for a clean reinstall.
        try:
            address = normalize_address(candidate["address"])
            probe = await async_probe_install_target(address)
        except Exception:
            _LOGGER.debug(
                "Could not classify a configured discovery target", exc_info=True
            )
            return None
        if probe.state not in {
            InstallTargetState.INSTALL_CANDIDATE,
            InstallTargetState.ADB_UNAUTHORIZED,
        }:
            return None
    adb_open = await _async_adb_answers(candidate["host"])
    if any(
        entry.entry_id not in configured
        for entry in configured_entries_for_host(hass, candidate["address"])
    ):
        return None
    if not (adb_open or candidate["panel_only"]):
        return None
    return MigrationTarget(
        candidate["address"], candidate["name"], candidate["source"], adb_open
    )


async def async_find_migration_targets(hass: HomeAssistant) -> list[MigrationTarget]:
    """Return known, unconfigured panels: ADB-open ones first.

    Every candidate is checked at once, and the form waits no longer than
    `_MIGRATION_LOOKUP_SECONDS`; one still unanswered then is left out here and
    stays offered by its card.
    """
    tasks = [
        asyncio.create_task(async_check_migration_target(hass, candidate))
        for candidate in _candidates(hass).values()
    ]
    if not tasks:
        return []
    try:
        done, _pending = await asyncio.wait(tasks, timeout=_MIGRATION_LOOKUP_SECONDS)
    finally:
        # At the cap, and when the form that asked is cancelled, no check
        # outlives the lookup that started it.
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    targets = [
        target
        for task in tasks
        if task in done and (target := task.result()) is not None
    ]
    return sorted(targets, key=lambda target: not target.adb_open)


def migration_lookup_seconds() -> float:
    """The longest one candidate not yet added takes to check."""
    return _MIGRATION_LOOKUP_SECONDS


def background_candidates(hass: HomeAssistant) -> list[dict[str, Any]]:
    """The known candidates a background search may contact.

    An address Panel Assistant already has an entry for is left out: only
    someone opening Add integration has it checked for a clean reinstall.
    """
    return [
        candidate
        for candidate in _candidates(hass).values()
        if not configured_entries_for_host(hass, candidate["address"])
    ]


@callback
def async_offer_migration_targets(hass: HomeAssistant) -> None:
    """Raise each known, unconfigured candidate as a discovery.

    Only registries are read here. Each discovery flow probes its candidate
    after its unique id has turned away one that is ignored or already offered,
    so a panel whose network ADB was turned on since the last search is offered
    on the next.
    """
    for candidate in _candidates(hass).values():
        discovery_flow.async_create_flow(
            hass,
            DOMAIN,
            {"source": SOURCE_INTEGRATION_DISCOVERY},
            candidate,
        )


def address_schema(targets: list[MigrationTarget] | None) -> vol.Schema | None:
    """The address field offering these panels, still accepting a typed address."""
    if not targets:
        return None
    options = [
        SelectOptionDict(
            value=target.address,
            label=(
                f"{'✓ ' if target.adb_open else ''}"
                f"{target.name} · {target.source} · {target.address}"
            ),
        )
        for target in targets
    ]
    return vol.Schema(
        {
            vol.Required(CONF_ADDRESS): SelectSelector(
                SelectSelectorConfig(
                    options=options,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            )
        }
    )


async def async_zeroconf(
    flow: HaPaneldConfigFlow, discovery_info: ZeroconfServiceInfo
) -> ConfigFlowResult:
    """Offer a verified local mDNS discovery for explicit confirmation."""
    if discovery_info.type == ADB_SERVICE_TYPE:
        return await _async_discovered_adb(flow, discovery_info)
    from .profile_discovery_runtime import DATA_PROFILE_DISCOVERY

    runtime = flow.hass.data.get(DOMAIN, {}).get(DATA_PROFILE_DISCOVERY)
    vendor_label = (
        runtime.vendor_label(discovery_info)
        if runtime is not None
        else await flow.hass.async_add_executor_job(
            _vendor_service_label, discovery_info
        )
    )
    if vendor_label is not None:
        return await _async_discovered_vendor(
            flow, discovery_info, vendor_label, runtime
        )
    if discovery_info.type != "_ha-paneld._tcp.local.":
        return flow.async_abort(reason="invalid_discovery")
    discovery_id = discovery_info.properties.get("did")
    if (
        type(discovery_info.port) is not int
        or not 1024 <= discovery_info.port <= 65535
        or not isinstance(discovery_id, str)
        or not is_valid_discovery_id(discovery_id)
    ):
        return flow.async_abort(reason="invalid_discovery")
    return await _async_discovered_app(
        flow, discovery_info, discovery_id, discovery_info.properties.get("name")
    )


async def async_integration_discovery(
    flow: HaPaneldConfigFlow,
    discovery_info: dict[str, Any],
    discovery_allowed: Callable[[], bool] | None = None,
) -> ConfigFlowResult:
    """Offer a panel another integration knows, unless ignored or added."""
    await flow.async_set_unique_id(discovery_info["key"])
    flow._abort_if_unique_id_configured()
    hosts = frozenset(discovery_info.get("hosts", ()))
    # The registries and the ADB announcement can name one device twice.
    if offer_blocked(flow.hass, discovery_info["address"], flow.flow_id, hosts):
        return flow.async_abort(reason="already_configured")
    target = await async_check_migration_target(flow.hass, discovery_info)
    if target is None:
        return flow.async_abort(reason="not_panel")
    if discovery_allowed is not None and not discovery_allowed():
        return flow.async_abort(reason="invalid_discovery")
    # Again after the probe: the other route may have shown its card while
    # this one waited. Nothing awaits between here and publishing ours.
    if offer_blocked(flow.hass, discovery_info["address"], flow.flow_id, hosts):
        return flow.async_abort(reason="already_configured")
    # And by serial: a panel that began reporting it while this one waited.
    serial = discovery_info.get("serial")
    if isinstance(serial, str) and _serial_reported(flow.hass, serial):
        return flow.async_abort(reason="already_configured")
    flow._migration_target = target
    _remember_hosts(flow.hass, flow.flow_id, hosts)
    _remember_serial(flow.hass, flow.flow_id, serial)
    flow.context["title_placeholders"] = {
        "name": target.name,
        "address": target.address,
    }
    return await flow.async_step_confirm_migration()


async def async_ignore(
    flow: HaPaneldConfigFlow, user_input: dict[str, Any]
) -> ConfigFlowResult:
    """Ignore as Core does, keeping the card's address for the other route."""
    data = ignored_card_data(flow.hass, user_input["unique_id"])
    await flow.async_set_unique_id(user_input["unique_id"], raise_on_progress=False)
    return flow.async_create_entry(title=user_input["title"], data=data)


async def async_confirm_migration(
    flow: HaPaneldConfigFlow, user_input: dict[str, Any] | None = None
) -> ConfigFlowResult:
    """Take the discovered address into the ordinary add-panel path."""
    target = flow._migration_target
    assert target is not None
    if user_input is not None:
        _mark_confirmed(flow)
        return await flow.async_step_add_panel({CONF_ADDRESS: target.address})
    return flow.async_show_form(
        step_id="confirm_migration",
        data_schema=vol.Schema({}),
        description_placeholders={
            "name": markdown_literal(target.name),
            "source": target.source,
            "address": target.address,
        },
    )


async def async_confirm_discovery(
    flow: HaPaneldConfigFlow, user_input: dict[str, Any] | None = None
) -> ConfigFlowResult:
    """Re-verify the discovered panel before creating its first entry."""
    if flow._pending_address is None or flow._pending_discovery_id is None:
        return flow.async_abort(reason="unknown")
    if user_input is not None:
        _mark_confirmed(flow)
        try:
            health = await HaPaneldClient(
                async_get_clientsession(flow.hass), flow._pending_address
            ).async_get_health()
        except CannotConnectError, InvalidResponseError:
            return _show_discovery_confirmation(flow, {"base": "cannot_connect"})
        except Exception:
            _LOGGER.exception(
                "Unexpected exception while re-verifying discovered ha-paneld"
            )
            return _show_discovery_confirmation(flow, {"base": "unknown"})
        if health.discovery_id != flow._pending_discovery_id:
            return flow.async_abort(reason="invalid_discovery")
        # Adoption counts as Home Assistant starting this panel just as much
        # as installing it does, so a panel adopted mid-setup is handed the
        # address too rather than being asked for one Home Assistant knows.
        await async_offer_ha_url(
            flow.hass,
            HaPaneldClient(async_get_clientsession(flow.hass), flow._pending_address),
        )
        return await flow._async_create_panel_entry(flow._pending_address, health)

    return _show_discovery_confirmation(flow)


async def _async_discovered_app(
    flow: HaPaneldConfigFlow,
    discovery_info: ZeroconfServiceInfo,
    discovery_id: str,
    advertised_name: object,
    discovery_allowed: Callable[[], bool] | None = None,
) -> ConfigFlowResult:
    """Offer, or move to its new address, the panel with this discovery id."""
    hosts = announced_hosts(discovery_info)
    addresses = announced_addresses(
        _discovered_host(discovery_info), discovery_info, hosts
    )
    if addresses is None:
        return flow.async_abort(reason="invalid_discovery")
    address = addresses[0]

    flow._pending_discovery_id = discovery_id
    flow._pending_friendly_name = _presentation_safe_name(advertised_name)
    flow._discovery_addresses = dict.fromkeys(addresses, hosts)
    if flow.hass.config_entries.flow.async_has_matching_flow(flow):
        return flow.async_abort(reason="already_in_progress")
    if await _async_installing_from_a_card(
        flow, discovery_id, address.stored_value, hosts
    ):
        # A person is installing this panel from its card. The app announces
        # itself each time it starts during that install; the card adds it.
        return flow.async_abort(reason="already_in_progress")
    await flow.async_set_unique_id(discovery_id)
    for existing in flow.hass.config_entries.async_entries(DOMAIN):
        if (
            existing.data.get(CONF_ADDRESS) == address.stored_value
            and existing.unique_id == discovery_id
        ):
            # Its ADB card, shown while the panel was out of reach, closes.
            if (heard := _entry_serial(existing)) is not None:
                close_offers(
                    flow.hass, address.stored_value, flow.flow_id, serial=heard
                )
            return flow.async_abort(reason="already_configured")

    answer = await async_read_announced_health(flow, discovery_id)
    if not isinstance(answer, tuple):
        return answer
    if discovery_allowed is not None and not discovery_allowed():
        return flow.async_abort(reason="invalid_discovery")
    address, health = answer
    # The panel has just answered as itself here: whatever happens next, an
    # install card naming any address this announcement carried is the same
    # panel on a weaker channel, in whichever address family it was heard.
    # The addresses trusted are those of the announcement that carried the
    # address which answered, a later one of the same panel's included.
    hosts = flow._discovery_addresses[address]
    close_offers(flow.hass, address.stored_value, flow.flow_id, hosts=hosts)
    await _async_close_cards_answering_as(flow, discovery_id, discovery_allowed)
    if discovery_allowed is not None and not discovery_allowed():
        return flow.async_abort(reason="invalid_discovery")
    # A waiting ADB card announcing the serial this app reports is this panel.
    # Closed here, after the last wait and before any way out of this flow,
    # so one shown while this flow waited closes too.
    serial = health.adb_serial
    if serial is not None:
        close_offers(flow.hass, address.stored_value, flow.flow_id, serial=serial)
    for existing in flow.hass.config_entries.async_entries(DOMAIN):
        if reinstalled(flow.hass, existing, health) and not _entry_holds_its_address(
            flow, existing
        ):
            return await flow._async_create_panel_entry(address, health)
        if existing.data.get(CONF_ADDRESS) == address.stored_value:
            accept_health(flow.hass, existing, health)
            return flow.async_abort(reason="already_configured")
    known = flow.hass.config_entries.async_entry_for_domain_unique_id(
        DOMAIN, discovery_id
    )
    if known is not None and (
        not is_installation(known) or has_local_account_custody(known)
    ):
        return flow.async_abort(reason="already_configured")
    # A verified listener change on the stored host updates its port even
    # while the previous listener or its session still answers. An IP move
    # keeps the stronger protection below.
    port_changed = (
        known is not None
        and normalize_address(known.data[CONF_ADDRESS]).host == address.host
    )
    # A known panel advertising from a new host has moved, when its
    # stored address has stopped answering and it is not connected. Its
    # health has just answered as it at the new address, so the stored one
    # is replaced; the running entry polls the new address without a
    # reload, which would end the panel's session for nothing. The identity
    # and the health line are both public on the LAN, so an advertisement
    # never changes the host of a panel whose stored address still answers, nor one
    # holding a session: that session is the credentialed authority on
    # where the panel is, repairs the address itself, and reports when it
    # cannot. One failed poll is then never enough to move a live panel.
    if not port_changed and _entry_holds_its_address(flow):
        flow._abort_if_unique_id_configured()
    flow._abort_if_unique_id_configured(
        updates={CONF_ADDRESS: address.stored_value}, reload_on_update=False
    )
    # An Ignore on the card another channel showed covers the panel.
    if offer_blocked(flow.hass, address.stored_value, flow.flow_id, hosts):
        return flow.async_abort(reason="already_configured")

    _remember_hosts(flow.hass, flow.flow_id, hosts)
    _remember_serial(flow.hass, flow.flow_id, serial, discovery_id)
    if serial is None:
        _recheck_serials_later(flow.hass)
    flow._pending_address = address
    flow._pending_health = health
    # Without a title placeholder the card for every discovered panel falls back
    # to the bare integration name, so a fleet is a list of indistinguishable
    # duplicates. Prefer the human name the panel advertises, and fall back to the
    # panel id only when there is no usable name or the name is already taken.
    _apply_discovery_title(flow)
    return _show_discovery_confirmation(flow)


async def _async_close_cards_answering_as(
    flow: HaPaneldConfigFlow,
    discovery_id: str,
    discovery_allowed: Callable[[], bool] | None = None,
) -> None:
    """Close each waiting card whose own address answers as this panel.

    A card raised before the app was installed, by an announcement heard in
    the other address family, shares no address with the app's announcement.
    The app answers on every address its panel has, so asking a waiting card's
    address who is there finds the same panel under its other name. A few
    cards are asked, each for a moment; one someone has pressed stays theirs.
    """
    hass = flow.hass
    session = async_get_clientsession(hass)
    waiting: list[str] = []
    for card in hass.config_entries.flow.async_progress_by_handler(DOMAIN):
        placeholders = card["context"].get("title_placeholders", {})
        address = placeholders.get("address")
        unique_id = card["context"].get("unique_id")
        if (
            card["flow_id"] != flow.flow_id
            # An app card has already answered as its own panel.
            and not (isinstance(unique_id, str) and is_valid_discovery_id(unique_id))
            and isinstance(address, str)
            and address not in waiting
        ):
            waiting.append(address)

    async def answers_as_panel(address: str) -> bool:
        try:
            async with asyncio.timeout(_SAME_PANEL_PROBE_SECONDS):
                health = await HaPaneldClient(
                    session, normalize_address(address)
                ).async_get_health()
        except CannotConnectError, InvalidResponseError, InvalidAddressError:
            return False
        except TimeoutError:
            return False
        return health.discovery_id == discovery_id

    asked = waiting[:_SAME_PANEL_PROBE_CARDS]
    answers = await asyncio.gather(*(answers_as_panel(address) for address in asked))
    if discovery_allowed is not None and not discovery_allowed():
        return
    for address, same in zip(
        asked,
        answers,
        strict=True,
    ):
        if same:
            close_offers(hass, address, flow.flow_id)


async def _async_discovered_adb(
    flow: HaPaneldConfigFlow, discovery_info: ZeroconfServiceInfo
) -> ConfigFlowResult:
    """Offer an Android device whose network ADB Android itself advertises."""
    host = _discovered_host(discovery_info)
    serial = discovery_info.name.removesuffix(f".{ADB_SERVICE_TYPE}")
    candidate = (
        adb_candidate(flow.hass, host, serial.removeprefix("adb-"))
        if discovery_info.port == ADB_PORT
        else None
    )
    if candidate is None:
        return flow.async_abort(reason="not_panel")
    serial = serial.removeprefix("adb-")
    candidate["hosts"] = sorted(announced_hosts(discovery_info))
    candidate["serial"] = serial
    try:
        await HaPaneldClient(
            async_get_clientsession(flow.hass), normalize_address(host)
        ).async_get_health()
    except CannotConnectError, InvalidResponseError:
        # The app may answer only at an address this announcement did not
        # carry; its health line names the network ADB it heard from its panel.
        # One panel, added or waiting, reporting it: that panel's card stands.
        if await _async_serial_reported(flow, serial):
            # An ADB card for this serial shown before its panel reported it
            # (the app hears its own network ADB a moment after it starts)
            # closes now as well.
            close_offers(flow.hass, candidate["address"], flow.flow_id, serial=serial)
            return flow.async_abort(reason="already_configured")
        # Another route may already show this device's card under its own key
        # (a registry card); the serial is kept with that card too.
        for card in flow.hass.config_entries.flow.async_progress_by_handler(DOMAIN):
            if card["context"].get("unique_id") == candidate["key"]:
                _remember_serial(flow.hass, card["flow_id"], serial)
        return await flow.async_step_integration_discovery(candidate)
    # The app already answers here; its own advertisement offers it.
    return flow.async_abort(reason="not_panel")


async def _async_serial_reported(flow: HaPaneldConfigFlow, serial: str) -> bool:
    """Whether a panel reports this serial, asking the waiting app cards."""
    if _serial_reported(flow.hass, serial):
        return True
    await _async_ask_waiting_apps(flow.hass)
    # Read again after the wait: a card dismissed while it was asked no
    # longer counts, whatever it answered.
    return _serial_reported(flow.hass, serial)


async def _async_ask_waiting_apps(hass: HomeAssistant) -> set[str]:
    """Ask each waiting app card for its serial; return those newly learned.

    An app hears its own network ADB a moment after it starts, so a card
    shown before then is asked again, a few at once and each for a moment;
    what it answers is kept with its card.
    """
    cards: list[tuple[str, str, str]] = []
    for card in hass.config_entries.flow.async_progress_by_handler(DOMAIN):
        address = card["context"].get("title_placeholders", {}).get("address")
        unique_id = card["context"].get("unique_id")
        if (
            isinstance(unique_id, str)
            and is_valid_discovery_id(unique_id)
            and isinstance(address, str)
        ):
            cards.append((card["flow_id"], address, unique_id))
    session = async_get_clientsession(hass)

    async def ask(flow_id: str, address: str, discovery_id: str) -> str | None:
        try:
            async with asyncio.timeout(_SAME_PANEL_PROBE_SECONDS):
                health = await HaPaneldClient(
                    session, normalize_address(address)
                ).async_get_health()
        except CannotConnectError, InvalidResponseError, InvalidAddressError:
            return None
        except TimeoutError:
            return None
        if health.discovery_id != discovery_id or health.adb_serial is None:
            return None
        _remember_serial(hass, flow_id, health.adb_serial, discovery_id)
        return health.adb_serial

    asked = cards[:_SAME_PANEL_PROBE_CARDS]
    return {
        serial
        for serial in await asyncio.gather(*(ask(*card) for card in asked))
        if serial is not None
    }


@callback
def _recheck_serials_later(hass: HomeAssistant) -> None:
    """Ask the waiting app cards once more, soon, and close what then folds.

    Called when an app card that reported no serial is shown: at a panel's
    start its ADB is announced before its app knows the serial, and nothing
    announces again once it does. An ADB announcement heard later asks the
    waiting cards itself.
    """
    data = hass.data.setdefault(DOMAIN, {})
    if data.get(_DATA_SERIAL_RECHECK):
        return
    data[_DATA_SERIAL_RECHECK] = True

    async def recheck() -> None:
        try:
            await asyncio.sleep(_SERIAL_RECHECK_SECONDS)
        finally:
            data[_DATA_SERIAL_RECHECK] = False
        for serial in await _async_ask_waiting_apps(hass):
            if _serial_reported(hass, serial):
                close_offers(hass, "", "", serial=serial)

    hass.async_create_background_task(recheck(), "panel_assistant serial recheck")


async def _async_discovered_vendor(
    flow: HaPaneldConfigFlow,
    discovery_info: ZeroconfServiceInfo,
    vendor_label: str,
    runtime: ProfileDiscoveryRuntime | None = None,
) -> ConfigFlowResult:
    """A panel found by its vendor's own announcement (profile `vendor_mdns`).

    The app's health line names the panel when the app answers, and the
    panel is then handled as if it had announced itself; a panel whose app
    does not answer is offered for installation like a network ADB device.
    """
    discovery_allowed = (
        (lambda: runtime.vendor_label(discovery_info) is not None)
        if runtime is not None
        else None
    )
    host = _discovered_host(discovery_info)
    try:
        health = await HaPaneldClient(
            async_get_clientsession(flow.hass), normalize_address(host)
        ).async_get_health()
    except InvalidAddressError:
        return flow.async_abort(reason="invalid_discovery")
    except CannotConnectError, InvalidResponseError:
        health = None
    # HA owns the flow after dispatch. A removed rule or stopped manager must
    # still fence its offer when the health probe completes later.
    if runtime is not None:
        current_label = runtime.vendor_label(discovery_info)
        if current_label is None:
            return flow.async_abort(reason="invalid_discovery")
        vendor_label = current_label
    if health is None:
        instance = discovery_info.name.removesuffix(f".{discovery_info.type}")
        candidate = vendor_candidate(
            flow.hass,
            host,
            instance,
            vendor_label,
            service_type=discovery_info.type
            if runtime is not None and not runtime.uses_supplied_rule(discovery_info)
            else None,
        )
        if candidate is None:
            return flow.async_abort(reason="not_panel")
        candidate["hosts"] = sorted(announced_hosts(discovery_info))
        return await async_integration_discovery(flow, candidate, discovery_allowed)
    if health.discovery_id is None:
        return flow.async_abort(reason="invalid_discovery")
    return await _async_discovered_app(
        flow, discovery_info, health.discovery_id, None, discovery_allowed
    )


def _discovered_host(discovery_info: ZeroconfServiceInfo) -> str:
    """The announced host, by its LAN IPv4 address whenever it has one.

    The app answers each address family from its own responder, and Core keeps
    whichever address it heard last, so a dual-stack panel could be offered by
    IPv6 alone while every other channel names it by IPv4.
    """
    advertised = next(
        (
            address
            for address in (discovery_info.ip_address, *discovery_info.ip_addresses)
            if address.version == 4 and is_allowed_install_address(address)
        ),
        discovery_info.ip_address,
    )
    # An IPv6 literal must be bracketed before a port can follow it; bare, its
    # colons read as a port and every IPv6-only panel was refused here.
    return f"[{advertised}]" if advertised.version == 6 else str(advertised)


def _apply_discovery_title(flow: HaPaneldConfigFlow) -> None:
    """Title this flow, disambiguating both sides of a friendly-name clash."""
    assert flow._pending_health is not None
    panel_id = flow._pending_health.panel_id
    friendly = flow._pending_friendly_name
    announced = _announced_discovery_names(flow)
    assert flow._pending_address is not None
    announced[flow.flow_id] = (friendly, panel_id, flow._pending_address.stored_value)

    if friendly is None:
        _set_discovery_title(flow, panel_id)
        return

    clashing = {
        flow_id: other_panel_id
        for flow_id, (other_friendly, other_panel_id, _address) in announced.items()
        if flow_id != flow.flow_id and other_friendly == friendly
    }
    taken = bool(clashing) or any(
        entry.title == friendly for entry in flow._async_current_entries()
    )
    # A clash is symmetric. Qualifying only the newcomer would leave two cards
    # that still cannot be told apart, so qualify the ones already showing it.
    for progress in flow.hass.config_entries.flow.async_progress_by_handler(DOMAIN):
        other_panel_id = clashing.get(progress["flow_id"])
        if other_panel_id is not None:
            # Keep its address: the other channels and an Ignore match on it.
            progress["context"]["title_placeholders"] = {
                **progress["context"]["title_placeholders"],
                "name": _qualified_name(friendly, other_panel_id),
            }
    _set_discovery_title(
        flow, _qualified_name(friendly, panel_id) if taken else friendly
    )


def _mark_confirmed(flow: HaPaneldConfigFlow) -> None:
    """Keep this card's flow from being closed as a waiting card from now on."""
    flow.context["title_placeholders"] = {
        **flow.context.get("title_placeholders", {}),
        CONFIRMED: "yes",
    }


def _set_discovery_title(flow: HaPaneldConfigFlow, display: str) -> None:
    """Record the rendered title for the card, the form and the created entry."""
    # The address lets the other channels' cards, and an Ignore, find this one.
    assert flow._pending_address is not None
    flow.context["title_placeholders"] = {
        **flow.context.get("title_placeholders", {}),
        "name": display,
        "address": flow._pending_address.stored_value,
    }


def _announced_discovery_names(
    flow: HaPaneldConfigFlow,
) -> dict[str, tuple[str | None, str, str]]:
    """Verified discovery names and endpoints, pruned of finished flows.

    `ConfigFlowContext` is a closed TypedDict, so this cannot ride along in the
    flow context. Keying on flow id makes the store self-pruning.
    """
    store: dict[str, tuple[str | None, str, str]] = flow.hass.data.setdefault(
        DOMAIN, {}
    ).setdefault(_DATA_DISCOVERY_NAMES, {})
    live = {
        progress["flow_id"]
        for progress in flow.hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    }
    for flow_id in [f for f in store if f not in live and f != flow.flow_id]:
        del store[flow_id]
    return store


def has_verified_discovery_address(hass: HomeAssistant, address: PanelAddress) -> bool:
    """Whether a live discovery has verified this exact endpoint as its panel.

    The card's presentation address can change before a user's replacement
    endpoint answers, so only the original verified address grants access.
    """
    live = {
        progress["flow_id"]
        for progress in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    }
    store: dict[str, tuple[str | None, str, str]] = hass.data.get(DOMAIN, {}).get(
        _DATA_DISCOVERY_NAMES, {}
    )
    return any(
        flow_id in live and verified == address.stored_value
        for flow_id, (_friendly, _panel_id, verified) in store.items()
    )


def _show_discovery_confirmation(
    flow: HaPaneldConfigFlow, errors: dict[str, str] | None = None
) -> ConfigFlowResult:
    """Show only verified, presentation-safe discovery details."""
    assert flow._pending_address is not None
    assert flow._pending_health is not None
    return flow.async_show_form(
        step_id="confirm_discovery",
        data_schema=vol.Schema({}),
        description_placeholders={
            "address": flow._pending_address.stored_value,
            "panel_name": markdown_literal(
                flow.context.get("title_placeholders", {}).get("name")
                or flow._pending_health.panel_id
            ),
        },
        errors=errors,
    )


def _entry_holds_its_address(
    flow: HaPaneldConfigFlow, entry: ConfigEntry | None = None
) -> bool:
    """Return whether an advertisement must leave this panel's address alone.

    It must while the stored address still answers, or while the panel is
    connected, whose own session then moves the address if it has moved.
    """
    if entry is None:
        if flow.unique_id is None:
            return False
        entry = flow.hass.config_entries.async_entry_for_domain_unique_id(
            DOMAIN, flow.unique_id
        )
    coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
    return coordinator is not None and (
        bool(coordinator.reachable) or coordinator.connected
    )


def _qualified_name(friendly: str, panel_id: str) -> str:
    """Show the panel id only when the friendly name alone is ambiguous."""
    return f"{friendly} ({panel_id})"


def _presentation_safe_name(value: object) -> str | None:
    """Accept an mDNS-advertised name only as bounded, printable, single-line text.

    The TXT record is writable by anything on the LAN, so it is presentation input
    and never an identity. Identity stays with the verified discovery id.
    """
    if not isinstance(value, str):
        return None
    name = value.strip()
    if not name or len(name) > _FRIENDLY_NAME_MAX_LENGTH:
        return None
    if any(unicodedata.category(character).startswith("C") for character in name):
        return None
    if any(character.isspace() and character != " " for character in name):
        return None
    return name


def markdown_literal(value: str) -> str:
    """Keep interpolated device text literal in HA's Markdown descriptions."""
    return "".join(
        f"&#{ord(character)};" if character in "\\`*_{}[]()<>!&:./@" else character
        for character in value
    )


def closes_when_done(
    step: Callable[[HaPaneldConfigFlow, Any], Awaitable[ConfigFlowResult]],
) -> Callable[[HaPaneldConfigFlow, Any], Awaitable[ConfigFlowResult]]:
    """Mark a card's flow RUNNING while any step runs; end it if asked to close.

    Core turns anything but an abort from a flow removed mid-step into an
    unknown-flow error for the person who pressed it, so `close_offers` never
    aborts a running card; it writes CLOSING and the card ends itself here.
    Runs are counted, not flagged: a step can call another, and opening a
    card's dialog runs its step again while an earlier run still waits.
    Every run that ends after CLOSING was written returns the abort.
    """

    @functools.wraps(step)
    async def run(flow: HaPaneldConfigFlow, user_input: Any = None) -> ConfigFlowResult:
        placeholders = flow.context.get("title_placeholders", {})
        if "address" not in placeholders:
            return await step(flow, user_input)
        flow._steps_running += 1
        if RUNNING not in placeholders:
            flow.context["title_placeholders"] = {**placeholders, RUNNING: "yes"}
        try:
            result = await step(flow, user_input)
        finally:
            flow._steps_running -= 1
            placeholders = dict(flow.context["title_placeholders"])
            closing = placeholders.get(RUNNING) == CLOSING
            if flow._steps_running == 0:
                placeholders.pop(RUNNING, None)
                flow.context["title_placeholders"] = placeholders
        if closing:
            return flow.async_abort(reason="already_configured")
        return result

    return run
