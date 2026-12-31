"""The Assist sounds every panel follows unless it chooses its own.

One setting so far, whether a panel plays a soft sound while Assist works out
its answer (``settings.assist``). It is a group of its own because the central
voice record (``shared_settings``) allows no panel its own value. A panel that
follows it sends the hello field ``assist_central``; one with no microphone
reports the key as unavailable. The mechanism is ``central_settings``.
"""

from __future__ import annotations

from typing import Final

from .bluetooth_settings import panel_value, valid_value
from .central_group import CentralGroup

THINKING_SOUND: Final = "voice_thinking_sound"


ASSIST: Final = CentralGroup(
    name="assist",
    keys=(THINKING_SOUND,),
    defaults={THINKING_SOUND: True},
    check=valid_value,
    read=panel_value,
    reset_refused="assist_reset_refused",
)
