"""Panel build admission owned by the running Panel Assistant."""

from .client import _version_key, is_version_at_least
from .const import (
    INTEGRATION_VERSION,
    MAX_ANDROID_INTEGER,
    PAIRED_APP,
    PROTOCOL_MAX,
    PROTOCOL_MIN,
)
from .wire_values import is_valid_panel_version


def prereleases_allowed() -> bool:
    """Allow prereleases when running a proven prerelease of Panel Assistant."""
    version = _version_key(INTEGRATION_VERSION)
    return version is not None and not version[1]


def paired_app(version_name: str, version_code: int | None) -> bool:
    """Whether a build is the app build this Panel Assistant release declares."""
    return PAIRED_APP is not None and (version_name, version_code) == PAIRED_APP


def overlaps(low: int, high: int) -> bool:
    """Return whether a panel's protocol range shares a version with ours."""
    return low <= PROTOCOL_MAX and high >= PROTOCOL_MIN


def build_allowed(
    version_name: str,
    protocol_min: int | None,
    protocol_max: int | None,
    *,
    allow_prerelease: bool,
) -> bool:
    """Require a proven channel and native range before admitting an APK."""
    if (
        type(version_name) is not str
        or not is_valid_panel_version(version_name)
        or type(protocol_min) is not int
        or type(protocol_max) is not int
        or not 1 <= protocol_min <= protocol_max <= MAX_ANDROID_INTEGER
        or not overlaps(protocol_min, protocol_max)
    ):
        return False
    version = _version_key(version_name)
    if "-" in version_name:
        prerelease = version_name.partition("-")[2]
        if any(
            not part or (part.isdigit() and len(part) > 1 and part.startswith("0"))
            for part in prerelease.split(".")
        ):
            return False
    return version is not None and (version[1] or allow_prerelease is True)


def version_allowed(
    version_name: str,
    version_code: int | None,
    installed_version: str,
    installed_code: int | None,
    *,
    feed: bool = False,
) -> bool:
    """Never older than the installed build once it runs 1.0 or later.

    An app older than 1.0.0-rc1 goes to 1.0.x first: app 1.1 supports nothing
    earlier.

    A signed build feed entry is older or newer by versionCode first
    (``feed_build_key``); a GitHub release by name first.
    """
    installed = _version_key(installed_version)
    candidate = _version_key(version_name)
    if installed is None or candidate is None:
        return False
    before_1_0 = not is_version_at_least(installed_version, "1.0.0-rc1")
    if before_1_0 and candidate[0] >= (1, 1, 0):
        return False
    if installed[0] < (1, 0, 0):
        return True
    if feed and type(installed_code) is int:
        return type(version_code) is int and feed_build_key(
            version_name, version_code
        ) >= feed_build_key(installed_version, installed_code)
    return version_not_older(
        version_name, version_code, installed_version, installed_code
    )


def feed_build_key(
    version_name: str, version_code: int
) -> tuple[int, tuple[tuple[int, int, int], bool, tuple[tuple[int, str, int], ...]]]:
    """Order signed build feed entries by versionCode, then by name.

    The feed carries every build of a release line in versionCode order,
    so a line renumbered to a lower name (1.0.0-rc1 became 0.9.11-rc1) still
    ranks by when it was built. GitHub releases keep name-first order.
    """
    return (version_code, _version_key(version_name) or ((0, 0, 0), False, ()))


def feed_build_newer(
    version_name: str,
    version_code: int | None,
    installed_version: str,
    installed_code: int | None,
) -> bool:
    """A feed build is an upgrade only when it ranks above the installed build."""
    return (
        type(version_code) is int
        and type(installed_code) is int
        and feed_build_key(version_name, version_code)
        > feed_build_key(installed_version, installed_code)
    )


def version_not_older(
    version_name: str,
    version_code: int | None,
    installed_version: str,
    installed_code: int | None,
) -> bool:
    """The build is the installed release or a later one, by name and code."""
    installed = _version_key(installed_version)
    candidate = _version_key(version_name)
    return (
        installed is not None
        and candidate is not None
        and candidate >= installed
        and (
            version_code is None
            or installed_code is None
            or version_code >= installed_code
        )
    )


def policy_for() -> dict[str, int | bool]:
    """Advertise the running integration's policy in an authenticated hello grant."""
    return {
        "protocolMin": PROTOCOL_MIN,
        "protocolMax": PROTOCOL_MAX,
        "prerelease": prereleases_allowed(),
    }
