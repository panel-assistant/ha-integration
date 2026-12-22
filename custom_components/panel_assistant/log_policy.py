"""The fleet log policy's shape: which levels are kept and where they go."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from yarl import URL

_LEVELS = {
    2: logging.DEBUG,
    3: logging.DEBUG,
    4: logging.INFO,
    5: logging.WARNING,
    6: logging.ERROR,
    7: logging.CRITICAL,
}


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
