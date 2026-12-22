"""Property tests for the pure rules in ``panel_assistant.session_carrier``.

Covers the body encoders and their size bounds, the refusal-key reader, the
session choice that sends a call to HTTP, and how a command outcome is mapped
to a result or an error.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import session_carrier as sc
from custom_components.panel_assistant import transport_protocol as tp
from custom_components.panel_assistant import transport_sessions as ts
from custom_components.panel_assistant.client_errors import (
    InvalidResponseError,
    RequestRefusedError,
    UpdateApprovalRequiredError,
)

from ..patch_bindings import patch_everywhere

json_values = st.recursive(
    st.none() | st.booleans() | st.integers(-(2**40), 2**40) | st.text(max_size=20),
    lambda c: (
        st.lists(c, max_size=4) | st.dictionaries(st.text(max_size=8), c, max_size=4)
    ),
    max_leaves=12,
)


@given(json_values)
def test_body_round_trips_and_empty_is_object(result):
    """_body encodes the result as JSON, and a falsy result as an empty object."""
    decoded = json.loads(sc._body(result))
    assert decoded == (result or {})


@given(json_values, st.integers(-2, 2))
def test_compact_is_bounded_and_round_trips(result, delta):
    """_compact returns compact JSON within the bound and refuses anything larger."""
    compact = json.dumps(result, separators=(",", ":")).encode()
    bound = max(0, len(compact) + delta)
    if len(compact) > bound:
        with pytest.raises(InvalidResponseError):
            sc._compact(result, bound)
    else:
        body = sc._compact(result, bound)
        assert body == compact
        assert json.loads(body) == result


@given(st.text(alphabet=st.characters(codec="utf-8"), max_size=40), st.integers(-2, 2))
def test_text_returns_utf8_within_bound(result, delta):
    """_text returns the string's UTF-8 bytes if they fit the bound, else refuses."""
    encoded = result.encode()
    bound = max(0, len(encoded) + delta)
    if len(encoded) > bound:
        with pytest.raises(InvalidResponseError):
            sc._text(result, bound)
    else:
        assert sc._text(result, bound) == encoded


@given(json_values.filter(lambda v: not isinstance(v, str)), st.integers(0, 10_000))
def test_text_refuses_non_strings(result, bound):
    """_text refuses any answer that is not a plain string (_text docstring)."""
    with pytest.raises(InvalidResponseError):
        sc._text(result, bound)


@given(json_values, st.text(max_size=6))
def test_refusal_reads_key_only_from_objects(result, key):
    """_refusal reads a key from a JSON object and gives None for anything else."""
    got = sc._refusal(result, key)
    if isinstance(result, dict):
        assert got == result.get(key)
    else:
        assert got is None


def _session(did, managing, free=False):
    caps = frozenset({ts.CAPABILITY_MANAGEMENT}) if managing else frozenset()
    return SimpleNamespace(did=did, capabilities=caps, backup_approval_free=free)


dids = st.sampled_from(["a", "b"])


@given(
    present=st.booleans(),
    managing=st.booleans(),
    session_did=dids,
    wanted=st.one_of(st.none(), dids),
    free=st.booleans(),
)
def test_managing_session_choice(present, managing, session_did, wanted, free):
    """A session is used only if it manages and matches a pinned identity.

    Otherwise the call is sent to HTTP (SessionCarrier._managing_session), and
    unattended backup support is False exactly then.
    """
    session = _session(session_did, managing, free) if present else None
    sessions = {"entry": session} if present else {}
    carrier = sc.SessionCarrier(SimpleNamespace(), "entry", did=wanted)
    usable = present and managing and (wanted is None or wanted == session_did)
    with patch_everywhere(f"{ts.__name__}.async_get_sessions", return_value=sessions):
        if usable:
            assert carrier._managing_session() is session
            assert carrier.supports_unattended_backup is free
        else:
            with pytest.raises(sc.SessionNotServedError):
                carrier._managing_session()
            assert carrier.supports_unattended_backup is False


outcomes = st.sampled_from(
    [
        tp.OUTCOME_APPLIED,
        tp.OUTCOME_SUPERSEDED,
        tp.OUTCOME_PENDING_APPROVAL,
        tp.OUTCOME_REFUSED,
        tp.OUTCOME_FAILED,
    ]
)
codes = st.one_of(
    st.none(), st.sampled_from([sc._NOT_SERVED, sc._NOT_COMMANDABLE, "other"])
)


def _run_request(op, outcome=None, error=None):
    carrier = sc.SessionCarrier(SimpleNamespace(), "entry")
    mock = AsyncMock(return_value=outcome, side_effect=error)
    with patch.object(ts, "async_manage_outcome", mock):
        return asyncio.run(carrier._request(op, 1.0, {}, session=_session("a", True)))


@settings(max_examples=40)
@given(outcome=outcomes, code=codes, result=st.one_of(st.none(), json_values))
def test_request_outcome_mapping(outcome, code, result):
    """Applied and a route's own refusal are returned; other outcomes are errors.

    Promised in SessionCarrier._request: an unrecognised or unserved command
    sends the call to HTTP, anything unanswered is SessionUnansweredError.
    """
    out = ts.CommandOutcome(outcome, code, result)
    if outcome == tp.OUTCOME_REFUSED and code == sc._NOT_SERVED:
        with pytest.raises(sc.SessionUnknownCommandError):
            _run_request(sc.OP_STATUS, out)
    elif (
        outcome == tp.OUTCOME_REFUSED and code == sc._NOT_COMMANDABLE and result is None
    ):
        with pytest.raises(sc.SessionNotServedError) as info:
            _run_request(sc.OP_STATUS, out)
        assert not isinstance(info.value, sc.SessionUnknownCommandError)
    elif outcome in (tp.OUTCOME_APPLIED, tp.OUTCOME_REFUSED):
        assert _run_request(sc.OP_STATUS, out) is out
    else:
        with pytest.raises(sc.SessionUnansweredError):
            _run_request(sc.OP_STATUS, out)


@given(result=st.one_of(json_values.filter(lambda v: v is not None)))
def test_not_commandable_with_a_body_is_the_routes_answer(result):
    """A not-commandable refusal that carries a body is the route's own answer.

    Only the bodiless refusal sends the call to HTTP (SessionCarrier._request).
    """
    out = ts.CommandOutcome(tp.OUTCOME_REFUSED, sc._NOT_COMMANDABLE, result)
    assert _run_request(sc.OP_STATUS, out) is out


@given(
    op=st.sampled_from(
        [sc.OP_STATUS, sc.OP_BACKUP, sc.OP_COMMIT, sc.OP_STAGE, sc.OP_HAND_BACK_HOME]
    ),
    pending=st.booleans(),
)
def test_request_error_mapping(op, pending):
    """A pending-approval error is an approval error (resumable only for commit);
    any other transport error is an unanswered call (SessionCarrier._request).
    """
    key = tp.ERR_APPROVAL_PENDING if pending else "something_else"
    err = HomeAssistantError(translation_key=key)
    if not pending:
        with pytest.raises(sc.SessionUnansweredError):
            _run_request(op, error=err)
    elif op == sc.OP_COMMIT:
        with pytest.raises(sc.SessionApprovalPendingError):
            _run_request(op, error=err)
    else:
        with pytest.raises(UpdateApprovalRequiredError) as info:
            _run_request(op, error=err)
        assert not isinstance(info.value, sc.SessionApprovalPendingError)


@given(
    outcome=st.sampled_from([tp.OUTCOME_REFUSED]),
    status=st.one_of(st.none(), st.integers(400, 599)),
    code=st.one_of(st.none(), st.just("other"), st.text(max_size=8)).filter(
        lambda c: c not in (sc._NOT_SERVED, sc._NOT_COMMANDABLE)
    ),
)
def test_read_refusal_reads_like_http(outcome, status, code):
    """A refused read raises RequestRefusedError with the route's status and code.

    The status defaults to 400 and the code to empty (SessionCarrier._read).
    """
    out = ts.CommandOutcome(outcome, code, None, status)
    carrier = sc.SessionCarrier(SimpleNamespace(), "entry")
    with (
        patch.object(ts, "async_manage_outcome", AsyncMock(return_value=out)),
        pytest.raises(RequestRefusedError) as info,
    ):
        asyncio.run(carrier._read(sc.OP_STATUS, session=_session("a", True)))
    assert info.value.status == (status or 400)
    assert info.value.reason == (code or "")
