"""Property tests for the pure address rules in ``panel_assistant.address``.

Covers peer canonicalisation, interface address normalisation, session
candidate suggestion and the managed endpoint and listener corroboration
choices.
"""

from __future__ import annotations

import ipaddress
from types import SimpleNamespace

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.address import (
    corroborated_listener,
    managed_endpoint,
    session_candidate,
    session_candidates,
)
from custom_components.panel_assistant.client import PanelAddress
from custom_components.panel_assistant.core_http_bindings import usable_panel_address
from custom_components.panel_assistant.wire_values import (
    canonical_peer,
    normalize_interface_address,
)

v4 = st.integers(0, 2**32 - 1).map(ipaddress.IPv4Address)
v6 = st.integers(0, 2**128 - 1).map(ipaddress.IPv6Address)
lan4 = st.builds(
    lambda a, b: ipaddress.IPv4Address(f"192.168.{a}.{b}"),
    st.integers(1, 254),
    st.integers(1, 254),
)
ips = st.one_of(v4, v6, lan4)
ip_text = st.one_of(
    ips.map(str),
    ips.map(lambda a: a.exploded),
    v4.map(lambda a: f"::ffff:{a}"),
    ips.map(lambda a: f"{a}%eth0"),
    st.text(max_size=50),
    st.none(),
)
host_text = st.one_of(lan4.map(str), v4.map(str), v6.map(str))
pool_host = st.sampled_from(["192.168.1.5", "192.168.1.6", "10.20.30.2", "fe80::1"])
ports = st.integers(1, 65535)
stored_st = st.builds(PanelAddress, host_text, ports)


@given(ip_text)
def test_canonical_peer_is_idempotent_and_parses(remote):
    """A canonical peer is a fixed point of canonicalisation (canonical_peer)."""
    once = canonical_peer(remote)
    if once is not None:
        assert canonical_peer(once) == once
        assert ipaddress.ip_address(once).version in (4, 6)


@given(v4)
def test_ipv4_mapped_peer_equals_plain_ipv4(addr):
    """A v4-mapped v6 peer compares equal to the same v4 peer (address._peer_ip)."""
    assert canonical_peer(f"::ffff:{addr}") == canonical_peer(str(addr)) == str(addr)


@given(ip_text)
def test_normalize_interface_address_accepts_only_usable_canonical(value):
    """Accepted interface addresses are usable, canonical and stable under repeat.

    Promised by normalize_interface_address ("usable unscoped panel address").
    """
    try:
        out = normalize_interface_address(value or "")
    except ValueError:
        return
    parsed = ipaddress.ip_address(out)
    assert usable_panel_address(parsed)
    assert str(parsed) == out
    assert normalize_interface_address(out) == out


@given(ip_text, stored_st)
def test_session_candidate_is_new_private_endpoint(remote, stored):
    """A suggestion is a usable non-public endpoint differing from the stored one.

    Promised by session_candidate ("non-public polling endpoint other than the
    current one"); the stored port is kept.
    """
    cand = session_candidate(remote, stored)
    if cand is None:
        return
    ip = ipaddress.ip_address(cand.host)
    assert not ip.is_global
    assert usable_panel_address(ip)
    assert cand.port == stored.port
    assert canonical_peer(cand.host) != canonical_peer(stored.host)


@given(
    ip_text,
    stored_st,
    st.lists(ip_text.filter(lambda v: v is not None), max_size=5).map(tuple),
    st.one_of(st.none(), ports),
)
def test_session_candidates_are_unique_and_listener_first(
    remote, stored, reported, http_port
):
    """Candidates have no duplicates, none is public, and a moved listener leads.

    Promised by session_candidates ("prefer the panel's interface addresses").
    """
    out = session_candidates(remote, stored, reported, http_port)
    assert len(set(out)) == len(out)
    listener = PanelAddress(stored.host, http_port or stored.port)
    if listener != stored:
        assert out[0] == listener
        rest = out[1:]
    else:
        rest = out
    for cand in rest:
        assert not ipaddress.ip_address(cand.host).is_global
        assert cand.port == listener.port


def _session(reported, remote, port):
    return SimpleNamespace(addresses=tuple(reported), remote=remote, http_port=port)


@given(
    stored_st,
    st.lists(host_text, max_size=4),
    st.one_of(st.none(), host_text),
    st.one_of(st.none(), ports),
)
def test_managed_endpoint_keeps_answering_unidentified_endpoint(
    stored, reported, remote, port
):
    """An answering endpoint with no identified direct listener is never replaced.

    Promised by managed_endpoint's docstring.
    """
    session = _session(reported, remote, port)
    assert (
        managed_endpoint(session, stored, direct_host=None, address_answered=True)
        == stored
    )


@given(
    stored_st,
    st.lists(host_text, max_size=4),
    st.one_of(st.none(), host_text),
    st.one_of(st.none(), ports),
    st.one_of(st.none(), host_text),
    st.one_of(st.none(), host_text),
)
def test_corroborated_listener_is_a_reported_interface_or_known_direct(
    stored, reported, remote, port, direct, http_peer
):
    """A corroborated listener needs the listener port and a reported interface.

    Promised by corroborated_listener ("reported interface serving this
    endpoint at its listener port"); the peer-only branch returns direct_host.
    """
    session = _session(reported, remote, port)
    out = corroborated_listener(session, stored, direct, http_peer)
    if stored.port != port:
        assert out is None
    if out is not None:
        interfaces = {canonical_peer(h) for h in reported}
        assert out in interfaces or (not reported and out == direct)


@given(
    st.lists(pool_host, max_size=3),
    st.one_of(st.none(), pool_host),
    pool_host,
    pool_host,
    ports,
)
def test_corroborated_listener_pool(reported, remote, endpoint_host, direct, port):
    """With few distinct hosts, overlaps hit: the result is always corroborated.

    Promised by corroborated_listener's docstring and its peer-only comment.
    """
    session = _session(reported, remote, port)
    out = corroborated_listener(
        session, PanelAddress(endpoint_host, port), direct, None
    )
    interfaces = {canonical_peer(h) for h in reported}
    if out is not None:
        assert out in interfaces or (
            not reported and out == direct and canonical_peer(remote) == direct
        )
    if not reported and canonical_peer(remote) == direct:
        assert out == direct
    if direct in interfaces or canonical_peer(endpoint_host) in interfaces:
        assert out is not None


@given(
    st.builds(PanelAddress, pool_host, ports),
    st.lists(pool_host, max_size=3),
    st.one_of(st.none(), pool_host),
    st.one_of(st.none(), ports),
)
def test_managed_endpoint_answering_without_direct_is_stored_pool(
    stored, reported, remote, port
):
    """The answering-endpoint guard holds across overlapping reported hosts.

    Promised by managed_endpoint's docstring.
    """
    session = _session(reported, remote, port)
    got = managed_endpoint(session, stored, direct_host=None, address_answered=True)
    assert got == stored


@given(v6, st.sampled_from(["eth0", "wlan0", "1"]))
def test_scoped_ipv6_peer_is_not_a_peer(addr, scope):
    """A zone-scoped IPv6 address never names a peer (address._peer_ip)."""
    assert canonical_peer(f"{addr}%{scope}") is None
