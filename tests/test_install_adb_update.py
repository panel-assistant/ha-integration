"""In-place update route: replacing an installed app with a newer signed build.

Covers ``async_update_installed_apk`` end to end against the fake panel: it
re-checks the installed identity before pushing, refuses a missing package,
retained data alone, bad local bytes, the old app beside it or a staging slot
it cannot empty, revalidates identity and root mode after the transfer, cleans a
bad or finished stage, and classifies package-manager and transport outcomes.
An APK left by a lost connection goes at the next connection or update.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from adb_shell.auth.sign_pythonrsa import PythonRSASigner
from adb_shell.exceptions import AdbConnectionError

from custom_components.panel_assistant import install_adb
from custom_components.panel_assistant.adb_protocol import (
    AdbInstallTarget,
    InstallAdbError,
    InstallAdbErrorCode,
    InstallOutcome,
)
from custom_components.panel_assistant.install_adb import (
    MoveStep,
    async_move_step,
    async_preflight_install,
    async_update_installed_apk,
)
from custom_components.panel_assistant.release import InstallDescriptor

from .install_adb_fakes import (
    HANG,
    JOB_ID,
    NONCES,
    REMOTE_PATH,
    SHELL_NOT_ALLOWED,
    FakeDevice,
    FakePanel,
    _allow_install,
    _cleanup_output,
    _identity_root_output,
    _install_fakes,
    _install_update_fake,
    _installed_package_output,
    _preflight_output,
    _remote_output,
    _single_output,
    _su_output,
    _write_private_apk,
    descriptor,
    signer,
    target,
)

# The shared fixtures resolve by parameter name; naming them as exports keeps
# each parameter from reading as a redefinition of the import.
__all__ = ["descriptor", "signer", "target"]


async def test_in_place_update_rechecks_installed_identity_and_cleans_its_stage(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signer: PythonRSASigner,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
) -> None:
    apk = tmp_path / "release.apk"
    _write_private_apk(apk)
    installed = {"successor_retained_lines": [f"package:{descriptor.package_id}"]}
    fake = FakeDevice(
        [
            _preflight_output(NONCES[0], **installed),
            _installed_package_output(NONCES[1]),
            _cleanup_output(NONCES[2]),
            _remote_output(NONCES[3]),
            _preflight_output(NONCES[4], **installed),
            _installed_package_output(NONCES[5]),
            _remote_output(NONCES[6]),
            _single_output("INSTALL", NONCES[7], ["Success"], 0),
            _cleanup_output(NONCES[8]),
        ]
    )
    _install_update_fake(monkeypatch, fake)
    outcome = await async_update_installed_apk(
        target, signer, descriptor, apk, before_install=_allow_install
    )

    assert outcome is InstallOutcome.INSTALLED
    assert len(fake.pushes) == 1
    assert fake.pushes[0][0][1] == REMOTE_PATH
    assert "pm install -r " + REMOTE_PATH in fake.commands[-2]
    assert " -d" not in fake.commands[-2]
    assert " -g" not in fake.commands[-2]
    assert "rm -f " + REMOTE_PATH in fake.commands[-1]
    assert fake.closed


async def test_in_place_update_roots_through_the_next_su_form_when_one_hangs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signer: PythonRSASigner,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
) -> None:
    monkeypatch.setattr(install_adb, "_SU_TIMEOUT_SECONDS", 0.05)
    apk = tmp_path / "release.apk"
    _write_private_apk(apk)
    installed = {
        "su_lines": ["present"],
        "successor_retained_lines": [f"package:{descriptor.package_id}"],
    }
    fake = FakeDevice(
        [
            _preflight_output(NONCES[0], **installed),
            HANG,
            _su_output(NONCES[2]),
            _installed_package_output(NONCES[3]),
            _cleanup_output(NONCES[4]),
            _remote_output(NONCES[5]),
            _preflight_output(NONCES[6], **installed),
            HANG,
            _su_output(NONCES[8]),
            _installed_package_output(NONCES[9]),
            _remote_output(NONCES[10]),
            _single_output("INSTALL", NONCES[11], ["Success"], 0),
            _cleanup_output(NONCES[12]),
        ]
    )
    _install_update_fake(monkeypatch, fake)
    outcome = await async_update_installed_apk(
        target, signer, descriptor, apk, before_install=_allow_install
    )

    assert outcome is InstallOutcome.INSTALLED
    assert sum("; su 0 '" in command for command in fake.commands) == 2
    assert sum("; su 0 sh -c '" in command for command in fake.commands) == 2
    assert "pm install -r " + REMOTE_PATH in fake.commands[-2]
    assert fake.closed


async def test_in_place_update_refuses_missing_package_before_push(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signer: PythonRSASigner,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
) -> None:
    apk = tmp_path / "release.apk"
    _write_private_apk(apk)
    fake = FakeDevice(
        [_preflight_output(NONCES[0]), _single_output("PACKAGE", NONCES[1], [], 1)]
    )
    _install_update_fake(monkeypatch, fake)
    with pytest.raises(InstallAdbError) as caught:
        await async_update_installed_apk(
            target, signer, descriptor, apk, before_install=_allow_install
        )
    assert caught.value.code is InstallAdbErrorCode.INSTALLED_PACKAGE_MISSING
    assert fake.pushes == []
    assert all("pm install" not in command for command in fake.commands)


async def test_in_place_update_refuses_only_retained_data_before_push(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signer: PythonRSASigner,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
) -> None:
    apk = tmp_path / "release.apk"
    _write_private_apk(apk)
    fake = FakeDevice(
        [
            _preflight_output(
                NONCES[0], successor_retained_lines=[f"package:{descriptor.package_id}"]
            ),
            _single_output("PACKAGE", NONCES[1], [], 1),
        ]
    )
    _install_update_fake(monkeypatch, fake)
    with pytest.raises(InstallAdbError) as caught:
        await async_update_installed_apk(
            target, signer, descriptor, apk, before_install=_allow_install
        )
    assert caught.value.code is InstallAdbErrorCode.INSTALLED_PACKAGE_MISSING
    assert fake.pushes == []


async def test_in_place_update_refuses_bad_local_bytes_before_connecting(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signer: PythonRSASigner,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
) -> None:
    apk = tmp_path / "release.apk"
    _write_private_apk(apk, b"tampered")
    _install_fakes(monkeypatch, [])
    with pytest.raises(InstallAdbError) as caught:
        await async_update_installed_apk(
            target, signer, descriptor, apk, before_install=_allow_install
        )
    assert caught.value.code is InstallAdbErrorCode.LOCAL_ARTIFACT_INVALID


async def test_in_place_update_refuses_a_second_accepted_package(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signer: PythonRSASigner,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
) -> None:
    apk = tmp_path / "release.apk"
    _write_private_apk(apk)
    fake = FakeDevice(
        [
            _preflight_output(
                NONCES[0],
                retained_lines=["package:io.github.maxlyth.hapaneld"],
                successor_retained_lines=[f"package:{descriptor.package_id}"],
            )
        ]
    )
    _install_update_fake(monkeypatch, fake)
    with pytest.raises(InstallAdbError) as caught:
        await async_update_installed_apk(
            target, signer, descriptor, apk, before_install=_allow_install
        )
    assert caught.value.code is InstallAdbErrorCode.TARGET_NOT_CLEAN
    assert fake.pushes == []


async def test_in_place_update_revalidates_identity_after_transfer(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signer: PythonRSASigner,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
) -> None:
    apk = tmp_path / "release.apk"
    _write_private_apk(apk)
    installed = {"successor_retained_lines": [f"package:{descriptor.package_id}"]}
    fake = FakeDevice(
        [
            _preflight_output(NONCES[0], **installed),
            _installed_package_output(NONCES[1]),
            _cleanup_output(NONCES[2]),
            _remote_output(NONCES[3]),
            _preflight_output(NONCES[4], serial="SERIAL-2", **installed),
            _identity_root_output(NONCES[5], serial="SERIAL-2"),
        ]
    )
    _install_update_fake(monkeypatch, fake)
    with pytest.raises(InstallAdbError) as caught:
        await async_update_installed_apk(
            target, signer, descriptor, apk, before_install=_allow_install
        )
    assert caught.value.code is InstallAdbErrorCode.TARGET_CHANGED
    assert all("pm install" not in command for command in fake.commands)
    assert all("rm -f" not in command for command in fake.commands[3:])


async def test_in_place_update_refuses_a_package_removed_during_transfer(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signer: PythonRSASigner,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
) -> None:
    apk = tmp_path / "release.apk"
    _write_private_apk(apk)
    installed = {"successor_retained_lines": [f"package:{descriptor.package_id}"]}
    fake = FakeDevice(
        [
            _preflight_output(NONCES[0], **installed),
            _installed_package_output(NONCES[1]),
            _cleanup_output(NONCES[2]),
            _remote_output(NONCES[3]),
            _preflight_output(NONCES[4]),
            _single_output("PACKAGE", NONCES[5], [], 1),
            _identity_root_output(NONCES[6]),
            _cleanup_output(NONCES[7]),
        ]
    )
    _install_update_fake(monkeypatch, fake)
    with pytest.raises(InstallAdbError) as caught:
        await async_update_installed_apk(
            target, signer, descriptor, apk, before_install=_allow_install
        )
    assert caught.value.code is InstallAdbErrorCode.INSTALLED_PACKAGE_MISSING
    assert all("pm install" not in command for command in fake.commands)
    assert "rm -f " + REMOTE_PATH in fake.commands[-1]


async def test_in_place_update_refuses_root_mode_change_after_transfer(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signer: PythonRSASigner,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
) -> None:
    apk = tmp_path / "release.apk"
    _write_private_apk(apk)
    installed = {"successor_retained_lines": [f"package:{descriptor.package_id}"]}
    fake = FakeDevice(
        [
            _preflight_output(NONCES[0], **installed),
            _installed_package_output(NONCES[1]),
            _cleanup_output(NONCES[2]),
            _remote_output(NONCES[3]),
            _preflight_output(NONCES[4], uid="0", **installed),
            _identity_root_output(NONCES[5], uid="0"),
        ]
    )
    _install_update_fake(monkeypatch, fake)
    with pytest.raises(InstallAdbError) as caught:
        await async_update_installed_apk(
            target, signer, descriptor, apk, before_install=_allow_install
        )
    assert caught.value.code is InstallAdbErrorCode.ROOT_MODE_CHANGED
    assert all("pm install" not in command for command in fake.commands)


async def test_in_place_update_cleans_bad_stage_before_install(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signer: PythonRSASigner,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
) -> None:
    apk = tmp_path / "release.apk"
    _write_private_apk(apk)
    installed = {"successor_retained_lines": [f"package:{descriptor.package_id}"]}
    fake = FakeDevice(
        [
            _preflight_output(NONCES[0], **installed),
            _installed_package_output(NONCES[1]),
            _cleanup_output(NONCES[2]),
            _remote_output(NONCES[3], sha256="0" * 64),
            _identity_root_output(NONCES[4]),
            _cleanup_output(NONCES[5]),
        ]
    )
    _install_update_fake(monkeypatch, fake)
    with pytest.raises(InstallAdbError) as caught:
        await async_update_installed_apk(
            target, signer, descriptor, apk, before_install=_allow_install
        )
    assert caught.value.code is InstallAdbErrorCode.STAGE_VERIFICATION_FAILED
    assert all("pm install" not in command for command in fake.commands)
    assert "rm -f " + REMOTE_PATH in fake.commands[-1]


@pytest.mark.parametrize(
    ("install_response", "expected"),
    [
        (
            _single_output(
                "INSTALL",
                NONCES[7],
                ["Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: signer]"],
                1,
            ),
            InstallOutcome.REFUSED,
        ),
        (
            _single_output(
                "INSTALL",
                NONCES[7],
                ["Failure [INSTALL_FAILED_VERSION_DOWNGRADE: version too low]"],
                1,
            ),
            InstallOutcome.REFUSED,
        ),
        pytest.param(
            _single_output("INSTALL", NONCES[7], SHELL_NOT_ALLOWED, 255),
            InstallOutcome.REFUSED,
            id="shell-not-allowed",
        ),
        (
            AdbConnectionError("peer EOF after install"),
            InstallAdbErrorCode.INSTALL_AMBIGUOUS,
        ),
    ],
)
async def test_in_place_update_classifies_package_manager_and_transport_outcomes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signer: PythonRSASigner,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
    install_response: bytes | BaseException,
    expected: InstallOutcome | InstallAdbErrorCode,
) -> None:
    apk = tmp_path / "release.apk"
    _write_private_apk(apk)
    installed = {"successor_retained_lines": [f"package:{descriptor.package_id}"]}
    outputs: list[bytes | BaseException] = [
        _preflight_output(NONCES[0], **installed),
        _installed_package_output(NONCES[1]),
        _cleanup_output(NONCES[2]),
        _remote_output(NONCES[3]),
        _preflight_output(NONCES[4], **installed),
        _installed_package_output(NONCES[5]),
        _remote_output(NONCES[6]),
        install_response,
    ]
    if expected is InstallOutcome.REFUSED:
        outputs.append(_cleanup_output(NONCES[8]))
    fake = FakeDevice(outputs)
    _install_update_fake(monkeypatch, fake)

    if isinstance(expected, InstallAdbErrorCode):
        with pytest.raises(InstallAdbError) as caught:
            await async_update_installed_apk(
                target, signer, descriptor, apk, before_install=_allow_install
            )
        assert caught.value.code is expected
        assert all("rm -f" not in command for command in fake.commands[3:])
    else:
        assert (
            await async_update_installed_apk(
                target, signer, descriptor, apk, before_install=_allow_install
            )
            is expected
        )
        assert "rm -f " + REMOTE_PATH in fake.commands[-1]


@pytest.mark.parametrize(
    ("install_output", "status", "receipt_retracted"),
    [
        pytest.param(
            "Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: signer]",
            1,
            True,
            id="refused",
        ),
        pytest.param("Success", 0, False, id="installed"),
    ],
)
async def test_in_place_update_retracts_only_refused_receipt_when_cleanup_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signer: PythonRSASigner,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
    install_output: str,
    status: int,
    receipt_retracted: bool,
) -> None:
    apk = tmp_path / "release.apk"
    _write_private_apk(apk)
    installed = {"successor_retained_lines": [f"package:{descriptor.package_id}"]}
    fake = FakeDevice(
        [
            _preflight_output(NONCES[0], **installed),
            _installed_package_output(NONCES[1]),
            _cleanup_output(NONCES[2]),
            _remote_output(NONCES[3]),
            _preflight_output(NONCES[4], **installed),
            _installed_package_output(NONCES[5]),
            _remote_output(NONCES[6]),
            _single_output("INSTALL", NONCES[7], [install_output], status),
            AdbConnectionError("peer EOF during cleanup"),
        ]
    )
    _install_update_fake(monkeypatch, fake)
    retract_receipt = AsyncMock()
    admit_install = AsyncMock(return_value=retract_receipt)

    with pytest.raises(InstallAdbError) as caught:
        await async_update_installed_apk(
            target, signer, descriptor, apk, before_install=admit_install
        )

    assert caught.value.code is InstallAdbErrorCode.CLEANUP_AMBIGUOUS
    admit_install.assert_awaited_once_with()
    assert retract_receipt.await_count == int(receipt_retracted)
    assert fake.closed


async def test_in_place_update_refuses_a_slot_it_cannot_empty_before_push(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signer: PythonRSASigner,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
) -> None:
    apk = tmp_path / "release.apk"
    _write_private_apk(apk)
    fake = FakeDevice(
        [
            _preflight_output(
                NONCES[0], successor_retained_lines=[f"package:{descriptor.package_id}"]
            ),
            _installed_package_output(NONCES[1]),
            _cleanup_output(NONCES[2]).replace(b"absent", b"present"),
            # A panel that pushed over the file would read on into these.
            AdbConnectionError("peer EOF"),
            AdbConnectionError("peer EOF"),
        ]
    )
    _install_update_fake(monkeypatch, fake)

    with pytest.raises(InstallAdbError) as caught:
        await async_update_installed_apk(
            target, signer, descriptor, apk, before_install=_allow_install
        )

    assert caught.value.code is InstallAdbErrorCode.STAGING_PATH_OCCUPIED
    assert fake.pushes == []


async def _update_cut_off_during_install(
    panel: FakePanel,
    target: AdbInstallTarget,
    signer: PythonRSASigner,
    descriptor: InstallDescriptor,
    apk: Path,
) -> None:
    """The panel is back afterwards, with the copy the lost connection left."""
    panel.drop_link_in_install = True
    with pytest.raises(InstallAdbError) as caught:
        await async_update_installed_apk(
            target, signer, descriptor, apk, before_install=_allow_install
        )
    assert caught.value.code is InstallAdbErrorCode.INSTALL_AMBIGUOUS
    assert len(panel.files) == 1
    panel.reachable = True


async def test_an_update_after_one_cut_off_during_install_succeeds_and_leaves_no_apk(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signer: PythonRSASigner,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
) -> None:
    apk = tmp_path / "release.apk"
    _write_private_apk(apk)
    panel = FakePanel(runs_app=True)
    panel.install(monkeypatch)
    # Two in a row, because each used to leave a file under a new name.
    for _ in range(2):
        await _update_cut_off_during_install(panel, target, signer, descriptor, apk)

    outcome = await async_update_installed_apk(
        target, signer, descriptor, apk, before_install=_allow_install
    )

    assert outcome is InstallOutcome.INSTALLED
    assert panel.files == {}


async def test_the_next_connection_removes_the_apk_a_cut_off_update_left(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signer: PythonRSASigner,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
) -> None:
    apk = tmp_path / "release.apk"
    _write_private_apk(apk)
    panel = FakePanel(runs_app=True)
    panel.install(monkeypatch)
    await _update_cut_off_during_install(panel, target, signer, descriptor, apk)
    clean_install = f"/data/local/tmp/ha-paneld-install-{JOB_ID}.apk"
    panel.files[clean_install] = b"another job's file"

    observed = await async_preflight_install(
        target, signer, descriptor, admit_installed_target=True
    )

    assert observed.target_installed
    assert list(panel.files) == [clean_install]


@pytest.mark.parametrize("answer_lost", [False, True])
async def test_removing_the_app_removes_the_apk_a_cut_off_update_left(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signer: PythonRSASigner,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
    answer_lost: bool,
) -> None:
    apk = tmp_path / "release.apk"
    _write_private_apk(apk)
    panel = FakePanel(runs_app=True)
    panel.install(monkeypatch)
    await _update_cut_off_during_install(panel, target, signer, descriptor, apk)
    before = await async_move_step(target, signer, MoveStep.OBSERVE)
    assert before.successor_installed
    assert len(panel.files) == 1

    panel.drop_link_in_removal = answer_lost
    step = MoveStep.REMOVE_APP
    if answer_lost:
        with pytest.raises(InstallAdbError):
            await async_move_step(target, signer, step)
        panel.reachable = True
        # Removal then reads the panel again, finds the app gone and ends there.
        step = MoveStep.OBSERVE
    observed = await async_move_step(target, signer, step)

    assert not observed.successor_installed
    assert panel.files == {}


async def test_an_update_waits_for_a_clean_up_that_has_already_started(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signer: PythonRSASigner,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
) -> None:
    """A clean-up the panel answers late must not take the new update's APK."""
    apk = tmp_path / "release.apk"
    _write_private_apk(apk)
    panel = FakePanel(runs_app=True)
    panel.install(monkeypatch)
    release = panel.hold_next_cleanup = asyncio.Event()
    check = asyncio.create_task(
        async_preflight_install(target, signer, descriptor, admit_installed_target=True)
    )
    await panel.cleanup_held.wait()

    async def finish_the_clean_up() -> None:
        release.set()
        await check

    update = asyncio.create_task(
        async_update_installed_apk(
            target, signer, descriptor, apk, before_install=finish_the_clean_up
        )
    )
    # Long enough for an update that does not wait to have copied its APK.
    await asyncio.wait({update}, timeout=0.5)
    release.set()

    assert await asyncio.gather(update, return_exceptions=True) == [
        InstallOutcome.INSTALLED
    ]
    assert (await check).target_installed
    assert panel.files == {}


async def test_a_clean_up_the_panel_never_answers_costs_no_check_update_or_removal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signer: PythonRSASigner,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
) -> None:
    apk = tmp_path / "release.apk"
    _write_private_apk(apk)
    panel = FakePanel(runs_app=True)
    panel.install(monkeypatch)
    loop = asyncio.get_running_loop()
    real_time = loop.time
    skipped = 0.0
    monkeypatch.setattr(loop, "time", lambda: real_time() + skipped)

    # Each time the clean-up hangs for longer than the work before it may take.
    held = panel.hold_next_cleanup = asyncio.Event()
    check = asyncio.create_task(
        async_preflight_install(target, signer, descriptor, admit_installed_target=True)
    )
    await panel.cleanup_held.wait()
    skipped += install_adb._PREFLIGHT_TIMEOUT_SECONDS + 1
    [updated] = await asyncio.gather(
        async_update_installed_apk(
            target, signer, descriptor, apk, before_install=_allow_install
        ),
        return_exceptions=True,
    )
    held.set()
    [checked] = await asyncio.gather(check, return_exceptions=True)
    assert updated is InstallOutcome.INSTALLED
    assert getattr(checked, "target_installed", checked) is True

    panel.cleanup_held.clear()
    panel.hold_next_cleanup = asyncio.Event()
    removal = asyncio.create_task(async_move_step(target, signer, MoveStep.REMOVE_APP))
    await panel.cleanup_held.wait()
    skipped += install_adb._INSTALL_TIMEOUT_SECONDS + 1
    [removed] = await asyncio.gather(removal, return_exceptions=True)
    assert getattr(removed, "successor_installed", removed) is False


async def test_a_running_update_keeps_its_slot_from_other_connections_and_updates(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signer: PythonRSASigner,
    target: AdbInstallTarget,
    descriptor: InstallDescriptor,
) -> None:
    apk = tmp_path / "release.apk"
    _write_private_apk(apk)
    panel = FakePanel(runs_app=True)
    panel.install(monkeypatch)
    monkeypatch.setattr(install_adb, "_SLOT_WAIT_TIMEOUT_SECONDS", 0.05)

    async def meanwhile() -> None:
        staged = dict(panel.files)
        assert len(staged) == 1
        # The entity asks which route the panel has while the update runs, and
        # must not wait for the update to end.
        check = asyncio.create_task(
            async_preflight_install(
                target, signer, descriptor, admit_installed_target=True
            )
        )
        assert await asyncio.wait({check}, timeout=5) == ({check}, set())
        assert check.result().target_installed
        with pytest.raises(InstallAdbError) as caught:
            await async_update_installed_apk(
                target, signer, descriptor, apk, before_install=_allow_install
            )
        assert caught.value.code is InstallAdbErrorCode.STAGING_PATH_OCCUPIED
        assert panel.files == staged

    outcome = await async_update_installed_apk(
        target, signer, descriptor, apk, before_install=meanwhile
    )

    assert outcome is InstallOutcome.INSTALLED
    assert panel.files == {}
