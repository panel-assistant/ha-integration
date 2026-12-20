"""Property tests for the pure rules in ``panel_assistant.hero_images``.

Covers the published-images snapshot parser (``parse_index``: acceptance of a
well-formed snapshot, whole-or-nothing refusal of damaged ones, hero and icon
selection, the JavaScript-length text rule) and the model matcher
(``match_model`` and ``match_hero``).
"""

from __future__ import annotations

import copy
from typing import Any

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from custom_components.panel_assistant.hero_images import (
    match_hero,
    match_model,
    parse_index,
)

_SLUG = st.text("abcdefghij0123456789-", min_size=1, max_size=8)
_HEX = st.text("0123456789abcdef", min_size=64, max_size=64)
_WORDS = st.text("abcdefgh0123 ", min_size=1, max_size=12).filter(
    lambda s: s.strip() != ""
)


def _url(digest: str, ext: str) -> str:
    return f"https://assets.panel-assistant.io/published-images/{digest}.{ext}"


@st.composite
def _images(draw: st.DrawFn) -> list[dict[str, Any]]:
    ids = draw(st.lists(_SLUG, min_size=0, max_size=4, unique=True))
    images = []
    for image_id in ids:
        image: dict[str, Any] = {
            "id": image_id,
            "alt": draw(_WORDS),
            "credit": draw(st.text(max_size=10)),
            "thumb": _url(draw(_HEX), draw(st.sampled_from(["png", "webp"]))),
            "large": _url(draw(_HEX), draw(st.sampled_from(["png", "webp"]))),
            "width": draw(st.integers(1, 5000)),
            "height": draw(st.integers(1, 5000)),
        }
        if draw(st.booleans()):
            image["icon"] = _url(draw(_HEX), "png")
        images.append(image)
    return images


@st.composite
def _model(draw: st.DrawFn, model_id: str) -> dict[str, Any]:
    images = draw(_images())
    ids = [image["id"] for image in images]
    with_icon = [image["id"] for image in images if "icon" in image]
    hero = draw(st.sampled_from([None, *ids]))
    dark = draw(st.sampled_from([None, *ids])) if hero is not None else None
    icon = draw(st.sampled_from([None, *with_icon]))
    icon_dark = draw(st.sampled_from([None, *with_icon])) if icon else None
    return {
        "id": model_id,
        "title": draw(_WORDS),
        "images": images,
        "heroImageId": hero,
        "heroDarkImageId": dark,
        "iconImageId": icon,
        "iconDarkImageId": icon_dark,
    }


@st.composite
def snapshots(draw: st.DrawFn) -> dict[str, Any]:
    ids = draw(st.lists(st.tuples(_SLUG, _SLUG), max_size=4, unique=True))
    unique_ids = list(dict.fromkeys(f"{v}/{m}" for v, m in ids))
    models = [draw(_model(model_id)) for model_id in unique_ids]
    return {"revision": draw(st.text(max_size=5)), "models": models}


def _by_id(image_list: list[dict[str, Any]], image_id: str) -> dict[str, Any]:
    return next(image for image in image_list if image["id"] == image_id)


@given(snapshots())
def test_valid_snapshot_is_accepted_with_chosen_pictures(doc: dict[str, Any]) -> None:
    """A well-formed snapshot parses into one entry per model, in order, and each
    hero, dark hero and icon is the chosen image's rendition (parse_index)."""
    heroes = parse_index(doc)
    assert len(heroes) == len(doc["models"])
    for entry, model in zip(heroes, doc["models"], strict=True):
        images = model["images"]

        def pick(key: str, rendition: str, model=model, images=images) -> Any:
            chosen = model[key]
            return None if chosen is None else _by_id(images, chosen)[rendition]

        assert entry["url"] == pick("heroImageId", "thumb")
        assert entry["dark"] == pick("heroDarkImageId", "thumb")
        assert entry["icon"] == pick("iconImageId", "icon")
        assert entry["icon_dark"] == pick("iconDarkImageId", "icon")


@given(snapshots(), st.data())
def test_duplicate_model_id_refuses_whole_snapshot(
    doc: dict[str, Any], data: st.DataObject
) -> None:
    """Models are unique by id: repeating one makes the read a failure
    (parse_index docstring, "taken whole or not at all")."""
    assume(doc["models"])
    clone = copy.deepcopy(data.draw(st.sampled_from(doc["models"])))
    doc["models"].append(clone)
    with pytest.raises(ValueError):
        parse_index(doc)


@given(snapshots(), st.data())
def test_duplicate_image_id_refuses_whole_snapshot(
    doc: dict[str, Any], data: st.DataObject
) -> None:
    """A model's images have unique ids (parse_index docstring)."""
    with_images = [m for m in doc["models"] if m["images"]]
    assume(with_images)
    model = data.draw(st.sampled_from(with_images))
    model["images"].append(copy.deepcopy(data.draw(st.sampled_from(model["images"]))))
    with pytest.raises(ValueError):
        parse_index(doc)


@given(snapshots(), st.data(), _SLUG)
def test_hero_must_be_an_own_image(
    doc: dict[str, Any], data: st.DataObject, stray: str
) -> None:
    """A hero (or dark hero, or icon) naming an image the model lacks refuses the
    snapshot (parse_index docstring: "one of the model's own images")."""
    assume(doc["models"])
    model = data.draw(st.sampled_from(doc["models"]))
    assume(stray not in {image["id"] for image in model["images"]})
    key = data.draw(st.sampled_from(["heroImageId", "heroDarkImageId", "iconImageId"]))
    if key == "heroDarkImageId":
        assume(model["heroImageId"] is not None)
    model[key] = stray
    with pytest.raises(ValueError):
        parse_index(doc)


@given(snapshots(), st.data())
def test_dark_hero_needs_a_hero(doc: dict[str, Any], data: st.DataObject) -> None:
    """A dark-background hero without a hero refuses the snapshot (parse_index
    docstring: "which needs a hero")."""
    with_images = [m for m in doc["models"] if m["images"]]
    assume(with_images)
    model = data.draw(st.sampled_from(with_images))
    model["heroImageId"] = None
    model["heroDarkImageId"] = model["images"][0]["id"]
    with pytest.raises(ValueError):
        parse_index(doc)


@given(snapshots(), st.integers(0, 3), st.integers(-3, 0))
def test_image_dimensions_must_be_positive(
    doc: dict[str, Any], index: int, bad: int
) -> None:
    """Image dimensions must be positive integers (parse_index docstring)."""
    with_images = [m for m in doc["models"] if m["images"]]
    assume(with_images)
    model = with_images[index % len(with_images)]
    model["images"][0]["width"] = bad
    with pytest.raises(ValueError):
        parse_index(doc)


@given(st.integers(0, 305), st.sampled_from(["a", "\U0001f600"]))
def test_title_limit_counts_javascript_units(count: int, char: str) -> None:
    """A title is accepted up to 300 UTF-16 units, as the publisher's JavaScript
    counts them, so an astral character costs two (hero_images._text)."""
    units = count * (2 if ord(char) > 0xFFFF else 1)
    doc = {
        "revision": "r",
        "models": [{"id": "v/m", "title": char * count, "images": []}],
    }
    if count == 0 or units > 300:
        with pytest.raises(ValueError):
            parse_index(doc)
    else:
        assert len(parse_index(doc)) == 1


@given(
    st.text("\t\n\v\f\r \u00a0\u1680\u2000\u2028\u2029\u202f\u3000\ufeff", max_size=6)
)
def test_blank_title_is_refused(blank: str) -> None:
    """A title of only JavaScript whitespace is blank and refuses the snapshot
    (hero_images._text; includes U+FEFF, which Python's strip keeps)."""
    doc = {"revision": "r", "models": [{"id": "v/m", "title": blank, "images": []}]}
    with pytest.raises(ValueError):
        parse_index(doc)


# --- matching -------------------------------------------------------------

_WORD = st.text("abcdefgh01", min_size=1, max_size=5)


def _entry(vendor: str, title: str, url: str | None) -> dict[str, Any]:
    return {
        "vendor": frozenset(vendor.split()),
        "title": frozenset(title.split()),
        "url": url,
        "dark": None,
        "icon": None,
        "icon_dark": None,
    }


@given(
    st.text(max_size=5),
    st.lists(_WORD, min_size=1, max_size=3, unique=True),
    st.one_of(st.none(), st.just("")),
)
def test_missing_names_never_match(
    maker: str, words: list[str], empty: str | None
) -> None:
    """With no manufacturer or no model there is no match and no picture
    (match_model)."""
    heroes = [_entry(maker or "x", " ".join(words), "u")]
    assert match_model(heroes, empty, " ".join(words)) == (False, None)
    assert match_model(heroes, maker or "x", empty) == (False, None)


@given(
    _WORD,
    st.lists(_WORD, min_size=1, max_size=3, unique=True),
    st.one_of(st.none(), st.just("http://h/p.png")),
    st.text("0123456789.", max_size=6),
)
def test_exact_title_matches_even_without_hero_and_ignores_suffix(
    maker: str, words: list[str], url: str | None, version: str
) -> None:
    """The model of exactly this name decides, even with no hero, and a
    " · suffix" on the model label is ignored (match_model comment and _SUFFIX)."""
    assume(maker not in words)
    heroes = [_entry(maker, " ".join([maker, *words]), url)]
    model = " ".join(words).upper()
    assert match_model(heroes, maker, model) == (True, url)
    assert match_model(heroes, maker, f"{model} · {version}") == (True, url)
    assert match_hero(heroes, maker, model) == url


@given(
    _WORD,
    st.lists(_WORD, min_size=1, max_size=3, unique=True),
    st.lists(_WORD, min_size=1, max_size=2, unique=True),
)
def test_ambiguous_match_gets_no_hero(
    maker: str, words: list[str], extra: list[str]
) -> None:
    """Two published models that equally fit give no match rather than a guess
    (module docstring: "Anything less certain gets no hero")."""
    assume(maker not in words and not set(extra) & set(words) and maker not in extra)
    twins = [_entry(maker, " ".join([maker, *words]), f"u{i}") for i in range(2)]
    assert match_model(twins, maker, " ".join(words)) == (False, None)
    containing = [
        _entry(maker, " ".join([maker, *words, *extra, str(i)]), f"u{i}")
        for i in range(2)
    ]
    assert match_model(containing, maker, " ".join(words)) == (False, None)
    assert match_hero(containing, maker, " ".join(words)) is None


@given(
    _WORD,
    st.lists(_WORD, min_size=1, max_size=3, unique=True),
    st.lists(_WORD, min_size=1, max_size=2, unique=True),
)
def test_single_containing_title_stands_in_only_without_exact(
    maker: str, words: list[str], extra: list[str]
) -> None:
    """A single longer title containing every word matches, but an exact-name
    model takes precedence over it (match_model comment)."""
    assume(maker not in words and not set(extra) & set(words) and maker not in extra)
    longer = _entry(maker, " ".join([maker, *words, *extra]), "long")
    exact = _entry(maker, " ".join([maker, *words]), "exact")
    model = " ".join(words)
    assert match_model([longer], maker, model) == (True, "long")
    assert match_model([longer, exact], maker, model) == (True, "exact")
    assert match_model([exact, longer], maker, model) == (True, "exact")


@given(snapshots(), st.data())
def test_icon_needs_a_square_icon_rendition(
    doc: dict[str, Any], data: st.DataObject
) -> None:
    """An icon naming an own image that has no square ``icon`` rendition, or a
    dark icon without an icon, refuses the snapshot with ValueError
    (parse_index docstring)."""
    bare = [
        (m, image)
        for m in doc["models"]
        for image in m["images"]
        if "icon" not in image
    ]
    assume(bare)
    model, image = data.draw(st.sampled_from(bare))
    model["iconImageId"] = image["id"]
    model["iconDarkImageId"] = None
    with pytest.raises(ValueError):
        parse_index(doc)
    with_icon = [i for i in model["images"] if "icon" in i]
    model["iconImageId"] = None
    if with_icon:
        model["iconDarkImageId"] = with_icon[0]["id"]
        with pytest.raises(ValueError):
            parse_index(doc)
