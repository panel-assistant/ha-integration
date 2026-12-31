"""Owner control, Repair notice, update persistence and restore for Shelly's overlay."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from adb_shell.auth.sign_pythonrsa import PythonRSASigner
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import adb_protocol as adb
from custom_components.panel_assistant import shelly_overlay
from custom_components.panel_assistant.adb_protocol import (
    AdbInstallTarget,
    AdbRootMode,
    InstallDescriptor,
)
from custom_components.panel_assistant.client import (
    PanelAddress,
    PanelHealth,
    normalize_address,
)
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP_OWED,
    CONF_SHELLY_OVERLAY,
    CONF_SHELLY_OVERLAY_STATE,
    DOMAIN,
)
from custom_components.panel_assistant.install_adb import (
    async_launch_installed_app,
    async_restore_vendor_setup,
)
from custom_components.panel_assistant.overview import (
    overview_cards,
    ws_overview_command,
)
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
)
from custom_components.panel_assistant.repairs import async_create_fix_flow
from custom_components.panel_assistant.shelly_overlay import (
    SHELLY_OVERLAY_HIDDEN,
    SHELLY_OVERLAY_SHOWN,
    ShellyOverlayResult,
    async_apply_shelly_overlay,
    async_observe_shelly_overlay,
    async_reconcile_shelly_overlay_issue,
    async_record_shelly_overlay,
    has_shelly_launcher,
    shelly_overlay_issue_id,
    shelly_overlay_preference,
)
from custom_components.panel_assistant.vendor_provisioning import (
    SHELLY_LAUNCHER,
    SHELLY_RESTORE_RECORD,
    parse_shelly_overlay,
    shelly_overlay_read_command,
    shelly_overlay_set_command,
    vendor_restore_command,
)

from .config_flow_helpers import CURRENT_FORMAT
from .repair_flow_helpers import bind_issue
from .test_install_vendor_setup import (
    _calls,
    _install_fakes,
    _PanelDevice,
    _shelly,
    _value,
    descriptor,  # noqa: F401
    signer,  # noqa: F401
    target,  # noqa: F401
)

PANEL_IP = "192.168.1.50"
PANEL_DID = "a" * 64


def _run_shell_on_panel(state: Path, command: str) -> bytes:
    """Run a Shelly overlay shell program in a real sh against _PanelDevice state."""
    rewritten = command.replace(SHELLY_RESTORE_RECORD, str(state / "shelly-record"))
    wrapper = (
        f'STATE="{state}"\n'
        "appops() {\n"
        '  if [ "$1" = set ]; then\n'
        '    echo "appops $*" >> "$STATE/calls"\n'
        '    echo "$4" > "$STATE/appop.$2.$3"\n'
        '  elif [ -f "$STATE/appop.$2.$3" ]; then\n'
        '    echo "$3: $(cat "$STATE/appop.$2.$3")"\n'
        '  else echo "$3: default"; fi\n'
        "}\n"
        "pm() {\n"
        '  if [ "$1" = path ] && [ -f "$STATE/package.$2" ]; then\n'
        '    echo "package:/system/app/$2.apk"\n'
        "  fi\n"
        "}\n"
        f"{rewritten}\n"
    )
    proc = subprocess.run(["sh", "-c", wrapper], check=True, capture_output=True)
    return proc.stdout


class _ShellDevice:
    """Fake AdbDeviceAsync that executes Shelly overlay shell commands in real sh."""

    def __init__(self, state: Path) -> None:
        self.state = state
        self.commands: list[str] = []

    async def streaming_shell(self, command: str, **_kwargs: object):
        self.commands.append(command)
        yield _run_shell_on_panel(self.state, command)

    async def close(self) -> None:
        return None


def _make_entry(
    hass: HomeAssistant,
    *,
    manufacturer: str | None = "Shelly",
    model: str | None = "Wall Display X2i",
    device_codename: str | None = "shelly_ha_panel",
    vendor_setup_required: bool = True,
    options: dict[str, object] | None = None,
    extra_data: dict[str, object] | None = None,
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test Panel",
        unique_id=PANEL_DID,
        data={CONF_ADDRESS: PANEL_IP, **(extra_data or {})},
        options=dict(options or {}),
        **CURRENT_FORMAT,
    )
    entry.add_to_hass(hass)
    health = PanelHealth(
        panel_id="test-panel",
        version="1.1.0",
        build="1",
        config_hash="0" * 64,
        discovery_id=PANEL_DID,
        installation_identity=True,
        setup_complete=True,
        home_pending=False,
        home_pending_known=True,
        package="io.panelassistant.android",
        version_code=100,
    )
    device_obj = (
        None
        if manufacturer is None
        else SimpleNamespace(manufacturer=manufacturer, model=model)
    )
    status = SimpleNamespace(
        panel_assistant_device=device_obj,
        panel_assistant_hardware={"device": device_codename} if device_codename else {},
        device_setup=SimpleNamespace(
            admin_active=True, vendor_setup_required=vendor_setup_required
        ),
    )
    coordinator = SimpleNamespace(
        data=SimpleNamespace(health=health, status=status),
        client=SimpleNamespace(address=normalize_address(PANEL_IP)),
        available=True,
        connected=True,
        certificate_untrusted=False,
        unreached_ha_url=None,
        not_signed_in=False,
        reachable=True,
        restart_notice=None,
        connection_evidence=None,
        async_update_listeners=lambda: None,
    )
    entry.runtime_data = SimpleNamespace(
        coordinator=coordinator, voice_setup=None, platforms=()
    )
    entry._async_set_state(hass, ConfigEntryState.LOADED, None)
    return entry


def test_shelly_overlay_shell_hide_show_and_restore_preserve_preinstall_mode(
    tmp_path: Path,
) -> None:
    """Hiding records pre-install mode, showing keeps record, removal restores it."""
    (tmp_path / f"package.{SHELLY_LAUNCHER}").touch()
    (tmp_path / f"appop.{SHELLY_LAUNCHER}.SYSTEM_ALERT_WINDOW").write_text("allow\n")

    # Read-only probe creates no record and leaves appops untouched.
    nonce = "a" * 32
    lines, status = adb._parse_single_section(
        _run_shell_on_panel(tmp_path, shelly_overlay_read_command(nonce)),
        prefix="SHELLY_OVERLAY",
        nonce=nonce,
    )
    assert status == 0
    initial = parse_shelly_overlay(lines)
    assert initial.launcher_overlay == "allow"
    assert initial.record is None
    assert not (tmp_path / "shelly-record").exists()

    # Hide records allow first, then denies.
    lines, status = adb._parse_single_section(
        _run_shell_on_panel(tmp_path, shelly_overlay_set_command(nonce, show=False)),
        prefix="SHELLY_OVERLAY",
        nonce=nonce,
    )
    assert status == 0
    hidden = parse_shelly_overlay(lines)
    assert hidden.converged
    assert hidden.record == "allow"
    assert hidden.launcher_overlay == "deny"
    assert _value(tmp_path, "shelly-record") == "stargate_overlay=allow"

    # Show sets allow while keeping the original pre-install restore record intact.
    lines, status = adb._parse_single_section(
        _run_shell_on_panel(tmp_path, shelly_overlay_set_command(nonce, show=True)),
        prefix="SHELLY_OVERLAY",
        nonce=nonce,
    )
    assert status == 0
    shown = parse_shelly_overlay(lines)
    assert shown.record == "allow"
    assert shown.launcher_overlay == "allow"
    assert _value(tmp_path, "shelly-record") == "stargate_overlay=allow"

    # Hide again does not overwrite the original record.
    lines, status = adb._parse_single_section(
        _run_shell_on_panel(tmp_path, shelly_overlay_set_command(nonce, show=False)),
        prefix="SHELLY_OVERLAY",
        nonce=nonce,
    )
    assert status == 0
    assert parse_shelly_overlay(lines).launcher_overlay == "deny"

    # Removal restores original mode and deletes the restore record.
    restore_cmd = vendor_restore_command(nonce)
    lines, status = adb._parse_single_section(
        _run_shell_on_panel(tmp_path, restore_cmd),
        prefix="VENDOR_RESTORE",
        nonce=nonce,
    )
    assert status == 0
    assert lines == ["restored"]
    assert _value(tmp_path, f"appop.{SHELLY_LAUNCHER}.SYSTEM_ALERT_WINDOW") == "allow"
    assert not (tmp_path / "shelly-record").exists()


def test_has_shelly_launcher_matches_only_shelly_panels(hass: HomeAssistant) -> None:
    """Only panels carrying Shelly's launcher expose the control."""
    shelly = _make_entry(hass, manufacturer="Shelly", device_codename="shelly_ha_panel")
    unknown_shelly = _make_entry(
        hass,
        manufacturer=None,
        device_codename="new_shelly",
        vendor_setup_required=True,
    )
    portal = _make_entry(
        hass,
        manufacturer="Meta",
        model="Portal",
        device_codename="omni",
        vendor_setup_required=True,
    )
    unprofiled_portal = _make_entry(
        hass,
        manufacturer=None,
        device_codename="omni",
        vendor_setup_required=True,
    )
    sonoff = _make_entry(
        hass,
        manufacturer="SONOFF",
        model="NSPanel Pro",
        device_codename="px30",
        vendor_setup_required=False,
    )
    absent = _make_entry(
        hass, manufacturer="Shelly", extra_data={CONF_SHELLY_OVERLAY_STATE: "absent"}
    )

    assert has_shelly_launcher(shelly) is True
    assert has_shelly_launcher(unknown_shelly) is True
    assert has_shelly_launcher(portal) is False
    assert has_shelly_launcher(unprofiled_portal) is False
    assert has_shelly_launcher(sonoff) is False
    assert has_shelly_launcher(absent) is False


async def test_options_flow_shows_shelly_buttons_only_on_shelly_and_applies(
    hass: HomeAssistant,
) -> None:
    """Configure shows Shelly's buttons only on Shelly panels and saves Shown."""
    sonoff = _make_entry(
        hass,
        manufacturer="SONOFF",
        model="NSPanel Pro",
        device_codename="px30",
        vendor_setup_required=False,
    )
    non_shelly_menu = await hass.config_entries.options.async_init(sonoff.entry_id)
    assert non_shelly_menu["type"] is FlowResultType.MENU
    assert "shelly_buttons" not in non_shelly_menu["menu_options"]

    shelly = _make_entry(
        hass,
        manufacturer="Shelly",
        extra_data={CONF_SHELLY_OVERLAY_STATE: "allow"},
    )
    async_reconcile_shelly_overlay_issue(hass, shelly)
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, shelly_overlay_issue_id(shelly.entry_id)
        )
        is not None
    )

    menu = await hass.config_entries.options.async_init(shelly.entry_id)
    assert "shelly_buttons" in menu["menu_options"]
    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "shelly_buttons"}
    )
    assert form["type"] is FlowResultType.FORM
    assert form["step_id"] == "shelly_buttons"

    async def fake_apply(
        _hass: HomeAssistant,
        entry: MockConfigEntry,
        *,
        show: bool,
        authorize: bool = False,
    ) -> ShellyOverlayResult:
        assert show is True
        shelly_overlay.async_set_shelly_overlay_preference(
            hass, entry, SHELLY_OVERLAY_SHOWN
        )
        async_record_shelly_overlay(hass, entry, "allow")
        return ShellyOverlayResult(applied=True)

    with patch(
        "custom_components.panel_assistant.options_flow.async_apply_shelly_overlay",
        side_effect=fake_apply,
    ):
        done = await hass.config_entries.options.async_configure(
            form["flow_id"], {CONF_SHELLY_OVERLAY: SHELLY_OVERLAY_SHOWN}
        )

    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert shelly_overlay_preference(shelly) == SHELLY_OVERLAY_SHOWN
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, shelly_overlay_issue_id(shelly.entry_id)
        )
        is None
    )


async def test_options_flow_requests_adb_approval_only_when_needed(
    hass: HomeAssistant,
) -> None:
    """When ADB is unauthorized, Configure steps into authorize_adb then finishes."""
    shelly = _make_entry(hass, manufacturer="Shelly")
    menu = await hass.config_entries.options.async_init(shelly.entry_id)
    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "shelly_buttons"}
    )
    calls = [
        ShellyOverlayResult(needs_adb_authorization=True),
        ShellyOverlayResult(applied=True),
    ]
    apply_mock = AsyncMock(side_effect=calls)
    with (
        patch(
            "custom_components.panel_assistant.options_flow.async_apply_shelly_overlay",
            apply_mock,
        ),
        patch(
            "custom_components.panel_assistant.adb_authorization.async_authorize_existing_panel_adb",
            AsyncMock(return_value=None),
        ),
    ):
        step = await hass.config_entries.options.async_configure(
            form["flow_id"], {CONF_SHELLY_OVERLAY: SHELLY_OVERLAY_HIDDEN}
        )
        assert step["type"] is FlowResultType.SHOW_PROGRESS
        assert step["step_id"] == "authorize_adb"
        await hass.async_block_till_done()
        done = await hass.config_entries.options.async_configure(step["flow_id"])

    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert apply_mock.await_count == 2


async def test_repair_notice_hides_or_keeps_shown_and_asks_adb_only_if_needed(
    hass: HomeAssistant,
) -> None:
    """Repair offers one-click hide (ADB approval only if needed) and Keep shown."""
    entry = _make_entry(
        hass,
        manufacturer="Shelly",
        extra_data={CONF_SHELLY_OVERLAY_STATE: "allow"},
    )
    async_reconcile_shelly_overlay_issue(hass, entry)
    issue_id = shelly_overlay_issue_id(entry.entry_id)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None and issue.is_fixable

    # Keep them shown saves preference and clears Repair with no ADB call.
    flow = await async_create_fix_flow(hass, issue_id, {"entry_id": entry.entry_id})
    flow.hass = hass
    bind_issue(flow, issue_id)
    init_res = await flow.async_step_init()
    assert init_res["type"] is FlowResultType.MENU
    assert init_res["menu_options"] == ["hide_buttons", "keep_shown"]

    with patch(
        "custom_components.panel_assistant.shelly_overlay.async_apply_shelly_overlay",
        AsyncMock(),
    ) as apply_mock:
        kept = await flow.async_step_keep_shown()
    assert kept["type"] is FlowResultType.CREATE_ENTRY
    apply_mock.assert_not_awaited()
    assert shelly_overlay_preference(entry) == SHELLY_OVERLAY_SHOWN
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None

    # Switch preference back to hidden with allow still observed -> Repair returns.
    shelly_overlay.async_set_shelly_overlay_preference(
        hass, entry, SHELLY_OVERLAY_HIDDEN
    )
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

    # Hide Shelly's buttons succeeds immediately when ADB is authorized.
    flow2 = await async_create_fix_flow(hass, issue_id, {"entry_id": entry.entry_id})
    flow2.hass = hass
    bind_issue(flow2, issue_id)

    async def fake_hide(
        _hass: HomeAssistant,
        target_entry: MockConfigEntry,
        *,
        show: bool,
        authorize: bool = False,
    ) -> ShellyOverlayResult:
        assert show is False
        async_record_shelly_overlay(hass, target_entry, "deny")
        return ShellyOverlayResult(applied=True)

    with patch(
        "custom_components.panel_assistant.shelly_overlay.async_apply_shelly_overlay",
        side_effect=fake_hide,
    ):
        hidden = await flow2.async_step_hide_buttons()
    assert hidden["type"] is FlowResultType.CREATE_ENTRY
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_repair_suppressed_while_device_setup_is_owed(
    hass: HomeAssistant,
) -> None:
    """No duplicate overlay Repair appears while device_setup is still owed."""
    entry = _make_entry(
        hass,
        manufacturer="Shelly",
        extra_data={
            CONF_SHELLY_OVERLAY_STATE: "allow",
            CONF_DEVICE_SETUP_OWED: "install",
        },
    )
    async_reconcile_shelly_overlay_issue(hass, entry)
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, shelly_overlay_issue_id(entry.entry_id)
        )
        is None
    )


async def test_overview_card_and_ws_command_expose_shelly_overlay_only_on_shelly(
    hass: HomeAssistant,
) -> None:
    """Overview exposes shelly_overlay only on Shelly panels and handles auth errors."""
    shelly = _make_entry(
        hass,
        manufacturer="Shelly",
        extra_data={CONF_SHELLY_OVERLAY_STATE: "allow"},
    )
    sonoff = _make_entry(
        hass,
        manufacturer="SONOFF",
        model="NSPanel Pro",
        device_codename="px30",
        vendor_setup_required=False,
    )
    cards = {card["entry_id"]: card for card in overview_cards(hass)}
    assert cards[shelly.entry_id]["shelly_overlay"] == {
        "preference": "hidden",
        "showing": True,
    }
    assert cards[sonoff.entry_id]["shelly_overlay"] is None

    errors: list[tuple[int, str, str]] = []
    results: list[tuple[int, object]] = []
    conn = SimpleNamespace(
        user=SimpleNamespace(is_admin=True),
        send_error=lambda msg_id, code, msg: errors.append((msg_id, code, msg)),
        send_result=lambda msg_id, payload=None: results.append((msg_id, payload)),
    )

    # Non-Shelly panel is rejected.
    ws_overview_command(
        hass,
        conn,
        {
            "id": 1,
            "type": f"{DOMAIN}/overview/command",
            "entry_id": sonoff.entry_id,
            "channel": "shelly_overlay",
            "value": "shown",
        },
    )
    await hass.async_block_till_done()
    assert errors[-1][:2] == (1, "not_supported")

    # Shelly panel needing ADB approval returns adb_authorization_required.
    with patch(
        "custom_components.panel_assistant.overview.async_apply_shelly_overlay",
        AsyncMock(return_value=ShellyOverlayResult(needs_adb_authorization=True)),
    ):
        ws_overview_command(
            hass,
            conn,
            {
                "id": 2,
                "type": f"{DOMAIN}/overview/command",
                "entry_id": shelly.entry_id,
                "channel": "shelly_overlay",
                "value": "hidden",
            },
        )
        await hass.async_block_till_done()
    assert errors[-1][:2] == (2, "adb_authorization_required")

    # Retrying with authorize=True succeeds and returns refreshed menu state.
    async def fake_auth_hide(
        _hass: HomeAssistant,
        target_entry: MockConfigEntry,
        *,
        show: bool,
        authorize: bool = False,
    ) -> ShellyOverlayResult:
        assert show is False and authorize is True
        async_record_shelly_overlay(hass, target_entry, "deny")
        return ShellyOverlayResult(applied=True)

    with patch(
        "custom_components.panel_assistant.overview.async_apply_shelly_overlay",
        side_effect=fake_auth_hide,
    ):
        ws_overview_command(
            hass,
            conn,
            {
                "id": 3,
                "type": f"{DOMAIN}/overview/command",
                "entry_id": shelly.entry_id,
                "channel": "shelly_overlay",
                "value": {"value": "hidden", "authorize": True},
            },
        )
        await hass.async_block_till_done()
    assert results[-1] == (3, {"preference": "hidden", "showing": False})


async def test_shown_choice_survives_update_launch_and_hidden_records_deny(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    tmp_path: Path,
) -> None:
    """When owner chose Shown, updates never re-deny Shelly's overlay."""
    _shelly(tmp_path)
    _install_fakes(monkeypatch, [_PanelDevice(tmp_path)])
    await async_launch_installed_app(
        target,
        signer,
        descriptor,
        expected_root_mode=AdbRootMode.ROOTLESS,
        keep_shelly_overlay=True,
    )
    assert _value(tmp_path, f"appop.{SHELLY_LAUNCHER}.SYSTEM_ALERT_WINDOW") == "allow"
    assert not (tmp_path / "shelly-record").exists()
    assert not any(
        f"appops set {SHELLY_LAUNCHER} SYSTEM_ALERT_WINDOW deny" in call
        for call in _calls(tmp_path)
    )

    # With default Hidden (keep_shelly_overlay=False), update denies and reports mode.
    observed: list[str] = []
    _install_fakes(monkeypatch, [_PanelDevice(tmp_path)])
    await async_launch_installed_app(
        target,
        signer,
        descriptor,
        expected_root_mode=AdbRootMode.ROOTLESS,
        keep_shelly_overlay=False,
        on_shelly_overlay=observed.append,
    )
    assert _value(tmp_path, f"appop.{SHELLY_LAUNCHER}.SYSTEM_ALERT_WINDOW") == "deny"
    assert observed == ["deny"]

    # Removal still restores allow.
    _install_fakes(monkeypatch, [_PanelDevice(tmp_path)])
    assert await async_restore_vendor_setup(target, signer) == "restored"
    assert _value(tmp_path, f"appop.{SHELLY_LAUNCHER}.SYSTEM_ALERT_WINDOW") == "allow"


async def test_quiet_observer_raises_repair_when_showing_and_never_prompts(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    """Background observer detects allow over existing trust without prompting."""
    _shelly(tmp_path)
    entry = _make_entry(hass, manufacturer="Shelly")
    fake_device = _ShellDevice(tmp_path)
    pinned = SimpleNamespace(
        original=normalize_address(PANEL_IP),
        pinned=normalize_address(PANEL_IP),
    )
    probe_ok = InstallTargetProbe(
        state=InstallTargetState.INSTALLED,
        model="Wall Display X2i",
        serial="TESTSERIAL01",
        primary_abi="armeabi-v7a",
        android_sdk=30,
    )

    def fake_probe(
        _addr: PanelAddress,
        _signer: object,
        *,
        authorize: bool = False,
        keep_installed=None,
    ) -> InstallTargetProbe:
        assert authorize is False
        if keep_installed is not None:
            keep_installed(fake_device)
        return probe_ok

    with (
        patch(
            "custom_components.panel_assistant.shelly_overlay.local_adb.async_target",
            AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.panel_assistant.shelly_overlay.async_pin_entry_target",
            AsyncMock(return_value=pinned),
        ),
        patch(
            "custom_components.panel_assistant.shelly_overlay.async_revalidate_install_target",
            AsyncMock(),
        ),
        patch(
            "custom_components.panel_assistant.shelly_overlay.async_get_durable_adb_credential",
            AsyncMock(return_value=SimpleNamespace(signer=object())),
        ),
        patch(
            "custom_components.panel_assistant.shelly_overlay.async_probe_install_target",
            AsyncMock(side_effect=fake_probe),
        ),
    ):
        mode = await async_observe_shelly_overlay(hass, entry)

    assert mode == "allow"
    assert entry.data[CONF_SHELLY_OVERLAY_STATE] == "allow"
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, shelly_overlay_issue_id(entry.entry_id)
        )
        is not None
    )

    # Unauthorized ADB silently returns None and raises no Repair.
    entry2 = _make_entry(hass, manufacturer="Shelly")
    probe_unauth = replace(probe_ok, state=InstallTargetState.ADB_UNAUTHORIZED)
    with (
        patch(
            "custom_components.panel_assistant.shelly_overlay.local_adb.async_target",
            AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.panel_assistant.shelly_overlay.async_pin_entry_target",
            AsyncMock(return_value=pinned),
        ),
        patch(
            "custom_components.panel_assistant.shelly_overlay.async_revalidate_install_target",
            AsyncMock(),
        ),
        patch(
            "custom_components.panel_assistant.shelly_overlay.async_get_durable_adb_credential",
            AsyncMock(return_value=SimpleNamespace(signer=object())),
        ),
        patch(
            "custom_components.panel_assistant.shelly_overlay.async_probe_install_target",
            AsyncMock(return_value=probe_unauth),
        ),
    ):
        mode2 = await async_observe_shelly_overlay(hass, entry2)
    assert mode2 is None
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, shelly_overlay_issue_id(entry2.entry_id)
        )
        is None
    )


async def test_apply_shelly_overlay_reports_needs_adb_authorization(
    hass: HomeAssistant,
) -> None:
    """Apply reports needs_adb_authorization when ADB is unauthorized."""
    entry = _make_entry(hass, manufacturer="Shelly")
    pinned = SimpleNamespace(
        original=normalize_address(PANEL_IP),
        pinned=normalize_address(PANEL_IP),
    )
    probe_unauth = InstallTargetProbe(state=InstallTargetState.ADB_UNAUTHORIZED)
    with (
        patch(
            "custom_components.panel_assistant.shelly_overlay.local_adb.async_target",
            AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.panel_assistant.shelly_overlay.async_pin_entry_target",
            AsyncMock(return_value=pinned),
        ),
        patch(
            "custom_components.panel_assistant.shelly_overlay.async_revalidate_install_target",
            AsyncMock(),
        ),
        patch(
            "custom_components.panel_assistant.shelly_overlay.async_get_durable_adb_credential",
            AsyncMock(return_value=SimpleNamespace(signer=object())),
        ),
        patch(
            "custom_components.panel_assistant.shelly_overlay.async_probe_install_target",
            AsyncMock(return_value=probe_unauth),
        ),
    ):
        result = await async_apply_shelly_overlay(hass, entry, show=False)

    assert result.needs_adb_authorization is True
    assert result.applied is False


async def test_apply_shelly_overlay_real_shell_hide_and_show_end_to_end(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    """Apply runs real sh commands, hides/shows, records undo, and updates Repair."""
    _shelly(tmp_path)
    entry = _make_entry(
        hass,
        manufacturer="Shelly",
        extra_data={CONF_SHELLY_OVERLAY_STATE: "allow"},
    )
    async_reconcile_shelly_overlay_issue(hass, entry)
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, shelly_overlay_issue_id(entry.entry_id)
        )
        is not None
    )
    pinned = SimpleNamespace(
        original=normalize_address(PANEL_IP),
        pinned=normalize_address(PANEL_IP),
    )
    probe_ok = InstallTargetProbe(
        state=InstallTargetState.INSTALLED,
        model="Wall Display X2i",
        serial="TESTSERIAL01",
        primary_abi="armeabi-v7a",
        android_sdk=30,
    )

    def fake_probe(
        _addr: PanelAddress,
        _signer: object,
        *,
        authorize: bool = False,
        keep_installed=None,
    ) -> InstallTargetProbe:
        assert authorize is False
        if keep_installed is not None:
            keep_installed(_ShellDevice(tmp_path))
        return probe_ok

    with (
        patch(
            "custom_components.panel_assistant.shelly_overlay.local_adb.async_target",
            AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.panel_assistant.shelly_overlay.async_pin_entry_target",
            AsyncMock(return_value=pinned),
        ),
        patch(
            "custom_components.panel_assistant.shelly_overlay.async_revalidate_install_target",
            AsyncMock(),
        ),
        patch(
            "custom_components.panel_assistant.shelly_overlay.async_get_durable_adb_credential",
            AsyncMock(return_value=SimpleNamespace(signer=object())),
        ),
        patch(
            "custom_components.panel_assistant.shelly_overlay.async_probe_install_target",
            AsyncMock(side_effect=fake_probe),
        ),
    ):
        hidden = await async_apply_shelly_overlay(hass, entry, show=False)
        assert hidden.applied is True
        assert (
            _value(tmp_path, f"appop.{SHELLY_LAUNCHER}.SYSTEM_ALERT_WINDOW") == "deny"
        )
        assert _value(tmp_path, "shelly-record") == "stargate_overlay=allow"
        assert (
            ir.async_get(hass).async_get_issue(
                DOMAIN, shelly_overlay_issue_id(entry.entry_id)
            )
            is None
        )

        shown = await async_apply_shelly_overlay(hass, entry, show=True)
        assert shown.applied is True
        assert (
            _value(tmp_path, f"appop.{SHELLY_LAUNCHER}.SYSTEM_ALERT_WINDOW") == "allow"
        )
        assert _value(tmp_path, "shelly-record") == "stargate_overlay=allow"
        assert shelly_overlay_preference(entry) == SHELLY_OVERLAY_SHOWN
        assert (
            ir.async_get(hass).async_get_issue(
                DOMAIN, shelly_overlay_issue_id(entry.entry_id)
            )
            is None
        )
