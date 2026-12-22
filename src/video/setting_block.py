"""A nested block of form settings, read only through the names its reader declares.

Each reader of a block (``controlnet``, ``interpolation``, ...) keeps its names beside its code and reads through this,
so reading a name it did not declare fails. The eval suite refuses every other name from the same declarations.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


class SettingBlock:
    def __init__(self, value: Any, names: tuple[str, ...]) -> None:
        self._values: Mapping[str, Any] = value if isinstance(value, Mapping) else {}
        self._names = names

    def get(self, name: str, default: Any = None) -> Any:
        if name not in self._names:
            raise LookupError(f"setting {name!r} is read but not declared in {self._names}")
        return self._values.get(name, default)
