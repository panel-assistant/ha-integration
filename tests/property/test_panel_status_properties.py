"""Property tests for ``panel_assistant.panel_status.panel_status``.

Covers the status word's precedence (a restart announcement first, a foreign
Home Assistant advisory only while no session is held, then certificate, URL
and sign-in failures), the issue it looks up, and the connected/online answer.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.foreign_ha import foreign_ha_issue_id
from custom_components.panel_assistant.panel_status import panel_status

reasons = st.text(min_size=1, max_size=20)
entry_ids = st.text(alphabet="abcdef0123456789", min_size=1, max_size=32)
flags = st.fixed_dictionaries(
    {
        "connected": st.booleans(),
        "certificate_untrusted": st.booleans(),
        "unreached_ha_url": st.sampled_from([None, "http://192.168.1.2:8123"]),
        "not_signed_in": st.booleans(),
        "reachable": st.sampled_from([None, True, False]),
    }
)


def run(notice, state, entry_id, issue_present):
    """Call panel_status against a plain coordinator and a stubbed registry."""
    coordinator = SimpleNamespace(restart_notice=notice, **state)
    registry = MagicMock()
    registry.async_get_issue.return_value = object() if issue_present else None
    with patch(
        "custom_components.panel_assistant.panel_status.ir.async_get",
        return_value=registry,
    ):
        return panel_status(MagicMock(), coordinator, entry_id), registry


@given(reasons, flags, entry_ids, st.booleans())
def test_restart_notice_wins_over_every_failure(reason, state, entry_id, issue):
    """A restart announcement always yields restarting_<reason> (panel_status)."""
    result, _ = run(SimpleNamespace(reason=reason), state, entry_id, issue)
    assert result == f"restarting_{reason}"


@given(flags, entry_ids)
def test_foreign_ha_issue_never_reported_while_connected(state, entry_id):
    """A held session never yields the foreign-Home-Assistant word (panel_status)."""
    state = {**state, "connected": True}
    result, _ = run(None, state, entry_id, True)
    assert result != "another_home_assistant"


@given(flags, entry_ids)
def test_foreign_ha_issue_wins_when_disconnected_and_raised(state, entry_id):
    """A raised advisory for this entry, with no session, outranks later failures."""
    state = {**state, "connected": False}
    result, registry = run(None, state, entry_id, True)
    assert result == "another_home_assistant"
    registry.async_get_issue.assert_called_once_with(
        DOMAIN, foreign_ha_issue_id(entry_id)
    )


@given(flags, entry_ids)
def test_failures_rank_certificate_then_url_then_sign_in(state, entry_id):
    """With no notice or advisory, failures rank certificate, URL, sign-in."""
    result, _ = run(None, state, entry_id, False)
    if state["certificate_untrusted"]:
        assert result == "certificate_untrusted"
    elif state["unreached_ha_url"] is not None:
        assert result == "cannot_reach_home_assistant"
    elif state["not_signed_in"]:
        assert result == "not_signed_in"
    else:
        assert result == ("connected" if state["reachable"] is False else "online")
