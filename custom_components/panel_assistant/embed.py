"""The sidebar's embedded panel interface: sessions and the embed view.

An administrator's sidebar opens an embed session over its WebSocket. The
session's token names a path under which Home Assistant serves the panel's own
interface without opening any connection to the panel: its pages come over the
panel's session, with the scripts and styles they name put into them from the
bundle Panel Assistant keeps for their build, and their requests go through the
sidebar's relay (see ``ui_relay.py``). The panel never sees the browser's
credential, and the integration gives the panel no credential of its own either.

A page is sent whole or not at all: until its bundle is here the frame gets a
document that waits, so a page never depends on a second request to look right.

The token is the only thing a request needs: a browser may reach Home Assistant
by several addresses at once, so where a request comes from says nothing. The
token is random, lives as long as the sidebar's subscription and a minute more,
and opens only page shells: every action and live value goes over the
administrator's own WebSocket, and each download or upload has a one-use name.

Every request is checked again, and a request that fails the check is answered
404 rather than 401: Core records each 401 as a failed login and notifies
about it, which an expired frame would do for every one of its subresources.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Final

import voluptuous as vol
from aiohttp import web
from homeassistant.auth import EVENT_USER_REMOVED
from homeassistant.components import persistent_notification, websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    require_admin,
    websocket_command,
)
from homeassistant.components.websocket_api.messages import event_message
from homeassistant.config_entries import (
    SIGNAL_CONFIG_ENTRY_CHANGED,
    ConfigEntry,
    ConfigEntryState,
)
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.http import HomeAssistantView

from .blob import async_get_blobs, receive, send
from .const import DOMAIN
from .owner_report import setup_feedback
from .panel_names import attached_panels, panel_display_name
from .repairs_restart import SIGNAL_RESTART_PENDING, restart_pending
from .repairs_upgrade import app_mismatch
from .store_prerelease import STORE_DOMAINS, store_prerelease
from .subscription_end import send_ended
from .transport_protocol import ERR_PANEL_UNAVAILABLE, OUTCOME_APPLIED
from .transport_sessions import (
    SIDEBAR_SESSION,
    SIDEBAR_TOPICS,
    SIGNAL_SIDEBAR,
    PanelSession,
    async_get_sessions,
    live_ui_session,
)
from .ui_relay import BROWSER_BLOB, async_get_bundles, async_manage

_LOGGER = logging.getLogger(__name__)

DATA_EMBED: Final = "embed"
EMBED_PREFIX: Final = "/api/panel_assistant/embed"


class _PageShell(HTMLParser):
    """Read the shell's build, its files and whether its requested tab is visible."""

    build: str | None = None
    has_nav = False
    active_tab = False
    _nav_depth = 0

    def __init__(self) -> None:
        super().__init__()
        # The files a browser would load as a script or a style, in order.
        self.files: list[bytes] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "script" and "src" in attributes:
            self.files.append((attributes["src"] or "").encode())
        elif tag == "link" and "stylesheet" in (attributes.get("rel") or "").lower():
            self.files.append((attributes.get("href") or "").encode())
        classes = (attributes.get("class") or "").split()
        if tag == "body":
            self.build = attributes.get("data-build") or None
        if tag == "div":
            if self._nav_depth:
                self._nav_depth += 1
            elif "nav" in classes:
                self.has_nav = True
                self._nav_depth = 1
        if self._nav_depth and tag == "a" and "active" in classes:
            self.active_tab = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "div" and self._nav_depth:
            self._nav_depth -= 1


def _read_shell(page: bytes) -> _PageShell:
    """Parse one page for its shell markers. Blocking."""
    shell = _PageShell()
    shell.feed(page.decode("utf-8", errors="replace"))
    return shell


REASON_ENTRY_UNLOADED: Final = "entry_unloaded"
REASON_USER_REMOVED: Final = "user_removed"

STATE_REACHABLE: Final = "reachable"
STATE_UNREACHABLE: Final = "unreachable"
STATE_NOT_LOADED: Final = "not_loaded"

ERR_NOT_FOUND: Final = "not_found"
ERR_NOT_LOADED: Final = "not_loaded"

MAX_PANELS: Final = 200
RESUME_SECONDS: Final = 60
BASE_WINDOW: Final = 4096
BASE_ELEMENT: Final = b'<base href="/">'

# The API page is a developer page whose calls would escape the embed view.
# Profile settings are managed by Panel Assistant, including for older panel apps,
# and so are logs, on All panels' Logs tab.
ALWAYS_HIDDEN: Final = ("api", "profiles", "logs")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_LANGUAGE = re.compile(r"[A-Za-z]{1,8}(?:-[A-Za-z0-9]{1,8})*")
_MAX_LANGUAGE = 35
# The page each path names, answered by ``page.<name>`` over the session.
PAGES: Final = {
    "": "info",
    "configure": "configure",
    "setup": "setup",
    "install": "install",
    "entities": "entities",
}
# The style of the page an app shows when one of its own cannot load. The app asks
# for it only then, so it goes with every page; its rules touch nothing else.
FAILURE_STYLE: Final = "assets/pickles.css"
# How a panel's page names a script or a style.
_FILE_TAG = re.compile(
    rb'<script src="([^"]*)"></script>|<link rel="stylesheet" href="([^"]*)">'
)
# Text that would close the element a file is put in, or change how the browser
# reads the rest of it. The escapes mean the same character inside a string, a
# pattern or a comment, where an app's files hold such text.
_ENDS_SCRIPT = re.compile(rb"<(?=!--|/script)", re.IGNORECASE)
_ENDS_STYLE = re.compile(rb"<(?=/style)", re.IGNORECASE)
# Every document here comes from a panel's session, which a non-administrator
# account may hold, so it runs with an opaque origin and never reaches Home
# Assistant's frontend. The header carries the sandbox for a top-level visit and
# for any document the frame navigates to; the sidebar's frame carries the same
# tokens (FRAME_SANDBOX). Each token is one the panel's pages use: dialogs,
# downloads, new-tab links and forms.
SECURITY_HEADERS: Final = {
    "Content-Security-Policy": (
        "frame-ancestors 'self'; sandbox allow-scripts allow-forms allow-downloads "
        "allow-modals allow-popups allow-popups-to-escape-sandbox"
    ),
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Referrer-Policy": "no-referrer",
}


@dataclass(slots=True, eq=False)
class EmbedSession:
    """One administrator's view of one panel, named by an unguessable token."""

    token: str
    entry_id: str
    user_id: str
    refresh_token_id: str
    language: str | None
    theme: str
    hidden_tabs: tuple[str, ...]
    connection: ActiveConnection | None = None
    subscription_id: int | None = None
    # When the subscription ended without the session ending: a reconnecting
    # sidebar may resume the token for a short while, so its frame stays loaded.
    detached_at: float | None = None
    # The relay connection its page requests name to the panel.
    relay_id: str = field(default_factory=lambda: secrets.token_urlsafe(16))
    # Page renders the panel is working on for this session now.
    pages_in_flight: int = 0
    # Whether the log already says why a request was refused.
    refusal_logged: bool = False

    @property
    def url(self) -> str:
        """Return the path the sidebar frames."""
        return f"{EMBED_PREFIX}/{self.token}/"

    @property
    def embed_header(self) -> str:
        """Return the panel's embedded-mode switch for this session's pages."""
        parts = ["v=1"]
        if self.language is not None:
            parts.append(f"lang={self.language}")
        parts.append(f"theme={self.theme}")
        parts.append("hide=" + ",".join(self.hidden_tabs))
        return ";".join(parts)


def _valid_language(value: str) -> str | None:
    """Return a language tag the panel's grammar accepts, else nothing."""
    if len(value) <= _MAX_LANGUAGE and _LANGUAGE.fullmatch(value):
        return value
    return None


class EmbedSessions:
    """Every embed session, by token. Held in memory only, never persisted."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize an empty table."""
        self._hass = hass
        self._by_token: dict[str, EmbedSession] = {}

    @callback
    def open(
        self,
        connection: ActiveConnection,
        subscription_id: int,
        entry_id: str,
        language: str,
        theme: str,
        resume: str | None,
    ) -> EmbedSession:
        """Open a session, or resume a detached one from the same login."""
        assert connection.user is not None
        assert connection.refresh_token_id is not None
        self._expire()
        session = self._by_token.get(resume) if resume is not None else None
        if (
            session is None
            or session.detached_at is None
            or session.entry_id != entry_id
            or session.refresh_token_id != connection.refresh_token_id
        ):
            session = EmbedSession(
                token=secrets.token_urlsafe(32),
                entry_id=entry_id,
                user_id=connection.user.id,
                refresh_token_id=connection.refresh_token_id,
                language=None,
                theme=theme,
                hidden_tabs=ALWAYS_HIDDEN,
            )
            self._by_token[session.token] = session
        session.language = _valid_language(language)
        session.theme = theme
        session.connection = connection
        session.subscription_id = subscription_id
        session.detached_at = None
        connection.subscriptions[subscription_id] = self._detach_callback(
            session, connection, subscription_id
        )
        return session

    def _detach_callback(
        self, session: EmbedSession, connection: ActiveConnection, subscription_id: int
    ) -> Callable[[], None]:
        @callback
        def _detach() -> None:
            # Core runs this when the sidebar unsubscribes or its connection
            # closes. A resumed session has moved to another subscription.
            if (
                self._by_token.get(session.token) is not session
                or session.subscription_id != subscription_id
            ):
                return
            send_ended(connection, subscription_id)
            session.connection = None
            session.subscription_id = None
            session.detached_at = time.monotonic()

        return _detach

    @callback
    def end(self, session: EmbedSession, reason: str) -> None:
        """End a session for good, and tell a sidebar still subscribed why."""
        if self._by_token.pop(session.token, None) is not session:
            return
        connection = session.connection
        if connection is not None and session.subscription_id is not None:
            connection.subscriptions.pop(session.subscription_id, None)
            connection.send_message(
                event_message(
                    session.subscription_id, {"kind": "closed", "reason": reason}
                )
            )
        session.connection = None
        session.subscription_id = None

    @callback
    def end_entry(self, entry_id: str, reason: str) -> None:
        """End every session of one entry."""
        for session in [s for s in self._by_token.values() if s.entry_id == entry_id]:
            self.end(session, reason)

    @callback
    def end_user(self, user_id: str, reason: str) -> None:
        """End every session of one user."""
        for session in [s for s in self._by_token.values() if s.user_id == user_id]:
            self.end(session, reason)

    @callback
    def admit(self, token: str) -> tuple[EmbedSession, ConfigEntry] | None:
        """Return the session and entry a request may reach, checked now."""
        self._expire()
        session = self._by_token.get(token)
        if session is None:
            return None
        entry = self._hass.config_entries.async_get_entry(session.entry_id)
        refresh_token = self._hass.auth.async_get_refresh_token(
            session.refresh_token_id
        )
        user = None if refresh_token is None else refresh_token.user
        if (
            entry is None
            or entry.domain != DOMAIN
            or entry.state is not ConfigEntryState.LOADED
        ):
            reason = "the panel is not loaded"
        elif user is None:
            reason = "the sign-in that opened it has ended"
        elif user.id != session.user_id or not user.is_active or not user.is_admin:
            reason = "the user who opened it is not an active administrator"
        else:
            return session, entry
        if not session.refusal_logged:
            session.refusal_logged = True
            _LOGGER.warning(
                "The sidebar's page of %s was refused: %s",
                session.entry_id if entry is None else entry.title,
                reason,
            )
        return None

    @callback
    def _expire(self) -> None:
        now = time.monotonic()
        for session in [
            s
            for s in self._by_token.values()
            if s.detached_at is not None and now - s.detached_at > RESUME_SECONDS
        ]:
            # Nothing is subscribed to a detached session, so no reason is sent.
            self.end(session, "expired")


@callback
def async_get_embed_sessions(hass: HomeAssistant) -> EmbedSessions:
    """Return the domain's embed session table."""
    domain_data: dict[str, Any] = hass.data.setdefault(DOMAIN, {})
    sessions: EmbedSessions = domain_data.setdefault(DATA_EMBED, EmbedSessions(hass))
    return sessions


# ---------------------------------------------------------------------------
# WebSocket commands. Both refuse anyone who is not an administrator.


def panel_state(entry: ConfigEntry) -> str:
    """Return an entry's reachability, read from its coordinator's last poll."""
    if entry.state is not ConfigEntryState.LOADED:
        return STATE_NOT_LOADED
    coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
    if coordinator is None:
        return STATE_NOT_LOADED
    if coordinator.restart_notice is not None:
        return "restarting"
    return STATE_REACHABLE if coordinator.available else STATE_UNREACHABLE


def panel_restart_reason(entry: ConfigEntry) -> str | None:
    """Return the reason shown beside one restarting panel."""
    coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
    notice = None if coordinator is None else coordinator.restart_notice
    return None if notice is None else notice.reason


def _panel_device(hass: HomeAssistant, entry: ConfigEntry) -> dr.DeviceEntry | None:
    return dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )


def _connection_evidence(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    runtime = getattr(entry, "runtime_data", None)
    if entry.state is not ConfigEntryState.LOADED or runtime is None:
        return {}
    coordinator = getattr(runtime, "coordinator", None)
    if coordinator is None or live_ui_session(hass, entry.entry_id) is not None:
        return {}
    evidence = getattr(coordinator, "connection_evidence", None)
    return {"connection": evidence} if isinstance(evidence, dict) else {}


@callback
def panel_rows(hass: HomeAssistant) -> list[dict[str, Any]]:
    """The panels attached to Home Assistant, by display name, for the sidebar."""
    sessions = async_get_sessions(hass)
    entries = sorted(
        attached_panels(hass),
        key=lambda entry: (panel_display_name(hass, entry).casefold(), entry.entry_id),
    )
    entries = entries[:MAX_PANELS]
    rows: list[dict[str, Any]] = [
        {
            "entry_id": entry.entry_id,
            "title": panel_display_name(hass, entry),
            "state": panel_state(entry),
            **_connection_evidence(hass, entry),
            **(
                {"reason": reason}
                if (reason := panel_restart_reason(entry)) is not None
                else {}
            ),
            "device_id": device.id if (device := _panel_device(hass, entry)) else None,
            # Moves whenever the panel's profile catalogue may have changed, so
            # the Profiles tab reads that panel again and no other.
            "catalog": sessions.catalog_revision(entry.entry_id),
        }
        for entry in entries
    ]
    # Offer one draft pair, preferring the earliest attached completed panel
    # regardless of how the owner renames or sorts the panels.
    for entry, row in sorted(
        zip(entries, rows, strict=True), key=lambda pair: pair[0].created_at
    ):
        if row["state"] != STATE_REACHABLE:
            continue
        coordinator = entry.runtime_data.coordinator
        if coordinator.reports_device_setup_complete:
            row["setup_feedback"] = setup_feedback(coordinator.data)
            break
    return rows


@require_admin
@websocket_command({vol.Required("type"): "panel_assistant/embed_panels"})
@callback
def ws_embed_panels(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """List the panels attached to Home Assistant, by display name."""
    connection.send_result(msg["id"], {"panels": panel_rows(hass)})


@require_admin
@websocket_command({vol.Required("type"): "panel_assistant/sidebar_updates"})
@callback
def ws_sidebar_updates(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Push the panel list whenever it changes, and say when a tab's data changed.

    The first event is the whole list, so a sidebar that subscribes again after
    a reconnect has missed nothing. A list is pushed again only when a row
    differs, except after a panel's session opened, closed or announced a
    restart: the rows can read the same then (a panel that still answers polls
    stays reachable), yet the sidebar must retry a refused open and reopen its
    page's subscriptions. A burst of changes is sent as one event.

    An `integration` event carries any pending restart and the store's
    pre-release switch state. A subscription gets the current snapshot if
    either exists, and a new snapshot only when what it shows changes.
    """
    msg_id = msg["id"]
    sent: list[dict[str, Any]] | None = None
    integration_sent: tuple[dict[str, Any] | None, dict[str, str] | None] = (
        None,
        None,
    )
    switch_id: str | None = None
    cancel_switch: Callable[[], None] | None = None
    force = False
    notices: set[str] = set()
    handle: asyncio.Handle | None = None
    unsubscribers: list[Callable[[], None]] = []

    @callback
    def close() -> None:
        nonlocal handle, cancel_switch
        if handle is not None:
            handle.cancel()
            handle = None
        if cancel_switch is not None:
            cancel_switch()
            cancel_switch = None
        while unsubscribers:
            unsubscribers.pop()()

    @callback
    def push_integration() -> None:
        nonlocal integration_sent, switch_id, cancel_switch
        status = store_prerelease(hass)
        if status["entity_id"] != switch_id:
            if cancel_switch is not None:
                cancel_switch()
            switch_id = status["entity_id"]
            cancel_switch = (
                async_track_state_change_event(hass, switch_id, switch_changed)
                if switch_id is not None
                else None
            )
        pending = restart_pending(hass)
        # An installed store can open its repository menu without a switch.
        store = (
            {
                "store": status["store"],
                "state": status["state"],
                "url": status["url"],
            }
            if status["store"] is not None
            else None
        )
        if (pending, store) != integration_sent:
            integration_sent = (pending, store)
            connection.send_message(
                event_message(
                    msg_id,
                    {
                        "kind": "integration",
                        "pending": pending,
                        "store_prerelease": store,
                    },
                )
            )

    def sidebar_signature(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        # A successful poll advances the timestamp without changing the panel's
        # status. Keep the push quiet; embed_panels still answers with fresh data.
        return [
            {**row, "connection": {**row["connection"], "last_success": None}}
            if row["state"] == "reachable" and "connection" in row
            else row
            for row in rows
        ]

    @callback
    def flush() -> None:
        nonlocal handle, sent, force
        handle = None
        if connection.subscriptions.get(msg_id) is not ended:
            close()
            return
        user = connection.user
        # The list was admitted for an administrator; it stays one per event.
        if user is None or not user.is_active or not user.is_admin:
            connection.subscriptions.pop(msg_id, None)
            close()
            connection.send_error(msg_id, "unauthorized", "Administrator required")
            return
        rows = panel_rows(hass)
        if force or sent is None or sidebar_signature(rows) != sidebar_signature(sent):
            sent = rows
            connection.send_message(
                event_message(msg_id, {"kind": "panels", "panels": rows})
            )
        force = False
        push_integration()
        for topic in sorted(notices):
            connection.send_message(
                event_message(msg_id, {"kind": "changed", "topic": topic})
            )
        notices.clear()

    @callback
    def schedule(always: bool = False) -> None:
        nonlocal handle, force
        force |= always
        if handle is None:
            handle = hass.loop.call_soon(flush)

    @callback
    def changed(_entry_id: str | None, topic: str | None) -> None:
        if topic in SIDEBAR_TOPICS:
            notices.add(topic)
        schedule(topic == SIDEBAR_SESSION)

    @callback
    def notifications_changed(*_change: Any) -> None:
        # The dot on a phone's menu button; the sidebar reads what is held itself.
        notices.add("notifications")
        schedule()

    @callback
    def entry_changed(_change: Any, entry: ConfigEntry) -> None:
        if entry.domain == DOMAIN or entry.domain in STORE_DOMAINS:
            schedule()

    @callback
    def device_changed(_event: Event[Any]) -> None:
        schedule()

    @callback
    def switch_changed(_event: Event[Any]) -> None:
        schedule()

    @callback
    def registry_changed(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        if event.data["entity_id"].startswith("switch."):
            schedule()

    unsubscribers.append(async_dispatcher_connect(hass, SIGNAL_SIDEBAR, changed))
    unsubscribers.append(
        persistent_notification.async_register_callback(hass, notifications_changed)
    )
    unsubscribers.append(
        async_dispatcher_connect(hass, SIGNAL_CONFIG_ENTRY_CHANGED, entry_changed)
    )
    unsubscribers.append(
        hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, device_changed)
    )
    unsubscribers.append(
        async_dispatcher_connect(hass, SIGNAL_RESTART_PENDING, schedule)
    )
    unsubscribers.append(
        hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, registry_changed)
    )

    @callback
    def ended() -> None:
        close()
        send_ended(connection, msg_id)

    connection.subscriptions[msg_id] = ended
    connection.send_result(msg_id)
    sent = panel_rows(hass)
    connection.send_message(event_message(msg_id, {"kind": "panels", "panels": sent}))
    push_integration()


@require_admin
@websocket_command(
    {
        vol.Required("type"): "panel_assistant/embed_session",
        vol.Required("entry_id"): str,
        vol.Required("language"): str,
        vol.Required("theme"): vol.In(("light", "dark")),
        vol.Optional("resume"): str,
    }
)
@callback
def ws_embed_session(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Open an embed session for one panel, for as long as it is subscribed."""
    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    if entry is None or entry.domain != DOMAIN:
        connection.send_error(msg["id"], ERR_NOT_FOUND, "No such panel.")
        return
    if entry.state is not ConfigEntryState.LOADED:
        connection.send_error(msg["id"], ERR_NOT_LOADED, "The panel is not loaded.")
        return
    if connection.refresh_token_id is None:
        raise Unauthorized
    if live_ui_session(hass, entry.entry_id) is None:
        # Without a session that serves the sidebar the frame would stay blank;
        # refused, the sidebar shows why and asks again on its next refresh.
        snapshot = entry.runtime_data.coordinator.data
        mismatch = app_mismatch(snapshot.health) if snapshot else None
        connection.send_error(
            msg["id"],
            mismatch or ERR_PANEL_UNAVAILABLE,
            "The panel cannot be reached now.",
        )
        return
    session = async_get_embed_sessions(hass).open(
        connection,
        msg["id"],
        entry.entry_id,
        msg["language"],
        msg["theme"],
        msg.get("resume"),
    )
    connection.send_result(msg["id"], {"url": session.url})
    # The frontend's subscription helper drops a result, so the URL also
    # arrives as the subscription's first event.
    connection.send_message(
        event_message(msg["id"], {"kind": "opened", "url": session.url})
    )


# ---------------------------------------------------------------------------
# The embed view.


def _respond(status: int, **fields: Any) -> web.Response:
    response = web.Response(status=status, **fields)
    response.headers.update(SECURITY_HEADERS)
    return response


# A page asked for while the panel's session is down (it restarts with every app
# update) asks again shortly, so an open sidebar shows the panel once it is back
# instead of staying blank until another panel is chosen.
RETRY_SECONDS: Final = 3
# The page renders one session may have the panel working on at once. Its
# frame shows one page at a time, and a navigation it abandons ends that
# request (Core cancels a handler whose client went away), so a second covers a
# tab chosen while the last one is still cancelling. More are loads from
# outside the frame, and each would cost the panel a render.
MAX_PAGES_IN_FLIGHT: Final = 2


def _retry(session: EmbedSession, status: int = 503) -> web.Response:
    return _respond(
        status,
        body=(
            '<!doctype html><meta name="panel-assistant-wait" content="true">'
            # The sidebar cannot read a sandboxed document, so this one says so.
            # It may arrive before or after this document's load (WebKit).
            '<script>parent.postMessage({type:"panel-assistant-wait"},"*")</script>'
            f'<meta name="color-scheme" content="{session.theme}">'
            f'<meta http-equiv="refresh" content="{RETRY_SECONDS}">'
        ),
        content_type="text/html",
        headers={"Retry-After": str(RETRY_SECONDS)},
    )


def _hold(session: EmbedSession, status: int | None) -> web.Response:
    """Answer for a page whose bundle is not here: wait for it, or say it failed.

    The bare 502 is no page and no wait, so the sidebar shows its failure.
    """
    return _respond(502) if status == 502 else _retry(session)


# Every served page says, from its own load, that it is a page to show. The
# sidebar shows the frame on that message, never on the frame's load event:
# WebKit delivers the retry document's message after that document's load, so
# a load cannot tell a page from a retry document (Safari, 2026-10-24).
#
# A page the sidebar may keep as its current tab names itself in that message.
# The sidebar takes it only from its own frame's window, so the tab follows the
# frame's own navigation and a load of the link from anywhere else moves
# nothing in the administrator's sidebar.
#
# The page also answers when its sidebar asks, at a load of the frame, whether a
# page is there: WebKit fires that load for a jump to a card on the same page,
# which loads no document to say so. The answer carries the question's number.
def _ready_script(page: str | None) -> bytes:
    message: dict[str, str] = {"type": "panel-assistant-ready"}
    if page is not None:
        message["page"] = page
    return (
        b'<script>addEventListener("load",function(){parent.postMessage('
        + json.dumps(message, separators=(",", ":")).encode()
        + b',"*")});addEventListener("message",function(e){'
        b'if(e.source===parent&&parent!==window&&e.data&&e.data.type==="panel-assistant-here")'
        b'parent.postMessage({type:"panel-assistant-here",load:e.data.load},"*")})</script>'
    )


# A link a person follows from one of the panel's pages to another replaces the
# frame's document instead of adding a frame history entry, and tells the
# sidebar, which adds the one top-level entry Back returns through. A frame entry
# goes dead once the sidebar replaces its frame (another panel, All panels, a
# Home Assistant page and back), and Back then moves nothing on screen.
# Modified clicks, new windows, downloads, in-page anchors and anything outside
# the panel's pages keep the browser's own handling, and so does every link
# until the sidebar has said it takes moves (an older sidebar, or the page open
# in a tab of its own, never does).
_MOVE_SCRIPT: Final = (
    "<script>(function(){var ok=0;"
    'addEventListener("message",function(e){if(e.source===parent&&parent!==window'
    '&&e.data&&e.data.type==="panel-assistant-moves")ok=1});'
    'addEventListener("click",function(e){'
    'var p=e.composedPath?e.composedPath():[],a=null,i,u,b=%(prefix)s+"/",g;'
    'for(i=0;i<p.length;i++)if(p[i].tagName==="A"&&p[i].hasAttribute("href")){a=p[i];break}'
    "if(!ok||!a||e.defaultPrevented||e.button||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey"
    '||a.hasAttribute("download")||(a.target&&a.target!=="_self"))return;'
    "u=new URL(a.href);g=u.pathname.slice(b.length);"
    "if(u.origin!==location.origin||u.pathname.indexOf(b)!==0||%(pages)s.indexOf(g)<0"
    "||(u.hash&&u.pathname===location.pathname))return;"
    "e.preventDefault();"
    'parent.postMessage({type:"panel-assistant-move",page:g,anchor:u.hash.slice(1)},"*");'
    "location.replace(u.href)})})()</script>"
)


def _move_script(prefix: str) -> bytes:
    return (
        _MOVE_SCRIPT
        % {
            "prefix": json.dumps(prefix),
            "pages": json.dumps(list(PAGES), separators=(",", ":")),
        }
    ).encode()


def _page_body(
    page: bytes,
    shell: _PageShell,
    files: dict[str, bytes],
    prefix: str,
    tab: str | None,
) -> bytes | None:
    """The page as the frame gets it: whole, in the embed view, announcing itself.

    None when it cannot be whole: each file a browser would load must be here and
    named once, the way a panel's page names one.
    """
    named = [match[1] or match[2] for match in _FILE_TAG.finditer(page)]
    held = {path.encode(): data for path, data in files.items()}
    if named != shell.files or len(set(named)) != len(named) or set(named) - set(held):
        return None

    def put_in(match: re.Match[bytes]) -> bytes:
        if match[1] is None:
            return _style(held[match[2]])
        script = _ENDS_SCRIPT.sub(rb"\\x3C", held[match[1]])
        return b"<script>" + script + b"</script>"

    return (
        _FILE_TAG.sub(put_in, _rebase(page, prefix))
        + _style(files.get(FAILURE_STYLE, b""))
        + _ready_script(tab)
        + _move_script(prefix)
    )


def _style(css: bytes) -> bytes:
    return b"<style>" + _ENDS_STYLE.sub(rb"\\3C ", css) + b"</style>"


def _rebase(page: bytes, prefix: str) -> bytes:
    """Point the page's base element at the embed view, so its URLs stay inside."""
    at = page.find(BASE_ELEMENT, 0, BASE_WINDOW)
    if at < 0:
        return page
    return b"".join(
        (page[:at], f'<base href="{prefix}/">'.encode(), page[at + len(BASE_ELEMENT) :])
    )


class EmbedView(HomeAssistantView):
    """Serve a panel's own interface to the administrator who opened it.

    Nothing here opens a connection to the panel: pages come over its session,
    their files from the store, and blobs from the browser's own transfers.
    """

    url = EMBED_PREFIX + "/{token}/{path:.*}"
    name = "api:panel_assistant:embed"
    # The token is the credential, checked on every request below.
    requires_auth = False
    # A sandboxed page's requests come from origin "null", so its downloads and
    # uploads are cross-origin; the token, not the origin, admits them.
    cors_allowed = True

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the view."""
        self.hass = hass

    def _admit(self, token: str) -> tuple[EmbedSession, ConfigEntry] | None:
        if not _TOKEN.fullmatch(token):
            return None
        return async_get_embed_sessions(self.hass).admit(token)

    async def get(
        self, request: web.Request, token: str, path: str
    ) -> web.StreamResponse:
        """Serve a page, a picture or a download."""
        if (admitted := self._admit(token)) is None:
            return _respond(404)
        session, entry = admitted
        if path in ("profiles", "logs"):
            # A still-open frame can retain a link to a retired tab.
            return _respond(302, headers={"Location": session.url})
        if (name := PAGES.get(path)) is not None:
            return await self._page(request, session, entry, name)
        if path.endswith(".svg"):
            # A page looks right without its pictures, so these stay apart from it.
            picture = async_get_bundles(self.hass).files(entry).get(path)
            if picture is not None:
                return _respond(200, body=picture, content_type="image/svg+xml")
        if (match := BROWSER_BLOB.fullmatch(path)) is not None and (
            transfer := async_get_blobs(self.hass).claim(
                match[1], session.user_id, upload=False, entry_id=entry.entry_id
            )
        ) is not None:
            response = send(transfer)
            response.headers.update(SECURITY_HEADERS)
            return response
        return _respond(404)

    async def put(self, request: web.Request, token: str, path: str) -> web.Response:
        """Receive one browser upload into the slot ``blob.upload`` opened."""
        if (admitted := self._admit(token)) is None:
            return _respond(404)
        session, entry = admitted
        if (match := BROWSER_BLOB.fullmatch(path)) is None or (
            transfer := async_get_blobs(self.hass).claim(
                match[1], session.user_id, upload=True, entry_id=entry.entry_id
            )
        ) is None:
            return _respond(404)
        response = await receive(request, transfer)
        response.headers.update(SECURITY_HEADERS)
        return response

    async def _page(
        self,
        request: web.Request,
        session: EmbedSession,
        entry: ConfigEntry,
        name: str,
    ) -> web.Response:
        panel = live_ui_session(self.hass, entry.entry_id)
        if panel is None:
            return _retry(session)
        if session.pages_in_flight >= MAX_PAGES_IN_FLIGHT:
            return _retry(session, 429)
        session.pages_in_flight += 1
        try:
            return await self._render(request, session, entry, name, panel)
        finally:
            session.pages_in_flight -= 1

    async def _render(
        self,
        request: web.Request,
        session: EmbedSession,
        entry: ConfigEntry,
        name: str,
        panel: PanelSession,
    ) -> web.Response:
        bundles = async_get_bundles(self.hass)
        # Checked before the panel draws a page nobody would see, and again once
        # the page has named its build, which only the page knows after an update.
        if (status := bundles.page_status(entry, panel)) not in (None, 200):
            return _hold(session, status)
        args: dict[str, Any] = {"embed": session.embed_header}
        for key in ("lang", "ha_lang"):
            if (value := request.query.get(key)) and _valid_language(value):
                args[key] = value
        if (theme := request.query.get("theme")) in ("light", "dark"):
            args["theme"] = theme
        try:
            outcome, data = await async_manage(
                self.hass,
                panel,
                f"page.{name}",
                args,
                {"user": session.user_id, "connection": session.relay_id},
            )
        except HomeAssistantError:
            return _retry(session)
        if data is None and isinstance(outcome.result, str):
            data = outcome.result.encode()
        if live_ui_session(self.hass, entry.entry_id) is not panel:
            return _retry(session)
        if name != "info" and outcome.status == 404:
            return _respond(
                302, headers={"Location": f"{EMBED_PREFIX}/{session.token}/"}
            )
        if data is None or (outcome.outcome != OUTCOME_APPLIED and not outcome.status):
            return _respond(502)
        # A pure-Python parse of the whole page: in the executor, since a panel page
        # has no size bound below the session's transfer limit.
        shell = await self.hass.async_add_executor_job(_read_shell, data)
        # The session may have been replaced while the page was parsed.
        if live_ui_session(self.hass, entry.entry_id) is not panel:
            return _retry(session)
        if shell.build is not None:
            bundles.observe_build(entry, panel, shell.build)
        if (status := bundles.page_status(entry, panel)) != 200:
            return _hold(session, status)
        files = bundles.files(entry)
        tab: str | None = None
        if (outcome.status or 200) == 200:
            if name != "info" and shell.has_nav and not shell.active_tab:
                return _respond(
                    302, headers={"Location": f"{EMBED_PREFIX}/{session.token}/"}
                )
            tab = "" if name == "info" else name
        body = await self.hass.async_add_executor_job(
            _page_body, data, shell, files, f"{EMBED_PREFIX}/{session.token}", tab
        )
        if body is None:
            # Without one of its files a page looks broken: say it failed instead.
            return _respond(502)
        return _respond(
            outcome.status or 200,
            body=body,
            content_type="text/html",
            charset="utf-8",
        )


@callback
def async_setup_embed(hass: HomeAssistant) -> None:
    """Register both commands once for the domain; the sidebar registers the view."""
    async_get_embed_sessions(hass)
    websocket_api.async_register_command(hass, ws_embed_panels)
    websocket_api.async_register_command(hass, ws_embed_session)
    websocket_api.async_register_command(hass, ws_sidebar_updates)

    @callback
    def _user_removed(event: Event[Any]) -> None:
        user_id = event.data.get("user_id")
        if not isinstance(user_id, str):
            return
        async_get_embed_sessions(hass).end_user(user_id, REASON_USER_REMOVED)

    hass.bus.async_listen(EVENT_USER_REMOVED, _user_removed)
