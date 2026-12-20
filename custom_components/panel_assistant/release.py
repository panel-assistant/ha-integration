"""Authenticate stable or explicitly selected RC metadata without downloading an APK."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable, Collection
from dataclasses import asdict, dataclass, field, replace
from typing import Any, NoReturn

from aiohttp import ClientError, ClientResponse, ClientSession, ClientTimeout
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from yarl import URL

from .app_identity import (
    INSTALL_DESCRIPTOR_SCHEMAS,
    LEGACY_PACKAGE_ID,
    PACKAGE_ID,
    PROTOCOL_METADATA_SCHEMAS,
    is_launch_component,
)
from .const import ANDROID_RELEASE_DOWNLOAD_ROOT, ANDROID_RELEASES_API

_LATEST_RELEASE_URL = URL(f"{ANDROID_RELEASES_API}/latest")
_REPOSITORY_RELEASE_ROOT = ANDROID_RELEASE_DOWNLOAD_ROOT
_STABLE_TAG_PATTERN = re.compile(
    r"^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\Z"
)
_RC_TAG_PATTERN = re.compile(
    r"^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)-(?:rc|preview)[1-9][0-9]*\Z"
)
_MAX_TAG_LENGTH = 64
_MAX_RELEASE_RESPONSE_BYTES = 256 * 1024
_MAX_CHECKSUM_RESPONSE_BYTES = 512
_MAX_SIGNATURE_RESPONSE_BYTES = 512
# The closed v1 descriptor is currently well below 1 KiB.  Four KiB leaves room
# for bounded schema evolution without accepting an arbitrary release payload.
_MAX_INSTALL_DESCRIPTOR_BYTES = 4 * 1024
_MAX_PROTOCOL_METADATA_BYTES = 128 * 1024
_MAX_PROTOCOL_ARTIFACTS = 500
_PROTOCOL_METADATA_FIELDS = frozenset({"schema", "artifacts"})
_PROTOCOL_ARTIFACT_FIELDS = frozenset({"apkSha256", "protocolMin", "protocolMax"})
_MAX_RELEASE_ASSETS = 128
_MAX_REDIRECTS = 3
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_REQUEST_TIMEOUT_SECONDS = 10.0
_CONNECT_TIMEOUT_SECONDS = 5.0
_READ_TIMEOUT_SECONDS = 5.0
_RSA_SIGNATURE_BYTES = 256
_MAX_RENDERER_APK_BYTES = 256 * 1024 * 1024
_MAX_RENDERER_BYTES = 1024 * 1024
_MAX_APK_BYTES = 64 * 1024 * 1024
_MAX_ANDROID_SDK = 100
_MAX_ANDROID_VERSION_CODE = 2**31 - 1
_RELEASE_SIGNER_CERTIFICATE_SHA256 = (
    "ac6193307fb0b70113aae205d7549406f96e063bc5491b67b1d5694a34b0e339"
)
_SUPPORTED_ABIS = ("arm64-v8a", "armeabi-v7a")
_INSTALL_DESCRIPTOR_FIELDS = frozenset(
    {
        "schema",
        "releaseTag",
        "versionName",
        "versionCode",
        "apkName",
        "apkSize",
        "apkSha256",
        "packageId",
        "signerCertificateSha256",
        "minSdk",
        "supportedAbis",
        "databaseCompatibility",
        "launchComponent",
    }
)
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}\Z")
_DATABASE_COMPATIBILITY_PATTERN = re.compile(
    r"^hapaneld-db:v1:ha-paneld\.db:([1-9][0-9]*):([1-9][0-9]*)\Z"
)
_TRUSTED_DOWNLOAD_HOSTS = frozenset(
    {
        "github.com",
        "release-assets.githubusercontent.com",
    }
)
# A signed build feed serves only content-addressed APKs, still held to the
# signed hash, so only that path is trusted on a feed's host.
_FEED_APK_PATH = re.compile(r"^/(?:[^/?#]+/)*apks/[0-9a-f]{64}\.apk\Z")
_API_HEADERS = {
    "Accept": "application/vnd.github+json",
    "Cache-Control": "no-cache",
    "X-GitHub-Api-Version": "2022-11-28",
}
_ASSET_HEADERS = {
    "Accept": "application/octet-stream",
    "Cache-Control": "no-cache",
}
_RELEASE_PUBLIC_KEY_PEM = b"""-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA3LH+db6kzNld/ERP612x
UOOG6TINFvuKJKinQAWi6Gfm2jCmW4plhw+w4vXgP8B8FpY0SLatUVo3EeAi+f1K
EHj0syPi7Sx781o1oc9LicQG4LjWVZPe+m4AkPl9ByopobQwYTXOjaq6ZFpFgAZe
NwQ44hg5o9iVKtxpnnjHEc/m6o9TBySQvxDWF3RxCDyPLNBqhrsgKsDlAyh+dtA8
aJpQsDUJoX42xsRvA1hkRCpnWdEs1Bwfyv0ztlOxj7MxeFrFxWc3mnUyGhsn6rCT
O+ygQ2m7FHp3D5t1+wFIendluEzUC+y9MpUHmoyq/lFrVuA8EOiy1U+z7Lr1vBWf
LQIDAQAB
-----END PUBLIC KEY-----
"""


class ReleaseResolutionError(Exception):
    """Raised when a selected release cannot be authenticated exactly."""


class ReleaseTooLargeError(ReleaseResolutionError):
    """Raised when a response is over its byte bound.

    size is the exact byte count when Content-Length gave it, else None for a
    streamed body that merely passed the limit.
    """

    def __init__(self, limit: int, size: int | None = None) -> None:
        # No message: release-catalogue callers append str(err) only when it is set.
        super().__init__()
        self.limit = limit
        self.size = size


class ReleaseDownloadError(ReleaseResolutionError):
    """Raised when release data could not be downloaded at all."""


class ReleaseNotFoundError(ReleaseDownloadError):
    """Optional companion is unavailable on older sources."""


def renderer_for_abis(abis: Collection[str]) -> str:
    """Only Gecko APKs are distributed for a single ABI."""
    return "gecko" if len(abis) == 1 else "webview"


@dataclass(frozen=True, slots=True)
class InstallDescriptor:
    """Signed installation and compatibility facts for one exact APK."""

    schema: str
    release_tag: str
    version_name: str
    version_code: int
    apk_name: str
    apk_size: int
    apk_sha256: str
    package_id: str
    signer_certificate_sha256: str
    min_sdk: int
    supported_abis: tuple[str, ...]
    database_compatibility: str
    launch_component: str

    @property
    def renderer(self) -> str:
        """Bundled builds are always single-ABI."""
        return renderer_for_abis(self.supported_abis)


@dataclass(frozen=True, slots=True)
class ReleaseArtifact:
    """Authenticated metadata for one exact release APK."""

    tag: str
    version: str
    apk_name: str
    apk_url: str
    sha256: str
    descriptor: InstallDescriptor | None = None
    protocol_min: int | None = None
    protocol_max: int | None = None
    variants: tuple[ReleaseArtifact, ...] = ()
    renderer: str = "webview"
    abi: str | None = None
    renderer_manifest: bytes = field(default=b"", repr=False)
    renderer_signature: bytes = field(default=b"", repr=False)

    def __post_init__(self) -> None:
        """A persisted descriptor also identifies its renderer after restart."""
        if (
            isinstance(self.descriptor, InstallDescriptor)
            and self.descriptor.renderer == "gecko"
        ):
            object.__setattr__(self, "renderer", "gecko")
            object.__setattr__(self, "abi", self.descriptor.supported_abis[0])


def artifact_record(artifact: ReleaseArtifact) -> dict[str, Any]:
    """Keep only the selected APK in the existing persisted record format."""
    return {
        "tag": artifact.tag,
        "version": artifact.version,
        "apk_name": artifact.apk_name,
        "apk_url": artifact.apk_url,
        "sha256": artifact.sha256,
        "descriptor": asdict(artifact.descriptor) if artifact.descriptor else None,
        "protocol_min": artifact.protocol_min,
        "protocol_max": artifact.protocol_max,
    }


@dataclass(frozen=True, slots=True, repr=False)
class SignedReleaseMetadata:
    """Original authenticated bytes for independent browser verification."""

    checksum: bytes
    checksum_signature: bytes
    descriptor_bytes: bytes
    descriptor_signature: bytes


@dataclass(frozen=True, slots=True, repr=False)
class InstallReleaseBundle:
    """A descriptor-bearing release and its exact signed metadata, not APK bytes."""

    artifact: ReleaseArtifact
    metadata: SignedReleaseMetadata


def is_rc_release_tag(value: object) -> bool:
    """Accept only a bounded canonical prerelease tag, ``-rcN`` or ``-previewN``."""
    return (
        isinstance(value, str)
        and len(value) <= _MAX_TAG_LENGTH
        and _RC_TAG_PATTERN.fullmatch(value) is not None
    )


def is_install_release_tag(value: object) -> bool:
    """Keep durable release identity to stable or canonical prerelease tags."""
    return (
        isinstance(value, str)
        and len(value) <= _MAX_TAG_LENGTH
        and (
            _STABLE_TAG_PATTERN.fullmatch(value) is not None or is_rc_release_tag(value)
        )
    )


# A dev build from the signed build feed is named by its version code. It is
# never a GitHub tag, so the two identities can never be confused. The two
# bodies are public so that every reader of a version name or a build number,
# including the ones that match them inside a longer line, composes this one
# definition instead of restating it.
VERSION_CODE_BODY = r"[1-9][0-9]{0,9}"
VERSION_NAME_BODY = r"[0-9A-Za-z][0-9A-Za-z._+-]{0,63}"
_FEED_BUILD_TAG_PATTERN = re.compile(rf"^build-({VERSION_CODE_BODY})(-successor)?\Z")
_VERSION_NAME_PATTERN = re.compile(rf"^{VERSION_NAME_BODY}\Z")


def is_build_version_name(value: object) -> bool:
    """Accept the free-form version name a feed build reports for itself."""
    return isinstance(value, str) and _VERSION_NAME_PATTERN.fullmatch(value) is not None


def feed_build_tag(version_code: int) -> str:
    """Name a feed build of the app.

    The ``-successor`` suffix is frozen: install receipts, plans and browser
    hand-offs store the tag, and a bare ``build-N`` names an old-app build.
    """
    return f"build-{version_code}-successor"


def feed_build_code(value: object) -> int | None:
    """Return the version code a feed build tag names, or None."""
    match = _FEED_BUILD_TAG_PATTERN.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return None
    code = int(match.group(1))
    return code if code <= _MAX_ANDROID_VERSION_CODE else None


def feed_build_package(value: object) -> str | None:
    """Return the app identity a bounded build tag names; bare is the old app."""
    if feed_build_code(value) is None:
        return None
    assert isinstance(value, str)
    return PACKAGE_ID if value.endswith("-successor") else LEGACY_PACKAGE_ID


def is_feed_build_tag(value: object) -> bool:
    """Accept only a bounded feed build tag."""
    return feed_build_code(value) is not None


def release_apk_name(tag: str, package_id: str) -> str:
    """Name the release asset carrying one identity's APK.

    The old app's name is frozen: receipts an earlier release stored name it.
    """
    stem = "ha-paneld" if package_id == LEGACY_PACKAGE_ID else "panel-assistant"
    return f"{stem}-{tag}-manual-setup-required.apk"


def release_apk_names(tag: str, package_id: str) -> tuple[str, ...]:
    """Every name a release may publish one identity's APK under, newest first.

    From app 0.9.10 the new app's APK carries a ``.bin`` suffix, so a release
    has no asset ending ``.apk``. Every panel updater, installer and Panel
    Assistant released before then takes a release's ``.apk`` asset, and none
    of them can drive a build whose classes moved package; finding nothing,
    each keeps the panel on the build it has. The old app has no such build.
    """
    name = release_apk_name(tag, package_id)
    return (f"{name}.bin", name) if package_id == PACKAGE_ID else (name,)


def release_descriptor_name(tag: str) -> str:
    """Name the release asset carrying the signed install descriptor.

    Unlike the APK, this name does not follow the application id: it is frozen
    on the legacy spelling, like the descriptor schema identifier.
    """
    return f"ha-paneld-{tag}-install.json"


def release_protocol_name(tag: str) -> str:
    """Name the separately signed, exact-APK native protocol metadata."""
    return f"ha-paneld-{tag}-protocol.json"


def database_range_valid(value: object) -> bool:
    """The one database compatibility range rule a descriptor must meet."""
    match = (
        _DATABASE_COMPATIBILITY_PATTERN.fullmatch(value)
        if isinstance(value, str)
        else None
    )
    if match is None or any(len(group) > 10 for group in match.groups()):
        return False
    low, high = int(match.group(1)), int(match.group(2))
    return 1 <= low <= high <= _MAX_ANDROID_VERSION_CODE


def _integer_within(value: object, maximum: int) -> bool:
    return (
        not isinstance(value, bool) and isinstance(value, int) and 1 <= value <= maximum
    )


def _gecko_name(tag: str, abi: str) -> str:
    return f"ha-paneld-{tag}-{abi}.gecko.bin"


def install_descriptor_valid(descriptor: object) -> bool:
    """The one install contract every typed descriptor meets before it is used."""
    return (
        isinstance(descriptor, InstallDescriptor)
        and isinstance(descriptor.schema, str)
        and descriptor.schema in INSTALL_DESCRIPTOR_SCHEMAS
        and is_launch_component(descriptor.package_id, descriptor.launch_component)
        and descriptor.signer_certificate_sha256 == _RELEASE_SIGNER_CERTIFICATE_SHA256
        and _integer_within(
            descriptor.apk_size,
            _MAX_APK_BYTES
            if descriptor.supported_abis == _SUPPORTED_ABIS
            else _MAX_RENDERER_APK_BYTES,
        )
        and isinstance(descriptor.apk_sha256, str)
        and _SHA256_PATTERN.fullmatch(descriptor.apk_sha256) is not None
        and _integer_within(descriptor.min_sdk, _MAX_ANDROID_SDK)
        and _integer_within(descriptor.version_code, _MAX_ANDROID_VERSION_CODE)
        and database_range_valid(descriptor.database_compatibility)
        and artifact_identity_matches(
            descriptor.release_tag,
            descriptor.version_name,
            descriptor.version_code,
            descriptor.apk_name,
            descriptor.apk_sha256,
            descriptor.package_id,
            descriptor.supported_abis,
        )
    )


def artifact_identity_matches(
    release_tag: object,
    version_name: object,
    version_code: object,
    apk_name: object,
    apk_sha256: object,
    package_id: object = PACKAGE_ID,
    supported_abis: tuple[str, ...] = _SUPPORTED_ABIS,
) -> bool:
    """The one rule binding an artifact's tag, version and file name together.

    A GitHub release is named by its tag; a feed build by its version code and
    its content-addressed file name. The old app's names still bind, so a
    receipt an earlier release stored about it reads back.
    """
    gecko = supported_abis != _SUPPORTED_ABIS
    if gecko and (
        package_id != PACKAGE_ID
        or supported_abis not in tuple((abi,) for abi in _SUPPORTED_ABIS)
    ):
        return False
    if is_install_release_tag(release_tag):
        assert isinstance(release_tag, str)
        return (
            package_id in (PACKAGE_ID, LEGACY_PACKAGE_ID)
            and version_name == release_tag.removeprefix("v")
            and (
                apk_name == _gecko_name(release_tag, supported_abis[0])
                if gecko
                else apk_name in release_apk_names(release_tag, package_id)
            )
        )
    code = feed_build_code(release_tag)
    return (
        code is not None
        and package_id == feed_build_package(release_tag)
        and version_code == code
        and isinstance(version_name, str)
        and _VERSION_NAME_PATTERN.fullmatch(version_name) is not None
        and isinstance(apk_sha256, str)
        and _SHA256_PATTERN.fullmatch(apk_sha256) is not None
        and apk_name == f"{apk_sha256}.apk"
    )


def _request_timeout(
    total: float = _REQUEST_TIMEOUT_SECONDS, read: float = _READ_TIMEOUT_SECONDS
) -> ClientTimeout:
    """Return explicit total, connection and read bounds for each request."""
    return ClientTimeout(
        total=total,
        connect=_CONNECT_TIMEOUT_SECONDS,
        sock_read=read,
    )


def unique_json_object(
    error: type[Exception],
) -> Callable[[list[tuple[str, Any]]], dict[str, Any]]:
    """Return a ``json.loads`` object hook raising ``error`` on a duplicate key."""

    def build(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise error
            result[key] = value
        return result

    return build


def strict_json_hooks(error: type[Exception]) -> dict[str, Any]:
    """Return ``json.loads`` hooks raising ``error`` on duplicate keys or NaN/inf."""

    def reject_constant(_value: str) -> NoReturn:
        raise error

    return {
        "object_pairs_hook": unique_json_object(error),
        "parse_constant": reject_constant,
    }


def is_trusted_download_url(url: URL, feed_hosts: Collection[str] = ()) -> bool:
    """Return whether an APK download stays on GitHub or a feed's APK path."""
    return (
        url.scheme == "https"
        and url.user is None
        and url.password is None
        and (
            url.host in _TRUSTED_DOWNLOAD_HOSTS
            or (
                url.host in feed_hosts
                and _FEED_APK_PATH.fullmatch(url.path) is not None
            )
        )
        and url.port == 443
        and not url.fragment
    )


def redirect_target(current_url: URL, response: ClientResponse) -> URL | None:
    """Return a redirect's one clean ``Location``, resolved, or None."""
    locations = response.headers.getall("Location", ())
    if len(locations) != 1:
        return None
    location = locations[0]
    if (
        not isinstance(location, str)
        or not location
        or location != location.strip()
        or any(ord(character) < 32 for character in location)
        or "\x7f" in location
    ):
        return None
    try:
        return current_url.join(URL(location))
    except TypeError, ValueError:
        return None


async def _async_fetch_bounded(
    session: ClientSession,
    url: URL,
    maximum_bytes: int,
    *,
    allow_release_redirects: bool,
    headers: dict[str, str],
    total_seconds: float = _REQUEST_TIMEOUT_SECONDS,
    read_seconds: float = _READ_TIMEOUT_SECONDS,
    allow_catalog_redirects: bool = False,
) -> bytes:
    """Fetch one response under fixed status, redirect, time and byte bounds."""

    def trusted_redirect(target: URL) -> bool:
        if allow_catalog_redirects:
            return (
                target.scheme == "https"
                and target.host is not None
                and target.user is None
                and target.password is None
                and target.port == 443
                and not target.fragment
            )
        return is_trusted_download_url(target)

    current_url = url
    redirects = 0
    try:
        async with asyncio.timeout(total_seconds):
            while True:
                if (
                    allow_release_redirects or allow_catalog_redirects
                ) and not trusted_redirect(current_url):
                    raise ReleaseResolutionError

                async with session.get(
                    current_url,
                    allow_redirects=False,
                    headers=headers,
                    timeout=_request_timeout(total_seconds, read_seconds),
                ) as response:
                    if response.history or response.url != current_url:
                        raise ReleaseResolutionError

                    if response.status in _REDIRECT_STATUSES:
                        if (
                            not (allow_release_redirects or allow_catalog_redirects)
                            or redirects >= _MAX_REDIRECTS
                        ):
                            raise ReleaseResolutionError
                        next_url = redirect_target(current_url, response)
                        if next_url is None or not trusted_redirect(next_url):
                            raise ReleaseResolutionError
                        current_url = next_url
                        redirects += 1
                        continue

                    if response.status == 404:
                        raise ReleaseNotFoundError("HTTP 404")
                    if response.status != 200:
                        raise ReleaseDownloadError(f"HTTP {response.status}")

                    content_length = response.content_length
                    if content_length is not None and content_length > maximum_bytes:
                        raise ReleaseTooLargeError(maximum_bytes, content_length)

                    chunks: list[bytes] = []
                    size = 0
                    async for chunk in response.content.iter_chunked(maximum_bytes + 1):
                        if not isinstance(chunk, bytes):
                            raise ReleaseResolutionError
                        chunks.append(chunk)
                        size += len(chunk)
                        if size > maximum_bytes:
                            raise ReleaseTooLargeError(maximum_bytes)
                    # Joined in the executor: bytes.join releases the GIL for a
                    # large body, so an APK-sized download never stalls the loop.
                    return await asyncio.get_running_loop().run_in_executor(
                        None, b"".join, chunks
                    )
    except ReleaseResolutionError:
        raise
    except (ClientError, TimeoutError) as err:
        raise ReleaseDownloadError from err
    except ValueError as err:
        raise ReleaseResolutionError from err


def _parse_release_metadata(
    body: bytes,
    *,
    expected_rc_tag: str | None = None,
) -> tuple[str, str, dict[str, URL]]:
    """Select exact assets without allowing a channel or requested-tag substitution."""
    try:
        document: Any = json.loads(
            body.decode("utf-8"),
            **strict_json_hooks(ReleaseResolutionError),
        )
    except ReleaseResolutionError:
        raise
    except (
        UnicodeDecodeError,
        json.JSONDecodeError,
        RecursionError,
        TypeError,
        ValueError,
    ) as err:
        raise ReleaseResolutionError from err

    if not isinstance(document, dict):
        raise ReleaseResolutionError

    tag = document.get("tag_name")
    assets = document.get("assets")
    if (
        not isinstance(tag, str)
        or len(tag) > _MAX_TAG_LENGTH
        or (
            _STABLE_TAG_PATTERN.fullmatch(tag) is None
            if expected_rc_tag is None
            else not is_rc_release_tag(expected_rc_tag) or tag != expected_rc_tag
        )
        or document.get("draft") is not False
        or document.get("prerelease") is not (expected_rc_tag is not None)
        or not isinstance(assets, list)
        or len(assets) > _MAX_RELEASE_ASSETS
    ):
        raise ReleaseResolutionError

    # Only the app's own APK is a candidate; a release that also carries the
    # old app's APK resolves to the app's.
    candidates = release_apk_names(tag, PACKAGE_ID)
    descriptor_name = release_descriptor_name(tag)
    descriptor_names = frozenset({descriptor_name, f"{descriptor_name}.sig"})
    protocol_name = release_protocol_name(tag)
    protocol_names = frozenset({protocol_name, f"{protocol_name}.sig"})
    manifest_name = f"ha-paneld-{tag}-renderers.json"
    renderer_names = {
        manifest_name,
        f"{manifest_name}.sig",
        *(_gecko_name(tag, abi) for abi in _SUPPORTED_ABIS),
    }
    relevant_names = (
        renderer_names
        | descriptor_names
        | protocol_names
        | {
            name
            for candidate in candidates
            for name in (candidate, f"{candidate}.sha256", f"{candidate}.sha256.sig")
        }
    )
    selected: dict[str, URL] = {}

    for asset in assets:
        if not isinstance(asset, dict):
            raise ReleaseResolutionError
        name = asset.get("name")
        if not isinstance(name, str):
            raise ReleaseResolutionError
        if name not in relevant_names:
            continue
        raw_url = asset.get("browser_download_url")
        expected_url = f"{_REPOSITORY_RELEASE_ROOT}/{tag}/{name}"
        if not isinstance(raw_url, str) or raw_url != expected_url or name in selected:
            raise ReleaseResolutionError
        selected[name] = URL(raw_url)

    apk_name = None
    required_names: frozenset[str] = frozenset()
    for candidate in candidates:
        names = frozenset({candidate, f"{candidate}.sha256", f"{candidate}.sha256.sig"})
        if names.issubset(selected):
            apk_name, required_names = candidate, names
            break
    if apk_name is None:
        raise ReleaseResolutionError
    selected = {
        name: url
        for name, url in selected.items()
        if name in renderer_names
        or name in required_names
        or name in descriptor_names
        or name in protocol_names
    }
    selected_descriptor_names = descriptor_names.intersection(selected)
    if selected_descriptor_names and selected_descriptor_names != descriptor_names:
        raise ReleaseResolutionError

    selected_protocol_names = protocol_names.intersection(selected)
    if selected_protocol_names and selected_protocol_names != protocol_names:
        raise ReleaseResolutionError

    if renderer_names.intersection(selected) and not renderer_names.issubset(selected):
        raise ReleaseResolutionError
    return tag, apk_name, selected


def _verify_detached_signature(payload: bytes, signature: bytes) -> None:
    """Authenticate exact release bytes with the public installer key."""
    if len(signature) != _RSA_SIGNATURE_BYTES:
        raise ReleaseResolutionError
    try:
        public_key = serialization.load_pem_public_key(_RELEASE_PUBLIC_KEY_PEM)
        if not isinstance(public_key, rsa.RSAPublicKey):
            raise ReleaseResolutionError
        public_key.verify(
            signature,
            payload,
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
    except ReleaseResolutionError:
        raise
    except (InvalidSignature, TypeError, ValueError) as err:
        raise ReleaseResolutionError from err


def _parse_checksum_record(checksum: bytes, apk_name: str) -> str:
    """Parse one canonical lowercase GNU sha256sum record for the exact APK."""
    pattern = re.compile(
        rb"([0-9a-f]{64})  " + re.escape(apk_name.encode("ascii")) + rb"\n"
    )
    match = pattern.fullmatch(checksum)
    if match is None:
        raise ReleaseResolutionError
    return match.group(1).decode("ascii")


def _bounded_integer(value: object, minimum: int, maximum: int) -> int:
    """Return a genuine JSON integer within the closed descriptor bound."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ReleaseResolutionError
    if not minimum <= value <= maximum:
        raise ReleaseResolutionError
    return value


def parse_protocol_metadata(
    body: bytes, signature: bytes
) -> dict[str, tuple[int, int]]:
    """Authenticate a closed canonical list of exact APK protocol ranges."""
    if len(body) > _MAX_PROTOCOL_METADATA_BYTES:
        raise ReleaseResolutionError
    _verify_detached_signature(body, signature)
    try:
        document: Any = json.loads(
            body.decode("ascii"),
            **strict_json_hooks(ReleaseResolutionError),
        )
    except (UnicodeDecodeError, ValueError, RecursionError) as err:
        raise ReleaseResolutionError from err
    if (
        not isinstance(document, dict)
        or document.keys() != _PROTOCOL_METADATA_FIELDS
        or document["schema"] not in PROTOCOL_METADATA_SCHEMAS
        or not isinstance(document["artifacts"], list)
        or len(document["artifacts"]) > _MAX_PROTOCOL_ARTIFACTS
    ):
        raise ReleaseResolutionError
    try:
        canonical = (
            json.dumps(
                document,
                ensure_ascii=True,
                allow_nan=False,
                separators=(",", ":"),
                sort_keys=True,
            )
            + "\n"
        ).encode("ascii")
    except (TypeError, ValueError, UnicodeEncodeError) as err:
        raise ReleaseResolutionError from err
    if body != canonical:
        raise ReleaseResolutionError
    ranges: dict[str, tuple[int, int]] = {}
    previous_sha = ""
    for entry in document["artifacts"]:
        if not isinstance(entry, dict) or entry.keys() != _PROTOCOL_ARTIFACT_FIELDS:
            raise ReleaseResolutionError
        sha256 = entry["apkSha256"]
        if (
            not isinstance(sha256, str)
            or _SHA256_PATTERN.fullmatch(sha256) is None
            or sha256 <= previous_sha
        ):
            raise ReleaseResolutionError
        minimum = _bounded_integer(entry["protocolMin"], 1, _MAX_ANDROID_VERSION_CODE)
        maximum = _bounded_integer(
            entry["protocolMax"], minimum, _MAX_ANDROID_VERSION_CODE
        )
        ranges[sha256] = (minimum, maximum)
        previous_sha = sha256
    return ranges


def _bind_release_protocol(
    artifact: ReleaseArtifact, ranges: dict[str, tuple[int, int]]
) -> ReleaseArtifact:
    """Require a signed range for the resolved artifact's exact checksum."""
    if artifact.sha256 not in ranges:
        raise ReleaseResolutionError
    minimum, maximum = ranges[artifact.sha256]
    return replace(artifact, protocol_min=minimum, protocol_max=maximum)


def _parse_install_descriptor(
    body: bytes,
    *,
    tag: str,
    apk_name: str,
    apk_sha256: str,
) -> InstallDescriptor:
    """Parse one canonical, closed and cross-bound signed v1 descriptor."""
    try:
        document: Any = json.loads(
            body.decode("utf-8"),
            **strict_json_hooks(ReleaseResolutionError),
        )
    except ReleaseResolutionError:
        raise
    except (
        UnicodeDecodeError,
        json.JSONDecodeError,
        RecursionError,
        TypeError,
        ValueError,
    ) as err:
        raise ReleaseResolutionError from err

    if not isinstance(document, dict) or document.keys() != _INSTALL_DESCRIPTOR_FIELDS:
        raise ReleaseResolutionError
    try:
        canonical = (
            json.dumps(
                document,
                ensure_ascii=True,
                allow_nan=False,
                separators=(",", ":"),
                sort_keys=True,
            )
            + "\n"
        ).encode("ascii")
    except (TypeError, ValueError, UnicodeEncodeError) as err:
        raise ReleaseResolutionError from err
    if body != canonical:
        raise ReleaseResolutionError

    version = tag.removeprefix("v")
    apk_size = _bounded_integer(document["apkSize"], 1, _MAX_APK_BYTES)
    version_code = _bounded_integer(
        document["versionCode"], 1, _MAX_ANDROID_VERSION_CODE
    )
    min_sdk = _bounded_integer(document["minSdk"], 1, _MAX_ANDROID_SDK)
    database_compatibility = document["databaseCompatibility"]
    supported_abis = document["supportedAbis"]
    apk_sha256_value = document["apkSha256"]
    if (
        document["schema"] not in INSTALL_DESCRIPTOR_SCHEMAS
        or document["releaseTag"] != tag
        or document["versionName"] != version
        or document["apkName"] != apk_name
        or not isinstance(apk_sha256_value, str)
        or apk_sha256_value != apk_sha256
        or _SHA256_PATTERN.fullmatch(apk_sha256_value) is None
        or document["packageId"] != PACKAGE_ID
        or document["signerCertificateSha256"] != _RELEASE_SIGNER_CERTIFICATE_SHA256
        or not isinstance(supported_abis, list)
        or tuple(supported_abis) != _SUPPORTED_ABIS
        or not database_range_valid(database_compatibility)
        or not is_launch_component(document["packageId"], document["launchComponent"])
    ):
        raise ReleaseResolutionError

    # The descriptor's own id and launcher are carried forward rather than
    # replaced by a constant, so every later stage installs, launches and
    # health-checks the package and classes this signed release actually ships.
    package_id: str = document["packageId"]
    return InstallDescriptor(
        schema=document["schema"],
        release_tag=tag,
        version_name=version,
        version_code=version_code,
        apk_name=apk_name,
        apk_size=apk_size,
        apk_sha256=apk_sha256,
        package_id=package_id,
        signer_certificate_sha256=_RELEASE_SIGNER_CERTIFICATE_SHA256,
        min_sdk=min_sdk,
        supported_abis=_SUPPORTED_ABIS,
        database_compatibility=database_compatibility,
        launch_component=document["launchComponent"],
    )


async def _async_authenticated_checksum(
    session: ClientSession, assets: dict[str, URL], apk_name: str
) -> tuple[str, bytes, bytes]:
    """Authenticate one APK's own checksum record and preserve its signed bytes."""
    checksum_name = f"{apk_name}.sha256"
    checksum = await _async_fetch_bounded(
        session,
        assets[checksum_name],
        _MAX_CHECKSUM_RESPONSE_BYTES,
        allow_release_redirects=True,
        headers=_ASSET_HEADERS,
    )
    signature = await _async_fetch_bounded(
        session,
        assets[f"{checksum_name}.sig"],
        _MAX_SIGNATURE_RESPONSE_BYTES,
        allow_release_redirects=True,
        headers=_ASSET_HEADERS,
    )
    _verify_detached_signature(checksum, signature)
    return _parse_checksum_record(checksum, apk_name), checksum, signature


async def _async_resolve_release(
    session: ClientSession,
    url: URL,
    *,
    expected_rc_tag: str | None = None,
    release_body: bytes | None = None,
) -> tuple[ReleaseArtifact, SignedReleaseMetadata | None]:
    """Share identical byte bounds, signatures and descriptor binding for both paths."""
    if release_body is None:
        release_body = await _async_fetch_bounded(
            session,
            url,
            _MAX_RELEASE_RESPONSE_BYTES,
            allow_release_redirects=False,
            headers=_API_HEADERS,
        )
    if len(release_body) > _MAX_RELEASE_RESPONSE_BYTES:
        raise ReleaseResolutionError
    tag, apk_name, assets = _parse_release_metadata(
        release_body, expected_rc_tag=expected_rc_tag
    )

    sha256, checksum, signature = await _async_authenticated_checksum(
        session, assets, apk_name
    )

    descriptor_name = release_descriptor_name(tag)
    descriptor: InstallDescriptor | None = None
    metadata: SignedReleaseMetadata | None = None
    if descriptor_name in assets:
        descriptor_body = await _async_fetch_bounded(
            session,
            assets[descriptor_name],
            _MAX_INSTALL_DESCRIPTOR_BYTES,
            allow_release_redirects=True,
            headers=_ASSET_HEADERS,
        )
        descriptor_signature = await _async_fetch_bounded(
            session,
            assets[f"{descriptor_name}.sig"],
            _MAX_SIGNATURE_RESPONSE_BYTES,
            allow_release_redirects=True,
            headers=_ASSET_HEADERS,
        )
        _verify_detached_signature(descriptor_body, descriptor_signature)
        descriptor = _parse_install_descriptor(
            descriptor_body,
            tag=tag,
            apk_name=apk_name,
            apk_sha256=sha256,
        )
        metadata = SignedReleaseMetadata(
            checksum=checksum,
            checksum_signature=signature,
            descriptor_bytes=descriptor_body,
            descriptor_signature=descriptor_signature,
        )

    artifact = ReleaseArtifact(
        tag=tag,
        version=tag.removeprefix("v"),
        apk_name=apk_name,
        apk_url=str(assets[apk_name]),
        sha256=sha256,
        descriptor=descriptor,
    )
    protocol_name = release_protocol_name(tag)
    if protocol_name in assets:
        protocol_body = await _async_fetch_bounded(
            session,
            assets[protocol_name],
            _MAX_PROTOCOL_METADATA_BYTES,
            allow_release_redirects=True,
            headers=_ASSET_HEADERS,
        )
        protocol_signature = await _async_fetch_bounded(
            session,
            assets[f"{protocol_name}.sig"],
            _MAX_SIGNATURE_RESPONSE_BYTES,
            allow_release_redirects=True,
            headers=_ASSET_HEADERS,
        )
        ranges = parse_protocol_metadata(protocol_body, protocol_signature)
        artifact = _bind_release_protocol(artifact, ranges)
    manifest_name = f"ha-paneld-{tag}-renderers.json"
    if manifest_name in assets:
        if descriptor is None:
            raise ReleaseResolutionError
        body = await _async_fetch_bounded(
            session,
            assets[manifest_name],
            _MAX_RENDERER_BYTES,
            allow_release_redirects=True,
            headers=_ASSET_HEADERS,
        )
        sig = await _async_fetch_bounded(
            session,
            assets[f"{manifest_name}.sig"],
            _MAX_SIGNATURE_RESPONSE_BYTES,
            allow_release_redirects=True,
            headers=_ASSET_HEADERS,
        )
        groups = parse_renderer_manifest(body, sig, "release", tag)
        if set(groups) != {sha256}:
            raise ReleaseResolutionError
        variants = renderer_variants(groups[sha256], descriptor)
        artifact = replace(
            artifact,
            variants=tuple(
                replace(
                    artifact,
                    apk_name=v["apkPath"],
                    apk_url=str(assets[v["apkPath"]]),
                    sha256=v["apkSha256"],
                    protocol_min=v["protocolMin"],
                    protocol_max=v["protocolMax"],
                    renderer_manifest=body,
                    renderer_signature=sig,
                    descriptor=replace(
                        descriptor,
                        apk_name=v["apkPath"],
                        apk_sha256=v["apkSha256"],
                        apk_size=v["apkSize"],
                        min_sdk=v["minSdk"],
                        supported_abis=(v["abi"],),
                    ),
                )
                for v in variants
            ),
        )
    return artifact, metadata


def parse_renderer_manifest(
    body: bytes, signature: bytes, channel: str, tag: str | None = None
) -> dict[str, dict[str, Any]]:
    """Validate the signed companion before looking up any default digest."""
    if len(body) > _MAX_RENDERER_BYTES:
        raise ReleaseResolutionError
    _verify_detached_signature(body, signature)
    try:
        doc = json.loads(
            body.decode("ascii"), **strict_json_hooks(ReleaseResolutionError)
        )
        canonical = (
            json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n"
        ).encode("ascii")
    except (ValueError, RecursionError) as err:
        raise ReleaseResolutionError from err
    if (
        body != canonical
        or not isinstance(doc, dict)
        or doc.keys() != {"schema", "channel", "builds"}
        or doc["schema"] != "panel-assistant-renderers-v1"
        or doc["channel"] != channel
        or not isinstance(doc["builds"], list)
        or len(doc["builds"]) > 500
    ):
        raise ReleaseResolutionError
    groups = {}
    seen: set[str] = set()
    for group in doc["builds"]:
        if (
            not isinstance(group, dict)
            or group.keys()
            != {
                "defaultSha256",
                "packageId",
                "versionCode",
                "versionName",
                "commit",
                "variants",
            }
            or group["packageId"] != PACKAGE_ID
            or not isinstance(group["commit"], str)
            or not re.fullmatch("[0-9a-f]{40}", group["commit"])
            or not isinstance(group["versionName"], str)
            or not _VERSION_NAME_PATTERN.fullmatch(group["versionName"])
            or not isinstance(group["variants"], list)
            or len(group["variants"]) != len(_SUPPORTED_ABIS)
        ):
            raise ReleaseResolutionError
        _bounded_integer(group["versionCode"], 1, _MAX_ANDROID_VERSION_CODE)
        digest = group["defaultSha256"]
        if (
            not isinstance(digest, str)
            or not _SHA256_PATTERN.fullmatch(digest)
            or digest in seen
        ):
            raise ReleaseResolutionError
        seen.add(digest)
        groups[digest] = group
        abis: set[str] = set()
        for item in group["variants"]:
            if (
                not isinstance(item, dict)
                or item.keys()
                != {
                    "renderer",
                    "abi",
                    "apkPath",
                    "apkSize",
                    "apkSha256",
                    "signerCertificateSha256",
                    "minSdk",
                    "protocolMin",
                    "protocolMax",
                }
                or item["renderer"] != "gecko"
                or item["abi"] not in _SUPPORTED_ABIS
                or item["abi"] in abis
                or item["signerCertificateSha256"] != _RELEASE_SIGNER_CERTIFICATE_SHA256
            ):
                raise ReleaseResolutionError
            abis.add(item["abi"])
            sha = item["apkSha256"]
            if (
                not isinstance(sha, str)
                or not _SHA256_PATTERN.fullmatch(sha)
                or sha in seen
            ):
                raise ReleaseResolutionError
            seen.add(sha)
            name = _gecko_name(tag, item["abi"]) if tag else f"apks/{sha}.apk"
            if item["apkPath"] != name:
                raise ReleaseResolutionError
            _bounded_integer(item["apkSize"], 1, _MAX_RENDERER_APK_BYTES)
            _bounded_integer(item["minSdk"], 1, _MAX_ANDROID_SDK)
            low = _bounded_integer(item["protocolMin"], 1, _MAX_ANDROID_VERSION_CODE)
            _bounded_integer(item["protocolMax"], low, _MAX_ANDROID_VERSION_CODE)
    return groups


def renderer_variants(
    group: dict[str, Any], default: InstallDescriptor
) -> tuple[dict[str, Any], ...]:
    """Bind the chosen signed group to the exact release descriptor."""
    if (
        group["versionName"] != default.version_name
        or group["versionCode"] != default.version_code
        or group["packageId"] != default.package_id
        or group["defaultSha256"] != default.apk_sha256
    ):
        raise ReleaseResolutionError
    return tuple(group["variants"])
