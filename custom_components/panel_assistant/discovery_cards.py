"""The cards that offer a panel on the network, and closing those it outgrew."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant, callback

from .client import PanelAddress, normalize_address
from .client_errors import InvalidAddressError
from .const import DOMAIN

# Set in a card's own title placeholders the moment someone presses its button:
# the flow is theirs from then on, though Core keeps reporting the card's step
# until the press has been handled. The card's title shows only {name}.
CONFIRMED = "confirmed"
# Set in a card's title placeholders while one of its steps runs (the flow sets
# it; see `closes_when_done`). A card is never aborted then: `close_offers` writes
# CLOSING instead, and the flow ends itself once that step returns.
RUNNING = "running"
CLOSING = "closing"

_DATA_CARD_HOSTS = "discovery_card_hosts"
_DATA_CARD_SERIALS = "discovery_card_serials"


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


def _card_hosts(hass: HomeAssistant, flow: Any) -> frozenset[str]:
    """Every host by which this card names its panel."""
    return _with_announced(
        _host_of(flow["context"].get("title_placeholders", {}).get("address")),
        _card_hosts_store(hass).get(flow["flow_id"]),
    )


def announced_addresses(hass: HomeAssistant) -> set[PanelAddress]:
    """Where the panels on waiting cards may be: each host, at the shown port."""
    return {
        PanelAddress(host, normalize_address(shown).port)
        for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        if (shown := flow["context"].get("title_placeholders", {}).get("address"))
        for host in _card_hosts(hass, flow)
    }


def _wanted(address: str, hosts: frozenset[str]) -> frozenset[str]:
    own = _host_of(address)
    return hosts | {own} if own is not None else hosts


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
