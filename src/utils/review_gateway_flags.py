"""The PC's names for the flags a gateway lists in ``/sync/health``.

Written by ``tools/phone_contract.py`` from ``docs/schemas/phone_contract/``. Do not edit: change the source and run the tool.
"""

from __future__ import annotations

from typing import Final

ITEM_BATCH: Final = "item_batch"
ITEM_PARENT: Final = "item_parent"
ITEM_WITHDRAW: Final = "item_withdraw"
ITEM_SOURCE: Final = "item_source"
ITEM_INPUT: Final = "item_input"
RATING_TASKS: Final = "rating_tasks"
DEFERRED_ACTIONS: Final = "deferred_actions"
ITEM_INFO: Final = "item_info"
ITEM_FILE_NAME: Final = "item_file_name"
REWORK_SETTINGS: Final = "rework_settings"
CONTROL_REQUESTS: Final = "control_requests"
CATALOG_SECTIONS: Final = "catalog_sections"
REVIEW_LANES: Final = "review_lanes"
CLIP_REFUSALS: Final = "clip_refusals"
ITEM_STAGE_GROUP: Final = "item_stage_group"
OUTBOX_WAIT: Final = "outbox_wait"
LANE_ITEM_UNAVAILABLE: Final = "lane_item_unavailable"
LEARNING_LOOP: Final = "learning_loop"
CLIP_RATINGS: Final = "clip_ratings"
CLIP_SOURCE: Final = "clip_source"
LANE_HOLD: Final = "lane_hold"
CLIP_HELPERS: Final = "clip_helpers"
RECIPE_EDITOR: Final = "recipe_editor"
MOTION_HARVEST: Final = "motion_harvest"
MOTION_MEDIA: Final = "motion_media"
FOLLOW_MOTION: Final = "follow_motion"
CLIP_BATCH: Final = "clip_batch"
PHONE_BATCH: Final = "phone_batch"
BATCH_TWEAK: Final = "batch_tweak"
BATCH_CLIPS: Final = "batch_clips"
QUEUE_BATCH: Final = "queue_batch"
QUEUE_RUNTIME_HOLD: Final = "queue_runtime_hold"
QUEUE_VIDEO_HOLD: Final = "queue_video_hold"
USE_FRAME: Final = "use_frame"
CLIP_GROUPS: Final = "clip_groups"
LEARNING_OPEN: Final = "learning_open"
LEARNING_RATE_ROWS: Final = "learning_rate_rows"
PROBE_REVIEW: Final = "probe_review"
REPLAY_JOB: Final = "replay_job"
ENGINE_INFO: Final = "engine_info"
ITEM_SETTINGS: Final = "item_settings"
POSE_SET: Final = "pose_set"
ROW_UNITS: Final = "row_units"
QUEUE_INBOX: Final = "queue_inbox"
ASSIST_READY: Final = "assist_ready"
PACK_VARIATIONS: Final = "pack_variations"
AI_LOOKS: Final = "ai_looks"
CLIP_MOTION: Final = "clip_motion"
ASSIST_RETRY: Final = "assist_retry"
ASSIST_SAY: Final = "assist_say"
MOVEMENT_SETUP: Final = "movement_setup"
PC_NOTICES: Final = "pc_notices"
QUEUE_ORDER: Final = "queue_order"
ITEM_SOUND: Final = "item_sound"
ANALYTICS: Final = "analytics"
BACKEND_STATUS: Final = "backend_status"
CHARACTER_ANGLES: Final = "character_angles"
CHARACTER_PICTURES: Final = "character_pictures"
CHARACTER_SET: Final = "character_set"
CHARACTER_REFERENCE: Final = "character_reference"
CHARACTER_STARTS: Final = "character_starts"
CHARACTERS: Final = "characters"
CHARACTER_COACH: Final = "character_coach"
CLIP_RATED: Final = "clip_rated"
CLIP_LTX_LORA: Final = "clip_ltx_lora"
CLIP_END_PICTURE: Final = "clip_end_picture"
CLIP_TIMES: Final = "clip_times"
CONTROL_USE: Final = "control_use"
DEVICE_GRANTS: Final = "device_grants"
DEVICE_GRANT_QUEUE: Final = "device_grant_queue"
FACE_MATCH: Final = "face_match"
FACE_MODELS: Final = "face_models"
FOLLOW_SETTING: Final = "follow_setting"
START_PICTURE: Final = "start_picture"
CLIP_AGAIN_ENGINE: Final = "clip_again_engine"
LANE_ITEM_NOTE: Final = "lane_item_note"
LORA_LABELS: Final = "lora_labels"
MODEL_PAGES: Final = "model_pages"
MODEL_NEXT_TESTS: Final = "model_next_tests"
MOTION_SCENE: Final = "motion_scene"
NIGHTLY_CHECK: Final = "nightly_check"
PACK_FIT: Final = "pack_fit"
PACK_SIZE_OFFER: Final = "pack_size_offer"
PACK_SETTINGS: Final = "pack_settings"
PACK_WORDS: Final = "pack_words"
PAINT_PART: Final = "paint_part"
PC_RUNS: Final = "pc_runs"
PHONE_UPLOAD: Final = "phone_upload"
ITEM_SOURCE_PHONE: Final = "item_source_phone"
UPLOAD_REFUSAL_HDR: Final = "upload_refusal_hdr"
PICTURE_LORAS: Final = "picture_loras"
PUSH_SWITCH: Final = "push_switch"
QUEUE_INBOX_DECIDE: Final = "queue_inbox_decide"
QUEUE_STRAY_STOP: Final = "queue_stray_stop"
QUEUE_MAC_HOLD: Final = "queue_mac_hold"
QUEUE_RUNNING_JOBS: Final = "queue_running_jobs"
QUEUE_TWO_SLOTS: Final = "queue_two_slots"
QUEUE_PAUSE_NOTE: Final = "queue_pause_note"
RATING_HISTORY: Final = "rating_history"
RATING_OUTLOOK: Final = "rating_outlook"
RATING_PARTIAL: Final = "rating_partial"
RATING_THUMBS: Final = "rating_thumbs"
RATING_REFERENCE_THUMBS: Final = "rating_reference_thumbs"
RECIPE_EXTRAS: Final = "recipe_extras"
REWORK_ENDED: Final = "rework_ended"
SETTING_SOURCES: Final = "setting_sources"
STEP_CHOICES: Final = "step_choices"
USE_PICTURE: Final = "use_picture"
WORKER_CHOICE: Final = "worker_choice"

#: Every flag above.
ALL_FLAGS: Final = frozenset(
    {
        ITEM_BATCH,
        ITEM_PARENT,
        ITEM_WITHDRAW,
        ITEM_SOURCE,
        ITEM_INPUT,
        RATING_TASKS,
        DEFERRED_ACTIONS,
        ITEM_INFO,
        ITEM_FILE_NAME,
        REWORK_SETTINGS,
        CONTROL_REQUESTS,
        CATALOG_SECTIONS,
        REVIEW_LANES,
        CLIP_REFUSALS,
        ITEM_STAGE_GROUP,
        OUTBOX_WAIT,
        LANE_ITEM_UNAVAILABLE,
        LEARNING_LOOP,
        CLIP_RATINGS,
        CLIP_SOURCE,
        LANE_HOLD,
        CLIP_HELPERS,
        RECIPE_EDITOR,
        MOTION_HARVEST,
        MOTION_MEDIA,
        FOLLOW_MOTION,
        CLIP_BATCH,
        PHONE_BATCH,
        BATCH_TWEAK,
        BATCH_CLIPS,
        QUEUE_BATCH,
        QUEUE_RUNTIME_HOLD,
        QUEUE_VIDEO_HOLD,
        USE_FRAME,
        CLIP_GROUPS,
        LEARNING_OPEN,
        LEARNING_RATE_ROWS,
        PROBE_REVIEW,
        REPLAY_JOB,
        ENGINE_INFO,
        ITEM_SETTINGS,
        POSE_SET,
        ROW_UNITS,
        QUEUE_INBOX,
        ASSIST_READY,
        PACK_VARIATIONS,
        AI_LOOKS,
        CLIP_MOTION,
        ASSIST_RETRY,
        ASSIST_SAY,
        MOVEMENT_SETUP,
        PC_NOTICES,
        QUEUE_ORDER,
        ITEM_SOUND,
        ANALYTICS,
        BACKEND_STATUS,
        CHARACTER_ANGLES,
        CHARACTER_PICTURES,
        CHARACTER_SET,
        CHARACTER_REFERENCE,
        CHARACTER_STARTS,
        CHARACTERS,
        CHARACTER_COACH,
        CLIP_RATED,
        CLIP_LTX_LORA,
        CLIP_END_PICTURE,
        CLIP_TIMES,
        CONTROL_USE,
        DEVICE_GRANTS,
        DEVICE_GRANT_QUEUE,
        FACE_MATCH,
        FACE_MODELS,
        FOLLOW_SETTING,
        START_PICTURE,
        CLIP_AGAIN_ENGINE,
        LANE_ITEM_NOTE,
        LORA_LABELS,
        MODEL_PAGES,
        MODEL_NEXT_TESTS,
        MOTION_SCENE,
        NIGHTLY_CHECK,
        PACK_FIT,
        PACK_SIZE_OFFER,
        PACK_SETTINGS,
        PACK_WORDS,
        PAINT_PART,
        PC_RUNS,
        PHONE_UPLOAD,
        ITEM_SOURCE_PHONE,
        UPLOAD_REFUSAL_HDR,
        PICTURE_LORAS,
        PUSH_SWITCH,
        QUEUE_INBOX_DECIDE,
        QUEUE_STRAY_STOP,
        QUEUE_MAC_HOLD,
        QUEUE_RUNNING_JOBS,
        QUEUE_TWO_SLOTS,
        QUEUE_PAUSE_NOTE,
        RATING_HISTORY,
        RATING_OUTLOOK,
        RATING_PARTIAL,
        RATING_THUMBS,
        RATING_REFERENCE_THUMBS,
        RECIPE_EXTRAS,
        REWORK_ENDED,
        SETTING_SOURCES,
        STEP_CHOICES,
        USE_PICTURE,
        WORKER_CHOICE,
    }
)
