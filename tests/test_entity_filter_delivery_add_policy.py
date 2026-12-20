"""Initial compare-and-apply policy survives the real native command envelope."""

import asyncio

import pytest

from tests.test_entity_filter_delivery import Native, _large_ids, _quiet
from tests.test_entity_filter_delivery import entry as entry
from tests.test_entity_filter_delivery import native as native


@pytest.mark.parametrize("large", [False, True])
async def test_policy_is_sent_on_inline_and_blob_and_changes_repeat_identity(
    native: Native, large: bool
) -> None:
    ids = _large_ids() if large else ["light.one"]
    for policy in ((True, False), (False, True), None):
        task = asyncio.create_task(
            native.delivery.async_apply(
                ids, current=lambda: True, legacy_add_policy=policy
            )
        )
        event = await native.panel.manage()
        args = event["args"]
        assert event["op"] == "entity_filter.apply"
        assert ("blob" in args, "entity_ids" in args) == (large, not large)
        if policy is None:
            assert "legacy_add_policy" not in args
        else:
            assert args["legacy_add_policy"] == {
                "auto_static": policy[0],
                "auto_runtime": policy[1],
            }
        await native.panel.answer(event, "applied", result={"pending": False})
        assert (await task).status == "applied"
    again = await native.delivery.async_apply(ids, current=lambda: True)
    assert again.status == "already_sent"
    await _quiet(native.panel)
