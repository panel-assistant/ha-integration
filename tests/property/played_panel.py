"""The outside world of a Panel Assistant of any version: panels, releases, an owner.

It speaks only the wire. A panel opens its session through Home Assistant's own
WebSocket connection and answers HTTP at its address; the app's releases are
served at the site's address, signed with a key made for the run; the owner uses
the same WebSocket commands as the browser. Nothing here is imported from
``custom_components``, so a released version can run against it in a process of
its own (``old_home_generator.py``) and today's version in a test.

What a panel says of itself is what each released app says: ``apps/<version>.json``
under the fixtures is the hello and the channel list from that app's own contract
fixture, with the released version name and number in place of the fixture's.
"""

from __future__ import annotations

import asyncio
import json
import logging
import zlib
from base64 import b64decode
from collections.abc import Callable, Iterable
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Any, Self
from unittest.mock import AsyncMock, MagicMock, patch
from zipfile import ZipFile, ZipInfo

import aiohttp
from aiohttp.streams import StreamReader
from aiohttp.test_utils import make_mocked_request
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from haffmpeg.tools import FFVersion
from homeassistant import config_entries
from homeassistant.auth.models import RefreshToken
from homeassistant.components.repairs import repairs_flow_manager
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.json import json_dumps
from homeassistant.setup import async_setup_component
from multidict import CIMultiDict
from pytest_homeassistant_custom_component.common import MockUser
from yarl import URL

from .virtual_home import VirtualHome

DOMAIN = "panel_assistant"
FIXTURES = Path(__file__).parent.parent / "fixtures"
HOMES = FIXTURES / "released_homes"
PANEL_USER = "panel-user"
OWNER_USER = "owner-user"
PACKAGE = "io.panelassistant.android"
SIGNER = "ac6193307fb0b70113aae205d7549406f96e063bc5491b67b1d5694a34b0e339"
#: In a kept home, where 1.1 has a panel's own private key; a test puts in a new one.
KEY_PLACEHOLDER = "a new key for each test"
ENTRIES = ".storage/core.config_entries"
RELEASE_LIST = "https://panel-assistant.io/releases/v1.json"
_LOGGER = logging.getLogger(__name__)
_STATUS = json.loads((FIXTURES / "status.json").read_text())
_REPORTED = {
    said["channel"]: said
    for said in json.loads((FIXTURES / "panel_report_state.json").read_text())[
        "observations"
    ]
}
_VALUES: dict[str, Any] = {
    "binary_sensor": False,
    "camera": False,
    "light": {"on": True, "brightness": 90},
    "media_player": {"state": "idle", "volume": 0.4, "muted": False},
    "switch": True,
    "text": "/",
}
#: The app says so since 1.1.
_SETUP_DONE = {
    "device_setup": {
        "admin_active": True,
        "admin_required": True,
        "vendor_setup_required": False,
    }
}

#: What a kept home's files are: their path, and their bytes.
type Disk = dict[str, bytes]


def zipped(members: dict[str, str]) -> bytes:
    """An archive that is the same, byte for byte, each time it is made."""
    packed = BytesIO()
    with ZipFile(packed, "w") as archive:
        for name, text in members.items():
            archive.writestr(ZipInfo(name), text)
    return packed.getvalue()


def as_text(disk: Disk) -> dict[str, dict[str, Any]]:
    """A home's files as text that can be read and reviewed, archives included."""
    kept: dict[str, dict[str, Any]] = {}
    for path, content in disk.items():
        if path.endswith(".zip"):
            with ZipFile(BytesIO(content)) as archive:
                members = {n: archive.read(n).decode() for n in archive.namelist()}
            kept[path] = {"zip": members}
        elif "/backups/objects/" in path:
            kept[path] = {"zlib": zlib.decompress(content).decode()}
        elif content.startswith(b"{"):
            kept[path] = {"json": json.loads(content)}
        else:
            kept[path] = {"text": content.decode()}
    return kept


def as_files(kept: dict[str, dict[str, Any]]) -> Disk:
    """The files again, as the released version wrote them."""
    write: dict[str, Callable[[Any], bytes]] = {
        "zip": zipped,
        "zlib": lambda text: zlib.compress(text.encode(), 6),
        "json": lambda document: json.dumps(document, indent=2).encode(),
        "text": str.encode,
    }
    return {
        path: write[kind](content)
        for path, as_kind in kept.items()
        for kind, content in as_kind.items()
    }


@dataclass(frozen=True)
class App:
    """One released app: what its hello says, and the channels it can describe."""

    version: str
    hello: dict[str, Any]
    channels: dict[str, dict[str, Any]]

    @classmethod
    def released(cls, version: str) -> App:
        said = json.loads((HOMES / "apps" / f"{version}.json").read_text())
        return cls(
            version, said["hello"], {item["channel"]: item for item in said["channels"]}
        )

    @property
    def code(self) -> int:
        code: int = self.hello["app"]["version_code"]
        return code

    @property
    def apk(self) -> bytes:
        return f"the app {self.version}, build {self.code}".encode()


class _Answer:
    """An HTTP answer with the few things a client of aiohttp reads from one."""

    def __init__(self, url: URL, status: int, body: bytes) -> None:
        self.url, self.status, self._body = url, status, body
        self.headers: CIMultiDict[str] = CIMultiDict()
        self.history = ()
        self.connection = None
        self.content = self
        self.content_length = len(body)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        pass

    async def iter_chunked(self, _size: int) -> Any:
        if self._body:
            yield self._body

    async def read(self) -> bytes:
        return self._body

    async def json(self, **_kwargs: Any) -> Any:
        return json.loads(self._body)

    def release(self) -> None:
        pass


class PlayedPanel:
    """A wall panel at its address: the app it runs, its session, its answers."""

    def __init__(
        self,
        home: PlayedHome,
        name: str,
        number: int,
        app: App,
        channels: Iterable[str] | None = None,
    ) -> None:
        self.home = home
        self.name = name
        self.address = f"192.0.2.{20 + number}"
        self.did = sha256(f"played panel {number}".encode()).hexdigest()
        self.app = app
        # None: everything the app knows of, except what it says it cannot serve.
        self.hardware = None if channels is None else frozenset(channels)
        self.powered = True
        self.backs_up = True
        self.backups = 0
        self.wake_words = [{"id": "okay_nabu", "wake_word": "Okay Nabu"}]
        self.asked: list[str] = []
        self.refusals: list[str] = []
        self.settings: dict[str, Any] = {}
        # What Panel Assistant answered when the session was opened.
        self.granted: dict[str, Any] = {}
        self.entry_id: str | None = None
        self._connection: ActiveConnection | None = None
        self._session: str | None = None
        self._ids = 0
        self._staged: App | None = None
        self._install = {"running": False, "component": "", "message": ""}

    # Its session with Home Assistant.

    @property
    def connected(self) -> bool:
        return self._session is not None

    def described(self) -> list[dict[str, Any]]:
        cannot = self.app.hello["unsupported"]
        return [
            channel
            for name, channel in self.app.channels.items()
            if (name not in cannot if self.hardware is None else name in self.hardware)
        ]

    def connect(self) -> None:
        """Open the app's session; one that is refused is tried again, as it does."""
        if not self.powered or self._connection is not None:
            return
        hass = self.home.hass
        connection = self._connection = self.home.connection(
            PANEL_USER, self._receive, self.address
        )
        self._ids = 0
        hello = {
            **self.app.hello,
            "did": self.did,
            "addresses": [self.address],
            "channels": self.described(),
        }

        def answered(message: dict[str, Any]) -> None:
            if message["success"]:
                self.granted = message["result"]
                self._session = self.granted["session"]
                self.entry_id = message["result"].get("entry_id", self.entry_id)
                self._report()
                return
            self.refusals.append(message["error"]["code"])
            self._connection = None
            hass.loop.call_later(30, self.connect)

        self._answered = {1: answered}
        self._send(connection, hello)

    def disconnect(self) -> None:
        connection, self._connection, self._session = self._connection, None, None
        if connection is not None:
            connection.async_handle_close()

    def forget_connection(self) -> None:
        """Home Assistant went away and took the socket with it."""
        self._connection = self._session = None

    def restart(self, app: App, away: float = 15) -> None:
        self.disconnect()
        self.app = app
        self.powered = False

        def back() -> None:
            self.powered = True
            self.connect()

        self.home.hass.loop.call_later(away, back)

    def _send(self, connection: ActiveConnection, message: dict[str, Any]) -> int:
        self._ids += 1
        connection.async_handle(json.loads(json.dumps({"id": self._ids, **message})))
        return self._ids

    def say(self, message: dict[str, Any]) -> None:
        if self._connection is not None and self._session is not None:
            self._send(self._connection, {**message, "session": self._session})

    def _report(self) -> None:
        self.say(
            {"type": f"{DOMAIN}/report_state", "sync": "full_begin", "observations": []}
        )
        self.say(
            {
                "type": f"{DOMAIN}/report_state",
                "sync": "full_end",
                "observations": [
                    self._observation(channel)
                    for channel in self.described()
                    if channel["platform"] not in ("button", "event")
                ],
            }
        )
        self.say_voice()

    def say_voice(self) -> None:
        self.say(
            {
                "type": f"{DOMAIN}/voice_configuration",
                "enabled": True,
                "wake_words": self.wake_words,
                "active": [self.wake_words[0]["id"]],
            }
        )

    def _observation(self, channel: dict[str, Any]) -> dict[str, Any]:
        name, platform = channel["channel"], channel["platform"]
        said = _REPORTED.get(name, {"state": "unavailable"})
        if said["state"] == "known" and (
            platform != "select" or said["value"] in channel["options"]
        ):
            return said
        if platform == "select":
            value = channel["options"][0]
        elif platform == "number":
            value = channel.get("min", 0)
        elif platform == "sensor":
            if "unit" not in channel and "state_class" not in channel:
                return {"channel": name, "state": "unavailable"}
            value = 21
        else:
            value = _VALUES[platform]
        return {"channel": name, "state": "known", "value": value}

    def _receive(self, message: dict[str, Any]) -> None:
        if message["type"] == "result":
            if (then := self._answered.pop(message["id"], None)) is not None:
                then(message)
            elif not message["success"]:
                self.refusals.append(message["error"]["code"])
            return
        event = message.get("event") or {}
        kind = event.get("kind")
        if kind == "session_closed":
            self._connection = self._session = None
            self.home.hass.loop.call_later(5, self.connect)
        elif kind in ("manage", "command"):
            self.home.hass.loop.call_later(
                0.05, self._handle, self._connection, kind, event
            )

    def _handle(
        self, connection: ActiveConnection, kind: str, event: dict[str, Any]
    ) -> None:
        if connection is not self._connection:
            return
        result: Any = None
        code = None
        if kind == "manage":
            self.asked.append(event["op"])
            if event["op"] in ("backup", "backup.automatic") and self.backs_up:
                self.home.hass.async_create_task(self._send_backup(event))
                return
            code, result = self._manage(event["op"], event)
        self._answer(event["command_id"], code, result)

    async def _send_backup(self, event: dict[str, Any]) -> None:
        """Upload the backup to the address it was given, then name it."""
        token, packed = event["args"]["blob_token"], self.backup()
        path = f"/api/{DOMAIN}/blob/{token}"
        body = StreamReader(MagicMock(), limit=2**16)
        body.feed_data(packed)
        body.feed_eof()
        request = make_mocked_request(
            "PUT", path, {"Content-Length": str(len(packed))}, payload=body
        )
        request["hass_user"] = self.home.hass.auth._store._users[PANEL_USER]
        request["ha_authenticated"] = True
        request["hass_refresh_token_id"] = PANEL_USER
        route = await self.home.hass.http.app.router.resolve(request)
        request._match_info = route
        answer = await route.handler(request)
        assert answer.status < 300, answer
        blob = {
            "url": path,
            "size": len(packed),
            "sha256": sha256(packed).hexdigest(),
            "content_type": "application/zip",
        }
        self._answer(event["command_id"], None, {"blob": blob})

    def _answer(self, command_id: str, code: str | None, result: Any) -> None:
        answer: dict[str, Any] = {
            "type": f"{DOMAIN}/command_result",
            "command_id": command_id,
            "outcome": "applied" if code is None else "refused",
        }
        if code is not None:
            answer["code"] = code
        if result is not None:
            answer["result"] = result
        self.say(answer)

    def _manage(self, op: str, event: dict[str, Any]) -> tuple[str | None, Any]:
        args = event.get("args") or {}
        if op == "snapshot":
            return None, {
                "health": self.health(),
                "status": json.dumps(self.status()),
            }
        if op == "health":
            return None, self.health()
        if op == "status":
            return None, self.status()
        if op == "settings":
            self.settings.update(event["settings"])
            return None, {}
        if op == "ha_area.refresh":
            return None, {}
        if op == "voice.wake_words.set" and "model" in args:
            word = {
                "id": args["name"],
                "wake_word": json.loads(args["manifest"])["wake_word"],
                "sha256": sha256(b64decode(args["model"])).hexdigest(),
            }
            self._has_wake_word(word)
            return None, word
        if op == "voice.wake_words.import":
            word = {
                "id": args["name"],
                "wake_word": json.loads(args["manifest"])["wake_word"],
                "sha256": args["blob"]["sha256"],
            }
            self._has_wake_word(word)
            return None, word
        if op == "config.values":
            values: dict[str, Any] = {"settings": {}}
            if "gesture" in self.app.channels:
                values["gesture_actions"] = ["back", "reload", "screen_off", "wake"]
            return None, values
        if op == "shared_settings.apply":
            return None, {"id": args["id"], "revision": args["revision"]}
        if op == "install.status":
            return None, dict(self._install)
        if op == "install.apk":
            staged = self.home.releases.by_sha256(args["blob"]["sha256"])
            if staged is None:
                return "refused", {"error": "blob-mismatch"}
            return None, self._stage(staged)
        if op == "install.apk.commit":
            return None, self._commit()
        if op == "install.apk.discard":
            return None, {"ok": True}
        return "unknown_command", None

    def _has_wake_word(self, word: dict[str, Any]) -> None:
        others = [other for other in self.wake_words if other["id"] != word["id"]]
        self.wake_words = [*others, word]
        self.home.hass.loop.call_soon(self.say_voice)

    # What it is asked to install.

    def _stage(self, app: App) -> dict[str, Any]:
        self._staged = app
        return {
            "ok": True,
            "token": "staged-1",
            "package": PACKAGE,
            "version": app.version,
            "signer": SIGNER,
        }

    def _commit(self) -> dict[str, Any]:
        app, self._staged = self._staged, None
        assert app is not None
        # The app names the attempt since 1.1.
        attempt = (
            {"attempt_id": "00000000-0000-0000-0000-000000000001"}
            if self.app.version.startswith("1.1")
            else {}
        )
        self._install = {
            "running": True,
            "component": "APK",
            "message": "installing",
            **attempt,
        }

        def installed() -> None:
            self._install = {"running": False, "component": "", "message": ""}
            self.restart(app)

        self.home.hass.loop.call_later(10, installed)
        return {"status": "started", **attempt}

    # What it answers at its address.

    def health(self) -> str:
        return (
            f"ha-paneld {self.app.version} panel={self.name.lower()}"
            f" build={self.app.code} cfg=1a2b3c4d ha=normal ha_reason=unknown"
            f" ha_grace_ms=0 did={self.did} identity=install pkg={PACKAGE}"
            f" vc={self.app.code} proto=5-5 setup_complete=1 home_pending=0\n"
        )

    def status(self) -> dict[str, Any]:
        return {
            **_STATUS,
            "warnings": [],
            "install_capability": "api",
            **(_SETUP_DONE if self.app.version.startswith("1.1") else {}),
            "home_ui": {
                "state": "ready",
                "reason": "dashboard",
                "evidence": "foreground",
            },
            "webview": {
                "schema": 1,
                "supported": True,
                "eligible": False,
                "reason": "current",
                "candidate": {"sha256": "c" * 64},
                "transaction": {
                    "state": "installed",
                    "request_id": "request",
                    "reason": None,
                },
            },
        }

    def backup(self) -> bytes:
        """The app's settings backup: a manifest, and nothing private in it."""
        self.backups += 1
        manifest = {"schema": 1, "app": self.app.version, "panel": self.name}
        return zipped(
            {"manifest.json": json.dumps({**manifest, "number": self.backups})}
        )

    def answer(self, method: str, path: str, data: Any) -> tuple[int, bytes]:
        if (method, path) == ("POST", "/api/v1/backup"):
            return (200, self.backup()) if self.backs_up else (500, b"")
        if (method, path) == ("POST", "/api/v1/install/apk"):
            staged = self.home.releases.by_sha256(sha256(data).hexdigest())
            assert staged is not None, "it was sent an app nobody released"
            return 200, json.dumps(self._stage(staged)).encode()
        if (method, path) == ("POST", "/api/v1/install/apk/commit"):
            return 200, json.dumps(self._commit()).encode()
        known: dict[str, Any] = {
            "/api/v1/status": self.status(),
            "/api/v1/setup": {"complete": True, "needs_user": False},
            "/api/v1/install/status": self._install,
            "/api/v1/webview": self.status()["webview"],
            "/api/v1/config": {"ha_auth": {"configured": True}, "settings": {}},
        }
        if path == "/api/v1/health":
            return 200, self.health().encode()
        if method == "GET" and path in known:
            return 200, json.dumps(known[path]).encode()
        return 404, b""


class Releases:
    """The app releases on the site, signed as real ones are, by a key of the run."""

    def __init__(self) -> None:
        self._key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.published: list[App] = []
        # An app that cannot be downloaded: its details are there, its file is not.
        self.downloads = True
        # Longer than an owner waits: the download has begun and does not end.
        self.download_hangs = False

    @property
    def public_key(self) -> bytes:
        return self._key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )

    def by_sha256(self, digest: str) -> App | None:
        return next(
            (a for a in self.published if sha256(a.apk).hexdigest() == digest), None
        )

    def files(self) -> dict[str, bytes]:
        found: dict[str, bytes] = {}
        listed = []
        for app in self.published:
            tag = f"v{app.version}"
            root = f"https://github.com/panel-assistant/android/releases/download/{tag}"
            apk = f"panel-assistant-{tag}-manual-setup-required.apk.bin"
            digest = sha256(app.apk).hexdigest()
            descriptor = {
                "schema": "io.panelassistant.android.install.v1",
                "releaseTag": tag,
                "versionName": app.version,
                "versionCode": app.code,
                "apkName": apk,
                "apkSize": len(app.apk),
                "apkSha256": digest,
                "packageId": PACKAGE,
                "signerCertificateSha256": SIGNER,
                "minSdk": 26,
                "supportedAbis": ["arm64-v8a", "armeabi-v7a"],
                "databaseCompatibility": "hapaneld-db:v1:ha-paneld.db:11:14",
                "launchComponent": f"{PACKAGE}/{PACKAGE}.MainActivity",
            }
            protocol = {
                "schema": "io.panelassistant.android.protocol.v1",
                "artifacts": [
                    {"apkSha256": digest, "protocolMin": 5, "protocolMax": 5}
                ],
            }
            signed = {
                f"{apk}.sha256": f"{digest}  {apk}\n".encode(),
                f"ha-paneld-{tag}-install.json": _canonical(descriptor),
                f"ha-paneld-{tag}-protocol.json": _canonical(protocol),
            }
            names = {apk: app.apk} if self.downloads else {}
            for name, body in signed.items():
                names[name] = body
                names[f"{name}.sig"] = self._key.sign(
                    body, padding.PKCS1v15(), hashes.SHA256()
                )
            found |= {f"{root}/{name}": body for name, body in names.items()}
            listed.append(
                {
                    "tag_name": tag,
                    "draft": False,
                    "prerelease": "-" in app.version,
                    "assets": [
                        {"name": name, "browser_download_url": f"{root}/{name}"}
                        for name in {apk: b"", **names}
                    ],
                }
            )
        stable = [row for row in listed if not row["prerelease"]]
        found[RELEASE_LIST] = json.dumps(
            {
                "schema": 1,
                "latest": stable[-1] if stable else None,
                "releases": listed,
            }
        ).encode()
        return found


def _canonical(document: dict[str, Any]) -> bytes:
    text = json.dumps(document, separators=(",", ":"), sort_keys=True)
    return f"{text}\n".encode()


_PORCH = [
    "back",
    "dashboard",
    "gesture",
    "illuminance",
    "media",
    "presence",
    "reboot",
    "relay1",
    "relay64",
    "screen",
    "update_companion",
    "update_paneld",
    "volume",
]
_CELLAR = [
    "gesture",
    "navigate",
    "proximity",
    "reload",
    "screen",
    "storage_health",
    "update_paneld",
    "volume",
]
#: The owner uses the volume of the Cellar panel in an automation.
_QUIET_EVENINGS = {
    "id": "quiet_evenings",
    "alias": "Quiet evenings",
    "triggers": [{"trigger": "time", "at": "22:00:00"}],
    "actions": [
        {
            "action": "number.set_value",
            "target": {"entity_id": "number.cellar_volume"},
            "data": {"value": 10},
        }
    ],
}


class PlayedHome:
    """One installation with its panels, its owner and the internet it sees."""

    def __init__(self, config_dir: Path, app: App) -> None:
        self.config_dir = config_dir
        self.releases = Releases()
        self.releases.published = [app]
        #: Whatever was asked for and nobody here plays.
        self.unknown: list[str] = []
        self.attic = PlayedPanel(self, "Attic", 1, app)
        self.porch = PlayedPanel(self, "Porch", 2, app, _PORCH)
        self.cellar = PlayedPanel(self, "Cellar", 3, app, [*_CELLAR, "media"])
        # The owner removed this one from Home Assistant.
        self.shed = PlayedPanel(self, "Shed", 4, app, _CELLAR)
        # And this one was found on the network, and the owner chose Ignore.
        self.loft = PlayedPanel(self, "Loft", 5, app, _CELLAR)
        self.kept = [self.attic, self.porch, self.cellar]
        self.panels = [*self.kept, self.shed, self.loft]
        self.home = VirtualHome(config_dir, self._setup)
        self._stack = ExitStack()

    async def _setup(self, hass: HomeAssistant) -> None:
        # Home Assistant is told of its users here, so no home needs its auth file.
        for user_id, name in ((OWNER_USER, "Owner"), (PANEL_USER, "Panels")):
            user = MockUser(id=user_id, name=name, is_owner=user_id == OWNER_USER)
            user.add_to_hass(hass)
            user.refresh_tokens[user_id] = RefreshToken(
                user=user,
                client_id=None,
                access_token_expiration=timedelta(minutes=30),
                id=user_id,
            )
        hass.auth._store._build_token_id_to_user_id()
        for component, config in (
            ("homeassistant", {}),
            ("repairs", {}),
            ("persistent_notification", {}),
            ("automation", {"automation": _QUIET_EVENINGS}),
            (DOMAIN, {}),
        ):
            assert await async_setup_component(hass, component, config), component

    @property
    def hass(self) -> HomeAssistant:
        return self.home.hass

    def __enter__(self) -> Self:
        world = self

        async def request(
            _session: Any, method: str, url: Any, **kwargs: Any
        ) -> _Answer:
            return await world._http(method, URL(url), kwargs.get("data"))

        async def refused(host: Any = None, *_args: Any, **_kwargs: Any) -> Any:
            raise ConnectionRefusedError(f"nothing listens at {host}")

        for target, name, value in (
            (aiohttp.ClientSession, "_request", request),
            # Network ADB is off on every panel here.
            (asyncio, "open_connection", refused),
            # Home Assistant would ask the machine's own ffmpeg for its version.
            (FFVersion, "get_version", AsyncMock(return_value="7.1")),
            # Core's own dates of what it adds follow the home's clock as well.
            *(
                (module, "utcnow", self.home.clock.utcnow)
                for module in (config_entries, ar, dr, er)
            ),
        ):
            self._stack.enter_context(patch.object(target, name, value))
        self._stack.enter_context(self.home)
        self._panels_come_back()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stack.close()

    async def _http(self, method: str, url: URL, data: Any) -> _Answer:
        await asyncio.sleep(0.01)
        for panel in self.panels:
            if url.host == panel.address and url.port == 8888 and panel.powered:
                return _Answer(url, *panel.answer(method, url.path, data))
        files = self.releases.files()
        if (body := files.get(str(url))) is not None:
            if str(url).endswith(".apk.bin") and self.releases.download_hangs:
                await asyncio.sleep(3600)
            return _Answer(url, 200, body)
        self.unknown.append(f"{method} {url}")
        raise aiohttp.ClientConnectionError(f"nobody plays {url}")

    def connection(
        self, user_id: str, receive: Callable[[dict[str, Any]], None], remote: str
    ) -> ActiveConnection:
        """One WebSocket connection, signed in; it carries JSON as a socket does."""

        def deliver(message: Any) -> None:
            if not isinstance(message, bytes | str):
                message = json_dumps(message)
            # It arrives a moment later, never inside the command that sent it.
            self.hass.loop.call_soon(receive, json.loads(message))

        user = self.hass.auth._store._users[user_id]
        return ActiveConnection(
            _LOGGER,  # type: ignore[arg-type]
            self.hass,
            deliver,
            user,
            user.refresh_tokens[user_id],
            remote,
        )

    # Time and power.

    def pass_time(self, seconds: float) -> None:
        self.home.pass_time(seconds)

    def stop(self) -> None:
        self.home.stop()
        for panel in self.panels:
            panel.forget_connection()

    def start(self) -> None:
        self.home.start()
        self._panels_come_back()

    def _panels_come_back(self) -> None:
        async def soon() -> None:
            for number, panel in enumerate(self.panels):
                self.hass.loop.call_later(5 + number, panel.connect)

        self.home.run(soon())

    # What the owner does.

    async def ask(self, command: str, **fields: Any) -> Any:
        """Send one of the owner's WebSocket commands and return its result."""
        answered: asyncio.Future[Any] = self.hass.loop.create_future()

        def receive(message: dict[str, Any]) -> None:
            if message["type"] == "result" and not answered.done():
                answered.set_result(message)

        connection = self.connection(OWNER_USER, receive, "192.0.2.2")
        connection.async_handle({"id": 1, "type": command, **fields})
        message = await answered
        assert message["success"], (command, message["error"])
        return message["result"]

    def owner(self, command: str, **fields: Any) -> Any:
        return self.home.run(self.ask(command, **fields))

    def can_repair(self, issue_id: str) -> bool:
        """Whether the Repair opens on something the owner can do."""
        flows = repairs_flow_manager(self.hass)
        assert flows is not None
        # Core 2026.8 reads the issue from the data, later ones from the context.
        issue: Any = {"issue_id": issue_id}
        shown = self.home.run(flows.async_init(DOMAIN, context=issue, data=issue))
        return shown["type"] in ("form", "menu")

    def service(self, domain: str, name: str, **fields: Any) -> None:
        self.home.run(
            self.hass.services.async_call(domain, name, fields, blocking=True)
        )

    def offered(self, panel: PlayedPanel) -> str | None:
        """The panel's update entity, if it offers another app."""
        found = er.async_get(self.hass).async_get_entity_id(
            "update", DOMAIN, f"{panel.entry_id}_update"
        )
        state = self.hass.states.get(found) if found else None
        return found if state is not None and state.state == "on" else None

    def update_panels(self, app: App) -> None:
        """The owner presses Install on the update of each panel, and it finishes."""
        for panel in self.kept:
            entity_id = self.offered(panel)
            assert entity_id is not None, f"{panel.name} is offered nothing"
            state = self.hass.states.get(entity_id)
            assert state is not None
            assert state.attributes["latest_version"].startswith(app.version)
            self.service("update", "install", entity_id=entity_id)
            self.pass_time(120)
            assert panel.app == app, f"{panel.name} still runs {panel.app.version}"


def seen(hass: HomeAssistant) -> dict[str, Any]:
    """What Home Assistant shows the owner of the panels, read from Core alone."""
    areas = ar.async_get(hass)
    devices = dr.async_get(hass)
    entries = hass.config_entries.async_entries(DOMAIN)

    def area(area_id: str | None) -> str | None:
        found = areas.async_get_area(area_id) if area_id else None
        return found.name if found is not None else area_id

    return {
        "entries": {
            entry.entry_id: {
                "title": entry.title,
                "source": entry.source,
                "state": entry.state.value,
                "options": dict(entry.options),
            }
            for entry in entries
        },
        "devices": {
            device.id: {
                "name": device.name_by_user or device.name,
                "area": area(device.area_id),
                "app": device.sw_version,
            }
            for entry in entries
            for device in dr.async_entries_for_config_entry(devices, entry.entry_id)
        },
        "entities": {
            item.entity_id: {
                "unique_id": item.unique_id,
                "name": item.name,
                "area": area(item.area_id),
                "disabled": item.disabled_by and item.disabled_by.value,
                "device": item.device_id,
                "available": (state := hass.states.get(item.entity_id)) is not None
                and state.state != "unavailable",
            }
            for item in er.async_get(hass).entities.values()
            if item.platform == DOMAIN
        },
        "updates": {
            state.entity_id: [
                state.state,
                state.attributes["installed_version"],
                state.attributes["latest_version"],
            ]
            for state in hass.states.async_all("update")
        },
        "repairs": {
            issue.issue_id: {
                "text": issue.translation_key,
                "ignored": issue.dismissed_version is not None,
                "fixable": issue.is_fixable,
                "panel": (issue.translation_placeholders or {}).get("panel"),
            }
            for issue in ir.async_get(hass).issues.values()
            if issue.domain == DOMAIN and issue.active
        },
    }
