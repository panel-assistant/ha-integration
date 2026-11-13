"""Common observation callers using Core auth, dashboards and actual Store files.

The forwarding WebSocket command is test-only. These tests qualify the common
service, not production command registration or browser collector timing.
"""

import asyncio
import json
import threading
from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.websocket_api.decorators import async_response
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_observations as observations
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.entity_filter_source import source_identity
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests.test_transport import _open
from tests.test_transport import entry as entry

WsFactory = Callable[..., Awaitable[Any]]
_COMMAND = "panel_assistant/test_common_observation"
_PROMOTED_FIELDS = (
    "static",
    "observed",
    "pins",
    "exclusions",
    "seeded",
    "report_day",
    "audits",
    "audit_generation",
    "revision",
    "effective",
)


@pytest.fixture
def hass_storage() -> dict[str, Any]:
    """Disable the package's mock storage so reloads read actual Store files."""
    return {}


def _config(entity: str = "light.static") -> dict[str, Any]:
    return {
        "views": [{"path": "room", "cards": [{"type": "entity", "entity": entity}]}]
    }


async def _request(client: Any, operation: str, **payload: Any) -> dict[str, Any]:
    await client.send_json_auto_id(
        {"type": _COMMAND, "operation": operation, "payload": payload}
    )
    async with asyncio.timeout(5):
        return await client.receive_json()


async def _success(client: Any, operation: str, **payload: Any) -> Any:
    response = await _request(client, operation, **payload)
    assert response["success"], response
    return response["result"]


async def _begin(client: Any, dashboard: str = "lovelace", **changes: Any) -> Any:
    return await _success(
        client,
        "begin",
        dashboard=dashboard,
        view="room",
        render_nonce=changes.pop("render_nonce", "render_1"),
        **changes,
    )


async def _report(client: Any, dashboard: str = "lovelace", **changes: Any) -> Any:
    payload: dict[str, Any] = {
        "dashboard": dashboard,
        "view": "room",
        "read": [],
        "missing": [],
        "dropped": 0,
        "complete": False,
        "stream": "unfiltered",
    }
    payload.update(changes)
    return await _success(client, "report", **payload)


def _binding(context: dict[str, Any], **lifecycle: Any) -> dict[str, Any]:
    return {
        "context": context["context"],
        "loaded_source": {key: context["source"][key] for key in ("version", "hash")},
        "lifecycle": {
            "render_nonce": "render_1",
            "qualified_start": True,
            "activity_seq": 1,
            "quiet_ms": 60000,
            "clean": True,
            **lifecycle,
        },
    }


async def _wait_document(hass: HomeAssistant, dashboard: str) -> dict[str, Any]:
    async with asyncio.timeout(5):
        while True:
            service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
            document = await service.async_get_document(dashboard)
            if document is not None:
                return document
            await asyncio.sleep(0.01)


async def _wait_saved(
    hass: HomeAssistant, dashboard: str, ids: set[str]
) -> dict[str, Any]:
    async with asyncio.timeout(5):
        while True:
            saved = await Store[dict[str, Any]](
                hass, 1, documents.storage_key(dashboard)
            ).async_load()
            if (
                saved is not None
                and "raw_observations" in saved
                and ids <= saved["raw_observations"]["ids"].keys()
            ):
                return saved
            await asyncio.sleep(0.01)


@dataclass
class Core:
    hass: HomeAssistant
    clients: WsFactory
    admin: Any
    connections: list[Any]

    @property
    def service(self) -> Any:
        return self.hass.data[DOMAIN][documents.DATA_DOCUMENTS]

    async def dashboard(self, path: str, *, admin_only: bool = False) -> dict[str, Any]:
        await self.admin.send_json_auto_id(
            {
                "type": "lovelace/dashboards/create",
                "url_path": path,
                "title": path,
                "mode": "storage",
                "require_admin": admin_only,
                "show_in_sidebar": True,
            }
        )
        response = await self.admin.receive_json()
        assert response["success"], response
        await self.hass.data[LOVELACE_DATA].dashboards[path].async_save(_config())
        return response["result"]

    async def reload(self) -> None:
        self.service.async_stop()
        self.hass.data[DOMAIN].pop(documents.DATA_DOCUMENTS)
        await documents.async_setup_filter_documents(self.hass)
        await self.hass.async_block_till_done()


@pytest.fixture
async def core(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> Core:
    assert await async_setup_component(hass, "lovelace", getattr(request, "param", {}))
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 0.01)
    hass.states.async_set("light.static", "off")
    await hass.data[LOVELACE_DATA].dashboards[None].async_save(_config())
    service = await documents.async_setup_filter_documents(hass)
    await service.async_set_panel_scope("test-panel", "lovelace", None)
    await service.async_refresh()

    connections: list[Any] = []

    @websocket_api.websocket_command(
        {
            vol.Required("type"): _COMMAND,
            vol.Required("operation"): vol.In(("begin", "report")),
            vol.Required("payload"): dict,
        }
    )
    @async_response
    async def forward(
        hass: HomeAssistant, connection: Any, message: dict[str, Any]
    ) -> None:
        if connection not in connections:
            connections.append(connection)
        # Forward the authenticated Core connection to the production service.
        # This adapter deliberately has no production command/grant claim.
        receiver = hass.data[DOMAIN][documents.DATA_DOCUMENTS].observations
        payload = dict(message["payload"])
        try:
            principal = receiver.principal(
                connection, session=payload.pop("session", None)
            )
            if message["operation"] == "begin":
                result = await receiver.async_begin_render(principal, **payload)
            else:
                result = (
                    await receiver.async_ingest_observation(principal, **payload)
                ).as_dict()
        except observations.ObservationError as error:
            connection.send_error(message["id"], error.code, error.code)
        else:
            connection.send_result(message["id"], result)

    websocket_api.async_register_command(hass, forward)
    return Core(hass, hass_ws_client, await hass_ws_client(hass), connections)


@pytest.mark.parametrize("array", ["read", "missing"])
async def test_both_arrays_apply_core_entity_read_permissions(
    core: Core,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    array: str,
) -> None:
    """Denied and nonexistent IDs never enter raw diagnostics through either array."""
    hass_read_only_user.mock_policy(
        {"entities": {"entity_ids": {"sensor.allowed": {"read": True}}}}
    )
    if array == "read":
        core.hass.states.async_set("sensor.allowed", "1")
        core.hass.states.async_set("sensor.denied", "2")
    else:
        registry = er.async_get(core.hass)
        for name in ("allowed", "denied"):
            entity = registry.async_get_or_create(
                "sensor", "test", name, suggested_object_id=name
            )
            assert entity.entity_id == f"sensor.{name}"
            assert core.hass.states.get(entity.entity_id) is None
    client = await core.clients(core.hass, hass_read_only_access_token)
    result = await _report(
        client,
        **{
            array: [
                "sensor.allowed",
                "sensor.denied",
                "sensor.absent",
                "sensor.allowed",
            ]
        },
    )
    assert result["accepted"] == 1
    assert result["audit"]["status"] == "incomplete"
    saved = await _wait_saved(core.hass, "lovelace", {"sensor.allowed"})
    raw = saved["raw_observations"]
    assert set(raw["ids"]) == {"sensor.allowed"}
    assert raw["dropped"]["denied"] == raw["dropped"]["unknown"] == 1
    assert saved["observed"] == {}


@pytest.mark.parametrize("context_kind", ["absent", "unknown", "stale"])
async def test_accessible_dashboard_admission_is_independent_of_context(
    core: Core,
    context_kind: str,
) -> None:
    """No optional lease can prevent permitted diagnostic evidence being retained."""
    core.hass.states.async_set("sensor.extra", "1")
    binding: dict[str, Any] = {}
    if context_kind != "absent":
        context = await _begin(core.admin)
        binding = _binding(context)
        if context_kind == "unknown":
            binding["context"] = "unknown_context"
        else:
            await (
                core.hass.data[LOVELACE_DATA]
                .dashboards[None]
                .async_save(_config("sensor.extra"))
            )
    result = await _report(core.admin, read=["sensor.extra"], complete=True, **binding)
    assert result["accepted"] == 1
    assert result["audit"]["status"] == "incomplete"
    saved = await _wait_saved(core.hass, "lovelace", {"sensor.extra"})
    assert saved["observed"] == {} and saved["report_day"] == 0


async def test_context_cannot_redirect_the_envelope_dashboard(core: Core) -> None:
    await core.dashboard("dashboard-second")
    context = await _begin(core.admin)
    core.hass.states.async_set("sensor.extra", "1")
    result = await _report(
        core.admin,
        "dashboard-second",
        read=["sensor.extra"],
        complete=True,
        **_binding(context),
    )
    assert result["accepted"] == 1 and result["audit"]["status"] == "incomplete"
    await _wait_saved(core.hass, "dashboard-second", {"sensor.extra"})
    original = await core.service.async_get_document("lovelace")
    assert "sensor.extra" not in original.get("raw_observations", {}).get("ids", {})


async def test_unknown_and_admin_only_dashboards_reveal_no_source_or_document(
    core: Core,
    hass_read_only_access_token: str,
) -> None:
    assert await async_setup_component(core.hass, "frontend", {})
    await core.dashboard("dashboard-private")
    await core.admin.send_json_auto_id(
        {
            "type": "frontend/update_panel",
            "url_path": "dashboard-private",
            "require_admin": True,
        }
    )
    assert (await core.admin.receive_json())["success"]
    client = await core.clients(core.hass, hass_read_only_access_token)
    failures = []
    for path in ("dashboard-private", "dashboard-unknown"):
        response = await _request(
            client, "begin", dashboard=path, view="room", render_nonce="render_1"
        )
        assert not response["success"] and response["error"]["code"] == "not_found"
        failures.append(response["error"])
        result = await _report(client, path, read=["light.static"])
        assert result["accepted"] == 0
        assert await core.service.async_get_document(path) is None
    assert failures[0] == failures[1]
    await core.admin.send_json_auto_id(
        {
            "type": "frontend/update_panel",
            "url_path": "dashboard-private",
            "require_admin": False,
        }
    )
    assert (await core.admin.receive_json())["success"]
    assert (await _begin(client, "dashboard-private"))["audit_eligible"] is False


@pytest.mark.parametrize("strategy", [False, True])
async def test_begin_binds_the_actual_core_source_without_static_browser_analysis(
    core: Core,
    strategy: bool,
) -> None:
    await core.dashboard("dashboard-browser")
    config = _config()
    if strategy:
        config["strategy"] = {"type": "areas", "options": {"nested": ["room"]}}
    await (
        core.hass.data[LOVELACE_DATA].dashboards["dashboard-browser"].async_save(config)
    )
    context = await _begin(core.admin, "dashboard-browser")
    await core.admin.send_json_auto_id(
        {"type": "lovelace/config", "url_path": "dashboard-browser"}
    )
    response = await core.admin.receive_json()
    assert response["success"], response
    identity = source_identity(response["result"])
    assert identity is not None
    assert context["source"]["version"] == identity.version
    assert context["source"]["hash"] == identity.hash
    assert context["audit_eligible"] is False
    document = await _wait_document(core.hass, "dashboard-browser")
    assert document["static"] == [] and not document["analysis_available"]
    assert "dashboard-browser" not in core.service.diagnostics()["scopes"]["test-panel"]


async def test_save_restore_source_fences_context_before_analysis_debounce(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    context = await _begin(core.admin)
    # Keep analysis queued while actual Core save events immediately fence leases.
    loader = core.hass.data[LOVELACE_DATA].dashboards[None]
    await loader.async_save(_config("sensor.other"))
    await loader.async_save(_config())
    result = await _report(
        core.admin, read=["light.static"], complete=True, **_binding(context)
    )
    assert result["accepted"] == 1
    assert result["audit"] == {"status": "incomplete", "reason": "stale_context"}


async def test_identical_source_recreated_route_cannot_reuse_context(
    core: Core,
) -> None:
    first = await core.dashboard("dashboard-reused")
    context = await _begin(core.admin, "dashboard-reused")
    await core.admin.send_json_auto_id(
        {"type": "lovelace/dashboards/delete", "dashboard_id": first["id"]}
    )
    assert (await core.admin.receive_json())["success"]
    await core.dashboard("dashboard-reused")
    result = await _report(
        core.admin,
        "dashboard-reused",
        read=["light.static"],
        complete=True,
        **_binding(context),
    )
    assert result["accepted"] == 1 and result["audit"]["status"] == "incomplete"
    assert result["audit"]["reason"] in {"stale_context", "unknown_context"}
    fresh = await _begin(core.admin, "dashboard-reused", render_nonce="new_render")
    assert fresh["incarnation"] != context["incarnation"]


@pytest.mark.parametrize(
    "taint", ["drop", "error", "counter", "late", "source", "filtered", "held"]
)
async def test_lifetime_taint_survives_later_clean_empty_flush(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
    taint: str,
) -> None:
    clock = [100.0]
    monkeypatch.setattr(core.service.observations, "_now", lambda: clock[0])
    context = await _begin(core.admin)
    await _report(
        core.admin, read=["light.static"], **_binding(context, activity_seq=2)
    )
    changes = {"dropped": 1} if taint == "drop" else {}
    if taint in ("filtered", "held"):
        changes["stream"] = taint
    lifecycle = {"activity_seq": 2, **({"clean": False} if taint == "error" else {})}
    if taint == "counter":
        lifecycle["activity_seq"] = 1
    if taint == "late":
        lifecycle["qualified_start"] = False
    binding = _binding(context, **lifecycle)
    if taint == "source":
        binding["loaded_source"]["hash"] = "0" * 64
    await _report(core.admin, **changes, **binding)
    clock[0] += 61
    result = await _report(
        core.admin, complete=True, **_binding(context, activity_seq=3)
    )
    assert result["audit"]["status"] == "incomplete"
    assert result["audit"]["reason"] == {
        "counter": "invalid_lifecycle",
        "source": "source_mismatch",
    }.get(taint, "unclean_render")


async def test_source_save_during_raw_executor_labels_persisted_evidence_stale(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Core source events fence both the response and the row admitted after await."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    context = await _begin(core.admin)
    core.hass.states.async_set("sensor.racing", "1")
    entered, release = asyncio.Event(), threading.Event()
    update = documents._raw_update

    def paused_update(*args: Any, **kwargs: Any) -> Any:
        core.hass.loop.call_soon_threadsafe(entered.set)
        assert release.wait(5), "raw admission was never released"
        return update(*args, **kwargs)

    monkeypatch.setattr(documents, "_raw_update", paused_update)
    pending = asyncio.create_task(
        _report(core.admin, read=["sensor.racing"], **_binding(context))
    )
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        await (
            core.hass.data[LOVELACE_DATA]
            .dashboards[None]
            .async_save(_config("sensor.changed_source"))
        )
    finally:
        release.set()
    result = await pending
    assert result["accepted"] == 1
    assert result["audit"]["reason"] == "stale_context"
    # Run the public refresh seam to flush raw data despite the long debounce.
    await core.service.async_refresh()
    saved = await _wait_saved(core.hass, "lovelace", {"sensor.racing"})
    assert (
        saved["raw_observations"]["ids"]["sensor.racing"]["context_status"]
        == "stale_context"
    )


async def test_repeated_read_activity_restarts_server_quiet_time(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [100.0]
    monkeypatch.setattr(core.service.observations, "_now", lambda: clock[0])
    context = await _begin(core.admin)
    await _report(core.admin, read=["light.static"], **_binding(context))
    clock[0] += 45
    await _report(core.admin, **_binding(context, activity_seq=2))
    clock[0] += 20
    result = await _report(
        core.admin, complete=True, **_binding(context, activity_seq=2)
    )
    assert result["audit"] == {"status": "incomplete", "reason": "not_quiet"}
    clock[0] += 41
    settled = await _report(
        core.admin, complete=True, **_binding(context, activity_seq=2)
    )
    assert settled["audit"] == {
        "status": "incomplete",
        "reason": "promotion_unqualified",
    }


async def test_context_is_bound_to_connection_and_discarded_on_reload(
    core: Core,
) -> None:
    context = await _begin(core.admin)
    second = await core.clients(core.hass)
    result = await _report(
        second, read=["light.static"], complete=True, **_binding(context)
    )
    assert result["accepted"] == 1 and result["audit"]["status"] == "incomplete"
    assert result["audit"]["reason"] in {"unknown_context", "stale_context"}
    await core.admin.close()
    await core.hass.async_block_till_done()
    await core.reload()
    result = await _report(second, complete=True, **_binding(context))
    assert result["audit"]["reason"] == "unknown_context"


async def test_native_session_replacement_cannot_reuse_context(
    core: Core,
    entry: Any,
    hass_read_only_access_token: str,
) -> None:
    client = await core.clients(core.hass, hass_read_only_access_token)
    token = await _open(client)
    session = async_get_sessions(core.hass).get(entry.entry_id)
    assert session is not None
    # The native adapter/grant is a later slice. Install the capability in the
    # actual authenticated session model to exercise the common session fence.
    session.capabilities |= {"entity_filter"}
    context = await _begin(client, session=token)
    replacement_client = await core.clients(core.hass, hass_read_only_access_token)
    replacement = await _open(replacement_client)
    assert replacement != token
    closed = await client.receive_json()
    assert closed["event"]["kind"] == "session_closed"
    response = await _request(
        client,
        "report",
        dashboard="lovelace",
        view="room",
        read=[],
        missing=[],
        dropped=0,
        complete=True,
        stream="unfiltered",
        session=token,
        **_binding(context),
    )
    assert not response["success"] and response["error"]["code"] == "session_unknown"


async def test_context_expiry_requires_fresh_begin(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [100.0]
    monkeypatch.setattr(core.service.observations, "_now", lambda: clock[0])
    context = await _begin(core.admin)
    clock[0] += 1801
    result = await _report(
        core.admin, read=["light.static"], complete=True, **_binding(context)
    )
    assert result["accepted"] == 1 and result["audit"]["status"] == "incomplete"
    assert result["audit"]["reason"] in {"unknown_context", "stale_context"}
    fresh = await _begin(core.admin, render_nonce="fresh_render")
    assert fresh["context"] != context["context"]


async def test_seventeenth_begin_evicts_old_context_without_affecting_newest(
    core: Core,
) -> None:
    contexts = [
        await _begin(core.admin, render_nonce=f"render_{index}") for index in range(17)
    ]
    oldest = await _report(
        core.admin, complete=True, **_binding(contexts[0], render_nonce="render_0")
    )
    assert oldest["audit"]["reason"] == "unknown_context"
    newest = await _report(
        core.admin, **_binding(contexts[-1], render_nonce="render_16")
    )
    assert newest["audit"]["reason"] not in {"unknown_context", "stale_context"}


async def test_global_lease_eviction_spans_real_connections(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(observations, "MAX_LEASES", 3)
    first = await _begin(core.admin)
    other = await core.clients(core.hass)
    for index in range(2):
        await _begin(other, render_nonce=f"other_{index}")
    await other.close()
    await core.hass.async_block_till_done()
    for index in range(2):
        await _begin(core.admin, render_nonce=f"replacement_{index}")
    retained = await _report(core.admin, **_binding(first))
    assert retained["audit"]["reason"] != "unknown_context"
    newest = await core.clients(core.hass)
    await _begin(newest, render_nonce="global_overflow")
    result = await _report(core.admin, complete=True, **_binding(first))
    assert result["audit"]["reason"] == "unknown_context"


@pytest.mark.parametrize(
    "reads",
    [["sensor.named"], ["sensor.named", "sensor.startup_a", "sensor.startup_b"]],
)
async def test_unqualified_evidence_reload_never_changes_promoted_state(
    core: Core,
    reads: list[str],
) -> None:
    for entity_id in {*reads, "sensor.promoted", "sensor.pinned", "sensor.seed"}:
        core.hass.states.async_set(entity_id, "1")
    saved = await core.service.async_get_document("lovelace")
    saved.update(
        observed={"sensor.promoted": {"last_day": 7, "unfiltered": True}},
        pins=["sensor.pinned"],
        exclusions=["light.static"],
        seeded=["sensor.seed"],
        report_day=9,
        audits={"room": {"complete": False}},
        effective=["sensor.pinned", "sensor.promoted"],
    )
    core.service.async_stop()
    await Store[dict[str, Any]](
        core.hass, 1, documents.storage_key("lovelace")
    ).async_save(saved)
    await core.reload()
    context = await _begin(core.admin)
    assert context["audit_eligible"] is False
    before = await core.service.async_get_document("lovelace")
    promoted = {key: deepcopy(before[key]) for key in _PROMOTED_FIELDS}
    for complete in (False, True):
        result = await _report(
            core.admin,
            read=[*reads, "sensor.promoted"],
            complete=complete,
            **_binding(context),
        )
        assert result["audit"]["status"] == "incomplete"
    await _wait_saved(core.hass, "lovelace", set(reads))
    await core.reload()
    for complete in (False, True):
        await _report(core.admin, read=reads, complete=complete, **_binding(context))
    await _wait_saved(core.hass, "lovelace", set(reads))
    current = await core.service.async_get_document("lovelace")
    assert {key: current.get(key) for key in _PROMOTED_FIELDS} == promoted
    assert core.service.diagnostics()["serving"] is False


@pytest.mark.parametrize(
    "bound", ["ids", "bytes", "global_ids", "global_bytes", "dashboards"]
)
async def test_raw_capacity_is_shared_and_explicitly_reported(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
    bound: str,
) -> None:
    """Scaled resource limits retain bounded evidence and expose discarded IDs."""
    await core.dashboard("dashboard-second")
    ids = [f"sensor.capacity_{index}" for index in range(12)]
    for entity_id in ids:
        core.hass.states.async_set(entity_id, "1")
    if bound == "ids":
        monkeypatch.setattr(documents, "RAW_ID_LIMIT", 3)
    elif bound == "bytes":
        monkeypatch.setattr(documents, "RAW_BYTE_LIMIT", 900)
    elif bound == "global_ids":
        monkeypatch.setattr(documents, "RAW_GLOBAL_ID_LIMIT", 3)
    elif bound == "global_bytes":
        monkeypatch.setattr(documents, "RAW_GLOBAL_BYTE_LIMIT", 900)
    else:
        monkeypatch.setattr(documents, "RAW_DASHBOARD_LIMIT", 1)
    first = await _report(core.admin, read=ids[:2], dropped=2)
    assert first["accepted"] == 2
    second = await _report(core.admin, "dashboard-second", read=ids[2:])
    third = await _report(core.admin, read=ids[2:])
    assert first["accepted"] + second["accepted"] + third["accepted"] < 22
    await core.hass.async_block_till_done()
    snapshots = [
        await core.service.async_get_document(key)
        for key in ("lovelace", "dashboard-second")
    ]
    raw = [
        doc["raw_observations"]
        for doc in snapshots
        if doc and "raw_observations" in doc
    ]
    assert all(len(row["ids"]) <= documents.RAW_ID_LIMIT for row in raw)
    assert all(row["bytes"] <= documents.RAW_BYTE_LIMIT for row in raw)
    assert sum(len(row["ids"]) for row in raw) <= documents.RAW_GLOBAL_ID_LIMIT
    assert sum(row["bytes"] for row in raw) <= documents.RAW_GLOBAL_BYTE_LIMIT
    assert len(raw) <= documents.RAW_DASHBOARD_LIMIT
    for row in raw:
        assert row["bytes"] == len(
            json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode()
        )
    assert sum(row["dropped"].get("client", 0) for row in raw) == 2
    assert (
        sum(row["dropped"].get("capacity", 0) for row in raw)
        + core.service.observation_drops["capacity"]
        > 0
    )


@pytest.mark.parametrize("bound", ["global_ids", "global_bytes", "dashboards"])
async def test_reload_revalidates_persisted_global_raw_capacity(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
    bound: str,
) -> None:
    """Individually valid Store files cannot exceed the shared budget on reload."""
    paths = ("lovelace", "dashboard-second", "dashboard-third")
    for path in paths[1:]:
        await core.dashboard(path)
    promoted = {}
    for index, path in enumerate(paths):
        entity_id = f"sensor.persisted_{index}"
        core.hass.states.async_set(entity_id, "1")
        assert (await _report(core.admin, path, read=[entity_id]))["accepted"] == 1
        saved = await _wait_saved(core.hass, path, {entity_id})
        promoted[path] = {key: deepcopy(saved.get(key)) for key in _PROMOTED_FIELDS}
    if bound == "global_ids":
        monkeypatch.setattr(documents, "RAW_GLOBAL_ID_LIMIT", 2)
    elif bound == "global_bytes":
        monkeypatch.setattr(documents, "RAW_GLOBAL_BYTE_LIMIT", 800)
    else:
        monkeypatch.setattr(documents, "RAW_DASHBOARD_LIMIT", 2)
    await core.reload()
    raw = []
    for path in paths:
        current = await core.service.async_get_document(path)
        assert {key: current.get(key) for key in _PROMOTED_FIELDS} == promoted[path]
        if "raw_observations" in current:
            raw.append(current["raw_observations"])
    assert 0 < len(raw) < len(paths)
    assert len(raw) <= documents.RAW_DASHBOARD_LIMIT
    assert sum(len(row["ids"]) for row in raw) <= documents.RAW_GLOBAL_ID_LIMIT
    assert sum(row["bytes"] for row in raw) <= documents.RAW_GLOBAL_BYTE_LIMIT
    assert core.service.observation_drops["invalid_stored"] > 0
    # A second reload must consume the cleaned persistent result, not revive it.
    await core.service.async_refresh()
    await core.reload()
    second = [await core.service.async_get_document(path) for path in paths]
    assert sum("raw_observations" in doc for doc in second) == len(raw)


async def test_zero_id_raw_dashboard_consumes_capacity_after_reload(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(documents, "RAW_DASHBOARD_LIMIT", 1)
    await core.dashboard("dashboard-second")
    result = await _report(core.admin, read=["sensor.unknown"])
    assert result["accepted"] == 0
    saved = await _wait_saved(core.hass, "lovelace", set())
    assert saved["raw_observations"]["ids"] == {}
    assert saved["raw_observations"]["dropped"]["unknown"] == 1
    await core.reload()
    core.hass.states.async_set("sensor.known", "1")
    result = await _report(core.admin, "dashboard-second", read=["sensor.known"])
    assert result["accepted"] == 0
    assert core.service.observation_drops["capacity"] == 1
    second = await core.service.async_get_document("dashboard-second")
    assert second is None or "raw_observations" not in second


async def test_expired_empty_raw_dashboard_releases_admission_capacity(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(documents, "RAW_DASHBOARD_LIMIT", 1)
    await core.dashboard("dashboard-second")
    await _report(core.admin, dropped=1)
    saved = await _wait_saved(core.hass, "lovelace", set())
    promoted = {key: deepcopy(saved.get(key)) for key in _PROMOTED_FIELDS}
    future = documents.dt_util.utcnow() + timedelta(days=31)
    monkeypatch.setattr(documents.dt_util, "utcnow", lambda: future)
    core.hass.states.async_set("sensor.after_expiry", "1")
    result = await _report(core.admin, "dashboard-second", read=["sensor.after_expiry"])
    assert result["accepted"] == 1
    await _wait_saved(core.hass, "dashboard-second", {"sensor.after_expiry"})
    await core.reload()
    old = await core.service.async_get_document("lovelace")
    assert "raw_observations" not in old
    assert {key: old.get(key) for key in _PROMOTED_FIELDS} == promoted


async def test_raw_calendar_retention_never_refreshes_promoted_retention(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core.hass.states.async_set("sensor.old_raw", "1")
    core.hass.states.async_set("sensor.new_raw", "1")
    await _report(core.admin, read=["sensor.old_raw"])
    await _wait_saved(core.hass, "lovelace", {"sensor.old_raw"})
    before = await core.service.async_get_document("lovelace")
    promoted = {key: deepcopy(before[key]) for key in _PROMOTED_FIELDS}
    future = documents.dt_util.utcnow() + timedelta(days=31)
    monkeypatch.setattr(documents.dt_util, "utcnow", lambda: future)
    result = await _report(core.admin, read=["sensor.new_raw"])
    assert result["accepted"] == 1
    saved = await _wait_saved(core.hass, "lovelace", {"sensor.new_raw"})
    assert set(saved["raw_observations"]["ids"]) == {"sensor.new_raw"}
    assert {key: saved.get(key) for key in _PROMOTED_FIELDS} == promoted


async def test_raw_activity_does_not_extend_browser_promoted_retention(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Day-29 diagnostics survive without keeping day-zero promoted state alive."""
    path = "dashboard-browser"
    await core.dashboard(path)
    await core.service.async_report_browser(path)
    await core.service.async_refresh()
    saved = await core.service.async_get_document(path)
    saved.update(
        observed={"sensor.previous": {"last_day": 7, "unfiltered": True}},
        report_day=9,
        audits={"room": {"complete": False}},
        effective=["sensor.previous"],
    )
    core.service.async_stop()
    await Store[dict[str, Any]](core.hass, 1, documents.storage_key(path)).async_save(
        saved
    )
    await core.reload()
    start = documents.dt_util.utcnow()
    monkeypatch.setattr(documents.dt_util, "utcnow", lambda: start + timedelta(days=29))
    core.hass.states.async_set("sensor.diagnostic", "1")
    context = await _begin(core.admin, path)
    result = await _report(
        core.admin, path, read=["sensor.diagnostic"], **_binding(context)
    )
    assert result["accepted"] == 1
    await _wait_saved(core.hass, path, {"sensor.diagnostic"})
    monkeypatch.setattr(documents.dt_util, "utcnow", lambda: start + timedelta(days=31))
    await core.service.async_refresh()
    await core.reload()
    current = await core.service.async_get_document(path)
    assert current["incarnation"] != saved["incarnation"]
    assert current["observed"] == {}
    assert current["audits"] == {}
    assert current["report_day"] == 0
    assert current.get("effective", []) == []
    assert current["static"] == current["pins"] == []
    assert set(current["raw_observations"]["ids"]) == {"sensor.diagnostic"}


async def test_client_qualification_flag_cannot_upgrade_a_context(core: Core) -> None:
    context = await _begin(core.admin)
    assert context["audit_eligible"] is False
    binding = _binding(context)
    binding["lifecycle"]["audit_eligible"] = True
    response = await _request(
        core.admin,
        "report",
        dashboard="lovelace",
        view="room",
        read=["light.static"],
        missing=[],
        dropped=0,
        complete=True,
        stream="unfiltered",
        **binding,
    )
    assert not response["success"] and response["error"]["code"] == "invalid_format"
    doc = await core.service.async_get_document("lovelace")
    assert not doc.get("raw_observations") and doc["observed"] == {}


async def test_unsupported_source_begin_leaves_existing_document_intact(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    before = await core.service.async_get_document("lovelace")
    await (
        core.hass.data[LOVELACE_DATA]
        .dashboards[None]
        .async_save({"views": [], "strategy": {"unsafe_integer": 2**53}})
    )
    response = await _request(
        core.admin, "begin", dashboard="lovelace", view="room", render_nonce="render_1"
    )
    assert (
        not response["success"] and response["error"]["code"] == "analysis_unavailable"
    )
    assert await core.service.async_get_document("lovelace") == before


@pytest.mark.parametrize("membership", ["entity_area", "device_area"])
async def test_registry_audit_fences_exclude_ordinary_changes_but_include_area_create(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
    membership: str,
) -> None:
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    registry = er.async_get(core.hass)
    area = ar.async_get(core.hass).async_create("Kitchen")
    if membership == "entity_area":
        # Core restores a deleted entry's direct area on create; its create API
        # deliberately has no area_id argument.
        original = registry.async_get_or_create("sensor", "test", "area_restore")
        registry.async_update_entity(original.entity_id, area_id=area.id)
        registry.async_remove(original.entity_id)
    else:
        config_entry = MockConfigEntry(domain="test")
        config_entry.add_to_hass(core.hass)
        device = dr.async_get(core.hass).async_get_or_create(
            config_entry_id=config_entry.entry_id,
            identifiers={("test", "area_device")},
        )
        dr.async_get(core.hass).async_update_device(device.id, area_id=area.id)
    await core.hass.async_block_till_done()
    clock = [100.0]
    monkeypatch.setattr(core.service.observations, "_now", lambda: clock[0])
    context = await _begin(core.admin)
    await _report(core.admin, **_binding(context))
    ordinary = registry.async_get_or_create("sensor", "test", "ordinary")
    registry.async_update_entity_options(
        ordinary.entity_id, "conversation", {"should_expose": False}
    )
    registry.async_update_entity(ordinary.entity_id, new_entity_id="sensor.renamed")
    await core.hass.async_block_till_done()
    clock[0] += 61
    control = await _report(core.admin, complete=True, **_binding(context))
    assert control["audit"]["reason"] == "promotion_unqualified"
    if membership == "entity_area":
        created = registry.async_get_or_create("sensor", "test", "area_restore")
        assert created.area_id == area.id
    else:
        registry.async_get_or_create(
            "sensor", "test", "area_device_entity", device_id=device.id
        )
    await core.hass.async_block_till_done()
    result = await _report(core.admin, complete=True, **_binding(context))
    assert result["audit"]["reason"] == "stale_context"


@pytest.mark.parametrize(
    "core", [{"lovelace": {"resource_mode": "yaml", "resources": []}}], indirect=True
)
async def test_real_resource_reload_fences_context_before_analysis_debounce(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    await core.hass.async_add_executor_job(
        Path(core.hass.config.path("configuration.yaml")).write_text,
        "lovelace:\n  resource_mode: yaml\n  resources: []\n",
    )
    context = await _begin(core.admin)
    await core.hass.services.async_call(
        "lovelace", "reload_resources", {}, blocking=True
    )
    result = await _report(core.admin, complete=True, **_binding(context))
    assert result["audit"]["reason"] == "stale_context"


async def test_stop_removes_receiver_subscription_and_reuses_same_real_connection(
    core: Core,
) -> None:
    await _begin(core.admin)
    connection = core.connections[-1]
    subscribed = len(connection.subscriptions)
    assert subscribed > 0
    for _ in range(3):
        await core.reload()
        assert len(connection.subscriptions) == subscribed - 1
        context = await _begin(core.admin)
        assert context["audit_eligible"] is False
        assert len(connection.subscriptions) == subscribed


async def test_required_analysis_failure_refuses_begin_until_real_refresh_recovers(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    loader = core.hass.data[LOVELACE_DATA].dashboards[None]
    # This is valid source-identity input, but the real adapter cannot analyze
    # its malformed view shape. Keep the original document's last good state.
    invalid = {"views": ["not a view object"]}
    assert source_identity(invalid).hash
    await loader.async_save(invalid)
    await core.service.async_refresh()
    assert (
        core.service.diagnostics()["unavailable"]["lovelace"] == "analysis_unavailable"
    )
    # Restoring a source that Core can serve does not substitute for required
    # static analysis, which has not yet run at the production debounce seam.
    await loader.async_save(_config())
    assert await loader.async_load(False) == _config()
    before = await core.service.async_get_document("lovelace")
    response = await _request(
        core.admin, "begin", dashboard="lovelace", view="room", render_nonce="render_1"
    )
    assert not response["success"]
    assert response["error"]["code"] == "analysis_unavailable"
    assert await core.service.async_get_document("lovelace") == before
    await core.service.async_refresh()
    assert (await _begin(core.admin))["audit_eligible"] is False


async def test_connection_capacity_is_released_on_real_websocket_close(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(observations, "MAX_CONNECTIONS", 2)
    await _begin(core.admin)
    other = await core.clients(core.hass)
    retained = await _begin(other)
    third = await core.clients(core.hass)
    refused = await _request(
        third, "begin", dashboard="lovelace", view="room", render_nonce="render_1"
    )
    assert not refused["success"]
    assert refused["error"]["code"] == "analysis_unavailable"
    await core.admin.close()
    await core.hass.async_block_till_done()
    assert (await _begin(third))["audit_eligible"] is False
    result = await _report(other, **_binding(retained))
    assert result["audit"]["reason"] not in {"unknown_context", "stale_context"}


async def test_source_only_and_raw_dashboards_share_capacity_until_calendar_expiry(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(documents, "RAW_DASHBOARD_LIMIT", 2)
    await core.dashboard("dashboard-source")
    await core.dashboard("dashboard-overflow")
    await _begin(core.admin, "dashboard-source")
    assert (await _report(core.admin, read=["light.static"]))["accepted"] == 1
    await _wait_saved(core.hass, "lovelace", {"light.static"})
    await core.service.async_refresh()
    source_only = await core.service.async_get_document("dashboard-source")
    assert "raw_observations" not in source_only
    assert source_only["source_binding"]["hash"]
    for reloaded in (False, True):
        if reloaded:
            await core.reload()
        refused = await _request(
            core.admin,
            "begin",
            dashboard="dashboard-overflow",
            view="room",
            render_nonce="render_1",
        )
        assert not refused["success"]
        assert refused["error"]["code"] == "analysis_unavailable"
        result = await _report(core.admin, "dashboard-overflow", read=["light.static"])
        assert result["accepted"] == 0
    future = documents.dt_util.utcnow() + timedelta(days=31)
    monkeypatch.setattr(documents.dt_util, "utcnow", lambda: future)
    # Admission itself must release stale capacity, before any scheduled refresh.
    assert (await _begin(core.admin, "dashboard-overflow"))["audit_eligible"] is False
    await core.service.async_refresh()
    await core.reload()
    assert (await _begin(core.admin, "dashboard-source"))["audit_eligible"] is False
    scoped = await core.service.async_get_document("lovelace")
    assert "raw_observations" not in scoped
    assert scoped["static"] == ["light.static"]
