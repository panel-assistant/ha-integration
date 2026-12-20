"""Drive both authenticated source resolvers with disposable signatures."""

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from yarl import URL

from custom_components.panel_assistant import build_feed, release

from . import test_build_feed as feed
from . import test_release as stable
from .http_fakes import FakeResponse, FakeSession
from .test_build_feed import sign as sign
from .test_build_feed import signing_key as signing_key


def _manifest(public: bool = False) -> dict[str, Any]:
    base = stable._descriptor_document() if public else feed._build_entry(771)
    return {
        "schema": "panel-assistant-renderers-v1",
        "channel": "release" if public else "maintainer",
        "builds": [
            {
                "defaultSha256": base["apkSha256"],
                "packageId": base["packageId"],
                "versionCode": base["versionCode"],
                "versionName": base["versionName"],
                "commit": feed._build_entry(771)["commit"],
                "variants": [
                    {
                        "renderer": "gecko",
                        "abi": abi,
                        "apkPath": f"ha-paneld-v1.2.3-{abi}.gecko.bin"
                        if public
                        else f"apks/{feed._sha(i)}.apk",
                        "apkSize": 220_000_000,
                        "apkSha256": feed._sha(i),
                        "signerCertificateSha256": feed.SIGNER,
                        "minSdk": 26,
                        "protocolMin": 2,
                        "protocolMax": 3,
                    }
                    for i, abi in enumerate(base["supportedAbis"])
                ],
            }
        ],
    }


def _add(
    responses: dict[str, FakeResponse],
    url: URL,
    body: bytes,
    signer: Callable[[bytes], bytes],
) -> None:
    responses[str(url)] = FakeResponse(200, body, url)
    responses[f"{url}.sig"] = FakeResponse(200, signer(body), URL(f"{url}.sig"))


@pytest.mark.parametrize(
    "fault",
    [
        "valid",
        "absent",
        "bad_signature",
        "wrong_commit",
        "wrong_version",
        "duplicate_abi",
        "oversize",
        "path",
        "protocol",
        "channel",
    ],
)
async def test_companion_feed(sign: Callable[[bytes], bytes], fault: str) -> None:
    responses: dict[str, FakeResponse] = {}
    _add(responses, feed.FEED_URL, feed._canonical(feed._feed()), sign)
    _add(
        responses,
        feed.PROTOCOL_URL,
        feed._canonical(
            {
                "schema": "io.github.maxlyth.hapaneld.protocol.v1",
                "artifacts": [
                    {"apkSha256": feed._sha(771), "protocolMin": 2, "protocolMax": 3}
                ],
            }
        ),
        sign,
    )
    url = feed.FEED_URL.with_name("renderers.json")
    doc = _manifest()
    group = doc["builds"][0]
    first = group["variants"][0]
    if fault == "wrong_commit":
        group["commit"] = "f" * 40
    if fault == "wrong_version":
        group["versionCode"] = 773
    if fault == "duplicate_abi":
        first["abi"] = "armeabi-v7a"
    if fault == "oversize":
        first["apkSize"] = 256 * 1024 * 1024 + 1
    if fault == "path":
        first["apkPath"] = "../other.apk"
    if fault == "protocol":
        first["protocolMin"] = 4
    if fault == "channel":
        doc["channel"] = "beta"
    body = feed._canonical(doc)
    _add(responses, url, body, sign)
    if fault == "absent":
        responses[str(url)] = FakeResponse(404, b"", url)
    if fault == "bad_signature":
        responses[str(url)] = FakeResponse(200, body + b" ", url)
    session = FakeSession(responses)
    request = build_feed.async_fetch_build_feed(session, feed.FEED_URL, renderers=True)  # type: ignore[arg-type]
    if fault not in ("valid", "absent"):
        with pytest.raises(build_feed.BuildFeedError):
            await request
        return
    result = await request
    selected = result.find(771)
    assert selected and result.newest() != selected
    assert not result.builds[0].variants
    if fault == "absent":
        assert not selected.variants
        return
    assert len(selected.variants) == 2
    for candidate in selected.variants:
        assert result.contains(candidate)
        variant = build_feed.feed_release_artifact(candidate)
        assert variant.renderer_manifest == body
        assert variant.renderer == "gecko"
        assert release.install_descriptor_valid(variant.descriptor)
        assert variant.apk_url == str(
            feed.FEED_URL.join(URL(f"apks/{variant.sha256}.apk"))
        )


async def test_public_manifest(sign: Callable[[bytes], bytes]) -> None:
    responses: dict[str, FakeResponse] = {}
    doc = stable._release_document(include_descriptor=True)
    _add(responses, URL(stable._CHECKSUM_URL), stable._CHECKSUM, sign)
    _add(responses, URL(stable._DESCRIPTOR_URL), stable._canonical_descriptor(), sign)
    url = URL(stable._APK_URL).with_name("ha-paneld-v1.2.3-renderers.json")
    manifest = _manifest(public=True)
    _add(responses, url, feed._canonical(manifest), sign)
    names = [v["apkPath"] for v in manifest["builds"][0]["variants"]]
    for name in [url.name, f"{url.name}.sig", *names]:
        doc["assets"].append(
            {"name": name, "browser_download_url": str(url.with_name(name))}
        )
    session = FakeSession(responses)
    artifact, _ = await release._async_resolve_release(
        session,  # type: ignore[arg-type]
        url,
        release_body=feed._canonical(doc),
    )
    assert artifact.sha256 == stable._SHA256
    assert [v.apk_name for v in artifact.variants] == names
    descriptor = artifact.variants[0].descriptor
    assert descriptor and release.install_descriptor_valid(descriptor)
    assert not release.install_descriptor_valid(replace(descriptor, apk_name=names[1]))
    assert not release.install_descriptor_valid(
        replace(descriptor, supported_abis=release._SUPPORTED_ABIS)
    )
