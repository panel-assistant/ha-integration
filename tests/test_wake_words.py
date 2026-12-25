"""A wake word imported once in the sidebar reaches every panel, digest-checked."""

import asyncio
import base64
import dataclasses
import hashlib
import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS, EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from homeassistant.util.file import WriteError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import blob, wake_words
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.repairs import async_create_fix_flow
from tests.loop_io_guard import LoopIoGuard
from tests.test_repair_links import assert_repair_links, repair_text_as_read

from .repair_flow_helpers import bind_issue
from .test_embed import (  # noqa: F401  (fixtures)
    HEALTH,
    HELLO,
    RELAY,
    SessionPanel,
    WsClientFactory,
    _connect_panel,
    _load_entry,
    _ui,
    entry,
    panel,
    session_panels,
)

VOICE_HELLO = HELLO | {"capabilities": [*RELAY, "voice"]}
HALL_DID = "e" * 64
MANIFEST = (
    '{"type":"micro","wake_word":"Hey Pickle","model":"hey_pickle.tflite",'
    '"micro":{"probability_cutoff":0.9,"feature_step_size":10,"sliding_window_size":5}}'
)
MODEL = b"\x01tflite model bytes"
BUNDLED = {"id": "okay_nabu", "wake_word": "Okay Nabu", "trained_languages": ["en"]}


def _word(model: bytes) -> dict[str, Any]:
    return {
        "id": "hey_pickle",
        "wake_word": "Hey Pickle",
        "trained_languages": [],
        "sha256": hashlib.sha256(model).hexdigest(),
    }


async def _report(peer: SessionPanel, *words: dict[str, Any]) -> None:
    """Send the panel's voice configuration and wait for Home Assistant's answer."""
    peer.acknowledged.clear()
    await peer.ws.send_json_auto_id(
        {
            "type": "panel_assistant/voice_configuration",
            "session": peer.token,
            "enabled": True,
            "wake_words": [BUNDLED, *words],
            "active": ["okay_nabu"],
        }
    )
    async with asyncio.timeout(5):
        await peer.acknowledged.wait()
    assert peer.results[-1]["success"], peer.results[-1]


async def _installed(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "outcome": "applied",
        "result": {"id": "hey_pickle", "wake_word": "Hey Pickle"},
    }


def _fetching(peer: SessionPanel, fetched: list[bytes]) -> Any:
    """Answer an install as the app does: fetch the blob, then say it is installed."""

    async def answer(event: dict[str, Any]) -> dict[str, Any]:
        response = await peer.http.get(event["args"]["blob"]["url"])
        assert response.status == 200
        fetched.append(await response.read())
        return await _installed(event)

    return answer


def _imports(peer: SessionPanel) -> list[dict[str, Any]]:
    return [e for e in peer.events if e.get("op") == "voice.wake_words.import"]


async def _until_imports(peer: SessionPanel, count: int) -> list[dict[str, Any]]:
    async with asyncio.timeout(5):
        while len(found := _imports(peer)) < count:
            peer.arrived.clear()
            await peer.arrived.wait()
    return found


@pytest.fixture
async def panels(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],  # noqa: F811
    entry: MockConfigEntry,  # noqa: F811
) -> tuple[SessionPanel, SessionPanel, MockConfigEntry]:
    """Two microphone panels with sessions: the entry's, and a second one."""
    assert await async_setup_component(hass, "homeassistant", {})
    hall = MockConfigEntry(
        domain=DOMAIN, title="Hall", data={CONF_ADDRESS: "127.0.0.1:1"}
    )
    hall.add_to_hass(hass)
    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
        AsyncMock(
            return_value=dataclasses.replace(
                HEALTH, panel_id="beta", discovery_id=HALL_DID
            )
        ),
    ):
        await _load_entry(hass, hall)
    connected = []
    for each, hello in ((entry, VOICE_HELLO), (hall, VOICE_HELLO | {"did": HALL_DID})):
        connected.append(
            await _connect_panel(
                hass,
                hass_ws_client,
                hass_client,
                session_panels,
                each,
                hass_read_only_user.id,
                hass_read_only_access_token,
                hello,
            )
        )
    kitchen, hall_panel = connected
    for each in connected:
        await _report(each)
    return kitchen, hall_panel, hall


async def _import_in_sidebar(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    kitchen: SessionPanel,
    entry_id: str,
) -> None:
    """Import the model on one panel's Configure page, through the sidebar relay."""
    kitchen.answers["voice.wake_words.set"] = _installed
    admin = await hass_ws_client(hass)
    reply = await _ui(
        admin,
        entry_id,
        {
            "kind": "manage",
            "command_id": "w1",
            "op": "voice.wake_words.set",
            "args": {
                "name": "hey_pickle.json",
                "manifest": MANIFEST,
                "model": base64.b64encode(MODEL).decode(),
            },
        },
    )
    assert reply["result"]["outcome"] == "applied", reply
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_a_wake_word_imported_in_the_sidebar_is_installed_on_every_other_panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
) -> None:
    kitchen, hall, _ = panels
    fetched: list[bytes] = []
    hall.answers["voice.wake_words.import"] = _fetching(hall, fetched)

    await _import_in_sidebar(hass, hass_ws_client, kitchen, entry.entry_id)

    request = (await hall.event("voice.wake_words.import"))["args"]
    assert (request["name"], request["manifest"], request["replaces"]) == (
        "hey_pickle",
        MANIFEST,
        [],
    )
    reference = request["blob"]
    await hass.async_block_till_done(wait_background_tasks=True)
    # The bytes the panel fetches are the model, and the reference names their digest.
    assert fetched == [MODEL]
    assert reference["size"] == len(MODEL)
    assert reference["sha256"] == hashlib.sha256(MODEL).hexdigest()
    # The panel the owner imported on already has it, so it is not asked again.
    assert _imports(kitchen) == []

    # Once the panel reports the copy, nothing more is sent, however often it reports.
    await _report(hall, _word(MODEL))
    await _report(hall, _word(MODEL))
    await _report(kitchen, _word(MODEL))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(_imports(hall)) == 1
    assert _imports(kitchen) == []


async def test_an_imported_wake_word_is_decoded_and_hashed_off_the_event_loop(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A model of up to 2 MiB is hashed in the executor, never on the loop."""
    kitchen, hall, _ = panels
    fetched: list[bytes] = []
    hall.answers["voice.wake_words.import"] = _fetching(hall, fetched)
    guard = LoopIoGuard()
    for module in (wake_words, blob):
        monkeypatch.setattr(module, "hashlib", guard.hashlib(), raising=False)

    await _import_in_sidebar(hass, hass_ws_client, kitchen, entry.entry_id)
    request = (await hall.event("voice.wake_words.import"))["args"]
    await hass.async_block_till_done(wait_background_tasks=True)

    assert fetched == [MODEL]
    assert request["blob"]["sha256"] == hashlib.sha256(MODEL).hexdigest()
    assert guard.on_loop == []


async def test_a_panel_that_connects_later_gets_the_wake_word_after_a_restart(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],  # noqa: F811
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
) -> None:
    kitchen, hall, hall_entry = panels
    hall.answers["voice.wake_words.import"] = _installed
    await _import_in_sidebar(hass, hass_ws_client, kitchen, entry.entry_id)
    await hall.event("voice.wake_words.import")

    # Panel Assistant forgets everything it holds in memory, as a restart does;
    # the panel's next session still gets the model, from what was stored.
    hass.data[DOMAIN].pop("shared_wake_words")
    again = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        hall_entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
        VOICE_HELLO | {"did": HALL_DID},
    )
    fetched: list[bytes] = []
    again.answers["voice.wake_words.import"] = _fetching(again, fetched)
    await _report(again)
    request = (await again.event("voice.wake_words.import"))["args"]
    await hass.async_block_till_done(wait_background_tasks=True)
    assert fetched == [MODEL]
    assert request["blob"]["sha256"] == hashlib.sha256(MODEL).hexdigest()


@pytest.mark.parametrize("stopping", [False, True])
async def test_a_change_that_was_not_saved_leaves_the_saved_model_after_a_restart(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
    monkeypatch: pytest.MonkeyPatch,
    stopping: bool,
) -> None:
    """The write itself fails here: older Cores log it, Core 2027.1 raises it.

    A stopping Core only queues the save, and writes it as the last thing it does.
    """
    kitchen, _, _ = panels
    await _import_in_sidebar(hass, hass_ws_client, kitchen, entry.entry_id)
    shared = wake_words.async_get_shared_wake_words(hass)
    models = Path(hass.config.path(".storage", f"{DOMAIN}.wake_word_models"))

    async def held() -> list[bytes]:
        def read() -> list[bytes]:
            return [path.read_bytes() for path in sorted(models.glob("*.tflite"))]

        return await hass.async_add_executor_job(read)

    write = Store._async_write_data

    async def full(self: Store[Any], data: dict[str, Any]) -> None:
        if self.key == wake_words.STORAGE_KEY:
            raise WriteError("controlled full disk")
        await write(self, data)

    newer = b"\x01a retrained model"
    replacement = {
        "name": "hey_pickle",
        "manifest": MANIFEST,
        "model": base64.b64encode(newer).decode(),
    }
    installed = {"id": "hey_pickle", "wake_word": "Hey Pickle"}
    with monkeypatch.context() as fault:
        fault.setattr(Store, "_async_write_data", full)
        if stopping:
            hass.set_state(CoreState.stopping)
        await shared.async_record(entry.entry_id, replacement, installed)
        if stopping:
            hass.set_state(CoreState.final_write)
            hass.bus.async_fire_internal(EVENT_HOMEASSISTANT_FINAL_WRITE)
            await hass.async_block_till_done()
            hass.set_state(CoreState.running)

    # What a restart reads back names a model that is still there.
    restarted = wake_words.SharedWakeWords(hass)
    (word,) = await restarted.async_words()
    assert word.sha256 == hashlib.sha256(MODEL).hexdigest()
    assert MODEL in await held()
    # The next good save clears out the model it replaces.
    await restarted.async_record(entry.entry_id, replacement, installed)
    assert await held() == [newer]


async def test_an_owners_own_model_of_the_same_name_is_kept_and_reported(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
) -> None:
    kitchen, hall, hall_entry = panels
    await _report(hall, _word(b"the owner's own model"))

    await _import_in_sidebar(hass, hass_ws_client, kitchen, entry.entry_id)

    assert _imports(hall) == []
    issue_id = f"wake_word_{hall_entry.entry_id}_hey_pickle"
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_key == "wake_word_kept"
    assert_repair_links(issue)
    assert issue.translation_placeholders["wake_word"] == "Hey Pickle"
    # The owner imports the shared model on that panel too: the issue goes.
    await _report(hall, _word(MODEL))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_a_newer_model_replaces_the_copy_panel_assistant_sent_before(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
) -> None:
    kitchen, hall, _ = panels
    hall.answers["voice.wake_words.import"] = _installed
    await _import_in_sidebar(hass, hass_ws_client, kitchen, entry.entry_id)
    await hall.event("voice.wake_words.import")
    await _report(hall, _word(MODEL))

    newer = b"\x01a retrained model"
    kitchen.answers["voice.wake_words.set"] = _installed
    admin = await hass_ws_client(hass)
    await _ui(
        admin,
        entry.entry_id,
        {
            "kind": "manage",
            "command_id": "w2",
            "op": "voice.wake_words.set",
            "args": {
                "name": "hey_pickle",
                "manifest": MANIFEST,
                "model": base64.b64encode(newer).decode(),
            },
        },
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    request = (await _until_imports(hall, 2))[-1]["args"]
    assert request["replaces"] == [hashlib.sha256(MODEL).hexdigest()]
    assert request["blob"]["sha256"] == hashlib.sha256(newer).hexdigest()


async def test_a_panel_that_refuses_the_model_raises_a_repair_and_is_not_asked_again(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
) -> None:
    kitchen, hall, hall_entry = panels

    async def refused(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "refused",
            "code": "invalid_value",
            "result": {"error": "the model was not accepted by the wake-word engine"},
        }

    hall.answers["voice.wake_words.import"] = refused
    await _import_in_sidebar(hass, hass_ws_client, kitchen, entry.entry_id)
    await hall.event("voice.wake_words.import")
    await hass.async_block_till_done(wait_background_tasks=True)

    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, f"wake_word_{hall_entry.entry_id}_hey_pickle"
    )
    assert issue is not None
    assert issue.translation_key == "wake_word_refused"
    # A refusal is a failure, so its Repair offers Send to the developer.
    assert issue.is_fixable
    assert_repair_links(issue)
    reason = "the model was not accepted by the wake-word engine"
    assert issue.translation_placeholders["reason"] == reason

    flow = await async_create_fix_flow(hass, issue.issue_id, issue.data)
    flow.hass, flow.handler = hass, DOMAIN
    bind_issue(flow, issue.issue_id)
    menu = await flow.async_step_init(issue.data)
    assert menu["type"] == "menu"
    assert {"send_report", "support_report"} <= set(menu["menu_options"])
    description = await repair_text_as_read(
        hass, issue.issue_id, "step.init.description", menu
    )
    assert reason in description
    assert "same microWakeWord download" in description
    assert "If the files match and the panel still refuses the model" in description
    assert "copy a support report or send it to the developer" in description

    await _report(hall)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(_imports(hall)) == 1


async def test_a_panel_app_too_old_for_shared_wake_words_gets_a_warning_not_a_repair(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
    caplog: pytest.LogCaptureFixture,
) -> None:
    kitchen, hall, hall_entry = panels
    # The fake panel answers a name it does not serve with unknown_command,
    # as an older app does.
    await _import_in_sidebar(hass, hass_ws_client, kitchen, entry.entry_id)
    await hall.event("voice.wake_words.import")
    await hass.async_block_till_done(wait_background_tasks=True)

    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, f"wake_word_{hall_entry.entry_id}_hey_pickle"
        )
        is None
    )
    assert "cannot take shared wake words until its app is updated" in caplog.text


async def test_a_wake_word_imported_while_a_panel_installs_another_reaches_it_too(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
) -> None:
    kitchen, hall, _ = panels
    admin = await hass_ws_client(hass)
    second = b"\x01another model"

    async def install_while_another_is_imported(
        event: dict[str, Any],
    ) -> dict[str, Any]:
        if event["args"]["name"] == "hey_pickle":
            # The administrator imports a second wake word while this one installs.
            async def other(_: dict[str, Any]) -> dict[str, Any]:
                return {
                    "outcome": "applied",
                    "result": {"id": "hey_radish", "wake_word": "Hey Radish"},
                }

            kitchen.answers["voice.wake_words.set"] = other
            await _ui(
                admin,
                entry.entry_id,
                {
                    "kind": "manage",
                    "command_id": "w2",
                    "op": "voice.wake_words.set",
                    "args": {
                        "name": "hey_radish",
                        "manifest": MANIFEST,
                        "model": base64.b64encode(second).decode(),
                    },
                },
            )
            await hass.async_block_till_done(wait_background_tasks=False)
            await asyncio.sleep(0.2)
        return {"outcome": "applied", "result": {"id": event["args"]["name"]}}

    hall.answers["voice.wake_words.import"] = install_while_another_is_imported
    await _import_in_sidebar(hass, hass_ws_client, kitchen, entry.entry_id)
    names = [e["args"]["name"] for e in await _until_imports(hall, 2)]
    assert sorted(names) == ["hey_pickle", "hey_radish"]


async def test_the_panel_imported_on_reporting_the_new_copy_early_gets_no_repair(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
) -> None:
    kitchen, hall, _ = panels
    hall.answers["voice.wake_words.import"] = _installed
    await _import_in_sidebar(hass, hass_ws_client, kitchen, entry.entry_id)
    await _report(kitchen, _word(MODEL))
    newer = b"\x01a retrained model"

    async def installed_and_reported_first(event: dict[str, Any]) -> dict[str, Any]:
        # The app reports its new wake words before it answers the import.
        await kitchen.ws.send_json_auto_id(
            {
                "type": "panel_assistant/voice_configuration",
                "session": kitchen.token,
                "enabled": True,
                "wake_words": [BUNDLED, _word(newer)],
                "active": ["okay_nabu"],
            }
        )
        await asyncio.sleep(0.2)
        return await _installed(event)

    kitchen.answers["voice.wake_words.set"] = installed_and_reported_first
    admin = await hass_ws_client(hass)
    reply = await _ui(
        admin,
        entry.entry_id,
        {
            "kind": "manage",
            "command_id": "w2",
            "op": "voice.wake_words.set",
            "args": {
                "name": "hey_pickle",
                "manifest": MANIFEST,
                "model": base64.b64encode(newer).decode(),
            },
        },
    )
    assert reply["result"]["outcome"] == "applied"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, f"wake_word_{entry.entry_id}_hey_pickle"
        )
        is None
    )


async def _import_together(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    kitchen: SessionPanel,
    entry_id: str,
    models: dict[str, bytes],
) -> None:
    """Two administrators import at once on one panel's Configure page."""
    by_name = {name: name.removesuffix(".json") for name in models}

    async def installed(event: dict[str, Any]) -> dict[str, Any]:
        name = by_name[event["args"]["name"]]
        return {"outcome": "applied", "result": {"id": name, "wake_word": name}}

    kitchen.answers["voice.wake_words.set"] = installed
    admins = [await hass_ws_client(hass) for _ in models]
    replies = await asyncio.gather(
        *(
            _ui(
                admin,
                entry_id,
                {
                    "kind": "manage",
                    "command_id": f"w{index}",
                    "op": "voice.wake_words.set",
                    "args": {
                        "name": name,
                        "manifest": MANIFEST,
                        "model": base64.b64encode(model).decode(),
                    },
                },
            )
            for index, (admin, (name, model)) in enumerate(
                zip(admins, models.items(), strict=True)
            )
        )
    )
    assert all(reply["result"]["outcome"] == "applied" for reply in replies)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_two_wake_words_imported_at_once_both_reach_the_other_panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
) -> None:
    kitchen, hall, _ = panels
    first, second = b"\x01first model", b"\x01second model"
    fetched: list[bytes] = []
    hall.answers["voice.wake_words.import"] = _fetching(hall, fetched)
    written = wake_words._write_atomically
    removed = wake_words._remove_unnamed
    cleaned = threading.Event()

    def write(path: Any, data: bytes) -> None:
        written(path, data)
        if data == second:
            # Hold the second record between its file and its index entry until
            # the other record has removed the files its index does not name.
            cleaned.wait(2)

    def remove(directory: Any, named: set[str]) -> None:
        removed(directory, named)
        cleaned.set()

    with (
        patch.object(wake_words, "_write_atomically", write),
        patch.object(wake_words, "_remove_unnamed", remove),
    ):
        await _import_together(
            hass,
            hass_ws_client,
            kitchen,
            entry.entry_id,
            {"hey_first.json": first, "hey_second.json": second},
        )
    await _until_imports(hall, 2)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert sorted(fetched) == sorted([first, second])


async def test_two_imports_of_one_name_at_once_keep_the_earlier_copy_replaceable(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
) -> None:
    kitchen, hall, _ = panels
    one, other = b"\x01one model", b"\x01other model"
    hall.answers["voice.wake_words.import"] = _installed
    written = wake_words._write_atomically
    second_started = threading.Event()
    writes: list[bytes] = []

    def write(path: Any, data: bytes) -> None:
        writes.append(data)
        if len(writes) == 1:
            # Hold the first record mid-way until the second has begun its own.
            second_started.wait(2)
        else:
            second_started.set()
        written(path, data)

    with patch.object(wake_words, "_write_atomically", write):
        await _import_together(
            hass,
            hass_ws_client,
            kitchen,
            entry.entry_id,
            {"hey_pickle.json": one, "hey_pickle": other},
        )
    imports = await _until_imports(hall, 1)
    await hass.async_block_till_done(wait_background_tasks=True)
    last = _imports(hall)[-1]["args"]
    kept, earlier = (writes[-1], writes[0]) if len(writes) == 2 else (writes[0], None)
    assert last["blob"]["sha256"] == hashlib.sha256(kept).hexdigest()
    # The copy kept first stays one the newer model may replace on a panel.
    assert earlier is not None
    assert last["replaces"] == [hashlib.sha256(earlier).hexdigest()], imports


@pytest.mark.parametrize("arena", [2147483647, 1048577, -1])
async def test_an_oversized_arena_is_not_retained_or_distributed(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
    arena: int,
) -> None:
    kitchen, hall, _ = panels
    kitchen.answers["voice.wake_words.set"] = _installed
    hall.answers["voice.wake_words.import"] = _installed
    manifest = json.loads(MANIFEST)
    manifest["micro"]["tensor_arena_size"] = arena
    admin = await hass_ws_client(hass)
    reply = await _ui(
        admin,
        entry.entry_id,
        {
            "kind": "manage",
            "command_id": "arena",
            "op": "voice.wake_words.set",
            "args": {
                "name": "hey_pickle.json",
                "manifest": json.dumps(manifest),
                "model": base64.b64encode(MODEL).decode(),
            },
        },
    )
    assert reply["result"]["outcome"] == "applied", reply
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not _imports(hall)
    from homeassistant.helpers.storage import Store

    stored = await Store(
        hass, wake_words.STORAGE_VERSION, wake_words.STORAGE_KEY
    ).async_load()
    assert not stored or not stored.get("words")


@pytest.mark.parametrize("arena", [0, 1048576])
async def test_bounded_arena_is_shared_through_the_sidebar(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
    arena: int,
) -> None:
    kitchen, hall, _ = panels
    kitchen.answers["voice.wake_words.set"] = _installed
    hall.answers["voice.wake_words.import"] = _installed
    manifest = json.loads(MANIFEST)
    manifest["micro"]["tensor_arena_size"] = arena
    admin = await hass_ws_client(hass)
    reply = await _ui(
        admin,
        entry.entry_id,
        {
            "kind": "manage",
            "command_id": "bounded",
            "op": "voice.wake_words.set",
            "args": {
                "name": "hey_pickle.json",
                "manifest": json.dumps(manifest),
                "model": base64.b64encode(MODEL).decode(),
            },
        },
    )
    assert reply["result"]["outcome"] == "applied", reply
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(_imports(hall)) == 1
    assert (
        json.loads(_imports(hall)[0]["args"]["manifest"])["micro"]["tensor_arena_size"]
        == arena
    )


async def test_retained_oversized_arena_is_not_redistributed_after_restart(
    hass: HomeAssistant,
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
) -> None:
    from homeassistant.helpers.storage import Store

    _, hall, _ = panels
    from pathlib import Path

    model_dir = Path(hass.config.path(".storage", f"{DOMAIN}.wake_word_models"))
    await hass.async_add_executor_job(
        lambda: model_dir.mkdir(parents=True, exist_ok=True)
    )
    (model_dir / f"{hashlib.sha256(MODEL).hexdigest()}.tflite").write_bytes(MODEL)
    manifest = json.loads(MANIFEST)
    manifest["micro"]["tensor_arena_size"] = 2147483647
    await Store(hass, wake_words.STORAGE_VERSION, wake_words.STORAGE_KEY).async_save(
        {
            "words": [
                {
                    "id": "hey_pickle",
                    "phrase": "Hey Pickle",
                    "manifest": json.dumps(manifest),
                    "sha256": hashlib.sha256(MODEL).hexdigest(),
                    "earlier": [],
                }
            ]
        }
    )
    hass.data[DOMAIN].pop("shared_wake_words", None)
    hall.answers["voice.wake_words.import"] = _installed
    await _report(hall)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not _imports(hall)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("feature_step_size", 31),
        ("feature_step_size", 0),
        ("sliding_window_size", 1001),
        ("sliding_window_size", 500000000),
    ],
)
async def test_out_of_bound_step_or_window_is_not_retained_or_distributed(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
    field: str,
    value: int,
) -> None:
    kitchen, hall, _ = panels
    kitchen.answers["voice.wake_words.set"] = _installed
    hall.answers["voice.wake_words.import"] = _installed
    manifest = json.loads(MANIFEST)
    manifest["micro"][field] = value
    with pytest.raises(wake_words.WakeWordRefused):
        wake_words.parse_manifest("hey_pickle", json.dumps(manifest))
    admin = await hass_ws_client(hass)
    reply = await _ui(
        admin,
        entry.entry_id,
        {
            "kind": "manage",
            "command_id": f"bad-{field}",
            "op": "voice.wake_words.set",
            "args": {
                "name": "hey_pickle.json",
                "manifest": json.dumps(manifest),
                "model": base64.b64encode(MODEL).decode(),
            },
        },
    )
    assert reply["result"]["outcome"] == "applied", reply
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not _imports(hall)
    from homeassistant.helpers.storage import Store

    stored = await Store(
        hass, wake_words.STORAGE_VERSION, wake_words.STORAGE_KEY
    ).async_load()
    assert not stored or not stored.get("words")


async def test_retained_out_of_bound_step_keeps_custody_and_blocks_send(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
) -> None:
    from homeassistant.helpers.storage import Store

    _, hall, _ = panels
    legacy_sha = hashlib.sha256(MODEL).hexdigest()
    earlier_sha = hashlib.sha256(b"earlier-legacy-bytes").hexdigest()
    model_dir = Path(hass.config.path(".storage", f"{DOMAIN}.wake_word_models"))
    await hass.async_add_executor_job(
        lambda: model_dir.mkdir(parents=True, exist_ok=True)
    )
    legacy_blob = model_dir / f"{legacy_sha}.tflite"
    legacy_blob.write_bytes(MODEL)
    manifest = json.loads(MANIFEST)
    manifest["micro"]["feature_step_size"] = 31
    await Store(hass, wake_words.STORAGE_VERSION, wake_words.STORAGE_KEY).async_save(
        {
            "words": [
                {
                    "id": "hey_pickle",
                    "phrase": "Hey Pickle",
                    "manifest": json.dumps(manifest),
                    "sha256": legacy_sha,
                    "earlier": [earlier_sha],
                    "source": wake_words.SOURCE_OWN,
                }
            ]
        }
    )
    hass.data[DOMAIN].pop("shared_wake_words", None)
    hall.answers["voice.wake_words.import"] = _installed
    hall.answers["voice.wake_words.remove"] = _installed

    # 1. Convergence must never send the legacy out-of-bounds model to panels.
    await _report(hall)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not _imports(hall)

    store = wake_words.async_get_shared_wake_words(hass)
    # 2. Unrelated save preserves both the legacy custody record and its on-disk blob.
    other_manifest = json.loads(MANIFEST)
    other_manifest["wake_word"] = "Hey Neighbor"
    other_manifest["model"] = "hey_neighbor.tflite"
    await store.async_import(
        "hey_neighbor",
        json.dumps(other_manifest),
        base64.b64encode(b"other-valid-model").decode(),
    )
    assert legacy_blob.is_file()
    assert "hey_pickle" in {w.id for w in await store.async_words()}

    # 3. Held/source checks still see the legacy owner model and block overwrites.
    with pytest.raises(wake_words.WakeWordRefused, match="already kept"):
        await store.async_import(
            "hey_pickle", MANIFEST, base64.b64encode(b"replacement").decode()
        )
    with (
        patch.dict(wake_words._CATALOGUE, {"hey_pickle": _pinned()}),
        pytest.raises(wake_words.WakeWordRefused, match="already one of your own"),
    ):
        await store.async_download("hey_pickle")

    # 4. Voice card still exposes the legacy model for removal, not new selection.
    view = await _card(hass, hass_ws_client, type="panel_assistant/voice")
    assert view["success"], view
    assert "hey_pickle" in {w["id"] for w in view["result"]["words"]}
    select_reply = await _card(
        hass,
        hass_ws_client,
        type="panel_assistant/voice/set",
        enable="hey_pickle",
    )
    assert not select_reply["success"]
    assert select_reply["error"]["code"] == "wake_word_unavailable"

    # 5. Explicit removal records earlier and current hashes and cleans panels.
    remove_reply = await _card(
        hass,
        hass_ws_client,
        type="panel_assistant/voice/remove",
        wake_word="hey_pickle",
    )
    assert remove_reply["success"], remove_reply
    saved = await Store(
        hass, wake_words.STORAGE_VERSION, wake_words.STORAGE_KEY
    ).async_load()
    assert saved is not None
    assert set(saved["removed"]["hey_pickle"]) == {earlier_sha, legacy_sha}
    await _report(hall, _word(MODEL))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert any(r.get("args", {}).get("id") == "hey_pickle" for r in _removals(hall))


def test_parse_manifest_accepts_step_and_window_at_max_bounds() -> None:
    manifest = json.loads(MANIFEST)
    manifest["micro"]["feature_step_size"] = 30
    manifest["micro"]["sliding_window_size"] = 1000
    parsed = wake_words.parse_manifest("hey_pickle", json.dumps(manifest))
    assert parsed["micro"]["feature_step_size"] == 30
    assert parsed["micro"]["sliding_window_size"] == 1000


def _warned(caplog: pytest.LogCaptureFixture, reason: str) -> bool:
    return any(
        record.levelname == "WARNING" and reason in record.getMessage()
        for record in caplog.records
    )


def _removals(peer: SessionPanel) -> list[dict[str, Any]]:
    return [e for e in peer.events if e.get("op") == "voice.wake_words.remove"]


async def _card(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, **message: Any
) -> dict[str, Any]:
    admin = await hass_ws_client(hass)
    await admin.send_json_auto_id(message)
    async with asyncio.timeout(10):
        reply: dict[str, Any] = await admin.receive_json()
    await hass.async_block_till_done(wait_background_tasks=True)
    return reply


async def test_a_wake_word_imported_on_the_card_reaches_every_panel_and_is_chosen(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
) -> None:
    kitchen, hall, _ = panels
    fetched: list[bytes] = []
    kitchen.answers["voice.wake_words.import"] = _fetching(kitchen, fetched)
    hall.answers["voice.wake_words.import"] = _fetching(hall, fetched)

    reply = await _card(
        hass,
        hass_ws_client,
        type="panel_assistant/voice/import",
        name="Hey Pickle.json",
        manifest=MANIFEST,
        model=base64.b64encode(MODEL).decode(),
    )

    assert reply["success"], reply
    view = reply["result"]
    # No panel installed it first, so every panel is sent it.
    await _until_imports(kitchen, 1)
    await _until_imports(hall, 1)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert fetched == [MODEL, MODEL]
    for peer in (kitchen, hall):
        assert _imports(peer)[0]["args"]["name"] == "hey_pickle"
    assert {"id": "hey_pickle", "phrase": "Hey Pickle", "source": "own"} in view[
        "words"
    ]
    # The owner's new word is chosen for every panel.
    assert view["seeded"] is True
    assert "hey_pickle" in view["wake_words"]


@pytest.mark.parametrize(
    ("name", "manifest", "model", "code", "reason"),
    [
        ("okay_nabu.json", MANIFEST, MODEL, "wake_word_name", "bundled"),
        ("!!.json", MANIFEST, MODEL, "wake_word_name", "name"),
        (
            "hey_pickle.json",
            '{"type":"micro"}',
            MODEL,
            "wake_word_refused",
            "micro section",
        ),
        (
            "hey_pickle.json",
            MANIFEST.replace("0.9", "1.9"),
            MODEL,
            "wake_word_refused",
            "cutoff",
        ),
        ("hey_pickle.json", MANIFEST, b"", "wake_word_refused", "empty"),
    ],
)
async def test_a_card_import_the_app_would_refuse_is_not_kept(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
    name: str,
    manifest: str,
    model: bytes,
    code: str,
    reason: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    kitchen, hall, _ = panels
    reply = await _card(
        hass,
        hass_ws_client,
        type="panel_assistant/voice/import",
        name=name,
        manifest=manifest,
        model=base64.b64encode(model).decode() or "AA",
    )
    assert reply["error"]["code"] == code, reply
    assert _warned(caplog, reason)
    assert await wake_words.async_get_shared_wake_words(hass).async_words() == []
    assert _imports(kitchen) == _imports(hall) == []


async def test_a_card_import_of_non_ascii_model_text_is_refused_as_a_wake_word(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
) -> None:
    """Model text that is not base64 gets the wake-word refusal, not unknown_error."""
    kitchen, hall, _ = panels
    reply = await _card(
        hass,
        hass_ws_client,
        type="panel_assistant/voice/import",
        name="hey_pickle.json",
        manifest=MANIFEST,
        model="\x80",
    )
    assert reply["error"]["code"] == "wake_word_refused", reply
    assert await wake_words.async_get_shared_wake_words(hass).async_words() == []
    assert _imports(kitchen) == _imports(hall) == []


async def test_a_card_import_never_replaces_a_kept_word_of_the_same_name(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
) -> None:
    kitchen, hall, _ = panels
    for peer in (kitchen, hall):
        peer.answers["voice.wake_words.import"] = _installed
    first = await _card(
        hass,
        hass_ws_client,
        type="panel_assistant/voice/import",
        name="hey_pickle.json",
        manifest=MANIFEST,
        model=base64.b64encode(MODEL).decode(),
    )
    assert first["success"], first
    await _until_imports(kitchen, 1)
    await _until_imports(hall, 1)
    shared = wake_words.async_get_shared_wake_words(hass)
    kept = await shared.async_words()

    reply = await _card(
        hass,
        hass_ws_client,
        type="panel_assistant/voice/import",
        name="hey_pickle.json",
        manifest=MANIFEST,
        model=base64.b64encode(MODEL + b"untested").decode(),
    )

    assert reply["error"]["code"] == "wake_word_name", reply
    # The model the panels use stays kept, and no panel is sent the new bytes.
    assert await shared.async_words() == kept
    model_dir = Path(hass.config.path(".storage", f"{DOMAIN}.wake_word_models"))
    model = model_dir / f"{kept[0].sha256}.tflite"
    assert await hass.async_add_executor_job(model.read_bytes) == MODEL
    assert len(_imports(kitchen)) == len(_imports(hall)) == 1


@pytest.mark.parametrize("held", [None, b"the owner's own model"])
async def test_removing_a_word_ends_its_repair_and_a_corrected_import_is_sent(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
    held: bytes | None,
) -> None:
    """The panel refused the word, or kept its own model of that name."""
    kitchen, hall, hall_entry = panels

    async def refused(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "refused",
            "code": "invalid_value",
            "result": {"error": "the model was not accepted by the wake-word engine"},
        }

    kitchen.answers["voice.wake_words.import"] = _installed
    hall.answers["voice.wake_words.import"] = refused
    if held is not None:
        await _report(hall, _word(held))

    async def upload(manifest: str) -> None:
        reply = await _card(
            hass,
            hass_ws_client,
            type="panel_assistant/voice/import",
            name="hey_pickle.json",
            manifest=manifest,
            model=base64.b64encode(MODEL).decode(),
        )
        assert reply["success"], reply
        await hass.async_block_till_done(wait_background_tasks=True)

    await _card(
        hass,
        hass_ws_client,
        type="panel_assistant/voice/set",
        wake_words=["okay_nabu"],
    )
    await upload(MANIFEST)
    repair = f"wake_word_{hall_entry.entry_id}_hey_pickle"
    assert ir.async_get(hass).async_get_issue(DOMAIN, repair) is not None
    sent = len(_imports(hall))

    reply = await _card(
        hass,
        hass_ws_client,
        type="panel_assistant/voice/remove",
        wake_word="hey_pickle",
    )
    assert reply["success"], reply
    await hass.async_block_till_done(wait_background_tasks=True)
    assert ir.async_get(hass).async_get_issue(DOMAIN, repair) is None

    # The panel no longer holds a model of its own, and the .json is corrected.
    await _report(hall)
    hall.answers["voice.wake_words.import"] = _installed
    corrected = json.dumps(json.loads(MANIFEST) | {"author": "Corrected"})
    await upload(corrected)
    assert len(_imports(hall)) == sent + 1
    assert _imports(hall)[-1]["args"]["manifest"] == corrected
    assert ir.async_get(hass).async_get_issue(DOMAIN, repair) is None


async def test_a_refusal_that_arrives_after_the_word_is_removed_raises_no_repair(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
) -> None:
    kitchen, hall, hall_entry = panels
    asked, answer = asyncio.Event(), asyncio.Event()

    async def refused(event: dict[str, Any]) -> dict[str, Any]:
        asked.set()
        await answer.wait()
        return {
            "outcome": "refused",
            "code": "invalid_value",
            "result": {"error": "the model was not accepted by the wake-word engine"},
        }

    kitchen.answers["voice.wake_words.import"] = _installed
    hall.answers["voice.wake_words.import"] = refused
    await _card(
        hass,
        hass_ws_client,
        type="panel_assistant/voice/set",
        wake_words=["okay_nabu"],
    )
    admin = await hass_ws_client(hass)

    async def send(**message: Any) -> None:
        # Not _card: it waits for the install that is still held here.
        await admin.send_json_auto_id(message)
        async with asyncio.timeout(10):
            reply = await admin.receive_json()
        assert reply["success"], reply

    await send(
        type="panel_assistant/voice/import",
        name="hey_pickle.json",
        manifest=MANIFEST,
        model=base64.b64encode(MODEL).decode(),
    )
    async with asyncio.timeout(5):
        await asked.wait()
    await send(type="panel_assistant/voice/remove", wake_word="hey_pickle")
    answer.set()
    await hass.async_block_till_done(wait_background_tasks=True)

    repair = f"wake_word_{hall_entry.entry_id}_hey_pickle"
    assert ir.async_get(hass).async_get_issue(DOMAIN, repair) is None


@pytest.mark.parametrize("full_disk", [False, True])
async def test_removing_a_word_deletes_the_sent_copies_and_reaches_a_panel_later(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
    fill_disk: Callable[[str], None],
    full_disk: bool,
) -> None:
    kitchen, hall, _ = panels
    for peer in (kitchen, hall):
        peer.answers["voice.wake_words.import"] = _installed
        peer.answers["voice.wake_words.remove"] = _installed
    await _card(
        hass,
        hass_ws_client,
        type="panel_assistant/voice/set",
        wake_words=["okay_nabu"],
    )
    await _card(
        hass,
        hass_ws_client,
        type="panel_assistant/voice/import",
        name="hey_pickle.json",
        manifest=MANIFEST,
        model=base64.b64encode(MODEL).decode(),
    )
    # The kitchen peer reports the copy it was sent; the hall peer has not yet.
    await _report(kitchen, _word(MODEL))
    await hass.async_block_till_done(wait_background_tasks=True)

    if full_disk:
        fill_disk(wake_words.STORAGE_KEY)
    reply = await _card(
        hass,
        hass_ws_client,
        type="panel_assistant/voice/remove",
        wake_word="hey_pickle",
    )

    assert reply["success"], reply
    assert reply["result"]["wake_words"] == ["okay_nabu"]
    assert "hey_pickle" not in [word["id"] for word in reply["result"]["words"]]
    assert [e["args"] for e in _removals(kitchen)] == [{"id": "hey_pickle"}]
    assert _removals(hall) == []
    # The hall peer reports the sent copy only now: it is asked to delete it too.
    await _report(hall, _word(MODEL))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert [e["args"] for e in _removals(hall)] == [{"id": "hey_pickle"}]
    # An owner's own model of that name is never touched.
    await _report(hall, _word(b"the owner's own model"))
    await hass.async_block_till_done(wait_background_tasks=True)
    # Give a wrongly sent remove time to reach the panel before counting.
    for _ in range(20):
        await asyncio.sleep(0.01)
    assert len(_removals(hall)) == 1
    # Neither a bundled word nor the last chosen word can be removed.
    refused = await _card(
        hass, hass_ws_client, type="panel_assistant/voice/remove", wake_word="okay_nabu"
    )
    assert refused["error"]["code"] == "wake_word_unavailable"


COMMUNITY_MANIFEST = (
    '{"type":"micro","wake_word":"Hey Pickle","author":"A. Trainer",'
    '"model":"hey_pickle.tflite","micro":{"probability_cutoff":0.9,'
    '"feature_step_size":10,"sliding_window_size":5}}'
)
MANIFEST_URL = "https://example.test/models/v2/hey_pickle.json"


def _pinned(**changes: Any) -> wake_words.CommunityWakeWord:
    return dataclasses.replace(
        wake_words.CommunityWakeWord(
            id="hey_pickle",
            wake_word="Hey Pickle",
            author="A. Trainer",
            license="Apache-2.0",
            license_url="https://example.test/LICENSE",
            source="https://example.test",
            manifest_url=MANIFEST_URL,
            manifest_sha256=hashlib.sha256(COMMUNITY_MANIFEST.encode()).hexdigest(),
            model_sha256=hashlib.sha256(MODEL).hexdigest(),
            model_bytes=len(MODEL),
        ),
        **changes,
    )


def test_the_community_list_is_the_apps_own() -> None:
    listed = json.loads(wake_words.DOWNLOADS.read_text())["models"]
    catalogue = wake_words.community_catalogue()
    # Every entry the app lists parses, so Panel Assistant offers the same words.
    assert list(catalogue) == [item["id"] for item in listed]
    assert catalogue["nocturna"].manifest_url.startswith("https://")


@pytest.mark.parametrize(
    ("pin", "reason"),
    [
        ({}, None),
        ({"model_sha256": "0" * 64}, "pinned SHA-256"),
        ({"manifest_sha256": "0" * 64}, "pinned SHA-256"),
        ({"model_bytes": len(MODEL) - 1}, "larger than the list says"),
        ({"author": "Somebody Else"}, "does not match the list entry"),
    ],
)
async def test_a_community_word_is_downloaded_once_checked_against_its_pins(
    hass: HomeAssistant,
    # Before the panels: their setup creates Home Assistant's client session.
    aioclient_mock: Any,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
    pin: dict[str, Any],
    reason: str | None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    kitchen, hall, _ = panels
    for peer in (kitchen, hall):
        peer.answers["voice.wake_words.import"] = _installed
    aioclient_mock.get(MANIFEST_URL, text=COMMUNITY_MANIFEST)
    aioclient_mock.get(
        "https://example.test/models/v2/hey_pickle.tflite", content=MODEL
    )
    with patch.dict(wake_words._CATALOGUE, {"hey_pickle": _pinned(**pin)}):
        reply = await _card(
            hass,
            hass_ws_client,
            type="panel_assistant/voice/add",
            wake_word="hey_pickle",
        )
    kept = await wake_words.async_get_shared_wake_words(hass).async_words()
    if reason is not None:
        assert reply["error"]["code"] == "wake_word_download_failed", reply
        assert _warned(caplog, reason)
        assert kept == []
        assert _imports(kitchen) == _imports(hall) == []
        return
    assert reply["success"], reply
    assert [(word.id, word.source) for word in kept] == [("hey_pickle", "community")]
    assert reply["result"]["wake_words"] == ["hey_pickle"]
    await _until_imports(kitchen, 1)
    await _until_imports(hall, 1)
    assert aioclient_mock.call_count == 2


async def test_a_community_model_that_arrives_in_pieces_is_read_whole(
    hass: HomeAssistant,
    aioclient_mock: Any,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,  # noqa: F811
    panels: tuple[SessionPanel, SessionPanel, MockConfigEntry],
) -> None:
    """A real download comes off the socket in several reads, not one."""
    from aiohttp import StreamReader
    from pytest_homeassistant_custom_component.test_util import aiohttp as mock_http

    kitchen, hall, _ = panels
    for peer in (kitchen, hall):
        peer.answers["voice.wake_words.import"] = _installed
    loop = asyncio.get_running_loop()

    class Streamed(mock_http.AiohttpClientMockResponse):
        @property
        def content(self) -> StreamReader:
            stream = StreamReader(AsyncMock(_reading_paused=False), limit=2**16)
            half = len(self.response) // 2
            stream.feed_data(self.response[:half])

            def rest() -> None:
                stream.feed_data(self.response[half:])
                stream.feed_eof()

            loop.call_soon(rest)
            return stream

    async def streamed(method: str, url: Any, data: Any) -> Streamed:
        return Streamed(method, url, response=MODEL)

    aioclient_mock.get(MANIFEST_URL, text=COMMUNITY_MANIFEST)
    aioclient_mock.get(
        "https://example.test/models/v2/hey_pickle.tflite", side_effect=streamed
    )
    with patch.dict(wake_words._CATALOGUE, {"hey_pickle": _pinned()}):
        reply = await _card(
            hass,
            hass_ws_client,
            type="panel_assistant/voice/add",
            wake_word="hey_pickle",
        )
    assert reply["success"], reply
    await _until_imports(kitchen, 1)


@pytest.mark.parametrize(
    ("word_id", "model"),
    [("hey_pickle", "\x80"), ("hey_pickle\n", base64.b64encode(MODEL).decode())],
)
async def test_malformed_import_is_skipped_without_saving_a_shared_word(
    hass: HomeAssistant, hass_storage: dict[str, Any], word_id: str, model: str
) -> None:
    await wake_words.async_get_shared_wake_words(hass).async_record(
        "source",
        {"manifest": MANIFEST, "model": model},
        {"id": word_id, "wake_word": "Hey Pickle"},
    )
    assert wake_words.STORAGE_KEY not in hass_storage
