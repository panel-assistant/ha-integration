"""Property tests for the release metadata rules.

Covers the pure surface of ``custom_components/panel_assistant/release.py``:
release and feed build tag classification, artifact name and identity binding,
the database range rule, strict JSON object hooks, the trusted download URL
rule, the checksum record parser and the canonical protocol metadata parser
(with the detached signature check stubbed, since no private key is available).
"""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest
from hypothesis import given
from hypothesis import strategies as st
from yarl import URL

from custom_components.panel_assistant import release as rel
from custom_components.panel_assistant.app_identity import (
    LEGACY_PACKAGE_ID,
    PACKAGE_ID,
    PROTOCOL_METADATA_SCHEMAS,
)

_MAXCODE = 2**31 - 1
_HEX = "0123456789abcdef"
_sha = st.text(alphabet=_HEX, min_size=64, max_size=64)
_num = st.integers(min_value=0, max_value=999)
_stable = st.builds(lambda a, b, c: f"v{a}.{b}.{c}", _num, _num, _num)
_rc = st.builds(
    lambda a, b, c, k, n: f"v{a}.{b}.{c}-{k}{n}",
    _num,
    _num,
    _num,
    st.sampled_from(["rc", "preview"]),
    st.integers(min_value=1, max_value=99),
)
_codes = st.integers(min_value=1, max_value=_MAXCODE)
_packages = st.sampled_from([PACKAGE_ID, LEGACY_PACKAGE_ID])


@given(st.one_of(_stable, _rc, st.text(max_size=80), st.integers(), st.none()))
def test_install_tag_is_stable_or_rc_and_never_a_feed_tag(value) -> None:
    """An install tag is a stable or rc tag, and no tag is also a feed build tag.

    Promised by ``is_install_release_tag`` and the comment above
    ``VERSION_CODE_BODY`` that the two identities can never be confused.
    """
    stable = isinstance(value, str) and rel._STABLE_TAG_PATTERN.fullmatch(value)
    expected = bool(stable) or rel.is_rc_release_tag(value)
    assert rel.is_install_release_tag(value) == expected
    if rel.is_install_release_tag(value):
        assert not rel.is_feed_build_tag(value)


@given(st.one_of(_stable, _rc))
def test_canonical_tags_are_accepted(tag) -> None:
    """Canonical stable and rc tags are install tags; rc tags are only rc."""
    assert rel.is_install_release_tag(tag)
    assert rel.is_rc_release_tag(tag) == ("-" in tag)


@given(st.one_of(_stable, _rc), st.sampled_from(["-0", " ", "x", "\n", ".1"]))
def test_noncanonical_tags_are_refused(tag, junk) -> None:
    """Leading zeros, trailing junk and padding never make an install tag.

    Promised by ``is_rc_release_tag`` ("bounded canonical").
    """
    assert not rel.is_install_release_tag(tag + junk)
    assert not rel.is_install_release_tag(junk + tag)
    assert not rel.is_install_release_tag(tag.replace("v", "v0", 1))


@given(_codes)
def test_feed_build_tag_round_trips_to_its_version_code(code) -> None:
    """``feed_build_code(feed_build_tag(n)) == n`` and names the new app.

    Promised by ``feed_build_tag`` ("frozen" suffix) and ``feed_build_code``.
    """
    tag = rel.feed_build_tag(code)
    assert tag == f"build-{code}-successor"
    assert rel.feed_build_code(tag) == code
    assert rel.feed_build_package(tag) == PACKAGE_ID
    assert rel.is_feed_build_tag(tag)
    assert rel.feed_build_package(f"build-{code}") == LEGACY_PACKAGE_ID


@given(st.integers(min_value=_MAXCODE + 1, max_value=10**10 - 1))
def test_feed_build_code_is_bounded(code) -> None:
    """A version code beyond the Android maximum is not a feed build tag.

    Promised by ``feed_build_code`` and ``feed_build_package`` ("bounded").
    """
    for tag in (f"build-{code}", f"build-{code}-successor"):
        assert rel.feed_build_code(tag) is None
        assert rel.feed_build_package(tag) is None


@given(st.one_of(st.text(max_size=30), st.integers(), st.none()))
def test_feed_build_helpers_agree(value) -> None:
    """Code, package and tag predicates accept exactly the same values."""
    code = rel.feed_build_code(value)
    assert rel.is_feed_build_tag(value) == (code is not None)
    assert (rel.feed_build_package(value) is not None) == (code is not None)
    if code is not None:
        assert 1 <= code <= _MAXCODE


@given(st.one_of(_stable, _rc), _packages)
def test_release_asset_names_bind_to_their_release(tag, package) -> None:
    """Every published APK name for a tag and identity binds to that release.

    Promised by ``artifact_identity_matches``, which accepts the names
    ``release_apk_names`` lists, and refuses any other name or version.
    """
    names = rel.release_apk_names(tag, package)
    assert names[-1] == rel.release_apk_name(tag, package)
    version = tag.removeprefix("v")
    for name in names:
        assert rel.artifact_identity_matches(tag, version, 1, name, "0" * 64, package)
        assert not rel.artifact_identity_matches(
            tag, version + "x", 1, name, "0" * 64, package
        )
        assert not rel.artifact_identity_matches(
            tag, version, 1, name + "x", "0" * 64, package
        )
    assert (len(names) == 2) == (package == PACKAGE_ID)
    assert not rel.artifact_identity_matches(tag, version, 1, names[0], "0" * 64, "x")


@given(_codes, _sha, st.sampled_from(["1.0.0", "1.1.0-dev+7", "a"]))
def test_feed_build_identity_binds_code_hash_and_package(code, sha, version) -> None:
    """A feed build binds its code, content-addressed name and own package.

    Promised by ``artifact_identity_matches`` ("version code and its
    content-addressed file name").
    """
    tag = rel.feed_build_tag(code)
    assert rel.artifact_identity_matches(
        tag, version, code, f"{sha}.apk", sha, PACKAGE_ID
    )
    assert not rel.artifact_identity_matches(
        tag, version, code, f"{sha}.apk", sha, LEGACY_PACKAGE_ID
    )
    other = code + 1 if code < _MAXCODE else code - 1
    assert not rel.artifact_identity_matches(
        tag, version, other, f"{sha}.apk", sha, PACKAGE_ID
    )
    assert (
        not rel.artifact_identity_matches(
            tag, version, code, f"{'0' * 64}.apk", sha, PACKAGE_ID
        )
        or sha == "0" * 64
    )


@given(
    st.integers(min_value=1, max_value=_MAXCODE),
    st.integers(min_value=1, max_value=_MAXCODE),
)
def test_database_range_valid_iff_ordered_in_bounds(low, high) -> None:
    """A database range is valid exactly when 1 <= low <= high <= int max.

    Promised by ``database_range_valid`` ("the one database compatibility range
    rule") and the descriptor pattern.
    """
    text = f"hapaneld-db:v1:ha-paneld.db:{low}:{high}"
    assert rel.database_range_valid(text) == (low <= high)
    assert not rel.database_range_valid(text + "\n")
    assert not rel.database_range_valid(f"hapaneld-db:v1:ha-paneld.db:0:{high}")
    assert not rel.database_range_valid(
        f"hapaneld-db:v1:ha-paneld.db:{low}:{_MAXCODE + 1}"
    )


_json_keys = st.text(alphabet="abcde", min_size=1, max_size=3)


@given(st.lists(st.tuples(_json_keys, st.integers()), max_size=8))
def test_unique_json_object_rejects_exactly_duplicates(pairs) -> None:
    """The object hook raises on a duplicate key and otherwise builds the dict.

    Promised by the ``unique_json_object`` docstring.
    """

    class Dup(Exception):
        pass

    hook = rel.unique_json_object(Dup)
    keys = [k for k, _ in pairs]
    if len(set(keys)) != len(keys):
        with pytest.raises(Dup):
            hook(pairs)
    else:
        assert hook(pairs) == dict(pairs)


@given(st.sampled_from(["NaN", "Infinity", "-Infinity"]), st.integers())
def test_strict_json_hooks_reject_constants_and_duplicates(constant, number) -> None:
    """Strict hooks refuse NaN/inf and duplicate keys through ``json.loads``.

    Promised by the ``strict_json_hooks`` docstring.
    """

    class Bad(Exception):
        pass

    hooks = rel.strict_json_hooks(Bad)
    with pytest.raises(Bad):
        json.loads(f"[{constant}]", **hooks)
    with pytest.raises(Bad):
        json.loads(f'{{"a": {number}, "a": 1}}', **hooks)
    assert json.loads(f'{{"a": {number}}}', **hooks) == {"a": number}


_hosts = st.sampled_from(
    ["github.com", "release-assets.githubusercontent.com", "feed.example", "evil.test"]
)


@given(
    st.sampled_from(["https", "http"]),
    _hosts,
    st.sampled_from([None, 443, 8443, 80]),
    st.sampled_from(["", "u", "u:p"]),
    st.sampled_from(
        ["/x", "/apks/" + "a" * 64 + ".apk", "/f/apks/" + "b" * 64 + ".apk"]
    ),
    st.sampled_from(["", "frag"]),
)
def test_trusted_download_url_conditions(
    scheme, host, port, userinfo, path, frag
) -> None:
    """A URL is trusted only as https on port 443, no credentials, no fragment.

    The host must be a GitHub download host, or a listed feed host with a
    content-addressed ``apks/<sha256>.apk`` path. Promised by
    ``is_trusted_download_url``.
    """
    auth = (userinfo + "@") if userinfo else ""
    netloc = f"{auth}{host}" + (f":{port}" if port else "")
    url = URL(f"{scheme}://{netloc}{path}" + (f"#{frag}" if frag else ""))
    github = host in ("github.com", "release-assets.githubusercontent.com")
    feed_ok = host == "feed.example" and "/apks/" in path
    expected = (
        scheme == "https"
        and not userinfo
        and (github or feed_ok)
        and port in (None, 443)
        and not frag
    )
    assert rel.is_trusted_download_url(url, ("feed.example",)) == expected
    if host == "feed.example":
        assert not rel.is_trusted_download_url(url)


@given(_sha, st.text(alphabet="abcdefgh.-_0123456789", min_size=1, max_size=40))
def test_checksum_record_round_trip_and_strictness(sha, name) -> None:
    """A canonical ``<sha>  <name>\\n`` record yields the hash; variants refuse.

    Promised by the ``_parse_checksum_record`` docstring ("canonical lowercase
    GNU sha256sum record for the exact APK").
    """
    record = f"{sha}  {name}\n".encode()
    assert rel._parse_checksum_record(record, name) == sha
    for bad in (
        record[:-1],
        record + b"\n",
        f"{sha.upper()}  {name}\n".encode(),
        f"{sha} {name}\n".encode(),
    ):
        if bad != record and not (
            bad == f"{sha.upper()}  {name}\n".encode() and sha.upper() == sha
        ):
            with pytest.raises(rel.ReleaseResolutionError):
                rel._parse_checksum_record(bad, name)
    with pytest.raises(rel.ReleaseResolutionError):
        rel._parse_checksum_record(record, name + "x")


def _canonical(document) -> bytes:
    return (
        json.dumps(document, ensure_ascii=True, separators=(",", ":"), sort_keys=True)
        + "\n"
    ).encode("ascii")


@st.composite
def _ranges(draw):
    shas = draw(st.lists(_sha, unique=True, max_size=6))
    out = {}
    for sha in sorted(shas):
        low = draw(st.integers(min_value=1, max_value=_MAXCODE))
        high = draw(st.integers(min_value=low, max_value=_MAXCODE))
        out[sha] = (low, high)
    return out


def _document(ranges, schema=PROTOCOL_METADATA_SCHEMAS[0]):
    return {
        "schema": schema,
        "artifacts": [
            {"apkSha256": s, "protocolMin": lo, "protocolMax": hi}
            for s, (lo, hi) in ranges.items()
        ],
    }


def _parse(body: bytes):
    with patch.object(rel, "_verify_detached_signature", lambda *_: None):
        return rel.parse_protocol_metadata(body, b"")


@given(_ranges())
def test_protocol_metadata_round_trips(ranges) -> None:
    """Canonical protocol metadata parses back to exactly its ranges.

    Promised by ``parse_protocol_metadata`` ("closed canonical list of exact
    APK protocol ranges").
    """
    assert _parse(_canonical(_document(ranges))) == ranges


@given(_ranges().filter(lambda r: len(r) >= 2), st.integers(min_value=1, max_value=50))
def test_protocol_metadata_refuses_noncanonical_forms(ranges, extra) -> None:
    """Reordered entries, a second newline, reversed ranges or duplicates refuse.

    Promised by ``parse_protocol_metadata`` (sorted unique hashes, canonical
    bytes, ``protocolMin <= protocolMax``).
    """
    doc = _document(ranges)
    good = _canonical(doc)
    bad_docs = [dict(doc, artifacts=list(reversed(doc["artifacts"])))]
    first = dict(doc["artifacts"][0])
    first["protocolMax"] = first["protocolMin"] - 1 if first["protocolMin"] > 1 else 0
    bad_docs.append(dict(doc, artifacts=[first, *doc["artifacts"][1:]]))
    bad_docs.append(dict(doc, artifacts=[doc["artifacts"][0]] * 2))
    bad_docs.append(dict(doc, extra=extra))
    bad_docs.append(dict(doc, schema="nope"))
    for bad in [*(_canonical(d) for d in bad_docs), good + b"\n", good[:-1]]:
        with pytest.raises(rel.ReleaseResolutionError):
            _parse(bad)


@given(_ranges())
def test_bind_release_protocol_requires_the_exact_hash(ranges) -> None:
    """An artifact binds the signed range of its own checksum, or is refused.

    Promised by the ``_bind_release_protocol`` docstring.
    """
    for sha, (lo, hi) in ranges.items():
        art = rel.ReleaseArtifact("v1.0.0", "1.0.0", "a.apk", "https://x", sha)
        bound = rel._bind_release_protocol(art, ranges)
        assert (bound.protocol_min, bound.protocol_max) == (lo, hi)
        assert bound.sha256 == sha
    other = rel.ReleaseArtifact(
        "v1.0.0",
        "1.0.0",
        "a.apk",
        "https://x",
        "f" * 64 if "f" * 64 not in ranges else "e" * 64,
    )
    if other.sha256 not in ranges:
        with pytest.raises(rel.ReleaseResolutionError):
            rel._bind_release_protocol(other, ranges)
