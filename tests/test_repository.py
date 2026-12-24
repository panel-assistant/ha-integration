"""Repository and distribution contract tests.

Source-text reason: manifests, locale catalogues, README links and release workflow
wiring are shipped artifacts. Their public schemas, copy and distribution wiring
are the contracts under test; executable client behavior is exercised separately.
"""

import ast
import gzip
import importlib.util
import json
import re
import subprocess
import sys
import warnings
import zipfile
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.translation import async_get_translations

from custom_components.panel_assistant import app_identity
from custom_components.panel_assistant.client import HaPaneldClient, normalize_address

ROOT = Path(__file__).parents[1]
INTEGRATION = ROOT / "custom_components" / "panel_assistant"
RELEASE_VERSION_SCRIPT = ROOT / ".github" / "scripts" / "verify_release_version.py"
PLACEHOLDER = re.compile(r"\{[a-z][a-z0-9_]*\}")
MARKDOWN_LINK = re.compile(
    r"(?<!\\)(?P<image>!?)\[[^\]\r\n]*\]\((?P<target>[^()\r\n]+)\)"
)
FROZEN_TRANSLATION_TOKENS = (
    "ha-paneld",
    "Panel Assistant",
    "CPU",
    "LED",
    "SoC",
    "Wi-Fi",
    "WebView",
    "Zigbee",
    "MQTT",
    "Home Assistant",
    "Android Debug Bridge (ADB)",
    "Android",
    "ADB",
    "HTTP",
    "IPv4",
    "IPv6",
    "APK",
    "DNS",
    "IP",
    "RC",
    "SDK",
    "ABI",
    "SHA-256",
    "URL",
    "v0.9.7-rc3",
    "8888",
    "5555",
)
TRANSLATED_LANGUAGES = (
    "cs",
    "da",
    "de",
    "es",
    "fi",
    "fr",
    "hu",
    "it",
    "nb",
    "nl",
    "pl",
    "pt",
    "pt-BR",
    "ro",
    "sv",
    "uk",
    "zh-Hans",
    "zh-Hant",
)
# Preserve product names only where the translation names the product.
NATIVE_PRODUCT_LITERALS = {
    ("entity", "select", "companion_update_channel", "name"): "Companion",
    ("entity", "switch", "companion_auto_update", "name"): "Companion",
    ("entity", "update", "update_companion", "name"): "Companion",
}


def _translation_leaves(
    value: Any, prefix: tuple[str, ...] = ()
) -> dict[tuple[str, ...], str]:
    """Return every string leaf under its exact translation-key path."""
    if isinstance(value, str):
        return {prefix: value}
    assert isinstance(value, dict)
    leaves: dict[tuple[str, ...], str] = {}
    for key, child in value.items():
        assert isinstance(key, str)
        leaves.update(_translation_leaves(child, (*prefix, key)))
    return leaves


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Build one JSON object while rejecting silently shadowed duplicate keys."""
    value: dict[str, Any] = {}
    for key, child in pairs:
        assert key not in value
        value[key] = child
    return value


def _load_translation_catalogue(path: Path) -> dict[str, Any]:
    """Load a catalogue through the strict JSON object boundary."""
    value = json.loads(
        path.read_text(encoding="utf-8"), object_pairs_hook=_unique_json_object
    )
    assert isinstance(value, dict)
    return value


def _translation_shape(value: Any) -> Any:
    """Return the complete object shape while discarding translated text."""
    if isinstance(value, str):
        return None
    assert isinstance(value, dict)
    return {key: _translation_shape(child) for key, child in value.items()}


def _placeholders(value: str) -> Counter[str]:
    """Return valid placeholders and reject every unmatched or malformed brace."""
    placeholders = PLACEHOLDER.findall(value)
    remainder = PLACEHOLDER.sub("", value)
    assert "{" not in remainder and "}" not in remainder
    return Counter(placeholders)


def _markdown_links(value: str) -> list[tuple[bool, str]]:
    """Return link kinds and targets, rejecting malformed Markdown delimiters."""
    links = [
        (bool(match.group("image")), match.group("target"))
        for match in MARKDOWN_LINK.finditer(value)
    ]
    assert value.count("](") == len(links)
    for opening, closing in (("[", "]"), ("(", ")")):
        depth = 0
        for character in value:
            if character == opening:
                depth += 1
            elif character == closing:
                depth -= 1
                assert depth >= 0
        assert depth == 0
    return links


def _literal_count(value: str, literal: str) -> int:
    """Protect literals from ASCII supersets while allowing adjacent CJK text."""
    return len(
        re.findall(rf"(?<![a-zA-Z0-9_]){re.escape(literal)}(?![a-zA-Z0-9_])", value)
    )


def _load_release_version_module():
    spec = importlib.util.spec_from_file_location(
        "verify_release_version", RELEASE_VERSION_SCRIPT
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_manifest_and_hacs_versions_match_repository_policy() -> None:
    """Distribution metadata has the deliberate independent version floor."""
    manifest = json.loads((INTEGRATION / "manifest.json").read_text(encoding="utf-8"))
    hacs = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))

    assert manifest == {
        "codeowners": ["@maxlyth"],
        "after_dependencies": [
            "assist_pipeline",
            "bluetooth",
            "cloud",
            "conversation",
            "frontend",
            "intent",
            "lovelace",
            "recorder",
            "voice_support",
        ],
        "categories": ["ai_voice.voice_assistants", "sensors.motion_presence"],
        "config_flow": True,
        "dependencies": [
            "http",
            "media_source",
            "network",
            "notify",
            "panel_custom",
            "persistent_notification",
            "stream",
            "websocket_api",
            "zeroconf",
        ],
        "documentation": "https://panel-assistant.io/go/install-integration",
        "domain": "panel_assistant",
        "integration_type": "device",
        "iot_class": "local_polling",
        "issue_tracker": "https://github.com/panel-assistant/ha-integration/issues",
        "loggers": ["adb_shell", "aiosendspin"],
        "name": "Panel Assistant",
        "requirements": [
            "adb-shell[async]>=0.4.4",
            "aiosendspin[server]==10.3.0",
            "av",
        ],
        "version": "1.1.0-rc2",
        "zeroconf": [
            "_adb._tcp.local.",
            "_ha-paneld._tcp.local.",
            {"type": "_shelly._tcp.local.", "name": "shellywalldisplay-*"},
        ],
    }
    assert hacs == {
        "filename": "panel_assistant.zip",
        "homeassistant": "2026.8.3",
        "name": "Panel Assistant",
        "zip_release": True,
    }


def test_release_asset_is_the_integration_at_the_root_of_the_zip_hacs_json_names(
    tmp_path: Path,
) -> None:
    """The Marketplace extracts the asset into custom_components/panel_assistant.

    It counts downloads only of the asset hacs.json names, so the asset must be
    that name and hold the integration's files at its root, exactly as tracked,
    and the sidebar's compressed copy, which must unpack to the sidebar's file.
    """
    spec = importlib.util.spec_from_file_location(
        "release_asset", ROOT / ".github" / "scripts" / "release_asset.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert module.asset_name("HEAD") == "panel_assistant.zip"
    out = tmp_path / "panel_assistant.zip"
    subprocess.run(
        [
            sys.executable,
            str(ROOT / ".github" / "scripts" / "release_asset.py"),
            "--build",
            str(out),
        ],
        cwd=ROOT,
        check=True,
    )
    contents = module.contents(out)
    files = {name for name, digest in contents.items() if digest != module.DIRECTORY}
    tracked = set(
        subprocess.run(
            [
                "git",
                "ls-tree",
                "-r",
                "--name-only",
                "HEAD",
                "--",
                "custom_components/panel_assistant",
            ],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.split()
    )
    assert files == {
        path.removeprefix("custom_components/panel_assistant/") for path in tracked
    } | {"static/ha-panel.js.gz"}
    assert "manifest.json" in files
    with zipfile.ZipFile(out) as archive:
        compressed = archive.read("static/ha-panel.js.gz")
        assert gzip.decompress(compressed) == archive.read("static/ha-panel.js")
        copy = archive.getinfo("static/ha-panel.js.gz")
        assert copy.date_time == archive.getinfo("static/ha-panel.js").date_time
        # Home Assistant may run as another user than the one who unpacked it.
        assert copy.external_attr >> 16 & 0o444 == 0o444


def test_release_asset_script_runs_on_the_runners_system_python() -> None:
    """The workflow runs the script with ubuntu-24.04's system Python, 3.12."""
    source = (ROOT / ".github" / "scripts" / "release_asset.py").read_text(
        encoding="utf-8"
    )
    ast.parse(source, feature_version=(3, 12))
    workflow = (ROOT / ".github" / "workflows" / "release-asset.yml").read_text(
        encoding="utf-8"
    )
    assert "runs-on: ubuntu-24.04" in workflow
    assert "python3 .github/scripts/release_asset.py" in workflow


def test_an_attached_asset_whose_compressed_data_is_garbage_does_not_match(
    tmp_path: Path,
) -> None:
    """Compressed data zlib cannot inflate is refused like any other damage."""
    spec = importlib.util.spec_from_file_location(
        "release_asset", ROOT / ".github" / "scripts" / "release_asset.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    fresh = tmp_path / "fresh.zip"
    with zipfile.ZipFile(fresh, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", '{"domain": "panel_assistant"}\n' * 200)
    data = bytearray(fresh.read_bytes())
    with zipfile.ZipFile(fresh) as archive:
        info = archive.getinfo("manifest.json")
    name_length = int.from_bytes(
        data[info.header_offset + 26 : info.header_offset + 28], "little"
    )
    extra_length = int.from_bytes(
        data[info.header_offset + 28 : info.header_offset + 30], "little"
    )
    start = info.header_offset + 30 + name_length + extra_length
    # 0xff bytes open a deflate block of the reserved type, which zlib rejects.
    data[start : start + info.compress_size] = b"\xff" * info.compress_size
    damaged = tmp_path / "damaged.zip"
    damaged.write_bytes(bytes(data))

    assert not module.matches(damaged, fresh)


def test_an_attached_asset_damaged_inside_does_not_match(tmp_path: Path) -> None:
    """A damaged attached asset is refused, even when its headers still look right."""
    spec = importlib.util.spec_from_file_location(
        "release_asset", ROOT / ".github" / "scripts" / "release_asset.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    fresh = tmp_path / "fresh.zip"
    module.build("HEAD", fresh)
    assert module.matches(fresh, fresh)

    damaged = tmp_path / "damaged.zip"
    data = bytearray(fresh.read_bytes())
    with zipfile.ZipFile(fresh) as archive:
        info = archive.getinfo("manifest.json")
    # The member's data starts after its local header: 30 bytes plus name and extra.
    name_length = int.from_bytes(
        data[info.header_offset + 26 : info.header_offset + 28], "little"
    )
    extra_length = int.from_bytes(
        data[info.header_offset + 28 : info.header_offset + 30], "little"
    )
    start = info.header_offset + 30 + name_length + extra_length
    data[start + info.compress_size // 2] ^= 0x01
    damaged.write_bytes(bytes(data))

    assert not module.matches(damaged, fresh)


@pytest.mark.parametrize(
    ("change", "accepted"),
    [
        pytest.param(
            lambda data: gzip.compress(gzip.decompress(data), 1), True, id="other-zlib"
        ),
        pytest.param(lambda _: gzip.compress(b"older"), False, id="other-file"),
        pytest.param(lambda data: data[:-20], False, id="cut-short"),
        pytest.param(lambda _: b"not gzip", False, id="not-gzip"),
        pytest.param(None, False, id="missing"),
    ],
)
def test_an_attached_asset_matches_by_what_its_compressed_copy_unpacks_to(
    tmp_path: Path, change: Callable[[bytes], bytes] | None, accepted: bool
) -> None:
    """The asset can be built and checked on machines whose zlib differs."""
    spec = importlib.util.spec_from_file_location(
        "release_asset", ROOT / ".github" / "scripts" / "release_asset.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    fresh = tmp_path / "fresh.zip"
    module.build("HEAD", fresh)
    attached = tmp_path / "attached.zip"
    with zipfile.ZipFile(fresh) as source, zipfile.ZipFile(attached, "w") as out:
        for info in source.infolist():
            data = source.read(info)
            if info.filename == "static/ha-panel.js.gz":
                if change is None:
                    continue
                data = change(data)
            out.writestr(info.filename, data)

    assert module.matches(attached, fresh) is accepted


def test_an_attached_asset_with_a_file_twice_does_not_match(tmp_path: Path) -> None:
    """A ZIP naming a file twice is refused, whichever copy comes last."""
    spec = importlib.util.spec_from_file_location(
        "release_asset", ROOT / ".github" / "scripts" / "release_asset.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    fresh = tmp_path / "fresh.zip"
    module.build("HEAD", fresh)
    doubled = tmp_path / "doubled.zip"
    with zipfile.ZipFile(fresh) as source, zipfile.ZipFile(doubled, "w") as out:
        genuine = source.read("manifest.json")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            out.writestr("manifest.json", b"{}")
            for info in source.infolist():
                out.writestr(info, source.read(info))

    assert genuine
    assert not module.matches(doubled, fresh)


def test_an_attached_asset_with_an_extra_directory_does_not_match(
    tmp_path: Path,
) -> None:
    """A directory named like a file stops extraction, so it is refused."""
    spec = importlib.util.spec_from_file_location(
        "release_asset", ROOT / ".github" / "scripts" / "release_asset.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    fresh = tmp_path / "fresh.zip"
    module.build("HEAD", fresh)
    colliding = tmp_path / "colliding.zip"
    with zipfile.ZipFile(fresh) as source, zipfile.ZipFile(colliding, "w") as out:
        for info in source.infolist():
            out.writestr(info, source.read(info))
        out.writestr("manifest.json/", b"")

    assert module.matches(fresh, fresh)
    assert not module.matches(colliding, fresh)


def test_release_version_guard_accepts_current_and_prerelease_versions(
    tmp_path: Path,
) -> None:
    """Tag admission uses exact raw equality for stable and prerelease versions."""
    verifier = _load_release_version_module()

    verifier.verify_release_version("1.1.0-rc2", INTEGRATION / "manifest.json")
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"version":"0.3.0b2"}', encoding="utf-8")
    verifier.verify_release_version("0.3.0b2", manifest)


@pytest.mark.parametrize(
    "version",
    [
        "1.0.0",
        "1.0.1",
        "1.2.0b0",
        "2.0.0b12",
        "0.9.0",
        "0.7.0-rc1",
        "1.0.0-rc12",
        "1.0.0-preview1",
        "1.0.0-preview12",
    ],
)
def test_release_version_guard_accepts_semantic_versions(
    tmp_path: Path, version: str
) -> None:
    """Stable and beta releases share unpadded major.minor.patch numbering."""
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"version": version}), encoding="utf-8")
    _load_release_version_module().verify_release_version(version, manifest)


@pytest.mark.parametrize(
    "version",
    [
        "1.0",
        "01.0.0",
        "1.00.0",
        "1.0.00",
        "1.0.0b",
        "1.0.0b01",
        "1.0.0-rc.1",
        "1.0.0-rc0",
        "1.0.0-preview0",
        "1.0.0-preview",
        "1.0.0-rc01",
        "1.0.0rc1",
        "1.0.0-rc",
        "1.0.0-beta1",
        "1.0.0.dev0",
        "1.0.0+7",
        "1.0.0\n",
    ],
)
def test_release_version_guard_rejects_nonrelease_versions(
    tmp_path: Path, version: str
) -> None:
    """Exact equality alone must not admit malformed or development tags."""
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"version": version}), encoding="utf-8")
    with pytest.raises(ValueError, match=r"major\.minor\.patch"):
        _load_release_version_module().verify_release_version(version, manifest)


@pytest.mark.parametrize(
    ("tag", "version", "message"),
    [
        ("v0.2.1", "0.2.1", "must not use a v prefix"),
        ("V0.2.1", "0.2.1", "must not use a v prefix"),
        ("0.1.1", "0.2.1", "does not match manifest version"),
        ("", "0.2.1", "release tag must be non-empty"),
        ("0.2.1", "", "manifest version must be a non-empty string"),
        ("0.2.1", 1, "manifest version must be a non-empty string"),
    ],
)
def test_release_version_guard_rejects_invalid_pairs(
    tmp_path: Path,
    tag: str,
    version: str | int,
    message: str,
) -> None:
    """Tag admission rejects prefixes, drift and malformed manifest versions."""
    verifier = _load_release_version_module()
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"version": version}), encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        verifier.verify_release_version(tag, manifest)


@pytest.mark.parametrize("tag", ["-h", "--help"])
def test_release_version_guard_cli_does_not_parse_tag_as_option(tag: str) -> None:
    """A valid option-shaped Git tag must reach the equality check and fail."""
    result = subprocess.run(
        [sys.executable, str(RELEASE_VERSION_SCRIPT), "--", tag],
        cwd=ROOT,
        capture_output=True,
        check=False,
        text=True,
    )

    assert result.returncode != 0
    assert "does not match manifest version '1.1.0-rc2'" in result.stderr


def test_hacs_workflow_runs_release_version_guard_for_tags() -> None:
    """The HACS workflow checks a tag before invoking external validation."""
    workflow = (ROOT / ".github" / "workflows" / "hacs.yml").read_text(encoding="utf-8")
    guard = 'run: python .github/scripts/verify_release_version.py -- "$RELEASE_TAG"'

    assert "if: startsWith(github.ref, 'refs/tags/')" in workflow
    assert "RELEASE_TAG: ${{ github.ref_name }}" in workflow
    assert workflow.index(guard) < workflow.index("name: Run HACS validation")


def test_repository_carries_exactly_one_manifest() -> None:
    """The HACS default-store checks walk the whole repository for *manifest.json.

    They refuse a repository holding more than one, so test fixtures must not
    store a component manifest under that name; the runtime harness renames the
    probe's on the way into its throwaway Core.
    """
    manifests = sorted(
        path.relative_to(ROOT).as_posix()
        for path in ROOT.rglob("*manifest.json")
        if ".venv" not in path.parts and "node_modules" not in path.parts
    )
    assert manifests == ["custom_components/panel_assistant/manifest.json"]
    assert (
        ROOT / "tests" / "runtime" / "probe_component" / "manifest.json.probe"
    ).is_file()


def test_hacs_repository_foundation() -> None:
    """Local files cover the HACS checks that do not require GitHub metadata."""
    integration_directories = sorted(
        path.name for path in (ROOT / "custom_components").iterdir() if path.is_dir()
    )

    assert integration_directories == ["panel_assistant"]
    assert (ROOT / "README.md").is_file()
    assert (
        (ROOT / "LICENSE")
        .read_text(encoding="utf-8")
        .startswith("Apache License\nVersion 2.0")
    )
    _assert_square_png(INTEGRATION / "brand" / "icon.png", 256)
    _assert_square_png(INTEGRATION / "brand" / "icon@2x.png", 512)


def _assert_square_png(path: Path, edge: int) -> None:
    """Home Assistant serves ``brand/`` images verbatim, so the sizes must be exact."""
    raw = path.read_bytes()
    assert raw.startswith(b"\x89PNG\r\n\x1a\n")
    assert raw[12:16] == b"IHDR"
    width = int.from_bytes(raw[16:20], "big")
    height = int.from_bytes(raw[20:24], "big")
    assert (width, height) == (edge, edge)


class TranslationDriftWarning(UserWarning):
    """A shipped locale lags English: a translation pass fixes it, never a release."""


def test_runtime_translations_are_complete() -> None:
    """The custom-component translation does not depend on Core placeholders."""
    strings = _load_translation_catalogue(INTEGRATION / "strings.json")
    english = _load_translation_catalogue(INTEGRATION / "translations" / "en.json")

    assert english == strings
    assert "[%key:" not in json.dumps(english)


@pytest.mark.parametrize("language", ("en", *TRANSLATED_LANGUAGES))
def test_shipped_translation_catalogues_preserve_machine_contracts(
    language: str,
) -> None:
    """Every shipped locale preserves the complete native English contract."""
    english_catalogue = _load_translation_catalogue(
        INTEGRATION / "translations" / "en.json"
    )
    english = _translation_leaves(english_catalogue)
    assert {path.stem for path in (INTEGRATION / "translations").glob("*.json")} == {
        "en",
        *TRANSLATED_LANGUAGES,
    }
    target_catalogue = _load_translation_catalogue(
        INTEGRATION / "translations" / f"{language}.json"
    )
    target = _translation_leaves(target_catalogue)
    assert target.keys() == english.keys(), language
    assert _translation_shape(target_catalogue) == _translation_shape(
        english_catalogue
    ), language
    assert all(value.strip() for value in target.values()), language
    assert all("[%key:" not in value for value in target.values()), language
    # A translation may lag changed English until the next translation pass, since
    # translations never hold a release. Only a placeholder English does not supply
    # fails, because formatting it would raise; other drift is a warning.
    drift = []
    for key, target_text in target.items():
        source_text = english[key]
        unknown = set(_placeholders(target_text)) - set(_placeholders(source_text))
        assert not unknown, (language, key, sorted(unknown))
        if _placeholders(target_text) != _placeholders(source_text):
            drift.append((key, "placeholders"))
        if _markdown_links(target_text) != _markdown_links(source_text):
            drift.append((key, "links"))
        if target_text.count("`") != source_text.count("`"):
            drift.append((key, "code spans"))
        for token in FROZEN_TRANSLATION_TOKENS:
            required_count = _literal_count(source_text, token)
            if required_count and _literal_count(target_text, token) < required_count:
                drift.append((key, token))
        token = NATIVE_PRODUCT_LITERALS.get(key)
        if token and _literal_count(target_text, token) < _literal_count(
            source_text, token
        ):
            drift.append((key, token))
    if drift:
        warnings.warn(
            f"{language} translation lags English: "
            + "; ".join(f"{'.'.join(key)} ({what})" for key, what in drift),
            TranslationDriftWarning,
            stacklevel=1,
        )


@pytest.mark.parametrize("language", ("en", *TRANSLATED_LANGUAGES))
@pytest.mark.parametrize(
    "category", ("config", "entity", "exceptions", "issues", "options")
)
async def test_home_assistant_serves_native_translations(
    hass: HomeAssistant, language: str, category: str
) -> None:
    """Native flow, Repair, entity and error categories reach HA without fallback."""
    source = _load_translation_catalogue(INTEGRATION / "translations" / "en.json")
    target = _load_translation_catalogue(
        INTEGRATION / "translations" / f"{language}.json"
    )
    prefix = f"component.panel_assistant.{category}."
    expected = {
        prefix + ".".join(path): text
        for path, text in _translation_leaves(target[category]).items()
    }
    assert _translation_shape(target[category]) == _translation_shape(source[category])
    actual = await async_get_translations(hass, language, category, {"panel_assistant"})
    assert actual == expected


async def test_home_assistant_serves_english_for_noncanonical_norwegian(
    hass: HomeAssistant,
) -> None:
    """Home Assistant uses Bokmål's canonical nb, while the browser accepts no."""
    english = await async_get_translations(hass, "en", "config", {"panel_assistant"})
    assert english
    no_locale = await async_get_translations(hass, "no", "config", {"panel_assistant"})
    assert no_locale == english


# Recovery text tells a person what NOT to do to a panel that may be half
# installed. A translation that turns "do not uninstall or reset the app" into
# a positive order is a reversed safety instruction, and a sentence-level
# "contains a negation" check misses it because the first clause still says
# "do not retry". These patterns match the positive command form of each
# destructive verb in the machine-drafted locales; the prohibition forms
# (imperfective in Polish, "не" plus the verb in Ukrainian, "niet" after the
# verb in Dutch) do not match.
_POSITIVE_DESTRUCTIVE_COMMANDS = {
    "nl": r"\b(verwijder|reset)\b(?!.*\bniet\b)",
    "pl": r"\b(odinstalować|zresetować)\b",
    "uk": r"\b(видаліть|скиньте|деінсталюйте)\b",
}


def test_destructive_recovery_instructions_stay_prohibitions_in_drafted_locales() -> (
    None
):
    english = _translation_leaves(
        _load_translation_catalogue(INTEGRATION / "translations" / "en.json")
    )
    prohibited = {
        path
        for path, text in english.items()
        if re.search(r"\bDo not [^.]*\b(uninstall|reset)\b", text)
    }
    # More recovery guidance may add warnings; the scan must still exercise at
    # least the original coverage floor rather than pinning its exact size.
    assert len(prohibited) >= 8
    for locale, positive in _POSITIVE_DESTRUCTIVE_COMMANDS.items():
        target = _translation_leaves(
            _load_translation_catalogue(INTEGRATION / "translations" / f"{locale}.json")
        )
        # English fallbacks use the English prohibition selected above;
        # "reset" also matches the Dutch positive-command expression.
        translated_prohibited = {
            path for path in prohibited if target[path] != english[path]
        }
        assert len(translated_prohibited) >= 8, locale
        for path in sorted(translated_prohibited):
            for sentence in re.split(r"(?<=[.;!?])\s+", target[path]):
                assert not re.search(positive, sentence, re.IGNORECASE), (
                    locale,
                    path,
                    sentence,
                )


# Meaning a reviewer found lost in the machine drafts of refusal text: the
# installer refuses on a *signed release* (not a consent or permission), a retry
# is allowed *once*, and it is the *panel* that has not accepted this Home
# Assistant instance (not a committee or an example). Each pattern must be
# present in the translation of the string it guards.
_REFUSAL_MEANING = {
    ("config", "error", "install_plan_rejected"): {
        "nl": r"\brelease\b",
        "pl": r"wydani",
        "uk": r"випуск",
    },
    ("config", "error", "retained_or_ambiguous"): {
        "nl": r"één keer",
        "pl": r"\b(jeden|tylko) raz\b",
        "uk": r"один раз",
    },
    ("config", "error", "adb_still_unauthorized"): {
        "nl": r"\bPaneel\b.*\binstantie\b",
        "pl": r"\bPanel\b.*\binstancj",
        "uk": r"\bПанель\b.*\bекземпляр",  # noqa: RUF001 -- genuine Ukrainian
    },
}


def test_installer_refusal_text_keeps_its_meaning_in_drafted_locales() -> None:
    for path, patterns in _REFUSAL_MEANING.items():
        for locale, pattern in patterns.items():
            target = _translation_leaves(
                _load_translation_catalogue(
                    INTEGRATION / "translations" / f"{locale}.json"
                )
            )
            assert re.search(pattern, target[path], re.IGNORECASE | re.DOTALL), (
                locale,
                path,
                target[path],
            )


def test_installed_artifact_mismatch_is_explained_in_every_shipped_locale() -> None:
    """The byte refusal must never fall back to an untranslated key."""
    locale_paths = sorted((INTEGRATION / "translations").glob("*.json"))
    assert len(locale_paths) == 1 + len(TRANSLATED_LANGUAGES)
    for locale_path in locale_paths:
        message = _load_translation_catalogue(locale_path)["config"]["error"][
            "installed_artifact_mismatch"
        ]
        assert message.strip(), locale_path.name


def test_rc_selection_and_confirmation_are_keyed_and_explicit() -> None:
    strings = json.loads((INTEGRATION / "strings.json").read_text(encoding="utf-8"))
    steps = strings["config"]["step"]
    version = steps["choose_version"]
    warning = steps["confirm_install_rc"]["description"]
    assert version["data"] == {"release_candidate": "Version"}
    assert "{version}" in warning and "release candidate" in warning


def test_setup_starts_from_the_address_and_never_strands_a_running_panel() -> None:
    """One network path; a panel that already runs ha-paneld can connect or go back."""
    strings = json.loads((INTEGRATION / "strings.json").read_text(encoding="utf-8"))
    steps = strings["config"]["step"]
    assert set(steps["user"]["menu_options"]) == {"add_panel", "install_usb"}
    assert steps["add_panel"]["data"] == {"address": "Panel hostname or IP address"}
    assert set(steps["found_panel"]["menu_options"]) == {"connect_found", "add_panel"}
    for removed in ("install_or_upgrade", "connect_existing", "confirm_existing"):
        assert removed not in steps


async def test_runtime_harness_health_fixture_uses_production_grammar(
    hass: HomeAssistant,
    tmp_path: Path,
    socket_enabled,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real-Core server serves health accepted by the shipping HTTP client."""
    monkeypatch.syspath_prepend(ROOT / "tests" / "runtime")
    spec = importlib.util.spec_from_file_location(
        "core_negative_harness", ROOT / "tests" / "runtime" / "core_negative_harness.py"
    )
    assert spec is not None and spec.loader is not None
    harness = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(harness)
    server = await hass.async_add_executor_job(
        harness._PanelServer, "127.0.0.1", tmp_path / "mode"
    )
    await hass.async_add_executor_job(server.__enter__)
    try:
        client = HaPaneldClient(
            async_get_clientsession(hass), normalize_address(f"127.0.0.1:{server.port}")
        )
        health = await client.async_get_health()
        assert health.panel_id == "runtime_negative"
        assert health.build == "100"
    finally:
        await hass.async_add_executor_job(server.__exit__)


def test_readme_links_to_the_marketplace_and_panel_preparation() -> None:
    """The short introduction retains the links needed to try the integration."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert (
        "https://my.home-assistant.io/redirect/marketplace_repository/"
        "?owner=panel-assistant&repository=ha-integration&category=integration"
    ) in readme
    assert "https://github.com/panel-assistant/ha-integration" in readme
    assert "https://panel-assistant.io/go/panel-access" in readme


def test_install_flow_copy_covers_first_time_handoffs() -> None:
    """Visible setup copy explains panel preparation, reattachment, and recovery."""
    strings = json.loads((INTEGRATION / "strings.json").read_text(encoding="utf-8"))
    config = strings["config"]
    steps = config["step"]
    install = steps["add_panel"]["description"]
    progress = config["progress"]["installing"]
    all_errors = " ".join(config["error"].values())

    assert "[model-specific panel access guide]({panel_access_url})" in install
    assert "https://" not in install
    # A first-time owner learns the dialog needs nothing from them, that
    # closing it does not stop the install, how to get back to it, and that
    # the panel itself may ask for a security check the install waits on.
    assert "carries on by itself" in progress
    assert "if you close this dialog, the install keeps running" in progress
    assert "adding the same address again finishes it" in progress
    assert '"Send app for a security check?"' in progress
    assert "The install waits until you do" in progress
    assert "dedicated recovery workflow" not in all_errors

    abort = config["abort"]
    mapped_reasons = {
        "install_cancelled_after_staging_cleanup",
        "install_authorization_failed",
        "install_preflight_rejected",
        "install_artifact_rejected",
        "install_transport_failed",
        "install_package_failed",
        "install_launch_failed",
        "install_health_check_failed",
        "install_ambiguous_mutation",
        "install_verification_required",
    }
    assert mapped_reasons <= abort.keys()
    assert "stored ADB credential" in abort["install_authorization_failed"]
    assert "approval on the panel" not in abort["install_authorization_failed"]
    assert "connection, download or staging step" in abort["install_transport_failed"]
    assert (
        "could not complete or verify the launch step" in abort["install_launch_failed"]
    )
    assert "Do not retry automatic installation" in abort["install_launch_failed"]
    assert "Do not retry automatic installation" in abort["install_ambiguous_mutation"]


def _catalogues() -> dict[str, dict[str, Any]]:
    return {
        "strings.json": json.loads(
            (INTEGRATION / "strings.json").read_text(encoding="utf-8")
        ),
        **{
            path.name: json.loads(path.read_text(encoding="utf-8"))
            for path in sorted((INTEGRATION / "translations").glob("*.json"))
        },
    }


def _menus(catalogue: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    flows = [(name, catalogue[name]["step"]) for name in ("config", "options")] + [
        (f"issues.{issue}", body["fix_flow"]["step"])
        for issue, body in catalogue.get("issues", {}).items()
        if "fix_flow" in body
    ]
    return [
        (f"{flow}.{step_id}", step)
        for flow, steps in flows
        for step_id, step in steps.items()
        if "menu_options" in step
    ]


def test_a_repair_with_a_fix_flow_has_no_issue_description() -> None:
    """Home Assistant's validator refuses an issue with both a description and
    a fix flow: a fixable Repair says everything in its flow's first step."""
    for name, catalogue in _catalogues().items():
        both = sorted(
            issue
            for issue, body in catalogue.get("issues", {}).items()
            if "fix_flow" in body and "description" in body
        )
        assert both == [], (name, both)


def test_menus_say_only_what_they_show() -> None:
    """Home Assistant fills no placeholder into a menu's title, and a menu's
    intro or an item's description that repeats or promises an item is noise."""
    for name, catalogue in _catalogues().items():
        for where, menu in _menus(catalogue):
            assert "{" not in menu.get("title", ""), (name, where)
            for key, text in menu.get("menu_option_descriptions", {}).items():
                assert text != menu["menu_options"][key], (name, where, key)
        # Configure shows some items only to some panels, so its intro names none.
        init = catalogue["options"]["step"]["init"]
        intro = init.get("description", "").casefold()
        for label in init["menu_options"].values():
            assert label.casefold() not in intro, (name, label)


def test_the_removal_form_speaks_plainly_in_every_language() -> None:
    for name, catalogue in _catalogues().items():
        step = catalogue["options"]["step"]["remove_app"]
        text = step["title"] + step["description"]
        assert "Android Debug Bridge" not in text, name
        assert "{risks_url}" in step["description"], name


def test_the_address_screen_links_to_panel_specific_help() -> None:
    """A panel that will not answer needs somewhere to go, per model."""
    strings = json.loads((INTEGRATION / "strings.json").read_text(encoding="utf-8"))
    description = strings["config"]["step"]["add_panel"]["description"]
    assert "[help for reaching a panel]({panel_help_url})" in description


def test_outward_links_are_redirects_stamped_with_this_version() -> None:
    """Pages move; the site's redirect does not, and it is told who is asking."""
    from custom_components.panel_assistant.build import INTEGRATION_BUILD
    from custom_components.panel_assistant.const import (
        INTEGRATION_VERSION,
        help_url,
    )

    manifest = json.loads((INTEGRATION / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == INTEGRATION_VERSION
    link = help_url("panel-unreachable")
    assert link.startswith("https://panel-assistant.io/go/panel-unreachable?")
    assert f"v={INTEGRATION_VERSION}" in link
    assert f"build={INTEGRATION_BUILD}" in link
    assert "model=TPA10" in help_url("panel-unreachable", model="TPA10")


def test_the_two_identity_modules_state_exactly_the_same_values() -> None:
    """Python and JavaScript each hold their own copy of the identity contract.

    They cannot import from one another, and every value in them is a literal
    on purpose: a component here is what a panel is actually sent, and one
    application id names classes in either Kotlin package depending on the
    build, so neither side may derive one. Literals in two files drift
    silently, and a drifted successor component names a class that does not
    exist on the panel.

    The two are compared by value, not by substring: `.MainActivity2` contains
    `.MainActivity`, so a membership test reads a drifted component as present.
    The JavaScript module is evaluated rather than parsed, so this sees what
    the installer will actually send.
    """
    module = (INTEGRATION / "frontend" / "src" / "app-identity.mjs").resolve()
    script = (
        f"import * as m from {json.dumps(module.as_uri())};"
        "console.log(JSON.stringify({"
        "legacy: m.LEGACY_PACKAGE_ID,"
        "packageId: m.PACKAGE_ID,"
        "launch: m.LAUNCH_COMPONENTS,"
        "accessibility: Object.fromEntries(Object.values(m.LAUNCH_COMPONENTS).flat()"
        ".map(c => [c, m.accessibilityComponentFor(c)])),"
        "equivalent: Object.fromEntries(Object.values(m.LAUNCH_COMPONENTS).flat()"
        ".map(c => [c, m.accessibilityComponentsFor(c)])),"
        "home: m.HOME_COMPONENTS,"
        "homeSpellings: m.EQUIVALENT_HOME_COMPONENTS,"
        "obsolete: m.OBSOLETE_ACCESSIBILITY_COMPONENTS,"
        "descriptorSchemas: m.INSTALL_DESCRIPTOR_SCHEMAS,"
        "feedSchemas: m.BUILD_FEED_SCHEMAS"
        "}));"
    )
    javascript = json.loads(
        subprocess.run(
            ["node", "--input-type=module", "-e", script],
            capture_output=True,
            check=True,
            text=True,
        ).stdout
    )

    assert javascript["legacy"] == app_identity.LEGACY_PACKAGE_ID
    assert javascript["packageId"] == app_identity.PACKAGE_ID
    assert javascript["launch"] == {
        package_id: list(components)
        for package_id, components in app_identity.LAUNCH_COMPONENTS.items()
    }
    # Both installers verify the same signed documents and write the same schema.
    assert javascript["descriptorSchemas"] == list(
        app_identity.INSTALL_DESCRIPTOR_SCHEMAS
    )
    assert javascript["feedSchemas"] == list(app_identity.BUILD_FEED_SCHEMAS)
    # Both installers make the same dashboard HOME and read it back the same way.
    assert javascript["home"] == dict(app_identity.HOME_COMPONENTS)
    assert javascript["homeSpellings"] == {
        launch: list(spellings)
        for launch, spellings in app_identity.EQUIVALENT_HOME_COMPONENTS.items()
    }
    for launch, spellings in app_identity.EQUIVALENT_HOME_COMPONENTS.items():
        assert app_identity.HOME_COMPONENTS[launch] in spellings
    # Both installers write the accessibility service into one device-wide list.
    assert javascript["accessibility"] == dict(app_identity.ACCESSIBILITY_COMPONENTS)
    assert javascript["equivalent"] == {
        package_id: list(spellings)
        for package_id, spellings in (
            app_identity.EQUIVALENT_ACCESSIBILITY_COMPONENTS.items()
        )
    }

    # Both installers drop the same retired service class from that list.
    assert javascript["obsolete"] == {
        launch: list(services)
        for launch, services in app_identity.OBSOLETE_ACCESSIBILITY_COMPONENTS.items()
    }

    # Every launcher names its own id, and spells its class out in full.
    for package_id, components in javascript["launch"].items():
        for component in components:
            assert component.startswith(f"{package_id}/")
            assert not component.startswith(f"{package_id}/.")


def test_both_preflights_probe_the_same_app_ids_in_the_same_order() -> None:
    """Both still probe the old app, so a panel holding it is refused by either.

    The order fixes the PACKAGE{i}/RETAINED{i}/RESIDUE{i} frame indices each
    side builds and parses.
    """
    from custom_components.panel_assistant import adb_protocol

    module = (INTEGRATION / "frontend" / "src" / "preflight.mjs").resolve()
    script = (
        f"import * as m from {json.dumps(module.as_uri())};"
        "console.log(JSON.stringify(m.RESIDUE_PROBES"
        ".map(({ packageId, path }) => [packageId, path])));"
    )
    javascript = json.loads(
        subprocess.run(
            ["node", "--input-type=module", "-e", script],
            capture_output=True,
            check=True,
            text=True,
        ).stdout
    )
    assert javascript == [list(probe) for probe in adb_protocol._RESIDUE_PROBES]
    assert adb_protocol.PROBED_PACKAGE_IDS == (
        app_identity.LEGACY_PACKAGE_ID,
        app_identity.PACKAGE_ID,
    )


def test_both_installers_send_the_same_portal_setup_and_read_home_the_same_way() -> (
    None
):
    """The browser and network installers each state the Meta Portal program.

    A panel set up over USB is restored by Panel Assistant's removal, which
    reads the record that program wrote, so the two must send the same text:
    compared as sent, not by a few substrings.
    """
    from custom_components.panel_assistant import (
        adb_protocol,
        app_identity,
        home_chooser,
        install_adb,
        vendor_provisioning,
    )

    source = INTEGRATION / "frontend" / "src"
    script = (
        "import * as v from "
        f"{json.dumps((source / 'vendor-provisioning.mjs').resolve().as_uri())};"
        "import * as p from "
        f"{json.dumps((source / 'permission-contract.mjs').resolve().as_uri())};"
        "import * as h from "
        f"{json.dumps((source / 'home-chooser.mjs').resolve().as_uri())};"
        "import * as a from "
        f"{json.dumps((source / 'app-identity.mjs').resolve().as_uri())};"
        "import * as l from "
        f"{json.dumps((source / 'install-contract.mjs').resolve().as_uri())};"
        "console.log(JSON.stringify({"
        "program: v.buildVendorSetup('0123456789abcdef0123456789abcdef'),"
        "devices: v.META_PORTAL_DEVICES, record: v.META_RESTORE_RECORD,"
        "shelly: [v.SHELLY_LAUNCHER, v.SHELLY_RESTORE_RECORD],"
        "homeQuery: p.HOME_QUERY, labels: h.APP_LABELS,"
        "runtime: p.RUNTIME_GRANTS,"
        "outcomes: h.CHOOSER_OUTCOMES,"
        "setupClaims: Object.fromEntries(Object.keys(a.HOME_COMPONENTS)"
        ".map(c => [c, p.buildSetupHomeClaim(c.split('/')[0], c)])),"
        "claims: Object.fromEntries(Object.keys(a.HOME_COMPONENTS)"
        ".map(c => [c, h.buildHomeClaim(c)])),"
        "grants: Object.fromEntries(Object.keys(a.HOME_COMPONENTS).map(c => [c,"
        " p.buildPermissionGrant('0123456789abcdef0123456789abcdef', 34, '',"
        " c.split('/')[0], c)])),"
        "ownerDecision: p.OWNER_DECISION,"
        "repairs: Object.fromEntries(['POST_NOTIFICATIONS', 'CAMERA', 'RECORD_AUDIO']"
        ".map(n => 'android.permission.' + n)"
        ".map(n => [n, p.runtimePermissionRepair(a.PACKAGE_ID, n)])),"
        "appOpGrant: p.appOpGrant(a.PACKAGE_ID),"
        "appOpReadback: p.appOpReadback(a.PACKAGE_ID),"
        "verification: p.buildPermissionVerification("
        "'0123456789abcdef0123456789abcdef', 34,"
        " a.PACKAGE_ID, a.LAUNCH_COMPONENTS[a.PACKAGE_ID][1]),"
        "launch: l.buildLaunch('0123456789abcdef0123456789abcdef', a.PACKAGE_ID,"
        " a.LAUNCH_COMPONENTS[a.PACKAGE_ID][1], 34)}));"
    )
    javascript = json.loads(
        subprocess.run(
            ["node", "--input-type=module", "-e", script],
            capture_output=True,
            check=True,
            text=True,
        ).stdout
    )
    assert javascript["program"] == vendor_provisioning.vendor_setup_command(
        "0123456789abcdef0123456789abcdef"
    )
    assert javascript["devices"] == list(vendor_provisioning.META_PORTAL_DEVICES)
    assert javascript["record"] == vendor_provisioning.META_RESTORE_RECORD
    assert javascript["shelly"] == [
        vendor_provisioning.SHELLY_LAUNCHER,
        vendor_provisioning.SHELLY_RESTORE_RECORD,
    ]
    assert javascript["homeQuery"] == install_adb._HOME_QUERY
    # Both installers grant the same runtime permissions for the same features.
    assert javascript["runtime"] == [list(pair) for pair in adb_protocol.RUNTIME_GRANTS]
    # HOME, including the chooser's Always, is claimed by one program.
    assert javascript["labels"] == {
        package: list(labels) for package, labels in home_chooser.APP_LABELS.items()
    }
    assert javascript["outcomes"] == list(home_chooser.CHOOSER_OUTCOMES)
    assert set(javascript["claims"]) == set(app_identity.HOME_COMPONENTS)
    for launch, claim in javascript["claims"].items():
        assert javascript["setupClaims"][
            launch
        ] == adb_protocol._setup_home_claim_command(launch.partition("/")[0], launch)
        assert claim == home_chooser.home_claim_command(launch)
        setup_claim = javascript["setupClaims"][launch]
        assert setup_claim in javascript["grants"][launch]
        assert setup_claim in adb_protocol._permission_grant_command(
            "0" * 32, launch.partition("/")[0], launch
        )
    # Both installers keep the owner's permission choices by one rule, sent as
    # the same text: a runtime permission is granted only where its line shows
    # no decision, and an app operation is allowed only while nobody set it.
    assert javascript["ownerDecision"] == adb_protocol._OWNER_DECISION
    moved = app_identity.LAUNCH_COMPONENTS[app_identity.PACKAGE_ID][1]
    network = adb_protocol._permission_grant_command(
        "0" * 32, app_identity.PACKAGE_ID, moved
    )
    browser = javascript["grants"][moved]
    for permission, repair in javascript["repairs"].items():
        assert repair == adb_protocol._runtime_permission_repair_command(
            app_identity.PACKAGE_ID, permission
        )
        assert repair in browser
    notifications = javascript["repairs"]["android.permission.POST_NOTIFICATIONS"]
    assert notifications in javascript["launch"]
    assert notifications in adb_protocol._notification_grant_command(
        "0" * 32, app_identity.PACKAGE_ID
    )
    # The browser stops on a refused write, where the network route reads it back.
    assert javascript["appOpGrant"] in browser
    assert (
        javascript["appOpGrant"].replace(" allow || exit 1;", " allow >/dev/null 2>&1;")
        in network
    )
    assert javascript["appOpReadback"] in javascript["verification"]
    assert javascript["appOpReadback"] in network
    # Neither install program can claim admin before first setup completes.
    # The emitted shell contract is compared here; real Android-shell behavior
    # is covered by the network/USB permission tests and coordinator tests.
    for launch, grant in javascript["grants"].items():
        package_id = launch.partition("/")[0]
        assert "dpm set-active-admin" not in grant
        assert "dpm set-active-admin" not in adb_protocol._permission_grant_command(
            "0" * 32, package_id, launch
        )


def test_both_installers_send_the_same_display_sizing_program() -> None:
    """The removal path reads the record either installer wrote."""
    from custom_components.panel_assistant import display_provisioning as dp

    source = INTEGRATION / "frontend" / "src"
    nonce = "0123456789abcdef0123456789abcdef"
    cases = [(216, 1), (None, 0.9), (200, None), (None, 1.1234567)]
    script = (
        "import * as d from "
        f"{json.dumps((source / 'display-provisioning.mjs').resolve().as_uri())};"
        f"const cases = {json.dumps(cases)};"
        "console.log(JSON.stringify({record: d.DISPLAY_RESTORE_RECORD, programs: "
        f"cases.map(([density, font_scale]) => d.buildDisplaySizing('{nonce}', "
        "d.displaySizing({density, font_scale})))}));"
    )
    javascript = json.loads(
        subprocess.run(
            ["node", "--input-type=module", "-e", script],
            capture_output=True,
            check=True,
            text=True,
        ).stdout
    )
    assert javascript["record"] == dp.DISPLAY_RESTORE_RECORD
    assert javascript["programs"] == [
        dp.display_sizing_command(
            nonce,
            dp.DisplaySizing(density, None if scale is None else float(scale)),
        )
        for density, scale in cases
    ]


def test_every_imported_package_is_a_declared_requirement() -> None:
    """A third-party import is in requirements unless Home Assistant itself needs it.

    Packages another integration happens to install (``av`` through ``stream``)
    do not count: Home Assistant installs a manifest's requirements, not imports.
    """
    import ast
    import importlib.metadata as metadata
    import sys

    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name

    manifest = json.loads((INTEGRATION / "manifest.json").read_text(encoding="utf-8"))
    declared = {
        canonicalize_name(Requirement(req).name) for req in manifest["requirements"]
    }
    core = {
        canonicalize_name(Requirement(req).name)
        for req in metadata.requires("homeassistant") or ()
        if "extra ==" not in req
    }
    modules: set[str] = set()
    for path in INTEGRATION.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                modules.add(node.module.split(".")[0])
    distributions = metadata.packages_distributions()
    # Core may install compatibility aliases (voluptuous -> probatio). Check
    # the provider actually imported, rather than an unused legacy distribution.
    providers = {
        module: getattr(sys.modules.get(module), "__name__", module).split(".")[0]
        for module in modules
    }
    undeclared = {
        module: distributions[providers[module]]
        for module in modules - set(sys.stdlib_module_names) - {"homeassistant"}
        if not {canonicalize_name(name) for name in distributions[providers[module]]}
        & (declared | core)
    }
    assert undeclared == {}
