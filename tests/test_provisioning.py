"""Tests for the read-only ADB installation-target preflight."""

from __future__ import annotations

import asyncio
import dataclasses
import struct
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
from adb_shell import constants as adb_constants
from adb_shell.adb_message import AdbMessage  # type: ignore[import-untyped]
from adb_shell.auth.keygen import keygen
from adb_shell.auth.sign_pythonrsa import PythonRSASigner
from adb_shell.exceptions import DeviceAuthError

from custom_components.panel_assistant import adb_protocol, provisioning
from custom_components.panel_assistant.adb_protocol import AdbInstallTarget
from custom_components.panel_assistant.client import normalize_address
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
    async_probe_install_target,
)

_FIRST_NONCE = "1" * 32
_SECOND_NONCE = "2" * 32
_THIRD_NONCE = "3" * 32


def _presence_output(
    *,
    present: bool = False,
    successor_present: bool = False,
    target_status: int = 0,
    live_status: int = 0,
    live_path: str = "package:/system/framework/framework-res.apk",
) -> bytes:
    # Each accepted application id is observed in its own segment, legacy first,
    # exactly as the command emits them.
    segments = ""
    for index, installed in enumerate((present, successor_present)):
        path = "package:/data/app/ha-paneld/base.apk\n" if installed else ""
        segments += f"{path}HAPANELD_PKG_TARGET{index}:{_FIRST_NONCE}:{target_status}\n"
    return (
        f"HAPANELD_PKG_BEGIN:{_FIRST_NONCE}\n"
        f"{segments}"
        f"{live_path}\n"
        f"HAPANELD_PKG_LIVE:{_FIRST_NONCE}:{live_status}\n"
        f"HAPANELD_PKG_END:{_FIRST_NONCE}\n"
    ).encode()


def _retained_output(
    *, retained: bool = False, successor_retained: bool = False
) -> bytes:
    segments = ""
    for index, (package_id, kept) in enumerate(
        zip(
            provisioning.PROBED_PACKAGE_IDS,
            (retained, successor_retained),
            strict=True,
        )
    ):
        listed = f"package:{package_id}\n" if kept else ""
        segments += f"{listed}HAPANELD_DATA_TARGET{index}:{_SECOND_NONCE}:0\n"
    return (
        f"HAPANELD_DATA_BEGIN:{_SECOND_NONCE}\n"
        f"{segments}"
        "package:/system/framework/framework-res.apk\n"
        f"HAPANELD_DATA_LIVE:{_SECOND_NONCE}:0\n"
        f"HAPANELD_DATA_END:{_SECOND_NONCE}\n"
    ).encode()


def _target_facts_output(
    *,
    model: str = "Electron WF1589T",
    serial: str = "WF1589T-0123",
    primary_abi: str = "arm64-v8a",
    android_sdk: str = "30",
    nonce: str = _THIRD_NONCE,
) -> bytes:
    values = {
        "MODEL": model,
        "SERIAL": serial,
        "ABI": primary_abi,
        "SDK": android_sdk,
    }
    lines = [f"HAPANELD_ID_BEGIN:{nonce}"]
    for name, value in values.items():
        lines.extend(
            (
                f"HAPANELD_ID_{name}_BEGIN:{nonce}",
                value,
                f"HAPANELD_ID_{name}_END:{nonce}:0",
            )
        )
    lines.append(f"HAPANELD_ID_END:{nonce}")
    return ("\n".join(lines) + "\n").encode()


def test_status_marker_has_bounded_decimal_grammar() -> None:
    """Only the bounded shell-status grammar reaches integer conversion."""
    prefix = "HAPANELD_PKG_TARGET"

    assert (
        provisioning._parse_status_marker(
            f"{prefix}:{_FIRST_NONCE}:999", prefix, _FIRST_NONCE
        )
        == 999
    )
    assert (
        provisioning._parse_status_marker(
            f"{prefix}:{_FIRST_NONCE}:1000", prefix, _FIRST_NONCE
        )
        is None
    )


class _FakeAdbDevice:
    def __init__(
        self,
        outputs: list[bytes | BaseException],
        *,
        connect_result: bool = True,
        connect_error: Exception | None = None,
    ) -> None:
        self.outputs = outputs
        self.connect_result = connect_result
        self.connect_error = connect_error
        self.constructor: tuple[tuple[Any, ...], dict[str, Any]] | None = None
        self.connect_kwargs: dict[str, Any] | None = None
        self.commands: list[tuple[str, dict[str, Any]]] = []
        self.closed = False

    async def connect(self, **kwargs: Any) -> bool:
        self.connect_kwargs = kwargs
        if self.connect_error is not None:
            raise self.connect_error
        return self.connect_result

    async def streaming_shell(
        self, command: str, **kwargs: Any
    ) -> AsyncIterator[bytes]:
        self.commands.append((command, kwargs))
        output = self.outputs[len(self.commands) - 1]
        if isinstance(output, BaseException):
            raise output
        yield output

    async def close(self) -> None:
        self.closed = True


class _MaliciousConnectionReader:
    def __init__(self, header: bytes) -> None:
        self._header = header
        self.requested_reads: list[int] = []

    async def read(self, numbytes: int) -> bytes:
        self.requested_reads.append(numbytes)
        if len(self.requested_reads) > 1:
            raise AssertionError("oversized packet body reached the socket reader")
        return self._header


class _FakeConnectionWriter:
    def __init__(self) -> None:
        self.closed = False
        self.data = bytearray()

    def write(self, data: bytes) -> None:
        self.data.extend(data)

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None


class _AllowGatedReader(asyncio.StreamReader):
    """Hold the panel's answer to an offered key until the person allows it."""

    def __init__(self, allow: asyncio.Event | None) -> None:
        super().__init__()
        self._allow = allow
        self.approve: Callable[[], None] | None = None

    async def read(self, n: int = -1) -> bytes:
        if self.approve is not None and not self._buffer:
            assert self._allow is not None
            await self._allow.wait()
            approve, self.approve = self.approve, None
            approve()
            self.feed_eof()
        return await super().read(n)


class _ChunkedShellDevice:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks
        self.yielded_chunks = 0

    async def streaming_shell(
        self, _command: str, **_kwargs: Any
    ) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            self.yielded_chunks += 1
            yield chunk


def _install_fake(monkeypatch: pytest.MonkeyPatch, fake: _FakeAdbDevice) -> None:
    nonces = iter((_FIRST_NONCE, _SECOND_NONCE, _THIRD_NONCE))
    monkeypatch.setattr(provisioning, "token_hex", lambda _bytes: next(nonces))

    def _factory(*args: Any, **kwargs: Any) -> _FakeAdbDevice:
        fake.constructor = (args, kwargs)
        return fake

    monkeypatch.setattr(provisioning, "AdbDeviceAsync", _factory)


async def test_install_candidate_requires_two_complete_package_manager_proofs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Package absence is a candidate, explicitly not installation admission."""
    fake = _FakeAdbDevice(
        [
            _presence_output(target_status=1),
            _retained_output(),
            _target_facts_output()
            + f"HAPANELD_STORAGE:{_THIRD_NONCE}\nwf1589t\n".encode()
            + b"/dev/block/dm-1 2000000 123456 1500000 8% /data\n",
        ]
    )
    _install_fake(monkeypatch, fake)

    probe = await async_probe_install_target(normalize_address("panel.local:9999"))

    assert probe.state is InstallTargetState.INSTALL_CANDIDATE
    assert probe.model == "Electron WF1589T"
    assert probe.serial == "WF1589T-0123"
    assert probe.primary_abi == "arm64-v8a"
    assert probe.android_sdk == 30
    assert probe.device_name == "wf1589t"
    assert probe.available_bytes == 1500000 * 1024
    assert fake.constructor is not None
    constructor_args, constructor_kwargs = fake.constructor
    assert len(constructor_args) == 1
    transport = constructor_args[0]
    assert isinstance(transport, adb_protocol._BoundedTcpTransportAsync)
    assert transport._host == "panel.local"
    assert transport._port == 5555
    assert constructor_kwargs == {
        "default_transport_timeout_s": 5.0,
        "banner": "ha-paneld-home-assistant",
    }
    assert fake.connect_kwargs is not None
    assert fake.connect_kwargs["rsa_keys"] == []
    assert all(
        fake.connect_kwargs[name] == 5.0
        for name in ("transport_timeout_s", "auth_timeout_s", "read_timeout_s")
    )
    assert len(fake.commands) == 3
    assert "pm path io.github.maxlyth.hapaneld" in fake.commands[0][0]
    assert "pm list packages -u io.github.maxlyth.hapaneld" in fake.commands[1][0]
    assert "pm path android" in fake.commands[0][0]
    assert "pm path android" in fake.commands[1][0]
    assert "getprop ro.product.model" in fake.commands[2][0]
    assert "getprop ro.serialno" in fake.commands[2][0]
    assert "getprop ro.product.cpu.abi" in fake.commands[2][0]
    assert "getprop ro.build.version.sdk" in fake.commands[2][0]
    assert all(kwargs["decode"] is False for _command, kwargs in fake.commands)
    assert fake.closed is True


@pytest.mark.parametrize(
    "facts",
    [
        _target_facts_output(serial=""),
        _target_facts_output(serial="not a serial"),
        _target_facts_output(primary_abi=""),
        _target_facts_output(android_sdk="unknown"),
        _target_facts_output(android_sdk="101"),
        _target_facts_output().replace(b"HAPANELD_ID_END", b"HAPANELD_ID_BEGIN"),
    ],
)
async def test_install_candidate_requires_valid_physical_target_facts(
    monkeypatch: pytest.MonkeyPatch, facts: bytes
) -> None:
    """A package-absence candidate requires bounded target identity."""
    fake = _FakeAdbDevice(
        [_presence_output(target_status=1), _retained_output(), facts]
    )
    _install_fake(monkeypatch, fake)

    probe = await async_probe_install_target(normalize_address("panel.local"))

    assert probe.state is InstallTargetState.RETAINED_OR_AMBIGUOUS
    assert probe.model is None
    assert probe.serial is None
    assert probe.primary_abi is None
    assert probe.android_sdk is None
    assert fake.closed is True


@pytest.mark.parametrize(
    ("facts", "expected_abi", "expected_sdk"),
    [
        (_target_facts_output(android_sdk="25"), "arm64-v8a", 25),
        (_target_facts_output(primary_abi="x86_64"), "x86_64", 30),
    ],
)
async def test_package_absent_but_unsupported_target_is_incompatible(
    monkeypatch: pytest.MonkeyPatch,
    facts: bytes,
    expected_abi: str,
    expected_sdk: int,
) -> None:
    """Current Android minSdk and production ABIs bound install compatibility."""
    fake = _FakeAdbDevice(
        [_presence_output(target_status=1), _retained_output(), facts]
    )
    _install_fake(monkeypatch, fake)

    probe = await async_probe_install_target(normalize_address("panel.local"))

    assert probe.state is InstallTargetState.INCOMPATIBLE
    assert probe.model == "Electron WF1589T"
    assert probe.serial == "WF1589T-0123"
    assert probe.primary_abi == expected_abi
    assert probe.android_sdk == expected_sdk
    assert fake.closed is True


async def test_installed_target_does_not_query_retained_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A valid installed path is sufficient to prevent first-install admission."""
    fake = _FakeAdbDevice(
        [
            _presence_output(successor_present=True),
            _target_facts_output(nonce=_SECOND_NONCE),
        ]
    )
    _install_fake(monkeypatch, fake)

    probe = await async_probe_install_target(normalize_address("192.0.2.10"))

    assert probe.state is InstallTargetState.INSTALLED
    assert probe.model == "Electron WF1589T"
    assert probe.serial == "WF1589T-0123"
    assert len(fake.commands) == 2
    assert all("pm list packages -u" not in command for command, _ in fake.commands)
    assert fake.closed is True


async def test_both_packages_installed_is_an_installed_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A part-migrated panel is installed, not a target for a fresh install."""
    fake = _FakeAdbDevice(
        [
            _presence_output(present=True, successor_present=True),
            _target_facts_output(nonce=_SECOND_NONCE),
        ]
    )
    _install_fake(monkeypatch, fake)

    probe = await async_probe_install_target(normalize_address("192.0.2.10"))

    assert probe.state is InstallTargetState.INSTALLED
    assert probe.model == "Electron WF1589T"
    assert len(fake.commands) == 2
    assert fake.closed is True


async def test_legacy_package_alone_is_a_migration_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The successor installs beside the old app, which then hands over itself.

    Its own data is what the handover migrates, so the retained-data question
    that gates a clean install is not asked and cannot refuse it.
    """
    fake = _FakeAdbDevice(
        [_presence_output(present=True), _target_facts_output(nonce=_SECOND_NONCE)]
    )
    _install_fake(monkeypatch, fake)

    probe = await async_probe_install_target(normalize_address("192.0.2.10"))

    assert probe.state is InstallTargetState.MIGRATION_CANDIDATE
    assert probe.model == "Electron WF1589T"
    assert len(fake.commands) == 2
    assert all("pm list packages -u" not in command for command, _ in fake.commands)
    assert fake.closed is True


async def test_a_migration_candidate_still_has_to_be_a_supported_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Compatibility is judged the same whether or not a panel is migrating."""
    fake = _FakeAdbDevice(
        [
            _presence_output(present=True),
            _target_facts_output(android_sdk="25", nonce=_SECOND_NONCE),
        ]
    )
    _install_fake(monkeypatch, fake)

    probe = await async_probe_install_target(normalize_address("192.0.2.10"))

    assert probe.state is InstallTargetState.INCOMPATIBLE
    assert fake.closed is True


async def test_retained_uninstalled_package_is_not_an_install_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An uninstall-with-data record never becomes an install candidate."""
    fake = _FakeAdbDevice(
        [_presence_output(target_status=0), _retained_output(retained=True)]
    )
    _install_fake(monkeypatch, fake)

    probe = await async_probe_install_target(normalize_address("panel.local"))

    assert probe.state is InstallTargetState.RETAINED_OR_AMBIGUOUS
    assert fake.closed is True


@pytest.mark.parametrize(
    "presence",
    [
        b"",
        _presence_output(present=True, target_status=1),
        _presence_output(target_status=137),
        _presence_output(live_status=1),
        _presence_output(live_path="package:relative.apk"),
        _presence_output().replace(b"HAPANELD_PKG_END", b"HAPANELD_PKG_BEGIN"),
        b"unexpected\n" + _presence_output(),
        _presence_output() + b"unexpected\n",
        _presence_output().replace(
            b"HAPANELD_PKG_LIVE", b"unexpected\nHAPANELD_PKG_LIVE"
        ),
        b"\xff",
        b"x" * (16 * 1024 + 1),
    ],
)
async def test_malformed_or_excessive_presence_fails_closed(
    monkeypatch: pytest.MonkeyPatch, presence: bytes
) -> None:
    """Partial, contradictory, malformed and excessive replies are never candidates."""
    fake = _FakeAdbDevice([presence])
    _install_fake(monkeypatch, fake)

    probe = await async_probe_install_target(normalize_address("panel.local"))

    assert probe.state is InstallTargetState.RETAINED_OR_AMBIGUOUS
    assert len(fake.commands) == 1
    assert fake.closed is True


async def test_excessive_numeric_presence_status_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A digit-only marker cannot escape the stable ambiguous-state result."""
    marker = "9" * 5000
    presence = _presence_output().replace(
        f"HAPANELD_PKG_TARGET0:{_FIRST_NONCE}:0".encode(),
        f"HAPANELD_PKG_TARGET0:{_FIRST_NONCE}:{marker}".encode(),
    )
    fake = _FakeAdbDevice([presence])
    _install_fake(monkeypatch, fake)

    probe = await async_probe_install_target(normalize_address("panel.local"))

    assert probe.state is InstallTargetState.RETAINED_OR_AMBIGUOUS
    assert len(fake.commands) == 1
    assert fake.closed is True


@pytest.mark.parametrize(
    "retained",
    [
        b"",
        _retained_output().replace(
            b"DATA_TARGET0:" + _SECOND_NONCE.encode() + b":0",
            b"DATA_TARGET0:" + _SECOND_NONCE.encode() + b":1",
        ),
        _retained_output().replace(b"HAPANELD_DATA_END", b"HAPANELD_DATA_LIVE"),
        _retained_output().replace(
            b"package:/system/framework/framework-res.apk",
            b"unexpected\npackage:/system/framework/framework-res.apk",
        ),
        _retained_output() + b"unexpected\n",
        _retained_output().replace(
            b"HAPANELD_DATA_TARGET",
            b"package:io.github.maxlyth.hapaneld.debug\nHAPANELD_DATA_TARGET",
        ),
    ],
)
async def test_ambiguous_retained_data_fails_closed(
    monkeypatch: pytest.MonkeyPatch, retained: bytes
) -> None:
    """A second observation must prove absence before package-state candidacy."""
    fake = _FakeAdbDevice([_presence_output(target_status=1), retained])
    _install_fake(monkeypatch, fake)

    probe = await async_probe_install_target(normalize_address("panel.local"))

    assert probe.state is InstallTargetState.RETAINED_OR_AMBIGUOUS
    assert fake.closed is True


async def test_authentication_request_is_reported_without_a_shell_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No-key preflight distinguishes a target that requires user authorization."""
    fake = _FakeAdbDevice(
        [], connect_error=DeviceAuthError("Device authentication required")
    )
    _install_fake(monkeypatch, fake)

    probe = await async_probe_install_target(normalize_address("panel.local"))

    assert probe.state is InstallTargetState.ADB_UNAUTHORIZED
    assert fake.connect_kwargs is not None
    assert fake.connect_kwargs["rsa_keys"] == []
    assert fake.commands == []
    assert fake.closed is True


@pytest.fixture
def adb_signer(tmp_path: Path) -> PythonRSASigner:
    """Use a disposable real ADB identity for the library handshake."""
    key_path = tmp_path / "adb-key"
    keygen(str(key_path))
    return PythonRSASigner(
        key_path.with_suffix(".pub").read_text(), key_path.read_text()
    )


def _install_adb_handshake(
    monkeypatch: pytest.MonkeyPatch,
    *,
    reject_signature: bool = False,
    approve_public_key: bool = False,
    allow: asyncio.Event | None = None,
) -> _FakeConnectionWriter:
    """Replay a protected peer through the real bounded socket transport.

    With ``allow`` the peer answers an offered key only once the event is set,
    as a person tapping Allow does; it never closes the connection meanwhile.
    """
    reader = _AllowGatedReader(allow)
    writer = _FakeConnectionWriter()

    def receive(command: bytes, arg0: int, arg1: int, data: bytes = b"") -> None:
        packet = AdbMessage(command, arg0, arg1, data)
        reader.feed_data(packet.pack() + data)

    receive(adb_constants.AUTH, adb_constants.AUTH_TOKEN, 0, b"a" * 20)
    if reject_signature:
        receive(adb_constants.AUTH, adb_constants.AUTH_TOKEN, 0, b"b" * 20)

    def approve() -> None:
        receive(
            adb_constants.CNXN,
            adb_constants.VERSION,
            adb_constants.MAX_ADB_DATA,
            b"device::panel\0",
        )
        for local_id, output in enumerate(
            (
                _presence_output(successor_present=True),
                _target_facts_output(nonce=_SECOND_NONCE),
            ),
            start=1,
        ):
            receive(adb_constants.OKAY, local_id, local_id)
            receive(adb_constants.WRTE, local_id, local_id, output)
            receive(adb_constants.CLSE, local_id, local_id)

    if allow is not None:
        reader.approve = approve
    else:
        if not reject_signature or approve_public_key:
            approve()
        reader.feed_eof()

    async def open_connection(
        host: str, port: int
    ) -> tuple[asyncio.StreamReader, _FakeConnectionWriter]:
        assert (host, port) == ("panel.local", 5555)
        return reader, writer

    nonces = iter((_FIRST_NONCE, _SECOND_NONCE))
    monkeypatch.setattr(provisioning, "token_hex", lambda _bytes: next(nonces))
    monkeypatch.setattr(asyncio, "open_connection", open_connection)
    return writer


def _sent_adb_packets(
    writer: _FakeConnectionWriter,
) -> list[tuple[bytes, int, bytes]]:
    """Decode the host packets that would have reached adbd."""
    packets = []
    data = bytes(writer.data)
    while data:
        command, arg0, _arg1, length, _checksum, _magic = struct.unpack(
            adb_constants.MESSAGE_FORMAT, data[: adb_constants.MESSAGE_SIZE]
        )
        start = adb_constants.MESSAGE_SIZE
        packets.append(
            (adb_constants.WIRE_TO_ID[command], arg0, data[start : start + length])
        )
        data = data[start + length :]
    return packets


async def test_rejected_signature_does_not_prompt_without_authorization(
    monkeypatch: pytest.MonkeyPatch, adb_signer: PythonRSASigner
) -> None:
    """A global key rejected by this panel cannot cause an approval prompt."""
    writer = _install_adb_handshake(monkeypatch, reject_signature=True)

    async with asyncio.timeout(1):
        probe = await async_probe_install_target(
            normalize_address("panel.local"), adb_signer
        )

    packets = _sent_adb_packets(writer)
    assert packets[1][:2] == (adb_constants.AUTH, adb_constants.AUTH_SIGNATURE)
    assert not any(
        command == adb_constants.AUTH and arg0 == adb_constants.AUTH_RSAPUBLICKEY
        for command, arg0, _data in packets
    )
    assert probe.state is InstallTargetState.ADB_UNAUTHORIZED
    assert all(command != adb_constants.OPEN for command, _arg0, _data in packets)
    assert writer.closed is True


async def test_explicit_authorization_offers_public_key_after_signature_rejection(
    monkeypatch: pytest.MonkeyPatch, adb_signer: PythonRSASigner
) -> None:
    """Consent permits the exact host key offer and physical Allow completes it."""
    writer = _install_adb_handshake(
        monkeypatch, reject_signature=True, approve_public_key=True
    )

    async with asyncio.timeout(1):
        probe = await async_probe_install_target(
            normalize_address("panel.local"), adb_signer, authorize=True
        )

    assert probe.state is InstallTargetState.INSTALLED
    packets = _sent_adb_packets(writer)
    assert packets[1][:2] == (adb_constants.AUTH, adb_constants.AUTH_SIGNATURE)
    public_key = adb_signer.GetPublicKey()
    assert public_key is not None
    assert packets[2] == (
        adb_constants.AUTH,
        adb_constants.AUTH_RSAPUBLICKEY,
        public_key.encode("ascii") + b"\0",
    )
    assert probe.serial == "WF1589T-0123"
    assert writer.closed is True


async def test_an_offered_key_waits_for_the_allow_on_its_own_connection(
    monkeypatch: pytest.MonkeyPatch, adb_signer: PythonRSASigner
) -> None:
    """Android allows the connection that offered the key, so that one waits.

    The Allow comes later than any other ADB answer is waited for, and the key
    is offered once.
    """
    monkeypatch.setattr(provisioning, "_CONNECT_TIMEOUT_SECONDS", 0.05)
    allow = asyncio.Event()
    writer = _install_adb_handshake(monkeypatch, reject_signature=True, allow=allow)
    tap = asyncio.get_running_loop().call_later(0.3, allow.set)

    try:
        async with asyncio.timeout(2):
            probe = await async_probe_install_target(
                normalize_address("panel.local"),
                adb_signer,
                authorize=True,
                approval_seconds=1.0,
            )
    finally:
        tap.cancel()

    assert probe.state is InstallTargetState.INSTALLED
    offers = [
        packet
        for packet in _sent_adb_packets(writer)
        if packet[:2] == (adb_constants.AUTH, adb_constants.AUTH_RSAPUBLICKEY)
    ]
    assert len(offers) == 1
    assert writer.closed is True


async def test_an_offered_key_nobody_allows_is_unauthorized_not_unreachable(
    monkeypatch: pytest.MonkeyPatch, adb_signer: PythonRSASigner
) -> None:
    """The panel answered and was asked; only the Allow is missing."""
    writer = _install_adb_handshake(
        monkeypatch, reject_signature=True, allow=asyncio.Event()
    )

    async with asyncio.timeout(2):
        probe = await async_probe_install_target(
            normalize_address("panel.local"),
            adb_signer,
            authorize=True,
            approval_seconds=0.2,
        )

    assert probe.state is InstallTargetState.ADB_UNAUTHORIZED
    assert writer.closed is True


async def test_trusted_signer_authenticates_without_public_key_offer(
    monkeypatch: pytest.MonkeyPatch, adb_signer: PythonRSASigner
) -> None:
    """A panel already trusting the HA key keeps its passive read-only route."""
    writer = _install_adb_handshake(monkeypatch)

    async with asyncio.timeout(1):
        probe = await async_probe_install_target(
            normalize_address("panel.local"), adb_signer
        )

    auth_packets = [
        packet
        for packet in _sent_adb_packets(writer)
        if packet[0] == adb_constants.AUTH
    ]
    assert [(arg0, data) for _command, arg0, data in auth_packets] == [
        (adb_constants.AUTH_SIGNATURE, adb_signer.Sign(b"a" * 20))
    ]
    assert probe.state is InstallTargetState.INSTALLED
    assert probe.serial == "WF1589T-0123"
    assert writer.closed is True


async def test_connection_packet_body_is_bounded_before_socket_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An attacker-declared connection body is refused before its socket read."""
    command = adb_constants.ID_TO_WIRE[adb_constants.CNXN]
    excessive_length = adb_protocol._MAX_ADB_PACKET_BYTES + 1
    header = struct.pack(
        adb_constants.MESSAGE_FORMAT,
        command,
        adb_constants.VERSION,
        adb_constants.MAX_ADB_DATA,
        excessive_length,
        0,
        command ^ 0xFFFFFFFF,
    )
    reader = _MaliciousConnectionReader(header)
    writer = _FakeConnectionWriter()

    async def _open_connection(
        host: str, port: int
    ) -> tuple[_MaliciousConnectionReader, _FakeConnectionWriter]:
        assert host == "panel.local"
        assert port == 5555
        return reader, writer

    monkeypatch.setattr(asyncio, "open_connection", _open_connection)

    probe = await async_probe_install_target(normalize_address("panel.local"))

    assert probe.state is InstallTargetState.RETAINED_OR_AMBIGUOUS
    assert reader.requested_reads == [adb_constants.MESSAGE_SIZE]
    assert excessive_length not in reader.requested_reads
    assert writer.closed is True


async def test_shell_output_limit_stops_before_a_second_chunk() -> None:
    """The aggregate shell bound rejects before consuming later output."""
    device = _ChunkedShellDevice(
        [b" " * (provisioning._MAX_SHELL_RESPONSE_BYTES + 1), b"not consumed"]
    )

    with pytest.raises(provisioning._MalformedProbeResponse):
        await provisioning._async_bounded_shell(device, "read-only")  # type: ignore[arg-type]

    assert device.yielded_chunks == 1


@pytest.mark.parametrize(
    ("connect_result", "connect_error"),
    [(False, None), (True, ConnectionRefusedError())],
)
async def test_unreachable_adb_is_distinct_from_authorization(
    monkeypatch: pytest.MonkeyPatch,
    connect_result: bool,
    connect_error: Exception | None,
) -> None:
    """No listener and failed negotiation remain an ADB reachability outcome."""
    fake = _FakeAdbDevice(
        [], connect_result=connect_result, connect_error=connect_error
    )
    _install_fake(monkeypatch, fake)

    probe = await async_probe_install_target(normalize_address("panel.local"))

    assert probe.state is InstallTargetState.ADB_UNREACHABLE
    assert fake.commands == []
    assert fake.closed is True


async def test_shell_transport_failure_is_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A connection lost before proof is not mistaken for a candidate."""
    fake = _FakeAdbDevice([ConnectionResetError()])
    _install_fake(monkeypatch, fake)

    probe = await async_probe_install_target(normalize_address("panel.local"))

    assert probe.state is InstallTargetState.ADB_UNREACHABLE
    assert fake.closed is True


@pytest.mark.parametrize("retained", [False, True])
async def test_slow_package_manager_proofs_preserve_target_classification(
    monkeypatch: pytest.MonkeyPatch, retained: bool
) -> None:
    """Slow complete observations still distinguish clean and retained targets."""
    fake = _FakeAdbDevice(
        [
            _presence_output(target_status=1),
            _retained_output(retained=retained),
            _target_facts_output(),
        ]
    )
    _install_fake(monkeypatch, fake)
    original_timeout = asyncio.timeout
    original_shell = fake.streaming_shell
    # Scale both elapsed time and deadlines so real cancellation stays exercised.
    time_scale = 0.01
    monkeypatch.setattr(
        asyncio,
        "timeout",
        lambda seconds: original_timeout(
            None if seconds is None else seconds * time_scale
        ),
    )

    async def slow_shell(command: str, **kwargs: Any) -> AsyncIterator[bytes]:
        async with original_timeout(
            min(kwargs["transport_timeout_s"], kwargs["read_timeout_s"]) * time_scale
        ):
            await asyncio.sleep(15 * time_scale)
            async for chunk in original_shell(command, **kwargs):
                yield chunk

    monkeypatch.setattr(fake, "streaming_shell", slow_shell)

    probe = await async_probe_install_target(normalize_address("panel.local"))

    assert probe.state is (
        InstallTargetState.RETAINED_OR_AMBIGUOUS
        if retained
        else InstallTargetState.INSTALL_CANDIDATE
    )
    assert fake.closed is True


@pytest.mark.parametrize("trickling", [False, True])
async def test_shell_observation_beyond_deadline_refuses_target(
    monkeypatch: pytest.MonkeyPatch, trickling: bool
) -> None:
    """Neither a stalled shell nor ongoing partial output can extend admission."""
    fake = _FakeAdbDevice([])
    _install_fake(monkeypatch, fake)
    original_timeout = asyncio.timeout
    time_scale = 0.01
    monkeypatch.setattr(
        asyncio,
        "timeout",
        lambda seconds: original_timeout(
            None if seconds is None else seconds * time_scale
        ),
    )
    cancelled = False

    async def slow_shell(_command: str, **kwargs: Any) -> AsyncIterator[bytes]:
        nonlocal cancelled
        try:
            # Every trickle arrives within the per-read limit, but the complete
            # observation exceeds the overall shell deadline.
            for _ in range(6 if trickling else 1):
                async with original_timeout(
                    min(kwargs["transport_timeout_s"], kwargs["read_timeout_s"])
                    * time_scale
                ):
                    await asyncio.sleep((6 if trickling else 36) * time_scale)
                yield b"partial\n"
        except asyncio.CancelledError:
            cancelled = True
            raise

    monkeypatch.setattr(fake, "streaming_shell", slow_shell)

    probe = await async_probe_install_target(normalize_address("panel.local"))

    assert probe.state is InstallTargetState.ADB_UNREACHABLE
    assert cancelled is True
    assert fake.closed is True


async def test_unexpected_probe_failure_propagates_after_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Programming failures are not disguised as ADB reachability errors."""
    fake = _FakeAdbDevice([RuntimeError("unexpected")])
    _install_fake(monkeypatch, fake)

    with pytest.raises(RuntimeError, match="unexpected"):
        await async_probe_install_target(normalize_address("panel.local"))

    assert fake.closed is True


async def test_cancellation_propagates_after_bounded_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Home Assistant task cancellation is not converted into device failure."""
    fake = _FakeAdbDevice([asyncio.CancelledError()])
    _install_fake(monkeypatch, fake)

    with pytest.raises(asyncio.CancelledError):
        await async_probe_install_target(normalize_address("panel.local"))

    assert fake.closed is True


@pytest.mark.parametrize("missing", ["model", "serial", "primary_abi", "android_sdk"])
def test_a_probe_missing_any_identity_fact_names_no_adb_target(missing: str) -> None:
    """Every ADB entry point gets a target only from a fully identified probe."""
    facts = {
        "model": "NSPanel",
        "serial": "SERIAL-1",
        "primary_abi": "arm64-v8a",
        "android_sdk": 30,
    }
    address = normalize_address("192.168.1.23")
    complete = InstallTargetProbe(state=InstallTargetState.INSTALLED, **facts)
    assert complete.adb_target(address) == AdbInstallTarget(address=address, **facts)
    partial = InstallTargetProbe(
        state=InstallTargetState.INSTALLED, **(facts | {missing: None})
    )
    assert partial.adb_target(address) is None


@pytest.mark.parametrize(
    "changed",
    [
        {"serial": "SERIAL-2"},
        {"model": "Other Panel"},
        {"primary_abi": "armeabi-v7a"},
        {"android_sdk": 30},
    ],
)
def test_one_changed_fact_is_another_physical_target(changed: dict[str, Any]) -> None:
    """Every entry point compares a fresh probe with an approved target this way."""
    facts = {
        "serial": "SERIAL-1",
        "model": "Test Panel",
        "primary_abi": "arm64-v8a",
        "android_sdk": 34,
    }
    approved = adb_protocol.AdbInstallTarget(
        address=normalize_address("192.168.1.20:5555"), **facts
    )
    probe = InstallTargetProbe(state=InstallTargetState.INSTALLED, **facts)

    assert adb_protocol.same_physical_target(probe, approved)
    assert not adb_protocol.same_physical_target(
        dataclasses.replace(probe, **changed), approved
    )
