"""Hand a stranded panel Home Assistant's certificate over its ADB connection.

A bound panel takes Home Assistant's certificate over its session, but a panel
that does not trust the certificate Home Assistant now serves cannot open the
session, so it never receives it: the owner switched from HTTP to a certificate
of their own, or the certificate changed while the panel was off. The panel
accepts recovery only from loopback and with proof from its current Home
Assistant binding. Two ADB streams to the panel's own port carry a challenge
and the signed certificate write. The ADB key opens the streams. The pairing
key authorizes the certificate.

Nothing else on the panel changes. The key is never offered, so the panel shows
no prompt; ADB that is off, or a key the panel does not hold, is recorded and
left as it is, because the owner's ADB settings are theirs. The Repair then
says what the owner can do.

Each panel gets one delivery of each bundle. A failed attempt is tried again
later, waiting longer each time, and only while the panel still refuses the
certificate; a delivered bundle is never sent again.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util

from .const import CONFIG_PATH, DOMAIN
from .ha_certificate import CHECK_INTERVAL, async_get_ha_certificates
from .panel_operations import claim_panel_operation, release_panel_operation
from .rest_api_fallback import (
    HEX_32_BYTES,
    REST_CHALLENGE_FIELD,
    current_fallback_credentials,
    signed_headers,
)
from .transport_protocol import FEATURE_HA_TRUSTED_CERTIFICATES
from .transport_sessions import async_get_sessions

if TYPE_CHECKING:
    from .client import PanelAddress, PanelHealth
    from .coordinator import HaPaneldDataUpdateCoordinator, PanelSnapshot

_LOGGER = logging.getLogger(__name__)

DATA_CERTIFICATE_RECOVERY: Final = "ha_certificate_recovery"
# A failed attempt waits one certificate check before the next, then twice as
# long each time. The cap is six checks: an owner who turns Network ADB on sees
# the panel recover within the hour, and a refused attempt costs one TCP
# handshake.
_FIRST_WAIT: Final = CHECK_INTERVAL
_LONGEST_WAIT: Final = 6 * CHECK_INTERVAL
# Connect, write and the app's answer; the parts are bounded by the ADB layer.
_ATTEMPT_TIMEOUT_SECONDS: Final = 45
_RECOVERY_PATH: Final = f"{CONFIG_PATH}/ha-certificate-recovery"


class RecoveryReason(StrEnum):
    """Why Panel Assistant could not hand the certificate over by ADB."""

    NO_FEATURE = "panel_does_not_take_certificate"
    NO_CERTIFICATE = "no_certificate"
    NO_CURRENT_BINDING = "no_current_ha_binding"
    NO_ADB_KEY = "no_adb_key"
    ADDRESS_UNKNOWN = "address_unknown"
    ADB_CLOSED = "adb_closed"
    ADB_KEPT_OFF = "adb_kept_off"
    ADB_KEY_REFUSED = "adb_key_refused"
    NO_ANSWER = "no_answer_over_adb"
    PANEL_REFUSED = "panel_refused"
    STILL_REFUSED = "still_refused"


_REASON_TEXT: Final = {
    RecoveryReason.NO_FEATURE: "its app does not take Home Assistant's certificate",
    RecoveryReason.NO_CERTIFICATE: (
        "Home Assistant serves no certificate of its own (plain HTTP or a "
        "reverse proxy), or it could not be read"
    ),
    RecoveryReason.NO_CURRENT_BINDING: "Home Assistant holds no current pairing key",
    RecoveryReason.NO_ADB_KEY: "Home Assistant holds no ADB key",
    RecoveryReason.ADDRESS_UNKNOWN: "the panel's address could not be confirmed",
    RecoveryReason.ADB_CLOSED: "the panel's network ADB does not answer",
    RecoveryReason.ADB_KEPT_OFF: (
        "the panel app still holds the network ADB lease and keeps ADB off"
    ),
    RecoveryReason.ADB_KEY_REFUSED: "the panel does not accept this Home "
    "Assistant's ADB key",
    RecoveryReason.NO_ANSWER: "the panel did not answer over ADB",
    RecoveryReason.PANEL_REFUSED: "the panel app refused the certificate",
    RecoveryReason.STILL_REFUSED: "the panel holds the certificate and still "
    "refuses the connection",
}


class _Busy(Exception):
    """An install is active or the attempt's panel evidence has changed."""


@dataclass(slots=True)
class _Recovery:
    """One panel's recovery while it refuses the certificate."""

    #: The digest of the bundle the panel was handed, never sent again.
    delivered: str | None = None
    #: Why the last attempt could not deliver; None before one, or once it did.
    reason: RecoveryReason | None = None
    #: The reason already logged, so an episode warns once per reason.
    warned: RecoveryReason | None = None
    retry_delay: timedelta = _FIRST_WAIT
    not_before: datetime | None = None


def _digest(bundle: str) -> str:
    return hashlib.sha256(bundle.encode()).hexdigest()


def _request(port: int, body: bytes, proof: dict[str, str]) -> bytes:
    """Write the exact PEM bytes covered by the pairing proof."""
    proof_headers = "".join(f"{name}: {value}\r\n" for name, value in proof.items())
    head = (
        f"POST {_RECOVERY_PATH} HTTP/1.1\r\n"
        # An address literal: the app refuses a name it could not have been
        # reached by.
        f"Host: 127.0.0.1:{port}\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        "Accept: application/json\r\n"
        f"{proof_headers}"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    )
    return head.encode() + body


def _http_body(answer: bytes) -> bytes:
    """Return the body of a successful response on the closed HTTP stream."""
    head, separator, body = answer.partition(b"\r\n\r\n")
    status = head.partition(b"\r\n")[0].split(maxsplit=2)
    if (
        not separator
        or len(status) < 2
        or status[0] not in (b"HTTP/1.1", b"HTTP/1.0")
        or status[1] != b"200"
    ):
        raise ValueError
    return body


def _taken(answer: bytes) -> bool:
    """True when the app saved the bundle, False when it already held it.

    Anything else, including an answer that cannot be read, is a refusal.
    """
    document = json.loads(_http_body(answer))
    if not isinstance(document, dict):
        raise ValueError
    if document.get("status") == "saved":
        return True
    if document.get("status") == "no-op":
        return False
    raise ValueError


def states_feature(hass: HomeAssistant, coordinator: Any, entry_id: str) -> bool:
    """Whether the panel states it takes the certificate: its status, or last hello."""
    status = coordinator.data.status if coordinator.data is not None else None
    if status is not None and FEATURE_HA_TRUSTED_CERTIFICATES in status.features:
        return True
    session = async_get_sessions(hass).get(entry_id)
    return session is not None and FEATURE_HA_TRUSTED_CERTIFICATES in session.features


class CertificateRecovery:
    """Recovers each panel that refuses the certificate, one attempt at a time."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Start with no panel to recover."""
        self._hass = hass
        self._panels: dict[str, _Recovery] = {}

    @callback
    def needs_owner(self, entry_id: str) -> bool:
        """Whether the owner has to act: Panel Assistant cannot recover the panel."""
        recovery = self._panels.get(entry_id)
        return recovery is not None and recovery.reason is not None

    @callback
    def forget(self, entry_id: str) -> None:
        """The panel connected, or its entry went: a later episode starts afresh."""
        self._panels.pop(entry_id, None)

    @callback
    def consider(
        self, entry: ConfigEntry, coordinator: HaPaneldDataUpdateCoordinator
    ) -> None:
        """Start an attempt for a panel that refuses the certificate, when due.

        Only a session ends an episode: a poll that cannot tell, or a panel
        between two of its own attempts, keeps what was delivered and the wait.
        """
        if coordinator.connected:
            self.forget(entry.entry_id)
            return
        if not coordinator.certificate_untrusted:
            return
        recovery = self._panels.setdefault(entry.entry_id, _Recovery())
        if not states_feature(self._hass, coordinator, entry.entry_id):
            self._failed(entry, recovery, RecoveryReason.NO_FEATURE, wait=False)
            return
        # After waiting for a managed lease, the panel's next status can report
        # it has released ADB. Retry on that poll so it can reconnect promptly.
        snapshot = coordinator.data
        status = snapshot.status
        reopened = (
            recovery.reason is RecoveryReason.ADB_KEPT_OFF
            and status is not None
            and status.network_adb_managed is False
        )
        if (
            not reopened
            and recovery.not_before is not None
            and dt_util.utcnow() < recovery.not_before
        ):
            return
        # One attempt at a time, and none while an install, update or repair
        # works on the panel: the claim is held until the outcome is recorded.
        if not claim_panel_operation(self._hass, entry.entry_id):
            return
        entry.async_create_background_task(
            self._hass,
            self._async_attempt(
                entry, coordinator, snapshot, coordinator.client.address, recovery
            ),
            f"{DOMAIN} {entry.title} certificate recovery",
        )

    async def _async_attempt(
        self,
        entry: ConfigEntry,
        coordinator: HaPaneldDataUpdateCoordinator,
        snapshot: PanelSnapshot,
        address: PanelAddress,
        recovery: _Recovery,
    ) -> None:
        def current() -> bool:
            return (
                coordinator.certificate_untrusted
                and coordinator.client.address == address
                and coordinator.data.status_carrier == snapshot.status_carrier
                and self._panels.get(entry.entry_id) is recovery
            )

        try:
            try:
                outcome = await self._async_deliver(
                    entry, coordinator, address, snapshot.health, recovery, current
                )
            except _Busy:
                return
            if not current():
                return
            if not isinstance(outcome, RecoveryReason) and outcome[0]:
                _LOGGER.info(
                    "%s refused Home Assistant's certificate, so Panel Assistant "
                    "handed it to the panel over its ADB connection",
                    entry.title,
                )
            if isinstance(outcome, RecoveryReason):
                self._failed(entry, recovery, outcome, wait=True)
            else:
                recovery.delivered = outcome[1]
                recovery.reason = recovery.warned = None
                recovery.retry_delay = _FIRST_WAIT
                # As long as any panel gets to connect before it is called
                # offline.
                from .coordinator import NOT_SIGNED_IN_GRACE

                recovery.not_before = dt_util.utcnow() + NOT_SIGNED_IN_GRACE
        finally:
            release_panel_operation(self._hass, entry.entry_id)
        from .repairs_not_signed_in import async_evaluate_not_signed_in

        async_evaluate_not_signed_in(self._hass, entry)

    @callback
    def _failed(
        self,
        entry: ConfigEntry,
        recovery: _Recovery,
        reason: RecoveryReason,
        *,
        wait: bool,
    ) -> None:
        recovery.reason = reason
        if wait:
            recovery.not_before = dt_util.utcnow() + recovery.retry_delay
            recovery.retry_delay = min(2 * recovery.retry_delay, _LONGEST_WAIT)
        if recovery.warned is not reason:
            recovery.warned = reason
            _LOGGER.warning(
                "%s refuses Home Assistant's certificate, and Panel Assistant "
                "cannot hand it over by ADB: %s (%s)",
                entry.title,
                _REASON_TEXT[reason],
                reason,
            )

    async def _async_deliver(
        self,
        entry: ConfigEntry,
        coordinator: HaPaneldDataUpdateCoordinator,
        address: PanelAddress,
        health: PanelHealth,
        recovery: _Recovery,
        current: Callable[[], bool],
    ) -> RecoveryReason | tuple[bool, str]:
        """Deliver once over ADB: (saved, digest), or why it could not."""
        from . import adb_protocol as adb
        from .adb_credentials import (
            AdbCredentialError,
            async_get_durable_adb_credential,
        )
        from .client import HaPaneldError, InvalidResponseError, parse_health_response
        from .install_jobs import async_get_install_job_manager
        from .install_network import InstallNetworkError, async_pin_entry_target
        from .install_receipt import InstallJobError

        bundle = await async_get_ha_certificates(self._hass).async_bundle()
        if bundle is None:
            return RecoveryReason.NO_CERTIFICATE
        digest = _digest(bundle)
        if digest == recovery.delivered:
            return RecoveryReason.STILL_REFUSED
        paired = current_fallback_credentials(self._hass, entry)
        if paired is None:
            return RecoveryReason.NO_CURRENT_BINDING
        did, private_key = paired

        def binding_current() -> bool:
            return (
                current() and current_fallback_credentials(self._hass, entry) == paired
            )

        try:
            credential = await async_get_durable_adb_credential(self._hass)
        except AdbCredentialError:
            return RecoveryReason.NO_ADB_KEY
        device = None
        try:
            async with asyncio.timeout(_ATTEMPT_TIMEOUT_SECONDS):
                if not binding_current():
                    raise _Busy
                try:
                    pinned = await async_pin_entry_target(
                        self._hass, address, health, entry.unique_id
                    )
                except InstallNetworkError, HaPaneldError:
                    pinned = None
                if pinned is None:
                    return RecoveryReason.ADDRESS_UNKNOWN
                manager = await async_get_install_job_manager(self._hass)
                if (
                    await manager.async_find_active(
                        entry.data[CONF_ADDRESS], pinned.pinned.stored_value
                    )
                    or not binding_current()
                ):
                    raise _Busy
                try:
                    device = await adb.async_connect_host(
                        pinned.pinned.host, credential.signer, authorize=False
                    )
                except adb.InstallAdbError as err:
                    if not binding_current():
                        raise _Busy from err
                    if err.code is adb.InstallAdbErrorCode.AUTHORIZATION_REQUIRED:
                        return RecoveryReason.ADB_KEY_REFUSED
                    if err.code is adb.InstallAdbErrorCode.TARGET_UNREACHABLE:
                        # The panel's own report: its lease holds ADB off.
                        status = coordinator.data.status
                        if status is not None and status.network_adb_managed:
                            return RecoveryReason.ADB_KEPT_OFF
                        return RecoveryReason.ADB_CLOSED
                    raise
                if not binding_current():
                    raise _Busy
                challenge_answer = await adb.async_loopback_exchange(
                    device,
                    address.port,
                    (
                        f"GET /health?{REST_CHALLENGE_FIELD}=1 HTTP/1.1\r\n"
                        f"Host: 127.0.0.1:{address.port}\r\n"
                        "Content-Length: 0\r\nConnection: close\r\n\r\n"
                    ).encode(),
                )
                if not binding_current():
                    raise _Busy
                if challenge_answer is None:
                    return RecoveryReason.NO_ANSWER
                try:
                    health_line = _http_body(challenge_answer).decode("ascii")
                    challenges = [
                        token.partition("=")[2]
                        for token in health_line.rstrip("\n").split(" ")
                        if token.startswith(f"{REST_CHALLENGE_FIELD}=")
                    ]
                    if (
                        parse_health_response(health_line).discovery_id != did
                        or len(challenges) != 1
                        or HEX_32_BYTES.fullmatch(challenges[0]) is None
                    ):
                        return RecoveryReason.PANEL_REFUSED
                    proof = signed_headers(
                        private_key,
                        challenges[0],
                        "POST",
                        f"{_RECOVERY_PATH}\n{digest}",
                    )
                except InvalidResponseError, ValueError:
                    return RecoveryReason.PANEL_REFUSED
                answer = await adb.async_loopback_exchange(
                    device, address.port, _request(address.port, bundle.encode(), proof)
                )
                if not binding_current():
                    raise _Busy
        except (
            InstallJobError,
            adb.InstallAdbError,
            adb._MalformedAdbResponse,
            adb._UnsafeAdbPacket,
            *adb._ADB_EXCEPTIONS,
            TimeoutError,
        ):
            return RecoveryReason.NO_ANSWER
        finally:
            await adb._async_close(device)
        if answer is None:
            return RecoveryReason.NO_ANSWER
        try:
            return _taken(answer), digest
        except ValueError:
            return RecoveryReason.PANEL_REFUSED


@callback
def async_get_certificate_recovery(hass: HomeAssistant) -> CertificateRecovery:
    """Return the installation's certificate recovery, creating it on first use."""
    domain_data: dict[str, Any] = hass.data.setdefault(DOMAIN, {})
    recovery: CertificateRecovery | None = domain_data.get(DATA_CERTIFICATE_RECOVERY)
    if recovery is None:
        recovery = domain_data[DATA_CERTIFICATE_RECOVERY] = CertificateRecovery(hass)
    return recovery
