"""Exercise external Streamline inputs through the credential-free HTTP loader."""

import hashlib
import threading
from contextlib import asynccontextmanager
from dataclasses import FrozenInstanceError
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import NoURLAvailableError
from yarl import URL

from custom_components.panel_assistant import entity_filter_streamline as subject
from custom_components.panel_assistant.entity_filter_streamline import (
    StreamlineInputs,
    async_load_streamline_inputs,
    uses_streamline,
)

ROOT = "/hacsfiles/streamline-card/streamline_templates.yaml"
LOCAL = "/local/streamline-card/streamline_templates.yaml"
COMMUNITY = "/local/community/streamline-card/streamline_templates.yaml"
TEMPLATE = b"room:\n  card:\n    type: tile\n    entity: light.office\n"


@asynccontextmanager
async def _serve(hass: HomeAssistant, files: dict[str, Any]):
    seen: list[tuple[str, dict[str, str]]] = []

    async def serve(request: web.Request) -> web.Response:
        seen.append((request.path, dict(request.headers)))
        body = files.get(request.path)
        if isinstance(body, web.Response):
            return body
        if body is None:
            return web.Response(status=404)
        return web.Response(body=body)

    app = web.Application()
    app.router.add_get("/{path:.*}", serve)
    async with TestServer(app) as server:
        origin = str(server.make_url("/")).rstrip("/")
        await hass.config.async_update(internal_url=origin)
        yield seen, origin


async def test_first_supported_mapping_wins_with_private_owned_snapshot(
    hass: HomeAssistant, socket_enabled: None
) -> None:
    files = {ROOT: TEMPLATE, LOCAL: b"other: {}"}
    async with _serve(hass, files) as (seen, _):
        result = await async_load_streamline_inputs(hass)
    assert result.status == "loaded"
    assert result.reason is None
    assert result.templates == {
        "room": {"card": {"type": "tile", "entity": "light.office"}}
    }
    assert [path for path, _ in seen] == [ROOT]
    assert result.dependencies == ((ROOT, hashlib.sha256(TEMPLATE).hexdigest()),)
    assert len(result.identity) == 64
    changed = result.templates
    changed["room"]["card"]["entity"] = "light.changed"
    assert result.templates["room"]["card"]["entity"] == "light.office"
    with pytest.raises(FrozenInstanceError):
        result.status = "absent"  # type: ignore[misc]


async def test_native_order_fallback_and_failed_preferred_bytes_bind_identity(
    hass: HomeAssistant, socket_enabled: None
) -> None:
    files = {ROOT: b"- not a mapping", COMMUNITY: TEMPLATE}
    async with _serve(hass, files) as (seen, _):
        first = await async_load_streamline_inputs(hass)
        assert [path for path, _ in seen] == [ROOT, LOCAL, COMMUNITY]
        files[ROOT] = b"- changed invalid candidate"
        second = await async_load_streamline_inputs(hass)
        files[ROOT] = TEMPLATE
        third = await async_load_streamline_inputs(hass)
    assert first.status == second.status == third.status == "loaded"
    assert first.templates == second.templates == third.templates
    assert len({first.identity, second.identity, third.identity}) == 3
    assert first.dependencies[0] == (
        ROOT,
        hashlib.sha256(b"- not a mapping").hexdigest(),
    )


@pytest.mark.parametrize(
    "body", [b"room: !!bool banana", b"room: !!float ''", b"room: !!map [foo]"]
)
async def test_invalid_explicit_node_falls_back_to_next_native_candidate(
    hass: HomeAssistant, socket_enabled: None, body: bytes
) -> None:
    async with _serve(hass, {ROOT: body, LOCAL: TEMPLATE}) as (seen, _):
        result = await async_load_streamline_inputs(hass)
    assert result.status == "loaded"
    assert result.templates["room"]["card"]["entity"] == "light.office"
    assert [path for path, _ in seen] == [ROOT, LOCAL]
    assert result.dependencies == (
        (ROOT, hashlib.sha256(body).hexdigest()),
        (LOCAL, hashlib.sha256(TEMPLATE).hexdigest()),
    )


async def test_all_missing_is_absent_and_network_errors_are_unavailable(
    hass: HomeAssistant, socket_enabled: None
) -> None:
    files: dict[str, Any] = {}
    async with _serve(hass, files) as (seen, _):
        absent = await async_load_streamline_inputs(hass)
        assert [path for path, _ in seen] == [ROOT, LOCAL, COMMUNITY]
        files[ROOT] = web.Response(status=503, body=b"private upstream details")
        unavailable = await async_load_streamline_inputs(hass)
    assert absent.status == "absent"
    assert absent.templates == {} and absent.reason is None
    assert unavailable.status == "unavailable"
    assert unavailable.reason == "http_unavailable"
    assert unavailable.templates == {}
    assert unavailable.identity != absent.identity
    assert "private" not in repr(unavailable)


async def test_no_shared_cookie_credentials_or_redirect_following(
    hass: HomeAssistant, socket_enabled: None
) -> None:
    files = {
        ROOT: web.Response(status=302, headers={"Location": "/redirected"}),
        LOCAL: TEMPLATE,
        "/redirected": b"foreign: {}",
    }
    async with _serve(hass, files) as (seen, origin):
        shared = async_get_clientsession(hass)
        shared.cookie_jar.update_cookies({"secret": "must-not-send"})
        assert (
            shared.cookie_jar.filter_cookies(URL(origin))["secret"].value
            == "must-not-send"
        )
        result = await async_load_streamline_inputs(hass)
    assert result.status == "loaded"
    assert [path for path, _ in seen] == [ROOT, LOCAL]
    assert all(
        "Authorization" not in headers and "Cookie" not in headers
        for _, headers in seen
    )


async def test_relative_includes_capture_every_body_and_are_immutable(
    hass: HomeAssistant, socket_enabled: None
) -> None:
    part = "/hacsfiles/streamline-card/parts/card.yaml"
    leaf = "/hacsfiles/streamline-card/entity.yaml"
    files = {
        ROOT: b"room: !include parts/card.yaml\n",
        part: b"card:\n  type: tile\n  entity: !include ../entity.yaml\n",
        leaf: b"light.included\n",
    }
    async with _serve(hass, files) as (seen, _):
        first = await async_load_streamline_inputs(hass)
        files[leaf] = b"light.changed\n"
        second = await async_load_streamline_inputs(hass)
    assert [path for path, _ in seen[:3]] == [ROOT, part, leaf]
    assert first.status == second.status == "loaded"
    assert first.templates["room"]["card"]["entity"] == "light.included"
    assert second.templates["room"]["card"]["entity"] == "light.changed"
    assert first.identity != second.identity
    assert first.dependencies == tuple(
        (path, hashlib.sha256(files_body).hexdigest())
        for path, files_body in (
            (ROOT, files[ROOT]),
            (part, files[part]),
            (leaf, b"light.included\n"),
        )
    )


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (b"room: !include http://example.invalid/secret.yaml", "include_origin"),
        (b"room: !include file:///etc/passwd", "fetch_unavailable"),
        (b"room: !include missing.yaml", "include_unavailable"),
        (b"room: !include streamline_templates.yaml", "include_repeated"),
        (b"room: !include secret.yaml#fragment", "include_invalid"),
        (b"room: !secret password", "yaml_tag_unsupported"),
        (b"room: !env_var TOKEN", "yaml_tag_unsupported"),
        (b"room: {card: 1, card: 2}", "yaml_duplicate_key"),
        (b"room: !!python/object:example {}", "yaml_tag_unsupported"),
        (b"room: .nan", "yaml_nonfinite"),
        (b"room: 9007199254740992", "yaml_number_unsupported"),
        (b"room: {1: value}", "yaml_key_unsupported"),
        (b"room: &loop [*loop]", "yaml_invalid"),
        (b"room: \xff", "yaml_invalid"),
    ],
)
async def test_unsupported_inputs_are_safe_findings_without_partial_templates(
    hass: HomeAssistant, socket_enabled: None, body: bytes, reason: str
) -> None:
    async with _serve(hass, {ROOT: body}) as (seen, _):
        result = await async_load_streamline_inputs(hass)
    assert result.status == "unavailable" and result.reason == reason
    assert result.templates == {}
    assert all(path.startswith(("/hacsfiles/", "/local/")) for path, _ in seen)


async def test_yaml_core_scalars_and_sixty_collection_aliases_are_preserved(
    hass: HomeAssistant, socket_enabled: None
) -> None:
    body = (
        b"shared: &style {color: red}\n"
        b"room:\n  default: {yes: on, off: no, leading: 0123, exponent: 1e3, "
        b"flag: true, date: 2026-11-16}\n"
        + b"".join(f"copy{i}: *style\n".encode() for i in range(60))
    )
    async with _serve(hass, {ROOT: body}):
        result = await async_load_streamline_inputs(hass)
    assert result.status == "loaded"
    assert result.templates["room"]["default"] == {
        "yes": "on",
        "off": "no",
        "leading": 123,
        "exponent": 1000.0,
        "flag": True,
        "date": "2026-11-16",
    }
    assert result.templates["copy59"] == {"color": "red"}


@pytest.mark.parametrize("kind", ["bytes", "files", "aliases", "depth", "output"])
async def test_byte_file_alias_depth_and_output_limits_refuse_completeness(
    hass: HomeAssistant, socket_enabled: None, kind: str
) -> None:
    files: dict[str, Any] = {}
    if kind == "bytes":
        files[ROOT] = b"#" + b"x" * subject._MAX_BYTES
        expected = "byte_limit"
    elif kind == "files":
        files[ROOT] = b"room: !include 0.yaml"
        files.update(
            {
                f"/hacsfiles/streamline-card/{i}.yaml": (
                    f"card: !include {i + 1}.yaml".encode()
                )
                for i in range(17)
            }
        )
        expected = "file_limit"
    elif kind == "aliases":
        files[ROOT] = b"shared: &s []\n" + b"".join(
            f"copy{i}: *s\n".encode() for i in range(101)
        )
        expected = "yaml_alias_limit"
    elif kind == "depth":
        files[ROOT] = b"room: " + b"[" * 70 + b"null" + b"]" * 70
        expected = "yaml_limit"
    else:
        files[ROOT] = (
            b"shared: &s '"
            + b"x" * 20_000
            + b"'\n"
            + b"".join(f"copy{i}: *s\n".encode() for i in range(60))
        )
        expected = "yaml_output_limit"
    async with _serve(hass, files) as (seen, _):
        result = await async_load_streamline_inputs(hass)
    assert result.status == "unavailable" and result.reason == expected
    assert result.templates == {}
    if kind == "files":
        assert sum(path.startswith("/hacsfiles/") for path, _ in seen) == 16


async def test_parsing_runs_off_loop_and_explicit_missing_url_never_fetches(
    hass: HomeAssistant, socket_enabled: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    loop_thread = threading.get_ident()
    actual = subject.yaml.load
    parse_threads = []

    def parse(*args: Any, **kwargs: Any) -> Any:
        parse_threads.append(threading.get_ident())
        return actual(*args, **kwargs)

    monkeypatch.setattr(subject.yaml, "load", parse)
    async with _serve(hass, {ROOT: TEMPLATE}) as (seen, _):
        result = await async_load_streamline_inputs(hass)
        assert result.status == "loaded"
        monkeypatch.setattr(
            subject,
            "get_url",
            lambda *args, **kwargs: (_ for _ in ()).throw(NoURLAvailableError()),
        )
        refused = await async_load_streamline_inputs(hass)
        assert len(seen) == 1
    assert parse_threads and all(thread != loop_thread for thread in parse_threads)
    assert (
        refused.status == "unavailable" and refused.reason == "internal_url_unavailable"
    )


@pytest.mark.parametrize("suffix", ["?token=private", "#private"])
async def test_internal_url_query_or_fragment_refuses_without_fetch(
    hass: HomeAssistant,
    socket_enabled: None,
    monkeypatch: pytest.MonkeyPatch,
    suffix: str,
) -> None:
    async with _serve(hass, {ROOT: TEMPLATE}) as (seen, origin):
        monkeypatch.setattr(subject, "get_url", lambda *args, **kwargs: origin + suffix)
        result = await async_load_streamline_inputs(hass)
    assert result.status == "unavailable"
    assert result.reason == "internal_url_unsupported"
    assert seen == []
    assert "private" not in repr(result)


def test_constructor_owns_nested_input_and_card_detection_uses_saved_source() -> None:
    templates = {"room": {"card": {"entity": "light.original"}}}
    captured = StreamlineInputs(templates, "a" * 64, "loaded")
    templates["room"]["card"]["entity"] = "light.changed"
    assert captured.templates["room"]["card"]["entity"] == "light.original"
    assert uses_streamline({"views": [{"cards": [{"type": "custom:streamline-card"}]}]})
    assert uses_streamline({"custom:streamline-card marker": {}})
    assert not uses_streamline(
        {"streamline_templates": {"room": {"card": {"type": "tile"}}}}
    )
