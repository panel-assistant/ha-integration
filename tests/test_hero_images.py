"""Product hero pictures for the Overview, from the image CMS snapshot."""

from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.panel_assistant.hero_images import (
    FRESH_S,
    HERO_INDEX_URL,
    RETRY_S,
    HeroImages,
    match_hero,
    parse_index,
)


def _picture(n: int) -> str:
    return f"https://assets.panel-assistant.io/published-images/{n:064x}.png"


def _model(model_id: str, title: str, n: int, *, hero: bool = True) -> dict[str, Any]:
    image = {"id": f"img{n}", "thumb": _picture(n), "large": _picture(n + 1000)}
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


@pytest.mark.parametrize(
    "document",
    [
        None,
        [],
        {"models": "nope"},
        {"models": [None]},
        {"models": [GOOD, "x"]},
        {"models": [GOOD | {"title": None}]},
        {"models": [GOOD | {"id": 7}]},
        {"models": [GOOD | {"images": None}]},
        {"models": [GOOD | {"images": [None]}]},
        {"models": [GOOD | {"images": [{"thumb": _picture(8)}]}]},
        {"models": [GOOD | {"heroImageId": 3}]},
        {"models": [GOOD | {"heroImageId": "missing"}]},
        {
            "models": [
                GOOD
                | {"images": [{"id": "img8", "thumb": "https://example.com/x.png"}]}
            ]
        },
        {"models": [GOOD] * 501},
        {"models": [GOOD, GOOD]},
        {
            "models": [
                GOOD
                | {"images": [*GOOD["images"], {"id": "img8", "thumb": _picture(7)}]}
            ]
        },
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
        {
            "models": [
                _model("tuya/tpa10", "Tuya TPA10", 8, hero=False),
                _model("tuya/tpa10-plus", "Tuya TPA10 Plus", 13),
            ]
        }
    )
    assert match_hero(plus, "Tuya", "TPA10") is None
    assert match_hero(plus, "Tuya", "TPA10 Plus") == _picture(13)
    assert match_hero(heroes, None, "TPA10") is None
    assert parse_index({"models": []}) == []


async def test_the_snapshot_is_read_once_a_day_and_a_failed_read_keeps_the_last(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    now = [1000.0]
    holder = HeroImages(hass, clock=lambda: now[0])
    changes: list[None] = []
    aioclient_mock.get(HERO_INDEX_URL, json=SNAPSHOT)
    holder.refresh(lambda: changes.append(None))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert holder.lookup("Tuya", "TPA10") == _picture(8)
    assert len(changes) == 1
    holder.refresh(lambda: changes.append(None))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == 1, "not read again within the day"

    now[0] += FRESH_S
    aioclient_mock.clear_requests()
    aioclient_mock.get(HERO_INDEX_URL, status=503)
    holder.refresh(lambda: changes.append(None))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == 1
    assert holder.lookup("Tuya", "TPA10") == _picture(8), "the last good snapshot stays"
    assert len(changes) == 1

    # A reply that is not a snapshot is a failed read too: the last good one stays.
    now[0] += RETRY_S
    aioclient_mock.clear_requests()
    aioclient_mock.get(HERO_INDEX_URL, json={"models": [None]})
    holder.refresh(lambda: changes.append(None))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == 1
    assert holder.lookup("Tuya", "TPA10") == _picture(8)
    assert len(changes) == 1

    now[0] += RETRY_S - 1
    holder.refresh(lambda: changes.append(None))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == 1, "a failed read waits an hour"
