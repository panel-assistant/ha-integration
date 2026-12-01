"""Android's answer to the device admin claim, kept when the admin is not confirmed.

Each route the setup pass claims the admin on keeps what Android said: the
shell routes run the claim through the real ``/bin/sh`` stand-in of
test_deferred_admin.py with a refusing, silent or unreadable ``dpm``; the
helper route records what its typed reply carries. The answer is logged at
info and kept for the setup Repair's support report.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant import (
    adb_protocol,
    device_setup,
    local_adb,
    local_commands,
)
from custom_components.panel_assistant.adb_protocol import AdbInstallTarget
from custom_components.panel_assistant.const import CONF_DEVICE_SETUP_OWED

from .test_deferred_admin import PACKAGE, panel  # noqa: F401
from .test_device_setup_trigger import _issue, _open_setup_repair, _prepare, _set_up

ADMIN_GUIDANCE = (
    "Android did not confirm the device administrator. "
    "Allow the request on the panel if it appears, then select Submit."
)
_UNKNOWN = "Unknown admin: ComponentInfo{io.panelassistant.android/x.Receiver}"
# What dpm prints when it refuses, as captured from fleet panels on 2026-11-30
# with a receiver that does not exist: Android 14 exits 255 with the exception
# first; Android 8.1 exits 0 with its usage text first and the error last.
_REFUSALS = {
    "refusing": (
        "\\nException occurred while executing 'set-active-admin':\\n"
        f"java.lang.IllegalArgumentException: {_UNKNOWN}\\n"
        "\\tat android.os.Binder.execTransact(Binder.java:1304)\\n",
        255,
    ),
    "refusing_android8": (
        "usage: dpm [subcommand] [options]\\n"
        + "usage: dpm set-active-admin [ --user <USER_ID> | current ] <COMPONENT>\\n"
        * 12
        + f"\\n\\nError: {_UNKNOWN}\\n",
        0,
    ),
}


def _route(panel: Any, route: str, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    """Send the pass over one route; return the helper's command log if typed."""
    from .test_typed_pa_commands import FakeCommands, _target

    if route == "network":
        return None
    if route == "local_shell":
        target = AdbInstallTarget(
            panel.coordinator.client.address,
            "SERIAL-1",
            "Test Panel",
            "arm64-v8a",
            34,
            local_shell=adb_protocol.AdbDeviceAsync(None),
        )
        commands = None
    else:
        commands = FakeCommands(
            {
                "PA_IDENTITY": {"uid": "2000", "su": "absent"},
                "PA_ADMIN": {"admin": "unknown", "home": f"{PACKAGE}/.Home"},
            }
        )
        target = _target(commands)
    monkeypatch.setattr(local_adb, "async_target", AsyncMock(return_value=target))
    return commands


@pytest.mark.parametrize("route", ["network", "local_shell"])
@pytest.mark.parametrize(
    ("answer", "dpm", "readback"),
    [
        pytest.param(
            "refusing",
            "exit 255: Exception occurred while executing 'set-active-admin': "
            f"java.lang.IllegalArgumentException: {_UNKNOWN}",
            "admin not listed (dumpsys exit 0)",
            id="refusing",
        ),
        pytest.param(
            "refusing_android8",
            f"exit 0: Error: {_UNKNOWN}",
            "admin not listed (dumpsys exit 0)",
            id="refusing_android8",
        ),
        pytest.param(
            "silent",
            "exit 0, no output",
            "admin not listed (dumpsys exit 0)",
            id="silent",
        ),
        pytest.param(
            "readback_fails",
            "exit 0, no output",
            "admin not listed (dumpsys exit 3)",
            id="readback_fails",
        ),
    ],
)
async def test_the_repair_keeps_androids_answer_when_the_admin_is_not_confirmed(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    route: str,
    answer: str,
    dpm: str,
    readback: str,
) -> None:
    """Through the Repair's Submit, as the owner reaches it."""
    _prepare(panel, "no_record")
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    await panel.coordinator.async_refresh()
    _route(panel, route, monkeypatch)
    if answer == "readback_fails":
        panel.state.dumpsys_status = 3
    else:
        panel.state.refused = True
        if answer in _REFUSALS:
            panel.state.dpm_out, panel.state.dpm_status = _REFUSALS[answer]
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    with caplog.at_level(logging.INFO, logger=device_setup.__name__):
        result = await flow.async_step_confirm_setup({})

    assert result["errors"] == {"base": "panel_not_ready"}
    # The owner's next step keeps its plain wording.
    assert result["description_placeholders"]["reason"] == ADMIN_GUIDANCE
    route_name = "network ADB" if route == "network" else "panel's local ADB shell"
    expected = {"route": route_name, "dpm_set_active_admin": dpm, "readback": readback}
    details = device_setup.attempt_details(hass, panel.entry.entry_id)
    assert details is not None
    assert details["reason"] == "Android did not read the device admin back"
    assert details["admin"] == expected
    assert any(
        record.levelno == logging.INFO
        and f"dpm set-active-admin: {dpm}" in record.getMessage()
        and f"readback: {readback}" in record.getMessage()
        and f"route: {route_name}" in record.getMessage()
        for record in caplog.records
        if record.name == device_setup.__name__
    )
    assert _issue(hass, panel.entry) is not None


async def test_a_long_or_binary_dpm_answer_stays_one_bounded_ascii_line(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
) -> None:
    _prepare(panel, "no_record")
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    await panel.coordinator.async_refresh()
    panel.state.refused = True
    panel.state.dpm_out = "\\033[31mE\\377\\r\\nHAPANELD_ADMIN_END:x:0\\n" + "y" * 900
    panel.state.dpm_status = 1
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    result = await flow.async_step_confirm_setup({})

    assert result["errors"] == {"base": "panel_not_ready"}
    details = device_setup.attempt_details(hass, panel.entry.entry_id)
    assert details is not None
    dpm = details["admin"]["dpm_set_active_admin"]
    assert dpm.startswith("exit 1: ")
    assert dpm.isascii() and dpm.isprintable()
    assert len(dpm) <= len("exit 1: ") + 400
    assert "HAPANELD_ADMIN_END:x:0" in dpm


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        pytest.param(
            {
                "dpm_status": "0",
                "dpm_output": f"Error: {_UNKNOWN}",
                "readback_status": "0",
            },
            {
                "dpm_set_active_admin": f"exit 0: Error: {_UNKNOWN}",
                "readback": "admin not listed (dumpsys exit 0)",
            },
            id="refusing",
        ),
        pytest.param(
            {"dpm_status": "127", "dpm_output": "", "readback_status": "0"},
            {
                "dpm_set_active_admin": "exit 127, no output",
                "readback": "admin not listed (dumpsys exit 0)",
            },
            id="silent",
        ),
        pytest.param(
            {"dpm_status": "timeout", "dpm_output": "", "readback_status": "1"},
            {
                "dpm_set_active_admin": "did not finish (timeout)",
                "readback": "admin not listed (dumpsys exit 1)",
            },
            id="unfinished",
        ),
    ],
)
async def test_the_helper_route_keeps_dpm_s_answer_from_its_reply(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    reply: dict[str, str],
    expected: dict[str, str],
) -> None:
    """A helper that runs dpm replies its exit, output and the readback's exit."""
    _prepare(panel, "no_record")
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    await panel.coordinator.async_refresh()
    commands = _route(panel, "helper", monkeypatch)
    commands.replies["PA_ADMIN"] = {
        "admin": "unknown",
        "home": f"{PACKAGE}/.Home",
        **reply,
    }
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    with caplog.at_level(logging.INFO, logger=device_setup.__name__):
        result = await flow.async_step_confirm_setup({})

    assert result["errors"] == {"base": "panel_not_ready"}
    details = device_setup.attempt_details(hass, panel.entry.entry_id)
    assert details is not None
    assert details["admin"] == {"route": "panel helper (PA_ADMIN)", **expected}
    assert any(
        f"dpm set-active-admin: {expected['dpm_set_active_admin']}; "
        f"readback: {expected['readback']}" in record.getMessage()
        for record in caplog.records
        if record.name == device_setup.__name__ and record.levelno == logging.INFO
    )


@pytest.mark.parametrize("refusal", [False, True], ids=["unknown", "refused"])
async def test_the_helper_route_reports_what_its_reply_carries(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    refusal: bool,
) -> None:
    """An older helper runs dpm itself and replies with the readback only."""
    _prepare(panel, "no_record")
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    await panel.coordinator.async_refresh()
    commands = _route(panel, "helper", monkeypatch)
    if refusal:
        commands.replies["PA_ADMIN"] = local_commands.LocalCommandRefused("busy")
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    with caplog.at_level(logging.INFO, logger=device_setup.__name__):
        result = await flow.async_step_confirm_setup({})

    assert result["errors"] == {"base": "panel_not_ready"}
    assert ("PA_ADMIN", ()) in commands.calls
    details = device_setup.attempt_details(hass, panel.entry.entry_id)
    assert details is not None
    messages = [
        record.getMessage()
        for record in caplog.records
        if record.name == device_setup.__name__ and record.levelno == logging.INFO
    ]
    if refusal:
        # The helper's own refusal code is the claim's answer.
        assert details["admin"] == {
            "route": "panel helper (PA_ADMIN)",
            "readback": "helper refused: busy",
            "dpm_set_active_admin": "not reported by the panel app's helper",
        }
        assert any("readback: helper refused: busy" in m for m in messages)
    else:
        assert details["admin"] == {
            "route": "panel helper (PA_ADMIN)",
            "readback": "admin unknown",
            "dpm_set_active_admin": "not reported by the panel app's helper",
        }
        assert any("route: panel helper (PA_ADMIN)" in m for m in messages)


async def test_a_finished_pass_and_stop_asking_drop_the_kept_answer(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
) -> None:
    _prepare(panel, "no_record")
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    await panel.coordinator.async_refresh()
    panel.state.refused = True
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    await flow.async_step_confirm_setup({})
    assert device_setup.attempt_details(hass, panel.entry.entry_id) is not None
    panel.state.refused = False
    result = await flow.async_step_confirm_setup({})
    assert result["type"] == "create_entry"
    assert device_setup.attempt_details(hass, panel.entry.entry_id) is None

    panel.state.refused = True
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    (panel.directory / "admin").unlink()
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    await flow.async_step_confirm_setup({})
    assert device_setup.attempt_details(hass, panel.entry.entry_id) is not None
    await flow.async_step_stop_asking()
    assert device_setup.attempt_details(hass, panel.entry.entry_id) is None


@pytest.mark.parametrize(
    ("line", "described"),
    [
        ("dpm:listed:", "not run: Android already listed the admin"),
        (None, "not reported"),
        ("home:x", "not reported"),
        ("dpm:1:", "exit 1, no output"),
    ],
)
def test_the_kept_answer_reads_in_words(line: str | None, described: str) -> None:
    assert device_setup._dpm_answer(line) == described


@pytest.mark.parametrize("letter", ["r", "n", "c"])
async def test_a_backslash_in_androids_answer_is_kept_as_text(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    letter: str,
) -> None:
    """The answer line is printed, never echoed: no escape is expanded."""
    flow = await _owing_setup_repair(hass, panel)
    panel.state.refused = True
    # printf %b in the stand-in turns \\0134 into one literal backslash.
    panel.state.dpm_out = f"Error: C:\\0134{letter}ew"
    panel.state.dpm_status = 255
    await flow.async_step_confirm_setup({})
    details = device_setup.attempt_details(hass, panel.entry.entry_id)
    assert details is not None
    assert (
        details["admin"]["dpm_set_active_admin"] == f"exit 255: Error: C:\\{letter}ew"
    )


async def _end_what_is_owed(hass: HomeAssistant, panel: Any, how: str) -> None:  # noqa: F811
    """End the owed pass the way production does, without reading the report."""
    if how == "stop_asking":
        flow = await _open_setup_repair(hass, panel.entry)
        await flow.async_step_init()
        await flow.async_step_stop_asking()
    elif how == "finished":
        panel.state.refused = False
        flow = await _open_setup_repair(hass, panel.entry)
        await flow.async_step_init()
        assert (await flow.async_step_confirm_setup({}))["type"] == "create_entry"
        # The admin is listed now: take it away so the next pass claims again.
        (panel.directory / "admin").unlink()
        panel.state.refused = True
    elif how == "withdraw":
        device_setup.async_withdraw_owed(
            hass, panel.entry, panel.entry.data[CONF_DEVICE_SETUP_OWED]
        )
    assert CONF_DEVICE_SETUP_OWED not in panel.entry.data


def _admin_logged(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == device_setup.__name__
        and "dpm set-active-admin" in record.getMessage()
    ]


@pytest.mark.parametrize("how", ["stop_asking", "withdraw"])
async def test_a_try_running_when_the_pass_ends_keeps_and_logs_no_answer(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    how: str,
) -> None:
    """Even when another pass is owed before the old try returns."""
    flow = await _owing_setup_repair(hass, panel)
    panel.state.refused = True
    panel.state.dpm_out, panel.state.dpm_status = _REFUSALS["refusing"]
    panel.state.pause_at = "connect"
    running = hass.async_create_task(flow.async_step_confirm_setup({}))
    async with asyncio.timeout(5):
        await panel.state.paused.wait()
    await _end_what_is_owed(hass, panel, how)
    # A later operation owes the pass again before the old try returns.
    device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    with caplog.at_level(logging.INFO, logger=device_setup.__name__):
        panel.state.resume.set()
        async with asyncio.timeout(10):
            await running
            await hass.async_block_till_done(wait_background_tasks=True)
    assert device_setup.attempt_details(hass, panel.entry.entry_id) is None
    assert _admin_logged(caplog) == []


@pytest.mark.parametrize("how", ["stop_asking", "withdraw", "finished"])
async def test_an_ended_pass_never_lends_its_answer_to_the_next(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    how: str,
) -> None:
    """Ended, then owed again before anything read the report."""
    flow = await _owing_setup_repair(hass, panel)
    panel.state.refused = True
    await flow.async_step_confirm_setup({})
    assert device_setup.attempt_details(hass, panel.entry.entry_id) is not None
    await _end_what_is_owed(hass, panel, how)
    device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    assert device_setup.attempt_details(hass, panel.entry.entry_id) is None
    # The next pass's own try is reported.
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    await flow.async_step_confirm_setup({})
    assert device_setup.attempt_details(hass, panel.entry.entry_id) is not None


async def _owing_setup_repair(hass: HomeAssistant, panel: Any) -> Any:  # noqa: F811
    _prepare(panel, "no_record")
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    panel.entry.runtime_data = SimpleNamespace(coordinator=panel.coordinator)
    await panel.coordinator.async_refresh()
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    return flow


@pytest.mark.parametrize(
    ("answer", "dpm"),
    [
        pytest.param(
            "refusing_android8", f"exit 0: Error: {_UNKNOWN}", id="refusing_android8"
        ),
        pytest.param("silent", "exit 0, no output", id="silent"),
    ],
)
async def test_the_setup_repairs_report_carries_androids_answer(
    hass: HomeAssistant,
    aioclient_mock: Any,
    panel: Any,  # noqa: F811
    answer: str,
    dpm: str,
) -> None:
    """Send to the developer and the copy both carry what dpm said."""
    from custom_components.panel_assistant.support_report import (
        SUPPORT_REPORT_SEND_URL,
    )

    flow = await _owing_setup_repair(hass, panel)
    panel.state.refused = True
    if answer in _REFUSALS:
        panel.state.dpm_out, panel.state.dpm_status = _REFUSALS[answer]
    await flow.async_step_confirm_setup({})

    field = next(
        item
        for item in (await flow.async_step_support_report())["data_schema"].schema
        if item == "report"
    )
    copy = field.default()
    expected = f"device_setup.newest_attempt.admin.dpm_set_active_admin: {dpm}"
    assert expected in copy
    assert "device_setup.newest_attempt.admin.readback: admin not listed" in copy

    aioclient_mock.post(
        SUPPORT_REPORT_SEND_URL, status=201, json={"id": "PA-482913", "received": "x"}
    )
    await flow.async_step_send_report()
    result = await flow.async_step_send_report({})
    assert result["step_id"] == "report_sent", result.get("errors")
    body = aioclient_mock.mock_calls[0][2].decode("utf-8")
    assert expected in body
    assert "device_setup.newest_attempt.admin.route: network ADB" in body


async def test_a_pass_ending_while_the_claim_closes_keeps_and_logs_no_answer(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The pass ends after Android answered, before the try reports it."""
    flow = await _owing_setup_repair(hass, panel)
    panel.state.refused = True
    panel.state.dpm_out, panel.state.dpm_status = _REFUSALS["refusing"]
    close = adb_protocol.AdbDeviceAsync.close

    async def withdrawn_while_closing(device: Any) -> None:
        # Once: after dpm answered, while the claim's connection closes.
        if (
            panel.directory / "calls"
        ).exists() and CONF_DEVICE_SETUP_OWED in panel.entry.data:
            device_setup.async_withdraw_owed(
                hass, panel.entry, panel.entry.data[CONF_DEVICE_SETUP_OWED]
            )
            device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
        await close(device)

    monkeypatch.setattr(adb_protocol.AdbDeviceAsync, "close", withdrawn_while_closing)
    with caplog.at_level(logging.INFO, logger=device_setup.__name__):
        await flow.async_step_confirm_setup({})
    assert (panel.directory / "calls").read_text().count("set-active-admin") == 1
    assert device_setup.attempt_details(hass, panel.entry.entry_id) is None
    assert _admin_logged(caplog) == []


@pytest.mark.parametrize("reowe", [False, True], ids=["ended", "owed_again"])
async def test_an_open_send_confirmation_never_uploads_an_ended_passs_answer(
    hass: HomeAssistant,
    aioclient_mock: Any,
    panel: Any,  # noqa: F811
    reowe: bool,
) -> None:
    """Withdrawn while the Send confirmation is open: it is built again."""
    from custom_components.panel_assistant.support_report import (
        SUPPORT_REPORT_SEND_URL,
    )

    flow = await _owing_setup_repair(hass, panel)
    panel.state.refused = True
    panel.state.dpm_out, panel.state.dpm_status = _REFUSALS["refusing_android8"]
    await flow.async_step_confirm_setup({})
    aioclient_mock.post(
        SUPPORT_REPORT_SEND_URL, status=201, json={"id": "PA-482913", "received": "x"}
    )
    await flow.async_step_send_report()
    device_setup.async_withdraw_owed(
        hass, panel.entry, panel.entry.data[CONF_DEVICE_SETUP_OWED]
    )
    if reowe:
        device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    shown = await flow.async_step_send_report({})
    # Nothing was sent: the owner sees the confirmation built for now.
    assert shown["step_id"] == "send_report"
    assert aioclient_mock.call_count == 0
    result = await flow.async_step_send_report({})
    assert result["step_id"] == "report_sent"
    body = aioclient_mock.mock_calls[0][2].decode("utf-8")
    assert "dpm_set_active_admin" not in body


async def test_a_try_of_a_removed_entry_keeps_and_logs_no_answer(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The removed entry's object still says the pass is owed; it is not."""
    flow = await _owing_setup_repair(hass, panel)
    panel.state.refused = True
    panel.state.pause_at = "connect"
    running = hass.async_create_task(flow.async_step_confirm_setup({}))
    async with asyncio.timeout(5):
        await panel.state.paused.wait()
    await hass.config_entries.async_remove(panel.entry.entry_id)
    with caplog.at_level(logging.INFO, logger=device_setup.__name__):
        panel.state.resume.set()
        async with asyncio.timeout(10):
            await running
    assert (panel.directory / "calls").read_text().count("set-active-admin") == 1
    assert CONF_DEVICE_SETUP_OWED in panel.entry.data
    assert device_setup.attempt_details(hass, panel.entry.entry_id) is None
    assert _admin_logged(caplog) == []


def _kept(entry_id: str) -> dict[str, bool]:
    """What the setup Repair holds in memory for one entry."""
    return {
        "owed_pass": entry_id in device_setup._DEBT,
        "answer": entry_id in device_setup._LAST_ATTEMPT,
        "tries": bool(device_setup.recent_tries(entry_id)),
        "pass_count": entry_id in device_setup._PASSES,
        "reason": entry_id in device_setup._LAST_REASON,
    }


_NOTHING = dict.fromkeys(
    ("owed_pass", "answer", "tries", "pass_count", "reason"), False
)


async def _loaded_and_refused(hass: HomeAssistant, panel: Any) -> Any:  # noqa: F811
    """A loaded entry owing the pass, its Repair open after one refused try."""
    _prepare(panel, "no_record")
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    hass.config_entries.async_update_entry(
        panel.entry,
        data={**panel.entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    await _set_up(hass, panel.entry)
    panel.state.refused = True
    panel.state.dpm_out, panel.state.dpm_status = _REFUSALS["refusing_android8"]
    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    return flow


async def test_removing_the_entry_forgets_its_tries_answer_and_owed_pass(
    hass: HomeAssistant,
    aioclient_mock: Any,
    panel: Any,  # noqa: F811
) -> None:
    """Removed through Home Assistant: nothing of the setup Repair stays behind.

    The Repair left open across the removal has nothing to copy or send.
    """
    flow = await _loaded_and_refused(hass, panel)
    await flow.async_step_confirm_setup({})
    entry_id = panel.entry.entry_id
    kept = _kept(entry_id)
    assert kept["owed_pass"] and kept["answer"] and kept["tries"]

    await hass.config_entries.async_remove(entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _kept(entry_id) == _NOTHING

    assert (await flow.async_step_support_report())["reason"] == "report_cleared"
    assert (await flow.async_step_send_report())["reason"] == "report_cleared"
    assert (await flow.async_step_send_report({}))["reason"] == "report_cleared"
    assert aioclient_mock.call_count == 0
    assert _kept(entry_id) == _NOTHING


async def test_a_try_returning_after_removal_leaves_nothing_behind(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Started before the removal, refused after it: recorded nowhere."""
    flow = await _loaded_and_refused(hass, panel)
    panel.state.pause_at = "connect"
    running = hass.async_create_task(flow.async_step_confirm_setup({}))
    async with asyncio.timeout(5):
        await panel.state.paused.wait()
    entry_id = panel.entry.entry_id
    assert _kept(entry_id)["owed_pass"]
    await hass.config_entries.async_remove(entry_id)
    with caplog.at_level(logging.INFO, logger=device_setup.__name__):
        panel.state.resume.set()
        async with asyncio.timeout(10):
            await running
        await hass.async_block_till_done(wait_background_tasks=True)
    assert (panel.directory / "calls").read_text().count("set-active-admin") == 1
    assert _kept(entry_id) == _NOTHING
    assert _admin_logged(caplog) == []


async def test_a_reload_keeps_the_owed_pass_and_its_answer(
    hass: HomeAssistant,
    aioclient_mock: Any,
    panel: Any,  # noqa: F811
) -> None:
    """Unload and setup again are not removal: the Repair still reports the try."""
    from custom_components.panel_assistant.support_report import (
        SUPPORT_REPORT_SEND_URL,
    )

    flow = await _loaded_and_refused(hass, panel)
    await flow.async_step_confirm_setup({})
    entry_id = panel.entry.entry_id
    owed_pass = device_setup._DEBT[entry_id]
    answer = device_setup.attempt_details(hass, entry_id)
    tries = device_setup.recent_tries(entry_id)
    assert answer is not None and tries

    assert await hass.config_entries.async_unload(entry_id)
    await _set_up(hass, panel.entry)
    assert device_setup._DEBT[entry_id] is owed_pass
    assert device_setup.attempt_details(hass, entry_id) == answer
    assert device_setup.recent_tries(entry_id) == tries

    flow = await _open_setup_repair(hass, panel.entry)
    await flow.async_step_init()
    aioclient_mock.post(
        SUPPORT_REPORT_SEND_URL, status=201, json={"id": "PA-482913", "received": "x"}
    )
    await flow.async_step_send_report()
    result = await flow.async_step_send_report({})
    assert result["step_id"] == "report_sent", result.get("errors")
    body = aioclient_mock.mock_calls[0][2].decode("utf-8")
    assert (
        f"device_setup.newest_attempt.admin.dpm_set_active_admin: exit 0: "
        f"Error: {_UNKNOWN}" in body
    )
    await hass.config_entries.async_unload(entry_id)


async def _failing_shell(_device: Any, _command: str, **_kwargs: Any) -> Any:
    """The connection drops at the first command, after it opened."""
    raise TimeoutError
    yield  # an async generator, as the real one is


async def test_a_try_failing_after_removal_keeps_no_reason(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADB fails after the removal and the Repair is closed mid-close.

    The Repair would have consumed the reason; cancelled, it never does.
    """
    flow = await _loaded_and_refused(hass, panel)
    entry_id = panel.entry.entry_id
    device_class = adb_protocol.AdbDeviceAsync
    closing, never = asyncio.Event(), asyncio.Event()

    async def held_close(device: Any) -> None:
        closing.set()
        await never.wait()

    monkeypatch.setattr(device_class, "streaming_shell", _failing_shell)
    monkeypatch.setattr(device_class, "close", held_close)
    panel.state.pause_at = "connect"
    running = hass.async_create_task(flow.async_step_confirm_setup({}))
    async with asyncio.timeout(5):
        await panel.state.paused.wait()
    await hass.config_entries.async_remove(entry_id)
    panel.state.resume.set()
    async with asyncio.timeout(5):
        await closing.wait()
    running.cancel()
    with suppress(asyncio.CancelledError):
        await running
    assert entry_id not in device_setup._LAST_REASON
    assert _kept(entry_id) == _NOTHING


async def test_a_live_repairs_failed_try_still_explains_itself(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The removal guard leaves the live Repair's guidance as it was."""
    flow = await _loaded_and_refused(hass, panel)
    monkeypatch.setattr(adb_protocol.AdbDeviceAsync, "streaming_shell", _failing_shell)
    result = await flow.async_step_confirm_setup({})
    assert result["errors"] == {"base": "panel_not_ready"}
    assert result["description_placeholders"]["reason"] == (
        "Setup could not finish. Check the panel for a setup or approval prompt, "
        "then select Submit."
    )
    await hass.config_entries.async_unload(panel.entry.entry_id)


@pytest.mark.parametrize("history", ["untried", "finished_before"])
async def test_removing_any_entry_leaves_no_setup_memory(
    hass: HomeAssistant,
    panel: Any,  # noqa: F811
    history: str,
) -> None:
    """Never tried, or its last pass finished long before: nothing stays."""
    _prepare(panel, "no_record")
    (panel.directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    await _set_up(hass, panel.entry)
    entry_id = panel.entry.entry_id
    if history == "finished_before":
        device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_INSTALL)
        device_setup.async_withdraw_owed(hass, panel.entry, device_setup.OWED_INSTALL)
        assert _kept(entry_id)["pass_count"]
    await hass.config_entries.async_remove(entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _kept(entry_id) == _NOTHING
