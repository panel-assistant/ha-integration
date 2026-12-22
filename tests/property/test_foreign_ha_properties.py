"""Property tests for ``panel_assistant.foreign_ha``.

Covers the foreign-server verdict of ``async_other_ha_serves`` (only a bounded,
well-formed, different instance id is positive; every other outcome is False and
the short-lived session is always detached), the bounded check in
``async_connected_to_other_ha`` and the per-panel advisory id. Network access is
replaced by plain fakes.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp import ClientError
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import foreign_ha
from custom_components.panel_assistant.client_errors import HaPaneldError
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.foreign_ha import (
    async_connected_to_other_ha,
    async_other_ha_serves,
)
from custom_components.panel_assistant.ha_url import DATA_INSTANCE_ID
from custom_components.panel_assistant.issue_ids import foreign_ha_issue_id

URL = "https://192.168.1.50:8123"
hex_ids = st.text("0123456789abcdef", min_size=32, max_size=32)
bad_ids = st.one_of(
    st.text(max_size=70).filter(
        lambda s: not (len(s) == 32 and set(s) <= set("0123456789abcdef"))
    ),
    hex_ids.map(str.upper).filter(lambda s: s != s.lower()),
    hex_ids.map(lambda s: s + "\n"),
)


class _Content:
    def __init__(self, body: bytes, size: int) -> None:
        self._body = body
        self._size = size

    async def iter_chunked(self, n: int):
        for i in range(0, len(self._body), min(n, self._size)):
            yield self._body[i : i + min(n, self._size)]


class _Response:
    def __init__(self, status: int, body: bytes, size: int) -> None:
        self.status = status
        self.content = _Content(body, size)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Session:
    def __init__(self, status=200, body=b"", size=64, error=None) -> None:
        self.status, self.body, self.size, self.error = status, body, size, error
        self.detached = 0
        self.closed = 0
        self.requests: list[tuple[str, dict]] = []

    def get(self, url, **kwargs):
        self.requests.append((url, kwargs))
        if self.error is not None:
            raise self.error
        return _Response(self.status, self.body, self.size)

    def detach(self) -> None:
        self.detached += 1

    async def close(self) -> None:
        self.closed += 1


def _run(own_id, session, url=URL):
    hass = SimpleNamespace(data={DOMAIN: {DATA_INSTANCE_ID: own_id}})
    created = []

    def make(*args, **kwargs):
        created.append(session)
        return session

    with patch.object(foreign_ha, "async_create_clientsession", make):
        result = asyncio.run(async_other_ha_serves(hass, url))
    return result, created


def _doc(identity) -> bytes:
    return json.dumps({"instance_id": identity}).encode()


@settings(max_examples=40)
@given(own=hex_ids, foreign=hex_ids, size=st.integers(1, 600))
def test_only_a_different_valid_id_is_positive(own, foreign, size):
    """A 200 reply naming a different well-formed id is True; the own id is False.

    Promised by ``async_other_ha_serves``: "another Home Assistant proves itself".
    """
    session = _Session(body=_doc(foreign), size=size)
    result, _ = _run(own, session)
    assert result is (foreign != own)


@settings(max_examples=40)
@given(own=hex_ids, identity=bad_ids)
def test_malformed_identity_is_never_foreign(own, identity):
    """An id that is not exactly 32 lowercase hex characters never proves a server.

    Promised by the ``_INSTANCE_ID`` full match in ``async_other_ha_serves``.
    """
    result, _ = _run(own, _Session(body=_doc(identity)))
    assert result is False


@settings(max_examples=40)
@given(own=hex_ids, bad_own=bad_ids, foreign=hex_ids)
def test_unusable_own_id_makes_no_request(own, bad_own, foreign):
    """Without a well-formed own id nothing is requested and the answer is False.

    Promised by the own-id guard at the start of ``async_other_ha_serves``.
    """
    session = _Session(body=_doc(foreign))
    result, created = _run(bad_own, session)
    assert result is False
    assert created == [] and session.requests == []


@settings(max_examples=40)
@given(
    own=hex_ids,
    body=st.binary(max_size=700),
    status=st.sampled_from([200, 200, 204, 301, 401, 404, 500]),
    size=st.integers(1, 700),
)
def test_arbitrary_replies_never_raise_and_session_is_detached(own, body, status, size):
    """Any status or body yields a bool, and the session is detached, never closed.

    Promised by the ``except`` clause and the ``detach()`` comment in
    ``async_other_ha_serves``.
    """
    session = _Session(status=status, body=body, size=size)
    result, _ = _run(own, session)
    assert isinstance(result, bool)
    assert session.detached == 1 and session.closed == 0
    if status != 200:
        assert result is False


@settings(max_examples=40)
@given(own=hex_ids, foreign=hex_ids, pad=st.integers(0, 1500))
def test_identity_body_is_bounded(own, foreign, pad):
    """A reply larger than the identity bound is refused even if it is valid JSON.

    Promised by ``_MAX_IDENTITY_BYTES`` in ``async_other_ha_serves``.
    """
    body = json.dumps({"instance_id": foreign, "pad": "x" * pad}).encode()
    result, _ = _run(own, _Session(body=body, size=50))
    if len(body) > foreign_ha._MAX_IDENTITY_BYTES:
        assert result is False
    else:
        assert result is (foreign != own)


@settings(max_examples=30)
@given(own=hex_ids, foreign=hex_ids)
def test_duplicate_keys_and_nan_are_refused(own, foreign):
    """Duplicate keys or non-finite numbers in the reply never count as evidence.

    Promised by the ``strict_json_hooks`` use in ``async_other_ha_serves``.
    """
    dup = f'{{"instance_id": "{foreign}", "instance_id": "{foreign}"}}'.encode()
    nan = f'{{"instance_id": "{foreign}", "x": NaN}}'.encode()
    for body in (dup, nan):
        result, _ = _run(own, _Session(body=body))
        assert result is False


@settings(max_examples=30)
@given(own=hex_ids, foreign=hex_ids, error=st.sampled_from([ClientError, TimeoutError]))
def test_transport_errors_are_unknown(own, foreign, error):
    """A transport failure is unknown evidence: False, with the session released.

    Promised by the ``except`` clause and ``detach()`` in ``async_other_ha_serves``.
    """
    session = _Session(body=_doc(foreign), error=error("boom"))
    result, _ = _run(own, session)
    assert result is False
    assert session.detached == 1


@settings(max_examples=30)
@given(own=hex_ids, foreign=hex_ids)
def test_request_targets_identity_path_without_redirects(own, foreign):
    """The check asks the saved origin's identity path and never follows redirects.

    Promised by the "credential-free" check in ``async_other_ha_serves``.
    """
    session = _Session(body=_doc(foreign))
    _run(own, session, URL + "/")
    [(url, kwargs)] = session.requests
    assert url == f"{URL}/api/panel_assistant/instance"
    assert kwargs["allow_redirects"] is False


class _Client:
    def __init__(self, url=None, error=None) -> None:
        self.url, self.error = url, error

    async def async_get_configured_ha_url(self):
        if self.error is not None:
            raise self.error
        return self.url


@settings(max_examples=30)
@given(error=st.sampled_from([HaPaneldError, TimeoutError]) | st.none())
def test_connected_check_is_unknown_without_evidence(error):
    """No saved address, or a failing or timed-out read, means False.

    Promised by the ``async_connected_to_other_ha`` docstring: "unavailable
    evidence is unknown".
    """
    client = _Client(url=None, error=error() if error else None)
    assert asyncio.run(async_connected_to_other_ha(SimpleNamespace(), client)) is False


@settings(max_examples=50)
@given(a=st.text(max_size=40), b=st.text(max_size=40))
def test_issue_id_is_one_per_panel(a, b):
    """The advisory id is deterministic and distinct for distinct entries.

    Promised by ``foreign_ha_issue_id``: "One advisory for each added panel".
    """
    assert foreign_ha_issue_id(a) == foreign_ha_issue_id(a)
    assert (foreign_ha_issue_id(a) == foreign_ha_issue_id(b)) == (a == b)


@settings(max_examples=30)
@given(
    own=hex_ids,
    foreign=hex_ids,
    status=st.integers(100, 599).filter(lambda n: n != 200),
)
def test_non_200_reply_is_never_evidence(own, foreign, status):
    """A well-formed foreign identity in a non-200 reply is not evidence.

    Promised by the status check in ``async_other_ha_serves``.
    """
    result, _ = _run(own, _Session(status=status, body=_doc(foreign)))
    assert result is False
