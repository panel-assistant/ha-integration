"""Property tests for the pure request rules in ``panel_assistant.browser_delivery``.

Covers the bounded JSON body reader, the release selection check, the USB panel
address admission and the two-request admission gate of ``BrowserDelivery``.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import browser_delivery as bd
from custom_components.panel_assistant.browser_release_cache import (
    BrowserReleaseCacheError,
    BrowserReleaseCacheErrorCode,
)
from custom_components.panel_assistant.const import DEFAULT_PORT, DOMAIN
from custom_components.panel_assistant.install_network import is_allowed_install_address

json_scalars = st.none() | st.booleans() | st.integers() | st.text(max_size=20)
json_objects = st.dictionaries(st.text(max_size=8), json_scalars, max_size=6)


def make_request(body: bytes, *, content_type="application/json", query=None, enc=None):
    """A plain stand-in for an aiohttp request carrying ``body``."""

    async def iter_chunked(size):
        for start in range(0, len(body), size):
            yield body[start : start + size]

    headers = {} if enc is None else {"Content-Encoding": enc}
    return SimpleNamespace(
        query=query or {},
        content_type=content_type,
        headers=headers,
        content=SimpleNamespace(iter_chunked=iter_chunked),
    )


def make_hass(entry_addresses=()):
    entries = [SimpleNamespace(data={"address": a}) for a in entry_addresses]
    return SimpleNamespace(
        config_entries=SimpleNamespace(
            async_entries=lambda domain: entries if domain == DOMAIN else [],
            flow=SimpleNamespace(async_progress_by_handler=lambda domain: []),
        ),
        data={},
    )


@given(json_objects)
def test_json_object_returns_the_posted_object(value):
    """A small JSON object body is returned unchanged (_json_object)."""
    body = json.dumps(value).encode()
    if len(body) > bd._BODY_LIMIT:
        return
    assert asyncio.run(bd._json_object(make_request(body))) == value


@given(st.integers(bd._BODY_LIMIT + 1, 5000))
def test_json_object_refuses_oversize_bodies(size):
    """A body above the 1 KiB limit is refused with ValueError (_json_object)."""
    body = json.dumps({"k": "a" * size}).encode()
    with pytest.raises(ValueError):
        asyncio.run(bd._json_object(make_request(body)))


@given(
    st.text(alphabet="abc", min_size=1, max_size=4),
    json_scalars,
    json_scalars,
)
def test_json_object_refuses_duplicate_keys(key, first, second):
    """A repeated key is refused rather than last-wins (_json_object)."""
    pair = json.dumps(key) + ":"
    body = "{" + pair + json.dumps(first) + "," + pair + json.dumps(second) + "}"
    with pytest.raises(ValueError):
        asyncio.run(bd._json_object(make_request(body.encode())))


@given(
    st.one_of(
        st.lists(json_scalars, max_size=4),
        json_scalars,
    )
)
def test_json_object_refuses_non_objects(value):
    """A JSON body that is not an object is refused (_json_object)."""
    with pytest.raises(ValueError):
        asyncio.run(bd._json_object(make_request(json.dumps(value).encode())))


@given(
    st.sampled_from(["text/plain", "application/x-www-form-urlencoded", ""]),
    st.sampled_from([None, "gzip", "br"]),
    st.booleans(),
)
def test_json_object_refuses_wrong_framing(content_type, encoding, with_query):
    """Query strings, non-JSON types and encoded bodies are refused (_json_object)."""
    request = make_request(b"{}", content_type=content_type, enc=encoding)
    with pytest.raises(ValueError):
        asyncio.run(bd._json_object(request))
    if with_query:
        request = make_request(b"{}", query={"a": "b"})
        with pytest.raises(ValueError):
            asyncio.run(bd._json_object(request))


@given(
    st.dictionaries(
        st.text(alphabet="abcdefgh_", min_size=1, max_size=8).filter(
            lambda k: k not in {"release_candidate", "panel"}
        ),
        json_scalars,
        min_size=1,
        max_size=4,
    ),
    st.booleans(),
)
def test_selection_refuses_unknown_keys(extra, with_tag):
    """Any key besides release_candidate and panel is refused (_selection)."""
    value = dict(extra)
    if with_tag:
        value["release_candidate"] = "v1.2.3-rc1"
    with pytest.raises(ValueError):
        asyncio.run(
            bd._selection(make_request(json.dumps(value).encode()), make_hass())
        )


def test_selection_empty_object_means_no_choice():
    """An empty object selects nothing, so the default release (_selection)."""
    assert asyncio.run(bd._selection(make_request(b"{}"), make_hass())) == (None, None)


@given(st.integers(1, 9), st.integers(0, 9), st.integers(0, 9), st.integers(1, 5))
def test_selection_returns_valid_tags_and_refuses_garbage(a, b, c, rc):
    """A canonical release tag is returned as is; others raise (_selection)."""
    tag = f"v{a}.{b}.{c}-rc{rc}"
    body = json.dumps({"release_candidate": tag}).encode()
    assert asyncio.run(bd._selection(make_request(body), make_hass())) == (tag, None)
    for bad in (tag + " ", tag.upper(), None, 5, tag + "/../x"):
        body = json.dumps({"release_candidate": bad}).encode()
        with pytest.raises(ValueError):
            asyncio.run(bd._selection(make_request(body), make_hass()))


@given(space=st.none() | st.integers(0, 2**63 - 1), with_tag=st.booleans())
def test_selection_keeps_observed_space_independent_of_tag(space, with_tag):
    """USB preflight passes the available bytes on even without a version pin."""
    value = {
        "panel": {
            "model": "KFTRWI",
            "device": "trona",
            "abis": ["arm64-v8a"],
            "sdk": 28,
            "available_bytes": space,
            "discovery_id": None,
            "legacy_discovery_id": None,
        }
    }
    if with_tag:
        value["release_candidate"] = "v1.2.3-rc1"
    tag, panel = asyncio.run(
        bd._selection(make_request(json.dumps(value).encode()), make_hass())
    )
    assert tag == value.get("release_candidate")
    assert panel is not None and panel.available_bytes == space


lan_hosts = st.one_of(
    st.builds("10.{}.{}.{}".format, *[st.integers(0, 255)] * 3),
    st.builds("192.168.{}.{}".format, *[st.integers(0, 255)] * 2),
    st.builds("172.{}.{}.{}".format, st.integers(16, 31), *[st.integers(0, 255)] * 2),
)
any_v4 = st.integers(0, 2**32 - 1).map(lambda n: str(ipaddress.IPv4Address(n)))


@given(
    st.one_of(
        any_v4,
        st.sampled_from(
            ["172.15.0.1", "172.32.0.1", "100.64.0.1", "169.254.1.1", "127.0.0.1"]
        ),
    ),
    st.sampled_from([DEFAULT_PORT, 80, 8123]),
)
def test_usb_address_admits_only_private_ipv4(host, port):
    """An admitted USB panel address is private IPv4 (_usb_panel_address)."""
    hass = make_hass()
    value = f"{host}:{port}"
    try:
        address = bd._usb_panel_address(hass, value)
    except ValueError:
        return
    assert is_allowed_install_address(ipaddress.IPv4Address(address.host))
    assert address.port == DEFAULT_PORT


@given(lan_hosts, st.integers(1, 65535))
def test_usb_address_private_default_port_admitted_other_needs_known(host, port):
    """A private IPv4 is admitted on the default port; another port only if known."""
    hass = make_hass()
    assert bd._usb_panel_address(hass, host).port == DEFAULT_PORT
    value = f"{host}:{port}"
    if port == DEFAULT_PORT:
        assert bd._usb_panel_address(hass, value).stored_value == host
        return
    with pytest.raises(ValueError):
        bd._usb_panel_address(hass, value)
    known = make_hass([value])
    assert bd._usb_panel_address(known, value).port == port


@given(st.one_of(st.none(), st.integers(), st.lists(st.text(max_size=3), max_size=2)))
def test_usb_address_refuses_non_strings(value):
    """A non-string address is refused with ValueError (_usb_panel_address)."""
    with pytest.raises(ValueError):
        bd._usb_panel_address(make_hass(), value)


@settings(max_examples=25)
@given(st.integers(0, 6))
def test_admission_allows_two_and_releases_slots(extra):
    """Two requests are admitted, the rest BUSY; slots free on exit (async_admit)."""

    async def scenario():
        service = bd.BrowserDelivery.__new__(bd.BrowserDelivery)
        service._requests = set()
        service._closed = False
        gate = asyncio.Event()
        entered = []

        async def hold():
            async with service.async_admit():
                entered.append(1)
                await gate.wait()

        async def attempt():
            try:
                await hold()
            except BrowserReleaseCacheError as error:
                return error.code
            return None

        tasks = [asyncio.create_task(attempt()) for _ in range(2 + extra)]
        for _ in range(5):
            await asyncio.sleep(0)
        assert len(service._requests) == min(2, 2 + extra) == 2
        gate.set()
        results = await asyncio.gather(*tasks)
        assert service._requests == set()
        assert results.count(BrowserReleaseCacheErrorCode.BUSY) == extra
        assert len(entered) == 2
        async with service.async_admit():
            pass
        service._closed = True
        with pytest.raises(BrowserReleaseCacheError) as closed:
            async with service.async_admit():
                pass
        assert closed.value.code == BrowserReleaseCacheErrorCode.CLOSED

    asyncio.run(scenario())
