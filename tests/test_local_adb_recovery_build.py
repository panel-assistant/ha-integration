"""A stale recovery build is replaced before selecting authenticated local I/O."""

import asyncio
import base64
import re
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant import (
    adb_credentials,
    install_network,
    local_adb,
    local_adb_bootstrap,
    provisioning,
)
from custom_components.panel_assistant.adb_credentials import AdbCredential
from custom_components.panel_assistant.adb_protocol import (
    InstallAdbError,
    InstallAdbErrorCode,
)
from custom_components.panel_assistant.client import normalize_address
from custom_components.panel_assistant.install_network import PinnedPanelTarget
from custom_components.panel_assistant.transport_sessions import async_get_sessions

from .install_adb_fakes import _identity_root_output, _identity_sections
from .patch_bindings import set_everywhere
from .test_local_adb import _panel
from .test_transport import _receive

BUILD = "b" * 64
OLD_BUILD = "c" * 64
SHA = "a" * 64
PATH = f"/data/user/0/io.panelassistant.android/cache/adb-recovery/helper-{SHA}"
MANAGED_PATH = PATH.replace("helper-", "managed-")
LEASE = "d" * 32
PREPARED = {"path": MANAGED_PATH, "sha256": SHA, "build_id": BUILD, "lease": LEASE}


def _ready(build: Any = BUILD) -> dict[str, Any]:
    return {
        "ready": True,
        "managed": True,
        "recovery_hold": False,
        "build_id": build,
    }


async def _event(panel: Any, task: asyncio.Task[Any]) -> dict[str, Any]:
    receiving = asyncio.create_task(_receive(panel.client))
    done, _ = await asyncio.wait({receiving, task}, return_when=asyncio.FIRST_COMPLETED)
    if task in done and receiving not in done:
        receiving.cancel()
        try:
            await task
        except InstallAdbError:
            pytest.fail("The target refused before the required protocol request")
        pytest.fail("The target returned before the required protocol request")
    return (await receiving)["event"]


async def _answer_identity(panel: Any, task: asyncio.Task[Any]) -> None:
    for prefix in ("ID", "POSTURE"):
        event = await _event(panel, task)
        assert event["op"] == "adb.shell"
        nonce = re.search(
            r"HAPANELD_\w+_BEGIN:([a-f0-9]{32})", event["args"]["command"]
        )[1]
        body = (
            _identity_root_output(nonce, uid="0")
            if prefix == "POSTURE"
            else (
                "\n".join(
                    [
                        f"HAPANELD_ID_BEGIN:{nonce}",
                        *_identity_sections("ID", nonce),
                        f"HAPANELD_ID_END:{nonce}",
                    ]
                )
                + "\n"
            ).encode()
        )
        await panel.answer(
            event["command_id"],
            "applied",
            result={
                "stdout_b64": base64.b64encode(body).decode(),
                "exit_code": 0,
                "timed_out": False,
                "truncated": False,
            },
        )


@pytest.fixture
def pinned_bootstrap(monkeypatch: pytest.MonkeyPatch) -> tuple[AsyncMock, ...]:
    address = normalize_address("panel.local")
    pinned = PinnedPanelTarget(address, address)
    pin = AsyncMock(return_value=pinned)
    revalidate = AsyncMock(return_value=pinned)
    bootstrap = AsyncMock(return_value=True)
    set_everywhere(monkeypatch, install_network, "async_pin_entry_target", pin)
    set_everywhere(
        monkeypatch, install_network, "async_revalidate_install_target", revalidate
    )
    monkeypatch.setattr(local_adb_bootstrap, "async_bootstrap", bootstrap)
    set_everywhere(
        monkeypatch,
        adb_credentials,
        "async_get_durable_adb_credential",
        AsyncMock(return_value=AdbCredential(object(), "original-key")),
    )
    set_everywhere(
        monkeypatch,
        provisioning,
        "async_probe_install_target",
        AsyncMock(
            return_value=provisioning.InstallTargetProbe(
                provisioning.InstallTargetState.INSTALLED,
                "Test Panel",
                "SERIAL-1",
                "arm64-v8a",
                34,
            )
        ),
    )
    return bootstrap, pin, revalidate


@pytest.mark.parametrize(
    "scenario",
    [
        "matching",
        "stale",
        "bootstrap-fails",
        "bootstrap-ambiguous",
        "recover-refused",
        "wrong-build",
        "ready-without-build",
        "release-refused",
        "release-malformed",
        "identity-changed",
        "legacy",
        "legacy-bootstrap",
    ],
)
async def test_recovery_build_controls_selection(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    pinned_bootstrap: tuple[AsyncMock, ...],
    scenario: str,
) -> None:
    entry, panel = await _panel(
        hass, hass_ws_client, hass_read_only_user, hass_read_only_access_token
    )
    address = normalize_address("panel.local")
    bootstrap, pin, revalidate = pinned_bootstrap
    bootstrap.return_value = scenario != "bootstrap-fails"
    if scenario == "bootstrap-ambiguous":
        bootstrap.side_effect = InstallAdbError(InstallAdbErrorCode.INSTALL_AMBIGUOUS)
    if scenario == "identity-changed":
        async_get_sessions(hass).get(entry.entry_id).local_adb_identity = (
            "OTHER-SERIAL",
            "Test Panel",
            "arm64-v8a",
            34,
        )
    # Keep the wrong-build failure bounded without waiting through ten polls.
    monkeypatch.setattr(local_adb.asyncio, "sleep", AsyncMock())
    task = asyncio.create_task(local_adb.async_target(hass, entry, address))
    event = await _event(panel, task)
    assert event["op"] == "adb.ready"
    assert event["args"] == {"include_build_id": True}
    matching = scenario in ("matching", "release-refused", "release-malformed")
    ready = _ready(BUILD if matching else OLD_BUILD)
    if scenario in ("legacy", "legacy-bootstrap"):
        if scenario == "legacy-bootstrap":
            ready["ready"] = False
        await panel.answer(event["command_id"], "refused", code="invalid_value")
        event = await _event(panel, task)
        assert event["op"] == "adb.ready"
        assert event["args"] == {}
        ready.pop("build_id")
    await panel.answer(event["command_id"], "applied", result=ready)
    if scenario != "legacy":
        event = await _event(panel, task)
        assert event["op"] == "adb.prepare"
        assert event["args"] == {"leased": True}
        if scenario == "legacy-bootstrap":
            await panel.answer(event["command_id"], "refused", code="invalid_value")
            event = await _event(panel, task)
            assert event["op"] == "adb.prepare"
            assert event["args"] == {}
        await panel.answer(
            event["command_id"],
            "applied",
            result={"path": PATH, "sha256": SHA, "build_id": BUILD}
            if scenario == "legacy-bootstrap"
            else PREPARED,
        )
    if scenario == "legacy-bootstrap":
        event = await _event(panel, task)
        assert event["op"] == "adb.ready"
        assert event["args"] == {"include_build_id": True}
        await panel.answer(event["command_id"], "refused", code="invalid_value")
        event = await _event(panel, task)
        assert event["op"] == "adb.ready"
        assert event["args"] == {}
        ready["ready"] = True
        await panel.answer(event["command_id"], "applied", result=ready)
    if not matching and scenario not in ("legacy", "legacy-bootstrap"):
        event = await _event(panel, task)
        assert event["op"] == "adb.recover"
        await panel.answer(
            event["command_id"],
            "applied",
            result={"enabled": scenario != "recover-refused"},
        )
        if scenario == "recover-refused":
            with pytest.raises(InstallAdbError):
                await asyncio.wait_for(task, 2)
            bootstrap.assert_not_awaited()
            return
        if scenario == "identity-changed":
            with pytest.raises(InstallAdbError):
                await asyncio.wait_for(task, 2)
            bootstrap.assert_not_awaited()
            return
        if scenario == "bootstrap-fails":
            assert await asyncio.wait_for(task, 2) is None
            assert bootstrap.await_count == 1
            return
        if scenario == "bootstrap-ambiguous":
            with pytest.raises(InstallAdbError):
                await asyncio.wait_for(task, 2)
            bootstrap.assert_awaited_once()
            return
        unproved = scenario in ("wrong-build", "ready-without-build")
        for _ in range(10 if unproved else 1):
            event = await _event(panel, task)
            assert event["op"] == "adb.ready"
            assert event["args"] == {"include_build_id": True}
            readiness = _ready(OLD_BUILD if scenario == "wrong-build" else BUILD)
            if scenario == "ready-without-build":
                readiness.pop("build_id")
            await panel.answer(
                event["command_id"],
                "applied",
                result=readiness,
            )
        if unproved:
            with pytest.raises(InstallAdbError):
                await asyncio.wait_for(task, 2)
            return
    if scenario not in ("legacy", "legacy-bootstrap"):
        event = await _event(panel, task)
        assert event["op"] == "adb.release"
        assert event["args"] == {"sha256": SHA, "lease": LEASE}
        if scenario == "release-refused":
            await panel.answer(event["command_id"], "refused", code="expired")
        else:
            await panel.answer(
                event["command_id"],
                "applied",
                result={"released": scenario != "release-malformed"},
            )
    await _answer_identity(panel, task)
    target = await task
    assert target.serial == "SERIAL-1"
    if scenario in ("stale", "legacy-bootstrap"):
        assert bootstrap.await_count == 1
        assert bootstrap.call_args.args[0].serial == "SERIAL-1"
        source = PATH if scenario == "legacy-bootstrap" else MANAGED_PATH
        assert bootstrap.call_args.args[2:] == (source, SHA)
        assert bootstrap.call_args.kwargs["before_mutation"]()
        pin.assert_awaited_once()
        revalidate.assert_awaited_once()
    else:
        bootstrap.assert_not_awaited()
        pin.assert_not_awaited()


async def test_concurrent_target_releases_only_its_own_consumed_asset(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    pinned_bootstrap: tuple[AsyncMock, ...],
) -> None:
    entry, panel = await _panel(
        hass, hass_ws_client, hass_read_only_user, hass_read_only_access_token
    )
    address = normalize_address("panel.local")
    bootstrap = pinned_bootstrap[0]
    copying = asyncio.Event()
    finish_copy = asyncio.Event()

    async def copy(*args: Any, **kwargs: Any) -> bool:
        copying.set()
        await finish_copy.wait()
        return True

    bootstrap.side_effect = copy

    async def answer(task: asyncio.Task[Any], op: str, result: dict[str, Any]) -> None:
        event = await _event(panel, task)
        assert event["op"] == op
        await panel.answer(event["command_id"], "applied", result=result)

    async def acquire(task: asyncio.Task[Any], build: str, lease: str) -> None:
        await answer(task, "adb.ready", _ready(build))
        await answer(task, "adb.prepare", {**PREPARED, "lease": lease})

    async def release(task: asyncio.Task[Any], lease: str) -> None:
        event = await _event(panel, task)
        assert event["op"] == "adb.release"
        assert event["args"] == {"sha256": SHA, "lease": lease}
        await panel.answer(event["command_id"], "applied", result={"released": True})
        await _answer_identity(panel, task)
        assert (await task).serial == "SERIAL-1"

    first = asyncio.create_task(local_adb.async_target(hass, entry, address))
    second = None
    try:
        await acquire(first, OLD_BUILD, LEASE)
        await answer(first, "adb.recover", {"enabled": True})
        await asyncio.wait_for(copying.wait(), 2)

        second = asyncio.create_task(local_adb.async_target(hass, entry, address))
        second_lease = "e" * 32
        await acquire(second, BUILD, second_lease)
        await release(second, second_lease)
        assert not first.done()

        finish_copy.set()
        await answer(first, "adb.ready", _ready())
        await release(first, LEASE)
        bootstrap.assert_awaited_once()
    finally:
        for task in (first, second):
            if task is not None and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize(
    "stage,value",
    [
        ("ready", None),
        ("ready", True),
        ("ready", "B" * 64),
        ("ready", "short"),
        ("prepare", "short"),
        ("prepare", None),
        ("path", PATH),
        ("path", MANAGED_PATH + "/extra"),
        ("lease", None),
        ("lease", True),
        ("lease", "D" * 32),
        ("lease", "d" * 31),
        ("missing-lease", None),
        ("legacy-managed", None),
    ],
)
async def test_invalid_recovery_build_is_refused(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    stage: str,
    value: Any,
) -> None:
    entry, panel = await _panel(
        hass, hass_ws_client, hass_read_only_user, hass_read_only_access_token
    )
    bootstrap = AsyncMock()
    monkeypatch.setattr(local_adb_bootstrap, "async_bootstrap", bootstrap)
    task = asyncio.create_task(
        local_adb.async_target(hass, entry, normalize_address("panel.local"))
    )
    event = await _event(panel, task)
    assert event["op"] == "adb.ready"
    assert event["args"] == {"include_build_id": True}
    await panel.answer(
        event["command_id"],
        "applied",
        result=_ready(value if stage == "ready" else OLD_BUILD),
    )
    if stage != "ready":
        event = await _event(panel, task)
        assert event["op"] == "adb.prepare"
        assert event["args"] == {"leased": True}
        result = dict(PREPARED)
        if stage in ("missing-lease", "legacy-managed"):
            result.pop("lease")
            if stage == "missing-lease":
                result["path"] = PATH
            else:
                await panel.answer(event["command_id"], "refused", code="invalid_value")
                event = await _event(panel, task)
                assert event["op"] == "adb.prepare"
                assert event["args"] == {}
        else:
            result["build_id" if stage == "prepare" else stage] = value
        await panel.answer(
            event["command_id"],
            "applied",
            result=result,
        )
    with pytest.raises(InstallAdbError):
        await asyncio.wait_for(task, 2)
    bootstrap.assert_not_awaited()


@pytest.mark.parametrize("stage", ["adb.ready", "adb.prepare"])
@pytest.mark.parametrize(
    "outcome,code",
    [
        ("refused", "expired"),
        ("refused", "approval_denied"),
        ("failed", "invalid_value"),
    ],
)
async def test_build_opt_in_does_not_retry_authority_or_execution_failure(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    outcome: str,
    code: str,
    stage: str,
) -> None:
    entry, panel = await _panel(
        hass, hass_ws_client, hass_read_only_user, hass_read_only_access_token
    )
    task = asyncio.create_task(
        local_adb.async_target(hass, entry, normalize_address("panel.local"))
    )
    event = await _event(panel, task)
    assert event["op"] == "adb.ready"
    assert event["args"] == {"include_build_id": True}
    if stage == "adb.prepare":
        await panel.answer(event["command_id"], "applied", result=_ready())
        event = await _event(panel, task)
        assert event["op"] == "adb.prepare"
        assert event["args"] == {"leased": True}
    await panel.answer(event["command_id"], outcome, code=code)
    # A retry would leave the caller waiting for another response. Prove it
    # actually finished before checking its product-level refusal.
    await hass.async_block_till_done()
    try:
        assert task.done()
        with pytest.raises(InstallAdbError):
            await task
    finally:
        if not task.done():
            task.cancel()
