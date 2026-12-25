"""The two extra settings of the phone's Klein edit: "Made with" and the second reference picture (KLEIN-EDIT-LEFT).

The words and the order are the PC's own (``src.review.klein_edit_engine``). ``engine`` is a choice only when ComfyUI can
make the edit; else it is a fixed "Forge" whose help says why not. The phone names the second picture as it names any
other: a published item's id and SHA-256, never a path. It is found and hashed again here. A page from before these
settings draws ``engine`` as any other setting and never sends a second picture.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from src.app.phone_control.descriptors import choice_entry, entry
from src.app.phone_control.item_files import resolve_item
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.image_backends.comfy_klein_edit import freeze_reference
from src.image_backends.comfy_klein_profile import KLEIN_COMFY_EDIT_PROFILE
from src.image_backends.forge_klein_profile import KleinProfileError
from src.image_backends.image_backend_types import COMFY_IMAGE_BACKEND_ID, FORGE_IMAGE_BACKEND_ID
from src.review.klein_edit_engine import (
    ENGINE_HELP,
    ENGINES,
    MADE_WITH,
    comfy_problem,
    engine_line,
    pictures_line,
)

ENGINE_KEY: Final = "engine"
ID_KEY: Final = "second_library_id"
SHA_KEY: Final = "second_sha256"
_KEYS: Final = frozenset({ENGINE_KEY, ID_KEY, SHA_KEY})
_HELP_MAX: Final = 200

FORGE_TAKES_ONE: Final = "A second reference picture needs ComfyUI; Forge edits from one."
GONE: Final = "The second reference picture is not on the PC any more. Choose another."
CHANGED: Final = (
    "The second reference picture changed on the PC since you chose it. Choose it again."
)


def engine_setting() -> dict[str, Any]:
    """The ``engine`` descriptor as this PC can offer it now."""

    problem = comfy_problem()
    if problem:
        why = f"ComfyUI cannot be chosen: {problem}"
        if len(why) > _HELP_MAX:
            why = why[: _HELP_MAX - 10].rpartition(", ")[0] + " and more."
        return entry(ENGINE_KEY, MADE_WITH, "fixed", default=dict(ENGINES)[ENGINES[0][0]], help=why)
    return entry(
        ENGINE_KEY,
        MADE_WITH,
        "choice",
        choices=[choice_entry(name, label) for name, label in ENGINES],
        default=ENGINES[0][0],
        help=ENGINE_HELP,
    )


@dataclass(frozen=True)
class ComfyEdit:
    """A Klein edit on ComfyUI, checked: the size of its picture and its second reference picture."""

    size: tuple[int, int]
    second: Path | None
    settings: dict[str, str]

    @property
    def compile_options(self) -> dict[str, Any]:
        return {"engine": COMFY_IMAGE_BACKEND_ID, "second": self.second}

    @property
    def identity(self) -> tuple[str, ...]:
        return (COMFY_IMAGE_BACKEND_ID, self.settings.get(SHA_KEY, ""))

    @property
    def lines(self) -> tuple[str, str]:
        second = "the second reference picture you chose" if self.second else ""
        return engine_line(COMFY_IMAGE_BACKEND_ID), pictures_line("this picture", second)


def check(requested: Mapping[str, Any]) -> None:
    """Refuse a setting or an engine a Klein edit does not have."""

    if set(requested) - _KEYS:
        raise ActionRefused("setting_unknown")
    if requested.get(ENGINE_KEY, FORGE_IMAGE_BACKEND_ID) not in dict(ENGINES):
        raise ActionRefused("setting_invalid")


def take(context: ControlContext, path: Path, requested: Mapping[str, Any]) -> ComfyEdit | None:
    """The edit on ComfyUI a phone asked for; ``None`` is the edit on Forge.

    ``KleinProfileError`` says in plain words what ComfyUI cannot do or take.
    """

    picked = {key: requested[key] for key in (ID_KEY, SHA_KEY) if key in requested}
    if requested.get(ENGINE_KEY, FORGE_IMAGE_BACKEND_ID) != COMFY_IMAGE_BACKEND_ID:
        if picked:
            raise KleinProfileError(FORGE_TAKES_ONE)
        return None
    problem = comfy_problem()
    if problem:
        raise KleinProfileError(problem)
    first = freeze_reference(KLEIN_COMFY_EDIT_PROFILE, path, "picture to edit")
    second = _second(context, picked) if picked else None
    return ComfyEdit(
        (first.width, first.height), second, {ENGINE_KEY: COMFY_IMAGE_BACKEND_ID, **picked}
    )


def _second(context: ControlContext, picked: Mapping[str, Any]) -> Path:
    item, digest = picked.get(ID_KEY), picked.get(SHA_KEY)
    if not (isinstance(item, str) and item and isinstance(digest, str) and digest):
        raise ActionRefused("setting_invalid")
    if context.ledger is None or context.output_root is None:
        raise ActionRefused("control_unavailable")
    try:
        path, _ = resolve_item(context.ledger, context.output_root, item, digest)
    except ActionRefused as error:
        raise KleinProfileError(CHANGED if error.detail == "source_changed" else GONE) from error
    try:
        freeze_reference(KLEIN_COMFY_EDIT_PROFILE, path, "second reference picture")
    except KleinProfileError as error:
        raise KleinProfileError(str(error).replace(str(path), path.name)) from error
    return path


__all__ = ["ENGINE_KEY", "ID_KEY", "SHA_KEY", "ComfyEdit", "check", "engine_setting", "take"]
