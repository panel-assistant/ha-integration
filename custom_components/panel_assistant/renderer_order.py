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

from .build_feed import FeedBuild
from .profile_schema import field_values
from .release import ReleaseArtifact
from .renderer_preference import AUTOMATIC
from .update_policy import overlaps
from .webview import (
    WEBVIEW_ACHIEVED,
    WebViewStatus,
    stored_profile_yaml,
    supplied_profile_yaml,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

WEBVIEW = "webview"
GECKO = "gecko"
RENDERERS = field_values("provisioning.software.renderers")
DEFAULT_ORDER = (WEBVIEW,)

NO_BUILD = "no_build"


@dataclass(frozen=True, slots=True)
class RendererChoice:
    """The profile's order, the engine it comes to, and why earlier ones were passed."""

    order: tuple[str, ...]
    chosen: str
    #: Each engine passed over before the chosen one, with the cause.
    passed_over: tuple[tuple[str, str], ...] = ()
    blocked_reason: str | None = None


@functools.lru_cache(maxsize=64)
def parse_profile_renderers(document: str) -> tuple[str, ...]:
    """Read ``provisioning.software.renderers`` from one profile YAML.

    An absent, empty or malformed list is the system WebView alone. Entity
    writes ask many times over, and the answer depends on the text alone.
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


def resolve_renderers(
    hass: HomeAssistant | None,
    entry_id: str | None,
    profile_id: str | None,
) -> tuple[str, ...]:
    """Resolve a panel's renderer order from the profile library or stock YAML."""
    document = stored_profile_yaml(hass, entry_id, profile_id)
    if document is None:
        document = supplied_profile_yaml(profile_id)
    return DEFAULT_ORDER if document is None else parse_profile_renderers(document)


def webview_unachievable(status: WebViewStatus | None) -> bool:
    """The panel finally refused the update its WebView needs for the dashboard.

    An update still to run, or one a Retry can finish, does not count, and
    neither does a WebView that shows the dashboard without it. While that is
    unread, the panel keeps whichever engine it runs.
    """
    return (
        status is not None
        and status.refused
        and status.reason not in WEBVIEW_ACHIEVED
        and (
            status.shows_dashboard is False
            or (status.shows_dashboard is None and status.renderer_engine == GECKO)
        )
    )


def _passed_over(
    renderer: str, status: WebViewStatus | None, gecko_reason: str | None
) -> str | None:
    """Return why the panel cannot have this engine now, or None when it can."""
    if renderer == GECKO:
        return gecko_reason
    return status.reason if status and webview_unachievable(status) else None


def choose_renderer(
    order: tuple[str, ...],
    status: WebViewStatus | None,
    *,
    preference: str = AUTOMATIC,
    gecko_reason: str | None = NO_BUILD,
    installing: bool = False,
) -> RendererChoice:
    """Walk the order and choose the first engine the panel can have.

    When none can be achieved the panel still draws with its system WebView.
    """
    if preference != AUTOMATIC and preference not in order:
        return RendererChoice(order, preference, (), "outside_profile")
    if status and status.renderer_engine == GECKO:
        if not installing:
            gecko_reason = None
        if (
            preference == AUTOMATIC
            and GECKO in order
            and (gecko_reason is None or not status.shows_dashboard)
        ):
            # The panel stays on its own engine. A build it cannot take now waits,
            # unless its WebView shows the dashboard just as well.
            preference = GECKO
    elif preference == WEBVIEW:
        # The panel has its WebView, whatever update of it was refused.
        return RendererChoice(order, WEBVIEW)
    passed_over: list[tuple[str, str]] = []
    for renderer in order if preference == AUTOMATIC else (preference,):
        cause = _passed_over(renderer, status, gecko_reason)
        if cause is None:
            return RendererChoice(order, renderer, tuple(passed_over))
        passed_over.append((renderer, cause))
    if preference == AUTOMATIC:
        # A refused WebView upgrade still leaves the system engine installed.
        return RendererChoice(order, WEBVIEW, tuple(passed_over))
    return RendererChoice(order, preference, tuple(passed_over), passed_over[-1][1])


def select_renderer_build[T: (FeedBuild, ReleaseArtifact)](
    build: T,
    order: tuple[str, ...],
    *,
    status: WebViewStatus | None = None,
    preference: str = AUTOMATIC,
    abis: tuple[str, ...] = (),
    sdk: int | None = None,
    available_bytes: int | None = None,
    max_update_bytes: int | None = None,
    staged_sha256: str | None = None,
    reserve_bytes: int = 0,
) -> tuple[T | None, RendererChoice]:
    """Choose one authenticated artifact for the already selected version."""
    variants = {v.abi: v for v in build.variants if v.renderer == GECKO}
    gecko = None
    reason: str | None = "unsupported_abi" if variants else NO_BUILD
    for abi in abis:
        variant = variants.get(abi)
        if variant is None:
            continue
        metadata = variant if isinstance(variant, FeedBuild) else variant.descriptor
        # Only the exact bytes already on the panel need one remaining copy.
        staged = metadata is not None and metadata.apk_sha256 == staged_sha256
        copies = 1 if staged else 2
        if metadata is None or sdk is None or sdk < metadata.min_sdk:
            reason = "unsupported_sdk"
        elif (
            variant.protocol_min is None
            or variant.protocol_max is None
            or not overlaps(variant.protocol_min, variant.protocol_max)
        ):
            reason = "unsupported_protocol"
        elif available_bytes is None:
            reason = "unknown_storage"
        elif (
            # The panel's own limit, when its app reports one.
            metadata.apk_size > max_update_bytes
            if max_update_bytes is not None and not staged
            else available_bytes < copies * metadata.apk_size + reserve_bytes
        ):
            reason = "insufficient_storage"
        else:
            gecko = variant
            reason = None
            break

    choice = choose_renderer(
        order, status, preference=preference, gecko_reason=reason, installing=True
    )
    if choice.blocked_reason:
        return None, choice
    return (gecko if choice.chosen == GECKO else build), choice
