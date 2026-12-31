"""A Home Assistant on real files, for the tests of a panel that takes over a place.

Core saves entries, entities, devices and sign-ins in separate files. What a
replacement keeps shows only with all of them real, across a restart, so these
tests start Core from the files that were on its disk, and nothing else.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, AbstractContextManager
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant import bootstrap, loader
from homeassistant.auth import auth_manager_from_config
from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_READ_ONLY
from homeassistant.config_entries import SOURCE_IGNORE, ConfigEntry, ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import label_registry as lr
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util.file import WriteError
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_test_home_assistant,
)

from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import (
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    DOMAIN,
)
from custom_components.panel_assistant.identity_records import CONF_MOVE
from custom_components.panel_assistant.removed_panels import (
    PanelPlace,
    async_load_removed_panels,
    panel_place,
)
from custom_components.panel_assistant.replacement import async_replace

from .test_local_account_transport import _CLIENT_ID, _exchange, _open
from .test_native import DESCRIPTORS, _hello, _observations, _report
from .test_reinstalled_panel import (
    LINK,
    MOVED,
    NEW,
    OLD,
    OTHER_LINK,
    Network,
    _health,
)
from .test_transport import WsClientFactory
from .test_transport_commands import _result

ENTRIES = "core.config_entries"
ENTITIES = "core.entity_registry"
DEVICES = "core.device_registry"
SIGN_INS = ("auth", f"{DOMAIN}.local_account")

# One or more controls of every kind an owner can change, not all sixty.
KEPT = (
    "buttons",
    "camera_enabled",
    "diag_cpu",
    "gesture",
    "identify",
    "media",
    "navbar",
    "relay1",
    "screen_off_timeout",
)
# The old model has these and a smaller one does not.
LOST = ("battery_level", "temperature")
# Only the new model has these.
EXTRA = ("illuminance", "proximity")
# The old panel had this once, and lost it before it broke.
RETIRED = ("zigbee_router",)

type Files = dict[str, str]
type Place = dict[str, Any]


@dataclass(frozen=True)
class Panel:
    """A panel on the network: its identities, its address and its controls."""

    did: str
    address: str
    link: str
    offers: tuple[str, ...]
    unsupported: tuple[str, ...] = ()


BROKEN = Panel(OLD, "192.0.2.8", LINK, KEPT + LOST, RETIRED)
HAD_MORE = replace(BROKEN, offers=KEPT + LOST + RETIRED, unsupported=())
FRESH = Panel(NEW, MOVED, OTHER_LINK, KEPT + LOST + EXTRA)
SMALLER = replace(FRESH, offers=KEPT + EXTRA, unsupported=LOST)
THIRD = Panel("c" * 64, "192.0.2.33", "3" * 64, KEPT + LOST + EXTRA)


async def until(done: Callable[[], object], what: str) -> None:
    """Wait for something Core does in its own time, and fail if it never does."""
    for _ in range(1500):
        if done():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"never happened: {what}")


async def _receive(
    client: Any, wanted: Callable[[dict[str, Any]], bool], what: str
) -> dict[str, Any]:
    """The first message that is wanted, past whatever else Core sends."""
    try:
        async with asyncio.timeout(15):
            while not wanted(message := await client.receive_json()):
                pass
    except TimeoutError:
        raise AssertionError(f"Home Assistant never sent {what}") from None
    return message


async def _ask(client: Any, message: dict[str, Any]) -> dict[str, Any]:
    """Send one message and wait for its answer."""
    await client.send_json_auto_id(message)
    return await _receive(
        client, lambda answer: answer["type"] == "result", "an answer"
    )


async def _asked(client: Any, op: str) -> dict[str, Any]:
    """Wait until Home Assistant asks the panel for this."""
    message = await _receive(
        client, lambda sent: sent.get("event", {}).get("op") == op, op
    )
    return message["event"]


class CoreFile:
    """One of Core's files, on a disk that can be full or slow."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, name: str = ENTRIES) -> None:
        """Stand between Core and the disk for this one file."""
        self.full = False
        self.writable = asyncio.Event()
        self.writable.set()
        write = Store._async_write_data

        async def _async_write_data(store: Store[Any], data: Any) -> None:
            if store.key == name:
                await self.writable.wait()
                if self.full:
                    raise WriteError("No space left on device")
            await write(store, data)

        monkeypatch.setattr(Store, "_async_write_data", _async_write_data)


class Home:
    """One household: its Home Assistant, that one's files, and its panels."""

    hass: HomeAssistant

    def __init__(
        self,
        root: Path,
        network: Network,
        connect: WsClientFactory,
        serve: Callable[..., Awaitable[Any]],
    ) -> None:
        """Remember where to start Home Assistant and how to reach it."""
        self.network = network
        self._root = root
        self._connect = connect
        self._serve = serve
        self._running: AbstractAsyncContextManager[HomeAssistant] | None = None
        self._starts = 0
        self._given: set[str] = set()
        self.owner = self.account = ""

    async def start(self, files: Mapping[str, str] | None = None) -> None:
        """Start Home Assistant from exactly these files, in place of the last."""
        await self.stop()
        self._starts += 1
        config = self._root / f"start{self._starts}"
        storage = config / ".storage"
        storage.mkdir(parents=True)
        self._given = set(files or {})
        for name, text in (files or {}).items():
            (storage / name).write_text(text)
        self._running = async_test_home_assistant(
            load_registries=False, config_dir=str(config)
        )
        hass = self.hass = await self._running.__aenter__()
        hass.data.pop(loader.DATA_CUSTOM_COMPONENTS, None)
        assert await bootstrap.async_load_base_functionality(hass)
        hass.auth = await auth_manager_from_config(hass, [], [])
        assert await async_setup_component(hass, "auth", {})
        assert await async_setup_component(hass, DOMAIN, {})
        await hass.async_block_till_done()
        self._http = await self._serve(hass.http.app)
        if not self.owner:
            self.owner = await self._account("Owner", GROUP_ID_ADMIN)
            self.account = await self._account("Panels", GROUP_ID_READ_ONLY)

    async def stop(self) -> None:
        """Stop the running Home Assistant, if any."""
        if self._running is None:
            return
        running, self._running = self._running, None
        for entry in self.hass.config_entries.async_entries(DOMAIN):
            if entry.state is ConfigEntryState.LOADED:
                await self.hass.config_entries.async_unload(entry.entry_id)
        await self.hass.async_stop(force=True)
        await running.__aexit__(None, None, None)

    async def _account(self, name: str, group: str) -> str:
        """The refresh token of a new account."""
        user = await self.hass.auth.async_create_user(name, group_ids=[group])
        token = await self.hass.auth.async_create_refresh_token(user, _CLIENT_ID)
        return token.token

    # --- files ----------------------------------------------------------------

    async def flush(self) -> None:
        """Have Core write now what it would write within ten seconds."""
        self.hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
        await self.hass.async_block_till_done()

    def files(self) -> Files:
        """What is on the disk at this moment.

        A listing can miss a file that Core is swapping for its next version, so
        the files this start was given are also looked up by name.
        """
        storage = Path(self.hass.config.path(".storage"))
        names = {path.name for path in storage.iterdir()} | self._given
        return {
            name: (storage / name).read_text()
            for name in sorted(names)
            if not name.startswith("tmp") and (storage / name).exists()
        }

    async def stored(self) -> dict[str, Any]:
        """Everything Home Assistant holds, as it would be saved now."""
        await self.flush()
        stored = {name: json.loads(text) for name, text in self.files().items()}
        # The last states, stamped with the time of the save.
        stored.pop("core.restore_state", None)
        for device in stored[DEVICES]["data"]["devices"]:
            # Home Assistant 2026.8 restamps a device whose card is refreshed,
            # even with nothing changed.
            del device["modified_at"]
        return stored

    async def saved(self, entry_id: str) -> None:
        """Core has written everything, and the replacement has nothing left to do."""
        await self.flush()
        await until(
            lambda: CONF_MOVE not in self.entry(entry_id).data, "the change ended"
        )
        await self.flush()

    # --- panels ---------------------------------------------------------------

    def entry(self, entry_id: str) -> ConfigEntry:
        """The entry as it is now, whichever start it is from."""
        entry = self.hass.config_entries.async_get_entry(entry_id)
        assert entry is not None, "the panel is not listed"
        return entry

    def switch_on(self, panel: Panel) -> None:
        """Have the panel answer at its address."""
        self.network.answers[panel.address] = _health(panel.did, panel.link)

    def switch_off(self, panel: Panel) -> None:
        """Have nothing answer at the panel's address."""
        self.network.answers[panel.address] = CannotConnectError()

    async def poll(self, entry_id: str) -> None:
        """Have the entry look at its address now."""
        await self.entry(entry_id).runtime_data.coordinator.async_refresh()
        await self.hass.async_block_till_done()

    async def access(self, grant: str) -> str | None:
        """An access token for a saved sign-in, or None once it is revoked."""
        return await _exchange(self._http, grant)

    async def connect(
        self, panel: Panel, grant: str | None = None, *, states: bool = True
    ) -> tuple[Any, str]:
        """Open the panel's own connection: its hello, then all its states."""
        access = await self.access(grant or self.account)
        assert access is not None, "the panel's sign-in is revoked"
        client = await self._connect(self.hass, access)
        channels = [item for item in DESCRIPTORS if item["channel"] in panel.offers]
        hello = _hello(channels) | {
            "did": panel.did,
            "addresses": [panel.address],
            # Only signing in needs it, and it has Home Assistant ask for more.
            "capabilities": ["state", "events", *([] if states else ["management"])],
            "unsupported": list(panel.unsupported),
        }
        response = await _ask(client, hello)
        if not response["success"]:
            return client, response["error"]["code"]
        session = response["result"]["session"]
        if states:
            for sync, observations in (
                ("full_begin", []),
                ("full_end", _observations(channels)),
            ):
                await _ask(client, _report(session, sync, observations))
            await self.hass.async_block_till_done()
        return client, "accepted"

    async def call(self, panel: Panel, grant: str | None = None) -> str:
        """The panel connects and leaves again; say what it was told."""
        client, answer = await self.connect(panel, grant)
        await client.close()
        await self.hass.async_block_till_done()
        return answer

    async def sign_in(self, panel: Panel, managed: bool) -> str | None:
        """First contact of an added panel. A managed one gets its own sign-in."""
        if not managed:
            assert await self.call(panel) == "accepted"
            return None
        client = await self.probed(panel)
        grant = await self.take(client, await self.offer(client))
        assert await self.call(panel, grant) == "accepted"
        return grant

    async def probed(self, panel: Panel) -> Any:
        """An added panel says it can take a sign-in of its own."""
        client, answer = await self.connect(panel, self.owner, states=False)
        assert answer == "accepted", answer
        probe = await _asked(client, "local_account.probe")
        await client.send_json_auto_id(
            _result(probe["session"], probe["command_id"], "applied")
        )
        return client

    async def offer(self, client: Any) -> dict[str, Any]:
        """Home Assistant offers the panel a sign-in of its own."""
        return await _asked(client, "local_account.offer")

    async def take(self, client: Any, offer: dict[str, Any]) -> str:
        """The panel takes the sign-in it was offered, and hangs up."""
        grant = _open(offer, self.owner)["refresh_token"]
        await client.close()
        await self.hass.async_block_till_done()
        return grant

    async def add(self, panel: Panel, managed: bool = False) -> tuple[str, str | None]:
        """Add the panel as a new entry and sign it in."""
        self.switch_on(panel)
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="alpha",
            unique_id=panel.did,
            data=added_data(panel, managed),
            minor_version=4,
        )
        await self.hass.config_entries.async_add(entry)
        # A panel that was removed before is accepted once this entry is saved.
        await self.flush()
        return entry.entry_id, await self.sign_in(panel, managed)

    async def remove(self, entry_id: str) -> None:
        """The owner deletes the entry."""
        await self.hass.config_entries.async_remove(entry_id)
        await self.hass.async_block_till_done()

    async def places(self, joining: str | None = None) -> list[PanelPlace]:
        """The deleted panels whose place can still be given away."""
        return (await async_load_removed_panels(self.hass)).places(joining)

    async def holder(self, entry_id: str) -> PanelPlace:
        """The place to give away: the listed entry's, or what is kept of it."""
        entry = self.hass.config_entries.async_get_entry(entry_id)
        if entry is not None:
            return panel_place(self.hass, entry)
        (place,) = await self.places()
        assert place.entry_id == entry_id
        return place

    async def give(self, entry_id: str, panel: Panel, managed: bool = False) -> None:
        """Give the place to a panel that is switched on."""
        self.switch_on(panel)
        place = await self.holder(entry_id)
        await async_replace(self.hass, place, panel.did, added_data(panel, managed))
        await self.hass.async_block_till_done()

    async def offers_undo(self, entry_id: str) -> bool:
        """Whether Configure has the undo."""
        options = self.hass.config_entries.options
        menu = await options.async_init(entry_id)
        options.async_abort(menu["flow_id"])
        return "undo_replacement" in menu["menu_options"]

    async def open_undo(self, entry_id: str) -> str:
        """Open Configure and choose to undo the replacement; the form waits."""
        options = self.hass.config_entries.options
        menu = await options.async_init(entry_id)
        assert "undo_replacement" in menu["menu_options"]
        form = await options.async_configure(
            menu["flow_id"], {"next_step_id": "undo_replacement"}
        )
        assert form["type"] is FlowResultType.FORM
        return form["flow_id"]

    async def press_undo(self, flow_id: str) -> str:
        """Confirm the form; the reason it ended, or the error it shows."""
        result = await self.hass.config_entries.options.async_configure(flow_id, {})
        await self.hass.async_block_till_done()
        return result.get("reason") or result["errors"]["base"]

    async def undo(self, entry_id: str) -> None:
        """Undo the newest replacement the way an owner does."""
        assert await self.press_undo(await self.open_undo(entry_id)) == (
            "replacement_undone"
        )

    # --- what the owner sees --------------------------------------------------

    def customise(self, entry_id: str) -> None:
        """Every choice an owner can make about a panel, different for each row."""
        areas = ar.async_get(self.hass)
        study, hall = (areas.async_get_or_create(name).id for name in ("Study", "Hall"))
        label = lr.async_get(self.hass).async_create("walls").label_id
        devices, entities = dr.async_get(self.hass), er.async_get(self.hass)
        device = devices.async_get_device_by_identifier((DOMAIN, entry_id), entry_id)
        devices.async_update_device(
            device.id, area_id=study, name_by_user="Study wall", labels={label}
        )
        rows = er.async_entries_for_config_entry(entities, entry_id)
        for number, row in enumerate(rows):
            entities.async_update_entity(
                row.entity_id,
                new_entity_id=f"{row.domain}.study_{number}",
                name=f"Mine {number}" if number % 4 else None,
                icon=f"mdi:numeric-{number % 9}",
                labels={label},
                aliases=[f"alias {number}"],
                area_id=hall if number % 2 else None,
                hidden_by=er.RegistryEntryHider.USER if number % 5 == 1 else None,
                disabled_by=er.RegistryEntryDisabler.USER if number % 5 == 2 else None,
            )
            entities.async_update_entity_options(
                f"{row.domain}.study_{number}",
                "conversation",
                {"should_expose": bool(number % 3)},
            )
        self.hass.config_entries.async_update_entry(
            self.entry(entry_id),
            title="Study panel",
            options={"duck_players": False},
            # New entities arrive switched off, which must not touch the old ones.
            pref_disable_new_entities=True,
        )

    def place(self, entry_id: str, without: tuple[str, ...] = ()) -> Place:
        """Everything an owner could notice about the place, by entity id.

        `without` leaves out the entities of these channels.
        """
        entry = self.entry(entry_id)
        device = dr.async_get(self.hass).async_get_device_by_identifier(
            (DOMAIN, entry_id), entry_id
        )
        assert device is not None
        return {
            "title": entry.title,
            "options": dict(entry.options),
            "device": (device.id, device.name_by_user, device.area_id, device.labels),
            "notify": sorted(
                name
                for name in self.hass.services.async_services().get("notify", {})
                if name.endswith(entry_id.lower())
            ),
            "entities": {
                row.entity_id: {
                    "id": row.id,
                    "what": what,
                    "device": row.device_id,
                    "name": row.name,
                    "icon": row.icon,
                    "labels": row.labels,
                    "aliases": list(row.aliases),
                    "area": row.area_id,
                    "hidden": row.hidden_by,
                    "disabled": row.disabled_by,
                    "options": {key: dict(row.options[key]) for key in row.options},
                }
                for row in er.async_entries_for_config_entry(
                    er.async_get(self.hass), entry_id
                )
                if (what := kind(row)) not in without
            },
        }

    async def past_the_retry(self) -> None:
        """Let Core's own next try of a failed setup come due."""
        async_fire_time_changed(self.hass, dt_util.utcnow() + timedelta(seconds=30))
        await self.hass.async_block_till_done()


def kind(row: er.RegistryEntry) -> str:
    """What the entity is of its panel, whichever panel or entry that is."""
    return re.sub(r"^([0-9a-f]{64}|[0-9A-Z]{26})_", "", row.unique_id)


def changes(before: Place, after: Place) -> dict[str, tuple[Any, Any]]:
    """What differs between two places, as before and after; {} is no change."""

    def parts(place: Place) -> dict[str, Any]:
        found = {key: place[key] for key in place if key != "entities"}
        for entity_id, row in place["entities"].items():
            found |= {f"{entity_id} {key}": value for key, value in row.items()}
        return found

    old, new = parts(before), parts(after)
    return {
        key: (old.get(key), new.get(key))
        for key in {*old, *new}
        if old.get(key) != new.get(key)
    }


def less(place: Place, channels: tuple[str, ...]) -> Place:
    """The place without the entities of these channels."""
    return place | {
        "entities": {
            entity_id: row
            for entity_id, row in place["entities"].items()
            if row["what"] not in channels
        }
    }


def added_data(panel: Panel, managed: bool) -> dict[str, Any]:
    """What adding this panel stores in its entry."""
    data = {"address": panel.address, "installation_identity": True}
    return data | ({CONF_LOCAL_ACCOUNT_SETUP_DID: panel.did} if managed else {})


def ignored(panel: Panel) -> MockConfigEntry:
    """The entry that Ignore on the panel's discovery card leaves."""
    return MockConfigEntry(
        domain=DOMAIN, title="ignored", unique_id=panel.did, source=SOURCE_IGNORE
    )


def later(by: timedelta) -> AbstractContextManager[object]:
    """The time this much on. No timer comes due, so nothing else happens."""
    then = dt_util.utcnow() + by
    return patch.object(dt_util, "utcnow", lambda: then)
