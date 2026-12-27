"""Property tests for device setup and its Repair.

Covers the Repair id, the device admin claim answers (dpm line wording, the
helper reply, the helper refusal), the local route fallback rule, the report
redaction of a recorded pass, and the bounded per-entry list of tries.
"""

from __future__ import annotations

from types import SimpleNamespace

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import device_setup as ds
from custom_components.panel_assistant.adb_protocol import (
    InstallAdbError,
    InstallAdbErrorCode,
)
from custom_components.panel_assistant.local_commands import LocalCommandRefused
from custom_components.panel_assistant.repairs_device_setup import _without_identity

SETUP_ATTEMPTS = ds.SETUP_ATTEMPTS
text = st.text(max_size=20)
one_line = st.text(
    alphabet=st.characters(blacklist_categories=("Cc", "Cs", "Zs", "Zl", "Zp")),
    min_size=1,
    max_size=15,
)


@given(a=text, b=text)
def test_issue_id_is_one_per_entry(a: str, b: str) -> None:
    """Distinct entries get distinct Repair ids (device_setup_issue_id)."""
    assert ds.device_setup_issue_id(a).endswith(a)
    assert (ds.device_setup_issue_id(a) == ds.device_setup_issue_id(b)) == (a == b)


@given(line=st.one_of(st.none(), text.filter(lambda s: not s.startswith("dpm:"))))
def test_dpm_answer_without_dpm_line_is_not_reported(line: str | None) -> None:
    """A missing or non-dpm line reads 'not reported' (_dpm_answer)."""
    assert ds._dpm_answer(line) == "not reported"


@given(output=text)
def test_dpm_answer_listed_ignores_output(output: str) -> None:
    """A listed admin means dpm was not run, whatever follows (_dpm_answer)."""
    assert ds._dpm_answer(f"dpm:listed:{output}") == ds._dpm_answer("dpm:listed:")
    assert "not run" in ds._dpm_answer(f"dpm:listed:{output}")


@given(
    status=st.from_regex(r"[0-9]{1,3}", fullmatch=True),
    output=text,
)
def test_dpm_answer_exit_carries_status_and_output(status: str, output: str) -> None:
    """An exit status is reported with its stripped output, or 'no output'
    when blank (_dpm_answer). Output may itself contain colons."""
    answer = ds._dpm_answer(f"dpm:{status}:{output}")
    assert answer.startswith(f"exit {status}")
    if output.strip():
        assert answer == f"exit {status}: {output.strip()}"
    else:
        assert answer == f"exit {status}, no output"


helper_fields = st.dictionaries(
    st.sampled_from(["admin", "dpm_status", "dpm_output", "readback_status", "other"]),
    st.one_of(
        text,
        st.sampled_from(
            ["active", "listed", "timeout", "failed", "0", "1", "signal 9"]
        ),
    ),
)


@given(fields=helper_fields)
def test_helper_answer_shape_and_route(fields: dict[str, str]) -> None:
    """The helper's answer always names the helper route and has the three
    support-report keys, whatever the reply held (_helper_admin_answer)."""
    answer = ds._helper_admin_answer(fields)
    assert set(answer) == {"route", "readback", "dpm_set_active_admin"}
    assert answer["route"] == ds._ROUTE_HELPER
    assert all(isinstance(v, str) and v for v in answer.values())


@given(fields=helper_fields)
def test_helper_answer_readback_follows_admin_field(fields: dict[str, str]) -> None:
    """With a readback status the admin is 'listed' only when the helper said
    admin=active; without one the raw admin field is quoted, and an older
    helper reply with only the readback leaves dpm unreported
    (_helper_admin_answer)."""
    answer = ds._helper_admin_answer(fields)
    if "readback_status" in fields:
        if fields.get("admin") == "active":
            assert answer["readback"] == "admin listed"
        else:
            assert answer["readback"].startswith("admin not listed")
            assert fields["readback_status"] in answer["readback"]
    else:
        assert answer["readback"] == f"admin {fields.get('admin', 'not reported')}"
    if "dpm_status" not in fields:
        assert answer["dpm_set_active_admin"] == ds._HELPER_SILENT


@given(status=st.sampled_from(["timeout", "failed", "signal 9"]), output=text)
def test_helper_answer_dpm_that_did_not_exit(status: str, output: str) -> None:
    """A dpm that timed out or was signalled is 'did not finish', never
    reported as an exit code (_helper_admin_answer)."""
    answer = ds._helper_admin_answer({"dpm_status": status, "dpm_output": output})
    assert answer["dpm_set_active_admin"].startswith(f"did not finish ({status})")


@given(refusal=one_line, claiming=st.booleans())
def test_helper_refusal_only_while_claiming(refusal: str, claiming: bool) -> None:
    """The helper's refusal is the claim's answer only during the claim and
    only for a typed refusal (_helper_refusal)."""
    refused = ds._helper_refusal(LocalCommandRefused(refusal), claiming)
    other = ds._helper_refusal(
        InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE), claiming
    )
    assert other is None
    if claiming:
        assert refused is not None
        assert refused["route"] == ds._ROUTE_HELPER
        assert refused["readback"] == f"helper refused: {refusal}"
    else:
        assert refused is None


@given(
    code=st.sampled_from(
        [InstallAdbErrorCode.TARGET_UNREACHABLE] * 4
        + [
            InstallAdbErrorCode.TARGET_CHANGED,
            InstallAdbErrorCode.INSTALLED_PACKAGE_MISSING,
        ]
    ),
    via=st.booleans(),
    opened=st.booleans(),
    refused=st.booleans(),
)
def test_local_route_fallback_rule(
    code: InstallAdbErrorCode, via: bool, opened: bool, refused: bool
) -> None:
    """Only an unreachable local route that touched no network ADB and was
    not an explicit refusal may fall back (_local_route_unreachable)."""
    if refused:
        err = LocalCommandRefused("busy")
        err.code = code
        err.via_network_adb = via
    else:
        err = InstallAdbError(code, via_network_adb=via)
    err.network_opened = opened
    expected = (
        code is InstallAdbErrorCode.TARGET_UNREACHABLE
        and not via
        and not opened
        and not refused
    )
    assert ds._local_route_unreachable(err) is expected


record = st.dictionaries(
    st.sampled_from(["did", "at", "reason", "route"]), text, max_size=4
)


@given(rec=st.one_of(record, text, st.none(), st.lists(text)))
def test_without_identity_redaction(rec: object) -> None:
    """A sent report drops the panel identity ('did') and nothing else; an
    unredacted record, or a non-dict marker, passes through unchanged
    (_without_identity)."""
    assert _without_identity(rec, redact=False) is rec
    out = _without_identity(rec, redact=True)
    if isinstance(rec, dict):
        assert "did" not in out
        assert out == {k: v for k, v in rec.items() if k != "did"}
        assert "did" in rec or out == rec
    else:
        assert out is rec


def _hass(present: bool) -> SimpleNamespace:
    return SimpleNamespace(
        config_entries=SimpleNamespace(
            async_get_entry=lambda _id: object() if present else None
        )
    )


@given(reasons=st.lists(one_line, min_size=0, max_size=3 * SETUP_ATTEMPTS))
def test_recent_tries_keep_newest_bounded_oldest_first(reasons: list[str]) -> None:
    """Tries are kept oldest first, at most SETUP_ATTEMPTS, dropping the
    oldest (recent_tries, _record_try)."""
    ds._forget_tries("e")
    token = ds._TRY_PASS.set(ds._PASSES["e"])
    try:
        for reason in reasons:
            ds._record_try(_hass(True), "e", reason)
        kept = [t["reason"] for t in ds.recent_tries("e")]
        assert kept == reasons[-SETUP_ATTEMPTS:]
        # The returned list is a copy.
        ds.recent_tries("e").clear()
        assert len(ds.recent_tries("e")) == len(kept)
    finally:
        ds._TRY_PASS.reset(token)
        ds.async_forget_entry("e")


@given(reasons=st.lists(one_line, min_size=1, max_size=4))
def test_ended_pass_and_removed_entry_record_nothing(reasons: list[str]) -> None:
    """A try whose pass ended, or whose entry was removed, records nothing and
    a new pass starts with an empty report (_record_try, _forget_tries)."""
    ds._forget_tries("e")
    token = ds._TRY_PASS.set(ds._PASSES["e"])
    try:
        ds._record_try(_hass(True), "e", reasons[0])
        assert len(ds.recent_tries("e")) == 1
        ds._record_try(_hass(False), "e", "gone")
        assert len(ds.recent_tries("e")) == 1
        ds._forget_tries("e")
        assert ds.recent_tries("e") == []
        for reason in reasons:
            ds._record_try(_hass(True), "e", reason)
        assert ds.recent_tries("e") == []
    finally:
        ds._TRY_PASS.reset(token)
        ds.async_forget_entry("e")
