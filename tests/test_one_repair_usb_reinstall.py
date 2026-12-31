"""Only the update Repair's Try again runs setup while that Repair stands."""

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import HomeAssistantError

from custom_components.panel_assistant import (
    adb_protocol,
    config_flow,
    device_setup,
    install_adb,
    install_jobs,
    local_adb,
    update,
)
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.client import PanelHealth
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP_AWAITS,
    DOMAIN,
    SOURCE_USB_INSTALL,
)
from custom_components.panel_assistant.install_retry import async_record_retry_hold
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.panel_operations import panel_operation_active
from custom_components.panel_assistant.repairs_failure import (
    async_record_update_failure,
)
from custom_components.panel_assistant.update_route import ROUTE_STAGED

from .patch_bindings import set_everywhere
from .test_one_repair_failed_update import (  # noqa: F401
    RECORD,
    SETUP,
    TARGET,
    UPDATE,
    Panel,
    _Coordinator,
    panel,
)
from .test_update_failure_repairs import _entity
from .test_webview_update_outcomes import _app_current, observation

_real_attempt = device_setup.async_attempt

# The panel's own report after the owner reinstalled the app it had before.
REINSTALLED = PanelHealth(
    version="1.0.6",
    version_code=1400,
    panel_id="portal",
    build="1400",
    config_hash="abcd",
    discovery_id="d" * 64,
    package=PACKAGE_ID,
    setup_complete=True,
)


async def _usb_reinstall(target: Panel, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        config_flow.HaPaneldClient,
        "async_get_health",
        AsyncMock(return_value=REINSTALLED),
    )
    flow = await target.hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USB_INSTALL},
        data={CONF_ADDRESS: target.entry.data[CONF_ADDRESS]},
    )
    assert (flow["type"], flow["reason"]) == ("abort", "already_configured")
    await target.settle()


@pytest.mark.parametrize(
    "update_repair",
    [None, "open", "ignored"],
    ids=["control", "live-update", "ignored-update"],
)
async def test_usb_reinstall_respects_live_update_repair(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    update_repair: str | None,
) -> None:
    if update_repair is not None:
        await panel.fails_after_delivery()
        if update_repair == "ignored":
            await panel.ignore_update()
        panel.attempt.reset_mock()
    await _usb_reinstall(panel, monkeypatch)
    actual = (panel.visible(), panel.attempt.await_count, panel.owed())
    expected = {
        None: (set(), 1, None),
        "open": ({UPDATE}, 0, device_setup.OWED_UPDATE),
        "ignored": (set(), 0, device_setup.OWED_UPDATE),
    }[update_repair]
    assert actual == expected


@pytest.mark.parametrize(
    "usb_reinstall",
    [None, "before", "after"],
    ids=["clear-alone", "usb-then-clear", "clear-then-usb"],
)
async def test_clear_after_usb_waits_for_failed_app_target(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    usb_reinstall: str | None,
) -> None:
    await panel.fails_after_delivery()
    panel.attempt.reset_mock()
    if usb_reinstall == "before":
        await _usb_reinstall(panel, monkeypatch)
    await panel.clear_error()
    if usb_reinstall == "after":
        await _usb_reinstall(panel, monkeypatch)
    await panel.panel_reports_old_build()
    assert panel.entry.data.get(CONF_DEVICE_SETUP_AWAITS) == [
        {"target_version": TARGET}
    ]
    assert (panel.visible(), panel.attempt.await_count, panel.owed()) == (
        set(),
        0,
        device_setup.OWED_UPDATE,
    )


@pytest.mark.parametrize("later_fails", [False, True], ids=["control", "repair-open"])
async def test_a_pass_waiting_for_grants_stops_if_a_later_update_fails(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    later_fails: bool,
) -> None:
    entity, _client = _entity(panel.hass)
    entity._entry_id = panel.entry.entry_id
    panel.entry.runtime_data = SimpleNamespace(coordinator=entity.coordinator)
    entity._async_install_route = AsyncMock(return_value=(ROUTE_STAGED, None, None))
    deliver = AsyncMock()
    entity._delivery.async_deliver_build = deliver
    webview = AsyncMock(return_value=None)
    monkeypatch.setattr(update, "async_update_webview", webview)

    grants_pending, release_grants = asyncio.Event(), asyncio.Event()

    async def repair_permissions(*_args: object, **_kwargs: object) -> None:
        grants_pending.set()
        await release_grants.wait()

    monkeypatch.setattr(update, "async_repair_update_permissions", repair_permissions)
    await entity.async_install(None, backup=False)
    try:
        await asyncio.wait_for(grants_pending.wait(), 2)
        assert panel.attempt.await_count == 0
        assert panel.owed() == device_setup.OWED_UPDATE
        if later_fails:
            _app_current(entity, observation())
            webview.return_value = "webview_deferred"
            with pytest.raises(HomeAssistantError):
                await entity.async_install(None, backup=False)
            assert panel.visible() == {UPDATE}
        deliver.assert_awaited_once()
    finally:
        release_grants.set()
    await panel.settle()
    expected = (
        ({UPDATE}, 0, device_setup.OWED_UPDATE) if later_fails else (set(), 1, None)
    )
    assert (panel.visible(), panel.attempt.await_count, panel.owed()) == expected


@pytest.mark.parametrize(
    "later",
    [None, "update-fails", "retry-hold", "hold-first"],
    ids=["control", "new-repair", "older-retry-hold", "older-hold-before-retry"],
)
async def test_try_again_authority_expires_for_a_later_failure(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    later: str | None,
) -> None:
    later_fails = later in ("update-fails", "retry-hold")
    await panel.setup_repair_then_failed_update()
    panel.show_update(installed=TARGET, offered=TARGET)
    if later == "hold-first":
        # The older Try again publishes its hold before the newer one is pressed.
        await async_record_retry_hold(
            panel.hass,
            panel_failure_issue_id(f"update:{panel.entry.entry_id}"),
            {"entry_id": panel.entry.entry_id, "panel": panel.entry.title},
            RuntimeError("download timed out"),
        )
        assert panel.visible() == {UPDATE}

    in_backoff, resume = asyncio.Event(), asyncio.Event()

    async def wait_for_next_try(_delay: float) -> None:
        in_backoff.set()
        await resume.wait()

    panel.attempt.side_effect = [None, RECORD]
    monkeypatch.setattr(
        device_setup,
        "asyncio",
        SimpleNamespace(sleep=wait_for_next_try, current_task=asyncio.current_task),
    )
    menu = await panel._open(UPDATE)
    try:
        result = await panel._step(menu, {"next_step_id": "retry"})
        await asyncio.wait_for(in_backoff.wait(), 2)
        if result["type"] == "progress":
            await panel.hass.async_block_till_done()
            result = await panel._step(menu, {})
        assert result["type"] == "create_entry"
        assert panel.visible() == set()
        assert panel.attempt.await_count == 1
        if later == "retry-hold":
            # An older Try again on the same Repair publishes its hold now.
            await async_record_retry_hold(
                panel.hass,
                panel_failure_issue_id(f"update:{panel.entry.entry_id}"),
                {"entry_id": panel.entry.entry_id, "panel": panel.entry.title},
                RuntimeError("download timed out"),
            )
            assert panel.visible() == {UPDATE}
        elif later_fails:
            entity, _client = _entity(panel.hass)
            entity._entry_id = panel.entry.entry_id
            route = (ROUTE_STAGED, None, None)
            entity._async_install_route = AsyncMock(return_value=route)
            _app_current(entity, observation())
            monkeypatch.setattr(
                update,
                "async_update_webview",
                AsyncMock(return_value="webview_deferred"),
            )
            with pytest.raises(HomeAssistantError):
                await entity.async_install(None, backup=False)
            assert panel.visible() == {UPDATE}
    finally:
        resume.set()
    await panel.settle()
    expected = (
        ({UPDATE}, 1, device_setup.OWED_INSTALL) if later_fails else (set(), 2, None)
    )
    assert (panel.visible(), panel.attempt.await_count, panel.owed()) == expected


@pytest.mark.parametrize("failure_at", [0, 1], ids=["control", "before-claim"])
async def test_manual_setup_obeys_an_update_repair_raised_while_it_reads(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    failure_at: int,
) -> None:
    device_setup.async_mark_owed(panel.hass, panel.entry, device_setup.OWED_UPDATE)
    device_setup.async_raise_issue(panel.hass, panel.entry)

    blocked_refresh, resume = asyncio.Event(), asyncio.Event()
    refreshes = 0

    async def refresh() -> None:
        nonlocal refreshes
        refreshes += 1
        if refreshes == failure_at:
            blocked_refresh.set()
            await resume.wait()

    panel.entry.runtime_data.coordinator = SimpleNamespace(
        async_refresh=refresh,
        data=SimpleNamespace(
            health=PanelHealth(
                version="1.0.6",
                version_code=1400,
                panel_id="portal",
                build="1400",
                config_hash="abcd",
                discovery_id=panel.entry.unique_id,
                package=PACKAGE_ID,
                setup_complete=True,
            )
        ),
        available=True,
        last_update_success=True,
        identity_mismatch=False,
        reports_device_setup_complete=False,
        client=SimpleNamespace(address="panel.local"),
    )
    claims: list[set[str]] = []

    async def claim_admin(*_args: Any) -> device_setup.AdminClaim:
        claims.append(panel.visible())
        return device_setup.AdminClaim(True, "com.vendor.launcher/.Home", {})

    monkeypatch.setattr(device_setup, "async_attempt", _real_attempt)
    monkeypatch.setattr(device_setup, "async_admin_claim", claim_admin)
    monkeypatch.setattr(local_adb, "session_for", lambda *_args: None)
    monkeypatch.setattr(local_adb, "async_target", AsyncMock(return_value=object()))
    manager = SimpleNamespace(async_list=AsyncMock(return_value=[]))
    set_everywhere(
        monkeypatch,
        install_jobs,
        "async_get_install_job_manager",
        AsyncMock(return_value=manager),
    )
    monkeypatch.setattr(
        adb_protocol, "_async_connect", AsyncMock(return_value=object())
    )
    monkeypatch.setattr(adb_protocol, "_async_close", AsyncMock())
    set_everywhere(
        monkeypatch, install_adb, "_async_identity_root", AsyncMock(return_value=None)
    )

    menu = await panel._open(SETUP)
    confirm = await panel._step(menu, {"next_step_id": "confirm_setup"})
    assert confirm["type"] == "form"
    submitted = asyncio.create_task(panel._step(menu, {}))
    if failure_at:
        try:
            await asyncio.wait_for(blocked_refresh.wait(), 2)
            assert not panel_operation_active(panel.hass, panel.entry.entry_id)
            entity, _client = _entity(panel.hass)
            entity._entry_id = panel.entry.entry_id
            route = (ROUTE_STAGED, None, None)
            entity._async_install_route = AsyncMock(return_value=route)
            _app_current(entity, observation())
            monkeypatch.setattr(
                update,
                "async_update_webview",
                AsyncMock(return_value="webview_deferred"),
            )
            with pytest.raises(HomeAssistantError):
                await entity.async_install(None, backup=False)
            assert panel.visible() == {UPDATE}
        finally:
            resume.set()
    result = await submitted
    await panel.settle()
    if not failure_at:
        # The dialog reached the panel and asked Android for the admin.
        assert claims == [{SETUP}]
        return
    # Refused before the claim: nothing was sent, and the update's Repair
    # keeps the pass.
    observed = (result["type"], result.get("errors"), claims, panel.owed())
    expected = (
        "form",
        {"base": "panel_update_unverified"},
        [],
        device_setup.OWED_UPDATE,
    )
    assert (observed, panel.visible()) == (expected, {UPDATE})


@pytest.mark.parametrize("failed", [False, True], ids=["control", "live-update"])
async def test_usb_reinstall_sends_nothing_under_update_repair(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    failed: bool,
) -> None:
    """The real pass: a try that passes every check claims the panel next."""
    if failed:
        await panel.fails_after_delivery()
    for name, value in (
        ("identity_mismatch", False),
        ("available", True),
        ("last_update_success", True),
        ("data", SimpleNamespace(health=REINSTALLED)),
    ):
        monkeypatch.setattr(_Coordinator, name, value, raising=False)
    claims: list[str] = []

    def claim(_hass: Any, entry_id: str) -> bool:
        # Refused, so the test stops before any ADB work it would start.
        claims.append(entry_id)
        return False

    monkeypatch.setattr(device_setup, "claim_panel_operation", claim)
    monkeypatch.setattr(device_setup, "async_attempt", _real_attempt)
    await _usb_reinstall(panel, monkeypatch)
    assert (bool(claims), panel.owed()) == (
        (False, device_setup.OWED_UPDATE)
        if failed
        else (True, device_setup.OWED_INSTALL)
    )


@pytest.mark.parametrize("fails", [False, True], ids=["control", "fails-meanwhile"])
async def test_a_pass_leaves_its_result_to_an_update_that_failed_while_it_ran(
    panel: Panel,  # noqa: F811
    fails: bool,
) -> None:
    async def attempt(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        if fails:
            # A failed update is recorded while the panel is set up.
            await async_record_update_failure(
                panel.hass,
                panel.entry.entry_id,
                panel.entry.title,
                TARGET,
                RuntimeError("The app is installed; its WebView update is unfinished"),
            )
        return dict(RECORD)

    panel.attempt.side_effect = attempt
    device_setup.async_request(panel.hass, panel.entry, device_setup.OWED_INSTALL)
    await panel.settle()
    expected = ({UPDATE}, device_setup.OWED_INSTALL) if fails else (set(), None)
    assert (panel.visible(), panel.owed()) == expected


async def test_usb_reinstall_keeps_an_awaited_update_over_earlier_install_debt(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await panel.install_debt_then_unverified_update()
    assert panel.owed() == device_setup.OWED_INSTALL
    await panel.clear_error()
    awaited = panel.entry.data[CONF_DEVICE_SETUP_AWAITS]
    assert awaited
    panel.attempt.reset_mock()

    await _usb_reinstall(panel, monkeypatch)

    assert (
        panel.entry.data.get(CONF_DEVICE_SETUP_AWAITS),
        panel.owed(),
        panel.attempt.await_count,
    ) == (awaited, device_setup.OWED_INSTALL, 0)


@pytest.mark.parametrize(
    "fails", [False, True], ids=["native-control", "update-during-refresh"]
)
async def test_manual_setup_leaves_native_completion_to_an_update_raised_while_it_reads(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    fails: bool,
) -> None:
    device_setup.async_mark_owed(panel.hass, panel.entry, device_setup.OWED_UPDATE)
    device_setup.async_raise_issue(panel.hass, panel.entry)
    entered, resume = asyncio.Event(), asyncio.Event()

    async def refresh() -> None:
        entered.set()
        await resume.wait()

    panel.entry.runtime_data.coordinator = SimpleNamespace(
        async_refresh=refresh,
        reports_device_setup_complete=True,
    )
    monkeypatch.setattr(device_setup, "async_attempt", _real_attempt)
    menu = await panel._open(SETUP)
    assert (await panel._step(menu, {"next_step_id": "confirm_setup"}))[
        "type"
    ] == "form"
    submitted = asyncio.create_task(panel._step(menu, {}))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        if fails:
            await async_record_update_failure(
                panel.hass,
                panel.entry.entry_id,
                panel.entry.title,
                TARGET,
                RuntimeError("Download failed"),
            )
            assert panel.visible() == {UPDATE}
    finally:
        resume.set()
    result = await submitted
    await panel.settle()
    assert (result["type"], result.get("errors"), panel.owed(), panel.visible()) == (
        (
            "form",
            {"base": "panel_update_unverified"},
            device_setup.OWED_UPDATE,
            {UPDATE},
        )
        if fails
        else ("create_entry", None, None, set())
    )


@pytest.mark.parametrize(
    "failure_at", [0, 2], ids=["control", "hold-during-claimed-readback"]
)
async def test_manual_setup_leaves_its_result_to_a_repair_raised_during_readback(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    failure_at: int,
) -> None:
    device_setup.async_mark_owed(panel.hass, panel.entry, device_setup.OWED_UPDATE)
    device_setup.async_raise_issue(panel.hass, panel.entry)

    blocked_refresh, resume = asyncio.Event(), asyncio.Event()
    refreshes = 0

    async def refresh() -> None:
        nonlocal refreshes
        refreshes += 1
        if refreshes == failure_at:
            blocked_refresh.set()
            await resume.wait()

    panel.entry.runtime_data.coordinator = SimpleNamespace(
        async_refresh=refresh,
        data=SimpleNamespace(
            health=PanelHealth(
                version="1.0.6",
                version_code=1400,
                panel_id="portal",
                build="1400",
                config_hash="abcd",
                discovery_id=panel.entry.unique_id,
                package=PACKAGE_ID,
                setup_complete=True,
                home_pending_known=True,
            )
        ),
        available=True,
        last_update_success=True,
        identity_mismatch=False,
        reports_device_setup_complete=False,
        client=SimpleNamespace(address="panel.local"),
    )
    claims: list[set[str]] = []

    async def claim_admin(*_args: Any) -> device_setup.AdminClaim:
        claims.append(panel.visible())
        return device_setup.AdminClaim(True, "com.vendor.launcher/.Home", {})

    monkeypatch.setattr(device_setup, "async_attempt", _real_attempt)
    monkeypatch.setattr(device_setup, "async_admin_claim", claim_admin)
    monkeypatch.setattr(local_adb, "session_for", lambda *_args: None)
    monkeypatch.setattr(local_adb, "async_target", AsyncMock(return_value=object()))
    manager = SimpleNamespace(async_list=AsyncMock(return_value=[]))
    set_everywhere(
        monkeypatch,
        install_jobs,
        "async_get_install_job_manager",
        AsyncMock(return_value=manager),
    )
    monkeypatch.setattr(
        adb_protocol, "_async_connect", AsyncMock(return_value=object())
    )
    monkeypatch.setattr(adb_protocol, "_async_close", AsyncMock())
    set_everywhere(
        monkeypatch, install_adb, "_async_identity_root", AsyncMock(return_value=None)
    )

    menu = await panel._open(SETUP)
    confirm = await panel._step(menu, {"next_step_id": "confirm_setup"})
    assert confirm["type"] == "form"
    submitted = asyncio.create_task(panel._step(menu, {}))
    if failure_at:
        try:
            await asyncio.wait_for(blocked_refresh.wait(), 2)
            assert panel_operation_active(panel.hass, panel.entry.entry_id)
            await async_record_retry_hold(
                panel.hass,
                panel_failure_issue_id(f"update:{panel.entry.entry_id}"),
                {"entry_id": panel.entry.entry_id, "panel": panel.entry.title},
                RuntimeError("Download failed"),
            )
            assert panel.visible() == {UPDATE}
        finally:
            resume.set()
    result = await submitted
    await panel.settle()
    if not failure_at:
        # The dialog reached the panel and asked Android for the admin.
        assert (result["type"], claims, panel.owed(), panel.visible()) == (
            "create_entry",
            [{SETUP}],
            None,
            set(),
        )
        return
    # The claim started before the hold arrived. Its result may only settle
    # the owed pass if the update is still confirmed.
    observed = (result["type"], result.get("errors"), claims, panel.owed())
    expected = (
        "form",
        {"base": "panel_update_unverified"},
        [{SETUP}],
        device_setup.OWED_UPDATE,
    )
    assert (observed, panel.visible()) == (expected, {UPDATE})


@pytest.mark.parametrize(
    "hold",
    [None, "while-setting-up", "queued-before-setup"],
    ids=["control", "existing-repair-hold", "hold-queued-on-the-store"],
)
async def test_an_older_retry_hold_on_the_open_repair_ends_try_again_authority(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    hold: str | None,
) -> None:
    from custom_components.panel_assistant import repairs
    from custom_components.panel_assistant.failure_store import _failure_store
    from custom_components.panel_assistant.repairs_failure import async_failure_events

    await panel.setup_repair_then_failed_update()
    older_in_install = asyncio.Event()
    release_older = asyncio.Event()
    hold_published = asyncio.Event()
    hold_queued = asyncio.Event()
    retry_reading = asyncio.Event()
    newer_in_setup = asyncio.Event()
    release_newer = asyncio.Event()
    release_clear = asyncio.Event()

    async def old_install(_call: object) -> None:
        older_in_install.set()
        await release_older.wait()
        raise RuntimeError("Download failed")

    async def setup(*_args: object, **_kwargs: object) -> dict[str, Any]:
        newer_in_setup.set()
        await release_newer.wait()
        return RECORD

    store = _failure_store(panel.hass)
    append = store.append
    read = repairs.async_failure_events

    async def note_append(
        issue_id: str, event: dict[str, Any], *args: Any, **kwargs: Any
    ) -> None:
        if event["kind"] == "retry_hold":
            hold_queued.set()
        await append(issue_id, event, *args, **kwargs)

    async def note_read(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        retry_reading.set()
        return await read(*args, **kwargs)

    monkeypatch.setattr(store, "append", note_append)
    monkeypatch.setattr(repairs, "async_failure_events", note_read)
    clear = repairs.async_clear_judged_failure

    async def delay_clear(*args: Any, **kwargs: Any) -> bool:
        await release_clear.wait()
        return await clear(*args, **kwargs)

    publish = repairs.async_record_retry_hold

    async def note_publication(*args: Any, **kwargs: Any) -> None:
        await publish(*args, **kwargs)
        hold_published.set()

    monkeypatch.setattr(repairs, "async_clear_judged_failure", delay_clear)
    monkeypatch.setattr(repairs, "async_record_retry_hold", note_publication)
    panel.hass.services.async_register("update", "install", old_install)
    panel.attempt.side_effect = setup

    old_menu = await panel._open(UPDATE)
    await panel._step(old_menu, {"next_step_id": "retry"})
    newer = None
    try:
        await asyncio.wait_for(older_in_install.wait(), 2)
        panel.runs(TARGET)
        new_menu = await panel._open(UPDATE)
        retry_reading.clear()
        async with store.lock:
            newer = asyncio.create_task(
                panel._step(new_menu, {"next_step_id": "retry"})
            )
            await asyncio.wait_for(retry_reading.wait(), 2)
            if hold == "queued-before-setup":
                # The hold waits on the store while the newer pass starts.
                release_older.set()
                await asyncio.wait_for(hold_queued.wait(), 2)
        await asyncio.wait_for(newer_in_setup.wait(), 2)
        assert panel.visible() == {UPDATE}
        assert panel.owed() == device_setup.OWED_INSTALL
        run = device_setup._running(panel.hass, panel.entry.entry_id)
        assert run is not None and run.task is not None

        # Publish the older Try again's hold before the newer flow clears
        # its judged report. Core then updates the existing Repair.
        if hold:
            release_older.set()
            await asyncio.wait_for(hold_published.wait(), 2)
            issue = panel_failure_issue_id(f"update:{panel.entry.entry_id}")
            assert (await async_failure_events(panel.hass, issue))[-1][
                "kind"
            ] == "retry_hold"

        release_newer.set()
        await asyncio.wait_for(run.task, 2)
        assert panel.attempt.await_count == 1
        assert panel.visible() == {UPDATE}
        assert panel.owed() == (device_setup.OWED_INSTALL if hold else None)
    finally:
        release_older.set()
        release_newer.set()
        release_clear.set()
        if newer is not None:
            await newer
        await panel.settle()
