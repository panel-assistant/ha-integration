"""The official catalogue produces registered, usable static discovery matchers."""

from __future__ import annotations

import fnmatch
import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from tools.profile_discovery import (
    DEFAULT_INTEGRATION,
    FIXED_SERVICES,
    MAX_YAML_BYTES,
    ProjectionError,
    main,
    matcher_from_pattern,
    project,
    render,
)


def _catalogue(tmp_path: Path, declarations: Any) -> Path:
    directory = tmp_path / "device_profiles"
    directory.mkdir()
    (directory / "example.yaml").write_text(
        yaml.safe_dump(
            {
                "schema": 2,
                "id": "example",
                "display_name": "Example panel",
                "platform": {"vendor_mdns": declarations},
            }
        )
    )
    return tmp_path


def test_shipped_projection_matches_exact_manifest_and_checked_in_artifact() -> None:
    """Shipped declarations and HA subscriptions cannot drift independently."""
    expected = project(DEFAULT_INTEGRATION)
    manifest = json.loads((DEFAULT_INTEGRATION / "manifest.json").read_text())
    assert (
        expected["zeroconf"]
        == manifest["zeroconf"]
        == [
            "_adb._tcp.local.",
            "_ha-paneld._tcp.local.",
            {"type": "_shelly._tcp.local.", "name": "shellywalldisplay-*"},
        ]
    )
    assert expected["services"] == [
        {
            "profile_id": "shelly-wall-display-x2i",
            "display_name": "Shelly Wall Display X2i",
            "matcher": {"type": "_shelly._tcp.local.", "name": "shellywalldisplay-*"},
        }
    ]
    assert (DEFAULT_INTEGRATION / "profile_discovery.json").read_text() == render(
        expected
    )
    assert main(["--check"]) == 0


@pytest.mark.parametrize(
    ("declaration", "announcement", "other"),
    [
        (
            "Vendor-*._vendor._tcp",
            "Vendor-123._vendor._tcp.local.",
            "Else-123._vendor._tcp.local.",
        ),
        (
            "Vendor-One._vendor._tcp",
            "Vendor-One._vendor._tcp.local.",
            "Vendor-One2._vendor._tcp.local.",
        ),
        (
            "Vendor-*End._vendor._udp",
            "Vendor-123End._vendor._udp.local.",
            "Vendor-123End2._vendor._udp.local.",
        ),
    ],
)
def test_matchers_match_full_lowercase_ha_service_names(
    declaration: str, announcement: str, other: str
) -> None:
    # HA's zeroconf consumer applies fnmatch to the full lowercase service name.
    matcher = matcher_from_pattern(declaration)
    assert fnmatch.fnmatchcase(announcement.lower(), matcher["name"])
    assert not fnmatch.fnmatchcase(other.lower(), matcher["name"])
    assert announcement.endswith(matcher["type"])


@pytest.mark.parametrize(
    "declaration",
    [
        "Vendor-?._vendor._tcp",
        "Vendor-[AB]._vendor._tcp",
        "Vendor-X._Vendor._tcp",
        "Vendor-X._vendor._tcp.local.",
        "Vendor.WithDot._vendor._tcp",
        "Vendor-X._vendor._http",
        "Vendor-X._vendor._tcp\n",
        "X" * 64 + "._vendor._tcp",
        42,
        None,
    ],
)
def test_untranslatable_or_invalid_patterns_fail_closed(declaration: Any) -> None:
    with pytest.raises(ProjectionError, match="instance glob"):
        matcher_from_pattern(declaration)


def test_catalogue_deduplicates_registrations_and_keeps_profile_labels(
    tmp_path: Path,
) -> None:
    integration = _catalogue(tmp_path, ["Vendor-*._vendor._tcp"])
    extra = integration / "device_profiles" / "aaa.yaml"
    extra.write_text(
        yaml.safe_dump(
            {
                "schema": 2,
                "id": "another",
                "display_name": "Another panel",
                "platform": {
                    "vendor_mdns": ["Vendor-*._vendor._tcp", "Exact._other._udp"]
                },
            }
        )
    )
    first = project(integration)
    assert first["zeroconf"] == [
        *FIXED_SERVICES,
        {"type": "_other._udp.local.", "name": "exact._other._udp.local."},
        {"type": "_vendor._tcp.local.", "name": "vendor-*"},
    ]
    assert [record["profile_id"] for record in first["services"]] == [
        "another",
        "another",
        "example",
    ]
    extra.rename(extra.with_name("zzz.yaml"))
    assert project(integration) == first


@pytest.mark.parametrize(
    "declarations",
    [
        "Vendor-*._vendor._tcp",
        ["Vendor-*._vendor._tcp"] * 2,
        [f"Vendor-{index}._vendor._tcp" for index in range(9)],
    ],
)
def test_invalid_declaration_lists_are_rejected(
    tmp_path: Path, declarations: Any
) -> None:
    with pytest.raises(ProjectionError, match="vendor_mdns"):
        project(_catalogue(tmp_path, declarations))


def test_large_source_is_rejected_before_parsing(tmp_path: Path) -> None:
    integration = _catalogue(tmp_path, [])
    source = integration / "device_profiles" / "example.yaml"
    source.write_bytes(b"#" * (MAX_YAML_BYTES + 1))
    with pytest.raises(ProjectionError, match="exceeds"):
        project(integration)


def test_cli_detects_artifact_and_manifest_drift_without_changing_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    integration = _catalogue(tmp_path, ["Vendor-*._vendor._tcp"])
    expected = project(integration)
    manifest = integration / "manifest.json"
    baseline = json.dumps(
        {"domain": "panel_assistant", "zeroconf": expected["zeroconf"]}
    )
    manifest.write_text(baseline)
    flags = ["--integration", str(integration)]
    assert main(["--check", *flags]) == 1
    assert "profile_discovery.json drift" in capsys.readouterr().err
    assert main(["--write", *flags]) == 0
    assert main(["--check", *flags]) == 0
    assert manifest.read_text() == baseline
    destination = integration / "profile_discovery.json"
    destination.write_text("{}\n")
    assert main(["--check", *flags]) == 1
    assert "profile_discovery.json drift" in capsys.readouterr().err
    assert main(["--write", *flags]) == 0
    original_artifact = destination.read_bytes()
    manifest.write_text(json.dumps({"zeroconf": list(FIXED_SERVICES)}))
    assert main(["--check", *flags]) == 1
    assert "manifest.json zeroconf drift" in capsys.readouterr().err
    assert main(["--write", *flags]) == 1
    assert destination.read_bytes() == original_artifact
    assert json.loads(manifest.read_text())["zeroconf"] == list(FIXED_SERVICES)
