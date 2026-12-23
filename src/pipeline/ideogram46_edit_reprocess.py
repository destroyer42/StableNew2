"""An Ideogram 4.6 edit of one picture as a normal Review/reprocess job (IMG-IDEOGRAM46-EDIT).

The sibling of ``klein_edit_reprocess``. The edit is asked for explicitly
(``ReprocessSourceItem.metadata[IDEOGRAM46_EDIT_METADATA_KEY]``), never inferred from a picture. The result is an ordinary
immutable reprocess NJR whose stage chain is exactly ``img2img`` on ComfyUI, frozen to the edit profile and carrying one
source picture by name, SHA-256 and size.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from src.image_backends.comfy_ideogram46_edit import (
    IDEOGRAM46_EDIT_METADATA_KEY,
    check_edit_instruction,
    freeze_edit_source,
    ideogram46_edit_config,
)
from src.image_backends.comfy_ideogram46_profile import (
    IDEOGRAM46_EDIT_PROFILE,
    IDEOGRAM46_EDIT_STAGES,
    Ideogram46ProfileError,
)
from src.image_backends.forge_klein_profile import (
    KLEIN_EDIT_METADATA_KEY,
    MODE_SINGLE_REFERENCE_EDIT,
)

if TYPE_CHECKING:
    from src.pipeline.reprocess_builder import ReprocessSourceItem


def is_ideogram46_edit_item(item: Any) -> bool:
    metadata = getattr(item, "metadata", None)
    return isinstance(metadata, dict) and bool(metadata.get(IDEOGRAM46_EDIT_METADATA_KEY))


def prepare_ideogram46_edit_item(
    item: ReprocessSourceItem, stages: list[str]
) -> tuple[ReprocessSourceItem, dict[str, Any]]:
    """Return the frozen item and reprocess config of one edit, or raise ``Ideogram46ProfileError``.

    Validation runs here, so the operator gets the reason before anything is queued.
    """

    profile = IDEOGRAM46_EDIT_PROFILE
    if item.metadata and item.metadata.get(KLEIN_EDIT_METADATA_KEY):
        raise Ideogram46ProfileError("Choose one edit: Klein or Ideogram 4.6, not both.")
    if tuple(stages) != IDEOGRAM46_EDIT_STAGES:
        raise Ideogram46ProfileError(f"{profile.display_name} edits a picture with img2img only.")
    if item.image_edit is not None:
        raise Ideogram46ProfileError(f"{profile.display_name} takes no mask with an edit.")
    check_edit_instruction(profile, item.prompt)
    source = freeze_edit_source(profile, item.input_image_path)
    metadata = dict(item.metadata or {})
    metadata[IDEOGRAM46_EDIT_METADATA_KEY] = {
        "model_profile": profile.reference(),
        "mode": MODE_SINGLE_REFERENCE_EDIT,
        "source_image_name": source.name,
        "source_image_sha256": source.sha256,
        "source_width": source.width,
        "source_height": source.height,
    }
    frozen = replace(
        item,
        negative_prompt="",
        model=profile.model_name,
        vae=None,
        config={},
        metadata=metadata,
        image_edit=None,
    )
    return frozen, ideogram46_edit_config(source)


__all__ = ["is_ideogram46_edit_item", "prepare_ideogram46_edit_item"]
