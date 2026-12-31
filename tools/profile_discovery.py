"""Project supplied YAML discovery declarations into static HA registrations.

Only device_profiles/*.yaml is input; owner library revisions never register HA
matchers. --write updates profile_discovery.json; --check also rejects manifest
zeroconf drift. The manifest remains an explicit integration-owned registration.
Service records identify candidate profiles, not qualified hardware models.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

FIXED_SERVICES = ("_adb._tcp.local.", "_ha-paneld._tcp.local.")
MAX_PROFILES = 256
MAX_YAML_BYTES = 128 * 1024
DEFAULT_INTEGRATION = (
    Path(__file__).resolve().parents[1] / "custom_components" / "panel_assistant"
)
VENDOR_MDNS = next(
    field
    for field in json.loads((DEFAULT_INTEGRATION / "profile_schema.json").read_text())[
        "fields"
    ]
    if field["path"] == "platform.vendor_mdns"
)
VENDOR_PATTERN = re.compile(VENDOR_MDNS["pattern"])


class ProjectionError(ValueError):
    """The supplied catalogue cannot be projected without losing its meaning."""


def matcher_from_pattern(pattern: object) -> dict[str, str]:
    """Translate the app's instance+service grammar to HA's full-name fnmatch.

    HA matches the entire lowercase DNS-SD service name, including .local.; a
    trailing instance '*' already covers that suffix (and preserves the shipped
    Shelly filter). Otherwise append the suffix so exact names and middle globs
    match real service announcements rather than silently never matching.
    """
    if not isinstance(pattern, str) or VENDOR_PATTERN.fullmatch(pattern) is None:
        raise ProjectionError(
            "Expected an instance glob and service: Vendor-*._vendor._tcp"
        )
    instance, _, service = pattern.lower().partition(".")
    service += ".local."
    name = instance if instance.endswith("*") else f"{instance}.{service}"
    return {"type": service, "name": name}


def project(integration: Path) -> dict[str, Any]:
    """Read a bounded official catalogue and return its deterministic projection."""
    paths = sorted((integration / "device_profiles").glob("*.yaml"))
    if not 1 <= len(paths) <= MAX_PROFILES:
        raise ProjectionError(f"Expected 1..{MAX_PROFILES} supplied YAML profiles")
    records: list[dict[str, Any]] = []
    profile_ids: set[str] = set()
    for path in paths:
        if path.stat().st_size > MAX_YAML_BYTES:
            raise ProjectionError(f"{path.name}: YAML exceeds {MAX_YAML_BYTES} bytes")
        try:
            document = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (yaml.YAMLError, UnicodeError) as err:
            raise ProjectionError(f"{path.name}: invalid YAML: {err}") from err
        if not isinstance(document, dict) or document.get("schema") != 2:
            raise ProjectionError(f"{path.name}: expected a schema 2 profile")
        profile_id = document.get("id")
        display_name = document.get("display_name")
        if not isinstance(profile_id, str) or not profile_id.strip():
            raise ProjectionError(f"{path.name}: expected a profile id")
        if profile_id in profile_ids:
            raise ProjectionError(f"{path.name}: duplicate profile id {profile_id}")
        profile_ids.add(profile_id)
        if not isinstance(display_name, str) or not display_name.strip():
            raise ProjectionError(f"{path.name}: expected a display_name")
        platform = document.get("platform", {})
        if not isinstance(platform, dict):
            raise ProjectionError(f"{path.name}: expected a platform mapping")
        declarations = platform.get("vendor_mdns", [])
        limit = VENDOR_MDNS["maximum_items"]
        if not isinstance(declarations, list) or len(declarations) > limit:
            raise ProjectionError(
                f"{path.name}: vendor_mdns must be a list of at most {limit} names"
            )
        seen: set[str] = set()
        for declaration in declarations:
            try:
                matcher = matcher_from_pattern(declaration)
            except ProjectionError as err:
                raise ProjectionError(f"{path.name}: vendor_mdns: {err}") from err
            assert isinstance(declaration, str)
            if declaration in seen:
                raise ProjectionError(f"{path.name}: duplicate vendor_mdns name")
            seen.add(declaration)
            records.append(
                {
                    "profile_id": profile_id,
                    "display_name": display_name,
                    "matcher": matcher,
                }
            )
    records.sort(
        key=lambda record: (
            record["profile_id"],
            record["matcher"]["type"],
            record["matcher"]["name"],
        )
    )
    matchers = sorted(
        {(record["matcher"]["type"], record["matcher"]["name"]) for record in records}
    )
    return {
        "schema": 1,
        "zeroconf": [
            *FIXED_SERVICES,
            *({"type": service, "name": name} for service, name in matchers),
        ],
        "services": records,
    }


def render(projection: dict[str, Any]) -> str:
    """Serialize the checked-in artifact reproducibly."""
    return json.dumps(projection, ensure_ascii=False, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    """Check supplied discovery and manifest registration, or refresh the artifact."""
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    parser.add_argument("--integration", type=Path, default=DEFAULT_INTEGRATION)
    args = parser.parse_args(argv)
    try:
        projection = project(args.integration)
        expected = render(projection)
        destination = args.integration / "profile_discovery.json"
        manifest = json.loads((args.integration / "manifest.json").read_text())
        if not isinstance(manifest, dict):
            raise ProjectionError("manifest.json must be an object")
        if manifest.get("zeroconf") != projection["zeroconf"]:
            raise ProjectionError(
                "manifest.json zeroconf drift; expected "
                + json.dumps(projection["zeroconf"], ensure_ascii=False)
            )
        if args.write:
            destination.write_text(expected, encoding="utf-8")
        elif (
            not destination.exists()
            or destination.read_text(encoding="utf-8") != expected
        ):
            raise ProjectionError(
                "profile_discovery.json drift; run tools/profile_discovery.py --write"
            )
    except (OSError, ValueError) as err:
        print(str(err), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
