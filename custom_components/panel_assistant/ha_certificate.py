"""Hand each panel the certificate this Home Assistant serves (prototype).

A Home Assistant that serves HTTPS with its own certificate (self-signed, or
issued by a private CA) fails Android's platform validation, and a wall panel
must never skip validation. Panel Assistant already knows the answer the panel
lacks: it runs inside the Home Assistant that holds the certificate. So it
delivers the certificate to the panel, which trusts it for the bound Home
Assistant's host only and only when Android's own store does not.

What is delivered, and why it is authoritative:

* **The chain Core serves**, read over a loopback TLS connection to Core's own
  port. Loopback leaves no one in between, so this is the certificate the panel
  will be shown, whoever issued it.
* **The configured certificate file**, when Home Assistant's HTTP settings name
  one. It can carry the issuing CA, which keeps panels working across leaf
  renewals, and it shows a renewed certificate before Core restarts into it.

Only certificate blocks ever leave Home Assistant; private keys are dropped
when the file is read.

Renewal: the configured file is compared with what Core serves. When they
differ (a new certificate waits for the next restart), panels get both, so the
restart strands none of them. After the restart, entry setup delivers the new
chain again; a panel whose session cannot connect any more receives it over its
own address, which does not depend on Home Assistant's certificate.
"""

from __future__ import annotations

import asyncio
import logging
import re
import ssl
from pathlib import Path

from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

SETTING_KEY = "ha_trusted_certificates"
_PEM_BLOCK = re.compile(
    r"-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\s]+?-----END CERTIFICATE-----"
)
_LOOPBACK_TIMEOUT = 5.0
# A chain is a handful of certificates; anything bigger is not one.
MAX_BUNDLE_CHARS = 16 * 1024


def _pem_blocks(text: str) -> list[str]:
    """The certificate blocks in PEM text, re-wrapped at 64 columns; never a key."""
    blocks = []
    for match in _PEM_BLOCK.finditer(text):
        body = match.group(0)
        inner = body[
            len("-----BEGIN CERTIFICATE-----") : -len("-----END CERTIFICATE-----")
        ]
        b64 = "".join(inner.split())
        lines = [b64[i : i + 64] for i in range(0, len(b64), 64)]
        blocks.append(
            "-----BEGIN CERTIFICATE-----\n"
            + "\n".join(lines)
            + "\n-----END CERTIFICATE-----"
        )
    return blocks


def bundle(*groups: list[str]) -> str | None:
    """One PEM bundle of distinct certificates in first-seen order, or None."""
    seen: list[str] = []
    for group in groups:
        for block in group:
            if block not in seen:
                seen.append(block)
    text = "\n".join(seen)
    if not seen or len(text) > MAX_BUNDLE_CHARS:
        return None
    return text + "\n"


async def async_served_chain(hass: HomeAssistant) -> list[str]:
    """The chain Core presents on its own port, read over loopback; empty for HTTP."""
    api = hass.config.api
    if api is None or not api.use_ssl:
        return []
    context = ssl.SSLContext(
        ssl.PROTOCOL_TLS_CLIENT
    )  # no default CA load: nothing is trusted here
    # Reading, not trusting: this connection carries nothing and only reports
    # what Core presents. Validation happens on the panel, against this answer.
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection("127.0.0.1", api.port, ssl=context),
            _LOOPBACK_TIMEOUT,
        )
    except (OSError, TimeoutError, ssl.SSLError) as err:
        _LOGGER.debug("Could not read the certificate Home Assistant serves: %s", err)
        return []
    try:
        ssl_object = writer.get_extra_info("ssl_object")
        chain = ssl_object.get_unverified_chain() if ssl_object else None
        return [ssl.DER_cert_to_PEM_cert(der).strip() for der in chain or []]
    finally:
        writer.close()


async def async_configured_chain(hass: HomeAssistant) -> list[str]:
    """Certificates in the file Home Assistant's HTTP settings name, if any."""
    path = await _async_configured_certificate_path(hass)
    if path is None:
        return []

    def _read() -> str:
        return Path(path).read_text(encoding="utf-8", errors="replace")

    try:
        text = await hass.async_add_executor_job(_read)
    except OSError as err:
        _LOGGER.debug("Could not read the configured certificate %s: %s", path, err)
        return []
    return _pem_blocks(text)


async def _async_configured_certificate_path(hass: HomeAssistant) -> str | None:
    # Home Assistant keeps HTTP settings in its own store (stable/pending) since
    # 2026.11; read the slot Core is running. Private API, read defensively.
    try:
        from homeassistant.components.http.config import (
            async_get_and_load_store,
        )

        store = await async_get_and_load_store(hass)
        active = (
            store.pending
            if str(store.active_config_type).endswith("pending")
            else store.stable
        )
        return (active or {}).get("ssl_certificate")
    except Exception:
        return None


async def async_trusted_bundle(hass: HomeAssistant) -> tuple[str | None, bool]:
    """The PEM bundle to deliver, and whether a renewal is waiting for a restart."""
    served = await async_served_chain(hass)
    if not served:
        return None, False
    configured = await async_configured_chain(hass)
    renewal_waiting = bool(configured) and configured[0] != served[0]
    return bundle(served, configured), renewal_waiting


async def async_deliver_to_panel(hass: HomeAssistant, client) -> str:
    """Deliver the current bundle to one panel; the outcome is for logs and tests."""
    certificates, renewal_waiting = await async_trusted_bundle(hass)
    if certificates is None:
        return "not_https"
    try:
        await client.async_deliver_trusted_certificates(certificates)
    except Exception as err:
        _LOGGER.debug("Panel %s did not take the certificate: %s", client.address, err)
        return "refused"
    _LOGGER.info(
        "Delivered the Home Assistant certificate to %s%s",
        client.address,
        " (with the renewed one waiting for a restart)" if renewal_waiting else "",
    )
    return "delivered_with_renewal" if renewal_waiting else "delivered"


async def async_check_renewal(hass: HomeAssistant, clients) -> int:
    """Deliver both certificates while a renewed one waits for a restart."""
    certificates, renewal_waiting = await async_trusted_bundle(hass)
    if certificates is None or not renewal_waiting:
        return 0
    delivered = 0
    for client in clients:
        if await async_deliver_to_panel(hass, client) == "delivered_with_renewal":
            delivered += 1
    return delivered
