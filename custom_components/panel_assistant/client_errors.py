"""How a request to a panel can fail."""

from __future__ import annotations

import re
from typing import Any

from .app_identity import LEGACY_PACKAGE_ID, PACKAGE_ID
from .wire_values import PACKAGE_NAME_PATTERN


class HaPaneldError(Exception):
    """Base exception for ha-paneld client failures."""


class InvalidAddressError(HaPaneldError):
    """Raised when a panel address cannot be normalized."""


class CannotConnectError(HaPaneldError):
    """Raised when a panel cannot be reached."""


class PanelSessionRequiredError(CannotConnectError):
    """Raised when a paired panel needs its management session for a write."""


class RequestRefusedError(CannotConnectError):
    """Raised when the panel answers a read with a refusal (HTTP 4xx).

    Callers that only need "no usable answer" still catch it as
    ``CannotConnectError``; the status and the panel's own words are kept for
    whoever has to say why.
    """

    def __init__(self, status: int, reason: str) -> None:
        super().__init__(f"HTTP {status} {reason}".rstrip())
        self.status = status
        self.reason = reason


class NoAnswerError(CannotConnectError):
    """Raised when the connection failed or timed out before any response began.

    A firewall that refuses, drops or tarpits the port looks like this; an
    HTTP status, a dropped reply or a stalled body means something answered.
    """


class InvalidResponseError(HaPaneldError):
    """Raised when a panel does not return the health contract."""


class UpdateRejectedError(HaPaneldError):
    """Raised when the panel refuses a requested component update."""


class PanelStorageFullError(UpdateRejectedError):
    """Raised when the panel has no room for the file it was offered."""


class UpdateBusyError(UpdateRejectedError):
    """Raised when another panel-owned destructive operation is active."""


class StagingUnavailableError(UpdateRejectedError):
    """Raised when the panel cannot take an app over the LAN at all."""


class UploadDisabledError(StagingUnavailableError):
    """Raised when the panel does not accept app uploads."""


class UpdateApprovalRequiredError(UpdateRejectedError):
    """An older panel requires approval on its own screen before retry."""


class HandBackRefusedError(UpdateRejectedError):
    """Raised when the panel did not give its home screen to another launcher.

    ``code`` is the panel's own refusal (``no-replacement-home``,
    ``ownership-unreadable``, ``package-state-unknown``), ``not-handed`` for a
    success that did not confirm another launcher took HOME, or ``unsupported``
    for an app too old to hand it back. ``launcher`` is the package of the
    recorded original home screen an ``original-home-missing`` refusal names.
    """

    def __init__(
        self, code: str, launcher: str | None = None, home_target: str | None = None
    ) -> None:
        super().__init__(code)
        self.code = code
        self.launcher = launcher
        self.home_target = home_target

    @classmethod
    def from_not_handed(cls, result: dict[str, Any]) -> HandBackRefusedError:
        """Carry only the app's exact safe component to the shell actuator."""
        if "home_target" not in result:
            return cls("not-handed")
        component = result["home_target"]
        if (
            not isinstance(component, str)
            or re.fullmatch(
                r"[A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*)+"
                r"/\.?[A-Za-z_][A-Za-z_0-9.]*",
                component,
            )
            is None
            or component.split("/")[0]
            in {PACKAGE_ID, LEGACY_PACKAGE_ID, "com.android.settings", "android"}
        ):
            return cls("unsafe-home-target")
        package, _, activity = component.partition("/")
        if activity.startswith("."):
            component = f"{package}/{package}{activity}"
        return cls("not-handed", home_target=component)

    @classmethod
    def from_refusal(cls, code: Any, original_home: Any) -> HandBackRefusedError:
        """Read the panel's refusal body, whether HTTP or its session carried it.

        Only the package of a well-formed ``original_home`` component is kept,
        so a malformed body leaves the launcher unnamed.
        """
        launcher = original_home.split("/")[0] if isinstance(original_home, str) else ""
        return cls(
            code if isinstance(code, str) else "refused",
            launcher if PACKAGE_NAME_PATTERN.fullmatch(launcher) else None,
        )
