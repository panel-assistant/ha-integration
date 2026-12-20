"""Properties of the pure parts of ``ha_certificate_recovery.py``.

Covers the request writer, the HTTP body and answer readers, the bundle digest,
the reason texts, the retry back-off with its warn-once rule, and the
owner-needed and forget bookkeeping of ``CertificateRecovery``.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import ha_certificate_recovery as rec

_HEADER_NAME = st.from_regex(r"[A-Za-z][A-Za-z0-9-]{0,15}", fullmatch=True)
_HEADER_VALUE = st.from_regex(r"[A-Za-z0-9+/=._-]{0,40}", fullmatch=True)
_PROOF = st.dictionaries(_HEADER_NAME, _HEADER_VALUE, max_size=4)
_BODY = st.binary(max_size=300)
_REASONS = st.sampled_from(list(rec.RecoveryReason))
_NOW = datetime(2026, 1, 1, tzinfo=UTC)


@given(st.integers(1, 65535), _BODY, _PROOF)
def test_request_carries_the_exact_body_and_its_length(port, body, proof):
    """The write is the head then the exact body bytes, with a matching Content-Length.

    Promised by ``_request``: "Write the exact PEM bytes covered by the pairing proof".
    """
    data = rec._request(port, body, proof)
    head, separator, tail = data.partition(b"\r\n\r\n")
    assert separator
    assert tail == body
    assert f"Content-Length: {len(body)}\r\n".encode() in head + b"\r\n"
    assert head.startswith(f"POST {rec._RECOVERY_PATH} HTTP/1.1\r\n".encode())
    assert f"Host: 127.0.0.1:{port}\r\n".encode() in head + b"\r\n"
    for name, value in proof.items():
        assert f"{name}: {value}\r\n".encode() in head + b"\r\n"


@given(
    st.sampled_from([b"HTTP/1.1", b"HTTP/1.0"]),
    st.from_regex(r"[A-Za-z ]{0,12}", fullmatch=True),
    st.binary(max_size=100).filter(lambda b: b"\r\n\r\n" not in b and b"\r\n" not in b),
    st.one_of(
        _BODY, st.builds(b"\r\n\r\n".join, st.lists(_BODY, min_size=2, max_size=3))
    ),
)
def test_http_body_returns_everything_after_the_first_blank_line(
    version, reason, extra, body
):
    """A 200 answer yields exactly its body, even if the body holds a blank line.

    Promised by ``_http_body``: "Return the body of a successful response".
    """
    status = version + b" 200 " + reason.encode()
    answer = status + b"\r\nX: " + extra + b"\r\n\r\n" + body
    assert rec._http_body(answer) == body


@given(
    st.integers(100, 599).filter(lambda n: n != 200),
    _BODY,
)
def test_http_body_refuses_any_other_status(code, body):
    """A response whose status is not 200 is refused with ValueError.

    Promised by ``_http_body`` ("a successful response") and its callers, which
    treat ValueError as a refusal.
    """
    answer = f"HTTP/1.1 {code} X\r\n\r\n".encode() + body
    try:
        rec._http_body(answer)
    except ValueError:
        return
    raise AssertionError("accepted a non-200 status")


@given(st.binary(max_size=200).filter(lambda b: b"\r\n\r\n" not in b"\r\n" + b))
def test_http_body_without_a_blank_line_is_refused(raw):
    """An answer with no header terminator never yields a body.

    Promised by ``_http_body``: only the "closed HTTP stream" with a full head counts.
    """
    try:
        rec._http_body(b"HTTP/1.1 200 OK\r\n" + raw)
    except ValueError:
        return
    raise AssertionError("accepted an answer without a head terminator")


def _ok(document: bytes) -> bytes:
    return b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n" + document


@given(
    st.sampled_from(["saved", "no-op"]),
    st.dictionaries(st.text(max_size=5), st.integers(), max_size=3),
)
def test_taken_maps_saved_and_no_op(status, extra):
    """The app's ``saved`` answer is True and ``no-op`` is False, whatever else.

    Promised by the ``_taken`` docstring.
    """
    document = {**extra, "status": status}
    assert rec._taken(_ok(json.dumps(document).encode())) is (status == "saved")


@given(st.binary(max_size=200))
def test_taken_only_returns_a_bool_or_refuses_with_value_error(raw):
    """Any answer yields a bool or ValueError, never another exception.

    Promised by ``_taken`` ("Anything else, including an answer that cannot be read,
    is a refusal") and relied on by ``_async_deliver``, which catches only ValueError.
    """
    for answer in (raw, _ok(raw)):
        try:
            result = rec._taken(answer)
        except ValueError:
            continue
        assert isinstance(result, bool)


@given(
    st.one_of(
        st.none(),
        st.integers(),
        st.text(max_size=10),
        st.lists(st.integers(), max_size=3),
        st.dictionaries(
            st.text(max_size=5),
            st.one_of(st.none(), st.integers(), st.text(max_size=10)),
            max_size=3,
        ),
    )
)
def test_taken_refuses_every_document_that_is_not_saved_or_no_op(document):
    """A JSON document without status ``saved`` or ``no-op`` is a refusal.

    Promised by the ``_taken`` docstring: "Anything else ... is a refusal".
    """
    is_known = isinstance(document, dict) and document.get("status") in (
        "saved",
        "no-op",
    )
    if is_known:
        return
    try:
        rec._taken(_ok(json.dumps(document).encode()))
    except ValueError:
        return
    raise AssertionError("accepted an unknown answer")


@given(st.text(max_size=100))
def test_digest_is_the_sha256_hex_of_the_utf8_bundle(bundle):
    """The digest is the lowercase SHA-256 hex of the bundle's UTF-8 bytes.

    The same digest is signed into the proof and sent to the panel, so it must be
    a stable 64-character hex string (``_digest`` and ``_async_deliver``).
    """
    digest = rec._digest(bundle)
    assert digest == hashlib.sha256(bundle.encode("utf-8")).hexdigest()
    assert len(digest) == 64


@given(_REASONS)
def test_every_reason_has_owner_text(reason):
    """Each failure reason has a non-empty explanation for the log and Repair.

    Promised by ``_failed``, which looks up ``_REASON_TEXT[reason]`` for every reason.
    """
    assert rec._REASON_TEXT[reason].strip()


@given(st.lists(_REASONS, min_size=1, max_size=12))
def test_failed_backs_off_doubling_up_to_the_cap_and_warns_once_per_reason(reasons):
    """Waits run one check, doubling, capped at six checks; warns only on a new reason.

    Promised by the comment above ``_FIRST_WAIT`` and the ``_Recovery.warned`` note
    ("an episode warns once per reason").
    """
    recovery = rec._Recovery()
    entry = SimpleNamespace(title="panel")
    manager = rec.CertificateRecovery(SimpleNamespace())
    expected_delay = rec._FIRST_WAIT
    previous = None
    with (
        patch.object(rec.dt_util, "utcnow", return_value=_NOW),
        patch.object(rec, "_LOGGER") as logger,
    ):
        for reason in reasons:
            logger.reset_mock()
            manager._failed(entry, recovery, reason, wait=True)
            assert recovery.reason is reason
            assert recovery.not_before == _NOW + expected_delay
            expected_delay = min(2 * expected_delay, rec._LONGEST_WAIT)
            assert recovery.retry_delay == expected_delay
            assert recovery.retry_delay <= rec._LONGEST_WAIT
            assert logger.warning.call_count == (0 if reason is previous else 1)
            previous = reason


@given(_REASONS, st.integers(0, 3))
def test_failed_without_wait_leaves_the_schedule_alone(reason, repeats):
    """A refusal that cannot be retried by waiting keeps the wait and the time.

    Promised by ``_failed`` (``wait=False``, used when the panel lacks the feature).
    """
    recovery = rec._Recovery()
    manager = rec.CertificateRecovery(SimpleNamespace())
    with patch.object(rec, "_LOGGER"):
        for _ in range(repeats + 1):
            manager._failed(SimpleNamespace(title="p"), recovery, reason, wait=False)
    assert recovery.not_before is None
    assert recovery.retry_delay == rec._FIRST_WAIT
    assert recovery.reason is reason


@given(
    st.lists(
        st.tuples(st.sampled_from(["a", "b", "c"]), st.one_of(st.none(), _REASONS)),
        max_size=10,
    ),
    st.sampled_from(["a", "b", "c"]),
)
def test_needs_owner_tracks_reason_and_forget_clears_only_that_panel(items, target):
    """The owner is needed exactly while a panel holds a reason; forget ends it.

    Promised by ``needs_owner`` and ``forget`` docstrings.
    """
    manager = rec.CertificateRecovery(SimpleNamespace())
    expected = {}
    for entry_id, reason in items:
        manager._panels[entry_id] = rec._Recovery(reason=reason)
        expected[entry_id] = reason is not None
    for entry_id in "abc":
        assert manager.needs_owner(entry_id) is expected.get(entry_id, False)
    manager.forget(target)
    assert manager.needs_owner(target) is False
    for entry_id in "abc":
        if entry_id != target:
            assert manager.needs_owner(entry_id) is expected.get(entry_id, False)
    manager.forget(target)
