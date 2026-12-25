"""What the recipe editor shows (Tk-free)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from src.generation_profiles.extras import RecipeExtras


@dataclass(frozen=True)
class RecipeEdit:
    model: str
    name: str
    #: ``True``: the next revision of a Custom recipe; ``False``: a new Custom copy.
    update: bool
    extras: RecipeExtras = field(default_factory=RecipeExtras)
    negative_supported: bool = True
    support_lines: tuple[str, ...] = ()
    policy: Any = None
    #: What a person reads for ``model``, when that is another name (an exact model's title).
    title: str = ""

    @property
    def save_label(self) -> str:
        return "Save recipe" if self.update else "Save as Custom recipe"

    @property
    def explanation(self) -> str:
        start = (
            "This changes the text and LoRAs of the selected Custom recipe; its settings stay as saved. "
            if self.update
            else "The selected profile is read-only, so this saves a Custom copy of it. "
        )
        return (
            start
            + "What you enter here is added whenever this model runs, on top of the PromptPack and the app-wide text. "
            "Saving also makes the recipe this model's favorite."
        )


__all__ = ["RecipeEdit"]
