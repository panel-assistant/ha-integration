"""Property tests for the plain-value surface of ``panel_assistant.sidebar_report``.

Covers the scope key that ties a report preview to one administrator session and
one panel, the shared preview store, and the refusal and receipt paths of the
send command, driven with plain fake objects (no running Home Assistant).
"""

from __future__ import annotations

import asyncio
import inspect
from collections import OrderedDict
from time import monotonic
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.exceptions import Unauthorized
from hypothesis import assume, given
from hypothesis import strategies as st

from custom_components.panel_assistant import sidebar_report as sr
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.support_links import report_issue_url

_send = inspect.unwrap(sr.ws_sidebar_report_send)

ids = st.text(min_size=1, max_size=20)
tokens = st.text(min_size=1, max_size=64)
scopes = st.tuples(ids, ids, ids)


class _Conn:
    def __init__(self, user_id: str | None, token_id: str | None) -> None:
        self.user = None if user_id is None else SimpleNamespace(id=user_id)
        self.refresh_token_id = token_id
        self.errors: list[tuple[int, str]] = []
        self.results: list[tuple[int, Any]] = []

    def send_error(self, msg_id: int, code: str, _text: str) -> None:
        self.errors.append((msg_id, code))

    def send_result(self, msg_id: int, result: Any) -> None:
        self.results.append((msg_id, result))


def _hass() -> SimpleNamespace:
    return SimpleNamespace(data={})


def _preview(token: str, *, expires: float, reference: str | None = None):
    return sr._Preview(
        token=token,
        expires=expires,
        identity=None,
        route="http://192.168.1.2:8888",
        body="body",
        compact="compact",
        reference=reference,
    )


def _run_send(hass, conn, entry_id: str, token: str) -> None:
    asyncio.run(_send(hass, conn, {"id": 7, "entry_id": entry_id, "token": token}))


@given(user=ids, token_id=ids, entry_id=ids)
def test_scope_is_user_session_and_entry(user, token_id, entry_id):
    """A scope is exactly (user id, refresh token id, entry id).

    Promised by ``_scope`` and the ``Scope`` alias in sidebar_report.
    """
    assert sr._scope(_Conn(user, token_id), entry_id) == (user, token_id, entry_id)


@given(
    a=scopes,
    b=scopes,
)
def test_distinct_sessions_never_share_a_scope(a, b):
    """Different user, session or panel always yields a different scope key.

    Promised by the preview store being keyed per scope in sidebar_report.
    """
    ka = sr._scope(_Conn(a[0], a[1]), a[2])
    kb = sr._scope(_Conn(b[0], b[1]), b[2])
    assert (ka == kb) == (a == b)


@given(entry_id=ids, token_id=st.none() | ids, user=st.none() | ids)
def test_scope_refuses_unauthenticated_connections(entry_id, token_id, user):
    """A connection without a user or refresh token is Unauthorized.

    Promised by ``_scope`` in sidebar_report.
    """
    conn = _Conn(user, token_id)
    if user is None or token_id is None:
        with pytest.raises(Unauthorized):
            sr._scope(conn, entry_id)
    else:
        assert sr._scope(conn, entry_id) == (user, token_id, entry_id)


@given(extra=st.dictionaries(ids, st.integers(), max_size=5))
def test_preview_store_is_created_once_and_shared(extra):
    """Repeated calls return the same store, kept in hass.data under the domain.

    Promised by ``_previews`` in sidebar_report.
    """
    hass = _hass()
    hass.data.update({f"x{k}": v for k, v in extra.items()})
    first = sr._previews(hass)
    assert isinstance(first, OrderedDict)
    assert sr._previews(hass) is first
    assert hass.data[f"{DOMAIN}.sidebar_report_previews"] is first
    first[("a", "b", "c")] = _preview("t", expires=1.0)
    assert sr._previews(hass) is first and len(first) == 1


@given(
    scope=scopes,
    stored=tokens,
    sent=tokens,
    expired=st.booleans(),
    reference=st.none() | st.text(min_size=1, max_size=12),
)
def test_send_refuses_stale_or_wrong_token_without_changing_state(
    scope, stored, sent, expired, reference
):
    """A wrong, missing or expired token gets stale_report and mutates nothing.

    Promised by ``ws_sidebar_report_send`` in sidebar_report ("Send only the
    reviewed snapshot").
    """
    assume(expired or sent != stored)
    hass = _hass()
    now = monotonic()
    preview = _preview(
        stored, expires=now - 1 if expired else now + 600, reference=reference
    )
    sr._previews(hass)[scope] = preview
    conn = _Conn(scope[0], scope[1])
    _run_send(hass, conn, scope[2], sent)
    assert conn.errors == [(7, "stale_report")]
    assert conn.results == []
    assert sr._previews(hass)[scope] is preview
    assert preview.reference == reference


@given(scope=scopes, token=tokens, other=scopes, reference=st.text(min_size=1))
def test_send_is_idempotent_and_scoped_to_the_reviewer(scope, token, other, reference):
    """A sent preview repeats its receipt, and only for the scope that reviewed it.

    Promised by ``ws_sidebar_report_send`` in sidebar_report (receipt reuse and
    the per-scope preview lookup).
    """
    hass = _hass()
    sr._previews(hass)[scope] = _preview(
        token, expires=monotonic() + 600, reference=reference
    )
    owner = _Conn(scope[0], scope[1])
    for _ in range(2):
        _run_send(hass, owner, scope[2], token)
    receipt = {
        "reference": reference,
        "issue_url": report_issue_url(reference, title="Panel problem"),
    }
    assert owner.results == [(7, receipt)] * 2
    assert owner.errors == []
    if other != scope:
        stranger = _Conn(other[0], other[1])
        _run_send(hass, stranger, other[2], token)
        assert stranger.results == []
        assert stranger.errors == [(7, "stale_report")]
