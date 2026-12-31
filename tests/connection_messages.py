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
from homeassistant.helpers.json import json_bytes

CONTRACT_FILE = Path(__file__).parent / "fixtures" / "connection_messages_v5.json"
MESSAGES: dict[str, Any] = json.loads(CONTRACT_FILE.read_text(encoding="utf-8"))
PREFIX = "panel_assistant/"
PANEL_COMMANDS = {body["type"] for body in MESSAGES["panel_sends"].values()}


def _is_open(kind: str, path: str) -> bool:
    """Whether what the value holds is data rather than named fields."""
    return f"{kind}: {path}" in MESSAGES["open_objects"]


def _values(kind: str, value: Any, path: str = "") -> Iterator[tuple[str, Any]]:
    """Name every value in a message, leaving out what an open object holds."""
    yield path, value
    if _is_open(kind, path):
        return
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _values(kind, item, f"{path}.{key}" if path else key)
    elif isinstance(value, list):
        for item in value:
            yield from _values(kind, item, f"{path}[]")


@cache
def _shapes(kind: str) -> dict[str, tuple[set[type], frozenset[str]]]:
    """Return each value's types and, for an object, the fields it always has."""
    examples: dict[str, list[Any]] = {}
    # A reply without examples carries nothing.
    for body in MESSAGES["home_assistant_sends"].get(kind, [{}, None]):
        for path, value in _values(kind, body):
            examples.setdefault(path, []).append(value)
    shapes = {}
    for path, values in examples.items():
        types = {type(value) for value in values}
        if float in types:
            # The panel reads any number here; where no example has a fraction, it
            # may read whole numbers only.
            types.add(int)
        objects = [frozenset(value) for value in values if isinstance(value, dict)]
        shapes[path] = types, frozenset.intersection(*objects or [frozenset()])
    return shapes


def differences(kind: str, body: Any) -> list[str]:
    """Say how a message Panel Assistant sent differs from the shared file."""
    shapes = _shapes(kind)
    found = []
    for path, value in _values(kind, body):
        if path not in shapes:
            found.append(f"{kind}: unlisted field {path}")
            continue
        types, required = shapes[path]
        # The exact type: True is an int to isinstance, not to the panel.
        if type(value) not in types:
            found.append(f"{kind}: {path} is {type(value).__name__}")
        elif isinstance(value, dict) and not _is_open(kind, path):
            prefix = f"{path}." if path else ""
            missing = sorted(required - value.keys())
            found += [f"{kind}: missing field {prefix}{key}" for key in missing]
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
        # As sent: the panel never sees an enum or a tuple.
        message = json.loads(json_bytes(message))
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
