"""A profile's ordered renderer list, and the engine Panel Assistant comes to."""

from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant.profile_convergence import (
    follow_target_supported,
)
from custom_components.panel_assistant.renderer_order import (
    DEFAULT_ORDER,
    NO_BUILD,
    choose_renderer,
    parse_profile_renderers,
    resolve_renderers,
)
from custom_components.panel_assistant.webview import parse_webview

from .test_modern_frontend_floor import _status_attributes

PROFILES = (
    Path(__file__).parents[1] / "custom_components/panel_assistant/device_profiles"
)


def _profile(renderers: str) -> str:
    return f"schema: 2\nprovisioning:\n  software:\n    renderers: {renderers}\n"


def _webview(
    reason: str = "current",
    renderer: dict[str, Any] | None = None,
    transaction: dict[str, Any] | None = None,
    profile_id: str | None = None,
    engine_version: str = "83.0.4103.120",
) -> Any:
    """A panel's WebView, too old for the dashboard unless a newer one is named."""
    return parse_webview(
        {
            "renderer": renderer,
            "schema": 1,
            "supported": True,
            "eligible": False,
            "reason": reason,
            "profile_id": profile_id,
            "provider": {
                "package": "com.android.webview",
                "engine_version": engine_version,
            },
            "candidate": None,
            "transaction": transaction,
        }
    )


@pytest.mark.parametrize(
    ("document", "order"),
    [
        (_profile("[webview, gecko]"), ("webview", "gecko")),
        (_profile("[gecko, webview]"), ("gecko", "webview")),
        (_profile("[gecko]"), ("gecko",)),
        # Anything that is not a clean list of known engines is the old behaviour.
        (_profile("[]"), DEFAULT_ORDER),
        (_profile("gecko"), DEFAULT_ORDER),
        (_profile("[webview, cefrium]"), DEFAULT_ORDER),
        (_profile("[gecko, gecko]"), DEFAULT_ORDER),
        (_profile("[1, 2]"), DEFAULT_ORDER),
        ("schema: 2\nprovisioning:\n  software: {}\n", DEFAULT_ORDER),
        ("schema: 2\n", DEFAULT_ORDER),
        ("- not a profile\n", DEFAULT_ORDER),
        ("{unclosed", DEFAULT_ORDER),
    ],
)
def test_a_profile_names_its_renderers_in_order_or_means_the_webview(
    document: str, order: tuple[str, ...]
) -> None:
    assert parse_profile_renderers(document) == order


def test_supplied_profiles_carry_the_measured_orders_and_the_rest_name_none() -> None:
    declared = {
        path.stem: resolve_renderers(None, None, path.stem)
        for path in sorted(PROFILES.glob("*.yaml"))
        if "renderers:" in path.read_text()
    }
    assert declared == {
        "amazon-fire-hd-10-trona": ("gecko", "webview"),
        "meta-portal-10-gen1": ("webview", "gecko"),
        "meta-portal-10-gen2": ("webview", "gecko"),
        "nspanel-pro": ("webview", "gecko"),
        "shelly-wall-display-x2i": ("webview", "gecko"),
        "tpa10": ("webview", "gecko"),
    }
    assert resolve_renderers(None, None, "generic") == DEFAULT_ORDER
    assert resolve_renderers(None, None, "no-such-profile") == DEFAULT_ORDER
    assert resolve_renderers(None, None, None) == DEFAULT_ORDER


@pytest.mark.parametrize("reason", ["current", "no_candidate", "play_managed"])
def test_a_webview_that_is_as_good_as_it_gets_is_chosen_first(reason: str) -> None:
    choice = choose_renderer(("webview", "gecko"), _webview(reason))
    assert (choice.chosen, choice.passed_over) == ("webview", ())


@pytest.mark.parametrize(
    "reason",
    [
        "insufficient_storage",
        "no_install_route",
        "unsupported_install_class",
        "unsupported_sdk",
        "unsupported_abi",
        "different_provider",
        "signer_mismatch",
    ],
)
def test_a_refused_webview_update_falls_through_to_the_next_engine(reason: str) -> None:
    running_gecko = _webview(reason, {"engine": "gecko", "version": "162.0"})
    choice = choose_renderer(("webview", "gecko"), running_gecko)
    assert (choice.chosen, choice.passed_over) == ("gecko", (("webview", reason),))
    # With no GeckoView build on the panel there is nothing to fall to, so the
    # panel keeps the WebView it has and both causes are named.
    choice = choose_renderer(("webview", "gecko"), _webview(reason))
    assert choice.chosen == "webview"
    assert choice.passed_over == (("webview", reason), ("gecko", NO_BUILD))


def test_an_update_that_can_still_run_keeps_the_webview() -> None:
    # A reason a Retry can change, and a running update, are not refusals.
    for status in (
        _webview("unknown_version"),
        _webview(
            "insufficient_storage",
            transaction={
                "state": "downloading",
                "reason": None,
                "request_id": "r",
                "candidate_sha256": "0" * 64,
            },
        ),
    ):
        assert not status.refused
        choice = choose_renderer(("webview", "gecko"), status)
        assert (choice.chosen, choice.passed_over) == ("webview", ())


def test_gecko_first_is_chosen_only_where_a_geckoview_build_runs() -> None:
    order = ("gecko", "webview")
    running = _webview(renderer={"engine": "gecko", "version": "162.0"})
    assert choose_renderer(order, running).chosen == "gecko"
    choice = choose_renderer(order, _webview())
    assert (choice.chosen, choice.passed_over) == ("webview", (("gecko", NO_BUILD),))


def test_a_profile_without_a_list_behaves_as_before() -> None:
    for status in (_webview(), _webview("signer_mismatch")):
        assert choose_renderer(DEFAULT_ORDER, status).chosen == "webview"


async def test_the_status_sensor_shows_the_order_and_the_choice(
    hass: HomeAssistant,
) -> None:
    attributes = await _status_attributes(hass, "138.0.7204.63")
    # The shared fixture panel names no profile, so it has the old behaviour.
    assert attributes["renderer_order"] == ["webview"]
    assert attributes["renderer_choice"] == "webview"
    assert attributes["renderer_passed_over"] == {}


async def test_the_status_sensor_reads_the_order_from_the_panel_profile(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "tests.test_modern_frontend_floor._webview",
        lambda *_: _webview("signer_mismatch", profile_id="tpa10"),
    )
    attributes = await _status_attributes(hass, None)
    assert attributes["renderer_order"] == ["webview", "gecko"]
    assert attributes["renderer_choice"] == "webview"
    assert attributes["renderer_passed_over"] == {
        "webview": "signer_mismatch",
        "gecko": "no_build",
    }


@pytest.mark.parametrize(
    ("code", "bundled", "listed", "supported"),
    [
        (93280, False, True, True),
        (93279, False, True, False),
        (None, False, True, False),
        # The panel's own build already ships this exact revision.
        (93279, True, True, True),
        # A profile without a list goes to any build, as before.
        (93279, False, False, True),
    ],
)
def test_a_profile_with_a_list_goes_only_to_a_build_that_reads_it(
    code: int | None, bundled: bool, listed: bool, supported: bool
) -> None:
    ref = {"id": "nspanel-pro", "revision": "a" * 64}
    catalog = {
        "profiles": [{"ref": ref, "origin": "bundled", "compatible": True}]
        if bundled
        else []
    }
    document = (
        PROFILES / ("nspanel-pro.yaml" if listed else "generic.yaml")
    ).read_text()
    assert (
        follow_target_supported(
            catalog,
            ref,
            "supplied",
            intent_yaml=document,
            app_version="1.1.0-rc1",
            app_version_code=code,
        )
        is supported
    )


def test_tpa10_launch_options_profile_waits_for_rc2_core() -> None:
    ref = {"id": "tpa10", "revision": "b" * 64}
    document = (PROFILES / "tpa10.yaml").read_text()
    assert (
        follow_target_supported(
            {"profiles": []},
            ref,
            "supplied",
            intent_yaml=document,
            app_version="1.1.0-rc1",
            app_version_code=93280,
        )
        is False
    )
    assert (
        follow_target_supported(
            {"profiles": []},
            ref,
            "supplied",
            intent_yaml=document,
            app_version="1.1.0-rc2",
            app_version_code=93434,
        )
        is True
    )
