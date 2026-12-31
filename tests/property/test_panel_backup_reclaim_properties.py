"""Properties of the pure parsers in ``panel_backup_reclaim.py``.

Covers ``_artifact`` (validating one artifact entry from a panel's reclaim
inventory reply) and ``_archive_rejected`` (recognising a restore-planning
reply that rejected the archive itself, which permits a newer preview).
"""

from __future__ import annotations

import string

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import panel_backup_reclaim as reclaim
from custom_components.panel_assistant.panel_backup_archive import ReclaimArtifact

_HEX = "0123456789abcdef"
_DIGESTS = st.text(alphabet=_HEX, min_size=64, max_size=64)
_VERSIONS = st.integers(min_value=1, max_value=9_999_999_999)
_SIZES = st.integers(min_value=1, max_value=2**40)
_CODES = st.sampled_from(sorted(reclaim._ARCHIVE_REJECTION_CODES))
_ERRORS = st.sampled_from(sorted(reclaim._ARCHIVE_REJECTION_ERRORS))
_JUNK = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.text(max_size=20),
    st.lists(st.integers(), max_size=3),
)


def _id(version: int, digest: str) -> str:
    return f"superseded-v{version}-{digest}"


@given(_VERSIONS, _DIGESTS, _DIGESTS, _SIZES, st.dictionaries(st.text(), _JUNK))
def test_artifact_accepts_wellformed_entries_exactly(
    version, id_digest, sha, size, extra
):
    """A well-formed entry parses to an artifact carrying the same id, digest, size.

    Promised by ``_artifact`` in ``panel_backup_reclaim.py`` (the inventory
    parser) and ``ReclaimArtifact`` in ``panel_backup.py``; extra keys are
    ignored and the version property reads the version from the id.
    """
    raw = {**extra, "id": _id(version, id_digest), "sha256": sha, "size": size}
    artifact = reclaim._artifact(raw)
    assert artifact == ReclaimArtifact(_id(version, id_digest), sha, size)
    assert artifact.version == version


@given(
    _VERSIONS,
    _DIGESTS,
    _DIGESTS,
    st.integers(max_value=0),
)
def test_artifact_rejects_non_positive_size(version, id_digest, sha, size):
    """A zero or negative size is refused with ReclaimResponseError.

    Promised by ``_artifact`` in ``panel_backup_reclaim.py``.
    """
    raw = {"id": _id(version, id_digest), "sha256": sha, "size": size}
    with pytest.raises(reclaim.ReclaimResponseError):
        reclaim._artifact(raw)


@given(_VERSIONS, _DIGESTS, _DIGESTS, st.sampled_from([True, False, 1.0, "5", None]))
def test_artifact_rejects_non_integer_size(version, id_digest, sha, size):
    """A bool, float, string or missing size is refused, even when it equals 1.

    Promised by ``_artifact`` in ``panel_backup_reclaim.py`` (exact int check).
    """
    raw = {"id": _id(version, id_digest), "sha256": sha, "size": size}
    with pytest.raises(reclaim.ReclaimResponseError):
        reclaim._artifact(raw)


@given(
    _VERSIONS,
    _DIGESTS,
    _DIGESTS,
    _SIZES,
    st.sampled_from(["prefix", "suffix", "zero", "long", "upper"]),
    st.text(
        alphabet=string.ascii_letters + string.digits + "-\n ", min_size=1, max_size=5
    ),
)
def test_artifact_refuses_ids_outside_the_pattern(
    version, id_digest, sha, size, defect, junk
):
    """An id with extra text, a bad version or uppercase is refused.

    Promised by ``_artifact`` in ``panel_backup_reclaim.py``: only
    superseded-v<1-10 digits, no leading zero>-<64 lowercase hex> is read.
    """
    name = _id(version, id_digest)
    bad = {
        "prefix": junk + name,
        "suffix": name + junk,
        "zero": _id(f"0{version}", id_digest),
        "long": _id(f"{version}{10**10}", id_digest),
        "upper": name.upper(),
    }[defect]
    if bad == name or bad.upper() == bad.lower():
        return
    raw = {"id": bad, "sha256": sha, "size": size}
    with pytest.raises(reclaim.ReclaimResponseError):
        reclaim._artifact(raw)


@given(
    _VERSIONS,
    _DIGESTS,
    _SIZES,
    st.one_of(
        st.text(alphabet=_HEX, max_size=63),
        st.text(alphabet=_HEX, min_size=65, max_size=70),
        st.text(alphabet=_HEX + "ABCDEFg", min_size=64, max_size=64).filter(
            lambda value: any(char in "ABCDEFg" for char in value)
        ),
        _JUNK,
    ),
)
def test_artifact_refuses_malformed_digest(version, id_digest, size, sha):
    """A digest that is not exactly 64 lowercase hex characters is refused.

    Promised by ``_artifact`` in ``panel_backup_reclaim.py``.
    """
    raw = {"id": _id(version, id_digest), "sha256": sha, "size": size}
    with pytest.raises(reclaim.ReclaimResponseError):
        reclaim._artifact(raw)


@given(_JUNK)
def test_artifact_refuses_non_mapping_entries(raw):
    """An inventory entry that is not a dict is refused.

    Promised by ``_artifact`` in ``panel_backup_reclaim.py``.
    """
    with pytest.raises(reclaim.ReclaimResponseError):
        reclaim._artifact(raw)


@given(_CODES, st.dictionaries(st.text(max_size=5), _JUNK))
def test_archive_rejected_by_presentation_code(code, extra):
    """A failed reply with a known code and empty params is an archive rejection.

    Promised by ``_archive_rejected`` and the ``_ARCHIVE_REJECTION_CODES``
    comment in ``panel_backup_reclaim.py``.
    """
    result = {
        **extra,
        "ok": False,
        "presentation": {"code": code, "params": {}},
    }
    assert reclaim._archive_rejected(result) is True


@given(_CODES, st.dictionaries(st.text(min_size=1, max_size=5), _JUNK, min_size=1))
def test_archive_rejected_requires_empty_params(code, params):
    """A known code with non-empty params is not treated as an archive rejection.

    Promised by ``_archive_rejected`` in ``panel_backup_reclaim.py``.
    """
    result = {"ok": False, "presentation": {"code": code, "params": params}}
    assert reclaim._archive_rejected(result) is False


@given(_ERRORS)
def test_archive_rejected_by_bare_error_only_without_presentation(error):
    """A known bare error counts only when the reply carries no presentation key.

    Promised by ``_archive_rejected`` and the ``_ARCHIVE_REJECTION_ERRORS``
    comment ("no structured presentation in the reply").
    """
    assert reclaim._archive_rejected({"ok": False, "error": error}) is True
    assert (
        reclaim._archive_rejected({"ok": False, "error": error, "presentation": None})
        is False
    )


@given(
    st.one_of(st.just(True), st.none(), st.integers(), st.text(max_size=5)),
    _CODES,
    _ERRORS,
)
def test_archive_rejected_needs_ok_false(ok, code, error):
    """A reply whose ok is not exactly False is never an archive rejection.

    Promised by ``_archive_rejected`` in ``panel_backup_reclaim.py``.
    """
    assert not reclaim._archive_rejected({"ok": ok, "error": error})
    assert not reclaim._archive_rejected(
        {"ok": ok, "presentation": {"code": code, "params": {}}}
    )


@given(
    st.text(alphabet=string.ascii_lowercase + "-", max_size=30),
    st.text(alphabet=string.ascii_lowercase + " -", max_size=30),
)
def test_archive_rejected_ignores_unknown_codes_and_errors(code, error):
    """Codes and errors outside the documented sets are not archive rejections.

    Promised by ``_archive_rejected``: only the listed diagnostics permit a
    newer preview while the current recovery point stays pinned.
    """
    by_code = {"ok": False, "presentation": {"code": code, "params": {}}}
    by_error = {"ok": False, "error": error}
    assert reclaim._archive_rejected(by_code) == (
        code in reclaim._ARCHIVE_REJECTION_CODES
    )
    assert reclaim._archive_rejected(by_error) == (
        error in reclaim._ARCHIVE_REJECTION_ERRORS
    )
