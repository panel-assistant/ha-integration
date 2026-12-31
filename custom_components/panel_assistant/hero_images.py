"""Product hero pictures for the Overview's cards, from the project's image CMS.

The image manager publishes one snapshot of every panel model's pictures at
``HERO_INDEX_URL`` and can change a model's hero at any time without a
release. Panel Assistant reads that snapshot here, server side, at most once a
day and only while someone has the Overview open; the browser then loads the
chosen picture itself. A failed read keeps the last good snapshot, and a card
with no matching hero shows Panel Assistant's own icon instead. Nothing a panel
does depends on this.

A model is matched by its Home Assistant manufacturer and model names against
the published titles: an exact name, or else the one title that contains every
word of the model name. Anything less certain gets no hero.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Callable
from typing import Any, Final

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from yarl import URL

from .const import DOMAIN
from .release import ReleaseResolutionError, _async_fetch_bounded

_LOGGER = logging.getLogger(__name__)

HERO_INDEX_URL: Final = URL(
    "https://assets.panel-assistant.io/published-images/current.json"
)
# Only pictures the image manager published are shown: content-addressed files
# on the asset host.
_PICTURE: Final = re.compile(
    r"^https://assets\.panel-assistant\.io/published-images/[0-9a-f]{64}\.(png|webp)\Z"
)
# The image manager's own limits (website worker/image-publication.js).
_MAX_INDEX_BYTES: Final = 2 * 1024 * 1024
_MAX_IMAGES: Final = 100
_MODEL_ID: Final = re.compile(r"[a-z0-9-]+/[a-z0-9-]+")
_IMAGE_ID: Final = re.compile(r"[a-z0-9-]{1,100}")
_TIMEOUT_S: Final = 15
_MAX_MODELS: Final = 500
# A good snapshot is read again after a day; a failed read is retried after three
# minutes. An open Overview asks every minute whether a read is due.
FRESH_S: Final = 24 * 3600
RETRY_S: Final = 180
CHECK_S: Final = 60
_DATA_KEY: Final = f"{DOMAIN}_hero_images"
# Sent when a read changes the pictures, so every open Overview follows.
SIGNAL_HERO_IMAGES: Final = f"{DOMAIN}_hero_images_changed"
# A model label may carry a suffix after " · ", such as the firmware version.
_SUFFIX: Final = re.compile(r"\s+·\s+.*\Z")
_WORD: Final = re.compile(r"[0-9a-z]+")


def _words(text: str) -> frozenset[str]:
    return frozenset(_WORD.findall(text.casefold()))


# What JavaScript's String.prototype.trim removes (ECMAScript WhiteSpace and
# LineTerminator), so "blank" means what it means to the publisher. Python's
# str.strip differs both ways (it keeps U+FEFF and removes U+001C to U+001F and U+0085).
_JS_SPACE: Final = (
    "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006"
    "\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
)


def _text(value: Any, limit: int, *, blank: bool = False) -> bool:
    """A string the publisher would accept: at most ``limit`` JavaScript
    (UTF-16) units long, and not blank unless allowed."""
    return (
        isinstance(value, str)
        and len(value.encode("utf-16-le", "surrogatepass")) // 2 <= limit
        and (blank or bool(value.strip(_JS_SPACE)))
    )


def _image(image: Any) -> bool:
    return (
        isinstance(image, dict)
        and isinstance(image.get("id"), str)
        and _IMAGE_ID.fullmatch(image["id"]) is not None
        and _text(image.get("alt"), 2000)
        and _text(image.get("credit"), 4000, blank=True)
        and all(
            isinstance(image.get(name), str)
            and _PICTURE.fullmatch(image[name]) is not None
            for name in ("thumb", "large")
        )
        and all(
            type(image.get(name)) is int and image[name] > 0
            for name in ("width", "height")
        )
        and (
            "icon" not in image
            or (
                isinstance(image["icon"], str)
                and _PICTURE.fullmatch(image["icon"]) is not None
            )
        )
    )


def parse_index(document: Any) -> list[dict[str, Any]]:
    """Each published model: its vendor and title words and its hero (or None).

    The snapshot is taken whole or not at all. It must be exactly what the image
    manager publishes (``worker/image-publication.js`` on the website: model id
    ``vendor/model``, a non-blank title of at most 300 characters, at most 100
    images with unique ids, non-blank alt text, a credit, both renditions on the
    asset host, positive dimensions, and a hero that is one of the model's own
    images or none, likewise its optional dark-background hero, which needs a
    hero, and the same pair of square icons, each an image with an ``icon``
    rendition on the asset host); anything else makes the read a failure
    (ValueError), so a damaged reply never replaces a good snapshot. A snapshot
    with no models is a real, empty publication.
    """
    if not isinstance(document, dict) or not isinstance(document.get("revision"), str):
        raise ValueError("not a published-images snapshot")
    models = document.get("models")
    if not isinstance(models, list) or len(models) > _MAX_MODELS:
        raise ValueError("models is not a bounded list")
    heroes: list[dict[str, Any]] = []
    model_ids: set[str] = set()
    for model in models:
        if not isinstance(model, dict):
            raise ValueError("a model is not an object")
        hero_id, dark_id, title, model_id, images = (
            model.get("heroImageId"),
            model.get("heroDarkImageId"),
            model.get("title"),
            model.get("id"),
            model.get("images"),
        )
        if not (
            isinstance(model_id, str)
            and _MODEL_ID.fullmatch(model_id) is not None
            and model_id not in model_ids
            and _text(title, 300)
            and isinstance(images, list)
            and len(images) <= _MAX_IMAGES
            and all(_image(image) for image in images)
        ):
            raise ValueError("a model is not as published")
        model_ids.add(model_id)
        image_ids = [image["id"] for image in images]
        if len(set(image_ids)) != len(image_ids):
            raise ValueError("an image id repeats")
        url: str | None = None
        dark: str | None = None
        if hero_id is not None:
            if hero_id not in image_ids:
                raise ValueError("the hero is not one of the model's images")
            url = images[image_ids.index(hero_id)]["thumb"]
        if dark_id is not None:
            if dark_id not in image_ids or hero_id is None:
                raise ValueError("the dark hero is not a second choice of own image")
            dark = images[image_ids.index(dark_id)]["thumb"]
        icons: list[str | None] = []
        for role in ("iconImageId", "iconDarkImageId"):
            icon_id = model.get(role)
            if icon_id is None:
                icons.append(None)
                continue
            if (
                icon_id not in image_ids
                or "icon" not in images[image_ids.index(icon_id)]
                or (role == "iconDarkImageId" and icons[0] is None)
            ):
                raise ValueError("an icon is not an own image with a square icon")
            icons.append(images[image_ids.index(icon_id)]["icon"])
        # A model without a hero stays listed, so it can still be the match
        # (and give no picture) rather than leave its name to a similar model.
        vendor, _, _ = model_id.partition("/")
        heroes.append(
            {
                "vendor": _words(vendor),
                "title": _words(str(title)),
                "url": url,
                "dark": dark,
                "icon": icons[0],
                "icon_dark": icons[1],
            }
        )
    return heroes


def match_model(
    heroes: list[dict[str, Any]],
    manufacturer: str | None,
    model: str | None,
    role: str = "url",
) -> tuple[bool, str | None]:
    """Whether one published model is certainly this one, and its hero (or None).

    ``role`` "dark" gives the model's dark-background hero instead, "icon" and
    "icon_dark" its square icons, or None.
    """
    if not manufacturer or not model:
        return False, None
    maker = _words(manufacturer)
    wanted = _words(_SUFFIX.sub("", model))
    if not maker or not wanted:
        return False, None
    candidates = [
        hero for hero in heroes if maker <= hero["vendor"] or maker <= hero["title"]
    ]
    # The model of exactly this name decides, even when it has no hero; only
    # without one may a single longer title that contains every word stand in.
    exact = [hero for hero in candidates if hero["title"] - maker == wanted]
    if exact:
        return (True, exact[0][role]) if len(exact) == 1 else (False, None)
    containing = [hero for hero in candidates if wanted <= hero["title"]]
    return (True, containing[0][role]) if len(containing) == 1 else (False, None)


def match_hero(
    heroes: list[dict[str, Any]],
    manufacturer: str | None,
    model: str | None,
    role: str = "url",
) -> str | None:
    """The picture for this manufacturer and model, or None when unsure."""
    return match_model(heroes, manufacturer, model, role)[1]


class HeroImages:
    """The last good published snapshot, refreshed on demand."""

    def __init__(
        self, hass: HomeAssistant, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._hass = hass
        self._clock = clock
        self._heroes: list[dict[str, Any]] = []
        self._next_read = 0.0
        self._failing = False
        self._task: asyncio.Task[None] | None = None

    def lookup(
        self, manufacturer: str | None, model: str | None, role: str = "url"
    ) -> str | None:
        return match_hero(self._heroes, manufacturer, model, role)

    def match(
        self, manufacturer: str | None, model: str | None, role: str = "url"
    ) -> tuple[bool, str | None]:
        return match_model(self._heroes, manufacturer, model, role)

    def refresh(self) -> None:
        """Read the snapshot in the background when it is due; signal a change."""
        # The read may finish eagerly, before its task is even stored here.
        busy = self._task is not None and not self._task.done()
        if busy or self._clock() < self._next_read:
            return
        self._task = self._hass.async_create_background_task(
            self._read(), f"{DOMAIN} hero images"
        )

    async def _read(self) -> None:
        try:
            body = await _async_fetch_bounded(
                async_get_clientsession(self._hass),
                HERO_INDEX_URL,
                _MAX_INDEX_BYTES,
                allow_release_redirects=False,
                headers={"Accept": "application/json"},
                total_seconds=_TIMEOUT_S,
                read_seconds=_TIMEOUT_S,
            )
            heroes = parse_index(json.loads(body))
        except (ReleaseResolutionError, RecursionError, ValueError) as err:
            self._next_read = self._clock() + RETRY_S
            if not self._failing:
                self._failing = True
                _LOGGER.debug(
                    "Panel pictures unavailable, will retry: %r", err.__cause__ or err
                )
            return
        self._failing = False
        self._next_read = self._clock() + FRESH_S
        if heroes != self._heroes:
            self._heroes = heroes
            async_dispatcher_send(self._hass, SIGNAL_HERO_IMAGES)


def hero_images(hass: HomeAssistant) -> HeroImages:
    """The one snapshot holder for this Home Assistant."""
    holder: HeroImages | None = hass.data.get(_DATA_KEY)
    if holder is None:
        holder = hass.data[_DATA_KEY] = HeroImages(hass)
    return holder
