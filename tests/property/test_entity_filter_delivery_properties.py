"""Property tests for the pure helpers in ``entity_filter_delivery``.

Covers ``_apply_payload`` (normalising, hashing, validating and splitting an
entity-filter apply into inline arguments or an out-of-band blob) and
``_apply_result`` (mapping a panel's command outcome to a delivery result).
"""

from __future__ import annotations

import json
import re
from unittest.mock import patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import entity_filter_delivery as delivery
from custom_components.panel_assistant.entity_filter_delivery import (
    _apply_payload,
    _apply_result,
)
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.transport_protocol import OUTCOME_APPLIED
from custom_components.panel_assistant.transport_sessions import CommandOutcome

_part = st.text(alphabet="abcdefghij0123456789", min_size=1, max_size=5)
entity_id = st.builds(lambda d, o: f"{d}.{o}", _part, _part)
padding = st.text(alphabet=" \t\n", max_size=2)
raw_id = st.builds(lambda a, e, b: a + e + b, padding, entity_id, padding)
raw_list = st.lists(st.one_of(raw_id, padding), max_size=15)
target = st.tuples(st.text(max_size=8), st.text(max_size=8), st.text(max_size=8))
token = st.from_regex(r"[A-Za-z0-9_-]{1,128}", fullmatch=True)


@given(raw_list, st.integers(0, 30))
def test_payload_is_order_duplicate_and_whitespace_insensitive(ids, shift):
    """The normalised set, its hash and the arguments ignore order and repeats.

    Promised by ``_apply_payload``: ids are stripped, blanks dropped, deduplicated
    and sorted, and the hash is ``filter_hash`` of that set.
    """
    k = shift % (len(ids) or 1)
    shuffled = [*ids[k:], *reversed(ids), *ids[:k]]
    digest, args, data = _apply_payload(tuple(ids), None)
    assert _apply_payload(tuple(shuffled), None) == (digest, args, data)
    expected = sorted({i.strip() for i in ids if i.strip()})
    assert digest == filter_hash(expected)
    assert args == {"hash": digest, "entity_ids": expected}
    assert data == b""


@given(raw_list, st.sampled_from(["", "   ", "nodot", "Bad.Id", "a b.c"]))
def test_invalid_entity_id_is_refused(ids, bad):
    """A non-entity-id string makes the whole apply raise ``invalid_entity_ids``.

    Promised by ``_apply_payload`` via ``filter_hash`` validation.
    """
    if not bad.strip():
        # Blank entries are dropped, not refused.
        assert _apply_payload((*ids, bad), None)[1]["entity_ids"] == sorted(
            {i.strip() for i in ids if i.strip()}
        )
        return
    with pytest.raises(ValueError, match="invalid_entity_ids"):
        _apply_payload((*ids, bad), None)


@given(raw_list, st.sampled_from([1, None, b"a.b", 2.5]))
def test_non_string_entry_is_refused(ids, bad):
    """Any non-string element raises ``invalid_entity_ids``.

    Promised by the first check in ``_apply_payload``.
    """
    with pytest.raises(ValueError, match="invalid_entity_ids"):
        _apply_payload((*ids, bad), None)


@given(
    raw_list,
    st.one_of(st.none(), target),
    st.one_of(
        st.none(),
        st.text(max_size=140),
        st.text(alphabet="aZ0_-", min_size=120, max_size=135),
    ),
    st.one_of(st.none(), st.tuples(st.booleans(), st.booleans())),
)
def test_optional_arguments_validated_and_carried(ids, first_set, consumption, policy):
    """Optional arguments are either refused with a named reason or carried intact.

    Promised by ``_apply_payload``: consumption needs a first-set target and must
    match ``[A-Za-z0-9_-]{1,128}``; the add policy maps to named flags.
    """
    valid = consumption is None or (
        first_set is not None
        and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", consumption) is not None
    )
    if not valid:
        with pytest.raises(ValueError, match="invalid_consumption"):
            _apply_payload(tuple(ids), first_set, consumption, policy)
        return
    _, args, _ = _apply_payload(tuple(ids), first_set, consumption, policy)
    if consumption is None:
        assert "consumption" not in args
    else:
        assert args["consumption"] == consumption
    if policy is None:
        assert "legacy_add_policy" not in args
    else:
        assert args["legacy_add_policy"] == {
            "auto_static": policy[0],
            "auto_runtime": policy[1],
        }
    if first_set is None:
        assert "first_set_target" not in args
    else:
        assert args["first_set_target"] == {
            "instance": first_set[0],
            "path": first_set[1],
            "custody_hash": first_set[2],
        }


@given(
    raw_list,
    st.one_of(
        st.tuples(st.integers(0, 3)),
        st.tuples(st.booleans()),
        st.tuples(st.integers(0, 1), st.booleans()),
        st.lists(st.booleans(), min_size=2, max_size=2),
        st.tuples(st.booleans(), st.booleans(), st.booleans()),
    ),
)
def test_malformed_add_policy_is_refused(ids, policy):
    """Only a tuple of exactly two real booleans is accepted as the add policy.

    Promised by ``_apply_payload`` (``invalid_add_policy``).
    """
    well_formed = (
        isinstance(policy, tuple)
        and len(policy) == 2
        and all(type(flag) is bool for flag in policy)
    )
    if well_formed:
        _apply_payload(tuple(ids), None, None, policy)
    else:
        with pytest.raises(ValueError, match="invalid_add_policy"):
            _apply_payload(tuple(ids), None, None, policy)


@settings(max_examples=60)
@given(
    st.sets(entity_id, min_size=1, max_size=12),
    st.integers(40, 400),
    st.one_of(st.none(), target),
    st.one_of(st.none(), token),
    st.one_of(st.none(), st.tuples(st.booleans(), st.booleans())),
)
def test_oversize_set_moves_to_blob_and_keeps_metadata(
    ids, limit, first_set, consumption, policy
):
    """Past the inline limit the set travels as a blob; metadata stays inline.

    Promised by ``_apply_payload``: the inline object is only used when its
    encoding fits ``INLINE_BYTES``, otherwise the ids become the blob body.
    """
    if first_set is None:
        consumption = None
    with patch.object(delivery, "INLINE_BYTES", limit):
        digest, args, data = _apply_payload(tuple(ids), first_set, consumption, policy)
    full = {"hash": digest, "entity_ids": sorted(ids)}
    if first_set is not None:
        full["first_set_target"] = {
            "instance": first_set[0],
            "path": first_set[1],
            "custody_hash": first_set[2],
        }
    if consumption is not None and first_set is not None:
        full["consumption"] = consumption
    if policy is not None:
        full["legacy_add_policy"] = {
            "auto_static": policy[0],
            "auto_runtime": policy[1],
        }
    encoded = json.dumps(full, separators=(",", ":")).replace("/", "\\/")
    if data == b"":
        assert args == full
        assert len(encoded.encode()) <= limit
    else:
        assert len(encoded.encode()) > limit
        assert json.loads(data) == sorted(ids)
        assert "entity_ids" not in args and "hash" not in args
        assert args == {
            k: v for k, v in full.items() if k not in {"hash", "entity_ids"}
        }
    assert digest == filter_hash(sorted(ids))


result_values = st.recursive(
    st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=5)),
    lambda inner: st.one_of(
        st.lists(inner, max_size=3),
        st.dictionaries(st.sampled_from(["pending", "x"]), inner, max_size=2),
    ),
    max_leaves=4,
)


@given(
    st.sampled_from([OUTCOME_APPLIED, "failed", "timeout", "rejected"]),
    st.one_of(st.none(), st.just("unknown_command"), st.text(min_size=1, max_size=6)),
    result_values,
    st.one_of(st.none(), st.text(min_size=1, max_size=6)),
)
def test_apply_result_classification(outcome, code, result, digest):
    """Only a clean applied outcome with exactly ``{pending: bool}`` is applied.

    Promised by ``_apply_result``: unknown commands and failures are unavailable
    with their code, anything else malformed is ``invalid_result``.
    """
    got = _apply_result(CommandOutcome(outcome, code, result), digest)
    assert got.filter_hash == digest
    if code == "unknown_command":
        assert (got.status, got.reason) == ("unavailable", "unknown_command")
    elif outcome != OUTCOME_APPLIED:
        assert (got.status, got.reason) == ("unavailable", code or outcome)
    elif (
        isinstance(result, dict)
        and set(result) == {"pending"}
        and type(result["pending"]) is bool
    ):
        assert (got.status, got.reason, got.pending) == (
            "applied",
            None,
            result["pending"],
        )
    else:
        assert (got.status, got.reason) == ("unavailable", "invalid_result")


@given(st.sets(entity_id, min_size=1, max_size=8), st.booleans())
def test_inline_limit_is_inclusive(ids, over):
    """An encoding exactly at INLINE_BYTES stays inline; one byte over splits.

    Promised by _apply_payload: inline only while the encoded object fits.
    """
    slashed = ("inst", "/a/b", "hash")
    _, args, data = _apply_payload(tuple(ids), slashed)
    assert data == b""
    size = len(json.dumps(args, separators=(",", ":")).replace("/", "\/").encode())
    with patch.object(delivery, "INLINE_BYTES", size - 1 if over else size):
        _, split_args, split_data = _apply_payload(tuple(ids), slashed)
    assert (split_data != b"") is over
    assert (split_args == args) is (not over)


@given(
    st.sampled_from([0, 1, 2, "yes", None, 1.0]),
    st.text(min_size=1, max_size=4),
)
def test_applied_requires_a_real_boolean_pending(pending, digest):
    """A non-boolean pending answer is an invalid_result, never applied.

    Promised by _apply_result (strict {pending: bool} result shape).
    """
    got = _apply_result(
        CommandOutcome(OUTCOME_APPLIED, None, {"pending": pending}), digest
    )
    assert (got.status, got.reason) == ("unavailable", "invalid_result")
    for flag in (True, False):
        ok = _apply_result(
            CommandOutcome(OUTCOME_APPLIED, None, {"pending": flag}), digest
        )
        assert (ok.status, ok.pending, ok.filter_hash) == ("applied", flag, digest)
