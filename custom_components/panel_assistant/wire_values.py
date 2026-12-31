"""Shape checks shared by a panel's web address and its session."""

from __future__ import annotations

import ipaddress
import re
from typing import Final

from .core_http_bindings import usable_panel_address
from .release import is_build_version_name

_DISCOVERY_ID_PATTERN = re.compile(r"^[0-9a-f]{64}\Z")
PACKAGE_NAME_PATTERN = re.compile(
    r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+\Z"
)
VERSION_PATTERN = re.compile(
    r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-[0-9A-Za-z][0-9A-Za-z.-]*)?\Z"
)
# The panel's own network ADB name, as Android announces it (`adb-<serial>`).
_ADB_SERIAL_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,128}\Z", flags=re.ASCII)
MAX_VERSION_LENGTH = 63


def is_package_name(value: object) -> bool:
    """Return whether a value has the shape and length of an Android package name."""
    return (
        isinstance(value, str)
        and len(value) <= 255
        and PACKAGE_NAME_PATTERN.fullmatch(value) is not None
    )


def is_valid_discovery_id(value: str) -> bool:
    """Return whether an mDNS/health discovery token has the Android contract shape."""
    return _DISCOVERY_ID_PATTERN.fullmatch(value) is not None


def is_valid_adb_serial(value: object) -> bool:
    """Whether a value can be the serial in an `adb-<serial>` announcement."""
    return isinstance(value, str) and _ADB_SERIAL_PATTERN.fullmatch(value) is not None


def is_valid_panel_version(value: str) -> bool:
    """Return whether a panel app version has the health contract's shape.

    A panel running a release reports SemVer. A panel running a dev build from
    the signed build feed reports that build's own free-form version name, so
    the same union the browser installer accepts is accepted here: an
    integration that refuses it cannot read a fleet it can already install to.
    """
    return (
        len(value) <= MAX_VERSION_LENGTH
        and VERSION_PATTERN.fullmatch(value) is not None
    ) or is_build_version_name(value)


def _peer_ip(
    remote: str | None,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if remote is None:
        return None
    try:
        parsed = ipaddress.ip_address(remote)
    except ValueError:
        return None
    if isinstance(parsed, ipaddress.IPv6Address):
        if parsed.scope_id is not None:
            return None
        if parsed.ipv4_mapped is not None:
            return parsed.ipv4_mapped
    return parsed


def canonical_peer(remote: str | None) -> str | None:
    """Compare socket and advertised peers in their canonical IP form."""
    peer = _peer_ip(remote)
    return str(peer) if peer is not None else None


def normalize_interface_address(value: str) -> str:
    """Normalize a usable unscoped panel address, or raise ValueError."""
    if len(value) > 45 or (address := _peer_ip(value)) is None:
        raise ValueError("expected an IP address")
    if not usable_panel_address(address):
        raise ValueError("expected a panel interface address")
    return str(address)


WAKE_WORD_ID: Final = re.compile(r"^[a-z][a-z0-9_]{0,63}\Z")
