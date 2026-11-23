"""An opt-in TLS site on Home Assistant's own HTTP application."""

from __future__ import annotations

import logging
import ssl
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from ipaddress import IPv4Address, IPv6Address, ip_address
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Final

from aiohttp import web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

CONF_LOCAL_HTTPS: Final = "local_https"
_DATA_LOCAL_HTTPS: Final = "local_https"
_STORE_KEY: Final = f"{DOMAIN}.local_https"
PORT: Final = 8124
_CA_LIFETIME: Final = timedelta(days=3650)
_LEAF_LIFETIME: Final = timedelta(days=90)
_ROTATE_BEFORE: Final = timedelta(days=14)
_CLOCK_TOLERANCE: Final = timedelta(hours=1)

type Address = IPv4Address | IPv6Address


def _new_certificate(
    subject: x509.Name, public_key: ec.EllipticCurvePublicKey, now: datetime
) -> x509.CertificateBuilder:
    return (
        x509.CertificateBuilder()
        .subject_name(subject)
        .public_key(public_key)
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - _CLOCK_TOLERANCE)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(public_key), False)
    )


def _new_authority() -> dict[str, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, "Panel Assistant Local HTTPS CA")]
    )
    now = dt_util.utcnow()
    certificate = (
        _new_certificate(name, key.public_key(), now)
        .issuer_name(name)
        .not_valid_after(now + _CA_LIFETIME)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            True,
        )
        .sign(key, hashes.SHA256())
    )
    return {
        "certificate": certificate.public_bytes(serialization.Encoding.PEM).decode(
            "ascii"
        ),
        "key": key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode("ascii"),
    }


def _issue_server_certificate(
    authority: dict[str, str], address: Address
) -> tuple[ssl.SSLContext, datetime]:
    key = serialization.load_pem_private_key(authority["key"].encode("ascii"), None)
    issuer = x509.load_pem_x509_certificate(authority["certificate"].encode("ascii"))
    now = dt_util.utcnow()
    if (
        not isinstance(key, ec.EllipticCurvePrivateKey)
        or key.public_key() != issuer.public_key()
        or issuer.not_valid_after_utc <= now
    ):
        raise ValueError("Invalid Panel Assistant HTTPS authority")
    expires = min(now + _LEAF_LIFETIME, issuer.not_valid_after_utc)
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, str(address))])
    leaf = (
        _new_certificate(name, leaf_key.public_key(), now)
        .issuer_name(issuer.subject)
        .not_valid_after(expires)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), False
        )
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(address)]), False)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
        .sign(key, hashes.SHA256())
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    # OpenSSL needs paths. The credentials exist on disk only inside this
    # private temporary directory while OpenSSL loads them.
    with TemporaryDirectory(prefix=f"{DOMAIN}-https-") as directory:
        certificate_path = Path(directory) / "cert.pem"
        key_path = Path(directory) / "key.pem"
        certificate_path.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
        key_path.write_bytes(
            leaf_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        context.load_cert_chain(certificate_path, key_path)
    return context, expires


def _bind_address(address: str, server_hosts: list[str] | None) -> Address | None:
    """Use a private address on an interface where Core already accepts HTTP."""
    try:
        candidate = ip_address(address)
    except ValueError:
        return None
    if (
        not candidate.is_private
        or candidate.is_loopback
        or candidate.is_link_local
        or candidate.is_unspecified
        or candidate.is_multicast
        or "%" in address
    ):
        return None
    if server_hosts is not None:
        for host in server_hosts:
            # An explicit DNS bind can resolve differently from the detected
            # address. Only permit an address or wildcard of the same family.
            with suppress(ValueError):
                bound = ip_address(host)
                if bound == candidate or (
                    bound.version == candidate.version and bound.is_unspecified
                ):
                    return candidate
        return None
    return candidate


@dataclass(slots=True)
class LocalHttps:
    """The active panel origin and the only trust material sent to panels."""

    url: str
    certificate: str


async def async_setup_local_https(hass: HomeAssistant) -> None:
    """Add the site once Core's runner is ready, without changing its HTTP port."""
    http = hass.http
    api = hass.config.api
    if http is None or api is None or api.use_ssl or api.port == PORT:
        return
    if (address := _bind_address(api.local_ip, http.server_host)) is None:
        _LOGGER.warning(
            "Panel Assistant HTTPS has no private address "
            "within Home Assistant's HTTP bind scope"
        )
        return
    if (runner := http.runner) is None or runner.server is None:
        if hass.state in (CoreState.not_running, CoreState.starting):
            async_at_started(hass, async_setup_local_https)
        return

    domain_data = hass.data.setdefault(DOMAIN, {})
    if _DATA_LOCAL_HTTPS in domain_data:
        return
    store: Store[dict[str, str]] = Store(
        hass, 1, _STORE_KEY, private=True, atomic_writes=True
    )
    try:
        authority = await store.async_load()
        if authority is None:
            authority = await hass.async_add_executor_job(_new_authority)
            await store.async_save(authority)
            # Store logs write failures instead of raising them. Do not offer
            # an identity that will disappear as soon as Core restarts.
            if await store.async_load() != authority:
                raise HomeAssistantError(
                    "Could not save the Panel Assistant HTTPS authority"
                )
        context, expires = await hass.async_add_executor_job(
            _issue_server_certificate, authority, address
        )
    except (HomeAssistantError, KeyError, OSError, TypeError, ValueError) as err:
        _LOGGER.error("Could not prepare Panel Assistant HTTPS: %s", err)
        return

    def renew_context(
        socket: ssl.SSLSocket | ssl.SSLObject,
        _servername: str | None,
        _initial_context: ssl.SSLContext,
    ) -> None:
        # Called for every ClientHello, including clients connecting by IP.
        socket.context = context

    context.sni_callback = renew_context
    site = web.TCPSite(runner, str(address), PORT, ssl_context=context)
    try:
        await site.start()
    except OSError as err:
        # Aiohttp registered the site before attempting the bind.
        await site.stop()
        _LOGGER.error("Could not start Panel Assistant HTTPS on port %s: %s", PORT, err)
        return
    domain_data[_DATA_LOCAL_HTTPS] = LocalHttps(site.name, authority["certificate"])

    async def async_renew(_now: datetime) -> None:
        nonlocal context, expires
        if expires > dt_util.utcnow() + _ROTATE_BEFORE:
            return
        try:
            context, expires = await hass.async_add_executor_job(
                _issue_server_certificate, authority, address
            )
        except (OSError, ValueError) as err:
            _LOGGER.error(
                "Could not renew the Panel Assistant HTTPS certificate: %s", err
            )

    # The runner owns site shutdown. Renewals keep the same socket and root.
    async_track_time_interval(
        hass,
        async_renew,
        timedelta(days=1),
        name="Panel Assistant HTTPS renewal",
        cancel_on_shutdown=True,
    )


@callback
def async_local_https(hass: HomeAssistant) -> LocalHttps | None:
    """Return the panel origin only once the site is listening."""
    active: LocalHttps | None = hass.data.get(DOMAIN, {}).get(_DATA_LOCAL_HTTPS)
    return active
