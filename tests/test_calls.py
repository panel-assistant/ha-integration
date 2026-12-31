"""A call from a dashboard to a panel, as the card and the panel see it."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any

import pytest
from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import calls
from custom_components.panel_assistant.const import DOMAIN

from .test_native import DESCRIPTORS
from .test_renderer_order import _webview
from .test_transport import DID, OTHER_DID, WsClientFactory, _receive, _send
from .test_transport_commands import Panel as NativePanel
from .test_transport_commands import _connect, _report
from .test_transport_commands import native as native
from .test_voice_stream import _second_entry

CHANNELS = [
    item
    for item in DESCRIPTORS
    if item["channel"] in ("camera_enabled", "intercom", "media")
]
CALLS = ["calls_v1", "notification_camera_v1", "talk_back_v1"]
OFFERS = ["state", "commands", "notifications_v2", "notification_rich_v1"]


class Caller:
    """The Broadcast card's side of a call, on one dashboard connection."""

    def __init__(self, client: Any) -> None:
        self.client = client
        self.id = 0

    async def start(self, *rooms: str, source: str | None = None) -> dict[str, Any]:
        reply = await _send(
            self.client,
            {"type": f"{DOMAIN}/call/start", "rooms": list(rooms)}
            | ({} if source is None else {"source": source}),
        )
        self.id = reply["id"]
        return reply

    async def rings(self, *rooms: str, source: str | None = None) -> None:
        reply = await self.start(*rooms, source=source)
        assert reply["success"], reply

    async def told(self) -> dict[str, Any]:
        message = await _receive(self.client)
        assert message["id"] == self.id, message
        event: dict[str, Any] = message["event"]
        return event

    async def hang_up(self) -> None:
        await _hang_up(self.client, self.id)


async def _hang_up(client: Any, subscription: int) -> None:
    reply = await _send(
        client, {"type": "unsubscribe_events", "subscription": subscription}
    )
    assert reply["success"], reply


@dataclass
class Room:
    """A panel that can be called."""

    hass: HomeAssistant
    panel: NativePanel
    id: str

    async def ring(self) -> dict[str, Any]:
        """The notification the panel is asked to show, and shows."""
        message = await _receive(self.panel.client)
        event: dict[str, Any] = message["event"]
        assert event["kind"] == "notification", event
        shown = await self.panel.answer(event["command_id"], "applied")
        assert shown["success"], shown
        notification: dict[str, Any] = event["notification"]
        return notification

    async def answer(self, ring: dict[str, Any]) -> dict[str, Any]:
        return await _send(
            self.panel.client,
            {"type": f"{DOMAIN}/call/answer", "call": ring["call"]},
        )

    async def talks(self, ring: dict[str, Any]) -> int:
        """Answer, and return the subscription that lasts as long as the call."""
        reply = await self.answer(ring)
        assert reply["success"], reply
        subscription: int = reply["id"]
        told = await _receive(self.panel.client)
        assert told["id"] == subscription, told
        assert told["event"] == {
            "kind": "talking",
            "caller": ring["title"].removesuffix(" is calling"),
        }
        return subscription

    async def ended(self, subscription: int) -> None:
        message = await _receive(self.panel.client)
        assert (message["id"], message["event"]) == (subscription, {"kind": "end"})

    def listed(self, ring: dict[str, Any]) -> bool:
        """Whether Home Assistant still lists this ring."""
        return ring["id"] in persistent_notification._async_get_or_create_notifications(
            self.hass
        )


type Rooms = Callable[..., Awaitable[Room]]


@pytest.fixture
async def rooms(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> Rooms:
    """Connect panels, the first being the ``native`` entry's."""
    entries = {"hall": (native, DID)}

    async def connect(
        name: str = "hall", camera_on: bool = True, features: list[str] = CALLS
    ) -> Room:
        if name not in entries:
            did = OTHER_DID if len(entries) == 1 else str(len(entries)) * 64
            entry = await _second_entry(hass, hass_read_only_user.id, did, name)
            entries[name] = entry, did
        entry, did = entries[name]
        panel = await _connect(
            hass,
            hass_ws_client,
            hass_read_only_access_token,
            OFFERS,
            channels=CHANNELS,
            sync=False,
            did=did,
            features=features,
        )
        for sync, reports in (
            ("full_begin", []),
            (
                "full_end",
                [{"channel": "camera_enabled", "state": "known", "value": camera_on}],
            ),
        ):
            reply = await _send(panel.client, _report(panel.token, sync, reports))
            assert reply["success"], reply
        await hass.async_block_till_done()
        return Room(hass, panel, entry.entry_id)

    return connect


@pytest.fixture
async def phone(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, hass_access_token: str
) -> Caller:
    """A signed-in person's own dashboard."""
    return Caller(await hass_ws_client(hass, hass_access_token))


async def test_a_phone_calls_a_panel_and_hangs_up(
    rooms: Rooms, phone: Caller, hass_admin_user: Any
) -> None:
    hass_admin_user.name = "Anna"
    hall = await rooms()
    await phone.rings(hall.id)
    assert await phone.told() == {"kind": "ringing", "rooms": {hall.id: "ringing"}}

    ring = await hall.ring()
    assert ring == {
        "id": ring["id"],
        "title": "Anna is calling",
        "message": "Answer to talk.",
        "prominence": "time-sensitive",
        "timeout": 30,
        "call": ring["call"],
    }
    assert hall.listed(ring)

    talking = await hall.talks(ring)
    answered = await phone.told()
    assert answered == {
        "kind": "answered",
        "room": hall.id,
        "name": answered["name"],
        "intercom": answered["intercom"],
        "camera": answered["camera"],
    }
    for key, suffix in (("intercom", "intercom"), ("camera", "camera_enabled")):
        entity = calls.er.async_get(hall.hass).async_get(answered[key])
        assert entity is not None and entity.unique_id.startswith(DID), suffix
    assert answered["intercom"] != answered["camera"]
    assert not hall.listed(ring), "nobody is asked to answer any more"

    await phone.hang_up()
    await hall.ended(talking)


async def test_the_panel_hangs_up(rooms: Rooms, phone: Caller) -> None:
    hall = await rooms()
    await phone.rings(hall.id)
    await phone.told()
    talking = await hall.talks(await hall.ring())
    await phone.told()
    await _hang_up(hall.panel.client, talking)
    assert await phone.told() == {"kind": "end", "rooms": {hall.id: "answered"}}
    # It can be called again at once.
    await phone.rings(hall.id)
    assert (await phone.told())["rooms"] == {hall.id: "ringing"}


@pytest.mark.parametrize("leaves", ["caller", "panel"])
async def test_a_lost_connection_ends_the_call_at_the_other_end(
    rooms: Rooms, phone: Caller, leaves: str
) -> None:
    hall = await rooms()
    await phone.rings(hall.id)
    await phone.told()
    talking = await hall.talks(await hall.ring())
    await phone.told()
    if leaves == "caller":
        await phone.client.close()
        await hall.ended(talking)
    else:
        await hall.panel.client.close()
        assert (await phone.told())["kind"] == "end"


async def test_a_caller_who_gives_up_stops_the_ringing(
    rooms: Rooms, phone: Caller
) -> None:
    hall = await rooms()
    await phone.rings(hall.id)
    await phone.told()
    ring = await hall.ring()
    await phone.hang_up()
    assert not hall.listed(ring)
    assert (await hall.answer(ring))["error"]["code"] == "not_found"


async def test_the_first_panel_to_answer_has_the_call(
    rooms: Rooms, phone: Caller
) -> None:
    hall, kitchen = await rooms(), await rooms("kitchen")
    await phone.rings(hall.id, kitchen.id)
    await phone.told()
    in_hall, in_kitchen = await hall.ring(), await kitchen.ring()
    talking = await kitchen.talks(in_kitchen)
    assert (await phone.told())["room"] == kitchen.id
    assert not hall.listed(in_hall)
    assert (await hall.answer(in_hall))["error"]["code"] == "not_found"
    # Its refusal changes nothing for the two who talk.
    await phone.hang_up()
    await kitchen.ended(talking)


async def test_dismissing_the_ring_declines_and_the_others_ring_on(
    rooms: Rooms, phone: Caller, hass: HomeAssistant
) -> None:
    hall, kitchen = await rooms(), await rooms("kitchen")
    await phone.rings(hall.id, kitchen.id)
    await phone.told()
    in_hall, in_kitchen = await hall.ring(), await kitchen.ring()
    persistent_notification.async_dismiss(hass, in_hall["id"])
    assert await phone.told() == {
        "kind": "ringing",
        "rooms": {hall.id: "declined", kitchen.id: "ringing"},
    }
    persistent_notification.async_dismiss(hass, in_kitchen["id"])
    assert await phone.told() == {
        "kind": "end",
        "rooms": {hall.id: "declined", kitchen.id: "declined"},
    }


async def test_a_call_nobody_answers_ends_by_itself(
    rooms: Rooms, phone: Caller, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(calls, "RING_SECONDS", 1)
    hall = await rooms()
    await phone.rings(hall.id)
    await phone.told()
    ring = await hall.ring()
    assert await phone.told() == {"kind": "end", "rooms": {hall.id: "no_answer"}}
    assert not hall.listed(ring)


async def test_a_forgotten_call_ends_at_both_ends(
    rooms: Rooms, phone: Caller, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(calls, "MAX_CALL_SECONDS", 0.2)
    hall = await rooms()
    await phone.rings(hall.id)
    await phone.told()
    talking = await hall.talks(await hall.ring())
    await phone.told()
    assert (await phone.told())["kind"] == "end"
    await hall.ended(talking)


def _set_renderer(native: MockConfigEntry, mode: str, engine: str | None) -> None:
    coordinator = native.runtime_data.coordinator
    status = replace(
        coordinator.data.status,
        renderer={"mode": mode, "state": "rendered"},
        webview=_webview(renderer={"engine": engine} if engine else None),
    )
    coordinator.data = replace(coordinator.data, status=status)


async def test_a_panel_that_rings_talks_or_calls_is_busy(
    rooms: Rooms,
    native: MockConfigEntry,
    phone: Caller,
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    hass_read_only_user.mock_policy({"entities": True})
    hall, kitchen = await rooms(), await rooms("kitchen")
    # GeckoView can place a call even though it cannot show an incoming one.
    _set_renderer(native, "builtin", "gecko")
    at_hall = Caller(await hass_ws_client(hass, hass_read_only_access_token))
    await at_hall.rings(kitchen.id, source=hall.id)
    await at_hall.told()
    busy = {
        "kind": "end",
        "rooms": {hall.id: "busy", kitchen.id: "busy"},
    }
    # The hall calls and the kitchen rings.
    await phone.rings(hall.id, kitchen.id)
    assert await phone.told() == busy
    talking = await kitchen.talks(await kitchen.ring())
    # Now they talk.
    await phone.rings(hall.id, kitchen.id)
    assert await phone.told() == busy
    at_kitchen = Caller(await hass_ws_client(hass, hass_read_only_access_token))
    refused = await at_kitchen.start(hall.id, source=kitchen.id)
    assert refused["error"]["code"] == "busy"
    # The refused calls left theirs alone.
    await at_hall.told()
    await at_hall.hang_up()
    await kitchen.ended(talking)


@pytest.mark.parametrize("camera_on", [True, False])
async def test_a_panel_calls_under_its_own_name_with_its_picture(
    rooms: Rooms,
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    camera_on: bool,
) -> None:
    hass_read_only_user.mock_policy({"entities": True})
    hall = await rooms(camera_on=camera_on)
    # The called panel's own camera is off: the caller's picture shows all the same.
    kitchen = await rooms("kitchen", camera_on=False)
    at_hall = Caller(await hass_ws_client(hass, hass_read_only_access_token))
    # A panel never rings for its own call.
    await at_hall.rings(hall.id, kitchen.id, source=hall.id)
    assert (await at_hall.told())["rooms"] == {kitchen.id: "ringing"}
    ring = await kitchen.ring()
    entry = hass.config_entries.async_get_entry(hall.id)
    assert entry is not None
    assert ring["title"] == f"{calls.panel_display_name(hass, entry)} is calling"
    assert ("camera" in ring) is camera_on
    if camera_on:
        entity = calls.er.async_get(hass).async_get(ring["camera"])
        assert entity is not None and entity.config_entry_id == hall.id
    await kitchen.talks(ring)
    assert (await at_hall.told())["camera"] is None


async def test_only_a_panels_own_account_calls_from_it(
    rooms: Rooms, phone: Caller
) -> None:
    hall, kitchen = await rooms(), await rooms("kitchen")
    refused = await phone.start(kitchen.id, source=hall.id)
    assert refused["error"]["code"] == "not_found"
    await kitchen.panel.nothing_sent()


async def test_a_user_who_may_only_look_rings_nobody(
    rooms: Rooms,
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    hall, kitchen = await rooms(), await rooms("kitchen")
    onlooker = Caller(await hass_ws_client(hass, hass_read_only_access_token))
    for source in (None, hall.id):
        refused = await onlooker.start(kitchen.id, source=source)
        assert refused["error"]["code"] == "unauthorized"
    await kitchen.panel.nothing_sent()
    assert not persistent_notification._async_get_or_create_notifications(hass)


async def test_panels_that_cannot_ring_say_why_and_are_sent_nothing(
    rooms: Rooms, phone: Caller, hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    old = await rooms(features=["notification_camera_v1", "talk_back_v1"])
    away = await _second_entry(hass, hass_read_only_user.id, "a" * 64, "away")
    await phone.rings(old.id, away.entry_id)
    assert await phone.told() == {
        "kind": "end",
        "rooms": {old.id: "unsupported", away.entry_id: "offline"},
    }
    await old.panel.nothing_sent()


@pytest.mark.parametrize(("mode", "engine"), [("builtin", "gecko"), ("external", None)])
async def test_only_panels_that_can_show_the_call_card_ring(
    rooms: Rooms, phone: Caller, native: MockConfigEntry, mode: str, engine: str | None
) -> None:
    hall, kitchen = await rooms(), await rooms("kitchen")
    _set_renderer(native, mode, engine)

    await phone.rings(hall.id, kitchen.id)
    assert await phone.told() == {
        "kind": "ringing",
        "rooms": {hall.id: "no_answer", kitchen.id: "ringing"},
    }
    await kitchen.ring()
    await hall.panel.nothing_sent()
    await phone.hang_up()


async def test_a_panel_that_will_not_show_the_ring_did_not_ring(
    rooms: Rooms, phone: Caller
) -> None:
    hall = await rooms()
    await phone.rings(hall.id)
    await phone.told()
    message = await _receive(hall.panel.client)
    ring = message["event"]["notification"]
    await hall.panel.answer(
        message["event"]["command_id"], "refused", code="hardware_unavailable"
    )
    assert await phone.told() == {"kind": "end", "rooms": {hall.id: "no_answer"}}
    assert not hall.listed(ring)
