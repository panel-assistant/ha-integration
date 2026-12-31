"""The built-in renderer settings every panel follows unless it chooses its own.

Driven through the real callers: the administrator's WebSocket commands, panel
hellos on the Home Assistant WebSocket, Home Assistant's clock and the Store.
"""

import asyncio
from datetime import timedelta
from typing import Any

import pytest
import voluptuous as vol
from homeassistant.config_entries import SOURCE_IGNORE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.renderer_settings import (
    DEFAULTS,
    KEYS,
    RendererPanel,
    seed_renderer,
    valid_renderer,
)
from custom_components.panel_assistant.runtime import async_get_shared_settings
from custom_components.panel_assistant.shared_settings import (
    RENDERER_SEED_DELAY,
    STORAGE_KEY,
)
from custom_components.panel_assistant.transport_sessions import (
    SIGNAL_SIDEBAR,
    async_get_sessions,
)
from tests.test_transport import DID, OTHER_DID, WsClientFactory, _hello, _send
from tests.test_transport import entry as entry
from tests.test_voice_stream import _second_entry

GET = f"{DOMAIN}/renderer"
SET = f"{DOMAIN}/renderer/set"
RESET = f"{DOMAIN}/renderer/reset"
APPLY = "shared_settings.apply"
EVIL = "<b>Kitchen</b> & co"


_RUNNING: list[Panel] = []


@pytest.fixture(autouse=True)
def _stop_panels() -> Any:
    """Stop every simulated panel, even after a failed assertion."""
    yield
    while _RUNNING:
        _RUNNING.pop().stop()


class Panel:
    """A panel holding its session: it answers applies, settings reads and writes.

    ``values`` are its four renderer values as it stores them (strings, as
    ``config.values`` reports); ``status`` is its ``renderer_central`` block.
    An apply records its renderer section as the block's ``fleet``, as the app
    does, unless ``applies_renderer`` is off (a panel that has not applied it).
    """

    def __init__(
        self,
        ws: Any,
        token: str,
        values: dict[str, str],
        status: dict[str, Any] | None,
    ) -> None:
        self.ws = ws
        self.token = token
        self.values = values
        self.status = status
        self.settings_outcome = "applied"
        self.applies_renderer = True
        self.apply_outcome = "applied"
        self.values_outcome = "applied"
        self.events: list[dict[str, Any]] = []
        self.results: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.task = asyncio.get_running_loop().create_task(self._run())
        _RUNNING.append(self)

    def ops(self, op: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e.get("op") == op]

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
                # The socket closed (a failed test's teardown): stop answering.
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
                taken = self.apply_outcome == "applied"
                if taken and self.applies_renderer and self.status is not None:
                    self.status["fleet"] = event["args"]["settings"].get("renderer")
                await self._answer(
                    event,
                    self.apply_outcome,
                    {k: event["args"][k] for k in ("id", "revision")},
                )
            elif op == "config.values":
                result: dict[str, Any] = {"settings": dict(self.values)}
                if self.status is not None:
                    result["renderer_central"] = self.status
                await self._answer(event, self.values_outcome, result)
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


def _rename(hass: HomeAssistant, entry: MockConfigEntry, name: str) -> None:
    """Rename the panel's device as its owner would in Home Assistant."""
    registry = dr.async_get(hass)
    device = registry.async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    assert device is not None
    registry.async_update_device(device.id, name_by_user=name)


async def _turn(hass: HomeAssistant) -> None:
    """Let messages flow without waiting for commands still awaiting an answer."""
    for _ in range(8):
        await hass.async_block_till_done()
        await asyncio.sleep(0.02)


async def _settle(hass: HomeAssistant) -> None:
    for _ in range(5):
        await hass.async_block_till_done(wait_background_tasks=True)
        await asyncio.sleep(0.05)


def _stored(
    theme: str = "Follow Home Assistant",
    idle: int = 0,
    bars: bool = True,
    kiosk: bool = False,
) -> dict[str, str]:
    return {
        "dashboard_theme": theme,
        "dashboard_idle_return_min": str(idle),
        "dashboard_fullscreen": str(bars).lower(),
        "dashboard_native_kiosk": str(kiosk).lower(),
        "dashboard_zoom": "100",
    }


async def _connect(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    token: str,
    *,
    did: str = DID,
    values: dict[str, str] | None = None,
    status: dict[str, Any] | None = None,
    renderer_central: Any = 1,
    capabilities: tuple[str, ...] = ("state", "events", "management"),
) -> Panel:
    client = await hass_ws_client(hass, token)
    changes: dict[str, Any] = {
        "did": did,
        "capabilities": list(capabilities),
        "shared_settings": {},
    }
    if renderer_central is not None:
        changes["renderer_central"] = renderer_central
    reply = await _send(client, _hello(**changes))
    assert reply["success"], reply
    panel = Panel(
        client,
        reply["result"]["session"],
        values if values is not None else _stored(),
        status
        if status is not None
        else {"fleet": None, "own": [], "unavailable": [], "ambient": True},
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


def _sent_renderer(panel: Panel) -> list[Any]:
    return [e["args"]["settings"].get("renderer") for e in panel.ops(APPLY)]


def test_the_wire_shape_takes_exactly_the_four_settings() -> None:
    assert valid_renderer(dict(DEFAULTS)) == DEFAULTS
    for bad in (
        {**DEFAULTS, "dashboard_zoom": 100},
        {k: v for k, v in DEFAULTS.items() if k != "dashboard_native_kiosk"},
        {**DEFAULTS, "dashboard_theme": "dark"},
        {**DEFAULTS, "dashboard_idle_return_min": True},
        {**DEFAULTS, "dashboard_idle_return_min": 1441},
        {**DEFAULTS, "dashboard_idle_return_min": 2.5},
        {**DEFAULTS, "dashboard_fullscreen": "true"},
        ["dashboard_theme"],
    ):
        with pytest.raises(vol.Invalid):
            valid_renderer(bad)


def _panel(name: str, **values: Any) -> RendererPanel:
    unavailable = values.pop("unavailable", ())
    return RendererPanel(
        name,
        name,
        {**DEFAULTS, **values},
        frozenset(),
        frozenset(unavailable),
        True,
    )


def test_seeding_takes_what_most_panels_use() -> None:
    assert seed_renderer([]) is None
    seeded = seed_renderer(
        [
            _panel("c", dashboard_theme="Dark", dashboard_idle_return_min=10),
            _panel("a", dashboard_theme="Dark", dashboard_idle_return_min=5),
            _panel("b", dashboard_idle_return_min=10, dashboard_fullscreen=False),
        ]
    )
    assert seeded == {
        "dashboard_theme": "Dark",
        "dashboard_idle_return_min": 10,
        "dashboard_fullscreen": True,
        "dashboard_native_kiosk": False,
    }


def test_a_tie_goes_to_the_default_else_to_the_first_panel_by_name() -> None:
    seeded = seed_renderer(
        [
            _panel("b", dashboard_theme="Light", dashboard_idle_return_min=7),
            _panel("A", dashboard_theme="Dark", dashboard_idle_return_min=3),
            _panel("c", dashboard_fullscreen=False),
            _panel("d", dashboard_fullscreen=False),
        ]
    )
    assert seeded is not None
    # Theme: Dark, Light and Follow twice; Follow is the default and the most used.
    assert seeded["dashboard_theme"] == "Follow Home Assistant"
    # Idle: 0 twice, 7 once, 3 once: the default wins outright.
    assert seeded["dashboard_idle_return_min"] == 0
    # Bars: two on, two off; on is the default.
    assert seeded["dashboard_fullscreen"] is True
    tie = seed_renderer(
        [
            _panel("b", dashboard_theme="Light"),
            _panel("A", dashboard_theme="Dark"),
        ]
    )
    assert tie is not None and tie["dashboard_theme"] == "Dark"
    # The default wins a tie even when the first panel by name holds the other value.
    first = seed_renderer([_panel("a", dashboard_fullscreen=False), _panel("b")])
    assert first is not None and first["dashboard_fullscreen"] is True


def test_a_panel_without_android_bars_has_no_say_on_hiding_them() -> None:
    seeded = seed_renderer(
        [
            _panel("a", dashboard_fullscreen=False),
            _panel(
                "b", dashboard_fullscreen=True, unavailable={"dashboard_fullscreen"}
            ),
            _panel(
                "c", dashboard_fullscreen=True, unavailable={"dashboard_fullscreen"}
            ),
        ]
    )
    assert seeded is not None and seeded["dashboard_fullscreen"] is False


async def test_unseeded_settings_reach_no_panel(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_storage: dict[str, Any],
) -> None:
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    assert async_get_shared_settings(hass).renderer is None
    assert panel.ops(APPLY) and _sent_renderer(panel) == [None]
    panel.stop()


async def test_the_card_read_seeds_and_only_following_panels_are_sent_them(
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
        values=_stored("Dark", 10),
    )
    older = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        did=OTHER_DID,
        values=_stored("Light", 30),
        renderer_central=None,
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
    # Seeded from the one panel that can follow them; the older app has no say.
    assert view["seeded"] is True
    assert view["values"] == {
        "dashboard_theme": "Dark",
        "dashboard_idle_return_min": 10,
        "dashboard_fullscreen": True,
        "dashboard_native_kiosk": False,
    }
    assert view["following"] == 1
    assert view["older"] == ["beta"]
    assert shared.revision == revision + 1
    saved = hass_storage[STORAGE_KEY]["data"]
    assert saved["settings"]["renderer"] == view["values"]
    assert isinstance(saved["renderer_seeded_at"], str)
    assert _sent_renderer(following)[-1] == view["values"]
    assert all(sent is None for sent in _sent_renderer(older))
    assert "renderer" in topics

    # A second read seeds nothing more.
    await _admin(hass, hass_ws_client, {"type": GET})
    assert shared.revision == revision + 1
    following.stop()
    older.stop()


async def test_a_card_read_with_no_following_panel_stays_unseeded(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_storage: dict[str, Any],
) -> None:
    # A device the owner ignored is not a panel, so the card does not count it.
    MockConfigEntry(domain=DOMAIN, source=SOURCE_IGNORE).add_to_hass(hass)
    reply = await _admin(hass, hass_ws_client, {"type": GET})
    assert reply["result"]["seeded"] is False
    assert reply["result"]["values"] == DEFAULTS
    assert reply["result"]["panels"] == 1
    assert async_get_shared_settings(hass).renderer is None


async def test_a_hello_after_the_delay_seeds_unseeded_settings(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_storage: dict[str, Any],
) -> None:
    shared = async_get_shared_settings(hass)
    # Restarted with no panel connected: the delay passes and nothing seeds.
    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(seconds=RENDERER_SEED_DELAY + 1)
    )
    await _settle(hass)
    assert shared.renderer is None

    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        values=_stored("Light", 5, kiosk=True),
    )
    await _settle(hass)

    assert shared.renderer == {
        "dashboard_theme": "Light",
        "dashboard_idle_return_min": 5,
        "dashboard_fullscreen": True,
        "dashboard_native_kiosk": True,
    }
    assert _sent_renderer(panel)[-1] == shared.renderer
    panel.stop()


async def test_a_hello_before_the_delay_seeds_nothing(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, values=_stored("Dark")
    )
    await _settle(hass)
    assert async_get_shared_settings(hass).renderer is None
    # Once the delay passes, the connected panel seeds them.
    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(seconds=RENDERER_SEED_DELAY + 1)
    )
    await _settle(hass)
    renderer = async_get_shared_settings(hass).renderer
    assert renderer is not None and renderer["dashboard_theme"] == "Dark"
    panel.stop()


async def test_a_set_is_saved_and_delivered_and_an_unchanged_one_is_not(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_storage: dict[str, Any],
) -> None:
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    shared = async_get_shared_settings(hass)
    revision = shared.revision

    # Unseeded: the owner's first choice seeds the defaults with it.
    reply = await _admin(
        hass,
        hass_ws_client,
        {"type": SET, "key": "dashboard_idle_return_min", "value": 10},
    )
    assert reply["success"], reply
    assert reply["result"]["values"] == {**DEFAULTS, "dashboard_idle_return_min": 10}
    assert shared.revision == revision + 1
    assert _sent_renderer(panel)[-1] == {**DEFAULTS, "dashboard_idle_return_min": 10}
    assert panel.ops(APPLY)[-1]["args"]["revision"] == revision + 1

    applies = len(panel.ops(APPLY))
    await _admin(
        hass,
        hass_ws_client,
        {"type": SET, "key": "dashboard_idle_return_min", "value": 10},
    )
    assert shared.revision == revision + 1
    assert len(panel.ops(APPLY)) == applies

    for key, value in (
        ("dashboard_theme", "dark"),
        ("dashboard_idle_return_min", True),
        ("dashboard_fullscreen", "false"),
        ("dashboard_zoom", 90),
    ):
        bad = await _admin(
            hass, hass_ws_client, {"type": SET, "key": key, "value": value}
        )
        assert not bad["success"], (key, bad)
    assert shared.revision == revision + 1
    panel.stop()


async def test_the_view_names_who_differs_and_what_a_panel_cannot_do(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    other = await _second_entry(hass, hass_read_only_user.id)
    _rename(hass, other, EVIL)
    one = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        values=_stored("Dark", 0),
        status={
            "fleet": None,
            "own": ["dashboard_theme", "dashboard_native_kiosk"],
            "unavailable": [],
            "ambient": False,
        },
    )
    two = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        did=OTHER_DID,
        values=_stored("Follow Home Assistant", 2, bars=False),
        status={
            "fleet": None,
            "own": ["dashboard_idle_return_min", "dashboard_fullscreen"],
            "unavailable": ["dashboard_fullscreen"],
            "ambient": True,
        },
    )
    await _admin(
        hass, hass_ws_client, {"type": SET, "key": "dashboard_theme", "value": "Light"}
    )
    reply = await _admin(hass, hass_ws_client, {"type": GET})
    view = reply["result"]
    # Own values that differ are listed; one that matches, or one the panel cannot
    # use, is not.
    assert view["differs"] == {
        "dashboard_theme": [
            {"entry_id": entry.entry_id, "panel": "alpha", "value": "Dark"}
        ],
        "dashboard_idle_return_min": [
            {"entry_id": other.entry_id, "panel": EVIL, "value": 2}
        ],
    }
    # Both have applied the values the set sent them.
    assert one.status["fleet"] == two.status["fleet"] == view["values"]
    assert view["following"] == 2
    assert view["pending"] == []
    assert view["ambient_off"] == ["alpha"]
    assert view["bars"] == 1
    assert view["read"] == 2
    assert view["older"] == []
    assert view["keys"] == list(KEYS)
    one.stop()
    two.stop()


async def test_only_panels_that_applied_these_values_use_them(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    _rename(hass, await _second_entry(hass, hass_read_only_user.id), "beta")
    one = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    two = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, did=OTHER_DID
    )
    # beta has applied nothing yet: its fleet record stays empty.
    two.applies_renderer = False
    reply = await _admin(
        hass, hass_ws_client, {"type": SET, "key": "dashboard_theme", "value": "Dark"}
    )
    view = reply["result"]
    assert one.status["fleet"] == view["values"]
    assert two.status["fleet"] is None
    assert view["following"] == 1
    assert view["pending"] == ["beta"]

    # beta applies that revision, then stays on it while a newer one is set.
    two.status["fleet"] = dict(view["values"])
    assert (await _admin(hass, hass_ws_client, {"type": GET}))["result"][
        "following"
    ] == 2
    reply = await _admin(
        hass,
        hass_ws_client,
        {"type": SET, "key": "dashboard_idle_return_min", "value": 15},
    )
    view = reply["result"]
    assert two.status["fleet"] != view["values"]
    assert view["following"] == 1
    assert view["pending"] == ["beta"]

    # A panel whose settings cannot be read has not confirmed either.
    one.values_outcome = "refused"
    view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]
    assert view["following"] == 0
    assert view["pending"] == ["alpha", "beta"]
    assert view["read"] == 1
    one.stop()
    two.stop()


async def test_reset_asks_the_panel_to_drop_its_own_value(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    # Seeded first, so the notice below comes from the reset.
    assert (await _admin(hass, hass_ws_client, {"type": GET}))["result"]["seeded"]
    topics: list[str | None] = []
    async_dispatcher_connect(
        hass, SIGNAL_SIDEBAR, lambda _e, topic: topics.append(topic)
    )
    reply = await _admin(
        hass,
        hass_ws_client,
        {"type": RESET, "entry_id": entry.entry_id, "key": "dashboard_theme"},
    )
    assert reply["success"], reply
    assert [e["settings"] for e in panel.ops("settings")] == [
        {"renderer_own_clear": "dashboard_theme"}
    ]
    # Other open sidebars read the card again.
    assert "renderer" in topics

    panel.settings_outcome = "refused"
    refused = await _admin(
        hass,
        hass_ws_client,
        {"type": RESET, "entry_id": entry.entry_id, "key": "dashboard_theme"},
    )
    assert refused["error"]["code"] == "renderer_reset_refused"

    bad = await _admin(
        hass,
        hass_ws_client,
        {"type": RESET, "entry_id": entry.entry_id, "key": "dashboard_zoom"},
    )
    assert not bad["success"]
    assert len(panel.ops("settings")) == 2
    panel.stop()


async def test_a_refused_delivery_is_sent_again_before_a_reset_and_on_a_repeat_save(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    shared = async_get_shared_settings(hass)
    key = "dashboard_theme"
    assert (
        await _admin(hass, hass_ws_client, {"type": SET, "key": key, "value": "Dark"})
    )["success"]
    await _settle(hass)
    assert panel.status["fleet"][key] == "Dark"
    panel.status["own"] = [key]

    # The panel refuses Light: it still holds Dark.
    panel.apply_outcome = "failed"
    await _admin(hass, hass_ws_client, {"type": SET, "key": key, "value": "Light"})
    await _settle(hass)
    assert panel.status["fleet"][key] == "Dark"

    # A Reset while it still cannot take Light keeps its own value.
    refused = await _admin(
        hass, hass_ws_client, {"type": RESET, "entry_id": entry.entry_id, "key": key}
    )
    assert refused["error"]["code"] == "renderer_reset_refused"
    assert panel.ops("settings") == []

    # Once it can, Reset first gives it Light, then clears its own value.
    panel.apply_outcome = "applied"
    reset = await _admin(
        hass, hass_ws_client, {"type": RESET, "entry_id": entry.entry_id, "key": key}
    )
    assert reset["success"], reset
    assert panel.status["fleet"][key] == "Light"
    ops = [e.get("op") for e in panel.events]
    last_apply = len(ops) - 1 - ops[::-1].index(APPLY)
    assert panel.events[last_apply]["args"]["revision"] == shared.revision
    assert last_apply < ops.index("settings")

    # Saving the same value again resends it to a panel that refused it.
    panel.apply_outcome = "failed"
    idle = "dashboard_idle_return_min"
    await _admin(hass, hass_ws_client, {"type": SET, "key": idle, "value": 5})
    await _settle(hass)
    assert panel.status["fleet"][idle] == 0
    panel.apply_outcome = "applied"
    revision = shared.revision
    await _admin(hass, hass_ws_client, {"type": SET, "key": idle, "value": 5})
    await _settle(hass)
    assert shared.revision == revision
    assert panel.status["fleet"][idle] == 5
    panel.stop()


async def test_a_refused_delivery_is_sent_again_in_session_until_the_panel_takes_it(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    shared = async_get_shared_settings(hass)
    sessions = async_get_sessions(hass)
    session = sessions.get(entry.entry_id)
    key = "dashboard_theme"
    await _admin(hass, hass_ws_client, {"type": SET, "key": key, "value": "Dark"})
    await _settle(hass)
    assert panel.status["fleet"][key] == "Dark"
    before = dict(panel.status["fleet"])
    hellos = len(panel.ops("hello"))

    # One refused delivery of Light: the panel is still on Dark, and pending.
    panel.apply_outcome = "failed"
    await _admin(hass, hass_ws_client, {"type": SET, "key": key, "value": "Light"})
    await _settle(hass)
    applies = len(panel.ops(APPLY))
    assert panel.status["fleet"] == before
    view = await _admin(hass, hass_ws_client, {"type": GET})
    assert view["result"]["pending"] == [entry.title]

    # Still refusing: sent again after 5 s, then after 10 s more.
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await _settle(hass)
    assert len(panel.ops(APPLY)) == applies + 1
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=7))
    await _settle(hass)
    assert len(panel.ops(APPLY)) == applies + 1
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=20))
    await _settle(hass)
    assert len(panel.ops(APPLY)) == applies + 2

    # Healthy again: the next resend lands, in the same session, with no save,
    # no override and no other value changed; then nothing more is sent.
    panel.apply_outcome = "applied"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=25))
    await _settle(hass)
    assert panel.status["fleet"] == {**before, key: "Light"}
    assert panel.status["own"] == []
    assert sessions.get(entry.entry_id) is session
    assert len(panel.ops("hello")) == hellos
    assert panel.ops(APPLY)[-1]["args"]["revision"] == shared.revision
    view = await _admin(hass, hass_ws_client, {"type": GET})
    assert view["result"]["pending"] == []
    assert view["result"]["following"] == 1
    sent = len(panel.ops(APPLY))
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=30))
    await _settle(hass)
    assert len(panel.ops(APPLY)) == sent

    # Taking it starts the wait again: a later refusal is resent after 5 s.
    panel.apply_outcome = "failed"
    idle = "dashboard_idle_return_min"
    await _admin(hass, hass_ws_client, {"type": SET, "key": idle, "value": 5})
    await _settle(hass)
    panel.apply_outcome = "applied"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await _settle(hass)
    assert panel.status["fleet"][idle] == 5
    panel.stop()


async def test_a_late_answer_to_an_older_revision_keeps_the_current_resend(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    sessions = async_get_sessions(hass)
    session = sessions.get(entry.entry_id)
    await _admin(
        hass, hass_ws_client, {"type": SET, "key": "dashboard_theme", "value": "Dark"}
    )
    await _settle(hass)
    answer = panel._answer
    held: list[tuple[dict[str, Any], str, Any]] = []

    async def hold_idle(event: dict[str, Any], outcome: str, result: Any) -> None:
        renderer = event.get("args", {}).get("settings", {}).get("renderer") or {}
        if (
            event.get("op") == APPLY
            and not held
            and renderer.get("dashboard_idle_return_min") == 5
        ):
            held.append((event, outcome, result))
            return
        await answer(event, outcome, result)

    # The panel takes idle 5 but its answer is held; then it refuses Light.
    panel._answer = hold_idle
    # Sent without settling: settling would wait out the held command.
    admin = await hass_ws_client(hass)
    reply = await _send(
        admin, {"type": SET, "key": "dashboard_idle_return_min", "value": 5}
    )
    assert reply["success"], reply
    await _turn(hass)
    assert held
    panel.apply_outcome = "failed"
    reply = await _send(
        admin, {"type": SET, "key": "dashboard_theme", "value": "Light"}
    )
    assert reply["success"], reply
    await _turn(hass)
    assert panel.ops(APPLY)[-1]["args"]["settings"]["renderer"]["dashboard_theme"] == (
        "Light"
    )
    # The older answer arrives after the refusal, before its command times out.
    await answer(*held[0])
    await _settle(hass)
    assert panel.status["fleet"]["dashboard_theme"] == "Dark"

    # Healthy again: the current revision is still resent and taken, in session.
    panel.apply_outcome = "applied"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await _settle(hass)
    assert panel.status["fleet"] == {
        **DEFAULTS,
        "dashboard_theme": "Light",
        "dashboard_idle_return_min": 5,
    }
    assert panel.status["own"] == []
    assert sessions.get(entry.entry_id) is session
    panel.stop()


async def test_reset_needs_a_connected_following_panel(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    reply = await _admin(
        hass,
        hass_ws_client,
        {"type": RESET, "entry_id": entry.entry_id, "key": "dashboard_theme"},
    )
    assert reply["error"]["code"] == "panel_unavailable"
    older = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, renderer_central=None
    )
    reply = await _admin(
        hass,
        hass_ws_client,
        {"type": RESET, "entry_id": entry.entry_id, "key": "dashboard_theme"},
    )
    assert reply["error"]["code"] == "panel_unavailable"
    assert older.ops("settings") == []
    older.stop()


@pytest.mark.parametrize(
    ("field", "capabilities", "follows"),
    [
        (1, ("state", "events", "management"), True),
        (None, ("state", "events", "management"), False),
        ("1", ("state", "events", "management"), False),
        (True, ("state", "events", "management"), False),
        (2, ("state", "events", "management"), False),
        (1.0, ("state", "events", "management"), False),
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
        changes["renderer_central"] = field
    reply = await _send(client, _hello(**changes))
    assert reply["success"], reply
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    assert session.renderer_central is follows


async def test_saved_settings_survive_a_restart_and_bad_ones_are_unseeded(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    from custom_components.panel_assistant.shared_settings import SharedSettings

    renderer = {**DEFAULTS, "dashboard_theme": "Ambient"}
    hass_storage[STORAGE_KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": STORAGE_KEY,
        "data": {
            "installation": "f" * 32,
            "revision": 3,
            "settings": {
                "logs": {"destination": None, "sources": {"app": 5}},
                "renderer": renderer,
            },
            "renderer_seeded_at": "2026-12-04T00:00:00+00:00",
        },
    }
    shared = SharedSettings(hass)
    await shared.async_load()
    assert shared.renderer == renderer
    assert shared.revision == 3

    hass_storage[STORAGE_KEY]["data"]["settings"]["renderer"] = {
        **DEFAULTS,
        "dashboard_idle_return_min": "10",
    }
    bad = SharedSettings(hass)
    await bad.async_load()
    assert bad.renderer is None
    # The rest of the document is still adopted.
    assert bad.revision == 3


async def test_renderer_commands_need_an_administrator(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    for message in (
        {"type": GET},
        {"type": SET, "key": "dashboard_theme", "value": "Dark"},
        {"type": RESET, "entry_id": entry.entry_id, "key": "dashboard_theme"},
    ):
        reply = await _send(client, message)
        assert reply["error"]["code"] == "unauthorized", reply


async def test_an_open_card_is_told_when_a_resend_is_taken(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """The card named the panel as waiting; it reads again once the panel is not."""
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    panel.apply_outcome = "failed"
    await _admin(
        hass, hass_ws_client, {"type": SET, "key": "dashboard_theme", "value": "Dark"}
    )
    view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]
    assert view["pending"] == [entry.title]

    topics: list[str | None] = []
    async_dispatcher_connect(
        hass, SIGNAL_SIDEBAR, lambda _e, topic: topics.append(topic)
    )
    panel.apply_outcome = "applied"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await _settle(hass)
    assert panel.status["fleet"]["dashboard_theme"] == "Dark"
    # Without this notice an open card keeps naming the panel.
    assert "renderer" in topics
    view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]
    assert view["pending"] == []
    panel.stop()
