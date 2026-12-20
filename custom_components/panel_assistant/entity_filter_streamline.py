"""Capture bounded public Streamline YAML inputs independently of Core source."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Literal

import yaml  # type: ignore[import-untyped]
from aiohttp import ClientError, ClientTimeout, DummyCookieJar
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.network import NoURLAvailableError, get_url
from yaml.events import AliasEvent  # type: ignore[import-untyped]
from yaml.nodes import (  # type: ignore[import-untyped]
    MappingNode,
    Node,
    ScalarNode,
    SequenceNode,
)
from yarl import URL

_PATHS = (
    "/hacsfiles/streamline-card/streamline_templates.yaml",
    "/local/streamline-card/streamline_templates.yaml",
    "/local/community/streamline-card/streamline_templates.yaml",
)
_MAX_BYTES = 1_048_576
_MAX_FILES = 16
_MAX_VALUES = 100_000
_MAX_DEPTH = 64
_MAX_ALIASES = 100
_MANIFEST_VERSION = "pa-streamline-inputs-v1"
_TAG = "tag:yaml.org,2002:"
_ALLOWED_TAGS = {
    _TAG + kind for kind in ("str", "null", "bool", "int", "float", "map", "seq")
} | {"!include"}


@dataclass(frozen=True, init=False)
class StreamlineInputs:
    """An owned external snapshot with a content and outcome identity."""

    _templates: dict[str, Any] = field(repr=False)
    identity: str
    status: Literal["loaded", "absent", "unavailable"]
    dependencies: tuple[tuple[str, str], ...]
    reason: str | None

    def __init__(
        self,
        templates: dict[str, Any],
        identity: str,
        status: Literal["loaded", "absent", "unavailable"],
        dependencies: tuple[tuple[str, str], ...] = (),
        reason: str | None = None,
    ) -> None:
        """Keep nested caller mutation outside the captured snapshot."""
        object.__setattr__(self, "_templates", copy.deepcopy(templates))
        object.__setattr__(self, "identity", identity)
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "dependencies", tuple(dependencies))
        object.__setattr__(self, "reason", reason)

    @property
    def templates(self) -> dict[str, Any]:
        """Give each analysis its own template tree."""
        return copy.deepcopy(self._templates)


def uses_streamline(config: dict[str, Any]) -> bool:
    """Match native discovery of the card type anywhere in saved configuration."""
    return any(
        "custom:streamline-card" in str(key) or _uses_streamline(value)
        for key, value in config.items()
    )


def _uses_streamline(value: Any) -> bool:
    if isinstance(value, dict):
        return uses_streamline(value)
    if isinstance(value, list):
        return any(_uses_streamline(item) for item in value)
    return isinstance(value, str) and "custom:streamline-card" in value


class _Unsupported(ValueError):
    """A fixed reason suitable for an unavailable analysis finding."""


@dataclass(frozen=True, eq=False)
class _Include:
    path: str


class _CoreLoader(yaml.SafeLoader):  # type: ignore[misc]
    """Use YAML 1.2 Core scalars without Core's local-file constructors."""

    def __init__(self, stream: str) -> None:
        super().__init__(stream)
        self._depth = 0
        self._nodes = 0
        self._aliases = 0

    def compose_node(self, parent: Node | None, index: Any) -> Node:
        self._nodes += 1
        self._depth += 1
        try:
            if self._nodes > _MAX_VALUES or self._depth > _MAX_DEPTH:
                raise _Unsupported("yaml_limit")
            if self.check_event(AliasEvent):
                event = self.peek_event()
                if isinstance(
                    self.anchors.get(event.anchor), (MappingNode, SequenceNode)
                ):
                    self._aliases += 1
                    if self._aliases > _MAX_ALIASES:
                        raise _Unsupported("yaml_alias_limit")
            node = super().compose_node(parent, index)
            if node.tag not in _ALLOWED_TAGS:
                raise _Unsupported("yaml_tag_unsupported")
            return node
        finally:
            self._depth -= 1


def _mapping(loader: _CoreLoader, node: Node) -> dict[str, Any]:
    if not isinstance(node, MappingNode):
        raise _Unsupported("yaml_invalid")
    result: dict[str, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=True)
        if not isinstance(key, str):
            raise _Unsupported("yaml_key_unsupported")
        if key in result:
            raise _Unsupported("yaml_duplicate_key")
        result[key] = loader.construct_object(value_node, deep=True)
    return result


def _include(loader: _CoreLoader, node: Node) -> _Include:
    if not isinstance(node, ScalarNode):
        raise _Unsupported("include_invalid")
    return _Include(loader.construct_scalar(node))


def _integer(loader: _CoreLoader, node: ScalarNode) -> int:
    value = loader.construct_scalar(node)
    unsigned = value.lstrip("+-")
    base = 8 if unsigned.startswith("0o") else 16 if unsigned.startswith("0x") else 10
    number = int(value, base)
    if abs(number) > (1 << 53) - 1:
        raise _Unsupported("yaml_number_unsupported")
    return number


# Resolver tables are copied so importing this helper never changes Core's YAML.
_CoreLoader.yaml_implicit_resolvers = {}
for _kind, _pattern, _first in (
    ("null", r"^(?:~|null|Null|NULL|)$", "~nN"),
    ("bool", r"^(?:true|True|TRUE|false|False|FALSE)$", "tTfF"),
    ("int", r"^(?:[-+]?[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+)$", "-+0123456789"),
    (
        "float",
        r"^(?:[-+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?"
        r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$",
        "-+0123456789.",
    ),
):
    _CoreLoader.add_implicit_resolver(_TAG + _kind, re.compile(_pattern), list(_first))
_CoreLoader.add_implicit_resolver(_TAG + "null", re.compile(r"^$"), [""])
_CoreLoader.add_constructor(_TAG + "map", _mapping)
_CoreLoader.add_constructor(_TAG + "int", _integer)
_CoreLoader.add_constructor("!include", _include)


class _TreeCopy:
    """Bound constructed aliases and final included output before publishing it."""

    def __init__(self, replacements: dict[_Include, Any] | None = None) -> None:
        self.values = 0
        self.bytes = 0
        self.active: set[int] = set()
        self.includes: list[_Include] = []
        self.replacements = replacements

    def charge(self, size: int) -> None:
        self.bytes += size
        if self.bytes > _MAX_BYTES:
            raise _Unsupported("yaml_output_limit")

    def copy(self, value: Any, depth: int = 0) -> Any:
        self.values += 1
        if self.values > _MAX_VALUES or depth > _MAX_DEPTH:
            raise _Unsupported("yaml_limit")
        if isinstance(value, _Include):
            if self.replacements is not None:
                return self.copy(self.replacements[value], depth)
            self.includes.append(value)
            self.charge(len(value.path.encode("utf-8")) + 2)
            return value
        if isinstance(value, (dict, list)):
            identity = id(value)
            if identity in self.active:
                raise _Unsupported("yaml_recursive")
            self.active.add(identity)
            self.charge(2 + max(0, len(value) - 1))
            try:
                if isinstance(value, list):
                    return [self.copy(child, depth + 1) for child in value]
                result = {}
                for key, child in value.items():
                    self.charge(
                        len(json.dumps(key, ensure_ascii=False).encode("utf-8")) + 1
                    )
                    result[key] = self.copy(child, depth + 1)
                return result
            finally:
                self.active.remove(identity)
        if isinstance(value, float) and not math.isfinite(value):
            raise _Unsupported("yaml_nonfinite")
        self.charge(
            len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"))
        )
        return value


@dataclass(frozen=True)
class _Parsed:
    digest: str
    tree: Any = None
    includes: tuple[_Include, ...] = ()
    reason: str | None = None


def _parse(raw: bytes) -> _Parsed:
    digest = hashlib.sha256(raw).hexdigest()
    try:
        tree = yaml.load(raw.decode("utf-8"), Loader=_CoreLoader)
        copied = _TreeCopy()
        tree = copied.copy(tree)
        return _Parsed(digest, tree, tuple(copied.includes))
    except _Unsupported as error:
        return _Parsed(digest, reason=str(error))
    except (
        yaml.YAMLError,
        UnicodeError,
        ValueError,
        RecursionError,
        OverflowError,
        KeyError,
        IndexError,
    ):
        return _Parsed(digest, reason="yaml_invalid")


def _replace(tree: Any, replacements: dict[_Include, Any]) -> Any:
    return _TreeCopy(replacements).copy(tree)


class _Candidate:
    def __init__(self, hass: HomeAssistant, session: Any, origin: URL) -> None:
        self.hass = hass
        self.session = session
        self.origin = origin
        self.opened: set[URL] = set()
        self.bytes = 0
        self.files: list[dict[str, str]] = []
        self.dependencies: list[tuple[str, str]] = []

    async def load(self, url: URL, *, included: bool = False) -> Any:
        if url in self.opened:
            raise _Unsupported("include_repeated")
        if len(self.opened) >= _MAX_FILES:
            raise _Unsupported("file_limit")
        self.opened.add(url)
        record = {"path": url.raw_path, "outcome": "fetch_unavailable"}
        self.files.append(record)
        try:
            async with self.session.get(
                url, allow_redirects=False, timeout=ClientTimeout(total=5)
            ) as response:
                if response.status == 404:
                    raise _Unsupported(
                        "include_unavailable" if included else "not_found"
                    )
                if not 200 <= response.status < 300:
                    raise _Unsupported("http_unavailable")
                body = bytearray()
                async for chunk in response.content.iter_chunked(65_536):
                    if len(chunk) > _MAX_BYTES - self.bytes:
                        raise _Unsupported("byte_limit")
                    self.bytes += len(chunk)
                    body.extend(chunk)
            parsed = await self.hass.async_add_executor_job(_parse, bytes(body))
            record["sha256"] = parsed.digest
            self.dependencies.append((url.raw_path, parsed.digest))
            if parsed.reason is not None:
                raise _Unsupported(parsed.reason)
            if included and parsed.tree is None:
                raise _Unsupported("include_unavailable")
            replacements = {}
            for reference in parsed.includes:
                try:
                    target = url.join(URL(reference.path))
                except (ValueError, TypeError) as error:
                    raise _Unsupported("include_invalid") from error
                if target.fragment:
                    raise _Unsupported("include_invalid")
                if (
                    target.user is not None
                    or target.password is not None
                    or target.origin() != self.origin
                ):
                    raise _Unsupported("include_origin")
                replacements[reference] = await self.load(target, included=True)
            tree = await self.hass.async_add_executor_job(
                _replace, parsed.tree, replacements
            )
            record["outcome"] = "loaded"
            return tree
        except _Unsupported as error:
            record["outcome"] = str(error)
            raise
        except TimeoutError as error:
            record["outcome"] = "fetch_timeout"
            raise _Unsupported("fetch_timeout") from error
        except (ClientError, OSError, ValueError) as error:
            record["outcome"] = "fetch_unavailable"
            raise _Unsupported("fetch_unavailable") from error


def _result(
    status: Literal["loaded", "absent", "unavailable"],
    attempts: list[dict[str, Any]],
    dependencies: list[tuple[str, str]],
    *,
    templates: dict[str, Any] | None = None,
    reason: str | None = None,
    selected: str | None = None,
) -> StreamlineInputs:
    manifest = {
        "version": _MANIFEST_VERSION,
        "status": status,
        "reason": reason,
        "selected": selected,
        "attempts": attempts,
    }
    raw = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return StreamlineInputs(
        templates or {},
        hashlib.sha256(raw).hexdigest(),
        status,
        tuple(dependencies),
        reason,
    )


async def async_load_streamline_inputs(hass: HomeAssistant) -> StreamlineInputs:
    """Read native-ordered public YAML with one bounded snapshot per candidate."""
    attempts: list[dict[str, Any]] = []
    dependencies: list[tuple[str, str]] = []
    try:
        base = URL(
            get_url(
                hass,
                allow_internal=True,
                allow_external=False,
                allow_cloud=False,
                allow_ip=True,
                prefer_external=False,
            )
        )
        if (
            base.scheme not in {"http", "https"}
            or base.user is not None
            or base.password is not None
            or bool(base.query)
            or bool(base.fragment)
        ):
            raise _Unsupported("internal_url_unsupported")
        origin = base.origin()
    except NoURLAvailableError:
        return _result(
            "unavailable", attempts, dependencies, reason="internal_url_unavailable"
        )
    except ValueError, _Unsupported:
        return _result(
            "unavailable", attempts, dependencies, reason="internal_url_unsupported"
        )

    first_failure = None
    session = async_create_clientsession(
        hass,
        auto_cleanup=False,
        cookie_jar=DummyCookieJar(),
        connector_owner=False,
        trust_env=False,
    )
    try:
        for path in _PATHS:
            candidate = _Candidate(hass, session, origin)
            attempt: dict[str, Any] = {"root": path, "files": candidate.files}
            attempts.append(attempt)
            try:
                templates = await candidate.load(origin.with_path(path))
                if not isinstance(templates, dict):
                    raise _Unsupported("root_not_mapping")
            except _Unsupported as error:
                attempt["outcome"] = str(error)
                if str(error) != "not_found" and first_failure is None:
                    first_failure = str(error)
            else:
                attempt["outcome"] = "loaded"
                dependencies.extend(candidate.dependencies)
                return await hass.async_add_executor_job(
                    partial(
                        _result,
                        "loaded",
                        attempts,
                        dependencies,
                        templates=templates,
                        selected=path,
                    )
                )
            dependencies.extend(candidate.dependencies)
    finally:
        session.detach()
    if first_failure is not None:
        return _result("unavailable", attempts, dependencies, reason=first_failure)
    return _result("absent", attempts, dependencies)
