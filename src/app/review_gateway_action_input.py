"""What the handlers of one phone action get besides the picture: an action request without its step.

Split from ``review_gateway_protocol``, which offers it under the same name.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ActionInput:
    """What a prepare chose: an option id, the owner's words and changed settings. A confirm reuses the prepare's."""

    choice: str = ""
    text: str = ""
    settings: tuple[tuple[str, Any], ...] = ()
    settings_version: int | None = None
    recipe: tuple[str, int] | None = None
    variants: tuple[str, tuple[Any, ...]] | None = None
    suggestion: str = ""
    batch: tuple[str, int, int] | None = None
    drawing: Mapping[str, Any] | None = None

    @classmethod
    def of(cls, request: Any) -> ActionInput:
        return cls(
            getattr(request, "choice", ""),
            getattr(request, "text", "").strip(),
            request.settings,
            request.settings_version,
            request.recipe,
            getattr(request, "variants", None),
            request.suggestion,
            getattr(request, "batch", None),
            getattr(request, "drawing", None),
        )
