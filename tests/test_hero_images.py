"""Product hero pictures for the Overview, from the image CMS snapshot."""

import asyncio
import json
import logging
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.panel_assistant import hero_images
from custom_components.panel_assistant.hero_images import (
    FRESH_S,
    HERO_INDEX_URL,
    RETRY_S,
    SIGNAL_HERO_IMAGES,
    HeroImages,
    match_hero,
    parse_index,
)


def _picture(n: int) -> str:
    return f"https://assets.panel-assistant.io/published-images/{n:064x}.png"


def _model(model_id: str, title: str, n: int, *, hero: bool = True) -> dict[str, Any]:
    image = {
        "id": f"img{n}",
        "alt": title,
        "credit": "",
        "thumb": _picture(n),
        "large": _picture(n + 1000),
        "width": 800,
        "height": 600,
    }
    return {
        "id": model_id,
        "title": title,
        "heroImageId": f"img{n}" if hero else None,
        "images": [image],
    }


SNAPSHOT: dict[str, Any] = {
    "revision": "r1",
    "models": [
        _model("sonoff/nspanel-pro-86p", "Sonoff NSPanel Pro 86P", 1),
        _model("sonoff/nspanel-pro-120p", "Sonoff NSPanel Pro 120P", 2),
        _model("sonoff/nspanel-pro-gen2-86", "Sonoff NSPanel Pro Gen2 86", 3),
        _model("shelly/wall-display-x2i", "Shelly Wall Display X2i", 4),
        _model("shelly/wall-display-xl", "Shelly Wall Display XL", 5),
        _model("shelly/wall-display", "Shelly Wall Display (original)", 6),
        _model("electron/wf1589t", "Electron WF1589T", 7),
        _model("tuya/tpa10", "Tuya TPA10", 8),
        _model("tuya/t6e", "Tuya T6E", 9, hero=False),
        _model("meta/portal-mini", "Meta Portal Mini", 10),
        _model("meta/portal-gen1", "Meta Portal (1st gen) and Portal+ (1st gen)", 11),
    ],
}


GOOD = _model("tuya/tpa10", "Tuya TPA10", 8)
IMAGE = GOOD["images"][0]


# The same model with a second picture for dark backgrounds.
DARK = GOOD | {
    "images": [IMAGE, IMAGE | {"id": "img20", "thumb": _picture(20)}],
    "heroDarkImageId": "img20",
}


def _snap(*models: Any) -> dict[str, Any]:
    return {"revision": "r", "models": list(models)}


def _with_image(**changes: Any) -> dict[str, Any]:
    return GOOD | {"images": [IMAGE | changes]}


# Each case breaks one rule of the image manager's publication contract
# (website worker/image-publication.js); every one is a failed read.
@pytest.mark.parametrize(
    "document",
    [
        None,
        [],
        {"models": []},
        {"revision": 1, "models": []},
        _snap() | {"models": "nope"},
        _snap(None),
        _snap(GOOD, "x"),
        _snap(*[GOOD] * 501),
        _snap(GOOD | {"id": 7}),
        _snap(GOOD | {"id": "Tuya/TPA10"}),
        _snap(GOOD | {"id": "tpa10"}),
        _snap(GOOD, GOOD),
        _snap(GOOD | {"title": None}),
        _snap(GOOD | {"title": "   "}),
        _snap(GOOD | {"title": "\ufeff\u00a0\u3000"}),
        _snap(GOOD | {"title": "\U0001f600" * 151}),
        _snap(GOOD | {"title": "x" * 301}),
        _snap(GOOD | {"images": None}),
        _snap(GOOD | {"images": [IMAGE] * 101}),
        _snap(GOOD | {"images": [None]}),
        _snap(GOOD | {"images": [IMAGE, IMAGE | {"thumb": _picture(7)}]}),
        _snap(_with_image(id=None)),
        _snap(_with_image(id="Img8")),
        _snap(_with_image(alt=" ")),
        _snap(_with_image(alt=None)),
        _snap(_with_image(credit=None)),
        _snap(_with_image(thumb="https://example.com/x.png")),
        _snap(_with_image(large=None)),
        _snap(_with_image(width=0)),
        _snap(_with_image(height="600")),
        _snap(_with_image(width=True)),
        _snap(GOOD | {"heroImageId": 3}),
        _snap(GOOD | {"heroImageId": "missing"}),
        _snap(DARK | {"heroDarkImageId": 3}),
        _snap(DARK | {"heroDarkImageId": "missing"}),
        _snap(DARK | {"heroImageId": None}),
    ],
)
def test_anything_but_a_published_snapshot_is_a_failed_read(document: Any) -> None:
    with pytest.raises(ValueError):
        parse_index(document)


def test_a_model_gets_its_hero_only_when_the_match_is_certain() -> None:
    heroes = parse_index(SNAPSHOT)
    assert match_hero(heroes, "Sonoff", "NSPanel 86P · fw 3.5.1") == _picture(1)
    assert match_hero(heroes, "Sonoff", "NSPanel 120P") == _picture(2)
    assert match_hero(heroes, "Shelly", "Wall Display X2i") == _picture(4)
    assert match_hero(heroes, "Electron", "WF1589T") == _picture(7)
    assert match_hero(heroes, "Tuya", "TPA10") == _picture(8)
    # Several Shelly and Meta models share these words: no guess.
    assert match_hero(heroes, "Shelly", "Wall Display") is None
    assert match_hero(heroes, "Meta", "Portal") is None
    # Another maker's model, a model with no hero, a picture off the asset host.
    assert match_hero(heroes, "ZHICAI", "SMT1019") is None
    assert match_hero(heroes, "Tuya", "T6E") is None
    # The model of exactly this name has no hero: no picture, not a similar model's.
    plus = parse_index(
        _snap(
            _model("tuya/tpa10", "Tuya TPA10", 8, hero=False),
            _model("tuya/tpa10-plus", "Tuya TPA10 Plus", 13),
        )
    )
    assert match_hero(plus, "Tuya", "TPA10") is None
    assert match_hero(plus, "Tuya", "TPA10 Plus") == _picture(13)
    assert match_hero(heroes, None, "TPA10") is None
    assert parse_index(_snap()) == []
    assert parse_index(_snap(GOOD | {"heroImageId": None})) == [
        {
            "vendor": {"tuya"},
            "title": {"tuya", "tpa10"},
            "url": None,
            "dark": None,
            "icon": None,
            "icon_dark": None,
        }
    ]
    assert parse_index(_snap(_with_image(credit="")))
    # A dark-background hero is the dark choice; the hero stays the default.
    dark = parse_index(_snap(DARK))
    assert match_hero(dark, "Tuya", "TPA10") == _picture(8)
    assert match_hero(dark, "Tuya", "TPA10", "dark") == _picture(20)
    assert match_hero(heroes, "Tuya", "TPA10", "dark") is None
    assert parse_index(_snap(DARK | {"heroDarkImageId": None}))[0]["dark"] is None
    # Blank and length as JavaScript reads them: U+001C is not white space there,
    # and 150 astral characters are 300 UTF-16 units.
    assert parse_index(_snap(GOOD | {"title": "\x1c"}))
    assert parse_index(_snap(GOOD | {"title": "\U0001f600" * 150}))


async def test_the_snapshot_is_read_once_a_day_and_a_failed_read_keeps_the_last(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger=hero_images.__name__)
    now = [1000.0]
    holder = HeroImages(hass, clock=lambda: now[0])
    changes: list[None] = []
    async_dispatcher_connect(hass, SIGNAL_HERO_IMAGES, lambda: changes.append(None))
    aioclient_mock.get(HERO_INDEX_URL, json=SNAPSHOT)
    holder.refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert holder.lookup("Tuya", "TPA10") == _picture(8)
    assert len(changes) == 1
    holder.refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == 1, "not read again within the day"

    now[0] += FRESH_S
    aioclient_mock.clear_requests()
    aioclient_mock.get(HERO_INDEX_URL, status=503)
    holder.refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == 1
    assert holder.lookup("Tuya", "TPA10") == _picture(8), "the last good snapshot stays"
    assert len(changes) == 1

    # A reply that is not a snapshot is a failed read too: the last good one stays.
    now[0] += RETRY_S
    aioclient_mock.clear_requests()
    aioclient_mock.get(HERO_INDEX_URL, json=_snap(None))
    holder.refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == 1
    assert holder.lookup("Tuya", "TPA10") == _picture(8)
    assert len(changes) == 1

    now[0] += RETRY_S - 1
    holder.refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == 1, "a failed read waits before it is retried"
    # Two failures in a row are one debug line.
    [record] = [r for r in caplog.records if r.name == hero_images.__name__]
    assert record.levelno == logging.DEBUG
    assert "HTTP 503" in record.getMessage()


async def test_a_snapshot_that_arrives_in_pieces_is_read_to_its_end(
    hass: HomeAssistant, socket_enabled: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real server sends the list in pieces; the size limit covers their sum."""
    now = [1000.0]
    whole = json.dumps(SNAPSHOT).encode()
    third = len(whole) // 3
    pieces = [whole[:third], whole[third : 2 * third], whole[2 * third :]]

    async def serve(request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse()
        await response.prepare(request)
        for piece in pieces:
            await response.write(piece)
            # Long enough for the reader to see this piece on its own.
            await asyncio.sleep(0.05)
        return response

    app = web.Application()
    app.router.add_get("/current.json", serve)
    async with TestServer(app, host="127.0.0.1") as server:
        monkeypatch.setattr(
            hero_images, "HERO_INDEX_URL", server.make_url("/current.json")
        )
        holder = HeroImages(hass, clock=lambda: now[0])
        holder.refresh()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert holder.lookup("Tuya", "TPA10") == _picture(8)

        # Valid JSON for another picture, but padded past the limit: refused.
        other = GOOD | {"images": [IMAGE | {"thumb": _picture(9)}]}
        pieces[:] = [json.dumps(_snap(other)).encode(), *[b" " * 1024 * 1024] * 2]
        now[0] += FRESH_S
        holder.refresh()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert holder.lookup("Tuya", "TPA10") == _picture(8)

        # The same list without the padding is taken.
        del pieces[1:]
        now[0] += RETRY_S
        holder.refresh()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert holder.lookup("Tuya", "TPA10") == _picture(9)


# The same model with square icons: its own image on light backgrounds, another on dark.
ICONS = GOOD | {
    "images": [
        IMAGE | {"icon": _picture(30)},
        IMAGE | {"id": "img21", "thumb": _picture(21), "icon": _picture(31)},
    ],
    "iconImageId": "img8",
    "iconDarkImageId": "img21",
}


def test_icons_are_parsed_and_checked_like_heroes() -> None:
    icons = parse_index(_snap(ICONS))
    assert match_hero(icons, "Tuya", "TPA10") == _picture(8)
    assert match_hero(icons, "Tuya", "TPA10", "icon") == _picture(30)
    assert match_hero(icons, "Tuya", "TPA10", "icon_dark") == _picture(31)
    single = parse_index(_snap(ICONS | {"iconDarkImageId": None}))
    assert match_hero(single, "Tuya", "TPA10", "icon_dark") is None
    # An older snapshot has no icons; an image may carry an icon it is not using.
    assert match_hero(parse_index(SNAPSHOT), "Tuya", "TPA10", "icon") is None
    assert parse_index(_snap(ICONS | {"iconImageId": None, "iconDarkImageId": None}))
    for broken in (
        ICONS | {"iconImageId": "missing"},
        ICONS | {"iconImageId": None},
        ICONS | {"images": [IMAGE, ICONS["images"][1]]},
        ICONS
        | {
            "images": [
                IMAGE | {"icon": "https://example.com/x.png"},
                ICONS["images"][1],
            ]
        },
        ICONS | {"images": [IMAGE | {"icon": None}, ICONS["images"][1]]},
    ):
        with pytest.raises(ValueError):
            parse_index(_snap(broken))
