"""Property tests for the address rules in ``panel_assistant.ha_url``.

Covers the credential-free origin filter (``_connection_origin``), the alternate
address list offered to a panel at setup (``async_panel_alternate_urls``) and the
route hints offered after sign-in (``async_connection_urls``), using plain fake
objects for Home Assistant's configuration and network adapters.
"""

from __future__ import annotations

import asyncio
import ipaddress
from types import SimpleNamespace
from unittest.mock import patch

from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import ha_url
from custom_components.panel_assistant.ha_url import (
    MAX_HANDOVER_ALTERNATES,
    NoURLAvailableError,
    _connection_origin,
    async_connection_urls,
    async_panel_alternate_urls,
)

labels = st.from_regex(r"[a-z][a-z0-9]{0,10}", fullmatch=True)
names = st.builds(
    lambda parts, tld: ".".join([*parts, tld]),
    st.lists(labels, min_size=0, max_size=2),
    st.sampled_from(["local", "lan", "example.com", "duckdns.org"]),
)
v4 = st.integers(0, 2**32 - 1).map(ipaddress.IPv4Address)
v6 = st.integers(0, 2**128 - 1).map(ipaddress.IPv6Address)
lan4 = st.builds(
    lambda a, b: ipaddress.IPv4Address(f"192.168.{a}.{b}"),
    st.integers(1, 254),
    st.integers(1, 254),
)
addresses = st.one_of(v4, v6, lan4)


def _host_text(address) -> str:
    return f"[{address}]" if address.version == 6 else str(address)


hosts = st.one_of(names, addresses.map(_host_text))
ports = st.one_of(st.none(), st.integers(1, 65535))
schemes = st.sampled_from(["http", "https"])
urls = st.builds(
    lambda scheme, host, port: (
        f"{scheme}://{host}" + (f":{port}" if port is not None else "")
    ),
    schemes,
    hosts,
    ports,
)
# Arbitrary text and near-URLs, so the filter sees hostile input too.
noise = st.one_of(
    st.text(max_size=80),
    urls,
    urls.map(lambda u: u + "/"),
    urls.map(lambda u: u + "/path"),
    urls.map(lambda u: u + "?q=1"),
    urls.map(lambda u: u + "#frag"),
    urls.map(lambda u: u.replace("://", "://user:pw@")),
    urls.map(lambda u: u.replace("://", "://user@")),
    urls.map(lambda u: u.upper()),
)


@given(noise)
def test_an_admitted_origin_is_a_bare_credential_free_origin(value):
    """An admitted value is scheme, host and optional non-default port only.

    Promised by ``_connection_origin``: it admits "bounded credential-free
    origins" and hands the panel a route, never a path or a secret.
    """
    origin = _connection_origin(value)
    if origin is None:
        return
    assert origin.startswith(("http://", "https://"))
    rest = origin.split("://", 1)[1]
    assert "@" not in rest
    assert not any(char in rest for char in "/?#\\ ")
    assert len(origin) <= 2048
    assert not any(ord(c) <= 32 or ord(c) == 127 for c in origin)


@given(noise)
def test_admitting_an_origin_twice_changes_nothing(value):
    """The canonical origin is a fixed point of the filter.

    Promised by its use in ``async_panel_alternate_urls`` and
    ``async_connection_urls``, which de-duplicate by origin: the stored form
    must itself be admitted and map to itself.
    """
    origin = _connection_origin(value)
    if origin is not None:
        assert _connection_origin(origin) == origin


@given(
    urls,
    st.sampled_from([" ", "\t", "\n", "\x00", "\x7f", "\x1f"]),
    st.integers(0, 5),
)
def test_control_characters_and_spaces_are_refused(url, bad, position):
    """Any space, control byte or DEL anywhere makes the value inadmissible.

    Promised by ``_connection_origin``: it rejects every character at or below
    0x20 and 0x7f before parsing.
    """
    position = min(position, len(url))
    assert _connection_origin(url[:position] + bad + url[position:]) is None


@given(urls, st.integers(2049, 4000))
def test_overlong_values_are_refused(url, length):
    """A value over 2048 characters is refused, however well formed.

    Promised by ``_connection_origin``: "bounded" origins, with the explicit
    2048 limit.
    """
    padded = url + "a" * (length - len(url))
    assert _connection_origin(padded) is None


unreachable_hosts = st.one_of(
    st.just("localhost"),
    st.just("LOCALHOST"),
    st.just("localhost."),
    st.integers(0, 2**24 - 1).map(
        lambda n: f"127.{n >> 16}.{(n >> 8) & 255}.{n & 255}"
    ),
    st.just("0.0.0.0"),
    st.integers(224 << 24, (240 << 24) - 1).map(
        lambda n: str(ipaddress.IPv4Address(n))
    ),
    st.integers(0, 2**16 - 1).map(lambda n: f"169.254.{n >> 8}.{n & 255}"),
    st.just("[::1]"),
    st.just("[::]"),
    st.integers(0, 2**112 - 1).map(
        lambda n: f"[{ipaddress.IPv6Address((0xFF02 << 112) | n)}]"
    ),
    st.integers(0, 2**54 - 1).map(
        lambda n: f"[{ipaddress.IPv6Address((0xFE80 << 112) | n)}]"
    ),
)


@given(schemes, unreachable_hosts, ports)
def test_loopback_unspecified_multicast_and_link_local_hosts_are_refused(
    scheme, host, port
):
    """Loopback, unspecified, multicast, link-local and localhost never pass.

    Promised by the ``async_panel_alternate_urls`` docstring: "Link-local and
    loopback addresses are dropped by the same origin filter".
    """
    url = f"{scheme}://{host}" + (f":{port}" if port is not None else "")
    assert _connection_origin(url) is None


@given(schemes, hosts, ports, st.sampled_from(["/x", "/x/y", "?a=1", "#f"]))
def test_paths_queries_and_fragments_are_refused(scheme, host, port, tail):
    """A value carrying a path, query or fragment is not an origin.

    Promised by ``_connection_origin``: only credential-free origins are
    admitted. A bare ``/`` is the one allowed trailing form.
    """
    url = f"{scheme}://{host}" + (f":{port}" if port is not None else "")
    assert _connection_origin(url + tail) is None


@given(schemes, hosts, st.sampled_from(["u", "user:pw", "a:"]))
def test_embedded_credentials_are_refused(scheme, host, userinfo):
    """A value with user or password information is refused.

    Promised by ``_connection_origin``: origins are "credential-free".
    """
    assert _connection_origin(f"{scheme}://{userinfo}@{host}:8123") is None


@given(urls)
def test_a_trailing_slash_and_the_default_port_do_not_change_the_origin(url):
    """Equivalent spellings of one address give one origin.

    Promised by the de-duplication in ``async_panel_alternate_urls`` and
    ``async_connection_urls``, which rely on ``_connection_origin`` to make
    equivalent addresses compare equal; the code drops a default port.
    """
    origin = _connection_origin(url)
    if origin is None:
        return
    assert _connection_origin(url + "/") == origin
    default = {"http": 80, "https": 443}
    scheme = url.split("://", 1)[0]
    assert not origin.endswith(f":{default[scheme]}")


def _adapter(default, v4s, v6s):
    return {
        "default": default,
        "ipv4": [{"address": a} for a in v4s],
        "ipv6": [{"address": a} for a in v6s],
    }


adapters = st.lists(
    st.builds(
        _adapter,
        st.booleans(),
        st.lists(v4.map(str), max_size=12),
        st.lists(
            st.one_of(v6.map(str), v6.map(lambda a: f"{a}%eth0"), st.just("junk")),
            max_size=12,
        ),
    ),
    max_size=4,
)
internal = st.one_of(st.none(), st.just(""), urls, st.text(max_size=20))


def _run_alternates(adapter_list, internal_url, port, primary, use_ssl=False):
    hass = SimpleNamespace(
        config=SimpleNamespace(
            api=SimpleNamespace(use_ssl=use_ssl, port=port), internal_url=internal_url
        )
    )

    async def fake_adapters(_hass):
        return adapter_list

    async def go():
        with patch.object(ha_url.network, "async_get_adapters", fake_adapters):
            return await async_panel_alternate_urls(hass, primary)

    return asyncio.run(go())


@settings(max_examples=60)
@given(adapters, internal, st.integers(1, 65535), st.one_of(st.none(), urls))
def test_alternates_are_bounded_unique_admitted_and_exclude_the_primary(
    adapter_list, internal_url, port, primary
):
    """Alternates are admitted origins, unique, capped, and never the primary.

    Promised by ``async_panel_alternate_urls``: "every other" address, filtered
    by the origin filter, bounded by ``MAX_HANDOVER_ALTERNATES``.
    """
    result = _run_alternates(adapter_list, internal_url, port, primary)
    assert len(result) <= MAX_HANDOVER_ALTERNATES
    assert len(set(result)) == len(result)
    assert all(_connection_origin(item) == item for item in result)
    if primary and _connection_origin(primary) is not None:
        assert _connection_origin(primary) not in result


@settings(max_examples=60)
@given(adapters, internal, st.integers(1, 65535), st.one_of(st.none(), urls))
def test_no_alternates_are_offered_when_core_terminates_tls_or_has_no_api(
    adapter_list, internal_url, port, primary
):
    """A TLS Core offers no alternates, since an IP fails the host check.

    Promised by the ``async_panel_alternate_urls`` docstring: "nothing when
    Core terminates TLS".
    """
    assert _run_alternates(adapter_list, internal_url, port, primary, True) == []


@settings(max_examples=60)
@given(
    st.lists(lan4, min_size=1, max_size=5, unique=True),
    st.lists(lan4, min_size=1, max_size=5, unique=True),
    st.integers(1, 65535),
)
def test_the_default_interface_is_listed_before_the_others(first, second, port):
    """Default-interface addresses come first, in order, then the rest.

    Promised by the ``async_panel_alternate_urls`` docstring: "with the default
    interface first".
    """
    others = [a for a in second if a not in first]
    adapter_list = [
        _adapter(False, map(str, others), []),
        _adapter(True, map(str, first), []),
    ]
    result = _run_alternates(adapter_list, None, port, None)
    expected = [
        f"http://{a}:{port}" if port != 80 else f"http://{a}" for a in [*first, *others]
    ]
    assert result == expected[:MAX_HANDOVER_ALTERNATES]


@settings(max_examples=60)
@given(
    internal,
    st.one_of(st.none(), urls),
    v4.map(str),
    st.integers(1, 65535),
    st.booleans(),
    st.booleans(),
    st.one_of(st.none(), urls),
    st.one_of(st.none(), urls),
)
def test_connection_urls_are_bounded_unique_admitted_origins(
    internal_url, external_url, local_ip, port, use_ssl, local_only, cloud, instance
):
    """Route hints are at most four unique admitted origins.

    Promised by ``async_connection_urls``: it appends only values that pass the
    origin filter, skips duplicates and returns at most four.
    """
    hass = SimpleNamespace(
        config=SimpleNamespace(
            internal_url=internal_url,
            external_url=external_url,
            api=SimpleNamespace(use_ssl=use_ssl, local_ip=local_ip, port=port),
        )
    )
    user = SimpleNamespace(local_only=local_only)

    def fake_get_url(*_args, **_kwargs):
        if cloud is None:
            raise NoURLAvailableError
        return cloud

    with (
        patch.object(ha_url, "get_url", fake_get_url),
        patch.object(ha_url, "_cloud_instance_url", lambda _hass: instance),
    ):
        result = async_connection_urls(hass, user)
    assert len(result) <= 4
    assert len(set(result)) == len(result)
    assert all(_connection_origin(item) == item for item in result)
    if local_only:
        for remote in (external_url, cloud, instance):
            origin = _connection_origin(remote) if remote else None
            if origin is not None and origin != _connection_origin(internal_url or ""):
                local = {_connection_origin(internal_url or "")}
                if not use_ssl:
                    local.add(_connection_origin(f"http://{local_ip}:{port}"))
                if origin not in local:
                    assert origin not in result
