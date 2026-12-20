"""Property tests for ``panel_assistant.core_http_bindings``.

Covers the addresses read off Core's serving socket, the usable and private
address predicates, and the ordered list of panel-reachable addresses.
"""

from __future__ import annotations

import ipaddress
from asyncio import Server
from socket import AF_INET, AF_INET6, AF_UNIX
from types import SimpleNamespace

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.core_http_bindings import (
    core_bound_addresses,
    core_panel_addresses,
    core_serving_server,
    is_private_panel_address,
    usable_panel_address,
)

PORT = 8123

v4 = st.one_of(
    st.integers(0, 2**32 - 1),
    st.sampled_from([0, 1, 2**32 - 1, 0xC0A80001, 0x0A140001, 0x7F000001]),
).map(ipaddress.IPv4Address)
v6 = st.one_of(
    st.integers(0, 2**128 - 1),
    st.sampled_from([0, 1, 0xFE80 << 112, 0xFD00 << 112 | 5, 0xFF02 << 112]),
).map(ipaddress.IPv6Address)
addr = st.one_of(v4, v6)
ports = st.sampled_from([PORT, PORT, 80, 443, 0, 65535])


class FakeSocket:
    def __init__(self, family, name):
        self.family = family
        self._name = name

    def getsockname(self):
        return self._name


class FakeServer(Server):
    def __init__(self, sockets, serving=True):
        self._fake_sockets = sockets
        self._fake_serving = serving

    @property
    def sockets(self):
        return tuple(self._fake_sockets)

    def is_serving(self):
        return self._fake_serving


def sock_for(address, port, scope=0):
    if address.version == 4:
        return FakeSocket(AF_INET, (str(address), port))
    return FakeSocket(AF_INET6, (str(address), port, 0, scope))


bound_socks = st.tuples(addr, ports).map(lambda t: (t[0], t[1]))


def hass_for(server, local_ip, port=PORT, api=True):
    http = SimpleNamespace(_server=server)
    config = SimpleNamespace(
        api=SimpleNamespace(port=port, local_ip=local_ip) if api else None
    )
    return SimpleNamespace(http=http, config=config)


@given(st.lists(bound_socks, max_size=8), st.integers(0, 3))
def test_bound_addresses_keep_matching_port_in_order(entries, extra):
    """Only IP sockets on the requested port are returned, in socket order.

    Promised by ``core_bound_addresses`` ("addresses Core bound on its active
    HTTP port"); other families are skipped.
    """
    socks = [sock_for(a, p) for a, p in entries]
    socks += [FakeSocket(AF_UNIX, "/tmp/x")] * extra
    result = core_bound_addresses(FakeServer(socks), PORT)
    assert result == tuple(a for a, p in entries if p == PORT)


@given(v6, st.integers(1, 50))
def test_bound_scoped_v6_keeps_its_scope(address, scope):
    """A scoped IPv6 bind is reported with that scope id.

    Promised by ``core_bound_addresses`` (scope appended as ``%scope``).
    """
    (result,) = core_bound_addresses(FakeServer([sock_for(address, PORT, scope)]), PORT)
    assert result.scope_id == str(scope)
    assert result.packed == address.packed


@given(addr)
def test_private_address_is_usable(address):
    """A private panel address is always a usable panel address.

    Promised by ``is_private_panel_address`` (private and usable).
    """
    if is_private_panel_address(address):
        assert usable_panel_address(address)
        assert address.is_private


@given(addr)
def test_usable_rejects_unreachable_classes(address):
    """Loopback, link-local, unspecified and multicast are never usable.

    Promised by ``usable_panel_address`` ("reached from another host").
    """
    if (
        address.is_loopback
        or address.is_link_local
        or address.is_unspecified
        or address.is_multicast
    ):
        assert not usable_panel_address(address)


@given(v6, st.integers(1, 50))
def test_scoped_v6_is_never_usable(address, scope):
    """A scoped IPv6 address cannot be used from another host.

    Promised by ``usable_panel_address`` (scope_id check).
    """
    scoped = ipaddress.IPv6Address(f"{address}%{scope}")
    assert not usable_panel_address(scoped)
    assert not is_private_panel_address(scoped)


@given(
    st.lists(addr, max_size=8),
    addr,
    st.booleans(),
    st.booleans(),
)
def test_panel_addresses_are_usable_unique_and_bound(
    binds, detected, allow_public, bind_detected
):
    """Results are usable, unique, and each is bound or covered by a wildcard.

    Promised by ``core_panel_addresses`` ("explicit private binds" plus the
    covered detected address); public detected only when allowed.
    """
    if bind_detected:
        binds = [*binds, detected]
    server = FakeServer([sock_for(a, PORT) for a in binds])
    result = core_panel_addresses(
        hass_for(server, str(detected)), allow_public_detected=allow_public
    )
    assert len(set(result)) == len(result)
    for item in result:
        assert usable_panel_address(item)
        if not allow_public:
            assert is_private_panel_address(item)
        covered = item in binds or any(
            b.is_unspecified and b.version == item.version for b in binds
        )
        assert covered
    # explicit private binds always appear
    for b in binds:
        if is_private_panel_address(b):
            assert b in result


@given(st.lists(addr, max_size=8), addr, st.booleans())
def test_panel_addresses_order_detected_first_then_sorted(
    binds, detected, allow_public
):
    """The detected address leads; the explicit binds follow in sorted order.

    Promised by ``core_panel_addresses`` ("Prefer the covered detected
    address, then explicit private binds").
    """
    server = FakeServer([sock_for(a, PORT) for a in binds])
    result = core_panel_addresses(
        hass_for(server, str(detected)), allow_public_detected=allow_public
    )
    rest = result[1:] if result and result[0] == detected else result
    key = [(a.version, int(a)) for a in rest]
    assert key == sorted(key)
    if detected in result:
        assert result[0] == detected


@given(st.lists(addr, max_size=6), st.text(max_size=12))
def test_panel_addresses_unparseable_detected_gives_explicit_only(binds, text):
    """An unparseable detected address falls back to the explicit private binds.

    Promised by ``core_panel_addresses`` (ValueError path).
    """
    try:
        ipaddress.ip_address(text)
        return
    except ValueError:
        pass
    server = FakeServer([sock_for(a, PORT) for a in binds])
    result = core_panel_addresses(hass_for(server, text))
    expected = sorted(
        {b for b in binds if is_private_panel_address(b)},
        key=lambda a: (a.version, int(a)),
    )
    assert result == tuple(expected)


@given(st.lists(addr, max_size=4), addr)
def test_panel_addresses_empty_without_api_or_serving_server(binds, detected):
    """No API, or a server that is not serving, yields no addresses.

    Promised by ``core_panel_addresses`` / ``core_serving_server``.
    """
    socks = [sock_for(a, PORT) for a in binds]
    assert (
        core_panel_addresses(hass_for(FakeServer(socks), str(detected), api=False))
        == ()
    )
    stopped = FakeServer(socks, serving=False)
    assert core_serving_server(hass_for(stopped, str(detected))) is None
    assert core_panel_addresses(hass_for(stopped, str(detected))) == ()
    assert core_panel_addresses(hass_for(None, str(detected))) == ()
