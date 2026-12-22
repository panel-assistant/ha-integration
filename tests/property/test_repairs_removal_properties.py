"""Property tests for ``panel_assistant.repairs_removal``.

Covers the identifier helpers for the owner-requested removal Repair
(``removal_issue_id`` and ``removal_notification_id``), the request step
``async_request_removal`` (it only creates the confirmation, with the issue and
notice named by those helpers) and the two ``RemoveFromPanelFlow`` steps that
end without touching the panel (keeping the app, and a vanished entry).
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import repairs_removal
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.device_setup import device_setup_issue_id
from custom_components.panel_assistant.issue_ids import (
    ISSUE_REMOVE_FROM_PANEL,
    async_dismiss_removal_notification,
    removal_issue_id,
    removal_notification_id,
)
from custom_components.panel_assistant.repairs_failure import adb_authorization_issue_id
from custom_components.panel_assistant.repairs_permission import permission_issue_id
from custom_components.panel_assistant.repairs_removal import (
    RemoveFromPanelFlow,
    async_request_removal,
)
from custom_components.panel_assistant.repairs_root import root_issue_id
from tests.repair_flow_helpers import bind_issue

ENTRY_IDS = st.text(
    alphabet=st.characters(codec="ascii", exclude_categories=("Cc", "Cs")),
    min_size=1,
    max_size=24,
)
PANEL_NAMES = st.text(
    alphabet=st.characters(
        codec="ascii", exclude_categories=("Cc", "Cs"), exclude_characters="{}"
    ),
    min_size=1,
    max_size=20,
)
OTHER_SCOPED = [
    root_issue_id,
    device_setup_issue_id,
    permission_issue_id,
    adb_authorization_issue_id,
]


@given(a=ENTRY_IDS, b=ENTRY_IDS)
def test_removal_ids_are_one_to_one_with_the_entry(a, b):
    """Each panel gets its own issue id and notice id, and the entry id is recoverable.

    Promised by ``removal_issue_id`` ("one owner-started removal request
    attached to its panel") and ``removal_notification_id``.
    """
    assert removal_issue_id(a).removeprefix(f"{ISSUE_REMOVE_FROM_PANEL}_") == a
    assert removal_notification_id(a).endswith(f"_{a}")
    assert (a == b) == (removal_issue_id(a) == removal_issue_id(b))
    assert (a == b) == (removal_notification_id(a) == removal_notification_id(b))


@given(entry_id=ENTRY_IDS)
def test_removal_issue_id_is_the_routed_prefix_and_distinct_from_notice(entry_id):
    """The issue id carries the prefix that fix-flow routing keys on.

    Promised by ``async_create_fix_flow`` in repairs.py, which routes issue ids
    starting with ``remove_from_panel_``; the notice lives in the integration's
    own namespace and never equals the issue id.
    """
    issue_id = removal_issue_id(entry_id)
    assert issue_id.startswith(f"{ISSUE_REMOVE_FROM_PANEL}_")
    assert removal_notification_id(entry_id).startswith(f"{DOMAIN}_")
    assert issue_id != removal_notification_id(entry_id)


@given(a=ENTRY_IDS, b=ENTRY_IDS, which=st.integers(0, len(OTHER_SCOPED) - 1))
def test_removal_issue_id_never_collides_with_other_scoped_issues(a, b, which):
    """No other entry-scoped Repair can produce a removal issue id.

    Promised by the per-panel routing in ``async_create_fix_flow``: each
    entry-scoped Repair is told apart by its issue id.
    """
    assert removal_issue_id(a) != OTHER_SCOPED[which](b)


@given(entry_id=ENTRY_IDS)
def test_flow_reports_the_entry_it_was_built_for(entry_id):
    """The flow reports exactly the panel it was created for.

    Promised by ``RemoveFromPanelFlow.report_entry_id`` and its constructor.
    """
    assert RemoveFromPanelFlow(entry_id).report_entry_id() == entry_id


@given(entry_id=ENTRY_IDS)
def test_dismiss_withdraws_only_the_entrys_notice(entry_id):
    """Dismissal targets the notice named by ``removal_notification_id``.

    Promised by ``async_dismiss_removal_notification`` ("withdraw the notice").
    """
    hass = MagicMock()
    with patch.object(repairs_removal, "persistent_notification") as pn:
        async_dismiss_removal_notification(hass, entry_id)
    pn.async_dismiss.assert_called_once_with(hass, removal_notification_id(entry_id))


@given(entry_id=ENTRY_IDS, panel=PANEL_NAMES)
def test_request_without_notice_only_creates_the_issue(entry_id, panel):
    """Without a notice, a request creates one fixable, persistent Repair only.

    Promised by ``async_request_removal`` ("create the confirmation without
    contacting or changing the panel"; the Repair is the only route).
    """
    hass = MagicMock()
    entry = MagicMock(entry_id=entry_id)
    with (
        patch.object(repairs_removal, "ir") as ir,
        patch.object(repairs_removal, "persistent_notification") as pn,
        patch.object(repairs_removal, "panel_display_name", return_value=panel),
    ):
        asyncio.run(async_request_removal(hass, entry, notify=False))
    ir.async_create_issue.assert_called_once()
    args, kwargs = ir.async_create_issue.call_args
    assert args[1:] == (DOMAIN, removal_issue_id(entry_id))
    assert kwargs["is_fixable"] is True
    assert kwargs["is_persistent"] is True
    assert kwargs["data"] == {"entry_id": entry_id}
    assert kwargs["translation_placeholders"]["panel"] == panel
    pn.async_create.assert_not_called()
    hass.config_entries.async_remove.assert_not_called()


@given(entry_id=ENTRY_IDS, panel=PANEL_NAMES)
def test_request_notice_names_the_panel_and_its_own_id(entry_id, panel):
    """The notice names the panel and carries the id the flow later dismisses.

    Promised by ``async_request_removal`` (a notification answers the press) and
    ``removal_notification_id`` (the notice that points at the Repair).
    """
    hass = MagicMock()
    hass.config.language = "en"
    entry = MagicMock(entry_id=entry_id)
    with (
        patch.object(repairs_removal, "ir"),
        patch.object(repairs_removal, "persistent_notification") as pn,
        patch.object(repairs_removal, "panel_display_name", return_value=panel),
        patch.object(
            repairs_removal, "async_get_translations", AsyncMock(return_value={})
        ),
    ):
        asyncio.run(async_request_removal(hass, entry))
    pn.async_create.assert_called_once()
    args, kwargs = pn.async_create.call_args
    assert kwargs["notification_id"] == removal_notification_id(entry_id)
    assert panel in args[1]
    assert panel in kwargs["title"]


def _run_flow_step(entry_id, step, entry):
    hass = MagicMock()
    hass.config_entries.async_get_entry.return_value = entry
    flow = RemoveFromPanelFlow(entry_id)
    flow.hass = hass
    flow.handler = DOMAIN
    flow.flow_id = "flow"
    bind_issue(flow, removal_issue_id(entry_id))
    with (
        patch.object(repairs_removal, "ir") as ir,
        patch.object(repairs_removal, "persistent_notification") as pn,
    ):
        result = asyncio.run(getattr(flow, step)())
    return hass, ir, pn, result


@pytest.mark.parametrize(
    ("step", "entry_present"),
    [("async_step_keep_app", True), ("async_step_confirm", False)],
)
@given(entry_id=ENTRY_IDS)
def test_ending_steps_withdraw_the_notice_and_change_nothing(
    step, entry_present, entry_id
):
    """Keeping the app, or confirming for a vanished entry, ends cleanly.

    Promised by ``async_step_keep_app`` ("the panel and its entry are left
    untouched") and by ``async_step_confirm`` for a missing entry: the notice is
    dismissed, the flow finishes with an empty entry and no removal happens.
    """
    entry = MagicMock(domain=DOMAIN) if entry_present else None
    hass, ir, pn, result = _run_flow_step(entry_id, step, entry)
    assert result["type"] == "create_entry"
    assert result["data"] == {}
    pn.async_dismiss.assert_called_once_with(hass, removal_notification_id(entry_id))
    hass.config_entries.async_remove.assert_not_called()
    if not entry_present:
        ir.async_delete_issue.assert_called_once_with(
            hass, DOMAIN, removal_issue_id(entry_id)
        )
