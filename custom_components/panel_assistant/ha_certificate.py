"""Hand each panel the certificate this Home Assistant serves.

A Home Assistant that serves HTTPS with its own certificate (self-signed, or
issued by a private CA) fails Android's platform validation, and a wall panel
must never skip validation. Panel Assistant already knows the answer the panel
lacks: it runs inside the Home Assistant that holds the certificate. So it
delivers the certificate to a panel that states the
``ha_trusted_certificates_v1`` feature, which trusts it for the bound Home
Assistant's host only and only when Android's own store does not.

What is delivered, and why it is authoritative:

* **The chain Core serves**, read over a loopback TLS connection to Core's own
  port. Loopback leaves no one in between, so this is the certificate the panel
  will be shown, whoever issued it.
* **The configured certificate file**, when Home Assistant's HTTP settings name
  one. It can carry the issuing CA, which keeps panels working across leaf
  renewals, and it shows a renewed certificate before Core restarts into it.

Only certificate blocks ever leave Home Assistant. For the optional Panel
Assistant TLS site on plain HTTP Core, only the setup handover sends that
site's separate authority. Its rotating server certificates continue to
validate against the same authority. Session and ADB delivery continue to
use Core's certificate, when Core serves TLS.

Where it goes:

* **Over the panel's session**, as the ``settings`` management command: when a
  session opens, and when the bundle changes. One timer for the whole
  installation compares the bundle every few minutes, so a renewed file waiting
  for a restart reaches every connected panel together with the certificate
  Core still serves, and the restart strands none of them.
* **In the install handover**, together with ``ha_url`` in one POST to the
  panel's own address, because a panel being set up has no session yet. The
  panel refuses the certificate in any other write to that address from the
  network, so a bound panel is never sent it there.
* **Over ADB, to the panel itself**, only for a bound panel that refuses the
  certificate and so cannot open the session that would bring it (see
  ``ha_certificate_recovery.py``).
"""

from __future__ import annotations

import asyncio
import logging
import re
import ssl
import sys
from collections.abc import Callable
from contextlib import suppress
from datetime import timedelta
from ipaddress import ip_address
from typing import Any, Final

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util.ssl import client_context_no_verify

from .const import DOMAIN
from .local_https import async_local_https
from .transport_protocol import (
    ERR_PANEL_UNAVAILABLE,
    FEATURE_HA_TRUSTED_CERTIFICATES,
    MANAGE_SETTINGS,
    SETTING_HA_TRUSTED_CERTIFICATES,
)
from .transport_sessions import (
    PanelSession,
    async_get_sessions,
    async_manage,
    session_manages,
)

_LOGGER = logging.getLogger(__name__)

DATA_HA_CERTIFICATES: Final = "ha_certificates"
# How often the bundle is compared with what each connected panel holds. A
# renewal waits for a restart, which an owner starts by hand, so minutes are
# enough; the read is one loopback handshake and, with a configured file, one
# small file read in the executor.
CHECK_INTERVAL: Final = timedelta(minutes=10)
# A chain is a handful of certificates; anything bigger is not one. The panel
# refuses a setting over 16 KB.
MAX_BUNDLE_BYTES: Final = 16 * 1024
_LOOPBACK: Final = "127.0.0.1"
_LOOPBACK_TIMEOUT: Final = 5.0
_BEGIN: Final = "-----BEGIN CERTIFICATE-----"
_END: Final = "-----END CERTIFICATE-----"
_PEM_BLOCK = re.compile(rf"{_BEGIN}[A-Za-z0-9+/=\s]+?{_END}")
# Core's private HTTP settings store (2026.11). Looked up, never imported: the
# http component loads it at startup when Core has it, and an older or changed
# Core simply has no configured file to offer.
_HTTP_CONFIG_MODULE: Final = "homeassistant.components.http.config"


def _pem_blocks(text: str) -> list[str]:
    """The certificate blocks in PEM text, re-wrapped at 64 columns; never a key."""
    blocks = []
    for match in _PEM_BLOCK.finditer(text):
        b64 = "".join(match.group(0)[len(_BEGIN) : -len(_END)].split())
        lines = [b64[i : i + 64] for i in range(0, len(b64), 64)]
        blocks.append("\n".join([_BEGIN, *lines, _END]))
    return blocks


def bundle(*groups: list[str]) -> str | None:
    """One PEM bundle of distinct certificates in first-seen order, or None."""
    seen: list[str] = []
    for group in groups:
        for block in group:
            if block not in seen:
                seen.append(block)
    if not seen:
        return None
    text = "\n".join(seen) + "\n"
    return text if len(text.encode()) <= MAX_BUNDLE_BYTES else None


def certificate_names(pem: str, host: str) -> bool:
    """Whether a certificate's subject alternative names cover this host.

    Only the SAN counts, as on the panel: an IP address matches an IP entry
    exactly, a name matches a DNS entry, with a wildcard standing for one
    leftmost label. The common name is never consulted.
    """
    from cryptography import x509

    try:
        certificate = x509.load_pem_x509_certificate(pem.encode())
        names = certificate.extensions.get_extension_for_class(
            x509.SubjectAlternativeName
        ).value
    except ValueError, x509.ExtensionNotFound:
        return False
    try:
        address = ip_address(host)
    except ValueError:
        pass
    else:
        return address in names.get_values_for_type(x509.IPAddress)
    wanted = host.lower().rstrip(".")
    for name in names.get_values_for_type(x509.DNSName):
        name = name.lower().rstrip(".")
        if name == wanted:
            return True
        if name.startswith("*.") and "." in wanted:
            label, rest = wanted.split(".", 1)
            if label and rest == name[2:]:
                return True
    return False


async def _async_served_chain(hass: HomeAssistant) -> list[str]:
    """The chain Core presents on its own port, read over loopback; empty for HTTP."""
    api = hass.config.api
    if api is None or not api.use_ssl:
        return []
    # Reading, not trusting: this connection carries nothing and only reports
    # what Core presents. Validation happens on the panel, against this answer.
    # Core builds its no-verify contexts at import, so taking one blocks nothing.
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(
                _LOOPBACK, api.port, ssl=client_context_no_verify()
            ),
            _LOOPBACK_TIMEOUT,
        )
    except OSError, TimeoutError:
        _LOGGER.debug("Could not read the certificate Home Assistant serves")
        return []
    try:
        ssl_object = writer.get_extra_info("ssl_object")
        chain = ssl_object.get_unverified_chain() if ssl_object else None
        return _pem_blocks(
            "".join(ssl.DER_cert_to_PEM_cert(der) for der in chain or [])
        )
    finally:
        writer.close()
        with suppress(OSError):
            await writer.wait_closed()


def _configured_certificate_path(hass: HomeAssistant) -> str | None:
    """The certificate file Core's running HTTP settings name, if any.

    Read from the store Core has already loaded, in the slot it is running.
    It is a private Core API: anything unexpected means no configured file,
    and the loopback read alone still answers.
    """
    module = sys.modules.get(_HTTP_CONFIG_MODULE)
    if module is None:
        return None
    try:
        store = hass.data.get(module.DATA_STORE)
        if store is None:
            return None
        active = (
            store.pending if store.active_config_type == "pending" else store.stable
        )
        path = active.get("ssl_certificate") if isinstance(active, dict) else None
    except Exception:
        _LOGGER.debug("Could not read Home Assistant's HTTP settings", exc_info=True)
        return None
    return path if isinstance(path, str) and path else None


async def _async_configured_chain(hass: HomeAssistant) -> list[str]:
    """Certificates in the file Home Assistant's HTTP settings name, if any."""
    if (path := _configured_certificate_path(hass)) is None:
        return []

    def _read() -> str:
        with open(path, encoding="utf-8", errors="replace") as file:
            return file.read(4 * MAX_BUNDLE_BYTES)

    try:
        text = await hass.async_add_executor_job(_read)
    except OSError:
        _LOGGER.debug("Could not read the configured certificate %s", path)
        return []
    return _pem_blocks(text)


async def _async_read_bundle(hass: HomeAssistant) -> str | None:
    served = await _async_served_chain(hass)
    if not served:
        return None
    return bundle(served, await _async_configured_chain(hass))


def takes_certificates(session: PanelSession | None) -> bool:
    """Whether a session can be handed the certificate."""
    return (
        session is not None
        and FEATURE_HA_TRUSTED_CERTIFICATES in session.features
        and session_manages(session)
    )


class HaCertificates:
    """Delivers the certificate to every connected panel that takes it."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize with no entries attached, no timer and no read running."""
        self._hass = hass
        self._entries: set[str] = set()
        self._unsubscribe: CALLBACK_TYPE | None = None
        self._reading: asyncio.Task[str | None] | None = None

    async def async_bundle(self) -> str | None:
        """The bundle to deliver; callers at the same moment share one read.

        Nothing is kept once the read ends, so a failed or empty read is
        never remembered and a renewal is seen at the next call.
        """
        task = self._reading
        if task is None or task.done():
            task = self._reading = self._hass.async_create_task(
                _async_read_bundle(self._hass),
                f"{DOMAIN} certificate read",
                eager_start=False,
            )
        return await asyncio.shield(task)

    @callback
    def deliver(self, session: PanelSession | None) -> None:
        """Send a session the bundle unless it already holds it."""
        if (
            not takes_certificates(session)
            or session is None
            or session.ha_certificates_busy
            or session.ha_certificates_refused
        ):
            return
        session.ha_certificates_busy = True
        self._hass.async_create_background_task(
            self._async_deliver(session),
            f"{DOMAIN} certificate delivery {session.entry_id}",
        )

    async def _async_deliver(self, session: PanelSession) -> None:
        try:
            certificates = await self.async_bundle()
            if (
                certificates is None
                or certificates == session.ha_certificates_sent
                or async_get_sessions(self._hass).get(session.entry_id) is not session
            ):
                return
            try:
                await async_manage(
                    self._hass,
                    session,
                    MANAGE_SETTINGS,
                    settings={SETTING_HA_TRUSTED_CERTIFICATES: certificates},
                )
            except HomeAssistantError as err:
                if err.translation_key == ERR_PANEL_UNAVAILABLE:
                    # Unanswered, or the session ended: the next check or
                    # session tries again.
                    return
                if session.closed_at is None:
                    # Not offered again on this session; its next one tries.
                    session.ha_certificates_refused = True
                    _LOGGER.warning(
                        "%s: the panel did not take Home Assistant's certificate: %s",
                        session.entry_id,
                        err,
                    )
                return
            session.ha_certificates_sent = certificates
            _LOGGER.debug(
                "%s: delivered Home Assistant's certificate", session.entry_id
            )
        finally:
            session.ha_certificates_busy = False

    @callback
    def _check(self, _now: Any) -> None:
        sessions = async_get_sessions(self._hass)
        for entry_id in self._entries:
            self.deliver(sessions.get(entry_id))

    @callback
    def attach(self, entry_id: str) -> Callable[[], None]:
        """Follow one entry; the first attach starts the installation's timer."""
        if self._unsubscribe is None:
            self._unsubscribe = async_track_time_interval(
                self._hass,
                self._check,
                CHECK_INTERVAL,
                name=f"{DOMAIN} certificate check",
                cancel_on_shutdown=True,
            )
        self._entries.add(entry_id)

        @callback
        def detach() -> None:
            self._entries.discard(entry_id)
            if not self._entries and self._unsubscribe is not None:
                self._unsubscribe()
                self._unsubscribe = None

        return detach


@callback
def async_get_ha_certificates(hass: HomeAssistant) -> HaCertificates:
    """Return the installation's certificate delivery, creating it on first use."""
    domain_data: dict[str, Any] = hass.data.setdefault(DOMAIN, {})
    certificates: HaCertificates | None = domain_data.get(DATA_HA_CERTIFICATES)
    if certificates is None:
        certificates = domain_data[DATA_HA_CERTIFICATES] = HaCertificates(hass)
    return certificates


async def async_handover_address(
    hass: HomeAssistant, ha_url: str | None, panel_takes_certificates: bool
) -> tuple[str | None, str | None]:
    """The address and certificates to hand a panel being set up.

    A panel that does not take the certificate gets the address alone, as
    before. One that does gets the optional TLS site's address and authority
    when that site is listening. Otherwise it gets Core's bundle with an
    HTTPS address, and, when
    Core serves TLS with no internal URL set (so Core offers no local address
    at all), ``https://<local address>:<port>`` when the served certificate
    names that address: an address it cannot verify is worse than asking.
    """
    if not panel_takes_certificates:
        return ha_url, None
    if (listener := async_local_https(hass)) is not None:
        return listener.url, listener.certificate
    if ha_url is not None and not ha_url.startswith("https://"):
        return ha_url, None
    candidate: tuple[str, int] | None = None
    if ha_url is None:
        api = hass.config.api
        if (
            api is None
            or not api.use_ssl
            or hass.config.internal_url is not None
            or not api.local_ip
        ):
            return None, None
        candidate = (api.local_ip, api.port)
    certificates = await async_get_ha_certificates(hass).async_bundle()
    if candidate is None:
        return ha_url, certificates
    address, port = candidate
    if certificates is None or not certificate_names(
        _pem_blocks(certificates)[0], address
    ):
        return None, None
    host = f"[{address}]" if ":" in address else address
    return f"https://{host}:{port}", certificates
