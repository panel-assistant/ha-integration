"""Exact saved device-card family and its current server-side membership."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .entity_filter_analyzer import is_entity_id

READ_POLICY = "mounted_auto_entities_v1"
CARD_SLOT = "/views/0/cards/0"
CARD_LIBRARY = "b7327b2fcd39f1fb859b60b53c869760d1d762ab4d4e4617b748971f528bd407"
MAX_COHORT = 250
_RELATIVE_TIME = re.compile(r"[mhd][\s\ufeff]+ago[\s\ufeff]*$", re.IGNORECASE)


@dataclass(frozen=True)
class DeviceCard:
    """The single supported declaration, on the first direct saved view."""

    device: str
    path: str | None

    def matches_view(self, view: str) -> bool:
        return view in ("", "0", self.path)

    def matches_finding(self, row: dict[str, Any]) -> bool:
        return (
            row.get("type") == "unbounded_selector"
            and row.get("view") == (self.path or "views[0]")
            and row.get("source") == "dashboard.views[0].cards[0].filter.include[0]"
            and row.get("reason") == "no structural bound"
        )


@dataclass(frozen=True)
class ConsumptionReceipt:
    """One server-confirmed native cohort, retained only on its render lease."""

    apply_identity: str
    generation: int
    dashboard: str
    entity_ids: tuple[str, ...]


@dataclass(frozen=True)
class DeviceMembership:
    """Present entity IDs and the registry fields that matched the saved rule."""

    entries: tuple[tuple[str, str, str | None, str | None], ...]

    @property
    def entity_ids(self) -> tuple[str, ...]:
        return tuple(entry[0] for entry in self.entries)


def saved_device_card(config: dict[str, Any] | None) -> DeviceCard | None:
    if not config or "strategy" in config:
        return None
    views = config.get("views")
    if not isinstance(views, list) or not views or not isinstance(views[0], dict):
        return None
    view = views[0]
    cards = view.get("cards")
    if "strategy" in view or not isinstance(cards, list) or not cards:
        return None
    card = cards[0]
    if (
        not isinstance(card, dict)
        or card.keys() != {"type", "card_param", "card", "filter"}
        or card["type"] != "custom:auto-entities"
        or card["card_param"] != "cards"
        or card["card"] != {"type": "grid"}
    ):
        return None
    rules = card["filter"]
    if not isinstance(rules, dict) or rules.keys() != {"include"}:
        return None
    include = rules["include"]
    if not isinstance(include, list) or len(include) != 1:
        return None
    rule = include[0]
    if (
        not isinstance(rule, dict)
        or rule.keys() != {"device", "options"}
        or rule["options"] != {"type": "entity"}
        or not isinstance(device := rule["device"], str)
        or not 1 <= len(device) <= 255
    ):
        return None
    # The retained library's generic device filter also accepts operators,
    # patterns and template syntax. This family requires literal equality.
    if (
        device.startswith(("$$", "<", ">", "=", "!"))
        or (device.startswith("/") and device.endswith("/"))
        or any(marker in device for marker in ("*", "{{", "{%"))
        or _RELATIVE_TIME.search(device)
    ):
        return None
    path = view.get("path")
    if path is not None and (
        not isinstance(path, str) or len(path) > 255 or "/" in path
    ):
        return None
    if any(
        not isinstance(later, dict)
        or (later.get("path") and later["path"] in ("0", path))
        for later in views[1:]
    ):
        return None
    return DeviceCard(device, path)


def current_members(
    hass: HomeAssistant, user: Any, card: DeviceCard
) -> DeviceMembership | None:
    """Resolve the full exact device match among present, readable states."""
    registry = er.async_get(hass)
    devices = dr.async_get(hass)
    entries = []
    # By config entry, because Home Assistant 2026.8 and 2027.9 have no way to
    # list every device in common.
    for device in (
        device
        for owner in hass.config_entries.async_entries()
        for device in dr.async_entries_for_config_entry(devices, owner.entry_id)
    ):
        if card.device not in (device.id, device.name, device.name_by_user):
            continue
        for entry in er.async_entries_for_device(
            registry, device.id, include_disabled_entities=True
        ):
            entity_id = entry.entity_id
            if hass.states.get(entity_id) is None:
                continue
            if not is_entity_id(entity_id) or not user.permissions.check_entity(
                entity_id, POLICY_READ
            ):
                return None
            entries.append((entity_id, device.id, device.name, device.name_by_user))
            if len(entries) > MAX_COHORT:
                return None
    return DeviceMembership(tuple(sorted(entries))) if entries else None
