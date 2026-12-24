"""A panel's last check stays on its Backups card while Home Assistant backs up."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.backup import async_get_manager
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.panel_backup import TRIGGER_MANUAL
from custom_components.panel_assistant.panel_backup_sweep import (
    async_sweep_panel_backups,
)

from .test_panel_backup_store import _archive, _store

_HARNESS = (
    Path(__file__).parents[1]
    / "custom_components/panel_assistant/frontend/tests/fixtures/sidebar-harness.mjs"
)


def _card_text(reply: dict[str, Any], entry_id: str) -> list[str]:
    """The lines the real sidebar shows on one panel's card for a real reply."""
    script = f"""
import {{ fakeHass, mount, row, tick }} from {json.dumps(_HARNESS.as_uri())};
const id = {json.dumps(entry_id)};
const hass = fakeHass({{ panels: [row(id, 'reachable', 'Panel A')] }});
hass.handlers['panel_assistant/panel_backups'] = () => ({json.dumps(reply)});
const {{ $ }} = await mount(hass, false, '/all/backups');
await tick();
const walk = e => [e, ...(e.children ?? []).flatMap(walk)];
const card = $('#pb-panels').children.find(c => c.getAttribute('data-entry') === id);
console.log(JSON.stringify(walk(card).map(e => e.textContent).filter(Boolean)));
process.exit(0);
"""
    done = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    lines: list[str] = json.loads(done.stdout.splitlines()[-1])
    return lines


@pytest.mark.parametrize("days", [19, 20])
async def test_the_card_keeps_the_last_check_while_home_assistant_backs_up_daily(
    hass: HomeAssistant,
    hass_ws_client: Any,
    freezer: FrozenDateTimeFactory,
    request: pytest.FixtureRequest,
    days: int,
) -> None:
    """A panel backed up by hand, which the daily sweep must skip.

    It has no session that can back up without approval (an older app, or a
    panel that is off), so only Home Assistant's own backups follow.
    """
    assert await async_setup_component(hass, DOMAIN, {})
    assert await async_setup_component(hass, "backup", {})
    await hass.async_block_till_done()
    entry = MockConfigEntry(
        domain=DOMAIN, title="Panel A", state=ConfigEntryState.LOADED
    )
    entry.add_to_hass(hass)
    request.addfinalizer(
        lambda: entry._async_set_state(hass, ConfigEntryState.NOT_LOADED, None)
    )
    entry.runtime_data = SimpleNamespace(
        coordinator=SimpleNamespace(data=None),
        client=SimpleNamespace(
            async_backup_panel=AsyncMock(return_value=_archive("1"))
        ),
    )
    client = await hass_ws_client(hass)
    freezer.move_to(datetime(2026, 11, 18, 12, 0, tzinfo=UTC))
    await client.send_json_auto_id(
        {"type": "panel_assistant/panel_backups/back_up", "entry_id": entry.entry_id}
    )
    taken = await client.receive_json()
    assert taken["success"], taken

    for _ in range(days):
        freezer.tick(timedelta(days=1))
        await async_sweep_panel_backups(hass)
        await async_get_manager(hass).async_create_backup(
            agent_ids=["backup.local"],
            include_addons=None,
            include_all_addons=False,
            include_database=False,
            include_folders=None,
            include_homeassistant=True,
            name="daily",
            password=None,
        )
        await hass.async_block_till_done()

    await client.send_json_auto_id({"type": "panel_assistant/panel_backups"})
    reply = await client.receive_json()
    assert reply["success"], reply
    (panel,) = reply["result"]["panels"]
    assert [s["id"] for s in panel["snapshots"]] == [taken["result"]["snapshot_id"]]

    card = await hass.async_add_executor_job(
        _card_text, reply["result"], entry.entry_id
    )
    assert any(line.startswith("Last backup Nov 18") for line in card), card
    assert "Not checked yet" not in card, card
    assert any(line.startswith("Last check Nov 18") for line in card), card


async def test_a_log_already_full_of_home_assistant_backups_recovers(
    hass: HomeAssistant,
) -> None:
    """The next Home Assistant backup brings a buried check back to the front."""
    store = await _store(hass)
    await store.async_add("panel", _archive("1"), trigger=TRIGGER_MANUAL)
    for _ in range(20):
        await store.async_note("panel", "home_assistant_backup")

    await store.async_note_all("home_assistant_backup")

    assert [row["event"] for row in store.log("panel")] == [
        "home_assistant_backup",
        "stored",
    ]
