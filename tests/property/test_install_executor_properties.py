"""Property tests for the pure helpers of ``install_executor``.

Covers the receipt-derived rules the install worker, flow finalization and
entry recovery share: the installed-app health predicate, the execution id,
the descriptor and download URL rebuilt from a receipt, the staging slot
check, the ADB preflight and local artifact admission checks, and the mapping
from adb or custody errors to stable result codes and subcodes.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from yarl import URL

from custom_components.panel_assistant import install_executor as ex
from custom_components.panel_assistant.adb_protocol import (
    AdbInstallTarget,
    AdbPreflight,
    AdbRootMode,
    InstallAdbError,
    InstallAdbErrorCode,
)
from custom_components.panel_assistant.app_identity import (
    LEGACY_PACKAGE_ID,
    PACKAGE_ID,
)
from custom_components.panel_assistant.install_artifacts import (
    ArtifactCustodyError,
    ArtifactErrorCode,
)
from custom_components.panel_assistant.install_artifacts import (
    InstallArtifact as CustodiedArtifact,
)
from custom_components.panel_assistant.install_receipt import InstallResultCode

_text = st.text(
    alphabet=st.characters(min_codepoint=33, max_codepoint=126), min_size=1, max_size=12
)
_apk_names = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._-]{0,20}\.apk", fullmatch=True)
_hex32 = st.binary(min_size=16, max_size=16).map(bytes.hex)
_hex64 = st.binary(min_size=32, max_size=32).map(bytes.hex)
_versions = st.from_regex(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}", fullmatch=True)
_packages = st.sampled_from([PACKAGE_ID, LEGACY_PACKAGE_ID])
_codes = st.integers(min_value=1, max_value=2_000_000_000)
_feed_tags = st.builds(
    lambda n, suffix: f"build-{n}{suffix}",
    st.integers(1, 99999),
    st.sampled_from(["", "-successor"]),
)
_release_tags = st.from_regex(
    r"v[0-9]{1,2}\.[0-9]{1,2}\.[0-9]{1,2}(-rc[0-9])?", fullmatch=True
)


def _artifact(**over):
    base = {
        "descriptor_schema": "schema-1",
        "release_tag": "v1.0.0",
        "version_name": "1.0.0",
        "version_code": 100,
        "apk_name": "panel.apk",
        "apk_sha256": "a" * 64,
        "apk_size": 1234,
        "package_id": PACKAGE_ID,
        "signer_certificate_sha256": "b" * 64,
        "min_sdk": 26,
        "supported_abis": ("arm64-v8a",),
        "database_compatibility": "compat-1",
        "launch_component": "pkg/.Main",
        "protocol_min": 4,
        "protocol_max": 5,
        "prerelease_opt_in": False,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _receipt(artifact=None, job_id="0" * 32, plan="1" * 64, **over):
    return SimpleNamespace(
        job_id=job_id,
        plan_sha256=plan,
        artifact=artifact or _artifact(),
        **over,
    )


@given(
    version=_versions,
    other=_versions,
    package_id=_packages,
    reported=st.one_of(st.none(), _packages, _text),
)
def test_health_matches_only_the_installed_version_and_identity(
    version, other, package_id, reported
) -> None:
    """health_is_installed_app needs the receipt's version and application id.

    Promised in install_executor.health_is_installed_app: the version alone is
    not enough, and a reply that omits the application id is never accepted
    for the successor app.
    """
    installed = SimpleNamespace(version_name=version, package_id=package_id)
    health = SimpleNamespace(version=version, package=reported)
    result = ex.health_is_installed_app(health, installed)
    if reported == package_id:
        assert result is True
    elif package_id == PACKAGE_ID:
        assert result is False
    wrong_version = SimpleNamespace(version=other, package=package_id)
    assert ex.health_is_installed_app(wrong_version, installed) is (other == version)


@given(job=_hex32, plan=_hex64, job2=_hex32, plan2=_hex64, extra=st.integers(0, 50))
def test_execution_id_depends_only_on_job_and_plan(
    job, plan, job2, plan2, extra
) -> None:
    """_execution_id is a stable 32-hex name for one (job, plan) pair.

    Promised by its use in async_get_install_executor and the frozen
    execution: custody files are matched to receipts across revisions, so
    other receipt fields must not change it and distinct pairs must differ.
    """
    first = ex._execution_id(_receipt(job_id=job, plan=plan, revision=1))
    again = ex._execution_id(_receipt(job_id=job, plan=plan, revision=extra + 2))
    assert first == again
    assert len(first) == 32
    assert set(first) <= set("0123456789abcdef")
    assume((job, plan) != (job2, plan2))
    assert ex._execution_id(_receipt(job_id=job2, plan=plan2)) != first


@given(
    tag=st.one_of(_feed_tags, _release_tags),
    name=_text,
    version=_versions,
    code=_codes,
    size=st.integers(0, 10**9),
    abis=st.lists(_text, max_size=3).map(tuple),
    package_id=_packages,
)
def test_descriptor_and_release_mirror_the_receipt_artifact(
    tag, name, version, code, size, abis, package_id
) -> None:
    """_descriptor and _frozen_execution carry every receipt fact unchanged.

    Promised by _frozen_execution's role: runtime forms are reconstructed
    solely from the receipt, so the descriptor must equal the stored facts.
    """
    art = _artifact(
        release_tag=tag,
        apk_name=name,
        version_name=version,
        version_code=code,
        apk_size=size,
        supported_abis=abis,
        package_id=package_id,
    )
    descriptor = ex._descriptor(art)
    assert descriptor.schema == art.descriptor_schema
    assert descriptor.release_tag == tag
    assert descriptor.apk_name == name
    assert descriptor.version_name == version
    assert descriptor.version_code == code
    assert descriptor.apk_size == size
    assert descriptor.apk_sha256 == art.apk_sha256
    assert descriptor.package_id == package_id
    assert descriptor.signer_certificate_sha256 == art.signer_certificate_sha256
    assert descriptor.min_sdk == art.min_sdk
    assert descriptor.supported_abis == abis
    assert descriptor.database_compatibility == art.database_compatibility
    assert descriptor.launch_component == art.launch_component


@given(
    tag=_feed_tags,
    name=_apk_names,
    feed=st.sampled_from(["http://192.168.1.5:8080/", "http://192.168.1.5/feed/"]),
)
def test_feed_build_url_comes_from_the_feed_or_is_empty(tag, name, feed) -> None:
    """A feed build is fetched from the configured feed, never from releases.

    Promised in install_executor._apk_url: with no feed the empty URL is
    returned so custody refuses it rather than fetching from anywhere else.
    """
    receipt = _receipt(_artifact(release_tag=tag, apk_name=name))
    assert ex._apk_url(receipt, None) == ""
    url = ex._apk_url(receipt, URL(feed))
    assert url.startswith(feed)
    assert url.endswith(f"apks/{name}")
    assert ex._RELEASE_DOWNLOAD_ROOT not in url


@given(tag=_release_tags, name=_apk_names, with_feed=st.booleans())
def test_release_url_ignores_the_feed(tag, name, with_feed) -> None:
    """A release build always downloads from the release root, feed or not.

    Promised in install_executor._apk_url: the URL is rebuilt from the receipt.
    """
    receipt = _receipt(_artifact(release_tag=tag, apk_name=name))
    feed = URL("http://192.168.1.5:8080/") if with_feed else None
    assert ex._apk_url(receipt, feed) == f"{ex._RELEASE_DOWNLOAD_ROOT}/{tag}/{name}"


@given(
    size=st.integers(0, 10**9),
    sha=_hex64,
    other_size=st.integers(0, 10**9),
    other_sha=_hex64,
    job=_hex32,
)
def test_staged_slot_is_fixed_and_checked_exactly(
    size, sha, other_size, other_sha, job
) -> None:
    """_require_staged accepts exactly the slot built for the artifact.

    Promised by the staging-slot comment in install_executor: one fixed
    device-local slot, so the path is independent of the job, and a staged
    file with a different size, digest, path or id is refused.
    """
    art = _artifact(apk_size=size, apk_sha256=sha)
    staged = ex._staged(art)
    assert staged.remote_path.startswith(ex._REMOTE_STAGING_PREFIX)
    assert staged.apk_size == size and staged.apk_sha256 == sha
    assert ex._staged(_artifact(apk_size=size, apk_sha256=sha, apk_name="x")) == staged
    ex._require_staged(staged, art)
    for bad in (
        type(staged)(staged.job_id, staged.remote_path, other_size, sha),
        type(staged)(staged.job_id, staged.remote_path, size, other_sha),
        type(staged)(job, staged.remote_path, size, sha),
        type(staged)(staged.job_id, staged.remote_path + "x", size, sha),
    ):
        if bad == staged:
            continue
        with pytest.raises(InstallAdbError) as err:
            ex._require_staged(bad, art)
        assert err.value.code is InstallAdbErrorCode.STAGE_VERIFICATION_FAILED


_identity = st.tuples(_text, _text, _text, st.integers(1, 40))


@given(
    ident=_identity,
    root=st.sampled_from(list(AdbRootMode)),
    other=_identity,
    installed=st.booleans(),
)
def test_preflight_requires_the_same_device_and_a_known_root_mode(
    ident, root, other, installed
) -> None:
    """_require_preflight passes only for the approved device in a known mode.

    Promised in install_executor._require_preflight and adb_protocol's
    same_physical_target: serial, model, ABI and SDK must all match.
    """
    target = AdbInstallTarget("192.168.1.9", *ident)
    seen = AdbPreflight(*ident, root, installed)
    ex._require_preflight(seen, target)
    assume(other != ident)
    moved = AdbPreflight(*other, root)
    with pytest.raises(InstallAdbError) as err:
        ex._require_preflight(moved, target)
    assert err.value.code is InstallAdbErrorCode.TARGET_CHANGED
    with pytest.raises(InstallAdbError):
        ex._require_preflight(SimpleNamespace(**vars_of(seen)), target)


def vars_of(preflight):
    return {
        "serial": preflight.serial,
        "model": preflight.model,
        "primary_abi": preflight.primary_abi,
        "android_sdk": preflight.android_sdk,
        "root_mode": preflight.root_mode,
    }


@given(
    execution=_hex32,
    size=st.integers(1, 10**9),
    sha=_hex64,
    other_id=_hex32,
    other_size=st.integers(1, 10**9),
    other_sha=_hex64,
    path=_text,
)
def test_local_artifact_must_match_job_size_and_digest(
    execution, size, sha, other_id, other_size, other_sha, path
) -> None:
    """_require_local_artifact refuses any custody file that is not this job's.

    Promised in install_executor._require_local_artifact: the ready file must
    carry this execution id, the receipt's size and digest and a real path.
    """
    art = _artifact(apk_size=size, apk_sha256=sha)

    def local(job=execution, sz=size, digest=sha, p=path):
        return CustodiedArtifact(job_id=job, path=p, size=sz, sha256=digest)

    ex._require_local_artifact(local(), execution, art)
    bad = [
        local(job=other_id) if other_id != execution else None,
        local(sz=other_size) if other_size != size else None,
        local(digest=other_sha) if other_sha != sha else None,
        local(p=""),
    ]
    for item in bad:
        if item is None:
            continue
        with pytest.raises(ArtifactCustodyError) as err:
            ex._require_local_artifact(item, execution, art)
        assert err.value.code is ArtifactErrorCode.READY_INVALID


@given(
    adb=st.sampled_from(list(InstallAdbErrorCode)),
    art=st.sampled_from(list(ArtifactErrorCode)),
)
def test_error_mappings_are_total_and_subcodes_are_namespaced(adb, art) -> None:
    """Every error maps to a result code and a subcode naming its source.

    Promised by InstallResultCode ("privacy-safe terminal outcomes") and
    _result_subcode: the subcode is prefixed by the error family and carries
    the stable code value, never raw text.
    """
    adb_error = InstallAdbError(adb)
    art_error = ArtifactCustodyError(art)
    assert ex._preflight_result(adb_error) in {
        InstallResultCode.PREFLIGHT_REJECTED,
        InstallResultCode.TRANSPORT_FAILED,
    }
    assert ex._stage_result(adb_error) in {
        InstallResultCode.ARTIFACT_REJECTED,
        InstallResultCode.TRANSPORT_FAILED,
    }
    assert ex._cleanup_result(adb_error) in {
        InstallResultCode.AMBIGUOUS_MUTATION,
        InstallResultCode.VERIFICATION_REQUIRED,
    }
    assert ex._artifact_result(art_error) in {
        InstallResultCode.ARTIFACT_REJECTED,
        InstallResultCode.TRANSPORT_FAILED,
    }
    assert ex._result_subcode(adb_error) == f"adb:{adb.value}"
    assert ex._result_subcode(art_error) == f"artifact:{art.value}"
    assert (ex._cleanup_result(adb_error) is InstallResultCode.AMBIGUOUS_MUTATION) == (
        adb is InstallAdbErrorCode.CLEANUP_AMBIGUOUS
    )


@given(
    deferred=st.booleans(),
    home_ui=st.one_of(
        st.none(),
        st.fixed_dictionaries(
            {"state": st.sampled_from(["blocked", "ready", "other"])}
        ),
        st.just({}),
    ),
)
def test_setup_screen_hidden_needs_deferred_claim_and_blocked_home(
    deferred, home_ui
) -> None:
    """Only a deferred HOME claim with a blocked home screen counts as hidden.

    Promised in install_executor._setup_screen_hidden: a claimed HOME keeps
    the strict proof.
    """
    status = SimpleNamespace(home_ui=home_ui)
    expected = deferred and home_ui is not None and home_ui.get("state") == "blocked"
    assert ex._setup_screen_hidden(status, deferred) is expected
    if not deferred:
        assert ex._setup_screen_hidden(status, False) is False


@settings(max_examples=20)
@given(mode=st.sampled_from(list(AdbRootMode)))
def test_root_mode_round_trips_the_stored_value(mode) -> None:
    """_root_mode returns the mode stored in the receipt, refusing the unknown.

    Promised in install_executor._root_mode: a missing or unrecognised stored
    mode is a store error, never a guess.
    """
    assert ex._root_mode(SimpleNamespace(preflight_root_mode=mode.value)) is mode
    with pytest.raises(ex.InstallJobStoreError):
        ex._root_mode(SimpleNamespace(preflight_root_mode=None))
    with pytest.raises(ex.InstallJobStoreError):
        ex._root_mode(SimpleNamespace(preflight_root_mode=mode.value + "_x"))


@given(code=st.sampled_from(list(InstallAdbErrorCode)))
def test_adb_failures_split_into_rejection_and_transport(code) -> None:
    """Target and artifact refusals are rejections; the rest are transport.

    Promised by _preflight_result and _stage_result: a changed, incompatible,
    unclean or ambiguous-root target is a preflight rejection, an invalid or
    unsafe or occupied staging request is an artifact rejection, and an
    unreachable or unauthorized panel is only a transport failure.
    """
    error = InstallAdbError(code)
    preflight_rejected = {
        InstallAdbErrorCode.TARGET_CHANGED,
        InstallAdbErrorCode.TARGET_INCOMPATIBLE,
        InstallAdbErrorCode.TARGET_NOT_CLEAN,
        InstallAdbErrorCode.ROOT_STATE_AMBIGUOUS,
    }
    stage_rejected = {
        InstallAdbErrorCode.INVALID_REQUEST,
        InstallAdbErrorCode.LOCAL_ARTIFACT_INVALID,
        InstallAdbErrorCode.FILESYNC_UNSAFE,
        InstallAdbErrorCode.STAGING_PATH_OCCUPIED,
    }
    assert (ex._preflight_result(error) is InstallResultCode.PREFLIGHT_REJECTED) == (
        code in preflight_rejected
    )
    assert (ex._stage_result(error) is InstallResultCode.ARTIFACT_REJECTED) == (
        code in stage_rejected
    )
    if code in {
        InstallAdbErrorCode.TARGET_UNREACHABLE,
        InstallAdbErrorCode.AUTHORIZATION_REQUIRED,
    }:
        assert ex._preflight_result(error) is InstallResultCode.TRANSPORT_FAILED
        assert ex._stage_result(error) is InstallResultCode.TRANSPORT_FAILED
