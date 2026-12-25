"""Property tests for the pure surface of the panel coordinator.

Covers ``_health_failure`` (sidebar failure classes), ``_endpoint_key``
(canonical endpoint identity) and the rejected-endpoint memory kept by
``_record_endpoint_results`` / ``rejected_endpoints`` (bounded, scoped, and
accepted endpoints are forgotten). The coordinator is built without Home
Assistant; only plain fakes for the client and config entry are used.
"""

import ipaddress
import socket
import ssl
from types import SimpleNamespace

from aiohttp import ClientSSLError
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.client import PanelAddress
from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    HaPaneldError,
    InvalidResponseError,
    NoAnswerError,
    RequestRefusedError,
)
from custom_components.panel_assistant.coordinator import (
    _MAX_REJECTED_ENDPOINTS,
    HaPaneldDataUpdateCoordinator,
    _endpoint_key,
    _health_failure,
)

CLASSES = {"invalid", "timeout", "tls", "dns", "refused", "failed"}

ips = st.one_of(
    st.ip_addresses(v=4),
    st.ip_addresses(v=6).filter(lambda a: a.scope_id is None and a.ipv4_mapped is None),
)
ports = st.integers(min_value=1, max_value=65535)


def _spell(ip, style):
    """Render an address in an equivalent but different textual form."""
    if style == "upper":
        return ip.exploded.upper() if ip.version == 6 else str(ip)
    if style == "mapped" and ip.version == 4:
        return f"::ffff:{ip}"
    return str(ip)


addresses = st.builds(
    lambda ip, style, port: PanelAddress(_spell(ip, style), port),
    ips,
    st.sampled_from(["plain", "upper", "mapped"]),
    ports,
)
small_addresses = st.builds(
    PanelAddress,
    st.integers(0, 600).map(lambda n: f"192.168.{n // 250}.{n % 250 + 1}"),
    st.just(8888),
)


def _error(kind, cause):
    if kind == "refused":
        error = RequestRefusedError(403, "Forbidden")
    else:
        error = {
            "invalid": InvalidResponseError,
            "connect": CannotConnectError,
            "noanswer": NoAnswerError,
            "base": HaPaneldError,
        }[kind]("x")
    error.__cause__ = cause
    return error


causes = st.sampled_from(
    [
        None,
        TimeoutError(),
        ssl.SSLError(),
        socket.gaierror(),
        ConnectionRefusedError(),
        OSError(),
        ValueError(),
        ClientSSLError(SimpleNamespace(host="h", port=1, ssl=True), OSError()),
    ]
)


@given(st.sampled_from(["invalid", "refused"]), causes)
def test_invalid_and_refused_responses_classify_invalid(kind, cause):
    """A health response that was not the contract is "invalid" whatever the cause.

    Promised by ``_health_failure`` in coordinator.py: an actual response is
    classified before any connection-failure cause is looked at.
    """
    assert _health_failure(_error(kind, cause)) == "invalid"


@given(st.sampled_from(["connect", "noanswer", "base"]), causes)
def test_failure_class_is_a_known_sidebar_class(kind, cause):
    """Every error maps to one of the fixed sidebar classes and never "invalid".

    ``_health_failure`` in coordinator.py names the result for the sidebar;
    only an actual response (invalid/refused response) is "invalid".
    """
    result = _health_failure(_error(kind, cause))
    assert result in CLASSES - {"invalid"}


@given(st.sampled_from(["connect", "noanswer"]))
def test_failure_class_follows_the_cause(kind):
    """Timeouts, TLS, DNS and refused connections get their own class."""
    expected = [
        (TimeoutError(), "timeout"),
        (ssl.SSLError(), "tls"),
        (socket.gaierror(), "dns"),
        (ConnectionRefusedError(), "refused"),
        (None, "failed"),
    ]
    for cause, label in expected:
        assert _health_failure(_error(kind, cause)) == label


@given(addresses)
def test_endpoint_key_is_idempotent_and_keeps_port(address):
    """Normalising an endpoint twice equals once, and the port never changes.

    ``_endpoint_key`` in coordinator.py is the identity used to remember
    rejected endpoints, so it must be a stable canonical form.
    """
    key = _endpoint_key(address)
    assert _endpoint_key(key) == key
    assert key.port == address.port


@given(ips, ports)
def test_endpoint_key_ignores_spelling(ip, port):
    """Equivalent spellings of one IP share an endpoint key.

    ``_endpoint_key`` in coordinator.py compares through ``canonical_peer``, so
    socket and advertised forms of one address are the same endpoint.
    """
    keys = {
        _endpoint_key(PanelAddress(_spell(ip, style), port))
        for style in ("plain", "upper", "mapped")
        if style != "mapped" or ip.version == 4
    }
    assert len(keys) == 1
    assert ipaddress.ip_address(keys.pop().host) == ip


def _coordinator(scope_did="did-1", address=None):
    coordinator = object.__new__(HaPaneldDataUpdateCoordinator)
    coordinator.client = SimpleNamespace(
        address=address or PanelAddress("192.168.1.5", 8888), address_revision=3
    )
    coordinator._rejected_endpoints = {}
    coordinator._endpoint_evidence_scope = None
    return coordinator, SimpleNamespace(unique_id=scope_did)


batches = st.lists(
    st.tuples(
        st.lists(small_addresses, max_size=40),
        st.lists(small_addresses, max_size=40),
        st.lists(small_addresses, max_size=40),
    ),
    min_size=1,
    max_size=12,
)


@given(batches)
def test_rejected_memory_is_bounded_and_forgets_accepted(steps):
    """Memory stays bounded, drops accepted endpoints, keeps the latest rejection.

    Promised by the comments on ``_MAX_REJECTED_ENDPOINTS`` and by
    ``_record_endpoint_results`` in coordinator.py: accepted endpoints are
    removed, and the oldest entries are evicted first. An endpoint that did not
    answer once is remembered within the same bound.
    """
    coordinator, entry = _coordinator()
    for rejected, unanswered, accepted in steps:
        coordinator._record_endpoint_results(
            entry,
            rejected=rejected,
            unanswered=unanswered,
            accepted=accepted,
            notify=False,
        )
        remembered = set(coordinator._rejected_endpoints)
        assert len(remembered) <= _MAX_REJECTED_ENDPOINTS
        assert not remembered & {_endpoint_key(a) for a in accepted}
        survivors = [
            _endpoint_key(r)
            for r in rejected
            if _endpoint_key(r) not in {_endpoint_key(a) for a in accepted}
        ]
        if survivors:
            assert survivors[-1] in remembered


@given(st.lists(small_addresses, min_size=_MAX_REJECTED_ENDPOINTS + 1, max_size=700))
def test_oldest_rejections_are_evicted_first(rejected):
    """Over the bound, the most recently rejected endpoints are the ones kept.

    ``_record_endpoint_results`` in coordinator.py deletes from the front of
    the insertion-ordered memory, re-inserting a repeated rejection as newest.
    """
    coordinator, entry = _coordinator()
    coordinator._record_endpoint_results(entry, rejected=rejected, notify=False)
    newest_first = []
    for endpoint in reversed(rejected):
        key = _endpoint_key(endpoint)
        if key not in newest_first:
            newest_first.append(key)
    kept = list(coordinator._rejected_endpoints)
    assert kept == list(reversed(newest_first[: len(kept)]))
    assert len(kept) == min(len(newest_first), _MAX_REJECTED_ENDPOINTS)


@given(st.lists(small_addresses, max_size=20))
def test_accepting_with_nothing_remembered_changes_nothing(accepted):
    """Accepted endpoints with no memory and no rejection leave the state alone.

    ``_record_endpoint_results`` in coordinator.py returns early when there is
    nothing previous and nothing rejected.
    """
    coordinator, entry = _coordinator()
    coordinator._record_endpoint_results(entry, accepted=accepted, notify=False)
    assert coordinator._rejected_endpoints == {}
    assert coordinator._endpoint_evidence_scope is None


@given(
    st.lists(small_addresses, min_size=1, max_size=10),
    st.sampled_from(["did-1", "did-2"]),
    st.booleans(),
)
def test_rejected_endpoints_only_for_the_same_route_and_panel(
    rejected, asked_did, same_address
):
    """Rejections are reported only for the address and panel they were seen on.

    ``rejected_endpoints`` in coordinator.py: "exact endpoints rejected by
    settled reads for this panel and route"; any other asker gets nothing.
    """
    coordinator, entry = _coordinator()
    coordinator._record_endpoint_results(entry, rejected=rejected, notify=False)
    asked = (
        coordinator.client.address if same_address else PanelAddress("192.168.9.9", 1)
    )
    result = set(coordinator.rejected_endpoints(asked, asked_did))
    if same_address and asked_did == "did-1":
        assert result == {_endpoint_key(r) for r in rejected}
    else:
        assert result == set()


@given(st.lists(small_addresses, min_size=1, max_size=10))
def test_changed_installation_discards_old_rejections(rejected):
    """A different installation id does not inherit another one's rejections.

    ``_record_endpoint_results`` in coordinator.py keys the memory on the
    address revision and the entry's unique id.
    """
    coordinator, entry = _coordinator("did-1")
    coordinator._record_endpoint_results(entry, rejected=rejected, notify=False)
    other = SimpleNamespace(unique_id="did-2")
    fresh = PanelAddress("192.168.7.7", 8888)
    coordinator._record_endpoint_results(other, rejected=[fresh], notify=False)
    assert set(coordinator._rejected_endpoints) == {_endpoint_key(fresh)}
