"""Property tests for the pure surface of ``panel_assistant.update_progress``.

Covers the time-only progress bar, the forward-only update stages, the single
attempt held per update, the restart hold, the prompt-completion deadline and the
rule that turns a finished install result into a refusal or nothing.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import update_progress as up
from custom_components.panel_assistant.client import (
    PanelInstallStatus,
    legacy_staged_install_refusal_label,
)
from custom_components.panel_assistant.client_errors import UpdateRejectedError
from custom_components.panel_assistant.update_errors import (
    PanelInstallFailureError,
    _UpdateRefusalError,
)

elapsed = st.floats(min_value=0, max_value=10_000, allow_nan=False)
stages = st.sampled_from(up._STAGES)
texts = st.text(max_size=30)
components = st.sampled_from(["APK", "ha-paneld", "other"])


def _progress(available: bool = True) -> tuple[up.UpdateProgress, MagicMock, MagicMock]:
    coordinator = SimpleNamespace(available=available, expected_restart=False)
    writes = MagicMock()
    progress = up.UpdateProgress("entry", coordinator, MagicMock(), writes)  # type: ignore[arg-type]
    return progress, coordinator, writes


def _begun(available: bool = True):
    progress, coordinator, writes = _progress(available)
    with patch.object(up, "async_track_time_interval", return_value=MagicMock()):
        progress.begin(MagicMock(), "1.0", "1.1")
    return progress, coordinator, writes


@given(waits=st.lists(elapsed, min_size=2, max_size=8))
def test_percentage_is_monotonic_and_capped(waits):
    """The bar never moves back and never passes 95 until the update ends.

    Promised in update_progress: the comment above ``_PROGRESS_PACE_SECONDS``
    ("never passes 95 % until the update ends") and ``UpdateProgress.percentage``.
    """
    progress, _, _ = _begun()
    assert progress.attempt is not None
    start = progress.attempt.started
    values = []
    for wait in sorted(waits):
        with patch.object(up, "_now", return_value=start + wait):
            values.append(progress.percentage)
    assert all(isinstance(v, int) and 0 <= v <= 95 for v in values)
    assert values == sorted(values)


@given(wait=elapsed)
def test_percentage_follows_time_alone_and_clock_skew_reads_zero(wait):
    """With no attempt there is no bar; time before the start never goes negative.

    Promised in ``UpdateProgress.percentage`` ("by time alone") and ``max(0.0, ...)``.
    """
    progress, _, _ = _progress()
    assert progress.percentage is None
    progress, _, _ = _begun()
    start = progress.attempt.started
    with patch.object(up, "_now", return_value=start - wait):
        assert progress.percentage == 0
    with patch.object(up, "_now", return_value=start):
        assert progress.percentage == 0


@given(sequence=st.lists(stages, min_size=1, max_size=12))
def test_stages_only_advance(sequence):
    """Stages never go back within a delivery and each advance writes once.

    Promised in ``UpdateProgress.enter`` ("stages never go back within a delivery").
    """
    progress, _, writes = _begun()
    seen = []
    for stage in sequence:
        progress.enter(stage)
        seen.append(progress.attempt.stage)
    indexes = [up._STAGES.index(s) for s in seen]
    assert indexes == sorted(indexes)
    assert seen[-1] == max(sequence, key=up._STAGES.index)
    changes = sum(1 for a, b in zip([None, *seen], seen, strict=False) if a != b)
    assert writes.call_count == changes


@given(sequence=st.lists(stages, max_size=6))
def test_enter_without_an_attempt_changes_nothing(sequence):
    """Entering a stage with no update under way writes nothing.

    Promised in ``UpdateProgress.enter`` (returns when there is no attempt).
    """
    progress, _, writes = _progress()
    for stage in sequence:
        progress.enter(stage)
    assert progress.attempt is None
    writes.assert_not_called()


@given(first=st.tuples(texts, texts), second=st.tuples(texts, texts))
def test_begin_keeps_the_first_attempt_and_end_clears_it(first, second):
    """A second begin never replaces the attempt; end restores the restart flag.

    Promised in ``UpdateProgress.begin`` ("fix what the update shows until the
    panel runs the target build") and the ``_Attempt`` docstring.
    """
    progress, coordinator, _ = _progress()
    stop = MagicMock()
    with patch.object(up, "async_track_time_interval", return_value=stop) as track:
        progress.begin(MagicMock(), *first)
        attempt = progress.attempt
        progress.begin(MagicMock(), *second)
        assert progress.attempt is attempt
        assert (attempt.installed, attempt.latest) == first
        assert track.call_count == 1
        assert coordinator.expected_restart is True
        progress.end()
        progress.end()
    assert progress.attempt is None
    assert coordinator.expected_restart is False
    stop.assert_called_once()


@given(
    accepted=st.booleans(),
    available=st.booleans(),
    noticed=st.booleans(),
    calls=st.integers(1, 4),
)
def test_restart_is_projected_once_and_only_for_an_absent_accepted_panel(
    accepted, available, noticed, calls
):
    """The restart hold needs an accepted update and an absent app, and runs once.

    Promised in ``hold_through_restart`` ("as restarting, once") and the
    ``restarting`` property.
    """
    progress, coordinator, _ = _begun(available)
    if accepted:
        progress.enter("installing", write=False)
    sessions = MagicMock()
    sessions.restart_notice.return_value = object() if noticed else None
    with patch.object(up, "async_get_sessions", return_value=sessions):
        for _ in range(calls):
            progress.hold_through_restart(MagicMock())
    should_hold = accepted and not available
    assert progress.attempt.restart_projected is should_hold
    assert progress.restarting is should_hold
    if should_hold:
        assert progress.attempt.stage == "away"
        assert sessions.set_restart_notice.call_count == (0 if noticed else 1)
    else:
        sessions.set_restart_notice.assert_not_called()
    coordinator.available = True
    assert progress.restarting is False


@given(
    running=st.booleans(),
    component=components,
    awaiting=st.booleans(),
    wanted=components,
)
def test_confirmation_deadline_only_for_a_waiting_prompt_of_the_component(
    running, component, awaiting, wanted
):
    """A deadline exists only while that component waits on the install prompt.

    Promised in ``_confirmation_completion_deadline`` (prompt, install and health
    grace bound the wait).
    """

    async def run():
        status = PanelInstallStatus(
            running=running, component=component, awaiting_confirmation=awaiting
        )
        now = asyncio.get_running_loop().time()
        return now, up._confirmation_completion_deadline(status, wanted)

    now, deadline = asyncio.run(run())
    if running and awaiting and component == wanted:
        assert deadline is not None
        assert deadline - now == pytest.approx(
            up._ANDROID_CONFIRMATION_MAX_SECONDS
            + up._ANDROID_PACKAGE_INSTALL_MAX_SECONDS
            + up._RESTART_HEALTH_GRACE_SECONDS,
            abs=5,
        )
    else:
        assert deadline is None


def _hass():
    hass = MagicMock()
    hass.config_entries.async_get_entry.return_value = None
    return hass


def _check(operation, component):
    progress, _, _ = _progress()
    progress._raise_finished_failure(_hass(), operation, component)


@given(component=components, message=texts, reason=st.none() | texts)
def test_unfinished_or_foreign_results_never_raise(component, message, reason):
    """No result, a running one, or another component's proves nothing.

    Promised in ``_raise_finished_failure`` (its docstring and first guard).
    """
    _check(None, component)
    _check(
        PanelInstallStatus(
            running=True, component=component, message=message, install_reason=reason
        ),
        component,
    )
    other = "other" if component != "other" else "APK"
    _check(
        PanelInstallStatus(
            running=False, component=other, message=message, install_reason=reason
        ),
        component,
    )


@given(
    component=components,
    message=texts.filter(
        lambda m: (
            not m.startswith(
                (
                    "refused (",
                    "update not installed:",
                    "update not confirmed",
                    "install failed",
                    "install blocked",
                    "cancelled",
                    "error:",
                )
            )
            and legacy_staged_install_refusal_label(m) is None
        )
    ),
)
def test_unrecognised_finished_text_without_reason_is_not_a_failure(component, message):
    """An empty or successful finished slot proves nothing.

    Promised in the ``_raise_finished_failure`` docstring ("an empty or successful
    slot proves nothing").
    """
    _check(
        PanelInstallStatus(running=False, component=component, message=message),
        component,
    )


@given(component=components, reason=st.text(min_size=1, max_size=20), message=texts)
def test_a_reported_install_reason_raises_that_reason(component, reason, message):
    """A finished result carrying an install reason raises it as the failure.

    Promised in ``_raise_finished_failure`` ("keep explicit failed results").
    """
    if reason == "unknown_reply" and message.startswith("install outcome unknown:"):
        return
    operation = PanelInstallStatus(
        running=False, component=component, message=message, install_reason=reason
    )
    with pytest.raises(PanelInstallFailureError) as caught:
        _check(operation, component)
    assert caught.value.install_reason == reason


@given(component=components, tail=texts)
def test_unknown_outcome_resolves_through_the_build_checks(component, tail):
    """An unknown install outcome is left to the build and HOME checks.

    Promised in ``_raise_finished_failure`` ("This result can resolve through the
    build and HOME checks").
    """
    operation = PanelInstallStatus(
        running=False,
        component=component,
        message="install outcome unknown:" + tail,
        install_reason="unknown_reply",
    )
    _check(operation, component)


@given(reason=texts)
def test_apk_refusal_text_raises_rejected_and_other_components_a_refusal(reason):
    """A raw ``refused (...)`` APK line is a rejected update, not a panel failure.

    Promised in ``_raise_finished_failure`` (APK ``refused (`` branch).
    """
    message = f"refused ({reason})"
    apk = PanelInstallStatus(running=False, component="APK", message=message)
    with pytest.raises(UpdateRejectedError) as caught:
        _check(apk, "APK")
    assert str(caught.value) == message
    app = PanelInstallStatus(running=False, component="ha-paneld", message=message)
    with pytest.raises(_UpdateRefusalError):
        _check(app, "ha-paneld")
