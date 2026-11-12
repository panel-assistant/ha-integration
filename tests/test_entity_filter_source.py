"""Interoperable source identities through the public snapshot codec."""

from dataclasses import FrozenInstanceError

import pytest
from homeassistant.util.yaml import parse_yaml

from custom_components.panel_assistant.entity_filter_source import (
    SourceIdentity,
    source_identity,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, "0747c4ecc180928eccf269fe3ee9815b72a4a99ebe840de20adf1deb7c3b5a27"),
        (False, "d54dc8abf86969c1731795aeb90c304b5a8416654863bb643e16a9c596c2e986"),
        (True, "04f6988b33c47082f2b4785ca48b1d57bdfc8eb0b2c4cbfaa2bbb2311896230f"),
        (1, "f3feb6ae7bb86b50aa5e63019b80ae0871fb62da67d36cdff99980312710e6c9"),
        (1.0, "f3feb6ae7bb86b50aa5e63019b80ae0871fb62da67d36cdff99980312710e6c9"),
        (0, "770d01ce1efb6f4945b440a70cb1acb61f5d6349c2174f85bd9d51b6cd4c3c09"),
        (-0.0, "770d01ce1efb6f4945b440a70cb1acb61f5d6349c2174f85bd9d51b6cd4c3c09"),
        (
            (1 << 53) - 1,
            "92f441c4ab2300d4f7535b4278781dd22b8660b279d7c1b396d351d9a14d2340",
        ),
        (
            float((1 << 53) - 1),
            "92f441c4ab2300d4f7535b4278781dd22b8660b279d7c1b396d351d9a14d2340",
        ),
        (
            -((1 << 53) - 1),
            "387724c98149fb0f05eb0fce0a7d45fc646af55482e8343c196da0c545f66410",
        ),
        (0.1, "d43c3982ced252d209ca54b56ff90ddd5b0c64bae2e8a1f08eeb19853540b8b9"),
        (5e-324, "d6fd170ff8425bea9ed0dece3a25ef9cd02874c7543cd6cbd5e16ab457a370e7"),
        (
            {"\U00010000": "astral", "\ue000": "basic", "2": True, "10": False},
            "b45a12039e1eaf72143669e71133aa935b750bb080a6ee094c77f0404768e6d6",
        ),
        (
            {"10": False, "2": True, "\ue000": "basic", "\U00010000": "astral"},
            "b45a12039e1eaf72143669e71133aa935b750bb080a6ee094c77f0404768e6d6",
        ),
        (
            ["\u00e9", "e\u0301", "\U0001f642"],
            "a71391a403a28f8b82f6c107993157382810e239a9eea59a9cdbb0173c7e9c22",
        ),
        (
            {
                "title": "Home",
                "strategy": {
                    "type": "areas",
                    "include": ["kitchen", "living_room"],
                    "hide_entities_without_area": False,
                },
                "views": [],
            },
            "cd1c454ad8500974104289c193e8f1ded6874a119eae71a16189977b329b8f53",
        ),
        (
            ["light.kitchen", None, 1, {"x": True}],
            "90bf10a984d6f663586acebfd9fbb533d28407d3982f03fd64ad6f5b3e0295e1",
        ),
        (
            [{"x": True}, 1, None, "light.kitchen"],
            "0a444a3bf3cbe4125898af17e1bfb74d5a91c6d29706b158976fddc3e90b98b3",
        ),
    ],
)
def test_cross_language_source_vectors(value: object, expected: str) -> None:
    """Semantic source values retain the versioned interoperable identity."""
    assert source_identity(value) == SourceIdentity("pa-lovelace-source-v1", expected)


@pytest.mark.parametrize(
    "value",
    [
        1 << 53,
        (1 << 53) + 1,
        -(1 << 53),
        float(1 << 53),
        -float(1 << 53),
        float("inf"),
        -float("inf"),
        float("nan"),
        "\ud800",
        "\udfff",
        "\ud800\udfff",
        {"\ud800": 1},
        {1: "value"},
        ("tuple",),
        {"set"},
        b"bytes",
        object(),
    ],
)
def test_unsupported_source_has_no_identity(value: object) -> None:
    """Unsupported parsed values never acquire a fallback source hash."""
    assert source_identity(value) is None


def test_source_identity_is_frozen() -> None:
    """A published identity cannot be changed when the config later changes."""
    identity = source_identity({"views": []})
    assert identity is not None
    with pytest.raises(FrozenInstanceError):
        identity.hash = "changed"  # type: ignore[misc]


def test_core_yaml_annotations_preserve_source_identity() -> None:
    """Core's parsed YAML metadata is absent from the semantic source identity."""
    plain = {
        "title": "Home",
        "strategy": {
            "type": "areas",
            "include": ["kitchen", "living_room"],
            "hide_entities_without_area": False,
        },
        "views": [],
    }
    annotated = parse_yaml(
        "title: Home\nstrategy:\n  type: areas\n"
        "  include: [kitchen, living_room]\n"
        "  hide_entities_without_area: false\nviews: []\n"
    )
    assert source_identity(annotated) == source_identity(plain)
    assert source_identity(annotated) is not None


@pytest.mark.parametrize("container", [list, dict])
def test_container_depth_boundary(container: type[list] | type[dict]) -> None:
    """Exactly 64 nested containers are supported, with the root at depth 1."""
    value: object = None
    for _ in range(64):
        value = [value] if container is list else {"child": value}
    assert source_identity(value) is not None
    value = [value] if container is list else {"child": value}
    assert source_identity(value) is None


def test_value_count_boundary_includes_object_keys() -> None:
    """Root/container values and object keys all consume the 100000-value budget."""
    assert source_identity([None] * 99_999) is not None
    assert source_identity([None] * 100_000) is None
    keyed = {str(index): None for index in range(49_999)}
    assert source_identity([keyed]) is not None
    assert source_identity([keyed, None]) is None


@pytest.mark.parametrize("character", ["a", "é", "\U0001f642"])
def test_encoded_byte_boundary_includes_prefix(character: str) -> None:
    """The complete encoding fits 4194304 bytes, including the version prefix."""
    # 22 prefix bytes plus s4194273: (9 bytes) leaves 4194273 content bytes.
    content_bytes = 4_194_273
    width = len(character.encode("utf-8"))
    count, padding = divmod(content_bytes, width)
    source = character * count + "a" * padding
    assert source_identity(source) is not None
    assert source_identity(source + "a") is None


@pytest.mark.parametrize("container", [list, dict])
def test_cycle_has_no_identity_but_shared_value_is_supported(
    container: type[list] | type[dict],
) -> None:
    """Ancestor cycles fail while repeated references encode repeated JSON values."""
    value: list[object] | dict[str, object] = [] if container is list else {}
    if isinstance(value, list):
        value.append(value)
    else:
        value["self"] = value
    assert source_identity(value) is None
    shared = {"nested": [1, "é"]}
    assert source_identity([shared, shared]) == source_identity(
        [{"nested": [1, "é"]}, {"nested": [1, "é"]}]
    )
