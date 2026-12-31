"""Property tests for ``panel_assistant.discovery``.

Covers the pure helpers of the discovery cards: which announced addresses may
identify a device, how a card's host set is built from its own host and its
announcement, the preferred announced host, the vendor service match, the
LAN-address filter, the bounded display name and the Markdown-literal escape.
"""

from __future__ import annotations

import html
import ipaddress
import unicodedata
from types import SimpleNamespace

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.client import normalize_address
from custom_components.panel_assistant.discovery import (
    _FRIENDLY_NAME_MAX_LENGTH,
    _discovered_host,
    _lan_address,
    _presentation_safe_name,
    _vendor_service_label,
    announced_hosts,
    markdown_literal,
)
from custom_components.panel_assistant.discovery_cards import _with_announced
from custom_components.panel_assistant.install_network import (
    is_allowed_install_address,
)
from custom_components.panel_assistant.profile_discovery_runtime import (
    _vendor_service_rules,
)

v4 = st.integers(0, 2**32 - 1).map(ipaddress.IPv4Address)
v6 = st.integers(0, 2**128 - 1).map(ipaddress.IPv6Address)
lan4 = st.builds(
    lambda a, b: ipaddress.IPv4Address(f"192.168.{a}.{b}"),
    st.integers(1, 254),
    st.integers(1, 254),
)
scoped6 = st.builds(
    lambda a, s: ipaddress.IPv6Address(f"{a}%{s}"),
    st.integers(2**120, 2**121).map(ipaddress.IPv6Address),
    st.sampled_from(["eth0", "wlan0", "1"]),
)
special = st.sampled_from(
    [
        ipaddress.ip_address(a)
        for a in ("169.254.1.1", "127.0.0.1", "224.0.0.251", "0.0.0.0", "fe80::1")
    ]
)
ips = st.one_of(v4, v6, lan4, lan4, scoped6, special)


def _info(first, rest):
    return SimpleNamespace(ip_address=first, ip_addresses=rest)


def _excluded(address) -> bool:
    return (
        address.is_link_local
        or address.is_loopback
        or address.is_multicast
        or address.is_unspecified
        or getattr(address, "scope_id", None) is not None
    )


@given(ips, st.lists(ips, max_size=6))
def test_announced_hosts_keep_only_addresses_that_name_one_device(first, rest):
    """Only non-link-local, loopback, multicast, unspecified or scoped addresses
    survive, and every surviving one was announced (discovery.announced_hosts)."""
    result = announced_hosts(_info(first, rest))
    allowed = {str(a) for a in (first, *rest) if not _excluded(a)}
    assert result == allowed


hosts_text = st.sets(
    st.one_of(lan4.map(str), st.sampled_from(["[fd00::1]", "panel.local", "a"])),
    max_size=5,
)
announced_values = st.one_of(
    hosts_text.map(list),
    hosts_text.map(tuple),
    hosts_text.map(frozenset),
    st.none(),
    st.text(max_size=5),
    st.lists(st.one_of(st.integers(), st.text(max_size=4)), max_size=4),
)


@given(st.one_of(st.none(), lan4.map(str)), announced_values)
def test_with_announced_always_keeps_own_host_and_drops_foreign_announcements(
    own, announced
):
    """A card's own host is always present; the announcement's hosts join only
    while it still names that host (discovery._with_announced docstring)."""
    result = _with_announced(own, announced)
    if own is None:
        assert result == frozenset()
        return
    assert own in result
    usable = (
        {h for h in announced if isinstance(h, str)}
        if isinstance(announced, (list, tuple, set, frozenset))
        else set()
    )
    if own in usable:
        assert result == usable | {own}
    else:
        assert result == frozenset({own})


@given(v4, st.lists(st.one_of(v4, v6, lan4), max_size=5))
def test_discovered_host_prefers_a_lan_ipv4_address(first, rest):
    """A LAN IPv4 address in the announcement is always the chosen host
    (discovery._discovered_host docstring)."""
    result = _discovered_host(_info(first, rest))
    lan = [
        a for a in (first, *rest) if a.version == 4 and is_allowed_install_address(a)
    ]
    if lan:
        assert result == str(lan[0])
    else:
        assert result == str(first)


@given(v6)
def test_discovered_host_brackets_ipv6_so_it_reparses(address):
    """An IPv6-only announcement is returned bracketed and parses back to
    the same address (discovery._discovered_host comment on bare IPv6)."""
    result = _discovered_host(_info(address, []))
    assert result == f"[{address}]"
    assert normalize_address(result).host == str(address)


@given(
    st.one_of(
        lan4.map(str), v4.map(str), v6.map(lambda a: f"[{a}]"), st.text(max_size=12)
    )
)
def test_lan_address_only_gives_allowed_hosts(host):
    """A returned address is one the installer may use: a literal IP host is
    inside the allowed LAN ranges and the pair matches normalisation
    (discovery._lan_address docstring)."""
    result = _lan_address(host)
    if result is None:
        return
    stored, shown = result
    assert stored == normalize_address(host).stored_value
    assert shown == normalize_address(host).host
    try:
        literal = ipaddress.ip_address(shown.strip("[]"))
    except ValueError:
        return
    assert is_allowed_install_address(literal)


rules = _vendor_service_rules()
rule_cases = st.sampled_from(rules)
suffix = st.text(
    alphabet=st.characters(whitelist_categories=("Ll", "Nd"), max_codepoint=127),
    max_size=8,
)


@given(rule_cases, suffix, st.booleans())
def test_vendor_label_matches_supplied_names_case_insensitively(rule, tail, upper):
    """A service of a supplied type whose name fits the supplied pattern gets the
    vendor's label, regardless of case (discovery._vendor_service_label)."""
    service_type, pattern, label = rule
    name = pattern.replace("*", tail)
    if upper:
        name, service_type = name.upper(), service_type.upper()
    info = SimpleNamespace(type=service_type, name=name)
    assert _vendor_service_label(info) == label


@given(rule_cases, suffix)
def test_vendor_label_refuses_other_service_types(rule, tail):
    """A name that fits a pattern under a different service type is not matched,
    so a shared name never widens the match (_vendor_service_rules docstring)."""
    service_type, pattern, _ = rule
    info = SimpleNamespace(type="_other._tcp.local.", name=pattern.replace("*", tail))
    assert service_type != info.type
    assert _vendor_service_label(info) is None


name_text = st.one_of(
    st.text(max_size=100),
    st.text(alphabet="ab \t\n\u00a0\u2003\x00\u200b", max_size=90),
    st.text(alphabet="ab ", min_size=55, max_size=90),
    st.builds(
        lambda a, w, b: a + w + b,
        st.text(alphabet="ab", min_size=1, max_size=5),
        st.sampled_from(["\u00a0", "\u2003", "\u3000", "\t", " "]),
        st.text(alphabet="ab", min_size=1, max_size=5),
    ),
)


@given(st.one_of(st.none(), st.integers(), st.binary(), name_text))
def test_presentation_name_is_bounded_printable_single_line(value):
    """An accepted name is stripped, non-empty, within the length bound and free
    of control characters and non-space whitespace
    (discovery._presentation_safe_name docstring)."""
    result = _presentation_safe_name(value)
    if result is None:
        return
    assert isinstance(value, str)
    assert result == value.strip()
    assert 0 < len(result) <= _FRIENDLY_NAME_MAX_LENGTH
    assert not any(unicodedata.category(c).startswith("C") for c in result)
    assert not any(c.isspace() and c != " " for c in result)


@given(name_text)
def test_presentation_name_is_idempotent(value):
    """Accepting an accepted name returns it unchanged
    (discovery._presentation_safe_name)."""
    first = _presentation_safe_name(value)
    if first is not None:
        assert _presentation_safe_name(first) == first


markup_text = st.one_of(
    st.sampled_from(["&#58;", "&amp;", "a&#42;b", "&lt;x&gt;", "&"]),
    st.text(max_size=60),
    st.text(alphabet="\\`*_{}[]()<>!&:./@ab158; #", max_size=40),
)


@given(markup_text)
def test_markdown_literal_escapes_markup_and_decodes_back(value):
    """Device text is returned with no Markdown-active character left bare, and
    decoding the entities restores the original (discovery.markdown_literal)."""
    result = markdown_literal(value)
    stripped = html.unescape(result)
    assert stripped == value
    bare = result
    for character in value:
        if character in "\\`*_{}[]()<>!:./@":
            bare = bare.replace(f"&#{ord(character)};", "")
    assert not any(c in bare for c in "\\`*_{}[]()<>!:./@")
