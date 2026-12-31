"""Committed library changes reach the paired panel and live discovery owners."""

# ruff: noqa: F401, F811 -- shared native-session and network boundary fixtures.

import asyncio
import hashlib
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import profile_discovery_runtime
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.device_profiles import (
    async_get_profile_library,
    async_setup_device_profiles,
)
from custom_components.panel_assistant.profile_library import ProfileLibrary
from custom_components.panel_assistant.profile_runtime import (
    async_setup_profile_runtime,
)

from .test_device_profiles import _ok, _save
from .test_embed import HELLO, LoopClock, SessionPanel, _connect_panel
from .test_migration_targets import _offers, adb_open
from .test_profile_assignments import _assign
from .test_profile_convergence import (
    NativeProfiles,
    entry,
    live,
    native,
    panel,
    session_panels,
)
from .test_profile_discovery_runtime import Network, network
from .test_transport import WsClientFactory

BODY = "schema: 2\nid: owner-test\nversion: '1'\ndisplay_name: Owner\nhardware: {}\n"


@pytest.fixture(autouse=True)
def _runtime_network(network: Network, adb_open: Any) -> None:
    """Keep network boundaries installed before domain startup fixtures run."""


async def drain(hass: HomeAssistant) -> None:
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_saved_current_heads_drive_discovery_once_and_stop_with_ha(
    hass: HomeAssistant, network: Network, caplog: pytest.LogCaptureFixture
) -> None:
    assert await async_setup_component(hass, "http", {})
    await async_setup_device_profiles(hass)
    owner = await async_setup_profile_runtime(hass)
    assert await async_setup_profile_runtime(hass) is owner
    assert len(network.browsers) == 1
    library = await async_get_profile_library(hass)
    network.announce("Workshop-1")
    saved = await library.async_save(
        BODY + "platform:\n  vendor_mdns: ['Workshop-*._custom._tcp']\n",
        library.generation,
    )
    await drain(hass)
    assert len(_offers(hass)) == 1

    # Replacing the current head withdraws its old rule.
    await library.async_save(
        BODY + "platform:\n  vendor_mdns: ['Other-*._custom._tcp']\n",
        library.generation,
        edit_key=saved["profile"]["key"],
    )
    await drain(hass)
    network.announce("Workshop-2", addresses=("192.168.1.71",))
    await drain(hass)
    assert len(_offers(hass)) == 1
    network.announce("Other-1", addresses=("192.168.1.72",))
    await drain(hass)
    assert len(_offers(hass)) == 2
    # No panel has been configured to use the superseded discovery profile.
    with pytest.raises(ValueError, match="no longer in the library"):
        library.get(saved["profile"]["key"])
    await asyncio.wait_for(hass.async_stop(force=True), 2)
    assert all(browser.cancelled for browser in network.browsers)
    network.shared.async_close.assert_not_awaited()
    assert "Unable to remove unknown job listener" not in caplog.text


async def test_domain_start_save_and_authenticated_reconnect_follow_real_store(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    live: SessionPanel,
    session_panels: list[SessionPanel],
    native: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No page or explicit worker call connects edits to actual native requests."""
    library = await async_get_profile_library(hass)
    saved = await library.async_save(BODY, library.generation)
    await library.async_assign(
        "panel", entry.entry_id, saved["profile"]["key"], library.generation
    )
    await drain(hass)
    assert [request["body"] for request in native.applies] == [BODY]
    assert library.convergence(entry.entry_id)["state"] == "applying"
    native.healthy()
    clock = LoopClock(hass, monkeypatch)
    await clock.skip(3)
    await drain(hass)
    assert library.convergence(entry.entry_id)["state"] == "applied"

    await live.ws.close()
    await drain(hass)
    latest = BODY + "# saved while offline\n"
    await library.async_save(
        latest, library.generation, edit_key=saved["profile"]["key"]
    )
    await drain(hass)
    assert library.convergence(entry.entry_id)["state"] == "offline"
    reconnected = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
        {**HELLO, "managed_profiles": {"version": 1}},
    )
    native.serve(reconnected)
    await drain(hass)
    assert [request["body"] for request in native.applies] == [BODY, latest]
    restored = ProfileLibrary(hass)
    await restored.async_load()
    desired = await restored.async_follow_intent(entry.entry_id, None)
    assert desired is not None and desired["yaml"] == latest
    assert library.convergence(entry.entry_id)["state"] == "applying"
    # Progress stays in memory; the token the panel was sent is on disk.
    assert desired["dispatched_intent"] == {
        "intent_id": native.applies[-1]["intent_id"],
        "sequence": native.applies[-1]["sequence"],
        "ref": desired["ref"],
    }


async def test_shutdown_cancels_a_current_discovery_lookup(
    hass: HomeAssistant, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert await async_setup_component(hass, "http", {})
    await async_setup_device_profiles(hass)
    await async_setup_profile_runtime(hass)
    library = await async_get_profile_library(hass)
    await library.async_save(
        BODY + "platform:\n  vendor_mdns: ['Waiting-*._custom._tcp']\n",
        library.generation,
    )
    await drain(hass)
    network.gate = asyncio.Event()
    lookup_started = asyncio.Event()

    def resolve(service_type: str, name: str) -> Any:
        lookup_started.set()
        return network.info(service_type, name)

    monkeypatch.setattr(profile_discovery_runtime, "AsyncServiceInfo", resolve)
    network.announce("Waiting-1")
    await asyncio.wait_for(lookup_started.wait(), 1)
    await asyncio.wait_for(hass.async_stop(force=True), 2)
    assert all(browser.cancelled for browser in network.browsers)
    assert not _offers(hass)


REF = {"id": "owner-test", "revision": hashlib.sha256(BODY.encode()).hexdigest()}


class FailingApp(NativeProfiles):
    """A panel whose app fails to start the profile until the app is updated."""

    def __init__(self) -> None:
        super().__init__()
        self.updated = False

    async def catalog(self, event: dict[str, Any]) -> dict[str, Any]:
        # Send again also reads the catalogue, on behalf of the administrator.
        return await super().catalog({k: v for k, v in event.items() if k != "origin"})

    def _hold(self) -> None:
        if not self.status["profiles"]:
            self.status["profiles"].append(
                {"ref": REF, "origin": "imported", "compatible": True}
            )
            self.status["catalog_revision"] += 1

    async def apply(self, event: dict[str, Any]) -> dict[str, Any]:
        reply = await super().apply(event)
        if self.apply_error:
            return reply
        # The app imports a managed profile before it selects it.
        self._hold()
        if self.updated:
            self.healthy()
        return self.result()

    async def preview(self, event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "applied",
            "result": {
                "compatible": True,
                "preview_token": "exact",
                "content_sha256": REF["revision"],
            },
        }

    async def imported(self, event: dict[str, Any]) -> dict[str, Any]:
        self._hold()
        return {"outcome": "applied", "result": {"ok": True, "imported_ref": REF}}

    def serve(self, live: SessionPanel) -> None:
        super().serve(live)
        live.answers.update(
            {"profiles.preview": self.preview, "profiles.import": self.imported}
        )


async def _row(admin: Any, entry: MockConfigEntry) -> dict[str, Any]:
    """Return the stored status the panel's row on the Profiles page shows."""
    view = await _ok(admin, "list")
    row = next(p for p in view["panels"] if p["entry_id"] == entry.entry_id)
    assert row["online"] is True
    status: dict[str, Any] = row["convergence"]
    return status


@pytest.mark.parametrize("restored", [False, True], ids=["", "ha-restored"])
@pytest.mark.parametrize("failure", ["rolled_back", "rejected"])
@pytest.mark.parametrize("remedy", ["send again", "automatic, then the profile"])
async def test_failed_profile_is_applied_on_request_after_the_app_is_fixed(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
    live: SessionPanel,
    failure: str,
    remedy: str,
    restored: bool,
) -> None:
    """The row's Send again must do what choosing the profile afresh does."""
    admin = await hass_ws_client(hass)
    native = FailingApp()
    native.serve(live)
    connected = live

    async def restart_app(version_code: int) -> None:
        nonlocal connected
        await connected.ws.close()
        await drain(hass)
        connected = await _connect_panel(
            hass,
            hass_ws_client,
            hass_client,
            session_panels,
            entry,
            hass_read_only_user.id,
            hass_read_only_access_token,
            {
                **HELLO,
                "app": {
                    **HELLO["app"],
                    "version": "1.1.0-rc1",
                    "version_code": version_code,
                },
                "managed_profiles": {"version": 1},
            },
        )
        native.serve(connected)
        await drain(hass)

    if failure == "rejected":
        native.apply_error = "profile-incompatible"
    saved = await _save(admin, BODY)
    key = saved["profile"]["key"]
    await _assign(admin, "panel", entry.entry_id, key)
    await drain(hass)
    assert len(native.applies) == 1
    if failure == "rolled_back":
        native.rollback()
        await restart_app(93280)
    assert (await _row(admin, entry))["state"] == failure
    if restored:
        # Home Assistant went back to a backup from before the panel's latest try.
        first = native.applies[0]
        native.receipt = {
            **{key: first[key] for key in ("assignment_id", "intent_id")},
            "sequence": first["sequence"] + 1,
            "ref": REF,
            "state": "rolled_back",
            "error": "startup-unhealthy",
        }

    # The owner updates the app, which now accepts the profile and starts with it.
    # Nothing is retried by itself: the failure is final until the owner asks.
    native.updated = True
    native.apply_error = None
    await restart_app(93281)
    assert (await _row(admin, entry))["state"] == failure
    assert len(native.applies) == 1

    async def send_again() -> None:
        # What the row's Send again button sends.
        generation = (await _ok(admin, "list"))["generation"]
        reply = await _ok(
            admin,
            "reconcile",
            entry_ids=[entry.entry_id],
            expected_generation=generation,
        )
        assert reply["results"][0]["state"] == "delivered"
        await drain(hass)

    if remedy == "send again":
        await send_again()
    else:
        await _assign(admin, "panel", entry.entry_id, None)
        await drain(hass)
        await _assign(admin, "panel", entry.entry_id, key)
    await drain(hass)

    row = await _row(admin, entry)
    shown = (row["state"], row["applied_ref"], len(native.applies))
    assert shown == ("applied", REF, 2)

    # A panel that runs the profile is not made to apply it again.
    await send_again()
    assert len(native.applies) == 2


async def _refuse_then_restore(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    native: FailingApp,
    running: dict[str, str],
) -> None:
    """Restore Home Assistant to a refusal from before the try that succeeded."""
    native.apply_error = "profile-incompatible"
    saved = await _save(admin, BODY)
    await _assign(admin, "panel", entry.entry_id, saved["profile"]["key"])
    await drain(hass)
    assert (await _row(admin, entry))["state"] == "rejected"
    first = native.applies[0]
    native.receipt = {
        **{key: first[key] for key in ("assignment_id", "intent_id")},
        "sequence": first["sequence"] + 1,
        "ref": REF,
        "state": "applied",
    }
    native.status["active"] = {"ref": running}
    native.apply_error = None
    native.updated = True


async def _send_again(admin: Any, *entries: MockConfigEntry) -> list[dict[str, Any]]:
    """Press the row's Send again button."""
    reply = await _ok(
        admin,
        "reconcile",
        entry_ids=[entry.entry_id for entry in entries],
        expected_generation=(await _ok(admin, "list"))["generation"],
    )
    results: list[dict[str, Any]] = reply["results"]
    return results


@pytest.mark.parametrize(
    ("running", "applies"), [(REF, 1), ({"id": "generic", "revision": "0" * 64}, 2)]
)
async def test_send_again_takes_a_later_result_only_while_the_profile_runs(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    entry: MockConfigEntry,
    live: SessionPanel,
    running: dict[str, str],
    applies: int,
) -> None:
    """After a restore, a panel already running the profile applies nothing."""
    admin = await hass_ws_client(hass)
    native = FailingApp()
    native.serve(live)
    await _refuse_then_restore(hass, admin, entry, native, running)

    assert [row["state"] for row in await _send_again(admin, entry)] == ["delivered"]
    await drain(hass)

    row = await _row(admin, entry)
    assert (row["state"], row["applied_ref"], len(native.applies)) == (
        "applied",
        REF,
        applies,
    )


async def test_a_panel_lost_during_send_again_can_be_sent_again(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    """The lost panel reports its own result; the next panel still gets one."""
    admin = await hass_ws_client(hass)
    native = FailingApp()
    native.serve(live)
    await _refuse_then_restore(hass, admin, entry, native, REF)
    offline = MockConfigEntry(domain=DOMAIN, title="Hallway")
    offline.add_to_hass(hass)

    native.status_entered.clear()
    native.status_gate = asyncio.Event()

    async def lose_panel() -> None:
        await native.status_entered.wait()
        await live.ws.close()

    lost = asyncio.create_task(lose_panel())
    results = await _send_again(admin, entry, offline)
    await lost
    assert [(r["entry_id"], r["state"]) for r in results] == [
        (entry.entry_id, "pending"),
        (offline.entry_id, "pending"),
    ]
    native.status_gate.set()
    await drain(hass)

    native.serve(
        await _connect_panel(
            hass,
            hass_ws_client,
            hass_client,
            session_panels,
            entry,
            hass_read_only_user.id,
            hass_read_only_access_token,
            {**HELLO, "managed_profiles": {"version": 1}},
        )
    )
    await drain(hass)
    assert [row["state"] for row in await _send_again(admin, entry)] == ["delivered"]
    await drain(hass)
    assert ((await _row(admin, entry))["state"], len(native.applies)) == ("applied", 1)
