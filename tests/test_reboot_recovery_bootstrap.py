"""A panel that comes back from a reboot gets its ADB recovery daemon again.

On a rooted panel whose app has no working su, only Panel Assistant's network
ADB route can start the recovery daemon that closes ADB. The device setup pass
ran once, inside the install, so nothing else would start it after a reboot:
the poll starts it when that pass saw root and the daemon does not answer, at
most twice per panel boot.
"""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import re
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant import (
    adb_credentials,
    device_setup,
    install_network,
    provisioning,
)
from custom_components.panel_assistant import adb_protocol as adb
from custom_components.panel_assistant import coordinator as coordinator_module
from custom_components.panel_assistant.adb_credentials import AdbCredential
from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP,
    CONF_INSTALL_APPS_PENDING,
    DEVICE_SETUP_ADOPT,
)
from custom_components.panel_assistant.transport_sessions import async_get_sessions

from .install_adb_fakes import _identity_root_output, _identity_sections, _section
from .patch_bindings import set_everywhere
from .test_availability import _load
from .test_management import MANAGED, STATUS_BODY, _connect
from .test_transport import DID, HEALTH, WsClientFactory, _receive

PACKAGE = "io.panelassistant.android"
HEALTH_LINE = (
    f"ha-paneld 1.0.0 panel=alpha build=2000 cfg=1a2b3c4d did={DID}"
    f" identity=install vc=1200 proto=5-5 pkg={PACKAGE}"
    " setup_complete=1 home_pending=0\n"
)
PINNED = "192.168.1.50"
SHA = "a" * 64
BUILD = "b" * 64
PREPARED = {
    "path": f"/data/user/0/{PACKAGE}/cache/adb-recovery/managed-{SHA}",
    "sha256": SHA,
    "build_id": BUILD,
}


def _shell_result(body: bytes) -> dict[str, Any]:
    return {
        "stdout_b64": base64.b64encode(body).decode(),
        "exit_code": 0,
        "timed_out": False,
        "truncated": False,
    }


def _answer_shell(command: str, route: str = "adbd") -> bytes:
    nonce = re.search(r"HAPANELD_(\w+?)_BEGIN:([a-f0-9]{32})", command)
    assert nonce is not None
    prefix, value = nonce[1], nonce[2]
    if prefix == "ID":
        return (
            "\n".join(
                [
                    f"HAPANELD_ID_BEGIN:{value}",
                    *_identity_sections("ID", value),
                    f"HAPANELD_ID_END:{value}",
                ]
            )
            + "\n"
        ).encode()
    if prefix == "POSTURE":
        # The ADB route's own posture: root adbd (uid 0), a shell with a
        # working su, or neither. The app itself has no su.
        return _identity_root_output(
            value,
            uid="0" if route == "adbd" else "2000",
            su_lines=["present" if route == "su" else "absent"],
        )
    if prefix == "DELEGATE":
        return (
            "\n".join(
                [
                    f"HAPANELD_DELEGATE_BEGIN:{value}",
                    f"HAPANELD_SU_BEGIN:{value}",
                    *_section("SU", "UID", value, ["0"], 0),
                    f"HAPANELD_SU_END:{value}",
                    f"HAPANELD_DELEGATE_END:{value}:0",
                ]
            )
            + "\n"
        ).encode()
    if prefix == "BOOTSTRAP":
        return (
            f"HAPANELD_BOOTSTRAP_BEGIN:{value}\nlaunched\n"
            f"HAPANELD_BOOTSTRAP_END:{value}:0\n"
        ).encode()
    assert prefix == "ADMIN", command
    return (
        f"HAPANELD_ADMIN_BEGIN:{value}\nactive\nhome:other/.Home\n"
        f"HAPANELD_ADMIN_END:{value}:0\n"
    ).encode()


class _Panel:
    """One booted panel: its daemon state, its network ADB and its sessions."""

    def __init__(self, daemon_running: bool, route: str = "adbd") -> None:
        self.daemon_running = daemon_running
        self.route = route
        self.requests: list[str] = []
        self.bootstraps: list[str] = []
        self.network_hosts: list[str] = []
        self.failed_launches = 0
        self.leases: list[str] = []
        self.released: list[str] = []

    async def serve(self, panel: Any) -> None:
        while True:
            message = await _receive(panel.client)
            if message.get("type") != "event":
                # The acknowledgement of an answer; replies read none.
                continue
            event = message["event"]
            if event.get("kind") != "manage":
                continue
            op = event["op"]
            self.requests.append(op)
            if op == "snapshot":
                result: dict[str, Any] = {"health": HEALTH_LINE, "status": STATUS_BODY}
            elif op == "adb.ready":
                result = {
                    "ready": self.daemon_running,
                    "managed": True,
                    "recovery_hold": False,
                    "build_id": BUILD if self.daemon_running else None,
                }
            elif op == "adb.prepare":
                assert event["args"] == {"leased": True}
                lease = f"{len(self.leases) + 1:032x}"
                self.leases.append(lease)
                result = {**PREPARED, "lease": lease}
            elif op == "adb.release":
                assert self.daemon_running
                lease = event["args"]["lease"]
                assert event["args"] == {"sha256": SHA, "lease": lease}
                assert lease in self.leases and lease not in self.released
                self.released.append(lease)
                result = {"released": True}
            elif op == "adb.shell":
                result = _shell_result(
                    _answer_shell(event["args"]["command"], self.route)
                )
            else:
                await panel.reply(event, "refused", code="unknown_command")
                continue
            await panel.reply(event, "applied", result=result)

    def network_device(self, host: str) -> Any:
        state = self

        class _NetworkAdb:
            async def streaming_shell(
                self, command: str, **_kwargs: Any
            ) -> AsyncIterator[bytes]:
                body = _answer_shell(command, state.route)
                if b"BOOTSTRAP_BEGIN" in body:
                    assert PREPARED["path"] in command and SHA in command
                    assert command.startswith("su 0 ") is (state.route == "su")
                    state.bootstraps.append(host)
                    if state.failed_launches:
                        state.failed_launches -= 1
                        body = body.replace(b"\nlaunched\n", b"\n").replace(
                            b":0\n", b":1\n"
                        )
                    else:
                        state.daemon_running = True
                yield body

            async def close(self) -> None:
                return None

        self.network_hosts.append(host)
        return _NetworkAdb()


@pytest.fixture
def network_adb(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The panel's original network ADB route, reached only by its pinned address."""
    state: dict[str, Any] = {"panel": None, "pinned_did": DID}
    original_connect = adb._async_connect

    async def connect(target: Any, signer: Any, *, authorize: bool = True) -> Any:
        if target.local_shell is not None:
            return await original_connect(target, signer, authorize=authorize)
        return state["panel"].network_device(target.address.host)

    async def resolve(_hass: Any, _address: Any) -> frozenset[Any]:
        return frozenset({ipaddress.ip_address(PINNED)})

    async def health(self: HaPaneldClient) -> Any:
        if self.address.host == PINNED:
            # The identity the pinned address itself answers with.
            return replace(HEALTH, discovery_id=state["pinned_did"])
        return HEALTH

    monkeypatch.setattr(adb, "_async_connect", connect)
    monkeypatch.setattr(install_network, "_async_resolve", resolve)
    monkeypatch.setattr(HaPaneldClient, "async_get_health", health)
    monkeypatch.setattr(
        HaPaneldClient, "async_get_status", AsyncMock(return_value=None)
    )
    set_everywhere(
        monkeypatch,
        adb_credentials,
        "async_get_durable_adb_credential",
        AsyncMock(return_value=AdbCredential(object(), "original-key")),
    )
    set_everywhere(
        monkeypatch,
        provisioning,
        "async_probe_install_target",
        AsyncMock(
            return_value=provisioning.InstallTargetProbe(
                provisioning.InstallTargetState.INSTALLED,
                "Test Panel",
                "SERIAL-1",
                "arm64-v8a",
                34,
            )
        ),
    )
    return state


async def _rebooted_panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    user: Any,
    token: str,
    network_adb: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    *,
    daemon_after_boot: bool,
    route: str = "adbd",
) -> tuple[Any, _Panel, list[float], list[asyncio.Task[None]]]:
    """Finish the install's setup pass, then reboot the panel into a fresh session."""
    now = [1000.0]
    monkeypatch.setattr(coordinator_module, "monotonic", lambda: now[0])
    health = replace(
        HEALTH,
        discovery_id=DID,
        package=PACKAGE,
        setup_complete=True,
        home_pending_known=True,
    )
    with patch.multiple(
        HaPaneldClient,
        async_get_health=AsyncMock(return_value=health),
        async_get_status=AsyncMock(return_value=None),
    ):
        entry = await _load(hass, user.id, unique_id=DID)
    # A rootless panel never had a daemon; its pass finishes over network ADB.
    before = _Panel(daemon_running=route != "rootless", route=route)
    network_adb["panel"] = before
    first = await _connect(hass, hass_ws_client, token, [*MANAGED, "local_adb"])
    tasks = [asyncio.create_task(before.serve(first))]
    # A poll over the session reads the finished setup; then the install the
    # owner started runs the device setup pass once.
    await asyncio.wait_for(entry.runtime_data.coordinator.async_refresh(), 5)
    monkeypatch.setattr(device_setup, "SETUP_RETRY_SECONDS", 0)
    device_setup.async_request(hass, entry, device_setup.OWED_INSTALL)
    # This fake panel answers one request at a time; the app list is not tested here.
    hass.config_entries.async_update_entry(
        entry,
        data={k: v for k, v in entry.data.items() if k != CONF_INSTALL_APPS_PENDING},
    )
    await asyncio.wait_for(hass.async_block_till_done(wait_background_tasks=True), 10)
    assert entry.data[CONF_DEVICE_SETUP]["root"] is (route != "rootless")
    assert before.bootstraps == []

    # The reboot: the old session ends and the panel says hello again with the
    # same discovery id, package, version code and address.
    first_session = async_get_sessions(hass).get(entry.entry_id)
    await first.client.close()
    await hass.async_block_till_done()
    rebooted = _Panel(daemon_running=daemon_after_boot, route=route)
    network_adb["panel"] = rebooted
    second = await _connect(hass, hass_ws_client, token, [*MANAGED, "local_adb"])
    tasks.append(asyncio.create_task(rebooted.serve(second)))
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None and session is not first_session
    assert session.local_adb_identity is None
    return entry, rebooted, now, tasks


async def _polls(coordinator: Any, now: list[float], count: int) -> None:
    for _ in range(count):
        now[0] += 301
        await asyncio.wait_for(coordinator.async_refresh(), 5)
        assert coordinator.last_update_success


@pytest.mark.parametrize("route", ["adbd", "su"])
async def test_rebooted_panel_without_daemon_gets_one_pinned_bootstrap(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    network_adb: dict[str, Any],
    route: str,
) -> None:
    entry, panel, now, tasks = await _rebooted_panel(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        network_adb,
        monkeypatch,
        daemon_after_boot=False,
        route=route,
    )
    try:
        await _polls(entry.runtime_data.coordinator, now, 3)
        # One bootstrap, over network ADB at the address pinned to this panel.
        assert panel.network_hosts == [PINNED]
        assert panel.bootstraps == [PINNED]
        adb_requests = [op for op in panel.requests if op.startswith("adb.")]
        assert adb_requests == ["adb.ready", "adb.prepare", "adb.ready", "adb.release"]
        assert panel.released == panel.leases
        assert panel.daemon_running
    finally:
        for task in tasks:
            task.cancel()


async def test_rebooted_panel_with_running_daemon_gets_no_bootstrap(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    network_adb: dict[str, Any],
) -> None:
    entry, panel, now, tasks = await _rebooted_panel(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        network_adb,
        monkeypatch,
        daemon_after_boot=True,
    )
    try:
        await _polls(entry.runtime_data.coordinator, now, 3)
        assert panel.bootstraps == []
        assert panel.network_hosts == []
        assert [op for op in panel.requests if op.startswith("adb.")] == ["adb.ready"]
    finally:
        for task in tasks:
            task.cancel()


async def test_rebooted_panel_bootstrap_is_pinned_to_this_panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    network_adb: dict[str, Any],
) -> None:
    entry, panel, now, tasks = await _rebooted_panel(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        network_adb,
        monkeypatch,
        daemon_after_boot=False,
    )
    # Another panel now answers at the address the entry stores.
    network_adb["pinned_did"] = "e" * 64
    try:
        await _polls(entry.runtime_data.coordinator, now, 2)
        assert panel.bootstraps == []
        assert panel.network_hosts == []
        assert not panel.daemon_running
        assert [op for op in panel.requests if op.startswith("adb.")] == [
            "adb.ready",
            "adb.ready",
        ]
    finally:
        for task in tasks:
            task.cancel()


async def test_failing_rebooted_bootstrap_is_spaced(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    network_adb: dict[str, Any],
) -> None:
    entry, panel, now, tasks = await _rebooted_panel(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        network_adb,
        monkeypatch,
        daemon_after_boot=False,
    )
    coordinator = entry.runtime_data.coordinator
    probe = AsyncMock(
        return_value=provisioning.InstallTargetProbe(
            provisioning.InstallTargetState.ADB_UNREACHABLE
        )
    )
    set_everywhere(monkeypatch, provisioning, "async_probe_install_target", probe)
    try:
        await _polls(coordinator, now, 1)
        assert probe.await_count == 1
        # Polls inside the retry spacing do not try again.
        for _ in range(3):
            now[0] += 60
            await asyncio.wait_for(coordinator.async_refresh(), 5)
        assert probe.await_count == 1
        # Past it, exactly one more attempt.
        await _polls(coordinator, now, 1)
        assert probe.await_count == 2
        assert panel.bootstraps == []
        assert [op for op in panel.requests if op.startswith("adb.")] == [
            "adb.ready",
            "adb.ready",
        ]
    finally:
        for task in tasks:
            task.cancel()


async def test_failed_rebooted_bootstrap_does_not_rerun_the_admin_pass(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    network_adb: dict[str, Any],
) -> None:
    entry, panel, now, tasks = await _rebooted_panel(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        network_adb,
        monkeypatch,
        daemon_after_boot=False,
    )
    panel.failed_launches = 1
    try:
        await _polls(entry.runtime_data.coordinator, now, 3)
        # The launch fails once and succeeds on the spaced retry. The finished
        # admin pass is never repeated, so no local shell can raise an
        # approval prompt on an older panel.
        assert panel.bootstraps == [PINNED, PINNED]
        assert panel.daemon_running
        assert [op for op in panel.requests if op.startswith("adb.")] == [
            "adb.ready",
            "adb.prepare",
            "adb.ready",
            "adb.prepare",
            "adb.ready",
            "adb.release",
        ]
        assert len(panel.leases) == 2
        assert panel.released == [panel.leases[1]]
    finally:
        for task in tasks:
            task.cancel()


async def test_pass_finished_on_a_rootless_route_never_restarts_recovery(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    network_adb: dict[str, Any],
) -> None:
    entry, panel, now, tasks = await _rebooted_panel(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        network_adb,
        monkeypatch,
        daemon_after_boot=False,
        route="rootless",
    )
    try:
        # Several polls, each past the five-minute retry spacing.
        await _polls(entry.runtime_data.coordinator, now, 4)
        # No route here can start a daemon: nothing is staged or connected.
        assert panel.network_hosts == []
        assert [op for op in panel.requests if op.startswith("adb.")] == []
    finally:
        for task in tasks:
            task.cancel()


OLD_BUILD = "c" * 64


class _OutdatedHelperPanel(_Panel):
    """A helper-only panel whose running helper lags the app's bundled build."""

    def __init__(
        self,
        *,
        daemon_running: bool,
        managed: bool = False,
        route: str = "su",
        reject_bundled_arg: bool = False,
        helper_needs_upgrade: bool = True,
        status_network_adb_managed: bool | None = None,
        transient_negative_probes: int = 0,
    ) -> None:
        super().__init__(daemon_running=daemon_running, route=route)
        self.managed = managed
        self.reject_bundled_arg = reject_bundled_arg
        self.helper_needs_upgrade = helper_needs_upgrade
        self.status_network_adb_managed = status_network_adb_managed
        self.transient_negative_probes = transient_negative_probes
        self.current_build: str | None = (
            OLD_BUILD
            if (daemon_running and helper_needs_upgrade)
            else BUILD
            if daemon_running
            else None
        )
        self.ready_args: list[dict[str, Any]] = []

    def _status_body(self) -> str:
        if self.status_network_adb_managed is None:
            return STATUS_BODY
        body = json.loads(STATUS_BODY)
        body["network_adb"] = {
            "managed": self.status_network_adb_managed,
            "owner_switch_wait_s": 0 if self.status_network_adb_managed else None,
        }
        return json.dumps(body)

    async def serve(self, panel: Any) -> None:
        while True:
            message = await _receive(panel.client)
            if message.get("type") != "event":
                continue
            event = message["event"]
            if event.get("kind") != "manage":
                continue
            op = event["op"]
            self.requests.append(op)
            if op == "snapshot":
                result: dict[str, Any] = {
                    "health": HEALTH_LINE,
                    "status": self._status_body(),
                }
            elif op == "adb.ready":
                args = event.get("args") or {}
                self.ready_args.append(dict(args))
                if self.reject_bundled_arg and "include_bundled_build_id" in args:
                    await panel.reply(event, "refused", code="invalid_value")
                    continue
                transient = self.transient_negative_probes > 0
                if transient:
                    self.transient_negative_probes -= 1
                result = {
                    "ready": self.daemon_running,
                    "managed": self.managed,
                    "recovery_hold": False,
                    "build_id": self.current_build if self.daemon_running else None,
                }
                if args.get("include_bundled_build_id") is True:
                    result["bundled_build_id"] = BUILD
                    result["helper_needs_upgrade"] = (
                        False if transient else self.helper_needs_upgrade
                    )
            elif op == "adb.prepare":
                assert event["args"] == {"leased": True}
                lease = f"{len(self.leases) + 1:032x}"
                self.leases.append(lease)
                result = {**PREPARED, "lease": lease}
            elif op == "adb.release":
                assert self.daemon_running and self.current_build == BUILD
                lease = event["args"]["lease"]
                assert event["args"] == {"sha256": SHA, "lease": lease}
                self.released.append(lease)
                result = {"released": True}
            else:
                await panel.reply(event, "refused", code="unknown_command")
                continue
            await panel.reply(event, "applied", result=result)

    def network_device(self, host: str) -> Any:
        state = self

        class _ServingAdb:
            async def streaming_shell(
                self, command: str, **_kwargs: Any
            ) -> AsyncIterator[bytes]:
                body = _answer_shell(command, state.route)
                if b"BOOTSTRAP_BEGIN" in body:
                    assert PREPARED["path"] in command and SHA in command
                    assert command.startswith("su 0 ") is (state.route == "su")
                    state.bootstraps.append(host)
                    state.daemon_running = True
                    state.current_build = BUILD
                    state.helper_needs_upgrade = False
                    body = body.replace(b"\nlaunched\n", b"\nserving\n")
                yield body

            async def close(self) -> None:
                return None

        self.network_hosts.append(host)
        return _ServingAdb()


async def _connected_entry(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    user: Any,
    token: str,
    network_adb: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    panel: _OutdatedHelperPanel,
    *,
    device_setup_value: Any,
) -> tuple[Any, list[float], list[asyncio.Task[None]]]:
    now = [1000.0]
    monkeypatch.setattr(coordinator_module, "monotonic", lambda: now[0])
    health = replace(
        HEALTH,
        discovery_id=DID,
        package=PACKAGE,
        setup_complete=True,
        home_pending_known=True,
    )
    with patch.multiple(
        HaPaneldClient,
        async_get_health=AsyncMock(return_value=health),
        async_get_status=AsyncMock(return_value=None),
    ):
        entry = await _load(hass, user.id, unique_id=DID)
    if device_setup_value is not None:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_DEVICE_SETUP: device_setup_value}
        )
    network_adb["panel"] = panel
    conn = await _connect(hass, hass_ws_client, token, [*MANAGED, "local_adb"])
    tasks = [asyncio.create_task(panel.serve(conn))]
    await asyncio.wait_for(entry.runtime_data.coordinator.async_refresh(), 5)
    return entry, now, tasks


@pytest.mark.parametrize(
    "setup_record",
    [
        {"did": DID, "root": True},
        DEVICE_SETUP_ADOPT,
    ],
)
async def test_helper_only_panel_with_old_helper_converges_without_owner_action(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    network_adb: dict[str, Any],
    setup_record: Any,
) -> None:
    """A pre-1.0 helper-only panel (even adopted) converges via su 0 bootstrap."""
    panel = _OutdatedHelperPanel(daemon_running=False, managed=False, route="su")
    entry, now, tasks = await _connected_entry(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        network_adb,
        monkeypatch,
        panel,
        device_setup_value=setup_record,
    )
    try:
        await _polls(entry.runtime_data.coordinator, now, 3)
        assert panel.bootstraps == [PINNED]
        assert panel.current_build == BUILD
        assert not panel.helper_needs_upgrade
        assert panel.released == panel.leases
        assert [op for op in panel.requests if op.startswith("adb.")] == [
            "adb.ready",
            "adb.prepare",
            "adb.ready",
            "adb.release",
        ]
    finally:
        for task in tasks:
            task.cancel()


async def test_helper_only_panel_with_older_11_helper_upgrades_when_adb_is_unmanaged(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    network_adb: dict[str, Any],
) -> None:
    """A helper-only panel already on 1.1+ converges to a newer bundled helper build."""
    panel = _OutdatedHelperPanel(daemon_running=True, managed=False, route="su")
    entry, now, tasks = await _connected_entry(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        network_adb,
        monkeypatch,
        panel,
        device_setup_value={"did": DID, "root": True},
    )
    try:
        await _polls(entry.runtime_data.coordinator, now, 3)
        assert panel.bootstraps == [PINNED]
        assert panel.current_build == BUILD
        assert not panel.helper_needs_upgrade
        assert panel.released == panel.leases
    finally:
        for task in tasks:
            task.cancel()


@pytest.mark.parametrize(
    ("daemon_running", "managed", "status_managed", "setup_record"),
    [
        # Real HelperClient mismatch: ready=False, app reports Keep ADB off via managed.
        (False, True, None, {"did": DID, "root": True}),
        (False, True, None, DEVICE_SETUP_ADOPT),
        # App protection reported in status snapshot while adb.ready has ready=False.
        (False, False, True, {"did": DID, "root": True}),
        (False, False, True, DEVICE_SETUP_ADOPT),
        # Readable old helper with managed=True.
        (True, True, None, {"did": DID, "root": True}),
    ],
)
async def test_managed_keep_adb_off_panel_is_not_disturbed_by_background_helper_upgrade(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    network_adb: dict[str, Any],
    daemon_running: bool,
    managed: bool,
    status_managed: bool | None,
    setup_record: Any,
) -> None:
    """When app protection holds network ADB closed, background polls never dial ADB."""
    panel = _OutdatedHelperPanel(
        daemon_running=daemon_running,
        managed=managed,
        route="su",
        status_network_adb_managed=status_managed,
    )
    entry, now, tasks = await _connected_entry(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        network_adb,
        monkeypatch,
        panel,
        device_setup_value=setup_record,
    )
    try:
        await _polls(entry.runtime_data.coordinator, now, 3)
        assert panel.bootstraps == []
        assert panel.network_hosts == []
        assert entry.runtime_data.coordinator._recovery_starts == {}
    finally:
        for task in tasks:
            task.cancel()


async def test_adopted_panel_retries_after_transient_negative_probe(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    network_adb: dict[str, Any],
) -> None:
    """A transient negative adopted probe does not cache the session as settled."""
    panel = _OutdatedHelperPanel(
        daemon_running=False,
        managed=False,
        route="su",
        helper_needs_upgrade=True,
        transient_negative_probes=1,
    )
    entry, now, tasks = await _connected_entry(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        network_adb,
        monkeypatch,
        panel,
        device_setup_value=DEVICE_SETUP_ADOPT,
    )
    try:
        # The initial refresh in _connected_entry observed ready=False,
        # helper_needs_upgrade=False: no ADB dial, and the session is not cached.
        assert len(panel.ready_args) == 1
        assert panel.bootstraps == []
        assert panel.network_hosts == []
        # After cooldown, the helper answers helper_needs_upgrade=True and converges.
        await _polls(entry.runtime_data.coordinator, now, 2)
        assert panel.bootstraps == [PINNED]
        assert panel.current_build == BUILD
        assert not panel.helper_needs_upgrade
        assert panel.released == panel.leases
    finally:
        for task in tasks:
            task.cancel()


async def test_adopted_panel_without_outdated_helper_never_dials_adb(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    network_adb: dict[str, Any],
) -> None:
    """An adopted entry whose app reports helper_needs_upgrade=False touches no ADB."""
    panel = _OutdatedHelperPanel(
        daemon_running=False, managed=False, route="su", helper_needs_upgrade=False
    )
    entry, now, tasks = await _connected_entry(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        network_adb,
        monkeypatch,
        panel,
        device_setup_value=DEVICE_SETUP_ADOPT,
    )
    try:
        await _polls(entry.runtime_data.coordinator, now, 3)
        assert panel.bootstraps == []
        assert panel.network_hosts == []
    finally:
        for task in tasks:
            task.cancel()


async def test_recovery_state_falls_back_when_older_app_refuses_bundled_build_arg(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    network_adb: dict[str, Any],
) -> None:
    """An older app refusing include_bundled_build_id still gets include_build_id."""
    panel = _OutdatedHelperPanel(
        daemon_running=False, managed=False, route="su", reject_bundled_arg=True
    )
    entry, now, tasks = await _connected_entry(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        network_adb,
        monkeypatch,
        panel,
        device_setup_value={"did": DID, "root": True},
    )
    try:
        await _polls(entry.runtime_data.coordinator, now, 2)
        assert panel.bootstraps == [PINNED]
        assert panel.ready_args[:2] == [
            {"include_build_id": True, "include_bundled_build_id": True},
            {"include_build_id": True},
        ]
    finally:
        for task in tasks:
            task.cancel()
