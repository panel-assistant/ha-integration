"""Property tests for the pure rules in ``local_adb``.

Covers the wire-code filter (``_code``), the setup report's failure note
(``failure_note`` and ``_failure``), the readiness answer validator and its
note (``_ready``, ``_ready_note``), the held-lease wording (``HeldLease.reason``),
the proved-identity store (``record_identity`` and ``proved_identity``) and
``approval_pending``.
"""

from __future__ import annotations

import math
import re
from types import SimpleNamespace

import pytest
from homeassistant.exceptions import HomeAssistantError
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import install_adb as adb
from custom_components.panel_assistant import local_adb as la
from custom_components.panel_assistant import local_commands as typed
from custom_components.panel_assistant.transport_protocol import ERR_APPROVAL_PENDING

CODE_RE = re.compile(r"[a-z][a-z0-9_-]{0,39}")
HASH = st.text(alphabet="0123456789abcdef", min_size=64, max_size=64)
SAFE_WORDS = st.text(alphabet="abcdefghijklmnopqrstuvwxyz._ ", max_size=30)


@given(st.one_of(st.text(max_size=80), st.none(), st.integers(), st.binary()))
def test_code_is_a_safe_token_or_other(value):
    """A wire code is returned only as a short token, else ``other`` (``_code``)."""
    out = la._code(value)
    assert out == "other" or (out == value and CODE_RE.fullmatch(out))
    assert la._code(out) == out


@given(st.from_regex(CODE_RE, fullmatch=True))
def test_code_keeps_every_valid_code(value):
    """Every code of the documented shape survives unchanged (``_code``)."""
    assert la._code(value) == value


@given(st.from_regex(r"[a-z][a-z0-9_-]{40,90}", fullmatch=True))
def test_code_refuses_an_overlong_token(value):
    """A token past 40 characters is not a wire code (``_code``)."""
    assert la._code(value) == "other"


@given(st.text(max_size=60))
def test_failure_note_never_carries_peer_text(refusal):
    """A refusal's text reaches the report only as a checked code (``failure_note``)."""
    err = typed.LocalCommandRefused(refusal)
    note = la.failure_note(err)
    assert note == f"unknown step; LocalCommandRefused {la._code(refusal)}"


@given(SAFE_WORDS.filter(bool), SAFE_WORDS)
def test_failure_note_reports_step_and_detail(step, detail):
    """Failure carries step and detail, and the note leads with it (_failure)."""
    err = la._failure(step, detail)
    assert err.code is adb.InstallAdbErrorCode.TARGET_UNREACHABLE
    expected = f"{step}: {detail}" if detail else step
    assert err.local_step == expected
    assert la.failure_note(err).startswith(f"{expected}; InstallAdbError ")


@given(st.booleans())
def test_failure_note_names_cause_even_when_suppressed(suppress):
    """A cause hidden with ``from None`` is still named (``failure_note``)."""
    try:
        try:
            raise TimeoutError
        except TimeoutError:
            if suppress:
                raise la._failure("x") from None
            raise la._failure("x") from TimeoutError
    except adb.InstallAdbError as err:
        assert la.failure_note(err).endswith("; caused by TimeoutError")


def answers():
    """Readiness answers: well-formed, and with a key or a type damaged."""
    good = st.fixed_dictionaries(
        {
            "ready": st.booleans(),
            "managed": st.booleans(),
            "recovery_hold": st.booleans(),
        },
        optional={
            "security_unverified": st.booleans(),
            "build_id": st.one_of(HASH, st.none()),
        },
    )
    junk = st.one_of(st.integers(), st.text(max_size=5), st.none(), st.floats())
    extra = st.dictionaries(st.text(max_size=8), junk, max_size=3)
    return st.one_of(
        good,
        st.builds(lambda g, e: {**g, **e}, good, extra),
        st.builds(
            lambda g, k, v: {**g, k: v},
            good,
            st.sampled_from(
                ["ready", "managed", "recovery_hold", "security_unverified", "build_id"]
            ),
            junk,
        ),
    )


def well_formed(result):
    required = {"ready", "managed", "recovery_hold"}
    optional = {"security_unverified", "build_id"}
    if not required <= result.keys() or result.keys() - required - optional:
        return False
    if any(type(v) is not bool for k, v in result.items() if k != "build_id"):
        return False
    if "build_id" in result:
        b = result["build_id"]
        return (isinstance(b, str) and CODE_HASH.fullmatch(b) is not None) or (
            b is None and result["ready"] is False
        )
    return True


CODE_HASH = re.compile(r"[0-9a-f]{64}")


@given(answers())
def test_ready_accepts_only_the_documented_shape(result):
    """Only the documented keys, types and hash pass (_ready)."""
    if well_formed(result):
        assert la._ready(result) is (result["ready"] is True)
    else:
        with pytest.raises(adb.InstallAdbError) as info:
            la._ready(result)
        assert info.value.local_step == "adb.ready: malformed answer"


@given(answers().filter(well_formed), st.one_of(st.none(), HASH))
def test_ready_note_uses_fixed_words_only(result, build):
    """The readiness note names the build only as a fixed word (``_ready_note``)."""
    note = la._ready_note(result, build)
    ready = str(result["ready"]).lower()
    assert note.startswith(f"ready {ready}, build ")
    word = note.split(", build ", 1)[1]
    assert word in {"not reported", "none", "current", "other", "reported"}
    observed = result.get("build_id", ...)
    if observed is ...:
        assert word == "not reported"
    elif observed is None:
        assert word == "none"
    elif build is None:
        assert word == "reported"
    else:
        assert (word == "current") == (observed == build)


@given(st.one_of(st.none(), st.integers(min_value=0, max_value=10**6)))
def test_held_lease_reason_matches_its_wait(wait):
    """The lease text key follows the wait; minutes round up (HeldLease.reason)."""
    key, found = la.HeldLease(wait).reason("p_")
    if wait is None:
        assert (key, found) == ("p_adb_lease", {})
    elif wait == 0:
        assert (key, found) == ("p_adb_lease_switch_now", {})
    else:
        assert key == "p_adb_lease_switch"
        minutes = int(found["minutes"])
        assert minutes == math.ceil(wait / 60)
        assert minutes >= 1 and minutes * 60 >= wait > (minutes - 1) * 60


IDENTITY = st.tuples(
    st.text(max_size=12), st.text(max_size=12), st.text(max_size=12), st.integers(0, 40)
)


@given(
    st.lists(
        st.tuples(st.sampled_from(["a", "b", "c"]), IDENTITY), min_size=1, max_size=8
    )
)
def test_proved_identity_returns_last_record_per_entry(records):
    """Each entry keeps its last proved identity (record_identity)."""
    hass = SimpleNamespace(data={})
    last = {}
    for entry_id, identity in records:
        session = SimpleNamespace(local_adb_identity=None)
        la.record_identity(hass, SimpleNamespace(entry_id=entry_id), session, identity)
        assert session.local_adb_identity == identity
        last[entry_id] = identity
    for entry_id in "abc":
        entry = SimpleNamespace(entry_id=entry_id)
        assert la.proved_identity(hass, entry) == last.get(entry_id)


@given(st.text(max_size=20))
def test_approval_pending_only_for_the_approval_cause(key):
    """Only an approval-keyed Home Assistant cause counts (approval_pending)."""

    def raised(cause):
        try:
            raise la._failure("x") from cause
        except adb.InstallAdbError as err:
            return err

    cause = HomeAssistantError(translation_key=key)
    assert la.approval_pending(raised(cause)) is (key == ERR_APPROVAL_PENDING)
    assert la.approval_pending(raised(None)) is False
    assert la.approval_pending(raised(OSError())) is False
