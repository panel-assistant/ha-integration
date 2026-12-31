"""Bind a release to a panel before showing or downloading an install plan."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .release import ReleaseArtifact, ReleaseResolutionError
from .renderer_order import resolve_renderers, select_renderer_build
from .renderer_preference import AUTOMATIC, renderer_preference
from .webview import WebViewStatus, matching_entry_ids
from .wire_values import is_valid_discovery_id


@dataclass(frozen=True, slots=True)
class InstallPanel:
    """Observed installer facts. A stored profile takes precedence over the probe."""

    model: str
    device: str
    abis: tuple[str, ...]
    sdk: int | None
    available_bytes: int | None
    entry: ConfigEntry | None
    #: What the installed app says of its WebView, when it already answers.
    webview: WebViewStatus | None = None

    def select(self, hass: HomeAssistant, release: ReleaseArtifact) -> ReleaseArtifact:
        """Use the only stock Gecko-first match before the app can report a profile."""
        runtime = getattr(self.entry, "runtime_data", None)
        snapshot = runtime.coordinator.data if runtime else None
        webview = self.webview or (
            snapshot.status.webview if snapshot and snapshot.status else None
        )
        profile_id = webview.profile_id if webview else None
        if not profile_id and (self.model.lower(), self.device.lower()) == (
            "kftrwi",
            "trona",
        ):
            profile_id = "amazon-fire-hd-10-trona"
        entry_id = self.entry.entry_id if self.entry else None
        order = resolve_renderers(hass, entry_id, profile_id)
        preference = renderer_preference(self.entry) if self.entry else AUTOMATIC
        selected, choice = select_renderer_build(
            release,
            order,
            status=webview,
            preference=preference,
            abis=self.abis,
            sdk=self.sdk,
            available_bytes=self.available_bytes,
        )
        if selected is None and preference == AUTOMATIC:
            # An update can wait for room. An install its owner asked for goes on.
            return release
        if selected is None:
            raise ReleaseResolutionError(choice.blocked_reason)
        return selected


def browser_panel(hass: HomeAssistant, value: dict[str, Any]) -> InstallPanel:
    """Accept observed facts only. The browser cannot supply an engine or URL."""
    if not isinstance(value, dict) or set(value) != {
        "model",
        "device",
        "abis",
        "sdk",
        "available_bytes",
        "discovery_id",
        "legacy_discovery_id",
    }:
        raise ValueError
    abis = value["abis"]
    sdk = value["sdk"]
    space = value["available_bytes"]
    if (
        not isinstance(abis, list)
        or not 1 <= len(abis) <= 16
        or not all(
            isinstance(s, str) and len(s) <= 128
            for s in [*abis, value["model"], value["device"]]
        )
        or type(sdk) is not int
        or not 1 <= sdk <= 1000
        or (space is not None and (type(space) is not int or not 0 <= space < 2**63))
    ):
        raise ValueError
    identities = value["discovery_id"], value["legacy_discovery_id"]
    for identity in identities:
        if identity is not None and (
            not isinstance(identity, str) or not is_valid_discovery_id(identity)
        ):
            raise ValueError
    entries = matching_entry_ids(hass, *identities) if any(identities) else ()
    if len(entries) > 1:
        raise ValueError
    entry = hass.config_entries.async_get_entry(entries[0]) if entries else None
    return InstallPanel(value["model"], value["device"], tuple(abis), sdk, space, entry)
