"""An app update waits for room on the panel, and the owner is told in time."""

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, PropertyMock

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import issue_registry as ir

from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.client import HaPaneldClient, normalize_address
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.panel_storage import StorageUsage
from custom_components.panel_assistant.renderer_order import select_renderer_build
from custom_components.panel_assistant.session_carrier import SessionCarrier
from custom_components.panel_assistant.update_offer import UpdateOffer

from .test_availability import _load
from .test_connected_update_route import (  # noqa: F401
    adb_key_path,
    connected_route,
    hass_config_dir,
    route,
)
from .test_feed_update import (  # noqa: F401
    APK,
    BACKUP,
    _entity,
    _restart_into,
    delivery,
)
from .test_panel_storage import FIRST, _http_refresh, _status, _usage
from .test_renderer_selection import ARM, ORDER, PROTOCOL_MIN, _download_build

MIB = 1024 * 1024


@pytest.fixture
def limit(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Let a test set the limit the panel last reported."""
    report = PropertyMock(return_value=None)
    monkeypatch.setattr(HaPaneldDataUpdateCoordinator, "reported_storage_usage", report)

    def set_limit(value: int | None) -> None:
        report.return_value = StorageUsage(1, None, None, {}, value)

    return set_limit


def _update_issue(hass: HomeAssistant, entity: Any) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(
        DOMAIN, panel_failure_issue_id(f"update:{entity._entry_id}")
    )


async def test_an_update_that_cannot_fit_is_refused_before_anything_is_sent(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    limit: Any,
) -> None:
    entity, client = _entity(hass)
    limit(len(APK) - 1)

    with pytest.raises(ServiceValidationError) as error:
        await entity.async_install(None, False)

    assert error.value.translation_key == "update_no_space"
    delivery.download.assert_not_awaited()
    client.async_backup_panel.assert_not_awaited()
    client.async_stage_apk.assert_not_awaited()
    assert entity.in_progress is False
    # Nothing failed on the panel, so nothing is left for the owner to clear.
    assert _update_issue(hass, entity) is None


@pytest.mark.parametrize("room", [len(APK), None])
async def test_an_update_goes_ahead_when_it_fits_or_the_room_is_unknown(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    limit: Any,
    room: int | None,
) -> None:
    entity, client = _entity(hass)
    limit(room)
    _restart_into(entity, client, 772)

    await entity.async_install(None, False)

    client.async_stage_apk.assert_awaited_once()
    client.async_commit_apk.assert_awaited_once()


async def test_room_lost_during_the_backup_stops_the_update_before_it_is_sent(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    delivery: SimpleNamespace,  # noqa: F811
    limit: Any,
) -> None:
    entity, client = _entity(hass)
    entry = hass.config_entries.async_get_entry(entity._entry_id)
    assert entry is not None
    hass.config_entries.async_update_entry(entry, data={CONF_ADDRESS: "panel.local"})
    limit(len(APK))
    # A larger dashboard engine that lost its room is no longer the choice, so
    # the update would otherwise read as merely unavailable.
    monkeypatch.setattr(
        UpdateOffer,
        "allowed",
        lambda offer, artifact, staged=False: offer.fits(artifact) is not False,
    )

    async def backup() -> bytes:
        limit(len(APK) - 1)
        return BACKUP

    client.async_backup_panel = AsyncMock(side_effect=backup)

    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install(None, False)

    assert error.value.translation_key == "update_no_space"
    client.async_stage_apk.assert_not_awaited()
    # As when the panel refuses it: the owner gets the advice to make room.
    issue = _update_issue(hass, entity)
    assert issue is not None
    assert issue.translation_key == "installer_failure_update_panel"


@pytest.mark.parametrize("lost", ["backup", "connecting"])
async def test_room_lost_before_the_adb_transfer_stops_the_update(
    connected_route: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    limit: Any,
    lost: str,
) -> None:
    route = connected_route  # noqa: F811
    size = route.entity._offer.feed.data.newest(PACKAGE_ID).apk_size
    limit(size)
    sent = False

    async def backup_panel(_carrier: Any) -> bytes:
        if lost == "backup":
            limit(size - 1)
        return await route.client.async_backup_panel()

    async def transfer(*_args: Any, before_stage: Any, **_kwargs: Any) -> Any:
        nonlocal sent
        limit(size - 1)
        before_stage()
        sent = True

    monkeypatch.setattr(SessionCarrier, "async_backup_panel", backup_panel)
    route.adb_install.side_effect = transfer

    with pytest.raises(HomeAssistantError) as error:
        await route.entity.async_install(None, False)

    assert error.value.translation_key == "update_no_space"
    assert route.adb_install.await_count == (lost == "connecting")
    assert not sent


async def test_the_panels_own_space_refusal_tells_the_owner_to_make_room(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
) -> None:
    entity, client = _entity(hass)
    entry = hass.config_entries.async_get_entry(entity._entry_id)
    assert entry is not None
    hass.config_entries.async_update_entry(entry, data={CONF_ADDRESS: "panel.local"})
    http = HaPaneldClient(None, normalize_address("panel.local"))  # type: ignore[arg-type]
    http._async_post_bounded = AsyncMock(  # type: ignore[method-assign]
        return_value=(507, b'{"ok":false,"error":"insufficient-storage"}')
    )
    client.async_stage_apk = http.async_stage_apk

    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install(None, False)

    assert error.value.translation_key == "update_no_space"
    issue = _update_issue(hass, entity)
    assert issue is not None
    assert issue.translation_key == "installer_failure_update_panel"
    client.async_commit_apk.assert_not_awaited()


async def test_the_warning_comes_before_the_refusal_and_clears_with_room(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    apk = 16_000_000
    measured = FIRST

    async def report(room: int | None) -> bool:
        nonlocal measured
        measured += 1000
        usage = _usage(measured, 400_000_000, apk=apk)
        if room is not None:
            usage["max_app_update_bytes"] = room
        await _http_refresh(hass, entry, _status(usage))
        issue = ir.async_get(hass).async_get_issue(
            DOMAIN, f"panel_storage_low_{entry.entry_id}"
        )
        assert issue is None or issue.severity is ir.IssueSeverity.WARNING
        return issue is not None

    assert not await report(None)
    assert not await report(apk + 32 * MIB)
    # The next build still fits, so the owner hears about it before a refusal.
    assert await report(apk + 32 * MIB - 1)
    assert await report(None)
    assert await report(apk + 64 * MIB - 1)
    assert not await report(apk + 64 * MIB)

    assert await report(0)
    await hass.config_entries.async_remove(entry.entry_id)
    issue_id = f"panel_storage_low_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


def test_the_engine_choice_follows_the_panels_own_limit() -> None:
    gecko = _download_build(
        renderer="gecko",
        abi=ARM[0],
        apk_size=220_000_000,
        protocol_min=PROTOCOL_MIN,
        protocol_max=PROTOCOL_MIN,
    )
    build = _download_build(variants=(gecko,))

    def chosen(room: int | None, **extra: Any) -> Any:
        return select_renderer_build(
            build,
            ORDER,
            abis=ARM,
            sdk=26,
            available_bytes=440_000_000,
            max_update_bytes=room,
            **extra,
        )[0]

    assert chosen(None) is gecko
    assert chosen(220_000_000) is gecko
    assert chosen(219_999_999) is build
    # The staged file already took its share of the room the panel reported.
    assert chosen(1, staged_sha256=gecko.apk_sha256) is gecko
