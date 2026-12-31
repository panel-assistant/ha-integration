"""Standard camera behaviour through a real panel transport session."""

import asyncio
import dataclasses
import logging
import sys
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, PropertyMock, patch

import pytest
from aiohttp import ClientSession
from aiohttp.web_request import BaseRequest
from homeassistant.components.camera import (
    Camera,
    CameraEntityFeature,
    StreamType,
    async_get_image,
)
from homeassistant.components.stream import Stream
from homeassistant.components.stream.const import OUTPUT_STARTUP_TIMEOUT
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant.address import MANAGED_DIRECT_ENDPOINT
from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .test_management import HEALTH_LINE, MANAGED, STATUS_BODY, Panel, _http_blocked
from .test_management import _connect as _connect_managed
from .test_native import (
    DESCRIPTORS,
    _hello,
    _native_entries,
    _report,
    _session,
    _sync,
    panel_patches,
)
from .test_native import native as native
from .test_transport import DID, HEALTH, HELLO, WsClientFactory, _receive, _send

CAMERA = next(item for item in DESCRIPTORS if item["channel"] == "camera_enabled") | {
    "platform": "camera",
    "translation_key": "camera",
    "unique_suffix": "camera",
    "entity_category": None,
    "enabled_default": True,
}


async def _camera(
    hass: HomeAssistant, entry: MockConfigEntry, client: Any
) -> tuple[Any, str]:
    token = await _session(client, [CAMERA])
    await _sync(hass, client, token, [CAMERA])
    entries = _native_entries(hass, entry.entry_id)
    assert f"{DID}_camera" in entries
    return hass.data["camera"].get_entity(entries[f"{DID}_camera"].entity_id), token


async def _on(hass: HomeAssistant, client: Any, token: str, value: bool) -> None:
    response = await _send(
        client,
        _report(
            token,
            "delta",
            [{"channel": "camera_enabled", "state": "known", "value": value}],
        ),
    )
    assert response["success"]
    assert response["result"]["rejected"] == []
    await hass.async_block_till_done()


async def _viewers_idle_out(hass: HomeAssistant) -> None:
    """Let the time pass after which Core drops an HLS output nobody watches.

    From 2027.1 that timer starts with the output rather than with its first
    video, and stopping the stream does not cancel it on any version.
    """
    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(seconds=OUTPUT_STARTUP_TIMEOUT + 1)
    )
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("original", "hello", "peer", "host", "expected", "old_http_peer", "reproof_peer"),
    [
        pytest.param(
            "192.0.2.24",
            {"addresses": ["192.0.2.42"], "http_port": 8890},
            "192.0.2.1",
            "192.0.2.42",
            "192.0.2.42:8890",
            None,
            None,
            id="hello",
        ),
        pytest.param(
            "192.0.2.24",
            {},
            "192.0.2.42",
            "192.0.2.42",
            "192.0.2.42",
            None,
            None,
            id="peer",
        ),
        pytest.param(
            "192.0.2.24",
            {"addresses": ["fd00::42"]},
            "192.0.2.1",
            "[fd00::42]",
            "[fd00::42]",
            None,
            None,
            id="ipv6",
        ),
        pytest.param(
            "192.0.2.24:8890",
            {"addresses": ["192.0.2.42"], "http_port": 8888},
            "192.0.2.42",
            "192.0.2.42",
            "192.0.2.42",
            None,
            None,
            id="direct-custom-port-after-reload",
        ),
        pytest.param(
            "panel.local",
            {"addresses": ["192.0.2.42"], "http_port": 8888},
            "192.0.2.42",
            "192.0.2.42",
            "192.0.2.42",
            None,
            None,
            id="legacy-with-failed-route",
        ),
        pytest.param(
            "panel.local",
            {"addresses": ["192.0.2.42"], "http_port": 8888},
            "192.0.2.42",
            "192.0.2.42",
            "192.0.2.42",
            "::ffff:192.0.2.24",
            "192.0.2.24",
            id="corroborated-hostname",
        ),
        pytest.param(
            "panel.local",
            {"addresses": ["192.0.2.42"], "http_port": 8888},
            "192.0.2.42",
            "panel.local",
            "panel.local",
            "::ffff:192.0.2.24",
            "198.51.100.70",
            id="hostname-reproof-through-forward",
        ),
        pytest.param(
            "192.0.2.24",
            {"http_port": 8890},
            "::ffff:192.0.2.24",
            "192.0.2.24",
            "192.0.2.24:8890",
            None,
            None,
            id="mapped-peer-port-change",
        ),
        pytest.param(
            "10.20.0.4",
            {"addresses": ["192.168.1.8", "10.20.0.5"]},
            "10.20.0.5",
            "10.20.0.5",
            "10.20.0.5",
            None,
            None,
            id="corroborated-peer",
        ),
    ],
)
async def test_camera_follows_a_managing_panel_to_its_new_address(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    original: str,
    hello: dict[str, Any],
    peer: str,
    host: str,
    expected: str,
    old_http_peer: str | None,
    reproof_peer: str | None,
) -> None:
    """The camera follows the accepted installation without outbound HTTP."""
    accepted_peer = old_http_peer

    async def get_health(client: HaPaneldClient) -> Any:
        if accepted_peer is None:
            return HEALTH
        client.health_peer = (str(client.health_url), accepted_peer)
        return dataclasses.replace(HEALTH, http_peer=client.health_peer)

    if native.data[CONF_ADDRESS] != original or old_http_peer is not None:
        assert await hass.config_entries.async_unload(native.entry_id)
        hass.config_entries.async_update_entry(
            native, data={**native.data, CONF_ADDRESS: original}
        )

        with (
            panel_patches(),
            patch.object(HaPaneldClient, "async_get_health", get_health),
        ):
            assert await hass.config_entries.async_setup(native.entry_id)
            await hass.async_block_till_done()
    coordinator = native.runtime_data.coordinator
    old_host, _, old_port = original.partition(":")
    legacy = old_host == "panel.local" and old_http_peer is None
    initial = (
        {}
        if legacy
        else {
            "addresses": ["192.0.2.24" if old_http_peer else old_host],
            "http_port": int(old_port or 8888),
        }
    )
    panel = await _connect_managed(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        MANAGED,
        channels=[CAMERA],
        **initial,
    )
    if initial:
        # The second accepted snapshot at the same listener must retain the alias.
        for _ in range(2 if old_http_peer else 1):
            refresh = asyncio.ensure_future(coordinator.async_refresh())
            request = await panel.manage()
            assert request["op"] == "snapshot"
            response = await panel.answer(
                request,
                "applied",
                result={"health": HEALTH_LINE, "status": STATUS_BODY},
            )
            assert response["success"]
            await refresh
            assert coordinator.last_update_success
            assert native.data[CONF_ADDRESS] == original
    if old_http_peer is not None:
        # A hello with no interface list still comes from the known old IP.
        with patch.object(
            BaseRequest, "remote", new_callable=PropertyMock, return_value="192.0.2.24"
        ):
            panel = await _connect_managed(
                hass,
                hass_ws_client,
                hass_read_only_access_token,
                MANAGED,
                channels=[CAMERA],
                http_port=8888,
            )
        refresh = asyncio.ensure_future(coordinator.async_refresh())
        request = await panel.manage()
        assert request["op"] == "snapshot"
        response = await panel.answer(
            request, "applied", result={"health": HEALTH_LINE, "status": STATUS_BODY}
        )
        assert response["success"]
        await refresh
        assert native.data[CONF_ADDRESS] == original
        diagnostics = await async_get_config_entry_diagnostics(hass, native)
    await _sync(hass, panel.client, panel.token, [CAMERA])
    camera_entry = _native_entries(hass, native.entry_id)[f"{DID}_camera"]
    camera = hass.data["camera"].get_entity(camera_entry.entity_id)
    await _on(hass, panel.client, panel.token, True)
    assert await camera.stream_source() == f"rtsp://{old_host}:8554/live"
    await panel.client.close()
    await hass.async_block_till_done()

    if reproof_peer is not None:
        accepted_peer = reproof_peer
        with (
            panel_patches(),
            patch.object(HaPaneldClient, "async_get_health", get_health),
        ):
            await coordinator.async_refresh()
        assert coordinator.last_update_success
        # Missing metadata in a later health response conveys no peer change.
        accepted_peer = None
        with (
            panel_patches(),
            patch.object(HaPaneldClient, "async_get_health", get_health),
        ):
            await coordinator.async_refresh()
        assert coordinator.last_update_success
    if old_port:
        with panel_patches():
            assert await hass.config_entries.async_reload(native.entry_id)
            await hass.async_block_till_done()
        assert native.runtime_data.coordinator is not coordinator
        coordinator = native.runtime_data.coordinator
    if legacy:
        with _http_blocked():
            await coordinator.async_refresh()
        assert coordinator.reachable is False
    else:
        assert coordinator.reachable is True
    # Only replace the local test socket's peer as seen by Core's WS server.
    with patch.object(
        BaseRequest, "remote", new_callable=PropertyMock, return_value=peer
    ):
        client = await hass_ws_client(hass, hass_read_only_access_token)
    with patch.object(
        ClientSession, "_request", AsyncMock(side_effect=AssertionError)
    ) as outbound:
        await client.send_json_auto_id(
            {**HELLO, "capabilities": MANAGED, "channels": [CAMERA], **hello}
        )
        reply = await _receive(client)
        assert reply["success"]
        panel = Panel(client, reply)
        refresh = asyncio.ensure_future(coordinator.async_request_refresh())
        request = await panel.manage()
        assert request["op"] == "snapshot"
        response = await panel.answer(
            request, "applied", result={"health": HEALTH_LINE, "status": STATUS_BODY}
        )
        assert response["success"]
        await refresh
        await _sync(hass, panel.client, panel.token, [CAMERA])
        await _on(hass, panel.client, panel.token, True)
        outbound.assert_not_called()

    camera = hass.data["camera"].get_entity(camera_entry.entity_id)
    assert await camera.stream_source() == f"rtsp://{host}:8554/live"
    assert native.data[CONF_ADDRESS] == expected
    assert native.runtime_data.client.address.stored_value == expected
    if old_http_peer is not None:
        assert diagnostics["entry"][MANAGED_DIRECT_ENDPOINT] == "**REDACTED**"
    status_entity = next(
        entity
        for entity in er.async_get(hass).entities.values()
        if entity.config_entry_id == native.entry_id
        and entity.translation_key == "status"
    )
    status = hass.states.get(status_entity.entity_id)
    assert status.state == "online"
    assert status.attributes["reachable"] is (True if expected == original else None)


@pytest.mark.parametrize("silent", [False, True], ids=["refused", "silent"])
async def test_camera_stream_failure_names_the_port(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    socket_enabled: None,
    silent: bool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Open the camera through Core against a closed or unresponsive RTSP port."""
    import os
    import socket

    from homeassistant.core import callback
    from homeassistant.helpers import issue_registry as ir
    from homeassistant.helpers.event import async_track_state_report_event
    from homeassistant.helpers.translation import async_get_translations

    from custom_components.panel_assistant.client import normalize_address

    client = await hass_ws_client(hass, hass_read_only_access_token)
    camera, token = await _camera(hass, native, client)
    await _on(hass, client, token, True)
    # Separate loopback addresses for concurrent workers on the fixed RTSP port.
    pid = os.getpid()
    host = f"127.{pid >> 16}.{(pid >> 8) & 255}.{pid & 255}"
    native.runtime_data.client.address = normalize_address(host)
    stream = await camera.async_create_stream()
    stream.add_provider("hls")
    failed = asyncio.Event()

    @callback
    def reported(event: Any) -> None:
        if not stream.available:
            failed.set()

    unsubscribe = async_track_state_report_event(hass, camera.entity_id, reported)
    try:
        with socket.socket() as listener:
            # A bound port refuses connections until listen(). With listen(),
            # the kernel completes the handshake but no RTSP response follows.
            listener.bind((host, 8554))
            if silent:
                listener.listen()
            await stream.start()
            async with asyncio.timeout(15):
                await failed.wait()
    finally:
        unsubscribe()
        await stream.stop()

    issues = ir.async_get(hass)
    issue_id = f"camera_stream_{native.entry_id}"
    issue = issues.async_get_issue(DOMAIN, issue_id)
    strings = await async_get_translations(hass, "en", "issues", {DOMAIN})
    title = (
        ""
        if issue is None
        else strings[f"component.{DOMAIN}.issues.{issue.translation_key}.title"].format(
            **issue.translation_placeholders
        )
    )
    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.name == "custom_components.panel_assistant.camera"
        and record.levelno == logging.WARNING
    ]
    await _on(hass, client, token, False)
    assert (title, warnings, issues.async_get_issue(DOMAIN, issue_id)) == (
        "Can't open alpha's camera stream on TCP 8554",
        ["Home Assistant could not open the camera stream to alpha on TCP 8554"],
        None,
    )
    await _viewers_idle_out(hass)


async def test_camera_failure_after_registry_reload_warns_once(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A restored inactive Repair must not suppress the next outage."""
    from homeassistant.helpers import issue_registry as ir

    client = await hass_ws_client(hass, hass_read_only_access_token)
    camera, token = await _camera(hass, native, client)
    await _on(hass, client, token, True)
    stream = await camera.async_create_stream()
    registry = ir.async_get(hass)
    issue_id = f"camera_stream_{native.entry_id}"
    stream._async_update_state(False)
    # Simulate an unclean shutdown without the camera's normal unload cleanup.
    await registry._store.async_save(registry._data_to_save())
    await registry.async_load()
    restored = registry.async_get_issue(DOMAIN, issue_id)
    caplog.clear()
    for _ in range(2):
        stream._async_update_state(True)
        stream._async_update_state(False)
    current = registry.async_get_issue(DOMAIN, issue_id)
    warnings = [
        record
        for record in caplog.records
        if record.name == "custom_components.panel_assistant.camera"
        and record.levelno == logging.WARNING
        and "TCP 8554" in record.getMessage()
    ]
    assert (restored.active, current.active, len(warnings)) == (False, True, 1)


async def test_camera_recovery_follows_recording_after_viewer_leaves(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Losing the HLS viewer during retry must not hide a recording's recovery."""
    from homeassistant.components.stream.core import Segment
    from homeassistant.helpers import issue_registry as ir
    from homeassistant.util import dt as dt_util

    client = await hass_ws_client(hass, hass_read_only_access_token)
    camera, token = await _camera(hass, native, client)
    await _on(hass, client, token, True)
    stream = await camera.async_create_stream()
    viewer = stream.add_provider("hls")
    recorder = stream.add_provider("recorder")
    issues = ir.async_get(hass)
    issue_id = f"camera_stream_{native.entry_id}"
    try:
        # Drive Core's worker notifications without starting a network worker.
        stream._async_update_state(False)
        stream._async_update_state(True)
        await hass.async_block_till_done()
        await stream.remove_provider(viewer)
        await hass.async_block_till_done()
        waiting = issues.async_get_issue(DOMAIN, issue_id) is not None
        stream.add_provider("hls")
        Segment(1, b"", 1, dt_util.utcnow(), stream.outputs().values())
        async with asyncio.timeout(5):
            await recorder.recv()
        await hass.async_block_till_done()
        assert (waiting, issues.async_get_issue(DOMAIN, issue_id)) == (True, None)
    finally:
        for output in stream.outputs().values():
            await stream.remove_provider(output)


async def test_camera_off_is_available_and_refuses_media_then_fetches_fresh_stills(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Off is controllable; on waits for new frames from the same live stream."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    camera, token = await _camera(hass, native, client)
    assert camera.available
    assert hass.states.get(camera.entity_id).state == "idle"
    assert not camera.is_on
    assert camera.supported_features & CameraEntityFeature.ON_OFF
    assert await camera.stream_source() is None
    with pytest.raises(HomeAssistantError):
        await async_get_image(hass, camera.entity_id)
    await _on(hass, client, token, True)
    assert await camera.stream_source() == "rtsp://panel.local:8554/live"
    assert camera.supported_features & CameraEntityFeature.STREAM
    stream = await camera.async_create_stream()
    stream.add_provider("hls")
    endpoint = stream.endpoint_url("hls")
    frames = iter((b"\xff\xd8first\xff\xd9", b"\xff\xd8next\xff\xd9"))

    async def decode(
        width: int | None = None,
        height: int | None = None,
        wait_for_next_keyframe: bool = False,
    ) -> bytes:
        if not wait_for_next_keyframe:
            return b"cached"
        if width is not None or height is not None:
            return f"{width}x{height}".encode()
        return next(frames)

    with patch.object(stream, "async_get_image", side_effect=decode):
        assert (await async_get_image(hass, camera.entity_id)).content == (
            b"\xff\xd8first\xff\xd9"
        )
        assert (await async_get_image(hass, camera.entity_id)).content == (
            b"\xff\xd8next\xff\xd9"
        )
        assert await camera.async_camera_image(320, 180) == b"320x180"
    assert await camera.async_create_stream() is stream
    assert stream.endpoint_url("hls") == endpoint
    await _viewers_idle_out(hass)


async def test_a_camera_added_while_off_and_unloaded_raises_nothing_and_drops_media(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Off is the default, so most panels' cameras are added off.

    Adding one and unloading its entry log no error on any supported Home
    Assistant, and turning it off or unloading stops its stream and stops
    offering a stream to the frontend.
    """
    client = await hass_ws_client(hass, hass_read_only_access_token)
    camera, token = await _camera(hass, native, client)
    assert camera is not None
    assert hass.states.get(camera.entity_id).state == "idle"
    assert camera.camera_capabilities.frontend_stream_types == set()

    await _on(hass, client, token, True)
    assert camera.camera_capabilities.frontend_stream_types == {StreamType.HLS}
    stream = await camera.async_create_stream()
    assert stream is not None
    with patch.object(Stream, "stop", autospec=True) as stop:
        await _on(hass, client, token, False)
    assert camera.stream is None
    assert [call.args[0] for call in stop.await_args_list] == [stream]
    assert camera.camera_capabilities.frontend_stream_types == set()

    await _on(hass, client, token, True)
    stream = await camera.async_create_stream()
    assert stream is not None
    with patch.object(Stream, "stop", autospec=True) as stop:
        assert await hass.config_entries.async_unload(native.entry_id)
        await hass.async_block_till_done()
    assert camera.stream is None
    assert [call.args[0] for call in stop.await_args_list] == [stream]
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_snapshot_after_entry_address_update_replaces_source_and_revokes_old_hls(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_client_no_auth: Any,
) -> None:
    """An address edit changes snapshot origin without disturbing unchanged viewers."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    camera, token = await _camera(hass, native, client)
    await _on(hass, client, token, True)
    old_stream = await camera.async_create_stream()
    old_stream.add_provider("hls")
    old_endpoint = old_stream.endpoint_url("hls")

    async def frame(stream: Stream, *args: Any, **kwargs: Any) -> bytes:
        return stream.source.encode()

    with patch.object(Stream, "async_get_image", new=frame):
        assert (await async_get_image(hass, camera.entity_id)).content == (
            b"rtsp://panel.local:8554/live"
        )
        assert await camera.async_create_stream() is old_stream
        assert old_stream.endpoint_url("hls") == old_endpoint
        with patch.object(
            native.runtime_data.coordinator, "async_request_refresh", new=AsyncMock()
        ):
            hass.config_entries.async_update_entry(
                native, data={**native.data, CONF_ADDRESS: "new-panel.local"}
            )
            await hass.async_block_till_done()
        assert camera.available and camera.is_on
        assert (await async_get_image(hass, camera.entity_id)).content == (
            b"rtsp://new-panel.local:8554/live"
        )
    await hass.async_block_till_done()
    assert old_stream.access_token is None
    assert old_stream.outputs() == {}
    http = await hass_client_no_auth()
    assert (await http.get(old_endpoint)).status == 404
    await _viewers_idle_out(hass)


@pytest.mark.parametrize(
    "ending",
    ["off", "disconnect", "off_on", "unload", "address", "reconnect", "unavailable"],
)
async def test_camera_discards_inflight_still_and_revokes_old_hls(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    ending: str,
) -> None:
    """A privacy stop or connection loss invalidates old media across re-enable."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    camera, token = await _camera(hass, native, client)
    await _on(hass, client, token, True)
    stream = await camera.async_create_stream()
    stream.add_provider("hls")
    assert stream.endpoint_url("hls")
    entered, finish = asyncio.Event(), asyncio.Event()

    async def jpeg(*args: Any, **kwargs: Any) -> bytes:
        entered.set()
        await finish.wait()
        return b"\xff\xd8old\xff\xd9"

    with patch.object(stream, "async_get_image", side_effect=jpeg):
        pending = asyncio.create_task(camera.async_camera_image())
        await entered.wait()
        if ending == "disconnect":
            await client.close()
            await hass.async_block_till_done()
        elif ending == "unload":
            assert await hass.config_entries.async_unload(native.entry_id)
        elif ending == "address":
            from custom_components.panel_assistant.client import normalize_address

            native.runtime_data.client.address = normalize_address("new-panel.local")
            native.runtime_data.coordinator.async_update_listeners()
            await hass.async_block_till_done()
        elif ending == "reconnect":
            replacement = await hass_ws_client(hass, hass_read_only_access_token)
            _camera_entity, replacement_token = await _camera(hass, native, replacement)
            await _on(hass, replacement, replacement_token, True)
        elif ending == "unavailable":
            response = await _send(
                client,
                _report(
                    token,
                    "delta",
                    [{"channel": "camera_enabled", "state": "unavailable"}],
                ),
            )
            assert response["success"]
            await hass.async_block_till_done()
        else:
            await _on(hass, client, token, False)
            assert camera.available
            assert not camera.is_on
            if ending == "off_on":
                await _on(hass, client, token, True)
        finish.set()
        assert await pending is None
    if ending != "address":
        assert stream.access_token is None
        assert stream.outputs() == {}
    if ending not in {"off_on", "address", "reconnect"}:
        assert await camera.async_create_stream() is None
    if ending == "disconnect":
        assert not camera.available
    await _viewers_idle_out(hass)


@pytest.mark.parametrize("legacy_owner", ["self", "other"])
@pytest.mark.parametrize("advertised", ["camera", "unsupported", "omitted"])
async def test_camera_replaces_only_its_own_legacy_native_switch(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    legacy_owner: str,
    advertised: str,
) -> None:
    """Retirement cannot delete an MQTT switch or a different entry's entity."""
    registry = er.async_get(hass)
    other = MockConfigEntry(domain=DOMAIN, title="other")
    other.add_to_hass(hass)
    owned = registry.async_get_or_create(
        "switch",
        DOMAIN,
        f"{DID}_camera_enabled",
        config_entry=native if legacy_owner == "self" else other,
    )
    mqtt = registry.async_get_or_create(
        "switch", "mqtt", f"{DID}_camera_enabled", config_entry=native
    )
    foreign = registry.async_get_or_create(
        "switch", DOMAIN, "foreign_camera_enabled", config_entry=other
    )
    client = await hass_ws_client(hass, hass_read_only_access_token)
    if advertised == "camera":
        await _camera(hass, native, client)
    else:
        message = _hello([])
        if advertised == "unsupported":
            message["unsupported"] = ["camera_enabled"]
        response = await _send(client, message)
        assert response["success"]
        await hass.async_block_till_done()
    assert (registry.async_get(owned.entity_id) is None) == (
        legacy_owner == "self" and advertised != "omitted"
    )
    assert registry.async_get(mqtt.entity_id) is not None
    assert registry.async_get(foreign.entity_id) is not None


@pytest.mark.parametrize("legacy_owner", ["self", "other"])
@pytest.mark.parametrize("advertised", ["camera", "unsupported", "omitted", "image"])
async def test_hello_retires_only_this_panels_owned_snapshot_image(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    legacy_owner: str,
    advertised: str,
) -> None:
    """Removing the snapshot platform cannot erase another owner or identity."""
    registry = er.async_get(hass)
    other = MockConfigEntry(domain=DOMAIN, title="other")
    other.add_to_hass(hass)
    owned = registry.async_get_or_create(
        "image",
        DOMAIN,
        f"{DID}_camera_snapshot",
        config_entry=native if legacy_owner == "self" else other,
    )
    preserved = [
        registry.async_get_or_create(
            "image", "mqtt", f"{DID}_camera_snapshot", config_entry=native
        ),
        registry.async_get_or_create(
            "image", DOMAIN, "foreign_camera_snapshot", config_entry=native
        ),
        registry.async_get_or_create(
            "sensor", DOMAIN, f"{DID}_camera_snapshot", config_entry=native
        ),
    ]
    client = await hass_ws_client(hass, hass_read_only_access_token)
    descriptors = [CAMERA] if advertised == "camera" else []
    if advertised == "image":
        descriptors = [
            CAMERA
            | {
                "channel": "camera_snapshot",
                "platform": "image",
                "translation_key": "camera_snapshot",
                "unique_suffix": "camera_snapshot",
            }
        ]
    message = _hello(descriptors)
    if advertised == "unsupported":
        message["unsupported"] = ["camera_snapshot"]
    response = await _send(client, message)
    assert response.get("success"), response
    assert response["result"]["channels"]["unknown"] == (
        ["camera_snapshot"] if advertised == "image" else []
    )
    if advertised == "image":
        report = await _send(
            client,
            _report(
                response["result"]["session"],
                "full_begin",
                [
                    {
                        "channel": "camera_snapshot",
                        "state": "known",
                        "value": {"url": "http://panel.local:8888/old-snapshot.jpg"},
                    }
                ],
            ),
        )
        assert report.get("success"), report
        assert report["result"]["rejected"] == [
            {"channel": "camera_snapshot", "code": "unknown_channel"}
        ]
    await hass.async_block_till_done()
    assert (registry.async_get(owned.entity_id) is None) == (legacy_owner == "self")
    assert all(registry.async_get(item.entity_id) == item for item in preserved)
    assert "image" not in native.runtime_data.platforms


async def test_camera_off_during_webrtc_registration_releases_the_provider(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A provider registered after off cannot retain camera sessions or preload."""
    from unittest.mock import AsyncMock, Mock

    from homeassistant.components.camera.webrtc import async_register_webrtc_provider

    client = await hass_ws_client(hass, hass_read_only_access_token)
    camera, token = await _camera(hass, native, client)
    entered, finish = asyncio.Event(), asyncio.Event()
    registered: set[str] = set()

    async def register(entity: Any) -> None:
        entered.set()
        await finish.wait()
        registered.add(entity.entity_id)

    async def unregister(entity: Any) -> None:
        registered.discard(entity.entity_id)

    provider = Mock(
        domain="go2rtc",
        async_is_supported=lambda source: True,
        async_register_camera=register,
        async_unregister_camera=unregister,
        async_handle_async_webrtc_offer=AsyncMock(),
        async_on_webrtc_candidate=AsyncMock(),
    )
    remove = async_register_webrtc_provider(hass, provider)
    await hass.async_block_till_done()
    await _send(
        client,
        _report(
            token,
            "delta",
            [
                {"channel": "camera_enabled", "state": "known", "value": True},
            ],
        ),
    )
    await entered.wait()
    try:
        await _send(
            client,
            _report(
                token,
                "delta",
                [
                    {"channel": "camera_enabled", "state": "known", "value": False},
                ],
            ),
        )
    finally:
        finish.set()
    await hass.async_block_till_done()
    assert camera.webrtc_provider is None
    assert registered == set()
    remove()
    await hass.async_block_till_done()


async def test_camera_rejects_still_and_stream_creation_from_an_old_owner(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A late created stream cannot survive off and a new client address is used."""
    from custom_components.panel_assistant.client import normalize_address

    client = await hass_ws_client(hass, hass_read_only_access_token)
    camera, token = await _camera(hass, native, client)
    await _on(hass, client, token, True)
    entered, finish = asyncio.Event(), asyncio.Event()

    async def settings(*args: Any) -> Any:
        from homeassistant.components.camera import DynamicStreamSettings

        entered.set()
        await finish.wait()
        return DynamicStreamSettings()

    # Patched where the camera base class looks it up: its own module, which
    # Home Assistant 2026.11 moved from the package to camera.entity.
    with patch.object(
        sys.modules[Camera.__module__],
        "get_dynamic_camera_stream_settings",
        side_effect=settings,
    ):
        pending = asyncio.create_task(camera.async_camera_image())
        await entered.wait()
        try:
            await _on(hass, client, token, False)
        finally:
            finish.set()
        assert await pending is None
    await _on(hass, client, token, True)
    native.runtime_data.client.address = normalize_address("[2001:db8::2]:9999")
    assert await camera.stream_source() == "rtsp://[2001:db8::2]:8554/live"
    stream = await camera.async_create_stream()
    assert stream.source == "rtsp://[2001:db8::2]:8554/live"
    with patch.object(stream, "async_get_image", return_value=b"fresh"):
        assert (await async_get_image(hass, camera.entity_id)).content == b"fresh"


@pytest.mark.parametrize(
    "shape",
    [
        {
            "platform": "switch",
            "translation_key": "camera_enabled",
            "unique_suffix": "camera_enabled",
        },
        {"platform": "switch"},
        {"translation_key": "camera_enabled"},
        {"unique_suffix": "camera_enabled"},
    ],
)
async def test_unknown_camera_shapes_render_nothing_and_preserve_old_registry_rows(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    shape: dict[str, str],
) -> None:
    """Unknown camera shapes cannot control or retire a stored old switch."""
    registry = er.async_get(hass)
    legacy = registry.async_get_or_create(
        "switch", DOMAIN, f"{DID}_camera_enabled", config_entry=native
    )
    legacy = registry.async_update_entity(
        legacy.entity_id,
        new_entity_id="switch.room_camera_privacy",
        name="Room camera privacy",
        icon="mdi:cctv",
    )
    registry.async_update_entity_options(
        legacy.entity_id, DOMAIN, {"custom_choice": "retain"}
    )
    expected = registry.async_get(legacy.entity_id)
    descriptor = CAMERA | shape
    for _connection in range(2):
        client = await hass_ws_client(hass, hass_read_only_access_token)
        # A described but unknown shape cannot assert retirement authority too.
        response = await _send(
            client, _hello([descriptor]) | {"unsupported": ["camera_enabled"]}
        )
        assert response["success"]
        assert response["result"]["channels"]["unknown"] == ["camera_enabled"]
        await _sync(hass, client, response["result"]["session"], [descriptor])
        assert registry.async_get(legacy.entity_id) == expected
        assert hass.states.get(legacy.entity_id) is None
        assert registry.async_get_entity_id("camera", DOMAIN, f"{DID}_camera") is None
        assert _native_entries(hass, native.entry_id) == {legacy.unique_id: expected}
        await client.close()
        await hass.async_block_till_done()
        assert registry.async_get(legacy.entity_id) == expected


async def test_a_superseding_session_admits_no_media_before_its_full_sync(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """The last session keeps other entities shown, never the camera's media."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    camera, token = await _camera(hass, native, client)
    await _on(hass, client, token, True)
    assert camera.available

    replacement = await hass_ws_client(hass, hass_read_only_access_token)
    replacement_token = await _session(replacement, [CAMERA])
    await hass.async_block_till_done()
    assert not camera.available
    assert await camera.async_create_stream() is None

    await _sync(hass, replacement, replacement_token, [CAMERA])
    await _on(hass, replacement, replacement_token, True)
    assert camera.available
