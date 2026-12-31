"""What the profile library tells an owner when it refuses or cannot save."""

from __future__ import annotations

from typing import Final

EMPTY_OR_TOO_LARGE: Final = "A profile cannot be empty or larger than 128 KiB."
NOT_A_PROFILE: Final = (
    "This text is not a profile. Paste the whole profile, including its "
    "schema, id, version and display_name lines."
)
OLD_FORMAT: Final = (
    "The library only accepts profiles in the current format, "
    'which have the line "schema: 2".'
)
VERSION_KEPT: Final = (
    "This version was not deleted because a profile or panel may still need it."
)
VERSION_GONE: Final = "This version is no longer in the library. Choose another one."
IN_ANOTHER_PROFILE: Final = (
    "This YAML already exists in another custom profile. Change it before "
    "saving, or select Discard edits to keep this profile as it was."
)
SHUTTING_DOWN: Final = "Home Assistant is shutting down. Try again when it is running."
LIBRARY_NOT_SAVED: Final = (
    "Home Assistant could not save the profile library. Check that "
    "Home Assistant has free disk space, then try again."
)
RECORDS_NOT_SAVED: Final = (
    "Home Assistant could not save its profile records. Check that "
    "Home Assistant has free disk space, then try again."
)
RECORDS_UNAVAILABLE: Final = (
    "Home Assistant cannot use its saved profile records now. If a "
    "storage warning shows at the top of this page, follow it. "
    "Otherwise restart Home Assistant, then try again."
)


def missing_field(field: str) -> str:
    """Name the line a profile needs, and how to write it."""
    return (
        f"The profile needs a {field} of at most 256 characters. "
        'Put a number or date in quotes, like "1.0".'
    )
