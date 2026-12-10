"""Property tests for the signed build feed in ``panel_assistant.build_feed``.

Covers the build label and build request round trip, the feed URL normaliser
(HTTPS-only, idempotent), the feed parser (newest-first unique builds, order
independence, refusal of non-canonical bytes, duplicate codes and extra
fields), the install artifact a build presents, and the protocol binding that
attaches ranges only to exactly matching hashes. Signature verification is
replaced by a pass-through because the private release key is not available;
every other rule runs for real.
"""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from dataclasses import replace
from typing import Any
from unittest.mock import patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from yarl import URL

from custom_components.panel_assistant import build_feed, release
from custom_components.panel_assistant.app_identity import (
    BUILD_FEED_SCHEMAS,
    LAUNCH_COMPONENTS,
    PACKAGE_ID,
)
from custom_components.panel_assistant.build_feed import (
    BuildFeed,
    BuildFeedError,
    FeedBuild,
    bind_build_feed_protocol,
    build_label,
    feed_release_artifact,
    normalize_feed_url,
    parse_build_feed,
    parse_build_request,
)

FEED_URL = URL("https://feed.example/x/maintainer.json")
SIGNER = release._RELEASE_SIGNER_CERTIFICATE_SHA256
MAX_CODE = release._MAX_ANDROID_VERSION_CODE

codes = st.integers(min_value=1, max_value=MAX_CODE)
version_names = st.from_regex(
    r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}(-rc[0-9])?", fullmatch=True
)


@contextmanager
def _signature_accepted():
    with patch.object(build_feed, "_verify_detached_signature", lambda b, s: None):
        yield


def _entry(code: int, name: str = "1.2.3") -> dict[str, Any]:
    sha = hashlib.sha256(str(code).encode()).hexdigest()
    return {
        "apkPath": f"apks/{sha}.apk",
        "apkSha256": sha,
        "apkSize": 1234,
        "commit": "0123456789abcdef0123456789abcdef01234567",
        "databaseCompatibility": "hapaneld-db:v1:ha-paneld.db:11:14",
        "launchComponent": LAUNCH_COMPONENTS[PACKAGE_ID][0],
        "minSdk": 26,
        "packageId": PACKAGE_ID,
        "published": "2026-09-11T10:00:00Z",
        "signerCertificateSha256": SIGNER,
        "supportedAbis": ["arm64-v8a", "armeabi-v7a"],
        "versionCode": code,
        "versionName": name,
    }


def _body(entries: list[dict[str, Any]], **doc: Any) -> bytes:
    document = {
        "builds": entries,
        "channel": "maintainer",
        "schema": BUILD_FEED_SCHEMAS[0],
    }
    document.update(doc)
    return build_feed._canonical(document)


def _fb(code: int, name: str = "1.2.3") -> FeedBuild:
    sha = hashlib.sha256(str(code).encode()).hexdigest()
    return FeedBuild(
        version_code=code,
        version_name=name,
        apk_url=FEED_URL.join(URL(f"apks/{sha}.apk")),
        apk_sha256=sha,
        apk_size=10,
        commit="0" * 40,
        database_compatibility="hapaneld-db:v1:ha-paneld.db:1:2",
        min_sdk=26,
        published="2026-09-11T10:00:00Z",
        package_id=PACKAGE_ID,
        launch_component=LAUNCH_COMPONENTS[PACKAGE_ID][0],
    )


@given(name=version_names, code=codes)
def test_label_round_trips_through_build_request(name: str, code: int) -> None:
    """A build label read back as a request names the same build number.

    Promised by parse_build_request ("772" or "0.9.7-rc4 build 772") and
    build_label in build_feed.py.
    """
    assert parse_build_request(build_label(name, code)) == code
    assert parse_build_request(f"  {code}\n") == code


@given(value=st.text(max_size=30))
def test_build_request_is_a_positive_in_range_number_or_none(value: str) -> None:
    """A parsed build request is None or a number in 1..max version code.

    Promised by parse_build_request in build_feed.py (bounded by the Android
    version code limit, no leading zero).
    """
    result = parse_build_request(value)
    assert result is None or 1 <= result <= MAX_CODE


@given(code=st.integers(min_value=MAX_CODE + 1, max_value=9_999_999_999))
def test_build_request_beyond_version_code_limit_is_refused(code: int) -> None:
    """A number over the Android version code limit is not a build request.

    Promised by parse_build_request in build_feed.py.
    """
    assert parse_build_request(str(code)) is None


_host = st.from_regex(r"[a-z][a-z0-9]{0,10}(\.[a-z]{2,5}){1,2}", fullmatch=True)
_path = st.from_regex(r"(/[a-z0-9_-]{1,8}){0,3}/[a-z0-9_-]{1,8}", fullmatch=True)


@given(
    host=_host,
    path=_path,
    defect=st.sampled_from(
        ["none", "http", "ftp", "txt", "bare", "query", "fragment", "user", "password"]
    ),
)
def test_feed_url_accepts_only_plain_https_json(
    host: str, path: str, defect: str
) -> None:
    """Only a plain HTTPS URL to a .json path, with no credentials, query or
    fragment, is accepted, and accepting it again changes nothing.

    Promised by normalize_feed_url in build_feed.py.
    """
    scheme = {"http": "http", "ftp": "ftp"}.get(defect, "https")
    ext = {"txt": ".txt", "bare": ""}.get(defect, ".json")
    userinfo = {"user": "bob@", "password": "bob:pw@"}.get(defect, "")
    query = "?a=1" if defect == "query" else ""
    fragment = "#x" if defect == "fragment" else ""
    text = f"{scheme}://{userinfo}{host}{path}{ext}{query}{fragment}"
    if defect != "none":
        with pytest.raises(BuildFeedError):
            normalize_feed_url(text)
        return
    url = normalize_feed_url(text)
    assert url.scheme == "https" and url.path.endswith(".json")
    assert normalize_feed_url(str(url)) == url


@given(
    value=st.one_of(
        st.none(), st.integers(), st.binary(max_size=8), st.text(max_size=40)
    )
)
def test_feed_url_normaliser_only_raises_its_own_error(value: object) -> None:
    """Any input yields a plain HTTPS URL or BuildFeedError, never another error.

    Promised by normalize_feed_url in build_feed.py ("accept only").
    """
    try:
        url = normalize_feed_url(value)
    except BuildFeedError:
        return
    assert url.scheme == "https"
    assert not url.query_string and not url.fragment and url.user is None


@settings(max_examples=60)
@given(code_set=st.sets(codes, min_size=0, max_size=8), data=st.data())
def test_parse_feed_sorts_newest_first_whatever_the_input_order(
    code_set: set[int], data: st.DataObject
) -> None:
    """A parsed feed holds each build once, newest first, regardless of the
    order the signed document listed them.

    Promised by the BuildFeed docstring ("newest build first") and
    parse_build_feed in build_feed.py.
    """
    order = data.draw(st.permutations(sorted(code_set)))
    body = _body([_entry(code) for code in order])
    with _signature_accepted():
        feed = parse_build_feed(body, b"sig", FEED_URL)
    assert [b.version_code for b in feed.builds] == sorted(code_set, reverse=True)
    assert feed.raw == body
    for build in feed.builds:
        assert build.apk_url == FEED_URL.join(URL(f"apks/{build.apk_sha256}.apk"))
        assert feed.find(build.version_code) is build
    expected_newest = max(code_set, default=None)
    newest = feed.newest()
    assert (newest.version_code if newest else None) == expected_newest


@settings(max_examples=60)
@given(code=codes, other=st.sets(codes, max_size=3))
def test_parse_feed_refuses_duplicate_version_codes(code: int, other: set[int]) -> None:
    """Two builds with one version code make the whole feed unacceptable.

    Promised by parse_build_feed in build_feed.py (duplicate check).
    """
    entries = [_entry(c) for c in other - {code}]
    entries += [_entry(code, "1.0.0"), _entry(code, "2.0.0")]
    with _signature_accepted(), pytest.raises(BuildFeedError):
        parse_build_feed(_body(entries), b"sig", FEED_URL)


@settings(max_examples=60)
@given(
    code=codes,
    extra=st.sampled_from(["x", "builds2", "Channel"]),
    spaced=st.booleans(),
)
def test_parse_feed_refuses_non_canonical_or_extra_field_bytes(
    code: int, extra: str, spaced: bool
) -> None:
    """Bytes that are not the exact canonical encoding, or that carry an extra
    top-level or per-build field, are refused.

    Promised by parse_build_feed in build_feed.py ("closed canonical shape").
    """
    entries = [_entry(code)]
    good = _body(entries)
    with _signature_accepted():
        assert len(parse_build_feed(good, b"s", FEED_URL).builds) == 1
        if spaced:
            loose = json.dumps(json.loads(good), indent=1, sort_keys=True).encode()
            with pytest.raises(BuildFeedError):
                parse_build_feed(loose, b"s", FEED_URL)
        with pytest.raises(BuildFeedError):
            parse_build_feed(_body(entries, **{extra: 1}), b"s", FEED_URL)
        with pytest.raises(BuildFeedError):
            parse_build_feed(_body([{**entries[0], extra: 1}]), b"s", FEED_URL)


@settings(max_examples=40)
@given(code=codes, body=st.binary(max_size=40))
def test_parse_feed_refuses_unsigned_bytes(code: int, body: bytes) -> None:
    """Without a valid signature nothing parses, even a well-formed feed.

    Promised by the module docstring (trust comes from the signature) and
    parse_build_feed in build_feed.py.
    """
    for payload in (_body([_entry(code)]), body):
        with pytest.raises(BuildFeedError):
            parse_build_feed(payload, b"not a signature", FEED_URL)


@given(
    code=codes,
    name=version_names,
    protocol=st.none() | st.tuples(st.integers(0, 9), st.integers(0, 9)),
)
def test_release_artifact_carries_the_build_identity(
    code: int, name: str, protocol: tuple[int, int] | None
) -> None:
    """The artifact for a feed build uses the build's own tag, hash, name and
    version, and its descriptor repeats those facts.

    Promised by feed_release_artifact in build_feed.py.
    """
    build = _fb(code, name)
    if protocol:
        build = FeedBuild(
            **{
                **{s: getattr(build, s) for s in build.__slots__},
                "protocol_min": protocol[0],
                "protocol_max": protocol[1],
            }
        )
    artifact = feed_release_artifact(build)
    assert artifact.tag == release.feed_build_tag(code)
    assert artifact.version == name
    assert artifact.sha256 == build.apk_sha256 == artifact.descriptor.apk_sha256
    assert artifact.apk_name == f"{build.apk_sha256}.apk"
    assert artifact.apk_url == str(build.apk_url)
    assert artifact.descriptor.release_tag == artifact.tag
    assert artifact.descriptor.version_code == code
    assert (artifact.protocol_min, artifact.protocol_max) == (protocol or (None, None))


@settings(max_examples=60)
@given(
    code_set=st.sets(codes, min_size=0, max_size=6),
    data=st.data(),
)
def test_bind_protocol_attaches_ranges_only_to_matching_hashes(
    code_set: set[int], data: st.DataObject
) -> None:
    """Each build gets exactly the range for its own hash, builds without one
    get None, and the build list, order and feed identity are unchanged.

    Promised by bind_build_feed_protocol in build_feed.py (stale ranges on
    unproven builds are reset to unknown).
    """
    builds = tuple(
        replace(_fb(c), protocol_min=90, protocol_max=91)
        for c in sorted(code_set, reverse=True)
    )
    feed = BuildFeed(channel="maintainer", builds=builds, raw=b"r", signature=b"s")
    covered = (
        data.draw(st.sets(st.sampled_from([b.apk_sha256 for b in builds])))
        if builds
        else set()
    )
    ranges = {sha: (i, i + 5) for i, sha in enumerate(sorted(covered))}
    ranges["f" * 64] = (7, 8)
    with patch.object(build_feed, "parse_protocol_metadata", lambda b, s: ranges):
        bound = bind_build_feed_protocol(feed, b"b", b"s")
    assert (bound.channel, bound.raw, bound.signature) == ("maintainer", b"r", b"s")
    assert [b.version_code for b in bound.builds] == [b.version_code for b in builds]
    for old, new in zip(builds, bound.builds, strict=True):
        expected = ranges.get(old.apk_sha256, (None, None))
        assert (new.protocol_min, new.protocol_max) == expected
        assert new.apk_sha256 == old.apk_sha256 and new.apk_url == old.apk_url
