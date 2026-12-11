"""Bind a hand-built Repairs fix flow to its issue, on every supported Core."""

import inspect
from typing import Any

from homeassistant.components.repairs import RepairsFlow


def bind_issue(flow: Any, issue_id: str) -> None:
    """Give a fix flow its issue the way Core's flow manager does.

    Core 2026.8 sets the ``issue_id`` attribute. From Core 2026.11 the flow
    reads it from its context, and Core 2026.12 reports setting it directly.
    """
    flow.context = {**(getattr(flow, "context", None) or {}), "issue_id": issue_id}
    if not isinstance(inspect.getattr_static(RepairsFlow, "issue_id", None), property):
        flow.issue_id = issue_id
