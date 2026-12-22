"""What a saved recipe adds to every job of its model: prompt text and LoRAs (MODEL-RECIPE-EXTRAS).

Pure data. The compiler adds them (``src/pipeline/recipe_extras.py``); nothing here reads files or knows a model.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

TEXT_MAX = 4000
LORAS_MAX = 10
STRENGTH_LIMIT = 5.0


class RecipeExtrasError(ValueError):
    """Extras that cannot be saved or added, in words for the owner."""


def _one_line(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise RecipeExtrasError(f"The {label} must be text.")
    text = " ".join(value.split())
    if len(text) > TEXT_MAX:
        raise RecipeExtrasError(f"The {label} is longer than {TEXT_MAX} characters.")
    if "<lora:" in text.lower():
        raise RecipeExtrasError(f"Add LoRAs in the LoRA list, not as a tag in the {label}.")
    return text


@dataclass(frozen=True)
class RecipeExtras:
    positive: str = ""
    negative: str = ""
    loras: tuple[tuple[str, float], ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "positive", _one_line(self.positive, "positive text"))
        object.__setattr__(self, "negative", _one_line(self.negative, "negative text"))
        clean: list[tuple[str, float]] = []
        seen: set[str] = set()
        for name, strength in self.loras:
            if not isinstance(name, str) or not name.strip() or any(c in name for c in "<>:\n"):
                raise RecipeExtrasError("A LoRA needs a plain name.")
            if (
                isinstance(strength, bool)
                or not isinstance(strength, (int, float))
                or not math.isfinite(strength)
                or abs(strength) > STRENGTH_LIMIT
            ):
                raise RecipeExtrasError(
                    f"The strength of LoRA '{name}' must be a number from -{STRENGTH_LIMIT:g} to {STRENGTH_LIMIT:g}."
                )
            if name.strip().lower() in seen:
                raise RecipeExtrasError(f"LoRA '{name.strip()}' is in the list twice.")
            seen.add(name.strip().lower())
            clean.append((name.strip(), float(strength)))
        if len(clean) > LORAS_MAX:
            raise RecipeExtrasError(f"A recipe holds at most {LORAS_MAX} LoRAs.")
        object.__setattr__(self, "loras", tuple(clean))

    def __bool__(self) -> bool:
        return bool(self.positive or self.negative or self.loras)

    def to_dict(self) -> dict[str, Any]:
        return {
            "positive": self.positive,
            "negative": self.negative,
            "loras": [{"name": name, "strength": strength} for name, strength in self.loras],
        }

    @classmethod
    def from_dict(cls, data: Any) -> RecipeExtras:
        if not isinstance(data, Mapping):
            raise RecipeExtrasError("A recipe's extras must be an object.")
        loras = data.get("loras", [])
        if not isinstance(loras, Sequence) or isinstance(loras, str):
            raise RecipeExtrasError("A recipe's LoRAs must be a list.")
        if any(not isinstance(item, Mapping) for item in loras):
            raise RecipeExtrasError("A recipe's LoRA must have a name and a strength.")
        return cls(
            data.get("positive", ""),
            data.get("negative", ""),
            tuple((item.get("name", ""), item.get("strength")) for item in loras),
        )


__all__ = ["RecipeExtras", "RecipeExtrasError"]
