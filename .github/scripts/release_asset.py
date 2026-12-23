#!/usr/bin/env python3
"""Build the ZIP asset hacs.json names and attach it to a release.

The Marketplace installs a release from this asset and shows its download count;
without it the Marketplace takes the source archive, which GitHub does not count.

    release_asset.py TAG            build from TAG and attach it (draft or published)
    release_asset.py --build OUT    build from HEAD into OUT, attach nothing

An asset already on the release is kept, so its count is never reset, and is
checked against a fresh build: the same files with the same contents, or this fails.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import subprocess
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path

INTEGRATION = "custom_components/panel_assistant"
# The sidebar's file. Home Assistant sends static files uncompressed unless a .gz
# lies beside them, so the asset carries one; it is built here and never tracked.
COMPRESSED = "static/ha-panel.js"
# A name, not a literal tuple: the workflow runs the runner's system Python
# (3.12 on ubuntu-24.04), which needs parentheses that the formatter drops.
# zlib.error: compressed data that cannot be inflated; EOFError: a .gz cut short;
# RuntimeError: an encrypted member; NotImplementedError: an unknown compression.
UNREADABLE = (
    zipfile.BadZipFile,
    zlib.error,
    OSError,
    EOFError,
    RuntimeError,
    NotImplementedError,
)


def asset_name(ref: str) -> str | None:
    """Return the asset hacs.json at ref names, or None when it has no ZIP release."""
    manifest = json.loads(
        subprocess.run(
            ["git", "show", f"{ref}:hacs.json"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )
    name = manifest.get("filename") or ""
    return name if manifest.get("zip_release") and name.endswith(".zip") else None


def build(ref: str, out: Path) -> None:
    """Write the integration directory at ref as a ZIP with its files at the root.

    The one file added to the tracked ones is the compressed copy of COMPRESSED.
    """
    subprocess.run(
        ["git", "archive", "--format=zip", "-o", str(out), f"{ref}:{INTEGRATION}"],
        check=True,
    )
    with zipfile.ZipFile(out, "a") as archive:
        original = archive.getinfo(COMPRESSED)
        # Dated and readable as the original is; the defaults are 1980 and its owner.
        copy = zipfile.ZipInfo(f"{COMPRESSED}.gz", original.date_time)
        copy.external_attr = 0o644 << 16
        archive.writestr(copy, gzip.compress(archive.read(original), mtime=0))


DIRECTORY = "directory"


def contents(path: Path) -> dict[str, str]:
    """Map every entry in a ZIP to the SHA-256 of its unpacked bytes.

    Directories map to DIRECTORY, so an asset matches a fresh build only with
    exactly its entries: an extra directory named like a file (manifest.json/)
    would stop extraction. Reading each member decompresses it and checks its
    CRC, so a damaged archive raises zipfile.BadZipFile rather than passing on
    its headers alone. A name that appears twice is refused too: extraction
    writes both, so one digest per name cannot vouch for what lands on disk.
    The compressed copy counts by what it unpacks to: another zlib writes other
    bytes for the same file.
    """
    digests: dict[str, str] = {}
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            if info.filename in digests:
                raise zipfile.BadZipFile(f"{info.filename} appears twice")
            if info.is_dir():
                digests[info.filename] = DIRECTORY
                continue
            data = archive.read(info)
            if info.filename == f"{COMPRESSED}.gz":
                data = gzip.decompress(data)
            digests[info.filename] = hashlib.sha256(data).hexdigest()
    return digests


def matches(existing: Path, fresh: Path) -> bool:
    """Return whether an attached asset unpacks to exactly the fresh build's files."""
    try:
        return contents(existing) == contents(fresh)
    except UNREADABLE:
        return False


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "--build":
        build("HEAD", Path(argv[2]))
        return 0
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    tag = argv[1]
    name = asset_name(tag)
    if name is None:
        print(f"{tag}: hacs.json names no ZIP release, nothing to attach")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        fresh = Path(tmp, name)
        build(tag, fresh)
        listed = subprocess.run(
            [
                "gh",
                "release",
                "view",
                tag,
                "--json",
                "assets",
                "--jq",
                ".assets[].name",
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.split()
        if name not in listed:
            subprocess.run(["gh", "release", "upload", tag, str(fresh)], check=True)
            files = [d for d in contents(fresh).values() if d != DIRECTORY]
            print(f"{tag}: attached {name} ({len(files)} files)")
            return 0
        existing = Path(tmp, "existing", name)
        existing.parent.mkdir()
        subprocess.run(
            ["gh", "release", "download", tag, "-p", name, "-D", str(existing.parent)],
            check=True,
        )
        if not matches(existing, fresh):
            print(
                f"{tag}: the attached {name} differs from the tag's files",
                file=sys.stderr,
            )
            return 1
        print(f"{tag}: {name} already attached and matches the tag")
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
