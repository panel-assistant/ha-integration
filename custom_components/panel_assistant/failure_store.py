"""The private history behind each panel's failure Repair."""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
from collections.abc import Callable, Iterable
from contextlib import suppress
from tempfile import NamedTemporaryFile
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.json import prepare_save_json
from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError

from .client import PanelHealth
from .const import CONF_DEVICE_SETUP_AWAITS, DOMAIN
from .issue_ids import ISSUE_INSTALLER_FAILURE, panel_failure_issue_id
from .panel_operations import panel_operation_active
from .runtime import async_get_panel_updates
from .saved_updates import (
    UnprovenAppBuild,
    _matches_failed_app,
    _only_cleared_left,
    _saved_app_build,
    _unresolved_apk_updates,
    _verified_app_bundle,
    names_app_build,
    saved_apk_update,
    saved_attempt,
    saved_typed_update,
    update_failure_entry_id,
)

# Named for the module this moved from, so a level set for it still applies.
_LOGGER = logging.getLogger(f"{__package__}.repairs_failure")

_STORE_KEY = f"{DOMAIN}.failure_repairs"
_PENDING_CLEAR = "_pending_conditional_clear"
_DATA_KEY = f"{DOMAIN}.failure_repair_store"
_MAX_EVENTS = 16


class UpdateReportStorageError(HomeAssistantError):
    """Home Assistant could not confirm a panel update report write."""

    def __init__(self) -> None:
        super().__init__(
            "Home Assistant could not save the panel update report. "
            "Check the Home Assistant logs, then try again.",
            translation_domain=DOMAIN,
            translation_key="update_report_storage_failed",
        )


def _stage_conditional_report(path: str, data: dict[str, Any]) -> str:
    """Prepare a private snapshot beside the Store file without replacing it."""
    _, content = prepare_save_json(data)
    if isinstance(content, str):
        content = content.encode()
    staged_path: str | None = None
    try:
        with NamedTemporaryFile(
            dir=os.path.dirname(path), prefix=".failure-report-", delete=False
        ) as staged:
            staged_path = staged.name
            staged.write(content)
            staged.flush()
            os.fsync(staged.fileno())
            return staged_path
    except OSError:
        if staged_path is not None:
            with suppress(OSError):
                os.unlink(staged_path)
        raise


def _finish_conditional_report(staged: str, committed: bool) -> None:
    if not committed:
        with suppress(FileNotFoundError):
            os.unlink(staged)
        return
    directory = os.open(os.path.dirname(staged), os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


class _AcknowledgedStore(Store[dict[str, Any]]):
    """Track whether Core finished the atomic write requested by its caller."""

    _written: dict[str, Any] | None = None
    _clear_when: Callable[[], bool] | None = None
    _clear_committed = False

    async def async_save(self, data: dict[str, Any]) -> None:
        # Core normally defers shutdown writes and only logs filesystem and
        # serialization failures. An APK goal needs an acknowledged write.
        if self.hass.is_stopping:
            raise UpdateReportStorageError
        try:
            await super().async_save(data)
            if self._written is not data:
                raise UpdateReportStorageError
        except WriteError as err:
            # Core 2027.1 (#195133) raises a failed write instead of logging it.
            raise UpdateReportStorageError from err
        finally:
            self._written = None

    async def async_save_if_current(
        self, data: dict[str, Any], when: Callable[[], bool]
    ) -> bool:
        self._clear_when = when
        try:
            await self.async_save(data)
            return self._clear_committed
        finally:
            self._clear_when = None
            self._clear_committed = False

    async def _async_write_data(self, data: dict[str, Any]) -> None:
        # Both supported Core versions use this hook after invalidating their
        # caches. Preserve Core's storage envelope and other Store writes.
        if (when := self._clear_when) is None:
            await super()._async_write_data(data)
        else:
            try:
                staged = await self.hass.async_add_executor_job(
                    _stage_conditional_report, self.path, data
                )
                try:
                    # HA authority changes on this loop. Only the atomic rename
                    # shares its turn with the proof; all staging and sync I/O
                    # happen off the loop. Until rename, the old file survives.
                    if not self.hass.is_stopping and when():
                        os.replace(staged, self.path)
                        self._clear_committed = True
                finally:
                    try:
                        await self.hass.async_add_executor_job(
                            _finish_conditional_report, staged, self._clear_committed
                        )
                    except OSError:
                        # A successful rename already changed the live Store.
                        # Keep memory and Repairs aligned even if sync fails.
                        _LOGGER.warning(
                            "Could not finish update report write", exc_info=True
                        )
            except OSError as err:
                raise WriteError(str(err)) from err
        self._written = data["data"]


class _FailureStore:
    """Serialize the small private history; the issue itself holds no report."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.store = _AcknowledgedStore(
            hass, 1, _STORE_KEY, private=True, atomic_writes=True
        )
        self.lock = asyncio.Lock()
        self.records: dict[str, dict[str, Any]] | None = None
        self.unread = False
        self.submissions: dict[str, tuple[dict[str, Any], asyncio.Task[Any]]] = {}

    def mark_submission(
        self, issue_id: str, event: dict[str, Any], owner: asyncio.Task[Any]
    ) -> None:
        """Recognize only this operation's in-flight APK marker on owner Clear."""
        pending = (event, owner)
        self.submissions[issue_id] = pending

        def retire(_task: asyncio.Task[Any]) -> None:
            if self.submissions.get(issue_id) is pending:
                self.submissions.pop(issue_id)

        owner.add_done_callback(retire)

    async def load(self) -> dict[str, dict[str, Any]]:
        if self.records is None:
            saved = await self.store.async_load()
            # Core answers None for a damaged file it moved aside, and for no
            # file. When every report has ended, the file holds an empty set.
            self.unread = not isinstance(saved, dict)
            self.records = saved if isinstance(saved, dict) else {}
            if _PENDING_CLEAR in self.records:
                self.records = self.records.copy()
                pending = self.records.pop(_PENDING_CLEAR)
                if isinstance(pending, dict):
                    issue_id = pending.get("issue_id")
                    record = pending.get("record")
                    if (
                        isinstance(issue_id, str)
                        and issue_id.startswith(f"{ISSUE_INSTALLER_FAILURE}_")
                        and isinstance(record, dict)
                        and isinstance(record.get("events"), list)
                    ):
                        self.records.setdefault(issue_id, record)
        return self.records

    async def append(
        self,
        issue_id: str,
        event: dict[str, Any],
        after_save: Callable[[], None] | None = None,
        when: Callable[[], bool] | None = None,
        *,
        reopen_report: bool = False,
        supersedes: Callable[[dict[str, Any]], bool] | None = None,
    ) -> None:
        async with self.lock:
            records = await self.load()
            if when is not None and not when():
                return
            previous = records.get(issue_id, {})
            events = previous.get("events", [])
            if not isinstance(events, list):
                events = []
            if supersedes is not None:
                events = [
                    saved
                    for saved in events
                    if not (isinstance(saved, dict) and supersedes(saved))
                ]
            sending = event.get("apk_submission") is True
            if previous.get("owner_cleared") is True and (sending or reopen_report):
                # The owner's Clear covers what was sent before it, never what
                # is sent next. A failure of the attempt that was running when
                # they cleared it keeps that attempt's own submission.
                reopen_report = True
                running = None
                if not sending and previous.get("report_hidden") is not True:
                    running, _ = self.submissions.get(issue_id, (None, None))
                events = [
                    {**saved, "owner_cleared": True}
                    if isinstance(saved, dict) and saved is not running
                    else saved
                    for saved in events
                ]
            recent = [*events, event]
            if len(recent) > _MAX_EVENTS:
                # Drop the oldest diagnostics first. Keep unresolved goals, what
                # Try again starts from, the last concrete panel reason and the
                # new observation.
                pending = self.submissions.get(issue_id)
                pinned = {
                    id(event),
                    id(saved_attempt(events)),
                    id(saved_apk_update(events)),
                    id(saved_typed_update(events)),
                    id(
                        next(
                            (
                                saved
                                for saved in reversed(events)
                                if isinstance(saved, dict)
                                and _verified_app_bundle(saved)
                            ),
                            None,
                        )
                    ),
                    *(
                        id(goal)
                        for goal in _unresolved_apk_updates(
                            events, retractable=pending[0] if pending else None
                        )
                    ),
                }
                # Clear error still waits for every named build, even when
                # there are more goals than diagnostic slots. Keep the newest
                # evidence for each target or pre-restart observation.
                builds = {
                    repr(
                        (saved.get("target_version"), saved.get("observed_before"))
                    ): id(saved)
                    for saved in recent
                    if isinstance(saved, dict)
                    and saved.get("kind") == "update"
                    and names_app_build(saved)
                }
                pinned.update(builds.values())
                excess = len(recent) - _MAX_EVENTS
                kept = []
                for saved in recent:
                    if excess and id(saved) not in pinned:
                        excess -= 1
                    else:
                        kept.append(saved)
                recent = kept
            report = {} if reopen_report else previous
            updated = {
                **records,
                issue_id: {
                    **report,
                    "events": recent,
                    "generation": report.get("generation") or secrets.token_hex(8),
                },
            }
            await self.store.async_save(updated)
            self.records = updated
            if after_save is not None:
                after_save()

    async def replace_event(
        self,
        issue_id: str,
        event: dict[str, Any],
        replacement: dict[str, Any] | None,
    ) -> None:
        """Change an event only while that exact saved observation survives."""
        async with self.lock:
            records = await self.load()
            previous = records.get(issue_id, {})
            events = previous.get("events", [])
            for index, saved in enumerate(events):
                if saved is event:
                    events = [*events]
                    events[index : index + 1] = (
                        [] if replacement is None else [replacement]
                    )
                    record = {**previous, "events": events}
                    if _only_cleared_left(events):
                        # Nothing was sent after all: as Clear error left it.
                        record.update(owner_cleared=True, report_hidden=True)
                    updated = {**records, issue_id: record}
                    try:
                        await self.store.async_save(updated)
                    except UpdateReportStorageError:
                        if (
                            replacement is not None
                            and replacement.get("apk_refused") is not True
                        ):
                            raise
                        # Retry a terminal APK result once. A persistent
                        # error leaves the conservative on-disk goal intact.
                        await self.store.async_save(updated)
                    self.records = updated
                    return

    async def clear(
        self,
        issue_id: str,
        after_clear: Callable[[], None] | None = None,
        when: Callable[[dict[str, Any]], bool] | None = None,
        *,
        dismiss_report: bool = False,
        retain_apk: Callable[[dict[str, Any], dict[str, Any]], bool] | None = None,
        retain_repair: Callable[[], list[dict[str, Any]]] | None = None,
        after_save: Callable[[], None] | None = None,
        read: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        async with self.lock:
            records = await self.load()
            if read is not None:
                read(records.get(issue_id, {}))
            if when is not None and not when(records.get(issue_id, {})):
                return
            owed = retain_repair() if retain_repair is not None else []
            keep_repair = bool(owed)
            if issue_id in records:
                updated = {
                    key: value for key, value in records.items() if key != issue_id
                }
                if dismiss_report or retain_apk is not None:
                    previous = records[issue_id]
                    events = previous.get("events")
                    pending = self.submissions.get(issue_id)
                    unresolved = [
                        event
                        for event in _unresolved_apk_updates(
                            events, retractable=pending[0] if pending else None
                        )
                        if retain_apk is None or retain_apk(event, previous)
                    ]
                    if unresolved or keep_repair:
                        submission = unresolved[-1] if unresolved else None
                        active = (
                            submission is not None
                            and pending is not None
                            and pending[0] is submission
                            and not pending[1].done()
                            and isinstance(events, list)
                            and events[-1] is submission
                            and panel_operation_active(
                                self.store.hass, submission["entry_id"]
                            )
                        )
                        # A dismissed report can still have a package-changing
                        # command outstanding on the panel.
                        if dismiss_report:
                            updated[issue_id] = {
                                "events": unresolved,
                                "owner_cleared": True,
                                "report_hidden": not active,
                            }
                        else:
                            # A verified APK can disambiguate later health reads
                            # that report only version, build code and package,
                            # while a delivery is outstanding. A Repair that stays
                            # keeps what the running build has not reached: later
                            # reads judge it by that alone.
                            assert isinstance(events, list)
                            kept = [
                                event
                                for event in events
                                if isinstance(event, dict)
                                and (
                                    event in unresolved
                                    or (unresolved and _verified_app_bundle(event))
                                    or event in owed
                                )
                            ]
                            if owed:
                                # The running build's own attempt only tells its
                                # files apart now. What is still owed goes after
                                # it, as the newest: the next reading judges that.
                                kept.sort(
                                    key=lambda event: (
                                        event in owed or event in unresolved
                                    )
                                )
                            cleared = not keep_repair and _only_cleared_left(unresolved)
                            keep_repair = keep_repair or (
                                not cleared
                                and any(_verified_app_bundle(event) for event in kept)
                            )
                            retained = {**previous, "events": kept}
                            if cleared:
                                retained["owner_cleared"] = True
                            if not keep_repair:
                                # Keep the outstanding delivery for the fleet,
                                # even if this health proof resolves the Repair.
                                retained["report_hidden"] = not active
                            if (keep_repair or cleared) and retained == previous:
                                return
                            updated[issue_id] = retained
                if when is None:
                    await self.store.async_save(updated)
                elif not await self.store.async_save_if_current(
                    updated, lambda: when(records[issue_id])
                ):
                    return
                self.records = updated
                if after_save is not None:
                    after_save()
                # A cleared update report may be the one that held a build
                # back from the other panels.

                if (updates := async_get_panel_updates(self.store.hass)) is not None:
                    updates.poke()
            if after_clear is not None and not keep_repair:
                after_clear()


def _failure_store(hass: HomeAssistant) -> _FailureStore:
    store = hass.data.get(_DATA_KEY)
    if isinstance(store, _FailureStore):
        return store
    store = _FailureStore(hass)
    hass.data[_DATA_KEY] = store
    return store


async def async_setup_update_pending(
    hass: HomeAssistant, entry_id: str, health: PanelHealth | None = None
) -> bool:
    """Check outstanding APK goals, optionally against current panel health.

    What the owner cleared counts only while the entry still waits for it.
    """
    store = _failure_store(hass)
    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    async with store.lock:
        record = (await store.load()).get(issue_id, {})
        unresolved = _unresolved_apk_updates(record.get("events"))
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is not None and CONF_DEVICE_SETUP_AWAITS not in entry.data:
        unresolved = [
            event
            for event in unresolved
            if True not in (record.get("owner_cleared"), event.get("owner_cleared"))
        ]
    if health is None:
        return bool(unresolved)
    return any(
        not _matches_failed_app(
            event, health.version, health.version_code, health.package, False, None
        )
        for event in unresolved
    )


async def async_unproven_app_builds(
    hass: HomeAssistant, entry_ids: Iterable[str], *, settled_only: bool = False
) -> dict[str, set[UnprovenAppBuild]]:
    """Take one snapshot of unanswered app builds across the requested panels.

    A build is on this list from the moment its install request leaves Home
    Assistant until the panel reports that build, finishes updating to a newer one,
    refuses it, says why the install failed, or the owner clears the update's
    Repair. A panel that answered is still running its app; one that was
    offline, or failed before anything was sent, was never asked.

    ``settled_only`` leaves out the receipt of a delivery that is still in
    flight: it holds the others like any other, but nobody has to act on it.
    """
    store = _failure_store(hass)
    found: dict[str, set[UnprovenAppBuild]] = {}
    async with store.lock:
        records = await store.load()
        for entry_id in entry_ids:
            issue_id = panel_failure_issue_id(f"update:{entry_id}")
            record = records.get(issue_id, {})
            if record.get("owner_cleared") is True:
                # What is still awaited is the owner's now.
                continue
            pending = store.submissions.get(issue_id) if settled_only else None
            live = pending[0] if pending and not pending[1].done() else None
            # Typed retry results settle their own submission via its callback,
            # never an older outstanding submission with the same label. A live
            # retry of the same APK leaves that older settled receipt reported.
            if builds := {
                _saved_app_build(sent["target_version"], sent.get("artifact"))
                for sent in _unresolved_apk_updates(
                    record.get("events"), retractable=live
                )
                if sent is not live
                and sent.get("owner_cleared") is not True
                and sent.get("apk_answered") is not True
            }:
                found[entry_id] = builds
    return found


async def async_awaited_replacement_pending(hass: HomeAssistant, entry_id: str) -> bool:
    """Whether an APK sent after Clear error still owes the proof that ends the wait."""
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or CONF_DEVICE_SETUP_AWAITS not in entry.data:
        return False
    store = _failure_store(hass)
    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    async with store.lock:
        record = (await store.load()).get(issue_id, {})
        unresolved = _unresolved_apk_updates(record.get("events"))
    return any(event.get("replaces_awaited") is True for event in unresolved)


async def async_update_failure_entry_ids(hass: HomeAssistant) -> set[str]:
    """Return every entry that a saved update failure report names."""
    store = _failure_store(hass)
    async with store.lock:
        records = await store.load()
    named = (
        update_failure_entry_id(issue_id, record.get("events", []))
        for issue_id, record in records.items()
        if isinstance(record, dict) and isinstance(record.get("events"), list)
    )
    return {entry_id for entry_id in named if entry_id is not None}
