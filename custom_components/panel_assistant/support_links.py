"""Where an owner sends a support report."""

from __future__ import annotations

from urllib.parse import urlencode

SUPPORT_REPORT_GUIDE_URL = "https://panel-assistant.io/go/support-report"
REPORT_ISSUE_URL = "https://panel-assistant.io/go/report-issue"
# /go drops a query on its way to GitHub, so the prefilled issue goes direct.
NEW_ISSUE_URL = "https://github.com/panel-assistant/ha-integration/issues/new"


def report_issue_url(
    reference: str,
    *,
    title: str = "Failed install or update",
    questions: str = "What were you doing?\n\n\nWhat happened on the panel?\n",
) -> str:
    """A new issue with the reference already in its title and body."""
    return f"{NEW_ISSUE_URL}?" + urlencode(
        {
            "title": f"{title} (support report {reference})",
            "body": f"Support report reference: {reference}\n\n{questions}",
        }
    )
