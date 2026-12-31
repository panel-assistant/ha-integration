"""Every Repair that states a failure offers Ask the developer, no other report option.

The catalogue is the list of Repairs: each one either offers it
or is named here as informational. Each flow is opened as Core opens it, and
the Repairs that had no flow of their own are driven through the Repairs API.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.panel_assistant.address import async_raise_address_issue
from custom_components.panel_assistant.client import PanelHealth
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.repairs import async_create_fix_flow
from custom_components.panel_assistant.repairs_send import REPORT_ONLY_ISSUES
from custom_components.panel_assistant.runtime import PanelSnapshot
from custom_components.panel_assistant.support_report import (
    SUPPORT_REPORT_MARKER,
    SUPPORT_REPORT_SEND_URL,
)
from custom_components.panel_assistant.transport import (
    async_raise_merged_identity_issue,
    merged_identity_issue_id,
)
from tests.repair_flow_helpers import bind_issue

REFERENCE = "PA-482913"
STRINGS = json.loads(
    (
        Path(__file__).parents[1] / "custom_components/panel_assistant/strings.json"
    ).read_text()
)["issues"]
# Repairs that tell the owner something rather than report a failure.
INFORMATIONAL = {
    "renderer_below_floor",
    "another_home_assistant",
    "home_screen_kept",
    "managed_user_deleted",
    "old_app_needs_090",
    "panel_app_too_new",
    "panel_app_too_old",
    # Clears by itself when the panel answers; there is nothing to report.
    "panel_offline",
    "panel_proximity_setup",
    # Clears by itself when the panel has room; nothing has failed yet.
    "panel_storage_low",
    "permissions_turned_off",
    "remove_previous_apps",
    "restart_required",
    # Home Assistant refused the sign-in; the owner signs in again.
    "sign_in_refused",
    # Android 8/9 needs the TLS 1.3 app update; the owner updates the app.
    "tls_1_3_app_update_required",
    "shelly_overlay_showing",
    "volume_number_removed",
    "wake_word_kept",
}
# Repairs of this line that the report steps have not reached yet; they keep
# the presentation they already had.
NOT_YET_REPORTING = {
    "entity_filter_not_converged",
    "ha_certificate_untrusted",
    "ha_certificate_untrusted_owner",
    "panel_backup_reclaim_attention",
    # A stalled Shelly update that recovery could not restart; not fixable.
    "shelly_update_stuck",
    "shelly_update_stuck_locked",
    "shelly_update_stuck_unknown_file",
}


def test_every_failure_repair_in_the_catalogue_offers_support() -> None:
    assert set(STRINGS) >= INFORMATIONAL | NOT_YET_REPORTING
    for key, issue in STRINGS.items():
        steps = issue.get("fix_flow", {}).get("step", {})
        if key in INFORMATIONAL | NOT_YET_REPORTING:
            assert "support" not in steps, key
            continue
        assert {"support", "report_sent", "support_report"} <= set(steps), key
        assert "send_failed" in issue["fix_flow"]["error"], key
        assert {"support"} <= set(steps["init"]["menu_options"]), key


@pytest.fixture
async def repairs_ready(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "repairs", {})
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()


def _entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Kitchen",
        unique_id="a" * 64,
        data={CONF_ADDRESS: "kitchen.local"},
    )
    entry.add_to_hass(hass)
    return entry


def _flows(entry_id: str, user_id: str) -> list[tuple[str, str, dict[str, Any]]]:
    """Each Repair with a flow, as its own code names it and its data."""
    return [
        (
            "device_setup_unfinished",
            f"device_setup_unfinished_{entry_id}",
            {"entry_id": entry_id},
        ),
        ("panel_permissions", f"panel_permissions_{entry_id}", {"entry_id": entry_id}),
        (
            "adb_update_authorization",
            f"adb_update_authorization_{entry_id}",
            {"entry_id": entry_id},
        ),
        ("remove_from_panel", f"remove_from_panel_{entry_id}", {"entry_id": entry_id}),
        ("panel_root_lost", f"panel_root_lost_{entry_id}", {"entry_id": entry_id}),
        (
            "panel_user_mismatch",
            f"panel_user_mismatch_{entry_id}",
            {"entry_id": entry_id, "user_id": user_id},
        ),
        (
            "panel_identity_confirmation",
            f"panel_identity_confirmation_{entry_id}",
            {
                "entry_id": entry_id,
                "did": "b" * 64,
                "legacy_did": "a" * 64,
                "address": "kitchen.local",
            },
        ),
        *[(key, f"{key}_{entry_id}", {}) for key in sorted(REPORT_ONLY_ISSUES)],
    ]


async def test_every_failure_repair_opens_on_a_menu_with_send(
    hass: HomeAssistant, repairs_ready: None
) -> None:
    entry = _entry(hass)
    user = await hass.auth.async_create_user("Panel account")
    flows = _flows(entry.entry_id, user.id)
    # With the installer Repairs (tested with their flow), every failure key.
    assert {key for key, _, _ in flows} == {
        key
        for key in STRINGS
        if key not in INFORMATIONAL | NOT_YET_REPORTING
        and not key.startswith("installer_failure")
    }
    for key, issue_id, data in flows:
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key=key,
            data=data or None,
        )
        flow = await async_create_fix_flow(hass, issue_id, data)
        flow.hass, flow.handler = hass, DOMAIN
        bind_issue(flow, issue_id)
        menu = await flow.async_step_init(data)
        assert menu["type"] == "menu", key
        assert "support" in menu["menu_options"], key
        assert set(menu["menu_options"]) <= set(
            STRINGS[key]["fix_flow"]["step"]["init"]["menu_options"]
        ), key


async def _open(client: Any, issue_id: str) -> dict[str, Any]:
    response = await client.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    return await response.json()


async def _step(client: Any, flow_id: str, body: dict[str, Any]) -> dict[str, Any]:
    response = await client.post(f"/api/repairs/issues/fix/{flow_id}", json=body)
    assert response.status == 200
    return await response.json()


async def _address_repair(hass: HomeAssistant) -> tuple[MockConfigEntry, str]:
    entry = _entry(hass)
    async_raise_address_issue(
        hass,
        entry.entry_id,
        "panel_address_unreachable",
        panel="Kitchen",
        address="kitchen.local",
        session_address="192.168.1.40",
    )
    issue_id = next(
        issue_id
        for (domain, issue_id) in ir.async_get(hass).issues
        if domain == DOMAIN and entry.entry_id in issue_id
    )
    return entry, issue_id


async def test_a_flowless_failure_repair_sends_its_report(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
) -> None:
    _entry, issue_id = await _address_repair(hass)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None and issue.is_fixable
    client = await hass_client()
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})

    menu = await _open(client, issue_id)
    assert menu["menu_options"] == ["support", "ignore"]
    # The guidance the Repair showed before it had a flow is still shown.
    assert menu["description_placeholders"]["address"] == "kitchen.local"
    confirm = await _step(client, menu["flow_id"], {"next_step_id": "support"})
    sent = await _step(client, confirm["flow_id"], {})

    assert sent["step_id"] == "report_sent"
    assert sent["description_placeholders"]["reference"] == REFERENCE
    body = aioclient_mock.mock_calls[0][2].decode("utf-8")
    assert body.startswith(f"{SUPPORT_REPORT_MARKER}\n\n")
    assert "issue.translation_key: panel_address_unreachable" in body
    assert "issue.placeholders.session_address: 192.168.1.40" in body
    # The Repair names its panel only in its ID; the report still finds it.
    assert "panel.address.stored: kitchen.local" in body
    assert body.index("repair.issue_id") < body.index("panel.state")


async def test_a_failed_send_leaves_the_owner_on_the_copy_path(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
) -> None:
    _entry, issue_id = await _address_repair(hass)
    client = await hass_client()
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=503, json={"error": "x"})

    menu = await _open(client, issue_id)
    await _step(client, menu["flow_id"], {"next_step_id": "support"})
    failed = await _step(client, menu["flow_id"], {})

    assert failed["step_id"] == "support"
    assert failed["errors"] == {"base": "send_failed"}
    copy = await _step(client, menu["flow_id"], {"how_to_report": "manual"})
    report = next(item for item in copy["data_schema"] if item["name"] == "report")
    assert "panel_address_unreachable" in report["default"]
    assert "panel.address" not in report["default"]


async def test_the_support_page_offers_two_ways_with_automatic_selected(
    hass: HomeAssistant, repairs_ready: None, hass_client: Any
) -> None:
    _entry, issue_id = await _address_repair(hass)
    client = await hass_client()
    menu = await _open(client, issue_id)

    page = await _step(client, menu["flow_id"], {"next_step_id": "support"})

    (how,) = page["data_schema"]
    assert (how["name"], how["default"]) == ("how_to_report", "automatic")
    offered = how["selector"]["select"]["options"]
    assert offered == ["automatic", "manual"]
    catalogue = json.loads(
        (
            Path(__file__).parents[1] / "custom_components/panel_assistant/strings.json"
        ).read_text()
    )
    assert set(catalogue["selector"]["how_to_report"]["options"]) == set(offered)


@pytest.mark.parametrize("how", ["automatic", "manual"])
async def test_a_repair_that_clears_while_support_is_open_sends_nothing(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
    how: str,
) -> None:
    _entry, issue_id = await _address_repair(hass)
    client = await hass_client()
    menu = await _open(client, issue_id)
    await _step(client, menu["flow_id"], {"next_step_id": "support"})
    ir.async_delete_issue(hass, DOMAIN, issue_id)

    result = await _step(client, menu["flow_id"], {"how_to_report": how})

    assert (result["type"], result["reason"]) == ("abort", "report_cleared")
    assert aioclient_mock.mock_calls == []


async def test_ignore_keeps_the_repair_listed_as_ignored(
    hass: HomeAssistant, repairs_ready: None, hass_client: Any
) -> None:
    _entry, issue_id = await _address_repair(hass)
    client = await hass_client()

    menu = await _open(client, issue_id)
    result = await _step(client, menu["flow_id"], {"next_step_id": "ignore"})

    assert result["type"] == "abort"
    assert result["reason"] == "ignored"
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None and issue.dismissed_version is not None


async def test_the_binding_report_names_the_users_only_when_sent(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
) -> None:
    entry = _entry(hass)
    user = await hass.auth.async_create_user("Panel account")
    issue_id = f"panel_user_mismatch_{entry.entry_id}"
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="panel_user_mismatch",
        data={"entry_id": entry.entry_id, "user_id": user.id},
    )
    client = await hass_client()
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})

    menu = await _open(client, issue_id)
    assert menu["menu_options"] == ["confirm_bind", "support"]
    await _step(client, menu["flow_id"], {"next_step_id": "support"})
    copy = await _step(client, menu["flow_id"], {"how_to_report": "manual"})
    report = next(item for item in copy["data_schema"] if item["name"] == "report")
    assert user.id not in report["default"]
    back = await _step(client, menu["flow_id"], {})
    assert back["type"] == "menu"
    await _step(client, menu["flow_id"], {"next_step_id": "support"})
    await _step(client, menu["flow_id"], {})
    body = aioclient_mock.mock_calls[0][2].decode("utf-8")
    assert f"binding.requested_user_id: {user.id}" in body


async def test_the_identity_report_names_the_new_identity_only_when_sent(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, repairs_ready: None
) -> None:
    entry = _entry(hass)
    issue_id = f"panel_identity_confirmation_{entry.entry_id}"
    values = {
        "entry_id": entry.entry_id,
        "did": "b" * 64,
        "legacy_did": "c" * 64,
        "address": "kitchen.local",
    }
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="panel_identity_confirmation",
        data=values,
    )
    flow = await async_create_fix_flow(hass, issue_id, values)
    flow.hass, flow.handler = hass, DOMAIN
    bind_issue(flow, issue_id)
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})

    copy = await flow.async_step_support_report()
    report = next(item for item in copy["data_schema"].schema if item == "report")
    assert "b" * 64 not in report.default()
    assert "c" * 64 not in report.default()
    await flow.async_step_support()
    await flow.async_step_support({})
    body = aioclient_mock.mock_calls[0][2].decode("utf-8")
    assert f"identity.did: {'b' * 64}" in body
    assert f"identity.legacy_did: {'c' * 64}" in body


async def test_a_request_from_an_unusable_account_clears_itself_on_open(
    hass: HomeAssistant, repairs_ready: None, hass_client: Any
) -> None:
    """As before the menu: nothing to confirm, so the Repair goes at once."""
    entry = _entry(hass)
    issue_id = f"panel_user_mismatch_{entry.entry_id}"
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="panel_user_mismatch",
        data={"entry_id": entry.entry_id, "user_id": "no-such-user"},
    )

    result = await _open(await hass_client(), issue_id)

    assert result["type"] == "abort"
    assert result["reason"] == "user_unavailable"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_a_shared_identity_report_describes_every_panel_sharing_it(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
) -> None:
    did = "e" * 64
    entries = []
    for name in ("Kitchen", "Hall"):
        entry = MockConfigEntry(
            domain=DOMAIN,
            title=name,
            unique_id=f"{did}-{name}",
            data={CONF_ADDRESS: f"{name.lower()}.local"},
        )
        entry.add_to_hass(hass)
        entry.runtime_data = SimpleNamespace(
            coordinator=SimpleNamespace(
                data=PanelSnapshot(
                    health=PanelHealth(
                        "1.0.6", name.lower(), "1", "cfg", discovery_id=did
                    ),
                    status=None,
                    status_error=None,
                ),
                last_update_success=True,
                reachable=True,
                connected=True,
            )
        )
        entries.append(entry)
    async_raise_merged_identity_issue(hass, did, entries)
    issue_id = merged_identity_issue_id(did)
    client = await hass_client()
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})

    menu = await _open(client, issue_id)
    await _step(client, menu["flow_id"], {"next_step_id": "support"})
    copy = await _step(client, menu["flow_id"], {"how_to_report": "manual"})
    report = next(item for item in copy["data_schema"] if item["name"] == "report")
    # The shared identity is in the Repair's own ID; the copy hides it there too.
    assert did not in report["default"]
    assert "panel[1].health.version: 1.0.6" in report["default"]
    await _step(client, menu["flow_id"], {})
    await _step(client, menu["flow_id"], {"next_step_id": "support"})
    await _step(client, menu["flow_id"], {})
    body = aioclient_mock.mock_calls[0][2].decode("utf-8")
    assert f"panel[0].health.discovery_id: {did}" in body
    assert f"panel[1].health.discovery_id: {did}" in body
    assert "panel[0].address.stored: " in body and "panel[1].address.stored: " in body


async def test_a_shared_identity_stays_hidden_after_the_panels_take_new_ones(
    hass: HomeAssistant, repairs_ready: None, hass_client: Any
) -> None:
    """The Repair outlives the identity it names; its copy still hides it."""
    did = "f" * 64
    entry = _entry(hass)
    async_raise_merged_identity_issue(hass, did, [entry])
    # Both panels have since taken new identities: no entry holds the old one.
    hass.config_entries.async_update_entry(entry, unique_id="9" * 64)
    client = await hass_client()

    menu = await _open(client, merged_identity_issue_id(did))
    await _step(client, menu["flow_id"], {"next_step_id": "support"})
    copy = await _step(client, menu["flow_id"], {"how_to_report": "manual"})
    report = next(item for item in copy["data_schema"] if item["name"] == "report")
    assert did not in report["default"]
    assert "repair.issue_id: merged_panel_identity_**REDACTED**" in report["default"]
