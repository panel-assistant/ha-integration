"""An install finishes beside whatever app the owner keeps as the home screen.

A Shelly display settles its vendor app before the installed app is accepted.
That step used to refuse every home screen but this app's own or Android's
chooser, so a panel that keeps another launcher failed on every try. Here the
real executor runs the real grant and settlement programs against one stand-in
panel, whose status answers as the app's does.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.panel_assistant import adb_protocol, install_adb
from custom_components.panel_assistant import install_executor as executor_module
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.install_executor import (
    FinalizationOutcome,
    InstallExecutor,
)
from custom_components.panel_assistant.install_jobs import (
    InstallJobManager,
    InstallPhase,
    InstallResultCode,
)
from custom_components.panel_assistant.status import PanelStatus

from .install_executor_harness import (  # noqa: F401 - shared autouse Store fixture
    Harness,
    artifact,
    create_job,
    emulate_home_assistant_store_file,
)
from .test_install_setup_foreground import (
    _app_panel,
    _AppPanel,
    _finalize,
    _stored_job,
)
from .test_vendor_display_settlement import run_settlement

VENDOR_HOME = "cloud.shelly.stargate/.activities.SplashActivity"
OTHER_HOME = "com.example.kiosk/.HomeActivity"
CHOOSER = "android/com.android.internal.app.ResolverActivity"


class _ShellyPanel(_AppPanel):
    """Adds the installed file, the vendor's program and what is in front.

    ``activity`` is the vendor app's: ``resumed`` means it covers this app.
    """

    async def streaming_shell(
        self, command: str, **kwargs: Any
    ) -> AsyncIterator[bytes]:
        match = re.search(r"HAPANELD_([A-Z_]+?)_BEGIN:([0-9a-f]{32})", command)
        if match is not None and match.group(1) == "VENDOR_DISPLAY_SETTLEMENT":
            self.commands.append(command)
            yield run_settlement(self.state, command)
            return
        if match is not None and match.group(1) == "LAUNCH":
            covered = (self.state / "vendor.covers").exists()
            (self.state / "activity").write_text("resumed\n" if covered else "paused\n")
        async for chunk in super().streaming_shell(command, **kwargs):
            yield chunk


def _shelly_panel(
    monkeypatch: pytest.MonkeyPatch, state: Path, *, home: str, deferred: bool
) -> Harness:
    """A Shelly display whose home screen is another app and stays that app.

    ``deferred`` is a first setup, which leaves HOME to the owner. Otherwise
    setup is complete and Android refuses the claim, as a vendor that pins its
    own launcher makes it.
    """
    harness = _app_panel(monkeypatch, state, setup_complete=not deferred)
    harness.installed_bytes = artifact().apk_size
    (state / "home").write_text(f"{home}\n")
    (state / "refuse.home").touch()
    for name, value in (
        ("pid", "100"),
        ("clock", "0"),
        ("activity", "paused"),
        ("app", "running"),
    ):
        (state / name).write_text(f"{value}\n")
    (state / "proc/100").mkdir(parents=True)
    (state / "pending").touch()

    async def installed_size(*_args: Any, **_kwargs: Any) -> int:
        return artifact().apk_size

    monkeypatch.setattr(
        install_adb, "_async_installed_artifact_size_on_device", installed_size
    )
    monkeypatch.setattr(
        executor_module,
        "async_settle_vendor_display",
        install_adb.async_settle_vendor_display,
    )
    monkeypatch.setattr(
        adb_protocol, "AdbDeviceAsync", lambda *_args, **_kwargs: _ShellyPanel(state)
    )

    class AppStatusClient(executor_module.HaPaneldClient):  # type: ignore[misc]
        async def async_get_status(
            self, *, home_proof: bool = False, setup_foreground: bool = False
        ) -> PanelStatus:
            # SystemController.homeUiProof: another launcher is the owner's
            # choice, so only what is in front decides.
            assert home_proof
            harness.setup_foreground_requests.append(setup_foreground)
            if (state / "activity").read_text().strip() == "resumed":
                answer = ("blocked", "dashboard_background")
            elif deferred:
                answer = ("setup", "admin_foreground")
            else:
                answer = ("ready", "dashboard_foreground")
            return PanelStatus(
                warning_count=0,
                capability_count=0,
                home_ui={
                    "state": answer[0],
                    "reason": answer[1],
                    "evidence": "lifecycle",
                },
            )

    monkeypatch.setattr(executor_module, "HaPaneldClient", AppStatusClient)
    return harness


@pytest.mark.parametrize("deferred", [True, False], ids=["first-setup", "claimed"])
@pytest.mark.parametrize("home", [VENDOR_HOME, OTHER_HOME], ids=["vendor", "other"])
async def test_an_install_finishes_beside_another_home_screen(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    home: str,
    deferred: bool,
) -> None:
    harness = _shelly_panel(monkeypatch, tmp_path, home=home, deferred=deferred)
    manager = InstallJobManager(hass)
    receipt = await create_job(manager)

    completed = await InstallExecutor(hass, manager).async_wait(receipt.job_id)

    assert completed.result_subcode is None
    assert completed.phase is InstallPhase.HEALTHY_UNCLAIMED
    assert completed.home_claim_deferred is deferred
    # The vendor's pending restart was used up, and the app is in front after it.
    assert not (tmp_path / "pending").exists()
    assert (tmp_path / "activity").read_text().strip() == "paused"
    assert harness.setup_foreground_requests == [deferred, deferred]
    assert (tmp_path / "home").read_text().strip() == home
    launcher = home.partition("/")[0]
    assert completed.home_launcher == launcher
    assert _stored_job(hass_storage, receipt.job_id)["home_launcher"] == launcher

    assert await _finalize(hass, receipt.job_id) is FinalizationOutcome.VERIFIED


@pytest.mark.parametrize("deferred", [True, False], ids=["first-setup", "claimed"])
async def test_a_finished_install_is_refused_if_the_app_is_covered_when_it_is_added(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    deferred: bool,
) -> None:
    """The check that adds the panel reads the stored install, after a restart too."""
    _shelly_panel(monkeypatch, tmp_path, home=VENDOR_HOME, deferred=deferred)
    manager = InstallJobManager(hass)
    receipt = await create_job(manager)
    completed = await InstallExecutor(hass, manager).async_wait(receipt.job_id)
    assert completed.phase is InstallPhase.HEALTHY_UNCLAIMED
    (tmp_path / "activity").write_text("resumed\n")

    outcome = await _finalize(hass, receipt.job_id)

    assert outcome is FinalizationOutcome.RECOVERY_REQUIRED
    refused = await InstallJobManager(hass).async_get(receipt.job_id)
    assert refused.result_subcode == "home_ui:not_ready"
    assert refused.home_launcher == "cloud.shelly.stargate"


@pytest.mark.parametrize(
    ("home", "deferred", "launches"),
    [
        (VENDOR_HOME, True, 3),
        (VENDOR_HOME, False, 2),
        (VENDOR_HOME, False, 1),
        (CHOOSER, True, 3),
        (CHOOSER, False, 2),
    ],
    ids=[
        "first-setup",
        "claimed",
        "before-settling",
        "home-taken-while-settling",
        "claimed-home-taken-while-settling",
    ],
)
async def test_an_app_the_other_launcher_covers_still_fails_and_names_it(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    home: str,
    deferred: bool,
    launches: int,
) -> None:
    """Settling is not success: the app must be in front, and the owner told.

    A first setup is started once more before it gives up. One launch means the
    app was covered from the start, so nothing was settled.
    """
    harness = _shelly_panel(monkeypatch, tmp_path, home=home, deferred=deferred)
    settle = install_adb.async_settle_vendor_display

    async def then_cover(*args: Any, **kwargs: Any) -> str:
        outcome = await settle(*args, **kwargs)
        (tmp_path / "vendor.covers").touch()
        (tmp_path / "home").write_text(f"{VENDOR_HOME}\n")
        return outcome

    monkeypatch.setattr(executor_module, "async_settle_vendor_display", then_cover)
    if launches == 1:
        (tmp_path / "vendor.covers").touch()
    assert await async_setup_component(hass, DOMAIN, {})
    manager = InstallJobManager(hass)
    receipt = await create_job(manager)

    completed = await InstallExecutor(hass, manager).async_wait(receipt.job_id)
    await hass.async_block_till_done()

    assert len(harness.app_launches) == launches
    assert completed.phase is InstallPhase.RECOVERY_REQUIRED
    assert completed.result_code is InstallResultCode.VERIFICATION_REQUIRED
    assert completed.result_subcode == "home_ui:not_ready"
    assert completed.home_launcher == "cloud.shelly.stargate"
    [issue] = [
        issue
        for (domain, _), issue in ir.async_get(hass).issues.items()
        if domain == DOMAIN
    ]
    assert issue.translation_key == "installer_failure_verification_required"
    client = await hass_client()
    response = await client.post(
        "/api/repairs/issues/fix",
        json={"handler": DOMAIN, "issue_id": issue.issue_id},
    )
    menu = await response.json()
    assert (
        "home screen is another app: cloud.shelly.stargate"
        in (menu["description_placeholders"]["launcher_guidance"])
    )


@pytest.mark.parametrize(
    ("settles", "launches", "subcode"),
    [(True, 3, "home_ui:not_ready"), (False, 2, "display_settlement:pause")],
    ids=["settled", "settling-fails"],
)
async def test_a_home_screen_only_the_setup_retry_met_is_named(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    settles: bool,
    launches: int,
    subcode: str,
) -> None:
    """The vendor takes HOME just before the last launch, over a covered app."""
    harness = _shelly_panel(monkeypatch, tmp_path, home=CHOOSER, deferred=True)
    start = executor_module.async_start_installed_app
    settle = install_adb.async_settle_vendor_display

    async def then_take_home(*args: Any, **kwargs: Any) -> install_adb.AppLaunch:
        launch = await start(*args, **kwargs)
        if len(harness.app_launches) == launches - 1:
            (tmp_path / "home").write_text(f"{VENDOR_HOME}\n")
        return launch

    async def then_cover(*args: Any, **kwargs: Any) -> str:
        if not settles:
            raise install_adb.DisplaySettlementError("pause")
        outcome = await settle(*args, **kwargs)
        (tmp_path / "vendor.covers").touch()
        return outcome

    monkeypatch.setattr(executor_module, "async_start_installed_app", then_take_home)
    monkeypatch.setattr(executor_module, "async_settle_vendor_display", then_cover)
    if not settles:
        (tmp_path / "vendor.covers").touch()
    manager = InstallJobManager(hass)
    receipt = await create_job(manager)

    completed = await InstallExecutor(hass, manager).async_wait(receipt.job_id)

    assert len(harness.app_launches) == launches
    assert completed.phase is InstallPhase.RECOVERY_REQUIRED
    assert completed.result_subcode == subcode
    assert completed.home_launcher == "cloud.shelly.stargate"
