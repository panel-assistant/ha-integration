"""Random histories of first installs of one panel, on simulated time.

The real executor, job store, Repair and dialog progress reader run against a
panel that remembers what really happened to it. Home Assistant can be cut off
at any loop turn; panel steps can be refused, lose their answer or break.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable, Coroutine
from contextlib import ExitStack, suppress
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import (
    _async_resume_install_jobs,
    install_executor,
    install_jobs,
    install_retry,
)
from custom_components.panel_assistant.adb_protocol import (
    InstallAdbError,
    InstallAdbErrorCode,
    InstallOutcome,
    LaunchOutcome,
)
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.client import PanelHealth, normalize_address
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.config_flow import HaPaneldConfigFlow
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.install_artifacts import (
    ArtifactCustodyError,
    ArtifactErrorCode,
)
from custom_components.panel_assistant.install_executor import (
    FinalizationOutcome,
    InstallExecutor,
    async_get_install_executor,
)
from custom_components.panel_assistant.install_jobs import (
    InstallJobManager,
    async_get_install_job_manager,
)
from custom_components.panel_assistant.install_network import PinnedPanelTarget
from custom_components.panel_assistant.install_receipt import (
    InstallJobError,
    InstallJobReceipt,
    InstallJobRevisionError,
    InstallJobTransitionError,
    InstallPhase,
    install_plan_sha256,
)
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
)
from custom_components.panel_assistant.repairs import InstallerFailureFlow
from custom_components.panel_assistant.repairs_failure import (
    async_clear_judged_failure,
    async_failure_events,
)

from ..install_executor_harness import CREDENTIAL_ID, Harness, artifact, target
from ..repair_flow_helpers import bind_issue
from .virtual_home import VirtualHome

P = InstallPhase
TARGET = target()
ISSUE_ID = panel_failure_issue_id(f"install:{TARGET.adb_serial}")
LIVE_WORK = set(P) - {
    P.HEALTHY_UNCLAIMED,
    P.CONSUMED,
    P.CANCELLED,
    P.FAILED,
    P.RECOVERY_REQUIRED,
}
UNTOUCHED = {
    P.APPROVED,
    P.AUTHORIZING,
    P.PREFLIGHT,
    P.DOWNLOADING,
    P.ARTIFACT_READY,
    P.REVALIDATING,
}
QUIET_ENDINGS = {"job:unclaimed_expired", "job:cancelled_by_owner"}
Code = InstallAdbErrorCode
#: How each step says no, and how it says that its answer was lost.
ANSWERS: dict[str, tuple[Exception | None, Exception]] = {
    "preflight": (
        InstallAdbError(Code.TARGET_INCOMPATIBLE),
        InstallAdbError(Code.TARGET_UNREACHABLE),
    ),
    "download": (
        ArtifactCustodyError(ArtifactErrorCode.DIGEST_MISMATCH),
        ArtifactCustodyError(ArtifactErrorCode.BUSY),
    ),
    "local cleanup": (
        ArtifactCustodyError(ArtifactErrorCode.IO_FAILED),
        ArtifactCustodyError(ArtifactErrorCode.IO_FAILED),
    ),
    "stage": (
        InstallAdbError(Code.FILESYNC_UNSAFE),
        InstallAdbError(Code.STAGE_AMBIGUOUS),
    ),
    "install": (None, InstallAdbError(Code.INSTALL_AMBIGUOUS)),
    "remote cleanup": (
        InstallAdbError(Code.ROOT_MODE_CHANGED),
        InstallAdbError(Code.CLEANUP_AMBIGUOUS),
    ),
    "launch": (None, InstallAdbError(Code.LAUNCH_AMBIGUOUS)),
}


@dataclass
class Fault:
    """How the next run of one step goes wrong, and whether it still happened."""

    step: str
    kind: str
    happened: bool


async def _take_a_while() -> None:
    """Leave room for the owner, or a power cut, before and after each step."""
    for _ in range(8):
        await asyncio.sleep(0)


class Panel(Harness):
    """The harness's panel, remembering what is really on it and on our disk."""

    def __post_init__(self) -> None:
        super().__post_init__()
        self.fault: Fault | None = None
        self.quiet = False
        self.running = False
        # Private downloads, and the copy on the panel, by the install they are for.
        self.downloads: set[str] = set()
        self.copy: str | None = None
        self.package_installs: Counter[str] = Counter()
        self.listen()

    def listen(self) -> None:
        answers = self.running and not self.quiet
        self.health_error = None if answers else CannotConnectError()

    def replace_app(self, other_build: bool) -> None:
        """Hold no app, or one this install may not touch."""
        self.target_installed = self.running = other_build
        self.installed_bytes = self.copy = None
        self.listen()

    async def _at(self, step: str, effect: Callable[[], None]) -> bool:
        """Do one step; False when the panel refused it."""
        await _take_a_while()
        fault = self.fault
        if fault is None or fault.step != step:
            effect()
            await _take_a_while()
            return True
        self.fault = None
        self.on_fault()
        if fault.kind != "refused" and fault.happened:
            effect()
        await _take_a_while()
        # Removing a download reports every trouble as its own error.
        if fault.kind == "broken" and step != "local cleanup":
            raise OSError(f"{step} broke")
        refusal, lost = ANSWERS[step]
        if fault.kind == "lost":
            raise lost
        if refusal is not None:
            raise refusal
        return False

    async def async_preflight(self, *args: Any, **kwargs: Any) -> Any:
        await self._at("preflight", lambda: None)
        return await super().async_preflight(*args, **kwargs)

    async def async_download(self, *args: Any) -> Any:
        await self._at("download", lambda: self.downloads.add(args[3]))
        return await super().async_download(*args)

    async def async_cleanup_local(self, hass: HomeAssistant, job_id: str) -> None:
        await self._at("local cleanup", lambda: self.downloads.discard(job_id))

    async def async_stage(self, *args: Any, **kwargs: Any) -> Any:
        def copied() -> None:
            self.copy = Path(args[4]).stem

        await self._at("stage", copied)
        return await super().async_stage(*args, **kwargs)

    async def async_install(
        self, *_args: Any, before_install: Any, **_kwargs: Any
    ) -> InstallOutcome:
        await before_install()
        assert self.copy is not None
        assert not self.target_installed, "a first install replaced an app"

        def installed() -> None:
            self.package_installs[self.copy or ""] += 1
            self.target_installed = True
            self.installed_bytes = artifact().apk_size

        if await self._at("install", installed):
            return InstallOutcome.INSTALLED
        return InstallOutcome.REFUSED

    async def async_cleanup_remote(self, *_args: Any, **_kwargs: Any) -> None:
        def removed() -> None:
            self.copy = None

        await self._at("remote cleanup", removed)

    async def async_launch(self, *_args: Any, **_kwargs: Any) -> LaunchOutcome:
        def started() -> None:
            self.running = True
            self.listen()

        if await self._at("launch", started):
            return LaunchOutcome.STARTED
        return LaunchOutcome.REFUSED


class InstallMachine(RuleBasedStateMachine):
    """One owner, one panel and one Home Assistant."""

    def __init__(self) -> None:
        super().__init__()
        self.stack = ExitStack()
        folder = self.stack.enter_context(TemporaryDirectory())
        monkeypatch = pytest.MonkeyPatch()
        self.stack.callback(monkeypatch.undo)
        self.panel = Panel(monkeypatch)
        self.panel.on_fault = self._met_a_fault
        self.pin = PinnedPanelTarget(
            original=normalize_address(TARGET.address),
            pinned=normalize_address(TARGET.pinned_address),
        )
        # The save of the job store that fails next, counted down.
        self.bad_save = 0
        self.save_lands = False
        self.approved = 0
        # Every ending seen, and when the owner last cleared the Repair.
        self.endings: dict[str, tuple[str, bool]] = {}
        self.cleared_at = ""
        # When a Try again was last refused, which raises the Repair again.
        self.refused_at = ""
        # The last moments before each power cut; see _unsaved.
        self.lost_moments: list[tuple[str, str]] = []
        # Installs whose cancel may be lost; see _excuse_cancel.
        self.excused: set[str] = set()
        # Installs nobody watches; see _nobody_looks.
        self.forgotten: set[str] = set()
        save = Store.async_save
        manager = InstallJobManager
        self.home = VirtualHome(Path(folder), self._start)
        for owner, name, value in (
            (Store, "async_save", lambda store, data: self._save(save, store, data)),
            (manager, "async_transition", self._overtaken(manager.async_transition)),
            (
                manager,
                "async_verify_mutation_barrier",
                self._overtaken(manager.async_verify_mutation_barrier),
            ),
            (install_jobs, "token_hex", self._token),
            (install_executor, "monotonic", self.home.clock.monotonic),
            (install_executor, "_now_timestamp", self._now),
            (install_executor, "async_verify_installed_target", self._verify),
            (install_retry, "async_pin_install_target", self._pinned),
            (install_retry, "async_revalidate_install_target", self.panel.async_pin),
            (
                install_retry,
                "async_get_durable_adb_credential",
                self.panel.async_credential,
            ),
            (install_retry, "async_probe_install_target", self._probe),
            (install_retry, "async_resolve_install_choice", self._release),
            (install_retry.InstallPanel, "select", lambda _panel, _hass, build: build),
            (install_retry, "async_preflight_install", self.panel.async_preflight),
            (
                install_retry,
                "async_installed_artifact_size",
                self.panel.async_installed_size,
            ),
        ):
            self.stack.enter_context(patch.object(owner, name, value))
        self.stack.enter_context(self.home)

    # Home Assistant

    def _now(self) -> str:
        return self.home.clock.utcnow().isoformat(timespec="seconds")

    def _token(self, _size: int) -> str:
        self.approved += 1
        return f"{self.approved:032x}"

    def _met_a_fault(self) -> None:
        self.faults += 1
        self._excuse_cancel()

    # Known defects, each let through in this one situation only

    def _excuse_cancel(self) -> None:
        """An install whose worker stopped ends as failed, cancelled or not.

        Its fifteen-minute ending never asks whether the owner had cancelled.
        """
        self.excused.update(receipt.job_id for receipt in self._unfinished())

    def _overtaken(self, real: Any) -> Any:
        """A cancel stored between a worker's read and its next write stops it."""

        async def call(*args: Any, **kwargs: Any) -> Any:
            try:
                return await real(*args, **kwargs)
            except InstallJobRevisionError, InstallJobTransitionError:
                if any(receipt.cancel_requested for receipt in self._unfinished()):
                    self._excuse_cancel()
                raise

        return call

    def _unsaved(self, at: str) -> bool:
        """What a receipt did last before going down may be missing elsewhere.

        The receipt is on disk at once, its entry a second later and its Repair
        ten seconds later, and a stop drops the Repair of a receipt still being
        read back. A start never compares them again.
        """
        return any(start <= at <= cut for start, cut in self.lost_moments)

    def _nobody_looks(self, receipt: InstallJobReceipt) -> bool:
        """Two failed saves leave an install unwatched until the next start.

        One is that of an approval which landed all the same. The other is any
        during a start: it ends that start's resume, and the timer with it.
        """
        return receipt.job_id in self.forgotten

    async def _start(self, hass: HomeAssistant) -> None:
        # Faults this process has met, and what its owner has open.
        self.faults = 0
        self.dialogs: list[asyncio.Task[None]] = []
        self.watching: list[asyncio.Task[Any]] = []
        hass.data[install_jobs._MANAGER_DATA_KEY] = InstallJobManager(
            hass, now=self._now
        )
        self.forgotten = set()
        save_to_fail = self.bad_save
        await _async_resume_install_jobs(hass)
        if save_to_fail and not self.bad_save:
            self.forgotten = {receipt.job_id for receipt in self._unfinished()}
        for entry in hass.config_entries.async_entries(DOMAIN):
            if self.panel.health_error is None:
                executor = await async_get_install_executor(hass)
                await executor.async_reconcile_entry(
                    entry.entry_id, entry.data[CONF_ADDRESS], _health()
                )

    async def _save(self, real: Any, store: Store[Any], data: Any) -> None:
        if store.key.startswith(install_jobs._STORE_KEY) and self.bad_save:
            self.bad_save -= 1
            if not self.bad_save:
                self._met_a_fault()
                if self.save_lands:
                    await real(store, data)
                    self.forgotten.update(
                        receipt.job_id
                        for receipt in self._unfinished()
                        if receipt.phase is P.APPROVED
                    )
                raise OSError("the disk refused")
        await real(store, data)

    async def _verify(self, *_args: Any, **_kwargs: Any) -> None:
        if not self.panel.target_installed:
            raise InstallAdbError(Code.INSTALLED_PACKAGE_MISSING)

    async def _pinned(self, *_args: Any) -> PinnedPanelTarget:
        return self.pin

    async def _probe(self, *_args: Any) -> InstallTargetProbe:
        return InstallTargetProbe(
            state=InstallTargetState.INSTALLED
            if self.panel.target_installed
            else InstallTargetState.INSTALL_CANDIDATE,
            model=TARGET.model,
            serial=TARGET.adb_serial,
            primary_abi=TARGET.primary_abi,
            android_sdk=TARGET.android_sdk,
        )

    async def _release(self, *_args: Any) -> Any:
        return install_executor._frozen_execution(self.receipts()[-1]).release

    def receipts(self) -> list[InstallJobReceipt]:
        """What is stored, read without letting Home Assistant move on."""
        manager = self.home.hass.data[install_jobs._MANAGER_DATA_KEY]
        if not Path(manager._store.path).exists():
            return []
        jobs = install_jobs._read_durable_jobs(manager._store.path)
        if Path(manager._detail_store.path).exists():
            details = install_jobs._read_durable_details(manager._detail_store.path)
            jobs = install_jobs._join_details(jobs, details)
        return sorted(jobs.values(), key=lambda receipt: receipt.job_id)

    def _go(self, work: Coroutine[Any, Any, None], turns: int | None) -> None:
        """Start something; leave it after this many loop turns, or let it end."""

        async def advance() -> asyncio.Task[None]:
            task = asyncio.create_task(work)
            if turns is None:
                await asyncio.wait({task})
            for _ in range(turns or 0):
                await asyncio.sleep(0)
            return task

        self.home.clock.now += 1
        task = self.home.run(advance())
        self.dialogs.append(task)
        if task.done():
            task.result()

    # What the owner does

    async def _add_panel(self, finish: bool) -> None:
        """The add dialog, from its Install press; ``finish`` completes setup."""
        hass = self.home.hass
        plan = install_plan_sha256(TARGET, artifact(), CREDENTIAL_ID)
        with suppress(InstallJobError):
            manager = await async_get_install_job_manager(hass)
            receipt, _ = await manager.async_create_or_join(
                TARGET, artifact(), plan, CREDENTIAL_ID
            )
            executor = await async_get_install_executor(hass)
            if await executor.async_ensure_job(receipt.job_id) is None:
                receipt = await manager.async_get(receipt.job_id)
                if receipt.phase in LIVE_WORK:
                    await executor.async_end_stalled_jobs(stopped_now=True)
            waiter = asyncio.create_task(executor.async_wait(receipt.job_id))
            reader = asyncio.create_task(
                HaPaneldConfigFlow._async_report_install_progress(
                    SimpleNamespace(hass=hass, async_update_progress=lambda _: None),
                    executor,
                    receipt.job_id,
                )
            )
            self.watching = [waiter, reader]
            await asyncio.wait({waiter})
            reader.cancel()
            if not waiter.cancelled() and finish:
                await self._finish(executor, receipt.job_id)

    async def _finish(self, executor: InstallExecutor, job_id: str) -> bool:
        """Turn a healthy install into an entry, as the dialog does."""
        owner = f"dialog_{id(asyncio.current_task())}"
        result = await executor.async_verify_finalization(job_id, owner)
        if result.outcome is not FinalizationOutcome.VERIFIED:
            return False
        entries = self.home.hass.config_entries
        entry = next(iter(entries.async_entries(DOMAIN)), None)
        if entry is None:
            entry = MockConfigEntry(domain=DOMAIN, data={CONF_ADDRESS: TARGET.address})
            entry.add_to_hass(self.home.hass)
            entries._async_schedule_save()
        await executor.async_consume_finalization(job_id, owner, entry.entry_id)
        return True

    async def _try_again(self) -> None:
        hass = self.home.hass
        flow = InstallerFailureFlow()
        flow.hass = hass
        bind_issue(flow, ISSUE_ID)

        async def finalize(_domain: str, *, data: dict[str, Any], **_: Any) -> Any:
            executor = await async_get_install_executor(hass)
            added = await self._finish(executor, data["job_id"])
            return {"type": FlowResultType.CREATE_ENTRY if added else "form"}

        with patch.object(hass.config_entries.flow, "async_init", finalize):
            refused = await flow._async_retry()
        if refused is not None:
            self.refused_at = self._now()
        elif await async_clear_judged_failure(hass, ISSUE_ID, flow._retry_judged):
            self._repair_cleared()

    async def _clear_error(self) -> None:
        flow = InstallerFailureFlow()
        flow.hass = self.home.hass
        bind_issue(flow, ISSUE_ID)
        await flow.async_step_clear_error({})
        self._repair_cleared()

    def _repair_cleared(self) -> None:
        ir.async_delete_issue(self.home.hass, DOMAIN, ISSUE_ID)
        self.cleared_at = self._now()

    turns = st.none() | st.integers(0, 600)
    faults = st.builds(
        Fault,
        step=st.sampled_from(sorted(ANSWERS)),
        kind=st.sampled_from(["refused", "lost", "broken"]),
        happened=st.booleans(),
    )
    found = st.sampled_from(["as left", "empty", "another build"])

    @initialize(
        turns=turns, finish=st.booleans(), fault=st.none() | faults, found=found
    )
    def start_with_an_install(self, **how: Any) -> None:
        self.add_panel(**how)

    @rule(turns=turns, finish=st.booleans(), fault=st.none() | faults, found=found)
    def add_panel(
        self, turns: int | None, finish: bool, fault: Fault | None, found: str
    ) -> None:
        """Add the panel, as the last install left it or changed since."""
        self.panel.fault = fault or self.panel.fault
        if found != "as left" and not self._unfinished():
            self.panel.replace_app(found == "another build")
        self._go(self._add_panel(finish), turns)

    @precondition(lambda self: self.watching)
    @rule(turns=st.integers(0, 60))
    def close_dialog(self, turns: int) -> None:
        """Closing the dialog only stops watching; the install carries on."""

        async def close() -> None:
            for _ in range(turns):
                await asyncio.sleep(0)
            for task in self.watching:
                task.cancel()

        self._go(close(), None)
        self.watching = []

    @precondition(lambda self: self._unfinished())
    @rule(turns=st.integers(0, 60))
    def cancel(self, turns: int) -> None:
        async def cancel() -> None:
            for _ in range(turns):
                await asyncio.sleep(0)
            executor = await async_get_install_executor(self.home.hass)
            for receipt in self._unfinished():
                with suppress(InstallJobError):
                    await executor.async_cancel_job(receipt.job_id)

        self._go(cancel(), None)

    @precondition(lambda self: self._repair() is not None)
    @rule(turns=turns)
    def try_again(self, turns: int | None) -> None:
        self._go(self._try_again(), turns)

    @precondition(lambda self: self._repair() is not None)
    @rule()
    def clear_error(self) -> None:
        self._go(self._clear_error(), None)

    # What else happens

    @rule(fault=faults)
    def break_step(self, fault: Fault) -> None:
        self.panel.fault = fault

    @rule(quiet=st.booleans())
    def panel_answers(self, quiet: bool) -> None:
        self.panel.quiet = quiet
        self.panel.listen()

    @rule(save=st.integers(1, 6), lands=st.booleans())
    def break_save(self, save: int, lands: bool) -> None:
        self.bad_save, self.save_lands = save, lands

    @rule(cut=st.booleans())
    def restart(self, cut: bool) -> None:
        before = self.home.clock.utcnow() - timedelta(seconds=11 if cut else 0)
        if cut:
            self.home.cut_power()
        else:
            self.home.stop()
        self.lost_moments.append((before.isoformat(timespec="seconds"), self._now()))
        self.home.clock.now += 1
        self.home.start()

    @rule(seconds=st.sampled_from([1, 60, 16 * 60, 25 * 60 * 60]))
    def wait(self, seconds: int) -> None:
        self.home.pass_time(seconds)

    # What must hold

    def _unfinished(self) -> list[InstallJobReceipt]:
        return [receipt for receipt in self.receipts() if not receipt.is_terminal]

    def _repair(self) -> ir.IssueEntry | None:
        return ir.async_get(self.home.hass).async_get_issue(DOMAIN, ISSUE_ID)

    @invariant()
    def receipts_tell_the_truth(self) -> None:
        panel = self.panel
        entries = self.home.hass.config_entries
        for receipt in self.receipts():
            install = install_executor._execution_id(receipt)
            installs = panel.package_installs[install]
            assert installs <= 1, "the package was installed twice"
            if receipt.installed_by_job:
                assert installs == 1
            elif receipt.phase in {
                P.INSTALLED,
                P.LAUNCHING,
                P.HEALTH_CHECK,
                P.CONSUMED,
            }:
                assert installs == 0, "an install passed for one already there"
            if receipt.phase in {P.CANCELLED, P.HEALTHY_UNCLAIMED, P.CONSUMED}:
                assert panel.copy != install, "the copy was left on the panel"
            if receipt.phase in {P.HEALTHY_UNCLAIMED, P.CONSUMED}:
                assert panel.package_installs, "nothing was ever installed"
            if receipt.phase is P.CONSUMED:
                assert entries.async_get_entry(
                    receipt.consumed_entry_id or ""
                ) or self._unsaved(receipt.updated_at)
            if not receipt.is_terminal:
                continue
            assert install not in panel.downloads, "the download was left behind"
            stage, reason = receipt.failure_stage, receipt.result_subcode or ""
            if receipt.phase is P.CANCELLED or (
                receipt.phase is P.FAILED
                and stage in {None, *UNTOUCHED, P.STAGING, P.INSTALLING}
            ):
                assert installs == 0, "the panel was changed, not left as it was"
            if (
                receipt.cancel_requested
                and stage in UNTOUCHED
                and receipt.job_id not in self.excused
            ):
                assert not reason.startswith("job:"), "a cancel became a failure"
            failed = receipt.phase in {P.FAILED, P.RECOVERY_REQUIRED} and not (
                stage is P.HEALTHY_UNCLAIMED and reason in QUIET_ENDINGS
            )
            if failed or receipt.phase is P.CONSUMED:
                self.endings[receipt.job_id] = (receipt.updated_at, failed)

    @invariant()
    def only_a_fault_stops_a_worker(self) -> None:
        executor = self.home.hass.data.get(install_executor._EXECUTOR_DATA_KEY)
        if executor is not None and not self.faults:
            assert executor._nonrestartable_workers <= self.excused

    def teardown(self) -> None:
        try:
            self._settle()
            if not self._unfinished():
                self._add_it_after_all()
        finally:
            self.stack.close()

    def _settle(self) -> None:
        """A day without trouble: every install ends, and the Repair is right."""
        self.panel.fault, self.bad_save = None, 0
        self.panel_answers(quiet=False)
        self.home.pass_time(25 * 60 * 60)
        self.receipts_tell_the_truth()
        assert all(map(self._nobody_looks, self._unfinished())), (
            "an unfinished install owns the panel"
        )
        # The Repair says how the newest install ended, unless its owner has
        # cleared it since. Two things in one second leave the order unknown.
        ended_at = max((at for at, _ in self.endings.values()), default="")
        newest = max(ended_at, self.cleared_at)
        said = {failed for at, failed in self.endings.values() if at == newest}
        if self.cleared_at == newest:
            said.add(False)
        if said == {False} and self.refused_at >= newest:
            # Pressed twice: one Try again finished, the other was refused after it.
            return
        if len(said) != 1 or self._unsaved(newest):
            return
        assert {self._repair() is not None} == said
        if said == {True}:
            events = self.home.run(async_failure_events(self.home.hass, ISSUE_ID))
            # A refused Try again is noted after the install it was about.
            installs = [event for event in events if event["kind"] == "install"]
            assert self.endings[installs[-1]["job_id"]][0] == newest

    def _add_it_after_all(self) -> None:
        """Whatever happened before, a sound panel can be added."""
        self.panel.replace_app(other_build=False)
        self._go(self._add_panel(finish=True), None)
        self.home.pass_time(1)
        assert max(self.receipts(), key=lambda job: job.created_at).phase is P.CONSUMED
        assert self._repair() is None


def _health() -> PanelHealth:
    return PanelHealth(
        version=artifact().version_name,
        panel_id="panel",
        build="release",
        config_hash="01234567",
        package=PACKAGE_ID,
    )


def test_install_sequences() -> None:
    run_state_machine_as_test(
        InstallMachine,
        settings=settings(
            max_examples=settings.default.max_examples, stateful_step_count=15
        ),
    )
