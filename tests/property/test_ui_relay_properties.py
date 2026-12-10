"""Properties of the pure parts of ``ui_relay.py``.

Covers the browser request schema (a page never sets its origin, manage and
command requests are told apart, bounded deadline), the header-safe
``media_type``, ``content_type``, the frames built for the page (``_frame`` and
``_refused``), the bundle unzip guard (``_unzip``), and the two recognisers that
decide whether a refused profile mutation provably left the catalogue unchanged.
"""

from __future__ import annotations

import io
import zipfile

import voluptuous as vol
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import ui_relay
from custom_components.panel_assistant.transport_protocol import (
    ERR_INVALID_VALUE,
    OUTCOME_FAILED,
    OUTCOME_REFUSED,
)
from custom_components.panel_assistant.transport_sessions import CommandOutcome

_COMMAND_IDS = st.from_regex(r"[A-Za-z0-9_-]{1,64}", fullmatch=True)
_OPS = st.from_regex(r"[a-z][a-z0-9_.]{0,63}", fullmatch=True)
_CHANNELS = st.from_regex(r"[a-z][a-z0-9_]{0,47}", fullmatch=True)
_JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=8),
    lambda c: (
        st.lists(c, max_size=3) | st.dictionaries(st.text(max_size=5), c, max_size=3)
    ),
    max_leaves=8,
)
_DEADLINES = st.integers(1, ui_relay.MAX_DEADLINE_MS)
_SHA = st.text("0123456789abcdef", min_size=64, max_size=64)


@st.composite
def _requests(draw):
    kind = draw(st.sampled_from(["manage", "command"]))
    request = {"kind": kind, "command_id": draw(_COMMAND_IDS)}
    if kind == "manage":
        request["op"] = draw(_OPS)
    else:
        request["channel"] = draw(_CHANNELS)
    if draw(st.booleans()):
        request["args"] = draw(st.dictionaries(st.text(max_size=5), _JSON, max_size=3))
    if draw(st.booleans()):
        request["deadline_ms"] = draw(_DEADLINES)
    return request


@given(
    _requests(),
    st.dictionaries(st.sampled_from(["origin", "admin", "user_id", "x"]), _JSON),
)
def test_request_schema_accepts_valid_and_drops_extra_keys(request, extra):
    """Valid requests pass; unknown keys (a page's claimed origin) are dropped.

    Promised by ``REQUEST_SCHEMA``: "A page never sets its origin: anything it
    sent is dropped here and replaced."
    """
    parsed = ui_relay.REQUEST_SCHEMA({**extra, **request})
    assert set(parsed) <= {
        "kind",
        "command_id",
        "op",
        "args",
        "channel",
        "value",
        "deadline_ms",
    }
    for key, value in request.items():
        assert parsed[key] == value
    assert parsed["deadline_ms"] == request.get(
        "deadline_ms", ui_relay.DEFAULT_DEADLINE_MS
    )
    assert parsed["args"] == request.get("args", {})


@given(_requests(), st.data())
def test_request_schema_refuses_mixed_op_and_channel(request, data):
    """A manage request names an op and a command a channel, never the other.

    Promised by ``_request_consistent`` in ``ui_relay.py``.
    """
    mixed = dict(request)
    if request["kind"] == "manage":
        mixed["channel"] = data.draw(_CHANNELS)
    else:
        mixed["op"] = data.draw(_OPS)
    try:
        ui_relay.REQUEST_SCHEMA(mixed)
    except vol.Invalid:
        return
    raise AssertionError("mixed request accepted")


@given(
    _requests(),
    st.one_of(
        st.integers(max_value=0),
        st.integers(min_value=ui_relay.MAX_DEADLINE_MS + 1),
        st.booleans(),
        st.floats(),
        st.text(max_size=4),
    ),
)
def test_request_schema_deadline_is_a_bounded_integer(request, deadline):
    """A deadline outside 1..MAX_DEADLINE_MS, or not a plain int, is refused.

    Promised by the ``deadline_ms`` entry of ``REQUEST_SCHEMA``.
    """
    try:
        ui_relay.REQUEST_SCHEMA({**request, "deadline_ms": deadline})
    except vol.Invalid:
        return
    raise AssertionError("bad deadline accepted")


@given(st.one_of(st.text(max_size=80), _JSON))
def test_media_type_is_header_safe_and_idempotent(value):
    """The result is a plain type/subtype or octet-stream, and is stable.

    Promised by the ``media_type`` docstring: a content type safe to send as a
    header, else bytes.
    """
    result = ui_relay.media_type(value)
    assert result == "application/octet-stream" or ui_relay._MEDIA_TYPE.fullmatch(
        result
    )
    assert not any(c in result for c in ";\r\n ")
    assert ui_relay.media_type(result) == result


@given(
    st.from_regex(
        r"[a-z0-9][a-z0-9_.+-]{0,20}/[a-z0-9][a-z0-9_.+-]{0,20}", fullmatch=True
    ),
    st.text(alphabet="; =charset-utf8", max_size=20),
    st.booleans(),
)
def test_media_type_drops_parameters_and_case(kind, params, upper):
    """Parameters after the type are dropped and the type is lower-cased.

    Promised by the ``media_type`` docstring: "Parameters such as a charset are
    dropped: the type before them is kept."
    """
    sent = (kind.upper() if upper else kind) + ";" + params
    assert ui_relay.media_type(sent) == kind


@given(st.text(max_size=30))
def test_content_type_always_returns_a_type(path):
    """Every path gets some type/subtype string, never an empty value.

    Promised by ``content_type``: "the content type a bundle file is served with".
    """
    result = ui_relay.content_type(path)
    assert isinstance(result, str) and "/" in result


@given(
    _COMMAND_IDS,
    st.sampled_from(["applied", "refused", "failed"]),
    st.none() | st.text(min_size=1, max_size=8),
    st.none() | _JSON,
    st.none() | st.integers(100, 599),
    st.none()
    | st.dictionaries(st.text(min_size=1, max_size=5), st.text(max_size=5), max_size=2),
)
def test_frame_carries_id_and_only_present_fields(
    command_id, outcome, code, result, status, headers
):
    """A frame holds the page's id, the outcome, and exactly the non-None extras.

    Promised by the ``_frame`` docstring: the answer "under the page's own ID".
    """
    frame = ui_relay._frame(
        command_id, CommandOutcome(outcome, code, result, status, headers)
    )
    assert frame["command_id"] == command_id
    assert frame["outcome"] == outcome
    expected = {"code": code, "result": result, "status": status, "headers": headers}
    for key, value in expected.items():
        if value is None:
            assert key not in frame
        else:
            assert frame[key] == value
    assert set(frame) <= {"command_id", "outcome", *expected}


@given(
    _COMMAND_IDS,
    st.dictionaries(st.sampled_from(["reason", "field", "why"]), _JSON, max_size=3),
)
def test_refused_frame_is_an_invalid_value_refusal(command_id, result):
    """A refusal is outcome refused with the invalid-value code and any detail.

    Promised by ``_refused`` in ``ui_relay.py``.
    """
    frame = ui_relay._refused(command_id, **result)
    assert frame["command_id"] == command_id
    assert frame["outcome"] == OUTCOME_REFUSED
    assert frame["code"] == ERR_INVALID_VALUE
    assert (frame.get("result") == result) if result else ("result" not in frame)


def _zip(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries:
            archive.writestr(name, data)
    return buffer.getvalue()


_SEGMENT = st.text("abcxyz019_-.", min_size=1, max_size=6).filter(
    lambda s: s not in (".", "..")
)
_SAFE_PATHS = st.lists(_SEGMENT, min_size=1, max_size=3).map("/".join)


@given(st.dictionaries(_SAFE_PATHS, st.binary(max_size=30), max_size=6))
@settings(max_examples=30)
def test_unzip_round_trips_safe_bundles(files):
    """A bundle of safe relative paths unzips to the same files.

    Promised by ``_unzip``: "a bundle's files by relative path".
    """
    # a path that is a prefix directory of another cannot be both file and dir
    names = sorted(files)
    if any(b.startswith(a + "/") for a in names for b in names):
        return
    assert ui_relay._unzip(_zip(files.items())) == files


@given(
    _SAFE_PATHS,
    st.sampled_from(["../", "a/../", "/", "a\\"]),
    _SAFE_PATHS,
)
@settings(max_examples=30)
def test_unzip_refuses_escaping_paths(good, bad_prefix, tail):
    """One unsafe member makes the whole bundle bad (None), however many are safe.

    Promised by ``_unzip``: "or nothing for a bad bundle".
    """
    assert ui_relay._unzip(_zip([(good, b"x"), (bad_prefix + tail, b"y")])) is None


@given(st.binary(max_size=64))
def test_unzip_of_non_zip_bytes_is_none(data):
    """Bytes that are not a zip archive give None rather than raising.

    Promised by ``_unzip``: "or nothing for a bad bundle".
    """
    if zipfile.is_zipfile(io.BytesIO(data)):
        return
    assert ui_relay._unzip(data) is None


def _refusal(revision, op, expected, extra_issues=()):
    issues = [{"severity": "error", "path": "p", "message": "m"}, *extra_issues]
    result = {
        "ok": False,
        "error": "profile-mutation-rejected",
        "catalog_revision": revision,
        "status": {"catalog_revision": revision},
        "issues": issues,
    }
    outcome = CommandOutcome(OUTCOME_REFUSED, OUTCOME_FAILED, result, 409)
    return ui_relay._profile_refusal_unchanged(op, expected, outcome, result, 0)


@given(
    st.sampled_from(sorted(ui_relay._PROFILE_CAS_MUTATIONS)),
    st.integers(0, 10**6),
    st.sampled_from(
        [
            "catalog-reservation-failed",
            "profile-delete-failed",
            "profile-store-failed",
            "selection-persist-failed",
        ]
    ),
)
def test_profile_refusal_with_storage_failure_is_never_unchanged(op, revision, code):
    """A storage failure keeps the refusal fenced even at the expected revision.

    Promised by the comment in ``_profile_refusal_unchanged``: ambiguous storage
    failures stay fenced even if the returned status has not advanced.
    """
    issue = {
        "severity": "error",
        "path": "p",
        "message": "m",
        "presentation_code": code,
    }
    assert _refusal(revision, op, revision, [issue]) is False
    assert _refusal(revision, op, revision) is True


@given(
    st.sampled_from(sorted(ui_relay._PROFILE_CAS_MUTATIONS)),
    st.integers(0, 10**6),
    st.integers(0, 10**6),
)
def test_profile_refusal_at_other_revision_needs_a_stale_issue(op, revision, expected):
    """A mutation refused at a revision other than expected counts only as stale.

    Promised by ``_profile_refusal_unchanged``: a compare-and-set mutation is
    unchanged at the expected revision or when the catalogue reports it stale.
    """
    if revision == expected:
        return
    assert _refusal(revision, op, expected) is False
    stale = {
        "severity": "error",
        "path": "catalog_revision",
        "message": "m",
        "presentation_code": "catalog-stale",
    }
    assert _refusal(revision, op, expected, [stale]) is True


@given(
    _SHA, st.integers(0, 10**6), st.integers(0, 10**6), st.text(min_size=1, max_size=5)
)
def test_managed_incompatible_receipt_proves_unchanged_only_at_expected(
    sha, expected, sequence, ident
):
    """An exact profile-incompatible receipt proves no change at the expected revision.

    Promised by ``_managed_profile_unchanged``: exact managed receipts that
    prove no catalogue advance; any mismatching field breaks the proof.
    """
    args = {
        "expected_catalog_revision": expected,
        "assignment_id": "a" + ident,
        "intent_id": "i",
        "sequence": sequence,
    }
    receipt = {
        "assignment_id": args["assignment_id"],
        "intent_id": "i",
        "sequence": sequence,
        "ref": None,
        "state": "rejected",
        "error": "profile-incompatible",
    }
    result = {
        "ok": False,
        "error": "profile-incompatible",
        "status": {"catalog_revision": expected},
        "receipt": receipt,
    }
    assert ui_relay._managed_profile_unchanged(args, result) is True
    moved = {**result, "status": {"catalog_revision": expected + 1}}
    assert ui_relay._managed_profile_unchanged(args, moved) is False
    other = {**result, "receipt": {**receipt, "sequence": sequence + 1}}
    assert ui_relay._managed_profile_unchanged(args, other) is False
