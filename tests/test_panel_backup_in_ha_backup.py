"""A real Home Assistant backup carries every panel's backups and runs the hooks."""

from __future__ import annotations

import tarfile
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant import backup as backup_platform
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.panel_backup import TRIGGER_SCHEDULED
from custom_components.panel_assistant.runtime import async_get_panel_backups

from .test_panel_backup_store import _archive


def _members(path: Path) -> list[str]:
    """Every file name inside Home Assistant's part of a local backup."""
    with tarfile.open(path) as outer:
        name = next(n for n in outer.getnames() if n.endswith("homeassistant.tar.gz"))
        inner = outer.extractfile(name)
        assert inner is not None
        with tarfile.open(fileobj=BytesIO(inner.read()), mode="r:gz") as config:
            return config.getnames()


async def test_a_home_assistant_backup_holds_the_panel_backup_store(
    hass: HomeAssistant,
) -> None:
    assert await async_setup_component(hass, DOMAIN, {})
    assert await async_setup_component(hass, "backup", {})
    await hass.async_block_till_done()
    store = async_get_panel_backups(hass)
    assert store is not None
    await store.async_add("panel", _archive("1"), trigger=TRIGGER_SCHEDULED)

    from homeassistant.components.backup import async_get_manager

    manager = async_get_manager(hass)
    with (
        patch.object(
            backup_platform, "async_pre_backup", wraps=backup_platform.async_pre_backup
        ) as pre,
        patch.object(
            backup_platform,
            "async_post_backup",
            wraps=backup_platform.async_post_backup,
        ) as post,
    ):
        await manager.async_create_backup(
            agent_ids=["backup.local"],
            include_addons=None,
            include_all_addons=False,
            include_database=False,
            include_folders=None,
            include_homeassistant=True,
            name="panel backups",
            password=None,
        )
        await hass.async_block_till_done()

    archives = await hass.async_add_executor_job(
        lambda: list(Path(hass.config.path("backups")).glob("*.tar"))
    )
    assert len(archives) == 1
    names = await hass.async_add_executor_job(_members, archives[0])
    objects = [
        n
        for n in names
        if "/panel_assistant/backups/objects/" in n and len(Path(n).name) == 64
    ]
    assert len(objects) == 5
    # The index is a Store under .storage, which the test harness keeps in memory;
    # Core's exclude list (EXCLUDE_FROM_BACKUP) does not name .storage.
    assert pre.await_count == 1
    assert post.await_count == 1
    assert store.log("panel")[0]["event"] == "home_assistant_backup"
