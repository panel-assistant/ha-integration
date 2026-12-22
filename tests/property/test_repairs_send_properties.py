"""Properties of the report flow helpers in ``repairs_send.py``.

Covers the pure ``_replace_in_values`` redaction, the once-only send memory in
``RepairReportFlow._async_send``, which panels ``report_entry_ids`` names, the
hiding of a shared identity in ``_hidden``, and the refusal to upload a report
for a Repair that was deleted and raised again. Home Assistant is replaced by
plain fakes.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import repairs_send
from custom_components.panel_assistant.repairs_send import (
    _SENT,
    RepairReportFlow,
    _replace_in_values,
)
from tests.repair_flow_helpers import bind_issue

from ..patch_bindings import set_everywhere

_TOKEN = st.text(alphabet="abcdef0123456789", min_size=1, max_size=8)
_LEAF = st.one_of(
    st.none(),
    st.integers(),
    st.booleans(),
    st.text(alphabet="abcdef0123456789 _-", max_size=20),
)
_DATA = st.recursive(
    _LEAF,
    lambda inner: st.one_of(
        st.lists(inner, max_size=4),
        st.dictionaries(st.text(alphabet="abcdef01", max_size=5), inner, max_size=4),
    ),
    max_leaves=12,
)
_IDS = st.text(alphabet="abcdef0123456789", min_size=1, max_size=10)


def _strings(data: Any):
    if isinstance(data, str):
        yield data
    elif isinstance(data, dict):
        for item in data.values():
            yield from _strings(item)
    elif isinstance(data, list):
        for item in data:
            yield from _strings(item)


def _keys(data: Any):
    if isinstance(data, dict):
        for key, item in data.items():
            yield key
            yield from _keys(item)
    elif isinstance(data, list):
        for item in data:
            yield from _keys(item)


@given(_DATA, _TOKEN)
def test_replace_in_values_removes_value_from_every_string(data, token):
    """No string value keeps the hidden text; keys and non-strings are untouched.

    Promised by ``_replace_in_values`` and its use in ``_hidden``: a shared
    identity is hidden by its ID wherever it occurs in the report's values.
    """
    result = _replace_in_values(data, token)
    assert all(token not in text for text in _strings(result))
    assert list(_keys(result)) == list(_keys(data))


@given(st.lists(_TOKEN, min_size=1, max_size=4), _TOKEN)
def test_replace_in_values_turns_tuples_into_lists(items, token):
    """A tuple becomes a list of redacted items, as the code's list branch says."""
    result = _replace_in_values(tuple(items), token)
    assert isinstance(result, list)
    assert len(result) == len(items)


class _Flow(RepairReportFlow):
    def __init__(self, hass, issue_id):
        self.hass = hass
        bind_issue(self, issue_id)


def _hass(entry_ids=()):
    entries = [SimpleNamespace(entry_id=entry_id) for entry_id in entry_ids]
    return SimpleNamespace(
        data={},
        config_entries=SimpleNamespace(async_entries=lambda domain: entries),
    )


def _patch_issue(monkeypatch, data=None, created=None):
    issue = None
    if data is not _MISSING:
        issue = SimpleNamespace(
            data=data,
            created=created or datetime(2026, 1, 1, tzinfo=UTC),
            translation_key="k",
            severity=None,
            translation_placeholders={},
        )
    registry = SimpleNamespace(async_get_issue=lambda domain, issue_id: issue)
    monkeypatch.setattr(repairs_send.ir, "async_get", lambda hass: registry)
    return issue


_MISSING = object()


@given(
    st.lists(_IDS, min_size=1, max_size=4, unique=True),
    st.text(alphabet="abc", max_size=4),
)
def test_report_entry_ids_splits_the_issue_data(ids, prefix):
    """``entry_ids`` data, comma separated, names every panel in order."""
    from _pytest.monkeypatch import MonkeyPatch

    with MonkeyPatch.context() as mp:
        _patch_issue(mp, {"entry_ids": ",".join(ids)})
        flow = _Flow(_hass(), f"{prefix}_issue")
        assert flow.report_entry_ids() == ids


@given(st.lists(_IDS, min_size=1, max_size=5, unique=True), st.data())
def test_report_entry_id_from_suffix_names_a_real_entry(entry_ids, data):
    """A Repair naming its panel only as an ID suffix resolves to that entry.

    Promised by the comment in ``report_entry_id``; a result is always one of
    the configured entries, and an ID with no matching suffix names no panel.
    """
    from _pytest.monkeypatch import MonkeyPatch

    chosen = data.draw(st.sampled_from(entry_ids))
    with MonkeyPatch.context() as mp:
        _patch_issue(mp, None)
        flow = _Flow(_hass(entry_ids), f"some_issue_{chosen}")
        found = flow.report_entry_id()
        assert found in entry_ids
        assert f"some_issue_{chosen}".endswith(f"_{found}")
        stranger = _Flow(_hass(entry_ids), "some_issue_ZZZ")
        assert stranger.report_entry_id() is None
        assert stranger.report_entry_ids() == []


@given(_IDS, _IDS, _IDS, _IDS, _IDS)
def test_send_is_remembered_once_per_report(issue_id, created, digest, ref1, ref2):
    """Confirming the same report again shows the reference it already has.

    Promised by the module docstring and ``_async_send``: one upload per
    (Repair, creation, digest); a different digest uploads again; a failed
    upload is not remembered, so a retry uploads.
    """
    calls: list[tuple] = []
    refs = iter([ref1, ref2])

    async def fake_send(hass, key, body, remember):
        calls.append(key)
        reference = next(refs)
        await remember(reference)
        return reference

    async def run():
        hass = _hass()
        flow = _Flow(hass, issue_id)
        first = await flow._async_send("body", created, digest)
        again = await flow._async_send("body", created, digest)
        assert first == again == ref1
        assert len(calls) == 1
        assert calls[0] == ("repair_flow", issue_id, created, digest)
        changed = await flow._async_send("body", created, digest + "x")
        assert changed == ref2
        assert len(calls) == 2
        assert set(hass.data[_SENT]) == {
            (issue_id, created, digest),
            (issue_id, created, digest + "x"),
        }

    from _pytest.monkeypatch import MonkeyPatch

    with MonkeyPatch.context() as mp:
        mp.setattr(repairs_send, "async_send_support_report", fake_send)
        asyncio.run(run())


@given(_IDS, _IDS, _IDS, st.integers(min_value=1, max_value=4))
def test_failed_send_is_not_remembered(issue_id, created, digest, failures):
    """A send that returns no reference is retried, never cached as sent."""
    attempts = []

    async def fake_send(hass, key, body, remember):
        attempts.append(key)
        return None

    async def run():
        flow = _Flow(_hass(), issue_id)
        for _ in range(failures):
            assert await flow._async_send("b", created, digest) is None
        assert len(attempts) == failures

    from _pytest.monkeypatch import MonkeyPatch

    with MonkeyPatch.context() as mp:
        mp.setattr(repairs_send, "async_send_support_report", fake_send)
        asyncio.run(run())


@given(st.text(alphabet="0123456789", min_size=1, max_size=6))
def test_hidden_removes_the_shared_identity_named_by_the_issue_id(shared):
    """A merged-identity Repair hides the identity from its own ID wherever it shows.

    Promised by the comment in ``_hidden``: the panels may have taken new
    identities, so the shared one is hidden by the ID itself.
    """
    from _pytest.monkeypatch import MonkeyPatch

    from custom_components.panel_assistant import diagnostics

    with MonkeyPatch.context() as mp:
        set_everywhere(
            mp, diagnostics, "hide_panel_identifiers", lambda hass, eid, data: data
        )
        _patch_issue(mp, None)
        flow = _Flow(_hass(), f"merged_panel_identity_{shared}")
        data = {"a": f"x{shared}y", "b": [shared, 3]}
        assert all(shared not in t for t in _strings(flow._hidden(data)))
        plain = _Flow(_hass(), f"other_{shared}")
        assert plain._hidden(data) == data


@given(st.integers(min_value=1, max_value=10_000))
def test_confirmed_report_is_not_sent_for_a_recreated_issue(seconds):
    """A report confirmed for one Repair is never uploaded after it is raised anew.

    Promised by the ``RepairReportFlow`` docstring and ``async_step_send_report``:
    one deleted and raised again meanwhile is a new problem, so nothing is sent.
    """
    from _pytest.monkeypatch import MonkeyPatch

    base = datetime(2026, 1, 1, tzinfo=UTC)
    sent: list[str] = []

    async def fake_send(hass, key, body, remember):
        sent.append(body)
        return "ref"

    async def run():
        flow = _Flow(_hass(), "no_update_route")
        flow.report_events = lambda: []
        flow._report_context = lambda issue, redact: {}
        init_calls = []

        async def init(user_input=None):
            init_calls.append(1)
            return "menu"

        flow.async_step_init = init
        flow._confirmed = ("body", base.isoformat(), "digest")
        result = await flow.async_step_send_report({})
        return result, init_calls

    with MonkeyPatch.context() as mp:
        mp.setattr(repairs_send, "async_send_support_report", fake_send)
        _patch_issue(mp, None, created=base + timedelta(seconds=seconds))
        result, init_calls = asyncio.run(run())
    assert result == "menu"
    assert init_calls == [1]
    assert sent == []
