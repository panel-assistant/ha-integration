"""Properties of the pure document layer in ``install_jobs.py``.

Covers the durable store documents of the install job manager: the primary
document (``_serialize_document``, ``_parse_document``,
``_validated_document_for_save``) and the failure-detail document
(``_receipt_digest``, ``_detail_for``, ``_serialize_detail_document``,
``_parse_detail_document``, ``_join_details``). Receipts are built from plain
values; no Home Assistant instance or file is needed.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import install_jobs as ij
from custom_components.panel_assistant.install_plan import install_plan_sha256
from custom_components.panel_assistant.install_receipt import (
    InstallArtifact,
    InstallJobReceipt,
    InstallJobStoreError,
    InstallPhase,
    InstallResultCode,
    InstallTarget,
)

_CREDENTIAL = "c" * 64
_ARTIFACT = InstallArtifact(
    descriptor_schema="io.github.maxlyth.hapaneld.install.v1",
    release_tag="v0.1.0",
    version_name="0.1.0",
    version_code=100,
    apk_name="ha-paneld-v0.1.0-manual-setup-required.apk",
    apk_sha256="a" * 64,
    apk_size=12_345,
    package_id="io.github.maxlyth.hapaneld",
    signer_certificate_sha256=(
        "ac6193307fb0b70113aae205d7549406f96e063bc5491b67b1d5694a34b0e339"
    ),
    min_sdk=26,
    supported_abis=("arm64-v8a", "armeabi-v7a"),
    database_compatibility="hapaneld-db:v1:ha-paneld.db:1:14",
    launch_component="io.github.maxlyth.hapaneld/.MainActivity",
)
_BASE = datetime(2026, 9, 2, 12, 0, tzinfo=UTC)

_SUBCODES = st.one_of(
    st.none(),
    st.from_regex(r"[a-z][a-z0-9_]{0,20}:[a-z][a-z0-9_]{0,20}", fullmatch=True),
)
_STAMP = st.integers(0, 10**6).map(
    lambda s: (_BASE + timedelta(seconds=s)).isoformat(timespec="seconds")
)


@st.composite
def _receipt(draw, index: int, terminal: bool, with_detail: bool = False):
    """One valid receipt; ``index`` keeps active targets distinct."""
    target = InstallTarget(
        address=f"panel{index}.local",
        pinned_address=f"192.168.1.{index + 1}",
        adb_serial=f"SERIAL-{index}",
        model="Test Panel",
        primary_abi="arm64-v8a",
        android_sdk=34,
    )
    created = draw(_STAMP)
    updated = max(created, draw(_STAMP))
    fields = {}
    if terminal:
        fields = {
            "phase": InstallPhase.CANCELLED,
            "cancel_requested": True,
            "result_code": InstallResultCode.CANCELLED_BY_USER,
        }
    else:
        fields = {"phase": InstallPhase.APPROVED, "cancel_requested": False}
    receipt = InstallJobReceipt(
        job_id=draw(st.text("0123456789abcdef", min_size=32, max_size=32)),
        revision=draw(st.integers(0, 2**40)),
        executor_generation=0,
        created_at=created,
        updated_at=updated,
        attempt=0,
        target=target,
        artifact=_ARTIFACT,
        plan_sha256=install_plan_sha256(target, _ARTIFACT, _CREDENTIAL),
        adb_credential_id=_CREDENTIAL,
        **fields,
    )
    if with_detail:
        receipt = _failed(receipt, draw(_SUBCODES))
    return receipt


def _failed(receipt: InstallJobReceipt, subcode: str | None) -> InstallJobReceipt:
    return replace(
        receipt,
        phase=InstallPhase.FAILED,
        cancel_requested=False,
        result_code=InstallResultCode.AUTHORIZATION_FAILED,
        failure_stage=InstallPhase.AUTHORIZING,
        result_subcode=subcode,
    )


@st.composite
def _job_sets(draw, with_detail: bool = False):
    """Receipts keyed by id: up to the active cap, a few terminal ones."""
    active = draw(st.integers(0, ij._MAX_ACTIVE_JOBS))
    terminal = draw(st.integers(0, 6))
    receipts = [draw(_receipt(i, terminal=False)) for i in range(active)] + [
        draw(_receipt(100 + i, terminal=True, with_detail=with_detail))
        for i in range(terminal)
    ]
    ids = {r.job_id for r in receipts}
    if len(ids) != len(receipts):
        # Hypothesis may repeat an id; make them distinct deterministically.
        receipts = [
            replace(r, job_id=f"{n:032x}") for n, r in enumerate(receipts, start=1)
        ]
    return {r.job_id: r for r in receipts}


def _stripped(receipts):
    """Receipts as the primary document holds them (no failure details)."""
    return {
        k: replace(r, failure_stage=None, result_subcode=None)
        for k, r in receipts.items()
    }


@given(_job_sets())
def test_primary_document_round_trips(jobs):
    """Serialising then parsing the primary document returns the same receipts.

    Promised by ``_validated_document_for_save`` in install_jobs.py, which
    refuses to save a candidate that does not round-trip exactly.
    """
    document = ij._serialize_document(jobs)
    text = json.loads(json.dumps(document))
    assert ij._parse_document(text) == jobs
    assert ij._serialize_document(ij._parse_document(text)) == document


@given(_job_sets(), st.randoms())
def test_serialised_document_is_ordered_and_input_order_free(jobs, rnd):
    """The document lists jobs by (created_at, job_id), whatever the map order.

    Promised by the sort key in ``_serialize_document``; a stable file keeps
    saves deterministic.
    """
    items = list(jobs.items())
    rnd.shuffle(items)
    document = ij._serialize_document(dict(items))
    assert document == ij._serialize_document(jobs)
    keys = [(j["created_at"], j["job_id"]) for j in document["jobs"]]
    assert keys == sorted(keys)


@given(_job_sets(with_detail=True))
def test_save_validation_keeps_failure_details_out_of_the_primary_document(jobs):
    """The saved primary document equals the serialised document and has no
    failure details, yet reads back as the receipts without them.

    Promised by ``_validated_document_for_save`` and ``_serialize_receipt``
    ("Failure details remain separate from the primary receipt Store").
    """
    document = ij._validated_document_for_save(jobs)
    assert document == ij._serialize_document(jobs)
    assert all(
        "failure_stage" not in j and "result_subcode" not in j for j in document["jobs"]
    )
    assert ij._parse_document(json.loads(json.dumps(document))) == _stripped(jobs)


@given(_job_sets(), st.sampled_from(["status", "dupe", "format", "extra"]))
def test_malformed_primary_documents_are_refused(jobs, flaw):
    """A wrong format tag, extra key or repeated job id is refused, not loaded.

    Promised by the strict checks at the top of ``_parse_document``.
    """
    document = json.loads(json.dumps(ij._serialize_document(jobs)))
    if flaw == "format":
        document["format"] = "other"
    elif flaw == "extra":
        document["unexpected"] = 1
    elif flaw == "status":
        document["jobs"] = {}
    else:
        if not document["jobs"]:
            return
        document["jobs"].append(document["jobs"][0])
    with pytest.raises(InstallJobStoreError):
        ij._parse_document(document)


@given(
    _receipt(0, terminal=False),
    _receipt(1, terminal=False),
    st.sampled_from(["address", "pinned_address", "adb_serial"]),
)
def test_two_active_jobs_cannot_share_a_target(first, second, field):
    """Two non-terminal jobs for the same address, pin or serial are refused.

    Promised by the uniqueness checks of active jobs in ``_parse_document``;
    terminal jobs may repeat a target.
    """
    second = replace(second, job_id="f" * 32)
    first = replace(first, job_id="e" * 32)
    shared = replace(second.target, **{field: getattr(first.target, field)})
    second = replace(
        second,
        target=shared,
        plan_sha256=install_plan_sha256(shared, _ARTIFACT, _CREDENTIAL),
    )
    jobs = {first.job_id: first, second.job_id: second}
    with pytest.raises(InstallJobStoreError):
        ij._parse_document(json.loads(json.dumps(ij._serialize_document(jobs))))
    ended = {
        k: replace(
            r,
            phase=InstallPhase.CANCELLED,
            cancel_requested=True,
            result_code=InstallResultCode.CANCELLED_BY_USER,
        )
        for k, r in jobs.items()
    }
    assert ij._parse_document(json.loads(json.dumps(ij._serialize_document(ended))))


@settings(max_examples=10)
@given(st.integers(1, 6), _receipt(0, terminal=True), _receipt(0, terminal=False))
def test_active_and_terminal_caps_are_enforced(over, terminal, active):
    """More active or terminal jobs than the caps are refused.

    Promised by the ``_MAX_ACTIVE_JOBS`` and ``_MAX_TERMINAL_JOBS`` checks in
    ``_parse_document``; exactly the cap is accepted.
    """

    def many(count, template, offset):
        out = {}
        for n in range(count):
            t = replace(
                template.target,
                address=f"p{n}.local",
                pinned_address=f"192.168.2.{n + 1}",
                adb_serial=f"S{n}",
            )
            r = replace(
                template,
                job_id=f"{offset + n + 1:032x}",
                target=t,
                plan_sha256=install_plan_sha256(t, _ARTIFACT, _CREDENTIAL),
            )
            out[r.job_id] = r
        return out

    def load(jobs):
        return ij._parse_document(json.loads(json.dumps(ij._serialize_document(jobs))))

    with pytest.raises(InstallJobStoreError):
        load(many(ij._MAX_TERMINAL_JOBS + over, terminal, 0))
    with pytest.raises(InstallJobStoreError):
        load(many(ij._MAX_ACTIVE_JOBS + 1, active, 0))
    assert len(load(many(ij._MAX_TERMINAL_JOBS, terminal, 0))) == ij._MAX_TERMINAL_JOBS
    assert len(load(many(ij._MAX_ACTIVE_JOBS, active, 0))) == ij._MAX_ACTIVE_JOBS


@given(_receipt(0, terminal=True, with_detail=True), _SUBCODES)
def test_digest_binds_the_v1_receipt_only(receipt, other_subcode):
    """The digest ignores failure details and changes with the V1 receipt.

    Promised by the ``_receipt_digest`` docstring: it binds a detail to the
    exact V1 receipt an old binary can read, which carries no failure details.
    """
    digest = ij._receipt_digest(receipt)
    assert len(digest) == 64
    assert digest == ij._receipt_digest(replace(receipt, result_subcode=other_subcode))
    assert digest == ij._receipt_digest(replace(receipt, failure_stage=None))
    assert digest != ij._receipt_digest(replace(receipt, revision=receipt.revision + 1))


@given(_receipt(0, terminal=True), _SUBCODES)
def test_detail_exists_only_for_receipts_with_a_failure_stage(receipt, subcode):
    """A detail is produced iff a failure stage is set, and copies its facts.

    Promised by ``_detail_for``.
    """
    assert ij._detail_for(receipt) is None
    failed = _failed(receipt, subcode)
    detail = ij._detail_for(failed)
    assert detail is not None
    assert detail.failure_stage is failed.failure_stage
    assert detail.result_subcode == failed.result_subcode
    assert ij._detail_key(detail) == (
        failed.job_id,
        failed.revision,
        ij._receipt_digest(failed),
    )


@given(_job_sets(with_detail=True))
def test_details_round_trip_and_rejoin_the_stripped_receipts(jobs):
    """Details serialise and parse back unchanged, and joining them onto the
    primary-document receipts restores the full receipts.

    Promised by ``_validated_detail_document`` (strict round trip before save)
    and ``_join_details`` (details complete the V1 receipts they bind to).
    """
    details = {}
    for receipt in jobs.values():
        detail = ij._detail_for(receipt)
        if detail is not None:
            details[ij._detail_key(detail)] = detail
    document = ij._validated_detail_document(details)
    parsed = ij._parse_detail_document(json.loads(json.dumps(document)))
    assert parsed == details
    assert ij._serialize_detail_document(parsed) == document
    assert ij._join_details(_stripped(jobs), parsed) == jobs


@given(_receipt(0, terminal=True, with_detail=True))
def test_join_refuses_a_detail_that_contradicts_the_receipt(receipt):
    """A detail whose facts differ from a receipt that already has them is
    refused rather than overwriting.

    Promised by the mismatch check in ``_join_details``.
    """
    detail = ij._detail_for(receipt)
    other = "x:y" if detail.result_subcode != "x:y" else "x:z"
    bad = replace(detail, result_subcode=other)
    details = {ij._detail_key(detail): bad}
    with pytest.raises(InstallJobStoreError):
        ij._join_details({receipt.job_id: receipt}, details)
