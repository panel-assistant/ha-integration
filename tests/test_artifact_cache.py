"""Startup retires only identifiable transient APKs."""

import hashlib
import tempfile
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant.const import DOMAIN


async def test_startup_retires_previous_run_apks(
    hass: HomeAssistant, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    config = hashlib.sha256(hass.config.config_dir.encode()).hexdigest()[:16]
    root = Path(hass.config.config_dir)
    cache = root / ".cache" / DOMAIN
    old = root / ".storage"
    stale = [
        old / f"{DOMAIN}.browser_artifacts" / ("a" * 32 + ".apk.part"),
        old / f"{DOMAIN}.install_artifacts" / ("b" * 32 + ".apk"),
        tmp_path / f"panel_assistant_webview-{config}" / ("e" * 64 + ".apk"),
        cache / "updates" / "panel-assistant-update-r4n_d0m1.apk",
        cache / "webview" / ("c" * 64 + ".apk.part"),
        cache / "browser_artifacts" / ("d" * 32 + ".apk"),
    ]
    unrelated = [
        tmp_path / "panel-assistant-update-r4n_d0m1.apk",
        cache / "updates" / "owner.apk",
        cache / "webview" / "owner.apk.part",
        old / f"{DOMAIN}.wake_word_models" / "owner.bin",
    ]

    def seed() -> None:
        for path in stale + unrelated:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.write_bytes(b"data")
            path.chmod(0o600)

    await hass.async_add_executor_job(seed)
    assert await async_setup_component(hass, DOMAIN, {})

    def check() -> None:
        assert all(path.read_bytes() == b"data" for path in unrelated)
        assert not [path for path in stale if path.exists()]
        assert not any(path.parent.exists() for path in stale[:3])

    await hass.async_add_executor_job(check)


async def test_startup_skips_linked_cache_parent(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    cache = Path(hass.config.path(".cache"))
    outside = tmp_path / "outside"
    victim = outside / "webview" / ("d" * 64 + ".apk.part")

    def seed() -> None:
        victim.parent.mkdir(mode=0o700, parents=True)
        victim.write_bytes(b"preserve")
        cache.mkdir(exist_ok=True)
        (cache / DOMAIN).symlink_to(outside, target_is_directory=True)

    await hass.async_add_executor_job(seed)
    assert await async_setup_component(hass, DOMAIN, {})
    assert await hass.async_add_executor_job(victim.read_bytes) == b"preserve"
