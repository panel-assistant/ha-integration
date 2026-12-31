"""The app's generated profile schema, and the supplied profiles held to it.

``profile_schema.json`` is generated in the app repository. Its ``sha256`` covers
the file with that value left empty, so a hand edit here fails on its own; with
``PANEL_ASSISTANT_APP_REPO`` set, the copy is also compared with the app's.
"""

from __future__ import annotations

import copy
import hashlib
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]

from custom_components.panel_assistant.profile_schema import (
    FIELDS,
    SCHEMA,
    SCHEMA_PATH,
)

from .test_device_profile_parity import PROFILES, _git

APP_SCHEMA = "docs/profiles/schema.json"
MANY = 512  # The app's own bound on any list.
_SCALARS: dict[str, tuple[type, ...]] = {
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "object": (dict,),
    "map<string,string>": (dict,),
    "integer|strategy": (int, str),
}


def _has_type(value: Any, kind: str) -> bool:
    if kind.endswith("[]"):
        return isinstance(value, list) and all(
            _has_type(item, kind.removesuffix("[]")) for item in value
        )
    if isinstance(value, bool) and kind != "boolean":
        return False
    # Every other type is a string with a narrower meaning, such as slug or path.
    return isinstance(value, _SCALARS.get(kind, (str,)))


def _value_problems(where: str, value: Any, field: dict[str, Any]) -> list[str]:
    if not _has_type(value, field["type"]):
        return [f"{where}: expected {field['type']}"]
    problems = []
    if isinstance(value, list) and len(value) > field.get("maximum_items", MANY):
        problems.append(f"{where}: too many entries")
    for item in value if isinstance(value, list) else [value]:
        if "values" in field and item not in field["values"]:
            problems.append(f"{where}: unknown value {item!r}")
        if "pattern" in field and re.fullmatch(field["pattern"], item) is None:
            problems.append(f"{where}: {item!r} has the wrong form")
        if "minimum" in field and not field["minimum"] <= item <= field["maximum"]:
            problems.append(f"{where}: {item!r} is out of range")
    return problems


_BLOCKS = {
    path.rsplit(".", depth)[0]
    for path in FIELDS
    for depth in range(1, path.count(".") + 1)
}


def profile_problems(document: dict[str, Any]) -> list[str]:
    """Return what the schema refuses in one profile."""
    problems: list[str] = []
    present: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)

    def walk(block: Any, path: str, where: str) -> None:
        if not isinstance(block, dict):
            problems.append(f"{where}: expected a mapping")
            return
        present[path].append((where, block))
        for key, child in block.items():
            name, at = f"{path}.{key}".lstrip("."), f"{where}.{key}"
            if name in _BLOCKS:
                walk(child, name, at)
            elif (row := f"{name}[]") in _BLOCKS:
                if not isinstance(child, list):
                    problems.append(f"{at}: expected a list")
                    continue
                if len(child) > FIELDS.get(row, {}).get("maximum_items", MANY):
                    problems.append(f"{at}: too many entries")
                for index, item in enumerate(child):
                    walk(item, row, f"{at}[{index}]")
            elif name in FIELDS:
                problems.extend(_value_problems(at, child, FIELDS[name]))
            else:
                problems.append(f"{at}: unknown field")

    walk(document, "", "$")
    for name, field in FIELDS.items():
        parent, _, key = name.rpartition(".")
        if field["required"]:
            problems.extend(
                f"{where}.{key}: missing"
                for where, block in present[parent]
                if key not in block
            )
    for name in SCHEMA["required_blocks"]:
        parent, _, key = name.rpartition(".")
        problems.extend(
            f"{where}.{key}: missing"
            for where, block in present[parent]
            if key not in block
        )
    return problems


class _AppLoader(yaml.SafeLoader):  # type: ignore[misc]
    """Read YAML as the app does: ``on``, ``off``, ``yes`` and ``no`` are text."""


_AppLoader.yaml_implicit_resolvers = {
    first: [(tag, rule) for tag, rule in rules if not tag.endswith(":bool")]
    for first, rules in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_AppLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool", re.compile(r"^(?:true|false)$"), list("tf")
)


def _supplied(name: str) -> dict[str, Any]:
    document: dict[str, Any] = yaml.load(
        (PROFILES / f"{name}.yaml").read_text(encoding="utf-8"), Loader=_AppLoader
    )
    return document


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("true", True),
        ("false", False),
        ("false triggers in bright light", "false triggers in bright light"),
        ("trueish", "trueish"),
        ("off", "off"),
    ],
)
def test_only_a_whole_true_or_false_is_a_boolean(text: str, value: Any) -> None:
    assert yaml.load(text, Loader=_AppLoader) == value


def test_schema_file_is_the_generated_one() -> None:
    text = SCHEMA_PATH.read_text(encoding="utf-8")
    unhashed = re.sub(r'"sha256": "[0-9a-f]{64}"', '"sha256": ""', text, count=1)
    assert hashlib.sha256(unhashed.encode()).hexdigest() == SCHEMA["sha256"]


def test_schema_file_matches_paired_app_ref() -> None:
    app_repo = os.environ.get("PANEL_ASSISTANT_APP_REPO")
    if not app_repo:
        pytest.skip("Set PANEL_ASSISTANT_APP_REPO to compare with the app's schema.")
    app_ref = os.environ.get("PANEL_ASSISTANT_APP_REF", "integration/110")
    generated = _git(Path(app_repo), "show", f"{app_ref}:{APP_SCHEMA}")
    assert SCHEMA_PATH.read_bytes() == generated


@pytest.mark.parametrize("name", sorted(path.stem for path in PROFILES.glob("*.yaml")))
def test_supplied_profile_fits_the_schema(name: str) -> None:
    assert profile_problems(_supplied(name)) == []


@pytest.mark.parametrize(
    ("path", "value", "problem"),
    [
        (("hardware", "surprise"), 1, "$.hardware.surprise: unknown field"),
        (("hardware", "screen_off"), "magic", "unknown value 'magic'"),
        (("hardware", "relay_count"), 17, "17 is out of range"),
        (("hardware", "camera"), "yes", "$.hardware.camera: expected boolean"),
        (
            ("hardware", "camera_own_light"),
            "yes",
            "$.hardware.camera_own_light: expected boolean",
        ),
        (("platform", "vendor_mdns"), ["Vendor"], "'Vendor' has the wrong form"),
        (("platform", "vendor_mdns"), ["a._b._tcp"] * 9, "too many entries"),
        (("match", "any"), {"priority": 1, "all": []}, "$.match.any: expected a list"),
        (("match", "any"), [{"all": []}], "$.match.any[0].priority: missing"),
        (("platform",), {}, "$.platform.su_form: missing"),
        (("soc",), {}, "$.soc.model: missing"),
        (
            ("provisioning", "software", "webview", "launch_options"),
            {"flags": "--disable-web-security"},
            "$.provisioning.software.webview.launch_options.flags: unknown field",
        ),
        (
            ("provisioning", "software", "webview", "launch_options"),
            {"gpu_memory_mb": 512},
            "512 is out of range",
        ),
        (
            ("provisioning", "software", "webview", "launch_options"),
            {"raster_mode": "vulkan"},
            "unknown value 'vulkan'",
        ),
        (
            ("hardware", "led", "sysfs"),
            {"node": "/sys/class/adw/adwdev/adwred"},
            "has the wrong form",
        ),
        (
            ("hardware", "led", "sysfs"),
            {"red": "/sys/class/leds/../backlight/brightness"},
            "has the wrong form",
        ),
        (
            ("hardware", "led", "sysfs"),
            {"node": "/sys/class/leds/status/brightness", "max": 0},
            "0 is out of range",
        ),
        (
            ("hardware", "led", "sysfs"),
            {"node": "/sys/class/leds/status/brightness", "on": "o n", "off": "c"},
            "has the wrong form",
        ),
        (
            ("input", "relay_inputs"),
            [{"device_name": "relay detect", "code": 87, "relay": 17}],
            "17 is out of range",
        ),
        (
            ("input", "relay_inputs"),
            [{"device_name": "relay detect", "code": 0, "relay": 1}],
            "0 is out of range",
        ),
    ],
)
def test_a_profile_outside_the_schema_is_named(
    path: tuple[str, ...], value: Any, problem: str
) -> None:
    document = copy.deepcopy(_supplied("nspanel-pro"))
    block = document
    for key in path[:-1]:
        block = block[key]
    block[path[-1]] = value
    assert any(problem in found for found in profile_problems(document))


def test_a_missing_required_block_is_named() -> None:
    document = _supplied("nspanel-pro")
    del document["requires"]
    assert "$.requires: missing" in profile_problems(document)
