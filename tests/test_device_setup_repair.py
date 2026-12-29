"""The Finish setting up Repair gives an actionable result and follows its panel."""

from __future__ import annotations

import asyncio
import json
from contextlib import suppress
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from adb_shell import constants as adb_constants
from adb_shell.adb_message import AdbMessage  # type: ignore[import-untyped]
from adb_shell.auth.sign_pythonrsa import PythonRSASigner
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from yarl import URL

from custom_components.panel_assistant import (
    adb_credentials,
    adb_protocol,
    config_flow,
    coordinator,
    device_setup,
    local_adb,
    provisioning,
)
from custom_components.panel_assistant.app_identity import LAUNCH_COMPONENTS
from custom_components.panel_assistant.build_feed import BuildFeed, FeedBuild
from custom_components.panel_assistant.client import (
    HaPaneldClient,
    parse_health_response,
)
from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    RequestRefusedError,
)
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP,
    CONF_DEVICE_SETUP_AWAITS,
    CONF_DEVICE_SETUP_OWED,
    DOMAIN,
    SETUP_PATH,
)
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.diagnostics import panel_report_section
from custom_components.panel_assistant.entry_issues import async_reconcile_issues
from custom_components.panel_assistant.failure_store import async_setup_update_pending
from custom_components.panel_assistant.feed_coordinator import BuildFeedCoordinator
from custom_components.panel_assistant.install_jobs import async_get_install_job_manager
from custom_components.panel_assistant.issue_ids import (
    adb_authorization_issue_id,
    panel_failure_issue_id,
)
from custom_components.panel_assistant.panel_operations import (
    claim_panel_operation,
    release_panel_operation,
)
from custom_components.panel_assistant.release import ReleaseArtifact
from custom_components.panel_assistant.repairs_failure import (
    async_record_apk_submission,
    async_record_update_failure,
)
from custom_components.panel_assistant.status import PanelStatus
from custom_components.panel_assistant.update_errors import (
    PanelInstallFailureError,
)
from custom_components.panel_assistant.webview import parse_webview

from .patch_bindings import set_everywhere
from .test_deferred_admin import DID, PACKAGE, panel  # noqa: F401
from .test_device_setup_trigger import (
    RECORDED,
    SESSION_HEALTH,
    _changing,
    _prepare,
    _set_up,
    sent,  # noqa: F401
)
from .test_management import MANAGED, STATUS_BODY, _connect
from .test_provisioning import (
    _AllowGatedReader,
    _FakeConnectionWriter,
    _sent_adb_packets,
    adb_signer,  # noqa: F401
)
from .test_repair_links import repair_text_as_read
from .test_transport import WsClientFactory, _receive

# Before any fixture replaces it.
_PROBE_INSTALL_TARGET = provisioning.async_probe_install_target
_REAL_SETUP_STATE = HaPaneldClient.async_get_setup_state


async def _prepare_repair(panel: Any) -> str:  # noqa: F811
    hass, entry = panel.hass, panel.entry
    assert await async_setup_component(hass, "repairs", {})
    hass.config.components.add(DOMAIN)
    _prepare(panel, "no_record")
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL}
    )
    await panel.coordinator.async_refresh()
    # Home Assistant follows every update Repair from its start.
    device_setup.async_follow_update_repairs(hass)
    device_setup.async_raise_issue(hass, entry)
    return device_setup.device_setup_issue_id(entry.entry_id)


async def _repair(panel: Any, hass_client: Any) -> tuple[Any, str, str]:  # noqa: F811
    issue_id = await _prepare_repair(panel)
    client = await hass_client()
    url = await _open_repair(client, issue_id)
    return client, url, issue_id


async def _open_repair(client: Any, issue_id: str) -> str:
    response = await client.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    menu = await response.json()
    assert menu.get("menu_options", [None])[0] == "confirm_setup", menu
    url = f"/api/repairs/issues/fix/{menu['flow_id']}"
    response = await client.post(url, json={"next_step_id": "confirm_setup"})
    assert response.status == 200
    assert (await response.json())["errors"] == {}
    return url


@pytest.mark.parametrize(
    ("blocker", "expected"),
    [
        ("busy", "panel_busy"),
        ("not_loaded", "panel_not_loaded"),
        ("setup_incomplete", "panel_setup_incomplete"),
        ("wrong_panel", "panel_identity_changed"),
        ("installing", "panel_installing"),
        ("unconfirmed_admin", "panel_admin_unconfirmed"),
        ("timeout", "panel_setup_timeout"),
    ],
)
async def test_submit_names_the_blocker_and_keeps_the_repair(
    panel: Any,  # noqa: F811
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    blocker: str,
    expected: str,
) -> None:
    client, url, issue_id = await _repair(panel, hass_client)
    hass, entry = panel.hass, panel.entry
    if blocker == "busy":
        assert claim_panel_operation(hass, entry.entry_id)
    elif blocker == "not_loaded":
        entry.runtime_data = None
    elif blocker == "setup_incomplete":
        panel.state.health = replace(panel.state.health, setup_complete=False)
    elif blocker == "wrong_panel":
        panel.state.health = replace(panel.state.health, discovery_id="other-panel")
    elif blocker == "installing":
        panel.state.active_install = True
    elif blocker == "unconfirmed_admin":
        panel.state.refused = True
    elif blocker == "timeout":
        panel.state.vendor_drop = True
    try:
        response = await client.post(url, json={})
        assert response.status == 200
        result = await response.json()
    finally:
        release_panel_operation(hass, entry.entry_id)
    assert result["type"] == "form"
    assert result["errors"] == {"base": expected}
    if blocker == "wrong_panel":
        assert panel.coordinator.identity_mismatch
        assert panel.state.connections == 0
    assert CONF_DEVICE_SETUP_OWED in entry.data
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None


def _setup_answers(*, complete: bool, proof: str) -> bytes:
    """What the app answers on /api/v1/setup, below the engine floor or not."""
    old = {"stage": "renderer", "status": "unknown", "detail": "webview_too_old"}
    return json.dumps(
        {
            "complete": complete,
            "needs_user": not complete,
            "handover": {"supported": True, "alternates": True},
            "steps": [
                old,
                {"stage": "render_proof", "status": "unknown", "detail": proof},
            ],
        }
    ).encode()


@pytest.mark.parametrize(
    ("outcome", "answers", "engine_blocked"),
    [
        # The WebView has no bridge: the status says so, whatever else answers.
        ("bridge_unavailable", CannotConnectError(), True),
        # It has the bridge but is below the floor, so the dashboard never
        # connects: only the panel's setup answers name it.
        ("ok", _setup_answers(complete=True, proof="webview_too_old"), True),
        # A question is still open: finishing setup on the panel is the advice.
        (
            "ok",
            _setup_answers(complete=False, proof="prerequisites_missing"),
            False,
        ),
        ("ok", _setup_answers(complete=False, proof="webview_too_old"), False),
        ("ok", _setup_answers(complete=True, proof="user_attested"), False),
        ("ok", b'{"complete": true, "steps": [null, "x"]}', False),
        ("ok", CannotConnectError(), False),
        ("ok", RequestRefusedError(403, "REST API is off"), False),
        ("ok", b"<html>not json", False),
    ],
    ids=[
        "no-bridge",
        "below-floor",
        "question-open",
        "question-open-below-floor",
        "attested",
        "malformed-steps",
        "silent",
        "refused",
        "not-json",
    ],
)
async def test_a_repair_waiting_on_an_old_webview_names_the_browser_engine(
    panel: Any,  # noqa: F811
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
    answers: bytes | Exception,
    engine_blocked: bool,
) -> None:
    """The panel's setup cannot end while its WebView cannot open the dashboard."""
    issue_id = await _prepare_repair(panel)
    monkeypatch.setattr(HaPaneldClient, "async_get_setup_state", _REAL_SETUP_STATE)
    read = HaPaneldClient._async_get_bounded

    async def answer(self: Any, url: Any, *args: Any, **kwargs: Any) -> bytes:
        if url.path != SETUP_PATH:
            return await read(self, url, *args, **kwargs)
        if isinstance(answers, Exception):
            raise answers
        return answers

    monkeypatch.setattr(HaPaneldClient, "_async_get_bounded", answer)
    panel.state.health = replace(panel.state.health, setup_complete=False)
    status = PanelStatus(
        warning_count=0,
        capability_count=0,
        renderer={"outcome": outcome},
        webview=parse_webview(
            {
                "schema": 1,
                "supported": True,
                "eligible": False,
                "reason": "signer_mismatch",
                "provider": {
                    "version_name": "83.0.4103.120 (vendor)",
                    "signer_sha256": ["e" * 64, "not a certificate"],
                },
                "candidate": None,
                "transaction": None,
            }
        ),
    )
    with patch.object(HaPaneldClient, "async_get_status", return_value=status):
        await panel.coordinator.async_refresh()
        client = await hass_client()
        response = await client.post(
            "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
        )
        menu = await response.json()
        assert menu["step_id"] == ("browser_engine" if engine_blocked else "init")
        assert menu["menu_options"] == ["confirm_setup", "support", "stop_asking"]
        assert menu["description_placeholders"].get("webview") == (
            "WebView 83.0.4103.120 (vendor)" if engine_blocked else None
        )
        # The report the developer gets, and the copy for pasting in public.
        for redact in (True, False):
            report = panel_report_section(
                panel.hass, panel.entry.entry_id, redact=redact
            )
            reported = report["status"]["webview"]
            assert reported["provider_version"] == "83.0.4103.120 (vendor)"
            assert list(reported["provider_signers"]) == ["e" * 64]
        url = f"/api/repairs/issues/fix/{menu['flow_id']}"
        await client.post(url, json={"next_step_id": "confirm_setup"})
        result = await (await client.post(url, json={})).json()
    assert result["errors"] == {
        "base": "panel_browser_engine" if engine_blocked else "panel_setup_incomplete"
    }
    assert ir.async_get(panel.hass).async_get_issue(DOMAIN, issue_id) is not None


@pytest.mark.parametrize("caller", ["repair", "operation"])
@pytest.mark.parametrize("matching_panel", [True, False])
async def test_completed_attempt_follows_the_current_entry_for_the_same_panel(
    panel: Any,  # noqa: F811
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    caller: str,
    matching_panel: bool,
) -> None:
    client, url, issue_id = await _repair(panel, hass_client)
    hass, entry = panel.hass, panel.entry
    current = MockConfigEntry(
        entry_id=entry.entry_id,
        domain=DOMAIN,
        title="Fresh entry",
        unique_id=DID,
        data={
            **entry.data,
            CONF_ADDRESS: entry.data[CONF_ADDRESS]
            if matching_panel
            else "192.168.1.24",
        },
    )
    new_coordinator = HaPaneldDataUpdateCoordinator(
        hass, panel.coordinator.client, current.entry_id
    )
    current.runtime_data = SimpleNamespace(coordinator=new_coordinator)
    device_cls = adb_protocol.AdbDeviceAsync
    close = device_cls.close

    async def close_after_readback(device: Any) -> None:
        await close(device)
        assert (panel.directory / "admin").exists()
        if hass.config_entries.async_get_entry(entry.entry_id) is entry:
            # Simulate storage replacing the ConfigEntry while Android I/O was
            # in flight. Normal Core reloads can keep the same Python object.
            del hass.config_entries._entries[entry.entry_id]
            current.add_to_hass(hass)

    monkeypatch.setattr(device_cls, "close", close_after_readback)
    monkeypatch.setattr(device_setup, "SETUP_ATTEMPTS", 1)
    if caller == "repair":
        response = await client.post(url, json={})
        assert response.status == 200
        result = await response.json()
        assert result["type"] == ("create_entry" if matching_panel else "form")
        if not matching_panel:
            assert result["errors"] == {"base": "panel_identity_changed"}
    else:
        device_setup.async_start(hass, entry)
        async with asyncio.timeout(5):
            await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.config_entries.async_get_entry(entry.entry_id) is current
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    if matching_panel:
        assert current.data[CONF_DEVICE_SETUP] == RECORDED
        assert CONF_DEVICE_SETUP_OWED not in current.data
        assert issue is None
        assert new_coordinator.last_update_success
        assert new_coordinator.data.health.discovery_id == DID
    else:
        assert CONF_DEVICE_SETUP not in current.data
        assert CONF_DEVICE_SETUP_OWED in current.data
        assert issue is not None


async def _stop_asking(client: Any, issue_id: str) -> None:
    response = await client.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    menu = await response.json()
    stopped = await client.post(
        f"/api/repairs/issues/fix/{menu['flow_id']}",
        json={"next_step_id": "stop_asking"},
    )
    assert (await stopped.json())["type"] == "create_entry"


async def _stand_in_for_untrusted_shelly(
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    *,
    refuse_at_connect: bool,
) -> SimpleNamespace:
    """Stand in for the ADB connection and key offer on the configured panel."""
    policy = SimpleNamespace(
        allow_on_offer=False, trusted=False, key_offers=[], passive_refusals=0
    )
    installed = await provisioning.async_probe_install_target(
        panel.coordinator.client.address, None
    )
    refused = provisioning.InstallTargetProbe(
        provisioning.InstallTargetState.ADB_UNAUTHORIZED
    )

    async def probe(
        address: Any, signer: Any, *, authorize: bool = False, **kwargs: Any
    ) -> provisioning.InstallTargetProbe:
        if authorize:
            policy.key_offers.append(address.host)
            policy.trusted = policy.allow_on_offer
            return installed if policy.trusted else refused
        if not policy.trusted and not refuse_at_connect:
            policy.passive_refusals += 1
            return refused
        return installed

    set_everywhere(monkeypatch, provisioning, "async_probe_install_target", probe)
    set_everywhere(monkeypatch, config_flow, "async_probe_install_target", probe)
    credential = await adb_credentials.async_get_durable_adb_credential(panel.hass)
    set_everywhere(
        monkeypatch,
        config_flow,
        "async_get_adb_credential",
        AsyncMock(return_value=credential),
    )
    set_everywhere(
        monkeypatch,
        config_flow,
        "async_get_durable_adb_credential",
        AsyncMock(return_value=credential),
    )
    if refuse_at_connect:
        device = adb_protocol.AdbDeviceAsync
        connect = device.connect

        async def untrusted_connection(self: Any, **kwargs: Any) -> bool:
            if not policy.trusted:
                policy.passive_refusals += 1
                kwargs["auth_callback"](self)
            return await connect(self, **kwargs)

        monkeypatch.setattr(device, "connect", untrusted_connection)
    return policy


@pytest.mark.parametrize(
    ("refuse_at_connect", "allowed"),
    [
        pytest.param(False, True, id="probe-refusal-then-allowed"),
        pytest.param(True, True, id="connection-refusal-then-allowed"),
        pytest.param(False, False, id="owner-denies"),
    ],
)
async def test_finish_setup_offers_adb_only_after_consent_in_the_same_repair(
    panel: Any,  # noqa: F811
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    refuse_at_connect: bool,
    allowed: bool,
) -> None:
    client, url, issue_id = await _repair(panel, hass_client)
    hass, entry = panel.hass, panel.entry
    registry = ir.async_get(hass)
    auth_issue = adb_authorization_issue_id(entry.entry_id)
    adb = await _stand_in_for_untrusted_shelly(
        panel, monkeypatch, refuse_at_connect=refuse_at_connect
    )
    new_coordinator = HaPaneldDataUpdateCoordinator(
        hass, panel.coordinator.client, entry.entry_id
    )

    async def reload_entry(entry_id: str) -> bool:
        assert entry_id == entry.entry_id
        entry.runtime_data = SimpleNamespace(coordinator=new_coordinator)
        return True

    # Simulate reloading this entry while the real authorization helper runs.
    monkeypatch.setattr(hass.config_entries, "async_reload", reload_entry)

    response = await client.post(url, json={})
    assert response.status == 200
    consent = await response.json()
    assert consent["type"] == "form"
    assert consent["step_id"] == "authorize_adb"
    assert not consent["errors"]
    asked = await repair_text_as_read(
        hass, issue_id, "step.authorize_adb.description", consent
    )
    assert "Select Submit to ask Android on Panel" in asked
    assert adb.passive_refusals > 0
    assert adb.key_offers == []
    assert panel.state.connections == 0
    assert CONF_DEVICE_SETUP_OWED in entry.data
    assert registry.async_get_issue(DOMAIN, issue_id) is not None
    assert registry.async_get_issue(DOMAIN, auth_issue) is None

    adb.allow_on_offer = allowed
    response = await client.post(url, json={})
    assert response.status == 200
    progress = await response.json()
    assert progress["type"] == "progress"
    assert progress["step_id"] == "authorize_adb"
    assert progress["progress_action"] == "authorize_adb"
    waiting = await repair_text_as_read(
        hass, issue_id, "progress.authorize_adb", progress
    )
    assert "On Panel, select **Always allow from this computer**" in waiting
    async with asyncio.timeout(5):
        await hass.async_block_till_done()
        response = await client.post(url, json={})
    assert response.status == 200
    result = await response.json()
    assert adb.key_offers == [entry.data[CONF_ADDRESS]]
    assert registry.async_get_issue(DOMAIN, auth_issue) is None
    if allowed:
        assert result["type"] == "create_entry", result
        assert (panel.directory / "admin").exists()
        assert new_coordinator.last_update_success
        assert new_coordinator.data.health.discovery_id == DID
        assert entry.data[CONF_DEVICE_SETUP] == RECORDED
        assert CONF_DEVICE_SETUP_OWED not in entry.data
        assert registry.async_get_issue(DOMAIN, issue_id) is None
    else:
        assert result["type"] == "form"
        assert result["step_id"] == "authorize_adb"
        assert result["errors"] == {"base": "adb_still_unauthorized"}
        assert panel.state.connections == 0
        assert CONF_DEVICE_SETUP_OWED in entry.data
        assert registry.async_get_issue(DOMAIN, issue_id) is not None


async def test_stop_asking_while_adb_consent_is_open_prevents_a_key_offer(
    panel: Any,  # noqa: F811
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, url, issue_id = await _repair(panel, hass_client)
    adb = await _stand_in_for_untrusted_shelly(
        panel, monkeypatch, refuse_at_connect=False
    )
    response = await client.post(url, json={})
    assert response.status == 200
    assert (await response.json())["step_id"] == "authorize_adb"
    await _stop_asking(client, issue_id)

    response = await client.post(url, json={})
    assert response.status == 200
    assert (await response.json())["type"] == "create_entry"
    assert adb.key_offers == []
    assert panel.state.connections == 0
    assert CONF_DEVICE_SETUP_OWED not in panel.entry.data
    registry = ir.async_get(panel.hass)
    assert registry.async_get_issue(DOMAIN, issue_id) is None
    assert (
        registry.async_get_issue(
            DOMAIN, adb_authorization_issue_id(panel.entry.entry_id)
        )
        is None
    )


async def test_stop_asking_during_adb_progress_prevents_an_unstarted_key_offer(
    panel: Any,  # noqa: F811
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, url, issue_id = await _repair(panel, hass_client)
    hass = panel.hass
    adb = await _stand_in_for_untrusted_shelly(
        panel, monkeypatch, refuse_at_connect=False
    )
    started = asyncio.Event()
    resume = asyncio.Event()
    get_credential = config_flow.async_get_adb_credential

    async def paused_credential(hass: HomeAssistant) -> Any:
        started.set()
        await resume.wait()
        return await get_credential(hass)

    set_everywhere(
        monkeypatch, config_flow, "async_get_adb_credential", paused_credential
    )
    response = await client.post(url, json={})
    assert response.status == 200
    assert (await response.json())["step_id"] == "authorize_adb"
    response = await client.post(url, json={})
    assert response.status == 200
    assert (await response.json())["type"] == "progress"
    async with asyncio.timeout(5):
        try:
            await started.wait()
            await _stop_asking(client, issue_id)
        finally:
            resume.set()
        await hass.async_block_till_done()

    assert adb.key_offers == []
    response = await client.post(url, json={})
    assert response.status == 200
    assert (await response.json())["type"] == "create_entry"
    assert CONF_DEVICE_SETUP_OWED not in panel.entry.data
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_stop_asking_during_adb_handshake_prevents_public_key_packet(
    panel: Any,  # noqa: F811
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    adb_signer: PythonRSASigner,  # noqa: F811
) -> None:
    client, url, issue_id = await _repair(panel, hass_client)
    hass = panel.hass
    signed = asyncio.Event()
    reject_signature = asyncio.Event()
    writers: list[_FakeConnectionWriter] = []

    class PausedHandshakeWriter(_FakeConnectionWriter):
        async def drain(self) -> None:
            if any(
                packet[:2] == (adb_constants.AUTH, adb_constants.AUTH_SIGNATURE)
                for packet in _sent_adb_packets(self)
            ):
                signed.set()

    def challenge(reader: asyncio.StreamReader, token: bytes) -> None:
        packet = AdbMessage(adb_constants.AUTH, adb_constants.AUTH_TOKEN, 0, token)
        reader.feed_data(packet.pack() + token)

    async def open_connection(
        host: str, port: int
    ) -> tuple[asyncio.StreamReader, _FakeConnectionWriter]:
        assert (host, port) == (panel.coordinator.client.address.host, 5555)
        reader = _AllowGatedReader(reject_signature)
        challenge(reader, b"a" * 20)
        if len(writers) == 1:
            writer = PausedHandshakeWriter()
            reader.approve = lambda: challenge(reader, b"b" * 20)
        else:
            writer = _FakeConnectionWriter()
            challenge(reader, b"b" * 20)
            reader.feed_eof()
        writers.append(writer)
        return reader, writer

    # Restore the real preflight that the panel fixture replaces. Both the
    # passive probe and the explicit wait now run through adb_shell.
    set_everywhere(
        monkeypatch,
        provisioning,
        "async_probe_install_target",
        _PROBE_INSTALL_TARGET,
    )
    monkeypatch.setattr(asyncio, "open_connection", open_connection)
    credential = adb_credentials.AdbCredential(adb_signer, "key")
    set_everywhere(
        monkeypatch,
        adb_credentials,
        "async_get_durable_adb_credential",
        AsyncMock(return_value=credential),
    )
    set_everywhere(
        monkeypatch,
        config_flow,
        "async_get_adb_credential",
        AsyncMock(return_value=credential),
    )

    response = await client.post(url, json={})
    assert response.status == 200
    assert (await response.json())["step_id"] == "authorize_adb"
    assert len(writers) == 1 and writers[0].closed
    response = await client.post(url, json={})
    assert response.status == 200
    assert (await response.json())["type"] == "progress"
    async with asyncio.timeout(5):
        try:
            await signed.wait()
            await _stop_asking(client, issue_id)
        finally:
            reject_signature.set()
        await hass.async_block_till_done()

    packet_types = [
        packet[:2] for writer in writers for packet in _sent_adb_packets(writer)
    ]
    assert (adb_constants.AUTH, adb_constants.AUTH_RSAPUBLICKEY) not in packet_types
    assert all(writer.closed for writer in writers)
    response = await client.post(url, json={})
    assert response.status == 200
    assert (await response.json())["type"] == "create_entry"
    assert CONF_DEVICE_SETUP_OWED not in panel.entry.data
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_stop_asking_during_preflight_prevents_device_writes(
    panel: Any,  # noqa: F811
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, url, issue_id = await _repair(panel, hass_client)
    started = asyncio.Event()
    resume = asyncio.Event()
    refresh = panel.coordinator.async_refresh

    async def paused_refresh() -> None:
        started.set()
        await resume.wait()
        await refresh()

    monkeypatch.setattr(panel.coordinator, "async_refresh", paused_refresh)
    submitting = asyncio.create_task(client.post(url, json={}))
    try:
        await asyncio.wait_for(started.wait(), 5)
        await _stop_asking(client, issue_id)
    finally:
        resume.set()
        result = await submitting
    assert (await result.json())["type"] == "create_entry"
    assert panel.state.connections == 0
    assert CONF_DEVICE_SETUP_OWED not in panel.entry.data
    assert ir.async_get(panel.hass).async_get_issue(DOMAIN, issue_id) is None


@pytest.mark.parametrize("unauthorized_result", ["probe", "connect"])
async def test_unauthorized_result_after_stop_asking_does_not_raise_another_repair(
    panel: Any,  # noqa: F811
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    unauthorized_result: str,
) -> None:
    client, url, issue_id = await _repair(panel, hass_client)
    started = asyncio.Event()
    resume = asyncio.Event()

    async def unauthorized_probe(*args: Any, **kwargs: Any) -> Any:
        started.set()
        await resume.wait()
        return provisioning.InstallTargetProbe(
            provisioning.InstallTargetState.ADB_UNAUTHORIZED
        )

    async def unauthorized_connect(*args: Any, **kwargs: Any) -> Any:
        started.set()
        await resume.wait()
        raise adb_protocol.InstallAdbError(
            adb_protocol.InstallAdbErrorCode.AUTHORIZATION_REQUIRED
        )

    if unauthorized_result == "probe":
        set_everywhere(
            monkeypatch, provisioning, "async_probe_install_target", unauthorized_probe
        )
    else:
        monkeypatch.setattr(adb_protocol, "_async_connect", unauthorized_connect)

    submitting = asyncio.create_task(client.post(url, json={}))
    try:
        await asyncio.wait_for(started.wait(), 5)
        await _stop_asking(client, issue_id)
    finally:
        resume.set()
        result = await submitting
    assert (await result.json())["type"] == "create_entry"
    registry = ir.async_get(panel.hass)
    assert registry.async_get_issue(DOMAIN, issue_id) is None
    assert (
        registry.async_get_issue(
            DOMAIN, adb_authorization_issue_id(panel.entry.entry_id)
        )
        is None
    )
    assert CONF_DEVICE_SETUP_OWED not in panel.entry.data
    assert panel.state.connections == 0


@pytest.mark.parametrize(
    ("before", "readback", "cleared"),
    [
        pytest.param("1", "", False, id="pending-then-omitted"),
        pytest.param("1", " home_pending=unread", False, id="pending-then-malformed"),
        pytest.param("1", " home_pending=1", False, id="still-pending"),
        pytest.param("1", " home_pending=0", True, id="explicitly-cleared"),
        pytest.param(None, "", True, id="legacy-own-home"),
        pytest.param("0", "", False, id="known-clear-then-omitted"),
    ],
)
async def test_submit_requires_confirmed_home_readback(
    panel: Any,  # noqa: F811
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    before: str | None,
    readback: str,
    cleared: bool,
) -> None:
    client, url, issue_id = await _repair(panel, hass_client)
    home = panel.directory / "home"
    if before == "1":
        home.write_text("com.vendor.launcher/.Home\n")
        (panel.directory / "home-lock").mkdir()
        (panel.directory / "flock.unavailable").touch()
    previous_home = home.read_text()
    baseline = SESSION_HEALTH.format(vc=1, pending=1)
    initial_token = "" if before is None else f" home_pending={before}"
    panel.state.health = parse_health_response(
        baseline.replace(" home_pending=1", initial_token)
    )
    device_cls = adb_protocol.AdbDeviceAsync
    close = device_cls.close

    async def close_after_claim(device: Any) -> None:
        await close(device)
        assert (panel.directory / "admin").exists()
        assert home.read_text() == previous_home
        assert not (panel.directory / "home_ack").exists()
        panel.state.health = parse_health_response(
            baseline.replace(" home_pending=1", readback)
        )

    monkeypatch.setattr(device_cls, "close", close_after_claim)
    response = await client.post(url, json={})
    assert response.status == 200
    result = await response.json()
    registry = ir.async_get(panel.hass)
    if cleared:
        assert result["type"] == "create_entry"
        assert CONF_DEVICE_SETUP_OWED not in panel.entry.data
        assert registry.async_get_issue(DOMAIN, issue_id) is None
    else:
        assert result["type"] == "form"
        assert result["errors"] == {"base": "panel_home_pending"}
        assert CONF_DEVICE_SETUP_OWED in panel.entry.data
        assert registry.async_get_issue(DOMAIN, issue_id) is not None


async def test_submit_settles_native_completion_seen_during_preflight(
    hass: HomeAssistant,
    hass_client: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert await async_setup_component(hass, "repairs", {})
    _prepare(panel, "updated_elsewhere")
    panel.state.health = replace(panel.state.health, panel_id="alpha")
    entry = panel.entry
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL}
    )
    await _set_up(hass, entry)
    connected = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, MANAGED
    )
    body = json.loads(STATUS_BODY)
    health = SESSION_HEALTH.format(vc=2, pending=0)

    async def respond() -> None:
        while True:
            message = await _receive(connected.client)
            event = message.get("event", {})
            if event.get("kind") != "manage":
                continue
            if event["op"] != "snapshot":
                await connected.reply(event, "refused", code="unknown_command")
                continue
            await connected.reply(
                event, "applied", result={"health": health, "status": json.dumps(body)}
            )

    local_target = AsyncMock(return_value=None)
    unauthorized = AsyncMock(
        return_value=provisioning.InstallTargetProbe(
            provisioning.InstallTargetState.ADB_UNAUTHORIZED
        )
    )
    monkeypatch.setattr(local_adb, "async_target", local_target)
    set_everywhere(
        monkeypatch, provisioning, "async_probe_install_target", unauthorized
    )
    issue_id = device_setup.device_setup_issue_id(entry.entry_id)
    adb_issue = adb_authorization_issue_id(entry.entry_id)
    registry = ir.async_get(hass)
    client = await hass_client()
    responder = asyncio.create_task(respond())
    try:
        await hass.async_block_till_done()
        url = await _open_repair(client, issue_id)
        assert CONF_DEVICE_SETUP_OWED in entry.data
        assert registry.async_get_issue(DOMAIN, issue_id) is not None
        assert registry.async_get_issue(DOMAIN, adb_issue) is None

        body["device_setup"] = {"admin_active": True, "vendor_setup_required": False}
        response = await client.post(url, json={})
        assert response.status == 200
        snapshot = entry.runtime_data.coordinator.data
        assert snapshot.status.device_setup_complete
        assert snapshot.setup_observation_revision is not None
        assert (await response.json())["type"] == "create_entry"
        local_target.assert_not_awaited()
        unauthorized.assert_not_awaited()
        assert panel.state.connections == 0
        assert CONF_DEVICE_SETUP_OWED not in entry.data
        assert registry.async_get_issue(DOMAIN, issue_id) is None
        assert registry.async_get_issue(DOMAIN, adb_issue) is None
    finally:
        responder.cancel()
        with suppress(asyncio.CancelledError):
            await responder
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("caller", ["repair", "operation"])
@pytest.mark.parametrize(
    "install_reason",
    [None, "unknown_reply", "helper_failure"],
    ids=["admitted", "unknown-reply", "helper-failure"],
)
@pytest.mark.parametrize("reached_build", [False, True], ids=["pending", "reached"])
async def test_setup_waits_for_saved_apk_build(
    panel: Any,  # noqa: F811
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    caller: str,
    reached_build: bool,
    install_reason: str | None,
) -> None:
    client, url, issue_id = await _repair(panel, hass_client)
    hass, entry = panel.hass, panel.entry
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            CONF_DEVICE_SETUP: RECORDED,
            CONF_DEVICE_SETUP_OWED: device_setup.OWED_UPDATE,
        },
    )
    build = ReleaseArtifact(
        "build-9001", "1.0.0", "panel.apk", "https://example.test/panel.apk", "0" * 64
    )
    target = "1.0.0 build 9001"
    await async_record_apk_submission(hass, entry.entry_id, target, build)
    if install_reason is not None:
        await async_record_update_failure(
            hass,
            entry.entry_id,
            entry.title,
            target,
            PanelInstallFailureError(
                entry.title, install_reason, "Install outcome unknown."
            ),
            artifact={"tag": build.tag, "version": build.version},
        )
        update_issue = panel_failure_issue_id(f"update:{entry.entry_id}")
        assert ir.async_get(hass).async_get_issue(DOMAIN, update_issue) is not None
    if reached_build:
        panel.state.health = replace(panel.state.health, version_code=9001)
        await panel.coordinator.async_refresh()
    manager = await async_get_install_job_manager(hass)
    address = panel.coordinator.client.address.stored_value
    assert await manager.async_find_active(address, address) is None

    # The pass runs once the panel runs the saved build. Finish setting up,
    # opened before the update failed, also waits for the update's own
    # Repair to confirm it; an operation's pass leaves itself to that
    # Repair's Try again while it stands.
    update_open = (
        ir.async_get(hass).async_get_issue(
            DOMAIN, panel_failure_issue_id(f"update:{entry.entry_id}")
        )
        is not None
    )
    ran = reached_build and not (
        install_reason is not None if caller == "repair" else update_open
    )
    if caller == "repair":
        response = await client.post(url, json={})
        assert response.status == 200
        result = await response.json()
        if install_reason is not None:
            # The dialog is older than the update Repair: it sends nothing.
            assert result["type"] == "abort", result
            assert result["reason"] == "update_unconfirmed"
        else:
            assert result["type"] == ("create_entry" if ran else "form")
            if not ran:
                assert result["errors"] == {"base": "panel_update_pending"}
    else:
        monkeypatch.setattr(device_setup, "SETUP_ATTEMPTS", 1)
        device_setup.async_start(hass, entry)
        async with asyncio.timeout(5):
            await hass.async_block_till_done(wait_background_tasks=True)

    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    if ran:
        assert (panel.directory / "admin").exists()
        assert entry.data[CONF_DEVICE_SETUP]["version_code"] == 9001
        assert CONF_DEVICE_SETUP_OWED not in entry.data
        assert issue is None
    else:
        assert panel.state.connections == 0
        assert not (panel.directory / "admin").exists()
        assert entry.data[CONF_DEVICE_SETUP] == RECORDED
        assert entry.data[CONF_DEVICE_SETUP_OWED] == device_setup.OWED_UPDATE
        # Beside the update's open Repair the setup is that Repair's Try
        # again, and Finish setting up does not show.
        assert (issue is None) is (install_reason is not None)


async def test_stop_asking_during_home_prevents_admin_grant(
    panel: Any,  # noqa: F811
    hass_client: Any,
    sent: list[str],  # noqa: F811
) -> None:
    client, url, issue_id = await _repair(panel, hass_client)
    panel.state.health = replace(
        panel.state.health, home_pending=True, home_pending_known=True
    )
    previous_home = "com.vendor.launcher/.Home\n"
    home = panel.directory / "home"
    home.write_text(previous_home)
    panel.state.pause_at = "notifications"
    submitting = asyncio.create_task(client.post(url, json={}))
    try:
        await asyncio.wait_for(panel.state.paused.wait(), 5)
        assert not (panel.directory / "admin").exists()
        await _stop_asking(client, issue_id)
        commands_before_resume = len(sent)
    finally:
        panel.state.resume.set()
        response = await submitting
    assert response.status == 200
    assert (await response.json())["type"] == "create_entry"
    assert not (panel.directory / "admin").exists()
    assert _changing(sent[commands_before_resume:]) == []
    assert home.read_text() == previous_home
    assert not (panel.directory / "home_ack").exists()
    assert CONF_DEVICE_SETUP_OWED not in panel.entry.data
    assert ir.async_get(panel.hass).async_get_issue(DOMAIN, issue_id) is None


@pytest.mark.parametrize(
    "changed", [None, "version", "build"], ids=["same", "version", "build"]
)
async def test_submit_verifies_available_build_identity_after_grant(
    panel: Any,  # noqa: F811
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    changed: str | None,
) -> None:
    client, url, issue_id = await _repair(panel, hass_client)
    panel.state.health = replace(
        panel.state.health, version="1.0.0", build="111", version_code=None
    )
    device_cls = adb_protocol.AdbDeviceAsync
    close = device_cls.close

    async def close_after_grant(device: Any) -> None:
        await close(device)
        assert (panel.directory / "admin").exists()
        changes = {"version": "1.0.1", "build": "222"}
        if changed is not None:
            panel.state.health = replace(
                panel.state.health, **{changed: changes[changed]}
            )

    monkeypatch.setattr(device_cls, "close", close_after_grant)
    response = await client.post(url, json={})
    assert response.status == 200
    result = await response.json()
    issue = ir.async_get(panel.hass).async_get_issue(DOMAIN, issue_id)
    if changed is None:
        assert result["type"] == "create_entry"
        assert CONF_DEVICE_SETUP_OWED not in panel.entry.data
        assert issue is None
    else:
        assert result["type"] == "form"
        assert result["errors"] == {"base": "panel_build_changed"}
        assert CONF_DEVICE_SETUP not in panel.entry.data
        assert CONF_DEVICE_SETUP_OWED in panel.entry.data
        assert issue is not None


async def test_submit_aborts_if_entry_is_removed_after_panel_grant(
    panel: Any,  # noqa: F811
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, url, issue_id = await _repair(panel, hass_client)
    hass, entry = panel.hass, panel.entry
    device_cls = adb_protocol.AdbDeviceAsync
    close = device_cls.close

    async def close_after_grant(device: Any) -> None:
        await close(device)
        assert (panel.directory / "admin").exists()
        await hass.config_entries.async_remove(entry.entry_id)

    monkeypatch.setattr(device_cls, "close", close_after_grant)
    response = await client.post(url, json={})
    assert response.status == 200
    result = await response.json()
    assert result["type"] == "abort"
    assert result["reason"] == "entry_removed"
    assert hass.config_entries.async_get_entry(entry.entry_id) is None
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert (panel.directory / "admin").exists()


@pytest.mark.parametrize("reached_build", [False, True], ids=["uncertain", "confirmed"])
async def test_clearing_update_repair_preserves_unverified_setup_debt(
    panel: Any,  # noqa: F811
    hass_client: Any,
    reached_build: bool,
) -> None:
    client, setup_url, issue_id = await _repair(panel, hass_client)
    hass, entry = panel.hass, panel.entry
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            CONF_DEVICE_SETUP: RECORDED,
            CONF_DEVICE_SETUP_OWED: device_setup.OWED_UPDATE,
        },
    )
    build = ReleaseArtifact(
        "build-9001", "1.0.0", "panel.apk", "https://example.test/panel.apk", "0" * 64
    )
    target = "1.0.0 build 9001"
    await async_record_apk_submission(hass, entry.entry_id, target, build)
    await async_record_update_failure(
        hass,
        entry.entry_id,
        entry.title,
        target,
        PanelInstallFailureError(
            entry.title, "unknown_reply", "Install outcome unknown."
        ),
        artifact={"tag": build.tag, "version": build.version},
    )
    update_issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    pre_response = await client.post(setup_url, json={})
    pre_result = await pre_response.json()
    assert pre_result["type"] == "abort", pre_result
    assert pre_result["reason"] == "update_unconfirmed"
    assert not (panel.directory / "admin").exists()

    response = await client.post(
        "/api/repairs/issues/fix",
        json={
            "handler": DOMAIN,
            "issue_id": update_issue_id,
        },
    )
    assert response.status == 200
    menu = await response.json()
    assert "clear_error" in menu["menu_options"], menu
    update_url = f"/api/repairs/issues/fix/{menu['flow_id']}"
    response = await client.post(update_url, json={"next_step_id": "clear_error"})
    assert (await response.json())["step_id"] == "clear_error"
    response = await client.post(update_url, json={})
    assert (await response.json())["type"] == "create_entry"
    assert ir.async_get(hass).async_get_issue(DOMAIN, update_issue_id) is None

    if reached_build:
        # A poll finds the build: Finish setting up comes back and finishes.
        entry.mock_state(hass, ConfigEntryState.LOADED)
        try:
            panel.state.health = replace(panel.state.health, version_code=9001)
            await panel.coordinator.async_refresh()
            setup_url = await _open_repair(client, issue_id)
            response = await client.post(setup_url, json={})
            result = await response.json()
        finally:
            entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
    else:
        await panel.coordinator.async_refresh()
    setup_issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert ir.async_get(hass).async_get_issue(DOMAIN, update_issue_id) is None
    if reached_build:
        assert result["type"] == "create_entry"
        assert CONF_DEVICE_SETUP_OWED not in entry.data
        assert entry.data[CONF_DEVICE_SETUP]["version_code"] == 9001
        assert setup_issue is None
        assert (panel.directory / "admin").exists()
    else:
        assert entry.data[CONF_DEVICE_SETUP_OWED] == device_setup.OWED_UPDATE
        assert entry.data[CONF_DEVICE_SETUP] == RECORDED
        # Cleared, not confirmed: Finish setting up stays folded away.
        assert setup_issue is None
        assert CONF_DEVICE_SETUP_AWAITS in entry.data
        assert panel.state.connections == 0
        assert not (panel.directory / "admin").exists()


async def test_stop_asking_disallows_late_adb_recover(
    hass: HomeAssistant,
    hass_client: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
) -> None:
    assert await async_setup_component(hass, "repairs", {})
    _prepare(panel, "updated_elsewhere")
    panel.state.health = replace(panel.state.health, panel_id="alpha")
    entry = panel.entry
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL}
    )
    await _set_up(hass, entry)
    connected = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, [*MANAGED, "local_adb"]
    )
    started, resume = asyncio.Event(), asyncio.Event()
    after_stop: list[str] = []
    health = SESSION_HEALTH.format(vc=2, pending=0)

    async def respond() -> None:
        while True:
            message = await _receive(connected.client)
            event = message.get("event", {})
            if event.get("kind") != "manage":
                continue
            op = event["op"]
            if resume.is_set():
                after_stop.append(op)
            if op == "snapshot":
                result = {"health": health, "status": STATUS_BODY}
            elif op == "adb.ready":
                result = {
                    "ready": True,
                    "managed": True,
                    "recovery_hold": False,
                    "build_id": "a" * 64,
                }
            elif op == "adb.prepare":
                started.set()
                await resume.wait()
                sha = "c" * 64
                result = {
                    "path": (
                        f"/data/user/0/{PACKAGE}/cache/adb-recovery/managed-{sha}"
                    ),
                    "sha256": sha,
                    "build_id": "b" * 64,
                    "lease": "d" * 32,
                }
            elif op == "adb.release":
                result = {"released": True}
            else:
                await connected.reply(event, "refused", code="unknown_command")
                continue
            await connected.reply(event, "applied", result=result)

    issue_id = device_setup.device_setup_issue_id(entry.entry_id)
    client = await hass_client()
    responder = asyncio.create_task(respond())
    try:
        await hass.async_block_till_done()
        url = await _open_repair(client, issue_id)
        assert CONF_DEVICE_SETUP_OWED in entry.data
        submitting = asyncio.create_task(client.post(url, json={}))
        try:
            await asyncio.wait_for(started.wait(), 5)
            await _stop_asking(client, issue_id)
            assert CONF_DEVICE_SETUP_OWED not in entry.data
        finally:
            resume.set()
            submitted = await asyncio.wait_for(submitting, 8)
        assert submitted.status == 200
        assert (await submitted.json())["type"] == "create_entry"
        assert "adb.recover" not in after_stop
        assert panel.state.connections == 0
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    finally:
        responder.cancel()
        with suppress(asyncio.CancelledError):
            await responder
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    "newest", [3, 4], ids=["runs-the-newest", "newer-release-published"]
)
@pytest.mark.parametrize(
    "clear_report", [False, True], ids=["visible-control", "cleared"]
)
async def test_successor_completion_after_update_report_dismissal(
    hass: HomeAssistant,
    hass_client: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    clear_report: bool,
    newest: int,
) -> None:
    """A fresh signed successor can settle the pending APK after Clear error.

    So can one that is no longer the newest, when an update sent it here.
    """
    assert await async_setup_component(hass, "repairs", {})
    _prepare(panel, "updated_elsewhere")
    panel.state.health = replace(panel.state.health, panel_id="alpha")
    entry = panel.entry
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_UPDATE}
    )
    await _set_up(hass, entry)
    _verified_successor_feed(hass, monkeypatch, newest)
    runtime_coordinator = entry.runtime_data.coordinator
    connected = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, MANAGED
    )
    status_body = json.loads(STATUS_BODY)
    status_body["home_ui"] = {
        "state": "ready",
        "reason": "home_ready",
        "evidence": "dashboard_visible",
    }
    status_body["device_setup"] = {"admin_active": True, "vendor_setup_required": False}
    running_code = 1
    operations: list[str] = []

    async def respond() -> None:
        while True:
            message = await _receive(connected.client)
            event = message.get("event", {})
            if event.get("kind") != "manage":
                continue
            op = event["op"]
            operations.append(op)
            if op == "snapshot":
                health_line = SESSION_HEALTH.format(vc=running_code, pending=0).replace(
                    "build=2000", f"build=200{running_code}"
                )
                result = {"health": health_line, "status": json.dumps(status_body)}
            elif op == "status":
                result = status_body
            else:
                await connected.reply(event, "refused", code="unknown_command")
                continue
            await connected.reply(event, "applied", result=result)

    responder = asyncio.create_task(respond())
    try:
        failure_issue = await _record_unknown_update(hass, entry)
        if newest != 3:
            sent = ReleaseArtifact(
                "build-3", "1.0.0", "panel.apk", "https://example.test/3", "3" * 64
            )
            await async_record_apk_submission(
                hass, entry.entry_id, "1.0.0 build 3", sent
            )
        setup_issue = device_setup.device_setup_issue_id(entry.entry_id)
        assert ir.async_get(hass).async_get_issue(DOMAIN, failure_issue) is not None
        client = await hass_client()
        await runtime_coordinator.async_refresh()
        assert runtime_coordinator.data.health.version_code == 1
        assert entry.data[CONF_DEVICE_SETUP_OWED] == device_setup.OWED_UPDATE
        # One problem, one Repair: the update's takes in the owed setup.
        assert ir.async_get(hass).async_get_issue(DOMAIN, setup_issue) is None
        if clear_report:
            await _dismiss_update_report(client, failure_issue)
            assert ir.async_get(hass).async_get_issue(DOMAIN, failure_issue) is None
            # Cleared while the APK is unverified: that confirms nothing, so
            # Finish setting up waits for the panel to run the update's build.
            assert ir.async_get(hass).async_get_issue(DOMAIN, setup_issue) is None
            assert CONF_DEVICE_SETUP_AWAITS in entry.data

        running_code = 3
        await runtime_coordinator.async_refresh()
        assert runtime_coordinator.data.health.version_code == 3
        assert runtime_coordinator.data.status.device_setup_complete
        assert set(operations) <= {"snapshot", "status"}
        assert CONF_DEVICE_SETUP_OWED not in entry.data
        assert CONF_DEVICE_SETUP_AWAITS not in entry.data
        assert ir.async_get(hass).async_get_issue(DOMAIN, setup_issue) is None
        assert ir.async_get(hass).async_get_issue(DOMAIN, failure_issue) is None
    finally:
        responder.cancel()
        with suppress(asyncio.CancelledError):
            await responder
        await hass.config_entries.async_unload(entry.entry_id)


def _verified_successor_feed(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, newest: int = 3
) -> None:
    candidate = FeedBuild(
        version_code=newest,
        version_name="1.0.0",
        apk_url=URL("https://example.test/panel-3.apk"),
        apk_sha256="a" * 64,
        apk_size=3,
        commit="0" * 40,
        database_compatibility="hapaneld-db:v1:ha-paneld.db:11:14",
        min_sdk=26,
        published="2026-11-24T00:00:00Z",
        package_id=PACKAGE,
        launch_component=LAUNCH_COMPONENTS[PACKAGE][0],
        protocol_min=5,
        protocol_max=5,
    )
    feed = BuildFeedCoordinator(hass, URL("https://example.test/feed"))
    feed.data = BuildFeed(channel="maintainer", builds=(candidate,))
    feed.last_update_success = True
    feed._verified_apks[candidate.apk_sha256] = b"apk"
    monkeypatch.setattr(coordinator, "async_get_feed_coordinator", lambda _hass: feed)


async def _record_unknown_update(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    build = ReleaseArtifact(
        "build-2", "1.0.0", "panel.apk", "https://example.test/panel.apk", "0" * 64
    )
    target = "1.0.0 build 2"
    await async_record_apk_submission(hass, entry.entry_id, target, build)
    await async_record_update_failure(
        hass,
        entry.entry_id,
        entry.title,
        target,
        PanelInstallFailureError(
            entry.title, "unknown_reply", "Install outcome unknown."
        ),
        artifact={"tag": build.tag, "version": build.version},
    )
    return panel_failure_issue_id(f"update:{entry.entry_id}")


async def _dismiss_update_report(client: Any, issue_id: str) -> None:
    response = await client.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    menu = await response.json()
    assert "clear_error" in menu["menu_options"], menu
    url = f"/api/repairs/issues/fix/{menu['flow_id']}"
    response = await client.post(url, json={"next_step_id": "clear_error"})
    assert (await response.json())["step_id"] == "clear_error"
    response = await client.post(url, json={})
    assert (await response.json())["type"] == "create_entry"


@pytest.mark.parametrize("update_report", ["none", "visible", "dismissed", "ignored"])
async def test_finish_setup_waits_for_a_hidden_unverified_update(
    panel: Any,  # noqa: F811
    hass_client: Any,
    hass_ws_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    sent: list[str],  # noqa: F811
    update_report: str,
) -> None:
    """A dismissed update is not a confirmed one.

    Whether the owner cleared or ignored the update's Repair, Finish setting
    up stays folded into the unverified update, and nothing reaches the panel.
    """
    await _prepare_repair(panel)
    hass, entry = panel.hass, panel.entry
    entry.mock_state(hass, ConfigEntryState.LOADED)
    try:
        await _hidden_unverified_update(
            panel, hass_client, hass_ws_client, monkeypatch, sent, update_report
        )
    finally:
        entry.mock_state(hass, ConfigEntryState.NOT_LOADED)


async def _hidden_unverified_update(
    panel: Any,  # noqa: F811
    hass_client: Any,
    hass_ws_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    sent: list[str],  # noqa: F811
    update_report: str,
) -> None:
    hass, entry = panel.hass, panel.entry
    setup_issue = device_setup.device_setup_issue_id(entry.entry_id)
    stage = AsyncMock()
    commit = AsyncMock()
    monkeypatch.setattr(HaPaneldClient, "async_stage_apk", stage)
    monkeypatch.setattr(HaPaneldClient, "async_commit_apk", commit)
    client = await hass_client()
    issues = ir.async_get(hass)
    if update_report == "none":
        # The setup Repair alone has no way to an update.
        response = await client.post(
            "/api/repairs/issues/fix",
            json={"handler": DOMAIN, "issue_id": setup_issue},
        )
        menu = await response.json()
        assert menu["menu_options"] == [
            "confirm_setup",
            "support",
            "stop_asking",
        ]
        return
    update_issue = await _record_unknown_update(hass, entry)
    assert issues.async_get_issue(DOMAIN, update_issue) is not None
    # One problem, one Repair: the update's takes in the setup it owes.
    assert issues.async_get_issue(DOMAIN, setup_issue) is None
    if update_report == "dismissed":
        await _dismiss_update_report(client, update_issue)
        assert issues.async_get_issue(DOMAIN, update_issue) is None
        assert entry.data[CONF_DEVICE_SETUP_AWAITS] == [
            {"target_version": "1.0.0 build 2"}
        ]
    if update_report == "ignored":
        ws = await hass_ws_client(hass)
        await ws.send_json_auto_id(
            {
                "type": "repairs/ignore_issue",
                "domain": DOMAIN,
                "issue_id": update_issue,
                "ignore": True,
            }
        )
        assert (await ws.receive_json())["success"]
        ignored = issues.async_get_issue(DOMAIN, update_issue)
        assert ignored is not None and ignored.dismissed_version is not None
    await hass.async_block_till_done()
    assert issues.async_get_issue(DOMAIN, setup_issue) is None
    assert await async_setup_update_pending(hass, entry.entry_id)
    assert CONF_DEVICE_SETUP_OWED in entry.data
    assert panel.state.connections == 0
    assert sent == []
    stage.assert_not_awaited()
    commit.assert_not_awaited()


async def test_a_restart_with_an_unverified_update_shows_one_repair_at_a_time(
    panel: Any,  # noqa: F811
    hass_client: Any,
    sent: list[str],  # noqa: F811
) -> None:
    """The order an owner saw fail on main.

    A panel's update APK was submitted and never verified, and Home Assistant
    restarted. The update Repair came back from the failure store and the
    entry's setup raised Finish setting up beside it; Finish setting up was
    refused because the update was unverified. Now only the update Repair
    shows. Clearing its error confirms nothing: no Repair shows until a poll
    finds the panel running the APK, and then Finish setting up runs.
    """
    hass, entry = panel.hass, panel.entry
    assert await async_setup_component(hass, "repairs", {})
    hass.config.components.add(DOMAIN)
    _prepare(panel, "no_record")
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_UPDATE}
    )
    await panel.coordinator.async_refresh()
    build = ReleaseArtifact(
        "build-2", "1.0.0", "panel.apk", "https://example.test/panel.apk", "0" * 64
    )
    await async_record_apk_submission(hass, entry.entry_id, "1.0.0 build 2", build)
    update_issue = panel_failure_issue_id(f"update:{entry.entry_id}")
    setup_issue = device_setup.device_setup_issue_id(entry.entry_id)
    issues = ir.async_get(hass)
    client = await hass_client()

    # Home Assistant starts: the listener, then the saved Repairs, then the entry.
    device_setup.async_follow_update_repairs(hass)
    await async_reconcile_issues(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    try:
        device_setup.async_reconcile(hass, entry)
        assert issues.async_get_issue(DOMAIN, update_issue) is not None
        assert issues.async_get_issue(DOMAIN, setup_issue) is None

        await _dismiss_update_report(client, update_issue)
        assert issues.async_get_issue(DOMAIN, update_issue) is None
        assert issues.async_get_issue(DOMAIN, setup_issue) is None

        # The poll finds the panel still on its old build.
        await panel.coordinator.async_refresh()
        assert issues.async_get_issue(DOMAIN, setup_issue) is None
        assert panel.state.connections == 0
        assert _changing(sent) == []

        panel.state.health = replace(
            panel.state.health, version="1.0.0", build="2", version_code=2
        )
        await panel.coordinator.async_refresh()
        assert CONF_DEVICE_SETUP_AWAITS not in entry.data
        assert issues.async_get_issue(DOMAIN, setup_issue) is not None
        response = await client.post(
            "/api/repairs/issues/fix",
            json={"handler": DOMAIN, "issue_id": setup_issue},
        )
        url = f"/api/repairs/issues/fix/{(await response.json())['flow_id']}"
        response = await client.post(url, json={"next_step_id": "confirm_setup"})
        assert (await response.json())["step_id"] == "confirm_setup"
        response = await client.post(url, json={})
        assert (await response.json())["type"] == "create_entry"
        assert CONF_DEVICE_SETUP_OWED not in entry.data
        assert issues.async_get_issue(DOMAIN, setup_issue) is None
    finally:
        entry.mock_state(hass, ConfigEntryState.NOT_LOADED)


async def test_an_open_finish_dialog_waits_for_a_cleared_update(
    panel: Any,  # noqa: F811
    hass_client: Any,
) -> None:
    """Finish setting up, opened before an update failed, waits for that update.

    The update delivered no APK, so nothing else fences the pass: clearing its
    Repair leaves the build it named unconfirmed until the panel runs it.
    """
    client, url, setup_issue = await _repair(panel, hass_client)
    hass, entry = panel.hass, panel.entry
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            CONF_DEVICE_SETUP: RECORDED,
            CONF_DEVICE_SETUP_OWED: device_setup.OWED_UPDATE,
        },
    )
    await async_record_update_failure(
        hass,
        entry.entry_id,
        entry.title,
        "1.0.0 build 9001",
        RuntimeError("download timed out"),
    )
    update_issue = panel_failure_issue_id(f"update:{entry.entry_id}")
    await _dismiss_update_report(client, update_issue)
    assert not await async_setup_update_pending(hass, entry.entry_id)

    response = await client.post(url, json={})
    result = await response.json()
    # The open dialog sends nothing and keeps what is owed for the update.
    assert result["type"] == "abort", result
    assert result["reason"] == "update_unconfirmed"
    assert panel.state.connections == 0
    assert entry.data[CONF_DEVICE_SETUP] == RECORDED
    assert entry.data[CONF_DEVICE_SETUP_OWED] == device_setup.OWED_UPDATE

    # The panel now runs the build: a poll confirms it, and Finish setting
    # up comes back and finishes.
    entry.mock_state(hass, ConfigEntryState.LOADED)
    try:
        panel.state.health = replace(panel.state.health, version_code=9001)
        await panel.coordinator.async_refresh()
        assert CONF_DEVICE_SETUP_AWAITS not in entry.data
        assert ir.async_get(hass).async_get_issue(DOMAIN, setup_issue) is not None
        url = await _open_repair(client, setup_issue)
        response = await client.post(url, json={})
        assert (await response.json())["type"] == "create_entry"
    finally:
        entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
    assert CONF_DEVICE_SETUP_OWED not in entry.data
    assert entry.data[CONF_DEVICE_SETUP]["version_code"] == 9001
    assert ir.async_get(hass).async_get_issue(DOMAIN, setup_issue) is None


@pytest.mark.parametrize("already_running", [True, False], ids=["live", "stale-menu"])
async def test_finish_setup_does_not_report_a_running_update_as_failed(
    panel: Any,  # noqa: F811
    hass_client: Any,
    already_running: bool,
) -> None:
    setup_issue = await _prepare_repair(panel)
    hass, entry = panel.hass, panel.entry
    client = await hass_client()
    issues = ir.async_get(hass)
    update_issue = panel_failure_issue_id(f"update:{entry.entry_id}")
    if already_running:
        assert claim_panel_operation(hass, entry.entry_id)
    try:
        if already_running:
            build = ReleaseArtifact(
                "build-2",
                "1.0.0",
                "panel.apk",
                "https://example.test/panel.apk",
                "0" * 64,
            )
            await async_record_apk_submission(
                hass, entry.entry_id, "1.0.0 build 2", build
            )
        response = await client.post(
            "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": setup_issue}
        )
        assert response.status == 200
        menu = await response.json()
        url = f"/api/repairs/issues/fix/{menu['flow_id']}"
        if not already_running:
            # The dialog was opened from a list shown before the update ran.
            assert claim_panel_operation(hass, entry.entry_id)
        response = await client.post(url, json={"next_step_id": "confirm_setup"})
        assert (await response.json())["step_id"] == "confirm_setup"
        response = await client.post(url, json={})
        assert response.status == 200
        assert (await response.json())["errors"] == {"base": "panel_busy"}
        assert issues.async_get_issue(DOMAIN, update_issue) is None
        assert issues.async_get_issue(DOMAIN, setup_issue) is not None
        assert panel.state.connections == 0
    finally:
        release_panel_operation(hass, entry.entry_id)


@pytest.mark.parametrize(
    ("dismiss", "home_ready"),
    [(False, True), (True, True), (True, False)],
    ids=["visible", "dismissed", "dismissed-missing-home"],
)
async def test_http_signed_successor_settles_setup_receipt(
    panel: Any,  # noqa: F811
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    dismiss: bool,
    home_ready: bool,
) -> None:
    client, setup_url, setup_issue = await _repair(panel, hass_client)
    hass, entry = panel.hass, panel.entry
    _verified_successor_feed(hass, monkeypatch)
    status = AsyncMock(
        return_value=PanelStatus(
            0,
            0,
            home_ui={
                "state": "ready",
                "reason": "home_ready",
                "evidence": "dashboard_visible",
            }
            if home_ready
            else None,
        )
    )
    monkeypatch.setattr(HaPaneldClient, "async_get_status", status)
    failure_issue = await _record_unknown_update(hass, entry)
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, failure_issue) is not None
    if dismiss:
        await _dismiss_update_report(client, failure_issue)
        assert issues.async_get_issue(DOMAIN, failure_issue) is None

    panel.state.health = replace(panel.state.health, build="3", version_code=3)
    await panel.coordinator.async_refresh()
    assert panel.coordinator.data.health.version_code == 3
    if dismiss:
        # This one poll confirms the update the owner cleared, only where the
        # panel proved it runs the build.
        assert (CONF_DEVICE_SETUP_AWAITS in entry.data) is not home_ready
    response = await client.post(setup_url, json={})
    assert response.status == 200
    result = await response.json()
    if home_ready:
        assert result["type"] == "create_entry", result
        assert panel.state.connections == 1
        assert CONF_DEVICE_SETUP_OWED not in entry.data
        assert issues.async_get_issue(DOMAIN, setup_issue) is None
        assert any(call.kwargs.get("home_proof") for call in status.await_args_list)
    else:
        # Still unconfirmed: the dialog sends nothing and keeps the debt.
        assert result["type"] == "abort", result
        assert result["reason"] == "update_unconfirmed"
        assert panel.state.connections == 0
        assert CONF_DEVICE_SETUP_OWED in entry.data
    assert await async_setup_update_pending(hass, entry.entry_id) is (not home_ready)
    assert issues.async_get_issue(DOMAIN, failure_issue) is None


async def test_finish_setup_stops_for_an_update_that_fails_during_its_refresh(
    panel: Any,  # noqa: F811
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The update Repair appears while Finish setting up refreshes the panel.

    The dialog was right to open, but the pass now belongs to that update:
    nothing is sent, and what is owed stays for its Try again.
    """
    client, url, _setup_issue = await _repair(panel, hass_client)
    hass, entry = panel.hass, panel.entry
    refresh = panel.coordinator.async_refresh

    async def refresh_as_an_update_fails() -> None:
        await refresh()
        await async_record_update_failure(
            hass,
            entry.entry_id,
            entry.title,
            "1.0.0 build 9001",
            RuntimeError("download timed out"),
        )

    monkeypatch.setattr(panel.coordinator, "async_refresh", refresh_as_an_update_fails)
    response = await client.post(url, json={})
    result = await response.json()
    assert result["errors"] == {"base": "panel_update_unverified"}, result
    assert panel.state.connections == 0
    assert entry.data[CONF_DEVICE_SETUP_OWED] == device_setup.OWED_INSTALL
