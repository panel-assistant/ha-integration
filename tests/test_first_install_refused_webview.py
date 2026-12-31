"""A first install of a panel whose WebView is too old and refuses its update.

The panel answers as the NSPanel Pro in support report PA-786590 did: Android
8.1, ``signer_mismatch``, and a dashboard its WebView cannot open. Its setup
ends only once the dashboard has opened, so only the build with its own browser
engine can finish it. The network tests drive the real config flow and
executor, the USB test the real registration flow; the panel, ADB and the
download are stand-ins.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir

from custom_components.panel_assistant import (
    install_adb,
    install_executor,
    renderer_switch,
)
from custom_components.panel_assistant.adb_protocol import (
    AdbInstallTarget,
    AdbPreflight,
    AdbRootMode,
    InstallAdbError,
    InstallAdbErrorCode,
    InstallDescriptor,
    InstallOutcome,
    LaunchOutcome,
)
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.client import HaPaneldClient, PanelSetupState
from custom_components.panel_assistant.const import DOMAIN, SOURCE_USB_INSTALL
from custom_components.panel_assistant.install_adb import AppLaunch
from custom_components.panel_assistant.install_jobs import (
    InstallPhase,
    async_get_install_job_manager,
)
from custom_components.panel_assistant.install_network import PinnedPanelTarget
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
)
from custom_components.panel_assistant.release import ReleaseArtifact, _gecko_name
from custom_components.panel_assistant.status import PanelStatus
from custom_components.panel_assistant.webview import parse_webview

from .install_adb_fakes import (  # noqa: F401 - signer and target are fixtures
    _COMMAND_FRAME,
    APK_BYTES,
    APK_SHA256,
    FakePanel,
    _installed_package_output,
    _preflight_output,
    _write_private_apk,
    signer,
    target,
)
from .install_executor_harness import Harness, artifact, run_job, seed_phase
from .install_executor_harness import target as seeded_target
from .test_first_setup_dialogs import _start_first_install
from .test_install_unfinished import (  # noqa: F401 - shared autouse fixtures
    FLOW,
    HEALTH,
    PANEL_DID,
    SEEDED_IP,
    _app_answers,
    emulate_home_assistant_store_file,
    harness,
    install_release_catalog,
    pins,
)

SIZE = 200 * 1024 * 1024
STOCK_SIGNER = "e" * 64
GOOD_WEBVIEW = "141.0.7390.122"


def _descriptor(**changes: Any) -> InstallDescriptor:
    fields = asdict(artifact())
    names = InstallDescriptor.__dataclass_fields__
    values = {name: fields[name] for name in names if name in fields}
    return InstallDescriptor(
        **{**values, "schema": fields["descriptor_schema"]} | changes
    )


GECKO_NAME = _gecko_name("v0.1.0", "arm64-v8a")
GECKO = ReleaseArtifact(
    tag="v0.1.0",
    version="0.1.0",
    apk_name=GECKO_NAME,
    apk_url="https://example.invalid/gecko.apk",
    sha256="9" * 64,
    descriptor=_descriptor(
        apk_name=GECKO_NAME,
        apk_size=SIZE,
        apk_sha256="9" * 64,
        supported_abis=("arm64-v8a",),
    ),
    protocol_min=5,
    protocol_max=5,
)
RELEASE = replace(
    GECKO,
    renderer="webview",
    apk_name=artifact().apk_name,
    sha256=artifact().apk_sha256,
    descriptor=_descriptor(),
    variants=(GECKO,),
)


@dataclass
class Panel:
    """The installed app, and which build of it the panel runs."""

    reason: str = "signer_mismatch"
    space: int = 4 * SIZE
    webview_version: str = "83.0.4103.120"
    # A replaced WebView can keep the package version of the one before.
    package_version: str | None = None
    # Reads of the WebView before its engine says its version.
    engine_silent_reads: int = 0
    engine: str | None = None
    bridge_available: bool = False
    questions_answered: bool = False
    install_error: InstallAdbError | None = None
    outcome: InstallOutcome = InstallOutcome.INSTALLED

    def __post_init__(self) -> None:
        self.installed: list[str] = []
        self.installer_phase: InstallPhase | None = None

    def webview(self) -> dict[str, Any]:
        silent = self.engine_silent_reads > 0
        self.engine_silent_reads -= silent
        return {
            "schema": 1,
            "supported": True,
            "eligible": False,
            "reason": self.reason,
            "profile_id": "nspanel-pro",
            "android_sdk": 27,
            "provider": {
                "package": "com.android.webview",
                "version_name": self.package_version or self.webview_version,
                "engine_version": None if silent else self.webview_version,
                "signer_sha256": [STOCK_SIGNER],
            },
            "candidate": {"sha256": "c" * 64},
            "transaction": None,
            "renderer": self.engine and {"engine": self.engine, "version": "162.0"},
        }

    @property
    def set_up(self) -> bool:
        """Setup ends once the dashboard opened, which an old WebView never does."""
        return (
            self.engine is not None
            or self.reason == "current"
            or self.webview_version == GOOD_WEBVIEW
        )

    async def update(
        self, _target: Any, _signer: Any, descriptor: Any, _path: Any, **options: Any
    ) -> InstallOutcome:
        if self.install_error is not None:
            raise self.install_error
        await options["before_install"]()
        if self.outcome is InstallOutcome.INSTALLED:
            self.installed.append(descriptor.apk_sha256)
            self.engine = "gecko"
        return self.outcome


@pytest.fixture
def panel_app(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Panel:
    """The panel's app and its ADB, behind the real selection and exchange."""
    panel = Panel(**getattr(request, "param", {}))
    seeded = seeded_target()

    async def setup(_client: Any) -> PanelSetupState:
        return PanelSetupState(
            complete=panel.questions_answered or panel.set_up,
            awaits_web_viewer=panel.questions_answered and not panel.set_up,
        )

    async def complete(client: Any) -> bool:
        return (await setup(client)).complete

    async def status(_client: Any, **_options: Any) -> PanelStatus:
        blocked = {"mode": "builtin", "state": "blocked"}
        return PanelStatus(
            warning_count=0,
            capability_count=0,
            renderer=None
            if panel.set_up or not panel.questions_answered or panel.bridge_available
            else {**blocked, "outcome": "bridge_unavailable"},
            webview=parse_webview(panel.webview()),
        )

    module = "custom_components.panel_assistant.renderer_switch"
    monkeypatch.setattr(HaPaneldClient, "async_get_setup_state", setup)
    monkeypatch.setattr(HaPaneldClient, "async_get_setup_complete", complete)
    monkeypatch.setattr(HaPaneldClient, "async_get_status", status)
    monkeypatch.setattr(
        f"{module}.async_revalidate_install_target",
        AsyncMock(side_effect=lambda _hass, pinned: pinned),
    )
    monkeypatch.setattr(
        f"{module}.async_get_durable_adb_credential",
        AsyncMock(return_value=SimpleNamespace(signer=object())),
    )
    monkeypatch.setattr(
        f"{module}.async_probe_install_target",
        AsyncMock(
            return_value=InstallTargetProbe(
                InstallTargetState.INSTALLED,
                model=seeded.model,
                serial=seeded.adb_serial,
                primary_abi=seeded.primary_abi,
                android_sdk=seeded.android_sdk,
                available_bytes=panel.space,
            )
        ),
    )
    monkeypatch.setattr(
        f"{module}.async_resolve_install_choice", AsyncMock(return_value=RELEASE)
    )
    monkeypatch.setattr(
        f"{module}.async_download_install_artifact",
        AsyncMock(return_value=SimpleNamespace(path="/private/gecko.apk")),
    )
    monkeypatch.setattr(f"{module}.async_cleanup_install_artifact", AsyncMock())
    monkeypatch.setattr(f"{module}.async_update_installed_apk", panel.update)
    monkeypatch.setattr(
        f"{module}.async_preflight_install",
        AsyncMock(
            return_value=AdbPreflight(
                seeded.adb_serial,
                seeded.model,
                seeded.primary_abi,
                seeded.android_sdk,
                AdbRootMode.ROOTLESS,
                True,
            )
        ),
    )
    monkeypatch.setattr(
        f"{module}.async_start_installed_app",
        AsyncMock(return_value=AppLaunch(LaunchOutcome.STARTED, "deferred")),
    )
    return panel


async def _install_over_network(
    hass: HomeAssistant,
    harness: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    panel: Panel,
    *,
    covered_once_installed: bool = False,
) -> dict[str, Any]:
    """Run a first install from the dialog; return what the dialog shows next."""

    async def webview(_client: Any) -> dict[str, Any]:
        return panel.webview()

    monkeypatch.setattr(
        install_executor.HaPaneldClient, "async_get_webview", webview, raising=False
    )
    with (
        patch("custom_components.panel_assistant.async_setup_entry", return_value=True),
        patch(f"{FLOW}._INSTALL_PROGRESS_SECONDS", 0.001),
        patch(f"{FLOW}._SETUP_POLL_SECONDS", 0.001),
        patch(f"{FLOW}._SETUP_WATCH_SECONDS", 0.02),
        _app_answers({SEEDED_IP: PANEL_DID}),
    ):
        progress = await _start_first_install(hass, harness, monkeypatch)
        await hass.async_block_till_done(wait_background_tasks=True)
        # As the installer left it, before the dialog checks the panel itself.
        (job,) = await (await async_get_install_job_manager(hass)).async_list()
        panel.installer_phase = job.phase
        if covered_once_installed:
            harness.home_ui_state = "blocked"
        return await hass.config_entries.flow.async_configure(progress["flow_id"])


@pytest.mark.parametrize(
    "panel_app",
    [{}, {"engine_silent_reads": 2}],
    ids=["engine_answered", "engine_still_starting"],
    indirect=True,
)
async def test_a_refused_webview_gets_the_bundled_engine_and_finishes_setup(
    hass: HomeAssistant,
    harness: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    panel_app: Panel,
) -> None:
    result = await _install_over_network(hass, harness, monkeypatch, panel_app)

    # The default build went on first; only then could the app name the refusal.
    assert [call[2].apk_sha256 for call in harness.install_arguments] == [
        RELEASE.sha256
    ]
    assert panel_app.installed == [GECKO.sha256]
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


@pytest.mark.parametrize(
    "panel_app",
    [
        {"reason": "current"},
        {"webview_version": GOOD_WEBVIEW},
        {"webview_version": GOOD_WEBVIEW, "reason": "insufficient_storage"},
        {
            "webview_version": GOOD_WEBVIEW,
            "package_version": "83.0.4103.120",
            "engine_silent_reads": 2,
        },
        {"space": 2 * SIZE - 1},
    ],
    ids=[
        "webview_is_current",
        "good_webview_of_another_signer",
        "good_webview_without_room_for_its_update",
        "good_webview_still_starting",
        "no_room_for_the_bundled_engine",
    ],
    indirect=True,
)
async def test_other_panels_keep_the_default_build(
    hass: HomeAssistant,
    harness: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    panel_app: Panel,
) -> None:
    result = await _install_over_network(hass, harness, monkeypatch, panel_app)

    assert panel_app.installed == []
    # Without the bundled engine the stuck panel's setup never ends.
    assert (result["type"] is FlowResultType.CREATE_ENTRY) is panel_app.set_up
    if panel_app.set_up:
        # The ordinary case costs the panel no second look over ADB.
        renderer_switch.async_probe_install_target.assert_not_awaited()
    assert panel_app.installer_phase is InstallPhase.HEALTHY_UNCLAIMED


@pytest.mark.parametrize(
    "panel_app",
    [
        {"install_error": InstallAdbError(InstallAdbErrorCode.STAGE_AMBIGUOUS)},
        {"outcome": InstallOutcome.REFUSED},
    ],
    ids=["copy_failed", "android_refused"],
    indirect=True,
)
async def test_a_failed_exchange_leaves_the_finished_install_standing(
    hass: HomeAssistant,
    harness: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    panel_app: Panel,
) -> None:
    await _install_over_network(hass, harness, monkeypatch, panel_app)

    assert panel_app.installer_phase is InstallPhase.HEALTHY_UNCLAIMED


async def test_an_app_that_never_returns_from_the_exchange_is_not_called_healthy(
    hass: HomeAssistant,
    harness: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    panel_app: Panel,
) -> None:
    update = panel_app.update

    async def update_and_vanish(*args: Any, **options: Any) -> InstallOutcome:
        outcome = await update(*args, **options)
        harness.expected_version = "0.0.9"
        return outcome

    monkeypatch.setattr(
        renderer_switch, "async_update_installed_apk", update_and_vanish
    )
    monkeypatch.setattr(install_executor, "_HEALTH_RETRY_SECONDS", 0)
    await _install_over_network(hass, harness, monkeypatch, panel_app)

    assert panel_app.installer_phase is InstallPhase.RECOVERY_REQUIRED


SHELLY_HOME = "cloud.shelly.stargate"


@pytest.mark.parametrize(
    ("vendor", "first", "exchanged", "retried", "named"),
    [
        ("settled", SHELLY_HOME, SHELLY_HOME, SHELLY_HOME, SHELLY_HOME),
        ("settled", None, SHELLY_HOME, None, SHELLY_HOME),
        ("settled", None, None, SHELLY_HOME, SHELLY_HOME),
        ("settled", SHELLY_HOME, InstallAdbErrorCode.LAUNCH_AMBIGUOUS, None, "same"),
        ("settled", None, None, None, None),
        ("skipped", "com.example.kiosk", "com.example.kiosk", None, "same"),
    ],
    ids=[
        "another_home_screen",
        "home_taken_by_the_exchange",
        "home_taken_after_the_exchange",
        "exchange_launch_unknown",
        "no_other_home_screen_seen",
        "not_a_shelly",
    ],
)
async def test_a_shelly_whose_setup_is_covered_after_the_exchange_is_not_finished(
    hass: HomeAssistant,
    harness: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    panel_app: Panel,
    vendor: str,
    first: str | None,
    exchanged: str | InstallAdbErrorCode | None,
    retried: str | None,
    named: str | None,
) -> None:
    """The bundled engine's build must be in front too, or the owner is told.

    ``first``, ``exchanged`` and ``retried`` are the home screen each launch saw.
    """

    async def launch(*_args: Any, **_options: Any) -> AppLaunch:
        seen = first if harness.home_ui_state == "setup" else retried
        return AppLaunch(LaunchOutcome.STARTED, "deferred", seen)

    async def exchange_launch(*_args: Any, **_options: Any) -> AppLaunch:
        harness.home_ui_state = "blocked"
        if isinstance(exchanged, InstallAdbErrorCode):
            raise InstallAdbError(exchanged)
        return AppLaunch(LaunchOutcome.STARTED, "deferred", exchanged)

    async def settle(*_args: Any, **_options: Any) -> str:
        return vendor

    async def same_size(*_args: Any, **_options: Any) -> int:
        return artifact().apk_size

    monkeypatch.setattr(install_executor, "async_start_installed_app", launch)
    monkeypatch.setattr(renderer_switch, "async_start_installed_app", exchange_launch)
    monkeypatch.setattr(install_executor, "async_settle_vendor_display", settle)
    monkeypatch.setattr(install_executor, "async_installed_artifact_size", same_size)
    monkeypatch.setattr(install_executor, "_HEALTH_RETRY_SECONDS", 0)
    await _install_over_network(hass, harness, monkeypatch, panel_app)

    assert panel_app.installed == [GECKO.sha256]
    (job,) = await (await async_get_install_job_manager(hass)).async_list()
    assert job.home_launcher == (first if named == "same" else named)
    if vendor == "skipped":
        assert panel_app.installer_phase is InstallPhase.HEALTHY_UNCLAIMED
    else:
        assert panel_app.installer_phase is InstallPhase.RECOVERY_REQUIRED
        assert job.result_subcode == "home_ui:not_ready"


@pytest.mark.parametrize("vendor", ["settled", "skipped"], ids=["shelly", "other"])
@pytest.mark.parametrize(
    "panel_app", [{}, {"reason": "current"}], ids=["exchanged", "kept"], indirect=True
)
async def test_a_shelly_covered_before_it_is_added_is_not_added(
    hass: HomeAssistant,
    harness: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    panel_app: Panel,
    vendor: str,
) -> None:
    """The installer finished with the app in front; then another app covers it.

    The check before the panel is added is the install's last word. Panels of
    other makers keep their rule: a covered setup screen is left to the owner.
    """
    launch = AsyncMock(
        return_value=AppLaunch(LaunchOutcome.STARTED, "deferred", SHELLY_HOME)
    )
    for module, name, value in (
        (install_executor, "async_start_installed_app", launch),
        (renderer_switch, "async_start_installed_app", launch),
        (
            install_executor,
            "async_settle_vendor_display",
            AsyncMock(return_value=vendor),
        ),
        (
            install_executor,
            "async_installed_artifact_size",
            AsyncMock(return_value=artifact().apk_size),
        ),
    ):
        monkeypatch.setattr(module, name, value)

    result = await _install_over_network(
        hass, harness, monkeypatch, panel_app, covered_once_installed=True
    )

    assert panel_app.installer_phase is InstallPhase.HEALTHY_UNCLAIMED
    (job,) = await (await async_get_install_job_manager(hass)).async_list()
    if vendor == "skipped":
        assert result["type"] is FlowResultType.CREATE_ENTRY
        return
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "install_recovery_required"
    assert hass.config_entries.async_entries(DOMAIN) == []
    assert job.phase is InstallPhase.RECOVERY_REQUIRED
    assert job.result_subcode == "home_ui:not_ready"
    assert job.home_launcher == SHELLY_HOME
    await hass.async_block_till_done(wait_background_tasks=True)
    [issue] = [
        issue
        for (domain, _), issue in ir.async_get(hass).issues.items()
        if domain == DOMAIN
    ]
    assert issue.translation_key == "installer_failure_verification_required"


async def test_a_restart_after_the_exchange_does_not_condemn_the_new_build(
    hass: HomeAssistant,
    harness: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    panel_app: Panel,
) -> None:
    """The resumed health step meets an app that is not the receipt's bytes."""
    panel_app.engine = "gecko"

    async def webview(_client: Any) -> dict[str, Any]:
        return panel_app.webview()

    async def settle(*_args: Any, **_options: Any) -> str:
        raise InstallAdbError(InstallAdbErrorCode.TARGET_CHANGED)

    client = install_executor.HaPaneldClient
    monkeypatch.setattr(client, "async_get_webview", webview, raising=False)
    monkeypatch.setattr(install_executor, "async_settle_vendor_display", settle)
    harness.expected_version = "0.1.0"
    _receipt, manager = await seed_phase(hass, InstallPhase.HEALTH_CHECK)

    receipt = await run_job(hass, manager)

    assert receipt.phase is InstallPhase.HEALTHY_UNCLAIMED
    assert panel_app.installed == []


class InstalledPanel(FakePanel):
    """A panel that already runs the default build of the same version."""

    def answer(self, command: str) -> bytes:
        nonce = _COMMAND_FRAME.search(command)
        assert nonce is not None
        if nonce.group(1) == "PREFLIGHT":
            self.commands.append(command)
            return _preflight_output(
                nonce.group(2), successor_retained_lines=[f"package:{PACKAGE_ID}"]
            )
        if nonce.group(1) == "PACKAGE":
            return _installed_package_output(nonce.group(2))
        return super().answer(command)


async def test_the_exchange_replaces_the_same_version_over_adb(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    panel_app: Panel,
    signer: Any,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
) -> None:
    """The real preflight, copy and in-place install, against a fake panel."""
    apk = tmp_path / "gecko.apk"
    _write_private_apk(apk)
    descriptor = replace(
        GECKO.descriptor, apk_size=len(APK_BYTES), apk_sha256=APK_SHA256
    )
    gecko = replace(GECKO, sha256=APK_SHA256, descriptor=descriptor)
    default = replace(RELEASE, variants=(gecko,))
    panel = InstalledPanel()
    panel.installed = b"the default build"
    panel.install(monkeypatch)
    for name, value in {
        "async_update_installed_apk": install_adb.async_update_installed_apk,
        "async_preflight_install": install_adb.async_preflight_install,
        "async_resolve_install_choice": AsyncMock(return_value=default),
        "async_download_install_artifact": AsyncMock(
            return_value=SimpleNamespace(path=str(apk))
        ),
        "async_get_durable_adb_credential": AsyncMock(
            return_value=SimpleNamespace(signer=signer)
        ),
        "async_probe_install_target": AsyncMock(
            return_value=InstallTargetProbe(
                InstallTargetState.INSTALLED,
                model=target.model,
                serial=target.serial,
                primary_abi=target.primary_abi,
                android_sdk=target.android_sdk,
                available_bytes=4 * SIZE,
            )
        ),
    }.items():
        monkeypatch.setattr(renderer_switch, name, value)

    launch = await renderer_switch.async_use_bundled_engine(
        hass,
        PinnedPanelTarget(original=target.address, pinned=target.address),
        replace(
            HEALTH,
            version="0.1.0",
            version_code=default.descriptor.version_code,
            adb_serial=None,
        ),
        parse_webview(panel_app.webview()),
    )

    assert launch is not None
    assert panel.installed == APK_BYTES
    assert panel.files == {}
    (install,) = [c for c in panel.commands if "pm install" in c]
    assert "pm install -r " in install


@pytest.mark.parametrize(
    "panel_app",
    [
        {},
        {"bridge_available": True},
        pytest.param({"questions_answered": True}, id="already_answered"),
        pytest.param({"questions_answered": True, "space": 2 * SIZE - 1}, id="no_room"),
    ],
    indirect=True,
)
@pytest.mark.parametrize("first_try_fails", [False, True])
async def test_a_usb_install_stuck_on_its_webview_gets_the_bundled_engine(
    hass: HomeAssistant, panel_app: Panel, first_try_fails: bool
) -> None:
    update = panel_app.update
    failures = [InstallAdbError(InstallAdbErrorCode.STAGE_AMBIGUOUS)]

    async def flaky(*args: Any, **options: Any) -> InstallOutcome:
        assert not hass.config_entries.async_entries(DOMAIN)
        if first_try_fails and failures:
            raise failures.pop()
        return await update(*args, **options)

    with (
        patch.object(renderer_switch, "async_update_installed_apk", flaky),
        patch("custom_components.panel_assistant.async_setup_entry", return_value=True),
        patch(f"{FLOW}._ENGINE_RETRY_SECONDS", 0),
        patch(f"{FLOW}._SETUP_POLL_SECONDS", 0.001),
        _app_answers({SEEDED_IP: PANEL_DID}),
        patch(
            f"{FLOW}.HaPaneldClient.async_get_health",
            AsyncMock(
                return_value=replace(
                    HEALTH,
                    version="0.1.0",
                    adb_serial=seeded_target().adb_serial,
                    version_code=100,
                    discovery_id=PANEL_DID,
                )
            ),
        ),
    ):
        waiting = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_USB_INSTALL},
            data={CONF_ADDRESS: SEEDED_IP},
        )
        assert waiting["type"] is FlowResultType.EXTERNAL_STEP
        panel_app.questions_answered = True
        for _ in range(300):
            if hass.config_entries.async_entries(DOMAIN):
                break
            await asyncio.sleep(0.01)
        await hass.async_block_till_done()

    assert len(hass.config_entries.async_entries(DOMAIN)) == 1
    if panel_app.space < 2 * SIZE:
        assert panel_app.installed == []
        renderer_switch.async_probe_install_target.assert_awaited_once()
    else:
        assert panel_app.installed == [GECKO.sha256]
