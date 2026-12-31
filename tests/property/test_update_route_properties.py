"""Property tests for the update route decisions in ``panel_assistant.update_route``.

Covers ``entry_discovery_id``, ``api_capability``, ``session_route``,
``async_install_route`` (which route admits an update, and when it refuses) and
``async_observe_update_route`` (route recovery verdicts). Collaborators that need
a running Home Assistant or a panel are replaced with plain fakes.
"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.exceptions import HomeAssistantError
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import update_offer
from custom_components.panel_assistant import update_route as ur
from custom_components.panel_assistant.adb_credentials import (
    AdbCredentialMissingError,
)
from custom_components.panel_assistant.adb_protocol import (
    InstallAdbError,
    InstallAdbErrorCode,
)
from custom_components.panel_assistant.client_errors import HaPaneldError

capabilities = st.sampled_from([None, "api", "adb", "none", "other"])


def _coordinator(speaks, capability, reachable=True, has_status=True):
    status = SimpleNamespace(install_capability=capability) if has_status else None
    return SimpleNamespace(
        data=SimpleNamespace(health=SimpleNamespace(speaks=speaks), status=status),
        reachable=reachable,
    )


def _fake_speaks(health):
    return health.speaks


def _hass(entry):
    return SimpleNamespace(
        config_entries=SimpleNamespace(async_get_entry=lambda _eid: entry)
    )


def _patched(managed, paired, adb=None):
    stack = ExitStack()
    stack.enter_context(
        patch.object(update_offer, "speaks_this_protocol", _fake_speaks)
    )
    stack.enter_context(patch.object(ur, "async_get_sessions", lambda _h: {"e": 1}))
    stack.enter_context(
        patch.object(ur, "session_manages", lambda s: managed and s is not None)
    )
    stack.enter_context(patch.object(ur, "paired_session_required", lambda _e: paired))
    calls = []

    async def fake_adb(*_args):
        calls.append(1)
        return adb

    stack.enter_context(patch.object(ur, "async_adb_route", fake_adb))
    return stack, calls


@given(st.one_of(st.none(), st.text(max_size=80)))
def test_entry_discovery_id_returns_only_a_valid_unique_id(unique_id):
    """A discovery id comes back only when the entry's unique id has the contract shape.

    Promised by ``entry_discovery_id`` (guards with ``is_valid_discovery_id``).
    """
    entry = SimpleNamespace(unique_id=unique_id)
    result = ur.entry_discovery_id(_hass(entry), "e")
    assert result in (None, unique_id)
    assert (result is not None) == (
        unique_id is not None and ur.is_valid_discovery_id(unique_id)
    )


@given(st.text(alphabet="0123456789abcdef", min_size=64, max_size=64))
def test_entry_discovery_id_accepts_every_well_formed_id_and_unknown_entry(did):
    """A well-formed id is returned verbatim, and an unknown entry gives None.

    Promised by ``entry_discovery_id``.
    """
    assert ur.entry_discovery_id(_hass(SimpleNamespace(unique_id=did)), "e") == did
    assert ur.entry_discovery_id(_hass(None), "e") is None


@given(st.booleans(), capabilities, st.booleans())
def test_api_capability_table(speaks, capability, has_status):
    """No snapshot has no capability; an old protocol is 'none'; else the status says.

    Promised by the comment in ``api_capability``: only authorized ADB can update
    an app on an older protocol.
    """
    with patch.object(update_offer, "speaks_this_protocol", _fake_speaks):
        assert ur.api_capability(None) is None
        snap = _coordinator(speaks, capability, has_status=has_status).data
        result = ur.api_capability(snap)
    if not speaks:
        assert result == "none"
    elif not has_status:
        assert result is None
    else:
        assert result == capability


@given(st.booleans(), st.booleans(), capabilities)
def test_session_route_needs_management_and_api_capability(managed, speaks, capability):
    """The session route is open only for a managed session on an 'api' panel.

    Promised by the ``session_route`` docstring ("Only a panel that installs for
    itself").
    """
    stack, _ = _patched(managed, False)
    with stack:
        result = ur.session_route(_hass(None), "e", _coordinator(speaks, capability))
    assert result is (managed and speaks and capability == "api")


@settings(max_examples=400)
@given(
    managed=st.booleans(),
    paired=st.booleans(),
    speaks=st.booleans(),
    capability=capabilities,
    reachable=st.booleans(),
    adb=st.one_of(st.none(), st.tuples(st.integers(), st.integers(), st.integers())),
)
def test_install_route_decision(managed, paired, speaks, capability, reachable, adb):
    """The install route follows the documented order and never starts ADB needlessly.

    Promised by ``async_install_route``: a session first; a paired panel without
    a session must wait (error); an unread status or unreachable panel has no
    route; an 'api' panel is staged; others go over authorized ADB.
    """
    stack, calls = _patched(managed, paired, adb)
    coordinator = _coordinator(speaks, capability, reachable)
    with stack:
        eff = "none" if not speaks else capability
        offer = SimpleNamespace()

        def run():
            return asyncio.run(
                ur.async_install_route(
                    _hass(None), "e", coordinator, offer, lambda: "p"
                )
            )

        if managed and eff == "api":
            assert run() == (ur.ROUTE_SESSION, None, None)
            assert not calls
        elif paired and not managed:
            with pytest.raises(HomeAssistantError):
                run()
            assert not calls
        elif eff is None or not reachable:
            assert run() == (None, None, None)
            assert not calls
        elif eff == "api":
            assert run() == (ur.ROUTE_STAGED, None, None)
            assert not calls
        elif adb is None:
            assert run() == (None, None, None)
            assert calls
        else:
            assert run() == (ur.ROUTE_ADB, *adb)
            assert calls


@settings(max_examples=200)
@given(
    managed=st.booleans(),
    paired=st.booleans(),
    speaks=st.booleans(),
    capability=capabilities,
)
def test_observe_route_without_adb_probing(managed, paired, speaks, capability):
    """Recovery needs no probe for a settled capability, and a paired panel waits.

    Promised by ``async_observe_update_route``: a paired panel without a session
    is unknown (None); an 'api' panel is True; an unread status accuses nothing (None).
    """
    eff = "none" if not speaks else capability
    assume(eff in ("api", None) or (paired and not managed))
    stack, _ = _patched(managed, paired)
    with stack:
        result = asyncio.run(
            ur.async_observe_update_route(
                _hass(None), "e", _coordinator(speaks, capability)
            )
        )
    if paired and not managed:
        assert result is None
    elif eff == "api":
        assert result is True
    elif eff is None:
        assert result is None


_failures = st.sampled_from(
    [
        (InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE), False),
        (InstallAdbError(InstallAdbErrorCode.AUTHORIZATION_REQUIRED), False),
        (HaPaneldError("x"), None),
        (OSError("x"), None),
        (ur.AdbCredentialError("x"), None),
    ]
)


@given(_failures, st.booleans())
def test_observe_route_failure_verdicts(failure, missing_credential):
    """Only an ADB install failure marks the route broken; other faults say unknown.

    Promised by ``async_observe_update_route``: ADB errors give False, while a
    failed read, credential or network fault accuses no panel (None).
    """
    exc, expected = failure
    stack, _ = _patched(False, False)

    async def credential(_h):
        if missing_credential:
            raise AdbCredentialMissingError("none")
        return None

    async def pin(*_a):
        raise exc

    with (
        stack,
        patch.object(ur, "async_get_durable_adb_credential", credential),
        patch.object(ur, "async_pin_adb_target", pin),
    ):
        result = asyncio.run(
            ur.async_observe_update_route(_hass(None), "e", _coordinator(True, "adb"))
        )
    assert result is expected
