"""Property tests for ``panel_assistant.refused_hellos``.

Covers address parsing, the bounded store of refused sightings, forgetting,
the freshness window of the lookup by address, and the log de-duplication
and level of a recorded refusal. A plain object with a ``data`` dict stands in
for Home Assistant and the clock is a controlled counter.
"""

from __future__ import annotations

import ipaddress
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import refused_hellos as rh
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.transport_protocol import ERR_ENTRY_REMOVED

T0 = datetime(2026, 1, 1, tzinfo=UTC)

v4 = st.integers(0, 2**32 - 1).map(ipaddress.IPv4Address)
v6 = st.integers(0, 2**128 - 1).map(ipaddress.IPv6Address)
lan4 = st.builds(
    lambda a, b: ipaddress.IPv4Address(f"192.168.{a}.{b}"),
    st.integers(1, 254),
    st.integers(1, 254),
)
ips = st.one_of(v4, v6, lan4)
dids = st.text("abcdef0123456789", min_size=1, max_size=6)
codes = st.sampled_from(["entry_removed", "no_entry", "other"])


class Clock:
    """A settable replacement for ``dt_util.utcnow``."""

    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


def _world() -> tuple[SimpleNamespace, Clock]:
    return SimpleNamespace(data={}), Clock()


def _record(hass, did, code="no_entry", addresses=(), peer=None):
    rh.async_record_refused_hello(hass, did, code, tuple(addresses), peer)


@given(ips, st.booleans())
def test_ip_parses_text_and_brackets(address, bracket):
    """``_ip`` accepts an address with or without brackets and unwraps mapped v4.

    Promised by ``_ip`` in refused_hellos (strips brackets, returns the IPv4
    form of an IPv4-mapped address).
    """
    text = f"[{address}]" if bracket else str(address)
    parsed = rh._ip(text)
    mapped = getattr(address, "ipv4_mapped", None)
    assert parsed == (mapped or address)


@given(st.one_of(st.none(), st.text(max_size=40)))
def test_ip_never_raises_and_returns_an_address_or_none(value):
    """``_ip`` maps any text, or None, to an address object or None.

    Promised by the ``_ip`` return type and its callers, which pass raw
    reported strings.
    """
    result = rh._ip(value)
    assert result is None or isinstance(
        result, (ipaddress.IPv4Address, ipaddress.IPv6Address)
    )
    assert rh._ip("") is None


@given(
    st.lists(
        st.tuples(st.integers(0, 24).map(lambda n: f"panel{n}"), codes),
        min_size=30,
        max_size=60,
    ),
)
def test_store_is_bounded_and_keeps_the_newest(events):
    """The store never holds more than MAX_REFUSED_HELLOS and drops the oldest.

    Promised by ``MAX_REFUSED_HELLOS`` and ``async_record_refused_hello``.
    """
    hass, clock = _world()
    last_seen: dict[str, int] = {}
    with patch.object(rh.dt_util, "utcnow", clock):
        for index, (did, code) in enumerate(events):
            clock.now = T0 + timedelta(seconds=index)
            _record(hass, did, code)
            last_seen[did] = index
            store = hass.data[DOMAIN][rh.DATA_REFUSED_HELLOS]
            assert len(store) == min(len(last_seen), rh.MAX_REFUSED_HELLOS)
            assert did in store
            assert store[did].at == clock.now
    expected = sorted(last_seen, key=last_seen.__getitem__)[-rh.MAX_REFUSED_HELLOS :]
    assert set(hass.data[DOMAIN][rh.DATA_REFUSED_HELLOS]) == set(expected)


loopbacks = st.sampled_from(
    [
        ipaddress.IPv4Address("127.0.0.1"),
        ipaddress.IPv4Address("127.9.8.7"),
        ipaddress.IPv6Address("::1"),
    ]
)


@given(st.one_of(ips, loopbacks), dids)
def test_loopback_peer_is_not_stored(address, did):
    """A loopback peer (a local proxy) is dropped; other peers are canonical.

    Promised by the comment in ``async_record_refused_hello`` that a local
    proxy's address says nothing about where the panel is.
    """
    hass, clock = _world()
    peer = rh._ip(str(address))
    with patch.object(rh.dt_util, "utcnow", clock):
        _record(hass, did, peer=f"[{address}]")
    stored = hass.data[DOMAIN][rh.DATA_REFUSED_HELLOS][did].peer
    assert stored == (None if peer.is_loopback else str(peer))


@given(ips, st.lists(ips, max_size=4), dids, st.booleans())
def test_lookup_finds_a_panel_by_any_reported_address(target, others, did, mapped):
    """A fresh sighting is found by any address the panel reported.

    Promised by ``async_refused_hello_at`` ("a fresh refused hello from a
    panel at one of these addresses"); mapped v4 forms count as the v4 address.
    """
    hass, clock = _world()
    reported = [str(a) for a in [*others, target]]
    with patch.object(rh.dt_util, "utcnow", clock):
        _record(hass, did, addresses=reported)
        query = str(target)
        if mapped and isinstance(target, ipaddress.IPv4Address):
            query = f"::ffff:{target}"
        found = rh.async_refused_hello_at(hass, "not an address", query)
    assert found is not None and found.did == did


@given(
    ips,
    dids,
    st.one_of(st.sampled_from([1799, 1800, 1801]), st.integers(0, 3 * 3600)),
)
def test_lookup_honours_the_freshness_window(address, did, age_s):
    """A sighting is returned exactly while its age is within REFUSED_HELLO_TTL.

    Promised by ``REFUSED_HELLO_TTL`` and ``async_refused_hello_at``.
    """
    hass, clock = _world()
    with patch.object(rh.dt_util, "utcnow", clock):
        _record(hass, did, addresses=[str(address)])
        clock.now = T0 + timedelta(seconds=age_s)
        found = rh.async_refused_hello_at(hass, str(address))
    fresh = timedelta(seconds=age_s) <= rh.REFUSED_HELLO_TTL
    assert (found is not None) == fresh


@given(st.lists(st.text(max_size=12), max_size=5), dids)
def test_lookup_without_a_valid_host_finds_nothing(hosts, did):
    """Hosts that are not addresses never match, even a sighting with junk addresses.

    Promised by ``async_refused_hello_at`` returning None when no host parses.
    """
    hass, clock = _world()
    junk = [h for h in hosts if rh._ip(h) is None]
    with patch.object(rh.dt_util, "utcnow", clock):
        _record(hass, did, addresses=junk)
        assert rh.async_refused_hello_at(hass, *junk) is None
        assert rh.async_refused_hello_at(hass) is None


@given(ips, st.lists(dids, min_size=2, max_size=5, unique=True))
def test_lookup_prefers_the_most_recent_sighting(address, panels):
    """When several fresh panels report one address, the newest is returned.

    Promised by the newest-first ordering in ``async_refused_hello_at``.
    """
    hass, clock = _world()
    with patch.object(rh.dt_util, "utcnow", clock):
        for index, did in enumerate(panels):
            clock.now = T0 + timedelta(seconds=index)
            _record(hass, did, addresses=[str(address)])
        found = rh.async_refused_hello_at(hass, str(address))
    assert found is not None and found.did == panels[-1]


@given(ips, dids, dids)
def test_forget_removes_only_that_panel(address, did, other):
    """Forgetting a panel removes its sighting, leaves others, and is idempotent.

    Promised by ``async_forget_refused_hello`` ("forget a panel whose session
    is now accepted").
    """
    hass, clock = _world()
    with patch.object(rh.dt_util, "utcnow", clock):
        _record(hass, did, addresses=[str(address)])
        _record(hass, other, addresses=[str(address)])
        rh.async_forget_refused_hello(hass, did)
        rh.async_forget_refused_hello(hass, did)
        found = rh.async_refused_hello_at(hass, str(address))
    if did == other:
        assert found is None
    else:
        assert found is not None and found.did == other


@given(st.lists(st.integers(0, 3600), min_size=1, max_size=8), codes)
def test_identical_repeats_log_once_per_window(gaps, code):
    """An unchanged refusal logs once, then again only after the window passes.

    Promised by the ``async_record_refused_hello`` docstring (log it the first
    time it is refused so) and ``REFUSED_HELLO_TTL``; removal is INFO, the rest
    WARNING.
    """
    hass, clock = _world()
    levels: list[int] = []

    class Capture(logging.Handler):
        def emit(self, record):
            levels.append(record.levelno)

    handler = Capture(level=logging.DEBUG)
    rh._LOGGER.addHandler(handler)
    old_level = rh._LOGGER.level
    rh._LOGGER.setLevel(logging.DEBUG)
    try:
        expected = 0
        previous_at = None
        with patch.object(rh.dt_util, "utcnow", clock):
            for gap in gaps:
                clock.now = (previous_at or T0) + timedelta(seconds=gap)
                _record(hass, "p1", code, ("192.168.1.5",), "192.168.1.9")
                if (
                    previous_at is None
                    or clock.now - previous_at > rh.REFUSED_HELLO_TTL
                ):
                    expected += 1
                previous_at = clock.now
    finally:
        rh._LOGGER.removeHandler(handler)
        rh._LOGGER.setLevel(old_level)
    assert len(levels) == expected
    want = logging.INFO if code == ERR_ENTRY_REMOVED else logging.WARNING
    assert set(levels) <= {want}
