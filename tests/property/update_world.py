"""A fleet of fake panels on a real Panel Assistant, for the update sequences.

Everything on Home Assistant's side is real: the update entity, the automatic
updates, the Repairs and their flows, the saved reports and the session the
panel's commands travel on. Only the panel itself is played here, at the far
end of its session, together with the release catalogue, the APK download, the
pre-update backup and the two steps with their own tests (the WebView step and
the device setup pass), whose outcome a sequence chooses.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Coroutine, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from enum import Enum
from functools import partial
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import UUID

from homeassistant.components.repairs import repairs_flow_manager
from homeassistant.config_entries import SOURCE_USER, ConfigEntry
from homeassistant.const import CONF_ADDRESS, EVENT_STATE_CHANGED
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry, MockUser

from custom_components.panel_assistant import (
    device_setup,
    feed_coordinator,
    update_policy,
    update_staging,
)
from custom_components.panel_assistant import repairs as panel_repairs
from custom_components.panel_assistant import update as panel_update
from custom_components.panel_assistant.app_identity import (
    INSTALL_DESCRIPTOR_SCHEMAS,
    PACKAGE_ID,
)
from custom_components.panel_assistant.client import HaPaneldClient, PanelHealth
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP,
    CONF_DEVICE_SETUP_OWED,
    CONF_SESSION_WRITES,
    CONF_TRANSPORT_USER_ID,
    DEVICE_SETUP_ADOPT,
    DOMAIN,
    update_unique_id,
)
from custom_components.panel_assistant.failure_store import async_setup_update_pending
from custom_components.panel_assistant.identity_records import CONF_INSTALL_IDENTITY
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.panel_operations import (
    claim_panel_operation,
    panel_operation_active,
    release_panel_operation,
)
from custom_components.panel_assistant.release import (
    _RELEASE_SIGNER_CERTIFICATE_SHA256,
    InstallDescriptor,
    ReleaseArtifact,
    ReleaseResolutionError,
)
from custom_components.panel_assistant.runtime import async_get_panel_updates
from custom_components.panel_assistant.transport import (
    ws_command_result,
    ws_hello,
    ws_report_state,
)
from custom_components.panel_assistant.transport_sessions import async_get_sessions

from .virtual_home import VirtualHome

USER_ID = "panel-user"
# At most this long from choosing a panel to its install request: the download.
PICK_TO_SEND = 5
_STATUS = json.loads(
    (Path(__file__).parent.parent / "fixtures" / "status.json").read_text()
)


@dataclass(frozen=True, order=True)
class Build:
    """One build of the app."""

    code: int
    version: str

    @property
    def tag(self) -> str:
        return f"v{self.version}"

    @property
    def size(self) -> int:
        """Each build is a little larger than the one before it."""
        return self.code * 100_000

    def artifact(self) -> ReleaseArtifact:
        sha = f"{self.code:064x}"
        name = f"panel-assistant-{self.tag}.apk"
        return ReleaseArtifact(
            self.tag,
            self.version,
            name,
            f"https://example.test/{name}",
            sha,
            InstallDescriptor(
                schema=sorted(INSTALL_DESCRIPTOR_SCHEMAS)[0],
                release_tag=self.tag,
                version_name=self.version,
                version_code=self.code,
                apk_name=name,
                apk_size=self.size,
                apk_sha256=sha,
                package_id=PACKAGE_ID,
                signer_certificate_sha256=_RELEASE_SIGNER_CERTIFICATE_SHA256,
                min_sdk=26,
                supported_abis=("arm64-v8a", "armeabi-v7a"),
                database_compatibility="1-99",
                launch_component=f"{PACKAGE_ID}/.MainActivity",
            ),
            5,
            5,
        )


OLD = Build(800, "1.0.0")
# The build this Panel Assistant release declares, which it installs by itself.
PAIRED = Build(900, "1.1.0")
# A newer release of the app alone, which only the owner installs.
NEWER = Build(950, "1.2.0")
NEWEST = Build(990, "1.3.0")


class Room(Enum):
    """The largest app build a panel says it can take."""

    UNSAID = None  # An older app reports no limit, and takes what it is sent.
    NONE = PAIRED.size - 1
    DECLARED = PAIRED.size
    ENOUGH = NEWEST.size


class Fate(Enum):
    """What becomes of the next build a panel is asked to install."""

    INSTALLS = "installs it and comes back on it"
    INSTALLS_UNANSWERED = "installs it without answering the request"
    COMES_BACK_OLD = "takes it, restarts and comes back on the old app"
    STAYS_AWAY = "takes it and does not come back"
    SILENT = "never answers the request and keeps running"
    REFUSED_STAGE = "refuses the upload before anything is installed"
    NOT_STARTED = "refuses to start the install"
    REFUSED = "takes it, then reports why it was not installed"
    UNKNOWN = "takes it, then reports that the outcome is unknown"
    BLANK_HOME = "comes back on it without showing its dashboard"


@dataclass
class Sent:
    """One build a panel was asked to install."""

    build: Build
    at: float
    fate: Fate
    # An earlier update already had its owner asked to finish setting up.
    setup_asked: bool
    # An earlier update already had its Repair open.
    repair_stood: bool
    # The panel has since shown this build, which owes it the setup pass.
    shown: bool = False


class _Connection:
    """The WebSocket connection a panel's session travels on."""

    remote = "192.0.2.20"
    refresh_token_id = None

    def __init__(self, panel: FakePanel, user: Any) -> None:
        self.panel = panel
        self.user = user
        self.subscriptions: dict[int, Any] = {}

    def send_message(self, message: Any) -> None:
        if isinstance(message, bytes | str):
            message = json.loads(message)
        self.panel.receive(self, message)

    def send_result(self, _msg_id: int, _result: Any = None) -> None:
        pass

    def send_error(self, _msg_id: int, code: str, *_args: Any, **_kwargs: Any) -> None:
        raise AssertionError(f"Panel Assistant refused the panel: {code}")

    def context(self, _msg: Any) -> Any:
        return SimpleNamespace(user_id=self.user.id)


class FakePanel:
    """A wall panel: the app it runs, its session, and what installs do to it."""

    def __init__(self, world: World, index: int, name: str) -> None:
        self.world = world
        self.name = name
        self.did = f"{index + 1:x}" * 64
        self.entry_id = f"entry{index}"
        self.address = f"192.0.2.{20 + index}"
        self.build = OLD
        self.fate = Fate.INSTALLS
        self.home_ready = True
        self.webview_reason: str | None = None
        self.webview_unfinished = False
        self.setup_ready = True
        self.room = Room.ENOUGH
        # An app that has just started has not measured its storage for this long.
        self.measures_after = 45
        self._measured = True
        # The room its last report left on this connection, and since when, if
        # that report said so.
        self._said: tuple[float, int] | None = None
        # The same, whatever it has left unsaid since: what an update waits for.
        self._last_said: tuple[float, int] | None = None
        self.present = True
        # Whether it reports its state on connecting. Home Assistant then shows
        # nothing of a connection that is back within a minute.
        self.syncs = False
        self.sent: list[Sent] = []
        # Builds it was sent and has neither shown, nor refused, nor had
        # cleared by its owner: each holds that build back everywhere.
        self.unproven: set[Build] = set()
        # Whether the last build sent was still unanswered from before.
        self.sent_again = False
        # Builds whose failure the owner cleared before it showed them: setting up
        # waits for these, until it shows one it was sent since.
        self.awaited: set[Build] = set()
        self._cleared_at = 0.0
        # When Home Assistant first read each build from it.
        self.told: dict[Build, float] = {}
        # It runs a build it was sent, and no setup pass has finished since.
        self.setup_due = False
        # Its owner asked for a setup pass, by an update still under way or by a
        # Repair. A failure, a restart and a reload each end that: a pass then
        # waits to be asked for again.
        self.may_set_up = False
        self._staged: Build | None = None
        # The build whose refusal its install status reports.
        self._refused: Build | None = None
        self._slot: dict[str, Any] = {"running": False, "component": "", "message": ""}
        self._connection: _Connection | None = None
        # Home Assistant went down while the app was, or wanted to be, connected.
        self._wants_connection = False
        self._ids = 0
        # Invalidates what an earlier life of the app still had planned.
        self._life = 0

    # The panel's connection.

    @property
    def online(self) -> bool:
        return self._connection is not None

    def connect(self) -> None:
        """Open the app's session, if Home Assistant is there to accept it."""
        if self._connection is not None or not self.present:
            return
        hass = self.world.hass
        self._wants_connection = True
        entry = hass.config_entries.async_get_entry(self.entry_id)
        if entry is None:
            return
        user = hass.auth._store._users[USER_ID]
        connection = _Connection(self, user)
        # What it is asked before its hello is answered is lost: the app drops it.
        ws_hello(
            hass,
            connection,  # type: ignore[arg-type]
            ws_hello._ws_schema(  # type: ignore[attr-defined]
                {
                    "id": 1,
                    "type": f"{DOMAIN}/hello",
                    "protocol": {"min": 5, "max": 5},
                    "did": self.did,
                    "app": {
                        "version": self.build.version,
                        "version_code": self.build.code,
                    },
                    "contract_digest": "c" * 64,
                    "capabilities": [
                        "state",
                        "events",
                        "commands",
                        "approval",
                        "management",
                    ],
                    "channels": [],
                }
            ),
        )
        self._connection = connection
        self._wants_connection = False
        if self.syncs:
            session = async_get_sessions(hass).get(self.entry_id)
            assert session is not None
            for sync in ("full_begin", "full_end"):
                ws_report_state(
                    hass,
                    connection,  # type: ignore[arg-type]
                    {
                        "id": 2,
                        "session": session.token,
                        "sync": sync,
                        "observations": [],
                    },
                )

    def disconnect(self) -> None:
        self._said = None
        connection, self._connection = self._connection, None
        if connection is None:
            return
        for end in list(connection.subscriptions.values()):
            end()

    def restart(self, build: Build, *, away: float = 15) -> None:
        """The app goes, and comes back on ``build`` after ``away`` seconds."""
        self._life += 1
        life = self._life
        self.disconnect()
        self._measured = False
        self.build = build
        self._refused = None
        self._slot = {"running": False, "component": "", "message": ""}

        @callback
        def back() -> None:
            if life == self._life:
                self.connect()

        def measured() -> None:
            self._measured = self._measured or life == self._life

        self.world.later(away, back)
        self.world.later(away + self.measures_after, measured)

    def may_still_install(self) -> Build | None:
        """The newest build it was sent, which Android may yet have installed."""
        return max(
            (
                sent.build
                for sent in self.sent
                if sent.fate is not Fate.REFUSED and sent.build > self.build
            ),
            default=None,
        )

    def still_holds(self, build: Build) -> bool:
        """Known gap: one it runs stays held under a newer one it never answered.

        Only the newest build sent is compared with the one that runs, so the
        report of an earlier one that was still open then goes with the newer.
        """
        return any(sent.build == build for sent in self.sent) and any(
            sent.build in self.unproven and sent.build > build and sent.repair_stood
            for sent in self.sent
        )

    def lose_power(self) -> None:
        self._life += 1
        self._wants_connection = False
        self.disconnect()

    def forget_connection(self) -> None:
        """Home Assistant went away: its socket is gone, the app runs on."""
        self._wants_connection = self._wants_connection or self.online
        self._connection = None
        self._said = self._last_said = None

    def come_back(self, seconds: float) -> None:
        """Reconnect once Home Assistant is up again, if the app is running."""
        if self._wants_connection:
            life = self._life
            self.world.call(
                lambda: self.world.later(
                    seconds, lambda: self.connect() if life == self._life else None
                )
            )

    # The room it has for an update.

    def says_too_little_room_for(self, build: Build) -> bool:
        """Whether its latest report leaves too little, and has been read."""
        return self._too_little(self._said, build)

    def waits_for_room_for(self, build: Build) -> bool:
        """The same of the last report that said anything: silence is not room."""
        return self._too_little(self._last_said, build)

    def _too_little(self, said: tuple[float, int] | None, build: Build) -> bool:
        return said is not None and said[1] < build.size and said[0] < self.world.now

    def _reports_storage(self) -> dict[str, Any]:
        if not self._measured:
            self._said = None
            return {}
        limit = self.room.value
        if limit is None:
            self._said = None
        elif self._said is None or self._said[1] != limit:
            # Home Assistant acts on what it read a moment before.
            self._said = self._last_said = self.world.now + 0.5, limit
        return {
            "storage_usage": {
                "measured_at_ms": 1_000 + int(self.world.now * 1000),
                "max_app_update_bytes": limit,
                "categories": {"apk": self.build.size},
            }
        }

    # What the panel answers.

    def receive(self, connection: _Connection, message: dict[str, Any]) -> None:
        event = message.get("event") or {}
        if event.get("kind") != "manage" or connection is not self._connection:
            return
        self.world.later(0.05, lambda: self._handle(connection, event))

    def _handle(self, connection: _Connection, event: dict[str, Any]) -> None:
        if connection is not self._connection:
            return
        answer = self._answer(event["op"], event.get("args", {}))
        if answer is None or connection is not self._connection:
            return
        outcome, code, result = answer
        self._ids += 1
        message: dict[str, Any] = {
            "id": self._ids + 1,
            "session": event["session"],
            "command_id": event["command_id"],
            "outcome": outcome,
        }
        if code is not None:
            message["code"] = code
        if result is not None:
            message["result"] = result
        ws_command_result(self.world.hass, connection, message)  # type: ignore[arg-type]

    def health_line(self) -> str:
        return (
            f"ha-paneld {self.build.version} panel={self.entry_id}"
            f" build={self.build.code} cfg=1a2b3c4d did={self.did}"
            f" identity=install vc={self.build.code} proto=5-5 pkg={PACKAGE_ID}\n"
        )

    def _answer(
        self, op: str, args: dict[str, Any]
    ) -> tuple[str, str | None, Any] | None:
        status = {
            **_STATUS,
            "install_capability": "api",
            # Every current app says whether its WebView step is finished.
            "webview": {
                "schema": 1,
                "supported": True,
                "eligible": self.webview_unfinished,
                "reason": "eligible" if self.webview_unfinished else "current",
                "candidate": {"sha256": "c" * 64},
                "transaction": {
                    "state": "deferred" if self.webview_unfinished else "installed",
                    "request_id": "request",
                    "reason": None,
                },
            },
            "home_ui": {
                "state": "ready" if self.home_ready else "not_ready",
                "reason": "dashboard" if self.home_ready else "starting",
                "evidence": "foreground",
            },
        }
        if op in ("snapshot", "health"):
            self.told.setdefault(self.build, self.world.now)
        if op == "snapshot":
            status |= self._reports_storage()
            self.shows_its_build()
            return (
                "applied",
                None,
                {"health": self.health_line(), "status": json.dumps(status)},
            )
        if op == "health":
            return "applied", None, self.health_line()
        if op == "status":
            # A delivery asks for its health, then this for its dashboard.
            if self.build in self.told:
                self.shows_its_build()
            return "applied", None, status
        if op == "install.status":
            # An answer only to the update that waits for it: one that a restart
            # of Home Assistant ended leaves its build to the owner, and so does
            # an earlier one that never answered.
            if self.world.shows_running(self) and not self.sent_again:
                self.unproven.discard(self._refused)
            return "applied", None, dict(self._slot)
        if op == "install.apk.discard":
            return "applied", None, {"ok": True}
        if op == "install.apk":
            return self._stage(args)
        if op == "install.apk.commit":
            return self._commit()
        return "refused", "unknown_command", None

    def shows_its_build(self) -> None:
        # Android never goes back to a lower build, so an older one is moot too.
        # A build that never shows its dashboard is not one that works.
        if self.home_ready:
            self.unproven = {build for build in self.unproven if build > self.build}
        for sent in self.sent:
            # One it refused reached it some other way, and owes nothing.
            if (
                sent.build == self.build
                and sent.fate is not Fate.REFUSED
                and not sent.shown
            ):
                sent.shown = self.setup_due = True
        self.awaited = {build for build in self.awaited if build > self.build}
        if any(s.build == self.build and s.at > self._cleared_at for s in self.sent):
            self.awaited.clear()

    def cleared(self) -> None:
        """The owner cleared the error of every update it was sent."""
        self.awaited |= self.unproven
        self.unproven.clear()
        self._cleared_at = self.world.now

    def _stage(self, args: dict[str, Any]) -> tuple[str, str | None, Any]:
        build = self.world.builds[args["blob"]["sha256"]]
        by_owner = self.entry_id in self.world.owner_installs
        if self.says_too_little_room_for(build) or (
            not by_owner and self.waits_for_room_for(build)
        ):
            self.world.broken.append(
                f"{build.version} was sent to {self.name}, which had no room for it"
            )
        full = self.room.value is not None and self.room.value < build.size
        if full or self.fate is Fate.REFUSED_STAGE:
            self.fate = Fate.INSTALLS
            return "refused", "refused", {"error": "insufficient-storage"}
        self._staged = build
        return (
            "applied",
            None,
            {
                "ok": True,
                "token": "tok-1",
                "package": PACKAGE_ID,
                "version": build.version,
                "signer": _RELEASE_SIGNER_CERTIFICATE_SHA256,
            },
        )

    def _commit(self) -> tuple[str, str | None, Any] | None:
        build, self._staged = self._staged, None
        fate, self.fate = self.fate, Fate.INSTALLS
        assert build is not None, "asked to install a build it was never sent"
        if fate is Fate.NOT_STARTED:
            return "refused", "refused", {"status": "stale-or-missing"}
        self._refused = None
        self.world.record_sent(self, build, fate)
        # The app names each install, and names it again in what became of it.
        attempt = {"attempt_id": str(UUID(int=len(self.sent)))}
        started = "applied", None, {"status": "started", **attempt}
        life = self._life

        def later(seconds: float, action: Any) -> None:
            self.world.later(seconds, lambda: action() if life == self._life else None)

        self._slot = {
            "running": True,
            "component": "APK",
            "message": "installing",
            **attempt,
        }
        old = self.build
        if fate in (Fate.INSTALLS, Fate.INSTALLS_UNANSWERED):
            later(10, lambda: self.restart(build))
            return started if fate is Fate.INSTALLS else None
        if fate is Fate.BLANK_HOME:
            self.home_ready = False
            later(10, lambda: self.restart(build))
        elif fate is Fate.COMES_BACK_OLD:
            later(10, lambda: self.restart(old))
        elif fate is Fate.STAYS_AWAY:
            later(10, self.lose_power)
        elif fate is Fate.SILENT:
            self._slot = {"running": False, "component": "", "message": ""}
            return None
        else:

            def report() -> None:
                refused = fate is Fate.REFUSED
                self._refused = build if refused else None
                self._slot = {
                    "running": False,
                    "component": "APK",
                    **attempt,
                    "message": "install failed: storage full"
                    if refused
                    else "install outcome unknown: no reply from the installer",
                    "presentation": {
                        "code": "install-retryable-failure",
                        "params": {
                            "component": "apk",
                            "install_reason": "no_space"
                            if refused
                            else "unknown_reply",
                        },
                    },
                }

            later(10, report)
        return started


@dataclass
class World:
    """The installation and its panels, and what its owner can do and see."""

    config_dir: Path
    names: tuple[str, ...] = ("Attic", "Porch")
    automatic: bool = False
    home: VirtualHome = field(init=False)
    panels: list[FakePanel] = field(init=False)
    releases: list[Build] = field(default_factory=list)
    builds: dict[str, Build] = field(default_factory=dict)
    # The panel of each install or Try again the owner started and that still
    # runs: twice when the owner pressed both.
    owner_installs: list[str] = field(default_factory=list)
    # Panels whose update was already running when automatic updates went off.
    finishing: set[str] = field(default_factory=set)
    # Panels whose update Repair the owner pressed Try again on, while it runs.
    retrying: set[str] = field(default_factory=set)
    # Every rule an install or a setup pass broke, in words.
    broken: list[str] = field(default_factory=list)
    # How long Home Assistant takes to download a build.
    download_takes: float = 2
    _stack: ExitStack[Any] = field(default_factory=ExitStack)
    # What the panels do next, by the simulated time it is due.
    _planned: dict[int, tuple[float, Callable[[], None]]] = field(default_factory=dict)
    _planned_ids: int = 0

    def __post_init__(self) -> None:
        self.home = VirtualHome(self.config_dir, self._setup)
        self.panels = [
            FakePanel(self, index, name) for index, name in enumerate(self.names)
        ]

    @property
    def hass(self) -> HomeAssistant:
        return self.home.hass

    @property
    def now(self) -> float:
        return self.home.clock.now

    def __enter__(self) -> World:
        # How long a panel's own address, asked without its session, takes to fail.
        self.address_takes = 0.0

        async def fail(*_args: Any, **_kwargs: Any) -> None:
            if self.address_takes:
                await asyncio.sleep(self.address_takes)
            raise CannotConnectError

        unreachable = AsyncMock(side_effect=fail)
        for target, name, value in (
            (update_policy, "INTEGRATION_VERSION", PAIRED.version),
            (update_policy, "PAIRED_APP", (PAIRED.version, PAIRED.code)),
            # Nothing but the session reaches a panel: its address never answers.
            (HaPaneldClient, "async_get_health", unreachable),
            (HaPaneldClient, "async_get_status", unreachable),
            (HaPaneldClient, "async_get_panel_install_status", unreachable),
            (
                feed_coordinator.StableReleaseCoordinator,
                "_async_update_data",
                self._release_reader(),
            ),
            (update_staging, "async_download_build", self._download),
            (
                update_staging.BuildDelivery,
                "_async_backup_panel",
                AsyncMock(return_value=None),
            ),
            (panel_update, "async_update_webview", self._webview),
            (panel_repairs, "async_update_webview", self._webview),
            (panel_repairs, "async_resolve_install_choice", self._resolve),
            (device_setup, "async_attempt", self._attempt_setup),
        ):
            self._stack.enter_context(patch.object(target, name, value))
        self._stack.enter_context(self.home)
        self.home.run(self._add_panels())
        self.home.pass_time(5)
        for panel in self.panels:
            self.call(panel.connect)
        self.home.pass_time(5)
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stack.close()

    # The parts of the outside world that are not the panel.

    def _release_reader(self) -> Any:
        world = self

        async def read(
            coordinator: feed_coordinator.StableReleaseCoordinator,
        ) -> ReleaseArtifact | None:
            coordinator._candidates = {
                (build.tag, PACKAGE_ID): build.artifact() for build in world.releases
            }
            return coordinator.artifact_for(PACKAGE_ID)

        return read

    async def _download(
        self, _hass: HomeAssistant, _session: Any, artifact: ReleaseArtifact
    ) -> bytes:
        await asyncio.sleep(self.download_takes)
        assert artifact.descriptor is not None
        build = Build(artifact.descriptor.version_code, artifact.version)
        apk = f"APK {build.code}".encode()
        self.builds[sha256(apk).hexdigest()] = build
        return apk

    async def _webview(
        self, _hass: HomeAssistant, entry_id: str, **_kwargs: Any
    ) -> str | None:
        await asyncio.sleep(1)
        panel = self.panel(entry_id)
        panel.webview_unfinished = panel.webview_reason is not None
        return panel.webview_reason

    async def _resolve(self, _hass: HomeAssistant, tag: str) -> ReleaseArtifact:
        for build in self.releases:
            if build.tag == tag:
                return build.artifact()
        raise ReleaseResolutionError

    async def _attempt_setup(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator: Any,
        *,
        refresh: bool = False,
        **_: Any,
    ) -> dict[str, Any] | None:
        if refresh:
            await coordinator.async_refresh()
        health: PanelHealth | None = (
            coordinator.data.health if coordinator.data is not None else None
        )
        panel = self.panel(entry.entry_id)
        if (
            self.issue(self.update_issue_id(panel)) is not None
            and panel.entry_id not in self.retrying
        ):
            self.broken.append(f"{panel.name} was set up under its update Repair")
        if not panel.may_set_up:
            self.broken.append(f"{panel.name} was set up and nobody asked for it")
        if (
            health is None
            or not panel.online
            or await async_setup_update_pending(hass, entry.entry_id, health)
        ):
            return None
        if not panel.setup_ready:
            return None
        panel.setup_due = False
        return {
            "did": panel.did,
            "package": PACKAGE_ID,
            "version_code": 1,
            "root": False,
        }

    # Home Assistant's life.

    async def _setup(self, hass: HomeAssistant) -> None:
        MockUser(id=USER_ID, name="Panel").add_to_hass(hass)
        assert await async_setup_component(hass, "homeassistant", {})
        assert await async_setup_component(hass, "repairs", {})
        hass.bus.async_listen(
            ir.EVENT_REPAIRS_ISSUE_REGISTRY_UPDATED, self._repair_changed
        )
        hass.bus.async_listen(EVENT_STATE_CHANGED, self._state_changed)
        assert await async_setup_component(hass, DOMAIN, {})

    @callback
    def _repair_changed(self, event: Event[Any]) -> None:
        """A failed update leaves its setup pass to the owner."""
        for panel in self.panels:
            if event.data["issue_id"] == self.update_issue_id(panel) and (
                event.data["action"] != "remove"
            ):
                panel.may_set_up = False

    @callback
    def _state_changed(self, event: Event[Any]) -> None:
        """An update that does not fit is not begun: no backup and no download."""
        new, old = event.data["new_state"], event.data["old_state"]
        if new is None or not new.attributes.get("in_progress"):
            return
        if old is not None and old.attributes.get("in_progress"):
            return
        for panel in self.present():
            if new.entity_id == self.entity_id(
                panel
            ) and panel.says_too_little_room_for(PAIRED):
                self.broken.append(f"{panel.name} has no room and began an update")

    async def _add_panels(self) -> None:
        for panel in self.panels:
            entry = MockConfigEntry(
                domain=DOMAIN,
                entry_id=panel.entry_id,
                title=panel.name,
                unique_id=panel.did,
                source=SOURCE_USER,
                version=1,
                minor_version=4,
                data={
                    CONF_ADDRESS: panel.address,
                    CONF_TRANSPORT_USER_ID: USER_ID,
                    CONF_INSTALL_IDENTITY: True,
                    CONF_SESSION_WRITES: True,
                    CONF_DEVICE_SETUP: DEVICE_SETUP_ADOPT,
                },
            )
            await self.hass.config_entries.async_add(entry)
        updates = async_get_panel_updates(self.hass)
        assert updates is not None
        await updates.async_set_enabled(self.automatic)

    def later(self, seconds: float, action: Callable[[], None]) -> None:
        """Do something at the panel's end after a while.

        The panels have a life of their own: what one has planned still happens
        when Home Assistant restarts meanwhile.
        """
        self._planned_ids += 1
        self._planned[self._planned_ids] = (self.now + seconds, action)
        self._arm(self._planned_ids)

    def _arm(self, planned: int) -> None:
        due, _ = self._planned[planned]

        def happen() -> None:
            _, action = self._planned.pop(planned)
            action()

        asyncio.get_event_loop().call_later(max(0, due - self.now), happen)

    def go_down(self, *, clean: bool, seconds: float) -> None:
        """Home Assistant restarts, cleanly or not, and is away for a while."""
        if clean:
            self.home.stop()
        else:
            self.home.cut_power()
        for panel in self.panels:
            panel.forget_connection()
            panel.may_set_up = False
        self.owner_installs.clear()
        self.retrying.clear()
        self.finishing.clear()
        self.home.clock.now += seconds
        self.home.start()
        for planned in sorted(self._planned):
            self.call(partial(self._arm, planned))
        for panel in self.panels:
            panel.come_back(2)

    def settle(self, done: Callable[[], bool]) -> None:
        """Give what must happen by itself time to happen, and time to go wrong."""
        for _ in range(25):
            self.home.pass_time(60)
            if done():
                break

    def call(self, action: Any) -> None:
        """Run a synchronous step on the event loop."""

        async def step() -> None:
            action()

        self.home.run(step())

    def panel(self, entry_id: str) -> FakePanel:
        return next(panel for panel in self.panels if panel.entry_id == entry_id)

    def present(self) -> list[FakePanel]:
        return [panel for panel in self.panels if panel.present]

    def record_sent(self, panel: FakePanel, build: Build, fate: Fate) -> None:
        """A panel was asked to install a build: hold it to the rules for that."""
        by_owner = panel.entry_id in self.owner_installs
        if not by_owner:
            what = f"{build.version} was sent to {panel.name} automatically"
            if not self.automatic and panel.entry_id not in self.finishing:
                self.broken.append(f"{what} while that is off")
            self.finishing.discard(panel.entry_id)
            if others := [
                other.name
                for other in self.present()
                if other is not panel
                and other.entry_id not in self.owner_installs
                and self.shows_running(other)
            ]:
                self.broken.append(f"{what} while {others} still updated")
            if build != PAIRED:
                self.broken.append(f"{what}, which is not the declared build")
            # Not one it came back on after it had been picked.
            if (heard := panel.told.get(build)) and heard < self.now - PICK_TO_SEND:
                self.broken.append(f"{what}, which had said it runs that already")
            if holders := [
                other.name
                for other in self.present()
                if build in other.unproven
                # Not one the owner sent after this panel had been picked.
                and any(
                    sent.build == build and sent.at < self.now - PICK_TO_SEND
                    for sent in other.sent
                )
            ]:
                self.broken.append(f"{what} while {holders} had not shown it runs")
            if self.issue(self.update_issue_id(panel)) is not None:
                self.broken.append(f"{what} while its Repair stood")
        setup_asked = self.issue(self.setup_issue_id(panel)) is not None
        repair_stood = self.issue(self.update_issue_id(panel)) is not None
        panel.sent.append(Sent(build, self.now, fate, setup_asked, repair_stood))
        panel.sent_again = build in panel.unproven
        panel.unproven.add(build)
        panel.may_set_up = True

    # What happens to the installation.

    def offer(self, build: Build) -> None:
        """A release is published, and Home Assistant's next look finds it."""
        if build not in self.releases:
            self.releases.append(build)
        self.home.run(
            feed_coordinator.async_get_stable_release_coordinator(
                self.hass
            ).async_refresh()
        )
        self.home.pass_time(1)

    def set_automatic(self, on: bool) -> None:
        updates = async_get_panel_updates(self.hass)
        assert updates is not None
        self.finishing = {
            panel.entry_id
            for panel in self.present()
            if not on and not self.idle(panel)
        }
        self.automatic = on
        self.home.run(updates.async_set_enabled(on))
        self.home.pass_time(1)

    def reload(self, panel: FakePanel) -> None:
        """The panel's entry is reloaded; its app reconnects by itself."""
        # Panel Assistant closes the session as the entry unloads.
        panel.forget_connection()
        if self.idle(panel):
            panel.may_set_up = False
        self.home.run(self.hass.config_entries.async_reload(panel.entry_id))
        panel.come_back(2)
        self.home.pass_time(5)

    def remove(self, panel: FakePanel) -> None:
        panel.present = False
        panel.unproven.clear()
        panel.lose_power()
        self.home.run(self.hass.config_entries.async_remove(panel.entry_id))
        self.home.pass_time(1)

    def occupy(self, panel: FakePanel, seconds: float) -> None:
        """Something other than an update works on the panel, such as a restore."""

        def begin() -> None:
            if claim_panel_operation(self.hass, panel.entry_id):
                self.hass.loop.call_later(
                    seconds, release_panel_operation, self.hass, panel.entry_id
                )

        self.call(begin)
        self.home.pass_time(1)

    def start(self, work: Coroutine[Any, Any, Any]) -> None:
        """Begin what an owner does not wait for."""
        self.call(lambda: self.hass.async_create_task(work))

    # What the owner can do.

    def entity_id(self, panel: FakePanel) -> str:
        entity_id = er.async_get(self.hass).async_get_entity_id(
            "update", DOMAIN, update_unique_id(panel.entry_id)
        )
        assert entity_id is not None
        return entity_id

    async def install(self, panel: FakePanel) -> str | None:
        """Press Install on the panel's update; what it was refused with, if it was."""
        self.owner_installs.append(panel.entry_id)
        panel.may_set_up = True
        # Nothing is wrong with a panel that is only full, so nothing to repair.
        well = self.idle(panel) and not self.issue(self.update_issue_id(panel))
        full = well and panel.says_too_little_room_for(max(self.releases))
        try:
            await self.hass.services.async_call(
                "update",
                "install",
                {"entity_id": self.entity_id(panel)},
                blocking=True,
            )
        except HomeAssistantError as err:
            if full and self.issue(self.update_issue_id(panel)):
                self.broken.append(f"{panel.name} has no room and got a Repair")
            return str(err) or type(err).__name__
        finally:
            self._owner_done(panel)
        return None

    async def skip(self, panel: FakePanel) -> None:
        """Press Skip, which Core allows only while automatic updates are off."""
        await self.hass.services.async_call(
            "update", "skip", {"entity_id": self.entity_id(panel)}, blocking=True
        )

    def _owner_done(self, panel: FakePanel) -> None:
        # A restart of Home Assistant has already ended them all.
        if panel.entry_id in self.owner_installs:
            self.owner_installs.remove(panel.entry_id)

    def _repairs(self) -> Any:
        manager = repairs_flow_manager(self.hass)
        assert manager is not None
        return manager

    async def open_repair(self, issue_id: str) -> dict[str, Any]:
        # Core 2026.8 reads the issue from the data, later ones from the context.
        issue = {"issue_id": issue_id}
        return await self._repairs().async_init(DOMAIN, context=issue, data=issue)

    async def step_repair(
        self, flow: dict[str, Any], choice: dict[str, Any]
    ) -> dict[str, Any]:
        return await self._repairs().async_configure(flow["flow_id"], choice)

    def try_again(self, panel: FakePanel) -> None:
        """Open the update Repair and press Try again, waiting for its end."""

        async def press() -> None:
            self.owner_installs.append(panel.entry_id)
            self.retrying.add(panel.entry_id)
            panel.may_set_up = True
            try:
                flow = await self.open_repair(self.update_issue_id(panel))
                if flow["type"] != "menu":
                    return
                manager = self._repairs()
                shown = await self.step_repair(flow, {"next_step_id": "retry"})
                while shown["type"] in ("progress", "progress_done"):
                    await asyncio.sleep(1)
                    shown = await manager.async_configure(flow["flow_id"])
                if shown["type"] in ("menu", "form"):
                    manager.async_abort(flow["flow_id"])
            finally:
                self._owner_done(panel)
                self.retrying.discard(panel.entry_id)

        self.home.run(press())
        self.home.pass_time(1)

    def clear_error(self, panel: FakePanel) -> None:
        async def clear() -> None:
            flow = await self.open_repair(self.update_issue_id(panel))
            if flow["type"] != "menu":
                return
            await self.step_repair(flow, {"next_step_id": "clear_error"})
            done = await self.step_repair(flow, {})
            assert done["type"] == "create_entry", done
            panel.cleared()

        self.home.run(clear())
        self.home.pass_time(1)

    def finish_setup(self, panel: FakePanel) -> None:
        """Open the Finish setting up Repair and confirm it."""

        async def finish() -> None:
            panel.may_set_up = True
            flow = await self.open_repair(self.setup_issue_id(panel))
            assert flow["type"] == "menu", flow
            shown = await self.step_repair(flow, {"next_step_id": "confirm_setup"})
            if shown["type"] == "form":
                shown = await self.step_repair(flow, {})
            if shown["type"] == "form":
                self._repairs().async_abort(flow["flow_id"])

        self.home.run(finish())
        self.home.pass_time(1)

    def owes_setup(self, panel: FakePanel) -> bool:
        entry = self.hass.config_entries.async_get_entry(panel.entry_id)
        return entry is not None and CONF_DEVICE_SETUP_OWED in entry.data

    def ignore(self, panel: FakePanel, on: bool = True) -> None:
        self.call(
            lambda: ir.async_ignore_issue(
                self.hass, DOMAIN, self.update_issue_id(panel), on
            )
        )
        # Home Assistant itself writes the choice only once no Repair has changed
        # for ten seconds, and a power cut before that forgets it: write it now.
        issues = ir.async_get(self.hass)
        self.home.run(issues._store.async_save(issues._data_to_save()))

    # What the owner sees.

    def update_repair(self, panel: FakePanel) -> ir.IssueEntry | None:
        """The panel's update Repair as listed, or None when none is shown."""
        issue_id = self.update_issue_id(panel)
        return self.issue(issue_id) if self.shown(issue_id) else None

    def shown(self, issue_id: str) -> bool:
        issue = self.issue(issue_id)
        return issue is not None and issue.dismissed_version is None

    def offers(self, panel: FakePanel) -> bool:
        """Whether the panel's update has a build to install, and is not at it."""
        if not panel.present:
            return False
        state = self.hass.states.get(self.entity_id(panel))
        return (
            state is not None
            and state.state == "on"
            and not state.attributes.get("in_progress")
        )

    def idle(self, panel: FakePanel) -> bool:
        """Whether nothing works on this panel's update."""
        return not self.shows_running(panel) and not panel_operation_active(
            self.hass, panel.entry_id
        )

    def update_issue_id(self, panel: FakePanel) -> str:
        return panel_failure_issue_id(f"update:{panel.entry_id}")

    def setup_issue_id(self, panel: FakePanel) -> str:
        return device_setup.device_setup_issue_id(panel.entry_id)

    def issue(self, issue_id: str) -> ir.IssueEntry | None:
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, issue_id)
        return issue if issue is not None and issue.active else None

    def shows_running(self, panel: FakePanel) -> bool:
        state = self.hass.states.get(self.entity_id(panel))
        return state is not None and bool(state.attributes.get("in_progress"))

    @contextmanager
    def _only_looking(self) -> Iterator[Any]:
        """Automatic updates, asked what they would do without moving them on.

        Each look notes which panels wait for room, as a pass does.
        """
        updates = async_get_panel_updates(self.hass)
        assert updates is not None
        entities = list(updates._entities.values())
        waits = [entity._waits_for_space for entity in entities]
        yield updates
        for entity, waited in zip(entities, waits, strict=True):
            entity._waits_for_space = waited

    def stopped_by(self) -> list[str]:
        with self._only_looking() as updates:
            return self.home.run(updates.async_stopped_by())

    def holds(self) -> list[str]:
        """The builds held back anywhere, whether automatic updates are on or not."""
        updates = async_get_panel_updates(self.hass)
        assert updates is not None
        found = self.home.run(updates._async_unproven_holders())
        return [build.version for build in found]

    def waits_for_the_declared_build(self, panel: FakePanel) -> bool:
        """Whether automatic updates would install it now, if nothing held it."""
        with self._only_looking() as updates:
            # The product's own list: it knows of a try that failed just now.
            return panel.entry_id in {entry_id for _, entry_id, *_ in updates._due()}
