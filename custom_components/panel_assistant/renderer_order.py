"""Which engine should draw a panel's dashboard, from its profile's ordered list.

A device profile may name its dashboard renderers, most preferred first, under
``provisioning.software.renderers``. Panel Assistant takes the first one it can
achieve on the panel. A profile that names none means the system WebView alone,
which is what every panel did before the list existed.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass
from typing import TYPE_CHECKING

import yaml  # type: ignore[import-untyped]

from .webview import WebViewStatus, stored_profile_yaml, supplied_profile_yaml

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

WEBVIEW = "webview"
GECKO = "gecko"
RENDERERS = (WEBVIEW, GECKO)
DEFAULT_ORDER = (WEBVIEW,)

#: Panel Assistant has no GeckoView build to install on a panel yet.
NO_BUILD = "no_build"
# The panel's final refusals that leave its WebView as good as it will get:
# already updated, nothing to install, or kept current by Google Play.
_WEBVIEW_ACHIEVED = frozenset({"current", "no_candidate", "play_managed"})


@dataclass(frozen=True, slots=True)
class RendererChoice:
    """The profile's order, the engine it comes to, and why earlier ones were passed."""

    order: tuple[str, ...]
    chosen: str
    #: Each engine passed over before the chosen one, with the cause.
    passed_over: tuple[tuple[str, str], ...] = ()


def parse_profile_renderers(document: str) -> tuple[str, ...]:
    """Read ``provisioning.software.renderers`` from one profile YAML.

    An absent, empty or malformed list is the system WebView alone.
    """
    try:
        parsed = yaml.safe_load(document)
    except yaml.YAMLError:
        return DEFAULT_ORDER
    provisioning = parsed.get("provisioning") if isinstance(parsed, dict) else None
    software = provisioning.get("software") if isinstance(provisioning, dict) else None
    raw = software.get("renderers") if isinstance(software, dict) else None
    if (
        not isinstance(raw, list)
        or not raw
        or len(set(map(str, raw))) != len(raw)
        or any(item not in RENDERERS for item in raw)
    ):
        return DEFAULT_ORDER
    return tuple(raw)


@functools.lru_cache(maxsize=64)
def _supplied_renderers(profile_id: str | None) -> tuple[str, ...]:
    document = supplied_profile_yaml(profile_id)
    return parse_profile_renderers(document) if document is not None else DEFAULT_ORDER


def resolve_renderers(
    hass: HomeAssistant | None,
    entry_id: str | None,
    profile_id: str | None,
) -> tuple[str, ...]:
    """Resolve a panel's renderer order from the profile library or stock YAML."""
    document = stored_profile_yaml(hass, entry_id, profile_id)
    if document is not None:
        return parse_profile_renderers(document)
    return _supplied_renderers(profile_id)


def _passed_over(renderer: str, status: WebViewStatus) -> str | None:
    """Return why the panel cannot have this engine now, or None when it can."""
    if renderer == GECKO:
        return None if status.renderer_engine == GECKO else NO_BUILD
    # The system WebView is passed over only when the panel has finally refused
    # the update its profile wants. An update still to run, or one a Retry can
    # finish, keeps it.
    if status.refused and status.reason not in _WEBVIEW_ACHIEVED:
        return status.reason
    return None


def choose_renderer(order: tuple[str, ...], status: WebViewStatus) -> RendererChoice:
    """Walk the order and choose the first engine the panel can have.

    When none can be achieved the panel still draws with its system WebView.
    """
    passed_over: list[tuple[str, str]] = []
    for renderer in order:
        cause = _passed_over(renderer, status)
        if cause is None:
            return RendererChoice(order, renderer, tuple(passed_over))
        passed_over.append((renderer, cause))
    return RendererChoice(order, WEBVIEW, tuple(passed_over))
