"""Property tests for the pure helpers in ``panel_assistant.profile_library``.

Covers the profile document check (``_profile``): the key, reference and revision it
derives, and the documents it refuses (aliases, duplicate keys, wrong schema, bad ids,
deep nesting, oversize); the dotted version reader and the "running is newer" rule
that stops implicit following from downgrading a panel; the receipt match; the
activation generation reader; and the prior-intent token check.
"""

from __future__ import annotations

import hashlib
import re

import pytest
import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant.profile_library import (
    MAX_DOCUMENT_BYTES,
    _activation_generation,
    _dotted,
    _matches_receipt,
    _profile,
    _runs_newer,
    _validate_prior_intent,
)

_ids = st.from_regex(r"[a-z0-9](?:[a-z0-9.-]{0,30}[a-z0-9])?", fullmatch=True)
_text = st.text(
    alphabet=st.characters(
        categories=("L", "N"), exclude_characters="\x00", max_codepoint=0x2FF
    ),
    min_size=1,
    max_size=40,
).filter(lambda s: s.strip())
_sources = st.sampled_from(["stock", "custom", "panel"])
_versions = st.lists(st.integers(0, 10**6), min_size=1, max_size=4)
_sha = st.text(alphabet="0123456789abcdef", min_size=64, max_size=64)


def _doc(profile_id: str, version: str, name: str, **extra: object) -> str:
    body = {
        "id": profile_id,
        "schema": 2,
        "version": version,
        "display_name": name,
        **extra,
    }
    return yaml.safe_dump(body, allow_unicode=True, sort_keys=False)


@given(_ids, _text, _text, _sources, st.dictionaries(_text, _text, max_size=3))
def test_profile_derives_key_and_ref_from_exact_bytes(
    profile_id: str, version: str, name: str, source: str, extra: dict[str, str]
) -> None:
    """A valid document keeps its text and is keyed by source, id and SHA-256.

    Promised by ``_profile``: the key is source:id:revision where the revision is the
    digest of the exact UTF-8 bytes, and the stored YAML is the supplied text.
    """
    extra = {k: v for k, v in extra.items() if k not in {"id", "schema", "version"}}
    extra.pop("display_name", None)
    document = _doc(profile_id, version, name, **extra)
    result = _profile(document, source)
    revision = hashlib.sha256(document.encode("utf-8")).hexdigest()
    assert result["ref"] == {"id": profile_id, "revision": revision}
    assert result["key"] == f"{source}:{profile_id}:{revision}"
    assert result["yaml"] == document
    assert result["source"] == source
    assert result["display_name"] == name
    assert result["content_version"] == version


@given(_ids, _text, _text, _text)
def test_profile_revision_changes_with_any_byte(
    profile_id: str, version: str, name: str, other: str
) -> None:
    """Documents that differ in text never share a revision (exact bytes are kept)."""
    first = _doc(profile_id, version, name)
    second = _doc(profile_id, version, name, note=other)
    assert _profile(first, "custom")["ref"] != _profile(second, "custom")["ref"]


@given(_ids, _text, _text, st.integers().filter(lambda n: n != 2))
def test_profile_refuses_other_schema(
    profile_id: str, version: str, name: str, schema: int
) -> None:
    """Only schema 2 is accepted ('This library accepts schema 2 profiles')."""
    document = _doc(profile_id, version, name).replace("schema: 2", f"schema: {schema}")
    with pytest.raises(ValueError):
        _profile(document, "custom")


@given(
    st.text(alphabet="abcdefghij0123456789.-_ABC", min_size=0, max_size=40),
    _text,
    _text,
)
def test_profile_accepts_only_lowercase_dotted_dash_ids(
    profile_id: str, version: str, name: str
) -> None:
    """Ids must be lowercase letters, digits, dots or dashes, edges alphanumeric."""
    document = _doc(profile_id, version, name)
    valid = re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]{0,126}[a-z0-9])?", profile_id)
    if valid:
        assert _profile(document, "custom")["ref"]["id"] == profile_id
    else:
        with pytest.raises(ValueError):
            _profile(document, "custom")


@given(_ids, _text, _text)
def test_profile_refuses_aliases_and_duplicate_keys(
    profile_id: str, version: str, name: str
) -> None:
    """Anchors, aliases and duplicate mapping keys are refused."""
    base = _doc(profile_id, version, name)
    with pytest.raises(ValueError):
        _profile(base + "a: &x 1\nb: *x\n", "custom")
    with pytest.raises(ValueError):
        _profile(base + "display_name: other\n", "custom")
    with pytest.raises(ValueError):
        _profile(base + "a: &x 1\n", "custom")


@given(_ids, st.integers(1, 40))
def test_profile_nesting_limit_is_twenty_collections(
    profile_id: str, levels: int
) -> None:
    """Nesting deeper than 20 collections is refused; up to 20 is accepted."""
    nested = "[" * (levels - 1) + "1" + "]" * (levels - 1)
    document = (
        f"id: '{profile_id}'\nschema: 2\nversion: '1'\ndisplay_name: n\nx: {nested}\n"
    )
    # the top-level mapping is one level, the nested lists add levels - 1 more
    if levels <= 20:
        assert _profile(document, "custom")["ref"]["id"] == profile_id
    else:
        with pytest.raises(ValueError):
            _profile(document, "custom")


@settings(max_examples=12)
@given(_ids, st.sampled_from([MAX_DOCUMENT_BYTES, MAX_DOCUMENT_BYTES + 1]))
def test_profile_size_limit_is_128_kib(profile_id: str, size: int) -> None:
    """A document is at most 128 KiB of UTF-8, and never empty."""
    head = f"id: '{profile_id}'\nschema: 2\nversion: '1'\ndisplay_name: n\n#"
    document = head + "x" * (size - len(head))
    assert len(document.encode()) == size
    if size <= MAX_DOCUMENT_BYTES:
        assert _profile(document, "custom")
    else:
        with pytest.raises(ValueError):
            _profile(document, "custom")
    with pytest.raises(ValueError):
        _profile("", "custom")


@given(_versions)
def test_dotted_reads_plain_numbers(parts: list[int]) -> None:
    """A dotted decimal string reads back as its integer tuple."""
    assert _dotted(".".join(map(str, parts))) == tuple(parts)


@given(st.text(alphabet="0123456789.-a ", max_size=12))
def test_dotted_never_raises_and_refuses_non_numbers(text: str) -> None:
    """Anything that is not plain dotted digits reads as None, without an error."""
    result = _dotted(text)
    if re.fullmatch(r"[0-9]+(\.[0-9]+)*", text):
        assert result is not None
    else:
        assert result is None


@given(st.one_of(st.none(), st.integers(), st.lists(st.integers())))
def test_dotted_refuses_non_strings(value: object) -> None:
    """Non-string versions are not numbers."""
    assert _dotted(value) is None


@given(_versions, _versions)
def test_runs_newer_is_tuple_order(running: list[int], offered: list[int]) -> None:
    """The panel's healthy revision counts as newer exactly when it sorts higher."""
    catalog = {"active": {"content_version": ".".join(map(str, running))}}
    supplied = {"content_version": ".".join(map(str, offered))}
    assert _runs_newer(catalog, supplied) is (tuple(running) > tuple(offered))
    assert (
        _runs_newer(catalog, supplied)
        is not _runs_newer(
            {"active": {"content_version": supplied["content_version"]}},
            {"content_version": catalog["active"]["content_version"]},
        )
        or running == offered
    )


@given(_versions, st.one_of(st.none(), st.text(max_size=6), st.integers()))
def test_runs_newer_never_for_missing_or_odd_inputs(
    running: list[int], odd: object
) -> None:
    """Missing or odd inputs (no copy, no active entry, odd version) are not newer."""
    version = ".".join(map(str, running))
    assert _runs_newer({"active": {"content_version": version}}, None) is False
    assert _runs_newer({}, {"content_version": version}) is False
    assert _runs_newer({"active": None}, {"content_version": version}) is False
    if not (isinstance(odd, str) and re.fullmatch(r"[0-9]+(\.[0-9]+)*", odd)):
        assert (
            _runs_newer(
                {"active": {"content_version": version}}, {"content_version": odd}
            )
            is False
        )
        assert (
            _runs_newer({"active": {"content_version": odd}}, {"content_version": "0"})
            is False
        )


@given(
    st.one_of(st.integers(), st.booleans(), st.none(), st.text(max_size=3)),
    st.one_of(st.none(), st.integers(-5, 10**9), st.booleans(), st.text(max_size=3)),
)
def test_activation_generation_is_nonnegative_int_or_none(
    junk: object, generation: object
) -> None:
    """Only a real non-negative integer generation is returned; booleans never are."""
    result = _activation_generation({"activation": {"generation": generation}})
    if type(generation) is int and generation >= 0:
        assert result == generation
    else:
        assert result is None
    assert _activation_generation({"activation": junk}) is None
    assert _activation_generation({}) is None


_receipt = st.fixed_dictionaries(
    {
        "intent_id": st.text(max_size=5),
        "sequence": st.integers(0, 5),
        "ref": st.sampled_from([{"id": "a"}, {"id": "b"}]),
    },
    optional={"extra": st.integers()},
)


@given(_receipt, st.sampled_from(list("ab")), st.integers())
def test_matches_receipt_compares_the_three_intent_fields(
    receipt: dict, field_choice: str, noise: int
) -> None:
    """A token matches its receipt on intent_id, sequence and ref only; None never."""
    assert _matches_receipt(receipt, None) is False
    token = {**receipt, "extra": noise, "other": noise}
    assert _matches_receipt(receipt, token) is True
    changed = {**token, "sequence": token["sequence"] + 1}
    assert _matches_receipt(receipt, changed) is False
    changed = {**token, "intent_id": token["intent_id"] + field_choice}
    assert _matches_receipt(receipt, changed) is False
    changed = {**token, "ref": {"id": "other"}}
    assert _matches_receipt(receipt, changed) is False


_prior_ref = st.builds(
    lambda i, r: {"id": i, "revision": r}, _ids.filter(lambda s: ".." not in s), _sha
)


@given(
    st.text(alphabet="0123456789abcdef", min_size=64, max_size=64),
    _prior_ref,
    st.integers(1, 50),
    st.data(),
)
def test_prior_intent_sequence_must_be_within_range(
    intent_id: str, ref: dict, sequence: int, data: st.DataObject
) -> None:
    """A prior intent is valid exactly when its sequence is in 1..current sequence."""
    token_sequence = data.draw(st.integers(-2, 60))
    token = {"intent_id": intent_id, "sequence": token_sequence, "ref": ref}
    if 1 <= token_sequence <= sequence:
        _validate_prior_intent(token, sequence)
    else:
        with pytest.raises(ValueError):
            _validate_prior_intent(token, sequence)


@given(
    st.text(alphabet="0123456789abcdef", min_size=64, max_size=64),
    _prior_ref,
    st.one_of(st.integers(max_value=-1), st.booleans(), st.text(max_size=2)),
)
def test_prior_intent_refuses_bad_activation_generation(
    intent_id: str, ref: dict, generation: object
) -> None:
    """A present activation_generation must be a non-negative integer (not a bool)."""
    token = {"intent_id": intent_id, "sequence": 1, "ref": ref}
    _validate_prior_intent({**token, "activation_generation": 0}, 1)
    with pytest.raises(ValueError):
        _validate_prior_intent({**token, "activation_generation": generation}, 1)


@given(st.sampled_from([127, 128, 129, 130]), st.sampled_from(["a", "7"]))
def test_profile_id_length_limit_is_128(length: int, char: str) -> None:
    """Profile ids are at most 128 characters (the id pattern in ``_profile``)."""
    profile_id = char * length
    document = _doc(profile_id, "1", "name")
    if length <= 128:
        assert _profile(document, "custom")["ref"]["id"] == profile_id
    else:
        with pytest.raises(ValueError):
            _profile(document, "custom")


@given(_ids, st.sampled_from(["version", "display_name"]), st.integers(0, 3))
def test_profile_refuses_blank_or_overlong_text_fields(
    profile_id: str, field: str, spaces: int
) -> None:
    """version and display_name must be non-blank strings of at most 256 characters."""
    for bad in (" " * spaces, "x" * 257):
        document = _doc(
            profile_id,
            bad if field == "version" else "1",
            bad if field == "display_name" else "n",
        )
        with pytest.raises(ValueError):
            _profile(document, "custom")
    ok = "x" * 256
    document = _doc(
        profile_id,
        ok if field == "version" else "1",
        ok if field == "display_name" else "n",
    )
    assert _profile(document, "custom")["ref"]["id"] == profile_id
