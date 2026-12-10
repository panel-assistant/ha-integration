"""Property tests for the pure helpers in ``panel_assistant.entity_filter_handover``.

Covers the native JSON quoting and hash check, the stored entity-id grammar,
the sorted-unique id validator, the panel binding and status comparison
helpers, the traffic-free status snapshot, the owner-instance prefix parser,
the path validator and the strict source parser.
"""

from __future__ import annotations

import copy
import hashlib
import json

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.entity_filter_handover import (
    _NATIVE_WHITESPACE,
    _ids,
    _native_json,
    _native_status_snapshot,
    _owner_instance,
    _panel_binding,
    _path,
    _reported_status_matches,
    _source,
    _stored_ids,
    _Unavailable,
    _verify_hash,
)

_domain = st.from_regex(r"[a-z][a-z0-9_]{0,8}", fullmatch=True)
_object = st.from_regex(r"[a-z0-9][a-z0-9_]{0,10}", fullmatch=True)
entity_ids = st.builds(lambda d, o: f"{d}.{o}", _domain, _object)

scalars = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-(1 << 53), max_value=1 << 53),
    st.text(max_size=20),
)
envelopes = st.dictionaries(st.text(max_size=10), scalars, max_size=6)


@given(envelopes)
def test_native_json_round_trips_through_json(body):
    """Quoting slashes never changes the value: it parses back to the input.

    Promised by ``_native_json`` (Android quoting of forward slashes).
    """
    text = _native_json(body)
    assert json.loads(text) == body
    assert "/" not in text.replace("\\/", "")


@given(envelopes)
def test_native_json_is_order_independent(body):
    """Key order does not change the canonical text (``sort_keys``).

    Promised by ``_native_json`` as the hashed canonical form.
    """
    reordered = dict(reversed(list(body.items())))
    assert _native_json(body) == _native_json(reordered)


@given(envelopes, st.text(min_size=1, max_size=20))
def test_verify_hash_accepts_the_declared_digest(body, algorithm):
    """A digest over ``algorithm + newline + native JSON`` verifies.

    Promised by ``_verify_hash``.
    """
    digest = hashlib.sha256(
        (algorithm + "\n" + _native_json(body)).encode()
    ).hexdigest()
    _verify_hash({"algorithm": algorithm, "sha256": digest}, algorithm, body)


@given(envelopes, st.text(min_size=1, max_size=20), st.text(min_size=1, max_size=5))
def test_verify_hash_rejects_a_changed_body(body, algorithm, extra):
    """A body altered after hashing, or a wrong algorithm, is refused.

    Promised by ``_verify_hash`` raising ``native_evidence_hash_mismatch``.
    """
    digest = hashlib.sha256(
        (algorithm + "\n" + _native_json(body)).encode()
    ).hexdigest()
    good = {"algorithm": algorithm, "sha256": digest}
    changed = {**body, "\u0000extra": extra}
    with pytest.raises(_Unavailable):
        _verify_hash(good, algorithm, changed)
    with pytest.raises(_Unavailable):
        _verify_hash(good, algorithm + "x", body)
    with pytest.raises(_Unavailable):
        _verify_hash({**good, "sha256": digest.upper()}, algorithm, body)


_separators = st.sampled_from(["\n", "\r\n", "\r"])
_pad = st.text(alphabet=list(_NATIVE_WHITESPACE), max_size=3)


@given(
    st.lists(entity_ids, max_size=10),
    st.lists(st.tuples(_separators, _pad, _pad), min_size=12, max_size=12),
)
def test_stored_ids_normalise_to_sorted_unique(ids, decorations):
    """Stored ids parse to the sorted unique set whatever the line endings,
    padding, blank lines and duplicates.

    Promised by ``_stored_ids`` (Kotlin line and trim grammar).
    """
    lines = ids + ids[:2] + [""]
    text = ""
    for line, (sep, left, right) in zip(lines, decorations, strict=False):
        text += left + line + right + sep
    assert _stored_ids(text) == tuple(sorted(set(ids)))


@given(st.lists(entity_ids, max_size=10), st.text(max_size=8))
def test_stored_ids_refuse_a_malformed_line(ids, junk):
    """A line that is not an entity id makes the whole value unavailable.

    Promised by ``_stored_ids`` delegating to the strict ``_ids`` check.
    """
    bad = junk.strip(_NATIVE_WHITESPACE)
    if not bad or "\n" in bad or "\r" in bad:
        return
    from custom_components.panel_assistant.entity_filter_analyzer import is_entity_id

    if is_entity_id(bad):
        return
    with pytest.raises(_Unavailable):
        _stored_ids("\n".join([*ids, bad]))


_panel = st.dictionaries(
    st.sampled_from(["id", "host", "reported", "running_seconds", "name"]),
    st.one_of(st.integers(), st.text(max_size=5), st.none()),
)


@given(_panel)
def test_panel_binding_drops_only_accounting_keys(panel):
    """The binding keeps every key except the advancing accounting ones, is
    idempotent and leaves its input untouched.

    Promised by ``_panel_binding`` docstring.
    """
    before = copy.deepcopy(panel)
    bound = _panel_binding(panel)
    assert panel == before
    assert bound == {
        k: v for k, v in panel.items() if k not in {"reported", "running_seconds"}
    }
    assert _panel_binding(bound) == bound
    assert _panel_binding(None) is None


_status = st.fixed_dictionaries(
    {
        "dashboard": st.text(max_size=5),
        "view": st.text(max_size=5),
        "applied": st.integers(),
        "received_at": st.text(min_size=1, max_size=5),
    }
)


@given(_status, st.text(min_size=1, max_size=5))
def test_reported_status_ignores_only_receipt_time(captured, new_time):
    """A fresh receipt time still matches; any other changed fact does not.

    Promised by ``_reported_status_matches`` docstring.
    """
    assert _reported_status_matches({**captured, "received_at": new_time}, captured)
    assert not _reported_status_matches({**captured, "received_at": ""}, captured)
    assert not _reported_status_matches(
        {**captured, "view": captured["view"] + "x"}, captured
    )
    assert not _reported_status_matches(
        {k: v for k, v in captured.items() if k != "view"}, captured
    )


_traffic = st.dictionaries(
    st.sampled_from(
        [
            "batches",
            "sampleMs",
            "frames",
            "frameChars",
            "payloadBytes",
            "entityUpdates",
            "processingMicros",
            "observerMicros",
            "keep",
            "other",
        ]
    ),
    st.integers(),
)


@given(_traffic, st.dictionaries(st.sampled_from(["a", "b"]), st.integers()))
def test_status_snapshot_drops_cumulative_traffic_only(traffic, extra):
    """The snapshot removes the cumulative traffic counters, keeps everything
    else, is idempotent and does not mutate its input.

    Promised by ``_native_status_snapshot`` docstring.
    """
    value = {"runtime": {"traffic": traffic, "mode": 1}, **extra}
    before = copy.deepcopy(value)
    snap = _native_status_snapshot(value)
    assert value == before
    kept = {k: v for k, v in traffic.items() if k in {"keep", "other"}}
    assert snap == {**extra, "runtime": {"traffic": kept, "mode": 1}}
    assert _native_status_snapshot(snap) == snap


@given(st.text(min_size=1, max_size=30), st.text(max_size=10))
def test_owner_instance_reads_a_length_prefix(owner, tail):
    """``<length>:<owner><tail>`` yields the owner of that length.

    Promised by ``_owner_instance`` (length-prefixed value).
    """
    assert _owner_instance(f"{len(owner)}:{owner}{tail}") == owner


@given(st.text(max_size=30))
def test_owner_instance_never_raises_and_is_bounded(value):
    """Any text yields a string that is a prefix of the part after the colon;
    ``None`` yields empty.

    Promised by ``_owner_instance`` returning ``""`` for malformed input.
    """
    result = _owner_instance(value)
    assert isinstance(result, str)
    assert value.partition(":")[2].startswith(result)
    assert _owner_instance(None) == ""


_PATH_CHARS = st.text(
    alphabet=st.sampled_from(["a", "/", " ", "\x00", "\x1f", "\x7f", "\x80", "\xe9"]),
    max_size=12,
)


@given(st.one_of(st.text(max_size=40), _PATH_CHARS))
def test_path_accepts_only_printable_non_blank(text):
    """A dashboard path is accepted exactly when non-blank, free of control
    characters and within 4096 bytes.

    Promised by ``_path`` raising ``invalid_native_custody``.
    """
    ok = (
        len(text.encode()) <= 4096
        and bool(text.strip())
        and not any(ord(c) < 32 or ord(c) == 127 for c in text)
    )
    if ok:
        assert _path(text) == text
    else:
        with pytest.raises(_Unavailable):
            _path(text)


@given(st.dictionaries(st.text(min_size=1, max_size=4), st.integers(), min_size=1))
def test_source_parses_unique_objects_and_refuses_duplicates(obj):
    """An object parses to itself; repeating a key is refused.

    Promised by ``_source`` using ``_unique_pairs``.
    """
    assert _source(json.dumps(obj)) == obj
    key = next(iter(obj))
    dup = json.dumps(obj)[:-1] + ", " + json.dumps(key) + ": 0}"
    with pytest.raises(_Unavailable):
        _source(dup)


@given(
    st.sampled_from(["[]", "1", '"x"', "null", "true", '{"a": NaN}', '{"a": Infinity}'])
)
def test_source_refuses_non_objects_and_non_finite_numbers(raw):
    """Only a JSON object with finite numbers is accepted.

    Promised by ``_source`` (``invalid_native_source``).
    """
    with pytest.raises(_Unavailable):
        _source(raw)


@given(st.lists(entity_ids, max_size=12))
def test_ids_accept_only_sorted_unique_lists(ids):
    """A list is accepted as a tuple only when strictly sorted; any other order
    or a repeat is refused.

    Promised by _ids (value != sorted(set(value)) refusal).
    """
    canonical = sorted(set(ids))
    assert _ids(canonical) == tuple(canonical)
    if ids != canonical:
        with pytest.raises(_Unavailable):
            _ids(ids)


@given(
    st.lists(entity_ids, min_size=1, max_size=5),
    st.sampled_from(["\x85", "\u200b"]),
)
def test_stored_ids_do_not_trim_characters_outside_the_native_set(ids, char):
    """Only the native whitespace set is trimmed; other padding makes the line
    an invalid id and the value unavailable.

    Promised by _stored_ids comment (Kotlin isWhitespace grammar).
    """
    with pytest.raises(_Unavailable):
        _stored_ids("\n".join([char + ids[0], *ids[1:]]))
