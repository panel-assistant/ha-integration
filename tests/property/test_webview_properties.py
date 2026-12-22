"""Property tests for the pure WebView status rules in ``panel_assistant.webview``.

Covers the v1 contract parser (``parse_webview``), the derived status flags on
``WebViewStatus`` (refused, needs_attention, settled, download_unpublished) and
the download failure wording (``download_cause_text``).
"""

from __future__ import annotations

import dataclasses

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.client_errors import InvalidResponseError
from custom_components.panel_assistant.webview import (
    ACTIVE_STATES,
    ATTENTION_STATES,
    FINAL_REFUSALS,
    TRANSACTION_STATES,
    WebViewStatus,
    download_cause_text,
    parse_webview,
)

TOKEN = st.from_regex(r"[A-Za-z0-9_.:-]{1,128}", fullmatch=True)
DIGEST = st.from_regex(r"[0-9a-f]{64}", fullmatch=True)
STATE = st.none() | st.sampled_from(sorted(TRANSACTION_STATES))
REASON = st.none() | st.sampled_from(
    [*sorted(FINAL_REFUSALS), "install_unavailable", "download_failed", "x"]
)
CAUSE = st.none() | st.sampled_from(["not_found", "no_space", "timed_out", "x"])

STATUS = st.builds(
    WebViewStatus,
    supported=st.booleans(),
    eligible=st.booleans(),
    reason=REASON,
    candidate_sha256=st.none() | DIGEST,
    transaction_state=STATE,
    transaction_reason=REASON,
    request_id=st.none() | TOKEN,
    transaction_cause=CAUSE,
    transaction_supplied=st.none() | TOKEN,
    accepts_blob=st.booleans(),
    candidate_size=st.none() | st.integers(min_value=1),
)


@st.composite
def payloads(draw):
    """A valid v1 payload plus the status it must parse to."""
    supported = draw(st.booleans())
    eligible = draw(st.booleans())
    reason = draw(st.none() | TOKEN)
    value = {"schema": 1, "supported": supported, "eligible": eligible}
    if reason is not None or draw(st.booleans()):
        value["reason"] = reason
    digest = size = None
    if draw(st.booleans()):
        digest = draw(DIGEST)
        size = draw(st.integers(min_value=1, max_value=2**40))
        value["candidate"] = {"sha256": digest, "size": size}
    state = tx_reason = request_id = cause = supplied = None
    if draw(st.booleans()):
        state = draw(st.sampled_from(sorted(TRANSACTION_STATES)))
        tx_reason, request_id, cause, supplied = (
            draw(st.none() | TOKEN) for _ in range(4)
        )
        value["transaction"] = {
            "state": state,
            "reason": tx_reason,
            "request_id": request_id,
            "cause": cause,
            "supplied": supplied,
        }
    value["extra"] = draw(st.text())
    expected = WebViewStatus(
        supported,
        eligible,
        reason,
        digest,
        state,
        tx_reason,
        request_id,
        cause,
        supplied,
        False,
        size,
    )
    return value, expected


@given(payloads())
def test_valid_payload_parses_to_its_fields(case):
    """A valid v1 payload yields exactly its fields; unknown remote keys are dropped.

    Promised by ``parse_webview``: it accepts the optional v1 contract "without
    keeping arbitrary remote fields".
    """
    value, expected = case
    status = parse_webview(value)
    assert status == expected
    assert "extra" not in status.as_dict()


@given(payloads())
def test_as_dict_round_trips_through_the_dataclass(case):
    """``as_dict`` carries every field, so rebuilding from it gives an equal status.

    Promised by ``WebViewStatus.as_dict`` ("bounded diagnostic facts") and the frozen
    dataclass definition.
    """
    status = parse_webview(case[0])
    data = status.as_dict()
    assert set(data) == {f.name for f in dataclasses.fields(WebViewStatus)}
    assert WebViewStatus(**data) == status


@given(
    st.one_of(
        st.none(),
        st.integers(),
        st.text(),
        st.lists(st.integers()),
        st.dictionaries(st.text(), st.integers(), max_size=3),
    )
)
def test_non_contract_values_are_refused(value):
    """Anything that is not a dict with ``schema`` 1 and boolean flags is refused.

    Promised by ``parse_webview``: only the v1 contract is accepted.
    """
    with pytest.raises(InvalidResponseError):
        parse_webview(value)


@given(
    st.one_of(
        st.integers().filter(lambda n: n != 1),
        st.just(True),
        st.just(1.0),
        st.text(),
        st.none(),
    ),
    st.booleans(),
    st.booleans(),
)
def test_wrong_schema_is_refused_even_with_valid_flags(schema, supported, eligible):
    """A schema other than the integer 1 (including ``True`` and ``1.0``) is refused.

    Promised by ``parse_webview``: ``type(...) is int`` and ``== 1`` are both
    required.
    """
    with pytest.raises(InvalidResponseError):
        parse_webview({"schema": schema, "supported": supported, "eligible": eligible})


@given(
    st.sampled_from(["supported", "eligible"]),
    st.one_of(st.integers(), st.text(), st.none(), st.floats()),
)
def test_flags_must_be_real_booleans(name, bad):
    """``supported`` and ``eligible`` must be booleans, not truthy values.

    Promised by ``parse_webview``: both are checked with ``type(...) is bool``.
    """
    value = {"schema": 1, "supported": True, "eligible": True, name: bad}
    with pytest.raises(InvalidResponseError):
        parse_webview(value)


@given(
    (
        st.text(max_size=140)
        | st.from_regex(r"[A-Za-z0-9_.:-]{129,140}", fullmatch=True)
    ).filter(
        lambda s: (
            not (
                1 <= len(s) <= 128
                and all(c.isascii() and (c.isalnum() or c in "_.:-") for c in s)
            )
        )
    )
)
def test_free_text_outside_the_token_alphabet_is_refused(bad):
    """Reason, request id, cause and supplied accept only short token strings.

    Promised by ``parse_webview`` through ``_text``: remote prose is never kept.
    """
    base = {"schema": 1, "supported": True, "eligible": True}
    with pytest.raises(InvalidResponseError):
        parse_webview({**base, "reason": bad})
    with pytest.raises(InvalidResponseError):
        parse_webview({**base, "transaction": {"state": "installed", "cause": bad}})


@given(st.text(min_size=1, max_size=64).filter(lambda s: s not in TRANSACTION_STATES))
def test_unknown_transaction_state_is_refused(state):
    """A transaction state outside the known set is refused.

    Promised by ``parse_webview`` against ``TRANSACTION_STATES``.
    """
    value = {
        "schema": 1,
        "supported": True,
        "eligible": True,
        "transaction": {"state": state},
    }
    with pytest.raises(InvalidResponseError):
        parse_webview(value)


@given(st.text(max_size=80) | DIGEST | DIGEST.map(str.upper))
def test_candidate_digest_must_be_lowercase_sha256(text):
    """A candidate digest is kept only if it is 64 lowercase hex characters.

    Promised by ``parse_webview`` through the ``_SHA256`` pattern.
    """
    value = {
        "schema": 1,
        "supported": True,
        "eligible": True,
        "candidate": {"sha256": text},
    }
    ok = len(text) == 64 and all(c in "0123456789abcdef" for c in text)
    if ok:
        assert parse_webview(value).candidate_sha256 == text
    else:
        with pytest.raises(InvalidResponseError):
            parse_webview(value)


REFUSED_LIKE = st.builds(
    WebViewStatus,
    supported=st.just(True),
    eligible=st.just(False),
    reason=st.sampled_from(sorted(FINAL_REFUSALS)),
    candidate_sha256=DIGEST,
    transaction_state=st.sampled_from([None, "deferred", "rejected", "installed"]),
    transaction_reason=st.sampled_from(
        [None, "install_unavailable", "download_failed"]
    ),
    request_id=st.none(),
    transaction_cause=st.sampled_from([None, "no_space", "not_found"]),
)


@given(REFUSED_LIKE)
def test_final_refusal_is_refused_except_a_storage_deferral(status):
    """A not-eligible final reason is a refusal, except a retryable no-space deferral.

    Promised by ``WebViewStatus.refused`` and ``FINAL_REFUSALS``: a refusal needs
    no active install, and one panel-reported no-space deferral still allows Retry.
    """
    storage_retry = (
        status.reason == "insufficient_storage"
        and status.transaction_state == "deferred"
        and status.transaction_reason == "install_unavailable"
        and status.transaction_cause == "no_space"
    )
    assert status.refused is (not storage_retry)
    if status.refused:
        assert not status.needs_attention
        assert status.settled or status.transaction_state == "submitted_unknown"


FAILED_DOWNLOAD = st.builds(
    WebViewStatus,
    supported=st.booleans(),
    eligible=st.booleans(),
    reason=st.none(),
    candidate_sha256=st.none() | DIGEST,
    transaction_state=st.sampled_from(["deferred", "rejected"]),
    transaction_reason=st.sampled_from(["download_failed", "install_unavailable"]),
    request_id=st.none(),
    transaction_cause=CAUSE,
)


@given(STATUS | FAILED_DOWNLOAD)
def test_unpublished_means_failed_download_without_another_cause(status):
    """A download is unpublished only after a deferred failure with no other cause.

    Promised by ``WebViewStatus.download_unpublished``: HTTP 404 or an app that
    names no cause; any other cause is a Repair.
    """
    expected = (
        status.transaction_state == "deferred"
        and status.transaction_reason == "download_failed"
        and status.transaction_cause in (None, "not_found")
    )
    assert status.download_unpublished is expected


@given(STATUS)
def test_submitted_unknown_settles_only_on_a_current_provider(status):
    """``submitted_unknown`` settles only on a ``current`` provider with a digest.

    Promised by ``WebViewStatus.settled``: only the panel's own current provider
    proves how it ended.
    """
    if status.transaction_state == "submitted_unknown" and not (
        status.reason == "current" and status.candidate_sha256 is not None
    ):
        assert not status.settled


@given(STATUS)
def test_derived_flags_agree_with_each_other(status):
    """Refused, active, attention and settled statuses never contradict.

    Promised by the ``WebViewStatus`` docstrings: a refusal is never an active
    install and never needs attention; a settled status has no active work.
    """
    if status.refused:
        assert not status.eligible
        assert status.transaction_state not in ACTIVE_STATES
        assert not status.needs_attention
    if status.needs_attention:
        assert status.supported
        assert status.candidate_sha256 is not None
    if status.settled:
        assert status.transaction_state not in ACTIVE_STATES
        assert not status.needs_attention or status.download_unpublished
    if status.transaction_state in ACTIVE_STATES:
        assert not status.settled
        assert not status.refused
    if status.download_unpublished:
        assert status.download_failed
        assert status.transaction_state in ATTENTION_STATES


@given(st.integers(min_value=0, max_value=999))
def test_http_cause_names_the_status_code(code):
    """An ``http_<digits>`` cause is worded with its own status code.

    Promised by ``download_cause_text``.
    """
    assert download_cause_text(f"http_{code}").endswith(f"HTTP {code}")


@given(st.none() | st.text(max_size=30))
def test_cause_text_is_never_empty(cause):
    """Every cause, known or not, gives a non-empty line, never an exception.

    Promised by ``download_cause_text``: "the way a log line reads it".
    """
    assert download_cause_text(cause)
