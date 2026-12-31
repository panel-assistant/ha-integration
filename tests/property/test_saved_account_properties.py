"""Property tests for ``panel_assistant.saved_account.SavedAccount``.

Covers which Home Assistant address a panel is reported as "trying" after a
read of its saved account, that a failed or overtaken read changes nothing,
that the foreign-server check is cached per address, and that the network
warning is logged once per new address and never for a certificate refusal.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.client_errors import HaPaneldError
from custom_components.panel_assistant.saved_account import _UNREACHED, SavedAccount

from ..patch_bindings import patch_everywhere

LOGGER = "custom_components.panel_assistant.saved_account"

hosts = st.builds(
    lambda a, b: f"192.168.{a}.{b}", st.integers(1, 254), st.integers(1, 254)
)
origins = st.builds(
    lambda scheme, host, port: f"{scheme}://{host}:{port}",
    st.sampled_from(["http", "https"]),
    hosts,
    st.integers(1, 65535),
)
saved_values = st.one_of(
    st.none(), origins, st.sampled_from(["", "not a url", "http://localhost:8123"])
)
refusals = st.one_of(
    st.none(),
    st.sampled_from(sorted(r for r in _UNREACHED if r)),
    st.sampled_from(["certificate_untrusted", "account_refused", "hello_refused", "x"]),
)


class FakeClient:
    """A panel client whose saved-address read returns or raises one value."""

    def __init__(self, saved):
        self.saved = saved
        self.calls = 0

    async def async_get_configured_ha_url(self):
        self.calls += 1
        if isinstance(self.saved, Exception):
            raise self.saved
        return self.saved


def fake_hass():
    """A stand-in for HomeAssistant with the config and HTTP fields read."""
    return SimpleNamespace(
        config=SimpleNamespace(api=SimpleNamespace(use_ssl=False)),
        http=None,
    )


def status(refusal=None, untrusted=False):
    """A stand-in for PanelStatus with the fields the read consults."""
    return SimpleNamespace(
        transport_refusal=refusal,
        certificate_untrusted=untrusted,
        webview=None,
        panel_assistant_hardware=None,
        renderer=None,
    )


def make(connected=False):
    """A fresh SavedAccount whose connected callback returns ``connected``."""
    return SavedAccount(fake_hass(), lambda: connected)


def read(account, saved, panel_status, elsewhere=False, panel="p"):
    """Run one read with the foreign-server check answering ``elsewhere``."""
    check = AsyncMock(return_value=elsewhere)
    with patch_everywhere(
        "custom_components.panel_assistant.foreign_ha.async_other_ha_serves", check
    ):
        asyncio.run(account.async_read(FakeClient(saved), panel, panel_status))
    return check


@given(saved_values, refusals, st.booleans())
def test_trying_only_when_panel_holds_account_unanswered_and_unrefused(
    saved, refusal, elsewhere
):
    """The address is "trying" only if saved, no other server answers, and the
    refusal is absent or a network fault (saved_account.py, ``_UNREACHED`` comment
    and ``SavedAccount.trying``)."""
    account = make()
    read(account, saved, status(refusal), elsewhere)
    assert account.read is True
    usable = isinstance(saved, str) and "192.168." in saved
    expected = saved if usable and not elsewhere and refusal in _UNREACHED else None
    assert account.trying == expected


@given(saved_values, refusals, origins)
def test_failed_read_keeps_last_answer_and_never_raises(saved, refusal, first):
    """A read that fails keeps the last answer, marks the panel as asked, and
    does not raise (``SavedAccount.async_read`` docstring)."""
    account = make()
    read(account, first, status(None))
    before = (account.trying, account._compared, account._elsewhere)
    check = read(account, HaPaneldError("boom"), status(refusal))
    assert (account.trying, account._compared, account._elsewhere) == before
    assert account.read is True
    check.assert_not_called()


@given(origins, st.one_of(st.none(), origins), refusals)
def test_read_overtaken_by_connection_leaves_the_answer_alone(first, second, refusal):
    """A panel that connected while being asked does not change what the
    account reports (``async_read``: "The panel connected while it was being
    asked")."""
    account = make()
    read(account, first, status(None))
    before = account.trying
    connected = make(connected=True)
    connected.trying = before
    read(connected, second, status(refusal))
    assert connected.trying == before


@given(origins, st.integers(2, 5), st.booleans())
def test_foreign_check_runs_once_per_address(origin, repeats, elsewhere):
    """The foreign-server check is cached per origin: re-reading the same saved
    address asks the question once and gives the same answer
    (``async_read``, the ``_compared`` comparison)."""
    account = make()
    calls = 0
    results = []
    for _ in range(repeats):
        check = read(account, origin, status(None), elsewhere)
        calls += check.await_count
        results.append(account.trying)
    assert calls == 1
    assert len(set(results)) == 1


@given(origins, origins, st.booleans())
def test_warning_once_per_new_address_and_never_for_certificate_refusal(
    first, second, untrusted
):
    """A network warning is logged when the tried address changes, not on a
    repeat, and not when the panel refuses the certificate, which has its own
    Repair (``async_read`` comment on ``untrusted``)."""
    account = make()
    records: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = records.append
    logger = logging.getLogger(LOGGER)
    logger.addHandler(handler)
    try:
        read(account, first, status(None, untrusted))
        read(account, first, status(None, untrusted))
        count_first = len(records)
        read(account, second, status(None, untrusted))
    finally:
        logger.removeHandler(handler)
    if untrusted:
        assert records == []
    else:
        assert count_first == 1
        assert len(records) == (1 if second == first else 2)
