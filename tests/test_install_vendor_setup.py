"""HOME and the Meta Portal's vendor setup on the network install path.

Each test runs the real shell programs against the stand-in panel, through
the same launch and repair calls an install, an update and Repairs make.
"""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from adb_shell.auth.sign_pythonrsa import PythonRSASigner

from custom_components.panel_assistant import vendor_provisioning
from custom_components.panel_assistant.adb_protocol import (
    AdbInstallTarget,
    AdbRootMode,
    InstallAdbError,
    InstallAdbErrorCode,
    LaunchOutcome,
)
from custom_components.panel_assistant.home_chooser import CHOOSER_DUMP
from custom_components.panel_assistant.install_adb import (
    async_launch_installed_app,
    async_repair_installed_app_permissions,
    async_restore_vendor_setup,
)
from custom_components.panel_assistant.release import InstallDescriptor

from .install_adb_fakes import (
    NONCES,
    FakeDevice,
    _identity_root_output,
    _install_fakes,
    _notifications_output,
    _permissions_output,
    _single_output,
)
from .test_install_adb import (  # noqa: F401 - fixtures resolve by parameter name
    descriptor,
    signer,
    target,
)
from .test_install_adb_grants import _run_on_stand_in_panel, _seed_granted_panel

_META_COMPONENTS = vendor_provisioning.META_SCREENSAVER_COMPONENTS
_META_DEFAULT = vendor_provisioning.META_SCREENSAVER_DEFAULT_COMPONENT
_CONTROL_CENTER = vendor_provisioning.META_CONTROL_CENTER
_SHELLY = vendor_provisioning.SHELLY_LAUNCHER
_SETUP_WARNING = "Meta Portal setup"
_SHELLY_WARNING = "Shelly setup"
_VERIFIER = "package_verifier_enable"


@pytest.fixture(autouse=True)
def _verifier_record_in_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Move the verifier record's fixed path into the test's state directory."""
    monkeypatch.setattr(
        vendor_provisioning,
        "META_VERIFIER_RECORD",
        str(tmp_path / "verifier-record"),
    )


_HOME_WARNING = "its home screen"


class _PanelDevice(FakeDevice):
    """Runs every program the installer sends on the stand-in panel.

    The restore record's and the chooser dump's fixed paths on the panel are
    moved into the test's state directory; nothing else in the program is
    changed.
    """

    def __init__(self, state: Path) -> None:
        super().__init__([])
        self.state = state

    async def streaming_shell(
        self, command: str, **kwargs: Any
    ) -> AsyncIterator[bytes]:
        self.commands.append(command)
        self.shell_kwargs.append(kwargs)
        match = re.search(r"HAPANELD_([A-Z_]+?)_BEGIN:([0-9a-f]{32})", command)
        assert match is not None, command
        prefix, nonce = match.groups()
        if prefix == "POSTURE":
            yield _identity_root_output(nonce)
        elif prefix == "PACKAGE":
            yield _single_output(
                "PACKAGE", nonce, ["package:/data/app/ha-paneld/base.apk"], 0
            )
        elif prefix == "LAUNCH":
            yield _single_output("LAUNCH", nonce, ["Status: ok"], 0)
        else:
            assert prefix in (
                "NOTIFICATIONS",
                "PERMISSIONS",
                "SHELLY_LOCKDOWN",
                "VENDOR",
                "VENDOR_RESTORE",
            ), command
            yield _run_on_stand_in_panel(
                command.replace(
                    vendor_provisioning.META_RESTORE_RECORD,
                    str(self.state / "restore-record"),
                )
                .replace(CHOOSER_DUMP, str(self.state / "chooser-dump.xml"))
                .replace(
                    vendor_provisioning.SHELLY_RESTORE_RECORD,
                    str(self.state / "shelly-record"),
                ),
                self.state,
            )


#: The HOME activity of the build under test, whose classes are in the old
#: namespace.
_DASHBOARD = "io.panelassistant.android/io.github.maxlyth.hapaneld.DashboardActivity"


def _portal(state: Path, *, components: str = _META_COMPONENTS) -> None:
    """A Portal as Meta ships it: both dreams set, the swipe-up bar allowed."""
    (state / "prop.ro.product.device").write_text("omni\n")
    (state / "screensaver_components").write_text(components + "\n")
    (state / "screensaver_default_component").write_text(_META_DEFAULT + "\n")
    (state / f"package.{_CONTROL_CENTER}").touch()
    (state / f"appop.{_CONTROL_CENTER}.SYSTEM_ALERT_WINDOW").write_text("allow\n")
    (state / _VERIFIER).write_text("1\n")


def _calls(state: Path) -> list[str]:
    path = state / "calls"
    return path.read_text().splitlines() if path.exists() else []


def _value(state: Path, name: str) -> str | None:
    path = state / name
    return path.read_text().rstrip("\n") if path.exists() else None


async def _launch(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    state: Path,
) -> _PanelDevice:
    fake = _PanelDevice(state)
    _install_fakes(monkeypatch, [fake])
    outcome = await async_launch_installed_app(
        target, signer, descriptor, expected_root_mode=AdbRootMode.ROOTLESS
    )
    assert outcome is LaunchOutcome.STARTED
    return fake


async def test_any_panel_is_given_the_app_as_home_and_no_meta_setup(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    (tmp_path / "feature.android.hardware.microphone").write_text("true\n")

    fake = await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    calls = _calls(tmp_path)
    assert f"cmd package set-home-activity {_DASHBOARD}" in calls
    assert _value(tmp_path, "home") == _DASHBOARD
    assert "pm grant io.panelassistant.android android.permission.RECORD_AUDIO" in calls
    assert not any("HAPANELD_VENDOR" in command for command in fake.commands)
    assert not any("screensaver" in call or _CONTROL_CENTER in call for call in calls)
    assert _HOME_WARNING not in caplog.text
    # HOME is claimed before the app starts, so its first start is as HOME.
    assert "am start" in fake.commands[-1]


@pytest.mark.parametrize("codename", ["omni", "aloha", "cipher", "terry"])
async def test_a_portal_gets_the_four_steps_read_back_and_recorded(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    codename: str,
) -> None:
    _portal(tmp_path)
    (tmp_path / "prop.ro.product.device").write_text(f"{codename}\n")
    (tmp_path / "feature.android.hardware.microphone").write_text("true\n")

    fake = await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    assert _value(tmp_path, "home") == _DASHBOARD
    assert (
        _value(
            tmp_path,
            "permission.io.panelassistant.android.android.permission.RECORD_AUDIO",
        )
        == "true"
    )
    assert _value(tmp_path, "screensaver_components") == ""
    assert _value(tmp_path, "screensaver_default_component") == ""
    assert _value(tmp_path, f"appop.{_CONTROL_CENTER}.SYSTEM_ALERT_WINDOW") == "deny"
    assert _value(tmp_path, "restore-record") == "\n".join(
        (
            f"screensaver_components={_META_COMPONENTS}",
            f"screensaver_default_component={_META_DEFAULT}",
            "controlcenter_overlay=allow",
        )
    )
    # Meta's verifier would refuse the app's own updates: off, with Meta's on.
    assert _value(tmp_path, _VERIFIER) == "0"
    assert _value(tmp_path, "verifier-record") == f"{_VERIFIER}=1"
    vendor = [i for i, c in enumerate(fake.commands) if "HAPANELD_VENDOR_BEGIN" in c]
    launch = [i for i, c in enumerate(fake.commands) if "HAPANELD_LAUNCH_BEGIN" in c]
    assert len(vendor) == 1 and vendor[0] < launch[0]
    assert _SETUP_WARNING not in caplog.text
    assert _HOME_WARNING not in caplog.text


async def test_a_retry_or_update_on_a_portal_writes_nothing_more(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    # A dream the owner chose, not Meta's default, so a record made again
    # from the blanked values would differ from the first.
    _portal(tmp_path, components="com.example.dreams/.Photos")
    _seed_granted_panel(tmp_path, descriptor.package_id, descriptor.launch_component)
    await _launch(monkeypatch, signer, target, descriptor, tmp_path)
    record = _value(tmp_path, "restore-record")
    assert "screensaver_components=com.example.dreams/.Photos" in record
    (tmp_path / "calls").unlink()

    await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    assert _calls(tmp_path) == []
    # The blanked values are never recorded as Meta's.
    assert _value(tmp_path, "restore-record") == record
    # The verifier's record still holds Meta's value, never the 0 written.
    assert _value(tmp_path, "verifier-record") == f"{_VERIFIER}=1"
    assert _SETUP_WARNING not in caplog.text


async def test_an_update_that_dropped_home_has_it_claimed_again(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    tmp_path: Path,
) -> None:
    _portal(tmp_path)
    _seed_granted_panel(tmp_path, descriptor.package_id, descriptor.launch_component)
    # Android forgets the preferred HOME when the set of packages changes.
    (tmp_path / "home").unlink()
    _install_fakes(monkeypatch, [_PanelDevice(tmp_path)])

    await async_repair_installed_app_permissions(
        target, signer, descriptor, expected_root_mode=AdbRootMode.ROOTLESS
    )

    assert _calls(tmp_path)[0] == f"cmd package set-home-activity {_DASHBOARD}"
    assert _value(tmp_path, "home") == _DASHBOARD


async def test_a_home_android_does_not_keep_is_reported_and_the_app_still_starts(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    (tmp_path / "refuse.home").touch()

    await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    assert _HOME_WARNING in caplog.text


async def test_values_someone_already_blanked_are_recorded_as_metas(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    tmp_path: Path,
) -> None:
    _portal(tmp_path, components="")

    await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    assert (
        f"screensaver_components={_META_COMPONENTS}"
        in _value(tmp_path, "restore-record").splitlines()
    )


async def test_a_record_that_cannot_be_written_leaves_meta_untouched(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    _portal(tmp_path)
    # The record's directory is missing, so the write cannot land.
    real = _PanelDevice.streaming_shell

    async def unwritable(
        self: _PanelDevice, command: str, **kwargs: Any
    ) -> AsyncIterator[bytes]:
        async for chunk in real(
            self,
            command.replace(
                vendor_provisioning.META_RESTORE_RECORD,
                str(self.state / "missing" / "record"),
            ),
            **kwargs,
        ):
            yield chunk

    monkeypatch.setattr(_PanelDevice, "streaming_shell", unwritable)

    await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    assert _value(tmp_path, "screensaver_components") == _META_COMPONENTS
    assert _value(tmp_path, f"appop.{_CONTROL_CENTER}.SYSTEM_ALERT_WINDOW") == "allow"
    assert _SETUP_WARNING in caplog.text


async def test_hand_back_restores_metas_values_once(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    tmp_path: Path,
) -> None:
    _portal(tmp_path)
    await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    _install_fakes(monkeypatch, [_PanelDevice(tmp_path), _PanelDevice(tmp_path)])
    assert await async_restore_vendor_setup(target, signer) == "restored"

    assert _value(tmp_path, "screensaver_components") == _META_COMPONENTS
    assert _value(tmp_path, "screensaver_default_component") == _META_DEFAULT
    assert _value(tmp_path, f"appop.{_CONTROL_CENTER}.SYSTEM_ALERT_WINDOW") == "allow"
    assert not (tmp_path / "restore-record").exists()
    assert _value(tmp_path, _VERIFIER) == "1"
    assert not (tmp_path / "verifier-record").exists()
    # A retry finds nothing left to put back.
    assert await async_restore_vendor_setup(target, signer) == "none"


async def test_a_hand_back_answer_in_no_known_shape_is_an_unreachable_panel(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
) -> None:
    _install_fakes(
        monkeypatch,
        [
            FakeDevice(
                [
                    _identity_root_output(NONCES[0]),
                    _single_output("VENDOR_RESTORE", NONCES[1], ["maybe"], 0),
                ]
            )
        ],
    )

    with pytest.raises(InstallAdbError) as raised:
        await async_restore_vendor_setup(target, signer)

    assert raised.value.code is InstallAdbErrorCode.TARGET_UNREACHABLE


async def test_hand_back_on_a_panel_never_changed_touches_nothing(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    tmp_path: Path,
) -> None:
    _install_fakes(monkeypatch, [_PanelDevice(tmp_path)])

    assert await async_restore_vendor_setup(target, signer) == "none"
    assert _calls(tmp_path) == []


def test_an_unset_dream_is_restored_as_unset(tmp_path: Path) -> None:
    (tmp_path / "prop.ro.product.device").write_text("aloha\n")
    record = tmp_path / "restore-record"

    def run(program: str) -> bytes:
        return _run_on_stand_in_panel(
            program.replace(vendor_provisioning.META_RESTORE_RECORD, str(record)),
            tmp_path,
        )

    run(vendor_provisioning.vendor_setup_command("0" * 32))
    assert "screensaver_components=null" in record.read_text().splitlines()
    assert _value(tmp_path, "screensaver_components") == ""

    restored = run(vendor_provisioning.vendor_restore_command("1" * 32))

    assert b"\nrestored\n" in restored
    assert not (tmp_path / "screensaver_components").exists()
    assert "settings delete secure screensaver_components" in _calls(tmp_path)


def _setup_then_restore(state: Path, before_restore: str | None = None) -> bytes:
    """Run the setup and then the hand-back program on one stand-in Portal."""
    record = state / "restore-record"

    def run(program: str) -> bytes:
        return _run_on_stand_in_panel(
            program.replace(vendor_provisioning.META_RESTORE_RECORD, str(record)),
            state,
        )

    run(vendor_provisioning.vendor_setup_command("0" * 32))
    assert record.exists()
    if before_restore is not None:
        (state / before_restore).write_text("garbage\n")
    return run(vendor_provisioning.vendor_restore_command("1" * 32))


@pytest.mark.parametrize(
    "fault",
    [
        # Android refuses to put the saved mode back: the bar stays denied.
        "refuse.SYSTEM_ALERT_WINDOW",
        # The mode is put back but cannot be read: nothing proves it.
        "unreadable.SYSTEM_ALERT_WINDOW",
        "read_fail.SYSTEM_ALERT_WINDOW",
    ],
)
def test_an_overlay_not_read_back_as_recorded_keeps_the_record(
    tmp_path: Path, fault: str
) -> None:
    _portal(tmp_path)

    restored = _setup_then_restore(tmp_path, fault)

    assert b"\nunrestored\n" in restored
    assert "controlcenter_overlay=allow" in _value(tmp_path, "restore-record")


def test_an_overlay_read_back_as_another_mode_keeps_the_record(
    tmp_path: Path,
) -> None:
    _portal(tmp_path)
    # Android accepts the write but keeps a different mode than the one saved.
    record = tmp_path / "restore-record"
    _run_on_stand_in_panel(
        vendor_provisioning.vendor_setup_command("0" * 32).replace(
            vendor_provisioning.META_RESTORE_RECORD, str(record)
        ),
        tmp_path,
    )
    record.write_text(record.read_text().replace("=allow", "=ignore"))
    (tmp_path / "refuse.SYSTEM_ALERT_WINDOW").touch()
    (tmp_path / f"appop.{_CONTROL_CENTER}.SYSTEM_ALERT_WINDOW").write_text("allow\n")

    restored = _run_on_stand_in_panel(
        vendor_provisioning.vendor_restore_command("1" * 32).replace(
            vendor_provisioning.META_RESTORE_RECORD, str(record)
        ),
        tmp_path,
    )

    assert b"\nunrestored\n" in restored
    assert record.exists()


def test_a_control_centre_recorded_absent_is_restored_while_still_absent(
    tmp_path: Path,
) -> None:
    _portal(tmp_path)
    (tmp_path / f"package.{_CONTROL_CENTER}").unlink()

    restored = _setup_then_restore(tmp_path)

    assert b"\nrestored\n" in restored
    assert not (tmp_path / "restore-record").exists()
    assert not any(_CONTROL_CENTER in call for call in _calls(tmp_path))


def test_a_control_centre_recorded_absent_that_appeared_keeps_the_record(
    tmp_path: Path,
) -> None:
    _portal(tmp_path)
    (tmp_path / f"package.{_CONTROL_CENTER}").unlink()
    record = tmp_path / "restore-record"
    _run_on_stand_in_panel(
        vendor_provisioning.vendor_setup_command("0" * 32).replace(
            vendor_provisioning.META_RESTORE_RECORD, str(record)
        ),
        tmp_path,
    )
    # Meta's package arrived since, and its mode is no longer the one recorded.
    (tmp_path / f"package.{_CONTROL_CENTER}").touch()
    (tmp_path / f"appop.{_CONTROL_CENTER}.SYSTEM_ALERT_WINDOW").write_text("deny\n")

    restored = _run_on_stand_in_panel(
        vendor_provisioning.vendor_restore_command("1" * 32).replace(
            vendor_provisioning.META_RESTORE_RECORD, str(record)
        ),
        tmp_path,
    )

    assert b"\nunrestored\n" in restored
    assert record.exists()


async def test_hand_back_that_cannot_restore_the_bar_reports_it_and_keeps_the_record(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    tmp_path: Path,
) -> None:
    _portal(tmp_path)
    await _launch(monkeypatch, signer, target, descriptor, tmp_path)
    (tmp_path / "unreadable.SYSTEM_ALERT_WINDOW").write_text("garbage\n")

    _install_fakes(monkeypatch, [_PanelDevice(tmp_path)])
    assert await async_restore_vendor_setup(target, signer) == "unrestored"

    assert (tmp_path / "restore-record").exists()


#: The chooser a Portal showed on 2026-10-11 after set-home-activity, Always
#: at [772,601][862,646]; the build under test is labelled ha-paneld.
_CHOOSER = (
    (Path(__file__).parent / "fixtures" / "portal_home_chooser.xml")
    .read_text()
    .replace("Panel Assistant", "ha-paneld")
)


def _chooser_panel(state: Path, chooser: str = _CHOOSER) -> None:
    """A Portal that keeps HOME on Android's chooser after set-home-activity."""
    _portal(state)
    (state / "refuse.home").touch()
    (state / "chooser.xml").write_text(chooser)
    (state / "chooser.tap").write_text("817 623\n")
    (state / "chooser.home").write_text(_DASHBOARD + "\n")


async def test_a_chooser_offering_the_app_has_its_always_pressed_once(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    _chooser_panel(tmp_path)

    await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    assert _value(tmp_path, "home") == _DASHBOARD
    calls = _calls(tmp_path)
    assert calls.index("input keyevent 3") < calls.index("input tap 817 623")
    # Always itself opened the dashboard: nothing is dismissed.
    assert "input keyevent 4" not in calls
    assert not (tmp_path / "chooser-dump.xml").exists()
    assert _HOME_WARNING not in caplog.text

    (tmp_path / "calls").unlink()
    await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    assert not any(call.startswith("input") for call in _calls(tmp_path))


@pytest.mark.parametrize(
    ("chooser", "outcome"),
    [
        # Android preselected another launcher: its Always must never be pressed.
        (
            _CHOOSER.replace("Use ha-paneld as Home", "Use Portal Launcher as Home"),
            "other_app",
        ),
        # No Always button to press.
        (
            _CHOOSER.replace("android:id/button_always", "android:id/button_other"),
            "no_button",
        ),
        # Always is greyed out until something is chosen.
        (
            _CHOOSER.replace(
                'text="Always" resource-id="android:id/button_always" '
                'class="android.widget.Button" package="android" content-desc="" '
                'checkable="false" checked="false" clickable="true" enabled="true"',
                'text="Always" resource-id="android:id/button_always" '
                'class="android.widget.Button" package="android" content-desc="" '
                'checkable="false" checked="false" clickable="true" enabled="false"',
            ),
            "no_button",
        ),
    ],
)
async def test_a_chooser_not_offering_the_app_is_dismissed_untouched(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    chooser: str,
    outcome: str,
) -> None:
    assert chooser != _CHOOSER
    _chooser_panel(tmp_path, chooser)

    await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    calls = _calls(tmp_path)
    assert "input keyevent 3" in calls
    assert not any(call.startswith("input tap") for call in calls)
    assert "input keyevent 4" in calls
    assert _value(tmp_path, "home") is None
    assert f"{_HOME_WARNING} ({outcome})" in caplog.text


async def test_a_verifier_already_off_is_recorded_as_metas_on(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    _portal(tmp_path)
    (tmp_path / _VERIFIER).write_text("0\n")

    await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    assert _value(tmp_path, "verifier-record") == f"{_VERIFIER}=1"
    assert f"settings put global {_VERIFIER} 0" not in _calls(tmp_path)
    assert _SETUP_WARNING not in caplog.text


async def test_a_portal_set_up_before_the_verifier_step_gains_its_record(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    _portal(tmp_path)
    _seed_granted_panel(tmp_path, descriptor.package_id, descriptor.launch_component)
    old_record = (
        f"screensaver_components={_META_COMPONENTS}\n"
        f"screensaver_default_component={_META_DEFAULT}\n"
        "controlcenter_overlay=allow\n"
    )
    (tmp_path / "restore-record").write_text(old_record)
    for name in ("screensaver_components", "screensaver_default_component"):
        (tmp_path / name).write_text("\n")
    (tmp_path / f"appop.{_CONTROL_CENTER}.SYSTEM_ALERT_WINDOW").write_text("deny\n")

    await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    # The old record is written once and left as it was.
    assert (tmp_path / "restore-record").read_text() == old_record
    assert _value(tmp_path, "verifier-record") == f"{_VERIFIER}=1"
    assert _value(tmp_path, _VERIFIER) == "0"
    assert _calls(tmp_path) == [f"settings put global {_VERIFIER} 0"]
    assert _SETUP_WARNING not in caplog.text


async def test_a_verifier_not_read_back_keeps_its_record(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    tmp_path: Path,
) -> None:
    _portal(tmp_path)
    await _launch(monkeypatch, signer, target, descriptor, tmp_path)
    (tmp_path / f"refuse.{_VERIFIER}").touch()

    _install_fakes(monkeypatch, [_PanelDevice(tmp_path)])
    assert await async_restore_vendor_setup(target, signer) == "unrestored"

    assert _value(tmp_path, _VERIFIER) == "0"
    assert _value(tmp_path, "verifier-record") == f"{_VERIFIER}=1"
    # The screensaver half did read back, so only its record is gone.
    assert not (tmp_path / "restore-record").exists()


def test_an_unset_verifier_is_restored_as_unset(tmp_path: Path) -> None:
    _portal(tmp_path)
    (tmp_path / _VERIFIER).unlink()

    restored = _setup_then_restore(tmp_path)

    assert _calls(tmp_path).count(f"settings put global {_VERIFIER} 0") == 1
    assert b"\nrestored\n" in restored
    assert not (tmp_path / _VERIFIER).exists()
    assert f"settings delete global {_VERIFIER}" in _calls(tmp_path)
    assert not (tmp_path / "verifier-record").exists()


async def test_a_verifier_that_stays_on_is_reported(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    _portal(tmp_path)
    (tmp_path / f"refuse.{_VERIFIER}").touch()

    await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    assert _value(tmp_path, _VERIFIER) == "1"
    assert _SETUP_WARNING in caplog.text


async def test_a_verifier_record_that_cannot_be_written_is_reported(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    _portal(tmp_path)
    # Already off, so only the missing record keeps setup from converging.
    (tmp_path / _VERIFIER).write_text("0\n")
    real = _PanelDevice.streaming_shell

    async def unwritable(
        self: _PanelDevice, command: str, **kwargs: Any
    ) -> AsyncIterator[bytes]:
        async for chunk in real(
            self,
            command.replace(
                vendor_provisioning.META_VERIFIER_RECORD,
                str(self.state / "missing" / "verifier"),
            ),
            **kwargs,
        ):
            yield chunk

    monkeypatch.setattr(_PanelDevice, "streaming_shell", unwritable)

    await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    assert not (tmp_path / "verifier-record").exists()
    assert _SETUP_WARNING in caplog.text


def _shelly(state: Path, overlay: str = "allow") -> None:
    """A Shelly Wall Display: its launcher installed, drawing its overlay."""
    (state / "prop.ro.product.device").write_text("Jenna\n")
    (state / f"package.{_SHELLY}").touch()
    (state / f"appop.{_SHELLY}.SYSTEM_ALERT_WINDOW").write_text(overlay + "\n")


async def test_a_shelly_panel_has_the_launcher_overlay_denied_and_recorded(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    _shelly(tmp_path)

    fake = await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    assert _value(tmp_path, f"appop.{_SHELLY}.SYSTEM_ALERT_WINDOW") == "deny"
    assert _value(tmp_path, "shelly-record") == "stargate_overlay=allow"
    # The launcher stays installed and enabled: only its overlay is denied.
    assert [call for call in _calls(tmp_path) if _SHELLY in call] == [
        f"appops set {_SHELLY} SYSTEM_ALERT_WINDOW deny"
    ]
    assert not any("screensaver" in call for call in _calls(tmp_path))
    vendor = [i for i, c in enumerate(fake.commands) if "HAPANELD_VENDOR_BEGIN" in c]
    launch = [i for i, c in enumerate(fake.commands) if "HAPANELD_LAUNCH_BEGIN" in c]
    assert len(vendor) == 1 and vendor[0] < launch[0]
    assert _SHELLY_WARNING not in caplog.text

    (tmp_path / "calls").unlink()
    _install_fakes(monkeypatch, [_PanelDevice(tmp_path)])
    await async_repair_installed_app_permissions(
        target, signer, descriptor, expected_root_mode=AdbRootMode.ROOTLESS
    )

    assert not any(_SHELLY in call for call in _calls(tmp_path))
    assert _value(tmp_path, "shelly-record") == "stargate_overlay=allow"


async def test_a_shelly_overlay_android_keeps_is_reported_and_the_app_starts(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    _shelly(tmp_path)
    (tmp_path / "refuse.SYSTEM_ALERT_WINDOW").touch()

    fake = await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    assert _SHELLY_WARNING in caplog.text
    assert "am start" in fake.commands[-1]


@pytest.mark.parametrize("before", ["allow", "default", "deny"])
async def test_hand_back_gives_the_shelly_launcher_its_overlay_mode_back_once(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    tmp_path: Path,
    before: str,
) -> None:
    _shelly(tmp_path, before)
    await _launch(monkeypatch, signer, target, descriptor, tmp_path)
    assert _value(tmp_path, f"appop.{_SHELLY}.SYSTEM_ALERT_WINDOW") == "deny"

    _install_fakes(monkeypatch, [_PanelDevice(tmp_path), _PanelDevice(tmp_path)])
    assert await async_restore_vendor_setup(target, signer) == "restored"

    assert _value(tmp_path, f"appop.{_SHELLY}.SYSTEM_ALERT_WINDOW") == before
    assert not (tmp_path / "shelly-record").exists()
    assert await async_restore_vendor_setup(target, signer) == "none"


async def test_an_unreadable_launcher_overlay_is_left_alone_until_it_can_be_read(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    """A mode Android will not report is never recorded as something else."""
    _shelly(tmp_path)
    (tmp_path / "unreadable.SYSTEM_ALERT_WINDOW").write_text("garbage\n")

    await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    assert not (tmp_path / "shelly-record").exists()
    assert not any(_SHELLY in call for call in _calls(tmp_path))
    assert _value(tmp_path, f"appop.{_SHELLY}.SYSTEM_ALERT_WINDOW") == "allow"
    assert _SHELLY_WARNING in caplog.text

    # The next launch reads it, records the real mode and only then denies it.
    (tmp_path / "unreadable.SYSTEM_ALERT_WINDOW").unlink()
    await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    assert _value(tmp_path, "shelly-record") == "stargate_overlay=allow"
    assert _value(tmp_path, f"appop.{_SHELLY}.SYSTEM_ALERT_WINDOW") == "deny"


async def test_a_recorded_deny_is_put_back_after_the_mode_changed(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    tmp_path: Path,
) -> None:
    """An overlay the owner had denied before install is denied again on removal."""
    _shelly(tmp_path, "deny")
    await _launch(monkeypatch, signer, target, descriptor, tmp_path)
    assert _value(tmp_path, "shelly-record") == "stargate_overlay=deny"
    (tmp_path / f"appop.{_SHELLY}.SYSTEM_ALERT_WINDOW").write_text("allow\n")

    _install_fakes(monkeypatch, [_PanelDevice(tmp_path), _PanelDevice(tmp_path)])
    assert await async_restore_vendor_setup(target, signer) == "restored"

    assert _value(tmp_path, f"appop.{_SHELLY}.SYSTEM_ALERT_WINDOW") == "deny"
    assert not (tmp_path / "shelly-record").exists()


@pytest.mark.parametrize(
    ("old", "new"),
    [("\ndevice:generic", "\nplatform:generic"), ("\nvendor:none", "\nvendor:maybe")],
)
async def test_an_unreadable_vendor_probe_is_reported_and_runs_no_vendor_setup(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    old: str,
    new: str,
) -> None:
    permissions = _permissions_output(NONCES[3])
    assert permissions.count(old.encode()) == 1
    fake = FakeDevice(
        [
            _identity_root_output(NONCES[0]),
            _single_output(
                "PACKAGE", NONCES[1], ["package:/data/app/ha-paneld/base.apk"], 0
            ),
            _notifications_output(NONCES[2], granted=True),
            permissions.replace(old.encode(), new.encode()),
            _single_output("LAUNCH", NONCES[4], ["Status: ok"], 0),
        ]
    )
    _install_fakes(monkeypatch, [fake])

    outcome = await async_launch_installed_app(
        target, signer, descriptor, expected_root_mode=AdbRootMode.ROOTLESS
    )

    assert outcome is LaunchOutcome.STARTED
    assert "am start" in fake.commands[4]
    assert not any("VENDOR" in command for command in fake.commands)
    assert [
        record.levelno
        for record in caplog.records
        if "did not grant io.panelassistant.android every permission it needs"
        in record.getMessage()
    ] == [logging.WARNING]


@pytest.mark.parametrize(
    "scenario",
    [
        "first_setup",
        "old_receiver",
        "unreadable",
        "query_error",
        "disabled_receiver",
        "legacy_app",
    ],
)
async def test_home_and_vendor_ownership_require_completed_setup_or_proven_legacy_app(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    scenario: str,
) -> None:
    _portal(tmp_path)
    previous = "com.vendor.launcher/.Home"
    (tmp_path / "home").write_text(previous + "\n")
    (tmp_path / "incomplete.setup").touch()
    if scenario == "old_receiver":
        (tmp_path / "legacy.receiver").touch()
    elif scenario == "unreadable":
        (tmp_path / "package.unreadable").touch()
    elif scenario == "disabled_receiver":
        (tmp_path / "receiver.disabled").touch()
    elif scenario == "query_error":
        (tmp_path / "receiver.query.error").touch()
    elif scenario == "legacy_app":
        (tmp_path / "receiver.absent").touch()

    await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    if scenario == "legacy_app":
        assert _value(tmp_path, "home") == _DASHBOARD
        assert (tmp_path / "restore-record").exists()
    else:
        assert _value(tmp_path, "home") == previous
        assert not (tmp_path / "restore-record").exists()
        assert not any(
            call.startswith("cmd package set-home-activity")
            for call in _calls(tmp_path)
        )
        assert _HOME_WARNING not in caplog.text


@pytest.mark.parametrize(
    "candidate",
    [
        # A user-installed launcher; its label may be this app's own, or contain it.
        "com.example.launcher/.Home",
        # A candidate line Android never prints: nothing is trusted from it.
        "com.example.launcher/.Home;id",
    ],
)
async def test_a_chooser_naming_the_app_is_untouched_beside_a_user_installed_home(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    candidate: str,
) -> None:
    _chooser_panel(tmp_path)
    (tmp_path / "home.candidates").write_text(candidate + "\n")

    await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    calls = _calls(tmp_path)
    assert not any(call.startswith("input tap") for call in calls)
    assert "input keyevent 4" in calls
    assert _value(tmp_path, "home") is None
    assert f"{_HOME_WARNING} (other_app)" in caplog.text


async def test_a_german_chooser_with_only_system_homes_is_pressed(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    tmp_path: Path,
) -> None:
    _chooser_panel(
        tmp_path,
        _CHOOSER.replace(
            "Use ha-paneld as Home", "ha-paneld als Startbildschirm verwenden"
        ),
    )

    await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    assert _value(tmp_path, "home") == _DASHBOARD
    assert "input tap 817 623" in _calls(tmp_path)


async def test_deferred_first_network_setup_on_a_shelly_denies_overlay_and_keeps_home(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    """First network install on a Shelly hides its overlay while HOME stays deferred."""
    _shelly(tmp_path)
    shelly_home = f"{_SHELLY}/.activities.MainActivity"
    (tmp_path / "home").write_text(shelly_home + "\n")
    (tmp_path / "incomplete.setup").touch()

    await _launch(monkeypatch, signer, target, descriptor, tmp_path)

    assert _value(tmp_path, "home") == shelly_home
    assert not any(
        call.startswith("cmd package set-home-activity") for call in _calls(tmp_path)
    )
    assert _value(tmp_path, f"appop.{_SHELLY}.SYSTEM_ALERT_WINDOW") == "deny"
    assert _value(tmp_path, "shelly-record") == "stargate_overlay=allow"
    assert _SHELLY_WARNING not in caplog.text
    assert _HOME_WARNING not in caplog.text

    # Removal still puts back the original mode recorded before denial.
    _install_fakes(monkeypatch, [_PanelDevice(tmp_path)])
    assert await async_restore_vendor_setup(target, signer) == "restored"
    assert _value(tmp_path, f"appop.{_SHELLY}.SYSTEM_ALERT_WINDOW") == "allow"
    assert not (tmp_path / "shelly-record").exists()


@pytest.mark.parametrize(
    ("device", "version", "expected"),
    [
        ("Jenna", "2.8.6", True),
        ("jenna", "2.8.6-a461cb29b", True),
        ("JENNA", "20261208-133308/2.8.6-a461cb29b", True),
        ("blake", "2.8.7-ae4f77ca9", True),
        ("Cally", "2.8.10", True),
        ("maverick", "2.9.0", True),
        ("dayna", "3.0.0", True),
        ("SAWD-3A", "2.8.6", True),
        ("SAWD-4A1XE10US0", "2.8.7", True),
        ("SAWD-5A", "2.8.6-rc1", True),
        ("SAWD-6A1XX10EU0", "2.8.6", True),
        ("Jenna", "2.8.5", False),
        ("Jenna", "2.8.5-abc", False),
        ("Jenna", "20261001-000000/2.8.5-abc", False),
        ("Jenna", "2.5.4", False),
        ("Jenna", "1.9.9", False),
        ("Jenna", "", False),
        ("Jenna", None, False),
        ("Jenna", "unknown", False),
        ("Jenna", "2.8", False),
        ("Jenna", "a/b/2.8.6", False),
        ("stargate", "2.8.6", False),
        ("pegasus", "2.8.7", False),
        ("shelly_wd", "2.8.6", False),
        ("SAWD-0A1XX10EU1", "2.8.6", False),
        ("SAWD-2J", "2.8.6", False),
        ("omni", "2.8.6", False),
        ("generic", "2.8.6", False),
        ("", "2.8.6", False),
        (None, "2.8.6", False),
    ],
)
def test_shelly_keeps_home_screen_decision(
    device: str | None, version: str | None, expected: bool
) -> None:
    assert vendor_provisioning.shelly_keeps_home_screen(device, version) is expected


def test_shelly_home_lockdown_command_and_parser(tmp_path: Path) -> None:
    nonce = "a" * 32
    (tmp_path / "prop.ro.product.device").write_text("Jenna\n")
    (tmp_path / f"version.{_SHELLY}").write_text("20261208-133308/2.8.6-a461cb29b\n")
    raw = _run_on_stand_in_panel(
        vendor_provisioning.shelly_home_lockdown_command(nonce), tmp_path
    ).decode()
    lines = raw.splitlines()
    assert lines[0] == f"HAPANELD_SHELLY_LOCKDOWN_BEGIN:{nonce}"
    assert lines[-1] == f"HAPANELD_SHELLY_LOCKDOWN_END:{nonce}:0"
    assert vendor_provisioning.parse_shelly_home_lockdown(lines[1:-1]) is True

    (tmp_path / f"version.{_SHELLY}").write_text("2.8.5\n")
    raw_old = _run_on_stand_in_panel(
        vendor_provisioning.shelly_home_lockdown_command(nonce), tmp_path
    ).decode()
    assert (
        vendor_provisioning.parse_shelly_home_lockdown(raw_old.splitlines()[1:-1])
        is False
    )

    with pytest.raises(vendor_provisioning.VendorResponseError):
        vendor_provisioning.parse_shelly_home_lockdown(["garbage"])
    with pytest.raises(vendor_provisioning.VendorResponseError):
        vendor_provisioning.shelly_home_lockdown_command("not-a-nonce")


@pytest.mark.parametrize(
    ("device", "version", "home", "keep_overlay", "should_hide", "expect_probe"),
    [
        (
            "Jenna",
            "20261208-133308/2.8.6-a461cb29b",
            f"{_SHELLY}/.activities.SplashActivity",
            False,
            True,
            True,
        ),
        (
            "Jenna",
            "2.8.7-ae4f77ca9",
            f"{_SHELLY}/.activities.SplashActivity",
            False,
            True,
            True,
        ),
        (
            "SAWD-4A",
            "2.8.6",
            f"{_SHELLY}/.activities.SplashActivity",
            False,
            True,
            True,
        ),
        (
            "Jenna",
            "2.8.6-a461cb29b",
            f"{_SHELLY}/.activities.SplashActivity",
            True,
            False,
            False,
        ),
        (
            "Jenna",
            "2.8.5",
            f"{_SHELLY}/.activities.SplashActivity",
            False,
            False,
            True,
        ),
        (
            "Jenna",
            None,
            f"{_SHELLY}/.activities.SplashActivity",
            False,
            False,
            True,
        ),
        (
            "stargate",
            "2.8.6",
            f"{_SHELLY}/.activities.SplashActivity",
            False,
            False,
            False,
        ),
        (
            "pegasus",
            "2.8.7",
            f"{_SHELLY}/.activities.SplashActivity",
            False,
            False,
            False,
        ),
        (
            "SAWD-2J",
            "2.8.6",
            f"{_SHELLY}/.activities.SplashActivity",
            False,
            False,
            False,
        ),
        (
            "Jenna",
            "2.8.7-ae4f77ca9",
            "com.other.launcher/.Home",
            False,
            False,
            False,
        ),
    ],
    ids=[
        "jenna-286-hidden",
        "jenna-287-hidden",
        "sawd4a-286-hidden",
        "jenna-286-shown-kept",
        "jenna-285-unchanged",
        "jenna-unreadable-unchanged",
        "gen1-stargate-no-probe",
        "gen1-pegasus-no-probe",
        "gen1-sawd2j-no-probe",
        "third-party-home-no-probe",
    ],
)
async def test_deferred_setup_hides_shelly_buttons_without_home_only_on_lockdown(
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    tmp_path: Path,
    device: str,
    version: str | None,
    home: str,
    keep_overlay: bool,
    should_hide: bool,
    expect_probe: bool,
) -> None:
    """Deferred setup grant hides Shelly buttons without HOME only on 2.8.6+."""
    from custom_components.panel_assistant.install_adb import (
        _async_repair_app_permissions,
    )

    _shelly(tmp_path)
    (tmp_path / "prop.ro.product.device").write_text(f"{device}\n")
    if version is not None:
        (tmp_path / f"version.{_SHELLY}").write_text(f"{version}\n")
    (tmp_path / "home").write_text(f"{home}\n")
    (tmp_path / "refuse.home").touch()
    fake = _PanelDevice(tmp_path)
    recorded_overlay: list[str] = []

    chooser = await _async_repair_app_permissions(
        fake,
        target,
        descriptor.package_id,
        descriptor.launch_component,
        deferred_setup=True,
        keep_shelly_overlay=keep_overlay,
        on_shelly_overlay=recorded_overlay.append,
    )

    assert chooser == "other_home"
    assert any("SHELLY_LOCKDOWN" in cmd for cmd in fake.commands) is expect_probe
    if should_hide:
        assert _value(tmp_path, f"appop.{_SHELLY}.SYSTEM_ALERT_WINDOW") == "deny"
        assert _value(tmp_path, "shelly-record") == "stargate_overlay=allow"
        assert recorded_overlay == ["deny"]
    else:
        assert _value(tmp_path, f"appop.{_SHELLY}.SYSTEM_ALERT_WINDOW") == "allow"
        assert not (tmp_path / "shelly-record").exists()
        assert recorded_overlay == []


async def test_deferred_setup_on_portal_never_runs_shelly_lockdown_probe(
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    tmp_path: Path,
) -> None:
    from custom_components.panel_assistant.install_adb import (
        _async_repair_app_permissions,
    )

    _portal(tmp_path)
    (tmp_path / "home").write_text("com.vendor.launcher/.Home\n")
    (tmp_path / "refuse.home").touch()
    fake = _PanelDevice(tmp_path)

    chooser = await _async_repair_app_permissions(
        fake,
        target,
        descriptor.package_id,
        descriptor.launch_component,
        deferred_setup=True,
    )

    assert chooser == "other_home"
    assert not any("SHELLY_LOCKDOWN" in cmd for cmd in fake.commands)
    assert not (tmp_path / "restore-record").exists()


async def test_shelly_keeps_home_screen_skips_typed_local_commands(
    target: AdbInstallTarget,  # noqa: F811
) -> None:
    from dataclasses import replace as dc_replace

    from custom_components.panel_assistant.install_adb import (
        _async_shelly_keeps_home_screen,
    )

    class UnusedCommands:
        async def run(self, *_args: Any) -> dict[str, str]:
            raise AssertionError("typed commands must not be called")

    typed_target = dc_replace(target, local_commands=UnusedCommands())
    assert await _async_shelly_keeps_home_screen(FakeDevice([]), typed_target) is False


async def test_shelly_keeps_home_screen_returns_false_on_vendor_response_error(
    monkeypatch: pytest.MonkeyPatch,
    target: AdbInstallTarget,  # noqa: F811
) -> None:
    from custom_components.panel_assistant import install_adb

    monkeypatch.setattr(install_adb, "token_hex", lambda _n: NONCES[0])
    fake = FakeDevice([_single_output("SHELLY_LOCKDOWN", NONCES[0], ["unexpected"], 0)])
    assert await install_adb._async_shelly_keeps_home_screen(fake, target) is False


async def test_shelly_keeps_home_screen_propagates_transport_and_status_errors(
    monkeypatch: pytest.MonkeyPatch,
    target: AdbInstallTarget,  # noqa: F811
) -> None:
    from adb_shell.exceptions import AdbConnectionError

    from custom_components.panel_assistant import adb_protocol, install_adb

    monkeypatch.setattr(install_adb, "token_hex", lambda _n: NONCES[0])

    nonzero = FakeDevice(
        [
            _single_output(
                "SHELLY_LOCKDOWN",
                NONCES[0],
                ["device:Jenna", "stargate_version:2.8.6"],
                1,
            )
        ]
    )
    with pytest.raises(adb_protocol._MalformedAdbResponse):
        await install_adb._async_shelly_keeps_home_screen(nonzero, target)

    malformed = FakeDevice([b"not framed\n"])
    with pytest.raises(adb_protocol._MalformedAdbResponse):
        await install_adb._async_shelly_keeps_home_screen(malformed, target)

    for exc_type in (TimeoutError, AdbConnectionError):

        class FailingDevice(FakeDevice):
            def __init__(self, err: type[Exception]) -> None:
                super().__init__([])
                self._err = err

            async def streaming_shell(
                self, command: str, **kwargs: Any
            ) -> AsyncIterator[bytes]:
                raise self._err("dropped")
                yield b""  # pragma: no cover

        with pytest.raises(exc_type):
            await install_adb._async_shelly_keeps_home_screen(
                FailingDevice(exc_type), target
            )


@pytest.mark.parametrize(
    ("home", "keep_overlay", "should_hide"),
    [
        (f"{_SHELLY}/.activities.SplashActivity", False, True),
        ("android/com.android.internal.app.ResolverActivity", False, True),
        (f"{_SHELLY}/.activities.SplashActivity", True, False),
        ("com.other.launcher/.Home", False, False),
    ],
    ids=[
        "shelly-home-hidden",
        "resolver-home-hidden",
        "shelly-home-shown",
        "third-party-home-untouched",
    ],
)
async def test_deferred_first_network_setup_on_shelly_respects_third_party_home(
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
    tmp_path: Path,
    home: str,
    keep_overlay: bool,
    should_hide: bool,
) -> None:
    """Deferred first network install never hides buttons under third-party HOME."""
    from custom_components.panel_assistant.install_adb import (
        _async_repair_app_permissions,
    )

    _shelly(tmp_path)
    (tmp_path / "home").write_text(f"{home}\n")
    (tmp_path / "incomplete.setup").touch()
    fake = _PanelDevice(tmp_path)

    chooser = await _async_repair_app_permissions(
        fake,
        target,
        descriptor.package_id,
        descriptor.launch_component,
        deferred_setup=False,
        keep_shelly_overlay=keep_overlay,
    )

    assert chooser == "deferred"
    assert _value(tmp_path, "home") == home
    if should_hide:
        assert _value(tmp_path, f"appop.{_SHELLY}.SYSTEM_ALERT_WINDOW") == "deny"
        assert _value(tmp_path, "shelly-record") == "stargate_overlay=allow"
    else:
        assert _value(tmp_path, f"appop.{_SHELLY}.SYSTEM_ALERT_WINDOW") == "allow"
        assert not (tmp_path / "shelly-record").exists()
