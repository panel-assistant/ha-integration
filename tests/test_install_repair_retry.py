"""A Repairs retry authorizes a new job only for the same proven panel and bytes."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import fields, replace
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.file import WriteError
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from yarl import URL

from custom_components.panel_assistant import (
    failure_store,
    install_retry,
    update_policy,
)
from custom_components.panel_assistant.adb_protocol import (
    InstallAdbError,
    InstallAdbErrorCode,
)
from custom_components.panel_assistant.app_identity import LAUNCH_COMPONENTS
from custom_components.panel_assistant.build_feed import (
    FeedBuild,
    feed_release_artifact,
)
from custom_components.panel_assistant.client import normalize_address
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.failure_reports import async_report_snapshot
from custom_components.panel_assistant.install_artifacts import (
    ArtifactCustodyError,
    ArtifactErrorCode,
)
from custom_components.panel_assistant.install_executor import (
    InstallExecutor,
    async_get_install_executor,
)
from custom_components.panel_assistant.install_jobs import (
    InstallArtifact,
    InstallJobManager,
    InstallPhase,
    InstallResultCode,
    InstallTarget,
    async_get_install_job_manager,
)
from custom_components.panel_assistant.install_network import PinnedPanelTarget
from custom_components.panel_assistant.install_plan import (
    _build_artifact,
    install_plan_sha256,
)
from custom_components.panel_assistant.install_retry import (
    RetrySafetyHold,
    async_retry_install_job,
)
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.provisioning import InstallTargetState
from custom_components.panel_assistant.release import InstallDescriptor
from custom_components.panel_assistant.repairs import InstallerFailureFlow
from custom_components.panel_assistant.repairs_failure import async_failure_events
from tests import test_install_jobs as job_fixtures
from tests.install_executor_harness import Harness, create_job
from tests.install_executor_harness import artifact as harness_artifact
from tests.install_executor_harness import target as harness_target
from tests.repair_flow_helpers import bind_issue
from tests.test_config_flow import ARTIFACT as FLOW_ARTIFACT
from tests.test_config_flow import CANDIDATE, CREDENTIAL, TARGET, _receipt
from tests.test_config_flow import RELEASE as FLOW_RELEASE
from tests.test_install_jobs import Clock

from .patch_bindings import patch_everywhere

emulate_home_assistant_store_file = job_fixtures.emulate_home_assistant_store_file
# The artifact of the release these retries resolve, whichever app it carries.
ARTIFACT = replace(
    FLOW_ARTIFACT,
    package_id=FLOW_RELEASE.descriptor.package_id,
    apk_name=FLOW_RELEASE.descriptor.apk_name,
    launch_component=FLOW_RELEASE.descriptor.launch_component,
    protocol_min=5,
    protocol_max=5,
)
RELEASE = replace(FLOW_RELEASE, protocol_min=5, protocol_max=5)


async def _failed_receipt(
    manager: InstallJobManager, artifact: InstallArtifact = ARTIFACT
):
    receipt, _ = await manager.async_create_or_join(
        TARGET,
        artifact,
        install_plan_sha256(TARGET, artifact, CREDENTIAL.generation_id),
        CREDENTIAL.generation_id,
    )
    receipt = await manager.async_claim(receipt.job_id, receipt.revision)
    receipt = await manager.async_transition(
        receipt.job_id, receipt.revision, InstallPhase.AUTHORIZING
    )
    return await manager.async_transition(
        receipt.job_id,
        receipt.revision,
        InstallPhase.FAILED,
        result_code=InstallResultCode.AUTHORIZATION_FAILED,
        result_subcode="adb:authorization_failed",
    )


async def test_stopped_copy_repair_authorizes_a_fresh_install_retry(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reclaimed copy is a retryable transport Repair, not uncertain install."""
    manager = InstallJobManager(hass)
    receipt, _ = await manager.async_create_or_join(
        TARGET,
        ARTIFACT,
        install_plan_sha256(TARGET, ARTIFACT, CREDENTIAL.generation_id),
        CREDENTIAL.generation_id,
    )
    receipt = await manager.async_claim(receipt.job_id, receipt.revision)
    for phase in (
        InstallPhase.AUTHORIZING,
        InstallPhase.PREFLIGHT,
        InstallPhase.DOWNLOADING,
        InstallPhase.ARTIFACT_READY,
        InstallPhase.REVALIDATING,
        InstallPhase.STAGING,
    ):
        receipt = await manager.async_transition(
            receipt.job_id,
            receipt.revision,
            phase,
            preflight_root_mode="rootless"
            if phase is InstallPhase.DOWNLOADING
            else None,
            actual_apk_bytes=ARTIFACT.apk_size
            if phase is InstallPhase.ARTIFACT_READY
            else None,
        )
    restarted = InstallJobManager(hass)
    harness = Harness(monkeypatch)

    failed = await InstallExecutor(hass, restarted).async_wait(receipt.job_id)
    await hass.async_block_till_done()

    issue_id = panel_failure_issue_id(f"install:{TARGET.adb_serial}")
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_key == "installer_failure_transport_failed"
    assert failed.phase is InstallPhase.FAILED
    assert failed.failure_stage is InstallPhase.STAGING
    assert (await async_failure_events(hass, issue_id))[-1]["reason"] == (
        "transport_failed"
    )
    assert "install" not in harness.events

    pin = PinnedPanelTarget(
        original=normalize_address(TARGET.address),
        pinned=normalize_address(TARGET.pinned_address),
    )
    with (
        patch_everywhere(
            "custom_components.panel_assistant.install_network.async_pin_install_target",
            AsyncMock(return_value=pin),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.install_network.async_revalidate_install_target",
            AsyncMock(return_value=pin),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.adb_credentials.async_get_durable_adb_credential",
            AsyncMock(return_value=CREDENTIAL),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.provisioning.async_probe_install_target",
            AsyncMock(return_value=CANDIDATE),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.release_catalog.async_resolve_install_choice",
            AsyncMock(return_value=RELEASE),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.install_jobs.async_get_install_job_manager",
            AsyncMock(return_value=restarted),
        ),
    ):
        fresh = await async_retry_install_job(hass, failed)

    assert fresh.job_id != failed.job_id
    assert fresh.phase is InstallPhase.APPROVED
    assert fresh.target == failed.target
    assert fresh.artifact == failed.artifact
    assert (await restarted.async_get(failed.job_id)).phase is InstallPhase.FAILED


async def test_a_retry_that_failed_after_its_approval_was_saved_ends_by_itself(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Nobody started the fresh install, so it lets go of its panel by itself."""
    Harness(monkeypatch)
    manager = await async_get_install_job_manager(hass)
    failed = await _failed_receipt(manager)
    pin = PinnedPanelTarget(
        original=normalize_address(TARGET.address),
        pinned=normalize_address(TARGET.pinned_address),
    )
    real_save = Store.async_save

    async def _landed_with_an_error(store: Store, data: object) -> None:
        await real_save(store, data)
        if store.key == f"{DOMAIN}.install_jobs":
            raise WriteError("the disk reported an error")

    with (
        patch_everywhere(
            "custom_components.panel_assistant.install_network.async_pin_install_target",
            AsyncMock(return_value=pin),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.install_network.async_revalidate_install_target",
            AsyncMock(return_value=pin),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.adb_credentials.async_get_durable_adb_credential",
            AsyncMock(return_value=CREDENTIAL),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.provisioning.async_probe_install_target",
            AsyncMock(return_value=CANDIDATE),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.release_catalog.async_resolve_install_choice",
            AsyncMock(return_value=RELEASE),
        ),
        patch.object(Store, "async_save", _landed_with_an_error),
        pytest.raises(RetrySafetyHold),
    ):
        await async_retry_install_job(hass, failed)
    await hass.async_block_till_done()

    freezer.tick(timedelta(minutes=16))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    phases = [job.phase for job in await manager.async_list()]
    assert phases == [InstallPhase.FAILED, InstallPhase.FAILED]


async def test_retry_keeps_selected_stable_when_newer_default_exists(
    hass: HomeAssistant,
) -> None:
    manager = InstallJobManager(hass, now=Clock())
    old = await _failed_receipt(manager)
    pin = PinnedPanelTarget(
        original=normalize_address(TARGET.address),
        pinned=normalize_address(TARGET.pinned_address),
    )
    newer_descriptor = replace(
        RELEASE.descriptor,
        release_tag="v0.9.8",
        version_name="0.9.8",
        version_code=ARTIFACT.version_code + 1,
        apk_name="panel-assistant-v0.9.8-manual-setup-required.apk",
        apk_sha256="c" * 64,
    )
    newer_default = replace(
        RELEASE,
        tag=newer_descriptor.release_tag,
        version=newer_descriptor.version_name,
        apk_name=newer_descriptor.apk_name,
        sha256=newer_descriptor.apk_sha256,
        descriptor=newer_descriptor,
    )
    resolver = AsyncMock(
        side_effect=lambda _hass, tag: RELEASE if tag == RELEASE.tag else newer_default
    )
    with (
        patch_everywhere(
            "custom_components.panel_assistant.install_network.async_pin_install_target",
            AsyncMock(return_value=pin),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.install_network.async_revalidate_install_target",
            AsyncMock(return_value=pin),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.adb_credentials.async_get_durable_adb_credential",
            AsyncMock(return_value=CREDENTIAL),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.provisioning.async_probe_install_target",
            AsyncMock(return_value=CANDIDATE),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.release_catalog.async_resolve_install_choice",
            resolver,
        ),
        patch_everywhere(
            "custom_components.panel_assistant.install_jobs.async_get_install_job_manager",
            AsyncMock(return_value=manager),
        ),
    ):
        fresh = None
        hold = None
        try:
            fresh = await async_retry_install_job(hass, old)
        except RetrySafetyHold as err:
            hold = err.reason

    assert hold is None, f"Retry must retain the selected stable APK: {hold}"
    assert fresh is not None
    assert fresh.job_id != old.job_id
    assert fresh.phase is InstallPhase.APPROVED
    assert fresh.target == old.target
    assert fresh.artifact == old.artifact


async def test_retry_holds_before_mutation_when_dns_points_at_another_panel(
    hass: HomeAssistant,
) -> None:
    manager = InstallJobManager(hass, now=Clock())
    old = await _failed_receipt(manager)
    changed_pin = PinnedPanelTarget(
        original=normalize_address(TARGET.address),
        pinned=normalize_address("192.168.1.24"),
    )
    probe = AsyncMock()
    with (
        patch_everywhere(
            "custom_components.panel_assistant.install_network.async_pin_install_target",
            AsyncMock(return_value=changed_pin),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.provisioning.async_probe_install_target",
            probe,
        ),
        pytest.raises(RetrySafetyHold, match="retry_target_changed"),
    ):
        await async_retry_install_job(hass, old)

    probe.assert_not_awaited()
    assert [receipt.job_id for receipt in await manager.async_list()] == [old.job_id]


async def test_retry_holds_when_the_install_did_not_fail(hass: HomeAssistant) -> None:
    with pytest.raises(RetrySafetyHold, match="retry_cannot_prove_safe"):
        await async_retry_install_job(hass, _receipt(InstallPhase.DOWNLOADING))


async def test_retry_holds_if_adb_credential_changed(hass: HomeAssistant) -> None:
    manager = InstallJobManager(hass, now=Clock())
    old = await _failed_receipt(manager)
    pin = PinnedPanelTarget(
        original=normalize_address(TARGET.address),
        pinned=normalize_address(TARGET.pinned_address),
    )
    probe = AsyncMock()
    with (
        patch_everywhere(
            "custom_components.panel_assistant.install_network.async_pin_install_target",
            AsyncMock(return_value=pin),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.install_network.async_revalidate_install_target",
            AsyncMock(return_value=pin),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.adb_credentials.async_get_durable_adb_credential",
            AsyncMock(return_value=replace(CREDENTIAL, generation_id="c" * 64)),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.provisioning.async_probe_install_target",
            probe,
        ),
        pytest.raises(RetrySafetyHold, match="retry_credential_changed"),
    ):
        await async_retry_install_job(hass, old)

    probe.assert_not_awaited()
    assert [receipt.job_id for receipt in await manager.async_list()] == [old.job_id]


async def test_retry_keeps_the_exact_signed_feed_build(hass: HomeAssistant) -> None:
    build = FeedBuild(
        version_code=444,
        version_name="0.9.7-rc4",
        apk_url=URL("https://feed.example/apk"),
        apk_sha256="a" * 64,
        apk_size=1234,
        commit="0" * 40,
        database_compatibility="hapaneld-db:v1:ha-paneld.db:1:1",
        min_sdk=26,
        published="2026-09-28T00:00:00Z",
        package_id="io.panelassistant.android",
        launch_component=LAUNCH_COMPONENTS["io.panelassistant.android"][0],
        protocol_min=5,
        protocol_max=5,
    )
    release = feed_release_artifact(build)
    artifact = _build_artifact(release, release.tag)
    manager = InstallJobManager(hass, now=Clock())
    old = await _failed_receipt(manager, artifact)
    pin = PinnedPanelTarget(
        original=normalize_address(TARGET.address),
        pinned=normalize_address(TARGET.pinned_address),
    )
    resolver = AsyncMock(return_value=release)
    with (
        patch_everywhere(
            "custom_components.panel_assistant.install_network.async_pin_install_target",
            AsyncMock(return_value=pin),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.install_network.async_revalidate_install_target",
            AsyncMock(return_value=pin),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.adb_credentials.async_get_durable_adb_credential",
            AsyncMock(return_value=CREDENTIAL),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.provisioning.async_probe_install_target",
            AsyncMock(return_value=CANDIDATE),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.release_catalog.async_resolve_install_choice",
            resolver,
        ),
        patch_everywhere(
            "custom_components.panel_assistant.install_jobs.async_get_install_job_manager",
            AsyncMock(return_value=manager),
        ),
    ):
        fresh = await async_retry_install_job(hass, old)

    resolver.assert_awaited_once_with(hass, release.tag)
    assert fresh.job_id != old.job_id
    assert fresh.artifact == old.artifact


@pytest.mark.parametrize("explicit_opt_in", [False, True])
@pytest.mark.parametrize("running_pa", ["0.7.0-rc2", "0.7.0"])
async def test_retry_preserves_explicit_consent_and_rechecks_running_pa_channel(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    explicit_opt_in: bool,
    running_pa: str,
) -> None:
    monkeypatch.setattr(update_policy, "INTEGRATION_VERSION", "0.7.0-rc2")
    descriptor = replace(
        RELEASE.descriptor,
        release_tag="v0.9.7-rc3",
        version_name="0.9.7-rc3",
        apk_name="panel-assistant-v0.9.7-rc3-manual-setup-required.apk",
    )
    release = replace(
        RELEASE,
        tag=descriptor.release_tag,
        version=descriptor.version_name,
        apk_name=descriptor.apk_name,
        descriptor=descriptor,
    )
    artifact = _build_artifact(release, release.tag, prerelease_opt_in=explicit_opt_in)
    manager = InstallJobManager(hass, now=Clock())
    old = await _failed_receipt(manager, artifact)
    monkeypatch.setattr(update_policy, "INTEGRATION_VERSION", running_pa)
    pin = PinnedPanelTarget(
        original=normalize_address(TARGET.address),
        pinned=normalize_address(TARGET.pinned_address),
    )
    resolver = AsyncMock(return_value=release)
    with (
        patch_everywhere(
            "custom_components.panel_assistant.install_network.async_pin_install_target",
            AsyncMock(return_value=pin),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.install_network.async_revalidate_install_target",
            AsyncMock(return_value=pin),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.adb_credentials.async_get_durable_adb_credential",
            AsyncMock(return_value=CREDENTIAL),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.provisioning.async_probe_install_target",
            AsyncMock(return_value=CANDIDATE),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.release_catalog.async_resolve_install_choice",
            resolver,
        ),
        patch_everywhere(
            "custom_components.panel_assistant.install_jobs.async_get_install_job_manager",
            AsyncMock(return_value=manager),
        ),
    ):
        if running_pa == "0.7.0" and not explicit_opt_in:
            with pytest.raises(RetrySafetyHold, match="retry_cannot_prove_safe"):
                await async_retry_install_job(hass, old)
            assert [job.job_id for job in await manager.async_list()] == [old.job_id]
        else:
            fresh = await async_retry_install_job(hass, old)
            assert fresh.job_id != old.job_id
            assert fresh.artifact == old.artifact
            assert fresh.artifact.prerelease_opt_in is explicit_opt_in
    resolver.assert_awaited_once_with(hass, release.tag)


async def test_retry_holds_when_the_panel_now_holds_only_the_old_app(
    hass: HomeAssistant,
) -> None:
    """A retry never installs the new app beside the old one."""
    manager = InstallJobManager(hass, now=Clock())
    old = await _failed_receipt(manager)
    pin = PinnedPanelTarget(
        original=normalize_address(TARGET.address),
        pinned=normalize_address(TARGET.pinned_address),
    )
    resolver = AsyncMock(return_value=RELEASE)
    with (
        patch_everywhere(
            "custom_components.panel_assistant.install_network.async_pin_install_target",
            AsyncMock(return_value=pin),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.install_network.async_revalidate_install_target",
            AsyncMock(return_value=pin),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.adb_credentials.async_get_durable_adb_credential",
            AsyncMock(return_value=CREDENTIAL),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.provisioning.async_probe_install_target",
            AsyncMock(
                return_value=replace(
                    CANDIDATE, state=InstallTargetState.MIGRATION_CANDIDATE
                )
            ),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.release_catalog.async_resolve_install_choice",
            resolver,
        ),
        pytest.raises(RetrySafetyHold, match="retry_target_changed"),
    ):
        await async_retry_install_job(hass, old)

    resolver.assert_not_awaited()
    assert [receipt.job_id for receipt in await manager.async_list()] == [old.job_id]


async def _failed_install(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    panel: InstallTarget | None = None,
) -> tuple[Harness, Callable[..., Awaitable[Any]]]:
    """An install that failed before it sent anything, and a press of its Retry.

    With several panels, the harness of the last call answers for all of them.
    """
    panel, build = panel or harness_target(), harness_artifact()
    contract = {
        item.name: getattr(build, item.name)
        for item in fields(InstallDescriptor)
        if item.name != "schema"
    }
    release = replace(
        RELEASE,
        tag=build.release_tag,
        version=build.version_name,
        apk_name=build.apk_name,
        sha256=build.apk_sha256,
        descriptor=InstallDescriptor(schema=build.descriptor_schema, **contract),
    )
    pin = PinnedPanelTarget(
        original=normalize_address(panel.address),
        pinned=normalize_address(panel.pinned_address),
    )
    probe = replace(
        CANDIDATE,
        model=panel.model,
        serial=panel.adb_serial,
        primary_abi=panel.primary_abi,
        android_sdk=panel.android_sdk,
    )
    harness = Harness(monkeypatch)
    monkeypatch.setattr(
        hass.config_entries.flow,
        "async_init",
        AsyncMock(return_value={"type": FlowResultType.CREATE_ENTRY}),
    )
    manager = await async_get_install_job_manager(hass)
    harness.preflight_error = InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE)
    first = await create_job(manager, selected_target=panel)
    await (await async_get_install_executor(hass)).async_wait(first.job_id)
    await hass.async_block_till_done()
    flow = InstallerFailureFlow()
    flow.hass = hass
    bind_issue(flow, panel_failure_issue_id(f"install:{panel.adb_serial}"))

    async def press_retry(*, panel_off: bool = False) -> Any:
        for name, answer in (
            ("async_pin_install_target", pin),
            ("async_revalidate_install_target", pin),
            ("async_get_durable_adb_credential", CREDENTIAL),
            ("async_probe_install_target", probe),
            ("async_resolve_install_choice", release),
        ):
            monkeypatch.setattr(install_retry, name, AsyncMock(return_value=answer))
        if panel_off:
            off = InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE)
            monkeypatch.setattr(
                install_retry, "async_probe_install_target", AsyncMock(side_effect=off)
            )
        await flow.async_step_retry()
        await hass.async_block_till_done()
        return await flow.async_step_retry_result()

    harness.preflight_error = None
    return harness, press_retry


async def test_retry_replaces_an_install_whose_worker_stopped(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Retry that broke part way does not make the next one fail as well."""
    harness, press_retry = await _failed_install(hass, monkeypatch)
    harness.preflight_error = OSError("the worker broke")  # type: ignore[assignment]
    assert (await press_retry())["step_id"] == "retry_error"
    assert "install" not in harness.events
    harness.preflight_error = None

    assert (await press_retry())["type"] is FlowResultType.CREATE_ENTRY

    assert harness.events.count("install") == 1
    manager = await async_get_install_job_manager(hass)
    phases = [job.phase for job in await manager.async_list()]
    assert sorted(phases) == ["failed", "failed", "healthy_unclaimed"]


async def test_retry_first_says_the_panel_may_still_be_installing(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The worker stopped during the install itself, whose answer never came."""
    harness, press_retry = await _failed_install(hass, monkeypatch)
    harness.install_error = InstallAdbError(InstallAdbErrorCode.INSTALL_AMBIGUOUS)
    harness.local_cleanup_error = ArtifactCustodyError(ArtifactErrorCode.IO_FAILED)
    assert (await press_retry())["step_id"] == "retry_error"
    assert harness.events.count("install") == 1
    harness.install_error = harness.local_cleanup_error = None

    shown = await press_retry()
    assert shown["errors"] == {"base": "retry_panel_ambiguous"}
    assert harness.events.count("install") == 1
    manager = await async_get_install_job_manager(hass)
    phases = [job.phase for job in await manager.async_list()]
    assert sorted(phases) == ["failed", "recovery_required"]

    assert (await press_retry())["type"] is FlowResultType.CREATE_ENTRY
    assert harness.events.count("install") == 2


@pytest.mark.parametrize(("report_saved", "refused"), [(True, 20), (False, 1)])
async def test_retry_works_after_refused_ones(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    report_saved: bool,
    refused: int,
) -> None:
    """The panel is back on after many presses, or after its report was not saved."""
    with monkeypatch.context() as disk:
        if not report_saved:
            refuse = AsyncMock(side_effect=failure_store.UpdateReportStorageError)
            disk.setattr(failure_store._FailureStore, "append", refuse)
        harness, press_retry = await _failed_install(hass, monkeypatch)
    for _ in range(refused):
        assert (await press_retry(panel_off=True))["step_id"] == "retry_error"
    assert "install" not in harness.events
    sent = await async_report_snapshot(
        hass, panel_failure_issue_id(f"install:{harness_target().adb_serial}")
    )
    assert (".kind: install" in str(sent.body)) == report_saved

    assert (await press_retry())["type"] is FlowResultType.CREATE_ENTRY

    assert harness.events.count("install") == 1


async def test_retry_on_one_panel_keeps_the_warning_of_another(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other panel's owner has yet to be told that it may still be installing."""
    _, press_first = await _failed_install(hass, monkeypatch)
    second = replace(
        harness_target(),
        address="panel-two.local",
        pinned_address="192.168.250.24",
        adb_serial="SERIAL-2",
    )
    harness, press_second = await _failed_install(hass, monkeypatch, second)
    harness.install_error = InstallAdbError(InstallAdbErrorCode.INSTALL_AMBIGUOUS)
    harness.local_cleanup_error = ArtifactCustodyError(ArtifactErrorCode.IO_FAILED)
    await press_second()
    harness.install_error = harness.local_cleanup_error = None

    assert (await press_first())["type"] is FlowResultType.CREATE_ENTRY
    shown = await press_second()

    installs = [arguments[0].serial for arguments in harness.install_arguments]
    assert (shown.get("errors"), installs) == (
        {"base": "retry_panel_ambiguous"},
        ["SERIAL-2", "SERIAL-1"],
    )
