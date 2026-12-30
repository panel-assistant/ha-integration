"""A panel Home Assistant cannot reach updates over its own session.

The fake panel below holds a real session with the management grant, answers
the update's requests as the app does, and moves the app and the backup
through the real blob view with its own bound user's credential.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import pytest
from homeassistant.components import persistent_notification
from homeassistant.components.repairs import repairs_flow_manager
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS, EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.translation import async_get_translations
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import async_test_home_assistant

from custom_components.panel_assistant import (
    blob,
    failure_store,
    feed_coordinator,
    panel_backup,
    session_carrier,
    transport_protocol,
    update_policy,
    update_progress,
    update_staging,
)
from custom_components.panel_assistant import update as panel_update
from custom_components.panel_assistant.app_identity import (
    PACKAGE_ID,
)
from custom_components.panel_assistant.blob import BlobTransferError, async_get_blobs
from custom_components.panel_assistant.client import HaPaneldClient, normalize_address
from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    HaPaneldError,
    InvalidResponseError,
    UpdateBusyError,
)
from custom_components.panel_assistant.const import (
    BACKUP_PATH,
    CONF_DEVICE_SETUP_OWED,
    DOMAIN,
)
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.failure_issues import raise_install_issue
from custom_components.panel_assistant.failure_reports import async_support_report
from custom_components.panel_assistant.failure_restore import (
    async_restore_update_failure,
)
from custom_components.panel_assistant.feed_coordinator import StableReleaseCoordinator
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.panel_backup import (
    TRIGGER_BEFORE_UPDATE,
    TRIGGER_CHANGE,
    TRIGGER_MANUAL,
    TRIGGER_SCHEDULED,
)
from custom_components.panel_assistant.panel_backup_sweep import (
    async_sweep_panel_backups,
)
from custom_components.panel_assistant.panel_storage import StorageUsage
from custom_components.panel_assistant.repairs_failure import (
    async_failure_events,
    async_record_update_bundle,
    async_record_update_failure,
)
from custom_components.panel_assistant.repairs_update_route import (
    no_update_route_issue_id,
)
from custom_components.panel_assistant.rest_api_fallback import paired_session_required
from custom_components.panel_assistant.runtime import async_get_panel_updates
from custom_components.panel_assistant.session_carrier import (
    PanelRestoreRefusedError,
    SessionCarrier,
)
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from custom_components.panel_assistant.update import HaPaneldUpdateEntity
from custom_components.panel_assistant.update_coordinator import (
    PanelUpdateCoordinator,
    PanelUpdateSnapshot,
)
from custom_components.panel_assistant.update_errors import _UpdateRefusalError
from tests.backup_helpers import archive_entries, kept_backups
from tests.loop_io_guard import LoopIoGuard

from .patch_bindings import set_everywhere
from .test_apk_submission_storage import _atomic_writer
from .test_availability import UPDATE_ENTITY, _load, _load_offline
from .test_embed import LoopClock
from .test_lan_staged_update import (  # noqa: F401
    APK,
    SIGNER,
    VERSION,
    _backup,
    _GitHub,
    _preview,
    backups_in_tmp,
    key,
    trust,
)
from .test_management import MANAGED, STATUS_BODY, _http_blocked
from .test_panel_backup_store import _archive
from .test_panel_backup_ws import _call
from .test_transport import DID, HEALTH, HELLO
from .test_webview import observation

_real_sleep = asyncio.sleep
_legacy_http_backup = HaPaneldClient.async_backup_panel
_legacy_http_stage = HaPaneldClient.async_stage_apk
_STATUS = {**json.loads(STATUS_BODY), "install_capability": "api"}
_HOME = {"state": "ready", "reason": "dashboard", "evidence": "foreground"}
OLD = ("0.9.9", "1000", 770)
NEW = (VERSION, "2000", 780)


def _health(version: str, build: str, code: int | None) -> str:
    shown = "" if code is None else f" vc={code}"
    return (
        f"ha-paneld {version} panel=alpha build={build} cfg=1a2b3c4d did={DID}"
        f" identity=install{shown} proto=5-5 pkg={PACKAGE_ID}\n"
    )


Answer = tuple[str, str | None, dict[str, Any] | None]


def _same(reference: dict[str, Any]) -> dict[str, Any]:
    return reference


class FakePanel:
    """The app's side of the session: answers manage requests, moves blobs."""

    def __init__(
        self, hass: HomeAssistant, ws_client: Any, http_client: Any, token: str
    ) -> None:
        self.hass = hass
        self._ws_client = ws_client
        self._http_client = http_client
        self._token = token
        self.build = OLD
        self.offer_optional_rest = False
        self.ops: list[str] = []
        self.fetched: bytes | None = None
        # op -> answer that replaces the app's own; called with the request's args.
        self.answers: dict[str, Callable[[dict[str, Any]], Any]] = {}
        self.backup = _backup()
        self.backup_fingerprint = "f" * 64
        self.restore_answer: tuple[str, str | None, Any] = ("applied", None, {})
        self.status = dict(_STATUS)
        # Requests the panel first asks its owner to approve on its screen; the
        # owner then approves, and the request runs.
        self.approve_first: set[str] = set()
        # How long the owner takes to approve, in seconds.
        self.approval_delay = 0.0
        # Set: the app refuses the committed install instead of restarting.
        self.refuse_install: str | None = None
        self.install: dict[str, Any] = {
            "running": False,
            "component": "",
            "message": "",
        }
        # Lets a test misreport the uploaded backup.
        self.backup_reference: Callable[[dict[str, Any]], dict[str, Any]] = _same
        self._ws: Any = None
        self._serving: asyncio.Task[None] | None = None
        self.http: Any = None
        # The HTTP calls the update made, each with whether a session was up.
        self.http_calls: list[tuple[str, bool]] = []

        self.pauses: dict[str, tuple[asyncio.Event, asyncio.Event]] = {}

    def pause(self, op: str) -> tuple[asyncio.Event, asyncio.Event]:
        """Signal the next request and hold its answer until released."""
        self.pauses[op] = asyncio.Event(), asyncio.Event()
        return self.pauses[op]

    async def connect(self, build: tuple[str, str, int] = OLD) -> None:
        self.build = build
        if self.http is None:
            self.http = await self._http_client(self._token)
        self._ws = await self._ws_client(self.hass, self._token)
        rest = (
            {"capabilities": [*MANAGED, "rest_api_optional"], "rest_api_fallback": 1}
            if self.offer_optional_rest
            else {"capabilities": MANAGED}
        )
        await self._ws.send_json_auto_id(
            {
                **HELLO,
                "app": {"version": build[0], "version_code": build[2]},
                **rest,
            }
        )
        hello = await self._ws.receive_json()
        assert hello["success"], hello
        self.session = hello["result"]["session"]
        self._serving = asyncio.ensure_future(self._serve(self._ws, self.session))

    async def close(self) -> None:
        if self._serving is not None:
            self._serving.cancel()
        await self._ws.close()

    async def _serve(self, ws: Any, session: str) -> None:
        while True:
            message = await ws.receive_json()
            if message.get("type") != "event":
                continue
            event = message["event"]
            if event.get("kind") != "manage" or event["session"] != session:
                continue
            restart = await self._handle(ws, session, event)
            if restart:
                await ws.close()
                await self.connect(NEW)
                return

    async def _reply(
        self, ws: Any, session: str, event: dict[str, Any], answer: Answer
    ) -> None:
        outcome, code, result = answer
        message: dict[str, Any] = {
            "type": "panel_assistant/command_result",
            "session": session,
            "command_id": event["command_id"],
            "outcome": outcome,
        }
        if code is not None:
            message["code"] = code
        if result is not None:
            message["result"] = result
        await ws.send_json_auto_id(message)

    async def _handle(self, ws: Any, session: str, event: dict[str, Any]) -> bool:
        op, args = event["op"], event.get("args", {})
        self.ops.append(op)
        if pause := self.pauses.pop(op, None):
            pause[0].set()
            await pause[1].wait()
        if op in self.approve_first:
            await self._reply(ws, session, event, ("pending_approval", None, None))
            await _real_sleep(self.approval_delay)
        if op in self.answers:
            for answer in await self.answers[op](args):
                await self._reply(ws, session, event, answer)
            return False
        version, build, code = self.build
        shown = code
        if op == "snapshot":
            answer: Answer = (
                "applied",
                None,
                {
                    "health": _health(version, build, shown),
                    "status": json.dumps(self.status),
                },
            )
        elif op == "status":
            assert args == {"home_proof": True}
            answer = ("applied", None, {**self.status, "home_ui": _HOME})
        elif op == "restore":
            answer = self.restore_answer
        elif op in ("backup", "backup.automatic"):
            assert args["allow_plaintext"] == "1"
            assert args["include_companion"] == "false"
            url = f"/api/panel_assistant/blob/{args['blob_token']}"
            response = await self.http.put(url, data=self.backup)
            assert response.status == 200, response.status
            reference = {
                "url": url,
                "size": len(self.backup),
                "sha256": hashlib.sha256(self.backup).hexdigest(),
                "type": "application/octet-stream",
            }
            answer = (
                "applied",
                None,
                {
                    "blob": self.backup_reference(reference),
                    "fingerprint": self.backup_fingerprint,
                },
            )
        elif op == "install.apk":
            reference = args["blob"]
            response = await self.http.get(reference["url"])
            assert response.status == 200, response.status
            data = await response.read()
            assert len(data) == reference["size"]
            assert hashlib.sha256(data).hexdigest() == reference["sha256"]
            self.fetched = data
            answer = (
                "applied",
                None,
                {
                    "ok": True,
                    "token": "tok-1",
                    "package": PACKAGE_ID,
                    "version": VERSION,
                    "signer": SIGNER,
                },
            )
        elif op == "install.apk.commit":
            assert args == {"token": "tok-1"}
            await self._reply(
                ws, session, event, ("applied", None, {"status": "started"})
            )
            if self.refuse_install is not None:
                # Its own installer refused the build; the app keeps running.
                self.install = {
                    "running": False,
                    "component": "APK",
                    "message": f"refused ({self.refuse_install})",
                }
                return False
            # The app replaces itself, so its session ends.
            return True
        elif op == "health":
            answer = ("applied", None, _health(version, build, shown))
        elif op == "install.apk.discard":
            answer = ("applied", None, {"ok": True})
        elif op == "install.status":
            # The panel's install slot, as the app's own read serves it.
            answer = ("applied", None, dict(self.install))
        elif op == "webview.observe":
            # The successor app reports its WebView provider as already current.
            answer = ("applied", None, observation(eligible=False))
        else:
            answer = ("refused", "unknown_command", None)
        await self._reply(ws, session, event, answer)
        return False


async def _session_panel(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    signing_key: Any,
    hass_ws_client: Any,
    hass_client: Any,
    user: Any,
    token: str,
) -> tuple[HaPaneldUpdateEntity, FakePanel]:
    """A loaded panel on 0.9.9 that only its session reaches, and its update."""
    github = _GitHub(signing_key, package_id=PACKAGE_ID)
    monkeypatch.setattr(feed_coordinator, "async_get_clientsession", lambda _h: github)
    monkeypatch.setattr(update_staging, "async_get_clientsession", lambda _h: github)
    entry = await _load(hass, user.id)
    coordinator = entry.runtime_data.coordinator
    stable = StableReleaseCoordinator(hass)
    await stable.async_refresh()
    updates = PanelUpdateCoordinator(hass, coordinator.client)
    updates.data = PanelUpdateSnapshot(operation=None, error=None)
    updates.async_request_refresh = AsyncMock()  # type: ignore[method-assign]
    entity = HaPaneldUpdateEntity(
        entry.entry_id, coordinator, updates, None, release=stable
    )
    entity.hass = hass
    entity.entity_id = "update.session_panel"
    entity.async_write_ha_state = MagicMock()  # type: ignore[method-assign]
    # Every poll reads at once rather than through the debouncer.
    coordinator.async_request_refresh = coordinator.async_refresh  # type: ignore[method-assign]

    async def fast_sleep(*_args: Any) -> None:
        await _real_sleep(0)

    monkeypatch.setattr(panel_update.asyncio, "sleep", fast_sleep)
    panel = FakePanel(hass, hass_ws_client, hass_client, token)
    return entity, panel


@pytest.fixture
async def offline(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    trust: None,  # noqa: F811
    key: Any,  # noqa: F811
    hass_ws_client: Any,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> Any:
    entity, panel = await _session_panel(
        hass,
        monkeypatch,
        key,
        hass_ws_client,
        hass_client,
        hass_read_only_user,
        hass_read_only_access_token,
    )
    http_calls = _block_update_http(hass, monkeypatch)
    with _http_blocked():
        # Establish the failed address observation before the session connects.
        # A working management session does not probe the address again.
        await entity.coordinator.async_refresh()
        assert not entity.coordinator.reachable
        await panel.connect()
        await entity.coordinator.async_refresh()
        assert entity.coordinator.last_update_success
        assert not entity.coordinator.reachable
        panel.http_calls = http_calls
        yield entity, panel
        # Home Assistant never added this entity, so nothing else cancels the app
        # compile that a finished update starts in the background.
        entity._cancel_post_update_compile()
        await panel.close()


# The update's calls that change the panel; none may go over HTTP while the
# session carries them.
_HTTP_STAGING_CALLS = (
    "async_backup_panel",
    "async_stage_apk",
    "async_commit_apk",
    "async_discard_apk",
)
_HTTP_UPDATE_CALLS = (
    *_HTTP_STAGING_CALLS,
    "async_get_panel_install_status",
)


def _block_update_http(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> list[tuple[str, bool]]:
    """Record refused HTTP calls and whether a session was active."""
    calls: list[tuple[str, bool]] = []

    def refuse(name: str) -> AsyncMock:
        async def call(*_args: Any, **_kwargs: Any) -> None:
            sessions = async_get_sessions(hass)
            calls.append(
                (
                    name,
                    any(
                        sessions.get(entry.entry_id) is not None
                        for entry in hass.config_entries.async_entries(DOMAIN)
                    ),
                )
            )
            raise CannotConnectError

        return AsyncMock(side_effect=call)

    for name in _HTTP_UPDATE_CALLS:
        monkeypatch.setattr(HaPaneldClient, name, refuse(name))
    return calls


async def _install(entity: HaPaneldUpdateEntity) -> None:
    try:
        async with asyncio.timeout(20) as bound:
            await entity.async_install(None, backup=False)
    except TimeoutError:
        if not bound.expired():
            raise
        pytest.fail("the update did not finish over the panel's session within 20 s")


async def _refused(entity: HaPaneldUpdateEntity) -> HomeAssistantError:
    with pytest.raises(HomeAssistantError) as raised:
        await _install(entity)
    return raised.value


# --- the whole update -----------------------------------------------------------


async def test_an_unreachable_panel_updates_over_its_session(
    hass: HomeAssistant, offline: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    entity, panel = offline
    read_status = SessionCarrier.async_get_status
    polled = False

    async def status_with_poll(
        carrier: SessionCarrier, *, home_proof: bool = False
    ) -> Any:
        nonlocal polled
        status = await read_status(carrier, home_proof=home_proof)
        if home_proof and not polled:
            polled = True
            await entity.coordinator.async_refresh()
        return status

    monkeypatch.setattr(SessionCarrier, "async_get_status", status_with_poll)
    assert entity.installed_version == "0.9.9"
    # The session is sufficient for the offer when no direct ADB artifact is present.
    with patch.object(type(entity._offer), "adb_artifact", return_value=None):
        assert entity.latest_version == VERSION

    panel.status = {**panel.status, "permissions": {"camera": "missing"}}
    await entity.coordinator.async_refresh()
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, f"panel_permissions_{entity._entry_id}"
        )
        is not None
    )

    await _install(entity)

    # The exact release bytes Home Assistant verified went to the panel.
    assert panel.fetched == APK
    assert panel.ops.index("backup") < panel.ops.index("install.apk")
    assert panel.ops.index("install.apk") < panel.ops.index("install.apk.commit")
    # Coordinator polls can follow HOME proof before the bundled WebView step.
    meaningful_ops = [op for op in panel.ops if op != "snapshot"]
    assert meaningful_ops[-2:] == ["status", "webview.observe"]
    last_status = len(panel.ops) - 1 - panel.ops[::-1].index("status")
    webview = panel.ops.index("webview.observe")
    assert panel.ops.index("install.apk.commit") < last_status < webview
    assert "snapshot" in panel.ops[last_status + 1 : webview]
    # The backup the panel uploaded is stored with its receipt.
    kept = await kept_backups(
        hass, hass.config_entries.async_entries(DOMAIN)[0].entry_id
    )
    assert len(kept) == 1
    assert kept[0][1] == archive_entries(panel.backup)
    assert kept[0][0].archive_sha256 == hashlib.sha256(panel.backup).hexdigest()
    # The fingerprint the panel reported for exactly this archive is kept with it.
    assert kept[0][0].fingerprint == "f" * 64
    assert entity.extra_state_attributes == {
        "update_route": "pulled_from_home_assistant"
    }
    assert entity.installed_version == VERSION
    assert entity.in_progress is False
    # Nothing outlives the update. Nothing went over HTTP while the session
    # was up: only reads while the app restarted, its session gone.
    assert not async_get_blobs(hass)._transfers
    for name in _HTTP_STAGING_CALLS:
        getattr(HaPaneldClient, name).assert_not_awaited()
    assert all(not session_up for _name, session_up in panel.http_calls)


@pytest.mark.parametrize("reloaded", [False, True], ids=["left-alone", "reloaded"])
async def test_an_entry_reload_during_an_update_does_not_make_it_fail(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    trust: None,  # noqa: F811
    key: Any,  # noqa: F811
    hass_ws_client: Any,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    reloaded: bool,
) -> None:
    """The panel installs the build it was sent, so the owner sees no failure.

    The entry reloads after the panel took the app and before it restarts into
    it, as when the owner presses Reload. Only the panel, GitHub and the clock are
    fake.
    """
    github = _GitHub(key, package_id=PACKAGE_ID)
    monkeypatch.setattr(feed_coordinator, "async_get_clientsession", lambda _h: github)
    monkeypatch.setattr(update_staging, "async_get_clientsession", lambda _h: github)
    _block_update_http(hass, monkeypatch)
    panel = FakePanel(hass, hass_ws_client, hass_client, hass_read_only_access_token)

    async def installing(_args: dict[str, Any]) -> list[Answer]:
        # The app keeps answering on its old build while Android installs.
        panel.install = {"running": True, "component": "APK", "message": ""}
        return [("applied", None, {"status": "started"})]

    panel.answers["install.apk.commit"] = installing
    clock = LoopClock(hass, monkeypatch)

    async def pass_time(seconds: int) -> None:
        for _ in range(seconds):
            await clock.skip(1)
            # Let the panel's answers cross the real websocket.
            await _real_sleep(0.02)

    def shown() -> dict[str, Any]:
        state = hass.states.get(UPDATE_ENTITY)
        assert state is not None
        return dict(state.attributes)

    with _http_blocked():
        entry = await _load_offline(hass, hass_read_only_user.id, DID)
        await panel.connect()
        await pass_time(31)
        await hass.async_block_till_done()
        assert shown()["installed_version"] == OLD[0]
        assert shown()["latest_version"] == VERSION

        install = asyncio.create_task(
            hass.services.async_call(
                "update", "install", {"entity_id": UPDATE_ENTITY}, blocking=True
            )
        )
        async with asyncio.timeout(60):
            while "install.apk.commit" not in panel.ops:
                assert not install.done(), install
                await pass_time(1)
            # The update now follows the installation on the panel.
            sent = len(panel.ops)
            while "install.status" not in panel.ops[sent:]:
                assert not install.done(), install
                await pass_time(1)

        if reloaded:
            assert await hass.config_entries.async_reload(entry.entry_id)
            assert entry.state is ConfigEntryState.LOADED
        # A reload ends the panel's session, so both cases lose and reopen it.
        await panel.close()
        await panel.connect()
        await pass_time(10)
        assert not install.done()

        # Android replaces the app, which comes back on the new build.
        await panel.close()
        panel.install = {"running": False, "component": "", "message": ""}
        await panel.connect(NEW)
        await pass_time(45)
        assert shown()["installed_version"] == VERSION

        # Longer than the whole time an update may take.
        for _ in range(300):
            if install.done():
                break
            await pass_time(1)
        assert install.done()
        issue = ir.async_get(hass).async_get_issue(
            DOMAIN, panel_failure_issue_id(f"update:{entry.entry_id}")
        )
        outcome = {
            "service_error": install.exception() and str(install.exception()),
            "repair": issue and issue.translation_key,
            "webview_step_ran": "webview.observe" in panel.ops,
        }
        await panel.close()
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()

    assert outcome == {
        "service_error": None,
        "repair": None,
        "webview_step_ran": True,
    }


async def test_session_update_succeeds_when_backup_reclaim_cannot_run(
    hass: HomeAssistant, offline: Any, hass_ws_client: Any
) -> None:
    entity, panel = offline

    async def inventory(_args: dict[str, Any]) -> list[Answer]:
        return [("applied", None, {"artifacts": [], "reason": "busy"})]

    panel.answers["backup_reclaim_inventory"] = inventory

    await _install(entity)

    [(snapshot, entries)] = await kept_backups(hass, entity._entry_id)
    assert snapshot.trigger == TRIGGER_BEFORE_UPDATE
    assert entries == archive_entries(panel.backup)
    assert "backup_reclaim_inventory" in panel.ops
    admin = await hass_ws_client(hass)
    async with asyncio.timeout(3):
        while True:
            listing = await _call(admin, type="panel_assistant/panel_backups")
            [backups] = listing["result"]["panels"]
            if backups["reclaim"] and backups["reclaim"]["status"] != "pending":
                break
            await _real_sleep(0.01)
    assert backups["reclaim"]["status"] == "retained"
    assert backups["reclaim"]["reason"] == "busy"
    assert backups["reclaim"]["reclaimed_bytes"] == 0
    assert panel.fetched == APK
    assert entity.installed_version == VERSION
    assert not entity.in_progress
    issue_id = panel_failure_issue_id(f"update:{entity._entry_id}")
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_a_session_update_hashes_nothing_whole_on_the_event_loop(
    hass: HomeAssistant, offline: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The app and the backup cross the blob view without blocking the loop.

    An upload is hashed a chunk at a time as it arrives; a whole body is
    hashed and a backup's zip is checked only in the executor.
    """
    entity, panel = offline
    guard = LoopIoGuard()
    for module in (blob, session_carrier):
        monkeypatch.setattr(module, "hashlib", guard.hashlib(), raising=False)
    guard.install_files(monkeypatch)

    await _install(entity)

    assert panel.fetched == APK
    assert entity.installed_version == VERSION
    assert guard.on_loop == []


async def test_an_address_that_answers_before_the_first_snapshot_raises_nothing(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The stored address answers, but no snapshot has been read yet.

    The entry loaded with no snapshot; the panel connects, its address
    answers and its snapshot read fails, so the entry is reachable with no
    data when the panel reconnects and the update entity is told. It claims
    no installed build until a snapshot brings one.
    """
    entry = await _load_offline(hass, hass_read_only_user.id, DID)
    coordinator = entry.runtime_data.coordinator
    panel = FakePanel(hass, hass_ws_client, hass_client, hass_read_only_access_token)

    async def failed(_args: dict[str, Any]) -> list[Answer]:
        return [("failed", "failed", None)]

    panel.answers["snapshot"] = failed
    with patch.object(
        HaPaneldClient, "async_get_health", AsyncMock(return_value=HEALTH)
    ):
        await panel.connect()
        await hass.async_block_till_done()
        assert coordinator.reachable
        assert coordinator.data is None
        await panel.close()
        await panel.connect()
        await hass.async_block_till_done()

        assert "Unexpected error updating listener" not in caplog.text
        state = hass.states.get(UPDATE_ENTITY)
        assert state.attributes["installed_version"] is None

        del panel.answers["snapshot"]
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    assert hass.states.get(UPDATE_ENTITY).attributes["installed_version"] == OLD[0]
    await panel.close()


async def test_a_panel_that_cannot_install_itself_gets_no_session_route(
    hass: HomeAssistant, offline: Any
) -> None:
    entity, panel = offline
    panel.status = {**_STATUS, "install_capability": "none"}
    await entity.coordinator.async_refresh()

    error = await _refused(entity)

    assert error.translation_key == "update_unavailable"
    assert "backup" not in panel.ops


async def test_an_oversize_status_is_refused_before_parsing(
    hass: HomeAssistant, offline: Any
) -> None:
    entity, panel = offline

    async def huge(_args: dict[str, Any]) -> list[Answer]:
        # Valid, but larger than the HTTP read would ever have accepted.
        return [("applied", None, {**_STATUS, "padding": "x" * 70_000})]

    panel.answers["status"] = huge

    with pytest.raises(InvalidResponseError):
        await SessionCarrier(hass, entity._entry_id).async_get_status(home_proof=True)


# --- refusals and errors ----------------------------------------------------------


async def test_nightly_backup_never_asks_a_legacy_panel_for_approval(
    hass: HomeAssistant,
    offline: Any,
    hass_ws_client: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity, panel = offline
    await panel.close()
    await panel.connect(("1.0.3", "1000", 770))
    await entity.coordinator.async_refresh()

    async def pending(_args: dict[str, Any]) -> list[Answer]:
        return [("pending_approval", None, None)]

    panel.answers["backup"] = pending
    monkeypatch.setattr(session_carrier, "BACKUP_TIMEOUT_SECONDS", 0.1)
    monkeypatch.setattr(session_carrier, "APPROVAL_SECONDS", 0.1)
    for _ in range(2):
        await async_sweep_panel_backups(hass)
    assert "backup" not in panel.ops
    assert panel.http_calls == []
    assert await kept_backups(hass, entity._entry_id) == []

    admin = await hass_ws_client(hass)
    listing = await _call(admin, type="panel_assistant/panel_backups")
    assert listing["result"]["panels"][0]["automatic_backups_available"] is False

    del panel.answers["backup"]
    panel.approve_first.add("backup")
    monkeypatch.setattr(session_carrier, "APPROVAL_SECONDS", 5)
    reply = await _call(
        admin, type="panel_assistant/panel_backups/back_up", entry_id=entity._entry_id
    )
    assert reply["success"], reply
    assert panel.ops.count("backup") == 1
    [(snapshot, _)] = await kept_backups(hass, entity._entry_id)
    assert snapshot.trigger == TRIGGER_MANUAL


async def test_nightly_backup_requires_proof_from_the_session_that_will_receive_it(
    hass: HomeAssistant, offline: Any, hass_ws_client: Any
) -> None:
    entity, panel = offline
    await panel.close()
    await panel.connect(("1.1.0", "2000", 780))
    # The connection itself requests a poll. Let it finish before advertising
    # the digest, so the change watch has only one fingerprint observation.
    await hass.async_block_till_done()
    panel.status["backup"] = {"fingerprint": panel.backup_fingerprint}
    await entity.coordinator.async_refresh()

    admin = await hass_ws_client(hass)
    listing = await _call(admin, type="panel_assistant/panel_backups")
    assert listing["result"]["panels"][0]["automatic_backups_available"] is True

    async def refused(_args: dict[str, Any]) -> list[Answer]:
        return [("refused", "unknown_command", None)]

    panel.answers["backup"] = refused
    await async_sweep_panel_backups(hass)
    assert panel.ops.count("backup") == 1
    assert panel.http_calls == []
    assert await kept_backups(hass, entity._entry_id) == []

    del panel.answers["backup"]
    await async_sweep_panel_backups(hass)
    [(snapshot, entries)] = await kept_backups(hass, entity._entry_id)
    assert snapshot.trigger == TRIGGER_SCHEDULED
    assert entries == archive_entries(panel.backup)
    assert panel.ops.count("backup") == 2

    # A fresh legacy session cannot use the previous session's status as proof.
    await panel.close()
    del panel.status["backup"]
    await panel.connect(("1.0.3", "1000", 770))
    assert entity.coordinator.data.status.backup_fingerprint == panel.backup_fingerprint
    await async_sweep_panel_backups(hass)
    assert panel.ops.count("backup") == 2
    assert panel.http_calls == []


async def test_settings_changes_are_backed_up_over_the_proved_session(
    hass: HomeAssistant, offline: Any
) -> None:
    entity, panel = offline
    await panel.close()
    panel.backup = _archive("1")
    panel.status["backup"] = {"fingerprint": panel.backup_fingerprint}
    await panel.connect(("1.1.0", "2000", 780))
    for _ in range(2):
        await entity.coordinator.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)

    [(snapshot, entries)] = await kept_backups(hass, entity._entry_id)
    assert snapshot.trigger == TRIGGER_CHANGE
    assert snapshot.fingerprint == panel.backup_fingerprint
    assert entries == archive_entries(panel.backup)
    assert panel.ops.count("backup.automatic") == 1
    assert "backup" not in panel.ops
    assert panel.http_calls == []


@pytest.mark.parametrize("field", ["sha256", "size"])
async def test_invalid_session_backup_warns_and_update_still_completes(
    hass: HomeAssistant, offline: Any, field: str
) -> None:
    entity, panel = offline
    wrong_values = {"sha256": "0" * 64, "size": len(panel.backup) + 1}
    panel.backup_reference = lambda ref: {**ref, field: wrong_values[field]}

    await _install(entity)

    assert panel.ops.count("backup") == 1
    assert await kept_backups(hass, entity._entry_id) == []
    notice_id = f"panel_assistant_update_backup_failed_{entity._entry_id}"
    assert notice_id in persistent_notification._async_get_or_create_notifications(hass)
    issue_id = panel_failure_issue_id(f"update:{entity._entry_id}")
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert panel.fetched == APK
    assert panel.ops.count("install.apk.commit") == 1
    assert entity.installed_version == VERSION
    assert not async_get_blobs(hass)._transfers


async def test_a_busy_backup_reads_as_busy(hass: HomeAssistant, offline: Any) -> None:
    entity, panel = offline

    async def busy(_args: dict[str, Any]) -> list[Answer]:
        return [("refused", "failed", {"ok": False, "error": "busy"})]

    panel.answers["backup"] = busy

    with pytest.raises(UpdateBusyError):
        await SessionCarrier(hass, entity._entry_id).async_backup_panel()


@pytest.mark.parametrize("result", ["saved", "busy", "invalid"])
async def test_legacy_busy_backup_retry_gates_update(
    hass: HomeAssistant,
    offline: Any,
    monkeypatch: pytest.MonkeyPatch,
    result: str,
) -> None:
    """A timed-out session backup can leave the legacy HTTP backup route busy."""
    entity, panel = offline
    monkeypatch.setattr(update_staging, "_BUSY_BACKUP_RETRY_SECONDS", 0, raising=False)
    assert not paired_session_required(
        hass.config_entries.async_get_entry(entity._entry_id)
    )

    async def timed_out(_args: dict[str, Any]) -> list[Answer]:
        return [("failed", "expired", None)]

    panel.answers["backup"] = timed_out
    retry_response = {
        "saved": (200, panel.backup),
        "busy": (409, b'{"error":"busy"}'),
        "invalid": (200, b"not a backup archive"),
    }[result]
    responses = [(409, b'{"error":"busy"}'), retry_response]
    post = AsyncMock(side_effect=responses)
    monkeypatch.setattr(HaPaneldClient, "_async_post_bounded", post)
    monkeypatch.setattr(HaPaneldClient, "async_backup_panel", _legacy_http_backup)
    stage = SessionCarrier.async_stage_apk

    async def stage_after_backup(
        carrier: SessionCarrier,
        apk: bytes,
        *,
        before_dispatch: Callable[[], None] | None = None,
    ):
        [(snapshot, entries)] = await kept_backups(hass, entity._entry_id)
        assert snapshot.trigger == TRIGGER_BEFORE_UPDATE
        assert snapshot.archive_sha256 == hashlib.sha256(panel.backup).hexdigest()
        assert entries == archive_entries(panel.backup)
        return await stage(carrier, apk, before_dispatch=before_dispatch)

    notice_id = f"panel_assistant_update_backup_failed_{entity._entry_id}"
    notices = persistent_notification._async_get_or_create_notifications(hass)
    if result == "saved":
        monkeypatch.setattr(SessionCarrier, "async_stage_apk", stage_after_backup)
        await _install(entity)
        assert panel.fetched == APK
        assert panel.ops.count("install.apk.commit") == 1
        assert entity.installed_version == VERSION
        assert notice_id not in notices
    else:
        error = await _refused(entity)
        assert error.translation_key == (
            "update_busy" if result == "busy" else "panel_backup_failed"
        )
        assert "install.apk" not in panel.ops
        assert "install.apk.commit" not in panel.ops
        assert panel.fetched is None
        assert entity.installed_version == OLD[0]
        assert await kept_backups(hass, entity._entry_id) == []
        assert "update stopped" in notices[notice_id]["message"].lower()

    assert [call.args[0].path for call in post.await_args_list] == [BACKUP_PATH] * 2
    assert panel.ops.count("backup") == 2
    assert not entity.in_progress
    assert not async_get_blobs(hass)._transfers


@pytest.mark.parametrize("retarget", ["config", "runtime"])
async def test_busy_backup_retry_cannot_keep_archive_after_retarget_during_ingest(
    hass: HomeAssistant,
    offline: Any,
    monkeypatch: pytest.MonkeyPatch,
    hass_storage: dict[str, Any],
    retarget: str,
) -> None:
    entity, panel = offline
    entry = hass.config_entries.async_get_entry(entity._entry_id)
    assert entry is not None and not paired_session_required(entry)
    monkeypatch.setattr(update_staging, "_BUSY_BACKUP_RETRY_SECONDS", 0)
    post = AsyncMock(side_effect=[(409, b'{"error":"busy"}'), (200, panel.backup)])
    monkeypatch.setattr(HaPaneldClient, "_async_post_bounded", post)
    monkeypatch.setattr(HaPaneldClient, "async_backup_panel", _legacy_http_backup)

    async def expired(_args: dict[str, Any]) -> list[Answer]:
        return [("failed", "expired", None)]

    panel.answers["backup"] = expired
    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    verify = panel_backup.verify_panel_backup

    def pause_verification(data: bytes) -> tuple[int, str]:
        assert data == panel.backup
        loop.call_soon_threadsafe(started.set)
        assert release.wait(10)
        return verify(data)

    set_everywhere(monkeypatch, panel_backup, "verify_panel_backup", pause_verification)
    install = asyncio.create_task(_install(entity))
    try:
        async with asyncio.timeout(5):
            await started.wait()
        address = "192.0.2.11"
        if retarget == "config":
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_ADDRESS: address}
            )
            await hass.async_block_till_done()
        else:
            entity.coordinator.client.address = normalize_address(address)
        assert entity.coordinator.client.address.stored_value == address
    finally:
        release.set()
        (error,) = await asyncio.gather(install, return_exceptions=True)

    assert [call.args[0].path for call in post.await_args_list] == [BACKUP_PATH] * 2
    assert await kept_backups(hass, entity._entry_id) == []
    saved_index = hass_storage.get(panel_backup.STORE_KEY, {}).get("data", {})
    assert entity._entry_id not in saved_index.get("panels", {})
    assert "install.apk" not in panel.ops
    assert "install.apk.commit" not in panel.ops
    for name in ("async_stage_apk", "async_commit_apk"):
        getattr(HaPaneldClient, name).assert_not_awaited()
    assert isinstance(error, HomeAssistantError)
    assert error.translation_key == "panel_changed_during_update"


class TestBusyBackupIndexWrite:
    @pytest.fixture
    def hass_storage(self) -> dict[str, Any]:
        """Use the real Home Assistant Store only for these caller cases."""
        return {}

    @pytest.mark.parametrize("retarget", [False, True], ids=["control", "retarget"])
    async def test_busy_backup_retry_index_respects_retarget(
        self,
        hass: HomeAssistant,
        offline: Any,
        monkeypatch: pytest.MonkeyPatch,
        retarget: bool,
    ) -> None:
        entity, panel = offline
        entry_id = entity._entry_id
        monkeypatch.setattr(update_staging, "_BUSY_BACKUP_RETRY_SECONDS", 0)

        async def busy_once(_args: dict[str, Any]) -> list[Answer]:
            del panel.answers["backup"]
            return [("refused", "failed", {"error": "busy"})]

        panel.answers["backup"] = busy_once
        store = panel_backup.async_get_panel_backups(hass)
        assert store is not None
        index = store._store
        path = Path(index.path)
        started = asyncio.Event()
        release = threading.Event()
        loop = asyncio.get_running_loop()
        publications: list[Path] = []

        def pause_before_publication(data: str | bytes) -> None:
            if entry_id in json.loads(data)["data"]["panels"]:
                loop.call_soon_threadsafe(started.set)
                assert release.wait(10)

        stage = getattr(panel_backup, "_stage_conditional_backup_index", None)
        if stage is None:
            # Keep this reproducer runnable against the prior Core Store write.
            writer, name = _atomic_writer(index)
            write = getattr(writer, name)

            def pause_before_write(mode: str, data: str | bytes) -> None:
                pause_before_publication(data)
                write(mode, data)

            monkeypatch.setattr(writer, name, pause_before_write)
        else:

            def pause_after_stage(*args, **kwargs):
                staged = stage(*args, **kwargs)
                pause_before_publication(Path(staged).read_bytes())
                return staged

            monkeypatch.setattr(
                panel_backup, "_stage_conditional_backup_index", pause_after_stage
            )

        def track_publication(replace):
            def tracked(src, dst, *args, **kwargs):
                result = replace(src, dst, *args, **kwargs)
                if release.is_set() and os.fspath(dst) == os.fspath(path):
                    publications.append(Path(src))
                return result

            return tracked

        monkeypatch.setattr(os, "rename", track_publication(os.rename))
        monkeypatch.setattr(os, "replace", track_publication(os.replace))

        def read_index() -> dict[str, Any]:
            try:
                return json.loads(path.read_bytes())["data"]["panels"]
            except FileNotFoundError:
                return {}

        install = asyncio.create_task(_install(entity))
        try:
            async with asyncio.timeout(5):
                await started.wait()
            assert store.snapshots(entry_id) == []
            assert entry_id not in await hass.async_add_executor_job(read_index)
            if retarget:
                entity.coordinator.client.address = normalize_address("192.0.2.11")
        finally:
            release.set()
            (error,) = await asyncio.gather(install, return_exceptions=True)

        assert panel.ops.count("backup") == 2
        persisted = await hass.async_add_executor_job(read_index)
        if retarget:
            assert isinstance(error, HomeAssistantError)
            assert error.translation_key == "panel_changed_during_update"
            assert "install.apk" not in panel.ops
            assert "install.apk.commit" not in panel.ops
            assert entry_id not in persisted, "Retry archive persisted after retarget"
            assert not publications, "Retry archive replaced the index before cleanup"
            assert await kept_backups(hass, entry_id) == []
        else:
            assert error is None
            assert publications
            assert len(persisted[entry_id]["snapshots"]) == 1
            [(snapshot, entries)] = await kept_backups(hass, entry_id)
            assert snapshot.archive_sha256 == hashlib.sha256(panel.backup).hexdigest()
            assert entries == archive_entries(panel.backup)
            assert panel.ops.count("install.apk.commit") == 1


@pytest.mark.parametrize("retarget", ["config", "runtime", "runtime_round_trip"])
async def test_busy_backup_retry_rejects_retarget_after_session_expiry(
    hass: HomeAssistant,
    offline: Any,
    monkeypatch: pytest.MonkeyPatch,
    retarget: str,
) -> None:
    entity, panel = offline
    entry = hass.config_entries.async_get_entry(entity._entry_id)
    assert entry is not None and not paired_session_required(entry)
    monkeypatch.setattr(update_staging, "_BUSY_BACKUP_RETRY_SECONDS", 0)
    post = AsyncMock(return_value=(200, panel.backup))
    monkeypatch.setattr(HaPaneldClient, "_async_post_bounded", post)
    monkeypatch.setattr(HaPaneldClient, "async_backup_panel", _legacy_http_backup)

    async def retarget_then_expire(_args: dict[str, Any]) -> list[Answer]:
        if panel.ops.count("backup") == 1:
            return [("refused", "failed", {"error": "busy"})]
        address = "192.0.2.11"
        if retarget == "config":
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_ADDRESS: address}
            )
            await hass.async_block_till_done()
        else:
            client = entity.coordinator.client
            original = client.address
            client.address = normalize_address(address)
            assert entry.data[CONF_ADDRESS] != address
            if retarget == "runtime_round_trip":
                client.address = original
                address = original.stored_value
        assert entity.coordinator.client.address.stored_value == address
        return [("failed", "expired", None)]

    panel.answers["backup"] = retarget_then_expire
    error = await _refused(entity)

    assert panel.ops.count("backup") == 2
    assert [call.args[0] for call in post.await_args_list] == []
    assert error.translation_key == "panel_changed_during_update"
    assert await kept_backups(hass, entity._entry_id) == []
    assert "install.apk" not in panel.ops


async def test_successful_busy_backup_does_not_stage_over_http_after_retarget(
    hass: HomeAssistant, offline: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    entity, panel = offline
    monkeypatch.setattr(update_staging, "_BUSY_BACKUP_RETRY_SECONDS", 0)
    post = AsyncMock(return_value=(412, b""))
    monkeypatch.setattr(HaPaneldClient, "_async_post_bounded", post)
    monkeypatch.setattr(HaPaneldClient, "async_stage_apk", _legacy_http_stage)

    async def busy_once(_args: dict[str, Any]) -> list[Answer]:
        del panel.answers["backup"]
        return [("refused", "failed", {"error": "busy"})]

    async def retarget_then_expire(_args: dict[str, Any]) -> list[Answer]:
        entity.coordinator.client.address = normalize_address("192.0.2.11")
        return [("failed", "expired", None)]

    panel.answers.update({"backup": busy_once, "install.apk": retarget_then_expire})
    error = await _refused(entity)

    [(snapshot, _)] = await kept_backups(hass, entity._entry_id)
    assert snapshot.trigger == TRIGGER_BEFORE_UPDATE
    assert panel.ops.count("backup") == 2
    assert panel.ops.count("install.apk") == 1
    assert "install.apk.commit" not in panel.ops
    assert [call.args[0] for call in post.await_args_list] == []
    assert error.translation_key == "panel_changed_during_update"


async def test_a_busy_upload_slot_reads_as_busy(
    hass: HomeAssistant, offline: Any
) -> None:
    entity, panel = offline

    async def busy(_args: dict[str, Any]) -> list[Answer]:
        return [("refused", "failed", {"ok": False, "error": "upload-busy"})]

    panel.answers["install.apk"] = busy

    error = await _refused(entity)

    assert error.translation_key == "update_busy"
    assert "install.apk.commit" not in panel.ops
    assert not async_get_blobs(hass)._transfers


async def test_room_lost_while_the_update_is_prepared_asks_the_panel_for_nothing(
    hass: HomeAssistant, offline: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even a refused request makes the panel drop the upload it already holds."""
    entity, panel = offline
    room = PropertyMock(return_value=StorageUsage(1, None, None, {}, len(APK)))
    monkeypatch.setattr(HaPaneldDataUpdateCoordinator, "reported_storage_usage", room)
    blobs = async_get_blobs(hass)
    register = blobs.async_download

    async def lose_room(*args: Any) -> Any:
        registered = await register(*args)
        room.return_value = StorageUsage(2, None, None, {}, len(APK) - 1)
        return registered

    monkeypatch.setattr(blobs, "async_download", lose_room)

    error = await _refused(entity)

    assert error.translation_key == "update_no_space"
    assert "install.apk" not in panel.ops
    assert not blobs._transfers


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        ("disabled", "UploadDisabledError"),
        ("no-root", "StagingUnavailableError"),
        ("stopping", "StagingUnavailableError"),
        ("blob-mismatch", "UpdateRejectedError"),
    ],
)
async def test_a_refused_stage_maps_like_its_http_status(
    hass: HomeAssistant, offline: Any, error: str, expected: str
) -> None:
    entity, panel = offline

    async def refuse(_args: dict[str, Any]) -> list[Answer]:
        return [("refused", "failed", {"ok": False, "error": error})]

    panel.answers["install.apk"] = refuse

    with pytest.raises(HaPaneldError) as raised:
        await SessionCarrier(hass, entity._entry_id).async_stage_apk(APK)
    assert type(raised.value).__name__ == expected
    # The app the panel never fetched is not kept in memory after the refusal.
    assert not async_get_blobs(hass)._transfers


# The app's own native replies (ControlPlaneSession.reply): a refused outcome
# with code "failed" and the route's JSON body as the result, and no route
# status. Stage bodies are stageInspect's {"ok":false,"error":...}; commit
# bodies are commitApk's {"status":...}.
@pytest.mark.parametrize(
    ("op", "body", "reason"),
    [
        (
            "install.apk",
            {"ok": False, "error": "blob-unavailable"},
            "it could not download the update from Home Assistant (blob-unavailable)",
        ),
        (
            "install.apk",
            {"ok": False, "error": "a-future-code"},
            'it answered "a-future-code"',
        ),
        (
            "install.apk",
            {"ok": False, "error": "not-an-apk"},
            "it could not read the update file it received (not-an-apk)",
        ),
        (
            "install.apk.commit",
            {"status": "stale-or-missing"},
            "it no longer has the downloaded update, so start the update again "
            "(stale-or-missing)",
        ),
    ],
)
async def test_a_staging_refusal_names_the_panels_reason(
    hass: HomeAssistant, offline: Any, op: str, body: dict[str, Any], reason: str
) -> None:
    """The owner reads why the panel said no, not an empty Install tab."""
    entity, panel = offline

    async def refuse(_args: dict[str, Any]) -> list[Answer]:
        return [("refused", "failed", body)]

    panel.answers[op] = refuse

    error = await _refused(entity)

    assert error.translation_key == "update_refused_by_panel"
    assert error.translation_placeholders["reason"] == reason
    report = await async_support_report(
        hass, panel_failure_issue_id(f"update:{entity._entry_id}")
    )
    assert report is not None and reason in report


@pytest.mark.parametrize("error", [None, "", 7, "x" * 121, "bad\ncode", "caf\u00e9"])
async def test_a_staging_refusal_without_a_usable_code_stays_generic(
    hass: HomeAssistant, offline: Any, error: object
) -> None:
    entity, panel = offline

    async def refuse(_args: dict[str, Any]) -> list[Answer]:
        return [("refused", "failed", {"ok": False, "error": error})]

    panel.answers["install.apk"] = refuse

    assert (await _refused(entity)).translation_key == "update_rejected"


@pytest.mark.parametrize(
    ("body", "expected", "kept"),
    [
        # commitApk answers this before claiming the upload: nothing was sent.
        (
            {"status": "stale-or-missing", "error": "ignored"},
            "update_refused_by_panel",
            False,
        ),
        # No proof the commit was not dispatched: it may have acted.
        ({"status": "a-future-code"}, "update_not_accepted", True),
        ({"ok": False, "error": "stale-or-missing"}, "update_not_accepted", True),
        ({"ok": False}, "update_not_accepted", True),
    ],
)
async def test_a_commit_refusal_keeps_its_receipt_unless_not_dispatched(
    hass: HomeAssistant, offline: Any, body: dict[str, Any], expected: str, kept: bool
) -> None:
    """Only a refusal Android sends before claiming the upload drops the receipt."""
    entity, panel = offline

    async def refuse(_args: dict[str, Any]) -> list[Answer]:
        return [("refused", "failed", body)]

    panel.answers["install.apk.commit"] = refuse

    error = await _refused(entity)

    assert error.translation_key == expected
    if expected == "update_refused_by_panel":
        assert "(stale-or-missing)" in error.translation_placeholders["reason"]
    report = await async_support_report(
        hass, panel_failure_issue_id(f"update:{entity._entry_id}")
    )
    assert report is not None
    assert (".apk_submission: True" in report) is kept


async def test_a_stage_refusal_reads_only_its_error_field(
    hass: HomeAssistant, offline: Any
) -> None:
    entity, panel = offline

    async def refuse(_args: dict[str, Any]) -> list[Answer]:
        return [("refused", "failed", {"ok": False, "status": "blob-unavailable"})]

    panel.answers["install.apk"] = refuse

    assert (await _refused(entity)).translation_key == "update_rejected"


async def test_a_commit_the_owner_approves_installs_in_one_go(
    hass: HomeAssistant, offline: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The panel binds its approval to this commit's token; the update waits for it.

    The owner approves after the commit's own deadline, which only the approval
    window covers.
    """
    entity, panel = offline
    monkeypatch.setattr(transport_protocol, "COMMAND_TIMEOUT", 0.5)
    panel.approve_first = {"install.apk.commit"}
    panel.approval_delay = 1.0

    await _install(entity)

    assert panel.ops.count("install.apk.commit") == 1
    assert entity.installed_version == VERSION


async def test_a_commit_waiting_for_approval_asks_for_it(
    hass: HomeAssistant, offline: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    entity, panel = offline
    monkeypatch.setattr(transport_protocol, "COMMAND_TIMEOUT", 0.2)
    monkeypatch.setattr(session_carrier, "APPROVAL_SECONDS", 0.2)
    monkeypatch.setattr(session_carrier, "BACKUP_TIMEOUT_SECONDS", 0.2)

    async def pending(_args: dict[str, Any]) -> list[Answer]:
        return [("pending_approval", None, None)]

    panel.answers["backup"] = pending
    panel.answers["install.apk.commit"] = pending

    error = await _refused(entity)

    assert isinstance(error, _UpdateRefusalError)
    assert error.translation_key == "update_approval_required"
    notice_id = f"panel_assistant_update_backup_failed_{entity._entry_id}"
    assert notice_id in persistent_notification._async_get_or_create_notifications(hass)
    assert panel.fetched == APK
    assert panel.ops.count("install.apk.commit") == 1
    assert entity.installed_version == OLD[0]
    issue_id = panel_failure_issue_id(f"update:{entity._entry_id}")
    report = await async_support_report(hass, issue_id)
    assert report is not None and ".apk_submission: True" in report


@pytest.fixture
async def paired(
    hass: HomeAssistant, offline: Any
) -> tuple[HaPaneldUpdateEntity, FakePanel]:
    """A current panel that negotiated a management route independent of REST."""
    entity, panel = offline
    await panel.close()
    await hass.async_block_till_done()
    panel.offer_optional_rest = True
    await panel.connect()
    await entity.coordinator.async_refresh()
    # The update must wait even if Home Assistant has a recent address proof.
    entity.coordinator.reachable = True
    assert paired_session_required(
        hass.config_entries.async_get_entry(entity._entry_id)
    )
    assert entity.latest_version == VERSION
    return entity, panel


async def _drop(
    panel: FakePanel, op: str, entity: HaPaneldUpdateEntity
) -> asyncio.Task[None]:
    reached, _ = panel.pause(op)
    update = asyncio.create_task(_install(entity))
    await asyncio.wait_for(reached.wait(), 5)
    await panel.close()
    return update


@pytest.mark.parametrize("op", ["backup", "install.apk"])
async def test_short_drop_repeats_only_the_interrupted_transfer(
    hass: HomeAssistant, paired: Any, monkeypatch: pytest.MonkeyPatch, op: str
) -> None:
    entity, panel = paired
    clock = LoopClock(hass, monkeypatch)
    changes = []
    hass.bus.async_listen(ir.EVENT_REPAIRS_ISSUE_REGISTRY_UPDATED, changes.append)
    update = await _drop(panel, op, entity)
    await clock.skip(6)
    await panel.connect()
    await update
    await hass.async_block_till_done()

    assert entity.installed_version == VERSION
    assert panel.ops.count("backup") == (2 if op == "backup" else 1)
    assert panel.ops.count("install.apk") == (2 if op == "install.apk" else 1)
    assert panel.ops.count("install.apk.commit") == 1
    assert panel.fetched == APK
    assert await kept_backups(hass, entity._entry_id)
    assert not panel.http_calls
    issue_id = panel_failure_issue_id(f"update:{entity._entry_id}")
    assert not [e for e in changes if e.data["issue_id"] == issue_id]


async def _restart_repairs(hass: HomeAssistant, entry_id: str) -> None:
    """Rebuild Repairs from the saved report as at startup."""
    hass.data.pop(failure_store._DATA_KEY)
    ir.async_delete_issue(hass, DOMAIN, panel_failure_issue_id(f"update:{entry_id}"))
    await async_restore_update_failure(hass, entry_id)


async def test_long_drop_leaves_automatic_updates_free_to_install(
    hass: HomeAssistant, paired: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    entity, panel = paired
    entry_id = entity._entry_id
    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    with monkeypatch.context() as short:
        short.setattr(update_progress, "_RESTART_HEALTH_GRACE_SECONDS", 0.05)
        update = await _drop(panel, "install.apk", entity)
        with pytest.raises(HomeAssistantError) as error:
            await update
    assert error.value.translation_key == "panel_session_required"
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    await _restart_repairs(hass, entry_id)
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    assert await async_failure_events(hass, issue_id) == []
    assert not entity.in_progress

    # The next normal pass must really try the declared app again.
    updates = async_get_panel_updates(hass)
    assert updates is not None
    await panel.connect()
    await entity.coordinator.async_refresh()
    monkeypatch.setattr(update_policy, "PAIRED_APP", (VERSION, NEW[2]))
    await updates.async_set_enabled(True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert panel.ops.count("install.apk") == 2
    assert panel.ops.count("install.apk.commit") == 1
    assert panel.build == NEW


@pytest.mark.parametrize("op", ["backup", "install.apk", "install.apk.commit"])
async def test_core_restart_during_a_paired_update(
    hass: HomeAssistant, paired: Any, monkeypatch: pytest.MonkeyPatch, op: str
) -> None:
    """Only a request that could have installed the app should hold up a new pass."""
    entity, panel = paired
    entry_id = entity._entry_id
    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    reached, _ = panel.pause(op)
    updates = async_get_panel_updates(hass)
    assert updates is not None
    monkeypatch.setattr(update_policy, "PAIRED_APP", (VERSION, NEW[2]))
    await updates.async_set_enabled(True)
    await asyncio.wait_for(reached.wait(), 5)

    async def disconnect(_event: Any) -> None:
        await panel.close()

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, disconnect)
    await asyncio.wait_for(hass.async_stop(force=True), 5)

    async with async_test_home_assistant(
        config_dir=hass.config.config_dir
    ) as restarted:
        await ir.async_load(restarted)
        await restarted.config_entries.async_initialize()
        entry = restarted.config_entries.async_get_entry(entry_id)
        assert entry is not None
        await async_restore_update_failure(restarted, entry_id)
        repair = ir.async_get(restarted).async_get_issue(DOMAIN, issue_id)
        events = await async_failure_events(restarted, issue_id)
        await restarted.async_stop(force=True)
        if op == "install.apk.commit":
            assert repair is not None
            assert CONF_DEVICE_SETUP_OWED in entry.data
            assert any(event.get("apk_submission") for event in events)
            assert panel.ops.count("install.apk.commit") == 1
        else:
            assert repair is None
            assert CONF_DEVICE_SETUP_OWED not in entry.data
            assert events == []
            assert "install.apk.commit" not in panel.ops


async def test_backup_and_upload_share_one_reconnect(
    hass: HomeAssistant, paired: Any
) -> None:
    entity, panel = paired
    update = await _drop(panel, "backup", entity)
    reached, _ = panel.pause("install.apk")
    await panel.connect()
    await asyncio.wait_for(reached.wait(), 5)
    await panel.close()
    await panel.connect()
    with pytest.raises(HomeAssistantError) as error:
        await asyncio.wait_for(update, 5)
    assert error.value.translation_key == "panel_session_required"
    assert panel.ops.count("backup") == 2
    assert panel.ops.count("install.apk") == 1
    assert "install.apk.commit" not in panel.ops
    issue_id = panel_failure_issue_id(f"update:{entity._entry_id}")
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_reconnecting_during_a_busy_backup_keeps_its_target_guard(
    hass: HomeAssistant, paired: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    entity, panel = paired
    monkeypatch.setattr(update_staging, "_BUSY_BACKUP_RETRY_SECONDS", 0)
    reached = asyncio.Event()

    async def busy_once(_args: dict[str, Any]) -> list[Answer]:
        del panel.answers["backup"]
        panel.pauses["backup"] = reached, asyncio.Event()
        return [("refused", "failed", {"error": "busy"})]

    panel.answers["backup"] = busy_once
    update = asyncio.create_task(_refused(entity))
    await asyncio.wait_for(reached.wait(), 5)
    await panel.close()
    client = entity.coordinator.client
    original = client.address
    client.address = normalize_address("192.0.2.11")
    client.address = original
    await panel.connect()
    assert (await update).translation_key == "panel_changed_during_update"
    assert panel.ops.count("backup") == 2
    assert "install.apk" not in panel.ops
    assert "install.apk.commit" not in panel.ops


async def test_long_drop_keeps_an_older_unfinished_bundle(
    hass: HomeAssistant, paired: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    entity, panel = paired
    entry_id = entity._entry_id
    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    await async_record_update_bundle(hass, entry_id, VERSION, None)
    before = await async_failure_events(hass, issue_id)
    assert before
    monkeypatch.setattr(update_progress, "_RESTART_HEALTH_GRACE_SECONDS", 0.05)
    update = await _drop(panel, "backup", entity)
    with pytest.raises(HomeAssistantError) as error:
        await update
    assert error.value.translation_key == "panel_session_required"
    await _restart_repairs(hass, entry_id)
    assert await async_failure_events(hass, issue_id) == before
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None


@pytest.mark.parametrize("change", ["panel", "release", "room"])
async def test_reconnect_cannot_bypass_update_checks(
    hass: HomeAssistant, paired: Any, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    entity, panel = paired
    update = await _drop(panel, "install.apk", entity)
    if change == "panel":
        entry = hass.config_entries.async_get_entry(entity._entry_id)
        assert entry is not None
        hass.config_entries.async_update_entry(entry, unique_id="another-panel")
    elif change == "release":
        monkeypatch.setattr(StableReleaseCoordinator, "candidates_for", lambda *_: ())
    else:
        monkeypatch.setattr(
            HaPaneldDataUpdateCoordinator,
            "reported_storage_usage",
            PropertyMock(return_value=StorageUsage(1, None, None, {}, len(APK) - 1)),
        )
    await panel.connect()
    with pytest.raises(HomeAssistantError):
        await update
    assert panel.ops.count("install.apk") == 1
    assert "install.apk.commit" not in panel.ops


@pytest.mark.parametrize("op", ["install.apk.commit", "install.status"])
async def test_drop_after_submission_keeps_the_repair_without_resending(
    hass: HomeAssistant, paired: Any, monkeypatch: pytest.MonkeyPatch, op: str
) -> None:
    entity, panel = paired
    monkeypatch.setattr(update_progress, "_ANDROID_PACKAGE_INSTALL_MAX_SECONDS", 0)
    monkeypatch.setattr(update_progress, "_RESTART_HEALTH_GRACE_SECONDS", 2)
    if op == "install.status":
        panel.answers["install.apk.commit"] = AsyncMock(
            return_value=[("applied", None, {"status": "started"})]
        )
    update = await _drop(panel, op, entity)
    await panel.connect()
    with pytest.raises(HomeAssistantError):
        await update
    assert panel.ops.count("install.apk") == panel.ops.count("install.apk.commit") == 1
    issue_id = panel_failure_issue_id(f"update:{entity._entry_id}")
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None


@pytest.mark.parametrize("fails", [False, True])
async def test_closing_try_again_leaves_the_update_running(
    hass: HomeAssistant, paired: Any, fails: bool
) -> None:
    entity, panel = paired
    assert await async_setup_component(hass, "repairs", {})
    manager = repairs_flow_manager(hass)
    assert manager is not None
    entry_id = entity._entry_id
    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    await async_record_update_failure(
        hass, entry_id, "Panel", VERSION, RuntimeError("earlier")
    )
    reached, answer = panel.pause("install.apk")
    if fails:
        panel.answers["install.apk"] = AsyncMock(
            return_value=[("refused", "failed", {"error": "disabled"})]
        )
    issue = {"issue_id": issue_id}
    flow = await manager.async_init(DOMAIN, context=issue, data=issue)
    result = await manager.async_configure(flow["flow_id"], {"next_step_id": "retry"})
    assert result["type"] == "progress"
    await asyncio.wait_for(reached.wait(), 5)
    manager.async_abort(flow["flow_id"])
    await asyncio.sleep(0)
    answer.set()
    await hass.async_block_till_done()
    repair = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    if fails:
        assert repair is not None
        assert repair.severity == ir.IssueSeverity.WARNING
        events = await async_failure_events(hass, issue_id)
        assert any(e.get("translation_key") == "upload_disabled" for e in events)
        await _restart_repairs(hass, entry_id)
        restored = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
        assert restored is not None and restored.severity == ir.IssueSeverity.WARNING
    else:
        assert panel.build == NEW
        assert panel.ops.count("install.apk.commit") == 1
        assert repair is None


async def test_failed_update_is_a_warning_even_after_restart(
    hass: HomeAssistant, paired: Any
) -> None:
    entity, panel = paired
    panel.answers["install.apk"] = AsyncMock(
        return_value=[("refused", "failed", {"error": "disabled"})]
    )
    assert (await _refused(entity)).translation_key == "upload_disabled"
    issue_id = panel_failure_issue_id(f"update:{entity._entry_id}")
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, issue_id).severity == ir.IssueSeverity.WARNING
    await _restart_repairs(hass, entity._entry_id)
    assert issues.async_get_issue(DOMAIN, issue_id).severity == ir.IssueSeverity.WARNING


async def test_failed_first_install_stays_an_error(hass: HomeAssistant) -> None:
    issue_id = panel_failure_issue_id("install:panel")
    raise_install_issue(
        hass,
        issue_id,
        {"kind": "install", "panel": "Panel", "reason": "install_failed"},
    )
    assert (
        ir.async_get(hass).async_get_issue(DOMAIN, issue_id).severity
        == ir.IssueSeverity.ERROR
    )


@pytest.mark.parametrize("failure", ["digest", "expired"])
async def test_paired_busy_backup_retry_failure_notifies_to_reconnect(
    hass: HomeAssistant,
    paired: tuple[HaPaneldUpdateEntity, FakePanel],
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    entity, panel = paired
    monkeypatch.setattr(update_staging, "_BUSY_BACKUP_RETRY_SECONDS", 0)

    async def busy_then_fail(args: dict[str, Any]) -> list[Answer]:
        if panel.ops.count("backup") == 1:
            return [("refused", "failed", {"error": "busy"})]
        if failure == "expired":
            return [("failed", "expired", None)]
        url = f"{blob.BLOB_PATH}{args['blob_token']}"
        response = await panel.http.put(url, data=panel.backup)
        assert response.status == 200
        reference = {"url": url, "size": len(panel.backup), "sha256": "0" * 64}
        return [("applied", None, {"blob": reference})]

    panel.answers["backup"] = busy_then_fail
    error = await _refused(entity)

    assert error.translation_key == "panel_session_required"
    assert panel.ops.count("backup") == 2
    assert panel.http_calls == []
    assert "install.apk" not in panel.ops
    assert await kept_backups(hass, entity._entry_id) == []
    notice_id = f"panel_assistant_update_backup_failed_{entity._entry_id}"
    notice = persistent_notification._async_get_or_create_notifications(hass)[notice_id]
    assert notice["title"] == "Pre-update backup failed"
    message = notice["message"].lower()
    assert "after the panel was busy" in message
    assert "reconnect" in message


@pytest.mark.parametrize(
    "interrupted",
    [
        "disconnected",
        "backup",
        "install.apk",
        "install.apk.commit",
        "ambiguous",
        "ambiguous-backup",
    ],
)
async def test_a_paired_update_waits_for_the_panel_session(
    hass: HomeAssistant,
    paired: tuple[HaPaneldUpdateEntity, FakePanel],
    interrupted: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity, panel = paired
    stages = ("backup", "install.apk", "install.apk.commit")
    malformed = {"ambiguous": "install.apk.commit", "ambiguous-backup": "backup"}
    interrupted_op = malformed.get(interrupted, interrupted)

    async def ambiguous(_args: dict[str, Any]) -> list[Answer]:
        return [("applied", None, {})]

    with (
        patch(
            "custom_components.panel_assistant.update_route.async_adb_route",
            new_callable=AsyncMock,
        ) as admit_adb,
        patch.object(update_staging, "async_adb_route", new_callable=AsyncMock) as adb,
        patch.object(
            update_staging, "async_relaunch_stopped_app", new_callable=AsyncMock
        ) as relaunch,
    ):
        with monkeypatch.context() as short:
            short.setattr(update_progress, "_RESTART_HEALTH_GRACE_SECONDS", 0.1)
            if interrupted == "disconnected":
                await panel.close()
                await hass.async_block_till_done()
                error = await _refused(entity)
            elif interrupted in malformed:
                panel.answers[interrupted_op] = ambiguous
                error = await _refused(entity)
            else:
                update = await _drop(panel, interrupted_op, entity)
                with pytest.raises(HomeAssistantError) as raised:
                    await update
                error = raised.value

        expected_stages = (
            list(stages[: stages.index(interrupted_op) + 1])
            if interrupted_op in stages
            else []
        )
        assert [op for op in panel.ops if op in stages] == expected_stages
        assert error.translation_key == "panel_session_required"
        assert not entity.in_progress
        assert entity.installed_version == OLD[0]
        assert not async_get_blobs(hass)._transfers
        panel.answers.clear()
        panel.approve_first = {"install.apk.commit"}
        if interrupted not in malformed:
            assert async_get_sessions(hass).get(entity._entry_id) is None
            await panel.connect()
            await entity.coordinator.async_refresh()
        await _install(entity)

        assert [op for op in panel.ops if op in stages] == [*expected_stages, *stages]
        assert entity.installed_version == VERSION
        assert entity.extra_state_attributes == {
            "update_route": "pulled_from_home_assistant"
        }
        assert not async_get_blobs(hass)._transfers
        for name in _HTTP_STAGING_CALLS:
            getattr(HaPaneldClient, name).assert_not_awaited()
        admit_adb.assert_not_awaited()
        adb.assert_not_awaited()
        relaunch.assert_not_awaited()


async def test_a_paired_update_retries_after_native_approval_expires(
    paired: tuple[HaPaneldUpdateEntity, FakePanel],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity, panel = paired
    monkeypatch.setattr(transport_protocol, "COMMAND_TIMEOUT", 0.2)
    monkeypatch.setattr(session_carrier, "APPROVAL_SECONDS", 0.2)

    async def pending(_args: dict[str, Any]) -> list[Answer]:
        return [("pending_approval", None, None)]

    panel.answers["install.apk.commit"] = pending
    assert (await _refused(entity)).translation_key == "update_approval_required"
    assert panel.ops.count("install.apk.commit") == 1
    assert entity.installed_version == OLD[0]

    del panel.answers["install.apk.commit"]
    panel.approve_first = {"install.apk.commit"}
    await _install(entity)

    assert panel.ops.count("install.apk") == 2
    assert panel.ops.count("install.apk.commit") == 2
    assert entity.installed_version == VERSION
    for name in _HTTP_STAGING_CALLS:
        getattr(HaPaneldClient, name).assert_not_awaited()


async def test_a_refused_commit_maps_like_its_http_status(
    hass: HomeAssistant, offline: Any
) -> None:
    entity, panel = offline

    async def refuse(_args: dict[str, Any]) -> list[Answer]:
        return [("refused", "failed", {"status": "disabled"})]

    panel.answers["install.apk.commit"] = refuse

    error = await _refused(entity)

    assert error.translation_key == "upload_disabled"
    issue_id = panel_failure_issue_id(f"update:{entity._entry_id}")
    report = await async_support_report(hass, issue_id)
    assert report is not None and ".apk_submission" not in report


# --- the repair ------------------------------------------------------------------


async def test_a_session_managed_panel_has_an_update_route_while_unreachable(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    no_release: None,
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    coordinator = entry.runtime_data.coordinator
    issue_id = no_update_route_issue_id(entry.entry_id)
    panel = FakePanel(hass, hass_ws_client, hass_client, hass_read_only_access_token)
    with _http_blocked():
        # The address stops answering, and the route checks that started settle.
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        # Raised while the panel had no route of its own.
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="no_update_route",
        )
        await panel.connect()
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        await panel.close()

    assert not entry.runtime_data.coordinator.reachable
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


# --- the blob view ---------------------------------------------------------------


@pytest.fixture
def no_release(monkeypatch: pytest.MonkeyPatch) -> None:
    """Know of no release, so setting up a panel never reaches GitHub."""
    monkeypatch.setattr(
        StableReleaseCoordinator, "_async_update_data", AsyncMock(return_value=None)
    )


@pytest.fixture
async def bound(hass: HomeAssistant, hass_read_only_user: Any, no_release: None) -> str:
    entry = await _load(hass, hass_read_only_user.id)
    return entry.entry_id


async def test_a_download_is_served_once_to_its_panel_only(
    hass: HomeAssistant,
    bound: str,
    hass_client: Any,
    hass_read_only_access_token: str,
) -> None:
    blobs = async_get_blobs(hass)
    _token, reference = blobs.download(
        bound,
        b"app bytes",
        "application/x-test",
        sha256=hashlib.sha256(b"app bytes").hexdigest(),
    )
    admin = await hass_client()
    panel = await hass_client(hass_read_only_access_token)

    # Another user, even an administrator, is told nothing and uses nothing up.
    assert (await admin.get(reference["url"])).status == 404
    first = await panel.get(reference["url"])
    assert first.status == 200
    assert await first.read() == b"app bytes"
    assert reference["sha256"] == hashlib.sha256(b"app bytes").hexdigest()
    assert (await panel.get(reference["url"])).status == 404


async def test_an_upload_is_received_once_from_its_panel_only(
    hass: HomeAssistant,
    bound: str,
    hass_client: Any,
    hass_read_only_access_token: str,
) -> None:
    blobs = async_get_blobs(hass)
    token, received = blobs.upload(bound)
    url = f"/api/panel_assistant/blob/{token}"
    admin = await hass_client()
    panel = await hass_client(hass_read_only_access_token)

    assert (await admin.put(url, data=b"other")).status == 404
    assert not received.done()
    answer = await panel.put(url, data=b"backup")
    assert answer.status == 200
    assert await answer.json() == {
        "size": 6,
        "sha256": hashlib.sha256(b"backup").hexdigest(),
    }
    assert received.result() == b"backup"
    assert (await panel.put(url, data=b"again")).status == 404


async def test_an_expired_token_is_refused(
    hass: HomeAssistant,
    bound: str,
    hass_client: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    blobs = async_get_blobs(hass)
    _token, reference = blobs.download(
        bound, b"app", "application/x-test", sha256=hashlib.sha256(b"app").hexdigest()
    )
    upload, _received = blobs.upload(bound)
    panel = await hass_client(hass_read_only_access_token)
    now = blob._now()
    monkeypatch.setattr(blob, "_now", lambda: now + blob.BLOB_LIFETIME_SECONDS + 1)

    assert (await panel.get(reference["url"])).status == 404
    assert (
        await panel.put(f"/api/panel_assistant/blob/{upload}", data=b"x")
    ).status == 404


async def test_a_token_answers_only_its_own_direction(
    hass: HomeAssistant,
    bound: str,
    hass_client: Any,
    hass_read_only_access_token: str,
) -> None:
    blobs = async_get_blobs(hass)
    _token, reference = blobs.download(
        bound, b"app", "application/x-test", sha256=hashlib.sha256(b"app").hexdigest()
    )
    upload, received = blobs.upload(bound)
    upload_url = f"/api/panel_assistant/blob/{upload}"
    panel = await hass_client(hass_read_only_access_token)

    assert (await panel.put(reference["url"], data=b"x")).status == 404
    assert (await panel.get(upload_url)).status == 404
    # Neither wrong use spent the token.
    assert (await panel.get(reference["url"])).status == 200
    assert (await panel.put(upload_url, data=b"y")).status == 200
    assert received.result() == b"y"


async def test_an_oversize_upload_is_refused_and_fails_its_wait(
    hass: HomeAssistant,
    bound: str,
    hass_client: Any,
    hass_read_only_access_token: str,
) -> None:
    blobs = async_get_blobs(hass)
    token, received = blobs.upload(bound, max_bytes=8)
    panel = await hass_client(hass_read_only_access_token)

    answer = await panel.put(f"/api/panel_assistant/blob/{token}", data=b"123456789")

    assert answer.status == 413
    assert isinstance(received.exception(), BlobTransferError)


async def test_a_streamed_upload_past_the_cap_is_refused(
    hass: HomeAssistant,
    bound: str,
    hass_client: Any,
    hass_read_only_access_token: str,
) -> None:
    blobs = async_get_blobs(hass)
    token, received = blobs.upload(bound, max_bytes=8)
    panel = await hass_client(hass_read_only_access_token)

    async def chunks() -> Any:
        # No declared length, so only the reading loop can stop it.
        yield b"12345"
        yield b"6789"

    answer = await panel.put(f"/api/panel_assistant/blob/{token}", data=chunks())

    assert answer.status == 413
    assert isinstance(received.exception(), BlobTransferError)


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (
            {"error": "blob-unavailable"},
            "it could not download the backup from Home Assistant. "
            "Try again in a few minutes.",
        ),
        (
            {"error": "blob-mismatch"},
            "the backup did not arrive complete. Try again.",
        ),
        ({"error": "a reason in words"}, "a reason in words"),
        # Empty, so the sender's own fallback sentence is shown.
        ({}, ""),
    ],
)
async def test_a_refused_restore_says_why_in_words(
    hass: HomeAssistant, offline: Any, body: dict[str, Any], reason: str
) -> None:
    entity, panel = offline
    panel.restore_answer = ("refused", "failed", body)
    with pytest.raises(PanelRestoreRefusedError) as refused:
        await SessionCarrier(hass, entity._entry_id).async_restore_panel(
            panel.backup, dry_run=False
        )
    assert str(refused.value) == reason


async def test_a_busy_panel_refuses_a_restore_as_busy(
    hass: HomeAssistant, offline: Any
) -> None:
    """The panel answers {status: busy} while another operation holds it."""
    entity, panel = offline
    panel.restore_answer = ("refused", "failed", {"status": "busy"})
    with pytest.raises(UpdateBusyError):
        await SessionCarrier(hass, entity._entry_id).async_restore_panel(
            panel.backup, dry_run=True
        )


def _mark_translations(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> None:
    """Show which words came from the catalogue, and in which language."""

    async def marked(hass_: Any, language: str, *args: Any) -> dict[str, str]:
        texts = await async_get_translations(hass_, language, *args)
        return {name: f"[{language}] {text}" for name, text in texts.items()}

    monkeypatch.setattr(update_staging, "async_get_translations", marked, raising=False)
    hass.config.language = "de"


def _backup_notice(hass: HomeAssistant, entity: HaPaneldUpdateEntity) -> Any:
    notice_id = f"panel_assistant_update_backup_failed_{entity._entry_id}"
    return persistent_notification._async_get_or_create_notifications(hass)[notice_id]


async def test_a_missing_backup_notice_is_in_the_owners_language(
    hass: HomeAssistant, offline: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    entity, panel = offline
    _mark_translations(hass, monkeypatch)
    panel.backup_reference = lambda ref: {**ref, "sha256": "0" * 64}

    await _install(entity)

    notice = _backup_notice(hass, entity)
    assert notice["title"].startswith("[de] ")
    assert notice["message"].startswith("[de] ")
    assert entity._panel_name() in notice["message"]


async def test_a_stopped_update_notice_is_in_the_owners_language(
    hass: HomeAssistant,
    paired: tuple[HaPaneldUpdateEntity, FakePanel],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity, panel = paired
    _mark_translations(hass, monkeypatch)
    monkeypatch.setattr(update_staging, "_BUSY_BACKUP_RETRY_SECONDS", 0)

    async def busy(_args: dict[str, Any]) -> list[Answer]:
        return [("refused", "failed", {"error": "busy"})]

    panel.answers["backup"] = busy
    await _refused(entity)

    notice = _backup_notice(hass, entity)
    assert notice["title"].startswith("[de] ")
    assert notice["message"].startswith("[de] ")
    assert entity._panel_name() in notice["message"]
