"""Properties of the root-loss Repair helpers in ``repairs_root``.

Covers the per-panel issue id and the reconcile rule that only an explicit
observation raises or clears the warning. The issue registry and the display
name lookup are replaced with plain recorders; no Home Assistant instance runs.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import repairs_root
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.repairs_root import (
    ISSUE_PANEL_ROOT_LOST,
    async_reconcile_root_issue,
    root_issue_id,
)

from ..patch_bindings import patch_everywhere

_ids = st.text(min_size=1, max_size=40)
_tristate = st.sampled_from([True, False, None])


def _reconcile(entry_id: str, observed: bool | None) -> MagicMock:
    registry = MagicMock()
    entry = SimpleNamespace(entry_id=entry_id)
    status = SimpleNamespace(root_lost_since_boot=observed)
    with (
        patch.object(repairs_root, "ir", registry),
        patch_everywhere(
            "custom_components.panel_assistant.panel_names.panel_display_name"
        ) as name,
    ):
        name.return_value = "Panel"
        async_reconcile_root_issue(MagicMock(), entry, status)
    return registry


@given(prefix=_ids, a=_ids, b=_ids)
def test_issue_id_is_per_panel(prefix: str, a: str, b: str) -> None:
    """One root-loss warning per panel: ids are prefixed and distinct per entry.

    Promised by ``root_issue_id`` ("Keep one root-loss warning per panel").
    """
    a, b = prefix + a, prefix + b  # entry ids sharing a long prefix
    assert root_issue_id(a).startswith(ISSUE_PANEL_ROOT_LOST)
    assert (root_issue_id(a) == root_issue_id(b)) == (a == b)


@given(entry_id=_ids, observed=_tristate)
def test_only_explicit_observation_changes_the_issue(
    entry_id: str, observed: bool | None
) -> None:
    """True raises, False clears, unknown touches nothing, always the same id.

    Promised by ``async_reconcile_root_issue`` ("Only an explicit observation
    raises or clears the warning").
    """
    registry = _reconcile(entry_id, observed)
    expected = root_issue_id(entry_id)
    if observed is True:
        registry.async_delete_issue.assert_not_called()
        args = registry.async_create_issue.call_args
        assert args.args[1:3] == (DOMAIN, expected)
    elif observed is False:
        registry.async_create_issue.assert_not_called()
        registry.async_delete_issue.assert_called_once()
        assert registry.async_delete_issue.call_args.args[1:] == (DOMAIN, expected)
    else:
        assert registry.mock_calls == []


@given(entry_id=_ids)
def test_raised_issue_carries_the_entry_for_the_repair_flow(entry_id: str) -> None:
    """A raised issue is fixable and names its entry in the issue data.

    The Repair flow factory in ``repairs`` reads ``data["entry_id"]`` and
    compares the issue id with ``root_issue_id`` of it.
    """
    registry = _reconcile(entry_id, True)
    kwargs = registry.async_create_issue.call_args.kwargs
    assert kwargs["is_fixable"] is True
    assert kwargs["data"] == {"entry_id": entry_id}
    assert (
        root_issue_id(kwargs["data"]["entry_id"])
        == registry.async_create_issue.call_args.args[2]
    )
    assert kwargs["translation_key"] == ISSUE_PANEL_ROOT_LOST
