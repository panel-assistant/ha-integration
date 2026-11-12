"""One fleet log policy and one bounded delivery per panel, without a queue."""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from collections.abc import Callable
from copy import deepcopy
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
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from yarl import URL

from .const import DOMAIN
from .device import panel_display_name

if TYPE_CHECKING:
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
        await super().async_save(data)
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
    """Store fleet settings; delivery tasks retain no queue or retry state."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.panel_logs")
        self.receipt_store = _ReceiptStore(
            hass, 1, f"{DOMAIN}.panel_log_receipts", atomic_writes=True
        )
        self.receipts: dict[str, Any] = {}
        self._receipt_lock = asyncio.Lock()
        self.policy: dict[str, Any] = {"destination": None, "sources": {"app": 5}}
        self.busy: set[str] = set()
        # Reception order, independent of panel clocks, lets each viewer keep Clear
        # local and bounded across backlog replay. A new router starts a new epoch.
        self.epoch = uuid4().hex
        self._sequence = 0
        self._recent: dict[str, deque[dict[str, Any]]] = {}
        self._recent_bytes: dict[str, int] = {}
        self._listeners: set[Callable[[list[dict[str, Any]]], None]] = set()

    async def async_load(self) -> None:
        """Restore the single policy before a panel can obtain a grant."""
        self.receipts = await self.receipt_store.async_load() or {}
        raw = await self.store.async_load()
        if raw is not None:
            try:
                self.policy = validate_policy(raw)
            except vol.Invalid, AttributeError:
                _LOGGER.warning("Ignoring invalid saved panel log policy")

    async def async_configure(self, policy: dict[str, Any]) -> None:
        """Save once for the fleet, then revoke old grants for renegotiation."""
        from .transport_sessions import async_get_sessions

        policy = validate_policy(policy)
        await self.store.async_save(policy)
        self.policy = deepcopy(policy)
        sessions = async_get_sessions(self.hass)
        for entry in self.hass.config_entries.async_entries(DOMAIN):
            if (
                session := sessions.get(entry.entry_id)
            ) is not None and "logs" in session.capabilities:
                sessions.close(session, "log_policy_changed")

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
    def remember(self, entry_id: str, records: list[dict[str, Any]]) -> None:
        """Keep the newest records per panel and hand them to open Logs tabs."""
        if not records:
            return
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
        return [record for ring in self._recent.values() for record in ring]

    @callback
    def listen(
        self, listener: Callable[[list[dict[str, Any]]], None]
    ) -> Callable[[], None]:
        """Call `listener` with each batch of newly kept records until removed."""
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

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
        # A policy change closes every session holding logs, so a live grant is current.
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
        self.hass.async_create_task(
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
        try:
            if not reliable and self._current(session):
                self.remember(session.entry_id, delivery_records)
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
                async with self._receipt_lock:
                    receipts = {
                        **self.receipts,
                        session.did: {
                            "stream": session.log_stream,
                            "sequence": msg["sequence"],
                        },
                    }
                    try:
                        await self.receipt_store.async_save(receipts)
                    finally:
                        if self.receipt_store.confirmed is receipts:
                            self.receipts = receipts
                self.remember(session.entry_id, delivery_records)
            if self._current(session):
                result: dict[str, Any] = {
                    "accepted": len(records),
                    "dropped": msg["dropped"],
                }
                if reliable:
                    result.update(stream=session.log_stream, sequence=msg["sequence"])
                session.connection.send_result(msg["id"], result)
        except Exception:
            # The target may include credentials; never log its URL or exception.
            if self._current(session):
                session.connection.send_error(
                    msg["id"],
                    "log_delivery_failed",
                    "The log destination did not accept this batch.",
                )
        finally:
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
                f"[{name}] {item['timestamp']} {item['source']} "
                f"{item['tag']}({item['pid']}): {item['message']}",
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


def _forward_message(item: dict[str, Any]) -> str:
    letter = {2: "V", 3: "D", 4: "I", 5: "W", 6: "E", 7: "F"}[item["priority"]]
    return f"{item['source']} {letter}/{item['tag']}({item['pid']}): {item['message']}"


def _syslog(session: PanelSession, item: dict[str, Any]) -> str:
    message = _forward_message(item)
    if "\n" in message or "\r" in message:
        message = (
            message.replace("\\", "\\\\").replace("\r", "\\r").replace("\n", "\\n")
        )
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

    connection.subscriptions[msg["id"]] = router.listen(
        lambda records: send("records", records)
    )
    connection.send_result(msg["id"])
    send("backlog", router.backlog())


async def async_setup_panel_logs(hass: HomeAssistant) -> None:
    """Load fleet settings before the transport accepts hello."""
    router = PanelLogRouter(hass)
    await router.async_load()
    hass.data.setdefault(DOMAIN, {})[DATA_PANEL_LOGS] = router
    websocket_api.async_register_command(hass, ws_fleet_log_policy)
    websocket_api.async_register_command(hass, ws_fleet_log_policy_set)
    websocket_api.async_register_command(hass, ws_fleet_logs)
