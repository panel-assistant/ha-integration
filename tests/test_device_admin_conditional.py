"""Conditional device admin claim, release, and diagnostics reporting."""

from __future__ import annotations

import asyncio
import json
import os
import re
from contextlib import suppress
from dataclasses import replace
from http import HTTPStatus
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import (
    adb_protocol,
    device_setup,
    install_adb,
    local_adb,
)
from custom_components.panel_assistant.client import HaPaneldClient, PanelHealth
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP,
    CONF_DEVICE_SETUP_OWED,
    DOMAIN,
)
from custom_components.panel_assistant.profile_library import ProfileLibrary
from custom_components.panel_assistant.runtime import DATA_PROFILES
from custom_components.panel_assistant.status import (
    PanelStatus,
    parse_status_response,
)
from custom_components.panel_assistant.webview import (
    WebViewStatus,
    supplied_profile_yaml,
)

from .install_adb_fakes import _identity_root_output, _single_output
from .patch_bindings import set_everywhere
from .test_deferred_admin import DID, PACKAGE, panel  # noqa: F401
from .test_device_setup_trigger import (
    SESSION_HEALTH,
    _issue,
    _owed,
    _prepare,
    _set_up,
    sent,  # noqa: F401
)
from .test_management import MANAGED, STATUS_BODY, _connect
from .test_transport import WsClientFactory, _receive
from .test_typed_pa_commands import FakeCommands, _target


def _status_with(
    *,
    admin_active: bool | None = None,
    admin_required: bool | None = None,
    vendor_required: bool = False,
    profile_id: str | None = None,
) -> PanelStatus:
    """Build a parsed PanelStatus carrying device_setup and/or webview.profile_id."""
    doc = json.loads(STATUS_BODY)
    if admin_active is not None:
        setup: dict[str, Any] = {
            "admin_active": admin_active,
            "vendor_setup_required": vendor_required,
        }
        if admin_required is not None:
            setup["admin_required"] = admin_required
        doc["device_setup"] = setup
    status = parse_status_response(json.dumps(doc))
    if profile_id is None:
        return status
    return replace(
        status,
        webview=WebViewStatus(
            supported=True,
            eligible=False,
            reason=None,
            candidate_sha256=None,
            transaction_state=None,
            transaction_reason=None,
            request_id=None,
            profile_id=profile_id,
        ),
    )


def _install_shell_standin(
    monkeypatch: pytest.MonkeyPatch,
    target_panel: Any,
    tmp_path: Path,
) -> None:
    """Wrap the stand-in shell so ``am broadcast`` releases the admin file."""

    class ReleaseAwareDevice:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        async def connect(self, **_kwargs: Any) -> bool:
            target_panel.state.connections += 1
            return True

        async def close(self) -> None:
            target_panel.state.closes += 1

        async def streaming_shell(self, command: str, **_kwargs: Any) -> Any:
            match = re.search(r"HAPANELD_\w+_BEGIN:([a-f0-9]{32})", command)
            assert match is not None
            if "HAPANELD_POSTURE_BEGIN" in command:
                yield _identity_root_output(
                    match[1],
                    serial=target_panel.state.serial,
                    **target_panel.state.posture,
                )
                return
            if "HAPANELD_VENDOR_BEGIN" in command:
                target_panel.state.vendor_passes += 1
                yield _single_output("VENDOR", match[1], ["device:other"], 0)
                return
            program = (
                r"""
cmd() { if [ -f "$STATE/home" ]; then cat "$STATE/home"; fi; }
dumpsys() {
  [ "$DUMPSYS_STATUS" = 0 ] || return "$DUMPSYS_STATUS"
  if [ -f "$STATE/admin" ]; then
    echo '    io.panelassistant.android/.platform.PanelDeviceAdminReceiver:'
  fi
}
dpm() {
  echo "dpm $*" >> "$STATE/calls"
  if [ "$REFUSE" = 1 ]; then printf '%b' "$DPM_OUT"; return "$DPM_STATUS"; fi
  touch "$STATE/admin"
}
am() {
  echo "am $*" >> "$STATE/calls"
  case "$*" in
    *ReleaseDeviceAdminReceiver*)
      if [ "$REFUSE_RELEASE" != 1 ]; then rm -f "$STATE/admin"; fi
      ;;
  esac
}
sleep() { :; }
"""
                + command
            )
            process = await asyncio.create_subprocess_exec(
                "/bin/sh",
                "-c",
                program,
                env={
                    **os.environ,
                    "STATE": str(tmp_path),
                    "REFUSE": str(int(target_panel.state.refused)),
                    "REFUSE_RELEASE": str(
                        int(getattr(target_panel.state, "refuse_release", False))
                    ),
                    "DPM_OUT": target_panel.state.dpm_out,
                    "DPM_STATUS": str(target_panel.state.dpm_status),
                    "DUMPSYS_STATUS": str(target_panel.state.dumpsys_status),
                },
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            output, error = await process.communicate()
            assert process.returncode == 0, error
            yield output

    monkeypatch.setattr(adb_protocol, "AdbDeviceAsync", ReleaseAwareDevice)


def test_every_supplied_profile_classifies_device_admin_need(
    hass: HomeAssistant,
) -> None:
    """Every bundled profile declares a known screen_off and classifies accurately."""
    profiles_dir = Path(device_setup.__file__).resolve().with_name("device_profiles")
    paths = sorted(profiles_dir.glob("*.yaml"))
    assert len(paths) >= 28

    expected_true = {
        "amazon-fire-hd-10-trona",
        "meta-portal",
        "meta-portal-10-gen1",
        "meta-portal-10-gen2",
        "meta-portal-go",
        "meta-portal-plus-gen1",
        "shelly-wall-display-d1",
        "shelly-wall-display-u1",
        "shelly-wall-display-v2",
        "shelly-wall-display-x1i",
        "shelly-wall-display-x2i",
        "shelly-wall-display-xl",
    }
    actual_true: set[str] = set()
    for path in paths:
        pid = path.stem
        doc = supplied_profile_yaml(pid)
        assert doc is not None
        route = device_setup._profile_screen_off(doc)
        assert route is not None, f"{pid} has unrecognized hardware.screen_off"
        needed = device_setup._needs_device_admin(
            hass, "entry-1", _status_with(profile_id=pid)
        )
        assert needed == (route in device_setup._ADMIN_SCREEN_OFF_ROUTES)
        if needed:
            actual_true.add(pid)
    assert actual_true == expected_true


@pytest.mark.parametrize(
    "status_factory",
    [
        lambda: _status_with(admin_active=False, admin_required=False),
        lambda: _status_with(profile_id="nspanel-pro"),
        lambda: _status_with(profile_id="tpa10"),
        lambda: _status_with(
            admin_active=False, admin_required=False, profile_id="meta-portal"
        ),
    ],
    ids=[
        "app-reports-false",
        "profile-fallback-nspanel",
        "profile-fallback-tpa10",
        "app-overrides-profile",
    ],
)
async def test_shell_setup_skips_claim_and_releases_unneeded_admin(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    status_factory: Any,
) -> None:
    """Skip claim and release any existing admin when screen-off cannot use it."""
    _install_shell_standin(monkeypatch, panel, panel.directory)
    monkeypatch.setattr(
        HaPaneldClient,
        "async_get_status",
        AsyncMock(return_value=status_factory()),
    )
    panel.state.health = replace(panel.state.health, setup_complete=True)
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")

    # Fresh install without admin: neither dpm nor release broadcast runs.
    result = await device_setup.async_attempt(
        hass, panel.entry, panel.coordinator, refresh=True
    )
    assert result == {
        "did": DID,
        "package": PACKAGE,
        "version_code": 1,
        "root": False,
    }
    assert not (panel.directory / "admin").exists()
    assert not (panel.directory / "calls").exists()

    # Update on a panel that still holds an unneeded admin: releases it, never claims.
    (panel.directory / "admin").touch()
    result = await device_setup.async_attempt(
        hass, panel.entry, panel.coordinator, refresh=True
    )
    assert result is not None
    assert not (panel.directory / "admin").exists()
    calls = (panel.directory / "calls").read_text().splitlines()
    assert calls == [
        "am broadcast --include-stopped-packages "
        f"-n {PACKAGE}/{PACKAGE}.platform.ReleaseDeviceAdminReceiver"
    ]

    # Idempotent repeat once released: no broadcast and no dpm call.
    (panel.directory / "calls").unlink()
    result = await device_setup.async_attempt(
        hass, panel.entry, panel.coordinator, refresh=True
    )
    assert result is not None
    assert not (panel.directory / "admin").exists()
    assert not (panel.directory / "calls").exists()


async def test_shell_release_failure_warns_without_blocking_setup(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An unneeded admin that refuses release warns and still settles setup."""
    _install_shell_standin(monkeypatch, panel, panel.directory)
    monkeypatch.setattr(
        HaPaneldClient,
        "async_get_status",
        AsyncMock(return_value=_status_with(admin_active=True, admin_required=False)),
    )
    panel.state.health = replace(panel.state.health, setup_complete=True)
    panel.state.refuse_release = True
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    (panel.directory / "admin").touch()

    with caplog.at_level("WARNING"):
        result = await device_setup.async_attempt(
            hass, panel.entry, panel.coordinator, refresh=True
        )
    assert result == {
        "did": DID,
        "package": PACKAGE,
        "version_code": 1,
        "root": False,
    }
    assert panel.state.vendor_passes == 1
    assert "could not confirm release of an unneeded device admin" in caplog.text
    assert "admin still listed" in caplog.text
    assert device_setup.attempt_details(hass, panel.entry.entry_id) is None


async def test_shell_release_unknown_dumpsys_preserves_unknown_and_warns(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Failed dumpsys readback during shell release stays unknown and warns."""
    _install_shell_standin(monkeypatch, panel, panel.directory)
    monkeypatch.setattr(
        HaPaneldClient,
        "async_get_status",
        AsyncMock(return_value=_status_with(admin_active=False, admin_required=False)),
    )
    panel.state.health = replace(panel.state.health, setup_complete=True)
    panel.state.dumpsys_status = 1
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")

    with caplog.at_level("WARNING"):
        result = await device_setup.async_attempt(
            hass, panel.entry, panel.coordinator, refresh=True
        )
    assert result == {
        "did": DID,
        "package": PACKAGE,
        "version_code": 1,
        "root": False,
    }
    assert panel.state.vendor_passes == 1
    assert "could not confirm release of an unneeded device admin" in caplog.text
    assert "admin readback unknown" in caplog.text
    assert device_setup.attempt_details(hass, panel.entry.entry_id) is None


@pytest.mark.parametrize(
    "status_factory",
    [
        lambda: _status_with(admin_active=False, admin_required=True),
        lambda: _status_with(profile_id="meta-portal"),
        lambda: _status_with(profile_id="shelly-wall-display-x2i"),
        lambda: _status_with(
            admin_active=False, admin_required=True, profile_id="nspanel-pro"
        ),
    ],
    ids=[
        "app-reports-true",
        "profile-fallback-portal",
        "profile-fallback-shelly",
        "app-overrides-profile-true",
    ],
)
async def test_shell_setup_claims_admin_when_screen_off_can_use_it(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    status_factory: Any,
) -> None:
    """When screen-off can use admin, shell setup claims it via dpm."""
    _install_shell_standin(monkeypatch, panel, panel.directory)
    monkeypatch.setattr(
        HaPaneldClient,
        "async_get_status",
        AsyncMock(return_value=status_factory()),
    )
    panel.state.health = replace(panel.state.health, setup_complete=True)
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")

    result = await device_setup.async_attempt(
        hass, panel.entry, panel.coordinator, refresh=True
    )
    assert result is not None
    assert (panel.directory / "admin").exists()
    assert (panel.directory / "calls").read_text().splitlines() == [
        f"dpm set-active-admin {PACKAGE}/{PACKAGE}.platform.PanelDeviceAdminReceiver"
    ]


@pytest.mark.parametrize(
    ("needs_admin", "expected_verb"),
    [
        (False, "PA_OBSERVE"),
        (True, "PA_ADMIN"),
    ],
    ids=["not-needed-skips-pa-admin", "needed-runs-pa-admin"],
)
async def test_typed_helper_route_claims_only_when_admin_is_needed(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    needs_admin: bool,
    expected_verb: str,
) -> None:
    """Helper-routed setup skips PA_ADMIN and reads HOME via PA_OBSERVE move."""
    commands = FakeCommands(
        {
            "PA_IDENTITY": {"uid": "0", "su": "absent"},
            "PA_ADMIN": {
                "admin": "active",
                "home": f"{PACKAGE}/.DashboardActivity",
            },
            "PA_OBSERVE": {
                "legacy": "absent",
                "new": "present",
                "shelly": "absent",
                "home": f"{PACKAGE}/.DashboardActivity",
                "firmware": "",
            },
            "PA_VENDOR": {"device": "other", "converged": "1"},
        }
    )
    target = _target(commands)
    monkeypatch.setattr(local_adb, "async_target", AsyncMock(return_value=target))
    vendor_mock = AsyncMock()
    set_everywhere(monkeypatch, install_adb, "_async_vendor_setup", vendor_mock)
    monkeypatch.setattr(
        HaPaneldClient,
        "async_get_status",
        AsyncMock(
            return_value=_status_with(
                admin_active=needs_admin, admin_required=needs_admin
            )
        ),
    )
    panel.state.health = replace(panel.state.health, setup_complete=True)

    result = await device_setup.async_attempt(
        hass, panel.entry, panel.coordinator, refresh=True
    )
    assert result == {
        "did": DID,
        "package": PACKAGE,
        "version_code": 1,
        "root": True,
    }
    verbs = [verb for verb, _ in commands.calls]
    assert expected_verb in verbs
    if not needs_admin:
        assert "PA_ADMIN" not in verbs
        assert ("PA_OBSERVE", ("move",)) in commands.calls
    else:
        assert "PA_OBSERVE" not in verbs
    # Vendor setup still runs when HOME belongs to the app, even without admin.
    assert vendor_mock.await_count == 1


async def test_pending_assignment_or_intent_never_overrides_confirmed_active_portal(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pending brightness-zero assignment/intent cannot drop live Meta Portal admin."""
    from custom_components.panel_assistant.profile_library import _profile

    library = ProfileLibrary(hass)
    await library.async_load()
    hass.data.setdefault(DOMAIN, {})[DATA_PROFILES] = library

    portal_stock = next(p for p in library._stock if p["ref"]["id"] == "meta-portal")
    pending_yaml = (
        "schema: 2\n"
        "id: custom-portal-dim\n"
        'version: "1.0.0"\n'
        "display_name: Custom Portal Dim\n"
        "hardware:\n"
        "  screen_off: brightness-zero\n"
    )
    pending_profile = _profile(pending_yaml, "custom")
    library._custom.append(pending_profile)
    library._heads["custom-portal-dim"] = pending_profile["key"]
    library._members[pending_profile["key"]] = "custom-portal-dim"
    library._catalogs[panel.entry.entry_id] = {
        "active": {"ref": portal_stock["ref"]},
        "activation": {"state": "active"},
    }
    library._assignments.append(
        {
            "scope": "panel",
            "target": panel.entry.entry_id,
            "key": pending_profile["key"],
            "profile_id": "custom-portal-dim",
        }
    )
    library._intents[panel.entry.entry_id] = {"yaml": pending_yaml}

    status = _status_with(profile_id="meta-portal")
    assert device_setup._needs_device_admin(hass, panel.entry.entry_id, status) is True

    _install_shell_standin(monkeypatch, panel, panel.directory)
    monkeypatch.setattr(
        HaPaneldClient, "async_get_status", AsyncMock(return_value=status)
    )
    panel.state.health = replace(panel.state.health, setup_complete=True)
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")

    result = await device_setup.async_attempt(
        hass, panel.entry, panel.coordinator, refresh=True
    )
    assert result is not None
    assert (panel.directory / "admin").exists()
    assert (panel.directory / "calls").read_text().splitlines() == [
        f"dpm set-active-admin {PACKAGE}/{PACKAGE}.platform.PanelDeviceAdminReceiver"
    ]


async def test_confirmed_active_custom_profile_and_uncertainty_rules(
    hass: HomeAssistant,
) -> None:
    """Only confirmed active YAML skips admin; applying or uncertain stays safe."""
    from custom_components.panel_assistant.profile_library import _profile

    library = ProfileLibrary(hass)
    await library.async_load()
    hass.data.setdefault(DOMAIN, {})[DATA_PROFILES] = library

    su_yaml = (
        "schema: 2\n"
        "id: custom-panel\n"
        'version: "1.0.0"\n'
        "display_name: Custom Panel\n"
        "hardware:\n"
        "  screen_off: su-blpower\n"
    )
    a11y_yaml = su_yaml.replace("su-blpower", "accessibility-lock")
    su_profile = _profile(su_yaml, "custom")
    a11y_profile = _profile(a11y_yaml, "custom")
    library._custom.extend([su_profile, a11y_profile])

    # Pending intent alone (no confirmed catalog) stays safe (True).
    library._intents["entry-custom"] = {"yaml": su_yaml}
    assert (
        device_setup._needs_device_admin(hass, "entry-custom", PanelStatus(0, 0))
        is True
    )

    # Confirmed active custom su-blpower profile skips admin.
    library._catalogs["entry-custom"] = {
        "active": {"ref": su_profile["ref"]},
        "activation": {"state": "active"},
    }
    assert (
        device_setup._needs_device_admin(
            hass, "entry-custom", _status_with(profile_id="custom-panel")
        )
        is False
    )

    # Applying (unproven) activation stays safe (True).
    library._catalogs["entry-custom"]["activation"] = {"state": "applying"}
    assert (
        device_setup._needs_device_admin(
            hass, "entry-custom", _status_with(profile_id="custom-panel")
        )
        is True
    )

    # Uncertain catalog stays safe (True).
    library._catalogs["entry-custom"]["activation"] = {"state": "active"}
    library._catalog_uncertain["entry-custom"] = {"reason": "stale"}
    assert (
        device_setup._needs_device_admin(
            hass, "entry-custom", _status_with(profile_id="custom-panel")
        )
        is True
    )
    library._catalog_uncertain.pop("entry-custom")

    # Mismatched live profile_id vs cached catalog active ref stays safe (True).
    assert (
        device_setup._needs_device_admin(
            hass, "entry-custom", _status_with(profile_id="meta-portal")
        )
        is True
    )

    # Confirmed active accessibility-lock profile requires admin (True).
    library._catalogs["entry-custom"]["active"] = {"ref": a11y_profile["ref"]}
    assert (
        device_setup._needs_device_admin(
            hass, "entry-custom", _status_with(profile_id="custom-panel")
        )
        is True
    )

    # Custom profile shadowing a stock id with no confirmed catalog stays safe (True).
    override_nspanel = _profile(
        su_yaml.replace("custom-panel", "nspanel-pro").replace(
            "su-blpower", "screen-timeout"
        ),
        "custom",
    )
    library._custom.append(override_nspanel)
    assert (
        device_setup._needs_device_admin(
            hass, "entry-uncatalogued", _status_with(profile_id="nspanel-pro")
        )
        is True
    )


async def test_stale_cached_catalog_behind_recorded_inventory_keeps_admin(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stale cached brightness-zero at rev 7 behind inventory rev 8 keeps admin."""
    from custom_components.panel_assistant import transport_sessions
    from custom_components.panel_assistant.profile_library import _profile
    from custom_components.panel_assistant.transport_sessions import async_get_sessions

    _prepare(panel, "updated_elsewhere")
    entry = panel.entry
    await _set_up(hass, entry)
    connected = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, MANAGED
    )
    try:
        session = async_get_sessions(hass).get(entry.entry_id)
        assert session is not None
        library = hass.data[DOMAIN][DATA_PROFILES]
        assert isinstance(library, ProfileLibrary)

        dim_yaml = (
            "schema: 2\n"
            "id: custom-portal\n"
            'version: "1.0.0"\n'
            "display_name: Custom Portal\n"
            "hardware:\n"
            "  screen_off: brightness-zero\n"
        )
        timeout_yaml = dim_yaml.replace('"1.0.0"', '"1.0.1"').replace(
            "brightness-zero", "screen-timeout"
        )
        dim_profile = _profile(dim_yaml, "custom")
        timeout_profile = _profile(timeout_yaml, "custom")
        library._custom.extend([dim_profile, timeout_profile])
        library._heads["custom-portal"] = timeout_profile["key"]
        library._members[dim_profile["key"]] = "custom-portal"
        library._members[timeout_profile["key"]] = "custom-portal"

        rev7_catalog = {
            "catalog_revision": 7,
            "profiles": [],
            "selection": {"mode": "pinned", "ref": dim_profile["ref"]},
            "active": {
                "ref": dim_profile["ref"],
                "origin": "imported",
                "schema": 2,
                "compatible": True,
            },
            "activation": {
                "state": "active",
                "generation": 7,
                "previous": None,
                "desired": None,
            },
            "rollback_ref": None,
            "rollback_auto": False,
            "issues": [],
        }
        library._catalogs[entry.entry_id] = rev7_catalog
        status = _status_with(profile_id="custom-portal")
        assert device_setup._needs_device_admin(hass, entry.entry_id, status) is False

        # Prepare a mutation at rev 7, then record a complete rev 8 screen-timeout
        # inventory. Recording clears _catalog_uncertain without updating _catalogs.
        epoch = library.begin_catalog_request(session, mutation=True)
        assert epoch is not None
        await library.async_prepare_catalog_mutation(
            session, expected_catalog_revision=7, mutation_epoch=epoch
        )
        assert entry.entry_id in library._catalog_uncertain
        assert device_setup._needs_device_admin(hass, entry.entry_id, status) is True
        library.end_catalog_request(session, mutation=True, mutation_epoch=epoch)

        rev8_catalog = {
            "catalog_revision": 8,
            "profiles": [],
            "selection": {"mode": "pinned", "ref": timeout_profile["ref"]},
            "active": {
                "ref": timeout_profile["ref"],
                "origin": "imported",
                "schema": 2,
                "compatible": True,
            },
            "activation": {
                "state": "active",
                "generation": 8,
                "previous": None,
                "desired": None,
            },
            "rollback_ref": None,
            "rollback_auto": False,
            "issues": [],
        }
        read_epoch = library.begin_catalog_request(session, mutation=False)
        assert (
            await library.async_record_catalog(
                session, rev8_catalog, inventory_epoch=read_epoch
            )
            is True
        )
        library.end_catalog_request(session, mutation=False, mutation_epoch=read_epoch)
        assert entry.entry_id not in library._catalog_uncertain
        assert library._catalogs[entry.entry_id]["catalog_revision"] == 7
        assert library._catalog_observations[entry.entry_id]["revision"] == 8

        # Cached rev 7 lags observation rev 8: must NOT flip back to False or release.
        assert device_setup._needs_device_admin(hass, entry.entry_id, status) is True

        _install_shell_standin(monkeypatch, panel, panel.directory)
        monkeypatch.setattr(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=status)
        )
        panel.state.health = replace(panel.state.health, setup_complete=True)
        (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
        (panel.directory / "admin").touch()
        # This panel leaves the status read unanswered; do not wait its full 10 s.
        monkeypatch.setattr(transport_sessions, "MANAGE_TIMEOUT", 0.2)
        result = await device_setup.async_attempt(
            hass, entry, entry.runtime_data.coordinator, refresh=True
        )
        assert result is not None
        assert (panel.directory / "admin").exists()
        assert not (panel.directory / "calls").exists()

        # Once _catalogs catches up to rev 8, the confirmed rev 8 profile governs.
        library._catalogs[entry.entry_id] = rev8_catalog
        assert device_setup._needs_device_admin(hass, entry.entry_id, status) is True
        library._catalogs[entry.entry_id] = {
            **rev8_catalog,
            "active": {
                "ref": dim_profile["ref"],
                "origin": "imported",
                "schema": 2,
                "compatible": True,
            },
        }
        assert device_setup._needs_device_admin(hass, entry.entry_id, status) is False

        # Read-pending and load-error markers also fail safe to True.
        library._catalog_read_pending[entry.entry_id] = {"did": session.did}
        assert device_setup._needs_device_admin(hass, entry.entry_id, status) is True
        library._catalog_read_pending.pop(entry.entry_id)
        library._load_error = True
        assert device_setup._needs_device_admin(hass, entry.entry_id, status) is True
        library._load_error = False
    finally:
        await connected.client.close()
        await hass.config_entries.async_unload(entry.entry_id)


async def test_native_completion_settles_only_when_admin_matches_requirement(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A panel that needs no admin settles once inactive, not while still active."""
    _prepare(panel, "updated_elsewhere")
    entry = panel.entry
    monkeypatch.setattr(
        HaPaneldClient,
        "async_get_status",
        AsyncMock(return_value=_status_with(admin_active=False, admin_required=False)),
    )
    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_UPDATE},
    )
    await _set_up(hass, entry)
    assert _owed(entry) == device_setup.OWED_UPDATE
    assert _issue(hass, entry) is not None

    connected = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, MANAGED
    )
    coordinator = entry.runtime_data.coordinator
    health = SESSION_HEALTH.format(vc=panel.state.health.version_code, pending=0)
    body = json.loads(STATUS_BODY)
    # Still holding an unneeded admin: must NOT settle natively yet.
    body["device_setup"] = {
        "admin_active": True,
        "admin_required": False,
        "vendor_setup_required": False,
    }

    async def respond() -> None:
        while True:
            message = await _receive(connected.client)
            event = message.get("event", {})
            if event.get("kind") != "manage" or event.get("op") != "snapshot":
                continue
            await connected.reply(
                event, "applied", result={"health": health, "status": json.dumps(body)}
            )

    responder = asyncio.create_task(respond())
    try:
        await coordinator.async_refresh()
        assert _owed(entry) == device_setup.OWED_UPDATE
        assert _issue(hass, entry) is not None
        assert coordinator.data.status.device_admin_active is True
        assert coordinator.data.status.device_admin_required is False

        # Once the unneeded admin is released, the owed pass settles natively.
        body["device_setup"]["admin_active"] = False
        await coordinator.async_refresh()
        assert CONF_DEVICE_SETUP_OWED not in entry.data
        assert _issue(hass, entry) is None
        assert coordinator.data.status.device_admin_active is False
        assert coordinator.data.status.device_admin_required is False
        assert sent == []
    finally:
        responder.cancel()
        with suppress(asyncio.CancelledError):
            await responder
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("setup_payload", "expected"),
    [
        (
            {
                "admin_active": False,
                "admin_required": False,
                "vendor_setup_required": False,
            },
            {"active": False, "required": False},
        ),
        (
            {
                "admin_active": True,
                "admin_required": True,
                "vendor_setup_required": True,
            },
            {"active": True, "required": True},
        ),
        (None, {"active": None, "required": None}),
    ],
    ids=["inactive-not-needed", "active-required", "unreported"],
)
async def test_diagnostics_download_reports_device_admin_state(
    hass: HomeAssistant,
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    setup_payload: dict[str, Any] | None,
    expected: dict[str, bool | None],
) -> None:
    """Download diagnostics surfaces device admin active/required state."""
    body = json.loads(STATUS_BODY)
    if setup_payload is not None:
        body["device_setup"] = setup_payload
    parsed_status = parse_status_response(json.dumps(body))
    monkeypatch.setattr(
        HaPaneldClient,
        "async_get_health",
        AsyncMock(
            return_value=PanelHealth(
                "1.1.0",
                "panel",
                "93312",
                "cfg",
                discovery_id=DID,
                package=PACKAGE,
                version_code=93312,
                setup_complete=True,
                home_pending_known=True,
            )
        ),
    )
    monkeypatch.setattr(
        HaPaneldClient,
        "async_get_status",
        AsyncMock(return_value=parsed_status),
    )
    assert await async_setup_component(hass, "diagnostics", {})
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Panel",
        data={
            CONF_ADDRESS: "192.168.1.20",
            CONF_DEVICE_SETUP: {"did": DID, "package": PACKAGE, "version_code": 93312},
        },
        unique_id=DID,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    client = await hass_client()
    response = await client.get(f"/api/diagnostics/config_entry/{entry.entry_id}")
    assert response.status == HTTPStatus.OK
    payload = await response.json()
    assert payload["data"]["status"]["device_admin"] == expected


async def test_refresh_to_admin_profile_during_setup_keeps_force_lock(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A profile switch refreshed during ADB setup must never release force-lock."""
    _prepare(panel, "updated_elsewhere")
    panel.state.health = replace(
        panel.state.health, version="1.1.0-rc1", version_code=93000
    )
    _install_shell_standin(monkeypatch, panel, panel.directory)
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    admin = panel.directory / "admin"
    admin.touch()
    status = AsyncMock(return_value=_status_with(profile_id="generic"))
    monkeypatch.setattr(HaPaneldClient, "async_get_status", status)

    entry = panel.entry
    await _set_up(hass, entry)
    try:
        coordinator = entry.runtime_data.coordinator
        actual_identity_root = install_adb._async_identity_root

        async def observe(*args: Any, **kwargs: Any) -> Any:
            result = await actual_identity_root(*args, **kwargs)
            assert coordinator.data.status.webview.profile_id == "generic"
            status.return_value = _status_with(profile_id="meta-portal")
            await coordinator.async_refresh()
            assert coordinator.last_update_success
            assert coordinator.data.status.webview.profile_id == "meta-portal"
            return result

        set_everywhere(monkeypatch, install_adb, "_async_identity_root", observe)
        device_setup.async_request(hass, entry, device_setup.OWED_UPDATE)
        await hass.async_block_till_done(wait_background_tasks=True)

        for _ in range(3):
            panel.state.now += 3601
            await coordinator.async_refresh()
            assert coordinator.last_update_success
        await hass.async_block_till_done(wait_background_tasks=True)

        calls = panel.directory / "calls"
        recorded = calls.read_text() if calls.exists() else ""
        assert "ReleaseDeviceAdminReceiver" not in recorded
        assert entry.data[CONF_DEVICE_SETUP]["version_code"] == 93000
        assert CONF_DEVICE_SETUP_OWED not in entry.data
        assert _issue(hass, entry) is None
        assert admin.exists()
    finally:
        await hass.config_entries.async_unload(entry.entry_id)


async def test_post_release_refresh_to_admin_profile_retries_and_reclaims_admin(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If the panel switches to an admin profile during release, retry and reclaim."""
    _prepare(panel, "updated_elsewhere")
    panel.state.health = replace(
        panel.state.health, version="1.1.0-rc1", version_code=93000
    )
    _install_shell_standin(monkeypatch, panel, panel.directory)
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    admin = panel.directory / "admin"
    admin.touch()
    status = AsyncMock(return_value=_status_with(profile_id="generic"))
    monkeypatch.setattr(HaPaneldClient, "async_get_status", status)
    monkeypatch.setattr(device_setup, "SETUP_RETRY_SECONDS", 0)

    actual_release = device_setup.async_admin_release
    release_calls = 0

    async def release_then_switch(*args: Any, **kwargs: Any) -> Any:
        nonlocal release_calls
        release_calls += 1
        result = await actual_release(*args, **kwargs)
        # Panel switches to meta-portal before post-write status readback.
        status.return_value = _status_with(profile_id="meta-portal")
        return result

    monkeypatch.setattr(device_setup, "async_admin_release", release_then_switch)

    entry = panel.entry
    await _set_up(hass, entry)
    try:
        device_setup.async_request(hass, entry, device_setup.OWED_UPDATE)
        await hass.async_block_till_done(wait_background_tasks=True)

        calls = (panel.directory / "calls").read_text()
        assert release_calls == 1
        assert "ReleaseDeviceAdminReceiver" in calls
        assert "dpm set-active-admin" in calls
        assert entry.data[CONF_DEVICE_SETUP]["version_code"] == 93000
        assert CONF_DEVICE_SETUP_OWED not in entry.data
        assert _issue(hass, entry) is None
        assert admin.exists()
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
