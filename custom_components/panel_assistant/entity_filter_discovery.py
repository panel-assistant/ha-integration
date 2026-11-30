"""Where a dashboard's entities were found, for the Entity filter tab.

Three places find them: the saved configuration (read on save, on registry
change and hourly), panels reporting what they read while rendering, and
browsers doing the same while a dashboard is open or edited.
"""

from __future__ import annotations

from typing import Any


def discovery_summary(
    document: dict[str, Any], config_read: dict[str, Any] | None
) -> dict[str, Any]:
    """Summarise the three places entities are found, from data already held.

    Server: the saved configuration, read on save, registry change and hourly.
    Panel and browser: render-time reports, kept as evidence rows by observer.
    """
    rows = document.get("raw_observations", {}).get("ids", {})
    effective = set(document.get("effective", ()))
    reports: dict[str, Any] = {}
    for observer in ("panel", "browser"):
        mine = {
            entity_id: row
            for entity_id, row in rows.items()
            if isinstance(row, dict) and row.get("observer") == observer
        }
        seen = [row.get("last_seen") for row in mine.values()]
        reports[observer] = {
            "ids": len(mine),
            "missing": sum(row.get("missing") is True for row in mine.values()),
            "outside": len(set(mine) - effective),
            "last": max((t for t in seen if isinstance(t, str)), default=None),
        }
    reports["panel"]["added"] = sum(
        row.get("reported") is True for row in document.get("observed", {}).values()
    )
    return {
        "server": {
            "read_at": (config_read or {}).get("at"),
            "analyzed_at": document.get("analyzed_at"),
            "static": len(document.get("static", ())),
        },
        **reports,
    }
