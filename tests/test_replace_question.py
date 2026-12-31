"""The question in the add window: does this panel replace another one?"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterator
from contextlib import AbstractContextManager
from dataclasses import replace
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import InvalidData
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util import dt as dt_util

from custom_components.panel_assistant import (
    config_flow,
    replacement,
    replacement_flow,
    transport_sessions,
)
from custom_components.panel_assistant.client import (
    HaPaneldClient,
    PanelHealth,
    PanelSetupState,
)
from custom_components.panel_assistant.const import DOMAIN, SOURCE_USB_INSTALL
from custom_components.panel_assistant.discovery import markdown_literal
from custom_components.panel_assistant.install_jobs import InstallPhase
from custom_components.panel_assistant.install_network import PinnedPanelTarget

from . import replaced_panel_helpers
from .config_flow_helpers import _start_step, _zeroconf_info
from .config_flow_helpers import install_network_pin as install_network_pin
from .config_flow_helpers import install_release_catalog as install_release_catalog
from .replaced_panel_helpers import (
    BROKEN,
    EXTRA,
    FRESH,
    THIRD,
    CoreFile,
    Home,
    changes,
    ignored,
    later,
    until,
)
from .test_config_flow import (
    _final_proof,
    _finalizing_executor,
    _manager_for,
    _receipt,
)
from .test_local_account_transport import hass_storage as hass_storage
from .test_reinstalled_panel import _health
from .test_reinstalled_panel import network as network
from .test_replaced_panel import LISTED_OR_DELETED, SIGN_IN, _broken, _loaded
from .test_replaced_panel import expected_lingering_timers as expected_lingering_timers
from .test_replaced_panel import home as home
from .test_transport import forced_socket_cleanup as forced_socket_cleanup

pytestmark = pytest.mark.usefixtures("hass_storage", "forced_socket_cleanup")

# Where the new panel of these tests answers, unless it is at the broken one's.
NEXT = replace(FRESH, address="192.168.1.23")
WHERE = pytest.mark.parametrize(
    "new", [NEXT, replace(FRESH, address=BROKEN.address)], ids=["elsewhere", "same ip"]
)
NONE = "none"


@pytest.fixture(autouse=True)
def add_window(install_network_pin: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator:
    """An add window whose panels have finished their own setup."""
    # The minute in which a panel that has just gone may still come back.
    monkeypatch.setattr(
        transport_sessions, "SESSION_LOST_GRACE", timedelta(milliseconds=10)
    )
    jobs = MagicMock(async_find_active=AsyncMock(return_value=None))
    monkeypatch.setattr(
        config_flow, "async_get_install_job_manager", AsyncMock(return_value=jobs)
    )
    monkeypatch.setattr(
        config_flow.HaPaneldConfigFlow,
        "_async_unclaimed_install_of",
        AsyncMock(return_value=None),
    )
    install_network_pin.pin.side_effect = lambda _hass, address: PinnedPanelTarget(
        original=address, pinned=address
    )
    ready = PanelSetupState(complete=True, accepts_handover=True)
    with patch.object(
        HaPaneldClient, "async_get_setup_state", AsyncMock(return_value=ready)
    ):
        yield


async def _silent(home: Home, entry_id: str) -> None:
    """The broken panel's last session no longer counts as reconnecting."""
    entry = home.hass.config_entries.async_get_entry(entry_id)
    if entry is not None:
        await until(
            lambda: not entry.runtime_data.coordinator.available, "the panel is away"
        )


async def _send(home: Home, step: dict[str, Any], **answer: str) -> dict[str, Any]:
    result = await home.hass.config_entries.flow.async_configure(
        step["flow_id"], answer
    )
    await home.hass.async_block_till_done()
    return result


async def _add_by_address(home: Home, panel: Any) -> dict[str, Any]:
    """Type the panel's address and choose to connect it, as an owner does."""
    home.switch_on(panel)
    step = await _send(
        home, await _start_step(home.hass, "add_panel"), **{CONF_ADDRESS: panel.address}
    )
    if step["type"] == "menu":
        step = await _send(home, step, next_step_id="connect_found")
    return step


async def _card(home: Home, panel: Any) -> dict[str, Any]:
    """Open the card of a panel that Home Assistant found."""
    home.switch_on(panel)
    card = await home.hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": "zeroconf"},
        data=_zeroconf_info(discovery_id=panel.did, host=panel.address),
    )
    assert card.get("step_id") == "confirm_discovery"
    return await _send(home, card)


def _offered(step: dict[str, Any]) -> dict[str, str]:
    """The answers, by what they stand for."""
    assert step.get("step_id") == "replaces", step
    options = step["data_schema"].schema["replaces"].config["options"]
    return {option["value"]: option["label"] for option in options}


def _likely(step: dict[str, Any]) -> str:
    """The answer that is selected when the question opens."""
    (marker,) = step["data_schema"].schema
    return marker.description["suggested_value"]


def _listed(home: Home) -> list[str]:
    return [entry.entry_id for entry in home.hass.config_entries.async_entries(DOMAIN)]


@LISTED_OR_DELETED
@WHERE
async def test_the_chosen_panel_is_replaced(home: Home, deleted: bool, new) -> None:
    """The owner names the broken panel, confirms, and everything of it stays."""
    entry_id, was, _ = await _broken(home, deleted=deleted)
    await _silent(home, entry_id)

    question = await _add_by_address(home, new)
    assert _likely(question) == NONE
    today = dt_util.now().date().isoformat()
    assert _offered(question) == {
        NONE: "No, it is an extra panel",
        entry_id: f"Yes, it replaces Study wall (Study), deleted on {today}"
        if deleted
        else "Yes, it replaces Study wall (Study), which does not answer",
    }
    consent = await _send(home, question, replaces=entry_id)
    assert consent.get("step_id") == "replace_confirm"
    assert not consent["errors"]
    assert consent["description_placeholders"] == {
        "old_panel": markdown_literal("Study wall (Study)"),
        "taken": "",
    }
    end = await _send(home, consent)

    assert (end["type"], end["reason"]) == ("abort", "replacement_successful")
    assert _listed(home) == [entry_id]
    entry = home.entry(entry_id)
    assert (entry.unique_id, entry.data[CONF_ADDRESS]) == (new.did, new.address)
    assert await home.call(new) == "accepted"
    assert home.place(entry_id, without=EXTRA) == was
    await home.saved(entry_id)
    assert await home.offers_undo(entry_id)


@LISTED_OR_DELETED
@WHERE
async def test_an_extra_panel_is_added_beside_the_broken_one(
    home: Home, deleted: bool, new
) -> None:
    """The default answer adds the panel as ever and leaves the other alone."""
    entry_id, was, _ = await _broken(home, deleted=deleted)
    await _silent(home, entry_id)

    end = await _send(home, await _add_by_address(home, new), replaces=NONE)

    assert end["type"] == "create_entry"
    added = end["result"]
    assert (added.unique_id, added.data[CONF_ADDRESS]) == (new.did, new.address)
    assert added.entry_id != entry_id
    assert await home.call(new) == "accepted"
    if deleted:
        assert [place.entry_id for place in await home.places()] == [entry_id]
    else:
        assert home.entry(entry_id).unique_id == BROKEN.did
        assert home.place(entry_id) == was


@WHERE
async def test_a_discovered_panel_asks_too(home: Home, new) -> None:
    """Its card leads to the same question, and goes away with the answer."""
    entry_id, _, _ = await _broken(home)
    await _silent(home, entry_id)
    question = await _card(home, new)
    assert set(_offered(question)) == {NONE, entry_id}
    # Closed at the question or the consent and opened again, the card asks again.
    for _ in range(2):
        question = await home.hass.config_entries.flow.async_configure(
            question["flow_id"]
        )
        assert set(_offered(question)) == {NONE, entry_id}
        consent = await _send(home, question, replaces=entry_id)
        assert consent.get("step_id") == "replace_confirm"
    question = await home.hass.config_entries.flow.async_configure(question["flow_id"])

    end = await _send(home, await _send(home, question, replaces=entry_id))

    assert end.get("reason") == "replacement_successful"
    assert home.entry(entry_id).unique_id == new.did
    assert not home.hass.config_entries.flow.async_progress_by_handler(DOMAIN)


async def test_opening_a_card_again_adds_nothing(home: Home) -> None:
    """Closed at the question, and the old panel is back: nothing left to replace."""
    entry_id, _, _ = await _broken(home)
    await _silent(home, entry_id)
    question = await _card(home, NEXT)
    assert set(_offered(question)) == {NONE, entry_id}
    home.switch_on(BROKEN)
    await home.poll(entry_id)

    question = await home.hass.config_entries.flow.async_configure(question["flow_id"])

    assert set(_offered(question)) == {NONE}
    assert _listed(home) == [entry_id]
    end = await _send(home, question, replaces=NONE)
    assert end["type"] == "create_entry"


async def test_a_card_open_twice_waits_for_the_consent(home: Home) -> None:
    """One browser answers the question while another still opens the card."""
    entry_id, _, _ = await _broken(home)
    await _silent(home, entry_id)
    question = await _card(home, NEXT)
    configure = home.hass.config_entries.flow.async_configure
    looking, look = asyncio.Event(), asyncio.Event()

    async def setup_state(_: HaPaneldClient) -> PanelSetupState:
        looking.set()
        await look.wait()
        return PanelSetupState(complete=True, accepts_handover=True)

    with patch.object(HaPaneldClient, "async_get_setup_state", setup_state):
        opening = asyncio.ensure_future(configure(question["flow_id"]))
        await looking.wait()
        answering = asyncio.ensure_future(
            configure(question["flow_id"], {"replaces": entry_id})
        )
        await asyncio.sleep(0.1)
        look.set()
        steps = await asyncio.gather(opening, answering)

    assert [step["step_id"] for step in steps] == ["replace_confirm"] * 2
    assert home.entry(entry_id).unique_id == BROKEN.did


@pytest.mark.parametrize("then", ["opened", "answered"])
async def test_a_card_opened_again_stops_what_was_still_looking(
    home: Home, then: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Looking for the old panel takes seconds, and the window was closed."""
    first, _, _ = await _broken(home)
    second, _ = await home.add(THIRD)
    home.switch_off(THIRD)
    await home.poll(second)
    for entry_id in (first, second):
        await _silent(home, entry_id)
    consent = await _send(home, await _card(home, NEXT), replaces=first)
    configure = home.hass.config_entries.flow.async_configure
    looking, look = asyncio.Event(), asyncio.Event()

    async def sign_of_life(*_: Any) -> None:
        looking.set()
        await look.wait()

    monkeypatch.setattr(replacement_flow, "async_sign_of_life", sign_of_life)
    confirmed = asyncio.ensure_future(configure(consent["flow_id"], {}))
    await looking.wait()

    step = await configure(consent["flow_id"])
    assert set(_offered(step)) == {NONE, first, second}
    if then == "answered":
        step = await configure(consent["flow_id"], {"replaces": second})
    look.set()

    assert (await confirmed).get("step_id") == step["step_id"]
    assert _listed(home) == [first, second]
    assert home.entry(first).unique_id == BROKEN.did
    assert home.entry(second).unique_id == THIRD.did


async def test_a_consent_left_open_elsewhere_does_not_answer_the_question(
    home: Home,
) -> None:
    """Its Submit is empty, and the card asks the question again by then."""
    entry_id, _, _ = await _broken(home)
    await _silent(home, entry_id)
    consent = await _send(home, await _card(home, NEXT), replaces=entry_id)
    await home.hass.config_entries.flow.async_configure(consent["flow_id"])

    with pytest.raises(InvalidData):
        await _send(home, consent)

    assert _listed(home) == [entry_id]
    assert home.entry(entry_id).unique_id == BROKEN.did


async def test_a_card_is_closed_when_its_panel_takes_a_place_by_address(
    home: Home,
) -> None:
    """The owner saw the card, and typed the address all the same."""
    entry_id, _, _ = await _broken(home)
    await _silent(home, entry_id)
    home.switch_on(NEXT)
    await home.hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": "zeroconf"},
        data=_zeroconf_info(host=NEXT.address),
    )

    await _send(
        home, await _send(home, await _add_by_address(home, NEXT), replaces=entry_id)
    )

    assert home.entry(entry_id).unique_id == NEXT.did
    assert not home.hass.config_entries.flow.async_progress_by_handler(DOMAIN)


@pytest.mark.parametrize("why", ["it answers", "unfinished", "no lasting identity"])
async def test_a_panel_that_cannot_give_its_place_is_not_offered(
    home: Home, why: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With nothing to offer, the window has no new step."""
    entry_id, _ = await home.add(BROKEN)
    if why == "unfinished":
        monkeypatch.setattr(replacement, "_SAVE_POLL", 60)
        await home.give(entry_id, THIRD)
        home.switch_off(THIRD)
    elif why == "no lasting identity":
        entry = home.entry(entry_id)
        data = {**entry.data, "installation_identity": False}
        home.hass.config_entries.async_update_entry(entry, data=data)
        home.switch_off(BROKEN)
    if why != "it answers":
        await home.poll(entry_id)
        await _silent(home, entry_id)

    end = await _add_by_address(home, NEXT)

    assert end["type"] == "create_entry"


async def test_a_usb_install_adds_its_panel_without_asking(home: Home) -> None:
    """No window is open that could show the question."""
    entry_id, _, _ = await _broken(home)
    await _silent(home, entry_id)
    home.switch_on(NEXT)

    end = await home.hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USB_INSTALL},
        data={CONF_ADDRESS: NEXT.address},
    )

    assert end["type"] == "create_entry"
    assert home.entry(entry_id).unique_id == BROKEN.did


@LISTED_OR_DELETED
async def test_an_old_panel_that_answers_keeps_its_place(
    home: Home, deleted: bool
) -> None:
    """It wakes while the consent is open. Switched off again, it is replaced."""
    entry_id, _, _ = await _broken(home, deleted=deleted)
    await _silent(home, entry_id)
    consent = await _send(home, await _add_by_address(home, NEXT), replaces=entry_id)
    home.switch_on(BROKEN)
    before = await home.stored()

    refused = await _send(home, consent)

    assert refused.get("errors") == {"base": "old_panel_answers"}
    assert await home.stored() == before
    home.switch_off(BROKEN)
    end = await _send(home, refused)
    assert end.get("reason") == "replacement_successful"


@pytest.mark.parametrize("why", ["deleted", "deleted, answers", "app too old"])
async def test_an_old_panel_that_still_calls_keeps_its_place(
    home: Home, why: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever it was told when it opened a connection just now."""
    entry_id, _, _ = await _broken(home, deleted=why != "app too old")
    await _silent(home, entry_id)
    consent = await _send(home, await _add_by_address(home, NEXT), replaces=entry_id)
    if why == "app too old":
        hello = replaced_panel_helpers._hello
        old = {"protocol": {"min": 99, "max": 99}}
        monkeypatch.setattr(
            replaced_panel_helpers, "_hello", lambda channels: hello(channels) | old
        )
    elif why == "deleted, answers":
        home.switch_on(BROKEN)
    assert await home.call(BROKEN) != "accepted"
    before = await home.stored()

    refused = await _send(home, consent)

    # It is told how long to wait for one that calls, also when it answers too.
    assert refused.get("errors") == {"base": "old_panel_called"}
    assert await home.stored() == before


async def test_a_panel_that_connects_again_is_no_longer_offered(home: Home) -> None:
    """The place on the open form is in use by the time the owner confirms."""
    entry_id, was, _ = await _broken(home)
    await _silent(home, entry_id)
    consent = await _send(home, await _add_by_address(home, NEXT), replaces=entry_id)
    client, answer = await home.connect(BROKEN)
    assert answer == "accepted"

    end = await _send(home, consent)

    assert (end["type"], end["reason"]) == ("abort", "replacement_changed")
    assert home.entry(entry_id).unique_id == BROKEN.did
    assert home.place(entry_id) == was
    await client.close()


@LISTED_OR_DELETED
async def test_a_place_given_away_in_another_window_stays_there(
    home: Home, deleted: bool
) -> None:
    """Two new panels, two open windows, one broken panel."""
    entry_id, was, _ = await _broken(home, deleted=deleted)
    await _silent(home, entry_id)
    slower = await _send(home, await _add_by_address(home, THIRD), replaces=entry_id)
    quicker = await _send(home, await _add_by_address(home, NEXT), replaces=entry_id)
    end = await _send(home, quicker)
    assert end.get("reason") == "replacement_successful"
    # It connects, and is then switched off to be mounted.
    assert await home.call(NEXT) == "accepted"
    await home.saved(entry_id)
    home.switch_off(NEXT)
    await home.poll(entry_id)
    await _silent(home, entry_id)

    end = await _send(home, slower)

    assert (end["type"], end["reason"]) == ("abort", "replacement_changed")
    assert home.entry(entry_id).unique_id == NEXT.did
    assert changes(was, home.place(entry_id, without=EXTRA)) == {}


@pytest.mark.parametrize("by", ["a state", "an entity"])
async def test_the_consent_names_the_entity_ids_that_are_gone(
    home: Home, by: str
) -> None:
    """Something else took one of a deleted panel's entity IDs."""
    entry_id, was, _ = await _broken(home, deleted=True)
    taken = sorted(was["entities"])[0]
    if by == "a state":
        home.hass.states.async_set(taken, "on")
    else:
        domain, name = taken.split(".")
        other = er.async_get(home.hass).async_get_or_create(
            domain, "demo", "x", suggested_object_id=name
        )
        assert other.entity_id == taken

    consent = await _send(home, await _add_by_address(home, NEXT), replaces=entry_id)

    lines = consent["description_placeholders"]["taken"].splitlines()
    assert [line for line in lines if line.startswith("- ")] == [f"- `{taken}`"]


@LISTED_OR_DELETED
@pytest.mark.parametrize("answer", ["extra", "replaces"])
async def test_a_window_left_at_the_question_cannot_add_the_panel_twice(
    home: Home, deleted: bool, answer: str
) -> None:
    """Its panel has taken the place through another window in the meantime."""
    entry_id, was, _ = await _broken(home, deleted=deleted)
    await _silent(home, entry_id)
    late = await _add_by_address(home, NEXT)
    quicker = await _send(home, await _add_by_address(home, NEXT), replaces=entry_id)
    if answer == "replaces":
        late = await _send(home, late, replaces=entry_id)
    assert (await _send(home, quicker)).get("reason") == "replacement_successful"

    end = await _send(home, late, **({"replaces": NONE} if answer == "extra" else {}))

    assert end.get("reason") == "already_configured"
    assert _listed(home) == [entry_id]
    assert await home.call(NEXT) == "accepted"
    await home.saved(entry_id)
    assert changes(was, home.place(entry_id, without=EXTRA)) == {}
    assert await home.offers_undo(entry_id)


async def test_an_extra_panel_never_deletes_a_finished_replacement(home: Home) -> None:
    """Both answers were given while the other window still looked at the panel."""
    entry_id, was, _ = await _broken(home)
    await _silent(home, entry_id)
    extra = await _add_by_address(home, NEXT)
    consent = await _send(home, await _add_by_address(home, NEXT), replaces=entry_id)
    reads, answer = [], asyncio.Event()

    async def setup_state(*_: Any) -> PanelSetupState:
        reads.append(1)
        if len(reads) == 1:
            await answer.wait()
        return PanelSetupState(complete=True, accepts_handover=True)

    with patch.object(HaPaneldClient, "async_get_setup_state", setup_state):
        slow = asyncio.ensure_future(_send(home, extra, replaces=NONE))
        await until(lambda: reads, "the first window reads the panel")
        configure = home.hass.config_entries.flow.async_configure
        assert (await configure(consent["flow_id"], {})).get("reason") == (
            "replacement_successful"
        )
        answer.set()
        end = await slow

    assert end.get("reason") == "already_configured"
    assert _listed(home) == [entry_id]
    assert await home.call(NEXT) == "accepted"
    assert changes(was, home.place(entry_id, without=EXTRA)) == {}


@LISTED_OR_DELETED
async def test_a_second_press_does_not_say_that_nothing_changed(
    home: Home, deleted: bool
) -> None:
    """Two tabs, or a browser that sends the request again."""
    entry_id, _, _ = await _broken(home, deleted=deleted)
    await _silent(home, entry_id)
    consent = await _send(home, await _add_by_address(home, NEXT), replaces=entry_id)

    ends = await asyncio.gather(_send(home, consent), _send(home, consent))

    assert home.entry(entry_id).unique_id == NEXT.did
    assert "replacement_successful" in [end.get("reason") for end in ends]
    assert "replacement_changed" not in [end.get("reason") for end in ends]


@pytest.mark.parametrize("answer", ["extra", "replaces"])
async def test_the_new_panel_is_looked_at_again_after_the_answer(
    home: Home, answer: str
) -> None:
    """The form can stay open for days. Its address has another panel by then."""
    entry_id, was, _ = await _broken(home)
    await _silent(home, entry_id)
    step = await _add_by_address(home, NEXT)
    given: dict[str, str] = {"replaces": NONE}
    if answer == "replaces":
        step, given = await _send(home, step, replaces=entry_id), {}
    home.switch_off(NEXT)

    unreachable = await _send(home, step, **given)

    assert unreachable.get("errors") == {"base": "cannot_connect"}
    assert _listed(home) == [entry_id]
    assert home.entry(entry_id).unique_id == BROKEN.did
    assert home.place(entry_id) == was

    step = await _add_by_address(home, NEXT)
    if answer == "replaces":
        step = await _send(home, step, replaces=entry_id)
    home.switch_on(replace(THIRD, address=NEXT.address))

    asked_again = await _send(home, step, **given)

    assert set(_offered(asked_again)) == {NONE, entry_id}
    # What was agreed for the first panel is not agreed for this one.
    consent = await _send(home, asked_again, replaces=entry_id)
    assert consent.get("step_id") == "replace_confirm"
    assert _listed(home) == [entry_id]
    assert home.place(entry_id) == was


@pytest.mark.parametrize("answer", ["extra", "replaces"])
async def test_a_panel_that_stops_saying_which_it_is_is_not_added(
    home: Home, answer: str
) -> None:
    """The entry would hold the identity the panel had, which may be another's."""
    entry_id, was, _ = await _broken(home)
    await _silent(home, entry_id)
    step = await _add_by_address(home, NEXT)
    given: dict[str, str] = {"replaces": NONE}
    if answer == "replaces":
        step, given = await _send(home, step, replaces=entry_id), {}
    _hide_identity(home, NEXT)

    end = await _send(home, step, **given)

    assert end.get("reason") == "replacement_changed"
    assert _listed(home) == [entry_id]
    assert home.place(entry_id) == was


@pytest.mark.parametrize("installed", [False, True], ids=["found", "installed"])
async def test_a_panel_without_an_identity_is_not_given_the_last_ones(
    home: Home, installed: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another panel was looked at first, in the same window."""
    entry_id, _, _ = await _broken(home)
    await _silent(home, entry_id)
    question = await _add_by_address(home, NEXT)
    home.switch_off(NEXT)
    form = await _send(home, question, replaces=NONE)
    assert form.get("errors") == {"base": "cannot_connect"}
    if installed:
        install = await _typed_install(home, monkeypatch, THIRD)
        install.health = _without_identity(install.health)
        install.switch_on()
        with install.proven():
            end = await _send(home, form, **{CONF_ADDRESS: install.panel.address})
    else:
        home.switch_on(THIRD)
        _hide_identity(home, THIRD)
        menu = await _send(home, form, **{CONF_ADDRESS: THIRD.address})
        end = await _send(home, menu, next_step_id="connect_found")

    assert end["type"] == "create_entry"
    assert end["result"].unique_id is None


def _hide_identity(home: Home, panel: Any) -> None:
    """Have the app there no longer say which panel it is."""
    answers = home.network.answers
    answers[panel.address] = _without_identity(answers[panel.address])


def _without_identity(health: PanelHealth) -> PanelHealth:
    return replace(
        health,
        discovery_id=None,
        legacy_discovery_id=None,
        installation_identity=False,
    )


@SIGN_IN
async def test_a_listed_panel_that_still_calls_keeps_its_place(
    home: Home, managed: bool
) -> None:
    """The new panel has its old address, so its entry refuses its calls."""
    entry_id, was, grant = await _broken(home, managed=managed)
    await _silent(home, entry_id)
    new = replace(FRESH, address=BROKEN.address)
    consent = await _send(home, await _add_by_address(home, new), replaces=entry_id)
    await home.poll(entry_id)
    assert await home.call(replace(BROKEN, address="192.168.1.99"), grant) != "accepted"

    refused = await _send(home, consent)

    assert refused.get("errors") == {"base": "old_panel_called"}
    assert home.entry(entry_id).unique_id == BROKEN.did
    assert home.place(entry_id) == was


async def test_the_wait_the_window_asks_for_is_long_enough(home: Home) -> None:
    """A panel told that it was removed calls every 15 minutes."""
    entry_id, _, _ = await _broken(home, deleted=True)
    consent = await _send(home, await _add_by_address(home, NEXT), replaces=entry_id)
    await home.call(BROKEN)
    refused = await _send(home, consent)
    assert refused.get("errors") == {"base": "old_panel_called"}
    strings = await async_get_translations(home.hass, "en", "config", [DOMAIN])
    text = strings[f"component.{DOMAIN}.config.error.old_panel_called"]
    minutes = re.search(r"wait (\d+) minutes", text)
    assert minutes is not None
    with later(timedelta(minutes=15)):  # its next call may be a moment away
        refused = await _send(home, refused)
    assert refused.get("errors") == {"base": "old_panel_called"}

    with later(timedelta(minutes=int(minutes[1]))):
        end = await _send(home, refused)

    assert end.get("reason") == "replacement_successful"


@pytest.mark.parametrize(
    "where",
    [
        "its card",
        "the other address of its card",
        "installed again",
        "installed again, its card",
    ],
)
async def test_a_deleted_panel_is_looked_for_where_it_may_be(
    home: Home, where: str
) -> None:
    """A waiting card says where; a new identity is still the same device."""
    entry_id, _, _ = await _broken(home, deleted=True)
    alive, other = BROKEN, "fd00::99"
    if where.startswith("installed again"):
        alive = replace(alive, did="e" * 64)
    if where.endswith("its card"):
        alive = replace(alive, address="192.168.1.99")
    home.switch_on(alive)
    if where.endswith("its card"):
        card = await home.hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": "zeroconf"},
            data=_zeroconf_info(
                discovery_id=alive.did,
                host=alive.address,
                ip_addresses=[alive.address, other],
            ),
        )
        assert card.get("step_id") == "confirm_discovery"
    consent = await _send(home, await _add_by_address(home, NEXT), replaces=entry_id)
    if where == "the other address of its card":
        home.switch_off(alive)
        home.switch_on(replace(alive, address=other))

    refused = await _send(home, consent)

    assert refused.get("errors") == {"base": "old_panel_answers"}


async def test_a_name_cannot_change_the_look_of_the_consent(home: Home) -> None:
    """The owner reads it to decide."""
    entry_id, _, _ = await _broken(home)
    await _silent(home, entry_id)
    devices = dr.async_get(home.hass)
    device = devices.async_get_device_by_identifier((DOMAIN, entry_id), entry_id)
    assert device is not None
    devices.async_update_device(device.id, name_by_user="a\n\n# b")

    consent = await _send(home, await _add_by_address(home, NEXT), replaces=entry_id)

    shown = consent["description_placeholders"]["old_panel"]
    assert shown == markdown_literal("a # b (Study)")


# --- after an install ---


class Install:
    """The app, installed over the network on a panel and waiting to be added."""

    def __init__(self, home: Home, monkeypatch: pytest.MonkeyPatch, panel: Any) -> None:
        """Have the finished install and its panel answer."""
        self.home = home
        self.receipt = replace(
            _receipt(InstallPhase.HEALTHY_UNCLAIMED), installed_by_job=True
        )
        self.panel = replace(panel, address=self.receipt.target.address)
        self.manager = _manager_for(self.receipt)
        self.executor = _finalizing_executor(home.hass, self.manager)
        self.health = replace(
            _health(panel.did, panel.link), version=self.receipt.artifact.version_name
        )
        self.switch_on()
        self.setup = MagicMock()
        monkeypatch.setattr(config_flow, "async_request_device_setup", self.setup)
        monkeypatch.setattr(config_flow, "async_offer_ha_url", AsyncMock())
        monkeypatch.setattr(
            config_flow,
            "async_get_install_executor",
            AsyncMock(return_value=self.executor),
        )

    def switch_on(self) -> None:
        """Have the panel answer with the version that was installed."""
        target = self.receipt.target
        for address in (target.address, target.pinned_address):
            self.home.network.answers[address] = self.health

    def switch_off(self) -> None:
        """Have the panel answer neither by its name nor by its address."""
        target = self.receipt.target
        for address in (target.address, target.pinned_address):
            self.home.switch_off(replace(self.panel, address=address))

    def proven(self) -> AbstractContextManager[object]:
        """The installer finds the panel as it left it, if it answers."""

        async def health(client: HaPaneldClient) -> PanelHealth:
            return await self.home.network.health(client)

        return _final_proof(self.manager, health=health)

    async def finish(
        self, started_for: str | None = None, *, removed: bool = False
    ) -> dict[str, Any]:
        """The window's step after the install, which may have been for an entry."""
        window = await _start_step(self.home.hass, "add_panel")
        flow = self.home.hass.config_entries.flow._progress[window["flow_id"]]
        flow._pending_job_id = self.receipt.job_id
        flow._install_executor = self.executor
        if started_for is not None:
            flow._pending_reinstall_entry = self.home.entry(started_for)
            if removed:
                await self.home.remove(started_for)
        flow.cur_step = await flow.async_step_install_result()
        return flow.cur_step

    @property
    def is_held(self) -> bool:
        """Whether a window still holds the finished install."""
        return self.executor.is_finalizer_active(self.receipt.job_id)


async def _typed_install(
    home: Home, monkeypatch: pytest.MonkeyPatch, panel: Any
) -> Install:
    """A finished install that typing its panel's address leads to."""
    install = Install(home, monkeypatch, panel)
    jobs = await config_flow.async_get_install_job_manager(home.hass)
    jobs.async_find_active.return_value = install.receipt
    jobs.async_get = AsyncMock(return_value=install.receipt)
    install.manager.async_find_active = AsyncMock(return_value=install.receipt)
    return install


async def _at(home: Home, entry_id: str, address: str) -> None:
    """The entry's panel has this address."""
    entry = home.entry(entry_id)
    home.hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_ADDRESS: address}
    )
    await home.hass.async_block_till_done()


@pytest.mark.parametrize(
    "case", ["listed", "deleted", "same ip", "extra", "window closed"]
)
async def test_a_finished_install_asks_and_ends_its_own_work(
    home: Home, case: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An app installed over the network joins the same way as one found there."""
    entry_id, was, _ = await _broken(home, deleted=case == "deleted")
    install = Install(home, monkeypatch, FRESH)
    new = install.panel
    if case == "same ip":
        await _at(home, entry_id, new.address)
    await _silent(home, entry_id)
    with install.proven():
        question = await install.finish(entry_id if case == "same ip" else None)
        # Nobody holds the finished install while the owner thinks.
        assert not install.is_held
        assert set(_offered(question)) == {NONE, entry_id}
        if case == "extra":
            end = await _send(home, question, replaces=NONE)
            assert end["type"] == "create_entry"
            joined = end["result"]
            assert joined.entry_id != entry_id
        elif case == "window closed":
            consent = await _send(home, question, replaces=entry_id)
            disk = CoreFile(monkeypatch)
            disk.writable.clear()
            request = asyncio.ensure_future(_send(home, consent))
            await until(
                lambda: home.entry(entry_id).unique_id == new.did, "the change begins"
            )
            request.cancel()
            await asyncio.gather(request, return_exceptions=True)
            home.hass.config_entries.flow.async_abort(consent["flow_id"])
            # Until the change has ended, no other window may claim the install.
            assert install.is_held
            disk.writable.set()
            await _loaded(home, entry_id)
            await until(lambda: install.setup.called, "the follow-up")
            joined = home.entry(entry_id)
        else:
            consent = await _send(home, question, replaces=entry_id)
            end = await _send(home, consent)
            assert end.get("reason") == "replacement_successful"
            joined = home.entry(entry_id)

    transition = install.manager.async_transition
    transition.assert_awaited_once()
    assert transition.await_args.kwargs["consumed_entry_id"] == joined.entry_id
    assert not install.is_held
    install.setup.assert_called_once()
    assert install.setup.call_args.args[1] is joined
    assert joined.state is ConfigEntryState.LOADED
    # The panel says where it is by its address, whatever name was typed.
    await home.sign_in(replace(new, address="192.0.2.77"), managed=True)
    if case != "extra":
        assert home.place(entry_id, without=EXTRA) == was


async def test_the_old_panel_is_looked_for_again_after_a_failed_check(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The new panel did not answer at once, and the old one came back meanwhile."""
    entry_id, _, _ = await _broken(home, deleted=True)
    install = Install(home, monkeypatch, FRESH)
    with install.proven():
        consent = await _send(home, await install.finish(), replaces=entry_id)
        install.switch_off()
        again = await _send(home, consent)
        assert again.get("step_id") == "install_result"
        install.switch_on()
        home.switch_on(BROKEN)

        refused = await _send(home, again)

    assert refused.get("errors") == {"base": "old_panel_answers"}
    assert not install.is_held
    assert not _listed(home)


async def test_an_install_ends_at_the_entry_its_panel_got_meanwhile(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The panel was added another way while the consent was open."""
    entry_id, _, _ = await _broken(home, deleted=True)
    install = Install(home, monkeypatch, FRESH)
    with install.proven():
        consent = await _send(home, await install.finish(), replaces=entry_id)
        other, _ = await home.add(replace(FRESH, address="192.0.2.50"))

        end = await _send(home, consent)

    assert end.get("reason") == "already_configured"
    transition = install.manager.async_transition
    transition.assert_awaited_once()
    assert transition.await_args.kwargs["consumed_entry_id"] == other
    assert install.setup.call_args.args[1] is home.entry(other)
    assert not install.is_held
    assert [place.entry_id for place in await home.places()] == [entry_id]


async def test_a_repair_that_finishes_an_install_does_not_ask(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Repairs shows no such form."""
    entry_id, _, _ = await _broken(home)
    await _silent(home, entry_id)
    install = Install(home, monkeypatch, FRESH)
    with install.proven():
        end = await home.hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": "repair_finalize"},
            data={"job_id": install.receipt.job_id},
        )

    assert end["type"] == "create_entry"
    assert home.entry(entry_id).unique_id == BROKEN.did


@pytest.mark.parametrize("closed", [False, True], ids=["open", "closed"])
async def test_an_unexpected_failure_leaves_the_install_free(
    home: Home, monkeypatch: pytest.MonkeyPatch, closed: bool
) -> None:
    """Another window can then add the panel without a restart."""
    entry_id, _, _ = await _broken(home)
    await _silent(home, entry_id)
    install = Install(home, monkeypatch, FRESH)
    with install.proven():
        consent = await _send(home, await install.finish(), replaces=entry_id)
        begun, fail = asyncio.Event(), asyncio.Event()
        loop, reported = asyncio.get_running_loop(), []
        handler = loop.get_exception_handler()
        loop.set_exception_handler(lambda _, what: reported.append(what["exception"]))

        async def reload(_: str) -> None:
            begun.set()
            await fail.wait()
            raise HomeAssistantError("disk")

        with patch.object(home.hass.config_entries, "async_reload", reload):
            request = asyncio.ensure_future(_send(home, consent))
            await begun.wait()
            if closed:
                request.cancel()
            else:
                fail.set()
            with pytest.raises(
                asyncio.CancelledError if closed else HomeAssistantError
            ):
                await request
            fail.set()
            await until(lambda: not install.is_held, "the install is free")
        await home.hass.async_block_till_done()
        loop.set_exception_handler(handler)
    # With nobody left to tell, it is in Home Assistant's log.
    assert [str(error) for error in reported] == (["disk"] if closed else [])


@pytest.mark.parametrize("same_ip", [False, True])
async def test_the_question_leaves_an_ignored_card_alone(
    home: Home, monkeypatch: pytest.MonkeyPatch, same_ip: bool
) -> None:
    """The owner ignored the new panel's card before installing its app."""
    entry_id, _, _ = await _broken(home)
    install = Install(home, monkeypatch, FRESH)
    if same_ip:
        await _at(home, entry_id, install.panel.address)
    await _silent(home, entry_id)
    card = ignored(FRESH)
    await home.hass.config_entries.async_add(card)
    with install.proven():
        question = await install.finish(entry_id if same_ip else None)
        assert set(_offered(question)) == {NONE, entry_id}
        assert card.entry_id in _listed(home)

        end = await _send(home, await _send(home, question, replaces=entry_id))

    assert end.get("reason") == "replacement_successful"
    assert _listed(home) == [entry_id]


async def test_a_panel_deleted_during_the_install_gives_its_place_too(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The install was started at its address, as if to reinstall it."""
    entry_id, _, _ = await _broken(home)
    install = Install(home, monkeypatch, FRESH)
    await _at(home, entry_id, install.panel.address)
    await _silent(home, entry_id)
    with install.proven():
        question = await install.finish(entry_id, removed=True)
        end = await _send(home, await _send(home, question, replaces=entry_id))

    assert end.get("reason") == "replacement_successful"
    # The new panel may sign in without being asked, as after any install.
    await home.sign_in(replace(install.panel, address="192.0.2.77"), managed=True)


async def test_an_answer_is_not_kept_for_another_address(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The new panel went away, and the old one's app was installed again."""
    entry_id, was, _ = await _broken(home)
    await _silent(home, entry_id)
    consent = await _send(home, await _add_by_address(home, THIRD), replaces=entry_id)
    home.switch_off(THIRD)
    form = await _send(home, consent)
    assert form.get("errors") == {"base": "cannot_connect"}
    install = await _typed_install(home, monkeypatch, BROKEN)

    with install.proven():
        end = await _send(home, form, **{CONF_ADDRESS: install.panel.address})

    assert end.get("reason") == "already_configured"
    assert home.entry(entry_id).unique_id == BROKEN.did
    assert home.place(entry_id) == was


async def test_a_deleted_panel_reset_and_added_again_gets_its_place(
    home: Home,
) -> None:
    """The calls it made before it was reset are not another panel's."""
    entry_id, was, _ = await _broken(home, deleted=True)
    assert await home.call(BROKEN) != "accepted"
    home.switch_off(BROKEN)
    again = replace(BROKEN, did="e" * 64)

    question = await _add_by_address(home, again)
    assert _likely(question) == entry_id
    end = await _send(home, await _send(home, question, replaces=entry_id))

    assert end.get("reason") == "replacement_successful"
    assert await home.call(again) == "accepted"
    assert home.place(entry_id) == was


async def test_the_same_device_installed_again_is_offered_its_own_place(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A managed sign-in is not moved without asking, but the answer is likely."""
    entry_id, _, _ = await _broken(home, managed=True)
    install = Install(home, monkeypatch, replace(BROKEN, did="e" * 64))
    install.switch_off()
    await _at(home, entry_id, install.panel.address)
    await home.poll(entry_id)
    await _silent(home, entry_id)
    install.switch_on()
    with install.proven():
        question = await install.finish(entry_id)

    assert _likely(question) == entry_id


@pytest.mark.parametrize("over", ["network", "usb"])
async def test_an_extra_panel_at_a_silent_ones_address_is_installed_again(
    home: Home, monkeypatch: pytest.MonkeyPatch, over: str
) -> None:
    """It rejoins its own entry, not the silent one's, and nobody is asked."""
    entry_id, was, _ = await _broken(home)
    again = Install(home, monkeypatch, replace(FRESH, did="e" * 64))
    extra = replace(FRESH, address=again.panel.address)
    await _at(home, entry_id, extra.address)
    await _silent(home, entry_id)
    added = await _send(home, await _add_by_address(home, extra), replaces=NONE)
    extra_id = added["result"].entry_id
    await home.poll(extra_id)
    again.switch_off()
    await home.poll(extra_id)
    await _silent(home, extra_id)
    again.switch_on()
    again.setup.reset_mock()

    if over == "usb":
        end = await home.hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_USB_INSTALL},
            data={CONF_ADDRESS: extra.address},
        )
        assert end.get("reason") == "already_configured"
        assert again.setup.call_args.args[1] is home.entry(extra_id)
    else:
        with again.proven():
            await again.finish(entry_id)

    assert home.entry(extra_id).unique_id == "e" * 64
    assert home.entry(entry_id).unique_id == BROKEN.did
    assert len(_listed(home)) == 2
    assert home.place(entry_id)["entities"] == was["entities"]
