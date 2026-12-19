"""A paired native caller follows durable desired profiles without a browser."""

import asyncio
import hashlib
from copy import deepcopy
from typing import Any

import pytest
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.storage import Store
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.profile_convergence import (
    DATA_PROFILE_CONVERGENCE,
    ProfileConvergence,
)
from custom_components.panel_assistant.transport_protocol import HELLO_SCHEMA
from custom_components.panel_assistant.transport_sessions import (
    PanelSession,
    async_get_sessions,
    session_diagnostics,
    signal_session_changed,
)
from tests.test_embed import (
    HELLO,
    LoopClock,
    SessionPanel,
    _connect_panel,
)
from tests.test_embed import entry as entry
from tests.test_embed import panel as panel
from tests.test_embed import session_panels as session_panels
from tests.test_transport import WsClientFactory

BODY = "schema: 2\nid: owner-test\nversion: '1'\ndisplay_name: Owner\nhardware: {}\n"


class DurableIntent:
    """A storage-owner contract stand-in, persisted through HA's real Store."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self.store: Store[dict[str, Any]] = Store(hass, 1, "test_profile_desired")
        self.entry_id = entry_id
        self.intent: dict[str, Any] | None = None
        self.results: list[dict[str, Any]] = []

    async def edit(self, body: str = BODY) -> None:
        sequence = self.intent["sequence"] + 1 if self.intent else 1
        applied_ref = self.intent.get("applied_ref") if self.intent else None
        revision = hashlib.sha256(body.encode()).hexdigest()
        self.intent = {
            "assignment_id": "a" * 32,
            "intent_id": hashlib.sha256(("profile:" + revision).encode()).hexdigest(),
            "sequence": sequence,
            "profile_id": "owner-profile",
            "key": "custom:owner-test:" + revision,
            "ref": {"id": "owner-test", "revision": revision},
            "yaml": body,
            "applied_ref": applied_ref,
        }
        await self.store.async_save(self.intent)

    async def load(self) -> None:
        self.intent = await self.store.async_load()

    async def async_record_catalog(
        self,
        session: PanelSession,
        catalog: dict[str, Any],
        *,
        allow_release: bool = True,
    ) -> bool:
        return session.entry_id == self.entry_id

    async def async_follow_intent(
        self, entry_id: str, catalog: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        assert entry_id == self.entry_id
        return deepcopy(self.intent)

    async def async_follow_recover(
        self, entry_id: str, catalog: dict[str, Any], receipt: dict[str, Any] | None
    ) -> None:
        """This explicit custom-profile stand-in has no supplied enrollment."""

    async def async_follow_sequence(
        self, entry_id: str, intent_id: str, minimum: int
    ) -> dict[str, Any] | None:
        assert entry_id == self.entry_id
        if self.intent is None or self.intent["intent_id"] != intent_id:
            return None
        self.intent["sequence"] = max(self.intent["sequence"], minimum)
        await self.store.async_save(self.intent)
        return deepcopy(self.intent)

    async def async_follow_result(
        self, entry_id: str, intent_id: str, result: dict[str, Any]
    ) -> bool:
        assert entry_id == self.entry_id
        if self.intent is None or self.intent["intent_id"] != intent_id:
            return False
        self.intent["result"] = deepcopy(result)
        self.intent["applied_ref"] = deepcopy(result.get("applied_ref"))
        self.results.append(deepcopy(result))
        await self.store.async_save(self.intent)
        return True

    @property
    def state(self) -> str | None:
        return self.intent.get("result", {}).get("state") if self.intent else None


class NativeProfiles:
    """A native endpoint; its durable receipt survives transport replacement."""

    def __init__(self) -> None:
        self.receipt: dict[str, Any] | None = None
        self.status: dict[str, Any] = {
            "catalog_revision": 1,
            "profiles": [],
            "selection": {"mode": "auto"},
            "activation": {"state": "active"},
            "active": {"ref": {"id": "generic", "revision": "0" * 64}},
        }
        self.applies: list[dict[str, Any]] = []
        self.apply_error: str | None = None
        self.status_entered = asyncio.Event()
        self.status_gate: asyncio.Event | None = None
        self.apply_entered = asyncio.Event()
        self.apply_gate: asyncio.Event | None = None

    async def catalog(self, event: dict[str, Any]) -> dict[str, Any]:
        assert "origin" not in event
        return {"outcome": "applied", "result": deepcopy(self.status)}

    def result(self) -> dict[str, Any]:
        return {
            "outcome": "applied",
            "result": {
                "ok": True,
                "status": {
                    key: deepcopy(value)
                    for key, value in self.status.items()
                    if key != "profiles"
                },
                "receipt": deepcopy(self.receipt),
            },
        }

    async def read(self, event: dict[str, Any]) -> dict[str, Any]:
        assert "origin" not in event
        self.status_entered.set()
        if self.status_gate is not None:
            await self.status_gate.wait()
        return self.result()

    async def apply(self, event: dict[str, Any]) -> dict[str, Any]:
        assert "origin" not in event
        args = deepcopy(event["args"])
        self.applies.append(args)
        if self.apply_error:
            return {
                "outcome": "applied",
                "result": {"ok": False, "error": self.apply_error},
            }
        self.receipt = {
            key: args[key] for key in ("assignment_id", "intent_id", "sequence")
        }
        self.receipt.update(
            ref={
                "id": "owner-test",
                "revision": hashlib.sha256(args["body"].encode()).hexdigest(),
            },
            state="applying",
        )
        self.status["active"] = {"ref": self.receipt["ref"]}
        self.status["activation"] = {"state": "applying"}
        self.apply_entered.set()
        if self.apply_gate is not None:
            await self.apply_gate.wait()
        return self.result()

    def healthy(self) -> None:
        assert self.receipt is not None
        self.receipt["state"] = "applied"
        self.status["activation"] = {"state": "active"}

    def rollback(self) -> None:
        assert self.receipt is not None
        self.receipt.update(state="rolled_back", error="startup-unhealthy")
        self.status["activation"] = {"state": "active"}
        self.status["active"] = {"ref": {"id": "generic", "revision": "0" * 64}}

    def serve(self, live: SessionPanel) -> None:
        live.answers.update(
            {
                "profiles": self.catalog,
                "profiles.managed_status": self.read,
                "profiles.managed_apply": self.apply,
            }
        )


@pytest.fixture
async def native() -> NativeProfiles:
    return NativeProfiles()


@pytest.fixture
async def live(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
    native: NativeProfiles,
) -> SessionPanel:
    started = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
        {
            **HELLO,
            "app": {**HELLO["app"], "version": "1.1.0-rc1", "version_code": 93280},
            "managed_profiles": {"version": 1},
        },
    )
    native.serve(started)
    return started


@pytest.fixture
async def owner(hass: HomeAssistant, entry: MockConfigEntry, live: SessionPanel) -> Any:
    library = DurableIntent(hass, entry.entry_id)
    await library.edit()
    worker = ProfileConvergence(hass, library)
    hass.data[DOMAIN][DATA_PROFILE_CONVERGENCE] = worker
    yield library, worker
    await worker.async_stop()
    hass.data[DOMAIN].pop(DATA_PROFILE_CONVERGENCE, None)


async def _settle(hass: HomeAssistant) -> None:
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_background_apply_waits_for_exact_healthy_native_receipt(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    live: SessionPanel,
    owner: Any,
    native: NativeProfiles,
) -> None:
    library, worker = owner
    await worker.async_start()
    await _settle(hass)
    assert len(native.applies) == 1
    assert native.applies[0]["body"] == BODY
    assert library.state == "applying"
    assert library.intent["result"]["applied_ref"] == {
        "id": "generic",
        "revision": "0" * 64,
    }
    assert session_diagnostics(hass, entry.entry_id)["managed_profiles"] == {
        "offered": True
    }

    # The candidate's active summary is insufficient while startup is applying.
    worker.changed()
    await _settle(hass)
    assert library.state == "applying"
    assert len(native.applies) == 1
    native.healthy()
    worker.changed()
    await _settle(hass)
    assert library.state == "applied"
    assert library.intent["result"]["applied_ref"] == library.intent["ref"]


async def test_newer_edit_supersedes_work_waiting_on_native_read(
    hass: HomeAssistant, owner: Any, native: NativeProfiles
) -> None:
    library, worker = owner
    native.status_gate = asyncio.Event()
    worker.changed()
    await native.status_entered.wait()
    latest = BODY + "# newest edit\n"
    await library.edit(latest)
    worker.changed()
    native.status_gate.set()
    await _settle(hass)
    assert [request["body"] for request in native.applies] == [latest]


async def test_rollback_is_terminal_across_worker_and_library_restart(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    owner: Any,
    native: NativeProfiles,
) -> None:
    library, worker = owner
    worker.changed()
    await _settle(hass)
    native.rollback()
    worker.changed()
    await _settle(hass)
    assert library.state == "rolled_back"
    await worker.async_stop()
    restored = DurableIntent(hass, entry.entry_id)
    await restored.load()
    resumed = ProfileConvergence(hass, restored)
    try:
        await resumed.async_start()
        await _settle(hass)
        assert restored.state == "rolled_back"
        assert len(native.applies) == 1
        await restored.edit(BODY + "# fixed version\n")
        resumed.changed()
        await _settle(hass)
        assert len(native.applies) == 2
    finally:
        await resumed.async_stop()


async def test_native_rejection_without_receipt_survives_ha_restart(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    owner: Any,
    native: NativeProfiles,
) -> None:
    library, worker = owner
    native.apply_error = "profile-incompatible"
    worker.changed()
    await _settle(hass)
    assert library.state == "rejected"
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    offered = session.managed_profiles_offer
    session.managed_profiles_offer = None
    worker.changed()
    await _settle(hass)
    assert library.state == "rejected"
    session.managed_profiles_offer = offered
    await worker.async_stop()
    restored = DurableIntent(hass, entry.entry_id)
    await restored.load()
    resumed = ProfileConvergence(hass, restored)
    try:
        await resumed.async_start()
        await _settle(hass)
        assert restored.state == "rejected"
        assert len(native.applies) == 1
    finally:
        await resumed.async_stop()


async def test_restore_uses_sequence_above_foreign_native_receipt(
    hass: HomeAssistant, owner: Any, native: NativeProfiles
) -> None:
    library, worker = owner
    native.receipt = {
        "assignment_id": "other-installation",
        "intent_id": "f" * 64,
        "sequence": 42,
        "ref": {"id": "other", "revision": "f" * 64},
        "state": "applied",
    }
    worker.changed()
    await _settle(hass)
    assert [request["sequence"] for request in native.applies] == [43]
    assert library.intent["sequence"] == 43


async def test_matching_newer_native_receipt_is_adopted_without_reactivation(
    hass: HomeAssistant, owner: Any, native: NativeProfiles
) -> None:
    library, worker = owner
    native.receipt = {
        **{key: library.intent[key] for key in ("assignment_id", "intent_id", "ref")},
        "sequence": 42,
        "state": "applied",
    }
    native.status["active"] = {"ref": library.intent["ref"]}
    worker.changed()
    await _settle(hass)
    assert native.applies == []
    assert library.intent["sequence"] == 42
    assert library.state == "applied"


async def test_offline_latest_edit_resumes_at_next_authenticated_hello(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    live: SessionPanel,
    session_panels: list[SessionPanel],
    owner: Any,
    native: NativeProfiles,
) -> None:
    library, worker = owner
    await worker.async_start()
    await _settle(hass)
    await live.ws.close()
    await _settle(hass)
    latest = BODY + "# edit while offline\n"
    await library.edit(latest)
    worker.changed()
    await _settle(hass)
    assert library.state == "offline"
    assert len(native.applies) == 1
    reconnected = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
        {
            **HELLO,
            "app": {**HELLO["app"], "version": "1.1.0-rc1", "version_code": 93280},
            "managed_profiles": {"version": 1},
        },
    )
    native.serve(reconnected)
    await _settle(hass)
    assert [request["body"] for request in native.applies] == [BODY, latest]


async def test_lost_apply_reply_is_observed_after_reconnect_without_duplicate(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    live: SessionPanel,
    session_panels: list[SessionPanel],
    owner: Any,
    native: NativeProfiles,
) -> None:
    library, worker = owner
    native.apply_gate = asyncio.Event()
    worker.changed()
    await native.apply_entered.wait()
    native.healthy()
    await live.ws.close()
    await _settle(hass)
    reconnected = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
        {
            **HELLO,
            "app": {**HELLO["app"], "version": "1.1.0-rc1", "version_code": 93280},
            "managed_profiles": {"version": 1},
        },
    )
    native.serve(reconnected)
    await _settle(hass)
    assert library.state == "applied"
    assert len(native.applies) == 1


@pytest.mark.parametrize("offer", [None, {"version": 2}, {"version": True}, {}])
async def test_unoffered_versions_never_receive_background_mutation(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    owner: Any,
    native: NativeProfiles,
    offer: Any,
) -> None:
    library, worker = owner
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    session.managed_profiles_offer = HELLO_SCHEMA(
        {**HELLO, "managed_profiles": offer}
    ).get("managed_profiles")
    worker.changed()
    await _settle(hass)
    assert library.state == "unsupported"
    assert native.applies == []


async def test_transient_busy_retries_automatically_without_browser_or_new_hello(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    owner: Any,
    native: NativeProfiles,
) -> None:
    library, worker = owner
    clock = LoopClock(hass, monkeypatch)
    native.apply_error = "activation-in-progress"
    worker.changed()
    await _settle(hass)
    assert library.state == "error"
    native.apply_error = None
    await clock.skip(3)
    await _settle(hass)
    assert len(native.applies) == 2
    assert library.state == "applying"


async def test_no_assignment_at_start_does_not_strand_later_work(
    hass: HomeAssistant,
    owner: Any,
    native: NativeProfiles,
) -> None:
    library, worker = owner
    library.intent = None
    await worker.async_start()
    await _settle(hass)
    assert native.applies == []
    await library.edit()
    worker.changed()
    await _settle(hass)
    assert len(native.applies) == 1


@pytest.mark.parametrize("error", ["expired", "interrupted-before-activation"])
async def test_native_preselection_interruption_resumes_with_fresh_sequence(
    hass: HomeAssistant,
    owner: Any,
    native: NativeProfiles,
    error: str,
) -> None:
    library, worker = owner
    native.receipt = {
        **{key: library.intent[key] for key in ("assignment_id", "intent_id", "ref")},
        "sequence": 7,
        "state": "rejected",
        "error": error,
    }
    worker.changed()
    await _settle(hass)
    assert [request["sequence"] for request in native.applies] == [8]
    assert library.state == "applying"


async def test_last_healthy_bytes_remain_visible_during_new_apply_and_offline(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    owner: Any,
    native: NativeProfiles,
    live: SessionPanel,
) -> None:
    library, worker = owner
    worker.changed()
    await _settle(hass)
    native.healthy()
    worker.changed()
    await _settle(hass)
    previous_ref = deepcopy(library.intent["ref"])
    assert library.state == "applied"
    await library.edit(BODY + "# next revision\n")
    worker.changed()
    await _settle(hass)
    assert library.state == "applying"
    assert library.intent["result"]["desired_ref"] != previous_ref
    assert library.intent["result"]["applied_ref"] == previous_ref
    disconnected = asyncio.Event()

    @callback
    def observe_disconnect() -> None:
        if async_get_sessions(hass).get(entry.entry_id) is None:
            disconnected.set()

    unsubscribe = async_dispatcher_connect(
        hass, signal_session_changed(entry.entry_id), observe_disconnect
    )
    assert live.task is not None
    live.task.cancel()
    await live.ws.close()
    async with asyncio.timeout(5):
        await disconnected.wait()
    unsubscribe()
    await _settle(hass)
    assert library.state == "offline"
    assert library.intent["result"]["applied_ref"] == previous_ref


async def test_older_same_intent_rollback_cannot_poison_newer_sequence(
    hass: HomeAssistant,
    owner: Any,
    native: NativeProfiles,
) -> None:
    library, worker = owner
    library.intent["sequence"] = 8
    native.receipt = {
        **{key: library.intent[key] for key in ("assignment_id", "intent_id", "ref")},
        "sequence": 7,
        "state": "rolled_back",
        "error": "startup-unhealthy",
    }
    worker.changed()
    await _settle(hass)
    assert [request["sequence"] for request in native.applies] == [8]
    assert library.state == "applying"
