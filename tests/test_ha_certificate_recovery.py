"""A panel that refuses Home Assistant's certificate gets it over ADB, by itself.

Driven through the real caller: the coordinator's polls raise the Repair, which
starts the recovery. The panel is a fake adbd at the socket Panel Assistant's
own ADB client opens, with the panel app's settings door behind its ``tcp:``
stream, so the real ADB handshake, stream and HTTP write all run.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import struct
from collections.abc import Callable, Iterator
from datetime import timedelta
from ipaddress import ip_address
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from adb_shell import constants as adb_constants
from adb_shell.adb_message import AdbMessage
from adb_shell.auth.keygen import keygen
from adb_shell.auth.sign_pythonrsa import PythonRSASigner
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.translation import async_get_translations
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.panel_assistant import (
    adb_credentials,
    ha_certificate,
    install_network,
)
from custom_components.panel_assistant.adb_credentials import (
    AdbCredential,
    AdbCredentialMissingError,
)
from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import (
    CONF_REST_API_FALLBACK,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
    HEALTH_PATH,
)
from custom_components.panel_assistant.ha_certificate_recovery import (
    async_get_certificate_recovery,
)
from custom_components.panel_assistant.panel_operations import (
    claim_panel_operation,
    release_panel_operation,
)
from custom_components.panel_assistant.status import parse_status_response
from tests.test_repair_links import assert_repair_links

from .patch_bindings import patch_everywhere
from .test_transport import (
    DID,
    OTHER_DID,
    _open,
    entry,  # noqa: F401
)

PANEL_IP = "192.168.1.23"
CERT_A = "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----"
CERT_B = "-----BEGIN CERTIFICATE-----\nBBBB\n-----END CERTIFICATE-----"
LOGGER = "custom_components.panel_assistant.ha_certificate_recovery"
SAVED = '{"status":"saved"}'
NO_OP = '{"status":"no-op"}'
REFUSED = '{"ok":false,"error":"ha-trusted-certificates-refused","message":"refused"}'
PAIRING_KEY = f"{17:064x}"
CHALLENGE = "a" * 64
HEALTH_LINE = (
    "ha-paneld 0.9.8-rc1 panel=alpha build=1000 cfg=1a2b3c4d "
    f"did={DID} identity=install"
)
HEALTH_CHALLENGE = f"{HEALTH_LINE} rest_api_challenge={CHALLENGE}\n"
_DEVICE_STREAM = 77


def _reported(features: list[str], **extra: Any) -> Any:
    """What a signed-in panel reports on a Home Assistant it does not trust."""
    return parse_status_response(
        json.dumps(
            {
                **extra,
                "warnings": [],
                "capabilities": [],
                "features": features,
                "panel_assistant_transport": {
                    "phase": "waiting",
                    "refusal": "transport_failure",
                },
                "renderer": {
                    "mode": "builtin",
                    "state": "blocked",
                    "outcome": "transport_failed",
                    "fault": "tls_trust",
                    "fault_detail": "CertificateException",
                    "transport": "https",
                    "rendered": False,
                },
            }
        )
    )


UNTRUSTED = _reported(["ha_trusted_certificates_v1"])
_READ_PANEL_STATUS = HaPaneldClient.async_get_status


class FakePanel:
    """A panel's adbd at its TCP socket, with the app's own port behind it.

    It answers the host's packets as they are written: the handshake, an
    ``OPEN`` of ``tcp:<port>`` when the app listens there, and the app's HTTP
    answer once the whole request has arrived.
    """

    def __init__(
        self,
        *,
        trusts_key: bool = True,
        listening: bool = True,
        status: str = "200 OK",
        answer: str = SAVED,
        health_status: str = "200 OK",
        health: str = HEALTH_CHALLENGE,
        on_challenge: Callable[[], bool] | None = None,
        answer_before_okay: bool = False,
        close_on_first_write: bool = False,
    ) -> None:
        self.trusts_key = trusts_key
        self.listening = listening
        self.status = status
        self.answer = answer.encode()
        self.health_status = health_status
        self.health = health.encode()
        self.on_challenge = on_challenge
        self.answer_before_okay = answer_before_okay
        self.close_on_first_write = close_on_first_write
        self.connections = 0
        self.packets: list[tuple[bytes, int, int, bytes]] = []
        self.requests: list[bytes] = []
        self.challenges: list[bytes] = []
        self._pending = bytearray()
        self._request = bytearray()
        self.reader = asyncio.StreamReader()
        self.transport = SimpleNamespace(abort=lambda: None)

    # The socket's writer side, as the ADB client uses it.
    def write(self, data: bytes) -> None:
        self._pending.extend(data)
        while len(self._pending) >= adb_constants.MESSAGE_SIZE:
            command, arg0, arg1, length, _checksum, _magic = struct.unpack(
                adb_constants.MESSAGE_FORMAT,
                bytes(self._pending[: adb_constants.MESSAGE_SIZE]),
            )
            end = adb_constants.MESSAGE_SIZE + length
            if len(self._pending) < end:
                return
            body = bytes(self._pending[adb_constants.MESSAGE_SIZE : end])
            del self._pending[:end]
            self._receive(adb_constants.WIRE_TO_ID[command], arg0, arg1, body)

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        return None

    async def wait_closed(self) -> None:
        return None

    def _send(self, command: bytes, arg0: int, arg1: int, data: bytes = b"") -> None:
        self.reader.feed_data(AdbMessage(command, arg0, arg1, data).pack() + data)

    def _receive(self, command: bytes, arg0: int, arg1: int, data: bytes) -> None:
        self.packets.append((command, arg0, arg1, data))
        if command == adb_constants.CNXN:
            self._send(adb_constants.AUTH, adb_constants.AUTH_TOKEN, 0, b"t" * 20)
        elif command == adb_constants.AUTH and arg0 == adb_constants.AUTH_SIGNATURE:
            if self.trusts_key:
                self._send(
                    adb_constants.CNXN,
                    adb_constants.VERSION,
                    adb_constants.MAX_ADB_DATA,
                    b"device::panel\0",
                )
            else:
                self._send(adb_constants.AUTH, adb_constants.AUTH_TOKEN, 0, b"u" * 20)
        elif command == adb_constants.AUTH:
            # An offered key: a person at the panel taps Allow.
            self._send(
                adb_constants.CNXN,
                adb_constants.VERSION,
                adb_constants.MAX_ADB_DATA,
                b"device::panel\0",
            )
        elif command == adb_constants.OPEN:
            if self.listening and data == b"tcp:8888\0":
                self._send(adb_constants.OKAY, _DEVICE_STREAM, arg0)
            else:
                self._send(adb_constants.CLSE, 0, arg0)
        elif command == adb_constants.WRTE:
            if self.close_on_first_write and data.startswith(b"POST "):
                # The app dropped the connection before reading it all.
                self.close_on_first_write = False
                self._send(adb_constants.CLSE, _DEVICE_STREAM, arg0)
                return
            self._request.extend(data)
            complete = self._complete()
            if complete and self.answer_before_okay:
                self._answer(arg0)
                self._send(adb_constants.OKAY, _DEVICE_STREAM, arg0)
            else:
                self._send(adb_constants.OKAY, _DEVICE_STREAM, arg0)
                if complete:
                    self._answer(arg0)

    def _complete(self) -> bool:
        head, separator, body = bytes(self._request).partition(b"\r\n\r\n")
        if not separator:
            return False
        length = next(
            int(line.split(b":", 1)[1])
            for line in head.split(b"\r\n")
            if line.lower().startswith(b"content-length:")
        )
        return len(body) >= length

    def _answer(self, local_id: int) -> None:
        request = bytes(self._request)
        self._request.clear()
        if request.startswith(b"GET "):
            self.challenges.append(request)
            if self.on_challenge is not None and not self.on_challenge():
                return
            status, body = self.health_status, self.health
        else:
            self.requests.append(request)
            status, body = self.status, self.answer
        response = (
            f"HTTP/1.1 {status}\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
        ).encode() + body
        # adbd relays the app's answer in packets of its own size.
        for offset in range(0, len(response), 4096):
            chunk = response[offset : offset + 4096]
            self._send(adb_constants.WRTE, _DEVICE_STREAM, local_id, chunk)
        self._send(adb_constants.CLSE, _DEVICE_STREAM, local_id)

    def commands(self, command: bytes) -> list[tuple[bytes, int, int, bytes]]:
        return [packet for packet in self.packets if packet[0] == command]


def _pem(request: bytes) -> str:
    return request.partition(b"\r\n\r\n")[2].decode()


@pytest.fixture(autouse=True)
def _paired_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:  # noqa: F811
    """Use a pairing key the simulated panel and current Core share."""
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            CONF_REST_API_FALLBACK: {
                "did": entry.unique_id,
                "user_id": entry.data[CONF_TRANSPORT_USER_ID],
                "private_key": PAIRING_KEY,
            },
        },
    )


@pytest.fixture
def served() -> Iterator[list[list[str]]]:
    """The chain Core serves on its own port; empty for plain HTTP."""
    chain = [[CERT_A]]

    async def read(_hass: HomeAssistant) -> list[str]:
        return list(chain[0])

    with patch.object(ha_certificate, "_async_served_chain", read):
        yield chain


@pytest.fixture
def resolved() -> Iterator[None]:
    """The panel's name resolves to one LAN address."""

    async def resolve(_hass: HomeAssistant, _address: Any) -> frozenset[Any]:
        return frozenset({ip_address(PANEL_IP)})

    with patch.object(install_network, "_async_resolve", resolve):
        yield


def _panel_at_socket(
    monkeypatch: pytest.MonkeyPatch, panels: Callable[[], FakePanel] | None
) -> list[tuple[str, int]]:
    """Put the fake panel (or a closed port, for None) behind ADB's socket."""
    opened: list[tuple[str, int]] = []

    async def open_connection(host: str, port: int, **_kwargs: Any) -> Any:
        opened.append((host, port))
        if panels is None:
            raise ConnectionRefusedError
        panel = panels()
        panel.connections += 1
        return panel.reader, panel

    monkeypatch.setattr(asyncio, "open_connection", open_connection)
    return opened


async def _polls(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, count: int
) -> None:
    for _ in range(count):
        freezer.tick(timedelta(seconds=31))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)


def _issue(hass: HomeAssistant, entry: MockConfigEntry) -> Any:  # noqa: F811
    return ir.async_get(hass).async_get_issue(
        DOMAIN, f"ha_certificate_untrusted_{entry.entry_id}"
    )


async def _text(hass: HomeAssistant, issue: Any) -> str:
    strings = await async_get_translations(hass, "en", "issues", {DOMAIN})
    prefix = f"component.{DOMAIN}.issues.{issue.translation_key}."
    return "\n".join(
        strings[prefix + part].format(**issue.translation_placeholders)
        for part in ("title", "description")
    )


def _logged(caplog: pytest.LogCaptureFixture, level: int) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == LOGGER and record.levelno == level
    ]


def _reporting(status: Any) -> Any:
    return patch.object(
        HaPaneldClient, "async_get_status", AsyncMock(return_value=status)
    )


@pytest.fixture(scope="module")
def signer(tmp_path_factory: pytest.TempPathFactory) -> PythonRSASigner:
    """A real ADB identity, so the handshake signs as Home Assistant's does."""
    path = tmp_path_factory.mktemp("adb") / "adbkey"
    keygen(str(path))
    return PythonRSASigner(path.with_suffix(".pub").read_text(), path.read_text())


def _holding(credential: Any) -> Any:
    """Home Assistant's stored ADB key, as the durable accessor returns it."""
    answer = (
        AsyncMock(side_effect=credential)
        if isinstance(credential, Exception)
        else AsyncMock(return_value=credential)
    )
    return patch_everywhere(
        f"{adb_credentials.__name__}.async_get_durable_adb_credential", answer
    )


@pytest.fixture
def key(signer: PythonRSASigner) -> Iterator[None]:
    """Home Assistant holds the ADB key it installed the panel with."""
    with _holding(AdbCredential(signer=signer, generation_id="g" * 64)):
        yield


@pytest.mark.usefixtures("key", "resolved")
async def test_a_stranded_panel_is_handed_the_certificate_through_its_own_loopback(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    served: list[list[str]],
    caplog: pytest.LogCaptureFixture,
    hass_ws_client: Any,
    hass_read_only_access_token: str,
) -> None:
    """One settings write over a ``tcp:`` stream, which the panel sees as loopback.

    Nothing else is sent over ADB, the key is never offered, and the Repair
    does not ask the owner for anything while Panel Assistant recovers it.
    """
    caplog.set_level(logging.INFO, logger=LOGGER)
    panel = FakePanel()
    opened = _panel_at_socket(monkeypatch, lambda: panel)

    with _reporting(UNTRUSTED):
        await _polls(hass, freezer, 3)
        # Inside the grace the panel may still be connecting: nothing is tried.
        assert opened == []
        # Tried at the first poll that finds the panel refusing.
        for _ in range(3):
            await _polls(hass, freezer, 1)
            if opened:
                break

        assert opened == [(PANEL_IP, 5555)]
        (challenge_request,) = panel.challenges
        assert challenge_request.startswith(
            b"GET /health?rest_api_challenge=1 HTTP/1.1\r\nHost: 127.0.0.1:8888\r\n"
        )
        (request,) = panel.requests
        raw_headers, _, body = request.partition(b"\r\n\r\n")
        head = raw_headers.split(b"\r\n")
        assert head[0] == b"POST /api/v1/config/ha-certificate-recovery HTTP/1.1"
        assert b"Host: 127.0.0.1:8888" in head
        assert b"Content-Type: text/plain; charset=utf-8" in head
        assert not any(
            line.lower().startswith((b"origin", b"referer")) for line in head
        )
        assert body == (CERT_A + "\n").encode()
        headers = dict(line.split(b": ", 1) for line in head[1:])
        assert headers[b"X-Panel-REST-Challenge"] == CHALLENGE.encode()
        public_key = ec.derive_private_key(
            int(PAIRING_KEY, 16), ec.SECP256R1()
        ).public_key()
        message = (
            f"rest-api-v1\n{CHALLENGE}\nPOST\n/api/v1/config/ha-certificate-recovery\n"
            f"{hashlib.sha256(body).hexdigest()}"
        ).encode()
        public_key.verify(
            bytes.fromhex(headers[b"X-Panel-REST-Proof"].decode()),
            message,
            ec.ECDSA(hashes.SHA256()),
        )
        assert [data for *_ids, data in panel.commands(adb_constants.OPEN)] == [
            b"tcp:8888\0",
            b"tcp:8888\0",
        ]
        assert not any(
            arg0 == adb_constants.AUTH_RSAPUBLICKEY
            for _command, arg0, _arg1, _data in panel.commands(adb_constants.AUTH)
        )
        (delivered,) = _logged(caplog, logging.INFO)
        assert "alpha" in delivered and "ADB" in delivered
        assert "AAAA" not in caplog.text
        assert _logged(caplog, logging.WARNING) == []
        issue = _issue(hass, entry)
        assert issue.translation_key == "ha_certificate_untrusted"
        assert_repair_links(issue)
        text = await _text(hass, issue)
        assert "you can wait for it to finish" in text
        assert "already trusts first" not in text
        assert "panel_logs" not in issue.translation_placeholders
        assert ":8888/logs" not in text

        # The panel gets as long to connect as any panel does (two minutes).
        await _polls(hass, freezer, 3)
        assert _issue(hass, entry).translation_key == "ha_certificate_untrusted"
        # Still refused past that: the same bundle is never sent again, and
        # the owner is told what to do.
        await _polls(hass, freezer, 1)
        assert len(panel.requests) == 1
        assert opened == [(PANEL_IP, 5555)]
        issue = _issue(hass, entry)
        assert issue.translation_key == "ha_certificate_untrusted_owner"
        assert_repair_links(issue)
        (warning,) = _logged(caplog, logging.WARNING)
        assert "still_refused" in warning

        # A renewed certificate is a new bundle: delivered once more.
        served[0] = [CERT_B]
        freezer.tick(timedelta(minutes=10))
        await _polls(hass, freezer, 1)
        assert len(panel.requests) == 2
        assert _pem(panel.requests[1]) == CERT_B + "\n"
        assert _issue(hass, entry).translation_key == "ha_certificate_untrusted"

    # The panel takes it and connects: the Repair goes, and so does the episode.
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await _open(client)
    await hass.async_block_till_done()
    assert _issue(hass, entry) is None
    await client.close()
    await hass.async_block_till_done()

    # Refusing again later is a new episode: the panel lost the certificate,
    # so it is handed over again.
    with _reporting(UNTRUSTED):
        await _polls(hass, freezer, 6)
    assert len(panel.requests) == 3


@pytest.mark.usefixtures("key", "resolved", "served")
@pytest.mark.parametrize(
    ("phase", "refusal", "recovers"),
    [
        ("waiting", "certificate_untrusted", True),
        ("connecting", "certificate_untrusted", False),
        ("waiting", "route_unavailable", False),
    ],
)
async def test_native_certificate_refusal_recovers_with_an_admitted_renderer(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    aioclient_mock: AiohttpClientMocker,
    phase: str,
    refusal: str,
    recovers: bool,
) -> None:
    """The current native TLS failure can strand a panel with a cached dashboard."""
    panel = FakePanel()
    opened = _panel_at_socket(monkeypatch, lambda: panel)
    client = entry.runtime_data.coordinator.client
    aioclient_mock.get(
        client.address.base_url.with_path(HEALTH_PATH).with_query(
            rest_api_challenge="1"
        ),
        text=HEALTH_CHALLENGE,
    )
    aioclient_mock.get(
        client.status_url,
        json={
            "warnings": [],
            "capabilities": [],
            "features": ["ha_trusted_certificates_v1"],
            "panel_assistant_transport": {"phase": phase, "refusal": refusal},
            "renderer": {
                "mode": "builtin",
                "state": "admitted",
                "fault": "none",
                "rendered": False,
            },
            "network_adb": {"managed": False, "owner_switch_wait_s": None},
        },
    )

    aioclient_mock.get(
        client.address.base_url.with_path("/api/v1/config").with_query(
            saved_account="1"
        ),
        json={"ha_auth": {"configured": False}},
    )

    with (
        patch.object(client._session, "_request", aioclient_mock.match_request),
        patch.object(HaPaneldClient, "async_get_status", _READ_PANEL_STATUS),
    ):
        await _polls(hass, freezer, 6)
    assert any(url == client.status_url for _, url, _, _ in aioclient_mock.mock_calls)

    if recovers:
        assert opened == [(PANEL_IP, 5555)]
        (request,) = panel.requests
        assert _pem(request) == CERT_A + "\n"
        assert _issue(hass, entry).translation_key == "ha_certificate_untrusted"
    else:
        assert opened == []
        assert _issue(hass, entry) is None


@pytest.mark.usefixtures("key", "resolved", "served")
@pytest.mark.parametrize(
    "health",
    [
        pytest.param(HEALTH_LINE, id="older-app-without-challenge"),
        pytest.param(HEALTH_CHALLENGE.replace(DID, OTHER_DID), id="different-panel"),
        pytest.param(
            f"{HEALTH_LINE} rest_api_challenge=invalid", id="invalid-challenge"
        ),
        pytest.param(
            f"{HEALTH_CHALLENGE.strip()} rest_api_challenge={CHALLENGE}",
            id="duplicate-challenge",
        ),
    ],
)
async def test_an_unusable_challenge_never_sends_the_certificate(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    health: str,
) -> None:
    """A working ADB key does not bypass the pairing proof."""
    panel = FakePanel(health=health)
    _panel_at_socket(monkeypatch, lambda: panel)

    with _reporting(UNTRUSTED):
        await _polls(hass, freezer, 6)

    assert len(panel.challenges) == 1
    assert panel.requests == []
    assert _issue(hass, entry).translation_key == "ha_certificate_untrusted_owner"


@pytest.mark.usefixtures("key", "resolved", "served")
async def test_a_changed_pairing_key_cancels_the_in_flight_certificate_write(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stop the old attempt if the locally recorded binding changes mid-challenge."""

    def rebind() -> bool:
        record = entry.data[CONF_REST_API_FALLBACK]
        hass.config_entries.async_update_entry(
            entry,
            data={
                **entry.data,
                CONF_REST_API_FALLBACK: {**record, "private_key": f"{23:064x}"},
            },
        )
        return True

    panel = FakePanel(on_challenge=rebind)
    _panel_at_socket(monkeypatch, lambda: panel)

    with _reporting(UNTRUSTED):
        freezer.tick(timedelta(minutes=3))
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)

    assert len(panel.challenges) == 1
    assert panel.requests == []


@pytest.mark.usefixtures("key", "resolved", "served")
async def test_a_removed_entry_cannot_complete_the_in_flight_certificate_write(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An ADB connection already open is discarded when its PA entry is removed."""
    challenged = asyncio.Event()

    def hold_challenge() -> bool:
        challenged.set()
        return False

    panel = FakePanel(on_challenge=hold_challenge)
    _panel_at_socket(monkeypatch, lambda: panel)

    with _reporting(UNTRUSTED):
        freezer.tick(timedelta(minutes=3))
        await entry.runtime_data.coordinator.async_refresh()
        async with asyncio.timeout(5):
            await challenged.wait()
            await hass.config_entries.async_remove(entry.entry_id)
            await hass.async_block_till_done(wait_background_tasks=True)

    assert hass.config_entries.async_get_entry(entry.entry_id) is None
    assert len(panel.challenges) == 1
    assert panel.requests == []


@pytest.mark.usefixtures("key", "resolved", "served")
async def test_a_reconnected_panel_gets_no_certificate_write_over_adb(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    hass_ws_client: Any,
    hass_read_only_access_token: str,
) -> None:
    """An open panel session supersedes the status that began recovery."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    panel = FakePanel()
    connecting = asyncio.Event()
    resume = asyncio.Event()
    closed = asyncio.Event()
    monkeypatch.setattr(panel, "close", closed.set)

    async def open_connection(host: str, port: int, **_kwargs: Any) -> Any:
        assert (host, port) == (PANEL_IP, 5555)
        connecting.set()
        await resume.wait()
        return panel.reader, panel

    monkeypatch.setattr(asyncio, "open_connection", open_connection)
    with _reporting(UNTRUSTED):
        freezer.tick(timedelta(minutes=3))
        await entry.runtime_data.coordinator.async_refresh()
        try:
            async with asyncio.timeout(5):
                await connecting.wait()
                await _open(client)
                resume.set()
                await closed.wait()

            assert panel.commands(adb_constants.AUTH)
            assert panel.commands(adb_constants.OPEN) == []
            assert _issue(hass, entry) is None
        finally:
            resume.set()
            await client.close()


@pytest.mark.usefixtures("key", "resolved", "served")
async def test_an_unloaded_entry_leaves_no_recovery_behind(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What the owner was told about a panel goes with its entry."""
    _panel_at_socket(monkeypatch, None)
    recovery = async_get_certificate_recovery(hass)

    with _reporting(UNTRUSTED):
        await _polls(hass, freezer, 6)
        assert recovery.needs_owner(entry.entry_id)
        assert await hass.config_entries.async_unload(entry.entry_id)

    assert not recovery.needs_owner(entry.entry_id)


@pytest.mark.usefixtures("key", "resolved", "served")
async def test_a_reloaded_entry_starts_its_recovery_afresh(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing about an unloaded entry's panel outlives it."""
    panel = FakePanel()
    _panel_at_socket(monkeypatch, lambda: panel)

    with _reporting(UNTRUSTED):
        await _polls(hass, freezer, 6)
        assert len(panel.requests) == 1
        assert await hass.config_entries.async_reload(entry.entry_id)
        await _polls(hass, freezer, 6)

    assert len(panel.requests) == 2


@pytest.mark.usefixtures("key", "resolved", "served")
async def test_closed_adb_changes_nothing_and_tells_the_owner_once(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Network ADB is the owner's: off, it stays off, and attempts back off."""
    opened = _panel_at_socket(monkeypatch, None)

    with _reporting(UNTRUSTED):
        await _polls(hass, freezer, 6)
        assert opened == [(PANEL_IP, 5555)]
        issue = _issue(hass, entry)
        assert issue.translation_key == "ha_certificate_untrusted_owner"
        assert_repair_links(issue)
        text = await _text(hass, issue)
        assert "Home Assistant address under **Configure**" in text
        assert "cfg-network_adb" not in text
        assert "Panel Assistant could not fix this automatically" in text
        (warning,) = _logged(caplog, logging.WARNING)
        assert "adb_closed" in warning

        # Polls inside the wait try nothing; past it, one more attempt.
        await _polls(hass, freezer, 15)
        assert len(opened) == 1
        freezer.tick(timedelta(minutes=3))
        await _polls(hass, freezer, 1)
        assert len(opened) == 2
        # The wait doubles.
        freezer.tick(timedelta(minutes=19))
        await _polls(hass, freezer, 1)
        assert len(opened) == 2
        freezer.tick(timedelta(minutes=2))
        await _polls(hass, freezer, 1)
        assert len(opened) == 3
        # And doubles again, up to an hour.
        freezer.tick(timedelta(minutes=39))
        await _polls(hass, freezer, 1)
        assert len(opened) == 3
        freezer.tick(timedelta(minutes=1))
        await _polls(hass, freezer, 1)
        assert len(opened) == 4
        freezer.tick(timedelta(minutes=60))
        await _polls(hass, freezer, 1)
        assert len(opened) == 5
        # One warning for the whole episode.
        assert len(_logged(caplog, logging.WARNING)) == 1


@pytest.mark.usefixtures("key", "resolved", "served")
async def test_closed_adb_respects_the_hourly_backoff_for_multiple_days(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A prolonged TLS refusal still opens ADB only when its retry is due."""
    opened = _panel_at_socket(monkeypatch, None)
    coordinator = entry.runtime_data.coordinator

    with _reporting(UNTRUSTED):
        freezer.tick(timedelta(minutes=3))
        await coordinator.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert opened == [(PANEL_IP, 5555)]

        # More than two days of failures, including the initial doubling.
        for attempts, minutes in enumerate([10, 20, 40, *([60] * 50)], 1):
            freezer.tick(timedelta(minutes=minutes, seconds=-1))
            await coordinator.async_refresh()
            await hass.async_block_till_done(wait_background_tasks=True)
            assert len(opened) == attempts

            freezer.tick(timedelta(seconds=1))
            await coordinator.async_refresh()
            await hass.async_block_till_done(wait_background_tasks=True)
            assert len(opened) == attempts + 1


@pytest.mark.usefixtures("key", "resolved", "served")
async def test_a_panel_that_does_not_hold_the_key_is_never_offered_it(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """No prompt on the panel: the key is signed with, never offered."""
    panel = FakePanel(trusts_key=False)
    _panel_at_socket(monkeypatch, lambda: panel)

    with _reporting(UNTRUSTED):
        await _polls(hass, freezer, 6)

    assert panel.connections == 1
    assert not any(
        arg0 == adb_constants.AUTH_RSAPUBLICKEY
        for _command, arg0, _arg1, _data in panel.commands(adb_constants.AUTH)
    )
    assert panel.commands(adb_constants.OPEN) == []
    assert _issue(hass, entry).translation_key == "ha_certificate_untrusted_owner"
    (warning,) = _logged(caplog, logging.WARNING)
    assert "adb_key_refused" in warning


@pytest.mark.parametrize(
    ("behaviour", "reason"),
    [
        pytest.param({"listening": False}, "no_answer_over_adb", id="closed-port"),
        pytest.param(
            {"status": "403 Forbidden", "answer": REFUSED},
            "panel_refused",
            id="refused",
        ),
        pytest.param(
            {"status": "403 Forbidden", "answer": SAVED},
            "panel_refused",
            id="forbidden-even-with-saved-body",
        ),
        pytest.param({"answer": NO_OP}, "still_refused", id="already-held"),
        pytest.param(
            {"answer": "x" * (600 * 1024)}, "no_answer_over_adb", id="oversized"
        ),
    ],
)
@pytest.mark.usefixtures("key", "resolved", "served")
async def test_an_undelivered_certificate_is_reported_as_what_happened(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    behaviour: dict[str, Any],
    reason: str,
) -> None:
    """Only a saved write counts as delivered; anything else tells the owner."""
    caplog.set_level(logging.INFO, logger=LOGGER)
    panel = FakePanel(**behaviour)
    _panel_at_socket(monkeypatch, lambda: panel)

    with _reporting(UNTRUSTED):
        await _polls(hass, freezer, 6)
        # An already held bundle is never sent again; the panel is past its
        # time to connect at the next look.
        await _polls(hass, freezer, 5)

    assert panel.connections == 1
    assert _logged(caplog, logging.INFO) == []
    assert _issue(hass, entry).translation_key == "ha_certificate_untrusted_owner"
    (warning,) = _logged(caplog, logging.WARNING)
    assert reason in warning


@pytest.mark.usefixtures("key", "resolved", "served")
async def test_an_answer_that_arrives_before_the_last_acknowledgement_is_kept(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """adbd may relay the app's answer ahead of its OKAY for the last write."""
    caplog.set_level(logging.INFO, logger=LOGGER)
    panel = FakePanel(answer_before_okay=True)
    _panel_at_socket(monkeypatch, lambda: panel)

    with _reporting(UNTRUSTED):
        await _polls(hass, freezer, 6)

    assert len(panel.requests) == 1
    assert len(_logged(caplog, logging.INFO)) == 1
    assert _issue(hass, entry).translation_key == "ha_certificate_untrusted"


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        pytest.param("no_feature", "panel_does_not_take_certificate", id="no-feature"),
        pytest.param("plain_http", "no_certificate", id="no-certificate"),
        pytest.param("no_key", "no_adb_key", id="no-key"),
        pytest.param("no_binding", "no_current_ha_binding", id="no-pairing-key"),
        pytest.param("stale_binding", "no_current_ha_binding", id="stale-pairing-key"),
        pytest.param("unsafe_address", "address_unknown", id="unsafe-address"),
    ],
)
@pytest.mark.usefixtures("resolved")
async def test_without_every_precondition_adb_is_never_opened(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    served: list[list[str]],
    caplog: pytest.LogCaptureFixture,
    signer: PythonRSASigner,
    setup: str,
    reason: str,
) -> None:
    """The feature, a certificate of Core's own, the key and this entry's panel."""
    status = UNTRUSTED
    if setup == "no_feature":
        status = _reported([])
    if setup == "plain_http":
        served[0] = []
    credential: Any = AdbCredential(signer=signer, generation_id="g" * 64)
    if setup == "no_key":
        credential = AdbCredentialMissingError()
    if setup in ("no_binding", "stale_binding"):
        data = dict(entry.data)
        if setup == "no_binding":
            del data[CONF_REST_API_FALLBACK]
        else:
            data[CONF_TRANSPORT_USER_ID] = "different-account"
        hass.config_entries.async_update_entry(entry, data=data)
    # A name that now resolves off the LAN is not pinned, so not reached. Set
    # inside the test, so it is undone before the resolved fixture's own patch.
    resolver = (
        patch.object(
            install_network,
            "_async_resolve",
            AsyncMock(
                side_effect=install_network.InstallNetworkError(
                    install_network.InstallNetworkErrorCode.UNSAFE_TARGET
                )
            ),
        )
        if setup == "unsafe_address"
        else contextlib.nullcontext()
    )
    opened = _panel_at_socket(monkeypatch, FakePanel)

    with resolver, _holding(credential), _reporting(status):
        await _polls(hass, freezer, 6)

    assert opened == []
    assert _issue(hass, entry).translation_key == "ha_certificate_untrusted_owner"
    (warning,) = _logged(caplog, logging.WARNING)
    assert reason in warning


@pytest.mark.usefixtures("key", "resolved", "served")
async def test_a_panel_another_operation_holds_is_tried_once_it_is_free(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An install or update on the panel goes first; nothing is counted against it."""
    panel = FakePanel()
    _panel_at_socket(monkeypatch, lambda: panel)
    assert claim_panel_operation(hass, entry.entry_id)

    with _reporting(UNTRUSTED):
        await _polls(hass, freezer, 6)
        assert panel.connections == 0
        assert _issue(hass, entry).translation_key == "ha_certificate_untrusted"
        release_panel_operation(hass, entry.entry_id)
        await _polls(hass, freezer, 1)

    assert len(panel.requests) == 1


@pytest.mark.usefixtures("key", "resolved", "served")
async def test_an_install_job_on_the_panel_goes_first(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An active install job on the pinned address holds the recovery back."""
    from custom_components.panel_assistant.install_jobs import InstallJobManager

    panel = FakePanel()
    _panel_at_socket(monkeypatch, lambda: panel)
    active = AsyncMock(return_value=object())
    monkeypatch.setattr(InstallJobManager, "async_find_active", active)

    with _reporting(UNTRUSTED):
        await _polls(hass, freezer, 6)
        assert panel.connections == 0
        assert active.await_args.args == ("panel.local", PANEL_IP)
        active.return_value = None
        await _polls(hass, freezer, 1)

    assert len(panel.requests) == 1


@pytest.mark.usefixtures("key", "resolved")
async def test_a_stream_closed_before_the_whole_request_is_not_a_delivery(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    served: list[list[str]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A chain longer than one ADB packet, cut off after the first."""
    served[0] = [
        "-----BEGIN CERTIFICATE-----\n"
        + "\n".join(["A" * 64] * 100)
        + "\n-----END CERTIFICATE-----"
    ]
    panel = FakePanel(close_on_first_write=True)
    _panel_at_socket(monkeypatch, lambda: panel)

    with _reporting(UNTRUSTED):
        await _polls(hass, freezer, 6)

    assert panel.requests == []
    assert len(panel.challenges) == 1
    assert len(panel.commands(adb_constants.WRTE)) == 2
    assert _issue(hass, entry).translation_key == "ha_certificate_untrusted_owner"
    (warning,) = _logged(caplog, logging.WARNING)
    assert "no_answer_over_adb" in warning


@pytest.mark.usefixtures("key", "resolved", "served")
async def test_a_poll_that_cannot_tell_keeps_the_wait_and_the_warning(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An unreadable status is not the panel connecting: nothing starts over."""
    opened = _panel_at_socket(monkeypatch, None)

    with _reporting(UNTRUSTED):
        await _polls(hass, freezer, 6)
    assert len(opened) == 1
    with patch.object(
        HaPaneldClient,
        "async_get_status",
        AsyncMock(side_effect=CannotConnectError),
    ):
        await _polls(hass, freezer, 1)
    with _reporting(UNTRUSTED):
        await _polls(hass, freezer, 5)

    assert len(opened) == 1
    assert len(_logged(caplog, logging.WARNING)) == 1


@pytest.mark.usefixtures("key", "resolved", "served")
async def test_adb_the_panel_app_keeps_off_is_named_as_such(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Recover on the first poll that reports the held ADB lease released."""
    panel = FakePanel()
    available = False

    def connect() -> FakePanel:
        if not available:
            raise ConnectionRefusedError
        return panel

    opened = _panel_at_socket(monkeypatch, connect)
    held = _reported(
        ["ha_trusted_certificates_v1"],
        network_adb={"managed": True, "owner_switch_wait_s": 120},
    )

    with _reporting(held):
        await _polls(hass, freezer, 6)

    assert _issue(hass, entry).translation_key == "ha_certificate_untrusted_owner"
    (warning,) = _logged(caplog, logging.WARNING)
    assert "adb_kept_off" in warning
    assert len(opened) == 1
    assert not panel.requests

    # A status without an explicit managed flag does not shorten the backoff.
    with _reporting(UNTRUSTED):
        await _polls(hass, freezer, 1)
    assert len(opened) == 1

    available = True
    released = _reported(
        ["ha_trusted_certificates_v1"],
        network_adb={"managed": False, "owner_switch_wait_s": None},
    )
    with _reporting(released):
        await _polls(hass, freezer, 1)
    assert len(opened) == 2
    assert _pem(panel.requests[0]) == CERT_A + "\n"
    assert _issue(hass, entry).translation_key == "ha_certificate_untrusted"
