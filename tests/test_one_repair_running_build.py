"""What the build a panel runs ends, when other updates were sent as well."""

from dataclasses import replace

import pytest

from custom_components.panel_assistant import device_setup
from custom_components.panel_assistant.app_identity import (
    LEGACY_PACKAGE_ID,
    PACKAGE_ID,
)
from custom_components.panel_assistant.const import CONF_DEVICE_SETUP_AWAITS
from custom_components.panel_assistant.failure_store import async_unproven_app_builds
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.panel_operations import (
    claim_panel_operation,
    release_panel_operation,
)
from custom_components.panel_assistant.release import ReleaseArtifact, artifact_record
from custom_components.panel_assistant.repairs_failure import (
    async_clear_failure,
    async_clear_update_failure_if_installed,
    async_failure_events,
    async_record_apk_submission,
    async_record_update_bundle,
    async_record_update_failure,
)
from custom_components.panel_assistant.update_errors import PanelInstallFailureError

from .test_one_repair_failed_update import (
    APK,
    SETUP,
    TARGET,
    UPDATE,
    Panel,
    _panel_shows,
    _release_file,
    _update_without_a_build_failed,
    panel,  # noqa: F401
)


async def _refused(
    panel: Panel,  # noqa: F811
    version: str,
    apk: ReleaseArtifact,
) -> None:
    submission = await async_record_apk_submission(
        panel.hass, panel.entry.entry_id, version, apk
    )
    await submission.refuse()
    await async_record_update_failure(
        panel.hass,
        panel.entry.entry_id,
        panel.entry.title,
        version,
        PanelInstallFailureError(panel.entry.title, "no_space", "No space left"),
        artifact=artifact_record(apk),
        apk_attempt_scoped=True,
    )


async def _fails_unsent(
    panel: Panel,  # noqa: F811
    label: str,
    apk: ReleaseArtifact,
) -> None:
    await async_record_update_failure(
        panel.hass,
        panel.entry.entry_id,
        panel.entry.title,
        label,
        RuntimeError("download timed out"),
        artifact=artifact_record(apk),
    )


async def _webview_step_failed(panel: Panel) -> None:  # noqa: F811
    await async_record_update_failure(
        panel.hass,
        panel.entry.entry_id,
        panel.entry.title,
        None,
        RuntimeError("The WebView update is unfinished"),
        webview_pending=True,
    )


async def _installed(panel: Panel, apk: ReleaseArtifact) -> None:  # noqa: F811
    """An update sent this file, and the panel answered that it runs it."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    record = artifact_record(apk)
    await async_record_update_bundle(hass, entry_id, apk.version, record)
    await async_record_apk_submission(hass, entry_id, apk.version, apk)
    await async_record_update_bundle(
        hass, entry_id, apk.version, record, app_verified=True
    )
    assert apk.descriptor is not None
    code = apk.descriptor.version_code
    await async_clear_update_failure_if_installed(
        hass,
        entry_id,
        apk.version,
        code,
        verified_success=True,
        installed_package=PACKAGE_ID,
        verified_successor=True,
        verified_stable_code=code,
        app_completed=True,
        webview_completed=True,
        installed_artifact=apk,
    )


@pytest.mark.parametrize("since", ["older-unanswered", "older-proven", "other-engine"])
async def test_the_build_the_panel_runs_is_settled_below_a_refused_one(
    panel: Panel,  # noqa: F811
    since: str,
) -> None:
    """1.0.8 was never answered, and the panel then refused another file."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    older, sent = _release_file("1.0.7", 1500), _release_file("1.0.8", 1600)
    refused = _release_file("1.0.9", 1700)
    if since == "older-unanswered":
        await async_record_apk_submission(hass, entry_id, "1.0.7", older)
    if since == "other-engine":
        refused = _release_file("1.0.8", 1600, gecko=True)
    await async_record_apk_submission(hass, entry_id, "1.0.8", sent)
    await _refused(panel, refused.version, refused)
    if since == "older-proven":
        await _installed(panel, older)
    await panel.restart()
    held = (await async_unproven_app_builds(hass, [entry_id]))[entry_id]
    assert "1.0.8" in {build.version for build in held}

    for _ in range(2):
        await _panel_shows(panel, "1.0.8", 1600, "webview")
        assert await async_unproven_app_builds(hass, [entry_id]) == {}
        assert panel.visible() == {UPDATE}
        await panel.restart()
    report = await async_failure_events(
        hass, panel_failure_issue_id(f"update:{entry_id}")
    )
    assert {event["artifact"]["sha256"] for event in report} == {refused.sha256}


async def test_the_build_the_panel_runs_does_not_settle_a_newer_unanswered_one(
    panel: Panel,  # noqa: F811
) -> None:
    """1.0.9 may still leave the app unable to start, here or on the others."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    for version, code in (("1.0.8", 1600), ("1.0.9", 1700)):
        apk = _release_file(version, code)
        await async_record_apk_submission(hass, entry_id, version, apk)
    await panel.restart()

    await _panel_shows(panel, "1.0.8", 1600, "webview")

    held = (await async_unproven_app_builds(hass, [entry_id]))[entry_id]
    assert {build.version for build in held} == {"1.0.9"}
    assert panel.visible() == {UPDATE}
    await _panel_shows(panel, "1.0.9", 1700, "webview")
    assert await async_unproven_app_builds(hass, [entry_id]) == {}
    assert panel.visible() == set()


@pytest.mark.parametrize("sent", ["both-files", "older-app", "other-package"])
async def test_a_file_the_panel_cannot_be_running_keeps_only_its_own_hold(
    panel: Panel,  # noqa: F811
    sent: str,
) -> None:
    """The panel runs 1.0.8; so does a file it was sent and does not run."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    other = _release_file("1.0.8", 1600, gecko=True)
    if sent == "other-package":
        other = _release_file("1.0.8", 1600)
        assert other.descriptor is not None
        other = replace(
            other, descriptor=replace(other.descriptor, package_id=LEGACY_PACKAGE_ID)
        )
    files = [_release_file("1.0.7", 1500), other]
    if sent == "both-files":
        files = [other, _release_file("1.0.8", 1600)]
    for apk in files:
        await async_record_apk_submission(hass, entry_id, apk.version, apk)
    await panel.restart()

    for _ in range(2):
        await _panel_shows(panel, "1.0.8", 1600, "webview")
        held = (await async_unproven_app_builds(hass, [entry_id]))[entry_id]
        assert [(build.sha256, build.package) for build in held] == [
            (other.sha256, other.descriptor and other.descriptor.package_id)
        ]
        assert panel.visible() == {UPDATE}
        await panel.restart()


async def test_a_cleared_file_for_the_other_engine_brings_no_wait_back(
    panel: Panel,  # noqa: F811
) -> None:
    """The panel runs 1.0.8 for its own engine: only its setup is left."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    cleared = _release_file("1.0.8", 1600, gecko=True)
    await async_record_apk_submission(hass, entry_id, "1.0.8", cleared)
    await panel.restart()
    await panel.clear_error()
    assert CONF_DEVICE_SETUP_AWAITS in panel.entry.data
    older = _release_file("1.0.7", 1500)
    await async_record_apk_submission(hass, entry_id, "1.0.7", older)
    await panel.restart()

    await _panel_shows(panel, "1.0.8", 1600, "webview")
    for _ in range(2):
        assert panel.visible() == {SETUP}
        assert CONF_DEVICE_SETUP_AWAITS not in panel.entry.data
        await panel.restart()


@pytest.mark.parametrize("sent_last", [None, "older", "then-refused"])
async def test_two_newer_files_of_the_running_build_keep_their_repair(
    panel: Panel,  # noqa: F811
    sent_last: str | None,
) -> None:
    """The panel cannot say which of the two it runs; 1.0.7 alone is settled."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    first = _release_file("1.0.8", 1600)
    second = replace(first, sha256="2" * 64)
    older = _release_file("1.0.7", 1500)
    for apk in (first, second, older) if sent_last else (older, first, second):
        await async_record_apk_submission(hass, entry_id, apk.version, apk)
    if sent_last == "then-refused":
        await _refused(panel, "1.0.8", first)
    await panel.restart()

    for _ in range(2):
        await _panel_shows(panel, "1.0.8", 1600, "webview")
        held = (await async_unproven_app_builds(hass, [entry_id]))[entry_id]
        assert {build.sha256 for build in held} == {first.sha256, second.sha256}
        assert panel.visible() == {UPDATE}
        await panel.restart()


async def test_an_update_cleared_after_the_build_that_runs_is_still_awaited(
    panel: Panel,  # noqa: F811
) -> None:
    """1.0.8 was sent after one Clear error; the second one covers 1.0.9 too."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    for sent in (["1.0.7"], ["1.0.8", "1.0.9"]):
        for version in sent:
            code = {"1.0.7": 1500, "1.0.8": 1600, "1.0.9": 1700}[version]
            apk = _release_file(version, code)
            await async_record_apk_submission(hass, entry_id, version, apk)
        await panel.restart()
        await panel.clear_error()

    await _panel_shows(panel, "1.0.8", 1600, "webview")
    assert UPDATE not in panel.visible()
    awaits = panel.entry.data.get(CONF_DEVICE_SETUP_AWAITS, [])
    assert {"target_version": "1.0.9"} in awaits
    await _panel_shows(panel, "1.0.9", 1700, "webview")
    assert CONF_DEVICE_SETUP_AWAITS not in panel.entry.data


@pytest.mark.parametrize("failed_since", ["no-build", "older-build"])
async def test_a_cleared_build_that_runs_brings_no_wait_back(
    panel: Panel,  # noqa: F811
    failed_since: str,
) -> None:
    """1.0.7 was cleared, another update failed before it was sent, 1.0.7 runs."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    apk = _release_file("1.0.7", 1500)
    await async_record_apk_submission(hass, entry_id, "1.0.7", apk)
    await panel.restart()
    await panel.clear_error()
    if failed_since == "no-build":
        await _update_without_a_build_failed(panel)
    else:
        await _fails_unsent(panel, "1.0.6", _release_file("1.0.6", 1450))

    await _panel_shows(panel, "1.0.7", 1500, "webview")
    for _ in range(2):
        assert panel.visible() == {SETUP}
        assert CONF_DEVICE_SETUP_AWAITS not in panel.entry.data
        await panel.restart()


async def test_an_update_the_panel_has_passed_still_replaces_the_wait(
    panel: Panel,  # noqa: F811
) -> None:
    """The owner cleared 1.0.9 while build 1650 was on its way, then sent 1600."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    await _refused(panel, "1.0.9", _release_file("1.0.9", 1700))
    sent = _release_file("1.0.8", 1650)
    assert claim_panel_operation(hass, entry_id)
    try:
        await async_record_apk_submission(hass, entry_id, "1.0.8 build 1650", sent)
        cleared = await async_clear_failure(
            hass, panel_failure_issue_id(f"update:{entry_id}")
        )
        assert cleared is not None
        device_setup.async_await_update(hass, panel.entry, cleared[1], cleared[2])
        await async_record_update_failure(
            hass,
            entry_id,
            panel.entry.title,
            "1.0.8 build 1650",
            RuntimeError("timed out"),
            artifact=artifact_record(sent),
            apk_attempt_scoped=True,
        )
    finally:
        release_panel_operation(hass, entry_id)
    older = _release_file("1.0.8", 1600)
    await async_record_apk_submission(hass, entry_id, "1.0.8", older)
    await panel.restart()
    assert {"target_version": "1.0.9"} in panel.entry.data[CONF_DEVICE_SETUP_AWAITS]

    # Whether 1650 is the newest build is known only at the second poll.
    for newest in (False, True):
        await _panel_shows(panel, "1.0.8", 1650, "webview", newest=newest)
    assert panel.visible() == {SETUP}
    assert CONF_DEVICE_SETUP_AWAITS not in panel.entry.data


@pytest.mark.parametrize("since", ["older-app", "other-engine"])
async def test_an_update_cleared_since_that_the_panel_has_passed_keeps_no_wait(
    panel: Panel,  # noqa: F811
    since: str,
) -> None:
    """1.0.8 replaced the wait for 1.0.9. The one cleared after it is no newer."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    last = _release_file("1.0.7", 1500)
    if since == "other-engine":
        last = _release_file("1.0.8", 1600, gecko=True)
    runs = _release_file("1.0.8", 1600)
    for apk in (_release_file("1.0.9", 1700), runs, last):
        await async_record_apk_submission(hass, entry_id, apk.version, apk)
        await panel.restart()
        await panel.clear_error()
    await _fails_unsent(panel, "1.0.8", runs)

    await _panel_shows(panel, "1.0.8", 1600, "webview", newest=False)
    assert CONF_DEVICE_SETUP_AWAITS not in panel.entry.data
    assert panel.visible() == {SETUP}


@pytest.mark.parametrize("newest", [False, True])
async def test_an_older_update_refused_since_keeps_no_wait(
    panel: Panel,  # noqa: F811
    newest: bool,
) -> None:
    """1.0.8 replaced the wait for 1.0.9, and the panel then refused 1.0.7."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    newer, runs = _release_file("1.0.9", 1700), _release_file("1.0.8", 1600)
    await async_record_apk_submission(hass, entry_id, "1.0.9", newer)
    await panel.restart()
    await panel.clear_error()
    await async_record_apk_submission(hass, entry_id, "1.0.8", runs)
    await _refused(panel, "1.0.7", _release_file("1.0.7", 1500))
    await panel.restart()

    await _panel_shows(panel, "1.0.8", 1600, "webview", newest=newest)
    assert CONF_DEVICE_SETUP_AWAITS not in panel.entry.data


@pytest.mark.parametrize("engine", ["webview", "gecko"])
async def test_updates_never_sent_end_without_a_ready_dashboard(
    panel: Panel,  # noqa: F811
    engine: str,
) -> None:
    """1.0.8 was cleared, and neither it nor 1.0.7 was sent since. 1.0.8 runs."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    runs = _release_file("1.0.8", 1600, gecko=engine == "gecko")
    await async_record_apk_submission(hass, entry_id, "1.0.8", runs)
    await panel.restart()
    await panel.clear_error()
    await _fails_unsent(panel, "1.0.8", runs)
    await _fails_unsent(panel, "1.0.7", _release_file("1.0.7", 1500))
    assert panel.visible() == {UPDATE}

    await _panel_shows(panel, "1.0.8", 1600, engine, dashboard=False)
    assert panel.visible() == set()


@pytest.mark.parametrize("engine", ["webview", "gecko"])
async def test_a_cleared_file_for_the_other_engine_hides_none_that_runs(
    panel: Panel,  # noqa: F811
    engine: str,
) -> None:
    """Both files of 1.0.8 were sent and cleared, the running one first.

    They replaced the wait for 1.0.9. What failed last names no build.
    """
    hass, entry_id = panel.hass, panel.entry.entry_id
    device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    files = [_release_file("1.0.8", 1600, gecko=gecko) for gecko in (False, True)]
    if engine == "gecko":
        files.reverse()
    for apk in (_release_file("1.0.9", 1700), *files):
        await async_record_apk_submission(hass, entry_id, apk.version, apk)
        await panel.restart()
        await panel.clear_error()
    await _update_without_a_build_failed(panel)
    assert panel.visible() == {UPDATE}

    await _panel_shows(panel, "1.0.8", 1600, engine)
    assert panel.visible() == {SETUP}
    assert CONF_DEVICE_SETUP_AWAITS not in panel.entry.data


@pytest.mark.parametrize("sent", ["1.0.9", "1.0.8 build 1650"])
async def test_a_cleared_file_for_the_engine_the_panel_switches_to_ends_the_wait(
    panel: Panel,  # noqa: F811
    sent: str,
) -> None:
    """The file for Gecko replaced the wait, and one poll still sees WebView.

    Both updates were cleared. What failed last names no build.
    """
    hass, entry_id = panel.hass, panel.entry.entry_id
    device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    awaited = _release_file(sent.split()[0], 1650 if "build" in sent else 1700)
    for target, apk in (
        (sent, awaited),
        ("1.0.8", _release_file("1.0.8", 1600, gecko=True)),
    ):
        await async_record_apk_submission(hass, entry_id, target, apk)
        await panel.restart()
        await panel.clear_error()
    await _update_without_a_build_failed(panel)

    await _panel_shows(panel, "1.0.8", 1600, "webview")
    assert {"target_version": sent} in panel.entry.data[CONF_DEVICE_SETUP_AWAITS]
    await _panel_shows(panel, "1.0.8", 1600, "gecko")
    assert CONF_DEVICE_SETUP_AWAITS not in panel.entry.data
    assert panel.visible() == {SETUP}


async def test_a_cleared_build_that_runs_keeps_no_later_failure(
    panel: Panel,  # noqa: F811
) -> None:
    """The build that runs was cleared. One without a build, and an older one, failed.

    The dashboard is not ready, and the newest build becomes known a poll later.
    """
    hass, entry_id = panel.hass, panel.entry.entry_id
    await async_record_apk_submission(
        hass, entry_id, "1.0.8 build 1650", _release_file("1.0.8", 1650)
    )
    await panel.restart()
    await panel.clear_error()
    await async_record_update_failure(
        hass, entry_id, panel.entry.title, None, RuntimeError("connection lost")
    )
    await _fails_unsent(panel, "1.0.8", _release_file("1.0.8", 1600))

    for newest in (False, True):
        assert panel.visible() == {UPDATE}
        await _panel_shows(
            panel, "1.0.8", 1650, "webview", newest=newest, feed=True, dashboard=False
        )
    assert panel.visible() == set()


async def test_the_last_update_that_replaced_a_wait_decides_it(
    panel: Panel,  # noqa: F811
) -> None:
    """1.0.7 was sent after 1.0.9 was cleared. The panel is past it, on 1.0.8.

    1.0.8 had replaced a wait itself, the first one, before 1.0.9 was sent.
    """
    hass, entry_id = panel.hass, panel.entry.entry_id
    device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    for version, code in (
        ("1.0.6", 1450),
        ("1.0.8", 1600),
        ("1.0.9", 1700),
        ("1.0.7", 1500),
    ):
        apk = _release_file(version, code)
        await async_record_apk_submission(hass, entry_id, version, apk)
        await panel.restart()
        await panel.clear_error()
    await _webview_step_failed(panel)

    for newest in (False, True):
        await _panel_shows(panel, "1.0.8", 1600, "webview", newest=newest)
    assert CONF_DEVICE_SETUP_AWAITS not in panel.entry.data


async def test_an_update_cleared_since_is_not_awaited_once_another_follows_it(
    panel: Panel,  # noqa: F811
) -> None:
    """1.0.9 was cleared after 1.0.8, and then 1.0.8 was tried again."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    runs = _release_file("1.0.8", 1600)
    for apk in (_release_file("1.0.7", 1500), runs, _release_file("1.0.9", 1700)):
        await async_record_apk_submission(hass, entry_id, apk.version, apk)
        await panel.restart()
        await panel.clear_error()
    await _fails_unsent(panel, "1.0.8", runs)

    await _panel_shows(panel, "1.0.8", 1600, "webview", newest=False)
    assert CONF_DEVICE_SETUP_AWAITS not in panel.entry.data


async def test_a_proven_file_for_the_other_engine_leaves_the_running_one_provable(
    panel: Panel,  # noqa: F811
) -> None:
    """1.0.8 landed for one engine without its WebView step, then for the other."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    gecko = _release_file("1.0.8", 1600, gecko=True)
    await async_record_update_bundle(
        hass, entry_id, "1.0.8", artifact_record(gecko), app_verified=True
    )
    await async_record_update_failure(
        hass,
        entry_id,
        panel.entry.title,
        "1.0.8",
        RuntimeError("The app is installed; its WebView update is unfinished"),
        artifact=artifact_record(gecko),
        webview_pending=True,
        app_verified=True,
    )
    await async_record_apk_submission(
        hass, entry_id, "1.0.8", _release_file("1.0.8", 1600)
    )
    await panel.restart()
    assert await async_unproven_app_builds(hass, [entry_id]) != {}

    await _panel_shows(panel, "1.0.8", 1600, "webview")
    assert await async_unproven_app_builds(hass, [entry_id]) == {}


@pytest.mark.parametrize("cleared", [None, "unsent", "refused", "unanswered"])
async def test_a_later_update_that_was_never_sent_ends_with_the_one_sent_before_it(
    panel: Panel,  # noqa: F811
    cleared: str | None,
) -> None:
    """Whatever became of an update whose error the owner cleared before them."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    newer = replace(APK, tag="build-1600", version="1.0.8", sha256="1" * 64)

    device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    if cleared == "unsent":
        await _fails_unsent(panel, TARGET, APK)
    elif cleared == "refused":
        await _refused(panel, TARGET, APK)
    elif cleared == "unanswered":
        await async_record_apk_submission(hass, entry_id, TARGET, APK)
        await panel.restart()
    if cleared:
        await panel.clear_error()
    await async_record_apk_submission(hass, entry_id, TARGET, APK)
    await _fails_unsent(panel, "1.0.8 build 1600", newer)
    await panel.settle()
    assert panel.visible() == {UPDATE}

    panel.runs(TARGET)
    panel.proves = True
    await panel.entry.runtime_data.coordinator.async_refresh()
    await panel.settle()
    assert UPDATE not in panel.visible()
    assert await async_unproven_app_builds(hass, [entry_id]) == {}
    await panel.restart()
    assert UPDATE not in panel.visible()


async def test_an_update_never_sent_outlives_an_older_one_the_panel_proved(
    panel: Panel,  # noqa: F811
) -> None:
    """1.0.9 was cleared, 1.0.8 never left Home Assistant, and 1.0.7 then ran."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    apk = _release_file("1.0.9", 1700)
    await async_record_apk_submission(hass, entry_id, "1.0.9", apk)
    await panel.restart()
    await panel.clear_error()
    await _fails_unsent(panel, "1.0.8", _release_file("1.0.8", 1600))
    await _installed(panel, _release_file("1.0.7", 1500))
    assert panel.visible() == {UPDATE}

    for _ in range(2):
        await _panel_shows(panel, "1.0.7", 1500, "webview")
        assert panel.visible() == {UPDATE}
        await panel.restart()
    await _panel_shows(panel, "1.0.8", 1600, "webview")
    assert panel.visible() == set()
