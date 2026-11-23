"""Per-binding signing credentials for the paired direct HTTP fallback."""

from __future__ import annotations

import re
from contextlib import suppress

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback

from .const import CONF_REST_API_FALLBACK, CONF_SESSION_WRITES, CONF_TRANSPORT_USER_ID

REST_CHALLENGE_FIELD = "rest_api_challenge"
HEX_32_BYTES = re.compile(r"[a-f0-9]{64}")


def paired_session_required(entry: ConfigEntry | None) -> bool:
    """A panel that negotiated native management keeps using it across disconnects."""
    return (
        entry is None
        or entry.data.get(CONF_SESSION_WRITES) is True
        or CONF_REST_API_FALLBACK in entry.data
    )


def fallback_credentials(entry: ConfigEntry) -> tuple[str, str] | None:
    """Return the current panel identity and private scalar, when paired."""
    record = entry.data.get(CONF_REST_API_FALLBACK)
    did = entry.unique_id
    user_id = entry.data.get(CONF_TRANSPORT_USER_ID)
    if (
        not isinstance(record, dict)
        or not isinstance(did, str)
        or not isinstance(user_id, str)
        or record.get("did") != did
        or record.get("user_id") != user_id
    ):
        return None
    private = record.get("private_key")
    if not isinstance(private, str) or HEX_32_BYTES.fullmatch(private) is None:
        return None
    return did, private


def current_fallback_credentials(
    hass: HomeAssistant, entry: ConfigEntry | None
) -> tuple[str, str] | None:
    """Return credentials from an entry still in the registry."""
    if (
        entry is not None
        and hass.config_entries.async_get_entry(entry.entry_id) is entry
    ):
        return fallback_credentials(entry)
    return None


def _signing_key(private: str) -> ec.EllipticCurvePrivateKey:
    """Read a P-256 private scalar from the config entry."""
    return ec.derive_private_key(int(private, 16), ec.SECP256R1())


@callback
def async_fallback_public_key(
    hass: HomeAssistant, entry: ConfigEntry, user_id: str
) -> str:
    """Keep a key per authenticated binding and send only its public half."""
    credentials = fallback_credentials(entry)
    key = None
    if credentials is not None:
        with suppress(ValueError):
            key = _signing_key(credentials[1])
    if key is None:
        key = ec.generate_private_key(ec.SECP256R1())
        record = {
            "did": entry.unique_id,
            "user_id": user_id,
            "private_key": f"{key.private_numbers().private_value:064x}",
        }
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_REST_API_FALLBACK: record}
        )
    return (
        key.public_key()
        .public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .hex()
    )


def signed_headers(
    private: str, challenge: str, method: str, target: str
) -> dict[str, str]:
    """Sign one challenge from the paired panel for the exact operation."""
    message = f"rest-api-v1\n{challenge}\n{method}\n{target}".encode()
    signature = _signing_key(private).sign(message, ec.ECDSA(hashes.SHA256()))
    return {
        "X-Panel-REST-Challenge": challenge,
        "X-Panel-REST-Proof": signature.hex(),
    }
