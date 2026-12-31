"""Which panels an app update moves to the app with its own browser engine.

Only a panel whose WebView is too old for the dashboard and refused its update,
and that one at once: also when its app is a 1.0, which reports its free storage
only in its storage check.
"""

from __future__ import annotations

import json
from dataclasses import replace
from hashlib import sha256
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant.renderer_preference import (
    set_renderer_preference,
)
from custom_components.panel_assistant.status import parse_status_response

from .test_feed_update import _feed_data
from .test_offer_follows_inputs import (  # noqa: F401 - panels is a fixture
    A,
    Panels,
    _release,
    _storage,
    panels,
)
from .test_renderer_order import _webview

MIB = 1024 * 1024
SIZE = 220 * MIB
RESERVE = 500 * MIB
# The app's own rule for the install route that needs the most room.
ROOM = 5 * SIZE + RESERVE
OLD, BLANK, GOOD = "83.0.4103.120", "107.0.5304.105", "141.0.7390.122"
ORDINARY, OWN_ENGINE = ("1.1.0", "webview"), ("1.1.0", "gecko")


def _new_app() -> Any:
    ordinary = _release("1.1.0", 93500)
    assert ordinary.descriptor is not None
    digest = sha256(b"own engine").hexdigest()
    own_engine = replace(
        ordinary,
        renderer="gecko",
        abi="armeabi-v7a",
        apk_name="app-gecko.apk",
        apk_url="https://github.com/app-gecko.apk",
        sha256=digest,
        descriptor=replace(ordinary.descriptor, apk_size=SIZE, apk_sha256=digest),
    )
    return replace(ordinary, variants=(own_engine,))


def _refusing_webview(
    engine_version: str | None, reason: str = "signer_mismatch", **changes: Any
) -> Any:
    """The package of a replaced WebView can still name the old one's version."""
    return replace(
        _webview(reason, profile_id="nspanel-pro"),
        provider_engine_version=engine_version,
        provider_version=OLD,
        android_sdk=30,
        supported_abis=("armeabi-v7a",),
        **changes,
    )


async def _runs(panels: Panels, version: str, code: int, **status: Any) -> None:  # noqa: F811
    await panels.panel_reports(
        health={"version": version, "version_code": code}, **status
    )


@pytest.fixture
async def on_1_0(panels: Panels) -> Panels:  # noqa: F811
    """Panel A on a 1.0 app with a too-old WebView, and app 1.1.0 released."""
    await panels.feed_answers(replace(_feed_data(), builds=()))
    await panels.releases_found(_new_app())
    await _runs(
        panels,
        "1.0.13",
        90000,
        storage_usage=None,
        storage_health={
            "state": "healthy",
            "usable_bytes": ROOM,
            "total_bytes": 10_000 * MIB,
        },
        webview=_refusing_webview(OLD),
    )
    return panels


@pytest.mark.parametrize("engine_version", [OLD, BLANK])
@pytest.mark.parametrize("reason", ["signer_mismatch", "insufficient_storage"])
async def test_a_panel_on_a_1_0_app_gets_the_app_with_its_own_engine_at_once(
    on_1_0: Panels, engine_version: str, reason: str
) -> None:
    await on_1_0.panel_reports(webview=_refusing_webview(engine_version, reason))
    assert on_1_0.offered() == OWN_ENGINE

    # The update runs, and nothing is offered over it.
    await _runs(
        on_1_0,
        "1.1.0",
        93500,
        storage_usage=_storage(ROOM),
        webview=_refusing_webview(engine_version, reason, renderer_engine="gecko"),
    )
    assert on_1_0.offered() is None


async def test_the_ordinary_app_is_not_followed_by_a_second_one_of_the_same_version(
    on_1_0: Panels,
) -> None:
    """Why the first update must be the right one: this waits for a release."""
    await _runs(on_1_0, "1.1.0", 93500, storage_usage=_storage(ROOM))
    assert on_1_0.offered() is None


@pytest.mark.parametrize(
    "storage_health",
    [
        {"state": "healthy", "usable_bytes": ROOM - 1, "total_bytes": 10_000 * MIB},
        {"state": "unknown", "usable_bytes": None, "total_bytes": None},
        {"state": "healthy", "usable_bytes": ROOM, "total_bytes": None},
        None,
    ],
    ids=["no_room", "not_checked_yet", "size_unknown", "not_reported"],
)
async def test_a_1_0_app_without_proven_room_gets_the_ordinary_app(
    on_1_0: Panels, storage_health: dict[str, Any] | None
) -> None:
    """The panel stays usable, and its update is never held back for room."""
    await on_1_0.panel_reports(storage_health=storage_health)
    assert on_1_0.offered() == ORDINARY


async def test_a_small_panel_keeps_a_tenth_of_its_storage_free(
    on_1_0: Panels,
) -> None:
    health = {"state": "healthy", "total_bytes": 3_000 * MIB}
    for free, expected in (
        (5 * SIZE + 300 * MIB, OWN_ENGINE),
        (5 * SIZE + 300 * MIB - 1, ORDINARY),
    ):
        await on_1_0.panel_reports(storage_health={**health, "usable_bytes": free})
        assert on_1_0.offered() == expected


async def test_the_room_a_1_0_app_reported_expires_with_its_installation(
    on_1_0: Panels,
) -> None:
    on_1_0.coordinator().async_installation_changed()
    assert on_1_0.offered() == ORDINARY


@pytest.mark.parametrize("engine_version", [GOOD, "110.0.5481.65", None])
@pytest.mark.parametrize(
    "reason", ["signer_mismatch", "insufficient_storage", "different_provider"]
)
@pytest.mark.parametrize("version", ["1.0.13", "1.1.0-rc1"])
async def test_a_webview_that_shows_the_dashboard_keeps_the_ordinary_app(
    on_1_0: Panels, version: str, engine_version: str | None, reason: str
) -> None:
    """Whatever update it refused, and also when its version could not be read."""
    await _runs(
        on_1_0,
        version,
        90000,
        storage_usage=None if version == "1.0.13" else _storage(ROOM),
        webview=_refusing_webview(engine_version, reason),
    )
    assert on_1_0.offered() == ORDINARY


@pytest.mark.parametrize("engine_version", [OLD, GOOD, None])
@pytest.mark.parametrize(
    ("reason", "eligible"),
    [
        ("signer_mismatch", False),
        ("current", False),
        ("no_candidate", False),
        ("version_unknown", False),
        (None, True),
    ],
)
async def test_a_panel_on_its_own_engine_stays_on_it(
    on_1_0: Panels, engine_version: str | None, reason: str, eligible: bool
) -> None:
    await _runs(
        on_1_0,
        "1.1.0-rc1",
        93000,
        storage_usage=_storage(ROOM),
        webview=_refusing_webview(
            engine_version, reason, renderer_engine="gecko", eligible=eligible
        ),
    )
    assert on_1_0.offered() == OWN_ENGINE


@pytest.mark.parametrize(
    ("engine_version", "offered", "blocked"),
    [
        (OLD, None, "insufficient_storage"),
        (None, None, "insufficient_storage"),
        (GOOD, ORDINARY, None),
    ],
)
async def test_a_panel_without_room_for_its_own_engine_never_loses_its_dashboard(
    on_1_0: Panels, engine_version: str | None, offered: Any, blocked: str | None
) -> None:
    """Its update waits for room, unless its WebView shows the dashboard too."""
    webview = _refusing_webview(engine_version, renderer_engine="gecko")
    full = replace(_storage(ROOM), max_app_update_bytes=SIZE - 1)
    await _runs(on_1_0, "1.1.0-rc2", 93400, storage_usage=full, webview=webview)
    assert on_1_0.offered() == offered
    choice = on_1_0.entity().offered_choice()
    assert choice is not None
    assert choice.blocked_reason == blocked
    await on_1_0.panel_reports(storage_usage=replace(full, max_app_update_bytes=SIZE))
    assert on_1_0.offered() == OWN_ENGINE


async def test_the_offer_holds_while_a_restarted_app_has_not_measured_its_storage(
    on_1_0: Panels,
) -> None:
    free = 4 * SIZE + RESERVE
    await _runs(
        on_1_0,
        "1.1.0-rc2",
        93400,
        storage_usage=replace(_storage(free), max_app_update_bytes=SIZE - 1),
        storage_health={
            "state": "healthy",
            "usable_bytes": free,
            "total_bytes": 10_000 * MIB,
        },
    )
    assert on_1_0.offered() == ORDINARY
    await on_1_0.panel_reports(storage_usage=None)
    assert on_1_0.offered() == ORDINARY


@pytest.mark.parametrize(
    ("free", "expected"), [(ROOM, OWN_ENGINE), (ROOM - 1, ORDINARY)]
)
async def test_an_app_that_reports_no_limit_is_judged_by_the_same_rule(
    on_1_0: Panels, free: int, expected: Any
) -> None:
    """As 1.1.0-rc1 does, and a later app while an install runs."""
    await _runs(on_1_0, "1.1.0-rc1", 93000, storage_usage=_storage(free))
    assert on_1_0.offered() == expected


@pytest.mark.parametrize(
    ("outcome", "expected"),
    [("bridge_unavailable", OWN_ENGINE), ("transport_failed", ORDINARY)],
)
async def test_a_panel_without_a_working_webview_gets_its_own_engine(
    on_1_0: Panels, outcome: str, expected: Any
) -> None:
    """Its version can never be read; the app says that no dashboard can open."""
    status = parse_status_response(
        json.dumps(
            {
                "warnings": [],
                "capabilities": [],
                "renderer": {"mode": "builtin", "state": "blocked", "outcome": outcome},
                "webview": {
                    "schema": 1,
                    "supported": True,
                    "eligible": False,
                    "reason": "different_provider",
                    "profile_id": "nspanel-pro",
                    "android_sdk": 30,
                    "supported_abis": ["armeabi-v7a"],
                    "provider": {"package": None, "engine_version": None},
                    "candidate": None,
                    "transaction": None,
                },
            }
        )
    )
    await on_1_0.panel_reports(webview=status.webview)
    assert on_1_0.offered() == expected


async def test_the_owners_webview_is_respected_on_a_1_0_app(
    hass: HomeAssistant, on_1_0: Panels
) -> None:
    entry = hass.config_entries.async_get_entry(A)
    assert entry is not None
    set_renderer_preference(hass, entry, "webview", ("webview", "gecko"))
    await on_1_0.settle()
    assert on_1_0.offered() == ORDINARY
