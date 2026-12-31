"""Property tests for the retry rules in ``panel_assistant.update_panel_install``.

Covers ``install_connection_unstarted`` (only an aiohttp connection failure
proves a commit never left Home Assistant) and ``_retry_unstarted_install``
(retry once, and only when nothing reached the panel).
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

from aiohttp import ClientConnectorError, ClientOSError
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import update_panel_install
from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    PanelSessionRequiredError,
)
from custom_components.panel_assistant.update_panel_install import (
    _retry_unstarted_install,
    install_connection_unstarted,
)

_KEY = type("Key", (), {"host": "192.168.1.5", "port": 8888, "is_ssl": False})()


def _connector_error() -> BaseException:
    return ClientConnectorError(_KEY, OSError("refused"))


_causes = st.sampled_from(
    [
        "none",
        "connector",
        "client_os",
        "os",
        "value",
        "timeout",
        "cannot_connect",
    ]
)
_classes = st.sampled_from([CannotConnectError, PanelSessionRequiredError])


def _make_cause(kind: str) -> BaseException | None:
    return {
        "none": None,
        "connector": _connector_error(),
        "client_os": ClientOSError("reset"),
        "os": OSError("x"),
        "value": ValueError("x"),
        "timeout": TimeoutError(),
        "cannot_connect": CannotConnectError("inner"),
    }[kind]


def _raise_from(cls, kind: str) -> BaseException:
    err = cls("boom")
    err.__cause__ = _make_cause(kind)
    return err


@given(cls=_classes, kind=_causes)
def test_unstarted_only_for_connector_cause(cls, kind):
    """Only a ClientConnectorError cause proves the commit never started.

    Promised by the install_connection_unstarted docstring.
    """
    err = _raise_from(cls, kind)
    assert install_connection_unstarted(err) is (kind == "connector")


_outcome = st.one_of(
    st.just(("ok", None)),
    st.tuples(st.just("cc"), st.tuples(_classes, _causes)),
    st.tuples(st.just("other"), st.sampled_from([OSError, ValueError, RuntimeError])),
)


def _build(outcome):
    tag, payload = outcome
    if tag == "ok":
        return None
    if tag == "cc":
        return _raise_from(*payload)
    return payload("x")


@given(first=_outcome, second=_outcome)
def test_retry_once_only_when_unstarted(first, second):
    """A failed start is retried once, and only if no connection was made.

    Promised by the _retry_unstarted_install docstring: the retry happens
    only for an unstarted connection failure, after one sleep, and the second
    outcome (result or error) is final.
    """
    outcomes = [_build(first), _build(second)]
    calls = []

    async def start():
        calls.append(1)
        err = outcomes[len(calls) - 1]
        if err is not None:
            raise err

    first_err = outcomes[0]
    retried = isinstance(
        first_err, CannotConnectError
    ) and install_connection_unstarted(first_err)
    sleep = AsyncMock()
    with patch.object(update_panel_install.asyncio, "sleep", sleep):
        raised = None
        try:
            asyncio.run(_retry_unstarted_install(start))
        except BaseException as err:
            raised = err

    if retried:
        assert len(calls) == 2
        assert sleep.await_count == 1
        assert raised is outcomes[1]
    else:
        assert len(calls) == 1
        assert sleep.await_count == 0
        assert raised is first_err
