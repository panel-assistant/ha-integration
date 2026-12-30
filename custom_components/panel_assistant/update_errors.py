"""What a failed or refused panel update tells its owner.

Every update stage raises through these, so one failure reads the same whichever
route carried the update; the update entity records them as Repairs.
"""

from __future__ import annotations

import logging

from aiohttp.web import HTTPBadRequest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .client import LEGACY_HELPER_FAILURE
from .client_errors import PanelStorageFullError, UpdateRejectedError
from .const import DOMAIN
from .failure_issues import async_request_adb_authorization
from .release import ReleaseArtifact, is_feed_build_tag

# Every update stage logs as the update entity, so one logger setting covers the
# whole update path.
UPDATE_LOGGER = logging.getLogger(f"{__package__}.update")


class _UpdateRefusalError(ServiceValidationError, HTTPBadRequest):
    """Report an expected refusal cleanly through both HA service transports."""

    def __init__(self, panel: str, reason: str | None = None) -> None:
        if reason:
            message = f"{panel} refused the update: {reason}"
            key, placeholders = (
                "update_refused_by_panel",
                {"panel": panel, "reason": reason},
            )
        else:
            message = (
                f"{panel} refused the update request. "
                "Try again. If it happens again, choose Ask the developer in "
                "the Repair for this panel."
            )
            key, placeholders = "update_rejected", {"panel": panel}
        HTTPBadRequest.__init__(self, text=message)
        self._message = message
        self.translation_domain = DOMAIN
        self.translation_key = key
        self.translation_placeholders = placeholders


def refusal_error(panel: str, refusal: UpdateRejectedError) -> _UpdateRefusalError:
    """The panel's own reason, when its install result gave one."""
    if isinstance(refusal, PanelStorageFullError):
        return PanelNoSpaceError(panel)
    reason = str(refusal)
    if reason.startswith("refused ("):
        reason = reason.removeprefix("refused (").removesuffix(")")
    return _UpdateRefusalError(panel, reason or None)


class _KeyedUpdateRefusalError(_UpdateRefusalError):
    """An expected refusal the owner resolves, keyed like ``_update_error``."""

    def __init__(
        self,
        translation_key: str,
        fallback: str,
        placeholders: dict[str, str] | None = None,
    ) -> None:
        HTTPBadRequest.__init__(self, text=fallback)
        self._message = fallback
        self.translation_domain = DOMAIN
        self.translation_key = translation_key
        self.translation_placeholders = placeholders


def older_panel_approval_refusal() -> _KeyedUpdateRefusalError:
    """Older panel apps hold an update for approval on the panel until they update."""
    return _KeyedUpdateRefusalError(
        "update_approval_required",
        "Approve this update on the panel, then try again",
    )


class PanelInstallFailureError(_KeyedUpdateRefusalError):
    """A terminal APK failure reported by the panel's committed install."""

    def __init__(self, panel: str, reason: str, message: str) -> None:
        super().__init__(
            "update_failed_on_panel",
            f"The update on {panel} did not complete. {message}",
            {"panel": panel, "reason": message},
        )
        self.install_reason = reason
        self.install_message = message

    def verifier_unavailable(self, installed_version: str) -> bool:
        """Only 1.0.10 and 1.0.11 reported the verifier failure as a bare ERR."""
        return (
            self.install_reason == "staging_failed"
            and self.install_message
            == "install failed: the root helper could not run APK verification"
        ) or (
            self.install_reason == "helper_failure"
            and self.install_message == LEGACY_HELPER_FAILURE
            and installed_version in {"1.0.10", "1.0.11"}
        )


class PanelNoSpaceError(PanelInstallFailureError):
    """The panel has no room for the update, by its report or its own refusal."""

    def __init__(self, panel: str) -> None:
        message = (
            f"{panel} does not have enough free storage for this update. "
            "Restart the panel, unlock it if it asks, then try again. If there is "
            "still not enough room, remove apps you do not use in the panel's "
            "Android settings."
        )
        super().__init__(panel, "no_space", message)
        self._message = message
        self.translation_key = "update_no_space"
        self.translation_placeholders = {"panel": panel}


class PanelInstallOutcomeUnknownError(PanelInstallFailureError):
    """Completion timed out after the panel reported an ambiguous APK result."""

    def __init__(self, panel: str, message: str) -> None:
        super().__init__(panel, "unknown_reply", message)


def _update_error(translation_key: str, fallback: str) -> HomeAssistantError:
    """Return a localized update-action error with a useful log fallback."""
    return HomeAssistantError(
        fallback,
        translation_domain=DOMAIN,
        translation_key=translation_key,
    )


def panel_session_error() -> HomeAssistantError:
    """Tell the owner when the panel must reconnect before a retry."""
    return _update_error(
        "panel_session_required",
        "Wait for the panel to reconnect to Home Assistant, then try again. "
        "If it stays disconnected, restart the panel manually.",
    )


def _verification_error(artifact: ReleaseArtifact) -> HomeAssistantError:
    """Name what failed to verify: a feed build, or a GitHub release."""
    if is_feed_build_tag(artifact.tag):
        return _update_error(
            "build_verification_failed",
            "The build did not match the signed build feed",
        )
    return _update_error(
        "release_verification_failed", "The release did not match its signature"
    )


def adb_authorization_error(
    hass: HomeAssistant, entry_id: str, panel: str
) -> HomeAssistantError:
    """Raise the authorization Repair and say what the owner must approve."""
    async_request_adb_authorization(hass, entry_id)
    return HomeAssistantError(
        f"Updates are not allowed on {panel} yet. Open Home Assistant Repairs and "
        f"select Allow updates on {panel}, then tap Allow on the panel's "
        '"Allow debugging?" prompt.',
        translation_domain=DOMAIN,
        translation_key="adb_authorization_required",
        translation_placeholders={"panel": panel},
    )


def route_unavailable_reason(error: Exception | None, *, has_adb_artifact: bool) -> str:
    """Why a panel without an update route cannot be updated now."""
    return (
        str(error)
        if isinstance(error, HomeAssistantError)
        else "Home Assistant has no app update it can send to this panel at the moment."
        if not has_adb_artifact
        else "Home Assistant cannot send app updates to this panel at the moment. "
        "Check that the panel is on and connected to your network. If Home "
        "Assistant Repairs lists a problem for this panel, follow it."
    )
