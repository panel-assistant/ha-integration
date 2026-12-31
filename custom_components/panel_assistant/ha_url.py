"""Home Assistant addresses for setup and authenticated connection recovery.

Native handshakes also advertise bounded local and external alternatives. The
panel checks this instance's public identity before sending credentials on an
alternate. The narrower setup handover policy below remains independent.

When this integration installs or adopts a panel it already knows where Home
Assistant is, so making the panel's owner type that address into the panel's
setup wizard asks a question with a known answer. This module picks the address
to hand over.

The choice is deliberately narrow, because the panel is on the other side of the
network from the party making it:

* **Internal only.** A panel is a device on the home network, so a local
  address is the only kind worth handing it.
* **Never the external URL.** ``allow_external=False``, and this is load
  bearing rather than tidy. Core's ``_get_internal_url`` refuses to synthesize
  an address from the detected local IP whenever TLS is terminated on Core
  itself, so on the common DuckDNS-plus-Let's-Encrypt setup — external URL set,
  internal left on automatic — ``get_url`` would fall straight through to the
  public WAN address. The panel's probe would then verify it, because Home
  Assistant really does answer there, and promote it with nothing shown to the
  operator. That panel would route its whole authenticated dashboard session
  out to the internet and back, and go dark whenever WAN or DNS did. It is
  strictly worse than asking, which is why nothing is handed over instead.
* **Never the cloud URL.** ``allow_cloud=False``, for the same reason one step
  further out: a Nabu Casa address routes a wall panel's dashboard through a
  remote relay to reach a server in the same building, and it stops working the
  moment the subscription does.
* **Never mDNS.** This reads Home Assistant's own configured or detected
  address, not anything discovered on the network. Discovery is what the panel
  already does for itself when nobody hands it anything.

Returning no address is therefore a normal, safe outcome, not a failure: the
panel is still told that Home Assistant set it up, and asks only for the address.

What this module cannot do is tell whether the address it picked is reachable
*from the panel*. ``get_url`` answers from Home Assistant's own network position,
and the common failure is invisible from here: with no internal URL configured,
Home Assistant synthesizes one from ``hass.config.api.local_ip``, which inside a
bridge-networked container is the container's address. It is correct, and it is
useless to a panel. That is why the panel verifies what it is handed and shows a
correction when it does not answer, rather than this module trying to guess.
"""

from __future__ import annotations

import logging
from contextlib import suppress
from ipaddress import ip_address

from aiohttp import web
from homeassistant.auth.models import User
from homeassistant.components import network
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import instance_id
from homeassistant.helpers.http import HomeAssistantView
from homeassistant.helpers.network import NoURLAvailableError, get_url
from yarl import URL

from .client import HaPaneldClient
from .client_errors import HaPaneldError
from .const import DOMAIN
from .ha_certificate import async_handover_address
from .local_https import async_local_https
from .transport_protocol import FEATURE_HA_TRUSTED_CERTIFICATES

_LOGGER = logging.getLogger(__name__)
DATA_INSTANCE_ID = "ha_instance_id"
# The panel probes every alternate at once, so the count does not lengthen the
# handover; this bounds the form and the panel's parallel probes. A host with a
# LAN, a container bridge and a VPN, each with IPv4 plus global and ULA IPv6,
# offers about ten. The panel's admission enforces the same number.
MAX_HANDOVER_ALTERNATES = 16


def async_panel_facing_url(hass: HomeAssistant) -> str | None:
    """Return the best Home Assistant address for a panel, or None if there is none.

    None is an ordinary outcome, not an error: an installation with no internal
    URL, no usable detected address and no external URL has nothing to hand over,
    and the panel then asks as it always did.
    """
    try:
        return get_url(
            hass,
            allow_internal=True,
            allow_external=False,
            allow_cloud=False,
            allow_ip=True,
            require_ssl=False,
            require_standard_port=False,
        )
    except NoURLAvailableError:
        return None


async def async_offer_ha_url(hass: HomeAssistant, client: HaPaneldClient) -> str:
    """Hand a panel Home Assistant's address, if this panel is one that wants it.

    Used by every path that installs or adopts a panel, so that "Home Assistant
    started this" means the same thing at each of them. It is best-effort by
    design: the handover saves the panel's owner a question, and nothing about an
    install or an adoption should fail because that convenience did not land.

    Two reasons to say nothing at all:

    * **The panel has finished setup.** There is no question left to save, and a
      configured panel's address is not ours to change.
    * **The panel does not advertise handover support.** Its config admission
      refuses an unknown key *and* does so atomically, so posting to an older
      panel would reject the whole request rather than ignore one field. The
      advertisement is the version gate; see ``PanelSetupState``.

    With no address to offer, the setup marker still goes on its own: the panel
    then skips the steps Home Assistant answers and asks only for the address.

    The returned outcome also tells the installers whether setup is complete,
    so they apply the profile's display sizing at setup only.

    Whether the address actually works is the panel's decision, not this one: it
    verifies what it is handed from its own network and shows a correction when
    it does not answer.
    """
    try:
        state = await client.async_get_setup_state()
    except HaPaneldError:
        _LOGGER.debug("Panel did not report its setup state; not handing over a URL")
        return "setup_state_unreadable"
    if state.complete:
        return "setup_complete"
    if not state.accepts_handover:
        return "handover_unsupported"
    ha_url, certificates = await async_handover_address(
        hass,
        async_panel_facing_url(hass),
        await _async_takes_certificates(hass, client),
    )
    # A certificate is for the selected HTTPS address. Do not offer panel
    # setup an HTTP alternate that can win its address probe.
    alternates = (
        async_panel_alternate_urls(hass, ha_url)
        if state.accepts_alternates and certificates is None
        else []
    )
    try:
        if certificates is None:
            await client.async_hand_over_ha_url(ha_url, alternates)
        else:
            await client.async_hand_over_ha_url(
                ha_url, alternates, certificates=certificates
            )
    except HaPaneldError:
        _LOGGER.debug("Panel did not accept the Home Assistant address %s", ha_url)
        return "handover_refused"
    return "handed_over" if ha_url is not None else "handed_over_without_url"


async def _async_takes_certificates(
    hass: HomeAssistant, client: HaPaneldClient
) -> bool:
    """Whether the panel states it takes Home Assistant's certificate.

    Asked only where the answer can matter: when Core serves TLS or the
    Panel Assistant HTTPS site is active. A panel that does not say,
    including one whose status cannot be read, gets the address alone; an
    older panel would refuse the whole handover for the unknown key.
    """
    api = hass.config.api
    if async_local_https(hass) is None and (api is None or not api.use_ssl):
        return False
    try:
        status = await client.async_get_status()
    except HaPaneldError:
        return False
    return FEATURE_HA_TRUSTED_CERTIFICATES in status.features


@callback
def async_panel_alternate_urls(
    hass: HomeAssistant, primary: str | None, *, private_only: bool = False
) -> list[str]:
    """Every other plain-HTTP address of this Home Assistant, for the panel to try.

    Home Assistant can only see its own side of the network: inside a container
    its detected address is the container's, and a ``.local`` name does not
    resolve on Android before 13 (measured on Android 8.1, where every Sonoff
    panel sits). The panel is the one party that can tell which address answers
    from where it sits, so it is handed all of them and tests each itself.

    Only the configured internal URL and each interface address are offered,
    in that order with the default interface first and IPv4 before IPv6. Never
    the external or cloud URL, for the reasons in this module's docstring, and
    nothing when Core terminates TLS, because an IP address fails the
    certificate's host check. Link-local and loopback addresses are dropped by
    the same origin filter the post-sign-in route list uses.

    A signed-in panel is told them again in every hello, with ``private_only``:
    its sign-in would travel to a public interface address over plain HTTP.
    """
    api = hass.config.api
    if api is None or api.use_ssl:
        return []
    candidates: list[str] = []
    if hass.config.internal_url:
        candidates.append(hass.config.internal_url)
    adapters = network.async_get_loaded_adapters(hass)
    ordered = sorted(adapters, key=lambda adapter: not adapter["default"])
    addresses = [entry["address"] for adapter in ordered for entry in adapter["ipv4"]]
    addresses += [entry["address"] for adapter in ordered for entry in adapter["ipv6"]]
    for raw in addresses:
        with suppress(ValueError):
            address = ip_address(str(raw).split("%")[0])
            if private_only and not address.is_private:
                continue
            candidates.append(
                str(URL.build(scheme="http", host=str(address), port=api.port))
            )
    result: list[str] = []
    seen = {_connection_origin(primary)} if primary else set()
    for value in candidates:
        origin = _connection_origin(value)
        if origin is not None and origin not in seen:
            seen.add(origin)
            result.append(origin)
    return result[:MAX_HANDOVER_ALTERNATES]


async def async_setup_connection_info(hass: HomeAssistant) -> None:
    """Load Core's durable identity before accepting any panel handshake."""
    own_id = await instance_id.async_get(hass)
    hass.data[DOMAIN][DATA_INSTANCE_ID] = own_id
    hass.http.register_view(InstanceView(own_id))


class InstanceView(HomeAssistantView):
    """Identify this server before a panel sends credentials to a learned route.

    This public identity check prevents accidental cross-instance fallback on a
    trusted LAN. It is not cryptographic authentication of an HTTP server.
    """

    url = "/api/panel_assistant/instance"
    name = "api:panel_assistant:instance"
    requires_auth = False

    def __init__(self, own_id: str) -> None:
        """Keep the same identity that the authenticated hello advertises."""
        self.own_id = own_id

    @callback
    def get(self, request: web.Request) -> web.Response:
        """Return only our identity, never an identity supplied by the caller."""
        return web.json_response(
            {"instance_id": self.own_id}, headers={"Cache-Control": "no-store"}
        )


def _connection_origin(value: str) -> str | None:
    """Admit bounded credential-free origins; discovery and redirects add none."""
    if len(value) > 2048 or any(ord(char) <= 32 or ord(char) == 127 for char in value):
        return None
    try:
        url = URL(value)
        host = url.host
        if (
            url.scheme not in {"http", "https"}
            or not host
            or url.user is not None
            or url.password is not None
            or URL(value, encoded=True).raw_path not in {"", "/"}
            or "?" in value
            or "#" in value
            or "%" in host
            or "\\" in value
            or url.port is None
            or not 0 < url.port <= 65535
            or host.lower().rstrip(".") == "localhost"
        ):
            return None
        try:
            address = ip_address(host)
        except ValueError:
            pass
        else:
            if (
                address.is_loopback
                or address.is_unspecified
                or address.is_multicast
                or address.is_link_local
            ):
                return None
        if url.is_default_port():
            url = url.with_port(None)
        return str(url.origin())
    except ValueError, UnicodeError:
        return None


def _cloud_instance_url(hass: HomeAssistant) -> str | None:
    """The Nabu Casa instance domain, which works whenever the cloud connects.

    From Core 2026.12 (#189471) ``get_url(require_cloud=True)`` returns a
    custom domain first; the instance domain still reaches Core when that
    domain's DNS or certificate fails. On older Cores both are the same URL.
    """
    if "cloud" not in hass.config.components:
        return None
    # Imported only once cloud has loaded: the cloud integration is optional.
    from homeassistant.components.cloud import (
        CloudNotAvailable,
        async_remote_ui_url,
    )

    try:
        return async_remote_ui_url(hass)
    except CloudNotAvailable:
        return None


def async_connection_urls(hass: HomeAssistant, user: User) -> list[str]:
    """Offer Core-owned routes the authenticated user is allowed to use.

    The configured panel URL remains the panel's preferred route. These hints
    grant no authority until its credential-free instance check succeeds.
    """
    candidates = [hass.config.internal_url]
    # Core's helper returns only one internal route. Keep its directly detected
    # address too, so a configured hostname can survive DNS failure. Never
    # invent a plaintext route or bypass certificate validation for TLS Core.
    if (api := hass.config.api) is not None and not api.use_ssl:
        candidates.append(
            str(URL.build(scheme="http", host=api.local_ip, port=api.port))
        )
    if not user.local_only:
        candidates.append(hass.config.external_url)
        with suppress(NoURLAvailableError, ValueError):
            candidates.append(get_url(hass, require_cloud=True))
        candidates.append(_cloud_instance_url(hass))
    result: list[str] = []
    for value in candidates:
        if (
            value is not None
            and (origin := _connection_origin(value)) is not None
            and origin not in result
        ):
            result.append(origin)
    return result[:4]
