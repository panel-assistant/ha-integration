"""Central voice settings: seeded from panels, then followed by every one that can.

Driven through the real callers: panel hellos and voice reports on the Home
Assistant WebSocket, the All panels Voice card's commands and the timer after
start.
"""

import asyncio
import base64
from dataclasses import replace
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.runtime import async_get_shared_settings
from custom_components.panel_assistant.shared_settings import (
    STORAGE_KEY,
    VOICE_SEED_DELAY,
    VoicePanel,
    seed_voice,
)
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from custom_components.panel_assistant.wake_words import SharedWakeWord
from tests.test_gestures import GESTURE_EVENT
from tests.test_shared_settings import APPLY, StandIn, _settle
from tests.test_transport import (
    DID,
    HEALTH,
    OTHER_DID,
    WsClientFactory,
    _hello,
    _send,
)
from tests.test_transport import entry as entry
from tests.test_voice_stream import _second_entry
from tests.test_wake_words import MANIFEST, MODEL

THIRD_DID = "f" * 64
FOLLOWS = ("state", "management", "voice")
BUNDLED = {
    "okay_nabu": "Okay Nabu",
    "hey_jarvis": "Hey Jarvis",
    "alexa": "Alexa",
    "hey_mycroft": "Hey Mycroft",
}


@pytest.fixture(autouse=True)
async def core(hass: HomeAssistant) -> None:
    """Home Assistant's own integration, which the Assist stack depends on."""
    assert await async_setup_component(hass, "homeassistant", {})


@pytest.fixture
def identities() -> Any:
    """Each panel confirms its own identity whenever asked, even later."""

    async def health(client: Any) -> Any:
        address = str(client.address.stored_value)
        for name, did in (("beta", OTHER_DID), ("gamma", THIRD_DID)):
            if name in address:
                return replace(HEALTH, discovery_id=did)
        return HEALTH

    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
        health,
    ):
        yield


def _name_panels(hass: HomeAssistant) -> None:
    """Name each panel's device after its entry, as an owner would."""
    devices = dr.async_get(hass)
    for each in hass.config_entries.async_entries(DOMAIN):
        device = devices.async_get_device_by_identifier(
            (DOMAIN, each.entry_id), each.entry_id
        )
        if device is not None:
            devices.async_update_device(device.id, name_by_user=each.title)


class VoicePanelStandIn(StandIn):
    """A panel that also answers its setting values, with its own stop word."""

    def __init__(self, ws: Any, token: str, stop_word: bool | None) -> None:
        self.stop_word = stop_word
        super().__init__(ws, token)

    async def _run(self) -> None:
        while True:
            message = await self.ws.receive_json()
            if message.get("type") != "event":
                continue
            event = message["event"]
            self.events.append(event)
            op = event.get("op")
            if op == APPLY and self.answer == "applied":
                fields = {
                    "outcome": "applied",
                    "result": {
                        "id": event["args"]["id"],
                        "revision": event["args"]["revision"],
                    },
                }
            elif op == "config.values":
                settings = (
                    {}
                    if self.stop_word is None
                    else {"voice_stop_word": self.stop_word}
                )
                fields = {"outcome": "applied", "result": {"settings": settings}}
            elif "command_id" in event and op != APPLY:
                # Anything else Panel Assistant asks (its facts) is taken.
                fields = {"outcome": "applied", "result": {}}
            else:
                continue
            await self.ws.send_json_auto_id(
                {
                    "type": "panel_assistant/command_result",
                    "session": self.token,
                    "command_id": event["command_id"],
                    **fields,
                }
            )

    @property
    def voices(self) -> list[dict[str, Any] | None]:
        """The voice settings each apply carried; None for an apply without."""
        return [e["args"]["settings"].get("voice") for e in self.applies]

    async def report(
        self,
        active: list[str],
        pipelines: dict[str, str] | None = None,
        *,
        central: bool = False,
        missing: list[str] | None = None,
        held: list[str] | None = None,
        enabled: bool = True,
    ) -> None:
        words = held if held is not None else [*BUNDLED, *active]
        await self.ws.send_json_auto_id(
            {
                "type": "panel_assistant/voice_configuration",
                "session": self.token,
                "enabled": enabled,
                "wake_words": [
                    {"id": word, "wake_word": BUNDLED.get(word, word.title())}
                    for word in dict.fromkeys(words)
                    if word not in (missing or [])
                ],
                "active": active,
                "pipelines": pipelines or {},
                "central": central,
                "missing": missing or [],
            }
        )


async def _panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    token: str,
    *,
    did: str = DID,
    capabilities: tuple[str, ...] = FOLLOWS,
    gestures: bool = False,
    stop_word: bool | None = False,
    central: Any = 1,
    offer: dict[str, Any] | None = None,
) -> VoicePanelStandIn:
    client = await hass_ws_client(hass, token)
    hello = _hello(
        did=did, capabilities=list(capabilities), shared_settings=offer or {}
    )
    if gestures:
        hello["channels"].append(GESTURE_EVENT)
        hello["capabilities"].append("events")
    if central is not None:
        # The hello field of an app that follows the central voice settings.
        hello["voice_central"] = central
    reply = await _send(client, hello)
    assert reply["success"], reply
    assert set(capabilities) <= set(reply["result"]["capabilities"]), reply
    panel = VoicePanelStandIn(client, reply["result"]["session"], stop_word)
    await _settle(hass)
    return panel


async def _card(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, **message: Any
) -> dict[str, Any]:
    admin = await hass_ws_client(hass)
    message.setdefault("type", "panel_assistant/voice")
    reply = await _send(admin, message)
    await _settle(hass)
    return reply


def test_the_seeding_policy_is_the_union_of_what_panels_use() -> None:
    voice, differed = seed_voice(
        [
            VoicePanel("b", "Study", ("nocturna", "okay_nabu"), {}, False),
            VoicePanel(
                "a",
                "Hallway",
                ("okay_nabu", "hey_home_assistant"),
                {"okay_nabu": "p1"},
                None,
            ),
            VoicePanel("c", "Kitchen", ("okay_nabu",), {"okay_nabu": "p2"}, True),
        ]
    )
    assert voice == {
        # In the panels' name order, each word once.
        "wake_words": ["okay_nabu", "hey_home_assistant", "nocturna"],
        "pipelines": {"okay_nabu": "p1"},
        "stop_word": True,
    }
    assert differed == {
        "a": {"panel": "Hallway", "gains": ["nocturna"], "loses": []},
        "b": {"panel": "Study", "gains": ["hey_home_assistant"], "loses": []},
        "c": {
            "panel": "Kitchen",
            "gains": ["hey_home_assistant", "nocturna"],
            "loses": [],
        },
    }
    # No panel listening for anything seeds nothing.
    assert seed_voice([VoicePanel("a", "Hallway", (), {}, True)]) == (None, {})
    assert seed_voice([]) == (None, {})


async def test_the_cards_first_read_seeds_and_every_following_panel_takes_it(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    await _second_entry(hass, hass_read_only_user.id, name="beta")
    await _second_entry(hass, hass_read_only_user.id, did=THIRD_DID, name="gamma")
    _name_panels(hass)
    alpha = await _panel(hass, hass_ws_client, hass_read_only_access_token)
    beta = await _panel(
        hass, hass_ws_client, hass_read_only_access_token, did=OTHER_DID, stop_word=True
    )
    # An app that cannot follow central voice settings: it states no
    # voice_central version this Panel Assistant knows.
    gamma = await _panel(
        hass, hass_ws_client, hass_read_only_access_token, did=THIRD_DID, central=2
    )
    await alpha.report(["nocturna", "okay_nabu"], {"nocturna": "pipe_n"})
    await beta.report(["alexa"])
    await gamma.report(["hey_jarvis"])
    await _settle(hass)
    shared = async_get_shared_settings(hass)
    revision = shared.revision
    # Unseeded: no panel was sent voice settings, so each keeps its own.
    assert shared.voice is None
    for panel in (alpha, beta, gamma):
        assert panel.voices and all(voice is None for voice in panel.voices)

    reply = await _card(hass, hass_ws_client)

    assert reply["success"], reply
    view = reply["result"]
    expected = {
        "wake_words": ["nocturna", "okay_nabu", "alexa"],
        "pipelines": {"nocturna": "pipe_n"},
        "stop_word": True,
    }
    assert view["seeded"] is True
    assert {k: view[k] for k in expected} == expected
    assert shared.voice == expected
    assert shared.revision == revision + 1
    # Delivered in the session, to the panels that follow; nobody reconnects.
    assert alpha.voices[-1] == expected
    assert beta.voices[-1] == expected
    assert gamma.applies[-1]["args"]["revision"] == revision + 1
    assert gamma.voices[-1] is None
    for panel in (alpha, beta, gamma):
        assert panel.closed == []
    assert view["status"]["cannot_follow"] == ["gamma"]
    assert view["status"]["microphones"] == 3
    # Which panels listened for other words, by name, once.
    assert [(row["panel"], row["gains"]) for row in view["differed"]] == [
        ("alpha", ["Alexa"]),
        ("beta", ["Nocturna", "Okay Nabu"]),
    ]
    assert "nocturna" in [word["id"] for word in view["words"]]

    # Following panels report the central values; the card says so.
    await alpha.report(expected["wake_words"], expected["pipelines"], central=True)
    await beta.report(
        expected["wake_words"], central=True, missing=["nocturna", "alexa"]
    )
    await _settle(hass)
    view = (await _card(hass, hass_ws_client))["result"]
    assert view["status"]["following"] == ["alpha", "beta"]
    # Nothing can send the panel a word Panel Assistant keeps no copy of.
    assert view["status"]["installing"] == [{"panel": "beta", "words": ["Alexa"]}]
    assert view["status"]["no_copy"] == [{"panel": "beta", "words": ["Nocturna"]}]
    # Panel Assistant keeps no copy of the seeded community word, so the card
    # still offers it: adding it is how the panel missing it gets one.
    assert "nocturna" in [row["id"] for row in view["community"]]
    # The satellite lists only the words the panel can listen for now.
    beta_voice = (
        async_get_sessions(hass)
        .get(
            next(
                e.entry_id
                for e in hass.config_entries.async_entries("panel_assistant")
                if e.title == "beta"
            )
        )
        .voice
    )
    assert beta_voice.listening == ("okay_nabu",)

    # Dismissed once, the notice stays gone; nothing is sent for it.
    sent = len(alpha.applies)
    dismissed = await _card(hass, hass_ws_client, type="panel_assistant/voice/dismiss")
    assert dismissed["result"]["differed"] == []
    assert len(alpha.applies) == sent

    # A word Panel Assistant keeps is on its way, unless its copy is one it
    # does not send.
    added = await _card(
        hass,
        hass_ws_client,
        type="panel_assistant/voice/import",
        name="hey_pickle.json",
        manifest=MANIFEST,
        model=base64.b64encode(MODEL).decode(),
    )
    assert added["success"], added
    await beta.report(expected["wake_words"], central=True, missing=["hey_pickle"])
    await _settle(hass)
    row = {"panel": "beta", "words": ["Hey Pickle"]}
    status = (await _card(hass, hass_ws_client))["result"]["status"]
    assert (status["installing"], status["no_copy"]) == ([row], [])
    with patch.object(SharedWakeWord, "installable", False):
        status = (await _card(hass, hass_ws_client))["result"]["status"]
    assert (status["installing"], status["no_copy"]) == ([], [row])
    for panel in (alpha, beta, gamma):
        panel.stop()


async def test_a_restart_with_no_panels_seeds_from_the_first_and_the_rest_follow(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    identities: None,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    await _second_entry(hass, hass_read_only_user.id, name="beta")
    _name_panels(hass)
    shared = async_get_shared_settings(hass)
    # Ten minutes after start with no panel connected: nothing to seed from.
    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(seconds=VOICE_SEED_DELAY + 1)
    )
    await _settle(hass)
    assert shared.voice is None

    alpha = await _panel(hass, hass_ws_client, hass_read_only_access_token)
    await alpha.report(["okay_nabu", "hey_jarvis"], {"hey_jarvis": "pipe_j"})
    await _settle(hass)
    # The first panel to report seeds; it already uses these, so it differed in nothing.
    seeded = {
        "wake_words": ["okay_nabu", "hey_jarvis"],
        "pipelines": {"hey_jarvis": "pipe_j"},
        "stop_word": False,
    }
    assert shared.voice == seeded
    assert alpha.voices[-1] == seeded

    # A later panel keeps its own until it has reported them, then adds them.
    beta = await _panel(
        hass, hass_ws_client, hass_read_only_access_token, did=OTHER_DID, stop_word=True
    )
    assert beta.voices == [None]
    await beta.report(["alexa"])
    await _settle(hass)
    grown = {
        "wake_words": ["okay_nabu", "hey_jarvis", "alexa"],
        "pipelines": {"hey_jarvis": "pipe_j"},
        "stop_word": True,
    }
    assert shared.voice == grown
    assert alpha.voices[-1] == grown
    assert beta.voices[-1] == grown
    # What it changes for that panel is shown, as for the panels seeded from.
    assert [
        (row["panel"], row["gains"], row["loses"]) for row in shared.voice_differed
    ] == [("beta", ["okay_nabu", "hey_jarvis"], [])]
    alpha.stop()
    beta.stop()


@pytest.mark.parametrize("late", [False, True], ids=["initial", "late"])
async def test_a_panel_stays_local_until_all_its_words_fit(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    identities: None,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    late: bool,
) -> None:
    await _second_entry(hass, hass_read_only_user.id, name="beta")
    _name_panels(hass)
    alpha = await _panel(hass, hass_ws_client, hass_read_only_access_token)
    first = [f"alpha_{i}" for i in range(17)]
    second = [f"beta_{i}" for i in range(16)]
    await alpha.report(first)
    await _settle(hass)
    if late:
        await _card(hass, hass_ws_client)
    beta = await _panel(
        hass, hass_ws_client, hass_read_only_access_token, did=OTHER_DID
    )
    await beta.report(second)
    await _settle(hass)
    if not late:
        await _card(hass, hass_ws_client)

    assert alpha.voices[-1] is not None
    assert beta.voices and all(voice is None for voice in beta.voices)

    # With one fewer active word the union fits the 32-word wire limit.
    await beta.report(second[:-1])
    await _settle(hass)
    applied = beta.voices[-1]
    assert applied is not None
    assert applied["wake_words"] == first + second[:-1]
    assert alpha.voices[-1] == applied
    alpha.stop()
    beta.stop()


async def test_a_panel_reporting_before_the_delay_seeds_nothing(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    alpha = await _panel(hass, hass_ws_client, hass_read_only_access_token)
    await alpha.report(["okay_nabu"])
    await _settle(hass)
    shared = async_get_shared_settings(hass)
    assert shared.voice is None
    # At ten minutes, the panel already connected seeds the settings.
    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(seconds=VOICE_SEED_DELAY + 1)
    )
    await _settle(hass)
    assert shared.voice == {
        "wake_words": ["okay_nabu"],
        "pipelines": {},
        "stop_word": False,
    }
    assert alpha.voices[-1] == shared.voice
    alpha.stop()


@pytest.fixture
def seeded_store(hass_storage: dict[str, Any]) -> dict[str, Any]:
    """Voice settings Panel Assistant seeded before a restart."""
    voice = {"wake_words": ["alexa"], "pipelines": {"alexa": "p"}, "stop_word": True}
    hass_storage[STORAGE_KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": STORAGE_KEY,
        "data": {
            "installation": "f" * 32,
            "revision": 4,
            "settings": {
                "logs": {"destination": None, "sources": {"app": 5}},
                "voice": voice
                | {"seeded_at": "2026-12-04T00:00:00+00:00", "differed": {}},
            },
        },
    }
    return voice


async def test_seeded_settings_reach_the_first_panel_after_a_restart_unchanged(
    hass: HomeAssistant,
    seeded_store: dict[str, Any],
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    alpha = await _panel(
        hass, hass_ws_client, hass_read_only_access_token, gestures=True
    )
    shared = async_get_shared_settings(hass)
    assert alpha.voices == [seeded_store]
    await alpha.report(["okay_nabu"])
    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(seconds=VOICE_SEED_DELAY + 1)
    )
    await _settle(hass)
    # Never seeded again.
    assert shared.voice == seeded_store
    assert shared.revision == 4

    # Every later apply, whatever changed, carries the voice settings: a panel
    # drops its central record when an apply has none.
    admin = await hass_ws_client(hass)
    reply = await _send(
        admin,
        {"type": "panel_assistant/gestures/set", "trigger": "wave", "action": "wake"},
    )
    assert reply["success"], reply
    await _settle(hass)
    assert alpha.applies[-1]["args"]["revision"] == 5
    assert alpha.voices[-1] == seeded_store
    alpha.stop()


async def test_the_card_sets_words_pipelines_and_the_stop_word(
    hass: HomeAssistant,
    seeded_store: dict[str, Any],
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    alpha = await _panel(hass, hass_ws_client, hass_read_only_access_token)
    shared = async_get_shared_settings(hass)

    reply = await _card(
        hass,
        hass_ws_client,
        type="panel_assistant/voice/set",
        wake_words=["alexa", "hey_jarvis"],
    )
    assert reply["result"]["wake_words"] == ["alexa", "hey_jarvis"]
    reply = await _card(
        hass,
        hass_ws_client,
        type="panel_assistant/voice/set",
        wake_word="hey_jarvis",
        pipeline="pipe_j",
    )
    assert reply["result"]["pipelines"] == {"alexa": "p", "hey_jarvis": "pipe_j"}
    reply = await _card(
        hass, hass_ws_client, type="panel_assistant/voice/set", stop_word=False
    )
    assert shared.voice == {
        "wake_words": ["alexa", "hey_jarvis"],
        "pipelines": {"alexa": "p", "hey_jarvis": "pipe_j"},
        "stop_word": False,
    }
    assert alpha.voices[-1] == shared.voice
    assert shared.revision == 7

    # The preferred pipeline is a blank choice; it leaves the map.
    await _card(
        hass,
        hass_ws_client,
        type="panel_assistant/voice/set",
        wake_word="alexa",
        pipeline="",
    )
    assert shared.voice["pipelines"] == {"hey_jarvis": "pipe_j"}

    # Every panel needs a word; the same values again are no change.
    refused = await _card(
        hass, hass_ws_client, type="panel_assistant/voice/set", wake_words=[]
    )
    assert refused["error"]["code"] == "last_wake_word"
    refused = await _card(
        hass,
        hass_ws_client,
        type="panel_assistant/voice/set",
        wake_word="okay_nabu",
        pipeline="x",
    )
    assert refused["error"]["code"] == "invalid_voice"
    revision = shared.revision
    await _card(hass, hass_ws_client, type="panel_assistant/voice/set", stop_word=False)
    assert shared.revision == revision
    alpha.stop()


async def test_words_chosen_and_dropped_at_once_all_apply(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
) -> None:
    shared = async_get_shared_settings(hass)
    # Two words, so the drop is allowed whichever change arrives first.
    await _card(
        hass,
        hass_ws_client,
        type="panel_assistant/voice/set",
        wake_words=["alexa", "hey_mycroft"],
    )
    before = shared.revision

    # Each change is one word, applied to the words kept when it arrives, so
    # changes sent from the same older view do not undo one another.
    replies = await asyncio.gather(
        _card(
            hass, hass_ws_client, type="panel_assistant/voice/set", enable="hey_jarvis"
        ),
        _card(
            hass, hass_ws_client, type="panel_assistant/voice/set", enable="okay_nabu"
        ),
        _card(hass, hass_ws_client, type="panel_assistant/voice/set", disable="alexa"),
    )

    assert all(reply["success"] for reply in replies), replies
    assert set(shared.voice["wake_words"]) == {"hey_jarvis", "hey_mycroft", "okay_nabu"}
    # Every view names the revision it shows; a later one is never lower.
    revisions = [reply["result"]["revision"] for reply in replies]
    assert min(revisions) > before
    assert max(revisions) == shared.revision
    # Dropping the last word is refused, as a whole list without one is.
    for word in ("hey_mycroft", "okay_nabu"):
        await _card(
            hass, hass_ws_client, type="panel_assistant/voice/set", disable=word
        )
    refused = await _card(
        hass, hass_ws_client, type="panel_assistant/voice/set", disable="hey_jarvis"
    )
    assert refused["error"]["code"] == "last_wake_word"
    assert shared.voice["wake_words"] == ["hey_jarvis"]


async def test_voice_commands_need_an_administrator(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    for message in (
        {"type": "panel_assistant/voice"},
        {"type": "panel_assistant/voice/set", "stop_word": True},
        {"type": "panel_assistant/voice/add", "wake_word": "nocturna"},
        {"type": "panel_assistant/voice/remove", "wake_word": "nocturna"},
        {"type": "panel_assistant/voice/dismiss"},
        {
            "type": "panel_assistant/voice/import",
            "name": "a.json",
            "manifest": "{}",
            "model": "AA==",
        },
    ):
        reply = await _send(client, message)
        assert reply["error"]["code"] == "unauthorized", message
    assert async_get_shared_settings(hass).voice is None


async def test_with_no_panel_to_seed_from_the_card_is_unseeded_until_a_choice(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
) -> None:
    view = (await _card(hass, hass_ws_client))["result"]
    assert view["seeded"] is False
    assert view["visible"] is False
    assert [word["id"] for word in view["words"]] == list(
        ["okay_nabu", "hey_jarvis", "hey_mycroft", "alexa"]
    )
    assert {row["id"] for row in view["community"]} >= {"nocturna", "hey_donut"}
    chosen = await _card(
        hass, hass_ws_client, type="panel_assistant/voice/set", wake_words=["alexa"]
    )
    assert chosen["result"]["seeded"] is True
    assert async_get_shared_settings(hass).voice == {
        "wake_words": ["alexa"],
        "pipelines": {},
        "stop_word": True,
    }
