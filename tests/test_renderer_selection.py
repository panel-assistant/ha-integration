"""Installation policy on an authenticated version and a panel's persisted pin."""

from dataclasses import replace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN, PROTOCOL_MIN
from custom_components.panel_assistant.renderer_order import select_renderer_build
from custom_components.panel_assistant.renderer_preference import (
    renderer_preference,
    set_renderer_preference,
)

from .test_build_feed import _download_build
from .test_renderer_order import _webview

ORDER = ("gecko", "webview")
ARM = ("arm64-v8a", "armeabi-v7a")


def test_panel_pin_persists_until_cleared(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data={"address": "panel.local"})
    entry.add_to_hass(hass)
    set_renderer_preference(hass, entry, "gecko", ORDER)
    with pytest.raises(ValueError):
        set_renderer_preference(hass, entry, "other", ORDER)
    assert renderer_preference(entry) == "gecko"
    selected, choice = select_renderer_build(
        _download_build(), ("webview",), preference=renderer_preference(entry)
    )
    assert selected is None
    assert choice.blocked_reason == "outside_profile"
    set_renderer_preference(hass, entry, "automatic", ORDER)
    assert renderer_preference(entry) == "automatic"
    assert entry.data == {"address": "panel.local"}


def test_running_engine_cannot_substitute_for_missing_build() -> None:
    build = _download_build()
    selected, choice = select_renderer_build(
        build,
        ORDER,
        status=_webview(renderer={"engine": "gecko", "version": "162.0"}),
        preference="gecko",
    )
    assert selected is None
    assert choice.blocked_reason == "no_build"


def test_ordered_abi_and_exact_space_with_reserve() -> None:
    big = _download_build(
        renderer="gecko",
        abi=ARM[0],
        apk_size=220_000_000,
        protocol_min=PROTOCOL_MIN,
        protocol_max=PROTOCOL_MIN,
    )
    small = replace(big, abi=ARM[1], apk_size=178_000_000)
    build = _download_build(variants=(small, big))
    for space, expected in (
        (440_000_100, big),
        (440_000_099, small),
        (356_000_100, small),
        (356_000_099, build),
    ):
        selected, _ = select_renderer_build(
            build, ORDER, abis=ARM, sdk=26, available_bytes=space, reserve_bytes=100
        )
        assert selected is expected


@pytest.mark.parametrize(
    ("abis", "sdk", "space", "protocol", "reason"),
    [
        ((), 26, 100, PROTOCOL_MIN, "unsupported_abi"),
        (ARM, 25, 100, PROTOCOL_MIN, "unsupported_sdk"),
        (ARM, 26, None, PROTOCOL_MIN, "unknown_storage"),
        (ARM, 26, 99, PROTOCOL_MIN, "insufficient_storage"),
        (ARM, 26, 100, 999, "unsupported_protocol"),
    ],
)
def test_only_automatic_falls_back(
    abis: tuple[str, ...], sdk: int, space: int | None, protocol: int, reason: str
) -> None:
    variant = _download_build(
        renderer="gecko",
        abi=ARM[0],
        apk_size=50,
        protocol_min=protocol,
        protocol_max=protocol,
    )
    build = _download_build(variants=(variant,))
    for pin in ("gecko", "automatic"):
        selected, choice = select_renderer_build(
            build, ORDER, preference=pin, sdk=sdk, abis=abis, available_bytes=space
        )
        assert selected is (None if pin == "gecko" else build)
        assert choice.passed_over == (("gecko", reason),)


@pytest.mark.parametrize("engine_version", ["83.0.4103.120", "141.0.7390.122"])
def test_choosing_webview_keeps_the_ordinary_app_and_its_updates(
    engine_version: str,
) -> None:
    """The panel has its WebView whatever update of it was refused."""
    build = _download_build()
    selected, choice = select_renderer_build(
        build,
        ORDER,
        preference="webview",
        status=_webview("signer_mismatch", engine_version=engine_version),
    )
    assert selected is build
    assert (choice.chosen, choice.blocked_reason) == ("webview", None)


@pytest.mark.parametrize(
    ("engine_version", "blocked"),
    [
        ("83.0.4103.120", "signer_mismatch"),
        (None, "signer_mismatch"),
        ("141.0.7390.122", None),
    ],
)
def test_choosing_webview_never_takes_away_the_only_engine_that_works(
    engine_version: str | None, blocked: str | None
) -> None:
    build = _download_build()
    selected, choice = select_renderer_build(
        build,
        ORDER,
        preference="webview",
        status=_webview(
            "signer_mismatch",
            {"engine": "gecko", "version": "162.0"},
            engine_version=engine_version,
        ),
    )
    assert selected is (None if blocked else build)
    assert choice.blocked_reason == blocked
