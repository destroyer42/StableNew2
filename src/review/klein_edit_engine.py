"""The engine and the second reference picture of a Klein edit, in the words both screens use (KLEIN-EDIT-LEFT).

Forge is the engine unless a request names ComfyUI. Only ComfyUI edits from a second picture. The Review tab and the
phone's "Edit prompt" read their labels, order, refusal and Preview lines here, so they say the same.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path, PureWindowsPath
from typing import Any, Final

from src.image_backends import comfy_klein_graphs
from src.image_backends.comfy_klein_profile import KLEIN_COMFY_EDIT_PROFILE
from src.image_backends.forge_klein_profile import KLEIN_EDIT_METADATA_KEY, latest_klein_profile
from src.image_backends.image_backend_types import COMFY_IMAGE_BACKEND_ID, FORGE_IMAGE_BACKEND_ID

MADE_WITH: Final = "Made with"
SECOND_PICTURE: Final = "Second reference picture"
#: ``(id, label)`` in the order both screens list them; the first is the default.
ENGINES: Final = ((FORGE_IMAGE_BACKEND_ID, "Forge"), (COMFY_IMAGE_BACKEND_ID, "ComfyUI"))
ENGINE_HELP: Final = "Forge edits from this picture alone. ComfyUI can also take a second one."
NOT_SET_UP: Final = "ComfyUI is not set up on the PC."


def comfy_problem() -> str:
    """Why ComfyUI cannot make a Klein edit, in plain words without folders, or ``""``.

    Looks at names and sizes of files only. The run checks the engine and the hashes itself.
    """

    try:
        comfy_klein_graphs.comfy_model_folders()
    except (OSError, ValueError):
        return NOT_SET_UP
    return comfy_klein_graphs.klein_comfy_files_problem(KLEIN_COMFY_EDIT_PROFILE) or ""


def edit_request(engine: str = "", second: str | Path | None = None) -> bool | dict[str, Any]:
    """What an item's metadata asks for: ``True`` is the edit on Forge, as it always was.

    A second picture with Forge is passed on, so the compile refuses it in its own words.
    """

    if engine in ("", FORGE_IMAGE_BACKEND_ID) and not second:
        return True
    return {
        "engine": engine or FORGE_IMAGE_BACKEND_ID,
        **({"second_reference": str(second)} if second else {}),
    }


def engine_line(engine: str) -> str:
    """ "Klein runs on Forge with fixed settings: 4 steps, CFG 1.0." """

    comfy = engine == COMFY_IMAGE_BACKEND_ID
    fixed = KLEIN_COMFY_EDIT_PROFILE if comfy else latest_klein_profile()
    return (
        f"Klein runs on {dict(ENGINES)[engine]} with fixed settings: "
        f"{fixed.steps} steps, CFG {fixed.cfg_scale}."
    )


def pictures_line(first: str, second: str = "") -> str:
    return f"Pictures: {first}, then {second}." if second else f"Picture: {first}."


def _edit_of(extra_metadata: Mapping[str, Any]) -> Mapping[str, Any] | None:
    items: Sequence[Any] = (extra_metadata.get("reprocess") or {}).get("source_items") or ()
    for item in items:
        found = (item.get("metadata") or {}).get(KLEIN_EDIT_METADATA_KEY)
        if isinstance(found, Mapping):
            return found
    return None


def job_lines(extra_metadata: Mapping[str, Any] | None) -> list[str]:
    """What Preview says of a compiled Klein edit: its engine and its pictures. Empty for any other job."""

    edit = _edit_of(extra_metadata or {})
    if edit is None:
        return []
    engine = str(edit.get("engine") or FORGE_IMAGE_BACKEND_ID)
    second = PureWindowsPath(str(edit.get("second_reference") or "")).name
    return [
        engine_line(engine),
        pictures_line(str(edit.get("source_image_name") or "the picture"), second),
    ]


__all__ = [
    "ENGINES",
    "ENGINE_HELP",
    "MADE_WITH",
    "NOT_SET_UP",
    "SECOND_PICTURE",
    "comfy_problem",
    "edit_request",
    "engine_line",
    "job_lines",
    "pictures_line",
]
