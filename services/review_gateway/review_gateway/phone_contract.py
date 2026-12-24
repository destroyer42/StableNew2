"""The gateway's lists of the phone contract.

Written by ``tools/phone_contract.py`` from ``docs/schemas/phone_contract/``. Do not edit: change the source and run the tool.
"""

from __future__ import annotations

import re

#: Every item action.
PHONE_ACTIONS = frozenset(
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
#: The actions on a video; every other one takes an image.
VIDEO_ACTIONS = frozenset(
    {
        "rerun_clip",
        "continue_clip",
        "storyboard_from_clip",
        "branch_take",
    }
)
#: PHONE-MOTION PM-3: on an image or a video (the PC checks which it can follow).
EITHER_KIND_ACTIONS = frozenset(
    {
        "follow_motion",
    }
)
#: Every item-less request.
PHONE_CONTROLS = frozenset(
    {
        "run_pack",
        "recipe_save",
        "recipe_delete",
        "recipe_order",
        "learning_experiment",
        "learning_proposal",
        "assist",
        "queue_op",
        "lane_op",
        "learned",
        "motion_harvest",
        "clip_batch",
        "use_frame",
        "item_settings",
        "pose_set",
        "character_pictures",
        "character_plan",
        "motion_scene_save",
        "pack_words_save",
        "file_upload",
        "recipe_extras",
    }
)
#: The controls about a video item.
VIDEO_CONTROLS = frozenset(
    {
        "motion_harvest",
        "use_frame",
        "motion_scene_save",
    }
)
#: The catalog sections' names.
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
    r"|character_pictures"
    r"|character_starts"
    r"|characters"
    r"|face_match"
    r"|face_models"
    r"|model_pages"
    r"|model_pages/[0-9]{1,2}"
    r"|motion_scenes"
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
)
#: The catalog sections the app reads when it opens.
CONTROL_SECTIONS = (
    "settings",
    "engines",
    "packs",
    "recipes",
    "learning",
    "learned",
    "queue",
    "motions",
    "follow_engine",
    "replay",
    "engine_info",
    "assist",
    "ai_looks",
    "pose_set",
    "refpack",
    "review_lists",
    "lanes",
    "backend_status",
    "character_pictures",
    "character_starts",
    "characters",
    "face_match",
    "face_models",
    "motion_scenes",
    "paint_part",
    "recipe_extras",
    "use_picture",
)
#: What ``/sync/health`` says this gateway knows.
FEATURES = (
    "item_batch",
    "item_parent",
    "item_withdraw",
    "item_source",
    "item_input",
    "rating_tasks",
    "deferred_actions",
    "item_info",
    "item_file_name",
    "rework_settings",
    "control_requests",
    "catalog_sections",
    "review_lanes",
    "clip_refusals",
    "item_stage_group",
    "outbox_wait",
    "lane_item_unavailable",
    "learning_loop",
    "clip_ratings",
    "clip_source",
    "lane_hold",
    "clip_helpers",
    "recipe_editor",
    "motion_harvest",
    "motion_media",
    "follow_motion",
    "clip_batch",
    "phone_batch",
    "batch_tweak",
    "batch_clips",
    "queue_batch",
    "queue_runtime_hold",
    "queue_video_hold",
    "use_frame",
    "clip_groups",
    "learning_open",
    "learning_rate_rows",
    "probe_review",
    "replay_job",
    "engine_info",
    "item_settings",
    "pose_set",
    "row_units",
    "queue_inbox",
    "assist_ready",
    "pack_variations",
    "ai_looks",
    "clip_motion",
    "assist_retry",
    "assist_say",
    "movement_setup",
    "pc_notices",
    "queue_order",
    "item_sound",
    "analytics",
    "backend_status",
    "character_pictures",
    "character_starts",
    "characters",
    "character_coach",
    "clip_ltx_lora",
    "clip_end_picture",
    "clip_times",
    "device_grants",
    "device_grant_queue",
    "face_match",
    "face_models",
    "start_picture",
    "clip_again_engine",
    "lane_item_note",
    "model_pages",
    "motion_scene",
    "pack_fit",
    "pack_settings",
    "pack_words",
    "paint_part",
    "pc_runs",
    "phone_upload",
    "picture_loras",
    "push_switch",
    "queue_inbox_decide",
    "rating_outlook",
    "rating_partial",
    "rating_thumbs",
    "rating_reference_thumbs",
    "recipe_extras",
    "step_choices",
    "use_picture",
)
