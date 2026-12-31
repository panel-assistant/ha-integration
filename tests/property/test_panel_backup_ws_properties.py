"""Properties of the Backups tab commands in ``panel_backup_ws.py``.

The command handlers run against plain fake stores, carriers and connections:
a restore is refused when its safety snapshot cannot be taken, a preview never
changes anything, every failure maps to one error code and exactly one reply,
delete reports its outcomes consistently, and the list is sorted, complete and
bounded.
"""

from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace
from unittest.mock import patch

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import panel_backup_ws as ws
from custom_components.panel_assistant.client_errors import (
    PanelSessionRequiredError,
    UpdateBusyError,
)
from custom_components.panel_assistant.panel_backup import (
    TRIGGER_BEFORE_RESTORE,
    TRIGGER_MANUAL,
)
from custom_components.panel_assistant.panel_backup_archive import (
    PanelBackupInvalidError,
    PanelBackupNotFoundError,
    PanelBackupPinnedError,
)
from custom_components.panel_assistant.session_carrier import (
    PanelRestoreRefusedError,
    SessionNotServedError,
    SessionUnansweredError,
)

_ids = st.text(
    alphabet=st.characters(codec="ascii", categories=("L", "N")),
    min_size=1,
    max_size=12,
)
_messages = st.text(max_size=20)
_ARCHIVE = b"archive"

_BACKUP_FAILURES = st.sampled_from(
    [
        (UpdateBusyError("busy"), "panel_busy"),
        (PanelSessionRequiredError("s"), "panel_not_connected"),
        (RuntimeError("boom"), "panel_backup_failed"),
        (OSError("disk"), "panel_backup_failed"),
        (ValueError("v"), "panel_backup_failed"),
    ]
)


class _Conn:
    def __init__(self):
        self.results: list = []
        self.errors: list = []

    def send_result(self, msg_id, result=None):
        self.results.append((msg_id, result))

    def send_error(self, msg_id, code, message):
        self.errors.append((msg_id, code, message))

    @property
    def replies(self):
        return len(self.results) + len(self.errors)


class _Store:
    def __init__(self, archive_error=None, add_error=None):
        self.archive_error = archive_error
        self.add_error = add_error
        self.events: list = []

    async def async_archive(self, source, snapshot):
        self.events.append("archive")
        if self.archive_error:
            raise self.archive_error
        return _ARCHIVE

    async def async_add(self, entry_id, data, **kwargs):
        self.events.append(("add", entry_id, data, kwargs))
        if self.add_error:
            raise self.add_error
        return SimpleNamespace(id="snap-1")

    async def async_note(self, entry_id, what, source):
        self.events.append(("note", entry_id, what, source))


class _Carrier:
    backup_did = "did"

    def __init__(self, error=None):
        self.error = error

    async def async_backup_with_fingerprint(self):
        if self.error:
            raise self.error
        return b"data", "fp"


def _run(handler, hass, conn, msg):
    asyncio.run(inspect.unwrap(handler)(hass, conn, msg))


def _restore(store, carrier, restore_error, dry_run, entry="p", source="q", snap="s"):
    conn = _Conn()
    calls: list = []

    async def restore(archive, dry_run):
        calls.append((archive, dry_run))
        if restore_error:
            raise restore_error
        return {"ok": True, "dry_run": dry_run}

    msg = {
        "id": 7,
        "entry_id": entry,
        "source_entry_id": source,
        "snapshot_id": snap,
        "dry_run": dry_run,
    }
    with (
        patch.object(ws, "_store", return_value=store),
        patch.object(ws, "_backup_of", return_value=carrier),
        patch.object(ws, "_restore_of", return_value=restore),
        patch.object(ws, "_version_code", return_value=5),
    ):
        hass = SimpleNamespace(data={}, verify_event_loop_thread=lambda name: None)
        _run(ws.ws_restore, hass, conn, msg)
    return conn, calls


@given(failure=_BACKUP_FAILURES, entry=_ids, source=_ids, snap=_ids)
def test_a_real_restore_is_refused_when_the_safety_snapshot_fails(
    failure, entry, source, snap
):
    """A failed before-restore backup stops the restore (module docstring)."""
    error, code = failure
    store = _Store()
    conn, calls = _restore(store, _Carrier(error), None, False, entry, source, snap)
    assert calls == []
    assert [e[1] for e in conn.errors] == [code]
    assert conn.results == []
    assert not any(isinstance(e, tuple) and e[0] == "note" for e in store.events)


@given(
    entry=_ids,
    source=_ids,
    snap=_ids,
    restore_error=st.one_of(
        st.none(),
        st.sampled_from(
            [UpdateBusyError("b"), SessionNotServedError("n"), RuntimeError("r")]
        ),
    ),
)
def test_a_restore_takes_the_safety_snapshot_first_and_notes_only_acceptance(
    entry, source, snap, restore_error
):
    """An acknowledgement alone means the restore started, not that it finished."""
    store = _Store()
    conn, calls = _restore(store, _Carrier(), restore_error, False, entry, source, snap)
    kinds = [e if isinstance(e, str) else e[0] for e in store.events]
    assert kinds[:2] == ["archive", "add"]
    add = store.events[1]
    assert add[1] == entry
    assert add[3]["trigger"] == TRIGGER_BEFORE_RESTORE
    assert calls == [(_ARCHIVE, False)]
    assert conn.replies == 1
    notes = [e for e in store.events if isinstance(e, tuple) and e[0] == "note"]
    if restore_error is None:
        assert notes == [("note", entry, "restore_started", f"{source}/{snap}")]
        assert conn.results == [(7, {"ok": True, "dry_run": False})]
    else:
        assert notes == []
        assert len(conn.errors) == 1


@given(
    entry=_ids,
    restore_error=st.one_of(
        st.none(),
        st.sampled_from(
            [UpdateBusyError("b"), SessionNotServedError("n"), RuntimeError("r")]
        ),
    ),
)
def test_a_preview_changes_nothing_on_the_store(entry, restore_error):
    """A dry run takes no snapshot and records no note (ws_restore docstring)."""
    store = _Store()
    conn, calls = _restore(
        store, _Carrier(OSError("unused")), restore_error, True, entry
    )
    assert store.events == ["archive"]
    assert calls == [(_ARCHIVE, True)]
    assert conn.replies == 1


@given(
    restore_error=st.sampled_from(
        [
            (UpdateBusyError("b"), "panel_busy", None),
            (SessionNotServedError("n"), "panel_not_connected", None),
        ]
    ),
    message=_messages,
    dry_run=st.booleans(),
)
def test_restore_failures_map_to_one_stable_code_and_the_panels_reason(
    restore_error, message, dry_run
):
    """Only a panel's refusal is reported as one, with its reason, never empty."""
    error, code, _ = restore_error
    conn, _calls = _restore(_Store(), _Carrier(), error, dry_run)
    assert [e[1] for e in conn.errors] == [code]
    refused, _calls = _restore(
        _Store(), _Carrier(), PanelRestoreRefusedError(message), dry_run
    )
    assert [e[1] for e in refused.errors] == ["panel_restore_failed"]
    assert refused.errors[0][2] == (message or "The panel refused it.")
    for other in (SessionUnansweredError(), RuntimeError(message)):
        unconfirmed, _calls = _restore(_Store(), _Carrier(), other, dry_run)
        assert [e[1] for e in unconfirmed.errors] == ["panel_restore_unconfirmed"]


@given(
    error=st.sampled_from([PanelBackupNotFoundError(), PanelBackupInvalidError()]),
    dry_run=st.booleans(),
)
def test_a_missing_or_invalid_snapshot_stops_before_any_panel_action(error, dry_run):
    """An unusable archive is reported as not kept; the panel is never touched."""
    store = _Store(archive_error=error)
    conn, calls = _restore(store, _Carrier(), None, dry_run)
    assert [e[1] for e in conn.errors] == ["panel_backup_not_found"]
    assert calls == []
    assert store.events == ["archive"]


@given(failure=st.one_of(st.none(), _BACKUP_FAILURES), entry=_ids)
def test_back_up_now_replies_once_with_the_snapshot_or_one_mapped_error(failure, entry):
    """A manual backup answers with its snapshot id, else a single mapped error."""
    error, code = failure if failure else (None, None)
    store = _Store(add_error=error)
    conn = _Conn()
    with (
        patch.object(ws, "_store", return_value=store),
        patch.object(ws, "_backup_of", return_value=_Carrier()),
        patch.object(ws, "_version_code", return_value=None),
    ):
        _run(ws.ws_back_up_now, None, conn, {"id": 3, "entry_id": entry})
    assert conn.replies == 1
    assert store.events[0][3]["trigger"] == TRIGGER_MANUAL
    if error is None:
        assert conn.results == [(3, {"snapshot_id": "snap-1"})]
    else:
        assert [e[1] for e in conn.errors] == [code]


class _DeleteStore:
    def __init__(self, error=None):
        self.error = error
        self.calls: list = []

    async def async_delete_recovery(self, entry, digest):
        self.calls.append(("recovery", entry, digest))
        if self.error:
            raise self.error

    async def async_delete(self, entry, snapshot):
        self.calls.append(("snapshot", entry, snapshot))
        if self.error:
            raise self.error


@given(
    kind=st.sampled_from(["snapshot_id", "recovery_digest", "neither"]),
    error=st.one_of(
        st.none(),
        st.sampled_from(
            [
                (PanelBackupNotFoundError(), "panel_backup_not_found"),
                (PanelBackupPinnedError(), "panel_backup_pinned"),
                (OSError("disk"), "panel_backup_delete_failed"),
            ]
        ),
    ),
    entry=_ids,
    target=_ids,
)
def test_delete_routes_to_the_right_store_call_and_replies_once(
    kind, error, entry, target
):
    """Delete picks snapshot or recovery file, and each outcome has one code."""
    store = _DeleteStore(error[0] if error else None)
    conn = _Conn()
    msg = {"id": 9, "entry_id": entry}
    if kind != "neither":
        msg[kind] = target
    with patch.object(ws, "_store", return_value=store):
        _run(ws.ws_delete, None, conn, msg)
    assert conn.replies == 1
    if kind == "neither":
        assert store.calls == []
        assert [e[1] for e in conn.errors] == ["invalid_format"]
    elif kind == "recovery_digest":
        assert store.calls == [("recovery", entry, target)]
    else:
        assert store.calls == [("snapshot", entry, target)]
    if kind != "neither":
        if error:
            assert [e[1] for e in conn.errors] == [error[1]]
        else:
            assert conn.results == [(9, {})]


class _ListStore:
    def __init__(self, panels, removed, recovery, logs, snaps):
        self._panels = panels
        self._removed = removed
        self.recovery_custody = SimpleNamespace(list_all=lambda: recovery)
        self._logs = logs
        self._snaps = snaps

    def panels(self):
        return self._panels

    def removed(self, entry_id):
        return self._removed.get(entry_id, (None, None))

    def delete_after(self, entry_id):
        return None

    def snapshots(self, entry_id):
        return self._snaps.get(entry_id, [])

    def stored_bytes(self, entry_id):
        return 1000

    def reclaim_activity(self, entry_id):
        return None

    def recovery_pinned(self, entry_id, digest):
        return False

    def log(self, entry_id):
        return self._logs.get(entry_id, [])


class _Hass:
    async def async_add_executor_job(self, func):
        return func()


def _list(store, names):
    conn = _Conn()
    carrier = SimpleNamespace(supports_unattended_backup=False)
    with (
        patch.object(ws, "async_get_panel_backups", return_value=store),
        patch.object(ws, "_panel_names", return_value=names),
        patch.object(ws, "SessionCarrier", return_value=carrier),
    ):
        _run(ws.ws_panel_backups, _Hass(), conn, {"id": 1})
    return conn


@given(
    names=st.dictionaries(_ids, _messages, max_size=5),
    stored=st.lists(_ids, max_size=5),
    recovery_ids=st.lists(_ids, max_size=4),
    removed=st.dictionaries(_ids, _messages.filter(bool), max_size=4),
    log_len=st.integers(0, 60),
    sizes=st.lists(st.integers(0, 10**6), max_size=3),
)
def test_the_list_covers_every_known_panel_sorted_with_bounded_log_and_total_size(
    names, stored, recovery_ids, removed, log_len, sizes
):
    """Registered, stored, removed and recovery panels each appear once, sorted."""
    recovery = {
        r: [{"size": s, "digest": f"d{i}"} for i, s in enumerate(sizes)]
        for r in recovery_ids
    }
    store = _ListStore(
        stored,
        {k: ("when", v) for k, v in removed.items()},
        recovery,
        {e: list(range(log_len)) for e in [*names, *stored]},
        {},
    )
    conn = _list(store, names)
    panels = conn.results[0][1]["panels"]
    ids = [p["entry_id"] for p in panels]
    assert ids == sorted({*names, *stored, *recovery_ids})
    for panel in panels:
        eid = panel["entry_id"]
        assert panel["registered"] == (eid in names)
        kept = eid in names or eid in stored
        assert len(panel["log"]) == (min(log_len, ws._LOG_ROWS) if kept else 0)
        assert panel["stored_bytes"] == 1000 + sum(sizes if eid in recovery else [])
        expected = names.get(eid) or removed.get(eid) or eid
        assert panel["name"] == expected


@given(names=st.dictionaries(_ids, _messages, max_size=5))
def test_the_list_without_a_store_still_names_registered_panels(names):
    """With no store, registered panels show with nothing kept (ws_panel_backups)."""
    conn = _list(None, names)
    panels = conn.results[0][1]["panels"]
    assert [p["entry_id"] for p in panels] == sorted(names)
    for panel in panels:
        assert panel["snapshots"] == []
        assert panel["log"] == []
        assert panel["stored_bytes"] == 0
        assert panel["recovery_files"] == []
        assert panel["registered"] is True
