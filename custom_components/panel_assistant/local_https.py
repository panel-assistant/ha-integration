"""An opt-in TLS site on Home Assistant's own HTTP application."""

from __future__ import annotations

import asyncio
import logging
import ssl
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from ipaddress import IPv4Address, IPv6Address
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Final

from aiohttp import web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from homeassistant.core import CALLBACK_TYPE, CoreState, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.file import WriteError

from .const import DOMAIN
from .core_http_bindings import core_panel_addresses, core_serving_server

_LOGGER = logging.getLogger(__name__)

CONF_LOCAL_HTTPS: Final = "local_https"
_DATA_LOCAL_HTTPS: Final = "local_https"
_DATA_LOCAL_HTTPS_STATE: Final = "local_https_state"
_STORE_KEY: Final = f"{DOMAIN}.local_https"
_SETTINGS_STORE_KEY: Final = f"{DOMAIN}.local_https_settings"
PORT: Final = 8124
_CA_LIFETIME: Final = timedelta(days=3650)
_LEAF_LIFETIME: Final = timedelta(days=90)
_ROTATE_BEFORE: Final = timedelta(days=14)
_CLOCK_TOLERANCE: Final = timedelta(hours=1)

ERROR_CORE_SSL: Final = "local_https_core_ssl"
ERROR_PORT_IN_USE: Final = "local_https_port_in_use"
ERROR_NO_ADDRESS: Final = "local_https_no_address"
ERROR_FAILED: Final = "local_https_failed"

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


@dataclass(slots=True)
class LocalHttps:
    """The active panel origin and the only trust material sent to panels."""

    url: str
    certificate: str


@dataclass(slots=True)
class _LocalHttpsState:
    """The integration-wide preference and live listener state."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    enabled: bool = False
    loaded: bool = False
    pending_start: bool = False
    site: web.TCPSite | None = None
    active: LocalHttps | None = None
    unsub_renew: CALLBACK_TYPE | None = None


def _state(hass: HomeAssistant) -> _LocalHttpsState:
    domain_data = hass.data.setdefault(DOMAIN, {})
    state = domain_data.get(_DATA_LOCAL_HTTPS_STATE)
    if not isinstance(state, _LocalHttpsState):
        state = domain_data[_DATA_LOCAL_HTTPS_STATE] = _LocalHttpsState()
    return state


def _settings_store(hass: HomeAssistant) -> Store[dict[str, Any]]:
    return Store(hass, 1, _SETTINGS_STORE_KEY, atomic_writes=True)


def _has_settings_artifact(path: Path) -> bool:
    """Return whether a settings file or a Core corrupt backup exists on disk."""
    if path.exists() or path.is_symlink():
        return True
    parent = path.parent
    return parent.is_dir() and any(parent.glob(f"{path.name}.corrupt.*"))


async def _async_save_enabled(store: Store[dict[str, Any]], enabled: bool) -> bool:
    """Persist the enabled choice and confirm by readback."""
    payload = {"enabled": enabled}
    with suppress(WriteError, OSError):
        await store.async_save(payload)
    try:
        return await store.async_load() == payload
    except HomeAssistantError, KeyError, OSError, TypeError, ValueError:
        return False


async def _async_load_locked(
    hass: HomeAssistant,
    state: _LocalHttpsState,
    *,
    yaml_enabled: bool | None = None,
) -> None:
    """Load the saved preference, importing an existing YAML choice once."""
    if state.loaded:
        return
    store = _settings_store(hass)
    try:
        had_artifact = await hass.async_add_executor_job(
            _has_settings_artifact, Path(store.path)
        )
        stored = await store.async_load()
    except (HomeAssistantError, KeyError, OSError, TypeError, ValueError) as err:
        _LOGGER.warning(
            "Could not read Panel Assistant local HTTPS setting; keeping it off: %s",
            err,
        )
        state.enabled = False
        return
    if stored is not None:
        if isinstance(stored, dict) and isinstance(stored.get("enabled"), bool):
            state.enabled = stored["enabled"]
        else:
            _LOGGER.warning(
                "Ignoring unreadable Panel Assistant local HTTPS setting;"
                " keeping it off"
            )
            state.enabled = False
        state.loaded = True
        return
    if had_artifact:
        _LOGGER.warning(
            "Panel Assistant local HTTPS setting was damaged or unreadable;"
            " keeping it off instead of re-importing YAML"
        )
        state.enabled = False
        state.loaded = True
        return
    if isinstance(yaml_enabled, bool):
        state.enabled = yaml_enabled
        state.loaded = True
        if await _async_save_enabled(store, yaml_enabled):
            _LOGGER.info(
                "Imported %s.%s=%s from YAML; manage Local HTTPS in Panel"
                " Assistant options and remove it from configuration.yaml",
                DOMAIN,
                CONF_LOCAL_HTTPS,
                yaml_enabled,
            )
        else:
            _LOGGER.warning(
                "Could not save imported %s.%s setting; keeping YAML value for"
                " this start",
                DOMAIN,
                CONF_LOCAL_HTTPS,
            )
        return
    state.enabled = False
    state.loaded = True


async def _async_start_when_ready(hass: HomeAssistant) -> None:
    """Start the listener once Core has started, if still enabled."""
    state = _state(hass)
    async with state.lock:
        state.pending_start = False
        if state.enabled:
            await _async_start_locked(hass, state)


async def _async_start_locked(
    hass: HomeAssistant, state: _LocalHttpsState, *, publish: bool = True
) -> str | None:
    """Add the site once Core's runner is ready, without changing its HTTP port."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    if _DATA_LOCAL_HTTPS in domain_data:
        return None
    if state.site is not None and state.active is not None:
        if publish:
            domain_data[_DATA_LOCAL_HTTPS] = state.active
        return None
    http = hass.http
    api = hass.config.api
    if api is not None and api.use_ssl:
        return ERROR_CORE_SSL
    if api is not None and api.port == PORT:
        return ERROR_PORT_IN_USE
    if http is None or api is None:
        return ERROR_FAILED
    runner = http.runner
    if runner is None or runner.server is None or core_serving_server(hass) is None:
        if hass.state in (CoreState.not_running, CoreState.starting):
            if not state.pending_start:
                state.pending_start = True
                async_at_started(hass, _async_start_when_ready)
            return None
        return ERROR_FAILED
    addresses = core_panel_addresses(hass)
    if not addresses:
        _LOGGER.warning(
            "Panel Assistant HTTPS has no private address "
            "within Home Assistant's HTTP bind scope"
        )
        return ERROR_NO_ADDRESS
    address = addresses[0]

    store: Store[dict[str, str]] = Store(
        hass, 1, _STORE_KEY, private=True, atomic_writes=True
    )
    try:
        authority = await store.async_load()
        if authority is None:
            authority = await hass.async_add_executor_job(_new_authority)
            # Core 2027.1 (#195133) raises a failed write that earlier Cores
            # logged; it may follow the rename, so the readback decides.
            with suppress(WriteError):
                await store.async_save(authority)
            # Do not offer an identity that will disappear when Core restarts.
            if await store.async_load() != authority:
                raise HomeAssistantError(
                    "Could not save the Panel Assistant HTTPS authority"
                )
        context, expires = await hass.async_add_executor_job(
            _issue_server_certificate, authority, address
        )
    except (HomeAssistantError, KeyError, OSError, TypeError, ValueError) as err:
        _LOGGER.error("Could not prepare Panel Assistant HTTPS: %s", err)
        return ERROR_FAILED

    if hass.http is not http or core_serving_server(hass) is None:
        return ERROR_FAILED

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
        return ERROR_PORT_IN_USE
    except BaseException:
        await site.stop()
        raise
    active = LocalHttps(site.name, authority["certificate"])
    state.site = site
    state.active = active
    if publish:
        domain_data[_DATA_LOCAL_HTTPS] = active

    async def async_renew(_now: datetime) -> None:
        nonlocal context, expires
        if state.site is not site or expires > dt_util.utcnow() + _ROTATE_BEFORE:
            return
        try:
            context, expires = await hass.async_add_executor_job(
                _issue_server_certificate, authority, address
            )
        except (OSError, ValueError) as err:
            _LOGGER.error(
                "Could not renew the Panel Assistant HTTPS certificate: %s", err
            )

    # The runner owns site shutdown on Core stop; turning the switch off stops
    # this site and cancels renewal directly.
    state.unsub_renew = async_track_time_interval(
        hass,
        async_renew,
        timedelta(days=1),
        name="Panel Assistant HTTPS renewal",
        cancel_on_shutdown=True,
    )
    return None


async def _async_stop_locked(hass: HomeAssistant, state: _LocalHttpsState) -> None:
    """Stop the TLS listener and its renewal timer without removing the CA."""
    if state.unsub_renew is not None:
        state.unsub_renew()
        state.unsub_renew = None
    state.active = None
    hass.data.get(DOMAIN, {}).pop(_DATA_LOCAL_HTTPS, None)
    if state.site is not None:
        site, state.site = state.site, None
        await site.stop()


async def async_setup_local_https_settings(
    hass: HomeAssistant, *, yaml_enabled: bool | None = None
) -> None:
    """Load the saved Local HTTPS setting, importing YAML once, and start if on."""
    state = _state(hass)
    async with state.lock:
        await _async_load_locked(hass, state, yaml_enabled=yaml_enabled)
        if state.enabled:
            await _async_start_locked(hass, state)


async def async_setup_local_https(hass: HomeAssistant) -> None:
    """Add the site once Core's runner is ready, without changing its HTTP port."""
    state = _state(hass)
    async with state.lock:
        state.enabled = True
        await _async_start_locked(hass, state)


async def async_local_https_enabled(hass: HomeAssistant) -> bool:
    """Return whether Local HTTPS is enabled in the integration's options."""
    state = _state(hass)
    async with state.lock:
        await _async_load_locked(hass, state)
        return state.enabled


async def async_set_local_https_enabled(
    hass: HomeAssistant, enabled: bool
) -> str | None:
    """Save the owner's choice and start or stop the listener immediately."""
    state = _state(hass)
    async with state.lock:
        await _async_load_locked(hass, state)
        store = _settings_store(hass)
        if enabled:
            was_listening = state.site is not None
            error = await _async_start_locked(hass, state, publish=was_listening)
            if error is not None:
                return error
            try:
                saved = await _async_save_enabled(store, True)
            except BaseException:
                if not was_listening:
                    await _async_stop_locked(hass, state)
                raise
            if not saved:
                if not was_listening:
                    await _async_stop_locked(hass, state)
                return ERROR_FAILED
            state.enabled = True
            state.loaded = True
            if state.active is not None:
                hass.data.setdefault(DOMAIN, {})[_DATA_LOCAL_HTTPS] = state.active
            return None
        if not await _async_save_enabled(store, False):
            return ERROR_FAILED
        state.enabled = False
        state.loaded = True
        await _async_stop_locked(hass, state)
        return None


@callback
def async_local_https(hass: HomeAssistant) -> LocalHttps | None:
    """Return the panel origin only once the site is listening."""
    active: LocalHttps | None = hass.data.get(DOMAIN, {}).get(_DATA_LOCAL_HTTPS)
    return active
