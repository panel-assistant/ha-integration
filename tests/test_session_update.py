"""A panel Home Assistant cannot reach updates over its own session.

The fake panel below holds a real session with the management grant, answers
the update's requests as the app does, and moves the app and the backup
through the real blob view with its own bound user's credential.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from homeassistant.components import persistent_notification
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir

from custom_components.panel_assistant import (
    blob,
    feed_coordinator,
    session_carrier,
    transport_protocol,
    update_staging,
)
from custom_components.panel_assistant import update as panel_update
from custom_components.panel_assistant.app_identity import (
    PACKAGE_ID,
)
from custom_components.panel_assistant.blob import BlobTransferError, async_get_blobs
from custom_components.panel_assistant.client import (
    CannotConnectError,
    HaPaneldClient,
    HaPaneldError,
    InvalidResponseError,
    UpdateBusyError,
    normalize_address,
)
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.feed_coordinator import StableReleaseCoordinator
from custom_components.panel_assistant.panel_backup import (
    TRIGGER_CHANGE,
    TRIGGER_MANUAL,
    TRIGGER_SCHEDULED,
)
from custom_components.panel_assistant.panel_backup_sweep import (
    async_sweep_panel_backups,
)
from custom_components.panel_assistant.repairs_failure import panel_failure_issue_id
from custom_components.panel_assistant.repairs_update_route import (
    no_update_route_issue_id,
)
from custom_components.panel_assistant.session_carrier import SessionCarrier
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from custom_components.panel_assistant.update import HaPaneldUpdateEntity
from custom_components.panel_assistant.update_coordinator import (
    PanelUpdateCoordinator,
    PanelUpdateSnapshot,
)
from custom_components.panel_assistant.update_errors import _UpdateRefusalError
from tests.backup_helpers import archive_entries, kept_backups
from tests.loop_io_guard import LoopIoGuard

from .test_availability import UPDATE_ENTITY, _load, _load_offline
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

    async def connect(self, build: tuple[str, str, int] = OLD) -> None:
        self.build = build
        if self.http is None:
            self.http = await self._http_client(self._token)
        self._ws = await self._ws_client(self.hass, self._token)
        await self._ws.send_json_auto_id(
            {
                **HELLO,
                "app": {"version": build[0], "version_code": build[2]},
                "capabilities": MANAGED,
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
        elif op == "info":
            answer = ("applied", None, {"shot": True})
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
    with _http_blocked(), _update_http_blocked(hass) as http_calls:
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


@contextlib.contextmanager
def _update_http_blocked(
    hass: HomeAssistant,
) -> Iterator[list[tuple[str, bool]]]:
    """No update call reaches the panel's address either.

    Yields each HTTP call made, with whether a session was up when it was.
    """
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

    with patch.multiple(
        HaPaneldClient, **{name: refuse(name) for name in _HTTP_UPDATE_CALLS}
    ):
        yield calls


async def _install(entity: HaPaneldUpdateEntity) -> None:
    async with asyncio.timeout(20):
        await entity.async_install(None, backup=False)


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
    assert entity.latest_version == VERSION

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


@pytest.mark.parametrize("outcome", ["approved", "expired", "ambiguous"])
async def test_signed_http_approval_resumes_only_the_live_staged_update(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    trust: None,  # noqa: F811
    key: Any,  # noqa: F811
    hass_ws_client: Any,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    socket_enabled: None,
    outcome: str,
) -> None:
    entity, _panel = await _session_panel(
        hass,
        monkeypatch,
        key,
        hass_ws_client,
        hass_client,
        hass_read_only_user,
        hass_read_only_access_token,
    )
    monkeypatch.setattr(
        panel_update, "async_update_webview", AsyncMock(return_value=None)
    )
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json_auto_id(
        {
            **HELLO,
            "capabilities": [*MANAGED, "rest_api_optional"],
            "rest_api_fallback": 1,
        }
    )
    hello = await client.receive_json()
    assert hello["success"]
    verifier = serialization.load_der_public_key(
        bytes.fromhex(hello["result"]["rest_api_fallback_key"])
    )
    assert isinstance(verifier, ec.EllipticCurvePublicKey)
    await client.close()
    await hass.async_block_till_done()
    assert async_get_sessions(hass).get(entity._entry_id) is None

    now = 0.0
    monkeypatch.setattr(update_staging, "time", SimpleNamespace(monotonic=lambda: now))
    challenges: set[str] = set()
    nonce = 0
    backups = 0
    staged: list[str] = []
    commits: list[tuple[str, str]] = []
    installs: list[str] = []
    approved: str | None = None
    running = OLD

    def verify(request: web.Request, policy: str | None = None) -> str:
        challenge = request.headers["X-Panel-REST-Challenge"]
        challenges.remove(challenge)
        target = request.raw_path if policy is None else f"{request.raw_path}\n{policy}"
        verifier.verify(
            bytes.fromhex(request.headers["X-Panel-REST-Proof"]),
            f"rest-api-v1\n{challenge}\n{request.method}\n{target}".encode(),
            ec.ECDSA(hashes.SHA256()),
        )
        return challenge

    async def health(request: web.Request) -> web.Response:
        nonlocal nonce
        body = _health(*running).strip() + " setup_complete=1"
        if request.query.get("rest_api_challenge") == "1":
            nonce += 1
            challenge = f"{nonce:064x}"
            challenges.add(challenge)
            body += f" rest_api_challenge={challenge}"
        return web.Response(text=f"{body}\n")

    async def status(request: web.Request) -> web.Response:
        verify(request)
        return web.json_response({**_STATUS, "home_ui": _HOME})

    async def install_status(request: web.Request) -> web.Response:
        verify(request)
        return web.json_response({"running": False, "component": "", "message": ""})

    async def backup(request: web.Request) -> web.Response:
        nonlocal backups
        verify(request)
        backups += 1
        return web.Response(body=_backup())

    async def stage(request: web.Request) -> web.Response:
        verify(request)
        assert await request.read() == APK
        token = f"stage-{len(staged) + 1}"
        staged.append(token)
        return web.json_response(
            {
                "ok": True,
                "token": token,
                "package": PACKAGE_ID,
                "version": VERSION,
                "signer": SIGNER,
            }
        )

    async def commit(request: web.Request) -> web.Response:
        nonlocal running
        token = str((await request.post())["token"])
        update = request.headers["X-Panel-REST-Update"]
        assert update.split(":")[3] == token
        challenge = verify(request, update)
        commits.append((token, challenge))
        assert token == staged[-1]
        if token != approved:
            return web.json_response(
                {"ok": False, "error": "approval-required", "approval_id": "1" * 32},
                status=202,
            )
        installs.append(token)
        if outcome == "ambiguous":
            return web.Response(text="unreadable install reply")
        running = NEW
        return web.json_response({"status": "started"})

    async def no_discard(_request: web.Request) -> web.Response:
        pytest.fail("An update awaiting approval must keep the staging token")

    routes = web.Application()
    routes.router.add_get("/api/v1/health", health)
    routes.router.add_get("/api/v1/status", status)
    routes.router.add_get("/api/v1/install/status", install_status)
    routes.router.add_post("/api/v1/backup", backup)
    routes.router.add_post("/api/v1/install/apk", stage)
    routes.router.add_post("/api/v1/install/apk/commit", commit)
    routes.router.add_post("/api/v1/install/apk/discard", no_discard)
    async with TestServer(routes, host="127.0.0.1") as server:
        address = f"127.0.0.1:{server.port}"
        entry = hass.config_entries.async_get_entry(entity._entry_id)
        assert entry is not None
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_ADDRESS: address}
        )
        entity.coordinator.client.address = normalize_address(address)
        await entity.coordinator.async_refresh()
        assert entity.installed_version == OLD[0]
        assert entity.latest_version == VERSION

        first = await _refused(entity)
        assert first.translation_key == "update_approval_required"
        assert backups == 1
        assert staged == ["stage-1"]
        assert [token for token, _ in commits] == staged
        assert installs == []

        approved = "stage-1"
        if outcome == "expired":
            now += 601
            assert (
                await _refused(entity)
            ).translation_key == "update_approval_required"
            assert staged == ["stage-1", "stage-2"]
            assert [token for token, _ in commits] == staged
            assert backups == 2
            assert installs == []
        else:
            if outcome == "ambiguous":
                assert (await _refused(entity)).translation_key == "update_not_accepted"
            else:
                await _install(entity)
                assert entity.installed_version == VERSION
            assert staged == ["stage-1"]
            assert [token for token, _ in commits] == ["stage-1", "stage-1"]
            assert backups == 1
            assert installs == ["stage-1"]
            if outcome == "ambiguous":
                # After a lost reply, even an explicit action cannot reuse it again.
                assert (
                    await _refused(entity)
                ).translation_key == "update_approval_required"
                assert [token for token, _ in commits] == [
                    "stage-1",
                    "stage-1",
                    "stage-2",
                ]
                assert installs == ["stage-1"]
        assert len({challenge for _, challenge in commits}) == len(commits)


async def test_a_refused_commit_maps_like_its_http_status(
    hass: HomeAssistant, offline: Any
) -> None:
    entity, panel = offline

    async def refuse(_args: dict[str, Any]) -> list[Answer]:
        return [("refused", "failed", {"status": "disabled"})]

    panel.answers["install.apk.commit"] = refuse

    error = await _refused(entity)

    assert error.translation_key == "upload_disabled"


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


async def test_a_busy_panel_refuses_a_restore_as_busy(
    hass: HomeAssistant, offline: Any
) -> None:
    """The panel answers {status: busy} while another operation holds it."""
    from custom_components.panel_assistant.client import UpdateBusyError
    from custom_components.panel_assistant.session_carrier import SessionCarrier

    entity, panel = offline
    panel.restore_answer = ("refused", "failed", {"status": "busy"})
    with pytest.raises(UpdateBusyError):
        await SessionCarrier(hass, entity._entry_id).async_restore_panel(
            panel.backup, dry_run=True
        )
