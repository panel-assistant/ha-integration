"""Random histories of first installs of one panel, on simulated time.

The real executor, job store, Repair and dialog progress reader run against a
panel that remembers what really happened to it. Home Assistant can be cut off
at any loop turn; panel steps can be refused, lose their answer or break.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable, Coroutine, Iterator
from contextlib import ExitStack, suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any, ClassVar
from unittest.mock import patch

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from hypothesis import Phase, settings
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
from custom_components.panel_assistant.entry_issues import async_reconcile_issues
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

    may_change: Callable[[InstallPhase], bool]
    on_fault: Callable[[Fault], None]

    def __post_init__(self) -> None:
        super().__post_init__()
        # Broken promises. Raised where it is found, the worker would swallow one.
        self.wrong: list[str] = []
        self.fault: Fault | None = None
        self.quiet = False
        self.running = False
        # Private downloads, and the copy on the panel, by the install they are for.
        self.downloads: set[str] = set()
        self.copy: str | None = None
        self.package_installs: Counter[str] = Counter()
        # Whether it ever held the approved build.
        self.held_it = False
        self.on_step: Callable[[str], None] = lambda _step: None
        self.listen()

    def must(self, holds: bool, broken: str) -> None:
        if not holds:
            self.wrong.append(broken)

    def listen(self) -> None:
        answers = self.running and not self.quiet
        self.health_error = None if answers else CannotConnectError()

    def hold(self, found: str) -> None:
        """Hold no app, the approved build, or one an install may not touch."""
        self.target_installed = self.running = found != "empty"
        self.installed_bytes = artifact().apk_size if found == "this build" else None
        self.held_it |= found == "this build"
        self.copy = None
        self.listen()

    async def _at(self, step: str, effect: Callable[[], None]) -> bool:
        """Do one step; False when the panel refused it."""
        self.on_step(step)
        await _take_a_while()
        fault = self.fault
        if fault is None or fault.step != step:
            effect()
            await _take_a_while()
            return True
        self.fault = None
        self.on_fault(fault)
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
        self.must(not self.target_installed, "downloaded for a panel with the app")
        await self._at("download", lambda: self.downloads.add(args[3]))
        return await super().async_download(*args)

    async def async_cleanup_local(self, hass: HomeAssistant, job_id: str) -> None:
        await self._at("local cleanup", lambda: self.downloads.discard(job_id))

    async def async_stage(self, *args: Any, **kwargs: Any) -> Any:
        def copied() -> None:
            self.copy = Path(args[4]).stem

        self.must(self.may_change(P.STAGING), "copied without leave")
        await self._at("stage", copied)
        return await super().async_stage(*args, **kwargs)

    async def async_install(
        self, *_args: Any, before_install: Any, **_kwargs: Any
    ) -> InstallOutcome:
        await before_install()
        self.must(self.may_change(P.INSTALLING), "installed without leave")
        self.must(self.copy is not None, "installed without a copy")
        self.must(not self.target_installed, "a first install replaced an app")

        def installed() -> None:
            self.package_installs[self.copy or ""] += 1
            self.target_installed = self.held_it = True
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

        self.must(self.may_change(P.LAUNCHING), "launched without leave")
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
        self.panel.on_fault = lambda fault: self._met_a_fault(
            fault.kind == "broken" or fault.step in {"download", "local cleanup"}
        )
        self.panel.may_change = self._may_change
        self.pin = PinnedPanelTarget(
            original=normalize_address(TARGET.address),
            pinned=normalize_address(TARGET.pinned_address),
        )
        # The save of the job store that fails next, counted down.
        self.bad_save = 0
        self.save_lands = False
        self.approved = 0
        # Every ending seen, and each time the owner cleared the Repair.
        self.endings: dict[str, tuple[str, bool]] = {}
        self.cleared: list[str] = []
        # When a Try again was last refused, which raises the Repair again.
        self.refused_at = ""
        # Each time Home Assistant went down, and whether by a power cut.
        self.downs: list[tuple[datetime, bool]] = []
        # Installs a fault left with no worker since the last start.
        self.left: set[str] = set()
        save = Store.async_save
        self.home = VirtualHome(Path(folder), self._start)
        for owner, name, value in (
            (Store, "async_save", lambda store, data: self._save(save, store, data)),
            (InstallExecutor, "_async_run", self._run(InstallExecutor._async_run)),
            (
                InstallExecutor,
                "_worker_done",
                self._worker_done(InstallExecutor._worker_done),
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

    def _met_a_fault(self, stops_a_worker: bool) -> None:
        self.faults += 1
        self.may_stop |= stops_a_worker

    def _may_change(self, phase: InstallPhase) -> bool:
        """Whether the stored install allows this change of the panel right now."""
        jobs = [(job.phase, job.cancel_requested) for job in self._unfinished()]
        return jobs == [(phase, False)]

    def _run(self, real: Any) -> Any:
        async def run(executor: InstallExecutor, job_id: str) -> None:
            again = job_id in executor._nonrestartable_workers
            self.panel.must(not again, "a stopped worker was run again")
            self.may_stop = False
            await real(executor, job_id)

        return run

    def _worker_done(self, real: Any) -> Any:
        """Only a fault may stop a worker before its install has ended."""

        def done(executor: InstallExecutor, job_id: str, task: Any) -> None:
            real(executor, job_id, task)
            unfinished = any(job.phase in LIVE_WORK for job in self._unfinished())
            if unfinished and executor._hass.is_running:
                self.panel.must(self.may_stop, "a worker stopped for no reason")
                self.left.add(job_id)

        return done

    # Known defects, each let through in one situation

    def _unsaved(self, at: str, delay: int) -> bool:
        """What a receipt did last before going down may be missing elsewhere.

        The receipt is on disk at once, its entry a second later. Its report
        follows as soon as the receipt is read back, and a start raises or ends
        the Repair by that report. A start never compares the receipts again.
        """
        before = [(down - datetime.fromisoformat(at), cut) for down, cut in self.downs]
        return any(
            timedelta(0) <= gap <= timedelta(seconds=delay + 1 if cut else 0)
            for gap, cut in before
        )

    async def _start(self, hass: HomeAssistant) -> None:
        # Faults this process has met, whether one may have stopped the present
        # worker, and what its owner has open.
        self.faults, self.may_stop = 0, False
        self.dialogs: list[asyncio.Task[None]] = []
        self.watching: list[asyncio.Task[Any]] = []
        hass.data[install_jobs._MANAGER_DATA_KEY] = InstallJobManager(
            hass, now=self._now
        )
        self.left -= {receipt.job_id for receipt in self._unfinished()}
        await async_reconcile_issues(hass)
        await _async_resume_install_jobs(hass)
        if self.faults:
            self.left |= {receipt.job_id for receipt in self._unfinished()}
        for entry in hass.config_entries.async_entries(DOMAIN):
            if self.panel.health_error is None:
                executor = await async_get_install_executor(hass)
                await executor.async_reconcile_entry(
                    entry.entry_id, entry.data[CONF_ADDRESS], _health()
                )
                waiting = any(job.phase not in LIVE_WORK for job in self._unfinished())
                self.panel.must(not waiting or self.faults > 0, "added, yet unclaimed")

    async def _save(self, real: Any, store: Store[Any], data: Any) -> None:
        if store.key.startswith(install_jobs._STORE_KEY) and self.bad_save:
            self.bad_save -= 1
            if not self.bad_save:
                self._met_a_fault(stops_a_worker=True)
                if self.save_lands:
                    await real(store, data)
                    self.left.update(
                        receipt.job_id
                        for receipt in self._unfinished()
                        if receipt.phase is P.APPROVED
                    )
                raise OSError("the disk refused")
        await real(store, data)

    async def _verify(self, *_args: Any, **_kwargs: Any) -> None:
        self.panel.on_step("verify")
        await _take_a_while()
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

    async def _reach(self, step: str, turns: int, task: asyncio.Task[Any]) -> None:
        """Let this go on until some turns into the step, or to its end."""
        here = asyncio.Event()
        self.panel.on_step = lambda at: here.set() if at == step else None
        self.panel.on_step("start")
        reached = asyncio.create_task(here.wait())
        await asyncio.wait({task, reached}, return_when=asyncio.FIRST_COMPLETED)
        reached.cancel()
        for _ in range(turns):
            await asyncio.sleep(0)

    def _go(
        self, work: Coroutine[Any, Any, None], pause: tuple[str, int] | None = None
    ) -> None:
        """Start something; leave it some turns into a step, or let it end."""

        async def advance() -> asyncio.Task[None]:
            task = asyncio.create_task(work)
            await self._reach(*(pause or ("end", 0)), task)
            return task

        self.home.clock.now += 1
        self.dialogs.append(self.home.run(advance()))
        self._look_at_dialogs()

    def _look_at_dialogs(self) -> None:
        for dialog in self.dialogs:
            if dialog.done():
                dialog.result()

    # What the owner does

    async def _add_panel(self, finish: bool) -> None:
        """The add dialog, from its Install press; ``finish`` completes setup."""
        hass = self.home.hass
        plan = install_plan_sha256(TARGET, artifact(), CREDENTIAL_ID)
        with suppress(InstallJobError):
            manager = await async_get_install_job_manager(hass)
            executor = await async_get_install_executor(hass)
            try:
                receipt, _ = await manager.async_create_or_join(
                    TARGET, artifact(), plan, CREDENTIAL_ID
                )
            finally:
                executor.async_look_soon()
            if await executor.async_ensure_job(receipt.job_id) is None:
                receipt = await manager.async_get(receipt.job_id)
                if receipt.phase in LIVE_WORK:
                    await executor.async_end_stalled_jobs(
                        stopped_serial=receipt.target.adb_serial
                    )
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
            if not waiter.cancelled() and not waiter.exception() and finish:
                await self._finish(executor, receipt.job_id)

    async def _finish(self, executor: InstallExecutor, job_id: str) -> bool:
        """Turn a healthy install into an entry, as the dialog does."""
        owner = f"dialog_{id(asyncio.current_task())}"
        result = await executor.async_verify_finalization(job_id, owner)
        if result.outcome is not FinalizationOutcome.VERIFIED:
            return False
        self.panel.must(not self.panel.health_error, "added without a last look")
        entries = self.home.hass.config_entries
        entry = next(iter(entries.async_entries(DOMAIN)), None)
        if entry is None:
            entry = MockConfigEntry(domain=DOMAIN, data={CONF_ADDRESS: TARGET.address})
            entry.add_to_hass(self.home.hass)
            entries._async_schedule_save()
        await executor.async_consume_finalization(job_id, owner, entry.entry_id)
        ended = {job.job_id: job.phase for job in self.receipts()}[job_id]
        self.panel.must(
            ended is P.CONSUMED or self.faults > 0, "added, but its install is not"
        )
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

        faults = self.faults
        with patch.object(hass.config_entries.flow, "async_init", finalize):
            refused = await flow._async_retry()
        executor = await async_get_install_executor(hass)

        def carried_on() -> bool:
            return self.faults > faults or all(
                job.job_id in executor._tasks
                for job in self._unfinished()
                if job.phase in LIVE_WORK
            )

        for _ in range(100):
            if not carried_on():
                # Another press may be about to start the one it saved.
                await asyncio.sleep(0)
        self.panel.must(
            carried_on(), "Try again left an install that nobody carries on"
        )
        if refused is not None:
            self.refused_at = self._now()
            return
        told = await async_failure_events(hass, ISSUE_ID)
        if await async_clear_judged_failure(hass, ISSUE_ID, flow._retry_judged):
            self._repair_cleared(told)

    async def _clear_error(self) -> None:
        flow = InstallerFailureFlow()
        flow.hass = self.home.hass
        bind_issue(flow, ISSUE_ID)
        told = await async_failure_events(flow.hass, ISSUE_ID)
        await flow.async_step_clear_error({})
        self._repair_cleared(told)

    def _repair_cleared(self, told: list[dict[str, Any]]) -> None:
        ir.async_delete_issue(self.home.hass, DOMAIN, ISSUE_ID)
        # An install that failed just now, and is not reported yet, was not
        # what the owner cleared: its Repair may still come.
        last = max(self.receipts(), key=lambda job: job.updated_at)
        unseen = (
            last.phase in {P.FAILED, P.RECOVERY_REQUIRED}
            and last.updated_at > max(self.cleared, default="")
            and last.job_id not in {event.get("job_id") for event in told}
        )
        self.cleared.append(last.updated_at if unseen else self._now())

    pauses = st.none() | st.tuples(
        st.sampled_from(["start", *sorted(ANSWERS), "verify"]), st.integers(0, 40)
    )
    faults = st.none() | st.builds(
        Fault,
        step=st.sampled_from(sorted(ANSWERS)),
        kind=st.sampled_from(["refused", "lost", "broken"]),
        happened=st.booleans(),
    )
    adds: ClassVar = {
        "pause": pauses,
        "finish": st.booleans(),
        "fault": faults,
        "quiet": st.booleans(),
        "found": st.sampled_from(
            ["as left", "empty", "empty", "this build", "another build"]
        ),
    }

    @initialize(**adds)
    def start_with_an_install(self, **how: Any) -> None:
        self.add_panel(**how)

    @rule(**adds)
    def add_panel(
        self,
        pause: tuple[str, int] | None,
        finish: bool,
        fault: Fault | None,
        quiet: bool,
        found: str,
    ) -> None:
        """Add the panel, as the last install left it or changed since."""
        self.panel.fault = fault or self.panel.fault
        self.panel.quiet = quiet
        self.panel.listen()
        if found != "as left" and not self._unfinished():
            self.panel.hold(found)
        self._go(self._add_panel(finish), pause)

    @precondition(lambda self: self.watching)
    @rule()
    def close_dialog(self) -> None:
        """Closing the dialog only stops watching; the install carries on."""
        for task in self.watching:
            task.cancel()
        self.watching = []

    @precondition(lambda self: self._unfinished())
    @rule(
        step=st.sampled_from(["start", "download", "stage"]),
        turns=st.integers(0, 20),
        beside=st.booleans(),
    )
    def cancel(self, step: str, turns: int, beside: bool) -> None:
        """The owner cancels, perhaps just as another dialog finishes it."""
        job_id = self._unfinished()[0].job_id

        async def cancel() -> None:
            executor = await async_get_install_executor(self.home.hass)
            if worker := executor._tasks.get(job_id):
                await self._reach(step, turns, worker)
            ending = asyncio.create_task(executor.async_cancel_job(job_id))
            if beside:
                await self._reach("local cleanup", turns, ending)
                await self._finish(executor, job_id)
            with suppress(InstallJobError):
                await ending
                # The worker may move on just before it is asked: press again.
                for _ in UNTOUCHED:
                    if self._may_cancel():
                        await executor.async_cancel_job(job_id)
                self.panel.must(not self._may_cancel(), "a cancel was ignored")

        self._go(cancel())

    @precondition(lambda self: self._repair() is not None)
    @rule(pause=pauses, fault=faults)
    def try_again(self, pause: tuple[str, int] | None, fault: Fault | None) -> None:
        self.panel.fault = fault or self.panel.fault
        self._go(self._try_again(), pause)

    @precondition(lambda self: self._repair() is not None)
    @rule()
    def clear_error(self) -> None:
        self._go(self._clear_error())

    # What else happens

    @precondition(lambda self: not self.bad_save)
    @rule(save=st.integers(1, 6), lands=st.booleans())
    def break_save(self, save: int, lands: bool) -> None:
        self.bad_save, self.save_lands = save, lands

    @rule(cut=st.booleans(), fault=faults)
    def restart(self, cut: bool, fault: Fault | None) -> None:
        self.panel.fault = fault or self.panel.fault
        if cut:
            self.home.cut_power()
        else:
            self.home.stop()
        self.downs.append((self.home.clock.utcnow(), cut))
        self.home.clock.now += 1
        self.home.start()

    @rule(seconds=st.sampled_from([60, 16 * 60, 25 * 60 * 60]))
    def wait(self, seconds: int) -> None:
        self.home.pass_time(seconds)
        self._look_at_dialogs()

    # What must hold

    def _unfinished(self) -> list[InstallJobReceipt]:
        return [receipt for receipt in self.receipts() if not receipt.is_terminal]

    def _may_cancel(self) -> bool:
        """Whether an install that has not changed the panel still goes on."""
        return any(
            job.phase in {*UNTOUCHED, P.STAGING} and not job.cancel_requested
            for job in self._unfinished()
        )

    def _repair(self) -> ir.IssueEntry | None:
        return ir.async_get(self.home.hass).async_get_issue(DOMAIN, ISSUE_ID)

    @invariant()
    def receipts_tell_the_truth(self) -> None:
        panel = self.panel
        assert not panel.wrong
        entries = self.home.hass.config_entries
        for receipt in self.receipts():
            install = install_executor._execution_id(receipt)
            installs = panel.package_installs[install]
            phase, stage = receipt.phase, receipt.failure_stage
            assert installs <= 1, "the package was installed twice"
            if receipt.installed_by_job:
                assert installs == 1
            elif phase in {P.INSTALLED, P.LAUNCHING, P.HEALTH_CHECK, P.CONSUMED}:
                assert installs == 0, "an install passed for one already there"
            if receipt.cancel_requested or (
                phase is P.FAILED
                and stage in {None, *UNTOUCHED, P.STAGING, P.INSTALLING}
            ):
                assert installs == 0, "the panel was changed, not left as it was"
            # How far it came: every step from the launch on, and a refused
            # install, begins by removing the copy.
            if phase in {P.CANCELLED, P.HEALTH_CHECK, P.HEALTHY_UNCLAIMED, P.CONSUMED}:
                assert panel.copy != install, "the copy was left on the panel"
            if stage in {P.HEALTH_CHECK, P.HEALTHY_UNCLAIMED} or (
                phase is P.FAILED and stage in {P.INSTALLING, P.LAUNCHING}
            ):
                assert panel.copy != install, "the copy was left on the panel"
            if phase in {P.HEALTHY_UNCLAIMED, P.CONSUMED}:
                assert panel.held_it, "nothing was ever installed"
            if phase is P.CONSUMED:
                assert entries.async_get_entry(
                    receipt.consumed_entry_id or ""
                ) or self._unsaved(receipt.updated_at, 1)
            if receipt.is_terminal or phase in {
                P.LAUNCHING,
                P.HEALTH_CHECK,
                P.HEALTHY_UNCLAIMED,
            }:
                assert install not in panel.downloads, "the download was left behind"
            reason = receipt.result_subcode or ""
            if reason in {"job:stalled", "job:worker_stopped"}:
                assert receipt.job_id in self.left, "nobody carried the install on"
            failed = phase in {P.FAILED, P.RECOVERY_REQUIRED} and not (
                stage is P.HEALTHY_UNCLAIMED and reason in QUIET_ENDINGS
            )
            if failed or phase is P.CONSUMED:
                self.endings[receipt.job_id] = (receipt.updated_at, failed)

    def teardown(self) -> None:
        try:
            self._settle()
            if self._repair() is not None:
                self._add_it_after_all()
        finally:
            self.stack.close()

    def _settle(self) -> None:
        """A day without trouble: every install ends, and the Repair is right."""
        self.panel.fault, self.bad_save = None, 0
        self.panel.quiet = False
        self.panel.listen()
        self.wait(25 * 60 * 60)
        self.receipts_tell_the_truth()
        assert not self._unfinished(), "an unfinished install owns the panel"

        # The Repair says how the newest install ended, unless its owner has
        # cleared it since. Two things in one second leave the order unknown, and
        # what was not saved in time leaves what came before it.
        events = [("", False), *((at, False) for at in self.cleared)]
        events += self.endings.values()
        newest = max(events)[0]
        right: set[bool] = set()
        at = newest
        while True:
            right |= {failed for when, failed in events if when == at}
            if not at or not self._unsaved(at, 0):
                break
            at = max(when for when, _ in events if when < at)
        repair = self._repair()
        if repair is None:
            assert False in right, "no Repair for an install that failed"
            return
        told = self.home.run(async_failure_events(self.home.hass, ISSUE_ID))
        if right == {False} and self.refused_at >= newest:
            # Pressed twice: one Try again finished, the other was refused after it.
            assert told[-1]["kind"] == "retry_hold"
            return
        assert True in right, "a Repair for a panel that was added or cleared"
        if right == {True}:
            # A refused Try again is noted after the install it was about.
            last = [event for event in told if event["kind"] == "install"][-1]
            assert at <= self.endings[last["job_id"]][0] <= newest

    def _add_it_after_all(self) -> None:
        """Whatever went wrong, a sound panel can be added, and the Repair goes."""
        self.panel.hold("empty")
        self._go(self._add_panel(finish=True))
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


@pytest.mark.parametrize(
    ("fault", "cancel_at", "cut"),
    [
        *(
            (Fault(step, kind, happened=True), None, None)
            for step in sorted(ANSWERS)
            for kind in ("refused", "lost")
        ),
        *((None, step, None) for step in ("preflight", "download", "stage")),
        *((None, None, cut) for cut in (False, True)),
    ],
)
def test_one_thing_happens(
    fault: Fault | None, cancel_at: str | None, cut: bool | None
) -> None:
    """Each fault, a cancel at each early step and a restart, each on its own."""
    machine = InstallMachine()
    try:
        machine.start_with_an_install(
            pause=(cancel_at, 4) if cancel_at else None,
            finish=False,
            fault=fault,
            quiet=False,
            found="empty",
        )
        if cancel_at:
            machine.cancel(step="start", turns=0, beside=False)
        if cut is not None:
            machine.restart(cut=cut, fault=None)
        machine.receipts_tell_the_truth()
    finally:
        machine.teardown()


@pytest.fixture
def machine() -> Iterator[InstallMachine]:
    machine = InstallMachine()
    try:
        yield machine
    finally:
        machine.teardown()


REFUSED_DOWNLOAD = Fault("download", "refused", happened=False)


def _install(
    machine: InstallMachine,
    fault: Fault | None = None,
    pause: tuple[str, int] | None = None,
) -> None:
    machine.add_panel(pause=pause, finish=True, fault=fault, quiet=False, found="empty")


def _cut_power(machine: InstallMachine) -> None:
    """Within the ten seconds Home Assistant takes to save its Repairs."""
    machine.home.pass_time(1)
    machine.restart(cut=True, fault=None)


def test_a_failed_install_keeps_its_repair_through_a_power_cut(
    machine: InstallMachine,
) -> None:
    _install(machine, REFUSED_DOWNLOAD)
    machine.home.pass_time(1)
    told = machine._repair()
    assert told is not None
    _cut_power(machine)
    kept = machine._repair()
    assert kept is not None
    assert kept.translation_key == told.translation_key
    assert kept.translation_placeholders == told.translation_placeholders


def test_a_repair_ended_by_a_later_install_stays_away_after_a_power_cut(
    machine: InstallMachine,
) -> None:
    _install(machine, REFUSED_DOWNLOAD)
    machine.wait(60)
    assert machine._repair() is not None
    _install(machine)
    machine.home.pass_time(1)
    assert machine._repair() is None
    _cut_power(machine)
    assert machine._repair() is None


def test_a_cleared_install_repair_stays_away_after_a_power_cut(
    machine: InstallMachine,
) -> None:
    _install(machine, REFUSED_DOWNLOAD)
    machine.wait(60)
    machine.clear_error()
    assert machine._repair() is None
    _cut_power(machine)
    assert machine._repair() is None


def test_a_failure_whose_save_landed_with_an_error_has_its_repair(
    machine: InstallMachine,
) -> None:
    _install(machine, REFUSED_DOWNLOAD, pause=("download", 0))
    # The receipt's details are saved first, then the receipt.
    machine.break_save(save=2, lands=True)
    machine.home.pass_time(1)
    assert [job.phase for job in machine.receipts()] == [P.FAILED]
    assert machine._repair() is not None
    _cut_power(machine)
    assert machine._repair() is not None


def test_a_failure_that_never_reached_the_disk_has_no_repair_yet(
    machine: InstallMachine,
) -> None:
    _install(machine, REFUSED_DOWNLOAD, pause=("download", 0))
    machine.break_save(save=2, lands=False)
    machine.home.pass_time(1)
    assert [job.is_terminal for job in machine.receipts()] == [False]
    assert machine._repair() is None


def test_an_install_ended_at_a_start_by_a_save_with_an_error_has_its_repair(
    machine: InstallMachine,
) -> None:
    _install(machine, pause=("stage", 0))
    machine.break_save(save=2, lands=True)
    machine.restart(cut=True, fault=None)
    machine.home.pass_time(1)
    assert [job.phase for job in machine.receipts()] == [P.FAILED]
    assert machine._repair() is not None


def test_install_sequences() -> None:
    examples = settings().max_examples // 2
    shorten = [Phase.shrink] if examples > 100 else []
    run_state_machine_as_test(
        InstallMachine,
        settings=settings(
            max_examples=examples,
            stateful_step_count=15,
            phases=[Phase.generate, *shorten],
        ),
    )
