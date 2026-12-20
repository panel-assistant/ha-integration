"""A coordinator test client whose endpoints follow its address like the real one."""

from __future__ import annotations

from types import SimpleNamespace

from yarl import URL

from custom_components.panel_assistant.client import HaPaneldClient


class PanelClientDouble(SimpleNamespace):
    """Stand-in client; set `address` to a `PanelAddress` before a poll."""

    @property
    def health_url(self) -> URL:
        """Derive the health endpoint from the current address, as the client does."""
        return HaPaneldClient.health_url.fget(self)  # type: ignore[attr-defined]
