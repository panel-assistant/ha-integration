"""Give a panel being installed the app build that draws with its own browser engine.

The installer sends the default build, because only the installed app can say
that the panel's WebView refuses its update. Both builds of a version share one
version code, so no later update offer could make this exchange either.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from secrets import token_hex

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .adb_credentials import async_get_durable_adb_credential
from .adb_protocol import AdbInstallTarget, InstallOutcome, same_physical_target
from .client import PanelHealth
from .install_adb import (
    AppLaunch,
    async_preflight_install,
    async_start_installed_app,
    async_update_installed_apk,
)
from .install_artifacts import (
    async_cleanup_install_artifact,
    async_download_install_artifact,
)
from .install_network import PinnedPanelTarget, async_revalidate_install_target
from .install_renderer import InstallPanel
from .provisioning import InstallTargetState, async_probe_install_target
from .release import ReleaseArtifact, ReleaseResolutionError, feed_build_tag
from .release_catalog import async_resolve_install_choice
from .renderer_order import GECKO, webview_unachievable
from .webview import WebViewStatus, matching_entry_ids

_LOGGER = logging.getLogger(__name__)


async def _async_running_release(
    hass: HomeAssistant, health: PanelHealth, tag: str | None
) -> ReleaseArtifact | None:
    """The authenticated release the panel runs; a USB install names no tag."""
    tags = (
        (tag,)
        if tag is not None
        else (f"v{health.version}", feed_build_tag(health.version_code or 0))
    )
    for candidate in tags:
        try:
            release = await async_resolve_install_choice(hass, candidate)
        except ReleaseResolutionError:
            continue
        if (
            release.descriptor is not None
            and release.version == health.version
            and health.version_code in (None, release.descriptor.version_code)
        ):
            return release
    return None


async def async_use_bundled_engine(
    hass: HomeAssistant,
    pinned: PinnedPanelTarget,
    health: PanelHealth,
    webview: WebViewStatus | None,
    *,
    tag: str | None = None,
    expected: AdbInstallTarget | None = None,
    before_install: Callable[[], Awaitable[None]] | None = None,
) -> AppLaunch | None:
    """Replace the default build when the panel finally refused its WebView update.

    Returns the new build's launch, or None when the panel keeps its build.
    Raises what ADB, the network or the download raised.
    """
    if (
        webview is None
        or webview.renderer_engine is not None
        or not webview_unachievable(webview)
    ):
        return None
    pinned = await async_revalidate_install_target(hass, pinned)
    credential = await async_get_durable_adb_credential(hass)
    probe = await async_probe_install_target(pinned.pinned, credential.signer)
    target = probe.adb_target(pinned.pinned)
    if (
        probe.state is not InstallTargetState.INSTALLED
        or target is None
        or (expected is not None and not same_physical_target(target, expected))
        or health.adb_serial not in (None, target.serial)
    ):
        return None
    release = await _async_running_release(hass, health, tag)
    if release is None:
        return None
    entry_ids = matching_entry_ids(
        hass, health.discovery_id, health.legacy_discovery_id
    )
    build = InstallPanel(
        target.model,
        probe.device_name,
        (target.primary_abi,),
        target.android_sdk,
        probe.available_bytes,
        hass.config_entries.async_get_entry(entry_ids[0]) if entry_ids else None,
        webview,
    ).select(hass, release)
    if build.renderer != GECKO or build.descriptor is None:
        _LOGGER.info(
            "%s keeps its WebView, whose update it refused (%s): its bundled "
            "browser engine is not available for this panel",
            pinned.original.stored_value,
            webview.reason,
        )
        return None
    _LOGGER.info(
        "%s refused its WebView update (%s); installing %s with its own browser engine",
        pinned.original.stored_value,
        webview.reason,
        build.version,
    )

    async def admit() -> None:
        await async_revalidate_install_target(hass, pinned)
        if before_install is not None:
            await before_install()

    file_id = token_hex(16)
    try:
        apk = await async_download_install_artifact(
            hass, async_get_clientsession(hass), build, file_id
        )
        outcome = await async_update_installed_apk(
            target,
            credential.signer,
            build.descriptor,
            Path(apk.path),
            before_install=admit,
        )
    finally:
        await async_cleanup_install_artifact(hass, file_id)
    if outcome is not InstallOutcome.INSTALLED:
        _LOGGER.warning(
            "%s refused the build with its own browser engine",
            pinned.original.stored_value,
        )
        return None
    observed = await async_preflight_install(
        target, credential.signer, build.descriptor, admit_installed_target=True
    )
    return await async_start_installed_app(
        target,
        credential.signer,
        build.descriptor,
        expected_root_mode=observed.root_mode,
    )
