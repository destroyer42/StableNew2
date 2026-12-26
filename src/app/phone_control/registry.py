"""Which module handles each control and extended action (design 5.3). Every one is named here already, so a package
changes only its own module.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from src.app.phone_control import (
    assist,
    character_angles,
    character_pictures,
    character_reference,
    characters,
    clip_batch,
    clips,
    file_upload,
    follow,
    frame_still,
    item_settings,
    lane_ops,
    learned,
    learning,
    lora_labels,
    motion_harvest,
    motion_scenes,
    nightly,
    pack_words,
    pose_set,
    prompt_edit,
    queue_ops,
    recipe_extras,
    recipes,
    replay_job,
    storyboards,
    use_picture,
    worker_choice,
)
from src.app.phone_control.plan import ControlHandler

CONTROLS: Mapping[str, ControlHandler] = MappingProxyType(
    {
        "run_pack": worker_choice.HANDLER,  # FARM-PHONE-WORKER-CHOICE
        "recipe_save": recipes.HANDLER,
        "recipe_delete": recipes.HANDLER,
        "recipe_order": recipes.HANDLER,
        "recipe_extras": recipe_extras.HANDLER,
        "learning_experiment": learning.HANDLER,
        "learning_proposal": learning.HANDLER,
        "assist": assist.HANDLER,
        "queue_op": queue_ops.HANDLER,
        "lane_op": lane_ops.HANDLER,
        "learned": learned.HANDLER,
        "motion_harvest": motion_harvest.HANDLER,
        "motion_scene_save": motion_scenes.HANDLER,  # MOTION-SCENE
        "use_frame": frame_still.HANDLER,  # CLIP-REVIEW CR-4
        "clip_batch": clip_batch.HANDLER,  # PHONE-BATCH PB-2
        "item_settings": item_settings.HANDLER,  # MORE-INFO-2
        "pose_set": pose_set.HANDLER,  # REFPACK-POSE-SET
        "pack_words_save": pack_words.HANDLER,  # PMF-5
        "file_upload": file_upload.HANDLER,  # PHONE-UPLOAD
        "character_plan": characters.HANDLER,  # CTW-1
        "character_pictures": character_pictures.HANDLER,  # CHAR-TRAIN-3B1
        "character_reference": character_reference.HANDLER,  # CTW-2
        "character_angles": character_angles.HANDLER,  # CTW-3
        "lora_labels": lora_labels.HANDLER,  # LORA-LABEL-IN-APP
        "nightly_check": nightly.HANDLER,  # NIGHTLY-RUN-PHONE
    }
)
#: Actions a package compiles when they carry settings or variants; the new ones (``EXTENSION_ACTIONS``) and
#: ``continue_clip`` always.
ACTIONS: Mapping[str, ControlHandler] = MappingProxyType(
    {
        "prompt_edit": prompt_edit.HANDLER,
        "prompt_tweak": prompt_edit.HANDLER,
        "more_like_this": prompt_edit.HANDLER,
        "rerun_clip": clips.HANDLER,
        "make_video": clips.HANDLER,
        "continue_clip": clips.HANDLER,
        "follow_motion": follow.HANDLER,
        "motion_scene": motion_scenes.HANDLER,  # MOTION-SCENE
        "replay_job": replay_job.HANDLER,  # PHONE-RERUN
        "use_picture": use_picture.HANDLER,  # PHONE-PICTURE-TOOLS
        "storyboard_from_image": storyboards.HANDLER,  # PHONE-STORYBOARD
        "storyboard_from_clip": storyboards.HANDLER,
        "branch_take": storyboards.HANDLER,
    }
)


def handlers() -> tuple[ControlHandler, ...]:
    """Each handler once, in a stable order."""

    return tuple(dict.fromkeys((*CONTROLS.values(), *ACTIONS.values())))


__all__ = ["ACTIONS", "CONTROLS", "handlers"]
