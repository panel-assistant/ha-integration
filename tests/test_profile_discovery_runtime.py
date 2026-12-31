"""Current profile heads reach real discovery flows without static registrations."""

from __future__ import annotations

import asyncio
from ipaddress import ip_address
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml
from homeassistant.config_entries import SOURCE_ZEROCONF
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from zeroconf import ServiceStateChange
from zeroconf.asyncio import AsyncServiceInfo

from custom_components.panel_assistant import discovery
from custom_components.panel_assistant import profile_discovery_runtime as runtime
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import DOMAIN

from .test_migration_targets import (
    APP_HEALTH,
    HEALTH_CHECK,
    _adb_advertised,
    _ignore_card,
    _offers,
)
from .test_migration_targets import adb_open as adb_open


def document(*patterns: str, label: str = "Custom panel") -> dict[str, Any]:
    return {
        "display_name": label,
        "yaml": yaml.safe_dump(
            {"schema": 2, "platform": {"vendor_mdns": list(patterns)}}
        ),
    }


class Network:
    """Replace only zeroconf's network boundary; flows and service decoding are real."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.shared = SimpleNamespace(zeroconf=object(), async_close=AsyncMock())
        self.browsers: list[Any] = []
        self.services: dict[tuple[str, str], AsyncServiceInfo] = {}
        self.lookups: list[tuple[str, str]] = []
        self.gate: asyncio.Event | None = None
        self.fail_registration = False
        self.health = AsyncMock(side_effect=CannotConnectError)

    def browser(self, zc: Any, types: list[str], handlers: list[Any]) -> Any:
        assert zc is self.shared.zeroconf
        if self.fail_registration:
            raise OSError("network unavailable")
        browser = SimpleNamespace(types=types, handler=handlers[0], cancelled=False)

        async def cancel() -> None:
            browser.cancelled = True

        browser.async_cancel = cancel
        self.browsers.append(browser)
        # A newly subscribed type enumerates service records already in shared cache.
        for service_type, name in self.services:
            if service_type in types:
                self.hass.loop.call_soon(
                    browser.handler,
                    zc,
                    service_type,
                    name,
                    ServiceStateChange.Added,
                )
        return browser

    def info(self, service_type: str, name: str) -> Any:
        key = (service_type, name)
        self.lookups.append(key)
        network = self

        class Resolved:
            def load_from_cache(self, zc: Any) -> bool:
                return network.gate is None and key in network.services

            async def async_request(self, zc: Any, timeout: int) -> bool:  # noqa: ASYNC109
                if network.gate is not None:
                    await network.gate.wait()
                return key in network.services

            def __getattr__(self, attr: str) -> Any:
                if key not in network.services:
                    if attr == "ip_addresses_by_version":
                        return lambda version: []
                    raise AttributeError(attr)
                return getattr(network.services[key], attr)

        return Resolved()

    def announce(
        self,
        name: str,
        service_type: str = "_custom._tcp.local.",
        addresses: tuple[str, ...] = ("192.168.1.70",),
    ) -> tuple[str, str]:
        full_name = f"{name}.{service_type}"
        self.services[(service_type, full_name)] = AsyncServiceInfo(
            service_type,
            full_name,
            addresses=[ip_address(address).packed for address in addresses],
            port=80,
            properties={},
            server=f"{name}.local.",
        )
        for browser in self.browsers:
            if not browser.cancelled and service_type in browser.types:
                browser.handler(
                    self.shared.zeroconf,
                    service_type,
                    full_name,
                    ServiceStateChange.Added,
                )
        return service_type, full_name


@pytest.fixture
def network(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> Network:
    """HA discovers through the production config flow, with no panel app answering."""
    hass.set_state(CoreState.running)
    lan = Network(hass)
    monkeypatch.setattr(
        runtime, "async_get_async_instance", AsyncMock(return_value=lan.shared)
    )
    monkeypatch.setattr(
        runtime, "AsyncServiceBrowser", MagicMock(side_effect=lan.browser)
    )
    monkeypatch.setattr(runtime, "AsyncServiceInfo", MagicMock(side_effect=lan.info))
    monkeypatch.setattr(HEALTH_CHECK, lan.health)
    return lan


async def drain(hass: HomeAssistant) -> None:
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize(
    ("pattern", "matching", "other"),
    [
        ("Vendor-*._custom._tcp", "VENDOR-123", "Other-123"),
        ("Vendor-One._custom._tcp", "Vendor-One", "Vendor-One2"),
        ("Vendor-*End._custom._tcp", "Vendor-123End", "Vendor-123End2"),
    ],
)
async def test_new_custom_matchers_reach_vendor_install_flow(
    hass: HomeAssistant,
    network: Network,
    adb_open: Any,
    pattern: str,
    matching: str,
    other: str,
) -> None:
    """A new type/name works immediately, while same-type nonmatches stay out."""
    manager = runtime.ProfileDiscoveryRuntime(hass)
    await manager.async_start([document(pattern)])
    try:
        network.announce(other, addresses=("192.168.1.71",))
        network.announce(matching)
        await drain(hass)
        [card] = _offers(hass)
        assert card["step_id"] == "confirm_migration"
        assert card["context"]["title_placeholders"]["address"] == "192.168.1.70"
        assert card["context"]["unique_id"] == (
            f"mdns:{matching.lower()}._custom._tcp.local."
        )
        assert manager.view()["state"] == "active"
        assert "_custom._tcp.local." in manager.view()["service_types"]
    finally:
        await manager.async_stop()


@pytest.mark.parametrize("same_host", [False, True])
async def test_equal_instances_on_different_service_types_keep_device_identity(
    hass: HomeAssistant,
    network: Network,
    adb_open: Any,
    same_host: bool,
) -> None:
    """DNS-SD scopes instance names by type; shared addresses still deduplicate."""
    docs = [document("Panel-*._custom._tcp", "Panel-*._other._tcp")]
    manager = runtime.ProfileDiscoveryRuntime(hass)
    await manager.async_start(docs)
    expected = {"192.168.1.70"} if same_host else {"192.168.1.70", "192.168.1.71"}
    try:
        network.announce("Panel-123")
        await drain(hass)
        network.announce(
            "Panel-123",
            "_other._tcp.local.",
            ("192.168.1.70" if same_host else "192.168.1.71",),
        )
        await drain(hass)
        assert len(_offers(hass)) == len(expected)
        assert {
            card["context"]["title_placeholders"]["address"] for card in _offers(hass)
        } == expected
        await manager.async_stop()
        manager = runtime.ProfileDiscoveryRuntime(hass)
        await manager.async_start(docs)
        await drain(hass)
        assert len(_offers(hass)) == len(expected)
        assert {
            card["context"]["title_placeholders"]["address"] for card in _offers(hass)
        } == expected
    finally:
        await manager.async_stop()


async def test_ignoring_one_service_identity_keeps_same_named_other_type_visible(
    hass: HomeAssistant,
    network: Network,
    adb_open: Any,
) -> None:
    # Ignore creates a config entry. Set up the domain before installing this
    # isolated rule snapshot, so entry setup cannot replace it with stored rules.
    assert await async_setup_component(hass, DOMAIN, {})
    docs = [document("Panel-*._custom._tcp", "Panel-*._other._tcp")]
    manager = runtime.ProfileDiscoveryRuntime(hass)
    await manager.async_start(docs)
    try:
        network.announce("Panel-123")
        await drain(hass)
        [card] = _offers(hass)
        await _ignore_card(hass, card)
        network.announce("Panel-123")
        network.announce("Panel-123", "_other._tcp.local.", ("192.168.1.71",))
        await drain(hass)
        [other] = _offers(hass)
        assert other["context"]["title_placeholders"]["address"] == "192.168.1.71"
        await manager.async_stop()
        manager = runtime.ProfileDiscoveryRuntime(hass)
        await manager.async_start(docs)
        await drain(hass)
        [restored] = _offers(hass)
        assert restored["flow_id"] == other["flow_id"]
    finally:
        await manager.async_stop()


async def test_same_type_edit_reconsiders_cached_nonmatching_announcement(
    hass: HomeAssistant,
    network: Network,
    adb_open: Any,
) -> None:
    manager = runtime.ProfileDiscoveryRuntime(hass)
    await manager.async_start([document("Before-*._custom._tcp")])
    try:
        key = network.announce("After-123")
        await drain(hass)
        assert not _offers(hass)
        assert key not in network.lookups
        # No new network announcement, browser or Core restart is needed.
        browsers = len(network.browsers)
        await manager.async_reconcile([document("After-*._custom._tcp")])
        await drain(hass)
        assert len(network.browsers) == browsers
        assert key in network.lookups
        [card] = _offers(hass)
        assert card["context"]["unique_id"] == "mdns:after-123._custom._tcp.local."
    finally:
        await manager.async_stop()


async def test_new_service_subscription_enumerates_shared_cached_announcements(
    hass: HomeAssistant,
    network: Network,
    adb_open: Any,
) -> None:
    network.announce("Cached-123")
    manager = runtime.ProfileDiscoveryRuntime(hass)
    await manager.async_start([])
    try:
        assert not _offers(hass)
        await manager.async_reconcile([document("Cached-*._custom._tcp")])
        await drain(hass)
        [card] = _offers(hass)
        assert card["context"]["unique_id"] == "mdns:cached-123._custom._tcp.local."
    finally:
        await manager.async_stop()


async def test_removed_rule_fences_waiting_lookup_and_stale_browser_callbacks(
    hass: HomeAssistant,
    network: Network,
    adb_open: Any,
) -> None:
    manager = runtime.ProfileDiscoveryRuntime(hass)
    await manager.async_start([document("Vendor-*._custom._tcp")])
    network.gate = asyncio.Event()
    key = network.announce("Vendor-123")
    await asyncio.sleep(0)
    old_browser = network.browsers[-1]
    await manager.async_reconcile([])
    try:
        assert old_browser.cancelled
        old_browser.handler(network.shared.zeroconf, *key, ServiceStateChange.Added)
        network.gate.set()
        await drain(hass)
        assert not _offers(hass)
        # A flow queued before the rule was removed also rechecks live matching.
        service = network.services[key]
        info = runtime.info_from_service(service)
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_ZEROCONF}, data=info
        )
        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "invalid_discovery"
    finally:
        await manager.async_stop()


@pytest.mark.parametrize("probe", ["health", "adb"])
async def test_rule_removed_during_vendor_probe_creates_no_new_offer(
    hass: HomeAssistant,
    network: Network,
    adb_open: Any,
    probe: str,
) -> None:
    """Already dispatched HA work rechecks rules before publishing its result."""
    probing = asyncio.Event()
    release = asyncio.Event()

    async def health() -> None:
        probing.set()
        await release.wait()
        raise CannotConnectError

    real_adb = discovery._async_adb_answers

    async def adb(host: str) -> bool:
        probing.set()
        return await real_adb(host)

    if probe == "health":
        network.health.side_effect = health
    else:
        adb_open.gate = release
    manager = runtime.ProfileDiscoveryRuntime(hass)
    await manager.async_start([document("Vendor-*._custom._tcp")])
    try:
        with patch.object(discovery, "_async_adb_answers", side_effect=adb):
            network.announce("Vendor-123")
            await probing.wait()
            await manager.async_reconcile([])
            release.set()
            await drain(hass)
        network.health.assert_awaited_once()
        assert not _offers(hass)
    finally:
        release.set()
        await manager.async_stop()


@pytest.mark.parametrize("probe", ["app_health", "other_cards"])
async def test_rule_removed_during_app_handoff_creates_no_new_offer(
    hass: HomeAssistant,
    network: Network,
    adb_open: Any,
    probe: str,
) -> None:
    """A vendor health success cannot outlive its rule during later verification."""
    probing = asyncio.Event()
    release = asyncio.Event()
    adb_open.open.add("192.168.1.71")
    await _adb_advertised(hass, "192.168.1.71")
    [existing] = _offers(hass)
    blocked_call = 2 if probe == "app_health" else 3

    async def health() -> Any:
        if network.health.await_count == blocked_call:
            probing.set()
            await release.wait()
        return APP_HEALTH

    network.health.side_effect = health
    manager = runtime.ProfileDiscoveryRuntime(hass)
    await manager.async_start([document("Vendor-*._custom._tcp")])
    try:
        network.announce("Vendor-123")
        await probing.wait()
        await manager.async_reconcile([])
        release.set()
        await drain(hass)
        assert network.health.await_count == blocked_call
        [remaining] = _offers(hass)
        assert remaining["flow_id"] == existing["flow_id"]
    finally:
        release.set()
        await manager.async_stop()


async def test_overlapping_custom_and_static_announcements_keep_one_card(
    hass: HomeAssistant,
    network: Network,
    adb_open: Any,
) -> None:
    manager = runtime.ProfileDiscoveryRuntime(hass)
    docs = [document("ShellyWallDisplay-*._shelly._tcp")] * 2
    await manager.async_start(docs)
    try:
        network.announce("ShellyWallDisplay-ABC", "_shelly._tcp.local.")
        network.announce("ShellyWallDisplay-ABC", "_shelly._tcp.local.")
        await drain(hass)
        [card] = _offers(hass)
        assert card["context"]["unique_id"] == "mdns:shellywalldisplay-abc"
        assert len([b for b in network.browsers if not b.cancelled]) == 1
        assert network.browsers[-1].types.count("_shelly._tcp.local.") == 1
        service = network.services[
            ("_shelly._tcp.local.", "ShellyWallDisplay-ABC._shelly._tcp.local.")
        ]
        await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_ZEROCONF},
            data=runtime.info_from_service(service),
        )
        assert len(_offers(hass)) == 1
    finally:
        await manager.async_stop()


@pytest.mark.parametrize("configured", [False, True])
async def test_custom_discovery_preserves_configured_and_ignored_address_admission(
    hass: HomeAssistant,
    network: Network,
    adb_open: Any,
    configured: bool,
) -> None:
    if configured:
        MockConfigEntry(domain=DOMAIN, data={"address": "192.168.1.70"}).add_to_hass(
            hass
        )
    else:
        MockConfigEntry(
            domain=DOMAIN,
            source="ignore",
            unique_id="mdns:vendor-123",
            data={"ignored_address": "192.168.1.70"},
        ).add_to_hass(hass)
    manager = runtime.ProfileDiscoveryRuntime(hass)
    await manager.async_start([document("Vendor-*._custom._tcp")])
    try:
        network.announce("Vendor-123", addresses=("fd00::70", "192.168.1.70"))
        await drain(hass)
        network.health.assert_awaited()
        assert not _offers(hass)
    finally:
        await manager.async_stop()


async def test_ipv6_only_custom_announcement_is_offered_with_bracketed_address(
    hass: HomeAssistant,
    network: Network,
    adb_open: Any,
) -> None:
    manager = runtime.ProfileDiscoveryRuntime(hass)
    await manager.async_start([document("Vendor-*._custom._tcp")])
    try:
        network.announce("Vendor-123", addresses=("fd00::70",))
        await drain(hass)
        [card] = _offers(hass)
        assert card["context"]["title_placeholders"]["address"] == "[fd00::70]"
    finally:
        await manager.async_stop()


async def test_subscription_failure_visible_and_retried_without_library_edit(
    hass: HomeAssistant,
    network: Network,
    monkeypatch: pytest.MonkeyPatch,
    adb_open: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:

    network.fail_registration = True
    monkeypatch.setattr(runtime, "_RETRY_SECONDS", 0.01)
    manager = runtime.ProfileDiscoveryRuntime(hass)
    await manager.async_start([document("Vendor-*._custom._tcp")])
    try:
        assert manager.view()["state"] == "failed"
        [error] = manager.view()["errors"]
        assert "tries again" in error
        assert "network unavailable" not in error
        assert "network unavailable" in caplog.text
        network.fail_registration = False
        network.announce("Vendor-123")
        # This timer is our only retry boundary, not a maintained HA interval.
        await asyncio.sleep(0.03)
        await drain(hass)
        assert manager.view()["state"] == "active"
        assert len(_offers(hass)) == 1
    finally:
        await manager.async_stop()


async def test_invalid_rules_do_not_match_and_remain_visible(
    hass: HomeAssistant,
    network: Network,
    adb_open: Any,
) -> None:
    manager = runtime.ProfileDiscoveryRuntime(hass)
    await manager.async_start([document("Vendor-?._custom._tcp")])
    try:
        network.announce("Vendor-X")
        await drain(hass)
        assert not _offers(hass)
        assert manager.view()["state"] == "failed"
        assert manager.view()["errors"]
        assert "_custom._tcp.local." not in manager.view()["service_types"]
    finally:
        await manager.async_stop()


async def test_stop_cancels_own_work_and_restart_restores_rules_only(
    hass: HomeAssistant,
    network: Network,
    adb_open: Any,
) -> None:
    docs = [document("Vendor-*._custom._tcp")]
    manager = runtime.ProfileDiscoveryRuntime(hass)
    await manager.async_start(docs)
    network.gate = asyncio.Event()
    key = network.announce("Vendor-123")
    await asyncio.sleep(0)
    old_browser = network.browsers[-1]
    await manager.async_stop()
    assert old_browser.cancelled
    assert manager.view()["state"] == "stopped"
    network.shared.async_close.assert_not_called()
    old_browser.handler(network.shared.zeroconf, *key, ServiceStateChange.Added)
    network.gate.set()
    await drain(hass)
    assert not _offers(hass)
    network.gate = None
    restored = runtime.ProfileDiscoveryRuntime(hass)
    await restored.async_start(docs)
    try:
        await drain(hass)
        assert len(_offers(hass)) == 1
    finally:
        await restored.async_stop()


async def test_integration_dependency_initializes_shared_zeroconf_owner(
    hass: HomeAssistant,
    mock_async_zeroconf: Any,
) -> None:
    """The real setup/get-instance API works even without default_config."""
    browser = SimpleNamespace(async_cancel=AsyncMock())
    with patch.object(runtime, "AsyncServiceBrowser", return_value=browser) as create:
        assert await async_setup_component(hass, DOMAIN, {})
        assert {"zeroconf", "network"} <= hass.config.components
        manager = hass.data[DOMAIN].get(runtime.DATA_PROFILE_DISCOVERY)
        if manager is None:
            manager = runtime.ProfileDiscoveryRuntime(hass)
            await manager.async_start([])
        try:
            assert manager.view()["state"] == "active"
            assert create.call_args.args[0] is mock_async_zeroconf.zeroconf
            assert "_shelly._tcp.local." in manager.view()["service_types"]
        finally:
            await manager.async_stop()
        mock_async_zeroconf.async_close.assert_not_called()
        mock_async_zeroconf.ha_async_close.assert_not_called()


async def test_slow_older_snapshot_cannot_restore_a_newly_removed_rule(
    hass: HomeAssistant,
    network: Network,
    adb_open: Any,
) -> None:
    """Executor completion order never reverses committed profile edits."""
    docs = [document("Vendor-*._custom._tcp")]
    manager = runtime.ProfileDiscoveryRuntime(hass)
    await manager.async_start(docs)
    parsing = asyncio.Event()
    release = asyncio.Event()
    real_executor = hass.async_add_executor_job

    async def execute(target: Any, *args: Any) -> Any:
        if target is runtime._document_rules and args[0] is docs:
            parsing.set()
            await release.wait()
        return await real_executor(target, *args)

    try:
        with patch.object(hass, "async_add_executor_job", side_effect=execute):
            old = asyncio.create_task(manager.async_reconcile(docs))
            await parsing.wait()
            await manager.async_reconcile([])
            release.set()
            await old
        network.announce("Vendor-123")
        await drain(hass)
        assert not _offers(hass)
        assert "_custom._tcp.local." not in manager.view()["service_types"]
        assert network.browsers[-1].types == ["_shelly._tcp.local."]
    finally:
        release.set()
        await manager.async_stop()
