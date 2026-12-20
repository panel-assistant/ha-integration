"""Home Assistant's modern frontend floor, read from the frontend this instance serves.

Home Assistant's ``index.html`` decides in its ``isModern`` user-agent test
which browsers get the modern build of the dashboard; every other browser gets
the slower legacy (ES5) build. The test changes with each frontend release, so
it is read from the installed frontend, never kept as a constant here, and a
panel's engine is judged by running that same test on a WebView user agent
carrying the engine version the panel reports.

Anything that cannot be read (no ``hass_frontend``, a page without the test,
a panel that reports no engine version) is ``unknown``, never ``below``.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from .const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)
_DATA_FLOOR = "modern_frontend_floor"
_IS_MODERN = re.compile(
    r"isModern=/(.+?)/\.test\(navigator\.userAgent\)(.*?)(?=</script>|;)", re.S
)
# The one extra condition current frontends add; anything else is unreadable.
_KNOWN_TAIL = re.compile(r'(?:&&"findLast"in Array\.prototype)?')
_CHROMIUM_VERSION = re.compile(r"\d+(?:\.\d+){1,3}")
# The user agent of an Android System WebView, with the engine version filled in.
_WEBVIEW_UA = (
    "Mozilla/5.0 (Linux; Android 10; K; wv) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Version/4.0 Chrome/{version} Mobile Safari/537.36"
)
# The user agent of the GeckoView engine a panel app can bundle.
_GECKO_UA = (
    "Mozilla/5.0 (Android 10; Mobile; rv:{version}) Gecko/{version} Firefox/{version}"
)
_USER_AGENTS = {"chromium": _WEBVIEW_UA, "gecko": _GECKO_UA}

FloorState = Literal["above", "below", "unknown"]


@dataclass(frozen=True, slots=True)
class ModernFloor:
    """The served frontend's modern-build test and the Chromium major it starts at."""

    test: re.Pattern[str]
    chromium: int

    def minimum(self, engine: str = "chromium") -> int | None:
        """The first major version of ``engine`` that gets the modern build."""
        if engine == "chromium":
            return self.chromium
        user_agent = _USER_AGENTS.get(engine)
        if user_agent is None:
            return None
        first = next(
            (
                major
                for major in range(1, 1000)
                if self.test.search(user_agent.format(version=f"{major}.0"))
            ),
            None,
        )
        # A test that admits every version of it names no floor for that engine.
        return None if first == 1 else first

    def state(self, engine_version: str | None, engine: str = "chromium") -> FloorState:
        """Whether ``engine`` at ``engine_version`` gets the modern build.

        ``engine`` is ``chromium`` for the system WebView or ``gecko`` for a
        bundled GeckoView; an engine this cannot name a user agent for is
        ``unknown``.
        """
        user_agent = _USER_AGENTS.get(engine)
        if (
            user_agent is None
            or not engine_version
            or _CHROMIUM_VERSION.fullmatch(engine_version) is None
        ):
            return "unknown"
        version = engine_version
        if engine == "chromium":
            version = ".".join([*engine_version.split("."), "0", "0", "0"][:4])
        if self.test.search(user_agent.format(version=version)):
            return "above"
        return "below"


def parse_modern_floor(html: str) -> ModernFloor | None:
    """Read the modern-build test from ``index.html``, or None when it has none."""
    match = _IS_MODERN.search(html)
    if match is None or _KNOWN_TAIL.fullmatch(match.group(2).strip()) is None:
        return None
    try:
        test = re.compile(match.group(1))
    except re.error:
        return None
    admitted = [
        major
        for major in range(1, 1000)
        if test.search(_WEBVIEW_UA.format(version=f"{major}.0.0.0"))
    ]
    # A test that admits every version, or none, is not one this reads correctly.
    if not admitted or admitted[0] == 1:
        return None
    return ModernFloor(test, admitted[0])


def _read_served_floor() -> ModernFloor | None:
    """Parse the ``index.html`` Core's frontend serves (executor).

    The path comes from the frontend component itself, which IndexView also
    uses; Panel Assistant does not import or require the frontend package.
    """
    try:
        from homeassistant.components.frontend import _frontend_root

        html = (Path(_frontend_root(None)) / "index.html").read_text(encoding="utf-8")
    except (ImportError, OSError, UnicodeDecodeError) as error:
        _LOGGER.debug("Cannot read the served frontend: %s", error)
        return None
    floor = parse_modern_floor(html)
    if floor is None:
        _LOGGER.warning(
            "Home Assistant's frontend has no modern-build test this version of"
            " Panel Assistant can read, so panels are not checked against it"
        )
    return floor


async def async_load_modern_floor(
    hass: HomeAssistant, config: Mapping[str, Any]
) -> None:
    """Read the served frontend's floor once per Home Assistant run.

    A development frontend (``development_repo`` or ``development_pr``) is not
    the installed package, so its floor is left unknown.
    """
    data = hass.data.setdefault(DOMAIN, {})
    if _DATA_FLOOR in data:
        return
    frontend = config.get("frontend") or {}
    if any(key in frontend for key in ("development_repo", "development_pr")):
        data[_DATA_FLOOR] = None
        return
    data[_DATA_FLOOR] = await hass.async_add_executor_job(_read_served_floor)


def modern_floor(hass: HomeAssistant) -> ModernFloor | None:
    """The floor read at setup, or None when it is unknown."""
    floor = hass.data.get(DOMAIN, {}).get(_DATA_FLOOR)
    return floor if isinstance(floor, ModernFloor) else None
