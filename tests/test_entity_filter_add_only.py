"""An add-only dashboard keeps entities the ordinary rules would drop."""

from datetime import timedelta
from typing import Any

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.panel_assistant import entity_filter_delivery_plan as planner
from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.entity_filter_admin import (
    async_setup_filter_admin,
)
from tests.test_entity_filter_documents import _config, _save
from tests.test_entity_filter_observations import core as core
from tests.test_entity_filter_observations import hass_storage as hass_storage
from tests.test_entity_filter_report_days import _seed, _send_report
from tests.test_entity_filter_transport import Native, _send
from tests.test_entity_filter_transport import native as native
from tests.test_transport import entry as entry

_GONE = "sensor.taken_off"
_STAYS = "sensor.still_shown"
_UNREAD = "sensor.unread_for_a_month"


async def _document(native: Native) -> dict[str, Any]:
    return await native.core.service.async_get_document("lovelace")


async def _show(native: Native, *entities: str) -> dict[str, Any]:
    """Save the dashboard with these entities, as its editor does."""
    await _save(native.core.hass, _config(*entities))
    await native.core.service.async_refresh()
    return await _document(native)


async def _edit(native: Native, command: str, **values: Any) -> dict[str, Any]:
    doc = await _document(native)
    return await _send(
        native.core.admin,
        {
            "type": f"panel_assistant/entity_filter/document/{command}",
            "dashboard": "lovelace",
            "incarnation": doc["incarnation"],
            "edit_revision": doc["edit_revision"],
            **values,
        },
    )


async def _get(native: Native) -> dict[str, Any]:
    response = await _send(
        native.core.admin,
        {"type": "panel_assistant/entity_filter/document/get", "dashboard": "lovelace"},
    )
    return response["result"]


async def _served(native: Native) -> tuple[str, ...]:
    plan = await planner.async_plan_panel_filter(
        native.core.hass, native.session.entry_id
    )
    return plan.entity_ids


@pytest.fixture
async def shown(native: Native, hass_read_only_user: Any) -> Native:
    """A panel shows a dashboard that names both entities."""
    hass = native.core.hass
    for entity_id in (_GONE, _STAYS):
        hass.states.async_set(entity_id, "1")
    await async_setup_filter_admin(hass)
    await native.core.service.async_set_panel_scope(
        native.session.entry_id, "lovelace", hass_read_only_user.id
    )
    assert (await _show(native, _GONE, _STAYS))["static"] == [_STAYS, _GONE]
    return native


@pytest.mark.parametrize("add_only", [True, False], ids=["on", "off"])
async def test_an_entity_taken_off_the_dashboard_stays_only_while_add_only_is_on(
    shown: Native, add_only: bool
) -> None:
    assert (await _get(shown))["document"]["add_only"] is False
    response = await _edit(shown, "set_add_only", add_only=add_only)
    assert response["success"], response
    assert response["result"]["changed"] is add_only
    assert (await _get(shown))["document"]["add_only"] is add_only

    after = await _show(shown, _STAYS)

    assert after["static"] == [_STAYS]
    assert (_GONE in after["effective"]) is add_only
    assert (_GONE in await _served(shown)) is add_only
    # The choice and what it kept are saved.
    await shown.core.reload()
    assert (_GONE in (await _document(shown))["effective"]) is add_only


async def test_reset_and_exclusion_still_remove_what_was_kept(shown: Native) -> None:
    await _edit(shown, "set_add_only", add_only=True)
    await _show(shown, _STAYS)
    excluded = await _edit(shown, "set_mode", entity_id=_GONE, mode="excluded")
    assert excluded["success"], excluded
    assert _GONE not in await _served(shown)
    await _edit(shown, "set_mode", entity_id=_GONE, mode="automatic")
    assert _GONE in await _served(shown)

    snapshot = (await _get(shown))["clear_observed_confirmation"]["snapshot"]
    cleared = await _edit(shown, "clear_observed", observed_snapshot=snapshot)

    assert cleared["success"], cleared
    after = await _document(shown)
    assert after["effective"] == [_STAYS]
    # The switch is a choice, not something learned.
    assert (await _get(shown))["document"]["add_only"] is True


async def test_a_pin_taken_off_the_dashboard_stays_after_it_is_unpinned(
    shown: Native,
) -> None:
    await _edit(shown, "set_add_only", add_only=True)
    await _edit(shown, "set_mode", entity_id=_GONE, mode="pinned")
    await _show(shown, _STAYS)
    await _edit(shown, "set_mode", entity_id=_GONE, mode="automatic")

    assert _GONE in await _served(shown)


async def test_nothing_ages_until_add_only_is_turned_off(shown: Native) -> None:
    yesterday = documents.dt_util.utcnow().date() - timedelta(days=1)
    shown.core.hass.states.async_set(_UNREAD, "1")
    await _edit(shown, "set_add_only", add_only=True)
    await _seed(
        shown,
        report_day=60,
        report_date=yesterday.isoformat(),
        observed={_UNREAD: {"last_day": 1, "reported": True}},
    )
    kept = await _send_report(shown, [_STAYS])
    assert kept["report_day"] == 61
    assert _UNREAD in kept["effective"]

    await _edit(shown, "set_add_only", add_only=False)
    after = await _send_report(shown, [_STAYS])

    assert _UNREAD not in after["effective"]


async def test_a_renamed_entity_does_not_leave_its_old_name_behind(
    shown: Native,
) -> None:
    registry = er.async_get(shown.core.hass)
    old = registry.async_get_or_create(
        "sensor", "test", "renamed", suggested_object_id="before"
    ).entity_id
    await _edit(shown, "set_add_only", add_only=True)
    assert old in (await _show(shown, old, _STAYS))["static"]

    registry.async_update_entity(old, new_entity_id="sensor.after")
    await shown.core.hass.async_block_till_done()
    after = await _show(shown, "sensor.after", _STAYS)

    assert after["effective"] == ["sensor.after", _STAYS, _GONE]


async def test_a_full_list_follows_the_dashboard_instead_of_failing(
    shown: Native, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _edit(shown, "set_add_only", add_only=True)
    monkeypatch.setattr(documents, "MAX_ENTITY_IDS", 1)

    after = await _show(shown, _STAYS)

    assert after["analysis_available"]
    assert after["effective"] == [_STAYS]


async def test_a_change_made_on_an_older_page_is_refused(shown: Native) -> None:
    before = await _document(shown)
    response = await _edit(
        shown, "set_add_only", add_only=True, edit_revision=before["edit_revision"] + 1
    )

    assert response["error"]["code"] == "conflict"
    assert await _document(shown) == before


async def test_a_stored_switch_of_another_shape_is_an_invalid_document() -> None:
    doc = documents._new("lovelace", {"identity": "x", "title": None})
    assert documents._valid({**doc, "add_only": True}, "lovelace")
    assert not documents._valid({**doc, "add_only": "yes"}, "lovelace")
