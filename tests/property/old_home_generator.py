"""Have a released Panel Assistant write the files of a home that is lived in.

Run by hand, on the oldest supported Home Assistant, from the repository root::

    git archive 1.0.12 custom_components | tar x -C released-src/1.0.12
    python -m tests.property.old_home_generator 1.0.12

The released code runs here, in a process of its own, against the played world
of ``played_panel.py``. Everything is done through the doors an owner uses. What
it wrote is kept in ``tests/fixtures/released_homes/<version>.json`` for
``test_upgrade_from_released.py``, with its ``origin``, the code that wrote it,
and what it had ``seen``: what Home Assistant showed the owner at the end.
"""

from __future__ import annotations

import base64
import importlib
import importlib.metadata
import json
import logging
import sys
import tempfile
from contextlib import ExitStack
from datetime import datetime
from ipaddress import ip_address
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.const import __version__ as core_version
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from zeroconf import DNSCache, Zeroconf
from zeroconf.asyncio import AsyncZeroconf

from .played_panel import (
    DOMAIN,
    ENTRIES,
    HOMES,
    KEY_PLACEHOLDER,
    App,
    Disk,
    PlayedHome,
    PlayedPanel,
    as_files,
    as_text,
    seen,
)

ROOT = Path(__file__).parents[2]
#: The app each release was used with, and the next one its owner was offered.
APPS = {
    "1.0.5": ("1.0.5", "1.0.11"),
    "1.0.10": ("1.0.10", "1.0.11"),
    "1.0.12": ("1.0.11", "1.1.0"),
    "1.1.0-rc1": ("1.1.0-rc1", "1.1.0"),
}
#: Core's own registries, which hold what the owner did to the panels.
REGISTRIES = (
    "core.area_registry",
    "core.config_entries",
    "core.device_registry",
    "core.entity_registry",
    "repairs.issue_registry",
)
#: Private keys. A new one is made when a home starts without them.
SECRETS = ("panel_assistant.adb_key", "panel_assistant.voice_stream")


def use_released(version: str) -> dict[str, Any]:
    """Put a released version first, and prove that it is the one that runs."""
    source = ROOT / "released-src" / version
    # Home Assistant reads every ``custom_components`` on the path, and the last
    # one wins, so today's must not be on it at all.
    sys.path[:] = [
        str(source),
        *(p for p in sys.path if not (Path(p or ".") / "custom_components").is_dir()),
    ]
    integration = importlib.import_module(f"custom_components.{DOMAIN}")
    loaded = Path(str(integration.__file__)).resolve()
    manifest = json.loads((loaded.parent / "manifest.json").read_text())
    if not loaded.is_relative_to(source.resolve()) or manifest["version"] != version:
        raise SystemExit(f"{loaded} ({manifest['version']}) is not release {version}")
    return {
        "panel_assistant": version,
        "ran_from": str(loaded.relative_to(ROOT)),
        "manifest_version": manifest["version"],
        "home_assistant": core_version,
        "libraries": {
            name: importlib.metadata.version(name)
            for name in ("adb-shell", "aiosendspin")
        },
        "note": (
            "The voice stream file, like every file with a private key, is left out."
            f" It was written with the library above; {version} itself asks for"
            f" {next(r for r in manifest['requirements'] if 'aiosendspin' in r)}."
        ),
    }


class Life:
    """The home's story, one owner's step after another."""

    def __init__(self, version: str, config_dir: Path) -> None:
        self.version = version
        self.config_dir = config_dir
        app, self.offered = (App.released(name) for name in APPS[version])
        self.world = world = PlayedHome(config_dir, app)
        world.releases.published = [app, self.offered]
        self.attic, self.porch, self.cellar = world.kept

    @property
    def hass(self) -> HomeAssistant:
        return self.world.hass

    def live(self) -> None:
        if self.version == "1.1.0-rc1":
            self.world.owner(f"{DOMAIN}/panel_updates/set", enabled=False)
        self.adds_the_panels()
        self.arranges_them()
        self.changes_options()
        self.imports_a_wake_word()
        if self.version == "1.1.0-rc1":
            self.uses_what_only_1_1_has()
        self.removes_and_ignores()
        self.meets_updates_that_fail()
        self.stops_during_an_update()

    # Panels.

    def add(self, panel: PlayedPanel) -> None:
        """Settings, Add integration, the panel's address, Connect."""
        flows = self.hass.config_entries.flow
        shown = self.world.home.run(
            flows.async_init(DOMAIN, context={"source": "user"})
        )
        for choice in (
            {"next_step_id": "add_panel"},
            {"address": panel.address},
            {"next_step_id": "connect_found"},
        ):
            assert shown["type"] in ("menu", "form"), shown
            shown = self.world.home.run(flows.async_configure(shown["flow_id"], choice))
        assert shown["type"] == "create_entry", shown
        panel.entry_id = shown["result"].entry_id

    def adds_the_panels(self) -> None:
        # The Cellar panel came with an app that had no media player yet, so its
        # volume is a number; the app it runs now shows a media player as well.
        assert self.cellar.hardware is not None
        with_media, self.cellar.hardware = (
            self.cellar.hardware,
            self.cellar.hardware - {"media"},
        )
        self.world.pass_time(60)
        for panel in (self.attic, self.porch, self.cellar, self.world.shed):
            self.add(panel)
            self.world.pass_time(60)
            assert panel.connected, (panel.name, panel.refusals)
        self.cellar.hardware = with_media
        self.world.home.run(self._reconnects(self.cellar))
        self.world.pass_time(60)

    async def _reconnects(self, panel: PlayedPanel) -> None:
        panel.disconnect()
        panel.connect()

    def arranges_them(self) -> None:
        areas = ar.async_get(self.hass)
        devices = dr.async_get(self.hass)
        entities = er.async_get(self.hass)

        async def arrange() -> None:
            for panel, area, name in (
                (self.attic, "Top floor", "Reading corner"),
                (self.porch, "Porch", None),
                (self.cellar, "Cellar", None),
            ):
                assert panel.entry_id is not None
                (device,) = dr.async_entries_for_config_entry(devices, panel.entry_id)
                devices.async_update_device(
                    device.id,
                    area_id=areas.async_get_or_create(area).id,
                    name_by_user=name,
                )

            def entity(panel: PlayedPanel, platform: str, suffix: str) -> str:
                found = entities.async_get_entity_id(
                    platform, DOMAIN, f"{panel.did}_{suffix}"
                )
                assert found is not None, (panel.name, suffix)
                return found

            entities.async_update_entity(
                entity(self.attic, "sensor", "illuminance"),
                name="Daylight",
                area_id=areas.async_get_or_create("Stairs").id,
            )
            entities.async_update_entity(
                entity(self.attic, "switch", "relay1"),
                disabled_by=er.RegistryEntryDisabler.USER,
            )
            entities.async_update_entity(
                entity(self.porch, "switch", "relay1"),
                new_entity_id="switch.porch_lantern",
            )

        self.world.home.run(arrange())
        self.world.pass_time(60)

    def options(self, panel: PlayedPanel, step: str, **choice: Any) -> None:
        """The panel's Configure dialog: one menu choice and its form."""
        flows = self.hass.config_entries.options

        async def fill_in() -> Any:
            shown = await flows.async_init(panel.entry_id)
            shown = await flows.async_configure(
                shown["flow_id"], {"next_step_id": step}
            )
            return await flows.async_configure(shown["flow_id"], choice)

        done = self.world.home.run(fill_in())
        assert done["type"] == "create_entry", done

    def changes_options(self) -> None:
        logs = {
            "destination": "udp",
            "host": "192.0.2.50",
            "port": 1514,
            "app_level": 4,
            "system_level": 6,
        }
        if self.version == "1.1.0-rc1":
            self.world.owner(f"{DOMAIN}/fleet_log_policy/set", **logs)
            self.options(self.attic, "voice", duck_players=False)
        else:
            self.options(self.attic, "panel_logs", **logs)
        if self.version in ("1.0.5", "1.0.10"):
            self.options(self.cellar, "updates", prerelease_panel_builds=True)
        self.world.pass_time(10)

    def imports_a_wake_word(self) -> None:
        manifest = {
            "type": "micro",
            "wake_word": "Hey Lighthouse",
            "author": "Owner",
            "model": "hey_lighthouse.tflite",
            "version": 2,
            "trained_languages": ["en"],
            "micro": {
                "probability_cutoff": 0.9,
                "sliding_window_size": 5,
                "feature_step_size": 10,
                "tensor_arena_size": 30000,
                "minimum_esphome_version": "2024.7.0",
            },
        }
        model = base64.b64encode(b"a wake word model that only a test reads").decode()
        frame = self.world.owner(
            f"{DOMAIN}/ui",
            entry_id=self.attic.entry_id,
            request={
                "kind": "manage",
                "command_id": "import-1",
                "op": "voice.wake_words.set",
                "args": {
                    "name": "hey_lighthouse",
                    "manifest": json.dumps(manifest),
                    "model": model,
                },
            },
        )
        assert frame["outcome"] == "applied", frame
        self.world.pass_time(10)

    def uses_what_only_1_1_has(self) -> None:
        ask = self.world.owner
        ask(f"{DOMAIN}/gestures/set", trigger="two_double_tap", action="back")
        ask(f"{DOMAIN}/known_panel_search/set", enabled=False)
        stock = ROOT / "released-src" / self.version / "custom_components" / DOMAIN
        profile = (stock / "device_profiles" / "generic.yaml").read_text()
        for old, new in (
            ("id: generic\n", "id: my-hallway-tablet\n"),
            ("display_name: Unknown panel\n", "display_name: My tablet\n"),
        ):
            assert old in profile
            profile = profile.replace(old, new, 1)
        saved = ask(
            f"{DOMAIN}/profiles", action="save", yaml=profile, expected_generation=0
        )
        ask(
            f"{DOMAIN}/profiles",
            action="assign",
            scope="panel",
            target=self.cellar.entry_id,
            key=saved["profile"]["key"],
            expected_generation=saved["generation"],
        )
        for panel in (self.attic, self.porch):
            ask(f"{DOMAIN}/panel_backups/back_up", entry_id=panel.entry_id)
        self.world.pass_time(60)

    def removes_and_ignores(self) -> None:
        self.world.shed.powered = False
        self.world.home.run(self._goes_dark(self.world.shed))
        self.world.home.run(
            self.hass.config_entries.async_remove(self.world.shed.entry_id)
        )
        address = ip_address(self.world.loft.address)
        found = ZeroconfServiceInfo(
            ip_address=address,
            ip_addresses=[address],
            port=8888,
            hostname="loft.local.",
            type="_ha-paneld._tcp.local.",
            name="Loft._ha-paneld._tcp.local.",
            properties={"did": self.world.loft.did, "name": "Loft"},
        )
        flows = self.hass.config_entries.flow
        card = self.world.home.run(
            flows.async_init(DOMAIN, context={"source": "zeroconf"}, data=found)
        )
        assert card["type"] == "form", card
        # What the Ignore button of a discovered card sends.
        ignored = self.world.home.run(
            flows.async_init(
                DOMAIN,
                context={"source": "ignore"},
                data={"unique_id": self.world.loft.did, "title": "Loft"},
            )
        )
        assert ignored["type"] == "create_entry", ignored
        self.world.pass_time(10)

    async def _goes_dark(self, panel: PlayedPanel) -> None:
        panel.disconnect()

    # Updates.

    def installs(self, panel: PlayedPanel) -> str:
        """Press Install on the panel's update, and be told why it failed."""
        entity_id = self.world.offered(panel)
        assert entity_id is not None, panel.name
        try:
            self.world.service("update", "install", entity_id=entity_id)
        except HomeAssistantError as err:
            return str(err)
        raise AssertionError(f"{panel.name} was updated")

    def meets_updates_that_fail(self) -> None:
        before = set(seen(self.hass)["repairs"])
        # The Attic panel cannot make its backup, so nothing is installed on it.
        self.attic.backs_up = False
        print("Attic:", self.installs(self.attic))
        self.attic.backs_up = True
        attic = set(seen(self.hass)["repairs"]) - before
        assert len(attic) == 1, attic
        # The Porch panel makes one, and then the app cannot be downloaded.
        # Its owner tries again and again, and hides the Repair in the end.
        self.world.releases.downloads = False
        for _ in range(6):
            print("Porch:", self.installs(self.porch))
            self.world.pass_time(3600)
        self.world.releases.downloads = True
        (porch,) = set(seen(self.hass)["repairs"]) - before - attic

        async def ignore() -> None:
            ir.async_ignore_issue(self.hass, DOMAIN, porch, True)

        self.world.home.run(ignore())
        self.world.pass_time(60)

    def stops_during_an_update(self) -> None:
        """Home Assistant is restarted while the Cellar panel's app is downloaded."""
        self.world.releases.download_hangs = True
        hass, entity_id = self.hass, self.world.offered(self.cellar)

        async def press() -> None:
            hass.async_create_background_task(
                hass.services.async_call(
                    "update", "install", {"entity_id": entity_id}, blocking=True
                ),
                "the owner presses Install",
            )

        self.world.home.run(press())
        self.world.pass_time(20)
        self.world.stop()
        self.world.releases.download_hangs = False
        self.world.start()
        self.world.pass_time(600)


def outside_world(stack: ExitStack[Any], life: Life) -> None:
    """Replace what no test may reach: other machines, and the real clock."""
    adapters = [
        {
            "auto": True,
            "default": True,
            "enabled": True,
            "index": 0,
            "ipv4": [{"address": "192.0.2.2", "network_prefix": 24}],
            "ipv6": [],
            "name": "eth0",
        }
    ]
    network = "homeassistant.components.network"
    clock, public_key = life.world.home.clock, life.world.releases.public_key

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:  # type: ignore[override]
            return datetime.fromtimestamp(clock.timestamp(), tz)

    release = importlib.import_module(f"custom_components.{DOMAIN}.release")
    dated = [
        module
        for name in (
            "device_setup",
            "install_receipt",
            "panel_backup",
            "repairs_failure",
        )
        if hasattr(
            module := importlib.import_module(f"custom_components.{DOMAIN}.{name}"),
            "datetime",
        )
    ]
    zeroconf = "homeassistant.components.zeroconf"
    browsers = [f"{zeroconf}.discovery.AsyncServiceBrowser"]
    if life.version == "1.1.0-rc1":
        browsers.append(
            f"custom_components.{DOMAIN}.profile_discovery_runtime.AsyncServiceBrowser"
        )
    # Core's test plugin does the same for a test; nothing here is multicast.
    announced = MagicMock(spec=AsyncZeroconf, ha_async_close=AsyncMock())
    announced.zeroconf = MagicMock(spec=Zeroconf, cache=DNSCache(), done=False)
    announced.zeroconf.async_wait_for_start = AsyncMock()
    for target in (
        *(
            patch(name, return_value=MagicMock(async_cancel=AsyncMock()))
            for name in browsers
        ),
        patch(f"{zeroconf}.HaZeroconf"),
        patch(f"{zeroconf}.HaAsyncZeroconf", return_value=announced),
        patch(f"{network}.async_get_loaded_adapters", return_value=adapters),
        patch(f"{network}.util.async_get_source_ip", return_value="192.0.2.2"),
        patch(
            "homeassistant.helpers.aiohttp_client._async_make_resolver",
            return_value=MagicMock(close=AsyncMock()),
        ),
        # The releases here are signed with a key of this run.
        patch.object(release, "_RELEASE_PUBLIC_KEY_PEM", public_key),
        # What it dates by the machine's clock follows the home's own.
        *(patch.object(module, "datetime", Clock) for module in dated),
    ):
        stack.enter_context(target)


def keep(life: Life, name: str, origin: dict[str, Any]) -> None:
    """Stop, and keep what the integration and Core's registries saved."""
    shown = seen(life.hass)
    life.world.stop()
    disk: Disk = {}
    left_out = []
    for path in sorted(life.config_dir.rglob("*")):
        file = str(path.relative_to(life.config_dir))
        if not path.is_file():
            continue
        if path.name in SECRETS or not (
            file.startswith((f"{DOMAIN}/", f".storage/{DOMAIN}"))
            or path.name in REGISTRIES
        ):
            left_out.append(file)
        else:
            disk[file] = path.read_bytes()
    files = as_text(disk)
    again = as_files(files)
    # Core's own files come back with the same content, all others byte for byte.
    assert as_text(again) == files
    assert all(again[file] == disk[file] for file in disk if "json" not in files[file])
    for entry in files[ENTRIES]["json"]["data"]["entries"]:
        if (fallback := entry["data"].get("rest_api_fallback")) is not None:
            fallback["private_key"] = KEY_PLACEHOLDER
    kept = {
        "origin": {
            **origin,
            "app": life.world.attic.app.version,
            "offered": life.offered.version,
            "lived_seconds": life.world.home.clock.now,
            "left_out": left_out,
        },
        "seen": shown,
        "files": files,
    }
    text = json.dumps(kept, indent=1, sort_keys=True, default=str)
    # Tracebacks in stored Repairs name this checkout; an owner's name these.
    source = f"{ROOT}/released-src/{origin['panel_assistant']}"
    for here, there in (
        (source, "/config"),
        (str(ROOT), ""),
        (sys.prefix, "/usr/local"),
    ):
        text = text.replace(f"{here}/", f"{there}/")
    (HOMES / f"{name}.json").write_text(f"{text}\n")


def main(version: str) -> None:
    logging.basicConfig(level=logging.WARNING, force=True)
    origin = use_released(version)
    with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
        life = Life(version, Path(directory))
        outside_world(stack, life)
        with life.world:
            life.live()
            keep(life, version, origin)
            if life.offered.version == "1.1.0" and version.startswith("1.0."):
                # Another owner updates the panels first, and Panel Assistant later.
                life.world.start()
                life.world.pass_time(600)
                life.world.update_panels(life.offered)
                life.world.pass_time(600)
                keep(life, f"{version}-then-app-1.1.0", origin)
            print("nobody played:", sorted(set(life.world.unknown)))
            for panel in life.world.panels:
                print(panel.name, sorted(set(panel.asked)), sorted(set(panel.refusals)))


if __name__ == "__main__":
    main(sys.argv[1])
