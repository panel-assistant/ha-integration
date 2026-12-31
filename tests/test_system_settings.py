"""The System settings every panel follows unless it chooses its own.

Driven through the real callers: the administrator's WebSocket commands, panel
hellos on the Home Assistant WebSocket, Home Assistant's clock and the Store.
The mechanism is the one the Built-in renderer settings use
(``test_renderer_settings``); these tests cover what the System group adds and
that both groups ride one delivery.
"""

import asyncio
from datetime import timedelta
from typing import Any

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant.central_group import CentralPanel
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.runtime import async_get_shared_settings
from custom_components.panel_assistant.shared_settings import SEED_DELAY, STORAGE_KEY
from custom_components.panel_assistant.system_settings import DEFAULTS, KEYS, SYSTEM
from custom_components.panel_assistant.transport_sessions import (
    SIDEBAR_TOPICS,
    SIGNAL_SIDEBAR,
    async_get_sessions,
)
from tests.test_renderer_settings import _rename
from tests.test_transport import DID, OTHER_DID, WsClientFactory, _hello, _send
from tests.test_transport import entry as entry
from tests.test_voice_stream import _second_entry

GET = f"{DOMAIN}/system"
SET = f"{DOMAIN}/system/set"
RESET = f"{DOMAIN}/system/reset"
APPLY = "shared_settings.apply"
LANGUAGES = ["auto", "en", "de", "fr", "it", "es", "zh-Hans", "pl", "pt-BR"]

_RUNNING: list[Panel] = []


@pytest.fixture(autouse=True)
def _stop_panels() -> Any:
    """Stop every simulated panel, even after a failed assertion."""
    yield
    while _RUNNING:
        _RUNNING.pop().stop()


def _stored(
    language: str = "auto",
    notifications: bool = False,
    warning: bool = True,
    keep_off: bool = False,
    network_adb: bool = False,
) -> dict[str, str]:
    """A panel's settings as ``config.values`` reports them (strings)."""
    return {
        "ui_language": language,
        "notifications_enabled": str(notifications).lower(),
        "dashboard_network_warning": str(warning).lower(),
        "adb_keep_off": str(keep_off).lower(),
        "network_adb": str(network_adb).lower(),
        "rest_api": "true",
        "dashboard_theme": "Follow Home Assistant",
    }


class Panel:
    """A panel holding its session, as the app answers: applies, reads, writes.

    ``status`` is its status block for ``group``; an apply records that group's
    section as the block's ``fleet``. ``languages`` are the interface
    languages its settings' descriptions offer (None: it cannot say).
    """

    def __init__(
        self,
        ws: Any,
        token: str,
        values: dict[str, str],
        status: dict[str, Any],
        languages: list[str] | None,
        group: str = "system",
    ) -> None:
        self.ws = ws
        self.group = group
        self.token = token
        self.values = values
        self.status = status
        self.languages = languages
        self.apply_outcome = "applied"
        self.settings_outcome = "applied"
        self.events: list[dict[str, Any]] = []
        self.results: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.task = asyncio.get_running_loop().create_task(self._run())
        _RUNNING.append(self)

    def ops(self, op: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e.get("op") == op]

    def sent(self, section: str = "system") -> list[Any]:
        return [e["args"]["settings"].get(section) for e in self.ops(APPLY)]

    async def _answer(self, event: dict[str, Any], outcome: str, result: Any) -> None:
        message: dict[str, Any] = {
            "type": "panel_assistant/command_result",
            "session": self.token,
            "command_id": event["command_id"],
            "outcome": outcome,
        }
        if outcome == "applied":
            message["result"] = result
        else:
            message["code"] = "not_commandable"
        await self.ws.send_json_auto_id(message)

    async def _run(self) -> None:
        while True:
            try:
                message = await self.ws.receive_json()
            except TypeError, ValueError:
                return
            if message.get("type") == "result":
                self.results.put_nowait(message)
                continue
            if message.get("type") != "event":
                continue
            event = message["event"]
            self.events.append(event)
            op = event.get("op")
            if op == APPLY:
                if self.apply_outcome == "applied":
                    self.status["fleet"] = event["args"]["settings"].get(self.group)
                await self._answer(
                    event,
                    self.apply_outcome,
                    {k: event["args"][k] for k in ("id", "revision")},
                )
            elif op == "config.values":
                await self._answer(
                    event,
                    "applied",
                    {
                        "settings": dict(self.values),
                        f"{self.group}_central": self.status,
                    },
                )
            elif op == "config.schema":
                if self.languages is None:
                    await self._answer(event, "refused", None)
                else:
                    await self._answer(
                        event,
                        "applied",
                        [
                            {"key": "ui_language", "options": list(self.languages)},
                            {"key": "cpu_governor", "options": ["auto", "fast"]},
                        ],
                    )
            elif op == "settings":
                await self._answer(
                    event, self.settings_outcome, {"ok": True, "status": "saved"}
                )
            elif event.get("kind") == "manage":
                # A request these tests do not need: answered, so none waits 10 s.
                await self._answer(event, "refused", None)

    async def request(self, message: dict[str, Any]) -> dict[str, Any]:
        await self.ws.send_json_auto_id(message)
        async with asyncio.timeout(5):
            return await self.results.get()

    def stop(self) -> None:
        self.task.cancel()


async def _settle(hass: HomeAssistant) -> None:
    for _ in range(5):
        await hass.async_block_till_done(wait_background_tasks=True)
        await asyncio.sleep(0.05)


async def _connect(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    token: str,
    *,
    did: str = DID,
    values: dict[str, str] | None = None,
    unavailable: list[str] | None = None,
    languages: list[str] | None = LANGUAGES,
    fields: tuple[str, ...] = ("renderer_central", "system_central"),
    group: str = "system",
    **hello: Any,
) -> Panel:
    client = await hass_ws_client(hass, token)
    changes: dict[str, Any] = {
        "did": did,
        "capabilities": ["state", "events", "management"],
        "shared_settings": {},
        **dict.fromkeys(fields, 1),
        **hello,
    }
    reply = await _send(client, _hello(**changes))
    assert reply["success"], reply
    panel = Panel(
        client,
        reply["result"]["session"],
        values if values is not None else _stored(),
        {"fleet": None, "own": [], "unavailable": unavailable or []},
        languages,
        group,
    )
    for sync in ("full_begin", "full_end"):
        synced = await panel.request(
            {
                "type": "panel_assistant/report_state",
                "session": panel.token,
                "sync": sync,
                "observations": [],
            }
        )
        assert synced["success"], synced
    await _settle(hass)
    return panel


async def _admin(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, message: dict[str, Any]
) -> dict[str, Any]:
    admin = await hass_ws_client(hass)
    reply = await _send(admin, message)
    await _settle(hass)
    return reply


def _panel(
    name: str, *, unavailable: tuple[str, ...] = (), **values: Any
) -> CentralPanel:
    return CentralPanel(
        name,
        name,
        {**DEFAULTS, **values},
        frozenset(),
        frozenset(unavailable),
        options={"ui_language": tuple(LANGUAGES)},
    )


def test_the_wire_shape_takes_exactly_the_four_settings() -> None:
    assert SYSTEM.valid(dict(DEFAULTS)) == DEFAULTS
    assert SYSTEM.valid({**DEFAULTS, "ui_language": "pt-BR"})["ui_language"] == "pt-BR"
    for bad in (
        # REST API is only ever the owner's: no group carries it.
        {**DEFAULTS, "rest_api": True},
        {**DEFAULTS, "network_adb": False},
        {k: v for k, v in DEFAULTS.items() if k != "adb_keep_off"},
        {**DEFAULTS, "ui_language": ""},
        {**DEFAULTS, "ui_language": "en us"},
        {**DEFAULTS, "ui_language": 1},
        {**DEFAULTS, "notifications_enabled": "true"},
        {**DEFAULTS, "dashboard_network_warning": 1},
        {**DEFAULTS, "adb_keep_off": None},
        ["ui_language"],
    ):
        with pytest.raises(vol.Invalid):
            SYSTEM.valid(bad)
    with pytest.raises(vol.Invalid):
        SYSTEM.valid_value("rest_api", True)
    assert SYSTEM.status_key == "system_central"
    assert SYSTEM.own_clear == "system_own_clear"
    assert "system" in SIDEBAR_TOPICS


def test_seeding_takes_what_most_panels_use_but_keeps_adb_open() -> None:
    assert SYSTEM.seed([]) is None
    seeded = SYSTEM.seed(
        [
            _panel("c", ui_language="de", adb_keep_off=True),
            _panel("a", ui_language="de", notifications_enabled=True),
            _panel(
                "b", ui_language="de", notifications_enabled=True, adb_keep_off=True
            ),
            _panel("e", adb_keep_off=True),
            _panel(
                "d",
                notifications_enabled=True,
                dashboard_network_warning=False,
                adb_keep_off=False,
            ),
        ]
    )
    assert seeded == {
        "ui_language": "de",
        "notifications_enabled": True,
        "dashboard_network_warning": True,
        # Three On, two Off: the update must not close ADB on an Off panel.
        "adb_keep_off": False,
    }


def test_keep_adb_off_starts_on_only_when_every_panel_offering_it_has_it_on() -> None:
    every = SYSTEM.seed(
        [
            _panel("a", adb_keep_off=True),
            _panel("b", adb_keep_off=True),
            # Cannot control ADB: no say, whatever it stores.
            _panel("c", adb_keep_off=False, unavailable=("adb_keep_off",)),
        ]
    )
    assert every is not None and every["adb_keep_off"] is True
    none = SYSTEM.seed([_panel("a", adb_keep_off=True, unavailable=("adb_keep_off",))])
    assert none is not None and none["adb_keep_off"] is False


def test_a_language_some_panel_does_not_offer_is_never_seeded() -> None:
    older = CentralPanel(
        "z",
        "z",
        {**DEFAULTS},
        frozenset(),
        frozenset(),
        options={"ui_language": ("auto", "en", "de")},
    )
    seeded = SYSTEM.seed(
        [_panel("a", ui_language="pt-BR"), _panel("b", ui_language="pt-BR"), older]
    )
    assert seeded is not None and seeded["ui_language"] == "auto"
    # No panel reported its languages: only Automatic can be sent.
    unknown = CentralPanel(
        "y", "y", {**DEFAULTS, "ui_language": "de"}, frozenset(), frozenset()
    )
    assert SYSTEM.choices([unknown], "ui_language") == ["auto"]
    seeded = SYSTEM.seed([unknown])
    assert seeded is not None and seeded["ui_language"] == "auto"


async def test_unseeded_settings_reach_no_panel(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    assert async_get_shared_settings(hass).central("system") is None
    assert panel.ops(APPLY) and panel.sent() == [None]


async def test_the_card_read_seeds_and_only_system_panels_are_sent_them(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    hass_storage: dict[str, Any],
) -> None:
    _rename(hass, await _second_entry(hass, hass_read_only_user.id), "beta")
    following = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        values=_stored("de", notifications=True, keep_off=True),
    )
    # Today's fleet: an app that follows the renderer settings only.
    renderer_only = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        did=OTHER_DID,
        values=_stored("fr", keep_off=False),
        fields=("renderer_central",),
    )
    topics: list[str | None] = []
    async_dispatcher_connect(
        hass, SIGNAL_SIDEBAR, lambda _e, topic: topics.append(topic)
    )
    shared = async_get_shared_settings(hass)
    revision = shared.revision

    reply = await _admin(hass, hass_ws_client, {"type": GET})

    assert reply["success"], reply
    view = reply["result"]
    # Seeded from the one panel that can follow them; the other has no say.
    assert view["seeded"] is True
    assert view["values"] == {
        "ui_language": "de",
        "notifications_enabled": True,
        "dashboard_network_warning": True,
        "adb_keep_off": True,
    }
    assert view["following"] == 1
    assert view["older"] == ["beta"]
    assert view["adb_capable"] == 1
    assert view["options"] == {"ui_language": LANGUAGES}
    assert shared.revision == revision + 1
    saved = hass_storage[STORAGE_KEY]["data"]
    assert saved["settings"]["system"] == view["values"]
    assert isinstance(saved["system_seeded_at"], str)
    # Seeding System left the renderer settings unseeded.
    assert shared.renderer is None and "renderer" not in saved["settings"]
    assert following.sent()[-1] == view["values"]
    assert renderer_only.ops(APPLY)
    assert all(sent is None for sent in renderer_only.sent())
    assert "system" in topics

    await _admin(hass, hass_ws_client, {"type": GET})
    assert shared.revision == revision + 1


async def test_voice_and_system_settings_ride_one_apply(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """The Voice card's own path and the central groups share one revision."""
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        values=_stored("de"),
        fields=("renderer_central", "system_central", "voice_central"),
    )
    shared = async_get_shared_settings(hass)
    assert await shared.async_set_voice(wake_words=["okay_nabu"])
    reply = await _admin(hass, hass_ws_client, {"type": GET})
    assert reply["success"], reply
    await _settle(hass)

    last = panel.ops(APPLY)[-1]["args"]
    assert last["revision"] == shared.revision
    assert last["settings"]["system"] == reply["result"]["values"]
    assert last["settings"]["voice"]["wake_words"] == ["okay_nabu"]


async def test_a_hello_after_the_delay_seeds_the_system_settings(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        values=_stored("it", warning=False),
    )
    shared = async_get_shared_settings(hass)
    assert shared.central("system") is None
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=SEED_DELAY + 1))
    await _settle(hass)
    assert shared.central("system") == {
        **DEFAULTS,
        "ui_language": "it",
        "dashboard_network_warning": False,
    }
    assert panel.sent()[-1] == shared.central("system")


async def test_a_set_takes_only_a_language_every_panel_offers(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    await _second_entry(hass, hass_read_only_user.id)
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    other = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        did=OTHER_DID,
        languages=["auto", "en", "de"],
    )
    shared = async_get_shared_settings(hass)

    view = await _admin(hass, hass_ws_client, {"type": GET})
    assert view["result"]["options"] == {"ui_language": ["auto", "en", "de"]}
    revision = shared.revision

    refused = await _admin(
        hass, hass_ws_client, {"type": SET, "key": "ui_language", "value": "pt-BR"}
    )
    assert refused["error"]["code"] == "invalid_format"
    assert shared.revision == revision
    bad = await _admin(
        hass, hass_ws_client, {"type": SET, "key": "rest_api", "value": True}
    )
    assert not bad["success"]

    reply = await _admin(
        hass, hass_ws_client, {"type": SET, "key": "ui_language", "value": "de"}
    )
    assert reply["success"], reply
    assert reply["result"]["values"]["ui_language"] == "de"
    assert shared.revision == revision + 1
    assert panel.sent()[-1]["ui_language"] == "de"
    assert other.sent()[-1]["ui_language"] == "de"

    reply = await _admin(
        hass, hass_ws_client, {"type": SET, "key": "adb_keep_off", "value": True}
    )
    assert reply["success"], reply
    assert panel.sent()[-1] == {**DEFAULTS, "ui_language": "de", "adb_keep_off": True}


async def test_without_a_reported_language_only_automatic_is_offered(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    await _connect(hass, hass_ws_client, hass_read_only_access_token, languages=None)
    view = await _admin(hass, hass_ws_client, {"type": GET})
    assert view["result"]["options"] == {"ui_language": ["auto"]}
    refused = await _admin(
        hass, hass_ws_client, {"type": SET, "key": "ui_language", "value": "en"}
    )
    assert refused["error"]["code"] == "invalid_format"


async def test_the_view_names_who_differs_and_who_can_control_adb(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    second = await _second_entry(hass, hass_read_only_user.id)
    _rename(hass, second, "alpha")
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    other = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        did=OTHER_DID,
        unavailable=["adb_keep_off"],
    )
    assert (await _admin(hass, hass_ws_client, {"type": GET}))["result"]["seeded"]
    await _admin(
        hass, hass_ws_client, {"type": SET, "key": "adb_keep_off", "value": True}
    )
    # This panel turned Network ADB on, which kept its own Off; the other
    # cannot control ADB and differs on notifications.
    panel.values = _stored(keep_off=False, network_adb=True)
    panel.status["own"] = ["adb_keep_off"]
    other.values = _stored(notifications=True)
    other.status["own"] = ["notifications_enabled", "adb_keep_off"]

    view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]

    assert view["differs"] == {
        "adb_keep_off": [
            {
                "entry_id": entry.entry_id,
                "panel": entry.title,
                "value": False,
                "network_adb": True,
            }
        ],
        "notifications_enabled": [
            {"entry_id": second.entry_id, "panel": "alpha", "value": True}
        ],
    }
    assert view["adb_capable"] == 1
    assert view["following"] == 2


async def test_reset_asks_the_panel_to_drop_its_own_value(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    missing = await _admin(
        hass,
        hass_ws_client,
        {"type": RESET, "entry_id": entry.entry_id, "key": "adb_keep_off"},
    )
    assert missing["error"]["code"] == "panel_unavailable"
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    assert (await _admin(hass, hass_ws_client, {"type": GET}))["result"]["seeded"]
    topics: list[str | None] = []
    async_dispatcher_connect(
        hass, SIGNAL_SIDEBAR, lambda _e, topic: topics.append(topic)
    )
    reply = await _admin(
        hass,
        hass_ws_client,
        {"type": RESET, "entry_id": entry.entry_id, "key": "adb_keep_off"},
    )
    assert reply["success"], reply
    assert [e["settings"] for e in panel.ops("settings")] == [
        {"system_own_clear": "adb_keep_off"}
    ]
    assert "system" in topics

    panel.settings_outcome = "refused"
    refused = await _admin(
        hass,
        hass_ws_client,
        {"type": RESET, "entry_id": entry.entry_id, "key": "ui_language"},
    )
    assert refused["error"]["code"] == "system_reset_refused"
    bad = await _admin(
        hass,
        hass_ws_client,
        {"type": RESET, "entry_id": entry.entry_id, "key": "rest_api"},
    )
    assert not bad["success"]
    assert len(panel.ops("settings")) == 2


async def test_reset_needs_a_panel_that_follows_the_system_settings(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    renderer_only = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        fields=("renderer_central",),
    )
    reply = await _admin(
        hass,
        hass_ws_client,
        {"type": RESET, "entry_id": entry.entry_id, "key": "ui_language"},
    )
    assert reply["error"]["code"] == "panel_unavailable"
    assert renderer_only.ops("settings") == []


async def test_a_refused_system_delivery_is_sent_again_until_the_panel_takes_it(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    shared = async_get_shared_settings(hass)
    session = async_get_sessions(hass).get(entry.entry_id)
    key = "notifications_enabled"
    await _admin(hass, hass_ws_client, {"type": SET, "key": key, "value": True})
    assert panel.status["fleet"][key] is True

    # Refused: the panel keeps the values it held, and is pending.
    panel.apply_outcome = "failed"
    await _admin(
        hass, hass_ws_client, {"type": SET, "key": "adb_keep_off", "value": True}
    )
    applies = len(panel.ops(APPLY))
    assert panel.status["fleet"]["adb_keep_off"] is False
    view = await _admin(hass, hass_ws_client, {"type": GET})
    assert view["result"]["pending"] == [entry.title]

    # A Reset while it still cannot take them keeps its own value.
    refused = await _admin(
        hass,
        hass_ws_client,
        {"type": RESET, "entry_id": entry.entry_id, "key": "adb_keep_off"},
    )
    assert refused["error"]["code"] == "system_reset_refused"
    assert panel.ops("settings") == []

    # The Reset sent it again (refused); the next resend, 10 s later, carries
    # the System settings and is taken, in session.
    assert len(panel.ops(APPLY)) == applies + 1
    panel.apply_outcome = "applied"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
    await _settle(hass)
    assert len(panel.ops(APPLY)) == applies + 2
    resent = panel.ops(APPLY)[-1]["args"]
    assert resent["revision"] == shared.revision
    assert resent["settings"]["system"] == {
        **DEFAULTS,
        key: True,
        "adb_keep_off": True,
    }
    assert panel.status["fleet"]["adb_keep_off"] is True
    assert async_get_sessions(hass).get(entry.entry_id) is session
    view = await _admin(hass, hass_ws_client, {"type": GET})
    assert view["result"]["pending"] == []


async def test_a_late_answer_to_an_older_revision_keeps_the_system_resend(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    await _admin(
        hass,
        hass_ws_client,
        {"type": SET, "key": "dashboard_network_warning", "value": False},
    )
    answer = panel._answer
    held: list[tuple[dict[str, Any], str, Any]] = []

    async def hold_notifications(
        event: dict[str, Any], outcome: str, result: Any
    ) -> None:
        system = event.get("args", {}).get("settings", {}).get("system") or {}
        if (
            event.get("op") == APPLY
            and not held
            and system.get("notifications_enabled")
        ):
            held.append((event, outcome, result))
            return
        await answer(event, outcome, result)

    panel._answer = hold_notifications
    admin = await hass_ws_client(hass)
    reply = await _send(
        admin, {"type": SET, "key": "notifications_enabled", "value": True}
    )
    assert reply["success"], reply
    for _ in range(8):
        await hass.async_block_till_done()
        await asyncio.sleep(0.02)
    assert held
    panel.apply_outcome = "failed"
    reply = await _send(admin, {"type": SET, "key": "adb_keep_off", "value": True})
    assert reply["success"], reply
    for _ in range(8):
        await hass.async_block_till_done()
        await asyncio.sleep(0.02)
    # The older answer arrives after the refusal.
    await answer(*held[0])
    await _settle(hass)

    panel.apply_outcome = "applied"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await _settle(hass)
    assert panel.status["fleet"] == {
        **DEFAULTS,
        "dashboard_network_warning": False,
        "notifications_enabled": True,
        "adb_keep_off": True,
    }


@pytest.mark.parametrize(
    ("field", "capabilities", "follows"),
    [
        (1, ("state", "events", "management"), True),
        (None, ("state", "events", "management"), False),
        ("1", ("state", "events", "management"), False),
        (True, ("state", "events", "management"), False),
        (2, ("state", "events", "management"), False),
        (1, ("state", "events"), False),
    ],
)
async def test_only_the_exact_hello_field_with_management_follows(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    field: Any,
    capabilities: tuple[str, ...],
    follows: bool,
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    changes: dict[str, Any] = {"did": DID, "capabilities": list(capabilities)}
    if field is not None:
        changes["system_central"] = field
    reply = await _send(client, _hello(**changes))
    assert reply["success"], reply
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    assert session.system_central is follows
    assert session.renderer_central is False


async def test_saved_settings_survive_a_restart_and_bad_ones_are_unseeded(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    from custom_components.panel_assistant.shared_settings import SharedSettings

    system = {**DEFAULTS, "ui_language": "uk", "adb_keep_off": True}
    renderer = {
        "dashboard_theme": "Dark",
        "dashboard_idle_return_min": 0,
        "dashboard_fullscreen": True,
        "dashboard_native_kiosk": False,
    }
    hass_storage[STORAGE_KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": STORAGE_KEY,
        "data": {
            "installation": "f" * 32,
            "revision": 4,
            "settings": {
                "logs": {"destination": None, "sources": {"app": 5}},
                "renderer": renderer,
                "system": system,
            },
            "system_seeded_at": "2026-12-04T00:00:00+00:00",
        },
    }
    shared = SharedSettings(hass)
    await shared.async_load()
    # No panel has said which languages exist yet: the saved one is kept.
    assert shared.central("system") == system
    assert shared.renderer == renderer

    hass_storage[STORAGE_KEY]["data"]["settings"]["system"] = {
        **DEFAULTS,
        "rest_api": True,
    }
    bad = SharedSettings(hass)
    await bad.async_load()
    assert bad.central("system") is None
    assert bad.renderer == renderer
    assert bad.revision == 4


async def test_system_commands_need_an_administrator(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    for message in (
        {"type": GET},
        {"type": SET, "key": "adb_keep_off", "value": True},
        {"type": RESET, "entry_id": entry.entry_id, "key": "adb_keep_off"},
    ):
        reply = await _send(client, message)
        assert reply["error"]["code"] == "unauthorized", reply


def test_every_key_has_a_default() -> None:
    assert tuple(DEFAULTS) == KEYS
