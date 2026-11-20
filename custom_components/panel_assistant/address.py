"""Where a connected panel can be reached, and the report when it cannot be.

The stored address is where Home Assistant polls the panel. Its authenticated
session supplies peer and interface addresses to try when the panel moves.
An accepted health read proves which panel supplied the address. A managing
session can supply that read itself. The HTTP fallback proves each candidate
at its outbound endpoint.
"""

from __future__ import annotations

import asyncio
import ipaddress
from typing import TYPE_CHECKING, Final

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .client import (
    HaPaneldClient,
    HaPaneldError,
    InvalidAddressError,
    PanelAddress,
    PanelHealth,
    normalize_address,
)
from .const import DOMAIN, help_url

if TYPE_CHECKING:
    from .transport_sessions import PanelSession

# The panel is connected, but the stored address does not answer and the
# session offers no other address to try (it came from the stored one, or
# from an address no panel can be polled at).
ISSUE_PANEL_ADDRESS_UNREACHABLE: Final = "panel_address_unreachable"
# The panel is connected from another address, but a health read there did
# not answer as this panel, so the stored address was left alone.
ISSUE_PANEL_ADDRESS_UNVERIFIED: Final = "panel_address_unverified"
MANAGED_DIRECT_ENDPOINT: Final = "managed_direct_endpoint"


def address_issue_id(entry_id: str) -> str:
    """Return the one Repairs issue ID an entry's address report uses."""
    return f"panel_address_{entry_id}"


def session_candidate(remote: str | None, stored: PanelAddress) -> PanelAddress | None:
    """Return the address a session's peer suggests polling, if it is one.

    The caller supplies the listener port. A peer that is not a usable literal
    address (a proxy hostname, a scoped link-local address) or that is a public one
    yields nothing, so nothing is ever adopted outside the networks a panel
    lives on; a panel reached over a tailnet or carrier-grade NAT is on one.
    """
    if remote is None:
        return None
    try:
        parsed = ipaddress.ip_address(remote)
    except ValueError:
        return None
    if isinstance(parsed, ipaddress.IPv6Address):
        if parsed.ipv4_mapped is not None:
            parsed = parsed.ipv4_mapped
        elif parsed.scope_id is not None:
            # A link-local address is only meaningful on the interface it was
            # seen on, which a URL cannot name.
            return None
    if parsed.is_global or parsed.is_multicast or parsed.is_unspecified:
        return None
    host = f"[{parsed}]" if isinstance(parsed, ipaddress.IPv6Address) else str(parsed)
    try:
        candidate = normalize_address(f"{host}:{stored.port}")
    except InvalidAddressError:
        return None
    if candidate == stored:
        return None
    return candidate


def session_candidates(
    remote: str | None,
    stored: PanelAddress,
    reported: tuple[str, ...] = (),
    http_port: int | None = None,
) -> tuple[PanelAddress, ...]:
    """Prefer the panel's interface addresses over a possible NAT/proxy peer."""
    listener = PanelAddress(stored.host, http_port or stored.port)
    candidates = tuple(
        dict.fromkeys(
            candidate
            for host in (*reported, remote)
            if (candidate := session_candidate(host, listener)) is not None
        )
    )
    if listener != stored:
        return (listener, *candidates)
    return candidates


def managed_endpoint(
    session: PanelSession,
    stored: PanelAddress,
    *,
    direct_host: str | None,
    address_answered: bool,
) -> PanelAddress:
    """Choose an endpoint from the managing panel's current hello.

    An answering endpoint may be a forward, even at the panel's listener
    port. Only a previously identified direct listener or an endpoint without
    working outbound proof can be replaced from the hello alone.
    """
    reported, remote, port = session.addresses, session.remote, session.http_port
    if address_answered and direct_host is None:
        return stored
    if stored.host in reported or direct_host in reported:
        return PanelAddress(stored.host, port or stored.port)
    peer = session_candidate(remote, PanelAddress(stored.host, port or stored.port))
    same_peer = stored.host == remote or (peer is not None and peer.host == direct_host)
    if same_peer:
        return stored if reported else PanelAddress(stored.host, port or stored.port)
    candidates = session_candidates(
        None if reported else remote, stored, reported, port
    )
    for candidate in sorted(candidates, key=lambda candidate: candidate != peer):
        if candidate.host == stored.host:
            continue
        address = ipaddress.ip_address(candidate.host)
        if not (address.is_loopback or address.is_link_local):
            return candidate
    return stored


def corroborated_listener(
    session: PanelSession,
    endpoint: PanelAddress,
    direct_host: str | None,
    http_peer: str | None,
) -> str | None:
    """Return the reported interface serving this endpoint at its listener port."""
    if endpoint.port != session.http_port:
        return None
    for host in (endpoint.host, direct_host, http_peer):
        if host in session.addresses:
            return host
        candidate = session_candidate(host, endpoint)
        if candidate is not None and candidate.host in session.addresses:
            return candidate.host
    # A peer-only hello can carry the port of a listener already corroborated.
    if not session.addresses and direct_host is not None:
        peer = session_candidate(session.remote, endpoint)
        if session.remote == direct_host or (
            peer is not None and peer.host == direct_host
        ):
            return direct_host
    return None


async def async_probe_addresses(
    hass: HomeAssistant, addresses: tuple[PanelAddress, ...]
) -> list[PanelHealth | None]:
    """Read bounded candidates together so a dead primary cannot starve its siblings."""
    http = async_get_clientsession(hass)

    async def probe(address: PanelAddress) -> PanelHealth | None:
        try:
            return await HaPaneldClient(http, address).async_get_health()
        except HaPaneldError:
            return None

    return list(await asyncio.gather(*(probe(address) for address in addresses)))


@callback
def async_raise_address_issue(
    hass: HomeAssistant,
    entry_id: str,
    issue: str,
    *,
    panel: str,
    address: str,
    session_address: str,
) -> None:
    """Report that the stored address does not answer while the panel is connected."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        address_issue_id(entry_id),
        is_fixable=False,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=issue,
        learn_more_url=help_url("repair", issue=issue),
        translation_placeholders={
            "panel": panel,
            "address": address,
            "session_address": session_address,
            "integration_url": "/config/integrations/integration/panel_assistant",
        },
    )


@callback
def async_delete_address_issue(hass: HomeAssistant, entry_id: str) -> None:
    """Withdraw the report once the stored address answers again."""
    ir.async_delete_issue(hass, DOMAIN, address_issue_id(entry_id))
