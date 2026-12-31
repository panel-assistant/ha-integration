"""What a panel's saved updates still wait for."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .app_identity import PACKAGE_ID, reports_package
from .build_feed import parse_build_request
from .client import (
    LEGACY_HELPER_FAILURE,
    PANEL_INSTALL_FAILURE_REASONS,
    PORTAL_VERIFIER,
    is_newer_stable_version,
    is_version_at_least,
)
from .const import DOMAIN
from .issue_ids import ISSUE_UPDATE_PANEL_FAILURE, panel_failure_issue_id
from .release import is_install_release_tag, renderer_for_abis

if TYPE_CHECKING:
    from .release import ReleaseArtifact

_BUNDLE_UNFINISHED = "The combined app and WebView update is unfinished"


def _is_unverified_bundle(event: dict[str, Any], target_version: str | None) -> bool:
    """The intent an update saved for its target before the panel had the app."""
    return (
        event.get("reason") == _BUNDLE_UNFINISHED
        and event.get("app_verified") is not True
        and event.get("target_version") == target_version
    )


def _slow_transfer_rate(event: dict[str, Any]) -> str | None:
    transfer = event.get("transfer")
    if isinstance(transfer, dict) and transfer.get("slow") is True:
        rate = transfer.get("bytes_per_second")
        if isinstance(rate, (int, float)) and rate >= 0:
            return f"{rate / 1000:.0f}"
    return None


def saved_panel_install_reason(event: dict[str, Any]) -> str | None:
    """Read a fixed panel cause, including old reports with only a result line."""
    reason = event.get("install_reason")
    if isinstance(reason, str) and (
        reason in PANEL_INSTALL_FAILURE_REASONS
        or reason in ("helper_failure", PORTAL_VERIFIER)
    ):
        return reason
    message = event.get("reason")
    if (
        event.get("translation_key") == "update_refused_by_panel"
        and isinstance(message, str)
        and message.endswith(f" refused the update: {LEGACY_HELPER_FAILURE}")
    ):
        return "helper_failure"
    return None


def saved_attempt(events: object) -> dict[str, Any] | None:
    """Find the newest failed install or update: what Try again starts from."""
    if not isinstance(events, list):
        return None
    return next(
        (
            event
            for event in reversed(events)
            if isinstance(event, dict) and event.get("kind") in {"install", "update"}
        ),
        None,
    )


def saved_typed_update(events: object) -> dict[str, Any] | None:
    """Find the latest concrete APK result independently of Retry diagnostics."""
    if not isinstance(events, list):
        return None
    return next(
        (
            event
            for event in reversed(events)
            if isinstance(event, dict)
            and event.get("kind") == "update"
            and saved_panel_install_reason(event) is not None
        ),
        None,
    )


def saved_apk_update(
    events: object, runs: Callable[[dict[str, Any]], bool] = lambda _event: True
) -> dict[str, Any] | None:
    """Find the APK whose submission or saved terminal result requires proof.

    The newest one, of those that the panel ``runs``. What the owner cleared
    asks for none once an update to another build follows, or one that names no
    build and needs only a newer app than before it.
    """
    if not isinstance(events, list):
        return None
    # A failure of the WebView step alone replaces none.
    latest = next(
        (
            event
            for event in reversed(events)
            if isinstance(event, dict)
            and event.get("kind") == "update"
            and names_app_build(event)
        ),
        None,
    )
    if latest is not None and latest.get("owner_cleared"):
        latest = None
    target = latest.get("target_version") if latest is not None else None
    newest = (
        _saved_app_build(target, latest.get("artifact"))
        if latest is not None and isinstance(target, str)
        else None
    )

    def dismissed(event: dict[str, Any]) -> bool:
        if latest is None or event.get("owner_cleared") is not True:
            return False
        if newest is None:
            return True
        build = _saved_app_build(event["target_version"], event.get("artifact"))
        return build.version != newest.version or any(
            None not in known and known[0] != known[1]
            for known in ((build.code, newest.code), (build.sha256, newest.sha256))
        )

    return next(
        (
            event
            for event in reversed(events)
            if isinstance(event, dict)
            and event.get("kind") == "update"
            and isinstance(event.get("target_version"), str)
            and not dismissed(event)
            and (
                event.get("apk_submission") is True
                or _verified_app_bundle(event)
                or saved_panel_install_reason(event) is not None
            )
            and runs(event)
        ),
        None,
    )


def _verified_app_bundle(event: dict[str, Any]) -> bool:
    # Older combined-updater receipts attached the selected artifact after
    # proving the app; WebView-only and preflight errors never set both.
    return event.get("app_verified") is True or (
        event.get("translation_key") == "update_webview_unfinished"
        and isinstance(event.get("artifact"), dict)
    )


def requires_app_completion_proof(
    hass: HomeAssistant, issue_id: str, event: dict[str, Any] | None
) -> bool:
    """Keep typed Repairs under app completion rules, including during Retry."""
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    return (
        issue is not None and issue.translation_key == ISSUE_UPDATE_PANEL_FAILURE
    ) or (
        event is not None
        and (
            event.get("apk_submission") is True
            or _verified_app_bundle(event)
            or saved_panel_install_reason(event) is not None
            or saved_target_renderer(event.get("artifact")) == "gecko"
        )
    )


def _latest_update(events: object) -> dict[str, Any] | None:
    if not isinstance(events, list):
        return None
    return next(
        (
            event
            for event in reversed(events)
            if isinstance(event, dict) and event.get("kind") == "update"
        ),
        None,
    )


def _saved_target_code(target: str, artifact: object) -> int | None:
    descriptor = artifact.get("descriptor") if isinstance(artifact, dict) else None
    if isinstance(descriptor, dict) and isinstance(
        code := descriptor.get("version_code"), int
    ):
        return code
    return parse_build_request(target)


def saved_target_renderer(artifact: object) -> str | None:
    """A staging failure can name either APK before a submission is saved."""
    descriptor = artifact.get("descriptor") if isinstance(artifact, dict) else None
    abis = descriptor.get("supported_abis") if isinstance(descriptor, dict) else None
    return renderer_for_abis(abis) if isinstance(abis, (list, tuple)) and abis else None


def _saved_target_package(artifact: object) -> str:
    descriptor = artifact.get("descriptor") if isinstance(artifact, dict) else None
    package = descriptor.get("package_id") if isinstance(descriptor, dict) else None
    return package if isinstance(package, str) else PACKAGE_ID


def _unresolved_apk_updates(
    events: object, *, retractable: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Track each APK goal until a result for that goal settles its outcome."""
    unresolved: dict[UnprovenAppBuild, dict[str, Any]] = {}
    prior = None
    if not isinstance(events, list):
        return []
    for event in events:
        if not isinstance(event, dict) or event.get("kind") != "update":
            continue
        target = event.get("target_version")
        if not isinstance(target, str):
            continue
        goal = _saved_app_build(target, event.get("artifact"))
        reason = saved_panel_install_reason(event)
        if event.get("apk_refused") is True:
            continue
        if event.get("apk_submission") is True or reason in {
            "unknown_reply",
            "helper_failure",
        }:
            # A legacy answer releases only this delivery for the fleet.
            # Keep any earlier unanswered delivery of the same build.
            if (
                event.get("apk_answered") is True
                and goal in unresolved
                and unresolved[goal].get("owner_cleared") is not True
            ):
                continue
            previous = unresolved.pop(goal, None)
            if event is retractable:
                prior = previous
            unresolved[goal] = event
        elif _verified_app_bundle(event) or (
            reason is not None and event.get("apk_attempt_scoped") is not True
        ):
            # Legacy terminal reports carried the whole goal. Current attempts
            # settle their own submission through its exact callback.
            for saved in tuple(unresolved):
                if (
                    saved.version == goal.version
                    and saved.code == goal.code
                    and saved.package == goal.package
                    and (
                        saved.sha256 is None
                        or goal.sha256 is None
                        or saved.sha256 == goal.sha256
                    )
                ):
                    del unresolved[saved]
    retained = list(unresolved.values())
    if prior is not None:
        # Withdrawing the current attempt cannot settle an earlier one.
        for index, event in enumerate(retained):
            if event is retractable:
                retained.insert(index, prior)
                break
    return retained


def _only_cleared_left(events: list[Any]) -> bool:
    """Whether all that is left was sent before the owner's Clear error.

    An APK the panel refused after it leaves nothing outstanding either.
    """
    saved = [event for event in events if isinstance(event, dict)]
    return any(event.get("owner_cleared") is True for event in saved) and all(
        event.get("owner_cleared") is True or event.get("apk_refused") is True
        for event in saved
    )


def _matches_failed_app(
    event: dict[str, Any],
    version: str,
    code: int | None,
    package: str | None,
    verified_successor: bool,
    verified_stable_code: int | None,
    installed_sha256: str | None = None,
) -> bool:
    target = event.get("target_version")
    if not isinstance(target, str):
        return False
    target_version = target.partition(" build ")[0].removeprefix("v")
    artifact = event.get("artifact")
    target_code = _saved_target_code(target, artifact)
    if not reports_package(package, _saved_target_package(artifact)):
        return False
    # Old stable receipts have only a version label. Only a signed stable
    # descriptor for this version can supply their missing build identity.
    exact_code = target_code if target_code is not None else verified_stable_code
    if version == target_version and code is not None and code == exact_code:
        saved_sha = _saved_app_build(target, artifact).sha256
        return installed_sha256 is None or saved_sha in (None, installed_sha256)
    if not verified_successor:
        return False
    if target_code is not None:
        if (
            isinstance(artifact, dict)
            and is_install_release_tag(artifact.get("tag"))
            and version != target_version
            and is_version_at_least(version, target_version) is not True
        ):
            return False
        return code is not None and code > target_code
    return (
        version != target_version
        and is_version_at_least(version, target_version) is True
    )


def update_target_reached(
    event: dict[str, Any] | None,
    installed_version: str,
    installed_code: int | None,
    *,
    verified_success: bool = False,
    verified_current_code: int | None = None,
) -> bool:
    """Whether the panel's app reached the build a saved update event names."""
    if event is None:
        return verified_success
    target = event.get("target_version")
    if not isinstance(target, str):
        before = event.get("observed_before")
        if "observed_before" in event:
            if isinstance(before, list) and len(before) == 2:
                old_version, old_code = before
                if isinstance(old_version, str) and (
                    is_newer_stable_version(installed_version, old_version)
                    or (
                        installed_version == old_version
                        and isinstance(old_code, int)
                        and installed_code is not None
                        and installed_code > old_code
                    )
                ):
                    return True
            return verified_success
        return verified_success or (
            verified_current_code is not None
            and installed_code is not None
            and installed_code >= verified_current_code
        )
    target_code = parse_build_request(target)
    if target_code is not None:
        return installed_code is not None and installed_code >= target_code
    version = target.removeprefix("v")
    if is_version_at_least(installed_version, version) is not True:
        return False
    # A release can be built again under its name: its descriptor says which build.
    code = _saved_target_code(target, event.get("artifact"))
    return (
        installed_version != version
        or code is None
        or installed_code is None
        or installed_code >= code
    )


def names_app_build(event: dict[str, Any]) -> bool:
    """Whether a failed update names an app build the panel must reach.

    A pending WebView the provider recovered names none: no target, and no
    build the panel ran before. It proves no build, and needs none.
    """
    return not (
        event.get("webview_pending")
        and not isinstance(event.get("target_version"), str)
        and "observed_before" not in event
    )


def updates_reached(
    updates: list[Any],
    installed_version: str,
    installed_code: int | None,
    *,
    verified_success: bool = False,
    verified_current_code: int | None = None,
) -> bool:
    """Whether the panel's app reached every build these failed updates named.

    A later WebView-only failure names only the build already running, so it
    never confirms the app build an earlier failed update still needs. One
    that names no app build (``names_app_build``) needs none.
    """
    return all(
        isinstance(update, dict)
        and (
            not names_app_build(update)
            or update_target_reached(
                update,
                installed_version,
                installed_code,
                verified_success=verified_success,
                verified_current_code=verified_current_code,
            )
        )
        for update in updates
    )


def _cleared_update_goal(
    issue_id: str, events: Any
) -> tuple[str, list[dict[str, Any]], bool] | None:
    """What an update Repair the owner clears leaves unconfirmed.

    Its panel's entry, every build its report's updates name (the fields
    ``update_target_reached`` reads), and whether an APK the panel has not
    proved it runs is among its goals.
    """
    if not isinstance(events, list):
        return None
    entry_id = update_failure_entry_id(issue_id, events)
    updates = [
        event
        for event in events
        if isinstance(event, dict) and event.get("kind") == "update"
    ]
    if entry_id is None or not updates:
        return None
    return entry_id, _awaited_builds(updates), bool(_unresolved_apk_updates(events))


def _awaited_builds(updates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The builds a cleared report's updates leave the panel to reach."""
    return [
        {
            key: event[key]
            for key in ("target_version", "observed_before")
            if key in event
        }
        for event in updates
        if names_app_build(event)
    ]


@dataclass(frozen=True, slots=True)
class UnprovenAppBuild:
    """Saved identity of a dispatched APK, including legacy receipts."""

    version: str
    code: int | None
    package: str
    sha256: str | None

    def matches(self, target: str, artifact: ReleaseArtifact) -> bool:
        """Match the offer with the identity available in the receipt."""
        descriptor = artifact.descriptor
        if self.version != app_version(target):
            return False
        if self.sha256 is not None and self.sha256 != artifact.sha256:
            return False
        return descriptor is None or (
            self.package == descriptor.package_id
            and (self.code is None or self.code == descriptor.version_code)
        )


def _saved_app_build(target: str, artifact: object) -> UnprovenAppBuild:
    sha = artifact.get("sha256") if isinstance(artifact, dict) else None
    return UnprovenAppBuild(
        app_version(target),
        _saved_target_code(target, artifact),
        _saved_target_package(artifact),
        sha if isinstance(sha, str) and sha else None,
    )


def app_version(label: str) -> str:
    """The app version a target label names, without its build number."""
    return label.partition(" build ")[0].removeprefix("v")


def update_failure_entry_id(issue_id: str, events: list[Any]) -> str | None:
    """Return the entry an update failure Repair belongs to, if it is one."""
    for event in events:
        if not isinstance(event, dict):
            continue
        entry_id = event.get("entry_id")
        if (
            event.get("kind") in {"update", "retry_hold"}
            and isinstance(entry_id, str)
            and panel_failure_issue_id(f"update:{entry_id}") == issue_id
        ):
            return entry_id
    return None
