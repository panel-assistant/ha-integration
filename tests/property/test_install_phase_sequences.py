"""Random histories of the install job store, checked against a small model.

The real ``InstallJobManager`` runs over real ``.storage`` files. The model below
restates, from the module's prose, which phase may follow which and what a
restart, a cancel or an ending does to a job; it reads none of the code's tables.
Saves can fail, be swallowed or be cut off by a power cut at any write.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import ExitStack
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers.storage import Store
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    precondition,
    rule,
    run_state_machine_as_test,
)

from custom_components.panel_assistant import install_jobs
from custom_components.panel_assistant.install_jobs import InstallJobManager
from custom_components.panel_assistant.install_receipt import (
    InstallEndReason,
    InstallJobError,
    InstallJobReceipt,
    InstallJobStoreError,
    InstallPhase,
    InstallResultCode,
    InstallTarget,
    install_plan_sha256,
)

from ..install_executor_harness import CREDENTIAL_ID, OTHER_CREDENTIAL_ID, artifact
from .virtual_home import VirtualHome

P = InstallPhase
R = InstallResultCode
ENTRY_ID = "01M1J723MDQ69QDQVCRXKYZBJV"

# The caps are lowered so that a short history can reach them.
MAX_ACTIVE = 2
MAX_UNFINISHED = 3
MAX_ENDED = 3
MAX_CLAIMS = 3
KEEP_ENDED_SECONDS = 7 * 24 * 60 * 60

PATH = (
    P.APPROVED,
    P.AUTHORIZING,
    P.PREFLIGHT,
    P.DOWNLOADING,
    P.ARTIFACT_READY,
    P.REVALIDATING,
    P.STAGING,
    P.INSTALLING,
    P.INSTALLED,
    P.LAUNCHING,
    P.HEALTH_CHECK,
    P.HEALTHY_UNCLAIMED,
    P.CONSUMED,
)
ENDED = {P.CONSUMED, P.CANCELLED, P.FAILED, P.RECOVERY_REQUIRED}
# Nothing has been sent to the panel; from STAGING a copy may be on it, and from
# INSTALLING the package may be.
UNTOUCHED = set(PATH[:6])
CANCELLABLE = {*UNTOUCHED, P.STAGING}
# How far to carry an install; half the time to where it may change the panel.
GOALS = st.sampled_from(PATH) | st.sampled_from(PATH[6:10])
FAILS_WITH = {
    P.AUTHORIZING: R.AUTHORIZATION_FAILED,
    P.PREFLIGHT: R.PREFLIGHT_REJECTED,
    P.DOWNLOADING: R.ARTIFACT_REJECTED,
    P.ARTIFACT_READY: R.ARTIFACT_REJECTED,
    P.REVALIDATING: R.PREFLIGHT_REJECTED,
    P.STAGING: R.TRANSPORT_FAILED,
    P.INSTALLING: R.INSTALL_FAILED,
    P.INSTALLED: R.INSTALL_FAILED,
    P.LAUNCHING: R.LAUNCH_FAILED,
    P.HEALTH_CHECK: R.HEALTH_CHECK_FAILED,
}


@dataclass(frozen=True)
class Job:
    """What the store should hold of one job."""

    target: InstallTarget
    key: str
    updated: int
    phase: InstallPhase = P.APPROVED
    revision: int = 0
    claims: int = 0
    cancel: bool = False
    root_mode: str | None = None
    size: int | None = None
    healthy: bool = False
    installed_by_job: bool = False
    result: InstallResultCode | None = None
    stage: InstallPhase | None = None
    reason: str | None = None
    entry: str | None = None


type Jobs = dict[str, Job]


def _facts(target: InstallTarget) -> set[str]:
    """What names one panel; two installs may share none of it."""
    return {target.address, target.pinned_address, target.adb_serial}


def _target(panel: int, only: str | None) -> InstallTarget:
    """A panel as first met, or later with ``only`` one of its names unchanged."""
    name, pin, serial = (
        panel + 100 * (only not in {None, fact}) for fact in ("name", "pin", "serial")
    )
    return InstallTarget(
        address=f"panel{name}.local",
        pinned_address=f"192.168.1.{pin + 1}",
        adb_serial=f"SERIAL-{serial}",
        model="Test Panel",
        primary_abi="arm64-v8a",
        android_sdk=34,
    )


@dataclass
class Trouble:
    """What happens to one coming save of the job store."""

    kind: str
    save: int
    lands: bool
    met: bool = False


class InstallPhaseMachine(RuleBasedStateMachine):
    """Drive the job manager and the model side by side."""

    def __init__(self) -> None:
        super().__init__()
        self.jobs: Jobs = {}
        self.approved = 0
        # The jobs this Home Assistant process may advance.
        self.claimed: set[str] = set()
        self.trouble: Trouble | None = None
        self.stack = ExitStack()
        folder = self.stack.enter_context(TemporaryDirectory())
        save = Store.async_save
        for owner, name, value in (
            (install_jobs, "_MAX_ACTIVE_JOBS", MAX_ACTIVE),
            (install_jobs, "_MAX_UNFINISHED_JOBS", MAX_UNFINISHED),
            (install_jobs, "_MAX_TERMINAL_JOBS", MAX_ENDED),
            (install_jobs, "_MAX_ATTEMPTS", MAX_CLAIMS),
            (install_jobs, "token_hex", self._token),
            (Store, "async_save", lambda store, data: self._save(save, store, data)),
        ):
            self.stack.enter_context(patch.object(owner, name, value))
        self.home = self.stack.enter_context(
            VirtualHome(Path(folder), self._start_manager)
        )

    def _token(self, _size: int) -> str:
        self.approved += 1
        return f"{self.approved:032x}"

    def teardown(self) -> None:
        self.stack.close()

    async def _start_manager(self, hass: HomeAssistant) -> None:
        self.claimed = set()
        self.manager = InstallJobManager(
            hass,
            now=lambda: self.home.clock.utcnow().isoformat(timespec="seconds"),
        )

    # What the model expects

    def _now(self) -> int:
        return int(self.home.clock.timestamp())

    def _pick(self, pick: int) -> tuple[str, Job]:
        jobs = sorted(self.jobs.items(), key=lambda item: item[1].phase in ENDED)
        return jobs[pick % len(jobs)]

    def _with(self, job_id: str, job: Job, **changes: Any) -> Jobs:
        """The store after this change: old ended jobs are dropped by any write."""
        changed = replace(
            job, revision=job.revision + 1, updated=self._now(), **changes
        )
        return self._kept({**self.jobs, job_id: changed})

    def _kept(self, jobs: Jobs) -> Jobs:
        ended = sorted(
            (job_id for job_id in jobs if jobs[job_id].phase in ENDED),
            key=lambda job_id: jobs[job_id].updated,
            reverse=True,
        )
        keep = {
            job_id
            for job_id in ended[:MAX_ENDED]
            if jobs[job_id].updated >= self._now() - KEEP_ENDED_SECONDS
        }
        return {
            job_id: job
            for job_id, job in jobs.items()
            if job.phase not in ENDED or job_id in keep
        }

    # Doing it, and comparing

    def _stored(self) -> Jobs:
        return {
            receipt.job_id: _job(receipt)
            for receipt in self.home.run(self.manager.async_list())
        }

    async def _save(
        self, real: Callable[..., Awaitable[None]], store: Store[Any], data: Any
    ) -> None:
        trouble = self.trouble
        if trouble is None or not store.key.startswith(install_jobs._STORE_KEY):
            return await real(store, data)
        trouble.save -= 1
        if trouble.save != 0:
            return await real(store, data)
        trouble.met = True
        if trouble.lands:
            await real(store, data)
        if trouble.kind == "error":
            raise OSError("the disk refused")
        if trouble.kind == "power cut":
            self.dark.set()
            await asyncio.Event().wait()
        return None

    async def _outcome(self, work: Awaitable[object]) -> InstallJobError | str | None:
        """How a change ended: None when it reported success."""
        self.dark = asyncio.Event()
        task = asyncio.ensure_future(work)
        dark = asyncio.ensure_future(self.dark.wait())
        await asyncio.wait({task, dark}, return_when=asyncio.FIRST_COMPLETED)
        if not task.done():
            return "power cut"
        dark.cancel()
        try:
            await task
        except InstallJobError as err:
            return err
        return None

    def _change(self, work: Awaitable[object], after: Jobs | None) -> None:
        """Try one change; ``after`` is the store it leaves, None if refused."""
        dropped: set[str] = set()
        outcome = self.home.run(self._outcome(work))
        trouble = self.trouble
        if trouble and trouble.met:
            self.trouble = None
        self.home.clock.now += 1
        if outcome == "power cut":
            self.home.crash()
        elif isinstance(outcome, InstallJobStoreError) and trouble and trouble.met:
            # After an unverified write this process may not advance the job it
            # was about. The others go on.
            assert after is not None
            dropped = {
                job_id for job_id in after if after[job_id] != self.jobs.get(job_id)
            } & self.claimed
            self.claimed -= dropped
        else:
            assert (outcome is None) == (after is not None), repr(outcome)
            if isinstance(outcome, InstallJobStoreError):
                assert self.home.hass.state is CoreState.stopping, "a sound disk"
            self.jobs = self.jobs if after is None else after
            assert self._stored() == self.jobs
            self.claimed &= {
                job_id
                for job_id, job in self.jobs.items()
                if job.phase not in {*ENDED, P.HEALTHY_UNCLAIMED}
            }
            return
        # Interrupted: all of the change is stored, or none of it.
        stored = self._stored()
        assert stored in (self.jobs, after)
        self.jobs = stored
        for job_id in sorted((dropped | self.claimed) & {*stored}):
            job = stored[job_id]
            if job.phase not in {*ENDED, P.HEALTHY_UNCLAIMED}:
                self._move(job_id, job, PATH[PATH.index(job.phase) + 1], False)

    # What can happen

    @initialize(goal=GOALS, cleanup=st.none() | st.booleans(), cancelled=st.booleans())
    def start_with_an_install(
        self, goal: InstallPhase, cleanup: bool | None, cancelled: bool
    ) -> None:
        self.install(0, None, CREDENTIAL_ID)
        self.work(0, goal, False, cleanup)
        if cancelled:
            self.ask_to_cancel(0, behind=False, go_on=True)

    @rule(
        panel=st.integers(0, MAX_UNFINISHED),
        only=st.sampled_from([None, "name", "pin", "serial"]),
        key=st.sampled_from([CREDENTIAL_ID, OTHER_CREDENTIAL_ID]),
    )
    def install(self, panel: int, only: str | None, key: str) -> None:
        """Approve an install: of a free panel, or of one already owned."""
        target = _target(panel, only)
        live = [job for job in self.jobs.values() if job.phase not in ENDED]
        owner = next((job for job in live if _facts(job.target) & _facts(target)), None)
        if owner is not None:
            same = (owner.target, owner.key) == (target, key)
            after = self.jobs if same else None
        elif (
            len(live) >= MAX_UNFINISHED
            or sum(job.phase is not P.HEALTHY_UNCLAIMED for job in live) >= MAX_ACTIVE
        ):
            after = None
        else:
            job = Job(target, key, self._now())
            after = {**self._kept(self.jobs), f"{self.approved + 1:032x}": job}
        plan = install_plan_sha256(target, artifact(), key)
        self._change(
            self.manager.async_create_or_join(target, artifact(), plan, key), after
        )

    @precondition(lambda self: self.jobs)
    @rule(pick=st.integers(0, 6), behind=st.booleans(), cleaned=st.booleans())
    def claim(self, pick: int, behind: bool, cleaned: bool) -> None:
        self._claim(*self._pick(pick), behind, cleaned)

    def _claim(self, job_id: str, job: Job, behind: bool, cleaned: bool) -> None:
        """Take a job over for this process, as its worker does first."""
        claimed = False
        if behind or job.phase in {*ENDED, P.HEALTHY_UNCLAIMED}:
            after = None
        elif job_id in self.claimed:
            after = self.jobs
        elif job.claims >= MAX_CLAIMS or job.phase in {
            P.STAGING,
            P.INSTALLING,
            P.LAUNCHING,
        }:
            # A step that may have changed the panel is never run again.
            if job.claims >= MAX_CLAIMS:
                ending = (P.RECOVERY_REQUIRED, "job:attempts_exhausted")
            elif job.phase is P.STAGING:
                ending = (P.FAILED, "job:interrupted_staging")
            else:
                ending = (P.RECOVERY_REQUIRED, "job:interrupted_mutation")
            after = (
                self._with(
                    job_id,
                    job,
                    phase=ending[0],
                    claims=min(job.claims + 1, MAX_CLAIMS),
                    result=R.TRANSPORT_FAILED
                    if ending[0] is P.FAILED
                    else R.VERIFICATION_REQUIRED,
                    stage=job.phase,
                    reason=ending[1],
                )
                if cleaned
                else None
            )
        else:
            after = self._with(job_id, job, claims=job.claims + 1)
            claimed = True
        self._change(
            self.manager.async_claim(
                job_id,
                job.revision - behind,
                cleanup_confirmed_revision=job.revision if cleaned else None,
            ),
            after,
        )
        # Only a claim that reported success may be used.
        if claimed and self.jobs is after:
            self.claimed.add(job_id)

    def _move(self, job_id: str, job: Job, phase: InstallPhase, behind: bool) -> None:
        """Ask for one phase with the facts it needs; the model says if it may."""
        satisfied = job.phase is P.PREFLIGHT and phase is P.INSTALLED
        facts: dict[str, Any] = {}
        changes: dict[str, Any] = {}
        if phase is P.DOWNLOADING or satisfied:
            facts["preflight_root_mode"] = changes["root_mode"] = "rootless"
        if phase is P.ARTIFACT_READY or satisfied:
            facts["actual_apk_bytes"] = changes["size"] = artifact().apk_size
        if phase is P.INSTALLED and job.phase is P.INSTALLING:
            facts["installed_by_job"] = changes["installed_by_job"] = True
        if phase is P.HEALTHY_UNCLAIMED:
            facts["health_checked_at"] = self.manager._now()
            changes["healthy"] = True
        if phase is P.CONSUMED:
            facts["result_code"] = changes["result"] = R.ENTRY_CREATED
            facts["consumed_entry_id"] = changes["entry"] = ENTRY_ID
        if phase is P.CANCELLED:
            facts["result_code"] = changes["result"] = (
                R.CANCELLED_AFTER_STAGING_CLEANUP
                if job.phase is P.STAGING
                else R.CANCELLED_BY_USER
            )
        if phase in {P.FAILED, P.RECOVERY_REQUIRED}:
            facts["result_code"] = changes["result"] = (
                R.AMBIGUOUS_MUTATION
                if phase is P.RECOVERY_REQUIRED
                else FAILS_WITH.get(job.phase, R.TRANSPORT_FAILED)
            )
            facts["result_subcode"] = changes["reason"] = "test:reason"
            changes |= {"stage": job.phase, "healthy": False}

        if job.phase in ENDED or behind:
            allowed = False
        elif phase is P.CANCELLED:
            allowed = job.cancel and job.phase in CANCELLABLE
        elif phase is P.FAILED:
            allowed = job.phase in FAILS_WITH
        elif phase is P.RECOVERY_REQUIRED:
            allowed = job.phase not in UNTOUCHED
        else:
            following = PATH[PATH.index(job.phase) + 1]
            allowed = not job.cancel and (phase is following or satisfied)
        # A finished install waits for a dialog, not for its worker.
        allowed &= job_id in self.claimed or job.phase is P.HEALTHY_UNCLAIMED
        after = self._with(job_id, job, phase=phase, **changes) if allowed else None
        self._change(
            self.manager.async_transition(
                job_id, job.revision - behind, phase, **facts
            ),
            after,
        )

    @precondition(lambda self: self.jobs)
    @rule(
        pick=st.integers(0, 6),
        to=st.sampled_from([1, 2, -1, *sorted(ENDED)]),
        behind=st.booleans(),
    )
    def ask_for_any_phase(
        self, pick: int, to: int | InstallPhase, behind: bool
    ) -> None:
        """Ask for an ending, or for a phase that many steps along the path."""
        job_id, job = self._pick(pick)
        if isinstance(to, int):
            at = PATH.index(job.phase) if job.phase in PATH else 0
            to = PATH[(at + to) % len(PATH)]
        self._move(job_id, job, to, behind)

    @precondition(lambda self: self.jobs)
    @rule(
        pick=st.integers(0, 6),
        goal=GOALS,
        satisfied=st.booleans(),
        cleanup=st.none() | st.booleans(),
    )
    def work(
        self, pick: int, goal: InstallPhase, satisfied: bool, cleanup: bool | None
    ) -> None:
        """A worker takes a job over, carries it on and may touch the panel."""
        job_id, job = self._pick(pick)
        if job_id not in self.claimed:
            self._claim(job_id, job, False, True)
        while job_id in self.claimed:
            job = self.jobs[job_id]
            if job.cancel or PATH.index(job.phase) >= PATH.index(goal):
                break
            phase = PATH[PATH.index(job.phase) + 1]
            if satisfied and job.phase is P.PREFLIGHT:
                phase = P.INSTALLED
            elif phase is not P.CONSUMED:
                # No step may be left out.
                self._move(job_id, job, PATH[PATH.index(phase) + 1], False)
            self._move(job_id, job, phase, False)
        if cleanup is not None and job_id in self.claimed:
            self._touch(job_id, cleanup)

    @precondition(lambda self: self.jobs)
    @rule(pick=st.integers(0, 6), behind=st.booleans(), go_on=st.booleans())
    def ask_to_cancel(self, pick: int, behind: bool, go_on: bool) -> None:
        job_id, job = self._pick(pick)
        after: Jobs | None = None
        if job.phase in CANCELLABLE and not behind:
            after = self.jobs
            if not job.cancel:
                changed = replace(
                    job, revision=job.revision + 1, updated=self._now(), cancel=True
                )
                after = {**self.jobs, job_id: changed}
        self._change(
            self.manager.async_request_cancel(job_id, job.revision - behind), after
        )
        if go_on and job_id in self.claimed and self.jobs[job_id].cancel:
            # Its worker has not noticed yet.
            job = self.jobs[job_id]
            self._move(job_id, job, PATH[PATH.index(job.phase) + 1], False)
            self._touch(job_id, cleanup=True)
            self._touch(job_id, cleanup=False)

    @precondition(lambda self: self.jobs)
    @rule(
        pick=st.integers(0, 6),
        reason=st.sampled_from(list(InstallEndReason)),
        cleaned=st.booleans(),
    )
    def end(self, pick: int, reason: InstallEndReason, cleaned: bool) -> None:
        """End a job nobody advances: what the panel may hold decides how."""
        job_id, job = self._pick(pick)
        changes: dict[str, Any] = {"stage": job.phase, "reason": f"job:{reason}"}
        if job.phase in UNTOUCHED and (
            job.cancel or reason is InstallEndReason.OWNER_CANCELLED
        ):
            changes = {
                "phase": P.CANCELLED,
                "cancel": True,
                "result": R.CANCELLED_BY_USER,
            }
        elif job.phase in CANCELLABLE:
            changes |= {"phase": P.FAILED, "result": R.TRANSPORT_FAILED}
            if job.phase is P.APPROVED:
                changes |= {"stage": None, "reason": None}
        else:
            changes |= {
                "phase": P.RECOVERY_REQUIRED,
                "result": R.VERIFICATION_REQUIRED,
                "healthy": False,
            }
        allowed = cleaned and job.phase not in ENDED
        self._change(
            self.manager.async_end(
                job_id,
                job.revision,
                reason,
                cleanup_confirmed_revision=job.revision if cleaned else -1,
            ),
            self._with(job_id, job, **changes) if allowed else None,
        )

    def _touch(self, job_id: str, cleanup: bool) -> None:
        """The last check before the panel is changed, or its copy removed."""
        job = self.jobs[job_id]
        if cleanup:
            check = self.manager.async_verify_cleanup_barrier
            guarded = {P.STAGING, P.INSTALLING, P.LAUNCHING}
            allowed = job.cancel is (job.phase is P.STAGING)
        else:
            check = self.manager.async_verify_mutation_barrier
            guarded = {P.STAGING, P.INSTALLING, P.LAUNCHING, P.HEALTH_CHECK}
            allowed = not job.cancel
        armed, self.trouble = self.trouble, None
        allowed &= job.phase in guarded
        self._change(
            check(job_id, job.revision, job.phase), self.jobs if allowed else None
        )
        self.trouble = armed
        if not allowed and job.phase in guarded:
            # After a refused check this process may not advance the job.
            self.claimed.discard(job_id)

    # What can go wrong

    @precondition(lambda self: self.trouble is None)
    @rule(
        kind=st.sampled_from(["error", "swallowed", "power cut"]),
        save=st.integers(1, 2),
        lands=st.booleans(),
    )
    def expect_trouble(self, kind: str, save: int, lands: bool) -> None:
        """Spoil one of the next saves."""
        self.trouble = Trouble(kind, save, lands)

    @rule(cut=st.booleans(), pick=st.integers(0, 6))
    def restart(self, cut: bool, pick: int) -> None:
        self.trouble = None
        if cut:
            self.home.crash()
        else:
            if self.jobs:
                self._cancel_while_stopping(*self._pick(pick))
            self.home.restart()
        assert self._stored() == self.jobs

    def _cancel_while_stopping(self, job_id: str, job: Job) -> None:
        """Home Assistant is stopping: nothing more is written."""
        self.home.hass.set_state(CoreState.stopping)
        self._change(
            self.manager.async_request_cancel(job_id, job.revision),
            self.jobs if job.cancel and job.phase in CANCELLABLE else None,
        )
        self.home.hass.set_state(CoreState.running)

    @rule(seconds=st.sampled_from([60, KEEP_ENDED_SECONDS]))
    def wait(self, seconds: int) -> None:
        self.home.clock.now += seconds


def _job(receipt: InstallJobReceipt) -> Job:
    assert receipt.executor_generation == receipt.attempt
    assert receipt.artifact == artifact()
    return Job(
        target=receipt.target,
        key=receipt.adb_credential_id,
        updated=int(datetime.fromisoformat(receipt.updated_at).timestamp()),
        phase=receipt.phase,
        revision=receipt.revision,
        claims=receipt.attempt,
        cancel=receipt.cancel_requested,
        root_mode=receipt.preflight_root_mode,
        size=receipt.actual_apk_bytes,
        healthy=receipt.health_checked_at is not None,
        installed_by_job=receipt.installed_by_job,
        result=receipt.result_code,
        stage=receipt.failure_stage,
        reason=receipt.result_subcode,
        entry=receipt.consumed_entry_id,
    )


def test_install_phase_sequences() -> None:
    run_state_machine_as_test(
        InstallPhaseMachine,
        settings=settings(
            max_examples=settings.default.max_examples * 2, stateful_step_count=25
        ),
    )
