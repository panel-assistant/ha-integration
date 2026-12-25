"""Only the old helper's verifier failure can retry this upgrade over ADB."""

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.client import parse_panel_install_status
from custom_components.panel_assistant.const import CONF_SESSION_WRITES, DOMAIN
from custom_components.panel_assistant.failure_store import async_setup_update_pending
from custom_components.panel_assistant.session_carrier import SessionCarrier
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from custom_components.panel_assistant.update_errors import PanelInstallFailureError

from . import test_feed_update as feed
from .test_feed_update import (
    APK,
    _authorized_adb,
    _entity,
    _feed_data,
)
from .test_feed_update import (
    delivery as delivery,
)

UNAVAILABLE = "install failed: the root helper could not run APK verification"
LEGACY = "install failed: daemon install failed"


def _upgrade(
    hass,
    monkeypatch,
    *,
    version="1.1.0-rc1",
    code=771,
    sdk=30,
    reason="staging_failed",
    message=UNAVAILABLE,
    paired=False,
):
    monkeypatch.setattr(feed, "NAME", "1.1.0")
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id="entry-id",
        title="Panel",
        data={CONF_ADDRESS: "192.168.1.10", CONF_SESSION_WRITES: paired},
    )
    entry.add_to_hass(hass)
    entity, client = _entity(
        hass, version=version, installed_code=code, feed=_feed_data(772)
    )
    attempt = feed._STAGED_ATTEMPT_ID if paired else None
    client.async_commit_apk.return_value = attempt
    result = {"running": False, "component": "APK", "message": message}
    if paired:
        result["attempt_id"] = attempt
    if reason:
        result["presentation"] = {
            "code": "install-retryable-failure",
            "params": {"install_reason": reason},
        }
    client.async_get_panel_install_status.return_value = parse_panel_install_status(
        json.dumps(result).encode()
    )
    if paired:
        entity.coordinator._entry_id = entry.entry_id
        session = SimpleNamespace(
            token="session",
            capabilities={"management"},
            did=entry.unique_id,
            app_version=version,
            app_version_code=code,
        )
        monkeypatch.setattr(async_get_sessions(hass), "get", lambda _id: session)
        for method in (
            "async_backup_panel",
            "async_stage_apk",
            "async_commit_apk",
            "async_get_panel_install_status",
            "async_get_status",
        ):
            monkeypatch.setattr(SessionCarrier, method, getattr(client, method))
        entity.coordinator.async_verify_address = AsyncMock(return_value=True)
    adb = _authorized_adb(entity, client, monkeypatch, sdk=sdk)
    return entity, client, adb


@pytest.mark.parametrize("version", ["1.1.0-rc1", "1.0.10", "1.0.11"])
async def test_helper_upgrade(hass, delivery, monkeypatch, version):
    """A single submission reuses the verified bytes and backup, even when paired."""
    legacy = version != "1.1.0-rc1"
    entity, client, adb = _upgrade(
        hass,
        monkeypatch,
        version=version,
        sdk=29,
        reason=None if legacy else "staging_failed",
        message=LEGACY if legacy else UNAVAILABLE,
        paired=not legacy,
    )
    install = adb.side_effect

    async def replace_apk(*args, **kwargs):
        assert await async_setup_update_pending(hass, "entry-id") is legacy
        if not legacy:
            entity.coordinator.async_verify_address.assert_awaited_once()
        return await install(*args, **kwargs)

    adb.side_effect = replace_apk
    await entity.async_install(None, False)
    adb.assert_awaited_once()
    assert client.async_stage_apk.await_args.args == (APK,)
    client.async_backup_panel.assert_awaited_once()
    delivery.download.assert_not_awaited()
    assert not await async_setup_update_pending(hass, "entry-id")
    assert entity.installed_version.endswith("build 772")


@pytest.mark.parametrize(
    "case",
    [
        pytest.param({"message": UNAVAILABLE + "."}, id="other-staging"),
        pytest.param(
            {"message": "install failed: the root helper could not stage the APK"},
            id="staging",
        ),
        pytest.param({"reason": "no_space"}, id="no-space"),
        pytest.param(
            {
                "reason": "invalid_apk",
                "message": (
                    "install failed: the root helper rejected the "
                    "APK identity or signature"
                ),
            },
            id="rejected",
        ),
        pytest.param({"reason": None, "message": LEGACY}, id="modern-daemon"),
        pytest.param(
            {"version": "1.0.9", "reason": None, "message": LEGACY}, id="too-old"
        ),
        pytest.param(
            {"version": "1.0.12", "reason": None, "message": LEGACY}, id="fixed"
        ),
        pytest.param({"sdk": 28}, id="android-9"),
        pytest.param({"code": 772}, id="same"),
        pytest.param(
            {"version": "1.0.10", "reason": "no_space", "message": LEGACY},
            id="legacy-no-space",
        ),
    ],
)
async def test_other_failure_stays_on_panel(hass, delivery, monkeypatch, case):
    entity, client, adb = _upgrade(hass, monkeypatch, **case)
    with pytest.raises(PanelInstallFailureError):
        await entity.async_install("772", False)
    client.async_commit_apk.assert_awaited_once()
    adb.assert_not_awaited()


async def test_helper_downgrade_is_refused_before_staging(hass, delivery, monkeypatch):
    entity, client, adb = _upgrade(hass, monkeypatch, code=773)
    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install("772", False)
    assert error.value.translation_key == "update_unavailable"
    client.async_stage_apk.assert_not_awaited()
    adb.assert_not_awaited()


@pytest.mark.parametrize(
    "case",
    [
        "unverified",
        "moved",
        "managed",
        "signer",
        "replaced",
        "unreachable",
        "managed-late",
        "different-build",
    ],
)
async def test_helper_upgrade_loses_authority(hass, delivery, monkeypatch, case):
    entity, client, adb = _upgrade(hass, monkeypatch, paired=True)
    coordinator = entity.coordinator
    if case == "unverified":
        coordinator.async_verify_address.return_value = False
    elif case == "unreachable":
        feed.update_route.async_probe_install_target.side_effect = OSError
    elif case in ("managed-late", "different-build"):

        def change():
            snapshot = coordinator.data
            coordinator.data = (
                replace(
                    snapshot, status=replace(snapshot.status, network_adb_managed=True)
                )
                if case == "managed-late"
                else replace(
                    snapshot, health=replace(snapshot.health, build="unexpected")
                )
            )
            return True

        coordinator.async_verify_address.side_effect = change
    elif case == "moved":

        def move():
            entry = hass.config_entries.async_get_entry("entry-id")
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_ADDRESS: "192.168.1.11"}
            )
            return True

        coordinator.async_verify_address.side_effect = move
    elif case == "replaced":

        def replace_panel():
            coordinator.data = replace(
                coordinator.data,
                health=replace(coordinator.data.health, discovery_id="b" * 64),
            )
            return True

        coordinator.async_verify_address.side_effect = replace_panel
    elif case == "managed":
        coordinator.data = replace(
            coordinator.data,
            status=replace(coordinator.data.status, network_adb_managed=True),
        )
    else:
        client.async_stage_apk.return_value = replace(
            client.async_stage_apk.return_value, signer="0" * 64
        )
        monkeypatch.setattr(
            SessionCarrier, "async_discard_apk", client.async_discard_apk
        )
    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install(None, False)
    assert error.value.translation_key == {
        "unverified": "update_failed_on_panel",
        "unreachable": "update_failed_on_panel",
        "managed": "update_failed_on_panel",
        "signer": "staged_app_mismatch",
    }.get(case, "panel_changed_during_update")
    if case != "unreachable":
        feed.update_route.async_probe_install_target.assert_not_awaited()
    if case == "signer":
        client.async_commit_apk.assert_not_awaited()
    else:
        client.async_commit_apk.assert_awaited_once()
    adb.assert_not_awaited()


async def test_replacement_during_adb_transfer_stops_before_install(
    hass, delivery, monkeypatch
):
    entity, _client, adb = _upgrade(hass, monkeypatch)
    installed = False

    async def transfer(*args, before_stage, before_install):
        nonlocal installed
        before_stage()
        current = entity.coordinator.data
        entity.coordinator.data = replace(
            current, health=replace(current.health, version_code=772)
        )
        await before_install()
        installed = True
        return feed.InstallOutcome.REFUSED

    adb.side_effect = transfer
    with pytest.raises(HomeAssistantError):
        await entity.async_install(None, False)
    adb.assert_awaited_once()
    assert not installed


@pytest.mark.parametrize("reason", ["apk_rejected", "future_reason"])
async def test_unknown_typed_failure_is_never_a_legacy_err(
    hass, delivery, monkeypatch, reason
):
    entity, client, adb = _upgrade(
        hass, monkeypatch, version="1.0.11", reason=reason, message=LEGACY
    )
    with pytest.raises(HomeAssistantError):
        await entity.async_install(None, False)
    client.async_commit_apk.assert_awaited_once()
    adb.assert_not_awaited()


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
async def test_retry_requires_the_original_build_at_both_pins(
    hass, delivery, monkeypatch, read, change
):
    """A pinned health reply can be newer than the coordinator's snapshot."""
    entity, client, install = (
        _upgrade(hass, monkeypatch, version="1.0.11", reason=None, message=LEGACY)
        if read == 1
        else _upgrade(hass, monkeypatch, paired=True)
    )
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
        "update_failed_on_panel" if read == 1 else "update_unavailable"
    )
    client.async_commit_apk.assert_awaited_once()
    assert entity.coordinator.data.health.version_code == 771
    assert health.await_count == read
    assert feed.update_route.async_probe_install_target.await_count == read - 1
    install.assert_not_awaited()


async def test_retry_ignores_unrelated_health_changes(hass, delivery, monkeypatch):
    """Both existing pins suffice even if the panel has refreshed its settings."""
    entity, _, install = _upgrade(hass, monkeypatch, paired=True)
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
