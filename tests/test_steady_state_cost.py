"""Panel Assistant's cost to a Home Assistant that has long since started.

``test_startup_cost.py`` holds the cost of starting. This file holds the cost of
every poll after that: a fleet whose panels say nothing new must not parse
their device profiles or work out their updates again, and one panel's news
must cost that panel alone, whatever the size of the fleet.

Every assertion is on a count, which is the same on a busy machine. The times,
collections and store bytes are printed as evidence in one table at the end;
read it from a run without ``-n``, whose workers have no terminal.
"""

from __future__ import annotations

import asyncio
import gc
import json
import sys
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import timedelta
from time import thread_time_ns
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
import yaml  # type: ignore[import-untyped]
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.json import json_bytes
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockUser,
    async_fire_time_changed,
    flush_store,
)

from custom_components.panel_assistant import feed_coordinator, update_offer
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.client import (
    HaPaneldClient,
    PanelHealth,
    PanelInstallStatus,
)
from custom_components.panel_assistant.const import (
    CONF_SESSION_WRITES,
    CONF_TRANSPORT_USER_ID,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.release import InstallDescriptor, ReleaseArtifact
from custom_components.panel_assistant.runtime import async_get_profile_library
from custom_components.panel_assistant.status import PanelStatus, parse_status_response
from custom_components.panel_assistant.transport import ws_command_result
from custom_components.panel_assistant.transport_protocol import MAX_RECENT_OUTCOMES
from custom_components.panel_assistant.transport_sessions import (
    PanelSession,
    async_get_sessions,
    async_manage,
)
from custom_components.panel_assistant.update_coordinator import PanelUpdateCoordinator
from custom_components.panel_assistant.update_policy import build_allowed

from .test_startup_cost import _did, _entries, _index
from .test_transport import DIGEST, HEALTH
from .test_webview import observation

FLEETS = (1, 10, 30)
# Rounds with nothing new.
QUIET_ROUNDS = 3
# The profile most panels run; the supplied library holds it.
PROFILE = "nspanel-pro"
INSTALLED_CODE = 1000
# What one changed input may cost the panel it changed on, over the whole round:
# a handful for the distinct questions asked of one offer, not one per property
# Home Assistant reads.
MOST_PER_CHANGE = 4
# A leak in every poll leaves at least one object per panel in every round, which
# the larger fleets cannot hide under this. The test's own bookkeeping can add a
# few, and a cache filled once shows in one round only.
MOST_KEPT_EVERY_ROUND = 5

OFFERS = {"offer": ("0.9.12", 1200), "current": (HEALTH.version, INSTALLED_CODE)}
CARRIERS = ("session", "http")


def _release(version: str, code: int) -> ReleaseArtifact:
    """One authenticated release, in the shape the release catalogue hands over."""
    name, digest = f"panel-assistant-{version}.apk", "b" * 64
    return ReleaseArtifact(
        tag=f"v{version}",
        version=version,
        apk_name=name,
        apk_url=f"https://example.invalid/{name}",
        sha256=digest,
        descriptor=InstallDescriptor(
            schema="v1",
            release_tag=f"v{version}",
            version_name=version,
            version_code=code,
            apk_name=name,
            apk_size=90_000_000,
            apk_sha256=digest,
            package_id=PACKAGE_ID,
            signer_certificate_sha256="a" * 64,
            min_sdk=26,
            supported_abis=("arm64-v8a", "armeabi-v7a"),
            database_compatibility="any",
            launch_component=f"{PACKAGE_ID}/.MainActivity",
        ),
        protocol_min=5,
        protocol_max=5,
    )


class Fleet:
    """What each stand-in panel answers, the same over HTTP and its session."""

    def __init__(self) -> None:
        self.code: dict[int, int] = {}
        # When each panel last measured its storage; the app does so once a minute.
        self.measured: dict[int, int] = {}
        self.reads: Counter[int] = Counter()

    def health(self, index: int) -> PanelHealth:
        code = self.code.get(index, INSTALLED_CODE)
        return replace(
            HEALTH,
            discovery_id=_did(index),
            panel_id=f"panel_{index}",
            build=str(code),
            version_code=code,
        )

    def health_line(self, index: int) -> str:
        health = self.health(index)
        return (
            f"ha-paneld {health.version} panel={health.panel_id}"
            f" build={health.build} cfg={health.config_hash}"
            f" did={health.discovery_id} identity=install"
            f" vc={health.version_code} proto=5-5 pkg={health.package}\n"
        )

    def status_body(self, index: int) -> str:
        return json.dumps(
            {
                "warnings": [],
                "capabilities": [],
                "install_capability": "api",
                "storage_usage": {
                    "measured_at_ms": self.measured.get(index, 1_790_000_000_000),
                    "available_bytes": 2_000_000_000,
                    "total_bytes": 8_000_000_000,
                    "categories": {"apk": 90_000_000},
                },
                "webview": {
                    **observation(eligible=True),
                    "profile_id": PROFILE,
                    "android_sdk": 27,
                    "supported_abis": ["arm64-v8a", "armeabi-v7a"],
                },
            }
        )

    @contextmanager
    def answering_http(self) -> Iterator[None]:
        fleet = self

        async def health(client: HaPaneldClient) -> PanelHealth:
            return fleet.health(_index(client))

        async def status(client: HaPaneldClient, **_: object) -> PanelStatus:
            fleet.reads[_index(client)] += 1
            return parse_status_response(fleet.status_body(_index(client)))

        async def install_status(_client: HaPaneldClient) -> PanelInstallStatus:
            return PanelInstallStatus(running=False, component="")

        with patch.multiple(
            HaPaneldClient,
            async_get_health=health,
            async_get_status=status,
            async_get_panel_install_status=install_status,
        ):
            yield


class PanelConnection:
    """The Home Assistant end of one panel's session, answered as the app does."""

    def __init__(self, hass: HomeAssistant, fleet: Fleet, index: int) -> None:
        self.hass, self.fleet, self.index = hass, fleet, index
        self.subscriptions: dict[Any, Any] = {}
        self.user = MockUser(name=f"panel {index}").add_to_hass(hass)

    def open(self, entry_id: str) -> PanelSession:
        self.session = PanelSession(
            entry_id=entry_id,
            did=_did(self.index),
            token=f"session-{self.index}",
            connection=self,  # type: ignore[arg-type]
            subscription_id=1,
            user_id=self.user.id,
            app_version=HEALTH.version,
            app_version_code=INSTALLED_CODE,
            contract_digest=DIGEST,
            capabilities=frozenset({"state", "management"}),
            descriptors={},
            opened_at=dt_util.utcnow(),
        )
        async_get_sessions(self.hass).open(self.session)
        return self.session

    def send_result(self, _request_id: int, _result: Any = None) -> None:
        """The acknowledgement, which the panel ignores."""

    def send_message(self, message: dict[str, Any]) -> None:
        if message["event"].get("kind") == "manage":
            self.hass.loop.call_soon(self._answer, message["event"])

    def _answer(self, event: dict[str, Any]) -> None:
        result: Any = None
        match event["op"]:
            case "snapshot":
                self.fleet.reads[self.index] += 1
                result = {
                    "health": self.fleet.health_line(self.index),
                    "status": self.fleet.status_body(self.index),
                }
            case "health":
                result = self.fleet.health_line(self.index)
            case "install.status":
                result = {"running": False, "component": "", "message": ""}
        ws_command_result(
            self.hass,
            self,  # type: ignore[arg-type]
            {
                "id": 2,
                "session": self.session.token,
                "command_id": event["command_id"],
                **(
                    {"outcome": "refused", "code": "unknown_command"}
                    if result is None
                    else {"outcome": "applied", "result": result}
                ),
            },
        )


@dataclass
class Cost:
    """What some rounds of a fleet cost, by the panel that caused it."""

    panels: int
    rounds: int
    parses: Counter[str | None] = field(default_factory=Counter)
    offers: Counter[str | None] = field(default_factory=Counter)
    writes: Counter[str | None] = field(default_factory=Counter)
    changes: int = 0
    write_ns: int = 0
    listener_ns: int = 0
    longest: tuple[int, str] = (0, "-")
    collections: Counter[int] = field(default_factory=Counter)
    longest_collection_ns: int = 0
    stored: Counter[str] = field(default_factory=Counter)
    # What each quiet round left alive that was not there before it, by type.
    kept: list[Counter[str]] = field(default_factory=list)
    # The panel that had something new to say, when one did.
    news: str | None = None

    def per_panel_round(self, counted: Counter[str | None]) -> float:
        return counted.total() / self.panels / self.rounds


class Meter:
    """Counts at seams Home Assistant, PyYAML and the release catalogue own.

    Profile parsing is counted at ``yaml.load``, which ``safe_load`` and every
    reader of a whole profile here goes through. An offer is counted by the
    published builds weighed against the update policy (``build_allowed``, once per
    build): nothing can be offered without that, and an offer kept from before does
    not repeat it. Here one build is published, so one check is one offer worked out.
    """

    def __init__(self) -> None:
        self.cost = Cost(0, 1)
        self._panel: str | None = None
        self._due: dict[str, Store[Any]] = {}

    async def flush_stores(self) -> None:
        """Write what the rounds so far asked to keep, whatever its delay.

        A store's delay runs in real time, so a write would otherwise fall in
        whichever later round the machine's speed put it.
        """
        while self._due:
            await flush_store(self._due.popitem()[1])

    @contextmanager
    def _on_behalf_of(self, panel: str | None) -> Iterator[None]:
        before, self._panel = self._panel, panel
        try:
            yield
        finally:
            self._panel = before

    @contextmanager
    def installed(self) -> Iterator[None]:
        meter = self
        write_state = Entity._async_write_ha_state
        load = yaml.load
        write_data = Store._async_write_data
        delay_save = Store.async_delay_save

        def counted_write(entity: Entity) -> None:
            platform = entity.platform
            if platform.platform_name != DOMAIN or platform.config_entry is None:
                write_state(entity)
                return
            panel = platform.config_entry.entry_id
            meter.cost.writes[panel] += 1
            with meter._on_behalf_of(panel):
                began = thread_time_ns()
                write_state(entity)
                took = thread_time_ns() - began
            meter.cost.write_ns += took
            meter.cost.longest = max(meter.cost.longest, (took, entity.entity_id))

        def counted_load(*args: Any, **kwargs: Any) -> Any:
            meter.cost.parses[meter._panel] += 1
            return load(*args, **kwargs)

        def counted_build(*args: Any, **kwargs: Any) -> bool:
            meter.cost.offers[meter._panel] += 1
            return build_allowed(*args, **kwargs)

        async def counted_store(self: Store[Any], data: dict[str, Any]) -> None:
            await write_data(self, data)
            meter.cost.stored[self.key] += len(json_bytes(data))

        def noted_save(self: Store[Any], *args: Any, **kwargs: Any) -> None:
            meter._due[self.key] = self
            delay_save(self, *args, **kwargs)

        def counted_listeners(coordinator: type[Any]) -> Any:
            update = coordinator.async_update_listeners

            def update_listeners(self: Any) -> None:
                panel = self._entry_id
                with meter._on_behalf_of(panel):
                    began = thread_time_ns()
                    update(self)
                    meter.cost.listener_ns += thread_time_ns() - began

            return patch.object(coordinator, "async_update_listeners", update_listeners)

        began = 0

        def collected(phase: str, info: dict[str, int]) -> None:
            nonlocal began
            if phase == "start":
                began = thread_time_ns()
                return
            meter.cost.collections[info["generation"]] += 1
            meter.cost.longest_collection_ns = max(
                meter.cost.longest_collection_ns, thread_time_ns() - began
            )

        with (
            patch.object(Entity, "_async_write_ha_state", counted_write),
            patch.object(yaml, "load", counted_load),
            patch(f"{update_offer.__name__}.build_allowed", counted_build),
            patch.object(Store, "_async_write_data", counted_store),
            patch.object(Store, "async_delay_save", noted_save),
            counted_listeners(HaPaneldDataUpdateCoordinator),
            counted_listeners(PanelUpdateCoordinator),
        ):
            gc.callbacks.append(collected)
            try:
                yield
            finally:
                gc.callbacks.remove(collected)


async def _poll(hass: HomeAssistant, after: timedelta = DEFAULT_SCAN_INTERVAL) -> None:
    """Let the next scheduled poll of every panel come due, and settle."""
    async_fire_time_changed(hass, dt_util.utcnow() + after + timedelta(seconds=1))
    await hass.async_block_till_done(wait_background_tasks=True)


def _objects() -> Counter[str]:
    """What is alive, by type, so that a growing kind can be named."""
    gc.collect()
    things = gc.get_objects()
    kinds = Counter(type(thing).__name__ for thing in things)
    # The loop drops cancelled timers in batches, so how many wait is chance.
    cancelled = sum(
        isinstance(t, asyncio.TimerHandle) and t.cancelled() for t in things
    )
    kinds.subtract({"TimerHandle": cancelled, "Context": cancelled})
    return kinds


async def _connect(hass: HomeAssistant, fleet: Fleet, entry: MockConfigEntry) -> None:
    """Open the panel's session and keep the profile catalogue it reports."""
    index = int(entry.unique_id or "", 16)
    connection = PanelConnection(hass, fleet, index)
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            CONF_SESSION_WRITES: True,
            CONF_TRANSPORT_USER_ID: connection.user.id,
        },
    )
    session = connection.open(entry.entry_id)
    # A session keeps its last few outcomes, so a long-lived one keeps no more.
    for _ in range(MAX_RECENT_OUTCOMES):
        await async_manage(hass, session, "install.status")
    library = async_get_profile_library(hass)
    assert library is not None
    summaries = [
        {
            "ref": profile["ref"],
            "origin": "bundled",
            "compatible": True,
            "matches_this_device": profile["ref"]["id"] == PROFILE,
        }
        for profile in library.view()["profiles"]
        if profile["source"] == "stock"
    ]
    (active,) = (s for s in summaries if s["matches_this_device"])
    await library.async_follow_intent(
        entry.entry_id,
        {
            "catalog_revision": 1,
            "profiles": summaries,
            "selection": {"mode": "auto"},
            "active": active,
            "activation": {"state": "active"},
        },
    )
    await hass.async_block_till_done(wait_background_tasks=True)


type Costs = dict[int, dict[str, Cost]]


# Every production panel is on a session; a small fleet covers the older carrier.
async def _measure(hass: HomeAssistant, offer: str, carrier: str) -> Costs:
    """Grow one fleet through each size, measuring it at rest and with news.

    The first panel comes up with the component; the others join it, as added
    panels do, so one Home Assistant serves every size.
    """
    meter, fleet = Meter(), Fleet()
    costs: Costs = {}
    entries: list[MockConfigEntry] = []

    @callback
    def state_changed(event: Event[EventStateChangedData]) -> None:
        known = er.async_get(hass).async_get(event.data["entity_id"])
        if known is not None and known.platform == DOMAIN:
            meter.cost.changes += 1

    hass.bus.async_listen(EVENT_STATE_CHANGED, state_changed)
    # Debugging the loop keeps a stack for every timer, which no user pays for.
    hass.loop.set_debug(False)

    async def releases(*_: object, **__: object) -> list[SimpleNamespace]:
        """The same releases, read anew each time as the real catalogue is."""
        return [SimpleNamespace(artifact=_release(*OFFERS[offer]))]

    with (
        fleet.answering_http(),
        patch.object(
            feed_coordinator,
            "async_resolve_update_candidates",
            releases,
        ),
        meter.installed(),
    ):
        for panels in FLEETS if carrier == "session" else FLEETS[:-1]:
            joining = _entries(hass, panels, first=len(entries) + 1)
            if entries:
                for entry in joining:
                    assert await hass.config_entries.async_setup(entry.entry_id)
            else:
                assert await async_setup_component(hass, DOMAIN, {})
                assert meter.cost.parses, "a start reads the supplied profiles"
            await hass.async_block_till_done(wait_background_tasks=True)
            entries += joining
            assert all(entry.state is ConfigEntryState.LOADED for entry in entries)
            if carrier == "session":
                for entry in joining:
                    await _connect(hass, fleet, entry)
            # Let what a start leaves due later run out before measuring.
            await _poll(hass, timedelta(minutes=9))

            costs[panels] = await _measure_fleet(hass, meter, fleet, entries, offer)
    return costs


async def _measure_fleet(
    hass: HomeAssistant,
    meter: Meter,
    fleet: Fleet,
    entries: list[MockConfigEntry],
    offer: str,
) -> dict[str, Cost]:
    panels = len(entries)

    async def rounds(count: int, *, weigh: bool = False) -> Cost:
        await meter.flush_stores()
        cost = Cost(panels, count)
        fleet.reads.clear()
        alive = _objects() if weigh else Counter()
        for _ in range(count):
            meter.cost = cost
            await _poll(hass)
            if weigh:
                # Not the rounds' own collection.
                meter.cost = Cost(panels, 1)
                before, alive = alive, _objects()
                before.subtract(alive)
                cost.kept.append(Counter({k: -n for k, n in before.items() if n}))
        meter.cost = cost
        await meter.flush_stores()
        meter.cost = Cost(panels, 1)
        assert fleet.reads == dict.fromkeys(range(1, panels + 1), count)
        return cost

    meter.cost = Cost(panels, 1)
    await _poll(hass)
    quiet = await rounds(QUIET_ROUNDS, weigh=True)

    # Every update entity hears the shared release list, read again unchanged,
    # and automatic updates then ask after every panel's offer for each of them.
    listed = meter.cost = Cost(panels, 1)
    await feed_coordinator.async_get_stable_release_coordinator(hass).async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)

    # The app measures its storage again every minute, and finds the same.
    for index in range(1, panels + 1):
        fleet.measured[index] = fleet.measured.get(index, 1_790_000_000_000) + 60_000
    measured = await rounds(1)

    # One panel comes back on another build of its app; the offer depends on it.
    news = fleet.code[panels] = INSTALLED_CODE + 1
    changed = await rounds(1)
    changed.news = entries[-1].entry_id
    registry = er.async_get(hass)
    status, update = (
        hass.states.get(registry.async_get_entity_id(platform, DOMAIN, unique_id) or "")
        for platform, unique_id in (
            ("sensor", f"{entries[-1].entry_id}_status"),
            ("update", f"{entries[-1].entry_id}_update"),
        )
    )
    assert status is not None and status.attributes["build"] == str(news)
    assert status.attributes["renderer_order"] == ["webview", "gecko"]
    assert update is not None
    assert update.state == ("on" if offer == "offer" else "off")
    return {"quiet": quiet, "listed": listed, "measured": measured, "changed": changed}


# One run per offer and carrier serves every assertion about it: whichever test
# needs it first makes it, so each still runs alone.
_COSTS: dict[tuple[str, str], Costs] = {}


@pytest.fixture(params=[(o, c) for o in OFFERS for c in CARRIERS], ids="-".join)
async def costs(hass: HomeAssistant, request: pytest.FixtureRequest) -> Costs:
    """What each fleet size costs with this offer, over this carrier."""
    case: tuple[str, str] = request.param
    if case not in _COSTS:
        _COSTS[case] = await _measure(hass, *case)
    return _COSTS[case]


@pytest.fixture(scope="module", autouse=True)
def table(request: pytest.FixtureRequest) -> Iterator[None]:
    """Print every measurement once, past the output capture."""
    yield
    capture = request.config.pluginmanager.getplugin("capturemanager")
    with capture.global_and_fixture_disabled():
        print("\n" + "\n".join(_table()))


def _table() -> Iterator[str]:
    yield (
        f"steady-state cost, Python {sys.version.split()[0]},"
        f" gc threshold {gc.get_threshold()};"
        " counts and ms are per round, /pr per panel and round, /w per write,"
        " kept/r objects left by every quiet round"
    )
    yield (
        f"{'case':16}{'panels':>6} {'round':9}{'writes':>7}{'chg':>5}"
        f"{'parse/w':>8}{'parse/pr':>9}{'offer/w':>8}{'offer/pr':>9}"
        f"{'write ms':>9}{'listen ms':>10}{'longest write ms':>50}"
        f"{'gc 0/1/2':>9}{'gc max ms':>10}{'kept/r':>8}  stored bytes"
    )
    for case, costs in _COSTS.items():
        for panels, kinds in costs.items():
            for kind, cost in kinds.items():
                writes = cost.writes.total()
                longest_ns, entity_id = cost.longest
                collections = "/".join(str(cost.collections[g]) for g in range(3))
                kept = min((k.total() for k in cost.kept), default="-")
                stored = " ".join(f"{k}={v}" for k, v in cost.stored.items())
                yield (
                    f"{'-'.join(case):16}{panels:>6} {kind:9}"
                    f"{writes / cost.rounds:>7.0f}{cost.changes / cost.rounds:>5.0f}"
                    f"{cost.parses.total() / max(writes, 1):>8.1f}"
                    f"{cost.per_panel_round(cost.parses):>9.1f}"
                    f"{cost.offers.total() / max(writes, 1):>8.1f}"
                    f"{cost.per_panel_round(cost.offers):>9.1f}"
                    f"{cost.write_ns / 1e6 / cost.rounds:>9.1f}"
                    f"{cost.listener_ns / 1e6 / cost.rounds:>10.1f}"
                    f"{entity_id:>42}{longest_ns / 1e6:>8.1f}"
                    f"{collections:>9}{cost.longest_collection_ns / 1e6:>10.1f}"
                    f"{kept:>8}  {stored or '-'}"
                )


def _per_panel(costs: Costs, kind: str, counted: str) -> dict[int, float]:
    """The count each fleet size gives per panel and round."""
    return {
        panels: kinds[kind].per_panel_round(getattr(kinds[kind], counted))
        for panels, kinds in costs.items()
    }


@pytest.mark.parametrize("kind", ["quiet", "listed"])
async def test_nothing_new_parses_no_profile_document(costs: Costs, kind: str) -> None:
    """A panel that says nothing new does not have its profile read again."""
    assert _per_panel(costs, kind, "parses") == dict.fromkeys(costs, 0)


@pytest.mark.parametrize("kind", ["quiet", "listed"])
async def test_nothing_new_works_out_no_offer(costs: Costs, kind: str) -> None:
    """The offer stands until something it depends on changes."""
    assert _per_panel(costs, kind, "offers") == dict.fromkeys(costs, 0)


@pytest.mark.parametrize("counted", ["parses", "offers"])
async def test_news_costs_its_own_panel_a_bounded_amount(
    costs: Costs, counted: str
) -> None:
    """One panel's new app build is worked out for it, and for no other panel.

    A count no panel can be named for is held against the panel with the news.
    """
    spent = {}
    for panels, kinds in costs.items():
        by_panel = getattr(kinds["changed"], counted)
        others = sum(
            count
            for panel, count in by_panel.items()
            if panel not in (None, kinds["changed"].news)
        )
        spent[panels] = (by_panel.total() - others, others)
    assert all(
        own <= MOST_PER_CHANGE and others == 0 for own, others in spent.values()
    ), f"(own, others) by fleet size: {spent}"
    if counted == "offers":
        assert all(own for own, _ in spent.values()), "the news reached no offer"


async def test_a_panel_costs_the_same_in_a_large_fleet(costs: Costs) -> None:
    """No panel pays for how many others there are."""
    # A repeated measurement is written at its own pace, so its writes vary.
    for kind, counted in (
        ("quiet", "parses"),
        ("quiet", "offers"),
        ("quiet", "writes"),
        ("measured", "parses"),
        ("measured", "offers"),
    ):
        spent = _per_panel(costs, kind, counted)
        assert len(set(spent.values())) == 1, (kind, counted, spent)


async def test_quiet_rounds_rewrite_no_store(costs: Costs) -> None:
    """Nothing new to keep means nothing written, whichever store it is.

    Panels here repeat their last storage measurement. A real one measures
    again every minute, which the table shows as its ``measured`` round.
    """
    stored = {n: dict(c["quiet"].stored) for n, c in costs.items()}
    assert not any(stored.values()), stored


async def test_quiet_rounds_keep_no_more_objects(costs: Costs) -> None:
    """Polls leave no objects behind that add up over the days between restarts.

    The collector does not track text or numbers, so a leak of those alone
    would not show.
    """
    kept = {
        n: min(kinds["quiet"].kept, key=Counter.total) for n, kinds in costs.items()
    }
    assert all(k.total() < MOST_KEPT_EVERY_ROUND for k in kept.values()), {
        n: (k.total(), k.most_common(8)) for n, k in kept.items()
    }
