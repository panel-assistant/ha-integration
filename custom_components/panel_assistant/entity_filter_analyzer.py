"""Read-only static dashboard analysis, for the entity filter control plane.

Call on demand from a debounced background task, never from a state-change
callback. Configuration walking and selector matching run in the executor;
Core target and template APIs run on the event loop and yield between sources.
No result is stored or delivered here. Consumers must retain their last result
when ``available`` is false. This API alone does not enable server filtering.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from fnmatch import translate
from functools import lru_cache
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import TemplateError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers import label_registry as lr
from homeassistant.helpers.target import (
    TargetSelection,
    async_extract_referenced_entity_ids,
)
from homeassistant.helpers.template import Template

from .entity_filter_source import SourceIdentity
from .entity_filter_streamline import StreamlineInputs, uses_streamline
from .lovelace_adapter import AnalysisUnavailable, LoadedDashboard, async_load_dashboard

EXPANSION_ENTITY_LIMIT = 250
MAX_ENTITY_IDS = 50_000
MAX_ENTITY_ID_LENGTH = 255
_TEMPLATE_TIMEOUT = 0.1
_MAX_PATTERN_LENGTH = 160
_ENTITY_ID = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")
_LITERAL = re.compile(r"(?<![a-z0-9_])[a-z0-9_]+\.[a-z0-9_]+(?![a-z0-9_])")
_PSEUDO_DOMAINS = {"variables", "config", "hass", "state", "states", "entity"}
_TARGET_KEYS = {"entity_id", "device_id", "area_id", "floor_id", "label_id"}
_MARKERS = ("{{", "{%", "[[[", "${", "hass.states", "states[")
# Core 2026.11 added child devices, whose area comes from their parent when
# they have none of their own; Core 2026.8 has neither.
_EFFECTIVE_AREA_ID: Callable[[HomeAssistant, Any], str | None] | None = getattr(
    dr, "async_get_effective_area_id", None
)


def device_area_id(hass: HomeAssistant, device: Any) -> str | None:
    """Return the area a device sits in, a child device's parent area included."""
    if _EFFECTIVE_AREA_ID is not None:
        return _EFFECTIVE_AREA_ID(hass, device)
    area_id: str | None = device.area_id
    return area_id


def entity_area_id(hass: HomeAssistant, entry: er.RegistryEntry) -> str | None:
    """Return an entity's area, else its device's area as Core resolves it."""
    if entry.area_id or not entry.device_id:
        return entry.area_id
    device = dr.async_get(hass).async_get(entry.device_id)
    return device_area_id(hass, device) if device is not None else None


_STRUCTURAL = {
    "domain",
    "entity_id",
    "area",
    "area_id",
    "floor",
    "floor_id",
    "label",
    "label_id",
    "name",
}


def is_entity_id(value: str) -> bool:
    """Use the panel's whole-id rule at every output boundary."""
    return (
        len(value) <= MAX_ENTITY_ID_LENGTH and _ENTITY_ID.fullmatch(value) is not None
    )


@dataclass(frozen=True)
class Finding:
    """A source that static analysis cannot fully cover, attributed to its view."""

    type: str
    view: str
    source: str
    reason: str
    size: int | None = None
    limit: int | None = None


def finding_id(finding: Finding | dict[str, Any]) -> str:
    """Identify one attributed finding without volatile size or source revision."""
    fields = ("type", "view", "source", "reason")
    values = [
        finding.get(name) if isinstance(finding, dict) else getattr(finding, name)
        for name in fields
    ]
    if any(not isinstance(value, str) for value in values):
        raise ValueError("Invalid entity filter finding identity")
    return hashlib.sha256(
        b"pa-entity-filter-finding-v1\0"
        + json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


@dataclass(frozen=True)
class AnalysisResult:
    """Immutable proposed static set; an unavailable result must not replace data."""

    dashboard: str | None
    static: frozenset[str] = frozenset()
    candidates: frozenset[str] = frozenset()
    findings: tuple[Finding, ...] = ()
    available: bool = True
    # Provenance lets a comparison account for every id beyond the literal scan.
    expansions: dict[str, frozenset[str]] = field(default_factory=dict)
    source: SourceIdentity | None = None
    # Potential explicit approvals; never part of the automatic static result.
    broad_expansions: dict[str, frozenset[str]] = field(default_factory=dict)
    streamline: StreamlineInputs | None = None
    # Current-state selectors require a fresh owner analysis when states change.
    state_selectors: bool = False


@dataclass(frozen=True)
class _Entity:
    name: str = ""
    areas: frozenset[str] = frozenset()
    floors: frozenset[str] = frozenset()
    labels: frozenset[str] = frozenset()
    device: str | None = None
    is_volume_muted: bool = False


@dataclass
class _Plan:
    known: dict[str, _Entity]
    states: frozenset[str]
    literals: set[str] = field(default_factory=set)
    static: set[str] = field(default_factory=set)
    findings: list[Finding] = field(default_factory=list)
    expansions: dict[str, frozenset[str]] = field(default_factory=dict)
    broad_expansions: dict[str, frozenset[str]] = field(default_factory=dict)
    broad_entries: int = 0
    broad_rejected: set[str] = field(default_factory=set)
    targets: list[tuple[dict[str, Any], str, str]] = field(default_factory=list)
    templates: list[tuple[str, str, str]] = field(default_factory=list)
    template_maps: dict[str, str] = field(default_factory=dict)
    streamline: dict[str, Any] = field(default_factory=dict)
    streamline_stack: list[str] = field(default_factory=list)
    streamline_expansions: int = 0
    state_selectors: bool = False

    def finding(
        self,
        kind: str,
        view: str,
        path: str,
        reason: str,
        size: int | None = None,
        limit: int | None = None,
    ) -> None:
        self.findings.append(Finding(kind, view, path, reason, size, limit))

    def expand(self, ids: set[str], view: str, path: str, kind: str) -> set[str]:
        ids = {i for i in ids if is_entity_id(i) and i in self.known}
        if len(ids) > EXPANSION_ENTITY_LIMIT:
            finding = Finding(
                f"broad_{kind}", view, path, kind, len(ids), EXPANSION_ENTITY_LIMIT
            )
            self.findings.append(finding)
            if kind == "selector":
                key = finding_id(finding)
                previous = self.broad_expansions.get(key)
                if previous is not None and previous != ids:
                    # Ambiguous repeated attribution cannot authorize a partial
                    # expansion. Its reserved budget is not reused for later rows.
                    self.broad_expansions.pop(key)
                    self.broad_rejected.add(key)
                elif (
                    previous is None
                    and key not in self.broad_rejected
                    and self.broad_entries + len(ids) <= MAX_ENTITY_IDS
                ):
                    self.broad_expansions[key] = frozenset(ids)
                    self.broad_entries += len(ids)
                elif previous is None:
                    self.broad_rejected.add(key)
            return set()
        self.static.update(ids)
        self.expansions[path] = self.expansions.get(path, frozenset()) | frozenset(ids)
        return ids


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, list):
        return [v for v in value if isinstance(v, str) and v]
    return []


def _rules(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        value = [value]
    return [
        v if isinstance(v, dict) else {"entity_id": v}
        for v in value
        if isinstance(v, (str, dict))
    ]


def _dynamic(value: Any) -> bool:
    if isinstance(value, str):
        return any(m in value for m in _MARKERS)
    if isinstance(value, dict):
        return any(_dynamic(v) for v in value.values())
    if isinstance(value, list):
        return any(_dynamic(v) for v in value)
    return False


def _state_selector(value: Any) -> bool:
    """Recognize only the selected, literal auto-entities state predicate."""
    if not isinstance(value, dict):
        return False
    card = value.get("card")
    filters = value.get("filter")
    return (
        value.keys() <= {"type", "card", "filter", "card_param"}
        and value.get("type") == "custom:auto-entities"
        and filters == {"include": [{"attributes": {"is_volume_muted": True}}]}
        # JSON booleans compare strictly in auto-entities. Python dictionary
        # equality alone would also accept the distinct numeric criterion 1.
        and filters["include"][0]["attributes"]["is_volume_muted"] is True
        and isinstance(card, dict)
        and card.get("type") == "entities"
        and card.keys() <= {"type", "title"}
        and ("title" not in card or isinstance(card["title"], str))
        and not _dynamic(card)
        and value.get("card_param", "entities") == "entities"
    )


def uses_state_selectors(
    config: Any, streamline: StreamlineInputs | None = None
) -> bool:
    """Whether rendered saved cards use the supported current-state selector.

    This detects the boolean is_volume_muted declaration, including an empty
    or over-budget result, through the same render positions and bounded
    Streamline expansions as analysis. Unused definitions and arbitrary card-
    shaped metadata do not create this dependency. Call in an executor.
    """
    return bool(
        isinstance(config, dict)
        and _build_plan(config, {}, frozenset(), streamline).state_selectors
    )


def _safe_regex(source: str) -> bool:
    """Same bounded regular subset used for dashboard selector patterns."""
    if not source or len(source) > _MAX_PATTERN_LENGTH:
        return False
    escaped = in_class = quantifier = False
    unbounded = 0
    for c in source:
        if escaped:
            if c.isdigit():
                return False
            escaped = quantifier = False
        elif c == "\\":
            escaped = True
            quantifier = False
        elif in_class:
            if c == "]":
                in_class = False
        elif c == "[":
            in_class = True
            quantifier = False
        elif c in "(){}|":
            return False
        elif c in "*+?":
            if quantifier:
                return False
            if c != "?":
                unbounded += 1
            if unbounded > 1:
                return False
            quantifier = True
        else:
            quantifier = False
    return not escaped and not in_class


@lru_cache(maxsize=512)
def _pattern(value: str, *, name: bool = False) -> re.Pattern[str] | None:
    if not name and is_entity_id(value):
        return re.compile("^" + re.escape(value) + "$")
    if len(value) > _MAX_PATTERN_LENGTH or _dynamic(value):
        return None
    if name and any(ord(c) < 32 or 127 <= ord(c) < 160 for c in value):
        return None
    try:
        if value.startswith("/") and value.endswith("/"):
            source = value[1:-1]
            return re.compile(source) if _safe_regex(source) else None
        if "*" in value:
            if name:
                if any(c in value for c in "[](){}+?|^$\\/"):
                    return None
            elif re.fullmatch(r"[a-z0-9_*]+\.[a-z0-9_*]+", value) is None:
                return None
            # auto-entities preserves regex-active dots only for wildcards.
            # fnmatch collapses stars and uses atomic groups to avoid exponential
            # backtracking on adversarial multi-star selectors.
            return re.compile(r"\A" + translate(value.replace(".", "?")))
        if name:
            return re.compile("^" + re.escape(value) + "$")
    except re.error:
        return None
    return None


def _match(rule: dict[str, Any], plan: _Plan) -> tuple[set[str], bool, bool]:
    """Match a structural superset; runtime refinements never reduce it."""
    constraints: dict[str, list[str]] = {}
    valid = True
    for key in _STRUCTURAL & rule.keys():
        if key == "name" and not isinstance(rule[key], str):
            valid = False
            continue
        raw = _strings(rule[key])
        values = raw if key == "name" else [v.lower() for v in raw]
        if key in {"entity_id", "name"}:
            if not values or any(
                not v.strip() or _pattern(v, name=key == "name") is None for v in values
            ):
                valid = False
                continue  # Pattern alternatives are one indivisible constraint.
            accepted = values
        elif key == "domain" or key.endswith("_id"):
            syntax = r"[a-z0-9_]+" if key == "domain" else r"[a-z0-9_-]+"
            accepted = [v for v in values if re.fullmatch(syntax, v) is not None]
        else:
            accepted = [
                v
                for v in values
                if v.strip()
                and len(v) <= _MAX_PATTERN_LENGTH
                and not _dynamic(v)
                and "*" not in v
                and not (v.startswith("/") and v.endswith("/"))
                and not any(ord(c) < 32 or 127 <= ord(c) < 160 for c in v)
            ]
        if len(accepted) != len(values):
            valid = False
        if accepted:
            canonical = key.removesuffix("_id") if key != "entity_id" else key
            constraints.setdefault(canonical, []).extend(accepted)
    if not constraints:
        return set(), False, False
    registry = bool(
        rule.keys() & {"area", "area_id", "floor", "floor_id", "label", "label_id"}
    )
    exact_ids = {
        value for value in constraints.get("entity_id", []) if is_entity_id(value)
    }
    universe = (
        plan.known.keys() if registry else plan.states | (exact_ids & plan.known.keys())
    )
    out = set()
    for entity_id in universe:
        meta = plan.known[entity_id]
        matches = True
        for key, values in constraints.items():
            if key == "domain":
                matches &= entity_id.split(".", 1)[0] in values
            elif key in {"entity_id", "name"}:
                text = meta.name if key == "name" else entity_id
                matches &= any(
                    p.search(text) is not None
                    for v in values
                    if (p := _pattern(v, name=key == "name")) is not None
                )
            else:
                field_name = key.removesuffix("_id") + "s"
                matches &= bool(set(values) & getattr(meta, field_name))
        if matches:
            out.add(entity_id)
    # Include aliases and patterns deliberately form supersets. Only canonical
    # scalar domain/entity literals have proven upstream exclusion semantics.
    exact = (
        valid
        and not (rule.keys() - {"domain", "entity_id", "options", "sort"})
        and all(
            isinstance(rule[key], str)
            and (
                re.fullmatch(r"[a-z0-9_]+", rule[key]) is not None
                if key == "domain"
                else is_entity_id(rule[key])
            )
            for key in rule.keys() & {"domain", "entity_id"}
        )
    )
    return out, True, exact


def _explicit(value: Any) -> set[str]:
    if isinstance(value, str):
        return {value.lower()} if is_entity_id(value.lower()) else set()
    if isinstance(value, list):
        return set().union(*(_explicit(v) for v in value))
    if isinstance(value, dict):
        return _explicit(value.get("entity")) | _explicit(value.get("entity_id"))
    return set()


def _sub_literal(pattern: str, replacement: str, text: str) -> str:
    return re.sub(pattern, lambda _: replacement, text)


def _streamline_card(definition: dict[str, Any], variables: Any) -> Any:
    """Reproduce inline Streamline substitution without evaluating JavaScript."""
    card = definition.get("card", definition.get("element"))
    values: dict[str, Any] = {}

    def flatten(raw: Any) -> None:
        if isinstance(raw, dict):
            values.update(raw)
        elif isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict):
                    values.update(item)

    flatten(definition.get("default"))
    flatten(variables)
    text = json.dumps(card, ensure_ascii=False, separators=(",", ":"))
    for key, value in values.items():
        token = re.escape("[[" + str(key) + "]]")
        encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        if isinstance(value, (bool, int, float)):
            text = _sub_literal("[\"'`]?" + token + "[\"'`]?", encoded, text)
        elif isinstance(value, (dict, list)) or value is None:
            text = _sub_literal('"' + token + '"', encoded, text)
            text = _sub_literal(
                "['`]" + token + "['`]", encoded.replace('"', '\\"'), text
            )
        else:
            text = _sub_literal(token, str(value), text)
    try:
        return json.loads(text)
    except ValueError, TypeError:
        return None


def _walk(
    value: Any,
    plan: _Plan,
    view: str,
    path: str,
    injected: set[str] | None = None,
    *,
    render_context: str | None = None,
) -> None:
    if isinstance(value, str):
        literals = {
            m.group()
            for m in _LITERAL.finditer(value.lower())
            if m.group().split(".")[0] not in _PSEUDO_DOMAINS
        }
        plan.literals.update(literals)
        if plan.streamline_stack:
            # Each expanded source retains its own membership witness, including
            # references already encountered in another invocation.
            expanded_ids = frozenset(
                entity_id
                for entity_id in literals & plan.known.keys()
                if is_entity_id(entity_id)
            )
            if expanded_ids:
                plan.expansions[path] = (
                    plan.expansions.get(path, frozenset()) | expanded_ids
                )
        if any(m in value for m in ("[[[", "${", "hass.states", "states[")):
            plan.finding("opaque_expression", view, path, "runtime expression")
        return
    if isinstance(value, list):
        child_context = {"cards": "card", "sections": "section"}.get(
            render_context or ""
        )
        for index, item in enumerate(value):
            _walk(
                item,
                plan,
                view,
                f"{path}[{index}]",
                injected,
                render_context=(
                    "card"
                    if render_context == "first-card" and index == 0
                    else child_context
                ),
            )
        return
    if not isinstance(value, dict):
        return
    if render_context is not None and (
        "visibility" in value
        or "strategy" in value
        or (value.get("disabled") is not None and value.get("disabled") is not False)
    ):
        # No visibility or strategy evaluator qualifies the new predicate.
        # Keep the existing conservative scans, without granting descendants
        # authority from a container that may never render them.
        render_context = None
    kind = value.get("type")
    generated = _explicit(value.get("entities")) | (injected or set())
    if isinstance(value.get("strategy"), dict):
        plan.finding("runtime_coverage", view, path + ".strategy", "dashboard strategy")
    if kind == "custom:streamline-card":
        name = value.get("template")
        definition = plan.streamline.get(name) if isinstance(name, str) else None
        if (
            isinstance(name, str)
            and isinstance(definition, dict)
            and name not in plan.streamline_stack
            and len(plan.streamline_stack) < 8
            and plan.streamline_expansions < 1000
        ):
            expanded = _streamline_card(definition, value.get("variables"))
            if expanded is not None:
                plan.streamline_stack.append(name)
                plan.streamline_expansions += 1
                _walk(
                    expanded,
                    plan,
                    view,
                    path + ".expanded",
                    injected,
                    render_context="card" if render_context == "card" else None,
                )
                plan.streamline_stack.pop()
            else:
                plan.finding("runtime_coverage", view, path, "invalid inline template")
        else:
            plan.finding(
                "runtime_coverage",
                view,
                path,
                "external, missing or recursive template",
            )
    if kind == "custom:auto-entities":
        filters = value.get("filter")
        if not isinstance(filters, dict):
            filters = {}
        includes = _rules(filters.get("include"))
        state_selector = render_context == "card" and _state_selector(value)
        plan.state_selectors |= state_selector
        excluded: set[str] = set()
        excludes = filters.get("exclude", [])
        for index, rule in enumerate(
            excludes if isinstance(excludes, list) else [excludes]
        ):
            if isinstance(excludes, list) and isinstance(rule, dict):
                ids, usable, exact = _match(rule, plan)
            else:
                ids, usable, exact = set(), False, False
            if usable and exact:
                excluded.update(ids)
            else:
                plan.finding(
                    "unbounded_selector",
                    view,
                    f"{path}.filter.exclude[{index}]",
                    "exclusion cannot be proven exact",
                )
        template = filters.get("template")
        if isinstance(template, str) and template.strip():
            source = path + ".filter.template"
            plan.templates.append((template, view, source))
            card = value.get("card")
            if (
                isinstance(card, dict)
                and card.get("type") == "map"
                and value.get("card_param", "entities") == "entities"
            ):
                plan.template_maps[source] = path + ".card"
        elif template:
            plan.finding(
                "unbounded_selector", view, path, "invalid entity-list template"
            )
        if not includes and not template:
            plan.finding("unbounded_selector", view, path, "missing include")
        for index, rule in enumerate(includes):
            source = f"{path}.filter.include[{index}]"
            if "type" in rule:
                _walk(rule, plan, view, source)
                generated.update(_explicit(rule))
            else:
                plan.literals.update(
                    _explicit(rule.get("entity_id")) - plan.known.keys()
                )
                if state_selector:
                    # Snapshot values are captured on Core's loop before this
                    # executor walk. Registry membership alone adds no entity.
                    ids = {
                        entity_id
                        for entity_id in plan.states
                        if plan.known[entity_id].is_volume_muted
                    }
                    usable = True
                else:
                    ids, usable, _ = _match(rule, plan)
                if usable:
                    generated.update(
                        plan.expand(ids - excluded, view, source, "selector")
                    )
                else:
                    plan.finding(
                        "unbounded_selector", view, source, "no structural bound"
                    )
                if "options" in rule:
                    _walk(rule["options"], plan, view, source + ".options")
                    generated.update(_explicit(rule["options"]))
                if isinstance(rule.get("options"), dict) and rule["options"].get(
                    "eval_js"
                ):
                    plan.finding("runtime_coverage", view, source, "options eval_js")
    if kind == "area":
        area = value.get("area")
        if isinstance(area, str) and re.fullmatch(r"[a-zA-Z0-9_-]+", area):
            plan.expand(
                {i for i, meta in plan.known.items() if area.lower() in meta.areas},
                view,
                path,
                "selector",
            )
        else:
            plan.finding("unbounded_selector", view, path, "area has no static id")
    if kind == "map":
        if any(i.startswith("person.") for i in generated):
            plan.expand(
                {i for i in plan.known if i.startswith("zone.")}, view, path, "selector"
            )
        if value.get("show_all") or value.get("geo_location_sources"):
            plan.finding("runtime_coverage", view, path, "map enumeration")
    if kind == "custom:bubble-card":
        plan.literals.add("sensor.bubble_card_modules")
    if (
        isinstance(kind, str)
        and kind.startswith("custom:")
        and kind != "custom:auto-entities"
    ):
        plan.finding("runtime_coverage", view, path, str(kind))
    target = {k: value[k] for k in _TARGET_KEYS & value.keys()}
    clean: dict[str, Any] = {}
    for key, raw in target.items():
        values = _strings(raw)
        accepted = [
            v
            for v in values
            if (
                is_entity_id(v.lower())
                if key == "entity_id"
                else re.fullmatch(r"[A-Za-z0-9_-]+", v) is not None
            )
        ]
        if len(accepted) != len(values) or not accepted:
            plan.finding("unbounded_selector", view, path + "." + key, "dynamic target")
        if accepted:
            clean[key] = accepted
    if clean:
        plan.targets.append((clean, view, path + ".target"))
    for key, item in value.items():
        if kind == "custom:auto-entities" and key == "filter":
            continue
        child_ids = (
            generated
            if key == "card"
            and (
                kind == "entity-filter"
                or (
                    kind == "custom:auto-entities"
                    and value.get("card_param", "entities") == "entities"
                )
            )
            else None
        )
        # Existing literal and structural scans stay conservative everywhere.
        # The new state predicate is authorized only in actual render slots;
        # arbitrary metadata inside a rendered card is not another card slot.
        child_context = None
        if render_context == "view":
            view_type = value.get("type")
            if view_type is None or view_type == "":
                if value.get("panel") is True:
                    view_type = "panel"
                elif value.get("panel") not in (None, False):
                    view_type = None
                elif isinstance(value.get("sections"), list):
                    view_type = "sections"
                elif value.get("sections") is not None:
                    view_type = None
                else:
                    view_type = "masonry" if "cards" in value else "sections"
            if "strategy" not in value:
                if key == "cards" and view_type in ("masonry", "sidebar", "panel"):
                    child_context = "first-card" if view_type == "panel" else "cards"
                elif key == "sections" and view_type == "sections":
                    child_context = "sections"
                elif view_type == "sections":
                    if key in ("header", "footer"):
                        child_context = "card-slot"
                    elif key == "sidebar":
                        child_context = "view-sidebar"
        elif render_context == "card-slot" and key == "card":
            child_context = "card"
        elif render_context == "view-sidebar" and key == "sections":
            child_context = "sections"
        elif (
            render_context == "section"
            and key == "cards"
            and value.get("type") in (None, "", "grid")
            and "strategy" not in value
        ):
            child_context = "cards"
        elif render_context == "card":
            if key == "cards" and kind in (
                "horizontal-stack",
                "vertical-stack",
                "grid",
            ):
                child_context = "cards"
            # Conditional/entity-filter/auto-entities wrappers can suppress
            # their child. Without their own qualified visibility evaluator,
            # they do not confer the new predicate's authority on that child.
        _walk(
            item,
            plan,
            view,
            f"{path}.{key}",
            child_ids,
            render_context=child_context,
        )


def _build_plan(
    config: dict[str, Any] | None,
    known: dict[str, _Entity],
    states: frozenset[str],
    streamline: StreamlineInputs | None = None,
) -> _Plan:
    plan = _Plan(known, states)
    if streamline is not None and streamline.status == "unavailable":
        plan.finding(
            "analysis_unavailable",
            "dashboard",
            "dashboard.streamline_templates",
            streamline.reason or "external Streamline templates unavailable",
        )
    if streamline is None and config is not None and uses_streamline(config):
        plan.finding(
            "analysis_unavailable",
            "dashboard",
            "dashboard.streamline_templates",
            "external Streamline input custody unavailable",
        )
    if config is None:
        plan.finding(
            "runtime_coverage", "dashboard", "dashboard", "auto-generated dashboard"
        )
        return plan
    definitions = config.get("streamline_templates")
    plan.streamline = {
        "example_tile": {"card": {"type": "tile", "entity": "[[entity]]"}},
        **(streamline.templates if streamline else {}),
        **(definitions if isinstance(definitions, dict) else {}),
    }
    _walk(
        {k: v for k, v in config.items() if k != "views"},
        plan,
        "dashboard",
        "dashboard",
    )
    views = config.get("views", [])
    for index, value in enumerate(views):
        if isinstance(value, dict):
            view = str(value.get("path") or f"views[{index}]")
            _walk(
                value,
                plan,
                view,
                f"dashboard.views[{index}]",
                render_context="view" if "strategy" not in config else None,
            )
    plan.literals = {i for i in plan.literals if is_entity_id(i)}
    plan.static.update(plan.literals & known.keys())
    return plan


def _snapshot(hass: HomeAssistant) -> tuple[dict[str, _Entity], frozenset[str]]:
    entities = er.async_get(hass)
    devices = dr.async_get(hass)
    areas = ar.async_get(hass)
    floors = fr.async_get(hass)
    labels = lr.async_get(hass)
    states = {
        s.entity_id: s for s in hass.states.async_all() if is_entity_id(s.entity_id)
    }
    known = {}
    for entity_id in entities.entities.keys() | states.keys():
        if not is_entity_id(entity_id):
            continue
        entry = entities.async_get(entity_id)
        device = (
            devices.async_get(entry.device_id) if entry and entry.device_id else None
        )
        area_id = (entry.area_id if entry else None) or (
            device_area_id(hass, device) if device else None
        )
        area = areas.async_get_area(area_id) if area_id else None
        floor = (
            floors.async_get_floor(area.floor_id) if area and area.floor_id else None
        )
        label_ids = (
            (set(entry.labels) if entry else set())
            | (set(device.labels) if device else set())
            | (set(area.labels) if area else set())
        )
        label_names = {
            label.name.lower()
            for label_id in label_ids
            if (label := labels.async_get_label(label_id)) is not None
        }
        state = states.get(entity_id)
        name = str(state.attributes.get("friendly_name", "")) if state else ""
        if not name and entry:
            name = entry.name or entry.original_name or ""
        known[entity_id] = _Entity(
            name,
            frozenset({area_id.lower(), area.name.lower()} if area and area_id else ()),
            frozenset({floor.floor_id.lower(), floor.name.lower()} if floor else ()),
            frozenset(label_ids | label_names),
            entry.device_id if entry else None,
            state.attributes.get("is_volume_muted") is True if state else False,
        )
    return known, frozenset(states)


def _expand_template(
    plan: _Plan,
    entities: set[str],
    domains: set[str],
    result: Any,
    view: str,
    source: str,
) -> None:
    """Match the potentially large rendered result away from Core's event loop."""
    ids = entities | {i for i in plan.known if i.split(".", 1)[0] in domains}
    # A returned id need not have been read via states.
    ids.update(m.group() for m in _LITERAL.finditer(str(result).lower()))
    expanded = plan.expand(ids, view, source, "template")
    if source in plan.template_maps and any(i.startswith("person.") for i in expanded):
        plan.expand(
            {i for i in plan.known if i.startswith("zone.")},
            view,
            plan.template_maps[source],
            "selector",
        )


async def async_analyze_dashboard(
    hass: HomeAssistant, dashboard: str | None, *, loaded: LoadedDashboard | None = None
) -> AnalysisResult:
    """Analyze one named dashboard without changing config, documents or panels."""
    try:
        loaded = loaded or await async_load_dashboard(hass, dashboard)
    except AnalysisUnavailable as err:
        return AnalysisResult(
            dashboard,
            findings=(
                Finding("analysis_unavailable", "dashboard", "dashboard", str(err)),
            ),
            available=False,
        )
    # Obtain the analysis copy and immutable identity from the same loaded source
    # before yielding; do not reload the dashboard after asynchronous expansion.
    config, loaded_source, inputs = loaded.config, loaded.source, loaded.streamline
    known, states = _snapshot(hass)
    plan = await hass.async_add_executor_job(_build_plan, config, known, states, inputs)
    for target, view, source in plan.targets:
        await asyncio.sleep(0)
        selected = async_extract_referenced_entity_ids(
            hass, TargetSelection(target), primary_entities_only=False
        )
        plan.expand(
            selected.referenced | selected.indirectly_referenced,
            view,
            source,
            "selector",
        )
    for text, view, source in plan.templates:
        await asyncio.sleep(0)
        template = Template(text, hass)
        try:
            if await template.async_render_will_timeout(_TEMPLATE_TIMEOUT):
                plan.finding(
                    "template_timeout",
                    view,
                    source,
                    "entity-list template exceeded render budget",
                )
                continue
            info = template.async_render_to_info()
            if info.exception:
                raise info.exception
            if info.all_states or info.all_states_lifecycle:
                plan.finding(
                    "template_all_states",
                    view,
                    source,
                    "template reads all states",
                    len(states),
                )
                continue
            await hass.async_add_executor_job(
                _expand_template,
                plan,
                set(info.entities),
                set(info.domains | info.domains_lifecycle),
                info.result(),
                view,
                source,
            )
        except TemplateError:
            plan.finding(
                "template_error", view, source, "entity-list template could not render"
            )
    if len(plan.static) > MAX_ENTITY_IDS:
        plan.finding(
            "result_limit",
            "dashboard",
            "dashboard",
            "result exceeds panel limit",
            len(plan.static),
            MAX_ENTITY_IDS,
        )
        static = frozenset[str]()
        available = False
    elif any(finding.type == "analysis_unavailable" for finding in plan.findings):
        static = frozenset()
        available = False
    else:
        static = frozenset(plan.static)
        available = True
    return AnalysisResult(
        loaded.dashboard,
        static,
        frozenset(plan.literals - known.keys()),
        tuple(plan.findings),
        available,
        plan.expansions if available else {},
        loaded_source,
        plan.broad_expansions if available else {},
        inputs,
        plan.state_selectors,
    )
