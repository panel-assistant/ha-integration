"""Property tests for ``panel_assistant.announced_addresses``.

Covers the address list built from a panel's announcement (order, bound,
port rule, which addresses are admitted), the hand-over of addresses between
two discovery flows, and the authority text used in refusal logs.
"""

from __future__ import annotations

import ipaddress
from types import SimpleNamespace

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.announced_addresses import (
    _ADDRESSES_MAX,
    _authority,
    _error_text,
    announced_addresses,
    hand_over_addresses,
)
from custom_components.panel_assistant.client import PanelAddress, normalize_address

PANEL_TYPE = "_ha-paneld._tcp.local."
v4 = st.integers(0, 2**32 - 1).map(ipaddress.IPv4Address)
v6 = st.integers(0, 2**128 - 1).map(ipaddress.IPv6Address)
lan4 = st.builds(
    lambda a, b: ipaddress.IPv4Address(f"192.168.{a}.{b}"),
    st.integers(1, 254),
    st.integers(1, 254),
)
ips = st.one_of(v4, v6, lan4)
ports = st.integers(1, 65535)
types = st.sampled_from([PANEL_TYPE, "_http._tcp.local.", "_other._tcp.local."])
first_hosts = st.one_of(
    lan4.map(str),
    v6.map(lambda a: f"[{a}]"),
    st.from_regex(r"[a-z][a-z0-9-]{0,12}\.local", fullmatch=True),
)


@st.composite
def announcements(draw):
    """A fake announcement, the first host and the announced address set."""
    pool = draw(st.lists(ips, max_size=10))
    primary = draw(st.one_of(st.none(), st.sampled_from(pool) if pool else st.none()))
    info = SimpleNamespace(
        type=draw(types),
        port=draw(ports),
        ip_address=primary if primary is not None else draw(ips),
        ip_addresses=draw(st.permutations(pool)) if pool else [],
    )
    announced = frozenset(str(a) for a in pool if draw(st.booleans())) | frozenset(
        str(a) for a in draw(st.lists(ips, max_size=3))
    )
    return draw(first_hosts), info, announced


@given(announcements())
def test_first_address_is_the_preferred_host_and_list_is_bounded(case):
    """The preferred host leads; the list is unique and at most six long.

    Promised by ``announced_addresses`` (host discovery prefers comes first)
    and ``_ADDRESSES_MAX``.
    """
    first_host, info, announced = case
    result = announced_addresses(first_host, info, announced)
    port = f":{info.port}" if info.type == PANEL_TYPE else ""
    assert result is not None
    assert result[0] == normalize_address(f"{first_host}{port}")
    assert len(result) <= _ADDRESSES_MAX
    assert len(set(result)) == len(result)


@given(announcements())
def test_other_addresses_are_announced_ones_ipv4_first(case):
    """Extra addresses are only announced ones, and IPv4 comes before IPv6.

    Promised by ``announced_addresses``: other addresses that name only this
    device follow, IPv4 before IPv6.
    """
    first_host, info, announced = case
    result = announced_addresses(first_host, info, announced)
    assert result is not None
    allowed = {
        ipaddress.ip_address(a)
        for a in (info.ip_address, *info.ip_addresses)
        if str(a) in announced
    }
    extras = result[1:]
    versions = []
    for address in extras:
        ip = ipaddress.ip_address(address.host)
        if address != normalize_address(first_host):
            assert ip in allowed
        versions.append(ip.version)
    assert versions == sorted(versions)


@given(announcements())
def test_port_only_for_the_panel_service_type(case):
    """Only the panel's own service type carries the SRV port onto addresses.

    Promised by the comment in ``announced_addresses``: a vendor's SRV port is
    its own service, not the panel HTTP listener.
    """
    first_host, info, announced = case
    result = announced_addresses(first_host, info, announced)
    assert result is not None
    if info.type == PANEL_TYPE:
        assert all(a.port == info.port for a in result)
    else:
        default = normalize_address(first_host).port
        assert all(a.port == default for a in result)


@given(announcements(), st.sampled_from(["", "  ", "http://x", "a b", "h:"]))
def test_malformed_first_host_gives_none(case, bad):
    """A first host that cannot be normalised yields None, not a partial list.

    Promised by the ``announced_addresses`` docstring (None if malformed).
    """
    _, info, announced = case
    assert announced_addresses(bad, info, announced) is None


@given(announcements())
def test_nothing_announced_means_only_the_first_host(case):
    """With no announced addresses, only the preferred host is offered.

    Promised by ``announced_addresses``: only addresses the announcement
    carried that name this device follow the preferred host.
    """
    first_host, info, _ = case
    result = announced_addresses(first_host, info, frozenset())
    assert result is not None
    assert len(result) == 1


addr_keys = st.builds(
    PanelAddress,
    host=lan4.map(str),
    port=st.integers(1, 12),
)
flow_maps = st.dictionaries(addr_keys, st.just(frozenset({"a"})), max_size=9)


def _flow(mapping):
    return SimpleNamespace(_discovery_addresses=mapping)


@given(flow_maps, st.one_of(st.none(), flow_maps))
def test_hand_over_only_adds_new_addresses_within_the_bound(mine, heard):
    """A handover keeps existing addresses and adds new ones up to six.

    Promised by ``hand_over_addresses`` and ``_ADDRESSES_MAX``.
    """
    heard_map = None if heard is None else {k: frozenset({"h"}) for k in heard}
    before = dict(mine)
    flow = _flow(mine)
    hand_over_addresses(flow, _flow(heard_map))
    after = flow._discovery_addresses
    assert list(after)[: len(before)] == list(before)
    assert all(after[k] == before[k] for k in before)
    assert set(after) <= set(before) | set(heard_map or {})
    assert len(after) <= max(len(before), _ADDRESSES_MAX)
    if len(before) < _ADDRESSES_MAX:
        wanted = list(before) + [k for k in (heard_map or {}) if k not in before]
        assert list(after) == wanted[: max(len(before), _ADDRESSES_MAX)]


@given(flow_maps)
def test_hand_over_to_a_flow_without_addresses_is_a_no_op(heard):
    """A flow that is not reading health gets nothing; the hearing flow is untouched.

    Promised by ``hand_over_addresses`` (only a flow still reading its panel's
    health receives addresses).
    """
    before = dict(heard)
    probing = _flow(None)
    hand_over_addresses(probing, _flow(heard))
    assert probing._discovery_addresses is None
    assert heard == before


@given(ips, ports)
def test_authority_round_trips_through_normalisation(ip, port):
    """The logged authority reads back as the same address.

    Promised by ``_authority``: IPv6 hosts are bracketed so host and port stay
    distinct, matching ``normalize_address``.
    """
    address = normalize_address(f"[{ip}]:{port}" if ip.version == 6 else f"{ip}:{port}")
    assert normalize_address(_authority(address)) == address


@given(st.text(max_size=30))
def test_error_text_names_the_cause_type(text):
    """The error text names the underlying cause's type, with its message if any.

    Promised by ``_error_text``: the network error itself, briefly.
    """
    cause = OSError(text) if text else OSError()
    try:
        raise RuntimeError("wrapper") from cause
    except RuntimeError as err:
        result = _error_text(err)
    assert result.startswith("OSError")
    assert (result == "OSError") == (str(cause) == "")
    assert _error_text(cause) == result
