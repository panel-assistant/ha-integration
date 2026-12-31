"""Find the lines in which Home Assistant blames Panel Assistant for its own code.

Home Assistant logs a deprecation or an incorrect use of its code as an ordinary
warning. It does not raise a Python warning, so nothing fails when it does.
"""

from __future__ import annotations

import logging
import re

# Home Assistant's wording, not only our name: our own loggers warn too. Reports
# about slowness are left out, because a busy test runner can cause those.
_NAMES_PANEL_ASSISTANT = re.compile(
    # helpers/deprecation.py: a constant, alias, function, class or argument.
    r"The deprecated .* from panel_assistant\."
    # helpers/frame.py, and util/loop.py for a call that blocks the event loop.
    r"|Detected .*\bintegration 'panel_assistant'"
    # An entity or flow class of ours, named as module::class.
    r"|\bcustom_components\.panel_assistant\b[\w.]*::\S+ "
    r"(?:provides the deprecated|is overriding the deprecated|calls) "
    # helpers/entity.py and the entity platforms.
    r"|<class 'custom_components\.panel_assistant\b.*'>\) "
    r"(?:is using|is updating its capabilities|has translation placeholders"
    r"|does not have a platform)"
    # The registries and config entries.
    r"|\b(?:from|of|for) integration panel_assistant\b.*\bplease "
)


def names_panel_assistant(text: str) -> bool:
    """Whether Home Assistant's log text blames Panel Assistant."""
    return _NAMES_PANEL_ASSISTANT.search(text) is not None


class CoreDeprecations(logging.Handler):
    """Keep every such message until a test reports it."""

    def __init__(self) -> None:
        super().__init__()
        self.found: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        if names_panel_assistant(message := record.getMessage()):
            self.found.append(message)
