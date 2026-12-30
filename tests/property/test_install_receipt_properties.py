"""Property tests for the install receipt codec in ``panel_assistant.install_receipt``.

Covers the rules the module promises: a valid receipt survives serialise then
parse unchanged (and through JSON text); parsing refuses malformed documents
with the store error only and never alters its input; the plan digest is
deterministic, bound to every frozen input and sensitive to the schema name;
the field validators accept exactly what they document; and the cross-field
invariants (timestamps, attempt counter, APK size, phase and result code) are
enforced on load. No Home Assistant instance is needed.
"""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.app_identity import INSTALL_PLAN_SCHEMAS
from custom_components.panel_assistant.install_receipt import (
    _ARTIFACT_REQUIRED_PHASES,
    _FAILURE_CODES,
    _PREFLIGHT_ROOT_MODE_FORBIDDEN_PHASES,
    _PREFLIGHT_ROOT_MODE_REQUIRED_PHASES,
    _PREFLIGHT_ROOT_MODES,
    _RECOVERY_CODES,
    _TERMINAL_PHASES,
    InstallArtifact,
    InstallJobReceipt,
    InstallJobStoreError,
    InstallPhase,
    InstallResultCode,
    InstallTarget,
    _integer,
    _is_config_entry_id,
    _parse_receipt,
    _safe_text,
    _serialize_receipt,
    _timestamp,
    install_plan_sha256,
)

SHA = "a" * 64
BASE_TIME = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
HEX = "0123456789abcdef"

json_values = st.recursive(
    st.none() | st.booleans() | st.integers(-(2**70), 2**70) | st.text(max_size=12),
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.dictionaries(st.text(max_size=8), inner, max_size=3)
    ),
    max_leaves=6,
)


def make_artifact(
    apk_size: int = 12_345,
    version_code: int = 100,
    protocol: tuple[int, int] | None = None,
    prerelease_opt_in: bool = False,
) -> InstallArtifact:
    """Return a descriptor that the release rules accept."""
    return InstallArtifact(
        descriptor_schema="io.github.maxlyth.hapaneld.install.v1",
        release_tag="v0.1.0",
        version_name="0.1.0",
        version_code=version_code,
        apk_name="ha-paneld-v0.1.0-manual-setup-required.apk",
        apk_sha256=SHA,
        apk_size=apk_size,
        package_id="io.github.maxlyth.hapaneld",
        signer_certificate_sha256=(
            "ac6193307fb0b70113aae205d7549406f96e063bc5491b67b1d5694a34b0e339"
        ),
        min_sdk=26,
        supported_abis=("arm64-v8a", "armeabi-v7a"),
        database_compatibility="hapaneld-db:v1:ha-paneld.db:1:14",
        launch_component="io.github.maxlyth.hapaneld/.MainActivity",
        protocol_min=None if protocol is None else protocol[0],
        protocol_max=None if protocol is None else protocol[1],
        prerelease_opt_in=prerelease_opt_in,
    )


def make_target(serial: str = "SERIAL-1", sdk: int = 34) -> InstallTarget:
    return InstallTarget(
        address="panel.local",
        pinned_address="192.168.1.23",
        adb_serial=serial,
        model="Test Panel",
        primary_abi="arm64-v8a",
        android_sdk=sdk,
    )


artifacts = st.builds(
    make_artifact,
    apk_size=st.integers(1, 64 * 1024 * 1024),
    version_code=st.integers(1, 2**31 - 1),
    protocol=st.none()
    | st.integers(1, 2**31 - 1).flatmap(
        lambda low: st.tuples(st.just(low), st.integers(low, 2**31 - 1))
    ),
    prerelease_opt_in=st.booleans(),
)
targets = st.builds(
    make_target,
    serial=st.text(alphabet="ABCabc019._:-", min_size=1, max_size=128),
    sdk=st.integers(26, 99),
)
credentials = st.text(alphabet=HEX, min_size=64, max_size=64)
entry_ids = st.text(alphabet=HEX, min_size=32, max_size=32)


@st.composite
def receipts(draw: st.DrawFn) -> InstallJobReceipt:
    """Build a receipt that satisfies every load-time invariant."""
    phase = draw(st.sampled_from(list(InstallPhase)))
    artifact = draw(artifacts)
    target = draw(targets)
    credential = draw(credentials)
    generation = draw(st.integers(0, 32))
    created = BASE_TIME + timedelta(seconds=draw(st.integers(0, 10**6)))
    updated = created + timedelta(seconds=draw(st.integers(0, 10**5)))
    healthy = phase in {InstallPhase.HEALTHY_UNCLAIMED, InstallPhase.CONSUMED}
    health = None
    if healthy:
        span = int((updated - created).total_seconds())
        health = (created + timedelta(seconds=draw(st.integers(0, span)))).isoformat()
    if phase in _PREFLIGHT_ROOT_MODE_REQUIRED_PHASES:
        mode = draw(st.sampled_from(sorted(_PREFLIGHT_ROOT_MODES)))
    elif phase in _PREFLIGHT_ROOT_MODE_FORBIDDEN_PHASES:
        mode = None
    else:
        mode = draw(st.none() | st.sampled_from(sorted(_PREFLIGHT_ROOT_MODES)))
    if phase in _ARTIFACT_REQUIRED_PHASES:
        actual = artifact.apk_size
    elif phase in _TERMINAL_PHASES:
        actual = draw(st.none() | st.just(artifact.apk_size))
    else:
        actual = None
    cancel = draw(st.booleans())
    code = None
    entry = None
    if phase is InstallPhase.CONSUMED:
        code = InstallResultCode.ENTRY_CREATED
        entry = draw(entry_ids)
    elif phase is InstallPhase.CANCELLED:
        code = draw(
            st.sampled_from(
                [
                    InstallResultCode.CANCELLED_BY_USER,
                    InstallResultCode.CANCELLED_AFTER_STAGING_CLEANUP,
                ]
            )
        )
        cancel = True
    elif phase is InstallPhase.FAILED:
        code = draw(st.sampled_from(sorted(_FAILURE_CODES)))
    elif phase is InstallPhase.RECOVERY_REQUIRED:
        code = draw(st.sampled_from(sorted(_RECOVERY_CODES)))
    return InstallJobReceipt(
        job_id=draw(entry_ids),
        revision=generation + draw(st.integers(0, 10**6)),
        executor_generation=generation,
        created_at=created.isoformat(),
        updated_at=updated.isoformat(),
        phase=phase,
        cancel_requested=cancel,
        attempt=generation,
        target=target,
        artifact=artifact,
        plan_sha256=install_plan_sha256(target, artifact, credential),
        adb_credential_id=credential,
        preflight_root_mode=mode,
        actual_apk_bytes=actual,
        health_checked_at=health,
        result_code=code,
        consumed_entry_id=entry,
        home_launcher=draw(st.sampled_from([None, "cloud.shelly.stargate"])),
        display_settled=draw(st.booleans()),
    )


@given(receipts())
def test_serialised_receipt_parses_back_unchanged(receipt: InstallJobReceipt) -> None:
    """Round trip: ``_parse_receipt(_serialize_receipt(r)) == r`` for a valid receipt.

    Promised by the one-receipt codec in ``install_receipt`` (module docstring);
    the failure detail is deliberately kept out of the primary document.
    """
    assert _parse_receipt(_serialize_receipt(receipt)) == receipt


@given(receipts())
def test_serialised_receipt_survives_json_text(receipt: InstallJobReceipt) -> None:
    """The document is plain JSON: text round trip parses to the same receipt.

    Promised by ``_serialize_receipt`` (a dict of JSON types) as stored durably.
    """
    document = _serialize_receipt(receipt)
    assert _parse_receipt(json.loads(json.dumps(document))) == receipt


@given(receipts())
def test_serialise_is_stable_after_parse(receipt: InstallJobReceipt) -> None:
    """Idempotence: serialising a parsed document returns the document."""
    document = _serialize_receipt(receipt)
    assert _serialize_receipt(_parse_receipt(document)) == document


@given(receipts(), st.data())
def test_malformed_document_is_refused_or_normalised_and_input_untouched(
    receipt: InstallJobReceipt, data: st.DataObject
) -> None:
    """Loading either returns a receipt or raises the store error; input unchanged.

    Promised by ``_parse_receipt``: every refusal is ``InstallJobStoreError``
    (one bad record must not escape as another exception), and a parsed
    document re-serialises to itself.
    """
    document = _serialize_receipt(receipt)
    key = data.draw(st.sampled_from(sorted(document)))
    document[key] = data.draw(json_values)
    before = copy.deepcopy(document)
    try:
        parsed = _parse_receipt(document)
    except InstallJobStoreError:
        pass
    else:
        assert _serialize_receipt(parsed) == document
    assert document == before


@given(receipts(), st.data())
def test_missing_or_extra_keys_are_refused(
    receipt: InstallJobReceipt, data: st.DataObject
) -> None:
    """A document with a required key missing or an unknown key added is refused.

    Promised by the exact key-set check in ``_parse_receipt``.
    """
    document = _serialize_receipt(receipt)
    required = sorted(
        set(document)
        - {
            "display_settled",
            "home_claim_deferred",
            "home_launcher",
            "installed_by_job",
        }
    )
    missing = dict(document)
    del missing[data.draw(st.sampled_from(required))]
    with pytest.raises(InstallJobStoreError):
        _parse_receipt(missing)
    with pytest.raises(InstallJobStoreError):
        _parse_receipt({**document, "unexpected_extra_key": 1})


@given(json_values)
def test_arbitrary_values_only_raise_the_store_error(value: object) -> None:
    """Whatever JSON a corrupt store holds, parsing refuses with the store error."""
    with pytest.raises(InstallJobStoreError):
        _parse_receipt(value)


@given(targets, artifacts, credentials)
def test_plan_digest_is_deterministic_lowercase_sha256(
    target: InstallTarget, artifact: InstallArtifact, credential: str
) -> None:
    """The digest is a 64 character lowercase hex string and repeatable.

    Promised by ``install_plan_sha256``: one canonical digest of the inputs.
    """
    first = install_plan_sha256(target, artifact, credential)
    assert first == install_plan_sha256(target, artifact, credential)
    assert len(first) == 64
    assert set(first) <= set(HEX)


@given(targets, artifacts, credentials, credentials)
def test_plan_digest_binds_credential_target_and_artifact(
    target: InstallTarget,
    artifact: InstallArtifact,
    credential: str,
    other_credential: str,
) -> None:
    """Changing any frozen mutation input changes the digest.

    Promised by ``install_plan_sha256``: it binds "every frozen mutation input".
    """
    base = install_plan_sha256(target, artifact, credential)
    if other_credential != credential:
        assert install_plan_sha256(target, artifact, other_credential) != base
    other_target = replace(target, adb_serial=target.adb_serial + "x")
    assert install_plan_sha256(other_target, artifact, credential) != base
    resized = replace(artifact, apk_size=artifact.apk_size % (64 * 1024 * 1024) + 1)
    if resized != artifact:
        assert install_plan_sha256(target, resized, credential) != base
    flipped = replace(artifact, prerelease_opt_in=not artifact.prerelease_opt_in)
    assert install_plan_sha256(target, flipped, credential) != base


@given(targets, artifacts, credentials)
def test_plan_digest_differs_between_schema_names(
    target: InstallTarget, artifact: InstallArtifact, credential: str
) -> None:
    """Each accepted plan schema name yields its own digest.

    Promised by the ``schema`` argument and the legacy-name note in
    ``install_plan_sha256``: a receipt is checked against every accepted name.
    """
    digests = {
        install_plan_sha256(target, artifact, credential, schema)
        for schema in INSTALL_PLAN_SCHEMAS
    }
    assert len(digests) == len(INSTALL_PLAN_SCHEMAS)


@given(targets, artifacts, credentials)
def test_plan_digest_ignores_absent_optional_fields_only_when_unset(
    target: InstallTarget, artifact: InstallArtifact, credential: str
) -> None:
    """A descriptor with no protocol proof hashes as before; a proof changes it.

    Promised by ``_artifact_document``: historical plan hashes are preserved
    when no range proof was recorded.
    """
    bare = replace(artifact, protocol_min=None, protocol_max=None)
    proven = replace(artifact, protocol_min=1, protocol_max=1)
    assert install_plan_sha256(target, bare, credential) != install_plan_sha256(
        target, proven, credential
    )


@given(
    st.text(alphabet=st.sampled_from(list("ab Z\t\n\x7f\x1f\u00a0")), max_size=140),
    st.integers(1, 140),
)
def test_safe_text_accepts_exactly_trimmed_printable_text_within_bound(
    text: str, maximum: int
) -> None:
    """``_safe_text`` accepts only non-empty, trimmed, control-free text in bound."""
    acceptable = (
        bool(text)
        and text == text.strip()
        and len(text) <= maximum
        and all(ord(c) >= 32 and ord(c) != 127 for c in text)
    )
    if acceptable:
        assert _safe_text(text, maximum) == text
    else:
        with pytest.raises(InstallJobStoreError):
            _safe_text(text, maximum)


@given(
    st.one_of(st.integers(-(2**40), 2**40), st.booleans(), st.floats(), st.text()),
    st.integers(-10, 10),
    st.integers(0, 20),
)
def test_integer_accepts_only_true_ints_in_range(
    value: object, minimum: int, span: int
) -> None:
    """``_integer`` refuses booleans, non-integers and out-of-range numbers."""
    maximum = minimum + span
    if type(value) is int and minimum <= value <= maximum:
        assert _integer(value, minimum, maximum) == value
    else:
        with pytest.raises(InstallJobStoreError):
            _integer(value, minimum, maximum)


@given(
    st.datetimes(min_value=datetime(2000, 1, 1), max_value=datetime(2100, 1, 1)),
    st.sampled_from([0, 1, -1]),
)
def test_timestamp_accepts_only_whole_second_utc_text(
    moment: datetime, mode: int
) -> None:
    """A stored time is whole-second ISO text in UTC; anything else is refused.

    Promised by ``_timestamp``: parsed zone must be UTC and the text must be
    the canonical rendering.
    """
    aware = moment.replace(tzinfo=UTC, microsecond=0)
    good = aware.isoformat()
    assert _timestamp(good) == good
    if mode == 1:
        with pytest.raises(InstallJobStoreError):
            _timestamp(aware.replace(tzinfo=None).isoformat())
    elif mode == -1:
        with pytest.raises(InstallJobStoreError):
            _timestamp(moment.replace(tzinfo=UTC, microsecond=5).isoformat())


@given(
    st.binary(min_size=16, max_size=16),
    st.sampled_from(["upper", "lower"]),
)
def test_config_entry_id_accepts_only_canonical_ulids(raw: bytes, case: str) -> None:
    """A canonical upper-case ULID passes; its lower-case spelling does not.

    Promised by ``_is_config_entry_id``: "canonical current HA ULIDs".
    """
    from homeassistant.util.ulid import bytes_to_ulid

    canonical = bytes_to_ulid(raw)
    assert _is_config_entry_id(canonical)
    if case == "lower" and canonical != canonical.lower():
        assert not _is_config_entry_id(canonical.lower())


@given(receipts(), st.data())
def test_cross_field_invariants_are_enforced_on_load(
    receipt: InstallJobReceipt, data: st.DataObject
) -> None:
    """Receipts breaking a stated invariant are refused when loaded.

    Promised by ``_validate_receipt_invariants``: the update time is not before
    creation, the attempt equals the executor generation, the revision is at
    least the generation, and a recorded APK size equals the descriptor's.
    """
    document = _serialize_receipt(receipt)
    breaks = [
        {"updated_at": (BASE_TIME - timedelta(seconds=1)).isoformat()},
        {"attempt": receipt.attempt + 1},
        {"revision": receipt.executor_generation - 1},
        {"cancel_requested": not receipt.cancel_requested}
        if receipt.phase is InstallPhase.CANCELLED
        else {"consumed_entry_id": "f" * 32}
        if receipt.phase is not InstallPhase.CONSUMED
        else {"result_code": None},
    ]
    if receipt.actual_apk_bytes is not None:
        breaks.append({"actual_apk_bytes": receipt.actual_apk_bytes + 1})
    broken = {**document, **data.draw(st.sampled_from(breaks))}
    with pytest.raises(InstallJobStoreError):
        _parse_receipt(broken)
