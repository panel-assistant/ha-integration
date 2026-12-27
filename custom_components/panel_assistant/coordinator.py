"""Data coordinator for the ha-paneld integration."""

from __future__ import annotations

import asyncio
import logging
import socket
import ssl
from collections.abc import Awaitable, Callable, Collection
from datetime import datetime
from functools import partial
from time import monotonic
from typing import Any

from aiohttp import ClientSSLError
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import update_coordinator
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    TimestampDataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.util import dt as dt_util

from . import adb_protocol as adb
from . import local_adb
from .adb_credentials import AdbCredentialError
from .address import (
    ISSUE_PANEL_ADDRESS_UNREACHABLE,
    ISSUE_PANEL_ADDRESS_UNVERIFIED,
    MANAGED_DIRECT_ENDPOINT,
    async_delete_address_issue,
    async_probe_addresses,
    async_raise_address_issue,
    corroborated_listener,
    managed_endpoint,
    session_candidates,
)
from .app_identity import LAUNCH_COMPONENTS
from .client import (
    HaPaneldClient,
    PanelAddress,
    PanelHealth,
    normalize_address,
    parse_health_response,
)
from .client_errors import (
    CannotConnectError,
    HaPaneldError,
    InvalidResponseError,
    NoAnswerError,
    RequestRefusedError,
)
from .const import (
    CONF_DEVICE_SETUP,
    CONF_DEVICE_SETUP_OWED,
    DEFAULT_SCAN_INTERVAL,
    DEVICE_SETUP_ADOPT,
    DOMAIN,
    HEALTH_PATH,
    MAX_STATUS_RESPONSE_BYTES,
    NOT_SIGNED_IN_GRACE,
)
from .device_setup import (
    async_confirm_awaited_update,
    async_observe_completion,
    async_observe_home,
)
from .failure_issues import clear_unreachable_install_failure
from .failure_store import async_awaited_replacement_pending, async_setup_update_pending
from .feed_coordinator import DATA_STABLE_RELEASE, StableReleaseCoordinator
from .foreign_ha import async_retire_left_ha
from .ha_facts import async_get_ha_facts
from .identity import accept_health, reinstalled
from .identity_records import _panel_did, has_local_account_custody, is_installation
from .install_network import InstallNetworkError
from .issue_ids import panel_failure_issue_id
from .local_account_transport import panel_auth_matches
from .panel_names import panel_display_name
from .panel_operations import (
    claim_panel_operation,
    idle_panel_operation_revision,
    release_panel_operation,
)
from .panel_storage import StorageUsage, async_get_panel_storage
from .repairs_entity_hold import async_reconcile_entity_hold_issue
from .repairs_failure import (
    NOT_GIVEN,
    RendererNotGiven,
    async_clear_update_failure_if_installed,
)
from .repairs_floor import async_reconcile_floor_issue
from .repairs_offline import async_clear_offline, async_record_contact
from .repairs_permission import (
    async_reconcile_permission_issue,
    async_record_permission_reading,
)
from .repairs_proximity import async_reconcile_proximity_issue
from .repairs_root import async_reconcile_root_issue
from .repairs_storage import (
    async_reconcile_storage_issue,
    async_reconcile_storage_writes_issue,
)
from .repairs_upgrade import runs_old_app, speaks_this_protocol
from .repairs_webview import async_reconcile_webview_issue
from .runtime import PanelSnapshot, async_get_feed_coordinator
from .saved_account import SavedAccount
from .session_carrier import SessionCarrier
from .session_loss import SessionLossLog
from .shelly_overlay import (
    async_observe_shelly_overlay,
    async_reconcile_shelly_overlay_issue,
    has_shelly_launcher,
    shelly_overlay_observed,
    shelly_overlay_shown,
)
from .status import PanelStatus, parse_status_response, running_renderer
from .transport_binding import async_binding_request, binding_issue_id
from .transport_protocol import (
    ERR_PANEL_UNAVAILABLE,
    ERR_PANEL_USER_MISMATCH,
    MANAGE_SNAPSHOT,
)
from .transport_sessions import (
    SIGNAL_SIDEBAR,
    PanelSession,
    RestartNotice,
    async_get_sessions,
    async_manage,
    async_sidebar_changed,
    no_answer,
    session_available,
    session_manages,
    signal_session_changed,
)
from .update_policy import prereleases_allowed
from .vendor_recovery import VendorRecovery, async_session_observation
from .wire_values import canonical_peer

_LOGGER = logging.getLogger(__name__)

# Home Assistant 2026.12 logs an unreachable panel at info level rather than as
# an error; earlier versions have no such class and log a plain UpdateFailed.
_UNREACHABLE: type[UpdateFailed] = getattr(
    update_coordinator, "UpdateFailedUnreachable", UpdateFailed
)
# A bound installation reported the stored custom endpoint as its own listener.
# Refused senders are hints, not sessions. Repeated hellos replace only their
# own hint, and a bound account cannot grow an unreachable entry's memory forever.
_MAX_REFUSED_HELLOS = 16
# Retain at least one full recovery batch, including the last known session
# and up to sixteen refused hellos with sixteen advertised addresses each.
_MAX_REJECTED_ENDPOINTS = 320

# Without a management session the poll needs HTTP. Retry a different reported
# port at most hourly while the stored forwarded endpoint still answers.
_PORT_PROBE_INTERVAL = 3600.0
# Network ADB starts of a rooted panel's missing helper per panel boot: the
# first, and one retry five minutes later for a launch that failed once (the
# case the reboot bootstrap tests pin). A helper that still does not start
# waits for the next boot, install or update.
_RECOVERY_STARTS_PER_BOOT = 2


def _endpoint_key(endpoint: PanelAddress) -> PanelAddress:
    return PanelAddress(canonical_peer(endpoint.host) or endpoint.host, endpoint.port)


def _left_out(evidence: dict[PanelAddress, bool]) -> set[PanelAddress]:
    return {endpoint for endpoint, rejected in evidence.items() if rejected}


def _webview_done(status: PanelStatus) -> bool:
    """The panel reports no WebView install running or left to finish.

    A panel with no candidate (or none it can install) never reports `current`,
    so `current` alone would keep an interrupted update's Repair forever.
    """
    webview = status.webview
    return webview is not None and webview.settled


def _health_failure(error: HaPaneldError) -> str:
    """Classify an actual health response or connection failure for the sidebar."""
    if isinstance(error, InvalidResponseError | RequestRefusedError):
        return "invalid"
    cause = error.__cause__
    if isinstance(cause, TimeoutError):
        return "timeout"
    if isinstance(cause, ClientSSLError | ssl.SSLError):
        return "tls"
    os_error = getattr(cause, "os_error", cause)
    if isinstance(os_error, socket.gaierror):
        return "dns"
    if isinstance(os_error, ConnectionRefusedError):
        return "refused"
    return "failed"


class HaPaneldDataUpdateCoordinator(TimestampDataUpdateCoordinator[PanelSnapshot]):
    """Read the panel's health and status, over its session where it can.

    A panel whose session grants management answers on that session, so Home
    Assistant needs no route back to it. Any other panel is polled at its
    stored address over HTTP. `last_update_success` says the latest snapshot
    was read, by either carrier; `reachable` says the stored address answered
    when it was last asked, which is what the HTTP fallback and the ADB route
    need. It is unknown after the address changes over a managing session. The
    address is asked only after a session read fails or by a job that needs it.
    Whether the panel is available is `available`, which also counts the
    panel's own session, since a panel talking to Home Assistant is connected
    whatever the poll says. A failed poll while the
    panel is connected is repaired from the session where it can be, and
    reported where it cannot; it never takes the panel unavailable.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        client: HaPaneldClient,
        entry_id: str | None = None,
    ) -> None:
        """Initialize the coordinator."""
        entry = hass.config_entries.async_get_entry(entry_id) if entry_id else None
        super().__init__(
            hass,
            logger=_LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.title}" if entry is not None else DOMAIN,
            update_interval=DEFAULT_SCAN_INTERVAL,
        )
        self.client = client
        self._entry_id = entry_id
        self.identity_mismatch = False
        # A Panel Assistant-driven update restarts the app on purpose, so its
        # failed polls are not reported as errors.
        self.expected_restart = False
        self._recovery_retry_at = 0.0
        # The live session whose helper readiness was last read.
        self._recovery_session: PanelSession | None = None
        # Network ADB starts of a missing helper, by panel boot (the app's boot
        # id, None when the app cannot say).
        self._recovery_starts: dict[str | None, int] = {}
        # True until the first poll answers otherwise, as `last_update_success` starts.
        self._reachability: tuple[int, bool | None] = (self._address_revision, True)
        self._http_status_generation = 0
        self._health_poll_attempt: tuple[int, str | None, str, str] | None = None
        self._last_health_poll: tuple[str | None, datetime] | None = None
        self._health_recovery: tuple[int, str | None, list[dict[str, str]]] | None = (
            None
        )
        # Whether anything answered during the current refresh: the session,
        # the stored address or a recovery candidate, however badly. Only a
        # refresh in which nothing answered is unreachability.
        self._refresh_answered = False
        # Tells a reply that comes after its wait from one for this refresh.
        self._refresh_generation = 0
        self._endpoint_evidence_scope: tuple[int, str | None] | None = None
        # False after one unanswered read, True once the endpoint is rejected.
        self._rejected_endpoints: dict[PanelAddress, bool] = {}
        self._verified_http_peer: tuple[int, str, str] | None = None
        # Where the panel last said it was in an accepted session:
        # (remote, reported, listener port). Kept after the session ends, so a
        # panel that moved while disconnected is still looked for there.
        self._last_hello: tuple[str | None, tuple[str, ...], int | None] | None = None
        self._refused_hellos: dict[str, tuple[str | None, tuple[str, ...]]] = {}
        self._vendor_recovery = VendorRecovery(self)
        self._shelly_overlay_probe_key: tuple[str | None, str | None] | None = None
        self._shelly_overlay_task: asyncio.Task[str | None] | None = None
        self._port_probe: tuple[PanelSession, float] | None = None
        # Since setup, or since the panel's last session ended; None while
        # it is connected.
        self._no_session_since: datetime | None = dt_util.utcnow()
        self._saved_account = SavedAccount(hass, lambda: self._no_session_since is None)
        # Told of every poll without counting as a listener, which would
        # start polling a panel that has no entities.
        self._poll_observers: list[Callable[[], None]] = []

    @callback
    def async_update_listeners(self) -> None:
        """Tell the entities, then the sidebar, whose panel list reads this poll."""
        if (
            (sample := self.reported_storage_usage) is not None
            and (entry := self._entry()) is not None
            and (storage := async_get_panel_storage(self.hass)) is not None
        ):
            storage.async_observe(entry.entry_id, entry.unique_id, sample)
            # A poll can end after its entry was disabled and its Repairs withdrawn.
            if entry.disabled_by is None:
                async_reconcile_storage_issue(self.hass, entry, sample)
                history = storage.get(entry.entry_id, entry.unique_id)
                if history is not None:
                    async_reconcile_storage_writes_issue(self.hass, entry, history)
        super().async_update_listeners()
        if self._entry_id is not None:
            async_dispatcher_send(self.hass, SIGNAL_SIDEBAR, self._entry_id, None)
        for observer in list(self._poll_observers):
            observer()

    @callback
    def async_observe_polls(self, observer: Callable[[], None]) -> CALLBACK_TYPE:
        """Call ``observer`` after each poll; returns its removal."""
        self._poll_observers.append(observer)

        @callback
        def remove() -> None:
            if observer in self._poll_observers:
                self._poll_observers.remove(observer)

        return remove

    @property
    def connected(self) -> bool:
        """Return whether the panel holds an open session with Home Assistant."""
        return self._session() is not None

    @property
    def _address_revision(self) -> int:
        # Clients with a fixed endpoint have no address transitions.
        return getattr(self.client, "address_revision", 0)

    @property
    def reachable(self) -> bool | None:
        """Return the outbound proof for the current endpoint revision."""
        revision, proof = self._reachability
        return proof if revision == self._address_revision else None

    @reachable.setter
    def reachable(self, proof: bool | None) -> None:
        self._reachability = self._address_revision, proof
        if proof is not True:
            self._retire_http_status(self._http_status_carrier)

    @property
    def _http_status_carrier(self) -> tuple[int, int]:
        return self._address_revision, self._http_status_generation

    @callback
    def async_installation_changed(self) -> None:
        """Retire reports as soon as the entry accepts another installation."""
        self._http_status_generation += 1
        if (entry := self._entry()) is not None:
            async_clear_offline(self.hass, entry)
        self.async_update_listeners()

    @callback
    def async_withdraw_identity(self) -> None:
        """Retire HTTP status and controls while the identity is unresolved."""
        self.identity_mismatch = True
        self.client.health_peer = None
        self._http_status_generation += 1
        self.async_set_update_error(UpdateFailed("Panel identity changed"))

    def _retire_http_status(self, carrier: tuple[int, int]) -> None:
        if carrier != self._http_status_carrier:
            return
        self._http_status_generation += 1
        if (
            (snapshot := self.data) is not None
            and snapshot.status_carrier == carrier
            and snapshot.status is not None
            and snapshot.status.storage_usage is not None
        ):
            self.async_update_listeners()

    def rejected_endpoints(
        self, address: PanelAddress, did: str
    ) -> Collection[PanelAddress]:
        """Return the endpoints that settled reads reject for this panel and route.

        One that answered as another panel is rejected at once, one that did
        not answer only when its next read fails too.
        """
        if (
            self._rejected_endpoints
            and address == self.client.address
            and self._endpoint_evidence_scope == (self._address_revision, did)
        ):
            return _left_out(self._rejected_endpoints)
        return ()

    def _record_endpoint_results(
        self,
        entry: ConfigEntry,
        *,
        rejected: Collection[PanelAddress] = (),
        unanswered: Collection[PanelAddress] = (),
        accepted: Collection[PanelAddress] = (),
        notify: bool = True,
    ) -> None:
        scope = self._address_revision, entry.unique_id
        previous = (
            self._rejected_endpoints if self._endpoint_evidence_scope == scope else {}
        )
        if not previous and not rejected and not unanswered:
            return
        current = previous.copy()
        for endpoint in unanswered:
            key = _endpoint_key(endpoint)
            current.pop(key, None)
            current[key] = key in previous
        for endpoint in rejected:
            key = _endpoint_key(endpoint)
            current.pop(key, None)
            current[key] = True
        for endpoint in accepted:
            current.pop(_endpoint_key(endpoint), None)
        while len(current) > _MAX_REJECTED_ENDPOINTS:
            del current[next(iter(current))]
        self._endpoint_evidence_scope = scope
        self._rejected_endpoints = current
        if (
            notify
            and _left_out(current) != _left_out(previous)
            and (
                (session := async_get_sessions(self.hass).rendered(entry.entry_id))
                is not None
                and session.did == entry.unique_id
            )
        ):
            async_get_ha_facts(self.hass).refresh_all()

    def _move_endpoint(self, endpoint: PanelAddress, did: str | None) -> None:
        # The coordinator can own a route move without invalidating the exact
        # endpoint observations it just made for the same installation.
        keep_evidence = self._endpoint_evidence_scope == (self._address_revision, did)
        self.client.address = endpoint
        if keep_evidence:
            self._endpoint_evidence_scope = self._address_revision, did

    @property
    def available(self) -> bool:
        """Return whether the panel is reachable outbound or connected inbound.

        A panel reconnecting within the grace of its last synced session still
        counts as connected (``session_available``), so a reconnect never
        shows it unavailable.
        """
        return (
            self.reachable
            or self.connected
            or (
                self._entry_id is not None
                and session_available(self.hass, self._entry_id)
            )
        )

    @property
    def connection_evidence(self) -> dict[str, Any]:
        """Return bounded observations for the admin sidebar and support report."""
        entry = self._entry()
        did = entry.unique_id if entry is not None else None
        attempt = self._health_poll_attempt
        success = self._last_health_poll
        recovery = self._health_recovery
        scope = self._address_revision, did
        return {
            "live_session": self.connected,
            "last_success": (
                success[1].isoformat()
                if success is not None and success[0] == did
                else None
            ),
            "attempt": (
                {"address": attempt[2], "outcome": attempt[3]}
                if attempt is not None and attempt[:2] == scope
                else None
            ),
            **(
                {"recovery": recovery[2]}
                if recovery is not None and recovery[:2] == scope and recovery[2]
                else {}
            ),
        }

    def _record_health_poll(self, outcome: str) -> None:
        entry = self._entry()
        did = entry.unique_id if entry is not None else None
        self._health_poll_attempt = (
            self._address_revision,
            did,
            str(self.client.health_url),
            outcome,
        )
        self._health_recovery = None
        if outcome == "answered":
            self._last_health_poll = did, dt_util.utcnow()

    @property
    def reported_storage_usage(self) -> StorageUsage | None:
        """Return the latest storage report while its carrier is current."""
        if (
            self.last_update_success
            and not self.identity_mismatch
            and (entry := self._entry()) is not None
            and self.data is not None
            # The entry can adopt a replacement identity while the old poll
            # finishes. Its counters cannot become the new panel's baseline.
            and self.data.health.discovery_id == entry.unique_id
            and self.data.status is not None
        ):
            carrier = self.data.status_carrier
            if isinstance(carrier, tuple):
                current = (
                    carrier == self._http_status_carrier
                    and normalize_address(entry.data[CONF_ADDRESS])
                    == self.client.address
                )
            else:
                session = self._session()
                current = session is not None and session.token == carrier
            if current:
                return self.data.status.storage_usage
        return None

    @property
    def reports_device_setup_complete(self) -> bool:
        """Return completion evidence from this installation's current session."""
        if (
            not self.last_update_success
            or self.identity_mismatch
            or (entry := self._entry()) is None
            or not is_installation(entry)
            or (snapshot := self.data) is None
            or snapshot.status is None
            or not snapshot.status.device_setup_complete
            or (session := self._session()) is None
            or not session_manages(session)
            or session.token != snapshot.status_carrier
            or snapshot.setup_observation_revision is None
            or snapshot.setup_observation_revision
            != idle_panel_operation_revision(self.hass, entry.entry_id)
        ):
            return False
        health = snapshot.health
        return (
            health.installation_identity
            and health.discovery_id == entry.unique_id == session.did
            and health.setup_complete
            and health.home_pending_known
            and not health.home_pending
            and health.package == session.app_package
            and health.package in LAUNCH_COMPONENTS
        )

    @property
    def certificate_untrusted(self) -> bool:
        """Return whether a panel that has not connected refuses the certificate.

        The panel's own report, so it stands in for both the sign-in and the
        network advice: neither would fix it.
        """
        entry = self._entry()
        snapshot = self.data
        if (
            entry is None
            or snapshot is None
            or self.identity_mismatch
            or snapshot.health.discovery_id != entry.unique_id
            or snapshot.status_carrier != self._http_status_carrier
            or normalize_address(entry.data[CONF_ADDRESS]) != self.client.address
            or not self._awaiting_session()
        ):
            return False
        return snapshot.status is not None and snapshot.status.certificate_untrusted

    @property
    def not_signed_in(self) -> bool:
        """Return whether a panel that has not connected holds no account here."""
        return (
            self.unreached_ha_url is None
            and not self.certificate_untrusted
            and self._awaiting_session(True)
        )

    @property
    def unreached_ha_url(self) -> str | None:
        """Return the address a signed-in panel that never connected is trying."""
        if (
            self.certificate_untrusted
            or self.sign_in_refused
            or not self._awaiting_session(True)
        ):
            return None
        return self._saved_account.trying

    @property
    def sign_in_refused(self) -> bool:
        """Return whether Home Assistant refused the sign-in the panel holds now.

        The panel's own report. An open session can outlive it, so a connected
        panel can say so too: its dashboard then has no way to sign in.
        """
        return (
            self.data is not None
            and self.last_update_success
            and not self.identity_mismatch
            and self.data.health.sign_in_refused
            and (self.connected or self._awaiting_session(True))
        )

    def _awaiting_session(self, asked: bool = False) -> bool:
        """Return whether the panel answers polls but has not connected for a while.

        Every entity beyond the static ones, and the sidebar page, need the
        panel's session, so a panel that answers health without one is not
        online. An app too old to connect, or one waiting on a user binding,
        has its own Repair and is left to it.
        """
        since = self._no_session_since
        entry = self._entry()
        if (
            entry is None
            or since is None
            or self.connected
            or not self.reachable
            or self.data is None
            or (asked and not self._saved_account.read)
            or dt_util.utcnow() - since < NOT_SIGNED_IN_GRACE
        ):
            return False
        health = self.data.health
        return (
            speaks_this_protocol(health)
            and not runs_old_app(health)
            and not async_binding_request(self.hass, _panel_did(entry))
        )

    def _asks_for_new_account(self, snapshot: PanelSnapshot) -> bool:
        """Return whether the panel waits for its new account to be confirmed.

        Its own word that it was refused, and the open Repair that can help it.
        An account no administrator can confirm is refused without a Repair.
        """
        return (
            self._entry_id is not None
            and snapshot.status is not None
            and snapshot.status.transport_refusal == ERR_PANEL_USER_MISMATCH
            and (
                issue := ir.async_get(self.hass).async_get_issue(
                    DOMAIN, binding_issue_id(self._entry_id)
                )
            )
            is not None
            and issue.active
        )

    @property
    def restart_notice(self) -> RestartNotice | None:
        """Return the active, bounded restart announcement for this entry."""
        return (
            async_get_sessions(self.hass).restart_notice(self._entry_id)
            if self._entry_id is not None
            else None
        )

    @property
    def app_build(self) -> tuple[str, int] | None:
        """Return the app version and build number the open session declared."""
        session = self._session()
        if session is None:
            return None
        return session.app_version, session.app_version_code

    def _session(self) -> PanelSession | None:
        if self._entry_id is None:
            return None
        return async_get_sessions(self.hass).get(self._entry_id)

    def _panel_name(self) -> str:
        entry = self._entry()
        return panel_display_name(self.hass, entry) if entry else str(self._entry_id)

    def _entry(self) -> ConfigEntry | None:
        if self._entry_id is None:
            return None
        return self.hass.config_entries.async_get_entry(self._entry_id)

    def _still_serves(self, entry: ConfigEntry | None) -> bool:
        """Whether the entry a read began for was neither removed nor disabled."""
        return self._entry() is entry and (entry is None or entry.disabled_by is None)

    @callback
    def async_follow_session(self) -> Callable[[], None]:
        """Re-answer availability when the panel's session opens or closes.

        A new session can repair a failing or changed address, so ask for
        its snapshot at once when it can do either.
        """
        assert self._entry_id is not None
        entry_id = self._entry_id
        loss = SessionLossLog(
            self.hass, entry_id, self._panel_name, lambda: self.expected_restart
        )

        @callback
        def _remember() -> None:
            if (session := self._session()) is None:
                # A session that drops and returns is a recovered fault, logged
                # and never a Repair; one that stays away for the whole grace
                # is reported as a panel that has not connected.
                if self._no_session_since is None:
                    self._no_session_since = dt_util.utcnow()
                return
            self._no_session_since = None
            if (entry := self._entry()) is not None:
                async_record_contact(self.hass, entry, answered=True)
            self._last_hello = (
                session.remote,
                session.addresses,
                session.http_port,
            )
            self._refused_hellos.clear()

        @callback
        def _changed() -> None:
            _remember()
            loss.changed()
            self.async_update_listeners()
            self._vendor_recovery.changed()
            session = self._session()
            if session is None:
                # The address report says the panel is connected. A panel
                # switched off, or whose session simply ended, is unavailable,
                # which needs no Repair.
                async_delete_address_issue(self.hass, entry_id)
            if session is not None and (
                not self.reachable
                or (
                    session.http_port is not None
                    and session.http_port != self.client.address.port
                )
                or (
                    session_manages(session)
                    and self._session_endpoint(session) != self.client.address
                )
            ):
                # Send the hello reply before asking this session to manage.
                self.hass.async_create_task(
                    self.async_request_refresh(),
                    f"{DOMAIN} poll after the panel connected",
                    eager_start=False,
                )

        _remember()
        unsubscribe = async_dispatcher_connect(
            self.hass, signal_session_changed(self._entry_id), _changed
        )
        self._vendor_recovery.observe(self.data)
        # A Shelly update attempt that was watched before a restart.
        self._vendor_recovery.resume()

        def stop_following() -> None:
            loss.close()
            self._vendor_recovery.close()
            unsubscribe()

        return stop_following

    @callback
    def async_follow_refused_hello(
        self, did: str, remote: str | None, addresses: tuple[str, ...]
    ) -> None:
        """Remember where a panel refused a session is, and poll it there now.

        Its app is too old for a session, or it was reinstalled under an
        identity no entry holds yet, so the poll is all that reaches it, and a
        panel that moved has no other way to say where it went.
        """
        # An unknown sender may be a reinstall of any linked entry on this
        # account. Keep each sender until health or a session proves ownership.
        self._refused_hellos.pop(did, None)
        self._refused_hellos[did] = (remote, addresses)
        if len(self._refused_hellos) > _MAX_REFUSED_HELLOS:
            del self._refused_hellos[next(iter(self._refused_hellos))]
        if not self.reachable:
            self.hass.async_create_task(
                self.async_request_refresh(),
                f"{DOMAIN} poll after a refused hello",
            )

    def _known_direct_host(self, entry: ConfigEntry | None, did: str) -> str | None:
        direct = entry.data.get(MANAGED_DIRECT_ENDPOINT) if entry is not None else None
        if (
            isinstance(direct, dict)
            and direct.get("did") == did
            and direct.get(CONF_ADDRESS) == self.client.address.stored_value
            and isinstance(listener := direct.get("listener"), str)
        ):
            return canonical_peer(listener)
        return None

    def _session_endpoint(self, session: PanelSession) -> PanelAddress:
        return managed_endpoint(
            session,
            self.client.address,
            direct_host=self._known_direct_host(self._entry(), session.did),
            address_answered=self.reachable is True,
        )

    def _remember_http_peer(self, health: PanelHealth) -> None:
        # A response without a socket observation supplies no new peer facts.
        if (
            health.installation_identity
            and health.discovery_id is not None
            and (peer := health.http_peer) is not None
            and peer[0] == str(self.client.health_url)
            and (peer_ip := canonical_peer(peer[1])) is not None
        ):
            self._verified_http_peer = (
                self._address_revision,
                health.discovery_id,
                peer_ip,
            )
            entry = self._entry()
            known = self._known_direct_host(entry, health.discovery_id)
            if entry is not None and known is not None and known != peer_ip:
                # New accepted evidence can disprove an earlier direct route.
                data = dict(entry.data)
                del data[MANAGED_DIRECT_ENDPOINT]
                self.hass.config_entries.async_update_entry(entry, data=data)

    def _session_owns_address(
        self, entry: ConfigEntry, session: PanelSession | None
    ) -> bool:
        if not has_local_account_custody(entry):
            return True
        return (
            session is not None
            and session.did == entry.unique_id
            and panel_auth_matches(
                self.hass, entry, session.user_id, session.connection.refresh_token_id
            )
        )

    def _follow_managed_address(
        self, session: PanelSession, entry: ConfigEntry
    ) -> None:
        if not self._session_owns_address(entry, session):
            return
        address = self.client.address
        direct_host = self._known_direct_host(entry, session.did)
        endpoint = managed_endpoint(
            session,
            address,
            direct_host=direct_host,
            address_answered=self.reachable is True,
        )
        peer = self._verified_http_peer
        http_peer = (
            peer[2]
            if (
                endpoint.host == address.host
                and self.reachable is True
                and peer is not None
                and peer[:2] == (self._address_revision, session.did)
            )
            else None
        )
        listener = corroborated_listener(
            session,
            endpoint,
            direct_host if endpoint.host == address.host else None,
            http_peer,
        )
        moved = endpoint != address
        data = dict(entry.data)
        if listener is not None:
            data[MANAGED_DIRECT_ENDPOINT] = {
                "did": session.did,
                CONF_ADDRESS: endpoint.stored_value,
                "listener": listener,
            }
        elif moved or direct_host is None:
            data.pop(MANAGED_DIRECT_ENDPOINT, None)
        if moved:
            data[CONF_ADDRESS] = endpoint.stored_value
            # Config-entry listeners can run as soon as the address is committed.
            self._move_endpoint(endpoint, session.did)
            _LOGGER.info(
                "%s is now polled at its session-reported endpoint", entry.title
            )
        if data != entry.data:
            self.hass.config_entries.async_update_entry(entry, data=data)
        if moved:
            self.async_update_listeners()

    async def _async_update_data(self) -> PanelSnapshot:
        self._refresh_answered = False
        self._refresh_generation += 1
        try:
            return await self._async_read_panel()
        except UpdateFailed as err:
            # Core skips listeners on repeated failures. The sidebar still needs
            # the completed attempt and suppresses pushes for unchanged outcomes.
            if not self.last_update_success and self._entry_id is not None:
                async_dispatcher_send(self.hass, SIGNAL_SIDEBAR, self._entry_id, None)
            if (
                self._refresh_answered
                and _UNREACHABLE is not UpdateFailed
                and isinstance(err, _UNREACHABLE)
            ):
                # A fallback answered after the first read got nothing: the
                # panel or something at its address responded, so it is an error.
                # Every unreachable failure is health_update_failed.
                raise UpdateFailed(
                    translation_domain=DOMAIN, translation_key="health_update_failed"
                ) from err.__cause__
            raise

    def _answered_for(self, generation: int) -> Callable[[], None]:
        """Count any reply the session records, on time or late, as an answer.

        A replacement session or an HTTP fallback that then stays silent
        cannot turn this refresh into unreachability.
        """

        @callback
        def _answered() -> None:
            if self._refresh_generation == generation:
                self._refresh_answered = True

        return _answered

    def _heard(self, failure: BaseException | None = None) -> None:
        """Record that a read got some answer, unless it got none at all."""
        if not isinstance(failure, NoAnswerError) and not (
            failure is not None and no_answer(failure)
        ):
            self._refresh_answered = True

    async def _async_read_panel(self) -> PanelSnapshot:
        """Read the snapshot from the session that manages, else over HTTP."""
        session = self._session()
        while session_manages(session):
            assert session is not None
            # Noticing a changed pipeline needs no listener of its own: each
            # cycle compares the facts with those the session was last sent.
            async_get_ha_facts(self.hass).refresh(session)
            entry = self._entry()
            revision = self._address_revision
            stored_value = entry.data[CONF_ADDRESS] if entry is not None else None

            def probe_current(
                session: PanelSession = session,
                entry: ConfigEntry | None = entry,
                revision: int = revision,
                stored_value: str | None = stored_value,
            ) -> bool:
                return (
                    self._session() is session
                    and self._entry() is entry
                    and self._address_revision == revision
                    and (
                        entry is None
                        or (
                            entry.data[CONF_ADDRESS] == stored_value
                            and entry.unique_id == session.did
                        )
                    )
                )

            # A dead stored address is reported only once the session has
            # answered this same read: a panel losing power still holds its
            # session until the heartbeat notices, and is not "connected".
            withheld: list[tuple[str, str]] = []
            health: PanelHealth | BaseException | None = None
            snapshot: PanelSnapshot | BaseException
            session_unavailable = False
            try:
                snapshot = await self._async_read_session(session)
            except Exception as err:
                snapshot = err
                session_unavailable = (
                    isinstance(err, UpdateFailed)
                    and isinstance(err.__cause__, HomeAssistantError)
                    and err.__cause__.translation_key == ERR_PANEL_UNAVAILABLE
                )
                replacement = self._session()
                if replacement is not session:
                    if replacement is None and not session_unavailable:
                        raise
                    # A retired connection can't require an outbound fallback.
                    session = replacement
                    continue
                # Only a failed session read needs the outbound fallback.
                try:
                    health = await self._async_probe_address(session, withheld)
                except Exception as probe_err:
                    health = probe_err
                replacement = self._session()
                if replacement is not session:
                    session = replacement
                    continue
                if isinstance(health, PanelHealth) or probe_current():
                    self.reachable = isinstance(health, PanelHealth)
            else:
                replacement = self._session()
                if replacement is not session and session_manages(replacement):
                    session = replacement
                    continue
                # A working session needs no inbound route. A previous failure's
                # address Repair is no longer actionable while this route works.
                if entry is not None and probe_current():
                    if (
                        is_installation(entry)
                        and snapshot.health.installation_identity
                        and snapshot.health.discovery_id == session.did
                    ):
                        self._follow_managed_address(session, entry)
                    async_delete_address_issue(self.hass, entry.entry_id)
                    clear_unreachable_install_failure(self.hass, snapshot.health)
            if (
                isinstance(health, PanelHealth)
                and session_unavailable
                and probe_current()
                and (entry is None or accept_health(self.hass, entry, health))
            ):
                # A snapshot deadline also covers optional diagnostics. Keep the
                # health this same panel just answered, without another request.
                await self._async_clear_update_failure(
                    health, is_current=probe_current, observed_renderer=None
                )
                if probe_current():
                    clear_unreachable_install_failure(self.hass, health)
                    self.identity_mismatch = False
                    snapshot = PanelSnapshot(
                        health=health, status=None, status_error="unavailable"
                    )
                    self._accept_no_permissions(entry)
            if session_unavailable and not session_manages(self._session()):
                # If the panel disconnected during the outbound fallback, poll
                # it as we do a panel without management on the next path.
                session = self._session()
                break
            for outcome in (health, snapshot):
                if isinstance(outcome, BaseException):
                    raise outcome
            assert isinstance(snapshot, PanelSnapshot)
            if withheld and entry is not None and probe_current():
                self._report(entry, *withheld[-1])
            self._vendor_recovery.observe(snapshot)
            self._maybe_observe_shelly_overlay(snapshot)
            await self._async_keep_recovery(snapshot)
            return snapshot
        if (
            session is not None
            and session.http_port is not None
            and session.http_port != self.client.address.port
            and (
                self._port_probe is None
                or self._port_probe[0] is not session
                or monotonic() >= self._port_probe[1]
            )
        ):
            self._port_probe = (session, monotonic() + _PORT_PROBE_INTERVAL)
            # Only the stored address failing as well needs the owner.
            await self._async_recover_address(report=False)
        # Availability waits for health, while an existing storage report
        # stays current until the poll actually loses proof.
        self._reachability = self._address_revision, False
        snapshot = await self._async_poll_address()
        if self._no_session_since is not None and self._asks_for_new_account(snapshot):
            # Home Assistant answered it, and an administrator has its Repair.
            # The wait starts again, so a fault that follows is still reported.
            self._no_session_since = dt_util.utcnow()
        if self._awaiting_session() and (entry := self._entry()) is not None:
            answered = await self._saved_account.async_read(
                self.client, entry.title, snapshot.status
            )
            if answered:
                async_retire_left_ha(
                    self.hass, entry.entry_id, self._saved_account.address
                )
        self._vendor_recovery.observe(snapshot)
        self._maybe_observe_shelly_overlay(snapshot)
        await self._async_keep_recovery(snapshot)
        return snapshot

    def _maybe_observe_shelly_overlay(self, snapshot: PanelSnapshot) -> None:
        """Schedule one quiet read-only ADB check per session when state is unknown."""
        entry = self._entry()
        if (
            entry is None
            or not snapshot.health.setup_complete
            or not snapshot.health.discovery_id
            or snapshot.health.discovery_id != entry.unique_id
            or self.identity_mismatch
            or self.hass.is_stopping
        ):
            return
        async_reconcile_shelly_overlay_issue(self.hass, entry, snapshot=snapshot)
        if (
            not has_shelly_launcher(entry, snapshot=snapshot)
            or shelly_overlay_shown(entry)
            or CONF_DEVICE_SETUP_OWED in entry.data
            or shelly_overlay_observed(entry) is not None
        ):
            return
        session = self._session()
        key = (
            snapshot.health.discovery_id,
            None if session is None else session.token,
        )
        if self._shelly_overlay_probe_key == key or (
            self._shelly_overlay_task is not None
            and not self._shelly_overlay_task.done()
        ):
            return
        self._shelly_overlay_probe_key = key
        self._shelly_overlay_task = entry.async_create_background_task(
            self.hass,
            async_observe_shelly_overlay(self.hass, entry, snapshot=snapshot),
            f"{DOMAIN} check Shelly overlay on {entry.title}",
        )

    async def _async_keep_recovery(self, snapshot: PanelSnapshot) -> None:
        """Start a rooted panel's missing helper, at most twice per panel boot.

        Normally this reads ``adb.ready`` over the session once per session and
        uses no ADB: after a reboot the helper comes back from its boot
        registration and hosts the recovery lease, which the app re-arms over
        its own socket. Network ADB is used only when the helper did not come
        back (no working boot registration and no root the app can use), and
        then at most ``_RECOVERY_STARTS_PER_BOOT`` starts per panel boot, five
        minutes apart, by the boot id the app states over its session: the
        recovery exception. Installs and updates restart it too.
        Besides the Shelly recovery (vendor_recovery.py), the only ADB the poll
        can do. It never claims the device admin, never runs the vendor setup
        and never touches HOME or a grant: those run only inside an install, an
        update or a Repair the owner confirms (device_setup.py), and no on-panel
        approval is ever requested.
        """
        health = snapshot.health
        entry = self._entry()
        recorded = None if entry is None else entry.data.get(CONF_DEVICE_SETUP)
        if (
            entry is None
            or not health.setup_complete
            or not health.discovery_id
            or health.discovery_id != entry.unique_id
            or not self.available
            or self.identity_mismatch
            or self.hass.is_stopping
            # The start pins the panel by its last accepted read: none yet.
            or self.data is None
        ):
            return
        known_root = (
            isinstance(recorded, dict)
            and recorded.get("root") is True
            and recorded.get("did") == health.discovery_id
        )
        adopted = recorded == DEVICE_SETUP_ADOPT
        if not known_root and not adopted:
            return
        session = local_adb.session_for(self.hass, entry)
        if (
            session is None
            or session is self._recovery_session
            # su refused the ADB shell this session: asking again is refused
            # again. A Repair the owner starts still tries.
            or local_adb.su_refused(self.hass, entry)
            or monotonic() < self._recovery_retry_at
            or not claim_panel_operation(self.hass, entry.entry_id)
        ):
            return
        try:
            self._recovery_retry_at = monotonic() + 300
            state = await local_adb.async_recovery_state(self.hass, entry, session)
            status = (
                snapshot.status
                if snapshot.status is not None
                else (None if self.data is None else self.data.status)
            )
            adb_protected = state.managed or (
                status is not None and status.network_adb_managed is True
            )
            needs_upgrade = state.helper_needs_upgrade and not adb_protected
            missing_owner = (
                known_root and not state.ready and not state.helper_needs_upgrade
            )
            if not needs_upgrade and not missing_owner:
                if state.ready and not state.helper_needs_upgrade:
                    self._recovery_session = session
                return
            observed = await async_session_observation(self.hass, session)
            boot = None if observed is None else observed.boot
            starts = self._recovery_starts.get(boot, 0)
            if starts >= _RECOVERY_STARTS_PER_BOOT:
                self._recovery_session = session
                return
            self._recovery_starts[boot] = starts + 1
            if await local_adb.async_start_recovery(
                self.hass, entry, session, self.client.address, state.legacy
            ):
                self._recovery_session = session
        except (
            AdbCredentialError,
            InstallNetworkError,
            HaPaneldError,
            adb.InstallAdbError,
            adb._MalformedAdbResponse,
            adb._UnsafeAdbPacket,
            *adb._ADB_EXCEPTIONS,
            OSError,
            TimeoutError,
        ):
            _LOGGER.debug("ADB recovery could not be restarted on %s", entry.title)
        finally:
            release_panel_operation(self.hass, entry.entry_id)

    def _accept_no_permissions(self, entry: ConfigEntry | None) -> None:
        """An accepted snapshot without a status knows no grants, from now on."""
        if entry is not None:
            async_record_permission_reading(self.hass, entry, self, None)

    async def _async_read_session(self, session: PanelSession) -> PanelSnapshot:
        """Read health and status from the panel's own session."""
        entry = self._entry()
        setup_revision = (
            idle_panel_operation_revision(self.hass, entry.entry_id)
            if entry is not None and CONF_DEVICE_SETUP_OWED in entry.data
            else None
        )
        try:
            result = await async_manage(
                self.hass,
                session,
                MANAGE_SNAPSHOT,
                on_reply=self._answered_for(self._refresh_generation),
            )
            health_line, status_body = result["health"], result["status"]
            # The bounds HTTP applies before parsing; the health parser checks its own.
            if (
                not isinstance(health_line, str)
                or not isinstance(status_body, str)
                or len(status_body.encode()) > MAX_STATUS_RESPONSE_BYTES
            ):
                raise InvalidResponseError
            health = parse_health_response(health_line)
            status = parse_status_response(status_body)
        except (HomeAssistantError, HaPaneldError, KeyError) as err:
            # Only a request nothing answered is unreachability; a reply that
            # came back unusable is still an error.
            unanswered = no_answer(err)
            # The session's answer outlives it: a fallback after its
            # replacement must not turn this refresh into silence.
            self._heard(err)
            raise (_UNREACHABLE if unanswered else UpdateFailed)(
                translation_domain=DOMAIN, translation_key="health_update_failed"
            ) from err
        if entry is not None and not accept_health(self.hass, entry, health):
            self.identity_mismatch = True
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="health_update_failed"
            )
        self.identity_mismatch = False
        # The fingerprint debuted with approval-free backup on the session.
        # Once proved, a failed fingerprint read does not change the route.
        if (
            status.backup_fingerprint is not None
            and not session.backup_approval_free
            and self._session() is session
        ):
            session.backup_approval_free = True
            async_sidebar_changed(self.hass, "backups")
        if entry is not None:
            identity = entry.unique_id
            carrier = SessionCarrier(self.hass, entry.entry_id)
            await self._async_clear_update_failure(
                health,
                webview_completed=_webview_done(status),
                observed_renderer=running_renderer(status),
                read_home_proof=partial(
                    carrier.async_get_status, home_proof=True, session=session
                ),
                setup_revision=setup_revision,
                is_current=lambda: (
                    not self.identity_mismatch
                    and self._entry() is entry
                    and entry.unique_id == identity
                    and self._session() is session
                ),
            )
        # An entry removed or disabled during the awaits above has no owner left
        # to clear a Repair raised from this observation.
        if not self._still_serves(entry):
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="health_address_retired"
            )
        if entry is not None:
            async_reconcile_permission_issue(self.hass, entry, status, self)
            async_reconcile_proximity_issue(self.hass, entry, status)
            async_reconcile_entity_hold_issue(self.hass, entry, status)
            async_reconcile_root_issue(self.hass, entry, status)
            await async_reconcile_webview_issue(self.hass, entry, status)
            async_reconcile_floor_issue(self.hass, entry, status)
        if (
            entry is not None
            and setup_revision is not None
            and status.device_setup_complete
            and await async_setup_update_pending(self.hass, entry.entry_id, health)
        ):
            setup_revision = None
        return PanelSnapshot(
            health=health,
            status=status,
            status_error=None,
            status_carrier=session.token,
            setup_observation_revision=setup_revision,
        )

    async def async_verify_address(self) -> bool:
        """Prove the outbound address when a job needs it despite a session.

        The read is fenced against entry, address and session changes. Its
        failure does not raise an address Repair for a working session.
        """
        session = self._session()
        if session is None:
            self.reachable = False
            return False
        revision = self._address_revision
        health = await self._async_probe_address(session, [], poll=False)
        if self._session() is not session or (
            health is None and self._address_revision != revision
        ):
            return False
        self.reachable = isinstance(health, PanelHealth)
        return self.reachable

    async def _async_probe_address(
        self,
        session: PanelSession,
        withheld: list[tuple[str, str]],
        *,
        poll: bool = True,
    ) -> PanelHealth | None:
        """The health that proves the stored address answers as this panel.

        Only the HTTP fallback and the ADB route need it, and the address
        repair follows from it. The poll asks only after a session read fails;
        an answering session never needs this proof.
        """
        entry = self._entry()
        revision = self._address_revision
        stored_value = entry.data[CONF_ADDRESS] if entry is not None else None

        def retired() -> bool:
            # An address edit, a moved-panel adoption, a removed entry or a newer
            # session during the read leaves this answer no authority.
            return (
                self._entry() is not entry
                or self._address_revision != revision
                or (
                    entry is not None
                    and (
                        entry.data[CONF_ADDRESS] != stored_value
                        or entry.unique_id != session.did
                    )
                )
                or self._session() is not session
            )

        outcome = "identity"
        try:
            health: PanelHealth | None = await self.client.async_get_health()
        except HaPaneldError as err:
            health = None
            outcome = _health_failure(err)
            self._heard(err)
        else:
            self._heard()
        if retired():
            return None
        if health is None or health.discovery_id != session.did:
            if poll:
                self._record_health_poll(outcome)
            self.reachable = False
            # Recovery fences its own answer (entry, address and session) after
            # its I/O, and moves the address when it adopts one.
            health = await self._async_recover_address(
                stored_failure=outcome, withheld=withheld, record_poll=poll
            )
            if health is None:
                return None
        elif entry is not None:
            self._record_endpoint_results(entry, accepted=(self.client.address,))
        if poll:
            self._record_health_poll("answered")
        self._remember_http_peer(health)
        if self._entry_id is not None:
            async_delete_address_issue(self.hass, self._entry_id)
        self._refused_hellos.clear()
        return health

    async def _async_poll_address(self) -> PanelSnapshot:
        """Read health, then best-effort sanitized status, over HTTP.

        The carrier for a panel whose session does not manage. Delete it once
        every supported panel offers management.
        """
        entry = self._entry()
        setup_entry = entry
        setup_revision = (
            idle_panel_operation_revision(self.hass, entry.entry_id)
            if entry is not None and CONF_DEVICE_SETUP_OWED in entry.data
            else None
        )
        revision = self._address_revision
        stored_value = entry.data[CONF_ADDRESS] if entry is not None else None
        did = entry.unique_id if entry is not None else None

        def retired() -> bool:
            return (
                self._entry() is not entry
                or self._address_revision != revision
                or (
                    entry is not None
                    and (
                        entry.data[CONF_ADDRESS] != stored_value
                        or entry.unique_id != did
                    )
                )
            )

        try:
            health = await self.client.async_get_health()
        except HaPaneldError as err:
            recovered = None
            if not retired():
                outcome = _health_failure(err)
                self._record_health_poll(outcome)
                self.reachable = False
                recovered = await self._async_recover_address(
                    stored_failure=outcome, record_poll=True
                )
            if recovered is None:
                # An HTTP status or a dropped reply means something answered.
                unreachable = isinstance(err, NoAnswerError)
                if (
                    unreachable
                    and not self._refresh_answered
                    and not retired()
                    and entry is not None
                    and not self.connected
                ):
                    async_record_contact(self.hass, entry, answered=False)
                raise (_UNREACHABLE if unreachable else UpdateFailed)(
                    translation_domain=DOMAIN,
                    translation_key="health_update_failed",
                ) from err
            health = recovered
        else:
            # A moved-panel hello or an address edit can retire this request
            # while it is in flight. Its answer has no authority at the new address.
            if retired():
                self.client.health_peer = None
                raise UpdateFailed(
                    translation_domain=DOMAIN, translation_key="health_address_retired"
                )
        entry = self._entry()
        if entry is not None and not accept_health(self.hass, entry, health):
            self._record_health_poll("identity")
            self.identity_mismatch = True
            self.client.health_peer = None
            self._record_endpoint_results(entry, rejected=(self.client.address,))
            self.reachable = False
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="health_update_failed"
            )
        self._record_health_poll("answered")
        self.reachable = True
        if entry is not None:
            self._record_endpoint_results(entry, accepted=(self.client.address,))
        self._remember_http_peer(health)
        self.identity_mismatch = False
        self._refused_hellos.clear()
        status_carrier = self._http_status_carrier
        status_revision, _ = status_carrier
        status_client_address = self.client.address
        status_entry_address = entry.data[CONF_ADDRESS] if entry is not None else None
        status_identity = entry.unique_id if entry is not None else None

        def status_current() -> bool:
            return (
                self._still_serves(entry)
                and self._address_revision == status_revision
                and self.client.address == status_client_address
                and (
                    entry is None
                    or (
                        entry.data[CONF_ADDRESS] == status_entry_address
                        and entry.unique_id == status_identity
                    )
                )
            )

        def proof_current() -> bool:
            return (
                self.reachable is True
                and not self.identity_mismatch
                and status_current()
                and self._http_status_carrier == status_carrier
            )

        if self._entry_id is not None:
            await self._async_clear_update_failure(
                health, is_current=proof_current, observed_renderer=None
            )
            async_delete_address_issue(self.hass, self._entry_id)
            clear_unreachable_install_failure(self.hass, health)
            if not self.connected:
                sessions = async_get_sessions(self.hass)
                if health.restart is None:
                    sessions.clear_restart_notice(self._entry_id)
                else:
                    sessions.set_restart_notice(self._entry_id, *health.restart)

        try:
            status = await self.client.async_get_status()
        except CannotConnectError:
            self._retire_http_status(status_carrier)
            self._accept_no_permissions(entry)
            return PanelSnapshot(health=health, status=None, status_error="unavailable")
        except InvalidResponseError:
            self._retire_http_status(status_carrier)
            self._accept_no_permissions(entry)
            return PanelSnapshot(
                health=health, status=None, status_error="invalid_response"
            )
        # Removing, disabling, moving or re-identifying the entry retires the
        # observation.
        if not status_current():
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="health_address_retired"
            )
        await self._async_clear_update_failure(
            health,
            is_current=proof_current,
            webview_completed=_webview_done(status),
            observed_renderer=running_renderer(status),
            read_home_proof=partial(self.client.async_get_status, home_proof=True),
            setup_revision=setup_revision if entry is setup_entry else None,
        )
        if not status_current():
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="health_address_retired"
            )
        if self._http_status_carrier != status_carrier:
            self._accept_no_permissions(entry)
            return PanelSnapshot(health=health, status=None, status_error="unavailable")
        if entry is not None:
            async_reconcile_permission_issue(self.hass, entry, status, self)
            async_reconcile_proximity_issue(self.hass, entry, status)
            async_reconcile_entity_hold_issue(self.hass, entry, status)
            async_reconcile_root_issue(self.hass, entry, status)
            await async_reconcile_webview_issue(self.hass, entry, status)
            async_reconcile_floor_issue(self.hass, entry, status)
        return PanelSnapshot(
            health=health,
            status=status,
            status_error=None,
            status_carrier=status_carrier,
        )

    async def _async_refresh(
        self,
        log_failures: bool = True,
        raise_on_auth_failed: bool = False,
        scheduled: bool = False,
        raise_on_entry_error: bool = False,
    ) -> None:
        await super()._async_refresh(
            log_failures and not self.expected_restart,
            raise_on_auth_failed,
            scheduled,
            raise_on_entry_error,
        )

    @callback
    def _async_refresh_finished(self) -> None:
        """Reconcile owed setup when Core has accepted the new observation."""
        # Stamps when the cached health and status were read, for reports.
        super()._async_refresh_finished()
        entry = self._entry()
        if entry is None:
            return
        if CONF_DEVICE_SETUP_OWED in entry.data:
            async_observe_completion(self.hass, entry)
        if self.last_update_success:
            async_observe_home(self.hass, entry, self.data.health)

    async def _async_clear_update_failure(
        self,
        health: PanelHealth,
        *,
        is_current: Callable[[], bool] | None = None,
        webview_completed: bool = False,
        observed_renderer: str | RendererNotGiven | None = NOT_GIVEN,
        read_home_proof: Callable[[], Awaitable[PanelStatus]] | None = None,
        setup_revision: int | None = None,
    ) -> None:
        """Withdraw a failed-update repair once the panel runs the build it named.

        The current health observation supplies the running build number. Then
        an update whose Repair the owner cleared is confirmed the same way.
        """
        await self._async_withdraw_update_failure(
            health,
            is_current=is_current,
            webview_completed=webview_completed,
            observed_renderer=observed_renderer,
            read_home_proof=read_home_proof,
            setup_revision=setup_revision,
        )
        if (entry := self._entry()) is not None:
            await async_confirm_awaited_update(self.hass, entry, health, is_current)

    async def _async_withdraw_update_failure(
        self,
        health: PanelHealth,
        *,
        is_current: Callable[[], bool] | None = None,
        webview_completed: bool = False,
        observed_renderer: str | RendererNotGiven | None = NOT_GIVEN,
        read_home_proof: Callable[[], Awaitable[PanelStatus]] | None = None,
        setup_revision: int | None = None,
    ) -> None:
        if self._entry_id is None:
            return

        entry_id = self._entry_id
        issue_id = panel_failure_issue_id(f"update:{entry_id}")
        if ir.async_get(self.hass).async_get_issue(DOMAIN, issue_id) is None:
            # Clear error hides the report but keeps its unresolved APK receipt.
            # A current refresh for owed setup can still supply fresh HOME proof.
            if setup_revision is None or is_current is None or read_home_proof is None:
                return
            snapshot_is_current = is_current

            def setup_is_current() -> bool:
                return (
                    snapshot_is_current()
                    and (entry := self._entry()) is not None
                    and CONF_DEVICE_SETUP_OWED in entry.data
                    and setup_revision
                    == idle_panel_operation_revision(self.hass, entry_id)
                )

            # An exact build already satisfies the setup check. Only a
            # different build needs the additional signed successor proof,
            # unless that build's APK, sent after Clear error, still has to
            # prove it replaces the wait.
            if not setup_is_current() or not (
                await async_setup_update_pending(self.hass, entry_id, health)
                or await async_awaited_replacement_pending(self.hass, entry_id)
            ):
                return
            is_current = setup_is_current
        installed_code = health.version_code
        if is_current is not None and not is_current():
            return
        feed = async_get_feed_coordinator(self.hass)
        current = (
            feed.verified_newest(
                health.package,
                allow_prerelease=prereleases_allowed(),
            )
            if feed is not None and feed.last_update_success and feed.data is not None
            else None
        )
        current_code = current.version_code if current is not None else None
        verified_successor = current is not None and (
            current.version_name == health.version and current_code == installed_code
        )
        verified_stable_code = None
        if (
            read_home_proof is not None
            and installed_code is not None
            and health.package
        ):
            catalogue = self.hass.data.get(DOMAIN, {}).get(DATA_STABLE_RELEASE)
            if (
                isinstance(catalogue, StableReleaseCoordinator)
                and catalogue.last_update_success
            ):
                allow_prerelease = prereleases_allowed()
                newest = catalogue.artifact_for(
                    health.package, allow_prerelease=allow_prerelease
                )
                release = (
                    newest
                    if newest is not None and newest.version == health.version
                    else catalogue.artifact_for(
                        health.package,
                        allow_prerelease=allow_prerelease,
                        version=health.version,
                    )
                )
                if (
                    release is not None
                    and release.descriptor is not None
                    and release.descriptor.version_code == installed_code
                ):
                    verified_stable_code = installed_code
                    verified_successor |= release is newest
        await async_clear_update_failure_if_installed(
            self.hass,
            self._entry_id,
            health.version,
            installed_code,
            verified_current_code=current_code,
            is_current=is_current,
            webview_completed=webview_completed,
            observed_renderer=observed_renderer,
            installed_package=health.package,
            verified_successor=verified_successor,
            verified_stable_code=verified_stable_code,
            read_home_proof=read_home_proof,
        )

    async def async_recover_managed_hello(
        self,
        entry: ConfigEntry,
        did: str,
        remote: str | None,
        reported: tuple[str, ...],
        http_port: int | None,
        is_current: Callable[[], bool],
    ) -> bool:
        """Recheck a same-installation endpoint after proof of its exact grant."""
        stored = self.client.address
        revision = self._address_revision
        stored_value = entry.data[CONF_ADDRESS]
        session = self._session()
        candidates = (stored, *session_candidates(remote, stored, reported, http_port))
        answers = await async_probe_addresses(self.hass, candidates)
        if (
            not is_current()
            or self._entry() is not entry
            or self._session() is not session
            or self._address_revision != revision
            or entry.data[CONF_ADDRESS] != stored_value
        ):
            return False
        for candidate, health in zip(candidates, answers, strict=True):
            if (
                health is not None
                and health.installation_identity
                and health.discovery_id == did == entry.unique_id
                and accept_health(self.hass, entry, health)
            ):
                self._move_endpoint(candidate, did)
                self.hass.config_entries.async_update_entry(
                    entry, data={**entry.data, CONF_ADDRESS: candidate.stored_value}
                )
                self.identity_mismatch = False
                self.reachable = False
                return True
        return False

    async def _async_recover_address(
        self,
        *,
        stored_failure: str | None = None,
        report: bool = True,
        withheld: list[tuple[str, str]] | None = None,
        record_poll: bool = False,
    ) -> PanelHealth | None:
        """Try the address a connected panel is talking from, when it has one.

        A panel refused a session for its protocol, reinstalled under a new
        identity linked to this entry, or whose session has ended, still said
        where it is in its hello, and is tried there. Returns the health
        read at the adopted address, or nothing when there was neither, no
        other address to try, or the address did not answer as this panel.
        Only a session's last two are reported: without one the panel is
        unavailable, which the failed poll already says. A caller that passes
        ``withheld`` gets the report there instead, to raise once the session
        has proved itself live. If the caller just tried the stored endpoint,
        ``stored_failure`` is how that failed, recorded with the settled
        candidate results.
        """
        session = self._session()
        entry = self._entry()
        if entry is None:
            return None
        stored = self.client.address
        rejected = [stored] if stored_failure == "identity" else []
        unanswered = [stored] if stored_failure and not rejected else []
        if not is_installation(entry) or not self._session_owns_address(entry, session):
            self._record_endpoint_results(
                entry, rejected=rejected, unanswered=unanswered
            )
            return None
        if session is not None:
            hellos = [(session.remote, session.addresses, session.http_port)]
        else:
            hellos = ([self._last_hello] if self._last_hello is not None else []) + [
                (remote, addresses, None)
                for remote, addresses in self._refused_hellos.values()
            ]
        revision = self._address_revision
        stored_value = entry.data[CONF_ADDRESS]
        did = entry.unique_id
        candidates = tuple(
            dict.fromkeys(
                candidate
                for remote, reported, http_port in hellos
                for candidate in session_candidates(remote, stored, reported, http_port)
            )
        )
        if not candidates:
            self._record_endpoint_results(
                entry, rejected=rejected, unanswered=unanswered
            )
            if session is not None and report:
                self._report_or_withhold(
                    entry,
                    ISSUE_PANEL_ADDRESS_UNREACHABLE,
                    session.remote or stored.host,
                    withheld,
                )
            return None
        failures: dict[PanelAddress, HaPaneldError] = {}
        answers = await async_probe_addresses(self.hass, candidates, failures=failures)
        for answer in answers:
            if answer is not None:
                self._heard()
        for failure in failures.values():
            self._heard(failure)
        # A superseded session, identity or address cannot publish evidence or
        # move an endpoint after I/O.
        if (
            self._session() is not session
            or self._entry() is not entry
            or self._address_revision != revision
            or entry.data[CONF_ADDRESS] != stored_value
            or entry.unique_id != did
            or not is_installation(entry)
            or (session is not None and did != session.did)
            or not self._session_owns_address(entry, session)
        ):
            return None

        accepted: list[PanelAddress] = []
        chosen: tuple[PanelAddress, PanelHealth] | None = None
        for candidate, health in zip(candidates, answers, strict=True):
            same_panel = health is not None and health.discovery_id == did
            if health is None:
                unanswered.append(candidate)
            else:
                (accepted if same_panel else rejected).append(candidate)
            if (
                chosen is None
                and health is not None
                and (same_panel or reinstalled(self.hass, entry, health))
            ):
                chosen = candidate, health
        if chosen is not None or stored_failure is None:
            # The next refresh does not read these again: the panel is polled
            # at the endpoint just adopted, or this was the hourly port probe.
            # Their one failure settles them.
            rejected += unanswered
            unanswered = []

        if chosen is None:
            if record_poll:
                self._health_recovery = (
                    revision,
                    did,
                    [
                        {
                            "address": str(candidate.base_url.with_path(HEALTH_PATH)),
                            "outcome": (
                                _health_failure(failures[candidate])
                                if candidate in failures
                                else "identity"
                                if health is not None
                                else "failed"
                            ),
                        }
                        for candidate, health in zip(
                            candidates[:8], answers[:8], strict=True
                        )
                    ],
                )
            self._record_endpoint_results(
                entry, rejected=rejected, unanswered=unanswered, accepted=accepted
            )
            if session is not None and report:
                self._report_or_withhold(
                    entry,
                    ISSUE_PANEL_ADDRESS_UNVERIFIED,
                    candidates[0].host,
                    withheld,
                )
            return None
        candidate, health = chosen
        # Align the client and record the batch before the address change is
        # published. A reinstall can be adopted but does not prove the old DID.
        self._move_endpoint(candidate, did)
        self._record_endpoint_results(
            entry, rejected=rejected, accepted=accepted, notify=False
        )
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_ADDRESS: candidate.stored_value}
        )
        # Retire the old route's status while the replacement status is pending.
        self.async_update_listeners()
        _LOGGER.info(
            "%s is now polled at its verified session-reported endpoint",
            entry.title,
        )
        return health

    @callback
    def _report_or_withhold(
        self,
        entry: ConfigEntry,
        issue: str,
        session_address: str,
        withheld: list[tuple[str, str]] | None,
    ) -> None:
        if withheld is None:
            self._report(entry, issue, session_address)
        else:
            withheld.append((issue, session_address))

    @callback
    def _report(self, entry: ConfigEntry, issue: str, session_address: str) -> None:
        if session_manages(self._session()):
            # A session that began during the failed read is a working route.
            return
        async_raise_address_issue(
            self.hass,
            entry.entry_id,
            issue,
            panel=panel_display_name(self.hass, entry),
            address=self.client.address.stored_value,
            session_address=session_address,
        )


class PanelCoordinatorEntity(CoordinatorEntity[HaPaneldDataUpdateCoordinator]):
    """An entity of the panel's device, available while the panel is."""

    @property
    def available(self) -> bool:
        """Available while the panel answers polls or holds a session."""
        return self.coordinator.available
