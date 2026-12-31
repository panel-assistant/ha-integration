"""Replace one of Panel Assistant's functions wherever its modules hold it.

A module that imports a function by name keeps its own reference, so patching
the module that defines it misses that caller. Which module calls a function is
not what a test is about; these helpers replace it for all of them.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from importlib import import_module
from types import ModuleType
from typing import Any
from unittest.mock import patch

import pytest

PACKAGE = "custom_components.panel_assistant"


def set_everywhere(
    monkeypatch: pytest.MonkeyPatch, module: ModuleType, name: str, value: Any
) -> None:
    """``monkeypatch.setattr`` for every module that holds ``module.name``."""
    original = getattr(module, name)
    for holder in [
        loaded
        for key, loaded in sys.modules.items()
        if key == PACKAGE or key.startswith(f"{PACKAGE}.")
    ]:
        for bound in [key for key, held in vars(holder).items() if held is original]:
            monkeypatch.setattr(holder, bound, value)


@contextmanager
def patch_everywhere(target: str, *args: Any, **kwargs: Any) -> Iterator[Any]:
    """``patch`` for every module that holds the target."""
    module = import_module(target.rpartition(".")[0])
    name = target.rpartition(".")[2]
    original = getattr(module, name)
    with pytest.MonkeyPatch.context() as others, patch(target, *args, **kwargs) as new:
        replacement = getattr(module, name)
        setattr(module, name, original)
        set_everywhere(others, module, name, replacement)
        yield new
