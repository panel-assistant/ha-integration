"""What a panel that has not connected says about its Home Assistant account."""

from __future__ import annotations

import logging
import ssl
from collections.abc import Callable

from homeassistant.core import HomeAssistant
from yarl import URL

from .client import HaPaneldClient
from .client_errors import HaPaneldError
from .foreign_ha import async_other_ha_serves
from .ha_url import _connection_origin
from .status import PanelStatus

_LOGGER = logging.getLogger(__name__)

# What a panel that cannot reach Home Assistant gives as its reason, or gives
# no reason at all. Any other reason means Home Assistant answered it: a
# refused account or a refused hello is not a network fault.
_UNREACHED = {None, "transport_failure", "route_unavailable", "credential_unavailable"}
# Android 10 (API 29) was the first Android release with native platform TLS 1.3.
_FIRST_NATIVE_TLS_1_3_SDK = 29
_FIRST_NATIVE_TLS_1_3_RELEASE = 10
# An expired access token under TLS-1.3-only HA fails refresh with tls_other
# and surfaces as route_unavailable rather than transport_failure.
_TLS_1_3_REFUSALS = frozenset({None, "transport_failure", "route_unavailable"})
_RENDERER_NETWORK_FAULTS = frozenset({"dns", "refused", "unreachable", "timeout"})


def ha_requires_tls_1_3(hass: HomeAssistant) -> bool:
    """Return whether Home Assistant's own HTTPS server enforces TLS 1.3."""
    api = getattr(hass.config, "api", None)
    http = getattr(hass, "http", None)
    context = getattr(http, "context", None)
    if api is None or not getattr(api, "use_ssl", False) or context is None:
        return False
    minimum = getattr(context, "minimum_version", None)
    return (
        type(minimum) is not bool
        and isinstance(minimum, int)
        and minimum >= ssl.TLSVersion.TLSv1_3
    )


def _android_below_10(status: PanelStatus) -> bool:
    """Return whether the panel reports Android 8 or 9 (API < 29)."""
    sdk = status.webview.android_sdk if status.webview is not None else None
    if sdk is not None:
        return sdk < _FIRST_NATIVE_TLS_1_3_SDK
    hardware = status.panel_assistant_hardware
    release = hardware.get("android_release") if hardware is not None else None
    if not isinstance(release, str):
        return False
    major = release.strip().partition(".")[0]
    return major.isdigit() and 1 <= int(major) < _FIRST_NATIVE_TLS_1_3_RELEASE


def panel_needs_tls_1_3_update(
    hass: HomeAssistant, trying: str | None, status: PanelStatus | None
) -> bool:
    """Return whether an Android 8/9 panel needs an app update to speak TLS 1.3."""
    if (
        trying is None
        or URL(trying).scheme != "https"
        or status is None
        or status.certificate_untrusted
        or not ha_requires_tls_1_3(hass)
        or not _android_below_10(status)
    ):
        return False
    if status.transport_refusal not in _TLS_1_3_REFUSALS:
        return False
    renderer_fault = (
        status.renderer.get("fault") if status.renderer is not None else None
    )
    return renderer_fault not in _RENDERER_NETWORK_FAULTS


class SavedAccount:
    """The account one panel reports while it answers polls without a session."""

    def __init__(self, hass: HomeAssistant, connected: Callable[[], bool]) -> None:
        """Start with nothing asked; `connected` says the panel has since connected."""
        self._hass = hass
        self._connected = connected
        # Whether the panel has been asked at all, by a read that came back.
        self.read = False
        # The address the panel last said it holds an account for, or None.
        self.address: str | None = None
        # The Home Assistant address the panel is trying: it holds an account
        # and no other server answers there. None without an account.
        self.trying: str | None = None
        self._compared: str | None = None
        self._elsewhere = False

    async def async_read(
        self, client: HaPaneldClient, panel: str, status: PanelStatus | None
    ) -> bool:
        """Ask the panel; a read that fails keeps the last answer and never raises.

        Return whether the panel answered and still has not connected.
        """
        try:
            saved = await client.async_get_configured_ha_url()
        except HaPaneldError:
            self.read = True
            return False
        origin = _connection_origin(saved) if saved is not None else None
        if origin is not None and origin != self._compared:
            elsewhere = await async_other_ha_serves(self._hass, origin)
            self._compared, self._elsewhere = origin, elsewhere
        if self._connected():
            # The panel connected while it was being asked.
            return False
        self.address = origin
        refusal = status.transport_refusal if status is not None else None
        trying = (
            None
            if origin is None or self._elsewhere or refusal not in _UNREACHED
            else origin
        )
        # A panel refusing the certificate has its own Repair; the network
        # advice would send its owner to the wrong place.
        untrusted = status is not None and status.certificate_untrusted
        if trying is not None and trying != self.trying and not untrusted:
            if panel_needs_tls_1_3_update(self._hass, trying, status):
                _LOGGER.warning(
                    "%s is signed in on Android 8/9 and cannot connect to %s, "
                    "which requires TLS 1.3. Update the Panel Assistant app on "
                    "the panel",
                    panel,
                    trying,
                )
            else:
                url = URL(trying)
                _LOGGER.warning(
                    "%s is signed in but has not connected to Home Assistant: it is "
                    "trying %s. Allow the panel to reach %s on TCP port %s",
                    panel,
                    trying,
                    url.host,
                    url.port,
                )
        self.trying = trying
        self.read = True
        return True
