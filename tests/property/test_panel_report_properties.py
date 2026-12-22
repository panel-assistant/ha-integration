"""Property tests for the diagnostics read in ``panel_report``.

Covers ``_async_diag``: the part of a panel report that reads the panel's
diagnostics dump over HTTP. Plain fakes stand in for the config entry, the
coordinator and the HTTP session; no Home Assistant instance is needed.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import panel_report
from custom_components.panel_assistant.client import HaPaneldClient, normalize_address
from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    HaPaneldError,
    InvalidAddressError,
    InvalidResponseError,
)

_ADDRESSES = st.one_of(
    st.text(max_size=30),
    st.from_regex(r"[a-z0-9.-]{1,12}(:[0-9]{1,6})?", fullmatch=True),
    st.ip_addresses().map(str),
    st.sampled_from(["", "  ", "http://panel", "panel:", "panel:0", "panel:70000"]),
)
_ERRORS = st.sampled_from(
    [HaPaneldError, InvalidAddressError, CannotConnectError, InvalidResponseError]
)


class _Stub(HaPaneldClient):
    """A real client type whose diagnostics read is scripted."""

    def __init__(self, outcome):
        self._outcome = outcome

    async def async_get_diag(self) -> str:
        if isinstance(self._outcome, BaseException):
            raise self._outcome
        return self._outcome


def _entry(address="panel", client=None):
    runtime = (
        SimpleNamespace(coordinator=SimpleNamespace(client=client))
        if client is not None
        else None
    )
    return SimpleNamespace(
        entry_id="e1", data={"address": address}, runtime_data=runtime
    )


def _run(entry):
    return asyncio.run(panel_report._async_diag(object(), entry))


@given(address=_ADDRESSES, text=st.text(max_size=50))
def test_diag_read_follows_address_validity(address: str, text: str) -> None:
    """A stored address normalize_address refuses yields an unavailable part,
    never an exception; a valid one reads from the normalized address and
    returns the dump text unchanged (panel_report._async_diag)."""
    seen = []

    class _Built(_Stub):
        def __init__(self, session, addr):
            seen.append(addr)
            super().__init__(text)

    with (
        patch.object(panel_report, "HaPaneldClient", _Built),
        patch.object(panel_report, "async_get_clientsession", lambda hass: None),
    ):
        # isinstance() in the module checks the patched name, so the entry has
        # no live client and a fresh one is built.
        result = _run(_entry(address))
    try:
        expected = normalize_address(address)
    except InvalidAddressError:
        assert result["status"] == "unavailable"
        assert seen == []
    else:
        assert result == {"status": "captured", "text": text}
        assert seen == [expected]


@given(error_type=_ERRORS, message=st.text(min_size=1, max_size=40))
def test_client_failure_becomes_report_line_naming_only_the_type(
    error_type, message: str
) -> None:
    """Any client failure turns into an unavailable part naming the error
    class; the report still goes and the message text is not copied in
    (panel_report module docstring; _async_diag)."""
    result = _run(_entry(client=_Stub(error_type(message))))
    assert result["status"] == "unavailable"
    assert result["reason"].endswith(error_type.__name__)
    assert "text" not in result
    assert (
        result["reason"] == f"The diagnostics could not be read: {error_type.__name__}"
    )


@given(text=st.text(max_size=80), address=_ADDRESSES)
def test_live_coordinator_client_is_reused_not_rebuilt(text: str, address: str) -> None:
    """With a live client on the coordinator the stored address is not parsed:
    the dump is read through that client even when the stored address is
    invalid (panel_report._async_diag)."""
    result = _run(_entry(address=address, client=_Stub(text)))
    assert result == {"status": "captured", "text": text}
