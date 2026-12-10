"""Property tests for installer network pinning (``panel_assistant.install_network``).

Covers the LAN address allow rule, hostname validation before resolving,
resolver result parsing, address preference, and pinning and revalidation of an
installer target.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant.client import PanelAddress
from custom_components.panel_assistant.install_network import (
    MAX_INSTALL_HOST_LENGTH,
    MAX_INSTALL_RESOLVER_RESULTS,
    InstallNetworkError,
    InstallNetworkErrorCode,
    PinnedPanelTarget,
    _parse_resolver_results,
    _preferred_address,
    _resolver_hostname,
    async_pin_install_target,
    async_revalidate_install_target,
    is_allowed_install_address,
)

v4 = st.integers(0, 2**32 - 1).map(ipaddress.IPv4Address)
v6 = st.integers(0, 2**128 - 1).map(ipaddress.IPv6Address)
lan4 = st.one_of(
    st.integers(0x0A000000, 0x0AFFFFFF),
    st.integers(0xAC100000, 0xAC1FFFFF),
    st.integers(0xC0A80000, 0xC0A8FFFF),
).map(ipaddress.IPv4Address)
lan6 = st.integers(0xFC << 120, (0xFE << 120) - 1).map(ipaddress.IPv6Address)
lan = st.one_of(lan4, lan6)
any_ip = st.one_of(v4, v6, lan)
ports = st.integers(1, 65535)

label = st.from_regex(r"[a-z0-9]([a-z0-9-]{0,10}[a-z0-9])?", fullmatch=True).filter(
    lambda s: not s.isdigit()
)
hostnames = (
    st.lists(label, min_size=1, max_size=4)
    .map(".".join)
    .filter(lambda h: not _is_numeric_v4(h))
)


def _is_numeric_v4(host: str) -> bool:
    try:
        socket.inet_aton(host)
    except OSError:
        return False
    return True


def _code(
    exc_info: pytest.ExceptionInfo[InstallNetworkError],
) -> InstallNetworkErrorCode:
    return exc_info.value.code


def _entry(address: ipaddress.IPv4Address | ipaddress.IPv6Address, port: int = 8888):
    family = socket.AF_INET if address.version == 4 else socket.AF_INET6
    sockaddr = (
        (str(address), port) if address.version == 4 else (str(address), port, 0, 0)
    )
    return (family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr)


def _fake_hass(results):
    async def run(func, *args):
        if isinstance(results, BaseException):
            raise results
        return results

    return SimpleNamespace(async_add_executor_job=run)


@given(v4)
def test_ipv4_allowed_exactly_in_rfc1918(address):
    """Only 10/8, 172.16/12, 192.168/16 pass (``is_allowed_install_address``)."""
    n = int(address)
    expected = n >> 24 == 10 or n >> 20 == 0xAC1 or n >> 16 == 0xC0A8
    assert is_allowed_install_address(address) is expected


@given(v6)
def test_ipv6_allowed_exactly_in_ula(address):
    """Only unique-local fc00::/7 passes (``is_allowed_install_address``)."""
    expected = int(address) >> 121 == 0x7E
    assert is_allowed_install_address(address) is expected


@given(lan6, st.from_regex(r"[a-z0-9]{1,8}", fullmatch=True))
def test_scoped_ipv6_is_never_allowed(address, scope):
    """A zone-scoped IPv6 address is refused even inside the ULA range."""
    scoped = ipaddress.IPv6Address(f"{address}%{scope}")
    assert is_allowed_install_address(scoped) is False


@given(hostnames)
def test_valid_hostname_is_accepted_lowercased(host):
    """A well-formed DNS name is returned lower-cased and unchanged otherwise."""
    result = _resolver_hostname(host.upper())
    assert result == host.lower()
    assert _resolver_hostname(result) == result


@given(st.text(alphabet=st.characters(exclude_characters="\x00"), max_size=40))
def test_hostname_result_is_always_bounded_ascii_or_invalid_host(host):
    """The resolver hostname is bounded ASCII with valid labels, else INVALID_HOST."""
    try:
        result = _resolver_hostname(host)
    except InstallNetworkError as err:
        assert err.code is InstallNetworkErrorCode.INVALID_HOST
        return
    assert result.isascii()
    assert 0 < len(result) <= MAX_INSTALL_HOST_LENGTH
    assert "%" not in result
    assert not _is_numeric_v4(result)


@given(v4, st.sampled_from([lambda a: str(a), lambda a: str(a).rsplit(".", 1)[0]]))
def test_numeric_ipv4_spellings_are_refused_as_hostnames(address, spell):
    """Numeric IPv4 spellings are refused as names (``_resolver_hostname``)."""
    with pytest.raises(InstallNetworkError) as exc:
        _resolver_hostname(spell(address))
    assert _code(exc) is InstallNetworkErrorCode.INVALID_HOST


@given(hostnames, st.sampled_from(["%eth0", "%", " ", "é"]))
def test_hostname_with_forbidden_character_is_refused(host, junk):
    """Zone ids, spaces and non-ASCII characters make the host invalid."""
    with pytest.raises(InstallNetworkError) as exc:
        _resolver_hostname(host + junk)
    assert _code(exc) is InstallNetworkErrorCode.INVALID_HOST


@given(st.lists(lan, min_size=1, max_size=MAX_INSTALL_RESOLVER_RESULTS))
def test_parse_results_returns_the_set_of_allowed_addresses(addresses):
    """Resolver results parse to exactly the set of their (allowed) addresses."""
    parsed = _parse_resolver_results([_entry(a) for a in addresses])
    assert parsed == frozenset(addresses)
    assert all(is_allowed_install_address(a) for a in parsed)


@given(
    st.lists(lan, max_size=6),
    st.one_of(v4, v6).filter(lambda a: not is_allowed_install_address(a)),
    st.lists(lan, max_size=6),
)
def test_one_unsafe_result_rejects_the_whole_answer(before, bad, after):
    """A single address outside the LAN ranges refuses the whole resolver answer."""
    results = [_entry(a) for a in [*before, bad, *after]]
    with pytest.raises(InstallNetworkError) as exc:
        _parse_resolver_results(results)
    assert _code(exc) is InstallNetworkErrorCode.UNSAFE_TARGET


@given(st.lists(lan4, min_size=MAX_INSTALL_RESOLVER_RESULTS + 1, max_size=40))
def test_too_many_results_are_refused(addresses):
    """More than the maximum number of resolver results is refused."""
    with pytest.raises(InstallNetworkError) as exc:
        _parse_resolver_results([_entry(a) for a in addresses])
    assert _code(exc) is InstallNetworkErrorCode.TOO_MANY_RESULTS


def test_empty_results_are_a_resolution_failure():
    """An empty resolver answer is a resolution failure, not an empty pin set."""
    with pytest.raises(InstallNetworkError) as exc:
        _parse_resolver_results([])
    assert _code(exc) is InstallNetworkErrorCode.RESOLUTION_FAILED


@given(st.frozensets(any_ip, min_size=1, max_size=10), st.randoms())
def test_preferred_address_is_ipv4_first_then_lowest(addresses, rnd):
    """The preferred address is the lowest IPv4, else the lowest IPv6, in any order."""
    chosen = _preferred_address(addresses)
    assert chosen in addresses
    fours = sorted((a for a in addresses if a.version == 4), key=int)
    sixes = sorted((a for a in addresses if a.version == 6), key=int)
    assert chosen == (fours or sixes)[0]
    shuffled = list(addresses)
    rnd.shuffle(shuffled)
    assert _preferred_address(frozenset(shuffled)) == chosen


@settings(max_examples=60)
@given(lan, ports)
def test_literal_target_pins_to_itself(address, port):
    """A literal LAN address pins to itself and keeps the port and original."""
    original = PanelAddress(host=str(address), port=port)
    target = asyncio.run(async_pin_install_target(_fake_hass([]), original))
    assert target.original == original
    assert target.pinned == PanelAddress(host=str(address), port=port)


@settings(max_examples=60)
@given(st.one_of(v4, v6).filter(lambda a: not is_allowed_install_address(a)), ports)
def test_literal_unsafe_target_is_refused(address, port):
    """A literal address outside the LAN ranges is never pinned."""
    with pytest.raises(InstallNetworkError) as exc:
        asyncio.run(
            async_pin_install_target(
                _fake_hass([]), PanelAddress(host=str(address), port=port)
            )
        )
    assert _code(exc) is InstallNetworkErrorCode.UNSAFE_TARGET


@settings(max_examples=60)
@given(hostnames, st.lists(lan, min_size=1, max_size=6, unique=True), ports)
def test_named_target_pins_to_a_resolved_address(host, addresses, port):
    """A named target pins to the preferred resolved address and keeps its name."""
    original = PanelAddress(host=host, port=port)
    hass = _fake_hass([_entry(a, port) for a in addresses])
    target = asyncio.run(async_pin_install_target(hass, original))
    assert target.original == original
    assert ipaddress.ip_address(target.pinned.host) == _preferred_address(
        frozenset(addresses)
    )
    assert target.pinned.port == port


@settings(max_examples=60)
@given(
    hostnames,
    st.lists(lan, min_size=1, max_size=5, unique=True),
    st.integers(0, 4),
    ports,
)
def test_revalidate_requires_pinned_address_still_resolved(
    host, addresses, index, port
):
    """Revalidation passes only while the name still resolves to the pinned address."""
    pinned = addresses[index % len(addresses)]
    target = PinnedPanelTarget(
        original=PanelAddress(host=host, port=port),
        pinned=PanelAddress(host=str(pinned), port=port),
    )
    hass = _fake_hass([_entry(a, port) for a in addresses])
    assert asyncio.run(async_revalidate_install_target(hass, target)) is target

    gone = [_entry(a, port) for a in addresses if a != pinned]
    if gone:
        with pytest.raises(InstallNetworkError) as exc:
            asyncio.run(async_revalidate_install_target(_fake_hass(gone), target))
        assert _code(exc) is InstallNetworkErrorCode.PINNED_TARGET_REMOVED


@settings(max_examples=60)
@given(lan, lan, ports)
def test_revalidate_literal_original_must_equal_pin(original, pinned, port):
    """A literal original host keeps its exact pin: any different pin is removed."""
    target = PinnedPanelTarget(
        original=PanelAddress(host=str(original), port=port),
        pinned=PanelAddress(host=str(pinned), port=port),
    )
    if original == pinned:
        assert (
            asyncio.run(async_revalidate_install_target(_fake_hass([]), target))
            is target
        )
    else:
        with pytest.raises(InstallNetworkError) as exc:
            asyncio.run(async_revalidate_install_target(_fake_hass([]), target))
        assert _code(exc) is InstallNetworkErrorCode.PINNED_TARGET_REMOVED


@given(
    lan, st.one_of(v4, v6).filter(lambda a: not is_allowed_install_address(a)), ports
)
def test_revalidate_refuses_unsafe_pin_and_port_change(good, bad, port):
    """An unsafe pinned address or a changed port is never revalidated."""
    unsafe = PinnedPanelTarget(
        original=PanelAddress(host=str(bad), port=port),
        pinned=PanelAddress(host=str(bad), port=port),
    )
    with pytest.raises(InstallNetworkError) as exc:
        asyncio.run(async_revalidate_install_target(_fake_hass([]), unsafe))
    assert _code(exc) is InstallNetworkErrorCode.UNSAFE_TARGET

    moved = PinnedPanelTarget(
        original=PanelAddress(host=str(good), port=port),
        pinned=PanelAddress(host=str(good), port=port % 65535 + 1),
    )
    with pytest.raises(InstallNetworkError) as exc:
        asyncio.run(async_revalidate_install_target(_fake_hass([]), moved))
    assert _code(exc) is InstallNetworkErrorCode.PINNED_TARGET_REMOVED


@given(st.integers(1, 63))
def test_hostname_length_limit_is_enforced(tail):
    """A name over the maximum host length is invalid; one at the limit is not."""
    at_limit = ".".join(["a" * 63] * 3 + ["a" * 61])
    assert len(at_limit) == MAX_INSTALL_HOST_LENGTH
    assert _resolver_hostname(at_limit) == at_limit
    too_long = ".".join(["a" * 63] * 3 + ["a" * 61, "b" * tail])
    with pytest.raises(InstallNetworkError) as exc:
        _resolver_hostname(too_long)
    assert _code(exc) is InstallNetworkErrorCode.INVALID_HOST
