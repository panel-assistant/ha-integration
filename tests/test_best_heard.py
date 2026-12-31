"""One panel of an area answers a wake word: the one that heard it best."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from homeassistant.components.assist_pipeline.const import DATA_LAST_WAKE_UP
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import best_heard

from .test_transport import DID, OTHER_DID, WsClientFactory, _receive
from .test_voice import (  # noqa: F401  (fixtures)
    FakePipeline,
    Panel,
    _hello,
    _satellite,
    entry,
    pipeline,
)
from .test_voice_stream import _second_entry

THIRD_DID = "f" * 64
FEATURE = "wake_claim_v1"
ANSWERED_ELSEWHERE = "duplicate_wake_up_detected"
MICROPHONE_MUTE = {
    "channel": "microphone_mute",
    "platform": "switch",
    "translation_key": "microphone_mute",
    "unique_suffix": "microphone_mute",
    "commandable": True,
}


class HearingPanel(Panel):
    """A panel that takes part, with the wake words it was told it shares."""

    def __init__(self, client: Any, hello: dict[str, Any], satellite: str) -> None:
        super().__init__(client, hello)
        self.satellite = satellite
        self.shared: list[list[str]] = []

    async def receive(self) -> dict[str, Any]:
        while True:
            message = await super().receive()
            event = message.get("event") or {}
            if event.get("kind") != "voice_shared_wake_words":
                return message
            assert message["id"] == self.subscription
            self.shared.append(event["wake_words"])

    async def told(self) -> list[list[str]]:
        """Every shared-words event so far."""
        await self.send({"type": "panel_assistant/voice_played", "session": self.token})
        return self.shared

    async def hears(
        self,
        level: float | None,
        score: float = 0.98,
        word: str = "okay_nabu",
        **fields: Any,
    ) -> int:
        """Send the turn a wake word starts; without a level, as a panel alone does."""
        claim = (
            {} if level is None else {"wake_claim": {"level": level, "score": score}}
        )
        run = {
            "type": "panel_assistant/voice_run",
            "session": self.token,
            "wake_word_id": word,
            **claim,
            **fields,
        }
        await self.client.send_json_auto_id(run)
        return int(run["id"])

    async def mute(self, muted: bool) -> None:
        """Report the owner's microphone mute, as the panel does when it changes."""
        state = {"channel": "microphone_mute", "state": "known", "value": muted}
        report = await self.send(
            {
                "type": "panel_assistant/report_state",
                "session": self.token,
                "sync": "delta",
                "observations": [state],
            }
        )
        assert not report["result"]["rejected"], report

    async def verdict(self) -> bool:
        """Whether Home Assistant lets this panel answer."""
        async with asyncio.timeout(5):
            while True:
                reply = await self.receive()
                if reply["type"] == "result":
                    break
        if not reply["success"]:
            assert reply["error"]["code"] == ANSWERED_ELSEWHERE, reply
        return bool(reply["success"])


type AddPanel = Callable[..., Awaitable[HearingPanel]]


@pytest.fixture
async def add_panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
    pipeline: FakePipeline,  # noqa: F811
) -> AddPanel:
    """Connect a panel in a named area."""
    entries = {DID: entry}

    async def add(
        did: str = DID,
        area: str | None = "Office",
        *,
        app: str = FEATURE,
        **config: Any,
    ) -> HearingPanel:
        if did not in entries:
            entries[did] = await _second_entry(
                hass, hass_read_only_user.id, did, f"panel-{did[0]}"
            )
        client = await hass_ws_client(hass, hass_read_only_access_token)
        await client.send_json_auto_id(
            _hello(["state", "events", "voice"])
            | {"did": did, "features": [app], "channels": [MICROPHONE_MUTE]}
        )
        hello = await _receive(client)
        assert hello["success"], hello
        panel = HearingPanel(client, hello, "")
        assert (await panel.configure(**config))["success"]
        await hass.async_block_till_done()
        satellite = _satellite(hass, entries[did])
        assert satellite is not None
        panel.satellite = satellite
        if area is not None:
            move(hass, panel, area)
        await hass.async_block_till_done()
        return panel

    return add


def move(hass: HomeAssistant, panel: HearingPanel, area: str) -> None:
    entity = er.async_get(hass).async_get(panel.satellite)
    assert entity is not None and entity.device_id is not None
    dr.async_get(hass).async_update_device(
        entity.device_id, area_id=ar.async_get(hass).async_get_or_create(area).id
    )


@pytest.fixture
def endless(monkeypatch: pytest.MonkeyPatch) -> None:
    """A window no test outlasts: a verdict that comes did not wait for it."""
    monkeypatch.setattr(best_heard, "CLAIM_WINDOW", 60)


async def test_panels_are_told_the_wake_words_another_in_their_area_shares(
    hass: HomeAssistant, add_panel: AddPanel
) -> None:
    first = await add_panel()
    assert await first.told() == []
    second = await add_panel(OTHER_DID, active=["okay_nabu"])
    assert await first.told() == [["okay_nabu"]]
    assert await second.told() == [["okay_nabu"]]

    move(hass, second, "Kitchen")
    await hass.async_block_till_done()
    assert await first.told() == [["okay_nabu"], []]
    assert await second.told() == [["okay_nabu"], []]

    move(hass, second, "Office")
    await hass.async_block_till_done()
    assert (await first.told())[-1] == ["okay_nabu"]
    # A panel that is switched off, or gone, answers nothing.
    assert (await second.configure(enabled=False))["success"]
    await hass.async_block_till_done()
    assert (await first.told())[-1] == []
    assert (await second.configure(active=["okay_nabu"]))["success"]
    await hass.async_block_till_done()
    assert (await first.told())[-1] == ["okay_nabu"]
    await second.client.close()
    await hass.async_block_till_done()
    assert (await first.told())[-1] == []


@pytest.mark.usefixtures("endless")
async def test_a_muted_panel_is_not_waited_for(
    hass: HomeAssistant, add_panel: AddPanel
) -> None:
    listening, muted, third = [
        await add_panel(did) for did in (DID, OTHER_DID, THIRD_DID)
    ]
    await muted.mute(True)
    assert (await muted.told())[-1] == []
    await listening.hears(20.0)
    await third.hears(12.0)
    assert await listening.verdict()
    assert not await third.verdict()

    # With the third gone too, the only panel that can hear asks nobody.
    await third.client.close()
    await hass.async_block_till_done()
    assert (await listening.told())[-1] == []

    await muted.mute(False)
    assert (await muted.told())[-1] == ["okay_nabu", "hey_jarvis"]
    assert (await listening.told())[-1] == ["okay_nabu", "hey_jarvis"]


async def test_a_panel_whose_app_does_not_take_part_shares_nothing(
    add_panel: AddPanel,
) -> None:
    first = await add_panel()
    old = await add_panel(OTHER_DID, app="voice_timers_v1")
    assert await first.told() == []
    assert await old.told() == []


@pytest.mark.usefixtures("endless")
@pytest.mark.parametrize("best", [0, 1])
async def test_the_panel_that_heard_it_best_answers_alone(
    hass: HomeAssistant,
    add_panel: AddPanel,
    pipeline: FakePipeline,  # noqa: F811
    best: int,
) -> None:
    panels = [await add_panel(), await add_panel(OTHER_DID)]
    levels = [12.5, 12.5]
    levels[best] = 31.0
    for panel, level in zip(panels, levels, strict=True):
        await panel.hears(level)
    # Every panel has claimed, so nobody waits for the window.
    assert [await panel.verdict() for panel in panels] == [best == 0, best == 1]
    assert len(pipeline.calls) == 1
    assert pipeline.calls[0]["wake_word_phrase"] == "Okay Nabu"
    assert hass.states.get(panels[best].satellite).state == "listening"
    assert hass.states.get(panels[1 - best].satellite).state == "idle"


async def test_the_only_panel_that_heard_it_answers_when_the_window_closes(
    add_panel: AddPanel,
    pipeline: FakePipeline,  # noqa: F811
) -> None:
    first = await add_panel()
    await add_panel(OTHER_DID)
    started = time.monotonic()
    await first.hears(20.0)
    assert await first.verdict()
    assert time.monotonic() - started >= best_heard.CLAIM_WINDOW * 0.9
    assert len(pipeline.calls) == 1


@pytest.mark.usefixtures("endless")
async def test_a_panel_alone_in_its_area_waits_for_nothing(
    add_panel: AddPanel,
) -> None:
    first = await add_panel()
    await add_panel(OTHER_DID, "Kitchen")
    await first.hears(None)
    assert await first.verdict()


@pytest.mark.usefixtures("endless")
async def test_a_panel_already_talking_is_not_waited_for(
    add_panel: AddPanel,
) -> None:
    first, second = await add_panel(), await add_panel(OTHER_DID)
    await second.hears(None, word="hey_jarvis")
    assert await second.verdict()
    await first.hears(20.0)
    assert await first.verdict()


@pytest.mark.usefixtures("endless")
@pytest.mark.parametrize("level", [None, 40.0])
async def test_the_area_that_heard_it_first_keeps_the_wake_word(
    add_panel: AddPanel,
    pipeline: FakePipeline,  # noqa: F811
    level: float | None,
) -> None:
    """Waiting must not lose the wake word to the next area, however well it heard."""
    first, second = await add_panel(), await add_panel(OTHER_DID)
    neighbour = await add_panel(THIRD_DID, "Kitchen")
    await first.hears(20.0)
    await first.told()
    await neighbour.hears(level)
    assert not await neighbour.verdict()
    assert not pipeline.calls
    await second.hears(25.0)
    assert await second.verdict()
    assert len(pipeline.calls) == 1


@pytest.mark.usefixtures("endless")
async def test_the_best_heard_panels_wake_audio_is_the_one_checked(
    add_panel: AddPanel,
    pipeline: FakePipeline,  # noqa: F811
) -> None:
    """Core checks one panel's wake audio, and its answer holds for the room."""
    pytest.importorskip("homeassistant.components.voice_support")
    first, second = await add_panel(), await add_panel(OTHER_DID)
    await first.hears(20.0, wake_word_audio_ms=1500)
    await second.hears(30.0, wake_word_audio_ms=2500)
    assert not await first.verdict()
    assert await second.verdict()
    assert [call["wake_word_audio_ms"] for call in pipeline.calls] == [2500]


@pytest.mark.usefixtures("endless")
@pytest.mark.parametrize("muted", [False, True])
async def test_a_panel_that_left_cannot_win(add_panel: AddPanel, muted: bool) -> None:
    first, second = await add_panel(), await add_panel(OTHER_DID)
    third = await add_panel(THIRD_DID)
    run = await second.hears(40.0)
    await second.told()
    if muted:
        # Its owner muted it while it waited, so it ends the turn itself.
        await second.send({"type": "unsubscribe_events", "subscription": run})
        assert not await second.verdict()
    else:
        await second.client.close()
    await first.hears(20.0)
    await third.hears(10.0)
    assert await first.verdict()
    assert not await third.verdict()


async def test_a_claim_on_a_replaced_connection_cannot_win(
    add_panel: AddPanel,
    pipeline: FakePipeline,  # noqa: F811
) -> None:
    """A panel can reconnect before Home Assistant sees its old connection close."""
    replaced, other = await add_panel(), await add_panel(OTHER_DID)
    await replaced.hears(40.0)
    await replaced.told()
    await add_panel()
    await other.hears(20.0)
    assert await other.verdict()
    assert not await replaced.verdict()
    assert len(pipeline.calls) == 1


@pytest.mark.usefixtures("endless")
@pytest.mark.parametrize("word", ["okay_nabu", "hey_jarvis"])
async def test_a_panel_that_reconnected_is_waited_for(
    add_panel: AddPanel,
    word: str,
) -> None:
    """Neither a claim nor a turn on its old connection stands for the panel."""
    replaced, other = await add_panel(), await add_panel(OTHER_DID)
    claimed = word == "okay_nabu"
    await replaced.hears(40.0 if claimed else None, word=word)
    if claimed:
        await replaced.told()
    else:
        assert await replaced.verdict()
    live = await add_panel()
    await other.hears(10.0)
    await other.told()
    await live.hears(30.0)
    assert await live.verdict()
    assert not await other.verdict()
    if claimed:
        assert not await replaced.verdict()


@pytest.mark.usefixtures("endless")
async def test_a_claim_on_an_answered_wake_word_is_refused_at_once(
    hass: HomeAssistant,
    add_panel: AddPanel,
    pipeline: FakePipeline,  # noqa: F811
) -> None:
    first, _second = await add_panel(), await add_panel(OTHER_DID)
    hass.data.setdefault(DATA_LAST_WAKE_UP, {})["Okay Nabu"] = time.monotonic()
    await first.hears(20.0)
    assert not await first.verdict()
    assert not pipeline.calls
