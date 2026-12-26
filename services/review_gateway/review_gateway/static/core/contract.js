// The page's lists of the phone contract. Written by tools/phone_contract.py from docs/schemas/phone_contract/.
// Do not edit: change the source and run the tool.

// The catalog sections the features read when they open.
export const START_SECTIONS = [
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
  "character_angles",
  "character_pictures",
  "character_set",
  "character_reference",
  "character_starts",
  "characters",
  "clip_rated",
  "face_match",
  "face_models",
  "fix_eyes",
  "motion_scenes",
  "paint_part",
  "recipe_extras",
  "use_picture",
];

// The catalog sections' names; anything else is not put into an address.
export const SECTION_NAME =
  /^(settings|engines|packs|recipes|learning|learned|queue|motion_prompts|motions|follow_engine|replay|engine_info|assist|refpack|pose_set|ai_looks|recipe_forms|recipes\/[0-9]{1,3}|review_lists|lanes|pack\/[0-9a-f]{16}(\/[0-9]{1,3})?|lanes\/[a-z][a-z0-9_]{1,31}\/[0-9]{1,3}|analytics|analytics\/[0-9]{1,3}|backend_status|character_angles|character_pictures|character_set|character_reference|character_starts|characters|clip_rated|face_match|face_models|fix_eyes|follow_setting|lora_labels|model_pages|model_pages\/[0-9]{1,2}|motion_scenes|pack_fit|pack_settings|pack_sections|pack_words\/[0-9a-f]{16}(\/[0-9]{1,3})?|paint_part|uploads|picture_loras|recipe_extras|step_choices|use_picture|worker_choice)$/;
