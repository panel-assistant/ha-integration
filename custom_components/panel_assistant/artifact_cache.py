"""Retire APKs left by the previous process before delivery services start."""

import hashlib
import logging
import os
import re
import tempfile
from contextlib import suppress
from pathlib import Path

from homeassistant.core import HomeAssistant

from .browser_delivery import DATA_BROWSER_DELIVERY
from .const import DOMAIN
from .install_artifacts import (
    ArtifactCustodyError,
    _reconcile_install_artifacts,
    _verify_private_directory,
)

_LOGGER = logging.getLogger(__name__)
_WEBVIEW = re.compile(r"[a-f0-9]{64}\.apk(?:\.part)?")
_UPDATE = re.compile(r"panel-assistant-update-[a-z0-9_]{8}\.apk")


def _clear_downloads(directory: Path, pattern: re.Pattern[str]) -> None:
    fd = _verify_private_directory(str(directory), create=False)
    if fd is None:
        return
    try:
        for name in os.listdir(fd):
            if pattern.fullmatch(name):
                os.unlink(name, dir_fd=fd)
    finally:
        os.close(fd)


def sweep_artifact_cache(hass: HomeAssistant) -> None:
    """Only the current install cache needs the executor's durable retained IDs.

    A resumed install re-downloads its APK. No durable job names an old path.
    """
    cache = Path(hass.config.path(".cache", DOMAIN))
    storage = Path(hass.config.path(".storage"))
    custody = [
        storage / f"{DOMAIN}.install_artifacts",
        storage / f"{DOMAIN}.browser_artifacts",
    ]
    # Adding the first panel sets the domain up after USB delivery has started,
    # so these files may be this run's. Delivery cleared older ones itself.
    if DATA_BROWSER_DELIVERY not in hass.data.get(DOMAIN, {}):
        custody.append(cache / "browser_artifacts")
    for directory in custody:
        try:
            _reconcile_install_artifacts(str(directory), frozenset())
            if directory.parent == storage:
                with suppress(FileNotFoundError):
                    directory.rmdir()
        except ArtifactCustodyError, OSError:
            _LOGGER.warning("Could not clear previous APKs in %s", directory)

    # Only the old WebView directory identifies its configuration. Never
    # glob a shared temporary directory for other instances' update files.
    config = hashlib.sha256(hass.config.config_dir.encode()).hexdigest()[:16]
    try:
        legacy = Path(tempfile.gettempdir()) / f"panel_assistant_webview-{config}"
        _clear_downloads(legacy, _WEBVIEW)
        with suppress(FileNotFoundError):
            legacy.rmdir()
    except ArtifactCustodyError, OSError:
        _LOGGER.warning("Could not clear previous temporary WebView files")
    for directory, pattern in (
        (cache / "webview", _WEBVIEW),
        (cache / "updates", _UPDATE),
    ):
        try:
            _clear_downloads(directory, pattern)
        except ArtifactCustodyError, OSError:
            _LOGGER.warning("Could not clear previous APKs in %s", directory)
