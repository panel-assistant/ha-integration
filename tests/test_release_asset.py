"""Exercise release attachment without making GitHub requests."""

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "release_asset.py"


@pytest.mark.parametrize("duplicate", [False, True], ids=["clean", "duplicate"])
def test_attach_keeps_only_an_unambiguous_existing_zip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, duplicate: bool
) -> None:
    python = shutil.which("python3.12") or sys.executable
    fresh = tmp_path / "fresh.zip"
    subprocess.run([python, str(SCRIPT), "--build", str(fresh)], cwd=ROOT, check=True)
    existing = tmp_path / "existing.zip"
    if duplicate:
        with (
            zipfile.ZipFile(fresh) as original,
            zipfile.ZipFile(existing, "w") as archive,
        ):
            archive.writestr("manifest.json", b"wrong manifest")
            with pytest.warns(UserWarning, match="Duplicate name: 'manifest.json'"):
                for info in original.infolist():
                    archive.writestr(info.filename, original.read(info))
    else:
        shutil.copyfile(fresh, existing)

    gh = tmp_path / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'case "$1 $2" in\n'
        '  "release view") echo panel_assistant.zip ;;\n'
        '  "release download") cp "$ATTACHED_ZIP" "$7/panel_assistant.zip" ;;\n'
        "  *) exit 97 ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("ATTACHED_ZIP", str(existing))

    result = subprocess.run(
        [python, str(SCRIPT), "HEAD"], cwd=ROOT, capture_output=True, text=True
    )
    if duplicate:
        assert result.returncode == 1, result
        assert "differs from the tag's files" in result.stderr
    else:
        assert result.returncode == 0, result
        assert "already attached and matches the tag" in result.stdout
