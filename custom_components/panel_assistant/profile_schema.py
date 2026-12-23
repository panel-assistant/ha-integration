"""What a device profile may say, as the app that reads profiles defines it.

``profile_schema.json`` is a byte copy of the app's ``docs/profiles/schema.json``,
which is generated from its field definitions. Names and bounds are read from
here, never repeated, so a new one arrives with the file. A profile that this
file does not allow is still the app's to refuse: a custom profile may come from
a newer app.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Final

SCHEMA_PATH: Final = Path(__file__).with_name("profile_schema.json")
SCHEMA: Final[dict[str, Any]] = json.loads(SCHEMA_PATH.read_bytes())
FIELDS: Final[dict[str, dict[str, Any]]] = {
    field["path"]: field for field in SCHEMA["fields"]
}


def field_values(path: str) -> tuple[str, ...]:
    """Return the names a field accepts, in the app's order."""
    return tuple(FIELDS[path]["values"])


def field_pattern(path: str) -> re.Pattern[str]:
    """Return the expression each of a field's strings matches in full.

    The app matches whole strings, where Python's ``$`` would allow a newline.
    """
    return re.compile(FIELDS[path]["pattern"].removesuffix("$") + r"\Z")
