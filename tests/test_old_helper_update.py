"""An installed helper that cannot verify its own replacement."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.panel_assistant import local_adb, update_route
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.build_feed import feed_release_artifact
from custom_components.panel_assistant.client import parse_panel_install_status
from custom_components.panel_assistant.feed_coordinator import StableReleaseCoordinator

from . import test_feed_update as feed
from .test_feed_update import delivery  # noqa: F401

LEGACY = "install failed: daemon install failed"
VERIFIER = "install failed: the root helper could not run APK verification"


def _failed_upgrade(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    version: str,
    reason: str | None,
    message: str,
    *,
    code: int | None = 771,
    sdk: int = 29,
):
    monkeypatch.setattr(feed, "NAME", "1.1.0")
    entity, client = feed._entity(hass, version=version, with_feed=False)
    snapshot = entity.coordinator.data
    entity.coordinator.data = replace(
        snapshot, health=replace(snapshot.health, version_code=code)
    )
    candidate = replace(feed_release_artifact(feed._build(772)), tag="v1.1.0")
    entity._offer.release = StableReleaseCoordinator(hass)
    entity._offer.release._candidates[candidate.tag, PACKAGE_ID] = candidate
    result = {"running": False, "component": "APK", "message": message}
    if reason is not None:
        result["presentation"] = {
            "code": "install-retryable-failure",
            "params": {"install_reason": reason},
        }
    client.async_get_panel_install_status.return_value = parse_panel_install_status(
        json.dumps(result).encode()
    )
    install = feed._authorized_adb(entity, client, monkeypatch)
    probe = update_route.async_probe_install_target
    probe.return_value = replace(probe.return_value, android_sdk=sdk)
    return entity, client, install


@pytest.mark.parametrize(
    ("version", "reason", "message"),
    [
        ("1.0.10", None, LEGACY),
        ("1.0.11", None, LEGACY),
        ("1.1.0-rc1", "staging_failed", VERIFIER),
    ],
)
async def test_failed_verifier_uses_same_backup_and_release_once(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    version: str,
    reason: str | None,
    message: str,
) -> None:
    entity, client, install = _failed_upgrade(
        hass, monkeypatch, version, reason, message
    )
    await entity.async_install(None, False)

    client.async_backup_panel.assert_awaited_once()
    delivery.download.assert_awaited_once()
    client.async_stage_apk.assert_awaited_once_with(feed.APK)
    client.async_commit_apk.assert_awaited_once()
    install.assert_awaited_once()
    assert install.await_args.args[2].version_code == 772
    assert entity.installed_version == "1.1.0"


@pytest.mark.parametrize(
    ("version", "reason", "message", "code", "sdk"),
    [
        ("1.0.9", None, LEGACY, 771, 29),
        ("1.0.12", None, LEGACY, 771, 29),
        ("1.0.11", "no_space", LEGACY, 771, 29),
        ("1.0.11", None, LEGACY + "!", 771, 29),
        ("1.0.11", None, LEGACY, 771, 28),
        ("1.0.11", None, LEGACY, None, 29),
        ("1.0.11", None, LEGACY, 772, 29),
        ("1.1.0-rc1", "apk_rejected", VERIFIER, 771, 29),
        ("1.1.0-rc1", None, VERIFIER, 771, 29),
        ("1.1.0-rc1", "staging_failed", VERIFIER + "!", 771, 29),
        ("1.1.0-rc1", "staging_failed", "install failed: staging", 771, 29),
    ],
)
async def test_other_failures_keep_the_original_refusal(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    version: str,
    reason: str | None,
    message: str,
    code: int | None,
    sdk: int,
) -> None:
    entity, client, install = _failed_upgrade(
        hass, monkeypatch, version, reason, message, code=code, sdk=sdk
    )
    with pytest.raises(HomeAssistantError) as caught:
        await entity.async_install(None, False)
    assert caught.value.translation_key == "update_refused_by_panel"
    assert caught.value.translation_placeholders["reason"] == message
    client.async_commit_apk.assert_awaited_once()
    install.assert_not_awaited()


@pytest.mark.parametrize("during_copy", [False, True])
async def test_changed_panel_cannot_inherit_the_retry(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    during_copy: bool,
) -> None:
    entity, _client, install = _failed_upgrade(
        hass, monkeypatch, "1.0.11", None, LEGACY
    )

    async def changed() -> None:
        snapshot = entity.coordinator.data
        entity.coordinator.data = replace(
            snapshot, health=replace(snapshot.health, discovery_id="newpanel")
        )

    async def copy(*_args, before_install):
        await changed()
        await before_install()
        pytest.fail("submitted to Android after the panel changed")

    if during_copy:
        install.side_effect = copy
    else:
        entity.coordinator.async_request_refresh = AsyncMock(side_effect=changed)
    with pytest.raises(HomeAssistantError) as caught:
        await entity.async_install(None, False)
    if during_copy:
        assert caught.value.translation_key == "panel_changed_during_update"
    else:
        assert caught.value.translation_key == "update_refused_by_panel"
        update_route.async_probe_install_target.assert_not_awaited()
        install.assert_not_awaited()


@pytest.mark.usefixtures("delivery")
@pytest.mark.parametrize("initially_managed", [True, False])
async def test_keep_adb_off_prevents_even_a_probe(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, initially_managed: bool
) -> None:
    entity, _, install = _failed_upgrade(hass, monkeypatch, "1.0.11", None, LEGACY)
    snapshot = entity.coordinator.data
    managed = replace(
        snapshot, status=replace(snapshot.status, network_adb_managed=True)
    )
    entity.coordinator.data = managed if initially_managed else snapshot

    async def changed() -> None:
        entity.coordinator.data = snapshot if initially_managed else managed

    entity.coordinator.async_request_refresh = AsyncMock(side_effect=changed)
    recover = AsyncMock()
    monkeypatch.setattr(local_adb, "async_recover", recover)
    with pytest.raises(HomeAssistantError) as caught:
        await entity.async_install(None, False)
    assert caught.value.translation_placeholders["reason"] == LEGACY
    recover.assert_not_awaited()
    update_route.async_probe_install_target.assert_not_awaited()
    install.assert_not_awaited()


@pytest.mark.parametrize(
    ("read", "change"),
    [
        pytest.param(1, {"version_code": 772}, id="already-installed"),
        pytest.param(2, {"version_code": 772}, id="installed-between-pins"),
        pytest.param(1, {"version_code": 770}, id="different-older-code"),
        pytest.param(2, {"version_code": 773}, id="newer-code"),
        pytest.param(1, {"version_code": None}, id="missing-code"),
        pytest.param(2, {"build": "changed"}, id="different-build"),
        pytest.param(1, {"version": "1.0.10"}, id="different-version"),
    ],
)
@pytest.mark.usefixtures("delivery")
async def test_retry_requires_the_original_build_at_both_pins(
    hass, monkeypatch, read, change
):
    """A pinned health reply can be newer than the coordinator's snapshot."""
    entity, client, install = _failed_upgrade(hass, monkeypatch, "1.0.11", None, LEGACY)
    original = entity.coordinator.data.health
    changed = replace(original, **change)
    health = AsyncMock(side_effect=[changed if read == 1 else original, changed])
    monkeypatch.setattr(
        feed.install_network,
        "HaPaneldClient",
        lambda *_: SimpleNamespace(async_get_health=health),
    )

    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install(None, False)

    assert error.value.translation_key == (
        "update_refused_by_panel" if read == 1 else "update_unavailable"
    )
    client.async_commit_apk.assert_awaited_once()
    assert entity.coordinator.data.health.version_code == 771
    assert health.await_count == read
    assert update_route.async_probe_install_target.await_count == read - 1
    install.assert_not_awaited()


@pytest.mark.usefixtures("delivery")
async def test_retry_ignores_unrelated_health_changes(hass, monkeypatch):
    """Both existing pins suffice even if the panel has refreshed its settings."""
    entity, _, install = _failed_upgrade(hass, monkeypatch, "1.0.11", None, LEGACY)
    health = AsyncMock(
        return_value=replace(entity.coordinator.data.health, config_hash="updated")
    )
    monkeypatch.setattr(
        feed.install_network,
        "HaPaneldClient",
        lambda *_: SimpleNamespace(async_get_health=health),
    )
    await entity.async_install(None, False)
    assert health.await_count == 2
    install.assert_awaited_once()
