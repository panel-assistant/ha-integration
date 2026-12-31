"""Trying a failed install again, and why a try was held back."""

from __future__ import annotations

import traceback
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant

from .adb_credentials import async_get_durable_adb_credential
from .adb_protocol import same_physical_target
from .client import normalize_address
from .const import DOMAIN
from .device_setup import async_update_failed
from .failure_evidence import _async_failure_webview
from .failure_issues import _issue
from .failure_store import _failure_store
from .install_adb import async_installed_artifact_size, async_preflight_install
from .install_executor import _adb_target, async_get_install_executor
from .install_jobs import async_get_install_job_manager
from .install_network import async_pin_install_target, async_revalidate_install_target
from .install_plan import _build_artifact, build_install_plan
from .install_receipt import InstallPhase
from .install_renderer import InstallPanel
from .issue_ids import panel_failure_issue_id
from .panel_names import panel_display_name
from .provisioning import InstallTargetState, async_probe_install_target
from .release_catalog import async_resolve_install_choice

if TYPE_CHECKING:
    from .install_receipt import InstallJobReceipt


class RetrySafetyHold(Exception):
    """The old receipt no longer authorizes a new mutation."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


async def async_record_retry_hold(
    hass: HomeAssistant, issue_id: str, previous: dict[str, Any], error: Exception
) -> None:
    """Keep the repair and show why its latest Retry could not proceed."""
    reason = error.reason if isinstance(error, RetrySafetyHold) else "retry_failed"
    entry_id = previous.get("entry_id")
    if not isinstance(entry_id, str):
        entry_id = None
    entry = hass.config_entries.async_get_entry(entry_id) if entry_id else None
    panel = (
        panel_display_name(hass, entry)
        if entry is not None
        else str(previous.get("panel", "Panel"))
    )
    event: dict[str, Any] = {
        "kind": "retry_hold",
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "address": previous.get("address"),
        "panel": panel,
        "reason": reason,
        "exception": "".join(traceback.format_exception(error))[-12000:],
        "previous": previous.get("job_id") or previous.get("entry_id"),
    }
    if entry_id is not None:
        event["entry_id"] = entry_id
    webview_failure = (
        previous.get("webview_pending")
        and entry_id is not None
        and str(error) in {"webview_deferred", "webview_unavailable"}
    )
    if webview_failure and entry_id is not None:
        event["webview"] = await _async_failure_webview(hass, entry_id)
        event["translation_key"] = "update_webview_unfinished"

    def published() -> None:
        _issue(
            hass,
            issue_id,
            panel,
            "update" if webview_failure else "retry_hold",
            "update_webview_unfinished" if webview_failure else reason,
            None if webview_failure else entry_id,
        )
        if entry is not None and issue_id == panel_failure_issue_id(
            f"update:{entry.entry_id}"
        ):
            # A held Retry raises the update's Repair again, open or not: a
            # newer Try again's pass gives way to it once it is written.

            async_update_failed(hass, entry.entry_id)

    await _failure_store(hass).append(
        issue_id,
        event,
        published,
        # A panel removed while its Retry ran took its Repair with it; an
        # update Retry records nothing once its entry is no longer current.
        None
        if entry_id is None
        else lambda: (
            entry is not None and hass.config_entries.async_get_entry(entry_id) is entry
        ),
        reopen_report=True,
    )


async def async_retry_install_job(
    hass: HomeAssistant, previous: InstallJobReceipt
) -> InstallJobReceipt:
    """Create a fresh job only if the previous physical target still matches."""
    if previous.phase not in {InstallPhase.FAILED, InstallPhase.RECOVERY_REQUIRED}:
        raise RetrySafetyHold("retry_cannot_prove_safe")
    try:
        address = normalize_address(previous.target.address)
        target = await async_pin_install_target(hass, address)
        if target.pinned.stored_value != previous.target.pinned_address:
            raise RetrySafetyHold("retry_target_changed")
        target = await async_revalidate_install_target(hass, target)
        credential = await async_get_durable_adb_credential(hass)
        if credential.generation_id != previous.adb_credential_id:
            raise RetrySafetyHold("retry_credential_changed")
        probe = await async_probe_install_target(target.pinned, credential.signer)
        # A panel holding only the old app is never given the new one beside it.
        if probe.state not in {
            InstallTargetState.INSTALL_CANDIDATE,
            InstallTargetState.INSTALLED,
        } or not same_physical_target(probe, _adb_target(previous)):
            raise RetrySafetyHold("retry_target_changed")
        rc_tag = previous.artifact.release_tag
        release = await async_resolve_install_choice(hass, rc_tag)
        entry = next(
            (
                item
                for item in hass.config_entries.async_entries(DOMAIN)
                if item.data.get(CONF_ADDRESS) == address.stored_value
            ),
            None,
        )
        # Honor a changed pin or storage constraint, but never retry different bytes.
        release = InstallPanel(
            probe.model or "",
            probe.device_name,
            (probe.primary_abi or "",),
            probe.android_sdk,
            probe.available_bytes,
            entry,
        ).select(hass, release)
        if (
            _build_artifact(
                release, rc_tag, prerelease_opt_in=previous.artifact.prerelease_opt_in
            )
            != previous.artifact
        ):
            raise RetrySafetyHold("retry_release_changed")
        if probe.state is InstallTargetState.INSTALLED:
            assert release.descriptor is not None
            adb_target = probe.adb_target(target.pinned)
            assert adb_target is not None
            observed = await async_preflight_install(
                adb_target,
                credential.signer,
                release.descriptor,
                admit_installed_target=True,
            )
            if not observed.target_installed:
                raise RetrySafetyHold("retry_panel_ambiguous")
            installed_bytes = await async_installed_artifact_size(
                adb_target,
                credential.signer,
                release.descriptor,
                expected_root_mode=observed.root_mode,
            )
            if installed_bytes is None:
                raise RetrySafetyHold("retry_panel_ambiguous")
            probe = replace(probe, installed_artifact_size=installed_bytes)
        plan = build_install_plan(
            target,
            probe,
            release,
            credential.generation_id,
            expected_rc_tag=rc_tag,
            prerelease_opt_in=previous.artifact.prerelease_opt_in,
        )
        if plan.target != previous.target or plan.artifact != previous.artifact:
            raise RetrySafetyHold("retry_target_changed")
        manager = await async_get_install_job_manager(hass)
        executor = await async_get_install_executor(hass)
        try:
            receipt, _created = await manager.async_create_or_join(
                plan.target, plan.artifact, plan.plan_sha256, plan.adb_credential_id
            )
        finally:
            executor.async_look_soon()
        return receipt
    except RetrySafetyHold:
        raise
    except Exception as err:
        raise RetrySafetyHold("retry_cannot_prove_safe") from err
