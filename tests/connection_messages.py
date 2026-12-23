"""The messages the app and Panel Assistant exchange, as both repositories hold them.

``fixtures/connection_messages_v5.json`` is byte-identical in the app's
``app/src/test/resources/panel-assistant-contract``. It lists full and minimal
examples of every message, and each repository's tests compare its own code with
them. To change a message, change the file and its digest in both repositories.
"""

import json
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from homeassistant.components.websocket_api.connection import ActiveConnection

CONTRACT_FILE = Path(__file__).parent / "fixtures" / "connection_messages_v5.json"
MESSAGES: dict[str, Any] = json.loads(CONTRACT_FILE.read_text(encoding="utf-8"))
PREFIX = "panel_assistant/"
PANEL_COMMANDS = {body["type"] for body in MESSAGES["panel_sends"].values()}


def _paths(kind: str, value: Any, path: str = "") -> Iterator[str]:
    """Name every field in a message, leaving out what an open object holds."""
    if f"{kind}: {path}" in MESSAGES["open_objects"]:
        return
    if isinstance(value, dict):
        for key, item in value.items():
            here = f"{path}.{key}" if path else key
            yield here
            yield from _paths(kind, item, here)
    elif isinstance(value, list):
        for item in value:
            yield from _paths(kind, item, path)


@cache
def _fields(kind: str) -> tuple[frozenset[str], frozenset[str]]:
    """Return the fields a message may carry and those it always carries."""
    examples = [
        frozenset(_paths(kind, body))
        for body in MESSAGES["home_assistant_sends"].get(kind, [{}])
    ]
    return frozenset().union(*examples), examples[0].intersection(*examples)


def differences(kind: str, body: Any) -> list[str]:
    """Say how a message Panel Assistant sent differs from the shared file."""
    known, required = _fields(kind)
    sent = frozenset(_paths(kind, body))
    found = [f"{kind}: unlisted field {path}" for path in sorted(sent - known)]
    found += [f"{kind}: missing field {path}" for path in sorted(required - sent)]
    # An operation with an origin is the panel's own page asking its own panel.
    if (
        kind == "manage"
        and "origin" not in body
        and body["op"] not in MESSAGES["manage_operations"]
    ):
        found.append(f"manage: unlisted operation {body['op']}")
    return found


def watch(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Compare everything sent to a panel with the shared file, as it is sent."""
    found: list[str] = []
    asked: dict[tuple[ActiveConnection, int], str] = {}
    connect = ActiveConnection.__init__
    handle = ActiveConnection.async_handle

    def check(connection: ActiveConnection, message: Any) -> None:
        if isinstance(message, bytes):
            message = json.loads(message)
        if not isinstance(message, dict):
            return
        request = asked.get((connection, message.get("id", 0)))
        if request is None:
            return
        if message["type"] == "event":
            body = message["event"]
            if body["kind"] not in MESSAGES["home_assistant_sends"]:
                found.append(f"{body['kind']}: unlisted message")
            else:
                found.extend(differences(body["kind"], body))
        elif message["type"] == "result" and message["success"]:
            found.extend(differences(f"reply to {request}", message["result"]))

    def init(
        self: ActiveConnection,
        logger: Any,
        hass: Any,
        send: Any,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        def checked(message: Any) -> None:
            check(self, message)
            send(message)

        connect(self, logger, hass, checked, *args, **kwargs)

    def async_handle(self: ActiveConnection, msg: Any) -> None:
        if isinstance(msg, dict) and msg.get("type") in PANEL_COMMANDS:
            request = msg["type"].removeprefix(PREFIX)
            if request == "ha_read":
                request = f"{request} {msg.get('kind')}"
            asked[self, msg.get("id", 0)] = request
        handle(self, msg)

    monkeypatch.setattr(ActiveConnection, "__init__", init)
    monkeypatch.setattr(ActiveConnection, "async_handle", async_handle)
    return found
