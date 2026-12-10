"""Property tests for the pure parts of ``panel_assistant.ha_facts``.

Covers the roster endpoint choice (``_panel_endpoint``), the roster row of the
recipient itself (``_panel``), the string-length filter (``_fits``) and the
per-op change detection (``_changed``). Plain fake entries and sessions stand in
for Home Assistant objects.
"""

from __future__ import annotations

from types import SimpleNamespace

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.client import PanelAddress
from custom_components.panel_assistant.ha_facts import (
    MAX_PANEL_ADDRESSES,
    _changed,
    _fits,
    _panel,
    _panel_endpoint,
)
from custom_components.panel_assistant.transport_protocol import MAX_STRING_LENGTH

lan_v4 = st.builds(
    lambda a, b: f"192.168.{a}.{b}", st.integers(0, 3), st.integers(1, 6)
)
v6 = st.sampled_from(["fd00::1", "fd00::2", "2001:db8::5"])
bad_host = st.sampled_from(["127.0.0.1", "169.254.1.1", "0.0.0.0"])
hostname = st.sampled_from(["panel.local", "tunnel.example"])
host_text = st.one_of(lan_v4, v6, bad_host, hostname)
ports = st.sampled_from([8888, 9999, 8080])
listener_port = st.one_of(st.none(), ports)
reported = st.lists(st.one_of(lan_v4, v6), max_size=4, unique=True)


def _stored(host: str, port: int) -> str:
    wrapped = f"[{host}]" if ":" in host else host
    return f"{wrapped}:{port}"


@st.composite
def endpoints(draw):
    host = draw(host_text)
    port = draw(ports)
    stated = draw(reported)
    if draw(st.booleans()) and host not in stated:
        stated = [*stated, host][-4:] if ":" in host or "." in host else stated
        stated = [a for a in stated if "." in a or ":" in a]
    if draw(st.booleans()):
        stated = [a for a in stated if ":" in a]
    listener = draw(listener_port)
    pool = [PanelAddress(a, p) for a in {*stated, host} for p in (8888, 9999, 8080)]
    rejected = (
        draw(st.sets(st.sampled_from(pool), max_size=4)) if draw(st.booleans()) else ()
    )
    runtime = SimpleNamespace(
        coordinator=SimpleNamespace(rejected_endpoints=lambda _a, _d: rejected)
    )
    entry = SimpleNamespace(
        data={"address": _stored(host, port)}, entry_id="e1", runtime_data=runtime
    )
    session = SimpleNamespace(
        addresses=tuple(stated), http_port=listener, did="d1", entry_id="e1"
    )
    return entry, session, PanelAddress(host.lower(), port), set(rejected), stated


@given(endpoints())
def test_endpoint_never_pairs_an_address_with_a_rejected_port(case) -> None:
    """A switcher address is never offered with a port the panel rejected there.

    Promised by ``_panel_endpoint``: each address stays paired with the port
    reachable at it, and endpoints settled as rejected are filtered out.
    """
    entry, session, _stored_addr, rejected, _stated = case
    addresses, port = _panel_endpoint(entry, session)
    if port is not None:
        assert not any(PanelAddress(a, port) in rejected for a in addresses)


@given(endpoints())
def test_endpoint_port_is_listener_or_stored_port_and_addresses_are_known(
    case,
) -> None:
    """The row's one port is the reported listener or the stored one, and every
    address comes from the hello or is the stored host itself.

    Promised by ``_panel_endpoint``: addresses are paired with the port
    reachable at that address, so nothing is invented.
    """
    entry, session, stored, _rejected, stated = case
    addresses, port = _panel_endpoint(entry, session)
    assert port in (session.http_port, stored.port)
    assert len(addresses) == len(set(addresses))
    for address in addresses:
        assert address in stated or address == stored.host
    if port != session.http_port:
        assert set(addresses) <= {stored.host}


@given(reported, listener_port)
def test_endpoint_with_unreadable_stored_address_passes_the_hello_through(
    stated, listener
) -> None:
    """With no usable stored address the hello's own addresses and port are kept.

    Promised by ``_panel_endpoint``: an invalid or missing stored address
    returns what the session stated.
    """
    session = SimpleNamespace(addresses=tuple(stated), http_port=listener, did="d")
    for data in ({}, {"address": ""}, {"address": "http://x"}):
        entry = SimpleNamespace(data=data, runtime_data=None)
        assert _panel_endpoint(entry, session) == (stated, listener)


@given(
    reported,
    st.lists(
        st.integers(1, 250).map(lambda n: f"192.168.9.{n}"),
        min_size=MAX_PANEL_ADDRESSES,
        max_size=40,
        unique=True,
    ),
    st.one_of(st.none(), st.text(min_size=1, max_size=8)),
)
def test_own_row_is_unnamed_and_capped(stated, many, did) -> None:
    """The recipient's own roster row is unnamed, flagged self and address-capped.

    Promised by ``_panel`` ("The panel names itself") and MAX_PANEL_ADDRESSES.
    """
    entry = SimpleNamespace(
        data={"address": "192.168.1.5"}, entry_id="entry", runtime_data=None
    )
    session = SimpleNamespace(
        addresses=tuple(dict.fromkeys(stated + many)),
        http_port=8888,
        did=did,
        entry_id="entry",
    )
    row = _panel(None, entry, session, True)
    assert row is not None
    assert "name" not in row
    assert row["self"] is True
    assert row["id"] == (did or "entry")
    assert len(row["addresses"]) <= MAX_PANEL_ADDRESSES


@given(
    st.lists(
        st.one_of(
            st.none(),
            st.text(max_size=300),
            st.integers(MAX_STRING_LENGTH - 1, MAX_STRING_LENGTH + 1).map(
                lambda n: "a" * n
            ),
        ),
        max_size=4,
    )
)
def test_fits_means_every_string_is_within_the_protocol_limit(values) -> None:
    """``_fits`` is true exactly when no string exceeds the protocol length limit.

    Promised by ``_fits`` and its use of MAX_STRING_LENGTH for sent strings.
    """
    expected = all(v is None or len(v) <= MAX_STRING_LENGTH for v in values)
    assert _fits(*values) is expected


facts_values = st.dictionaries(
    st.sampled_from(["area", "site", "pipelines", "panels", "device_id"]),
    st.integers(0, 2),
    max_size=5,
)


@given(facts_values, facts_values, st.booleans())
def test_changed_selects_only_its_op_forgets_gone_sections_and_converges(
    sent, facts, area
) -> None:
    """One op's change set holds only differing sections of its own kind and,
    once recorded as sent, leaves nothing to send.

    Promised by ``_changed``: the area goes as its own op, sections no longer
    stated are forgotten, and only a real change differs from what was sent.
    """
    session = SimpleNamespace(ha_facts_sent=dict(sent))
    changed = _changed(session, facts, area)
    assert set(session.ha_facts_sent) <= set(facts)
    for name, value in changed.items():
        assert (name == "area") is area
        assert facts[name] == value
        assert sent.get(name) != value
    for name, value in facts.items():
        if (name == "area") is area and sent.get(name) != value:
            assert name in changed
    session.ha_facts_sent.update(changed)
    assert _changed(session, facts, area) == {}
