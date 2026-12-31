"""The live panel sessions and the commands sent on them.

One accepted ``hello`` (see ``transport.py``) opens a session; the table here
keeps at most one per config entry, announces each change, and ends a session
with the reason the panel is told. A command or management request is sent on
a session once and waited for until its outcome (``async_send_command``,
``async_manage``); a session that ends fails every command still waiting.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.messages import event_message
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from .app_identity import PACKAGE_ID
from .const import DOMAIN
from .panel_operations import restart_app_blocked
from .transport_protocol import (
    CAPABILITY_COMMANDS,
    CAPABILITY_MANAGEMENT,
    CAPABILITY_UI_BUNDLE,
    COMMAND_DEADLINE_MS,
    COMMAND_TIMEOUT,
    ERR_APPROVAL_PENDING,
    ERR_NOT_COMMANDABLE,
    ERR_PANEL_UNAVAILABLE,
    MANAGE_SNAPSHOT,
    MANAGE_TIMEOUT,
    MAX_COMMAND_DEADLINE_MS,
    MAX_LATE_COMMANDS,
    MAX_RECENT_OUTCOMES,
    OUTCOME_APPLIED,
    OUTCOMES_WITH_CODE,
    REASON_SUPERSEDED,
    STATE_KNOWN,
)
from .voice_stream import async_get_voice_stream

if TYPE_CHECKING:
    from .bluetooth_proxy import PanelConnections
    from .broadcast import PanelStart
    from .voice import VoiceConfiguration

# Logged under the transport's own name, which predates this module.
_LOGGER = logging.getLogger(f"{__package__}.transport")

DATA_TRANSPORT: Final = "transport"


# A session the panel's connection ended, rather than Home Assistant.
REASON_CONNECTION_CLOSED: Final = "connection_closed"

# How long a panel's session may stay ended before the panel is treated as
# gone: the app's reconnect backoff ceiling
# (`PanelAssistantTransportOwner.backoffMaxMs`), by which time a panel whose
# path works has reconnected. Until then its entities keep showing the last
# synced session, and only then is the loss logged (session_loss.py).
SESSION_LOST_GRACE: Final = timedelta(seconds=60)


# The commands that take the panel off its dashboard, which kiosk lock refuses.
LEAVES_DASHBOARD: Final = ("android_settings", "launcher", "recents")


def signal_session_changed(entry_id: str) -> str:
    """Return the dispatcher signal fired when an entry's session changes."""
    return f"{DOMAIN}_transport_session_{entry_id}"


# Fired, for any entry, with what the Panel Assistant sidebar shows changing:
# (entry_id or None, topic). Topic SIDEBAR_SESSION means the entry's session
# opened, closed or announced a restart; other topics are named by their
# senders (sidebar_updates.py).
SIGNAL_SIDEBAR: Final = f"{DOMAIN}_sidebar"
SIDEBAR_SESSION: Final = "session"
SIDEBAR_CATALOG: Final = "catalog"
# What a sidebar tab shows that changes outside the panel list: the fleet log
# policy, the known-panel search switch, the profile library, the kept panel
# backups, the fleet gesture map, the voice settings, the built-in renderer
# settings and the System settings.
SIDEBAR_TOPICS: Final = frozenset(
    {
        "logs",
        "search",
        "profiles",
        "backups",
        "gestures",
        "voice",
        "renderer",
        "system",
        "bluetooth",
        "assist",
        "behaviour",
    }
)


@callback
def async_sidebar_changed(hass: HomeAssistant, topic: str) -> None:
    """Tell every open sidebar that what one of its tabs shows has changed."""
    assert topic in SIDEBAR_TOPICS
    async_dispatcher_send(hass, SIGNAL_SIDEBAR, None, topic)


# Requests that only read a panel's profile catalogue. Any other profiles
# request, and a restore, may change it (the app's ProfileRoutes and
# ManagedProfileOperations); an unknown one is counted as a change, which
# costs the sidebar one read of that panel, never a stale view.
PROFILE_READS: Final = frozenset(
    {
        "profiles",
        "profiles.managed_status",
        "profiles.revision",
        "profiles.report",
        "profiles.schema",
        "profiles.drivers",
        "profiles.template",
        "profiles.device_draft",
        "profiles.preview",
        "profiles.validate",
        "profiles.compare",
        "profiles.probe",
    }
)


def writes_catalog(op: Any) -> bool:
    """Return whether a management request may change the panel's profile catalogue."""
    return isinstance(op, str) and (
        op == "restore" or (op.startswith("profiles.") and op not in PROFILE_READS)
    )


def signal_observations(entry_id: str) -> str:
    """Return the signal fired with the channels a report changed."""
    return f"{DOMAIN}_transport_observations_{entry_id}"


def signal_gesture(entry_id: str) -> str:
    """Signal a counted gesture with its resolved action and session user ID."""
    return f"{DOMAIN}_gesture_{entry_id}"


def signal_event(entry_id: str) -> str:
    """Return the signal fired with a channel and event type, once per event."""
    return f"{DOMAIN}_transport_event_{entry_id}"


def signal_native_removed(entry_id: str) -> str:
    """Return the signal fired with the unique IDs of removed native entities."""
    return f"{DOMAIN}_transport_native_removed_{entry_id}"


# ---------------------------------------------------------------------------
# Sessions.


@dataclass(slots=True)
class Observation:
    """The validated latest observation of one channel."""

    state: str
    value: Any
    attributes: dict[str, Any]
    refresh: bool
    received_at: datetime
    # Why an ``unknown`` observation has no value; None for every other state.
    reason: str | None = None


@dataclass(slots=True)
class PanelSession:
    """One accepted ``hello`` subscription on one connection."""

    entry_id: str
    did: str
    token: str
    connection: ActiveConnection
    subscription_id: int
    user_id: str
    app_version: str
    app_version_code: int
    contract_digest: str
    capabilities: frozenset[str]
    descriptors: dict[str, dict[str, Any]]
    opened_at: datetime
    # The address the panel's connection came from, as Home Assistant saw it:
    # the peer of the WebSocket, or the forwarded address behind a trusted
    # proxy. The coordinator checks the installation identity before adopting
    # a session address and verifies outbound reachability separately when a
    # job needs it. Never shown: an address identifies a network.
    remote: str | None = field(default=None, repr=False)
    addresses: tuple[str, ...] = field(default=(), repr=False)
    http_port: int | None = field(default=None, repr=False)
    # Described channels the vendored catalogue does not know. They are
    # accepted and their reports stored, but nothing renders them.
    unknown_channels: frozenset[str] = frozenset()
    observations: dict[str, Observation] = field(default_factory=dict)
    full_sync_begun: bool = False
    full_sync_complete: bool = False
    rejected_observations: int = 0
    events_received: int = 0
    # Event IDs increase within a session, so one number remembers every event
    # already counted, however long the session lasts.
    last_event_id: int = -1
    # The latest rejection code of each described channel, cleared when a later
    # observation of that channel is accepted.
    rejections: dict[str, str] = field(default_factory=dict)
    closed_at: datetime | None = None
    # Why it ended: a reason sent to the panel, or the connection closing.
    close_reason: str | None = None
    # The sidebar subscriptions relayed on this session, by the panel's
    # subscription ID (see ``ui_relay.py``). Each ends with the session.
    ui_relays: dict[str, list[Any]] = field(default_factory=dict)
    # The panel's Sendspin client id, when ``voice_stream_session`` was granted.
    voice_stream_client_id: str | None = None
    # The log grant and saved offer belong to this accepted session only.
    log_sources: dict[str, int] = field(default_factory=dict)
    log_stream: str | None = None
    saved_log_sink: dict[str, Any] | None = None
    # The shared-settings offer from hello (None: no offer), and the revision
    # this session's panel last answered applied (protocol section 25).
    shared_settings_offer: dict[str, Any] | None = None
    shared_settings_applied: int | None = None
    managed_profiles_offer: dict[str, int] | None = None
    # Whether this session may hand support reports to Panel Assistant.
    support_report: bool = False
    # Whether this session may hand wake clips to Panel Assistant (section 29).
    wake_clips: bool = False
    # How long this panel's own restarts usually take, by reason.
    restart_times: dict[str, list[int]] = field(default_factory=dict)
    notification_audio: bool = False
    # Whether this session follows the central voice settings (hello field
    # ``voice_central``, only with ``management``).
    voice_central: bool = False
    # Whether this session follows the central built-in renderer settings
    # (hello field ``renderer_central``, only with ``management``).
    renderer_central: bool = False
    # Whether this session follows the central System settings (hello field
    # ``system_central``, only with ``management``).
    system_central: bool = False
    # Whether this session follows the household Bluetooth proxy switch (hello
    # field ``bluetooth_central``, only with ``management``).
    bluetooth_central: bool = False
    # Whether this session follows the central Assist sounds (hello field
    # ``assist_central``, only with ``management``).
    assist_central: bool = False
    # Whether this session follows the central behaviour settings (hello field
    # ``behaviour_central``, only with ``management``).
    behaviour_central: bool = False
    # The hello's screen_access offer ({"view", "control"}); None from an older app.
    screen_access: dict[str, bool] | None = None
    # The Bluetooth source granted in the hello result; None without a grant.
    bluetooth_source: str | None = None
    # The Bluetooth connections this session carries; None when not granted.
    bluetooth_connections: PanelConnections | None = field(default=None, repr=False)
    # One bounded native filter status, diagnostic only and live-session scoped.
    filter_status: dict[str, Any] | None = None
    # This session has reported the fingerprint introduced with approval-free backup.
    backup_approval_free: bool = False
    app_package: str = PACKAGE_ID
    # Only the next snapshot on this connection may use a slower reply.
    snapshot_rtt: float = 0.0
    # Commands sent and still waited for, by command ID.
    pending: dict[str, PendingCommand] = field(default_factory=dict)
    # Commands whose wait ended without a final outcome, oldest first.
    late: dict[str, PendingCommand] = field(default_factory=dict)
    recent_outcomes: deque[dict[str, Any]] = field(
        default_factory=lambda: deque(maxlen=MAX_RECENT_OUTCOMES)
    )
    command_counts: dict[str, int] = field(default_factory=dict)
    # The panel's own wake words and their pipelines, as it last reported them.
    # A projection of the panel's settings, never a second store: it ends with
    # the session.
    voice: VoiceConfiguration | None = None
    # The one broadcast that waits for, or has, what a person says at this panel.
    broadcast_start: PanelStart | None = field(default=None, repr=False)
    # A fresh hello may grant local commands once the install finalizer ends.
    local_adb_deferred: bool = False
    # A nonce-framed local read proved the recovery route and physical identity.
    local_adb_identity: tuple[str, str, str, int] | None = None
    # The app answered ``unknown_command`` to a typed helper command: this
    # session uses shell text from then on. ``expired`` never sets it.
    local_adb_commands_disabled: bool = False
    # The Home Assistant facts sections last sent (hello or push), the push ops
    # still being sent, and whether the app refused ``ha_facts.update`` as
    # unknown, after which this session is never sent it again.
    ha_facts_sent: dict[str, Any] = field(default_factory=dict, repr=False)
    ha_facts_in_flight: set[str] = field(default_factory=set, repr=False)
    ha_facts_update_disabled: bool = False
    ha_facts_relay_labels_sent: bool = False
    # The panel's Auto sleep inputs (None: it asks for no presence result),
    # the result it is computed under, the digest it was last sent, whether a
    # push is being sent, and whether the app refused ``presence.update``.
    presence_request: dict[str, Any] | None = field(default=None, repr=False)
    presence_key: tuple[str, ...] | None = field(default=None, repr=False)
    presence_sent: str | None = field(default=None, repr=False)
    presence_in_flight: bool = field(default=False, repr=False)
    presence_update_disabled: bool = False
    # The same for the room lights that count as presence (None: it asks for
    # no lights result); a lights result has no shared key, so none is kept.
    lights_request: dict[str, Any] | None = field(default=None, repr=False)
    lights_sent: str | None = field(default=None, repr=False)
    lights_in_flight: bool = field(default=False, repr=False)
    lights_update_disabled: bool = False
    # What the panel states it supports without a grant (hello ``features``).
    features: frozenset[str] = frozenset()
    # The last accepted bundle, whether delivery is in progress, and the last
    # refused bundle. A renewal can still be delivered after a refusal.
    ha_certificates_sent: str | None = field(default=None, repr=False)
    ha_certificates_busy: bool = field(default=False, repr=False)
    ha_certificates_refused: str | None = field(default=None, repr=False)

    def count(self, name: str) -> None:
        """Count one command fact for diagnostics."""
        self.command_counts[name] = self.command_counts.get(name, 0) + 1


class ManagementSessionUnavailable(HomeAssistantError):
    """The local management preflight ended before sending a command."""


@dataclass(slots=True)
class CommandOutcome:
    """The final outcome a panel reported for one command."""

    outcome: str
    code: str | None
    result: Any = None
    # The answering route's own status and headers, for a relayed request.
    status: int | None = None
    headers: dict[str, str] | None = None


@dataclass(slots=True)
class PendingCommand:
    """One command sent on a session and not yet answered with a final outcome.

    The future resolves with the final outcome, or with None when the session
    ends first.
    """

    channel: str
    future: asyncio.Future[CommandOutcome | None]
    approval_pending: bool = False
    # Run when an interim pending_approval arrives, to wait longer for it.
    on_interim: Callable[[], None] | None = None
    # Run once a command no longer waited for is finally answered, or can no
    # longer be (its session ended, or it was forgotten for a newer one).
    on_settled: Callable[[], None] | None = None
    # Observe a terminal result synchronously, even after its waiter was cancelled.
    on_outcome: Callable[[CommandOutcome], None] | None = None
    # Run on every reply recorded for it, interim or final, on time or late.
    on_reply: Callable[[], None] | None = None

    def settle(self) -> None:
        """Run ``on_settled`` once."""
        settled, self.on_settled = self.on_settled, None
        if settled is not None:
            settled()


@dataclass(frozen=True, slots=True)
class RestartNotice:
    """A bounded panel restart announcement with a monotonic deadline."""

    scope: str
    reason: str
    expected_back_ms: int
    deadline: float


class TransportSessions:
    """Every live panel session, at most one per config entry.

    Each entry's most recent session is also kept after it ends, until a new
    one opens or the entry is removed, so diagnostics can still show what the
    panel last reported. Only a live session makes a panel available.
    """

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize an empty session table."""
        self._hass = hass
        self._by_entry: dict[str, PanelSession] = {}
        self._by_token: dict[str, PanelSession] = {}
        self._last_by_entry: dict[str, PanelSession] = {}
        # Each entry's last synced session, held after it ends until a newer
        # session completes its full sync or SESSION_LOST_GRACE passes, so a
        # reconnect never shows the panel's entities as unavailable.
        self._held: dict[str, PanelSession] = {}
        self._held_timers: dict[str, CALLBACK_TYPE] = {}
        self._restart: dict[str, RestartNotice] = {}
        self._restart_timers: dict[str, CALLBACK_TYPE] = {}
        # Each entry's profile catalogue revision as Panel Assistant knows it:
        # it moves when a session opens (an app start can change the
        # catalogue) and after each request that may change it. Every change
        # to a panel's catalogue is one or the other.
        self._catalog: dict[str, int] = {}
        # Approval prompts each entry's panel has shown, across its sessions.
        self.approval_prompts: dict[str, int] = {}

    @callback
    def broadcast_lifecycle(self, lifecycle: dict[str, Any]) -> None:
        """Best-effort notification to every authority; one failure is isolated."""
        for session in tuple(self._by_entry.values()):
            try:
                session.connection.send_message(
                    event_message(
                        session.subscription_id, {"kind": "lifecycle", **lifecycle}
                    )
                )
            except Exception:
                _LOGGER.debug("Could not enqueue Core lifecycle notice", exc_info=True)

    def restart_times(self) -> list[dict[str, list[int]]]:
        """Return the restart times each connected panel stated."""
        return [session.restart_times for session in self._by_entry.values()]

    def restart_notice(self, entry_id: str) -> RestartNotice | None:
        """Return only an unexpired notice."""
        notice = self._restart.get(entry_id)
        return (
            notice
            if notice is not None and notice.deadline > self._hass.loop.time()
            else None
        )

    @callback
    def set_restart_notice(
        self, entry_id: str, scope: str, reason: str, remaining_ms: int
    ) -> None:
        """Replace a notice and schedule its state change at expiry."""
        previous = self._restart_timers.pop(entry_id, None)
        if previous is not None:
            previous()
        notice = RestartNotice(
            scope, reason, remaining_ms, self._hass.loop.time() + remaining_ms / 1000
        )
        self._restart[entry_id] = notice

        @callback
        def _expire(_now: datetime) -> None:
            self.clear_restart_notice(entry_id)

        self._restart_timers[entry_id] = async_call_later(
            self._hass, remaining_ms / 1000, _expire
        )
        self._changed(entry_id)

    @callback
    def clear_restart_notice(self, entry_id: str, *, announce: bool = True) -> None:
        """Forget a returned or timed-out panel's notice."""
        timer = self._restart_timers.pop(entry_id, None)
        if timer is not None:
            timer()
        if self._restart.pop(entry_id, None) is not None and announce:
            self._changed(entry_id)

    def catalog_revision(self, entry_id: str) -> int:
        """Return the entry's catalogue revision as Panel Assistant has seen it."""
        return self._catalog.get(entry_id, 0)

    @callback
    def catalog_changed(self, entry_id: str) -> None:
        """Count a possible change to the entry's profile catalogue."""
        self._catalog[entry_id] = self._catalog.get(entry_id, 0) + 1
        async_dispatcher_send(self._hass, SIGNAL_SIDEBAR, entry_id, SIDEBAR_CATALOG)

    def get(self, entry_id: str) -> PanelSession | None:
        """Return the entry's live session, if any."""
        return self._by_entry.get(entry_id)

    def latest(self, entry_id: str) -> PanelSession | None:
        """Return the entry's live session, else the last one that ended."""
        return self._by_entry.get(entry_id) or self._last_by_entry.get(entry_id)

    def rendered(self, entry_id: str) -> PanelSession | None:
        """Return the session whose reports the entry's entities show.

        That is the live session once its full sync is complete. While the
        panel reconnects (its session ended, or a newer one has not finished
        its full sync), it is the last synced session, for SESSION_LOST_GRACE
        after that one ended. Otherwise the live session, if any.
        """
        live = self._by_entry.get(entry_id)
        if live is not None and live.full_sync_complete:
            return live
        return self._held.get(entry_id) or live

    @callback
    def forget_entry(self, entry_id: str) -> None:
        """Drop a removed entry's ended session."""
        self._last_by_entry.pop(entry_id, None)
        self._catalog.pop(entry_id, None)
        self._release(entry_id)
        self.clear_restart_notice(entry_id)

    def for_request(
        self, token: str, connection: ActiveConnection
    ) -> PanelSession | None:
        """Return the session a request names, only on its own connection."""
        session = self._by_token.get(token)
        if session is None or session.connection is not connection:
            return None
        return session

    @callback
    def open(self, session: PanelSession) -> None:
        """Install a session, superseding any earlier one for its entry.

        The panel held a session throughout a supersede, so the change is
        announced once, with the new session in place: announcing the close
        first would let every entity write an unavailable state for a panel
        that never went away.
        """
        if (previous := self._by_entry.get(session.entry_id)) is not None:
            self.close(previous, REASON_SUPERSEDED, announce=False)
        self.clear_restart_notice(session.entry_id, announce=False)
        # The kept session holds its closed connection; a live one replaces it.
        self._last_by_entry.pop(session.entry_id, None)
        self._by_entry[session.entry_id] = session
        self._by_token[session.token] = session
        self._catalog[session.entry_id] = self._catalog.get(session.entry_id, 0) + 1
        session.connection.subscriptions[session.subscription_id] = (
            self._teardown_callback(session)
        )
        self._changed(session.entry_id)

    @callback
    def close(
        self,
        session: PanelSession,
        reason: str,
        *,
        announce: bool = True,
        hold: bool = True,
    ) -> None:
        """End a session from this side and tell the panel why.

        ``hold`` is false when the panel is not expected back on this entry,
        so its entities show the loss at once.
        """
        if not self._forget(session, reason, hold=hold):
            return
        connection = session.connection
        connection.subscriptions.pop(session.subscription_id, None)
        connection.send_message(
            event_message(
                session.subscription_id, {"kind": "session_closed", "reason": reason}
            )
        )
        if announce:
            self._changed(session.entry_id)

    @callback
    def close_entry(self, entry_id: str, reason: str) -> None:
        """End an entry's session, if it has one; the entry is going away."""
        released = self._release(entry_id)
        if (session := self._by_entry.get(entry_id)) is not None:
            self.close(session, reason, hold=False)
        elif released:
            self._changed(entry_id)

    @callback
    def close_user(self, user_id: str, reason: str) -> None:
        """End the user's live sessions and discard its held state."""
        # Core can revoke the socket before firing the user-removed event.
        changed = set()
        for entry_id, held in tuple(self._held.items()):
            if held.user_id == user_id:
                self._release(entry_id)
                changed.add(entry_id)
        for session in tuple(self._by_entry.values()):
            if session.user_id == user_id:
                self.close(session, reason, announce=False, hold=False)
                changed.add(session.entry_id)
        for entry_id in changed:
            self._changed(entry_id)

    @callback
    def mark_changed(self, session: PanelSession) -> None:
        """Announce a change of a live session's availability."""
        if self._by_entry.get(session.entry_id) is session:
            if session.full_sync_complete:
                # The new session now shows its own reports.
                self._release(session.entry_id)
            self._changed(session.entry_id)

    def _teardown_callback(self, session: PanelSession) -> Callable[[], None]:
        @callback
        def _teardown() -> None:
            # Home Assistant runs this when the connection closes, and when the
            # panel unsubscribes. Either way the panel is gone.
            if self._forget(session, REASON_CONNECTION_CLOSED):
                self._changed(session.entry_id)

        return _teardown

    def _forget(self, session: PanelSession, reason: str, *, hold: bool = True) -> bool:
        if self._by_entry.get(session.entry_id) is not session:
            return False
        del self._by_entry[session.entry_id]
        if hold and session.full_sync_complete:
            self._hold(session)
        self._by_token.pop(session.token, None)
        session.closed_at = dt_util.utcnow()
        session.close_reason = reason
        session.filter_status = None
        self._last_by_entry[session.entry_id] = session
        # A command is never sent again on a later session, so every command
        # still waited for fails now.
        for command in session.pending.values():
            if not command.future.done():
                command.future.set_result(None)
            command.settle()
        session.pending.clear()
        late = list(session.late.values())
        session.late.clear()
        for command in late:
            command.settle()
        # A relayed subscription cannot outlive the session that carries it.
        relays = [relay for group in session.ui_relays.values() for relay in group]
        session.ui_relays.clear()
        for relay in relays:
            relay.session_ended()
        # So do the Bluetooth connections made through it.
        if session.bluetooth_connections is not None:
            session.bluetooth_connections.close()
        # The session carried the panel's Sendspin connection; it ends too.
        if session.voice_stream_client_id is not None and (
            voice_stream := async_get_voice_stream(self._hass)
        ):
            voice_stream.detach(session.token)
        if session.backup_approval_free:
            async_sidebar_changed(self._hass, "backups")
        return True

    def _hold(self, session: PanelSession) -> None:
        entry_id = session.entry_id
        self._release(entry_id)
        self._held[entry_id] = session

        @callback
        def _expire(_now: datetime) -> None:
            self._held_timers.pop(entry_id, None)
            if self._held.pop(entry_id, None) is not None:
                self._changed(entry_id)

        self._held_timers[entry_id] = async_call_later(
            self._hass, SESSION_LOST_GRACE, _expire
        )

    def _release(self, entry_id: str) -> bool:
        held = self._held.pop(entry_id, None)
        if (timer := self._held_timers.pop(entry_id, None)) is not None:
            timer()
        return held is not None

    @callback
    def _changed(self, entry_id: str) -> None:
        # The sidebar first: it reads the session table, which is already
        # current, and so is told once rather than after every entry listener.
        async_dispatcher_send(self._hass, SIGNAL_SIDEBAR, entry_id, SIDEBAR_SESSION)
        async_dispatcher_send(self._hass, signal_session_changed(entry_id))


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat()


def async_get_sessions(hass: HomeAssistant) -> TransportSessions:
    """Return the process-wide session table, creating it on first use."""
    domain_data: dict[str, Any] = hass.data.setdefault(DOMAIN, {})
    sessions = domain_data.get(DATA_TRANSPORT)
    if sessions is None:
        sessions = domain_data[DATA_TRANSPORT] = TransportSessions(hass)
    return sessions


def session_available(hass: HomeAssistant, entry_id: str) -> bool:
    """Return whether an entry's entities have a synced session to show.

    A live session with a completed full sync, or, while the panel reconnects,
    its last synced session within SESSION_LOST_GRACE of ending.
    """
    session = async_get_sessions(hass).rendered(entry_id)
    return session is not None and session.full_sync_complete


def _voice_diagnostics(session: PanelSession) -> dict[str, Any] | None:
    if (voice := session.voice) is None:
        return None
    microphone = voice.microphone
    return {
        "enabled": voice.enabled,
        "microphone": None
        if microphone is None
        else {
            "presence": microphone.presence,
            "check": microphone.check,
        },
    }


def session_diagnostics(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    """Return language-neutral session facts without identity or values.

    An ended session is still described, as not connected, until a new one
    opens or the entry is removed.
    """
    sessions = async_get_sessions(hass)
    session = sessions.latest(entry_id)
    if session is None:
        return {"connected": False}
    return {
        "connected": sessions.get(entry_id) is session,
        "closed_at": _iso(session.closed_at),
        "app_version": session.app_version,
        "app_version_code": session.app_version_code,
        "contract_digest": session.contract_digest,
        "capabilities": sorted(session.capabilities),
        "opened_at": session.opened_at.isoformat(),
        "full_sync_complete": session.full_sync_complete,
        "channels": len(session.descriptors),
        "unknown_channels": sorted(session.unknown_channels),
        "observations": len(session.observations),
        "rejected_observations": session.rejected_observations,
        "events_received": session.events_received,
        "shared_settings": {
            "offered": session.shared_settings_offer is not None,
            "applied_revision": session.shared_settings_applied,
        },
        "managed_profiles": {"offered": session.managed_profiles_offer is not None},
        # The voice setting the permissions Repair judges the microphone by;
        # None until the panel reports one this session. Its capture error is
        # the panel's own text, so only the microphone Repair carries it.
        "voice": _voice_diagnostics(session),
        # Outcomes and counts only: a command's value may be user data.
        "commands": {
            "counts": dict(sorted(session.command_counts.items())),
            "pending": len(session.pending),
            "recent": list(session.recent_outcomes),
        },
    }


def known_value(session: PanelSession, channel: str) -> Any:
    """Return the panel's last reported value of a channel, or None."""
    observation = session.observations.get(channel)
    if observation is None or observation.state != STATE_KNOWN:
        return None
    return observation.value


def dashboard_lock_refuses(session: PanelSession, channel: str) -> bool:
    """Return whether the panel's kiosk lock is on and refuses this command."""
    return channel in LEAVES_DASHBOARD and known_value(session, "kiosk_lock") is True


def _command_error(translation_key: str | None) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN, translation_key=translation_key
    )


def _no_answer_error() -> HomeAssistantError:
    """``panel_unavailable`` for a sent request that got no answer at all.

    The same error as a reply that came back unusable, so reports and callers
    see no difference; ``no_answer`` lets a caller tell the two apart.
    """
    err = _command_error(ERR_PANEL_UNAVAILABLE)
    err.no_answer = True  # type: ignore[attr-defined]
    return err


def no_answer(err: BaseException) -> bool:
    """Whether a session request failed because nothing answered it."""
    return isinstance(err, ManagementSessionUnavailable) or getattr(
        err, "no_answer", False
    )


@callback
def _stop_waiting(session: PanelSession, command_id: str) -> None:
    """Keep a command whose wait ended, so a late outcome is still recorded."""
    command = session.pending.pop(command_id, None)
    if command is None or session.closed_at is not None:
        return
    session.late[command_id] = command
    while len(session.late) > MAX_LATE_COMMANDS:
        session.late.pop(next(iter(session.late))).settle()


async def async_send_command(
    hass: HomeAssistant, session: PanelSession | None, channel: str, value: Any
) -> None:
    """Send one command to a panel and wait for its outcome.

    Only a live, fully synced session with the commands capability carries
    commands. A command is sent once and never
    again: if the session ends first, or no outcome arrives in time, the call
    fails and the panel is not asked twice. Applied and superseded return;
    every other outcome raises its translated error.
    """
    if (
        session is None
        or async_get_sessions(hass).get(session.entry_id) is not session
        or not session.full_sync_complete
    ):
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key=ERR_PANEL_UNAVAILABLE
        )
    if CAPABILITY_COMMANDS not in session.capabilities:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key=ERR_NOT_COMMANDABLE
        )
    if channel == "restart_app" and restart_app_blocked(hass, session.entry_id):
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="update_busy"
        )
    try:
        result = await async_deliver(
            hass,
            session,
            channel,
            {"channel": channel, "value": value},
            COMMAND_TIMEOUT,
        )
    except HomeAssistantError:
        # A reboot that works takes the panel down before it can answer, so a
        # session that ends after the command was sent is the reboot happening.
        if channel == "reboot" and session.closed_at is not None:
            return
        raise
    if result.outcome in OUTCOMES_WITH_CODE:
        if channel == "reboot" and result.code == ERR_NOT_COMMANDABLE:
            # The app refuses a reboot this way only for a screen lock.
            raise _command_error("reboot_screen_locked")
        if result.code == "hardware_unavailable" and dashboard_lock_refuses(
            session, channel
        ):
            raise _command_error("dashboard_locked")
        raise _command_error(result.code)


def session_manages(session: PanelSession | None) -> bool:
    """Return whether a session carries management, so HTTP is not needed for it."""
    return session is not None and CAPABILITY_MANAGEMENT in session.capabilities


async def async_manage(
    hass: HomeAssistant,
    session: PanelSession,
    op: str,
    *,
    on_reply: Callable[[], None] | None = None,
    **fields: Any,
) -> dict[str, Any]:
    """Ask a panel one management request on its session and return its result.

    The same delivery as a command, with the same session token, deadline
    and command ID, so a repeat is answered from the panel's record rather
    than run twice. It needs only a live session that granted management:
    management is not entity state, so no full sync is required. Any outcome
    but applied raises its translated error.
    """
    timeout = COMMAND_TIMEOUT
    if op == MANAGE_SNAPSHOT:
        # Allow jitter up to twice the normal wait. Silence restores the
        # normal budget. A late reply can teach timing, never supply data.
        timeout = max(MANAGE_TIMEOUT, min(2 * session.snapshot_rtt, 2 * MANAGE_TIMEOUT))
        session.snapshot_rtt = 0.0
        started = hass.loop.time()

        def remember_rtt(reply: CommandOutcome) -> None:
            if reply.outcome == OUTCOME_APPLIED:
                session.snapshot_rtt = hass.loop.time() - started

        fields.setdefault("on_outcome", remember_rtt)

    outcome = await async_manage_outcome(
        hass, session, op, timeout, on_reply=on_reply, **fields
    )
    if outcome.outcome in OUTCOMES_WITH_CODE:
        raise _command_error(outcome.code)
    if outcome.outcome != OUTCOME_APPLIED or not isinstance(
        outcome.result, dict | None
    ):
        raise _command_error(ERR_PANEL_UNAVAILABLE)
    return outcome.result or {}


async def async_manage_outcome(
    hass: HomeAssistant,
    session: PanelSession,
    op: str,
    wait_seconds: float,
    *,
    approval_seconds: float = 0,
    wait_for_approval: bool = True,
    deadline_ms: int = COMMAND_DEADLINE_MS,
    on_outcome: Callable[[CommandOutcome], None] | None = None,
    on_reply: Callable[[], None] | None = None,
    **fields: Any,
) -> CommandOutcome:
    """Ask one management request and return its final outcome, whatever it is.

    For a caller that maps a refusal's code and body itself. A request the
    panel never answered in time, or a session that ended first, still raises
    the translated error ``async_manage`` raises.
    """
    if async_get_sessions(hass).get(session.entry_id) is not session or not (
        session_manages(session)
    ):
        raise ManagementSessionUnavailable(
            translation_domain=DOMAIN, translation_key=ERR_PANEL_UNAVAILABLE
        )
    return await async_deliver(
        hass,
        session,
        f"manage:{op}",
        {"op": op, **fields},
        wait_seconds,
        kind="manage",
        deadline_ms=deadline_ms,
        approval_seconds=approval_seconds,
        wait_for_approval=wait_for_approval,
        on_outcome=on_outcome,
        on_reply=on_reply,
    )


async def async_deliver(
    hass: HomeAssistant,
    session: PanelSession,
    label: str,
    fields: dict[str, Any],
    wait_seconds: float,
    kind: str = "command",
    *,
    command_id: str | None = None,
    deadline_ms: int = COMMAND_DEADLINE_MS,
    approval_seconds: float = 0,
    wait_for_approval: bool = True,
    on_settled: Callable[[], None] | None = None,
    on_outcome: Callable[[CommandOutcome], None] | None = None,
    on_reply: Callable[[], None] | None = None,
) -> CommandOutcome:
    """Send one event on a session once and wait for its final outcome.

    With ``approval_seconds``, an interim pending_approval allows that approval
    window plus the original response budget after it arrived. The panel may
    poll expiry or start work just before expiry, then deliver its final answer.
    ``on_settled`` runs if the wait ends first and the command is kept: when its
    final outcome arrives late, or never can. It also runs when the session ends
    while waiting. ``on_outcome`` observes a terminal result before the waiter
    resumes, including results delivered after cancellation.
    """
    if command_id is None:
        command_id = secrets.token_urlsafe(24)
    command = PendingCommand(
        channel=label,
        future=hass.loop.create_future(),
        on_settled=on_settled,
        on_outcome=on_outcome,
        on_reply=on_reply,
    )
    session.pending[command_id] = command
    session.count("sent")
    session.connection.send_message(
        event_message(
            session.subscription_id,
            {
                "kind": kind,
                "command_id": command_id,
                "session": session.token,
                **fields,
                # How long the panel may take to start it; the wait may be longer.
                "deadline_ms": min(deadline_ms, MAX_COMMAND_DEADLINE_MS),
            },
        )
    )
    future = command.future
    try:
        async with asyncio.timeout(wait_seconds) as scope:
            if not wait_for_approval:
                command.on_interim = lambda: scope.reschedule(hass.loop.time())
            elif approval_seconds:
                command.on_interim = lambda: scope.reschedule(
                    hass.loop.time() + approval_seconds + wait_seconds
                )
            # Shielded, so a cancelled caller leaves the command to be recorded.
            result = await asyncio.shield(future)
    except TimeoutError:
        if not future.done():
            session.count("timed_out")
            if command.approval_pending:
                raise _command_error(ERR_APPROVAL_PENDING) from None
            raise _no_answer_error() from None
        result = future.result()
    finally:
        # The wait is over: a late interim answer has no timeout left to extend.
        command.on_interim = None
        if not future.done():
            _stop_waiting(session, command_id)
        # Sent, so the panel may have acted on it whatever answer came back.
        if kind == "manage" and writes_catalog(fields.get("op")):
            async_get_sessions(hass).catalog_changed(session.entry_id)

    if result is None:
        session.count("session_ended")
        # A panel that answered "pending approval" first did answer.
        if command.approval_pending:
            raise _command_error(ERR_PANEL_UNAVAILABLE)
        raise _no_answer_error()
    return result


def live_ui_session(hass: HomeAssistant, entry_id: str) -> PanelSession | None:
    """Return the entry's live session when it can serve the sidebar."""
    session = async_get_sessions(hass).get(entry_id)
    if session is None or CAPABILITY_UI_BUNDLE not in session.capabilities:
        return None
    return session
