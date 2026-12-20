"""Addresses on Home Assistant's active native HTTP server."""

from __future__ import annotations

from asyncio import Server
from ipaddress import IPv4Address, IPv6Address, ip_address
from socket import AF_INET, AF_INET6

from homeassistant.core import HomeAssistant

type Address = IPv4Address | IPv6Address


def core_serving_server(hass: HomeAssistant) -> Server | None:
    """Core's native TCP server owns the sockets independently of its AppRunner."""
    server = getattr(hass.http, "_server", None)
    return server if isinstance(server, Server) and server.is_serving() else None


def core_bound_addresses(server: Server, port: int) -> tuple[Address, ...]:
    """The numeric addresses Core bound on its active HTTP port."""
    addresses: list[Address] = []
    for sock in server.sockets:
        if sock.family == AF_INET:
            host, bound_port = sock.getsockname()
        elif sock.family == AF_INET6:
            host, bound_port, _, scope = sock.getsockname()
            if scope:
                host = f"{host}%{scope}"
        else:
            continue
        if bound_port == port:
            addresses.append(ip_address(host))
    return tuple(addresses)


def usable_panel_address(address: Address) -> bool:
    """Whether a panel could be reached at this address from another host."""
    return (
        not address.is_loopback
        and not address.is_link_local
        and not address.is_unspecified
        and not address.is_multicast
        and not (isinstance(address, IPv6Address) and address.scope_id is not None)
    )


def is_private_panel_address(address: Address) -> bool:
    """Whether a specific private address can be used by other LAN devices."""
    return address.is_private and usable_panel_address(address)


def core_panel_addresses(
    hass: HomeAssistant, *, allow_public_detected: bool = False
) -> tuple[Address, ...]:
    """Prefer the covered detected address, then explicit private binds.

    A public detected address can describe an existing native HTTPS route,
    but the optional panel listener always stays on a private interface.
    """
    api = hass.config.api
    if api is None or (server := core_serving_server(hass)) is None:
        return ()
    bound = core_bound_addresses(server, api.port)
    explicit = tuple(
        sorted(
            {address for address in bound if is_private_panel_address(address)},
            key=lambda address: (address.version, int(address)),
        )
    )
    try:
        detected = ip_address(api.local_ip)
    except ValueError:
        return explicit
    allowed = is_private_panel_address(detected) or (
        allow_public_detected and usable_panel_address(detected)
    )
    if allowed and any(
        detected == address
        or (detected.version == address.version and address.is_unspecified)
        for address in bound
    ):
        return (detected, *(address for address in explicit if address != detected))
    return explicit
