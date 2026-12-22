"""Mounted card evidence through native hello, Core WebSocket and Store callers.

The panel answers management requests with the existing simulated native peer.
Core resolves the dashboard and registry and publishes the first filter itself.
"""

import asyncio
import weakref
from collections.abc import AsyncGenerator, Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import pytest
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import CoreState
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import instance_id
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from homeassistant.util.file import WriteError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.entity_filter_delivery import _apply_payload
from custom_components.panel_assistant.entity_filter_documents import (
    async_setup_filter_documents,
)
from custom_components.panel_assistant.entity_filter_runtime import (
    async_select_filter_runtime,
)
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.entity_filter_source import source_identity
from custom_components.panel_assistant.entity_filter_store import storage_key
from custom_components.panel_assistant.entity_filter_transport import (
    async_setup_native_filter_transport,
)
from tests import test_entity_filter_first_set as first
from tests.test_entity_filter_documents import _save, _settle
from tests.test_entity_filter_handover import HandoverPeer, _document_and_store
from tests.test_entity_filter_observations import _binding, _wait_saved
from tests.test_entity_filter_seed import _edit, _replacement
from tests.test_entity_filter_shadow_transport import ShadowPeer
from tests.test_entity_filter_transport import _context, _report
from tests.test_management import HEALTH_LINE, MANAGED, STATUS_BODY, _connect
from tests.test_transport import WsClientFactory, _receive, _send

entry = first.entry
forced_socket_cleanup = first.forced_socket_cleanup
hass_storage = first.hass_storage
peer = first.peer
runtime_owner = first.runtime_owner
transport_entry = first.transport_entry

pytestmark = pytest.mark.parametrize("runtime_owner", [False], indirect=True)

_POLICY = "mounted_auto_entities_v1"
_LIBRARY = "b7327b2fcd39f1fb859b60b53c869760d1d762ab4d4e4617b748971f528bd407"
_DEVICE = "Mixed target device"
_MOUNTED = "sensor.mixed_mounted"
_SECOND = "sensor.mixed_second"
_COHORT = [_MOUNTED, _SECOND]
_NOISE = [f"sensor.mixed_registry_{index}" for index in range(6)]
_DENIED_PRESENT = "sensor.mixed_denied_present"
_DENIED_MISSING = "sensor.mixed_denied_missing"
_STATIC = ["light.first", "light.second", _DENIED_MISSING, _DENIED_PRESENT]
_PIN = "sensor.manual_orphan"


def _config() -> dict[str, Any]:
    return {
        "views": [
            {
                "path": "room",
                "cards": [
                    {
                        "type": "custom:auto-entities",
                        "card_param": "cards",
                        "card": {"type": "grid"},
                        "filter": {
                            "include": [
                                {"device": _DEVICE, "options": {"type": "entity"}}
                            ]
                        },
                    },
                    *({"type": "entity", "entity": entity_id} for entity_id in _STATIC),
                ],
            },
            {"path": "other", "cards": []},
        ]
    }


@dataclass
class MixedLoad:
    panel: HandoverPeer
    device_id: str
    config: dict[str, Any]


@pytest.fixture
async def mixed_load(
    peer: ShadowPeer,
    hass_read_only_user: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    request: pytest.FixtureRequest,
) -> AsyncGenerator[MixedLoad]:
    hass = peer.service.hass
    config_entry = MockConfigEntry(domain="test")
    config_entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=config_entry.entry_id,
        identifiers={("test", "mixed-load")},
        name=_DEVICE,
    )
    registry = er.async_get(hass)
    for entity_id in (*_COHORT, *_NOISE, _DENIED_PRESENT, _DENIED_MISSING):
        registered = registry.async_get_or_create(
            "sensor",
            "test",
            entity_id,
            suggested_object_id=entity_id[7:],
            device_id=device.id if entity_id in (*_COHORT, *_NOISE) else None,
        )
        assert registered.entity_id == entity_id
    for entity_id in (*_COHORT, _DENIED_PRESENT):
        hass.states.async_set(entity_id, "70001")
    hass_read_only_user.mock_policy(
        {
            "entities": {
                "entity_ids": dict.fromkeys(
                    [*_COHORT, *_NOISE, *_STATIC[:2], _PIN], True
                )
            }
        }
    )
    panel = HandoverPeer(peer, await instance_id.async_get(hass))
    _track_owner(panel.service)
    await panel.service.async_set_panel_scope(
        panel.entry.entry_id, panel.home, hass_read_only_user.id
    )
    config = _config()
    await _save(hass, config)
    await _settle(hass)
    await _edit(panel.service, "light.second", "excluded")
    await panel.service.async_refresh()
    assert (
        hass.states.get(_MOUNTED) is not None
        and hass.states.get(_DENIED_PRESENT) is not None
    )
    assert all(
        hass.states.get(entity_id) is None
        for entity_id in [*_NOISE, _DENIED_MISSING, _PIN]
    )

    await peer.panel.client.close()
    await hass.async_block_till_done()
    selected = frozenset({panel.entry.entry_id})
    async_setup_native_filter_transport(hass, entry_ids=selected)
    defer_selection = getattr(request, "param", None) == "defer_selection"
    if not defer_selection:
        async_select_filter_runtime(hass, entry_ids=selected)
    panel.panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, [*MANAGED, "entity_filter"]
    )
    try:
        assert "entity_filter" in panel.panel.result["capabilities"]
        first._configure_first_set(panel, "unfiltered")
        await panel.service.async_refresh()
        if not defer_selection:
            assert await first._select_and_settle(panel) == []
        yield MixedLoad(panel, device.id, config)
    finally:
        await panel.panel.client.close()


# Keyed by the owner itself, not id(): a later test's owner can reuse a
# collected owner's id and would inherit its tasks from a closed event loop.
_STARTED: weakref.WeakKeyDictionary[Any, list[asyncio.Task[Any]]] = (
    weakref.WeakKeyDictionary()
)


def _track_owner(service: Any) -> None:
    """Remember every refresh task the owner's debounce starts.

    A debounce that fires on its own finishes and discards its task before the
    test looks, so its failure would be an unretrieved task exception.
    """
    started = _STARTED.setdefault(service, [])
    if "_start" in vars(service):
        return
    start = service._start

    def tracked() -> None:
        before = set(service._tasks)
        start()
        started.extend(set(service._tasks) - before)

    service._start = tracked


async def _settle_owner(hass: Any, service: Any) -> list[BaseException]:
    """Run the owner's scheduled refresh to completion and return its failures.

    A report schedules a one second real-clock debounce. If that refresh starts
    while a later render begins, it clears the published analyses the begin
    just captured. Fire the debounce and await the owned tasks instead.
    """
    failures: list[BaseException] = []
    while True:
        if service._timer is not None:
            # Run exactly the callback the debounce timer would, now, without
            # advancing the clock for Core's unrelated timers (websocket pings).
            service._timer.cancel()
            service._start()
        # Hold the owned tasks before yielding: a finished task discards itself
        # from the set and its exception would never be retrieved.
        tasks = (*service._tasks, *_STARTED.get(service, ()))
        _STARTED.get(service, []).clear()
        if not tasks and service._timer is None:
            await hass.async_block_till_done()
            if not service._tasks and service._timer is None:
                return failures
            continue
        results = await asyncio.gather(*tasks, return_exceptions=True)
        failures.extend(r for r in results if isinstance(r, BaseException))
        # A gather over tasks that had already finished completes without
        # yielding. A finished task whose discard callback is still queued
        # (the real debounce fired while the test awaited elsewhere) would
        # then be held again on every pass, spinning the loop forever.
        await asyncio.sleep(0)


async def _begin(
    panel: HandoverPeer, nonce: str = "render_1", view: str = "room"
) -> dict[str, Any]:
    failures = await _settle_owner(panel.hass, panel.service)
    assert not failures, failures
    response = await _send(
        panel.panel.client, _context(panel.panel.token, render_nonce=nonce, view=view)
    )
    assert response["success"], response
    loaded = await _send(panel.panel.client, {"type": "lovelace/config"})
    assert loaded["success"], loaded
    identity = source_identity(loaded["result"])
    assert identity is not None
    context = response["result"]
    assert context["source"]["version"] == identity.version
    assert context["source"]["hash"] == identity.hash
    assert context["audit_eligible"] is False
    # The begin itself schedules a refresh (source_context). Settle it now so
    # it cannot start mid-report and fence the lease this begin just issued.
    failures = await _settle_owner(panel.hass, panel.service)
    assert not failures, failures
    return context


async def _observe(panel: HandoverPeer, **changes: Any) -> dict[str, Any]:
    response = await _send(
        panel.panel.client, _report(panel.panel.token, applied=panel.applied, **changes)
    )
    assert response["success"], response
    result = response["result"]
    assert result["audit"]["status"] == "incomplete", result
    return result


def _consumption(generation: int) -> dict[str, Any]:
    return {
        "id": str(uuid4()),
        "policy": _POLICY,
        "slot": "/views/0/cards/0",
        "generation": generation,
        "library": _LIBRARY,
    }


def _binding_for(
    context: dict[str, Any], generation: int, **lifecycle: Any
) -> dict[str, Any]:
    return _binding(
        context, render_nonce=f"render_{generation}", quiet_ms=0, **lifecycle
    )


def _offer(panel: HandoverPeer, consumption: str) -> dict[str, Any]:
    entity_ids = sorted(["light.first", *_COHORT, _PIN])
    return {
        "hash": filter_hash(entity_ids),
        "entity_ids": entity_ids,
        "first_set_target": {
            "instance": panel.evidence["instance"],
            "path": panel.evidence["path"],
            "custody_hash": first._first_set_receipt(panel)["custody_cohort"]["sha256"],
        },
        "consumption": consumption,
    }


async def test_only_the_complete_mounted_cohort_unlocks_first_offer(
    mixed_load: MixedLoad,
) -> None:
    panel = mixed_load.panel
    before, disk = await _document_and_store(panel)
    assert before == disk and before["static"] == _STATIC
    assert before["findings"] and before["observed"] == before["audits"] == {}
    assert before["exclusions"] == ["light.second"] and before["pins"] == []
    native_custody = deepcopy(panel.evidence)
    context = await _begin(panel)

    raw = await _observe(panel, read=_COHORT, **_binding_for(context, 1))
    assert raw["accepted"] == len(_COHORT) and "consumption" not in raw
    assert await first._select_and_settle(panel) == []
    diagnostics = await _observe(
        panel, read=[*_NOISE, _DENIED_PRESENT], missing=[_DENIED_MISSING]
    )
    assert diagnostics["accepted"] == len(_NOISE)
    assert await first._select_and_settle(panel) == []
    saved = await _wait_saved(panel.hass, "lovelace", {*_COHORT, *_NOISE})
    assert set(saved["raw_observations"]["ids"]) == {*_COHORT, *_NOISE}
    assert saved["raw_observations"]["dropped"]["denied"] == 2
    for field in (
        "observed",
        "audits",
        "audit_generation",
        "report_day",
        "effective",
        "findings",
    ):
        assert saved[field] == before[field]

    assert (await _observe(panel))["accepted"] == 0
    assert await first._select_and_settle(panel) == []
    assert context.get("read_policy") == _POLICY

    partial = _consumption(1)
    refused = await _observe(
        panel, read=[_MOUNTED], consumption=partial, **_binding_for(context, 1)
    )
    assert refused["consumption"] == {"id": partial["id"], "accepted": False}
    assert await first._select_and_settle(panel) == []
    still_held, _ = await _document_and_store(panel)
    assert (
        still_held["observed"] == {}
        and still_held["report_day"] == before["report_day"]
    )

    context = await _begin(panel, "render_2")
    assert context["read_policy"] == _POLICY
    witness = _consumption(2)
    qualified = await _observe(
        panel, read=_COHORT, consumption=witness, **_binding_for(context, 2)
    )
    assert qualified["consumption"] == {"id": witness["id"], "accepted": True}
    confirmed, disk = await _document_and_store(panel)
    expected = {
        entity_id: {"last_day": before["report_day"], "unfiltered": True}
        for entity_id in _COHORT
    }
    assert confirmed["observed"] == disk["observed"] == expected
    assert set(_COHORT) <= set(confirmed["effective"])
    assert await first._select_and_settle(panel) == [_offer(panel, witness["id"])]

    after, disk = await _document_and_store(panel)
    assert after == disk and after["observed"] == expected
    assert after["pins"] == [_PIN] and panel.evidence == native_custody
    assert set(after["effective"]) == {
        "light.first",
        *_COHORT,
        _PIN,
        _DENIED_MISSING,
        _DENIED_PRESENT,
    }
    for field in (
        "static",
        "exclusions",
        "audits",
        "audit_generation",
        "report_day",
        "findings",
    ):
        assert after[field] == before[field]
    assert set(after["raw_observations"]["ids"]) == set(
        saved["raw_observations"]["ids"]
    )
    assert after["raw_observations"]["dropped"] == saved["raw_observations"]["dropped"]
    assert all(
        after["raw_observations"]["ids"][entity_id]
        == saved["raw_observations"]["ids"][entity_id]
        for entity_id in _NOISE
    )

    await panel.panel.client.close()
    await panel.hass.async_block_till_done()
    replacement = await _replacement(panel.hass, panel.service)
    assert await replacement.async_get_document("lovelace") == {
        **after,
        "analysis_available": False,
    }


@pytest.mark.parametrize(
    "change",
    [
        "device_name",
        "device_override",
        "source",
        "permission",
        "loss",
        "navigation",
        "context",
    ],
)
async def test_invalidated_card_evidence_stays_held_until_fresh_render(
    mixed_load: MixedLoad,
    hass_read_only_user: Any,
    change: str,
) -> None:
    panel = mixed_load.panel
    context = await _begin(panel)
    assert context["read_policy"] == _POLICY
    registry = dr.async_get(panel.hass)
    changes: dict[str, Any] = {}
    if change in {"device_name", "device_override"}:
        name_field = "name" if change == "device_name" else "name_by_user"
        registry.async_update_device(
            mixed_load.device_id, **{name_field: "Renamed device"}
        )
        await panel.service.async_refresh()
    elif change == "source":
        modified = deepcopy(mixed_load.config)
        modified["views"][0]["cards"][1]["name"] = "Edited static card"
        await _save(panel.hass, modified)
        await panel.service.async_refresh()
    elif change == "permission":
        hass_read_only_user.mock_policy({"entities": {"entity_ids": {_MOUNTED: True}}})
    elif change == "loss":
        changes["dropped"] = 1
    elif change == "navigation":
        away = await _begin(panel, "render_away", "other")
        assert "read_policy" not in away
        changes["view"] = "other"
    else:
        assert (await _begin(panel, "superseding_render"))["context"] != context[
            "context"
        ]

    assert await first._select_and_settle(panel) == []
    rejected = _consumption(1)
    result = await _observe(
        panel, read=_COHORT, consumption=rejected, **_binding_for(context, 1), **changes
    )
    assert result["consumption"] == {"id": rejected["id"], "accepted": False}
    assert await first._select_and_settle(panel) == []
    before, _ = await _document_and_store(panel)
    assert before["observed"] == before["audits"] == {} and before["seeded"] == []

    if change in {"device_name", "device_override"}:
        registry.async_update_device(
            mixed_load.device_id, name=_DEVICE, name_by_user=None
        )
        await panel.service.async_refresh()
        assert await first._select_and_settle(panel) == []
    elif change == "permission":
        hass_read_only_user.mock_policy(
            {
                "entities": {
                    "entity_ids": dict.fromkeys([*_COHORT, "light.first", _PIN], True)
                }
            }
        )
    fresh = await _begin(panel, "render_2")
    assert fresh["read_policy"] == _POLICY and fresh["context"] != context["context"]
    recovered = _consumption(2)
    result = await _observe(
        panel, read=_COHORT, consumption=recovered, **_binding_for(fresh, 2)
    )
    assert result["consumption"] == {"id": recovered["id"], "accepted": True}
    assert await first._select_and_settle(panel) == [_offer(panel, recovered["id"])]


async def test_replaced_session_cannot_use_the_old_card_lease(
    mixed_load: MixedLoad,
    hass_admin_user: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    panel = mixed_load.panel
    context = await _begin(panel)
    assert context["read_policy"] == _POLICY
    witness = _consumption(1)
    report = dict(read=_COHORT, consumption=witness, **_binding_for(context, 1))
    refresh_token = await panel.hass.auth.async_create_refresh_token(
        hass_admin_user, "http://client/"
    )
    foreign = await hass_ws_client(
        panel.hass, panel.hass.auth.async_create_access_token(refresh_token)
    )
    try:
        wrong_user = await _send(
            foreign, _report(panel.panel.token, applied=panel.applied, **report)
        )
        assert wrong_user["error"]["code"] == "session_unknown"
    finally:
        await foreign.close()
    assert await first._select_and_settle(panel) == []

    previous = panel.panel
    panel.panel = await _connect(
        panel.hass,
        hass_ws_client,
        hass_read_only_access_token,
        [*MANAGED, "entity_filter"],
    )
    try:
        assert (await _receive(previous.client))["event"]["kind"] == "session_closed"
        assert await first._select_and_settle(panel) == []
        wrong_session = await _send(
            previous.client, _report(previous.token, applied=panel.applied, **report)
        )
        assert wrong_session["error"]["code"] == "session_unknown"
        result = await _observe(panel, **report)
        assert result["consumption"] == {"id": witness["id"], "accepted": False}
        assert await first._select_and_settle(panel) == []
        document, _ = await _document_and_store(panel)
        assert document["observed"] == {} and document["seeded"] == []

        fresh = await _begin(panel, "render_2")
        assert (
            fresh["read_policy"] == _POLICY and fresh["context"] != context["context"]
        )
        recovered = _consumption(2)
        result = await _observe(
            panel, read=_COHORT, consumption=recovered, **_binding_for(fresh, 2)
        )
        assert result["consumption"] == {"id": recovered["id"], "accepted": True}
        assert await first._select_and_settle(panel) == [_offer(panel, recovered["id"])]
    finally:
        await previous.client.close()


@pytest.mark.parametrize(
    "change", ["context", "membership", "permission", "rollback", "stopping"]
)
async def test_card_evidence_invalidated_during_save_stays_out_of_store(
    mixed_load: MixedLoad,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    panel = mixed_load.panel
    before, _ = await _document_and_store(panel)
    client = panel.panel.client
    context = await _begin(panel)
    assert context["read_policy"] == _POLICY
    witness = _consumption(1)
    prepared, resume = asyncio.Event(), asyncio.Event()
    save = Store.async_save
    write = Store._async_write_data
    prior = None
    restore_refused = False
    original_state = panel.hass.state

    async def pause_candidate(store: Store[Any], data: Any) -> None:
        if (
            isinstance(data, dict)
            and set(data.get("observed", ())) == set(_COHORT)
            and not prepared.is_set()
        ):
            if change == "stopping":
                # Let Core's actual writer replace the canonical file before
                # shutdown begins; the owner still has not confirmed it.
                await save(store, data)
                prepared.set()
                await resume.wait()
                return
            prepared.set()
            await resume.wait()
        await save(store, data)

    async def refuse_restoration(store: Store[Any], data: dict[str, Any]) -> None:
        nonlocal restore_refused
        if store.key == storage_key("lovelace") and data["data"] == prior:
            restore_refused = True
            raise WriteError("controlled restoration failure")
        await write(store, data)

    monkeypatch.setattr(Store, "async_save", pause_candidate)
    if change == "rollback":
        monkeypatch.setattr(Store, "_async_write_data", refuse_restoration)
    await client.send_json_auto_id(
        _report(
            panel.panel.token,
            applied=panel.applied,
            read=_COHORT,
            consumption=witness,
            **_binding_for(context, 1),
        )
    )
    try:
        async with asyncio.timeout(5):
            await prepared.wait()
        if change == "rollback":
            _, prior = await _document_and_store(panel)
            assert prior["observed"] == {}
        if change in {"context", "rollback"}:
            await client.send_json_auto_id(
                _context(panel.panel.token, render_nonce="render_2")
            )
            # Core starts commands on this connection in order. A pong confirms
            # the new begin ran even while its document read waits for the save.
            await client.send_json_auto_id({"type": "ping"})
            assert (await _receive(client))["type"] == "pong"
        elif change == "membership":
            panel.hass.states.async_set(_NOISE[0], "70002")
        elif change == "stopping":
            stored = await Store(
                panel.hass, 1, storage_key("lovelace"), read_only=True
            ).async_load()
            assert set(stored["observed"]) == set(_COHORT)
            panel.hass.set_state(CoreState.stopping)
        else:
            hass_read_only_user.mock_policy(
                {"entities": {"entity_ids": {_MOUNTED: True}}}
            )
    finally:
        resume.set()

    try:
        responses = [await _receive(client)]
    finally:
        panel.hass.set_state(original_state)
    if change in {"context", "rollback"}:
        responses.append(await _receive(client))
    results = [response["result"] for response in responses if response["success"]]
    if change == "context":
        assert any(
            "context" in result and result["context"] != context["context"]
            for result in results
        )
    if change == "rollback":
        assert restore_refused
        assert any(
            response.get("error", {}).get("code") == "analysis_unavailable"
            for response in responses
        )
    assert [result["consumption"] for result in results if "consumption" in result] == [
        {"id": witness["id"], "accepted": False}
    ]
    # Settle the refreshes this scenario scheduled and retrieve their outcome.
    # After a refused restoration Core's unconfirmed-write guard must make the
    # owner refuse them; nothing else may fail.
    failures = await _settle_owner(panel.hass, panel.service)
    assert all(
        isinstance(failure, OSError) and "requires a validated reload" in str(failure)
        for failure in failures
    ), failures
    if change != "rollback":
        assert not failures
    assert await first._select_and_settle(panel) == []
    document, disk = await _document_and_store(panel)
    fields = ("observed", "effective", "audits", "report_day", "seeded")
    assert {field: document[field] for field in fields} == {
        field: before[field] for field in fields
    }
    if change == "rollback":
        # Core accepted the candidate write and swallowed the later IO error.
        assert set(disk["observed"]) == set(_COHORT)
        monkeypatch.setattr(Store, "_async_write_data", write)
    else:
        assert {field: disk[field] for field in fields} == {
            field: before[field] for field in fields
        }

    await client.close()
    replacement = await _replacement(panel.hass, panel.service)
    reloaded = await replacement.async_get_document("lovelace")
    assert reloaded["observed"] == {} and reloaded["effective"] == before["effective"]
    if change == "rollback":
        restored = await Store(panel.hass, 1, storage_key("lovelace")).async_load()
        assert restored == prior and reloaded == {
            **restored,
            "analysis_available": False,
        }
    _track_owner(replacement)
    # Loading the replacement schedules its own refresh. The unconfirmed-write
    # guard refuses it after a refused restoration; retrieve that outcome.
    failures = await _settle_owner(panel.hass, replacement)
    if change == "rollback":
        assert all(
            isinstance(failure, OSError)
            and "requires a validated reload" in str(failure)
            for failure in failures
        ), failures
    else:
        assert not failures


async def test_core_shutdown_waits_for_confirmed_stale_write_restoration(
    hass: Any,
    hass_storage: Any,
    runtime_owner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert await async_setup_component(hass, "lovelace", {})
    for entity_id in _COHORT:
        hass.states.async_set(entity_id, "on")
    await _save(hass, {"views": [{"cards": []}]})
    service = await async_setup_filter_documents(hass)
    await service.async_set_panel_scope("shutdown-panel", "lovelace", None)
    await service.async_refresh()
    await _settle(hass)
    prior = await Store(hass, 1, storage_key("lovelace")).async_load()
    prepared, resume = asyncio.Event(), asyncio.Event()
    save = Store.async_save

    async def pause_written_candidate(store: Store[Any], data: Any) -> None:
        await save(store, data)
        if (
            store.key == storage_key("lovelace")
            and set(data.get("observed", ())) == set(_COHORT)
            and not prepared.is_set()
        ):
            prepared.set()
            await resume.wait()

    async def confirm() -> bool:
        async with service.lock:
            return await service.async_confirm_consumption(
                "lovelace", tuple(_COHORT), lambda: not service._stopped
            )

    monkeypatch.setattr(Store, "async_save", pause_written_candidate)
    transaction = hass.async_create_task(confirm(), "confirm card consumption")
    original_state = hass.state
    shutdown_tasks = set()
    try:
        async with asyncio.timeout(5):
            await prepared.wait()
        # Core's stop phase waits newly registered work separately from old
        # request tasks. Exercise that public event without shutting down the
        # fixture's shared import executor and HTTP infrastructure.
        previous_tasks = asyncio.all_tasks()
        hass.set_state(CoreState.stopping)
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
        await asyncio.sleep(0)
        shutdown_tasks = asyncio.all_tasks() - previous_tasks
        assert service._stopped and shutdown_tasks
        assert not transaction.done()
        assert all(not task.done() for task in shutdown_tasks)
    finally:
        resume.set()
        async with asyncio.timeout(10):
            assert await transaction is False
            await asyncio.gather(*shutdown_tasks)
        hass.set_state(original_state)

    stored = await Store(hass, 1, storage_key("lovelace"), read_only=True).async_load()
    assert stored == prior
    assert service._consumption_write_done is None


@pytest.mark.parametrize(
    "change", ["status", "device_override", "state_lifecycle", "duplicate_status"]
)
async def test_original_first_offer_rechecks_changes_during_encoding(
    mixed_load: MixedLoad,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    panel = mixed_load.panel
    context = await _begin(panel)
    assert context["read_policy"] == _POLICY
    witness = _consumption(1)
    prepared, resume = asyncio.Event(), asyncio.Event()
    executor = panel.hass.async_add_executor_job

    async def pause_payload(target: Callable[..., Any], *args: Any) -> Any:
        encoded = await executor(target, *args)
        if target is _apply_payload and not prepared.is_set():
            prepared.set()
            await resume.wait()
        return encoded

    monkeypatch.setattr(panel.hass, "async_add_executor_job", pause_payload)
    result = await _observe(
        panel, read=_COHORT, consumption=witness, **_binding_for(context, 1)
    )
    assert result["consumption"] == {"id": witness["id"], "accepted": True}

    encoding = asyncio.create_task(prepared.wait())
    try:
        async with asyncio.timeout(5):
            while not encoding.done():
                request = asyncio.create_task(panel.panel.manage())
                try:
                    ready, _ = await asyncio.wait(
                        [encoding, request], return_when=asyncio.FIRST_COMPLETED
                    )
                    if request in ready:
                        event = request.result()
                        if event["op"] == "snapshot":
                            reply = {"health": HEALTH_LINE, "status": STATUS_BODY}
                        elif event["op"] == "dashboard.entities.evidence":
                            assert event["args"] == {"first_set": True}
                            reply = first._first_set_receipt(panel)
                        else:
                            reply = panel.result(event)
                        await panel.answer(event, reply)
                finally:
                    request.cancel()
                    await asyncio.gather(request, return_exceptions=True)

        if change == "device_override":
            registry = dr.async_get(panel.hass)
            registry.async_update_device(
                mixed_load.device_id, name_by_user="Renamed device"
            )
            registry.async_update_device(mixed_load.device_id, name_by_user=None)
        elif change == "state_lifecycle":
            assert panel.hass.states.async_remove(_MOUNTED)
            panel.hass.states.async_set(_MOUNTED, "70001")
        else:
            if change == "status":
                await _observe(panel, view="other")
            await _observe(panel)
    finally:
        encoding.cancel()
        resume.set()

    offers = await first._select_and_settle(panel)
    if change == "duplicate_status":
        assert offers == [_offer(panel, witness["id"])]
        return
    assert offers == []

    await panel.service.async_refresh()
    fresh = await _begin(panel, "render_2")
    assert fresh["read_policy"] == _POLICY
    recovered = _consumption(2)
    result = await _observe(
        panel, read=_COHORT, consumption=recovered, **_binding_for(fresh, 2)
    )
    assert result["consumption"] == {"id": recovered["id"], "accepted": True}
    assert await first._select_and_settle(panel) == [_offer(panel, recovered["id"])]


@pytest.mark.parametrize("scope", ["additional_finding", "wildcard_device"])
async def test_card_outside_the_exact_scope_stays_held(
    mixed_load: MixedLoad, scope: str
) -> None:
    panel = mixed_load.panel
    modified = deepcopy(mixed_load.config)
    expected_findings = {"unbounded_selector"}
    if scope == "additional_finding":
        modified["views"][1]["cards"].append(
            {
                "type": "custom:auto-entities",
                "filter": {"template": "{{ states | list }}"},
            }
        )
        expected_findings.add("template_all_states")
    else:
        modified["views"][0]["cards"][0]["filter"]["include"][0]["device"] = (
            "Mixed target*"
        )
    await _save(panel.hass, modified)
    await panel.service.async_refresh()
    assert await first._select_and_settle(panel) == []
    context = await _begin(panel)
    assert "read_policy" not in context
    witness = _consumption(1)
    refused = await _observe(
        panel, read=_COHORT, consumption=witness, **_binding_for(context, 1)
    )
    assert refused["consumption"] == {"id": witness["id"], "accepted": False}
    assert await first._select_and_settle(panel) == []
    document, _ = await _document_and_store(panel)
    assert {row["type"] for row in document["findings"]} == expected_findings
    assert document["audits"] == document["observed"] == {} and document["seeded"] == []
