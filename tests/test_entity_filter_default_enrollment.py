"""Every panel that offers the central entity filter is served, without YAML.

Real Core setup, the authenticated hello grant, the integration-owned runtime and
the filter Stores. Only the remote panel end is simulated.
"""

import asyncio
from collections.abc import AsyncGenerator
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import instance_id
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.const import CONF_TRANSPORT_USER_ID, DOMAIN
from custom_components.panel_assistant.entity_filter_delivery_plan import (
    async_plan_panel_filter,
)
from custom_components.panel_assistant.entity_filter_publication import ADDITIONS_WINDOW
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.runtime import async_get_filter_runtime
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests.test_entity_filter_documents import _config, _save, _settle
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_first_set import _configure_first_set, _first_set_receipt
from tests.test_entity_filter_handover import (
    _HOME,
    _ORPHAN,
    HandoverPeer,
    _canonical,
    _digest,
    _seal_evidence,
    _unicode_config,
)
from tests.test_entity_filter_handover_delivery import _quiet
from tests.test_entity_filter_publication import PublicationClock
from tests.test_entity_filter_reconciliation import _BASELINE
from tests.test_entity_filter_runtime import _edit, _prepare_first
from tests.test_entity_filter_runtime import (
    runtime_owner as runtime_owner,
)
from tests.test_entity_filter_runtime import (
    transport_entry as transport_entry,
)
from tests.test_entity_filter_shadow_transport import ShadowPeer
from tests.test_entity_filter_transport import _report
from tests.test_management import HEALTH_LINE, MANAGED, STATUS_BODY, Panel, _connect
from tests.test_transport import HEALTH, HELLO, OTHER_DID, WsClientFactory, _send
from tests.test_transport import forced_socket_cleanup as forced_socket_cleanup

# Production's own runtime: no owner is installed before Core setup.
pytestmark = pytest.mark.parametrize("runtime_owner", [False], indirect=True)

_OFFERS = [*MANAGED, "entity_filter"]
_FILTER_OPS = {
    "config.values",
    "dashboard.entity_filter",
    "dashboard.entities",
    "dashboard.entities.evidence",
    "entity_filter.apply",
    "entity_filter.release",
}


@pytest.fixture(
    params=[
        None,
        {"entity_filter_entries": []},
        {"entity_filter_entries": ["9" * 32]},
    ],
    ids=["no-yaml", "legacy-empty", "legacy-other-entry"],
)
async def yaml(hass: HomeAssistant, request: pytest.FixtureRequest) -> None:
    """Core setup before the entry loads; legacy enrolment lists never this panel."""
    config = {} if request.param is None else {DOMAIN: request.param}
    assert await async_setup_component(hass, DOMAIN, config)


@pytest.fixture
async def entry(
    yaml: None, runtime_owner: Any, forced_socket_cleanup: None, transport_entry: Any
) -> Any:
    return transport_entry


def _tile(entity_id: str) -> dict[str, str]:
    return {"type": "tile", "entity": entity_id}


class AutoPeer(HandoverPeer):
    """A panel on its own filter, with its old automatic-add preferences."""

    first_set = False
    auto_static = True
    auto_runtime = True

    def result(self, event: dict[str, Any]) -> dict[str, Any]:
        if self.first_set and event["op"] == "dashboard.entities.evidence":
            return _first_set_receipt(self)
        result = super().result(event)
        if event["op"] == "config.values":
            result["settings"].update(
                dashboard_entity_auto_static=self.auto_static,
                dashboard_entity_auto_runtime=self.auto_runtime,
            )
        elif event["op"] == "dashboard.entity_filter":
            result["learning"].update(
                auto_static=self.auto_static, auto_runtime=self.auto_runtime
            )
        return result


async def _panel(
    hass: HomeAssistant,
    entry: Any,
    hass_ws_client: WsClientFactory,
    token: str,
    offers: list[str],
    excluded: str = "sensor.exclude",
) -> AutoPeer:
    panel = await _connect(hass, hass_ws_client, token, offers)
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    peer = AutoPeer(
        ShadowPeer(panel, entry, service), await instance_id.async_get(hass)
    )
    # The panel's own local filter: a pin and an exclusion beside its stream.
    peer.evidence["custody"]["manual"].insert(
        0,
        {
            "path": _HOME,
            "entity_id": excluded,
            "pinned": False,
            "excluded": True,
        },
    )
    peer.evidence["custody"]["raw_settings"]["dashboard_entity_overrides"][
        "value_text"
    ] = f"+{_ORPHAN}\n-{excluded}"
    _seal_evidence(peer.evidence)
    return peer


@pytest.fixture
async def ready(
    hass: HomeAssistant,
    entry: Any,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[None]:
    assert await async_setup_component(hass, "lovelace", {})
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 0.01)
    hass_read_only_user.mock_policy({"entities": True})
    for entity_id in (
        "light.first",
        "light.second",
        "light.needed",
        "light.blocked",
        "light.computed",
        _ORPHAN,
    ):
        hass.states.async_set(entity_id, "on")
    await _save(hass, _unicode_config())
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    await service.async_set_panel_scope(entry.entry_id, _HOME, hass_read_only_user.id)
    await _settle(hass)
    yield


async def _offer(peer: HandoverPeer, wanted: tuple[str, ...]) -> dict[str, Any]:
    """Answer reads until the served set is offered; accept it and return it."""
    async with asyncio.timeout(8):
        while True:
            event = await peer.panel.manage()
            if event["op"] == "entity_filter.apply":
                assert event["args"]["entity_ids"] == list(wanted)
                assert event["args"]["hash"] == filter_hash(wanted)
                response = await peer.panel.answer(
                    event, "applied", result={"pending": False}
                )
                assert response["success"], response
                await peer.hass.async_block_till_done()
                args: dict[str, Any] = event["args"]
                return args
            peer.requests.append(event)
            await peer.answer(event, peer.result(event))


async def _settled(peer: HandoverPeer) -> None:
    """Answer whatever the runtime asks until Core is idle."""
    settling = asyncio.create_task(peer.hass.async_block_till_done())
    peer.native.calls.append(settling)
    await peer.finish(settling)


async def _drive(
    *peers: AutoPeer,
    expect_offer: AutoPeer | None = None,
    clock: PublicationClock | None = None,
) -> dict[int, list[dict[str, Any]]]:
    """Serve until Core is idle and any expected offer has arrived."""
    offers: dict[int, list[dict[str, Any]]] = {id(peer): [] for peer in peers}

    async def settle() -> None:
        await peers[0].hass.async_block_till_done()
        if clock is not None:
            # Keep the same receive pending across the publication delay.
            clock.advance(20)
            await peers[0].hass.async_block_till_done()

    settling = asyncio.create_task(settle())

    async def serve(peer: AutoPeer) -> None:
        while True:
            # Core can go idle while the offer is still on the websocket.
            if peer is expect_offer and not offers[id(peer)]:
                event = await peer.panel.manage()
            elif settling.done():
                return
            else:
                request = asyncio.create_task(peer.panel.manage())
                ready, _ = await asyncio.wait(
                    (settling, request), return_when=asyncio.FIRST_COMPLETED
                )
                if request not in ready:
                    request.cancel()
                    await asyncio.gather(request, return_exceptions=True)
                    return
                event = request.result()
            if event["op"] == "snapshot":
                result = {"health": HEALTH_LINE, "status": STATUS_BODY}
            elif event["op"] == "entity_filter.apply":
                offers[id(peer)].append(event["args"])
                result = {"pending": False}
            else:
                peer.requests.append(event)
                result = peer.result(event)
            await peer.answer(event, result)

    async with asyncio.timeout(10):
        await asyncio.gather(*(serve(peer) for peer in peers))
        await settling
    return offers


async def _served(
    hass: HomeAssistant,
    entry: Any,
    hass_ws_client: WsClientFactory,
    token: str,
    runtime_owner: Any,
    *,
    auto_static: bool = True,
    auto_runtime: bool = True,
) -> AutoPeer:
    """Connect a 1.1 panel on its own filter and follow it to its first served set."""
    _, clock = runtime_owner
    peer = await _panel(hass, entry, hass_ws_client, token, _OFFERS)
    peer.auto_static, peer.auto_runtime = auto_static, auto_runtime
    # The hello itself grants the filter: no YAML, no fixture grant.
    assert "entity_filter" in peer.panel.result["capabilities"]
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None and "entity_filter" in session.capabilities
    # Before its first status report the runtime may try a first-set read.
    await _settled(peer)
    await peer.report_applied()
    await _prepare_first(peer, clock)
    clock.advance(20)
    await _offer(peer, _BASELINE)
    await peer.report_applied(
        authority="server", hash=filter_hash(_BASELINE), count=len(_BASELINE)
    )
    await hass.async_block_till_done()
    return peer


async def test_a_panel_offering_the_filter_is_served_without_enrolment(
    hass: HomeAssistant,
    ready: None,
    entry: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    runtime_owner: Any,
) -> None:
    peer = await _served(
        hass, entry, hass_ws_client, hass_read_only_access_token, runtime_owner
    )
    owner = async_get_filter_runtime(hass)
    assert owner is not None and owner.consumption_selected(entry.entry_id)
    document = await peer.service.async_get_document("lovelace")
    # Its own filter's learned stream, pin and exclusion all reach the document.
    assert set(document["observed"]) >= {"light.first", "light.second"}
    assert document["pins"] == [_ORPHAN]
    assert "sensor.exclude" in document["inactive_exclusions"]
    (seed,) = document["seeded"]
    assert seed["entry_id"] == entry.entry_id
    assert seed["add_policy"]["auto_runtime"] is True
    assert {"entity_id": "sensor.exclude", "pinned": False, "excluded": True} in seed[
        "manual"
    ]
    await _quiet(peer.panel.client)


async def test_a_panel_without_the_capability_keeps_its_own_filter(
    hass: HomeAssistant,
    ready: None,
    entry: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    peer = await _panel(
        hass, entry, hass_ws_client, hass_read_only_access_token, MANAGED
    )
    assert "entity_filter" not in peer.panel.result["capabilities"]
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None and "entity_filter" not in session.capabilities
    await hass.async_block_till_done()
    # Nothing reads or changes the panel's filter; only ordinary snapshots arrive.
    await peer.panel.client.send_json_auto_id({"type": "ping"})
    async with asyncio.timeout(5):
        while True:
            message = await peer.panel.client.receive_json()
            if message["type"] == "pong":
                break
            event = message["event"]
            assert event.get("op") not in _FILTER_OPS, event
            assert event["op"] == "snapshot", event
            await peer.panel.reply(
                event, "applied", result={"health": HEALTH_LINE, "status": STATUS_BODY}
            )
    assert peer.requests == []
    assert async_get_sessions(hass).get(entry.entry_id) is session
    document = await peer.service.async_get_document("lovelace")
    assert document["seeded"] == [] and document["pins"] == []


async def test_a_reported_miss_reaches_a_panel_handed_over_with_runtime_additions(
    hass: HomeAssistant,
    ready: None,
    entry: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    runtime_owner: Any,
) -> None:
    _, clock = runtime_owner
    peer = await _served(
        hass, entry, hass_ws_client, hass_read_only_access_token, runtime_owner
    )
    # An owner's exclusion still wins over a panel's report.
    await _edit(peer, "light.blocked", "excluded")
    await _settled(peer)
    applied = {
        "hash": filter_hash(_BASELINE),
        "count": len(_BASELINE),
        "authority": "server",
        "stream": "filtered",
        "pending": None,
    }
    response = await _send(
        peer.panel.client,
        _report(
            peer.panel.token,
            applied=applied,
            missing=["light.needed", "light.blocked"],
        ),
    )
    assert response["success"], response
    document = await peer.service.async_get_document("lovelace")
    assert document["observed"]["light.needed"]["reported"] is True
    plan = await async_plan_panel_filter(hass, entry.entry_id)
    assert "light.needed" in plan.entity_ids
    assert "light.blocked" not in plan.entity_ids
    await _settled(peer)
    clock.advance(20)
    needed = tuple(sorted({*_BASELINE, "light.needed"}))
    await _offer(peer, needed)
    await peer.report_applied(hash=filter_hash(needed), count=len(needed))
    # Excluding it afterwards takes it out of the served set again.
    await _edit(peer, "light.needed", "excluded")
    offers = (await _drive(peer, expect_offer=peer, clock=clock))[id(peer)]
    assert [offer["entity_ids"] for offer in offers] == [list(_BASELINE)]


@pytest.mark.parametrize("yaml", [None], indirect=True)
@pytest.mark.parametrize(
    ("auto_static", "auto_runtime"), [(False, True), (True, False), (False, False)]
)
async def test_a_panel_gets_what_its_dashboard_uses_whatever_its_old_preferences(
    hass: HomeAssistant,
    ready: None,
    entry: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    runtime_owner: Any,
    auto_static: bool,
    auto_runtime: bool,
) -> None:
    """The panel's old add preferences no longer hold back an Automatic entity."""
    _, clock = runtime_owner
    peer = await _served(
        hass,
        entry,
        hass_ws_client,
        hass_read_only_access_token,
        runtime_owner,
        auto_static=auto_static,
        auto_runtime=auto_runtime,
    )
    document = await peer.service.async_get_document("lovelace")
    assert document["seeded"][0]["add_policy"]["auto_static"] is auto_static
    assert document["seeded"][0]["add_policy"]["auto_runtime"] is auto_runtime
    await _edit(peer, "light.blocked", "excluded")
    await _drive(peer)
    # The dashboard is saved with two more cards, one for the excluded entity.
    config = _unicode_config()
    config["views"].append(
        {"title": "New", "cards": [_tile("light.needed"), _tile("light.blocked")]}
    )
    await _save(hass, config)
    await _settle(hass)
    named = tuple(sorted({*_BASELINE, "light.needed"}))
    await _drive(peer)
    clock.advance(20)
    offers = (await _drive(peer, expect_offer=peer))[id(peer)]
    assert offers and offers[-1]["entity_ids"] == list(named)
    await peer.report_applied(hash=filter_hash(named), count=len(named))
    await _drive(peer)

    # A card computes one more entity at render time, and the panel misses it.
    response = await _send(
        peer.panel.client,
        _report(
            peer.panel.token,
            applied={
                "hash": filter_hash(named),
                "count": len(named),
                "authority": "server",
                "stream": "filtered",
                "pending": None,
            },
            missing=["light.computed", "light.blocked"],
        ),
    )
    assert response["success"], response
    used = sorted({*named, "light.computed"})
    await _drive(peer)
    # Two additions in ten minutes is the publication limit; this is the third.
    clock.advance(ADDITIONS_WINDOW)
    offers = (await _drive(peer, expect_offer=peer))[id(peer)]
    assert offers and offers[-1]["entity_ids"] == used


async def test_a_handed_over_panel_stays_served_after_a_reload(
    hass: HomeAssistant,
    ready: None,
    entry: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    runtime_owner: Any,
) -> None:
    peer = await _served(
        hass, entry, hass_ws_client, hass_read_only_access_token, runtime_owner
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await peer.panel.client.close()
    again = await _panel(
        hass, entry, hass_ws_client, hass_read_only_access_token, _OFFERS
    )
    assert "entity_filter" in again.panel.result["capabilities"]
    await _settled(again)
    await again.report_applied(
        authority="server", hash=filter_hash(_BASELINE), count=len(_BASELINE)
    )
    await _settled(again)
    # The same set stays served: no release and no fresh first set.
    assert all(
        request["op"] not in {"entity_filter.release", "entity_filter.apply"}
        for request in again.requests
    )
    plan = await async_plan_panel_filter(hass, entry.entry_id)
    assert plan.entity_ids == _BASELINE
    document = await again.service.async_get_document("lovelace")
    assert [seed["entry_id"] for seed in document["seeded"]] == [entry.entry_id]
    stored = await Store(hass, 1, documents.storage_key("lovelace")).async_load()
    assert stored is not None
    assert [seed["entry_id"] for seed in stored["seeded"]] == [entry.entry_id]
    await _quiet(again.panel.client)


async def test_a_fresh_panel_is_served_its_first_set_without_enrolment(
    hass: HomeAssistant,
    ready: None,
    entry: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A 1.1 panel with no filtered set yet (held renderer) gets a first set."""
    peer = await _panel(
        hass, entry, hass_ws_client, hass_read_only_access_token, _OFFERS
    )
    assert "entity_filter" in peer.panel.result["capabilities"]
    _configure_first_set(peer, "held")
    peer.first_set = True
    offers = (await _drive(peer, expect_offer=peer))[id(peer)]
    wanted = ("light.first", _ORPHAN)
    assert [offer["entity_ids"] for offer in offers] == [list(wanted)]
    assert offers[0]["hash"] == filter_hash(wanted)
    document = await peer.service.async_get_document("lovelace")
    assert [seed["entry_id"] for seed in document["seeded"]] == [entry.entry_id]


@pytest.mark.parametrize("yaml", [None], indirect=True)
async def test_live_grant_waits_for_a_complete_first_set_on_the_same_session(
    hass: HomeAssistant,
    ready: None,
    entry: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    runtime_owner: Any,
) -> None:
    """An accepted grant cannot turn a generated dashboard into a safe first list."""
    _, clock = runtime_owner
    await _save(hass, {"strategy": {"type": "areas"}})
    await _settle(hass)
    peer = await _panel(
        hass, entry, hass_ws_client, hass_read_only_access_token, _OFFERS
    )
    assert "entity_filter" in peer.panel.result["capabilities"]
    _configure_first_set(peer, "held")
    peer.first_set = True
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None and "entity_filter" in session.capabilities
    assert (await _drive(peer, clock=clock))[id(peer)] == []
    await _quiet(peer.panel.client)
    document = await peer.service.async_get_document("lovelace")
    assert document["seeded"] == []
    assert [row["type"] for row in document["findings"]] == ["runtime_coverage"]

    # Save an explicit list of entities without a new hello or grant.
    await _save(hass, _unicode_config())
    offers = (await _drive(peer, expect_offer=peer))[id(peer)]
    wanted = ("light.first", _ORPHAN)
    assert [offer["entity_ids"] for offer in offers] == [list(wanted)]
    assert offers[0]["hash"] == filter_hash(wanted)
    assert async_get_sessions(hass).get(entry.entry_id) is session


async def test_a_local_exclusion_of_a_shown_entity_is_served_until_activated(
    hass: HomeAssistant,
    ready: None,
    entry: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    runtime_owner: Any,
) -> None:
    """Upgrade behaviour: an imported exclusion starts inactive (design section 6)."""
    _, clock = runtime_owner
    shown = {**_config("light.first", "light.second"), "title": "Shown"}
    await _save(hass, shown)
    await _settle(hass)
    peer = await _panel(
        hass,
        entry,
        hass_ws_client,
        hass_read_only_access_token,
        _OFFERS,
        excluded="light.second",
    )
    # The panel ran its own filter without the entity it excluded.
    source = _canonical(shown)
    peer.evidence.update(
        source_json=source,
        source_utf8_sha256=_digest(source),
        static_ids=["light.first", "light.second"],
    )
    peer.evidence["native_config_hash"]["value"] = _digest(source)[:16]
    _seal_evidence(peer.evidence)
    await _drive(peer)
    await peer.report_applied()
    await _drive(peer)
    clock.advance(20)
    offers = (await _drive(peer, expect_offer=peer))[id(peer)]
    document = await peer.service.async_get_document("lovelace")
    assert "light.second" in document["inactive_exclusions"]
    assert "light.second" not in document["exclusions"]
    assert offers and "light.second" in offers[-1]["entity_ids"]


async def _twin(
    hass: HomeAssistant,
    user: Any,
    hass_ws_client: WsClientFactory,
    token: str,
) -> AutoPeer:
    """A second 1.1 panel on the same dashboard whose own set lacks light.second."""
    twin = MockConfigEntry(
        domain=DOMAIN,
        title="other panel",
        unique_id=OTHER_DID,
        data={
            "address": "other-panel.local",
            "installation_identity": True,
            CONF_TRANSPORT_USER_ID: user.id,
        },
    )
    twin.add_to_hass(hass)
    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
        AsyncMock(return_value=replace(HEALTH, discovery_id=OTHER_DID)),
    ):
        assert await hass.config_entries.async_setup(twin.entry_id)
        await hass.async_block_till_done()
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    await service.async_set_panel_scope(twin.entry_id, _HOME, user.id)
    await _settle(hass)
    client = await hass_ws_client(hass, token)
    hello = await _send(client, {**HELLO, "did": OTHER_DID, "capabilities": _OFFERS})
    assert hello["success"] and "entity_filter" in hello["result"]["capabilities"]
    native = ShadowPeer(Panel(client, hello), twin, service)
    native.rows = native.rows[:1]
    digest = filter_hash(["light.first"])
    native.status.update(entity_count=1, filter_hash=digest)
    native.status["runtime"].update(filterHash=digest, entityCount=1)
    native.status["learning"].update(stream_filter_hash=digest)
    peer = AutoPeer(native, await instance_id.async_get(hass))
    peer.subscribed = ["light.first"]
    peer.status["learning"]["stream_entity_count"] = 1
    peer.applied.update(hash=digest, count=1)
    raw = peer.evidence["custody"]["raw_settings"]
    raw["dashboard_entity_filter_ids"]["value_text"] = "light.first"
    _seal_evidence(peer.evidence)
    return peer


async def test_two_panels_on_one_dashboard_get_everything_its_list_holds(
    hass: HomeAssistant,
    ready: None,
    entry: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    runtime_owner: Any,
) -> None:
    """light.second is on the list, shown as Automatic, only by the first's handover."""
    _, clock = runtime_owner
    first = await _served(
        hass, entry, hass_ws_client, hass_read_only_access_token, runtime_owner
    )
    second = await _twin(
        hass, hass_read_only_user, hass_ws_client, hass_read_only_access_token
    )
    await _drive(first, second)
    await second.report_applied()
    await _drive(first, second)
    clock.advance(20)
    offers = await _drive(first, second, expect_offer=second)
    document = await second.service.async_get_document("lovelace")
    assert document["observed"]["light.second"].keys() == {"last_day"}
    assert "light.second" not in document["static"] + document["pins"]
    assert [offer["entity_ids"] for offer in offers[id(second)]] == [
        ["light.first", "light.second", _ORPHAN]
    ]
    assert offers[id(first)] == []
