"""Finding sets: what the owner's Findings card lists, counts and dismisses."""

from custom_components.panel_assistant.entity_filter_finding_sets import (
    finding_card,
    finding_set,
    finding_sets,
)


def _row(kind: str, view: str, source: str, **extra: object) -> dict[str, object]:
    return {
        "type": kind,
        "view": view,
        "source": source,
        "reason": "r",
        "present": True,
        "acknowledged": False,
        **extra,
    }


def test_every_analyzer_type_lands_in_a_set() -> None:
    assert finding_set("runtime_coverage") == "learned"
    assert finding_set("unbounded_selector") == "area_rule"
    assert finding_set("broad_selector") == finding_set("broad_template") == "broad"
    assert finding_set("opaque_expression") == "expression"
    for kind in ("template_timeout", "template_all_states", "template_error"):
        assert finding_set(kind) == "template"
    assert finding_set("analysis_unavailable") == "dashboard"
    assert finding_set("result_limit") == "dashboard"
    assert finding_set("something_new") == "other"


def test_card_is_the_deepest_view_section_or_card_index() -> None:
    assert (
        finding_card("dashboard.views[3].cards[4].cards[2].all_series_config")
        == "dashboard.views[3].cards[4].cards[2]"
    )
    assert (
        finding_card("dashboard.views[0].sections[2].cards[0].filter.exclude[1]")
        == "dashboard.views[0].sections[2].cards[0]"
    )
    assert finding_card("dashboard.views[1].strategy") == "dashboard.views[1]"
    assert finding_card("dashboard.streamline_templates") == "dashboard"
    assert finding_card("dashboard") == "dashboard"


def test_sets_count_present_rows_once_per_card_and_learned_apart() -> None:
    card = "dashboard.views[0].cards[1]"
    rows = [
        _row("runtime_coverage", "a", "dashboard.views[0].cards[0]"),
        _row("unbounded_selector", "a", card + ".filter.exclude[0]", acknowledged=True),
        _row("unbounded_selector", "a", card + ".filter.exclude[1]", acknowledged=True),
        _row("unbounded_selector", "b", "dashboard.views[1].cards[0].area"),
        _row("unbounded_selector", "c", "dashboard.views[2].cards[0]", present=False),
        _row("analysis_unavailable", "dashboard", "dashboard", acknowledged=True),
    ]
    result = finding_sets(rows)
    assert result["learned"] == 1
    assert [entry["set"] for entry in result["sets"]] == ["dashboard", "area_rule"]
    problems, area = result["sets"]
    assert problems["dismissible"] is False and problems["dismissed"] is False
    assert area["findings"] == 3 and len(area["cards"]) == 2
    assert [len(entry["findings"]) for entry in area["cards"]] == [2, 1]
    assert area["dismissed"] is False
    rows[3]["acknowledged"] = True
    assert finding_sets(rows)["sets"][1]["dismissed"] is True
