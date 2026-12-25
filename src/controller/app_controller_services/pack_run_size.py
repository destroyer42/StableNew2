"""KLEIN-COMFY-SIZES: the size the owner chose for a pack whose own size the picked model cannot make.

The sidebar offers the nearest supported size; pressing it keeps one ``PackRunSize`` in the app state until the app closes
or the owner takes it back. Add to Job then swaps exactly that size for that model, and nothing else: a run that comes out
at another size (a changed pack, Base Generation's own size) or on another model keeps what it has. No pack file changes.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from src.controller.app_controller_services.pack_run_settings import same_model
from src.pipeline.site_create_settings import apply_site_settings

Size = tuple[int, int]


@dataclass(frozen=True, slots=True)
class PackRunSize:
    model: str
    asked: Size
    use: Size


def with_run_size(config: dict[str, Any], choice: PackRunSize | None) -> tuple[dict[str, Any], str]:
    """``config`` at the chosen size and the sentence that says so, or ``config`` as it is and no sentence."""

    section = config.get("txt2img")
    if choice is None or not isinstance(section, Mapping):
        return config, ""
    model = str(section.get("model") or section.get("model_name") or "")
    if (section.get("width"), section.get("height")) != choice.asked:
        return config, ""
    if not same_model(model, choice.model):
        return config, ""
    width, height = choice.use
    sized = apply_site_settings(config, {"width": width, "height": height})
    asked = f"{choice.asked[0]}x{choice.asked[1]}"
    return sized, f"This run is {width}x{height}, as you chose, instead of the pack's {asked}."


__all__ = ["PackRunSize", "with_run_size"]
