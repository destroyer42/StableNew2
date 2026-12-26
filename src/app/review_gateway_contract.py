"""The PC's lists of the phone contract.

Written by ``tools/phone_contract.py`` from ``docs/schemas/phone_contract/``. Do not edit: change the source and run the tool.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

#: Every item action.
ACTIONS = frozenset(
    {
        "fix_face",
        "fix_hands",
        "fix_both",
        "more_like_this",
        "another_model",
        "aspect_ratio",
        "prompt_tweak",
        "make_video",
        "rerun_clip",
        "continue_clip",
        "prompt_edit",
        "follow_motion",
        "replay_job",
        "storyboard_from_image",
        "storyboard_from_clip",
        "branch_take",
        "motion_scene",
        "use_picture",
    }
)
#: RG-140 slice 1.
SLICE_ONE_ACTIONS = frozenset(
    {
        "fix_face",
        "fix_hands",
        "fix_both",
        "more_like_this",
    }
)
#: RG-140 slice 2.
SLICE_TWO_ACTIONS = frozenset(
    {
        "another_model",
        "aspect_ratio",
        "prompt_tweak",
        "make_video",
    }
)
#: V1-6: continue a clip. Never offline: no ``queue`` step (RG-160).
CLIP_ACTIONS = frozenset(
    {
        "continue_clip",
    }
)
#: PHONE-CONTROL: compiled by their package's handler (``phone_control.registry``).
EXTENSION_ACTIONS = frozenset(
    {
        "rerun_clip",
        "prompt_edit",
        "follow_motion",
        "replay_job",
        "motion_scene",
        "use_picture",
    }
)
#: PHONE-STORYBOARD: make a Storyboard, or another take of a shot. Never offline either.
STORYBOARD_ACTIONS = frozenset(
    {
        "storyboard_from_image",
        "storyboard_from_clip",
        "branch_take",
    }
)
#: PHONE-BATCH PB-3a: the actions whose requests may name the batch they belong to (``params.batch``).
BATCH_ACTIONS = frozenset(
    {
        "fix_face",
        "fix_hands",
        "fix_both",
    }
)
#: PHONE-BATCH PB-3b: Tweak prompt for many pictures: edits (``params.settings``) and a batch.
TWEAK_BATCH_ACTIONS = frozenset(
    {
        "prompt_edit",
    }
)
#: BATCH-CONTINUE: Continue and Again with changes for many clips, with a batch.
CLIP_BATCH_ACTIONS = frozenset(
    {
        "rerun_clip",
        "continue_clip",
    }
)
#: Their prepare names one of the PC's options (``params.choice``); without one the PC lists them.
CHOICE_ACTIONS = frozenset(
    {
        "another_model",
        "aspect_ratio",
    }
)
#: Their prepare carries one line of the owner's words (``params.text``).
TEXT_ACTIONS = frozenset(
    {
        "prompt_tweak",
        "make_video",
        "continue_clip",
        "storyboard_from_image",
        "storyboard_from_clip",
        "branch_take",
    }
)
#: Always shown before they are made: no ``queue`` step.
SHOWN_ACTIONS = frozenset(
    {
        "continue_clip",
        "storyboard_from_image",
        "storyboard_from_clip",
        "branch_take",
    }
)
#: The members of each control's ``params`` beside the step and its prepare reference.
CONTROL_PARAMS: Mapping[str, frozenset[str]] = {
    "run_pack": frozenset(
        {
            "rows",
            "row_edits",
            "row_slots",
            "settings",
            "settings_version",
            "recipe",
            "assist",
            "row_units",
            "recipe_extras",
            "worker",
        }
    ),
    "recipe_save": frozenset(
        {
            "name",
            "for",
            "values",
            "settings_version",
            "item",
            "revision",
            "copy_of",
        }
    ),
    "recipe_delete": frozenset(),
    "recipe_order": frozenset(
        {
            "order",
            "order_revision",
        }
    ),
    "learning_experiment": frozenset(
        {
            "variable",
            "values",
            "images_per_value",
            "card",
        }
    ),
    "learning_proposal": frozenset(),
    "assist": frozenset(
        {
            "ask",
            "for",
            "text",
            "row",
            "settings",
            "retry",
        }
    ),
    "queue_op": frozenset(
        {
            "op",
        }
    ),
    "lane_op": frozenset(
        {
            "op",
            "action",
            "settings",
            "settings_version",
            "recipe",
        }
    ),
    "learned": frozenset(
        {
            "act",
            "revision",
            "decision",
            "experiment",
        }
    ),
    "motion_harvest": frozenset(
        {
            "first_s",
            "last_s",
            "name",
            "label",
        }
    ),
    "clip_batch": frozenset(
        {
            "settings",
            "settings_version",
            "recipe",
            "item_motion",
        }
    ),
    "use_frame": frozenset(
        {
            "frame",
            "time_s",
        }
    ),
    "item_settings": frozenset(
        {
            "start_picture",
            "again",
        }
    ),
    "pose_set": frozenset(
        {
            "bodies",
            "angles",
            "size",
        }
    ),
    "character_angles": frozenset(
        {
            "character",
            "act",
            "run",
            "angle",
            "editor",
            "rows",
        }
    ),
    "character_pictures": frozenset(
        {
            "character",
            "act",
            "run",
            "made",
            "outfits",
            "places",
            "rows",
        }
    ),
    "character_reference": frozenset(
        {
            "act",
            "character",
            "revision",
            "name",
            "trigger",
            "class_word",
            "build_phrase",
            "confirmed_adult",
            "confirmed_ai_generated",
            "pictures",
            "reference",
        }
    ),
    "character_plan": frozenset(
        {
            "character",
            "revision",
            "focus",
            "use",
        }
    ),
    "lora_labels": frozenset(
        {
            "act",
            "lora",
            "family",
        }
    ),
    "motion_scene_save": frozenset(
        {
            "name",
        }
    ),
    "nightly_check": frozenset(
        {
            "act",
            "name",
            "choice",
        }
    ),
    "pack_words_save": frozenset(
        {
            "row",
            "family",
            "text",
            "negative",
            "use_basic",
        }
    ),
    "file_upload": frozenset(
        {
            "upload_id",
            "purpose",
            "media_type",
            "size",
            "sha256",
        }
    ),
    "recipe_extras": frozenset(
        {
            "revision",
            "positive",
            "negative",
            "loras",
            "favorite",
        }
    ),
}
#: What each control may be about (the member that names it; ``""`` is the empty target).
CONTROL_TARGETS: Mapping[str, frozenset[str]] = {
    "run_pack": frozenset(
        {
            "pack",
        }
    ),
    "recipe_save": frozenset(
        {
            "recipe",
        }
    ),
    "recipe_delete": frozenset(
        {
            "recipe",
        }
    ),
    "recipe_order": frozenset(
        {
            "recipe",
        }
    ),
    "learning_experiment": frozenset(
        {
            "item",
        }
    ),
    "learning_proposal": frozenset(
        {
            "proposal",
        }
    ),
    "assist": frozenset(
        {
            "item",
            "pack",
        }
    ),
    "queue_op": frozenset(
        {
            "job",
            "batch",
            "",
        }
    ),
    "lane_op": frozenset(
        {
            "lane",
        }
    ),
    "learned": frozenset(
        {
            "proposal",
        }
    ),
    "motion_harvest": frozenset(
        {
            "item",
        }
    ),
    "clip_batch": frozenset(
        {
            "items",
        }
    ),
    "use_frame": frozenset(
        {
            "item",
        }
    ),
    "item_settings": frozenset(
        {
            "item",
        }
    ),
    "pose_set": frozenset(
        {
            "",
        }
    ),
    "character_angles": frozenset(
        {
            "",
        }
    ),
    "character_pictures": frozenset(
        {
            "",
        }
    ),
    "character_reference": frozenset(
        {
            "",
        }
    ),
    "character_plan": frozenset(
        {
            "",
        }
    ),
    "lora_labels": frozenset(
        {
            "",
        }
    ),
    "motion_scene_save": frozenset(
        {
            "item",
        }
    ),
    "nightly_check": frozenset(
        {
            "",
        }
    ),
    "pack_words_save": frozenset(
        {
            "pack",
        }
    ),
    "file_upload": frozenset(
        {
            "",
        }
    ),
    "recipe_extras": frozenset(
        {
            "recipe",
        }
    ),
}
#: The steps a control takes, where not all of them.
CONTROL_STEPS: Mapping[str, frozenset[str]] = {
    "assist": frozenset(
        {
            "prepare",
        }
    ),
    "queue_op": frozenset(
        {
            "prepare",
            "confirm",
        }
    ),
    "item_settings": frozenset(
        {
            "prepare",
        }
    ),
    "pose_set": frozenset(
        {
            "prepare",
            "confirm",
        }
    ),
    "pack_words_save": frozenset(
        {
            "prepare",
            "confirm",
        }
    ),
    "file_upload": frozenset(
        {
            "queue",
        }
    ),
}
#: Members a confirm may repeat beside its prepare reference.
CONTROL_CONFIRM_PARAMS: Mapping[str, frozenset[str]] = {
    "queue_op": frozenset(
        {
            "op",
        }
    ),
    "lane_op": frozenset(
        {
            "op",
        }
    ),
}
#: The catalog sections, each its own document.
SECTION_NAME = re.compile(
    r"settings"
    r"|engines"
    r"|packs"
    r"|recipes"
    r"|learning"
    r"|learned"
    r"|queue"
    r"|motion_prompts"
    r"|motions"
    r"|follow_engine"
    r"|replay"
    r"|engine_info"
    r"|assist"
    r"|refpack"
    r"|pose_set"
    r"|ai_looks"
    r"|recipe_forms"
    r"|recipes/[0-9]{1,3}"
    r"|review_lists"
    r"|lanes"
    r"|pack/[0-9a-f]{16}(/[0-9]{1,3})?"
    r"|lanes/[a-z][a-z0-9_]{1,31}/[0-9]{1,3}"
    r"|analytics"
    r"|analytics/[0-9]{1,3}"
    r"|backend_status"
    r"|character_angles"
    r"|character_pictures"
    r"|character_set"
    r"|character_reference"
    r"|character_starts"
    r"|characters"
    r"|clip_rated"
    r"|face_match"
    r"|face_models"
    r"|follow_setting"
    r"|lora_labels"
    r"|model_pages"
    r"|model_pages/[0-9]{1,2}"
    r"|motion_scenes"
    r"|nightly_check"
    r"|pack_fit"
    r"|pack_settings"
    r"|pack_sections"
    r"|pack_words/[0-9a-f]{16}(/[0-9]{1,3})?"
    r"|paint_part"
    r"|uploads"
    r"|picture_loras"
    r"|recipe_extras"
    r"|step_choices"
    r"|use_picture"
    r"|worker_choice"
)
