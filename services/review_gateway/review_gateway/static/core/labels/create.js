// PHONE-UX-18A: the "create" wording: what each Create card does and why it cannot run. Strict JSON between the markers (see labels.js).

export const create =
  /* labels:begin */
  {
    "none": "Nothing to run from here yet.",
    "row_ask": "Ask the AI for variations",
    "pack_changed_kept": "The pack changed on the PC. Your rows and settings were kept.",
    "pack_changed_some": "The pack changed on the PC. {n} of the rows you chose or changed read differently now and were left out; your settings were kept.",
    "worker": {
      "title": "Run this job on",
      "pc": "This PC",
      "mac": "The Mac",
      "later": "The PC checks this when it is back. If the Mac cannot take the job, nothing is queued and you see why."
    },
    "face": {
      "model": "Face model",
      "missing": "{model}: missing {files}",
      "about": "InstantID reads the picture twice: for the face, and for where the eyes, nose and mouth are. Both are added together.",
      "weight": "Face strength",
      "keypoints_weight": "Keypoints strength",
      "keypoints_start": "Keypoints start (0 to 1)",
      "keypoints_end": "Keypoints end (0 to 1)",
      "range": "{name} must be between 0 and {max}.",
      "order": "The keypoints must start before they end.",
      "cfg_pc": "These settings were checked at CFG {cfg}. This run keeps the CFG the PC has unless you change it.",
      "cfg_mine": "These settings were checked at CFG {cfg}. You set this run's CFG to {mine}.",
      "cfg_use": "Use CFG {cfg} for the whole run"
    },
    "own": {
      "line": "Own words for {model}",
      "positive": "Own prompt for {model}",
      "negative": "Own negative prompt for {model}",
      "about": "Use them for this run only, or save them in the pack for this model.",
      "stays": "The pack file stays as it is.",
      "save": "Save for {model}",
      "saved": "Saved in the pack",
      "saved_text": "Row {row} has these words for {model} now, on the PC too. Other rows and models stay as they were.",
      "on_pc": "(own words, on the PC only)",
      "fixed": "The PC keeps these words to itself: they are too long for the phone or hold a file location. Change them on the PC, or untick to use the basic words.",
      "draft": "These are your words from before. They are not in the pack yet.",
      "draft_old": "These are your words from before, not in the pack yet. The pack has changed on the PC since; check them first.",
      "away": "The PC is away, so nothing was sent. Your words are kept on this phone; save them when the PC is back.",
      "empty": "The prompt cannot be empty. Untick it to use the pack's basic words.",
      "no_change": "Nothing to save: the pack has these words already.",
      "no_model": "To save words for one model, choose the model in the list of packs.",
      "not_here": "The pack's words for this model are not on this phone yet. Open the pack again in a minute.",
      "is_basic": "The pack's basic words are written for {model}. Change those on the PC.",
      "not_offered": "The PC keeps no own words for {model}.",
      "refused": {
        "source_changed": "Could not save: the pack changed on the PC. Your words are kept; check them against the pack as it is now, then save again.",
        "pc_editing": "Could not save: this pack is being edited on the PC. Save it there and close the window for a model's words first. Your words are kept.",
        "family_unavailable": "Could not save: the PC keeps no own words for this model in this pack.",
        "choice_unavailable": "Could not save: the PC does not offer this pack or row now. Your words are kept.",
        "no_change": "Nothing to save: the pack has these words already.",
        "prompt_required": "Could not save: the prompt cannot be empty.",
        "app_busy": "Could not save: the PC was busy. Your words are kept; try again.",
        "compile_failed": "Could not save: the PC could not write the pack. Your words are kept."
      }
    },
    "recent": {
      "title": "Recent",
      "summary": "What you asked the PC to make, to run again with changes.",
      "none": "Nothing has been sent from this phone yet.",
      "again": "Run again with changes",
      "retry": "Try again",
      "lost": "This never reached the PC.",
      "rows": "Rows picked: {n}",
      "picture": "Picture",
      "clip": "Clip",
      "pack_changed": "The pack changed on the PC, so this run cannot be set up again."
    },
    "needs_queue": "This phone may not queue work on the PC.",
    "item": {
      "title": "From a picture or clip",
      "summary": "Fix it, edit its prompt, make a clip or run it again.",
      "looking": "Looking for pictures and clips…",
      "pick": "Pick a picture or clip to start from.",
      "empty": "There are no pictures or clips to start from yet.",
      "unreachable": "The PC is not reachable from this phone.",
      "tile_picture": "Picture {n}",
      "tile_clip": "Clip {n}",
      "clip": "Clip",
      "with_picture": "Start from this picture",
      "with_clip": "Start from this clip",
      "use_picture": "Copy its pose, outlines, depth or face, change a part, or make it larger.",
      "fix_face": "Draw the face again, in more detail.",
      "fix_hands": "Draw the hands again.",
      "fix_both": "Do both in one go.",
      "prompt_edit": "Change the words and make it again.",
      "make_video": "Make this picture move.",
      "continue_clip": "Go on from this clip's last frame.",
      "again": "Run again with changes",
      "again_picture": "The same recipe, with other steps, CFG or seed.",
      "again_clip": "The same clip, with other words or options.",
      "pictures_use": "Only a picture can be used this way.",
      "pictures_fix": "Only a picture can be fixed.",
      "pictures_prompt": "Only a picture's prompt can be edited.",
      "no_again": "The PC has not offered this yet."
    },
    "packs": {"title": "Prompt packs", "summary": "Pick rows from a pack and queue them on the PC.", "off": "The PC has not sent any prompt packs."},
    "clips": {"title": "Clip lab", "summary": "Make clips from pictures and compare the results.", "off": "The PC has not sent its clip engines."},
    "learn": {"title": "Learning tests", "summary": "Try one setting on a picture and rate the results.", "off": "The PC has not sent any learning tests."},
    "movements": {"title": "Movements", "summary": "Look through the motions a clip can follow.", "off": "The PC has not sent any movements."},
    "recipes": {"title": "Recipes", "summary": "Use saved settings again under a name.", "off": "The PC has not sent its recipes."}
  }
  /* labels:end */
;
