"""Central voice settings keep every panel's wake words, in any arrival order.

Invariant: no panel that can follow the central voice settings loses a wake
word, a pipeline or the stop word it used itself, unless the owner has
changed All panels. Two panels mapping one word to different pipelines cannot
both keep theirs: the pipeline already set wins, so no panel already
following changes what a word runs.

Each stand-in behaves as the app does: holding no central settings it
reports its own, holding them it reports them as central.
"""

import asyncio
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.runtime import (
    DATA_SHARED_SETTINGS,
    async_get_shared_settings,
)
from custom_components.panel_assistant.shared_settings import (
    VOICE_SEED_DELAY,
    SharedSettings,
)
from custom_components.panel_assistant.transport_sessions import (
    async_get_sessions,
    signal_session_changed,
)
from tests.test_shared_settings import _settle
from tests.test_transport import DID, OTHER_DID, WsClientFactory
from tests.test_transport import entry as entry
from tests.test_voice_settings import (
    BUNDLED,
    THIRD_DID,
    VoicePanelStandIn,
    _card,
    _name_panels,
    _panel,
)
from tests.test_voice_settings import core as core
from tests.test_voice_settings import identities as identities
from tests.test_voice_stream import _second_entry


class App:
    """One panel's own voice settings, and its session while connected."""

    def __init__(
        self,
        name: str,
        did: str,
        active: list[str],
        pipelines: dict[str, str],
        stop_word: bool,
    ) -> None:
        self.name, self.did = name, did
        self.active, self.pipelines, self.stop_word = active, pipelines, stop_word
        self.enabled = True
        # 1 for an app that follows the central voice settings, None for one
        # that predates them.
        self.central: int | None = 1
        self.panel: VoicePanelStandIn | None = None

    @property
    def held(self) -> dict[str, Any] | None:
        """The central voice settings the panel holds: those of its last apply."""
        voices = self.panel.voices if self.panel is not None else []
        return voices[-1] if voices else None

    async def up(self, hass: HomeAssistant, ws: WsClientFactory, token: str) -> None:
        if self.panel is not None:
            self.panel.stop()
        self.panel = await _panel(
            hass,
            ws,
            token,
            did=self.did,
            stop_word=self.stop_word,
            central=self.central,
        )
        await self.report(hass)

    async def report(self, hass: HomeAssistant) -> None:
        assert self.panel is not None
        held = self.held
        if held is not None and self.central == 1:
            await self.panel.report(
                held["wake_words"],
                held["pipelines"],
                central=True,
                held=[*BUNDLED, *self.active],
                enabled=self.enabled,
            )
        else:
            await self.panel.report(self.active, self.pipelines, enabled=self.enabled)
        await _settle(hass)


def _apps() -> dict[str, App]:
    return {
        "alpha": App(
            "alpha", DID, ["okay_nabu", "hey_jarvis"], {"hey_jarvis": "pipe_a"}, False
        ),
        "beta": App(
            "beta",
            OTHER_DID,
            ["alexa", "hey_jarvis"],
            {"alexa": "pipe_x", "hey_jarvis": "pipe_b"},
            True,
        ),
        "gamma": App("gamma", THIRD_DID, ["hey_mycroft"], {}, False),
    }


ALL = ["okay_nabu", "hey_jarvis", "alexa", "hey_mycroft"]


async def test_restore_with_different_contributors(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    identities: None,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """An old central record must not hide the local words after a restore."""
    await _second_entry(hass, hass_read_only_user.id, name="beta")
    token = hass_read_only_access_token
    backup = SharedSettings(hass)
    await backup.async_load()
    beta = await _panel(hass, hass_ws_client, token, did=OTHER_DID)
    await beta.report(["okay_nabu"])
    await _settle(hass)
    await _card(hass, hass_ws_client)
    held = beta.applies[-1]["args"]
    assert held["settings"]["voice"]["wake_words"] == ["okay_nabu"]
    beta.stop()
    await beta.ws.close()
    await _settle(hass)

    # Restore the pre-seed backup and reach the same revision with alpha alone.
    hass.data[DOMAIN][DATA_SHARED_SETTINGS] = backup
    alpha = await _panel(hass, hass_ws_client, token)
    await alpha.report(["okay_nabu"])
    await _settle(hass)
    await _card(hass, hass_ws_client)
    assert backup.revision == held["revision"]
    assert backup.voice == held["settings"]["voice"]
    beta = await _panel(
        hass,
        hass_ws_client,
        token,
        did=OTHER_DID,
        offer={key: held[key] for key in ("id", "revision")},
    )
    assert beta.voices == [None]
    await beta.report(["alexa"])
    await _settle(hass)
    assert beta.voices[-1]["wake_words"] == ["okay_nabu", "alexa"]
    assert alpha.voices[-1] == beta.voices[-1]
    alpha.stop()
    beta.stop()


@pytest.mark.parametrize("during", ["arrival", "edit", "reconnect", "missing stop"])
async def test_reports_during_a_stop_word_read(
    during: str,
    hass: HomeAssistant,
    entry: MockConfigEntry,
    identities: None,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """Only a complete, current report can move a panel off its local settings."""
    other = await _second_entry(hass, hass_read_only_user.id)
    _name_panels(hass)
    token = hass_read_only_access_token
    alpha = await _panel(hass, hass_ws_client, token)
    beta = await _panel(hass, hass_ws_client, token, did=OTHER_DID)
    await alpha.report(["okay_nabu"])
    await _settle(hass)
    due = dt_util.utcnow() + timedelta(seconds=VOICE_SEED_DELAY + 1)
    if during != "arrival":
        async_fire_time_changed(hass, due)
        await _settle(hass)

    # Hold the first config.values reply, leaving both WebSockets free.
    waiting = alpha if during == "arrival" else beta
    send = waiting.ws.send_json_auto_id
    reply: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()

    async def hold(message: dict[str, Any]) -> Any:
        if not reply.done() and "settings" in message.get("result", {}):
            reply.set_result(message)
            return None
        return await send(message)

    with patch.object(waiting.ws, "send_json_auto_id", hold):
        if during == "arrival":
            async_fire_time_changed(hass, due)
        else:
            await beta.report(["hey_jarvis"], {"hey_jarvis": "old"})
        async with asyncio.timeout(5):
            answer = await reply
    if during == "reconnect":
        beta.stop()
        beta = await _panel(hass, hass_ws_client, token, did=OTHER_DID)
        assert not any(beta.voices)
    if during == "missing stop":
        answer["result"]["settings"] = {}
        await send(answer)
        await _settle(hass)
        assert not any(beta.voices)
        assert alpha.voices[-1]["wake_words"] == ["okay_nabu"]
    beta.stop_word = True
    reported = asyncio.Event()

    @callback
    def changed() -> None:
        session = async_get_sessions(hass).get(other.entry_id)
        if session and session.voice and session.voice.active == ("alexa",):
            reported.set()

    remove = async_dispatcher_connect(
        hass, signal_session_changed(other.entry_id), changed
    )
    try:
        await beta.report(["alexa"], {"alexa": "new"})
        async with asyncio.timeout(5):
            await reported.wait()
    finally:
        remove()
    if during in ("arrival", "edit"):
        await send(answer)
    await _settle(hass)
    alpha.stop()
    beta.stop()
    expected = {
        "wake_words": ["okay_nabu", "alexa"],
        "pipelines": {"alexa": "new"},
        "stop_word": True,
    }
    assert async_get_shared_settings(hass).voice == expected
    assert alpha.voices[-1] == beta.voices[-1] == expected
    assert all(voice is None or voice == expected for voice in beta.voices)


# id: (steps, the central voice settings at the end, words whose pipeline a
# panel gave up for the one already set, panels that arrived after the
# owner's change and so follow it instead of adding their own).
CASES: dict[
    str, tuple[list[tuple[str, ...]], dict[str, Any], set[tuple[str, str]], set[str]]
] = {
    "all at once": (
        [("up", "alpha"), ("up", "beta"), ("up", "gamma"), ("seed",)],
        # Seeded together: in the panels' name order, alpha's pipeline first.
        {
            "wake_words": ALL,
            "pipelines": {"hey_jarvis": "pipe_a", "alexa": "pipe_x"},
            "stop_word": True,
        },
        {("beta", "hey_jarvis")},
        set(),
    ),
    "one at a time over restarts": (
        [
            ("seed",),
            ("up", "alpha"),
            ("restart",),
            ("up", "alpha"),
            ("up", "beta"),
            ("restart",),
            ("up", "alpha"),
            ("up", "beta"),
            ("up", "gamma"),
        ],
        {
            "wake_words": ALL,
            "pipelines": {"hey_jarvis": "pipe_a", "alexa": "pipe_x"},
            "stop_word": True,
        },
        {("beta", "hey_jarvis")},
        set(),
    ),
    "the other panel first": (
        [("seed",), ("up", "beta"), ("up", "alpha"), ("up", "gamma")],
        # beta's pipeline for hey_jarvis was set first, so it stays.
        {
            "wake_words": ["alexa", "hey_jarvis", "okay_nabu", "hey_mycroft"],
            "pipelines": {"hey_jarvis": "pipe_b", "alexa": "pipe_x"},
            "stop_word": True,
        },
        {("alpha", "hey_jarvis")},
        set(),
    ),
    "one offline for days": (
        [("seed",), ("up", "alpha"), ("up", "beta"), ("days",), ("up", "gamma")],
        {
            "wake_words": ALL,
            "pipelines": {"hey_jarvis": "pipe_a", "alexa": "pipe_x"},
            "stop_word": True,
        },
        {("beta", "hey_jarvis")},
        set(),
    ),
    "one never updated": (
        [("old", "gamma"), ("seed",), ("up", "alpha"), ("up", "gamma"), ("up", "beta")],
        {
            "wake_words": ["okay_nabu", "hey_jarvis", "alexa"],
            "pipelines": {"hey_jarvis": "pipe_a", "alexa": "pipe_x"},
            "stop_word": True,
        },
        {("beta", "hey_jarvis")},
        set(),
    ),
    "one with voice off until later": (
        [
            ("off", "gamma"),
            ("seed",),
            ("up", "alpha"),
            ("up", "gamma"),
            ("up", "beta"),
            ("on", "gamma"),
        ],
        {
            "wake_words": ALL,
            "pipelines": {"hey_jarvis": "pipe_a", "alexa": "pipe_x"},
            "stop_word": True,
        },
        {("beta", "hey_jarvis")},
        set(),
    ),
    "an owner change between arrivals": (
        [("seed",), ("up", "alpha"), ("owner",), ("up", "beta"), ("up", "gamma")],
        {"wake_words": ["okay_nabu"], "pipelines": {}, "stop_word": False},
        set(),
        {"beta", "gamma"},
    ),
}


@pytest.mark.parametrize("case", list(CASES))
async def test_no_panel_loses_its_wake_words_whatever_the_arrival_order(
    case: str,
    hass: HomeAssistant,
    entry: MockConfigEntry,
    identities: None,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    steps, expected, gave_up, after_owner = CASES[case]
    await _second_entry(hass, hass_read_only_user.id, name="beta")
    await _second_entry(hass, hass_read_only_user.id, did=THIRD_DID, name="gamma")
    _name_panels(hass)
    apps = _apps()
    token = hass_read_only_access_token
    for step, *name in steps:
        app = apps[name[0]] if name else None
        if step == "up":
            await app.up(hass, hass_ws_client, token)
        elif step == "seed":
            async_fire_time_changed(
                hass, dt_util.utcnow() + timedelta(seconds=VOICE_SEED_DELAY + 1)
            )
            await _settle(hass)
        elif step == "days":
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(days=3))
            await _settle(hass)
        elif step == "restart":
            # Home Assistant writes the Store as it stops and reads it at start;
            # the panels reconnect afterwards.
            for each in apps.values():
                if each.panel is not None:
                    each.panel.stop()
                    each.panel = None
            await async_get_shared_settings(hass)._async_save()
            shared = SharedSettings(hass)
            await shared.async_load()
            hass.data[DOMAIN][DATA_SHARED_SETTINGS] = shared
        elif step == "owner":
            reply = await _card(
                hass,
                hass_ws_client,
                type="panel_assistant/voice/set",
                wake_words=["okay_nabu"],
            )
            assert reply["success"], reply
        elif step == "old":
            app.central = None
        elif step == "off":
            app.enabled = False
        elif step == "on":
            app.enabled = True
            await app.report(hass)
    # Each panel reports what it now holds, as the app does after an apply.
    for each in apps.values():
        if each.panel is not None:
            await each.report(hass)

    shared = async_get_shared_settings(hass)
    voice = shared.voice
    assert voice == expected
    for each in apps.values():
        assert each.panel is not None
        if each.central is None:
            # An app that cannot follow them is never sent them; it keeps its own.
            assert all(held is None for held in each.panel.voices)
            continue
        # Every following panel is sent the settings and holds them.
        assert each.held == voice, each.name
        if each.name in after_owner:
            # The owner's change wins: a later panel is sent it at its hello
            # and adds nothing, whatever it used itself.
            assert each.panel.voices[0] == voice, each.name
            assert not set(each.active) <= set(voice["wake_words"]), each.name
            continue
        if ("owner",) in steps:
            # The owner removed some of what a panel added before the change.
            continue
        # The invariant: nothing the panel used itself is lost.
        assert set(each.active) <= set(voice["wake_words"]), each.name
        assert voice["stop_word"] or not each.stop_word, each.name
        for word, pipeline in each.pipelines.items():
            if (each.name, word) not in gave_up:
                assert voice["pipelines"].get(word) == pipeline, (each.name, word)
    for each in apps.values():
        if each.panel is not None:
            each.panel.stop()


async def test_a_panel_with_voice_off_is_sent_nothing_until_it_has_added_its_own(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    identities: None,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    await _second_entry(hass, hass_read_only_user.id, name="beta")
    _name_panels(hass)
    apps = _apps()
    alpha, beta = apps["alpha"], apps["beta"]
    beta.enabled = False
    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(seconds=VOICE_SEED_DELAY + 1)
    )
    await alpha.up(hass, hass_ws_client, hass_read_only_access_token)
    await beta.up(hass, hass_ws_client, hass_read_only_access_token)
    shared = async_get_shared_settings(hass)
    seeded = {
        "wake_words": ["okay_nabu", "hey_jarvis"],
        "pipelines": {"hey_jarvis": "pipe_a"},
        "stop_word": False,
    }
    assert shared.voice == seeded
    # Its own words stay in force for when voice is turned on again.
    assert beta.held is None
    # Saved, so a restart withholds them too.
    data = shared._data()["settings"]["voice"]
    assert data["growing"] is True
    assert data["contributed"] == [entry.entry_id]
    alpha.panel.stop()
    beta.panel.stop()


@pytest.mark.parametrize(
    ("active", "stop_word"),
    [
        pytest.param(["hey_jarvis"], False, id="same words as the household"),
        # The app's own defaults: what a new panel reports when nobody has
        # chosen a wake word or a stop word on it.
        pytest.param(["okay_nabu"], True, id="app defaults"),
    ],
)
async def test_a_panel_added_after_the_seed_gives_the_others_no_wake_word(
    active: list[str],
    stop_word: bool,
    hass: HomeAssistant,
    entry: MockConfigEntry,
    identities: None,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """A new panel takes the household's wake words and changes no other panel."""
    token = hass_read_only_access_token
    household = {"wake_words": ["hey_jarvis"], "pipelines": {}, "stop_word": False}
    _name_panels(hass)
    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(seconds=VOICE_SEED_DELAY + 1)
    )
    alpha = App("alpha", DID, ["hey_jarvis"], {}, False)
    await alpha.up(hass, hass_ws_client, token)
    await alpha.report(hass)
    assert alpha.held == household

    # Later the owner adds another panel, and it connects.
    await _second_entry(hass, hass_read_only_user.id, name="beta")
    _name_panels(hass)
    beta = App("beta", OTHER_DID, active, {}, stop_word)
    await beta.up(hass, hass_ws_client, token)
    await alpha.report(hass)
    await beta.report(hass)

    card = (await _card(hass, hass_ws_client))["result"]
    alpha_held, beta_held = alpha.held, beta.held
    alpha.panel.stop()
    beta.panel.stop()
    assert alpha_held == household
    assert beta_held == household
    assert {key: card[key] for key in household} == household
