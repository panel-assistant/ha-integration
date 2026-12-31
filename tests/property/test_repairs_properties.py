"""Property tests for the pure surface of ``panel_assistant.repairs``.

Covers the prefilled issue link built by ``report_issue_url`` and the routing
rule of ``async_create_fix_flow`` for entry-scoped Repairs (a fix flow is only
created when the issue id and the entry id in its data agree).
"""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import pytest
from homeassistant.data_entry_flow import UnknownStep
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import repairs
from custom_components.panel_assistant.device_setup import device_setup_issue_id
from custom_components.panel_assistant.issue_ids import (
    adb_authorization_issue_id,
    removal_issue_id,
)
from custom_components.panel_assistant.repairs import (
    AdbAuthorizationFlow,
    DeviceSetupFlow,
    PanelPermissionFlow,
    PanelRootLostFlow,
    RemoveFromPanelFlow,
    async_create_fix_flow,
)
from custom_components.panel_assistant.repairs_permission import permission_issue_id
from custom_components.panel_assistant.repairs_root import root_issue_id
from custom_components.panel_assistant.support_links import (
    NEW_ISSUE_URL,
    report_issue_url,
)

TEXT = st.text(max_size=40)
ENTRY_IDS = st.text(
    alphabet=st.characters(codec="ascii", exclude_categories=("Cc", "Cs")),
    min_size=1,
    max_size=24,
)

SCOPED = [
    (root_issue_id, PanelRootLostFlow),
    (removal_issue_id, RemoveFromPanelFlow),
    (device_setup_issue_id, DeviceSetupFlow),
    (permission_issue_id, PanelPermissionFlow),
    (adb_authorization_issue_id, AdbAuthorizationFlow),
]


def _create(issue_id, data):
    registry = MagicMock()
    registry.async_get_issue.return_value = None
    with patch.object(repairs, "ir") as ir:
        ir.async_get.return_value = registry
        return asyncio.run(async_create_fix_flow(MagicMock(), issue_id, data))


@given(reference=TEXT, title=TEXT)
def test_report_issue_url_round_trips_ref_and_title(reference, title):
    """The link opens a new issue whose title and body carry the reference.

    Promised by ``report_issue_url`` ("a new issue with the reference already
    in its title and body"): decoding the query returns the inputs exactly.
    """
    url = report_issue_url(reference, title=title)
    parts = urlsplit(url)
    assert url.startswith(NEW_ISSUE_URL + "?")
    assert "\n" not in url and " " not in url
    query = parse_qs(parts.query, keep_blank_values=True)
    assert set(query) == {"title", "body"}
    assert query["title"] == [f"{title} (support report {reference})"]
    assert query["body"][0].startswith(f"Support report reference: {reference}\n")


@given(reference=TEXT)
def test_report_issue_url_default_title_is_deterministic(reference):
    """Without a title the failed install title is used, the same every time.

    Promised by the ``title`` default of ``report_issue_url``.
    """
    url = report_issue_url(reference)
    assert url == report_issue_url(reference)
    query = parse_qs(urlsplit(url).query, keep_blank_values=True)
    assert query["title"] == [f"Failed install or update (support report {reference})"]


@pytest.mark.parametrize(("issue_id_for", "flow_cls"), SCOPED)
@given(entry_id=ENTRY_IDS)
def test_scoped_fix_flow_created_when_ids_agree(issue_id_for, flow_cls, entry_id):
    """An issue id built from the entry id in the data yields that flow.

    Promised by ``async_create_fix_flow`` routing for each entry-scoped Repair.
    """
    flow = _create(issue_id_for(entry_id), {"entry_id": entry_id})
    assert isinstance(flow, flow_cls)


@pytest.mark.parametrize(("issue_id_for", "flow_cls"), SCOPED)
@given(
    entry_id=ENTRY_IDS,
    other=ENTRY_IDS,
    bad=st.one_of(st.none(), st.integers(), st.lists(st.integers(), max_size=2)),
)
def test_scoped_fix_flow_refused_when_ids_disagree(
    issue_id_for, flow_cls, entry_id, other, bad
):
    """A mismatched, missing or non-string entry id raises ``UnknownStep``.

    Promised by ``async_create_fix_flow``: the issue id must equal the one
    derived from the entry id in the data.
    """
    issue_id = issue_id_for(entry_id)
    if other != entry_id:
        with pytest.raises(UnknownStep):
            _create(issue_id, {"entry_id": other})
    with pytest.raises(UnknownStep):
        _create(issue_id, {"entry_id": bad})
    with pytest.raises(UnknownStep):
        _create(issue_id, None)
    with pytest.raises(UnknownStep):
        _create(issue_id, {})
