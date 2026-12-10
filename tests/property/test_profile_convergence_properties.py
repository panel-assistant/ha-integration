"""Property tests for the pure helpers in ``panel_assistant.profile_convergence``.

Covers the receipt validator, the healthy-reference reader, the intent identity
and the rule that only a compatible bundled revision may supply Generic bytes.
"""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.exceptions import HomeAssistantError
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.profile_convergence import (
    MAX_SEQUENCE,
    _healthy_ref,
    _identity,
    _receipt,
    follow_target_supported,
)

STATES = ["pending", "applying", "applied", "rejected", "rolled_back"]
text = st.text(max_size=12)
scalars = st.one_of(
    st.none(), st.booleans(), st.integers(), st.text(max_size=8), st.floats()
)
good_receipts = st.fixed_dictionaries(
    {
        "assignment_id": text,
        "intent_id": text,
        "sequence": st.integers(1, MAX_SEQUENCE),
        "state": st.sampled_from(STATES),
    },
    optional={"extra": scalars},
)
refs = st.fixed_dictionaries(
    {"id": st.sampled_from(["generic", "a"]), "rev": st.sampled_from(["1", "2"])}
)


@given(good_receipts)
def test_receipt_accepts_well_formed_and_returns_it_unchanged(receipt: dict) -> None:
    """A well-formed receipt is returned as is.

    String ids, an in-range int sequence and a known state.

    Promised by ``_receipt`` in profile_convergence.py (its validation clauses).
    """
    assert _receipt(receipt) is receipt


def test_receipt_none_means_no_receipt() -> None:
    """``None`` is passed through as "no receipt" (``_receipt``)."""
    assert _receipt(None) is None


@given(
    good_receipts,
    st.sampled_from(["assignment_id", "intent_id", "sequence", "state"]),
    scalars,
)
def test_receipt_rejects_any_corrupted_field(
    receipt: dict, key: str, junk: Any
) -> None:
    """Replacing a required field with a value of the wrong kind or range is refused.

    Promised by ``_receipt``: the panel's answer must be a valid receipt, else
    it raises HomeAssistantError.
    """
    valid = {
        "assignment_id": isinstance(junk, str),
        "intent_id": isinstance(junk, str),
        "sequence": type(junk) is int and 1 <= junk <= MAX_SEQUENCE,
        "state": junk in STATES,
    }[key]
    broken = {**receipt, key: junk}
    if valid:
        assert _receipt(broken) is broken
    else:
        with pytest.raises(HomeAssistantError):
            _receipt(broken)


@given(
    good_receipts,
    st.one_of(
        st.just(0),
        st.just(-1),
        st.just(MAX_SEQUENCE + 1),
        st.booleans(),
        st.integers(MAX_SEQUENCE + 1, 2**70),
        st.integers(-(2**70), 0),
    ),
)
def test_receipt_sequence_must_be_a_real_int_in_range(receipt: dict, seq: Any) -> None:
    """Sequences outside 1..MAX_SEQUENCE, and booleans, are refused (``_receipt``)."""
    with pytest.raises(HomeAssistantError):
        _receipt({**receipt, "sequence": seq})


@given(
    st.one_of(scalars, st.lists(scalars, max_size=3)).filter(lambda v: v is not None)
)
def test_receipt_rejects_non_mappings(value: Any) -> None:
    """Anything that is neither None nor a dict is refused (``_receipt``)."""
    with pytest.raises(HomeAssistantError):
        _receipt(value)


@given(
    st.text(max_size=5),
    st.text(max_size=5),
    st.integers(),
    st.fixed_dictionaries({"k": scalars}),
)
def test_identity_is_the_assignment_intent_sequence_triple(
    a: str, i: str, s: int, extra: dict
) -> None:
    """Identity is exactly (assignment_id, intent_id, sequence), ignoring other keys.

    Promised by ``_identity``, used to decide whether an intent is still current.
    """
    base = {"assignment_id": a, "intent_id": i, "sequence": s}
    assert _identity(base) == (a, i, s)
    assert _identity({**base, **extra, "ref": {"id": "x"}}) == _identity(base)


@given(refs, st.sampled_from(["active", "idle", "failed", None]), st.booleans())
def test_healthy_ref_only_when_active(ref: dict, state: Any, ref_is_dict: bool) -> None:
    """The active ref is returned only while activation is in state "active".

    Promised by ``_healthy_ref``: a ref counts as applied only when the panel
    reports its activation as healthy.
    """
    data = {
        "status": {
            "activation": {"state": state},
            "active": {"ref": ref if ref_is_dict else "not-a-dict"},
        }
    }
    expected = ref if state == "active" and ref_is_dict else None
    assert _healthy_ref(data) == expected


@given(st.dictionaries(st.text(max_size=5), scalars, max_size=4))
def test_healthy_ref_never_raises_on_malformed_data(data: dict) -> None:
    """Malformed or missing status data yields None, not an error (``_healthy_ref``)."""
    assert _healthy_ref(data) is None
    assert _healthy_ref({"status": data}) is None
    assert _healthy_ref({"status": {"activation": data, "active": data}}) is None


profiles = st.fixed_dictionaries(
    {
        "ref": refs,
        "origin": st.sampled_from(["bundled", "supplied", "user"]),
        "compatible": st.sampled_from([True, False, None, "yes"]),
    }
)


@given(
    st.lists(profiles, max_size=5),
    refs,
    st.sampled_from(["supplied", "assigned", "default", None]),
)
def test_follow_target_supported_matches_the_generic_bytes_rule(
    plist: list, ref: dict, source: Any
) -> None:
    """Only a compatible bundled revision may supply trusted Generic bytes.

    Promised by the ``follow_target_supported`` docstring: a supplied Generic
    target needs a matching compatible bundled profile; everything else passes.
    """
    catalog = {"profiles": plist}
    trusted = any(
        p["ref"] == ref and p["origin"] == "bundled" and p["compatible"] is True
        for p in plist
    )
    needs_check = source == "supplied" and ref["id"] == "generic"
    assert follow_target_supported(catalog, ref, source) == (
        trusted if needs_check else True
    )
