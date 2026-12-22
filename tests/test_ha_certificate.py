"""Panel Assistant hands a panel the certificate this Home Assistant serves.

Certificates are made here, for documentation addresses (192.0.2.0/24), so no
fixture carries a real network's address and no key is committed.
"""

from __future__ import annotations

import asyncio
import errno
import json
import ssl
from collections.abc import AsyncGenerator, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from pytest_socket import socket_allow_hosts

from custom_components.panel_assistant import core_http_bindings, ha_certificate
from custom_components.panel_assistant.ha_certificate import (
    CHECK_INTERVAL,
    async_get_ha_certificates,
    async_handover_address,
    certificate_names,
)
from custom_components.panel_assistant.ha_url import async_offer_ha_url
from custom_components.panel_assistant.transport_protocol import (
    FEATURE_HA_TRUSTED_CERTIFICATES,
)

from .test_availability import _load
from .test_ha_url import _core_api, _FakePanel, _set_urls
from .test_management import MANAGED, Panel, _http_answers
from .test_transport import HELLO, WsClientFactory, _receive

LOCAL_IP = "192.0.2.10"
FEATURES = [FEATURE_HA_TRUSTED_CERTIFICATES]


@dataclass
class Issued:
    pem: str
    key_pem: str


def _issue(
    name: str,
    *,
    ips: tuple[str, ...] = (LOCAL_IP, "127.0.0.1"),
    dns: tuple[str, ...] = ("ha.example.test",),
    issuer: tuple[Issued, Any] | None = None,
    ca: bool = False,
    san: bool = True,
) -> tuple[Issued, Any]:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(
            x509.load_pem_x509_certificate(issuer[0].pem.encode()).subject
            if issuer
            else subject
        )
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
    )
    if san:
        builder = builder.add_extension(
            x509.SubjectAlternativeName(
                [x509.IPAddress(ip_address(ip)) for ip in ips]
                + [x509.DNSName(name) for name in dns]
            ),
            critical=False,
        )
    certificate = builder.sign(issuer[1] if issuer else key, hashes.SHA256())
    issued = Issued(
        certificate.public_bytes(serialization.Encoding.PEM).decode(),
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode(),
    )
    return issued, key


def _block(issued: Issued) -> str:
    (block,) = ha_certificate._pem_blocks(issued.pem)
    return block


# --------------------------------------------------------------------------
# What leaves Home Assistant
# --------------------------------------------------------------------------


def test_only_certificates_leave_home_assistant() -> None:
    ca, ca_key = _issue("private CA", ca=True, san=False)
    leaf, _ = _issue("leaf", issuer=(ca, ca_key))
    blocks = ha_certificate._pem_blocks(leaf.key_pem + leaf.pem + ca.pem)
    assert blocks == [_block(leaf), _block(ca)]
    assert all("PRIVATE" not in block for block in blocks)


def test_bundle_keeps_each_certificate_once_in_order() -> None:
    ca, ca_key = _issue("private CA", ca=True, san=False)
    leaf, _ = _issue("leaf", issuer=(ca, ca_key))
    text = ha_certificate.bundle([_block(leaf)], [_block(leaf), _block(ca)])
    assert text == f"{_block(leaf)}\n{_block(ca)}\n"


def test_reflowed_pem_is_the_same_certificate() -> None:
    issued, _ = _issue("self")
    one_line = "".join(issued.pem.strip().split("\n")[1:-1])
    reflowed = f"-----BEGIN CERTIFICATE-----\n{one_line}\n-----END CERTIFICATE-----"
    assert ha_certificate._pem_blocks(reflowed) == [_block(issued)]


def test_nothing_or_too_much_is_no_bundle() -> None:
    assert ha_certificate.bundle([], []) is None
    many = [_block(_issue(f"self{n}")[0]) for n in range(40)]
    assert ha_certificate.bundle(many) is None
    assert ha_certificate.bundle(many[:3]) is not None


@pytest.mark.parametrize(
    ("host", "named"),
    [
        (LOCAL_IP, True),
        ("192.0.2.11", False),
        ("ha.example.test", True),
        ("HA.Example.Test.", True),
        ("other.example.test", False),
    ],
)
def test_the_certificate_names_an_address_only_in_its_san(
    host: str, named: bool
) -> None:
    issued, _ = _issue("self")
    assert certificate_names(_block(issued), host) is named


def test_a_wildcard_stands_for_one_label_and_the_common_name_never_counts() -> None:
    wildcard, _ = _issue("self", ips=(), dns=("*.example.test",))
    assert certificate_names(_block(wildcard), "ha.example.test")
    assert not certificate_names(_block(wildcard), "a.b.example.test")
    assert not certificate_names(_block(wildcard), "example.test")
    common_name_only, _ = _issue(LOCAL_IP, san=False)
    assert not certificate_names(_block(common_name_only), LOCAL_IP)


# --------------------------------------------------------------------------
# Reading what Core serves
# --------------------------------------------------------------------------


@dataclass
class Served:
    port: int
    accepted: list[int]


@pytest.fixture
def bind_host() -> str:
    return "0.0.0.0"


@pytest.fixture
async def core_tls(
    socket_enabled: None, tmp_path: Path, hass: HomeAssistant, bind_host: str
) -> AsyncGenerator[tuple[Served, Issued, Issued]]:
    """A live TLS listener with the same socket ownership as Core's HTTP service."""
    socket_allow_hosts(["127.0.0.1", "127.0.0.2", "::1"])
    ca, ca_key = _issue("private CA", ca=True, san=False)
    leaf, _ = _issue("leaf", ips=(LOCAL_IP, bind_host), issuer=(ca, ca_key))
    (tmp_path / "leaf.pem").write_text(leaf.pem + ca.pem)
    (tmp_path / "leaf.key").write_text(leaf.key_pem)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tmp_path / "leaf.pem", tmp_path / "leaf.key")
    accepted: list[int] = []

    async def handle(_reader: Any, writer: asyncio.StreamWriter) -> None:
        accepted.append(1)
        writer.close()

    try:
        server = await asyncio.start_server(handle, bind_host, 0, ssl=context)
    except OSError as err:
        if ":" in bind_host and err.errno in (errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL):
            pytest.skip("IPv6 is unavailable")
        raise
    port = server.sockets[0].getsockname()[1]
    api = _core_api(local_ip=LOCAL_IP, use_ssl=True)
    api.port = port
    hass.config.api = api
    previous_http = hass.http
    hass.http = SimpleNamespace(  # type: ignore[assignment]
        _server=server, context=context, ssl_certificate=str(tmp_path / "leaf.pem")
    )
    try:
        yield Served(port, accepted), leaf, ca
    finally:
        hass.http = previous_http
        server.close()
        await server.wait_closed()


async def test_the_chain_core_serves_is_read(
    hass: HomeAssistant, core_tls: tuple[Served, Issued, Issued]
) -> None:
    _, leaf, ca = core_tls
    assert await async_get_ha_certificates(hass).async_bundle() == (
        f"{_block(leaf)}\n{_block(ca)}\n"
    )


@pytest.mark.parametrize("bind_host", ["127.0.0.2", "::1"])
async def test_a_renewed_file_waiting_for_a_restart_is_delivered_with_the_served_one(
    hass: HomeAssistant,
    core_tls: tuple[Served, Issued, Issued],
    tmp_path: Path,
) -> None:
    """The file used by the active listener can already hold the renewal."""
    _, leaf, ca = core_tls
    renewed, _ = _issue("renewed")
    (tmp_path / "leaf.pem").write_text(renewed.key_pem + renewed.pem)

    text = await async_get_ha_certificates(hass).async_bundle()

    assert text == f"{_block(leaf)}\n{_block(ca)}\n{_block(renewed)}\n"
    assert "PRIVATE" not in text


async def test_a_missing_certificate_file_still_delivers_the_served_chain(
    hass: HomeAssistant,
    core_tls: tuple[Served, Issued, Issued],
    tmp_path: Path,
) -> None:
    _, leaf, ca = core_tls
    (tmp_path / "leaf.pem").unlink()

    assert await async_get_ha_certificates(hass).async_bundle() == (
        f"{_block(leaf)}\n{_block(ca)}\n"
    )


async def test_callers_at_the_same_moment_share_one_read_and_none_is_kept(
    hass: HomeAssistant, core_tls: tuple[Served, Issued, Issued]
) -> None:
    served, _, _ = core_tls
    certificates = async_get_ha_certificates(hass)
    results = await asyncio.gather(*(certificates.async_bundle() for _ in range(5)))
    await asyncio.sleep(0.05)
    assert len(set(results)) == 1 and results[0] is not None
    assert len(served.accepted) == 1

    await certificates.async_bundle()
    await asyncio.sleep(0.05)
    assert len(served.accepted) == 2


@pytest.mark.parametrize("api", [None, _core_api(local_ip=LOCAL_IP, use_ssl=False)])
async def test_plain_http_or_a_tls_proxy_delivers_nothing_quietly(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture, api: Any
) -> None:
    """A proxy's certificate is not Home Assistant's to vouch for."""
    hass.config.api = api
    assert await async_get_ha_certificates(hass).async_bundle() is None
    assert not [r for r in caplog.records if r.levelname in ("WARNING", "ERROR")]


async def test_a_core_without_an_active_listener_delivers_nothing(
    socket_enabled: None, hass: HomeAssistant, unused_tcp_port: int
) -> None:
    api = _core_api(local_ip=LOCAL_IP, use_ssl=True)
    api.port = unused_tcp_port
    hass.config.api = api
    assert await async_get_ha_certificates(hass).async_bundle() is None


async def test_a_different_tls_listener_at_the_core_port_delivers_nothing(
    hass: HomeAssistant, core_tls: tuple[Served, Issued, Issued]
) -> None:
    served, _, _ = core_tls
    hass.http = None  # type: ignore[assignment]
    assert await async_get_ha_certificates(hass).async_bundle() is None
    assert served.accepted == []


# --------------------------------------------------------------------------
# The install handover
# --------------------------------------------------------------------------


def _setup_panel(features: list[str]) -> _FakePanel:
    from custom_components.panel_assistant.client import PanelSetupState

    panel = _FakePanel(PanelSetupState(complete=False, accepts_handover=True))
    panel.features = frozenset(features)
    return panel


@pytest.mark.parametrize(
    "bind_host", ["127.0.0.1", "127.0.0.2", "::1", "0.0.0.0", "::"]
)
async def test_a_panel_that_takes_the_certificate_gets_it_with_the_address(
    hass: HomeAssistant, core_tls: tuple[Served, Issued, Issued]
) -> None:
    _, leaf, ca = core_tls
    await _set_urls(hass, internal="https://ha.example.test:8123", external=None)
    panel = _setup_panel(FEATURES)

    assert await async_offer_ha_url(hass, panel) == "handed_over"  # type: ignore[arg-type]

    assert panel.handed_over == ["https://ha.example.test:8123"]
    assert panel.certificates == [f"{_block(leaf)}\n{_block(ca)}\n"]


async def test_a_panel_whose_status_cannot_be_read_gets_the_address_alone(
    hass: HomeAssistant, core_tls: tuple[Served, Issued, Issued]
) -> None:
    """The handover stays best-effort: an unreadable status is not a failure."""
    from custom_components.panel_assistant.client_errors import CannotConnectError

    await _set_urls(hass, internal="https://ha.example.test:8123", external=None)
    panel = _setup_panel(FEATURES)

    async def _unreadable() -> Any:
        raise CannotConnectError

    panel.async_get_status = _unreadable  # type: ignore[method-assign]

    assert await async_offer_ha_url(hass, panel) == "handed_over"  # type: ignore[arg-type]

    assert panel.handed_over == ["https://ha.example.test:8123"]
    assert panel.certificates == [None]


async def test_a_panel_that_does_not_say_gets_the_address_alone_in_one_post(
    hass: HomeAssistant, core_tls: tuple[Served, Issued, Issued]
) -> None:
    """An older panel would refuse the whole POST for the unknown key."""
    served, _, _ = core_tls
    await _set_urls(hass, internal="https://ha.example.test:8123", external=None)
    panel = _setup_panel([])

    assert await async_offer_ha_url(hass, panel) == "handed_over"  # type: ignore[arg-type]

    assert panel.handed_over == ["https://ha.example.test:8123"]
    assert panel.certificates == [None]
    assert served.accepted == []


async def test_behind_a_tls_proxy_the_panel_is_not_even_asked(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    await _set_urls(hass, internal="https://proxy.example.test", external=None)
    hass.config.api = _core_api(local_ip=LOCAL_IP, use_ssl=False)
    panel = _setup_panel(FEATURES)

    assert await async_offer_ha_url(hass, panel) == "handed_over"  # type: ignore[arg-type]

    assert panel.handed_over == ["https://proxy.example.test"]
    assert panel.certificates == [None]
    assert panel.status_reads == 0
    assert not [r for r in caplog.records if r.levelname in ("WARNING", "ERROR")]


async def test_core_on_tls_hands_over_its_local_address_when_the_certificate_names_it(
    hass: HomeAssistant, core_tls: tuple[Served, Issued, Issued]
) -> None:
    """With no internal URL Core offers no local address on TLS; this one is proved."""
    served, _, _ = core_tls
    await _set_urls(hass, internal=None, external="https://ha.example.com")
    panel = _setup_panel(FEATURES)

    assert await async_offer_ha_url(hass, panel) == "handed_over"  # type: ignore[arg-type]

    assert panel.handed_over == [f"https://{LOCAL_IP}:{served.port}"]
    assert panel.certificates[0] is not None


@pytest.mark.parametrize("bind_host", ["127.0.0.2", "::1"])
async def test_handover_prefers_the_bound_san_over_an_unbound_detected_san(
    hass: HomeAssistant,
    core_tls: tuple[Served, Issued, Issued],
    bind_host: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    served, leaf, ca = core_tls
    assert certificate_names(leaf.pem, LOCAL_IP)
    assert certificate_names(leaf.pem, bind_host)
    allow_private = core_http_bindings.is_private_panel_address
    # The portable test listener represents an explicitly bound LAN interface.
    monkeypatch.setattr(
        core_http_bindings,
        "is_private_panel_address",
        lambda address: str(address) == bind_host or allow_private(address),
    )
    await _set_urls(hass, internal=None, external=None)
    panel = _setup_panel(FEATURES)

    assert await async_offer_ha_url(hass, panel) == "handed_over"  # type: ignore[arg-type]

    host = f"[{bind_host}]" if ":" in bind_host else bind_host
    assert panel.handed_over == [f"https://{host}:{served.port}"]
    assert panel.certificates == [f"{_block(leaf)}\n{_block(ca)}\n"]


@pytest.mark.parametrize(
    ("local_ip", "features"),
    [("192.0.2.99", FEATURES), (LOCAL_IP, [])],
    ids=["certificate-does-not-name-it", "panel-does-not-take-it"],
)
async def test_an_address_the_panel_could_not_verify_is_not_handed_over(
    hass: HomeAssistant,
    core_tls: tuple[Served, Issued, Issued],
    local_ip: str,
    features: list[str],
) -> None:
    await _set_urls(hass, internal=None, external=None)
    hass.config.api.local_ip = local_ip
    panel = _setup_panel(features)

    assert await async_offer_ha_url(hass, panel) == "handed_over_without_url"  # type: ignore[arg-type]

    assert panel.handed_over == [None]
    assert panel.certificates == [None]


async def test_an_internal_url_set_is_never_replaced_by_the_detected_address(
    hass: HomeAssistant, core_tls: tuple[Served, Issued, Issued]
) -> None:
    await _set_urls(hass, internal="http://ha.example.test:8123", external=None)
    assert await async_handover_address(hass, None, True) == (None, None)


# --------------------------------------------------------------------------
# Over the session
# --------------------------------------------------------------------------


BUNDLE_A = "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n"
BUNDLE_B = "-----BEGIN CERTIFICATE-----\nBBBB\n-----END CERTIFICATE-----\n"


class _Reads:
    """What the served chain read answers, changed by the test between checks."""

    def __init__(self) -> None:
        self.value: str | None = BUNDLE_A
        self.count = 0

    async def __call__(self, _hass: HomeAssistant) -> str | None:
        self.count += 1
        return self.value


@pytest.fixture
def reads() -> Iterator[_Reads]:
    answer = _Reads()
    with patch.object(ha_certificate, "_async_read_bundle", answer):
        yield answer


def _check(hass: HomeAssistant, n: int) -> None:
    """Let the n-th check since the entry loaded fire."""
    async_fire_time_changed(
        hass, datetime.now(UTC) + n * CHECK_INTERVAL + timedelta(seconds=n * 5)
    )


async def _connect(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    token: str,
    features: list[str],
    capabilities: list[str] = MANAGED,
) -> Panel:
    client = await hass_ws_client(hass, token)
    await client.send_json_auto_id(
        {**HELLO, "capabilities": capabilities, "features": features}
    )
    hello = await _receive(client)
    assert hello["success"], hello
    return Panel(client, hello)


async def _settle(
    hass: HomeAssistant,
    panel: Panel,
    event: dict[str, Any],
    outcome: str,
    **fields: Any,
) -> None:
    """Answer, and let Panel Assistant take the answer before time moves on."""
    await panel.reply(event, outcome, **fields)
    while (await _receive(panel.client))["type"] != "result":
        pass
    await hass.async_block_till_done()


async def _certificate_request(
    hass: HomeAssistant, panel: Panel, *, expect: bool = True
) -> dict[str, Any] | None:
    """The next settings request carrying the certificate; others are declined."""
    while True:
        try:
            message = await _receive(panel.client, 1 if not expect else 5)
        except TimeoutError:
            assert not expect, "no certificate was sent"
            return None
        if message["type"] == "result":
            continue
        event: dict[str, Any] = message["event"]
        if event.get("op") == "settings" and "ha_trusted_certificates" in event.get(
            "settings", {}
        ):
            assert set(event["settings"]) == {"ha_trusted_certificates"}
            return event
        await panel.reply(event, "refused", code="unknown_command")


async def test_a_session_that_takes_the_certificate_gets_it_once(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    reads: _Reads,
) -> None:
    await _load(hass, hass_read_only_user.id)
    with _http_answers():
        panel = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, FEATURES
        )
        event = await _certificate_request(hass, panel)
        assert event is not None
        assert event["settings"]["ha_trusted_certificates"] == BUNDLE_A
        await _settle(hass, panel, event, "applied")

        # Unchanged at the next check: nothing goes again.
        _check(hass, 1)
        await hass.async_block_till_done()
        assert await _certificate_request(hass, panel, expect=False) is None

        # A renewal shows in the bundle: it goes at the next check.
        reads.value = BUNDLE_B
        _check(hass, 2)
        await hass.async_block_till_done()
        event = await _certificate_request(hass, panel)
        assert event is not None
        assert event["settings"]["ha_trusted_certificates"] == BUNDLE_B


@pytest.mark.parametrize(
    ("features", "capabilities"),
    [([], MANAGED), (FEATURES, HELLO["capabilities"])],
    ids=["feature-not-stated", "no-management"],
)
async def test_a_session_that_cannot_take_it_is_not_sent_it_or_read_for(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    reads: _Reads,
    features: list[str],
    capabilities: list[str],
) -> None:
    await _load(hass, hass_read_only_user.id)
    with _http_answers():
        panel = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, features, capabilities
        )
        _check(hass, 1)
        await hass.async_block_till_done()
        assert await _certificate_request(hass, panel, expect=False) is None
    assert reads.count == 0


async def test_a_session_skips_the_refused_bundle_and_takes_a_renewal(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    reads: _Reads,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _load(hass, hass_read_only_user.id)
    with _http_answers():
        panel = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, FEATURES
        )
        event = await _certificate_request(hass, panel)
        assert event is not None
        assert event["settings"]["ha_trusted_certificates"] == BUNDLE_A
        await _settle(hass, panel, event, "refused", code="invalid_value")
        _check(hass, 1)
        await hass.async_block_till_done()
        assert await _certificate_request(hass, panel, expect=False) is None

        reads.value = BUNDLE_B
        _check(hass, 2)
        await hass.async_block_till_done()
        event = await _certificate_request(hass, panel)
        assert event is not None
        assert event["settings"]["ha_trusted_certificates"] == BUNDLE_B
        await _settle(hass, panel, event, "applied")
    assert "did not take Home Assistant's certificate" in caplog.text


@pytest.mark.parametrize(
    "code", ["expired", "failed", "hardware_unavailable", "approval_timeout"]
)
async def test_a_panel_that_could_not_take_it_just_now_is_sent_it_again(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    reads: _Reads,
    code: str,
) -> None:
    """A passing failure is not a refusal: the same bundle goes at the next check."""
    await _load(hass, hass_read_only_user.id)
    with _http_answers():
        panel = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, FEATURES
        )
        event = await _certificate_request(hass, panel)
        assert event is not None
        await _settle(hass, panel, event, "failed", code=code)
        _check(hass, 1)
        await hass.async_block_till_done()
        event = await _certificate_request(hass, panel)
        assert event is not None
        assert event["settings"]["ha_trusted_certificates"] == BUNDLE_A
        await _settle(hass, panel, event, "applied")


async def test_one_timer_serves_every_entry(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    certificates = async_get_ha_certificates(hass)
    with patch.object(
        ha_certificate, "async_track_time_interval", wraps=lambda *a, **k: lambda: None
    ) as track:
        detach_a = certificates.attach("a")
        detach_b = certificates.attach("b")
        assert track.call_count == 1
        detach_a()
        detach_b()
        certificates.attach("c")
        assert track.call_count == 2


async def test_an_unanswered_delivery_is_tried_again_at_the_next_check(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    reads: _Reads,
) -> None:
    """No answer is not a refusal: the panel may have been busy or reconnecting."""
    await _load(hass, hass_read_only_user.id)
    with _http_answers():
        panel = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, FEATURES
        )
        assert await _certificate_request(hass, panel) is not None
        # Time passes with no answer: the request runs out.
        _check(hass, 1)
        await hass.async_block_till_done()
        _check(hass, 2)
        await hass.async_block_till_done()
        event = await _certificate_request(hass, panel)
        assert event is not None
        assert event["settings"]["ha_trusted_certificates"] == BUNDLE_A


# --------------------------------------------------------------------------
# Where the panel says it takes the certificate, and the wire
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stated", "features"),
    [
        (FEATURES, frozenset(FEATURES)),
        (None, frozenset()),
        (["Not A Code"], frozenset()),
        ("ha_trusted_certificates_v1", frozenset()),
        (["x"] * 65, frozenset()),
    ],
    ids=["stated", "absent", "malformed-code", "not-a-list", "too-many"],
)
def test_the_status_states_features_and_a_malformed_list_states_none(
    stated: Any, features: frozenset[str]
) -> None:
    from custom_components.panel_assistant.status import parse_status_response

    body: dict[str, Any] = {"warnings": [], "capabilities": []}
    if stated is not None:
        body["features"] = stated
    assert parse_status_response(json.dumps(body)).features == features


async def test_the_handover_carries_the_certificate_in_the_same_post(
    hass: HomeAssistant,
) -> None:
    from custom_components.panel_assistant.client import HaPaneldClient, PanelAddress

    client = HaPaneldClient(Mock(), PanelAddress(host="panel.local", port=8888))
    posted: list[dict[str, str]] = []

    async def _fake_post(
        _url: Any, form: dict[str, str], *_args: Any, **_kwargs: Any
    ) -> tuple[int, bytes]:
        posted.append(form)
        # A configured panel leaves the certificate out and says so: not a failure.
        return 200, b'{"ignored":["ha_trusted_certificates"]}'

    client._async_post_bounded = _fake_post  # type: ignore[assignment,method-assign]
    await client.async_hand_over_ha_url(
        "https://192.0.2.10:8123", certificates=BUNDLE_A
    )

    assert posted == [
        {
            "ha_setup_handover": "true",
            "ha_url_handover": "https://192.0.2.10:8123",
            "ha_trusted_certificates": BUNDLE_A,
        }
    ]


async def test_the_hello_takes_features_without_spending_a_capability(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    reads: _Reads,
) -> None:
    """The panel states features beside its 16 capabilities, granted or not."""
    from custom_components.panel_assistant.transport_sessions import (
        async_get_sessions,
    )

    entry = await _load(hass, hass_read_only_user.id)
    with _http_answers():
        panel = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, [*FEATURES, "later_v9"]
        )
    assert FEATURE_HA_TRUSTED_CERTIFICATES not in panel.result["capabilities"]
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    assert session.features == frozenset([*FEATURES, "later_v9"])
