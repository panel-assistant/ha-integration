"""One fleet log policy and one bounded delivery per panel, without a queue."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
from collections import deque
from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, datetime, tzinfo
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.components.websocket_api.messages import event_message
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.file import WriteError
from yarl import URL

from .const import DOMAIN
from .device import panel_display_name
from .transport import _panel_did
from .transport_protocol import CAPABILITY_UI_SUBSCRIBE, OUTCOME_APPLIED

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

    from .transport_sessions import PanelSession

DATA_PANEL_LOGS = "panel_logs"
_LOGGER = logging.getLogger(__name__)
_LEVELS = {
    2: logging.DEBUG,
    3: logging.DEBUG,
    4: logging.INFO,
    5: logging.WARNING,
    6: logging.ERROR,
    7: logging.CRITICAL,
}
_SEVERITIES = {2: 7, 3: 7, 4: 6, 5: 4, 6: 3, 7: 2}
# The All panels Logs tab shows what Panel Assistant received, from memory only.
# Per panel it keeps the newest 500 records and at most 256 KiB of message text,
# so ten panels hold under 3 MiB however long their lines are.
RING_RECORDS = 500
RING_BYTES = 256 * 1024
_RECORD_FIELDS = ("timestamp", "source", "priority", "tag", "pid", "message")
# While the destination is Off, an open Logs tab asks each managed panel for its
# lines over the session.
_LIVE_SOURCES = ("app", "system")
_LIVE_TIMEOUT = 3.0
_PRIORITIES = {"V": 2, "D": 3, "I": 4, "W": 5, "E": 6, "F": 7}
# The app's capture formats (LogCapture.kt): `threadtime`, and `long` with epoch
# seconds for the system log, one record per string as "header\nmessage".
_THREADTIME = re.compile(
    r"^(\d{2})-(\d{2})\s+(\d{2}):(\d{2}):(\d{2})\.(\d{1,9})\s+(\d+)\s+\d+\s+"
    r"([VDIWEF])\s+([^:\n]+): ?(.*)$",
    re.DOTALL,
)
_LONG_HEADER = re.compile(
    r"^\[\s*(\d+)\.(\d{1,9})\s+(\d+):\s*\d+\s+([VDIWEF])/([^\]\n]+?)\s*\]$"
)
_MAX_TAG = 128
_MAX_MESSAGE_BYTES = 8192


def parse_log_line(
    line: Any, source: str, now: datetime, zone: tzinfo
) -> dict[str, Any] | None:
    """One captured logcat line as a ring record, or None for a banner or fragment.

    Threadtime has no year or zone: the panel's zone is not known here, so the
    line is read in Home Assistant's zone and given the year nearest `now`, as
    the app itself does for its own records.
    """
    if not isinstance(line, str):
        return None
    header, _, rest = line.partition("\n")
    if long := _LONG_HEADER.match(header):
        seconds, fraction, pid, letter, tag = long.groups()
        moment = datetime.fromtimestamp(
            int(seconds) + int(fraction[:6].ljust(6, "0")) / 1e6, UTC
        )
        message = rest
    elif thread := _THREADTIME.match(line):
        month, day, hour, minute, second, fraction, pid, letter, tag, message = (
            thread.groups()
        )
        candidates = []
        for year in (now.year - 1, now.year, now.year + 1):
            try:
                candidates.append(
                    datetime(
                        year,
                        int(month),
                        int(day),
                        int(hour),
                        int(minute),
                        int(second),
                        int(fraction[:6].ljust(6, "0")),
                        tzinfo=zone,
                    )
                )
            except ValueError:
                continue
        if not candidates:
            return None
        moment = min(candidates, key=lambda value: abs(value - now))
    else:
        return None
    encoded = message.encode()
    if len(encoded) > _MAX_MESSAGE_BYTES:
        message = encoded[:_MAX_MESSAGE_BYTES].decode(errors="ignore")
    return {
        "timestamp": moment.astimezone(UTC).isoformat(timespec="milliseconds"),
        "source": source,
        "priority": _PRIORITIES[letter],
        "tag": tag.strip()[:_MAX_TAG],
        "pid": int(pid),
        "message": message,
    }


class _LiveLogs:
    """One panel source followed for open Logs tabs; a session relay target."""

    def __init__(self, session: PanelSession, source: str) -> None:
        self.session = session
        self.source = source
        self.command_id = secrets.token_urlsafe(24)
        # Its own origin per source: the panel keeps one logs subscription per owner.
        self.origin = {"user": session.user_id, "connection": self.command_id}
        self.backlog = True
        self.stopped = asyncio.Event()
        self.on_lines: Callable[[_LiveLogs, list[Any] | None], None] | None = None

    def update(self, observations: list[dict[str, Any]]) -> None:
        for observation in observations:
            if self.stopped.is_set() or observation.get("channel") != "logs":
                continue
            value = observation.get("value")
            known = observation.get("state") == "known" and isinstance(value, list)
            if self.on_lines is not None:
                self.on_lines(self, value if known else None)

    def session_ended(self) -> None:
        if self.on_lines is not None:
            self.on_lines(self, None)


def validate_policy(value: dict[str, Any]) -> dict[str, Any]:
    """Validate persisted and administrator-supplied fleet policy alike."""
    sources = value.get("sources")
    if not isinstance(sources, dict) or any(
        source not in {"app", "system"}
        or type(level) is not int
        or level not in _LEVELS
        for source, level in sources.items()
    ):
        raise vol.Invalid("invalid log sources")
    destination = value.get("destination")
    if destination is not None:
        if not isinstance(destination, dict):
            raise vol.Invalid("invalid log destination")
        protocol = destination.get("protocol")
        if protocol == "home_assistant":
            destination = {"protocol": "home_assistant"}
        elif isinstance(protocol, str) and protocol in {"udp", "tcp", "http"}:
            host, port = destination.get("host"), destination.get("port")
            if (
                not isinstance(host, str)
                or not host.strip()
                or len(host) > 2048
                or any(ord(c) < 32 for c in host)
                or type(port) is not int
                or not 1 <= port <= 65535
            ):
                raise vol.Invalid("invalid log endpoint")
            destination = {"protocol": protocol, "host": host.strip(), "port": port}
            if protocol == "http":
                _http_url(destination)
            elif any(c in host for c in "/@?# "):
                raise vol.Invalid("expected a syslog host")
        else:
            raise vol.Invalid("unknown log destination")
    result: dict[str, Any] = {"destination": destination, "sources": dict(sources)}
    also_home_assistant = value.get("also_home_assistant", False)
    if type(also_home_assistant) is not bool:
        raise vol.Invalid("invalid Home Assistant log choice")
    if (
        also_home_assistant
        and destination
        and destination["protocol"] != "home_assistant"
    ):
        result["also_home_assistant"] = True
    return result


def _http_url(destination: dict[str, Any]) -> URL:
    host = destination["host"]
    try:
        url = URL(host) if "://" in host else URL.build(scheme="http", host=host)
        if (
            url.scheme not in {"http", "https"}
            or not url.host
            or url.user
            or url.fragment
        ):
            raise ValueError
        return (
            url if url.explicit_port is not None else url.with_port(destination["port"])
        )
    except (ValueError, TypeError) as err:
        raise vol.Invalid("expected an HTTP endpoint") from err


class _ReceiptStore(Store[dict[str, Any]]):
    """Confirm a completed atomic write instead of Store's best-effort save."""

    confirmed: dict[str, Any] | None = None

    async def _async_write_data(self, data: dict[str, Any]) -> None:
        await super()._async_write_data(data)
        self.confirmed = data["data"]

    async def _save_immediate(self, data: dict[str, Any]) -> None:
        # Store defers stopping writes and swallows disk errors/read-only skips.
        # Neither is custody of a batch, so neither can authorize its ACK.
        if self.hass.state in {CoreState.stopping, CoreState.final_write}:
            raise OSError("Receipt storage is stopping")
        try:
            await super().async_save(data)
        except WriteError as err:
            # Core 2027.1 (#195133) raises a failed write instead of logging it.
            raise OSError(str(err)) from err
        if self.confirmed is not data:
            raise OSError("Receipt storage did not complete the write")

    async def async_save(self, data: dict[str, Any]) -> None:
        # Keep the router's receipt lock until an already submitted executor
        # write finishes. Cancellation must not let an older write race a retry.
        task = self.hass.async_create_task(
            self._save_immediate(data), f"{DOMAIN} log receipt write", eager_start=False
        )
        cancellation = None
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError as err:
                cancellation = err
        task.result()
        if cancellation is not None:
            raise cancellation


class PanelLogRouter:
    """Deliver panel log batches; delivery tasks retain no queue or retry state."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.receipt_store = _ReceiptStore(
            hass, 1, f"{DOMAIN}.panel_log_receipts", atomic_writes=True
        )
        self.receipts: dict[str, Any] = {}
        self._receipt_lock = asyncio.Lock()
        self.busy: set[str] = set()
        # Reception order, independent of panel clocks, lets each viewer keep Clear
        # local and bounded across backlog replay. A new router starts a new epoch.
        self.epoch = uuid4().hex
        self._sequence = 0
        self._recent: dict[str, deque[dict[str, Any]]] = {}
        self._recent_bytes: dict[str, int] = {}
        self._recent_identity: dict[str, str] = {}
        self._listeners: set[Callable[[list[dict[str, Any]]], None]] = set()
        self._viewers = 0
        self._live: dict[tuple[str, str], _LiveLogs] = {}
        # A session that refused a source is not asked for it again.
        self._refused: set[tuple[str, str]] = set()
        # Per panel source, the newest instant kept and the lines kept at it.
        self._newest: dict[tuple[str, str], tuple[datetime, frozenset[Any]]] = {}

    async def async_load(self) -> None:
        """Restore durable receipts; policy remains a shared setting."""
        self.receipts = await self.receipt_store.async_load() or {}

    @property
    def policy(self) -> dict[str, Any]:
        """The one fleet policy, kept with the other shared settings."""
        from .shared_settings import async_get_shared_settings

        return async_get_shared_settings(self.hass).logs

    async def async_configure(self, policy: dict[str, Any]) -> None:
        """Save once for the fleet; shared settings deliver it to each panel."""
        from .shared_settings import async_get_shared_settings
        from .transport_sessions import async_sidebar_changed

        await async_get_shared_settings(self.hass).async_set_logs(policy)
        async_sidebar_changed(self.hass, "logs")

    @callback
    def sources(self) -> dict[str, int]:
        """An unset destination never asks a panel to send logs."""
        return dict(self.policy["sources"]) if self.policy["destination"] else {}

    @callback
    def saved_sinks(self) -> dict[str, dict[str, Any]]:
        """Offer only live granted panels' saved destinations while unset."""
        from .transport_sessions import async_get_sessions

        if self.policy["destination"] is not None:
            return {}
        sessions = async_get_sessions(self.hass)
        return {
            session.did: dict(session.saved_log_sink)
            for entry in self.hass.config_entries.async_entries(DOMAIN)
            if (session := sessions.get(entry.entry_id)) is not None
            and "logs" in session.capabilities
            and session.saved_log_sink is not None
        }

    @callback
    def remember(self, entry_id: str, did: str, records: list[dict[str, Any]]) -> None:
        """Keep the newest records per panel and hand them to open Logs tabs."""
        if not records:
            return
        entry = self.hass.config_entries.async_get_entry(entry_id)
        # A reliable delivery can finish after this entry adopted a new installation.
        if entry is None or _panel_did(entry) != did:
            return
        if self._recent_identity.get(entry_id) != did:
            self._recent.pop(entry_id, None)
            self._recent_bytes.pop(entry_id, None)
        self._recent_identity[entry_id] = did
        ring = self._recent.setdefault(entry_id, deque())
        size = self._recent_bytes.get(entry_id, 0)
        kept = []
        for item in records:
            self._sequence += 1
            record = {
                "entry_id": entry_id,
                "sequence": self._sequence,
                **{k: item[k] for k in _RECORD_FIELDS},
            }
            ring.append(record)
            size += len(record["message"].encode())
            kept.append(record)
        while len(ring) > RING_RECORDS or size > RING_BYTES:
            size -= len(ring.popleft()["message"].encode())
        self._recent_bytes[entry_id] = size
        for listener in list(self._listeners):
            listener(kept)

    @callback
    def backlog(self) -> list[dict[str, Any]]:
        """Every attached panel's kept records, oldest first per panel."""
        attached = {
            entry.entry_id for entry in self.hass.config_entries.async_entries(DOMAIN)
        }
        for entry_id in set(self._recent) - attached:
            del self._recent[entry_id]
            self._recent_bytes.pop(entry_id, None)
            self._recent_identity.pop(entry_id, None)
        return [record for ring in self._recent.values() for record in ring]

    @callback
    def recent_app_warnings(self, entry: ConfigEntry) -> dict[str, Any]:
        """Return bounded, already held warnings for this panel's current identity."""
        records = self._recent.get(entry.entry_id)
        if not records or self._recent_identity.get(entry.entry_id) != _panel_did(
            entry
        ):
            return {
                "status": "unavailable",
                "reason": "No recent panel warnings are available.",
            }
        lines: list[str] = []
        budget = 16 * 1024
        truncated = False
        for item in reversed(records):
            if item["source"] != "app" or item["priority"] < 5:
                continue
            line = f"{item['timestamp']} {_one_line(_forward_message(item))}"
            encoded = line.encode("utf-8")
            if len(encoded) >= budget:
                truncated = True
                if not lines:
                    lines.append(encoded[:budget].decode("utf-8", errors="ignore"))
                break
            lines.append(line)
            budget -= len(encoded) + 1
        if not lines:
            return {
                "status": "unavailable",
                "reason": "No recent panel warnings are available.",
            }
        return {
            "status": "captured",
            "lines": list(reversed(lines)),
            "truncated": truncated,
        }

    @callback
    def listen(
        self, listener: Callable[[list[dict[str, Any]]], None]
    ) -> Callable[[], None]:
        """Call `listener` with each batch of newly kept records until removed."""
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    @callback
    def view(self) -> Callable[[], None]:
        """Count one open Logs tab until the returned callable is called."""
        self._viewers += 1
        self.reconcile()
        closed = False

        @callback
        def close() -> None:
            nonlocal closed
            if not closed:
                closed = True
                self._viewers -= 1
                self.reconcile()

        return close

    @callback
    def reconcile(self) -> None:
        """Follow every managed panel's sources exactly while Off and viewed."""
        from .transport_sessions import async_get_sessions, session_manages

        wanted: dict[tuple[str, str], PanelSession] = {}
        if self._wants_live():
            sessions = async_get_sessions(self.hass)
            for entry in self.hass.config_entries.async_entries(DOMAIN):
                session = sessions.get(entry.entry_id)
                if (
                    session is None
                    or not session_manages(session)
                    or CAPABILITY_UI_SUBSCRIBE not in session.capabilities
                ):
                    continue
                for source in _LIVE_SOURCES:
                    if (session.token, source) not in self._refused:
                        wanted[(entry.entry_id, source)] = session
        else:
            # A later viewing asks again what a panel refused this time.
            self._refused.clear()
        for key, live in list(self._live.items()):
            if wanted.get(key) is not live.session:
                self._stop(live)
        for key, session in wanted.items():
            if key not in self._live:
                live = _LiveLogs(session, key[1])
                live.on_lines = self._live_lines
                session.ui_relays[live.command_id] = [live]
                self._live[key] = live
                # Not eager: a session opens before its hello result is sent.
                self.hass.async_create_background_task(
                    self._follow(live), f"{DOMAIN} live panel logs", eager_start=False
                )

    @callback
    def _wants_live(self) -> bool:
        """Someone is viewing and the policy, as it stands now, has no destination."""
        return bool(self._viewers) and self.policy["destination"] is None

    @callback
    def _stop(self, live: _LiveLogs) -> None:
        live.stopped.set()
        key = (live.session.entry_id, live.source)
        if self._live.get(key) is live:
            del self._live[key]
        live.session.ui_relays.pop(live.command_id, None)

    @callback
    def _live_lines(self, live: _LiveLogs, lines: list[Any] | None) -> None:
        if live.stopped.is_set():
            return
        if lines is None:
            # The panel has no such log now, or the session ended.
            self._refused.add((live.session.token, live.source))
            self._stop(live)
            return
        key = (live.session.entry_id, live.source)
        now = dt_util.now()
        zone = dt_util.get_default_time_zone()
        records = [
            record
            for line in lines
            if (record := parse_log_line(line, live.source, now, zone)) is not None
        ]
        # Each subscription starts with the panel's backlog; what this router
        # already kept from an earlier one is not kept twice.
        newest = self._newest.get(key)
        if live.backlog and newest is not None:
            records = [r for r in records if _unseen(r, newest)]
        live.backlog = False
        if records:
            last = max(_moment(r["timestamp"]) for r in records)
            if newest is not None and last == newest[0]:
                seen = set(newest[1])
            elif newest is None or last > newest[0]:
                seen = set()
            else:
                seen = None
            if seen is not None:
                seen.update(
                    _identity(r) for r in records if _moment(r["timestamp"]) == last
                )
                self._newest[key] = (last, frozenset(seen))
            self.remember(live.session.entry_id, live.session.did, records)

    async def _follow(self, live: _LiveLogs) -> None:
        from .ui_relay import async_manage

        session = live.session
        if live.stopped.is_set():
            return  # Released before this deferred follow ran: nothing to ask for.
        if not self._wants_live():
            # The policy changed before this ran and its save has not reconciled yet.
            self._stop(live)
            return
        applied = False
        try:
            async with asyncio.timeout(_LIVE_TIMEOUT):
                outcome, _ = await async_manage(
                    self.hass,
                    session,
                    "subscribe",
                    {"family": "logs", "source": live.source},
                    live.origin,
                    command_id=live.command_id,
                )
            applied = outcome.outcome == OUTCOME_APPLIED
        except HomeAssistantError, TimeoutError:
            pass
        if not applied and not live.stopped.is_set():
            self._refused.add((session.token, live.source))
            self._stop(live)
        await live.stopped.wait()
        # The command ID remains the handle even when the subscribe answer was lost;
        # a session that has ended refuses the call.
        try:
            async with asyncio.timeout(_LIVE_TIMEOUT):
                await async_manage(
                    self.hass,
                    session,
                    "unsubscribe",
                    {"subscription": live.command_id},
                    live.origin,
                )
        except HomeAssistantError, TimeoutError:
            pass

    @callback
    def panel_logs(self, entry_id: str) -> str:
        """Whether one panel sends its logs to Panel Assistant now, or why not."""
        from .transport_sessions import async_get_sessions

        if self.policy["destination"] is None:
            return "off"
        session = async_get_sessions(self.hass).get(entry_id)
        if session is None:
            return "not_connected"
        if "logs" not in session.capabilities:
            return "not_offered"
        # A change reaches a live grant in its session or by a reconnect.
        return "sending"

    @callback
    def accept(self, session: PanelSession, msg: dict[str, Any]) -> None:
        """Claim custody synchronously so successive socket callbacks cannot queue."""
        connection = session.connection
        if "logs" not in session.capabilities:
            connection.send_error(
                msg["id"], "logs_not_granted", "Logs were not granted."
            )
            return
        if session.log_stream is not None:
            if msg.get("stream") != session.log_stream or "sequence" not in msg:
                connection.send_error(
                    msg["id"],
                    "log_stream_mismatch",
                    "Expected the granted log stream and sequence.",
                )
                return
        elif any(key in msg for key in ("stream", "sequence", "drops")):
            connection.send_error(
                msg["id"], "logs_not_granted", "Reliable logs were not granted."
            )
            return
        if session.did in self.busy:
            connection.send_error(msg["id"], "log_busy", "A log batch is outstanding.")
            return
        self.busy.add(session.did)
        # Panels send batches continuously; a tracked task would hold startup's wait.
        self.hass.async_create_background_task(
            self._deliver(session, msg, deepcopy(self.policy)),
            f"{DOMAIN} panel logs",
            eager_start=False,
        )

    def _current(self, session: PanelSession) -> bool:
        from .transport_sessions import async_get_sessions

        return (
            async_get_sessions(self.hass).for_request(session.token, session.connection)
            is session
        )

    async def _deliver(
        self,
        session: PanelSession,
        msg: dict[str, Any],
        policy: dict[str, Any],
    ) -> None:
        destination = policy["destination"]
        reliable = session.log_stream is not None
        receipt = self.receipts.get(session.did, {})
        if (
            reliable
            and self._current(session)
            and receipt.get("stream") == session.log_stream
            and msg["sequence"] <= receipt.get("sequence", 0)
        ):
            try:
                session.connection.send_result(
                    msg["id"],
                    {
                        "accepted": 0,
                        "dropped": 0,
                        "stream": session.log_stream,
                        "sequence": msg["sequence"],
                        "duplicate": True,
                    },
                )
            finally:
                self.busy.discard(session.did)
            return
        records = [
            record
            for record in msg["records"]
            if record["source"] in session.log_sources
            and record["priority"] >= session.log_sources[record["source"]]
        ]
        delivery_records = records
        if msg["dropped"]:
            delivery_records = [
                *records,
                {
                    "timestamp": dt_util.utcnow().isoformat(),
                    "source": "app",
                    "priority": 5,
                    "tag": "PanelLogs",
                    "pid": 0,
                    "message": (
                        f"Panel dropped {msg['dropped']} log records before this batch."
                        + (
                            f" spool_overflow={msg['drops']['spool_overflow']}"
                            if msg.get("drops", {}).get("spool_overflow")
                            else ""
                        )
                    ),
                },
            ]
        reply_timer = None
        failed = False

        def fail() -> None:
            nonlocal failed
            if not failed and self._current(session):
                failed = True
                session.connection.send_error(
                    msg["id"],
                    "log_delivery_failed",
                    "Log delivery could not be confirmed.",
                )

        try:
            if not reliable and self._current(session):
                self.remember(session.entry_id, session.did, delivery_records)
            async with asyncio.timeout(10):
                if not self._current(session) or (reliable and destination is None):
                    return
                if delivery_records and destination is not None:
                    if destination["protocol"] == "home_assistant" or policy.get(
                        "also_home_assistant"
                    ):
                        self._write_ha(session, delivery_records)
                    if destination[
                        "protocol"
                    ] != "home_assistant" and not await self._forward(
                        session, destination, delivery_records
                    ):
                        return
            if reliable:
                # Destination submission cannot be atomic with this Store. Persist
                # before ACK even when delivery completed after the socket closed.
                # After up to 10 s of delivery, reserve 2 s of the panel's 15 s
                # wait for transport. Bound the reply, not the atomic write:
                # keep the panel busy until it is safe to check for duplicates.
                reply_timer = self.hass.loop.call_later(3, fail)
                async with self._receipt_lock:
                    receipts = {
                        **self.receipts,
                        session.did: {
                            "stream": session.log_stream,
                            "sequence": msg["sequence"],
                        },
                    }
                    started = self.hass.loop.time()
                    try:
                        await self.receipt_store.async_save(receipts)
                    finally:
                        if self.receipt_store.confirmed is receipts:
                            self.receipts = receipts
                        elapsed = self.hass.loop.time() - started
                        if elapsed >= 3:
                            _LOGGER.debug("Panel log receipt save took %.2f s", elapsed)
                self.remember(session.entry_id, session.did, delivery_records)
            if not failed and self._current(session):
                result: dict[str, Any] = {
                    "accepted": len(records),
                    "dropped": msg["dropped"],
                }
                if reliable:
                    result.update(stream=session.log_stream, sequence=msg["sequence"])
                session.connection.send_result(msg["id"], result)
        except Exception:
            # The target may include credentials; never log its URL or exception.
            fail()
        finally:
            if reply_timer is not None:
                reply_timer.cancel()
            self.busy.discard(session.did)

    def _write_ha(self, session: PanelSession, records: list[dict[str, Any]]) -> None:
        logger = logging.getLogger(
            f"custom_components.panel_assistant.panel.{session.did}"
        )
        entry = self.hass.config_entries.async_get_entry(session.entry_id)
        name = (
            panel_display_name(self.hass, entry) if entry is not None else session.did
        )
        for item in records:
            level = _LEVELS[item["priority"]]
            if not logger.isEnabledFor(level):
                continue
            record = logger.makeRecord(
                logger.name,
                level,
                __file__,
                0,
                _one_line(
                    f"[{name}] {item['timestamp']} {item['source']} "
                    f"{item['tag']}({item['pid']}): {item['message']}"
                ),
                (),
                None,
                extra={
                    f"panel_{key}": item[key]
                    for key in ("timestamp", "source", "tag", "pid")
                },
            )
            timestamp = dt_util.parse_datetime(item["timestamp"])
            assert timestamp is not None
            record.created = timestamp.timestamp()
            record.msecs = (record.created - int(record.created)) * 1000
            logger.handle(record)

    async def _forward(
        self,
        session: PanelSession,
        destination: dict[str, Any],
        records: list[dict[str, Any]],
    ) -> bool:
        protocol = destination["protocol"]
        if protocol == "http":
            data = "".join(
                json.dumps(
                    {
                        "timestamp": item["timestamp"],
                        "host": session.did,
                        "app": "ha-paneld",
                        "versionCode": session.app_version_code,
                        "package": session.app_package,
                        "message": _forward_message(item),
                    },
                    ensure_ascii=False,
                )
                + "\n"
                for item in records
            ).encode()
            async with async_get_clientsession(self.hass).post(
                _http_url(destination),
                data=data,
                headers={"Content-Type": "application/x-ndjson"},
                allow_redirects=False,
            ) as response:
                if not 200 <= response.status < 300:
                    raise OSError("log receiver refused")
            return True
        frames = [_syslog(session, item).encode() for item in records]
        if protocol == "udp":
            transport, _ = await self.hass.loop.create_datagram_endpoint(
                asyncio.DatagramProtocol,
                remote_addr=(destination["host"], destination["port"]),
            )
            try:
                if not self._current(session):
                    return False
                for frame in frames:
                    transport.sendto(frame)
            finally:
                transport.close()
        else:
            _, writer = await asyncio.open_connection(
                destination["host"], destination["port"]
            )
            try:
                if not self._current(session):
                    return False
                writer.writelines(frames)
                await writer.drain()
            finally:
                writer.close()
                async with asyncio.timeout(1):
                    await writer.wait_closed()
        return True


def _moment(timestamp: str) -> datetime:
    parsed = dt_util.parse_datetime(timestamp)
    assert parsed is not None
    return parsed


def _identity(record: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(record[key] for key in _RECORD_FIELDS)


def _unseen(record: dict[str, Any], newest: tuple[datetime, frozenset[Any]]) -> bool:
    moment = _moment(record["timestamp"])
    return moment > newest[0] or (
        moment == newest[0] and _identity(record) not in newest[1]
    )


def _one_line(text: str) -> str:
    """Keep a panel's text on one log line: it never starts a forged entry."""
    if "\n" in text or "\r" in text:
        return text.replace("\\", "\\\\").replace("\r", "\\r").replace("\n", "\\n")
    return text


def _forward_message(item: dict[str, Any]) -> str:
    letter = {2: "V", 3: "D", 4: "I", 5: "W", 6: "E", 7: "F"}[item["priority"]]
    return f"{item['source']} {letter}/{item['tag']}({item['pid']}): {item['message']}"


def _syslog(session: PanelSession, item: dict[str, Any]) -> str:
    message = _one_line(_forward_message(item))
    package = (
        session.app_package.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("]", "\\]")
    )
    return (
        f"<{8 + _SEVERITIES[item['priority']]}>1 {item['timestamp']} "
        f"{session.did} ha-paneld - - "
        f'[hapaneld@32473 versionCode="{session.app_version_code}" '
        f'package="{package}"] {message}\n'
    )


@callback
def async_get_log_router(hass: HomeAssistant) -> PanelLogRouter:
    """Return the installation-wide router initialized during domain setup."""
    router: PanelLogRouter = hass.data[DOMAIN][DATA_PANEL_LOGS]
    return router


def _panel_title(hass: HomeAssistant, entry_id: str) -> str:
    entry = hass.config_entries.async_get_entry(entry_id)
    return panel_display_name(hass, entry) if entry is not None else entry_id


def _policy_view(hass: HomeAssistant, router: PanelLogRouter) -> dict[str, Any]:
    """The policy card's values, its saved destinations and each panel's state."""
    policy = router.policy
    destination = policy["destination"] or {}
    sources = policy["sources"]
    entries = sorted(
        hass.config_entries.async_entries(DOMAIN),
        key=lambda entry: (panel_display_name(hass, entry).casefold(), entry.entry_id),
    )
    sessions_by_did = {
        did: entry.entry_id
        for entry in entries
        for did in [_session_did(hass, entry.entry_id)]
        if did is not None
    }
    return {
        "policy": {
            "destination": destination.get("protocol", "none"),
            "host": destination.get("host", ""),
            "port": destination.get("port", 514),
            "app_level": sources.get("app", 5),
            "system_level": sources.get("system", 0),
            "also_home_assistant": policy.get("also_home_assistant", False),
        },
        "saved": [
            {
                "did": did,
                "panel": _panel_title(hass, sessions_by_did.get(did, did)),
                **sink,
            }
            for did, sink in router.saved_sinks().items()
        ],
        "panels": [
            {
                "entry_id": entry.entry_id,
                "title": panel_display_name(hass, entry),
                "logs": router.panel_logs(entry.entry_id),
            }
            for entry in entries
        ],
    }


def _session_did(hass: HomeAssistant, entry_id: str) -> str | None:
    from .transport_sessions import async_get_sessions

    session = async_get_sessions(hass).get(entry_id)
    return None if session is None else session.did


_LEVEL = vol.All(int, vol.In(tuple(_LEVELS)))


@require_admin
@websocket_command({vol.Required("type"): "panel_assistant/fleet_log_policy"})
@callback
def ws_fleet_log_policy(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Show the one log policy that applies to every panel."""
    connection.send_result(msg["id"], _policy_view(hass, async_get_log_router(hass)))


@require_admin
@websocket_command(
    {
        vol.Required("type"): "panel_assistant/fleet_log_policy/set",
        vol.Required("destination"): vol.All(str, vol.Length(max=128)),
        vol.Optional("host", default=""): vol.All(str, vol.Length(max=2048)),
        vol.Optional("port", default=514): vol.All(int, vol.Range(min=1, max=65535)),
        vol.Required("app_level"): _LEVEL,
        vol.Required("system_level"): vol.Any(0, _LEVEL),
        vol.Optional("also_home_assistant", default=False): bool,
    }
)
@async_response
async def ws_fleet_log_policy_set(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Save the fleet log policy; panels holding logs renegotiate their grant."""
    router = async_get_log_router(hass)
    choice = msg["destination"]
    sink: dict[str, Any] | None = None
    if choice.startswith("saved:"):
        sink = router.saved_sinks().get(choice.removeprefix("saved:"))
        if sink is None:
            connection.send_error(
                msg["id"], "log_sink_unavailable", "That saved destination is gone."
            )
            return
    elif choice != "none":
        sink = {"protocol": choice}
        if choice in {"udp", "tcp", "http"}:
            host = msg["host"].strip()
            if not host:
                connection.send_error(
                    msg["id"], "log_host_required", "Enter a host or HTTP URL."
                )
                return
            sink.update(host=host, port=msg["port"])
    sources = {"app": msg["app_level"]}
    if msg["system_level"]:
        sources["system"] = msg["system_level"]
    policy: dict[str, Any] = {"destination": sink, "sources": sources}
    if sink is not None and msg["also_home_assistant"]:
        policy["also_home_assistant"] = True
    try:
        await router.async_configure(policy)
    except vol.Invalid:
        connection.send_error(
            msg["id"], "log_destination_invalid", "Check the host, URL and port."
        )
        return
    connection.send_result(msg["id"], _policy_view(hass, router))


@require_admin
@websocket_command({vol.Required("type"): "panel_assistant/fleet_logs"})
@callback
def ws_fleet_logs(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Send every panel's kept records, then each new batch, until unsubscribed."""
    router = async_get_log_router(hass)

    @callback
    def send(kind: str, records: list[dict[str, Any]]) -> None:
        titles: dict[str, str] = {}
        connection.send_message(
            event_message(
                msg["id"],
                {
                    "kind": kind,
                    "epoch": router.epoch,
                    "records": [
                        {
                            "entry_id": record["entry_id"],
                            "sequence": record["sequence"],
                            "panel": titles.setdefault(
                                record["entry_id"],
                                _panel_title(hass, record["entry_id"]),
                            ),
                            **{key: record[key] for key in _RECORD_FIELDS},
                        }
                        for record in records
                    ],
                },
            )
        )

    stop_listening = router.listen(lambda records: send("records", records))
    stop_viewing = router.view()

    @callback
    def unsubscribe() -> None:
        stop_listening()
        stop_viewing()

    connection.subscriptions[msg["id"]] = unsubscribe
    connection.send_result(msg["id"])
    send("backlog", router.backlog())


async def async_setup_panel_logs(hass: HomeAssistant) -> None:
    """Load fleet settings before the transport accepts hello."""
    from .shared_settings import async_setup_shared_settings

    await async_setup_shared_settings(hass)
    router = PanelLogRouter(hass)
    await router.async_load()
    hass.data.setdefault(DOMAIN, {})[DATA_PANEL_LOGS] = router
    from .transport_sessions import SIDEBAR_SESSION, SIGNAL_SIDEBAR

    @callback
    def changed(_entry_id: str | None, topic: str | None) -> None:
        # A panel connecting or leaving, or the policy changing, while viewed.
        if topic in {SIDEBAR_SESSION, "logs"} and (router._viewers or router._live):
            router.reconcile()

    async_dispatcher_connect(hass, SIGNAL_SIDEBAR, changed)
    websocket_api.async_register_command(hass, ws_fleet_log_policy)
    websocket_api.async_register_command(hass, ws_fleet_log_policy_set)
    websocket_api.async_register_command(hass, ws_fleet_logs)
