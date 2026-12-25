"""A Qwen edit of one picture as a normal Review/reprocess job (QWEN-EDIT-APP).

The sibling of ``klein_edit_reprocess`` and ``ideogram46_edit_reprocess``. The edit is asked for explicitly
(``ReprocessSourceItem.metadata[QWEN_EDIT_METADATA_KEY]``), never inferred. The result is an ordinary immutable reprocess NJR
whose stage chain is exactly ``img2img`` on ComfyUI, frozen to the edit profile and carrying one source picture, and the setting
picture when the request names one (``{"setting_picture": path}``).
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from src.image_backends.comfy_ideogram46_edit import IDEOGRAM46_EDIT_METADATA_KEY
from src.image_backends.comfy_qwen_edit import (
    QWEN_EDIT_GRAPH,
    QWEN_EDIT_METADATA_KEY,
    QWEN_EDIT_PROFILE,
    QWEN_EDIT_STAGES,
    QwenEditProfileError,
    check_edit_instruction,
    edit_output_size,
    freeze_edit_setting,
    freeze_edit_source,
    qwen_edit_config,
    require_qwen_edit_files,
)
from src.image_backends.forge_klein_profile import (
    KLEIN_EDIT_METADATA_KEY,
    MODE_SINGLE_REFERENCE_EDIT,
)

if TYPE_CHECKING:
    from src.pipeline.reprocess_builder import ReprocessSourceItem


def is_qwen_edit_item(item: Any) -> bool:
    metadata = getattr(item, "metadata", None)
    return isinstance(metadata, dict) and bool(metadata.get(QWEN_EDIT_METADATA_KEY))


def prepare_qwen_edit_item(
    item: ReprocessSourceItem, stages: list[str]
) -> tuple[ReprocessSourceItem, dict[str, Any]]:
    """Return the frozen item and reprocess config of one edit, or raise ``QwenEditProfileError``.

    Validation runs here, missing model files included, so the operator gets the reason before anything is queued.
    """

    profile = QWEN_EDIT_PROFILE
    metadata = dict(item.metadata or {})
    if metadata.get(KLEIN_EDIT_METADATA_KEY) or metadata.get(IDEOGRAM46_EDIT_METADATA_KEY):
        raise QwenEditProfileError("Choose one edit: Klein, Ideogram 4.6 or Qwen.")
    if tuple(stages) != QWEN_EDIT_STAGES:
        raise QwenEditProfileError(f"{profile.display_name} edits a picture with img2img only.")
    if item.image_edit is not None:
        raise QwenEditProfileError(f"{profile.display_name} takes no mask with an edit.")
    check_edit_instruction(profile, item.prompt)
    source = freeze_edit_source(profile, item.input_image_path)
    request = metadata[QWEN_EDIT_METADATA_KEY]
    chosen = request.get("setting_picture") if isinstance(request, dict) else None
    setting = freeze_edit_setting(chosen) if chosen else None
    require_qwen_edit_files(profile)
    width, height = edit_output_size(source.width, source.height)
    metadata[QWEN_EDIT_METADATA_KEY] = {
        "model_profile": profile.reference(),
        "mode": MODE_SINGLE_REFERENCE_EDIT,
        "graph": QWEN_EDIT_GRAPH.reference(),
        "files": {asset.filename: asset.sha256 for asset in profile.assets},
        "source_image_name": source.name,
        "source_image_sha256": source.sha256,
        "source_width": source.width,
        "source_height": source.height,
        "output_width": width,
        "output_height": height,
        **(
            {"setting_image_name": setting.name, "setting_image_sha256": setting.sha256}
            if setting
            else {}
        ),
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
    return frozen, qwen_edit_config(source, setting)


__all__ = ["is_qwen_edit_item", "prepare_qwen_edit_item"]
