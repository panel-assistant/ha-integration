"""Property tests for the install artifact custody rules.

Covers the pure and filesystem-only surface of
``custom_components/panel_assistant/install_artifacts.py``: job id validation,
the signed-descriptor contract check, response header validation, and
reconciliation of the private custody directory (run against a real temporary
directory).
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from types import SimpleNamespace

from hypothesis import example, given, settings
from hypothesis import strategies as st
from multidict import CIMultiDict
from yarl import URL

from custom_components.panel_assistant import install_artifacts as ia
from custom_components.panel_assistant.build_feed import feed_release_artifact
from custom_components.panel_assistant.install_artifacts import (
    ArtifactCustodyError,
    ArtifactErrorCode,
)
from tests.test_build_feed import _download_build

_HEX = "0123456789abcdef"
_job_ids = st.text(alphabet=_HEX, min_size=32, max_size=32)
_sha256 = st.text(alphabet=_HEX, min_size=64, max_size=64)
_MAX_APK = 64 * 1024 * 1024
_MAX_GECKO = 256 * 1024 * 1024
_SHA = "a" * 64
_CASES = st.sampled_from(["identity", "IDENTITY", " Identity "])
_STRAYS = st.sampled_from(
    ["notes.txt", "A" * 32 + ".apk", "x.apk", "a" * 32 + ".apk.part.part", ".hidden"]
)


def _code(call, *args, **kwargs) -> ArtifactErrorCode | None:
    try:
        call(*args, **kwargs)
    except ArtifactCustodyError as err:
        return err.code
    return None


@given(
    st.one_of(
        _job_ids,
        st.text(max_size=40),
        st.text(alphabet=_HEX + "ABCDEFG\n -", min_size=30, max_size=34),
        st.integers(),
        st.none(),
        st.binary(max_size=40),
    )
)
def test_job_id_accepted_only_when_exactly_32_lowercase_hex(value) -> None:
    """A job id is valid iff it is a str of exactly 32 lowercase hex digits.

    Promised by ``_validate_job_id`` and ``_JOB_ID_PATTERN``; a valid id comes
    back unchanged, anything else raises JOB_ID_INVALID.
    """
    valid = (
        isinstance(value, str) and len(value) == 32 and all(ch in _HEX for ch in value)
    )
    if valid:
        assert ia._validate_job_id(value) == value
    else:
        assert _code(ia._validate_job_id, value) is ArtifactErrorCode.JOB_ID_INVALID


def _artifact(
    *,
    size,
    sha,
    name="app.apk",
    d_name=None,
    d_sha=None,
    url="https://github.com/x/y/a.apk",
):
    descriptor = SimpleNamespace(
        renderer="webview",
        apk_size=size,
        apk_sha256=sha if d_sha is None else d_sha,
        apk_name=name if d_name is None else d_name,
    )
    return SimpleNamespace(
        descriptor=descriptor, apk_name=name, sha256=sha, apk_url=url
    )


@given(size=st.integers(1, _MAX_GECKO + 1))
@example(size=_MAX_APK)
@example(size=_MAX_APK + 1)
@example(size=_MAX_GECKO)
@example(size=_MAX_GECKO + 1)
def test_renderer_specific_apk_limits(size: int) -> None:
    """Only single-ABI GeckoView builds may cross the normal APK ceiling."""
    for renderer, abi, limit in (
        ("webview", None, _MAX_APK),
        ("gecko", "arm64-v8a", _MAX_GECKO),
        ("gecko", "armeabi-v7a", _MAX_GECKO),
    ):
        build = _download_build(
            renderer=renderer,
            abi=abi,
            apk_size=size,
            apk_url=URL("https://github.com/x/y/a.apk"),
        )
        artifact = feed_release_artifact(build)
        if size <= limit:
            assert ia._validate_contract(artifact)[:2] == (size, build.apk_sha256)
        else:
            assert (
                _code(ia._validate_contract, artifact)
                is ArtifactErrorCode.CONTRACT_INVALID
            )


@given(size=st.integers(1, _MAX_APK), sha=_sha256)
def test_consistent_descriptor_yields_its_size_sha_and_url(size, sha) -> None:
    """A descriptor that agrees with its artifact is returned as (size, sha, URL).

    Promised by ``_validate_contract``.
    """
    got_size, got_sha, url = ia._validate_contract(_artifact(size=size, sha=sha))
    assert (got_size, got_sha) == (size, sha)
    assert str(url) == "https://github.com/x/y/a.apk"


@given(
    size=st.one_of(
        st.integers(max_value=0),
        st.integers(min_value=_MAX_APK + 1),
        st.booleans(),
        st.floats(allow_nan=False),
        st.none(),
    ),
    sha=_sha256,
)
def test_descriptor_size_outside_bounds_or_not_int_is_rejected(size, sha) -> None:
    """The WebView APK size must be a real int in 1..64 MiB (bool is not accepted).

    Promised by ``_validate_contract`` and the ``_MAX_APK_BYTES`` bound.
    """
    assert (
        _code(ia._validate_contract, _artifact(size=size, sha=sha))
        is ArtifactErrorCode.CONTRACT_INVALID
    )


@given(
    size=st.integers(1, _MAX_APK),
    sha=_sha256,
    other=_sha256,
    other_name=st.text(min_size=1, max_size=10),
)
def test_descriptor_disagreeing_with_artifact_is_rejected(
    size, sha, other, other_name
) -> None:
    """Descriptor hash or name differing from the artifact's is refused.

    Promised by ``_validate_contract`` (descriptor must describe the same APK).
    """
    if other != sha:
        assert (
            _code(ia._validate_contract, _artifact(size=size, sha=sha, d_sha=other))
            is ArtifactErrorCode.CONTRACT_INVALID
        )
    if other_name != "app.apk":
        assert (
            _code(
                ia._validate_contract,
                _artifact(size=size, sha=sha, d_name=other_name),
            )
            is ArtifactErrorCode.CONTRACT_INVALID
        )


@given(
    size=st.integers(1, _MAX_APK),
    sha=st.text(max_size=70).filter(lambda s: re.fullmatch(r"[0-9a-f]{64}", s) is None),
)
def test_malformed_sha256_is_rejected(size, sha) -> None:
    """A digest that is not 64 lowercase hex digits is refused.

    Promised by ``_validate_contract`` via the release SHA-256 pattern.
    """
    assert (
        _code(ia._validate_contract, _artifact(size=size, sha=sha))
        is ArtifactErrorCode.CONTRACT_INVALID
    )


@given(
    url=st.sampled_from(
        [
            "http://github.com/x/y/a.apk",
            "https://evil.example/a.apk",
            "https://user:pw@github.com/a.apk",
            "https://github.com:8443/a.apk",
            "https://github.com/a.apk#frag",
            "",
        ]
    )
)
def test_untrusted_download_url_is_rejected(url) -> None:
    """Only trusted https download URLs pass the contract.

    Promised by ``_trusted_download_url`` (plain http, foreign hosts, credentials,
    odd ports and fragments are all refused).
    """
    assert (
        _code(ia._validate_contract, _artifact(size=10, sha=_SHA, url=url))
        is ArtifactErrorCode.CONTRACT_INVALID
    )


def test_missing_descriptor_is_reported_as_required() -> None:
    """An artifact with no signed descriptor raises DESCRIPTOR_REQUIRED.

    Promised by ``_validate_contract``.
    """
    art = SimpleNamespace(descriptor=None, apk_name="a", sha256=_SHA, apk_url="x")
    assert _code(ia._validate_contract, art) is ArtifactErrorCode.DESCRIPTOR_REQUIRED


def _response(headers, content_length):
    return SimpleNamespace(headers=CIMultiDict(headers), content_length=content_length)


@given(size=st.integers(1, _MAX_APK), delta=st.integers(-5, 5))
def test_declared_length_must_equal_expected_size(size, delta) -> None:
    """A consistent Content-Length equal to the expected size passes; any other
    value is SIZE_MISMATCH.

    Promised by ``_validate_response_headers``.
    """
    declared = size + delta
    if declared < 0:
        return
    response = _response([("Content-Length", str(declared))], declared)
    code = _code(ia._validate_response_headers, response, size)
    assert code is (None if delta == 0 else ArtifactErrorCode.SIZE_MISMATCH)


@given(
    size=st.integers(1, _MAX_APK),
    extra=st.sampled_from(
        [
            [("Content-Range", "bytes 0-1/2")],
            [("Content-Encoding", "gzip")],
            [("Content-Encoding", "identity"), ("Content-Encoding", "identity")],
            "dup-length",
        ]
    ),
)
def test_ranged_encoded_or_duplicated_responses_are_refused(size, extra) -> None:
    """Partial content, content encoding and repeated length headers are refused.

    Promised by ``_validate_response_headers`` and ``_declared_length``.
    """
    if extra == "dup-length":
        extra = [("Content-Length", str(size))] * 2
    response = _response(extra, size)
    assert (
        _code(ia._validate_response_headers, response, size)
        is ArtifactErrorCode.RESPONSE_INVALID
    )


@given(
    size=st.integers(1, _MAX_APK),
    case=_CASES,
)
def test_identity_encoding_is_accepted_case_insensitively(size, case) -> None:
    """Content-Encoding: identity in any case passes when the size agrees.

    Promised by ``_validate_response_headers``.
    """
    response = _response([("Content-Encoding", case)], size)
    assert _code(ia._validate_response_headers, response, size) is None


@given(
    declared=st.integers(0, 10**9),
    parsed_delta=st.integers(1, 10),
)
def test_raw_and_parsed_content_length_must_agree(declared, parsed_delta) -> None:
    """A raw Content-Length that differs from the parsed one is RESPONSE_INVALID.

    Promised by ``_declared_length``.
    """
    response = _response([("Content-Length", str(declared))], declared + parsed_delta)
    assert _code(ia._declared_length, response) is ArtifactErrorCode.RESPONSE_INVALID


@given(bad=st.sampled_from(["-1", "1.5", "+3", "0x10", " 3", "", "1e3", "٣"]))
def test_non_decimal_content_length_is_refused(bad) -> None:
    """Content-Length must be plain ASCII digits.

    Promised by ``_declared_length``.
    """
    response = _response([("Content-Length", bad)], None)
    assert _code(ia._declared_length, response) is ArtifactErrorCode.RESPONSE_INVALID


# ---- reconciliation against a real temporary directory ----------------------


def _make_dir(root: str) -> str:
    directory = os.path.join(root, "custody")
    os.mkdir(directory, 0o700)
    os.chmod(directory, 0o700)
    return directory


def _touch(directory: str, name: str, size: int = 3) -> None:
    path = os.path.join(directory, name)
    with open(path, "wb") as handle:
        handle.write(b"x" * size)
    os.chmod(path, 0o600)


@settings(max_examples=40)
@given(
    ids=st.lists(_job_ids, min_size=0, max_size=5, unique=True),
    data=st.data(),
)
def test_reconcile_keeps_exactly_the_retained_jobs(ids, data) -> None:
    """Reconciliation removes ready and partial files of unretained jobs and
    leaves every retained job's files untouched.

    Promised by ``_reconcile_install_artifacts``: "Remove only validated
    artifacts not retained by durable executor state".
    """
    retained = frozenset(i for i in ids if data.draw(st.booleans()))
    with tempfile.TemporaryDirectory() as root:
        directory = _make_dir(root)
        names = set()
        for job in ids:
            for suffix in data.draw(
                st.sampled_from([(".apk",), (".apk.part",), (".apk", ".apk.part")])
            ):
                names.add(job + suffix)
                _touch(directory, job + suffix)
        ia._reconcile_install_artifacts(directory, retained)
        expected = {n for n in names if n.split(".")[0] in retained}
        assert set(os.listdir(directory)) == expected


@settings(max_examples=40)
@given(
    ids=st.lists(_job_ids, min_size=1, max_size=4, unique=True),
    stray=st.sampled_from(
        [
            "notes.txt",
            "A" * 32 + ".apk",
            "x.apk",
            ("a" * 32) + ".apk.part.part",
            ".hidden",
        ]
    ),
)
def test_reconcile_refuses_unknown_entries_and_deletes_nothing(ids, stray) -> None:
    """A foreign entry in the custody directory aborts reconciliation with
    PATH_INVALID before any artifact is deleted.

    Promised by ``_scan_custody_entries`` ("Validate every directory entry before
    reconciliation mutates any name").
    """
    with tempfile.TemporaryDirectory() as root:
        directory = _make_dir(root)
        for job in ids:
            _touch(directory, job + ".apk")
        _touch(directory, stray)
        before = set(os.listdir(directory))
        code = _code(ia._reconcile_install_artifacts, directory, frozenset())
        assert code is ArtifactErrorCode.PATH_INVALID
        assert set(os.listdir(directory)) == before


@given(retained=st.frozensets(_job_ids, max_size=3))
def test_reconcile_of_missing_directory_is_a_noop(retained) -> None:
    """A custody directory that does not exist is left uncreated.

    Promised by ``_verify_private_directory(create=False)`` callers.
    """
    with tempfile.TemporaryDirectory() as root:
        directory = os.path.join(root, "absent")
        ia._reconcile_install_artifacts(directory, retained)
        assert not Path(directory).exists()


@settings(max_examples=30)
@given(
    mode=st.sampled_from([0o755, 0o750, 0o770, 0o500, 0o777, 0o711]),
    job=_job_ids,
)
def test_reconcile_refuses_directory_with_wrong_mode(mode, job) -> None:
    """A custody directory that is not exactly mode 0700 is refused and its files
    survive.

    Promised by ``_verify_private_directory`` ("owner-only integration directory").
    """
    with tempfile.TemporaryDirectory() as root:
        directory = _make_dir(root)
        _touch(directory, job + ".apk")
        os.chmod(directory, mode)
        try:
            code = _code(ia._reconcile_install_artifacts, directory, frozenset())
        finally:
            os.chmod(directory, 0o700)
        assert code is ArtifactErrorCode.PATH_INVALID
        assert os.listdir(directory) == [job + ".apk"]


@given(job=_job_ids, ready=st.booleans(), other=_job_ids)
def test_owned_file_removal_touches_only_the_named_job(job, ready, other) -> None:
    """Removing a job's files deletes its partial (and ready file when asked) and
    never another job's files.

    Promised by ``_remove_owned_files`` / ``async_cleanup_install_artifact``
    ("Delete only the partial and ready files belonging to one exact job").
    """
    if other == job:
        return
    with tempfile.TemporaryDirectory() as root:
        directory = _make_dir(root)
        for name in (
            job + ".apk",
            job + ".apk.part",
            other + ".apk",
            other + ".apk.part",
        ):
            _touch(directory, name)
        ia._remove_owned_files(directory, job, ready)
        left = set(os.listdir(directory))
        assert {other + ".apk", other + ".apk.part"} <= left
        assert (job + ".apk.part") not in left
        assert ((job + ".apk") in left) is (not ready)
