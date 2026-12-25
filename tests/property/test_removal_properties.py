"""Properties of the pure and nearly pure parts of ``removal.py``.

Covers the ADB step wrapper (error-code to reason mapping, argument
forwarding), the entry-deleted guard, the "is any app id left" test, the
restore helpers that never keep the app and warn exactly when a restore did
not complete, the firmware read that swallows removal errors, the
``RemovalError`` carrier, and the one-operation-at-a-time claim around
``async_remove_app``. Only plain fakes are used; no Home Assistant instance.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from unittest import mock

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import removal
from custom_components.panel_assistant.adb_protocol import (
    InstallAdbError,
    InstallAdbErrorCode,
)
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.install_adb import MoveObservation, MoveStep
from custom_components.panel_assistant.panel_operations import (
    panel_operation_active,
)

_CODES = st.sampled_from(list(InstallAdbErrorCode))
_STEPS = st.sampled_from(list(MoveStep))
_TEXT = st.text(max_size=20)
_HOMES = st.one_of(
    st.none(),
    st.sampled_from(sorted(removal._NOT_A_LAUNCHER)),
    st.text(min_size=1, max_size=20),
)


def _observation(**kw):
    base = {
        "legacy_installed": False,
        "successor_installed": False,
        "home": None,
    }
    base.update(kw)
    return MoveObservation(**base)


class _Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)


def _run(coro):
    return asyncio.run(coro)


@given(code=_CODES, step=_STEPS, home_target=st.one_of(st.none(), _TEXT))
def test_step_maps_every_install_error_to_a_documented_reason(code, step, home_target):
    """An ADB failure becomes the matching RemovalError reason.

    Promised by ``_async_step`` in removal.py: authorization and a changed
    target keep their own reasons; every other code reads as unreachable.
    """

    async def fail(*args, **kwargs):
        raise InstallAdbError(code)

    with (
        mock.patch.object(removal, "async_move_step", fail),
        pytest.raises(removal.RemovalError) as caught,
    ):
        _run(removal._async_step((object(), object()), step, home_target=home_target))
    expected = {
        InstallAdbErrorCode.AUTHORIZATION_REQUIRED: removal.REASON_ADB_AUTHORIZATION,
        InstallAdbErrorCode.TARGET_CHANGED: removal.REASON_PANEL_CHANGED,
    }.get(code, removal.REASON_ADB_UNREACHABLE)
    assert caught.value.reason == expected
    assert caught.value.placeholders == {}


@given(step=_STEPS, home_target=st.one_of(st.none(), _TEXT))
def test_step_forwards_arguments_and_returns_the_observation(step, home_target):
    """The step result is returned unchanged; home_target only when given.

    Promised by ``_async_step`` in removal.py: the home target is passed on
    only for the hand-back step that names one.
    """
    seen = []
    result = _observation(home="x")

    async def fake(target, signer, got_step, **kwargs):
        seen.append((target, signer, got_step, kwargs))
        return result

    target, signer = object(), object()
    with mock.patch.object(removal, "async_move_step", fake):
        got = _run(removal._async_step((target, signer), step, home_target=home_target))
    assert got is result
    expected_kwargs = {} if home_target is None else {"home_target": home_target}
    assert seen == [(target, signer, step, expected_kwargs)]


@given(legacy=st.booleans(), successor=st.booleans(), home=_HOMES)
def test_app_left_means_either_app_id_is_installed(legacy, successor, home):
    """An app is left exactly when the old or the new id is still installed.

    Promised by the ``async_remove_app`` docstring in removal.py: it returns
    once neither id is left; HOME and other fields never matter.
    """
    observed = _observation(
        legacy_installed=legacy, successor_installed=successor, home=home
    )
    assert removal._app_left(observed) is (legacy or successor)


@given(
    entry_id=_TEXT,
    other_id=_TEXT,
    registered=st.sampled_from(["same", "other", "none"]),
)
def test_require_entry_passes_only_for_the_registered_entry(
    entry_id, other_id, registered
):
    """A deleted or replaced entry withdraws consent with panel_changed.

    Promised by the ``_require_entry`` docstring in removal.py.
    """
    entry = SimpleNamespace(entry_id=entry_id)
    other = SimpleNamespace(entry_id=other_id)
    found = {"same": entry, "other": other, "none": None}[registered]
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_get_entry=lambda eid: found)
    )
    if registered == "same":
        removal._require_entry(hass, entry)
    else:
        with pytest.raises(removal.RemovalError) as caught:
            removal._require_entry(hass, entry)
        assert caught.value.reason == removal.REASON_PANEL_CHANGED


@given(
    reason=_TEXT,
    placeholders=st.one_of(st.none(), st.dictionaries(_TEXT, _TEXT, max_size=3)),
)
def test_removal_error_carries_reason_and_placeholders(reason, placeholders):
    """The error exposes its reason and a placeholder dict (empty by default).

    Promised by the ``RemovalError`` docstring in removal.py.
    """
    err = removal.RemovalError(reason, placeholders)
    assert err.reason == reason
    assert str(err) == reason
    assert err.placeholders == (placeholders or {})


_OUTCOMES = st.sampled_from(
    ["restored", "none", "unreachable", "failed", "partial", "refused"]
)


@given(
    outcome=_OUTCOMES,
    raises=st.booleans(),
    which=st.sampled_from(["vendor", "display"]),
)
def test_restore_helpers_never_raise_and_warn_unless_restored(outcome, raises, which):
    """A restore warns exactly when it did not complete and never raises.

    Promised by the docstrings of ``_async_restore_vendor_setup`` and
    ``_async_restore_display_sizing`` in removal.py: never a reason to keep
    the app; an unreachable panel counts as an outcome of "unreachable".
    """

    async def fake(target, signer):
        if raises:
            raise InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE)
        return outcome

    name = {
        "vendor": "async_restore_vendor_setup",
        "display": "async_restore_display_sizing",
    }[which]
    func = {
        "vendor": removal._async_restore_vendor_setup,
        "display": removal._async_restore_display_sizing,
    }[which]
    handler = _Records()
    removal._LOGGER.addHandler(handler)
    try:
        with mock.patch.object(removal.install_adb, name, fake):
            _run(func((object(), object())))
    finally:
        removal._LOGGER.removeHandler(handler)
    warnings = [r for r in handler.records if r.levelno == logging.WARNING]
    effective = "unreachable" if raises else outcome
    if effective in ("restored", "none"):
        assert warnings == []
    else:
        assert len(warnings) == 1
        assert effective in warnings[0].getMessage()


@given(
    firmware=st.one_of(st.none(), _TEXT),
    target_found=st.booleans(),
    failure=st.sampled_from(["none", "target", "step"]),
)
def test_read_firmware_returns_firmware_or_none_and_never_raises(
    firmware, target_found, failure
):
    """The firmware read yields the observed number, or None on any removal error.

    Promised by the ``async_read_firmware`` docstring in removal.py.
    """

    async def fake_target(hass, entry):
        if failure == "target":
            raise removal.RemovalError(removal.REASON_ADB_UNREACHABLE)
        return (
            (SimpleNamespace(local_commands=None), object()) if target_found else None
        )

    async def fake_step(found, step):
        assert step is MoveStep.OBSERVE
        if failure == "step":
            raise removal.RemovalError(removal.REASON_ADB_UNREACHABLE)
        return _observation(firmware=firmware)

    with (
        mock.patch.object(removal, "async_app_target", fake_target),
        mock.patch.object(removal, "_async_step", fake_step),
    ):
        got = _run(removal.async_read_firmware(object(), object()))
    if failure == "none" and target_found:
        assert got == firmware
    else:
        assert got is None


@given(
    entry_id=st.text(min_size=1, max_size=10),
    held=st.booleans(),
    fails=st.booleans(),
)
def test_remove_app_claims_one_operation_and_always_releases(entry_id, held, fails):
    """Removal refuses while busy, and releases its claim even on failure.

    Promised by ``async_remove_app`` in removal.py and the module docstring of
    panel_operations.py: one app-changing operation at a time per panel.
    """
    hass = SimpleNamespace(
        data={},
        verify_event_loop_thread=lambda name: None,
        config_entries=SimpleNamespace(async_get_entry=lambda eid: entry),
    )
    entry = SimpleNamespace(entry_id=entry_id)
    calls = []

    async def fake_remove(h, e):
        calls.append(e)
        assert panel_operation_active(h, e.entry_id)
        if fails:
            raise removal.RemovalError(removal.REASON_REMOVE_FAILED)

    if held:
        hass.data.setdefault(DOMAIN, {})["panel_operations"] = {entry_id}
    with mock.patch.object(removal, "_async_remove_app", fake_remove):
        if held:
            with pytest.raises(removal.RemovalError) as caught:
                _run(removal.async_remove_app(hass, entry))
            assert caught.value.reason == removal.REASON_BUSY
            assert calls == []
            # Another operation's claim is not ours to drop.
            assert panel_operation_active(hass, entry_id)
        else:
            if fails:
                with pytest.raises(removal.RemovalError):
                    _run(removal.async_remove_app(hass, entry))
            else:
                _run(removal.async_remove_app(hass, entry))
            assert calls == [entry]
            assert not panel_operation_active(hass, entry_id)
