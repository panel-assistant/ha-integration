"""Voice settings changed at the same time: every change applies, none undoes another.

Each change to the voice settings reads and writes them under one lock, so a
change that waits for the lock applies to the settings as they are once it has
it. Driven through the All panels Voice card's commands on the Home Assistant
WebSocket, with a save, a disk read or a panel read held open to force the
interleaving.
"""

import asyncio
import base64
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import WebSocketGenerator

from custom_components.panel_assistant import shared_settings as shared_module
from custom_components.panel_assistant import wake_words as wake_words_module
from custom_components.panel_assistant.shared_settings import async_get_shared_settings
from custom_components.panel_assistant.wake_words import async_get_shared_wake_words

from .test_transport import _send
from .test_voice_settings import _panel, _settle, core, entry  # noqa: F401
from .test_wake_words import COMMUNITY_MANIFEST, MANIFEST, MANIFEST_URL, MODEL, _pinned

SET = "panel_assistant/voice/set"
REMOVE = "panel_assistant/voice/remove"
ORDERS = ["remove-then-import", "import-then-remove", "overlap"]


async def _hold_first_save(hass: HomeAssistant, start: Any) -> tuple[Any, Any]:
    """Start a change whose save is held, so the lock stays taken; return its task."""
    shared = async_get_shared_settings(hass)
    entered, release = asyncio.Event(), asyncio.Event()
    original = shared._async_save

    async def held() -> None:
        if not entered.is_set():
            entered.set()
            await release.wait()
        await original()

    patcher = patch.object(shared, "_async_save", held)
    patcher.start()
    first = asyncio.create_task(start())
    async with asyncio.timeout(3):
        await entered.wait()

    async def finish() -> Any:
        release.set()
        try:
            return await first
        finally:
            patcher.stop()

    return first, finish


async def _queued(hass: HomeAssistant, client: Any, message: dict[str, Any]) -> Any:
    """Send a change and let it run until it waits for the lock."""
    task = asyncio.create_task(_send(client, message))
    for _ in range(50):
        await asyncio.sleep(0)
    return task


async def test_a_read_names_the_revision_of_the_settings_it_shows(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    hass_ws_client: WebSocketGenerator,
) -> None:
    shared = async_get_shared_settings(hass)
    models = async_get_shared_wake_words(hass)
    await shared.async_set_voice(enable="okay_nabu")
    before = shared.revision
    reader, writer = await hass_ws_client(hass), await hass_ws_client(hass)
    started, release = asyncio.Event(), asyncio.Event()
    load = models._store.async_load

    async def slow_load() -> Any:
        started.set()
        await release.wait()
        return await load()

    with patch.object(models._store, "async_load", slow_load):
        read = asyncio.create_task(_send(reader, {"type": "panel_assistant/voice"}))
        async with asyncio.timeout(3):
            await started.wait()
        write = asyncio.create_task(
            _send(writer, {"type": SET, "enable": "hey_jarvis"})
        )
        try:
            async with asyncio.timeout(3):
                while shared.revision == before:  # noqa: ASYNC110
                    await asyncio.sleep(0)
        finally:
            release.set()
        stale, changed = await asyncio.gather(read, write)

    assert changed["success"], changed
    # The read began before the change: it shows the earlier words under the
    # earlier revision, so the card never takes it for the newer view.
    assert stale["result"]["wake_words"] == ["okay_nabu"]
    assert stale["result"]["revision"] == before
    assert changed["result"]["revision"] > before


async def test_removing_a_word_keeps_a_word_chosen_meanwhile(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    hass_ws_client: WebSocketGenerator,
) -> None:
    client = await hass_ws_client(hass)
    assert (await _send(client, {"type": SET, "enable": "okay_nabu"}))["success"]
    imported = await _send(
        client,
        {
            "type": "panel_assistant/voice/import",
            "name": "hey_pickle.json",
            "manifest": MANIFEST,
            "model": base64.b64encode(MODEL).decode(),
        },
    )
    assert imported["success"], imported
    assert set(imported["result"]["wake_words"]) == {"okay_nabu", "hey_pickle"}

    _, finish = await _hold_first_save(
        hass, lambda: _send(client, {"type": SET, "stop_word": False})
    )
    tick = await _queued(
        hass, await hass_ws_client(hass), {"type": SET, "enable": "hey_jarvis"}
    )
    remove = await _queued(
        hass,
        await hass_ws_client(hass),
        {"type": "panel_assistant/voice/remove", "wake_word": "hey_pickle"},
    )
    replies = [await finish(), await tick, await remove]
    await _settle(hass)

    assert all(reply["success"] for reply in replies), replies
    assert set(async_get_shared_settings(hass).voice["wake_words"]) == {
        "okay_nabu",
        "hey_jarvis",
    }


async def test_a_pipeline_for_a_word_dropped_meanwhile_is_refused(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    hass_ws_client: WebSocketGenerator,
) -> None:
    client = await hass_ws_client(hass)
    shared = async_get_shared_settings(hass)
    await shared.async_set_voice(wake_words=["okay_nabu", "hey_jarvis"])

    _, finish = await _hold_first_save(
        hass, lambda: _send(client, {"type": SET, "stop_word": False})
    )
    drop = await _queued(
        hass, await hass_ws_client(hass), {"type": SET, "disable": "hey_jarvis"}
    )
    pipeline = await _queued(
        hass,
        await hass_ws_client(hass),
        {"type": SET, "wake_word": "hey_jarvis", "pipeline": "pipe_j"},
    )
    stopped, dropped, piped = await finish(), await drop, await pipeline

    assert stopped["success"] and dropped["success"], (stopped, dropped)
    # Applied after the drop, to the words as they then are.
    assert piped["error"]["code"] == "invalid_voice", piped
    assert shared.voice == {
        "wake_words": ["okay_nabu"],
        "pipelines": {},
        "stop_word": False,
    }


async def test_a_word_chosen_while_seeding_reads_the_panels_joins_the_seeded(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    hass_ws_client: WebSocketGenerator,
    hass_read_only_access_token: str,
) -> None:
    alpha = await _panel(hass, hass_ws_client, hass_read_only_access_token)
    await alpha.report(["alexa"])
    await _settle(hass)
    shared = async_get_shared_settings(hass)
    assert shared.voice is None
    reading, release = asyncio.Event(), asyncio.Event()
    stop_word = shared_module._async_stop_word

    async def slow_stop_word(*args: Any) -> Any:
        reading.set()
        await release.wait()
        return await stop_word(*args)

    with patch.object(shared_module, "_async_stop_word", slow_stop_word):
        seed = asyncio.create_task(shared.async_seed_voice())
        async with asyncio.timeout(3):
            await reading.wait()
        tick = await _queued(
            hass, await hass_ws_client(hass), {"type": SET, "enable": "hey_jarvis"}
        )
        release.set()
        seeded, ticked = await seed, await tick
    await _settle(hass)

    assert seeded is True
    assert ticked["success"], ticked
    assert shared.voice["wake_words"] == ["alexa", "hey_jarvis"]
    alpha.stop()


# The invariant the Voice card's commands keep, whatever order they run in: a
# kept word is chosen only while Panel Assistant still keeps its model, and a
# removed word is neither chosen nor kept.
def _consistent(view: dict[str, Any], word_id: str) -> bool:
    chosen = word_id in view["wake_words"]
    kept = any(
        word["id"] == word_id and word["source"] in ("own", "community")
        for word in view["words"]
    )
    return chosen == kept


async def _remove_paused_before_the_model_goes(
    hass: HomeAssistant, client: Any, word_id: str, other: Any
) -> list[dict[str, Any]]:
    """Remove a word, holding it just before its model is deleted while `other` runs."""
    models = async_get_shared_wake_words(hass)
    reached, finish = asyncio.Event(), asyncio.Event()
    remove = models.async_remove

    async def paused(wake_word_id: str) -> bool:
        reached.set()
        await finish.wait()
        return await remove(wake_word_id)

    with patch.object(models, "async_remove", paused):
        removing = asyncio.create_task(
            _send(
                client, {"type": "panel_assistant/voice/remove", "wake_word": word_id}
            )
        )
        other_task: asyncio.Task[Any] | None = None
        try:
            async with asyncio.timeout(3):
                # Once a command holds the whole fleet, the other waits for it
                # rather than reaching the model store.
                done, _ = await asyncio.wait(
                    [asyncio.ensure_future(reached.wait())], timeout=3
                )
                assert done
                other_task = asyncio.create_task(other())
                for _ in range(50):
                    await asyncio.sleep(0)
        finally:
            finish.set()
        assert other_task is not None
        return [await removing, await other_task]


def _upload(name: str) -> dict[str, Any]:
    return {
        "type": "panel_assistant/voice/import",
        "name": name,
        "manifest": MANIFEST,
        "model": base64.b64encode(MODEL).decode(),
    }


@pytest.mark.parametrize(
    "order", ["remove-then-import", "import-then-remove", "overlap"]
)
async def test_removing_and_uploading_the_same_word_ends_as_one_order(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    hass_ws_client: WebSocketGenerator,
    order: str,
) -> None:
    first, second = await hass_ws_client(hass), await hass_ws_client(hass)
    remove = {"type": REMOVE, "wake_word": "hey_pickle"}
    upload = _upload("hey_pickle.json")
    assert (await _send(first, {"type": SET, "enable": "okay_nabu"}))["success"]
    uploaded = await _send(first, upload)
    assert uploaded["result"]["wake_words"] == ["okay_nabu", "hey_pickle"]

    if order == "remove-then-import":
        replies = [
            await _send(first, remove),
            await _send(second, _upload("hey_pickle.json")),
        ]
    elif order == "import-then-remove":
        replies = [
            await _send(second, _upload("hey_pickle.json")),
            await _send(first, remove),
        ]
    else:
        replies = await _remove_paused_before_the_model_goes(
            hass, first, "hey_pickle", lambda: _send(second, _upload("hey_pickle.json"))
        )

    assert all(reply["success"] for reply in replies), replies
    view = (await _send(first, {"type": "panel_assistant/voice"}))["result"]
    assert _consistent(view, "hey_pickle"), (view["wake_words"], view["words"])
    if order == "import-then-remove":
        assert "hey_pickle" not in view["wake_words"]
    else:
        # The upload waited for the removal: as if it came second.
        assert "hey_pickle" in view["wake_words"]


async def test_removing_and_adding_the_same_community_word_ends_as_one_order(
    hass: HomeAssistant,
    aioclient_mock: Any,
    entry: MockConfigEntry,  # noqa: F811
    hass_ws_client: WebSocketGenerator,
) -> None:
    first, second = await hass_ws_client(hass), await hass_ws_client(hass)
    aioclient_mock.get(MANIFEST_URL, text=COMMUNITY_MANIFEST)
    aioclient_mock.get(
        "https://example.test/models/v2/hey_pickle.tflite", content=MODEL
    )
    add = {"type": "panel_assistant/voice/add", "wake_word": "hey_pickle"}
    with patch.dict(wake_words_module._CATALOGUE, {"hey_pickle": _pinned()}):
        assert (await _send(first, {"type": SET, "enable": "okay_nabu"}))["success"]
        assert (await _send(first, add))["success"]
        replies = await _remove_paused_before_the_model_goes(
            hass, first, "hey_pickle", lambda: _send(second, add)
        )
        view = (await _send(first, {"type": "panel_assistant/voice"}))["result"]

    assert all(reply["success"] for reply in replies), replies
    assert _consistent(view, "hey_pickle"), (view["wake_words"], view["words"])
    assert "hey_pickle" in view["wake_words"]


async def test_uploading_a_word_while_another_is_removed_keeps_both_changes(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    hass_ws_client: WebSocketGenerator,
) -> None:
    first, second = await hass_ws_client(hass), await hass_ws_client(hass)
    assert (await _send(first, {"type": SET, "enable": "okay_nabu"}))["success"]
    assert (await _send(first, _upload("hey_donut.json")))["success"]

    replies = await _remove_paused_before_the_model_goes(
        hass, first, "hey_donut", lambda: _send(second, _upload("hey_pickle.json"))
    )

    assert all(reply["success"] for reply in replies), replies
    view = (await _send(first, {"type": "panel_assistant/voice"}))["result"]
    assert set(view["wake_words"]) == {"okay_nabu", "hey_pickle"}
    assert _consistent(view, "hey_pickle") and _consistent(view, "hey_donut")


async def test_a_stale_card_cannot_choose_a_word_another_card_removed(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    hass_ws_client: WebSocketGenerator,
) -> None:
    first, second = await hass_ws_client(hass), await hass_ws_client(hass)
    assert (await _send(first, {"type": SET, "enable": "okay_nabu"}))["success"]
    assert (await _send(first, _upload("hey_pickle.json")))["success"]
    # The second card still shows Pickle; the first removes it.
    assert (await _send(first, {"type": REMOVE, "wake_word": "hey_pickle"}))["success"]

    ticked = await _send(second, {"type": SET, "enable": "hey_pickle"})
    listed = await _send(
        second, {"type": SET, "wake_words": ["okay_nabu", "hey_pickle"]}
    )
    piped = await _send(
        second, {"type": SET, "wake_word": "hey_pickle", "pipeline": "pipe_p"}
    )

    assert ticked["error"]["code"] == "wake_word_unavailable", ticked
    assert listed["error"]["code"] == "wake_word_unavailable", listed
    assert piped["error"]["code"] == "invalid_voice", piped
    assert async_get_shared_settings(hass).voice["wake_words"] == ["okay_nabu"]


async def test_a_word_chosen_before_stays_chosen_without_a_kept_model(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    hass_ws_client: WebSocketGenerator,
) -> None:
    client = await hass_ws_client(hass)
    shared = async_get_shared_settings(hass)
    # Seeded from a panel's own model, which Panel Assistant does not keep.
    await shared.async_set_voice(wake_words=["okay_nabu", "hey_cupboard"])

    listed = await _send(
        client,
        {"type": SET, "wake_words": ["okay_nabu", "hey_cupboard", "hey_jarvis"]},
    )
    piped = await _send(
        client, {"type": SET, "wake_word": "hey_cupboard", "pipeline": "pipe_c"}
    )
    ghost = await _send(client, {"type": SET, "enable": "hey_ghost"})

    assert listed["success"] and piped["success"], (listed, piped)
    assert ghost["error"]["code"] == "wake_word_unavailable", ghost
    assert shared.voice["wake_words"] == ["okay_nabu", "hey_cupboard", "hey_jarvis"]
    assert shared.voice["pipelines"] == {"hey_cupboard": "pipe_c"}
