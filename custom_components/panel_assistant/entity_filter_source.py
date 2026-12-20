"""Bounded semantic identity for the parsed source Core serves to Lovelace."""

from __future__ import annotations

import hashlib
import math
import struct
from dataclasses import dataclass

from annotatedyaml.objects import NodeDictClass, NodeListClass, NodeStrClass

SOURCE_IDENTITY_VERSION = "pa-lovelace-source-v1"
_PREFIX = SOURCE_IDENTITY_VERSION.encode("ascii") + b"\0"
_MAX_INTEGER = (1 << 53) - 1
_MAX_DEPTH = 64
_MAX_VALUES = 100_000
_MAX_BYTES = 4_194_304
_STRING_CHUNK = 4096


@dataclass(frozen=True)
class SourceIdentity:
    """Versioned identity of one supported parsed source snapshot."""

    version: str
    hash: str


class _UnsupportedSource(ValueError):
    """The parsed source has no interoperable bounded encoding."""


def _utf8_size(value: str, remaining: int) -> int:
    """Validate/count before allocating encoded bytes for a potentially large string."""
    if len(value) > remaining:
        raise _UnsupportedSource
    if value.isascii():
        return len(value)
    size = 0
    for character in value:
        codepoint = ord(character)
        if 0xD800 <= codepoint <= 0xDFFF:
            raise _UnsupportedSource
        size += (
            1
            if codepoint < 0x80
            else 2
            if codepoint < 0x800
            else 3
            if codepoint < 0x10000
            else 4
        )
        if size > remaining:
            raise _UnsupportedSource
    return size


class _Encoder:
    def __init__(self) -> None:
        self.digest = hashlib.sha256()
        self.written = 0
        self.values = 0
        self.ancestors: set[int] = set()
        self.write(_PREFIX)

    def write(self, raw: bytes) -> None:
        if len(raw) > _MAX_BYTES - self.written:
            raise _UnsupportedSource
        self.written += len(raw)
        self.digest.update(raw)

    def string(self, value: str) -> None:
        size = _utf8_size(value, _MAX_BYTES - self.written)
        self.write(b"s" + str(size).encode("ascii") + b":")
        for offset in range(0, len(value), _STRING_CHUNK):
            self.write(value[offset : offset + _STRING_CHUNK].encode("utf-8"))

    def value(self, value: object, depth: int = 0) -> None:
        self.values += 1
        if self.values > _MAX_VALUES:
            raise _UnsupportedSource
        if value is None:
            self.write(b"n")
        elif type(value) is bool:
            self.write(b"t" if value else b"f")
        elif isinstance(value, (int, float)) and type(value) in (int, float):
            if type(value) is int and not -_MAX_INTEGER <= value <= _MAX_INTEGER:
                raise _UnsupportedSource
            number = float(value)
            if not math.isfinite(number) or (
                number.is_integer() and not -_MAX_INTEGER <= number <= _MAX_INTEGER
            ):
                raise _UnsupportedSource
            self.write(b"d" + struct.pack(">d", 0.0 if number == 0 else number))
        elif isinstance(value, str) and type(value) in (str, NodeStrClass):
            self.string(value)
        elif isinstance(value, (list, dict)) and type(value) in (
            list,
            dict,
            NodeListClass,
            NodeDictClass,
        ):
            identity = id(value)
            if depth >= _MAX_DEPTH or identity in self.ancestors:
                raise _UnsupportedSource
            self.ancestors.add(identity)
            try:
                if isinstance(value, list):
                    if len(value) > _MAX_VALUES - self.values:
                        raise _UnsupportedSource
                    self.write(b"a" + str(len(value)).encode("ascii") + b":")
                    for child in value:
                        self.value(child, depth + 1)
                else:
                    if 2 * len(value) > _MAX_VALUES - self.values:
                        raise _UnsupportedSource
                    self.write(b"o" + str(len(value)).encode("ascii") + b":")
                    remaining = _MAX_BYTES - self.written
                    for key in value:
                        if type(key) not in (str, NodeStrClass):
                            raise _UnsupportedSource
                        size = _utf8_size(key, remaining)
                        remaining -= size + len(str(size)) + 2
                        if remaining < 0:
                            raise _UnsupportedSource
                    # Unicode scalar order equals unsigned UTF-8 byte order;
                    # validated string sorting avoids allocating every encoded key.
                    for key in sorted(value):
                        self.value(key, depth + 1)
                        self.value(value[key], depth + 1)
            finally:
                self.ancestors.remove(identity)
        else:
            raise _UnsupportedSource


def source_identity(value: object) -> SourceIdentity | None:
    """Hash a supported snapshot, returning no identity for unsupported input.

    Call from the executor with an owned snapshot. This does not attest to save
    durability, dashboard incarnation or observation of a render's start.
    """
    encoder = _Encoder()
    try:
        encoder.value(value)
    except _UnsupportedSource:
        return None
    return SourceIdentity(SOURCE_IDENTITY_VERSION, encoder.digest.hexdigest())
