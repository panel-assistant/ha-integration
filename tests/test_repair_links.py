"""Repair links and short copy, as consumed by Home Assistant's frontend."""

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.issue_registry import IssueEntry
from homeassistant.helpers.translation import async_get_translations
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant.const import DOMAIN


@pytest.mark.parametrize(
    ("key", "action"),
    [
        ("volume_number_removed", "automations_url"),
        ("panel_permissions", "permissions_url"),
        ("no_update_route", "recovery_url"),
        ("adb_update_authorization", "approval_url"),
        *[
            (f"installer_failure_{reason}", "repair_url")
            for reason in (
                "authorization_failed",
                "preflight_rejected",
                "artifact_rejected",
                "transport_failed",
                "install_failed",
                "launch_failed",
                "ambiguous_mutation",
                "verification_required",
                "update",
                "adb_authorization",
                "retry_hold",
            )
        ],
    ],
)
async def test_saved_repairs_get_links_without_raising_the_fault_again(
    hass: HomeAssistant, hass_storage: dict[str, Any], key: str, action: str
) -> None:
    """An upgrade must also fix existing, possibly dismissed Repairs."""
    if key.startswith("installer_failure"):
        _save_report(hass_storage)
    registry = ir.async_get(hass)
    ir.async_create_issue(
        hass,
        DOMAIN,
        "saved_repair",
        is_fixable=key != "volume_number_removed" and key != "no_update_route",
        is_persistent=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key=key,
        translation_placeholders={
            "panel": "Kitchen",
            "entity": "number.old_volume",
            "users": "automation.evening",
        },
        data={"key": "saved_repair"},
    )
    before = registry.async_ignore(DOMAIN, "saved_repair", True)
    assert await async_setup_component(hass, DOMAIN, {})
    issue = registry.async_get_issue(DOMAIN, "saved_repair")
    assert issue is not None
    assert_repair_links(issue)
    assert issue.translation_placeholders[action]
    assert issue.created == before.created
    assert issue.dismissed_version == before.dismissed_version
    assert issue.data == before.data
    # A failure Repair saved before it offered a report gains its flow.
    assert issue.is_fixable == (before.is_fixable or key == "no_update_route")
    assert issue.severity == before.severity
    for name, value in before.translation_placeholders.items():
        assert issue.translation_placeholders[name] == value


@pytest.mark.parametrize(
    ("key", "topic"),
    [
        (
            "installer_failure_health_unreachable",
            "installer_failure_health_check_failed",
        ),
        ("installer_failure_update_panel", "installer_failure_update"),
        ("installer_failure_update_slow_transfer", "installer_failure_update"),
        ("installer_failure_update_webview", "installer_failure_update"),
    ],
)
async def test_a_saved_failure_repair_keeps_the_help_section_it_shares(
    hass: HomeAssistant, hass_storage: dict[str, Any], key: str, topic: str
) -> None:
    """These explanations have no section of their own on the help page."""
    _save_report(hass_storage)
    ir.async_create_issue(
        hass,
        DOMAIN,
        "saved_repair",
        is_fixable=True,
        is_persistent=True,
        severity=ir.IssueSeverity.ERROR,
        translation_key=key,
        translation_placeholders={"panel": "Kitchen", "transfer_rate": "1"},
        data={"key": "saved_repair"},
    )
    assert await async_setup_component(hass, DOMAIN, {})
    issue = ir.async_get(hass).async_get_issue(DOMAIN, "saved_repair")
    assert issue is not None and issue.translation_placeholders
    for link in (
        issue.learn_more_url,
        issue.translation_placeholders["repair_url"],
        issue.translation_placeholders["learn_more_url"],
    ):
        assert parse_qs(urlsplit(link or "").query)["issue"] == [topic]


def assert_repair_links(issue: IssueEntry) -> None:
    """Check an issue emitted by a real caller, including native flow help."""
    assert issue.learn_more_url
    url = urlsplit(issue.learn_more_url)
    assert (url.scheme, url.netloc, url.path) == (
        "https",
        "panel-assistant.io",
        "/go/repair",
    )
    query = parse_qs(url.query)
    assert query["issue"] == [issue.translation_key]
    assert query["v"] and query["build"]
    placeholders = issue.translation_placeholders or {}
    if issue.is_fixable:
        # Core merges registry placeholders into every form/menu/progress/abort.
        assert placeholders["learn_more_url"] == issue.learn_more_url
    for key, value in placeholders.items():
        if key.endswith("_url"):
            assert value.startswith(("/", "https://")), (key, value)


async def repair_text_as_read(
    hass: HomeAssistant, issue_id: str, text: str, result: dict[str, Any]
) -> str:
    """One English text of the open Repair, filled in as the dialog fills it.

    Home Assistant's Repairs dialog fills a step from the issue's placeholders,
    then the step's own, so a name neither supplies reaches the owner unfilled.
    """
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    strings = await async_get_translations(hass, "en", "issues", {DOMAIN})
    english = strings[
        f"component.{DOMAIN}.issues.{issue.translation_key}.fix_flow.{text}"
    ]
    filled = english.format_map(
        {
            **(issue.translation_placeholders or {}),
            **(result.get("description_placeholders") or {}),
        }
    )
    # A Repair text keeps the Repair's own help within reach.
    assert f"]({issue.learn_more_url})" in filled
    return filled


async def test_every_issue_has_a_repair_map_entry(hass: HomeAssistant) -> None:
    """Published issue keys must have their own documentation destination."""
    assert await async_setup_component(hass, DOMAIN, {})
    strings = await async_get_translations(hass, "en", "issues", {DOMAIN})
    prefix = f"component.{DOMAIN}.issues."
    issues = {key.removeprefix(prefix).split(".")[0] for key in strings}
    # The bundled catalogue is the public issue-key contract. The pinned map is
    # refreshed from the site's topic table, just like the existing topic check.
    pinned = json.loads(
        (Path(__file__).parent / "fixtures/go_topics.json").read_text()
    ).get("repair", {})
    # Owner-requested removal links directly to the existing removal-risks topic.
    # Fault Repairs use /go/repair and require an issue-specific destination.
    # The unfinished-WebView wording of the update Repair shares its page.
    # Root-loss guidance lives in the Repair; its optional app status extension
    # uses the generic /go/repair destination until its dedicated page is added.
    fault_issues = issues - {
        "remove_from_panel",
        # An owner offer, not a fault: it has no repair page.
        "remove_previous_apps",
        "installer_failure_update_webview",
        "installer_failure_update_slow_transfer",
        "installer_failure_update_panel",
        # An unreachable panel shares the health check's page.
        "installer_failure_health_unreachable",
        "panel_root_lost",
        # These use the generic /go/repair destination until their pages are added.
        "camera_stream",
        "panel_app_too_new",
        "panel_storage_low",
        "panel_storage_writes",
        "panel_offline",
        "not_signed_in",
        "sign_in_refused",
        "managed_user_deleted",
        "cannot_reach_home_assistant",
        "tls_1_3_app_update_required",
        "permissions_turned_off",
        "device_setup_unfinished",
        "home_screen_kept",
        "shelly_update_stuck",
        "shelly_update_stuck_locked",
        "shelly_update_stuck_unknown_file",
        "shelly_overlay_showing",
        # Links to the internal Backups tab and uses the generic public page.
        "panel_backup_reclaim_attention",
    }
    # Older releases and the unreachable-panel Repair still link to these pages.
    pages = set(pinned) - {"installer_failure", "installer_failure_health_check_failed"}
    assert fault_issues and fault_issues == pages
    assert (
        pinned["ha_certificate_untrusted"] == pinned["ha_certificate_untrusted_owner"]
    )
    distinct_repairs = fault_issues - {"ha_certificate_untrusted_owner"}
    assert len({pinned[key] for key in distinct_repairs}) == len(distinct_repairs)
    assert all("#" in destination for destination in pinned.values())


async def test_repair_descriptions_keep_short_instructions_and_help_links(
    hass: HomeAssistant,
) -> None:
    """The published English copy contract is rendered by Core's real loader."""
    assert await async_setup_component(hass, DOMAIN, {})
    strings = await async_get_translations(hass, "en", "issues", {DOMAIN})
    bodies = {
        key: value
        for key, value in strings.items()
        if key.endswith(".description")
        or ".fix_flow.progress." in key
        or ".fix_flow.abort." in key
    }
    assert bodies
    menu = f"component.{DOMAIN}.issues.remove_from_panel.fix_flow.step.init"
    menu_text = bodies.pop(f"{menu}.description")
    assert "review what removal changes" in menu_text
    assert "cancel this request" in menu_text
    for key, text in bodies.items():
        steps = re.findall(r"^\d\. (.+)$", text, re.MULTILINE)
        if key.endswith(".fix_flow.progress.retrying"):
            # A retry's progress is a status line: the owner has nothing to do.
            assert not steps, key
        else:
            assert 1 <= len(steps) <= 4, key
        assert re.search(r"\[[^]]+\]\([^)]+\)", text), key
        if ".fix_flow." in key:
            assert "[Learn more]({learn_more_url})" in text, key


@pytest.mark.parametrize(
    "language",
    [
        "cs",
        "da",
        "de",
        "en",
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
    ],
)
async def test_english_repair_fallbacks_describe_localized_controls_by_action(
    hass: HomeAssistant, language: str
) -> None:
    """English help must work beside the localized controls Core serves."""
    assert await async_setup_component(hass, DOMAIN, {})
    english = await async_get_translations(hass, "en", "issues", {DOMAIN})
    localized = await async_get_translations(hass, language, "issues", {DOMAIN})
    if language != "en":
        for control in (
            "remove_from_panel.fix_flow.step.init.menu_options.confirm",
            "remove_from_panel.fix_flow.step.init.menu_options.keep_app",
            "device_setup_unfinished.fix_flow.step.init.menu_options.stop_asking",
        ):
            key = f"component.{DOMAIN}.issues.{control}"
            assert localized[key] != english[key], (language, control)
    for key, text in english.items():
        if (
            not (
                key.endswith(".description")
                or ".fix_flow.progress." in key
                or ".fix_flow.abort." in key
            )
            or localized.get(key) != text
        ):
            continue
        issue = key.split(".issues.", 1)[1].split(".", 1)[0]
        prefix = f"component.{DOMAIN}.issues.{issue}.fix_flow."
        for control, label in english.items():
            if (
                not control.startswith(prefix)
                or ".menu_options." not in control
                or localized.get(control) == label
            ):
                continue
            quoted = rf"\*\*{re.escape(label)}\*\*"
            selected = rf"\b(?:select|choose) {re.escape(label)}(?=[\s.,;!?]|$)"
            assert not re.search(f"{quoted}|{selected}", text, re.IGNORECASE), (
                language,
                key,
                control,
                localized.get(control),
            )


@pytest.mark.parametrize(
    "language",
    ["cs", "de", "en", "es", "fr", "it", "nl", "pl", "pt-BR", "uk", "zh-Hans"],
)
async def test_retired_standalone_webview_repair_is_absent_from_core(
    hass: HomeAssistant, language: str
) -> None:
    """Only the combined update Repair owns unfinished browser-engine work."""
    assert await async_setup_component(hass, DOMAIN, {})
    strings = await async_get_translations(hass, language, "issues", {DOMAIN})
    prefix = f"component.{DOMAIN}.issues."
    assert strings
    assert not any(key.startswith(f"{prefix}panel_webview.") for key in strings)
    assert any(key.startswith(f"{prefix}installer_failure_update.") for key in strings)


def _save_report(hass_storage: dict[str, Any]) -> None:
    # Every version that raised one saved its report with it.
    hass_storage[f"{DOMAIN}.failure_repairs"] = {
        "version": 1,
        "key": f"{DOMAIN}.failure_repairs",
        "data": {"saved_repair": {"events": [{"kind": "update"}]}},
    }


def test_update_directions_include_system() -> None:
    component = Path(__file__).parents[1] / "custom_components" / DOMAIN
    issues = json.loads((component / "strings.json").read_text())["issues"]
    setup = issues["device_setup_unfinished"]["fix_flow"]
    webview = issues["renderer_below_floor"]["fix_flow"]["abort"]
    sidebar = json.loads((component / "frontend/src/translations/en.json").read_text())[
        "sidebar"
    ]
    for text in (
        setup["step"]["browser_engine"]["description"],
        setup["error"]["panel_browser_engine"],
        webview["update_unavailable"],
        webview["update_not_confirmed"],
        sidebar["appTooOldNext"],
        sidebar["appTooNewNext"],
    ):
        assert "Settings > System > Updates" in text.replace("**", "")


def test_disconnected_panels_direct_changes_to_the_panel() -> None:
    component = Path(__file__).parents[1] / "custom_components" / DOMAIN
    issues = json.loads((component / "strings.json").read_text())["issues"]
    sign_in = issues["not_signed_in"]["fix_flow"]["step"]["init"]["description"]
    certificate = issues["ha_certificate_untrusted"]["description"]
    assert "]({panel_page})" not in sign_in
    assert "read-only on another device" in certificate
    assert "own screen" in sign_in and "own screen" in certificate


def test_removal_explains_which_webview_updates_are_removed() -> None:
    component = Path(__file__).parents[1] / "custom_components" / DOMAIN
    strings = json.loads((component / "strings.json").read_text())
    removal = strings["issues"]["remove_from_panel"]["fix_flow"]
    for text in (
        removal["step"]["confirm"]["description"],
        strings["options"]["step"]["remove_app"]["description"],
    ):
        assert "1.1.0-rc2" in text and "or later" in text
