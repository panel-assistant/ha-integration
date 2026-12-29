"""An install the firmware refuses over ADB is finished by a tap on the panel."""

from __future__ import annotations

import asyncio
import json
import subprocess
from collections.abc import Awaitable, Callable
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.translation import async_get_translations

from custom_components.panel_assistant import install_adb, install_executor
from custom_components.panel_assistant.config_flow import HaPaneldConfigFlow
from custom_components.panel_assistant.files_install import (
    FILES_APK,
    SHELL_REFUSAL,
    clear_files_install,
    open_files_install,
)
from custom_components.panel_assistant.install_executor import InstallExecutor
from custom_components.panel_assistant.install_jobs import (
    InstallJobManager,
    InstallJobReceipt,
    InstallPhase,
    InstallResultCode,
)
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.repairs import async_create_fix_flow

from .install_adb_fakes import FakePanel
from .install_executor_harness import (  # noqa: F401 - the store fixture is autouse
    Harness,
    artifact,
    create_job,
    emulate_home_assistant_store_file,
)
from .repair_flow_helpers import bind_issue

BODY = bytes(range(256)) * 48


@pytest.fixture
def panel(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakePanel:
    """A panel that refuses ADB installs, reached through the real ADB code."""
    harness = Harness(monkeypatch)
    harness.local_apk = (tmp_path, BODY)
    for name in (
        "async_stage_apk",
        "async_install_staged_apk",
        "async_cleanup_staged_apk",
        "async_installed_artifact_size",
    ):
        monkeypatch.setattr(install_executor, name, getattr(install_adb, name))
    monkeypatch.setattr(install_executor, "_PANEL_TAP_POLL_SECONDS", 0)
    panel = FakePanel()
    panel.shell_refused = True
    panel.install(monkeypatch)
    panel.harness = harness  # type: ignore[attr-defined]
    return panel


async def _job(hass: HomeAssistant) -> tuple[InstallExecutor, InstallJobReceipt]:
    manager = InstallJobManager(hass)
    receipt = await create_job(
        manager,
        replace(artifact(), apk_sha256=sha256(BODY).hexdigest(), apk_size=len(BODY)),
    )
    return InstallExecutor(hass, manager), receipt


async def _shown(
    hass: HomeAssistant, executor: InstallExecutor, receipt: InstallJobReceipt
) -> tuple[HaPaneldConfigFlow, Callable[[], Awaitable[str]]]:
    """The add-panel dialog on this job, and what it shows after each change."""
    flow = HaPaneldConfigFlow()
    flow.hass = hass
    flow.flow_id = "flow-files"
    flow._pending_job_id = receipt.job_id
    with patch(
        "custom_components.panel_assistant.config_flow.async_get_install_executor",
        AsyncMock(return_value=executor),
    ):
        first = await flow._async_show_install_progress(receipt)
    assert first["progress_action"] == "installing"

    async def step() -> str:
        assert flow._progress_waiter is not None
        await flow._progress_waiter
        result = await flow.async_step_install_progress()
        if result["type"] is not FlowResultType.SHOW_PROGRESS:
            return str(result["step_id"])
        return str(result["progress_action"])

    return flow, step


async def test_the_dialog_asks_for_the_tap_and_the_install_then_finishes(
    hass: HomeAssistant, panel: FakePanel
) -> None:
    executor, receipt = await _job(hass)
    _flow, step = await _shown(hass, executor, receipt)

    assert await step() == "install_on_panel"
    assert panel.files[FILES_APK] == BODY
    # The link can drop while the owner walks to the panel.
    panel.reachable = False
    await asyncio.sleep(0.01)
    panel.reachable = True
    panel.installed = panel.files[FILES_APK]

    assert await step() == "installing"
    completed = await executor.async_wait(receipt.job_id)
    assert completed.phase is InstallPhase.HEALTHY_UNCLAIMED
    assert completed.installed_by_job
    assert panel.harness.events.count("launch") == 1  # type: ignore[attr-defined]
    assert panel.files == {}, "nothing of the install stays on the panel"
    assert sum("pm install" in command for command in panel.commands) == 1

    copy = await async_get_translations(hass, "en", "config", {"panel_assistant"})
    text = copy["component.panel_assistant.config.progress.install_on_panel"]
    assert Path(FILES_APK).name in text


@pytest.mark.parametrize(
    ("opens_files", "installed", "reason", "says"),
    [
        (False, None, "install_adb_blocked", "does not allow apps to be installed"),
        (True, None, "install_panel_tap_missing", "within 15 minutes"),
        (True, b"an older build", "install_panel_tap_missing", "within 15 minutes"),
    ],
)
async def test_an_install_nobody_could_finish_says_why_and_leaves_nothing(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    panel: FakePanel,
    opens_files: bool,
    installed: bytes | None,
    reason: str,
    says: str,
) -> None:
    monkeypatch.setattr(install_executor, "_PANEL_TAP_SECONDS", 0.2)
    panel.opens_files = opens_files
    executor, receipt = await _job(hass)
    flow, step = await _shown(hass, executor, receipt)
    if installed is not None:
        assert await step() == "install_on_panel"
        panel.installed = installed

    completed = await executor.async_wait(receipt.job_id)

    assert completed.phase is InstallPhase.FAILED
    assert completed.result_code is InstallResultCode.INSTALL_FAILED
    assert panel.files == {}
    assert "launch" not in panel.harness.events  # type: ignore[attr-defined]
    with patch(
        "custom_components.panel_assistant.config_flow.async_get_install_job_manager",
        AsyncMock(return_value=executor._manager),
    ):
        ended = await flow.async_step_install_result()
    assert ended["reason"] == reason
    copy = await async_get_translations(hass, "en", "config", {"panel_assistant"})
    assert says in copy[f"component.panel_assistant.config.abort.{reason}"]

    # With the dialog closed, the Repair is all its owner sees.
    await hass.async_block_till_done()
    issue_id = panel_failure_issue_id(f"install:{receipt.target.adb_serial}")
    issue = ir.async_get(hass).async_get_issue("panel_assistant", issue_id)
    assert issue is not None
    repair = await async_create_fix_flow(hass, issue_id, issue.data)
    repair.hass = hass
    bind_issue(repair, issue_id)
    menu = await repair.async_step_init()
    texts = await async_get_translations(hass, "en", "issues", {"panel_assistant"})
    shown = texts[
        f"component.panel_assistant.issues.{issue.translation_key}"
        ".fix_flow.step.init.description"
    ].format(
        **(issue.translation_placeholders or {}) | menu["description_placeholders"]
    )
    assert says in shown


async def test_a_restart_during_the_wait_is_finished_by_the_next_attempt(
    hass: HomeAssistant, panel: FakePanel
) -> None:
    executor, receipt = await _job(hass)
    _flow, step = await _shown(hass, executor, receipt)
    assert await step() == "install_on_panel"
    worker = executor._tasks[receipt.job_id]
    worker.cancel()
    await asyncio.gather(worker, return_exceptions=True)
    # Home Assistant is gone; the owner still taps Install on the panel.
    panel.installed = panel.files[FILES_APK]

    manager = InstallJobManager(hass)
    interrupted = await InstallExecutor(hass, manager).async_wait(receipt.job_id)
    assert interrupted.phase is InstallPhase.RECOVERY_REQUIRED
    assert FILES_APK in panel.files, "nothing reaches the panel until the next try"
    retry = await create_job(manager, receipt.artifact)
    executor = InstallExecutor(hass, manager)
    _flow, step = await _shown(hass, executor, retry)
    completed = await executor.async_wait(retry.job_id)
    assert completed.phase is InstallPhase.HEALTHY_UNCLAIMED
    assert panel.files == {}


async def test_a_tap_in_the_last_pause_still_counts(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, panel: FakePanel
) -> None:
    monkeypatch.setattr(install_executor, "_PANEL_TAP_SECONDS", 0.05)
    monkeypatch.setattr(install_executor, "_PANEL_TAP_POLL_SECONDS", 0.2)
    executor, receipt = await _job(hass)
    _flow, step = await _shown(hass, executor, receipt)
    assert await step() == "install_on_panel"
    await asyncio.sleep(0.1)
    panel.installed = panel.files[FILES_APK]

    completed = await executor.async_wait(receipt.job_id)
    assert completed.phase is InstallPhase.HEALTHY_UNCLAIMED


def _programs(carrier: str, apk: str, digest: str) -> tuple[str, str]:
    if carrier == "network":
        return open_files_install(apk, digest), clear_files_install()
    source = (
        Path(__file__).parents[1]
        / "custom_components/panel_assistant/frontend/src/files-install.mjs"
    )
    script = (
        "import {FILES_APK, SHELL_REFUSAL, openFilesInstall, clearFilesInstall} "
        f"from {json.dumps(source.as_uri())}; console.log(JSON.stringify(["
        f"openFilesInstall({json.dumps(apk)}, {json.dumps(digest)}), "
        "clearFilesInstall(), FILES_APK, SHELL_REFUSAL]));"
    )
    result = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        check=True,
        capture_output=True,
        text=True,
    )
    opening, clearing, copy, refusal = json.loads(result.stdout)
    assert (copy, refusal) == (FILES_APK, SHELL_REFUSAL)
    return opening, clearing


def test_both_installers_send_the_panel_the_same_programs() -> None:
    arguments = ("/data/local/tmp/ha-paneld-install-x.apk", "a" * 64)
    assert _programs("network", *arguments) == _programs("usb", *arguments)


@pytest.mark.parametrize(
    "fault", ["none", "corrupt", "no_grant", "no_record", "status", "text"]
)
def test_the_files_app_is_opened_only_on_a_verified_copy(
    tmp_path: Path, fault: str
) -> None:
    """The program runs in a real shell; only Android's own commands are faked."""
    for name in ("sdcard/Download", "data/local/tmp"):
        (tmp_path / name).mkdir(parents=True)
    staged = tmp_path / "data/local/tmp/staged.apk"
    staged.write_bytes(BODY)
    digest = "0" * 64 if fault == "corrupt" else sha256(BODY).hexdigest()
    opening, clearing = (
        program.replace("/sdcard/", f"{tmp_path}/sdcard/").replace(
            "/data/local/", f"{tmp_path}/data/local/"
        )
        for program in _programs("network", "/data/local/tmp/staged.apk", digest)
    )
    if fault == "no_record":
        opening = opening.replace("echo given >>", "false >>")
    log = tmp_path / "log"
    prelude = (
        f'appops() {{ echo "appops $1 $4" >> {log}; [ "$1" = get ] || '
        f"[ {fault} != no_grant ]; }}; "
        f'input() {{ echo "input $*" >> {log}; }}; '
        f'am() {{ echo "am $*" >> {log}; '
        f"[ {fault} != text ] || echo 'Error: Activity class does not exist.'; "
        f"[ {fault} != status ]; }}; "
    )

    def run(program: str) -> int:
        return subprocess.run(["sh", "-c", prelude + program], check=False).returncode

    assert (run(opening) == 0) is (fault == "none")
    logged = log.read_text() if log.exists() else ""
    assert ("am start" in logged) is (fault in {"none", "status", "text"})
    copy = tmp_path / "sdcard/Download" / Path(FILES_APK).name
    assert copy.exists()

    # A cleanup of any other install leaves a file it did not make alone.
    record = staged.parent / "ha-paneld-files-install"
    aside = record.rename(tmp_path / "aside")
    run(clearing)
    assert copy.exists()
    aside.rename(record)

    run(clearing)
    assert not copy.exists()
    # Android refusing to change the permission leaves the record for a next try.
    assert record.exists() is (fault == "no_grant")
    # A permission this could not note as its own is never given.
    logged = log.read_text() if log.exists() else ""
    assert ("appops set allow" in logged) is (fault not in {"corrupt", "no_record"})
    given = fault not in {"corrupt", "no_record"}
    assert ("appops set default" in logged) is given
