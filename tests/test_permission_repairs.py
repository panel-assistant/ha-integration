"""Missing supported grants stay actionable without interrupting the dashboard."""

import asyncio
import contextlib
import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.translation import async_get_translations
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import release as release_module
from custom_components.panel_assistant import update_staging
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.client import (
    HaPaneldClient,
    PanelHealth,
    PanelInstallStatus,
    StagedApk,
    normalize_address,
)
from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    InvalidResponseError,
)
from custom_components.panel_assistant.const import CONF_DEVICE_SETUP, DOMAIN
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.feed_coordinator import StableReleaseCoordinator
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.release import ReleaseArtifact
from custom_components.panel_assistant.repairs_failure import (
    async_clear_update_failure_if_installed,
)
from custom_components.panel_assistant.repairs_permission import (
    async_reconcile_permission_issue,
    async_reconcile_permission_issue_for_voice,
)
from custom_components.panel_assistant.status import parse_status_response
from custom_components.panel_assistant.update import HaPaneldUpdateEntity
from custom_components.panel_assistant.update_coordinator import PanelUpdateCoordinator
from tests.test_repair_links import assert_repair_links

from .config_flow_helpers import DESCRIPTOR
from .patch_bindings import patch_everywhere
from .test_lan_staged_update import _backup
from .test_management import HEALTH_LINE, MANAGED
from .test_transport import HEALTH as NATIVE_HEALTH
from .test_transport import HELLO, WsClientFactory, _receive
from .test_voice import _configuration, _connect

pytest_plugins = ["tests.test_voice"]

HELD = {
    "notifications": "held",
    "write_settings": "held",
    "overlay": "held",
    "accessibility": "held",
    "microphone": "not_required",
    "camera": "held",
}
HEALTH = PanelHealth(
    version="0.9.9",
    panel_id="alpha",
    build="100",
    config_hash="abcd1234",
    discovery_id="a" * 64,
    package=PACKAGE_ID,
    protocol=(5, 5),
)


def _status(permissions: Any) -> Any:
    document = {"warnings": [], "capabilities": []}
    if permissions is not None:
        document["permissions"] = permissions
    return parse_status_response(json.dumps(document))


def _panel(
    hass: HomeAssistant,
) -> tuple[MockConfigEntry, HaPaneldDataUpdateCoordinator]:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Kitchen display",
        unique_id=HEALTH.discovery_id,
        data={CONF_ADDRESS: "panel.local"},
    )
    entry.add_to_hass(hass)
    client = HaPaneldClient(object(), normalize_address("panel.local"))
    coordinator = HaPaneldDataUpdateCoordinator(hass, client, entry.entry_id)
    entry.runtime_data = SimpleNamespace(coordinator=coordinator)
    return entry, coordinator


def _issue(hass: HomeAssistant, entry: MockConfigEntry) -> Any:
    return ir.async_get(hass).async_get_issue(
        DOMAIN, f"panel_permissions_{entry.entry_id}"
    )


@pytest.mark.parametrize("permissions", [HELD, {"camera": "missing"}, {}])
def test_status_retains_only_actual_permission_observations(permissions: Any) -> None:
    assert _status(permissions).as_dict().get("permissions") == permissions


@pytest.mark.parametrize(
    "permissions",
    [
        None,
        {**HELD, "camera": "unreadable"},
        {"camera": "held"},
    ],
)
async def test_unknown_permissions_do_not_invent_a_missing_grant(
    hass: HomeAssistant,
    permissions: Any,
) -> None:
    entry, coordinator = _panel(hass)
    with (
        patch.object(
            coordinator.client, "async_get_health", AsyncMock(return_value=HEALTH)
        ),
        patch.object(
            coordinator.client,
            "async_get_status",
            AsyncMock(return_value=_status(permissions)),
        ),
    ):
        await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert _issue(hass, entry) is None


@pytest.mark.parametrize(
    "permissions",
    [
        [],
        "held",
        {"camera": True},
        {"camera": "granted"},
        {**HELD, "camera": None},
    ],
)
def test_malformed_permission_observations_are_refused(permissions: Any) -> None:
    with pytest.raises(InvalidResponseError):
        _status(permissions)


@pytest.mark.parametrize("grant", sorted(HELD))
async def test_each_missing_supported_grant_creates_one_persistent_warning(
    hass: HomeAssistant,
    grant: str,
) -> None:
    entry, coordinator = _panel(hass)
    with (
        patch.object(
            coordinator.client, "async_get_health", AsyncMock(return_value=HEALTH)
        ),
        patch.object(
            coordinator.client,
            "async_get_status",
            AsyncMock(return_value=_status({grant: "missing"})),
        ),
    ):
        await coordinator.async_refresh()
        await coordinator.async_refresh()
    issue = _issue(hass, entry)
    assert issue is not None
    assert issue.is_persistent and issue.severity is ir.IssueSeverity.WARNING
    assert sum(domain == DOMAIN for domain, issue_id in ir.async_get(hass).issues) == 1


async def test_missing_grants_from_another_panel_create_no_warning(
    hass: HomeAssistant,
) -> None:
    entry, coordinator = _panel(hass)
    with (
        patch.object(
            coordinator.client,
            "async_get_health",
            AsyncMock(return_value=replace(HEALTH, discovery_id="b" * 64)),
        ),
        patch.object(
            coordinator.client,
            "async_get_status",
            AsyncMock(return_value=_status({"camera": "missing"})),
        ),
    ):
        await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert _issue(hass, entry) is None


@pytest.mark.parametrize(
    "next_read",
    [
        None,
        {},
        {"camera": "held"},
        {**HELD, "camera": "unreadable"},
        "malformed",
        "unavailable",
        "wrong-panel",
    ],
)
async def test_a_new_running_build_cannot_clear_unresolved_grants(
    hass: HomeAssistant,
    next_read: Any,
) -> None:
    entry, coordinator = _panel(hass)
    health = AsyncMock(return_value=HEALTH)
    status = AsyncMock(return_value=_status({**HELD, "camera": "missing"}))
    with (
        patch.object(coordinator.client, "async_get_health", health),
        patch.object(
            coordinator.client,
            "async_get_status",
            status,
        ),
    ):
        await coordinator.async_refresh()
        issue = _issue(hass, entry)
        assert issue is not None
        assert issue.severity is ir.IssueSeverity.WARNING
        assert issue.is_persistent and issue.is_fixable
        assert_repair_links(issue)
        assert {
            "panel": "Kitchen display"
        }.items() <= issue.translation_placeholders.items()
        assert issue.data == {"entry_id": entry.entry_id}
        health.return_value = replace(
            HEALTH, version="0.9.10", build="101", version_code=101
        )
        if next_read == "wrong-panel":
            health.return_value = replace(health.return_value, discovery_id="b" * 64)
            status.return_value = _status(HELD)
        elif next_read == "malformed":
            status.side_effect = InvalidResponseError
        elif next_read == "unavailable":
            status.side_effect = CannotConnectError
        else:
            status.return_value = _status(next_read)
        await coordinator.async_refresh()
        await async_clear_update_failure_if_installed(
            hass,
            entry.entry_id,
            "0.9.10",
            101,
            verified_success=True,
        )
        assert _issue(hass, entry) is not None
        # A newly loaded coordinator must retain the persistent warning too.
        reloaded = HaPaneldDataUpdateCoordinator(
            hass, coordinator.client, entry.entry_id
        )
        await reloaded.async_refresh()
        assert _issue(hass, entry) is not None
        health.return_value = replace(
            HEALTH, version="0.9.10", build="101", version_code=101
        )
        status.side_effect = None
        status.return_value = _status(HELD)
        await reloaded.async_refresh()
        assert reloaded.last_update_success
        assert reloaded.data.health.version == "0.9.10"
        assert _issue(hass, entry) is None


@pytest.mark.parametrize("change", ["address", "identity", "removed"])
async def test_status_from_a_retired_entry_cannot_resolve_or_recreate_a_warning(
    hass: HomeAssistant,
    change: str,
) -> None:
    entry, coordinator = _panel(hass)
    status = AsyncMock(return_value=_status({**HELD, "camera": "missing"}))
    with (
        patch.object(
            coordinator.client, "async_get_health", AsyncMock(return_value=HEALTH)
        ),
        patch.object(
            coordinator.client,
            "async_get_status",
            status,
        ),
    ):
        await coordinator.async_refresh()
        assert _issue(hass, entry) is not None

        async def retired_status(**kwargs: Any) -> Any:
            if change == "removed":
                assert await hass.config_entries.async_remove(entry.entry_id)
                return _status({**HELD, "camera": "missing"})
            if change == "address":
                hass.config_entries.async_update_entry(
                    entry, data={CONF_ADDRESS: "new-panel.local"}
                )
            else:
                hass.config_entries.async_update_entry(entry, unique_id="b" * 64)
            return _status(HELD)

        status.side_effect = retired_status
        await coordinator.async_refresh()
        assert not coordinator.last_update_success
        assert (_issue(hass, entry) is None) is (change == "removed")


@pytest.mark.parametrize("change", ["identity", "address"])
async def test_entry_retired_during_health_read_retains_permission_warning(
    hass: HomeAssistant,
    change: str,
) -> None:
    entry, coordinator = _panel(hass)
    status = AsyncMock(return_value=_status({**HELD, "camera": "missing"}))
    with (
        patch.object(
            coordinator.client, "async_get_health", AsyncMock(return_value=HEALTH)
        ),
        patch.object(
            coordinator.client,
            "async_get_status",
            status,
        ),
    ):
        await coordinator.async_refresh()
        assert _issue(hass, entry) is not None
        ir.async_create_issue(
            hass,
            DOMAIN,
            panel_failure_issue_id(f"update:{entry.entry_id}"),
            is_fixable=True,
            severity=ir.IssueSeverity.ERROR,
            translation_key="installer_failure_update",
            data={"entry_id": entry.entry_id},
        )

        async def retired_health() -> Any:
            if change == "identity":
                hass.config_entries.async_update_entry(entry, unique_id="b" * 64)
            else:
                hass.config_entries.async_update_entry(
                    entry, data={CONF_ADDRESS: "new-panel.local"}
                )
                coordinator.client.address = normalize_address("new-panel.local")
            return HEALTH

        status.return_value = _status(HELD)
        with patch.object(
            coordinator.client,
            "async_get_health",
            AsyncMock(side_effect=retired_health),
        ):
            await coordinator.async_refresh()
        assert _issue(hass, entry) is not None
        assert not coordinator.last_update_success


async def test_successful_panel_update_keeps_its_dashboard_and_permission_warning(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry, coordinator = _panel(hass)
    health = AsyncMock(return_value=HEALTH)
    document = {
        "warnings": [],
        "capabilities": [],
        "install_capability": "api",
        "permissions": {**HELD, "camera": "missing"},
        "home_ui": {"state": "ready", "reason": "dashboard", "evidence": "foreground"},
    }
    artifact = ReleaseArtifact(
        "v0.9.10",
        "0.9.10",
        "app.apk",
        "https://github.com/app.apk",
        "a" * 64,
        descriptor=replace(
            DESCRIPTOR,
            release_tag="v0.9.10",
            version_name="0.9.10",
            version_code=101,
            apk_name="app.apk",
            apk_size=len(b"apk"),
        ),
        protocol_min=5,
        protocol_max=5,
    )
    release = StableReleaseCoordinator(hass)
    release._candidates[artifact.tag, PACKAGE_ID] = artifact
    # The authenticated PA offer owns admission; the release is staged as is.
    monkeypatch.setattr(
        update_staging, "async_download_build", AsyncMock(return_value=b"apk")
    )
    staged = StagedApk(
        token="tok-1",
        package=PACKAGE_ID,
        version="0.9.10",
        signer=release_module._RELEASE_SIGNER_CERTIFICATE_SHA256,
    )

    async def installed(token: str) -> None:
        assert token == "tok-1"
        health.return_value = replace(
            HEALTH, version="0.9.10", build="101", version_code=101
        )

    with (
        patch.object(coordinator.client, "async_get_health", health),
        patch.object(
            coordinator.client, "async_backup_panel", AsyncMock(return_value=_backup())
        ),
        patch.object(
            coordinator.client,
            "async_get_status",
            AsyncMock(
                side_effect=lambda **kwargs: parse_status_response(json.dumps(document))
            ),
        ),
        patch.object(
            coordinator.client, "async_stage_apk", AsyncMock(return_value=staged)
        ),
        patch.object(
            coordinator.client, "async_commit_apk", AsyncMock(side_effect=installed)
        ),
        patch.object(
            coordinator.client,
            "async_get_panel_install_status",
            AsyncMock(
                return_value=PanelInstallStatus(running=False, component="ha-paneld")
            ),
        ),
    ):
        await coordinator.async_refresh()
        assert _issue(hass, entry) is not None
        updates = PanelUpdateCoordinator(hass, coordinator.client)
        await updates.async_refresh()
        entity = HaPaneldUpdateEntity(
            entry.entry_id, coordinator, updates, release=release
        )
        entity.hass = hass
        entity.async_write_ha_state = MagicMock()
        # Poll the real coordinator immediately so the test exercises the
        # accepted observation rather than waiting on its scheduler cooldown.
        monkeypatch.setattr(
            coordinator, "async_request_refresh", coordinator.async_refresh
        )
        await entity.async_install(None, backup=False)
        assert entity.installed_version == "0.9.10"
        assert not entity.in_progress
        assert coordinator.available
        assert coordinator.data.status.home_ui["state"] == "ready"
        assert _issue(hass, entry) is not None
        assert (
            entity.extra_state_attributes["update_route"] == "staged_by_home_assistant"
        )
        await updates.async_shutdown()


@pytest.mark.parametrize(
    "next_read",
    [
        HELD,
        {**HELD, "camera": "missing"},
        None,
        "wrong-panel",
        "retired-address",
        "removed",
        "shutdown",
    ],
)
async def test_one_page_repair_requires_a_fresh_accepted_permission_read(
    hass: HomeAssistant,
    hass_client: Any,
    next_read: Any,
) -> None:
    assert await async_setup_component(hass, "repairs", {})
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()
    entry, coordinator = _panel(hass)
    health = AsyncMock(return_value=HEALTH)
    status = AsyncMock(return_value=_status({**HELD, "camera": "missing"}))
    with (
        patch.object(coordinator.client, "async_get_health", health),
        patch.object(
            coordinator.client,
            "async_get_status",
            status,
        ),
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_get_adb_credential",
            AsyncMock(side_effect=AssertionError("manual Repair offered an ADB key")),
        ) as get_credential,
    ):
        await coordinator.async_refresh()
        assert _issue(hass, entry) is not None
        admin = await hass_client()
        response = await admin.post(
            "/api/repairs/issues/fix",
            json={
                "handler": DOMAIN,
                "issue_id": f"panel_permissions_{entry.entry_id}",
            },
        )
        assert response.status == 200
        flow = await response.json()
        # The Repair opens on its menu; its own check comes first.
        assert flow["menu_options"] == [
            "commission_permissions",
            "send_report",
            "support_report",
        ]
        response = await admin.post(
            f"/api/repairs/issues/fix/{flow['flow_id']}",
            json={"next_step_id": "commission_permissions"},
        )
        flow = await response.json()
        assert flow["type"] == "form"
        assert flow["step_id"] == "commission_permissions"
        assert flow["data_schema"] == []
        assert flow["description_placeholders"] == {"panel": "Kitchen display"}
        if next_read == "wrong-panel":
            health.return_value = replace(HEALTH, discovery_id="b" * 64)
            status.return_value = _status(HELD)
        elif next_read in ("retired-address", "removed"):

            async def retired_status(**kwargs: Any) -> Any:
                if next_read == "removed":
                    assert await hass.config_entries.async_remove(entry.entry_id)
                else:
                    hass.config_entries.async_update_entry(
                        entry, data={CONF_ADDRESS: "new-panel.local"}
                    )
                return _status(HELD)

            status.side_effect = retired_status
        elif next_read == "shutdown":
            coordinator.data = replace(coordinator.data, status=_status(HELD))
            await coordinator.async_shutdown()
        else:
            status.return_value = _status(next_read)
        response = await admin.post(
            f"/api/repairs/issues/fix/{flow['flow_id']}", json={}
        )
        result = await response.json()
        assert response.status == 200
        assert result["type"] == (
            "create_entry"
            if next_read == HELD
            else "abort"
            if next_read == "removed"
            else "form"
        )
        assert (_issue(hass, entry) is None) is (
            next_read == HELD or next_read == "removed"
        )
        if next_read != HELD and next_read != "removed":
            assert result["step_id"] == "commission_permissions"
            assert result["errors"]["base"]
        get_credential.assert_not_awaited()


@pytest.mark.parametrize(
    "language", ["en", "de", "es", "fr", "it", "nl", "pl", "uk", "zh-Hans"]
)
async def test_permission_repair_has_actionable_translated_guidance(
    hass: HomeAssistant,
    language: str,
) -> None:
    strings = await async_get_translations(hass, language, "issues", {DOMAIN})
    prefix = f"component.{DOMAIN}.issues.panel_permissions"
    assert "{panel}" in strings.get(f"{prefix}.title", "")
    description = strings[f"{prefix}.fix_flow.step.commission_permissions.description"]
    assert "{panel}" in description
    assert strings[f"{prefix}.fix_flow.error.permissions_missing"]
    assert strings[f"{prefix}.fix_flow.error.permissions_unreadable"]


@pytest.mark.parametrize(
    ("camera_state", "voice_enabled", "missing"),
    [
        ("permission_needed", False, "camera"),
        ("idle", False, "microphone"),
        ("disabled", True, "microphone"),
    ],
)
async def test_media_permission_repair_follows_feature_off_on_off(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    camera_state: str,
    voice_enabled: bool,
    missing: str,
) -> None:
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    coordinator = entry.runtime_data.coordinator
    document = {
        "warnings": [],
        "capabilities": [],
        "permissions": {**HELD, missing: "missing"},
        "camera": {"state": "disabled"},
    }
    with (
        patch.object(
            coordinator.client,
            "async_get_health",
            AsyncMock(return_value=NATIVE_HEALTH),
        ),
        patch.object(
            coordinator.client,
            "async_get_status",
            AsyncMock(
                side_effect=lambda **kwargs: parse_status_response(json.dumps(document))
            ),
        ),
    ):
        assert (await panel.configure(enabled=False))["success"]
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert _issue(hass, entry) is None
        document["camera"] = {"state": camera_state}
        assert (await panel.configure(enabled=voice_enabled))["success"]
        await coordinator.async_refresh()
        assert _issue(hass, entry) is not None
        document["camera"] = {"state": "disabled"}
        assert (await panel.configure(enabled=False))["success"]
        await coordinator.async_refresh()
        assert _issue(hass, entry) is None
        # Filtering for Repairs must not rewrite the raw Android observations.
        assert coordinator.data.status.permissions[missing] == "missing"


@pytest.mark.parametrize(
    "grant", ["notifications", "write_settings", "overlay", "accessibility"]
)
async def test_media_off_keeps_other_missing_grant_repairs(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    grant: str,
) -> None:
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    assert (await panel.configure(enabled=False))["success"]
    coordinator = entry.runtime_data.coordinator
    document = {
        "warnings": [],
        "capabilities": [],
        "camera": {"state": "disabled"},
        "permissions": {
            **HELD,
            grant: "missing",
            "camera": "missing",
            "microphone": "missing",
        },
    }
    with (
        patch.object(
            coordinator.client,
            "async_get_health",
            AsyncMock(return_value=NATIVE_HEALTH),
        ),
        patch.object(
            coordinator.client,
            "async_get_status",
            AsyncMock(return_value=parse_status_response(json.dumps(document))),
        ),
    ):
        await coordinator.async_refresh()
    assert _issue(hass, entry) is not None


async def test_unknown_voice_retains_microphone_repair_after_disconnection(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> None:
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    coordinator = entry.runtime_data.coordinator
    document = {
        "warnings": [],
        "capabilities": [],
        "camera": {"state": "disabled"},
        "permissions": {**HELD, "microphone": "missing"},
    }
    with (
        patch.object(
            coordinator.client,
            "async_get_health",
            AsyncMock(return_value=NATIVE_HEALTH),
        ),
        patch.object(
            coordinator.client,
            "async_get_status",
            AsyncMock(return_value=parse_status_response(json.dumps(document))),
        ),
    ):
        # A hello without a voice configuration proves no enabled setting.
        await coordinator.async_refresh()
        assert _issue(hass, entry) is not None
        assert (await panel.configure(enabled=False))["success"]
        await coordinator.async_refresh()
        assert _issue(hass, entry) is None
        await panel.client.close()
        await hass.async_block_till_done()
        await coordinator.async_refresh()
        assert _issue(hass, entry) is not None


async def test_manual_permission_repair_completes_when_media_is_turned_off(
    hass: HomeAssistant,
    hass_client: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> None:
    assert await async_setup_component(hass, "repairs", {})
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    assert (await panel.configure(enabled=True))["success"]
    coordinator = entry.runtime_data.coordinator
    document = {
        "warnings": [],
        "capabilities": [],
        "camera": {"state": "permission_needed"},
        "permissions": {**HELD, "camera": "missing", "microphone": "missing"},
    }
    with (
        patch.object(
            coordinator.client,
            "async_get_health",
            AsyncMock(return_value=NATIVE_HEALTH),
        ),
        patch.object(
            coordinator.client,
            "async_get_status",
            AsyncMock(
                side_effect=lambda **kwargs: parse_status_response(json.dumps(document))
            ),
        ),
    ):
        await coordinator.async_refresh()
        assert _issue(hass, entry) is not None
        admin = await hass_client()
        response = await admin.post(
            "/api/repairs/issues/fix",
            json={
                "handler": DOMAIN,
                "issue_id": f"panel_permissions_{entry.entry_id}",
            },
        )
        assert response.status == 200
        flow = await response.json()
        # The Repair opens on its menu; its own check comes first.
        assert flow["menu_options"] == [
            "commission_permissions",
            "send_report",
            "support_report",
        ]
        response = await admin.post(
            f"/api/repairs/issues/fix/{flow['flow_id']}",
            json={"next_step_id": "commission_permissions"},
        )
        flow = await response.json()
        response = await admin.post(
            f"/api/repairs/issues/fix/{flow['flow_id']}", json={}
        )
        result = await response.json()
        assert result["type"] == "form"
        assert result["errors"] == {"base": "permissions_missing"}
        document["camera"] = {"state": "disabled"}
        assert (await panel.configure(enabled=False))["success"]
        response = await admin.post(
            f"/api/repairs/issues/fix/{flow['flow_id']}", json={}
        )
        assert response.status == 200
        result = await response.json()
        assert result["type"] == "create_entry"
        assert _issue(hass, entry) is None


# Two Amazon Fire TV devices, 13 December 2026: no camera, a microphone Android
# lists but no profile proves, and no microphone grant.
FIRE_TV_STATUS = json.dumps(
    {
        "warnings": [],
        "capabilities": [],
        "camera": {"state": "absent", "outcome": "camera-unavailable"},
        "permissions": {
            **HELD,
            "notifications": "not_required",
            "camera": "not_required",
            "microphone": "missing",
        },
    }
)


async def test_voice_configuration_settles_the_microphone_at_once(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> None:
    """The voice setting decides the microphone the moment it arrives.

    The camera's state comes with the permissions it decides; the voice
    setting comes separately, after the session's first snapshot. Waiting for
    the next poll left a panel with voice off showing the Repair meanwhile.
    """
    coordinator = entry.runtime_data.coordinator
    # Its address answers too, so nothing but the poll reads it again.
    with patch.multiple(
        HaPaneldClient,
        async_get_health=AsyncMock(return_value=NATIVE_HEALTH),
        async_get_status=AsyncMock(return_value=parse_status_response(FIRE_TV_STATUS)),
    ):
        ws = await hass_ws_client(hass, hass_read_only_access_token)
        await ws.send_json_auto_id(
            {**HELLO, "capabilities": [*MANAGED, "voice", "local_adb"]}
        )
        hello = await _receive(ws)
        assert hello["success"], hello
        token = hello["result"]["session"]

        async def answer_snapshot(message: dict[str, Any], status: str | None) -> bool:
            """Answer a snapshot request; with no status, the panel never reads it."""
            event = message.get("event") or {}
            if event.get("kind") != "manage" or event.get("op") != "snapshot":
                return False
            answer = {
                "type": "panel_assistant/command_result",
                "session": token,
                "command_id": event["command_id"],
                "outcome": "applied",
                "result": {"health": HEALTH_LINE, "status": status},
            }
            if status is None:
                answer = {**answer, "outcome": "superseded"}
                del answer["result"]
            await ws.send_json_auto_id(answer)
            return True

        async def refresh(status: str | None = FIRE_TV_STATUS) -> None:
            refreshing = hass.async_create_task(coordinator.async_refresh())
            while not refreshing.done():
                with contextlib.suppress(TimeoutError):
                    await answer_snapshot(await _receive(ws, 0.05), status)
            await refreshing
            assert coordinator.last_update_success

        async def configure(enabled: bool) -> None:
            request = _configuration(
                token,
                enabled=enabled,
                microphone={"presence": "unproven", "check": "not_run"},
            )
            await ws.send_json_auto_id(request)
            while (reply := await _receive(ws)).get("id") != request["id"]:
                await answer_snapshot(reply, FIRE_TV_STATUS)
            assert reply["success"], reply

        # Before the panel reports voice, nothing proves the microphone unused.
        await refresh()
        assert _issue(hass, entry) is not None
        await configure(False)
        assert _issue(hass, entry) is None
        await refresh()
        assert _issue(hass, entry) is None
        # Voice on: the missing grant is real, and never hidden.
        await configure(True)
        assert _issue(hass, entry) is not None
        await refresh()
        assert _issue(hass, entry) is not None

        # A newer reading with the grant held is accepted while the panel's
        # recovery check still holds its publication; turning voice off and on
        # again meanwhile must judge that reading, not the older one still
        # published.
        held = json.dumps(
            {
                **json.loads(FIRE_TV_STATUS),
                "permissions": {**HELD, "camera": "not_required", "microphone": "held"},
            }
        )
        probing = asyncio.Event()
        accepted = asyncio.Event()
        read_session = coordinator._async_read_session

        async def read_and_signal(session: Any) -> Any:
            snapshot = await read_session(session)
            accepted.set()
            return snapshot

        keep_recovery = coordinator._async_keep_recovery

        async def held_recovery(health: Any) -> None:
            await probing.wait()
            await keep_recovery(health)

        with (
            patch.object(coordinator, "_async_read_session", read_and_signal),
            patch.object(coordinator, "_async_keep_recovery", held_recovery),
        ):
            refreshing = hass.async_create_task(coordinator.async_refresh())
            try:
                while not await answer_snapshot(await _receive(ws), held):
                    pass
                await asyncio.wait_for(accepted.wait(), 5)
                assert _issue(hass, entry) is None
                assert coordinator.data.status.permissions["microphone"] == "missing"
                await configure(False)
                await configure(True)
                assert _issue(hass, entry) is None
            finally:
                probing.set()
                await refreshing
        assert coordinator.data.status.permissions["microphone"] == "held"
        assert _issue(hass, entry) is None

        # The owner ignores a real missing grant. On this rooted panel the next
        # snapshot is accepted from the address alone, without a status, and
        # the refresh then waits for the panel's ADB recovery: turning voice
        # off and on meanwhile has no reading to judge, and the Repair stays
        # exactly as the owner left it.
        await refresh()
        issue_id = f"panel_permissions_{entry.entry_id}"
        ir.async_ignore_issue(hass, DOMAIN, issue_id, True)
        hass.config_entries.async_update_entry(
            entry,
            data={
                **entry.data,
                CONF_DEVICE_SETUP: {"root": True, "did": entry.unique_id},
            },
        )
        with patch.object(
            coordinator.client,
            "async_get_health",
            AsyncMock(return_value=replace(NATIVE_HEALTH, setup_complete=True)),
        ):
            refreshing = hass.async_create_task(coordinator.async_refresh())
            ready: dict[str, Any] = {}
            try:
                while not await answer_snapshot(await _receive(ws), None):
                    pass
                while (ready := (await _receive(ws)).get("event") or {}).get(
                    "op"
                ) != "adb.ready":
                    pass
                assert not refreshing.done()
                assert coordinator.data.status.permissions["microphone"] == "missing"
                for enabled in (False, True):
                    await configure(enabled)
                    issue = _issue(hass, entry)
                    assert issue is not None
                    assert issue.dismissed_version is not None
            finally:
                if ready.get("op") == "adb.ready":
                    await ws.send_json_auto_id(
                        {
                            "type": "panel_assistant/command_result",
                            "session": token,
                            "command_id": ready["command_id"],
                            "outcome": "applied",
                            "result": {
                                "ready": True,
                                "managed": True,
                                "recovery_hold": False,
                            },
                        }
                    )
                else:
                    refreshing.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await refreshing
        assert coordinator.data.status is None
        assert _issue(hass, entry).dismissed_version is not None


async def test_voice_judges_no_reading_from_another_coordinator_or_identity(
    hass: HomeAssistant,
) -> None:
    """A reload or a reinstall under the same entry leaves nothing to judge."""
    entry, coordinator = _panel(hass)
    status = parse_status_response(FIRE_TV_STATUS)
    # Only an unknown voice setting keeps the microphone required.
    async_reconcile_permission_issue(hass, entry, status, coordinator)
    assert _issue(hass, entry) is not None
    voice_off = SimpleNamespace(
        did=entry.unique_id, voice=SimpleNamespace(enabled=False)
    )
    with patch(
        "custom_components.panel_assistant.repairs_permission.async_get_sessions",
        return_value={entry.entry_id: voice_off},
    ):
        entry.runtime_data = SimpleNamespace(coordinator=object())
        async_reconcile_permission_issue_for_voice(hass, entry)
        assert _issue(hass, entry) is not None
        entry.runtime_data = SimpleNamespace(coordinator=coordinator)
        hass.config_entries.async_update_entry(entry, unique_id="f" * 64)
        voice_off.did = entry.unique_id
        async_reconcile_permission_issue_for_voice(hass, entry)
        assert _issue(hass, entry) is not None
        # The same coordinator and identity: voice off settles it.
        async_reconcile_permission_issue(hass, entry, status, coordinator)
        async_reconcile_permission_issue_for_voice(hass, entry)
        assert _issue(hass, entry) is None


@pytest.mark.parametrize("failure", [CannotConnectError, InvalidResponseError])
async def test_status_unread_over_http_leaves_voice_nothing_to_judge(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    failure: type[Exception],
) -> None:
    """A poll that read health but no status knows no grants for voice to judge."""
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    coordinator = entry.runtime_data.coordinator
    read = AsyncMock(return_value=parse_status_response(FIRE_TV_STATUS))
    with (
        patch.object(
            coordinator.client,
            "async_get_health",
            AsyncMock(return_value=NATIVE_HEALTH),
        ),
        patch.object(coordinator.client, "async_get_status", read),
    ):
        assert (await panel.configure(enabled=True))["success"]
        await coordinator.async_refresh()
        issue_id = f"panel_permissions_{entry.entry_id}"
        ir.async_ignore_issue(hass, DOMAIN, issue_id, True)
        read.side_effect = failure
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert coordinator.data.status is None
        for enabled in (False, True):
            assert (await panel.configure(enabled=enabled))["success"]
            issue = _issue(hass, entry)
            assert issue is not None
            assert issue.dismissed_version is not None
