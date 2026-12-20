"""Tests for the signed build feed and its APK downloads."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from aiohttp import ClientConnectionError
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from multidict import CIMultiDict
from yarl import URL

from custom_components.panel_assistant import build_feed, release
from custom_components.panel_assistant.app_identity import (
    BUILD_FEED_SCHEMAS,
    INSTALL_DESCRIPTOR_SCHEMAS,
    LAUNCH_COMPONENTS,
    LEGACY_LAUNCH_COMPONENT,
    LEGACY_PACKAGE_ID,
    PACKAGE_ID,
)
from custom_components.panel_assistant.build_feed import (
    BuildFeedError,
    FeedBuild,
    async_download_build,
    async_fetch_build_feed,
    build_label,
    feed_release_artifact,
    normalize_feed_url,
    parse_build_feed,
    parse_build_request,
)
from tests.loop_io_guard import LoopIoGuard

from .http_fakes import FakeResponse, FakeSession

_FakeSession = partial(FakeSession, allow_post=False)


FEED_URL = URL("https://feed.example/x/maintainer.json")
SIGNATURE_URL = URL("https://feed.example/x/maintainer.json.sig")
PROTOCOL_URL = URL("https://feed.example/x/maintainer.protocol.json")
PROTOCOL_SIGNATURE_URL = URL("https://feed.example/x/maintainer.protocol.json.sig")
SIGNER = release._RELEASE_SIGNER_CERTIFICATE_SHA256


def _sha(code: int) -> str:
    return hashlib.sha256(str(code).encode()).hexdigest()


def _build_entry(code: int, **replacements: Any) -> dict[str, Any]:
    sha = _sha(code)
    entry: dict[str, Any] = {
        "apkPath": f"apks/{sha}.apk",
        "apkSha256": sha,
        "apkSize": 12_345,
        "commit": "0123456789abcdef0123456789abcdef01234567",
        "databaseCompatibility": "hapaneld-db:v1:ha-paneld.db:11:14",
        "launchComponent": LAUNCH_COMPONENTS[PACKAGE_ID][0],
        "minSdk": 26,
        "packageId": PACKAGE_ID,
        "published": "2026-09-11T10:00:00Z",
        "signerCertificateSha256": SIGNER,
        "supportedAbis": ["arm64-v8a", "armeabi-v7a"],
        "versionCode": code,
        "versionName": "0.9.7-rc4",
    }
    entry.update(replacements)
    return entry


def _feed(builds: list[Any] | None = None, **replacements: Any) -> dict[str, Any]:
    document: dict[str, Any] = {
        "builds": (
            [_build_entry(770), _build_entry(772), _build_entry(771)]
            if builds is None
            else builds
        ),
        "channel": "maintainer",
        # Feeds published so far carry the legacy spelling.
        "schema": "io.github.maxlyth.hapaneld.buildfeed.v1",
    }
    document.update(replacements)
    return document


def _canonical(document: Any) -> bytes:
    return (
        json.dumps(
            document,
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        + "\n"
    ).encode("ascii")


@pytest.fixture(scope="module")
def signing_key() -> rsa.RSAPrivateKey:
    """Create a disposable release key for offline feed proofs."""
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="module")
def other_key() -> rsa.RSAPrivateKey:
    """Create a second disposable key that the integration does not trust."""
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def sign(
    monkeypatch: pytest.MonkeyPatch, signing_key: rsa.RSAPrivateKey
) -> Callable[[bytes], bytes]:
    """Trust the disposable key and return a signer for exact bytes."""
    public_key = signing_key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    monkeypatch.setattr(release, "_RELEASE_PUBLIC_KEY_PEM", public_key)

    def _sign(body: bytes) -> bytes:
        return signing_key.sign(body, padding.PKCS1v15(), hashes.SHA256())

    return _sign


def test_valid_feed_parses_newest_first(sign: Callable[[bytes], bytes]) -> None:
    """A signed canonical feed yields every build, newest first, content-addressed."""
    body = _canonical(_feed())

    feed = parse_build_feed(body, sign(body), FEED_URL)

    assert feed.channel == "maintainer"
    assert [build.version_code for build in feed.builds] == [772, 771, 770]
    newest = feed.newest()
    assert newest is not None
    assert newest.version_code == 772
    assert newest.apk_url == FEED_URL.join(URL(f"apks/{_sha(772)}.apk"))
    assert str(newest.apk_url) == f"https://feed.example/x/apks/{_sha(772)}.apk"
    assert newest.apk_sha256 == _sha(772)
    assert newest.apk_size == 12_345
    assert newest.label == "0.9.7-rc4 build 772"
    assert feed.find(771) is not None
    assert feed.find(773) is None


@pytest.mark.parametrize(
    ("schema", "accepted"),
    [
        ("io.panelassistant.android.buildfeed.v1", True),
        ("io.github.maxlyth.hapaneld.buildfeed.v1", True),
        ("io.panelassistant.android.buildfeed.v2", False),
        ("io.github.maxlyth.hapaneld.buildfeed.v2", False),
    ],
)
def test_feed_schema_is_accepted_under_either_name_and_nothing_else(
    sign: Callable[[bytes], bytes], schema: str, accepted: bool
) -> None:
    """0.9.0 reads the feed under its new name and the one the publisher writes."""
    body = _canonical(_feed(schema=schema))
    if not accepted:
        with pytest.raises(BuildFeedError):
            parse_build_feed(body, sign(body), FEED_URL)
        return
    feed = parse_build_feed(body, sign(body), FEED_URL)
    assert [build.version_code for build in feed.builds] == [772, 771, 770]
    artifact = feed_release_artifact(feed.builds[0])
    assert artifact.descriptor is not None
    # A descriptor this integration builds for a feed entry carries the new name.
    assert artifact.descriptor.schema == INSTALL_DESCRIPTOR_SCHEMAS[0]


@pytest.mark.parametrize("launch", LAUNCH_COMPONENTS[PACKAGE_ID])
def test_a_feed_build_installs_under_the_launcher_it_signs(
    sign: Callable[[bytes], bytes], launch: str
) -> None:
    """The artifact a feed build installs as names the classes that build ships.

    A build whose classes moved package starts and takes HOME by its own
    launcher; one that kept the old classes by its old-class launcher.
    """
    body = _canonical(_feed([_build_entry(772, launchComponent=launch)]))
    feed = parse_build_feed(body, sign(body), FEED_URL)

    artifact = feed_release_artifact(feed.builds[0])

    assert artifact.tag == "build-772-successor"
    assert artifact.descriptor is not None
    assert artifact.descriptor.package_id == PACKAGE_ID
    assert artifact.descriptor.launch_component == launch


def test_signed_feed_skips_the_old_app_build_at_the_same_code(
    sign: Callable[[bytes], bytes],
) -> None:
    """An old-app entry is a build this reader cannot drive; the app's is kept."""
    old_app = _build_entry(
        772,
        packageId=LEGACY_PACKAGE_ID,
        launchComponent=LEGACY_LAUNCH_COMPONENT,
        apkSha256=_sha(773),
        apkPath=f"apks/{_sha(773)}.apk",
    )
    body = _canonical(_feed([old_app, _build_entry(772)]))
    feed = parse_build_feed(body, sign(body), FEED_URL)
    assert [(build.package_id, build.apk_sha256) for build in feed.builds] == [
        (PACKAGE_ID, _sha(772))
    ]
    assert feed.find(772, LEGACY_PACKAGE_ID) is None
    assert feed.find(772, PACKAGE_ID).apk_sha256 == _sha(772)


@pytest.mark.parametrize(
    "identity",
    [
        {"packageId": "io.github.other"},
        {
            "launchComponent": (
                "io.github.maxlyth.hapaneld/io.panelassistant.android.MainActivity"
            )
        },
        {"packageId": LEGACY_PACKAGE_ID, "launchComponent": LEGACY_LAUNCH_COMPONENT},
    ],
)
def test_undrivable_entry_leaves_every_other_build_available(
    sign: Callable[[bytes], bytes], identity: dict[str, str]
) -> None:
    """An authentic unsupported identity cannot hide supported feed builds."""
    body = _canonical(_feed([_build_entry(773, **identity), *_feed()["builds"]]))
    signature = sign(body)

    feed = parse_build_feed(body, signature, FEED_URL)

    assert [build.version_code for build in feed.builds] == [772, 771, 770]
    assert feed.find(773) is None
    assert all(feed.find(code) is not None for code in (770, 771, 772))
    assert feed.raw == body
    assert feed.signature == signature


@pytest.mark.parametrize("fault", ["unsigned", "tampered-refused-entry"])
def test_undrivable_entry_does_not_exempt_any_bytes_from_authentication(
    sign: Callable[[bytes], bytes], fault: str
) -> None:
    """Even bytes belonging to a skipped entry remain covered by the signature."""
    body = _canonical(
        _feed([_build_entry(773, packageId="io.github.other"), _build_entry(772)])
    )
    signature = sign(body)
    if fault == "unsigned":
        signature = b""
    else:
        body = body.replace(b"io.github.other", b"io.github.tampered")

    with pytest.raises(BuildFeedError):
        parse_build_feed(body, signature, FEED_URL)


@pytest.mark.parametrize(
    "invalid", [{"apkSize": 0}, {"packageId": None}, {"launchComponent": []}]
)
def test_undrivable_entry_with_malformed_metadata_still_refuses_feed(
    sign: Callable[[bytes], bytes], invalid: dict[str, Any]
) -> None:
    entry = _build_entry(773, packageId="io.github.other")
    entry.update(invalid)
    body = _canonical(_feed([entry, _build_entry(772)]))
    with pytest.raises(BuildFeedError):
        parse_build_feed(body, sign(body), FEED_URL)


def test_empty_feed_parses_with_no_newest(sign: Callable[[bytes], bytes]) -> None:
    """An empty feed is valid and offers nothing."""
    body = _canonical(_feed(builds=[], channel="beta"))

    feed = parse_build_feed(body, sign(body), FEED_URL)

    assert feed.channel == "beta"
    assert feed.newest() is None


def test_tampered_byte_breaks_the_signature(sign: Callable[[bytes], bytes]) -> None:
    """A still-canonical, still-valid feed changed after signing is refused."""
    body = _canonical(_feed())
    signature = sign(body)
    tampered = body.replace(b'"versionCode":772', b'"versionCode":773')
    assert tampered != body
    assert tampered == _canonical(json.loads(tampered))

    with pytest.raises(BuildFeedError):
        parse_build_feed(tampered, signature, FEED_URL)


def test_feed_signed_by_another_key_is_refused(
    sign: Callable[[bytes], bytes], other_key: rsa.RSAPrivateKey
) -> None:
    """Only the trusted release key authenticates the feed."""
    body = _canonical(_feed())
    signature = other_key.sign(body, padding.PKCS1v15(), hashes.SHA256())

    with pytest.raises(BuildFeedError):
        parse_build_feed(body, signature, FEED_URL)


@pytest.mark.parametrize(
    "encode",
    [
        pytest.param(
            lambda doc: (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode(),
            id="indented",
        ),
        pytest.param(
            lambda doc: json.dumps(doc, separators=(",", ":"), sort_keys=True).encode(),
            id="no-trailing-newline",
        ),
        pytest.param(
            lambda doc: (
                json.dumps(dict(reversed(doc.items())), separators=(",", ":")) + "\n"
            ).encode(),
            id="unsorted-keys",
        ),
    ],
)
def test_non_canonical_feed_is_refused_even_when_signed(
    sign: Callable[[bytes], bytes], encode: Callable[[Any], bytes]
) -> None:
    """The signed bytes must be the one canonical encoding of the document."""
    body = encode(_feed())
    assert body != _canonical(_feed())

    with pytest.raises(BuildFeedError):
        parse_build_feed(body, sign(body), FEED_URL)


def _without(key: str) -> dict[str, Any]:
    entry = _build_entry(772)
    del entry[key]
    return entry


@pytest.mark.parametrize(
    "document",
    [
        pytest.param(
            _feed([_build_entry(772, signerCertificateSha256="0" * 64)]),
            id="wrong-signer",
        ),
        pytest.param(
            _feed([_build_entry(772, supportedAbis=["arm64-v8a"])]),
            id="wrong-abis",
        ),
        pytest.param(
            _feed([_build_entry(772, supportedAbis=["armeabi-v7a", "arm64-v8a"])]),
            id="reordered-abis",
        ),
        pytest.param(
            _feed([_build_entry(772, apkPath=f"apks/{_sha(1)}.apk")]),
            id="apk-path-other-sha",
        ),
        pytest.param(
            _feed([_build_entry(772, apkPath=f"other/{_sha(772)}.apk")]),
            id="apk-path-other-directory",
        ),
        pytest.param(
            _feed([_build_entry(772, apkPath=f"https://evil.example/{_sha(772)}.apk")]),
            id="apk-path-absolute",
        ),
        pytest.param(
            _feed(
                [
                    _build_entry(772),
                    _build_entry(772, apkSha256=_sha(9), apkPath=f"apks/{_sha(9)}.apk"),
                ]
            ),
            id="duplicate-version-code",
        ),
        pytest.param(
            _feed([{**_build_entry(772), "notes": "x"}]),
            id="unknown-build-field",
        ),
        pytest.param(_feed([_without("commit")]), id="missing-build-field"),
        pytest.param(_feed(notes="x"), id="unknown-feed-field"),
        pytest.param(
            {k: v for k, v in _feed().items() if k != "channel"},
            id="missing-feed-field",
        ),
        pytest.param(_feed(channel="stable"), id="bad-channel"),
        pytest.param(_feed(schema="other.v1"), id="bad-schema"),
        pytest.param(_feed([_build_entry(772, commit="abc123")]), id="short-commit"),
        pytest.param(_feed([_build_entry(772, commit="A" * 40)]), id="upper-commit"),
        pytest.param(
            _feed([_build_entry(772, published="2026-09-11 10:00:00Z")]),
            id="bad-published",
        ),
        pytest.param(
            _feed([_build_entry(772, published="2026-09-11T10:00:00+00:00")]),
            id="offset-published",
        ),
        pytest.param(
            _feed([_build_entry(772, versionName="-0.9.7")]), id="bad-version-name"
        ),
        pytest.param(
            _feed([_build_entry(772, versionName="0.9.7 rc4")]),
            id="spaced-version-name",
        ),
        pytest.param(_feed([_build_entry(772, versionCode=0)]), id="zero-code"),
        pytest.param(_feed([_build_entry(772, versionCode="772")]), id="string-code"),
        pytest.param(_feed([_build_entry(772, apkSize=0)]), id="zero-size"),
        pytest.param(_feed([_build_entry(772, minSdk=True)]), id="bool-min-sdk"),
        pytest.param(
            _feed([_build_entry(772, databaseCompatibility="db:v1")]),
            id="bad-database-compatibility",
        ),
        pytest.param(
            _feed(
                [_build_entry(772, apkSha256="A" * 64, apkPath=f"apks/{'A' * 64}.apk")]
            ),
            id="uppercase-sha",
        ),
        pytest.param(_feed(builds={"772": _build_entry(772)}), id="builds-not-list"),
        pytest.param([_feed()], id="document-not-object"),
    ],
)
def test_signed_canonical_feed_with_a_bad_field_is_refused(
    sign: Callable[[bytes], bytes], document: Any
) -> None:
    """Each closed-shape rule refuses on its own; signature and encoding are valid."""
    body = _canonical(document)

    with pytest.raises(BuildFeedError):
        parse_build_feed(body, sign(body), FEED_URL)


def test_duplicate_json_key_is_refused(sign: Callable[[bytes], bytes]) -> None:
    """An ambiguous object with a repeated key never parses."""
    body = _canonical(_feed()).replace(
        b'"channel":"maintainer"', b'"channel":"beta","channel":"maintainer"'
    )

    with pytest.raises(BuildFeedError):
        parse_build_feed(body, sign(body), FEED_URL)


def test_build_count_cap_refuses_one_more_than_the_limit(
    sign: Callable[[bytes], bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The build-count cap admits exactly its limit and refuses one more."""
    monkeypatch.setattr(build_feed, "_MAX_FEED_BUILDS", 2)
    at_limit = _canonical(_feed([_build_entry(1), _build_entry(2)]))
    over_limit = _canonical(_feed([_build_entry(1), _build_entry(2), _build_entry(3)]))

    assert len(parse_build_feed(at_limit, sign(at_limit), FEED_URL).builds) == 2
    with pytest.raises(BuildFeedError):
        parse_build_feed(over_limit, sign(over_limit), FEED_URL)


def test_feed_over_256_kib_is_refused_even_when_signed_and_valid(
    sign: Callable[[bytes], bytes],
) -> None:
    """A signed, canonical, in-count feed larger than 256 KiB is refused on size."""
    builds = [_build_entry(code) for code in range(1, 451)]
    body = _canonical(_feed(builds))
    assert build_feed._MAX_FEED_BYTES == 256 * 1024
    assert len(body) > build_feed._MAX_FEED_BYTES
    assert len(builds) <= build_feed._MAX_FEED_BUILDS

    with pytest.raises(BuildFeedError):
        parse_build_feed(body, sign(body), FEED_URL)


def test_normalize_feed_url_accepts_a_plain_https_json_url() -> None:
    """A plain HTTPS URL to a JSON document is the only accepted feed location."""
    assert normalize_feed_url("https://h/x/maintainer.json") == URL(
        "https://h/x/maintainer.json"
    )


@pytest.mark.parametrize(
    "value",
    [
        "http://h/x/maintainer.json",
        "https://h/x/maintainer.json?token=1",
        "https://user@h/x/maintainer.json",
        "https://user:pw@h/x/maintainer.json",
        "https://h/x/maintainer.json#frag",
        "https://h/x/maintainer.txt",
        "https://h/x/",
        " https://h/x/maintainer.json",
        "https://h/x/maintainer.json ",
        "https://h/x/maintainer.json\n",
        "https:///maintainer.json",
        "",
        None,
        7,
        "https://h/" + "a" * 2048 + ".json",
    ],
)
def test_normalize_feed_url_refuses_anything_else(value: object) -> None:
    """Plaintext, queries, credentials, fragments, other paths and padding fail."""
    with pytest.raises(BuildFeedError):
        normalize_feed_url(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("772", 772),
        ("0.9.7-rc4 build 772", 772),
        (" 772 ", 772),
        ("2147483647", 2147483647),
        ("", None),
        ("0", None),
        ("abc", None),
        ("99999999999", None),
        ("2147483648", None),
        ("0.9.7-rc4", None),
        ("0772", None),
    ],
)
def test_parse_build_request(value: str, expected: int | None) -> None:
    """A build is requested by its number, alone or inside its label."""
    assert parse_build_request(value) == expected


def test_build_label_round_trips_through_parse_build_request() -> None:
    """The entity's label is exactly what the request parser reads back."""
    assert build_label("0.9.7-rc4", 772) == "0.9.7-rc4 build 772"
    assert parse_build_request(build_label("0.9.7-rc4", 772)) == 772


# --- network doubles -------------------------------------------------------


async def test_fetch_reads_exactly_the_feed_and_its_signature(
    sign: Callable[[bytes], bytes],
) -> None:
    """The configured V1 feed and authenticated protocol siblings stay bounded."""
    body = _canonical(_feed())
    protocol = _canonical(
        {
            "schema": "io.github.maxlyth.hapaneld.protocol.v1",
            "artifacts": sorted(
                [
                    {"apkSha256": _sha(code), "protocolMin": 3, "protocolMax": 4}
                    for code in (770, 771, 772)
                ],
                key=lambda record: record["apkSha256"],
            ),
        }
    )
    session = _FakeSession(
        {
            str(FEED_URL): FakeResponse(200, body, FEED_URL),
            str(SIGNATURE_URL): FakeResponse(200, sign(body), SIGNATURE_URL),
            str(PROTOCOL_URL): FakeResponse(200, protocol, PROTOCOL_URL),
            str(PROTOCOL_SIGNATURE_URL): FakeResponse(
                200, sign(protocol), PROTOCOL_SIGNATURE_URL
            ),
        }
    )

    feed = await async_fetch_build_feed(session, FEED_URL)  # type: ignore[arg-type]

    assert [build.version_code for build in feed.builds] == [772, 771, 770]
    assert [url for url, _ in session.requests] == [
        str(FEED_URL),
        str(SIGNATURE_URL),
        str(PROTOCOL_URL),
        str(PROTOCOL_SIGNATURE_URL),
    ]
    assert all(
        (build.protocol_min, build.protocol_max) == (3, 4) for build in feed.builds
    )
    assert feed.raw == body
    assert feed.signature == sign(body)
    artifact = feed_release_artifact(feed.newest())
    assert (artifact.protocol_min, artifact.protocol_max) == (3, 4)
    assert all(kwargs["allow_redirects"] is False for _, kwargs in session.requests)


async def test_fetch_refuses_a_redirected_feed(sign: Callable[[bytes], bytes]) -> None:
    """A redirect is never followed for the feed, wherever it points."""
    session = _FakeSession(
        {str(FEED_URL): FakeResponse(302, b"", FEED_URL)},
    )

    with pytest.raises(BuildFeedError):
        await async_fetch_build_feed(session, FEED_URL)  # type: ignore[arg-type]
    assert [url for url, _ in session.requests] == [str(FEED_URL)]


async def test_fetch_maps_network_failure() -> None:
    """A transport failure is a feed failure, not an unhandled client error."""
    session = _FakeSession({}, error=ClientConnectionError())

    with pytest.raises(BuildFeedError):
        await async_fetch_build_feed(session, FEED_URL)  # type: ignore[arg-type]


APK = b"panel-apk-bytes" * 100
APK_SHA = hashlib.sha256(APK).hexdigest()
APK_URL = FEED_URL.join(URL(f"apks/{APK_SHA}.apk"))


def _download_build(**replacements: Any) -> FeedBuild:
    values: dict[str, Any] = {
        "version_code": 772,
        "version_name": "0.9.7-rc4",
        "apk_url": APK_URL,
        "apk_sha256": APK_SHA,
        "apk_size": len(APK),
        "commit": "0" * 40,
        "database_compatibility": "hapaneld-db:v1:ha-paneld.db:11:14",
        "min_sdk": 26,
        "published": "2026-09-11T10:00:00Z",
        "package_id": PACKAGE_ID,
        "launch_component": LAUNCH_COMPONENTS[PACKAGE_ID][0],
    }
    values.update(replacements)
    return FeedBuild(**values)


async def test_download_returns_exact_signed_bytes(hass: Any) -> None:
    """Bytes that match the signed size and hash are returned intact."""
    session = _FakeSession(
        {
            str(APK_URL): FakeResponse(
                200, [APK[:500], APK[500:]], APK_URL, declared_length=len(APK)
            )
        }
    )

    assert (
        await async_download_build(
            hass, session, feed_release_artifact(_download_build())
        )
        == APK
    )  # type: ignore[arg-type]
    assert [url for url, _ in session.requests] == [str(APK_URL)]
    assert session.requests[0][1]["allow_redirects"] is False


@pytest.mark.parametrize(
    ("response", "build"),
    [
        pytest.param(
            FakeResponse(200, APK[:-1] + b"X", APK_URL),
            _download_build(),
            id="wrong-hash-same-size",
        ),
        pytest.param(
            FakeResponse(200, APK + b"X", APK_URL),
            _download_build(),
            id="too-many-bytes",
        ),
        pytest.param(
            FakeResponse(200, APK[:-1], APK_URL),
            _download_build(),
            id="too-few-bytes",
        ),
        pytest.param(
            FakeResponse(200, APK, APK_URL),
            _download_build(apk_size=len(APK) + 1),
            id="correct-digest-wrong-signed-length",
        ),
        pytest.param(
            FakeResponse(302, b"", APK_URL), _download_build(), id="redirect-status"
        ),
        pytest.param(
            FakeResponse(200, APK, URL("https://other.example/apk")),
            _download_build(),
            id="different-final-url",
        ),
        pytest.param(
            FakeResponse(200, APK, APK_URL, declared_length=len(APK) + 1),
            _download_build(),
            id="content-length-mismatch",
        ),
    ],
)
async def test_download_refuses_anything_but_the_signed_bytes(
    hass: Any, response: FakeResponse, build: FeedBuild
) -> None:
    """Hash, size, status, final URL and declared length must all match."""
    session = _FakeSession({str(build.apk_url): response})

    with pytest.raises(BuildFeedError):
        await async_download_build(hass, session, feed_release_artifact(build))  # type: ignore[arg-type]


GITHUB_APK_URL = URL(
    "https://github.com/panel-assistant/android/releases/download/v0.9.7/x.apk"
)


@pytest.mark.parametrize(
    ("location", "downloaded"),
    [
        ("https://release-assets.githubusercontent.com/a/1?sig=x", True),
        ("https://attacker.example/x.apk", False),
    ],
    ids=["github-asset-host", "any-other-host"],
)
async def test_a_github_asset_redirect_is_followed_only_to_github(
    hass: Any, location: str, downloaded: bool
) -> None:
    """A release asset redirects to GitHub's asset host and nowhere else."""
    artifact = replace(
        feed_release_artifact(_download_build()), apk_url=str(GITHUB_APK_URL)
    )
    session = _FakeSession(
        {
            str(GITHUB_APK_URL): FakeResponse(
                302, b"", GITHUB_APK_URL, headers=CIMultiDict({"Location": location})
            ),
            location: FakeResponse(200, APK, URL(location), declared_length=len(APK)),
        }
    )

    if downloaded:
        assert await async_download_build(hass, session, artifact) == APK  # type: ignore[arg-type]
    else:
        with pytest.raises(BuildFeedError):
            await async_download_build(hass, session, artifact)  # type: ignore[arg-type]
    assert (location in [url for url, _ in session.requests]) is downloaded


async def test_a_downloaded_build_is_hashed_off_the_event_loop(
    hass: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The whole APK's digest is computed in the executor, not on the loop."""
    guard = LoopIoGuard()
    monkeypatch.setattr(build_feed, "hashlib", guard.hashlib())
    session = _FakeSession(
        {
            str(APK_URL): FakeResponse(
                200, [APK[:500], APK[500:]], APK_URL, declared_length=len(APK)
            )
        }
    )
    artifact = feed_release_artifact(_download_build())

    assert await async_download_build(hass, session, artifact) == APK  # type: ignore[arg-type]
    assert guard.on_loop == []


async def test_download_maps_network_failure(hass: Any) -> None:
    """A transport failure during download is a verification failure."""
    session = _FakeSession({}, error=ClientConnectionError())

    with pytest.raises(BuildFeedError):
        await async_download_build(
            hass, session, feed_release_artifact(_download_build())
        )  # type: ignore[arg-type]


# --- one fixture, two verifiers ------------------------------------------------

_GOLDEN = (
    Path(__file__).parents[1]
    / "custom_components"
    / "panel_assistant"
    / "frontend"
    / "tests"
    / "fixtures"
)


def test_golden_feed_is_accepted_here_exactly_as_the_browser_accepts_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The browser tests verify these same bytes; both verifiers must agree.

    Every build in the golden feed is an old-app build: the signature still
    covers them, and each is skipped as a build this reader cannot drive.
    """
    monkeypatch.setattr(
        release,
        "_RELEASE_PUBLIC_KEY_PEM",
        (_GOLDEN / "build-feed-golden.pub.pem").read_bytes(),
    )
    body = (_GOLDEN / "build-feed-golden.json").read_bytes()
    signature = base64.b64decode(
        (_GOLDEN / "build-feed-golden.json.sig.b64").read_text(encoding="ascii")
    )
    entries = json.loads(body)["builds"]
    assert [entry["versionCode"] for entry in entries] == [772, 771, 770]
    assert {entry["packageId"] for entry in entries} == {LEGACY_PACKAGE_ID}
    apk = (_GOLDEN / "build-feed-golden-772.apk.txt").read_bytes()
    assert hashlib.sha256(apk).hexdigest() == entries[0]["apkSha256"]
    url = URL("https://builds.example/maintainer.json")
    feed = parse_build_feed(body, signature, url)
    assert feed.channel == "maintainer"
    assert feed.builds == ()
    assert feed.raw == body
    mutated = bytearray(body)
    mutated[len(mutated) // 2] ^= 0x01
    with pytest.raises(BuildFeedError):
        parse_build_feed(bytes(mutated), signature, url)


def test_a_non_string_channel_is_refused_not_a_crash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A list where a channel name belongs is a bad feed, not a TypeError."""
    monkeypatch.setattr(build_feed, "_verify_detached_signature", lambda *_: None)
    body = (
        json.dumps(
            {"builds": [], "channel": ["maintainer"], "schema": BUILD_FEED_SCHEMAS[0]},
            separators=(",", ":"),
            sort_keys=True,
        )
        + "\n"
    ).encode()
    with pytest.raises(BuildFeedError):
        parse_build_feed(body, b"s" * 256, URL("https://h/x.json"))


async def test_feed_protocol_proof_matches_exact_hash_without_historical_guess(
    sign: Callable[[bytes], bytes],
) -> None:
    """Only a retained metadata-proven hash gets a range; V1 bytes stay intact."""
    body = _canonical(_feed())
    protocol = _canonical(
        {
            "schema": "io.github.maxlyth.hapaneld.protocol.v1",
            "artifacts": [{"apkSha256": _sha(771), "protocolMin": 2, "protocolMax": 3}],
        }
    )
    session = _FakeSession(
        {
            str(FEED_URL): FakeResponse(200, body, FEED_URL),
            str(SIGNATURE_URL): FakeResponse(200, sign(body), SIGNATURE_URL),
            str(PROTOCOL_URL): FakeResponse(200, protocol, PROTOCOL_URL),
            str(PROTOCOL_SIGNATURE_URL): FakeResponse(
                200, sign(protocol), PROTOCOL_SIGNATURE_URL
            ),
        }
    )
    parsed = parse_build_feed(body, sign(body), FEED_URL)
    assert all(
        build.protocol_min is None and build.protocol_max is None
        for build in parsed.builds
    )
    fetched = await async_fetch_build_feed(session, FEED_URL)  # type: ignore[arg-type]
    assert (fetched.find(771).protocol_min, fetched.find(771).protocol_max) == (2, 3)
    assert fetched.find(772).protocol_min is None
    assert fetched.find(770).protocol_max is None
    assert fetched.raw == body


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "missing-signature",
        "tampered",
        "invalid-range",
        "redirect",
        "oversize",
    ],
)
async def test_fetch_refuses_unproven_protocol_companion(
    sign: Callable[[bytes], bytes], fault: str
) -> None:
    """Missing or unauthenticated companion metadata cannot authorize feed offers."""
    body = _canonical(_feed())
    protocol = _canonical(
        {
            "schema": "io.github.maxlyth.hapaneld.protocol.v1",
            "artifacts": [{"apkSha256": _sha(772), "protocolMin": 3, "protocolMax": 3}],
        }
    )
    signature = sign(protocol)
    status, signature_status = 200, 200
    match fault:
        case "missing":
            status = 404
        case "missing-signature":
            signature_status = 404
        case "redirect":
            status = 302
        case "tampered":
            protocol = protocol.replace(b'"protocolMax":3', b'"protocolMax":4')
        case "invalid-range":
            protocol = protocol.replace(b'"protocolMax":3', b'"protocolMax":2')
            signature = sign(protocol)
        case "oversize":
            protocol += b" " * release._MAX_PROTOCOL_METADATA_BYTES
    session = _FakeSession(
        {
            str(FEED_URL): FakeResponse(200, body, FEED_URL),
            str(SIGNATURE_URL): FakeResponse(200, sign(body), SIGNATURE_URL),
            str(PROTOCOL_URL): FakeResponse(status, protocol, PROTOCOL_URL),
            str(PROTOCOL_SIGNATURE_URL): FakeResponse(
                signature_status, signature, PROTOCOL_SIGNATURE_URL
            ),
        }
    )
    with pytest.raises(BuildFeedError):
        await async_fetch_build_feed(session, FEED_URL)  # type: ignore[arg-type]


# --- feed over the read limit ----------------------------------------------

_LIMIT = build_feed._MAX_FEED_BYTES
_AUTH_MESSAGE = "The build feed could not be authenticated"


async def _refresh_failure(hass: Any, session: Any) -> str:
    """Run one coordinator refresh over the real feed reader; return its error."""
    from homeassistant.helpers.update_coordinator import UpdateFailed

    from custom_components.panel_assistant.feed_coordinator import (
        BuildFeedCoordinator,
    )

    coordinator = BuildFeedCoordinator(hass, FEED_URL)
    with (
        patch(
            "custom_components.panel_assistant.feed_coordinator.async_get_clientsession",
            return_value=session,
        ),
        pytest.raises(UpdateFailed) as caught,
    ):
        await coordinator._async_update_data()
    return str(caught.value)


async def test_feed_with_content_length_over_the_limit_names_size_and_limit(
    hass: Any,
) -> None:
    """A declared length over the limit is reported with both numbers."""
    size = _LIMIT + 1
    response = FakeResponse(200, b"x", FEED_URL, declared_length=size)
    session = _FakeSession({str(FEED_URL): response})

    with pytest.raises(BuildFeedError) as caught:
        await async_fetch_build_feed(session, FEED_URL)  # type: ignore[arg-type]
    expected = "The build feed is too large: 262145 bytes, over the 262144-byte limit"
    assert str(caught.value) == expected
    assert [url for url, _ in session.requests] == [str(FEED_URL)]
    assert response.content.yielded_chunks == 0  # refused before reading the body

    session = _FakeSession({str(FEED_URL): response})
    assert await _refresh_failure(hass, session) == expected


async def test_streamed_feed_over_the_limit_says_more_than_the_limit(
    hass: Any,
) -> None:
    """With no Content-Length the size is unknown and the message says so."""
    response = FakeResponse(200, b"x" * (_LIMIT + 1), FEED_URL)
    session = _FakeSession({str(FEED_URL): response})

    with pytest.raises(BuildFeedError) as caught:
        await async_fetch_build_feed(session, FEED_URL)  # type: ignore[arg-type]
    expected = "The build feed is too large: more than 262144 bytes (the limit)"
    assert str(caught.value) == expected
    assert response.content.yielded_chunks == 1  # the body was streamed

    response = FakeResponse(200, b"x" * (_LIMIT + 1), FEED_URL)
    session = _FakeSession({str(FEED_URL): response})
    assert await _refresh_failure(hass, session) == expected


def test_parse_over_the_limit_reports_the_exact_length() -> None:
    """The parser's own length check uses the same message with the body size."""
    with pytest.raises(BuildFeedError) as caught:
        parse_build_feed(b"x" * (_LIMIT + 7), b"", FEED_URL)
    assert str(caught.value) == (
        "The build feed is too large: 262151 bytes, over the 262144-byte limit"
    )


async def test_feed_exactly_at_the_limit_is_not_too_large(hass: Any) -> None:
    """A body of exactly the limit passes the size bound and fails on its signature."""
    body = b"x" * _LIMIT
    response = FakeResponse(200, body, FEED_URL, declared_length=_LIMIT)
    session = _FakeSession(
        {
            str(FEED_URL): response,
            str(SIGNATURE_URL): FakeResponse(200, b"bad", SIGNATURE_URL),
        }
    )

    with pytest.raises(BuildFeedError) as caught:
        await async_fetch_build_feed(session, FEED_URL)  # type: ignore[arg-type]
    assert not isinstance(caught.value, build_feed.BuildFeedTooLargeError)
    assert response.content.yielded_chunks == 1  # the full body was read
    assert [url for url, _ in session.requests] == [str(FEED_URL), str(SIGNATURE_URL)]


async def test_bad_signature_feed_still_says_could_not_be_authenticated(
    hass: Any, sign: Callable[[bytes], bytes]
) -> None:
    """The old message survives for an ordinary, in-bounds authentication failure."""
    body = _canonical(_feed())
    session = _FakeSession(
        {
            str(FEED_URL): FakeResponse(200, body, FEED_URL),
            str(SIGNATURE_URL): FakeResponse(
                200, bytes(len(sign(body))), SIGNATURE_URL
            ),
        }
    )

    assert await _refresh_failure(hass, session) == _AUTH_MESSAGE
    assert [url for url, _ in session.requests] == [str(FEED_URL), str(SIGNATURE_URL)]


async def test_oversized_release_response_keeps_the_empty_catalogue_message() -> None:
    """Release-catalogue callers append str(err) only when set; keep it empty."""
    response = FakeResponse(200, b"x", FEED_URL, declared_length=_LIMIT + 1)
    session = _FakeSession({str(FEED_URL): response})

    with pytest.raises(release.ReleaseTooLargeError) as caught:
        await release._async_fetch_bounded(
            session,  # type: ignore[arg-type]
            FEED_URL,
            _LIMIT,
            allow_release_redirects=False,
            headers={},
        )
    assert str(caught.value) == ""
    assert (caught.value.limit, caught.value.size) == (_LIMIT, _LIMIT + 1)
