"""A fleet with nothing to save writes little to Home Assistant's storage.

Home Assistant often runs from an SD card or a small SSD, which wears with every
byte written. Connected panels answer a poll every 30 seconds all day, and a panel
on poor Wi-Fi drops and returns all day, so a file saved on each poll or each
reconnect is rewritten thousands of times. These tests run the integration against
real panel sessions and real storage files, and hold each file to a daily budget.
"""

# ruff: noqa: F401, F811 -- shared Home Assistant fixtures.

import asyncio
import json
import os
from collections import Counter
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import storage
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant import profile_runtime
from custom_components.panel_assistant.const import (
    CONF_TRANSPORT_USER_ID,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)
from custom_components.panel_assistant.device_profiles import async_get_profile_library
from custom_components.panel_assistant.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.panel_assistant.profile_convergence import ProfileConvergence
from custom_components.panel_assistant.transport_sessions import signal_session_changed
from tests.test_device_profiles import YAML
from tests.test_embed import (
    HELLO,
    SessionPanel,
    WsClientFactory,
    _connect_panel,
    _load_entry,
    session_panels,
)
from tests.test_entity_filter_documents import hass_storage
from tests.test_management import _http_blocked
from tests.test_panel_storage import _usage
from tests.test_profile_convergence import NativeProfiles

PANELS = 4
# Two and a half hours hold at least two saves of a file saved hourly. A whole day
# takes minutes to simulate and carries the same load throughout, so the bytes
# counted here are scaled up to a day.
HOURS = 2.5
POLLS = int(timedelta(hours=HOURS) / DEFAULT_SCAN_INTERVAL)
# The unstable panel misses one poll in four, so it reconnects every two minutes.
RECONNECT_POLLS = 4
RECONNECTS_PER_DAY = 24 * 60 // 2

# Bytes a day each file may take, from its size and how often its content is worth
# saving, not from what the code was seen to write.
DAILY_LIMITS = {
    # About 2.5 kB a panel. Reports are kept to an hour, so 24 saves a day, and half
    # as much again because a simulated window can catch one more save than its
    # share of the day.
    f"{DOMAIN}.panel_storage": PANELS * 2_500 * 24 * 3 // 2,
    # Hundreds of kB: every panel's catalogue and every kept profile. Nobody edits
    # a profile here, so one save a day is already generous. A single save in the
    # window scales to several a day and fails.
    f"{DOMAIN}.device_profiles": 600_000,
}
# Any other file: 1.5 kB for each reconnect. The largest user marks each of a new
# session's two profile reads and clears the mark again, four saves of 250 bytes.
OTHER_DAILY_LIMIT = RECONNECTS_PER_DAY * 1_500
APP = {"version": "1.1.0-rc1", "version_code": 93280}
STATUS = json.loads(
    (Path(__file__).parent / "fixtures" / "status.json").read_text(encoding="utf-8")
)


class Fleet:
    """Panels on live sessions, and the bytes their Home Assistant writes."""

    def __init__(
        self, hass: HomeAssistant, freezer: FrozenDateTimeFactory, connect: Any
    ) -> None:
        self.hass = hass
        self.freezer = freezer
        self._connect = connect
        self.entries: list[MockConfigEntry] = []
        self.natives: list[NativeProfiles] = []
        self.live: dict[int, SessionPanel] = {}
        self.polls: Counter[int] = Counter()
        self.available: dict[int, int] = {}
        self.written: Counter[str] = Counter()

    async def connect(self, index: int) -> None:
        """Open the panel's session and answer polls and profile reads on it."""
        panel = await self._connect(
            self.entries[index],
            {
                **HELLO,
                "did": _did(index),
                "app": APP,
                "managed_profiles": {"version": 1},
            },
        )

        async def snapshot(_event: dict[str, Any]) -> dict[str, Any]:
            self.polls[index] += 1
            # A running panel measures its storage for each report, and its free
            # space has moved a little every time.
            self.available[index] = 400_000_000 - self.polls[index] * 512
            usage = _usage(
                int(dt_util.utcnow().timestamp() * 1000), self.available[index]
            )
            return {
                "outcome": "applied",
                "result": {
                    "health": (
                        f"ha-paneld {APP['version']} panel=panel{index} build=1000"
                        f" cfg=1a2b3c4d did={_did(index)} identity=install"
                        f" vc={APP['version_code']} proto=5-5\n"
                    ),
                    "status": json.dumps({**STATUS, "storage_usage": usage}),
                },
            }

        panel.answers["snapshot"] = snapshot
        self.natives[index].serve(panel)
        self.live[index] = panel
        await self.settle()

    async def drop(self, index: int) -> None:
        """End the panel's session as lost Wi-Fi does."""
        panel = self.live.pop(index)
        assert panel.task is not None
        panel.task.cancel()
        ended = asyncio.Event()
        unsubscribe = async_dispatcher_connect(
            self.hass,
            signal_session_changed(self.entries[index].entry_id),
            callback(lambda: ended.set()),
        )
        await panel.ws.close()
        # Home Assistant notices the closed socket a moment later.
        await ended.wait()
        unsubscribe()
        await self.settle()

    async def poll(self) -> None:
        """Let one poll interval pass and every connected panel answer."""
        self.freezer.tick(DEFAULT_SCAN_INTERVAL)
        async_fire_time_changed(self.hass)
        await self.settle()

    async def settle(self) -> None:
        await self.hass.async_block_till_done(wait_background_tasks=True)

    async def followed(self, index: int) -> str:
        """The follower state the Profiles tab shows for this panel."""
        profiles = await async_get_profile_library(self.hass)
        state: str = profiles.convergence(self.entries[index].entry_id)["state"]
        return state

    def start_counting(self) -> None:
        """Leave out what adding the panels wrote, which happens once."""
        # Seeing those saves also proves that this test counts these files.
        assert DAILY_LIMITS.keys() <= self.written.keys()
        self.written.clear()
        self.polls.clear()

    async def assert_reports_arrived(self) -> None:
        """Every panel's newest report is the one Home Assistant now holds."""
        for index, entry in enumerate(self.entries):
            # The free-space entity is rounded; diagnostics give the report itself.
            shown = await async_get_config_entry_diagnostics(self.hass, entry)
            latest = shown["storage_usage_history"]["latest"]
            assert latest["available_bytes"] == self.available[index], entry.title

    def assert_within_daily_limits(self) -> None:
        """Name each file that would take more than its limit in a day."""
        over = {
            key: f"{per_day:,} bytes a day, limit {limit:,}"
            for key, size in self.written.items()
            if (per_day := int(size * 24 / HOURS))
            > (limit := DAILY_LIMITS.get(key, OTHER_DAILY_LIMIT))
        }
        assert not over


def _did(index: int) -> str:
    return f"{index + 1:064x}"


@pytest.fixture
async def fleet(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    socket_enabled: None,
    hass_storage: dict[str, Any],
) -> Any:
    """A settled fleet of supplied-profile followers with a full-size library."""

    # Hours of polling run in seconds only without asyncio's debug tracebacks and
    # without waiting for the disk; neither changes which bytes are written.
    hass.loop.set_debug(False)
    monkeypatch.setattr(os, "fsync", lambda _fd: None)

    # A panel signs in again with a fresh access token; each lasts half an hour.
    (login,) = hass_read_only_user.refresh_tokens.values()

    async def connect(entry: MockConfigEntry, hello: dict[str, Any]) -> SessionPanel:
        return await _connect_panel(
            hass,
            hass_ws_client,
            hass_client,
            session_panels,
            entry,
            hass_read_only_user.id,
            hass.auth.async_create_access_token(login),
            hello,
        )

    home = Fleet(hass, freezer, connect)
    storage_dir = Path(hass.config.path(storage.STORAGE_DIR))

    # Every supported Core's Store hands its serialised bytes to one of these.
    def count(method: str) -> None:
        write = getattr(storage, method)

        def counted(filename: Any, data: str | bytes, *args: Any, **kwargs: Any) -> Any:
            path = Path(filename)
            if path.parent == storage_dir and path.name.startswith(DOMAIN):
                size = len(data if isinstance(data, bytes) else data.encode())
                home.written[path.name] += size
            return write(filename, data, *args, **kwargs)

        monkeypatch.setattr(storage, method, counted)

    count("write_utf8_file")
    count("write_utf8_file_atomic")

    # The shared fixtures replace the background follower. These panels answer its
    # reads, and what it saves is under test, so the real one runs here.
    monkeypatch.setattr(profile_runtime, "ProfileConvergence", ProfileConvergence)
    assert await async_setup_component(hass, "http", {"http": {}})
    with _http_blocked():
        for index in range(PANELS):
            entry = MockConfigEntry(
                domain=DOMAIN,
                title=f"panel{index}",
                unique_id=_did(index),
                data={
                    CONF_ADDRESS: f"192.0.2.{index + 1}",
                    CONF_TRANSPORT_USER_ID: hass_read_only_user.id,
                    "installation_identity": True,
                },
            )
            entry.add_to_hass(hass)
            home.entries.append(entry)
            await _load_entry(hass, entry)
            assert entry.state is ConfigEntryState.LOADED

        profiles = await async_get_profile_library(hass)
        # An owner's own profiles fill the rest of a production library.
        for copy in range(3):
            note = f"# Owner's note {copy}, kept with the profile.\r\n"
            await profiles.async_save(YAML + note * 1800, profiles.generation)
        stock = [
            profiles.get(profile["key"])
            for profile in profiles.view()["profiles"]
            if profile["key"].startswith("stock:") and profile["ref"]["id"] != "generic"
        ]
        for index in range(PANELS):
            native = NativeProfiles()
            summaries = [
                {
                    "ref": profile["ref"],
                    "origin": "bundled",
                    "schema": 2,
                    "compatible": True,
                    "matches_this_device": which == index,
                    # Each panel lists every bundled profile with its hardware.
                    "hardware": profile["yaml"][:900],
                }
                for which, profile in enumerate(stock)
            ]
            native.status = {
                "catalog_revision": 7,
                "profiles": summaries,
                "selection": {"mode": "auto"},
                "active": deepcopy(summaries[index]),
                "activation": {"state": "active", "generation": 3},
            }
            home.natives.append(native)
            await home.connect(index)
        # Past every one-off save that follows adding panels.
        for _ in range(4):
            await home.poll()
        library = Path(profiles.store.path)
        size = (await hass.async_add_executor_job(library.stat)).st_size
        assert size > 400_000, "smaller than a real fleet's profile library"
        for index in range(PANELS):
            assert await home.followed(index) == "current"
        yield home
        for index in list(home.live):
            await home.drop(index)


async def test_idle_fleet_stays_within_its_daily_bytes(fleet: Fleet) -> None:
    """Connected panels that only answer polls leave the storage files alone."""
    fleet.start_counting()
    for _ in range(POLLS):
        await fleet.poll()

    assert fleet.polls == dict.fromkeys(range(PANELS), POLLS)
    await fleet.assert_reports_arrived()
    fleet.assert_within_daily_limits()


async def test_reconnecting_panel_stays_within_the_daily_bytes(fleet: Fleet) -> None:
    """One panel dropping and returning all day costs no more than an idle fleet."""
    fleet.start_counting()
    shown = []
    for poll in range(POLLS):
        if poll % RECONNECT_POLLS == 0:
            await fleet.drop(0)
            shown.append(await fleet.followed(0))
        elif poll % RECONNECT_POLLS == 1:
            await fleet.connect(0)
            shown.append(await fleet.followed(0))
        await fleet.poll()

    assert shown == ["offline", "current"] * (POLLS // RECONNECT_POLLS)
    await fleet.assert_reports_arrived()
    fleet.assert_within_daily_limits()
