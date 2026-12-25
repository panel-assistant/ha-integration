"""One group of settings Home Assistant holds for every panel."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import voluptuous as vol

from .transport_sessions import PanelSession, session_manages


@dataclass(frozen=True, slots=True)
class CentralPanel:
    """What one connected panel that follows a group reports."""

    entry_id: str
    panel: str
    values: dict[str, Any]
    own: frozenset[str]
    unavailable: frozenset[str]
    # Whether Ambient can work on the panel (renderer group); None when not said.
    ambient: bool | None = None
    # The All panels values the panel has applied; None when none, or unusable.
    fleet: dict[str, Any] | None = None
    # Per key whose choices the panel reports, the values it accepts; a key
    # is missing when the panel did not say.
    options: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    # What the group reads besides (``CentralGroup.extra``).
    extra: Mapping[str, Any] = field(default_factory=dict)


def _tied_first(votes: list[Any], default: Any) -> Any:
    """Most used; a tie goes to the default when tied, else the first vote."""
    counts = Counter(votes)
    most = max(counts.values())
    tied = [value for value in votes if counts[value] == most]
    return default if default in tied else tied[0]


@dataclass(frozen=True, slots=True)
class CentralGroup:
    """One group of central settings: its keys and what differs between groups."""

    # The section of ``shared_settings.apply``, the sidebar topic and the
    # WebSocket commands' name.
    name: str
    keys: tuple[str, ...]
    defaults: Mapping[str, Any]
    # One key's value as sent to a panel, or ``vol.Invalid``. Shape only: a
    # saved or reported value is checked without any panel to ask.
    check: Callable[[str, Any], Any]
    # A value a panel reports (often its stored string), as sent; None if unusable.
    read: Callable[[str, Any], Any]
    # What a Reset error is called when the panel keeps its own value.
    reset_refused: str
    # Keys whose All panels value is not the most used one: per key, the
    # value from the votes of the panels that offer it (never empty).
    seed_rules: Mapping[str, Callable[[list[Any]], Any]] = field(default_factory=dict)
    # Keys whose choices each panel reports in its settings' descriptions:
    # only a value every reporting panel accepts may be sent.
    reported_options: tuple[str, ...] = ()
    # What the group reads besides, from a panel's ``settings``, its status block
    # and its session.
    extra: (
        Callable[
            [Mapping[str, Any], Mapping[str, Any], PanelSession], Mapping[str, Any]
        ]
        | None
    ) = None
    # What the group's card shows besides, from the panels that answered.
    view_extra: Callable[[list[CentralPanel]], dict[str, Any]] | None = None
    # A Differs line's extra fields for one panel and key.
    differs_extra: Callable[[CentralPanel, str], dict[str, Any]] | None = None

    @property
    def status_key(self) -> str:
        """The hello field, the session's flag and the panel's status block."""
        return f"{self.name}_central"

    @property
    def own_clear(self) -> str:
        """The panel's managed setting that drops one key from its own values."""
        return f"{self.name}_own_clear"

    def valid_value(self, key: str, value: Any) -> Any:
        """One key's value as sent to a panel, or ``vol.Invalid``."""
        if key not in self.keys:
            raise vol.Invalid(f"not a central {self.name} setting")
        return self.check(key, value)

    def valid(self, value: Any) -> dict[str, Any]:
        """The wire shape: every key, each valid, nothing else; or ``vol.Invalid``."""
        if not isinstance(value, dict) or set(value) != set(self.keys):
            raise vol.Invalid(f"expected the {len(self.keys)} {self.name} settings")
        return {key: self.valid_value(key, value[key]) for key in self.keys}

    def choices(self, panels: Iterable[CentralPanel], key: str) -> list[str]:
        """The values every panel that reported its choices for ``key`` accepts.

        In the first reporting panel's order. With no report, only the default:
        Panel Assistant keeps no list of its own.
        """
        reported = [
            panel.options[key]
            for panel in sorted(panels, key=_by_name)
            if key in panel.options
        ]
        if not reported:
            return [self.defaults[key]]
        common = set(reported[0]).intersection(*reported[1:])
        return [value for value in reported[0] if value in common]

    def seed(self, panels: Iterable[CentralPanel]) -> dict[str, Any] | None:
        """The first All panels values; None when there is no panel to take them from.

        The one place the seeding policy lives: per key, the value most of the
        panels use now. A tie goes to the default when it is among the tied
        values, else to the value of the first of the tied panels by name. A
        panel that does not offer a key, or reports no usable value, has no say
        on it. A key with its own rule takes it; a value some panel would refuse
        is never sent, so it falls back to the default.
        """
        panels = sorted(panels, key=_by_name)
        if not panels:
            return None
        seeded: dict[str, Any] = {}
        for key in self.keys:
            votes = [
                panel.values[key]
                for panel in panels
                if key not in panel.unavailable and panel.values.get(key) is not None
            ]
            if not votes:
                seeded[key] = self.defaults[key]
            elif (rule := self.seed_rules.get(key)) is not None:
                seeded[key] = rule(votes)
            else:
                seeded[key] = _tied_first(votes, self.defaults[key])
            if key in self.reported_options and seeded[key] not in self.choices(
                panels, key
            ):
                seeded[key] = self.defaults[key]
        return self.valid(seeded)

    def follows(self, session: PanelSession | None) -> bool:
        """Whether the panel takes this group's settings in its session."""
        return (
            session is not None
            and getattr(session, self.status_key) is True
            and session.shared_settings_offer is not None
            and session_manages(session)
        )


def _by_name(panel: CentralPanel) -> tuple[str, str]:
    return (panel.panel.casefold(), panel.entry_id)
